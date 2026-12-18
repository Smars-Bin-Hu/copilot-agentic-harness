---
name: ado-ticket-note
description: 'Write the note for people on an Azure DevOps work item when a task reaches a milestone (plan approved, promote done, test recorded, RCA or design delivered), with ado note. Use only when a Stop line or the message that wakes you names a note and gives the command, or when the user asks for a note. Keywords: ticket note, work item note, plan note, development recap, testing note, result note, update the ticket.'
type: unit
specificTo: generic
---

# Notes on a work item with `ado note`

Use this only when a Stop line or a wake-up message gives you a command like `ado note 123 --note plan-r1 --task job1`, or the user asks for a note. Never post a note on your own: the person opened the linked items so that you write these, nothing else.

## Step-by-Step Workflows

1. Run the command as given. Without `--text-file` it only prints a draft in English, with the facts filled in from the task. The parts only you can write are marked `<!-- write: ... -->`.
2. Replace each mark with your own words. Write for the people who read the ticket, not for yourself:
   - English, short, plain. The whole note stays about 12 lines. Results of the work, not how you worked. No tool output, no paths of your own notes.
   - Do not change the facts the draft gives (files, runs, verdicts). If one looks wrong, say so to the user instead of rewording it.
3. Save the text to the file the draft names and run the same command with `--text-file <file>`. The note is sent as a new comment, or it replaces the comment this note sent before (a test run again, a second delivery). Nothing is sent while a mark is left in the text.
4. Say in one line that the note is on the ticket. Do not repeat its text.

## Rules

- One note per line of reminder. If the draft says it edits a comment, that is right: do not post a second one.
- A note names no secret, no password and no personal data.
- If the command is refused (a write waits for the person, or the linked item is not open), do not try another way: say so once and go on.
- Stuck or waiting for someone: no note.
