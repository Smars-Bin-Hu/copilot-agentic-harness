"""Deploy an SSIS project to the SSIS catalog (SSISDB) of a SQL Server (smars-beta): `ssis deploy`.

  ssis deploy --server <host,port> --project <path to .dtproj> --to /SSISDB/<folder>/<project>

It does what a person does with the right-click Deploy of Visual Studio, in four stages, and prints a line before each so a long run shows where it is:

  find    devenv.com (Visual Studio with the SSIS extension), ISDeploymentWizard.exe and sqlcmd
  build   devenv.com <dtproj> /Build <config>, the default configuration of the project (the first one in the .dtproj); then the newest .ispac of bin/<config>/
  deploy  ISDeploymentWizard.exe /Silent /ModelType:Project, the whole project, to the server and the SSISDB path
  read    sqlcmd: the project's newest versions in SSISDB, the new one marked, and the one line that rolls back to the one before

One error rule: a program that exits other than 0, or a stage that cannot go on, prints `ssis deploy: <stage> failed (exit <n>)` and the last 20 lines of that program's output, and this
program exits 1. A deploy that did not land (the project's current version is older than the start of the run) exits 1 as well. Nothing here is a traceback for an expected failure.
Python 3.9, standard library only. Windows is the real platform; the tests run it on a Mac with fake programs.
"""

import argparse
import glob
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

VERSION = "0.1.0"
TAIL = 20  # lines of a program's output shown when a stage fails
KEEP = 5  # versions listed
TO_RE = re.compile(r"^/SSISDB/([^/]+)/([^/]+)$")
TIME_RE = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+(Z|[+-]\d\d:\d\d)$")
SETTINGS = "Settings, Programs"


class Fail(Exception):
    """A stage that cannot go on: its name, the exit code to show, and the text to tail."""

    def __init__(self, stage: str, code: int, text: str) -> None:
        Exception.__init__(self, stage)
        self.stage, self.code, self.text = stage, code, text


def say(text: str) -> None:
    print(text)
    sys.stdout.flush()


