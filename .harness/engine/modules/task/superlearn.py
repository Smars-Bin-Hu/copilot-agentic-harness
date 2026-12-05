"""The super agent learns by itself (super agent rework, delivery 3; DESIGN-growth). Code counts, stores, expands and keeps accounts; the agent names and tidies; the person undoes.

  habits     `candidates(root)`: the journal of the last DAYS days (`pressed` by the person, `did` done by the board) is read for routines: the same task, within SPAN seconds, MIN_STEPS to MAX_STEPS actions in order, only actions that carry no text
             (`COUNT_ACTS`), no other action on that task between, and the same sequence on MIN_TASKS different tasks. A sequence of a routine the person removed is never counted again. Code never reads the person's words here.
  sentence   `note_direct`: the person's direct messages to tasks (`/api/super/send`). The same sentence (no difference in space or punctuation) sent SENTENCE_TIMES times to tasks of one kind becomes a house rule
             `send:<kind>` with `from: counted` (no model call), through `supermemory.commit`, so the normal change record and its undo work. `counted_sentences` gives them to `superprompt`.
  learn      kind `learn`, `step(brain)`: at most once a local day (`last` is set when the answer comes back, `after_turn`; a turn that got no answer is sent once more after RETRY_AFTER, TRIES a day at most), only when there is a routine to name or SINCE_CHANGES changes of rules and facts since the last learn, only while the Super page was seen in the last SEEN_WITHIN seconds,
             the chat idle for IDLE seconds, and never ahead of the person's queued words. It carries the candidates as action names, and all rules and facts (MATERIAL characters at most; no task material, no digest). The answer is one
             `<harness-home>` block that may hold `{"op": "name", "routine": "<id>", "name": "<lower-case-dashed>", "text": "<one sentence>"}` too (`judge_name`); a merge is `set` and `drop`. Same checks as any change (`supermemory`); nothing is pressed.
  routine    `skills/<name>/SKILL.md` (the agent's name and sentence: free zone) and `skills/<name>/steps.json` (code only): `steps`, `counted`, `state` (trial | on | archived), `uses`, `trial_ok`, `misses`, `last_used`, `created`, `seq`.
             A routine is live while its SKILL.md is there. At most MAX_ROUTINES. `shown` lists the live ones for the page (`{name, text, steps, state, uses, ...}`).
  use        the page: `use` (`{op: routine, name, task}`) and `go` (`{op: routine-go, name, task, card}`) on `/api/super/learned`; the agent: a proposal `{"kind": "routine", "name", "task"}`, which `expand` turns into the stored steps (the agent cannot add or drop one).
             Trial: the first TRIAL_USES uses are one card that lists the steps with one "do these steps" action; pressed, it counts; after TRIAL_USES pressed cards the state is `on` and a use runs the steps at once (each step its own press: held where held, undo for each).
             A card not pressed is a miss; MISS_LIMIT in a row archive the routine; UNUSED_DAYS without a use archive it (a `home` line in the journal). Only actions of `COUNT_ACTS` are ever expanded: a step that is not in it is never pressed.
  unused     a rule of origin `counted` that `superprompt` has not added for UNUSED_DAYS (`used_at` in the state; a rule never used counts from the day it was made) is taken away by `supermemory.remove` (the path of a person's delete: record, undo, a `home` line with `why: unused`).
             A rule of origin `tidy` or `said` is never taken away by code: it carries the person's own preferences and goes through the 30-day review question (`supermemory.due_reviews`) like the person's own rules.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import messages, redact

from . import superact, superhome, superjournal, supermemory, superskills, superundo, superview

KIND = "learn"
FILE = "learn.json"  # in the home (code zone)
DAYS = 30
SPAN = 10 * 60  # seconds from the first to the last action of one routine
MIN_STEPS, MAX_STEPS, MIN_TASKS = 2, 5, 3
COUNT_ACTS = ("save report", "accept", "archive", "close", "pause", "resume", "stop", "retry", "compact")  # actions without text. `review set` is left out: it needs a number the journal does not keep
PRESSED_NAME = {"report": "save report"}  # the page's name of an act (`boardacts.describe`) -> the action
MAX_ROUTINES = 10
TRIAL_USES = 2
MISS_LIMIT = 3
UNUSED_DAYS = 60
CARD_TTL = 24 * 3600  # seconds after which a card nobody pressed is a miss
CARDS_KEPT = 30
SEEN_USE_KEPT = 200
SENTENCE_TIMES = 3
SENTENCE_MAX = 200  # a rule is at most this long
SENTENCES_KEPT = 200
SEEN_WITHIN = 120
IDLE = 120
SINCE_CHANGES = 5
MATERIAL = 3000
TRIES = 2  # learn turns sent in one day when the first got no answer
RETRY_AFTER = 300.0  # seconds between two looks at whether a learn turn is due (a look reads the journal)
MAX_NAME_TEXT = 300
LANGUAGES = {"en": "English", "zh": "Chinese"}  # the `language` setting, named for the learn request
STATES = ("trial", "on", "archived")

REQUEST = ("Tidy your home. Below are your house rules and facts, and the routine candidates the board counted. Answer with one <harness-home> block and nothing that presses anything:\n"
           "- rules or facts that say the same thing: `set` the one you keep and `drop` the others;\n"
           "- drop what is stale or what a newer one contradicts;\n"
           "- a candidate that is really a way of working: {\"op\": \"name\", \"routine\": \"<id>\", \"name\": \"<lower-case-dashed>\", \"text\": \"<one sentence>\"}. You cannot change its steps.\n"
           "Write no proposals. When nothing is worth changing, write no block.")
SHOWN = "Tidying my home"


def _say(key: str, **values: Any) -> str:
    try:
        return messages.text(key, **values)
    except Exception:  # noqa: BLE001
        return key


def refuse(code: str) -> Dict[str, Any]:
    reasons = {"routine": "super.learn.why.routine", "archived": "super.learn.why.archived", "task": "super.learn.why.task", "card": "super.learn.why.card", "unpaired": "super.learn.why.unpaired", "failed": "super.learn.why.failed", "op": "super.learn.why.op"}
    return {"ok": False, "why": code, "reason": _say(reasons.get(code, reasons["failed"]))}


# --- the state file --------------------------------------------------------------------------------------

def load(root: Path) -> Dict[str, Any]:
    """`{last, mark, sentences, cards, used, used_at, seen_use, tries}`; a file that is not there or not readable is the empty state. `used`: item id of a rule -> how many times `superprompt` added it; `used_at`: item id -> the day of the last time;
    `seen_use`: the keys already counted; `tries`: `{day, n, ts}`, the learn turns sent on that day (`last` is set only when an answer came back, see `after_turn`)."""
    found = superhome.read_json(Path(root), FILE).value
    data = found if isinstance(found, dict) else {}
    return {"last": str(data.get("last") or ""), "mark": int(data["mark"]) if isinstance(data.get("mark"), int) and not isinstance(data.get("mark"), bool) else 0,
            "sentences": data["sentences"] if isinstance(data.get("sentences"), dict) else {}, "cards": data["cards"] if isinstance(data.get("cards"), dict) else {},
            "used": data["used"] if isinstance(data.get("used"), dict) else {}, "used_at": data["used_at"] if isinstance(data.get("used_at"), dict) else {},
            "seen_use": [str(one) for one in data["seen_use"]] if isinstance(data.get("seen_use"), list) else [], "tries": data["tries"] if isinstance(data.get("tries"), dict) else {}}


def save(root: Path, data: Dict[str, Any]) -> bool:
    return superhome.write_json(Path(root), FILE, data).ok


def _short(task: Any) -> str:
    return str(task or "").rsplit("/", 1)[-1]


def _today(day: str = "") -> str:
    return day or superhome.local_day()


# --- habits: routines from the journal -------------------------------------------------------------------------------

def _stamp(value: Any) -> Optional[float]:
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def events(root: Path, today: str = "") -> List[Tuple[float, str, str, bool]]:
    """`(time, task, act, counts)` of what was pressed in the last DAYS days, oldest first: every press of the person, and every press of the board that ended `done` (a reverse or a repeat is not one)."""
    first = (date.fromisoformat(_today(today)) - timedelta(days=DAYS)).isoformat()
    out: List[Tuple[float, str, str, bool]] = []
    days = [day for day in superjournal.days(root) if day >= first]
    taken_back = {str(line.get("undo_of")) for day in days for line in superjournal.read(root, day)["lines"] if line.get("kind") == "did" and line.get("undo_of")}  # the person undid it: not a habit (breaker, delivery 2-3)
    for day in days:
        for line in superjournal.read(root, day)["lines"]:
            kind, moment = line.get("kind"), _stamp(line.get("at"))
            if moment is None:
                continue
            act = str(line.get("act") or "")
            if kind == "pressed" and line.get("result") == "done":
                act = PRESSED_NAME.get(act, act)
            elif not (kind == "did" and line.get("state") == "done" and not line.get("undo_of") and not line.get("redo_of") and str(line.get("cid")) not in taken_back):
                continue
            task = _short(line.get("task"))
            if task and act:
                out.append((moment, task, act, act in COUNT_ACTS))
    out.sort(key=lambda one: one[0])
    return out


def sequences(found: List[Tuple[float, str, str, bool]]) -> Dict[Tuple[str, ...], List[str]]:
    """The runs of the events: for each task, the actions that follow each other with nothing else between, MIN_STEPS to MAX_STEPS of them within SPAN seconds. `{sequence: [tasks]}`."""
    by_task: Dict[str, List[Tuple[float, str, bool]]] = {}
    for moment, task, act, counts in found:
        by_task.setdefault(task, []).append((moment, act, counts))
    out: Dict[Tuple[str, ...], List[str]] = {}

    def flush(task: str, run: List[Tuple[float, str]]) -> None:
        if MIN_STEPS <= len(run) <= MAX_STEPS:
            tasks = out.setdefault(tuple(act for _moment, act in run), [])
            if task not in tasks:
                tasks.append(task)

    for task, items in by_task.items():
        run: List[Tuple[float, str]] = []
        for moment, act, counts in items:
            if not counts:
                flush(task, run)
                run = []
                continue
            if run and moment - run[0][0] > SPAN:
                flush(task, run)
                run = []
            run.append((moment, act))
        flush(task, run)
    return out


def seq_id(steps: Any) -> str:
    return "r-" + hashlib.sha1(">".join(steps).encode("utf-8")).hexdigest()[:8]


def blocked(root: Path) -> set:
    """The sequences that are no candidate: of a routine that is live, and of one the person removed."""
    out = set()
    for name in names(root):
        data = read_steps(root, name)
        if data is None:
            continue
        if live(root, name) is not None or data.get("removed"):
            out.add(tuple(data["steps"]))
    return out


def candidates(root: Path, today: str = "") -> List[Dict[str, Any]]:
    """The routines the journal shows that have no name yet: `{id, steps, tasks}`, the most often seen first."""
    try:
        skip = blocked(root)
        found = [{"id": seq_id(steps), "steps": list(steps), "tasks": len(tasks)} for steps, tasks in sequences(events(root, today)).items() if len(tasks) >= MIN_TASKS and steps not in skip]
    except Exception:  # noqa: BLE001 - a helper
        return []
    return sorted(found, key=lambda one: (-one["tasks"], one["id"]))


# --- routines on disk ---------------------------------------------------------------------------------------

def names(root: Path) -> List[str]:
    folder = superhome.path(Path(root), "skills")
    try:
        with os.scandir(str(folder)) as entries:
            return sorted(entry.name for entry in entries if superskills.NAME.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False) and os.path.isfile(os.path.join(entry.path, "steps.json"))) if folder is not None else []
    except OSError:
        return []


def valid_steps(steps: Any) -> bool:
    return isinstance(steps, list) and MIN_STEPS <= len(steps) <= MAX_STEPS and all(isinstance(one, str) and one in COUNT_ACTS for one in steps)


def read_steps(root: Path, name: str) -> Optional[Dict[str, Any]]:
    """The code's file of a routine, or None when it is not there or not what code writes (a step that may not be pressed makes the whole file bad)."""
    if not isinstance(name, str) or not superskills.NAME.fullmatch(name):
        return None
    data = superhome.read_json(Path(root), f"skills/{name}/steps.json").value
    if not isinstance(data, dict) or not valid_steps(data.get("steps")) or data.get("state") not in STATES:
        return None
    return {"steps": list(data["steps"]), "counted": int(data["counted"]) if isinstance(data.get("counted"), int) and not isinstance(data.get("counted"), bool) else 0, "state": data["state"],
            "uses": int(data["uses"]) if isinstance(data.get("uses"), int) and not isinstance(data.get("uses"), bool) else 0, "trial_ok": int(data["trial_ok"]) if isinstance(data.get("trial_ok"), int) and not isinstance(data.get("trial_ok"), bool) else 0,
            "misses": int(data["misses"]) if isinstance(data.get("misses"), int) and not isinstance(data.get("misses"), bool) else 0, "last_used": str(data.get("last_used") or ""), "created": str(data.get("created") or ""),
            "seq": str(data.get("seq") or ""), "removed": data.get("removed") is True}


