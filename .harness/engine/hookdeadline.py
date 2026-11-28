"""The answer of the hook process before Copilot stops waiting for it (hook concurrency). Loaded by `launch.py` first, which asks it to `arm` before anything is asked or judged. Standard library only, no import of the engine: it must work when the engine does not.
Copilot waits `LIMIT` seconds (`timeoutSec` of `.github/hooks/harness.json`, a test keeps the two the same) and then runs the call without the harness. So a timer answers first, `MARGIN` seconds before the limit, counted from the `timestamp` of
the payload (believed only when it is at most LIMIT seconds old when the process begins; else counted from the start of the process): a refusal for a tool call ("busy, run it again"), the words as context for a prompt or a session start,
nothing for any other event, and one line in the log of the session. Only `say` writes to the output, once. A timer that cannot be started is a refusal too."""
import io
import json
import os
import sys
import threading
import time

BEGAN = time.time()  # set again by `arm`
STDOUT = sys.stdout  # `say` writes here: while `hook.main` runs, `sys.stdout` is a buffer
HERE = os.path.dirname(os.path.abspath(__file__))
LIMIT, MARGIN, START, RECORD = 600, 60, 30, 10  # seconds. No setting and no environment variable changes them: an agent can set one. START: what a hook process that cannot trust the `timestamp` assumes it lost before it started

SAID = []  # one entry once an answer is out
SPEAK = threading.Lock()
CALL = {}  # what the timer needs of the payload (`read`), and `due` (`arm`: epoch seconds, for `hookclient.ask`)
TOO_SLOW = ("The harness could not finish checking this call in time: this computer is busy, and %d of the %d seconds that Copilot gives a hook had passed. The call is refused only for that; nothing is wrong with it. Run it again as it was. "
            "If this keeps happening, tell the user that the harness hook is too slow on this computer; `harness doctor` shows it.")


def say(text):  # the one place that writes the answer: the first caller writes it, any other writes nothing. True for the first
    with SPEAK:
        if SAID:
            return False
        SAID.append(1)
        try:
            if text:
                STDOUT.write(text if text.endswith("\n") else text + "\n")
            STDOUT.flush()
        except BaseException:  # noqa: BLE001 - nothing to do about an output that is closed
            pass
        return True


def stamp_of(value):  # the `timestamp` of a payload as epoch seconds (a number of seconds or milliseconds, or ISO text; 3.9 does not read a trailing `Z`), or None
    try:
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return (value / 1000 if value > 1e11 else float(value)) if 0 < value < 1e18 else None  # (a nan is not)
        if isinstance(value, str) and 0 < len(value.strip()) < 64:
            from datetime import datetime, timezone

            text = value.strip()
            text = text[:-1] + "+00:00" if text[-1] in "Zz" else text
            when = datetime.fromisoformat(text)
            return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()
    except BaseException:  # noqa: BLE001
        pass
    return None


def read(raw):  # fills `CALL` and gives the moment the answer is due (epoch seconds), the first answer of the hook process
    try:
        data = json.loads(raw.decode("utf-8-sig", errors="replace"))
    except ValueError:
        data = None
    data = data if isinstance(data, dict) else {}  # a payload that is not an object is not a tool call: it is answered with nothing
    tool = data.get("tool_name", data.get("toolName"))
    event = data.get("hook_event_name") or data.get("hookEventName") or ("PreToolUse" if tool is not None and not ("toolResult" in data or "tool_result" in data) else "")
    session = data.get("session_id") or data.get("sessionId")
    CALL.update(event=event if isinstance(event, str) else "", tool=tool if isinstance(tool, str) else "", session=session if isinstance(session, str) else "")
    sent = stamp_of(data.get("timestamp"))
    if sent is not None and BEGAN - LIMIT <= sent <= BEGAN + 2:  # believed only when it is the start of a hook that Copilot may still wait for: a stamp from after this process began is a clock that is wrong, and one older than LIMIT is not the start of this hook (nobody waits so long)
        CALL["sent"] = sent
        return sent + LIMIT - MARGIN
    return BEGAN + LIMIT - MARGIN - START


