"""Sample toolkit: the extractors of a SQL Server code base (database projects, SQL Agent job scripts, SSIS packages).

A toolkit is the part of the repository map that depends on the stack. It lives in `<knowledge base>/toolkit/`;
`harness kb map` calls the functions `toolkit.json` names, one file at a time:

    def <function>(text: str, context: dict) -> list[dict]

`text` is the file, decoded (UTF-8 or UTF-16 with a BOM). `context` holds `path`, `stem`, `folder` (the folder the file
is in), `repo`, `rule` (the entry of `extractors` in toolkit.json that chose the file), and one key per entry of
`markers`: here `db` (the nearest `.sqlproj` above the file) and `project` (the nearest `.dtproj`). Each object returned:

    {"id": "sp:Db.dbo.usp_load", "type": "sp", "name": "Db.dbo.usp_load", "line": 3, "dynamic": False,
     "refs": [{"kind": "calls" | "runs" | "reads" | "writes", "name": "dbo.usp_step", "db": "Db", "line": 9, "as": "package"}]}

A ref holds the name as written; `harness kb map` resolves names over all files (toolkit.json `names`: `sql`).
The contract is `.harness/contracts/kb/map.md`. This file uses the standard library only and imports nothing of the harness.

  tsql   `.sql`: CREATE PROCEDURE / VIEW / FUNCTION / TABLE / TRIGGER and what each body runs, reads and writes.
         A SQL Agent job script (`sp_add_job`, as SSMS scripts it) is read as a job: its steps run procedures and packages
  ssis   `.dtsx`: the SQL of Execute SQL tasks, the tables of data flow sources and destinations, child packages

A job or a package started by its name in a string (`sp_start_job @job_name = N'X'`, or a team's own wrapper named in
`by_name` of the rule in toolkit.json) is a use of that job or package. When the name is a variable, the object is
marked `dynamic`, like `EXEC(@sql)`, `sp_executesql` or a package from a variable: known only at run time.

`dynamic` also marks a job or a package that does something these functions do not read, so that the map never shows
less than the code does without saying so: a job step that is a command line or PowerShell, a Script task, SQL kept in
a file or set by an expression, a task of a kind not listed in KNOWN_TASKS. The lists are short on purpose: add what
your own files hold. Not read at all, and not marked: the order of steps and tasks and their conditions, whether a
job, a step or a task is switched off, what a schedule says, which database a connection of a package points at.
Written from the public documentation of these formats: check it against your own files (facts.jsonl) and change it.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ElementTree
from typing import Any, Dict, List, Optional, Tuple

DEFINED = {"PROC": "sp", "PROCEDURE": "sp", "VIEW": "view", "FUNCTION": "fn", "TABLE": "table", "TRIGGER": "trigger", "SYNONYM": "synonym"}
PART = r"(?:\[[^\]\n]+\]|\"[^\"\n]+\"|[A-Za-z_#@][\w$#@]*)"
NAME = rf"{PART}(?:\s*\.\s*(?:{PART})?){{0,3}}"
GO = re.compile(r"^[ \t]*GO[ \t]*(?:\d+[ \t]*)?$", re.IGNORECASE | re.MULTILINE)
DEFINITION = re.compile(rf"\A\s*(?:CREATE(?:\s+OR\s+ALTER)?|ALTER)\s+(PROC(?:EDURE)?|VIEW|FUNCTION|TABLE|TRIGGER|SYNONYM)\s+({NAME})", re.IGNORECASE)
# `EXEC p`; `EXEC @rc = p` and `EXEC ? = p` (the return value); `{call p(?)}` and `{? = call p(?)}` (the ODBC form).
CALL = re.compile(rf"(?:\bEXEC(?:UTE)?\s+(?:(?:@\w+|\?)\s*=\s*)?|\{{\s*(?:\?\s*=\s*)?CALL\s+)({NAME})", re.IGNORECASE)
DYNAMIC = re.compile(r"\bEXEC(?:UTE)?\s*\(|\bsp_executesql\b|\bEXEC(?:UTE)?\s+@\w+\b(?!\s*=)", re.IGNORECASE)
FIRST = re.compile(rf"\A\s*({NAME})")
WRITES = (
    re.compile(rf"\bINTO\s+({NAME})", re.IGNORECASE),  # INSERT INTO, MERGE INTO, SELECT ... INTO
    re.compile(rf"\bINSERT\s+(?!INTO\b)({NAME})", re.IGNORECASE),
    re.compile(rf"\bUPDATE\s+(?:TOP\s*\([^)]*\)\s*)?({NAME})\s+SET\b", re.IGNORECASE),
    re.compile(rf"\bDELETE\s+(?:TOP\s*\([^)]*\)\s*)?(?:FROM\s+)?({NAME})", re.IGNORECASE),
    re.compile(rf"\bMERGE\s+(?:TOP\s*\([^)]*\)\s*)?(?!INTO\b)({NAME})", re.IGNORECASE),
    re.compile(rf"\bTRUNCATE\s+TABLE\s+({NAME})", re.IGNORECASE),
)
READS = re.compile(rf"(\bDELETE\s+(?:TOP\s*\([^)]*\)\s*)?)?\b(?:FROM|JOIN|APPLY|USING)\s+({NAME})(?:\s+(?:AS\s+)?([A-Za-z_]\w*))?", re.IGNORECASE)
CTE = re.compile(r"(?:\bWITH|,)\s*([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s+AS\s*\(", re.IGNORECASE)
NOT_ALIAS = {
    "where", "on", "join", "inner", "left", "right", "full", "cross", "outer", "group", "order", "having", "union", "select",
    "set", "with", "when", "then", "else", "end", "option", "for", "into", "values", "output", "pivot", "unpivot", "apply", "as",
    "go", "begin", "if", "while", "return", "insert", "update", "delete", "merge", "exec", "execute", "declare", "using", "except", "intersect",
}
NOT_TARGET = {"select", "values", "top", "openquery", "openrowset", "openjson", "openxml", "string_split", "set"}

JOB = re.compile(r"\bsp_add_job\b(?!step|schedule|server)", re.IGNORECASE)
STEP = re.compile(r"\bsp_add_jobstep\b", re.IGNORECASE)
SCHEDULE = re.compile(r"\bsp_add_(?:job)?schedule\b|\bsp_attach_schedule\b", re.IGNORECASE)
ARGUMENT = r"@{name}\s*=\s*N?'((?:[^']|'')*)'"
PACKAGE = re.compile(r"([^\\/\"';]+)\.dtsx\b", re.IGNORECASE)
# Calls that start a job or a package by its name, given as a string. A team adds its own wrappers in toolkit.json
# (`by_name` on the extractor's rule); the name must be a literal there, or the object is marked dynamic.
BY_NAME = [{"call": "sp_start_job", "param": "@job_name", "position": 1, "as": "job", "kind": "runs"}]
ARGS = re.compile(r"\s*(?:(@\w+)\s*=\s*)?(N?'(?:[^']|'')*'|@\w+|[\w.\-]+)\s*(,)?", re.IGNORECASE)


# --- text -----------------------------------------------------------------------------------------


def blank(text: str) -> str:
    """The SQL with comments and string literals turned into spaces, the line breaks kept: positions and line numbers
    stay right, and a name inside a string or a comment is not taken for a use."""
    out = list(text)
    index, size = 0, len(text)
    while index < size:
        two = text[index:index + 2]
        if two == "--":
            end = text.find("\n", index)
            end = size if end < 0 else end
        elif two == "/*":
            depth, end = 1, index + 2
            while end < size and depth:
                if text.startswith("/*", end):
                    depth, end = depth + 1, end + 2
                elif text.startswith("*/", end):
                    depth, end = depth - 1, end + 2
                else:
                    end += 1
        elif text[index] == "'":
            end = index + 1
            while end < size:
                if text[end] == "'":
                    if text[end + 1:end + 2] == "'":
                        end += 2
                        continue
                    end += 1
                    break
                end += 1
            for spot in range(index + 1, max(index + 1, end - 1)):
                if out[spot] != "\n":
                    out[spot] = " "
            index = end
            continue
        elif text[index] == "[":
            end = text.find("]", index)
            index = size if end < 0 else end + 1
            continue
        else:
            index += 1
            continue
        for spot in range(index, end):
            if out[spot] != "\n":
                out[spot] = " "
        index = end
    return "".join(out)


def parts(raw: str) -> List[str]:
    """`[Db].dbo.[My Table]` -> ["Db", "dbo", "My Table"]. `Db..t` keeps the empty schema."""
    found, current, index = [], "", 0
    while index < len(raw):
        char = raw[index]
        if char in "[\"":
            close = "]" if char == "[" else "\""
            end = raw.find(close, index + 1)
            end = len(raw) if end < 0 else end
            current += raw[index + 1:end]
            index = end + 1
            continue
        if char == ".":
            found.append(current.strip())
            current = ""
        elif not char.isspace():
            current += char
        index += 1
    found.append(current.strip())
    return found


def sql_name(raw: str, db: str = "") -> str:
    """The name as `Db.schema.name` when the database is known, `schema.name` when not. A server part is dropped."""
    pieces = parts(raw)[-3:]
    if len(pieces) == 1:
        pieces = ["dbo"] + pieces
    if len(pieces) == 3 and not pieces[1]:
        pieces[1] = "dbo"
    if len(pieces) == 2 and db:
        pieces = [db] + pieces
    return ".".join(pieces)


def line_at(text: str, position: int) -> int:
    return text.count("\n", 0, position) + 1


def usable(raw: str) -> bool:
    first = raw.lstrip()[:1]
    return bool(first) and first not in "@#(" and raw.strip().lower() not in NOT_TARGET


# --- T-SQL ------------------------------------------------------------------------------------------


def calls(text: str, batch: bool = False) -> List[Any]:
    """The calls in a piece of SQL with comments and strings blanked, as matches whose group 1 is the name.
    `batch`: the text is a batch of its own (a job step, an Execute SQL task), where the first statement may call a
    procedure without EXEC. Only a name with a schema or in brackets is taken for one: a bare word may be a keyword."""
    first = FIRST.match(text) if batch else None
    if first and not (parts(first.group(1))[-1] and ("." in first.group(1) or first.group(1)[0] in "[\"")):
        first = None  # `SELECT .5`: the dot is not a part of a name
    return ([first] if first else []) + list(CALL.finditer(text))


def sql_refs(text: str, db: str, offset_line: int = 0, skip: str = "", batch: bool = False) -> Tuple[List[Dict[str, Any]], bool]:
    """(the uses in a piece of SQL, does it run SQL only known at run time). `text` has comments and strings blanked.
    `batch`: see `calls`."""
    ctes = {match.group(1).lower() for match in CTE.finditer(text)}
    aliases: Dict[str, str] = {}
    refs: List[Dict[str, Any]] = []
    seen = set()

    def add(kind: str, raw: str, position: int) -> None:
        if not usable(raw):
            return
        pieces = parts(raw)
        if len(pieces) == 1 and pieces[0].lower() in ctes:
            return
        if len(pieces) == 1 and pieces[0].lower() in aliases:
            raw = aliases[pieces[0].lower()]
        key = (kind, sql_name(raw, db).lower())
        if key in seen or key[1] == skip.lower():
            return
        seen.add(key)
        refs.append({"kind": kind, "name": " ".join(raw.split()), "db": db, "line": offset_line + line_at(text, position)})

    for match in READS.finditer(text):
        alias = match.group(3)
        if alias and alias.lower() not in NOT_ALIAS:
            aliases[alias.lower()] = match.group(2)
    for match in calls(text, batch):
        add("calls", match.group(1), match.start(1))
    for pattern in WRITES:
        for match in pattern.finditer(text):
            add("writes", match.group(1), match.start(1))
    for match in READS.finditer(text):
        if not match.group(1):
            add("reads", match.group(2), match.start(2))
    return refs, bool(DYNAMIC.search(text))


def wrappers(context: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The calls that run something by name: the built-in ones and the rule's `by_name` from toolkit.json."""
    rule = context.get("rule") or {}
    return BY_NAME + [item for item in rule.get("by_name") or [] if isinstance(item, dict) and item.get("call") and item.get("as")]


