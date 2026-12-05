"""The frame check (1.9.5): `?perf=1` shows a panel that measures the frame time of the page for 10 s. Off without the parameter, nothing is sent, texts in both languages."""

from __future__ import annotations

import json
import re
import unittest

import support  # noqa: F401 - puts the engine on the path

from core import messages
from modules.task import taskhtml

WEB = taskhtml.WEB
CORE = taskhtml.WEB.parent.parent.parent / "core"
ROW = {"task": "a", "name": "a", "status": "open", "kind": "dev", "tier": "full", "state": "waiting", "waiting": "x", "waiting_why": "plan", "waited_s": 5, "brief": None, "report": "", "actions": []}


class FrameMeterTests(unittest.TestCase):
    def source(self) -> str:
        return (WEB / "framemeter.js").read_text(encoding="utf-8")

    def test_the_served_pages_carry_the_meter_and_its_style(self) -> None:
        pages = (taskhtml.board_page([ROW], "2026-10-31T00:00:00+00:00", serve={"actions": [], "refresh": 3}), taskhtml.desk_page({"name": "a"}, {"actions": [], "refresh": 10}))
        for page in pages:
            self.assertIn("const FRAMES = (function", page)
            self.assertIn(".pfm{position:fixed", page)

    def test_a_page_on_disk_has_no_meter(self) -> None:
        page = taskhtml.board_page([ROW], "2026-10-31T00:00:00+00:00")
        self.assertNotIn("const FRAMES", page)

    def test_it_does_nothing_without_the_parameter(self) -> None:
        source = self.source()
        self.assertIn('get("perf") === "1"', source)
        self.assertIn("if (wanted()) open();", source)
        self.assertEqual(len(re.findall(r"document\.body\.append|\.append\(panel", source)), 1)  # the only place it touches the page, inside open()

    def test_nothing_is_sent_and_no_timer_runs(self) -> None:
        source = self.source()
        for word in ("fetch(", "XMLHttpRequest", "sendBeacon", "SERVE.", "WebSocket", "setInterval", "setTimeout", "localStorage"):
            self.assertNotIn(word, source, word)

    def test_every_text_it_uses_is_in_both_languages(self) -> None:
        used = set(re.findall(r't\("(ui\.frames\.[a-z0-9.]+)"', self.source()))
        self.assertTrue(used)
        for language in ("en", "zh"):
            table = json.loads((CORE / f"messages.{language}.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(key for key in used if key not in table), [], language)
            self.assertIn("ui.frames.title", messages.fresh_table(language))
        zh = json.loads((CORE / "messages.zh.json").read_text(encoding="utf-8"))
        self.assertTrue(re.search(r"[一-鿿]", zh["ui.frames.hint"]))


if __name__ == "__main__":
    unittest.main()
