"""Ticket notes (ticketnotes.py, `provides.ticket_note`): which notes a task owes its linked items, and the facts a pack renders them from. The pack here is made up: `notepack`."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from test_files_stop import FilesCase
from taskcase import NAME, TASK
from test_tasklife import BASE, LifeCase

from core import toolpacks
from modules.task import chatsend, runrecord, task as task_ops, testrecord, ticketnotes
from modules.task.common import CommandError

SKILL = "---\nname: {name}\ndescription: 'Write a note on a ticket for people to read. Use when a task is linked to a ticket.'\ntype: workflow\nspecificTo: generic\n---\n\n# Note\n\nWrite it.\n"
SPEC = {
    "skill": "ticket-note", "links": ["tkt"], "command": "tkt note {id} --note {note} --task {task}",
    "notes": [
        {"event": "approve-plan", "kinds": ["dev", "fix"], "note": "plan-r{round}"},
        {"event": "promote", "kinds": ["dev", "fix"], "note": "dev-r{round}"},
        {"event": "test-record", "kinds": ["test"], "note": "test-{env}"},
        {"event": "deliver", "kinds": ["rca", "design"], "note": "result"},
    ],
}


def make_pack(folder: Path, spec: dict) -> Path:
    (folder / "skills" / "notepack-ticket-note").mkdir(parents=True)
    (folder / "skills" / "notepack-ticket-note" / "SKILL.md").write_text(SKILL.format(name="notepack-ticket-note"), encoding="utf-8")
    manifest = {"schema_version": 1, "name": "notepack", "version": "1.0.0", "harness": "1.7.0", "description": "A made-up ticket tool.", "provides": {"ticket_note": spec}}
    (folder / "toolpack.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder


class NoteCase(LifeCase):
    def setUp(self) -> None:
        super().setUp()
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        toolpacks.add(self.root, str(make_pack(Path(holder.name) / "notepack", SPEC)))

    def start(self, name: str, kind: str, open_links: bool = True) -> str:
        self.new(name, kind)
        task = f"{BASE}/{name}"
        with task_ops.locked(self.root, task) as data:
            data["links"] = [{"ref": "tkt:42"}]
            if open_links:
                data["allow_links"] = {"at": "now", "refs": ["tkt:42"]}
        return task

    def event(self, task: str, what: str, detail: str = "", **facts) -> None:
        with task_ops.locked(self.root, task) as data:
            task_ops.note(data, what, detail, **facts)

    def owed(self, task: str) -> list:
        return ticketnotes.owed(self.root, task, self.data(task.rsplit("/", 1)[-1]))

    def owed_names(self, task: str) -> list:
        return sorted(item["note"] for item in self.owed(task))

    def put(self, task: str, note: str, newer: bool = True) -> None:
        path = self.root / task / "OUT" / "tkt" / "42" / f"{note}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("sent", encoding="utf-8")
        stamp = time.time() + (60 if newer else -3600)
        os.utime(path, (stamp, stamp))


class Owed(NoteCase):
    def test_an_event_with_no_note_file_is_owed_and_the_command_is_filled_in(self) -> None:
        task = self.start("job", "fix")
        self.assertEqual(self.owed(task), [])  # no event of the pack's list yet
        self.event(task, "approve-plan", "abc")
        found = self.owed(task)
        self.assertEqual([(item["ref"], item["note"], item["event"]) for item in found], [("tkt:42", "plan-r1", "approve-plan")])
        self.assertEqual(found[0]["command"], "tkt note 42 --note plan-r1 --task job")

    def test_not_owed_when_the_linked_items_were_not_opened(self) -> None:
        task = self.start("job", "fix", open_links=False)
        self.event(task, "approve-plan", "abc")
        self.assertEqual(self.owed(task), [])

    def test_not_owed_for_a_link_whose_prefix_no_pack_names(self) -> None:
        task = self.start("job", "fix")
        with task_ops.locked(self.root, task) as data:
            data["allow_links"]["refs"] = ["other:7"]
        self.event(task, "approve-plan", "abc")
        self.assertEqual(self.owed(task), [])

    def test_not_owed_after_the_note_was_written_and_owed_again_after_a_newer_event(self) -> None:
        task = self.start("job", "fix")
        self.event(task, "approve-plan", "abc")
        self.put(task, "plan-r1")
        self.assertEqual(self.owed(task), [])
        self.put(task, "plan-r1", newer=False)  # a file older than the event
        self.assertEqual(self.owed_names(task), ["plan-r1"])

    def test_the_kinds_filter(self) -> None:
        task = self.start("job", "rca")
        self.event(task, "approve-plan", "abc")  # a kind the entry is not for
        self.assertEqual(self.owed(task), [])
        self.event(task, "deliver", "done")
        self.assertEqual(self.owed_names(task), ["result"])

    def test_a_second_delivery_asks_for_the_same_note_again(self) -> None:
        task = self.start("job", "rca")
        self.event(task, "deliver", "first")
        self.put(task, "result")
        self.assertEqual(self.owed(task), [])
        self.event(task, "deliver", "second")
        with task_ops.locked(self.root, task) as data:
            data["events"][-1]["at"] = "2999-01-01T00:00:00+00:00"
        self.assertEqual(self.owed_names(task), ["result"], "one note, owed again: the pack edits the same comment")

    def test_a_test_is_noted_for_each_environment(self) -> None:
        task = self.start("job", "test")
        (self.root / task / "TEST-GUIDE.md").write_text("# Guide\n\n## DEV\n\nrun\n\n## IST\n\nrun\n", encoding="utf-8")
        given = self.root / task / "TEST" / "given.txt"
        given.parent.mkdir(exist_ok=True)
        given.write_text("2,310 rows.\n", encoding="utf-8")
        testrecord.record(self.root, "job", "DEV", str(given), ["c::e::PASS"])
        testrecord.record(self.root, "job", "IST", str(given), ["c::e::PASS"])
        self.assertEqual(self.owed_names(task), ["test-DEV", "test-IST"])
        self.put(task, "test-DEV")
        self.put(task, "test-IST")
        self.assertEqual(self.owed(task), [])
        testrecord.record(self.root, "job", "DEV", str(given), ["c::e::PASS"])
        with task_ops.locked(self.root, task) as data:
            data["events"][-1]["at"] = "2999-01-01T00:00:00+00:00"
        self.assertEqual(self.owed_names(task), ["test-DEV"], "only the environment run again")

    def test_nothing_is_read_when_no_item_is_open(self) -> None:
        self.assertEqual(ticketnotes.owed(self.root, f"{BASE}/none", {"events": [{"what": "deliver"}]}), [])


class Hint(NoteCase):
    def test_the_done_hint_does_not_forbid_the_notes_it_asks_for(self) -> None:
        from core import messages
        from modules.task import tasklife

        task = self.start("hint1", "rca")
        data = self.data("hint1")
        text = tasklife.links_hint(self.root, data)
        self.assertIn("tkt:42", text)
        self.assertEqual(text, messages.text("task.link.notes", links="tkt:42"))
        closed = self.start("hint2", "rca", open_links=False)
        self.assertEqual(tasklife.links_hint(self.root, self.data("hint2")), messages.text("task.link.suggest", links="tkt:42", name=self.data("hint2").get("name") or ""))
        del task, closed


class Facts(NoteCase):
    def test_test_record_gives_the_criteria_of_the_last_run(self) -> None:
        task = self.start("job", "test")
        (self.root / task / "TEST-GUIDE.md").write_text("# Guide\n\n## IST\n\nrun\n", encoding="utf-8")
        given = self.root / task / "TEST" / "given.txt"
        given.parent.mkdir(exist_ok=True)
        given.write_text("x\n", encoding="utf-8")
        testrecord.record(self.root, "job", "IST", str(given), ["old::seen::NEEDS MORE"])
        testrecord.record(self.root, "job", "IST", str(given), ["row count::2,310 rows::PASS", "dates::all in range::PASS"])
        found = ticketnotes.facts(self.root, task, "test-record", "IST")
        self.assertEqual((found["task"], found["kind"], found["round"], found["links"]), ("job", "test", 1, ["tkt:42"]))
        self.assertEqual(found["event"]["facts"], {"env": "IST"})
        self.assertEqual(found["tests"]["IST"]["verdict"], "PASS")
        self.assertEqual(found["tests"]["IST"]["file"], "TEST/results-IST.md")
        self.assertEqual([row["criterion"] for row in found["tests"]["IST"]["criteria"]], ["row count", "dates"])
        self.assertNotIn("promote", found)

    def test_promote_gives_the_files_by_repository_and_the_runs(self) -> None:
        task = self.start("job", "dev")
        folder = self.root / task
        (folder / "RUNS" / "DEV").mkdir(parents=True)
        given = folder / "RUNS" / "DEV" / "given.txt"
        given.write_text("count\n2310\n", encoding="utf-8")
        runrecord.record(self.root, "job", "DEV", str(given), run_by="agent")
        with task_ops.locked(self.root, task) as data:
            data["promote"] = {"state": "done", "branch": "feat/x", "commit": "abc123", "at": "t", "pushed": True, "repos": {"app": {"commit": "abc123", "base_commit": "000", "remote": "origin", "pushed": True}},
                               "files": [{"path": "app/src/a.py", "action": "modify", "sha256": "1"}, {"path": "app/src/old.py", "action": "delete", "sha256": ""}]}
            task_ops.note(data, "promote", "feat/x")
        found = ticketnotes.facts(self.root, task, "promote")
        self.assertEqual((found["promote"]["branch"], found["promote"]["commit"]), ("feat/x", "abc123"))
        self.assertEqual(found["promote"]["repos"]["app"]["files"], [{"path": "src/a.py", "action": "modify"}, {"path": "src/old.py", "action": "delete"}])
        self.assertEqual([(run["env"], run["run"], run["evidence"], run["by_agent"]) for run in found["runs"]["runs"]], [("DEV", 1, "E1", True)])
        self.assertEqual(found["runs"]["files"], ["RUNS/DEV/results.md"])

    def test_deliver_gives_the_result_files_and_the_summary(self) -> None:
        task = self.start("job", "rca")
        (self.root / task / "RCA.md").write_text("# RCA\n", encoding="utf-8")
        with task_ops.locked(self.root, task) as data:
            data["deliver"] = {"at": "t", "summary": "The cause is X.", "skipped": []}
            task_ops.note(data, "deliver", "The cause")
        found = ticketnotes.facts(self.root, task, "deliver")
        self.assertEqual(found["results"], {"files": ["RCA.md"], "summary": "The cause is X.", "skipped": []})

    def test_an_unknown_event_or_task_is_refused(self) -> None:
        task = self.start("job", "rca")
        with self.assertRaises(CommandError):
            ticketnotes.facts(self.root, task, "promote")
        with self.assertRaises(CommandError):
            ticketnotes.facts(self.root, f"{BASE}/ghost", "deliver")

    def test_the_command_prints_json_and_fails_with_one_line(self) -> None:
        task = self.start("job", "rca")
        self.event(task, "deliver", "done")
        found = self.cli_json("task", "facts", "--task", "job", "--event", "deliver", "--json")
        self.assertEqual(found["event"]["what"], "deliver")
        self.assertEqual(self.refused("task", "facts", "--task", "job", "--event", "promote", "--json").count("\n"), 1)


class Declared(NoteCase):
    def test_the_specs_are_found_by_link_prefix(self) -> None:
        self.assertEqual(toolpacks.ticket_notes(self.root)["tkt"]["command"], SPEC["command"])

    def test_bad_extra_keys_are_named(self) -> None:
        with tempfile.TemporaryDirectory() as holder:
            folder = make_pack(Path(holder) / "notepack", dict(SPEC, command="no marks", notes=[{"event": "x"}]))
            found = toolpacks.problems(self.root, folder)
            self.assertTrue(any("ticket_note.command" in line for line in found), found)
            self.assertTrue(any("ticket_note.notes" in line for line in found), found)
            folder2 = make_pack(Path(holder) / "second" / "notepack", dict(SPEC, notes=[]))
            self.assertTrue(any("ticket_note.notes" in line for line in toolpacks.problems(self.root, folder2)))


if __name__ == "__main__":
    unittest.main()


class Reminded(FilesCase):
    """The reminder at Stop and in the go-on message: once per prompt, with the whole command, also for a delivered task, and never when nothing is owed."""

    def setUp(self) -> None:
        super().setUp()
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        toolpacks.add(self.root, str(make_pack(Path(holder.name) / "notepack", SPEC)))

    def owe(self, open_links: bool = True, delivered: bool = True) -> None:
        self.new(kind="rca")
        self.next_prompt()
        with task_ops.locked(self.root, TASK) as data:
            data["links"] = [{"ref": "tkt:42"}]
            if open_links:
                data["allow_links"] = {"at": "now", "refs": ["tkt:42"]}
            if delivered:
                data["deliver"] = {"at": "now", "summary": "The cause is found.", "skipped": []}
            task_ops.note(data, "deliver", "The cause is found.")

    def reason(self, result) -> str:
        return str((result or {}).get("reason") or "")

    def test_a_delivered_task_is_told_once_per_prompt_with_the_whole_command(self) -> None:
        self.owe()
        first = self.stop()
        self.assertIn("tkt note 42 --note result --task " + NAME, self.reason(first))
        self.assertEqual(first.get("decision"), "block")
        self.assertNotIn("tkt note", self.reason(self.stop(active=True)), "the second Stop of a block lets the agent stop")
        self.assertNotIn("tkt note", self.reason(self.stop()), "once per prompt")
        self.next_prompt()
        self.assertIn("tkt note 42", self.reason(self.stop()), "a new prompt (a compacted chat too) is told again")

    def test_nothing_is_said_when_the_items_are_not_open_or_the_note_is_written(self) -> None:
        self.owe(open_links=False)
        self.assertNotIn("tkt note", self.reason(self.stop()))
        with task_ops.locked(self.root, TASK) as data:
            data["allow_links"] = {"at": "now", "refs": ["tkt:42"]}
        path = self.root / TASK / "OUT" / "tkt" / "42" / "result.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("sent", encoding="utf-8")
        stamp = time.time() + 60
        os.utime(path, (stamp, stamp))
        self.next_prompt()
        self.assertNotIn("tkt note", self.reason(self.stop()))

    def test_a_ticket_the_agent_links_is_noted_with_no_switch_turned_on(self) -> None:
        """smars-beta (2026-12-18, a fix task on a work PC): the person linked the ticket in New task (the agent ran `task link add`) and opened the whole connection,
        never the linked items; no note was asked for. Linking opens the ticket now, so Stop names the note and the done hint says the notes are the agent's."""
        from core import messages
        from modules.task import tasklife

        self.new(kind="fix")
        self.next_prompt()
        tasklife.link(self.root, NAME, "tkt:42", True)  # the agent's link, as the New task window has it run
        self.assertEqual(self.data()["allow_links"]["refs"], ["tkt:42"])
        with task_ops.locked(self.root, TASK) as data:
            task_ops.note(data, "approve-plan", "abc")
        self.assertIn("tkt note 42 --note plan-r1 --task " + NAME, self.reason(self.stop()))
        self.assertEqual(tasklife.links_hint(self.root, self.data()), messages.text("task.link.notes", links="tkt:42"))

    def test_the_go_on_message_carries_the_owed_notes(self) -> None:
        self.owe(delivered=False)
        why = sorted(chatsend.GO)[0]
        text = chatsend.prepare(self.root, TASK, "go", why, "en", "", "", with_drafts=False)["text"]
        self.assertIn("tkt note 42 --note result --task " + NAME, text)

