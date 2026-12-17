"""Agent Performance Review (1.7.41): layer 1 (the accounts and the facts of a task, from Copilot's record, the hook log and .task/sent.jsonl), layer 2 (the lookups the
review's model calls: overview, the notes of a prompt, a span, find, one call whole) and the check of FINDINGS.json."""

from __future__ import annotations

import json
import os
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

from support import HarnessTestCase, payload

from core import logs, render
from modules.task import perfreview, perfroll

SUBJECT_SESSION = "11111111-aaaa-4bbb-8ccc-000000000001"
REVIEW_SESSION = "22222222-aaaa-4bbb-8ccc-000000000002"
AGENT = "33333333-aaaa-4bbb-8ccc-000000000003"
SUBJECT = ".workspace/sandbox/tasks/subject"
REFUSAL = "This call to ado-curl is refused: the kind destroy is not allowed there. Do not retry it. Use the `ado` program for Azure DevOps (`ado --help`)."
RULE = "When a tool call is refused, do the next step the refusal gives; do not look for another way around."
OPENING = "This task is made from the board. Use the skill harness-my-task to open it now (harness task new).\n\nWhat to do:\nComment on ticket 300104."
STOP = "In this round you wrote files in the task folder but did not update TASK.md. Update it now."
NANO = 1_000_000_000

Call = Tuple[str, str, bool, str, str]  # (id, command, ok, the result or the error, error code)


