"""The harness Copilot extension (`.github/extensions/harness/`): the translation of the SDK input of each of the nine hooks into the payload of the command hook, the judging request and its fallback, the answer for the SDK
(allow only for a board chat and a signed `board`), and the connection that says the extension is present. The node scripts import `hooks.mjs` (never the SDK) and talk to a small fake judging service written here, which speaks
the protocol of `.harness/engine/hookclient.py` and DESIGN 2.5 of the hook-extension goal. Skipped when node is not installed.

The captured inputs (FIXTURE) are a real run on VS Code 1.147 of the same chat seen by a command hook and by an extension; paths are neutral."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

NODE = shutil.which("node")
EXTENSION = Path(__file__).resolve().parents[2] / ".github" / "extensions" / "harness"
KEY = "k" * 32

# one entry per captured call: the SDK hook, the event of the command hook, what the command hook got (`cmd`), what the extension got (`input`, `invocation`)
FIXTURE = json.loads(r'''[{"hook": "onSessionStart", "event": "SessionStart", "cmd": {"hook_event_name": "SessionStart", "session_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:43.910Z", "cwd": "/work/task", "source": "new", "initial_prompt": "Capture probe 8303f0. Do these steps in order, one tool call each, and nothing else: 1) Run the shell command `echo hello-8303f0`. 2) Read the file missing-8303f0.txt with your file view tool (it does not exist; that is expected, go on). 3) Call the subagent named helper and ask it to read README.md. 4) Answer with one word: done."}, "input": {"source": "new", "initialPrompt": "Capture probe 8303f0. Do these steps in order, one tool call each, and nothing else: 1) Run the shell command `echo hello-8303f0`. 2) Read the file missing-8303f0.txt with your file view tool (it does not exist; that is expected, go on). 3) Call the subagent named helper and ask it to read README.md. 4) Answer with one word: done.", "sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:43.910Z", "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onUserPromptSubmitted", "event": "UserPromptSubmit", "cmd": {"hook_event_name": "UserPromptSubmit", "session_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:45.569Z", "cwd": "/work/task", "prompt": "Capture probe 8303f0. Do these steps in order, one tool call each, and nothing else: 1) Run the shell command `echo hello-8303f0`. 2) Read the file missing-8303f0.txt with your file view tool (it does not exist; that is expected, go on). 3) Call the subagent named helper and ask it to read README.md. 4) Answer with one word: done."}, "input": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "prompt": "Capture probe 8303f0. Do these steps in order, one tool call each, and nothing else: 1) Run the shell command `echo hello-8303f0`. 2) Read the file missing-8303f0.txt with your file view tool (it does not exist; that is expected, go on). 3) Call the subagent named helper and ask it to read README.md. 4) Answer with one word: done.", "timestamp": "2026-11-28T06:02:45.569Z", "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onUserPromptTransformed", "event": "userPromptTransformed", "cmd": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": 1795845765680, "cwd": "/work/task", "prompt": "Capture probe 8303f0. Do these steps in order, one tool call each, and nothing else: 1) Run the shell command `echo hello-8303f0`. 2) Read the file missing-8303f0.txt with your file view tool (it does not exist; that is expected, go on). 3) Call the subagent named helper and ask it to read README.md. 4) Answer with one word: done.", "transformedPrompt": "<current_datetime>2026-11-28T01:02:45.679-05:00</current_datetime>\n\nCapture probe 8303f0. Do these steps in order, one tool call each, and nothing else: 1) Run the shell command `echo hello-8303f0`. 2) Read the file missing-8303f0.txt with your file view tool (it does not exist; that is expected, go on). 3) Call the subagent named helper and ask it to read README.md. 4) Answer with one word: done."}, "input": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "prompt": "Capture probe 8303f0. Do these steps in order, one tool call each, and nothing else: 1) Run the shell command `echo hello-8303f0`. 2) Read the file missing-8303f0.txt with your file view tool (it does not exist; that is expected, go on). 3) Call the subagent named helper and ask it to read README.md. 4) Answer with one word: done.", "transformedPrompt": "<current_datetime>2026-11-28T01:02:45.679-05:00</current_datetime>\n\nCapture probe 8303f0. Do these steps in order, one tool call each, and nothing else: 1) Run the shell command `echo hello-8303f0`. 2) Read the file missing-8303f0.txt with your file view tool (it does not exist; that is expected, go on). 3) Call the subagent named helper and ask it to read README.md. 4) Answer with one word: done.", "timestamp": "2026-11-28T06:02:45.680Z", "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onPreToolUse", "event": "PreToolUse", "cmd": {"hook_event_name": "PreToolUse", "session_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:47.694Z", "cwd": "/work/task", "tool_use_id": "call_136028dbd05c44829c1d490b28695aed", "tool_name": "Bash", "tool_input": {"command": "echo hello-8303f0", "description": "Run capture probe command"}}, "input": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:47.799Z", "toolCallId": "call_136028dbd05c44829c1d490b28695aed", "toolName": "bash", "toolArgs": {"command": "echo hello-8303f0", "description": "Run capture probe command"}, "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onPostToolUse", "event": "PostToolUse", "cmd": {"hook_event_name": "PostToolUse", "session_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:47.836Z", "cwd": "/work/task", "tool_use_id": "call_136028dbd05c44829c1d490b28695aed", "tool_name": "Bash", "tool_input": {"command": "echo hello-8303f0", "description": "Run capture probe command"}, "tool_result": {"result_type": "success", "text_result_for_llm": "hello-8303f0\n<shellId: 19 completed with exit code 0>"}}, "input": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:47.836Z", "toolCallId": "call_136028dbd05c44829c1d490b28695aed", "toolName": "bash", "toolArgs": {"command": "echo hello-8303f0", "description": "Run capture probe command"}, "toolResult": {"textResultForLlm": "hello-8303f0\n<shellId: 19 completed with exit code 0>", "resultType": "success", "sessionLog": "hello-8303f0\n<shellId: 19 completed with", "toolTelemetry": {"properties": {"customTimeout": "false", "executionMode": "sync", "detached": "false", "sandboxApplied": "false", "sandboxOptOutRequested": "false"}, "metrics": {"commandTimeout": 30000, "context_token_limit": 272000, "context_current_tokens": 26832, "large_output_threshold_bytes": 20480}}, "structuredContent": {"shellId": "19"}, "contents": [{"type": "shell_exit", "shellId": "19", "exitCode": 0, "cwd": "/work/task", "outputPreview": "hello-8303f0\n"}]}, "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onPreToolUse", "event": "PreToolUse", "cmd": {"hook_event_name": "PreToolUse", "session_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:49.559Z", "cwd": "/work/task", "tool_use_id": "call_a01fa18d33a04fd99ffc9d6e961c82d1", "tool_name": "Read", "tool_input": {"path": "/work/task/missing-8303f0.txt"}}, "input": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:49.741Z", "toolCallId": "call_a01fa18d33a04fd99ffc9d6e961c82d1", "toolName": "view", "toolArgs": {"path": "/work/task/missing-8303f0.txt"}, "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onPostToolUseFailure", "event": "PostToolUseFailure", "cmd": {"hook_event_name": "PostToolUseFailure", "session_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:49.813Z", "cwd": "/work/task", "tool_use_id": "call_a01fa18d33a04fd99ffc9d6e961c82d1", "tool_name": "Read", "tool_input": {"path": "/work/task/missing-8303f0.txt"}, "error": "Path does not exist"}, "input": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:49.813Z", "toolCallId": "call_a01fa18d33a04fd99ffc9d6e961c82d1", "toolName": "view", "toolArgs": {"path": "/work/task/missing-8303f0.txt"}, "error": "Path does not exist", "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onPreToolUse", "event": "PreToolUse", "cmd": {"hook_event_name": "PreToolUse", "session_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:52.082Z", "cwd": "/work/task", "tool_use_id": "call_c4f928ebdc484150ac7fac4a2a7d8a0a", "tool_name": "Agent", "tool_input": {"description": "Read README first line", "prompt": "Read README.md and answer with its first line.", "agent_type": "helper", "name": "helper", "mode": "sync"}}, "input": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:52.262Z", "toolCallId": "call_c4f928ebdc484150ac7fac4a2a7d8a0a", "toolName": "task", "toolArgs": {"description": "Read README first line", "prompt": "Read README.md and answer with its first line.", "agent_type": "helper", "name": "helper", "mode": "sync"}, "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onSubagentStart", "event": "SubagentStart", "cmd": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": 1795845772519, "cwd": "/work/task", "transcriptPath": "/home/user/.copilot/session-state/93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d/events.jsonl", "agentName": "helper", "agentDisplayName": "helper", "agentDescription": "Reads one file and answers with its first line.", "agent_id": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "agent_type": "helper", "parent_agent_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}, "input": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "transcriptPath": "/home/user/.copilot/session-state/93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d/events.jsonl", "agentId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "agentType": "helper", "agentName": "helper", "agentDescription": "Reads one file and answers with its first line.", "agentDisplayName": "helper", "timestamp": "2026-11-28T06:02:52.519Z", "parentAgentId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onUserPromptSubmitted", "event": "UserPromptSubmit", "cmd": {"hook_event_name": "UserPromptSubmit", "session_id": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "timestamp": "2026-11-28T06:02:53.425Z", "cwd": "/work/task", "agent_id": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "agent_type": "helper", "parent_agent_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "prompt": "Read README.md and answer with its first line."}, "input": {"sessionId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "prompt": "Read README.md and answer with its first line.", "timestamp": "2026-11-28T06:02:53.425Z", "agentId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "agentType": "helper", "parentAgentId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onUserPromptTransformed", "event": "userPromptTransformed", "cmd": {"sessionId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "timestamp": 1795845773586, "cwd": "/work/task", "prompt": "Read README.md and answer with its first line.", "transformedPrompt": "<current_datetime>2026-11-28T01:02:53.576-05:00</current_datetime>\n\nRead README.md and answer with its first line.", "agentId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "agentType": "helper", "parentAgentId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}, "input": {"sessionId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "prompt": "Read README.md and answer with its first line.", "transformedPrompt": "<current_datetime>2026-11-28T01:02:53.576-05:00</current_datetime>\n\nRead README.md and answer with its first line.", "timestamp": "2026-11-28T06:02:53.586Z", "agentId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "agentType": "helper", "parentAgentId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onPreToolUse", "event": "PreToolUse", "cmd": {"hook_event_name": "PreToolUse", "session_id": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "timestamp": "2026-11-28T06:02:55.446Z", "cwd": "/work/task", "agent_id": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "agent_type": "helper", "parent_agent_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "tool_use_id": "call_oqnQmaNPXs411sKGSUIFgj0I", "tool_name": "Read", "tool_input": {"path": "/work/task/README.md"}}, "input": {"sessionId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "timestamp": "2026-11-28T06:02:55.582Z", "toolCallId": "call_oqnQmaNPXs411sKGSUIFgj0I", "toolName": "view", "toolArgs": {"path": "/work/task/README.md"}, "agentId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "agentType": "helper", "parentAgentId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onPostToolUse", "event": "PostToolUse", "cmd": {"hook_event_name": "PostToolUse", "session_id": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "timestamp": "2026-11-28T06:02:55.596Z", "cwd": "/work/task", "agent_id": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "agent_type": "helper", "parent_agent_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "tool_use_id": "call_oqnQmaNPXs411sKGSUIFgj0I", "tool_name": "Read", "tool_input": {"path": "/work/task/README.md"}, "tool_result": {"result_type": "success", "text_result_for_llm": "Capture probe folder.\n"}}, "input": {"sessionId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "timestamp": "2026-11-28T06:02:55.596Z", "toolCallId": "call_oqnQmaNPXs411sKGSUIFgj0I", "toolName": "view", "toolArgs": {"path": "/work/task/README.md"}, "toolResult": {"resultType": "success", "textResultForLlm": "Capture probe folder.\n", "toolTelemetry": {"properties": {"command": "view", "options": "{\"truncateBasedOn\":\"tokenCount\",\"truncateStyle\":\"middle\"}", "inputs": "[\"path\",\"command\"]", "resolvedPathAgainstCwd": "false", "fileExtension": "[\".md\"]", "viewType": "file"}, "metrics": {"resultLength": 22, "resultForLlmLength": 22, "context_token_limit": 922000, "context_current_tokens": 20851}, "restrictedProperties": {}}, "sessionLog": "\ndiff --git a/work/task/README.md b/work", "skipLargeOutputProcessing": true}, "agentId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "agentType": "helper", "parentAgentId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onAgentStop", "event": "Stop", "cmd": {"hook_event_name": "Stop", "session_id": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "timestamp": "2026-11-28T06:02:57.020Z", "cwd": "/work/task", "agent_id": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "agent_type": "helper", "parent_agent_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "transcript_path": "/home/user/.copilot/session-state/93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d/events.jsonl", "stop_reason": "end_turn", "stop_hook_active": false}, "input": {"sessionId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "transcriptPath": "/home/user/.copilot/session-state/93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d/events.jsonl", "stopReason": "end_turn", "timestamp": "2026-11-28T06:02:57.020Z", "agentId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "agentType": "helper", "parentAgentId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "workingDirectory": "/work/task", "stopHookActive": false}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onSubagentStop", "event": "SubagentStop", "cmd": {"hook_event_name": "SubagentStop", "session_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:57.146Z", "cwd": "/work/task", "agent_id": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "agent_type": "helper", "parent_agent_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "transcript_path": "/home/user/.copilot/session-state/93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d/events.jsonl", "agent_name": "helper", "agent_display_name": "helper", "last_assistant_message": "Capture probe folder.", "stop_reason": "end_turn", "stop_hook_active": false}, "input": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "transcriptPath": "/home/user/.copilot/session-state/93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d/events.jsonl", "agentName": "helper", "agentType": "helper", "agentId": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f", "stopReason": "end_turn", "response": "Capture probe folder.", "agentDescription": "Reads one file and answers with its first line.", "agentDisplayName": "helper", "timestamp": "2026-11-28T06:02:57.146Z", "parentAgentId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "workingDirectory": "/work/task", "stopHookActive": false}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onPostToolUse", "event": "PostToolUse", "cmd": {"hook_event_name": "PostToolUse", "session_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:57.300Z", "cwd": "/work/task", "tool_use_id": "call_c4f928ebdc484150ac7fac4a2a7d8a0a", "tool_name": "Agent", "tool_input": {"description": "Read README first line", "prompt": "Read README.md and answer with its first line.", "agent_type": "helper", "name": "helper", "mode": "sync"}, "tool_result": {"result_type": "success", "text_result_for_llm": "Capture probe folder."}}, "input": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:57.300Z", "toolCallId": "call_c4f928ebdc484150ac7fac4a2a7d8a0a", "toolName": "task", "toolArgs": {"description": "Read README first line", "prompt": "Read README.md and answer with its first line.", "agent_type": "helper", "name": "helper", "mode": "sync"}, "toolResult": {"textResultForLlm": "Capture probe folder.", "resultType": "success", "toolTelemetry": {"properties": {"prompt_length": "46", "response_length": "21", "agent_name_hash": "e81d3b0e9d82feaaf5f6e55bdff24731d7eee08632ffa63801e6397290c5d20a", "agent_type": "custom-agent", "execution_mode": "sync", "resolved_model": "gpt-6.1-terra"}, "restrictedProperties": {"agent_name": "helper", "agent_id": "2cb10647-550e-473d-b4b1-4c0e8f60ad2f"}, "metrics": {"numberOfToolCallsMadeByAgent": 1, "response_length": 21, "context_token_limit": 272000, "context_current_tokens": 27053, "large_output_threshold_bytes": 20480}}, "causalDependencies": ["657c6e0d-2e8b-4d23-b0f5-cd5da5468216"]}, "workingDirectory": "/work/task"}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}, {"hook": "onAgentStop", "event": "Stop", "cmd": {"hook_event_name": "Stop", "session_id": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "timestamp": "2026-11-28T06:02:58.349Z", "cwd": "/work/task", "transcript_path": "/home/user/.copilot/session-state/93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d/events.jsonl", "stop_reason": "end_turn", "stop_hook_active": false}, "input": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d", "transcriptPath": "/home/user/.copilot/session-state/93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d/events.jsonl", "stopReason": "end_turn", "timestamp": "2026-11-28T06:02:58.349Z", "workingDirectory": "/work/task", "stopHookActive": false}, "invocation": {"sessionId": "93e9b1aa-54b9-4f98-a15e-a3ab31e98d9d"}}]''')

ISO = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def sign(key, *parts):
    return hmac.new(key.encode("utf-8"), "".join(parts).encode("utf-8"), hashlib.sha256).hexdigest()


class FakeService:
    """A judging service as hookclient.py and the extension see it: hello, a signed v3 request (answered with queued, start and a signed answer), or a present line followed by signed beats."""

    def __init__(self, root, output=None, board=True, bmac="good", output_mac="good", refuse=False, silent_present=False, hang=False):
        self.root, self.output, self.board, self.bmac, self.output_mac, self.refuse, self.silent_present, self.hang = Path(root), output if output is not None else {}, board, bmac, output_mac, refuse, silent_present, hang
        self.requests, self.present, self.beats, self.bad = [], [], [], []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.closing = False
        folder = self.root / ".harness" / "runtime"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "hookserve.json").write_text(json.dumps({"v": 2, "port": self.port, "pid": os.getpid(), "born": "x", "key": KEY, "started": "now", "wait": 5}), encoding="utf-8")
        self.thread = threading.Thread(target=self.accept, daemon=True)
        self.thread.start()

    def stop(self):
        self.closing = True
        try:
            self.sock.close()
        except OSError:
            pass

    def accept(self):
        while not self.closing:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(conn,), daemon=True).start()

    def serve(self, conn):
        try:
            reader = conn.makefile("rb")
            send = lambda value: conn.sendall(json.dumps(value).encode("utf-8") + b"\n")  # noqa: E731
            hello = json.loads(reader.readline())
            nonce = hello["nonce"]
            send({"hello": sign(KEY, nonce, "hello")})
            line = json.loads(reader.readline())
            if "present" in line:
                if line.get("v") != 1 or line.get("mac") != sign(KEY, nonce, canonical(line["present"])):
                    self.bad.append(("present", line))
                    send({"ok": False, "why": "mac"})
                    return
                self.present.append(line["present"])
                if not self.silent_present:
                    send({"ok": True, "mac": sign(KEY, nonce, "present")})
                for raw in reader:
                    beat = json.loads(raw)
                    if beat.get("mac") != sign(KEY, nonce, "beat:" + str(beat.get("beat"))):
                        self.bad.append(("beat", beat))
                    self.beats.append(beat["beat"])
                return
            if self.refuse:
                send({"ok": False, "why": "busy"})
                return
            body = dict(line)
            mac = body.pop("mac", "")
            if mac != sign(KEY, nonce, hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()):
                self.bad.append(("request", line))
                send({"ok": False, "why": "mac"})
                return
            self.requests.append(line)
            send({"queued": True, "mac": sign(KEY, nonce, "queued")})
            send({"start": True, "mac": sign(KEY, nonce, "start")})
            if self.hang:
                time.sleep(30)
                return
            answer = {"ok": True, "output": self.output, "mac": sign(KEY, nonce, canonical(self.output)) if self.output_mac == "good" else "0" * 64}
            if self.board is not None:
                answer["board"] = self.board
                answer["bmac"] = sign(KEY, nonce, "board:1" if self.board else "board:0") if self.bmac == "good" else ("0" * 64 if self.bmac == "bad" else sign(KEY, nonce, "board:0" if self.board else "board:1"))
            send(answer)
        except (OSError, ValueError, KeyError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


LAUNCH = """import json, os, sys
root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
raw = sys.stdin.read()
with open(os.path.join(root, "launched.json"), "w") as handle:
    json.dump({"raw": raw, "asked": os.environ.get("HARNESS_HOOK_ASKED"), "args": sys.argv[1:]}, handle)
