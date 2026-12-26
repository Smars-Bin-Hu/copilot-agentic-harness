# 检查 12：知识库学习这一波（system、pipeline、domain）

**前提**：Smars 版 **2.0.35** 或更新。照片编号：`12-<步>`。

你贴一段 prompt，agent 先盘点知识库里有什么、缺什么，问你一次，然后把活拆成卡片放到看板上。**每张卡片是一个单独的任务，你点 Start 才开始。** 顺序是先 system，再 pipeline，最后 domain。

**学出来的文件和 `WAVE.md` 里都是真实名字，不要传到这个仓库。**

## 1. 升级

1. 升到 2.0.35。gate 的文件在 2.0.34 变过：看板问你时，再接受一次 guardrail 文件。
2. 运行 `harness --version`，要看到 2.0.35。
3. 看一眼知识库里有没有 `company/instructions/knowledgebase.instructions.md`。没有就跳过。有的话，harness 用的是你们这一份，把下面这一条加到它的 "Writing it" 里：

```text
- Each fact has one place: a server or a connection in `systems/`, a pipeline and the server of each stage in `cicd/` (skill `ado-release-learn`). A `domain.yaml` holds only the code of each system it uses, under `systems:`; never write a server or a pipeline into a domain.
```

## 2. 新开一个 chat，贴这一段

整段照贴，不用改：

```text
Plan the next wave of our knowledge base and put its work on the board as cards. In this chat you learn nothing and change nothing in the knowledge base: each card is a task of its own, and I start it.

1. Open a task of kind qa named `kb-wave`. Do not ask me which task or kind.

2. See what is there, with these commands and nothing else. No call to a server or to Azure DevOps.
   - `harness --version` and `harness kb check`
   - `harness kb system`, then `harness kb system <code>` for each system
   - `harness kb cicd`, then `harness kb cicd <pipeline>` for each pipeline
   - `harness kb domain`, then `harness kb domain <domain>` for each domain
   - `harness kb status`
   - `harness connections`
   - one search for `system-` in the files `domains/*/domain.yaml` of the knowledge base (`harness target list` gives its folder): an open question with such an id is a system a domain uses and nobody learned

3. Ask me once, in one message, what the wave should hold. Show me what you found in four short lists, and what you would add to each:
   - systems: learned; and named by a domain, an open question or a connection but not learned
   - release pipelines: learned; and which of their stages have no server
   - domains: learned; begun; and which name no system
   - errors of `harness kb check`
   Then ask which systems, release pipelines and domains my team works with that are on none of the lists. Guess none.

4. After my answer write `WAVE.md` in the task folder: one table, one line per card, in the order of the groups below, with the columns group, card, about, state (`waiting`, `card on the board`, `written back`).

5. Put the cards on the board with `harness task propose <name> --kind kb --text "<text>" --session-id <session id>`. The text is the one below with the real name filled in, nothing added.

   Group 1, systems. First the learned ones, card `system-<code>-complete`:
   "Bring the learned system <CODE> up to date in the knowledge base, with the skill generic-kb-system-learn, its part 'Change a learned system'. Read no server. Ask me once, in one message, for every environment: is there a second server, coming or on its way out, and which one is in use; which other address do people dial for the same server and the same port; which other names do people only say or write; and which domains use the system, each as source, processing or target. You never change a connection: when I name an address that people dial, tell me which connection it belongs to, and I add it there myself. Change only what my answer changes. When it changes nothing, say so and stop."
   Then the new ones, card `system-<code>-learn`:
   "Learn the system <CODE> into the knowledge base, with the skill generic-kb-system-learn."

   Group 2, release pipelines, only when every card of group 1 is written back or dropped. The learned ones, card `pipeline-<name>-refresh`:
   "Refresh the learned release pipeline <PIPELINE> in the knowledge base, with the skill ado-release-learn. Each stage needs its server. When the definition has not changed since it was learned, do only its part 'A learned pipeline without servers'."
   Then the new ones, card `pipeline-<name>-learn`:
   "Learn the release pipeline <PIPELINE> into the knowledge base, with the skill ado-release-learn."

   Group 3, domains, after group 2. Only a domain that is new or not learned to its end, never one that is learned: what it lacks about systems comes with group 1. Card `learn-<domain>`:
   "Learn the domain <DOMAIN> into the knowledge base, from the learn plan to one write-back. Start with the skill generic-kb-learn-plan."
   When `harness kb status` says that a step before the domains is open (the toolkit, the audit), its card comes first: "Do the next step of the knowledge base that `harness kb status` names, with the skill it names."

   Five cards can wait at one time. Put up the first five of the group, tell me their names in one line each, and stop. Say that I start one card at a time, and the next one when the write-back of the one before is in the main branch of the knowledge base on this computer: two cards may change the same file.

6. When I say "next": run `harness kb system`, `harness kb cicd` and `harness kb domain` again, set the states in `WAVE.md` from what they show and from what I say, and put up the next cards. When no card is left, say so and deliver this task.
```

它会停下来问你一次：这一波还要加哪些 system、pipeline、domain。一次说完，不想做的也在这里划掉。**照片 12-2**：它列的四张清单。

## 3. 一张一张做卡片

在看板上点一张卡片的 Start，做完再开下一张。**不要同时开两张**：两张可能改同一个文件，合并时会冲突。

| 它停在 | 你做什么 |
| --- | --- |
| 问你一次 | 一次答完四个环境。不知道的就说不知道。**只说人怎么进去，不说账号和密码** |
| 需求和计划写好 | 看一眼，确认，批准 |
| 要写回知识库 | 看 diff，再批准 |
| 说推到了一个分支 | 合并这个分支（pull request），然后在这台电脑的知识库文件夹里运行下面这条 |

```powershell
git pull
```

`git pull` 之前，知识库应该已经回到主分支。不在主分支的话，先切回去，并告诉我一声。

几件事：

- **已经学过的 system**：它会问有没有第二台 server、哪台在用，还有同一台 server 平时拨的另一个地址。这种地址**要你自己加**：它告诉你是哪个连接，你在看板的 Settings → Connections 里填 "Other addresses of this server"。如果是团队的连接，就改知识库里 `company/tools/connections.json` 的 `other_hosts`。
- **pipeline**：它会给每个 stage 写上部署到哪台 server。从变量里认不出来的会问你。**名叫 IST 的 stage 不一定部署到现在在用的 IST server**，看计划时留意这一点。
- 写回之后看板上可能多一张 `test-...` 卡片，点 Dismiss。

每合并一张，回到第 2 步的 chat，说一声 `next: <卡片名> is written back.`。第一组全部写回以后，它才放 pipeline 的卡片；pipeline 做完再放 domain 的。

看到这些就叫停：它在 QAT 或 PROD 上跑查询；记录里出现账号、密码、token。

## 4. pipeline 做完后，验收一次

不用等 domain 学完。新开一个 chat，贴这一句，换成真实的 domain 和存储过程。上次就是这一问，它把 stage 答错了：

```text
In the domain <DOMAIN>: on which server and which port does <PROCEDURE> run in IST, and which stage and step of which pipeline brings a change of it there?
```

**照片 12-4**：它的回答，再加一条命令的输出：

```powershell
harness kb domain <DOMAIN>
```

**记一句**：server 和 stage 答对了没有。

中途哪张卡片走不下去、哪一步要你多做一次，随手拍一张就行。
