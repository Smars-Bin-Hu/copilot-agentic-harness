"""autorun 1.8, steps 7 and 8: the board's relay (it wakes the agent) and the pit stop (it ends a turn to compact the chat).

`autorun_relay.step` is tested with a made chat state, a fake send and a made clock. The last class runs the link thread against a fake host.
"""

from __future__ import annotations

import copy
import json
import unittest
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from unittest import mock

import support  # noqa: F401  (puts the engine on sys.path)
from taskcase import SESSION, TASK
from test_ahp import FakeHost, TOKEN
from test_autorun import AutorunCase
from test_vslink import summary, until

from core import ahp
from modules.task import autorun, autorun_relay, vslink

MODEL = {"id": "gpt-6-luna", "config": {"thinkingLevel": "low"}}
WINDOWS: Dict[str, Dict[str, int]] = {}


def chat(result: str = "complete", turn: str = "t1", percent: Optional[float] = 10, model: Optional[Dict[str, Any]] = MODEL, error: str = "", started: Optional[str] = None, running: bool = False) -> Dict[str, Any]:
    """A trimmed chat whose last turn ended as `result`; `percent` of a window of 100 is used."""
    done = {"id": turn, "state": result, "message": {"text": "go", "model": model} if model else {"text": "go"}, "responseParts": [{"kind": "error", "message": error}] if error else [],
            "usage": {"model": "gpt-6-luna", "inputTokens": percent, "outputTokens": 0, "contextUsage": {"tokenLimit": 100}} if percent is not None else None}
    if started:
        done["startedAt"] = started
    state: Dict[str, Any] = {"turns": [done], "activeTurn": None}
    if running:
        state["turns"], state["activeTurn"] = [], {key: value for key, value in done.items() if key != "state"}
    return state


def squeezed(before: float = 75, after: float = 20, result: str = "complete", turn: str = "c1", prior: str = "t1", running: bool = False, out: int = 0, usage: bool = True) -> Dict[str, Any]:
    """1.9.6: a chat whose last turn is a `/compact` (message `/compact`; the host's usage of that turn is the size AFTER it, with no output), after a turn of `prior` that left `before` percent in use."""
    state = chat(percent=before, turn=prior)
    done = {"id": turn, "state": result, "message": {"text": "/compact"}, "responseParts": [],
            "usage": {"model": "gpt-6-luna", "inputTokens": after, "outputTokens": out, "contextUsage": {"tokenLimit": 100}} if usage else None}
    if running:
        state["activeTurn"] = {key: value for key, value in done.items() if key not in ("state", "usage")}
    else:
        state["turns"].append(done)
    return state


class RelayCase(AutorunCase):
    def setUp(self) -> None:
        super().setUp()
        self.prepare()
        self.on(options={"compact_percent": 70})  # a pick of the person (a pick left out is `auto`: the board does not compact on a percent of its own then)
        self.t0 = datetime.now(timezone.utc)
        self.sent: List[Any] = []
        self.answer: Optional[BaseException] = None

    def send(self, text: str, model: Optional[Dict[str, Any]]) -> Optional[BaseException]:
        self.sent.append((text, model))
        return self.answer

    def look(self, state: Dict[str, Any], status: str = "idle", after: float = 0, windows: Optional[Dict[str, Any]] = None) -> str:
        return autorun_relay.step(self.root, TASK, state, status, windows or WINDOWS, self.send, self.t0 + timedelta(seconds=after))

    def run_state(self) -> Dict[str, Any]:
        return self.data()["autorun"]

    def set_run(self, **fields: Any) -> None:
        path = self.task / ".task" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["autorun"].update(fields)
        path.write_text(json.dumps(data), encoding="utf-8")

    def set_config(self, **fields: Any) -> None:
        path = self.task / ".task" / autorun.CONFIG_FILE
        found = json.loads(path.read_text(encoding="utf-8"))
        found.update(fields)
        path.write_text(json.dumps(found), encoding="utf-8")


