"""Values worked out once in one judgment of a tool call (hook concurrency, step 37).

The gate asked for the same things many times while it judged one tool call: the folder of the company's knowledge base (`targets.company_folder`) some 40 times for one terminal command, each
time reading the target policy and resolving every knowledge base folder; the resolved root of the workspace a few times; a policy several times. On a computer whose virus check looks at every
file that is opened or stat'ed, each of those costs. Inside `judgment()` such a value is worked out at the first ask and given again for the rest of the judgment; outside it (a page, the command
line, a prompt or a session start, which may install or update tool packs while they run) `value` works it out every time, as before.

Only for values that nothing in the judgment of a tool call changes (policies, the list of knowledge bases, resolved paths of the workspace). Per thread: the judging service judges different
sessions in different threads at once, and each judgment has its own values. A value that raised is not kept: the next ask raises again.
"""

from __future__ import annotations

import contextlib
import threading
from typing import Any, Callable, Dict, Hashable, Iterator, Optional

_scope = threading.local()


@contextlib.contextmanager
def judgment() -> Iterator[None]:
    """One judgment: values asked for in it are worked out once. Nested: the outer judgment's values are kept."""
    outer: Optional[Dict[Hashable, Any]] = getattr(_scope, "kept", None)
    if outer is None:
        _scope.kept = {}
    try:
        yield
    finally:
        if outer is None:
            _scope.kept = None


def active() -> bool:
    return getattr(_scope, "kept", None) is not None


def value(key: Hashable, make: Callable[[], Any]) -> Any:
    """`make()`, once per judgment for `key`; every time outside one. Callers that change what they get must copy it (`load_policy` does)."""
    kept: Optional[Dict[Hashable, Any]] = getattr(_scope, "kept", None)
    if kept is None:
        return make()
    if key not in kept:
        kept[key] = make()
    return kept[key]


def realpath(text: str) -> str:
    """`procenv.realpath(text)` once per judgment: for the root of the workspace."""
    from . import procenv

    return value(("realpath", text), lambda: procenv.realpath(text))
