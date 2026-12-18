"""Making a task from the board (1.6, B73): what the dialog sends is checked here, and the first message is made here. A page only shows the dialog.

The board makes a new chat in VS Code (`vslink`, `createSession`) and sends it one message. The chat opens the task itself, with the skill `harness-my-task` (a new task) or
`harness-task-fork` (a task forked from one that exists). The chat is made with `isolation: folder` (no worktree) and the mode `interactive`: neither can be chosen.
The words of the first message are English and fixed; the person's text goes in as it is, last. `[ZH]` is added only when the person chose Chinese.

Everything the page sends is checked again here: the name as `task new` takes it, the kind, the fork source (a task that exists), the text, the model (one the host lists now) and its
thinking level, the reply language, the knowledge base domains (folders a knowledge base has now; none is a choice). A value that is not allowed is refused with the reason; nothing is made.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional

from core import ahp, domainskills, messages, tasks, toolpacks
from core.paths import utc_now

from . import chatsend, intake, superfiles, task as task_ops, tasklife
from .common import CommandError

MAX_TEXT = 10000  # characters of what the person asks for
MAX_DOMAINS = 20  # domains a request may name (a knowledge base has few)
MAX_LINKS = 10  # tickets a new task may be linked to at once
MAX_WRITES = 50  # connections a new task may open for writes at once
PERMISSIONS = {"allow-all": "default"}  # the page's word -> `config.autoApprove` of the host. One only. The word stays "allow-all" while the page still sends it (the front end is changed later); the value is the host's default (hook extension): no chat of the board runs on Allow all, the extension judges every call and Copilot's own lock is the backstop
DEFAULT_PERMISSION = "allow-all"
KEEP_PENDING = 3600.0  # seconds a made chat waits for its task to appear before the board lets go of it


def refusal(why: str, /, **values: Any) -> CommandError:
    return CommandError(messages.text(f"create.refused.{why}", **values))


def text_field(data: Dict[str, Any], key: str) -> str:
    """A field of the request as text. A field that is not text (a list, a number, an object) is refused: the page never sends one."""
    value = data.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise refusal("field", field=key)
    return value.strip()


def known_names(root: Any) -> List[str]:
    """The names of every task folder (open or closed), as they are on disk."""
    return [task_ops.name_of(item) for item in tasks.folders(root)]


TITLE_MAX = 80  # characters of the display name (1.8.5, `boardserve.TITLE_MAX`)


def title_of(data: Dict[str, Any]) -> str:
    """1.9.2 (U3): the optional display name of the form: one line, at most TITLE_MAX characters, no control or format characters, as `/api/title` takes it. Empty: none."""
    raw = data.get("title")
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise refusal("field", field="title")
    title = raw.strip()
    if len(title) > TITLE_MAX:
        raise refusal("title.long", limit=TITLE_MAX)
    if any(ord(char) < 32 or 127 <= ord(char) < 160 or unicodedata.category(char) in ("Cf", "Zl", "Zp", "Cs", "Co") for char in title):
        raise refusal("title.bad")
    return title


def settings_of(root: Any, raw: Any) -> Dict[str, Any]:
    """1.9.2 (N2): what the person chose in the form's This task panel, checked, and only what differs from a task's defaults: `{writes: [connection names], review: n, workers: n, credits: n, autorun: True}`.
    A connection must be one the policy lists and may be opened whole (`outside.may_open_any`: QAT and PROD only when read-only); the numbers are the ranges of the Subagents switches. The linked tickets are
    not here: they are the form's `links`. Anything not right is refused with the reason, and nothing is made."""
    from core import config, systems as outside

    from . import subagents

    if raw is None or raw == {}:
        return {}
    if not isinstance(raw, dict):
        raise refusal("field", field="settings")
    out: Dict[str, Any] = {}
    names = raw.get("writes")
    if names is not None:
        if not isinstance(names, list) or len(names) > MAX_WRITES or not all(isinstance(item, str) for item in names):
            raise refusal("field", field="settings")
        systems = config.policy_or_empty(root, "tools").get("systems") or {}
        wanted = sorted({" ".join(item.split()).lower() for item in names if item.strip()})
        for name in wanted:
            system = systems.get(name)
            if not isinstance(system, dict):
                raise refusal("writes.unknown", name=name[:80])
            if outside.may_open_any(system):
                raise refusal("writes.closed", name=name[:80])
        if wanted:
            out["writes"] = wanted
    if any(key in raw for key in ("review", "workers", "credits")):
        review, workers = raw.get("review"), raw.get("workers")
        credits: Any = raw["credits"] if "credits" in raw else subagents.KEEP
        for value in (review, workers, raw.get("credits")):
            if isinstance(value, (list, dict)):
                raise refusal("field", field="settings")
        number, count, limit = subagents.checked_values(root, review if review not in ("", False) else None, workers if workers not in ("", False) else None, credits)  # the messages of the Subagents window
        if number:
            out["review"] = number
        if count and count > 1:
            out["workers"] = count
        if limit is not subagents.KEEP and limit is not None:
            out["credits"] = limit
    if raw.get("autorun") is True:
        out["autorun"] = True
    elif "autorun" in raw and raw["autorun"] not in (False, None):
        raise refusal("field", field="settings")
    return out


