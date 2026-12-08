"""DeepSeek meter backend — live account balance plus local token/cost totals.

Mounted at ``/api/plugins/deepseek-meter/`` by the gateway:

* ``GET /stats?force=1`` — balance + usage snapshot (what the status-bar chip polls)
* ``GET /balance``       — balance only

Read-only by design:

* **Balance** — one HTTPS call to ``api.deepseek.com/user/balance``. The API key
  comes from Hermes's own secret route (``agent.secret_scope.get_secret``), never
  from a ``.env`` file, ``auth.json`` or the environment directly, so it honours
  the active profile. The key is never returned to the renderer.
* **Usage** — ``session_model_usage`` in the local ``state.db``, opened with
  ``mode=ro`` so the gateway keeps its write lock. Only aggregates leave the
  process; no message text is read.
* **FX rate** — one HTTPS call per day to ``open.er-api.com`` (USD→CNY), cached for
  24 h, so Hermes' USD cost estimates can be read in the currency a CN account is
  funded in. Nothing about the account is sent; the request carries no key.

No tools, hooks, middleware or core patching: two GET routes and nothing else.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter

router = APIRouter()

BALANCE_URL = "https://api.deepseek.com/user/balance"
BALANCE_TTL = 20.0
# Official daily USD→CNY rate, so USD cost estimates can be read in the currency the
# account is funded in. One request per 24 h; the feed updates once a day itself.
FX_URL = "https://open.er-api.com/v6/latest/USD"
FX_TTL = 24 * 3600.0
HTTP_TIMEOUT = 8.0

_cache: Dict[str, Any] = {"at": 0.0, "data": None}
_fx_cache: Dict[str, Any] = {"at": 0.0, "data": None}
_fx_lock = threading.Lock()
_fx_refreshing = False
_ledger_lock = threading.Lock()


# --------------------------------------------------------------------------- paths


def _hermes_home() -> Path:
    """Active Hermes home, resolved the profile-aware way.

    ``get_hermes_home()`` walks context override → ``HERMES_HOME`` → platform default.
    Reading ``HERMES_HOME`` here instead would keep pointing at the *launch* profile in a
    multiplexed process, so a secondary profile's chip would total the wrong ``state.db``.
    """
    from hermes_constants import get_hermes_home

    return Path(get_hermes_home())


def _api_key() -> Optional[str]:
    """The DeepSeek key, through Hermes's profile-scoped secret route.

    ``get_secret`` already falls back to the process environment where that is safe
    (single-profile installs inject credentials there), and fails closed under
    multiplexing. A raw ``os.environ`` fallback here would add nothing but the case
    where one profile picks up another profile's key, so a miss stays a miss.
    """
    from agent.secret_scope import UnscopedSecretError, get_secret

    try:
        value = get_secret("DEEPSEEK_API_KEY")
    except UnscopedSecretError:
        # Multiplexing on and no profile scope bound: report unset rather than borrow a key.
        return None
    value = (value or "").strip()
    return value or None


# ------------------------------------------------------------------------------ fx


def _fx_path() -> Path:
    """Where the last good rate is cached, so a start needs no network wait."""
    return _hermes_home() / "plugins" / "deepseek-meter" / "data" / "fx.json"


def _fx_saved() -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(_fx_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — a missing/corrupt cache is simply a cold start
        return None
    if isinstance(data, dict) and data.get("rate"):
        data.setdefault("source", "open.er-api.com")
        data["ok"] = True
        return data
    return None


def _fx_store(data: Dict[str, Any]) -> None:
    try:
        path = _fx_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
    except Exception:  # noqa: BLE001 — the cache is an optimisation, never a failure
        pass


def _fx_fetch() -> Dict[str, Any]:
    """One HTTPS call to the daily USD table; CNY and RUB both come from it."""
    request = urllib.request.Request(FX_URL, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
        payload = json.loads(response.read().decode("utf-8", "replace"))
    rates = payload.get("rates") or {}
    cny = float(rates.get("CNY") or 0)
    rub = float(rates.get("RUB") or 0)
    if payload.get("result") != "success" or cny <= 0:
        raise ValueError("rate feed returned no CNY rate")
    return {
        "pair": "USD/CNY",
        "rate": round(cny, 4),
        # CNY→RUB is derived from the same USD-based table, so a RUB reader needs no second call.
        "cny_rub": round(rub / cny, 4) if rub > 0 else None,
        "updated_at": payload.get("time_last_update_unix"),
        "source": "open.er-api.com",
        "ok": True,
    }


def _fx_refresh_async() -> None:
    """Refresh in a daemon thread: a start (or a cold cache) never waits on the network."""
    global _fx_refreshing
    with _fx_lock:
        if _fx_refreshing:
            return
        _fx_refreshing = True

    def run() -> None:
        global _fx_refreshing
        try:
            fresh = _fx_fetch()
            _fx_cache.update({"at": time.time(), "data": fresh})
            _fx_store(fresh)
        except Exception:  # noqa: BLE001 — keep serving the previous rate
            pass
        finally:
            with _fx_lock:
                _fx_refreshing = False

    threading.Thread(target=run, name="deepseek-meter-fx", daemon=True).start()


def _fx_rate() -> Dict[str, Any]:
    """USD→CNY (+ CNY→RUB) for the panel, served from cache and refreshed in the background.

    A snapshot is kept on disk, so the first panel paint after a Hermes start shows the
    last known rate immediately while a fresh one is fetched — no wait on 8 s of network.
    """
    now = time.time()
    cached = _fx_cache.get("data")
    if not cached:
        saved = _fx_saved()
        if saved:
            # at=0 marks it disk-sourced: serve now, refresh in the background.
            _fx_cache.update({"at": 0.0, "data": saved})
            cached = saved

    if cached:
        if now - float(_fx_cache.get("at") or 0.0) >= FX_TTL:
            _fx_refresh_async()
        return cached  # type: ignore[return-value]

    try:
        fresh = _fx_fetch()
    except Exception as exc:  # noqa: BLE001 — a missing rate is a readout, not a crash
        # Back off: the next poll must not hammer a feed that just failed.
        _fx_cache["at"] = now - FX_TTL + 600
        return {
            "pair": "USD/CNY", "rate": None, "cny_rub": None, "updated_at": None,
            "source": FX_URL, "ok": False, "error": f"{type(exc).__name__}: {exc}",
        }
    _fx_cache.update({"at": now, "data": fresh})
    _fx_store(fresh)
    return fresh


# ------------------------------------------------------------------------- balance


def _fetch_balance() -> Dict[str, Any]:
    key = _api_key()
    if not key:
        return {"ok": False, "error": "DEEPSEEK_API_KEY is not configured", "infos": []}

    request = urllib.request.Request(
        BALANCE_URL,
        headers={"Authorization": "Bearer " + key, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001 — any transport/auth error is a readout, not a crash
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "infos": []}

    infos: List[Dict[str, Any]] = []
    for row in payload.get("balance_infos") or []:
        if not isinstance(row, dict):
            continue
        try:
            infos.append(
                {
                    "currency": str(row.get("currency") or ""),
                    "total": float(row.get("total_balance") or 0),
                    "granted": float(row.get("granted_balance") or 0),
                    "topped_up": float(row.get("topped_up_balance") or 0),
                }
            )
        except (TypeError, ValueError):
            continue

    return {
        "ok": True,
        "is_available": bool(payload.get("is_available")),
        "infos": infos,
        "fetched_at": time.time(),
    }


def _balance_cached(force: bool = False) -> Dict[str, Any]:
    now = time.time()
    cached = _cache.get("data")
    if not force and cached and now - float(_cache.get("at") or 0.0) < BALANCE_TTL:
        return cached  # type: ignore[return-value]

    fresh = _fetch_balance()
    if fresh.get("ok"):
        _cache["data"] = fresh
        _cache["at"] = now
        return fresh

    if cached:
        stale = dict(cached)  # type: ignore[arg-type]
        stale["stale"] = True
        stale["error"] = fresh.get("error")
        return stale
    return fresh


# --------------------------------------------------------------------------- usage


def _compression_settings() -> Dict[str, Any]:
    """The host's auto-compression setting, so the panel states the real threshold."""
    try:
        from hermes_cli.config import load_config

        block = (load_config() or {}).get("compression") or {}
        threshold = block.get("threshold", 0.5)
        return {
            "enabled": bool(block.get("enabled", True)),
            "threshold_pct": round(float(threshold) * 100) if threshold is not None else None,
        }
    except Exception:  # noqa: BLE001 — a readout must not fail on config access
        return {"enabled": None, "threshold_pct": None}


