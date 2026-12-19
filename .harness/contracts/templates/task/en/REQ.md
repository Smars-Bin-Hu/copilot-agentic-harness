# REQ: {name}

> The requirement. The agent writes it from the conversation with the user. It counts only after the user has read it. When the requirement changes, change this file and add a line at the end.
> The user's own documents (BRD, emails, screenshots) go in `REQ/`. The agent reads them and never changes them.

- **User confirmed**: <not yet / confirmed yyyy-mm-dd>

## What to do

<One or two paragraphs. What the user meant, with nothing of your own added>

## What not to do

<What is ruled out. Write "none" if there is nothing>

## Done when

### Shown by the task files

- [T1] <checked by the reviewer in the task files; write "none" if nothing>

### Shown by a run in an environment before the promote

- [R1] <ENV>: <what is run there and what the result must show; the result is saved in RUNS/<ENV>/; write "none" if nothing>

### Shown after the promote

- [A1] <checked in the environments after deployment (generic-test-guide); the reviewer does not judge it; write "none" if nothing>

## Source

<Which files in `REQ/`, or "conversation">

## Not clear yet

<Questions for the user. Delete each one once it is answered. Write "none" if there is nothing>

## Changes

<yyyy-mm-dd: what changed, and why. Write "none" if there is nothing>
