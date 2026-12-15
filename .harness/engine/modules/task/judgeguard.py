"""(hook extension, stage 2) What the board decides about its own chats when the Copilot extension that judges their tool calls may be missing. Pure functions: no host, no socket, no clock of their own
(`preflight` reads the extension files, nothing else). `vslink` reads the cache, asks these, and does what they say.

The chats of the board do not run on Allow all. The extension of the harness answers every tool call (allow or deny), so a call it did not judge waits for Copilot's own confirmation. Two things follow:
  - before the board sends anything, the extension must be able to run (`preflight`): the host lets extensions load (`canvasesEnabled`), the files are there and are as accepted;
  - while a turn runs, the board stops it as soon as judgment is lost (`look`): the extension did not connect (`nostart`), went away (`lost`), or a call waits for a confirmation nobody judged (`unjudged`).
Design: section 3 of the hook extension goal (3.1 preflight, 3.2 the look, 3.4 no Allow all)."""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core import ahp

from . import chatask

SILENT_S = 180.0  # (1.9.8) seconds a running turn may show nothing at all (no text, no call, no question) while no extension is connected, before it counts as stuck (`silent`)
ARM_S = 30.0  # seconds after a turn began in which the extension may still connect (it starts with the first turn of a chat); after that, no connection stops the turn
CONSENT_TOOL = "extension_permission_consent"  # the host's own question: may this extension load? Answered once, for this one load
ALLOW_ONCE = "allow-once"
ALLOW_ALWAYS = "allow-extension-always"  # the host keeps this answer in its own settings (the board's agent host, under .harness/runtime): it does not ask again for this extension. The person chose it on 2026-12-01: a question the board answered late, or a turn stopped while it was open, left the chat without its extension
NOT_NOW = "not-now"  # the host's "not this time" for an extension: no setting that stays
SKILL_TOOL = "skill"  # 1.9.2 (hotfix): the host's own note for a message that starts with `/skill-name` (agentHostMain.js `fB`/`Sit`, host 1.147): a tool call of this name and a call id that starts with SYNTH_SKILL, completed at once, nothing run
SYNTH_SKILL = "synth-skill-"
HARNESS_EXT = "(project:harness)"  # how the host names the extension of `.github/extensions/harness/` in its load question ("Extension 'harness' (project:harness) wants to load ..."; test/consent-shape.md of the goal)
DEFAULT = "default"  # the host's value of `autoApprove` that asks for what no one allowed (`ahp.PERMISSIONS`)
ASSISTED = "assisted"  # (1.9.37) Copilot's model judges a call the harness left to it (gate.json `assisted`): it runs it or asks the person
REASONS = ("off", "policy", "missing", "changed", "noservice", "unread")  # why the board does not send (`preflight`; `noservice`: the board's judging service is not running; `unread`: the host's settings could not be read and the chat's extension is not connected)
STOPS = ("nostart", "lost", "unjudged")  # why a turn is stopped


def canvases_on(root_state: Any) -> bool:
    """`canvasesEnabled` of the host's root config: the host loads extensions only while it is true."""
    return ahp.config_values(root_state).get("canvasesEnabled") is True if isinstance(root_state, dict) else False


def policy_locked(root_state: Any) -> bool:
    """The root config says the setting cannot be changed (a policy of the organization): its schema marks `canvasesEnabled` as read only or as set by a policy. False when the host does not say."""
    config = root_state.get("config") if isinstance(root_state, dict) and isinstance(root_state.get("config"), dict) else {}
    schema = ((config.get("schema") or {}).get("properties") or {}).get("canvasesEnabled")
    return isinstance(schema, dict) and any(bool(schema.get(key)) for key in ("readOnly", "policy", "policyValue", "locked"))


def extension_problem(root: Path) -> str:
    """"" when both files of the extension are there and as the person accepted them (what `doctor.check_extension` checks), else `missing` or `changed`. A list that cannot be read is `changed`: unknown never passes."""
    import doctor  # the engine's own folder is on the path; imported when used, as the other modules do
    import integrity
    folder = Path(root) / doctor.EXTENSION_DIR
    if any(not (folder / name).is_file() for name in doctor.EXTENSION_FILES):
        return "missing"
    try:
        listed = integrity.read(Path(root))
        found = [name for name in (integrity.changes(Path(root), listed) if listed else []) if name.startswith(doctor.EXTENSION_DIR + "/")]
    except Exception:  # noqa: BLE001
        return "changed"
    if not found:
        return ""
    return "missing" if any(name.endswith("(gone)") for name in found) else "changed"


def preflight(root_state: Any, root: Path) -> Optional[str]:
    """Why the board must not send to a chat now: `off` (canvases are off in the host), `policy` (off, and the organization's policy keeps it so), `missing` or `changed` (the files of the extension). None: send."""
    if not canvases_on(root_state):
        return "policy" if policy_locked(root_state) else "off"
    return extension_problem(root) or None