class RelayTests(RelayCase):
    def test_a_completed_turn_is_relayed_after_the_grace_with_the_model_of_the_chat_and_counted(self) -> None:
        grace = autorun.settings(self.root)["relay"]["grace_seconds"]
        self.assertEqual(self.look(chat()), "wait")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.look(chat(), after=grace - 1), "wait")
        self.assertEqual(self.sent, [])
        self.set_run(relay_wanted="2026-11-16T00:00:00+00:00", in_row=5)
        self.assertEqual(self.look(chat(), after=grace + 1), "relayed")
        self.assertEqual(self.sent, [(autorun.relay_text(self.root, TASK), MODEL)])  # fixed words; the model object of the chat's message, never another
        run = self.run_state()
        self.assertEqual((run["steps"], run["relay"]["count"], run["relay_wanted"], run["in_row"], run["relay"]["next_at"]), (1, 1, "", 0, ""))
        self.assertEqual(run["state"], "on")

    def test_the_model_falls_back_on_the_model_the_last_turn_ran_with_and_a_message_with_none_adds_nothing(self) -> None:
        self.look(chat(model=None))
        self.look(chat(model=None), after=60)
        self.assertEqual(self.sent[0][1], {"id": "gpt-6-luna"})
        self.assertIsNone(autorun_relay.model_of({"turns": [], "activeTurn": None}))

    def test_a_cancelled_turn_means_a_person_pressed_stop_and_nothing_is_sent(self) -> None:
        self.assertEqual(self.look(chat("cancelled")), "person")
        self.assertEqual(self.look(chat("cancelled"), after=600), "off")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.run_state()["stopped"]["why"], "person")
        self.assertEqual(self.run_state()["state"], "off")

    def test_a_turn_that_ended_before_the_run_began_is_not_the_runs_to_judge(self) -> None:
        old = (self.t0 - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.assertEqual(self.look(chat("cancelled", started=old)), "wait")
        self.assertEqual(self.run_state()["state"], "on")

    def test_a_chat_that_waits_for_the_person_or_works_is_left_alone(self) -> None:
        before = (self.task / ".task" / "task.json").read_bytes()
        self.assertEqual(self.look(chat(), "input", after=600), "input")
        self.assertEqual(self.look(chat(running=True), "busy", after=600), "busy")
        self.assertEqual(self.look(chat(), "unknown", after=600), "unsure")
        self.assertEqual(self.sent, [])
        self.assertEqual((self.task / ".task" / "task.json").read_bytes(), before)  # no write for nothing

    def test_a_run_that_is_off_is_never_relayed(self) -> None:
        autorun.turn_off(self.root, TASK, interactive=True)
        self.assertEqual(self.look(chat(), after=600), "off")
        self.assertEqual(self.sent, [])

    def test_a_wait_is_void_when_the_chat_gets_busy_and_the_grace_starts_again(self) -> None:
        self.look(chat())
        self.assertTrue(self.run_state()["relay"]["next_at"])
        self.look(chat(running=True), "busy", after=5)
        self.assertEqual(self.run_state()["relay"]["next_at"], "")
        self.assertEqual(self.look(chat(), after=600), "wait")  # a new wait, not an old one that has run out
        self.assertEqual(self.sent, [])

    def test_a_run_has_no_step_limit_and_no_time_limit_the_relay_goes_on(self) -> None:
        self.set_run(steps=10 ** 6, until=(self.t0 - timedelta(days=2)).isoformat(), max_steps=1)  # an old record with both caps
        self.look(chat())
        self.assertEqual(self.look(chat(), after=60), "relayed")
        self.assertEqual(self.run_state()["state"], "on")
        self.assertEqual(self.run_state()["steps"], 10 ** 6 + 1)

    def test_the_stop_facts_are_checked_before_a_relay_and_a_run_that_should_end_is_ended(self) -> None:
        self.write_plan("# another plan\n")  # not the approved one any more
        self.look(chat())
        self.assertEqual(self.look(chat(), after=60), "integrity")
        self.assertEqual((self.sent, self.run_state()["stopped"]["why"]), ([], "integrity"))

    def test_a_refused_send_counts_nothing_and_the_host_saying_no_counts_as_an_error(self) -> None:
        self.look(chat())
        self.answer = vslink.Refused("not-idle")
        self.assertEqual(self.look(chat(), after=60), "refused")
        self.assertEqual((self.run_state()["steps"], self.run_state().get("errors")), (0, 0))
        self.answer = ahp.AhpError("host said no")
        self.assertEqual(self.look(chat(), after=61), "backoff")
        self.assertEqual((self.run_state()["steps"], self.run_state()["errors"]), (0, 1))


class ErrorTests(RelayCase):
    def test_an_error_backs_off_60_300_900_and_the_third_in_a_row_ends_the_run_with_the_hosts_words(self) -> None:
        self.assertEqual(self.look(chat("error", "t1", error="rate limited\nsoon"), "error"), "backoff")
        self.assertEqual((self.run_state()["errors"], self.sent), (1, []))
        self.assertEqual(self.look(chat("error", "t1", error="x"), "error", after=59), "wait")
        self.assertEqual(self.look(chat("error", "t1", error="x"), "error", after=61), "relayed")  # the chat takes the next message after an error
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.look(chat("error", "t2", error="rate limited"), "error", after=70), "backoff")
        self.assertEqual(self.run_state()["errors"], 2)
        self.assertEqual(self.look(chat("error", "t2"), "error", after=70 + 299), "wait")
        self.assertEqual(self.look(chat("error", "t2"), "error", after=70 + 301), "relayed")
        self.assertEqual(self.look(chat("error", "t3", error="rate limited\nsoon"), "error", after=400), "error")
        self.assertEqual(len(self.sent), 2)
        run = self.run_state()
        self.assertEqual((run["state"], run["stopped"]["why"], run["stopped"]["detail"]), ("off", "error", "rate limited soon"))

    def test_the_wait_after_the_second_error_is_300_and_after_the_third_try_900(self) -> None:
        with mock.patch.object(autorun, "settings", return_value=dict(autorun.settings(self.root), relay={"grace_seconds": 0, "backoff": [60, 300, 900], "max_errors": 5})):
            for number, wait in enumerate((60, 300, 900, 900), 1):
                at = number * 5000
                self.look(chat("error", f"t{number}", error="x"), "error", after=at)
                found = datetime.fromisoformat(self.run_state()["relay"]["next_at"])
                self.assertEqual((found - (self.t0 + timedelta(seconds=at))).total_seconds(), wait)
                self.look(chat("error", f"t{number}"), "error", after=at + wait + 1)

    def test_progress_starts_the_count_again_and_so_does_a_completed_turn(self) -> None:
        self.look(chat("error", "t1", error="x"), "error")
        self.look(chat("error", "t2", error="x"), "error", after=5)
        self.assertEqual(self.run_state()["errors"], 2)
        self.tick(1)  # a step ticked: progress
        self.look(chat("error", "t3", error="x"), "error", after=10)
        self.assertEqual((self.run_state()["errors"], self.run_state()["state"]), (1, "on"))
        self.look(chat("complete", "t4"), after=20)
        self.assertEqual(self.run_state()["errors"], 0)

    def test_the_same_error_turn_is_counted_once_however_often_it_is_looked_at(self) -> None:
        for second in range(5):
            self.look(chat("error", "t1", error="x"), "error", after=second)
        self.assertEqual(self.run_state()["errors"], 1)


