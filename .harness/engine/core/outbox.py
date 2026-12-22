"""The outbox (M43-4): a call to an outside system the policy marks `outbox` waits for a person.

The gate refuses the call, records it with a code (approvals.py, file action-approvals.json) and, in a session that holds a
task, writes a draft into the task: `OUTBOX/<handle>-<system>.md`, the action and the exact command. Only the CLI writes there
(gate.json, cli_owned_paths), so the draft is what the person approves. The person runs `approve-action`, reads the command
and types the code. Then the same command, in the same session, runs once within the time limit; a changed command is a
new draft with a new handle and a new code. The state line of the draft follows: waiting, approved, sent.

1.9.2 (U12): one entry has two names. The code is the person's: typed on the card (View) or in `approve-action`, which lists it next to the command in the person's own terminal. The handle (`W-XXXXXXXX`) is the
agent's: `harness wait --approval <handle>`, the draft's file name, the hook's text. Nothing the agent can read holds the code. An entry written before 1.9.2 has no handle and is called by its code (`approvals.ref`).
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Dict, Optional

import sys
from typing import Callable, List

from . import approval, approvals, config, messages, pinfiles, tasks
from .paths import cli_command, utc_now
from .state import atomic_write, state_lock
from .systems import place, verb_word

FOLDER = "OUTBOX"
STATE_MARK = "<!-- state -->"
_STATE_LINE = re.compile(r"^.*" + re.escape(STATE_MARK) + r"\s*$", re.MULTILINE)


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def draft_path(task: str, ref: str, system: str) -> str:
    return f"{task}/{FOLDER}/{ref}-{system}.md"


def write_draft(root: Path, task: str, ref: str, action: Any, command: str, session_id: str, minutes: int) -> str:
    """The draft of one outside call in the task folder; kept as it is when the same call asks again. Returns its path. `ref`: the agent's name of the call (`approvals.ref`: its handle), for the file name and the title:
    the agent reads this file, so the person's code is not in it (1.9.2, U12)."""
    relative = draft_path(task, ref, action.system)
    path = root / relative
    if path.exists():
        return relative
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        say("outbox.draft.title", ref=ref, place=place(action.system, action.env)),
        "",
        f"- {say('outbox.draft.state')}: {say('outbox.state.waiting')} {STATE_MARK}",
        f"- {say('outbox.draft.verb')}: {action.verb}" + ("" if getattr(action, "named", True) else f" ({say('outbox.draft.unnamed')})"),
        f"- {say('outbox.draft.target')}: {action.target or '-'}",
        f"- {say('outbox.draft.session')}: {session_id}",
        f"- {say('outbox.draft.asked_at')}: {utc_now()}",
        "",
        f"## {say('outbox.draft.command')}",
        "",
        "```",
        command,
        "```",
        "",
        say("outbox.draft.how", command=cli_command(), minutes=minutes),
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return relative


_SEPARATORS = re.compile(r"\n|;|&&|\|\||\|")


def merge_into_waiting(root: Path, task: str, session_id: str, command: str, action: Any, minutes: int, offers: Optional[List[Dict[str, Any]]] = None, cwd: str = "", holds: Optional[List[Dict[str, Any]]] = None, call_id: str = "") -> str:
    """The code of a waiting card this command takes over, or "" (1.7.27). The agent sent a line of several commands (a read, then a write); it was held whole. It then sends the write alone:
    the same write, the same task, not yet approved. That is the same card, not a second one: the waiting entry gets the short command, keeps its code, and its draft is written again."""
    text = approvals.collapse(command)
    if not task or not text or _SEPARATORS.search(text):
        return ""
    waiting = pending_all(root, task)
    if any(approvals.collapse(str(item.get("command", ""))) == text for item in waiting):
        return ""  # the short command already has its card
    for item in waiting:
        old = str(item.get("command", ""))
        parts = [approvals.collapse(part) for part in _SEPARATORS.split(old)]
        if old == text or len(parts) < 2 or text not in parts or item.get("system", "") != action.system:
            continue
        stored = approvals.exact(command)  # 1.9.2 (F1b): the entry keeps the text as it will run; `text` is only for finding the part
        if approvals.rewrite(root, str(item["code"]), session_id, stored, minutes, extra=entry_extra(action, task, offers, cwd, holds), file=approvals.ACTIONS, call_id=call_id):
            try:
                (root / draft_path(task, approvals.ref(item), action.system)).unlink()
            except OSError:
                pass
            write_draft(root, task, approvals.ref(item), action, stored, session_id, minutes)
            return str(item["code"])
    return ""


def mark(root: Path, relative: Optional[str], state: str, reason: str = "") -> None:
    """Set the state line of a draft: `approved` or `sent`, with the time (`dismissed` with the reason, when there is one). A draft that is gone is left alone."""
    if not relative:
        return
    path = root / relative
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    key = f"outbox.state.{state}"
    words = say(key, at=utc_now()) + (say("outbox.state.reason", reason=say(f"outbox.reason.{reason}")) if reason in REASONS + (CLOSED, GONE) else "")
    line = f"- {say('outbox.draft.state')}: {words} {STATE_MARK}"
    path.write_text(_STATE_LINE.sub(lambda _match: line, text, count=1), encoding="utf-8")