def write_data(root: Path, name: str, data: Dict[str, Any]) -> bool:
    return superhome.write_json(Path(root), f"skills/{name}/steps.json", data).ok


def live(root: Path, name: str) -> Optional[str]:
    """The sentence of a routine (its SKILL.md without the heading), or None when the file is not there: a routine whose SKILL.md was taken away is not in use."""
    found = superhome.read_text(Path(root), f"skills/{name}/SKILL.md").value
    if not isinstance(found, str) or not found.strip():
        return None
    body = [line for line in found.strip().split("\n")]
    if body and body[0].startswith("# "):
        body = body[1:]
    return " ".join(" ".join(body).split())


def routine(root: Path, name: Any) -> Optional[Dict[str, Any]]:
    """A live routine: `{name, text, steps, state, uses, ...}`, or None."""
    if not isinstance(name, str):
        return None
    data = read_steps(root, name)
    text = live(root, name) if data is not None and not data["removed"] else None  # removed by the person: only an undo of that delete brings it back (`unmark`), never a SKILL.md the agent writes again (breaker, delivery 2-3)
    return None if data is None or text is None else dict(data, name=name, text=text)


def routines(root: Path) -> List[Dict[str, Any]]:
    return [one for one in (routine(root, name) for name in names(root)) if one is not None]


