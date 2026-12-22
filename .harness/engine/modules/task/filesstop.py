"""The files the agent wrote in this prompt, judged at Stop (the files push).

The board sees a problem in a task file at once (REQ.md still holds template text, a plan edited after its approval, a guide with no part for the environment
the person is sent to) and the person is refused a step; the agent only learns it at the start of the next prompt, one wasted round later. Here the agent is told
once per prompt, at Stop, in one block with one line per problem: the file, what is wrong, how to fix it.

Only files written in this prompt are judged: the edit tools record them (`relay["docs"]`, see `doc_of`); a file written by a shell command is found by its time
(not before the prompt began, `relay["at"]`). The seven checks:

  1. REQ.md holds template text (`tasks.req_unfilled_sections`), in every tier.
  2. PLAN.md was written after its approval, or REQ.md after the person confirmed it: the approval lapsed. Not after a delivery.
  3. A hand-over of tests waits for an environment that TEST-GUIDE.md has no part for (`task handoff tests` refuses this itself; this is the backup).
  4. DEV/ or COMMIT-MESSAGE.md changed after the promote dry run: its plan no longer holds. Looked at by time first; only a file newer than the dry run makes the
     plan again (`task.make_plan` runs git).
  5. "Autorun after the plan is approved" is set and PLAN.md or TODO.md was written, but the run could not start for what the agent can write.
  6. PLAN.md was written and TODO.md holds no step: the plan step asks for both, and with no step a worker has nothing to take and a new session nothing to go on with (a fix task
     on a work PC was approved and built with TODO.md still the template, 2026-12-18). Check 5 says it instead while "Autorun after the plan is approved" is set.
  7. A test task: what a run gave was saved (`TEST/steps-<ENV>.md`, `TEST/given.txt`, `TEST/ran.txt`) and no results file of that environment is newer, so
     `task test record` did not run and the Test tab shows nothing of it. The rule is in the skill, but a long run loses it when the chat is compacted (2026-12-17).

Nothing is said for a delivered task, a run that is on, a turn that asks the person a question, or with `files_reminder` off (`policy.py`).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import messages, procenv, tasks
from core.paths import cli_command, repo_root

from . import commitmsg, taskstages

DOCS = {tasks.REQ_FILE.lower(): "req", tasks.PLAN_NAME.lower(): "plan", taskstages.GUIDE.lower(): "guide", commitmsg.FILE.lower(): "commit", tasks.TODO_FILE.lower(): "todo"}
TEMPLATE_FOLDER = Path(".harness") / "contracts" / "templates" / "task"
LANGUAGES = ("en", "zh")


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def doc_of(name: str, relative: str) -> str:
    """Which file of the task a write was, by its path relative to the repository (lower case): `req`, `plan`, `guide`, `commit`, `todo`, `dev` (anything under DEV/), or empty."""
    prefix = name.lower().rstrip("/") + "/"
    if not relative.startswith(prefix):
        return ""
    rest = relative[len(prefix):]
    return "dev" if rest.startswith(tasks.DEV_NAME.lower() + "/") else DOCS.get(rest, "")


def _stamp(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _epoch(text: Any) -> float:
    """An ISO moment of the task's records as seconds, 0 when it is not one."""
    try:
        moment = datetime.fromisoformat(str(text))
        return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).timestamp()
    except (TypeError, ValueError):
        return 0.0


def _templates(root: Path, name: str) -> List[str]:
    found = []
    for folder in ("", messages.language(), messages.DEFAULT_LANGUAGE, *LANGUAGES):
        for base in (root, repo_root()):
            try:
                found.append((base / TEMPLATE_FOLDER / folder / name).read_text(encoding="utf-8"))
            except OSError:
                continue
    return found


def untouched(root: Path, task: str, name: str) -> bool:
    """The file is the template as `task new` made it, in either language (a shell write that did not change it; a task made in this prompt has its template written in it)."""
    from . import task as task_ops, tasklife

    try:
        text = (tasks.task_dir(root, task) / name).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return False
    mine = "\n".join(text.replace("\r\n", "\n").split("\n")).strip()
    values = {"name": task_ops.name_of(task)}
    return any(mine == tasklife.fill(item, values).replace("\r\n", "\n").strip() for item in _templates(root, name))


def written(root: Path, task: str, state: Dict[str, Any]) -> set:
    """The files of the task written in this prompt: what the edit tools recorded, and the files whose time is not before the prompt began (a shell write). `dev` is only by the record here;
    a check that needs DEV/ looks at its files itself."""
    found = set(state.get("docs") or [])
    since = float(state.get("at") or 0)
    folder = tasks.task_dir(root, task)
    if since:
        for file, doc in ((tasks.REQ_FILE, "req"), (tasks.PLAN_NAME, "plan"), (taskstages.GUIDE, "guide"), (commitmsg.FILE, "commit"), (tasks.TODO_FILE, "todo")):
            if doc not in found and _stamp(folder / file) >= since and not untouched(root, task, file):
                found.add(doc)
    return found