def run(args: list, cwd: str = "") -> tuple:
    """Run a program, no shell: (exit code, its output with stderr). A program that cannot be started is exit 127 with the reason."""
    try:
        done = subprocess.run(args, cwd=cwd or None, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    except OSError as err:
        return 127, "cannot start %s: %s" % (args[0], err)
    return done.returncode, done.stdout.decode("utf-8", "replace")


def lit(name: str) -> str:
    """A SQL Server Unicode string literal: N'...', a quote doubled."""
    return "N'%s'" % name.replace("'", "''")


# --- find ----------------------------------------------------------------------------------------------------------------------------------------------

def vs_paths() -> list:
    """The installation folders of Visual Studio that vswhere knows (all editions, previews too)."""
    base = os.environ.get("ProgramFiles(x86)") or os.environ.get("ProgramFiles") or ""
    vswhere = os.path.join(base, "Microsoft Visual Studio", "Installer", "vswhere.exe")
    if not base or not os.path.isfile(vswhere):
        return []
    code, out = run([vswhere, "-latest", "-prerelease", "-products", "*", "-property", "installationPath"])
    return [line.strip() for line in out.splitlines() if code == 0 and line.strip()]


def number_key(path: str, depth: int) -> int:
    """The version number in `...\\<number>\\DTS\\Binn\\x.exe` (depth 3 above the file), 0 when it is not one."""
    part = os.path.normpath(path).split(os.sep)[-depth - 1] if len(os.path.normpath(path).split(os.sep)) > depth else ""
    return int(part) if part.isdigit() else 0


def find_devenv() -> str:
    over = os.environ.get("SSIS_DEVENV", "")
    if over:
        return over if os.path.isfile(over) else ""
    found = shutil.which("devenv.com")
    if found:
        return found
    for root in vs_paths():
        cand = os.path.join(root, "Common7", "IDE", "devenv.com")
        if os.path.isfile(cand):
            return cand
    return ""


def find_wizard() -> str:
    over = os.environ.get("SSIS_DEPLOY_WIZARD", "")
    if over:
        return over if os.path.isfile(over) else ""
    found = shutil.which("ISDeploymentWizard.exe")
    if found:
        return found
    cands = []  # type: list
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(var, "")
        if base:
            cands += glob.glob(os.path.join(base, "Microsoft SQL Server", "*", "DTS", "Binn", "ISDeploymentWizard.exe"))
    cands.sort(key=lambda p: number_key(p, 3), reverse=True)
    for root in vs_paths():
        found_vs = glob.glob(os.path.join(root, "Common7", "IDE", "CommonExtensions", "Microsoft", "SSIS", "*", "Binn", "ISDeploymentWizard.exe"))
        cands += sorted(found_vs, key=lambda p: number_key(p, 2), reverse=True)
    for cand in cands:
        if os.path.isfile(cand):
            return cand
    return ""


def stage_find() -> tuple:
    say("find: devenv.com, ISDeploymentWizard.exe, sqlcmd")
    devenv, wizard, sqlcmd = find_devenv(), find_wizard(), shutil.which("sqlcmd") or ""
    missing = [(name, var) for name, path, var in (("devenv.com", devenv, "SSIS_DEVENV"), ("ISDeploymentWizard.exe", wizard, "SSIS_DEPLOY_WIZARD"), ("sqlcmd", sqlcmd, "")) if not path]
    if missing:
        lines = []
        for name, var in missing:
            if var and os.environ.get(var):
                lines.append("%s: %s is set to %s, which is not a file" % (name, var, os.environ[var]))
            else:
                lines.append("%s was not found: the user sets its folder in %s" % (name, SETTINGS))
        raise Fail("find", 1, "\n".join(lines))
    return devenv, wizard, sqlcmd


# --- build ---------------------------------------------------------------------------------------------------------------------------------------------

def default_config(dtproj: str) -> str:
    """The name of the first <Configuration> of the .dtproj (Project/Configurations/Configuration/Name); namespaces ignored; Development when it cannot be read."""
    try:
        root = ET.parse(dtproj).getroot()
    except (ET.ParseError, OSError):
        return "Development"
    for holder in root.iter():
        if holder.tag.rsplit("}", 1)[-1] != "Configurations":
            continue
        for conf in holder:
            if conf.tag.rsplit("}", 1)[-1] != "Configuration":
                continue
            for child in conf:
                if child.tag.rsplit("}", 1)[-1] == "Name" and (child.text or "").strip():
                    return child.text.strip()
    return "Development"


def newest_ispac(folder: str, config: str, since: float) -> str:
    found = [p for p in glob.glob(os.path.join(folder, "bin", config, "*.ispac")) if os.path.getmtime(p) >= since]
    return max(found, key=os.path.getmtime) if found else ""


def stage_build(devenv: str, dtproj: str) -> str:
    config = default_config(dtproj)
    folder = os.path.dirname(dtproj)
    say("build: %s /Build %s (devenv.com can take minutes)" % (os.path.basename(dtproj), config))
    started = time.time() - 2  # a file system keeps a coarse time
    code, out = run([devenv, dtproj, "/Build", config], cwd=folder)
    if code != 0:
        raise Fail("build", code, out)
    ispac = newest_ispac(folder, config, started)
    if not ispac:
        raise Fail("build", 1, "the build ended with exit 0 but wrote no .ispac under %s\n%s" % (os.path.join(folder, "bin", config), out))
    say("build: ok " + ispac)
    return ispac


# --- deploy and read -----------------------------------------------------------------------------------------------------------------------------------

def sqlcmd_args(sqlcmd: str, server: str, query: str) -> list:
    return [sqlcmd, "-S", server, "-d", "SSISDB", "-C", "-b", "-W", "-h", "-1", "-s", "|", "-Q", query]


def server_time(sqlcmd: str, server: str) -> str:
    """The clock of the server, with its offset, before the build: a version is new when it is created after it."""
    code, out = run(sqlcmd_args(sqlcmd, server, "SET NOCOUNT ON; SELECT CONVERT(varchar(40), SYSDATETIMEOFFSET(), 127)"))
    if code != 0:
        raise Fail("read", code, out)
    for line in out.splitlines():
        if TIME_RE.match(line.strip()):
            return line.strip()
    raise Fail("read", 1, "no time came back from the server:\n" + out)


def stage_deploy(wizard: str, ispac: str, server: str, to: str) -> None:
    say("deploy: %s to %s on %s" % (os.path.basename(ispac), to, server))
    code, out = run([wizard, "/Silent", "/ModelType:Project", "/SourcePath:" + ispac, "/DestinationServer:" + server, "/DestinationPath:" + to])
    if code != 0:
        raise Fail("deploy", code, out)
    say("deploy: ok")


def versions_query(folder: str, project: str, started: str) -> str:
    return ("SET NOCOUNT ON; SELECT TOP (%d) ov.object_version_lsn, CONVERT(varchar(19), ov.created_time, 120), ov.created_by, "
            "CASE WHEN p.object_version_lsn = ov.object_version_lsn THEN 1 ELSE 0 END, "
            "CASE WHEN ov.created_time >= CONVERT(datetimeoffset, %s, 127) THEN 1 ELSE 0 END "
            "FROM catalog.object_versions ov JOIN catalog.projects p ON p.project_id = ov.object_id JOIN catalog.folders f ON f.folder_id = p.folder_id "
            "WHERE ov.object_type = 20 AND f.name = %s AND p.name = %s ORDER BY ov.object_version_lsn DESC"
            % (KEEP, lit(started), lit(folder), lit(project)))


def stage_read(sqlcmd: str, server: str, folder: str, project: str, started: str) -> bool:
    """Print the versions and the rollback line; True when the new version landed."""
    say("read: the newest versions of %s/%s in SSISDB" % (folder, project))
    code, out = run(sqlcmd_args(sqlcmd, server, versions_query(folder, project, started)))
    if code != 0:
        raise Fail("read", code, out)
    rows = []
    for line in out.splitlines():
        cells = [c.strip() for c in line.split("|")]
        if len(cells) == 5 and cells[0].isdigit():
            rows.append(cells)
    if not rows:
        raise Fail("read", 1, "SSISDB lists no version of %s/%s:\n%s" % (folder, project, out))
    width = max(len(r[2]) for r in rows + [["", "", "by"]])
    say("%-12s %-19s %-*s" % ("version", "created", width, "by"))
    landed = False
    for row in rows:
        new = row[3] == "1" and row[4] == "1"
        landed = landed or new
        say("%-12s %-19s %-*s%s" % (row[0], row[1], width, row[2], "  <- new" if new else ""))
    if not landed:
        say("ssis deploy: the deploy did not land: the project's current version in SSISDB was not created after this run started")
        return False
    later = [r for r in rows if r[3] == "1"][0]
    before = [r for r in rows if int(r[0]) < int(later[0])]
    if before:
        say("roll back to version %s:" % before[0][0])
        say('sqlcmd -S %s -d SSISDB -C -Q "EXEC catalog.restore_project @folder_name = %s, @project_name = %s, @object_version_lsn = %s"'
            % (server, lit(folder), lit(project), before[0][0]))
    else:
        say("no earlier version to roll back to")
    return True


# --- main ----------------------------------------------------------------------------------------------------------------------------------------------

def tail(text: str) -> str:
    return "\n".join(text.rstrip().splitlines()[-TAIL:])


def deploy(args: argparse.Namespace) -> int:
    match = TO_RE.match(args.to)
    if not match:
        print("ssis deploy: --to must be exactly /SSISDB/<folder>/<project>, not %r" % args.to, file=sys.stderr)
        return 2
    if not args.server.strip() or args.server.startswith("-"):
        print("ssis deploy: --server must be <host,port>", file=sys.stderr)
        return 2
    folder, project = match.group(1), match.group(2)
    dtproj = os.path.abspath(args.project)
    try:
        if not os.path.isfile(dtproj):
            raise Fail("find", 1, "the project file does not exist: " + dtproj)
        devenv, wizard, sqlcmd = stage_find()
        started = server_time(sqlcmd, args.server)
        ispac = stage_build(devenv, dtproj)
        stage_deploy(wizard, ispac, args.server, args.to)
        return 0 if stage_read(sqlcmd, args.server, folder, project, started) else 1
    except Fail as err:
        print("ssis deploy: %s failed (exit %d)" % (err.stage, err.code), file=sys.stderr)
        text = tail(err.text)
        if text:
            print(text, file=sys.stderr)
        return 1


def main(argv: list) -> int:
    parser = argparse.ArgumentParser(prog="ssis", allow_abbrev=False, description="SSIS for the agent: deploy an SSIS project to the SSIS catalog (SSISDB) of a SQL Server, then show the versions and the call that rolls back.")
    parser.add_argument("--version", action="version", version="ssis " + VERSION)
    sub = parser.add_subparsers(dest="command", metavar="deploy")
    sub.required = True
    one = sub.add_parser("deploy", allow_abbrev=False, help="build the whole project into an .ispac, deploy it, show the versions in SSISDB")
    one.add_argument("--server", required=True, metavar="HOST,PORT", help="the SQL Server of the connection, as in its sqlcmd line")
    one.add_argument("--project", required=True, metavar="PATH", help="the .dtproj file")
    one.add_argument("--to", required=True, metavar="/SSISDB/FOLDER/PROJECT", help="where the project is deployed in the catalog")
    if sum(1 for word in argv if word == "--server" or word.startswith("--server=")) > 1:  # the gate pins one server: a second one is never read past it
        print("ssis deploy: give --server once", file=sys.stderr)
        return 2
    args = parser.parse_args(argv)
    return deploy(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
