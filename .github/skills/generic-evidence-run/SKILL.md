---
name: generic-evidence-run
description: 'Run a command on an outside system the company listed (a database, a cloud, a job) yourself, save what came back whole as numbered evidence in the task (E<n>), and cite it. Use whenever a task needs a fact from DEV, IST or another environment: a count to confirm a requirement, a sample for development, the state after a sync, the output of a test; or when a skill says to generate a script for the user to run and bring back. Keywords: run a query, check in DEV, evidence, sqlcmd, verify, sample data, run record.'
argument-hint: 'What to find out, and in which environment'
type: unit
specificTo: generic
---

# Evidence run: get the fact yourself, save it, cite it

A fact from an environment is worth something only as a saved run with a number. The agent runs the command, the gate decides whether it may (a read runs; a write or a procedure waits for the person), the output goes into the task whole, and the number `E<n>` is cited where the fact is used.

## When to Use This Skill

- A task needs something only an environment can tell: a row count, a sample, a job's state, what a table holds after a change, the output of a test.
- A domain skill or a plan says "generate a script for the user to run in DEV and save the result as evidence": do it yourself instead, when the system is listed.
- The user asks to check, verify, confirm or look at something in DEV, IST or another environment.

**Who starts it: auto.** Use it as soon as a fact from an environment is needed. Recording the run needs the task the fact is for.

**A look, in a Q&A task** (the user asks to run a read and see what comes back, and no other task needs the fact): the task is a `qa` task opened with no questions (skill `harness-my-task`). Run the command for each server, at once. When the chat start names servers reached through a prefix, use `harness as <alias> --` for those. Answer with what each returned, and write under `## Answer` in `TASK.md` each command, whole, with what it printed. Write no steps file and record no `E<n>`: that is only when the user asks to keep it as evidence, or the task becomes other work. Then deliver the task (`harness task deliver --summary "<the answer in a few lines>"`) and stop. That is all.

## Prerequisites

- The system is listed by the company. Do not check the way in before you run: run the command. Only when it fails to log in or to connect, run `harness tools reach` (it reads what the start of the chat found; it probes nothing and answers at once): not reached means stop and give the user its `launch` sentence (how to start VS Code so that the identity is there). `harness tools check` probes every system again; run it only when the user asks. A VS Code that was already running when the user started another with the identity does not have it: a tool that then asks for a password in the terminal fails (`liner: function not supported in this terminal` from sqlcmd); that is the same stop. Not listed: hand the run over (`harness task handoff run`), as before.
- The command is the one the system's skill or the guide gives (the exact program, server and options). For a connection set up in Settings, a prompt that names it comes with a command that reaches it; otherwise `harness connections` gives it (`call`): keep its program, server and options, change only what it asks. Do not invent a server name, an account or a password; none is ever in a command.

## Step-by-Step Workflows

1. **Say what you want to know** in one line, and the environment. In a task, write it in `LOG.md` before you run.
2. **More than one query to run? Ask three questions first**, in this order, and do what the first "yes" says. Every tool call is a model call that reads the whole chat again, and every line of output that enters the chat is paid for again on each later call.
   1. *Can I write down all the queries now?* Yes: run them in one command or one script, send the output to a file in the task folder (`RUNS/<ENV>/run-<time>.txt`), and read only the lines you need. Not one by one. Ten queries run apart are ten model calls; run together they are one or two.
   2. *Do I need the results as they are (for evidence, to compare figures), and is each output short?* Yes: run them yourself; several may run side by side.
   3. *Does the next query depend on the last result, will it take about four calls or more, do I need only the conclusion, and is every call a read?* Yes: this is work for a read-only subagent that hands back the conclusion and the key figures. The one there is, `mapper`, reads files only (it has no terminal) and is called by you, when the task's Parallel subagents switch is on (skill `harness-who-does-it`): for files (saved outputs, logs, code, the knowledge base) hand the reading to it; with the switch off, say once in one line that switching it on would help. Queries that need the terminal you run yourself.

   None of the three: run it yourself.
