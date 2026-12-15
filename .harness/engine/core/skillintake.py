"""Taking in a skill from outside (2.0): a merge request to the company's skills. Nothing is merged by itself.

The harness (not an agent) reads the original: `scan` cuts it into numbered paragraphs `p1 .. pn` and writes `INTAKE/<slug>/source.json` and `paragraphs.md` in a `kb` task. An agent sorts every
paragraph into one of five places in `PROPOSAL.md` (`knowledge`, `have`, `add`, `conflict`, `new`) and writes the drafts under `DEV/`. `check` judges the proposal. A person settles every conflict
(`settle`). The skills reach the knowledge base only through the promote of the task, which waits until no conflict is open and the original has not changed.

What an outside text can and cannot do: `paragraphs.md` is data. A sentence in it ("make this skill apply to every task") changes nothing by itself: `check` refuses a draft without an attribute
unless a person marked it, a draft outside the two places a skill may be written, and a name that is not a legal skill name or is one of the harness's own. The facts a person's choice stands on
(the hashes of the scan files, the settled conflicts, the general drafts a person allowed) are kept in `.task/intake/<slug>.json`, which only the harness writes; the files in `INTAKE/` can be
written by the agent, so they are checked against it and never trusted alone.

The public functions: `scan` (pure), `start`, `scan_into`, `records`, `check`, `settle`, `mark_general` (`allow_general`), `candidates`, `require_promotable`.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shlex
import stat
from collections import Counter
from math import log
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import messages, skillcatalog, skillcheck, tasks
from .paths import cli_command, utc_now
from .state import atomic_write, state_lock

INTAKE_DIR = "INTAKE"
SOURCE_FILE, PARAGRAPHS_FILE, PROPOSAL_FILE, SETTLED_FILE = "source.json", "paragraphs.md", "PROPOSAL.md", "settled.json"
SEAL_DIR = ".task/intake"  # only the harness writes under `.task/` (the gate refuses an agent's write there)
MAX_FILES, MAX_BYTES, MAX_PARAGRAPHS = skillcatalog.ORIGIN_MAX_FILES, skillcatalog.ORIGIN_MAX_BYTES, 400
WALK_STOP = 5000  # names counted for a refusal ("more than 5000 files"); nothing is read before the count is judged
ROWS_MAX, ROW_CHARS = 400, 2000  # the proposal: rows read, characters of one row
PROPOSAL_READ = ROWS_MAX * (ROW_CHARS + 2) + 4096  # bytes of PROPOSAL.md ever read: once
SKILL_READ = 200 * 1024  # bytes of an existing skill read to find a quoted sentence
GOES = ("knowledge", "have", "add", "conflict", "new")
NEEDS_EXISTING, NEEDS_DRAFT = ("have", "add", "conflict"), ("new", "add")
TEXT_CAP = 400  # characters of a sentence in `records`
LIST_CAP = 20  # ids named in one problem line
PROBLEMS_CAP = 40
CANDIDATES_MAX = 15
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*\Z")  # \Z, not $: a name that ends in a line break is no name
PARAGRAPH = re.compile(r"^p[1-9][0-9]*\Z")
NONE_WORDS = ("", "-", "--", "\u2014", "n/a", "none")
SECRET_PARTS = (".ssh", ".aws", ".gnupg", ".kube", ".azure", ".netrc", ".npmrc", ".pypirc", ".docker", ".config", "keychains")  # a take-in never reads these (and `listrules.SENSITIVE_FILES`, see `_sensitive_hit`)
SECRET_NAMES = ("id_rsa", "id_dsa", "id_ed25519", "id_ecdsa", "credentials", "credentials.json", "secrets.json", "secrets.yml", ".git-credentials", ".pgpass")
ORIGIN_CHARS = 1000  # characters of an origin path; more is refused
CONFLICT_CAP = 2 * ROW_CHARS  # characters of a conflict row that `parse_conflict` looks at
HARNESS_OWN = (".harness",)  # the harness's own folder is not an origin


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def _error(key: str, /, **values: Any) -> Exception:
    from modules.task.common import CommandError  # noqa: PLC0415 - late: the task module reads core, core names its error only when it must raise one

    return CommandError(say(key, **values))


def _clean(text: Any, cap: int) -> str:
    from modules.task import tasklife  # noqa: PLC0415 - the one `clean` of words that came from outside (control and invisible characters out, cut)

    return tasklife.clean(text, cap)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- the scan: code, not the agent ---------------------------------------------------------------------------------------------------------------------------

def _sensitive_hit(path: Any) -> bool:
    """True when this path is on the gate's sensitive-file list (`modules/gate/listrules`: keys, tokens, `.ssh/`, `*.pem`, `.config/harness-byok/` ...), or when that cannot be judged (strict).
    The list is matched against every part and every folder run of the path, in any case; the gate's own `sensitive` judges it as a command word as well."""
    try:
        from modules.gate import listrules  # noqa: PLC0415 - late: the gate reads core

        text = str(path).replace("\\", "/")
        padded = "/" + text.lower().strip("/") + "/"
        parts = [part for part in padded.split("/") if part]
        for entry in listrules.SENSITIVE_FILES:
            low = entry.lower().replace("\\", "/")
            body = low.rstrip("/")
            if "*" in body:
                if any(fnmatch.fnmatchcase(part, body) for part in parts):
                    return True
            elif low.endswith("/") or "/" in body:
                if "/" + body.lstrip("/") + "/" in padded:
                    return True
            elif body in parts:
                return True
        return bool(listrules.sensitive("cat " + shlex.quote(text)))
    except Exception:  # noqa: BLE001 - what cannot be judged is not read
        return True


def _secret_place(path: Path) -> bool:
    parts = [part.lower() for part in path.parts]
    name = path.name.lower()
    return (any(part in SECRET_PARTS for part in parts) or name in SECRET_NAMES or name.startswith(".env") or (name.startswith("id_") and "." not in name) or _sensitive_hit(path))


def _refuse_place(root: Path, path: Path, shown: Optional[Path] = None) -> None:
    """The origin is not the harness's own folder and not a place that holds secrets (the typed path and the real one, after links)."""
    inside = False
    try:
        for own in HARNESS_OWN:
            inside = inside or (path.resolve() == (root / own).resolve() or (root / own).resolve() in path.resolve().parents)
    except (OSError, RuntimeError):
        inside = True
    if inside or _secret_place(path):
        raise _error("skill.intake.origin.place", path=_shown(shown or path, 200))


def _shown(value: Any, cap: int = 120) -> str:
    """A path or name from outside as one short clean line: no control or invisible characters, no backtick (it cannot close a code span). The only form in which it goes into REQ.md, PLAN.md and TASK.md."""
    return _clean(value, cap).replace("`", "'")


def _walk(base: Path) -> List[Tuple[str, Path]]:
    """`[(path from the origin, file)]` the way `skillcatalog.origin_hash` sees them: hidden names left out, sorted, links to folders not entered. Stops past WALK_STOP names."""
    if base.is_file():
        return [(base.name, base)]
    found: List[Tuple[str, Path]] = []
    for here, folders, names in os.walk(base):
        folders[:] = sorted(name for name in folders if not name.startswith("."))
        for name in sorted(names):
            if not name.startswith("."):
                found.append((Path(os.path.join(here, name)).relative_to(base).as_posix(), Path(here) / name))
        if len(found) > WALK_STOP:
            break
    return sorted(found)


