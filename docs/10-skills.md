# 10. The skills: which one is for what

A skill is a short instruction file that the agent loads when it fits the job. This repository ships 30 of them: 19 in `.github/skills/`, which Copilot lists in every chat, and the 11 that only build the knowledge base in `.harness/skills/`, which the harness names to the agent in a knowledge base task. This page sorts them by who uses them and what for. Section 6 is about the skills of your company.

Three things to know first:

- **Most of the time you type nothing.** Say what you want, and the agent opens the right skill itself.
- **You can type `/name`** in the Chat window for the skills in `.github/skills/`. The others are not under `/`: the agent opens them with `harness skill show <name>`.
- **Two skills start only when you type them** (section 3). They cost a lot or change the way a task runs.

## Showing a skill on the board

A skill appears on the board (the knowledge base window, the task page) when its frontmatter says so. No change to the board is needed, so a company skill works the same way. Since 1.9.7 there is no list of every skill: people ask Help in their own words, and the agent picks the skill.

```yaml
board-opens: chat          # chat, task or reply. Without it the skill is not on the board
board-place: all           # ask, kb, task, all; several with commas
board-kind: design         # with task: the kind of the task
board-cost: high           # the window marks it costly
board-label: 'Short name'
board-group: kb            # harness, kb or task: the part of the window. Without it: task
board-order: 3             # the place in its part, small first. Without it: last
board-step: toolkit        # start, toolkit, domains, learn or keep: a heading in the knowledge base part
```

`harness skill check` checks these values. A click shows the whole message first, also for a skill only you may start.

## 1. Start here (once, and when you upgrade)

You type these. They are lessons and setup.

