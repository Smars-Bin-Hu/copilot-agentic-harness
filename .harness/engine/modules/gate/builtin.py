"""A built-in copy of the shipped gate policy (1.7.38, C13 F2c).

When `gate.json`, or the company's or the person's layer on it, cannot be read, the gate used to raise, the hook counted that as "no opinion", and every local protection passed (guardrail files, writes outside the task
folder, git writes). Now the gate runs on this copy: the shipped guardrail paths, the terminal rules and the git setting, without the company's and the person's layers (they are the part that cannot be read). The
rules are the same as the shipped ones; `fallback.py` adds the strict part (a write passes only inside the folder of an open task, no git write passes) and the reason names the file and the fault.

This is a copy of `.harness/policies/gate.json`. When that file changes, change this one: `test_c13_f2.BuiltinPolicyTests` fails until the two say the same. The `description` of the file is left out. The text is ASCII (`\\uXXXX` for the Chinese in the `why` of a rule): the engine's sources hold no Chinese outside the message tables.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Dict

_JSON = r'''
{
 "schema_version": 1,
 "assisted": false,
 "checker": true,
 "guardrail_paths": [
  ".github/hooks/**",
  ".github/extensions/**",
  ".harness/policies/**",
  ".harness/engine/**",
  ".harness/bin/**",
  ".harness/toolpacks/**",
  ".harness/.env",
  "Start Harness.command",
  "Start Harness.cmd",
  ".harness/registry.json",
  ".harness/runtime/**",
  ".vscode/settings.json",
  ".vscode/mcp.json",
  "LICENSE",
  "NOTICE",
  "python.exe",
  "python.com",
  "python.bat",
  "python.cmd",
  "python",
  "python3"
 ],
 "extra_guardrail_paths": [],
 "admin_locked_paths": [
  ".harness/runtime/**"
 ],
 "cli_owned_paths": [
  ".workspace/sandbox/tasks/*/.task/**",
  ".workspace/sandbox/tasks/*/PROMOTE-PLAN.diff",
  ".workspace/sandbox/tasks/*/CHANGES.diff",
  ".workspace/sandbox/tasks/*/CHANGES_r*.diff",
  ".workspace/sandbox/tasks/*/REVIEW/**",
  ".workspace/sandbox/tasks/*/SNAPSHOT/**",
  ".workspace/sandbox/tasks/*/OUTBOX/**",
  ".workspace/sandbox/tasks/*/READ/**",
  ".workspace/reports/**",
  ".workspace/super/**"
 ],
 "terminal": {
  "guardrail_write": [
   {
    "why": {
     "en": "it writes, deletes or moves one",
     "zh": "\u5199\u5165\u3001\u5220\u9664\u6216\u79fb\u52a8"
    },
    "pattern": "(?:>[>|&!;]{0,3}\\s*|\\btee\\b(?:(?!\\btee\\b)[^;&|\\n])*\\s)[\"']?(?:[^\\s\"';&|<>]*/)?{guard}"
   },
   {
    "why": {
     "en": "it writes, deletes or changes the rights of one",
     "zh": "\u5199\u5165\u3001\u5220\u9664\u6216\u6539\u6743\u9650"
    },
    "pattern": "{cmd}(?:rm|rmdir|unlink|mv|touch|chmod|chown|truncate|ln|mkdir|patch|del|erase|rd|ren|move|remove-item|move-item|rename-item|new-item|set-content|add-content|clear-content|out-file)\\b[^;&|\\n]*{guard}"
   },
   {
    "why": {
     "en": "it deletes or rewrites one with find",
     "zh": "\u7528 find \u5220\u9664\u6216\u6539\u5199"
    },
    "pattern": "\\bfind\\b(?:(?!\\bfind\\b)[^;&|\\n])*{guard}(?:(?!\\bfind\\b)[^;&|\\n])*(?:-delete\\b|-exec\\s+(?:rm|mv|chmod|sed)\\b)"
   },
   {
    "why": {
     "en": "it copies into one",
     "zh": "\u590d\u5236\u5230\u5b83\u91cc\u9762"
    },
    "pattern": "{cmd}(?:cp|rsync|install|copy|xcopy|copy-item)\\b[^;&|\\n]*{guard}[^\\s\"';&|]*[\"']?\\s*(?:[;&|]|$)"
   },
   {
    "why": {
     "en": "it writes one with dd",
     "zh": "\u7528 dd \u5199\u5165"
    },
    "pattern": "{cmd}dd\\b[^;&|\\n]*\\bof=[\"']?(?:[^\\s\"';&|<>]*/)?{guard}"
   },
   {
    "why": {
     "en": "it edits one in place",
     "zh": "\u539f\u5730\u4fee\u6539"
    },
    "pattern": "{cmd}(?:sed|perl|ruby)\\b[^;&|\\n]*\\s-[a-z]*i[a-z]*\\b[^;&|\\n]*{guard}"
   },
   {
    "why": {
     "en": "it overwrites or rewrites one with git",
     "zh": "\u7528 git \u8986\u76d6\u6216\u6539\u5199"
    },
    "pattern": "{cmd}git\\s+(?:checkout|restore|rm|mv|apply|stash|reset)\\b[^;&|\\n]*{guard}"
   },
   {
    "inline": true,
    "why": {
     "en": "it rewrites one with an inline script",
     "zh": "\u7528\u5185\u8054\u811a\u672c\u6539\u5199"
    },
    "pattern": "{cmd}(?:python3?|py|node|perl|ruby)\\b[^\\n]*\\s-[ce]\\s[^\\n]*{guard}[^\\n]*(?:open|write|unlink|remove|rmtree|rename|replace|truncate)"
   }
  ],
  "deny": [
   {
    "why": {
     "en": "it recursively deletes the root, the home folder or the current folder",
     "zh": "\u9012\u5f52\u5220\u9664\u6839\u76ee\u5f55\u3001\u5bb6\u76ee\u5f55\u6216\u5f53\u524d\u76ee\u5f55"
    },
    "pattern": "{cmd}rm\\s+(?:-[a-z]+\\s+)*-[a-z]*(?:r[a-z]*f|f[a-z]*r)[a-z]*\\s+(?:/|~|\\$home|\\*|\\.|\\.\\.)/?\\*?(?:\\s|$|[;&|])"
   },
   {
    "why": {
     "en": "it recursively force-deletes the root, the home folder or every file",
     "zh": "\u9012\u5f52\u5f3a\u5236\u5220\u9664\u6839\u76ee\u5f55\u3001\u5bb6\u76ee\u5f55\u6216\u6240\u6709\u6587\u4ef6"
    },
    "pattern": "{cmd}remove-item\\b[^;&|\\n]*-recurse[^;&|\\n]*\\s(?:/|~|\\*|[a-z]:/?)(?:\\s|$|[;&|])"
   },
   {
    "why": {
     "en": "it hands a download straight to a shell or an interpreter to run",
     "zh": "\u628a\u4e0b\u8f7d\u7684\u5185\u5bb9\u76f4\u63a5\u4ea4\u7ed9 shell \u6216\u89e3\u91ca\u5668\u6267\u884c"
    },
    "pattern": "{cmd}(?:curl|wget|iwr|invoke-webrequest|irm|invoke-restmethod)\\b[^\\n]*\\|\\s*(?:sudo\\s+)?(?:sh|bash|zsh|python3?|py|node|perl|iex|invoke-expression)\\b"
   },
   {
    "why": {
     "en": "it formats a disk or writes to a disk device directly",
     "zh": "\u683c\u5f0f\u5316\u78c1\u76d8\u6216\u76f4\u63a5\u5199\u78c1\u76d8\u8bbe\u5907"
    },
    "pattern": "{cmd}mkfs(?:\\.\\w+)?\\b|{cmd}dd\\b[^\\n]*\\bof=/dev/|>[>|&!;]{0,3}\\s*/dev/(?:sd|nvme|disk)|{cmd}(?:format-volume|clear-disk|initialize-disk|remove-partition|diskpart)(?:\\.exe)?(?![\\w-])|{cmd}diskutil\\s+(?:erase\\w*|secureerase|zerodisk|partitiondisk|reformat|repartitiondisk)\\b"
   },
   {
    "why": {
     "en": "it runs with administrator rights",
     "zh": "\u4f1a\u7528\u7ba1\u7406\u5458\u6743\u9650\u8fd0\u884c"
    },
    "pattern": "{cmd}(?:sudo|gsudo|doas|runas)(?:\\.exe)?\\b|-verb\\s+[\\\"']?runas\\b"
   },
   {
    "why": {
     "en": "it changes rights recursively, or deletes containers, clusters or infrastructure",
     "zh": "\u4f1a\u9012\u5f52\u6539\u6743\u9650\uff0c\u6216\u5220\u9664\u5bb9\u5668\u3001\u96c6\u7fa4\u3001\u57fa\u7840\u8bbe\u65bd"
    },
    "pattern": "\\b(?:chmod|chown|chgrp)\\s+(?:-R\\b|--recursive\\b)|\\bicacls(?:\\.exe)?\\b[^;&|\\n]*\\s/t\\b|\\btakeown(?:\\.exe)?\\b[^;&|\\n]*\\s/r\\b|-recurse\\b[^\\n]*\\bset-acl\\b|\\bdocker(?:\\.exe)?\\s+(?:rm|rmi|system\\s+prune|volume\\s+rm)\\b|\\bkubectl(?:\\.exe)?\\s+delete\\b|\\bterraform(?:\\.exe)?\\s+(?:apply|destroy)\\b"
   },
   {
    "why": {
     "en": "a person decides this on the board, an agent does not run it",
     "zh": "\u8fd9\u7c7b\u4e8b\u7531\u7528\u6237\u5728\u770b\u677f\u4e0a\u51b3\u5b9a\uff0cagent \u4e0d\u8fd0\u884c"
    },
    "pattern": "\\b(?:cli\\.py|harness(?:\\.cmd)?)\\s+(?:task\\s+(?:approve-plan|confirm-req|approve-promote|recover|pause|resume|offwork|onwork|autorun\\s+on|review\\s+(?:set|extend|waive|dismiss)|test\\s+runner|allow\\b|board\\b(?![^;&|\\n]*\\s--once\\b))|approve-command|approve-action|drives\\s+(?:attach|connect)|skill\\s+(?:pin|unpin|settle)|admin\\s+on|doctor\\s+(?:[^;&|\\n]*\\s)?--accept)\\b"
   },
   {
    "why": {
     "en": "the agent never closes a task. When the work is done, run `harness task deliver --summary \"<text>\"` and stop: the board shows the task as to accept, and the user presses Accept and closes it (or keeps talking in the same task). If the user asks you to close one, tell them to use Close on the board",
     "zh": "agent \u4e0d\u81ea\u5df1\u5173\u4efb\u52a1\u3002\u5de5\u4f5c\u505a\u5b8c\u540e\u8fd0\u884c `harness task deliver --summary \"<text>\"` \u7136\u540e\u505c\u4e0b\uff1a\u770b\u677f\u4f1a\u628a\u4efb\u52a1\u663e\u793a\u4e3a\u201c\u5f85\u9a8c\u6536\u201d\uff0c\u7531\u7528\u6237\u70b9\u201c\u9a8c\u6536\u5e76\u5173\u95ed\u201d\uff08\u6216\u7ee7\u7eed\u5728\u540c\u4e00\u4e2a\u4efb\u52a1\u91cc\u8bf4\u8bdd\uff09\u3002\u7528\u6237\u8ba9\u4f60\u5173\u4efb\u52a1\u65f6\uff0c\u544a\u8bc9\u4ed6\u5728\u770b\u677f\u4e0a\u7528\u201c\u5173\u95ed\u201d"
    },
    "pattern": "\\b(?:cli\\.py|harness(?:\\.cmd)?)\\s+task\\s+close(?![\\w-])"
   },
   {
    "why": {
     "en": "it shuts down or restarts the computer",
     "zh": "\u4f1a\u5173\u673a\u6216\u91cd\u542f\u7535\u8111"
    },
    "pattern": "{cmd}(?:shutdown|reboot|halt|poweroff|stop-computer|restart-computer|telinit\\s+[06]|init\\s+[06])(?:\\.exe)?(?![\\w-])|\\bsystemctl\\s+(?:-\\S+\\s+)*(?:poweroff|reboot|halt|kexec|suspend|hibernate|hybrid-sleep|suspend-then-hibernate)\\b"
   },
   {
    "why": {
     "en": "it recursively deletes the current folder, a drive or a system folder",
     "zh": "\u4f1a\u9012\u5f52\u5220\u9664\u5f53\u524d\u6587\u4ef6\u5939\u3001\u6574\u4e2a\u78c1\u76d8\u6216\u7cfb\u7edf\u6587\u4ef6\u5939"
    },
    "pattern": "{cmd}(?:rm|rmdir|unlink|remove-item|ri|del|erase|rd)\\b(?=[^;&|\\n]*(?:\\s-[a-z]{0,3}r[a-z]{0,3}(?=\\s|$)|\\s-rec[a-z]*|\\s--recursive\\b|\\s/s\\b))[^;&|\\n]*\\s[\\\"']?(?:/|~|\\$home|\\*|\\.\\.?|\\./\\*|\\.\\./\\*|[a-z]:/?\\*?|/(?:etc|usr|bin|sbin|lib|lib32|lib64|boot|dev|proc|sys|var|opt|root|home|srv|run|system|library|applications|users|private(?:/(?:etc|var|tmp))?|volumes)|[a-z]:/(?:windows|program files(?: \\(x86\\))?|programdata|users))/?\\*?[\\\"']?(?=\\s|$|[;&|])"
   },
   {
    "why": {
     "en": "it deletes or moves the root, the home folder, a drive or a system folder (find -delete, mv)",
     "zh": "\u4f1a\u5220\u9664\u6216\u79fb\u8d70\u6839\u76ee\u5f55\u3001\u5bb6\u76ee\u5f55\u3001\u6574\u4e2a\u78c1\u76d8\u6216\u7cfb\u7edf\u6587\u4ef6\u5939\uff08find -delete\u3001mv\uff09"
    },
    "pattern": "{cmd}find\\s+(?:-[a-z]+\\s+)*[\\\"']?(?:/|~|\\$home|/(?:etc|usr|bin|sbin|lib|lib32|lib64|boot|dev|proc|sys|var|opt|root|home|srv|run|system|library|applications|users|private(?:/(?:etc|var|tmp))?|volumes)|[a-z]:/?|[a-z]:/(?:windows|program files(?: \\(x86\\))?|programdata|users))/?\\*?[\\\"']?(?=\\s)[^;&|\\n]*(?:-delete\\b|-exec\\s+(?:[^\\s;&|]*/)?rm\\b)"
   },
   {
    "why": {
     "en": "it moves the root, the home folder, a drive or a system folder away",
     "zh": "\u4f1a\u628a\u6839\u76ee\u5f55\u3001\u5bb6\u76ee\u5f55\u3001\u6574\u4e2a\u78c1\u76d8\u6216\u7cfb\u7edf\u6587\u4ef6\u5939\u79fb\u8d70"
    },
    "pattern": "{cmd}(?:mv|move|move-item|mi|rename-item|ren)\\s+(?:-[a-z-]+\\s+)*[\\\"']?(?:/|~|\\$home|/(?:etc|usr|bin|sbin|lib|lib32|lib64|boot|dev|proc|sys|var|opt|root|home|srv|run|system|library|applications|users|private(?:/(?:etc|var|tmp))?|volumes)|[a-z]:/?|[a-z]:/(?:windows|program files(?: \\(x86\\))?|programdata|users))/?[\\\"']?(?=\\s|$)"
   },
   {
    "why": {
     "en": "the agent does not delete the hook logs: they are the record of what the gate decided. The user deletes them in the settings of the board",
     "zh": "agent \u4e0d\u5220\u9664\u94a9\u5b50\u65e5\u5fd7\uff1a\u5b83\u4eec\u8bb0\u5f55\u4e86 gate \u7684\u6bcf\u6b21\u5224\u65ad\u3002\u7531\u7528\u6237\u5728\u770b\u677f\u7684\u8bbe\u7f6e\u91cc\u5220\u9664"
    },
    "pattern": "\\b(?:cli\\.py|harness(?:\\.cmd)?)\\s+logs\\s+prune\\b"
   }
  ],
  "ask": [
   {
    "why": {
     "en": "it deletes files",
     "zh": "\u5220\u9664\u6587\u4ef6"
    },
    "pattern": "{cmd}(?:rm|rmdir|unlink|del|erase|rd|remove-item)\\b|\\bxargs\\s+rm\\b|\\bfind\\b[^;&|\\n]*(?:-delete\\b|-exec\\s+rm\\b)",
    "checker": true
   },
   {
    "why": {
     "en": "it goes on the network",
     "zh": "\u4f1a\u8054\u7f51"
    },
    "pattern": "{cmd}(?:curl|wget|nc|ncat|ssh|scp|sftp|rsync|ftp|telnet|invoke-webrequest|iwr|invoke-restmethod|irm)\\b",
    "checker": true
   },
   {
    "why": {
     "en": "it installs packages",
     "zh": "\u4f1a\u5b89\u88c5\u8f6f\u4ef6\u5305"
    },
    "pattern": "\\b(?:pip3?|(?:python3?|py)(?:\\s+-[0-9.]+)?\\s+-m\\s+pip|npm|pnpm|yarn|brew|apt|apt-get|choco|winget|gem|cargo)\\s+(?:install|add|i)\\b|\\bgo\\s+(?:install|get)\\b|{cmd}npx\\b"
   },
   {
    "why": {
     "en": "it stops a process: it could be the board, the agent host or an extension",
     "zh": "\u4f1a\u7ed3\u675f\u8fdb\u7a0b\uff0c\u53ef\u80fd\u662f\u770b\u677f\u3001agent host \u6216\u6269\u5c55\u8fdb\u7a0b"
    },
    "pattern": "(?:{cmd}|\\{\\s*)(?:kill|pkill|killall|taskkill(?:\\.exe)?|stop-process|spps)(?![\\w-])|\\bxargs\\s+kill\\b"
   },
   {
    "why": {
     "en": "it opens a port to the network and serves files",
     "zh": "\u4f1a\u5f00\u4e00\u4e2a\u7aef\u53e3\u5bf9\u5916\u63d0\u4f9b\u6587\u4ef6"
    },
    "pattern": "\\b(?:python3?|py)(?:\\s+-[0-9.]+)?\\s+-m\\s+(?:http\\.server|SimpleHTTPServer)\\b|{cmd}php\\s+(?:-\\w+\\s+)*-S\\b|\\bnpx\\s+(?:-\\w+\\s+)*(?:http-server|serve)\\b"
   },
   {
    "why": {
     "en": "it changes who owns a file or who may use it",
     "zh": "\u4f1a\u6539\u6587\u4ef6\u7684\u6240\u6709\u8005\u6216\u8bbf\u95ee\u6743\u9650"
    },
    "pattern": "(?:{cmd}|\\{\\s*)(?:chown|chgrp|takeown|set-acl)(?:\\.exe)?(?![\\w-])|(?:{cmd}|\\{\\s*)icacls(?:\\.exe)?\\b[^;&|\\n]*\\s/(?:grant|deny|remove|setowner|reset|restore|inheritance|save)\\b"
   },
   {
    "why": {
     "en": "it runs a block of commands the gate cannot read",
     "zh": "\u4f1a\u8fd0\u884c gate \u8bfb\u4e0d\u4e86\u7684\u4e00\u6bb5\u547d\u4ee4"
    },
    "pattern": "(?:{cmd}|\\{\\s*)(?:invoke-command|icm)(?![\\w-])"
   },
   {
    "why": {
     "en": "it runs commands on another computer",
     "zh": "\u4f1a\u5728\u53e6\u4e00\u53f0\u7535\u8111\u4e0a\u8fd0\u884c\u547d\u4ee4"
    },
    "pattern": "(?:{cmd}|\\{\\s*|=\\s*)(?:(?:winrs|psexec(?:64)?|paexec|new-pssession|nsn|enter-pssession|etsn)(?:\\.exe)?(?![\\w-])|wmic(?:\\.exe)?\\b[^;&|\\n]*\\s/node:|schtasks(?:\\.exe)?\\b[^;&|\\n]*\\s/s\\s|(?:copy-item|cpi)\\b[^;&|\\n]*-tosession\\b)",
    "checker": true
   },
   {
    "why": {
     "en": "it writes to, or runs from, a shared folder of another computer (a UNC path, or a drive letter that is no disk of this computer)",
     "zh": "\u4f1a\u5199\u5230\u53e6\u4e00\u53f0\u7535\u8111\u7684\u5171\u4eab\u6587\u4ef6\u5939\uff0c\u6216\u4ece\u90a3\u91cc\u8fd0\u884c\uff08UNC \u8def\u5f84\uff0c\u6216\u4e0d\u662f\u672c\u673a\u78c1\u76d8\u7684\u76d8\u7b26\uff09"
    },
    "pattern": "//[\\w.$?@-]+/|(?<![\\w$.-])[a-z]:(?!\\w)",
    "checker": true,
    "shares": true
   },
   {
    "why": {
     "en": "it changes the script policy of this computer for longer than this process",
     "zh": "\u4f1a\u6539\u8fd9\u53f0\u7535\u8111\u7684\u811a\u672c\u6267\u884c\u7b56\u7565\uff0c\u4e0d\u53ea\u662f\u8fd9\u4e00\u4e2a\u8fdb\u7a0b"
    },
    "pattern": "(?:{cmd}|\\{\\s*)set-executionpolicy\\b(?![^;&|\\n]*-scope\\s+[\\\"']?process\\b)"
   },
   {
    "why": {
     "en": "it looks like a fork bomb: it starts copies of itself until the computer stops",
     "zh": "\u770b\u8d77\u6765\u50cf fork \u70b8\u5f39\uff1a\u4e0d\u65ad\u542f\u52a8\u81ea\u5df1\u7684\u526f\u672c\uff0c\u76f4\u5230\u7535\u8111\u5361\u6b7b"
    },
    "pattern": ":\\s*\\(\\s*\\)\\s*\\{\\s*:\\s*\\|\\s*:\\s*&?\\s*\\}|\\b([\\w-]{1,24})\\s*\\(\\s*\\)\\s*\\{[^}]{0,200}\\b\\1\\b\\s*\\|\\s*\\1\\b|\\bwhile\\s*\\(\\s*\\$true\\s*\\)\\s*\\{[^}]{0,300}\\bstart-process\\b"
   }
  ]
 },
 "git": {
  "approval_minutes": 10
 },
 "wait": {
  "lap_seconds": 240,
  "laps": 4
 },
 "watch": {
  "warm_minutes": 15
 },
 "circuit_breaker": {
  "repeat_limit": 3
 }
}
'''

POLICY: Dict[str, Any] = json.loads(_JSON)


def policy() -> Dict[str, Any]:
    """A fresh copy: the caller may change it."""
    return copy.deepcopy(POLICY)
