"""The message to a task (1.9, pure): the `fields` of a `send` proposal put into the template of the task's kind, then the person's own words, pasted by code.

  compose(root, row, fields, words, lang=None) -> {"text", "source", "note", "used"}   (`used`: the ids of the `send:<kind>` rules put in; the caller counts them with `superlearn.note_rule_used`)

The template is `skills/send-<kind>/template.md` (`superskills.find`: the home's first, then the shipped one), `kind` from the board's row (an unknown one is `other`; a kind with no template anywhere uses `send-other`).
Placeholders `{goal}`, `{scope}`, `{done}`, `{words}` are replaced in one pass over the TEMPLATE only (`re.sub` with a function): text that was put in is never looked at again, so a `{goal}` or a brace inside the person's words or a field stays as typed and expands nothing. `str.format` is not used.
A line of the template whose only placeholder is empty is dropped; when `{words}` is empty, its line and the label line just before it (a line that ends with `:`) are dropped. A template with no `{words}` gets the label and the words added at the end by code. The words are never retyped by the agent and never cut except as the last resort below.
The result is at most `superact.MAX_SEND` characters. Too long: the fields are cut first (the longest first, with an ellipsis), then, only if the template and the words alone are too long, the words are cut at the end with an ellipsis and `note` is `cut`. `note` `short`: a field was cut.
No template that can be used: the plain text of `superact.fields_text(fields)`, the label and the words; `source` `plain`, `note` `plain`. `source` is otherwise `home` or `factory`; `note` also carries what `superskills.find` said about a home file it could not use. Never raises.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import messages

from . import superact, superlearn, superskills

HOLES = re.compile(r"\{(goal|scope|done|words)\}")
KEYS = ("goal", "scope", "done")
# The label code adds when a template has none (the template files carry their own). Written as escapes: engine code holds no Chinese text.
LABEL = {"en": "The user's own words:", "zh": "\u7528\u6237\u7684\u539f\u8bdd\uff1a"}
ELLIPSIS = "\u2026"


def _kind(row: Any) -> str:
    kind = row.get("kind") if isinstance(row, dict) else None
    return kind if isinstance(kind, str) and kind in superact.TASK_KINDS else "other"


def _fields(fields: Any) -> Dict[str, str]:
    given = fields if isinstance(fields, dict) else {}
    return {key: given[key].strip() if isinstance(given.get(key), str) else "" for key in KEYS}


def _render(template: str, values: Dict[str, str]) -> str:
    """The template with the holes filled in one pass; lines dropped as the head says."""
    lines = template.splitlines()
    kept: List[str] = []
    for line in lines:
        holes = HOLES.findall(line)
        if len(holes) == 1 and not values.get(holes[0], ""):
            if holes[0] == "words" and kept and kept[-1].rstrip().endswith((":", "\uff1a")):
                kept.pop()
            continue
        kept.append(line)
    return HOLES.sub(lambda match: values.get(match.group(1), ""), "\n".join(kept)).strip("\n")


def _cut(text: str, size: int) -> str:
    return text if len(text) <= size else (text[:max(0, size - 1)].rstrip() + ELLIPSIS if size > 0 else "")


def _fit(template: str, fields: Dict[str, str], words: str) -> Tuple[str, str]:
    """(text, note) at most MAX_SEND characters."""
    limit = superact.MAX_SEND
    values = dict(fields, words=words)
    text = _render(template, values)
    note = ""
    guard = 0
    while len(text) > limit and any(values[key] for key in KEYS) and guard < 20:
        guard += 1
        longest = max(KEYS, key=lambda key: len(values[key]))
        values[longest] = _cut(values[longest], max(0, len(values[longest]) - (len(text) - limit) - 1))
        if not values[longest].strip(ELLIPSIS):
            values[longest] = ""
        note = "short"
        text = _render(template, values)
    if len(text) > limit:
        base = len(_render(template, dict(values, words="x"))) - 1  # all but the words
        room = limit - base
        values["words"] = _cut(words, room)
        text = _render(template, values)
        while len(text) > limit and len(values["words"]) > 1:
            values["words"] = _cut(values["words"].rstrip(ELLIPSIS), len(values["words"]) - (len(text) - limit) - 1)
            text = _render(template, values)
        note = "cut"
    return text, note


def compose(root: Path, row: Any, fields: Any, words: Any, lang: Optional[str] = None) -> Dict[str, Any]:
    try:
        said = words if isinstance(words, str) and words.strip() else ""
        given = _fields(fields)
        language = lang if lang in messages.LANGUAGES else messages.language(root)
        kind = _kind(row)
        found = superskills.find(root, f"send-{kind}", "template.md", language)
        if not found["text"].strip() and kind != "other":
            more = superskills.find(root, "send-other", "template.md", language)
            if more["text"].strip():
                found = dict(more, note=found["note"] or more["note"])
        template = found["text"] if found["text"].strip() else ""
        source, note = (found["source"], found["note"]) if template else ("plain", "plain")
        if not template:
            label = LABEL.get(language, LABEL["en"])
            template = "\n".join(line for line in (superact.fields_text({"goal": "{goal}", "scope": "{scope}", "done": "{done}"}),) if line) + ("\n\n" + label + "\n{words}" if said else "")
        elif "{words}" not in template:
            template = template.rstrip("\n") + "\n\n" + LABEL.get(language, LABEL["en"]) + "\n{words}\n"
        text, cut = _fit(template, given, said)
        found_rules = [one for one in superlearn.send_items(root, kind) if superlearn.normalize(one[1]) not in superlearn.normalize(text)]  # the rules tagged `send:<kind>`, whatever made them (the person, the tidy, code's count): put in by code, by the tag only
        extra = [one[1] for one in found_rules]
        used: List[str] = []
        if extra and len(text) + 2 + len("\n".join(extra)) <= superact.MAX_SEND:
            text += "\n\n" + "\n".join(extra)
            used = [one[0] for one in found_rules]
        return {"text": text, "source": source, "note": cut or note, "used": used}
    except Exception:  # noqa: BLE001 - a message that cannot be composed must not stop a turn
        return {"text": "", "source": "", "note": "failed", "used": []}
