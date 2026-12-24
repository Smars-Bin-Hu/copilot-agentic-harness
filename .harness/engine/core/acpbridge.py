"""The CLI way (1.10): Copilot CLI (`copilot --acp`) made to look like the board's own agent host. Python standard library only.

The board talks to its chats in the Agent Host Protocol (`ahp.Connection`, `modules/task/vslink.py`). This module is a small agent host inside the board's process: the board's own
`ahp.Connection` connects to it through an in-memory transport (`Wire`) with the same WebSocket frames and JSON-RPC it uses for `code agent host`, so nothing above the connection
changes. Behind it, one `copilot --acp` process (`core.acp`) runs every chat. What is translated, and what was measured on Copilot CLI 1.0.121 (spike, 2026-12-06):

- A session of the board (`ahp-session:/<id>`, its chat `ahp-chat:/<id>`) is one ACP session. A session the board made keeps the address the board chose (`board-sessions.json`);
  one it finds (`session/list`) is `ahp-session:/<ACP session id>`. The ACP session id is the Copilot session id: it goes on every usage (`sdkSessionId`), as the host does.
- A turn: `chat/turnStarted` -> `session/set_model` (+ `reasoning_effort` where the model takes one) -> `session/prompt`. Its updates become the host's actions: text and thinking
  parts, tool calls (`toolCallStart` / `Ready` / `Complete`), usage (from the session's `events.jsonl`, one record per model call), and the end (`turnComplete` / `Cancelled` / `error`).
  Tool calls still open at the end are closed as cancelled (ACP sends them no last update).
- Stop: `session/cancel`. A steer: a second `session/prompt` while the turn runs (Copilot CLI interrupts and goes on with both). A queued message: kept here, sent when the turn ends.
- A permission request is a tool call that waits (`pending-confirmation`) and an `inputNeeded` item; the person's yes is `allow_once`, no is `reject_once` (never `allow_always`).
  A request to launch the harness extension itself (`project:harness`) is answered `allow_once` when the command carries the flag that approves it: Copilot CLI 1.0.121 asks for
  it in some new sessions although the flag is there (measured: 5 of 12). Without the flag, or for any other extension, the request is refused and the chat counts as unguarded:
  the board then sends nothing more (`ready`: `cli-unguarded`).
- A form question (`elicitation/create`) is an `inputRequest` part and an `inputNeeded` item; the answers go back as the form's content.
- What Copilot CLI cannot do is refused or left out: truncating a chat (Withdraw), stopping background work. `allow_all` is set only for a chat the board made with `autoApprove`.
- A chat the board holds is loaded (`session/load`, the history replayed as turns) when it stays subscribed; a chat nobody holds any more is closed (`session/close`), which ends its
  extension process. The process ends with the board; a turn that runs then is cut (accepted for this way).
- The API key is never read: only the path of the providers file goes to the process.
"""

from __future__ import annotations

import base64
import collections
import copy
import hashlib
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Set, Tuple

from . import acp, ahp, byokcost, messages, unattended

SESSION_PREFIX = "ahp-session:/"
CHAT_PREFIX = "ahp-chat:/"
KEEP_TURNS = 20  # turns of a chat the bridge holds (the board keeps its own last few)
LOAD_AFTER = 1.5  # seconds a chat stays subscribed before its history is loaded (a scan that reads it once does not load it)
MAP_FILE = "board-sessions.json"
MODELS_FILE = "models.json"
TURNS_DIR = "board-turns"  # one file per Copilot session: the prompts the board sent, in order, with the turn each began (`Bridge._note_prompt`)
LEAD = 200  # characters of a message that tell it from another, in that file
SID_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{5,99}$")  # a Copilot session id as a folder name: nothing that leaves the folder
EFFORTS = ("low", "medium", "high", "xhigh", "max")
TOOL_NAMES = {"execute": "bash", "read": "view", "edit": "edit", "delete": "edit", "move": "edit", "search": "rg", "fetch": "web_fetch", "think": "think"}
EXTENSION_LAUNCH = "extension-launch-"
REPLAYED = "harness.replay"  # `_meta` of an action that repeats a turn of a loaded chat's history: the board's memory takes it, its record of the task only when the turn is not there yet
HARNESS_EXTENSION = "project:harness"  # the one extension `acp.EXTENSION_FLAG` approves: its launch request (only this name) is allowed once
AGENT_META = "github.com/copilot"
INITIATOR = {"vscode.session.initiator": {"name": "vscode"}}


def home_of(root: Path) -> Path:
    """Copilot's home for the board's CLI way: its chats, its trust list, its logs (`COPILOT_HOME`)."""
    return Path(root) / ".harness" / "runtime" / "copilot-cli"


def lead_of(text: Any) -> str:
    return " ".join(str(text or "").split())[:LEAD]


def read_prompts(home: Path, sid: str) -> List[Tuple[str, str]]:
    """The prompts the board sent to a session, oldest first: (turn id, or "" for a message added to a running turn; the start of its text). A line that cannot be used is skipped."""
    out: List[Tuple[str, str]] = []
    if not SID_OK.match(sid):
        return out
    try:
        with open(home / TURNS_DIR / (sid + ".jsonl"), "rb") as handle:
            data = handle.read(4 * 1024 * 1024)
    except OSError:
        return out
    for raw in data.split(b"\n"):
        try:
            row = json.loads(raw.decode("utf-8", "replace"))
            out.append((str(row["turn"] or ""), str(row["lead"])))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def read_ends(home: Path, sid: str) -> Dict[str, Dict[str, Any]]:
    """What the board noted of each turn it sent to a session: when it began (`at`), how long it took in milliseconds (`took`) and its `usage` (model, tokens, cost). `session/load` gives none of them, and a page
    without them shows the time of the load, no model and no cost."""
    out: Dict[str, Dict[str, Any]] = {}
    if not SID_OK.match(sid):
        return out
    try:
        with open(home / TURNS_DIR / (sid + ".jsonl"), "rb") as handle:
            data = handle.read(4 * 1024 * 1024)
    except OSError:
        return out
    for raw in data.split(b"\n"):
        try:
            row = json.loads(raw.decode("utf-8", "replace"))
            turn = str(row["turn"] or "")
            if turn and isinstance(row.get("at"), str):
                out[turn] = {"at": row["at"]}
            elif turn in out and "took" in row:
                out[turn].update(took=max(0, int(row["took"])), usage=row["usage"] if isinstance(row.get("usage"), dict) else {})
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return out


def history_ids(sid: str, replayed: List[Tuple[str, str]], prompts: List[Tuple[str, str]]) -> Dict[str, str]:
    """The turn id each replayed turn gets, so that loading a chat again never makes a second copy of a turn in the board's record (it keeps turns by id).
    `replayed`: (the id the replay gave, the text of the person's message) in order. A replayed message is the next prompt of the board with the same start: it takes that
    turn's id. One the board did not send as a turn (typed in a terminal, or added to a running turn) gets an id made from the session and its text, the same at every load. Pure."""
    out: Dict[str, str] = {}
    at = 0
    seen: Dict[str, int] = {}
    used: Set[str] = set()
    for temp, text in replayed:
        lead = lead_of(text)
        found = next((index for index in range(at, len(prompts)) if prompts[index][1] == lead), None)
        ident = ""
        if found is not None:
            at = found + 1
            ident = prompts[found][0]
        if not ident or ident in used:
            digest = hashlib.sha1((sid + "\n" + lead).encode("utf-8", "replace")).hexdigest()[:12]
            seen[digest] = seen.get(digest, 0) + 1
            ident = "history-%s-%d" % (digest, seen[digest])
        used.add(ident)
        out[temp] = ident
    return out


def is_byok(model_id: str) -> bool:
    """A model of the providers file (`anthropic/claude-haiku-5-5`): billed to the person's key, no Copilot credits, no thinking effort."""
    return "/" in str(model_id or "")


def trust_folder(home: Path, folder: Path) -> None:
    """Add the folder to `trustedFolders` of Copilot's config in the board's home (Copilot CLI runs no repository hook in a folder it does not trust). What is there is kept."""
    path = home / "config.json"
    data: Dict[str, Any] = {}
    try:
        text = path.read_text(encoding="utf-8")
        data = json.loads("\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//")))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    folders = [item for item in data.get("trustedFolders") or [] if isinstance(item, str)]
    for one in (str(folder), os.path.realpath(str(folder))):
        if one not in folders:
            folders.append(one)
    data["trustedFolders"] = folders
    home.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