def req_template(root: Path, task: str) -> List[str]:
    if (tasks.read(root, task) or {}).get("kind") in tasks.NO_REQ_KINDS:  # a fix confirms no requirement: nobody is told one is ready
        return []
    sections = [heading for heading, _count in tasks.req_unfilled_sections(root, task)]
    if not sections:
        return []
    return [say("files.req.template", req=f"{task}/{tasks.REQ_FILE}", sections=", ".join(item for item in sections if item) or tasks.REQ_FILE)]


def lapsed(root: Path, task: str, data: Dict[str, Any], docs: set) -> List[str]:
    """The approval of the plan or the confirmation of the requirement no longer holds after a write of the file in this prompt."""
    from . import task as task_ops

    out: List[str] = []
    plan_was = bool((data.get("plan") or {}).get("approved_sha256"))
    plan_lapsed = plan_was and data.get("kind") != "test" and not tasks.plan_approved(root, task, data)  # a test task writes nothing back: its plan is not asked for
    if "req" in docs and tasks.needs_req(data) and task_ops.req_state(root, task) == "changed":  # an RCA the person confirmed anyway: nothing waits for it again
        also = say("files.lapsed.req.plan") if plan_lapsed and "plan" not in docs else ""
        out.append(say("files.lapsed.req", req=f"{task}/{tasks.REQ_FILE}", plan=also))
    if "plan" in docs and plan_lapsed:
        out.append(say("files.lapsed.plan", plan=f"{task}/{tasks.PLAN_NAME}"))
    return out


def guide_part(root: Path, task: str, data: Dict[str, Any], docs: set, since: float) -> List[str]:
    """The task waits for the person's tests in an environment and the guide has no part for it (this prompt wrote the guide or made the hand-over)."""
    handoff = data.get("handoff") if isinstance(data.get("handoff"), dict) else {}
    env = str(handoff.get("env") or "").strip()
    if handoff.get("what") != "tests" or not env:
        return []
    if "guide" not in docs and not (since and _epoch(handoff.get("since")) >= since):
        return []
    guide = taskstages.read(tasks.task_dir(root, task) / taskstages.GUIDE)
    if taskstages.guide_parts(guide, [env]).get(env.upper(), "").strip():
        return []
    return [say("files.guide.part", guide=f"{task}/{taskstages.GUIDE}", env=env.upper())]


def promote_stale(root: Path, task: str, data: Dict[str, Any], docs: set, since: float) -> List[str]:
    """DEV/ or COMMIT-MESSAGE.md changed after the dry run. Time first (one stat for each file); the plan is made again (git) only when a file is newer than the dry run."""
    from . import task as task_ops

    record = data.get("promote") if isinstance(data.get("promote"), dict) else {}
    at = _epoch(record.get("at"))
    if record.get("state") != "dry_run" or not at or not record.get("plan_sha256"):
        return []
    floor_dev = at if "dev" in docs else max(at, since)  # a file the edit tools wrote counts from the dry run; any other only when it was touched in this prompt
    floor_commit = at if "commit" in docs else max(at, since)
    newer = _stamp(tasks.task_dir(root, task) / commitmsg.FILE) > floor_commit
    if not newer:
        try:
            newer = any(_stamp(path) > floor_dev for _key, path in task_ops.dev_files(root, task))
        except OSError:
            return []
    if not newer:
        return []
    try:
        with procenv.using({**procenv.environ(), "GIT_OPTIONAL_LOCKS": "0"}, procenv.cwd()):  # a Stop hook only looks: `git status` must not refresh the index of the person's repository
            same = task_ops.make_plan(root, task, data)["plan_sha256"] == record["plan_sha256"]
        if same:
            return []
    except Exception:  # noqa: BLE001 - a plan that cannot be made is the promote's to say; a reminder is not worth a failed Stop
        return []
    return [say("files.promote.stale", task=task)]


def autorun_need(root: Path, task: str, data: Dict[str, Any], docs: set) -> List[str]:
    """"Autorun after the plan is approved" is set, the agent wrote the plan or the steps, and what it can write is still missing. The approval is the person's: not named."""
    from . import autorun, tasklife, task as task_ops

    if not data.get(tasklife.AUTORUN_PLAN_KEY) or not ({"plan", "todo"} & docs):
        return []
    found = autorun.needs(root, task, data)
    missing = []
    if "plan" in found:
        missing.append(say("files.autorun.plan"))
    if "todo" in found:
        missing.append(say("files.autorun.todo", todo=f"{task}/{tasks.TODO_FILE}", task=task_ops.name_of(task)))
    return [say("files.autorun.need", missing="; ".join(missing))] if missing else []