def validate(root: Any, data: Dict[str, Any], models: List[Dict[str, Any]], waiting: Iterable[str] = ()) -> Dict[str, Any]:
    """The plan of a create from the request of the page, or a CommandError that says what is wrong. `models`: what the host lists now (`ahp.models_of`); `waiting`: the names of chats made
    by this board whose task does not exist yet. The mode, the isolation and the other settings of the chat are not read from the request."""
    name = tasklife.clean_name(text_field(data, "name"))  # the rules of `task new`, with its messages
    existing = {item.lower() for item in known_names(root)} | {item.lower() for item in waiting}  # open and closed tasks keep their names; the case does not tell two apart (U3). 1.9.15: the name of an archived task is free again
    if name.lower() in existing:
        raise refusal("exists", name=name, free=free_name(name, existing))
    kind = text_field(data, "kind")
    if kind not in tasks.KINDS:
        raise refusal("kind", kinds=", ".join(tasks.KINDS))
    tier = text_field(data, "tier")  # the Quick switch of New task: "light" (TASK.md only: no requirement to confirm, no plan) or "" (the kind's own tier)
    if tier not in ("", "light"):
        raise refusal("tier")
    if tier and kind in tasks.WRITES_BACK:  # a light task has no DEV/: a kind that changes a repository cannot be light
        raise refusal("tier.writes", kind=kind)
    source = text_field(data, "source")
    if source and source not in known_names(root):
        raise refusal("source", source=source)
    skill = text_field(data, "skill")  # a skill of the board's window that opens a task (1.8.2)
    if skill and not skillsend().known(root, skill):
        raise refusal("skill", skill=skill[:80])
    text = text_field(data, "text")
    if not text and not skill:
        raise refusal("text.empty")
    if len(text) > MAX_TEXT:
        raise refusal("text.long", limit=MAX_TEXT)
    if any(ord(char) < 32 and char not in "\n\r\t" for char in text):
        raise refusal("text.bad")
    lang = text_field(data, "lang") or "en"
    if lang not in chatsend.LANGS:
        raise refusal("lang")
    permission = text_field(data, "permission") or DEFAULT_PERMISSION
    if permission not in PERMISSIONS:
        raise refusal("permission")
    model = model_of(data, models)
    then = follow_up(root, skill, text, lang)
    title = title_of(data)
    attached = attached_names(data)
    if len(attached) > chatsend.MAX_FILES:
        raise refusal("files.count", n=chatsend.MAX_FILES)
    start = dict(settings_of(root, data.get("settings")), **({"title": title} if title else {}), **({"files": attached} if attached else {}), **({"tier": tier} if tier else {}))  # what `task new` puts on the task (tasklife.stash_start)
    return {"name": name, "start": start, "title": title, "kind": kind, "tier": tier, "source": source, "text": text, "skill": skill, "skill_call": skillsend().call(root, skill) if skill and skillsend().call(root, skill) != "/" + skill else "", "then": then, "lang": lang, "permission": permission, "approve": PERMISSIONS[permission], "model": model,
            "links": links_of(data, root), "domains": domains_of(root, data), "domain_choice": bool(intake.kb_domains(root)), "domains_open": data.get("domains_open") is True, "attached": attached,
            "new_domains": [item for item in domains_of(root, data) if not domainskills.find(domainskills.domains(root), item)]}


