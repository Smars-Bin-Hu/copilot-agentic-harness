"""The call lifecycle of subagents (parallel subagents, DESIGN section 1): open, bind to the subagent, end, stale.

The values come from the real Copilot CLI records of 2026-12-01 (`events-dae9f189.jsonl`): the id of an `Agent` tool call (`toolu_...`), the sentence of its
background result, the `agentId` of the subagent. The sentence is the one a run printed, not one made up here.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

import support  # noqa: F401  (puts the engine on sys.path)
from modules.task import subcalls

# Copied from a real run (tool.execution_complete of the Agent tool, 2026-12-01).
TOOL_A, TOOL_B = "toolu_017mmBbBVRxkoFw1FZzg9xxN", "toolu_01Jo9zJMBYAShpJ68NS1bXba"
AGENT_A, AGENT_B = "ffae4f60-943b-409e-a6d6-dbefaa9f9bee", "e5e47386-20ab-4303-a3ef-35c2edea2a1a"
BACKGROUND = (
    "Agent started in background with agent_id: {agent}. You'll be notified when it completes. Tell the user you're waiting and end your response, "
    "or continue unrelated work until notified."
)
PROMPT_A, PROMPT_B = "Question: summarize the domain \"finance-reconciliation\"\nScope: knowledge-base/", "Question: summarize the domain \"customer\"\nScope: knowledge-base/"


def started(agent: str) -> str:
    return BACKGROUND.format(agent=agent)


class TwoCalls(unittest.TestCase):
    def setUp(self) -> None:
        self.calls: dict = {}
        self.key_a = subcalls.register(self.calls, "mapper", TOOL_A, PROMPT_A)
        self.key_b = subcalls.register(self.calls, "mapper", TOOL_B, PROMPT_B)


class RegisterTests(TwoCalls):
    def test_the_key_is_the_tool_use_id_and_the_calls_are_numbered(self) -> None:
        self.assertEqual((self.key_a, self.key_b), (TOOL_A, TOOL_B))
        self.assertEqual([self.calls[TOOL_A]["n"], self.calls[TOOL_B]["n"]], [1, 2])
        self.assertEqual(self.calls[TOOL_A]["agent"], "")

    def test_a_host_without_ids_gets_a_key_of_the_message_so_the_order_does_not_matter(self) -> None:
        calls: dict = {}
        first = subcalls.register(calls, "mapper", "", "part one")
        second = subcalls.register(calls, "mapper", "", "part two")
        other: dict = {}
        self.assertEqual((subcalls.register(other, "mapper", "", "part two"), subcalls.register(other, "mapper", "", "part one")), (second, first))
        self.assertEqual(subcalls.register(calls, "mapper", "", "part one"), first + "-2")  # the same message sent twice
        self.assertEqual(subcalls.register(calls, "worker", "", ""), "n4")  # no message: the number after the three calls

    def test_the_id_is_read_from_the_payload_under_the_names_hosts_use(self) -> None:
        for key in ("tool_use_id", "toolUseId", "toolCallId"):
            self.assertEqual(subcalls.tool_use_id_of({key: TOOL_A}), TOOL_A)
        self.assertEqual(subcalls.tool_use_id_of({"x": 1}), "")
        self.assertEqual(subcalls.tool_use_id_of(None), "")

    def test_open_calls_are_oldest_first_and_by_kind(self) -> None:
        subcalls.register(self.calls, "worker", "w1", "w")
        self.assertEqual([key for key, _call in subcalls.open_calls(self.calls, "mapper")], [TOOL_A, TOOL_B])
        self.assertEqual(len(subcalls.open_calls(self.calls)), 3)


class BindTests(TwoCalls):
    def test_the_background_result_names_the_agent(self) -> None:
        self.assertEqual(subcalls.agent_id_in(started(AGENT_A)), AGENT_A)
        self.assertEqual(subcalls.bind_result(self.calls, TOOL_A, started(AGENT_A)), AGENT_A)
        self.assertEqual((self.calls[TOOL_A]["agent"], self.calls[TOOL_A]["bound_by"]), (AGENT_A, "result"))
        self.assertEqual(self.calls[TOOL_B]["agent"], "")

    def test_a_result_that_is_the_answer_names_nothing(self) -> None:
        answer = f"Agent is idle (waiting for messages). agent_id: {AGENT_A}, agent_type: mapper, status: idle"
        self.assertEqual(subcalls.agent_id_in(answer), "")
        self.assertFalse(subcalls.is_background(answer))

    def test_the_first_prompt_of_the_child_finds_its_call_even_in_the_wrong_order(self) -> None:
        self.assertEqual(subcalls.bind_prompt(self.calls, AGENT_B, PROMPT_B, "mapper"), TOOL_B)
        self.assertEqual((self.calls[TOOL_B]["agent"], self.calls[TOOL_B]["bound_by"]), (AGENT_B, "prompt"))
        self.assertEqual(self.calls[TOOL_A]["agent"], "")

    def test_the_message_is_compared_without_its_line_breaks(self) -> None:
        self.assertEqual(subcalls.bind_prompt(self.calls, AGENT_A, PROMPT_A.replace("\n", "  \n "), "mapper"), TOOL_A)

    def test_without_a_matching_message_the_oldest_unbound_call_is_taken_and_marked(self) -> None:
        self.assertEqual(subcalls.bind_child(self.calls, AGENT_A, "some other words", "mapper"), TOOL_A)
        self.assertEqual(self.calls[TOOL_A]["bound_by"], "order")

    def test_a_bound_call_is_never_moved_and_an_agent_binds_once(self) -> None:
        subcalls.bind_result(self.calls, TOOL_A, started(AGENT_A))
        self.assertEqual(subcalls.bind_child(self.calls, AGENT_A, PROMPT_B, "mapper"), "")  # this agent is bound already
        self.assertEqual(subcalls.bind_result(self.calls, TOOL_A, started(AGENT_B)), "")  # this call is bound already
        self.assertEqual(self.calls[TOOL_A]["agent"], AGENT_A)


class EndTests(TwoCalls):
    def test_the_childs_own_stop_ends_only_its_call(self) -> None:
        subcalls.bind_result(self.calls, TOOL_A, started(AGENT_A))
        subcalls.bind_result(self.calls, TOOL_B, started(AGENT_B))
        ended = subcalls.end_by_agent(self.calls, AGENT_B)
        self.assertEqual((ended["key"], ended["result"], ended["ended_by"]), (TOOL_B, "done", "stop"))
        self.assertEqual(list(self.calls), [TOOL_A])
        self.assertIsNone(subcalls.end_by_agent(self.calls, AGENT_B))  # the second end of the same call does nothing

    def test_the_main_chats_subagent_stop_with_the_agent_id_ends_it_too(self) -> None:
        subcalls.bind_result(self.calls, TOOL_A, started(AGENT_A))
        self.assertEqual(subcalls.end_by_agent(self.calls, AGENT_A, "subagent_stop")["ended_by"], "subagent_stop")

    def test_the_background_return_ends_nothing_and_the_main_stop_is_not_an_end(self) -> None:
        got = subcalls.end_by_return(self.calls, TOOL_A, PROMPT_A, started(AGENT_A), kind="mapper")
        self.assertEqual((got["ended"], got["bound"]), (None, AGENT_A))
        self.assertEqual(len(self.calls), 2)  # the main chat's Stop is not here at all: no function of this module ends the calls for it

    def test_a_synchronous_return_is_the_end_of_the_call(self) -> None:
        got = subcalls.end_by_return(self.calls, TOOL_B, PROMPT_B, "## Conclusions\n- the flow is nightly", kind="mapper")
        self.assertEqual((got["ended"]["key"], got["ended"]["ended_by"]), (TOOL_B, "return"))
        self.assertEqual(list(self.calls), [TOOL_A])

    def test_a_return_without_an_id_finds_its_call_by_the_message_then_by_age(self) -> None:
        got = subcalls.end_by_return(self.calls, "", PROMPT_B, "answer", kind="mapper")
        self.assertEqual(got["ended"]["key"], TOOL_B)
        got = subcalls.end_by_return(self.calls, "", "", "answer", kind="mapper")
        self.assertEqual(got["ended"]["key"], TOOL_A)

    def test_a_return_of_an_id_that_is_not_ours_ends_nothing(self) -> None:
        got = subcalls.end_by_return(self.calls, "toolu_other", "", "answer", kind="mapper")
        self.assertEqual((got["ended"], len(self.calls)), (None, 2))

    def test_a_failure_ends_the_call_as_failed_even_before_it_had_an_agent(self) -> None:
        got = subcalls.end_by_return(self.calls, TOOL_A, "", "", failed=True, kind="mapper")
        self.assertEqual((got["ended"]["result"], got["ended"]["ended_by"]), ("failed", "failure"))

    def test_garbage_in_the_state_is_ignored(self) -> None:
        self.calls["bad"] = "not a call"
        self.assertEqual(len(subcalls.open_calls(self.calls)), 2)
        self.assertIsNone(subcalls.end_by_agent(self.calls, "nobody"))


class StaleTests(TwoCalls):
    def test_a_call_open_too_long_is_lost_and_stops_counting(self) -> None:
        later = datetime.now(timezone.utc) + timedelta(minutes=31)
        self.assertEqual(subcalls.open_calls(self.calls, "mapper", 30, later), [])
        self.assertEqual(len(subcalls.open_calls(self.calls, "mapper", 30)), 2)
        gone = subcalls.expire(self.calls, 30, later)
        self.assertEqual([(call["key"], call["result"], call["ended_by"]) for call in gone], [(TOOL_A, "lost", "stale"), (TOOL_B, "lost", "stale")])
        self.assertEqual(self.calls, {})

    def test_a_call_without_a_time_is_stale(self) -> None:
        self.calls[TOOL_A].pop("at")
        self.assertEqual([call["key"] for call in subcalls.expire(self.calls, 30)], [TOOL_A])


class LegacyTests(unittest.TestCase):
    def test_an_old_worker_open_counts_as_one_call_without_an_agent(self) -> None:
        calls: dict = {}
        key = subcalls.adopt_legacy(calls, {"call": 3, "at": "2026-12-01T10:00:00+00:00"})
        self.assertEqual((key, calls[key]["n"], calls[key]["at"], calls[key]["agent"]), ("n3", 3, "2026-12-01T10:00:00+00:00", ""))
        self.assertIsNone(subcalls.adopt_legacy(calls, {"call": 4}))  # calls exist already
        self.assertIsNone(subcalls.adopt_legacy({}, "x"))


if __name__ == "__main__":
    unittest.main()
