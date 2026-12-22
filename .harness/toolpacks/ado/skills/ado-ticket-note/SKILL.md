---
name: ado-ticket-note
description: 'Write the note for people on an Azure DevOps work item when a task reaches a milestone (plan approved, promote done, test recorded, RCA or design delivered), with ado note. Use only when a Stop line or the message that wakes you names a note and gives the command, or when the user asks for a note. Keywords: ticket note, work item note, plan note, development recap, testing note, result note, update the ticket.'
type: unit
specificTo: generic
---

# Notes on a work item with `ado note`

Use this only when a Stop line or a wake-up message gives you a command like `ado note 123 --note plan-r1 --task job1`, or the user asks for a note. Never post a note on your own. A ticket linked to the task is open to you for these notes; any other change to it (a state, a field, another comment) only when the user asks.

## Step-by-Step Workflows

1. Run the command as given. Without `--text-file` it only prints a draft in English, with the facts filled in from the task. The parts only you can write are marked `<!-- write: ... -->`.
2. Replace each mark with your own words. Write for the people who read the ticket, not for yourself:
   - English, plain, in short bullets of one line each. The whole note stays about 12 lines. None of the harness's own words: no evidence ids (`E1`), no `R1` or `T1`, no round, checkpoint, gate, promote or independent check. Results of the work, not how you worked. No tool output, no paths of your own notes.
   - Do not change the facts the draft gives (files, runs, verdicts). If one looks wrong, do not send: tell the user what looks wrong.
3. Save your text to the path the draft's last lines name (`OUT/ado/<id>/<note>.draft.md` of the task folder) and run the command printed there, the same one with `--text-file <that file>`. The note is sent as a new comment, or it replaces the comment this note sent before (a test run again, a second delivery). A mark left in the text stops it with `not sent: ... still has a mark`: write that part and run again.
4. Say in one line that the note is on the ticket. Do not repeat its text.

## Rules

- One note for each line of the reminder, each with its own command. If the draft says it edits a comment, that is right: do not post a second one.
- A note names no secret, no password and no personal data.
- If the command is refused (a write waits for the person, or the linked item is not open), do not try another way: say so once and go on.
- If it fails for another reason (`ado: ... 401`, cannot reach the server, `harness task facts` failed), do not retry in a loop: tell the user the line it printed.
- Stuck or waiting for someone: no note.
