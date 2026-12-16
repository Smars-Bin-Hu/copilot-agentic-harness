"""smars-beta 2.0.18: the program of the `ssis` tool pack (`ssis deploy`), run against fake programs.

The project is deployed as a task has it: a real git repository with the project, a task folder whose task.json fixed a commit of it, and the task's DEV/ copy of a
changed package. The build runs in a worktree of that commit with the task's changes over it (2.0.20).

The fakes are small Python scripts in a temp folder that is first on PATH: `devenv.com`, `ISDeploymentWizard.exe` and `sqlcmd`. Each writes its arguments to `calls.jsonl` and prints a canned answer
that the test sets with files in the same folder (`<name>.exit`, `<name>.out`). The real programs (Visual Studio, the deploy wizard, a SQL Server) are for the Windows test plan, not here."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Tuple
from unittest import mock

import support  # noqa: F401 - the tests folder on sys.path

PACK = Path(__file__).resolve().parents[1] / "toolpacks" / "ssis"
sys.path.insert(0, str(PACK / "lib"))
import ssis_deploy  # noqa: E402

DTPROJ = """<?xml version="1.0"?>
<DTS:Project xmlns:DTS="www.microsoft.com/SqlServer/Dts">
  <DTS:Property DTS:Name="DeploymentModel">Project</DTS:Property>
  <Project xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">
    <DeploymentModel>Project</DeploymentModel>
    <Configurations>
      <Configuration>
        <Name>QaBuild</Name>
        <Options><OutputPath>bin\\QaBuild</OutputPath><ConfigurationType>1</ConfigurationType></Options>
      </Configuration>
      <Configuration>
        <Name>Development</Name>
        <Options><OutputPath>bin\\Development</OutputPath></Options>
      </Configuration>
    </Configurations>
    <Packages><Package><Name>Load.dtsx</Name></Package></Packages>
  </Project>
</DTS:Project>
"""

DEVENV = """#!{python}
import json, os, sys
d = os.path.dirname(os.path.abspath(__file__))
seen = {{n: open(n).read() for n in sorted(os.listdir(".")) if n.endswith(".dtsx")}}
open(os.path.join(d, "calls.jsonl"), "a").write(json.dumps({{"prog": "devenv", "args": sys.argv[1:], "cwd": os.getcwd(), "seen": seen}}) + "\\n")
conf = sys.argv[3]
if not os.path.exists(os.path.join(d, "devenv.noispac")):
    os.makedirs(os.path.join("bin", conf), exist_ok=True)
    open(os.path.join("bin", conf, "Etl.ispac"), "w").write("zip")
print(open(os.path.join(d, "devenv.out")).read() if os.path.exists(os.path.join(d, "devenv.out")) else "Build succeeded")
sys.exit(int(open(os.path.join(d, "devenv.exit")).read()) if os.path.exists(os.path.join(d, "devenv.exit")) else 0)
"""

WIZARD = """#!{python}
import json, os, sys
d = os.path.dirname(os.path.abspath(__file__))
open(os.path.join(d, "calls.jsonl"), "a").write(json.dumps({{"prog": "wizard", "args": sys.argv[1:]}}) + "\\n")
print(open(os.path.join(d, "wizard.out")).read() if os.path.exists(os.path.join(d, "wizard.out")) else "Deployment done")
sys.exit(int(open(os.path.join(d, "wizard.exit")).read()) if os.path.exists(os.path.join(d, "wizard.exit")) else 0)
"""

SQLCMD = """#!{python}
import json, os, sys
d = os.path.dirname(os.path.abspath(__file__))
open(os.path.join(d, "calls.jsonl"), "a").write(json.dumps({{"prog": "sqlcmd", "args": sys.argv[1:]}}) + "\\n")
key = "sqlcmd-time" if "SYSDATETIMEOFFSET" in sys.argv[-1] else "sqlcmd-read"
def get(ext, default):
    p = os.path.join(d, key + "." + ext)
    return open(p).read() if os.path.exists(p) else default
