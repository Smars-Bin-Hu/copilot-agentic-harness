"""Runs the flows of the company (`core/flows.py`): a run a night for each flow the person of this computer allowed, one step after the other, each result kept on disk.

`follow` is the cheap pass of the board's sweep: it starts the flows whose time has come, takes up a run a restart cut off at the step where it stood, and sends the report again whenever one of the
investigations it named as open ends. The steps themselves run on a thread of their own, one flow at a time. A step that fails stops the run and says why; the person's Try again goes
on from that step. What was sent before is found by its reference (`provides.report_post`), so no step has to know whether an earlier try reached the item.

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

from . import flowreport

KEPT = 30  # the days of results kept for each flow
OUTPUT_CHARS = 300  # of what a failed command said
CANNOT_ASK = ("sources.exit", "sources.run", "sources.empty", "sources.not_json", "sources.too_big")  # the server was asked and gave no answer: its jobs are unknown, and the report says so
OPS = ("allow", "stop", "run", "again")


class StepFailed(Exception):
    def __init__(self, why: str, detail: str = "", **values: Any) -> None:
        super().__init__(why)
        self.why, self.detail, self.values = why, detail, values


class FlowBox:
    def __init__(self, board: Any, runner: Optional[Callable[[str], Tuple[Optional[int], str]]] = None, clock: Optional[Callable[[], float]] = None) -> None:
        self.board = board
        self.root = Path(board.root)
        self.runner = runner
        self.clock = clock or time.time
        self.version = 0  # grows at each write: the pages that show a flow are worked out again
        self.thread: Optional[threading.Thread] = None
        self._mutex = threading.RLock()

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

    def _hours(self, now: float) -> sources.Hours:
        return sources.hours(sources.settings(self.root), now)

    def busy(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def follow(self, now: Optional[float] = None) -> None:
        """Starts at most one run: the next one comes with a later pass. A folder without flows costs one look at it."""
        listed = flows.files(self.root)
        if not listed or self.busy() or not self.file.exists():  # nothing was ever allowed here
            return
        now = self.clock() if now is None else now
        hours = self._hours(now)
        kept = self._read()["flows"]
        for path in listed:
            state = kept.get(path.stem) or {}
            run = state.get("run") or {}
            if not state.get("allowed"):
                continue
            if run.get("state") == "running":  # cut off by a restart
                return self._start(path.stem, run)
            if not hours.open and hours.until > float(state.get("allowed_at") or 0) and (run.get("day") != hours.day or run.get("early")):
                return self._start(path.stem, self._fresh(hours, now, "clock"))
            if run.get("state") == "done" and run.get("open") and run.get("day") == hours.day and self._one_ended(run):
                return self._start(path.stem, dict(run, state="running", step=run["causes"], open=[], again=True))

    def _fresh(self, hours: sources.Hours, now: float, by: str) -> Dict[str, Any]:
        since = hours.since or time.mktime(time.strptime(hours.day, "%Y-%m-%d"))  # hours that are the whole day begin at midnight
        return {"day": hours.day, "state": "running", "step": "", "since": since, "until": now, "by": by, "early": hours.open, "digest": "", "open": [], "why": ""}

    def states(self) -> Dict[str, Dict[str, Any]]:
        """What is kept of each flow, without looking at its file."""
        return dict(self._read()["flows"])

    def _one_ended(self, run: Dict[str, Any]) -> bool:
        """Has one of the investigations the report calls open ended? A report does not wait for the last of them: one that hangs would keep the others from the reader."""
        return any(self.board.eventbox.cause_of(*one, run["day"])["state"] != "open" for one in run["open"])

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
                run.update(step="", digest=flow["digest"])
                shutil.rmtree(str(self._folder(name, run["day"])), ignore_errors=True)
            ids = [one["id"] for one in flow["steps"]]
            at = ids.index(run["step"]) if run.get("step") in ids else 0
            for step in flow["steps"][at:]:
                self._note(name, step=step["id"], digest=run["digest"])
                getattr(self, "_do_" + step["kind"])(name, self._run_of(name), step)
            self._note(name, state="done", step="", ended_at=self.clock(), why="", detail="", values={})
            self._trim(name)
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

    def _do_status(self, name: str, run: Dict[str, Any], step: Dict[str, Any]) -> None:
        now = self.clock()
        minutes = max(1, int((now - run["since"]) // 60) + 1)
        jobs: List[Dict[str, Any]] = []
        asked = []
        for row in flows.rows(self.root, step):
            found = sources.status(self.root, row, minutes, self.runner)
            if not found["ok"] and found["why"] not in CANNOT_ASK:  # the settings are wrong, or the gate does not pass the query: nothing was asked
                raise StepFailed("flows.why.ask", self._words(found["why"]) + " " + found["detail"], connection=row["connection"])
            asked.append({"connection": row["connection"], "ok": found["ok"], "why": found["why"], "detail": found["detail"]})
            jobs += [dict(job, connection=row["connection"], env=row["env"]) for job in found["jobs"]]
        self._keep(name, run, step["id"], {"at": now, "asked": asked, "jobs": jobs})

    @staticmethod
    def _words(why: str) -> str:
        from core.messages import text  # the reason of a source, in the board's language

        return text("events.gate." + why[len("job."):] if why.startswith("job.") else why)

    def _do_causes(self, name: str, run: Dict[str, Any], step: Dict[str, Any]) -> None:
        folder = self._folder(name, run["day"])
        found: Dict[str, Any] = {}
        still = []
        for job in self._jobs(name, run, step):
            if not flowreport.failed(job):
                continue
            cause = self.board.eventbox.cause_of(job["connection"], job["name"], job["failed_id"], run["day"])
            if cause["state"] == "open":
                still.append([job["connection"], job["name"], job["failed_id"]])
            elif cause["file"]:  # what an open investigation has written so far is a draft: not read, not attached
                text = redact.text(Path(cause["file"]).read_text(encoding="utf-8", errors="replace"))
                slug = re.sub(r"[^a-z0-9]+", "-", job["name"].lower()).strip("-")[:40] or "job"
                cause["attached"] = f"{slug}-{job['connection']}-{re.sub(r'[^A-Za-z0-9-]', '', cause.get('run') or job['failed_id'])[:20] or len(found) + 1}-RCA.md"
                (folder / cause["attached"]).write_text(text, encoding="utf-8")
                cause["sections"] = flowreport.sections(text)
            found[flowreport.key_of(job)] = cause
        self._keep(name, run, step["id"], found)
        self._note(name, open=still, causes=step["id"])

    def _do_render(self, name: str, run: Dict[str, Any], step: Dict[str, Any]) -> None:
        causes: Dict[str, Any] = {}
        for one in step["with"].get("causes") or []:
            causes.update(self._kept(name, run, one))
        flow = flows.find(self.root, name) or {}
        text = flowreport.render(str(flow.get("title") or name), self._jobs(name, run, step), causes, run["since"], run["until"], flows.template(self.root, step))
        folder = self._folder(name, run["day"])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{step['id']}.md").write_text(redact.text(text), encoding="utf-8")
        self._keep(name, run, step["id"], {"file": f"{step['id']}.md", "attach": sorted(cause["attached"] for cause in causes.values() if cause.get("attached"))})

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
        if self.busy():
            return {"ok": False, "why": "flows.act.busy"}
        run = self._run_of(name)
        if op == "again" and run.get("state") == "failed":
            self._start(name, dict(run, state="running", why="", detail="", values={}))
        else:
            self._start(name, self._fresh(self._hours(now), now, "person"))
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
            out.append({"name": flow["name"], "title": flow["title"], "why": flow["why"], "values": flow["values"], "steps": [{"id": one["id"], "kind": one["kind"], "use": one["use"]} for one in flow["steps"]], "jobs": jobs,
                        "targets": [{key: one[key] for key in ("connection", "item", "url", "label")} for one in flow["targets"]],
                        "allowed": "no" if not allowed else "yes" if allowed == flow["digest"] else "changed", "run": state.get("run") or {}, "busy": self.busy()})
        return out
