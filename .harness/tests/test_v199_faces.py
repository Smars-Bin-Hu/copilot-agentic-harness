"""1.9.9 (the person): the time of each message in Live and the earlier rounds, and who said it at a glance: the person (also New task and "Go on in a new chat"), the agent (its face once
per run, the last words of a finished round marked), a subagent (grey), the board (a centred system line) and the super agent (its own light robot, from the board's record of what it sent)."""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import support  # noqa: F401 - the engine on sys.path
from core import messages, tasks
from modules.task import boardserve, chatlive, chatnew, chatrounds, chatsend, promptsource, superdirect

TASK_DIR = Path(promptsource.__file__).resolve().parent
WEB = TASK_DIR / "web"
TASK = f"{tasks.TASKS_DIR}/faces"


def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


class ShownTests(unittest.TestCase):
    def test_new_task_shows_the_person_s_words_only(self) -> None:
        plan = {"source": "", "name": "n", "kind": "dev", "text": "look at the late orders", "lang": "en"}
        first = chatnew.first_message(plan)
        self.assertEqual(promptsource.source_of(first), promptsource.PERSON)
        self.assertEqual(promptsource.shown(first), "look at the late orders")
        self.assertEqual(promptsource.shown(chatnew.first_message(dict(plan, lang="zh"))), "look at the late orders")  # the [ZH] mark is not shown

    def test_a_first_message_shows_its_words_without_the_skill_call(self) -> None:
        made = superdirect.first_message(None, "a-task", "en", "also check Tuesday")
        self.assertFalse(promptsource.shown(made).startswith("/"))
        self.assertIn("also check Tuesday", promptsource.shown(made))
        self.assertEqual(promptsource.shown("fix the join"), "")  # the person's own words are shown as they are
        self.assertEqual(promptsource.shown(None), "")

    def test_the_board_s_own_move_to_a_new_chat_stays_the_board_s(self) -> None:
        for language in ("en", "zh"):
            for text in ("", "my words"):
                moved = superdirect.first_message(None, "a-task", language, text, brief=True)
                self.assertEqual(promptsource.source_of(moved), promptsource.BOARD, (language, text))
                self.assertEqual(promptsource.source_of(superdirect.first_message(None, "a-task", language, text)), promptsource.PERSON, (language, text))


class SuperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        support.make_root(self.root)
        tasks.task_dir(self.root, TASK).mkdir(parents=True)
        self.at = time.time() - 600
        self.words = superdirect.first_message(None, "faces", "en", "also check Tuesday")
        chatsend.record(self.root, TASK, {"at": iso(self.at), "task": TASK, "kind": "new-chat", "text": self.words, "by": "super"})
        chatsend.record(self.root, TASK, {"at": iso(self.at), "task": TASK, "kind": "send", "text": "Approved: go on", "by": "board"})

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_a_prompt_the_super_agent_sent_is_its_own_within_the_window(self) -> None:
        sent = promptsource.sends(self.root, TASK)
        self.assertEqual([(line["kind"], line["by"]) for line in sent], [("new-chat", "super"), ("send", "board")])
        self.assertEqual(promptsource.origin_of(self.words, self.at + 20, sent), "super")
        self.assertEqual(promptsource.origin_of(self.words, self.at + promptsource.WINDOW[1] + 60, sent), "person")  # the same words much later: the person's "Go on" button
        self.assertEqual(promptsource.origin_of(self.words, None, sent), "person")  # no time: not claimed
        self.assertEqual(promptsource.origin_of("something else the person typed", self.at + 20, sent), "editor")
        self.assertEqual(promptsource.origin_of(self.words, self.at + 20, []), "person")

    def test_one_answer_for_the_report_the_rounds_and_the_live_stream(self) -> None:
        """The three that ask (`perfdata.prompts_of`, `chatrounds._faces`, `vslink.live`) get one word for one prompt: the record first, then the text."""
        relay = messages.text("autorun.relay.text", task=TASK, command="harness")
        chatsend.record(self.root, TASK, {"at": iso(self.at + 100), "task": TASK, "kind": "go", "text": "Plan approved (PLAN.md). Go on with the plan.", "turn": "t-1"})
        chatsend.record(self.root, TASK, {"at": iso(self.at + 200), "task": TASK, "kind": "answer", "text": "yes", "turn": "t-2"})
        chatsend.record(self.root, TASK, {"at": iso(self.at + 300), "task": TASK, "kind": "create", "text": "This task is made from the board.\nWhat to do:\nfix the load"})  # a first message has no turn id
        chatsend.record(self.root, TASK, {"at": iso(self.at + 400), "task": TASK, "kind": "question", "text": "yes"})  # an answer to the agent's question: no prompt
        chatsend.record(self.root, TASK, {"at": iso(self.at + 500), "task": TASK, "kind": "answer", "text": f"Approved: cd {Path.home()}/work; make", "by": "board"})
        sent = promptsource.sends(self.root, TASK)
        said = [("Plan approved (PLAN.md). Go on with the plan.", 100, "relay"), ("yes", 200, "person"), ("This task is made from the board.\nWhat to do:\nfix the load", 297, "create"),
                ("yes", 400, "editor"),  # the line of the record is given once: the same word typed in the editor later is on no line
                ("Approved: cd ~/work; make", 500, "wake"),  # the board's stream keeps the text with the home folder taken out
                (relay, 600, "relay"),  # an autorun relay is on no line of the record: the template says it (the report said "typed in the editor")
                ("/harness-autorun", 700, "relay"), ("please look at the join", 800, "editor")]
        used: set = set()
        report = [promptsource.origin_of(text, self.at + at, sent, used) for text, at, _ in said]
        self.assertEqual(report, [want for _, _, want in said])
        rows = chatrounds._faces(self.root, TASK, [{"at": iso(self.at + at), "head": chatrounds.head_of(text)} for text, at, _ in said])
        whole = chatrounds._faces(self.root, TASK, [{"at": iso(self.at + at), "prompt": text} for text, at, _ in said], "prompt")
        faces = [promptsource.SOURCE_OF[want] for _, _, want in said]
        self.assertEqual(([row["source"] for row in rows], [row["source"] for row in whole]), (faces, faces))
        self.assertEqual(faces, ["board", "person", "person", "person", "board", "board", "board", "person"])
        self.assertEqual(promptsource.origin_of("x", self.at, sent, blocks=["x"]), "harness")  # a reason a Stop hook gave in this chat, whatever the templates say today
        self.assertEqual(set(promptsource.SOURCE_OF.values()), set(promptsource.SOURCES))

    def test_the_rounds_list_and_a_whole_round_say_super(self) -> None:
        rows = [{"at": iso(self.at + 15), "head": chatrounds.head_of(self.words)}, {"at": iso(self.at + 15), "head": "fix the join"}]
        chatrounds._faces(self.root, TASK, rows)
        self.assertEqual([row["source"] for row in rows], [promptsource.SUPER, promptsource.PERSON])
        self.assertIn("also check Tuesday", rows[0]["shown"])
        whole = chatrounds._faces(self.root, TASK, [{"at": iso(self.at + 15), "prompt": self.words}], "prompt")[0]
        self.assertEqual(whole["source"], promptsource.SUPER)

    def test_a_file_that_cannot_be_read_says_nothing(self) -> None:
        self.assertEqual(promptsource.sends(self.root, f"{tasks.TASKS_DIR}/none"), [])
        chatsend.sent_file(self.root, TASK).write_text("not json\n{\"by\": \"super\", \"at\": \"bad\", \"text\": \"x\"}\n", encoding="utf-8")
        self.assertEqual(promptsource.sends(self.root, TASK), [])

    def test_a_press_of_the_super_agent_is_recorded_as_its_own(self) -> None:
        board = type("Fake", (), {"root": self.root})()
        boardserve.PRESSED.by = "super"
        try:
            boardserve.Board.sent(board, TASK, {}, "send", "look again", {}, {"lang": "en"})  # type: ignore[arg-type]
            boardserve.Board.sent(board, TASK, {}, "send", "Approved: go on", {}, {"by": "board"})  # type: ignore[arg-type] - the board's own text keeps its name
        finally:
            boardserve.PRESSED.by = ""
        boardserve.Board.sent(board, TASK, {}, "send", "typed by the person", {}, {})  # type: ignore[arg-type]
        lines = [json.loads(line) for line in chatsend.sent_file(self.root, TASK).read_text(encoding="utf-8").splitlines()][2:]
        self.assertEqual([line.get("by") for line in lines], ["super", "board", None])


