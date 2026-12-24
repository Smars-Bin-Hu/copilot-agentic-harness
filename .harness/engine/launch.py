#!/usr/bin/env python3
"""The one file the Copilot extension starts as `python -S` when the board's judging service does not answer (1.7.38, C13 FR2 4; before stage 2 of the hook extension a command hook file started it for every call) (not `-I`: its `-E` turns off the system Python's bytecode cache on macOS and ignores PYTHONUTF8). Standard library only, small on purpose (a test keeps it under 80 lines).
It loads `hookdeadline.py` first (hook concurrency: answers before Copilot stops waiting), asks the judging service in the board (`hookclient.py`: its answer counts only when it is signed), and with no answer, for any reason, loads `hook.py` and runs it here (`HARNESS_HOOK_ORIGIN` says why).
When `hook.py` or `hookdeadline.py` cannot be loaded, it answers in their place the way `hook.py` answers when the engine cannot decide: a command, a file change and any tool it does not know are refused, with the file and the fault; reads, asking the user and subagents stay; a prompt or a session start gets the words as context."""
import time

BEGAN = time.time()  # (1.8.59) the first line that runs here: the record of the call measures what came before it (`pre`) and after it (`ask`, `load`)
import importlib.util, io, json, os, sys, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
SAFE = frozenset(("read_file list_dir grep_search file_search semantic_search Read Grep Glob search_code_subagent WebFetch skill tool_search_tool task_complete AskUserQuestion ask_user Agent runSubagent "
                  "read_bash read_powershell list_bash list_powershell report_intent").split())  # tests keep this list the same as `SAFE_TOOLS` of hook.py
WORDS = ("The harness hook cannot start, so nothing that runs a command or changes a file is allowed until it is repaired: %s\nYou may still read. Tell the user what is wrong, and do not try to repair it or to go round it. "
         "The user puts the file back from the copy or the zip the harness came from, and checks it with `harness doctor`.")

def where(error):
    name, line = getattr(error, "filename", None), getattr(error, "lineno", None)
    frames = [] if name else [f for f in traceback.extract_tb(error.__traceback__) if HERE in str(f.filename)]
    name, line = (frames[-1].filename, frames[-1].lineno) if frames else (name, line) if name else ("", None)
    name = os.path.relpath(str(name), HERE).replace(os.sep, "/") if name else ""
    return "%s%s: %s: %s" % (name, ":%s" % line if line else "", type(error).__name__, " ".join(str(getattr(error, "msg", None) or error).split()))[:300]

def answer(raw, why):
    try:
        data = json.loads(raw.decode("utf-8-sig", errors="replace"))
        data = data if isinstance(data, dict) else {}
        tool, given = data.get("tool_name", data.get("toolName")), data.get("tool_input", data.get("toolArgs"))
        event = data.get("hook_event_name") or data.get("hookEventName") or ("PreToolUse" if tool is not None and not ("toolResult" in data or "tool_result" in data) else "")
        try: given = json.loads(given) if isinstance(given, str) else given
        except ValueError: pass
        if event == "PreToolUse":
            sid, root = str(data.get("session_id") or data.get("sessionId") or ""), os.environ.get("HARNESS_ROOT") or os.path.dirname(os.path.dirname(HERE))  # a marked session (`hook.unattended_marked`: nobody at the screen) passes nothing
            safe = not (sid.replace("-", "").replace("_", "").isalnum() and len(sid) <= 80 and os.path.exists(os.path.join(root, ".harness", "runtime", "unattended", sid + ".json"))) and tool in SAFE and not (isinstance(given, dict) and isinstance(given.get("command"), str))
            return {} if safe else {"permissionDecision": "deny", "permissionDecisionReason": WORDS % why}
        if event in ("UserPromptSubmit", "SessionStart"):
            return {"additionalContext": WORDS % why}
    except BaseException:  # noqa: BLE001 - a call that cannot be read as a tool call is not one
        pass
    return {}

def load(name):  # a file of this folder as a module; what it raises is the caller's
    spec = importlib.util.spec_from_file_location("harness_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    return spec.loader.exec_module(module) or module

def service(raw, info=None, due=None):  # (the output, "") of the board's judging service, or (None, why); a hookclient.py that cannot be loaded is a service that does not answer. `info` gets the nonce of the question, when one was made
    try:
        return load("hookclient").ask(raw.decode("utf-8-sig", errors="replace"), os.path.abspath(os.environ.get("HARNESS_ROOT") or os.path.dirname(os.path.dirname(HERE))), began=BEGAN, sink=info, due=due)
    except BaseException as error:  # noqa: BLE001
        return None, "client:" + type(error).__name__

def judge(raw, guard, asking, info):  # the output of `hook.main` (or of `answer`) as text: while it runs, `sys.stdout` is a buffer, so that only `say` writes to the output
    guard.times(BEGAN, (time.monotonic() - asking) * 1000, info)
    kept, sys.stdout = sys.stdout, io.StringIO()
    try:
        hook = load("hook")
        sys.stdin = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8")
        hook.main()
        return sys.stdout.getvalue()
    except BaseException as error:  # noqa: BLE001 - including SystemExit from a file that was changed
        return json.dumps(answer(raw, where(error)))
    finally:
        sys.stdout = kept

def main():
    raw = sys.stdin.buffer.read()
    try: guard = load("hookdeadline")
    except BaseException as error:  # noqa: BLE001 - a hook that cannot start is not judged with no limit: it refuses as it does when hook.py cannot be loaded
        sys.stdout.write(json.dumps(answer(raw, where(error))) + "\n")
        return 0
    if guard.arm(raw, BEGAN): return 0
    info, asking = {}, time.monotonic()
    output, why = service(raw, info, guard.CALL.get("due"))
    if not isinstance(output, dict): os.environ["HARNESS_HOOK_ORIGIN"] = "local:" + str(why or "none")
    guard.finish(json.dumps(output) if isinstance(output, dict) else judge(raw, guard, asking, info))
    return 0

if __name__ == "__main__":
    sys.exit(main())
