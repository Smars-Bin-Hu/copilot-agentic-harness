# No upgrade button for a newer smars-beta (2026-12-17)

The Enter page shows no upgrade button, even after Stop board and Start Harness again, while `smars-beta-2.0.25` is on GitHub. The check runs at every start of the board, so a restart should show it. This finds which of four causes it is.

| # | Cause | What the output shows |
| --- | --- | --- |
| 1 | The copy has a `.git` folder (a clone): it never asks | line 1 `.git: True`, line 3 `None` |
| 2 | The check fails (Git not found, proxy, timeout): the page shows nothing | line 4 `'state': 'failed'`, `why` says which |
| 3 | `task.json` has no `tag_prefix`: the copy looks only at `1.9.x` tags | line 3 has no `'prefix': 'smars-beta-'` |
| 4 | The check finds it, but the page hides the small button (the main button is on doctor or signing, or an old failed upgrade is still on view) | line 4 `'state': 'new'`, `'version': '2.0.25'` |

## Step 1: one command

Run it in **PowerShell, in the harness folder** (the folder with `Start Harness.cmd`). It reads the update state and asks GitHub once, like the board does at its start. It writes only the `check` part of `.harness\runtime\update\state.json`, as the board does.

```powershell
python -c "import sys;sys.path.insert(0,'.harness/engine');from pathlib import Path;from core import updatecheck as u,updatestate as s,registry as g;r=Path('.');print('1 version:',g.harness_version(r),' .git:',(r/'.git').exists());print('2 saved:',s.read(r));print('3 source:',u.source(r));print('4 check now:',u.check(r))"
```

`python` not found: use `py` instead of `python`.

**Photo 1**: the four lines.

## Step 2: the Enter page

Start Harness, wait until the checks are done. **Photo 2**: the whole Enter page, with the line under the main button.

## What line 2 adds

- `'apply': {'stage': 'failed', ...}`: the failed upgrade of 2026-12-16 (`2026-12-16-update-mixed.md`) is still recorded. While it is, the page shows the failure card, not the button.
- `'check': {... 'at': ...}`: the time of the last check the board made. Older than your last Start Harness means the board's own check did not run or did not finish.