def shown(root: Path, today: str = "") -> List[Dict[str, Any]]:
    """What the page lists: every live routine `{name, text, steps, state, uses, last_used, counted, misses}` (a quick button for `trial` and `on`; `archived` only on the shelf). Never raises."""
    try:
        found = routines(root)
        if stale(root, found, today):
            sweep(root, today)
            found = routines(root)
        return [{key: one[key] for key in ("name", "text", "steps", "state", "uses", "last_used", "counted", "misses")} for one in found]
    except Exception:  # noqa: BLE001 - a helper
        return []


def archive(root: Path, name: str, why: str) -> bool:
    data = read_steps(root, name)
    if data is None or data["state"] == "archived":
        return False
    data["state"] = "archived"
    if not write_data(root, name, data):
        return False
    superjournal.append(root, "home", via="routine", ops=f"archive {name}", why=why)
    return True


def stale(root: Path, found: List[Dict[str, Any]], today: str = "", moment: Optional[float] = None) -> bool:
    """Is there an open card past CARD_TTL, or a routine unused for UNUSED_DAYS (read only: the page asks this at each look)."""
    now = moment if moment is not None else time.time()
    if any(isinstance(card, dict) and card.get("state") == "open" and now - float(card.get("ts") or 0) > CARD_TTL for card in load(root)["cards"].values()):
        return True
    limit = (date.fromisoformat(_today(today)) - timedelta(days=UNUSED_DAYS)).isoformat()
    return any(one["state"] != "archived" and (one["last_used"] or one["created"]) and (one["last_used"] or one["created"]) < limit for one in found) or bool(unused_rules(root, today))


