"""The sample SQL Server toolkit and what it cannot read: a job script or a package never loses a use without a mark.

Each case is the smallest made-up file. What is read gives its use; what is not read marks the object `dynamic`.
The attribute names are those real packages write (`SqlStmtSourceType`, `UserComponentTypeName`), not the names of
the object model."""

from __future__ import annotations

import json
import shutil
import unittest

from support import REPO, HarnessTestCase
from support import GIT, make_repo

from core import kbextract, kbgraph, kbmap

EXAMPLE = REPO / ".harness" / "examples" / "kb-toolkits" / "sqlserver"
SQL = EXAMPLE / "extract_sqlserver.py"

ADD = "EXEC msdb.dbo.sp_add_job @job_name=N'{}'"
STEP = "EXEC msdb.dbo.sp_add_jobstep @job_id=@jobId, @step_name=N's'"
SQLTASK = "www.microsoft.com/sqlserver/dts/tasks/sqltask"


def script(*lines: str) -> str:
    return "\n".join(lines) + "\n"


def package(inner: str) -> str:
    return ('<?xml version="1.0"?>\n<DTS:Executable xmlns:DTS="www.microsoft.com/SqlServer/Dts" DTS:ExecutableType="Microsoft.Package" DTS:ObjectName="Load">\n'
            f"<DTS:Executables>{inner}</DTS:Executables>\n</DTS:Executable>\n")


def task(kind: str, data: str = "", more: str = "") -> str:
    return f'<DTS:Executable DTS:ObjectName="t" DTS:ExecutableType="{kind}">{more}<DTS:ObjectData>{data}</DTS:ObjectData></DTS:Executable>'


def sql_task(source: str, extra: str = "", more: str = "") -> str:
    return task("Microsoft.ExecuteSQLTask", f'<SQLTask:SqlTaskData {extra} SQLTask:SqlStatementSource="{source}" xmlns:SQLTask="{SQLTASK}" />', more)


def component(class_id: str, inner: str = "", **properties: str) -> str:
    rows = "".join(f'<property name="{key}">{value}</property>' for key, value in properties.items())
    return f'<component componentClassID="{class_id}" name="c"><properties>{rows}</properties>{inner}</component>'


def flow(*components: str, more: str = "") -> str:
    return task("Microsoft.Pipeline", "<pipeline><components>" + "".join(components) + "</components></pipeline>", more)


class Sample(unittest.TestCase):
    def setUp(self) -> None:
        self.tsql = kbextract.load(SQL, "tsql")
        self.ssis = kbextract.load(SQL, "ssis")

    def jobs(self, text: str, path: str = "jobs/deploy.sql") -> dict:
        return {item["id"]: item for item in self.tsql(text, {"db": "", "path": path})}

    def job(self, step: str) -> dict:
        return self.jobs(script(ADD.format("Night"), STEP + step))["job:Night"]

    def pack(self, inner: str, rule: dict = None) -> dict:
        return self.ssis(package(inner), {"stem": "Load", "project": "Etl", "path": "Etl/Load.dtsx", "rule": rule or {}})[0]

    def uses(self, item: dict) -> set:
        return {(ref["kind"], ref["name"]) for ref in item["refs"]}


