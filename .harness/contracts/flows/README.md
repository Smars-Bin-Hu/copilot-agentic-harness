# Flows (smars-beta)

A flow is a fixed list of steps the board runs by itself. The company writes it as one JSON file, `<knowledge base>/company/flows/<name>.json`; the tool packs give the parts; the harness runs them. The harness knows no tool, and a pack knows no flow: only the file joins them.

A flow has no branches, no loops, no scripts, and no step that a model chooses. Work that needs judgment is a task, not a step.

## Start here

1. Copy [night-report.json](night-report.json) to `<knowledge base>/company/flows/night-report.json`. Fill in the connection and the work item.
2. The jobs come from the watch list, `company/tools/watch.json` (see the README of the SQL Server pack).
3. On the board: Settings, Automation, Flows. A file that is not right says there what is wrong. **On** allows it on this computer.

Every morning, when the watch hours end, the work item gets one comment: how each watched job ran, and for each failed job the root cause and the next steps.

## The file

| Key | What it is |
| --- | --- |
| `name` | The name of the file without `.json`: small letters, digits, `-` |
| `title` | The heading of the report and of the flow in Settings. Optional |
| `on` | When it starts by itself. Only `{"hours": "end"}`: when the watch hours end. Watch hours that are the whole day never end: the flow then runs only with **Run now** |
| `steps` | 1 to 20 steps, run in order. Each has an `id` of its own, `use` (the part) and `with` (what the part gets) |

## The parts

| `use` | What it does | `with` | Gives |
| --- | --- | --- | --- |
| `<pack>/<source>` | Asks how the jobs ran in the watch hours. The source is one of the pack's `sources` with `"answers": "status"` | `connection`, `names` (a list): both optional. Left out: the jobs of the watch list | runs |
| `harness/causes` | Takes the root cause and the next steps of each failed job from the task that investigated it | `runs` | causes |
| `harness/render` | Writes the report. No model | `runs`; `causes` and `template` optional | a report |
| `<pack>/report-post` | Sends the report, with the analyses attached. The pack's `provides.report_post` | `connection`, `item`, `file` | - |

`runs`, `causes` and `file` name the `id` of an earlier step. `runs` may be a list of ids: two servers, two kinds of server, one report.

A template is a `.md` file in the same folder. `{title}`, `{period}`, `{summary}`, `{failures}` and `{jobs}` are filled in; every other word stays as it is.

## What holds always

- **The person allows it, on each computer.** A flow that sends something writes with that person's account and does not ask each time. When the file, its template or the connection it writes with changes, it stops until the person allows it again.
- **The gate judges the write** as it judges an agent's: it must be one write to the connection the flow names.
- **What was not seen is never reported as good.** A server that gave no answer is `unknown`; a job that is not on the server is `missing`.
- **An agent wrote the root causes.** The report says that no person has checked them.
- **The report does not wait.** An investigation that is still running is named as such, and the same comment is updated when it ends.
- **One item, one comment a day.** Sending again changes that day's comment.
- **A step that fails stops the flow**, and Settings says which one and why. **Try again** goes on from that step.

What each step gave is kept for 30 days in `.harness/runtime/flows/<name>/<day>/` on this computer.

## For a pack

- A source with `"answers": "status"` and `provides.report_post` are described in [the tool pack contract](../toolpack/README.md).
- For `harness/causes`, the skill that investigates writes `RCA.md` with the headings `## Root cause` and `## Next steps`. The report copies these two parts and attaches the file.