def todo_no_steps(root: Path, task: str, data: Dict[str, Any], docs: set) -> List[str]:
    """The plan was written in this prompt and TODO.md has no step line (the template's `<step 1>` is none). Not for a task with no TODO.md, not for a test task (it writes nothing back: its plan is not asked for),
    and not while autorun is armed: `autorun_need` says it there."""
    from core import autorunfiles
    from . import tasklife

    if "plan" not in docs or data.get("kind") == "test" or data.get(tasklife.AUTORUN_PLAN_KEY) or not (tasks.task_dir(root, task) / tasks.TODO_FILE).is_file():
        return []
    if not tasks.plan_digest(root, task) or autorunfiles.steps_of(root, task):
        return []
    return [say("files.todo.empty", plan=f"{task}/{tasks.PLAN_NAME}", todo=f"{task}/{tasks.TODO_FILE}")]


def plan_conns(root: Path, task: str, data: Dict[str, Any], docs: set) -> List[str]:
    """The plan was written in this prompt and has no readable `Connections:` line (`planconns.read`): the line is written with `task conns`. Not for a test task (its plan is not asked for)."""
    from . import planconns, task as task_ops

    if "plan" not in docs or data.get("kind") == "test" or not tasks.plan_digest(root, task):
        return []
    found = planconns.read(root, task)
    if found["state"] in ("ok", "none"):
        return []
    bad = "; ".join(f"`{part}`" for part in found["bad"])
    return [say("files.plan.conns", task=task, name=task_ops.name_of(task), plan=f"{task}/{tasks.PLAN_NAME}", bad=say("files.plan.conns.bad", bad=bad) if bad else "")]


def test_unrecorded(root: Path, task: str, data: Dict[str, Any], since: float) -> List[str]:
    """A test task saved what a run gave in this prompt and recorded no run of that environment after it. An environment the user skipped (`--skipped`) is not looked for. A steps file names its environment (`steps-IST.md`); given.txt and
    ran.txt name none: theirs is the one handed over to the person, else the first that has not passed. One stat for each file first: the guide is read only when one is new."""
    if data.get("kind") != "test" or not since:
        return []
    folder = tasks.task_dir(root, task) / "TEST"
    steps = [path for path in sorted(folder.glob("steps-*.md")) if _stamp(path) >= since] if folder.is_dir() else []
    given = [path for path in (folder / "given.txt", folder / "ran.txt") if _stamp(path) >= since]
    if not steps and not given:
        return []
    _guide, envs, found = taskstages.test_results(root, task)
    results = taskstages.env_files(root, task, envs)
    skips = taskstages.skipped(data, envs, found)  # skipped on the user's word: nothing was run to record
    newest = lambda env: max((_stamp(path) for path in results.get(env, [])), default=0.0)  # noqa: E731
    guide = f"{task}/{taskstages.GUIDE}"
    out: List[str] = []
    for path in steps:
        env = taskstages.env_of("results-" + path.stem[len("steps-"):], envs)
        if env and env not in skips and newest(env) < _stamp(path):
            out.append(say("files.test.steps", file=f"{task}/TEST/{path.name}", env=env, guide=guide))
    if given:
        handed = data.get("handoff") if isinstance(data.get("handoff"), dict) else {}
        env = str(handed.get("env") or "").upper() or next((name.upper() for name in envs if (found.get(name.upper()) or ("",))[0] != "PASS" and name.upper() not in skips), "")
        if env and env not in skips and newest(env) < max(_stamp(path) for path in given):
            out.append(say("files.test.given", files=", ".join(f"{task}/TEST/{path.name}" for path in given), env=env, guide=guide,
                           given=f"{task}/TEST/given.txt", ran=f" --ran-file {task}/TEST/ran.txt" if (folder / "ran.txt").is_file() else ""))  # no ran.txt: the record refuses a file that is not there
    return out


def problems(root: Path, task: str, data: Dict[str, Any], state: Dict[str, Any]) -> List[str]:
    """One line for each problem of the files written in this prompt, in the order of the seven checks."""
    docs = written(root, task, state)
    since = float(state.get("at") or 0)
    out: List[str] = []
    if "req" in docs:
        out += req_template(root, task)
    out += lapsed(root, task, data, docs)
    out += guide_part(root, task, data, docs, since)
    out += promote_stale(root, task, data, docs, since)
    out += autorun_need(root, task, data, docs)
    out += todo_no_steps(root, task, data, docs)
    out += plan_conns(root, task, data, docs)
    out += test_unrecorded(root, task, data, since)
    return out
