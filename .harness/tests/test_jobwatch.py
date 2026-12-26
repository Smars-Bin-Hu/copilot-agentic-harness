"""`harness job watch | wait | stop` and the board's watcher (1.9, the long job watch): a job started on a server is looked at by the board and its chat woken once."""

from __future__ import annotations

import json
import os
import types
from typing import Any, Dict, List, Optional, Tuple

import tempfile
import time
from pathlib import Path
from unittest import mock

from support import HarnessTestCase, pre_tool
from taskcase import TASK as BOARD_TASK
from test_boardserve import ServeCase
from test_gate_external import SYSTEMS

from core import connections, messages, watches
from core.paths import cli_command
from modules.gate import external, jobwatch
from modules.gate.commands import CommandError
from modules.task import boardserve, handler, promptsource

READ = "cloudctl --sub dev show --name j"
TASK = "job2"


class Runner:
    """A fake read: each call gives the next (exit code, output)."""

    def __init__(self, answers: List[Tuple[Optional[int], str]]) -> None:
        self.answers = list(answers)
        self.calls: List[str] = []

    def __call__(self, command: str) -> Tuple[Optional[int], str]:
        self.calls.append(command)
        return self.answers.pop(0) if self.answers else (0, "RUNNING")


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class JobWatchTests(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": SYSTEMS}), encoding="utf-8")
        data = pre_tool("w", "run_in_terminal", {"command": "ls", "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        self.hook(data)
        made = self.cli("task", "new", TASK, "--kind", "rca", "--session-id", "w")
        self.assertEqual(made.returncode, 0, made.stderr)
        self.limits = watches.settings({})

    def watch(self, answers: List[Tuple[Optional[int], str]], board: bool = False, **extra: Any) -> Dict[str, Any]:
        options = {"label": "DEV load 1", "probe": READ, "done": "SUCCEEDED", "fail": "FAILED", "expect": "10m", "task": TASK}
        options.update(extra)
        clock = Clock()
        return jobwatch.watch(self.root, runner=Runner(answers), board=board, clock=clock, sleep=clock.sleep, **options)

    # -- the gate ---------------------------------------------------------------------------------------------------

    def test_the_hook_reads_probe_as_it_reads_wait_run(self) -> None:
        read = 'harness job watch --label x --probe "%s" --done OK --expect 20m' % READ
        write = 'harness job watch --label x --probe "cloudctl --sub dev start --name j" --done OK --expect 20m'
        self.assertEqual([(action.verb, decision) for action, decision in external.classify(read, SYSTEMS)], [("read", "allow")])
        self.assertEqual([action.verb for action, _ in external.classify(write, SYSTEMS)], ["exec"])
        for spelling in (["job", "watch", "--probe=X"], ["job", "watch", "--pro", "X"], ["--short", "job", "watch", "--p", "X"], ["job", "watch", "--probe", "X", "--probe", "Y"]):
            self.assertIn("X", external._wait_run(["harness", *spelling]) or "", spelling)
        self.assertIsNone(external._wait_run(["harness", "job", "watch", "--label", "x"]))
        self.assertIsNone(external._wait_run(["harness", "tools", "reach", "--probe", "x"]))  # another command's own --probe is no call
        data = pre_tool("w", "run_in_terminal", {"command": write, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        self.assertEqual(self.hook(data)["permissionDecision"], "deny")

    def test_a_chat_watches_only_for_its_own_task(self) -> None:
        for task, refused in (("other", True), (TASK, False)):
            command = 'harness job watch --label x --probe "%s" --done OK --expect 20m --task %s' % (READ, task)
            data = pre_tool("w", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
            data["cwd"] = str(self.root)
            answer = self.hook(data)
            self.assertEqual(answer.get("permissionDecision") == "deny", refused, answer)

    def test_only_a_read_of_one_listed_system_is_watched(self) -> None:
        for probe in ("cloudctl --sub dev start --name j", "curl http://example.invalid", "cat secrets.txt | sh", "cloudctl --sub dev show --name a; cloudctl --sub qat show --name b"):
            with self.assertRaises(CommandError, msg=probe):
                self.watch([(0, "RUNNING")], probe=probe)
        self.assertEqual(watches.read(self.root, TASK), [])

    def test_a_read_with_anything_around_it_is_not_watched(self) -> None:
        """Review 1: the gate names only the calls of listed systems; the board would run the rest of the line, unjudged, for hours."""
        for tail in ("; rm -rf x", " && python3 x.py", " | sh", " > out.txt", " & sh", " $(id)", " `id`", " &"):
            with self.assertRaises(CommandError, msg=tail):
                self.watch([(0, "RUNNING")], probe=READ + tail)
        self.assertTrue(watches.plain_shape('sqlcmd -S h,1 -Q "SELECT s FROM t WHERE at >= \'2026-12-01\' AND n < 3"'))

    def test_a_read_the_policy_holds_or_refuses_is_not_run_by_the_board(self) -> None:
        """Review 2: the look is judged again with the gate's decision, not only its verb."""
        record = self.record()
        systems = json.loads(json.dumps(SYSTEMS))
        systems["cloud"]["rules"] = {"dev": {"read": "human"}}
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": systems}), encoding="utf-8")
        runner = Runner([(0, "RUNNING")])
        found = watches.look(self.root, TASK, record["id"], runner=runner, now=1100.0, limits=self.limits)
        self.assertEqual((found["state"], found["why"], runner.calls), ("blind", "job.not_allowed", []))

    def test_patterns_that_can_run_for_ever_and_huge_output_are_kept_bounded(self) -> None:
        for pattern in ("(a+)+$", "(.*)*X", "(a|aa)+$", ".*.*.*X", "x" * 400):
            with self.assertRaises(CommandError, msg=pattern):
                self.watch([(0, "RUNNING")], done=pattern)
        record = self.record()
        self.look(record, (0, "A" * 1_000_000 + "\nRUNNING"))
        kept = watches.out_file(self.root, TASK, record).read_text(encoding="utf-8")
        self.assertLessEqual(len(kept), watches.OUTPUT_CAP)

    def test_a_job_of_another_task_cannot_be_waited_for_or_stopped(self) -> None:
        from modules.gate import harnesscmd

        (self.root / ".workspace" / "sandbox" / "tasks" / "job3").mkdir()
        theirs = watches.register(self.root, "job3", "x", READ, "OK", "", 600, limits=self.limits)
        mine = ".workspace/sandbox/tasks/" + TASK
        self.assertEqual(harnesscmd.job_task_refusal("harness job wait %s" % theirs["id"], mine, self.root), "job3")
        self.assertEqual(harnesscmd.job_task_refusal("harness job stop %s" % theirs["id"], mine, self.root), "job3")
        self.assertIsNone(harnesscmd.job_task_refusal("harness job wait %s" % theirs["id"], ".workspace/sandbox/tasks/job3", self.root))

    def test_bad_inputs_are_refused(self) -> None:
        for extra in ({"expect": "soon"}, {"done": "("}, {"every": "10s"}, {"expect": "2h", "give_up": "1h"}, {"task": "nope"}):
            with self.assertRaises(CommandError, msg=str(extra)):
                self.watch([(0, "RUNNING")], **extra)

    # -- watch: the first look and what to do next ----------------------------------------------------------------

    def test_a_short_job_is_waited_for_warm_and_its_output_kept_as_it_is(self) -> None:
        found = self.watch([(0, "RUNNING password=Secret123xyz")])
        self.assertEqual((found["state"], found["looked_by"], found["system"], found["env"]), ("watching", "here", "cloud", "dev"))
        self.assertIn("job wait " + found["id"], found["next"])
        kept = (watches.folder_of(self.root, TASK) / found["out"]).read_text(encoding="utf-8")
        self.assertIn("Secret123xyz", kept)
        self.assertEqual(found["out"], "RUNS/dev/job-%s.txt" % found["id"])

    def test_a_long_job_is_left_to_the_board_at_once(self) -> None:
        found = self.watch([(0, "RUNNING")], board=True, expect="90m")  # the board does not look (no board in the test): looked at here after the wait for it
        self.assertEqual(found["looked_by"], "here")
        self.assertIn("TASK.md", found["next"])
        self.assertNotIn("job wait", found["next"])

    def test_with_no_board_the_agent_is_told_it_waits_and_looks_itself(self) -> None:
        found = self.watch([(0, "RUNNING")], board=False, expect="90m")
        self.assertIn("job wait " + found["id"], found["next"])

    def test_the_first_look_that_says_ended_is_the_last_run_not_this_one(self) -> None:
        """LJ-24: a query that takes the job's newest row sees the last run's SUCCEEDED before this run writes its own."""
        for said in ("SUCCEEDED", "FAILED"):
            found = self.watch([(0, said)])
            self.assertEqual((found["state"], found["exit_code"]), ("stopped", 1))
            self.assertIn("--probe", found["next"])

    def test_the_same_read_again_replaces_the_old_record(self) -> None:
        first = self.watch([(0, "RUNNING")])
        second = self.watch([(0, "RUNNING")])
        self.assertEqual([item["id"] for item in watches.read(self.root, TASK)], [second["id"]])
        self.assertNotEqual(first["id"], second["id"])

    def test_more_than_max_jobs_are_refused(self) -> None:
        limits = dict(self.limits, max_jobs=1)
        watches.register(self.root, TASK, "a", READ, "OK", "", 600, limits=limits)
        with self.assertRaises(watches.WatchError):
            watches.register(self.root, TASK, "b", READ.replace("--name j", "--name k"), "OK", "", 600, limits=limits)

    # -- looks ------------------------------------------------------------------------------------------------------

    def record(self, **extra: Any) -> Dict[str, Any]:
        options = dict(label="L", probe=READ, done="SUCCEEDED", fail="FAILED", expect=600, now=1000.0, limits=self.limits)
        options.update(extra)
        record = watches.register(self.root, TASK, **options)
        watches.update(self.root, TASK, lambda items: [item.update(first=False) for item in items])  # past the first look
        return record

    def look(self, record: Dict[str, Any], answer: Tuple[Optional[int], str], at: float = 1100.0) -> Dict[str, Any]:
        return watches.look(self.root, TASK, record["id"], runner=Runner([answer]), now=at, limits=self.limits) or {}

    def test_fail_is_read_first_then_done_then_the_exit_code(self) -> None:
        self.assertEqual(watches.outcome("SUCCEEDED and FAILED", 0, "SUCCEEDED", "FAILED"), "failed")
        self.assertEqual(watches.outcome("SUCCEEDED", 1, "SUCCEEDED", "FAILED"), "done")
        self.assertEqual(watches.outcome("RUNNING", 0, "SUCCEEDED", "FAILED"), "running")
        self.assertEqual(watches.outcome("RUNNING", 2, "SUCCEEDED", "FAILED"), "error")
        self.assertEqual(watches.outcome("", None, "SUCCEEDED", ""), "error")

    def test_three_errors_in_a_row_make_it_blind_and_a_good_look_counts_from_none(self) -> None:
        record = self.record()
        self.assertEqual(self.look(record, (1, "boom"))["errors"], 1)
        self.assertEqual(self.look(record, (0, "RUNNING"))["errors"], 0)
        self.look(record, (1, "boom"))
        self.look(record, (None, "(no answer)"))
        found = self.look(record, (1, "boom"))
        self.assertEqual((found["state"], found["why"]), ("blind", "job.errors"))

    def test_a_look_the_gate_no_longer_passes_is_not_run(self) -> None:
        record = self.record()
        runner = Runner([(0, "SUCCEEDED")])
        found = watches.look(self.root, TASK, record["id"], runner=runner, now=1100.0, limits=self.limits, judged=lambda command: (False, "", "", "job.not_read"))
        self.assertEqual((found["state"], runner.calls), ("blind", []))

    def test_the_default_give_up_time_does_not_follow_the_guess(self) -> None:
        for expect, hours in ((60, 6), (5400, 6), (5 * 3600, 6), (6 * 3600, 24), (30 * 3600, 30)):
            with self.subTest(expect=expect):
                self.assertEqual(hours * 3600, self.record(expect=expect)["give_up"])
        self.assertEqual(1200, self.record(give_up=1200)["give_up"], "what the agent gives is kept")

    def test_past_give_up_it_times_out_and_the_person_can_wait_longer(self) -> None:
        record = self.record(give_up=1200)
        found = self.look(record, (0, "RUNNING"), at=1000.0 + 1300)
        self.assertEqual(found["state"], "timeout")
        again = watches.set_state(self.root, TASK, record["id"], watches.WATCHING, now=2300.0)
        self.assertEqual(again["state"], "watching")
        self.assertGreater(again["give_up"], 1300)

    def test_a_look_is_due_by_its_interval_and_all_are_due_after_a_start(self) -> None:
        record = self.record(every=120)
        self.look(record, (0, "RUNNING"), at=1100.0)
        self.assertEqual(watches.due(self.root, now=1150.0), [])
        self.assertEqual(watches.due(self.root, now=1221.0), [(TASK, record["id"])])
        self.assertEqual(watches.look_all_now(self.root, now=1150.0), 1)
        self.assertEqual(watches.due(self.root, now=1150.0), [(TASK, record["id"])])

    # -- telling the agent once -------------------------------------------------------------------------------------

    def test_a_failure_wakes_at_once_a_success_waits_for_the_others(self) -> None:
        one, two = self.record(), self.record(probe=READ.replace("--name j", "--name k"))
        self.look(one, (0, "SUCCEEDED"))
        self.assertEqual(watches.ready_to_wake(self.root, TASK), [])  # two still runs
        self.look(two, (0, "FAILED"))
        self.assertEqual(sorted(item["id"] for item in watches.ready_to_wake(self.root, TASK)), sorted([one["id"], two["id"]]))

    def test_the_warm_wait_takes_the_end_and_no_other_route_tells_it_again(self) -> None:
        record = self.record()
        self.look(record, (0, "SUCCEEDED"))
        found = jobwatch.wait(self.root, record["id"], board=True, clock=Clock(), sleep=lambda s: None)
        self.assertIn("SUCCEEDED", found["next"])
        self.assertEqual(watches.find(self.root, TASK, record["id"])["told"], "wait")
        ctx = types.SimpleNamespace(root=self.root)
        self.assertEqual(handler.watched_news(ctx, {"task": ".workspace/sandbox/tasks/" + TASK}, "stop"), "")
        again = jobwatch.wait(self.root, record["id"], board=True, clock=Clock(), sleep=lambda s: None)
        self.assertNotIn("SUCCEEDED", again["next"])

    def test_the_stop_hook_tells_an_end_the_agent_missed(self) -> None:
        record = self.record()
        self.look(record, (0, "FAILED"))
        ctx = types.SimpleNamespace(root=self.root)
        text = handler.watched_news(ctx, {"task": ".workspace/sandbox/tasks/" + TASK}, "stop")
        self.assertIn("L", text)
        self.assertEqual(watches.find(self.root, TASK, record["id"])["told"], "stop")
        self.assertEqual(handler.watched_news(ctx, {"task": ".workspace/sandbox/tasks/" + TASK}, "prompt"), "")

    def test_warm_waiting_ends_at_warm_minutes_over_all_waits(self) -> None:
        record = self.record()
        clock = Clock()
        laps = []
        while True:
            found = jobwatch.wait(self.root, record["id"], board=True, clock=clock, sleep=clock.sleep)
            laps.append(found)
            if not found.get("again"):
                break
        self.assertEqual(watches.find(self.root, TASK, record["id"])["warm_used"], 15 * 60)
        self.assertEqual(len(laps), 4)  # 4 + 4 + 4 + 3 minutes
        self.assertIn("TASK.md", laps[-1]["next"])
        self.assertEqual(jobwatch.wait(self.root, record["id"], board=True, clock=clock, sleep=clock.sleep)["waiting"], True)

    def test_with_no_board_the_wait_looks_itself(self) -> None:
        record = self.record(every=120)
        clock = Clock()
        runner = Runner([(0, "SUCCEEDED")])
        found = jobwatch.wait(self.root, record["id"], runner=runner, board=False, clock=clock, sleep=clock.sleep)
        self.assertEqual(len(runner.calls), 1)
        self.assertIn("SUCCEEDED", found["next"])

    def test_stop_ends_the_watch(self) -> None:
        record = self.record()
        jobwatch.stop(self.root, record["id"])
        self.assertEqual(watches.find(self.root, TASK, record["id"])["state"], "stopped")
        self.assertEqual(watches.due(self.root, now=99999.0), [])
        with self.assertRaises(CommandError):
            jobwatch.stop(self.root, "nope")

    # -- the board --------------------------------------------------------------------------------------------------

    def board(self, chat: str = "idle", sent: str = "") -> Any:
        """A stand-in Board with the watcher's methods: the chat is `idle` (steer refused) or `busy`; `sent` is the refusal of the send ("" = it went)."""
        stub = types.SimpleNamespace(root=self.root, sends=[], WATCH_IDLE_S=60.0, WATCH_JUMP_S=120.0, WATCH_ALL_S=900.0)
        stub.watch_names = lambda: boardserve.Board.watch_names(stub)
        stub.watch_heard = lambda task, part: boardserve.Board.watch_heard(stub, task, part)
        stub.link = types.SimpleNamespace(check=lambda task, kind: "not-busy" if chat == "idle" else "")
        stub.wake_reason = lambda task, text: (stub.sends.append(text), (sent, sent))[1]
        stub.watch_mark = lambda name, watch_id, how: boardserve.Board.watch_mark(stub, name, watch_id, how)
        stub.watch_say = boardserve.Board.watch_say
        stub.watch_wake = lambda name: boardserve.Board.watch_wake(stub, name)
        return stub

    def test_the_board_wakes_an_idle_chat_once(self) -> None:
        record = self.record()
        self.look(record, (0, "SUCCEEDED"))
        stub = self.board()
        self.assertEqual(stub.watch_wake(TASK), "message")
        self.assertEqual(stub.watch_wake(TASK), "")
        self.assertEqual(len(stub.sends), 1)
        self.assertEqual(watches.find(self.root, TASK, record["id"])["told"], "message")

    def test_a_busy_chat_is_left_to_the_stop_hook(self) -> None:
        record = self.record()
        self.look(record, (0, "SUCCEEDED"))
        stub = self.board(chat="busy")
        self.assertEqual(stub.watch_wake(TASK), "busy")
        self.assertEqual(stub.sends, [])

    def test_a_send_with_no_clear_answer_is_never_sent_again(self) -> None:
        record = self.record()
        self.look(record, (0, "SUCCEEDED"))
        stub = self.board(sent="timeout")
        self.assertEqual(stub.watch_wake(TASK), "unsure")
        self.assertEqual(stub.watch_wake(TASK), "")
        self.assertEqual(len(stub.sends), 1)

    def test_a_plain_refusal_is_tried_again_next_round(self) -> None:
        record = self.record()
        self.look(record, (0, "SUCCEEDED"))
        stub = self.board(sent="unbound")
        stub.watch_wake(TASK)
        self.assertEqual(watches.find(self.root, TASK, record["id"])["told"], "")
        stub.watch_wake(TASK)
        self.assertEqual(len(stub.sends), 2)

    def test_a_route_that_takes_the_end_first_keeps_the_board_from_sending_it(self) -> None:
        """Review 4: the person's message lands between the board's choice and its mark."""
        record = self.record()
        self.look(record, (0, "SUCCEEDED"))
        stub = self.board()
        original = watches.wake_text

        def taken_meanwhile(root: Any, task: str, records: Any, say: Any) -> str:
            watches.claim(self.root, TASK, [record["id"]], "prompt")
            return original(root, task, records, say)

        watches.wake_text = taken_meanwhile
        try:
            self.assertEqual(stub.watch_wake(TASK), "")
        finally:
            watches.wake_text = original
        self.assertEqual((stub.sends, watches.find(self.root, TASK, record["id"])["told"]), ([], "prompt"))

    def test_a_look_that_breaks_waits_its_interval_and_a_board_start_settles_calling(self) -> None:
        """Review 5: no read every second; no end lost in `calling`."""
        record = self.record(every=120)
        stub = self.board()
        stub.watch_once = lambda now=None: boardserve.Board.watch_once(stub, now)
        original = watches.look

        def broken(*args: Any, **kwargs: Any) -> Any:
            raise TimeoutError("lock")

        watches.look = broken
        try:
            stub.watch_once(now=1001.0)
        finally:
            watches.look = original
        found = watches.find(self.root, TASK, record["id"])
        self.assertEqual((found["errors"], found["next_at"] > 1001.0), (1, True))
        watches.update(self.root, TASK, lambda items: [item.update(state="done", told="calling") for item in items])
        self.assertEqual(watches.calling_to_unsure(self.root), 1)
        self.assertEqual(watches.ready_to_wake(self.root, TASK), [])  # the board does not send it again
        ctx = types.SimpleNamespace(root=self.root)
        self.assertEqual(handler.watched_news(ctx, {"task": ".workspace/sandbox/tasks/" + TASK}, "stop"), "")  # nor the hooks: the board's message may have arrived (review 2)
        jobwatch.wait(self.root, record["id"], board=True, clock=Clock(), sleep=lambda s: None)
        self.assertEqual(watches.find(self.root, TASK, record["id"])["told"], "wait")  # the agent that asks gets it

    def test_the_loop_looks_at_start_survives_an_error_and_stops(self) -> None:
        record = self.record()
        stub = self.board()
        calls = []
        stub.watch_once = lambda now=None: (calls.append(1), (_ for _ in ()).throw(RuntimeError("x")) if len(calls) == 1 else 5.0)[1]
        waits = iter([False, True])
        boardserve.Board.watch_loop(stub, wait=lambda seconds: next(waits), clock=lambda: 0.0)
        self.assertEqual(len(calls), 2)
        self.assertLessEqual(watches.find(self.root, TASK, record["id"])["next_at"], 1000.0 + 1)  # looked at at once after the start

    def test_a_notice_from_the_command_nudges_the_watcher(self) -> None:
        """Review 3: `/api/notice` passed only five parts and never reached the watcher."""
        from modules.task import boardstream

        nudged = []
        answers = []
        board = types.SimpleNamespace(root=self.root, hub=types.SimpleNamespace(touch=lambda name, part: None), notices=types.SimpleNamespace(take=lambda: True),
                                      watch_heard=lambda name, part: nudged.append((name, part)))
        web = types.SimpleNamespace(client_address=("127.0.0.1", 1), answer=lambda code, body: answers.append(code))
        boardstream.notice(web, board, {"task": TASK, "part": "watch"})
        self.assertEqual(nudged, [(TASK, "watch")])

    def test_the_board_looks_first_when_it_runs(self) -> None:
        clock = Clock()

        def board_looks(seconds: float) -> None:  # the board's watcher, while the command waits for its first look
            for name, watch_id in watches.due(self.root, now=10**12):
                watches.look(self.root, name, watch_id, runner=Runner([(0, "RUNNING")]))
            clock.sleep(seconds)

        found = jobwatch.watch(self.root, "L", READ, "SUCCEEDED", "FAILED", "10m", task=TASK, runner=Runner([]), board=True, clock=clock, sleep=board_looks)
        self.assertEqual(found["looked_by"], "board")

    def test_a_round_looks_at_what_is_due_and_stops_a_closed_task(self) -> None:
        record = self.record()
        stub = self.board()
        stub.watch_once = lambda now=None: boardserve.Board.watch_once(stub, now)
        found = watches.find(self.root, TASK, record["id"])
        self.assertEqual(found["looks"], 0)
        original = watches.default_runner
        watches.default_runner = lambda root, folder, env=None: Runner([(0, "RUNNING")])
        try:
            delay = stub.watch_once(now=1001.0)
        finally:
            watches.default_runner = original
        self.assertEqual(watches.find(self.root, TASK, record["id"])["looks"], 1)
        self.assertGreaterEqual(delay, 1.0)
        state = watches.folder_of(self.root, TASK) / ".task" / "task.json"
        data = json.loads(state.read_text(encoding="utf-8"))
        data["status"] = "closed"
        state.write_text(json.dumps(data), encoding="utf-8")
        watches.update(self.root, TASK, lambda items: [item.update(next_at=0) for item in items])
        stub.watch_once(now=99999.0)
        self.assertEqual(watches.find(self.root, TASK, record["id"])["state"], "stopped")

    def test_the_page_gets_the_jobs_facts(self) -> None:
        record = self.record()
        self.look(record, (0, "line 1\nRUNNING"), at=1000.0 + 700)
        row = watches.page(self.root, TASK, self.say, now=1000.0 + 700)[0]
        self.assertEqual((row["id"], row["state"], row["created"], row["last"], row["looks"], row["why"]), (record["id"], "watching", 1000.0, "RUNNING", 1, ""))
        self.assertNotIn("late", row, "the expected time is a guess: the page is not told a job is late")

    def test_what_the_page_shows_goes_after_a_while(self) -> None:
        def shown(at: float) -> List[str]:
            return [row["state"] for row in watches.page(self.root, TASK, self.say, now=at)]

        record = self.record()
        self.look(record, (0, "SUCCEEDED"), at=1100.0)
        self.assertEqual(shown(1100.0 + 2000), ["done"], "the agent was not told yet")
        watches.told(self.root, TASK, record["id"], "message")
        self.assertEqual((shown(1200.0), shown(1100.0 + 2000)), (["done"], []))
        first = self.record(probe=READ.replace("WHERE", "where"))
        watches.update(self.root, TASK, lambda items: [item.update(state="stopped", ended=1100.0, why="job.first_failed") for item in items if item["id"] == first["id"]])
        self.assertEqual(shown(1200.0), ["done"], "a hand-over that failed at once is not shown")
        watches.update(self.root, TASK, lambda items: [item.update(why="job.stopped") for item in items if item["id"] == first["id"]])
        self.assertEqual(shown(1200.0), ["done", "stopped"])

    def test_the_persons_buttons_stop_look_again_and_tell_again(self) -> None:
        stub, record = self.board(), self.record()
        stub.target, heard = lambda data: (".workspace/sandbox/tasks/" + TASK, {}), []
        stub.watch_heard = lambda *given: heard.append(given)
        press = lambda do, ident=record["id"]: boardserve.Board.jobwatch(stub, {"task": TASK, "id": ident, "do": do})
        state = lambda: {key: watches.find(self.root, TASK, record["id"]).get(key) for key in ("state", "told")}
        press("stop")
        self.assertEqual(state()["state"], "stopped")
        press("again")
        self.assertEqual(state()["state"], "watching")
        self.assertEqual(heard, [(TASK, "watch")], "the watcher is told, it does not search")
        self.look(record, (0, "SUCCEEDED"), at=time.time())
        watches.told(self.root, TASK, record["id"], "unsure")
        self.assertEqual(watches.ready_to_wake(self.root, TASK), [])
        press("tell")
        self.assertEqual([item["id"] for item in watches.ready_to_wake(self.root, TASK)], [record["id"]])
        watches.told(self.root, TASK, record["id"], "message")
        press("tell")
        self.assertEqual(state()["told"], "message", "a message that went is not sent twice")
        for do, ident in (("cancel", record["id"]), ("stop", "w0000000")):
            with self.assertRaises(Exception):
                press(do, ident)

    def test_a_job_stopped_for_longer_than_its_give_up_time_is_really_looked_at_again(self) -> None:
        record = self.record(give_up=1200)
        watches.set_state(self.root, TASK, record["id"], "stopped", now=1100.0)
        again = watches.set_state(self.root, TASK, record["id"], "watching", now=9000.0)
        self.assertGreater(again["give_up"], 8000)

    def test_the_live_answer_comes_again_when_a_job_changed_and_the_chat_did_not(self) -> None:
        row = {"state": "quiet", "state_why": "idle", "state_v": 7, "watch": [{"id": "w1", "looks": 1}]}
        link = types.SimpleNamespace(live=lambda task, rev, have: {"rev": "c1:3", "same": True} if rev == "c1:3" else {"rev": "c1:3", "items": []})
        stub = types.SimpleNamespace(link=link, row_name=lambda task: TASK, peek_row=lambda name: row, with_event_head=lambda task, answer: answer)
        ask = lambda rev: boardserve.Board.live_answer(stub, TASK, rev, 5)
        first = ask("")
        self.assertEqual(first["row"]["watch"], row["watch"])
        self.assertTrue(ask(first["rev"]).get("same"))
        row["watch"] = [{"id": "w1", "looks": 2}]
        self.assertEqual(ask(first["rev"])["row"]["watch"][0]["looks"], 2)
        row["watch"] = []
        self.assertNotIn("watch", ask(first["rev"])["row"])

    def test_the_row_of_a_task_carries_its_jobs(self) -> None:
        stub = self.board()
        stub.watch_say = self.say
        rows = [{"status": "open", "task": ".workspace/sandbox/tasks/" + TASK}, {"status": "closed", "task": ".workspace/sandbox/tasks/" + TASK}]
        boardserve.Board._watch_rows(stub, rows)
        self.assertNotIn("watch", rows[0])
        watches.register(self.root, TASK, "L", READ, "SUCCEEDED", "FAILED", 600)
        boardserve.Board._watch_rows(stub, rows)
        self.assertEqual((rows[0]["watching"], rows[0]["watch"][0]["label"], "watch" in rows[1]), (1, "L", False))

    # -- a job the board can no longer see (timeout, blind) is told once too -------------------------------

    NEWS = {"task": ".workspace/sandbox/tasks/" + TASK}

    @staticmethod
    def say(key: str, **values: Any) -> str:
        """The words of the language the tests speak (zh, support.py), as the code that sends them makes them."""
        return messages.text(key, command=cli_command(), **values)

    def timed_out(self, **extra: Any) -> Dict[str, Any]:
        record = self.record(give_up=1200, **extra)
        self.assertEqual(self.look(record, (0, "RUNNING"), at=1000.0 + 1300)["state"], "timeout")
        return record

    def blind(self, **extra: Any) -> Dict[str, Any]:
        record = self.record(**extra)
        for at in (1100.0, 1200.0, 1300.0):
            found = self.look(record, (1, "Sqlcmd: Error: Login failed for user 'x'."), at=at)
        self.assertEqual((found["state"], found["why"]), ("blind", "job.errors"))
        return record

    def test_a_timed_out_job_wakes_the_chat_once_and_at_once_in_its_own_words(self) -> None:
        other = self.record(probe=READ.replace("--name j", "--name k"))
        record = self.timed_out(then="check the row counts")
        self.assertEqual(watches.find(self.root, TASK, other["id"])["state"], "watching")  # another job still runs: this one does not wait for it
        stub = self.board()
        self.assertEqual(stub.watch_wake(TASK), "message")
        self.assertEqual(stub.watch_wake(TASK), "")
        self.assertEqual((len(stub.sends), watches.find(self.root, TASK, record["id"])["told"]), (1, "message"))
        text = stub.sends[0]
        for words in (self.say("job.lost.head", count=1), self.say("job.lost.timeout", give_up="20m"), READ, "check the row counts", self.say("job.lost.tail"),
                      cli_command() + " job watch"):
            self.assertIn(words, text)
        self.assertNotIn(self.say("job.wake.head", count=1), text)
        self.assertNotIn("{", text)  # nothing left unfilled
        self.assertEqual(promptsource.source_of(text), promptsource.BOARD)

    def test_a_blind_job_wakes_once_with_the_count_and_the_last_error_line(self) -> None:
        record = self.blind()
        stub = self.board()
        self.assertEqual(stub.watch_wake(TASK), "message")
        self.assertEqual(stub.watch_wake(TASK), "")
        self.assertEqual(len(stub.sends), 1)
        self.assertIn(self.say("job.lost.errors", count=3, line="Sqlcmd: Error: Login failed for user 'x'."), stub.sends[0])
        self.assertEqual(watches.find(self.root, TASK, record["id"])["told"], "message")

    def test_a_read_the_gate_no_longer_passes_wakes_once_and_says_so(self) -> None:
        record = self.record()
        watches.look(self.root, TASK, record["id"], runner=Runner([]), now=1100.0, limits=self.limits, judged=lambda command: (False, "cloud", "dev", "job.not_allowed"))
        stub = self.board()
        self.assertEqual(stub.watch_wake(TASK), "message")
        self.assertIn(self.say("job.lost.gate", why=self.say("job.not_allowed")), stub.sends[0])
        self.assertEqual(stub.watch_wake(TASK), "")

    def test_a_busy_chat_gets_a_lost_job_from_the_stop_hook_and_no_route_tells_it_again(self) -> None:
        record = self.timed_out()
        stub = self.board(chat="busy")
        self.assertEqual((stub.watch_wake(TASK), stub.sends), ("busy", []))
        ctx = types.SimpleNamespace(root=self.root)
        block = handler.watch_stop(ctx, dict(self.NEWS))
        self.assertTrue(block.block)
        self.assertTrue(block.reason.startswith(self.say("job.stop.note.lost", text="")), block.reason[:80])
        self.assertFalse(block.reason.startswith(self.say("job.stop.note", text="")))
        self.assertEqual(promptsource.source_of(block.reason), promptsource.BOARD)
        self.assertEqual(watches.find(self.root, TASK, record["id"])["told"], "stop")
        self.assertIsNone(handler.watch_stop(ctx, dict(self.NEWS)))
        self.assertEqual(handler.watched_news(ctx, dict(self.NEWS), "prompt", "job.prompt.note", "job.prompt.note.lost"), "")
        self.assertEqual(self.board().watch_wake(TASK), "")

    def test_the_person_writes_first_and_the_lost_job_comes_with_the_message(self) -> None:
        record = self.blind()
        ctx = types.SimpleNamespace(root=self.root)
        text = handler.watched_news(ctx, dict(self.NEWS), "prompt", "job.prompt.note", "job.prompt.note.lost")
        self.assertTrue(text.startswith(self.say("job.prompt.note.lost", text="")), text[:80])
        self.assertEqual(watches.find(self.root, TASK, record["id"])["told"], "prompt")
        self.assertIsNone(handler.watch_stop(ctx, dict(self.NEWS)))
        self.assertEqual(self.board().watch_wake(TASK), "")

    def test_an_end_keeps_its_own_line_and_a_mixed_message_has_both_parts(self) -> None:
        done = self.record(probe=READ.replace("--name j", "--name k"))
        self.look(done, (0, "SUCCEEDED"))
        self.timed_out()
        ctx = types.SimpleNamespace(root=self.root)
        text = handler.watch_stop(ctx, dict(self.NEWS)).reason
        self.assertTrue(text.startswith(self.say("job.stop.note", text="")))
        self.assertLess(text.index(self.say("job.wake.head", count=1)), text.index(self.say("job.lost.head", count=1)))

    def test_the_warm_wait_gives_a_lost_job_and_nothing_wakes_for_it_after(self) -> None:
        record = self.timed_out()
        found = jobwatch.wait(self.root, record["id"], board=True, clock=Clock(), sleep=lambda s: None)
        self.assertEqual(found["exit_code"], 1)
        self.assertIn(self.say("job.lost.head", count=1), found["next"])
        self.assertEqual(watches.find(self.root, TASK, record["id"])["told"], "wait")
        again = jobwatch.wait(self.root, record["id"], board=True, clock=Clock(), sleep=lambda s: None)
        self.assertEqual(again["next"], self.say("job.next.told_lost", id=record["id"]))
        self.assertEqual(self.board().watch_wake(TASK), "")
        self.assertIsNone(handler.watch_stop(types.SimpleNamespace(root=self.root), dict(self.NEWS)))

    def test_a_first_look_that_is_blind_is_told_by_the_command_and_not_again(self) -> None:
        answers = [(True, "cloud", "dev", ""), (False, "cloud", "dev", "job.not_allowed")]  # the command's own judgment passes; the look's does not
        with mock.patch.object(watches, "judge", side_effect=lambda *a, **k: answers.pop(0)):
            found = self.watch([])
        self.assertEqual((found["state"], found["exit_code"]), ("blind", 1))
        self.assertEqual(watches.find(self.root, TASK, found["id"])["told"], "wait")
        self.assertEqual(self.board().watch_wake(TASK), "")
        self.assertIsNone(handler.watch_stop(types.SimpleNamespace(root=self.root), dict(self.NEWS)))

    def test_watched_again_after_a_timeout_its_end_is_news_again(self) -> None:
        record = self.timed_out()
        stub = self.board()
        self.assertEqual(stub.watch_wake(TASK), "message")
        watches.set_state(self.root, TASK, record["id"], watches.WATCHING, now=2400.0)
        self.assertEqual(watches.find(self.root, TASK, record["id"])["told"], "")
        self.assertEqual(stub.watch_wake(TASK), "")  # it runs: nothing to tell
        self.look(record, (0, "SUCCEEDED"), at=2500.0)
        self.assertEqual(stub.watch_wake(TASK), "message")
        self.assertEqual(stub.watch_wake(TASK), "")
        self.assertEqual(len(stub.sends), 2)
        self.assertIn(self.say("job.wake.head", count=1), stub.sends[1])

    def test_a_job_watched_again_between_the_boards_choice_and_its_mark_is_not_sent(self) -> None:
        record = self.timed_out()
        stub = self.board()
        original = watches.wake_text

        def watched_again_meanwhile(root: Any, task: str, records: Any, say: Any) -> str:
            watches.set_state(self.root, TASK, record["id"], watches.WATCHING, now=2400.0)
            return original(root, task, records, say)

        with mock.patch.object(watches, "wake_text", watched_again_meanwhile):
            self.assertEqual(stub.watch_wake(TASK), "")
        self.assertEqual((stub.sends, watches.find(self.root, TASK, record["id"])["told"]), ([], ""))
        self.look(record, (0, "SUCCEEDED"), at=2500.0)
        self.assertEqual(stub.watch_wake(TASK), "message")  # its end is still told

    def test_the_same_read_handed_over_again_takes_the_place_of_a_lost_watch_not_yet_told(self) -> None:
        old = self.timed_out()
        new = self.record()  # the agent looked itself and hands the job over again, before anything told it of the timeout
        ids = [item["id"] for item in watches.read(self.root, TASK)]
        self.assertEqual(ids, [new["id"]])
        self.assertIsNone(handler.watch_stop(types.SimpleNamespace(root=self.root), dict(self.NEWS)))
        told = self.timed_out(probe=READ.replace("--name j", "--name k"))
        self.assertEqual(self.board().watch_wake(TASK), "message")
        self.record(probe=READ.replace("--name j", "--name k"))
        self.assertIn(told["id"], [item["id"] for item in watches.read(self.root, TASK)])  # one the agent was told of stays in the record
        self.assertNotEqual(old["id"], new["id"])

    def test_the_boards_wake_names_the_command(self) -> None:
        """F3 of the 2026-12-02 lab: the board's message went out with `{command}` in it."""
        record = self.record()
        self.look(record, (0, "SUCCEEDED"))
        stub = self.board()
        stub.watch_wake(TASK)
        self.assertNotIn("{command}", stub.sends[0])
        self.assertIn("`%s task run record --run-by agent`" % cli_command(), stub.sends[0])

    # -- the defects of the 2026-12-02 lab that were left (F4, F5, F6, F9, F10) --------------------------------------

    def test_a_first_look_that_fails_is_not_watched_and_shows_the_line(self) -> None:
        """F4: the answer said "can run the read (1 error(s))" and told the agent to wait."""
        found = self.watch([(1, "Sqlcmd: Error: x\nLogin failed for user 'y'.\n")])
        self.assertEqual((found["state"], found["exit_code"]), ("stopped", 1))
        self.assertIn("Login failed for user 'y'.", found["next"])
        self.assertNotIn("job wait", found["next"])
        self.assertEqual(watches.due(self.root, now=10**12), [])
        self.assertEqual(watches.untold(self.root, TASK), [], "the agent has it in the answer: nothing wakes it later")

    def test_the_answer_shows_what_the_first_look_printed(self) -> None:
        """sqlcmd without -b ends with 0 after a SQL error: the board cannot tell it from a running job, the agent can."""
        found = self.watch([(0, "Msg 208, Level 16, State 1\nInvalid object name 'dbo.no_such_table'.\n")])
        self.assertIn("Invalid object name 'dbo.no_such_table'.", found["next"])

    def test_a_first_look_the_harness_could_not_make_is_tried_again(self) -> None:
        record = watches.register(self.root, TASK, "L", READ, "OK", "", 600, limits=self.limits)
        self.assertEqual(watches.look_failed(self.root, TASK, record["id"])["state"], "watching")

    def test_a_read_that_prints_nothing_again_and_again_is_not_a_running_job(self) -> None:
        """F10: a wrong start time found no row; the board waited to the give-up time."""
        record = self.record()
        self.assertEqual(self.look(record, (0, " \n"), at=1010.0)["state"], "watching")
        self.assertEqual(self.look(record, (0, ""), at=1030.0)["state"], "watching", "a job just started may write its row a moment later")
        found = self.look(record, (0, ""), at=1095.0)
        self.assertEqual((found["state"], found["why"]), ("blind", "job.empty"))
        stub = self.board()
        stub.watch_wake(TASK)
        self.assertIn(self.say("job.lost.empty", count=3), stub.sends[0])

    def test_a_row_between_two_empty_reads_counts_from_none(self) -> None:
        record = self.record()
        for at, text in ((1100.0, ""), (1200.0, "RUNNING"), (1300.0, "")):
            self.assertEqual(self.look(record, (0, text), at=at)["state"], "watching")

    def test_a_short_job_is_looked_at_often_and_a_long_one_is_not(self) -> None:
        """F5: a 30-second job was seen after two minutes."""
        self.assertEqual([watches.every_default(seconds, self.limits) for seconds in (30, 300, 900, 1200, 3600, 10**5)], [20, 20, 60, 120, 240, 900])

    def test_the_message_says_when_the_end_was_seen_not_how_long_the_job_ran(self) -> None:
        record = self.record()
        self.look(record, (0, "RUNNING"), at=1040.0)
        self.look(record, (0, "SUCCEEDED"), at=1100.0)
        item = watches.find(self.root, TASK, record["id"])
        self.assertEqual(item["unseen"], 60)
        self.assertIn(self.say("job.wake.item", label="L", state=self.say("job.state.done"), ran="1m", unseen="1m", out="RUNS/ENV/job-%s.txt" % record["id"], tail="SUCCEEDED", then="-"),
                      watches.wake_text(self.root, TASK, [item], self.say))

    def test_a_probe_no_approval_would_help_is_refused_by_the_hook(self) -> None:
        """F6: a write as --probe went to the person for approval; approved, the command refused it all the same."""
        def answer(command: str) -> Dict[str, Any]:
            data = pre_tool("w", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
            data["cwd"] = str(self.root)
            return self.hook(data)

        write = "cloudctl --sub dev start --name j"
        for spelling in ('--probe "%s"', '--probe="%s"'):
            found = answer(("harness job watch --label x " + spelling + " --done OK --expect 20m") % write)
            self.assertEqual(found["permissionDecision"], "deny")
            self.assertIn(self.say("job.not_read", system="cloud"), found["permissionDecisionReason"])
        self.assertNotEqual(answer('harness job watch --label x --probe "%s" --done OK --expect 20m' % READ).get("permissionDecision"), "deny")

    def test_a_wait_for_a_job_with_long_to_go_ends_at_once(self) -> None:
        """F9: `job watch` said do not wait, `job wait` waited 15 minutes."""
        record = watches.register(self.root, TASK, "L", READ, "OK", "", 7200, limits=self.limits)
        clock = Clock()
        found = jobwatch.wait(self.root, record["id"], board=True, clock=clock, sleep=clock.sleep)
        self.assertEqual((clock.now, found["next"]), (0.0, self.say("job.next.leave", id=record["id"], minutes=15)))
        watches.update(self.root, TASK, lambda items: [item.update(created=time.time() - 7000) for item in items])  # nearly over: a warm wait is worth it
        self.assertTrue(jobwatch.wait(self.root, record["id"], board=True, clock=clock, sleep=clock.sleep).get("again"))

    # -- told, not searched -------------------------------------------------------------------------------------------

    def test_with_nothing_watched_a_round_looks_at_no_task_folder(self) -> None:
        stub = self.board()
        boardserve.Board.watch_once(stub)  # the first round lists them all
        with mock.patch.object(watches, "all_tasks", side_effect=AssertionError("listed")), mock.patch.object(watches, "read", side_effect=AssertionError("read")):
            self.assertEqual(boardserve.Board.watch_once(stub), 60.0)

    def test_a_job_named_by_a_notice_is_looked_at_and_let_go_when_it_is_told(self) -> None:
        stub = self.board()
        stub.watch_nudge = types.SimpleNamespace(set=lambda: None)
        self.assertEqual(stub.watch_names(), [])
        record = self.record()
        self.assertEqual(stub.watch_names(), [], "not told yet")
        stub.watch_heard(TASK, "watch")
        self.assertEqual(stub.watch_names(), [TASK])
        self.look(record, (0, "SUCCEEDED"))
        self.assertEqual(stub.watch_names(), [TASK], "its end is not told yet")
        stub.watch_wake(TASK)
        self.assertEqual((len(stub.sends), stub.watch_names()), (1, []))

    def test_a_notice_that_never_came_is_made_good_by_the_listing(self) -> None:
        stub = self.board()
        self.assertEqual(stub.watch_names(), [])
        self.record()
        stub.watch_known = (stub.watch_known[0] - stub.WATCH_ALL_S, stub.watch_known[1])
        self.assertEqual(stub.watch_names(), [TASK])

    def test_the_command_tells_the_board_again_until_it_looked(self) -> None:
        clock = Clock()
        with mock.patch.object(jobwatch.notify, "changed") as told:
            jobwatch.watch(self.root, "L", READ, "SUCCEEDED", "FAILED", "10m", task=TASK, runner=Runner([]), board=True, clock=clock, sleep=clock.sleep)
        self.assertGreater(sum(1 for call in told.call_args_list if call.args[2] == "watch"), 5)


class JobWatchCommandTests(HarnessTestCase):
    """The command line, end to end: a real subprocess for the read (a made-up `cloudctl` on the PATH), argparse, the out file, no board."""

    def setUp(self) -> None:
        super().setUp()
        if os.name == "nt":
            self.skipTest("the made-up program is a shell script")
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": SYSTEMS}), encoding="utf-8")
        gate = self.root / ".harness" / "policies" / "gate.json"
        policy = json.loads(gate.read_text(encoding="utf-8"))
        policy["watch"] = {"warm_minutes": 15, "every_min_seconds": 10}
        gate.write_text(json.dumps(policy), encoding="utf-8")
        data = pre_tool("w", "run_in_terminal", {"command": "ls", "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        self.hook(data)
        self.assertEqual(self.cli("task", "new", TASK, "--kind", "rca", "--session-id", "w").returncode, 0)
        bin_dir = self.root / "fakebin"
        bin_dir.mkdir()
        self.state = self.root / "job-state.txt"
        self.state.write_text("RUNNING", encoding="utf-8")
        program = bin_dir / "cloudctl"
        program.write_text("#!/bin/sh\ncat '%s'\necho ' token=abcdef0123456789abcdef0123456789'\n" % self.state, encoding="utf-8")
        program.chmod(0o755)
        self.env["PATH"] = str(bin_dir) + os.pathsep + self.env.get("PATH", "")

    def test_watch_then_wait_until_it_ends(self) -> None:
        found = self.cli_json("job", "watch", "--label", "DEV load", "--probe", READ, "--done", "SUCCEEDED", "--fail", "FAILED", "--expect", "5m", "--every", "10s", "--task", TASK, "--json")
        self.assertEqual((found["state"], found["looked_by"]), ("watching", "here"))
        kept = (watches.folder_of(self.root, TASK) / found["out"]).read_text(encoding="utf-8")
        self.assertIn("RUNNING", kept)
        self.assertIn("abcdef0123456789abcdef0123456789", kept)
        self.state.write_text("SUCCEEDED", encoding="utf-8")
        ended = self.cli_json("job", "wait", found["id"], "--json")
        self.assertEqual(ended["state"], "done")
        self.assertIn("SUCCEEDED", ended["next"])
        self.assertEqual(watches.find(self.root, TASK, found["id"])["told"], "wait")
        self.assertTrue((watches.folder_of(self.root, TASK) / ".task" / "watches" / ("%s.jsonl" % found["id"])).is_file())

    def test_a_probe_that_writes_is_refused_by_the_command_too(self) -> None:
        done = self.cli("job", "watch", "--label", "x", "--probe", "cloudctl --sub dev start --name j", "--done", "OK", "--expect", "5m", "--task", TASK)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(watches.read(self.root, TASK), [])


class JobWatchBoardTests(ServeCase):
    """End to end with a real board (serve in a thread, no VS Code): the command hands the job over, the board looks first, looks again, sees it end,
    cannot wake a chat (no VS Code: it tries again next round), and the Stop hook then tells the agent once."""

    def setUp(self) -> None:
        if os.name == "nt":
            self.skipTest("the made-up program is a shell script")
        fake = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(fake, ignore_errors=True))
        self.state = fake / "job-state.txt"
        self.state.write_text("RUNNING", encoding="utf-8")
        program = fake / "cloudctl"
        program.write_text("#!/bin/sh\ncat '%s'\n" % self.state, encoding="utf-8")
        program.chmod(0o755)
        path = str(fake) + os.pathsep + os.environ.get("PATH", "")
        patch = mock.patch.dict(os.environ, {"PATH": path})  # the board's look runs in this process
        patch.start()
        self.addCleanup(patch.stop)
        super().setUp()
        self.env["PATH"] = path
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": SYSTEMS}), encoding="utf-8")
        gate = self.root / ".harness" / "policies" / "gate.json"
        policy = json.loads(gate.read_text(encoding="utf-8"))
        policy["watch"] = {"warm_minutes": 15, "every_min_seconds": 10}
        gate.write_text(json.dumps(policy), encoding="utf-8")

    def until(self, test: Any, seconds: float = 40.0) -> Any:
        end = time.time() + seconds
        while time.time() < end:
            found = test()
            if found:
                return found
            time.sleep(0.5)
        self.fail("not within %s s" % seconds)

    def test_the_board_watches_the_job_to_its_end(self) -> None:
        name = BOARD_TASK.rsplit("/", 1)[-1]
        found = self.cli_json("job", "watch", "--label", "DEV load", "--probe", READ, "--done", "SUCCEEDED", "--fail", "FAILED", "--expect", "5m", "--every", "10s", "--task", name, "--json")
        self.assertEqual((found["state"], found["looked_by"]), ("watching", "board"))
        self.assertIn("job wait", found["next"])
        self.state.write_text("SUCCEEDED", encoding="utf-8")
        ended = self.until(lambda: (watches.find(self.root, name, found["id"]) or {}).get("state") == "done" and watches.find(self.root, name, found["id"]).get("told") != "calling" and watches.find(self.root, name, found["id"]))  # the board may be in the middle of its (refused) wake
        self.assertGreaterEqual(ended["looks"], 2)
        self.assertEqual(ended["told"], "")  # no VS Code: the board could not wake a chat, and keeps it for the next round
        ctx = types.SimpleNamespace(root=self.root)
        text = handler.watched_news(ctx, {"task": BOARD_TASK}, "stop")
        self.assertIn("DEV load", text)
        self.assertEqual(handler.watched_news(ctx, {"task": BOARD_TASK}, "prompt"), "")
        self.assertEqual(watches.find(self.root, name, found["id"])["told"], "stop")


if __name__ == "__main__":
    import unittest

    unittest.main()


from test_connections import ConnectionsCase  # noqa: E402 - the made-up `fakedb` kind: it signs in only with FAKEDB_PASS=right in its environment


class JobWatchIdentityTests(ConnectionsCase):
    """The board's look runs with the saved identity of the connection the read names (sqllab 2026-12-02, F1): the board's own environment holds none, the agent host's does."""

    PROBE = "fakedb --host db1:5000 --who"

    def setUp(self) -> None:
        super().setUp()
        if os.name == "nt":
            self.skipTest("the made-up program is a script with a shebang line")
        data = pre_tool("w", "run_in_terminal", {"command": "ls", "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        self.hook(data)
        self.assertEqual(self.cli("task", "new", TASK, "--kind", "rca", "--session-id", "w").returncode, 0)
        for name in ("FAKEDB_USER", "FAKEDB_PASS"):
            self.assertNotIn(name, os.environ)  # the board's environment, as on a real board

    def watched(self) -> Dict[str, Any]:
        record = watches.register(self.root, TASK, "DEV db", self.PROBE, "^me$", "Login failed", 600, system="db-dev", env="dev")

        def seen_once(items: List[Dict[str, Any]]) -> None:  # past the first look (which takes an end as the last run's: LJ-24)
            for item in items:
                item["first"] = False

        watches.update(self.root, TASK, seen_once)
        return record

    def test_the_look_signs_in_with_the_saved_identity(self) -> None:
        connections.save(self.root, "db-dev", {"account": "me", "password": "right"})
        record = self.watched()
        after = watches.look(self.root, TASK, record["id"])
        self.assertEqual((after["state"], after["errors"]), (watches.DONE, 0), after.get("last_tail"))
        self.assertIn("me", after["last_tail"])
        self.assertNotIn("right", (watches.folder_of(self.root, TASK) / watches.out_relative(self.root, TASK, after)).read_text(encoding="utf-8"))

    def test_with_nothing_saved_the_look_runs_as_before(self) -> None:
        self.assertIsNone(watches.identity_runner(self.root, self.root, "db-dev"))
        self.assertIsNone(watches.identity_runner(self.root, self.root, "no-such-connection"))
        after = watches.look(self.root, TASK, self.watched()["id"])
        self.assertEqual(after["state"], watches.FAILED)  # the read's own "Login failed" is what the agent asked to be told as a failure
        self.assertIn("Login failed", after["last_tail"])

    def test_a_windows_account_goes_by_network_credentials(self) -> None:
        self.company({"db-dev": {"type": "fakedb", "env": "dev", "auth": "win", "host": "db1", "port": "5000"}})
        connections.save(self.root, "db-dev", {"account": "CORP\\me", "password": "right"})
        with mock.patch("core.netonly.available", return_value=False):
            self.assertIsNone(watches.identity_runner(self.root, self.root, "db-dev"))  # not on Windows: the look runs as before
        seen: Dict[str, Any] = {}

        def run(account: str, password: str, command: str, cwd: Path, extra: Dict[str, str], timeout: float) -> Tuple[int, str]:
            seen.update(account=account, password=password, command=command, timeout=timeout)
            return 0, "me"

        with mock.patch("core.netonly.available", return_value=True), mock.patch("core.netonly.run", side_effect=run):
            runner = watches.identity_runner(self.root, self.root, "db-dev")
            self.assertIsNotNone(runner)
            self.assertEqual(runner(self.PROBE), (0, "me"))
        self.assertEqual((seen["account"], seen["password"], seen["command"], seen["timeout"]), ("CORP\\me", "right", self.PROBE, watches.ROUND_SECONDS))
