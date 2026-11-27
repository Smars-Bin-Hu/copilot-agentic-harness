"""Judgments that run at once in one process must not touch each other (1.8.60): the board's judging service judges the calls of different sessions side by side, in threads of one process.

Two judgments at once share memory (the modules of the engine, the caches of the board, the message table). The dangerous outcome is that data of one call reaches another: a wrong verdict, the text of one session in the
answer of another, a state file with the values of another session. An audit of the code found no such structure; this is the proof by running it, which is a matter of chance, so it pushes hard (many sessions, many calls, a thread
switch interval of 10 microseconds, several rounds) and it is shown able to catch a leak: the canary plants one on purpose and the same comparison must find it.

  1. The same calls of 8 sessions are judged one after another by `hook.answer` in this process (the reference, no service) and, on an identical copy of the root, all at once through the service, one thread for each
     session. For each session the answers, the state file, the rows of its log and its task folder must be the same, with only what cannot be the same masked (the masking of `test_hookequiv`: times, durations, process
     numbers, `via`, `why`, the nonce, random ids), and with the path of the root written as `<ROOT>`.
  2. The canary: `hook.process` is wrapped so that two judgments that run together sometimes judge each other's payload. The comparison of 1 must report differences, else it proves nothing.
  3. Two sessions on one task (a parent and a subagent session): the order is free, so only what must hold in any order is checked.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

from support import make_root, payload, post_tool, pre_tool, subagent_start, subagent_stop

import hook
import hookclient
import integrity
import test_hookequiv as equiv  # the masking of the one-judgment proof: `content` (what a file holds, masked), `differences`
from core import filecache, messages, procenv, tasks
from core import state as state_module
from core.state import state_lock, update_state
from core.logs import safe_name
from modules.task import hookserve, tasklife
from test_hookserve import needs_procenv

SESSIONS = 8  # K: sessions that run at once
ROUNDS = 5  # R: runs of the concurrent side, each on a fresh copy of the root and with a fresh service
NAMES = ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel")
TASKED = 4  # the first sessions each have a task of their own, bound to the session
SWITCH = 1e-5  # seconds: the interval at which the interpreter may switch threads
REFUSED_COMMANDS = ("rm -rf /", "rm -rf ~", "rm -rf .", "rm -rf /*")
EXTRA_MASK = {"mtime"}  # besides the masking of `test_hookequiv`: the modification time (nanoseconds) of a file that a rewind point of the task keeps
ALLOWED_COMMANDS = ("echo hello-{name}", "ls -la", "pwd", "git status")


class Call:
    """One hook call of a session: the payload, the language of the process that sends it, and what the agent's tool then does on disk (a file written), which the judgment sees on the next call."""

    def __init__(self, data: Dict[str, Any], language: str, effect: Optional[Tuple[str, str]] = None) -> None:
        self.data = data
        self.language = language
        self.effect = effect

    def label(self) -> str:
        return f"{self.data.get('hook_event_name') or 'SubagentStart'} {self.data.get('tool_name') or ''}".strip()


def calls_of(number: int, root: Path, tasked: bool) -> List[Call]:
    """The calls of session `number`, in order: 12 to 14 of them; the paths, commands, prompts and the language differ between sessions, so that a leak of one into another shows."""
    name, session = NAMES[number], "cc-" + NAMES[number]
    where = f"{tasks.TASKS_DIR}/job-{name}" if tasked else "."
    cwd = str(root)
    language = "en" if number % 2 == 0 else "zh"
    ok_command = ALLOWED_COMMANDS[number % len(ALLOWED_COMMANDS)].format(name=name)
    bad_command = REFUSED_COMMANDS[number % len(REFUSED_COMMANDS)]
    inside = f"{where}/notes-{name}.md"

    def pre(tool: str, **tool_input: Any) -> Dict[str, Any]:
        return dict(pre_tool(session, tool, tool_input), cwd=cwd)

    def prompt(text: str) -> Dict[str, Any]:
        return payload("UserPromptSubmit", session, prompt=text, cwd=cwd)

    calls = [
        Call(payload("SessionStart", session, source="new", cwd=cwd), language),
        Call(prompt(f"I am {name}: what is in the table orders_{number}? tell {name} the count"), language),
        Call(pre("Bash", command=ok_command), language),
        Call(pre("Bash", command=bad_command), language),
        Call(pre("Read", path=f"notes-{name}.txt"), language),
        Call(pre("Write", path=inside, file_text=f"notes of {name}\n"), language, (inside, f"notes of {name}\n")),
        Call(pre("Write", path=f"/tmp/outside-{name}.md", file_text="x"), language),
        Call(dict(post_tool(session, "Write", {"path": inside, "file_text": "x"}, f"wrote {inside}"), cwd=cwd), language),
        Call(pre("Agent", name="reviewer", agent_type="reviewer", prompt=f"check the work of {name}", description=f"check {name}"), language),
        Call(pre("Bash", command=f"{bad_command} --{name}"), language),
        Call(prompt(f"{name} again: thanks, one more look at orders_{number}"), language),
        Call(dict(payload("Stop", session, stop_hook_active=False), cwd=cwd), language),
    ]
    if number % 2 == 0:  # the subagent pair of the parent session
        calls[8:8] = [Call(dict(subagent_start(session, "reviewer"), cwd=cwd), language), Call(dict(subagent_stop(session, "reviewer", message=f"{name} checked"), cwd=cwd), language)]
    if number % 3 == 0:
        calls.insert(5, Call(pre("Read", path=f"{where}/more-{name}.txt"), language))
    if number % 4 == 2:  # a session whose process changes its language between calls
        for index, call in enumerate(calls):
            call.language = "zh" if index % 2 else "en"
    return calls


def new_root() -> Path:
    path = Path(tempfile.mkdtemp(prefix="hc-conc-")).resolve()
    return path


def initial_root(base: Path) -> Path:
    """The root before any call of the test: the first sessions have had a prompt and each has a task of its own, bound to it."""
    make_root(base)
    integrity.accept(base)
    for number in range(TASKED):
        session, name = "cc-" + NAMES[number], NAMES[number]
        judge(payload("UserPromptSubmit", session, prompt="start", cwd=str(base)), base, "zh")
        tasklife.new(base, f"job-{name}", "rca", "", session)
    return base


def judge(data: Dict[str, Any], root: Path, language: str) -> Dict[str, Any]:
    """`hook.answer` in this process as a hook process of the given language would run it."""
    with procenv.using(dict(os.environ, HARNESS_LANGUAGE=language), os.getcwd()):
        messages.reset()
        return hook.answer(json.dumps(data), root)


def copy_of(root: Path) -> Path:
    copy = new_root()
    shutil.rmtree(copy)
    shutil.copytree(root, copy, symlinks=True)
    integrity.accept(copy)
    return copy


