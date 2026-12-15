"""What skills show on the board (1.6.62). A skill says it in its frontmatter, so a company skill appears when it writes the same lines; the board holds no list.

Keys, all optional, one line each:
  board-opens: chat | task | reply    how a click starts it. A skill with no `board-opens` is not on the board.
  board-place: ask, kb, task, all     where it is offered, several with commas
  board-kind:  <task kind>            with `task`
  board-cost:  high                   the window says it costs more
  board-label: <short name>
  board-group: harness, kb or task    the part of the window; none: task
  board-order: <number>               the place in its part, small first; none: last
  board-step:  start, toolkit, domains, learn or keep    the step of building a knowledge base, a heading in the window
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List

from . import skillcheck, skillgroups, targets, tasks

OPENS = ("chat", "task", "reply")
PLACES = ("ask", "kb", "task", "all")
COSTS = ("high",)
GROUPS = ("harness", "kb", "task")
STEPS = ("start", "toolkit", "domains", "learn", "keep")
LAST = 999
ABOUT = 200
KEYS = ("board-opens", "board-place", "board-kind", "board-cost", "board-label", "board-group", "board-order", "board-step")


def problems(fields: Dict[str, str]) -> List[str]:
    """The `board-*` values that are not allowed: for `skill check`."""
    wrong: List[str] = []
    if fields.get("board-opens") and fields["board-opens"] not in OPENS:
        wrong.append("board-opens")
    if any(place.strip() not in PLACES for place in fields.get("board-place", "").split(",") if place.strip()):
        wrong.append("board-place")
    if fields.get("board-cost") and fields["board-cost"] not in COSTS:
        wrong.append("board-cost")
    if fields.get("board-group") and fields["board-group"] not in GROUPS:
        wrong.append("board-group")
    if fields.get("board-order") and not fields["board-order"].isdigit():
        wrong.append("board-order")
    if fields.get("board-step") and fields["board-step"] not in STEPS:
        wrong.append("board-step")
    if fields.get("board-kind") and fields["board-kind"] not in tasks.KINDS:
        wrong.append("board-kind")
    if any(key.startswith("board-") and key not in KEYS for key in fields):
        wrong.extend(key for key in fields if key.startswith("board-") and key not in KEYS)
    return wrong


CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")


def clean(text: Any, limit: int = ABOUT) -> str:
    """A text from a skill or a taken-in file, made safe to show: no control character or line break, one space between words, cut at `limit` at a word with `...`. The page writes it as text, never as HTML."""
    import unicodedata  # noqa: PLC0415

    raw = "".join(char for char in str(text if text is not None else "")[:4000] if unicodedata.category(char) not in ("Cf", "Cs", "Co"))  # a bidi switch or a zero-width mark is no text (as `tasklife.clean`)
    plain = " ".join(CONTROL.sub(" ", raw).split())
    if len(plain) <= limit:
        return plain
    head = plain[:limit]
    return (head.rsplit(" ", 1)[0].rstrip(" ,;:") if " " in head else head) + "..."


def intake() -> Any:
    """`core/skillintake.py`, the take-in of a skill (step 7), looked for when it is needed: a copy without it takes nothing in and shows no take-in. Tests put a stand-in here."""
    from . import skillintake  # noqa: PLC0415

    return skillintake


def first_sentence(text: str) -> str:
    """At most ABOUT characters; a cut ends at a word and says so."""
    sentence = text.split(". ")[0].strip().rstrip(".")
    if len(sentence) <= ABOUT:
        return sentence
    return sentence[:ABOUT].rsplit(" ", 1)[0].rstrip(" ,;:") + "..."


SHOWN_PLACES = ("harness", "company", "pack")  # as the `/ Skill` menu: not a domain's, not a repository's


def skills(root: Path) -> List[Dict[str, Any]]:
    """The skills a person can start from the board, by name, read where they are kept (`skillcatalog.entries`: the taken-in ones that nothing covers, of the harness's two folders, the company and the tool packs).
    A value `skill check` would refuse (a copy edited by hand) counts as not written: the skill stays on the board.
    `gone`: a copy in `.github/skills/` named with the company's word that the knowledge base no longer has (an old copy). A skill read in place cannot be gone."""
    from . import skillcatalog  # noqa: PLC0415

    out: List[Dict[str, Any]] = []
    company, prefix = targets.company_folder(root), skillcheck.company_prefix(root)
    packs = skillgroups.active_packs(root)
    seen = set()
    found = [item for item in skillcatalog.entries(root, SHOWN_PLACES) if item["taken_in"] and item["covered_by"] is None]
    for entry in sorted(found, key=lambda item: (not item["listed"], item["owner"] != "harness")):  # a name in both of the harness's folders: the one Copilot loads
        name = entry["folder"].name
        if name in seen:
            continue
        seen.add(name)
        try:
            fields, _body = skillcheck.frontmatter((entry["folder"] / skillcatalog.SKILL_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        agent_only = str(fields.get("user-invocable", "")).strip().lower() == "false"  # 1.9.12: the agent loads it by itself: no Start for the person (as the `/ Skill` menu, 1.9.10)
        opens = "" if agent_only else fields.get("board-opens", "")
        naming, pack = ("pack", entry["owner_name"]) if entry["owner"] == "pack" else ("company", "") if entry["owner"] == "company" else skillgroups.group(name, prefix, packs)  # the place says it; a copy in the harness's folders is told by its name
        if opens not in OPENS and naming != "pack":  # a tool pack's skill is listed under its pack even with no click-to-start (1.7.34): name and description only
            continue
        opens = opens if opens in OPENS else ""
        out.append({"name": name, "label": fields.get("board-label") or name, "about": first_sentence(fields.get("description", "")), "opens": opens,
                    "place": [place.strip() for place in fields.get("board-place", "all" if opens else "").split(",") if place.strip()], "kind": fields.get("board-kind", "") if fields.get("board-kind") in tasks.KINDS else "", "costly": fields.get("board-cost") == "high",
                    "hint": fields.get("argument-hint", ""), "own": name.split("-")[0] not in ("harness", "generic"),
                    "group": fields.get("board-group") if fields.get("board-group") in GROUPS else "task", "order": int(fields["board-order"]) if fields.get("board-order", "").isdigit() else LAST, "step": fields.get("board-step") if fields.get("board-step") in STEPS else "",
                    "naming": naming, "pack": pack,
                    "gone": bool(entry["owner"] == "harness" and naming != "pack" and company and prefix and name.startswith(prefix + "-") and not (company / "skills" / name).is_dir())})
    return sorted(out, key=lambda item: (item["order"], item["name"]))