class PitTests(RelayCase):
    def test_a_busy_chat_over_the_percent_sets_the_pit_once(self) -> None:
        self.assertEqual(self.look(chat(percent=50, running=True), "busy"), "busy")
        self.assertIsNone(self.run_state()["pit"])
        self.assertEqual(self.look(chat(percent=71, running=True), "busy", after=3), "pit")
        pit = self.run_state()["pit"]
        self.assertEqual(pit["why"], "compact")
        self.assertEqual(self.look(chat(percent=80, running=True), "busy", after=6), "busy")
        self.assertEqual(self.run_state()["pit"], pit)  # not set again
        self.assertEqual(self.sent, [])

    def test_compact_percent_0_means_no_pit_stop(self) -> None:
        self.set_config(compact_percent=0)
        self.assertEqual(self.look(chat(percent=99, running=True), "busy"), "busy")
        self.assertIsNone(self.run_state()["pit"])
        self.look(chat(percent=99))
        self.assertEqual(self.look(chat(percent=99), after=60), "relayed")  # no compaction first
        self.assertEqual([text for text, _ in self.sent], [autorun.relay_text(self.root, TASK)])

    def test_an_idle_chat_with_a_pit_gets_compact_at_once_then_the_relay_and_the_pit_is_counted(self) -> None:
        self.look(chat(percent=75, running=True), "busy")
        self.assertEqual(self.run_state()["pit"]["why"], "compact")
        self.assertEqual(self.look(chat(percent=75), "idle", after=5), "compacting")  # no grace for a compaction
        self.assertEqual(self.sent, [("/compact", None)])
        pit = self.run_state()["pit"]
        self.assertTrue(pit["sent"])
        self.assertEqual((pit["before"], pit["size"]), (["t1"], 75))  # the turns the chat had and its size: the compaction is told apart by its own turn
        self.assertEqual(self.look(chat(percent=75), "idle", after=6), "compacting")  # not seen working yet, not 10 seconds yet
        self.assertEqual(self.look(squeezed(running=True), "busy", after=8), "compacting")  # it works: no second pit, the turn is not touched
        self.assertEqual(self.look(squeezed(), "idle", after=20), "wait")  # compacted: the pit is counted and cleared, the relay waits its grace
        run = self.run_state()
        self.assertEqual((run["pit"], run["pits"], run["steps"]), (None, 1, 0))
        self.assertEqual(self.look(squeezed(), "idle", after=60), "relayed")
        self.assertEqual([text for text, _ in self.sent], ["/compact", autorun.relay_text(self.root, TASK)])
        self.assertEqual((self.run_state()["steps"], self.run_state()["relay"]["count"], self.sent[1][1]), (1, 1, MODEL))

    def test_the_usage_from_before_the_compaction_does_not_start_a_new_pit(self) -> None:
        self.look(chat(percent=75, running=True), "busy")
        self.look(chat(percent=75), "idle", after=5)
        self.look(squeezed(after=74), "idle", after=20)  # compacted (a little); the chat's size is not read from a turn up to the compaction
        self.assertEqual(self.run_state()["pits"], 1)
        self.assertEqual(self.look(squeezed(after=74), "idle", after=60), "relayed")
        working = squeezed(after=74)  # the relay turn runs; it has no usage of its own yet, and the old turns are still in the chat
        working["activeTurn"] = {"id": "t2", "responseParts": []}
        self.assertEqual(self.look(working, "busy", after=70), "busy")
        self.assertIsNone(self.run_state()["pit"])

    def test_a_message_queued_behind_the_compaction_does_not_hide_its_end(self) -> None:
        """D2 (1.9.6): the host runs the queued message the moment `/compact` ends, so the chat is never seen idle in between: the pit follows the turn, not the status."""
        self.look(chat(percent=75, running=True), "busy")
        self.look(chat(percent=75), "idle", after=5)
        queued = squeezed()
        queued["activeTurn"] = {"id": "q1", "message": {"text": "do it"}, "responseParts": [], "usage": None}
        self.assertEqual(self.look(queued, "busy", after=400), "busy")  # the compaction is over (a turn after it runs): counted, and the run is not touched whatever the clock says
        run = self.run_state()
        self.assertEqual((run["pit"], run["pits"], run["state"]), (None, 1, "on"))

    def test_the_relay_finds_the_percent_over_the_limit_and_compacts_first(self) -> None:
        self.look(chat(percent=72))
        self.assertEqual(self.look(chat(percent=72), after=60), "compacting")
        self.assertEqual(self.sent, [("/compact", None)])
        self.assertEqual(self.run_state()["pit"]["why"], "compact")

    def test_a_pit_not_sent_for_10_minutes_is_cleared_and_a_compaction_that_runs_long_is_never_given_back(self) -> None:
        self.set_run(pit={"why": "compact", "at": (self.t0 - timedelta(minutes=11)).isoformat()})
        self.assertEqual(self.look(chat(percent=10, running=True), "busy"), "busy")
        self.assertIsNone(self.run_state()["pit"])
        self.look(chat(percent=75, running=True), "busy", after=1)
        self.look(chat(percent=75), "idle", after=2)
        self.assertTrue(self.run_state()["pit"]["sent"])
        for later in (2 + 301, 2 + 3600, 2 + 86400):  # no clock ends a compaction (1.9.6)
            self.assertEqual(self.look(squeezed(running=True), "busy", after=later), "compacting")
            self.assertTrue(self.run_state()["pit"]["sent"])

    def test_a_compaction_that_did_not_work_is_asked_again_at_the_next_idle_moment_twice_in_all_then_one_line_and_the_run_goes_on(self) -> None:
        self.look(chat(percent=75, running=True), "busy")
        self.look(chat(percent=75), "idle", after=5)
        for failed in (squeezed(after=75), squeezed(after=70, out=40), squeezed(result="error", after=20)):  # no drop; it wrote; not complete
            self.assertFalse(autorun_relay.chatctx.compaction_ok(failed["turns"][-1], 75), failed["turns"][-1])
        grace = autorun.settings(self.root)["relay"]["grace_seconds"]
        self.assertEqual(self.look(squeezed(after=75), "idle", after=20), "wait")  # failed: not counted as a pit; the next idle moment (after the grace) asks again
        run = self.run_state()
        self.assertEqual((run["pits"], run["compact_try"], run["warnings"], run["pit"]), (0, {"failed": 1}, [], None))
        self.assertEqual(self.look(squeezed(after=75), "idle", after=20 + grace + 1), "compacting")
        self.assertEqual([text for text, _ in self.sent], ["/compact", "/compact"])
        second = squeezed(after=75, turn="c2", prior="c1")
        second["turns"] = second["turns"][-2:]
        self.assertEqual(self.look(second, "idle", after=60 + grace), "relayed")  # the second did not work either: no third; the run card has its line, the run is on and goes on in the chat as it is, over the line
        run = self.run_state()
        self.assertEqual((run["state"], run["compact_try"], "compact-failed" in run["warnings"], run["pit"]), ("on", {"failed": 2}, True, None))
        self.assertEqual([text for text, _ in self.sent].count("/compact"), 2)

    def test_a_compaction_that_was_cancelled_or_ended_in_an_error_does_not_end_the_run(self) -> None:
        """Review round 1 (1.9.6): the last turn is the `/compact` itself; its `cancelled` or `error` is not the person's Stop and not an error of the run."""
        for number, result in enumerate(("cancelled", "error")):
            self.set_run(state="on", pit=None, compact_try={})
            at = number * 1000
            self.look(chat(percent=75, running=True), "busy", after=at)
            self.look(chat(percent=75), "idle", after=at + 5)
            self.assertNotEqual(self.look(squeezed(result=result, after=75), "idle", after=at + 20), "person")
            run = self.run_state()
            self.assertEqual((run["state"], run["compact_try"], run["pit"]), ("on", {"failed": 1}, None), result)
            self.assertEqual(int(run["relay"].get("errors", 0) or 0), 0, result)

    def test_what_was_queued_goes_before_the_second_try(self) -> None:
        self.look(chat(percent=75, running=True), "busy")
        self.look(chat(percent=75), "idle", after=5)
        failed = squeezed(after=75)
        failed["queuedMessages"] = [{"id": "m1", "kind": "queued", "text": "my words"}]
        grace = autorun.settings(self.root)["relay"]["grace_seconds"]
        self.look(failed, "idle", after=20)
        self.assertEqual(self.look(failed, "idle", after=20 + grace + 1), "queued")
        self.assertEqual([text for text, _ in self.sent], ["/compact"])
        failed["queuedMessages"] = []
        self.assertEqual(self.look(failed, "idle", after=30 + grace), "compacting")
        self.assertEqual([text for text, _ in self.sent], ["/compact", "/compact"])

    def test_a_compaction_that_worked_starts_the_count_of_failures_again(self) -> None:
        self.set_run(compact_try={"failed": 1})
        self.look(chat(percent=75, running=True), "busy")
        self.look(chat(percent=75), "idle", after=5)
        self.look(squeezed(), "idle", after=20)
        self.assertEqual(self.run_state()["compact_try"], {"failed": 0})

    def test_a_cancelled_turn_with_a_pit_is_still_the_persons_stop(self) -> None:
        self.look(chat(percent=75, running=True), "busy")
        self.assertEqual(self.look(chat("cancelled", percent=75), "idle", after=5), "person")
        self.assertEqual((self.sent, self.run_state()["pit"]), ([], None))


