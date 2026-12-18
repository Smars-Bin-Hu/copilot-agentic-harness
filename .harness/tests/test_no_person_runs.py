"""1.9.4 step 5: no text that reaches the agent tells it to have the person run a command in a terminal.

Two outcomes only: the call is refused (with the reason and what the agent can do instead), or the person decides on the board (the text names the button, and the agent asks for nothing). The test walks every message,
English and Chinese, and fails on a phrase that sends the person to a terminal, except the keys of an explicit table: text a person reads for a command they ran themselves, the agent's own `handoff run`, and the keys
that other steps of 1.9.4 own (printed as "left for step N", they do not fail here)."""

from __future__ import annotations

import json
import os
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

import support  # noqa: F401 - the engine on sys.path
from core import messages, personcmds
from modules.gate import builtin, harnesscmd, rules

ENGINE = Path(support.__file__).resolve().parents[1] / "engine"
GATE_JSON = Path(support.__file__).resolve().parents[1] / "policies" / "gate.json"

PHRASES_EN = (
    "own terminal", "the user run", "user runs", "ask the user to run", "ask the person to run", "tell the person to run", "approve-command", "approve-action", "handoff run", "in a terminal", "doctor --accept", "admin on",
    "person must run", "the person runs", "run this yourself", "only the user can run", "colleagues to run"
)
PHRASES_ZH = (
    "自己的终端", "请用户运行", "由用户运行", "让用户运行", "告诉用户运行", "请你自己运行", "需要你运行", "只有用户能运行", "只有用户能加", "通知同事运行", "approve-command", "approve-action", "handoff run", "doctor --accept", "admin on",
)
# The same idea as patterns (1.9.4 review, blocker 5): a request to a person to run something, however it is put. `not` and `不要` in front (`Do not tell the user to run a command`) is the opposite and is no hit.
PATTERNS_EN = (
    re.compile(r"(?<!not )\b(?:tell|ask|have|let|get) (?:the )?(?:user|person) to [^.;]{0,60}\b(?:run|execute|open a terminal|switch|commit|pull)\b", re.IGNORECASE),
    re.compile(r"\b(?:the )?(?:user|person) (?:must|should|needs to|has to|can) (?:run|execute)\b", re.IGNORECASE),
)
PATTERNS_ZH = (
    re.compile(r"(?<!不要)(?:请|让|告诉)用户[^。；，（）\n]{0,30}(?:运行(?!处)|执行|git pull|切回|提交)"),
    re.compile(r"用户(?:必须|需要|得)(?:运行|执行)"),
)

MAINTAINER = "output of `harness company pack` for the person who made the package: they tell their colleagues"
PERSON_RAN = "a person reads it for a command they ran themselves, or on a page they use"
HANDOFF = "the agent runs `task handoff run` itself: it marks the task as waiting for the person's run in their environment, no terminal of the person is involved"
OWN_TERMINAL = "says where a network drive is connected; what the person does is on the Connections page"
DOCTOR = "output of `harness doctor` for the person who ran it"

# key -> reason (the text may keep the phrase)
EXCEPTIONS = {
    "board.subtitle": PERSON_RAN, "board.empty.disk": PERSON_RAN, "board.copy.manual": PERSON_RAN, "board.copy.hint": PERSON_RAN,
    "approval.no_input": "answers the person at the board's Terminal window, which has no keyboard",
    "serve.action.off": PERSON_RAN,
    "doctor.hook.timeouts_ack": DOCTOR, "doctor.hook.cannot_write": DOCTOR, "doctor.extension.missing": DOCTOR, "doctor.extension.changed": DOCTOR,
    "doctor.integrity.none": DOCTOR, "doctor.integrity.broken": DOCTOR, "doctor.integrity.changed": DOCTOR, "doctor.integrity.cannot_write": DOCTOR,
    "company.pack.done": MAINTAINER,
    "promote.selftest.none": HANDOFF, "promote.selftest.old": HANDOFF,
    "drives.now.hostfail.both": OWN_TERMINAL, "drives.now.away.both": OWN_TERMINAL, "drives.now.wait.both": OWN_TERMINAL, "drives.now.press.both": OWN_TERMINAL, "drives.now.nosignin.both": OWN_TERMINAL,
    "review.runs_missing": HANDOFF, "review.runs_marked": HANDOFF, "task.handoff.cleared.run": HANDOFF, "fetch.manual.next": HANDOFF, "promote.nothing.manual": HANDOFF,
}
# key -> step that owns it (listed, not failed)
OTHER_STEPS = {"gate.git.never": 2, "gate.git.needs_approval": 3, "gate.external.outbox": 6}

# every command the person-only rule names, as the words after `harness`
PERSON_COMMANDS = (
    "task approve-plan", "task confirm-req", "task approve-promote", "task recover", "task review extend", "task review waive", "task review dismiss", "task review set", "task test runner", "task allow",
    "task pause", "task resume", "task offwork", "task onwork", "task autorun on", "task board", "approve-command", "approve-action", "skill pin", "skill unpin", "skill settle", "skill settle t s --general foo", "admin on", "doctor --accept", "doctor --accept-hooks",
)
# commands with no board button: the person decides, nothing is asked
NO_BUTTON = {"task board", "approve-command", "admin on", "doctor --accept-hooks", "skill pin", "skill unpin", "skill settle", "skill settle t s --general foo"}


def load(lang: str) -> dict:
    return json.loads((ENGINE / "core" / f"messages.{lang}.json").read_text(encoding="utf-8"))


