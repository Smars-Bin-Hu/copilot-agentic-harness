"""The board's judging service for hook calls (hook speed, 1.8.58).

Starting Python and loading the engine takes a hook process 4 to 8 seconds on a work computer, and the board, which is always open, has the engine loaded. So the board listens on a port of its own (127.0.0.1 only,
not the board's page: no pairing, no cookie) and a hook process asks it to judge the call (`hookclient.py`, started by `launch.py`). The judgment is `hook.answer`, the same function the hook process runs, so there is one
judgment and it is not copied. The protocol is in `hookclient.py`.

A request that is signed and well formed is answered at once with a signed `queued` line (the hook process then knows the board is alive and has the call, and waits for its turn: far longer than it waits for a first
sign of life); the `start` line comes when the window of its session is free. `deadline` of the request is the last moment to begin, `due` (version 3) is when the hook process answers by itself: a call that cannot be finished
before `due` (the time left is under MARGIN plus what a judgment usually takes: the median of the last 9, at most TOOK_CAP) is refused as `late` and not begun. The hook process does not judge a call again after `start` unless the connection ends. A request of version 2
(a hook process of the older protocol: no `due`, and it would take `queued` for something it does not know and judge the call itself) is refused as `request` before anything else is said, so that it cannot be judged here as well.

The service only ever makes the answer quicker. It refuses (`{"ok": false, "why": ...}`, and the hook process judges the call itself) whenever it is not sure its answer would be the one a hook process would give:
the request is not signed with the key of this board, it came too late (or the hook process has already gone: a call is never judged twice), the engine files are not the ones this process loaded (an upgrade without a
restart, a file edited), the temp folder or the Python of the hook process is not ours (the session locks and the text rules would not be the same), or `core.procenv` (the environment and folder of the asking
process for the judgment) is not there.

(hook concurrency) The calls of one session are judged one at a time (in no promised order: a batch of parallel calls has none), and the calls of different sessions are judged side by side (a thread each: every connection has its own). One judging
lock for the whole board meant that with ten agent sessions at once one slow judgment, or a burst, made the calls of all the others wait, and a call that waited 30 s ended at 80 to 100 s in the hook process. It is safe
because everything the judgment keeps in files was already written for concurrent judgments (before the service every hook call was a process of its own: `core.state.state_lock` has its own handle for each
acquisition, `atomic_write` its own temporary file), the environment, folder and language of the asking process are per thread (`core.procenv`), and the engine's memory is safe for threads. The window of a session is
for order and fairness inside the service; what keeps two judgments of one session apart is still the session's file lock (`core.state.session`), so a payload whose session the judgment reads differently is safe too.

A program that connects first has to prove nothing and is given nothing: the hello (a small line, read for 2 seconds at most) is answered with a signature of the client's nonce, so the hook process knows it is talking to
the board before it sends its environment; only then is the request read. At most `SLOTS` connections are served at once (they mostly wait for their window); the others are closed at once (the hook process judges for itself).

The file `.harness/runtime/hookserve.json` holds the port, the pid of this board, when that process was created (`born`: a pid used again by another process is not the board), and the key; it is written when the
service starts (mode 0600) and removed when it stops. Nothing here may stop the board: every failure of a request is an answer of `ok: false`, or a closed connection (the hook process then judges the call itself)."""

from __future__ import annotations

import collections
import hashlib
import hmac
import json
import os
import re
import secrets
import select
import socket
import socketserver
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from core import agenthost, meter, pace, state, treewatch
from core.paths import runtime_dir, utc_now

FILE = "hookserve.json"
PRESENCE_FILE = "presence.json"  # (extension) the table of `present`, for `harness doctor`
LOG = "hookserve.jsonl"  # (1.8.59) one line for each call the service read and did not judge, in the logs folder: its nonce is the `asked` of the record the hook process wrote when it judged the call itself
LOG_LIMIT = 1024 * 1024  # bytes: past this the file is renamed `hookserve.jsonl.1` (over the old one) and a new one begins
LIMIT = 8 * 1024 * 1024  # bytes of a request: a payload with a long file in it
READ_SECONDS = 10.0  # a client that sent no whole request line in this time is dropped (a thread must not wait for ever)
HELLO_LIMIT = 1024  # bytes of the hello line
HELLO_SECONDS = 15.0  # the hello is a few bytes: a client that takes longer is not a hook process (the person, 2026-12-25: 2 s)
SLOTS = 64  # connections served at once: a call waits for its turn up to half a minute, so many wait together (they cost a thread each and nothing else)
REFUSED_WHY = ("request", "key", "stale", "tmp", "python", "procenv", "closed", "error")  # the reasons the meter names; any other is `other`
TOOK_CAP = 30.0  # seconds: what a judgment is thought to take never counts for more (one stuck judgment must not make the service refuse every call)
MARGIN = 0.3  # seconds that must be left before the deadline of the request when the start line is sent: a call that the hook process is about to give up on is not begun
NONCE = re.compile(r"[0-9a-f]{32}\Z")
WAIT = 15.0  # seconds a hook process waits for the queued line (the service is alive and has the call; the person, 2026-12-25: 3 s), before the pace factor, never over hookclient.MOST; the start line is waited for far longer (hookclient.QUEUE)
PRESENT_TIMEOUT = 30.0  # seconds without a valid beat from a Copilot extension before its connection counts as gone (`timeout`); a module constant so a test can lower it. (the person, 2026-12-17) 5 s left a slow work computer no room; an extension that ends or breaks closes its socket and counts as gone at once (`end`, `error`)
PRESENT_LIMIT = 1024  # bytes of a beat line
SKIP_DIRS = frozenset(["__pycache__", ".pytest_cache", ".git"])
SKIP_SUFFIXES = (".pyc", ".pyo", ".lock", ".tmp")
Stamp = Dict[str, Tuple[int, int]]


