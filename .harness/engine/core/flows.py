"""Flows of the company: `company/flows/<name>.json`, read and checked. A flow is a fixed list of steps the board runs by itself; nobody chooses the next one and no step holds a script.

A step says which part it uses. A part is `<pack>/<source>` (a source that answers `status`, `core/sources.py`), `<pack>/report-post` (the pack's `provides.report_post`) or one of the
harness's own: `harness/causes` (the root causes the night's tasks found) and `harness/render` (the report). This module knows no tool: it asks the packs. What a step gives has a type
(`GIVES`), and a step may only take what an earlier one gives (`TAKES`), so a flow that cannot run is refused before it starts.

A flow that writes outside runs only when the person of this computer allowed it, and only as it was then: `digest` covers the file, its template and the connection it writes with. The file
is shared by everyone who has the knowledge base; the account it would write with is this person's.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import connections, sources, targets, toolpacks

FOLDER = "flows"
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
STEP_ID = re.compile(r"^[a-z][a-z0-9_-]{0,30}$")
STEPS_MAX = 20
TITLE_CHARS = 100
KEYS = {"name", "title", "on", "steps"}
STARTS = {"hours": ("end",)}  # what starts a flow by itself
GIVES = {"status": "runs", "causes": "causes", "render": "report", "post": "posted"}
TAKES = {  # kind of step -> input -> (the type of an earlier step's result, or "text" / "names" for a plain value; must it be there)
    "status": {"connection": ("text", False), "names": ("names", False)},
    "causes": {"runs": ("runs", True)},
    "render": {"runs": ("runs", True), "causes": ("causes", False), "template": ("text", False)},
    "post": {"connection": ("text", True), "item": ("text", True), "file": ("report", True)},
}
OWN = {"harness/causes": "causes", "harness/render": "render"}
POST = "report-post"


class FlowError(Exception):
    def __init__(self, key: str, /, **values: Any) -> None:
        super().__init__(key)
        self.key, self.values = key, values


def folder(root: Path) -> Optional[Path]:
    company = targets.company_folder(root)
    return company / FOLDER if company is not None else None


def files(root: Path) -> List[Path]:
    """The flow files, by name. Cheap: one look at one folder."""
    place = folder(root)
    try:
        return sorted(path for path in place.iterdir() if path.suffix == ".json") if place is not None else []
    except OSError:
        return []


def _kind(root: Path, use: Any, declared: Dict[str, Dict[str, Any]]) -> str:
    if not isinstance(use, str):
        return ""
    if use in OWN:
        return OWN[use]
    if use.endswith("/" + POST):
        return "post"
    return "status" if (declared.get(use) or {}).get("answers") == "status" else ""


def _step(root: Path, number: int, raw: Any, declared: Dict[str, Dict[str, Any]], given: Dict[str, str]) -> Dict[str, Any]:
    where = str(number)
    if not isinstance(raw, dict) or set(raw) - {"id", "use", "with"} or not isinstance(raw.get("id"), str) or not STEP_ID.fullmatch(raw["id"]) or raw["id"] in given:
        raise FlowError("flows.bad.step", step=where)
    where = raw["id"]
    kind = _kind(root, raw.get("use"), declared)
    if not kind:
        raise FlowError("flows.bad.use", step=where, use=str(raw.get("use"))[:80])
    values = raw.get("with", {})
    takes = TAKES[kind]
    if not isinstance(values, dict) or set(values) - set(takes):
        raise FlowError("flows.bad.with", step=where, known=", ".join(takes))
    out: Dict[str, Any] = {}
    for key, (wanted, needed) in takes.items():
        value = values.get(key)
        if value is None:
            if needed:
                raise FlowError("flows.bad.missing", step=where, key=key)
            continue
        if wanted == "text":
            if not isinstance(value, str) or not value.strip() or len(value) > 200:
                raise FlowError("flows.bad.missing", step=where, key=key)
        elif wanted == "names":
            if not isinstance(value, list) or not 1 <= len(value) <= sources.NAMES_MAX or not all(sources._name_ok(one) for one in value):  # noqa: SLF001
                raise FlowError("sources.row.names")
        else:
            value = value if isinstance(value, list) and wanted == "runs" else [value]
            if not value or not all(isinstance(one, str) and given.get(one) == wanted for one in value):
                raise FlowError("flows.bad.from", step=where, key=key, wanted=wanted)
        out[key] = value
    return {"id": where, "kind": kind, "use": raw["use"], "with": out}


def rows(root: Path, step: Dict[str, Any], declared: Optional[Dict[str, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """What a `status` step asks: one row for each connection, as `sources.status` takes it. Without `names` they are the jobs of the watch list: one list of jobs, not two."""
    declared = sources.declared(root) if declared is None else declared
    alias, names = step["with"].get("connection"), step["with"].get("names")
    if alias and names:
        found = {alias: list(names)}
    else:
        found = {}
        kind = (declared.get(step["use"]) or {}).get("type")
        for row in sources.watch_rows(root):
            if row["ok"] and (declared.get(row["source"]) or {}).get("type") == kind and (not alias or row["connection"] == alias):
                mine = found.setdefault(row["connection"], [])
                mine.extend(name for name in row["names"] if name not in mine)
        if names:
            found = {one: list(names) for one in found}
    envs = {name: str(server.get("env") or "") for name, server in connections.listed(root).items()}
    return [{"key": f"{step['use']}|{one}|{at}", "source": step["use"], "connection": one, "env": envs.get(one, ""), "names": listed[at:at + sources.NAMES_MAX], "ok": True, "why": ""}
            for one, listed in found.items() for at in range(0, len(listed), sources.NAMES_MAX)]


def target(root: Path, step: Dict[str, Any]) -> Dict[str, Any]:
    """Where a `post` step writes: `{"connection", "item", "url", "label", "spec", "fields"}`. Raises FlowError when it cannot."""
    alias, item = step["with"]["connection"], step["with"]["item"]
    server = connections.listed(root).get(alias)
    kind = connections.types(root).get(str(server.get("type"))) if server else None
    if not server or not kind:
        raise FlowError("flows.bad.connection", step=step["id"], connection=alias[:80])
    spec = toolpacks.report_post(root, str(server["type"]))
    if spec is None or step["use"] != f"{spec['pack']}/{POST}":
        raise FlowError("flows.bad.use", step=step["id"], use=step["use"][:80])
    if not re.fullmatch(spec["id"], item):
        raise FlowError("flows.bad.item", step=step["id"], item=item[:80])
    fields = sources._values(kind, server, {}, alias)  # noqa: SLF001
    url = re.sub(r"\{(\w+)\}", lambda hole: item if hole.group(1) == "id" else fields.get(hole.group(1), ""), spec["url"])
    return {"connection": alias, "item": item, "url": url if url.startswith("https://") else "", "label": spec["label"], "spec": spec, "fields": fields}


def _template(root: Path, name: str) -> Path:
    place = folder(root)
    path = toolpacks._inside(place, name) if place is not None else None  # noqa: SLF001
    if path is None or path.suffix != ".md" or not path.is_file() or place.resolve() not in path.resolve().parents:
        raise FlowError("flows.bad.template", template=name[:80])
    return path


def load(root: Path, path: Path) -> Dict[str, Any]:
    """`{"name", "title", "steps", "targets", "digest", "why", "values"}`; `why` is a message key when the flow cannot run, with the values of the message."""
    out: Dict[str, Any] = {"name": path.stem, "title": path.stem, "steps": [], "targets": [], "digest": "", "why": "", "values": {}}
    try:
        try:
            raw = path.read_bytes()
            data = json.loads(raw.decode("utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            raise FlowError("flows.bad.file") from None
        if not isinstance(data, dict) or set(data) - KEYS or data.get("name") != path.stem or not NAME.fullmatch(path.stem):
            raise FlowError("flows.bad.form", known=", ".join(sorted(KEYS)))
        title = data.get("title", path.stem)
        if not sources._name_ok(title) or len(title) > TITLE_CHARS:  # noqa: SLF001
            raise FlowError("flows.bad.form", known=", ".join(sorted(KEYS)))
        out["title"] = title
        on = data.get("on")
        if not isinstance(on, dict) or len(on) != 1 or any(key not in STARTS or value not in STARTS[key] for key, value in on.items()):
            raise FlowError("flows.bad.on")
        listed = data.get("steps")
        if not isinstance(listed, list) or not 1 <= len(listed) <= STEPS_MAX:
            raise FlowError("flows.bad.steps", most=STEPS_MAX)
        declared = sources.declared(root)
        given: Dict[str, str] = {}
        mark = [raw]
        for number, one in enumerate(listed, 1):
            step = _step(root, number, one, declared, given)
            given[step["id"]] = GIVES[step["kind"]]
            if step["kind"] == "status" and not rows(root, step, declared):
                raise FlowError("flows.bad.nojobs", step=step["id"])
            if step["kind"] == "render" and "template" in step["with"]:
                mark.append(_template(root, step["with"]["template"]).read_bytes())
            if step["kind"] == "post":
                where = target(root, step)
                out["targets"].append(where)
                mark.append(json.dumps([where["connection"], where["item"], where["fields"], where["spec"]["command"], where["spec"]["attach"]], sort_keys=True).encode("utf-8"))
            out["steps"].append(step)
        out["digest"] = hashlib.sha256(b"\0".join(hashlib.sha256(one).digest() for one in mark)).hexdigest()
    except FlowError as error:
        out.update(why=error.key, values=error.values, steps=[], targets=[], digest="")
    except Exception as error:  # noqa: BLE001 - settings that cannot be read: the flow does not run, and says so
        out.update(why="flows.bad.broke", values={"error": type(error).__name__}, steps=[], targets=[], digest="")
    return out


def find(root: Path, name: str) -> Optional[Dict[str, Any]]:
    return next((load(root, path) for path in files(root) if path.stem == name), None)


def template(root: Path, step: Dict[str, Any]) -> str:
    """The company's layout of the report; "" when the flow names none."""
    name = step["with"].get("template")
    return _template(root, name).read_text(encoding="utf-8-sig") if name else ""


def post(root: Path, step: Dict[str, Any], ref: str, file: Path, attach: List[Path]) -> Tuple[Dict[str, Any], str]:
    """(where the step writes, the whole command). The paths are this board's own."""
    where = target(root, step)
    spec = where["spec"]
    command = spec["command"].format(conn=where["connection"], id=where["item"], ref=ref, file=file.as_posix())
    if spec["attach"]:
        command += "".join(" " + spec["attach"].format(file=one.as_posix()) for one in attach)
    return where, command
