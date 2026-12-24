"""1.9.10: `harness task propose`: an agent proposes a NEW task instead of the person copying a prompt into a new chat; the person says yes with one click on the board.

The command keeps the proposal in the task that made it. The board shows a card (the task page's Live tab and the Super view); Start makes the task by the New task flow (the first message is the person's own
words; with `--from` the chat forks from the proposing task), Dismiss tells the agent at its next prompt, once."""
from __future__ import annotations

import json
import re
import unittest
from typing import Any, Dict
from unittest import mock

import support  # noqa: F401 - the engine on sys.path
from core import messages, tasks
from modules.task import boardserve, promptsource, task as task_ops, taskdesk, taskhtml, taskpropose
from support import pre_tool
from taskcase import NAME, SESSION, SessionCase, TASK, TaskCase
from test_chatnew import GOOD, CreateCase
from test_chatsend import chat_state  # noqa: F401 - keeps the fake host's helpers loaded
from test_vslink import until

WEB = taskhtml.WEB


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


ARGS = ["task", "propose", "fix-dup-orders", "--kind", "dev", "--text", "Fix the duplicate rows the orders loader writes when a retry runs after a timeout.",
        "--why", "its own fix, tests and approval; not part of this RCA", "--session-id", SESSION]


class CommandTests(SessionCase):
    def test_the_parser_shows_the_same_kinds_and_the_bare_from_the_module_uses(self) -> None:  # the parser does not import the module: it keeps its own copies
        from modules.task import commands

        self.assertEqual((commands.PROPOSE_KINDS, commands.PROPOSE_THIS), (taskpropose.KINDS, taskpropose.THIS))

    def setUp(self) -> None:
        super().setUp()
        self.run_cli("task", "new", NAME, "--kind", "rca", "--session-id", SESSION)

    def data(self) -> dict:
        return json.loads((self.root / TASK / ".task" / "task.json").read_text(encoding="utf-8"))

    def test_the_proposal_is_kept_in_the_task_and_without_a_board_its_card_waits(self) -> None:
        found = self.run_cli(*ARGS)
        self.assertEqual((found["proposed"], found["kind"], found["from"], found["board"]), ("fix-dup-orders", "dev", "", False))
        saved = self.data()["proposals"]
        self.assertEqual(len(saved), 1)
        one = saved[0]
        self.assertEqual((one["name"], one["kind"], one["state"], one["from"]), ("fix-dup-orders", "dev", "open", ""))
        self.assertEqual(one["why"], "its own fix, tests and approval; not part of this RCA")
        self.assertTrue(one["id"] and one["at"])
        self.assertNotIn("command", found)  # no command for the person: the card is on the board when it runs
        self.assertEqual(found["next"], messages.text("propose.next.person", name="fix-dup-orders"))

    def test_the_name_of_a_closed_task_is_taken_and_free_again_once_it_is_archived(self) -> None:
        """1.9.15 (work PC, 2026-12-07): the person archived the old task to use its name again, and the proposal was still refused."""
        import tempfile
        from pathlib import Path

        from modules.task import taskarchive

        self.prompt("start", session="sess-other")
        self.run_cli("task", "new", "fix-dup-orders", "--kind", "dev", "--session-id", "sess-other")
        task_ops.close(self.root, "fix-dup-orders")
        self.assertIn("fix-dup-orders-2", self.refused(*ARGS), "closed: the name is taken, and the refusal offers the next free one")
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        taskarchive.archive(self.root, ["fix-dup-orders"], to=str(Path(holder.name) / "archive"), apply=True, keep=True)
        found = self.run_cli(*ARGS)
        self.assertEqual(found["proposed"], "fix-dup-orders")

    def test_with_from_the_proposal_names_this_task(self) -> None:
        found = self.run_cli(*ARGS, "--from", NAME)
        self.assertEqual(found["from"], NAME)
        self.assertEqual(self.data()["proposals"][0]["from"], NAME)
        found = self.run_cli(*[a if a != "fix-dup-orders" else "second" for a in ARGS], "--from")  # a bare --from means this task
        self.assertEqual(found["from"], NAME)

    def test_with_the_board_running_the_agent_is_told_a_card_is_there_and_not_to_start_it(self) -> None:
        with mock.patch.object(task_ops, "page_url", return_value="http://127.0.0.1:1/task/job1"):
            found = taskpropose.propose(self.root, "fix-dup-orders", "dev", "Fix it.", "", "", SESSION)
        self.assertTrue(found["board"])
        self.assertNotIn("command", found)
        self.assertEqual(found["next"], messages.text("propose.next.board", name="fix-dup-orders"))  # a card is there; do not start it yourself

    def test_a_name_that_is_a_task_and_a_second_open_proposal_with_the_same_name_are_refused(self) -> None:
        self.assertIn(messages.text("propose.exists", name=NAME, free=f"{NAME}-2"), self.refused(*[a if a != "fix-dup-orders" else NAME for a in ARGS]))
        self.run_cli(*ARGS)
        same = messages.text("propose.open.same", name="fix-dup-orders")
        self.assertIn(same, self.refused(*ARGS))
        self.assertEqual(len(self.data()["proposals"]), 1)  # nothing stored by a refusal

    def test_a_dismissed_name_may_be_proposed_again_and_too_many_open_ones_are_refused(self) -> None:
        self.run_cli(*ARGS)
        taskpropose.dismiss(self.root, TASK, self.data()["proposals"][0]["id"])
        self.run_cli(*ARGS)
        self.assertEqual([item["state"] for item in self.data()["proposals"]], ["dismissed", "open"])
        for number in range(taskpropose.MAX_OPEN - 1):
            self.run_cli(*[a if a != "fix-dup-orders" else f"more-{number}" for a in ARGS])
        self.assertIn(messages.text("propose.open.many", limit=taskpropose.MAX_OPEN), self.refused(*[a if a != "fix-dup-orders" else "one-too-many" for a in ARGS]))

    def test_bad_input_is_refused_with_the_reason_and_nothing_is_stored(self) -> None:
        def given(**change: str) -> list:
            """ARGS with a flag's value changed (`kind`, `text`, `why`), or a flag added (`source`)."""
            arguments = list(ARGS)
            for flag, value in change.items():
                if flag == "source":
                    arguments += ["--from", value]
                else:
                    arguments[arguments.index("--" + flag) + 1] = value
            return arguments

        self.assertIn(messages.text("propose.from", task=NAME), self.refused(*given(source="someone-else")))  # --from names this task only
        self.assertEqual(self.cli(*given(kind="qa")).returncode, 2)  # not a kind of the command
        self.assertIn(messages.text("propose.text.empty"), self.refused(*given(text=" ")))
        self.assertIn(messages.text("propose.text.long", limit=taskpropose.chatnew.MAX_TEXT), self.refused(*given(text="x" * (taskpropose.chatnew.MAX_TEXT + 1))))
        self.assertIn(messages.text("propose.why.long", limit=taskpropose.MAX_WHY), self.refused(*given(why="w" * (taskpropose.MAX_WHY + 1))))
        self.assertIn(messages.text("propose.text.bad"), self.refused(*given(text="a\x01b")))
        for mark in ("[review]=2", "[ Review ] ＝ 1", "[ZH]", "[en]"):  # 1.9.12: Start would send it as the person's own switch
            self.assertIn(messages.text("propose.text.mark", command=taskpropose.cli_command()), self.refused(*given(text=f"Fix the second bug. {mark}")))
        self.assertTrue(self.refused("task", "propose", "bad/name", "--kind", "dev", "--text", "x", "--session-id", SESSION))
        self.assertNotIn("proposals", self.data())

    def test_a_session_that_holds_no_task_cannot_propose(self) -> None:
        self.prompt("hello", session="sess-other")
        self.assertIn("sess-other", self.refused(*[a if a != SESSION else "sess-other" for a in ARGS]))  # no open task: the refusal names the session
        self.assertIn("sess-never-seen", self.refused(*[a if a != SESSION else "sess-never-seen" for a in ARGS]))  # a session the harness never saw

    def test_a_dismissed_proposal_is_told_to_the_agent_once_at_its_next_prompt(self) -> None:
        self.run_cli(*ARGS)
        ident = self.data()["proposals"][0]["id"]
        said = messages.text("propose.dismissed", names="`fix-dup-orders`")
        self.assertNotIn(said, self.context(self.prompt("go on")))  # nothing yet: the card is open
        self.assertEqual(taskpropose.dismiss(self.root, TASK, ident), {"dismissed": True, "name": "fix-dup-orders"})
        self.assertIn(said, self.context(self.prompt("next")))
        self.assertNotIn(said, self.context(self.prompt("and again")))  # once
        self.assertTrue(self.data()["proposals"][0]["told"])
        with self.assertRaises(Exception):
            taskpropose.dismiss(self.root, TASK, ident)  # no longer open

    def test_the_desk_and_the_view_carry_the_open_proposals_only(self) -> None:
        self.run_cli(*ARGS)
        self.run_cli(*[a if a != "fix-dup-orders" else "other-one" for a in ARGS])
        self.run_cli("task", "propose", "third", "--kind", "test", "--text", "Check it.", "--session-id", SESSION)
        taskpropose.dismiss(self.root, TASK, self.data()["proposals"][1]["id"])
        desk = taskdesk.desk(self.root, NAME)
        self.assertEqual([item["name"] for item in desk["proposals"]], ["fix-dup-orders", "third"])
        self.assertEqual(set(desk["proposals"][0]), {"id", "name", "kind", "from", "text", "blocks", "why", "at"})
        labels = [line["label"] for line in desk["history"]]
        self.assertIn(messages.text("event.propose"), labels)  # the history says it in words, not with the name of the event
        self.assertIn(messages.text("event.propose-dismissed"), labels)


