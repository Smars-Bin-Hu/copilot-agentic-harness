---
name: ado-release-triage
description: 'Find the root cause of a failed Azure DevOps classic release with the ado program: which step failed and what it ran, what its log says that the log of the last good release does not, what changed since then (commits, steps, variables), then the cause in the code, the data, a permission or the pipeline, each claim with its evidence, or a plain "not found" with what is missing. Use when the user asks why a release or a stage failed, what broke a deployment, or for the RCA of a release. Read only: it deploys and changes nothing. Keywords: release failed, stage failed, deployment failed, root cause, RCA, why did the release fail, what changed, release log.'
type: workflow
specificTo: generic
---

# The root cause of a failed release

Find the connection first: `harness connections find <words>` (system and environment). If two fit, ask the user which; never guess. **Do not use `az rest`, `az pipelines` or `az devops`**: use `ado`.

Everything here reads Azure DevOps; the only files it writes are logs and notes in the task folder. Do not deploy, rerun or change anything on the way; when the fix needs one of these, say it and let the user decide.

## When to Use This Skill

- "Why did release 52 fail in IST?", "what broke the deployment last night?", an `rca` task about a release.
- Not a build or a YAML pipeline run: skill `ado-pipeline-triage`. Not "where is the release now?": skill `ado-release`.

## Step-by-Step Workflows

1. **Find the release and the stage** (a stage is what `--env` names). With a release number: `ado release <release>` shows the stages and their state. Without one: `ado release-defs --name <part>`, then `ado releases <definition> --top 10`. Two failed ones fit what the user said: ask which.
2. **Read what failed.** `ado release-why <release> --env <stage> --out .workspace/sandbox/tasks/<task>/RUNS/ADO` (leave `--out` out when there is no task). It gives:
   - the attempts. Several with different messages or logs are several events: start with the **first in time**, a later one often only meets what the first left behind. Read its log: `ado release-log <release> --env <stage> --task "<step>" --attempt 1 --lines A-B`;
   - the step as this release has it: its number, its inputs, so the script or file it ran;
   - its log made short. `+` marks a line the log of the last good release (the last before this one in which the same stage succeeded) does not have: read these first, then the lines around them. `~` marks a line that is in both logs with **other numbers** (a row count that is 0 now, another status code), that comes far more often now, or whose number stands out among the many lines like it: read these next. Lines that differ only in numbers are folded into one, so a number in a folded line is not shown: `--grep` the line when a number could matter. The task's own error ("exit code 1") is seldom the cause.
   - "over the limit" lines were not shown to you: read them (`--lines`, `--grep`, or the file that `--out` wrote) before you name a cause.
   - what the step does, what it deploys and whether it may run again, when the pipeline was learned: `harness kb cicd <definition> --step "<step>"`.
3. **Say in one sentence what happened**, in the log's own words, with the line number. This is the symptom, not yet the cause.
4. **Ask why now.** `ado release-diff <release> --env <stage>`: what differs from the last release in which the stage succeeded: artifact versions with their commits, the steps with their inputs and settings, the job's agent pool, variables (names only). A difference is a suspect, not a cause: it must explain the sentence of step 3 word for word (the object, the account, the value it names). No difference explains it: the cause is outside what is compared; go on with step 5 all the same.
5. **Prove it.** Take the suspect that explains the symptom and look at the thing itself:

   | Kind of cause | What proves it | Where |
   | --- | --- | --- |
   | Code | the line that fails, and the commit that changed it or what it depends on | the target repository: `git show <commit>`, the file the step ran |
   | Data | the row or value the log names, and that the code and the steps did not change; best, the row itself | the log; a read-only query, if `harness connections find` has the database of this environment |
   | Permission or environment | the refusal in the log: which account, refused what, on which object. That nothing differs in `release-diff` fits, but proves nothing: who took the right away, and when, is known only on the server | the log; what the server says |
   | Pipeline configuration | the input, step or variable that differs, old and new | `release-diff`. (`ado release-steps` shows the definition as it is **today**; the release has its own copy, which `release-why` and `release-diff` read, and its `#N` can be another step there) |
   | Trouble that passes by itself (a lock, a timeout, a machine) | the log names it, and a later attempt or release passed with nothing changed | `release-why`, `ado release-history <definition> --stage <stage>` |

   The knowledge base knows the tables, jobs and earlier failures: search it for the object the log names.
6. **Answer** in this form, short:
   - **Cause:** one or two sentences: what, and why now and not last time. Only what step 5 proved. Not proved: write **Likely cause** and the one check that would prove it, or **Cause not found** (below).
   - **Evidence:** each claim with where it stands: release, step, log line; commit; file and line. Mark what you infer as inferred.
   - **What to do:** the fix, and whether the stage can simply be run again: a step that wrote something before it failed may not be safe to run twice. Say "can be run again" only with a reason from the log or the script; else say that you cannot tell.
   In a task, record the reads as evidence (skill `generic-evidence-run`).

## When the cause is not there

Saying "not found" is a good answer; a guess written as a cause is a wrong one. Stop and say it when:

- the log only says that something else failed (a remote job, another program, another log file). Name that thing and where its log is: it is the next place to look, and the user may be the one who can open it;
- two causes explain the symptom equally well. Give both, and the one check that tells them apart;
- nothing new in the log, nothing different in `release-diff`, and the server is out of your reach.

Write what is known, what is missing, and who or what can give it.

## Gotchas

- `release-diff` compares what Azure DevOps knows. "The same" there does not mean nothing changed: not the data, a server, a permission, a value inside a variable group, a step inside a task group, or a script that the step takes from a share.
- Words like "error" or "failed" in a log prove nothing by themselves: a good log has them too.
- A stage that never succeeded has nothing to compare with; `release-why` then shows the log near its end and near the mark of the failure. Read more of it.
- `release-diff ... --with <release>` compares with a release you name, for example when the last good one is months old.
- The failed task may be a victim: a step before it that "succeeded" with a warning can have left out what it needs. Look at its log too when the failed step misses something an earlier one should have made.