def free_name(name: str, existing: Iterable[str]) -> str:
    """1.9.2 (U3): the first of `<name>-2`, `<name>-3`, ... that no task has, cut so that it still fits the 48 characters."""
    taken = {item.lower() for item in existing}
    for number in range(2, 1000):
        tail = f"-{number}"
        found = name[: tasklife.NAME_LIMIT - len(tail)].rstrip("-") + tail
        if found.lower() not in taken:
            return found
    return name


def skillsend() -> Any:
    from . import skillsend as module  # it imports this module

    return module


def follow_up(root: Any, skill: str, text: str, lang: str) -> str:
    """The second message of a task made for a skill only a person starts (`disable-model-invocation`): `/<skill> <what the person typed>`, which the board sends once the
    first turn (open the task) is over. An agent cannot load such a skill, so "Use the skill" in the first message would leave it stuck (1.8.2). Empty for any other skill."""
    if not skill or not skillsend().user_only(root, skill):
        return ""
    return skillsend().message(root, {"skill": skill, "words": text, "lang": lang})


def links_of(data: Dict[str, Any], root: Any = None) -> List[str]:
    """The tickets the person typed (`ado:300100`, several), without repeats. Each must be `<type>:<id>` as `task link` takes it; the harness does not look for the type here (a link of a type no tool pack knows still shows as text)."""
    raw = data.get("links")
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        raw = raw.replace(",", " ").split()
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise refusal("field", field="links")
    found = list(dict.fromkeys(item.strip() for item in raw if item.strip()))
    if len(found) > MAX_LINKS:
        raise refusal("links.many", limit=MAX_LINKS)
    for item in found:
        if not toolpacks.LINK.match(item):
            raise refusal("links.long" if re.match(r"^[a-z][a-z0-9]{0,15}:[A-Za-z0-9._#/-]+$", item) else "links.form", ref=item[:40], limit=64)
        if root is not None:
            try:
                tasklife.check_link_type(root, item)
            except CommandError as error:
                raise refusal("links.type", why=str(error)) from None
    return found


def links_text(raw: Any) -> List[str]:
    """The tickets in a field that may still be wrong: only the words, for the preview."""
    if isinstance(raw, str):
        raw = raw.replace(",", " ").split()
    return list(dict.fromkeys(item.strip() for item in raw if isinstance(item, str) and item.strip())) if isinstance(raw, list) else []


def domains_of(root: Any, data: Dict[str, Any]) -> List[str]:
    """The knowledge base domains the person ticked, as their folders have them (a name matches in any case), without repeats. A domain no knowledge base has is refused, with the ones it has."""
    raw = data.get("domains")
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_DOMAINS or not all(isinstance(item, str) for item in raw):
        raise refusal("field", field="domains")
    try:
        return tasklife.known_domains(root, [item for item in raw if item.strip()], new_ok=data.get("kind") == "kb")  # a `kb` task may learn a domain the knowledge base has no folder for yet
    except CommandError:
        known = ", ".join(intake.kb_domains(root)) or "-"
        raise refusal("domain", names=", ".join(item.strip()[:80] for item in raw if item.strip() and not domainskills.find(domainskills.domains(root), item.strip())), known=known) from None


