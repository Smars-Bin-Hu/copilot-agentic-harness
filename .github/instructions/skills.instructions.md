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
  It lives in the knowledge base, not here: `<knowledge base>/domains/<domain>/skills/<skill>/SKILL.md`, same form. Copilot does not see it, so it is not in the `/` menu and costs no context in other domains. The harness shows it instead: once a task names its domains (`harness task set-domain`), every prompt lists their skills; `harness skill list --domain <d>` says when each is used. To use one, read its `SKILL.md` and follow it, within the task's limits.


- A `harness-` or `generic-` skill that only one kind of task uses (building the knowledge base) lives in `.harness/skills/<skill>/SKILL.md`, same form, with `task-kind: <kind>` in its first lines (a kind of `harness task new`; several with commas). Copilot does not see it, so it costs no context in other chats and is not in the `/` menu. The harness shows it instead: a task of that kind gets the names on every prompt and from `task new`; `harness skill list` says when each is used; a board button that starts one sends where its file is. To use one, read its `SKILL.md` and follow it. `skill check` refuses a skill with `task-kind` in `.github/skills/`, one without it in `.harness/skills/`, and a name in both. A skill a person must be able to type (`/name`), or that any task may need, stays in `.github/skills/`.

- `<skill_prefix>-<skill-name>`: a skill the company writes for every domain (a system it works with, such as the ticket tracker or a server). Maintained by the team. The word is `skill_prefix` in `user.override.json` (lowercase letters and digits); when it is empty, there are no such skills. It lives here, in `.github/skills/`, so that the prefix tells it from the ones upstream ships. `skill check` and `doctor` accept it, `reinstall` carries these skills over, and `generic-build-new-skill` uses it for a new company skill.
  A company skill has one of two forms (1.7.30). The agent reads the name to know what the skill is for:
  - `<skill_prefix>-<name>`: a company SOP that needs no tool.
  - `<skill_prefix>-<pack>-<name>`: the SOP of one tool pack. `<pack>` is the name of the pack's program (`acme-ado-workitem` for the program `ado`), so the agent finds the skills of a tool by the program it needs. `harness company sync` makes this name from the pack's `<pack>-<name>`; do not write it by hand in `.github/skills/`.
  A business domain skill stays `domain-<domain name>-<skill-name>` in the knowledge base, with no company prefix: where it lives already says whose it is.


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
