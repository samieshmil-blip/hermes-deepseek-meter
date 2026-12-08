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
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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
_calls_lock = threading.Lock()

# DeepSeek's own price list in the currency the console bills in — yuan per 1M tokens,
# (cache hit, cache miss, output), from api-docs.deepseek.com/zh-cn/quick_start/pricing.
# Off-peak rates; the peak switch below doubles them. Prices are not derived from the
# FX feed: the console's yuan card is authoritative, a market rate only drifts from it.
CNY_CARD = {
    "deepseek-flash": (0.02, 1.0, 4.0),
    "deepseek-v4-flash": (0.02, 1.0, 4.0),
    "deepseek-chat": (0.02, 1.0, 4.0),
    "deepseek-reasoner": (0.02, 1.0, 4.0),
    "deepseek-v4-pro": (0.15, 4.5, 13.5),
}
# Day boundary = the machine's own clock: the panel must show "today" the way the
# operator reads a calendar, not the way the console buckets its Beijing day.
# tzinfo берём в момент вызова: на машине с переходом на летнее время смещение,
# замороженное на импорте, разошлось бы с _tz_label().
def _local_now() -> "dt.datetime":
    return dt.datetime.now().astimezone()

# One "API call" line per completion in the agent log: session id, model, prompt and
# output tokens, and the cache-hit part. That line is the only per-request record
# Hermes writes — state.db keeps running totals per session only, which is why a day
# could not be rebuilt from it.
_CALL_LINE = re.compile(
    r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ .*?\[([^\]]+)\].*?API call #\d+: model=(\S+).*? in=(\d+) out=(\d+) total=\d+"
)
_CALL_CACHE = re.compile(r"cache=(\d+)/\d+")
_CALL_LOG_PREFIX = "agent.log"
# Newest last: the live log is read from its byte offset, older copies only once.
_CALL_DAYS_KEPT = 45
TZ_BASIS = "local"     # дни леджера считаются по местным суткам


def _call_log_names(logs_dir: Path) -> List[str]:
    """Все ротации ``agent.log*`` (их число задаёт ``logging.backup_count``).

    Раньше имена были зашиты как три файла: при 3×5 МБ история обрывалась на
    ~15 днях и «30 дней» в панели не совпадали с кабинетом. Теперь берём ровно
    те файлы, что лежат на диске: живой ``agent.log`` и все ``agent.log.N``.
    """
    found: List[Tuple[int, str]] = []
    try:
        entries = list(logs_dir.glob(_CALL_LOG_PREFIX + "*"))
    except OSError:
        return []
    for path in entries:
        name = path.name
        if name == _CALL_LOG_PREFIX:
            found.append((10 ** 9, name))
            continue
        suffix = name[len(_CALL_LOG_PREFIX) + 1:]
        if suffix.isascii() and suffix.isdigit():
            found.append((int(suffix), name))
    # От старых к новым: agent.log.N ... agent.log.1, живой последним. Порядок
    # важен для ротаций: пока обрабатывается .3, маркер .2 ещё жив и отдаёт своё
    # смещение новому .3 — иначе файл прочитался бы с нуля (двойной учёт).
    backups = sorted([(rank, name) for rank, name in found if rank != 10 ** 9],
                     reverse=True)
    live = [name for rank, name in found if rank == 10 ** 9]
    return [name for _rank, name in backups] + live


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


def _calls_path() -> Path:
    return _hermes_home() / "plugins" / "deepseek-meter" / "data" / "calls-ledger.json"


def _calls_load() -> Dict[str, Any]:
    """Read the rollup, falling back to the .bak copy; a bad file never erases history."""
    path = _calls_path()
    for candidate in (path, path.with_suffix(".bak")):
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 — try the backup, then start empty
            continue
        if isinstance(data, dict) and isinstance(data.get("days"), dict):
            data.setdefault("files", {})
            data.setdefault("since", None)
            return data
    return {"days": {}, "files": {}, "since": None}


def _calls_save(data: Dict[str, Any]) -> None:
    """Atomic write: a crash mid-write must never truncate the day history."""
    try:
        path = _calls_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            try:
                path.with_suffix(".bak").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
            except Exception:  # noqa: BLE001 — a failed backup must not stop the write
                pass
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001 — the rollup is an optimisation, never a failure
        pass


