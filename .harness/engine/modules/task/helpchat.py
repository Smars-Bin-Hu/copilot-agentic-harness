"""The Help chat of the board (1.9.8): the person asks in a window, the board starts the read-only skill `harness-help` in ONE chat of its own, and the answer is drawn in that window.

The shape is the super agent's, much smaller: no queue, no journal, no limit, no files. `vslink` makes the chat on the first question (`help_send`), sends every later question to the same chat,
and keeps it subscribed only while an answer runs and the page still looks at it (`help_view`). When the turn has ended the board lets the chat go: an idle board reads nothing for Help.
The page keeps the conversation in memory; `fresh` (the page has none) makes a new chat, as does Start over.

`/api/skill {step: "help", op}` is the one door (`BoardServer.skill`): `ask {words, lang, fresh}`, `view`, `stop`, `reset`. Nothing here writes a file. The message is made by `skillsend.message`,
so the words are checked as they are for any one-click skill (one line, at most `skillsend.MAX_WORDS` characters, no control characters).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from core import ahp

from . import chatlive, judgeguard, modelwords, skillsend, superbrain, thinkfacts, vslink
from .common import CommandError, say

SKILL = "harness-help"
SHOWN_TOOLS = ("read", "search", "web", "run", "agent", "other")  # a tool call is one row with what it works on; the agent's thinking is not shown
WHY_OFF = ("off", "not-ready")  # the refusals worded with the words of a chat that cannot be made (`create.refused.*`); the rest are `send.refused.*`


def refusal(why: str) -> str:
    if why == "unguarded":
        return say("dock.help.unguarded")  # the words of a task's send point to the task page: Help has none
    if why == "not-idle":
        return say("dock.help.busy")
    return say(f"create.refused.{why}" if why in WHY_OFF else f"send.refused.{why}")


def model_plan(root: Path, link: Any) -> Dict[str, Any]:
    """Claude Haiku 5.5 on its default (100K) window, as the host lists it; else any Haiku; else no model named (the host chooses). Never raises."""
    try:
        models = [item for item in link.model_list() if isinstance(item, dict) and item.get("id")]
    except Exception:  # noqa: BLE001 - a helper: the host chooses
        models = []
    found = next((item for item in models if item["id"] == superbrain.model_of(models)), None) or next((item for item in models if item["id"] == superbrain.MODEL_ID), None) or next((item for item in models if "haiku" in str(item["id"]).lower()), None)
    if not found:
        return {}
    choice = thinkfacts.sized(root, link, ahp.model_choice(found)) or ahp.model_choice(found)  # a model whose price steps up is named with the size under the step: never the 1M window
    return choice


def item_of(item: Dict[str, Any]) -> Dict[str, Any]:
    """What the page needs of one item of `chatlive`: the answer's markdown as blocks, a tool call as a row, an error."""
    kind = item.get("k")
    if kind == "text":
        return {"id": item["id"], "k": "text", "blocks": item.get("blocks") or [], "live": bool(item.get("live")), "cut": bool(item.get("cut"))}
    if kind == "tool":
        return {"id": item["id"], "k": "tool", "kind": item.get("kind") or "other", "target": item.get("target") or item.get("say") or item.get("name") or "", "st": item.get("st") or "run"}
    if kind == "err":
        return {"id": item["id"], "k": "err", "text": item.get("text") or ""}
    return {}


