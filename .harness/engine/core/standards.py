"""The company's code standards, written by the company, read by the skill `generic-code-standards`: every rules file directly in
`<knowledge base>/company/standards/` (code-standards.md, sql.md, deployment.md ...), else `.harness/standards/code-standards.md`, so that a copy of the harness can stay clean.

A rule is a `###` heading. The file ships without any, so "plugged in" means there is at least one rule outside an HTML comment. A file other than code-standards.md is a rules file when one of its
headings has the field `Rule`: a note or an example beside the rules is none.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import domainskills, messages, targets

STANDARDS_FILE = ".harness/standards/code-standards.md"
COMPANY_FILE = "standards/code-standards.md"
COMPANY_FOLDER = "standards"
CHECK_FILE = "STANDARDS-CHECK.md"  # in the task folder: a verdict for every rule, written by the skill, asked for by the promote dry run (`modules/task/standardscheck.py`)
COMMENT = re.compile(r"<!--.*?-->", re.S)
FENCE = re.compile(r"^(```|~~~).*?^\1[ \t]*$", re.M | re.S)
HEADING = re.compile(r"^###\s+(\S.*)$", re.M)
KINDS = ("dev", "fix")  # the tasks that change code; a knowledge base is none
FIELDS = ("Applies to", "Rule")
READ_LIMIT = 200_000  # characters read of a table of verdicts: an agent writes it
PASS, FAIL, NOT_APPLICABLE = "pass", "fail", "n/a"
# How a result cell starts, in English and in Chinese (files follow the language setting). A failed word that holds a passed one comes first.
_RESULTS = (("\u4e0d\u901a\u8fc7", FAIL), ("\u672a\u901a\u8fc7", FAIL), ("fail", FAIL), ("\u4e0d\u9002\u7528", NOT_APPLICABLE), ("not applicable", NOT_APPLICABLE), ("n/a", NOT_APPLICABLE), ("pass", PASS), ("\u901a\u8fc7", PASS))
_ID = re.compile(r"[a-z]{1,8}[-_.]?\d{1,5}(?=$|[\s:.,)\uff1a])")
_BAR = re.compile(r"(?<!\\)\|")
_LINK = re.compile(r"\[([^\[\]]{1,200})\]\([^()]{0,300}\)")


def rule_files(folder: Path) -> List[Path]:
    """The rules files directly in a standards folder: code-standards.md first, then the others by name. Not a README, a hidden file or a subfolder (templates)."""
    main = Path(COMPANY_FILE).name
    try:
        found = [path for path in folder.iterdir() if path.suffix == ".md" and path.name != "README.md" and not path.name.startswith(".") and path.is_file()]
    except OSError:
        return []
    return sorted((path for path in found if path.name == main or any("Rule" not in rule["missing"] for rule in read_rules(path))), key=lambda path: (path.name != main, path.name))


def sources(root: Path) -> List[Path]:
    folder = targets.company_folder(root)
    return (rule_files(folder / COMPANY_FOLDER) if folder is not None else []) or [root / STANDARDS_FILE]


def shown(root: Path) -> str:
    """The file the rules are in; of several, their folder as `.../standards/*.md`."""
    found = sources(root)
    return domainskills.shown_path(root, found[0]) if len(found) == 1 else domainskills.shown_path(root, found[0].parent) + "/*.md"


def rules(root: Path) -> List[Dict[str, Any]]:
    return [rule for path in sources(root) for rule in read_rules(path)]


def repeated(found: List[Dict[str, Any]]) -> List[str]:
    """The ids, or the titles of rules with none, that more than one rule has: one row of a table of verdicts cannot say which is meant."""
    names = [head.group(0).upper() if head else rule["title"] for rule in found for head in [_ID.match(_plain(rule["title"]))]]
    return sorted({name for name in names if names.count(name) > 1})


def read_rules(path: Path) -> List[Dict[str, Any]]:
    """[{"title", "missing"}] for every rule of the file; `missing` names the fields (Applies to, Rule) a rule lacks. Empty when the file is missing or unreadable."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    text = FENCE.sub("", COMMENT.sub("", text))  # the example rule in a fence is not a rule
    parts = HEADING.split(text)
    found = []
    for index in range(1, len(parts), 2):
        body = parts[index + 1]
        found.append({"title": parts[index].strip(), "missing": [name for name in FIELDS if f"**{name}**" not in body]})
    return found


def plugged_in(root: Path) -> bool:
    return bool(rules(root))


def _plain(text: str) -> str:
    return " ".join(_LINK.sub(r"\1", text).replace("*", "").replace("`", "").split()).lower()


def _result(cell: str) -> str:
    """The result a cell gives, "" when it gives none: an empty one, another word, or the choice of the template left as it is (`pass / fail / not applicable`)."""
    text = _plain(cell)
    found = next(((word, result) for word, result in _RESULTS if text.startswith(word)), None)
    if found is None or any(word in text[len(found[0]):len(found[0]) + 12] for word in ("/ fail", "/ pass", "/ not")):
        return ""
    return found[1]


def verdicts(text: str, titles: List[str]) -> Dict[str, str]:
    """{title: pass, fail or n/a} for every rule that has one in a table `| rule | result | evidence |`. A rule is named by its whole title, or by its id (`R7`) when no other rule has that id.
    A rule with a row that cannot be read (another word, no evidence) has no verdict; of several rows a fail counts first. Only that there is a verdict is looked at, not whether it is right."""
    names: Dict[str, Optional[str]] = {}
    for title in titles:
        head = _ID.match(_plain(title))
        if head:
            names[head.group(0)] = None if head.group(0) in names else title
    names.update({_plain(title): title for title in titles})
    rows: Dict[str, List[str]] = {}
    table: List[Tuple[str, str]] = []
    fenced = False
    for line in text[:READ_LIMIT].splitlines() + [""]:
        line = line.strip()
        if line.startswith(("```", "~~~")):
            fenced = not fenced
        if fenced or not line.startswith("|"):
            for title, result in table if any(result for _title, result in table) else []:  # a table with no result at all is another table (a list of findings)
                rows.setdefault(title, []).append(result)
            table = []
            continue
        cells = [cell.strip() for cell in _BAR.split(line)[1:]]
        name = _plain(cells[0])
        title = names.get(name)
        if title is None:
            head = _ID.match(name)
            title = names.get(head.group(0)) if head else None
        if title is None:
            continue
        evidence = cells[2] if len(cells) > 2 else ""
        table.append((title, _result(cells[1]) if len(cells) > 1 and any(letter.isalnum() for letter in evidence) else ""))
    return {title: next(result for result in (FAIL, PASS, NOT_APPLICABLE) if result in found) for title, found in rows.items() if "" not in found}


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)
