---
name: sqlserver-jobs
description: 'How this team deploys a script to DEV, and starts, watches and checks a SQL Server job: the procedures to call, the log table to read, how long to wait, what counts as done; QAT and PROD go to the person. Use when a task needs a script deployed, a job run (a load, a sync, a nightly batch) or its result checked. Keywords: deploy the script, run the script, sqlcmd -i, run the job, start the load, job status, job log, wait for the job.'
type: unit
specificTo: generic
---

# SQL Server jobs: start, wait, check

Find the connection first: `harness connections find <words>` (system and environment). If two fit, ask the user which; never guess.

A sample skill of the `sqlserver` tool pack (made-up names). In your copy of the pack, put the team's real procedure and table names in and keep the shape. Start every command from the one the connection gives (`harness connections find` shows the connection; the details that follow show its `sqlcmd` line: server, port and the sign-in options) and add `-Q` or `-i`. The sign-in is on the process (see the pack's README), never in a command: `-E` is only for a Windows account, so add it only when the connection's own line has it. A SQL account has no `-E`.

## When to Use This Skill

- A task needs a script deployed to DEV (a procedure, a table change, a configuration sync).
- A task needs a job run in an environment and its result checked (a test step, a sync after a write-back, a sample load).
- The user says "run the job", "start the load", "did the job finish", "check the job log".

## Step-by-Step Workflows