class LiveItemTests(unittest.TestCase):
    def test_the_person_s_message_has_its_time_and_new_task_its_words(self) -> None:
        plan = {"source": "", "name": "n", "kind": "dev", "text": "look at the late orders", "lang": "en"}
        turn = {"id": "t1", "startedAt": "2026-12-06T10:02:14Z", "message": {"text": chatnew.first_message(plan), "origin": {"kind": "user"}}}
        item = chatlive.said_item(turn)
        self.assertEqual(item["source"], promptsource.PERSON)
        self.assertEqual(item["shown"], "look at the late orders")
        self.assertEqual(item["t0"], int(datetime(2026, 12, 6, 10, 2, 14, tzinfo=timezone.utc).timestamp() * 1000))
        plain = chatlive.said_item({"id": "t2", "message": {"text": "fix it", "origin": {"kind": "user"}}})
        self.assertNotIn("t0", plain)  # no time known: none shown
        self.assertNotIn("shown", plain)
        self.assertEqual(chatlive.turn_ms({"at": 1765015334}), 1765015334000)
        self.assertEqual(chatlive.turn_ms({"startedAt": "not a time"}), 0)


class PageTests(unittest.TestCase):
    def test_the_faces_and_the_words(self) -> None:
        live = (WEB / "live.js").read_text(encoding="utf-8")
        for needle in ('if (source === "super") return {who: "su"', "superFace", "function paintRuns(list, running)", "paintRuns(feed, running)", "paintRuns(list, false)",
                       'FACES.agentFace("fc-sub")', "FACES.stampOf(rec.at, item.t0)", "item.shown"):
            self.assertIn(needle, live, needle)
        self.assertIn("faceOf(said", (WEB / "rounds.js").read_text(encoding="utf-8"))
        self.assertIn('"sa-mini sa-bot face-super"', (WEB / "superfeed.js").read_text(encoding="utf-8"))  # the Super view's face is the same, from robot.css
        self.assertIn('"tw-sav face-super"', (WEB / "taskwin.js").read_text(encoding="utf-8"))  # the Super tab on the window's rail
        panels = (WEB / "wbpanels.js").read_text(encoding="utf-8")
        self.assertIn("bossHead(sx, sy, sr)", panels)  # the super agent in the graph: the robot's own head, not two drawn eyes
        self.assertIn('"wbp-bot face-super"', panels)  # and at the root of the tree
        self.assertNotIn(".tw-sav .robot .r-head{fill:#2a2d33", (WEB / "taskwin.css").read_text(encoding="utf-8"))
        robot = (WEB / "robot.css").read_text(encoding="utf-8")
        self.assertIn(".face-super .robot{--robot-head:#ffffff;--robot-line:#8c6cc4;--robot-visor:#16171a;--c:#ffffff}", robot)
        css = (WEB / "live.css").read_text(encoding="utf-8")
        for needle in (".fi-text.fi-cont>.fc{visibility:hidden}", ".sys-line::before", ".su-box", ".fc-sub", ".fc-kind svg"):
            self.assertIn(needle, css, needle)
        for language in ("en", "zh"):
            table = messages.table(language)
            for key in ("desk.live.final", "desk.faces.super", "super.name"):
                self.assertIn(key, table, (key, language))


if __name__ == "__main__":
    unittest.main()