ASKED_KEEP = 500  # (extension) tool call ids answered with `ask` that the service remembers for the board's guard

def presence_file(root: Path) -> Path:
    return runtime_dir(root) / PRESENCE_FILE


def file_of(root: Path) -> Path:
    return runtime_dir(root) / FILE


def same(one: str, other: str) -> bool:
    try:
        return hmac.compare_digest(one.encode("utf-8"), other.encode("utf-8"))
    except UnicodeError:
        return False


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def sign(key: str, *parts: str) -> str:
    return hmac.new(key.encode("utf-8"), "".join(parts).encode("utf-8"), hashlib.sha256).hexdigest()


def snapshot(root: Path, engine: Optional[Path] = None) -> Stamp:
    """`{path: (size, mtime in ns)}` of every file whose change makes the code in this process not the code on disk: the engine (`engine`, the folder the loaded `hook.py` is in), the hook configuration, the
    registry and the tool packs. The settings (`policies/`) are not in it: they are read again for every call (a change shows in the next answer). A file that cannot be looked at is left out."""
    root = Path(root)
    found: Stamp = {}

    def add(path: Path) -> None:
        try:
            info = path.stat()
            found[str(path)] = (info.st_size, info.st_mtime_ns)
        except OSError:
            pass

    for folder in (engine if engine is not None else root / ".harness" / "engine", root / ".github" / "hooks", root / ".harness" / "toolpacks"):
        for here, names, files in os.walk(folder):
            names[:] = [name for name in names if name not in SKIP_DIRS]
            for name in files:
                if not name.endswith(SKIP_SUFFIXES):
                    add(Path(here) / name)
    add(root / ".harness" / "registry.json")
    return found


def watch_spec(root: Path, engine: Optional[Path] = None) -> treewatch.Spec:
    """What `snapshot` looks at, for `core/treewatch.py`: the same folders, the same skips, the same names for the files."""
    root = Path(root)
    return treewatch.Spec(trees=tuple(str(folder) for folder in (engine if engine is not None else root / ".harness" / "engine", root / ".github" / "hooks", root / ".harness" / "toolpacks")),
                          files=(str(root / ".harness" / "registry.json"),), skip_dirs=SKIP_DIRS, skip_suffixes=SKIP_SUFFIXES, key=lambda path: str(Path(path)), require_file=False)


def write_file(path: Path, data: Dict[str, Any]) -> None:
    """Atomically, readable by this user only (the key is in it). On Windows the mode does not apply: the folder is the user's."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    descriptor = os.open(str(part), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(data))
    state.replace_retrying(str(part), str(path))  # Windows refuses it for a moment while a hook process has the file open


class Listener(socketserver.ThreadingTCPServer):
    allow_reuse_address = False  # never: a second program must not be able to take the port over (on Windows `SO_REUSEADDR` allows exactly that)
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.slots = threading.BoundedSemaphore(SLOTS)
        super().__init__(*args, **kwargs)

    def verify_request(self, request: Any, client_address: Any) -> bool:
        """A connection over the number served at once is closed at once (a flood must not hold a thread for each connection)."""
        return self.slots.acquire(blocking=False)

    def process_request(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()  # the thread that would have given the place back did not start
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows: nobody else may bind this port while we hold it
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A client that went away is not an error to print."""


class Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.server.service.serve_one(self.request)  # type: ignore[attr-defined]


def takes_kind(callback: Callable[..., Any]) -> bool:
    """True when `callback` is a function or method that can be called with a session and a kind (two positional arguments, or `*args`). Anything else (a builtin, a mock) gets the session only."""
    try:
        function = getattr(callback, "__func__", callback)
        code = getattr(function, "__code__", None)
        if code is None:
            return False
        if code.co_flags & 0x04:  # *args
            return True
        return code.co_argcount - (1 if hasattr(callback, "__self__") else 0) >= 2
    except BaseException:  # noqa: BLE001
        return False


def takes_facts(callback: Callable[..., Any]) -> bool:
    """True when `callback` is a function or method that names three positional arguments or more (the session, the kind and the facts of the call). `*args` and anything else is not asked for the facts: it gets what it got before."""
    try:
        function = getattr(callback, "__func__", callback)
        code = getattr(function, "__code__", None)
        if code is None:
            return False
        return code.co_argcount - (1 if hasattr(callback, "__self__") else 0) >= 3
    except BaseException:  # noqa: BLE001
        return False


