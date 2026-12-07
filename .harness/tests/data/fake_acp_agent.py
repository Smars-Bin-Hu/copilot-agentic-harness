"""A stand-in for `copilot --acp` (1.10 tests): newline JSON-RPC on stdin/stdout. It answers from a script of turns the test writes to the file named by FAKE_ACP_SCRIPT.

The script (JSON): {"models": [...], "turns": {"<prompt text>": [step, ...]}}. A step is one of
  {"update": {...}}                       a `session/update` notification for the session of the prompt
  {"ask": "session/request_permission" | "elicitation/create", "params": {...}}   a request to the client; the turn waits for its answer,
                                          then says it as "answer:<json>" unless the step has "echo": false
  {"sleep": seconds}                      wait (a `session/cancel` ends the wait and the turn with `cancelled`)
  {"stop": "end_turn" | "cancelled" | ...} the answer of the prompt
Every message it gets is appended to FAKE_ACP_LOG (one JSON line), so a test can read what the client sent.
With COPILOT_HOME set it keeps each session as Copilot CLI does, in `session-state/<id>/` of that home (here one file, `fake.json`: the folder and the messages), so a session
outlives the process, is listed and loaded by a later one, replays its own messages, and is gone when its folder is (`-32002`, as measured).
`die` as a prompt ends the process at once.
"""

import json
import os
import sys
import threading
import time
import uuid

SCRIPT = json.load(open(os.environ["FAKE_ACP_SCRIPT"])) if os.environ.get("FAKE_ACP_SCRIPT") else {}
LOG = os.environ.get("FAKE_ACP_LOG")
out_lock = threading.Lock()
answers = {}
answered = threading.Condition()
cancelled = set()
counter = [1000]
usage = {"inputTokens": 0, "outputTokens": 0, "cachedReadTokens": 0, "cachedWriteTokens": 0}


def send(message):
    with out_lock:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()


def log(message):
    if LOG:
        with open(LOG, "a") as handle:
            handle.write(json.dumps(message) + "\n")


def ask(method, params):
    counter[0] += 1
    mine = counter[0]
    send({"jsonrpc": "2.0", "id": mine, "method": method, "params": params})
    with answered:
        while mine not in answers:
            answered.wait(0.1)
        return answers.pop(mine)


HOME = os.environ.get("COPILOT_HOME")


def kept_file(session):
    return os.path.join(HOME, "session-state", session, "fake.json") if HOME else ""


def kept(session):
    try:
        with open(kept_file(session)) as handle:
            return json.load(handle)
    except (OSError, ValueError, TypeError):
        return None


def keep(session, data):
    if HOME:
        os.makedirs(os.path.dirname(kept_file(session)), exist_ok=True)
        with open(kept_file(session), "w") as handle:
            json.dump(data, handle)


def kept_sessions():
    try:
        names = sorted(os.listdir(os.path.join(HOME, "session-state"))) if HOME else []
    except OSError:
        names = []
    return {name: kept(name) for name in names if kept(name)}


def said(session, text, answer):
    data = kept(session)
    if data is not None:
        data.setdefault("history", []).append([text, answer])
        keep(session, data)