def person_rule() -> dict:
    for rule in json.loads(GATE_JSON.read_text(encoding="utf-8"))["terminal"]["deny"]:
        if isinstance(rule["why"], dict) and rule["why"]["en"].startswith(personcmds.PERSON_WHY[0]):
            return rule
    raise AssertionError("the person-only rule is not in gate.json")


class MessagesTests(unittest.TestCase):
    def test_no_message_sends_the_person_to_a_terminal(self) -> None:
        bad = []
        left = []
        for lang, phrases, patterns in (("en", PHRASES_EN, PATTERNS_EN), ("zh", PHRASES_ZH, PATTERNS_ZH)):
            for key, text in load(lang).items():
                hits = [p for p in phrases if p in str(text).lower()] + [found.group(0) for regex in patterns for found in [regex.search(str(text))] if found]
                if not hits:
                    continue
                if key in OTHER_STEPS:
                    left.append(f"left for step {OTHER_STEPS[key]}: {lang} {key} {hits}")
                elif key not in EXCEPTIONS:
                    bad.append(f"{lang} {key}: {hits}")
        for line in sorted(set(left)):
            print(line)
        self.assertEqual(bad, [], "these texts send the person to a terminal; decide them on the board or refuse, or add the key to EXCEPTIONS with a reason")

    def test_every_exception_still_has_a_hit(self) -> None:
        """A row of the table that no longer matches is deleted, so the table stays small."""
        texts: dict = {}
        for lang in ("en", "zh"):
            for key, text in load(lang).items():
                texts[key] = texts.get(key, "") + " " + str(text).lower()
        every = PHRASES_EN + PHRASES_ZH
        stale = [key for key in list(EXCEPTIONS) + list(OTHER_STEPS) if not any(p in texts.get(key, "") for p in every) and not any(regex.search(texts.get(key, "")) for regex in PATTERNS_EN + PATTERNS_ZH)]
        # a step's key may be done by then: it only has to exist
        self.assertEqual([key for key in stale if key in EXCEPTIONS], [])
        self.assertTrue(all(key in texts for key in OTHER_STEPS))

    def test_zh_has_the_keys_of_en(self) -> None:
        self.assertEqual(sorted(set(load("en")) ^ set(load("zh"))), [])


class PersonCommandTests(unittest.TestCase):
    def test_every_person_only_command_has_a_row(self) -> None:
        regex = re.compile(person_rule()["pattern"], re.IGNORECASE)
        for name in PERSON_COMMANDS:
            line = f"harness {name}"
            self.assertTrue(regex.search(line), f"the rule of gate.json does not match: {line}")
            found = personcmds.find(name)
            self.assertIsNotNone(found, f"no row in personcmds.PERSON_ONLY for {name}")
            self.assertEqual(found[1] is None, name in NO_BUTTON, name)

    def test_skill_intake_stays_open_to_the_agent_but_pins_and_settles_do_not(self) -> None:
        regex = re.compile(person_rule()["pattern"], re.IGNORECASE)
        self.assertIsNone(regex.search("harness skill intake /abs/folder"))
        self.assertIsNone(regex.search("harness skill list"))
        for line in ("python3 .harness/engine/cli.py skill settle t s p1 theirs", "harness skill pin foo", "harness skill unpin foo", "harness skill settle t s --general foo"):
            self.assertTrue(regex.search(line), line)

    def test_every_row_is_in_the_rule_and_its_button_exists(self) -> None:
        regex = re.compile(person_rule()["pattern"], re.IGNORECASE)
        for name, _pattern, key, _where in personcmds.PERSON_ONLY:
            self.assertTrue(regex.search(f"harness {name}"), name)
            if key:
                for lang in ("en", "zh"):
                    self.assertIn(key, load(lang), f"{name}: the button text {key} is not a message")

    def test_the_builtin_copy_says_what_gate_json_says(self) -> None:
        mine = person_rule()
        built = [r for r in builtin.policy()["terminal"]["deny"] if isinstance(r["why"], dict) and r["why"]["en"].startswith(personcmds.PERSON_WHY[0])]
        self.assertEqual(len(built), 1)
        self.assertEqual(built[0]["why"], mine["why"])

    def test_a_refusal_names_the_button_and_never_a_terminal(self) -> None:
        rule = person_rule()
        compiled = SimpleNamespace(deny=[(re.compile(rule["pattern"], re.IGNORECASE), rule["why"]["en"])])
        before = os.environ.get("HARNESS_LANGUAGE")
        self.addCleanup(self._restore, before)
        for lang in ("en", "zh"):
            os.environ["HARNESS_LANGUAGE"] = lang
            messages.reset()
            for name in PERSON_COMMANDS:
                said = harnesscmd.check(f"harness {name}", compiled)
                self.assertIsNotNone(said, name)
                self.assertNotIn("own terminal", said.lower(), said)
                self.assertNotIn("自己的终端", said, said)
                found = personcmds.find(name)
                if found[1]:
                    self.assertTrue("board" in said.lower() or "看板" in said, name)  # the board decides it; no button name is given to the agent

    @staticmethod
    def _restore(before) -> None:
        if before is None:
            os.environ.pop("HARNESS_LANGUAGE", None)
        else:
            os.environ["HARNESS_LANGUAGE"] = before
        messages.reset()

    def test_a_refusal_of_another_kind_asks_for_nothing_in_a_terminal(self) -> None:
        os.environ["HARNESS_LANGUAGE"] = "en"
        messages.reset()
        self.addCleanup(self._restore, "zh")
        said = rules.terminal_denied("it runs with administrator rights", "sudo ls")
        self.assertNotIn("the user runs it", said)
        self.assertIn("say in your reply", said)


if __name__ == "__main__":
    unittest.main()