class Wire:
    """The client end of an in-memory connection, as `ahp.Connection` wants a transport: `wait`, `read`, `write`, `close`. What the client writes goes to `bridge.feed`."""

    def __init__(self, bridge: "Bridge") -> None:
        self.bridge = bridge
        self.buffer = b""
        self.closed = False
        self.ready = threading.Condition()

    def put(self, data: bytes) -> None:
        with self.ready:
            self.buffer += data
            self.ready.notify_all()

    def wait(self, timeout: float) -> bool:
        with self.ready:
            if not self.buffer and not self.closed:
                self.ready.wait(max(0.0, timeout))
            return bool(self.buffer) or self.closed

    def read(self) -> bytes:
        with self.ready:
            data, self.buffer = self.buffer, b""
            return data

    def write(self, data: bytes) -> None:
        if self.closed:
            raise OSError("closed")
        self.bridge.feed(data)

    def close(self) -> None:
        with self.ready:
            self.closed = True
            self.ready.notify_all()
        self.bridge.client_closed()


def server_frame(data: bytes, opcode: int = 1) -> bytes:
    """A frame as a host sends it: not masked."""
    size = len(data)
    if size < 126:
        head = bytes([0x80 | opcode, size])
    elif size < 65536:
        head = bytes([0x80 | opcode, 126]) + size.to_bytes(2, "big")
    else:
        head = bytes([0x80 | opcode, 127]) + size.to_bytes(8, "big")
    return head + data


def _text(content: Any) -> str:
    """The text of an ACP content block (`{type: text, text}`), or "" for any other kind."""
    return str(content.get("text") or "") if isinstance(content, dict) and content.get("type") == "text" else ""