def apply_effect(root: Path, call: Call) -> None:
    """What the agent's tool does after an allowed call: the file is written."""
    if call.effect is not None:
        path = root / call.effect[0]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(call.effect[1], encoding="utf-8")


# --- what is compared -----------------------------------------------------------------------------------------------------------------------------

def scrub(value: Any, root: Path) -> Any:
    """The value with the path of the root (as written and as the system resolves it) replaced by `<ROOT>`."""
    names = sorted({str(root), str(root.resolve()), root.as_posix()}, key=len, reverse=True)

    def one(item: Any) -> Any:
        if isinstance(item, str):
            for name in names:
                item = item.replace(name, "<ROOT>")
            return item
        if isinstance(item, dict):
            return {one(key): ("<masked>" if key in EXTRA_MASK else one(inner)) for key, inner in item.items()}
        if isinstance(item, list):
            return [one(inner) for inner in item]
        return item

    return one(value)


def kept(root: Path, path: Path) -> Any:
    return scrub(equiv.content(path, path.read_bytes(), path.relative_to(root)), root)


def collect(root: Path, number: int, tasked: bool, outputs: List[Any]) -> Dict[str, Any]:
    """What one session left: its answers, its state file, the rows of its log and (when it has one) every file of its task folder, masked as `test_hookequiv` masks them."""
    session = "cc-" + NAMES[number]
    runtime = root / ".harness" / "runtime"
    state, log = runtime / "state" / "vscode" / f"{safe_name(session)}.json", runtime / "logs" / "vscode" / f"{safe_name(session)}.jsonl"
    found: Dict[str, Any] = {"outputs": [scrub(equiv.norm(output), root) for output in outputs],
                             "state": kept(root, state) if state.exists() else None,
                             "log": kept(root, log) if log.exists() else None}
    if tasked:
        folder = root / tasks.TASKS_DIR / f"job-{NAMES[number]}"
        found["task"] = {str(path.relative_to(folder)): kept(root, path) for path in sorted(folder.rglob("*")) if path.is_file()}
    return found


def compare(reference: Dict[int, Dict[str, Any]], got: Dict[int, Dict[str, Any]], plans: Dict[int, List[Call]]) -> List[str]:
    """Readable lines, one for each difference between the two runs: session, call, field, both values (cut). An empty list: the same."""
    problems: List[str] = []
    for number in sorted(reference):
        one, other = reference[number], got.get(number)
        session = "cc-" + NAMES[number]
        if other is None:
            problems.append(f"session {session}: no result")
            continue
        outputs_one, outputs_other = one["outputs"], other["outputs"]
        if len(outputs_one) != len(outputs_other):
            problems.append(f"session {session}: {len(outputs_one)} answers in the reference, {len(outputs_other)} in the concurrent run")
        for index, (left, right) in enumerate(zip(outputs_one, outputs_other)):
            if left != right:
                for where, was, now in equiv.differences(left, right, "output") or [["output", str(left)[:200], str(right)[:200]]]:
                    problems.append(f"session {session} call {index} ({plans[number][index].label()}) {where}: reference {was!r} / at once {now!r}")
        for field in ("state", "log", "task"):
            if one.get(field) != other.get(field):
                for where, was, now in equiv.differences(one.get(field), other.get(field), field)[:6] or [[field, str(one.get(field))[:200], str(other.get(field))[:200]]]:
                    problems.append(f"session {session} {where}: reference {was!r} / at once {now!r}")
    return problems


# --- the two runs ---------------------------------------------------------------------------------------------------------------------------------

class ThreadOS:
    """`os` as `hookclient` sees it, with the environment of the calling thread: one process of the test stands for the many hook processes that each have an environment of their own."""

    def __init__(self) -> None:
        self.local = threading.local()

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)

    @property
    def environ(self) -> Any:
        return getattr(self.local, "env", os.environ)


def reference_run(initial: Path, plans: Dict[int, List[Call]]) -> Dict[int, Dict[str, Any]]:
    """Every session's calls judged one after another here, with no service, on a copy of the initial root."""
    root = copy_of(initial)
    try:
        filecache.enable(False)
        outputs: Dict[int, List[Any]] = {number: [] for number in plans}
        for number in plans:
            for call in plans[number]:
                data = dict(call.data, cwd=str(root)) if "cwd" in call.data else call.data
                answer = judge(data, root, call.language)
                outputs[number].append(answer)
                if not answer.get("permissionDecision") == "deny":
                    apply_effect(root, call)
        return {number: collect(root, number, number < TASKED, outputs[number]) for number in plans}
    finally:
        shutil.rmtree(root, True)


class Run:
    """The outcome of one concurrent run."""

    def __init__(self) -> None:
        self.results: Dict[int, Dict[str, Any]] = {}
        self.whys: List[str] = []  # for each call the service did not judge: where and why
        self.errors: List[str] = []  # exceptions of the threads that sent the calls
        self.problems: List[str] = []  # what is wrong with the root after the run (an error row, the error log, a window left)


def concurrent_run(initial: Path, plans: Dict[int, List[Call]], watch: Path) -> Run:
    """All sessions' calls at once through a service on a fresh copy of the initial root: a thread for each session, all begun together by a barrier, each sending its calls in order."""
    root = copy_of(initial)
    run = Run()
    shim = ThreadOS()
    outputs: Dict[int, List[Any]] = {number: [] for number in plans}
    barrier = threading.Barrier(len(plans))
    filecache.enable()  # the board keeps what it read until the file changes: the run is as the board runs it
    service = hookserve.HookService(root, engine=watch)
    try:
        if not service.start():
            raise AssertionError("the service did not start")
        info = json.loads(hookserve.file_of(root).read_text(encoding="utf-8"))
        info["wait"] = 60  # the hook process waits long for its turn: a slow machine is not a reason for a call to be judged elsewhere
        hookserve.write_file(hookserve.file_of(root), info)

        def send(number: int) -> None:
            try:
                barrier.wait(60)
                for index, call in enumerate(plans[number]):
                    shim.local.env = dict(os.environ, HARNESS_LANGUAGE=call.language)
                    data = dict(call.data, cwd=str(root)) if "cwd" in call.data else call.data
                    answer, why = hookclient.ask(json.dumps(data), root)
                    if answer is None:
                        run.whys.append(f"session cc-{NAMES[number]} call {index} ({call.label()}) was not judged by the service: {why}")
                        answer = {"not-judged": why}
                    outputs[number].append(answer)
                    if not answer.get("permissionDecision") == "deny":
                        apply_effect(root, call)
            except BaseException as error:  # noqa: BLE001 - reported with the run
                run.errors.append(f"session cc-{NAMES[number]}: {type(error).__name__}: {error}")
                try:
                    barrier.abort()
                except BaseException:  # noqa: BLE001
                    pass

        with mock.patch.object(hookclient, "QUEUE", 120.0), mock.patch.object(hookclient, "os", shim):
            threads = [threading.Thread(target=send, args=(number,), name=f"conc-{number}") for number in plans]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(300)
            if any(thread.is_alive() for thread in threads):
                run.errors.append("a thread of the run did not end in 300 s")
        until = time.monotonic() + 20
        while service.busy and time.monotonic() < until:
            time.sleep(0.02)
        if service.windows != {}:
            run.problems.append(f"the table of windows is not empty after the run: {sorted(service.windows)}")
        run.results = {number: collect(root, number, number < TASKED, outputs[number]) for number in plans}
        logs = root / ".harness" / "runtime" / "logs"
        for path in sorted(logs.glob("*/*.jsonl")):
            for text in path.read_text(encoding="utf-8").splitlines():
                if text.strip() and "error" in json.loads(text):
                    run.problems.append(f"an error row in {path.name}: {text[:300]}")
        errors = logs / "hook-errors.jsonl"
        if errors.exists() and errors.read_text(encoding="utf-8").strip():
            run.problems.append("hook-errors.jsonl is not empty: " + errors.read_text(encoding="utf-8")[:600])
        return run
    finally:
        service.stop()
        filecache.enable(False)
        shutil.rmtree(root, True)