class StallTests(RelayCase):
    """Review A row 3: the relay counts rounds with nothing moved too (the facts of `autorun.progress`, as the Stop hook does), so a run whose hook does not run (Credits at 0, a hook that fails) still ends in the
    questions. At `max_stalls` it does what the hook does: it parks the step, or goes to the questions when nothing can move."""

    def round(self, number: int, **given: Any) -> str:
        at = number * 100
        self.look(chat(turn=f"t{number}", **given), after=at)
        return self.look(chat(turn=f"t{number}", **given), after=at + 20)

    def todo_text(self) -> str:
        return (self.task / "TODO.md").read_text(encoding="utf-8")

    def questions(self) -> List[Dict[str, Any]]:
        from core.autorunfiles import questions_of

        return questions_of(self.root, TASK)

    def test_rounds_with_nothing_moved_park_the_step_and_ask_once_and_the_relay_goes_on(self) -> None:
        for number in (1, 2, 3):
            self.assertEqual(self.round(number), "relayed")
        self.assertEqual(self.run_state()["stalls"], 2, "the first round sets the mark, the next two move nothing")
        self.assertIn("- [ ] 改 a.sql", self.todo_text())
        self.assertEqual(self.round(4), "relayed", "the third round with nothing moved parks step 1; step 2 can still move")
        self.assertIn("- [?] 改 a.sql", self.todo_text())
        self.assertIn("- [ ] 写测试说明", self.todo_text())
        found = self.questions()
        self.assertEqual([(item["step"], item["open"], item["took"]) for item in found], [(1, True, "none")], "one line: the first look at a copy wrote nothing")
        self.assertEqual(found[0]["text"], autorun.say("autorun.question.stalled", rounds=3, what="改 a.sql"))
        run = self.run_state()
        self.assertEqual((run["state"], run["stalls"], len(self.sent)), ("on", 0, 4))

    def test_when_nothing_can_move_after_the_park_the_run_waits_in_the_questions_state_and_nothing_is_sent(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] only step\n")
        autorun.turn_off(self.root, TASK, interactive=True)
        self.on(options={"compact_percent": 70})
        for number in (1, 2, 3):
            self.assertEqual(self.round(number), "relayed")
        self.assertEqual(self.round(4), "questions")
        self.assertEqual(self.run_state()["state"], "questions")
        self.assertIn("- [?] only step", self.todo_text())
        self.assertEqual([item["open"] for item in self.questions()], [True])
        self.assertEqual(len(self.sent), 3, "the fourth round is not relayed")
        self.assertEqual(self.look(chat(turn="t5"), after=2000), "off", "the board does not wake the agent now")

    def test_a_round_that_moved_something_starts_the_count_again(self) -> None:
        self.assertEqual([self.round(number) for number in (1, 2)], ["relayed", "relayed"])
        self.assertEqual(self.run_state()["stalls"], 1)
        self.tick(1)
        self.round(3)
        self.assertEqual(self.run_state()["stalls"], 0)

    def test_a_round_the_stop_hook_counted_is_not_counted_again_and_a_turn_only_once(self) -> None:
        self.assertIsNotNone(autorun.on_stop(self.root, TASK))  # the hook counts: the mark is set, a push goes out
        self.assertTrue(self.run_state()["stop_counted"])
        self.round(1)
        self.assertEqual((self.run_state()["stalls"], self.run_state().get("stop_counted")), (0, None), "the hook counted it; the flag is used up")
        self.round(2)
        self.assertEqual(self.run_state()["stalls"], 1, "a round the hook did not see counts")
        self.answer = vslink.Refused("not-idle")
        self.look(chat(turn="t3"), after=300)
        for second in range(3):
            self.assertEqual(self.look(chat(turn="t3"), after=320 + second), "refused")
        self.assertEqual(self.run_state()["stalls"], 2, "the same turn looked at again is not a new round")

    def test_the_rounds_before_a_pit_stop_count_and_the_compaction_itself_does_not(self) -> None:
        self.assertEqual(self.round(1), "relayed")
        self.look(chat(percent=75, running=True), "busy", after=150)
        self.assertEqual(self.run_state()["pit"]["why"], "compact")
        self.assertEqual(self.look(chat(percent=75, turn="t2"), "idle", after=155), "compacting")  # the round before the compaction: nothing moved
        self.assertEqual(self.run_state()["stalls"], 1)
        self.look(squeezed(prior="t2", turn="t3"), "idle", after=170)  # the compaction ended: its own turn is no round
        self.assertEqual((self.run_state()["pits"], self.run_state()["stalls"]), (1, 1))
        self.assertEqual(self.look(squeezed(prior="t2", turn="t3"), "idle", after=220), "relayed")
        self.assertEqual(self.run_state()["stalls"], 1)

    def test_a_pit_stop_loop_that_moves_nothing_ends_in_a_park_too(self) -> None:
        for number in (1, 2, 3, 4):
            at = number * 100
            self.look(chat(percent=75, running=True, turn=f"b{number}"), "busy", after=at)
            self.assertEqual(self.look(chat(percent=75, turn=f"i{number}"), "idle", after=at + 5), "compacting")
            self.look(squeezed(prior=f"i{number}", turn=f"c{number}", after=74), "idle", after=at + 20)
            self.assertEqual(self.look(squeezed(prior=f"i{number}", turn=f"c{number}", after=74), "idle", after=at + 60), "relayed")
            self.assertEqual("- [?] 改 a.sql" in self.todo_text(), number == 4, number)
        self.assertEqual((self.run_state()["pits"], len(self.questions())), (4, 1))
        self.assertEqual(self.run_state()["state"], "on")


