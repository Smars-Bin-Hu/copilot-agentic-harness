"""Target repositories: git repositories outside the harness folder that a task reads from and promotes into.

Policy `target.json` (override: `target.override.json`):
  repos_root  a folder; every subfolder that is a git repository is a target, named after the folder
  repos       name -> {path?, base_ref?, refused_paths?}: a repository elsewhere, or settings for a found one
  base_ref    the branch files are read from (default main)
  protected_branches  git-style globs (case does not matter): branches the gate never lets an agent push to (default main, master, develop, release/*);
              `repos.<name>.protected_branches` replaces the list for one repository

A repository with `knowledge_base: true` is the team's knowledge base (M8-7): promote writes it straight onto its base
branch and commits once, instead of making a branch and leaving the commit to the person. Reads of its files are
logged (M8-8). A `path` that is not absolute is taken from the harness folder (`knowledge-base`).

Everything here reads. Nothing writes to a target repository. git is run with an argument list, never through a shell.
"""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import config, filecache, gitread, messages, pace, repo_paths, schema
from .paths import policies_dir
from . import once, procenv, procrun

POLICY_NAME = "target"
REPO_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
DEFAULT_GIT_TIMEOUT = 30
BRANCH = re.compile(r"^feature/[A-Za-z0-9_]{1,60}$")
REGULAR_FILE_MODES = ("100644", "100755")
DEFAULT_PROTECTED = gitread.DEFAULT_PROTECTED
LONG_PATH_WARNING = 90  # characters; a request folder and a repository path add about 150 more, Windows stops at 260

_PATHS = {"type": "array", "items": {"type": "string", "minLength": 1}}
_PATTERNS = {"type": "array", "items": {"type": "string", "minLength": 1}}
POLICY_SCHEMA = {
    "type": "object",
    "required": ["schema_version", "repos_root", "repos", "base_ref", "refused_paths"],
    "properties": {
        "schema_version": {"type": "integer", "enum": [1]},
        "repos_root": {"type": "string"},
        "repos": {
            "type": "object",
            "additionalProperties": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "base_ref": {"type": "string", "minLength": 1}, "refused_paths": _PATHS, "knowledge_base": {"type": "boolean"}, "protected_branches": _PATTERNS},
                "additionalProperties": False,
            },
        },
        "base_ref": {"type": "string", "minLength": 1},
        "refused_paths": _PATHS,
        "git_timeout_seconds": {"type": "integer", "minimum": 1},
        "protected_branches": _PATTERNS,
    },
}


TargetError = gitread.GitError  # a target repository cannot be found or read


@dataclass
class Repo:
    name: str
    path: Path
    base_ref: str
    refused_paths: List[str] = field(default_factory=list)
    knowledge_base: bool = False  # promote commits onto the base branch; reads are logged
    protected_branches: List[str] = field(default_factory=lambda: list(DEFAULT_PROTECTED))  # the gate never lets an agent push to these


@dataclass
class Targets:
    configured: bool
    repos: Dict[str, Repo]
    problems: List[str]
    timeout: int = DEFAULT_GIT_TIMEOUT
    protected_branches: List[str] = field(default_factory=lambda: list(DEFAULT_PROTECTED))

    def names(self) -> List[str]:
        return sorted(self.repos)

    def get(self, name: str) -> Repo:
        if name not in self.repos:
            known = messages.joined(self.names()) or messages.text("target.none")
            raise TargetError(messages.text("target.unknown", name=name, known=known))
        return self.repos[name]


def validate_policy(policy: Dict[str, Any]) -> None:
    schema.check(policy, POLICY_SCHEMA, POLICY_NAME + ".json")
    for name in policy["repos"]:
        if not REPO_NAME.match(name):
            raise ValueError(f"Invalid {POLICY_NAME}.json: repo name {name!r} may only hold letters, digits, `_`, `.` and `-`")
    patterns = list(policy["refused_paths"])
    for entry in policy["repos"].values():
        patterns += entry.get("refused_paths", [])
    for pattern in patterns:
        repo_paths.glob_regex(pattern)


def expand(raw: str, root: Optional[Path] = None) -> Path:
    """`~` and environment variables (`%USERPROFILE%`, `$HOME`) in a configured path. With `root`: a path that is not absolute is under it."""
    path = Path(procenv.expandvars(procenv.expanduser(raw.strip())))
    return path if root is None or path.is_absolute() else root / path