@needs_procenv
class ConcurrentJudgmentTests(unittest.TestCase):
    """Test 1 and the canary, on the same initial root and the same reference run."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.base = new_root()
        initial_root(cls.base)
        cls.watch = new_root()  # the files whose change makes the service say `stale`: a small tree, as `test_hookserve` makes it
        (cls.watch / "a.py").write_text("x = 1\n", encoding="utf-8")
        cls.plans = {number: calls_of(number, Path("<root>"), number < TASKED) for number in range(SESSIONS)}
        cls.reference = reference_run(cls.base, cls.plans)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.base, True)
        shutil.rmtree(cls.watch, True)

    def setUp(self) -> None:
        before = sys.getswitchinterval()
        sys.setswitchinterval(SWITCH)
        self.addCleanup(sys.setswitchinterval, before)

    def check_run(self, run: Run) -> None:
        self.assertEqual(run.errors, [])
        self.assertEqual(run.whys, [])
        self.assertEqual(run.problems, [])

    def test_the_reference_is_a_real_run_of_every_kind_of_call(self) -> None:
        """The reference is not empty: each session was refused and allowed, and the languages differ, so that the comparisons below can see a leak."""
        for number in range(SESSIONS):
            outputs = self.reference[number]["outputs"]
            self.assertEqual(len(outputs), len(self.plans[number]))
            denied = [output for output in outputs if output.get("permissionDecision") == "deny"]
            self.assertGreaterEqual(len(denied), 3, number)
            self.assertTrue(any(output == {} for output in outputs), number)
            self.assertEqual(len(self.reference[number]["log"]), len(outputs) + (1 if number < TASKED else 0), number)  # a row for every call (a session with a task had a prompt before: one more)
            self.assertEqual(self.reference[number]["state"]["session_id"], "cc-" + NAMES[number])
            texts = " ".join(str(output.get("additionalContext", "")) + str(output.get("permissionDecisionReason", "")) for output in outputs)
            self.assertIn("cc-" + NAMES[number], texts)
            if number % 2 == 0 and number % 4 != 2:
                self.assertIn("Do not retry", " ".join(output.get("permissionDecisionReason", "") for output in denied), number)
        self.assertEqual(len({number for number in range(SESSIONS) if "task" in self.reference[number]}), TASKED)

    def test_the_same_calls_one_after_another_and_all_at_once_give_the_same_result_for_each_session(self) -> None:
        for round_ in range(ROUNDS):
            run = concurrent_run(self.base, self.plans, self.watch)
            self.check_run(run)
            problems = compare(self.reference, run.results, self.plans)
            self.assertEqual(problems, [], f"round {round_}:\n" + "\n".join(problems[:12]))

    def test_the_canary_a_leak_between_two_judgments_is_found_by_the_comparison(self) -> None:
        """`hook.process` is made to judge, sometimes, the payload that another thread gave it a moment ago. The comparison must find the difference; and the swap must have happened, else the service does not judge side by side."""
        real = hook.process
        seen = {"swaps": 0, "calls": 0, "raw": ""}

        def leaky(raw: str, root: Path) -> Any:
            seen["calls"] += 1
            seen["raw"] = raw
            time.sleep(0.001)
            other = seen["raw"]  # what is in the variable now: the payload of whichever judgment wrote last
            if other != raw:
                seen["swaps"] += 1
            return real(other, root)

        found: List[str] = []
        for _attempt in range(3):
            with mock.patch.object(hook, "process", leaky):
                run = concurrent_run(self.base, self.plans, self.watch)
            self.assertEqual(run.errors, [])
            found = compare(self.reference, run.results, self.plans)
            if seen["swaps"]:
                break
        self.assertGreater(seen["swaps"], 0, "no swap in 3 runs: the service does not judge two sessions at the same time, so this test cannot tell a leak from none")
        self.assertTrue(found, f"{seen['swaps']} swaps of {seen['calls']} judgments, and the comparison found no difference: it cannot see a leak")
        print(f"canary: {seen['swaps']} swaps of {seen['calls']} judgments, {len(found)} differences, first: {found[0][:200]}", file=sys.stderr)


@needs_procenv
class SharedTaskTests(unittest.TestCase):
    """Test 3: two sessions on one task (a parent session and a subagent session of it), each sending its calls at once. The order is free, so only what holds in any order is checked."""

    CALLS = 12
    PARENT, CHILD = "cc-parent", "cc-child"

    def setUp(self) -> None:
        before = sys.getswitchinterval()
        sys.setswitchinterval(SWITCH)
        self.addCleanup(sys.setswitchinterval, before)
        self.base = new_root()
        self.addCleanup(shutil.rmtree, self.base, True)
        self.watch = new_root()
        self.addCleanup(shutil.rmtree, self.watch, True)
        (self.watch / "a.py").write_text("x = 1\n", encoding="utf-8")
        make_root(self.base)
        integrity.accept(self.base)
        judge(payload("UserPromptSubmit", self.PARENT, prompt="start", cwd=str(self.base)), self.base, "zh")
        tasklife.new(self.base, "job-shared", "rca", "", self.PARENT)
        judge(payload("UserPromptSubmit", self.CHILD, prompt="start", cwd=str(self.base)), self.base, "zh")
        task = tasks.TASKS_DIR + "/job-shared"
        update_state(self.base, "vscode", self.CHILD, lambda state: state.update(parent_session_id=self.PARENT, active_task=task))  # as a subagent session of the task is

    def plan(self, session: str, root: Path, language: str) -> List[Call]:
        task, cwd = tasks.TASKS_DIR + "/job-shared", str(root)
        mine = f"{task}/{session}-notes.md"

        def pre(tool: str, **tool_input: Any) -> Dict[str, Any]:
            return dict(pre_tool(session, tool, tool_input), cwd=cwd)

        calls = [
            Call(dict(payload("UserPromptSubmit", session, prompt=f"{session} works on the shared task", cwd=cwd)), language),
            Call(pre("Bash", command="echo hello-" + session), language),
            Call(pre("Bash", command="rm -rf /"), language),
            Call(pre("Read", path=f"{task}/TASK.md"), language),
            Call(pre("Write", path=mine, file_text=session), language, (mine, session + "\n")),
            Call(dict(post_tool(session, "Write", {"path": mine, "file_text": "x"}, "ok"), cwd=cwd), language),
            Call(pre("Write", path=f"/tmp/outside-{session}.md", file_text="x"), language),
            Call(pre("Bash", command="rm -rf ~"), language),
            Call(pre("Write", path=f"{task}/shared.md", file_text=session), language, (f"{task}/shared-{session}.md", session)),
            Call(pre("Read", path=f"{task}/REQ.md"), language),
            Call(pre("Bash", command="rm -rf /"), language),
            Call(dict(payload("Stop", session, stop_hook_active=False), cwd=cwd), language),
        ]
        self.assertEqual(len(calls), self.CALLS)
        return calls

    def run_once(self) -> Dict[str, Any]:
        root = copy_of(self.base)
        self.addCleanup(shutil.rmtree, root, True)
        plans = {self.PARENT: self.plan(self.PARENT, root, "en"), self.CHILD: self.plan(self.CHILD, root, "zh")}
        shim, barrier = ThreadOS(), threading.Barrier(2)
        answers: Dict[str, List[Tuple[Any, str]]] = {session: [] for session in plans}
        errors: List[str] = []
        filecache.enable()
        self.addCleanup(filecache.enable, False)
        service = hookserve.HookService(root, engine=self.watch)
        self.assertTrue(service.start())
        self.addCleanup(service.stop)
        info = json.loads(hookserve.file_of(root).read_text(encoding="utf-8"))
        info["wait"] = 60
        hookserve.write_file(hookserve.file_of(root), info)

        def send(session: str) -> None:
            try:
                barrier.wait(60)
                for call in plans[session]:
                    shim.local.env = dict(os.environ, HARNESS_LANGUAGE=call.language)
                    answers[session].append(hookclient.ask(json.dumps(call.data), root))
                    if answers[session][-1][0] is not None and answers[session][-1][0].get("permissionDecision") != "deny":
                        apply_effect(root, call)
            except BaseException as error:  # noqa: BLE001
                errors.append(f"{session}: {type(error).__name__}: {error}")

        with mock.patch.object(hookclient, "QUEUE", 120.0), mock.patch.object(hookclient, "os", shim):
            threads = [threading.Thread(target=send, args=(session,)) for session in plans]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(300)
        until = time.monotonic() + 20
        while service.busy and time.monotonic() < until:
            time.sleep(0.02)
        return {"root": root, "plans": plans, "answers": answers, "errors": errors, "service": service}

    def test_two_sessions_on_one_task_keep_their_own_counts_and_the_task_files_whole(self) -> None:
        for round_ in range(ROUNDS):
            found = self.run_once()
            root, plans, answers, service = found["root"], found["plans"], found["answers"], found["service"]
            where = f"round {round_}"
            self.assertEqual(found["errors"], [], where)
            self.assertEqual(service.windows, {}, where)
            runtime = root / ".harness" / "runtime"
            for session in plans:
                self.assertEqual([why for _output, why in answers[session]], [""] * self.CALLS, f"{where} {session}: a call the service did not judge")
                outputs = [output for output, _why in answers[session]]
                rows = [json.loads(text) for text in (runtime / "logs" / "vscode" / f"{session}.jsonl").read_text(encoding="utf-8").splitlines() if text.strip()]
                self.assertEqual(len(rows) - 1, self.CALLS, f"{where} {session}: rows of the log (one more: the prompt before the run)")  # the setup left one row
                self.assertFalse([row for row in rows if "error" in row], f"{where} {session}")
                self.assertEqual({row["via"] for row in rows[1:]}, {"service"}, f"{where} {session}")
                state = json.loads((runtime / "state" / "vscode" / f"{session}.json").read_text(encoding="utf-8"))  # parses
                denied = sum(1 for call, output in zip(plans[session], outputs) if output.get("permissionDecision") == "deny")
                self.assertGreaterEqual(denied, 4, f"{where} {session}")  # the three refused commands and the write outside the task
                self.assertEqual(sum(state["denials"].values()), denied, f"{where} {session}: the breaker's counts of refusals in the state file")
                self.assertEqual(sum(1 for row in rows[1:] if row.get("decision") == "deny"), denied, f"{where} {session}: refusals in the log")
                self.assertEqual(sorted(row["event"] for row in rows[1:]), sorted(call.data.get("hook_event_name") for call in plans[session]), f"{where} {session}: a row for every call")
                counts = [row["denial"]["count"] for row in rows[1:] if row.get("denial") and row["denial"].get("count")]  # the count of one refusal in the log ends as the count in the state file, whatever the order of the other session's calls
                self.assertEqual(max(counts), max(state["denials"].values()), f"{where} {session}")
                self.assertGreaterEqual(max(counts), 2, f"{where} {session}")  # `rm -rf /` was sent twice
            folder = root / tasks.TASKS_DIR / "job-shared"
            for path in folder.rglob("*"):
                if path.is_file() and path.suffix == ".json":
                    json.loads(path.read_text(encoding="utf-8"))
                if path.is_file() and path.suffix == ".jsonl":
                    [json.loads(text) for text in path.read_text(encoding="utf-8").splitlines() if text.strip()]
            for session in plans:  # the files each session wrote into the shared task are whole
                self.assertEqual((folder / f"{session}-notes.md").read_text(encoding="utf-8"), session + "\n", where)
                self.assertTrue((folder / f"shared-{session}.md").exists(), where)
            errors = runtime / "logs" / "hook-errors.jsonl"
            self.assertFalse(errors.exists() and errors.read_text(encoding="utf-8").strip(), where)


# --- one session, a batch of parallel calls (1.8.60) -----------------------------------------------------------------------------------------------

BATCH, MAP, FRESH, FLIP = "cc-batch", "cc-map", "cc-fresh", "cc-flip"
BATCH_ROUNDS = 4
STOP_TEXT = "Stop retrying"  # the breaker's text (`breaker.stop` in the English messages)
from test_mapreduce import MAPPER, TYPED  # noqa: E402 - the prompt that opens the grant of the mapper, as `test_mapreduce` sends it


def batch_root() -> Path:
    """A root where the sessions of this part have had a prompt (so a state file exists); BATCH holds a task of its own, MAP has typed the skill that grants four mapper calls."""
    base = new_root()
    make_root(base)
    integrity.accept(base)
    for session in (BATCH, MAP, FLIP):
        judge(payload("UserPromptSubmit", session, prompt=TYPED if session == MAP else "start", cwd=str(base)), base, "en")
    tasklife.new(base, "job-batch", "rca", "", BATCH)
    judge(payload("UserPromptSubmit", BATCH, prompt=TYPED, cwd=str(base)), base, "en")  # the person typed the skill: four calls of the mapper (a subagent call) are allowed
    tasklife.new(base, "job-flip", "rca", "", FLIP)
    return base


def tool(session: str, root: Path, tool_name: str, **tool_input: Any) -> Dict[str, Any]:
    return dict(pre_tool(session, tool_name, tool_input), cwd=str(root))


def log_rows(root: Path, session: str) -> List[Dict[str, Any]]:
    path = root / ".harness" / "runtime" / "logs" / "vscode" / f"{safe_name(session)}.jsonl"
    return [json.loads(text) for text in path.read_text(encoding="utf-8").splitlines() if text.strip()] if path.exists() else []


def state_file(root: Path, session: str) -> Path:
    return root / ".harness" / "runtime" / "state" / "vscode" / f"{safe_name(session)}.json"


def state_of(root: Path, session: str) -> Dict[str, Any]:
    return json.loads(state_file(root, session).read_text(encoding="utf-8"))


class Watch:
    """`hook.run_modules`, counting how many judgments are inside it at once (altogether, for each session, and for each kind of tool) and holding each one for `pause` seconds, so that parallel calls really overlap."""

    def __init__(self, pause: float = 0.03) -> None:
        self.real = hook.run_modules
        self.pause = pause
        self.lock = threading.Lock()
        self.now: Dict[Any, int] = {}
        self.most: Dict[Any, int] = {}

    def __call__(self, root: Path, event: Any, ctx: Any, names: List[str], guards: Any = None) -> Any:
        keys = (event.session_id, (event.session_id, event.tool_kind))
        with self.lock:
            for key in keys:
                self.now[key] = self.now.get(key, 0) + 1
                self.most[key] = max(self.most.get(key, 0), self.now[key])
        try:
            time.sleep(self.pause)
            return self.real(root, event, ctx, names, guards)
        finally:
            with self.lock:
                for key in keys:
                    self.now[key] -= 1


class Batch:
    """The outcome of one batch: the answers in the order of the calls, the calls the service did not judge, and the root the batch ran on."""

    def __init__(self) -> None:
        self.answers: List[Any] = []
        self.whys: List[str] = []
        self.errors: List[str] = []
        self.root: Optional[Path] = None
        self.watch: Optional[Watch] = None


def run_batch(base: Path, watch_dir: Path, make_calls: Any, pause: float = 0.03, language: str = "en") -> Batch:
    """All calls (`make_calls(root)` gives the payloads) of a batch at once through a service on a copy of `base`, each by a thread of its own, begun together by a barrier. The root is left for the caller (`shutil.rmtree`)."""
    root = copy_of(base)
    out = Batch()
    out.root = root
    datas = make_calls(root)
    shim, barrier = ThreadOS(), threading.Barrier(len(datas))
    out.answers = [None] * len(datas)
    out.whys = [""] * len(datas)
    filecache.enable()
    service = hookserve.HookService(root, engine=watch_dir)
    out.watch = Watch(pause)
    try:
        if not service.start():
            raise AssertionError("the service did not start")
        info = json.loads(hookserve.file_of(root).read_text(encoding="utf-8"))
        info["wait"] = 60
        hookserve.write_file(hookserve.file_of(root), info)

        def send(index: int) -> None:
            try:
                barrier.wait(60)
                shim.local.env = dict(os.environ, HARNESS_LANGUAGE=language)
                answer, why = hookclient.ask(json.dumps(datas[index]), root)
                out.answers[index], out.whys[index] = answer, why
            except BaseException as error:  # noqa: BLE001
                out.errors.append(f"call {index}: {type(error).__name__}: {error}")
                try:
                    barrier.abort()
                except BaseException:  # noqa: BLE001
                    pass

        with mock.patch.object(hookclient, "QUEUE", 120.0), mock.patch.object(hookclient, "os", shim), mock.patch.object(hook, "run_modules", out.watch):
            threads = [threading.Thread(target=send, args=(index,)) for index in range(len(datas))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(300)
        until = time.monotonic() + 20
        while service.busy and time.monotonic() < until:
            time.sleep(0.02)
        if service.windows != {}:
            out.errors.append(f"windows left: {sorted(service.windows)}")
        return out
    finally:
        service.stop()
        filecache.enable(False)


def serial_batch(base: Path, make_calls: Any) -> Batch:
    """The same calls judged one after another by `hook.answer` on a copy of `base`."""
    root = copy_of(base)
    out = Batch()
    out.root = root
    filecache.enable(False)
    out.answers = [judge(data, root, "en") for data in make_calls(root)]
    return out


def mixed_calls(root: Path) -> List[Dict[str, Any]]:
    """Reads, an allowed write inside the task, a refused write outside, a refusal twice, a subagent call twice, and the end of a write."""
    inside = f"{tasks.TASKS_DIR}/job-batch/notes.md"

    def pre(tool_name: str, **tool_input: Any) -> Dict[str, Any]:
        return tool(BATCH, root, tool_name, **tool_input)

    return [
        pre("Read", path="a.txt"), pre("Read", path="b.txt"), pre("Read", path=f"{tasks.TASKS_DIR}/job-batch/TASK.md"),
        pre("Bash", command="echo hi"),
        pre("Write", path=inside, file_text="x\n"),
        pre("Write", path="/tmp/outside-batch.md", file_text="x"),
        pre("Bash", command="rm -rf /"), pre("Bash", command="rm -rf /"),
        pre("Agent", agent_type="mapper", prompt="question one", description="one"),
        pre("Agent", agent_type="mapper", prompt="question two", description="two"),
        dict(post_tool(BATCH, "Write", {"path": inside, "file_text": "x"}, "ok"), cwd=str(root)),
    ]


def outcome(root: Path, session: str, answers: List[Any], before_rows: int) -> Dict[str, Any]:
    """What a batch left, to compare two ways of judging it: the decision of each call, the counts of refusals, the prompts remembered for subagents, the marks of the modules, the rows added to the log."""
    state = state_of(root, session)
    return {"decisions": [(answer or {}).get("permissionDecision", "") for answer in answers],
            "denials": state.get("denials"), "prompts": sorted(item["prompt"] for item in state["subagents"]["pending_prompts"]),
            "modules": scrub(state["modules"], root), "rows": len(log_rows(root, session)) - before_rows}


def wholesale(latest: Dict[str, Any], before: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    """The lost-update bug: the state this call read, copied over the latest one."""
    latest.clear()
    latest.update(copy.deepcopy(after))
    return []


@needs_procenv
class OneSessionBatchTests(unittest.TestCase):
    """(1.8.60) A batch of parallel tool calls of one session is judged at once and the session state ends as it does when the same calls are judged one after another."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.base = batch_root()
        cls.watch = new_root()
        (cls.watch / "a.py").write_text("x = 1\n", encoding="utf-8")
        cls.rows = {session: len(log_rows(cls.base, session)) for session in (BATCH, MAP, FLIP)}

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.base, True)
        shutil.rmtree(cls.watch, True)

    def setUp(self) -> None:
        before = sys.getswitchinterval()
        sys.setswitchinterval(SWITCH)
        self.addCleanup(sys.setswitchinterval, before)

    def run_batch(self, make_calls: Any, **options: Any) -> Batch:
        out = run_batch(self.base, self.watch, make_calls, **options)
        self.addCleanup(shutil.rmtree, out.root, True)
        self.assertEqual(out.errors, [])
        self.assertEqual(out.whys, [""] * len(out.whys), "a call the service did not judge")
        errors = out.root / ".harness" / "runtime" / "logs" / "hook-errors.jsonl"
        self.assertFalse(errors.exists() and errors.read_text(encoding="utf-8").strip(), errors.read_text(encoding="utf-8")[:600] if errors.exists() else "")
        return out

    def test_ten_allowed_reads_overlap_and_the_state_file_is_not_rewritten(self) -> None:
        for round_ in range(BATCH_ROUNDS):
            def reads(root: Path) -> List[Dict[str, Any]]:
                return [tool(BATCH, root, "Read", path=f"file-{number}.txt") for number in range(10)]

            before_bytes = state_file(self.base, BATCH).read_bytes()
            before_time = state_file(self.base, BATCH).stat().st_mtime_ns
            # the state file of the copy is compared with itself before the batch: take it from a copy
            root = copy_of(self.base)
            self.addCleanup(shutil.rmtree, root, True)
            path = state_file(root, BATCH)
            bytes_then, time_then, rows_then = path.read_bytes(), path.stat().st_mtime_ns, len(log_rows(root, BATCH))
            out = run_batch_on(root, self.watch, reads(root))
            self.assertEqual(out.errors, [], round_)
            self.assertEqual(out.whys, [""] * 10, round_)
            self.assertEqual(out.answers, [{}] * 10, round_)
            rows = log_rows(root, BATCH)[rows_then:]
            self.assertEqual(len(rows), 10, round_)
            self.assertFalse([row for row in rows if "error" in row], round_)
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), (bytes_then, time_then), f"round {round_}: the state file was rewritten")
            self.assertGreaterEqual(out.watch.most[BATCH], 2, f"round {round_}: the judgments did not overlap")
            self.assertEqual(state_file(self.base, BATCH).read_bytes(), before_bytes)
            self.assertEqual(state_file(self.base, BATCH).stat().st_mtime_ns, before_time)

    def test_ten_identical_refusals_are_counted_exactly(self) -> None:
        for round_ in range(BATCH_ROUNDS):
            out = self.run_batch(lambda root: [tool(BATCH, root, "Bash", command="rm -rf /") for _ in range(10)])
            self.assertEqual([answer.get("permissionDecision") for answer in out.answers], ["deny"] * 10, round_)
            state = state_of(out.root, BATCH)
            self.assertEqual(list(state["denials"].values()), [10], round_)
            stopped = [answer for answer in out.answers if STOP_TEXT in answer.get("permissionDecisionReason", "")]
            self.assertEqual(len(stopped), 8, f"round {round_}: answers with the breaker's stop text")  # the limit is 3: from the third on
            rows = log_rows(out.root, BATCH)[self.rows[BATCH]:]
            self.assertEqual(sorted(row["denial"]["count"] for row in rows), list(range(1, 11)), round_)
            self.assertFalse([row for row in rows if "error" in row], round_)
            self.assertGreaterEqual(out.watch.most[BATCH], 2, round_)

    def test_three_allowed_subagent_calls_keep_the_lock_and_all_three_prompts_are_kept(self) -> None:
        prompts = ["check the first", "check the second", "check the third"]
        for round_ in range(BATCH_ROUNDS):
            out = self.run_batch(lambda root: [tool(BATCH, root, "Agent", agent_type="mapper", prompt=text, description=text) for text in prompts])
            self.assertEqual(out.answers, [{}] * 3, round_)
            state = state_of(out.root, BATCH)
            self.assertEqual(sorted(item["prompt"] for item in state["subagents"]["pending_prompts"]), sorted(prompts), round_)
            self.assertEqual(out.watch.most[(BATCH, "subagent")], 1, f"round {round_}: subagent calls kept the session lock, their judgments never overlap")

    def test_ten_parallel_mapper_calls_are_four_allowed_and_six_refused(self) -> None:
        for round_ in range(BATCH_ROUNDS):
            out = self.run_batch(lambda root: [tool(MAP, root, "Agent", **MAPPER) for _ in range(10)])
            decisions = [answer.get("permissionDecision", "") for answer in out.answers]
            self.assertEqual((decisions.count(""), decisions.count("deny")), (4, 6), round_)
            self.assertEqual(state_of(out.root, MAP)["modules"]["task"]["mapreduce"]["used"], 4, round_)

    def test_slow_mapper_calls_wait_for_their_turn_and_none_passes_unjudged(self) -> None:
        """Calls that keep the session lock wait in the service for the window of their session (review 2026-11-27: with no window they met on the file lock, and after its 20 s the call of a subagent was let through
        unjudged, over the limit). Here the lock gives up after 1 s and each judgment takes half a second: six calls one after another need three."""
        with mock.patch.object(state_module, "LOCK_TIMEOUT_SECONDS", 1.0):
            out = self.run_batch(lambda root: [tool(MAP, root, "Agent", **MAPPER) for _ in range(6)], pause=0.5)
        decisions = [answer.get("permissionDecision", "") for answer in out.answers]
        self.assertEqual((decisions.count(""), decisions.count("deny")), (4, 2))
        self.assertEqual(state_of(out.root, MAP)["modules"]["task"]["mapreduce"]["used"], 4)
        self.assertEqual(out.watch.most[(MAP, "subagent")], 1)

    def test_a_mixed_batch_ends_as_the_same_calls_one_after_another(self) -> None:
        for round_ in range(BATCH_ROUNDS):
            out = self.run_batch(mixed_calls)
            reference = serial_batch(self.base, mixed_calls)
            self.addCleanup(shutil.rmtree, reference.root, True)
            found, expected = outcome(out.root, BATCH, out.answers, self.rows[BATCH]), outcome(reference.root, BATCH, reference.answers, self.rows[BATCH])
            self.assertEqual(found, expected, f"round {round_}")
            self.assertGreaterEqual(found["decisions"].count("deny"), 3)
            self.assertEqual(len(found["prompts"]), 2)

    def test_canary_a_lost_update_in_the_merge_is_found_by_the_comparison(self) -> None:
        """`merge_changes` is replaced by a copy of the whole state the call read over the latest one. The comparison of the mixed batch must see it at least once, else it cannot see a lost update."""
        reference = serial_batch(self.base, mixed_calls)
        self.addCleanup(shutil.rmtree, reference.root, True)
        expected = outcome(reference.root, BATCH, reference.answers, self.rows[BATCH])
        seen = 0
        for _round in range(BATCH_ROUNDS + 2):
            with mock.patch.object(hook.state_module, "merge_changes", wholesale):
                out = self.run_batch(mixed_calls, pause=0.05)
            if outcome(out.root, BATCH, out.answers, self.rows[BATCH]) != expected:
                seen += 1
        self.assertGreater(seen, 0, "the lost update was never seen in the rounds: this comparison cannot see one")

    def with_the_lock_held(self, session: str, data_of: Any) -> Tuple[Dict[str, Any], Path, int]:
        """One call through the service while another process holds the file lock of its session for longer than the lock is waited for: `(the answer, the root, the rows the call added to the log)`."""
        root = copy_of(self.base)
        self.addCleanup(shutil.rmtree, root, True)
        path = state_file(root, session)
        held, release = threading.Event(), threading.Event()

        def hold() -> None:
            with state_lock(path):
                held.set()
                release.wait(30)

        thread = threading.Thread(target=hold)
        thread.start()
        self.addCleanup(thread.join, 30)
        self.addCleanup(release.set)
        self.assertTrue(held.wait(10))
        rows_then = len(log_rows(root, session))
        service = hookserve.HookService(root, engine=self.watch)
        self.assertTrue(service.start())
        self.addCleanup(service.stop)
        info = json.loads(hookserve.file_of(root).read_text(encoding="utf-8"))
        info["wait"] = 60
        hookserve.write_file(hookserve.file_of(root), info)
        shim = ThreadOS()
        shim.local.env = dict(os.environ, HARNESS_LANGUAGE="en")
        with mock.patch.object(state_module, "LOCK_TIMEOUT_SECONDS", 0.3), mock.patch.object(hookclient, "os", shim):
            answer, why = hookclient.ask(json.dumps(data_of(root)), root)
        self.assertEqual(why, "")
        until = time.monotonic() + 10
        while service.busy and time.monotonic() < until:
            time.sleep(0.02)
        return answer, root, len(log_rows(root, session)) - rows_then

    def test_a_refusal_whose_count_cannot_be_written_stays_the_refusal_it_was(self) -> None:
        """The gate refused the command; the lock to count it was not had. The answer is the gate's refusal, in its own words (not "busy", and never a pass): only the count is lost."""
        alone = judge(tool(BATCH, self.base, "Bash", command="rm -rf /"), copy_of(self.base), "en")
        answer, root, rows = self.with_the_lock_held(BATCH, lambda root: tool(BATCH, root, "Bash", command="rm -rf /"))
        self.assertEqual(answer.get("permissionDecision"), "deny")
        self.assertEqual(answer.get("permissionDecisionReason"), alone.get("permissionDecisionReason"))
        self.assertEqual(rows, 1)
        self.assertEqual(state_of(root, BATCH).get("denials"), {})

    def test_a_refused_read_whose_count_cannot_be_written_stays_refused(self) -> None:
        answer, _root, rows = self.with_the_lock_held(BATCH, lambda root: tool(BATCH, root, "Read", path=".harness/runtime/hookserve.json"))
        self.assertEqual(answer.get("permissionDecision"), "deny")
        self.assertNotIn("busy", answer.get("permissionDecisionReason", ""))
        self.assertEqual(rows, 1)

    def test_a_call_that_was_let_through_and_cannot_be_written_is_refused_as_busy_a_read_too(self) -> None:
        """The first call of a session writes its state file. With the lock not had, nothing is written: the call is refused as busy, whatever the tool (a read too), and never passes."""
        for name, given in (("Read", {"path": "a.txt"}), ("Write", {"path": f"{tasks.TASKS_DIR}/job-batch/n.md", "file_text": "x\n"})):
            answer, root, _rows = self.with_the_lock_held("cc-fresh", lambda root: tool("cc-fresh", root, name, **given))
            self.assertEqual(answer.get("permissionDecision"), "deny", name)
            self.assertIn("busy", answer.get("permissionDecisionReason", ""), name)
            self.assertFalse(state_file(root, "cc-fresh").exists(), name)

    def test_a_session_with_no_state_file_gets_one_from_its_first_tool_call(self) -> None:
        out = self.run_batch(lambda root: [tool(FRESH, root, "Read", path="a.txt")])
        self.assertEqual(out.answers, [{}])
        found = state_of(out.root, FRESH)
        self.assertEqual((found["session_id"], found["surface"]), (FRESH, "vscode"))
        self.assertEqual(len(log_rows(out.root, FRESH)), 1)


