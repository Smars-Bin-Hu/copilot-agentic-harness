"""A task and a team folder for the publishing tests (no `test_` prefix: it holds no tests)."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Dict, List

from taskcase import SESSION, TaskCase

from core import teamfolder


class TeamCase(TaskCase):
    """`self.team` is an empty folder outside the harness; `use_team()` sets it. The person is Alex."""

    def setUp(self) -> None:
        super().setUp()
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.team = Path(holder.name) / "team"
        self.team.mkdir()
        self.shelf = Path(holder.name) / "archive"
        self.user_settings({})

    def user_settings(self, more: Dict[str, Any]) -> None:
        (self.root / ".harness" / "policies" / "user.override.json").write_text(json.dumps({"name": "Alex", **more}), encoding="utf-8")

    def use_team(self, folder: Any = None) -> None:
        teamfolder.remember(self.root, str(self.team if folder is None else folder))  # what else was set stays

    def own(self) -> Path:
        return self.team / teamfolder.read_state(self.root)["folder"]

    def card(self, name: str) -> Dict[str, Any]:
        return json.loads((self.own() / name / "card.json").read_text(encoding="utf-8"))

    def rows(self) -> List[Dict[str, Any]]:
        return json.loads((self.own() / "index.json").read_text(encoding="utf-8"))["tasks"]

    def published(self) -> Dict[str, int]:
        """Every file in the team folder -> its modification time."""
        return {path.relative_to(self.team).as_posix(): path.stat().st_mtime_ns for path in sorted(self.team.rglob("*")) if path.is_file()}

    def turn_ends(self) -> None:
        self.prompt("go on", SESSION)
        from support import payload

        self.hook(payload("Stop", SESSION))