def is_repo(path: Path) -> bool:
    return path.is_dir() and (path / ".git").exists()


def load(root: Path) -> Targets:
    """The configured repositories. Problems (a missing folder, a settings-only entry for an unknown name) are listed, not raised."""
    policy = config.load_policy(root, POLICY_NAME)
    validate_policy(policy)
    timeout = policy.get("git_timeout_seconds", DEFAULT_GIT_TIMEOUT)
    base_ref, refused = policy["base_ref"], list(policy["refused_paths"])
    protected = list(policy.get("protected_branches", DEFAULT_PROTECTED))
    problems: List[str] = []
    repos: Dict[str, Repo] = {}
    base = policy["repos_root"].strip()
    if base:
        folder = expand(base)
        if not folder.is_dir():
            problems.append(messages.text("target.root.missing", folder=folder))
        else:
            for child in sorted(folder.iterdir(), key=lambda item: item.name.lower()):
                if REPO_NAME.match(child.name) and is_repo(child):
                    repos[child.name] = Repo(child.name, child, base_ref, list(refused), protected_branches=list(protected))
    for name, entry in policy["repos"].items():
        if entry.get("path", "").strip():
            location = expand(entry["path"], root)
            if not is_repo(location):
                problems.append(messages.text("target.not_git", name=name, location=location))
                continue
            repos[name] = Repo(name, location, base_ref, list(refused), protected_branches=list(protected))
        elif name not in repos:
            problems.append(messages.text("target.no_path", name=name))
            continue
        repo = repos[name]
        repo.base_ref = entry.get("base_ref", repo.base_ref)
        repo.refused_paths = list(entry.get("refused_paths", repo.refused_paths))
        repo.knowledge_base = bool(entry.get("knowledge_base", False))
        repo.protected_branches = list(entry.get("protected_branches", repo.protected_branches))
    return Targets(configured=bool(base or policy["repos"]), repos=repos, problems=problems, timeout=timeout, protected_branches=protected)


def protected_for(found: Optional[Targets], directory: Optional[str]) -> List[str]:
    """The protected branch patterns for a push made in `directory` (the repository that holds it, else the top-level list). With no directory (the place is not known) every list there is counts: the strictest reading. Never raises."""
    try:
        if found is None:
            return list(DEFAULT_PROTECTED)
        if directory is None:
            merged = list(found.protected_branches)
            for repo in found.repos.values():
                merged += [item for item in repo.protected_branches if item not in merged]
            return merged
        here = os.path.realpath(directory)
        best: Optional[Repo] = None
        for repo in found.repos.values():
            base = os.path.realpath(str(repo.path))
            if here == base or here.startswith(base.rstrip(os.sep) + os.sep):
                if best is None or len(str(repo.path)) > len(str(best.path)):
                    best = repo
        return list(best.protected_branches if best else found.protected_branches)
    except Exception:  # noqa: BLE001 - the strictest list that is always there
        return list(DEFAULT_PROTECTED)


def is_protected(branch: str, patterns: List[str]) -> bool:
    """Whether `branch` matches one of the git-style globs of `protected_branches` (`*` also crosses `/`); case does not matter. The gate uses the same rule for a push."""
    low = branch.lower()
    return any(fnmatch.fnmatchcase(low, item.strip().lower()) for item in patterns if item.strip())


def diagnose(root: Path, error: BaseException) -> Tuple[str, str]:
    """`(file, what is wrong)` for a target policy that cannot be read (1.7.38, C13 F2b): the first of its three files (`target.json`, the company's, the person's) that is not valid JSON or not an object; else the
    first layer that makes the merged policy one the schema refuses; else `target.json` with the fault as it was raised. For the gate, which refuses what may write into a target meanwhile, and for `harness doctor`."""
    merged: Any = {}
    seen: List[Tuple[str, Any]] = []
    for suffix in ("", ".company", ".override"):
        name = f"{POLICY_NAME}{suffix}.json"
        path = policies_dir(root) / name
        if not path.is_file():
            if not suffix:
                return name, "the file is missing"
            continue
        try:
            data = config.read_json(path)
        except (OSError, ValueError) as problem:
            return name, " ".join(str(problem).split())[:200]
        if not isinstance(data, dict):
            return name, "the file is not an object"
        seen.append((name, data))
    for name, data in seen:
        try:
            merged = config.deep_merge(merged, data)
            validate_policy(merged)
        except Exception as problem:  # noqa: BLE001 - the layer that made the policy wrong
            return name, " ".join(str(problem).split())[:200]
    return f"{POLICY_NAME}.json", " ".join(str(error).split())[:200]