def safe(value):  # `core.logs.safe_name`, a test keeps the two the same
    import re

    return re.sub(r"[^A-Za-z0-9._-]", "_", value).replace("..", "_").lstrip(".")[:120] or "unknown"


def record(why, output):  # one line in the log of the session, as `hook.refusal_record(raw, output, "engine")` and `core.logs.log_call` make it (the pages read `kind` engine as a refusal of the engine); no tool input: nothing here can hide a password
    try:
        from datetime import datetime, timezone

        if not CALL.get("session"):
            return
        now = time.time()
        row = {"at": datetime.now(timezone.utc).isoformat(), "surface": "vscode", "engine": "unknown", "event": CALL["event"], "session_id": CALL["session"], "tool_name": CALL["tool"], "agent_type": "", "from_subagent": False, "continuation": False,
               "modules": [], "decision": "deny" if output.get("permissionDecision") == "deny" else ("context" if output.get("additionalContext") else "none"), "kind": "engine", "via": "local", "why": why, "pid": os.getpid(), "ms": round((now - BEGAN) * 1000, 1)}
        if row["decision"] == "deny":
            row.update(judge="rule", by=[], reason=output["permissionDecisionReason"], target={"paths": [], "command": ""})
        if "sent" in CALL:
            row["t"] = {"pre": round(max(0.0, BEGAN - CALL["sent"]) * 1000, 1), "since": round((now - CALL["sent"]) * 1000, 1)}
        root = os.path.abspath(os.environ.get("HARNESS_ROOT") or os.path.dirname(os.path.dirname(HERE)))
        path = os.path.join(root, ".harness", "runtime", "logs", safe("vscode"), safe(CALL["session"]) + ".jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    except BaseException:  # noqa: BLE001 - a log is never a reason to change the answer
        pass


leave = os._exit


def expire(why):  # the answer that is due: the first to say counts; the line in the log comes after it and waits at most RECORD seconds; then the process ends, whatever the main thread is stuck on
    try:
        spent = max(0, int(time.time() - CALL.get("sent", BEGAN)))
        text = TOO_SLOW % (spent, LIMIT)
        event = CALL.get("event")
        output = {"permissionDecision": "deny", "permissionDecisionReason": text} if event == "PreToolUse" else ({"additionalContext": text} if event in ("UserPromptSubmit", "SessionStart") else {})
        if not say(json.dumps(output)):
            return
        writer = threading.Thread(target=record, args=(why, output), daemon=True)
        writer.start()
        writer.join(RECORD)
    except BaseException:  # noqa: BLE001
        pass
    leave(0)


def arm(raw, began):  # `began`: when the hook process began (`launch.py` measured it first). Starts the timer; True when the answer was already due and has been given (nothing else is to be done). A timer that cannot be started is a refusal: the call is not judged with no limit
    global BEGAN
    BEGAN = began
    try:
        due = read(raw)
    except BaseException:  # noqa: BLE001 - a payload that cannot be read: counted from the start of this process
        CALL.pop("sent", None)
        due = BEGAN + LIMIT - MARGIN - START
    CALL["due"] = due  # the client tells the service when this process answers by itself
    try:
        wait = due - time.time()
        if wait <= 0:
            expire("deadline-start")
            return True
        timer = threading.Timer(wait, expire, ("deadline",))
        timer.daemon = True
        timer.start()
    except BaseException:  # noqa: BLE001 - for example "can't start new thread" on a computer that is overloaded
        expire("deadline-arm")
        return True
    return False


def finish(text):  # the output of the judgment: said unless the timer said first; then the timer ends the process, and this waits for it
    if not say(text):
        time.sleep(RECORD + 5)


def times(began, spent, info):  # what the hook process measured before `hook.main`, for the record of the call (`HARNESS_HOOK_TIMES`, read by `hook.main`): a measure only, nothing of it changes an answer
    try:
        found = {"began": began, "ask": round(spent, 1), "loading": time.time()}
        if isinstance(info.get("nonce"), str):
            found["asked"] = info["nonce"]
        os.environ["HARNESS_HOOK_TIMES"] = json.dumps(found)
    except BaseException:  # noqa: BLE001
        pass