def _usage_totals() -> Optional[Dict[str, Any]]:
    """Lifetime counters from the local store — the only exact anchor it keeps.

    ``session_model_usage`` is one row per session+model with running sums (no per-day
    rows), so a day can only be derived from the *growth* of these totals.
    """
    db = _hermes_home() / "state.db"
    if not db.exists():
        return None
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True, timeout=3.0)
    except sqlite3.Error:
        return None
    try:
        row = con.execute(
            "select coalesce(sum(input_tokens),0), coalesce(sum(output_tokens),0),"
            " coalesce(sum(cache_read_tokens),0), coalesce(sum(estimated_cost_usd),0),"
            " coalesce(sum(api_call_count),0) from session_model_usage"
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    return {
        "input": int(row[0] or 0),
        "output": int(row[1] or 0),
        "cached": int(row[2] or 0),
        "cost_usd": float(row[3] or 0.0),
        "calls": int(row[4] or 0),
    }


def _ledger_path() -> Path:
    return _hermes_home() / "plugins" / "deepseek-meter" / "data" / "usage-ledger.json"


def _ledger_load() -> Dict[str, Any]:
    """Read the ledger, falling back to the .bak copy; never destroy history on a bad file."""
    path = _ledger_path()
    for candidate in (path, path.with_suffix(".bak")):
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 — try the backup, then start empty
            continue
        if isinstance(data, dict) and isinstance(data.get("days"), dict):
            data.setdefault("last", None)
            if candidate != path:
                _ledger_save(data)  # restore from the backup copy
            return data
    return {"days": {}, "last": None}


def _ledger_save(data: Dict[str, Any]) -> None:
    """Atomic write: a crash mid-write must never truncate the day history."""
    try:
        path = _ledger_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            try:
                path.with_suffix(".bak").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
            except Exception:  # noqa: BLE001 — a failed backup must not stop the write
                pass
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001 — the ledger is an optimisation, never a failure
        pass


def _ledger_update(totals: Dict[str, Any]) -> Dict[str, Any]:
    """Move the growth of the lifetime counters onto today's bucket and save."""
    with _ledger_lock:
        ledger = _ledger_load()
        last = ledger.get("last")
        today = dt.date.today().isoformat()
        fields = ("input", "output", "cached", "cost_usd", "calls")
        if isinstance(last, dict):
            delta = {}
            for key in fields:
                try:
                    delta[key] = max(0.0, float(totals[key]) - float(last.get(key) or 0.0))
                except (TypeError, ValueError):
                    delta[key] = 0.0
            if any(delta.values()):
                bucket = ledger["days"].setdefault(today, {key: 0 for key in fields})
                if not isinstance(bucket, dict):
                    bucket = ledger["days"][today] = {key: 0 for key in fields}
                for key in fields:
                    bucket[key] = float(bucket.get(key) or 0.0) + delta[key]
        ledger["last"] = totals
        # Keep 120 days: enough for the 30-day window with slack.
        cutoff = (dt.date.today() - dt.timedelta(days=120)).isoformat()
        ledger["days"] = {day: row for day, row in ledger["days"].items() if day >= cutoff}
        _ledger_save(ledger)
        return ledger


def _ledger_window(days: Dict[str, Any], since_day: dt.date) -> Dict[str, Any]:
    sums = {"input": 0.0, "output": 0.0, "cached": 0.0, "cost_usd": 0.0, "calls": 0.0}
    for day, row in days.items():
        if not isinstance(row, dict):
            continue
        try:
            when = dt.date.fromisoformat(day)
        except ValueError:
            continue
        if when < since_day:
            continue
        for key in sums:
            try:
                sums[key] += float(row.get(key) or 0.0)
            except (TypeError, ValueError):
                continue
    inout = int(sums["input"] + sums["output"])
    return {
        "input": int(sums["input"]),
        "output": int(sums["output"]),
        "cached": int(sums["cached"]),
        # DeepSeek's console counts cached prompt tokens too; match it, and keep in+out apart.
        "total": inout + int(sums["cached"]),
        "inout": inout,
        "cost_usd": round(sums["cost_usd"], 6),
        "calls": int(sums["calls"]),
        "sessions": None,
        "measured": True,
    }


# DeepSeek's peak hours (official pricing page): 01:00-04:00 and 06:00-10:00 UTC,
# Monday-Friday; every other hour is off-peak, where Hermes' price table already sits.
PEAK_WINDOWS_UTC = ((1, 4), (6, 10))


def _peak_state() -> Dict[str, Any]:
    """Whether DeepSeek bills double right now, per its published schedule."""
    now = dt.datetime.now(dt.timezone.utc)
    hour = now.hour + now.minute / 60.0
    is_peak = now.weekday() < 5 and any(start <= hour < end for start, end in PEAK_WINDOWS_UTC)
    return {
        "is_peak": is_peak,
        "factor": 2 if is_peak else 1,
        "windows_utc": "01:00–04:00, 06:00–10:00 UTC, Mon–Fri",
        "now_utc": now.strftime("%H:%M"),
    }


def _usage_models() -> List[Dict[str, Any]]:
    """Per-model lifetime totals — the store keeps no per-day rows, so this is not today's."""
    db = _hermes_home() / "state.db"
    if not db.exists():
        return []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True, timeout=3.0)
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            "select model, coalesce(sum(input_tokens),0), coalesce(sum(output_tokens),0),"
            " coalesce(sum(estimated_cost_usd),0), coalesce(sum(api_call_count),0)"
            " from session_model_usage group by model order by 4 desc limit 6"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    return [
        {
            "model": str(model or "?"),
            "input": int(tokens_in or 0),
            "output": int(tokens_out or 0),
            "cost_usd": round(float(cost or 0.0), 6),
            "calls": int(calls or 0),
        }
        for (model, tokens_in, tokens_out, cost, calls) in rows
    ]