KB_DIR = "knowledge-base"  # where a team puts its knowledge base when it is not registered as a repository
COMPANY_DIR = "company"  # in a knowledge base: the company's standards, skills and instructions (`company.py`)
KB_IGNORED = {"README.md", ".gitkeep", ".gitignore", ".DS_Store"}  # what is no content: the shipped placeholder and housekeeping files


def knowledge_base_content(folder: Path) -> List[Path]:
    """The items of a knowledge base folder that are content (not the README, not hidden files). Empty when the folder is missing."""
    if not folder.is_dir():
        return []
    return [item for item in sorted(folder.iterdir()) if item.name not in KB_IGNORED and not item.name.startswith(".")]


def kb_status(root: Path) -> Dict[str, Any]:
    """The one answer to "is there a knowledge base" (1.9.5, U-m). `has`: a knowledge base with content (the first one that has some; what the Knowledge base page and the Enter screen read);
    `company`: it has a `company/` folder, where the packs, the standards and the skills of the company live (what the Tool packs page and Add connection read); `name`, `path` of the first. Both
    pages said different things for a base with content and no company folder: now each asks this and says which of the two is missing."""
    name, path = "", None
    for found_name, found_path in knowledge_bases(root):
        if knowledge_base_content(found_path):
            name, path = found_name, found_path
            break
    folder = company_folder(root)
    return {"has": path is not None or folder is not None, "company": folder is not None, "name": name, "path": str(path) if path is not None else ""}


def kb_registered(root: Path) -> bool:
    """Is `knowledge-base/` registered as a target repository (an entry with `knowledge_base: true` that points at it)?"""
    try:
        kb = (root / KB_DIR).resolve()
        return any(folder.resolve() == kb for name, folder in knowledge_bases(root) if name != KB_DIR)
    except OSError:
        return True  # cannot tell: do not nag


def company_folder(root: Path) -> Optional[Path]:
    """`company/` of the first knowledge base that has one. Reads the policy only, as `knowledge_bases` does. Once per judgment of a tool call (`once`): the gate asks for it many times."""
    return once.value(("company_folder", str(root)), lambda: _company_folder(root))


def _company_folder(root: Path) -> Optional[Path]:
    """1.9.2 (P3): rested with the knowledge bases (one look at the folders for a generation, not for each ask)."""
    return filecache.rested(("company_folder", str(root)), lambda: _company_folder_now(root))


def _company_folder_now(root: Path) -> Optional[Path]:
    return next((path / COMPANY_DIR for _name, path in knowledge_bases(root) if (path / COMPANY_DIR).is_dir()), None)


def _registered(root: Path) -> List[Tuple[str, Path]]:
    """The knowledge bases the target policy registers. Raises when the policy cannot be read (`knowledge_bases` swallows that; `kb_fault` reports it)."""
    found: List[Tuple[str, Path]] = []
    policy = config.load_policy(root, POLICY_NAME)
    base = str(policy.get("repos_root") or "").strip()
    for name, entry in (policy.get("repos") or {}).items():
        if not isinstance(entry, dict) or not entry.get("knowledge_base"):
            continue
        raw = str(entry.get("path") or "").strip()
        if raw:
            found.append((name, expand(raw, root)))
        elif base:
            found.append((name, expand(base) / name))
    return found


def kb_fault(root: Path) -> Optional[Tuple[str, str]]:
    """`(file, what is wrong)` when the list of knowledge bases cannot be read from the target policy (1.7.38, C13 F2c), else None. `knowledge_bases` swallows that fault and answers with `knowledge-base/` only, so a knowledge base
    registered somewhere else, and the company tool packs in it, are not seen. The gate holds the programs it can still place from the text of the files (`govern.kb_systems`) and `harness doctor` says ERROR. Never raises."""
    try:
        _registered(root)
        return None
    except Exception as error:  # noqa: BLE001 - this is the fault
        try:
            return diagnose(root, error)
        except Exception:  # noqa: BLE001
            return f"{POLICY_NAME}.json", " ".join(str(error).split())[:200]


