# Self-update: the interface

The board finds a newer release (a tag) of the harness and installs it on one click. Three parts share this interface: `core/updatecheck.py`, `core/updateapply.py`, and the board (`boardserve.py`, `ready.py`, `web/enter.js`).

## Source

The policy `task`, key `update` (an `*.override.json` can change it):

| Key | Meaning |
| --- | --- |
| `enabled` | `false`: no check, no button |
| `repo` | What `git ls-remote --tags --refs <repo>` is asked: a URL, or a local path |
| `zip` | Where the package of a tag is, with `{tag}` in it: an `https://` URL, or a local path |
| `tag_prefix` | The release line this copy follows: only the tags `<tag_prefix><number>` are releases for it (`smars-beta-2.0.1`). Absent or `""`: the plain numbers |

A copy that has a `.git` folder or file at its root is a developer's checkout: it has no source, whatever the policy says.

A release number is `^\d{1,3}\.\d{1,3}\.\d{1,3}$`. Without `tag_prefix`, a release tag is a release number; any other tag (`1.9.20-beta`, `v2`, `smars-beta-2.0.1`) is not offered.

With `tag_prefix` (`^[A-Za-z][A-Za-z0-9\-]{0,30}$`):

- A release tag is the prefix followed by a release number. A plain number, and a tag of another prefix, is not offered.
- `version` in the state file, in `newest` and in `prepare` stays the number (`2.0.1`): what the board shows and compares does not change.
- `{tag}` in `zip`, and the tag asked of Git when the download fails, is prefix + number (`smars-beta-2.0.1`).
- The `version` in the package's `registry.json` is the number, without the prefix.
- A `tag_prefix` of another form is no source (`check.state` `off`): the copy never falls back to the plain numbers.

## State file

`.harness/runtime/update/state.json`, read and written only through `core/updatestate.py` (`read(root)`, `write(root, part, value)`).

```json
{"check": {"state": "new", "have": "1.9.19", "version": "1.9.20", "why": "", "at": "2026-12-09T10:00:00+00:00"},
 "apply": {"stage": "download", "version": "1.9.20", "from": "1.9.19", "percent": 40, "why": "", "at": "..."}}
```

- `check.state`: `new` (a newer release: `version`), `current`, `off` (no source), `failed` (`why` is a code).
- `apply.stage`: `""` (nothing), `download`, `check`, `install`, `restart`, `done`, `failed` (`why` is a code). `percent` is a whole number 0 to 100 during `download`, else `null`.

## Failure codes (`why`)

| Code | Meaning |
| --- | --- |
| `network` | The source could not be reached, or the download stopped |
| `timeout` | No answer in time |
| `git` | Git was not found, or it failed |
| `badzip` | The package cannot be opened, has no single top folder, holds a path that leaves it, or lacks `.harness/registry.json` |
| `version` | The version in the package's `registry.json` is not the tag |
| `write` | A file could not be written (held by a program, no room, no right); the old files were put back |
| `mixed` | The install failed and not every old file could be put back: the copy holds old and new files together and is repaired by unzipping a release over it |
| `busy` | Tasks are at work |

## `core/updatecheck.py`

```python
RELEASE: Pattern                                   # the release tag
def source(root: Path) -> Optional[Dict[str, str]]  # {"repo", "zip"} and, with a tag prefix, "prefix"; or None (off, a checkout, nothing set, a prefix of a wrong form)
def newest(tags: Iterable[str], have: str, prefix: str = "") -> str   # the number of the newest release above `have`, or ""
def check(root: Path, timeout: float = CHECK_SECONDS) -> Dict[str, Any]   # asks the source, writes and returns the `check` part; never raises
def start(root: Path) -> None                       # `check` in a daemon thread; returns at once
```

Git is found on the PATH the agent gets (`launchenv.extra(root)`), and runs with that environment (proxy, CA bundle).

## `core/updateapply.py`

```python
class UpdateError(Exception):  # .why is a failure code
def prepare(root: Path, version: str, source: Dict[str, str], progress: Optional[Callable[[str, Optional[int]], None]] = None) -> Path
    # download (stage "download", with a percent), verify (stage "check"), unpack; returns the folder that holds the new tree
    # (`.harness/runtime/update/stage-<version>/`). Raises UpdateError. Changes nothing outside `.harness/runtime/update/`.
def install(root: Path, stage: Path) -> None
    # write only the files whose bytes or mode differ from the copy (1.9.46); back up what will be overwritten or removed
    # (`.harness/runtime/update/backup-<old version>/`, only the newest is kept), copy those files over the root,
    # remove the files the last installed package had and this one has not, write `installed.json` (the file list of this package).
    # A file held for a moment (PermissionError) is tried again after a short wait (LOCK_WAITS).
    # On any failure: put everything back, then raise UpdateError("write"), or "mixed" when a file could not be put back and is not the old one;
    # `.detail` names the error and the file ("PermissionError: docs/x.md"), which the board keeps as `detail` of `apply` and shows with the reason.
```

Neither writes the state file: the board does, from `progress` and from what they raise.

`install` never writes or removes: `knowledge-base/`, `.harness/runtime/`, any `*.override.json` or `*.company.json`, `.git`, and any path that is not in the package (or in the last package's list).

When the download over HTTPS fails for a reason of the network or its certificates and `repo` is set, `prepare` gets the tag with `git clone --depth 1 --branch <tag>` into a temporary folder instead and uses that tree (without `.git`).

## The board

- At its start: `updatecheck.start(root)`.
- `/api/ready` carries `update`: `{"version", "have", "busy": <tasks at work>, "stage", "percent", "why", "words": <the failure in the person's language>}`; `version` is `""` when there is nothing to offer.
- `POST /api/update` `{"op": "start"}`: refused with `busy` while tasks work; else it runs `prepare` in a thread, then restarts the board as **Restart board** does; `install` runs after the server has closed and before the new process starts. `{"op": "dismiss"}` clears a `failed` or `done` stage.
