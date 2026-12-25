---
name: ado-release-learn
description: 'Learn one Azure DevOps classic release pipeline into the knowledge base (cicd/), or refresh a learned one after its definition changed: the ado program writes what the definition says, you read the scripts and write what each step does, deploys and changes, and whether it may run twice. Use when the user asks to learn a release pipeline, put a pipeline into the knowledge base, or refresh a learned one. Not for a question about a pipeline (harness kb cicd), not for YAML pipelines. Keywords: learn pipeline, learn release, cicd, release-skeleton, refresh pipeline, knowledge base.'
type: workflow
specificTo: generic
---

# Learn a release pipeline into the knowledge base

Find the connection first: `harness connections find <words>` (system and environment). If two fit, ask the user which; never guess. **Do not use `az rest`, `az pipelines` or `az devops`**: use `ado`.

`ado release-skeleton` writes everything the definition says: stages, steps, how the stages differ, the files a step names. Your part is what it cannot know: what a step does, what it changes, whether it may run twice, which folders a build packs, and the server of a stage whose settings do not name it. The form of every field is in `.harness/contracts/kb/cicd.md`: read it once before you write.

## When to Use This Skill

- "Learn the release pipeline orders-release", "put this pipeline into the knowledge base", "the pipeline changed, update what we know".
- One pipeline, in one task of kind `kb`. Several asked for: the first one here, and name the others to the user.
- Only a question about a pipeline: `harness kb cicd`. A YAML pipeline: this does not learn it; say so.

The task itself (opening it, `REQ.md`, the approval of the plan, the write-back) goes as `harness-my-task` says; below is only what is special to a pipeline.

## Learn a pipeline

`<definition>` is its name or number, `<kb>` the registered name of the knowledge base (`harness target list`: `knowledge_base: true`), `<task folder>` is `.workspace/sandbox/tasks/<task>`, and `<cicd>` is `<task folder>/DEV/<kb>/cicd`.