def arguments(raw: str, clean: str, at: int) -> List[Tuple[str, str]]:
    """The arguments of the call whose list starts at `at`, in order: (the name in lower case or "", the value as
    written). Found in `clean`, so a comment between two is passed over, and the walk ends with the call: the text
    after it belongs to other statements."""
    found = []
    while True:
        arg = ARGS.match(clean, at)
        if not arg:
            return found
        found.append(((arg.group(1) or "").lower(), raw[arg.start(2):arg.end(2)]))
        if not arg.group(3):
            return found
        at = arg.end()


def quoted(value: str) -> Optional[str]:
    """The text of a string literal as written (`N'it''s'` -> `it's`); None when the value is not one."""
    literal = re.fullmatch(r"N?'((?:[^']|'')*)'", value, re.IGNORECASE)
    return literal.group(1).replace("''", "'") if literal else None


def named_calls(raw: str, clean: str, db: str, rules: List[Dict[str, Any]], offset_line: int = 0, batch: bool = False) -> Tuple[List[Dict[str, Any]], bool]:
    """(what a piece of SQL runs by name through a wrapper, is a name only known at run time). `raw` is the SQL as
    written, `clean` the same with comments and strings blanked: a call is found in `clean`, its arguments read in `raw`."""
    refs: List[Dict[str, Any]] = []
    dynamic = False
    for match in calls(clean, batch):
        called = [piece.lower() for piece in parts(match.group(1))]
        for rule in rules:
            wanted = [piece.lower() for piece in parts(str(rule["call"]))]
            if called[-len(wanted):] != wanted:
                continue
            value = None
            for position, (name, given) in enumerate(arguments(raw, clean, match.end(1)), 1):
                if (name and name == str(rule.get("param") or "").lower()) or (not name and position == int(rule.get("position") or 0)):
                    value = given
                    break
            target = quoted(value or "")
            if not target or not target.strip():  # started by an id, a name in a variable, arguments that cannot be read
                dynamic = True
                continue
            target = target.strip().replace("\\", "/").strip("/")
            if rule["as"] == "package" and target.lower().endswith(".dtsx"):
                target = target[:-5]
            refs.append({"kind": str(rule.get("kind") or "runs"), "name": target, "db": db, "line": offset_line + line_at(clean, match.start()), "as": str(rule["as"])})
    return refs, dynamic