def unused_rules(root: Path, today: str = "") -> List[Tuple[str, str]]:
    """`(item id, last day)` of the rules code counted (`from: counted`, tag `send:<kind>`) that `superprompt` has not added for UNUSED_DAYS. The last day is the last use, else the day the rule was made. Rules of other origins are never in it. Never raises."""
    try:
        limit = (date.fromisoformat(_today(today)) - timedelta(days=UNUSED_DAYS)).isoformat()
        seen = load(root)["used_at"]
        out = []
        for one in supermemory.Work(Path(root)).entries():
            parts = supermemory.note_parts(one["note"])
            if not one["tag"].startswith("send:") or parts["from"] != "counted":
                continue
            last = str(seen.get(one["id"]) or parts["day"] or "")
            if supermemory.DAY.match(last) and last < limit:
                out.append((one["id"], last))
        return out
    except Exception:  # noqa: BLE001 - a helper
        return []


def sweep(root: Path, today: str = "", moment: Optional[float] = None) -> None:
    """The accounts of routines: an open card older than CARD_TTL is a miss; MISS_LIMIT misses in a row, or UNUSED_DAYS without a use, archive the routine. A counted rule unused for UNUSED_DAYS is taken away (`unused_rules`)."""
    day, now = _today(today), moment if moment is not None else time.time()
    try:
        with superhome.lock(root):
            state = load(root)
            changed = False
            for card in state["cards"].values():
                if isinstance(card, dict) and card.get("state") == "open" and now - float(card.get("ts") or 0) > CARD_TTL:
                    card["state"] = "missed"
                    miss(root, str(card.get("name") or ""))
                    changed = True
            if changed:
                save(root, state)
            limit = (date.fromisoformat(day) - timedelta(days=UNUSED_DAYS)).isoformat()
            for item in routines(root):
                if item["state"] != "archived":
                    last = item["last_used"] or item["created"]
                    if last and last < limit:
                        archive(root, item["name"], "unused")
            for item, _last in unused_rules(root, day):
                done = supermemory.remove(root, item, day, via="counted", why="unused")  # the path of a person's delete: record, undo, `home` line
                if done.get("ok"):
                    state = load(root)
                    state["used_at"][item] = day  # an undo of this starts the count again, and the rule is not taken away at the next look
                    save(root, state)
    except (TimeoutError, ValueError):
        return


def miss(root: Path, name: str) -> None:
    """A card of this routine was not pressed."""
    data = read_steps(root, name)
    if data is None or data["state"] == "archived":
        return
    data["misses"] += 1
    write_data(root, name, data)
    if data["misses"] >= MISS_LIMIT:
        archive(root, name, "misses")


# --- naming a candidate (a `name` op of a learn turn) -------------------------------------------------------------

def judge_name(op: Dict[str, Any], work: Any, seen: List[str], who: Dict[str, str], lang: str) -> Tuple[Optional[Dict[str, Any]], str, str]:
    """`supermemory.judge` for `{"op": "name", routine, name, text}`: the candidate must be one the board counts now, the name a new skill name, the sentence short. The change it makes is the skill's SKILL.md (so undo and redo work);
    the steps are the board's own (`write_steps`), never the agent's."""
    rid, name, text = op.get("routine"), op.get("name"), op.get("text")
    if not isinstance(name, str) or not superskills.NAME.fullmatch(name) or name.startswith("send-"):
        return None, "name", ""
    if not isinstance(text, str) or not text.strip():
        return None, "empty", ""
    if len(" ".join(text.split())) > MAX_NAME_TEXT:
        return None, "long", f"{name}/SKILL.md"
    found = getattr(work, "routine_cands", None)
    if found is None:
        found = work.routine_cands = {one["id"]: one for one in candidates(work.root, who.get("day", ""))}
    used = work.__dict__.setdefault("routine_used", {})
    if not isinstance(rid, str) or rid not in found:
        return None, "routine", ""
    if rid in used:
        return None, "dup", f"{name}/SKILL.md"
    if len(routines(work.root)) + len(used) >= MAX_ROUTINES:
        return None, "full", ""
    done, code, item = supermemory.judge({"op": "add", "shelf": "skill", "name": name, "text": f"# {name}\n\n{' '.join(text.split())}"}, work, seen, who, lang)
    if done is None:
        return None, code, item
    done["routine"] = {"id": rid, "name": name}
    used[rid] = name
    return done, "", item


