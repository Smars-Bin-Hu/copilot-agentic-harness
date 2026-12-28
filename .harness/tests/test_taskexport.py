"""The published copy of a task: what goes into the team folder and what stays."""

from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from teamcase import TeamCase

from core import tasks
from modules.task import chatrounds, taskexport
from modules.task import task as task_ops
from taskcase import SESSION, TASK


class ExportTests(TeamCase):
    def setUp(self) -> None:
        super().setUp()
        self.new()

    def export(self, task: str = TASK, **more):
        return taskexport.export(self.root, task, self.team, **more)

    def test_the_card_the_files_and_the_index(self) -> None:
        self.write_plan()
        self.dev("shop-etl/views/price.sql", "select 1;\n")
        with task_ops.locked(self.root, TASK) as data:
            data["domains"] = ["orders"]
            data["links"] = [{"ref": "ado:300240", "label": "x"}]
            data["targets"] = {"shop-etl": {"path": "/somewhere", "base_ref": "main", "base_commit": "635b66835c" + "0" * 30}}
        place, _digest = self.export()
        self.assertEqual(place, "job1")
        card = self.card("job1")
        self.assertEqual((card["person"], card["task"], card["kind"], card["status"], card["domains"], card["links"], card["base"], card["detail"]),
                         ("Alex", "job1", "dev", "open", ["orders"], ["ado:300240"], {"shop-etl": "635b66835c"}, True))
        self.assertTrue(card["state"])
        self.assertRegex(self.own().name, r"^Alex-[0-9a-f]{4}$")
        self.assertEqual((self.own() / "job1" / "dev" / "shop-etl" / "views" / "price.sql").read_text(encoding="utf-8"), "select 1;\n")
        self.assertTrue((self.own() / "job1" / "files" / "PLAN.md").is_file())
        self.assertEqual([(row["task"], row["detail"], row["domains"]) for row in self.rows()], [("job1", True, ["orders"])])

    def test_no_domain_is_an_empty_list_and_an_empty_task_publishes(self) -> None:
        for path in (self.root / TASK).glob("*.md"):
            path.unlink()
        self.export()
        self.assertEqual(self.card("job1")["domains"], [])
        self.assertEqual(sorted(path.name for path in (self.own() / "job1").iterdir()), ["card.json"])

    def test_a_light_task_with_no_log(self) -> None:
        self.run_cli("task", "close", "--task", "job1")
        self.new(name="look", kind="qa")
        (self.root / tasks.TASKS_DIR / "look" / "LOG.md").unlink(missing_ok=True)
        self.export(f"{tasks.TASKS_DIR}/look")
        self.assertEqual(self.card("look")["kind"], "qa")

    def test_what_is_not_copied(self) -> None:
        folder = self.root / TASK
        for name in ("READ/a.sql", "RUNS/dev/out.txt", "REF/x.md", "REQ/y.md", "OUTBOX/z.json", "REVIEW/r.md", "LOG.md"):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text("ONLY-HERE", encoding="utf-8")
        with task_ops.locked(self.root, TASK) as data:
            data["plan"] = {"approved_sha256": "APPROVAL-DIGEST"}
            data["open_connections"] = ["ONLY-HERE"]
            data["watches"] = ["ONLY-HERE"]
            task_ops.note(data, "approve-plan", "ONLY-HERE")
        self.export()
        everything = "".join(path.read_text(encoding="utf-8") for path in self.team.rglob("*") if path.is_file())
        self.assertNotIn("ONLY-HERE", everything)
        self.assertNotIn("APPROVAL-DIGEST", everything)
        self.assertNotIn("approve-plan", everything)
        self.assertNotIn(".task", " ".join(self.published()))

    def test_the_chat_keeps_the_main_rounds_masked_and_no_tool_output(self) -> None:
        home = self.root / "copilot-home"
        events = home / "session-state" / SESSION / "events.jsonl"
        events.parent.mkdir(parents=True)
        stamp = "2999-01-01T00:00:0%d.000Z"
        rows = [("user.message", {"content": "use token=abc123def456 now"}, None), ("assistant.message", {"content": "done"}, None),
                ("tool.execution_start", {"toolName": "bash", "toolCallId": "c1"}, None), ("tool.execution_complete", {"result": "TOOL-OUTPUT"}, None),
                ("assistant.message", {"content": "SUB-SAID"}, "sub-1")]
        events.write_text("".join(json.dumps({"type": kind, "data": data, "timestamp": stamp % number, **({"agentId": agent} if agent else {})}) + "\n" for number, (kind, data, agent) in enumerate(rows)), encoding="utf-8")
        with mock.patch.dict(os.environ, {"COPILOT_HOME": str(home)}):
            self.export()
        text = (self.own() / "job1" / "chat.jsonl").read_text(encoding="utf-8")
        line = json.loads(text.splitlines()[0])
        self.assertEqual(sorted(line), ["at", "end", "n", "prompt", "text", "tools"])
        self.assertEqual((line["text"], line["tools"]), ("done", ["bash"]))
        for gone in ("abc123def456", "TOOL-OUTPUT", "SUB-SAID"):
            self.assertNotIn(gone, text)

    def test_a_huge_chat_keeps_the_newest_rounds_under_the_cap(self) -> None:
        rounds = [{"at": "", "end": "", "prompt": f"round {number}", "texts": ["word " * 40000], "tools": []} for number in range(12)]
        rounds.append({"at": "", "end": "", "prompt": "p " * 2000000, "texts": [], "tools": []})
        for found in (rounds[:12], rounds):
            with mock.patch.object(chatrounds, "rounds_of", return_value=found):
                self.export()
            path = self.own() / "job1" / "chat.jsonl"
            self.assertLessEqual(path.stat().st_size, taskexport.FILE_CAP)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8").splitlines()[-1])["n"], len(found) - 1)
            self.assertIn({"file": "chat.jsonl", "why": taskexport.OLD_ROUNDS}, self.card("job1")["left_out"])

    def test_secrets_links_and_big_files_in_dev_stay_here(self) -> None:
        self.dev("r/ok.sql", "select 1;\n")
        self.dev("r/key.config", 'password = "hunter2hunter2"\n')
        self.dev("r/big.txt", "x " * 600000)
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "far.txt").write_text("FAR", encoding="utf-8")
        try:
            os.symlink(outside / "far.txt", self.root / TASK / "DEV" / "r" / "link.txt")
            os.symlink(outside, self.root / TASK / "DEV" / "r" / "linked")
        except (OSError, NotImplementedError):
            self.skipTest("no links here")
        self.export()
        self.assertEqual(sorted(path.name for path in (self.own() / "job1" / "dev" / "r").iterdir()), ["ok.sql"])
        self.assertEqual({item["file"]: item["why"] for item in self.card("job1")["left_out"]},
                         {"dev/r/key.config": taskexport.SECRET, "dev/r/big.txt": taskexport.BIG, "dev/r/link.txt": taskexport.LINK, "dev/r/linked": taskexport.LINK})

    def test_the_cap_of_a_whole_task(self) -> None:
        for number in range(3):
            self.dev(f"r/{number}.txt", "x " * 100)
        with mock.patch.object(taskexport, "TASK_CAP", (self.root / TASK / "TASK.md").stat().st_size + 100000):
            with mock.patch.object(taskexport, "TEXT_FILES", ()):
                with mock.patch.object(taskexport, "TASK_CAP", 450):
                    self.export()
        self.assertEqual([item["why"] for item in self.card("job1")["left_out"]], [taskexport.FULL])

    def test_unchanged_writes_nothing_and_a_removed_dev_file_leaves_the_copy(self) -> None:
        self.dev("r/a.sql", "a\n")
        self.dev("r/sub/b.sql", "b\n")
        place, digest = self.export()
        before = self.published()
        self.assertEqual(self.export(sent={place: digest}), (place, digest))
        self.assertEqual(self.published(), before)
        os.unlink(self.root / TASK / "DEV" / "r" / "sub" / "b.sql")
        self.export(sent={place: digest})
        self.assertFalse((self.own() / "job1" / "dev" / "r" / "sub").exists())
        self.assertEqual(self.published()[f"{self.own().name}/job1/dev/r/a.sql"], before[f"{self.own().name}/job1/dev/r/a.sql"])  # the same bytes are not written again

    def test_the_updated_time_is_the_end_of_the_turn(self) -> None:
        with task_ops.locked(self.root, TASK) as data:
            data["waiting"] = {"since": "2999-01-01T00:00:00+00:00", "why": "stopped"}
        self.export()
        self.assertEqual(self.card("job1")["updated_at"], "2999-01-01T00:00:00+00:00")

    def test_the_same_name_again_gets_a_folder_of_its_own(self) -> None:
        self.export()
        with task_ops.locked(self.root, TASK) as data:
            data["created_at"] = "2999-01-01T00:00:00+00:00"
        self.assertEqual(self.export()[0], "job1-2")
        self.assertEqual(self.export()[0], "job1-2")
        self.assertEqual([row["task"] for row in self.rows()], ["job1", "job1-2"])

    def test_a_task_of_the_harness_itself_is_never_published(self) -> None:
        folder = self.root / tasks.TASKS_DIR / ".dream-1" / ".task"
        folder.mkdir(parents=True)
        (folder / "task.json").write_text((self.root / TASK / ".task" / "task.json").read_text(encoding="utf-8"), encoding="utf-8")
        self.assertIsNone(self.export(f"{tasks.TASKS_DIR}/.dream-1"))
        self.assertEqual(list(self.team.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