if os.environ.get("FAKE_FAIL"):
    sys.stderr.write("broken")
    sys.exit(1)
print(os.environ.get("FAKE_OUT", "{}"))
"""

RUN = """import * as h from %s;
const spec = JSON.parse(process.argv[2]);
const out = await h[spec.fn](...spec.args);
console.log(JSON.stringify({ undef: out === undefined, value: out === undefined ? null : out }));
"""

STOPPING = """import * as h from %s;
const spec = JSON.parse(process.argv[2]);
let asked = 0;
const out = await h.handle(...spec.args.slice(0, 3), Object.assign(spec.args[3], { stopWorkers: async () => { asked += 1; } }));
await new Promise((resolve) => setTimeout(resolve, 50));
console.log(JSON.stringify({ undef: out === undefined, value: out === undefined ? null : out, asked }));
"""

PRESENT = """import * as h from %s;
const spec = JSON.parse(process.argv[2]);
const link = h.present(spec.session, spec.opts);
await new Promise((resolve) => setTimeout(resolve, spec.wait));
const state = link.state();
link.close();
console.log(JSON.stringify({ state }));
"""


@unittest.skipUnless(NODE, "node is not installed")
class ExtensionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "repo"
        (self.root / ".harness" / "engine").mkdir(parents=True)
        (self.root / ".harness" / "engine" / "launch.py").write_text(LAUNCH, encoding="utf-8")
        self.services = []
        self.addCleanup(lambda: [service.stop() for service in self.services])
        self.url = json.dumps((EXTENSION / "hooks.mjs").as_uri())

    def service(self, **kwargs):
        service = FakeService(self.root, **kwargs)
        self.services.append(service)
        return service

    def node(self, template, spec, env=None):
        script = Path(self.temp.name) / "run.mjs"
        script.write_text(template % self.url, encoding="utf-8")
        run = subprocess.run([NODE, str(script), json.dumps(spec)], capture_output=True, text=True, timeout=120, env=dict(os.environ, **(env or {})), check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout.strip().splitlines()[-1])

    def opts(self):
        return {"root": str(self.root), "python": sys.executable, "queue": 5, "due": 20, "localLimit": 20}

    def call(self, tool="Bash", event="PreToolUse", hook="onPreToolUse", env=None):
        """The result of `handle` for a call of the SDK: the value, or None when there is no answer."""
        names = {"Bash": "bash"}
        run = self.node(RUN, {"fn": "handle", "args": [hook, {"sessionId": "s1", "toolCallId": "c1", "toolName": names.get(tool, tool), "toolArgs": {"command": "echo 1"}, "workingDirectory": "/work/task"}, {"sessionId": "s1"}, self.opts()]}, env)
        return None if run["undef"] else run["value"]

    # ---- 1. the translation
    def translated(self, items):
        spec = [{"fn": "translate", "args": [item["hook"], item["input"], item["invocation"], "/work/task"]} for item in items]
        out = []
        for one in spec:
            out.append(self.node(RUN, one)["value"])
        return out

    def test_every_captured_call_translates_to_the_command_payload(self):
        events = set()
        for item, made in zip(FIXTURE, self.translated(FIXTURE)):
            with self.subTest(event=item["event"], call=item["cmd"].get("tool_use_id") or item["cmd"].get("session_id") or item["cmd"].get("sessionId")):
                events.add(item["event"])
                self.assertEqual(made["event"], item["event"])
                payload, wanted = dict(made["payload"]), dict(item["cmd"])
                # Time: the command hook gives ISO text (`2026-11-28T06:02:47.694Z`) in most events and milliseconds in `userPromptTransformed` and `SubagentStart`; the two sides time each call a few ms apart,
                # so for ISO text the form must be ISO and the value is the extension's own (given back as it came); for milliseconds the value must be exactly the extension's time as milliseconds.
                got, expected = payload.pop("timestamp"), wanted.pop("timestamp")
                if isinstance(expected, str):
                    self.assertRegex(got, ISO)
                    self.assertEqual(got, item["input"]["timestamp"])
                else:
                    self.assertIsInstance(got, int)
                    self.assertEqual(got, expected)
                self.assertEqual(payload, wanted)
        self.assertEqual(len(events), 9)

    def test_tool_names_follow_the_command_hook(self):
        for name, want in (("bash", "Bash"), ("view", "Read"), ("task", "Agent"), ("create", "Write"), ("edit", "Edit"), ("apply_patch", "apply_patch"), ("powershell", "powershell"), ("ask_user", "ask_user")):
            made = self.node(RUN, {"fn": "translate", "args": ["onPreToolUse", {"sessionId": "s", "toolCallId": "c", "toolName": name, "toolArgs": {}}, {}, "/work/task"]})["value"]
            self.assertEqual(made["payload"]["tool_name"], want, name)

    def test_a_hook_that_is_not_one_of_the_nine_is_not_translated(self):
        self.assertIsNone(self.node(RUN, {"fn": "translate", "args": ["onSessionEnd", {"reason": "user_exit"}, {}, "/work/task"]})["value"])

    # ---- 2. the answer
    def test_board_true_and_empty_answer_is_allow(self):
        self.service(output={}, board=True)
        self.assertEqual(self.call(), {"permissionDecision": "allow"})

    def test_board_false_and_empty_answer_is_no_answer(self):
        self.service(output={}, board=False)
        self.assertIsNone(self.call())

    def test_a_service_that_does_not_say_board_is_not_a_board_chat(self):
        self.service(output={}, board=None)
        self.assertIsNone(self.call())

    def test_a_bad_bmac_never_allows(self):
        for kind in ("bad", "other"):  # not the signature at all, and a signature of the other value (board:0 for a true)
            with self.subTest(kind=kind):
                self.service(output={}, board=True, bmac=kind)
                self.assertIsNone(self.call())

    def test_deny_passes_through(self):
        out = {"permissionDecision": "deny", "permissionDecisionReason": "held"}
        for board in (True, False):
            with self.subTest(board=board):
                self.service(output=out, board=board)
                self.assertEqual(self.call(), out)

    def test_a_refusal_that_says_the_run_was_stopped_asks_the_extension_to_cancel_the_subagents(self):
        """K1: the harness's answer carries `harnessStopWorkers`; the refusal goes to Copilot as it is and `stopWorkers` is called once. Any other answer never calls it."""
        call = ["onPreToolUse", {"sessionId": "s1", "toolCallId": "c1", "toolName": "bash", "toolArgs": {"command": "echo 1"}, "workingDirectory": "/work/task"}, {"sessionId": "s1"}]
        for output, asked in (({"permissionDecision": "deny", "permissionDecisionReason": "stopped", "harnessStopWorkers": True}, 1), ({"permissionDecision": "deny", "permissionDecisionReason": "held"}, 0)):
            with self.subTest(output=output):
                self.service(output=output, board=True)
                run = self.node(STOPPING, {"args": call + [self.opts()]})
                self.assertEqual((run["value"]["permissionDecision"], run["asked"]), ("deny", asked))
                self.assertNotIn("harnessStopWorkers", run["value"])  # a mark for the extension, never for Copilot

    def test_a_pass_with_a_context_is_allow_with_the_context_for_a_board_chat_only(self):
        self.service(output={"additionalContext": "x"}, board=True)
        self.assertEqual(self.call(), {"additionalContext": "x", "permissionDecision": "allow"})
        self.service(output={"additionalContext": "x"}, board=False)
        self.assertEqual(self.call(), {"additionalContext": "x"})

    def test_another_decision_is_given_back_unchanged_for_a_board_chat(self):
        self.service(output={"permissionDecision": "ask", "additionalContext": "x"}, board=True)
        self.assertEqual(self.call(), {"permissionDecision": "ask", "additionalContext": "x"})

    def test_other_events_give_the_answer_as_it_is_and_nothing_for_an_empty_one(self):
        self.service(output={}, board=True)
        self.assertIsNone(self.call(hook="onPostToolUse"))
        self.service(output={"additionalContext": "x"}, board=True)
        self.assertEqual(self.call(hook="onPostToolUse"), {"additionalContext": "x"})

    def test_the_request_has_the_payload_python_and_deadlines(self):
        service = self.service(output={}, board=True)
        self.call()
        self.assertEqual(service.bad, [])
        request = service.requests[0]
        raw = json.loads(request["raw"])
        self.assertEqual((raw["hook_event_name"], raw["tool_name"], raw["session_id"], raw["tool_use_id"]), ("PreToolUse", "Bash", "s1", "c1"))
        self.assertEqual(request["py"], [sys.version_info[0], sys.version_info[1]])
        self.assertEqual(request["v"], 3)
        self.assertEqual(request["cwd"], str(self.root))
        self.assertGreater(request["due"], request["deadline"])
        self.assertIn("PATH", request["env"])

    # ---- the fallback
    def launched(self):
        file = self.root / "launched.json"
        return json.loads(file.read_text(encoding="utf-8")) if file.exists() else None

    def test_with_no_service_one_hook_process_judges(self):
        out = {"permissionDecision": "deny", "permissionDecisionReason": "no"}
        got = self.call(env={"FAKE_OUT": json.dumps(out)})
        self.assertEqual(got, out)
        launched = self.launched()
        self.assertIsNotNone(launched)
        self.assertEqual(json.loads(launched["raw"])["tool_name"], "Bash")
        self.assertEqual(launched["asked"], "absent")
        self.assertEqual(launched["args"], [])

    def test_the_fallback_never_allows_by_itself(self):
        self.assertIsNone(self.call(env={"FAKE_OUT": "{}"}))  # the hook process said nothing, and a chat the board does not vouch for is left to Copilot
        self.assertIsNotNone(self.launched())

    def test_a_service_that_refuses_or_signs_wrong_is_judged_by_the_hook_process(self):
        for kwargs, why in (({"refuse": True}, "busy"), ({"output_mac": "bad"}, "mac")):
            with self.subTest(why=why):
                self.service(output={}, board=True, **kwargs)
                (self.root / "launched.json").unlink(missing_ok=True)
                self.assertIsNone(self.call(env={"FAKE_OUT": "{}"}), "a board that signs wrong is not believed: no allow")
                self.assertEqual(self.launched()["asked"], why)
                self.services.pop().stop()

    def test_a_service_that_hangs_after_start_ends_the_call_by_its_deadline_and_no_process_is_started(self):
        self.service(output={}, board=True, hang=True)
        opts = dict(self.opts(), due=4, queue=3, minLocal=1)
        began = time.time()
        got = self.node(RUN, {"fn": "handle", "args": ["onPreToolUse", {"sessionId": "s", "toolCallId": "c", "toolName": "bash", "toolArgs": {"command": "x"}}, {}, opts]}, {"FAKE_OUT": "{}"})
        self.assertEqual(got["value"]["permissionDecision"], "deny")
        self.assertLess(time.time() - began, 9)  # the deadline (4 s) plus the start of node, not the sum of the waits
        self.assertIsNone(self.launched())
        got = self.node(RUN, {"fn": "handle", "args": ["onPostToolUse", {"sessionId": "s", "toolCallId": "c", "toolName": "bash", "toolArgs": {}}, {}, opts]})
        self.assertTrue(got["undef"])

    def test_a_service_that_refuses_at_once_still_starts_the_process_with_the_time_left(self):
        self.service(output={}, board=True, refuse=True)
        out = {"permissionDecision": "deny", "permissionDecisionReason": "no"}
        got = self.call(env={"FAKE_OUT": json.dumps(out)})
        self.assertEqual(got, out)
        self.assertEqual(self.launched()["asked"], "busy")

    def test_when_nothing_can_judge_a_tool_call_is_denied(self):
        got = self.call(env={"FAKE_FAIL": "1"})
        self.assertEqual(got["permissionDecision"], "deny")
        self.assertTrue(got["permissionDecisionReason"])

    def test_when_nothing_can_judge_other_events_get_no_answer(self):
        self.assertIsNone(self.call(hook="onPostToolUse", env={"FAKE_FAIL": "1"}))
        self.assertIsNone(self.call(hook="onUserPromptSubmitted", env={"FAKE_FAIL": "1"}))

    def test_a_python_that_cannot_start_is_a_deny(self):
        opts = self.opts()
        opts["python"] = str(self.root / "no-such-python")
        got = self.node(RUN, {"fn": "handle", "args": ["onPreToolUse", {"sessionId": "s", "toolCallId": "c", "toolName": "bash", "toolArgs": {"command": "x"}}, {}, opts]})
        self.assertEqual(got["value"]["permissionDecision"], "deny")

    # ---- the present connection
    def test_present_and_beats_are_signed(self):
        service = self.service()
        got = self.node(PRESENT, {"session": "sess-1", "wait": 900, "opts": {"root": str(self.root), "beatMs": 100}})
        self.assertEqual(got["state"], "connected")
        self.assertEqual(service.bad, [])
        self.assertEqual(len(service.present), 1)
        self.assertEqual(service.present[0]["session"], "sess-1")
        self.assertIsInstance(service.present[0]["pid"], int)
        self.assertRegex(service.present[0]["node"], r"^v\d+")
        self.assertGreaterEqual(len(service.beats), 3)
        self.assertEqual(service.beats[:3], [1, 2, 3])

    def test_present_is_not_connected_when_the_reply_is_not_signed_or_missing(self):
        service = self.service(silent_present=True)
        got = self.node(PRESENT, {"session": "s", "wait": 300, "opts": {"root": str(self.root), "beatMs": 100}})
        self.assertEqual(got["state"], "connecting")
        self.assertEqual(service.beats, [])

    def test_present_without_a_service_does_not_connect_and_ends_on_close(self):
        got = self.node(PRESENT, {"session": "s", "wait": 300, "opts": {"root": str(self.root), "beatMs": 100}})
        self.assertEqual(got["state"], "connecting")


@unittest.skipUnless(NODE, "node is not installed")
class FilesTests(unittest.TestCase):
    def test_extension_is_wiring_only_and_hooks_does_not_import_the_sdk(self):
        wiring = (EXTENSION / "extension.mjs").read_text(encoding="utf-8")
        logic = (EXTENSION / "hooks.mjs").read_text(encoding="utf-8")
        self.assertIn('from "@github/copilot-sdk/extension"', wiring)
        self.assertNotIn("copilot-sdk", logic)
        self.assertNotIn("process.cwd()", logic.replace("never process.cwd()", ""))
        for hook in ("onSessionStart", "onUserPromptSubmitted", "onUserPromptTransformed", "onPreToolUse", "onPostToolUse", "onPostToolUseFailure", "onSubagentStart", "onSubagentStop", "onAgentStop"):
            self.assertIn(hook, logic)

    def test_no_lab_test_modes_and_no_personal_paths_ship(self):
        for name in ("extension.mjs", "hooks.mjs"):
            text = (EXTENSION / name).read_text(encoding="utf-8")
            self.assertNotIn("HARNESS_EXT_TEST", text)
            self.assertNotIn("ext-mode", text)
            self.assertNotIn("/Users/", text)


if __name__ == "__main__":
    unittest.main()