def knowledge_bases(root: Path) -> List[Tuple[str, Path]]:
    """(name, folder) of every knowledge base: the registered ones and `knowledge-base/` of the harness folder.

    Reads the policy only (no git, no listing of repos_root): a hook calls it for every tool call. Never raises. A policy that cannot be read gives `knowledge-base/` only: `kb_fault` says so, and the gate does not let that
    pass in silence (`govern.kb_systems`). Worked out once per judgment of a tool call (`once`, hook concurrency) and once per board drawing (`filecache.one_pass`, 1.9.x); outside both, every call reads the
    policy again. Each caller gets its own list.
    """
    if once.active():
        return list(once.value(("knowledge_bases", str(root)), lambda: _knowledge_bases(root)))
    if filecache.passing():
        return list(filecache.in_pass(f"knowledge_bases\0{root}", lambda: _knowledge_bases(root)))
    return _knowledge_bases(root)


def _knowledge_bases(root: Path) -> List[Tuple[str, Path]]:
    """1.9.2 (P3): in the board's process the list stands for a generation of the rest (`treewatch`): the policy that registers them is read again at the start, every 4 hours and when the harness writes it."""
    found = filecache.rested(("knowledge_bases", str(root)), lambda: _knowledge_bases_now(root), deep=True)
    for _name, folder in found:
        filecache.rest_add(folder)  # what is read from a knowledge base's folder rests with them
    return found


def _knowledge_bases_now(root: Path) -> List[Tuple[str, Path]]:
    try:
        found = _registered(root)
    except Exception:  # noqa: BLE001 - a broken policy must not stop a hook; `kb_fault` reports it
        found = []
    default = root / KB_DIR
    try:
        known = {path.resolve() for _name, path in found}
        if default.resolve() not in known:
            found.append((KB_DIR, default))
    except OSError:
        pass
    return found


# --- reading a repository ---------------------------------------------------------------------


def git(repo: Repo, *arguments: str, timeout: int = DEFAULT_GIT_TIMEOUT, allow_failure: bool = False) -> bytes:
    """Run `git -C <repo> ...` and return its stdout as bytes. Raises TargetError on failure unless `allow_failure`."""
    return gitread.run(repo.path, repo.name, *arguments, timeout=timeout, allow_failure=allow_failure)


def run_step(path: Path, arguments: List[str], timeout: int = DEFAULT_GIT_TIMEOUT) -> Tuple[int, str]:
    """`git -C <path> <arguments>` as one step of something a person asked for: (exit code, what git said). Never raises."""
    timeout = int(pace.scaled(timeout))  # 1.8.15
    try:
        done = procrun.run(gitread.command(path, arguments), capture_output=True, timeout=timeout, env=gitread.env(), check=False)
    except (FileNotFoundError, PermissionError):
        return 127, messages.text("target.git.missing")
    except subprocess.TimeoutExpired:
        return 124, messages.text("target.timeout", timeout=timeout)
    said = (done.stderr or done.stdout).decode("utf-8", errors="replace").strip()
    return done.returncode, said


def valid_branch(name: str) -> bool:
    """`feature/` and then letters, digits and `_`: no `-`, `.` or `/` in the name."""
    return bool(BRANCH.match(name))


def tracked_files(repo: Repo, commit: str, relative: str, timeout: int = DEFAULT_GIT_TIMEOUT) -> List[Tuple[str, str, str]]:
    """(mode, blob sha, path) of every file `commit` has at `relative`: that file, or everything under that folder."""
    raw = git(repo, "ls-tree", "-r", "-z", commit, "--", relative, timeout=timeout).decode("utf-8", errors="replace")
    found = []
    for line in raw.split("\0"):
        if not line:
            continue
        info, _, path = line.partition("\t")
        mode, _kind, blob = info.split(" ")
        found.append((mode, blob, path))
    return found


def read_blob(repo: Repo, blob: str, timeout: int = DEFAULT_GIT_TIMEOUT) -> bytes:
    """The bytes of a file as git stores it: no line-ending conversion. One read in `read_blobs` before is not asked again."""
    with _KEPT_LOCK:
        kept = _BLOBS.get((str(repo.path), blob))
    if kept is not None:
        return kept
    return _keep_blob(repo, blob, git(repo, "cat-file", "blob", blob, timeout=timeout))


# --- what a commit holds, read once (1.7.42) ------------------------------------------------------------------------------------------------------------------------
# A promote asked git once for every file, and once more for every folder above a new file (is a file in the way, a name in another letter case?). On a work computer a
# process costs a second or more: a dry run of 45 files started 300 of them. A commit and a blob never change, so what was read is kept for this process.

