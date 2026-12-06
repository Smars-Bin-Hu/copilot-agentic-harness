"""1.9.8 back-end fixes from the patrol of 1.9.7 (P1: a refused new chat showed the bare key `create.refused.unguarded`)."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

import support  # noqa: F401 - the engine on sys.path
from core import messages
from modules.task import boardserve, vslink

TASK_DIR = Path(vslink.__file__).resolve().parent


def reasons() -> set:
    """Every reason the link can refuse with, read from the code that raises it (not typed here), and what `create_blocked` returns."""
    code = "".join(path.read_text(encoding="utf-8") for path in TASK_DIR.glob("*.py"))
    found = set(re.findall(r'Refused\("([a-z_-]+)"\)', code))
    found |= {"not-" + need for need in vslink.NEEDS.values() if need}
    return found | {"off", "not-ready"}


class RefusalWordsTests(unittest.TestCase):
    def test_every_refusal_of_a_new_chat_or_a_send_has_words_not_a_key(self) -> None:
        for why in sorted(reasons()):
            with self.subTest(why=why):
                made = boardserve.Board.create_refusal(why)
                sent = boardserve.Board.refusal(None, why)  # type: ignore[arg-type] - it reads no state
                self.assertFalse(made.startswith("create.refused."), made)
                self.assertFalse(sent.startswith("send.refused."), sent)

    def test_unguarded_says_why_for_a_new_chat(self) -> None:
        self.assertIn("extension", boardserve.Board.create_refusal("unguarded"))
        self.assertNotEqual(boardserve.Board.create_refusal("unguarded"), boardserve.Board.create_refusal("no-such-reason"))

    def test_the_new_words_are_in_both_languages(self) -> None:
        for key in ("create.refused.unguarded", "create.refused.other", "send.refused.other"):
            for language in ("en", "zh"):
                self.assertIn(key, messages.table(language), (key, language))


if __name__ == "__main__":
    unittest.main()