class JobTests(Sample):
    def test_a_step_with_no_subsystem_is_t_sql(self) -> None:
        item = self.job(", @command=N'EXEC dbo.usp_a', @database_name=N'Shop'")
        self.assertEqual(self.uses(item), {("calls", "dbo.usp_a")})
        self.assertEqual(item["refs"][0]["db"], "Shop")
        self.assertFalse(item["dynamic"])

    def test_a_kind_of_step_or_a_command_held_in_a_variable_marks_the_job(self) -> None:
        for step in (", @subsystem=@kind, @command=N'EXEC dbo.usp_a'", ", @subsystem=N'TSQL', @command=@sql", ", @command=@sql + N' 1'"):
            item = self.job(step)
            self.assertEqual((item["refs"], item["dynamic"]), ([], True), step)
        for step in (", @subsystem=N'TSQL', @command=N''", ", @subsystem=N'TSQL'", ", @command=N'EXEC dbo.usp_log @command = @text, @subsystem = @kind'"):
            self.assertFalse(self.job(step)["dynamic"], step)  # nothing to run, or the words are inside the command

    def test_a_job_or_a_step_in_a_comment_is_not_one(self) -> None:
        found = self.jobs(script(ADD.format("Night"), STEP + ", @command=N'EXEC dbo.usp_a'", "-- old: sp_add_jobstep @command=@gone",
                                 "/* EXEC msdb.dbo.sp_add_job @job_name=N'Gone' */", "PRINT N'sp_add_jobstep done'"))
        self.assertEqual(list(found), ["job:Night"])
        self.assertEqual((self.uses(found["job:Night"]), found["job:Night"]["dynamic"]), ({("calls", "dbo.usp_a")}, False))
        procedure = self.tsql("-- see sp_add_job in jobs/\nCREATE PROCEDURE dbo.usp_a AS\nSELECT 1;\n", {"db": "Shop", "path": "a.sql"})
        self.assertEqual([item["id"] for item in procedure], ["sp:Shop.dbo.usp_a"])

    def test_a_long_command_line_is_not_searched_for_a_package(self) -> None:
        class Never:
            def search(self, text: str) -> None:
                raise AssertionError("searched")  # the pattern takes minutes on a long line that names no package

        scope = self.tsql.__globals__
        kept, scope["PACKAGE"] = scope["PACKAGE"], Never()
        try:
            item = self.job(", @subsystem=N'CmdExec', @command=N'" + "copy a b & " * 5000 + "'")
        finally:
            scope["PACKAGE"] = kept
        self.assertEqual((item["refs"], item["dynamic"]), ([], True))

    def test_a_command_line_or_a_powershell_step_marks_the_job(self) -> None:
        for step in (", @subsystem=N'CmdExec', @command=N'python pull.py'",
                     ", @subsystem=N'PowerShell', @command=N'powershell -File move.ps1'",
                     ", @subsystem=N'CmdExec', @command=N'sqlcmd -S srv -Q \"EXEC dbo.usp_a\"'",
                     ", @subsystem=N'ANALYSISCOMMAND', @command=N'<Process />'"):
            item = self.job(step)
            self.assertEqual((item["refs"], item["dynamic"]), ([], True), step)

    def test_a_command_line_that_runs_a_package_is_still_a_use(self) -> None:
        item = self.job(", @subsystem=N'CmdExec', @command=N'dtexec /F \"C:\\etl\\Load.dtsx\"'")
        self.assertEqual({(ref["kind"], ref["name"], ref["as"]) for ref in item["refs"]}, {("runs", "Load", "package")})
        self.assertFalse(item["dynamic"])

    def test_a_job_named_by_a_variable_does_not_give_its_steps_to_the_job_before_it(self) -> None:
        found = self.jobs(script(
            ADD.format("Load_A"), STEP + ", @subsystem=N'TSQL', @command=N'EXEC dbo.usp_a'",
            "EXEC msdb.dbo.sp_add_job @job_name=@name", STEP + ", @subsystem=N'TSQL', @command=N'EXEC dbo.usp_b'",
            "EXEC msdb.dbo.sp_add_job @job_name=@other", STEP + ", @subsystem=N'TSQL', @command=N'EXEC dbo.usp_c'",
            ADD.format("Load_D"), STEP + ", @subsystem=N'TSQL', @command=N'EXEC dbo.usp_d'"))
        self.assertEqual(list(found), ["job:Load_A", "job:jobs/deploy.sql", "job:Load_D"])
        self.assertEqual(self.uses(found["job:Load_A"]), {("calls", "dbo.usp_a")})
        self.assertEqual(self.uses(found["job:Load_D"]), {("calls", "dbo.usp_d")})
        unnamed = found["job:jobs/deploy.sql"]  # named by its file: both jobs whose name is not written
        self.assertEqual(self.uses(unnamed), {("calls", "dbo.usp_b"), ("calls", "dbo.usp_c")})
        self.assertEqual((unnamed["dynamic"], unnamed["line"]), (True, 3))
        self.assertFalse(found["job:Load_A"]["dynamic"] or found["job:Load_D"]["dynamic"])

    def test_a_job_named_by_a_variable_alone_in_its_file_is_an_object(self) -> None:
        found = self.jobs(script("EXEC msdb.dbo.sp_add_job @job_name=@name", STEP + ", @subsystem=N'TSQL', @command=N'EXEC dbo.usp_b'"), path="jobs/one.sql")
        self.assertEqual(list(found), ["job:jobs/one.sql"])
        self.assertTrue(found["job:jobs/one.sql"]["dynamic"])

    def test_a_step_that_names_its_job_is_that_jobs_wherever_it_stands(self) -> None:
        step = "EXEC msdb.dbo.sp_add_jobstep @job_name=N'{}', @step_name=N's', @command=N'EXEC dbo.{}'"
        found = self.jobs(script(ADD.format("Load_A"), ADD.format("Load_B"), step.format("load_a", "usp_a"), step.format("Load_B", "usp_b"),
                                 STEP + ", @command=N'EXEC dbo.usp_c'"))
        self.assertEqual(self.uses(found["job:Load_A"]), {("calls", "dbo.usp_a")})
        self.assertEqual(self.uses(found["job:Load_B"]), {("calls", "dbo.usp_b"), ("calls", "dbo.usp_c")})  # no name: the job declared last

    def test_a_call_after_a_step_that_names_another_job_does_not_move_the_step(self) -> None:
        for after in ("EXEC msdb.dbo.sp_start_job @job_name = N'Load_A'", "EXEC msdb.dbo.sp_attach_schedule @job_name=N'Load_A', @schedule_name=N'Nightly'",
                      "-- then start it: @job_name = N'Load_A'"):
            found = self.jobs(script(ADD.format("Load_A"), STEP + ", @command=N'EXEC dbo.usp_a'", ADD.format("Load_B"), STEP + ", @command=N'EXEC dbo.usp_b'", after))
            self.assertEqual(self.uses(found["job:Load_A"]), {("calls", "dbo.usp_a")}, after)
            self.assertEqual(self.uses(found["job:Load_B"]), {("calls", "dbo.usp_b")}, after)

    def test_a_job_started_by_its_id_marks_the_one_that_starts_it(self) -> None:
        item = self.job(", @subsystem=N'TSQL', @command=N'EXEC msdb.dbo.sp_start_job @job_id=@id'")
        self.assertTrue(item["dynamic"])
        self.assertNotIn("runs", {ref["kind"] for ref in item["refs"]})
        named = self.job(", @subsystem=N'TSQL', @command=N'EXEC msdb.dbo.sp_start_job @job_name=N''Load_A'''")
        self.assertIn(("runs", "Load_A"), self.uses(named))
        self.assertFalse(named["dynamic"])

    def test_the_first_statement_of_a_step_may_call_a_procedure_without_exec(self) -> None:
        self.assertEqual(self.uses(self.job(", @command=N'dbo.usp_a 1'")), {("calls", "dbo.usp_a")})
        self.assertEqual(self.uses(self.job(", @command=N'[Shop].[dbo].[usp_a] @day = 1'")), {("calls", "[Shop].[dbo].[usp_a]")})
        for not_a_call in ("SELECT 1", "BEGIN TRAN", "usp_a 1", "PRINT .5", "SELECT .5 * 2"):  # one bare word may be a keyword: not taken
            self.assertEqual(self.job(f", @command=N'{not_a_call}'")["refs"], [], not_a_call)
        started = self.job(", @command=N'msdb.dbo.sp_start_job @job_name = N''Load_A'''")  # a wrapper is seen without EXEC too
        self.assertEqual(self.uses(started), {("calls", "msdb.dbo.sp_start_job"), ("runs", "Load_A")})

    def test_a_return_value_is_not_sql_built_at_run_time(self) -> None:
        text = "CREATE PROCEDURE dbo.usp_run AS\nDECLARE @rc int;\nEXEC @rc = dbo.usp_step;\nEXECUTE @rc=dbo.usp_other;\n"
        item = self.tsql(text, {"db": "Shop", "path": "a.sql"})[0]
        self.assertEqual(self.uses(item), {("calls", "dbo.usp_step"), ("calls", "dbo.usp_other")})
        self.assertFalse(item["dynamic"])
        held = self.tsql("CREATE PROCEDURE dbo.usp_any @proc sysname AS\nEXEC @proc;\n", {"db": "Shop", "path": "a.sql"})[0]
        self.assertTrue(held["dynamic"])