def preview(root: Any, data: Dict[str, Any], models: List[Dict[str, Any]], waiting: Iterable[str] = ()) -> Dict[str, Any]:
    """The first message as it would go now, and what is wrong with the fields (`problem`, empty when nothing). A field that is not right yet is shown as a <placeholder>, so the person sees the
    message grow while typing; the message is made by the same `first_message` as the real one, which is made only from a plan `validate` passed."""
    try:
        plan = validate(root, data, models, waiting)
        return {"text": first_message(plan), "then": plan["then"], "problem": "", "model": plan["model"] or {}, "permission": plan["permission"]}
    except CommandError as error:
        problem = str(error)
    def word(key: str) -> str:
        value = data.get(key)
        return "".join(char for char in value if char >= " " or char in "\n\r\t").strip() if isinstance(value, str) else ""
    known = domainskills.domains(root)
    wanted = data.get("domains") if isinstance(data.get("domains"), list) else []
    plan = {"name": word("name")[:80] or "<task name>", "kind": word("kind") if word("kind") in tasks.KINDS else "<kind>", "tier": "light" if word("tier") == "light" else "", "source": word("source") if word("source") in known_names(root) else "",
            "text": word("text")[:MAX_TEXT] or "<what to do>", "links": [item for item in (links_text(data.get("links"))) if toolpacks.LINK.match(item)][:MAX_LINKS], "lang": word("lang") if word("lang") in chatsend.LANGS else "en",
            "domains": list(dict.fromkeys(found for found in (domainskills.find(known, item.strip()) or (item.strip() if word("kind") == "kb" and domainskills.NAME.match(item.strip()) else None) for item in wanted if isinstance(item, str)) if found))[:MAX_DOMAINS],
            "domain_choice": bool(known), "domains_open": data.get("domains_open") is True, "new_domains": [item for item in wanted if isinstance(item, str) and not domainskills.find(known, item.strip())],
            "attached": attached_names(data)[:chatsend.MAX_FILES]}
    skill = word("skill")
    plan["skill"] = skill if skillsend().known(root, skill) else ""
    if plan["skill"] and plan["text"] == "<what to do>":
        plan["text"] = ""
    try:
        plan["then"] = follow_up(root, plan["skill"], plan["text"], plan["lang"])
    except CommandError:
        plan["then"] = skillsend().call(root, plan["skill"])
    if plan["skill"] and skillsend().call(root, plan["skill"]) != "/" + plan["skill"]:
        plan["skill_call"] = skillsend().call(root, plan["skill"])  # Copilot does not list a skill kept in .harness/skills/, the company or a tool pack: the message says where its file is
    return {"text": first_message(plan), "then": plan["then"], "problem": problem, "model": {}, "permission": DEFAULT_PERMISSION}


