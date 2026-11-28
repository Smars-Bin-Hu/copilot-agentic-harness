"""Values worked out once in the judgment of a tool call (`core/once.py`, hook concurrency step 37).

The gate asked for the folder of the company's knowledge base, the target policy and the resolved root many times in one judgment. Inside `once.judgment()` each is worked out once; outside it every time.
What must hold: no value lives past its judgment (a change between two tool calls is seen), a caller that changes what it got changes nothing for the next caller, threads do not share values, a value that
raised is not kept, and only tool calls get the scope (a prompt or a session start may install tool packs while it runs).
"""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from support import make_root, payload, pre_tool

import hook
from core import config, once, targets
from core.paths import policies_dir


class ScopeTests(unittest.TestCase):
    def test_outside_a_judgment_a_value_is_worked_out_every_time(self) -> None:
        made = []
        for _ in range(3):
            once.value("k", lambda: made.append(1) or len(made))
        self.assertEqual(len(made), 3)
        self.assertFalse(once.active())

    def test_inside_a_judgment_once_and_forgotten_at_its_end(self) -> None:
        made = []
        with once.judgment():
            self.assertTrue(once.active())
            first = [once.value("k", lambda: made.append(1) or len(made)) for _ in range(3)]
            with once.judgment():  # nested: the outer values are kept
                first.append(once.value("k", lambda: made.append(1) or len(made)))
        self.assertEqual((first, len(made)), ([1, 1, 1, 1], 1))
        self.assertFalse(once.active())
        with once.judgment():
            self.assertEqual(once.value("k", lambda: made.append(1) or len(made)), 2)

    def test_a_value_that_raised_is_not_kept(self) -> None:
        calls = []

        def make():
            calls.append(1)
            if len(calls) == 1:
                raise OSError("not now")
            return "ok"

        with once.judgment():
            with self.assertRaises(OSError):
                once.value("k", make)
            self.assertEqual(once.value("k", make), "ok")

    def test_threads_do_not_share_values(self) -> None:
        seen = {}
        ready = threading.Barrier(2)

        def run(name: str) -> None:
            with once.judgment():
                once.value("k", lambda: name)
                ready.wait(timeout=5)
                seen[name] = once.value("k", lambda: "late")

        threads = [threading.Thread(target=run, args=(n,)) for n in ("a", "b")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        self.assertEqual(seen, {"a": "a", "b": "b"})


class PolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        make_root(self.root)

    def test_a_caller_that_changes_the_policy_it_got_does_not_change_it_for_the_next(self) -> None:
        with once.judgment():
            first = config.load_policy(self.root, "gate")
            first["planted"] = True
            again = config.load_policy(self.root, "gate")
        self.assertNotIn("planted", again)

    def test_the_policy_is_read_once_in_a_judgment_and_again_in_the_next(self) -> None:
        path = policies_dir(self.root) / "observe.override.json"
        with mock.patch.object(config, "read_json", wraps=config.read_json) as reads:
            with once.judgment():
                for _ in range(5):
                    config.load_policy(self.root, "observe")
            inside = reads.call_count
            path.write_text(json.dumps({"planted_between_calls": 1}), encoding="utf-8")
            with once.judgment():
                self.assertEqual(config.load_policy(self.root, "observe").get("planted_between_calls"), 1)
        self.assertLessEqual(inside, 2)  # the policy and its override, once

    def test_knowledge_bases_are_listed_once_and_each_caller_gets_its_own_list(self) -> None:
        with mock.patch.object(targets, "_registered", wraps=targets._registered) as listed:
            with once.judgment():
                first = targets.knowledge_bases(self.root)
                first.append(("planted", Path("/nowhere")))
                again = targets.knowledge_bases(self.root)
                for _ in range(5):
                    targets.company_folder(self.root)
        self.assertEqual(listed.call_count, 1)
        self.assertNotIn("planted", [name for name, _ in again])

    def test_a_company_folder_made_between_two_judgments_is_seen(self) -> None:
        with once.judgment():
            self.assertIsNone(targets.company_folder(self.root))
        (self.root / targets.KB_DIR / targets.COMPANY_DIR).mkdir(parents=True)
        with once.judgment():
            self.assertEqual(targets.company_folder(self.root), self.root / targets.KB_DIR / targets.COMPANY_DIR)


class HookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        make_root(self.root)

    def scoped(self, raw: str) -> bool:
        seen = []
        real = hook.process

        def spy(*args, **kwargs):
            seen.append(once.active())
            return real(*args, **kwargs)

        with mock.patch.object(hook, "process", spy):
            hook.answer(raw, self.root)
        self.assertEqual(len(seen), 1)
        return seen[0]

    def test_a_tool_call_is_judged_in_one_scope_and_a_prompt_is_not(self) -> None:
        self.assertTrue(self.scoped(json.dumps(pre_tool("s-once", "view", {"path": "README.md"}))))
        self.assertFalse(self.scoped(json.dumps(payload("UserPromptSubmit", "s-once", prompt="hello"))))
        self.assertFalse(self.scoped(json.dumps(payload("SessionStart", "s-once"))))
        self.assertFalse(once.active())


if __name__ == "__main__":
    unittest.main()
