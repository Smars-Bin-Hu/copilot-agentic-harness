# 检查 8：让 agent 手工学一条 release pipeline（知识库学 pipeline 的第 0 步）

**前提**：Smars 版（2.0.0 或更新），`ado` 包能读（`ado release-defs` 列得出东西），framework 仓库在这台电脑上。全程只读，不会创建、修改或部署任何东西。照片编号：`8-<步>`。

这不是验功能，是试"一张 pipeline 的卡片长什么样才有用"。照片里不需要真实名字，拍不拍卡片正文由你定；第 4 步的几个数和你的评语才是要带回来的。

## 1. 挑一条 pipeline

1. 运行 `ado release-defs`，挑一条你常用、步骤里调了 framework 仓库脚本的 classic release definition，记下它的 id。

## 2. 让 agent 学

1. 开一个新任务（模型用 Fusion），把下面这段贴进去，`<ID>` 换成那个 id：

```text
Learn one release pipeline and write a card about it. Read only: do not create, change or deploy anything.

The pipeline: classic release definition <ID>.

1. Read it: `ado release-def <ID> --inputs`. Then, as far as it names them: each variable group (`ado vargroup <id>`, names only, never --values), the build pipeline behind each artifact (`ado pipeline <id> --yaml`), and one recent release (`ado releases <ID> --top 3`, then `ado release <id>`) to see how long each step takes and whether it fails.
2. For every step that runs a script from a repository, open that script in the repository and follow it one level down (the SQL or the program it calls).
3. Write `pipeline-card.md` in the task folder:
   - Top: what this pipeline deploys, from which repository and build, what starts it, the stages in order with who approves each.
   - One block per stage, one row per step, in order: its number and name; what it does; what it needs (variables, the artifact, a result of an earlier step, a connection, something on the agent); what it changes (which server, database, objects); what a failure of it means and whether it can simply be run again; why it stands at this place.
   - The task groups and variable groups it uses, and what each is for.
   - "If you add a new database object": which step must change, or why none.
4. Mark every statement with where it comes from: `read` (name the step `#N`, or the script and its lines), `inferred` (say from what), or `unknown`. Never guess: an `unknown` goes into a last section "Ask a person", as a question a colleague can answer in one line.
5. Never write the value of a variable. Names only.

When the card is written, stop. Say how many steps are `read`, `inferred` and `unknown`.
```

2. 等它停下。**照片 8-2**：它最后那句话（`read` / `inferred` / `unknown` 三个数）。
3. 中途有命令被拦下等批准：**记一句**是哪条命令（只读命令不该被拦）。

## 3. 考它

在同一个 chat 里，先说一句 `Answer from the card only. Run no command.`，再逐个问：

1. What does this pipeline deploy, from which repository, through which stages?
2. What is step N of stage X for, and can it be run again after a failure?（N 和 X 换成你熟的一步）
3. I add a new database object: does this pipeline change, and at which step?
4. Which task groups and variable groups does it use, and who else is affected when one of them changes?

每个问题**记一句**：答对了 / 答错了 / 它说不知道。

## 4. 带回来

1. 卡片的段落标题（只要标题）。
2. 第 2 步的三个数，第 3 步的四句评语。
3. 卡片里你觉得缺的、多余的，各一两句。
4. 任务报告里的 credits 和用时。**照片 8-4**。
