# Flows (smars-beta)

A flow is a fixed list of steps the board runs by itself. The company writes it as one JSON file, `<knowledge base>/company/flows/<name>.json`; the tool packs give the parts; the harness runs them. The harness knows no tool, and a pack knows no flow: only the file joins them.

A flow has no branches, no loops, no scripts, and no step that a model chooses. Work that needs judgment is a task: a step can open one.

## Start here

1. Copy [night-report.json](night-report.json) to `<knowledge base>/company/flows/night-report.json`. Fill in the connection and the work item.
2. The jobs come from the watch list, `company/tools/watch.json` (see the README of the SQL Server pack).
3. On the board: **Automation** in the top bar. A file that is not right says there what is wrong. The switch allows it on this computer.

Every morning at 07:30 the work item gets one comment: how the night went, by root cause. Nothing went wrong: no agent is started. Something did: **one** agent looks at all of it together, finds which jobs hang on which, and looks into the source of each group.

## Jobs that have not ended at 07:30

They are named as not finished, never as good. The board then asks the server every few minutes (`every_seconds` of `events.json`, 5 minutes as shipped), with no model. When all of them have ended, or `until` has come, the same comment is changed. If one of them failed, the same chat gets one more message with the new failures. There is no third round: what goes wrong after that is in the comment without an analysis.

A server that gave no answer is asked again in the same way, until `until`. What an earlier look saw stays in the comment.

## The file

| Key | What it is |
| --- | --- |
| `name` | The name of the file without `.json`: small letters, digits, `-` |
| `title` | The heading of the report. Optional |
| `on` | When it runs, by this computer's clock: `at` (every day), `from` (when the night begins) and, optional, `until` (how long a job that has not ended is waited for). A person may choose another `at` for their own computer on the Automation page |
| `steps` | 1 to 20 steps, run in order. Each has an `id` of its own, `use` (the part) and `with` (what the part gets) |

A computer that was off at `at` runs the flow when the board next opens that day.

## The parts

| `use` | What it does | `with` | Gives |
| --- | --- | --- | --- |
| `<pack>/<source>` | Asks how the jobs ran in the night. The source is one of the pack's `sources` with `"answers": "status"` | `connection`, `names` (a list): both optional. Left out: the jobs of the watch list | runs |
| `harness/investigate` | Opens one read-only task for everything that went wrong, and takes the causes from its `RCA.md`. The skill is the one the source names in `playbooks`. A flow has at most one | `runs` | causes |
| `harness/render` | Writes the report. No model | `runs`; `causes` and `template` optional | a report |
| `<pack>/report-post` | Sends the report, with the analysis attached. The pack's `provides.report_post` | `connection`, `item`, `file` | - |

`runs`, `causes` and `file` name the `id` of an earlier step. `runs` may be a list of ids: two servers, two kinds of server, one report.

A template is a `.md` file in the same folder. `{title}`, `{period}`, `{summary}`, `{causes}` and `{jobs}` are filled in; every other word stays as it is.

## What holds always

- **The person allows it, on each computer.** A flow that sends something writes with that person's account and does not ask each time. When the file, its template or the connection it writes with changes, it stops until the person allows it again.
- **The gate judges the write** as it judges an agent's: it must be one write to the connection the flow names.
- **The task only reads.** Nobody is at the screen: a call that would need a person is refused. It has a time limit and a limit of refused calls (`run_minutes`, `refusals` of `events.json`).
- **What was not seen is never reported as good.** A server that gave no answer is `unknown`; a job that is not on the server is `missing`; a job that usually runs in these hours and did not is a problem.
- **A job the agent does not explain is listed as such**, with the reason when there is one.
- **An agent wrote the root causes.** The report says that no person has checked them, and which links between jobs the agent worked out by itself.
- **One item, one comment a day.** Sending again changes that day's comment.
- **A step that fails stops the flow**, and the Automation page says why. **Send again** goes on from that step.

What each step gave is kept for 30 days in `.harness/runtime/flows/<name>/<day>/` on this computer.

## For a pack

- A source with `"answers": "status"` (with `kind` and `playbooks`, to be used with `harness/investigate`) and `provides.report_post` are described in [the tool pack contract](../toolpack/README.md).
- The skill in `playbooks` writes `RCA.md` in this form; the program reads the headings and the lines of the jobs, and copies the two parts:

```
## Cause: <title>

- `<job>`: the source
- `<job>`: after `<job>` (known)
- `<job>`: after `<job>` (inferred)

### Root cause

### Next steps

## Not looked into

- `<job>`: <why>
```
