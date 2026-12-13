"""`harness kb show <id or name>`: what the knowledge base knows about one object, in one answer.

The index line, the card's own section, whether its source changed since the card was written, what was seen of it in an environment, and what a person was asked and has not given.
Without it an agent read the index and then the card file, often both whole; an index is made to be read by line.

A name is found as: the id; the id without its type; its last part (`usp_load` of `sp:Db.dbo.usp_load`); a part of the id. Several objects: their ids only. Case is ignored.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import domainskills, gitread, kbstd, messages, targets

MATCHES = 20  # ids listed when several objects fit
CARD_LINES = 400  # of one card; the standard asks for at most 120, or a line per 10 of code
ROWS = 20  # facts or requests of one object
HEADING = re.compile(r"^(#{2,6})\s+(.+?)\s*#*\s*$")


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def lines_of(path: Path) -> List[str]:
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return []


def section(lines: List[str], anchor: str) -> List[str]:
    """The lines below the heading named `anchor`, down to the next heading of its level or above. A `#` in a code block is no heading."""
    out: List[str] = []
    level, fenced = 0, False
    for line in lines:
        if line.lstrip().startswith("```"):
            fenced = not fenced
        heading = None if fenced else HEADING.match(line)
        if heading and level and len(heading.group(1)) <= level:
            break
        if level:
            out.append(line)
        elif heading and heading.group(2).strip().strip("`").lower() == anchor.lower():
            level = len(heading.group(1))
    return out


def rows_naming(path: Path, ident: str, keep: Any = None) -> List[Dict[str, str]]:
    """The rows of the Markdown table in a file whose `Object` is this one, by column."""
    table = [line for line in lines_of(path) if line.lstrip().startswith("|")]
    cells = [[cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))] for line in table]
    if len(cells) < 3:
        return []
    heads = cells[0]
    if "object" not in [head.lower() for head in heads]:
        return []
    at = [head.lower() for head in heads].index("object")
    found = [dict(zip(heads, row)) for row in cells[2:] if len(row) > at and row[at].strip("`").lower() == ident.lower()]
    return [row for row in found if keep is None or keep(row)]


def fits(row: Dict[str, Any], asked: str) -> int:
    """How well an index line fits: 0 the id, 1 its name, 2 the last part of the name, 3 a family it is a member of, 4 a part of the id; 9 not at all."""
    ident = str(row.get("id") or "").lower()
    name = ident.split(":", 1)[-1]
    if ident == asked:
        return 0
    if asked in (name, str(row.get("name") or "").lower()):
        return 1
    if name.endswith("." + asked):
        return 2
    family = re.split(r"<[^>]*>", str(row.get("pattern") or ""))
    if len(family) > 1 and re.search(r"(?:^|[.:])" + ".+".join(re.escape(part.lower()) for part in family) + r"\Z", asked):
        return 3
    return 4 if len(asked) > 2 and asked in ident else 9


def source_state(root: Path, row: Dict[str, Any]) -> Tuple[str, List[str]]:
    """("current" | "changed" | "gone" | "unstamped" | "unknown", the sources as `<repository>/<path>`)."""
    name = str(row.get("repo") or "")
    sources = [item for item in row.get("sources") or [] if isinstance(item, dict) and item.get("path")] if isinstance(row.get("sources"), list) else []
    shown = [f"{name}/{item['path']}" for item in sources]
    repo = targets.load(root).repos.get(name)
    if not sources or repo is None:
        return "unknown", shown
    try:
        now = gitread.blob_shas(repo.path, name, repo.base_ref, sorted({str(item["path"]) for item in sources}))
    except gitread.GitError:
        return "unknown", shown
    states = ["gone" if str(item["path"]) not in now else "unstamped" if not item.get("sha") else "current" if now[str(item["path"])].startswith(str(item["sha"])) else "changed" for item in sources]
    return next(state for state in ("gone", "changed", "unstamped", "current") if state in states), shown


def one(root: Path, domain: str, folder: Path, row: Dict[str, Any]) -> Dict[str, Any]:
    ident = str(row.get("id"))
    state, sources = source_state(root, row)
    file, _, anchor = str(row.get("card") or "").partition("#")
    card = (folder / file).resolve() if file else None
    inside = card is not None and folder.resolve() in card.parents and card.is_file()
    text = section(lines_of(card), anchor or ident) if inside and card else []
    out: Dict[str, Any] = {"id": ident, "domain": domain, "type": row.get("type"), "level": row.get("level"), "sources": sources, "source_is": state}
    out.update({key: row[key] for key in ("lines", "source_missing", "pattern", "members") if row.get(key)})
    if inside and card and text:
        out["card"] = domainskills.shown_path(root, card) + "#" + (anchor or ident)
        out["text"] = "\n".join(text[:CARD_LINES]).strip()
        if len(text) > CARD_LINES:
            out["text_cut"] = say("kb.show.cut", shown=CARD_LINES, total=len(text))
    else:
        out["text"] = say("kb.show.no_card", card=row.get("card") or "-")
    seen = rows_naming(folder / "environment.md", ident)
    asked = rows_naming(folder / "requests.md", ident, lambda item: next((value for key, value in item.items() if key.lower() == "status"), "").strip("*` ").lower().startswith("open"))
    for key, rows in (("seen_in_environments", seen), ("open_requests", asked)):
        if rows:
            out[key] = [{name: value for name, value in item.items() if name.lower() != "object"} for item in rows[:ROWS]]
        if len(rows) > ROWS:
            out[key + "_total"] = len(rows)
    return out


def shared(root: Path, asked: str) -> List[Dict[str, Any]]:
    """A section about it in `shared/`, which has no index: what several domains use is written there."""
    out = []
    for _name, base in targets.knowledge_bases(root):
        for path in sorted((base / "shared").glob("**/*.md")) if (base / "shared").is_dir() else []:
            lines = lines_of(path)
            for title in [match.group(2).strip().strip("`") for match in map(HEADING.match, lines) if match]:
                if fits({"id": title}, asked) <= 2:
                    out.append({"id": title, "domain": "shared/", "card": domainskills.shown_path(root, path) + "#" + title, "text": "\n".join(section(lines, title)[:CARD_LINES]).strip()})
    return out


def show(root: Path, names: List[str], domain: str = "") -> Dict[str, Any]:
    known = domainskills.domains(root)
    if domain:
        found = domainskills.find(known, domain)
        if found is None:
            raise kbstd.KbError(say("kb.stale.no_domain", domain=domain, known=", ".join(known) or "-"))
        known = {found: known[found]}
    rows = [(name, folder, row) for name, folder in known.items() if (folder / kbstd.INDEX_FILE).is_file() for row in kbstd.read_index(folder / kbstd.INDEX_FILE)[0] if row.get("id")]
    objects: List[Dict[str, Any]] = []
    several, missing = [], []
    for name in dict.fromkeys(name.strip().strip("`") for name in names):
        asked = name.lower()
        graded = [(fits(row, asked), where, folder, row) for where, folder, row in rows] if asked else []
        best = min((grade for grade, *_rest in graded), default=9)
        hits = [(where, folder, row) for grade, where, folder, row in graded if grade == best and best < 9]
        if best > 2:
            pages = shared(root, asked) if asked and not domain else []
            if pages:
                objects += pages
                continue
        if len({str(row["id"]).lower() for _where, _folder, row in hits}) > 1:
            several.append({"asked": name, "total": len(hits), "ids": [f"{row['id']} ({where})" for where, _folder, row in hits[:MATCHES]]})
        elif hits:
            objects += [one(root, where, folder, row) for where, folder, row in hits]
        else:
            missing.append(name)
    if missing and not objects and not several:
        raise kbstd.KbError(say("kb.show.none", names=", ".join(missing), domains=", ".join(known) or "-"))
    out: Dict[str, Any] = {"objects": objects}
    if several:
        out["several"] = several
    if missing:
        out["no_card"] = missing
    old = [item["id"] for item in objects if item.get("source_is") in ("changed", "gone")]
    hint: Optional[str] = say("kb.show.old", ids=", ".join(old)) if old else say("kb.show.several") if several else None
    return {**out, **({"next": hint} if hint else {})}