class MessagePartTests(RelayCase):
    """1.9.6 (Q13, Q7): the pit's percent is of the message part (the chat's fixed start is not counted in); a cold wake on a long chat goes to a new chat."""

    def look_with(self, state: Dict[str, Any], status: str = "idle", after: float = 0, **more: Any) -> str:
        return autorun_relay.step(self.root, TASK, state, status, WINDOWS, self.send, self.t0 + timedelta(seconds=after), **more)

    def test_the_percent_counts_the_message_part_only(self) -> None:
        self.assertEqual(autorun_relay.percent_of(chat(percent=60), WINDOWS), 60.0)  # no start given: the whole window, as before
        self.assertEqual(autorun_relay.percent_of(chat(percent=60), WINDOWS, "", 50), 20.0)  # (60 - 50) of (100 - 50)
        self.assertEqual(autorun_relay.percent_of(chat(percent=40), WINDOWS, "", 50), 0.0)  # under the start: nothing in the message part
        self.assertEqual(autorun_relay.percent_of(chat(percent=60), WINDOWS, "", 100), 60.0, "a start as large as the window: not used")

    def test_a_chat_that_is_full_only_by_its_start_is_not_compacted_and_one_full_by_its_messages_is(self) -> None:
        self.look_with(chat(percent=75, running=True), "busy", head=60)  # 75 of 100 used, 60 of them the start: 15 of 40 = 37 %, under the 70 % limit
        self.assertIsNone(self.run_state()["pit"])
        self.look_with(chat(percent=95, running=True), "busy", after=3, head=60)  # 35 of 40 = 87 %
        self.assertEqual(self.run_state()["pit"]["why"], "compact")

    def test_a_cold_wake_on_a_long_chat_goes_to_a_new_chat_and_the_chat_is_not_woken(self) -> None:
        moved: List[str] = []
        grace = autorun.settings(self.root)["relay"]["grace_seconds"]
        self.look_with(chat())
        asked: List[int] = []
        place = lambda: asked.append(1) or {"chat": "new", "reason": "cold_long"}  # noqa: E731
        self.assertEqual(self.look_with(chat(), after=grace + 1, place=place, move=lambda why: moved.append(why)), "moved")
        run = self.run_state()
        self.assertEqual((moved, self.sent, asked, run["state"], "moved-cold" in run["warnings"], run["steps"]), (["cold"], [], [1], "on", True, 0))

    def test_the_wake_goes_to_the_chat_when_the_place_says_keep_or_the_move_cannot_be_made(self) -> None:
        grace = autorun.settings(self.root)["relay"]["grace_seconds"]
        self.look_with(chat())
        self.assertEqual(self.look_with(chat(), after=grace + 1, place=lambda: {"chat": "keep", "reason": "small"}, move=lambda why: "never"), "relayed")
        self.look_with(chat(turn="t2"), after=100)
        self.assertEqual(self.look_with(chat(turn="t2"), after=100 + grace + 1, place=lambda: {"chat": "new"}, move=lambda why: "unguarded"), "relayed")
        self.assertEqual(len(self.sent), 2)

    def test_place_is_asked_only_when_a_relay_is_about_to_go(self) -> None:
        asked: List[int] = []
        place = lambda: asked.append(1) or {"chat": "keep"}  # noqa: E731
        self.look_with(chat(percent=10, running=True), "busy", place=place)
        self.look_with(chat(), after=1, place=place)  # the grace has not run out
        self.look_with(chat("cancelled"), after=2, place=place)
        self.assertEqual(asked, [])