class HookService:
    """`start()` makes the key and the file and begins to listen; `stop()` ends it. `engine` is the folder whose files are watched (default: the folder of the loaded `hook.py`; a test gives its own)."""

    def __init__(self, root: Path, engine: Optional[Path] = None) -> None:
        self.root = Path(root).resolve()  # as `hook.py` reads it from the environment (`_root()`): the records name the same folders either way
        self.engine = engine
        self.key = ""
        self.born = ""
        self.port = 0
        self.loaded: Stamp = {}
        self.tree: Optional[treewatch.Tree] = None  # the memory of what `snapshot` lists: a call that finds no folder changed does not list them again
        self.same_in = 0  # 1.9.2 (P3): the generation of `treewatch.rest_gen` in which the code on disk was found to be the code this process loaded: the next calls of that generation do not look again
        self.server: Optional[Listener] = None
        self.thread: Optional[threading.Thread] = None
        self.windows: Dict[str, List[Any]] = {}  # (hook concurrency) session key -> [lock, calls using it]: one entry for each session that has a call in the service right now, read and written under `counting` only
        self.filing = threading.Lock()  # `start()` and the pace measure write the one file (and its one `.part`): not both at once
        self.counting = threading.Lock()
        self.timing = threading.Lock()  # guards `times_taken`: judgments of different sessions end at the same time
        self.times_taken: Deque[float] = collections.deque(maxlen=9)  # seconds the last 9 judgments took (`serve` writes it and `not_worth_starting` reads it, both under `timing`)
        self.busy = 0  # connections being served: a test waits for it to be 0 before it counts the records
        self.hook: Any = None
        self.board_session: Callable[[str], bool] = lambda session_id: False  # (extension) whether a session was opened from the board; the board sets it (default: no session is)
        self.board_host = agenthost.board_mark(self.root)  # (extension) the mark the board's own host gives the extension processes it starts (`agenthost.BOARD_VAR`)
        self.presence: Dict[str, Dict[str, Any]] = {}  # (extension) session -> the record of its newest "present" connection, read and written under `present_lock` only
        self.present_lock = threading.Lock()
        self.present_filing = threading.Lock()  # the presence file is written by one thread at a time (taken after `present_lock` is released, never inside it)
        self.asked: "collections.OrderedDict[str, float]" = collections.OrderedDict()  # (extension) tool call id -> when the engine answered it with `ask`: Copilot then asks the person, and the board's guard must not take that for a call nobody judged. The newest ASKED_KEEP only, under `present_lock`
        self.ending = False  # set by `stop` before it closes the extensions' connections: their "gone" must not write the presence file again after `stop` removed it
        self.on_presence: Optional[Callable[[str, Dict[str, Any]], None]] = None  # (extension) the board sets it; called with the session id and its record (`present`'s shape) each time the record changes state. A mark only, never read by the judgment
        self.local = threading.local()  # the measures of the request this thread serves (`serve_one`, `serve`)
        self.on_judged: Optional[Callable[..., None]] = None  # 1.9.x: the board sets it; called with the session key (and, when it takes a second argument, the kind of the call) after a call was judged and its answer given (`serve_one`). A mark for the board's state hub only, never read by the judgment

    # --- life ---------------------------------------------------------------------------------

    def start(self) -> bool:
        """True when it listens. Never raises: a board that cannot run the service is still a board (the hook processes judge themselves)."""
        try:
            self.ending = False
            import hook  # the engine's own judgment (hook.py is in the folder of the engine, which is on the path of the board)
            import hookclient  # (here and not above: a file that cannot be loaded keeps the service from starting, not the board from starting)

            if getattr(hook, "ENGINE_FAULT", None) is not None:
                return False
            self.born = hookclient.born(os.getpid()) or ""
            if not self.born:
                raise RuntimeError("the system does not say when this process was created: a hook process could not tell this board from another one")
            self.hook = hook
            self.engine = self.engine if self.engine is not None else Path(hook.__file__).resolve().parent
            self.key = secrets.token_hex(32)
            self.loaded = snapshot(self.root, self.engine)
            treewatch.enable()  # from here this process remembers its walks (`integrity.py` too): the judgment of each call stats the files it knows and lists no folder when none changed
            self.tree = treewatch.Tree(watch_spec(self.root, self.engine))
            self.tree.files()
            server = Listener(("127.0.0.1", 0), Handler, bind_and_activate=False)
            try:
                server.server_bind()
                server.server_activate()
            except BaseException:
                server.server_close()
                raise
            server.service = self  # type: ignore[attr-defined]
            self.server = server
            self.port = server.server_address[1]
            self.write()
            self.thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, name="hook-serve", daemon=True)
            self.thread.start()
            return True
        except BaseException as error:  # noqa: BLE001
            print(f"hook service not started: {type(error).__name__}: {error}", file=sys.stderr, flush=True)
            self.stop()
            return False

    def write(self) -> None:
        """The file the hook processes read. Written again when the pace factor is measured (the time a hook process waits for the start line grows with it)."""
        with self.filing:
            write_file(file_of(self.root), {"v": 2, "port": self.port, "pid": os.getpid(), "born": self.born, "key": self.key, "started": utc_now(), "wait": round(WAIT * pace.factor(self.root), 1)})

    def stop(self) -> None:
        """Close, and remove the file when it is ours (a board that started after a crash may have written its own)."""
        with self.present_filing:  # a write under way ends first; no write begins after this
            self.ending = True
        server, self.server = self.server, None
        if server is not None:
            try:
                if self.thread is not None:  # `shutdown` waits for `serve_forever` to end: it must have begun
                    server.shutdown()
            except BaseException:  # noqa: BLE001
                pass
            try:
                server.server_close()
            except BaseException:  # noqa: BLE001
                pass
        with self.present_lock:
            socks = [record.get("sock") for record in self.presence.values() if record.get("state") == "connected"]
        for held in socks:
            try:
                held.shutdown(socket.SHUT_RDWR)
            except (OSError, AttributeError):
                pass
        with self.present_filing:
            for path in (file_of(self.root), presence_file(self.root)):
                try:
                    if json.loads(path.read_text(encoding="utf-8")).get("pid") == os.getpid():
                        path.unlink()
                except (OSError, ValueError, AttributeError):
                    pass

    # --- one request --------------------------------------------------------------------------

    def log_refusal(self, mark: Dict[str, Any]) -> None:
        """A call that was read and not judged leaves one line: when it asked (`nonce`), why not, and the stages that were reached (`t`, milliseconds). A log: it fails silently and never changes what the service answered."""
        try:
            if not mark.get("why") or not isinstance(mark.get("nonce"), str):
                return
            path = runtime_dir(self.root) / "logs" / LOG
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                if path.stat().st_size > LOG_LIMIT:
                    os.replace(str(path), str(path) + ".1")
            except OSError:
                pass
            row = {"at": utc_now(), "nonce": mark["nonce"], "why": str(mark["why"])[:60], "t": {key: round(max(0.0, value), 1) for key, value in (mark.get("t") or {}).items()}}
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
        except BaseException:  # noqa: BLE001
            pass

    def serve_one(self, sock: socket.socket) -> None:
        mark: Dict[str, Any] = {"t": {}}
        with self.counting:
            self.busy += 1
        try:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # a small line must not wait for the next one (Windows holds it for up to 200 ms)
            except OSError:
                pass
            self.local.judged = ""
            self.local.raw = ""
            self.local.output = None
            self.local.done = None
            self.local.mark = mark  # `serve` keeps what it measured here (its signature is the socket only)
            self.serve(sock)
            self.local.done = time.monotonic()  # the answer is given: `tell_judged` measures what is left until the board has the note
        except BaseException:  # noqa: BLE001 - nothing of a request may reach the board; the hook process judges the call itself
            pass
        finally:
            try:
                sock.close()
            except OSError:
                pass
            self.log_refusal(mark)  # the answer is given and the window is given back (`serve` has ended)
            self.tell_judged()
            with self.counting:
                self.busy -= 1

    def tell_judged(self) -> None:
        """1.9.x: after the answer is given (the socket is closed, the window is back), tell the board which session a judged call was, so its state hub looks at the task at once and not at its next watch. Only a call that got the start line
        counts (before it the hook process judges itself, and its effect is not there yet); no session, no call. A callback that takes a second argument also gets the kind of the call (`kind_of`: read, search, terminal ... or "" when it cannot be told),
        so the board can tell a read from a write; one that takes a third also gets the facts of the call (`facts_of`: the hook event and what the call was told), so the board can tell an urgent change from a routine one.
        Never raises and never waits: the callback is a mark in memory; the payload is read again here, after the answer, never on the judging path."""
        try:
            session = getattr(self.local, "judged", "")
            callback = self.on_judged
            if session and callback is not None:
                done = getattr(self.local, "done", None)
                if takes_kind(callback):
                    raw = getattr(self.local, "raw", "")
                    kind = self.kind_of(raw, self.hook)
                    if takes_facts(callback):
                        callback(session, kind, self.facts_of(raw, getattr(self.local, "output", None), self.hook))
                    else:
                        callback(session, kind)
                else:
                    callback(session)
                if done is not None:
                    meter.add("hookserve.tell", time.monotonic() - done)  # from the answer given to the note in the board's hub
        except BaseException:  # noqa: BLE001 - a note for the board must never reach the judging path
            pass

    @staticmethod
    def facts_of(raw: str, output: Any, hook: Any = None) -> Dict[str, Any]:
        """What the board needs to sort a judged call: `event` (the hook event: PreToolUse, Stop ...; "" when it cannot be told) and `outcome`: `denied` (the call was refused), `asked` (the person is asked), `blocked` (a Stop that was not allowed to end),
        `allowed` (the call goes on, with or without a word to the agent), or "" when the answer is not a dict. Read from the payload and the answer after both were given. Never raises."""
        facts: Dict[str, Any] = {"event": "", "outcome": ""}
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                if hook is not None and getattr(hook, "ENGINE_FAULT", None) is None:
                    facts["event"] = str(hook.adapters.detect(data).parse(data).event or "")
                else:
                    name = data.get("hook_event_name") or data.get("hookEventName")
                    facts["event"] = name if isinstance(name, str) else ""
        except BaseException:  # noqa: BLE001
            pass
        try:
            if isinstance(output, dict):
                decision = output.get("permissionDecision")
                facts["outcome"] = "denied" if decision == "deny" else "asked" if decision == "ask" else "blocked" if output.get("decision") == "block" else "allowed"
        except BaseException:  # noqa: BLE001
            pass
        return facts

    @staticmethod
    def kind_of(raw: str, hook: Any) -> str:
        """The kind of tool of a payload (`tool_kind` of the hook event: read, search, edit, create, terminal, mcp, web, skill, subagent, ask, meta, other), "" when it cannot be told. Never raises."""
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and hook is not None and getattr(hook, "ENGINE_FAULT", None) is None:
                return str(hook.adapters.detect(data).parse(data).tool_kind or "")
        except BaseException:  # noqa: BLE001
            pass
        return ""

    def say(self, sock: socket.socket, data: Dict[str, Any]) -> None:
        sock.sendall(json.dumps(data).encode("utf-8") + b"\n")

    def refuse(self, sock: socket.socket, why: str, mark: Optional[Dict[str, Any]] = None) -> None:
        if mark is not None:
            mark["why"] = why
        if mark is not None and meter.enabled():  # the meter counts a call that was read and not judged (a request that sent no whole line is no call and is not counted)
            reason = "late" if why == "late" else (why.split(":", 1)[0] if why.split(":", 1)[0] in REFUSED_WHY else "other")
            meter.add("hookserve.late" if reason == "late" else "hookserve.refused." + reason)
        try:
            self.say(sock, {"ok": False, "why": why})
        except OSError:
            pass

    def read(self, sock: socket.socket, buffer: list, limit: int, seconds: float) -> Tuple[Optional[Dict[str, Any]], bool]:
        """`(the next line as an object, True)`; `({}, True)` for a whole line that is not an object; `(None, False)` when no whole line of at most `limit` bytes came within `seconds` (the other side is not
        answered at all). `buffer` keeps what came after the line."""
        until = time.monotonic() + seconds
        while b"\n" not in buffer[0]:
            left = until - time.monotonic()
            if len(buffer[0]) > limit or left <= 0:
                return None, False
            sock.settimeout(left)
            try:
                chunk = sock.recv(min(65536, limit + 1))
            except OSError:  # a timeout too
                return None, False
            if not chunk:
                return None, False
            buffer[0] += chunk
        text, _, buffer[0] = buffer[0].partition(b"\n")
        if len(text) > limit:
            return None, False
        try:
            data = json.loads(text.decode("utf-8"))
        except ValueError:
            return {}, True
        return (data if isinstance(data, dict) else {}), True

    @staticmethod
    def session_key(raw: str) -> str:
        """The session the payload names (`session_id`, else `sessionId`), or "" for anything else: not JSON, not an object, no session. All calls with no session share the key "" (they are judged one at a time).
        Never raises."""
        return HookService.window_of(raw, None)[0]

    @staticmethod
    def window_of(raw: str, hook: Any) -> Tuple[str, bool]:
        """(hook concurrency) The session key of the payload (as `session_key`) and whether the call takes no window (`hook.takes_no_lock`: a tool call judged on a snapshot of the session state; a subagent call, a question to the person and the call after a write keep their window, as every other event does), from one reading of the payload. Never raises: a payload or a `hook` that cannot be read
        gives the key it would have had and a window."""
        key = ""
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                for name in ("session_id", "sessionId"):
                    value = data.get(name)
                    if isinstance(value, str) and value:
                        key = value
                        break
                try:
                    return key, hook is not None and hook.takes_no_lock(data)
                except BaseException:  # noqa: BLE001
                    pass
        except BaseException:  # noqa: BLE001
            pass
        return key, False

    def take_window(self, key: str) -> threading.Lock:
        """The lock of the session `key` (made when no call of it is in the service), counted as in use until `give_window`. This lock is for order and fairness inside the service: what keeps two judgments of one session
        apart is the session's file lock (`core.state.session`)."""
        with self.counting:
            entry = self.windows.get(key)
            if entry is None:
                entry = self.windows[key] = [threading.Lock(), 0]
            entry[1] += 1
            return entry[0]

    def give_window(self, key: str) -> None:
        """The call is done with the window (whether it had the lock or not): the entry goes when no call uses it, so the table never holds more than the connections served at once."""
        with self.counting:
            entry = self.windows.get(key)
            if entry is not None:
                entry[1] -= 1
                if entry[1] <= 0:
                    del self.windows[key]

    def serve(self, sock: socket.socket) -> None:
        """Judge one request. (hook concurrency) A call waits for the window of its session, except a tool call that is judged on a snapshot of the session state (`hook.takes_no_lock`): a batch of parallel calls of one session waited for each other here, and the session state is now merged
        under a short lock at the end of each judgment (`hook.judge_optimistic`), so they are judged at once."""
        mark = getattr(self.local, "mark", None)
        mark = mark if mark is not None else {"t": {}}
        began = time.monotonic()
        buffer = [b""]
        hello, whole = self.read(sock, buffer, HELLO_LIMIT, HELLO_SECONDS)  # nothing private is read before the other side has heard that this is the board
        if hello is None:
            return
        nonce = hello.get("nonce")
        if hello.get("v") != 2 or not isinstance(nonce, str) or not NONCE.match(nonce) or len(hello) != 2:
            return self.refuse(sock, "request")
        mark["nonce"] = nonce
        self.say(sock, {"hello": sign(self.key, nonce, "hello")})
        request, whole = self.read(sock, buffer, LIMIT, READ_SECONDS)
        if not request:
            return self.refuse(sock, "request", mark) if whole else None
        if "present" in request:
            return self.serve_present(sock, buffer, request, nonce, mark)
        sent = request.pop("mac", None)
        if not isinstance(sent, str) or request.get("nonce") != nonce or not same(sent, sign(self.key, nonce, hashlib.sha256(canonical(request).encode("utf-8")).hexdigest())):
            return self.refuse(sock, "key", mark)
        deadline, due = request.get("deadline"), request.get("due")
        raw, env, cwd = request.get("raw"), request.get("env"), request.get("cwd")
        if request.get("v") != 3 or not (isinstance(due, (int, float)) and not isinstance(due, bool)) or not isinstance(deadline, (int, float)) or not isinstance(raw, str) or not isinstance(cwd, str) or not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
            return self.refuse(sock, "request", mark)
        sock.settimeout(READ_SECONDS)  # what is written from here (a short line each) must not wait for ever either
        mark["t"]["recv"] = (time.monotonic() - began) * 1000
        self.say(sock, {"queued": True, "mac": sign(self.key, nonce, "queued")})  # the hook process may wait for the lock now
        queued = time.monotonic()
        key, at_once = self.window_of(raw, self.hook)
        window = None if at_once else self.take_window(key)
        had = False
        started = False
        try:
            if window is None:
                mark["t"]["queue"] = 0.0
            else:
                had = window.acquire(timeout=max(0.0, deadline - time.time()))
                mark["t"]["queue"] = (time.monotonic() - queued) * 1000
                if not had:
                    return self.refuse(sock, "late", mark)
            checking = time.monotonic()
            if time.time() > deadline:
                return self.refuse(sock, "late", mark)
            problem = self.differs(request)
            if problem:
                return self.refuse(sock, problem, mark)
            try:
                from core import messages, procenv
            except ImportError:
                return self.refuse(sock, "procenv", mark)  # the environment of the asking process cannot be given to the judgment: it judges itself
            problem = self.not_worth_starting(sock, deadline, due)  # the work above took time: the hook process may have given up, and it then judges the call itself; a call is not judged twice
            if problem:
                mark["t"]["check"] = (time.monotonic() - checking) * 1000
                return self.refuse(sock, problem, mark)
            mark["t"]["check"] = (time.monotonic() - checking) * 1000
            self.say(sock, {"start": True, "mac": sign(self.key, nonce, "start")})  # from here the call may leave state and a record: a failure ends the connection, and the hook process judges (`lost-after-start`)
            started = True
            self.local.judged = key  # 1.9.x: `serve_one` tells the board after the answer
            self.local.raw = raw  # ... and of what kind the call was (`tell_judged`, read after the answer; the judgment never reads it)
            pid = request.get("pid")
            messages.reset()  # the language of this call is read again (it may be the environment of the asking process)
            judging = time.monotonic()
            with procenv.using(env, cwd):
                output = self.hook.answer(raw, self.root, origin="service", pid=pid if isinstance(pid, int) and not isinstance(pid, bool) else None, nonce=nonce, times=self.times(request, mark))
            self.local.output = output  # 1.9.x: what the call was told (`tell_judged`, after the answer: held, refused, asked, allowed); read after the answer, never on the judging path
            with self.timing:
                self.times_taken.append(time.monotonic() - judging)
            counting = meter.enabled()
            if counting:
                meter.add("hookserve.queue", mark["t"].get("queue", 0.0) / 1000.0)  # the window wait, the judgment and the whole call of a judged call
                meter.add("hookserve.judge", time.monotonic() - judging)
            if not isinstance(output, dict):
                return
            board = self.is_board(raw, env)
            if output.get("permissionDecision") == "ask" or output.get("harnessLeave") is True:  # (1.9.43) a call left to Copilot: a confirmation Copilot shows for it is for the person too
                self.note_asked(raw)
            self.say(sock, {"ok": True, "output": output, "mac": sign(self.key, nonce, canonical(output)), "board": board, "bmac": sign(self.key, nonce, "board:1" if board else "board:0")})
            if counting:
                meter.add("hookserve.call", time.monotonic() - began)
        except OSError:
            return
        except BaseException as error:  # noqa: BLE001 - before the start line: the hook process judges; after it (`hook.answer` never raises) the connection just ends
            if not started:
                self.refuse(sock, "error:" + type(error).__name__, mark)
        finally:
            if had:
                window.release()
            if window is not None:
                self.give_window(key)

    def is_board(self, raw: str, env: Any = None) -> bool:
        """(extension) Whether the call belongs to a session opened from the board: the asking extension process carries the mark of the board's own host (`env`, the environment it sent), or
        `board_session` knows the payload's `session_id` (or, for a subagent call, its `parent_agent_id`). Anything but a plain True, and any error, is False."""
        try:
            if isinstance(env, dict) and self.board_host and any(isinstance(key, str) and key.upper() == agenthost.BOARD_VAR and value == self.board_host for key, value in env.items()):
                return True
            data = json.loads(raw)
            if not isinstance(data, dict):
                return False
            for name in ("session_id", "parent_agent_id"):
                value = data.get(name)
                if isinstance(value, str) and value and self.board_session(value) is True:
                    return True
        except BaseException:  # noqa: BLE001
            pass
        return False

    def is_board_session(self, session_id: str) -> bool:
        """`board_session`, as a plain bool that never raises."""
        try:
            return self.board_session(session_id) is True
        except BaseException:  # noqa: BLE001
            return False

    def present(self, session_id: str) -> Dict[str, Any]:
        """(extension) `{"state": "connected"|"gone"|"never", "since": epoch, "pid": int, "why": "end"|"error"|"timeout"|"bad"}` (`since` `pid` for the first two, `why` for gone only) of the newest extension connection of the session."""
        with self.present_lock:
            record = self.presence.get(session_id) if isinstance(session_id, str) else None
            if record is None:
                return {"state": "never"}
            found = {key: record[key] for key in ("state", "since", "pid", "why") if key in record}
        return found

    def serve_present(self, sock: socket.socket, buffer: list, request: Dict[str, Any], nonce: str, mark: Dict[str, Any]) -> None:
        """(extension) The long connection of a Copilot extension process: a signed `present` line, answered with a signed ok, then a signed beat line each 2 seconds. No beat for PRESENT_TIMEOUT is `timeout`, a wrong signature or a malformed line is `bad`,
        the other side closing is `end`, a failure of the socket `error`. A newer connection for the same session replaces this one (this one is closed and says nothing more)."""
        sent = request.get("mac")
        info = request.get("present")
        pid = info.get("pid") if isinstance(info, dict) else None
        session = info.get("session") if isinstance(info, dict) else None
        node = info.get("node") if isinstance(info, dict) else None
        if (request.get("v") != 1 or set(request) != {"v", "present", "mac"} or not isinstance(sent, str) or not isinstance(session, str) or not session or not isinstance(node, str)
                or not isinstance(pid, int) or isinstance(pid, bool) or set(info) != {"session", "pid", "node"}
                or not same(sent, sign(self.key, nonce, canonical(info)))):
            return self.refuse(sock, "present", mark)
        record: Dict[str, Any] = {"state": "connected", "since": time.time(), "pid": pid, "sock": sock}
        with self.present_lock:
            old = self.presence.get(session)
            self.presence[session] = record
        if old is not None and old.get("state") == "connected":
            try:
                old.get("sock").shutdown(socket.SHUT_RDWR)  # wakes its thread, which sees that it is no longer the record of the session
            except (OSError, AttributeError):
                pass
        self.presence_changed(session)
        try:
            self.say(sock, {"ok": True, "mac": sign(self.key, nonce, "present")})
        except OSError:
            return self.end_present(session, record, "error")
        last = 0
        until = time.monotonic() + PRESENT_TIMEOUT
        try:
            while True:
                while b"\n" not in buffer[0]:
                    left = until - time.monotonic()
                    if left <= 0:
                        return self.end_present(session, record, "timeout")
                    if len(buffer[0]) > PRESENT_LIMIT:
                        return self.end_present(session, record, "bad")
                    sock.settimeout(left)
                    try:
                        chunk = sock.recv(4096)
                    except socket.timeout:
                        return self.end_present(session, record, "timeout")
                    except OSError:
                        return self.end_present(session, record, "error")
                    if not chunk:
                        return self.end_present(session, record, "end")
                    buffer[0] += chunk
                text, _, buffer[0] = buffer[0].partition(b"\n")
                try:
                    line = json.loads(text.decode("utf-8")) if len(text) <= PRESENT_LIMIT else None
                except ValueError:
                    line = None
                number = line.get("beat") if isinstance(line, dict) else None
                mac = line.get("mac") if isinstance(line, dict) else None
                if (not isinstance(number, int) or isinstance(number, bool) or number <= last or not isinstance(mac, str) or set(line) != {"beat", "mac"}
                        or not same(mac, sign(self.key, nonce, "beat:" + str(number)))):
                    return self.end_present(session, record, "bad")
                last = number
                until = time.monotonic() + PRESENT_TIMEOUT
        except BaseException:  # noqa: BLE001
            return self.end_present(session, record, "error")

    def end_present(self, session: str, record: Dict[str, Any], why: str) -> None:
        """The connection of `record` ended: it becomes gone, unless a newer connection has replaced it (then nothing changes). The socket is closed by `serve_one` when this returns."""
        with self.present_lock:
            current = self.presence.get(session) is record
            if current:
                record["state"] = "gone"
                record["since"] = time.time()
                record["why"] = why
            record.pop("sock", None)
        if current:
            self.presence_changed(session)

    def note_asked(self, raw: str) -> None:
        """(extension) Keep the tool call id of a call the engine answered with `ask` (the payload's `tool_use_id`, or `toolCallId`). A helper: never raises."""
        try:
            data = json.loads(raw)
            ident = data.get("tool_use_id") or data.get("toolCallId") if isinstance(data, dict) else None
            if not isinstance(ident, str) or not ident:
                return
            with self.present_lock:
                self.asked[ident] = time.time()
                self.asked.move_to_end(ident)
                while len(self.asked) > ASKED_KEEP:
                    self.asked.popitem(last=False)
        except BaseException:  # noqa: BLE001
            pass

    def was_asked(self, ident: str) -> bool:
        """(extension) Whether the engine answered this tool call with `ask`: then a confirmation Copilot shows for it is the gate's own question, for the person."""
        with self.present_lock:
            return str(ident) in self.asked

    def presence_changed(self, session: str) -> None:
        """(extension) A record changed state: write the presence file and tell the board. Both are helpers: neither can raise, and neither is called with `present_lock` held."""
        try:
            with self.present_filing:
                if not self.ending:  # a stopping service has removed its file, and it stays removed
                    with self.present_lock:
                        table = {key: {name: record[name] for name in ("state", "since", "pid", "why") if name in record} for key, record in self.presence.items()}
                    for key, row in table.items():  # outside `present_lock`: `board_session` takes the link's lock, which is taken before this one elsewhere
                        row["board"] = self.is_board_session(key)  # doctor warns only for these: the board holds the calls of its own chats alone (a Copilot CLI chat a person runs is not one, and its extension ends with each run)
                    state.atomic_write(presence_file(self.root), {"at": time.time(), "pid": os.getpid(), "sessions": table})
        except BaseException:  # noqa: BLE001
            pass
        callback = self.on_presence
        if callback is None:
            return
        try:
            callback(session, self.present(session))
        except BaseException:  # noqa: BLE001
            pass

    @property
    def took(self) -> float:
        """Seconds a judgment usually takes: the median of the last 9, at most TOOK_CAP (0 with no history). A call is not begun when less than this is left before its `due`."""
        with self.timing:
            found = sorted(list(self.times_taken))
        if not found:
            return 0.0
        middle = len(found) // 2
        value = found[middle] if len(found) % 2 else (found[middle - 1] + found[middle]) / 2
        return min(value, TOOK_CAP)

    @took.setter
    def took(self, seconds: float) -> None:
        """The history becomes this one value (a test sets it; `serve` appends to `times_taken`)."""
        with self.timing:
            self.times_taken.clear()
            self.times_taken.append(float(seconds))

    def times(self, request: Dict[str, Any], mark: Dict[str, Any]) -> Dict[str, Any]:
        """The stages measured here, and when the hook process began (`began` of the request), for the `t` of the record `hook.answer` writes. Never raises."""
        try:
            found = dict(mark.get("t") or {})
            began = request.get("began")
            if isinstance(began, (int, float)) and not isinstance(began, bool):
                found["began"] = began
            return found
        except BaseException:  # noqa: BLE001
            return {}

    def not_worth_starting(self, sock: socket.socket, deadline: float, due: Optional[float] = None) -> str:
        """"" when the call may begin; else why not. It does not when the time left before `deadline` is under MARGIN, when the time left before `due` (when the hook process answers by itself) is under MARGIN plus what a judgment usually
        takes (`took`), when the hook process has closed the connection (it gave up waiting), and on any doubt about either."""
        if time.time() + MARGIN > deadline or (due is not None and time.time() + MARGIN + self.took > due):
            return "late"
        try:
            ready, _, _ = select.select([sock], [], [], 0)
            if ready:  # the hook process has sent nothing since its request: what can be read is the end of the connection (or something that is not the protocol)
                return "closed"
        except (OSError, ValueError):
            return "closed"
        return ""

    def current(self) -> Stamp:
        """`snapshot` now: from the memory of the last walk when no folder or file in it changed, else by walking."""
        tree = self.tree
        got = tree.files() if tree is not None else None
        return got[0] if got is not None else snapshot(self.root, self.engine)

    def differs(self, request: Dict[str, Any]) -> str:
        """"" when this process would judge as a hook process of the asker would; else why not. 1.9.2 (P3): the code on disk is looked at once for each generation of the rest (the start, every 4 hours, a write of the harness itself),
        not for every call: ~350 stats a call were the largest cost of a working task. A "stale" answer is never rested (it is looked at again for the next call)."""
        gen = treewatch.rest_gen()
        if gen is None or self.same_in != gen:
            if self.current() != self.loaded:
                return "stale"
            self.same_in = gen if gen is not None else 0
        env = request.get("env") or {}
        for name in ("TMPDIR", "TEMP", "TMP"):  # where the session locks are made: the board and the hook process must find the same ones
            theirs, ours = env.get(name), os.environ.get(name)
            if (theirs is None) != (ours is None) or (theirs is not None and os.path.normcase(theirs) != os.path.normcase(ours)):
                return "tmp"
        if request.get("py") != [sys.version_info[0], sys.version_info[1]]:
            return "python"
        return ""
