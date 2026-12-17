"""2.0: the harness remembers which jobs run long (`.harness/runtime/long-jobs.json`) and tells the agent, so that it hands such a job to the job watch by itself."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

from support import ENGINE, HarnessTestCase, pre_tool
from test_gate_external import SYSTEMS
from test_jobwatch import READ, Clock, Runner
from test_skillinject import SQL, InjectCase

from core import longjobs, messages, watches
from core.paths import cli_command
from modules.gate import handler, jobwatch
from modules.gate.commands import CommandError

TASK = "job2"
DAY = 86400
WARM = 15 * 60


def put(root: Path, objects: List[Dict[str, Any]]) -> None:
    path = longjobs.file_of(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "objects": objects}), encoding="utf-8")


def obj(job: str, minutes: int, system: str = "orders-dev", env: str = "dev", updated: Optional[float] = None, atleast: bool = False) -> Dict[str, Any]:
    now = time.time() if updated is None else updated
    return {"system": system, "env": env, "job": job, "updated": now, "runs": [{"seconds": minutes * 60, "at": now, "date": "2026-12-16", "atleast": atleast, "id": ""}]}


class FileTests(HarnessTestCase):
    """Points 1 and 2 and 8: what is kept, how many, for how long; a damaged file and two writers."""

    def keep(self, job: str, minutes: float, **more: Any) -> bool:
        options: Dict[str, Any] = dict(system="orders-dev", env="dev", job=job, seconds=int(minutes * 60), atleast=False, least=WARM)
        options.update(more)
        return longjobs.note(self.root, **options)

    def runs(self, job: str = "load_orders", system: str = "orders-dev", env: str = "dev") -> List[int]:
        return [run["seconds"] // 60 for item in longjobs.read(self.root) if item["job"].casefold() == job and item["system"] == system and item["env"] == env for run in item["runs"]]

    def test_only_a_run_that_reached_warm_minutes_is_kept(self) -> None:
        self.assertFalse(self.keep("load_orders", 14.9))
        self.assertFalse(longjobs.file_of(self.root).exists())
        self.assertTrue(self.keep("load_orders", 15))
        self.assertEqual(self.runs(), [15])

    def test_an_object_keeps_its_three_longest_and_a_shorter_run_is_not_written(self) -> None:
        for minutes in (20, 40, 30):
            self.keep("load_orders", minutes)
        self.assertEqual(self.runs(), [40, 30, 20])
        before = longjobs.file_of(self.root).read_text(encoding="utf-8")
        self.assertFalse(self.keep("load_orders", 16))  # shorter than all three: nothing is written
        self.assertEqual(longjobs.file_of(self.root).read_text(encoding="utf-8"), before)
        self.assertTrue(self.keep("load_orders", 25))
        self.assertEqual(self.runs(), [40, 30, 25])

    def test_the_object_is_connection_environment_and_job_name(self) -> None:
        self.keep("load_orders", 20)
        self.keep("load_orders", 30, env="ist")
        self.keep("load_orders", 40, system="orders-ist")
        self.keep("LOAD_ORDERS", 50)  # the same name in other letters is the same job
        self.assertEqual(len(longjobs.read(self.root)), 3)
        self.assertEqual(self.runs(), [50, 20])

    def test_a_run_older_than_90_days_goes_so_a_job_that_became_fast_shows_no_old_time(self) -> None:
        old = time.time() - 91 * DAY
        put(self.root, [dict(obj("load_orders", 120, updated=old)), obj("nightly_sync", 30)])
        self.assertEqual([item["job"] for item in longjobs.read(self.root)], ["nightly_sync"])
        self.keep("load_orders", 20)
        self.assertEqual(self.runs(), [20])

    def test_at_most_50_objects_and_the_one_without_a_new_record_for_longest_goes(self) -> None:
        now = time.time()
        put(self.root, [obj("job%02d" % number, 20, updated=now - (60 - number) * 60) for number in range(50)])  # job00 is the oldest
        self.assertEqual(len(longjobs.read(self.root)), 50)
        self.assertTrue(self.keep("job_new", 20))
        names = {item["job"] for item in longjobs.read(self.root)}
        self.assertEqual((len(names), "job00" in names, "job_new" in names, "job01" in names), (50, False, True, True))
        self.assertTrue(self.keep("job01", 30))  # an old object that gets a new record stays, and nothing goes: it is not a new object
        self.assertTrue(self.keep("job_x", 30))  # the next oldest goes
        names = {item["job"] for item in longjobs.read(self.root)}
        self.assertEqual((len(names), "job01" in names, "job02" in names), (50, True, False))

    def test_a_damaged_file_reads_as_empty_and_is_written_anew(self) -> None:
        path = longjobs.file_of(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        for text in ("{not json", "[]", '{"objects": 5}', '{"objects": [1, "x", {"system": 3}, {"system": "a", "job": "j", "runs": "no"}]}', "\x00\xff"):
            path.write_text(text, encoding="utf-8", errors="replace")
            self.assertEqual(longjobs.read(self.root), [], text)
            self.assertEqual(longjobs.connection_line(self.root, "orders-dev"), "")
            self.assertEqual(longjobs.names_in(self.root, {}, "load_orders"), "")
        self.assertTrue(self.keep("load_orders", 20))
        self.assertEqual(self.runs(), [20])

    def test_a_file_that_cannot_be_written_is_no_fault(self) -> None:
        longjobs.file_of(self.root).mkdir(parents=True)  # a folder where the file should be
        self.assertFalse(self.keep("load_orders", 20))
        self.assertEqual(longjobs.read(self.root), [])

    def test_odd_and_very_long_job_names(self) -> None:
        odd = 'Nightly "load" \'orders\'\nline 2\t\x07 ünï 订单 ; rm -rf / $(x) `y` {z}'
        self.assertTrue(self.keep(odd, 20))
        self.assertTrue(self.keep("x" * 5000, 30))
        found = {item["job"]: item for item in longjobs.read(self.root)}
        self.assertEqual(len(found), 2)
        self.assertTrue(all(len(name) <= longjobs.NAME_CAP for name in found))
        self.assertTrue(all("\n" not in name and "\x07" not in name for name in found))
        json.loads(longjobs.file_of(self.root).read_text(encoding="utf-8"))
        shown = longjobs.connection_line(self.root, "orders-dev")
        self.assertLess(len(shown), 600)
        self.assertEqual(longjobs.clean_name("  \n\t "), "")
        self.assertFalse(self.keep("\n", 20))

    def test_two_writers_at_once_lose_nothing(self) -> None:
        code = "import sys; sys.path.insert(0, %r)\nfrom pathlib import Path\nfrom core import longjobs\nfor number in range(20):\n    assert longjobs.note(Path(%r), 'orders-dev', 'dev', sys.argv[1] + str(number), 1200 + number, False, 900)\n" % (str(ENGINE), str(self.root))
        workers = [subprocess.Popen([sys.executable, "-c", code, tag]) for tag in ("a", "b")]
        self.assertEqual([worker.wait(timeout=120) for worker in workers], [0, 0])
        names = {item["job"] for item in longjobs.read(self.root)}
        self.assertEqual(names, {tag + str(number) for tag in "ab" for number in range(20)})


class WatchTests(HarnessTestCase):
    """Points 3 and 4: `--job` and `--ran` of the job watch, and what ends a record."""

    def setUp(self) -> None:
        super().setUp()
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": SYSTEMS}), encoding="utf-8")
        data = pre_tool("w", "run_in_terminal", {"command": "ls", "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        self.hook(data)
        made = self.cli("task", "new", TASK, "--kind", "rca", "--session-id", "w")
        self.assertEqual(made.returncode, 0, made.stderr)
        self.limits = watches.settings({})

    def watch(self, job: str = "load_orders", **extra: Any) -> Dict[str, Any]:
        options = {"label": "DEV load 1", "probe": READ, "done": "SUCCEEDED", "fail": "FAILED", "expect": "10m", "task": TASK, "job": job}
        options.update(extra)
        clock = Clock()
        return jobwatch.watch(self.root, runner=Runner([(0, "RUNNING")]), board=False, clock=clock, sleep=clock.sleep, **options)

    def end(self, answer: Dict[str, Any], text: str, minutes: float, code: int = 0) -> Dict[str, Any]:
        record = watches.find(self.root, TASK, answer["id"])
        watches.update(self.root, TASK, lambda items: [item.update(first=False) for item in items])
        at = record["created"] + minutes * 60
        return watches.look(self.root, TASK, answer["id"], runner=Runner([(code, text)]), now=at, limits=self.limits) or {}

    def kept(self) -> List[Tuple[str, str, str, int, bool]]:
        return [(item["system"], item["env"], item["job"], run["seconds"] // 60, run["atleast"]) for item in longjobs.read(self.root) for run in item["runs"]]

    def test_a_job_that_ended_well_after_the_warm_time_is_kept_with_its_time(self) -> None:
        answer = self.watch()
        self.assertNotIn(say_nojob(), answer["next"])
        self.end(answer, "SUCCEEDED", 47)
        self.assertEqual(self.kept(), [("cloud", "dev", "load_orders", 47, False)])

    def test_a_short_one_a_failed_one_a_stopped_one_and_one_not_seen_are_not_kept(self) -> None:
        self.end(self.watch(), "SUCCEEDED", 14)
        self.end(self.watch(job="b"), "FAILED", 50)
        stopped = self.watch(job="c")
        watches.set_state(self.root, TASK, stopped["id"], watches.STOPPED, why="job.stopped")
        blind = self.watch(job="d")
        watches.update(self.root, TASK, lambda items: [item.update(first=False) for item in items])
        for _ in range(3):
            watches.look(self.root, TASK, blind["id"], runner=Runner([(1, "boom")]), now=time.time() + 3000, limits=self.limits)
        self.assertEqual(watches.find(self.root, TASK, blind["id"])["state"], "blind")
        self.assertEqual(self.kept(), [])
        self.assertFalse(longjobs.file_of(self.root).exists())

    def test_one_watched_until_give_up_and_still_running_is_kept_as_at_least(self) -> None:
        answer = self.watch(give_up="30m")
        found = self.end(answer, "RUNNING", 31)
        self.assertEqual(found["state"], "timeout")
        self.assertEqual(self.kept(), [("cloud", "dev", "load_orders", 31, True)])

    def test_without_job_nothing_is_kept_and_the_answer_says_so_in_one_line(self) -> None:
        answer = self.watch(job="")
        self.assertIn(messages.text("longjob.nojob"), answer["next"])
        self.end(answer, "SUCCEEDED", 47)
        self.assertEqual(self.kept(), [])
        self.assertEqual(answer["next"].count("\n"), 0)

    def test_ran_is_added_to_the_time_watched(self) -> None:
        self.end(self.watch(ran="10m"), "SUCCEEDED", 8)  # 18 minutes in all
        self.end(self.watch(job="other"), "SUCCEEDED", 8)  # without --ran only the 8 watched: too short
        self.assertEqual(self.kept(), [("cloud", "dev", "load_orders", 18, False)])
        for bad in ("soon", "-5m", "0"):
            with self.assertRaises(CommandError, msg=bad):
                self.watch(ran=bad)

    def test_the_same_watch_watched_again_replaces_its_own_run(self) -> None:
        answer = self.watch(give_up="30m")
        self.end(answer, "RUNNING", 31)
        watches.set_state(self.root, TASK, answer["id"], watches.WATCHING)
        watches.look(self.root, TASK, answer["id"], runner=Runner([(0, "SUCCEEDED")]), now=watches.find(self.root, TASK, answer["id"])["created"] + 45 * 60, limits=self.limits)
        self.assertEqual(self.kept(), [("cloud", "dev", "load_orders", 45, False)])

    def test_a_broken_or_unwritable_file_never_harms_the_watch(self) -> None:
        path = longjobs.file_of(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{broken", encoding="utf-8")
        self.assertEqual(self.end(self.watch(), "SUCCEEDED", 30)["state"], "done")
        path.unlink()
        path.mkdir()
        self.assertEqual(self.end(self.watch(job="two"), "SUCCEEDED", 30)["state"], "done")
        with mock.patch.object(longjobs, "note", side_effect=OSError("disk")):
            self.assertEqual(self.end(self.watch(job="three"), "SUCCEEDED", 30)["state"], "done")

    def test_the_command_line_takes_the_two_options_and_the_hook_still_judges_the_read(self) -> None:
        line = 'harness job watch --label x --probe "%s" --done OK --expect 20m --job "load_orders" --ran 25m' % READ
        data = pre_tool("w", "run_in_terminal", {"command": line, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        self.assertNotEqual(self.hook(data).get("permissionDecision"), "deny")
        done = self.cli("job", "watch", "--label", "x", "--probe", READ, "--done", "SUCCEEDED", "--expect", "20m", "--job", "load_orders", "--ran", "25m", "--task", TASK)
        self.assertNotIn("unrecognized arguments", done.stderr)


def say_nojob() -> str:
    return messages.text("longjob.nojob")


class HintTests(InjectCase):
    """Points 5 and 6 through the real hook: the connection's long jobs with its details, a job named in a prompt or a command, the same read for the third time."""

    def setUp(self) -> None:
        super().setUp()
        self.new()
        put(self.root, [obj("load_orders", 47), obj("nightly_sync", 130, atleast=True), obj("other_conn_job", 90, system="elsewhere")])

    def test_the_connection_details_at_first_reach_come_with_its_long_jobs(self) -> None:
        reached = self.ran(SQL).get("additionalContext", "")
        self.assertIn("load_orders", reached)
        self.assertIn("47", reached)
        self.assertIn(messages.text("longjob.least"), reached)  # nightly_sync was still running when the watch gave up
        self.assertNotIn("other_conn_job", reached)  # another connection's
        self.assertNotIn("load_orders", self.ran("sqlcmd -S localhost,14332 -C -Q \"SELECT 2\"").get("additionalContext", ""))  # once

    def test_a_prompt_that_names_the_connection_gets_its_long_jobs_too(self) -> None:
        said = self.said("look at orders-dev")
        self.assertIn("load_orders", said)

    def test_a_prompt_that_names_a_job_gets_one_line_once_in_a_chat_that_has_a_connection(self) -> None:
        self.assertNotIn("load_orders", self.said("rerun load_orders please"))  # no connection named or reached in this chat yet: the file is not read
        self.ran(SQL)
        first = self.said("rerun LOAD_ORDERS please")
        self.assertIn(messages.text("longjob.named", command=cli_command(), job="load_orders", minutes=47, least=""), first)
        self.assertNotIn("nightly_sync", first)
        self.assertNotIn("load_orders", self.said("and load_orders again"))

    def test_a_command_that_names_a_job_gets_the_line_after_it_runs(self) -> None:
        self.ran(SQL)
        answer = self.ran('sqlcmd -S localhost,14332 -C -Q "SELECT 1 -- nightly_sync"')
        self.assertIn("nightly_sync", answer.get("additionalContext", ""))
        self.assertIn("130", answer.get("additionalContext", ""))
        self.assertNotEqual(answer.get("permissionDecision"), "deny")

    def test_the_same_read_for_the_third_time_gets_one_hint(self) -> None:
        texts = [self.ran(SQL).get("additionalContext", "") for _ in range(4)]
        repeat = messages.text("longjob.repeat", command=cli_command(), times=3)
        self.assertEqual([repeat in text for text in texts], [False, False, True, False])
        other = [self.ran('sqlcmd -S localhost,14332 -C -Q "SELECT %d"' % number).get("additionalContext", "") for number in (7, 8)]
        self.assertFalse(any(repeat in text for text in other))

    def test_a_chat_without_a_connection_never_reads_the_file(self) -> None:
        state: Dict[str, Any] = {}
        ctx = mock.Mock()
        ctx.module_state.return_value = state
        with mock.patch.object(longjobs, "read", side_effect=AssertionError("read")):
            self.assertIsNone(handler.long_job_prompt(mock.Mock(words="load_orders", prompt="load_orders"), ctx))

    def test_the_hints_are_never_a_block_and_a_damaged_file_gives_none(self) -> None:
        longjobs.file_of(self.root).write_text("{broken", encoding="utf-8")
        answer = self.ran(SQL)
        self.assertNotEqual(answer.get("permissionDecision"), "deny")
        self.assertNotIn("load_orders", answer.get("additionalContext", ""))


class TextTests(HarnessTestCase):
    def test_the_hint_text_and_the_rule_are_there_in_both_languages(self) -> None:
        for key in ("longjob.item", "longjob.least", "longjob.more", "longjob.connection", "longjob.named", "longjob.repeat", "longjob.nojob"):
            for language in ("en", "zh"):
                self.assertIn(key, messages.table(language), (key, language))
        agents = (Path(__file__).resolve().parents[2] / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("harness job watch --job", agents)
        for skill in ("sqlserver/skills/sqlserver-jobs", "ado/skills/ado-release", "ado/skills/ado-pipeline-triage"):
            text = (Path(__file__).resolve().parents[1] / "toolpacks" / skill / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("--job", text, skill)
            self.assertIn("--ran", text, skill)