def run_turn(ident, session, text):
    steps = (SCRIPT.get("turns") or {}).get(text, [{"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "ok"}}}, {"stop": "end_turn"}])
    words = "".join(step["update"]["content"].get("text", "") for step in steps if step.get("update", {}).get("sessionUpdate") == "agent_message_chunk")
    said(session, text, words)  # as Copilot CLI: the message is in the session's record from the start of the turn
    for step in steps:
        if session in cancelled:
            break
        if "update" in step:
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": session, "update": step["update"]}})
        elif "ask" in step:
            got = ask(step["ask"], dict(step.get("params") or {}, sessionId=session))
            if step.get("echo", True):
                send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": session, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "answer:" + json.dumps(got.get("result"))}}}})
        elif "sleep" in step:
            end = time.time() + step["sleep"]
            while time.time() < end and session not in cancelled:
                time.sleep(0.02)
        elif "stop" in step:
            break
    stop = "cancelled" if session in cancelled else next((step["stop"] for step in steps if "stop" in step), "end_turn")
    cancelled.discard(session)
    usage["inputTokens"] += 100
    usage["outputTokens"] += 10
    send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": stop, "usage": dict(usage)}})


def main():
    sessions = {}
    for raw in sys.stdin:
        try:
            message = json.loads(raw)
        except ValueError:
            continue
        log(message)
        method, params = message.get("method"), message.get("params") or {}
        if "method" not in message:
            with answered:
                answers[message.get("id")] = message
                answered.notify_all()
            continue
        ident = message.get("id")
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": ident, "result": {"protocolVersion": 1, "agentCapabilities": {"loadSession": True, "sessionCapabilities": {"close": {}, "list": {}}}, "agentInfo": {"name": "Copilot", "version": "1.0.121"}}})
        elif method == "session/new":
            session = str(uuid.uuid4())
            sessions[session] = {"cwd": params.get("cwd"), "title": None}
            keep(session, {"cwd": params.get("cwd"), "history": []})
            models = SCRIPT.get("models") or [{"modelId": "anthropic/claude-haiku-5-5", "name": "Claude Haiku 5.5 (API key)"}, {"modelId": "claude-sonnet-5.5", "name": "Claude Sonnet 5.5", "_meta": {"copilotUsage": "1x"}}]
            send({"jsonrpc": "2.0", "id": ident, "result": {"sessionId": session, "models": {"availableModels": models, "currentModelId": models[-1]["modelId"]},
                  "configOptions": [{"type": "select", "id": "reasoning_effort", "category": "thought_level", "currentValue": "medium", "options": [{"value": v, "name": v} for v in ("low", "medium", "high")]}]}})
        elif method == "session/load" and kept(params.get("sessionId")) is not None:
            data = kept(params["sessionId"])
            sessions[params["sessionId"]] = {"cwd": data.get("cwd"), "title": None}
            for text, answer in data.get("history") or []:
                for kind, words in (("user_message_chunk", text), ("agent_message_chunk", answer)):
                    if words:
                        send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": params["sessionId"], "update": {"sessionUpdate": kind, "content": {"type": "text", "text": words}}}})
            send({"jsonrpc": "2.0", "id": ident, "result": {}})
        elif method == "session/load":
            if params.get("sessionId") in sessions or params.get("sessionId") in (SCRIPT.get("loadable") or []):
                sessions.setdefault(params["sessionId"], {"cwd": params.get("cwd"), "title": None})
                for update in SCRIPT.get("replay") or []:
                    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": params["sessionId"], "update": update}})
                send({"jsonrpc": "2.0", "id": ident, "result": {}})
            else:
                send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32002, "message": "Resource not found: Session " + str(params.get("sessionId")) + " not found"}})
        elif method == "session/list":
            send({"jsonrpc": "2.0", "id": ident, "result": {"sessions": [{"sessionId": key, "cwd": value["cwd"], "title": value.get("title"), "updatedAt": "2026-12-06T10:00:00Z"} for key, value in dict(kept_sessions(), **sessions).items()
                                                                     if not HOME or kept(key) is not None]}})
        elif method in ("session/set_model", "session/set_config_option", "session/close"):
            if method == "session/set_config_option" and SCRIPT.get("no_effort"):
                send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32602, "message": "This model does not support reasoning_effort configuration."}})
            else:
                if method == "session/close":
                    sessions.pop(params.get("sessionId"), None)
                send({"jsonrpc": "2.0", "id": ident, "result": {}})
        elif method == "session/prompt":
            text = "".join(part.get("text", "") for part in params.get("prompt") or [] if isinstance(part, dict))
            if text == "die":
                os._exit(3)
            threading.Thread(target=run_turn, args=(ident, params.get("sessionId"), text), daemon=True).start()
        elif method == "session/cancel":
            cancelled.add(params.get("sessionId"))
        elif ident is not None:
            send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "method not found"}})


main()
