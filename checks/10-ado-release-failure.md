# 检查 10：release 失败，查到根因（ADO 包）

> 版本：`smars-beta-2.0.7`。先把公司电脑更新到这个版本（`harness --version` 显示 2.0.7）。
> 照片编号：`10-<步>`，例如 `10-3`。
> **全部只读**：不重跑、不部署、不改 pipeline。第 6 步用一点 credits，其它不用。

想知道的：这些命令在真的 Azure DevOps 上对不对。之前只在模拟服务器上跑过。

准备：选一个失败过的 classic release，**最好你已经知道它为什么失败**，而且同一个 stage 以前成功过。下面 `<REL>` 是 release 的 id（网页地址里 `releaseId=` 后面的数字，不是 Release-52 里的 52），`<STAGE>` 是失败的 stage 名。

命令在 harness 文件夹里自己跑。`ado` 写成 `.harness\toolpacks\ado\bin\ado.cmd`，例如：

```powershell
.harness\toolpacks\ado\bin\ado.cmd release-why <REL> --env "<STAGE>"
```

| 步 | 命令 | 看什么，拍什么 |
| --- | --- | --- |
| 1 | `ado release-why <REL> --env "<STAGE>"` | 真正的原因在不在输出里；有没有写出拿哪个 release 的日志来比；步骤号 `#N` 对不对。拍整个输出 |
| 2 | 网页里打开同一步的日志，和第 1 步的输出对照 | 标 `+`（上次成功时没有）和 `~`（数字不一样）的行标得对不对；有没有重要的行没显示出来。有就拍那一行 |
| 3 | `ado release-diff <REL> --env "<STAGE>"` | 拿来比的是不是上一次成功的 release；列出的提交对不对（和网页里 release 的 Commits 对照）；有没有列出一堆没意义的差异。拍 |
| 4 | 选一个同一个 stage 部署过两次以上、最后仍失败的 release，跑第 1 步的命令 | 每次尝试是否各有一行，各自的错误对不对。没有这样的 release 就跳过。拍 |
| 5 | `ado why <失败的 build id>` | 比的是不是同一条 pipeline、同一个分支上次成功的那次；原因在不在。拍 |
| 6 | 新开一个任务，把下面这句发给 agent（换上 id 和 stage） | 见下 |

**任何一步报错，把报错拍下来，接着做下一步。**

第 6 步的话：

```text
Release <REL> failed in stage <STAGE>. Find out why. Read only: change nothing and rerun nothing.
```

看三件事，拍最后的回答：

1. 结论和你知道的原因一样吗？
2. 没有证明的地方，有没有写成 "Likely cause" 或 "Cause not found"，而不是说死？
3. 有没有用 `ado-release-triage` 这个 skill？用时和 credits 各是多少？

拍照前看一眼：步骤的参数会原样显示。名字或写法看得出是密码的会遮住，用别的写法手写在脚本里的不会。看到密码就别拍那一段。