def tool_content(update: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The result of an ACP tool call as the host's content: text items."""
    out: List[Dict[str, Any]] = []
    for item in update.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "content" and _text(item.get("content")):
            out.append({"type": "text", "text": _text(item.get("content"))})
        elif isinstance(item, dict) and item.get("type") == "diff":
            out.append({"type": "text", "text": "edited " + str(item.get("path") or "")})
    raw = update.get("rawOutput") if isinstance(update.get("rawOutput"), dict) else {}
    if not out and isinstance(raw.get("content"), str) and raw["content"]:
        out.append({"type": "text", "text": raw["content"]})
    return out


def questions_of(schema: Any) -> List[Dict[str, Any]]:
    """The questions of an ACP form (`requestedSchema`) in the host's shape (`chatask.question_view` reads them)."""
    schema = schema if isinstance(schema, dict) else {}
    required = set(item for item in schema.get("required") or [] if isinstance(item, str))
    out: List[Dict[str, Any]] = []
    for key, prop in (schema.get("properties") or {}).items():
        if not isinstance(prop, dict):
            continue
        kind, options = "text", []
        choices = prop.get("oneOf") or prop.get("anyOf")
        if isinstance(choices, list) and choices:
            options = [{"id": str(item.get("const")), "label": str(item.get("title") or item.get("const"))} for item in choices if isinstance(item, dict) and item.get("const") is not None]
            kind = "single-select"
        elif isinstance(prop.get("enum"), list):
            names = prop.get("enumNames") if isinstance(prop.get("enumNames"), list) else []
            options = [{"id": str(value), "label": str(names[at]) if at < len(names) else str(value)} for at, value in enumerate(prop["enum"])]
            kind = "single-select"
        elif prop.get("type") == "array":
            items = prop.get("items") if isinstance(prop.get("items"), dict) else {}
            choices = items.get("anyOf") or items.get("oneOf")
            if isinstance(choices, list):
                options = [{"id": str(item.get("const")), "label": str(item.get("title") or item.get("const"))} for item in choices if isinstance(item, dict) and item.get("const") is not None]
            elif isinstance(items.get("enum"), list):
                options = [{"id": str(value), "label": str(value)} for value in items["enum"]]
            kind = "multi-select"
        elif prop.get("type") == "boolean":
            kind = "boolean"
        elif prop.get("type") in ("number", "integer"):
            kind = prop["type"]
        out.append({"id": str(key), "title": str(prop.get("title") or key), "message": str(prop.get("description") or ""), "kind": kind, "required": key in required,
                    **({"options": options, "allowFreeformInput": False} if options else {})})
    return out


def form_content(answers: Dict[str, Any], questions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The host's answers (`{qid: {state, value: {kind, value}}}`) as the content of an ACP form."""
    kinds = {question["id"]: question["kind"] for question in questions}
    out: Dict[str, Any] = {}
    for key, answer in (answers or {}).items():
        if not isinstance(answer, dict) or answer.get("state") != "submitted" or not isinstance(answer.get("value"), dict):
            continue
        value = answer["value"].get("value")
        if answer["value"].get("kind") == "text" and kinds.get(key) == "single-select":
            out[key] = str(value)
        elif kinds.get(key) == "integer" and isinstance(value, (int, float)):
            out[key] = int(value)
        else:
            out[key] = value
    return out


class Session:
    """What the bridge holds of one ACP session."""

    def __init__(self, sid: str, resource: str, cwd: str) -> None:
        self.sid, self.resource, self.chat = sid, resource, resource.replace(SESSION_PREFIX, CHAT_PREFIX, 1)
        self.cwd = cwd
        self.title = ""
        self.modified = ahp.utc_stamp()
        self.status = ahp.IDLE
        self.loaded = False
        self.loading = False
        self.state: Dict[str, Any] = {"status": ahp.IDLE, "title": "", "modifiedAt": self.modified, "config": {"values": {"mode": "interactive", "autoApprove": "default"}},
                                      "turns": [], "activeTurn": None, "queuedMessages": []}
        self.session_state: Dict[str, Any] = {"inputNeeded": [], "config": {"values": {"mode": "interactive", "autoApprove": "default"}, "schema": {"properties": {}}},
                                              "chats": [], "defaultChat": self.chat, "lifecycle": "ready", "_meta": dict(INITIATOR)}
        self.prompts = 0  # prompts sent whose answer has not come
        self.cancelling = False
        self.cancel_duration: Any = None
        self.queued: Deque[Dict[str, Any]] = collections.deque()
        self.calls: Dict[str, Dict[str, Any]] = {}  # tool call id -> {chat, started, ended}
        self.waiting: Dict[str, Dict[str, Any]] = {}  # inputNeeded id -> {rpc, kind, call, questions}
        self.text_part: Optional[Tuple[str, str]] = None  # (kind, id) of the part the next chunk grows
        self.model = ""
        self.effort = ""
        self.events_at = 0
        self.used: Optional[int] = None
        self.size: Optional[int] = None
        self.compactions = 0
        self.subs: Dict[str, Dict[str, Any]] = {}  # task tool call id -> {chat, agent, state}
        self.agents: Dict[str, str] = {}  # agentId -> task tool call id
        self.unguarded = False
        self.replay: Optional[Dict[str, Any]] = None
        self.placeholder = ""  # the id of the one turn that stands for the history until it is loaded
        self.spent: Optional[Tuple[str, byokcost.Tally]] = None  # (turn id, the turn's calls on the API key): its estimate goes on each usage of the turn

    def summary(self) -> Dict[str, Any]:
        uri = ahp.folder_uri(self.cwd)
        return {"resource": self.resource, "provider": ahp.LOCAL_PROVIDER, "title": self.title, "status": self.status, "modifiedAt": self.modified,
                "workingDirectories": [uri], "project": {"uri": uri}, "defaultChat": self.chat, "chats": [{"resource": self.chat}], "_meta": dict(INITIATOR)}


class Bridge:
    """The agent host the board connects to on the CLI way. `start()` starts `copilot --acp`; `connect()` gives a new `ahp.Connection` to it."""

    def __init__(self, root: Path, program: str, env: Dict[str, str], agent_factory: Optional[Callable[..., Any]] = None, load_after: float = LOAD_AFTER,
                 argv: Optional[List[str]] = None) -> None:
        self.root = Path(root)
        self.argv = argv or acp.command(program)
        self.home = home_of(self.root)
        self.program, self.env = program, env
        self.agent_factory = agent_factory or acp.Agent
        self.load_after = load_after
        self.agent: Any = None
        self.lock = threading.RLock()
        self.wires: List[Tuple[Wire, ahp.Decoder]] = []
        self.wire: Optional[Wire] = None
        self.decoder = ahp.Decoder()
        self.upgraded = False
        self.inbox = b""
        self.sessions: Dict[str, Session] = {}  # resource -> Session
        self.by_sid: Dict[str, Session] = {}
        self.by_chat: Dict[str, Session] = {}
        self.held: Dict[str, int] = collections.defaultdict(int)  # channel -> subscribes
        self.root_config: Dict[str, Any] = {"workspaceTrust": {"enabled": False}, ahp.EXTENSION_KEY: {ahp.HARNESS_EXTENSION: "allow"}}
        self.models: List[Dict[str, Any]] = []
        self.version = ""
        self.closed = False
        self.ext_refused = 0
        self.ext_allowed = 0
        self.why = ""
        self._map = self._read_map()

    # --- life --------------------------------------------------------------------------------------------------------

    def start(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        trust_folder(self.home, self.root)
        self.agent = self.agent_factory(self.argv, str(self.root), self.env, self._from_agent)
        self.agent.start()
        info = self.agent.initialize()
        self.version = str(((info or {}).get("agentInfo") or {}).get("version") or "")
        self.models = self._read_models()
        if not self.models:
            self._probe_models()

    def connect(self) -> ahp.Connection:
        """A new connection of the board to this host (one at a time: a new one replaces the last)."""
        wire = Wire(self)
        with self.lock:
            self.wire, self.decoder, self.upgraded, self.inbox = wire, ahp.Decoder(), False, b""
            self.held.clear()
        link = ahp.Connection(wire)
        link.pid = getattr(self.agent, "pid", None)
        link.upgrade()
        link.hello()
        return link

    def alive(self) -> bool:
        return self.agent is not None and self.agent.alive()

    def close(self) -> None:
        self.closed = True
        if self.agent is not None:
            self.agent.close()
        wire = self.wire
        if wire is not None:
            with wire.ready:
                wire.closed = True
                wire.ready.notify_all()

    def client_closed(self) -> None:
        pass

    # --- the map of the board's addresses ------------------------------------------------------------------------------

    def _read_map(self) -> Dict[str, str]:
        try:
            data = json.loads((self.home / MAP_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(key): str(value) for key, value in data.items()} if isinstance(data, dict) else {}

    def _write_map(self) -> None:
        try:
            self.home.mkdir(parents=True, exist_ok=True)
            (self.home / MAP_FILE).write_text(json.dumps(self._map, indent=1), encoding="utf-8")
        except OSError:
            pass

    def _resource_of(self, sid: str) -> str:
        found = next((resource for resource, one in self._map.items() if one == sid), None)
        return found or SESSION_PREFIX + sid

    # --- models ----------------------------------------------------------------------------------------------------------

    def _read_models(self) -> List[Dict[str, Any]]:
        try:
            data = json.loads((self.home / MODELS_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def _keep_models(self, result: Dict[str, Any]) -> None:
        """The models a `session/new` or `session/load` lists, with what `configOptions` says of each (price category, usage multiplier)."""
        listed = ((result or {}).get("models") or {}).get("availableModels")
        if not isinstance(listed, list) or not listed:
            return
        extra: Dict[str, Dict[str, Any]] = {}
        effort = False
        for option in (result or {}).get("configOptions") or []:
            if isinstance(option, dict) and option.get("id") == "model":
                for item in option.get("options") or []:
                    if isinstance(item, dict) and item.get("value"):
                        extra[str(item["value"])] = item.get("_meta") or {}
            if isinstance(option, dict) and option.get("id") == "reasoning_effort":
                effort = True
        models = []
        for item in listed:
            if not isinstance(item, dict) or not item.get("modelId"):
                continue
            ident = str(item["modelId"])
            meta = dict(item.get("_meta") or extra.get(ident) or {})
            byok = is_byok(ident)
            model: Dict[str, Any] = {"id": ident, "name": str(item.get("name") or ident), "policyState": "enabled",
                                     "_meta": {"priceCategory": str(meta.get("copilotPriceCategory") or ""), "copilotUsage": str(meta.get("copilotUsage") or ""), "source": "byok" if byok else "copilot"}}
            if effort and not byok and ident != ahp.FUSION_ID:
                model["configSchema"] = {"properties": {"thinkingLevel": {"enum": list(EFFORTS), "default": "medium"}}}
            models.append(model)
        with self.lock:
            self.models = models
        try:
            (self.home / MODELS_FILE).write_text(json.dumps(models, indent=1), encoding="utf-8")
        except OSError:
            pass

    def _probe_models(self) -> None:
        """No list kept yet: one empty session tells it, and goes again (closed, its folder taken away)."""
        try:
            result = self.agent.call("session/new", {"cwd": str(self.root), "mcpServers": []})
        except acp.AcpError:
            return
        self._keep_models(result or {})
        sid = str((result or {}).get("sessionId") or "")
        if sid:
            try:
                self.agent.call("session/close", {"sessionId": sid}, timeout=15)
            except acp.AcpError:
                pass
            folder = self.home / "session-state" / sid
            if folder.is_dir() and folder.resolve().parent == (self.home / "session-state").resolve():
                import shutil  # noqa: PLC0415
                shutil.rmtree(folder, ignore_errors=True)

    def root_state(self) -> Dict[str, Any]:
        with self.lock:
            return {"agents": [{"provider": ahp.LOCAL_PROVIDER, "models": copy.deepcopy(self.models)}], "config": {"values": copy.deepcopy(self.root_config)}}

    # --- the wire: frames from the board ---------------------------------------------------------------------------

    def feed(self, data: bytes) -> None:
        with self.lock:
            if not self.upgraded:
                self.inbox += data
                if b"\r\n\r\n" not in self.inbox:
                    return
                _head, rest = self.inbox.split(b"\r\n\r\n", 1)
                self.upgraded, self.inbox = True, b""
                if self.wire is not None:
                    self.wire.put(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
                data = rest
            frames = self.decoder.feed(data) if data else []
        for opcode, body in frames:
            if opcode == 8:
                return
            if opcode == 9:
                self._put_frame(server_frame(body, 10))
            if opcode != 1:
                continue
            try:
                message = json.loads(body.decode("utf-8"))
            except ValueError:
                continue
            if isinstance(message, dict):
                self._handle(message)

    def _put_frame(self, frame: bytes) -> None:
        wire = self.wire
        if wire is not None and not wire.closed:
            wire.put(frame)

    def _send(self, message: Dict[str, Any]) -> None:
        self._put_frame(server_frame(json.dumps(message).encode("utf-8")))

    def _answer(self, ident: Any, result: Any = None, error: Optional[str] = None) -> None:
        if ident is None:
            return
        if error is not None:
            self._send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32603, "message": error[:500]}})
        else:
            self._send({"jsonrpc": "2.0", "id": ident, "result": result if result is not None else {}})

    def _handle(self, message: Dict[str, Any]) -> None:
        method, params, ident = str(message.get("method") or ""), message.get("params") or {}, message.get("id")
        if not method:
            return
        try:
            if method == "initialize":
                self._answer(ident, {"protocolVersion": ahp.PROTOCOL})
            elif method == "authenticate":
                self._answer(ident, {})  # Copilot CLI keeps its own sign-in
            elif method == "listSessions":
                threading.Thread(target=self._list, args=(ident,), daemon=True).start()
            elif method == "subscribe":
                self._subscribe(ident, str(params.get("channel") or ""))
            elif method == "unsubscribe":
                self._unsubscribe(str(params.get("channel") or ""))
                self._answer(ident, {})
            elif method == "createSession":
                threading.Thread(target=self._create, args=(ident, params), daemon=True).start()
            elif method == "dispatchAction":
                self._dispatch(str(params.get("channel") or ""), params.get("action") or {})
            elif ident is not None:
                self._answer(ident, error=f"{method}: not on the Copilot CLI way")
        except acp.AcpError as error:
            self._answer(ident, error=str(error))

    # --- sessions ------------------------------------------------------------------------------------------------------

    def _adopt(self, sid: str, cwd: str, title: str = "", updated: str = "") -> Session:
        with self.lock:
            found = self.by_sid.get(sid)
            if found is not None:
                return found
            one = Session(sid, self._resource_of(sid), cwd or str(self.root))
            one.title = title or ""
            one.modified = updated or one.modified
            one.state["title"] = one.title
            first = next((row for row in read_prompts(self.home, sid) if row[0]), ("history-" + sid, ""))  # a chat the board made: its first turn, which the board's record holds already
            one.placeholder = first[0]
            one.state["turns"] = [{"id": first[0], "state": "complete", "message": {"text": first[1]}, "responseParts": [],
                                   "usage": {"_meta": {"vscode.modelCall": {"sdkSessionId": sid}}}}]  # the chat's Copilot id, before its history is loaded
            self.sessions[one.resource], self.by_sid[sid], self.by_chat[one.chat] = one, one, one
            self.skip_events(one)
            return one

    def _list(self, ident: Any) -> None:
        try:
            result = self.agent.call("session/list", {"cwd": str(self.root)})
        except acp.AcpError as error:
            self._answer(ident, error=str(error))
            return
        for item in (result or {}).get("sessions") or []:
            if isinstance(item, dict) and item.get("sessionId"):
                one = self._adopt(str(item["sessionId"]), str(item.get("cwd") or ""), str(item.get("title") or ""), str(item.get("updatedAt") or ""))
                if item.get("title") and not one.title:
                    one.title = str(item["title"])
        for sid in set(self._map.values()):  # a chat the board made or carried here (`carry`), whether Copilot CLI lists it or not: its folder is what counts
            if sid not in self.by_sid and SID_OK.match(sid) and (self.home / "session-state" / sid).is_dir():
                self._adopt(sid, str(self.root))
        with self.lock:
            items = [one.summary() for one in self.sessions.values()]
        self._answer(ident, {"items": items})

    def _create(self, ident: Any, params: Dict[str, Any]) -> None:
        resource = str(params.get("channel") or SESSION_PREFIX + str(uuid.uuid4()))
        try:
            result = self.agent.call("session/new", {"cwd": str(self.root), "mcpServers": []})
            sid = str(result["sessionId"])
            run = params.get("harnessUnattended")  # nobody at the screen: the mark is on the session before anything is sent to it
            if run is not None:
                try:
                    marked = unattended.mark(self.root, sid, run["event"], run["deadline"], run["limit"], task=run["task"])
                except Exception:  # noqa: BLE001 - not marked: the first message does not go
                    marked = False
                if not marked:
                    self._answer(ident, error="createSession failed: the mark of the unattended run was not written")
                    return
            self._keep_models(result)
            config = params.get("config") if isinstance(params.get("config"), dict) else {}
            agent = params.get("agent") if isinstance(params.get("agent"), dict) else {}
            if agent.get("uri"):
                name = re.sub(r"\.agent\.md$", "", str(agent["uri"]).replace("\\", "/").rsplit("/", 1)[-1])
                self.agent.call("session/set_config_option", {"sessionId": sid, "configId": "agent", "value": name})
            if config.get("autoApprove") == "autoApprove":
                self.agent.call("session/set_config_option", {"sessionId": sid, "configId": "allow_all", "value": "on"})
        except (acp.AcpError, KeyError, TypeError) as error:
            self._answer(ident, error=f"createSession failed: {error}")
            return
        with self.lock:
            self._map[resource] = sid
            self._write_map()
            one = Session(sid, resource, str(self.root))
            one.loaded = True
            for key in ("mode", "autoApprove"):
                if config.get(key):
                    one.state["config"]["values"][key] = config[key]
                    one.session_state["config"]["values"][key] = config[key]
            self.sessions[resource], self.by_sid[sid], self.by_chat[one.chat] = one, one, one
            summary = one.summary()
        self._answer(ident, {})
        self._send({"jsonrpc": "2.0", "method": "root/sessionAdded", "params": {"summary": summary}})

    def _subscribe(self, ident: Any, channel: str) -> None:
        if channel == ahp.ROOT_CHANNEL:
            with self.lock:
                self.held[channel] += 1
            self._answer(ident, {"snapshot": {"state": self.root_state()}})
            return
        with self.lock:
            one = self.sessions.get(channel) or self.by_chat.get(channel) or self._sub_owner(channel)
            if one is None:
                self._answer(ident, error=f"subscribe: unknown channel {channel}")
                return
            self.held[channel] += 1
            if channel == one.resource:
                state = copy.deepcopy(one.session_state)
            elif channel == one.chat:
                state = copy.deepcopy(one.state)
            else:
                state = copy.deepcopy(self._sub_state(one, channel))
            want_load = channel == one.chat and not one.loaded and not one.loading
        self._answer(ident, {"snapshot": {"state": state}})
        if want_load:
            threading.Timer(self.load_after, self._load_if_held, args=(one,)).start()

    def _unsubscribe(self, channel: str) -> None:
        with self.lock:
            if self.held.get(channel, 0) > 1:
                self.held[channel] -= 1
            else:
                self.held.pop(channel, None)
            one = self.sessions.get(channel) or self.by_chat.get(channel)
            idle = one is not None and one.loaded and not one.prompts and not one.waiting and not self.held.get(one.chat) and not self.held.get(one.resource)
        if idle and one is not None:
            threading.Thread(target=self._let_go, args=(one,), daemon=True).start()

    def _let_go(self, one: Session) -> None:
        """Nobody holds the chat and it does nothing: close it in Copilot CLI (its extension process ends). It is loaded again when it is held."""
        time.sleep(0.5)
        with self.lock:
            if one.prompts or one.waiting or self.held.get(one.chat) or self.held.get(one.resource) or not one.loaded:
                return
            one.loaded = False
        try:
            self.agent.call("session/close", {"sessionId": one.sid}, timeout=15)
        except acp.AcpError:
            pass

    def _load_if_held(self, one: Session) -> None:
        with self.lock:
            if not self.held.get(one.chat) or one.loaded or one.loading:
                return
            one.loading = True
            one.replay = {"turn": None, "order": []}
        try:
            result = self.agent.call("session/load", {"sessionId": one.sid, "cwd": one.cwd, "mcpServers": []}, timeout=60)
            self._keep_models(result or {})
        except acp.AcpError:
            with self.lock:
                one.loading, one.replay = False, None
            return
        with self.lock:
            self._replay_end(one)
            one.loading, one.loaded, one.replay = False, True, None

    def ensure_loaded(self, one: Session) -> None:
        """A turn is about to go to a chat that is not loaded in Copilot CLI: load it first (its history is replayed only when the board holds the chat)."""
        if one.loaded:
            return
        with self.lock:
            one.loading = True
            one.replay = {"turn": None, "order": []}
        try:
            result = self.agent.call("session/load", {"sessionId": one.sid, "cwd": one.cwd, "mcpServers": []}, timeout=60)
            self._keep_models(result or {})
        finally:
            with self.lock:
                self._replay_end(one)
                one.loading, one.replay = False, None
        one.loaded = True

    # --- actions to the board -----------------------------------------------------------------------------------------

    def _emit(self, one: Session, action: Dict[str, Any], channel: str = "") -> None:
        """Apply an action of a chat to the bridge's own state and send it to the board when the board holds the channel. Under the lock."""
        channel = channel or one.chat
        if channel == one.chat:
            ahp.reduce_chat(one.state, action, keep=KEEP_TURNS)
        elif channel == one.resource:
            ahp.reduce_session(one.session_state, action)
            if action.get("type") == "session/inputNeededSet":
                need = action.get("request") or {}
                items = [item for item in one.session_state.get("inputNeeded") or [] if item.get("id") != need.get("id")]
                one.session_state["inputNeeded"] = items + [need]
            elif action.get("type") == "session/inputNeededRemoved":
                one.session_state["inputNeeded"] = [item for item in one.session_state.get("inputNeeded") or [] if item.get("id") != action.get("id")]
        else:
            sub = next((item for item in one.subs.values() if item["chat"] == channel), None)
            if sub is not None:
                ahp.reduce_chat(sub["state"], action, keep=KEEP_TURNS)
        if self.held.get(channel) and one.replay is None:
            self._send({"jsonrpc": "2.0", "method": "action", "params": {"channel": channel, "action": action}})

    def _status(self, one: Session, bits: int) -> None:
        if one.status == bits:
            return
        one.status = bits
        one.state["status"] = bits
        one.modified = ahp.utc_stamp()
        self._send({"jsonrpc": "2.0", "method": "root/sessionSummaryChanged", "params": {"session": one.resource, "changes": {"status": bits, "modifiedAt": one.modified}}})

    def _active(self, one: Session) -> Optional[Dict[str, Any]]:
        active = one.state.get("activeTurn")
        return active if isinstance(active, dict) else None

    # --- what the board asks --------------------------------------------------------------------------------------------

    def _dispatch(self, channel: str, action: Dict[str, Any]) -> None:
        kind = str(action.get("type") or "")
        if channel == ahp.ROOT_CHANNEL:
            if kind == "root/configChanged" and isinstance(action.get("config"), dict):
                with self.lock:
                    self.root_config.update(action["config"])
            return
        with self.lock:
            one = self.by_chat.get(channel) or self.sessions.get(channel)
        if one is None:
            one = self._sub_owner(channel)  # a subagent's chat: the board answers its held calls and questions there (the session's handlers find them by id)
            if one is None or kind not in ("chat/toolCallConfirmed", "chat/toolCallResultConfirmed", "chat/inputAnswerChanged", "chat/inputCompleted"):
                return
        if kind == "chat/turnStarted":
            threading.Thread(target=self._start_turn, args=(one, action), daemon=True).start()
        elif kind == "chat/turnCancelled":
            with self.lock:
                if self._active(one) is None:
                    return
                one.cancelling, one.cancel_duration = True, action.get("duration")
                one.queued.clear()
            try:
                self.agent.notify("session/cancel", {"sessionId": one.sid})
            except acp.AcpError:
                pass
        elif kind == "chat/pendingMessageSet":
            message = action.get("message") if isinstance(action.get("message"), dict) else {}
            with self.lock:
                self._emit(one, action)
                if action.get("kind") == "steering" and self._active(one) is not None:
                    self._emit(one, {"type": "chat/pendingMessageRemoved", "id": action.get("id"), "kind": "steering"})
                    steer = True
                else:
                    one.queued.append({"id": action.get("id"), "message": message})
                    steer = False
                idle = self._active(one) is None
            if steer:
                self._prompt(one, message, str((self._active(one) or {}).get("id") or ""), steer=True)
            elif idle:
                self._next_queued(one)
        elif kind == "chat/pendingMessageRemoved":
            with self.lock:
                one.queued = collections.deque(item for item in one.queued if item["id"] != action.get("id"))
                self._emit(one, action)
        elif kind in ("chat/toolCallConfirmed", "chat/toolCallResultConfirmed"):
            self._confirm(one, action)
        elif kind == "chat/inputAnswerChanged":
            with self.lock:
                item = next((item for item in one.waiting.values() if item["kind"] == "form" and item["request"] == action.get("requestId")), {})
                self._emit(one, dict(action, turnId=action.get("turnId") or item.get("turn")), item.get("chat") or one.chat)
        elif kind == "chat/inputCompleted":
            self._answer_form(one, action)
        elif kind == "chat/configChanged" and isinstance(action.get("config"), dict):
            with self.lock:
                self._emit(one, action)
            if "autoApprove" in action["config"]:
                try:
                    self.agent.call("session/set_config_option", {"sessionId": one.sid, "configId": "allow_all", "value": "on" if action["config"]["autoApprove"] == "autoApprove" else "off"})
                except acp.AcpError:
                    pass
        elif kind == "session/titleChanged":
            with self.lock:
                one.title = str(action.get("title") or "")[:120]
                one.state["title"] = one.title
            self._send({"jsonrpc": "2.0", "method": "root/sessionSummaryChanged", "params": {"session": one.resource, "changes": {"title": one.title}}})
        elif kind == "chat/turnResume":
            with self.lock:
                turns = [turn for turn in one.state.get("turns") or [] if isinstance(turn, dict)]
                last = turns[-1] if turns and turns[-1].get("id") == action.get("turnId") else None
            if last is not None:
                again = {"type": "chat/turnStarted", "turnId": str(uuid.uuid4()), "startedAt": ahp.utc_stamp(), "message": dict(last.get("message") or {})}
                threading.Thread(target=self._start_turn, args=(one, again), daemon=True).start()
        # chat/truncated (Withdraw) and other actions: Copilot CLI has no such thing; the page does not offer them on this way

    def _start_turn(self, one: Session, action: Dict[str, Any]) -> None:
        message = action.get("message") if isinstance(action.get("message"), dict) else {}
        try:
            self.ensure_loaded(one)
        except acp.AcpError:
            pass
        with self.lock:
            if self._active(one) is not None:  # a turn runs: the host would refuse; the board checks before, this keeps it so
                return
            kept = {key: value for key, value in action.items()}
            kept["message"] = {key: value for key, value in message.items() if key != "attachments"}
            one.text_part = None
            one.cancelling = False
            self._emit(one, kept)
            self._emit(one, {"type": "chat/usage", "turnId": str(action.get("turnId") or ""), "usage": self._usage({}, one)})  # the Copilot id of the chat from its first turn, as the host gives it
            self._status(one, ahp.IN_PROGRESS)
        model = message.get("model") if isinstance(message.get("model"), dict) else {}
        problem = self._set_model(one, model)
        if problem:
            with self.lock:
                self._end_turn(one, "error", problem)
            return
        self._prompt(one, message, str(action.get("turnId") or ""))

    def _set_model(self, one: Session, model: Dict[str, Any]) -> str:
        ident = str(model.get("id") or "")
        if ident and ident != one.model:
            try:
                self.agent.call("session/set_model", {"sessionId": one.sid, "modelId": ident})
            except acp.AcpError as error:
                return str(error)
            one.model = ident
        effort = str(((model.get("config") or {}) if isinstance(model.get("config"), dict) else {}).get("thinkingLevel") or "")
        if effort and effort != one.effort and not is_byok(one.model):
            try:
                self.agent.call("session/set_config_option", {"sessionId": one.sid, "configId": "reasoning_effort", "value": effort})
                one.effort = effort
            except acp.AcpError:
                pass  # a model that takes no effort: it uses its own
        return ""

    def _blocks(self, message: Dict[str, Any]) -> List[Dict[str, Any]]:
        blocks: List[Dict[str, Any]] = [{"type": "text", "text": str(message.get("text") or "")}]
        for item in message.get("attachments") or []:
            if not isinstance(item, dict) or not item.get("data"):
                continue
            kind = str(item.get("contentType") or "application/octet-stream")
            if kind.startswith("image/"):
                blocks.append({"type": "image", "mimeType": kind, "data": item["data"]})
            else:
                blocks.append({"type": "resource", "resource": {"uri": "attachment:///" + str(item.get("label") or "file"), "mimeType": kind, "blob": item["data"]}})
        return blocks

    def _note_prompt(self, one: Session, turn: str, text: Any) -> None:
        """Keep which turn of the board a prompt began (`TURNS_DIR`): when the chat is loaded again, its replayed history takes these ids (`history_ids`). A failed write costs a second copy of a turn, no more."""
        active = self._active(one) or {}
        self._note_turn(one, {"turn": turn, "lead": lead_of(text), "at": str((active.get("startedAt") if active.get("id") == turn else "") or ahp.utc_stamp())})

    def _note_turn(self, one: Session, row: Dict[str, Any]) -> None:
        if not SID_OK.match(one.sid):
            return
        try:
            folder = self.home / TURNS_DIR
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / (one.sid + ".jsonl"), "a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
        except OSError:
            pass

    def _prompt(self, one: Session, message: Dict[str, Any], turn: str, steer: bool = False) -> None:
        self._note_prompt(one, "" if steer else turn, message.get("text"))
        with self.lock:
            one.prompts += 1
        try:
            self.agent.call_async("session/prompt", {"sessionId": one.sid, "prompt": self._blocks(message)}, lambda result, error: self._prompt_done(one, turn, result, error))
        except acp.AcpError as error:
            self._prompt_done(one, turn, None, error)

    def _prompt_done(self, one: Session, turn: str, result: Any, error: Optional[acp.AcpError]) -> None:
        with self.lock:
            one.prompts = max(0, one.prompts - 1)
            if one.prompts:  # a steer took over the turn: the first prompt ends as cancelled, the turn goes on
                return
            active = self._active(one)
            if active is None or (turn and active.get("id") != turn and not active.get("id")):
                return
            self._read_usage(one)
            if error is not None:
                self._end_turn(one, "error", str(error))
            else:
                stop = str((result or {}).get("stopReason") or "end_turn")
                self._end_turn(one, "cancelled" if stop == "cancelled" or one.cancelling else "complete", "" if stop in ("end_turn", "cancelled") else stop)
        self._next_queued(one)

    def _end_turn(self, one: Session, how: str, problem: str = "") -> None:
        """Under the lock: close what is still open, then end the turn."""
        active = self._active(one)
        if active is None:
            return
        turn = str(active.get("id") or "")
        for ident, call in list(one.calls.items()):
            if not call.get("ended"):
                self._emit(one, {"type": "chat/toolCallComplete", "turnId": turn, "toolCallId": ident, "result": {"success": False, "error": {"message": "cancelled"}}})
                call["ended"] = True
        for key in list(one.waiting):
            self._emit(one, {"type": "session/inputNeededRemoved", "id": key}, one.resource)
        one.waiting.clear()
        for sub in one.subs.values():
            self._end_sub(one, sub, "cancelled")
        if str((active.get("message") or {}).get("text") or "").strip() == "/compact":  # how the board tells a compaction worked (`chatctx.compaction_ok`): no output, the size after
            self._emit(one, {"type": "chat/usage", "turnId": turn, "usage": self._usage({"inputTokens": one.used or 0, "outputTokens": 0}, one)})
        duration = one.cancel_duration if how == "cancelled" and one.cancel_duration is not None else self._elapsed(active)
        if turn:
            self._note_turn(one, {"turn": turn, "took": duration or 0, "usage": active.get("usage") or {}})
        if how == "error":
            self._emit(one, {"type": "chat/error", "turnId": turn, "duration": duration, "part": {"kind": "error", "message": problem[:500], "resumable": True}})
        else:
            self._emit(one, {"type": "chat/turnComplete" if how == "complete" else "chat/turnCancelled", "turnId": turn, "duration": duration})
        one.calls.clear()
        one.text_part = None
        one.cancelling, one.cancel_duration = False, None
        self._status(one, ahp.ERROR | ahp.IDLE if how == "error" else ahp.IDLE)

    @staticmethod
    def _elapsed(active: Dict[str, Any]) -> int:
        started = active.get("startedAt")
        try:
            import datetime  # noqa: PLC0415
            begun = datetime.datetime.fromisoformat(str(started).replace("Z", "+00:00"))
            return max(0, int((datetime.datetime.now(datetime.timezone.utc) - begun).total_seconds() * 1000))
        except (TypeError, ValueError):
            return 0

    def _next_queued(self, one: Session) -> None:
        with self.lock:
            if self._active(one) is not None or not one.queued:
                return
            item = one.queued.popleft()
        action = {"type": "chat/turnStarted", "turnId": str(uuid.uuid4()), "startedAt": ahp.utc_stamp(), "message": item["message"], "queuedMessageId": item["id"]}
        self._start_turn(one, action)

    def _answered(self, one: Session) -> None:
        """Under the lock: the person answered. With nothing else to answer the session says that it runs again: a session that went on saying "input" held the page at "Sent. Waiting for the agent to
        start" for two minutes, and the next card (a call that waits for approval) was not shown."""
        if not one.waiting and self._active(one) is not None:
            self._status(one, ahp.IN_PROGRESS)

    def _confirm(self, one: Session, action: Dict[str, Any]) -> None:
        with self.lock:
            key = next((key for key, item in one.waiting.items() if item["kind"] == "confirm" and item["call"] == action.get("toolCallId")), None)
            if key is None:
                return
            item = one.waiting.pop(key)
            self._emit(one, action, item.get("chat") or one.chat)
            self._emit(one, {"type": "session/inputNeededRemoved", "id": key}, one.resource)
            self._answered(one)
        option = item["allow"] if action.get("approved") else item["deny"]
        try:
            self.agent.respond(item["rpc"], {"outcome": {"outcome": "selected", "optionId": option}})
        except acp.AcpError:
            pass

    def _answer_form(self, one: Session, action: Dict[str, Any]) -> None:
        with self.lock:
            key = next((key for key, item in one.waiting.items() if item["kind"] == "form" and item["request"] == action.get("requestId")), None)
            if key is None:
                return
            item = one.waiting.pop(key)
            self._emit(one, dict(action, turnId=action.get("turnId") or item.get("turn")), item.get("chat") or one.chat)  # the board names the question, not its turn: without the turn the answer was dropped, and the page said "waits for you" for good
            self._emit(one, {"type": "session/inputNeededRemoved", "id": key}, one.resource)
            self._answered(one)
        content = form_content(action.get("answers") or {}, item["questions"])
        accepted = action.get("response", "accept") == "accept" and bool(content)
        try:
            self.agent.respond(item["rpc"], {"action": "accept", "content": content} if accepted else {"action": "decline"})
        except acp.AcpError:
            pass

    # --- what Copilot CLI says ------------------------------------------------------------------------------------------

    def _from_agent(self, message: Dict[str, Any]) -> None:
        method, params = str(message.get("method") or ""), message.get("params") or {}
        if method == "_closed":
            self.why = "copilot ended"
            wire = self.wire
            if wire is not None:
                with wire.ready:
                    wire.closed = True
                    wire.ready.notify_all()
            return
        if method == "session/request_permission":
            self._permission(message)
            return
        if method == "elicitation/create":
            self._form(message)
            return
        if method != "session/update":
            if "id" in message:
                self.agent.respond(message["id"], error={"code": -32601, "message": "method not found"})
            return
        sid = str(params.get("sessionId") or "")
        update = params.get("update") if isinstance(params.get("update"), dict) else {}
        with self.lock:
            one = self.by_sid.get(sid)
            if one is None:
                return
            self._update(one, update)

    def _turn_for(self, one: Session) -> str:
        """The turn an update belongs to; in a replay, a turn of the history (made when its user message comes)."""
        if one.replay is not None:
            if one.replay.get("turn") is None:
                self._replay_turn(one, "")
            return str(one.replay["turn"])
        active = self._active(one)
        return str(active.get("id") or "") if active else ""

    def _replay_turn(self, one: Session, text: str) -> None:
        if one.replay.get("turn") is not None:
            ahp.reduce_chat(one.state, {"type": "chat/turnComplete", "turnId": one.replay["turn"], "duration": 0}, keep=KEEP_TURNS)
        turn = "history-" + str(uuid.uuid4())
        one.replay["turn"] = turn
        one.replay.setdefault("order", []).append([turn, text])
        one.text_part = None
        ahp.reduce_chat(one.state, {"type": "chat/turnStarted", "turnId": turn, "startedAt": None, "message": {"text": text}}, keep=KEEP_TURNS)
        ahp.reduce_chat(one.state, {"type": "chat/usage", "turnId": turn, "usage": {"_meta": {"vscode.modelCall": {"sdkSessionId": one.sid}}}}, keep=KEEP_TURNS)

    def _replay_end(self, one: Session) -> None:
        """Under the lock: the history is in the bridge's state; the board gets it as the turns of a fresh snapshot (it asks again when it holds the chat)."""
        if one.replay is not None and one.replay.get("turn") is not None:
            ahp.reduce_chat(one.state, {"type": "chat/turnComplete", "turnId": one.replay["turn"], "duration": 0}, keep=KEEP_TURNS)
        order = [(str(temp), str(text)) for temp, text in (one.replay or {}).get("order") or []]
        ids = history_ids(one.sid, order, read_prompts(self.home, one.sid)) if order else {}
        real = [turn for turn in one.state.get("turns") or [] if turn.get("id") in ids]
        ends = read_ends(self.home, one.sid) if real else {}
        if real:  # the history came: it stands in place of the one turn that stood for it
            for turn in real:
                turn["id"] = ids[turn["id"]]
                noted = ends.get(turn["id"]) or {}
                turn["startedAt"], turn["duration"] = noted.get("at"), noted.get("took") or 0
                turn["usage"] = noted.get("usage") or turn.get("usage")
            one.state["turns"] = real
        one.replay = None
        one.calls.clear()
        one.text_part = None
        self.skip_events(one)
        if self.held.get(one.chat):  # the board's memory gets the history as actions, marked: the link writes only the turns the task's record does not hold yet
            mark = {"_meta": {REPLAYED: True}}
            for turn in one.state.get("turns") or []:
                self._send({"jsonrpc": "2.0", "method": "action", "params": {"channel": one.chat, "action": {"type": "chat/turnStarted", "turnId": turn["id"], "startedAt": turn.get("startedAt"), "message": turn.get("message") or {}, **mark}}})
                for part in turn.get("responseParts") or []:
                    self._send({"jsonrpc": "2.0", "method": "action", "params": {"channel": one.chat, "action": {"type": "chat/responsePart", "turnId": turn["id"], "part": part, **mark}}})
                if turn.get("usage"):
                    self._send({"jsonrpc": "2.0", "method": "action", "params": {"channel": one.chat, "action": {"type": "chat/usage", "turnId": turn["id"], "usage": turn["usage"], **mark}}})
                self._send({"jsonrpc": "2.0", "method": "action", "params": {"channel": one.chat, "action": {"type": "chat/turnComplete", "turnId": turn["id"], "duration": turn.get("duration") or 0, **mark}}})

    def _update(self, one: Session, update: Dict[str, Any]) -> None:
        """Under the lock: one `session/update` of a session."""
        kind = str(update.get("sessionUpdate") or "")
        if kind == "user_message_chunk":
            if one.replay is not None:
                text = _text(update.get("content"))
                if one.text_part is not None and one.text_part[0] == "user":  # the same user message, in more chunks
                    active = self._active(one)
                    if active is not None:
                        message = active.setdefault("message", {})
                        message["text"] = str(message.get("text") or "") + text
                    if one.replay.get("order"):
                        one.replay["order"][-1][1] += text
                    return
                self._replay_turn(one, text)
                one.text_part = ("user", "")
            return
        if kind in ("agent_message_chunk", "agent_thought_chunk"):
            text = _text(update.get("content"))
            if not text or (one.replay is None and text.startswith("Info: Operation cancelled")):
                return
            channel, turn = self._chat_of_call(one, update)  # a subagent's words carry its agent id and go to its own chat
            if not turn:
                return
            sub = next((item for item in one.subs.values() if item["chat"] == channel), None) if channel != one.chat else None
            last = sub.get("text_part") if sub is not None else one.text_part
            part_kind = "markdown" if kind == "agent_message_chunk" else "reasoning"
            if last is not None and last[0] == part_kind:
                self._emit(one, {"type": "chat/delta" if part_kind == "markdown" else "chat/reasoning", "turnId": turn, "partId": last[1], "content": text}, channel)
            else:
                part = {"kind": part_kind, "id": str(uuid.uuid4()), "content": text}
                if sub is not None:
                    sub["text_part"], sub["said"] = (part_kind, part["id"]), True
                else:
                    one.text_part = (part_kind, part["id"])
                self._emit(one, {"type": "chat/responsePart", "turnId": turn, "part": part}, channel)
            return
        if kind == "tool_call":
            self._tool_call(one, update)
            return
        if kind == "tool_call_update":
            self._tool_update(one, update)
            return
        if kind == "usage_update":
            if any(not sub.get("ended") for sub in one.subs.values()):
                return  # a running subagent's own context (it carries no agent id): not the main chat's size, and no compaction of it
            used = update.get("used")
            if isinstance(used, (int, float)) and not isinstance(used, bool):
                if one.used is not None and used < one.used * 0.8:
                    one.compactions += 1
                one.used = int(used)
            if isinstance(update.get("size"), (int, float)):
                one.size = int(update["size"])
            if one.replay is None:
                self._read_usage(one)
            return
        if kind == "session_info_update":
            if update.get("title"):
                one.title = str(update["title"])[:200]
                one.state["title"] = one.title
                self._send({"jsonrpc": "2.0", "method": "root/sessionSummaryChanged", "params": {"session": one.resource, "changes": {"title": one.title}}})
            return

    def _chat_of_call(self, one: Session, update: Dict[str, Any]) -> Tuple[str, str]:
        """(channel, turn) of a tool call: a subagent's own chat when the call carries its agent id, else the session's chat."""
        meta = update.get("_meta") if isinstance(update.get("_meta"), dict) else {}
        agent = str((meta.get(AGENT_META) or {}).get("agentId") or "") if isinstance(meta.get(AGENT_META), dict) else ""
        if agent and one.replay is None:
            owner = one.agents.get(agent)
            if owner is None:
                owner = next((key for key, sub in one.subs.items() if not sub.get("agent") and not sub.get("ended")), None)
                if owner is not None:
                    one.agents[agent] = owner
                    one.subs[owner]["agent"] = agent
            if owner is not None:
                sub = one.subs[owner]
                return sub["chat"], str(sub["turn"])
        return one.chat, self._turn_for(one)

    def _tool_call(self, one: Session, update: Dict[str, Any]) -> None:
        ident = str(update.get("toolCallId") or "")
        if not ident or ident in one.calls:
            if ident in one.calls:
                self._tool_update(one, update)
            return
        channel, turn = self._chat_of_call(one, update)
        if not turn:
            return
        raw = update.get("rawInput") if isinstance(update.get("rawInput"), dict) else {}
        kind = str(update.get("kind") or "other")
        task = bool(raw.get("agent_type"))
        name = "task" if task else TOOL_NAMES.get(kind, kind)
        title = str(update.get("title") or name)
        meta: Dict[str, Any] = {"toolKind": {"execute": "terminal"}.get(kind, kind)}
        if task:
            sub_chat = one.chat + "/sub/" + ident
            meta["subagentChatUri"] = sub_chat
        one.calls[ident] = {"chat": channel, "turn": turn, "ended": False, **({"input": raw} if raw else {})}
        one.text_part = None if channel == one.chat else one.text_part
        self._emit(one, {"type": "chat/toolCallStart", "turnId": turn, "toolCallId": ident, "toolName": name, "displayName": title, "invocationMessage": title, "_meta": meta}, channel)
        if task:
            self._start_sub(one, ident, sub_chat, str(raw.get("agent_type") or ""), str(raw.get("description") or raw.get("name") or title), str(raw.get("prompt") or ""))
        status = update.get("status")
        if status in ("in_progress", "completed", "failed"):
            self._tool_update(one, update)

    def _tool_update(self, one: Session, update: Dict[str, Any]) -> None:
        ident = str(update.get("toolCallId") or "")
        call = one.calls.get(ident)
        if call is None:
            if update.get("title") or update.get("kind"):
                self._tool_call(one, dict(update, status=None))
                call = one.calls.get(ident)
            if call is None:
                return
        raw = update.get("rawInput") if isinstance(update.get("rawInput"), dict) else None
        status = update.get("status")
        if status in ("in_progress", "completed", "failed") and not call.get("ready"):
            call["ready"] = True
            raw = raw if raw is not None else call.get("input")
            self._emit(one, {"type": "chat/toolCallReady", "turnId": call["turn"], "toolCallId": ident, "confirmed": "not-needed",
                             **({"toolInput": json.dumps(raw, ensure_ascii=False)} if raw is not None else {}), **({"invocationMessage": update["title"]} if update.get("title") else {})}, call["chat"])
        elif raw is not None and not call.get("ready"):
            call["input"] = raw
        if status in ("completed", "failed") and not call.get("ended"):
            call["ended"] = True
            raw_out = update.get("rawOutput") if isinstance(update.get("rawOutput"), dict) else {}
            result: Dict[str, Any] = {"success": status == "completed", "content": tool_content(update)}
            if status == "failed":
                result["error"] = {"message": str(raw_out.get("message") or "failed")[:2000]}
            self._emit(one, {"type": "chat/toolCallComplete", "turnId": call["turn"], "toolCallId": ident, "result": result}, call["chat"])
            if ident in one.subs:
                self._end_sub(one, one.subs[ident], "complete" if status == "completed" else "error", tool_content(update))
        elif update.get("content") and status not in ("completed", "failed") and call.get("ready"):
            self._emit(one, {"type": "chat/toolCallContentChanged", "turnId": call["turn"], "toolCallId": ident, "content": tool_content(update)}, call["chat"])

    # --- subagents ------------------------------------------------------------------------------------------------------

    def _sub_owner(self, channel: str) -> Optional[Session]:
        for one in self.sessions.values():
            if any(sub["chat"] == channel for sub in one.subs.values()):
                return one
        return None

    def _sub_state(self, one: Session, channel: str) -> Dict[str, Any]:
        sub = next((item for item in one.subs.values() if item["chat"] == channel), None)
        return sub["state"] if sub else {}

    def _start_sub(self, one: Session, call: str, chat: str, agent_type: str, title: str, prompt: str) -> None:
        turn = str(uuid.uuid4())
        state = {"status": ahp.IN_PROGRESS, "title": title, "modifiedAt": ahp.utc_stamp(), "turns": [], "activeTurn": None, "queuedMessages": []}
        ahp.reduce_chat(state, {"type": "chat/turnStarted", "turnId": turn, "startedAt": ahp.utc_stamp(), "message": {"text": prompt[:4000]}})
        one.subs[call] = {"chat": chat, "turn": turn, "state": state, "agent": "", "type": agent_type, "ended": False}
        summary = {"resource": chat, "provider": ahp.LOCAL_PROVIDER, "title": title[:120], "status": ahp.IN_PROGRESS, "origin": {"kind": "tool", "chat": one.chat, "toolCallId": call}}
        self._emit(one, {"type": "session/chatAdded", "summary": summary}, one.resource)

    def _end_sub(self, one: Session, sub: Dict[str, Any], how: str, content: Optional[List[Dict[str, Any]]] = None) -> None:
        if sub.get("ended"):
            return
        sub["ended"] = True
        text = "\n".join(item.get("text", "") for item in content or [] if isinstance(item, dict))
        if text and not sub.get("said"):  # its own words are already in its chat
            self._emit(one, {"type": "chat/responsePart", "turnId": sub["turn"], "part": {"kind": "markdown", "id": str(uuid.uuid4()), "content": text[:20000]}}, sub["chat"])
        self._emit(one, {"type": {"complete": "chat/turnComplete", "cancelled": "chat/turnCancelled"}.get(how, "chat/error"), "turnId": sub["turn"], "duration": 0,
                         **({"part": {"kind": "error", "message": "failed"}} if how == "error" else {})}, sub["chat"])
        sub["state"]["status"] = ahp.IDLE
        self._emit(one, {"type": "session/chatUpdated", "chat": sub["chat"], "changes": {"status": ahp.IDLE}}, one.resource)

    # --- requests of Copilot CLI ----------------------------------------------------------------------------------------

    def _permission(self, message: Dict[str, Any]) -> None:
        params = message.get("params") or {}
        call = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
        ident = str(call.get("toolCallId") or "")
        options = [item for item in params.get("options") or [] if isinstance(item, dict)]
        allow = next((str(item.get("optionId")) for item in options if item.get("kind") == "allow_once"), "")
        deny = next((str(item.get("optionId")) for item in options if item.get("kind") == "reject_once"), "")
        with self.lock:
            one = self.by_sid.get(str(params.get("sessionId") or ""))
        raw = call.get("rawInput") if isinstance(call.get("rawInput"), dict) else {}
        if ident.startswith(EXTENSION_LAUNCH) and raw.get("extensionName") == HARNESS_EXTENSION and allow and acp.EXTENSION_FLAG in self.argv:
            # the harness extension itself, and the command the board started carries the flag that approves it: Copilot CLI asks all the same in some sessions. Allowed once, never
            # always, never shown. A command without the flag (a switch was taken out) gets no such answer: the request is refused below and the chat counts as unguarded
            with self.lock:
                self.ext_allowed += 1
            self.agent.respond(message["id"], {"outcome": {"outcome": "selected", "optionId": allow}})
            return
        if ident.startswith(EXTENSION_LAUNCH) or one is None or not allow or not deny:
            # any other extension that asks to launch: refused, never shown, never allowed by the board. A chat it was refused in counts as unguarded
            with self.lock:
                if ident.startswith(EXTENSION_LAUNCH):
                    self.ext_refused += 1
                    if one is not None:
                        one.unguarded = True
            self.agent.respond(message["id"], {"outcome": {"outcome": "selected", "optionId": deny}} if deny else {"outcome": {"outcome": "cancelled"}})
            return
        if unattended.state(self.root, one.sid):  # nobody at the screen: the person's no, at once, and no card
            self.agent.respond(message["id"], {"outcome": {"outcome": "selected", "optionId": deny}})
            try:
                unattended.refused(self.root, one.sid, {"tool": str(call.get("kind") or ""), "what": str(raw.get("command") or call.get("title") or ""), "why": messages.text("unattended.why.approval")})
            except Exception:  # noqa: BLE001 - refused all the same
                pass
            return
        with self.lock:
            known = one.calls.get(ident)
            if known is None:
                self._tool_call(one, dict(call, status=None))
                known = one.calls.get(ident)
            if known is None:
                self.agent.respond(message["id"], {"outcome": {"outcome": "selected", "optionId": deny}})
                return
            raw = call.get("rawInput") if isinstance(call.get("rawInput"), dict) else known.get("input") or {}
            title = str(call.get("title") or "")
            ready = {"type": "chat/toolCallReady", "turnId": known["turn"], "toolCallId": ident, "toolInput": json.dumps(raw, ensure_ascii=False), "confirmationTitle": title,
                     "invocationMessage": title, "options": [{"id": allow, "kind": "allow", "label": "Allow"}, {"id": deny, "kind": "deny", "label": "Deny"}]}
            known["ready"] = True
            self._emit(one, ready, known["chat"])
            key = "perm-" + str(message["id"])
            tool = {"toolCallId": ident, "toolName": TOOL_NAMES.get(str(call.get("kind") or ""), str(call.get("kind") or "tool")), "status": "pending-confirmation",
                    "confirmationTitle": title, "intention": title, "toolInput": ready["toolInput"], "options": ready["options"]}
            sub = next((item for item in one.subs.values() if item["chat"] == known["chat"]), None)
            item = {"id": key, "kind": "toolConfirmation", "chat": known["chat"], "turnId": known["turn"], "toolCall": tool, **({"agent": sub["type"]} if sub else {})}
            one.waiting[key] = {"kind": "confirm", "rpc": message["id"], "call": ident, "allow": allow, "deny": deny, "chat": known["chat"]}
            self._emit(one, {"type": "session/inputNeededSet", "request": item}, one.resource)
            self._status(one, ahp.IN_PROGRESS | ahp.INPUT_NEEDED)

    def _form(self, message: Dict[str, Any]) -> None:
        params = message.get("params") or {}
        with self.lock:
            one = self.by_sid.get(str(params.get("sessionId") or ""))
            if one is None or params.get("mode", "form") != "form" or unattended.state(self.root, one.sid):  # an unattended session: nobody answers a question
                self.agent.respond(message["id"], {"action": "decline"})
                return
            questions = questions_of(params.get("requestedSchema"))
            channel, turn = one.chat, self._turn_for(one)
            ident = str(params.get("toolCallId") or "")
            if ident and ident in one.calls:
                channel, turn = one.calls[ident]["chat"], one.calls[ident]["turn"]
            request = {"id": "form-" + str(message["id"]), "message": str(params.get("message") or "")[:8000], "questions": questions}
            self._emit(one, {"type": "chat/inputRequested", "turnId": turn, "request": request}, channel)
            key = "ask-" + str(message["id"])
            one.waiting[key] = {"kind": "form", "rpc": message["id"], "request": request["id"], "questions": questions, "chat": channel, "turn": turn}
            self._emit(one, {"type": "session/inputNeededSet", "request": {"id": key, "kind": "chatInput", "chat": channel, "turnId": turn, "request": request}}, one.resource)
            self._status(one, ahp.IN_PROGRESS | ahp.INPUT_NEEDED)

    # --- usage --------------------------------------------------------------------------------------------------------

    def _usage(self, base: Dict[str, Any], one: Session) -> Dict[str, Any]:
        usage = dict(base)
        meta: Dict[str, Any] = {"vscode.modelCall": {"sdkSessionId": one.sid}}
        active = one.state.get("activeTurn") if isinstance(one.state.get("activeTurn"), dict) else {}
        if one.spent is not None and one.spent[0] == str(active.get("id") or "") and one.spent[1].calls:
            meta["harness.cost"] = one.spent[1].out()  # 1.10: what the turn cost so far on the API key, estimated (`byokcost`); the last usage of a turn holds the whole turn
        if one.used is not None:
            meta["contextAttribution"] = {"totalTokens": one.used, "compactions": one.compactions, **({"maxTokens": one.size} if one.size else {})}
        usage["_meta"] = meta
        return usage

    def _read_usage(self, one: Session) -> None:
        """Under the lock: the model calls Copilot CLI recorded since the last look (`session.usage_record` of the session's `events.jsonl`), one `chat/usage` each."""
        active = self._active(one)
        if active is None:
            return
        path = self.home / "session-state" / one.sid / "events.jsonl"
        try:
            with open(path, "rb") as handle:
                handle.seek(one.events_at)
                data = handle.read(8 * 1024 * 1024)
        except OSError:
            return
        end = data.rfind(b"\n")
        if end < 0:
            return
        one.events_at += end + 1
        for raw in data[:end].split(b"\n"):
            if b'"session.usage_record"' not in raw:
                continue
            try:
                record = json.loads(raw.decode("utf-8", "replace"))
                usage = record["data"]["usage"]
            except (ValueError, KeyError, TypeError):
                continue
            if not isinstance(usage, dict):
                continue
            turn = str(active.get("id") or "")
            if one.spent is None or one.spent[0] != turn:
                one.spent = (turn, byokcost.Tally())
            one.spent[1].add(usage, self._prices())
            model = str(usage.get("model") or "")
            if one.model and is_byok(one.model) and one.model.endswith("/" + model):
                model = one.model
            base = {"inputTokens": usage.get("inputTokens"), "outputTokens": usage.get("outputTokens"), "cacheReadTokens": usage.get("cacheReadTokens"),
                    "cacheWriteTokens": usage.get("cacheWriteTokens"), "model": model}
            made = self._usage({key: value for key, value in base.items() if value is not None}, one)
            made["_meta"]["harness.cli"] = {"cost": usage.get("cost"), "credits": usage.get("aiCreditsStatus"), "initiator": usage.get("initiator"), "byok": is_byok(model)}
            self._emit(one, {"type": "chat/usage", "turnId": str(active.get("id") or ""), "usage": made})

    def _prices(self) -> Dict[str, Any]:
        """The price table (`byokcost.table`), looked at again once a minute."""
        now = time.monotonic()
        kept = getattr(self, "_price_table", None)
        if kept is None or now - kept[0] > 60:
            kept = (now, byokcost.table(self.root))
            self._price_table = kept
        return kept[1]

    def skip_events(self, one: Session) -> None:
        """A chat found or loaded: what its `events.jsonl` holds now is history, not this turn's."""
        try:
            one.events_at = (self.home / "session-state" / one.sid / "events.jsonl").stat().st_size
        except OSError:
            one.events_at = 0
