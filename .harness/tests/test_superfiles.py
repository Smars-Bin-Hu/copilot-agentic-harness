"""1.9.11: the files the person attached in Super go with a new task: the `new` card names them, New task carries them by path, `task new` puts them into REF/attached/, the first message
says where they are."""

from __future__ import annotations

import base64
import json
import os
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from core import messages, tasks
from modules.task import chatnew, superact, superbrain, superfiles, tasklife
from modules.task.common import CommandError
from test_chatnew import GOOD, MODELS, CreateCase
from test_superact import block
from test_superbrain import BrainCase

PNG = b"\x89PNG\r\n\x1a\n-picture-bytes"


def kept(root: Path, name: str = "screen.png", data: bytes = PNG, day: str = "20261117", prefix: str = "a1b2c3") -> str:
    """A file as `superbrain.keep_files` keeps it; its path from the board's folder."""
    folder = Path(root) / ".harness" / "runtime" / superfiles.FILES_DIR / day
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{prefix}-{name}").write_bytes(data)
    return f".harness/runtime/{superfiles.FILES_DIR}/{day}/{prefix}-{name}"


class NameTests(unittest.TestCase):
    def test_the_name_drops_the_six_characters_the_board_put_before_it(self) -> None:
        self.assertEqual(superfiles.name_of(".harness/runtime/super-files/20261117/a1b2c3-screen.png"), "screen.png")
        self.assertEqual(superfiles.name_of("x\\y\\nohex-z.png"), "nohex-z.png")
        self.assertEqual(superfiles.name_of("a1b2c3-"), "a1b2c3-")  # nothing left: the whole name

    def test_names_are_safe_and_each_once_without_case(self) -> None:
        self.assertEqual(superfiles.unique_names(["a.png", "A.png", "a.png", "b", "x/y:z.png", "", "...", "..hidden"]), ["a.png", "A-2.png", "a-3.png", "b", "y_z.png", "file", "file-2", "hidden"])
        self.assertEqual(superfiles.unique_names(["截图.png", "con.png", "Aux", "COM1.txt", "cone.png", "x<y>|z?.png", "a\tb.png"]),
                         ["截图.png", "_con.png", "_Aux", "_COM1.txt", "cone.png", "x_y__z_.png", "a_b.png"])  # a Chinese name stays readable; Windows device names and forbidden characters do not reach the disk
        long = superfiles.unique_names(["n" * 200 + ".png"])[0]
        self.assertLessEqual(len(long), 80)
        self.assertTrue(long.endswith(".png"))

    def test_refs_are_strings_once_with_forward_slashes_and_at_most_ten(self) -> None:
        self.assertEqual(superfiles.refs_of(["a\\b.png", "a/b.png", 3, None, "", " c ", "x" * 301]), ["a/b.png", "c"])
        self.assertEqual(len(superfiles.refs_of([f"f{n}" for n in range(30)])), superfiles.MAX_REFS)
        self.assertEqual(superfiles.refs_of("a.png"), [])

    def test_the_turns_files_are_read_back_from_the_line_the_agent_got(self) -> None:
        extra = "\n" + superfiles.ATTACHED_LINE + ".harness/runtime/super-files/1/a1b2c3-x (1).png (image/png); .harness/runtime/super-files/1/d4e5f6-y.txt (text/plain)\nReply in Chinese."
        self.assertEqual(superfiles.of_turn(extra), [".harness/runtime/super-files/1/a1b2c3-x (1).png", ".harness/runtime/super-files/1/d4e5f6-y.txt"])
        self.assertEqual(superfiles.of_turn("\nReply in Chinese."), [])
        self.assertEqual(superfiles.of_turn(""), [])

    def test_the_first_message_line_names_each_file_in_the_task(self) -> None:
        self.assertEqual(superfiles.first_line("t", []), "")
        line = superfiles.first_line("orders-null", ["screen.png", "b.txt"])
        self.assertIn(f"- {tasks.TASKS_DIR}/orders-null/REF/attached/screen.png", line)
        self.assertIn(f"- {tasks.TASKS_DIR}/orders-null/REF/attached/b.txt", line)
        self.assertIn("read tool", line)