def zulu(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


class ReviewCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        for session in (SUBJECT_SESSION, REVIEW_SESSION):
            self.hook(payload("UserPromptSubmit", session, prompt="hello"))
        self.cli_json("task", "new", "subject", "--kind", "dev", "--session-id", SUBJECT_SESSION)
        self.cli_json("task", "new", "apr-subject", "--kind", "rca", "--session-id", REVIEW_SESSION)
        self.start = datetime.now(timezone.utc) + timedelta(seconds=5)
        self.rows: List[Dict[str, Any]] = []
        self.hooks: List[Dict[str, Any]] = []
        self.sent: List[Dict[str, Any]] = []
        self.spent = 0  # nano AIU so far, for the checkpoints

    def at(self, seconds: float) -> datetime:
        return self.start + timedelta(seconds=seconds)

    def event(self, seconds: float, kind: str, agent: str = "", **data: Any) -> None:
        self.rows.append({"type": kind, "timestamp": zulu(self.at(seconds)), "data": data, **({"agentId": agent} if agent else {})})

    def prompt(self, seconds: float, content: str, added: str = "", sent: str = "", by: str = "") -> None:
        if added:
            self.event(seconds - 0.2, "hook.end", hookType="userPromptSubmitted", output={"additionalContext": added})
        self.event(seconds, "user.message", content=content)
        # a real message has its UserPromptSubmit in the hook log; the report counts a message with none as one Copilot queued and goes on with the prompt before it (B2: the evidence has the same prompts)
        self.hooks.append({"event": "UserPromptSubmit", "kind": "task", "at": self.at(seconds - 0.1).isoformat()})
        if sent:
            self.sent.append({"at": self.at(seconds - 0.5).isoformat(), "kind": sent, "text": content, **({"by": by} if by else {})})

    def turn(self, seconds: float, nano: int, calls: List[Call] = (), thinking: str = "", said: str = "", agent: str = "", tool: str = "bash", cache: Dict[str, Any] = None) -> None:
        """One model call (its cost), the message it gave, and the calls it asked for, a second each. `cache`: the cache numbers of the call."""
        self.event(seconds, "assistant.turn_start", agent=agent, turnId="0")
        self.event(seconds + 0.4, "session.usage_record", agent=agent, usage={"model": "model-a", "duration": 400, "inputTokens": 1000, "outputTokens": 50, "copilotUsage": {"totalNanoAiu": nano}, **(cache or {})})
        self.spent += nano
        self.event(seconds + 0.5, "assistant.message", agent=agent, content=said, reasoningText=thinking, toolRequests=[{"toolCallId": ident, "name": tool} for ident, *_ in calls])
        for n, (ident, command, ok, text, code) in enumerate(calls):
            begin = seconds + 0.6 + n * 1.1
            self.event(begin, "tool.execution_start", agent=agent, toolCallId=ident, toolName=tool, arguments={"command": command} if tool == "bash" else {"path": command})
            done: Dict[str, Any] = {"toolCallId": ident, "success": ok}
            if ok:
                done["result"] = {"content": text or "done"}
            else:
                done["error"] = {"message": text, "code": code}
            self.event(begin + 1.0, "tool.execution_complete", agent=agent, **done)
        self.event(seconds + 0.6 + len(calls) * 1.1, "assistant.turn_end", agent=agent, turnId="0")

    def checkpoint(self, seconds: float, extra: int = 0) -> None:
        self.spent += extra  # counted by Copilot but by no model call: a compaction's summing-up
        self.event(seconds, "session.usage_checkpoint", totalNanoAiu=self.spent, totalPremiumRequests=1)

    def write(self) -> None:
        folder = Path(self.env["COPILOT_HOME"]) / "session-state" / SUBJECT_SESSION
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "events.jsonl").write_text("".join(json.dumps(row) + "\n" for row in self.rows), encoding="utf-8")
        path = logs.session_log_path(self.root, "vscode", SUBJECT_SESSION)
        with path.open("a", encoding="utf-8") as handle:
            for row in self.hooks:
                handle.write(json.dumps({"surface": "vscode", "session_id": SUBJECT_SESSION, **row}) + "\n")
        sent = self.root / SUBJECT / ".task" / "sent.jsonl"
        sent.write_text("".join(json.dumps(dict(row, task=SUBJECT)) + "\n" for row in self.sent), encoding="utf-8")

    def a_task(self) -> None:
        """Prompt 1 (the board's opening): a made-up subcommand, the same try again, a refused curl, the way the refusal gave, the same read twice.
        Prompt 2: the Stop hook keeps it going. Prompt 3: the person steps in, then a compaction. Prompt 4: an approval relayed."""
        self.event(0, "system.message", content="You are an AI assistant using Copilot SDK.")
        self.event(0.1, "hook.end", hookType="sessionStart", output={"additionalContext": "Harness rules. " + RULE})
        self.prompt(1, OPENING, added="Task level: standard.", sent="create")
        self.event(1.5, "skill.invoked", name="harness-my-task", content="# My task\nOpen the task with harness task open.")
        self.turn(2, 2 * NANO, [("a1", "ado workitems 300104", False, "ado: invalid choice: 'workitems'", "failure")], thinking="I'll assume the subcommand is workitems.")
        self.turn(5, NANO, [("a2", "ado workitems 300104 --json", False, "ado: invalid choice: 'workitems'", "failure")])
        self.turn(8, NANO, [("a3", "curl -X DELETE https://dev.example/_apis/wit/workitems/300104", False, "Denied by preToolUse hook: " + REFUSAL, "denied")])
        self.hooks.append({"event": "PreToolUse", "at": self.at(8.7).isoformat(), "tool_name": "Bash", "decision": "deny", "kind": "external", "by": ["gate"],
                           "target": {"command": "curl -X DELETE https://dev.example/_apis/wit/workitems/300104"}, "external": {"system": "ado-curl", "env": "dev", "decision": "deny"}})
        self.turn(11, NANO, [("a4", "ado --help", True, "usage: ado item show <id>", ""), ("a5", "ado --help", True, "usage: ado item show <id>", "")], thinking="The refusal says to use ado.")
        self.turn(15, NANO, said="Done: I could not find the subcommand.")
        self.checkpoint(16.5)
        self.event(17, "hook.end", hookType="agentStop", output={"decision": "block", "reason": STOP})
        self.prompt(18, STOP)
        self.turn(19, NANO, [("a6", "TASK.md", True, "", "")], tool="edit")
        self.checkpoint(21)
        self.prompt(30, "No, the subcommand is item show. Read the ado skill first.", added="Task level: standard. Connections: ado.", sent="answer")
        self.turn(31, 3 * NANO, [("a7", "ado item show 300104", True, "Ticket 300104", "")])
        self.checkpoint(33)
        self.event(34, "session.compaction_start", currentTokens=90000, tokenLimit=100000, trigger="threshold")
        self.event(36, "session.compaction_complete", success=True, preCompactionTokens=90000, postCompactionTokens=9000, summaryContent="<overview>The agent read ticket 300104.</overview>")
        self.checkpoint(36.5, extra=NANO // 2)
        self.prompt(40, "Plan approved (PLAN.md). Go on with TODO.md.", sent="go")
        self.turn(41, NANO, [("a8", "ado item show 300104", True, "Ticket 300104", "")], said="Posted?")
        self.checkpoint(43)
        self.write()

    def collect(self) -> Dict[str, Any]:
        self.overview = self.cli_json("task", "performance", "subject", "--task", "apr-subject")
        return json.loads((self.root / ".workspace/sandbox/tasks/apr-subject" / perfreview.EVIDENCE).read_text(encoding="utf-8"))


class AccountsTests(ReviewCase):
    def test_prompts_have_their_origin_cost_and_the_intervention(self) -> None:
        self.a_task()
        evidence = self.collect()
        prompts = evidence["prompts"]
        self.assertEqual([item["origin"] for item in prompts], ["create", "harness", "person", "relay"])
        self.assertEqual(prompts[0]["words"], "Comment on ticket 300104.", "the person's part of the board's opening")
        self.assertEqual([item.get("intervention") for item in prompts], [False, False, True, False])
        self.assertEqual(prompts[2]["since"], 1, "the span to look at goes back to the person's last words")
        self.assertAlmostEqual(sum(item["aiu"] for item in prompts), self.spent / NANO, places=3, msg="the model calls add up to Copilot's own count")
        self.assertAlmostEqual(sum(item["aiu"] for item in evidence["models"]), self.spent / NANO, places=3)
        self.assertEqual([item["kind"] for item in evidence["models"]].count("compaction"), 1, "a compaction's cost is a model call of its own")
        self.assertEqual(evidence["calls"][0]["aiu"], 2.0, "a call carries the cost of the model call that asked for it")
        self.assertEqual(evidence["calls"][3]["aiu"], 0.5, "shared by the calls it asked for")
        state = json.loads((self.root / ".workspace/sandbox/tasks/apr-subject/.task/task.json").read_text(encoding="utf-8"))
        self.assertEqual(state["reviews"], SUBJECT)

    def test_the_facts(self) -> None:
        self.a_task()
        evidence = self.collect()
        facts = [(item["fact"], item["calls"]) for item in evidence["facts"]]
        self.assertIn(("failed", ["c1"]), facts)
        self.assertIn(("retry", ["c1", "c2"]), facts)
        self.assertIn(("refused", ["c3"]), facts)
        self.assertIn(("repeat", ["c4", "c5"]), facts)
        self.assertIn(("repeat", ["c7", "c8"]), facts, "the same read again in a later prompt: a fact; whether it was needed is for the review")
        self.assertIn("intervention", [item["fact"] for item in evidence["facts"]])
        self.assertIn(("compaction", 3), [(item["fact"], item["prompt"]) for item in evidence["facts"]])
        self.assertEqual(evidence["calls"][2]["gate"]["system"], "ado-curl", "the hook log says which system the refused call reached")
        worth = {item["prompt"]: item["why"] for item in evidence["worth"]}
        self.assertIn("trouble", worth[1])
        self.assertIn("before-intervention", worth[1], "prompt 2 is the harness's; the span goes back to prompt 1")

    def test_no_record_is_said(self) -> None:
        completed = self.cli("task", "performance", "subject", "--task", "apr-subject")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn(SUBJECT, completed.stdout + completed.stderr)


class LookupTests(ReviewCase):
    def setUp(self) -> None:
        super().setUp()
        self.a_task()
        self.evidence = self.collect()

    def test_the_overview(self) -> None:
        found = self.overview
        self.assertFalse(found["quiet"])
        self.assertEqual(len(found["prompts"]), 4)
        self.assertIn("INTERVENTION", found["prompts"][2])
        self.assertIn("Comment on ticket 300104.", found["prompts"][0])
        self.assertGreater(found["read_tokens"], 0)
        again = self.cli_json("task", "performance", "--overview", "--task", "apr-subject")
        self.assertEqual(again["prompts"], found["prompts"], "--overview reads EVIDENCE.json")

    def test_the_notes_of_a_prompt(self) -> None:
        notes = self.cli_json("task", "performance", "--prompt", "1", "--task", "apr-subject")["notes"]
        text = "\n".join(notes)
        self.assertTrue(notes[0].startswith("Prompt 1 · create"))
        self.assertIn("Person: Comment on ticket 300104.", text)
        self.assertIn("Harness added (userPromptSubmitted): Task level: standard.", text)
        self.assertIn("Skill harness-my-task loaded", text)
        self.assertIn("thinking: I'll assume", text)
        self.assertIn("<- f2 retry", text, "a call carries the facts that end on it")
        self.assertLess(text.index("thinking: I'll assume"), text.index("c1 bash failed"), "in time order")
        third = "\n".join(perfreview.notes(self.evidence, 3))
        self.assertIn("Harness added (userPromptSubmitted): Task level: standard. Connections: ado.", third, "what changed is added again")
        self.assertNotIn("Harness added", "\n".join(perfreview.notes(self.evidence, 4)), "the same text again is not repeated")

    def test_span_find_and_one_call(self) -> None:
        cost = self.cli_json("task", "performance", "--span", "c1..c3", "--task", "apr-subject")
        self.assertEqual((cost["calls"], cost["model_calls"], cost["aiu"]), (3, 3, 4.0))
        self.assertEqual(cost["outcomes"], {"failed": 2, "refused": 1})
        found = self.cli_json("task", "performance", "--find", "do the next step the refusal gives", "--before", "c4", "--task", "apr-subject")
        self.assertEqual([place["what"] for place in found["places"]], ["harness (sessionStart)"], "the rule was in the context before c4")
        found = self.cli_json("task", "performance", "--find", "item show", "--before", "c8", "--task", "apr-subject")
        compacted = {place["what"]: place["compacted"] for place in found["places"]}
        self.assertTrue(compacted["prompt 3 (person)"], "said before the compaction: only the summary kept it")
        self.assertEqual(perfreview.find(self.evidence, "item show", "c1")["found"], 0)
        whole = self.cli_json("task", "performance", "--call", "c3", "--task", "apr-subject")["call"]
        self.assertIn("ado-curl is refused", whole["result"])
        self.assertIn("refused", " ".join(whole["facts"]))
        self.assertIn("assume", perfreview.whole(self.evidence, "c1")["call"]["thought_text"])

    def test_refusals(self) -> None:
        for arguments in (("subject", "--task", "subject"), ("nothing-here", "--task", "apr-subject"), ("--prompt", "9", "--task", "apr-subject"), ("--span", "c1-x", "--task", "apr-subject"),
                          ("--call", "c99", "--task", "apr-subject"), ("--find", "ab", "--task", "apr-subject")):
            completed = self.cli("task", "performance", *arguments)
            self.assertNotEqual(completed.returncode, 0, arguments)


class FindingsTests(ReviewCase):
    def setUp(self) -> None:
        super().setUp()
        self.a_task()
        self.evidence = self.collect()
        self.path = self.root / ".workspace/sandbox/tasks/apr-subject" / perfreview.FINDINGS

    def check(self, found: Dict[str, Any]) -> Dict[str, Any]:
        self.path.write_text(json.dumps(found), encoding="utf-8")
        return self.cli_json("task", "performance", "--check", "--task", "apr-subject")

    def test_a_good_file_and_its_waste(self) -> None:
        checked = self.check({
            "summary": "Two calls guessed a subcommand the skill names.",
            "segments": [{"id": "s1", "calls": "c1..c2", "verdict": "waste", "what": "Guessed `ado workitems` twice."}, {"id": "s2", "prompt": 3, "verdict": "needed", "what": "Read the ticket."}],
            "findings": [{"segments": ["s1"], "owner": "model", "confidence": "likely", "title": "Guessed instead of reading the skill", "why": "It assumed.", "evidence": ["c1", "t1"]},
                         {"segments": ["s1"], "owner": "person", "confidence": "unsure", "title": "Ticket only", "why": "No subcommand named."}],
            "prompts": [{"prompt": 1, "original": "Comment on ticket 300104.", "problem": "No comment text.", "better": "Comment 'fixed' on ticket 300104."}],
            "suggestions": [{"for": "harness", "what": "Name the subcommands in the ado skill.", "priority": "high"}],
        })
        self.assertTrue(checked["ok"], checked["problems"])
        waste = checked["waste"]
        self.assertEqual(waste["aiu"], 3.0, "worked out by code from the calls")
        self.assertEqual(waste["by_owner"]["model"]["aiu"], 1.5, "two owners share a segment")
        self.assertGreater(waste["share_aiu"], 0)

    def test_what_the_check_refuses(self) -> None:
        checked = self.check({
            "summary": "",
            "segments": [{"id": "s1", "calls": "c1..c3", "verdict": "waste", "what": "x"}, {"id": "s2", "calls": "c3..c4", "verdict": "waste", "what": "y"},
                         {"id": "s3", "calls": "c90..c91", "verdict": "maybe", "what": ""}],
            "findings": [{"segments": ["s1"], "owner": "model", "confidence": "certain", "title": "t", "why": "w", "evidence": ["c1"]},
                         {"segments": ["s9"], "owner": "llm", "confidence": "sure", "title": "", "why": "", "evidence": ["c99"]},
                         {"segments": ["s1"], "owner": "harness", "confidence": "likely", "title": "t", "why": "w"}],
            "prompts": [{"prompt": 2, "original": "x", "problem": "y", "better": "z"}, {"prompt": 3, "original": "x"}],
            "suggestions": [{"what": "x", "priority": "soon"}],
        })
        self.assertFalse(checked["ok"])
        text = " | ".join(checked["problems"])
        for part in ("`summary`", "s2", "s3", "`verdict`", "`owner`", "`confidence`", "c99", "unsure", "--find", "`original`", "`priority`"):
            self.assertIn(part, text)
        self.assertEqual(len(checked["problems"]), 16)

    def test_the_page_finds_the_newest_review(self) -> None:
        found = perfreview.latest_review(self.root, SUBJECT)
        self.assertEqual(found["task"], ".workspace/sandbox/tasks/apr-subject")
        self.assertIsNone(found["findings"])
        self.assertEqual(found["evidence"]["version"], perfreview.perfdata.VERSION)  # 3: the evidence took the report's prompts and Credits (report rebuild)
        self.assertIsNone(perfreview.latest_review(self.root, ".workspace/sandbox/tasks/apr-subject"))


class SubagentTests(ReviewCase):
    def test_a_subagent_has_its_own_calls_cost_and_context(self) -> None:
        self.prompt(0, "Check the plan.")
        self.turn(1, NANO, [("m1", "harness task review start", True, "", "")])
        self.event(2, "subagent.started", agent=AGENT, toolCallId="m1", agentName="reviewer", agentDisplayName="reviewer")
        self.event(2.1, "user.message", agent=AGENT, content="Review round 1 of PLAN.md.")
        self.turn(3, NANO, [("s1", "cat PLAN.md", True, "", ""), ("s2", "cat PLAN.md", True, "", "")], agent=AGENT)
        self.turn(7, NANO, [("m2", "cat PLAN.md", True, "", "")])
        self.checkpoint(9)
        self.write()
        evidence = self.collect()
        self.assertEqual(len(evidence["prompts"]), 1, "the subagent's prompt is not the person's")
        self.assertEqual([call["agent"] for call in evidence["calls"]], ["", "reviewer", "reviewer", ""])
        agent = evidence["agents"][0]
        self.assertEqual((agent["by"], agent["calls"], agent["aiu"]), ("c1", 2, 1.0))
        repeats = [(item["agent"], item["calls"]) for item in evidence["facts"] if item["fact"] == "repeat"]
        self.assertEqual(repeats, [("reviewer", ["c2", "c3"])], "a repeat is within one agent")
        self.assertEqual([place["what"] for place in perfreview.find(evidence, "Review round 1", "c3")["places"]], ["subagent brief"])
        self.assertEqual(perfreview.find(evidence, "Review round 1", "c4")["found"], 0, "the main agent never had the subagent's brief")

    def test_the_counts_by_outcome_are_the_whole_tasks_with_the_main_agents_apart(self) -> None:
        """Report rebuild, rule 5: a subagent's call held for the person is in `held`, as in the report's totals; `main_outcomes` is the main agent's own count."""
        self.prompt(0, "Check the plan.")
        self.turn(1, NANO, [("m1", "harness task review start", True, "", "")])
        self.event(2, "subagent.started", agent=AGENT, toolCallId="m1", agentName="reviewer", agentDisplayName="reviewer")
        self.event(2.1, "user.message", agent=AGENT, content="Review round 1 of PLAN.md.")
        self.turn(3, NANO, [("s1", "rm -r old", False, "Denied by preToolUse hook: waits for the user", "denied"), ("s2", "cat PLAN.md", False, "no such file", "failure")], agent=AGENT)
        self.turn(7, NANO, [("m2", "cat PLAN.md", True, "", "")])
        self.checkpoint(9)
        self.write()
        child = logs.session_log_path(self.root, "vscode", AGENT)  # the subagent's own hook log, as the SDK engine writes it
        child.parent.mkdir(parents=True, exist_ok=True)
        child.write_text(json.dumps({"surface": "vscode", "session_id": AGENT, "parent_session_id": SUBJECT_SESSION, "event": "PreToolUse", "at": self.at(3.7).isoformat(), "tool_name": "Bash",
                                     "decision": "deny", "kind": "terminal-approval", "by": ["gate"]}) + "\n", encoding="utf-8")
        found = self.collect()["totals"]
        self.assertEqual((found["failed"], found["refused"], found["held"]), (1, 0, 1))
        self.assertEqual(found["main_outcomes"]["held"], 0)
        self.assertEqual((found["calls"], found["subagent_calls"]), (4, 2))


class OnePromptTests(ReviewCase):
    def evidence_now(self) -> Dict[str, Any]:
        """The evidence of the subject, built IN this process (not through the command line), so a test can change the code it runs."""
        from modules.task import perfdata

        with mock.patch.dict(os.environ, {"COPILOT_HOME": self.env["COPILOT_HOME"]}):
            return perfdata.collect(self.root, SUBJECT)

    def by_prompt(self, evidence: Dict[str, Any]) -> Dict[int, float]:
        found: Dict[int, float] = {}
        for item in evidence["models"]:
            found[item["prompt"]] = found.get(item["prompt"], 0.0) + item["aiu"]
        return found

    def test_a_compaction_that_ends_just_before_the_next_prompt_belongs_to_the_prompt_it_happened_in(self) -> None:
        """Round 5: a half-second tolerance moved it to the next prompt, so the evidence and the report gave its Credits to two different prompts. The moment of a compaction in the evidence is
        when it is done (`compaction_complete`); here it ends 0.3 s before the next message (0.37 s in the real record of sample large)."""
        self.prompt(1, OPENING, sent="create")
        self.turn(2, NANO)
        self.event(5, "session.compaction_start", currentTokens=90000, tokenLimit=100000, trigger="threshold")
        self.event(6, "session.compaction_complete", success=True, preCompactionTokens=90000, postCompactionTokens=9000, summaryContent="<overview>x</overview>",
                   compactionTokensUsed={"model": "model-a", "copilotUsage": {"totalNanoAiu": NANO // 2}})
        self.prompt(6.3, "Go on.", sent="answer")
        self.turn(7, NANO)
        self.write()
        evidence = self.evidence_now()
        self.assertEqual([item["prompt"] for item in evidence["compactions"]], [1])
        found = self.by_prompt(evidence)
        for row in evidence["prompts"]:
            self.assertAlmostEqual(found.get(row["n"], 0.0), row["aiu"], places=6, msg=row["n"])
        self.assertEqual((evidence["totals"]["prompts"], evidence["totals"]["compacts"]), (2, 0))

    def test_what_a_hook_added_just_before_its_message_belongs_to_that_message(self) -> None:
        """The one thing the half second protects: `hook.end` `additionalContext` is written 0.2 s before the `user.message` of its prompt, and is that prompt's context."""
        self.prompt(1, OPENING, sent="create")
        self.turn(2, NANO)
        self.prompt(10, "Go on.", added="Task level: standard. Connections: ado.", sent="answer")
        self.turn(11, NANO)
        self.write()
        evidence = self.evidence_now()
        added = [item for item in evidence["context"] if item["kind"] == "harness" and "Connections: ado" in item["text"]]
        self.assertEqual([item["prompt"] for item in added], [2])


class WhyTheCreditsTests(ReviewCase):
    def priced(self, seconds: float, read: int, written: int) -> Dict[str, Any]:
        details = [{"tokenType": "cache_read", "tokenCount": read, "costPerBatch": 10 * NANO, "batchSize": 1_000_000},
                   {"tokenType": "cache_write", "tokenCount": written, "costPerBatch": 250 * NANO, "batchSize": 1_000_000}]
        total = (read * 10 + written * 250) * 1000
        return {"cacheReadTokens": read, "cacheWriteTokens": written, "cacheExpiresAt": zulu(self.at(seconds + 300)), "inputTokens": read + written, "copilotUsage": {"totalNanoAiu": total, "tokenDetails": details}}

    def test_the_overview_and_the_prompt_view_say_why_the_credits_were_spent(self) -> None:
        """The first answer of the page (re-reading, after an expired cache) was in the evidence and in none of the text the review agent reads."""
        self.prompt(1, OPENING, sent="create")
        self.turn(2, NANO, cache=self.priced(2, 0, 20_000))
        self.turn(5, NANO, [("a0", "ado --help", True, "usage", "")], said="Which ticket?", cache=self.priced(5, 20_000, 1_000))
        self.prompt(600, "Ticket 300104.", sent="answer")
        self.turn(601, NANO, [("a1", "ado item show 300104", True, "Ticket 300104", "")], cache=self.priced(601, 0, 21_000))  # the cache ran out: all of it written again
        self.write()
        evidence = self.collect()
        lines = self.overview["credits"]
        self.assertTrue(lines[0].endswith("Credits in all"), lines)
        by_cause = next(line for line in lines if line.startswith("by cause: "))
        self.assertIn("written again after the cache ran out", by_cause)
        self.assertIn("cache read", by_cause)
        self.assertTrue(any(line.startswith("re-reading in all") for line in lines))
        view = perfreview.notes(evidence, 2)
        self.assertTrue(view[1].startswith("Credits by cause: "), view[:2])
        self.assertIn("written again after the cache ran out", view[1])

    def test_a_record_with_no_price_says_so_and_gives_no_zero_causes(self) -> None:
        self.prompt(1, OPENING, sent="create")
        self.turn(2, NANO, cache={"copilotUsage": {}, "inputTokens": 1000})
        self.turn(5, NANO, [("a0", "ado --help", True, "usage", "")], cache={"copilotUsage": {}, "inputTokens": 1000})
        self.write()
        self.collect()
        self.assertEqual(self.overview["credits"], ["no price in the record: the Credits cannot be told by cause"])


class OverviewWordsTests(ReviewCase):
    def priced_task(self) -> None:
        details = lambda read, written: [{"tokenType": "cache_read", "tokenCount": read, "costPerBatch": 10 * NANO, "batchSize": 1_000_000},  # noqa: E731
                                          {"tokenType": "cache_write", "tokenCount": written, "costPerBatch": 250 * NANO, "batchSize": 1_000_000}]
        cache = lambda seconds, read, written: {"cacheReadTokens": read, "cacheWriteTokens": written, "cacheExpiresAt": zulu(self.at(seconds + 300)), "inputTokens": read + written,  # noqa: E731
                                                "copilotUsage": {"totalNanoAiu": (read * 10 + written * 250) * 1000, "tokenDetails": details(read, written)}}
        self.prompt(1, OPENING, sent="create")
        self.turn(2, NANO, cache=cache(2, 0, 20_000))
        self.turn(5, NANO, [("a0", "ado --help", True, "usage", "")], said="Which ticket?", cache=cache(5, 20_000, 3_000))
        self.prompt(600, "Ticket 300104.", sent="answer")
        self.turn(601, NANO, [("a1", "ado item show 300104", True, "Ticket 300104", "")], cache=cache(601, 0, 24_000))
        self.write()
        self.collect()

    def test_the_account_and_the_context_say_which_calls_and_which_sizes(self) -> None:
        self.priced_task()
        over = self.overview
        account, context = over["account"], over["context"]
        self.assertRegex(account, r"\d+ tool calls in the whole task \(\d+ finished by the main agent, \d+ by subagents\)")  # the three parts of the brackets add to the whole
        self.assertIn(", other ", account)  # the page's time card has an "other" part: the parts add to the work time
        self.assertIn("model calls of the main agent, prompt size first ", context[0])
        for word in ("first ", "largest ", "last "):
            self.assertIn(word, context[0])
        self.assertTrue(all(" tokens over the task (" in line and " in the middle call)" in line for line in context[1:] if "tokens over" in line or "tokens a call" in line) or len(context) == 1)

    def test_the_reread_line_names_its_parts_and_the_list_and_the_view_use_one_label(self) -> None:
        self.priced_task()
        lines = self.overview["credits"]
        self.assertTrue(any("= cache read + written again after the cache ran out + rewritten while the cache was alive" in line for line in lines), lines)
        listed = next(line for line in self.overview["prompts"] if line.startswith("P2 "))
        self.assertIn("tool calls", listed)

    def test_a_prompt_that_answers_is_labelled_so_in_the_list_as_in_its_own_view(self) -> None:
        self.priced_task()  # the agent asks "Which ticket?" and the person answers
        evidence = json.loads((self.root / ".workspace/sandbox/tasks/apr-subject" / perfreview.EVIDENCE).read_text(encoding="utf-8"))
        answering = [row for row in evidence["prompts"] if row.get("answers")]
        self.assertTrue(answering, "the task has a prompt that answers a question")
        for row in answering:
            listed = next(line for line in self.overview["prompts"] if line.startswith(f"P{row['n']} "))
            self.assertIn(" answer", listed)
            self.assertIn(" · answer", perfreview.prompt_head(row))

    def test_a_record_with_no_price_says_credits_unknown_in_the_account(self) -> None:
        self.prompt(1, OPENING, sent="create")
        self.turn(2, NANO, cache={"copilotUsage": {}, "inputTokens": 1000})
        self.turn(5, NANO, [("a0", "ado --help", True, "usage", "")], cache={"copilotUsage": {}, "inputTokens": 1000})
        self.write()
        self.collect()
        self.assertIn("Credits unknown (no price in the record)", self.overview["account"])
        self.assertNotIn(", -,", self.overview["account"])


class ColdCacheTests(ReviewCase):
    def test_a_cache_that_ran_out_is_a_fact_with_what_it_cost_more(self) -> None:
        """The person came back after the cache had run out: the first call read the whole context again. A fact names it with the wait and the extra over a warm call."""
        def cache(seconds: float, read: int) -> Dict[str, Any]:
            return {"cacheReadTokens": read, "cacheWriteTokens": 1000 - read, "cacheExpiresAt": zulu(self.at(seconds + 300))}
        self.prompt(1, OPENING, sent="create")
        self.turn(2, NANO, cache=cache(2, 0))
        self.turn(5, NANO, cache=cache(5, 900))
        self.turn(8, NANO, [("a0", "ado --help", True, "usage: ado item show <id>", "")], said="Which ticket?", cache=cache(8, 900))
        self.prompt(600, "Ticket 300104.", sent="answer")
        self.turn(601, 9 * NANO, [("a1", "ado item show 300104", True, "Ticket 300104", "")], cache=cache(601, 0))
        self.write()
        evidence = self.collect()
        cold = [item for item in evidence["facts"] if item["fact"] == "cold"]
        self.assertEqual(len(cold), 1, "the first call of a session is not cold, a warm one neither")
        self.assertEqual((cold[0]["prompt"], cold[0]["calls"], cold[0]["extra"]), (2, ["c2"], 8.0))
        self.assertEqual(cold[0]["model"], "m4")
        self.assertIn("1000", cold[0]["note"], "the tokens read again")
        self.assertIn("cold", next(item["why"] for item in evidence["worth"] if item["prompt"] == 2))
        self.assertFalse(evidence["totals"]["quiet"], "a cache that ran out is worth a look")
        path = self.root / ".workspace/sandbox/tasks/apr-subject" / perfreview.FINDINGS
        def check(verdict: str, calls: str) -> Dict[str, Any]:
            path.write_text(json.dumps({"summary": "The person came back after the cache ran out.", "segments": [{"id": "s1", "calls": calls, "verdict": verdict, "what": "Read the ticket."}],
                                        "findings": [{"segments": ["s1"], "owner": "harness", "confidence": "unsure", "title": "Asked late", "why": "It could have asked at the start."}]}), encoding="utf-8")
            return self.cli_json("task", "performance", "--check", "--task", "apr-subject")
        checked = check("cold", "c2..c2")
        self.assertTrue(checked["ok"], checked["problems"])
        self.assertEqual((checked["waste"]["aiu"], checked["waste"]["work_s"]), (8.0, 0.0), "only what the cache cost more, not the call's own work")
        self.assertFalse(check("cold", "c1..c1")["ok"], "a cold segment needs a call with a cold cache")


class ColdPriceTests(ReviewCase):
    def test_copilots_own_prices_give_what_the_wait_cost_and_an_owner_counts_once(self) -> None:
        """With `tokenDetails` the extra of a cold call is the tokens written to the cache times (write price - read price), not a guess from other calls.
        Two findings of one owner on a segment do not double its share."""
        def priced(seconds: float, read: int, written: int, nano: int) -> Dict[str, Any]:
            details = [{"tokenType": "cache_read", "tokenCount": read, "costPerBatch": 10 * NANO, "batchSize": 1_000_000},
                       {"tokenType": "cache_write", "tokenCount": written, "costPerBatch": 250 * NANO, "batchSize": 1_000_000}]
            return {"cacheReadTokens": read, "cacheWriteTokens": written, "cacheExpiresAt": zulu(self.at(seconds + 300)), "copilotUsage": {"totalNanoAiu": nano, "tokenDetails": details}}
        self.prompt(1, OPENING, sent="create")
        self.turn(2, NANO, cache=priced(2, 0, 1000, NANO))
        self.turn(5, NANO, [("a0", "ado --help", True, "usage: ado item show <id>", "")], said="Which ticket?", cache=priced(5, 1000, 0, NANO))
        self.prompt(600, "Ticket 300104.", sent="answer")
        self.turn(601, 30 * NANO, [("a1", "ado item show 300104", True, "Ticket 300104", "")], cache=priced(601, 0, 100_000, 30 * NANO))
        self.write()
        evidence = self.collect()
        cold = [item for item in evidence["facts"] if item["fact"] == "cold"]
        self.assertEqual([(item["calls"], item["extra"]) for item in cold], [(["c2"], 24.0)], "100000 tokens at 250 - 10 per million")
        path = self.root / ".workspace/sandbox/tasks/apr-subject" / perfreview.FINDINGS
        found = [{"segments": ["s1"], "owner": owner, "confidence": "unsure", "title": title, "why": "It could have asked at the start."}
                 for owner, title in (("harness", "Asked late"), ("harness", "Two stops"), ("model", "Went on without leave"))]
        path.write_text(json.dumps({"summary": "A cold cache.", "segments": [{"id": "s1", "calls": "c2..c2", "verdict": "cold", "what": "Read the ticket."}], "findings": found}), encoding="utf-8")
        checked = self.cli_json("task", "performance", "--check", "--task", "apr-subject")
        self.assertTrue(checked["ok"], checked["problems"])
        self.assertEqual({owner: item["aiu"] for owner, item in checked["waste"]["by_owner"].items()}, {"harness": 12.0, "model": 12.0})


class ContextTests(ReviewCase):
    def test_what_each_call_carried_is_split_by_part_and_priced_in_the_order_of_the_prompt(self) -> None:
        """The tools (`toolTokenCount`), the system prompt's parts (a checkpoint's `promptCacheBreakState`), what the harness added (its text) and the work (the rest).
        The cache holds the start of the prompt: the parts at its start cost the read price, the work at its end the input price."""
        per_token = lambda aiu: aiu * NANO * 1_000_000  # noqa: E731 - costPerBatch of a batch of a million
        usage = {"availableToolCount": 5, "toolTokenCount": 300, "copilotUsage": {"totalNanoAiu": 28 * NANO, "tokenDetails": [
            {"tokenType": "cache_read", "tokenCount": 800, "costPerBatch": per_token(0.01), "batchSize": 1_000_000},
            {"tokenType": "input", "tokenCount": 200, "costPerBatch": per_token(0.1), "batchSize": 1_000_000}]}}
        self.prompt(1, OPENING, added="rule " * 80, sent="create")  # 100 tokens the harness added, carried by both calls
        self.turn(2, 28 * NANO, [("a1", "ado item show 300104", True, "Ticket 300104", "")], cache=usage)
        self.turn(5, 28 * NANO, said="Done.", cache=usage)
        state = [{"conversation": "main", "models": {"model-a": {"model": "model-a", "tool_count": 5, "tool_tokens": 300,
                  "tools": [{"name": name} for name in ("bash", "view", "demo-search", "demo-read", "demo-write")],
                  "system_segments": [{"segment": "tool_instructions", "tokens": 200}, {"segment": "custom_instructions", "tokens": 100}]}}}]
        self.event(7, "session.usage_checkpoint", totalNanoAiu=self.spent, totalPremiumRequests=1, promptCacheBreakState=state)
        self.write()
        evidence = self.collect()
        shape = evidence["makeup"]
        self.assertEqual({(item["part"], item["owner"]): (item["per_call"], round(item["aiu"], 4)) for item in shape["parts"]},
                         {("tools", "platform"): (300, 6.0), ("instructions", "platform"): (200, 4.0), ("instructions", "harness"): (100, 2.0),
                          ("added", "harness"): (100, 2.0), ("skills", "harness"): (0, 0.0), ("work", "work"): (300, 42.0)})  # 100 read from the cache (1.0) and 200 plain input (20.0), twice
        self.assertEqual(shape["tools"]["groups"], {"demo": 3, "copilot": 2}, "an MCP server's tools are named <server>-<tool>")
        self.assertEqual([(item["fact"], item["prompt"]) for item in evidence["facts"]], [("context", 0)], "the task's, not a prompt's")
        self.assertTrue(evidence["totals"]["quiet"], "what the calls carried is a fact, not trouble")
        self.assertTrue(self.overview["context"][0].startswith("2 model calls of the main agent"))


class RollupTests(ReviewCase):
    def test_all_groups_what_keeps_coming_back_and_leaves_the_review_task_out(self) -> None:
        """`--all`: the free layer groups the facts of every task (not the review task itself); the reviewed layer sums the checked reviews by owner
        and groups their suggestions by whom they are for and the file."""
        self.a_task()
        self.collect()  # the review task apr-subject now `reviews` subject
        path = self.root / ".workspace/sandbox/tasks/apr-subject" / perfreview.FINDINGS
        path.write_text(json.dumps({
            "summary": "A made-up subcommand.", "segments": [{"id": "s1", "calls": "c1..c2", "verdict": "waste", "what": "Tried a subcommand that does not exist, twice."}],
            "findings": [{"segments": ["s1"], "owner": "harness", "confidence": "likely", "title": "The skill named no subcommand", "why": "Not in the context.", "evidence": ["c1"]},
                         {"segments": ["s1"], "owner": "model", "confidence": "unsure", "title": "Guessed", "why": "It assumed."}],
            "suggestions": [{"for": "harness", "what": "Name the subcommand in the skill.", "file": ".github/skills/demo/SKILL.md", "why": "Finding 1.", "priority": "high"},
                            {"for": "harness", "what": "Say it once more.", "file": ".github/skills/demo/SKILL.md", "why": "Finding 1.", "priority": "low"}]}), encoding="utf-8")
        found = self.cli_json("task", "performance", "--all")
        free, reviewed = found["free"], found["reviewed"]
        self.assertEqual((free["tasks"], free["no_record"]), (1, 0), json.dumps(free)[:600])
        self.assertEqual([(row["what"], row["times"]) for row in free["failed"]], [("bash: ado: invalid choice: '…'", 2)], "the same error, numbers and names taken out")
        self.assertEqual(len(free["refused"]), 1)
        self.assertIn("ado-curl", free["refused"][0]["what"], "a refusal by the system it was for")
        self.assertEqual(reviewed["reviews"], 1, json.dumps(reviewed)[:400])
        self.assertEqual(set(reviewed["waste_by_owner"]), {"harness", "model"})
        self.assertEqual({item["title"]: item["aiu"] for item in reviewed["findings"]}, {"The skill named no subcommand": 1.5, "Guessed": 1.5}, "c1..c2 is 3 Credits, split")
        self.assertEqual([(row["file"], row["times"], row["tasks"], row["priority"]) for row in reviewed["suggestions"]], [(".github/skills/demo/SKILL.md", 2, 1, "high")])


    def test_all_counts_every_stop_by_kind_and_shows_them_first_at_a_terminal(self) -> None:
        """`--all` stops: a card held for the person, a question by ask_user, a turn that ended on a question and the person's answer, next to the failures, refusals,
        retries, compactions and the person stepping in of the usual task; every kind has a row, zeros kept, and a person at a terminal sees the table first."""
        self.prompt(1, "Deploy the view to DEV.", sent="create")
        self.turn(2, NANO, [("h1", "rm -r old", False, "Denied by preToolUse hook: waits for the user", "denied")])
        self.hooks.append({"event": "PreToolUse", "at": self.at(2.7).isoformat(), "tool_name": "Bash", "decision": "deny", "kind": "terminal-approval", "by": ["gate"]})
        self.turn(5, NANO, [("q1", "Which database on DEV?", True, "the first one", "")], tool="ask_user")
        self.turn(8, NANO, said="The view is ready. Shall I deploy it to DEV now?")
        self.checkpoint(9)
        self.prompt(20, "Yes, deploy it.", sent="answer")
        self.turn(21, NANO, [("d1", "sqlcmd -i view.sql", True, "done", "")], said="Deployed.")
        self.checkpoint(23)
        self.write()
        found = self.cli_json("task", "performance", "--all")["free"]
        stops = {row["kind"]: row for row in found["stops"]}
        self.assertEqual([row["kind"] for row in found["stops"]], list(perfroll.STOPS), "one row per kind, in a fixed order")
        self.assertEqual({kind: row["times"] for kind, row in stops.items()},
                         {"failed": 0, "refused": 0, "held": 1, "asked": 1, "stopped": 1, "retry": 0, "compaction": 0, "intervention": 0}, json.dumps(found["stops"])[:600])
        self.assertIn("c1 bash: waits for the user", stops["held"]["example"], "the call by its id in the evidence")
        self.assertIn("Which database", stops["asked"]["example"])
        self.assertIn("Yes, deploy it.", stops["stopped"]["example"], "the person's answer to the question the turn ended on")
        self.assertEqual(stops["failed"]["example"], "", "a zero has no example")
        shown = perfroll.text({"days": None, "free": found, "reviewed": {}})
        table = shown.split("\n\n")[1].splitlines()
        self.assertTrue(shown.startswith("Stops across 1 tasks"), shown[:200])
        self.assertEqual(len(table), 1 + len(perfroll.STOPS), "a header and a row a kind: one photo")
        self.assertTrue(table[3].startswith("held ") and " 1 " in table[3], table[3])
        self.assertNotIn("'stops'", shown, "the table is not printed twice")
        self.assertEqual(perfroll.text({"x": 1}).strip(), render.render({"x": 1}).strip(), "any other result: the usual text")

    def test_all_counts_the_failures_retries_compaction_and_intervention_of_a_task(self) -> None:
        self.a_task()
        stops = {row["kind"]: row["times"] for row in self.cli_json("task", "performance", "--all")["free"]["stops"]}
        self.assertEqual(stops, {"failed": 2, "refused": 1, "held": 0, "asked": 0, "stopped": 0, "retry": 1, "compaction": 1, "intervention": 1})


class PageTests(ReviewCase):
    def test_the_report_page_shows_the_free_accounts_before_any_review(self) -> None:
        from modules.task import taskhtml

        self.a_task()
        with mock.patch.dict(os.environ, {"COPILOT_HOME": self.env["COPILOT_HOME"]}):
            summary = perfreview.summary_view(self.root, SUBJECT)
            data = perfreview.page_data(self.root, SUBJECT)
        self.assertIsNone(summary["review"])
        self.assertTrue(summary["live"], "no review: the task's own record, read now")
        self.assertAlmostEqual(summary["totals"]["aiu"], self.spent / NANO, places=3)
        self.assertNotIn("dear", summary, "the dearest prompt is the report's own")
        self.assertGreater(summary["read_tokens"], 0, "the start dialog says how much the review will read")
        self.assertEqual([row["origin"] for row in data["evidence"]["prompts"]], ["create", "harness", "person", "relay"])
        self.assertTrue(all(row["notes"] for row in data["evidence"]["prompts"]), "each prompt's notes are on the page")
        self.assertIn("c3", data["evidence"]["detail"], "a call a fact names is there in full")
        info = {"name": "subject", "task": SUBJECT, "kind": "dev", "tier": "", "status": "open", "source": "copilot-events", "span": {"from": "", "to": ""}, "as_of": "",
                "prompts": [], "findings": [], "totals": {"active_s": 0, "waiting_s": 0, "model_s": None, "prompts": 0, "aiu": None, "premium_requests": None, "reviews": 0, "review_fails": 0}, "perf": summary}
        self.assertIn("const PERF", taskhtml.task_page(info))
        page = taskhtml.perf_page(data)
        self.assertIn(".pf-prow", page)
        self.assertIn("Comment on ticket 300104.", page)

    def test_the_report_and_the_review_count_the_same_credits(self) -> None:
        """One rule (copilot_events CREDITS): the task report and the review give the task the same credits, and the review's prompts add up to the report's."""
        from modules.task import taskinsight

        self.a_task()
        with mock.patch.dict(os.environ, {"COPILOT_HOME": self.env["COPILOT_HOME"]}):
            report = taskinsight.of_task(self.root, SUBJECT, use_events=True)
            evidence = perfreview.perfdata.collect(self.root, SUBJECT)
        self.assertAlmostEqual(report["totals"]["aiu"], self.spent / NANO, places=2)
        self.assertAlmostEqual(evidence["totals"]["aiu"], report["totals"]["aiu"], places=2)
        self.assertAlmostEqual(sum(item["aiu"] for item in report["prompts"]), sum(item["aiu"] for item in evidence["prompts"]), places=2)

    def test_the_review_page_carries_the_findings_and_their_cost(self) -> None:
        self.a_task()
        self.collect()
        (self.root / ".workspace/sandbox/tasks/apr-subject" / perfreview.FINDINGS).write_text(json.dumps({
            "summary": "Guessed a subcommand.", "segments": [{"id": "s1", "calls": "c1..c2", "verdict": "waste", "what": "Guessed."}],
            "findings": [{"segments": ["s1"], "owner": "model", "confidence": "likely", "title": "Guessed", "why": "It assumed.", "evidence": ["c1", "t1"], "chain": {"thought": "t1", "action": "c1"}}],
            "suggestions": [{"for": "harness", "what": "Name the subcommands.", "priority": "high"}]}), encoding="utf-8")
        data = perfreview.page_data(self.root, SUBJECT)
        self.assertFalse(data["live"], "the review's EVIDENCE.json: its ids are what the findings cite")
        self.assertEqual(data["review"]["waste"]["by_owner"]["model"]["aiu"], 3.0)
        self.assertEqual(data["evidence"]["segments"]["s1"]["prompt"], 1)
        self.assertIn("t1", data["evidence"]["detail"])
        summary = perfreview.summary_view(self.root, SUBJECT)
        self.assertEqual(summary["review"]["findings"]["summary"], "Guessed a subcommand.")
