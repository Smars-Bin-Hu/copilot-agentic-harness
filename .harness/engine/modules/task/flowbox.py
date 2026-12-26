"""Runs the flows of the company (`core/flows.py`): a run a morning for each flow the person of this computer allowed, one step after the other, each result kept on disk.

`follow` is the cheap pass of the board's sweep: it starts the flows whose time has come, takes up a run a restart cut off at the step where it stood, and goes on when what a run waits for is there.
A run waits for two things, with no thread and no model: for the night's task (`investigate`), and, after its report has gone, for the jobs that had not ended: it asks the servers again at the pace
of `every_seconds` until all of them have ended or the flow's `until` has come, and then goes through its steps once more. So a night has one report, changed at most once by itself, and one chat, which
gets at most one more message. The steps run on a thread of their own, one flow at a time. A step that fails stops the run and says why; the person's Try again goes on from that step. What was sent before is found by its reference (`provides.report_post`), so no step has to know whether an earlier try reached the item.

Files: `.harness/runtime/flows.json` (what is allowed, the latest run of each flow; this module is its only writer) and `.harness/runtime/flows/<name>/<day>/` (the results of the steps, the
report, the attached files). The runtime folder is a guardrail path: no agent can allow a flow."""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from core import flows, redact, sources, watches, writepass
from core.paths import runtime_dir
from core.state import atomic_write, state_lock

from . import eventbox, flownight, flowreport

KEPT = 30  # the days of results kept for each flow
OUTPUT_CHARS = 300  # of what a failed command said
CANNOT_ASK = ("sources.exit", "sources.run", "sources.empty", "sources.not_json", "sources.too_big")  # the server was asked and gave no answer: its jobs are unknown, and the report says so
OPS = ("allow", "stop", "run", "again")
ROUNDS = 2  # how often the night's task is asked by itself: the first time, and once when the late jobs have ended


class StepFailed(Exception):
    def __init__(self, why: str, detail: str = "", **values: Any) -> None:
        super().__init__(why)
        self.why, self.detail, self.values = why, detail, values


class Waits(Exception):
    """The night's task is at work: the run goes on at this step when it has ended."""


