"""One stylesheet per page (1.9.5): `taskhtml.build` joins many CSS files into one, so a class that two of them define as a bare rule (`.x{` or `.x,`) leaks from one to the other.
Found so far: the Subagents window and the Super view (`sa-row`, `sa-opt`, `sa-body`), the head chips of the task page and the chips of the New task form (`tk-chips`),
the summary of the Agent Performance Review page and of the report's part of it (`pf-summary`). The file lists are read from `build` itself, as the page gets them."""

from __future__ import annotations

import re
import unittest
from typing import Callable, Dict, List, Set

import support  # noqa: F401 - puts the engine on the path

from modules.task import taskhtml

ROW = {"task": "a", "name": "a", "status": "open", "kind": "dev", "tier": "full", "state": "waiting", "waiting": "x", "waiting_why": "plan", "waited_s": 5, "brief": None, "report": "", "actions": []}
BARE = re.compile(r"\.([A-Za-z_][\w-]*)")


def css_files(make: Callable[[], str]) -> List[str]:
    """The CSS files, in cascade order, that `make` (a page function of taskhtml) puts into its page."""
    seen: List[str] = []
    original = taskhtml.read

    def spy(name: str) -> str:
        if name.endswith(".css") and name not in seen:
            seen.append(name)
        return original(name)

    taskhtml.read = spy  # type: ignore[assignment]
    try:
        make()
    finally:
        taskhtml.read = original  # type: ignore[assignment]
    return seen


def bare_classes(name: str) -> Set[str]:
    """The classes a file styles on their own: a selector that is only `.x` (with or without a comma list around it)."""
    text = re.sub(r"/\*.*?\*/", "", (taskhtml.WEB / name).read_text(encoding="utf-8"), flags=re.S)
    found: Set[str] = set()
    for block in re.finditer(r"([^{}]+)\{", text):
        if block.group(1).lstrip().startswith("@"):
            continue
        for part in block.group(1).split(","):
            one = BARE.fullmatch(part.strip())
            if one:
                found.add(one.group(1))
    return found


class CssCollisionTests(unittest.TestCase):
    def assert_only_in(self, files: List[str], owner: str, names: Set[str]) -> None:
        self.assertIn(owner, files)
        others: Dict[str, List[str]] = {}
        for name in files:
            if name != owner:
                for cls in bare_classes(name) & names:
                    others.setdefault(cls, []).append(name)
        self.assertEqual(others, {}, f"{owner}: a class it styles is styled bare by another file of the same page")

    def test_the_subagents_window_has_its_own_classes_on_the_board_and_the_task_page(self) -> None:
        mine = bare_classes("subagents.css")
        self.assertTrue({"sgd-row", "sgd-opt", "sgd-body"} <= mine)
        self.assertEqual({cls for cls in mine if cls.startswith("sa-")}, set(), "the Super view owns the sa- prefix")
        for make in (lambda: taskhtml.board_page([ROW], "2026-10-31T00:00:00+00:00", serve={"actions": [], "refresh": 3}),
                     lambda: taskhtml.desk_page({"name": "a"}, {"actions": [], "refresh": 10})):
            self.assert_only_in(css_files(make), "subagents.css", mine)

    def test_the_head_chips_of_the_task_page_are_not_the_chips_of_the_new_task_form(self) -> None:
        files = css_files(lambda: taskhtml.desk_page({"name": "a"}, {"actions": [], "refresh": 10}))
        self.assertIn("tk-hchips", bare_classes("desk.css"))
        self.assertNotIn("tk-chips", bare_classes("desk.css"))
        self.assertIn("tk-chips", bare_classes("forms.css"))
        self.assert_only_in(files, "desk.css", {"tk-hchips"})

    def test_the_frame_check_panel_styles_only_its_own_classes(self) -> None:
        # 1.9.5 step 8 shipped `.fm{position:fixed;left:16px;bottom:16px;max-width:300px}` for the panel: every `.dialog.fm` window (New task, Subagents, the autorun answers) went to the bottom left
        mine = bare_classes("framemeter.css")
        self.assertTrue(mine and all(cls.startswith("pfm") for cls in mine), mine)
        for make in (lambda: taskhtml.board_page([ROW], "2026-10-31T00:00:00+00:00", serve={"actions": [], "refresh": 3}),
                     lambda: taskhtml.desk_page({"name": "a"}, {"actions": [], "refresh": 10})):
            files = css_files(make)
            self.assertIn("framemeter.css", files)
            used = {name: set(re.findall(r"\.([A-Za-z_][\w-]*)", re.sub(r"\{[^{}]*\}", "{}", re.sub(r"/\*.*?\*/", "", (taskhtml.WEB / name).read_text(encoding="utf-8"), flags=re.S)))) for name in files if name != "framemeter.css"}
            self.assertEqual({name: sorted(found & mine) for name, found in used.items() if found & mine}, {})

    def test_the_performance_page_summary_is_not_the_report_summary(self) -> None:
        files = css_files(lambda: taskhtml.perf_page({"name": "a"}))
        self.assertIn("pfp-summary", bare_classes("perfpage.css"))
        self.assert_only_in(files, "perfpage.css", {"pfp-summary"})
        self.assertNotIn("pf-summary", bare_classes("perfpage.css"))


if __name__ == "__main__":
    unittest.main()