class BoardTests(CreateCase):
    """The board with a fake host: the card in the Super view and the task page, Start and Dismiss."""

    def propose(self, name: str = "fix-dup-orders", source: str = "") -> str:
        taskpropose.propose(self.root, name, "dev", "Fix the duplicate rows the orders loader writes.", "its own fix and tests", source, SESSION)
        return [item for item in json.loads((self.root / TASK / ".task" / "task.json").read_text(encoding="utf-8"))["proposals"] if item["name"] == name][-1]["id"]

    def pstate(self, ident: str) -> str:
        return [item for item in task_ops.read(self.root, TASK)["proposals"] if item["id"] == ident][0]["state"]

    def press(self, what: str, ident: str, **extra) -> tuple:
        status, data, _ = self.request("POST", "/api/propose/" + what, {"task": "job1", "id": ident, **extra}, cookie=self.cookie)
        return status, data

    def test_the_super_view_lists_the_proposal_as_a_wait_of_the_kind_new_task(self) -> None:
        ident = self.propose(source=NAME)
        status, data, _ = self.request("POST", "/api/super", {}, cookie=self.cookie)
        self.assertEqual(status, 200)
        found = [item for item in data["items"] if item["why"] == "propose"]
        self.assertEqual(len(found), 1, data["items"])
        item = found[0]
        self.assertEqual((item["task"], item["propose"]["id"], item["propose"]["name"], item["propose"]["from"]), ("job1", ident, "fix-dup-orders", "job1"))
        self.assertEqual(item["propose"]["why"], "its own fix and tests")
        self.assertEqual(item["actions"], [])
        self.assertIn("job1", [mate["task"] for mate in data["mates"]])

    def test_start_without_from_makes_the_task_with_the_first_message_as_the_persons_words(self) -> None:
        ident = self.propose()
        status, data = self.press("start", ident)
        self.assertEqual(status, 200, data)
        self.assertEqual((data["result"]["started"], data["result"]["name"]), (True, "fix-dup-orders"))
        self.assertTrue(until(lambda: [item for item in self.dispatched() if item["channel"] == self.new_chat]))
        text = [item for item in self.dispatched() if item["channel"] == self.new_chat][0]["action"]["message"]["text"]
        self.assertIn("harness-my-task", text)
        self.assertIn("- Task name: fix-dup-orders", text)
        self.assertNotIn("Fork from", text)
        self.assertTrue(text.endswith("Fix the duplicate rows the orders loader writes."))
        self.assertEqual(promptsource.source_of(text), promptsource.PERSON)  # New task's own message: the person's words
        self.assertEqual(promptsource.shown(text), "Fix the duplicate rows the orders loader writes.")
        self.assertEqual(self.pstate(ident), "started")
        self.assertEqual(self.press("start", ident)[0], 409)  # a second press is refused: one task
        self.assertEqual(len(self.made), 1)

    def test_start_leaves_the_knowledge_base_open_so_the_new_agent_asks(self) -> None:
        """2026-12-18: nobody picked a domain on the card: the first message says `not chosen`, never `none (do not ask)`."""
        from test_chatnew import add_domains

        add_domains(self.root, "Sales")
        status, data = self.press("start", self.propose())
        self.assertEqual(status, 200, data)
        self.assertTrue(until(lambda: [item for item in self.dispatched() if item["channel"] == self.new_chat]))
        text = [item for item in self.dispatched() if item["channel"] == self.new_chat][0]["action"]["message"]["text"]
        self.assertIn("- Knowledge base domains: not chosen (once the task is open, ask the person which fit", text)
        self.assertNotIn("do not ask which", text)
        self.assertEqual(promptsource.source_of(text), promptsource.PERSON)

    def test_start_with_from_forks_from_the_proposing_task(self) -> None:
        ident = self.propose(source=NAME)
        status, data = self.press("start", ident)
        self.assertEqual(status, 200, data)
        self.assertTrue(until(lambda: [item for item in self.dispatched() if item["channel"] == self.new_chat]))
        text = [item for item in self.dispatched() if item["channel"] == self.new_chat][0]["action"]["message"]["text"]
        self.assertIn("harness-task-fork", text)
        self.assertIn("- Fork from: job1", text)
        self.assertIn("- New task name: fix-dup-orders", text)
        self.assertEqual(promptsource.source_of(text), promptsource.PERSON)
        self.assertEqual(self.pstate(ident), "started")

    def test_a_start_the_board_cannot_make_leaves_the_card_open_with_the_reason(self) -> None:
        ident = self.propose()
        self.new(name="fix-dup-orders")  # the name was taken meanwhile
        status, data = self.press("start", ident)
        self.assertEqual(status, 409)
        self.assertIn("fix-dup-orders", data["error"])
        self.assertEqual(self.pstate(ident), "open")
        self.assertEqual(self.made, [])

    def test_dismiss_marks_it_and_the_agent_hears_it_once(self) -> None:
        ident = self.propose()
        status, data = self.press("dismiss", ident)
        self.assertEqual((status, data["result"]), (200, {"dismissed": True, "name": "fix-dup-orders"}))
        self.assertEqual(self.pstate(ident), "dismissed")
        self.assertEqual(self.press("dismiss", ident)[0], 409)
        self.assertEqual(self.press("start", ident)[0], 409)  # a dismissed card is not started
        said = messages.text("propose.dismissed", names="`fix-dup-orders`")
        self.assertIn(said, self.context(self.prompt("go on")))
        self.assertNotIn(said, self.context(self.prompt("go on")))
        status, data, _ = self.request("POST", "/api/super", {}, cookie=self.cookie)
        self.assertEqual([item for item in data["items"] if item["why"] == "propose"], [])  # the card is gone from the Super view

    def test_only_the_paired_browser_may_press_and_a_wrong_id_or_task_is_refused(self) -> None:
        ident = self.propose()
        for what in ("start", "dismiss"):
            self.assertEqual(self.request("POST", "/api/propose/" + what, {"task": "job1", "id": ident}, cookie="")[0], 403)
            self.assertEqual(self.request("POST", "/api/propose/" + what, {"task": "job1", "id": ident}, cookie=self.cookie, header=False)[0], 403)  # the CSRF header
            self.assertEqual(self.press(what, "nope")[0], 409)
            self.assertEqual(self.request("POST", "/api/propose/" + what, {"task": "no-such-task", "id": ident}, cookie=self.cookie)[0], 409)
            self.assertEqual(self.request("POST", "/api/propose/" + what, {"task": ["job1"], "id": 5}, cookie=self.cookie)[0], 409)
        self.assertEqual(self.pstate(ident), "open")
        self.assertIn("/api/propose/start", boardserve.KNOWN_POST)
        self.assertIn("/api/propose/dismiss", boardserve.KNOWN_POST)
        self.assertEqual(GOOD["name"], "fresh-load")  # the shared fixture is untouched