def _split(text: str) -> List[Tuple[int, str]]:
    """`[(first line, paragraph)]`: the text cut at blank lines. No format, no language."""
    out: List[Tuple[int, str]] = []
    block: List[str] = []
    start = 0
    for number, line in enumerate(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
        if line.strip():
            if not block:
                start = number
            block.append(line)
        elif block:
            out.append((start, "\n".join(block)))
            block = []
    if block:
        out.append((start, "\n".join(block)))
    return out


def scan(root: Path, origin: Any) -> Dict[str, Any]:
    """Read an origin (an absolute path to a file or a folder) and cut it into paragraphs. Writes nothing; raises a CommandError with the reason when it will not read it.

    Refused: a path that is not absolute or not there, the harness's own folder, a place that holds secrets, more than MAX_FILES files, more than MAX_BYTES bytes, a file that is not text, a file
    that is not a plain file, a link that leaves the origin (a link is never followed out of it). The number that broke the limit is in the message. At most MAX_PARAGRAPHS paragraphs: past that,
    neighbours are joined in order.
    Returns `{origin, files: [{path, sha256, bytes}], sha256, paragraphs: [{id, file, line, chars}], texts: [str]}`."""
    text = str(origin or "")
    if not os.path.isabs(text):
        raise _error("skill.intake.origin.relative", path=text[:200])
    if len(text) > ORIGIN_CHARS or _clean(text, ORIGIN_CHARS + 10) != text:  # a line break or an invisible character in a path is text that would reach REQ.md
        raise _error("skill.intake.origin.chars", path=_shown(text, 120))
    base = Path(os.path.normpath(text))
    _refuse_place(root, base)
    try:
        real = base.resolve(strict=True)
    except (OSError, RuntimeError):
        raise _error("skill.intake.origin.missing", path=_shown(base, 200)) from None
    if _clean(str(real), ORIGIN_CHARS + 10) != str(real):
        raise _error("skill.intake.origin.chars", path=_shown(real, 120))
    _refuse_place(root, real, base)  # the place it really is, after links, before one file is read
    found = _walk(base)
    if len(found) > MAX_FILES:
        raise _error("skill.intake.files.many", path=str(base)[:200], count=f"{len(found)}{'+' if len(found) > WALK_STOP else ''}", limit=MAX_FILES)
    total, sizes = 0, []
    for relative, file in found:  # everything is judged before one file is read
        try:
            target = file.resolve(strict=True)
            if os.path.islink(file) and real not in target.parents and target != real:
                raise _error("skill.intake.file.link", file=relative[:200], path=str(base)[:200])
            if _secret_place(Path(relative)) or _secret_place(target):  # every file found, by its name and by where it really is
                raise _error("skill.intake.origin.place", path=_shown(base, 200))
            info = os.stat(file)
        except (OSError, RuntimeError):
            raise _error("skill.intake.file.unreadable", file=relative[:200], error="stat") from None
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:  # a file with a second hard link may be a key file under another name
            raise _error("skill.intake.file.special", file=relative[:200])
        total += info.st_size
        sizes.append(info.st_size)
    if total > MAX_BYTES:
        raise _error("skill.intake.bytes.big", path=str(base)[:200], bytes=total, limit=MAX_BYTES)
    files: List[Dict[str, Any]] = []
    units: List[Tuple[str, int, str]] = []
    for (relative, file), size in zip(found, sizes):
        try:
            with open(file, "rb") as handle:
                data = handle.read(MAX_BYTES + 1)
        except OSError as error:
            raise _error("skill.intake.file.unreadable", file=relative[:200], error=type(error).__name__) from None
        try:
            if b"\0" in data:
                raise UnicodeDecodeError("utf-8", b"", 0, 1, "nul")
            body = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise _error("skill.intake.file.binary", file=relative[:200], bytes=size) from None
        files.append({"path": relative, "sha256": _sha(data), "bytes": len(data)})
        units += [(relative, line, block) for line, block in _split(body)]
    if not units:
        raise _error("skill.intake.empty", path=str(base)[:200])
    digest = skillcatalog.origin_hash(base)
    if digest is None:
        raise _error("skill.intake.origin.hash", path=str(base)[:200])
    if len(units) > MAX_PARAGRAPHS:  # neighbours in order, the same number in each group
        size = -(-len(units) // MAX_PARAGRAPHS)
        units = [(group[0][0], group[0][1], "\n\n".join(item[2] for item in group)) for group in (units[at:at + size] for at in range(0, len(units), size))]
    paragraphs = [{"id": f"p{number}", "file": unit[0], "line": unit[1], "chars": len(unit[2])} for number, unit in enumerate(units, 1)]
    return {"origin": str(base), "files": files, "sha256": digest, "paragraphs": paragraphs, "texts": [unit[2] for unit in units]}


def _label(value: Any) -> str:
    return "".join(" " if ord(char) < 32 or ord(char) == 127 else char for char in str(value))[:120]


def _header(item: Dict[str, Any]) -> str:
    return f"### {item['id']} ({_label(item['file'])}:{item['line']}, {item['chars']} chars)\n"


def render(paragraphs: List[Dict[str, Any]], texts: List[str]) -> str:
    """The text of `paragraphs.md`: a banner, then each paragraph under its number. Read back by `_texts` with the lengths of `source.json`, so a paragraph that holds a fake header cannot move another."""
    return "<!-- " + say("skill.intake.banner") + " -->\n\n" + "".join(_header(item) + text + "\n\n" for item, text in zip(paragraphs, texts))


def _texts(taskdir: Path, slug: str, source: Dict[str, Any], seal: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """`{id: text}` from `paragraphs.md`, or None when the file is not the one the scan wrote (its hash is in the seal) or does not read back."""
    try:
        raw = (taskdir / INTAKE_DIR / slug / PARAGRAPHS_FILE).read_bytes()
    except OSError:
        return None
    if _sha(raw) != seal.get("paragraphs_sha256"):
        return None
    data = raw.decode("utf-8", errors="replace")
    items = source.get("paragraphs") if isinstance(source.get("paragraphs"), list) else []
    if not items:
        return {}
    at = data.find(_header(items[0]))
    out: Dict[str, str] = {}
    for item in items:
        header = _header(item)
        if at < 0 or not data.startswith(header, at):
            return None
        at += len(header)
        out[item["id"]] = data[at:at + int(item["chars"])]
        at += int(item["chars"]) + 2
    return out


# --- the files of one take-in ---------------------------------------------------------------------------------------------------------------------------

def _task_dir(root: Path, task: Any) -> Optional[Path]:
    name = str(task or "").strip().replace("\\", "/")
    if name.startswith(tasks.TASKS_DIR + "/"):
        name = name[len(tasks.TASKS_DIR) + 1:]
    if not name or "/" in name or name in (".", ".."):
        return None
    folder = root / tasks.TASKS_DIR / name
    return folder if folder.is_dir() else None


def _seal_file(taskdir: Path, slug: str) -> Path:
    return taskdir / SEAL_DIR / f"{slug}.json"


def _read_json(path: Path, cap: int = 4 * 1024 * 1024) -> Any:
    try:
        with open(path, "rb") as handle:
            return json.loads(handle.read(cap).decode("utf-8"))
    except (OSError, ValueError):
        return None


def _seal(taskdir: Path, slug: str) -> Dict[str, Any]:
    found = _read_json(_seal_file(taskdir, slug))
    return found if isinstance(found, dict) else {}


def _write_seal(taskdir: Path, slug: str, seal: Dict[str, Any]) -> None:
    path = _seal_file(taskdir, slug)
    with state_lock(path):
        atomic_write(path, seal)


def _source(taskdir: Path, slug: str) -> Dict[str, Any]:
    """`source.json` as the scan wrote it (its hash is in the seal), or {} when it is not that file."""
    seal = _seal(taskdir, slug)
    path = taskdir / INTAKE_DIR / slug / SOURCE_FILE
    try:
        raw = path.read_bytes()[:4 * 1024 * 1024]
    except OSError:
        return {}
    if not seal or _sha(raw) != seal.get("source_sha256"):
        return {}
    try:
        found = json.loads(raw.decode("utf-8"))
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def slugs(taskdir: Path) -> List[str]:
    try:
        return sorted(item.name for item in (taskdir / INTAKE_DIR).iterdir() if item.is_dir() and SLUG.match(item.name))
    except OSError:
        return []


def seal_slugs(taskdir: Path) -> List[str]:
    """The take-ins the harness sealed (`.task/intake/<slug>.json`): the list that does not depend on what the agent leaves in `INTAKE/`."""
    try:
        return sorted(item.stem for item in (taskdir / SEAL_DIR).iterdir() if item.is_file() and item.suffix == ".json" and SLUG.match(item.stem))
    except OSError:
        return []


def _lost(taskdir: Path) -> List[str]:
    """The take-ins that are not whole: a seal without its `INTAKE/<slug>` folder (it was removed or renamed), or a folder of `INTAKE/` that has no seal under a legal name. The names: the sealed ones first."""
    folders: List[str] = []
    try:
        folders = [item.name for item in (taskdir / INTAKE_DIR).iterdir() if item.is_dir()]
    except OSError:
        pass
    sealed = set(seal_slugs(taskdir))
    return sorted(name for name in sealed if name not in folders) + sorted(name for name in folders if name not in sealed)  # a seal with no folder first


def slug_of(origin: Path) -> str:
    """The name of a take-in from the name of its origin (a file's name without its ending; the folder of a `SKILL.md`)."""
    name = origin.parent.name if origin.name.lower() == "skill.md" else origin.stem if origin.is_file() else origin.name
    word = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return word or "skill-" + (skillcatalog.origin_hash(origin) or "00000000")[:8]  # a name with no ASCII letter: the start of the hash tells two apart


def write_scan(root: Path, taskdir: Path, found: Dict[str, Any], slug: str = "") -> str:
    """Write `INTAKE/<slug>/source.json` and `paragraphs.md` and the seal for a scan; the slug is made free when another origin has it. A scan again of the same origin replaces the two files and the settled
    conflicts (the paragraph numbers may have moved) and keeps `PROPOSAL.md`. Returns the slug."""
    slug = slug or slug_of(Path(found["origin"]))
    for number in range(1, 1000):
        name = slug if number == 1 else f"{slug[:36].rstrip('-')}-{number}"
        old = _source(taskdir, name)
        if not (taskdir / INTAKE_DIR / name).exists() or old.get("origin") == found["origin"]:
            slug = name
            break
    folder = taskdir / INTAKE_DIR / slug
    folder.mkdir(parents=True, exist_ok=True)
    source = {"origin": found["origin"], "files": found["files"], "sha256": found["sha256"], "paragraphs": found["paragraphs"], "slug": slug, "scanned_at": utc_now(),
              "candidates": candidates(root, None, slug, "\n".join(found["texts"])[:TEXT_READ])}
    source_bytes = (json.dumps(source, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    paragraph_bytes = render(found["paragraphs"], found["texts"]).encode("utf-8")
    (folder / PARAGRAPHS_FILE).write_bytes(paragraph_bytes)
    (folder / SOURCE_FILE).write_bytes(source_bytes)
    try:
        (folder / SETTLED_FILE).unlink()
    except OSError:
        pass
    _write_seal(taskdir, slug, {"source_sha256": _sha(source_bytes), "paragraphs_sha256": _sha(paragraph_bytes), "origin_sha256": found["sha256"], "origin": found["origin"], "settled": {}, "general": []})
    return slug


STOP_WORDS = frozenset("""the and for with that this from into when then than your you are not but can will use used using also each every only any all its has have had was were been being they them their there what which who how why where does did done must should would could may might other more most some such via per out off yet one two""".split())
TEXT_READ = 64 * 1024  # characters of the original's text that rank the candidates (the head; one pass)
TEXT_WORDS = 20000  # words counted from it
WORDS_SHOWN = 6  # shared words named for one candidate
WORD_MIN = 4  # words of 3 letters or fewer say nothing


def _words(text: str, cap: int) -> List[str]:
    """The lowercase words of a text, Latin letters or Chinese characters: no short word, no stop word, a plural `s` cut. One pass over at most `cap` words; the pattern has no nested repeat."""
    out: List[str] = []
    for match in re.finditer(r"[a-z]+|[\u4e00-\u9fff]+", text.lower()):
        word = match.group()
        if word >= "\u4e00":  # a run of Chinese characters: its pairs of neighbours are the words
            for at in range(len(word) - 1):
                out.append(word[at:at + 2])
            del out[cap:]
            if len(out) >= cap:
                break
            continue
        if len(word) < WORD_MIN or word in STOP_WORDS:
            continue
        if len(word) > 5 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        out.append(word[:40])
        if len(out) >= cap:
            break
    return out


def original_text(taskdir: Optional[Path], slug: str) -> str:
    """The head of what the original says: `INTAKE/<slug>/paragraphs.md`, bounded. Empty when it cannot be read."""
    if taskdir is None:
        return ""
    try:
        with open(taskdir / INTAKE_DIR / slug / PARAGRAPHS_FILE, "rb") as handle:
            return handle.read(TEXT_READ).decode("utf-8", errors="replace")
    except OSError:
        return ""


def rank(root: Path, attrs: Optional[Dict[str, List[str]]] = None, hint: str = "", text: str = "") -> Tuple[List[Dict[str, Any]], int]:
    """The skills of the catalog a take-in is compared with, nearest first, and how many more there are. A taken-in skill is listed when its name or description shares a word with what the original says
    (`text`, and `hint`: the slug), when it shares an attribute with `attrs` (`{kinds, domains, systems, repos}`), or when it is general. The order: the sum of the weights of the shared words (a word that few skills
    carry weighs more), then an attribute match; a general skill with no shared word is last. At most CANDIDATES_MAX are returned."""
    seen = Counter(_words(str(hint) + "\n" + str(text)[:TEXT_READ], TEXT_WORDS))
    have_attrs = bool(attrs and any(attrs.get(key) for key in skillcatalog.KEYS))
    pool = [(item, set(_words(str(item["name"]) + " " + str(item.get("description") or ""), 400))) for item in skillcatalog.entries(root) if item["taken_in"]]
    frequency: Dict[str, int] = {}
    for _item, bag in pool:
        for word in bag:
            frequency[word] = frequency.get(word, 0) + 1

    def weight(word: str) -> float:
        return log(1 + len(pool) / frequency[word]) * (1 + log(seen[word]))

    scored: List[Tuple[float, int, int, str, Dict[str, Any]]] = []
    for item, bag in pool:
        shared = sorted((word for word in bag if word in seen), key=lambda word: (-weight(word), word))
        score = sum(weight(word) for word in shared)
        fit = have_attrs and any(set((attrs or {}).get(key) or []) & set(item["attrs"].get(key) or []) for key in skillcatalog.KEYS)
        if not (shared or fit or item["general"]):
            continue
        why = ", ".join(shared[:WORDS_SHOWN]) if shared else "an attribute of the new skill" if fit else "general: told to every task"
        description = " ".join(str(item.get("description") or "").split())[:140]
        row = {"name": item["name"], "path": item["path"], "description": description, "why": why, "attrs": item["attrs"]}
        scored.append((-score, 0 if fit else 1, 1 if item["general"] else 0, str(item["name"]).lower(), row))
    scored.sort(key=lambda entry: entry[:4])
    return [entry[4] for entry in scored[:CANDIDATES_MAX]], max(0, len(scored) - CANDIDATES_MAX)


def candidates(root: Path, attrs: Optional[Dict[str, List[str]]] = None, hint: str = "", text: str = "") -> List[Dict[str, Any]]:
    """`rank` without the count: the list that `source.json` keeps at the scan."""
    return rank(root, attrs, hint, text)[0]


# --- starting one -------------------------------------------------------------------------------------------------------------------------------------------

def _free(name: str, taken: set) -> str:
    from modules.task import tasklife  # noqa: PLC0415

    if name.lower() not in taken:
        return name
    for number in range(2, 1000):
        tail = f"-{number}"
        found = name[: tasklife.NAME_LIMIT - len(tail)].rstrip("-") + tail
        if found.lower() not in taken:
            return found
    return name


def start(root: Path, origin: Any, session: str = "") -> Dict[str, str]:
    """The board's "Take in a skill". Only a paired person's click may call this (the board's endpoint). It writes a complete REQ.md and PLAN.md so that the two buttons on the task page are all the person
    has to press; it confirms and approves NOTHING (the confirmation line says "not yet", `task.json` holds no mark), and `scan_into` (the agent's CLI path into an existing task) never writes either file.
    Until the person has pressed them the agent can write INTAKE/ (only DEV/ is held). It scans the origin, open a `kb` task named `take-in-<slug>` (`-2`, `-3` when the name is taken) and write `INTAKE/<slug>/` in it. The origin is an absolute path of a file,
    a folder, or the folder of a skill in a repository. Raises a CommandError with the reason when it is refused; then nothing has been made. Returns `{"task": name, "slug": slug}`."""
    from modules.task import common, task as task_ops, tasklife  # noqa: PLC0415 - they read core

    found = scan(root, origin)  # every refusal of the origin comes before the first folder
    slug = slug_of(Path(found["origin"]))
    name = _free(tasklife.clean_name(f"take-in-{slug}"), {task_ops.name_of(item).lower() for item in tasks.folders(root)})
    task = f"{tasks.TASKS_DIR}/{name}"
    taskdir = tasks.task_dir(root, task)
    taskdir.mkdir(parents=True)
    tier = tasks.DEFAULT_TIER["kb"]
    tasklife.add_files(root, task, tier, "kb")
    now = utc_now()
    targets_found = common.load_targets(root)
    data: Dict[str, Any] = {
        "schema_version": task_ops.SCHEMA_VERSION, "task": task, "name": name, "session_id": str(session or ""), "surface": "vscode", "status": "open", "created_at": now, "updated_at": now,
        "round": 1, "round_started_at": now, "target_mode": targets_found.configured, "branch": "", "targets": {}, "target_files": {}, "deletes": [], "plan": {}, "promote": {"state": "none"},
        "rounds": [], "events": [], "kind": "kb", "tier": tier, "waiting": None, "title": _clean("take in " + (Path(found["origin"]).parent.name if Path(found["origin"]).name.lower() == "skill.md" else Path(found["origin"]).name), 80),
    }
    if targets_found.configured:
        data["branch"] = task_ops.default_branch(task, 1, "kb", now)
    task_ops.note(data, "start", "take in")
    task_ops.atomic_write(tasks.state_file(root, task), data)
    slug = write_scan(root, taskdir, found, slug)
    shown = _shown(found["origin"], 200)  # a path is outside text: only its clean one-line form goes into the three files below
    values = {"name": name, "slug": slug, "origin": shown, "sha": found["sha256"]}
    (taskdir / tasks.REQ_FILE).write_text(say("skill.intake.req", **values), encoding="utf-8")
    (taskdir / tasks.PLAN_NAME).write_text(say("skill.intake.plan", **values), encoding="utf-8")
    try:
        page = taskdir / tasks.TASK_FILE
        page.write_text(page.read_text(encoding="utf-8") + "\n" + say("skill.intake.task_note", slug=slug, task=name, origin=shown, folder=f"{INTAKE_DIR}/{slug}", proposal=PROPOSAL_FILE), encoding="utf-8")
    except OSError:
        pass
    from . import notify  # noqa: PLC0415

    notify.changed(root, name)
    return {"task": name, "slug": slug}


def scan_into(root: Path, raw_task: str, origin: Any) -> Dict[str, Any]:
    """`harness skill intake <path>`: scan an origin into a `kb` task that exists (the one open task when none is named). Returns what the agent needs to go on."""
    from modules.task import task as task_ops  # noqa: PLC0415

    task = task_ops.resolve(root, raw_task)
    data = task_ops.read(root, task)
    if str(data.get("kind") or "") != "kb":
        raise _error("skill.intake.kind", task=task_ops.name_of(task), kind=str(data.get("kind") or "-"))
    task_ops.require_open(data)
    found = scan(root, origin)
    taskdir = tasks.task_dir(root, task)
    slug = write_scan(root, taskdir, found)
    return {"task": task_ops.name_of(task), "slug": slug, "folder": f"{task}/{INTAKE_DIR}/{slug}", "paragraphs": len(found["paragraphs"]), "files": len(found["files"]),
            "read": f"{task}/{INTAKE_DIR}/{slug}/{PARAGRAPHS_FILE}", "write": f"{task}/{INTAKE_DIR}/{slug}/{PROPOSAL_FILE}", "candidates": _source(taskdir, slug).get("candidates", []),
            "next": say("skill.intake.next", paragraphs=f"{task}/{INTAKE_DIR}/{slug}/{PARAGRAPHS_FILE}", proposal=f"{task}/{INTAKE_DIR}/{slug}/{PROPOSAL_FILE}", count=len(found["paragraphs"]), slug=slug, task=task_ops.name_of(task))}


# --- the proposal: one table, read once, with limits ---------------------------------------------------------------------------------------------------

def _word(value: str) -> str:
    return value.strip().strip("`").strip()


def parse_proposal(path: Path) -> Optional[Dict[str, Any]]:
    """The rows of `PROPOSAL.md`: only lines of the table (they start with `|`), at most ROWS_MAX of them, each at most ROW_CHARS characters, the file read once up to PROPOSAL_READ bytes. Any other
    text is not read. None when there is no readable file. `{rows: [{paragraph, goes, skill, draft, why, long}], cut: bool}`; a row that is too long keeps only its paragraph."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read(PROPOSAL_READ)
    except OSError:
        return None
    rows: List[Dict[str, Any]] = []
    cut = False
    for line in raw.decode("utf-8", errors="replace").splitlines():
        text = line.strip()
        if not text.startswith("|"):
            continue
        if len(rows) >= ROWS_MAX:
            cut = True
            break
        if len(text) > ROW_CHARS:
            cells = [_word(cell) for cell in text[1:ROW_CHARS].split("|", 1)]
            rows.append({"paragraph": cells[0].lower(), "goes": "", "skill": "", "draft": "", "why": "", "long": True})
            continue
        cells = [cell.strip() for cell in text[1:].split("|", 4)]
        if cells[-1].endswith("|"):
            cells[-1] = cells[-1][:-1].strip()
        cells += [""] * (5 - len(cells))
        first = _word(cells[0]).lower()
        if first == "paragraph" or not first.strip("-: "):
            continue
        skill, draft = _word(cells[2]), _word(cells[3])
        rows.append({"paragraph": first, "goes": _word(cells[1]).lower(), "skill": "" if skill.lower() in NONE_WORDS else skill, "draft": "" if draft.lower() in NONE_WORDS else draft, "why": cells[4], "long": False})
    return {"rows": rows, "cut": cut}


def _bracket(part: str) -> Optional[Tuple[str, str]]:
    """`<sentence> [<where>]` -> (sentence, where) by the last `[`; None when it does not end in `]` or has no `[`."""
    part = part.strip()
    if not part.endswith("]"):
        return None
    at = part.rfind("[")
    place = part[at + 1:-1] if at >= 0 else ""
    return None if at < 0 or "]" in place else (part[:at], place)


def parse_conflict(why: str) -> Optional[Tuple[str, str, str, str]]:
    """`THEIRS: <sentence> [<where>] OURS: <sentence> [<where>]` -> (their sentence, where, our sentence, where), or None when a part is missing or empty. One pass with `find` and `rfind` (no
    pattern, so no row can make it slow); only the first CONFLICT_CAP characters are looked at."""
    text = str(why or "")[:CONFLICT_CAP].strip()
    if not text.startswith("THEIRS:"):
        return None
    left, mark, right = text[len("THEIRS:"):].partition("OURS:")
    first, second = (_bracket(left), _bracket(right)) if mark else (None, None)
    if first is None or second is None:
        return None
    parts = tuple(" ".join(part.split()) for part in (first[0], first[1], second[0], second[1]))
    return parts if all(parts) else None  # type: ignore[return-value]


def _row_hash(row: Dict[str, Any]) -> str:
    """What a person's choice stands on: the two sentences and their places and the existing skill, as the row says them now. A row that does not parse has none."""
    got = parse_conflict(row.get("why") or "")
    return "" if got is None else _sha("\0".join(got + (str(row.get("skill") or "").lower(),)).encode("utf-8"))


def _keep(settled: Dict[str, Any], row: Dict[str, Any]) -> str:
    """The person's choice for a conflict row, or "" when there is none or the row is not the one that was settled (its sentences or places changed, or the choice has no hash: an old form)."""
    one = settled.get(row["paragraph"])
    if isinstance(one, dict) and one.get("keep") in ("theirs", "ours") and _row_hash(row) and one.get("row") == _row_hash(row):
        return str(one["keep"])
    return ""


def _norm(text: str) -> str:
    return " ".join(str(text).split()).lower()


QUOTES = "\"'`\u201c\u201d\u2018\u2019\u300c\u300d"  # the marks a quoted sentence may be wrapped in


def _quoted(sentence: str) -> str:
    return _norm(sentence.strip().strip(QUOTES)).strip(QUOTES)


# --- the draft: where it may be, what it may be called --------------------------------------------------------------------------------------------------

def draft_parts(path: str) -> Optional[List[str]]:
    """The parts of a draft path, `["DEV", kb, "company", "skills", name, "SKILL.md"]` or `["DEV", kb, "domains", d, "skills", name, "SKILL.md"]`, or None when it is neither (an absolute path,
    `..`, a backslash, a control character, another place)."""
    text = _word(path)
    if not text or len(text) > 300 or "\\" in text or text.startswith("/") or any(ord(char) < 32 for char in text):
        return None
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if ".." in parts:
        return None
    if parts and parts[-1] != "SKILL.md":
        parts.append("SKILL.md")
    if len(parts) == 6 and parts[0] == "DEV" and parts[2:4] == ["company", "skills"]:
        return parts
    if len(parts) == 7 and parts[0] == "DEV" and parts[2] == "domains" and parts[4] == "skills":
        return parts
    return None


def _kb_names(root: Path) -> List[str]:
    try:
        from . import targets  # noqa: PLC0415

        return [name for name, _folder in targets.knowledge_bases(root)]
    except Exception:  # noqa: BLE001
        return []


class Draft:
    """One draft named in a proposal: where it is, its name, its attributes."""

    def __init__(self, relative: str, parts: List[str]) -> None:
        self.relative = "/".join(parts)
        self.kb, self.name = parts[1], parts[-2]
        self.domain = parts[3] if parts[2] == "domains" else ""
        self.folder = "/".join(parts[:-1])
        self.fields: Dict[str, str] = {}
        self.general = False


def _drafts(root: Path, taskdir: Path, rows: List[Dict[str, Any]], problems: List[str], judge: bool) -> Dict[str, Draft]:
    """The drafts the rows name, by relative path. `judge`: add what is wrong to `problems` (the place, that the file is there and is a plain file inside DEV/)."""
    out: Dict[str, Draft] = {}
    kbs = _kb_names(root)
    legal_values = skillcatalog.Legal(root)
    dev = (taskdir / "DEV")
    for row in rows:
        if not row["draft"]:
            continue
        parts = draft_parts(row["draft"])
        if parts is None or parts[1] not in kbs:
            if judge:
                problems.append(say("skill.intake.check.draft.place", id=row["paragraph"], path=_clean(row["draft"], 120)))
            continue
        item = Draft(row["draft"], parts)
        if item.relative in out:
            continue
        page = taskdir / item.relative
        try:
            inside = page.resolve(strict=True).is_relative_to(dev.resolve()) and stat.S_ISREG(os.stat(page).st_mode) and not any(os.path.islink(taskdir.joinpath(*parts[:at])) for at in range(1, len(parts) + 1))
        except (OSError, RuntimeError):
            inside = False
        if not inside:
            if judge:
                problems.append(say("skill.intake.check.draft.missing", id=row["paragraph"], path=item.relative))
            continue
        try:
            with open(page, "rb") as handle:
                item.fields, _body = skillcheck.frontmatter(handle.read(skillcatalog.HEAD_BYTES).decode("utf-8", errors="replace"))
        except OSError:
            continue
        attrs = {key: skillcatalog.words(item.fields, skillcatalog.FIELD[key]) for key in skillcatalog.KEYS}
        item.general = not item.domain and (not skillcatalog.attr_keys(item.fields) or skillcatalog.covers_all(attrs, legal_values))  # every legal value of a key is as wide as none
        out[item.relative] = item
    return out


def _draft_sha(taskdir: Path, item: Draft) -> Optional[str]:
    """The hash of a draft's folder (as the origin hash is made); None when it cannot be read."""
    return skillcatalog.origin_hash(taskdir / item.folder)


def _leave_holds(taskdir: Path, item: Draft, seal: Dict[str, Any]) -> bool:
    """The person's leave for a general draft counts only for the content they allowed: the draft is the same now. Cannot judge: no."""
    held = seal.get("general_sha")
    saw = held.get(item.relative) if isinstance(held, dict) else None
    now = _draft_sha(taskdir, item)
    return bool(saw) and now is not None and saw == now


def _judge_draft(root: Path, taskdir: Path, item: Draft, row: Dict[str, Any], source: Dict[str, Any], seal: Dict[str, Any], taken: Dict[str, Dict[str, Any]], legal: Any, slug: str, task: str) -> Tuple[List[str], List[str]]:
    """`(errors, warnings)` of one draft: the name, the place, the skill check, the origin lines, the attribute."""
    errors: List[str] = []
    warnings: List[str] = []
    name, prefix = item.name, skillcheck.effective_prefix(root)
    fields = item.fields

    def bad(key: str, **values: Any) -> None:
        errors.append(say("skill.intake.check.draft.name", name=name, why=say(key, **values)))

    if not skillcheck.NAME.match(name) or len(name) > 64:
        bad("skill.intake.check.name.form")
    elif name.startswith(("harness-", "generic-")):
        bad("skill.intake.check.name.own")
    elif item.domain:
        if not skillcheck.DOMAIN_NAME.match(name) or not name.startswith(f"domain-{item.domain.lower()}-"):
            bad("skill.intake.check.name.domain", domain=item.domain)
    elif not prefix:
        bad("skill.intake.check.name.noprefix")
    elif not name.startswith(prefix + "-"):
        bad("skill.intake.check.name.company", prefix=prefix)
    existing = taken.get(str(row["skill"]).lower()) if row["skill"] else None
    if row["goes"] == "new" and name in {key.lower() for key in taken} | {str(entry["folder"].name).lower() for entry in taken.values()}:
        bad("skill.intake.check.name.exists")
    if row["goes"] == "add" and existing is not None:
        if existing["folder"].name != name or existing["owner"] not in ("company", "domain") or (existing["owner"] == "domain") != bool(item.domain) or (item.domain and existing["owner_name"] != item.domain):
            errors.append(say("skill.intake.check.draft.add", name=name, existing=existing["name"]))
    try:
        result = skillcheck.check(taskdir / item.folder, prefix if not item.domain else "", legal, rules=True)
        errors += [say("skill.intake.check.draft.line", name=name, line=_clean(line, 300)) for line in result["errors"]]
        warnings += [say("skill.intake.check.draft.line", name=name, line=_clean(line, 300)) for line in result["warnings"]]
    except Exception:  # noqa: BLE001 - a draft the check cannot read is a problem of the draft
        errors.append(say("skill.intake.check.draft.line", name=name, line="skill check failed"))
    if str(fields.get(skillcatalog.ORIGIN_KEY, "")).strip() != source.get("origin") or str(fields.get(skillcatalog.ORIGIN_HASH_KEY, "")).strip().lower() != source.get("sha256"):
        errors.append(say("skill.intake.check.draft.origin", name=name, origin=_clean(source.get("origin"), 200), sha=str(source.get("sha256"))))
    if item.general:
        if name in (seal.get("general") or []) and _leave_holds(taskdir, item, seal):
            warnings.append(say("skill.intake.check.general.marked", name=name))
        else:
            errors.append(say("skill.intake.check.general", name=name, task=Path(task).name, slug=slug))
    return errors, warnings


def _taken(root: Path) -> Dict[str, Dict[str, Any]]:
    """The skills of the catalog the company has taken in, by name (lowercase). The first of two with one name."""
    out: Dict[str, Dict[str, Any]] = {}
    for item in skillcatalog.entries(root):
        if item["taken_in"]:
            out.setdefault(str(item["name"]).lower(), item)
    return out


def _skill_text(item: Dict[str, Any]) -> str:
    try:
        with open(item["folder"] / skillcatalog.SKILL_FILE, "rb") as handle:
            return handle.read(SKILL_READ).decode("utf-8", errors="replace")
    except OSError:
        return ""


def _ids(found: List[str]) -> str:
    return ", ".join(found[:LIST_CAP]) + (f" (+{len(found) - LIST_CAP})" if len(found) > LIST_CAP else "")


def _stray(taskdir: Path, named: Dict[str, Draft]) -> Tuple[List[str], List[str]]:
    """`(skills in DEV/ the proposal does not name, other files in DEV/)`: a skill nobody named would be promoted with the rest."""
    skills: List[str] = []
    others: List[str] = []
    seen = 0
    for here, folders, names in os.walk(taskdir / "DEV"):
        folders[:] = sorted(name for name in folders if not os.path.islink(os.path.join(here, name)))
        for name in sorted(names):
            seen += 1
            if seen > 2000:
                return skills, others
            relative = (Path(here) / name).relative_to(taskdir).as_posix()
            if draft_parts(relative) is not None and name == "SKILL.md":
                if relative not in named:
                    skills.append(relative)
            elif not any(relative.startswith(item.folder + "/") for item in named.values()) and not relative.startswith("DEV/_server/"):
                others.append(relative)
    return skills, others


def check(root: Path, task: str, slug: str) -> Dict[str, Any]:
    """Judge a proposal. Reads only; changes nothing and merges nothing. Returns `{task, slug, ok, errors, warnings, counts, missing, doubled, open_conflicts, general, drafts, other_files, next, exit_code}`:
    errors stop a promote, warnings are advice, `general` lists the drafts that have no attribute (each is told to every task: a person marks one before it may go on)."""
    taskdir = _task_dir(root, task)
    out: Dict[str, Any] = {"task": str(task), "slug": slug, "ok": False, "errors": [], "warnings": [], "counts": {key: 0 for key in GOES}, "missing": [], "doubled": [], "open_conflicts": [],
                           "general": [], "drafts": [], "other_files": []}
    errors, warnings = out["errors"], out["warnings"]

    def finish() -> Dict[str, Any]:
        del errors[PROBLEMS_CAP:]
        out["ok"] = not errors
        out["next"] = say("skill.intake.check.next.ok" if not errors else "skill.intake.check.next.errors", slug=slug)
        out["exit_code"] = 0 if not errors else 1
        out["task"] = Path(str(task)).name
        return out

    if taskdir is None:
        errors.append(say("skill.intake.task.missing", task=str(task)[:80]))
        return finish()
    if not SLUG.match(slug or "") or not (taskdir / INTAKE_DIR / slug).is_dir():
        if SLUG.match(slug or "") and slug in seal_slugs(taskdir):  # sealed, but its folder is gone or renamed
            errors.append(say("skill.intake.promote.tampered", slug=slug, task=Path(str(task)).name))
        else:
            errors.append(say("skill.intake.none", task=Path(str(task)).name, slug=str(slug)[:80]))
        return finish()
    seal, source = _seal(taskdir, slug), _source(taskdir, slug)
    paragraph_text = _texts(taskdir, slug, source, seal) if source else None
    if not source or paragraph_text is None:
        errors.append(say("skill.intake.check.tampered", what=f"{INTAKE_DIR}/{slug}"))
        return finish()
    now = skillcatalog.origin_hash(Path(source["origin"]))
    if now is None:
        warnings.append(say("skill.intake.check.gone", path=_clean(source["origin"], 200)))
    elif now != source.get("sha256"):
        errors.append(say("skill.intake.check.changed", now=now[:12], then=str(source.get("sha256"))[:12]))
    proposal = parse_proposal(taskdir / INTAKE_DIR / slug / PROPOSAL_FILE)
    if proposal is None or not proposal["rows"]:
        errors.append(say("skill.intake.check.noproposal", folder=f"{INTAKE_DIR}/{slug}"))
        return finish()
    rows = proposal["rows"]
    if proposal["cut"]:
        warnings.append(say("skill.intake.check.rows.cut", limit=ROWS_MAX))
    ids = [item["id"] for item in source.get("paragraphs", [])]
    seen: Dict[str, int] = {}
    for number, row in enumerate(rows, 1):
        seen[row["paragraph"]] = seen.get(row["paragraph"], 0) + 1
        if row["long"]:
            errors.append(say("skill.intake.check.row.long", n=number, limit=ROW_CHARS))
    out["missing"] = [item for item in ids if item not in seen]
    out["doubled"] = [item for item in ids if seen.get(item, 0) > 1]
    unknown = [item for item in seen if item not in ids]
    if out["missing"]:
        errors.append(say("skill.intake.check.missing", ids=_ids(out["missing"])))
    if out["doubled"]:
        errors.append(say("skill.intake.check.doubled", ids=_ids(out["doubled"])))
    if unknown:
        errors.append(say("skill.intake.check.unknown", ids=_ids([_clean(item, 20) for item in unknown])))
    taken = _taken(root)
    drafts = _drafts(root, taskdir, rows, errors, True)
    legal = skillcatalog.Legal(root)
    judged: set = set()
    settled = seal.get("settled") if isinstance(seal.get("settled"), dict) else {}
    for row in rows:
        if row["long"]:
            continue
        pid, goes = row["paragraph"], row["goes"]
        if goes not in GOES:
            errors.append(say("skill.intake.check.goes", id=_clean(pid, 20), goes=_clean(goes, 30)))
            continue
        if pid in ids and seen[pid] == 1:
            out["counts"][goes] += 1
        existing = taken.get(row["skill"].lower()) if row["skill"] else None
        if goes in NEEDS_EXISTING:
            if not row["skill"]:
                errors.append(say("skill.intake.check.existing.need", id=pid, goes=goes))
            elif existing is None:
                errors.append(say("skill.intake.check.existing.none", id=pid, name=_clean(row["skill"], 80)))
        if goes in NEEDS_DRAFT and not row["draft"]:
            errors.append(say("skill.intake.check.draft.need", id=pid, goes=goes))
        if goes in NEEDS_DRAFT and row["draft"]:
            parts = draft_parts(row["draft"])
            item = drafts.get("/".join(parts)) if parts else None
            if item is not None and item.relative not in judged:
                judged.add(item.relative)
                found_errors, found_warnings = _judge_draft(root, taskdir, item, row, source, seal, taken, legal, slug, str(task))
                errors += found_errors
                warnings += found_warnings
        if goes == "conflict":
            got = parse_conflict(row["why"])
            if got is None:
                errors.append(say("skill.intake.check.conflict.form", id=pid))
            else:
                if _quoted(got[0]) not in _norm(paragraph_text.get(pid, "")):
                    errors.append(say("skill.intake.check.conflict.theirs", id=pid))
                if existing is not None and _quoted(got[2]) not in _norm(_skill_text(existing)):
                    errors.append(say("skill.intake.check.conflict.ours", id=pid, name=existing["name"]))
            if not _keep(settled, row):
                out["open_conflicts"].append(pid)
    if out["open_conflicts"]:
        warnings.append(say("skill.intake.check.open", ids=_ids(out["open_conflicts"])))
    out["drafts"] = sorted(item.relative for item in drafts.values())
    out["general"] = sorted(item.name for item in drafts.values() if item.general)
    stray, others = _stray(taskdir, drafts)
    errors += [say("skill.intake.check.stray", path=path) for path in stray]
    out["other_files"] = others[:LIST_CAP]
    if others:
        warnings.append(say("skill.intake.check.otherfiles", count=len(others), names=", ".join(others[:5])))
    return finish()


# --- what the board reads --------------------------------------------------------------------------------------------------------------------------------

def _origin_place(root: Path, origin: Path) -> Tuple[str, str]:
    try:
        here = origin.resolve()
        for name, folder in skillcatalog.repo_folders(root):
            if folder.resolve() in here.parents or folder.resolve() == here:
                return "repo", str(name)
    except Exception:  # noqa: BLE001
        pass
    return "file", ""


def _record(root: Path, task: str, taskdir: Path, slug: str) -> Optional[Dict[str, Any]]:
    seal, source = _seal(taskdir, slug), _source(taskdir, slug)
    if not source:
        return None
    origin = Path(str(source.get("origin") or ""))
    texts = _texts(taskdir, slug, source, seal) or {}
    proposal = parse_proposal(taskdir / INTAKE_DIR / slug / PROPOSAL_FILE)
    rows = [row for row in (proposal or {"rows": []})["rows"] if not row["long"]]
    ids = {item["id"] for item in source.get("paragraphs", [])}
    counts = {key: 0 for key in GOES}
    conflicts: List[Dict[str, Any]] = []
    names: List[str] = []
    to = "company"
    taken = _taken(root) if any(row["goes"] == "conflict" for row in rows) else {}
    settled = seal.get("settled") if isinstance(seal.get("settled"), dict) else {}
    done: set = set()
    for row in rows:
        pid, goes = row["paragraph"], row["goes"]
        if pid not in ids or pid in done or goes not in GOES:
            continue
        done.add(pid)
        counts[goes] += 1
        if goes in NEEDS_DRAFT and row["draft"]:
            parts = draft_parts(row["draft"])
            if parts:
                if parts[2] == "domains" and to == "company":
                    to = f"domain:{_clean(parts[3], 60)}"
                if _clean(parts[-2], 80) not in names:
                    names.append(_clean(parts[-2], 80))
        if goes == "conflict":
            got = parse_conflict(row["why"])
            existing = taken.get(row["skill"].lower()) if row["skill"] else None
            if got is not None:
                keep = _keep(settled, row)
                conflicts.append({"paragraph": pid, "theirs": {"text": _clean(got[0], TEXT_CAP), "where": _clean(got[1], TEXT_CAP)},
                                  "ours": {"text": _clean(got[2], TEXT_CAP), "where": _clean(got[3], TEXT_CAP), "skill": _clean(existing["name"] if existing else row["skill"], 80)}, "keep": keep})
    allowed = seal.get("general") if isinstance(seal.get("general"), list) else []
    generals = [{"name": _clean(item.name, 80), "allowed": item.name in allowed and _leave_holds(taskdir, item, seal)} for item in sorted(_drafts(root, taskdir, rows, [], False).values(), key=lambda one: one.relative) if item.general]
    data = tasks.read(root, task) or {}
    now = skillcatalog.origin_hash(origin) if origin.is_absolute() else None
    if now is not None and now != source.get("sha256"):
        state = "changed"
    elif (data.get("promote") or {}).get("state") == "done":
        state = "taken_in"
    elif not rows:
        state = "sorting"
    elif any(not item["keep"] for item in conflicts) or any(not item["allowed"] for item in generals):
        state = "waits"
    else:
        state = "ready"
    place, place_name = _origin_place(root, origin)
    return {"task": Path(task).name, "slug": slug, "origin": _clean(origin.parent.name if origin.name.lower() == "skill.md" else origin.name, 80), "origin_place": place, "origin_name": _clean(place_name, 80),
            "to": to, "state": state, "counts": counts, "conflicts": conflicts, "generals": generals, "skills": names, "_at": str(source.get("scanned_at") or "")}


def _lost_record(task: str, taskdir: Path, slug: str) -> Dict[str, Any]:
    seal = _seal(taskdir, slug)
    origin = Path(str(seal.get("origin") or slug))
    return {"task": Path(task).name, "slug": slug, "origin": _clean(origin.parent.name if origin.name.lower() == "skill.md" else origin.name, 80), "origin_place": "file", "origin_name": "", "to": "company",
            "state": "changed", "tampered": True, "counts": {key: 0 for key in GOES}, "conflicts": [], "generals": [], "skills": [], "_at": "9"}


def records(root: Path) -> List[Dict[str, Any]]:
    """One record per take-in of every task that is not archived, the newest first, for the board:
    `{task, slug, origin, origin_place: repo|file, origin_name, to: company|domain:<name>, state: sorting|waits|ready|taken_in|changed, counts: {knowledge, have, add, conflict, new},
    conflicts: [{paragraph, theirs: {text, where}, ours: {text, where, skill}, keep: ""|theirs|ours}], generals: [{name, allowed}] (the drafts with no attribute; `waits` until each is allowed too), skills: [names]}`. Never raises: a task folder that cannot be read is left out. The texts are
    cleaned (no control or invisible characters) and cut to TEXT_CAP characters."""
    found: List[Dict[str, Any]] = []
    try:
        folders = tasks.folders(root)
    except Exception:  # noqa: BLE001
        return []
    for task in folders:
        try:
            taskdir = root / task
            for slug in seal_slugs(taskdir):
                if not (taskdir / INTAKE_DIR / slug).is_dir():  # sealed, folder gone or renamed: shown as changed, never as ready
                    found.append(_lost_record(task, taskdir, slug))
            if not (taskdir / INTAKE_DIR).is_dir():
                continue
            for slug in slugs(taskdir):
                try:
                    one = _record(root, task, taskdir, slug)
                except Exception:  # noqa: BLE001 - one take-in that cannot be read is not the others' problem
                    one = None
                if one is not None:
                    found.append(one)
        except Exception:  # noqa: BLE001
            continue
    found.sort(key=lambda item: item["_at"], reverse=True)
    for item in found:
        item.pop("_at", None)
    return found


# --- the person's choices ---------------------------------------------------------------------------------------------------------------------------------

def _state_for(root: Path, task: str, slug: str) -> str:
    taskdir = _task_dir(root, task)
    one = _record(root, f"{tasks.TASKS_DIR}/{Path(str(task)).name}", taskdir, slug) if taskdir else None
    return one["state"] if one else "sorting"


def settle(root: Path, task: str, slug: str, paragraph: str, keep: str) -> Dict[str, Any]:
    """Record the person's choice for a conflict: keep `theirs` (the outside sentence) or `ours` (the company's). It may be changed. The board calls this for the person; `harness skill settle` asks
    for a person at the terminal first. Kept in the seal (`.task/`, written by the harness only), and copied to `INTAKE/<slug>/settled.json` for the agent to read."""
    taskdir = _task_dir(root, task)
    if taskdir is None:
        raise _error("skill.intake.task.missing", task=str(task)[:80])
    if keep not in ("theirs", "ours"):
        raise _error("skill.intake.settle.keep")
    if not SLUG.match(slug or "") or not (taskdir / INTAKE_DIR / slug).is_dir():
        raise _error("skill.intake.none", task=Path(str(task)).name, slug=str(slug)[:80])
    proposal = parse_proposal(taskdir / INTAKE_DIR / slug / PROPOSAL_FILE)
    conflicts = {row["paragraph"]: row for row in (proposal or {"rows": []})["rows"] if row["goes"] == "conflict" and not row["long"]}
    pid = str(paragraph or "").strip().lower()
    if pid not in conflicts:
        raise _error("skill.intake.settle.paragraph", paragraph=_clean(paragraph, 20), slug=slug)
    stamp = _row_hash(conflicts[pid])
    if not stamp:
        raise _error("skill.intake.check.conflict.form", id=pid)
    path = _seal_file(taskdir, slug)
    with state_lock(path):
        seal = _seal(taskdir, slug)
        if not seal:
            raise _error("skill.intake.check.tampered", what=f"{INTAKE_DIR}/{slug}")
        settled = seal.get("settled") if isinstance(seal.get("settled"), dict) else {}
        settled[pid] = {"keep": keep, "row": stamp}  # bound to the row as the person saw it: a changed row is not settled any more (`_keep`)
        seal["settled"] = settled
        atomic_write(path, seal)
    shown = {key: one["keep"] for key, one in settled.items() if isinstance(one, dict) and one.get("keep") in ("theirs", "ours")}
    try:
        (taskdir / INTAKE_DIR / slug / SETTLED_FILE).write_text(json.dumps(shown, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        pass
    return {"task": Path(str(task)).name, "slug": slug, "paragraph": pid, "keep": keep, "settled": dict(sorted(shown.items())), "state": _state_for(root, task, slug),
            "next": say("skill.intake.settle.done", paragraph=pid, keep=keep)}


def mark_general(root: Path, task: str, slug: str, name: str, on: bool = True) -> Dict[str, Any]:
    """A person allows a draft that has no attribute (every task will be told its name). `harness skill settle --general <name>`; the check refuses such a draft until then."""
    taskdir = _task_dir(root, task)
    if taskdir is None:
        raise _error("skill.intake.task.missing", task=str(task)[:80])
    if not SLUG.match(slug or "") or not (taskdir / INTAKE_DIR / slug).is_dir():
        raise _error("skill.intake.none", task=Path(str(task)).name, slug=str(slug)[:80])
    proposal = parse_proposal(taskdir / INTAKE_DIR / slug / PROPOSAL_FILE)
    named = {parts[-2] for parts in (draft_parts(row["draft"]) for row in (proposal or {"rows": []})["rows"] if row["draft"]) if parts}
    if name not in named:
        raise _error("skill.intake.settle.general.none", name=_clean(name, 80), slug=slug)
    path = _seal_file(taskdir, slug)
    with state_lock(path):
        seal = _seal(taskdir, slug)
        if not seal:
            raise _error("skill.intake.check.tampered", what=f"{INTAKE_DIR}/{slug}")
        general = [item for item in seal.get("general") or [] if item != name] + ([name] if on else [])
        seal["general"] = sorted(general)
        held = dict(seal.get("general_sha")) if isinstance(seal.get("general_sha"), dict) else {}
        for item in _drafts(root, taskdir, proposal["rows"], [], False).values():
            if item.name == name:
                now = _draft_sha(taskdir, item) if on else None
                if on and now is None:
                    raise _error("skill.intake.settle.general.none", name=_clean(name, 80), slug=slug)  # cannot judge the draft: no leave
                if now:
                    held[item.relative] = now
                else:
                    held.pop(item.relative, None)
        seal["general_sha"] = held
        atomic_write(path, seal)
    return {"task": Path(str(task)).name, "slug": slug, "general": seal["general"], "next": say("skill.intake.settle.general.done" if on else "skill.intake.settle.general.off", name=name)}


def allow_general(root: Path, task: str, slug: str, name: str, on: bool = True) -> Dict[str, Any]:
    """The name the board calls: a person allows (`on`) or takes back the leave for a draft with no attribute. The same as `mark_general`."""
    return mark_general(root, task, slug, name, on)


# --- the promote waits ------------------------------------------------------------------------------------------------------------------------------------

def require_promotable(root: Path, task: str) -> None:
    """Called where a `kb` task's promote is planned (`task.make_plan`): a task with a take-in is promoted only when its proposal is sorted, no conflict is open, the original is as it was scanned, and
    `check` finds no error. Raises a CommandError that says which. A task with no take-in: nothing happens."""
    taskdir = _task_dir(root, task)
    if taskdir is None:
        return
    lost = _lost(taskdir)  # the seals in `.task/intake/` count too: a folder removed or renamed does not skip the guards
    if lost:
        raise _error("skill.intake.promote.tampered", slug=_clean(lost[0], 60), task=taskdir.name)
    if not (taskdir / INTAKE_DIR).is_dir():
        return
    for slug in slugs(taskdir):
        one = _record(root, f"{tasks.TASKS_DIR}/{taskdir.name}", taskdir, slug)
        if one is None:
            raise _error("skill.intake.check.tampered", what=f"{INTAKE_DIR}/{slug}")
        if one["state"] == "changed":
            raise _error("skill.intake.promote.changed", slug=slug)
        if one["state"] == "sorting":
            raise _error("skill.intake.promote.sorting", slug=slug)
        open_ids = [item["paragraph"] for item in one["conflicts"] if not item["keep"]]
        if open_ids:
            raise _error("skill.intake.promote.open", slug=slug, ids=_ids(open_ids))
        found = check(root, taskdir.name, slug)
        if found["errors"]:
            raise _error("skill.intake.promote.problem", slug=slug, count=len(found["errors"]), first=_clean(found["errors"][0], 300), task=taskdir.name)
