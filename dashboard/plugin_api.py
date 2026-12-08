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


def _usage() -> Dict[str, Any]:
    db = _hermes_home() / "state.db"
    if not db.exists():
        return {"ok": False, "error": f"state.db not found at {db}"}

    now = time.time()
    midnight = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

    try:
        con = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True, timeout=3.0)
    except sqlite3.Error as exc:
        return {"ok": False, "error": f"sqlite: {exc}"}

    try:
        def window(since: float) -> Dict[str, Any]:
            row = con.execute(
                "select coalesce(sum(input_tokens), 0), coalesce(sum(output_tokens), 0),"
                " coalesce(sum(cache_read_tokens), 0), coalesce(sum(estimated_cost_usd), 0),"
                " coalesce(sum(api_call_count), 0), count(distinct session_id)"
                " from session_model_usage where coalesce(last_seen, first_seen, 0) >= ?",
                (since,),
            ).fetchone()
            tokens_in, tokens_out, cached_read, cost, calls, sessions = row
            return {
                "input": int(tokens_in or 0),
                "output": int(tokens_out or 0),
                "cached": int(cached_read or 0),
                "total": int((tokens_in or 0) + (tokens_out or 0)),
                "cost_usd": round(float(cost or 0.0), 6),
                "calls": int(calls or 0),
                "sessions": int(sessions or 0),
            }

        models = [
            {
                "model": str(model or "?"),
                "input": int(tokens_in or 0),
                "output": int(tokens_out or 0),
                "cost_usd": round(float(cost or 0.0), 6),
                "calls": int(calls or 0),
            }
            for (model, tokens_in, tokens_out, cost, calls) in con.execute(
                "select model, coalesce(sum(input_tokens), 0), coalesce(sum(output_tokens), 0),"
                " coalesce(sum(estimated_cost_usd), 0), coalesce(sum(api_call_count), 0)"
                " from session_model_usage where coalesce(last_seen, first_seen, 0) >= ?"
                " group by model order by 4 desc",
                (midnight,),
            ).fetchall()
        ]

        windows = {
            "today": window(midnight),
            "24h": window(now - 86400),
            "7d": window(now - 7 * 86400),
            "30d": window(now - 30 * 86400),
            "all": window(0),
        }
    except sqlite3.Error as exc:
        return {"ok": False, "error": f"sqlite: {exc}"}
    finally:
        con.close()

    return {
        "ok": True,
        "currency": "USD",
        "cost_note": "estimated from Hermes' price table, USD",
        "today": windows["today"],
        "last_24h": windows["24h"],
        "last_7d": windows["7d"],
        "last_30d": windows["30d"],
        "all_time": windows["all"],
        "models": models,
    }


# ----------------------------------------------------------------------- endpoints


@router.get("/stats")
async def stats(force: int = 0) -> Dict[str, Any]:
    return {
        "ok": True,
        "balance": _balance_cached(bool(force)),
        "usage": _usage(),
        "compression": _compression_settings(),
        "fx": _fx_rate(),
        "generated_at": time.time(),
    }


@router.get("/balance")
async def balance(force: int = 0) -> Dict[str, Any]:
    return _balance_cached(bool(force))
