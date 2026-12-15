"""Is a skill well formed? The checks a person would do by hand before putting a skill into `.github/skills/`.

Used by `harness skill check` and by `doctor`. It reads files only. An error is a skill that Copilot cannot load or that has a
dead link; a warning is a skill that loads but will be found or used badly.
"""

from __future__ import annotations

import json
import re
import os
from pathlib import Path
from typing import Any, Dict, List, Tuple

from . import config, messages

SKILLS_DIR = ".github/skills"
PREFIXES = ("harness-", "generic-", "domain-")
COMPANY_FORM = re.compile(r"^[a-z0-9]+\Z")
RESERVED = ("harness", "generic", "domain")
NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*\Z")  # \Z, not $: `$` also matches before a trailing line break
DOMAIN_NAME = re.compile(r"^domain-[a-z0-9]+-[a-z0-9]+(?:-[a-z0-9]+)*\Z")
NAME_MAX = 64  # the longest name `check` allows: also the longest name a task is told (one rule)
MIN_DESCRIPTION, MAX_DESCRIPTION, WIDE_DESCRIPTION = 10, 1024, 600
MAX_BODY, BIG_BODY = 500, 200
LINK = re.compile(r"\]\(([^)\s]+)\)")
FENCE = re.compile(r"^(```|~~~).*?^\1[ \t]*$", re.M | re.S)
INLINE_CODE = re.compile(r"`[^`\n]*`")
SECRET = re.compile(r"(?i)\b(api[_-]?key|secret|password|passwd|token)\b\s*[:=]\s*['\"]?[A-Za-z0-9/+_\-]{12,}")
WHEN = re.compile(r"(?i)\bwhen\b|\bif the user\b|\bwhenever\b")
RESOURCE_DIRS = ("references", "templates", "scripts", "assets")


def company_prefix(root: Path) -> str:
    """The first word of the company's own skills (`skill_prefix` of the policy `user`), or "" when it is not set or not valid (`doctor` says which). `company sync` copies company skills only when the person set it."""
    return usable(config.policy_or_empty(root, "user").get("skill_prefix", ""))


def effective_prefix(root: Path) -> str:
    """The word the checks and the pack skills use: the policy's; when the policy has none, `skill_prefix` of the knowledge base's `company.json`."""
    return company_prefix(root) or usable(knowledge_base_prefix(root))


def knowledge_base_prefix(root: Path) -> str:
    """`skill_prefix` of `company/company.json` in the knowledge base, lowercase; "" when there is none or it cannot be read."""
    try:
        from . import targets  # late: targets does not need this module, and a hook calls this for many tool calls
        folder = targets.company_folder(root)
        data = json.loads((folder / "company.json").read_text(encoding="utf-8")) if folder else {}
        return str(data.get("skill_prefix") or "").strip().lower() if isinstance(data, dict) else ""
    except (OSError, ValueError, AttributeError):
        return ""


def prefix_conflict(root: Path) -> str:
    """A sentence when the policy and the knowledge base's `company.json` name two different prefixes, else ""."""
    policy = usable(config.policy_or_empty(root, "user").get("skill_prefix", ""))
    kb = knowledge_base_prefix(root)
    return say("skill.prefix.conflict", policy=policy, kb=kb) if policy and kb and policy != kb else ""


def usable(value: Any) -> str:
    return value if isinstance(value, str) and COMPANY_FORM.match(value) and value not in RESERVED else ""


def prefix_problem(root: Path) -> str:
    """Why `skill_prefix` is not used, or "" when it is empty or fine."""
    value = config.policy_or_empty(root, "user").get("skill_prefix", "")
    if value in ("", None):
        return ""
    if not isinstance(value, str) or not COMPANY_FORM.match(value):
        return say("skill.prefix.form", value=value)
    if value in RESERVED:
        return say("skill.prefix.reserved", value=value)
    return ""


def prefixes(root: Path) -> Tuple[str, ...]:
    """The prefixes a skill of ours or of the company has: the three of the harness, and the company's when it is set."""
    company = effective_prefix(root)
    return PREFIXES + ((company + "-",) if company else ()) + tuple(name + "-" for name in toolpack_names(root))


def toolpack_names(root: Path) -> List[str]:
    """The installed tool packs (1.7.12): a skill a tool pack brings starts with its name."""
    from . import toolpacks  # it checks a tool pack's skills with this module

    return sorted(toolpacks.installed(root))


def legal_name(name: Any) -> bool:
    """The one rule for a skill's name: lowercase words with dashes, at most NAME_MAX characters. A name from outside that does not pass is not said to the agent."""
    return isinstance(name, str) and len(name) <= NAME_MAX and bool(NAME.match(name))


def escapes(file: Path) -> bool:
    """A skill file whose real path leaves the folder its skill is kept in (`skills/`): a link to a file elsewhere. Its text is not read as the skill's."""
    try:
        base = os.path.realpath(str(file.parent.parent))
        real = os.path.realpath(str(file))
        return os.path.commonpath([base, real]) != base
    except (OSError, ValueError):
        return True


def frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    """(the keys of the frontmatter, the body). A small reading of YAML: `key: value`, quoted values, and `>` or `|` blocks."""
    lines = text.lstrip("﻿").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = next((index for index in range(1, len(lines)) if lines[index].strip() == "---"), None)
    if end is None:
        return {}, text
    fields: Dict[str, str] = {}
    index = 1
    while index < end:
        match = re.match(r"^([A-Za-z][\w-]*):\s*(.*)$", lines[index])
        index += 1
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip()
        if value in (">", "|", ">-", "|-", ">+", "|+"):
            block = []
            while index < end and (lines[index].startswith((" ", "\t")) or not lines[index].strip()):
                block.append(lines[index].strip())
                index += 1
            value = (" " if value.startswith(">") else "\n").join(part for part in block if part)
        elif len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1].replace("''", "'") if value[0] == "'" else value[1:-1]
        fields[key] = value
    return fields, "\n".join(lines[end + 1:])


def links_of(body: str) -> List[str]:
    """The relative links of a body: not those in code, not web addresses, not anchors inside the same file. Without the `#anchor`."""
    plain = INLINE_CODE.sub("", FENCE.sub("", body))
    found = []
    for target in LINK.findall(plain):
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) or target.startswith("#"):
            continue
        found.append(target.split("#", 1)[0])
    return [item for item in found if item]


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def check(folder: Path, company: str = "", known: Any = None, rules: bool = True) -> Dict[str, Any]:
    """{"skill", "errors", "warnings"} for one skill folder. `company`: the company's prefix, when it has one. `known`: the legal values of the `task-*` keys (`skillcatalog.Legal`):
    with it, a domain, a system or a repository the copy does not know is a warning. `rules` False (a skill in a repository, which the company has not taken in): the harness's own
    rules of place and name do not apply."""
    owned = PREFIXES + ((company + "-",) if company else ())
    errors: List[str] = []
    warnings: List[str] = []
    result = {"skill": folder.name, "errors": errors, "warnings": warnings}
    file = folder / "SKILL.md"
    if not file.is_file():
        errors.append(say("skill.no_file"))
        return result
    if escapes(file):
        errors.append(say("skill.escapes"))
        return result
    try:
        text = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        errors.append(say("skill.unreadable", error=error))
        return result
    fields, body = frontmatter(text)
    if not fields:
        errors.append(say("skill.no_frontmatter"))
        return result
    from . import skillboard  # noqa: PLC0415 - it reads frontmatter through this module

    errors.extend(say("skill.board.value", key=key) for key in skillboard.problems(fields))
    name = fields.get("name", "")
    if not name:
        errors.append(say("skill.name.missing"))
    else:
        if name != folder.name:
            errors.append(say("skill.name.folder", name=name, folder=folder.name))
        if not legal_name(name):
            errors.append(say("skill.name.form"))
        if name.startswith("domain-") and not DOMAIN_NAME.match(name):
            errors.append(say("skill.name.domain"))
        elif rules and not name.startswith(owned):
            warnings.append(say("skill.name.prefix", prefixes=", ".join(owned)))
    description = fields.get("description", "")
    if not description:
        errors.append(say("skill.desc.missing"))
    else:
        if len(description) < MIN_DESCRIPTION:
            errors.append(say("skill.desc.short", count=len(description), minimum=MIN_DESCRIPTION))
        if len(description) > MAX_DESCRIPTION:
            errors.append(say("skill.desc.long", count=len(description), maximum=MAX_DESCRIPTION))
        elif len(description) > WIDE_DESCRIPTION:
            warnings.append(say("skill.desc.wide", count=len(description), limit=WIDE_DESCRIPTION))
        if not WHEN.search(description):
            warnings.append(say("skill.desc.when"))
    if name.startswith(owned):
        if fields.get("type") not in ("unit", "workflow"):
            warnings.append(say("skill.type"))
        if not fields.get("specificTo"):
            warnings.append(say("skill.specific.missing"))
        elif DOMAIN_NAME.match(name) and str(fields["specificTo"]).lower() != name.split("-")[1]:  # a domain name matches in any case
            warnings.append(say("skill.specific.domain", actual=fields["specificTo"], expected=name.split("-")[1]))
    from . import kindskills, skillcatalog  # noqa: PLC0415 - they read frontmatter through this module

    place = folder.resolve().parent.as_posix()
    wrong = kindskills.bad_kinds(fields)
    if wrong:
        errors.append(say("skill.kind.unknown", kinds=", ".join(wrong), known=", ".join(kindskills.tasks.KINDS)))
    keys = skillcatalog.attr_keys(fields)
    if known is not None:
        for key, values in known.unknown({key: skillcatalog.words(fields, skillcatalog.FIELD[key]) for key in ("domains", "systems", "repos")}).items():
            legal = known[key] or set()
            warnings.append(say("skill.attr.unknown", key=skillcatalog.FIELD[key], values=", ".join(values), known=", ".join(sorted(legal)[:12]) or "-"))
    if rules and keys and place.endswith("/" + SKILLS_DIR):  # a skill for some tasks only costs every chat when it stays where Copilot loads it
        errors.append(say("skill.kind.place", keys=", ".join(keys), folder=kindskills.SKILLS_DIR))
    if rules and not keys and place.endswith("/" + kindskills.SKILLS_DIR):  # nothing would ever name it to the agent
        errors.append(say("skill.kind.missing", keys=", ".join(skillcatalog.FIELD[key] for key in skillcatalog.KEYS)))
    lines = len(body.splitlines())
    if lines > MAX_BODY:
        errors.append(say("skill.body.long", count=lines, maximum=MAX_BODY))
    elif lines > BIG_BODY:
        warnings.append(say("skill.body.big", count=lines, limit=BIG_BODY))
    for link in links_of(body):
        target = (folder / link).resolve()
        if not target.exists():
            errors.append(say("skill.link", link=link))
    if not re.search(r"(?mi)^#{2,3}\s+gotchas\b", body):
        warnings.append(say("skill.gotchas"))
    if ".claude/" in text:
        warnings.append(say("skill.claude"))
    secret = SECRET.search(text)
    if secret:
        warnings.append(say("skill.secret", what=secret.group(1)))
    warnings += orphans(folder, text)
    return result


