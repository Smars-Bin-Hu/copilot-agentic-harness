# winserver: the Windows server tool pack (0.2.0)

The network drives of this computer become connections: the person connects one with `net use`, or adds it on the board. The agent reads and copies files on a Windows server through them, and the gate judges every call by the drive's system and environment.

Only on Windows. Off by default: with the pack off, nothing is listed, looked at or told; a drive already saved stays judged by the gate.

## What is in it

- `toolpack.json`: name and version.
- `types/netdrive.json`: the connection type `netdrive` (`via: "drive"`): system, folder on the server (`share`), letter, the folder it is on the server (may be empty), and a Windows account. A drive's name is `<system>-<env>-files`, the second `-2`.
- `skills/winserver-drives/`: how the agent finds a drive, which way it takes (SQL Server connection or drive), and how it runs a `.ps1`.

The code is in the engine: `core/winnet.py` (the Windows calls of `mpr.dll`, and the fake the tests use), `core/netdrives.py` (storage, test, connect, the board's list), `modules/gate/drives.py` (the gate table).

## How it works

- **Settings, Connections, Local, Windows network drives** lists every drive Windows has on this computer. A drive with no system and environment shows **Set up**. The form fills what it can (the system and environment of a SQL Server connection on the same server, its account with **same as**). A drive Windows has connected is saved with no account; what is changed later needs none either. An account and password typed here are tested first: **Test** connects to the folder and opens it once, then **Save**. When Windows uses another account for that server, the typed one is tested in a sign-in session of its own and the drive stays as it is. The password stays in `.harness/.env` on this computer: never in company files, git, Export, a command line, a log or the agent's context.
- **+ Add** connects a folder Windows does not have yet: the shared folder as for `net use` (`\\server\share`), a free letter, system, environment, account. Save connects it and keeps it; **Undo** takes both back. Use the name the folder is shared under: `\\server\e$` is the whole disk and is usually for administrators of the server only. The folder on the server is optional: a share's name does not say it.
- **⋯ → Disconnect from Windows** takes the letter off this computer. It asks first and never forces: with a file open, Windows keeps the drive and the window says so. A drive that is set up keeps its settings, and is not connected again by itself until the person presses **Connect**. **Clear setup** does the other half: the settings go, the drive stays.
- **The board's chats see the drives.** A drive letter belongs to one Windows sign-in session. The board's agent host starts in its own session (`runas /netonly`), so the harness connects the saved DEV and IST drives that have an account and password inside that session when the host starts, in the background, with a time limit. This is so only when a Windows account is saved for a connection; without one the chats run in the person's own session and see the drives as they are. The host never waits for it. `harness as <name>` does the same, only for the drives of that account that the command names.
- **When the board starts**, a saved DEV or IST drive that is not connected, and that the person did not disconnect, is connected once, in the background, with a time limit. A refused password is not tried again by itself, and the other drives of that server are not tried with it. A letter already used for another folder is left alone. QAT and PROD are never connected by themselves.
- **The gate** (on top of the share rule: a write to a server folder waits for the person):

| Drive | Read | Write, copy, move, delete | A `.ps1` from it |
|---|---|---|---|
| DEV, IST | runs | waits for the person; the card can open the drive for the task | read first and judged by what it does |
| QAT, PROD | runs | refused; cannot be opened | refused |
| not saved | runs | waits for the person (the share rule) | waits |

Both spellings count: `Y:\x` and `\\server\share\x`.

## What it cannot do

It gives no remote sign-in to the server: nothing the agent runs runs on the server (no service restart, no Event Log, no command on the server). What it can do instead, and what it must not try: [the skill, section What a drive cannot do](skills/winserver-drives/SKILL.md#what-a-drive-cannot-do).

## On the person's computer

`harness drives check` prints each letter, where it points, the account, and whether the board's session sees it. It never prints a password.