TREES_KEPT = 8  # the trees of the newest commits read: a board that runs for days does not keep every commit it ever looked at
BLOBS_KEPT_BYTES = 64 * 1024 * 1024
_TREES: Dict[Tuple[str, str], "Tree"] = {}
_BLOBS: Dict[Tuple[str, str], bytes] = {}
_KEPT_LOCK = threading.Lock()  # (hook concurrency) the board judges calls of several sessions in threads of one process; both dicts are read, filled and trimmed under it. Never held while git runs: two threads may read the same commit once each, which is harmless


class Tree:
    """Every entry of a commit from one `git ls-tree -r -t`: files, links and submodules, and the folders too."""

    def __init__(self, raw: str) -> None:
        self.entries: Dict[str, Tuple[str, str, str]] = {}  # path -> (mode, type, sha)
        self.children: Dict[str, List[Tuple[str, str]]] = {}  # folder ("" is the top) -> (type, name) of what it holds directly
        for line in raw.split("\0"):
            if not line:
                continue
            info, _, path = line.partition("\t")
            mode, kind, sha = info.split(" ")
            self.entries[path] = (mode, kind, sha)
            folder, _, name = path.rpartition("/")
            self.children.setdefault(folder, []).append((kind, name))

    def files(self, relative: str) -> List[Tuple[str, str, str]]:
        """What `tracked_files` answers: (mode, sha, path) of that file, or of everything under that folder."""
        found = self.entries.get(relative)
        if found is None:
            return []
        if found[1] != "tree":
            return [(found[0], found[2], relative)]
        prefix = relative + "/"
        return [(mode, sha, path) for path, (mode, kind, sha) in self.entries.items() if kind != "tree" and path.startswith(prefix)]

    def names_in(self, folder: str) -> List[Tuple[str, str]]:
        """(type, name) of what `folder` holds directly ("" is the top); nothing when there is no such folder."""
        return list(self.children.get(folder, []))


def tree(repo: Repo, commit: str, timeout: int = DEFAULT_GIT_TIMEOUT) -> Tree:
    """Everything `commit` holds, read with one git process the first time."""
    key = (str(repo.path), commit)
    with _KEPT_LOCK:
        held = _TREES.get(key)
    if held is not None:
        return held
    raw = git(repo, "ls-tree", "-r", "-t", "-z", "--full-tree", commit, timeout=timeout).decode("utf-8", errors="replace")
    made = Tree(raw)
    with _KEPT_LOCK:
        while len(_TREES) >= TREES_KEPT and key not in _TREES:
            _TREES.pop(next(iter(_TREES)))
        _TREES[key] = made
    return made


def _keep_blob(repo: Repo, blob: str, content: bytes) -> bytes:
    with _KEPT_LOCK:
        if sum(len(item) for item in _BLOBS.values()) + len(content) > BLOBS_KEPT_BYTES:
            _BLOBS.clear()
        _BLOBS[(str(repo.path), blob)] = content
    return content


def read_blobs(repo: Repo, blobs: List[str], timeout: int = DEFAULT_GIT_TIMEOUT) -> None:
    """Read these blobs with one `git cat-file --batch` (a few hundred per process), so that `read_blob` has them without a process each."""
    with _KEPT_LOCK:
        wanted = [blob for blob in dict.fromkeys(blobs) if blob and (str(repo.path), blob) not in _BLOBS]
    if not wanted:
        return
    for blob, content in gitread.blobs(repo.path, repo.name, wanted, max(timeout, DEFAULT_GIT_TIMEOUT)).items():
        _keep_blob(repo, blob, content)


def text(repo: Repo, *arguments: str, timeout: int = DEFAULT_GIT_TIMEOUT) -> str:
    return git(repo, *arguments, timeout=timeout).decode("utf-8", errors="replace").strip()


def ref_commit(repo: Repo, timeout: int = DEFAULT_GIT_TIMEOUT) -> str:
    """The commit `base_ref` points to now, or an empty string when the repository has no such branch."""
    out = git(repo, "rev-parse", "--verify", "--quiet", f"{repo.base_ref}^{{commit}}", timeout=timeout, allow_failure=True)
    return out.decode("ascii", errors="replace").strip()


def commit_date(repo: Repo, commit: str, timeout: int = DEFAULT_GIT_TIMEOUT) -> str:
    return text(repo, "log", "-1", "--format=%cI", commit, timeout=timeout)


