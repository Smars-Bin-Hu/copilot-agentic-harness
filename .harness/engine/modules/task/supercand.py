"""Who the person means (1.9, pure): which tasks the person's words name, and, when none, which ones they may mean.

  find(words, rows, picked=None) -> {"named": [name], "candidates": [{"task", "score", "clue"}], "ask": bool, "picked": {"ref", "task"} | None}
  line(found) -> the one line the board puts into the message for the agent: `Candidates: A, B, C`, `The person picked <task> for "<ref>".`, or "".

`named` is the existing rule (`superbrief.named`) and nothing else: the task's name as a whole word, or a long enough start of it. Open rows first, then closed ones. A valid `picked` (the person pressed a candidate button; its `ref` is in the words) adds its task, and the words of its `ref` name no other task (1.10, walk W7-04).
This is the one place that says who is named: the candidate line and the briefs (`superbrain.briefs`) both take it from here. All of this is material for the agent, which decides; the board does not check the words (2026-11-30).

Weak clues never make a task named. They only produce `candidates`, so the agent may ask "which one?" and the person presses a button. Why a weak clue is not a name: a task's own agent can change its title (REQ title, `TASK.md`) and can run `harness task link` to put any ticket reference on any task.
The name is the person's. If a title or a ticket could name a task, a task could lift itself into the set the board acts on. The first press of a candidate is the person's word; it never comes from a file.

Clues (open rows only), each with a base score; a second clue on the same row adds SECOND to the best one (at most MAX_SCORE):
  `ticket`  a link of the row (`ado:123`): the whole reference in the words 0.9, or only its id (a number-like id of 3 or more characters) 0.7
  `title`   words of the row's title (4+ characters, not a stop word) found in the words: 0.2 + 0.5 * (found / words of the title), at most 0.7; Chinese: two or more two-character pieces of the title in the words, 0.3 + 0.05 per piece, at most 0.5
  `part`    a part of the name (cut at - _ .; 3+ characters, not a stop word) said as a whole word: 0.4, + 0.1 per further part, at most 0.6
  `prefix`  a word of 3+ characters that is the start of the name but did not name it (too short, or it fits more than one task): 0.35
  `kind`    the row's kind said as a word (`rca`, `dev`, ...): it only adds to a row that has another clue (it is in the clue text as `+kind`); a kind alone would make "test" ask every time.
Bounded: the words are cut to WORDS_MAX characters, at most TOKENS_MAX different words are used, no regular expression that can backtrack. Never raises; a row that is not a dict is skipped.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from . import superbrief

WORDS_MAX = 2000
TOKENS_MAX = 300
PREFIX_TOKENS = 60  # words checked as a start of a name
MAX_CANDIDATES = 3
MAX_SCORE = 0.95
SECOND = 0.1
REF_MAX = 80
TITLE_MAX = 300
STOP = frozenset((
    "the", "and", "for", "with", "from", "this", "that", "task", "tasks", "what", "when", "where", "which", "about", "into", "have", "has", "was", "were", "are", "you", "your", "can", "could", "please",
    "fix", "new", "old", "run", "job", "all", "any", "one", "out", "not", "how", "why", "who", "its", "tell", "show", "check", "status", "update", "send", "more", "some", "then", "than", "them", "they",
))
KINDS = ("qa", "rca", "design", "dev", "test", "kb")
SEPARATORS = "-_."


def _name(row: Dict[str, Any]) -> str:
    return str(row.get("name") or row.get("task") or "")


def _tokens(words: str) -> List[str]:
    """The different ASCII words of the words, lower case, in the order first said."""
    seen: Set[str] = set()
    out: List[str] = []
    for token in superbrief.WORD.findall(words.lower()):
        if token not in seen:
            seen.add(token)
            out.append(token)
            if len(out) >= TOKENS_MAX:
                break
    return out


def _parts(name: str) -> List[str]:
    flat = name.lower()
    for mark in SEPARATORS:
        flat = flat.replace(mark, " ")
    return [part for part in flat.split() if len(part) >= 3 and part not in STOP]


def _cjk(text: str) -> bool:
    return not text.isascii()


def _pieces(text: str) -> Set[str]:
    """Two-character pieces of the non-ASCII runs of `text`."""
    out: Set[str] = set()
    run = ""
    for char in text + " ":
        if ord(char) > 0x2E80 and char.isalnum():
            run += char
            continue
        for index in range(len(run) - 1):
            out.add(run[index:index + 2])
        run = ""
    return out


def _link_keys(row: Dict[str, Any]) -> List[Tuple[str, str]]:
    """(ref, id) of each link of the row, lower case."""
    out: List[Tuple[str, str]] = []
    links = row.get("links")
    if not isinstance(links, list):
        return out
    for item in links[:20]:
        if not isinstance(item, dict):
            continue
        ref = str(item.get("ref") or "").strip().lower()
        ident = str(item.get("id") or (ref.split(":", 1)[1] if ":" in ref else "")).strip().lower()
        if ref or ident:
            out.append((ref, ident))
    return out


def _title_words(title: str) -> List[str]:
    seen: List[str] = []
    for token in superbrief.WORD.findall(title[:TITLE_MAX].lower()):
        if len(token) >= 4 and token not in STOP and token not in seen:
            seen.append(token)
    return seen


def _score(row: Dict[str, Any], name: str, tokens: Set[str], prefixes: List[str], pieces: Set[str], low: str) -> Tuple[List[Tuple[str, float]], bool]:
    """The (clue, score) pairs of one row, and whether the words say its kind."""
    found: List[Tuple[str, float]] = []
    best = 0.0
    for ref, ident in _link_keys(row):
        if ":" in ref and ref in low:
            best = max(best, 0.9)
        elif len(ident) >= 3 and any(ch.isdigit() for ch in ident) and ident in tokens:
            best = max(best, 0.7)
    if best:
        found.append(("ticket", best))
    title = str(row.get("title") or "")
    if title:
        words = _title_words(title)
        hits = sum(1 for word in words if word in tokens)
        if hits:
            found.append(("title", min(0.7, 0.2 + 0.5 * hits / len(words))))
        elif pieces and _cjk(title):
            count = len(_pieces(title[:TITLE_MAX]) & pieces)
            if count >= 2:
                found.append(("title", min(0.5, 0.3 + 0.05 * count)))
    parts = _parts(name)
    hits = sum(1 for part in set(parts) if part in tokens)
    if hits:
        found.append(("part", min(0.6, 0.3 + 0.1 * hits)))
    lowname = name.lower()
    if lowname and any(len(token) < len(lowname) and lowname.startswith(token) for token in prefixes):
        found.append(("prefix", 0.35))
    return found, str(row.get("kind") or "") in KINDS and str(row.get("kind")) in tokens


def _candidates(words: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    tokens_list = _tokens(words)
    tokens = set(tokens_list)
    prefixes = [token for token in tokens_list if len(token) >= 3 and token not in STOP][:PREFIX_TOKENS]
    pieces = _pieces(words) if not words.isascii() else set()
    low = words.lower()
    out: List[Dict[str, Any]] = []
    for index, row in enumerate(rows):
        name = _name(row)
        if not name:
            continue
        found, kind = _score(row, name, tokens, prefixes, pieces, low)
        if not found:
            continue
        best = max(found, key=lambda item: item[1])[1]
        score = min(MAX_SCORE, best + SECOND * (len(found) - 1) + (SECOND if kind else 0))
        clue = "+".join(code for code, _value in sorted(found, key=lambda item: -item[1])) + ("+kind" if kind else "")
        out.append({"task": name, "score": round(score, 2), "clue": clue, "_at": index})
    out.sort(key=lambda item: (-item["score"], item["_at"]))
    return [{"task": item["task"], "score": item["score"], "clue": item["clue"]} for item in out[:MAX_CANDIDATES]]


def _valid_pick(picked: Any, words: str, names: Set[str]) -> Optional[Dict[str, str]]:
    if not isinstance(picked, dict):
        return None
    ref, task = picked.get("ref"), picked.get("task")
    if not isinstance(ref, str) or not isinstance(task, str):
        return None
    ref = " ".join(ref.split())
    if not ref or len(ref) > REF_MAX or task not in names or ref.lower() not in " ".join(words.split()).lower():
        return None
    return {"ref": ref, "task": task}


def find(words: Any, rows: Any, picked: Any = None) -> Dict[str, Any]:
    """See the head of the file. `picked` is `{ref, task}`; it counts only when `ref` is in the words and `task` is a row."""
    out: Dict[str, Any] = {"named": [], "candidates": [], "ask": False, "picked": None}
    try:
        text = str(words or "")
        good = [row for row in (rows if isinstance(rows, list) else []) if isinstance(row, dict)]
        opened = [row for row in good if row.get("status") == "open"]
        closed = [row for row in good if row.get("status") == "closed"]
        pick = _valid_pick(picked, text[:100000], {_name(row) for row in good})
        cut = text
        if pick:  # the words without the ref (as `_valid_pick` found it: spaces as one, case does not matter)
            flat = " ".join(text[:100000].split())
            at = flat.lower().find(pick["ref"].lower())
            cut = flat[:at] + " " + flat[at + len(pick["ref"]):] if at >= 0 else flat
        cut = cut[:WORDS_MAX]
        # the different words only, in order: the same rule on a much shorter text
        short = " ".join(_tokens(cut))
        named = [_name(row) for row in superbrief.named(short, opened)] + [_name(row) for row in superbrief.named(short, closed)]
        if pick:
            out["picked"] = pick
            if pick["task"] not in named:
                named.append(pick["task"])
        out["named"] = named
        if not named:
            out["candidates"] = _candidates(cut, opened)
            out["ask"] = bool(out["candidates"])
    except Exception:  # noqa: BLE001 - who is meant must never stop a turn
        return {"named": [], "candidates": [], "ask": False, "picked": None}
    return out


def line(found: Any) -> str:
    """The line for the agent. These texts are fixed: the agent's rules file (`super.agent.md`) refers to them."""
    try:
        if found.get("picked"):
            return f'The person picked {found["picked"]["task"]} for "{found["picked"]["ref"]}".'
        if found.get("ask") and found.get("candidates"):
            return "Candidates: " + ", ".join(item["task"] for item in found["candidates"])
    except Exception:  # noqa: BLE001
        return ""
    return ""
