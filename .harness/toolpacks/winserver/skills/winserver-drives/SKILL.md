---
name: winserver-drives
description: 'How to work on the files of a Windows server through a network drive the person connected (a letter such as Y:): find the drive, read and copy files, run a .ps1, when to use the SQL Server connection instead, and what a drive cannot do. Use when a task names a server folder, a drive letter, a \\server\share path, a .ps1 on a server, files of a system and environment, or needs something run on the server itself (restart a service, run on the server). Keywords: network drive, drive letter, server folder, share, copy to the server, run the ps1, log files on the server, restart a service, run on the server.'
type: unit
specificTo: generic
---

# Files on a Windows server: through its network drive

## Find the drive

- `harness connections find "<system> <env>"` lists the SQL Server connection and the drives of that system and environment: the letter it has now, the server, and its state. A line reads `Y: = E:\Feeds on app-dev-01`: the letter on this computer, then the same folder as the server sees it.
- `-` in the list means "none now": `-` as the letter means no letter points to the drive now (ask the person to press Connect); `-` as the folder means the folder on the server is not known: the letter is the root of the share. Ask the person only when a job or a config needs that path.
- No drive in the list: ask the person to open Settings → Connections, and under Windows network drives (in Local) press Set up on the drive, or **+ Add** when Windows does not have it yet. Name the shared folder by the name it is shared under (`\\server\share`), not `e$`. Never run `net use`, `New-PSDrive` or `harness drives ...` yourself.
- Not connected: ask the person to press Connect for it (Settings → Connections).
- No account and password are saved for it: the board's chats cannot reach it, the person's own terminal may. Ask the person to press Sign in for it.
- Password refused: ask the person to press Sign in for it. Do not try again.
- It says this chat cannot reach it (the board's chats use another account for that server): ask the person to press Sign in for it. The same letter may work in their own terminal; that does not help this chat.
- It says this chat gets it when the agent host restarts: tell the person and end your turn; the board restarts the host once no chat works. Do not connect it yourself.
- It says it is connected on this computer only: ask the person to press Connect for it (Settings → Connections).
- A letter that now points to another folder is not that drive. Use only the letter the list gives now.

## Which way

- SQL, a procedure, an SSIS package, a SQL Agent job: the SQL Server connection (`sqlcmd`), never the drive.
- Files, logs, a config file, a `.ps1`: the drive.
- Two drives fit (two servers for one environment): ask the person which. Never guess.

## What a drive cannot do

There is no remote sign-in to the server (WinRM) in this pack. Nothing you run runs on the server.

- Not possible: restart a service or IIS, look at processes or the Event Log, install software, change a scheduled task, run a command or a script on the server.
- A `.ps1` from a drive runs on the person's computer: `E:\...` inside it is this computer's E: drive, so write the letter path (`Y:\...`); the modules and programs it needs must be on this computer.
- Work the server must do itself has two ways: an existing SQL Agent job, or an SSIS package already deployed, started through the SQL Server connection (skill `sqlserver-jobs`; `ssis-deploy` deploys a package, `sqlcmd` starts it with `SSISDB.catalog.start_execution`), or an Azure DevOps release (skill `ado-release`).
- Neither fits: say so, do not look for another way in (no `Invoke-Command`, `psexec`, WMI, remote scheduled task, `xp_cmdshell`, or a new job made only to run a command). On DEV or IST, offer this: put the script on the drive, the person runs it on the server over Remote Desktop and lets it write its output to a file in the same folder, then read that file from the drive.

## How

- Write the letter path (`Y:\Feeds\in.csv`) in commands you run here. The `\\server\share` path is the same place for the gate; the letter is shorter.
- What runs on the server itself reads the server's folder, never the letter: a config file, a SQL Agent job step, an SSIS package or a release variable gets the right side of the `find` line (`E:\Feeds\in.csv`). The letter exists only on this computer.
- Reads run. A write, copy, move or delete on a DEV or IST drive waits for the person on a card, unless the task opened that drive. On QAT and PROD a write is refused and the drive cannot be opened: hand the step to the person.
- Write each step on a drive as one plain command with literal paths (`Copy-Item a.csv Y:\in\a.csv`): no variable, `;`, pipe, `>` or `..`. The gate decides such a line at once; any other line waits for the checker or the person. Deleting or mirroring the whole drive always waits for the person.
- Before you overwrite a file, copy it to a backup next to it (`a.config` to `a.config.bak-<date>`), in the same call or the one before.
- Run a `.ps1` with `powershell -ExecutionPolicy Bypass -File Y:\path\x.ps1`. The checker reads the script first and the same rules judge what it does; a script it cannot read in time waits for the person.
- To change a script on the server, write it in the task folder first, then copy it to the drive (the copy waits for the person, unless the task opened the drive).
