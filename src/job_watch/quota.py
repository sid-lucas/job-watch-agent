"""Gemini requests counted today per model, kept in config.GEMINI_USAGE_PATH, to see how much of the
daily free-tier quota is left (config.GEMINI_DAILY_LIMITS). The quotas reset at midnight Pacific
time, so the count does too. The spend of today on Kie, the paid relay, is kept the same way
(config.KIE_USAGE_PATH): its daily budget stops it.

Counted: each request a Gemini client answered or failed (llm._CallCounter), from every process
(commands and app). Approximate: a request retried inside the client library (max_retries) counts
once, and two processes writing at the same moment may lose one count. Only counts, never content.
"""
import json
import threading
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from job_watch import config

PACIFIC = ZoneInfo("America/Los_Angeles")
_lock = threading.Lock()
_current: str | None = None     # the Gemini model of the request in progress in this process, if any
_local: tuple[str, str] | None = None   # (local model, why) while it answers in place of Gemini


def pacific_day(now: datetime | None = None) -> str:
    """The quota day: the date in Pacific time."""
    return (now or datetime.now(PACIFIC)).astimezone(PACIFIC).date().isoformat()


def hours_to_reset(now: datetime | None = None) -> int:
    """Whole hours left before the next midnight Pacific (at least 1 while it is not reached)."""
    now = (now or datetime.now(PACIFIC)).astimezone(PACIFIC)
    midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), PACIFIC)
    return max(1, round((midnight - now).total_seconds() / 3600))


def _read() -> dict:
    try:
        data = json.loads(config.GEMINI_USAGE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data.get("counts"), dict) else {}
    except (OSError, ValueError):
        return {}


def today(now: datetime | None = None) -> dict[str, int]:
    """Requests counted today per model (empty after midnight Pacific, or without the file)."""
    data = _read()
    return dict(data["counts"]) if data.get("day") == pacific_day(now) else {}


def record(model: str, now: datetime | None = None) -> None:
    """One more request of a Gemini model today (a new day starts from zero)."""
    with _lock:
        counts = today(now)
        counts[model] = counts.get(model, 0) + 1
        config.GEMINI_USAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = config.GEMINI_USAGE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps({"day": pacific_day(now), "counts": counts}, indent=2) + "\n", encoding="utf-8")
        tmp.replace(config.GEMINI_USAGE_PATH)          # never a half-written file


def _read_kie() -> dict:
    try:
        data = json.loads(config.KIE_USAGE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def kie_today(now: datetime | None = None) -> dict[str, float]:
    """What Kie (the paid relay) cost today: usd, tokens in and out, calls; zero after midnight Pacific (the
    reset of the Gemini counters), or without the file. Only numbers, never content."""
    data = _read_kie()
    found = {"usd": 0.0, "in": 0, "out": 0, "calls": 0}
    if data.get("day") == pacific_day(now):
        for name in found:
            if isinstance(data.get(name), (int, float)) and data[name] >= 0:
                found[name] = data[name]
    return found


def record_kie(usd: float, tokens_in: int, tokens_out: int, now: datetime | None = None) -> None:
    """One more Kie answer today, with its cost (a new day starts from zero)."""
    with _lock:
        spent = kie_today(now)
        spent.update(usd=spent["usd"] + usd, calls=spent["calls"] + 1)
        spent["in"] += tokens_in
        spent["out"] += tokens_out
        config.KIE_USAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = config.KIE_USAGE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps({"day": pacific_day(now), **spent}, indent=2) + "\n", encoding="utf-8")
        tmp.replace(config.KIE_USAGE_PATH)             # never a half-written file


def chain_usage(chain: list[tuple[str, str, bool]], now: datetime | None = None) -> list[tuple[str, int, int | None]]:
    """(model, requests today, daily limit or None) of the enabled Gemini models of a chain, in order."""
    counts = today(now)
    return [(model, counts.get(model, 0), config.GEMINI_DAILY_LIMITS.get(model))
            for provider, model, enabled in chain if provider == "gemini" and enabled]


def using(model: str) -> None:
    """A request to this Gemini model starts (llm._guarded): the model "used now" of the app."""
    global _current
    _current = model


def using_local(model: str, why: str) -> None:
    """The local model answers in place of Gemini (llm.local_takes_over): said by the app until Gemini answers."""
    global _local
    _local = (model, why)


def gemini_answered() -> None:
    global _local
    _local = None


def local_now() -> tuple[str, str] | None:
    """(local model, why) while the local model answers in place of Gemini in this task, else None."""
    return _local


def forget_current() -> None:
    """A task of the app starts or ends: no model is used now until the next request."""
    global _current, _local
    _current = _local = None


def short_name(model: str) -> str:
    """"gemini-3.5-flash-lite" -> "3.5-lite", "gemini-3.8-flash" -> "3.8-flash"."""
    return model.removeprefix("gemini-").replace("-flash-lite", "-lite")


def active_model(chain: list[tuple[str, str, bool]], now: datetime | None = None) -> tuple[str, int, int | None] | None:
    """(model, requests today, limit) to show: the model used now when a request was made in this
    task, else the first enabled Gemini model of the chain that still has quota (all spent: the last
    one, at its limit); None without a Gemini model in the chain."""
    if _current:
        return _current, today(now).get(_current, 0), config.GEMINI_DAILY_LIMITS.get(_current)
    usage = chain_usage(chain, now)
    for model, count, limit in usage:
        if limit is None or count < limit:
            return model, count, limit
    return usage[-1] if usage else None
