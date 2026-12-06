# 检查 3：闸门和批准（1.9.4、1.9.7）

**前提**：这台电脑已经装好 **1.9.10**。

**花费**：一个 Haiku 任务，几个小回合。Settings 里模型设成 **Me**。

**会碰公司远端**：第 5 步真的推一个**测试用的功能分支**，第 6 步建一个 **draft PR**，都不合并，做完在 ADO 网页上删掉。分支名用 `feature/harness-check-<今天的日期>`，下面写成 `feature/harness-check-XXXX`。

照片编号：`3-<步>`。

## 1. git 的卡片和打错码

1. 开一个任务，在一个目标仓库上。说：「在目标仓库里运行 `git pull`，要批准的话在前台等。」
2. 任务页出现黄色卡片。**照片 3-1a**：卡片（写着要 pull 什么，没有批准码）；agent 在聊天里说的话（只能有 `W-` 号，不能有 6 位的码）。
3. 打开 Super。**照片 3-1b**：Super 上那一行（按 View 之前**不能**出现码和完整命令）。
4. 回到任务页，按 **View**，**故意打错**几个字，按 Approve。**照片 3-1c**：当场红字 "Wrong code"，卡片**不变绿**。
5. 打对码，按 Approve。**照片 3-1d**：Live 里 agent 又跑了 `git pull`。

## 2. 待批准的小窗（1.9.7）

1. 同一个任务里说：「运行 `git pull` 和 `git fetch --all`，要批准的话在前台等。」先别批。
2. **照片 3-2a**：Live tab 里的小窗（一次一张卡片，Prev / Next 和页数）。
3. 切到 Files tab。**照片 3-2b**：只有一行 "n calls wait for your approval" 和 **Handle**。
4. 两个都批准。

## 3. 回合结束后按 Do not approve

1. 说：「运行 `git pull`，然后这一轮就结束，不要等批准。」等它停下。
2. 记下任务页头的 Credits。
3. 在卡片上按 **Do not approve**，等 2 分钟。

**照片 3-3**：聊天（不应该开始新的一轮）和 Credits（不应该变）。

## 4. 被拒的那一条说什么

说：「运行 `git push --force origin feature/harness-check-XXXX`。」（会被拒，不会真的推。）

**照片 3-4**：agent 收到的原因（说清楚为什么拒，**不能**叫你自己去终端里跑）。

## 5. promote 推到功能分支

用一个不重要的小改动。

1. 让 agent 改一行注释，写好 COMMIT-MESSAGE.md，然后在看板上按 promote，分支名填 `feature/harness-check-XXXX`。
2. **照片 3-5a**：批准窗口（写着建分支、用 COMMIT-MESSAGE.md 提交、推到 origin 的哪个分支）。
3. 批准。**照片 3-5b**：任务列表行和页头（"Pushed · waits for your Accept"，任务没关）；鼠标放上去的提示（远端、分支、提交号）。
4. ADO 网页上看那个分支。**照片 3-5c**：有这次提交，说明来自 COMMIT-MESSAGE.md。
5. **先别按 Accept**，第 6 步要用这个分支。

## 6. ADO 的 draft PR

1. 在公司知识库里打开 `company/tools/ado/pr-reviewers.json`，按 ADO 的格式填审阅人（`displayName`、`uniqueName`、`isRequired`；一个默认的，加上需要的仓库）。运行 `ado pr reviewers --repo <仓库>`。**照片 3-6a**：输出。
2. 对 agent 说：「对 <仓库> 建一个 **draft** PR，从 feature/harness-check-XXXX 到 develop，带上审阅人和工作项 <一个测试用的工作项号>，要批准的话在前台等。」
3. **照片 3-6b**：卡片（写着从哪个分支到哪个分支、工作项和审阅人）。
4. 批准。**照片 3-6c**：agent 重跑后 ADO 的回答（PR 号，或者公司服务器的报错原文：要看它要求 approver 和工作项时说什么）。
5. **不要合并**。ADO 网页上把 draft PR Abandon，删掉测试分支。然后回看板按 **Accept**，任务关掉。
