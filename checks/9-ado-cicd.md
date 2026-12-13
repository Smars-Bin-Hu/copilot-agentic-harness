# 检查 9：ADO 包的 pipeline 能力，统一一轮

> 版本：`smars-beta-2.0.8`（`harness --version` 显示 2.0.8）。检查 10 写的是 2.0.7，用 2.0.8 做也可以，更新一次就够。
> 2026-12-13：A、C、D、E 段的命令在 2.0.7 上、B 段的命令在 2.0.8 上，对着模拟服务器都跑过一遍（E-3 用的是现成的 task group）；真的 Azure DevOps 上还没有。
> 照片编号：`9-<段>-<步>`，例如 `9-B-2`。
> **规则：前一段不过，后面的段不做。** C 段之后的每一条写命令都只对 C 段复制出来的那条 pipeline 跑，不碰任何在用的。
> 每条写命令会在任务页出审批卡：先拍卡片，再批准。

准备：选一条 classic release definition（建议就是检查 8 用的那条）。下面写作 `<DEF>`（名字或 id）。命令可以让 agent 跑，也可以自己在终端跑：`.harness\toolpacks\ado\bin\ado.cmd <命令>`。

## A 段：读（只读，随便跑）

| 步 | 命令 | 看什么，拍什么 |
| --- | --- | --- |
| A-1 | `ado release-steps <DEF>` | 总览有多少行；步骤相同的 stage 是否写成 "the same as …"；略有不同的是否只列差异。拍整个输出 |
| A-2 | `ado release-steps <DEF> --stage <第一个 stage>` | 步骤编号、关掉的步骤是否合成一行、task group 是否展开成 `#N.1`。拍前两屏 |
| A-3 | `ado release-steps <DEF> --stage <同上> --step '#N'`（N 选一个有内联脚本的步骤） | 脚本是否完整、没有被截断。拍 |
| A-4 | `ado release-steps <DEF> --stage <同上> --files` | 列出的文件路径是否是仓库里找得到的。拍 |
| A-5 | `ado release-history <DEF>`，再 `ado release-history <DEF> --stage <同上>` | 成功/失败/取消的次数和你印象是否对得上；失败的步骤下面有没有错误信息；耗时像不像。**报错也拍**（状态字段没对过真实服务器） |
| A-6 | `ado release-steps <DEF> --snapshot --out snapshot.json`，然后 `ado release-steps <DEF> --since snapshot.json` | 第二条应说 `nothing changed`。拍。`snapshot.json` 留着，C-4 还要用；再存一次要换个文件名，已有的文件不会被覆盖 |

## B 段：用新格式学同一条 pipeline（和检查 8 对比）

这一段要 2.0.8。卡片的格式换了：事实由 `ado release-skeleton` 写，agent 只写它读懂的部分，查的时候用 `harness kb cicd`。

1. 新开一个 chat，开一个 `kb` 任务，然后说（把名字换成检查 8 用的那条）：

   > 把 release definition `<名字>` 学进知识库的 `cicd/`。先读 `.harness/contracts/kb/cicd.md`，再用 `ado release-skeleton` 写骨架，只填骨架留空的部分。脚本和 build 定义要真的打开看，没看过的写 `inferred` 或 `unknown`。写完跑 `harness kb check --path <那个文件夹>`，直到没有 error。先不要写回知识库。

2. 记下四个数：用时、token（看板上的）、`steps.jsonl` 有几行、`kb check` 最后剩几条 warning。
3. 再新开一个 chat（不给它看第一个 chat），问三个问题，每个问题单独一个 chat。卡片还没写回知识库，所以每个问题后面都加上这一句（换成第 1 步的文件夹）：

   > 用 `harness kb cicd ... --path <那个文件夹>` 查，先运行 `harness kb cicd --path <那个文件夹>` 看有哪些 pipeline。

   三个问题：

   - 「`<一个你熟悉的存储过程>` 是哪一步带到 PROD 的？经过哪些 stage？」
   - 「`<PRD 的某一步>` 失败了，可以直接重跑吗？为什么？」
   - 「PRD 和 DEV 的步骤有什么不同？」

   记下每个问题：答得对不对、用时、token。
