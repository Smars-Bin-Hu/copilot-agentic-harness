"""1.9.7, the board's front end (list, New task, top bar, Super), found in the walk of 1.9.6 and by the person.

The pages are checked as files (no browser here; the lab walk of each is in the goal's evidence folder); the models line is run for real."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict
from unittest import mock

import support  # noqa: F401 - the engine on sys.path
from modules.task import ready, vslink

import test_board_enter as enter
from taskcase import TaskCase

WEB = Path(__file__).resolve().parent.parent / "engine" / "modules" / "task" / "web"
CORE = Path(__file__).resolve().parent.parent / "engine" / "core"


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


class LateLink(enter.StubLink):
    """The host answered no models, and the token was handed long ago."""

    def __init__(self, read: bool) -> None:
        super().__init__(enter.UP, {"models": 0, "read": read})

    def signin_state(self) -> Dict[str, Any]:
        return {"state": "handed", "login": "", "ago": 99.0}


def setUpModule() -> None:  # noqa: N802 - gh is signed in (test_board_enter's own way)
    enter.setUpModule()


def tearDownModule() -> None:  # noqa: N802 - Python 3.9 runs the module cleanups only for a module that has a tearDownModule (later versions always), and pytest only through it: without it the signed-in gh stayed for every file run after this one in the same process
    unittest.case.doModuleCleanups()


class ModelsLineTests(TaskCase):
    def test_no_model_is_refused_only_when_the_host_was_read(self) -> None:
        waiting = enter.settled(ready.Ready(self.root, LateLink(read=False), enter.clean))
        self.assertEqual((enter.line(waiting, "copilot")["state"], enter.line(waiting, "copilot")["why"]), ("wait", "models"))  # the cache was emptied by a lost connection and not read again: nothing said "no"
        refused = enter.settled(ready.Ready(self.root, LateLink(read=True), enter.clean))
        self.assertEqual((enter.line(refused, "copilot")["state"], enter.line(refused, "copilot")["why"]), ("fail", "refused"))  # the host answered with no model: the red line stays

    def test_the_link_says_whether_the_list_was_read_and_a_lost_connection_clears_that(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            link = vslink.VsLink(Path(tmp), enabled=True)
            self.assertEqual(link.copilot(), {"models": 0, "read": False})
            link.models_read = True
            self.assertTrue(link.copilot()["read"])
        text = (Path(vslink.__file__)).read_text(encoding="utf-8")
        gone = text[text.index("self.models = []\n                    self.models_off = []"):]
        self.assertIn("self.models_read = False", gone[:200])


class RowTests(unittest.TestCase):
    def test_a_waiting_row_with_no_chat_and_no_button_gets_go_on_in_a_new_chat(self) -> None:
        board = source("board.js")
        at = board.index("if (!main && needs(row) && row.status === \"open\") {")
        block = board[at:board.index("if (main && hot && !main.getAttribute(\"title\")", at)]
        self.assertIn('else if (newChatNow(row) || (live && guardNewChat(row))) main = goOnButton(row.name, "br-main");', block)
        self.assertIn('chatGone(row) && row.chat.why', block)  # the chat is out of reach for another reason: the same button, grey, with the reason
        self.assertIn('t("board.vs.why." + row.chat.why)', block)


class HoverTests(unittest.TestCase):
    def test_a_card_waits_for_the_pointer_to_move_after_a_window_opens_or_esc_closes_a_card(self) -> None:
        common = source("common.js")
        self.assertIn("function hush()", common)
        self.assertIn("if (hushed) { if (movedFrom(hushed, event)) hushed = null; else return; }", common)  # pointer over with no move: no card
        self.assertIn('if (event.key === "Escape" && cur) { hush(); close(); }', common)
        self.assertIn("const api = {quietly, hush,", common)
        self.assertIn("HOVER.hush()", source("serve.js"))  # every window


class OffWorkTests(unittest.TestCase):
    def test_the_sun_under_the_pointer_does_not_act_while_the_undo_ring_runs(self) -> None:
        board = source("board.js")
        self.assertIn('if (action === "onwork" && lineState && lineState.kind === "off") { node.disabled = true;', board)
        self.assertIn("fadeTimer = setTimeout(() => lineOff(true), 450);", board)  # drawn again, ready, when the line ends
        self.assertIn("HOVER.hush()", board[board.index("node.addEventListener(\"click\", () => {\n        if (!canShift)"):])
        for name in ("en", "zh"):
            texts = json.loads((CORE / f"messages.{name}.json").read_text(encoding="utf-8"))
            self.assertIn("board.onwork.wait", texts)
        en = json.loads((CORE / "messages.en.json").read_text(encoding="utf-8"))
        self.assertIn("running", en["board.shift.left"])  # "1 left" said nothing: it is what the board left running


class SuperTests(unittest.TestCase):
    def test_the_held_card_has_its_shield_and_keeps_it_when_the_card_is_drawn_again(self) -> None:
        text = source("super.js")
        self.assertIn("HELD_WHYS.includes(item.why) || heldCall(rowFor(item.task)) ? heldMark(11) : null", text)
        self.assertIn("entry.why.replaceChildren(...whyNodes(item));", text)  # textContent wiped the dot
        self.assertNotIn("entry.why.textContent = whyText(item)", text)

    def test_the_age_of_a_wait_counts_on_between_polls(self) -> None:
        text = source("super.js")
        self.assertIn("Status.every(tickWaited)", text)
        self.assertIn("entry.waited_s + (Date.now() - (entry.waitedAt || Date.now())) / 1000", text.replace("entry.item.waited_s", "entry.waited_s"))

    def test_robots_are_made_once_for_what_they_show(self) -> None:
        text = source("super.js")
        self.assertEqual(text.count("PET.face("), 1)  # the cache (1.9.19: the one-line words of a task no longer draw their own)
        self.assertIn('faceFor("t:" + mate.task,', text)
        self.assertIn('faceFor("b:" + item.task, "you"', text)
        self.assertIn("MATE_QUIET.has(key)", text)  # the version stamp of a state is no change of the picture
        backlog = text[text.index("    function drawBacklog() {"):]
        backlog = backlog[:backlog.index("applyFilter();\n    }")]
        self.assertLess(backlog.index("if (sig === backlog.dataset.sig)"), backlog.index("h(\"button\", {type: \"button\", class: \"sa-bl"))  # no line (and no robot) is made before the sign is compared


class RuntimeTests(unittest.TestCase):
    def test_narrow_rows_have_equal_columns_and_a_label_on_each_value(self) -> None:
        css, js = source("wbpanels.css"), source("wbpanels.js")
        narrow = css[css.index("@media (max-width:640px)"):]
        self.assertIn("grid-template-columns:repeat(4,minmax(0,1fr))", narrow)
        self.assertNotIn("justify-content:space-between", narrow)
        self.assertIn("[data-l]::before{content:attr(data-l)", narrow)
        for key in ("waited", "worked", "credits", "ctx"):
            self.assertIn(f'"super.rt.col.{key}")', js[js.index("const lab = "):js.index("function runtimeNode")])


if __name__ == "__main__":
    unittest.main()
