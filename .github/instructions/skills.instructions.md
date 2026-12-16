---
description: 'Guidelines for creating high-quality Agent Skills for GitHub Copilot'
applyTo: '.github/skills/**/SKILL.md,.harness/skills/**/SKILL.md'
---

# Progressive Loading Architecture

| Level | What Loads | When |
| --- | --- | --- |
| 1. Discovery | `name` and `description` only | Always (lightweight metadata) |
| 2. Instructions | Full `SKILL.md` body | When request matches description |
| 3. Resources | Scripts, examples, docs | Only when Copilot needs them |


# Skill name prefixes

The folder name of a skill and its `name` field must be the same, and use one of the prefixes below. Only third-party skills have no prefix: they keep their own names.

- `harness-<name>`: a skill of the harness itself. Maintained upstream. Two kinds:
  - The semantic side of a module: the name matches `.harness/engine/modules/<module>/`, with underscores in the module name written as hyphens.
  - A flow for using the harness itself: it matches no module, and the name says what it does (`harness-help`).
- `generic-<skill-name>`: a general skill for any domain. Maintained upstream.
- `domain-<domain name>-<skill-name>`: a skill for one business domain. Maintained by the team; upstream makes none.
- `<skill_prefix>-<skill-name>`: a skill the company writes for every domain (a way of working, or a system it works with). Maintained by the team. The word is `skill_prefix` in `user.override.json` (lowercase letters and digits); when it is empty, there are no such skills.
- `<pack>-<skill-name>`: the SOP of one tool pack. It keeps the pack's own name, with no company prefix. Maintained with the pack.

# Where a skill lives

A skill is read where it is kept. Nothing of the company or of a pack is copied into `.github/skills/` (`harness company sync` and `reinstall` copy no skill; a copy an older version made is moved to a backup folder when it is provably the same as its source). One reader, `core/skillcatalog.py`, reads every place. `harness skill list` shows each skill with its place.

| Place | Kept by | Copilot lists it | Key the place gives |
| --- | --- | --- | --- |
| `.github/skills/` | the harness | yes, in every chat | none |
| `.harness/skills/` | the harness | no | none: the skill writes its own |
| `<knowledge base>/company/skills/` | the company | no | none |
| `<knowledge base>/domains/<domain>/skills/` | the domain's team | no | `task-domain: <domain>` |
| `<pack folder>/skills/` of an active tool pack | the pack | no | `task-system: <pack>` |
| `.github/skills/` of a registered target repository | that repository | no | `task-repo: <repo>` |

A skill in a target repository is not taken in: the company has not accepted it. A task is told its name only, never its text, and how to open it (`harness skill show <name>`); `harness skill show <name>` marks it as outside text. To take one in, use `harness skill intake` in a `kb` task.

A skill says when it is used with four keys in its first lines: `task-kind` (a kind of `harness task new`), `task-domain` (a domain of the knowledge base), `task-system` (the name of a tool pack), `task-repo` (a registered target repository, not the knowledge base). Each takes one value or several with commas. Different keys are "and", the values of one key are "or". The skill is told to a task that fits. A skill with no key at all, place included, is general: every task is told its name. Only the harness's own skills and a skill the company approved as general are general.

Copilot does not see a skill outside `.github/skills/`, so it costs no context in other chats. The harness tells the task instead: the names on every prompt, and the first time a skill fits, when it is used, with its path if the file is inside the harness folder, else with the command `harness skill show <name>`. Skills that fit by an attribute come before general ones. To use one, run `harness skill show <name>` (or read its `SKILL.md`) and follow it, within the task's limits. A board button that starts one sends where its file is. A skill a person must be able to type (`/name`), or that any task may need, stays in `.github/skills/`.

`skill check` refuses (errors): a skill with a `task-*` key in `.github/skills/`; a skill in `.harness/skills/` with none; a `task-kind` that is no kind; the same name in two taken-in places; a skill or a `skills/` folder that is a link leaving its place. A `task-domain`, `task-system` or `task-repo` this copy does not know is a warning (the skill fits no task until it exists). What it finds in a target repository is only a warning. A place with more than 1000 skill folders is read up to 1000; `skill check` and `skill list` say how many were not read.


# Who starts a skill

Every skill says in its first lines who starts it. Pick one of three, by what the skill costs and what it touches:

- **auto**: the agent starts it when the situation fits. For a skill that is cheap and reads, or writes only a draft in the task folder, and that the user would want every time. Make the `description` match the situation (`Use when ...`, in the words a user says).
- **offer**: the agent may start it, but first asks the user in one or two lines (what it will do, roughly what it costs) and goes on only after a yes. A skill that is asked for by name is not asked about again; a task started from a card whose first message names the skill counts as asked. For a skill that takes real time or tokens, or spreads work. Say so in the first step of the skill.
- A skill the agent starts but a person has no reason to type (a build step after an approval, for example) is auto and has `user-invocable: false`: it stays out of the slash menu. Nothing may be reachable only through a typed `/skill`.
- **user-only**: `disable-model-invocation: true`. The agent cannot start it, but when the situation fits it tells the user that the command exists (`you can type /name`). For a skill that spends money, hands over rights, or runs unattended.

A skill never goes beyond the task it serves: it writes in the task folder only, and it does not change a target repository or the knowledge base, or switch on what only the user may switch on. Where a skill ends and a step needs the user (an approval, a copy into place), it says so and stops.

# Unit type vs workflow orchestration type

- Unit type: the skill does one well-defined unit of work, with a fixed input and output. It is usually one step of a workflow, or a tool that is used often.

- Workflow orchestration type: the skill arranges the steps of a complex task flow.

- Directory Structure Example
# Skill Files Structure
```
.agents/skills/my-skill/
├── SKILL.md              # Required: Main instructions
├── LICENSE.txt           # Recommended: License terms (Apache 2.0 typical)
├── scripts/              # Optional: Executable automation
│   ├── helper.py         # Python script
│   └── helper.ps1        # PowerShell script
├── references/           # Optional: Documentation loaded into context
│   ├── api_reference.md
│   ├── workflow-setup.md     # Detailed workflow (>5 steps)
│   └── workflow-deployment.md
├── assets/               # Optional: Static files used AS-IS in output
│   ├── baseline.png      # Reference image for comparison
│   └── report-template.html
└── templates/            # Optional: Starter code the AI agent modifies
    ├── scaffold.py       # Code scaffold the AI agent customizes
    └── config.template   # Config template the AI agent fills in
```