class PackageTests(Sample):
    def test_a_procedure_called_for_its_return_value(self) -> None:
        item = self.pack(sql_task("EXEC ? = audit.usp_log ?"))
        self.assertEqual(self.uses(item), {("calls", "audit.usp_log")})
        self.assertFalse(item["dynamic"])
        for odbc in ("{call dbo.usp_a(?)}", "{ ? = call dbo.usp_a(?, ?) }"):
            self.assertEqual(self.uses(self.pack(sql_task(odbc))), {("calls", "dbo.usp_a")}, odbc)

    def test_an_ado_net_destination_writes_its_table_and_a_source_reads_it(self) -> None:
        host = "Microsoft.ManagedComponentHost"  # the class of both: the second property tells them apart
        item = self.pack(flow(
            component(host, UserComponentTypeName="Microsoft.DataReaderSourceAdapter", TableOrViewName="&quot;dbo&quot;.&quot;stg_orders&quot;", AccessMode="0"),
            component(host, UserComponentTypeName="Microsoft.ADONETDestination", TableOrViewName="&quot;dbo&quot;.&quot;orders&quot;")))
        self.assertEqual(self.uses(item), {("reads", '"dbo"."stg_orders"'), ("writes", '"dbo"."orders"')})
        self.assertFalse(item["dynamic"])

    def test_a_component_named_only_by_a_guid_is_told_by_its_input(self) -> None:
        item = self.pack(flow(
            component("{BCEFE59B-6819-47F7-A125-63753B33ABB7}", "<outputs><output name=\"o\" /></outputs>", OpenRowset="[dbo].[stg_orders]"),
            component("{5A0B62E8-D91D-49F5-94A5-7BE58DE508F0}", "<inputs><input name=\"i\" /></inputs>", OpenRowset="[dbo].[orders]")))
        self.assertEqual(self.uses(item), {("reads", "[dbo].[stg_orders]"), ("writes", "[dbo].[orders]")})

    def test_sql_from_a_variable_or_a_file_marks_the_package(self) -> None:
        for origin, source in (("Variable", "User::Sql"), ("FileConnection", "load.sql")):
            item = self.pack(sql_task(source, f'SQLTask:SqlStmtSourceType="{origin}"'))
            self.assertEqual((item["refs"], item["dynamic"]), ([], True), origin)
        direct = self.pack(sql_task("EXEC dbo.usp_a", 'SQLTask:SqlStmtSourceType="DirectInput"'))
        self.assertEqual((self.uses(direct), direct["dynamic"]), ({("calls", "dbo.usp_a")}, False))

    def test_a_statement_that_is_only_the_name_of_a_procedure(self) -> None:
        self.assertEqual(self.uses(self.pack(sql_task("dbo.usp_a ?"))), {("calls", "dbo.usp_a")})
        self.assertEqual(self.uses(self.pack(sql_task("usp_a", 'SQLTask:IsStoredProc="True"'))), {("calls", "usp_a")})
        self.assertEqual(self.pack(sql_task("usp_a", 'SQLTask:IsStoredProc="False"'))["refs"], [])
        self.assertEqual(self.uses(self.pack(sql_task("EXEC dbo.usp_a", 'SQLTask:IsStoredProc="True"'))), {("calls", "dbo.usp_a")})

    def test_a_job_or_a_package_started_by_its_name_from_a_package(self) -> None:
        item = self.pack(sql_task("EXEC msdb.dbo.sp_start_job N'Night'"))
        self.assertIn(("runs", "Night", "job"), {(ref["kind"], ref["name"], ref.get("as")) for ref in item["refs"]})
        self.assertFalse(item["dynamic"])
        self.assertTrue(self.pack(sql_task("EXEC msdb.dbo.sp_start_job @job_name = @job"))["dynamic"])
        rule = {"by_name": [{"call": "catalog.create_execution", "param": "@package_name", "as": "package", "kind": "runs"}]}
        wrapped = self.pack(sql_task("EXEC SSISDB.catalog.create_execution @folder_name = N'F', @package_name = N'Child.dtsx'"), rule)
        self.assertIn(("runs", "Child", "package"), {(ref["kind"], ref["name"], ref.get("as")) for ref in wrapped["refs"]})

    def test_a_task_of_a_kind_that_is_not_read_marks_the_package(self) -> None:
        unread = (task("Microsoft.ScriptTask", '<ScriptProject Name="ST_1" Language="CSharp" />'),
                  task("Microsoft.ExecuteProcess", '<ExecuteProcessData Executable="python.exe" Arguments="pull.py" />'),
                  task("Microsoft.BulkInsertTask", '<BulkInsertTaskData DestinationTableName="[dbo].[orders]" />'),
                  task("Microsoft.ExecuteDTS2000PackageTask"),
                  task("Vendor.Tasks.Upload, Vendor.Upload, Version=1.0.0.0"))
        for inner in unread:
            self.assertTrue(self.pack(inner)["dynamic"], inner)

    def test_the_kinds_that_are_read_or_use_nothing_do_not_mark_it(self) -> None:
        inner = "".join([
            sql_task("EXEC dbo.usp_a"), flow(component("Microsoft.OLEDBSource", OpenRowset="[dbo].[orders]")),
            task("Microsoft.ExecutePackageTask", "<ExecutePackageTask><PackageName>Child.dtsx</PackageName></ExecutePackageTask>"),
            task("STOCK:SEQUENCE", more="<DTS:Executables>" + sql_task("EXEC dbo.usp_inner") + "</DTS:Executables>"),
            task("STOCK:FORLOOP"), task("STOCK:FOREACHLOOP"),
            task("Microsoft.ExpressionTask"), task("Microsoft.SendMailTask"), task("Microsoft.FileSystemTask"),
            task("Microsoft.SqlServer.Dts.Tasks.ExecuteSQLTask.ExecuteSQLTask, Microsoft.SqlServer.SQLTask, Version=10.0.0.0"), task("SSIS.Pipeline.2"),
        ])
        item = self.pack(inner)
        self.assertFalse(item["dynamic"])
        self.assertEqual(self.uses(item), {("calls", "dbo.usp_a"), ("reads", "[dbo].[orders]"), ("runs", "Child"), ("calls", "dbo.usp_inner")})

    def test_a_script_component_or_sql_from_a_variable_in_a_data_flow_marks_the_package(self) -> None:
        for inner in (component("Microsoft.ManagedComponentHost", UserComponentTypeName="Microsoft.ScriptComponentHost"),
                      component("Microsoft.OLEDBSource", SqlCommandVariable="User::Query"),
                      component("Microsoft.OLEDBSource", OpenRowsetVariable="User::Table")):
            self.assertTrue(self.pack(flow(inner))["dynamic"], inner)

    def test_an_expression_on_what_is_read_marks_the_package(self) -> None:
        expression = '<DTS:PropertyExpression DTS:Name="{}">"x" + @[User::Name]</DTS:PropertyExpression>'
        item = self.pack(sql_task("EXEC dbo.usp_static", more=expression.format("SqlStatementSource")))
        self.assertEqual((self.uses(item), item["dynamic"]), ({("calls", "dbo.usp_static")}, True))
        self.assertTrue(self.pack(flow(component("Microsoft.OLEDBSource", SqlCommand="SELECT 1"), more=expression.format("[src].[SqlCommand]")))["dynamic"])
        self.assertFalse(self.pack(sql_task("EXEC dbo.usp_static", more=expression.format("Disable")))["dynamic"])

    def test_a_child_package_named_by_a_connection_marks_the_package(self) -> None:
        item = self.pack(task("Microsoft.ExecutePackageTask", "<ExecutePackageTask><Connection>{A1}</Connection></ExecutePackageTask>"))
        self.assertEqual((item["refs"], item["dynamic"]), ([], True))


