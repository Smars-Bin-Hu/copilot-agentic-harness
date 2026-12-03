# gate-history：gate 扣住或拒绝了什么

一屏列出最近 7 天里 harness 的 gate 扣住（等批准、等确认）或拒绝的调用，**按命令的样子归成一种一行**：次数、原因、最后一次时间、编号。只读本机的 hook 日志，不改 harness 的任何东西，不写文件，不往外发数据。**一屏就是一张照片**，拍下来发回；我们靠它决定 gate 哪里该放宽、哪里该说清楚。

## 第一次（下载一个文件）

在 PowerShell 里运行，把 `gate-history.cmd` 下载到桌面：

```powershell
Invoke-WebRequest -Proxy http://127.0.0.1:9000 -OutFile "$env:USERPROFILE\Desktop\gate-history.cmd" https://raw.githubusercontent.com/Smars-Bin-Hu/copilot-agentic-harness/pc-tests/gate-history/gate-history.cmd
```

## 每次

双击桌面上的 **gate-history.cmd**，看完按任意键关窗口。

- 第一次它会问 harness 文件夹（里面有 `.harness` 的那个），记住以后就不再问。要换文件夹：删掉 `%USERPROFILE%\gate-history\folder.txt`。
- 每次启动它先从这里拿最新的脚本（拿不到就用上次的），所以以后改了脚本你不用做任何事。

## 怎么读

```
gate 扣住或拒绝的调用  11-26 ~ 12-03（7 天）：6 次，5 种
#1  harness as … -- sqlcmd -S … -C -d … -Q …                        2  写·等批准   12-03 10:26
#2  sqlcmd -S … -U … -d … -Q … -o … 2>&1                            1  写·等批准   12-03 10:32
#4  env                                                             1  秘密文件    12-03 09:56
看一种：gate-history <编号>，例如 gate-history 1
```

- 第一行：日期范围、一共几次、几种。
- 每一行是一种：编号、命令的样子、次数、原因、最后一次的时间（本机时间）。次数多的在前。
- **命令的样子**：程序名、子命令和选项名留下，值（引号里的文字、路径、数字、SQL、地址）都换成 `…`；前面的 `cd …;` 和变量赋值（`$e = …;`、`X=…;`）去掉，只留被拦的那一段。所以同一种调用换了表名、换了路径，还是同一行。
- **原因**：`写·等批准`（写到外部系统，要你在看板上批准）、`网络`、`认不出`（gate 不认识这个命令或子命令）、`连接没对上`（`harness as` 没指明服务器）、`秘密文件`、`守护文件`、`git`、`删除`、`安装`、`任务外`、`拒绝`（危险命令，直接不让跑）等。没见过的原因照日志里的原名显示。
- 最后一行可能有“还有 n 种没列出”（只列 15 种）和“跳过 n 行坏记录”（日志里读不懂的行）。

## 看一种

在 PowerShell 里，把 `3` 换成屏上的编号：

```powershell
& "$env:USERPROFILE\Desktop\gate-history.cmd" 3
```

会列出这一种的原样命令（最新的在前，最多 5 条不同的，太长的截到 300 字）、涉及哪些任务各几次、拦的原话第一句、第一次和最后一次的时间。编号对同样的日志和选项是固定的，所以先拍主屏、再看编号不会对错。

还能加：`--days 30`（看 30 天）、`--top 20`（列 20 种），例如 `& "$env:USERPROFILE\Desktop\gate-history.cmd" --days 30`。看一种时 `--days` 要和主屏一样，编号才对得上。

## 什么时候拍

1. 用了一两天以后，拍一张主屏。
2. 次数最多的两三种，各看一次编号，拍一张。

照片里要看得清每一行的命令样子和原因。字是方框、行断成两行，也拍下来发我（那是窗口或字体的问题，我来改）。

## 不用了

删掉桌面上的 `gate-history.cmd` 和 `%USERPROFILE%\gate-history\`。