def entry_extra(action: Any, task: Optional[str], offers: Optional[List[Dict[str, Any]]] = None, cwd: str = "", holds: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """What the person sees in `approve-action` besides the command. The draft is `draft_of(entry)`. `offers` (1.7.38): the connections of the line that the card may open for the task
    (`{system, env, scope: all|items, refs?}`); a request to open one is accepted only for a connection named here. `cwd` (1.7.38): where the agent's terminal was, to find the files the line names.
    `holds` (1.7.38, F1 M6): for a line whose parts are on more than one system, why each part is held (`{system, env, zone, note, opens}`); `opens`: opening that connection would pass the part."""
    extra = {"system": action.system, "env": action.env, "verb": action.verb, "target": action.target, "task": task or "", "cwd": cwd or ""}
    if not getattr(action, "named", True):
        extra["named"] = False  # no verbs rule matched: the card and the draft say so
    if getattr(action, "zone", "") in ("ask", "write", "broken"):
        extra["zone"] = action.zone  # 1.7.38: why the call waits: on no list (ask), on the write list of a connection that is not opened (write), or a file of its tool pack is faulty (broken, G-1)
        if action.zone in ("ask", "broken") and getattr(action, "note", ""):
            extra["zone_note"] = action.note
        if action.zone == "ask" and getattr(action, "words", ""):  # 1.9.18: words outside the statements made it a write (`-o` outside the task folder, `-q`): the card names them, and where the output file lands
            extra["zone_words"] = action.words
            extra["zone_outside"] = ", ".join(where for _written, where in getattr(action, "outputs", ()) or ())
            if getattr(action, "only_words", False):
                extra["zone_note"] = ""  # the statements all read: there is no statement on no list to name
    if offers:
        extra["offers"] = offers
    extra["holds"] = list(holds or [])  # always given: a card rewritten for a shorter line does not keep the parts of the longer one
    return extra


def offer_for(root: Path, task: str, code: str, name: str) -> Optional[Dict[str, Any]]:
    """The offer of the held call with this code, for this connection (1.7.38): what the card's "Open <name> for this task" may ask. None when the code names no call of this task that waits for
    the person, or the call offers nothing for that connection. This is what binds an opening to a real held call: the board checks it, and the agent cannot ask the board."""
    entry = next((item for item in pending_for(root, task) if str(item.get("code")) == str(code or "").strip().upper()), None)
    if not entry:
        return None
    return next((dict(one) for one in entry.get("offers") or [] if isinstance(one, dict) and one.get("system") == name), None)


def opened_words(name: str, offers: Any) -> str:
    """A connection the person opened, as words: the name, or, when the call offered only its linked items (the connection's `open` word is `items`), the linked items of it (1.7.38)."""
    scoped = next((one for one in offers or [] if isinstance(one, dict) and one.get("system") == name), None)
    return say("desk.outbox.opened.items", name=name) if scoped and scoped.get("scope") == "items" else name


def draft_of(entry: Dict[str, Any]) -> str:
    """The draft of an approval entry: only a call made in a session that held a task has one."""
    if str(entry.get("system") or "") in ("git", "terminal"):
        return ""  # 1.9.4: a git change has no draft file: the card and the entry are all there is
    return draft_path(entry["task"], approvals.ref(entry), entry.get("system", "")) if entry.get("task") else ""


GATE_POLICY = "gate"


def pending_all(root: Path, task: str) -> List[Dict[str, Any]]:
    """Every pending entry of the action approvals whose `task` is this one, within the time limit, oldest first: with the calls the agent went on without (`walked_past`) that are not voided yet."""
    minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
    found = [item for item in approvals.pending(root, minutes, file=approvals.ACTIONS) if item.get("task") == task]
    return sorted(found, key=lambda item: str(item.get("created_at", "")))


def pending_for(root: Path, task: str) -> List[Dict[str, Any]]:
    """The calls of this task that wait for the person, oldest first. A call the agent went on without is not one: it is not listed, counted or approved anywhere (`walked_past`)."""
    found = pending_all(root, task)
    if not any(agent_place(item) == "away" for item in found):
        return found
    gone = walked_past(root, task)
    return [item for item in found if str(item.get("code")) not in gone]


WAIT_FRESH_S = 20  # a wait on a code that wrote its beat within this is running (it writes one every 5 seconds)
START_GRACE_S = 120  # a call held this long ago may have no wait yet: the agent is on its way to run it


def running_wait(item: Dict[str, Any], now: Optional[float] = None) -> bool:
    """Is the agent's `harness wait --approval` on this held call running now (1.7.38)? Its beat is fresh. A wait whose terminal was stopped stops beating and is not running."""
    wait = item.get("wait") if isinstance(item.get("wait"), dict) else {}
    now = time.time() if now is None else now
    try:
        return wait.get("state") == "running" and now - float(wait.get("beat", 0)) <= WAIT_FRESH_S
    except (TypeError, ValueError):
        return False


def agent_place(item: Dict[str, Any], now: Optional[float] = None) -> str:
    """Where the agent stands towards this held call (1.7.38, C11 Q21): `wait` (its `harness wait --approval` on the code is running), `ended` (its wait ran out and it was told to end its turn and say what waits
    for this card; a call held or asked again a moment ago counts too, for the agent has had no time to start its wait; so does a wait that ended one lap a moment ago, for the agent was told to run it once more
    and is on its way), or `away` (it did neither: it went on)."""
    now = time.time() if now is None else now
    wait = item.get("wait") if isinstance(item.get("wait"), dict) else {}
    if running_wait(item, now):
        return "wait"
    if wait.get("state") == "timeout":
        return "ended"
    try:
        if now - float(item.get("asked", 0)) <= START_GRACE_S:
            return "ended"
        if wait.get("state") == "lap":
            return "ended" if now - float(wait.get("beat", 0)) <= START_GRACE_S else "away"
        return "ended" if not wait and now - float(item.get("at", 0)) <= START_GRACE_S else "away"
    except (TypeError, ValueError):
        return "away"


GONE = "gone"  # not a reason the person gives: the agent went on without waiting for the card, so the card is withdrawn
GONE_SHOW_S = 30  # the page says so this long


def _seconds(stamp: Any) -> float:
    from . import copilot_events  # loaded here, as in `turn_over`: every module costs a hook process and `harness` (test_cli_imports)

    return copilot_events.seconds(stamp) or 0.0


def _gone_since(item: Dict[str, Any]) -> float:
    """The first moment a page could tell that the agent went past this call. Only from what the entry holds, so it is the same at every look."""
    wait = item.get("wait") if isinstance(item.get("wait"), dict) else {}
    asked = float(item.get("asked", 0) or 0)
    if not wait:
        return max(float(item.get("at", 0) or 0), asked) + START_GRACE_S
    beat = float(wait.get("beat", 0) or 0)
    return max(beat, asked) + {"lap": START_GRACE_S, "running": WAIT_FRESH_S}.get(str(wait.get("state")), 0)


def turn_over(root: Path, task: str) -> bool:
    """Has the turn ended that a call of this task was held in? Then the Stop hook has judged its calls (`agent_ended`), or the person pressed Stop (a cancel fires no hook, and the agent did not go on)."""
    data = tasks.read(root, task)
    if not data:
        return False
    mark_ = data.get("waiting")
    if data.get("status") != "open" or isinstance(mark_, dict) and mark_.get("why") != "asking":  # `asking` is a question within the turn
        return True
    from . import copilot_events

    events = copilot_events.events_path(str(data.get("session_id") or ""))
    return events is not None and bool(copilot_events.cancelled_at(events))


def walked_past(root: Path, task: str, in_turn: bool = True) -> Dict[str, float]:
    """The held calls of this task that the agent went on without: `{code: since}`, `since` as `_gone_since`. Read only. Such a call is `away` (`agent_place`), and the agent is not busy with a call held together
    with it: calls held within START_GRACE_S of each other (six writes at once) are waited for one by one, so while it waits on one, or just after that one was decided, the others are not passed.
    `in_turn` (a look, an approval): none when the turn is over (`turn_over`)."""
    if not task:
        return {}
    try:
        minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
        now = time.time()
        mine = [item for item in approvals.entries(root, minutes, now, file=approvals.ACTIONS) if item.get("task") == task]
        out: Dict[str, float] = {}
        for item in mine:
            if item.get("state") != "pending" or agent_place(item, now) != "away":
                continue
            since = _gone_since(item)
            for other in mine:
                if other is item or other.get("reason") in (GONE, CLOSED) or abs(_seconds(other.get("created_at")) - _seconds(item.get("created_at"))) > START_GRACE_S:
                    continue
                if other.get("state") == "pending":
                    busy = agent_place(other, now) != "away"
                else:  # approved, used, opened or refused: `at` is when that was
                    until = float(other.get("at", 0) or 0) + START_GRACE_S
                    busy, since = now <= until, max(since, until)
                if busy:
                    break
            else:
                out[str(item.get("code"))] = min(since, now)
        if out and in_turn and turn_over(root, task):
            return {}
        return out
    except Exception:  # noqa: BLE001 - a call that cannot be judged stays a call that waits
        return {}


def withdraw(root: Path, task: str, gone: Dict[str, float]) -> int:
    """Void these calls (`{code: since}`): the agent went on without them. Each is dismissed with the reason GONE (a wait or `harness run` for it is told so), its draft says it, and the task records it. How many."""
    count = 0
    try:
        minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
        for code, since in gone.items():
            done = approvals.dismiss(root, code, minutes, file=approvals.ACTIONS, reason=GONE, extra={"gone_since": min(since, time.time())})
            if done is None:
                continue
            count += 1
            mark(root, draft_of(done), "dismissed", reason=GONE)
            _record(root, task, code)
    except Exception:  # noqa: BLE001 - a mark that cannot be written must not stop a delivery, a Stop or a refusal
        pass
    return count


def _record(root: Path, task: str, code: str) -> None:
    """One line of the task's record, as a call the person did not approve leaves (`task.note`)."""
    path = tasks.state_file(root, task)
    if not path.exists():
        return
    with state_lock(path):
        data = tasks.read(root, task)
        if data is None:
            return
        data.setdefault("events", []).append({"at": utc_now(), "round": data.get("round", 1), "what": "outbox-dismiss", "detail": f"{code}: {reason_words(GONE)}", "facts": {"code": code, "reason": GONE, "note": ""}})
        atomic_write(path, data)


def withdrawn_for(root: Path, task: str) -> List[Dict[str, Any]]:
    """The calls of this task withdrawn in the last GONE_SHOW_S seconds, voided or not yet (`walked_past`), oldest first, each with `since`. Read only."""
    minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
    now = time.time()
    gone = walked_past(root, task)
    out = []
    for item in approvals.entries(root, minutes, now, file=approvals.ACTIONS):
        since = float(item.get("gone_since", 0) or 0) if item.get("reason") == GONE else gone.get(str(item.get("code")), 0.0)
        if item.get("task") == task and now - since < GONE_SHOW_S:
            out.append(dict(item, since=since))
    return sorted(out, key=lambda item: str(item.get("created_at", "")))


def agent_left(root: Path, task: str, delivered_at: str = "") -> int:
    """The agent delivered or promoted the work of this task: every held call it is not waiting on right now is one it went on without, at once, not after START_GRACE_S, and is withdrawn (1.7.38, C12 TB-03;
    1.9.32 W2-12: one it ended an earlier turn on too). `delivered_at` (the Stop after a delivery, F3 U4): a call held after the delivery that the agent did wait on stays, for it ended its turn on that card.
    How many were withdrawn."""
    gone: Dict[str, float] = {}
    try:
        minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
        now = time.time()
        for item in pending_all(root, task):
            wait = item.get("wait") if isinstance(item.get("wait"), dict) else {}
            if running_wait(item, now):
                continue
            if delivered_at and wait.get("state") in ("timeout", "lap") and str(item.get("created_at", "")) > delivered_at:
                approvals.wait_mark(root, str(item.get("code")), "timeout", minutes, file=approvals.ACTIONS)
                continue
            gone[str(item.get("code"))] = min(_gone_since(item), now)
    except Exception:  # noqa: BLE001 - see `withdraw`
        pass
    return withdraw(root, task, gone)


def agent_ended(root: Path, task: str) -> int:
    """1.9.7 (walk B1): the agent stopped its turn (the Stop hook) without delivering. A call it went on without is withdrawn (`walked_past`). Every other held call it is not waiting on right now is one it ended
    its turn on: it stays a wait of the person's, who approves it later, and the board wakes the agent (`agent_place` says `ended` from then on, not `away` after START_GRACE_S). How many calls were marked so."""
    count = 0
    try:
        minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
        withdraw(root, task, walked_past(root, task, in_turn=False))
        for item in pending_all(root, task):
            wait = item.get("wait") if isinstance(item.get("wait"), dict) else {}
            if wait.get("state") != "timeout" and not running_wait(item) and approvals.wait_mark(root, str(item.get("code")), "timeout", minutes, file=approvals.ACTIONS):
                count += 1
    except Exception:  # noqa: BLE001 - a mark that cannot be written must not stop a Stop
        pass
    return count


def agent_waiting(root: Path, task: str) -> bool:
    """Does the agent of this task sit in `harness wait --approval` on one of its held calls (1.7.38)? It makes no tool call and calls no model then, so the task is not at work: it waits for the person,
    and the person can answer (the page would otherwise say "working" and refuse Approve for the minutes that the log shows no call). Never in the way of a look: a file that cannot be read says no."""
    try:
        minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
        now = time.time()
        return any(item.get("task") == task and running_wait(item, now) for item in approvals.pending(root, minutes, file=approvals.ACTIONS))
    except Exception:  # noqa: BLE001
        return False


def opened_for(root: Path, task: str) -> List[Dict[str, Any]]:
    """The held calls of this task whose connections the person has opened from the card, and the agent has not run again yet (1.7.38), oldest first. Not approvals: the command is judged anew."""
    minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
    found = [item for item in approvals.opened_all(root, minutes, file=approvals.ACTIONS) if item.get("task") == task]
    return sorted(found, key=lambda item: str(item.get("opened_at", "")))


def mark_opened(root: Path, task: str, code: str, names: List[str]) -> Optional[Dict[str, Any]]:
    """The card of a held call opened these connections for the task (1.7.38): see `approvals.mark_opened`. The draft says what happened."""
    minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
    done = approvals.mark_opened(root, str(code or ""), names, minutes, file=approvals.ACTIONS)
    if done and done.get("state") == "opened":
        mark(root, draft_of(done), "opened")
    return done


def mark_opened_everywhere(root: Path, task: str, names: List[str]) -> int:
    """A connection is open for the task now (1.7.38): every held call of the task that offered it has done its part, not only the card the button was on. How many entries changed."""
    changed = 0
    for item in pending_for(root, task):
        reached = [name for name in names if any(isinstance(one, dict) and one.get("system") == name for one in item.get("offers") or [])]
        if reached and mark_opened(root, task, str(item["code"]), reached):
            changed += 1
    return changed


def settle_opened(root: Path, task: str, command: str) -> int:
    """The agent runs a command again whose connection was opened from its card: the green card goes (1.7.38)."""
    minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
    return approvals.settle(root, task, command, minutes, file=approvals.ACTIONS)


def approved_for(root: Path, task: str) -> List[Dict[str, Any]]:
    """The calls of this task that the person approved and the agent has not run yet (the approval is used up when the command runs), oldest approval first."""
    minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
    found = [item for item in approvals.approved_all(root, minutes, file=approvals.ACTIONS) if item.get("task") == task]
    return sorted(found, key=lambda item: str(item.get("approved_at", "")))


RAN_SHOW_S = 60  # (1.8.55) a call that ran is listed this long, for the card that counts down to say so


def ran_for(root: Path, task: str) -> List[Dict[str, Any]]:
    """The calls of this task that ran in the last RAN_SHOW_S seconds after the person approved them or opened their connection (1.8.55)."""
    minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
    return [item for item in approvals.ran_lately(root, RAN_SHOW_S, minutes, file=approvals.ACTIONS) if item.get("task") == task]


# What a terminal answers for a command that has not finished: Copilot CLI (`<command with shellId: ..>`, after what the command printed so far; measured 2026-12-21), VS Code (background).
READERS = ("read_bash", "read_powershell")  # Copilot CLI: the tool that reads a command that went on in the background
_SHELL = re.compile(r"shellId: ([^\s>]+)")
_ENDED = re.compile(r"<shellId: (\S+) completed with exit code")
_STILL_RUNNING = re.compile(r"<command (?:with shellId: \S+ (?:is still running|moved to background)|started in background)|running in terminal with ID|running in the background", re.IGNORECASE)


def note_written(root: Path, session_id: str, command: str, response: str, arguments: Any) -> None:
    """A terminal command finished. If it ran on an approval that left passes for a program that takes them (`writepass.TAKERS`) and one is unused, that write was not made: the card says so. A command that is
    still running is not judged: its shell is kept, and it is judged when a read of that shell (`READERS`, an empty `command`) says it ended. Never raises."""
    try:
        from . import approvedrun, writepass  # loaded here: only the end of a terminal call needs them

        args = arguments if isinstance(arguments, dict) else {}
        ended = _ENDED.findall(response or "") if not command else []
        if not writepass.path(root).exists() or not (command or ended):
            return
        running = bool(command and (args.get("isBackground") or args.get("mode") == "async" or _STILL_RUNNING.search(response or "")))
        minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
        text, handle = approvals.exact(command), approvedrun.handle_in(command)
        ran = [item for item in approvals.entries(root, minutes, file=approvals.ACTIONS)
               if item.get("state") == "used" and not item.get("over") and item.get("session_id") == session_id
               and (item.get("shell") in ended if ended else item.get("command") == text or handle and approvals.ref(item).upper() == handle)]
        if not ran:
            return
        entry = max(ran, key=lambda item: float(item.get("at", 0)))
        code = str(entry.get("code"))
        if running:
            shell = _SHELL.search(response or "")
            if shell:
                approvals.set_shell(root, code, shell.group(1), minutes, file=approvals.ACTIONS)
            return
        missed, made = writepass.settle(root, (code, approvals.ref(entry)))
        if missed or made:
            approvals.set_unwritten(root, code, missed, made, minutes, writepass.fits, file=approvals.ACTIONS)
    except Exception:  # noqa: BLE001 - a line of the page is not worth a failed hook
        pass


class FileChanged(ValueError):
    """A file the call names is not what the person saw in View (1.7.38, C12 RB-N5): `files` are those that changed."""

    def __init__(self, message: str, files: List[str]) -> None:
        super().__init__(message)
        self.files = files


def of_task(item: Dict[str, Any], task: str) -> bool:
    """W2-01: is this held call one of `task` (a folder path or its name, as the board's request names it)? An empty `task` (the terminal's `approve-action`) names no task: every call is."""
    name = lambda text: str(text or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]  # noqa: E731
    return not str(task or "").strip() or name(item.get("task")) == name(str(task).strip())


def check_code(root: Any, typed: str, task: str = "") -> None:
    """1.9.4 (D7): is the code the person typed the code of a call that waits? Looked at when Approve is pressed, before the board holds the press: nothing is used up, nothing is approved. A wrong or empty code raises
    ValueError with the words the page shows under the box (`approve_action` checks it again at the end of the hold, which is the check that counts). `task` (W2-01): the card's task; a code of another task's call is wrong here."""
    minutes = approvals.minutes(config.load_policy(root, GATE_POLICY))
    wanted = str(typed or "").strip().upper()
    item = next((one for one in approvals.pending(root, minutes, file=approvals.ACTIONS) if str(one.get("code")) == wanted and of_task(one, task)), None) if wanted else None
    if item is None:
        raise WrongCode(say("desk.outbox.wrong_code"))
    gone = walked_past(Path(root), str(item.get("task") or ""))
    if wanted in gone:
        withdraw(Path(root), str(item["task"]), {wanted: gone[wanted]})
        raise WrongCode(say("outbox.gone.refused"))


class WrongCode(ValueError):
    """The typed code is not the code of a held call (1.9.4, D7): the page draws it under the code box and marks the box."""


def approve_action(root: Any, reader: Optional[Callable[[str], str]] = None, interactive: Optional[bool] = None, out: Any = None, seen: Optional[Dict[str, Any]] = None, task: str = "") -> Dict[str, Any]:
    """Show the outside calls waiting in the outbox, then approve the one whose code is typed. Terminal only, like `approve-command`; the board calls it with `interactive=True` and the code
    typed on the page (1.7.7). The draft of the entry is marked approved. `seen` (the board, 1.7.38): `{code, files}`, the files the card named and their digests when the person pressed View; when the files are not those
    now, nothing is approved and the person is asked to read them again: what is approved and pinned is what was read, not what stood there a moment later."""
    out = out or sys.stdout
    if interactive is None:
        interactive = approval.terminal_person()
    if not interactive:
        raise ValueError(say("gate.action.terminal_only"))
    minutes = approvals.minutes(config.load_policy(root, GATE_POLICY))
    waiting = approvals.pending(root, minutes, file=approvals.ACTIONS)
    if not waiting:
        raise ValueError(say("gate.action.none", minutes=minutes))
    gone = {code: (name, since) for name in {str(item.get("task") or "") for item in waiting} for code, since in walked_past(Path(root), name).items()}

    def refuse_gone(codes: List[str]) -> None:
        for code in codes:
            withdraw(Path(root), gone[code][0], {code: gone[code][1]})
        raise ValueError(say("outbox.gone.refused"))

    waiting = [item for item in waiting if str(item.get("code")) not in gone]
    if not waiting:
        refuse_gone(list(gone))
    print(say("gate.action.header", minutes=minutes), file=out)
    for number, item in enumerate(waiting, 1):
        draft = draft_of(item)
        print(say(
            "gate.action.item", number=number, code=str(item.get("code") or ""), place=place(item.get("system", "?"), item.get("env", "?")), verb=verb_word(item.get("verb", "?")),
            target=f" {item['target']}" if item.get("target") else "", session_id=item["session_id"], created_at=item["created_at"],
            draft=f"; {draft}" if draft else "",
        ), file=out)
        print(f"      {item['command']}", file=out)
    answer = (reader or input)(say("gate.action.prompt")).strip()
    if answer.upper() in gone:
        refuse_gone([answer.upper()])
    chosen = next((item for item in waiting if str(item.get("code")) == answer.upper()), None) if answer else None
    if chosen and not of_task(chosen, task):  # W2-01: the board names the card's task; a code typed there that belongs to another task's call is a wrong code, nothing is approved
        raise WrongCode(say("desk.outbox.wrong_code"))
    kept = pinfiles.pins(str(chosen["command"]), Path(root), str(chosen.get("task") or ""), str(chosen.get("cwd") or "")) if chosen else {}  # the files the line names, as the person read them (1.7.38, C12 TB-05)
    if chosen and isinstance(seen, dict) and str(seen.get("code") or "").upper() == str(chosen.get("code") or "").upper() and isinstance(seen.get("files"), dict):
        moved = pinfiles.changed({str(key): str(value) for key, value in seen["files"].items()}, kept)
        if moved:
            raise FileChanged(say("gate.action.changed", files=", ".join(moved[:3]) + (f" +{len(moved) - 3}" if len(moved) > 3 else "")), moved)
    done = approvals.approve(root, answer, minutes, file=approvals.ACTIONS, files=kept) if answer else None
    if done is None:
        raise ValueError(say("gate.action.refused"))
    mark(Path(root), draft_of(done), "approved")
    return {"approved": True, "command": done["command"], "system": done.get("system", ""), "env": done.get("env", ""), "code": done.get("code", ""), "task": done.get("task", ""), "files": kept, "valid_minutes": minutes, "draft": draft_of(done), "next": say("gate.action.next")}


# --- one code for a batch of held calls (1.7.38, C13 F3 AP) -------------------------------------------------------------------------------------------------
# Two calls or more of a task wait at once: the board lists them in one box, the person unticks what they do not want and types ONE code for the rest. The code is made here from the calls ticked, as they are
# now (their codes, sessions and exact commands) and a secret of this board process, and the board shows it: a call that changed, one that was left out, one that was added or a board that was restarted
# gives another code, so a code is good only for the list it was shown with. Each call is approved as if alone: its own entry, its own pinned files, its own wait that returns approved.
BATCH_MAX = 60  # calls in one batch


class BatchRefused(ValueError):
    """A batch is not approved, and nothing in it was (1.7.38, F3 AP). `files` are the calls that were not viewed or whose files changed (their codes), for the page to say which."""

    def __init__(self, message: str, files: Optional[List[str]] = None) -> None:
        super().__init__(message)
        self.files = files or []


BATCH_PLAIN, BATCH_OTHER, BATCH_NEVER = "plain", "other", "never"


def batch_class(entry: Dict[str, Any]) -> str:
    """Which calls the box of a batch may hold (1.7.38, C13 FR 1). `plain`: an ordinary write of a write list (every part of the line is on the write list of its connection, the verb is a write): the box ticks it
    once it was viewed. `other`: a call the person has to judge (a statement on no list, a write a pack names by its verbs, an exec): it can be ticked after View, never by itself. `never`: a call the gate could not judge
    (a faulty file of a pack, the connection list or the gate policy, a script it could not read, a verb no rule names) and every destroy: it is never in the box and the board refuses it there, whatever the page sends.
    It is approved alone, after View. An entry that says too little to tell is `never`: the stricter side."""
    if str(entry.get("system") or "") in ("git", "terminal"):
        return BATCH_NEVER  # 1.9.4: a git change is read alone, after View: it changes a repository, and no list of a connection says which of them are alike
    zones = [str(entry.get("zone") or "")] + [str(one.get("zone") or "") for one in entry.get("holds") or [] if isinstance(one, dict)]
    verb = str(entry.get("verb") or "")
    if "broken" in zones or verb not in ("write", "exec", "read") or entry.get("named") is False or not str(entry.get("system") or "").strip():
        return BATCH_NEVER  # no verb is "unknown" or "destroy": the call is a fault or a deletion
    if verb == "write" and all(zone == "write" for zone in [zones[0]] + [one for one in zones[1:]]):
        return BATCH_PLAIN
    return BATCH_OTHER


def batch_code(entries: List[Dict[str, Any]], salt: str) -> str:
    """The code of this exact list of held calls: six characters, from the calls (code, session, command, in the order of their codes) and `salt`, a secret of the board process."""
    import hashlib

    text = "\n".join(f"{item['code']}\n{item.get('session_id', '')}\n{item['command']}" for item in sorted(entries, key=lambda one: str(one["code"])))
    return hashlib.sha256(f"{salt}\n{text}".encode("utf-8")).hexdigest()[:6].upper()


def batch_entries(root: Path, codes: List[str], void: bool = False) -> List[Dict[str, Any]]:
    """The held calls of a batch, as they wait now. A code that is not waiting (answered, void, run out, not there), a code twice, too many calls, or calls of two tasks refuse the whole batch: nothing is picked out."""
    wanted = list(dict.fromkeys(str(code or "").strip().upper() for code in codes))
    if not wanted or any(not code for code in wanted):
        raise BatchRefused(say("gate.batch.none"))
    if len(wanted) > BATCH_MAX:
        raise BatchRefused(say("gate.batch.many", n=BATCH_MAX))
    minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
    waiting = {str(item.get("code")): item for item in approvals.pending(root, minutes, file=approvals.ACTIONS)}
    missing = [code for code in wanted if code not in waiting]
    if missing:
        raise BatchRefused(say("gate.batch.gone", codes=", ".join(missing[:5]) + (f" +{len(missing) - 5}" if len(missing) > 5 else "")))
    found = [waiting[code] for code in wanted]
    gone = {code: (name, since) for name in {str(item.get("task") or "") for item in found} for code, since in walked_past(root, name).items() if code in wanted}
    if gone:
        for code, (name, since) in gone.items() if void else ():  # `void`: an approval was tried, not only the list's code asked for
            withdraw(root, name, {code: since})
        raise BatchRefused(say("outbox.gone.batch", n=len(gone)))
    if len({str(item.get("task") or "") for item in found}) > 1:
        raise BatchRefused(say("gate.batch.tasks"))
    never = [str(item["code"]) for item in found if batch_class(item) == BATCH_NEVER]
    if never:  # 1.7.38, C13 FR 1: a call the gate could not judge, or a destroy, is approved alone after View, never in a batch: the board refuses it here, whatever the page sent
        raise BatchRefused(say("gate.batch.never", codes=", ".join(never[:5]) + (f" +{len(never) - 5}" if len(never) > 5 else "")))
    return found


def batch_preview(root: Path, codes: List[str], salt: str) -> Dict[str, Any]:
    """The code of the batch the person ticked, for the board to show. The same refusals as `approve_batch` that do not need the code or the files."""
    found = batch_entries(root, codes)
    return {"code": batch_code(found, salt), "count": len(found), "task": str(found[0].get("task") or "")}


def check_batch_code(root: Path, codes: List[str], typed: str, salt: str) -> None:
    """1.9.4 (D7): the code of a batch is the one of the list ticked, checked when the person presses Approve, before the hold; nothing is used up. The refusals of `batch_entries` are raised as they are."""
    found = batch_entries(root, codes, void=True)
    if not str(typed or "").strip() or str(typed).strip().upper() != batch_code(found, salt):
        refused = BatchRefused(say("gate.batch.code"))
        refused.wrong = True  # type: ignore[attr-defined] - the page marks the code box
        raise refused


def approve_batch(root: Path, codes: List[str], typed: str, salt: str, seen: Optional[Dict[str, Any]] = None, interactive: bool = False) -> Dict[str, Any]:
    """Approve the calls of `codes` with one code. Only the board calls it (`interactive`), the way `approve_action` is. Nothing is approved unless every check holds for every call:
    the typed code is the one of this list (`batch_code`); each call that names files was viewed (`seen[code]["files"]`) and its files are as they were then. Then each call is approved alone, with the files pinned
    as they are now. A call that is answered in the very moment (another tab) is not approved and is listed in `skipped`; a call that was not ticked is never touched."""
    if not interactive:
        raise ValueError(say("gate.action.terminal_only"))
    found = batch_entries(root, codes, void=True)
    if not str(typed or "").strip() or str(typed).strip().upper() != batch_code(found, salt):
        raise BatchRefused(say("gate.batch.code"))
    pinned: Dict[str, Dict[str, str]] = {}
    unseen: List[str] = []
    moved: List[str] = []
    for item in found:
        code = str(item["code"])
        kept = pinfiles.pins(str(item["command"]), Path(root), str(item.get("task") or ""), str(item.get("cwd") or ""))
        pinned[code] = kept
        if not kept:
            continue
        said = (seen or {}).get(code) if isinstance(seen, dict) else None
        if not isinstance(said, dict) or not isinstance(said.get("files"), dict):
            unseen.append(code)
        elif pinfiles.changed({str(key): str(value) for key, value in said["files"].items()}, kept):
            moved.append(code)
    if unseen:
        raise BatchRefused(say("gate.batch.view", codes=", ".join(unseen[:5]) + (f" +{len(unseen) - 5}" if len(unseen) > 5 else "")), unseen)
    if moved:
        raise BatchRefused(say("gate.batch.changed", codes=", ".join(moved[:5]) + (f" +{len(moved) - 5}" if len(moved) > 5 else "")), moved)
    minutes = approvals.minutes(config.load_policy(root, GATE_POLICY))
    approved: List[Dict[str, Any]] = []
    skipped: List[str] = []
    for item in found:
        done = approvals.approve(root, str(item["code"]), minutes, file=approvals.ACTIONS, files=pinned[str(item["code"])], command=str(item["command"]))  # exactly the command that was listed
        if done is None:
            skipped.append(str(item["code"]))
            continue
        mark(Path(root), draft_of(done), "approved")
        approved.append({"code": done["code"], "command": done["command"], "system": done.get("system", ""), "env": done.get("env", ""), "task": done.get("task", ""), "draft": draft_of(done), "files": pinned[str(item["code"])]})
    return {"approved": True, "batch": True, "count": len(approved), "calls": approved, "skipped": skipped, "valid_minutes": minutes, "next": say("gate.action.next")}


CLOSED = "closed"  # (1.7.38, C13 FB-4) not a reason the person gives: the task was closed while the call waited, and the call is void


def void_for_task(root: Path, task: str, note: str = "") -> List[Dict[str, Any]]:
    """The task is closed: every call of it that still waits for the person is void. Each goes to the state `dismissed` with the reason `closed` (the same stub a dismissal leaves, so `approve` finds nothing pending
    and the agent that waits on the code is told it is void); the draft says dismissed. Never approved or run later. The entries voided, as they were; never raises (a task is closed whatever happens here)."""
    out: List[Dict[str, Any]] = []
    try:
        minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
        for item in pending_all(root, task):
            done = approvals.dismiss(root, str(item.get("code")), minutes, file=approvals.ACTIONS, reason=CLOSED, note=" ".join(str(note or "").split())[:NOTE_CHARS])
            if done is not None:
                mark(root, draft_of(done), "dismissed", reason=CLOSED)
                out.append(done)
    except Exception:  # noqa: BLE001 - see above
        pass
    return out


def held_elsewhere(root: Path, is_open: Any) -> List[Dict[str, Any]]:
    """(1.7.38, C13 FR 25) The calls that wait for the person and belong to no open task: a call of a chat that holds no task, and a call that came after its task was closed. Nobody waits for them, nothing on a task page shows them, and they count
    toward the limit of calls that wait. `is_open(task)` says whether a task is open. Oldest first; never raises."""
    out: List[Dict[str, Any]] = []
    try:
        minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
        for item in sorted(approvals.pending(root, minutes, file=approvals.ACTIONS), key=lambda one: str(one.get("created_at", ""))):
            task = str(item.get("task") or "")
            if not task or not is_open(task):
                out.append({"code": str(item.get("code") or ""), "system": str(item.get("system") or ""), "env": str(item.get("env") or ""), "verb": str(item.get("verb") or ""), "task": task.rsplit("/", 1)[-1],
                            "at": str(item.get("created_at") or ""), "command": " ".join(str(item.get("command") or "").split())[:160]})
    except Exception:  # noqa: BLE001 - a list for the board must not fail
        return []
    return out


def void_elsewhere(root: Path, codes: List[str], is_open: Any) -> List[str]:
    """Void the calls of `codes` that are held elsewhere (`held_elsewhere`): each goes to the state `dismissed` with the reason `closed`, as the calls of a task that is closed do. A code that is not one of them is left alone (a call of an open task
    is dismissed on its own page, with a reason). The codes voided."""
    wanted = {str(code or "").strip().upper() for code in codes}
    done: List[str] = []
    minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
    for item in held_elsewhere(root, is_open):
        if item["code"] in wanted:
            gone = approvals.dismiss(root, item["code"], minutes, file=approvals.ACTIONS, reason=CLOSED, note="")
            if gone is not None:
                mark(root, draft_of(gone), "dismissed", reason=CLOSED)
                done.append(item["code"])
    return done


REASONS = ("command", "connection", "later", "other_way")  # why the person did not approve (1.7.38): the command is wrong, a wrong connection or environment, not now, do it another way
LINE_REASONS = ("command", "other_way")  # these two may carry a line of the person's own words
NOTE_CHARS = 500


def dismiss_action(root: Path, code: str, interactive: Optional[bool] = None, reason: str = "", note: str = "", task: str = "") -> Dict[str, Any]:
    """The person says no to a held call (the board, 1.7.7): the entry goes, the draft says dismissed. Nothing is run. `reason` (1.7.38, one of REASONS, or none) and `note` (a line, for the two reasons
    that take one) are what the agent is told: at once by its wait on the code, else by a message from the board when it has a reason (the board decides; `agent` says where the agent stood)."""
    if interactive is None:
        interactive = approval.terminal_person()
    if not interactive:
        raise ValueError(say("gate.action.terminal_only"))
    reason = str(reason or "").strip()
    if reason and reason not in REASONS:
        raise ValueError(say("gate.action.reason.bad", reasons=", ".join(REASONS)))
    note = " ".join(str(note or "").split())[:NOTE_CHARS] if reason in LINE_REASONS else ""
    minutes = approvals.minutes(config.policy_or_empty(root, GATE_POLICY))
    before = approvals.find(root, code, minutes, file=approvals.ACTIONS)
    if before and not of_task(before, task):  # W2-01: a code of another task's call, sent with this task, dismisses nothing (the refusal of an unknown code)
        raise ValueError(say("gate.action.refused"))
    done = approvals.dismiss(root, code, minutes, file=approvals.ACTIONS, reason=reason, note=note)
    if done is None:
        raise ValueError(say("gate.action.refused"))
    mark(root, draft_of(done), "dismissed", reason=reason)
    return {"dismissed": True, "code": done["code"], "command": done["command"], "system": done.get("system", ""), "task": done.get("task", ""), "draft": draft_of(done), "reason": reason, "note": note,
            "agent": agent_place(before or done), "next": say("gate.action.dismissed")}


def reason_words(reason: str) -> str:
    """The kind of reason in words (no sentence stop: the text that holds it adds its own)."""
    return say(f"outbox.reason.{reason}") if reason in REASONS + (CLOSED, GONE) else say("outbox.reason.none")


def note_text(note: str) -> str:
    """The person's own line, for the text to the agent: on a line of its own, in quotes, whatever it ends with (it used to end the sentence and a second full stop followed: `two.'.`). Empty without a line."""
    return say("outbox.note", note=note) if note else ""


def reason_text(reason: str, note: str = "") -> str:
    """The reason in words, for the draft and the history line: the kind, then the person's line."""
    words = reason_words(reason)
    return f"{words}: {note}" if note else words


def decided(entry: Dict[str, Any], minutes: int = approvals.DEFAULT_MINUTES) -> Dict[str, Any]:
    """What `harness wait --approval` answers once the person decided: the facts of the entry and the text for the agent (1.7.38). `state`: approved, opened or dismissed."""
    state = entry.get("state")
    if state == "approved":
        return {"approved": True, "state": "approved", "next": say("wait.approval.approved", command=cli_command(), minutes=minutes, handle=approvals.ref(entry))}
    if state == "used" and entry.get("over"):  # a longer spelling of a call that was approved and has run (`X | head`)
        return {"approved": False, "state": "used", "used": True, "next": say("wait.approval.over")}
    if state == "used":  # (1.7.38, C13 FR 21) this call was approved and has run: a late answer of a wait must not make the agent run it again
        return {"approved": False, "state": "used", "used": True, "next": say("wait.approval.used")}
    if state == "opened":
        names = ", ".join(str(name) for name in entry.get("opened_for") or [])
        shown = ", ".join(opened_words(str(name), entry.get("opened_offers")) for name in entry.get("opened_for") or [])
        return {"approved": False, "state": "opened", "opened": True, "names": names, "next": say("wait.approval.opened", names=shown)}
    reason, note = str(entry.get("reason") or ""), str(entry.get("note") or "")
    why = reason_text(reason, note)
    if reason == GONE:
        return {"approved": False, "state": "dismissed", "dismissed": True, "reason": GONE, "note": "", "why": why, "next": say("wait.approval.gone"), "exit_code": 1}
    return {"approved": False, "state": "dismissed", "dismissed": True, "reason": reason or "none", "note": note, "why": why, "next": say("wait.approval.not_approved", why=reason_words(reason), note="" if reason == CLOSED else note_text(note), follow=follow_text(reason)), "exit_code": 1}  # a call void because the task closed has a note for the history, not words of the person


def follow_text(reason: str) -> str:
    """What the agent is to do after a call was not approved, by the reason (the rules for the agent: one source, here)."""
    text = say(f"wait.approval.follow.{reason}") if reason in REASONS or reason == CLOSED else say("wait.approval.follow.none")
    return text + messages.gap() + say("connections.ask") if reason == "connection" else text  # 1.7.38, C12 TB-08: the agent asked "which connection?" with PROD or the one just turned down as the default


def call_words(entry: Dict[str, Any], limit: int = 80) -> str:
    """A held call in a few words for a line the agent reads (1.9.2, U12): its command on one line, cut. The code of the call is not in it: the person types that code, the agent has no use for it in a message."""
    flat = " ".join(str(entry.get("command") or "").split())
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip() + "…"


def owed_dismissed(entry: Dict[str, Any]) -> str:
    """The line that goes before the person's next message to an agent whose turn ended on a call they did not approve, and who gave a reason (1.9.2, U12; before, `wake_dismissed` woke the agent with it: one paid turn
    for an "OK"). The command stands in the line, not the code."""
    reason, note = str(entry.get("reason") or ""), str(entry.get("note") or "")
    return say("owed.dismissed", call=call_words(entry), why=reason_words(reason), note=note_text(note), follow=follow_text(reason))