| Skill | What it is for |
|---|---|
| `/harness-help` | Answers any question about using the harness from its docs, release notes and source (the board's Help). Read only |
| `/harness-reinstall` | After you got a new copy of the harness: carries your tasks, reports, runtime state, overrides and knowledge base over from the old copy, then runs `doctor` |

## 2. Daily work: the ones you will meet most

The agent loads these from what you say. You rarely type them.

| Skill | What it is for | You say something like |
|---|---|---|
| `harness-my-task` | Opens a task, goes on with one, switches, or raises its tier. **Every job that produces or changes files starts here** | "Fix the null check in the load job" |
| `generic-grill-me` | When the request is vague, asks you many questions first, until no blind spot is left | "Ask me what you need before you start" |
| `generic-req-review` | Reads the files in the task's `REQ/` folder, writes `REQ.md` from them, checks it against the knowledge base, and lists what is unclear until you confirm | "Read the requirement and check it for gaps" |
| `generic-impact-analysis` | Before the plan: finds everything a change touches (who uses this table, column, job) in all target repositories and the knowledge base | "What else does this affect?" |
| `generic-code-standards` | Checks the task's code against every rule of your company's code standards and fixes what does not comply; runs by itself before a promote | "Check the code style" |
| `generic-build-company-standards` | Writes a rule of your company's standards from what you say: a convention, or a mistake an agent made that must be checked from now on. Also reviews the rules for repeats and contradictions. It works in a knowledge base task; you approve the words | "Add this to our standards", "clean up the standards" |
| `generic-evidence-run` | Gets a fact from DEV, IST or another environment by running the command itself: a read runs, a write or a procedure waits for you. The output is saved whole in the task as numbered evidence (`E1`, `E2`) and cited where the fact is used | "Check the row count in DEV" |
| `generic-test-guide` | In a test task (after a promote, the development task puts its card; you press Start): writes `TEST-GUIDE.md` for IST (a few cases; what it left out is under "Not tested"), runs the cases itself and records the results; hands you only the cases it cannot run | "Test it", "skip the regression case", "here are the IST results" |
| `harness-who-does-it` | Before a larger piece of work, decides who does it: the agent itself, read-only readers (mapper) for a lot of reading, workers for plan steps, or a new task it proposes and you start with a button. Readers and workers need the Parallel subagents switch | "This needs a lot of reading" (the agent decides; you set the switch) |
| `harness-task-fork` | Starts the next task from a finished one (RCA to development or fix, development to test, defects to fix). The old conclusions are copied, the old state is not | "The RCA is done, now develop it" |
| `generic-capture-knowledge` | After a task: drafts what a future agent would get wrong as knowledge base entries or skill gotchas. It only drafts; you approve | "Write down what we learned" |

## 3. You type these (start only on your word)

| Skill | What it is for | Why only you |
|---|---|---|
| `/harness-agent-performance-review` | Says why the agent of one task spent its time and Credits where it did, how much was waste and whose (your words, the harness, the model, the environment, Copilot, the knowledge), critiques the prompts that caused waste and suggests changes. Also the button on a task's report page | It reads only the prompts the code picked; the dialog says about how much. Pick the model; high thinking is set |
| `/harness-autorun` | Autorun (beta): a scheduler and a worker do `TODO.md` step by step without you watching, checked at checkpoints; questions are asked once, at the end | It changes how a task runs; only you may switch it on |

## 4. The knowledge base: build it, keep it true

The agent uses these in `kb` tasks, one step at a time, and asks you first. A beginner does not pick between them: the wizard does.

| Skill | What it is for |
|---|---|
| `harness-rookie-new-knowledgebase` | **The wizard.** For someone who knows nothing about knowledge bases: `kb status` says where you are, each step is explained in plain words and done with the right skill below |

**Build it, in this order:**

| Step | Skill | What it does |
|---|---|---|
| 1 | `generic-kb-toolkit-design` | Looks at your repositories and designs the extractors that let `kb map` read your own code; writes `TOOLKIT-DESIGN.md` for you to approve |
| 2 | `generic-kb-toolkit-build` | Builds the approved toolkit (the agent runs it when the design is approved) |
| 3 | `generic-kb-toolkit-audit` | Measures how right the map is (recall and precision) before anything is learned from it |
| 4 | `generic-kb-domains` | Maps the repositories and proposes how to cut them into domains; you confirm once |
| 5 | `generic-kb-learn-plan` | Plans the learning of one domain from zero: the objects, their batches, a `TODO.md` |
| 6 | `generic-kb-learn-batch` | Learns the next batch: a card per object from its code |
| 7 | `generic-kb-learn-synthesize` | The last steps: `architecture.md`, entry points, gaps; then the whole domain is written back |

**Keep it true, or move it:**

| Skill | What it does |
|---|---|
| `generic-kb-refresh` | The code changed: fixes only the lines of the cards that the diff touches |
| `generic-kb-migrate` | Moves a domain built before the harness standard into the standard form |
| `generic-kb-translate` | Translates the knowledge base from Simplified Chinese to English, with one glossary |

## 5. Build your own workflow or skill

| Skill | What it is for |
|---|---|
| `generic-workflow-design` | You do the same routine every time ("every new pipeline we do these steps"). It turns 2-3 finished examples into `WORKFLOW-DESIGN.md` for you to approve. It builds nothing |
| `generic-workflow-build` | Builds the approved design into skills and scripts, with tests (the agent runs it after you approve the design) |
| `generic-build-new-skill` | Makes a new skill from the template, checks and tests it; or repairs the form of an old one. **Every new skill is made with this one** |
| `harness-admin` | Extends or debugs the harness itself (hooks, policies, engine). Works only in admin mode, which you switch on in the terminal with `harness admin on` |

## 6. Your own skills

**Where a skill lies says who keeps it. When the agent is told of it depends on the task.** Nothing is copied: each skill is read where it lies.

| Whose | Where | When the agent is told |
|---|---|---|
| The harness | `.github/skills/` | Every chat (Copilot lists them) |
| The harness, for one kind of task | `.harness/skills/` | When the kind of the task fits |
| Your company, for every domain | `<knowledge base>/company/skills/<prefix>-<name>/` | When the task fits its attributes |
| One business domain | `<knowledge base>/domains/<domain>/skills/domain-<domain>-<name>/` | When the task has that domain |
| A tool pack | `<pack>/skills/<pack>-<name>/` | When the task first reaches that system |
| A target repository | its own `.github/skills/` | When the task picked that repository. Name only: your company has not taken it in |

`<prefix>` is one word your company sets once: see [03 Configure](03-configure.md#skills).

### Attributes: say which task a skill is for

Four keys in the first lines of `SKILL.md`. Write only those that are true:

```yaml
task-kind: dev, fix          # a kind of task: qa, rca, design, dev, fix, test, kb ...
task-domain: orders          # a domain of the knowledge base
task-system: sqlserver       # the name of a tool pack
task-repo: shop_dw           # a registered target repository
```

Two keys mean "and". Two values of one key mean "or". The place gives one key by itself: a skill in `domains/orders/skills/` has `task-domain: orders` without writing it.

**Give a company skill at least one key.** A skill with no key is general: its name goes into every task, and the line of names holds 12. With many general skills the rest are only a count. `harness skill check` names a key whose value this copy does not know.

### What the agent sees

- The first time a skill fits the task: its name, when to use it, and how to open it.
- On every prompt after that: one line with the names, 12 at most, then a count.
- A worker gets the list when it starts.
- A chat with no task gets nothing.

`harness skill list --task <task>` shows which skills fit a task. `harness skill show <name>` prints one.

### The Skills tab

The Knowledge base window has a **Skills** tab: every skill by the place it lies in. Hold the pointer on one to see who keeps it and which task it is for. **Pin** the ones you use: the `/ Skill` menu of a chat then lists only those. A pin changes the menu, not what the agent is told. A skill of a domain or of a repository is in the menu only once you pin it. One in a repository that your company has not taken in starts with a line that says so, and the task's rules still win over it: taking it in is your choice, not a condition to use it.

### Take in a skill from outside

You found a good skill in a repository or on the web. Do not drop it into a folder as it is: it may repeat or contradict what you have.

1. On the Skills tab press **Take in a skill**, and pick a file, a folder, or a repository's skill. A `kb` task opens. The harness reads the original and cuts it into numbered paragraphs.
2. The agent gives each paragraph one of five places: knowledge, already there, an addition to a skill you have, against a skill you have, or new. It writes the drafts in your form, inside the task.
3. Where two sentences contradict, you see both and choose. A draft with no key needs your **Allow**.
4. You approve the promote. Only then is the skill in the knowledge base.

The original is never changed. When it changes later, the tab marks the skill `source changed`.

### Make one

Use `generic-build-new-skill`. The rules for the form: [skills.instructions.md](../.github/instructions/skills.instructions.md). Why it is built this way, and what it measured: [05 Design](05-design.md#skills-where-it-lies-says-who-keeps-it-the-task-says-when-it-shows).

## Which skill for which question

| You want to... | Use |
|---|---|
| Set up for the first time | Double-click `Start Harness`, follow the setup wizard |
| Learn the harness | ask Help on the board, or `/harness-help <question>` |
| Get a piece of work done | Just say it. `harness-my-task` opens the task |
| See the board or the cost of a task | the board in the browser: the task's report page and its Agent Performance Review |
| Work through a long checklist unattended | `/harness-autorun` |
| Turn the harness into a knowledge-aware one | `harness-rookie-new-knowledgebase` |
| Standardise a routine your team repeats | `generic-workflow-design` |
| Add a skill for your company or a domain | `generic-build-new-skill` |
| Use a skill you found elsewhere | **Take in a skill** on the Skills tab |
| Upgrade the harness and keep your work | `/harness-reinstall` |

The command side of the same things is in [04 Reference](04-reference.md). Why skills are small and loaded on demand: [05 Design](05-design.md).