def current_branch(repo: Repo, timeout: int = DEFAULT_GIT_TIMEOUT) -> str:
    """The checked-out branch, or `(detached)`."""
    out = git(repo, "symbolic-ref", "--short", "-q", "HEAD", timeout=timeout, allow_failure=True)
    return out.decode("utf-8", errors="replace").strip() or "(detached)"


def dirty_paths(repo: Repo, timeout: int = DEFAULT_GIT_TIMEOUT) -> List[str]:
    """Paths with uncommitted changes, untracked files included. Empty means a clean working tree."""
    raw = git(repo, "status", "--porcelain", "-z", "--untracked-files=all", timeout=timeout)
    found = []
    entries = raw.decode("utf-8", errors="replace").split("\0")
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) > 3:
            found.append(entry[3:])
            if entry[0] in "RC":  # a rename or a copy: the path it came from follows, without a status (1.7.43: it was read as a path of its own)
                index += 1
    return found


def look(repo: Repo, timeout: int = DEFAULT_GIT_TIMEOUT) -> Dict[str, Any]:
    """What a promote asks of a repository before it writes, with two git processes, not four (1.7.43): `{commit, branch, dirty, heads}`, the answers of
    `ref_commit`, `current_branch`, `dirty_paths`, and the names of the local branches. A base that no ref spells (a sha) is asked of git as before."""
    raw = git(repo, "status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all", timeout=timeout).decode("utf-8", errors="replace").split("\0")
    branch, dirty = "(detached)", []
    index = 0
    while index < len(raw):
        entry = raw[index]
        index += 1
        if entry.startswith("# branch.head "):
            branch = entry[len("# branch.head "):] or "(detached)"
        elif entry[:2] == "1 ":
            dirty.append(entry.split(" ", 8)[-1])
        elif entry[:2] == "2 ":
            dirty.append(entry.split(" ", 9)[-1])
            index += 1  # the path it had before follows
        elif entry[:2] == "u ":
            dirty.append(entry.split(" ", 10)[-1])
        elif entry[:2] in ("? ", "! "):
            dirty.append(entry[2:])
    refs: Dict[str, str] = {}
    for line in git(repo, "for-each-ref", "--format=%(refname) %(objectname) %(*objectname)", timeout=timeout).decode("utf-8", errors="replace").splitlines():
        parts = line.split(" ")
        if len(parts) >= 2:
            refs[parts[0]] = parts[2] if len(parts) > 2 and parts[2] else parts[1]  # a tag that names a tag object: the commit it points at
    name = repo.base_ref
    spelled = [name] if name.startswith("refs/") else [f"refs/{name}", f"refs/tags/{name}", f"refs/heads/{name}", f"refs/remotes/{name}", f"refs/remotes/{name}/HEAD"]  # the order git reads a name in
    commit = next((refs[ref] for ref in spelled if ref in refs), None)
    return {"commit": commit if commit is not None else ref_commit(repo, timeout), "branch": branch, "dirty": dirty,
            "heads": {ref[len("refs/heads/"):] for ref in refs if ref.startswith("refs/heads/")}}


def summary(repo: Repo, timeout: int = DEFAULT_GIT_TIMEOUT) -> Dict[str, Any]:
    """What a person needs to see about one repository."""
    commit = ref_commit(repo, timeout)
    dirty = dirty_paths(repo, timeout)
    return {
        "name": repo.name,
        "path": str(repo.path),
        "base_ref": repo.base_ref,
        "base_commit": commit[:12],
        "base_commit_date": commit_date(repo, commit, timeout) if commit else "",
        "has_base_ref": bool(commit),
        "current_branch": current_branch(repo, timeout),
        "clean": not dirty,
        "uncommitted_files": len(dirty),
        "refused_paths": repo.refused_paths,
        "knowledge_base": repo.knowledge_base,
    }


# --- where the harness itself lives -----------------------------------------------------------


def location_warnings(root: str, windows: Optional[bool] = None) -> List[str]:
    """Paths that cause trouble for request folders: a long one (Windows stops at 260) and a synced one (OneDrive)."""
    found = []
    on_windows = os.name == "nt" if windows is None else windows
    if on_windows and len(root) > LONG_PATH_WARNING:
        found.append(messages.text("target.windows.long", length=len(root)))
    if "onedrive" in root.lower():
        found.append(messages.text("target.windows.onedrive"))
    return found