def _head_digest(path: Path) -> str:
    """Digest of the file's first bytes, so a rotation is visible (same name, other content)."""
    try:
        with path.open("rb") as fh:
            return hashlib.sha1(fh.read(256)).hexdigest()
    except OSError:
        return ""


def _peak_at(utc: "dt.datetime") -> bool:
    # Праздники Китая считаются по пекинской дате: окно 01–04 UTC — это 09–12 в Пекине,
    # 06–10 UTC — 14–18, то есть обе половины пика лежат в одной календарной дате.
    if (utc + dt.timedelta(hours=8)).date().isoformat() in CN_HOLIDAYS:
        return False
    hour = utc.hour + utc.minute / 60.0
    return utc.weekday() < 5 and any(start <= hour < end for start, end in PEAK_WINDOWS_UTC)


def _call_cost_cny(model: str, prompt: int, cached: int, output: int, utc: "dt.datetime") -> Optional[float]:
    """DeepSeek's own arithmetic: list price in yuan, doubled inside a peak window."""
    card = CNY_CARD.get(model)
    if card is None:
        return None
    hit, miss, out = card
    billed_miss = max(0, prompt - cached)
    cost = (cached * hit + billed_miss * miss + output * out) / 1_000_000
    return cost * (2 if _peak_at(utc) else 1)


def _calls_ingest(state: Dict[str, Any]) -> bool:
    """Advance every log file from the byte it was last read to and add the deltas."""
    changed = False
    logs = _hermes_home() / "logs"
    for name in _call_log_names(logs):
        path = logs / name
        try:
            size = path.stat().st_size
        except OSError:
            continue
        head = _head_digest(path)
        marks = state["files"]
        # Поколение файла узнаём по head: при ротации имя меняется (live -> .1,
        # .1 -> .2 ...), поэтому маркер ищем не только под текущим именем, но и по
        # содержимому. Иначе новый индекс читался бы с нуля (двойной учёт всех его
        # вызовов) или с size (хвост, дописанный до ротации, терялся навсегда).
        mark = marks.get(name) or {}
        if mark.get("head") and mark.get("head") == head:
            start = int(mark.get("offset") or 0)
        else:
            same = [(other, int(src.get("offset") or 0))
                    for other, src in list(marks.items())
                    if other != name and src.get("head") == head]
            if same:
                start = max(off for _other, off in same)
                for other, _off in same:
                    marks.pop(other, None)      # старое имя больше не существует
            else:
                start = 0
        if start > size:
            start = 0
        try:
            with path.open("rb") as fh:
                fh.seek(start)
                chunk = fh.read()
        except OSError:
            continue
        cut = chunk.rfind(b"\n")
        if cut < 0:
            state["files"][name] = {"offset": start, "head": head}
            continue
        text = chunk[: cut + 1].decode("utf-8", "replace")
        for line in text.splitlines():
            match = _CALL_LINE.match(line)
            if not match:
                continue
            try:
                when = dt.datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            utc = dt.datetime.fromtimestamp(when.timestamp(), dt.timezone.utc)
            session = match.group(2)
            model = match.group(3)
            prompt = int(match.group(4))
            output = int(match.group(5))
            found = _CALL_CACHE.search(line)
            cached = int(found.group(1)) if found else 0
            if cached > prompt:
                cached = prompt
            # The log's ``in=`` is the whole prompt, cache hits included; the store and
            # the console keep the miss apart, so the same split is kept here.
            billed_miss = prompt - cached
            day = when.date().isoformat()
            per_day = state["days"].setdefault(day, {})
            bucket = per_day.get(session)
            if not isinstance(bucket, dict):
                bucket = per_day[session] = {"input": 0, "output": 0, "cached": 0, "calls": 0, "cost_cny": 0.0}
            bucket["input"] += billed_miss
            bucket["output"] += output
            bucket["cached"] += cached
            bucket["calls"] += 1
            cost = _call_cost_cny(model, prompt, cached, output, utc)
            if cost is not None:
                bucket["cost_cny"] = round(float(bucket["cost_cny"]) + cost, 8)
            else:
                state["unpriced"] = int(state.get("unpriced") or 0) + 1
        state["files"][name] = {"offset": start + cut + 1, "head": head}
        changed = True
    # Маркеры имён, которых больше нет на диске, не нужны: они только путают
    # сопоставление по head при следующей ротации.
    live = set(_call_log_names(logs))
    for stale in [n for n in list(state["files"]) if n not in live]:
        state["files"].pop(stale, None)
        changed = True
    return changed


