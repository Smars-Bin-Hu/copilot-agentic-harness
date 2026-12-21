# Recording the results

The results file is written by a script, not by you: a run always goes at the end of the file, the verdict is worked out from your rows, and the status files agree. One row per case of that environment's `### Cases`: `<case>::<evidence>::PASS|FAIL|NEEDS MORE`. The evidence is the quote or the number from the saved output. A case with no evidence is NEEDS MORE, never PASS (the script refuses a PASS row without evidence). Do not add a case while you judge: only the user adds one.

**What you ran yourself:**

```
harness task test record --env <ENV> --steps-file TEST/steps-<ENV>.md --run-by agent \
  --row "<case>::<evidence>::PASS" --row "..." --follow-up "<one line: what comes next>"
```

A case of `Run by: you` that the user has not run yet is a NEEDS MORE row, evidence `waits for the user`.

**What the user brings back:**

0. **Look in `INBOX/<environment>/` first.** The user may have given the results with the task: the newest folder there holds `given.txt` (the output: use it as `--given-file`, in place of step 1's file), `ran.txt` (the commands: `--ran-file`) and `image-N.png` (the screenshots: one `--evidence` each). They are the user's own words; do not change them. The folder is read only for you.
1. **Save what the user gave back, as they gave it**, in one file: `TEST/given.txt` (write over the last one). Paste it whole: no shortening, no reformatting, no correcting. A file they gave by path stays where it is; write its path in `given.txt`.
   A run stands on three supports: **the commands that were run, the words the user gave, and the pictures**. Collect all three before you record:
   - The commands: write what the user ran, as they ran it, in `TEST/ran.txt` (write over the last one). If they ran none, say so in the file.
   - The pictures: a screenshot the user pasted into the chat is a file on disk. Its path is in the list of attachments the chat gives you, not in the task folder. Do not describe it and move on: pass its path with `--evidence` (below). Say in a few words what it shows.
   - A support that is missing is asked for once. The script does not refuse a run without it, but it says so, and you tell the user.
2. **Judge the cases they ran**, one row each, as above; keep your own rows of the cases you ran.
3. **Run the script:**

   ```
   harness task test record --env <environment> --given-file TEST/given.txt \
     --row "<case>::<evidence>::PASS" --row "<case>::<evidence>::FAIL" \
     --run-by "<who ran it, when, as the user said>" --follow-up "<one line: what comes next>" \
     --ran-file TEST/ran.txt --evidence "<path of a picture>::<what it shows>" --evidence "<path of another>::<what it shows>"
   ```

   Each `--evidence` file (png, jpg, gif, webp) is copied to `TEST/evidence/<environment>/run<N>-<k>.<type>` and shown in the run; the copy is the evidence, because the place the chat keeps a pasted picture can be cleaned away. A path that has a space in it needs quotes.

   It adds `## Run N` at the end of `TEST/results-<environment>.md` (a retest is a new run in the same file), works out the verdict of the environment from your rows (any FAIL: FAIL; else any NEEDS MORE: NEEDS MORE; else PASS), puts the commands, the user's words and the pictures in as they were given, updates `TEST/summary.md` and one line of `LOG.md`, takes the handoff mark of that environment away, and marks the defects of that environment `[fixed]` when it passed. Read what it prints: `verdict`, `warnings` (an earlier environment that has not passed; a defect marked by hand) and `next`.
4. **Do what `next` says.** The rest is yours, because it is judgement in words:
   - **PASS and an environment is left**: update `TASK.md` and `TODO.md`, then run the next environment's cases.
   - **PASS and none is left**: update `TASK.md` and `TODO.md`, then deliver ([how a task ends](../../harness-my-task/SKILL.md)): `harness task deliver --summary "<what passed, where to look>"`, and stop. The user accepts it; you never ask whether to close it. A section `## Optional: …` the user did not run does not hold it: say so in the summary. Offer `generic-capture-knowledge` when the runs taught something about an environment.
   - **FAIL**: add each defect to `TEST/defects.md` from [the template](../templates/defects.md): `## D<n> [open] <environment>: <title>`, always `[open]`, with the case, the evidence and a guess at the cause marked as a guess. Run `harness task defects sync`. Then put the fix task's card exactly as `next` gives it, with `--from` and the defects named in `--text`, ask nothing, and stop. When `next` says a fix card still waits, put no second card. Do not start another environment. The retest is in this task, after the fix is written back.
   - **NEEDS MORE**: get what is missing yourself when a read gives it, and record again. What only the user can give: list exactly what and how (a command, a query), and `harness task handoff tests --env <environment>`.
   - Add the reason to `LOG.md` in your own line (the script wrote the conclusion). Update `TASK.md` (doing now, next step) and `TODO.md` (tick what is done) so they agree with `TEST/summary.md`.

Do not write `TEST/results-*.md` or `TEST/summary.md` by hand, and do not set `[open]` or `[fixed]` yourself. If you must ask the user something before you can judge, run `harness task handoff clear` first, so the board stops saying it waits for their results; the script clears it too.