class CardTests(unittest.TestCase):
    """The card is drawn by files of its own (propose.js, propose.css); desk.js and super.js only place it. The pages are checked as files (no browser here)."""

    def test_the_card_has_the_label_name_kind_from_text_details_dismiss_and_start(self) -> None:
        js = source("propose.js")
        for needle in ('t("desk.propose.label")', 'class: "pr-name"', "ui.form.kind.", 't("desk.propose.from")', 't("super.propose.from", {task: one.from})', 'class: "pr-text"', 't("desk.propose.details")',
                       't("desk.propose.why", {why: one.why})', 't("desk.propose.dismiss")', 't("desk.propose.start")', "act big primary pr-start", '"/api/propose/start"', '"/api/propose/dismiss"', "{task, id: one.id}", "tk-need strong tk-one tk-propose"):
            self.assertIn(needle, js, needle)
        self.assertNotIn("innerHTML", js)  # the words of an agent are text, never markup
        self.assertNotRegex(js, r"<[a-z]+[ >]")  # no HTML built by hand

    def test_the_task_page_puts_the_cards_with_the_other_waits_and_super_has_the_row(self) -> None:
        desk, super_js = source("desk.js"), source("super.js")
        self.assertIn("PROPOSE.card(one, {task: desk.name, done: () => SERVE.done()})", desk)
        self.assertIn("const asked = proposalCards();", desk)
        self.assertIn('propose: "super.why.propose"', super_js)
        self.assertIn("PROPOSE.words(item.propose, \"super\")", super_js)
        self.assertIn("PROPOSE.buttons(item.task, item.propose", super_js)
        self.assertIn('class: "sa-pwhy"', super_js)  # the why line is on the Super card
        self.assertIn('t(kind === "start" ? "super.done.proposed" : "super.done.dismissed")', super_js)

    def test_the_files_are_in_the_board_and_the_task_page_and_the_css_comes_with_them(self) -> None:
        html = (WEB.parent / "taskhtml.py").read_text(encoding="utf-8")
        self.assertEqual(html.count('"propose.js"'), 3)  # the board, the task page, and the css rule
        self.assertIn('"propose.css"', html)
        css = source("propose.css")
        for needle in (".pr-name{font-family:var(--mono)", ".pr-kind{", ".pr-from{", ".pr-text{", ".sa-pwhy{", "@media (max-width:560px)"):
            self.assertIn(needle, css, needle)
        self.assertIn("overflow-wrap:anywhere", css)  # a long name or text does not break the row

    def test_every_key_the_card_uses_is_in_both_languages(self) -> None:
        en, zh = messages.table("en"), messages.table("zh")
        keys = set()
        for name in ("propose.js", "desk.js", "super.js"):
            keys |= set(re.findall(r't\("((?:desk|super)\.(?:propose|why\.propose|done\.proposed)[a-z.]*)"', source(name)))
        keys |= {key for key in en if key.startswith("propose.")}
        self.assertGreaterEqual(len(keys), 14, sorted(keys))
        for key in sorted(keys):
            self.assertIn(key, en, key)
            self.assertIn(key, zh, key)
            self.assertTrue(zh[key].strip() and en[key].strip(), key)
        for key in ("desk.propose.start", "desk.propose.dismiss"):
            self.assertIn("Start" if key.endswith("start") else "Dismiss", zh[key])  # the English terms stay
        self.assertEqual(en["desk.propose.label"], "New task?")
        self.assertEqual(en["super.why.propose"], "New task?")