**Deploy a script to DEV yourself**, in one command, before any job step. DEV is your workbench. The script is a file in the task folder (`DEV/_server/<path>`, after the plan is approved; a dry run and a commit run are two files there, `<name>.sql` and `<name>_commit.sql`): `sqlcmd -S <server>,<port> -i <file>` (the connection's own options; the path from the repository root, no `-Q`). The gate holds it as a write and the card shows the file: the user approves it, or opens that connection for the task (the button on the card). Do as the hold says. **Save what it printed whole** in `RUNS/DEV/` (`run-<time>.txt`) and record it: `harness task run record --env DEV --run-by agent ...` (the skill `generic-evidence-run`). **IST and up are not yours to change**: the change itself goes to the repository (`DEV/<repository>/`), and the team's pipeline takes it there; a script that must still run there by hand is the user's: `harness task handoff run --env <ENV> --what "<file>"`, and stop. A script that fails halfway is read from the error, not run again at once.

**A job:**

1. **Name the job and the environment.** DEV by default; IST only when the user said so for this task; QAT and PROD are the user's (hand them over with `harness task handoff run`). The job names are in the knowledge base (`harness kb show <part of the name>`), as the code names them; UNKNOWN is not a name. The connection of each environment, and its command, is in `harness connections` (`call`).

   **Then read how long it ran before, from the server, and the server's time**, in one read before you start it: that is your `--expect` in step 3, a number the server measured instead of a guess. A SQL Agent job keeps its runs in `msdb` (`step_id = 0` is the whole job; `run_duration` is HHMMSS):

   ```
   sqlcmd -S sql-dev.example.local,1433 -b -W -Q "SET NOCOUNT ON; SELECT SYSDATETIME() AS now; SELECT TOP 5 h.run_date, h.run_status, h.run_duration / 10000 * 60 + h.run_duration / 100 - h.run_duration / 10000 * 100 AS minutes FROM msdb.dbo.sysjobhistory h JOIN msdb.dbo.sysjobs j ON j.job_id = h.job_id WHERE j.name = N'<job name>' AND h.step_id = 0 ORDER BY h.instance_id DESC"
   ```

   A job started with `usp_job_start` is read from its log table the same way (`DATEDIFF(MINUTE, started_at, ended_at)` of its last ended runs). Take the longest run that ended well (`run_status` 1), rounded up, for `--expect`. No rows (a new job, history cleared) or no read rights on `msdb`: do not repair that; give your own guess and go on. This read is the only look before the start.
2. **Start it.** A procedure is an `exec`: the gate holds it for the user (the outbox) unless the user opened that connection for this task (the button on the card of the held call). Run (with the connection's own sign-in options, as above):

   ```
   sqlcmd -S sql-dev.example.local,1433 -Q "EXEC dbo.usp_job_start @name = N'<job name>'"
   ```

   Held: do as the hold says (wait for the answer, and run it again when it is approved).
3. **Hand the wait to the harness: `harness job watch` is your very next command after the start**, for every job, a 30-second one too. `usp_job_start` (or `msdb.dbo.sp_start_job`) returns at once; the job runs on the server. Do not look at the job yourself first, and never wait with a loop of your own (`sleep`, `for ... sqlcmd ...`, `WAITFOR`): the board then does not know the job, nobody is woken, and a long job holds your terminal call until the editor cuts it. Note the time you started it (or the run id it returned), and give `--expect` the time step 1 read (60m below is only an example), then:

   ```
   harness job watch --label "DEV <job name>" --probe "sqlcmd -S sql-dev.example.local,1433 -b -h -1 -W -Q \"SET NOCOUNT ON; SELECT TOP 1 status FROM dbo.job_log WHERE job_name = N'<job name>' AND started_at >= '<start time>' ORDER BY started_at DESC\"" --done "SUCCEEDED" --fail "FAILED" --expect 60m --then "check the row counts"
   ```

   The query must name **this** run: the `started_at >= '<start time>'` (or the run id `usp_job_start` returned), never just the newest row, which is the last run's until this one writes its own. Keep `-b`: without it `sqlcmd` ends with 0 after a SQL error (a wrong table name), and the board takes the job for running. It must print a row while the job runs (so no `WHERE status = 'SUCCEEDED'`): a read that prints nothing again and again is taken for one that finds no row of this run. Take the start time from the server (`SELECT SYSDATETIME()`), not from this computer's clock. A SQL Agent job started with `sp_start_job` is read from `msdb.dbo.sysjobactivity` (`start_execution_date` not before your start, then `stop_execution_date`) and `msdb.dbo.sysjobhistory` (`run_status`: 1 succeeded, 0 failed, 3 cancelled); that needs read rights on `msdb`. Then do what the answer says: a job expected to take more than 15 minutes is left to the board (write where the work stands into TASK.md and end your turn; the board wakes you once, with the result, when it ends); a shorter one is waited for with `harness job wait <id>`, at most 15 minutes in all. Only when `harness job watch` itself says it cannot watch (no board, a read it cannot run) and tells you so, wait with one `harness wait --run "<the same read>" --until "SUCCEEDED|FAILED" --every 30 --out RUNS/DEV/wait-<job name>.txt`.
   **Name the job and say how long it has run.** Add `--job "<job name>"` (the SQL Agent job's own name, never the run id): the harness then remembers how long it runs and tells you next time. Without `--job` nothing is kept. **A job a person already started** (the user says "it is running", or you find it running): read the id of this run and its start time first (`msdb.dbo.sysjobactivity`: `start_execution_date`, `stop_execution_date IS NULL`, or the run id of the log table), make the probe name that run, and give how long it has run so far with `--ran` (`--ran 25m`, from the server's own clock: `DATEDIFF(MINUTE, start_execution_date, SYSDATETIME())`). Without `--ran` the time kept is only the time watched.
4. **Check the result** with the team's checks (row counts, the error column of `dbo.job_log`), each as a read saved whole, and record them: `harness task run record --env DEV --run-by agent ...` (the skill `generic-evidence-run`). Cite the numbers as `[E<n>]`.
5. A job that FAILED: save the error rows as evidence, do not start it again; tell the user.
6. **The message says the board can no longer see the job** (it ran past its give-up time, the read failed three times, or the gate no longer passes the read): that is not a result. Now you do look yourself: run the read one time, not in a loop (a read that failed is repaired first; a read the gate no longer passes is not gone round: tell the user). Ended: go on with step 4 or 5. Still running, and you have not handed it over again before: `harness job watch` once more, the same read; when it ran past its give-up time, add a longer `--give-up` (at most 24h). Still running after that, or you cannot tell: tell the user what you saw, and stop. Never start the job again or stop it on the server by yourself.

## Gotchas

- **Check the way in first** (`harness tools reach`: the connection must be reachable). The identity is on the board's agent host: when `sqlcmd` asks for a password and fails (`liner: function not supported in this terminal`), the host does not hold that Windows account. Use the call `harness connections find <name>` prints (with `harness as <name> --` when it says so), or stop and tell the person to check the sign-in in Connections & sign-ins.
- `usp_job_start` returns at once; the job runs on the server. "Started" is not "done": only the watch (or `harness wait`) on the log table says done.
- `harness job watch` says the first look failed: nothing is watched. Repair what the printed line names, and watch again; do not wait.
- The message's time is when the board saw the end, not how long the job ran: take the run time from the job's own log table.
- `harness job watch` says the job ended at its first look: the query found the last run's row. Add the start time or the run id, and watch again.
- A procedure that does its own hour of work in the session (no job behind it) keeps `sqlcmd` from returning: there is nothing to watch. Ask the user to run it as a SQL Agent job.
- Waiting costs no model calls; asking the agent to "check again in a minute" costs one each time.
- A read in a `sleep` loop passes the gate (each read is allowed), and that is the trap: it works for a short job and tells the board nothing. `harness job watch` first, always.
- The query is in the command, in the quotes after `-Q`: a query in a shell variable or a file has no verb the gate can see, and counts as a write.
- Nothing in this skill writes to prod: the gate refuses it, and so does this skill.

## Troubleshooting

| Issue | Solution |
|-------|----------|
| `harness wait` says the command is not a read | The probe query has a verb the pack counts as a write (`INTO`, `EXEC`); use a plain `SELECT` |
| `matched: false` after the timeout | The job may still run; hand it to the board with `harness job watch` |
| `harness job watch` says the board cannot see the job | Read the reason; fix `--probe` (a plain `SELECT`, this run only) and watch again |
| The gate holds the start procedure | Expected: the user approves the exact command once, or opens the DEV connection for this task |
