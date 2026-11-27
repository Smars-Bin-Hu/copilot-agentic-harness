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
from core.state import update_state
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


if __name__ == "__main__":
    unittest.main()
