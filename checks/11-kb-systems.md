# 检查 11：让 agent 学一个 system（server、OS、服务、端口）

**前提**：Smars 版 **2.0.33** 或更新。照片编号：`11-<步>`。

你做三件事：贴一段 prompt，回答它的问题，拍报告。它自己做检查、只读查询、写记录和报告。

挑一个 DEV、IST 已经有 SQL Server 连接，并且某个已经学过的 domain 在用的 system。**不要把学出来的文件传到这个仓库。**

## 1. 升级

1. 升到 2.0.33。gate 的文件变了，升级后要再接受一次 guardrail 文件。
2. 运行 `harness --version`，要看到 2.0.33。

## 2. 新开一个 chat，贴这一段

把 `<CODE>` 换成 system 的代号（有两处），别的不用改：

```text
Learn the system <CODE> into the knowledge base: in a task of kind kb, with the skill generic-kb-system-learn, from its first step to the write-back. I confirm, approve and answer when you ask.

This is the first real system learned with this skill, so I also need a report for the people who make the harness. The report changes nothing in how you do the task.

Before you open the task, run `harness --version` and `harness kb check`, and keep what they say for the report. An error that is there before this task is not yours to repair.

Do the task as the skill says. Three points went wrong in trials, so keep to them:
- The call line of a server read is the one `harness connections find` prints, with `-W` added and nothing else: no `-l`, no `-h`.
- Ask me nothing about the system before the reads. After them ask once, in one message, for each of DEV, IST, QAT and PROD: what you could not read of the server's name, operating system, services and ports, and how a person gets in. A server you may not enter still gets its record from what I say.
- When a step does not work as the skill says, go on as well as the skill allows and note it for the report; do not hide it.

When your files pass their checks, and before you ask me for the write-back, write `REPORT.md` in the task folder (not in DEV/) with the edit tool, not with a shell command. Keep it short, in English, with these parts (about 60 lines; do not trim it to a number):

1. Start: the version; the errors and warnings of `harness kb check`; how many domains name a system that is not registered.
2. Reads: one line for each server you tried. Did it answer? Is `machine` the same name as the host of the connection, a short form of it, or another name? Is `instance` NULL or named? The last line of `version`, as it came.
3. Record: what `harness kb system <CODE> --path <systems>` gives under `servers`, `what` and `who_may_get_in`, every line.
4. Said and not known: what only I could say, and what nobody knew.
5. Trouble: every command that was refused, held for an approval or failed, with the first sentence of the answer; every step you did twice, left out or did in another order. Only what an answer in this chat shows.
6. The form: every fact you met that has no field in `system.json`, and every field nobody could fill.

The report leaves this computer, so it holds no real name. Write SYS1 for the system, SRV-DEV, SRV-IST and so on for the servers, HOST-DEV and so on for the hosts, conn-dev-1 and so on for the connections, DOM1 for a domain, DB1 for a database, REPO1 for a repository, in the sentences too, and the same invented name each time. Keep the environments, the kinds of services, the ports, the operating systems and the versions. Do not write down which invented name stands for which real one. Then search `REPORT.md` for each real name of `system.json`, of the connections and of the domains, and correct until none is left.

Part 7 comes when the write-back is in the main branch of the knowledge base on this computer. When the write-back made a branch, tell me its name and where the report is, and stop: I will say when it is merged and pulled. Then add part 7 to the end of `REPORT.md`, with the edit tool: the errors of `harness kb check` now, and the output of `harness kb domain` for one domain you changed, whole, with the same invented names. Then stop.
```

中间它会停下来找你：

| 它停在 | 你做什么 |
| --- | --- |
| 需求和计划写好 | 看一眼计划：连接认对没有，有没有别的 system 的连接。标了 doubtful（存疑）的连接，告诉它是不是这个 system 的，不说它就不记。然后确认、批准。它要你在看板上把连接打开给它（This task，Open to the agent）时，照做 |
| 读完 server，一条消息问你 | 一次答完四个环境：server 名、OS、服务和端口、人怎么进去。**只说方式，不说账号和密码**。不知道的就说不知道 |
| 要写回知识库 | 看 diff，再批准。这时 `REPORT.md` 已经写好 |
| 说写回到了一个分支 | 合并这个分支（pull request）。然后在这台电脑的知识库文件夹里运行下面两条，再告诉它：`The branch is merged and pulled. Go on.` 它补上报告的最后一节 |

```powershell
git switch main
git pull
```

两条都要：写回之后，这台电脑上的知识库停在新分支上，只 `git pull` 拿不到合并后的内容。主分支不叫 `main` 的，换成它的名字。

写回之后看板上可能多一张 `test-...` 任务的卡片，不用理它。

看到这些就叫停：它在 QAT 或 PROD 上跑查询；记录里出现账号、密码、token；它去查 job 开没开、上次什么时候跑。

## 3. 拍报告

1. 报告的最后一节（第 7 节）也写好之后，在编辑器里打开任务文件夹里的 `REPORT.md`。先扫一眼有没有漏换的真实名字，再拍。**照片 11-3**（一到两张）。
2. 打开写好的 `system.json`，**回一句最重要的话**：你觉得**缺什么、多什么**（比如 linked server、每台上有哪些库、SQL Agent 在哪个实例）。格式是第 0 版，等你这句来定。

## 4. 再开一个新 chat，看 agent 会不会自己用

先确认第 2 步的写回已经合并，并且这台电脑上的知识库已经回到主分支、更新过了。

1. 贴这一句，换成真实的 domain 和存储过程，照你平时的叫法写：

```text
In the domain <DOMAIN>: on which server and which port does <PROCEDURE> run in IST, and which step of which pipeline brings a change of it there?
```

2. 等它答完，再贴这一段：

```text
For that answer, list every command you ran and every file you opened or searched, in order, one line each, none left out. Replace every real name: SYS1 for a system, SRV-IST for a server, conn-ist-1 for a connection, DOM1 for a domain, PROC1 for the procedure, PIPE1 for a pipeline, REPO1 for a repository. Then stop.
```

3. **照片 11-4**：它列出来的清单。**记一句**：答对了，还是哪里不对。

这一步要用新 chat：第 2 步的 chat 已经知道答案了。
