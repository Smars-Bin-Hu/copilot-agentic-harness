"""evalcheck subscribes to no event: it only reads what other modules wrote. `eval list` and `eval check` say what is wrong with the scenario files."""

from __future__ import annotations

from typing import Optional

from core.context import Context
from core.events import Decision, HookEvent

NAME = "evalcheck"


def handle(event: HookEvent, ctx: Context) -> Optional[Decision]:
    return None

