"""What the model calls on the person's own API key cost, estimated (1.10, the CLI way).

Copilot CLI writes `cost: 0` and `aiCreditsStatus: "unavailable"` for a call on a model of the providers file: it does not know the price. So the board counts the tokens of each call
(`session.usage_record` in the session's `events.jsonl`) and multiplies them by a price table. It is an estimate: the real number is in the Anthropic Console.

- `inputTokens` holds the cache reads and the cache writes too. Plain input = inputTokens - cacheReadTokens - cacheWriteTokens.
- A cache write is priced as a 5-minute write (Copilot CLI asks for no longer one). After an idle gap the cache has run out and the next call writes it again: that is in the records, so it is counted.
- A model with a `tiers` entry (Claude Haiku 5.5) costs more when the prompt (inputTokens) is above the tier's `over`.
- A call on a model the table does not have is counted as `unpriced`, never as $0.
- The table: `PRICES` below, changed per model by `board.byok_prices` of the task policy (any layer: company, override). Only the CLI way reads it.
"""

from __future__ import annotations

import datetime as _dt
import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import logs

MILLION = 1_000_000.0

# $ per million tokens. Checked on 2026-12-06 against Anthropic's model reference. in: plain input, out: output, read: cache read, write: 5-minute cache write (1.25 x in).
PRICES: Dict[str, Any] = {
    "checked": "2026-12-06",
    "models": {
        "claude-haiku-5-5": {"in": 0.10, "out": 0.50, "read": 0.01, "write": 0.125,
                             "tiers": [{"over": 100_000, "in": 0.50, "out": 2.50, "read": 0.05, "write": 0.625}]},
        "claude-sonnet-5-5": {"in": 2.0, "out": 10.0, "read": 0.10, "write": 2.50},
        "claude-opus-5-5": {"in": 4.0, "out": 20.0, "read": 0.20, "write": 5.0},
        "claude-fable-5-2": {"in": 8.0, "out": 40.0, "read": 0.20, "write": 10.0},
    },
}

KINDS = ("in", "out", "read", "write")


def table(root: Optional[Path] = None) -> Dict[str, Any]:
    """`PRICES` with `board.byok_prices` of the task policy over it: a model given there replaces the built-in one; `checked` too. A policy that cannot be read: the built-in table."""
    found: Dict[str, Any] = {"checked": PRICES["checked"], "models": dict(PRICES["models"])}
    if root is None:
        return found
    try:
        from . import config

        extra = ((config.load_policy(Path(root), "task").get("board") or {}).get("byok_prices"))
    except Exception:  # noqa: BLE001 - the estimate is a helper: it never stops the board
        return found
    if isinstance(extra, dict):
        models = extra.get("models") if isinstance(extra.get("models"), dict) else {}
        for name, price in models.items():
            if isinstance(price, dict) and all(_num(price.get(kind)) is not None for kind in KINDS):
                found["models"][key_of(name)] = price
        if isinstance(extra.get("checked"), str):
            found["checked"] = extra["checked"]
    return found


def key_of(model: Any) -> str:
    """The table's name of a model: no provider prefix (`anthropic/`), dots as dashes (`claude-haiku-5.5` and `claude-haiku-5-5` are one model), lower case."""
    name = str(model or "").strip().lower()
    name = name.rsplit("/", 1)[-1]
    return name.replace(".", "-")


def price_of(prices: Dict[str, Any], model: Any) -> Optional[Dict[str, Any]]:
    """The price of a model, or None. A dated id (`claude-haiku-5-5-20261001`) takes the price of the longest name it starts with."""
    models = prices.get("models") or {}
    name = key_of(model)
    if name in models:
        return models[name]
    best = max((known for known in models if name.startswith(known + "-")), key=len, default="")
    return models.get(best) if best else None


def on_key(usage: Dict[str, Any]) -> bool:
    """Was this call billed to the person's API key? Copilot CLI says it has no credits for it (`aiCreditsStatus: unavailable`), names it "(API key)", or the model id has a provider prefix."""
    return (usage.get("aiCreditsStatus") == "unavailable" or "(API key)" in str(usage.get("modelDisplayName") or "")
            or "/" in str(usage.get("model") or ""))