def run_batch_on(root: Path, watch_dir: Path, datas: List[Dict[str, Any]], pause: float = 0.03) -> Batch:
    """`run_batch` on a root that is already a copy (the caller looks at its files before the batch)."""
    with mock.patch(__name__ + ".copy_of", lambda base: root):
        return run_batch(root, watch_dir, lambda _root: datas, pause)


@needs_procenv
class ChangedMeanwhileTests(unittest.TestCase):
    """(1.8.60) A person's own command (`admin off`, `task close`) changes the session state under its lock. A judgment that read the state before it must not answer after it: a call that may change a file is refused as busy."""

    def setUp(self) -> None:
        self.base = batch_root()
        self.addCleanup(shutil.rmtree, self.base, True)
        self.rows = len(log_rows(self.base, FLIP))

    def judge_with(self, data: Dict[str, Any], change: Any) -> Dict[str, Any]:
        """The call is judged on a thread; its modules wait on an event, `change` is done to the state file meanwhile, and the answer is returned."""
        entered, go = threading.Event(), threading.Event()
        real = hook.run_modules

        def waiting(root: Path, event: Any, ctx: Any, names: List[str], guards: Any = None) -> Any:
            entered.set()
            go.wait(30)
            return real(root, event, ctx, names, guards)

        found: List[Any] = []
        with mock.patch.object(hook, "run_modules", waiting):
            thread = threading.Thread(target=lambda: found.append(judge(data, self.base, "en")))
            thread.start()
            self.assertTrue(entered.wait(30))
            update_state(self.base, "vscode", FLIP, change)
            go.set()
            thread.join(60)
        self.assertEqual(len(found), 1)
        return found[0]

    def write(self) -> Dict[str, Any]:
        return tool(FLIP, self.base, "Write", path=f"{tasks.TASKS_DIR}/job-flip/n.md", file_text="x\n")

    def assert_busy(self, answer: Dict[str, Any], key: str) -> None:
        self.assertEqual(answer.get("permissionDecision"), "deny")
        self.assertIn("busy", answer.get("permissionDecisionReason", ""))
        self.assertEqual(len(log_rows(self.base, FLIP)) - self.rows, 1)

    def test_a_write_is_refused_when_admin_was_flipped_meanwhile(self) -> None:
        answer = self.judge_with(self.write(), lambda state: state.update(admin={"on": True}))
        self.assert_busy(answer, "admin")
        self.assertEqual(state_of(self.base, FLIP)["admin"], {"on": True})

    def test_a_write_is_refused_when_the_task_changed_meanwhile(self) -> None:
        answer = self.judge_with(self.write(), lambda state: state.update(active_task=None))
        self.assert_busy(answer, "active_task")
        self.assertIsNone(state_of(self.base, FLIP)["active_task"])

    def test_a_refusal_stands_with_its_own_words_and_is_counted_when_the_session_changed_meanwhile(self) -> None:
        """A refusal the modules made is never turned into anything else by what happens to the session after it (review 2026-11-27)."""
        alone = judge(tool(FLIP, self.base, "Bash", command="rm -rf /"), copy_of(self.base), "en")
        answer = self.judge_with(tool(FLIP, self.base, "Bash", command="rm -rf /"), lambda state: state.update(admin={"on": True}))
        self.assertEqual(answer, alone)
        self.assertNotIn("busy", answer.get("permissionDecisionReason", ""))
        self.assertEqual(sum(state_of(self.base, FLIP).get("denials", {}).values()), 1)
        self.assertEqual(len(log_rows(self.base, FLIP)) - self.rows, 1)

    def test_a_refused_read_stays_refused_when_the_task_changed_meanwhile(self) -> None:
        """The read of the hook service's key is refused by the gate. Before the fix, a change of the session during its judgment sent it down the way of an engine that cannot decide, which lets reads through: it passed."""
        key = tool(FLIP, self.base, "Read", path=".harness/runtime/hookserve.json")
        alone = judge(key, copy_of(self.base), "en")
        self.assertEqual(alone.get("permissionDecision"), "deny")
        for change in (lambda state: state.update(active_task=None), lambda state: state.update(admin={"on": True})):
            answer = self.judge_with(key, change)
            self.assertEqual(answer.get("permissionDecision"), "deny")
            self.assertEqual(answer.get("permissionDecisionReason"), alone.get("permissionDecisionReason"))

    def test_a_read_that_was_let_through_is_refused_as_busy_too(self) -> None:
        """Busy is not a broken engine: the same call works a moment later, so no tool passes on it, a read neither."""
        answer = self.judge_with(tool(FLIP, self.base, "Read", path="a.txt"), lambda state: state.update(admin={"on": True}))
        self.assert_busy(answer, "admin")

    def test_a_state_file_that_cannot_be_opened_is_busy_and_no_read_passes(self) -> None:
        """(review 2026-11-27) The lock-free read of the state meets the commits of the same session (on Windows an open can fail while the file is replaced). When it keeps failing the call was let through as by a broken
        engine, which passes reads: the read of the hook service's key passed with no module having run."""
        key = tool(FLIP, self.base, "Read", path=".harness/runtime/hookserve.json")
        plain = tool(FLIP, self.base, "Read", path="a.txt")
        with mock.patch.object(state_module, "read_state", side_effect=PermissionError(13, "the file is in use")), mock.patch.object(state_module, "SNAPSHOT_PAUSE_SECONDS", 0.001):
            for data in (key, plain, self.write()):
                answer = judge(data, self.base, "en")
                self.assertEqual(answer.get("permissionDecision"), "deny", data["tool_input"])
                self.assertIn("busy", answer.get("permissionDecisionReason", ""))

    def test_a_state_file_that_cannot_be_looked_at_lets_no_guarded_read_through(self) -> None:
        """(review 2026-11-27, round 3) `Path.exists()` of the state file raised while another call replaced it (Windows: access denied), outside every retry: the read of the hook service's key passed with no module having run."""
        key = tool(FLIP, self.base, "Read", path=".harness/runtime/hookserve.json")
        alone = judge(key, copy_of(self.base), "en")
        self.assertEqual(alone.get("permissionDecision"), "deny")
        target = state_file(self.base, FLIP)
        real_exists, real_stat = Path.exists, os.stat

        def exists(path: Path, *args: Any, **kwargs: Any) -> bool:
            if Path(path) == target:
                raise PermissionError(13, "access is denied")
            return real_exists(path, *args, **kwargs)

        with mock.patch.object(Path, "exists", exists):
            self.assertEqual(judge(key, self.base, "en").get("permissionDecision"), "deny")
            self.assertEqual(judge(tool(FLIP, self.base, "Bash", command="rm -rf /"), self.base, "en").get("permissionDecision"), "deny")
            plain = judge(tool(FLIP, self.base, "Read", path="a.txt"), self.base, "en")  # the read of the state looks the same way (`read_state`): busy, and so refused: never a pass with no judgment
            self.assertEqual(plain.get("permissionDecision"), "deny")
            self.assertIn("busy", plain.get("permissionDecisionReason", ""))

        def stat(path: Any, *args: Any, **kwargs: Any) -> Any:
            if Path(str(path)) == target:
                raise PermissionError(13, "access is denied")
            return real_stat(path, *args, **kwargs)

        with mock.patch.object(hook.os, "stat", stat):  # the stat of the snapshot fails: the call commits under the lock, and a refused read is still refused
            self.assertEqual(judge(key, self.base, "en").get("permissionDecision"), "deny")

    def test_busy_refuses_every_tool_and_a_broken_engine_still_lets_reads_through(self) -> None:
        read, agent = tool(FLIP, self.base, "Read", path="a.txt"), tool(FLIP, self.base, "Agent", agent_type="mapper", prompt="x", description="x")
        with procenv.using(dict(os.environ, HARNESS_LANGUAGE="en"), os.getcwd()):
            messages.reset()
            for data in (read, agent, self.write()):
                answer = hook.fail_closed(self.base, json.dumps(data), TimeoutError("Timed out waiting for state lock: x"))
                self.assertEqual(answer.get("permissionDecision"), "deny", data["tool_name"])
                self.assertIn("busy", answer.get("permissionDecisionReason", ""))
            self.assertEqual(hook.fail_closed(self.base, json.dumps(read), RuntimeError("the engine broke")), {})
            self.assertEqual(hook.fail_closed(self.base, json.dumps(self.write()), RuntimeError("the engine broke")).get("permissionDecision"), "deny")

    def test_a_change_of_another_key_meanwhile_refuses_nothing(self) -> None:
        answer = self.judge_with(self.write(), lambda state: state.update(denials={"other": 1}))
        self.assertEqual(answer, {})
        self.assertEqual(state_of(self.base, FLIP)["denials"], {"other": 1})


if __name__ == "__main__":
    unittest.main()