class Help:
    """One per board. Holds nothing of its own: the chat is the link's (`help_chat`), the conversation is the page's."""

    def __init__(self, root: Path, link: Any) -> None:
        self.root = Path(root)
        self.link = link

    def ask(self, data: Dict[str, Any]) -> Dict[str, Any]:
        text = skillsend.message(self.root, {"skill": SKILL, "words": data.get("words"), "lang": data.get("lang") or "en"})
        if not str(data.get("words") or "").strip():
            raise CommandError(say("create.refused.text.empty"))
        why = self.link.create_blocked()
        if why:
            raise CommandError(refusal(why))
        if data.get("fresh") is True:
            self.link.help_forget()
        plan = {"session": "", "chat": "", "model": model_plan(self.root, self.link) or None, "approve": judgeguard.DEFAULT}
        asked = data.get("chat") if isinstance(data.get("chat"), dict) else {}  # a conversation the page kept: its chat, when the host still has it
        resume = data.get("fresh") is not True and bool(asked)
        if resume:
            session, chat = str(asked.get("session") or ""), str(asked.get("chat") or "")
            if not (session.startswith("ahp-session:/") and chat.startswith("ahp-chat:/") and len(session) < 200 and len(chat) < 200):
                raise CommandError(say("serve.refused.request"))
            plan.update(session=session, chat=chat)
        else:
            known = getattr(self.link, "help_chat", None) or {}
            if data.get("fresh") is not True and known.get("session") and known.get("chat"):
                plan.update(session=known["session"], chat=known["chat"])
        try:
            try:
                done = self.link.help_send(plan, text)
            except ahp.AhpError:
                if resume:
                    return {"gone": True}  # the host no longer has that chat: the page says so and offers a new one
                if not (plan["session"] or plan["chat"]):
                    raise
                done = self.link.help_send(dict(plan, session="", chat=""), text)  # VS Code lost the chat: a new one, once
        except vslink.Refused as error:
            raise CommandError(refusal(error.why)) from None
        except CommandError:
            raise
        except Exception as error:  # noqa: BLE001 - the host's own words, never a path
            from .boardserve import host_words  # late: boardserve imports this module
            raise CommandError(say("create.refused.host", why=host_words(error))) from None
        return {"sent": True, "session": str(done.get("session") or ""), "chat": str(done.get("chat") or "")}

    def stop(self) -> Dict[str, Any]:
        try:
            self.link.help_stop()
        except vslink.Refused as error:
            raise CommandError(refusal(error.why)) from None
        return {"stopped": True}

    def reset(self) -> Dict[str, Any]:
        self.link.help_forget()
        return {"reset": True}

    def view(self) -> Dict[str, Any]:
        """What the page draws now. From the link's cache only (no file, no call to the host). `running`: a turn runs; `held`: the link holds the chat (False after the answer: the page keeps what it drew)."""
        seen = self.link.help_view()
        if not seen:
            return {"held": False, "running": False, "items": [], "turn": "", "stage": "", "status": "", "error": ""}
        state = seen.get("state")
        if not isinstance(state, dict):
            return {"held": False, "running": False, "items": [], "turn": "", "stage": "", "status": seen.get("status") or "", "error": ""}
        built = chatlive.build(state, {}, self.root)
        items: List[Dict[str, Any]] = [shown for shown in (item_of(item) for item in built["items"] if item.get("k") != "tool" or item.get("kind") in SHOWN_TOOLS) if shown]
        turn, running = chatlive.last_turn(state)
        stage = "" if not running else "writing" if any(item["k"] == "text" for item in items) else "reading" if any(item["k"] == "tool" for item in items) else "waking"
        out: Dict[str, Any] = {"held": True, "running": bool(running), "items": items, "turn": built.get("turn") or "", "stage": stage, "status": seen.get("status") or "",
                               "error": next((item["text"] for item in items if item["k"] == "err"), "")}
        if turn and not running:
            nano = superbrain.turn_nano(turn)
            use = superbrain.turn_use(turn)
            if nano is not None or use.get("model"):
                entry = next((item for item in getattr(self.link, "models", None) or [] if isinstance(item, dict) and item.get("id") == use.get("model")), None) or {}
                out["cost"] = {"credits": round(nano / superbrain.NANO, 2) if nano is not None else None, "model": modelwords.words(use["model"], entry.get("name"), short=True) if use.get("model") else ""}
        return out
