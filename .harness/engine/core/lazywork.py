"""A module imported when it is first used (1.8.60): `harness task list` loads what it needs, not every module of the engine. Imports only importlib."""

from __future__ import annotations

import importlib
from typing import Any, Optional


class LazyModule:
    """Stands in for a module that does the work of a command; the real one is imported on first attribute use.

    `name` is relative (".tasklife") when `package` is given. A failed import is marked `harness_load`, so that cli.py says the engine cannot load, as it did at start.
    """

    def __init__(self, name: str, package: Optional[str] = None) -> None:
        self.__dict__["_name"] = name
        self.__dict__["_package"] = package

    def _module(self) -> Any:
        try:
            return importlib.import_module(self.__dict__["_name"], self.__dict__["_package"])
        except Exception as error:  # noqa: BLE001 - a syntax error, a conflict marker, a missing file
            error.harness_load = True  # type: ignore[attr-defined]
            raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self._module(), name)

    def __setattr__(self, name: str, value: Any) -> None:  # a test patches the module through the name used here
        setattr(self._module(), name, value)

    def __delattr__(self, name: str) -> None:
        delattr(self._module(), name)
