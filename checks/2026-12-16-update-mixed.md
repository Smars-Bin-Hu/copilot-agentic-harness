# Upgrade to 2.0.20 failed: "NOT UPGRADED ... old and new files together" (2026-12-16)

The board showed **NOT UPGRADED**: the new files could not be written, and not every old file could be put back. The program does not record which file failed or why, so these commands find it from what was left on disk. They only read; they change nothing.

Run them in **PowerShell, in the harness folder** (the folder with `Start Harness.cmd`). Do **not** click Try again before this.

## Round 1 (done, 2026-12-16)

- No `*.updnew` file left. The folder is `C:\...` (not OneDrive). The version still says 2.0.18.
- The file comparison used the wrong backup (`backup-2.0.15`, the first by name), so its list is only the normal 2.0.15 → 2.0.18 difference. Round 2 takes the backup of the version on disk.

## Round 2: one command

```powershell
$v = (Get-Content .harness\registry.json -Raw | ConvertFrom-Json).version; "version: $v"; "folders: " + ((Get-ChildItem .harness\runtime\update | ForEach-Object Name) -join ', '); $b = Get-Item ".harness\runtime\update\backup-$v"; "files in backup: " + (Get-ChildItem $b.FullName -Recurse -File).Count; "installed.json says: " + (Get-Content .harness\runtime\update\installed.json -Raw | ConvertFrom-Json).version; "--- files that differ from backup-${v}:"; Get-ChildItem $b.FullName -Recurse -File | ForEach-Object { $r = $_.FullName.Substring($b.FullName.Length + 1); if ((Get-FileHash $_.FullName).Hash -ne (Get-FileHash $r -ErrorAction SilentlyContinue).Hash) { try { $s = [IO.File]::Open((Join-Path (Get-Location) $r), 'Open', 'ReadWrite', 'None'); $s.Close(); "$r  -> free now" } catch { "$r  -> " + $_.Exception.InnerException.Message } } }
```

What each line tells:

| Line | Means |
| --- | --- |
| `folders:` | every backup and record in the update folder; `backup-2.0.18` must be there |
| `files in backup:` | about 1,170 means the backup was complete before any file was written |
| `files that differ ...` | the files left as the new version: the ones that could not be put back |
| `-> free now` | the file was held only for a moment then (antivirus, indexer) |
| `-> <message>` | a program still holds it; the message says how |
| nothing under `files that differ` | every file is old again: the lock was on a file that was never in the backup (a new file) |

## Round 2 result (2026-12-16)

`backup-2.0.18` holds 1,173 files (the whole package), and no file differs from it; `installed.json` says 2.0.18 again. The copy is whole 2.0.18. "Mixed" most likely came from a file whose new text equals the old one (1,164 of 1,173 did not change in 2.0.20): putting it back failed, but its text is the same, so a hash cannot show it.

## Round 3: is any file held now

```powershell
(Get-Content .harness\runtime\update\installed.json -Raw | ConvertFrom-Json).files | ForEach-Object { $f = Join-Path (Get-Location) $_; try { $s = [IO.File]::Open($f, 'Open', 'ReadWrite', 'None'); $s.Close() } catch { $_.Exception.InnerException.Message } }; "scan done"
```

Only `scan done` means no file is held now: the lock was brief (antivirus scanning a file just written, or the indexer), and Try again is safe. A line above it names a file that a program still holds.

## Send back

A photo of the whole output.

## Afterwards (not yet)

Once we know the cause, the repair is either Try again (a lock that is gone) or unzip `smars-beta-2.0.18` over the folder. Wait for the word.
