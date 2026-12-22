"""1.7.20: a small ticket chore is a Q&A task (its writes still go through the gate; the close tells of a held one), tickets can be linked from the New task window and the task page,
and a connection named in a prompt brings its fields."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from test_outbox import OutboxCase, COMMENT
from taskcase import TaskCase

from core import toolpacks
from modules.task import boardserve, chatnew, task as task_ops, tasklife
from modules.task.common import CommandError

import support  # noqa: F401
from test_toolpacks import make


class QaChore(OutboxCase):
    def test_a_write_in_a_qa_task_is_held_and_the_close_tells_of_it(self) -> None:
        self.new(kind="qa")
        refused = self.term(COMMENT)
        self.assertEqual(refused["permissionDecision"], "deny")
        self.assertEqual(len(self.drafts()), 1, "held, with a draft, in a light task as in a full one")
        done = task_ops.close(self.root, "job1", check_todo=False)
        self.assertIn(task_ops.say("task.close.held", count=1, name="job1"), done["next"])

    def test_a_close_with_nothing_held_says_nothing_of_it(self) -> None:
        self.new(kind="qa")
        self.assertNotIn("next", task_ops.close(self.root, "job1", check_todo=False))


class Links(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        toolpacks.add(self.root, str(make(Path(holder.name) / "tracker", links={"trk": {"label": "Ticket", "type": "tracker", "url": "https://tracker.example.org/{org}/item/{id}"}})))
        self.new()

    def test_the_link_types_come_from_the_installed_tool_packs(self) -> None:
        self.assertEqual(toolpacks.link_types(self.root), [{"type": "trk", "label": "Ticket", "toolpack": "tracker", "id": "", "example": ""}])  # (1.7.38, F1 L6) a pack that gives no `id` or `example` leaves them empty

    def test_the_new_task_window_takes_several_tickets_and_checks_each(self) -> None:
        self.assertEqual(chatnew.links_of({"links": "trk:42, ado:300100  trk:42"}), ["trk:42", "ado:300100"])
        self.assertEqual(chatnew.links_of({}), [])
        self.assertEqual(chatnew.links_of({"links": ["trk:1"]}), ["trk:1"])
        for bad in ("nonsense", "TRK:1", "trk:", "trk:a b"):
            with self.assertRaises(CommandError):
                chatnew.links_of({"links": bad.replace("a b", "a|b")})
        with self.assertRaises(CommandError):
            chatnew.links_of({"links": " ".join(f"t:{n}" for n in range(chatnew.MAX_LINKS + 1))})
        with self.assertRaises(CommandError):
            chatnew.links_of({"links": 5})

    def test_the_first_message_asks_the_agent_to_link_them(self) -> None:
        plan = {"name": "n", "kind": "qa", "source": "", "text": "Read it.", "lang": "en", "links": ["trk:42"], "domains": [], "domain_choice": False}
        self.assertIn("Tickets to link: trk:42", chatnew.first_message(plan))
        self.assertNotIn("Tickets to link", chatnew.first_message(dict(plan, links=[])))

    def test_the_page_adds_and_takes_away_a_link_with_one_click(self) -> None:
        board = boardserve.Board(self.root, False, 8798, ["task link"])
        self.assertEqual(board.act("task link", "job1", "act", env_name="trk:42", who="on")["links"], ["trk:42"])
        self.assertEqual(board.act("task link", "job1", "act", env_name="trk:42", who="off")["links"], [])
        with self.assertRaises(CommandError):
            board.act("task link", "job1", "act", env_name="nonsense", who="on")
        with self.assertRaises(CommandError):
            boardserve.Board(self.root, False, 8798, ["pause"]).act("task link", "job1", "act", env_name="trk:42", who="on")
        self.assertIn("task link", json.loads((self.root / ".harness/policies/task.json").read_text())["board"]["actions"])


class HeldCallCard(TaskCase):
    """1.7.20 (⑫): the tests' pack's (demotracker) `say` and `body` make the card of a held comment: a sentence, the text it writes, the raw command folded away."""

    def setUp(self) -> None:
        super().setUp()
        from support import FIXTURE_PACKS

        toolpacks.add(self.root, str(FIXTURE_PACKS / "demotracker"))  # the tests' pack, added from its folder the way a person tries one
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"demo": {"type": "demotracker", "env": "none", "project": "DEMO"}}}), encoding="utf-8")
        self.new(kind="qa")
        for ref in ("demo:7", "demo:9"):
            tasklife.link(self.root, "job1", ref, True)  # a write names an item the task is linked to
        tasklife.set_allow(self.root, "job1", "links", False, interactive=True)  # smars-beta opens a linked ticket at once; the person closed them, so a write is held
        (self.task / "notes.md").write_text("Checked the load.\nAll good.\n", encoding="utf-8")

    def held(self, command: str) -> dict:
        from support import pre_tool
        from modules.task import taskdesk

        data = pre_tool("sess-main", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        self.assertEqual(self.hook(data)["permissionDecision"], "deny")
        return taskdesk.outbox_view(self.root, f"{tasks_dir()}/job1")[-1]  # the newest

    def test_a_comment_from_a_file_shows_the_sentence_and_the_file(self) -> None:
        relative = self.task.relative_to(self.root).as_posix() + "/notes.md"
        card = self.held(f"demotracker --project DEMO comment 7 --file {relative}")
        self.assertEqual(card["say"], "给工单 7 加评论")  # the tests run in zh (support.py): the pack's say text has both languages (1.7.30)
        self.assertEqual((card["body"]["from"], card["body"]["lines"], card["body"]["text"]), ("file", 2, "Checked the load.\nAll good.\n"))

    def test_the_facts_a_type_shows_are_on_the_card(self) -> None:
        """1.7.25 (K11): `show` of the type (the sample's `state`) reaches the card of a held call; the page draws every fact it is given."""
        card = self.held("demotracker --project DEMO set-state 7 Done")
        self.assertEqual((card["facts"]["ticket"], card["facts"]["state"]), ("7", "Done"))

    def test_a_bare_file_name_is_found_from_the_repository_root_as_the_program_finds_it(self) -> None:
        """1.7.23 (R2 #2): `--file notes.md` showed the task's notes.md as the text, and the program, run from the repository root, found no such file."""
        card = self.held("demotracker --project DEMO comment 7 --file notes.md")
        self.assertTrue(card["body"]["missing"])
        self.assertEqual(card["body"]["text"], "")

    def test_a_file_named_by_a_shell_variable_is_not_said_to_be_missing(self) -> None:
        """Walk of 2026-12-21: the card said in red that the command will fail, and it wrote the comment."""
        card = self.held('f="notes.md" && demotracker --project DEMO comment 7 --file $f')
        self.assertTrue(card["body"]["variable"])
        page = (support.REPO / ".harness" / "engine" / "modules" / "task" / "web" / "callview.js").read_text(encoding="utf-8")
        self.assertLess(page.index("if (body.variable)"), page.index("if (body.missing)"))

    def test_a_comment_as_text_and_a_comment_after_the_id(self) -> None:
        card = self.held('demotracker --project DEMO comment 7 --text "PR \\"12\\" merged"')
        self.assertEqual(card["body"], dict(card["body"], text='PR "12" merged', **{"from": "text"}))

    def test_a_path_from_the_repository_root_and_a_full_path_are_found_and_a_line_break_in_text_is_one(self) -> None:
        relative = self.task.relative_to(self.root).as_posix() + "/notes.md"  # the agent's terminal starts at the repository root
        card = self.held(f"demotracker --project DEMO comment 7 --file {relative}")
        self.assertEqual((card["body"].get("missing"), card["body"]["lines"]), (None, 2))
        card = self.held(f"demotracker --project DEMO comment 7 --file {self.task / 'notes.md'}")
        self.assertEqual((card["body"].get("missing"), card["body"]["lines"]), (None, 2))
        card = self.held('demotracker --project DEMO comment 7 --text "one\\ntwo \\"q\\""')
        self.assertEqual(card["body"]["text"], 'one\ntwo "q"')

    def test_the_text_is_read_as_the_shell_passes_it_on_and_then_as_the_program_reads_it(self) -> None:
        """1.7.25 (R4 K8): `"a\\\\nb"` was shown as one line `a\\nb`; the shell hands `a\\nb` on and the program writes two lines.
        1.7.38: only `\\n` is a line break and `\\\\` one backslash; a tab escape, a Windows path and a regular expression stay as written."""
        from modules.task import cmdview

        rules = [{"pattern": r'--text\s+"((?:[^"\\]|\\.)*)"', "from": "text"}, {"pattern": r"--text\s+'([^']*)'", "from": "text"}]
        for written, text in (('"a\\nb"', "a\nb"), ('"a\\\\nb"', "a\nb"), ("'a\\nb'", "a\nb"), ('"say \\"hi\\""', 'say "hi"'), ('"cost \\$5"', "cost $5"), ('"x\\ty"', "x\\ty"), ("'a\\\\nb'", "a\\nb"),
                              ("'C:\\temp\\data'", "C:\\temp\\data"), ('"C:\\\\temp\\\\data"', "C:\\temp\\data"), ("'\\d+\\s'", "\\d+\\s"), ("'one\\\\two'", "one\\two")):
            body = cmdview.body_of(f"comment 7 --text {written}", rules, None)
            self.assertEqual(body["text"], text, written)
            self.assertEqual(body["lines"], text.count("\n") + 1, written)

    def test_a_file_that_is_not_in_the_task_is_marked_not_read(self) -> None:
        card = self.held("demotracker --project DEMO comment 7 --file ../../outside.md")
        self.assertTrue(card["body"]["missing"])
        self.assertEqual(card["body"]["text"], "")

    def test_a_long_file_is_cut_and_a_call_without_words_has_none(self) -> None:
        from modules.task import cmdview

        (self.task / "big.md").write_text("line\n" * 5000, encoding="utf-8")
        big = self.held("demotracker --project DEMO comment 7 --file " + self.task.relative_to(self.root).as_posix() + "/big.md")["body"]
        self.assertEqual((len(big["text"]), big["lines"], big["cut"]), (cmdview.BODY_CHARS, 5000, True))
        self.assertEqual(self.held("demotracker --project DEMO set-state 9 Done")["say"], "把工单 9 改成 Done")

    def test_the_rules_are_checked_when_the_type_is_read(self) -> None:
        from core import connections
        from core import systems

        kind = dict(connections.types(self.root)["demotracker"])
        self.assertEqual(connections.type_problems(kind), [])
        self.assertTrue(any("bad pattern" in item for item in connections.type_problems(dict(kind, say=[{"pattern": "(", "text": "x"}]))))
        self.assertTrue(any("from" in item for item in connections.type_problems(dict(kind, body=[{"pattern": "a(b)", "from": "net"}]))))
        self.assertTrue(systems.validate({"x": {"reach": {"cli": "x"}, "body": [{"pattern": "(a)", "from": "net"}]}}))
        self.assertEqual(systems.validate({"x": {"reach": {"cli": "x"}, "say": [{"pattern": "(a)", "text": "t {1}"}], "body": [{"pattern": "(a)", "from": "file"}]}}), [])

    def test_a_say_text_may_be_given_in_two_languages(self) -> None:
        """1.7.23 (H8): `text` is a string or {"en": ..., "zh": ...}; a language that is missing reads en; a bad shape is a problem."""
        import os

        from core import connections, messages, systems
        from modules.task import cmdview

        both = [{"pattern": "comment (\\d+)", "text": {"en": "Add a comment to {1}", "zh": "给 {1} 加评论"}}, {"pattern": "get", "text": {"en": "Read it"}}, {"pattern": "plain", "text": "Plain"}]
        old = os.environ.get(messages.ENVIRONMENT)
        self.addCleanup(lambda: (os.environ.__setitem__(messages.ENVIRONMENT, old) if old is not None else os.environ.pop(messages.ENVIRONMENT, None), messages.reset()))
        for language, first, second in (("en", "Add a comment to 7", "Read it"), ("zh", "给 7 加评论", "Read it")):
            os.environ[messages.ENVIRONMENT] = language
            messages.reset()
            self.assertEqual((cmdview.say_of("comment 7", both), cmdview.say_of("get x", both), cmdview.say_of("plain", both)), (first, second, "Plain"), language)
        kind = dict(connections.types(self.root)["demotracker"])
        self.assertEqual(connections.type_problems(dict(kind, say=both)), [])
        for bad in ({"zh": "x"}, {"en": ""}, {"en": "x", "zh": 3}, 5):
            self.assertTrue(connections.type_problems(dict(kind, say=[{"pattern": "a", "text": bad}])), bad)
        self.assertEqual(systems.validate({"x": {"reach": {"cli": "x"}, "say": both}}), [])
        self.assertTrue(systems.validate({"x": {"reach": {"cli": "x"}, "say": [{"pattern": "a", "text": {"zh": "x"}}]}}))


def tasks_dir() -> str:
    from core import tasks

    return tasks.TASKS_DIR