def started_at(state: Any) -> Optional[float]:
    """When the running turn of a chat state began (epoch seconds), or None: no running turn, or a start that cannot be read."""
    active = state.get("activeTurn") if isinstance(state, dict) else None
    if not isinstance(active, dict) or not active.get("id"):
        return None
    try:
        return datetime.datetime.fromisoformat(str(active.get("startedAt")).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return None


def _calls(state: Any) -> List[Dict[str, Any]]:
    active = state.get("activeTurn") if isinstance(state, dict) else None
    return [part["toolCall"] for part in (active.get("responseParts") if isinstance(active, dict) else None) or [] if isinstance(part, dict) and isinstance(part.get("toolCall"), dict)]


def synthetic(call: Dict[str, Any]) -> bool:
    """1.9.2 (hotfix): the host's synthetic "Skill invoked" call: the host makes it for a message that starts with `/skill` (the board's reopen, go-on and Super messages) at once, and also when
    the model reads a skill itself (lab copy, 2026-12-04: `synth-skill-…` at the "Skill invoked" line either way). It ran nothing, so nothing was left unjudged. Both signs are needed (the tool name and the id the host gives it)."""
    return call.get("toolName") == SKILL_TOOL and str(call.get("toolCallId") or "").startswith(SYNTH_SKILL)


def called(state: Any) -> bool:
    """The running turn has a tool call (the extension's load question and the host's synthetic skill call are not ones). Before one, nothing ran unjudged: a turn that only writes text needs no judge, and a chat's Copilot
    session id (and so its extension's presence) is known only from its first model call. 1.9.2 (hotfix): the work PC, 2026-12-03: a reopened task's `/harness-my-task` message made the synthetic call at once, ARM_S
    counted while the host still prepared the new session, and the board stopped the turn "The extension did not start" 0.1 s after the extension connected."""
    return any(call.get("toolName") != CONSENT_TOOL and not synthetic(call) for call in _calls(state))


def silent(state: Any) -> bool:
    """(1.9.8) The running turn has shown nothing yet: no part of the answer, no tool call, no question. On a fresh agent host (2026-12-05) the extension waited for a load answer the host
    never showed, and the turn stayed like this with no end: no call ever came, so the `nostart` rule below never fired."""
    active = state.get("activeTurn") if isinstance(state, dict) else None
    if not isinstance(active, dict) or not active.get("id"):
        return False
    parts = active.get("responseParts") if isinstance(active.get("responseParts"), list) else []
    return all(isinstance(part, dict) and part.get("kind") == "toolCall" and synthetic(part.get("toolCall") or {}) for part in parts)  # the host's note of a `/skill` message is no sign of life


def loading(state: Any) -> bool:
    """The extension's load question of the running turn waits for its answer, or the extension is loading after it (`running`). Nothing of the turn runs meanwhile; on the work PC the
    question came 41 s after the message (2026-12-01), so ARM_S cannot count from the start of the turn."""
    return any(call.get("toolName") == CONSENT_TOOL and call.get("status") in (chatask.PENDING, "running") for call in _calls(state))


def waiting_calls(state: Any) -> List[Dict[str, Any]]:
    """The tool calls of the running turn that wait for Copilot's own confirmation, in order."""
    active = state.get("activeTurn") if isinstance(state, dict) else None
    found = []
    for part in (active.get("responseParts") if isinstance(active, dict) else None) or []:
        call = part.get("toolCall") if isinstance(part, dict) else None
        if isinstance(call, dict) and call.get("status") == chatask.PENDING and call.get("toolCallId"):
            found.append(call)
    return found


def ours(call: Dict[str, Any]) -> bool:
    """The load question is about the harness extension of this repository (its folder is a guardrail); any other extension is not let in by the board."""
    return HARNESS_EXT in str(call.get("invocationMessage") or "")


def refuse_action(turn: str, call: Dict[str, Any]) -> Dict[str, Any]:
    """Not this time, for an extension that is not the harness's: no setting that stays."""
    return {"type": "chat/toolCallConfirmed", "turnId": turn, "toolCallId": call["toolCallId"], "approved": False, "selectedOptionId": NOT_NOW}


def consent_action(turn: str, call: Dict[str, Any]) -> Dict[str, Any]:
    """Allow the harness extension: `allow-extension-always` when the host offers it (it then loads the extension without asking from now on), else `allow-once`.
    The files are still checked before every send (`preflight`): a changed or missing extension is never sent to."""
    offered = {str(option.get("id")) for option in call.get("options") or [] if isinstance(option, dict)}
    choice = ALLOW_ALWAYS if ALLOW_ALWAYS in offered else ALLOW_ONCE
    return {"type": "chat/toolCallConfirmed", "turnId": turn, "toolCallId": call["toolCallId"], "approved": True, "selectedOptionId": choice}


def _asked(asked: Callable[[str], bool], ident: str) -> bool:
    try:
        return asked(ident) is True
    except Exception:  # noqa: BLE001 - not known: the call is taken as not judged, the strict side
        return False


def look(state: Any, presence: Dict[str, Any], now: float, turn_started: Optional[float] = None, approve: Any = None, main: bool = True, asked: Optional[Callable[[str], bool]] = None, preparing: bool = False,
         assisted: bool = False) -> List[Dict[str, Any]]:
    """What to do about one chat, from its cached state and the extension's presence (`hookserve.present`: `{state: connected|gone|never, since, why}`, or `unknown` while the board knows no Copilot
    session id of the chat) at `now` (epoch seconds), in this order:
      {"do": "consent", "call", "action"}   the extension's own load question: allow always when offered
      {"do": "deny", "call", "command", "action"}   a call that waits for Copilot's confirmation: nobody judged it, so it does not run
      {"do": "cancel", "why": nostart|lost|unjudged, "turn", "started", ...}   stop the running turn (it ends as cancelled)
      {"do": "reset", "value", "was"}   the chat is not on the permission it must be on (`wanted`): put it there
    `turn_started`: when the running turn began (default: read from the state); the board gives the time it answered the extension's load question when that is later. A turn is stopped as
    `nostart` only once it has a tool call, ARM_S after that time, while no load question is open. `approve`: the `autoApprove` value of the chat, or None when not known. `main`: false for the chat of a subagent: its presence is the
    one of its parent, so only the calls are looked at (a deny there is for the caller to turn into a stop of the parent's turn). `asked`: whether the gate answered a call id with `ask` (`hookserve.was_asked`):
    Copilot's confirmation of such a call is the gate's question for the person, so it is left to the person (the task page shows it as before). `preparing` (1.9.3): the host's session of the chat is still `creating`
    (no `session/ready` yet; the work PC takes 35 to 45 s): no extension can have started, so `nostart` is never decided meanwhile. The caller also counts ARM_S from the later of the turn start and that `session/ready`."""
    acts: List[Dict[str, Any]] = []
    active = state.get("activeTurn") if isinstance(state, dict) and isinstance(state.get("activeTurn"), dict) else None
    turn = str(active.get("id") or "") if active else ""
    if turn:
        for call in waiting_calls(state):
            if call.get("toolName") != CONSENT_TOOL and asked is not None and _asked(asked, str(call["toolCallId"])):
                continue
            if call.get("toolName") == CONSENT_TOOL:
                acts.append({"do": "consent", "call": str(call["toolCallId"]), "action": consent_action(turn, call) if ours(call) else refuse_action(turn, call)})
            else:
                acts.append({"do": "deny", "call": str(call["toolCallId"]), "command": chatask.one_line(chatask.command_of(call), chatask.MAX_COMMAND),
                             "action": chatask.confirm_action({"toolCall": call, "turnId": turn}, False)})
    if main and turn and active is not None:
        began = turn_started if turn_started is not None else started_at(state)
        gone = presence.get("state") == "gone"
        since = presence.get("since") if isinstance(presence.get("since"), (int, float)) else 0.0
        stop: Dict[str, Any] = {}
        if gone and began is not None and since >= began and (called(state) or now - since > ARM_S):
            stop = {"why": "lost", "reason": str(presence.get("why") or ""), "gone": since}  # it was there for this turn, and went
            # chat-reclaim, measured 2026-12-01: the first message to a chat the host restored (after a board start, or after the board let the chat go) makes the host refresh the
            # session: it stops that extension and starts a new one, which joins within Copilot's 30 s. Before a tool call came, ARM_S is left for it; a call, or no new one by then, stops the turn
        elif presence.get("state") != "connected" and began is not None and now - began > ARM_S and called(state) and not loading(state) and not preparing:
            stop = {"why": "nostart", "reason": str(presence.get("why") or presence.get("state") or "never")}  # a tool call came and no extension judges it (`unknown`: no Copilot session id of the chat is known)
        elif presence.get("state") != "connected" and began is not None and now - max(began, since if gone else 0.0) > SILENT_S and silent(state) and not preparing:  # an extension that went in this turn: counted from then
            stop = {"why": "nostart", "reason": "silent"}  # 1.9.8: nothing at all came, and no extension: the turn would wait forever
        elif any(act["do"] == "deny" for act in acts) and presence.get("state") in ("never", "gone") and not loading(state) and not preparing:
            stop = {"why": "nostart", "reason": "absent", "command": next(act["command"] for act in acts if act["do"] == "deny")}  # ext-startup: no extension in this chat at all (Copilot gave up on it, 30 s): the cause is that, not the call
        elif any(act["do"] == "deny" for act in acts):
            stop = {"why": "unjudged", "command": next(act["command"] for act in acts if act["do"] == "deny")}
        if stop:
            acts.append({"do": "cancel", "turn": turn, "started": active.get("startedAt"), **stop})
    want = wanted(assisted, presence)
    if approve is not None and approve != want:
        acts.append({"do": "reset", "value": want, "was": str(approve)})
    return acts


def wanted(assisted: bool, presence: Dict[str, Any]) -> str:
    """(1.9.37) The `autoApprove` a chat of the board must be on. ASSISTED only while gate.json `assisted` is on and the harness extension of the chat is connected: without the extension
    no hook judges a call, and Copilot's model alone would run what it approves. Anything else: DEFAULT (a call nobody judged waits, and `look` refuses it)."""
    return ASSISTED if assisted and isinstance(presence, dict) and presence.get("state") == "connected" else DEFAULT