class FlowBox:
    def __init__(self, board: Any, runner: Optional[Callable[[str], Tuple[Optional[int], str]]] = None, clock: Optional[Callable[[], float]] = None) -> None:
        self.board = board
        self.root = Path(board.root)
        self.runner = runner
        self.clock = clock or time.time
        self.version = 0  # grows at each write: the pages that show a flow are worked out again
        self.thread: Optional[threading.Thread] = None
        self._mutex = threading.RLock()
        self._ons: Dict[str, Tuple[Any, Dict[str, str]]] = {}

    # -- the file --

    @property
    def file(self) -> Path:
        return runtime_dir(self.root) / "flows.json"

    def _read(self) -> Dict[str, Any]:
        """A file that cannot be read is put aside: every flow then has to be allowed again."""
        try:
            found = json.loads(self.file.read_text(encoding="utf-8"))
            if not isinstance(found, dict) or not isinstance(found.get("flows"), dict) or not all(isinstance(one, dict) and isinstance(one.get("run", {}), dict) for one in found["flows"].values()):
                raise ValueError("shape")
            return found
        except FileNotFoundError:
            pass
        except (ValueError, RecursionError):
            os.replace(str(self.file), str(self.file) + ".broken")
        return {"version": 1, "flows": {}}

    @contextmanager
    def _state(self, name: str) -> Iterator[Dict[str, Any]]:
        with self._mutex, state_lock(self.file):
            data = self._read()
            before = json.dumps(data, sort_keys=True)
            yield data["flows"].setdefault(name, {})
            if json.dumps(data, sort_keys=True) != before:
                atomic_write(self.file, data)
                self.version += 1

    def _run_of(self, name: str) -> Dict[str, Any]:
        return self._read()["flows"].get(name, {}).get("run") or {}

    def _folder(self, name: str, day: str) -> Path:
        return runtime_dir(self.root) / "flows" / name / day

    # -- when --

    def busy(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def follow(self, now: Optional[float] = None) -> None:
        """Starts at most one run: the next one comes with a later pass. A folder without flows costs one look at it."""
        listed = flows.files(self.root)
        if not listed or self.busy() or not self.file.exists():  # nothing was ever allowed here
            return
        now = self.clock() if now is None else now
        kept = self._read()["flows"]
        every = sources.settings(self.root)["every_seconds"]
        for path in listed:
            state = kept.get(path.stem) or {}
            run = state.get("run") or {}
            if not state.get("allowed"):
                continue
            if run.get("state") == "running":  # cut off by a restart
                if self._goes_on(path, state, run, now):
                    return self._start(path.stem, run)
                self._note(path.stem, **({"state": "done", "step": "", "open": []} if run.get("late") else {"state": "failed", "why": "flows.why.old", "detail": "", "values": {}, "ended_at": now}))
            if run.get("state") == "waiting":
                if self.board.eventbox.outcome(run["task"])["state"] != "open":
                    return self._start(path.stem, dict(run, state="running"))
                continue
            on = self._on(path, state)
            if not on:
                continue
            night = flows.night(on, now)
            if night.at <= now and night.at > float(state.get("allowed_at") or 0) and (run.get("day") != night.day or run.get("early")):
                return self._start(path.stem, self._fresh(night, now, "clock", run))
            if run.get("state") == "done" and run.get("open") and run.get("day") == night.day and (now >= run["close"] or now - run["looked_at"] >= every):
                return self._start(path.stem, dict(run, state="running", step="", late=True))

    def _goes_on(self, path: Path, state: Dict[str, Any], run: Dict[str, Any], now: float) -> bool:
        """Whether a run that was cut off is taken up where it stopped. Not when it still has to ask the servers and its night is over: it would ask for several nights as if they were one."""
        flow = flows.load(self.root, path)
        asked = next((one["kind"] != "status" for one in flow["steps"] if one["id"] == run.get("step")), False)
        return asked or not flow["on"] or flows.night(self.timed(flow["on"], state), now).day == run["day"]

    def _on(self, path: Path, state: Dict[str, Any]) -> Dict[str, str]:
        """When this flow runs: its file's `on`, with the time the person of this computer chose in place of `at`. {} when the file is not right; it is read again only when it changed."""
        try:
            mark = (str(path), path.stat().st_mtime_ns)
        except OSError:
            return {}
        if self._ons.get(path.stem, ("", {}))[0] != mark:
            self._ons[path.stem] = (mark, flows.load(self.root, path)["on"])
        return self.timed(self._ons[path.stem][1], state)

    @staticmethod
    def timed(on: Dict[str, str], state: Dict[str, Any]) -> Dict[str, str]:
        mine = dict(on, at=state["at"]) if on and state.get("at") else on
        return mine if flows.on_ok(mine) else on

    def _fresh(self, night: flows.Night, now: float, by: str, before: Dict[str, Any]) -> Dict[str, Any]:
        """A run from its first step. One more run of the same night keeps the task that was opened for it: only what has gone wrong since is asked."""
        run = {"day": night.day, "state": "running", "step": "", "since": night.since, "until": now, "close": night.until, "by": by, "early": now < night.at, "digest": "", "open": [], "why": "",
               "late": False, "looked_at": now, "task": "", "told": [], "rounds": 0, "asked": False}
        if before.get("day") == night.day and before.get("task") and self.board.eventbox.outcome(before["task"])["file"]:
            run.update(task=before["task"], told=before["told"], rounds=1)
        return run

    def states(self) -> Dict[str, Dict[str, Any]]:
        """What is kept of each flow, without looking at its file."""
        return dict(self._read()["flows"])

    def _start(self, name: str, run: Dict[str, Any]) -> None:
        with self._mutex:
            if self.busy():
                return
            with self._state(name) as state:
                state["run"] = run
            self.thread = threading.Thread(target=self._drive, args=(name,), name="board-flow", daemon=True)
            self.thread.start()

    # -- the steps --

    def _drive(self, name: str) -> None:
        step: Dict[str, Any] = {}
        try:
            flow = self._allowed(name)
            run = self._run_of(name)
            if run.get("digest") != flow["digest"]:  # the first step of a run, or the flow is another one than when it stopped: from the beginning
                run.update(step="", digest=flow["digest"], late=False)
            ids = [one["id"] for one in flow["steps"]]
            at = ids.index(run["step"]) if run.get("step") in ids else 0
            for step in flow["steps"][at:]:
                run = self._run_of(name)
                if run.get("late") and step["kind"] != "status" and run["open"] and self.clock() < run["close"]:  # a look only: some have not ended yet
                    return self._note(name, state="done", step="")
                self._note(name, step=step["id"], digest=flow["digest"], late=run.get("late", False) and step["kind"] == "status")
                getattr(self, "_do_" + step["kind"])(name, self._run_of(name), step)
            run = self._run_of(name)
            self._note(name, state="done", step="", ended_at=self.clock(), why="", detail="", values={}, open=run["open"] if self.clock() < run["close"] else [])
            self._keep_day(name, flow)
            self._trim(name)
        except Waits:
            self._note(name, state="waiting")
        except StepFailed as error:
            self._fail(name, step, error.why, error.detail, error.values)
        except flows.FlowError as error:
            self._fail(name, step, error.key, "", error.values)
        except Exception as error:  # noqa: BLE001 - a run never ends without a word
            self._fail(name, step, "flows.why.broke", f"{type(error).__name__}: {error}", {})

    def _fail(self, name: str, step: Dict[str, Any], why: str, detail: str, values: Dict[str, Any]) -> None:
        self._note(name, state="failed", step=step.get("id", ""), why=why, detail=redact.text(detail)[-OUTPUT_CHARS:], values=values, ended_at=self.clock())

    def _note(self, name: str, **values: Any) -> None:
        with self._state(name) as state:
            state.setdefault("run", {}).update(values)

    def _allowed(self, name: str) -> Dict[str, Any]:
        """The flow as it is on disk now, and still as the person allowed it."""
        flow = flows.find(self.root, name)
        if flow is None or flow["why"]:
            raise StepFailed(flow["why"] if flow else "flows.bad.file", **(flow["values"] if flow else {}))
        if self._read()["flows"].get(name, {}).get("allowed") != flow["digest"]:
            raise StepFailed("flows.why.changed")
        return flow

    def _keep(self, name: str, run: Dict[str, Any], step: str, value: Any) -> None:
        folder = self._folder(name, run["day"])
        folder.mkdir(parents=True, exist_ok=True)
        atomic_write(folder / f"{step}.json", value)

    def _kept(self, name: str, run: Dict[str, Any], step: str) -> Any:
        try:
            return json.loads((self._folder(name, run["day"]) / f"{step}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise StepFailed("flows.why.lost", step=step) from None

    def _jobs(self, name: str, run: Dict[str, Any], step: Dict[str, Any]) -> List[Dict[str, Any]]:
        return [job for one in step["with"]["runs"] for job in self._kept(name, run, one)["jobs"]]

    def _left(self, run: Dict[str, Any]) -> float:
        """How long the run still waits for jobs that have not ended, from its latest look."""
        return max(0.0, run["close"] - run["looked_at"])

    def _do_status(self, name: str, run: Dict[str, Any], step: Dict[str, Any]) -> None:
        """A server that gives no answer now is asked again with the jobs that have not ended, until `close`. What an earlier look of this run saw of its jobs stays; at `close` a job that had not ended then is not checked."""
        now = self.clock()
        minutes = max(1, int((now - run["since"]) // 60) + 1)
        jobs: List[Dict[str, Any]] = []
        asked, dark = [], []
        before: Dict[str, Dict[str, Any]] = {}
        if run["late"]:
            kept = self._kept(name, run, step["id"])
            before = {flowreport.key_of(job): dict({"seen_at": kept["at"]}, **job) for job in kept["jobs"] if job["result"] != "unknown"}
        for row in flows.rows(self.root, step):
            found = sources.status(self.root, row, minutes, self.runner)
            if not found["ok"] and found["why"] not in CANNOT_ASK:  # the settings are wrong, or the gate does not pass the query: nothing was asked
                raise StepFailed("flows.why.ask", self._words(found["why"]) + " " + found["detail"], connection=row["connection"])
            asked.append({"connection": row["connection"], "ok": found["ok"], "why": found["why"], "detail": found["detail"]})
            for job in (dict(one, connection=row["connection"], env=row["env"]) for one in found["jobs"]):
                key = flowreport.key_of(job)
                if not found["ok"] and (key in run["open"] or key not in before):
                    dark.append(key)
                jobs.append(before[key] if not found["ok"] and key in before and (key not in run["open"] or now < run["close"]) else job)
        self._keep(name, run, step["id"], {"at": now, "asked": asked, "jobs": jobs})
        mine = {f"{one['connection']}|{one['name'].casefold()}" for one in jobs}
        still = [flowreport.key_of(job) for job in flownight.troubles(jobs, max(0.0, run["close"] - now))[1]]
        self._note(name, looked_at=now, until=now, open=list(dict.fromkeys([key for key in run["open"] if key not in mine] + still + (dark if now < run["close"] else []))))

    @staticmethod
    def _words(why: str) -> str:
        from core.messages import text  # the reason of a source, in the board's language

        return text("events.gate." + why[len("job."):] if why.startswith("job.") else why)

    def _do_investigate(self, name: str, run: Dict[str, Any], step: Dict[str, Any]) -> None:
        """One task for the whole night. It is asked again, in its own chat, when a job that had not ended the first time went wrong too. What it wrote is read when it has ended."""
        box, jobs, left = self.board.eventbox, self._jobs(name, run, step), self._left(run)
        wrong, still = flownight.troubles(jobs, left)
        new = [job for job in wrong if flownight.mark_of(job) not in run["told"]]
        why = ""
        if not run["asked"] and new and run["rounds"] < ROUNDS:
            folder = self._folder(name, run["day"])
            facts = flownight.facts(jobs, run["since"], run["looked_at"], left)
            told = {"told": run["told"] + [flownight.mark_of(job) for job in new], "rounds": run["rounds"] + 1, "asked": True}
            if run["task"] and box.outcome(run["task"])["file"]:
                self._note(name, **told)  # before it goes: a board that is killed in between does not say it twice
                why = self._once_more(run, new, facts, left)
                if not why:
                    raise Waits
                self._note(name, **{key: run[key] for key in told})
            else:
                found = flows.playbook(self.root, self._allowed(name), step)
                atomic_write(folder / "brief.json", {"text": flownight.first_message(eventbox.HEAD, found["skill"], new, still, left), "facts": facts})
                self._note(name, task=box.open_run(f"flow|{name}|{run['day']}", f"{name[:30].rstrip('-')}-{run['day']}", found["kind"], folder / "brief.json"), **told)
                raise Waits
        result: Dict[str, Any] = {"state": "none", "why": "", "task": "", "causes": [], "skipped": {}, "attached": ""}
        if run["task"]:
            ended = box.outcome(run["task"])
            if run["asked"] and ended["state"] == "open":  # taken up after a restart
                raise Waits
            result.update(state=ended["state"], why=why or ended["why"], task=ended["task"])
            if ended["file"]:
                text = redact.text(Path(ended["file"]).read_text(encoding="utf-8", errors="replace"))
                result["attached"] = f"{name}-{run['day']}-RCA.md"
                (self._folder(name, run["day"]) / result["attached"]).write_text(text, encoding="utf-8")
                result.update(flownight.read(text, jobs, [flowreport.key_of(job) for job in wrong]))
                if not result["causes"] and not result["why"]:
                    result["why"] = "no_form"
                elif not result["why"] and not run["asked"] and new:
                    result["why"] = "late"
        self._keep(name, run, step["id"], result)
        self._note(name, asked=False)

    def _once_more(self, run: Dict[str, Any], new: List[Dict[str, Any]], facts: Dict[str, Any], left: float) -> str:
        """The second message, with its facts in a file of the task's folder. Returns why it did not go."""
        task = self.board.eventbox.outcome(run["task"])
        place = Path(task["file"]).parent / "REF" / "attached"
        place.mkdir(parents=True, exist_ok=True)
        atomic_write(place / "night-2.json", facts)
        return self.board.eventbox.run_again(run["task"], flownight.next_message("REF/attached/night-2.json", new, left))

    def night_of(self, name: str, run: Dict[str, Any], flow: Dict[str, Any]) -> Dict[str, Any]:
        """The night as it is kept now, for the page: `{"jobs", "result", "night"}`; {} when nothing was asked yet."""
        jobs: List[Dict[str, Any]] = []
        result: Dict[str, Any] = {}
        for step in flow["steps"]:
            try:
                kept = self._kept(name, run, step["id"]) if step["kind"] in ("status", "investigate") else None
            except StepFailed:
                continue
            if step["kind"] == "status":
                jobs += [dict({"seen_at": kept["at"]}, **job) for job in kept["jobs"]]
            elif kept:
                result = kept
        return {"jobs": jobs, "result": result, "night": flownight.grouped(jobs, result, self._left(run))} if jobs else {}

    def _do_render(self, name: str, run: Dict[str, Any], step: Dict[str, Any]) -> None:
        result: Dict[str, Any] = {}
        for one in step["with"].get("causes") or []:
            result = self._kept(name, run, one)
        flow, jobs = flows.find(self.root, name) or {}, self._jobs(name, run, step)
        text = flowreport.render(str(flow.get("title") or name), jobs, flownight.grouped(jobs, result, self._left(run)), result, run["since"], run["until"], flows.template(self.root, step))
        folder = self._folder(name, run["day"])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{step['id']}.md").write_text(redact.text(text), encoding="utf-8")
        self._keep(name, run, step["id"], {"file": f"{step['id']}.md", "attach": [result["attached"]] if result.get("attached") else []})

    def _do_post(self, name: str, run: Dict[str, Any], step: Dict[str, Any]) -> None:
        """One write, judged by the gate as any other; the person allowed this flow to make it, so it gets the pass an approval leaves. The program tells a second try by the reference."""
        (source,) = step["with"]["file"]
        report = self._kept(name, run, source)
        folder = self._folder(name, run["day"]).resolve()
        where, command = flows.post(self.root, step, f"{name}-{run['day']}", folder / report["file"], [folder / one for one in report["attach"]])
        self._allowed(name)  # looked at again right before the write
        passed, call, why = watches.judged_as(self.root, command, folder, write=True)
        if not passed or call.system != where["connection"]:
            raise StepFailed("flows.why.gate", self._words(why) if why else "")
        writepass.leave(self.root, call.call.split(" ", 1)[0], call.argv, "flow")
        run_it = self.runner or watches.identity_runner(self.root, folder, call.system) or watches.default_runner(self.root, folder)
        code, output = run_it(command)
        if code != 0:
            raise StepFailed("flows.why.post", (output or "").strip(), item=f"{where['label']} {where['item']}")
        self._note(name, sent_at=self.clock())

    def _keep_day(self, name: str, flow: Dict[str, Any]) -> None:
        """One line for the row of mornings: whether that night was fine."""
        run = self._run_of(name)
        seen = self.night_of(name, run, flow)
        n = flowreport.headline(seen["night"]) if seen else {}
        fine = bool(n) and not (n["causes"] or n["loose"] or n["unseen"])
        with self._state(name) as state:
            days = {day: one for day, one in (state.get("days") or {}).items() if day != run["day"]}
            days[run["day"]] = {"fine": fine, "causes": n.get("causes", 0), "hit": n.get("hit", 0), **{key: n.get(key, 0) for key in ("loose", "unseen", "open")}}
            state["days"] = {day: days[day] for day in sorted(days)[-KEPT:]}

    def _trim(self, name: str) -> None:
        folder = runtime_dir(self.root) / "flows" / name
        for old in sorted(path for path in folder.iterdir() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", path.name))[:-KEPT]:
            shutil.rmtree(str(old), ignore_errors=True)

    # -- the person --

    def act(self, name: str, op: str) -> Dict[str, Any]:
        """`allow` (this file, as it is now), `stop`, `run` (now, from the beginning) or `again` (from the step that failed)."""
        flow = flows.find(self.root, name)
        if flow is None or op not in OPS:
            return {"ok": False, "why": "flows.act.gone"}
        if op == "stop":
            with self._state(name) as state:
                state.update(allowed="", allowed_at=0)
            return {"ok": True}
        if flow["why"]:
            return {"ok": False, "why": flow["why"], "values": flow["values"]}
        now = self.clock()
        if op == "allow":
            with self._state(name) as state:
                state.update(allowed=flow["digest"], allowed_at=now)
            return {"ok": True}
        if self._read()["flows"].get(name, {}).get("allowed") != flow["digest"]:
            return {"ok": False, "why": "flows.why.changed"}
        run = self._run_of(name)
        if self.busy() or run.get("state") == "waiting":
            return {"ok": False, "why": "flows.act.busy"}
        if op == "again" and run.get("state") == "failed" and self._goes_on(flows.folder(self.root) / f"{name}.json", self._read()["flows"].get(name, {}), run, now):
            self._start(name, dict(run, state="running", why="", detail="", values={}))
        else:
            self._start(name, self._fresh(flows.night(self.timed(flow["on"], self._read()["flows"].get(name, {})), now), now, "person", run))
        return {"ok": True}

    def set_time(self, name: str, at: Any) -> Dict[str, Any]:
        """The time of the morning the person of this computer chose; it changes no file of the company and nothing of what was allowed."""
        flow = flows.find(self.root, name)
        if flow is None or not flow["on"]:
            return {"ok": False, "why": "flows.act.gone"}
        if not sources.clock_ok(at) or not flows.on_ok(dict(flow["on"], at=at)):
            return {"ok": False, "why": "flows.act.time" if "until" in flow["on"] else "flows.act.clock", "values": {"until": flow["on"].get("until", "")}}
        with self._state(name) as state:
            state["at"] = "" if at == flow["on"]["at"] else at
        return {"ok": True}

    def page(self) -> List[Dict[str, Any]]:
        """Every flow with what is allowed and its latest run, for `flowpage`."""
        kept = self._read()["flows"]
        out = []
        for path in flows.files(self.root):
            flow = flows.load(self.root, path)
            state = kept.get(path.stem) or {}
            allowed = str(state.get("allowed") or "")
            jobs = 0
            for step in flow["steps"]:
                if step["kind"] == "status":
                    jobs += sum(len(row["names"]) for row in flows.rows(self.root, step))
            run = state.get("run") or {}
            out.append({"on": self.timed(flow["on"], state), "days": state.get("days") or {}, "seen": self.night_of(path.stem, run, flow) if run else {},
                        "name": flow["name"], "title": flow["title"], "why": flow["why"], "values": flow["values"], "steps": [{"id": one["id"], "kind": one["kind"], "use": one["use"]} for one in flow["steps"]], "jobs": jobs,
                        "targets": [{key: one[key] for key in ("connection", "item", "url", "label")} for one in flow["targets"]],
                        "allowed": "no" if not allowed else "yes" if allowed == flow["digest"] else "changed", "run": run, "busy": self.busy()})
        return out
