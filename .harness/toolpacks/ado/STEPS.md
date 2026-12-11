# ado: the steps of a classic release (smars-beta, 0.6.0-smars.1)

On the line `smars-beta` only: kept apart from `README.md`, which `main` has too. Code in `lib/ado_steps.py` (not in `bin/`: every file there is a program on the agent's PATH); `bin/ado` loads it, and without the file has no step commands. Tests: `.harness/tests/test_ado_steps.py`. Skill: `ado-release-edit`.

```
ado step-add (--def D | --release ID | --taskgroup G) [--stage S] [--job J] (--after STEP | --before STEP | --first | --last) (--like STEP | --task NAME[@MAJOR]) [--name N] [--input K=V ...] [--disabled] [--check]
ado step-set (--def D | --release ID | --taskgroup G) [--stage S] [--job J] --step STEP [--input K=V ...] [--name N] [--enable | --disable] [--check]
```

| Option | What changes | Written with |
| --- | --- | --- |
| `--def` | a release definition: every release created after it | Definitions - Update (`PUT release/definitions`) |
| `--release` | one release: only a stage not deployed yet (`notStarted`, `scheduled`) | Releases - Update Release (`PUT release/releases/{id}`, the stage's `deployPhasesSnapshot`) |
| `--taskgroup` | a task group: every pipeline that uses it; the output names the release definitions that do | Taskgroups - Update (`PUT distributedtask/taskgroups/{id}`) |

- A step is its name (any case) or `#N`, the Nth step of the job. Two steps with one name: `#N`. A name that is a step inside a task group the job uses is refused with the `--taskgroup` to use.
- `--like` copies a step of the same job (or the one step of that name in another stage), with its task, version and inputs; `--input` changes the inputs it has, nothing else. `--task` takes the task definition by name (`GET _apis/distributedtask/tasks` of the organization), the newest of its major version, with its inputs' default values.
- The whole object is read, one step changes in memory, and the whole is written back. A definition and a task group go back with the revision they were read with: a change made by someone else in between is refused by Azure DevOps. A release has no revision: the last write wins (as with `release-set`).
- Who uses a task group: the release definitions listed with `$expand=environments` (up to 1000). When the list comes without steps, or may be cut, the output says so and never says "none".
- The gate holds both as writes. A line that ends in `--check` is a read: it says what would change and writes nothing. The gate reads the line without its quotes, so `ado` refuses any value that holds the word `--check`.
- The held card: the title says what changes where (`Add a step to IST of release definition orders-release`), the note how far it reaches, the facts each option (`def`, `release`, `taskgroup`, `stage`, `job`, `step`, `after`, `before`, `like`, `task`, `name`, `input`, `switch`).
- Not done: delete (turn a step off), moving a step, stages, jobs, triggers, approvers; YAML pipelines; build pipelines that use a task group are not listed. Checked against a stand-in server only; the first real run should be a `--check`, then a change on a definition made for trying.