class LinkRelayTests(RelayCase):
    """The link thread against a fake host: a chat of this folder bound to the task."""

    def setUp(self) -> None:
        super().setUp()
        self.folder = str(self.root).replace("\\", "/")
        if not self.folder.startswith("/"):
            self.folder = "/" + self.folder
        self.items = [summary("ahp-session:/abc", "ahp-chat:/abc", self.folder, status=1)]
        self.state = self.chat_state()
        self.host = FakeHost({"initialize": {"protocolVersion": "1.1.0"}, "listSessions": lambda _p: {"items": self.items}, "subscribe": self.subscribe, "unsubscribe": None,
                              "dispatchAction": lambda p: {}})
        self.addCleanup(self.host.close)
        self.link = vslink.VsLink(self.root, opener=self.open_host, turn=0.05, backoff=ahp.Backoff(0.05, 0.2))
        self.addCleanup(self.link.stop)
        patch = mock.patch.object(vslink, "RELAY_EVERY", 0.05)
        patch.start()
        self.addCleanup(patch.stop)
        grace = mock.patch.object(autorun, "settings", return_value=dict(autorun.settings(self.root), relay={"grace_seconds": 0, "backoff": [60, 300, 900], "max_errors": 3}))
        grace.start()
        self.addCleanup(grace.stop)

    def chat_state(self, result: str = "complete", percent: float = 10) -> Dict[str, Any]:
        found = chat(result, percent=percent)
        found["turns"][0]["usage"]["_meta"] = {"vscode.modelCall": {"sdkSessionId": SESSION}}
        found.update(status=1, title="A chat", modifiedAt="2026-10-31T10:00:00.000Z")
        return found

    def subscribe(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return {"snapshot": {"state": copy.deepcopy(self.state)}}

    def open_host(self) -> ahp.Connection:
        link = ahp.Connection(self.host.transport(), TOKEN)
        link.upgrade()
        link.hello()
        return link

    def sends(self) -> List[Dict[str, Any]]:
        return [message["params"]["action"] for message in self.host.seen if message.get("method") == "dispatchAction" and message["params"]["action"].get("type") == "chat/turnStarted"]

    def test_a_completed_turn_is_woken_with_the_same_model_and_counted(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.sends()), self.link.status())
        message = self.sends()[0]["message"]
        self.assertEqual((message["text"], message["model"]), (autorun.relay_text(self.root, TASK), MODEL))
        self.assertTrue(until(lambda: self.run_state()["relay"]["count"] == 1))
        self.assertEqual(self.run_state()["steps"], 1)
        self.assertEqual(self.link.chat_of(TASK)["state"], "busy")  # not idle at once: no second relay while the host has not answered
        self.assertEqual(len(self.sends()), 1)

    def test_a_cancelled_turn_ends_the_run_and_sends_nothing(self) -> None:
        self.state = self.chat_state("cancelled")
        self.link.start()
        self.assertTrue(until(lambda: self.run_state()["state"] == "off"), self.link.status())
        self.assertEqual((self.run_state()["stopped"]["why"], self.sends()), ("person", []))

    def test_a_chat_that_waits_for_the_person_is_left_alone_and_a_run_that_is_off_is_not_relayed(self) -> None:
        self.items[0]["status"] = 24
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1))
        self.assertFalse(until(lambda: self.sends(), 1.0))
        self.items[0]["status"] = 1
        autorun.turn_off(self.root, TASK, interactive=True)
        self.host.push({"jsonrpc": "2.0", "method": "root/sessionSummaryChanged", "params": {"session": "ahp-session:/abc", "changes": {"status": 1}}})
        self.assertFalse(until(lambda: self.sends(), 1.0))

    def test_an_error_turn_is_backed_off_and_the_chat_in_error_is_not_woken_before_its_time(self) -> None:
        self.state = self.chat_state("error")
        self.state["turns"][0]["responseParts"] = [{"kind": "error", "message": "boom"}]
        self.items[0]["status"] = 34
        self.link.start()
        self.assertTrue(until(lambda: self.run_state().get("errors") == 1), self.link.status())
        self.assertFalse(until(lambda: self.sends(), 1.0))
        self.set_run(relay=dict(self.run_state()["relay"], next_at=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()))
        self.assertTrue(until(lambda: self.sends()))  # the chat in error takes the message: measured status 34 then 33

    def test_a_pit_with_an_idle_chat_sends_compact_without_a_model_then_the_relay(self) -> None:
        self.state = self.chat_state(percent=80)
        self.set_run(pit={"why": "compact", "at": datetime.now(timezone.utc).isoformat()})
        self.link.start()
        self.assertTrue(until(lambda: self.sends()), self.link.status())
        first = self.sends()[0]["message"]
        self.assertEqual((first["text"], first.get("model")), ("/compact", None))
        self.assertEqual(self.run_state()["steps"], 0)
        # the host ends the compaction: the chat is idle again; the compaction's own turn says it worked (the size after it, no output)
        self.state = self.chat_state(percent=80)
        self.state["turns"].append({"id": "c1", "state": "complete", "message": {"text": "/compact"}, "responseParts": [], "usage": dict(self.state["turns"][0]["usage"], inputTokens=20, outputTokens=0)})
        with self.link.lock:
            self.link.chats["ahp-chat:/abc"]["state"] = copy.deepcopy(self.state)
            self.link.sessions["ahp-session:/abc"]["status"] = 33
        self.assertTrue(until(lambda: len(self.sends()) == 2, 20), self.sends())
        self.assertEqual(self.sends()[1]["message"]["text"], autorun.relay_text(self.root, TASK))
        self.assertEqual(self.sends()[1]["message"]["model"], MODEL)
        self.assertTrue(until(lambda: self.run_state()["steps"] == 1))
        run = self.run_state()
        self.assertEqual((run["pits"], run["pit"]), (1, None))


if __name__ == "__main__":
    unittest.main()