print(get("out", ""), end="")
sys.exit(int(get("exit", "0")))
"""

TIME = "2026-12-15T10:00:00.1234567+00:00\n"
VERSIONS = ("7|2026-12-15 10:03:11|DOM\\smars|1|1\n"
            "5|2026-12-10 09:00:00|DOM\\ci|0|0\n"
            "3|2026-11-30 16:20:45|DOM\\smars|0|0\n")


class SsisProgram(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ssis-test-")).resolve()
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.bin = self.tmp / "fakebin"
        self.bin.mkdir()
        for name, body in (("devenv.com", DEVENV), ("ISDeploymentWizard.exe", WIZARD), ("sqlcmd", SQLCMD)):
            path = self.bin / name
            path.write_text(body.format(python=sys.executable), encoding="utf-8")
            path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        self.repo = self.tmp / "repos" / "etl"
        self.project = self.repo / "src" / "Etl"
        self.project.mkdir(parents=True)
        (self.project / "Etl.dtproj").write_text(DTPROJ, encoding="utf-8")
        (self.project / "Load.dtsx").write_text("load v1", encoding="utf-8")
        (self.project / "Stage.dtsx").write_text("stage v1", encoding="utf-8")
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "one")
        self.commit = self.git("rev-parse", "HEAD")
        self.task = self.tmp / "root" / ".workspace" / "sandbox" / "tasks" / "t1"
        (self.task / ".task").mkdir(parents=True)
        self.state = {"targets": {"etl": {"path": str(self.repo), "base_ref": "main", "base_commit": self.commit}}, "deletes": []}
        self.save_state()
        for top in ("DEV", ".task/base"):  # the task fetched Load.dtsx, and changed it in DEV/
            path = self.task / top / "etl" / "src" / "Etl" / "Load.dtsx"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("load v1", encoding="utf-8")
        (self.task / "DEV" / "etl" / "src" / "Etl" / "Load.dtsx").write_text("load v2", encoding="utf-8")
        self.dtproj = self.task / "DEV" / "etl" / "src" / "Etl" / "Etl.dtproj"  # not fetched
        self.set("sqlcmd-time.out", TIME)
        self.set("sqlcmd-read.out", VERSIONS)
        self.env = {"PATH": str(self.bin) + os.pathsep + os.path.dirname(shutil.which("git") or "/usr/bin/git"), "ProgramFiles": str(self.tmp / "pf"), "ProgramFiles(x86)": str(self.tmp / "pf86")}

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.repo)] + list(args), stdout=subprocess.PIPE, check=True, universal_newlines=True).stdout.strip()

    def save_state(self) -> None:
        (self.task / ".task" / "task.json").write_text(json.dumps(self.state), encoding="utf-8")

    def write_dtproj(self, text: str) -> None:
        self.dtproj.write_text(text, encoding="utf-8")

    def set(self, name: str, text: str) -> None:
        (self.bin / name).write_text(text, encoding="utf-8")

    def calls(self) -> List[dict]:
        p = self.bin / "calls.jsonl"
        return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []

    def ssis(self, *argv: str, env: Dict[str, str] = None) -> Tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env if env is not None else self.env, clear=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = ssis_deploy.main(list(argv))
            except SystemExit as stop:
                code = int(stop.code or 0)
        return code, out.getvalue(), err.getvalue()

    def deploy(self, to: str = "/SSISDB/Sales/Etl", **kw) -> Tuple[int, str, str]:
        return self.ssis("deploy", "--server", "devbox,14330", "--project", str(self.dtproj), "--to", to, **kw)


class Success(SsisProgram):
    def test_arguments_of_each_program(self) -> None:
        code, out, err = self.deploy()
        self.assertEqual((code, err), (0, ""), out)
        calls = self.calls()
        self.assertEqual([c["prog"] for c in calls], ["sqlcmd", "devenv", "wizard", "sqlcmd"])
        built = calls[1]["cwd"]
        ispac = os.path.join(os.path.dirname(calls[1]["args"][0]), "bin", "QaBuild", "Etl.ispac")  # the staged copy: the program's own spelling of the temp folder
        self.assertEqual(os.path.realpath(calls[1]["args"][0]), os.path.realpath(os.path.join(built, "Etl.dtproj")))
        self.assertEqual(calls[1]["args"][1:], ["/Build", "QaBuild"])  # the first <Configuration> of the .dtproj
        self.assertTrue(built.replace(os.sep, "/").endswith("/w/src/Etl"), built)
        self.assertEqual(calls[2]["args"], ["/Silent", "/ModelType:Project", "/SourcePath:" + ispac, "/DestinationServer:devbox,14330", "/DestinationPath:/SSISDB/Sales/Etl"])
        for call in (calls[0], calls[3]):
            self.assertEqual(call["args"][:11], ["-S", "devbox,14330", "-d", "SSISDB", "-C", "-b", "-W", "-h", "-1", "-s", "|"])
            self.assertEqual(call["args"][11], "-Q")
        query = calls[3]["args"][12]
        for part in ("catalog.object_versions", "catalog.projects", "catalog.folders", "object_type = 20", "f.name = N'Sales'", "p.name = N'Etl'", "TOP (5)"):
            self.assertIn(part, query)
        self.assertIn("N'2026-12-15T10:00:00.1234567+00:00'", query)  # the server's own clock from before the build

    def test_stage_lines_table_and_rollback(self) -> None:
        code, out, err = self.deploy()
        lines = out.splitlines()
        for stage in ("find:", "stage:", "build:", "deploy:", "read:"):
            self.assertTrue(any(line.startswith(stage) for line in lines), stage)
        self.assertLess(lines.index(next(x for x in lines if x.startswith("build:"))), lines.index(next(x for x in lines if x.startswith("deploy:"))))
        new = [x for x in lines if x.endswith("<- new")]
        self.assertEqual(len(new), 1)
        self.assertTrue(new[0].startswith("7 ") and "DOM\\smars" in new[0] and "2026-12-15 10:03:11" in new[0])
        self.assertIn("5 ", "\n".join(lines))
        self.assertIn("3 ", "\n".join(lines))
        self.assertEqual(lines[-1], 'sqlcmd -S devbox,14330 -d SSISDB -C -Q "EXEC catalog.restore_project @folder_name = N\'Sales\', @project_name = N\'Etl\', @object_version_lsn = 5"')

    def test_one_version_only_has_no_rollback(self) -> None:
        self.set("sqlcmd-read.out", "1|2026-12-15 10:03:11|DOM\\smars|1|1\n")
        code, out, _ = self.deploy()
        self.assertEqual(code, 0)
        self.assertIn("no earlier version", out)
        self.assertNotIn("restore_project", out)

    def test_quotes_in_names_are_doubled(self) -> None:
        code, out, _ = self.deploy("/SSISDB/O'Brien/Pro'j")
        self.assertEqual(code, 0, out)
        self.assertIn("f.name = N'O''Brien' AND p.name = N'Pro''j'", self.calls()[3]["args"][12])
        self.assertIn("@folder_name = N'O''Brien', @project_name = N'Pro''j'", out)
        self.assertEqual(self.calls()[2]["args"][-1], "/DestinationPath:/SSISDB/O'Brien/Pro'j")

    def test_configuration_fallback(self) -> None:
        self.write_dtproj("<Project><Name>x</Name></Project>")
        self.deploy()
        self.assertEqual(self.calls()[1]["args"][1:], ["/Build", "Development"])
        (self.bin / "calls.jsonl").unlink()
        self.write_dtproj("not xml at all")
        self.deploy()
        self.assertEqual(self.calls()[1]["args"][1:], ["/Build", "Development"])

    def test_dtproj_with_namespace(self) -> None:
        self.write_dtproj('<Project xmlns="http://example.invalid/x"><Configurations><Configuration><Name>Prod Build</Name></Configuration></Configurations></Project>')
        self.deploy()
        self.assertEqual(self.calls()[1]["args"][1:], ["/Build", "Prod Build"])


class Failures(SsisProgram):
    def fails(self, stage: str, code_shown: int, *tail: str, env: Dict[str, str] = None) -> Tuple[int, str, str]:
        code, out, err = self.deploy(env=env)
        self.assertEqual(code, 1, (out, err))
        self.assertEqual(err.splitlines()[0], "ssis deploy: %s failed (exit %d)" % (stage, code_shown))
        for text in tail:
            self.assertIn(text, err)
        return code, out, err

    def test_find_names_the_program(self) -> None:
        (self.bin / "devenv.com").unlink()
        _, out, err = self.fails("find", 1, "devenv.com was not found", "Settings, Programs")
        self.assertNotIn("ISDeploymentWizard.exe was not found", err)
        self.assertEqual(self.calls(), [])
        self.assertNotIn("build:", out)

    def test_find_sqlcmd_and_bad_override(self) -> None:
        (self.bin / "sqlcmd").unlink()
        self.fails("find", 1, "sqlcmd was not found")
        self.env["SSIS_DEVENV"] = str(self.tmp / "nope" / "devenv.com")
        self.fails("find", 1, "SSIS_DEVENV is set to", "not a file")

    def test_project_file_missing_in_commit_and_task(self) -> None:
        self.dtproj = self.dtproj.with_name("Other.dtproj")
        self.fails("stage", 1, "etl has no src/Etl/Other.dtproj at " + self.commit[:12])
        self.assertEqual([c["prog"] for c in self.calls()], ["sqlcmd"])

    def test_build_exit(self) -> None:
        self.set("devenv.exit", "3")
        self.set("devenv.out", "\n".join("line %d" % n for n in range(1, 41)) + "\nerror : package Load.dtsx does not validate\n")
        _, out, err = self.fails("build", 3, "package Load.dtsx does not validate", "line 22")
        self.assertNotIn("line 21\n", err)  # only the last 20 lines
        self.assertNotIn("deploy:", out)
        self.assertEqual([c["prog"] for c in self.calls()], ["sqlcmd", "devenv"])

    def test_build_without_ispac(self) -> None:
        self.set("devenv.noispac", "")
        self.fails("build", 1, "wrote no .ispac")
        old = self.project / "bin" / "QaBuild"
        old.mkdir(parents=True)
        (old / "Old.ispac").write_text("zip")  # an .ispac the repository holds: the checkout gives it a fresh time, and it is still not this build's
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "two")
        self.state["targets"]["etl"]["base_commit"] = self.git("rev-parse", "HEAD")
        self.save_state()
        self.fails("build", 1, "wrote no .ispac")
        self.assertNotIn("wizard", [c["prog"] for c in self.calls()])

    def test_deploy_exit(self) -> None:
        self.set("wizard.exit", "5")
        self.set("wizard.out", "folder Sales does not exist\n")
        _, out, err = self.fails("deploy", 5, "folder Sales does not exist")
        self.assertEqual([c["prog"] for c in self.calls()], ["sqlcmd", "devenv", "wizard"])
        self.assertNotIn("read:", out)

    def test_read_exit(self) -> None:
        self.set("sqlcmd-read.exit", "1")
        self.set("sqlcmd-read.out", "Sqlcmd: Error: login failed for the account\n")
        _, out, err = self.fails("read", 1, "login failed")
        self.assertIn("deploy: ok", out)

    def test_time_query_exit(self) -> None:
        self.set("sqlcmd-time.exit", "1")
        self.set("sqlcmd-time.out", "cannot open server\n")
        self.fails("read", 1, "cannot open server")
        self.assertEqual([c["prog"] for c in self.calls()], ["sqlcmd"])  # nothing was built or deployed

    def test_deploy_did_not_land(self) -> None:
        self.set("sqlcmd-read.out", "5|2026-12-10 09:00:00|DOM\\ci|1|0\n3|2026-11-30 16:20:45|DOM\\smars|0|0\n")
        code, out, err = self.deploy()
        self.assertEqual(code, 1)
        self.assertIn("the deploy did not land", out)
        self.assertNotIn("<- new", out)
        self.assertNotIn("restore_project", out)

    def test_no_version_at_all(self) -> None:
        self.set("sqlcmd-read.out", "")
        self.fails("read", 1, "lists no version")

    def test_no_traceback(self) -> None:
        self.set("devenv.exit", "1")
        _, _, err = self.deploy()
        self.assertNotIn("Traceback", err)


class FromTheTask(SsisProgram):
    """2.0.20: what is deployed is the task's commit of the project with the task's changes; nothing stays behind; a project outside a task is refused."""

    def worktrees(self) -> List[str]:
        return [line for line in self.git("worktree", "list", "--porcelain").splitlines() if line.startswith("worktree ")]

    def test_the_changed_package_is_built_not_the_commit(self) -> None:
        code, out, err = self.deploy()
        self.assertEqual((code, err), (0, ""), out)
        seen = self.calls()[1]["seen"]
        self.assertEqual(seen, {"Load.dtsx": "load v2", "Stage.dtsx": "stage v1"})  # the task's change, and the package it did not fetch
        self.assertIn("stage: etl at %s, with the task's changes" % self.commit[:12], out)
        self.assertIn("stage: from the task: src/Etl/Load.dtsx", out)

    def test_new_and_deleted_packages(self) -> None:
        (self.task / "DEV" / "etl" / "src" / "Etl" / "Extra.dtsx").write_text("extra", encoding="utf-8")
        self.state["deletes"] = ["etl/src/Etl/Stage.dtsx", "other/src/Etl/Load.dtsx"]
        self.save_state()
        code, out, _ = self.deploy()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.calls()[1]["seen"], {"Extra.dtsx": "extra", "Load.dtsx": "load v2"})
        self.assertIn("src/Etl/Extra.dtsx (new)", out)
        self.assertIn("src/Etl/Stage.dtsx (deleted)", out)

    def test_a_fetched_file_left_as_it_was_is_not_listed(self) -> None:
        (self.task / "DEV" / "etl" / "src" / "Etl" / "Load.dtsx").write_text("load v1", encoding="utf-8")
        code, out, _ = self.deploy()
        self.assertEqual(code, 0, out)
        self.assertIn("stage: from the task: nothing changed", out)

    def test_nothing_stays_behind(self) -> None:
        before = sorted(str(p) for p in self.repo.rglob("*") if ".git" not in p.parts)
        for broken in ("", "devenv.exit"):  # after a deploy, and after a build that failed
            if broken:
                self.set(broken, "1")
            self.deploy()
            built = self.calls()[-1]["cwd"] if self.calls()[-1]["prog"] == "devenv" else self.calls()[1]["cwd"]
            self.assertFalse(os.path.exists(os.path.dirname(os.path.dirname(os.path.dirname(built)))), built)  # the temp folder
            self.assertEqual(len(self.worktrees()), 1, broken)
            self.assertEqual(sorted(str(p) for p in self.repo.rglob("*") if ".git" not in p.parts), before)
            self.assertEqual(sorted(p.name for p in (self.task / "DEV").rglob("*") if p.is_file()), ["Load.dtsx"])
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_the_repository_itself_is_refused(self) -> None:
        for project in (self.project / "Etl.dtproj", self.tmp / "loose" / "DEV" / "etl" / "Etl.dtproj"):
            code, out, err = self.ssis("deploy", "--server", "devbox,14330", "--project", str(project), "--to", "/SSISDB/Sales/Etl")
            self.assertEqual(code, 1, project)
            self.assertEqual(err.splitlines()[0], "ssis deploy: stage failed (exit 1)")
            self.assertIn("is not in a task's DEV/ folder", err)
            self.assertIn("<task>/DEV/<repo>/<path to .dtproj>", err)
        self.assertEqual(self.calls(), [])  # nothing found, built or deployed

    def test_a_path_that_climbs_out_of_the_task_is_refused(self) -> None:
        sneaky = str(self.task / "DEV" / "etl" / ".." / ".." / ".." / ".." / ".." / ".." / "repos" / "etl" / "src" / "Etl" / "Etl.dtproj")
        code, _, err = self.ssis("deploy", "--server", "devbox,14330", "--project", sneaky, "--to", "/SSISDB/Sales/Etl")
        self.assertEqual(code, 1)
        self.assertIn("is not in a task's DEV/ folder", err)

    def test_a_repository_the_task_has_not_fetched_from(self) -> None:
        self.state["targets"] = {}
        self.save_state()
        code, _, err = self.deploy()
        self.assertEqual(code, 1)
        self.assertIn("has fetched nothing of the repository etl", err)
        self.assertIn("harness task fetch etl/src/Etl/Etl.dtproj --read", err)
        self.assertEqual(self.calls(), [])


class Arguments(SsisProgram):
    def test_bad_to(self) -> None:
        for to in ("/SSISDB/Sales", "/SSISDB/Sales/Etl/x", "SSISDB/Sales/Etl", "/ssisdb/Sales/Etl", "/SSISDB//Etl", "/Other/Sales/Etl", ""):
            code, out, err = self.deploy(to)
            self.assertEqual(code, 2, to)
            self.assertEqual(len(err.strip().splitlines()), 1, to)
            self.assertIn("--to must be exactly /SSISDB/<folder>/<project>", err)
        self.assertEqual(self.calls(), [])

    def test_an_abbreviated_or_second_server_is_refused_before_anything_runs(self) -> None:
        # review round 1: the gate reads `--server` only; `--serv` used to be taken by argparse as `--server`, and the last one won
        for extra in (("--serv", "prodbox,14339"), ("--ser", "prodbox,14339"), ("--server", "prodbox,14339"), ("--server=prodbox,14339",)):
            code, _out, _err = self.ssis("deploy", "--server", "devbox,14330", "--project", str(self.dtproj), "--to", "/SSISDB/Sales/Etl", *extra)
            self.assertEqual(code, 2, extra)
        self.assertEqual(self.calls(), [])

    def test_bad_server(self) -> None:
        code, _, err = self.ssis("deploy", "--server", "-evil", "--project", str(self.dtproj), "--to", "/SSISDB/a/b")
        self.assertEqual(code, 2)
        self.assertEqual(self.calls(), [])

    def test_no_other_subcommand_or_option(self) -> None:
        self.assertEqual(self.ssis("run")[0], 2)
        self.assertEqual(self.ssis()[0], 2)
        self.assertEqual(self.ssis("deploy", "--server", "s", "--project", "p", "--to", "/SSISDB/a/b", "--config", "x")[0], 2)

    def test_version_and_help(self) -> None:
        code, out, _ = self.ssis("--version")
        self.assertEqual((code, out.strip()), (0, "ssis 0.1.1"))
        code, out, _ = self.ssis("--help")
        self.assertEqual(code, 0)
        self.assertIn("deploy", out)

    def test_launcher_runs(self) -> None:
        done = subprocess.run([sys.executable, str(PACK / "bin" / "ssis"), "--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "ssis 0.1.1"))


class Find(SsisProgram):
    def prog(self, path: Path, body: str = "#!{python}\nprint('x')\n") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body.format(python=sys.executable), encoding="utf-8")
        path.chmod(0o755)
        return path

    def test_env_override_beats_path(self) -> None:
        mine = self.prog(self.tmp / "mine" / "devenv.com")
        with mock.patch.dict(os.environ, dict(self.env, SSIS_DEVENV=str(mine)), clear=True):
            self.assertEqual(ssis_deploy.find_devenv(), str(mine))
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertEqual(ssis_deploy.find_devenv(), str(self.bin / "devenv.com"))

    def test_wizard_standard_folders_highest_number_first(self) -> None:
        (self.bin / "ISDeploymentWizard.exe").unlink()
        self.prog(self.tmp / "pf" / "Microsoft SQL Server" / "140" / "DTS" / "Binn" / "ISDeploymentWizard.exe")
        high = self.prog(self.tmp / "pf86" / "Microsoft SQL Server" / "160" / "DTS" / "Binn" / "ISDeploymentWizard.exe")
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertEqual(ssis_deploy.find_wizard(), str(high))

    def test_vswhere_gives_devenv_and_the_ssis_extension(self) -> None:
        (self.bin / "devenv.com").unlink()
        (self.bin / "ISDeploymentWizard.exe").unlink()
        vs = self.tmp / "VS" / "2022"
        devenv = self.prog(vs / "Common7" / "IDE" / "devenv.com")
        wiz = self.prog(vs / "Common7" / "IDE" / "CommonExtensions" / "Microsoft" / "SSIS" / "160" / "Binn" / "ISDeploymentWizard.exe")
        self.prog(self.tmp / "pf86" / "Microsoft Visual Studio" / "Installer" / "vswhere.exe", "#!{python}\nimport sys\nprint(" + repr(str(vs)) + ")\n")
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertEqual(ssis_deploy.find_devenv(), str(devenv))
            self.assertEqual(ssis_deploy.find_wizard(), str(wiz))


if __name__ == "__main__":
    unittest.main()
