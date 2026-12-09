"""Proposals of the super agent (1.8.3): the block is cut out, each item is checked against the rows of the moment."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any, Dict, List

import support  # noqa: F401 - puts the engine on the path
from types import SimpleNamespace

from unittest import mock

from modules.task import boardserve, superact, superbrain, superexec, superjournal
from test_superbrain import BrainCase
from test_superview import result, row

SERVED = ["pause", "resume", "close", "archive", "review set", "autorun on"]
ACT = [{"action": "approve-plan", "command": "x"}, {"action": "pause", "command": "x"}, {"action": "close", "command": "x"}]


def block(*items: Any) -> str:
    return "<harness-proposals>\n" + json.dumps(list(items)) + "\n</harness-proposals>"


def rows() -> List[Dict[str, Any]]:
    return [row("alpha", "plan", 5, actions=ACT), row("busy", state="working", actions=[{"action": "pause", "command": "x"}]),
            row("rest", paused_since="2026-11-01T00:00:00+00:00", state="paused", actions=[{"action": "resume", "command": "x"}]),
            row("done", status="closed", actions=[{"action": "archive", "command": "x"}])]


def check(*items: Any, served: Any = SERVED) -> List[Dict[str, Any]]:
    return superact.check(list(items), rows(), served)


def one(item: Any, **more: Any) -> Dict[str, Any]:
    return check(item, **more)[0]


class SplitTests(BrainCase):
    def test_many_opening_tags_cost_no_more_than_any_text(self) -> None:
        import time
        began = time.monotonic()
        shown, items = superact.split("hi " + superact.OPEN * 200000)
        self.assertLess(time.monotonic() - began, 2.0)
        self.assertEqual((shown, items), ("hi", None))

    def test_a_block_nested_too_deep_or_too_big_is_one_bad_item_and_never_an_error(self) -> None:
        for raw in ("[" * 10000, "[" + ",".join(["1"] * 20000) + "]"):
            shown, items = superact.split("hello " + superact.OPEN + raw + superact.CLOSE)
            self.assertEqual((shown, items), ("hello", [None]))

    def test_a_stray_closing_tag_is_not_shown(self) -> None:
        shown, _items = superact.split("x " + superact.OPEN + superact.OPEN + "[]" + superact.CLOSE + superact.CLOSE)
        self.assertNotIn(superact.CLOSE, shown)

    def test_the_block_is_cut_out_and_only_the_last_one_counts(self) -> None:
        shown, raw = superact.split("Do this.\n" + block({"kind": "x"}) + "\nand\n" + block({"kind": "send"}))
        self.assertEqual((shown, raw), ("Do this.\n\nand", [{"kind": "send"}]))
        self.assertEqual(superact.split("plain"), ("plain", None))

    def test_a_broken_or_too_big_block_is_one_bad_item_and_an_open_block_is_hidden(self) -> None:
        self.assertEqual(superact.split("a <harness-proposals>{oops</harness-proposals>")[1], [None])
        self.assertEqual(superact.split("a <harness-proposals>{}</harness-proposals>")[1], [None])
        self.assertEqual(superact.split("a " + block(*[{}] * 13))[1], [None])
        self.assertEqual(superact.split("a <harness-proposals>[{\"kind\": \"se")[0], "a")
        self.assertEqual(superact.check([None], rows(), SERVED), [{"kind": "bad", "ok": False, "why": "bad"}])
        self.assertEqual(check(*[{"kind": "stop"}] * 13)[0]["why"], "bad")
        self.assertEqual(len(superact.split("a " + block(*[{"kind": "stop"}] * 12))[1]), 12)  # 12 items are read

    def test_the_block_never_shows_in_talk(self) -> None:
        self.rows = result(*rows())
        self.brain.ask("archive done")
        self.link.finish("You can archive it.\n" + block({"kind": "action", "task": "done", "action": "archive"}))
        talk = self.brain.talk()
        agent = talk["messages"][-1]
        self.assertEqual(agent["text"], "You can archive it.")
        self.assertNotIn("harness-proposals", json.dumps(talk["messages"]))
        self.assertEqual([(item["task"], item["ok"]) for item in agent["proposals"]], [("done", True)])
        self.assertNotIn("proposals", talk["messages"][0])
        day = self.when.date().isoformat()
        self.when = self.when.replace(day=18)
        past = self.brain.history_day(day)
        self.assertEqual(past["messages"][-1]["text"], "You can archive it.")
        self.assertNotIn("proposals", past["messages"][-1])

    def test_no_block_no_proposals_key_and_a_streaming_block_is_hidden(self) -> None:
        self.brain.ask("hi")
        self.link.state["activeTurn"]["responseParts"] = [{"kind": "markdown", "id": "m", "content": "Wait <harness-proposals>[{"}]
        message = self.brain.talk()["messages"][-1]
        self.assertEqual((message["text"], "proposals" in message), ("Wait", False))
        self.link.finish("Fine.")
        self.assertNotIn("proposals", self.brain.talk()["messages"][-1])

    def test_a_proposal_turns_invalid_when_the_row_changes(self) -> None:
        self.rows = result(*rows())
        self.brain.ask("pause alpha")
        self.link.finish("ok\n" + block({"kind": "action", "task": "alpha", "action": "pause"}, {"kind": "send", "task": "alpha", "text": "go"}))
        first = self.brain.talk()["messages"][-1]["proposals"]
        self.assertEqual([item["ok"] for item in first], [True, True])
        self.rows = result(row("alpha", paused_since="2026-11-01T00:00:00+00:00", state="paused", actions=[{"action": "resume", "command": "x"}]))
        later = self.brain.talk()["messages"][-1]["proposals"]
        self.assertEqual([(item["ok"], item.get("why")) for item in later], [(False, "state"), (True, None)])
        self.rows = result()
        self.assertEqual([item["why"] for item in self.brain.talk()["messages"][-1]["proposals"]], ["unknown", "unknown"])

    def test_a_new_task_made_from_its_own_card_says_created_and_the_board_reason_never_hides_the_real_one(self) -> None:
        # The real run of 2026-12-08: two new-task cards the board left to the person (`not-pressable`); the person pressed Create on both; the tasks were made.
        # The cards then read "This proposal could not be read." (the board's reason took the place of `taken`, and the page knows no `not-pressable` sentence).
        self.rows = result(*rows())
        self.brain.ask("one task for each domain")
        self.link.finish("ok\n" + block({"kind": "new", "name": "fresh-one", "text": "t"}, {"kind": "new", "name": "fresh-two", "text": "t"}))
        rec = self.brain.load()
        turn = rec["exchanges"][-1]["turn"]
        rec["exchanges"][-1]["did"] = [{"n": n, "kind": "new", "action": "new", "verdict": "card", "why": "not-pressable", "cid": superexec.cid_of(turn, n), "at": "2026-11-17T10:00:00Z"} for n in (0, 1)]
        self.brain.save(rec)
        before = self.brain.talk()["messages"][-1]["proposals"]
        self.assertEqual([(item["ok"], item.get("why"), item["card"]) for item in before], [(True, "not-pressable", superexec.cid_of(turn, 0)), (True, "not-pressable", superexec.cid_of(turn, 1))])
        real = superjournal.append
        with mock.patch.object(superjournal, "append", lambda *args, **kw: real(*args, **dict(kw, moment=self.when))):  # the line on the brain's own day
            boardserve.Board.journal_card(SimpleNamespace(root=self.root), {"card": before[0]["card"]}, "fresh-one")  # the Create of the first card's form; the second task is made some other way
            boardserve.Board.journal_card(SimpleNamespace(root=self.root), {"card": "not-a-card"}, "fresh-two")  # a malformed id writes nothing
        self.rows = result(*rows(), row("fresh-one"), row("fresh-two"))
        after = self.brain.talk()["messages"][-1]["proposals"]
        self.assertEqual([(item["ok"], item["why"], item.get("done", {}).get("what")) for item in after], [(False, "taken", "created"), (False, "taken", None)])

    def test_rows_that_cannot_be_read_pass_nothing(self) -> None:
        self.brain.ask("pause")
        self.brain.rows = lambda: (_ for _ in ()).throw(RuntimeError("x"))
        self.link.finish("a\n" + block({"kind": "new", "name": "fresh", "text": "t"}))
        self.assertEqual(self.brain.talk()["messages"][-1]["proposals"], [{"kind": "bad", "ok": False, "why": "bad"}])

    def test_the_closed_tasks_are_one_line_of_the_digest(self) -> None:
        found = result(row("a"), row("x1", status="closed"), row("x2", status="closed"))
        text = superbrain.digest(superbrain.superview.build(found), "", superbrain.closed_names(found))
        self.assertEqual(text.splitlines()[-1], "Closed (not archived): x1, x2")
        dated = result(row("x3", status="closed", closed_at="2026-11-28T10:00:00+00:00"), row("x4", status="closed", closed_at="soon"))
        self.assertEqual(superbrain.closed_names(dated), ["x3 (2026-11-28)", "x4"])  # the day it was closed, when the row has a real one
        self.assertNotIn("Closed", superbrain.digest(superbrain.superview.build(result(row("a")))))
        many = result(*[row(f"closed-{index:03d}-" + "z" * 40, status="closed") for index in range(60)], *[row(f"t{index}") for index in range(80)])
        big = superbrain.digest(superbrain.superview.build(many), "", superbrain.closed_names(many))
        self.assertLessEqual(len(big), superbrain.DIGEST_CHARS)
        self.assertRegex(big.splitlines()[-1], r"^Closed \(not archived\): closed-000.* \(\+\d+ more\)$")
        self.brain.rows = lambda: many
        self.brain.ask("x")
        self.assertIn("Closed (not archived): closed-000", self.link.sent[0]["text"])


class ValidTests(BrainCase):
    def test_the_three_kinds(self) -> None:
        got = check({"kind": "action", "task": "alpha", "action": "approve-plan"}, {"kind": "action", "task": "alpha", "action": "review set", "n": 2},
                    {"kind": "action", "task": "done", "action": "archive"}, {"kind": "action", "task": "busy", "action": "steer", "text": "look at x"},
                    {"kind": "action", "task": "busy", "action": "stop"}, {"kind": "send", "task": "alpha", "text": " fix it "},
                    {"kind": "new", "name": "fresh-one", "task_kind": "rca", "text": "find why"})
        self.assertTrue(all(item["ok"] for item in got), got)
        self.assertEqual(got[1]["n"], 2)
        self.assertEqual(got[5]["text"], "fix it")
        self.assertEqual((got[6]["name"], got[6]["task_kind"]), ("fresh-one", "rca"))

    def test_an_unknown_new_kind_falls_back_to_dev(self) -> None:
        self.assertEqual(one({"kind": "new", "name": "n1", "task_kind": "zzz", "text": "t"})["task_kind"], "dev")


class InvalidTests(BrainCase):
    def why(self, item: Any, **more: Any) -> str:
        found = one(item, **more)
        self.assertFalse(found["ok"], found)
        return found["why"]

    def test_actions(self) -> None:
        self.assertEqual(self.why({"kind": "action", "task": "ghost", "action": "pause"}), "unknown")
        self.assertEqual(self.why({"kind": "action", "task": "alpha", "action": "format-disk"}), "kind")
        self.assertEqual(self.why({"kind": "action", "task": "alpha", "action": "archive"}), "state")  # an open task is not archived
        self.assertEqual(self.why({"kind": "action", "task": "done", "action": "pause"}), "state")
        self.assertEqual(self.why({"kind": "action", "task": "alpha", "action": "approve-promote"}), "state")
        self.assertEqual(self.why({"kind": "action", "task": "rest", "action": "pause"}), "state")

    def test_review_set(self) -> None:
        for n in (-1, 6, 10, "3", None, True, 2.5):
            self.assertEqual(self.why({"kind": "action", "task": "alpha", "action": "review set", "n": n}), "n")
        self.assertEqual(self.why({"kind": "action", "task": "done", "action": "review set", "n": 1}), "state")
        self.assertEqual(self.why({"kind": "action", "task": "alpha", "action": "review set", "n": 1}, served=["pause"]), "state")

    def test_steer_and_stop_only_when_working(self) -> None:
        self.assertEqual(self.why({"kind": "action", "task": "alpha", "action": "steer", "text": "x"}), "state")
        self.assertEqual(self.why({"kind": "action", "task": "alpha", "action": "stop"}), "state")
        self.assertEqual(self.why({"kind": "action", "task": "busy", "action": "steer"}), "text")
        self.assertEqual(self.why({"kind": "action", "task": "busy", "action": "steer", "text": "x" * 2001}), "text")

    def test_send(self) -> None:
        self.assertEqual(self.why({"kind": "send", "task": "ghost", "text": "x"}), "unknown")
        self.assertEqual(self.why({"kind": "send", "task": "done", "text": "x"}), "closed")
        self.assertEqual(self.why({"kind": "send", "task": "alpha", "text": "  "}), "empty")
        self.assertEqual(self.why({"kind": "send", "task": "alpha"}), "empty")
        self.assertEqual(self.why({"kind": "send", "task": "alpha", "text": "x" * 10001}), "long")
        self.assertTrue(one({"kind": "send", "task": "alpha", "text": "x" * 10000})["ok"])  # 1.8.4: up to what /api/super/send takes
        self.assertTrue(one({"kind": "send", "task": "alpha", "text": "x" * 2001})["ok"])

    def test_send_does_not_need_a_chat(self) -> None:
        """1.8.4: the proposal is judged by the row alone (open, not paused): `/api/super/send` makes a chat when the task has none."""
        self.assertTrue(one({"kind": "send", "task": "alpha", "text": "go on"})["ok"])

    def test_the_agent_has_no_reopen_action(self) -> None:  # 1.8.21: "Reopen only" (no chat) is the person's click on a paired page; a proposal of it is refused
        self.assertEqual(self.why({"kind": "action", "task": "done", "action": "reopen"}), "kind")
        self.assertEqual(self.why({"kind": "action", "task": "done", "action": "reopen only"}), "kind")

    def test_reopen(self) -> None:
        self.assertEqual(self.why({"kind": "reopen", "task": "ghost", "text": "x"}), "unknown")
        self.assertEqual(self.why({"kind": "reopen", "task": "alpha", "text": "x"}), "open")  # an open task: use send
        self.assertEqual(self.why({"kind": "reopen", "task": "done", "text": " "}), "empty")
        self.assertEqual(self.why({"kind": "reopen", "task": "done"}), "empty")
        self.assertEqual(self.why({"kind": "reopen", "task": "done", "text": "x" * 10001}), "long")
        for value in (-1, 6, 10, "2", 2.5, True, [1]):
            self.assertEqual(self.why({"kind": "reopen", "task": "done", "text": "x", "checks": value}), "checks", value)
        good = one({"kind": "reopen", "task": "done", "text": "  go again ", "checks": 2})
        self.assertEqual((good["ok"], good["kind"], good["task"], good["text"], good["checks"]), (True, "reopen", "done", "go again", 2))
        self.assertNotIn("checks", one({"kind": "reopen", "task": "done", "text": "x"}))
        self.assertTrue(one({"kind": "reopen", "task": "done", "text": "x" * 10000, "checks": 0})["ok"])

    def test_send_still_refuses_a_closed_task(self) -> None:
        self.assertEqual(self.why({"kind": "send", "task": "done", "text": "x"}), "closed")

    def test_new(self) -> None:
        self.assertEqual(self.why({"kind": "new", "name": "alpha", "text": "x"}), "taken")
        self.assertEqual(self.why({"kind": "new", "name": "done", "text": "x"}), "taken")
        for name in ("", "a/b", ".hid", " pad ", "a b", 5, None):
            self.assertEqual(self.why({"kind": "new", "name": name, "text": "x"}), "name")
        self.assertEqual(self.why({"kind": "new", "name": "fresh", "text": ""}), "empty")
        self.assertEqual(self.why({"kind": "new", "name": "fresh", "text": "x" * 2001}), "long")

    def test_bad_items(self) -> None:
        for item in ("text", 5, None, [], {}, {"kind": "run", "task": "alpha"}, {"kind": 3}):
            self.assertEqual(one(item), {"kind": "bad", "ok": False, "why": "bad"})
        self.assertEqual(superact.check([{"kind": "send"}], None, SERVED)[0]["why"], "bad")


class SendStepsTests(BrainCase):
    def send(self, row_: Dict[str, Any], **more: Any) -> Dict[str, Any]:
        return superact.check([dict({"kind": "send", "task": row_["task"], "text": "go on"}, **more)], [row_], SERVED)[0]

    def test_paused_without_chat_resumes_and_opens_a_chat(self) -> None:
        found = self.send(row("p", paused_since="2026-11-01T00:00:00+00:00", state="paused"))
        self.assertEqual((found["ok"], found["steps"], found["new_chat"]), (True, ["resume", "new-chat", "send"], True))
        found = self.send(row("p", paused_since="2026-11-01T00:00:00+00:00", chat={"bound": False}))
        self.assertEqual(found["steps"], ["resume", "new-chat", "send"])

    def test_paused_with_chat_resumes_and_sends_into_it(self) -> None:
        found = self.send(row("p", paused_since="2026-11-01T00:00:00+00:00", chat={"bound": True, "state": "idle"}))
        self.assertEqual((found["steps"], found["new_chat"]), (["resume", "send"], False))

    def test_not_paused_idle_chat_only_sends(self) -> None:
        found = self.send(row("q", chat={"bound": True, "state": "idle"}))
        self.assertEqual((found["steps"], found["new_chat"]), (["send"], False))

    def test_new_chat_flag_and_no_chat(self) -> None:
        self.assertEqual(self.send(row("q", chat={"bound": True, "state": "idle"}), new_chat=True)["steps"], ["new-chat", "send"])
        self.assertEqual(self.send(row("q"))["steps"], ["new-chat", "send"])
        self.assertEqual(self.send(row("p", paused_since="x", chat={"bound": True}), new_chat=True)["steps"], ["resume", "new-chat", "send"])

    def test_closed_empty_and_long_are_still_refused(self) -> None:
        self.assertEqual(self.send(row("c", status="closed"))["why"], "closed")
        self.assertEqual(self.send(row("q"), text=" ")["why"], "empty")


class StateActionTests(BrainCase):
    def act(self, row_: Dict[str, Any], action: str, **more: Any) -> Dict[str, Any]:
        return superact.check([dict({"kind": "action", "task": row_["task"], "action": action}, **more)], [row_], SERVED)[0]

    def test_compact(self) -> None:
        self.assertTrue(self.act(row("a", chat={"bound": True, "state": "idle"}), "compact")["ok"])
        for chat in ({"bound": True, "state": "busy"}, {"bound": False, "state": "idle"}, {}, None):
            self.assertEqual(self.act(row("a", chat=chat), "compact")["why"], "state")
        self.assertFalse(self.act(row("a", status="closed", chat={"bound": True, "state": "idle"}), "compact")["ok"])

    def test_retry(self) -> None:
        err = {"bound": True, "state": "error", "error": {"message": "x", "resumable": True}}
        self.assertTrue(self.act(row("a", chat=err), "retry")["ok"])
        self.assertFalse(self.act(row("a", chat=dict(err, error={"message": "x", "resumable": False})), "retry")["ok"])
        self.assertFalse(self.act(row("a", chat={"bound": True, "state": "idle"}), "retry")["ok"])
        self.assertFalse(self.act(row("a", chat={"bound": True, "state": "error"}), "retry")["ok"])
        self.assertFalse(self.act(row("a", status="closed", chat=err), "retry")["ok"])

    def test_rename_works_on_open_and_closed_tasks(self) -> None:
        self.assertEqual(self.act(row("a"), "rename", title=" New name ")["title"], "New name")
        self.assertTrue(self.act(row("a", status="closed"), "rename", title="t")["ok"])
        for title in ("", "  ", "x" * 81, 5, None):
            self.assertEqual(self.act(row("a"), "rename", title=title)["why"], "title")
        self.assertTrue(self.act(row("a"), "rename", title="x" * 80)["ok"])

    def test_the_title_limit_is_the_boards(self) -> None:
        from modules.task import boardserve
        self.assertEqual(superact.MAX_TITLE, boardserve.TITLE_MAX)

    def test_autorun_off(self) -> None:
        self.assertTrue(self.act(row("a", autorun=True), "autorun off")["ok"])
        for value in (False, None, "on"):
            self.assertFalse(self.act(row("a", autorun=value), "autorun off")["ok"])
        self.assertFalse(self.act(row("a"), "autorun off")["ok"])
        self.assertFalse(self.act(row("a", status="closed", autorun=True), "autorun off")["ok"])

    def test_task_link(self) -> None:
        found = self.act(row("a", actions=[]), "task link", ref=" ado:299807 ")
        self.assertEqual((found["ok"], found["ref"]), (True, "ado:299807"))
        for ref in ("", "a b", "ABC-123", "Ado:1", "ado:" + "x" * 65, "ado:a b", 7, None):
            self.assertEqual(self.act(row("a"), "task link", ref=ref)["why"], "ref")
        self.assertFalse(self.act(row("a", status="closed"), "task link", ref="ado:1")["ok"])

    def test_save_report_is_ok_for_any_row_of_the_board(self) -> None:
        for one in (row("a"), row("a", status="closed"), row("a", state="working")):
            self.assertTrue(self.act(one, "save report")["ok"])
        self.assertEqual(superact.check([{"kind": "action", "task": "nope", "action": "save report"}], [row("a")], SERVED)[0]["why"], "unknown")
        self.assertEqual(superact.check([{"kind": "action", "task": "a", "action": "save reports"}], [row("a")], SERVED)[0]["why"], "kind")

    def test_dismiss_action_needs_held_calls(self) -> None:
        self.assertTrue(self.act(row("a", **{"super": {"calls": [{"code": "c1"}]}}), "dismiss action")["ok"])
        self.assertTrue(self.act(row("a", why="outbox"), "dismiss action")["ok"])
        self.assertFalse(self.act(row("a", **{"super": {"calls": []}}), "dismiss action")["ok"])
        self.assertFalse(self.act(row("a"), "dismiss action")["ok"])
        self.assertFalse(self.act(row("a", status="closed", **{"super": {"calls": [{"code": "c1"}]}}), "dismiss action")["ok"])


class VocabularyTests(BrainCase):
    def test_review_set_and_reopen_checks_follow_the_cap_given(self) -> None:
        item = {"kind": "action", "task": "alpha", "action": "review set", "n": 6}
        self.assertEqual(superact.check([item], rows(), SERVED)[0]["why"], "n")
        self.assertTrue(superact.check([item], rows(), SERVED, 9)[0]["ok"])
        self.assertEqual(superact.check([dict(item, n=3)], rows(), SERVED, 2)[0]["why"], "n")
        self.assertEqual(superact.check([{"kind": "reopen", "task": "done", "text": "x", "checks": 6}], rows(), SERVED)[0]["why"], "checks")
        self.assertTrue(superact.check([{"kind": "reopen", "task": "done", "text": "x", "checks": 6}], rows(), SERVED, 6)[0]["ok"])

    def test_pick(self) -> None:
        good = one({"kind": "pick", "ref": " the nightly one ", "tasks": ["alpha", "done"]})
        self.assertEqual(good, {"kind": "pick", "ref": "the nightly one", "tasks": ["alpha", "done"], "ok": True})
        for ref in ("", "  ", "x" * 81, 5, None):
            self.assertEqual(one({"kind": "pick", "ref": ref, "tasks": ["alpha"]})["why"], "ref")
        for tasks in ([], ["alpha", "busy", "rest", "done"], ["alpha", "alpha"], "alpha", None, ["alpha", 3]):
            self.assertEqual(one({"kind": "pick", "ref": "x", "tasks": tasks})["why"], "tasks", tasks)
        self.assertEqual(one({"kind": "pick", "ref": "x", "tasks": ["alpha", "ghost"]})["why"], "unknown")
        self.assertTrue(one({"kind": "pick", "ref": "x" * 80, "tasks": ["alpha", "busy", "rest"]})["ok"])

    def test_fields_build_the_text(self) -> None:
        found = one({"kind": "send", "task": "alpha", "fields": {"goal": " rename columns ", "scope": "DEV only", "done": "tests pass"}})
        self.assertEqual((found["ok"], found["text"]), (True, "Goal: rename columns\nScope: DEV only\nDone when: tests pass"))
        self.assertEqual(found["fields"], {"goal": "rename columns", "scope": "DEV only", "done": "tests pass"})
        found = one({"kind": "send", "task": "alpha", "fields": {"goal": "g", "scope": ""}})
        self.assertEqual(found["text"], "Goal: g")
        self.assertEqual(superact.fields_text({"goal": "g", "scope": "", "done": "d"}), "Goal: g\nDone when: d")
        again = one({"kind": "reopen", "task": "done", "fields": {"goal": "g"}, "checks": 1})
        self.assertEqual((again["ok"], again["text"], again["checks"]), (True, "Goal: g", 1))

    def test_fields_win_over_text_and_text_alone_works(self) -> None:
        found = one({"kind": "send", "task": "alpha", "text": "plain words", "fields": {"goal": "g"}})
        self.assertEqual(found["text"], "Goal: g")
        found = one({"kind": "send", "task": "alpha", "text": "plain words"})
        self.assertEqual((found["text"], "fields" in found), ("plain words", False))

    def test_bad_fields_are_refused(self) -> None:
        for fields in ({"goal": "x" * 601}, {"goal": "g", "scope": "x" * 601}, {"goal": "g", "done": "x" * 601}, {"goal": " "}, {"scope": "s"}, {"goal": 5}, {"goal": "g", "scope": 5}, "goal", [], {}):
            for kind, task in (("send", "alpha"), ("reopen", "done")):
                self.assertEqual(self.why(kind, task, fields), "fields", (kind, fields))
        self.assertTrue(one({"kind": "send", "task": "alpha", "fields": {"goal": "x" * 600, "scope": "x" * 600, "done": "x" * 600}})["ok"])
        self.assertEqual(self.why("send", "alpha", {"goal": "x" * 601}, text="fine"), "fields")  # bad fields are not hidden by a good text

    def why(self, kind: str, task: str, fields: Any, **more: Any) -> str:
        return superact.check([dict({"kind": kind, "task": task, "fields": fields}, **more)], rows(), SERVED)[0]["why"]


class AutorunPresetTests(unittest.TestCase):
    """GOAL item 1 (H, review 2026-11-29): "autorun on" opens the Start form filled in with what the person said; only a model id passes through (the spend limit is the task's, set in the Subagents window: a budget is never filled in)."""

    def test_model_passes_through_and_budget_and_bad_ones_are_left_out(self) -> None:
        self.assertEqual(superact.preset_of({"budget": 20, "model": "claude-sonnet-5.5"}), {"preset": {"model": "claude-sonnet-5.5"}})
        for bad in ({"budget": 20}, {"budget": 0}, {"model": "a b"}, {"model": "x" * 200}, {}):
            self.assertEqual(superact.preset_of(bad), {}, bad)

    def test_the_page_opens_the_start_form_with_the_preset(self) -> None:
        web = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
        self.assertIn("AUTORUN.start(row, item.preset)", (web / "serve.js").read_text(encoding="utf-8"))
        self.assertIn("function start(row, preset)", (web / "autorun.js").read_text(encoding="utf-8"))
        sub = (web / "subagents.js").read_text(encoding="utf-8")  # F47: the Start form is the Subagents window, Autorun switched on; no code
        self.assertIn("SUBAGENTS.openRow(row", (web / "autorun.js").read_text(encoding="utf-8"))
        self.assertIn("if (preset.model) S.work = String(preset.model)", sub, "the model the person named is picked for the workers")
        self.assertIn('t("desk.sa.prefilled")', sub, "and the window says it was filled in from their words")