class NewInsideTests(TaskCase):
    """1.9.13: an agent asked in a task's chat to open a new task ran `harness task new` there: the chat moved to the new task, the first one stayed open without its chat, and its page went on showing
    the chat's work in Live. The gate now refuses `task new` in a chat that works on an open task (the way is `task propose`); a session that moves on (`task open`) lets the first task's chat go."""

    def terminal(self, command: str) -> Dict[str, Any]:
        data = pre_tool(SESSION, "run_in_terminal", {"command": command})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def test_a_chat_of_an_open_task_cannot_make_a_second_task_and_is_told_to_propose_it(self) -> None:
        self.new()
        for line in ("harness task new other --kind qa --session-id x", "cd /tmp && harness task 'new' other --kind qa", "H=harness; $H task new other"):
            found = self.terminal(line)
            self.assertEqual(self.decision(found), "deny", line)
            self.assertIn("task propose other", self.reason(found), line)  # refused for this reason, not because the gate could not judge
        self.assertIn("task propose other", self.reason(self.terminal("harness task new other --kind qa --session-id x")))
        self.assertNotEqual(self.decision(self.terminal("harness task propose other --kind qa --text go --session-id x")), "deny")
        self.assertNotEqual(self.decision(self.terminal("harness task open job1 --session-id x")), "deny")
        forked = self.terminal("harness task fork next --from job1 --kind dev --session-id x")  # a fork moves the chat as `task new` does
        self.assertEqual(self.decision(forked), "deny")
        self.assertIn("--from job1", self.reason(forked))

    def test_the_command_in_the_text_of_a_handover_file_is_not_run(self) -> None:
        """2026-12-23: a TASK.md that says which commands were run (`harness task new ...`) was refused as if it ran them. The same text given to a shell, or put in by one, is a command."""
        self.new()
        line = "harness task new other --kind qa --session-id x"
        note = f"cd {TASK} && cat > TASK.md <<'EOF'\n- `{line}` (opened the task)\nEOF\nharness task deliver --task job1 --summary \"done\" 2>&1 | head -40"
        self.assertNotEqual(self.decision(self.terminal(note)), "deny")
        for command in (f"cat > TASK.md <<EOF\n$({line})\nEOF", f"cat > TASK.md <<EOF\n`{line}`\nEOF", f"bash <<'EOF'\n{line}\nEOF", f"cat <<'EOF' | sh\n{line}\nEOF", f"cat > TASK.md <<'EOF'\nx\nEOF\n{line}"):
            found = self.terminal(command)
            self.assertEqual(self.decision(found), "deny", command)
            self.assertIn("task propose other", self.reason(found), command)

    def test_a_chat_with_no_open_task_makes_one_as_before(self) -> None:
        self.assertNotEqual(self.decision(self.terminal("harness task new job1 --kind dev --session-id " + SESSION)), "deny")  # the first turn of a chat the board made: no task yet
        self.new()
        self.run_cli("task", "close", "--task", NAME, "--reason", "done", "--todo-open", "test")
        self.assertNotEqual(self.decision(self.terminal("harness task new next --kind qa --session-id " + SESSION)), "deny")

    def test_a_session_that_moves_to_another_task_lets_the_first_tasks_chat_go_and_keeps_its_model(self) -> None:
        self.new()
        with task_ops.locked(self.root, TASK) as data:
            data["chat"] = {"session": "ahp-session:/a", "chat": "ahp-chat:/a", "how": "board", "was": "", "model": {"id": "m-a"}}
        self.prompt("start", session="sess-2")
        self.new(name="second", kind="qa", session="sess-2")
        self.open(name="second")  # the agent of job1's chat went on with `second`
        self.assertEqual(self.data()["chat"], {"model": {"id": "m-a"}})
        self.assertIn("chat-left", [event.get("what") for event in self.data()["events"]])
        self.open(name="second")  # again: nothing more to let go
        self.assertEqual(self.data()["chat"], {"model": {"id": "m-a"}})


if __name__ == "__main__":
    unittest.main()