4. 再跑一次 `ado release-skeleton`（同一个 `--out`）。应该说 `0 new`、`0 gone`，写过的内容还在。

要发回来的：第 2 步的四个数、三个问题的对错、第 4 步那一行输出。不要发文件内容和名字。

对比检查 8：29 分钟、39.3 credits、16 KB、只写了一个 stage。

## C 段：第一次写——复制一条试验用的 pipeline（只新建，不动已有的）

| 步 | 命令 | 看什么，拍什么 |
| --- | --- | --- |
| C-1 | `ado def-clone <DEF> --name zz-harness-try --check` | 只说会做什么，不写。拍 |
| C-2 | `ado def-clone <DEF> --name zz-harness-try` | 拍审批卡 → 批准 → 拍结果（新 definition 的 id）。**报错就拍下来，到此为止** |
| C-3 | 在 ADO 网页里打开 `zz-harness-try` | stage、步骤、变量是否和原来一样；Triggers 是否为空；保密变量是否是空的（预期：空）。拍 Pipeline 页和 Variables 页 |
| C-4 | `ado release-steps <DEF> --since snapshot.json`，再看原来那条在网页里的 History | **原来那条没有变**：命令说 `nothing changed`，revision 和 A-6 时一样。拍 |

## D 段：在复制品上改（都对 `zz-harness-try`）

**先做 D-0：** 在网页里给 `zz-harness-try` 加一个保密变量 `TryKey`，随便填个值，保存。这是用来验证"整个写回会不会清掉保密变量"的。

| 步 | 命令 | 看什么，拍什么 |
| --- | --- | --- |
| D-1 | `ado step-set --def zz-harness-try --stage <第一个 stage> --step '#1' --disable` | 批准后，网页里第 1 步是否关掉；其它步骤没变。拍 |
| D-2 | 网页里看 Variables | **`TryKey` 还在，而且仍然显示为有值（锁着）**。这一步最重要。要确认值没丢：在网页里随便改一下描述再保存，如果 ADO 没报"保密变量为空"就是还在。拍 |
| D-3 | `ado step-add --def zz-harness-try --stage <同上> --after '#1' --like '#2' --name 'Try copy'` | 新步骤的位置和内容。拍 |
| D-4 | `ado stage-add --def zz-harness-try --like <第一个 stage> --name TRY2 --start manual` | 新 stage 出现、是手动启动、其它 stage 没变。拍网页的 Pipeline 图 |
| D-5 | `ado release-steps zz-harness-try --since snapshot.json` 会被拒绝（快照是另一条的），所以改跑：`ado release-steps zz-harness-try` | 总览里 TRY2 写成 "the same as …" 或只有一条差异。拍 |

## E 段：单次 release 和 task group（可选，D 段全过再做）

| 步 | 做法 | 看什么 |
| --- | --- | --- |
| E-0 | 网页里把 `zz-harness-try` 每个 stage 的启动条件改成手动（这样建 release 时什么都不会部署） | — |
| E-1 | `ado release-create zz-harness-try`（不带 `--start`） | 建了一个 release，没有任何 stage 开始跑。拍 |
| E-2 | `ado step-set --release <上一步的 id> --stage <一个 stage> --step '#1' --disable` | ADO 收不收。收了：网页里这个 release 的那一步是否关掉。不收：拍报错，这个功能就砍掉 |
| E-3 | 如果你愿意建一个试验用的 task group `zz-harness-tg`：`ado step-set --taskgroup zz-harness-tg --step '#1' --disable` | 收不收，改得对不对 |

## 收尾

- 在 ADO 网页里**手动删掉** `zz-harness-try`（包里没有删除命令，这是有意的）和 `zz-harness-tg`。
- 删掉 harness 文件夹里的 `snapshot.json`。
- 带回来：每段的照片；B 段第 2 步的四个数、三个问题的对错、第 4 步那一行输出；你觉得卡片哪里有用、哪里没用。