def write_steps(root: Path, work: Any, applied: List[Dict[str, Any]], day: str) -> None:
    """The code's file of each routine that was named in a change: the steps the board counted, state `trial`. A file that cannot be written leaves a skill with no steps, which is not a routine."""
    found = getattr(work, "routine_cands", {}) or {}
    for one in applied:
        info = one.get("routine")
        cand = found.get(info.get("id")) if isinstance(info, dict) else None
        if cand is None:
            continue
        write_data(root, str(info["name"]), {"steps": cand["steps"], "counted": cand["tasks"], "seq": cand["id"], "state": "trial", "uses": 0, "trial_ok": 0, "misses": 0, "last_used": "", "created": day, "removed": False})


def mark_removed(root: Path, item: Any) -> None:
    """The person took a routine's SKILL.md away (`delete`): its sequence is marked, and is never counted again."""
    name = str(item).split("/", 1)[0] if isinstance(item, str) and str(item).endswith("/SKILL.md") else ""
    data = read_steps(root, name) if name else None
    if data is not None:
        data["removed"] = True
        write_data(root, name, data)


def sync_flags(root: Path) -> None:
    """After an undo or a redo of a change: a routine whose SKILL.md is back is no longer marked removed."""
    for name in names(root):
        data = read_steps(root, name)
        if data is not None and data["removed"] and live(root, name) is not None:
            data["removed"] = False
            write_data(root, name, data)


# --- the sentence you always add --------------------------------------------------------------------------------

def normalize(text: Any) -> str:
    """The sentence without case, space and punctuation: two sentences that differ only there are the same."""
    return re.sub(r"[\W_]+", "", str(text or "").casefold())


def note_direct(root: Path, kind: Any, text: Any, day: str = "") -> Optional[Dict[str, Any]]:
    """A direct message of the person to a task of `kind` was sent. Counts it; the SENTENCE_TIMES-th time of the same sentence to tasks of one kind it becomes a house rule (no model call).
    Gives the line for the chat (`{kind: learn, from: counted, change, ...}`) when a rule was made, else None. Never raises."""
    try:
        words = " ".join(redact.text(str(text or "")).split())
        kind = str(kind) if str(kind) in superact.TASK_KINDS else "other"
        key = normalize(words)
        if not key or len(words) > SENTENCE_MAX:
            return None
        day = _today(day)
        with superhome.lock(root):
            state = load(root)
            slot = hashlib.sha1((kind + "|" + key).encode("utf-8")).hexdigest()[:12]
            entry = state["sentences"].get(slot) if isinstance(state["sentences"].get(slot), dict) else {"kind": kind, "text": words, "n": 0, "done": False}
            entry.update(n=int(entry.get("n") or 0) + 1, at=day)
            state["sentences"][slot] = entry
            limit = (date.fromisoformat(day) - timedelta(days=DAYS)).isoformat()
            state["sentences"] = {name: one for name, one in state["sentences"].items() if isinstance(one, dict) and str(one.get("at") or day) >= limit}
            if len(state["sentences"]) > SENTENCES_KEPT:
                state["sentences"] = dict(sorted(state["sentences"].items(), key=lambda pair: str(pair[1].get("at") or ""))[-SENTENCES_KEPT:])
            line = None
            if entry["n"] >= SENTENCE_TIMES and not entry.get("done"):
                done = supermemory.commit(root, [{"op": "add", "shelf": "rule", "when": f"send:{kind}", "text": entry["text"]}], "counted", turn=f"sent{entry['n']}", say="", day=day)
                if done is not None and done.get("change"):
                    entry["done"] = True
                    line = home_line(root, "counted", done["change"], text=_say("super.line.counted", kind=kind, text=entry["text"]))
            save(root, state)
            return line
    except Exception:  # noqa: BLE001 - a helper
        return None


def send_items(root: Path, kind: Any) -> List[Tuple[str, str]]:
    """`(item id, sentence)` of every rule tagged `send:<kind>`, whatever its origin (the person taught it, the tidy kept it, code counted it). By the tag only: code does not read the sentence."""
    try:
        want = f"send:{kind}"
        return [(one["id"], one["text"]) for one in supermemory.Work(Path(root)).entries() if one["tag"] == want]
    except Exception:  # noqa: BLE001 - a helper
        return []


def counted_items(root: Path, kind: Any) -> List[Tuple[str, str]]:
    """`(item id, sentence)` of the rules the code made for tasks of `kind` (rules `send:<kind>` whose note says `counted`)."""
    try:
        want = f"send:{kind}"
        return [(one["id"], one["text"]) for one in supermemory.Work(Path(root)).entries() if one["tag"] == want and supermemory.note_parts(one["note"])["from"] == "counted"]
    except Exception:  # noqa: BLE001 - a helper
        return []


def counted_sentences(root: Path, kind: Any) -> List[str]:
    """The sentences the code made house rules for tasks of `kind`, for `superprompt`."""
    return [text for _item, text in counted_items(root, kind)]


def note_rule_used(root: Path, items: Any, key: str) -> None:
    """`superprompt` put the rules `items` (tagged `send:<kind>`) into a message (`key`: the proposal it was for, so that one proposal drawn again is counted once). The day is kept too: a counted rule nobody uses is taken away (`unused_rules`). Never raises."""
    try:
        ids = [str(one) for one in items or [] if isinstance(one, str)]
        if not ids or not key:
            return
        with superhome.lock(root):
            state = load(root)
            if key in state["seen_use"]:
                return
            for item in ids:
                state["used"][item] = int(state["used"].get(item) or 0) + 1
                state["used_at"][item] = _today()
            state["seen_use"] = (state["seen_use"] + [key])[-SEEN_USE_KEPT:]
            save(root, state)
    except Exception:  # noqa: BLE001 - a helper
        return