FILES = {
    "Shop/Shop.sqlproj": "<Project />\n",
    "Shop/dbo/Tables/orders.sql": "CREATE TABLE [dbo].[orders] (id int NOT NULL)\nGO\n",
    "Shop/dbo/Stored Procedures/usp_a.sql": "CREATE PROCEDURE dbo.usp_a AS\nSELECT 1;\n",
    "Shop/dbo/Stored Procedures/usp_b.sql": "CREATE PROCEDURE dbo.usp_b AS\nSELECT 1;\n",
    "Shop/dbo/Stored Procedures/usp_log.sql": "CREATE PROCEDURE dbo.usp_log AS\nSELECT 1;\n",
    "jobs/deploy.sql": script(
        ADD.format("Load_A"), STEP + ", @command=N'EXEC dbo.usp_a', @database_name=N'Shop'",
        "EXEC msdb.dbo.sp_add_job @job_name=@name", STEP + ", @subsystem=N'TSQL', @command=N'EXEC dbo.usp_b', @database_name=N'Shop'"),
    "jobs/files.sql": script(ADD.format("Files"), STEP + ", @subsystem=N'CmdExec', @command=N'python pull.py'"),
    "Etl/Etl.dtproj": "<Project />\n",
    "Etl/Load.dtsx": package(
        sql_task("EXEC ? = dbo.usp_log") + flow(component("Microsoft.ManagedComponentHost", UserComponentTypeName="Microsoft.ADONETDestination", TableOrViewName="&quot;dbo&quot;.&quot;orders&quot;"))),
    "Etl/Pull.dtsx": package(task("Microsoft.ScriptTask", '<ScriptProject Name="ST_1" />')),
}