def _num(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def tokens_of(usage: Dict[str, Any]) -> Optional[Dict[str, int]]:
    """`{in, out, read, write}` of one call, or None when the record does not give its input and output. Missing cache numbers count as 0."""
    sent, out = _num(usage.get("inputTokens")), _num(usage.get("outputTokens"))
    if sent is None or out is None:
        return None
    read, write = _num(usage.get("cacheReadTokens")) or 0.0, _num(usage.get("cacheWriteTokens")) or 0.0
    return {"in": int(max(0.0, sent - read - write)), "out": int(out), "read": int(read), "write": int(write), "prompt": int(sent)}


def call_usd(usage: Dict[str, Any], prices: Dict[str, Any]) -> Optional[float]:
    """The estimated $ of one call on the API key, or None when its model has no price or its tokens are not given."""
    count = tokens_of(usage)
    price = price_of(prices, usage.get("model"))
    if count is None or price is None:
        return None
    for tier in sorted(price.get("tiers") or [], key=lambda one: -float(one.get("over") or 0)):
        if isinstance(tier, dict) and count["prompt"] > float(tier.get("over") or 0):
            price = tier
            break
    return sum(count[kind] * float(price[kind]) for kind in KINDS) / MILLION


class Tally:
    """The sum of several calls on the API key: `usd` of the priced ones, how many had no price (`unpriced`)."""

    def __init__(self) -> None:
        self.usd, self.calls, self.unpriced = 0.0, 0, 0

    def add(self, usage: Dict[str, Any], prices: Dict[str, Any]) -> None:
        if not on_key(usage):
            return
        self.calls += 1
        spent = call_usd(usage, prices)
        if spent is None:
            self.unpriced += 1
        else:
            self.usd += spent

    def out(self) -> Dict[str, Any]:
        """`{usd, calls, unpriced}`; `usd` is None when no call had a price."""
        return {"usd": round(self.usd, 6) if self.calls > self.unpriced else None, "calls": self.calls, "unpriced": self.unpriced}


# --- the month ------------------------------------------------------------------------------------------------------------

_SEEN: Dict[str, Tuple[Tuple[int, int], List[Tuple[str, Dict[str, Any]]]]] = {}  # events file -> ((mtime_ns, size), [(timestamp, usage) of each call on the key])
_SEEN_LOCK = threading.Lock()


def _calls_in(path: Path) -> List[Tuple[str, Dict[str, Any]]]:
    """The calls on the API key an events file records, read again only when the file changed. A file that cannot be read gives none."""
    try:
        stat = path.stat()
    except OSError:
        return []
    mark = (stat.st_mtime_ns, stat.st_size)
    with _SEEN_LOCK:
        kept = _SEEN.get(str(path))
    if kept and kept[0] == mark:
        return kept[1]
    found: List[Tuple[str, Dict[str, Any]]] = []
    try:
        with open(path, "rb") as handle:
            for raw in handle:
                if b'"session.usage_record"' not in raw:
                    continue
                try:
                    record = json.loads(raw.decode("utf-8", "replace"))
                    usage = record["data"]["usage"]
                except (ValueError, KeyError, TypeError):
                    continue
                if isinstance(usage, dict) and on_key(usage):
                    keep = {key: usage.get(key) for key in ("model", "modelDisplayName", "aiCreditsStatus", "inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens")}
                    found.append((str(record.get("timestamp") or ""), keep))
    except OSError:
        return []
    with _SEEN_LOCK:
        _SEEN[str(path)] = (mark, found)
    return found


USAGE_KEPT = "usage-kept"  # in the board's Copilot home: the model calls of a deleted session no task owns (`runtimeclean`), one file per session


def event_files(home: Path) -> Iterable[Path]:
    try:
        yield from sorted((home / "session-state").glob("*/events.jsonl"))
    except OSError:
        return


def usage_files(root: Path, home: Path) -> List[Path]:
    """Every record of model calls on the CLI way, one per session: the session's own `events.jsonl` while it is there, else the copy kept when the clean-up deleted it
    (a task's `.task/cli-usage/<session>.jsonl`, or `usage-kept/<session>.jsonl` of the home for a chat no task owns)."""
    found: Dict[str, Path] = {}
    try:
        for path in event_files(home):
            found.setdefault(path.parent.name, path)
        from .tasks import TASKS_DIR  # local: tasks is the bigger module
        for path in sorted((Path(root) / TASKS_DIR).glob("*/" + logs.TASK_USAGE + "/*.jsonl")) + sorted((home / USAGE_KEPT).glob("*.jsonl")):
            found.setdefault(path.stem, path)
    except OSError:
        pass
    return list(found.values())


def sessions_spend(root: Path, home: Path, task_dir: Path, sessions: Iterable[str]) -> Dict[str, Any]:
    """What the calls of a task's sessions cost on the API key, estimated: `{usd, calls, unpriced}` (`Tally.out`). Each session from its own record, else from the task's copy. Never raises."""
    tally = Tally()
    try:
        prices = table(root)
        for session in sessions:
            if logs.safe_name(session) != session:
                continue
            own = home / "session-state" / session / "events.jsonl"
            path = own if own.is_file() else logs.task_usage_path(task_dir, session)
            for _stamp, usage in _calls_in(path):
                tally.add(usage, prices)
    except Exception:  # noqa: BLE001 - a helper: the report shows no sum rather than break
        return Tally().out()
    return tally.out()


def month(root: Path, home: Path, now: Optional[float] = None, files: Optional[Iterable[Path]] = None) -> Dict[str, Any]:
    """What the calls on the API key cost this calendar month (local time), from the chats in Copilot CLI's home of the board:
    `{usd, calls, unpriced, chats, since, checked}`. `chats`: the chats with at least one such call this month. Never raises."""
    moment = _dt.datetime.fromtimestamp(now if now is not None else time.time()).astimezone()
    start = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    prices = table(root)
    tally, chats = Tally(), 0
    try:
        for path in (files if files is not None else usage_files(root, home)):
            used = False
            for stamp, usage in _calls_in(path):
                at = _when(stamp)
                if at is None or at < start:
                    continue
                tally.add(usage, prices)
                used = True
            chats += int(used)
    except Exception:  # noqa: BLE001 - a helper: the card shows no number rather than break
        return {"usd": None, "calls": 0, "unpriced": 0, "chats": 0, "since": start.date().isoformat(), "checked": prices["checked"]}
    return {**tally.out(), "chats": chats, "since": start.date().isoformat(), "checked": prices["checked"]}


def _when(stamp: str) -> Optional[_dt.datetime]:
    if not stamp:
        return None
    try:
        return _dt.datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None
