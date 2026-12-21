"""1.9.3: who said a prompt of a chat. The one table (`modules/task/promptsource.py`) is walked: every key a Stop hook blocks with and every text the board sends, in English and in Chinese, comes back with
its source; a person's own words come back as the person's; and the answers of the Live feed and the list of rounds carry the field."""

from __future__ import annotations

import re
import time
import unittest
from pathlib import Path
from typing import Any, Dict

import support  # noqa: F401  (puts the engine on sys.path)
from core import messages
from modules.task import chatlive, chatnew, chatrounds, chatsend, promptsource, superdirect

TASK_DIR = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task"
HANDLER = (TASK_DIR / "handler.py").read_text(encoding="utf-8")


def spoken(language: str, key: str) -> str:
    """The text of a message as the engine makes it (`messages.text`), with a sample for each placeholder, in the language."""
    template = messages.table(language).get(key) or messages.table("en")[key]
    values: Dict[str, Any] = {name: "sample-" + name for name in re.findall(r"\{([A-Za-z0-9_]+)\}", template)}
    messages._LANGUAGE = language  # noqa: SLF001 - the language of this process, as the hook or the board has it
    try:
        return messages.text(key, **values)
    finally:
        messages.reset()


class TableTests(unittest.TestCase):
    def tearDown(self) -> None:
        messages.reset()

    def test_every_block_of_the_stop_hook_is_in_the_table(self) -> None:
        blocks = re.findall(r"Decision\(block=True, reason=([^\n]*)", HANDLER)
        self.assertEqual(len(blocks), 9, "a new `block=True` in handler.py: register its key in promptsource.MESSAGE_KEYS and count it here")
        named = {key for line in blocks for key in re.findall(r'say\("([a-z0-9_.]+)"', line)} | set(re.findall(r'say\("(task\.done\.[a-z]+)"', HANDLER))
        named.add("ticket.notes.head")  # the note owed on a linked item is `ticketnotes.reminder`'s text
        named.add("autorun.push")  # the autorun block is `autorun.on_stop`'s text: `say("autorun.push") + the next step`
        named |= set(re.findall(r'watched_news\(ctx, data, "stop", "([a-z.]+)", "([a-z.]+)"\)', HANDLER)[0])  # the watched-job block is `watched_news`'s text: the note, or the second one when no job of it ended
        self.assertGreaterEqual(len(named), 8)
        for key in sorted(named):
            self.assertIn(key, promptsource.MESSAGE_KEYS, key)
            self.assertEqual(promptsource.MESSAGE_KEYS[key]["source"], promptsource.BOARD, key)

    def test_every_text_of_the_table_comes_back_with_its_source_in_both_languages(self) -> None:
        for language in ("en", "zh"):
            seen = 0
            for key, template, source in promptsource.templates(language):
                if key in promptsource.FIXED:
                    text = promptsource.FIXED[key]["text"] if "{" not in promptsource.FIXED[key]["text"] else re.sub(r"\{[a-z]+\}", "sample", promptsource.FIXED[key]["text"])
                elif promptsource.MESSAGE_KEYS[key].get("quoted"):
                    full = spoken(language, key)
                    found = re.search(r"[\"“「]([^\"”」]*sample-package[^\"”」]*)[\"”」]", full)
                    self.assertTrue(found, (language, key, full))
                    text = found.group(1)
                else:
                    text = spoken(language, key)
                self.assertEqual(promptsource.source_of(text), source, (language, key, text[:80]))
                self.assertEqual(promptsource.source_of("[ZH] " + text), source, (language, key, "with the reply mark"))
                if not promptsource.FIXED.get(key, {}).get("exact"):
                    self.assertEqual(promptsource.source_of(text + "\nsomething else a block joins"), source, (language, key, "joined"))
                head = text[:60]  # a head of the list of rounds, cut where it was cut (a text this short is not cut)
                self.assertEqual(promptsource.source_of(head, cut=len(text) > 60), source, (language, key, "cut head"))
                seen += 1
            self.assertGreaterEqual(seen, len(promptsource.MESSAGE_KEYS) + len(promptsource.FIXED) - 2)

    def test_the_two_languages_of_every_key_are_matched_in_the_other_too(self) -> None:
        # a chat can hold texts of both languages (the language changed): every key has both tables' text in the matcher
        for key in promptsource.MESSAGE_KEYS:
            if promptsource.MESSAGE_KEYS[key].get("quoted"):
                continue
            for language in ("en", "zh"):
                self.assertIn(key, messages.table(language), (key, language))

    def test_the_hook_blocks_as_the_hook_writes_them(self) -> None:
        # the code that writes them, not a copy: the reminder of a delivered task, the wait reminder, a joined block
        from modules.task import handler

        self.addCleanup(messages.reset)  # the language set here is not left for the tests after it
        for language in ("en", "zh"):
            messages.reset()
            messages._LANGUAGE = language  # noqa: SLF001
            first = handler.say("task.redeliver", task="t", name="n")
            second = handler.say("review.stop", task="t", next="Run the checks.")
            self.assertEqual(promptsource.source_of(first), promptsource.BOARD, language)
            self.assertEqual(promptsource.source_of(second), promptsource.BOARD, language)
            self.assertEqual(promptsource.source_of(second + "\n" + first), promptsource.BOARD, language)

    def test_what_chatsend_and_the_first_messages_make_is_the_board_s_but_new_task_and_go_on_are_the_person_s(self) -> None:
        for why in chatsend.GO:
            self.assertEqual(promptsource.source_of(chatsend.template(why)), promptsource.BOARD, why)
            self.assertEqual(promptsource.source_of(chatsend.compose(chatsend.template(why), "zh", ["a note of the person"])), promptsource.BOARD, why)
        self.assertEqual(promptsource.source_of(chatsend.COMPACT_TEXT), promptsource.BOARD)
        for plan in ({"source": "", "name": "n", "kind": "dev", "text": "look at x", "lang": "en"}, {"source": "other", "name": "n", "kind": "rca", "text": "", "lang": "zh", "then": True, "skill": "harness-x"}):
            self.assertEqual(promptsource.source_of(chatnew.first_message(plan)), promptsource.PERSON)  # 1.9.9: New task is the person's
        for language in ("en", "zh"):
            for reopen, after in ((False, False), (True, False), (False, True)):
                for text in ("", "my own words"):
                    made = superdirect.first_message(None, "a-task", language, text, reopen, after)
                    want = promptsource.PERSON if not (reopen or after) else promptsource.BOARD  # 1.9.9: "Go on in a new chat" is the person's
                    self.assertEqual(promptsource.source_of(made), want, (language, reopen, after, text))
                    moved = superdirect.first_message(None, "a-task", language, text, brief=True)  # the board moved the task to a new chat by itself
                    self.assertEqual(promptsource.source_of(made if reopen or after else moved), promptsource.BOARD, (language, text))

    # Marks of the board that are not the board's own prompt: the person's words go after them (`/harness-ask` of the super view's question to a task), or the text is the super agent's own chat (`/harness-super`, its digest and the person's request).
    NOT_PROMPTS = {"/harness-ask", "/harness-super"}

    def test_every_skill_command_the_board_sends_on_its_own_is_the_board_s(self) -> None:
        """1.9.3 (D1): the Start order of autorun, `/harness-autorun`, showed in Earlier rounds as the person's: no entry. Walked here: the Start order and the compact mark as the code that sends them has them, and every `"/harness-..."` text in the
        engine's source files is either in the table or one of the marks that carry the person's words (`NOT_PROMPTS`), so a new command the board sends without an entry fails here."""
        from modules.task import autorun_start

        self.assertEqual(promptsource.FIXED["autorun.start"]["text"], autorun_start.START_TEXT)
        for text in (autorun_start.START_TEXT, chatsend.COMPACT_TEXT, "  " + autorun_start.START_TEXT + "\n"):
            self.assertEqual(promptsource.source_of(text), promptsource.BOARD, text)
        for text in ("/harness-autorun please", "/harness-autorun-x", "my /harness-autorun"):  # only the command alone: anything more is somebody's own words
            self.assertEqual(promptsource.source_of(text), promptsource.PERSON, text)
        engine = TASK_DIR.parents[1]
        known = {meta["text"] for meta in promptsource.FIXED.values()}
        found = set()
        for path in list(engine.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            found.update(re.findall(r'["\'](/harness-[a-z][a-z-]*)["\']', path.read_text(encoding="utf-8")))
        self.assertIn("/harness-autorun", found)  # the walk sees the one that was missing
        self.assertEqual(sorted(found - known - self.NOT_PROMPTS), [], "a skill command the engine sends: add it to promptsource.FIXED (source board), or to NOT_PROMPTS here if it carries the person's words")

    def test_a_person_s_ordinary_prompt_is_the_person_s(self) -> None:
        for text in ("", "   ", "fix the failing load", "Go on", "Please go on with the plan", "Independent checks are important to me", "Approved", "Please check the review package",
                     "Task folder", "run /compact for me", "/compact now", "[ZH] 请继续", "Autorun is great", "Plan approved (PLAN.md).", "This task is made by me",
                     "继续做下一步", "x" * 200000):
            self.assertEqual(promptsource.source_of(text), promptsource.PERSON, text[:40])
        for bad in (None, 5, b"x", ["a"]):
            self.assertEqual(promptsource.source_of(bad), promptsource.PERSON)

    def test_a_huge_text_is_looked_at_in_bounds(self) -> None:
        start = time.time()
        for _ in range(30):
            promptsource.source_of(("Independent checks are on for task " + "a b " * 100000))
            promptsource.source_of("a " * 500000)
        self.assertLess(time.time() - start, 5)

    def test_the_agent_s_calls_to_subagents_are_the_agent_s(self) -> None:
        for text in ("Check the review package .workspace/sandbox/tasks/t/REVIEW/round-1",
                     "You are doing one step of the task warehouse-load-slow (kind: RCA). Task folder: /repo/.workspace/tasks/warehouse-load-slow/ (relative to the repository root /repo).\n\nStep line",
                     "Task folder: /repo/t (session id abc). Read TASK.md first. Step from TODO.md: do it"):
            self.assertEqual(promptsource.source_of(text), promptsource.AGENT, text[:50])
        self.assertEqual(promptsource.of_turn({"sub": {"parent": "p", "call": "c"}}, "whatever the call said"), promptsource.AGENT)
        self.assertEqual(promptsource.of_turn({"sub": None}, "fix it"), promptsource.PERSON)


class AnswersTests(unittest.TestCase):
    def turn(self, text: str, **more: Any) -> Dict[str, Any]:
        return dict({"id": "t1", "message": {"origin": {"kind": "user"}, "text": text}}, **more)

    def test_the_live_feed_item_says_its_source(self) -> None:
        for text, want in (("fix the failing load", "person"), (spoken("en", "review.stop"), "board"), (spoken("zh", "task.relay.reminder"), "board"), (spoken("en", "task.relay.update"), "board"), (spoken("zh", "task.relay.update"), "board"), ("/compact", "board"),
                           ("Check the review package .workspace/x/REVIEW/round-2", "agent")):
            item = chatlive.said_item(self.turn(text))
            self.assertEqual(item["source"], want, text[:40])
        self.assertEqual(chatlive.said_item(self.turn("anything", sub={"parent": "p", "call": "c"}))["source"], "agent")

    def test_a_round_of_the_list_and_a_whole_round_say_their_source(self) -> None:
        head = chatrounds.head_of(spoken("en", "task.done.commit") * 3)
        self.assertTrue(head.endswith("…"))
        root = Path("/nonexistent")  # no record of sends: the text alone says it
        faces = lambda rows, key="head": [row["source"] for row in chatrounds._faces(root, "t", rows, key)]  # noqa: E731, SLF001
        self.assertEqual(faces([{"head": head}, {"head": chatrounds.head_of("please look at the load")}]), ["board", "person"])
        self.assertEqual(faces([{"at": "2026-12-04T10:00:00.000Z", "prompt": spoken("zh", "autorun.relay.text")}, {"prompt": "hello"}], "prompt"), ["board", "person"])


if __name__ == "__main__":
    unittest.main()