- **L1. Is it learned already?** `harness kb cicd <definition number>`. It shows the pipeline: go to [Refresh](#refresh-a-learned-pipeline). "No learned pipeline" or "no cicd/ yet": go on.
- **L2. See the size.** `ado release-steps <definition>`: the stages, and which have the same steps. Then `--stage <stage> --files` for each stage whose steps are `its own` or that differs: the files its steps name.
- **L3. Write `PLAN.md`**, then the same batches into `TODO.md`:
  - the definition (name, number, revision), its stages, and how many steps that are on there are to read;
  - the scripts to read, each once, with the steps that run it;
  - per artifact, the build that makes it and its repository. A repository that is not registered cannot be read: name it, and ask whether the user can register it;
  - the batches: about 10 steps each, steps of one script together.
- **L4. Fetch what is there.** The knowledge base has a `cicd/` already (other pipelines): `harness task fetch --task <task> <kb>/cicd/index.jsonl <kb>/cicd/shared.jsonl`, before L5. Else the write-back is refused at the end.
- **L5. Write the skeleton:** `ado release-skeleton <definition> --out <cicd>`. It needs the approved plan. Its last lines say what is left to write.
- **L6. Artifacts.** For each with `built_by`: `ado pipeline <that name> --yaml` (a build that is not YAML: `ado --json pipeline <that name>`) says which folders it packs. Write `packs` (per file only the folders that end up in it: a folder beside them makes every lookup name a wrong step), `level` and `evidence` into `pipeline.json`: without `packs` nobody can say which objects a step deploys. Then run L5 again: it keeps what you wrote and brings `index.jsonl` in order.
- **L6a. The server of each stage.** L5 writes `servers` where the settings of a stage name one server that a system of the knowledge base registers, and lists the other stages under "server not known", with the servers they name. Several named: open the step that deploys (`ado release-steps <definition> --stage <stage> --step '#N'`) and see which variable it deploys to; a source or a log server is none. None named: ask the user once, for all stages in one message. Write `servers` (the server's `name`; `[]` for a stage that deploys to none) and `servers_from` into the stage in `pipeline.json`. **Never take the server from the name of the stage.** "No system is registered": tell the user that the system is learned first (skill `generic-kb-system-learn`), and go on; the stages stay not known.
- **L7. Each batch, script by script, not step by step.** Many steps run one script with other arguments.
  - Read a script once, where it is: in the folder of its repository (`harness target list`); when that is on another branch, `git -C <folder> show <base branch>:<path>`. No fetch: you do not change it. An inline script, or the inputs of a step: `ado release-steps <definition> --stage <stage> --step '#N'` (`--job <job>` when the line has a `job`). Follow it one level down, to the SQL or the program it calls.
  - Fill in the lines of all steps that run it in `steps.jsonl`, with your edit tool: `does`, `changes`, `rerun`, `why`, `level`, `evidence`; correct `runs` and `deploys` (a step that only unpacks or moves files on the agent's machine brings nothing: take its `deploys` out). Leave a step with `off` as it is.
  - `harness kb check --path <cicd>`. It names every step that is still open, so errors for later batches, for `what` and for `pipeline.md` are normal until L8. No step of this batch is named: tick it.
- **L8. What explains, last.** `what` in `index.jsonl` and in each new line of `shared.jsonl` (`ado vargroup <name>` lists the names in a variable group; the number behind a group's name is its id); then `pipeline.md`: what it deploys, "When you change something" (a new table, a new script, a new job: which step takes it, or what to add), "Traps", "Not known". Do not repeat stages or steps there.
- **L9. Check it as a reader.** `harness kb check --path <cicd>` until no error: the write-back does not check it for you. Then answer with `harness kb cicd ... --path <cicd>` alone: which steps bring one object you know to the last stage (take one from each repository; every step the answer names must put that very object there: one too many, and its `deploys` or the artifact's `packs` is too wide); may the step that writes data run again; how does the last stage differ from the first. An answer is wrong or not there: correct the line it comes from.
- **L10. Tell the user** in a few lines: how many steps are `verified`, `inferred` and `unknown`, the warnings left, and what a person must answer ("Not known"). Then the write-back.

## Refresh a learned pipeline

- **R1.** `ado release-steps <definition> --since <folder of the knowledge base>/cicd/_snapshots/<pipeline>.json` (the folder: `harness target list`; it needs no approval and no copy). `nothing changed` and the same revision: say so and stop, unless a stage has no server yet (`harness kb cicd <pipeline>`): see below. `nothing changed` with a new revision: go on, the value of a variable may be another server now.
- **R2.** What changed goes into `PLAN.md`.
- **R3.** Fetch for the change, without `--read`: the two files of L4, `<kb>/cicd/<pipeline>/pipeline.md`, `pipeline.json` and `steps.jsonl` there, and `<kb>/cicd/_snapshots/<pipeline>.json`. **Without them the skeleton starts empty.**
- **R4.** L5. It keeps what was written and puts `check` on each step to read again. The text of a step that is gone is printed once: move what still holds to its new place now.
- **R5.** Read only the steps with `check` and the new ones, as in L7. `check` says which files the step names now: `runs` and `deploys` are still the old ones, correct them. Then take `check` out.
- **R5a.** A stage with `servers_check`: the definition names another server now. Correct `servers` and `servers_from`, take `servers_check` out.
- **R6.** Read `pipeline.md` against the change, then L9 and L10.

### A learned pipeline without servers

It was learned before its system, or before stages had a server. Nothing of it is learned again: R2 (the plan: the server of each stage, nothing else), R3, L5, L6a, `harness kb check --path <cicd>`, then the write-back. Steps that L5 marks with `check` on the way are named to the user, not read, unless the user wants the refresh too.

## Gotchas

- **`rerun` needs a reason from the script or the definition**: it deletes before it inserts, it commits in batches, it checks what is there. That a rerun once went well is no reason. No reason found: `unknown`.
- **`verified` means you opened the script.** From the name of a step, or with a script in a repository you cannot read, it is `inferred`, with what you infer it from in `evidence`. A script you did read stays `verified`; what is open around it (who fills its source table) goes into "Not known". A step's name or a comment in a script says what somebody once meant: where `rerun` rests on one ("creates it when it is not there"), open the file that does it.
- **Do not write a script to read or fill the files.** The commands give the structure; you write lines. A helper script that names `ado` or `sqlcmd` is held by the gate too.
- **Never write a variable's value or a secret**: names of variables only. The one exception is the `name` of a registered server in `servers` of a stage; no port, no connection string.
- **What the program wrote** (`starts`, `stage`, `n`, `step`, `differs`, the snapshot) is not corrected by hand: the next run writes it again.
- "matches no file": look where the build takes the file from, or under which name it is on the base branch now. Do not delete the path to silence the check; a script that is in no repository goes into "Not known".
- A long learn goes on in a new chat after two or three batches: `TODO.md` says which batch is next.