def _usage() -> Dict[str, Any]:
    totals = _usage_totals()
    if totals is None:
        return {"ok": False, "error": "state.db not found or unreadable"}

    ledger = _ledger_update(totals)
    days = ledger.get("days") or {}
    today = dt.date.today()

    now = time.time()

    windows = {
        "today": _ledger_window(days, today),
        "7d": _ledger_window(days, today - dt.timedelta(days=6)),
        "30d": _ledger_window(days, today - dt.timedelta(days=29)),
        "all": {
            "input": totals["input"],
            "output": totals["output"],
            "cached": totals["cached"],
            "total": totals["input"] + totals["output"] + totals["cached"],
            "inout": totals["input"] + totals["output"],
            "cost_usd": round(float(totals["cost_usd"]), 6),
            "calls": totals["calls"],
            "sessions": None,
            "measured": True,
        },
    }

    models = _usage_models()

    return {
        "ok": True,
        "currency": "USD",
        "cost_note": "Hermes' price table is off-peak USD; a peak-hours switch multiplies it",
        "today": windows["today"],
        "last_7d": windows["7d"],
        "last_30d": windows["30d"],
        "all_time": windows["all"],
        "models": models,
        "ledger_since": min(days) if days else today.isoformat(),
        "generated_at": now,
    }


def _usage_safe() -> Dict[str, Any]:
    """Usage must never take the balance route down with it."""
    try:
        return _usage()
    except Exception as exc:  # noqa: BLE001 — bad ledger or locked db is a readout, not a crash
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ----------------------------------------------------------------------- endpoints


@router.get("/stats")
def stats(force: int = 0) -> Dict[str, Any]:
    return {
        "ok": True,
        "balance": _balance_cached(bool(force)),
        "usage": _usage_safe(),
        "compression": _compression_settings(),
        "fx": _fx_rate(),
        "peak": _peak_state(),
        "generated_at": time.time(),
    }


@router.get("/balance")
def balance(force: int = 0) -> Dict[str, Any]:
    return _balance_cached(bool(force))