def _calls_refresh() -> Dict[str, Any]:
    with _calls_lock:
        state = _calls_load()
        if state.get("tz_basis") != TZ_BASIS:
            # Лежер, собранный по пекинским суткам (или совсем старый), нельзя смешивать
            # с местными: дни пересобираем из логов заново.
            state = {"days": {}, "files": {}, "since": None, "tz_basis": TZ_BASIS}
            changed = True
        else:
            changed = False
        changed = _calls_ingest(state) or changed
        days = state["days"]
        if days:
            state["since"] = min(days)
            cutoff = (_local_now() - dt.timedelta(days=_CALL_DAYS_KEPT)).date().isoformat()
            for day in [key for key in days if key < cutoff]:
                days.pop(day, None)
                changed = True
        if changed:
            _calls_save(state)
        return state


def _tz_label() -> str:
    """«UTC+3» из смещения машины — панель должна называть свои сутки честно."""
    off = dt.datetime.now().astimezone().utcoffset() or dt.timedelta(0)
    minutes = int(off.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    hh, mm = divmod(abs(minutes), 60)
    return "UTC%s%d" % (sign, hh) + (":%02d" % mm if mm else "")


def _calls_window(days: Dict[str, Any], since: str) -> Dict[str, Any]:
    sums = {"input": 0, "output": 0, "cached": 0, "calls": 0, "cost_cny": 0.0}
    for day, per_day in days.items():
        if day < since or not isinstance(per_day, dict):
            continue
        for bucket in per_day.values():
            if not isinstance(bucket, dict):
                continue
            sums["input"] += int(bucket.get("input") or 0)
            sums["output"] += int(bucket.get("output") or 0)
            sums["cached"] += int(bucket.get("cached") or 0)
            sums["calls"] += int(bucket.get("calls") or 0)
            sums["cost_cny"] += float(bucket.get("cost_cny") or 0.0)
    inout = sums["input"] + sums["output"]
    cost_cny = round(sums["cost_cny"], 4)
    return {
        "input": sums["input"],
        "output": sums["output"],
        "cached": sums["cached"],
        # DeepSeek's console counts cached prompt tokens too: same denominator here.
        "total": inout + sums["cached"],
        "inout": inout,
        "cost_cny": cost_cny,
        # Kept for older panel builds; the official card fixes CNY/USD at 6.6667.
        "cost_usd": round(cost_cny / 6.6667, 6),
        "calls": sums["calls"],
        "sessions": None,
        "measured": True,
    }


def _calls_summary(state: Dict[str, Any]) -> Dict[str, Any]:
    """Today / 7d / 30d by Beijing day (the console's own day), plus today per chat."""
    today = _local_now().date()
    days = state.get("days") or {}
    chats: Dict[str, Dict[str, Any]] = {}
    for session, bucket in (days.get(today.isoformat()) or {}).items():
        if not isinstance(bucket, dict):
            continue
        chats[str(session)] = {
            "input": int(bucket.get("input") or 0),
            "output": int(bucket.get("output") or 0),
            "cached": int(bucket.get("cached") or 0),
            "calls": int(bucket.get("calls") or 0),
            "cost_cny": round(float(bucket.get("cost_cny") or 0.0), 4),
        }
    window = _calls_window(days, today.isoformat())
    window["sessions"] = len(chats)
    return {
        "day": today.isoformat(),
        "tz": _tz_label(),
        "since": state.get("since"),
        "today": window,
        "last_7d": _calls_window(days, (today - dt.timedelta(days=6)).isoformat()),
        "last_30d": _calls_window(days, (today - dt.timedelta(days=29)).isoformat()),
        "all": _calls_window(days, "0000"),
        "chats_today": chats,
        "unpriced": int(state.get("unpriced") or 0),
    }


def _chats_lifetime() -> Dict[str, Dict[str, Any]]:
    """Per-chat lifetime totals — what the open chat has spent since it started."""
    db = _hermes_home() / "state.db"
    if not db.exists():
        return {}
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True, timeout=3.0)
    except sqlite3.Error:
        return {}
    try:
        rows = con.execute(
            "select session_id, coalesce(sum(input_tokens),0), coalesce(sum(output_tokens),0),"
            " coalesce(sum(cache_read_tokens),0), coalesce(sum(estimated_cost_usd),0),"
            " coalesce(sum(api_call_count),0) from session_model_usage group by session_id"
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        con.close()
    chats: Dict[str, Dict[str, Any]] = {}
    for (session, tokens_in, tokens_out, cached, cost, calls) in rows:
        chats[str(session or "?")] = {
            "input": int(tokens_in or 0),
            "output": int(tokens_out or 0),
            "cached": int(cached or 0),
            "cost_usd": round(float(cost or 0.0), 6),
            "calls": int(calls or 0),
        }
    return chats


# DeepSeek's peak hours (official pricing page): 01:00-04:00 and 06:00-10:00 UTC,
# Monday-Friday; every other hour is off-peak, where Hermes' price table already sits.
PEAK_WINDOWS_UTC = ((1, 4), (6, 10))


# Праздники Китая, когда пиковый тариф не действует (постановление Госсовета
# 国办发明电〔2025〕7号 от 2025-11-04, gov.cn). Указаны все дни каникул; выходные
# в список можно не добавлять — они и так off-peak.
CN_HOLIDAYS = frozenset("""
2026-01-01 2026-01-02 2026-01-03
2026-02-15 2026-02-16 2026-02-17 2026-02-18 2026-02-19 2026-02-20 2026-02-21 2026-02-22 2026-02-23
2026-04-04 2026-04-05 2026-04-06
2026-05-01 2026-05-02 2026-05-03 2026-05-04 2026-05-05
2026-06-19 2026-06-20 2026-06-21
2026-09-25 2026-09-26 2026-09-27
2026-10-01 2026-10-02 2026-10-03 2026-10-04 2026-10-05 2026-10-06 2026-10-07
""".split())
# Следующий год дописывается сюда же одним блоком дат — иначе весь год пик
# считался бы по будням, а в каникулы платформа берёт off-peak.


def _peak_state() -> Dict[str, Any]:
    """Whether DeepSeek bills double right now, per its published schedule."""
    now = dt.datetime.now(dt.timezone.utc)
    is_peak = _peak_at(now)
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
            " coalesce(sum(cache_read_tokens),0), coalesce(sum(estimated_cost_usd),0),"
            " coalesce(sum(api_call_count),0)"
            " from session_model_usage group by model order by 5 desc limit 6"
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
            "cached": int(cached or 0),
            "cost_usd": round(float(cost or 0.0), 6),
            "calls": int(calls or 0),
        }
        for (model, tokens_in, tokens_out, cached, cost, calls) in rows
    ]