@unittest.skipUnless(GIT, "git is not installed")
class WholeMapTests(HarnessTestCase):
    """The same through `kb map` on a repository: what a reader of the map gets."""

    def setUp(self) -> None:
        super().setUp()
        repos = self.root / "source" / "repos"
        make_repo(repos / "repo_a", FILES)
        (self.root / ".harness" / "policies" / "target.override.json").write_text(json.dumps({"repos_root": str(repos)}), encoding="utf-8")
        kit = self.root / "knowledge-base" / "toolkit"
        shutil.copytree(EXAMPLE, kit)
        (kit / "facts.jsonl").write_text("", encoding="utf-8")  # the sample's facts are about its own made-up repository

    def test_the_map_shows_the_uses_and_names_what_it_could_not_read(self) -> None:
        result = kbmap.build(self.root)
        self.assertEqual((result["empty_files"], result["failed_files"]), (0, 0))
        self.assertEqual(result["dynamic_sample"], ["job:Files", "job:jobs/deploy.sql", "package:Etl/Pull"])
        graph = kbgraph.Graph.load(self.root)
        self.assertEqual(graph.out["job:Load_A"], [("sp:Shop.dbo.usp_a", "calls")])  # no @subsystem; and not the step of the job after it
        self.assertEqual(graph.out["job:jobs/deploy.sql"], [("sp:Shop.dbo.usp_b", "calls")])
        self.assertEqual(sorted(graph.out["package:Etl/Load"]), [("sp:Shop.dbo.usp_log", "calls"), ("table:Shop.dbo.orders", "writes")])
        self.assertEqual(result["unused_sample"], ["package:Etl/Load", "package:Etl/Pull"])  # every procedure is used by something the map read
        near = kbgraph.near(self.root, "job:Files")
        self.assertTrue(near["dynamic"])
        self.assertIn("命令行", near["note"])


if __name__ == "__main__":
    unittest.main()