def orphans(folder: Path, skill_text: str) -> List[str]:
    """Files in references/, templates/, scripts/ or assets/ that no text of the skill names. Copilot opens a file only when a link points at it.
    (doctor-split) The folder is walked once: it was walked twice, once for the texts and once for the files, about 570 folder listings for the shipped skills."""
    files: List[Path] = []
    for here, folders, names in os.walk(folder):
        folders.sort()
        files += [Path(here) / name for name in names if os.path.isfile(os.path.join(here, name))]  # a broken link is no file, as before
    texts = [skill_text]
    for item in sorted(path for path in files if path.suffix == ".md"):
        if item.name != "SKILL.md" or item.parent != folder:
            try:
                texts.append(item.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                pass
    joined = "\n".join(texts)
    found = []
    for name in RESOURCE_DIRS:
        for item in sorted(path for path in files if path.relative_to(folder).parts[0] == name and len(path.relative_to(folder).parts) > 1):
            if item.name != ".gitkeep" and "__pycache__" not in item.parts:  # Python's own cache of a script
                relative = item.relative_to(folder).as_posix()
                if relative not in joined and item.name not in joined:
                    found.append(say("skill.orphan", path=relative))
    return found


def hollow(folder: Path) -> bool:
    """No file anywhere in it: what an upgrade by an older engine leaves of a skill that moved out. Not a skill, so not checked."""
    return not any(names for _here, _folders, names in os.walk(folder))


def check_all(root: Path, only: List[str] | None = None) -> List[Dict[str, Any]]:
    """Every skill of every place the catalog reads (`skillcatalog.roots`), or the named ones (a skill's name, a folder name or a path). A skill in a repository is not taken in:
    what would be an error there is a warning. A name two taken-in skills have is an error on both."""
    from . import skillcatalog  # noqa: PLC0415 - it reads frontmatter with this module

    found = skillcatalog.entries(root)
    by_folder = {item["folder"].resolve(): item for item in found}
    base = root / SKILLS_DIR
    if only:
        folders = []
        for item in only:
            path = Path(item)
            if path.is_dir() or path.is_absolute():
                folders.append(path)
            else:
                page = skillcatalog.page_of(root, item)
                folders.append(page.parent if page else base / item)
    else:
        folders = [item for item in sorted(base.iterdir()) if item.is_dir() and not hollow(item)] if base.is_dir() else []
        have = {item.resolve() for item in folders}
        folders += [item["folder"] for item in found if item["folder"].resolve() not in have]
        have |= {item.resolve() for item in folders}
        folders += [item.parent for item in skillcatalog.escaping(root) if item.parent.resolve() not in have]  # a skill the catalog does not read, for a link that leaves its place: named as an error
    company = effective_prefix(root)
    owners = toolpack_names(root)
    known = skillcatalog.Legal(root)
    dups = skillcatalog.twice(found)
    results = []
    for folder in folders:
        entry = by_folder.get(folder.resolve())
        if entry is not None and entry["owner"] == "pack":
            prefix = entry["owner_name"]  # a tool pack's skill is named from the pack's name
        else:
            prefix = next((name for name in owners if folder.name.startswith(name + "-")), company)
        result = check(folder, prefix, known, rules=entry is None or entry["taken_in"])
        if entry is not None and not entry["taken_in"]:
            result["warnings"] = result["errors"] + result["warnings"]  # not the company's skill: advice, not a fault of the harness's
            result["errors"] = []
        if entry is not None and entry["taken_in"] and entry["name"] in dups:
            result["errors"].append(say("skill.twice", name=entry["name"], places=", ".join(dups[entry["name"]])))
        results.append(result)
    return results