def _usage() -> Dict[str, Any]:
    totals = _usage_totals()
    if totals is None:
        return {"ok": False, "error": "state.db not found or unreadable"}

    try:
        calls = _calls_summary(_calls_refresh())
    except Exception:  # noqa: BLE001 — a broken log must not blank the whole panel
        calls = {
            "today": _calls_window({}, "9999"), "last_7d": _calls_window({}, "9999"),
            "last_30d": _calls_window({}, "9999"), "all": _calls_window({}, "9999"),
            "chats_today": {}, "since": None,
            "day": _local_now().date().isoformat(), "tz": _tz_label(), "unpriced": 0,
        }

    # Lifetime: the rollup is priced the console's way, so it wins whenever it has days;
    # the store's own off-peak estimate is the fallback (and stays on the model rows).
    rolled = calls.get("all") or {}
    if int(rolled.get("calls") or 0) > 0:
        all_time = dict(rolled)
    else:
        all_time = {
            "input": totals["input"],
            "output": totals["output"],
            "cached": totals["cached"],
            "total": totals["input"] + totals["output"] + totals["cached"],
            "inout": totals["input"] + totals["output"],
            "cost_cny": round(float(totals["cost_usd"]) * 6.6667, 4),
            "cost_usd": round(float(totals["cost_usd"]), 6),
            "calls": totals["calls"],
        }
    all_time["sessions"] = None
    all_time["measured"] = True

    return {
        "ok": True,
        "currency": "CNY",
        "cost_note": "DeepSeek's yuan card, peak x2 per request, days by this machine's local time",
        "today": calls["today"],
        "last_7d": calls["last_7d"],
        "last_30d": calls["last_30d"],
        "all_time": all_time,
        "models": _usage_models(),
        "chats": {"today": calls["chats_today"], "lifetime": _chats_lifetime()},
        "calls_day": calls["day"],
        "calls_tz": calls["tz"],
        "ledger_since": calls["since"],
        "generated_at": time.time(),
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