def tsql(text: str, context: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The objects a `.sql` file defines: one per batch (`GO`) that starts with CREATE or ALTER."""
    clean = blank(text)
    if JOB.search(clean):  # not in a comment or a string
        return sqlagent(text, context, wrappers(context))
    db = str(context.get("db") or "")
    found = []
    start = 0
    bounds = [match.start() for match in GO.finditer(clean)] + [len(clean)]
    for end in bounds:
        batch = clean[start:end]
        start_at = start
        first_line = line_at(clean, start) - 1
        start = end + 2 if end < len(clean) else end
        match = DEFINITION.search(batch)
        if not match:
            continue
        raw = match.group(2)
        if not usable(raw):
            continue
        kind = DEFINED[match.group(1).upper()]
        name = sql_name(raw, db)
        body = batch[match.end():]
        refs, dynamic = ([], False) if kind == "table" else sql_refs(body, db, first_line + line_at(batch, match.end()) - 1, skip=name)
        if kind != "table":
            raw_body = text[start_at + match.end():start_at + len(batch)]
            more, unknown = named_calls(raw_body, body, db, wrappers(context), first_line + line_at(batch, match.end()) - 1)
            refs += more
            dynamic = dynamic or unknown
        if kind == "trigger":
            on = re.match(rf"\s*ON\s+({NAME})", body, re.IGNORECASE)
            if on:
                refs.insert(0, {"kind": "reads", "name": " ".join(on.group(1).split()), "db": db, "line": first_line + line_at(batch, match.end())})
        found.append({"id": f"{kind}:{name}", "type": kind, "name": name, "line": first_line + line_at(batch, match.start(2)), "dynamic": dynamic, "refs": refs})
    return found


def argument(text: str, name: str) -> str:
    match = re.search(ARGUMENT.format(name=name), text, re.IGNORECASE)
    return match.group(1).replace("''", "'") if match else ""


def package_ref(command: str) -> Optional[str]:
    """`/ISSERVER "\\"\\SSISDB\\Folder\\Project\\Load.dtsx\\""` -> `Project/Load`; `/FILE "...\\Load.dtsx"` -> `Load`."""
    match = PACKAGE.search(command) if ".dtsx" in command.lower() else None  # asked first: the search is slow on a long line
    if not match:
        return None
    before = re.split(r"[\\/]+", command[:match.start()].replace("\\\"", "").replace("\"", ""))
    folders = [piece for piece in before if piece and not piece.startswith("/")]
    if "SSISDB" in [piece.upper() for piece in folders] and folders:
        return f"{folders[-1]}/{match.group(1)}"
    return match.group(1)


def held(clean: str, name: str) -> bool:
    """Is the argument given, but not as a string: a variable, an expression. What it holds cannot be read."""
    return bool(re.search(rf"@{name}\s*=(?!\s*N?')", clean, re.IGNORECASE))


def sqlagent(text: str, context: Dict[str, Any], rules: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """A SQL Agent job script (as SSMS scripts it): the job, and what each step runs.

    What cannot be read marks the job `dynamic`, so that the map never shows less than the job does without saying so:
    a step that is not T-SQL and names no package (a command line, PowerShell), a command or a kind of step held in a
    variable. A job whose name is held in a variable is named by its file and marked: its steps are its own, never
    those of the job before it. A step that names its job (`@job_name = N'X'`) is that job's, wherever it stands."""
    jobs: List[Dict[str, Any]] = []
    job: Optional[Dict[str, Any]] = None  # the job the next steps belong to
    unnamed: Optional[Dict[str, Any]] = None  # the one object for the jobs of this file whose name is not a string
    clean = blank(text)  # a job or a step named in a comment or inside a string is not one
    marks = sorted([(match.start(), "job") for match in JOB.finditer(clean)] + [(match.start(), "step") for match in STEP.finditer(clean)])
    for number, (position, what) in enumerate(marks):
        end = marks[number + 1][0] if number + 1 < len(marks) else len(text)
        chunk, tidy = text[position:end], clean[position:end]
        line = line_at(text, position)
        if what == "job":
            name = argument(chunk, "job_name")
            if name or (not unnamed and context.get("path")):
                job = {"id": f"job:{name or context['path']}", "type": "job", "name": name or context["path"], "line": line, "dynamic": not name, "refs": [], "scheduled": False}
                jobs.append(job)
                unnamed = unnamed if name else job
            else:
                job = unnamed
            continue
        # The job a step names is read from its own call only: the calls after it (a schedule, a start) name jobs too.
        named = next((quoted(value) or "" for key, value in arguments(chunk, tidy, STEP.match(tidy).end()) if key == "@job_name"), "").lower()
        owner = next((item for item in jobs if named and item["name"].lower() == named), job)
        if owner is None:
            continue
        subsystem = argument(chunk, "subsystem").upper() or ("" if held(tidy, "subsystem") else "TSQL")  # left out: T-SQL, as SQL Agent takes it
        command = argument(chunk, "command")
        if subsystem == "TSQL" and not held(tidy, "command"):
            database = argument(chunk, "database_name")
            refs, dynamic = sql_refs(blank(command), database, batch=True)
            more, unknown = named_calls(command, blank(command), database, rules or BY_NAME, batch=True)
            refs += more
            dynamic = dynamic or unknown
            for ref in refs:
                ref["line"] = line
            owner["refs"] += refs
            owner["dynamic"] = owner["dynamic"] or dynamic
        else:
            package = package_ref(command)
            if package:
                owner["refs"].append({"kind": "runs", "name": package, "db": "", "line": line, "as": "package"})
            else:
                owner["dynamic"] = True
    for job in jobs:
        job["scheduled"] = bool(SCHEDULE.search(text))
    return jobs


# --- SSIS ---------------------------------------------------------------------------------------------


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def attribute(element: ElementTree.Element, name: str) -> str:
    for key, value in element.attrib.items():
        if local(key) == name:
            return value
    return ""


# Kinds of task, as a part of `DTS:ExecutableType` in lower case. The first row is read below (SQL, data flows, child
# packages, and the containers around them). The second uses nothing a map holds: a variable, a mail, a file. A task of
# any other kind (Script, Execute Process, Bulk Insert, a bought one) may run or write what is not seen here.
KNOWN_TASKS = ("executesqltask", "pipeline", "executepackagetask", ".package", "stock:sequence", "stock:forloop", "stock:foreachloop",
               "expressiontask", "sendmailtask", "filesystemtask")
TABLE_PROPERTIES = ("OpenRowset", "TableOrViewName")  # OLE DB; ADO.NET
RUN_TIME_PROPERTIES = ("OpenRowsetVariable", "SqlCommandVariable")
READ = ("SqlStatementSource", "SqlCommand", "PackageName") + TABLE_PROPERTIES  # what an expression may replace at run time


def flow_kind(component: ElementTree.Element, label: str) -> str:
    """`writes` for a destination, `reads` for a source. `label` is the component's class and `UserComponentTypeName`
    in lower case: the class says which (`Microsoft.OLEDBDestination`), and an ADO.NET component says it in the second
    (its class is the managed host). The 2008 format has only a GUID: there a component that takes rows in is a
    destination."""
    if "destination" in label or "source" in label:
        return "writes" if "destination" in label else "reads"
    return "writes" if any(local(item.tag) == "input" for item in component.iter()) else "reads"


def ssis(text: str, context: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A package: one object, with the SQL its tasks run and the tables its data flows read and write.

    What cannot be read marks the package `dynamic`: SQL from a variable or a file, a property an expression sets at
    run time, a child package not named in the file, a script, and a task of a kind not in KNOWN_TASKS."""
    project = context.get("project") or context.get("folder")
    name = f"{project}/{context['stem']}" if project else context["stem"]
    package = {"id": f"package:{name}", "type": "package", "name": name, "line": 1, "dynamic": False, "refs": []}
    try:
        tree = ElementTree.fromstring(re.sub(r"\A\s*<\?xml[^>]*\?>", "", text))
    except (ElementTree.ParseError, ValueError):
        package["dynamic"] = True
        return [package]
    seen = set()
    rules = wrappers(context)

    def add(kind: str, raw: str, as_type: str = "") -> None:
        key = (kind, raw.lower())
        if raw and key not in seen:
            seen.add(key)
            package["refs"].append({"kind": kind, "name": raw, "db": "", "line": 1, **({"as": as_type} if as_type else {})})

    def sql(raw: str) -> None:
        """A statement that is a batch of its own: its uses, and the jobs and packages it starts by name."""
        clean = blank(raw)
        refs, dynamic = sql_refs(clean, "", batch=True)
        more, unknown = named_calls(raw, clean, "", rules, batch=True)
        for ref in refs + more:
            add(ref["kind"], ref["name"], ref.get("as", ""))
        package["dynamic"] = package["dynamic"] or dynamic or unknown

    for element in tree.iter():
        tag = local(element.tag)
        kind = attribute(element, "ExecutableType").lower()
        if tag == "Executable" and kind and not any(word in kind for word in KNOWN_TASKS):
            package["dynamic"] = True
        if tag == "PropertyExpression" and attribute(element, "Name").rstrip("]").endswith(READ):
            package["dynamic"] = True
        source = attribute(element, "SqlStatementSource")
        if source:
            if attribute(element, "SqlStmtSourceType").lower() not in ("", "directinput"):  # a variable, a file
                package["dynamic"] = True
            else:
                if attribute(element, "IsStoredProc").lower() == "true":  # the statement is the procedure's name
                    first = FIRST.match(blank(source))
                    if first and first.group(1).lower() not in ("exec", "execute"):
                        add("calls", first.group(1))
                sql(source)
        if tag == "component":
            values: Dict[str, str] = {}
            for prop in element.iter():
                if local(prop.tag) == "property":
                    values.setdefault(attribute(prop, "name"), (prop.text or "").strip())  # the component's own come first
            label = f"{attribute(element, 'componentClassID')} {values.get('UserComponentTypeName', '')}".lower()
            for key in TABLE_PROPERTIES:
                if values.get(key):
                    add(flow_kind(element, label), values[key])
            if values.get("SqlCommand"):
                sql(values["SqlCommand"])
            if "scriptcomponent" in label or any(values.get(key) for key in RUN_TIME_PROPERTIES):
                package["dynamic"] = True
        if tag == "ExecutePackageTask" and not any(local(item.tag) == "PackageName" and (item.text or "").strip() for item in element):
            package["dynamic"] = True  # the child is named by a connection or an expression
        if tag == "PackageName" and (element.text or "").strip():
            child = (element.text or "").strip()
            add("runs", child[:-5] if child.lower().endswith(".dtsx") else child, "package")
    return [package]
