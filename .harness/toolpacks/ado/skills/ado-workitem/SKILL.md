---
name: ado-workitem
description: 'Read Azure DevOps work items and write to them, with the ado program: read an item with its links, comments and history, list items, run a saved query, add a comment, change state, fields or tags, link items, attach a file, create an item. Use when the user names a work item (ado:<id>), asks what one says or what changed, or asks to update or create one. Keywords: work item, ticket, user story, bug, board, board column, comment, state, tag, link, attachment, create a ticket, iteration, sprint, area, start date, target date, saved query.'
type: unit
specificTo: generic
---

# Azure DevOps work items with `ado`

Find the connection first: `harness connections find <words>` (system and environment). If two fit, ask the user which; never guess.

**Do not use `az rest`, `az boards` or `az devops`, and do not install any extension.** Every step is one `ado` command; it knows the addresses, versions, sign-in and the connection.

## When to Use This Skill

- The user names a work item (`ado:12345`), or asks what one says, who changed it, what it is linked to.
- The user asked to write one: a comment, a state, a tag, a link, a file, a new item.

## Step-by-Step Workflows

**Read** (runs without asking):

```
ado item 12345            fields, board column, dates, tags, parent, children, related, attached files, description
ado comments 12345        ado history 12345 (who changed what, when)
ado links 12345           ado attachments 12345 [--out <folder>]
ado items --mine          also --assigned "<person>" --type Bug --state Active --column Doing --tag x --area <path> --iteration <path>|current --all, or --query "<WIQL>"
ado queries               the saved queries; ado query <id or "Shared Queries/Name">
ado tags                  the tags in use
```

**Before a write, ask for the allowed values** instead of guessing: `ado types`, `ado states --type "User Story"`, `ado fields --type Bug`, `ado areas`, `ado iterations --current`, `ado tags`.

**Write.** A write the user asked for in this task goes straight to the command, with the words they asked for: do not ask in the chat first. The gate holds it, and the card on the task page shows the exact words; that card is the user's yes. A write the user did not ask for (a comment you think would help, a state you would change): ask in the chat first, and write only when they say yes. The one exception: a note that a Stop line or the go-on message names, with its `ado note` command (skill `ado-ticket-note`).

1. Have a task, and link the item to it: no task yet (a small ticket job) → open a Q&A task first (skill `harness-my-task`); then `harness task link add --task <task> ado:<id>` (`--task` when several tasks are open). A write to an item the task is not linked to is refused.
2. Run one of:
   ```
   ado comment 12345 --text "line one\nline two"   (`\n` is a line break, `\\` one backslash, any other backslash stays; or --file <the file of the next paragraph>)
   ado update 12345 --state Resolved --tag urgent --untag old --field priority=2
   ado update 12345 --field "Start Date=2026-12-10" --field "Target Date=2026-12-12"
   ado link 12345 --to 12300 --type parent      --to is the parent of 12345; child | related too
   ado unlink 12345 --to 12300
   ado attach 12345 --file <path>
   ado create --type Bug --title "…" --area "<path>" --iteration "<path>" --parent 12345 --tag x
   ```
   A text that is long, or has a Windows path or a regular expression, goes in a file first and `--file <that file>` names it. Keep every file you send in `OUT/ado/<id>/` of the task folder, one new file per write, named `<yyyymmdd-hhmmss>-comment.md` (the time from `date +%Y%m%d-%H%M%S`; never reuse or overwrite one: they are the record of what was sent). The path is from the repository root: `.workspace/sandbox/tasks/<task>/OUT/ado/<id>/<name>`. Not at the root of the task folder.
3. The gate holds the write: do as the hold says (tell the user what waits, wait for the answer, and once it is approved run the line the wait gives you, `harness run <handle>`, alone). When the user opened the linked items for the task, a write to them runs at once; a new item always waits. There is no delete.

**A comment is Markdown**: `ado comment` sends the text as Markdown, as written. Headings, lists, `code`, tables and links show on the item; write no HTML. `--description` of `update` and `create` is not Markdown: its lines are kept, nothing else is formatted.

**What a comment says**: when the user gave the words, send those words. When they asked for an update and gave none, write 3 to 6 short bullets, one line each, that sum up what was done and what came of it. The readers do not know the harness, so none of its words go in: no evidence ids (`E1`), no requirement or test ids (`R1`, `T1`), no round, checkpoint, gate, promote or independent check, no `REQ.md`, `PLAN.md` or path of the task folder. Say the thing itself:

- Not: "E3: R1 passed in RUNS/DEV/results.md, promote done after check round 2."
- But: "Loaded the two test dates on DEV: all 10 tables have the expected row counts." and "Code is on branch `feature/late_files`, ready for review."

**Test result as a comment**: write what was run, where, and what came back, in the same short bullets, into a new file in `OUT/ado/<id>/` (as in step 2), then `ado comment <id> --file <that file>`. `ado attach <id> --file <path>` adds a file (a log, a screenshot) when the text is too long. Before `update --state`, read `ado item <id>` and `ado states --type <type>`; a workflow may allow only some moves.

## Gotchas

- Read this skill instead of trying `ado --help` or other commands. `--json` works before or after the command.
- `ado` checks a state, a type, an area, an iteration and a field name before it writes and lists the allowed ones: take one of those, never invent another.
- An item is for people: write only what the user asked for, not the task's working notes. A comment the user asked for is written as it is asked; do not add to it.
- `ado: … 401 …`: ask the user to press **Sign in** (or set the token) for the connection in Get ready, Tools, Connections. Do not run `az login` yourself.
- `ado: cannot reach … CERTIFICATE`: VS Code was not opened from the board with the CA bundle; tell the user.