class DiskTests(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_only_a_file_of_the_folder_that_is_there_resolves(self) -> None:
        good = kept(self.root)
        self.assertEqual(superfiles.resolve(self.root, good)[1], "")
        (self.root / ".harness" / "runtime" / "hookserve.json").write_text("{}")
        for ref, why in ((".harness/runtime/hookserve.json", "bad"), (".harness/runtime/super-files/../hookserve.json", "bad"), ("/etc/passwd", "bad"), ("", "bad"), ("a\x00b", "bad"),
                         (".harness/runtime/super-files/20261117/gone.png", "gone"), (".harness/runtime/super-files/20261117", "gone"), (".harness/runtime/super-files", "bad")):
            with self.subTest(ref=ref):
                self.assertEqual(superfiles.resolve(self.root, ref), (None, why))
        self.assertEqual(superfiles.view(self.root, [good, ".harness/runtime/super-files/20261117/x-old.png"]),
                         [{"path": good, "name": "screen.png", "ok": True}, {"path": ".harness/runtime/super-files/20261117/x-old.png", "name": "x-old.png", "ok": False, "why": "gone"}])

    def test_a_stash_moves_into_ref_attached_once_and_never_over_a_file_that_is_there(self) -> None:
        superfiles.stash(self.root, "Job-A", [("screen.png", PNG), ("notes.txt", b"hi")])
        folder = superfiles.stash_folder(self.root, "job-a")
        self.assertEqual(sorted(item.name for item in folder.iterdir()), ["notes.txt", "screen.png"])
        task = f"{tasks.TASKS_DIR}/job-a"
        target = tasks.task_dir(self.root, task) / "REF" / "attached"
        target.mkdir(parents=True)
        (target / "screen.png").write_bytes(b"the person's own")
        self.assertEqual(superfiles.take(self.root, task, "job-a"), ["notes.txt", "screen-2.png"])
        self.assertEqual((target / "screen.png").read_bytes(), b"the person's own")
        self.assertEqual((target / "screen-2.png").read_bytes(), PNG)
        self.assertFalse(folder.exists())
        self.assertEqual(superfiles.take(self.root, task, "job-a"), [])  # taken once

    def test_a_stash_without_files_removes_an_earlier_tries_and_old_ones_go(self) -> None:
        superfiles.stash(self.root, "job-b", [("a.png", PNG)])
        superfiles.stash(self.root, "job-b", [])
        self.assertFalse(superfiles.stash_folder(self.root, "job-b").exists())
        superfiles.stash(self.root, "old", [("a.png", PNG)])
        old = superfiles.stash_folder(self.root, "old")
        os.utime(old, (time.time() - superfiles.KEEP - 10,) * 2)
        superfiles.stash(self.root, "new", [("a.png", PNG)])
        self.assertFalse(old.exists())
        superfiles.drop(self.root, "new")
        self.assertFalse(superfiles.stash_folder(self.root, "new").exists())

    def test_reading_names_each_file_as_the_person_did_and_refuses_what_is_not_there(self) -> None:
        good = kept(self.root)
        self.assertEqual(superfiles.read(self.root, [good], 1000), [("screen.png", PNG)])
        for refs, why in (([".harness/runtime/super-files/20261117/zz-gone.png"], "file-gone"), ([".harness/runtime/hookserve.json"], "file-bad")):
            with self.subTest(refs=refs), self.assertRaises(ValueError) as caught:
                superfiles.read(self.root, refs, 1000)
            self.assertEqual(str(caught.exception), why)
        with self.assertRaises(ValueError) as caught:
            superfiles.read(self.root, [good], 3)
        self.assertEqual(str(caught.exception), "file-big")


class ProposalTests(unittest.TestCase):
    def test_a_new_proposal_keeps_the_paths_it_names_and_nothing_when_none(self) -> None:
        found = superact.check([{"kind": "new", "name": "fresh-one", "task_kind": "rca", "text": "find why", "files": ["a/b.png", 5, "a\\b.png"]},
                                {"kind": "new", "name": "fresh-two", "text": "t"}], [], [])
        self.assertEqual(found[0]["files"], ["a/b.png"])
        self.assertNotIn("files", found[1])


class SuperTurnTests(BrainCase):
    """The files of the person's words reach the `new` cards of the turn that answered them, whether the words went at once or waited."""

    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.dict(os.environ, {messages.ENVIRONMENT: "en"})
        patch.start()
        messages.reset()
        self.addCleanup(messages.reset)
        self.addCleanup(patch.stop)

    @staticmethod
    def file(name: str, content: bytes = PNG) -> Dict[str, Any]:
        return {"name": name, "type": "image/png", "data": base64.b64encode(content).decode()}

    def paths(self) -> List[str]:
        line = [one for one in self.link.sent[-1]["text"].splitlines() if one.startswith(superfiles.ATTACHED_LINE)][0]
        return [part.rsplit(" (", 1)[0] for part in line[len(superfiles.ATTACHED_LINE):].split("; ")]

    def cards(self) -> List[Dict[str, Any]]:
        return self.brain.talk()["messages"][-1]["proposals"]

    def test_a_card_that_names_its_files_takes_those_and_one_that_names_none_takes_every_file_of_the_words(self) -> None:
        self.assertEqual(self.brain.ask("open two tasks", files=[self.file("screen.png"), self.file("batch.png")]), {"ok": True})
        screen, batch = self.paths()
        self.assertEqual(self.brain.load()["exchanges"][-1]["files"], [screen, batch])
        self.link.finish("two tasks\n" + block({"kind": "new", "name": "null-ship-date", "task_kind": "rca", "text": "why null", "files": [screen]},
                                                {"kind": "new", "name": "both-pictures", "text": "look"},
                                                {"kind": "new", "name": "wrong-file", "text": "x", "files": [screen, ".harness/runtime/hookserve.json"]}))
        first, second, third = self.cards()
        self.assertEqual(first["files"], [{"path": screen, "name": "screen.png", "ok": True}])
        self.assertEqual([item["name"] for item in second["files"]], ["screen.png", "batch.png"])
        self.assertEqual([(item["ok"], item.get("why")) for item in third["files"]], [(True, None), (False, "bad")])
        (self.root / screen).unlink()  # kept 7 days: gone later
        self.assertEqual([(item["ok"], item.get("why")) for item in self.cards()[0]["files"]], [(False, "gone")])

    def test_words_without_files_give_cards_without_files(self) -> None:
        self.brain.ask("open one")
        self.link.finish("ok\n" + block({"kind": "new", "name": "plain-one", "text": "t"}))
        self.assertEqual(self.cards()[0]["files"], [])
        self.assertNotIn("files", self.brain.load()["exchanges"][-1])

    def test_files_of_words_that_waited_go_with_the_turn_that_carries_them(self) -> None:
        self.brain.ask("first")
        self.assertTrue(self.brain.ask("second", files=[self.file("late.png")])["queued"])
        self.link.finish("a")
        self.brain.tick()
        late = self.paths()
        self.assertEqual(len(late), 1)
        self.assertEqual(self.brain.load()["exchanges"][-1]["files"], late)
        self.link.finish("b\n" + block({"kind": "new", "name": "late-one", "text": "t"}))
        self.assertEqual([item["name"] for item in self.cards()[0]["files"]], ["late.png"])


class FormTests(CreateCase):
    """New task: the form's own files and the super agent's (by path) are kept for `task new`, which puts them into REF/attached/; the first message names them there."""

    def own(self, name: str = "own.png", content: bytes = PNG) -> Dict[str, Any]:
        return {"name": name, "type": "image/png", "data": base64.b64encode(content).decode()}

    def sent_text(self) -> str:
        self.assertTrue(self.until_sent())
        return [item for item in self.dispatched() if item["channel"] == self.new_chat][0]["action"]["message"]["text"]

    def until_sent(self) -> bool:
        from test_vslink import until
        return bool(until(lambda: [item for item in self.dispatched() if item["channel"] == self.new_chat]))

    def test_the_plan_names_the_files_in_the_order_they_are_kept_and_the_preview_the_same(self) -> None:
        ref = kept(self.root, "screen.png")
        plan = chatnew.validate(self.root, {**GOOD, "attachments": [self.own("screen.png")], "super_files": [ref]}, MODELS)
        self.assertEqual(plan["attached"], ["screen.png", "screen-2.png"])
        self.assertEqual(plan["start"], {"files": ["screen.png", "screen-2.png"]})
        text = chatnew.first_message(plan)
        self.assertTrue(text.endswith(f"- {tasks.TASKS_DIR}/fresh-load/REF/attached/screen-2.png"), text)
        shown = chatnew.preview(self.root, {**GOOD, "file_names": ["screen.png", "screen.png"]}, MODELS)
        self.assertEqual(shown["text"], text)
        self.assertNotIn("Attached files", chatnew.first_message(chatnew.validate(self.root, GOOD, MODELS)))
        with self.assertRaises(CommandError):
            chatnew.validate(self.root, {**GOOD, "file_names": [f"f{n}.png" for n in range(11)]}, MODELS)
        self.assertEqual(chatnew.validate(self.root, {**GOOD, "super_files": [ref]}, MODELS)["attached"], ["screen.png"])  # a caller that sends only Super files (not the page)

    def test_a_create_keeps_the_files_and_task_new_moves_them_into_ref_attached(self) -> None:
        ref = kept(self.root, "screen.png")
        status, data, _ = self.make(attachments=[self.own("notes.png", b"own-bytes")], super_files=[ref])
        self.assertEqual(status, 200, data)
        self.assertIn(f"{tasks.TASKS_DIR}/fresh-load/REF/attached/screen.png", self.sent_text())
        self.assertIn(f"{tasks.TASKS_DIR}/fresh-load/REF/attached/notes.png", self.sent_text())
        done = tasklife.new(self.root, "fresh-load", "dev", "", "sess-main")  # the agent's `harness task new`
        self.assertIn("files", done["start_settings"]["applied"])
        folder = tasks.task_dir(self.root, done["task"]) / "REF" / "attached"
        self.assertEqual((folder / "screen.png").read_bytes(), PNG)
        self.assertEqual((folder / "notes.png").read_bytes(), b"own-bytes")
        self.assertTrue((self.root / ref).is_file())  # the super agent's copy stays for its 7 days
        where = f"{done['task']}/REF/attached/notes.png"
        self.assertIn(where, done["next"])  # `task new` names them: its next step was written before they came
        self.assertEqual(done["next"].count(where), 1)
        again = tasklife.open_task(self.root, "fresh-load", "sess-main")  # a new chat on the task: no first message, the next step names them
        self.assertIn(where, again["next"])

    def test_a_task_without_files_names_none(self) -> None:
        self.assertEqual(self.make()[0], 200)
        done = tasklife.new(self.root, "fresh-load", "dev", "", "sess-main")
        self.assertNotIn("REF/attached", done["next"])
        self.assertEqual(tasklife.attached_note(self.root, done["task"]), "")

    def test_a_file_that_is_gone_or_not_the_persons_makes_no_chat_and_keeps_nothing(self) -> None:
        for ref, key in ((".harness/runtime/super-files/20261117/zz-gone.png", "send.refused.file-gone"), (".harness/runtime/hookserve.json", "send.refused.file-bad")):
            with self.subTest(ref=ref):
                status, data, _ = self.make(super_files=[ref])
                self.assertEqual(status, 409, data)
                self.assertIn(data["error"], (messages.table("en")[key], messages.table("zh")[key]))
                self.assertFalse(superfiles.stash_folder(self.root, "fresh-load").exists())
        self.assertEqual(self.made, [])

    def test_the_host_refusing_drops_the_kept_files(self) -> None:
        ref = kept(self.root, "screen.png")
        with mock.patch.object(type(self.vs), "create", side_effect=RuntimeError("host down")):
            status, _data, _ = self.make(super_files=[ref])
        self.assertNotEqual(status, 200)
        self.assertFalse(superfiles.stash_folder(self.root, "fresh-load").exists())

    def test_a_picture_is_served_to_the_paired_page_only_and_only_from_the_folder(self) -> None:
        ref = kept(self.root, "screen.png")
        (self.root / ".harness/runtime/super-files/20261117/a1b2c3-notes.txt").write_text("words")
        url = "/api/super/file?path=" + ref
        self.assertEqual(self.request("GET", url, cookie=self.cookie)[0], 200)
        self.assertEqual(self.request("GET", url)[0], 403)
        for other in (".harness/runtime/hookserve.json", ".harness/runtime/super-files/20261117/a1b2c3-notes.txt", ".harness/runtime/super-files/20261117/gone.png"):
            with self.subTest(other=other):
                self.assertEqual(self.request("GET", "/api/super/file?path=" + other, cookie=self.cookie)[0], 404)


if __name__ == "__main__":
    unittest.main()