def uses_of(root: Path) -> Dict[str, int]:
    """How many times each item was used where code knows: a counted rule (`superprompt` added it), a routine (`steps.json` `uses`, keyed `<name>/SKILL.md`). Never raises."""
    try:
        out = {str(item): int(n) for item, n in load(root)["used"].items() if isinstance(n, int) and not isinstance(n, bool)}
        for name in names(root):
            data = read_steps(root, name)
            if data is not None:
                out[f"{name}/SKILL.md"] = data["uses"]
        return out
    except Exception:  # noqa: BLE001 - a helper
        return {}


# --- the lines of the chat ----------------------------------------------------------------------------------------

def _line(kind: str, **fields: Any) -> Dict[str, Any]:
    return {"id": "l-" + uuid.uuid4().hex[:8], "kind": kind, "at": datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"), **fields}


def home_line(root: Path, origin: str, change: str, text: str = "") -> Dict[str, Any]:
    """The line of a change the board made by itself (`from`: `counted` or `tidy`), as a change of the home is shown: its counts, the undo and the correction. `shown_lines` makes the state from the record each time."""
    record = supermemory.read_change(root, change) or {"ops": []}
    learned = [one["routine"]["name"] for one in record["ops"] if isinstance(one, dict) and isinstance(one.get("routine"), dict)]
    tidied = sum(1 for one in record["ops"] if isinstance(one, dict) and not one.get("routine"))
    return _line("learn", **{"from": origin}, change=change, tidied=tidied, learned=len(learned), routines=learned, text=text or _say("super.line.learn", tidied=tidied, learned=len(learned)))


def shown_line(root: Path, line: Dict[str, Any], today: str = "") -> Dict[str, Any]:
    """A `learn` or `routine` line as the page gets it, with what is true now (see `supercontext.shown_lines`)."""
    one = dict(line)
    if one.get("kind") == "learn":
        record = supermemory.read_change(root, one.get("change"))
        state = str(record.get("state")) if record is not None else "gone"
        one["state"] = state
        one["items"] = [supermemory.item_view(item) for item in record["ops"]] if record is not None else []
        one["undo"] = {"op": "undo", "change": one["change"]} if state == "applied" else None
        one["redo"] = {"op": "redo", "change": one["change"]} if state == "undone" else None
    elif one.get("kind") == "routine":
        card = load(root)["cards"].get(str(one.get("card") or ""))
        one["open"] = isinstance(card, dict) and card.get("state") == "open"
        if not one["open"]:
            one["go"] = None
        if isinstance(one.get("did"), list):
            try:
                found = superjournal.read(root, superhome.local_day())
                one["did"] = superundo.annotate(one["did"], found["lines"] if found.get("problem") in ("", "missing") else [])
            except Exception:  # noqa: BLE001 - a helper
                pass
    return one


# --- the learn turn ----------------------------------------------------------------------------------------------

def changes_since(root: Path, mark: int) -> int:
    """How many rules and facts the person or the agent changed since change number `mark` (the board's own `counted` and `tidy` changes do not count)."""
    total = 0
    for n in supermemory.change_numbers(root):
        if n <= mark:
            continue
        record = supermemory.read_change(root, f"H{n}")
        if record is not None and record.get("from") not in ("counted", "tidy") and record.get("state") == "applied":
            total += sum(1 for one in record["ops"] if isinstance(one, dict) and one.get("shelf") in ("rule", "fact"))
    return total


def material(root: Path, cands: List[Dict[str, Any]]) -> str:
    """The text of a learn turn after the fixed request: the candidates as action names, then every rule and fact. At most MATERIAL characters; no task name, no digest."""
    work = supermemory.Work(Path(root))
    tongue = LANGUAGES.get(supermemory.language(Path(root)), "English")
    lines: List[str] = [f"The person's language is {tongue}: write `say`, names and every text in {tongue}."]  # a learn turn has no words of the person to take the language from (real run 2026-11-30: an English description for a Chinese home)
    if cands:
        lines.append("Routine candidates:")
        lines += [f"- {one['id']}: {' > '.join(one['steps'])} (done on {one['tasks']} tasks)" for one in cands]
    rules = [f"- {one['id']} [{supermemory.label_of(one['tag'], 'en')}]: {one['text']}" for one in work.entries()]
    facts = [f"- {fid}: {supermemory.text_of(work.get(fid), fid)}" for fid in work.ids("fact")]
    if rules:
        lines += ["House rules:"] + rules
    if facts:
        lines += ["Facts:"] + facts
    out: List[str] = []
    size = 0
    for index, line in enumerate(lines):
        if size + len(line) + 1 > MATERIAL - 40:
            out.append(f"(+{len(lines) - index} more lines not shown)")
            break
        out.append(line)
        size += len(line) + 1
    return "\n".join(out)


def idle(rec: Dict[str, Any], moment: float) -> bool:
    exchanges = [item for item in rec.get("exchanges") or [] if isinstance(item, dict)]
    if not exchanges:
        return True
    last = exchanges[-1]
    ended = last.get("end_ts")
    return bool(last.get("end")) and isinstance(ended, (int, float)) and not isinstance(ended, bool) and moment - float(ended) >= IDLE


def page_open(brain: Any) -> bool:
    away = getattr(brain, "away", None)
    try:
        return away is not None and bool(away.recent(SEEN_WITHIN))
    except Exception:  # noqa: BLE001 - a helper
        return False


def wants(brain: Any) -> bool:
    """Cheap, from memory: a learn turn may be due (the page is open and it is time to look). `Brain.pending` asks it, so that the thread looks while a page is open."""
    return time.time() >= getattr(brain, "learn_at", 0.0) and page_open(brain)


def step(brain: Any) -> None:
    """What `Brain.tick` does for the learn turn. Never raises: it is a helper."""
    try:
        _step(brain)
    except Exception:  # noqa: BLE001 - the chat goes on without it
        return


def _step(brain: Any) -> None:
    from . import superbrain  # the limit lives there; it imports this module
    moment = time.time()
    if moment < getattr(brain, "learn_at", 0.0):
        return
    if not page_open(brain):
        return  # from memory: nothing to read while no page is open (1.9.6, D11)
    today = brain.now().date().isoformat()
    with brain.lock:
        state = load(brain.root)
        if state["last"] == today:
            brain.learn_at = moment + RETRY_AFTER
            return
        tries = state["tries"] if state["tries"].get("day") == today else {}
        if int(tries.get("n") or 0) >= TRIES or moment - float(tries.get("ts") or 0) < RETRY_AFTER:  # a turn was sent and has no answer yet: not again at once, and not more than TRIES in a day
            brain.learn_at = moment + RETRY_AFTER
            return
        rec = brain.load_round()
        if brain.sync(rec):
            brain.save(rec)
        if rec["queued"] or brain.running(rec) or not idle(rec, moment) or not brain.link.status().get("ready") or brain.spent(rec) >= superbrain.limit_of(brain.root) + brain.extra_of(rec):
            brain.learn_at = moment + RETRY_AFTER  # 1.9.6 (D11): a busy chat, a queue, a sleeping host or the limit: look again in 5 minutes, not at every round (the tidy of the day is at most 5 minutes late)
            return
        cands = candidates(brain.root, today) if len(routines(brain.root)) < MAX_ROUTINES else []
        if not cands and changes_since(brain.root, state["mark"]) < SINCE_CHANGES:
            brain.learn_at = moment + RETRY_AFTER
            return
        text = material(brain.root, cands)
    got = brain.launch(rec, KIND, REQUEST + "\n\n" + text, SHOWN)
    if got.get("ok"):
        with brain.lock:
            state = load(brain.root)
            tries = state["tries"] if state["tries"].get("day") == today else {}
            state.update(mark=max(supermemory.change_numbers(brain.root) or [0]), tries={"day": today, "n": int(tries.get("n") or 0) + 1, "ts": moment})  # `last` waits for the answer (`after_turn`): a lost turn is tried again
            save(brain.root, state)
    else:
        brain.learn_at = moment + RETRY_AFTER


def after_turn(root: Path, done: Optional[Dict[str, Any]], day: str = "") -> Optional[Dict[str, Any]]:
    """The answer of a learn turn was carried out (`supermemory.apply`): the day is done (`last`), and the line for the chat when it changed something, and the mark for the next time. None when nothing was written."""
    try:
        with superhome.lock(root):
            state = load(root)
            state["mark"] = max(supermemory.change_numbers(root) or [0])
            state["last"] = _today(day)
            save(root, state)
        if isinstance(done, dict) and done.get("change"):
            return home_line(root, "tidy", done["change"])
    except Exception:  # noqa: BLE001 - a helper
        pass
    return None


# --- using a routine -------------------------------------------------------------------------------------------

def expand(root: Path, raw: Any) -> Tuple[Any, List[str]]:
    """The raw items of an answer with each `routine` item put in the board's own words: a routine that is `on` becomes its stored steps (each an `action` item of the same task); one in trial stays one item that carries the steps
    (a card); one that is not there, or is archived, stays as an item that is not ok. What the agent wrote besides `name` and `task` is not used. `(items, names used directly)`."""
    if not isinstance(raw, list):
        return raw, []
    out: List[Any] = []
    used: List[str] = []
    for item in raw:
        if not (isinstance(item, dict) and item.get("kind") == "routine"):
            out.append(item)
            continue
        name, task = item.get("name"), item.get("task")
        base = {"kind": "routine", "name": name if isinstance(name, str) else "", "task": task if isinstance(task, str) else ""}
        found = routine(root, name)
        if found is None or found["state"] == "archived" or not base["task"]:
            out.append(dict(base, missing=True))
        elif found["state"] == "on" and len(out) + len(found["steps"]) <= superact.MAX_ITEMS:
            out.extend({"kind": "action", "task": base["task"], "action": act} for act in found["steps"])
            used.append(found["name"])
        else:
            out.append(dict(base, steps=list(found["steps"]), trial=True))
    return out, used


def note_use(root: Path, name: str) -> None:
    """A routine was used directly (its steps were pressed or held)."""
    data = read_steps(root, name)
    if data is not None:
        data.update(uses=data["uses"] + 1, last_used=_today())
        write_data(root, name, data)


def card_made(root: Path, name: str, task: str, card: str, moment: Optional[float] = None) -> None:
    """A trial card was shown (the agent's proposal): kept, so that a card nobody presses counts as a miss. An older open card of the same routine is a miss now. The same card twice is kept once."""
    try:
        with superhome.lock(root):
            state = load(root)
            if card in state["cards"]:
                return
            for old in state["cards"].values():
                if isinstance(old, dict) and old.get("state") == "open" and old.get("name") == name:
                    old["state"] = "missed"
                    miss(root, name)
            state["cards"][card] = {"name": name, "task": task, "ts": moment if moment is not None else time.time(), "state": "open"}
            while len(state["cards"]) > CARDS_KEPT:
                state["cards"].pop(next(iter(state["cards"])))
            save(root, state)
    except (TimeoutError, ValueError):
        return


def steps_of(task: str, steps: List[str]) -> str:
    """The text a runner takes for the steps of a routine: one proposals block, the board's own."""
    return "<harness-proposals>" + json.dumps([{"kind": "action", "task": task, "action": act} for act in steps], ensure_ascii=False) + "</harness-proposals>"


def run_steps(runner: Any, token: str, found: Dict[str, Any], task: str) -> List[Dict[str, Any]]:
    """Press the steps of a routine for a task (`superrun.Runner.run`: the board decides each one, holds the ones that are held, never presses what is not in `superexec.CAN_PRESS`). The results, one for each step."""
    return runner.run("routine-" + uuid.uuid4().hex[:10], "ask", "", steps_of(task, found["steps"]), None, token)


def pressed_any(results: List[Dict[str, Any]]) -> bool:
    return any(one.get("status") in ("done", "held") for one in results)


def use(board: Any, data: Dict[str, Any], token: str) -> Dict[str, Any]:
    """`{op: routine, name, task}` of `/api/super/learned`: a routine in trial becomes a card in the chat (`{ok, how: card, line}`); one that is `on` runs at once (`{ok, how: ran, results, line}`)."""
    root = Path(board.root)
    found = routine(root, data.get("name"))
    if found is None:
        return refuse("routine")
    if found["state"] == "archived":
        return refuse("archived")
    rows = board.rows().get("rows") or []
    row = superact.row_of(rows, data.get("task"))
    if row is None:
        return refuse("task")
    task = superview.name_of(row)
    sweep(root)
    if found["state"] == "on":
        return ran(board, found, task, token)
    card = "k-" + uuid.uuid4().hex[:10]
    card_made(root, found["name"], task, card)
    line = _line("routine", name=found["name"], task=task, steps=list(found["steps"]), state="card", card=card, go={"op": "routine-go", "name": found["name"], "task": task, "card": card},
                 text=_say("super.line.routine.card", name=found["name"], task=task, steps=" > ".join(found["steps"])))
    brain = getattr(board, "brain", None)
    if brain is not None:
        brain.add_lines([line])
    return {"ok": True, "how": "card", "line": shown_line(root, line)}


def ran(board: Any, found: Dict[str, Any], task: str, token: str, card: str = "") -> Dict[str, Any]:
    root = Path(board.root)
    if not token:
        return refuse("unpaired")
    results = run_steps(board.super_run, token, found, task)
    if pressed_any(results):
        data = read_steps(root, found["name"])
        if data is not None:
            data.update(uses=data["uses"] + 1, last_used=_today(), misses=0)
            if card:
                data["trial_ok"] += 1
                if data["trial_ok"] >= TRIAL_USES and data["state"] == "trial":
                    data["state"] = "on"
            write_data(root, found["name"], data)
    line = _line("routine", name=found["name"], task=task, steps=list(found["steps"]), state="ran", card=card, did=[{key: one[key] for key in ("n", "cid", "task", "action", "verdict", "status", "said", "at", "why") if key in one} for one in results],
                 text=_say("super.line.routine.ran", name=found["name"], task=task))
    brain = getattr(board, "brain", None)
    if brain is not None:
        brain.add_lines([line])
    return {"ok": True, "how": "ran", "results": results, "line": shown_line(root, line), "state": (read_steps(root, found["name"]) or {}).get("state", found["state"])}


def go(board: Any, data: Dict[str, Any], token: str) -> Dict[str, Any]:
    """`{op: routine-go, name, task, card}`: the person pressed "do these steps" on a trial card. The card must be one the board made and nobody pressed; the steps are the stored ones, whatever the card said."""
    root = Path(board.root)
    found = routine(root, data.get("name"))
    if found is None:
        return refuse("routine")
    if found["state"] == "archived":
        return refuse("archived")
    card, task = data.get("card"), data.get("task")
    with superhome.lock(root):
        state = load(root)
        one = state["cards"].get(card) if isinstance(card, str) else None
        if not isinstance(one, dict) or one.get("state") != "open" or one.get("name") != found["name"] or one.get("task") != task:
            return refuse("card")
        one["state"] = "pressed"
        save(root, state)
    return ran(board, found, str(task), token, card=str(card))
