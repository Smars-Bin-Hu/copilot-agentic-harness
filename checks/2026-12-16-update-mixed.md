# Upgrade to 2.0.20 failed: "NOT UPGRADED ... old and new files together" (2026-12-16)

The board showed **NOT UPGRADED**: the new files could not be written, and not every old file could be put back. The program does not record which file failed or why, so these three commands find it from what was left on disk. They only read; they change nothing.

Run them in **PowerShell, in the harness folder** (the folder with `Start Harness.cmd`). Do **not** click Try again before this: it would overwrite what we want to see.

## 1. Temp files left by the write

```powershell
Get-ChildItem -Recurse -Force -Filter *.updnew | ForEach-Object FullName
```

Each new file is first written as `<name>.updnew` and then put in place. A file listed here is where the write stopped. Empty output is also an answer.

## 2. Files that were not put back

```powershell
$b = Get-ChildItem .harness\runtime\update -Directory -Filter backup-* | Select-Object -First 1; "backup: " + $b.Name; Get-ChildItem $b.FullName -Recurse -File | ForEach-Object { $r = $_.FullName.Substring($b.FullName.Length + 1); if ((Get-FileHash $_.FullName).Hash -ne (Get-FileHash $r -ErrorAction SilentlyContinue).Hash) { $r } }
```

The backup holds the old version of every file. A file listed here differs from its backup: the put-back failed on it (or it is still the new version). These are the files that were held.

## 3. Where the folder is, and the version it says

```powershell
(Get-Location).Path; (Get-Content .harness\registry.json -Raw | ConvertFrom-Json).version
```

A path under `OneDrive` points to the sync holding files. The version should still be the old one (the registry is written last).

## 4. Who holds the listed files (only if step 2 listed something)

Put one path from step 2 in place of `<path>`:

```powershell
$p = Resolve-Path '<path>'; try { $s = [IO.File]::Open($p, 'Open', 'ReadWrite', 'None'); $s.Close(); "free now" } catch { $_.Exception.Message }
```

`free now` means the lock was brief (antivirus, sync, indexer); an error message means a program still has it open.

## Send back

A photo of the output of each step.

## Afterwards (not yet)

Once we know the cause: close the board, then unzip the release you were on (`smars-beta-2.0.19`) over the folder, or click Try again if the lock was brief. Wait for the word before doing either.
