"""1.9.x: which pages look at the board. Memory only, for the state hub's timers: they run only while a page is connected and in front.

A page is a browser page that holds the board's stream (or, when the stream is down, polls `/api/state`) and says whether it is in front (`visible`: the page's own word, from `visibilityState`). A page that does
not say (an older client, a test) counts as in front. `watching()` is true when at least one page is connected and in front. When one comes in front (it connects, or the person comes back to the tab) `on_view`
is called, so the hub makes one scan; the hub puts many calls in a short time into one.

This is what the board shows and when it looks, never what decides whether a call is allowed: the gate and the hooks must not read it."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Optional

POLL_KEEP_S = 45.0  # a page that polls (its stream is down) counts this long after its last poll (a poll holds up to 25 s)
STREAM_GRACE_S = 5.0  # a page whose stream just ended counts this long: it connects again at once when the protocol asks for it
MAX_PAGES = 200  # a bound on what a page that makes up names can cost
NAME_MAX = 64


def page_id(value: Any) -> str:
    """The page's name from a request body: a short string, or "" (the caller then makes one for that connection)."""
    return value[:NAME_MAX] if isinstance(value, str) and value.strip() else ""


class Looks:
    def __init__(self, clock: Callable[[], float] = time.monotonic, on_view: Optional[Callable[[], Any]] = None) -> None:
        self.clock = clock
        self.on_view = on_view
        self.lock = threading.Lock()
        self.pages: Dict[str, Dict[str, Any]] = {}  # name -> {"visible", "streams", "at"}
        self.came = 0  # how many times a page came in front (the meter)

    def _counts(self, entry: Dict[str, Any], now: float) -> bool:
        return bool(entry["visible"]) and (entry["streams"] > 0 or now - entry["poll_at"] < POLL_KEEP_S or now - entry["gone_at"] < STREAM_GRACE_S)

    def watching(self) -> bool:
        """True when a page is connected and in front. Memory and one lock, a few operations."""
        now = self.clock()
        with self.lock:
            return any(self._counts(entry, now) for entry in self.pages.values())

    def _fire(self) -> None:
        self.came += 1
        callback = self.on_view
        if callback is not None:
            try:
                callback()
            except Exception:  # noqa: BLE001 - telling the hub is a help
                pass

    def _prune(self, now: float) -> None:
        for name in [name for name, entry in self.pages.items() if entry["streams"] <= 0 and now - entry["at"] >= POLL_KEEP_S]:
            del self.pages[name]
        while len(self.pages) > MAX_PAGES:  # the oldest go first: a flood of names costs a page that looks nothing but its own count
            del self.pages[min(self.pages, key=lambda name: self.pages[name]["at"])]

    def seen(self, name: str, visible: bool, stream: bool = False, poll: bool = False, number: Any = None) -> bool:
        """A page's word: it is here (`stream`: it just opened its stream, `poll`: it just polled) or it says whether it is in front. True when it came in front (it was not counted a moment ago and is now).
        `number`: the page numbers its words (1.9.x); one older than the newest seen is late (two requests of a busy board may be answered out of order) and does not change whether the page is in front."""
        now = self.clock()
        with self.lock:
            self._prune(now)
            entry = self.pages.get(name)
            was = entry is not None and self._counts(entry, now)
            if entry is None:
                entry = self.pages[name] = {"visible": visible, "streams": 0, "at": now, "poll_at": -1e9, "gone_at": -1e9, "n": -1}
            late = isinstance(number, int) and not isinstance(number, bool) and number < entry.get("n", -1)
            if isinstance(number, int) and not isinstance(number, bool) and not late:
                entry["n"] = number
            if not late:
                entry["visible"] = bool(visible)
            entry["at"] = now
            if stream:
                entry["streams"] += 1
            if poll:
                entry["poll_at"] = now
            came = self._counts(entry, now) and not was
        if came:
            self._fire()
        return came

    def gone(self, name: str) -> None:
        """A stream of this page ended."""
        with self.lock:
            entry = self.pages.get(name)
            if entry is not None:
                entry["streams"] = max(0, entry["streams"] - 1)
                entry["gone_at"] = entry["at"] = self.clock()

    def info(self) -> Dict[str, Any]:
        now = self.clock()
        with self.lock:
            return {"pages": len(self.pages), "in_front": sum(1 for entry in self.pages.values() if self._counts(entry, now)), "came": self.came}
