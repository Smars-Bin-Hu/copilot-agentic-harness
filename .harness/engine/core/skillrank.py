"""Which skill a text is about: word overlap between a text (a step of a plan, the original of a take-in) and the name and description of each skill (2.0). One scorer for `skillintake.rank` and `skillsteps`.
A word that few skills carry weighs more; a word the text repeats weighs more. Latin words (no short word, no stop word, a plural `s` cut) and pairs of neighbouring Chinese characters. Standard library only.
"""

from __future__ import annotations

import re
from collections import Counter
from math import log
from typing import Any, Dict, List, Tuple

STOP_WORDS = frozenset("""the and for with that this from into when then than your you are not but can will use used using also each every only any all its has have had was were been being they them their there what which who how why where does did done must should would could may might other more most some such via per out off yet one two""".split())
WORD_MIN = 4  # words of 3 letters or fewer say nothing
TEXT_WORDS = 20000  # words counted from one text
BAG_WORDS = 400  # words kept of one skill's name and description


def words(text: str, cap: int) -> List[str]:
    """The lowercase words of a text, Latin letters or Chinese characters: no short word, no stop word, a plural `s` cut. One pass over at most `cap` words; the pattern has no nested repeat."""
    out: List[str] = []
    for match in re.finditer(r"[a-z]+|[\u4e00-\u9fff]+", text.lower()):
        word = match.group()
        if word >= "\u4e00":  # a run of Chinese characters: its pairs of neighbours are the words
            for at in range(len(word) - 1):
                out.append(word[at:at + 2])
            del out[cap:]
            if len(out) >= cap:
                break
            continue
        if len(word) < WORD_MIN or word in STOP_WORDS:
            continue
        if len(word) > 5 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        out.append(word[:40])
        if len(out) >= cap:
            break
    return out


class Pool:
    """The skills a text is scored against: each one's bag of words from its name and description, and how many skills carry each word."""

    def __init__(self, items: List[Dict[str, Any]]) -> None:
        self.items = items
        self.bags = [set(words(str(item["name"]) + " " + str(item.get("description") or ""), BAG_WORDS)) for item in items]
        self.frequency: Dict[str, int] = {}
        for bag in self.bags:
            for word in bag:
                self.frequency[word] = self.frequency.get(word, 0) + 1

    def seen_in(self, text: str) -> "Counter[str]":
        return Counter(words(text, TEXT_WORDS))

    def scores(self, seen: "Counter[str]") -> List[Tuple[Dict[str, Any], float, List[str]]]:
        """`(item, score, shared)` for every skill of the pool, in pool order: `shared` the words the text and the skill have in common, the heaviest first; `score` the sum of their weights (0.0: none shared)."""
        size = len(self.items)

        def weight(word: str) -> float:
            return log(1 + size / self.frequency[word]) * (1 + log(seen[word]))

        out: List[Tuple[Dict[str, Any], float, List[str]]] = []
        for item, bag in zip(self.items, self.bags):
            shared = sorted((word for word in bag if word in seen), key=lambda word: (-weight(word), word))
            out.append((item, sum(weight(word) for word in shared), shared))
        return out