def model_of(data: Dict[str, Any], models: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The model, thinking level and context size in the shape of `message.model`, or None (the chat keeps VS Code's own choice). Only a model the host lists now, only a level and a size it has."""
    wanted, level, size = text_field(data, "model"), text_field(data, "thinking"), data.get("context")
    if not wanted:
        if level:
            raise refusal("thinking")
        if size not in (None, "", 0, "0"):
            raise refusal("context")
        return None
    listed = {item["id"]: item for item in models}
    if wanted not in listed:
        raise refusal("model")
    levels = (listed[wanted].get("thinking") or {}).get("levels") or []
    if level and level not in levels:
        raise refusal("thinking")
    found = ahp.context_size(listed[wanted], size)
    if found is None:
        raise refusal("context")
    return ahp.model_choice(listed[wanted], level, found)


def one_click_model(models: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The model of a chat that a click starts and nobody chose a model for: Copilot Fusion at Standard when the host lists it, else None (VS Code's own choice)."""
    found = next((item for item in models if item["id"] == ahp.FUSION_ID), None)
    return ahp.model_choice(found, ahp.FUSION_STANDARD if ahp.FUSION_STANDARD in ((found.get("thinking") or {}).get("levels") or []) else "") if found else None


FIRST = "Do it first, before you read, look anything up or ask a question: questions about the work come after, inside the task. "  # 1.8.60: an agent read and asked for 18 minutes before it opened the task (generic-grill-me froze `task new`)


def first_message(plan: Dict[str, Any]) -> str:
    """The first message to the new chat: a fixed English head (which skill, the name and the kind, the source of a fork), then what the person asked for, as typed."""
    if plan["source"]:
        head = ("This task is made from the board. Use the skill harness-task-fork to start it from the task below (harness task fork). "
                f"{FIRST}The name, the kind and the source are given: do not ask for them.\n"
                f"- New task name: {plan['name']}\n- Kind: {plan['kind']}\n- Fork from: {plan['source']}")
    else:
        head = ("This task is made from the board. Use the skill harness-my-task to open it now (harness task new). "
                f"{FIRST}The name and the kind are given: do not ask for them.\n"
                f"- Task name: {plan['name']}\n- Kind: {plan['kind']}")
    if plan.get("tier"):  # `task new` takes the tier from what the board kept (tasklife.board_tier); the line tells the agent what kind of task it opens
        head += f"\n- Tier: {plan['tier']} (TASK.md only: no requirement to confirm and no plan; it changes no repository)"
    head += domain_line(plan)
    what = plan["text"]
    if plan.get("then"):
        what = (f"Open the task, then end your turn: do nothing else. The board then sends the start of the skill {plan['skill']} in this chat, and the work starts there. "
                "It is a skill only the person starts: do not try to load it.")
    elif plan.get("skill"):
        what = (plan.get("skill_call") or f"Use the skill {plan['skill']}.") + (f" {plan['text']}" if plan["text"] else "")
    if plan.get("links"):
        head += f"\n- Tickets to link: {', '.join(plan['links'])} (run harness task link add <ref> --task <name> for each once the task is open; do not ask)"
    return chatsend.compose(head + "\n\nWhat to do:\n" + what + superfiles.first_line(plan["name"], plan.get("attached") or []), plan["lang"], [])


def attached_names(data: Dict[str, Any]) -> List[str]:
    """1.9.11: the names the files of a new task get in its `REF/attached/`, in the order the board stashes them (`Board.create`): the files attached in the form, then the super agent's files the
    form carries by reference (`super_files`). The preview has no file bytes: it sends `file_names` in the same order. Names only, nothing is checked on disk here."""
    own = data.get("attachments")
    if not isinstance(own, list) and data.get("super_files") and not isinstance(data.get("file_names"), list):
        own = []  # a create that sends Super files and no tray list (not the page): the names come from the files it sends
    if isinstance(own, list):
        names = [str(item.get("name") or "") for item in own if isinstance(item, dict)] + [superfiles.name_of(ref) for ref in superfiles.refs_of(data.get("super_files"))]
    else:
        names = [str(item) for item in data.get("file_names") or [] if isinstance(item, str)] if isinstance(data.get("file_names"), list) else []
    return superfiles.unique_names(names[:chatsend.MAX_FILES + 1]) if names else []


def domain_line(plan: Dict[str, Any]) -> str:
    """The knowledge base line of the first message. Nothing when the knowledge base has no domain to choose from; `none` when it has and the person chose none (the agent then does not ask);
    `not chosen` when the form left it open (`domains_open`: a form the super agent filled without a domain): the agent asks once the task is open."""
    if plan.get("new_domains"):  # `task set-domain` knows only the folders that exist: a new one goes with `task new`
        return f"\n- Knowledge base domains: {', '.join(plan['domains'])} (give each to harness task new with --domain; do not ask which)"
    if plan.get("domains"):
        return f"\n- Knowledge base domains: {', '.join(plan['domains'])} (set them with harness task set-domain once the task is open; do not ask which)"
    if plan.get("domain_choice") and plan.get("domains_open"):
        return "\n- Knowledge base domains: not chosen (once the task is open, ask the person which fit, then set them with harness task set-domain; none is a valid answer; under autorun set no domain and do not ask)"
    return "\n- Knowledge base domains: none (do not set a domain and do not ask which)" if plan.get("domain_choice") else ""


def pending(plan: Dict[str, Any], text: str, session: str, chat: str, title: str = "") -> Dict[str, Any]:
    """What the board remembers of a chat it made until the task exists: to bind them (`chatlink.adopt`) and to keep the model for the next messages."""
    return {"name": plan["name"], "kind": plan["kind"], "source": plan["source"], "lang": plan["lang"], "permission": plan["permission"], "model": plan["model"], "text": text,
            "session": session, "chat": chat, "title": title, "made_at": utc_now(), "clock": 0.0}