3. **Run the exact command in the terminal**, one command at a time; several servers may run side by side. The gate judges it:
   - a read runs;
   - a write, a procedure or a job is held: the gate says what to do (`task`: a task whose plan the user approved; `outbox`: the user approves this exact command once on the task page, the draft is in the task's `OUTBOX/`; `human`: hand it over). Do what it says. Do not look for another way to the same result: no other program, no script that reaches the system itself, no smaller version of the command.
   **Several reads on one server go in one command**: one process, one gate check and one turn instead of one each (`-Q "SELECT ...; SELECT 'marker 2'; SELECT ...;"` for sqlcmd). Put a statement that prints a marker between them, so each output can be cut out whole. Reads only: a write goes alone, as it is held for the user anyway, and with it the reads beside it.
4. **A state that takes time** (a job that was started, a load that runs). Never run the query again and again yourself.
   - Expected to end within a few minutes: wait in one call, `harness wait --run "<the read>" --until "<pattern>" --every 30 --out RUNS/<ENV>/wait-<what>.txt`. It runs the read every 30 seconds, ends when the output matches (or after one wait of 4 minutes, exit code 1), and writes the last output to the file. Leave `--timeout` out: the model's cache lives 5 minutes.
   - Longer, or you do not know: hand it to the board, `harness job watch --label "<name>" --probe "<the read>" --done "<pattern>" --fail "<pattern>" --expect <20m|2h> --then "<what you do first when it ends>"`. Then do what its answer says: wait with `harness job wait <id>` (at most 15 minutes in all), or write where the work stands into TASK.md and end your turn. The board looks at the job and wakes you once, with the result, when it ends. The read must name **this** run (its run id, or a start time after you started it): a query for the job's newest row sees the last run's result, and the watch refuses a job that has ended at its first look.
   - Either way only a read of a listed system may be the probe, and no model call happens while it waits.
5. **Save what came back, as steps.** Write `RUNS/<ENV>/steps.md` (written over each time): one step per command, in the order run:

   ````
   ## <what this step checks>

   <one or two sentences: what it checks and what the output shows>

   ```command
   <the whole command, exactly as run: never shortened, no "...">
   ```

   ```output
   <what it printed, whole, as the terminal showed it>
   ```
   ````

   A command that ran several statements is written as one step per statement, in order: its command is the same program, server and options with only that statement, and its words say "run in one call with steps <n>–<m>"; its output is that statement's part, cut at the markers (the lines the marker itself printed left out), otherwise whole. The same holds for the answer in a Q&A `TASK.md`: one row per statement.

   No shortening, no reformatting, no corrected figures. A very long output goes whole into `RUNS/<ENV>/run-<time>.txt` and the step's output says so with its first lines and the count.
6. **Record it:**

   ```
   harness task run record --env <ENV> --steps-file RUNS/<ENV>/steps.md --run-by agent --follow-up "<what it shows, one line>"
   ```

   The task page shows each step with its command laid out and its output as tables. `--given-file` and `--ran-file` are for what the user ran and gave back.

   It adds `## Run N (E<n>)` to `RUNS/<ENV>/results.md` and prints the number.
7. **Cite the number** where the fact is used: `[E<n>]` in `REQ.md`, `PLAN.md`, `RCA.md`, `LOG.md` or the report. The task page lists every `E<n>` with who ran it and where it is cited; a number nobody cites is grey.

## Gotchas

- **A figure with no `[E…]` is a claim.** Write the number of the run beside every fact that came from an environment, including a count you quote in a reply.
- **A large output goes to a file, not into the chat.** Redirect it (`> RUNS/<ENV>/run-<time>.txt`) and read the lines you need. What enters the chat is paid for three times: once when it arrives, again on every later call, and whole once more each time the chat is picked up after a pause.
- **The output is saved as it came.** A corrected, rounded or "cleaned" output is not evidence. Judgement goes beside it, in your words, in `LOG.md`.
- **A server reached through a prefix**: the chat start may name servers this window does not hold; their commands are `harness as <alias> -- <command>`, the rest of the command as always. Never read `.harness/.env` or print the variables of an identity: the gate refuses it.
- **The query goes in the command itself**, in quotes after the option that takes it (`-Q "SELECT …"`). The gate reads only the command line: a query in a shell variable (`Q="SELECT …"; sqlcmd -Q "$Q"`) or in a file it cannot read has no verb for it, and a call with no verb counts as a write, which waits for the user. One command, one query; several queries go in one quoted block or in several commands.
- **A refusal is an answer.** The gate refused: say so, give the user the exact command and what the gate said, and stop that step. A write that waits in the outbox runs once the user approves it, in this session, within the time limit; then record it the same way.
- **In a task with independent checks, a run recorded after the last pass undoes that pass**: the run is evidence the reviewer did not see. Run first, then check ([harness-my-task](../harness-my-task/SKILL.md)).
- **Prod is read only, and a read there is still a run to record.** An environment no pattern names counts as prod.
- **A test task** records its test runs with `task test record` (the environment's criteria, the verdict); use this skill there for a look-up that is not a test step.
- **Do not reach a system another way.** A Python script with a database driver, a different client, a copied connection string: the gate does not see them, and the user did not allow them.

## Troubleshooting

| Issue | Solution |
|-------|----------|
| `tools check` lists no system | The company pack is not synced or holds none: tell the user (`harness company sync`), hand the run over meanwhile |
| The probe says not reachable | Give the user the `launch` sentence; the identity is on the process, so VS Code must be started that way |
| The gate held a read as a write | The command's first verb is not in the system's `verbs`; say so to the user (the pack's owner adds the pattern), do not rephrase the command to slip past |
| `task run record` says the file is empty | The terminal output was not saved: run again and save it before recording |
