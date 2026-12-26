// The logic of the harness Copilot extension (no SDK import here: `extension.mjs` is only the wiring, and a test imports this file on its own).
// What it does, for each hook call of Copilot (DESIGN section 1, 2.1, 2.3, 2.5 of the hook-extension goal):
//   1. translates the SDK input into the payload the command hook gets today (so the engine runs the same code),
//   2. asks the board's judging service (the protocol of .harness/engine/hookclient.py), and when the service gives no signed answer starts
//      one `python -S .harness/engine/launch.py` process, so a call is never left unjudged,
//   3. turns the answer into what the SDK expects: for a PreToolUse call of a board chat an empty answer is `allow` (the chat is not on Allow all), and one the harness
//      leaves to Copilot (`harnessLeave`, gate.json `assisted`) gets no decision,
//      `deny` stays `deny`, and a call nothing could judge is `deny`,
//   4. keeps one signed, long connection to the service that says "this chat's extension is here" (a beat every 2 seconds).
// A pass is strict: an answer that is not signed, not well formed or not understood is never an allow.
import net from "node:net";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { execFileSync, spawn } from "node:child_process";

export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", ".."); // three folders up from extension.mjs; never process.cwd()
export const DUE = 540; // seconds from the call: when the hook process would answer by itself (the same as hookclient.ENDS)
export const QUEUE = 180; // seconds the service may take to begin the call
const MIN_LOCAL = 3; // seconds: with less left before the deadline of the call, the hook process is not started
const WINDOW = 15000; // ms for the hello and for the line that says `queued` (the person, 2026-12-25: 5 s; the same as hookclient.MOST)
const BEAT_MS = 2000;
export const DENIED = "The harness could not judge this call (the extension got no answer from the board and the hook process gave none). Run it again, and tell the user if it keeps happening.";

// SDK hook name -> the event name of the command hook
export const HOOKS = {
    onSessionStart: "SessionStart",
    onUserPromptSubmitted: "UserPromptSubmit",
    onUserPromptTransformed: "userPromptTransformed",
    onPreToolUse: "PreToolUse",
    onPostToolUse: "PostToolUse",
    onPostToolUseFailure: "PostToolUseFailure",
    onSubagentStart: "SubagentStart",
    onSubagentStop: "SubagentStop",
    onAgentStop: "Stop",
};

// The names Copilot gives its tools -> the names the command hook carries (adapters/tool_kinds.json: copilot_names and the names of the vscode surface). Others stay as they are.
const TOOLS = { bash: "Bash", view: "Read", task: "Agent", create: "Write", edit: "Edit", grep: "Grep", rg: "Grep", glob: "Glob" };
export function toolName(name) {
    return typeof name === "string" && Object.prototype.hasOwnProperty.call(TOOLS, name) ? TOOLS[name] : name;
}

// ---------------------------------------------------------------------------------------------- signatures (the same as hookclient.py)
// json.dumps(value, sort_keys=True, separators=(",", ":")): sorted keys, no spaces, every character above ASCII as \uXXXX
export function canonical(value) {
    return JSON.stringify(sorted(value)).replace(/[\u007f-￿]/g, (c) => (c === "\u007f" ? c : "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0")));
}
function sorted(value) {
    if (Array.isArray(value)) return value.map(sorted);
    if (value && typeof value === "object") return Object.fromEntries(Object.keys(value).sort().map((k) => [k, sorted(value[k])]));
    return value;
}
export const sign = (key, ...parts) => crypto.createHmac("sha256", key).update(parts.join("")).digest("hex");
export const same = (a, b) => typeof a === "string" && typeof b === "string" && a.length === b.length && a.length > 0 && crypto.timingSafeEqual(Buffer.from(a), Buffer.from(b));

// ---------------------------------------------------------------------------------------------- 1. the translation
const defined = (object) => Object.fromEntries(Object.entries(object).filter(([, value]) => value !== undefined));
const iso = (value) => (typeof value === "number" && Number.isFinite(value) ? new Date(value).toISOString() : typeof value === "string" ? value : new Date().toISOString());
const millis = (value) => {
    if (typeof value === "number" && Number.isFinite(value)) return value;
    const parsed = typeof value === "string" ? Date.parse(value) : NaN;
    return Number.isNaN(parsed) ? Date.now() : parsed;
};

// `{event, payload}` of one SDK hook call, or null for a hook that is not one of the nine
export function translate(hook, input, invocation, root = ROOT) {
    const event = HOOKS[hook];
    if (!event) return null;
    input = input && typeof input === "object" ? input : {};
    const session = input.sessionId || (invocation && invocation.sessionId);
    const cwd = input.workingDirectory || root;
    const agent = { agent_id: input.agentId, agent_type: input.agentType, parent_agent_id: input.parentAgentId };
    const base = { hook_event_name: event, session_id: session, timestamp: iso(input.timestamp), cwd };
    const call = () => ({ tool_use_id: input.toolCallId, tool_name: toolName(input.toolName), tool_input: input.toolArgs });
    let payload;
    switch (event) {
        case "SessionStart":
            payload = { ...base, source: input.source, initial_prompt: input.initialPrompt };
            break;
        case "UserPromptSubmit":
            payload = { ...base, ...agent, prompt: input.prompt };
            break;
        case "userPromptTransformed": // the command hook gets this one in camel case, without an event name, with the time in milliseconds
            payload = { sessionId: session, timestamp: millis(input.timestamp), cwd, prompt: input.prompt, transformedPrompt: input.transformedPrompt, agentId: input.agentId, agentType: input.agentType, parentAgentId: input.parentAgentId };
            break;
        case "PreToolUse":
            payload = { ...base, ...agent, ...call() };
            break;
        case "PostToolUse": {
            const result = input.toolResult && typeof input.toolResult === "object" ? input.toolResult : {};
            payload = { ...base, ...agent, ...call(), tool_result: defined({ result_type: result.resultType, text_result_for_llm: result.textResultForLlm }) };
            break;
        }
        case "PostToolUseFailure":
            payload = { ...base, ...agent, ...call(), error: input.error };
            break;
        case "SubagentStart": // mixed in the command hook: camel case with `agent_id`, `agent_type`, `parent_agent_id`
            payload = { sessionId: session, timestamp: millis(input.timestamp), cwd, transcriptPath: input.transcriptPath, agentName: input.agentName, agentDisplayName: input.agentDisplayName, agentDescription: input.agentDescription, ...agent };
            break;
        case "SubagentStop":
            payload = { ...base, ...agent, transcript_path: input.transcriptPath, agent_name: input.agentName, agent_display_name: input.agentDisplayName, last_assistant_message: input.response, stop_reason: input.stopReason, stop_hook_active: input.stopHookActive };
            break;
        case "Stop":
            payload = { ...base, ...agent, transcript_path: input.transcriptPath, stop_reason: input.stopReason, stop_hook_active: input.stopHookActive };
            break;
        default:
            return null;
    }
    return { event, payload: defined(payload) };
}

// ---------------------------------------------------------------------------------------------- the connection to the service
function parse(line) {
    try {
        const value = JSON.parse(line);
        return value && typeof value === "object" && !Array.isArray(value) ? value : null;
    } catch {
        return null;
    }
}

// a reader of lines: `next(ms)` gives the next line, or null when the time passes or the other side ends
function lines(sock) {
    let buffer = "";
    const waiting = [];
    const ready = [];
    let ended = false;
    sock.on("data", (chunk) => {
        buffer += chunk.toString("utf8");
        let at;
        while ((at = buffer.indexOf("\n")) >= 0) {
            const line = buffer.slice(0, at);
            buffer = buffer.slice(at + 1);
            if (waiting.length) waiting.shift()(line);
            else ready.push(line);
        }
    });
    const end = () => {
        ended = true;
        while (waiting.length) waiting.shift()(null);
    };
    sock.on("end", end);
    sock.on("close", end);
    sock.on("error", end);
    return (ms) =>
        new Promise((resolve) => {
            if (ready.length) return resolve(ready.shift());
            if (ended) return resolve(null);
            const done = (line) => {
                clearTimeout(timer);
                resolve(line);
            };
            const timer = setTimeout(() => {
                const index = waiting.indexOf(done);
                if (index >= 0) waiting.splice(index, 1);
                resolve(null);
            }, ms);
            waiting.push(done);
        });
}

function readInfo(root) {
    let info;
    try {
        info = JSON.parse(fs.readFileSync(path.join(root, ".harness", "runtime", "hookserve.json"), "utf8"));
    } catch (error) {
        return [null, error && error.code === "ENOENT" ? "absent" : "file"];
    }
    if (!info || info.v !== 2 || !Number.isInteger(info.port) || info.port < 1 || typeof info.key !== "string" || !info.key) return [null, "file"];
    return [info, ""];
}

// connect and prove that the other side has the key: `{sock, next, key, nonce}` or `{why}`
async function connect(root, ms = WINDOW) {
    const [info, problem] = readInfo(root);
    if (!info) return { why: problem };
    const sock = net.connect({ host: "127.0.0.1", port: info.port });
    sock.setNoDelay(true);
    sock.on("error", () => {});
    const next = lines(sock);
    try {
        await new Promise((resolve, reject) => {
            sock.once("connect", resolve);
            sock.once("error", reject);
        });
        const nonce = crypto.randomBytes(16).toString("hex");
        sock.write(canonical({ v: 2, nonce }) + "\n");
        const hello = parse(await next(ms));
        if (!hello) {
            sock.destroy();
            return { why: "hello" };
        }
        if (hello.ok === false) {
            sock.destroy();
            return { why: "refused" };
        }
        if (!same(hello.hello, sign(info.key, nonce, "hello"))) {
            sock.destroy();
            return { why: "mac" };
        }
        return { sock, next, key: info.key, nonce };
    } catch (error) {
        sock.destroy();
        return { why: "client:" + (error && error.code ? error.code : "error") };
    }
}

const pythons = new Map(); // interpreter -> [major, minor] (asked once, not on every call)
function pythonVersion(python) {
    if (!pythons.has(python)) {
        let value = [];
        try {
            value = execFileSync(python, ["-c", "import sys;print(sys.version_info[0], sys.version_info[1])"], { encoding: "utf8", timeout: 60000, stdio: ["ignore", "pipe", "ignore"] }).trim().split(" ").map(Number);
            if (value.length !== 2 || value.some((n) => !Number.isInteger(n))) value = [];
        } catch {
            value = [];
        }
        pythons.set(python, value);
    }
    return pythons.get(python);
}

// 2.1: `{output, board, why}`: `output` is an object only when the service signed it; `board` is true only when the answer says so and `bmac` checks
export async function ask(raw, opts = {}) {
    const root = opts.root || ROOT;
    const python = opts.python || "python";
    const queue = opts.queue || QUEUE;
    const end = opts.end || Date.now() / 1000 + (opts.due || DUE); // the one deadline of the call (epoch seconds): nothing here waits past it
    const left = (most) => Math.max(0, Math.min(most, (end - Date.now() / 1000) * 1000));
    const link = await connect(root, left(WINDOW));
    if (!link.sock) return { output: null, board: false, why: link.why };
    const { sock, next, key, nonce } = link;
    try {
        const now = Date.now() / 1000;
        const request = { v: 3, nonce, raw, env: { ...process.env }, cwd: root, py: pythonVersion(python), pid: process.pid, deadline: Math.min(now + queue, end), due: end };
        request.mac = sign(key, nonce, crypto.createHash("sha256").update(canonical(request)).digest("hex"));
        sock.write(canonical(request) + "\n");
        const queued = parse(await next(left(WINDOW)));
        if (!queued) return { output: null, board: false, why: "wait" };
        if (queued.ok === false) return { output: null, board: false, why: String(queued.why) };
        if (queued.queued !== true || !same(queued.mac, sign(key, nonce, "queued"))) return { output: null, board: false, why: "reply" };
        const start = parse(await next(left(queue * 1000)));
        if (!start) return { output: null, board: false, why: "wait" };
        if (start.ok === false) return { output: null, board: false, why: String(start.why) };
        if (start.start !== true || !same(start.mac, sign(key, nonce, "start"))) return { output: null, board: false, why: "reply" };
        const answer = parse(await next(left(Infinity)));
        if (!answer || answer.ok !== true || !answer.output || typeof answer.output !== "object" || Array.isArray(answer.output)) return { output: null, board: false, why: "lost-after-start" };
        if (!same(answer.mac, sign(key, nonce, canonical(answer.output)))) return { output: null, board: false, why: "mac" };
        const board = answer.board === true && same(answer.bmac, sign(key, nonce, "board:1"));
        return { output: answer.output, board, why: "" };
    } catch (error) {
        return { output: null, board: false, why: "client:" + (error && error.code ? error.code : "error") };
    } finally {
        sock.destroy();
    }
}

// the old way: one hook process for this call (its own deadline, its own judgment); the output object, or null
export function local(raw, why, opts = {}) {
    const root = opts.root || ROOT;
    const python = opts.python || "python";
    return new Promise((resolve) => {
        let finished = false;
        const finish = (value) => {
            if (!finished) {
                finished = true;
                resolve(value);
            }
        };
        let child;
        try {
            child = spawn(python, ["-S", path.join(root, ".harness", "engine", "launch.py")], { cwd: root, env: { ...process.env, HARNESS_HOOK_ASKED: String(why) }, stdio: ["pipe", "pipe", "ignore"] });
        } catch {
            return finish(null);
        }
        let out = "";
        const timer = setTimeout(() => {
            child.kill();
            finish(null);
        }, Math.min(opts.localLimit || Infinity, Math.max(0, (opts.end || Infinity) - Date.now() / 1000)) * 1000);
        child.stdout.on("data", (chunk) => (out += chunk.toString("utf8")));
        child.on("error", () => finish(null));
        child.on("close", () => {
            clearTimeout(timer);
            finish(parse(out.trim().split("\n").pop()));
        });
        child.stdin.on("error", () => {});
        child.stdin.end(raw);
    });
}

// the service first; with no signed answer, one hook process. `via` says which gave the output.
export async function judgeCall(raw, opts = {}) {
    opts = { ...opts, end: opts.end || Date.now() / 1000 + (opts.due || DUE) };
    const got = await ask(raw, opts);
    if (got.output) return { output: got.output, board: got.board, via: "service", why: "" };
    if (opts.end - Date.now() / 1000 < (opts.minLocal === undefined ? MIN_LOCAL : opts.minLocal)) return { output: null, board: false, via: "none", why: got.why || "deadline" };
    const output = await local(raw, got.why, opts);
    return { output, board: false, via: output ? "local" : "none", why: got.why };
}

// ---------------------------------------------------------------------------------------------- 3. the answer for the SDK (DESIGN 2.3)
const isEmpty = (output) => !output || typeof output !== "object" || Object.keys(output).length === 0;

export function decide(event, result) {
    let output = result && result.output;
    if (!output || typeof output !== "object" || Array.isArray(output)) {
        // nothing could judge the call: a tool call is refused, as the hook process refuses when it cannot decide; the other events get no answer
        return event === "PreToolUse" ? { permissionDecision: "deny", permissionDecisionReason: DENIED } : undefined;
    }
    if (event === "PreToolUse") {
        if (output.harnessCheck !== undefined) {
            // (1.9.43) the harness wants its checker's answer first: that is the work of `handle`; an answer that still carries it was never judged, so it is no pass
            return { permissionDecision: "deny", permissionDecisionReason: DENIED };
        }
        if (output.harnessLeave === true && output.permissionDecision === undefined) {
            // (1.9.43) the harness has no rule for the call (gate.json `assisted`): no decision, so Copilot's assisted permissions judge it, in a board chat too
            const { harnessLeave, harnessStopWorkers, ...rest } = output;
            return isEmpty(rest) ? undefined : rest;
        }
        const { harnessLeave, harnessStopWorkers, ...plain } = output; // marks for the extension only: never for the SDK
        output = plain;
        if (result.board === true && output.permissionDecision === undefined) return { ...output, permissionDecision: "allow" }; // a pass of the harness (the engine may add a context to it): only a board chat is not asked about
        if (isEmpty(output)) return undefined; // any other chat is left to Copilot
        return output; // deny stays deny; any other decision is given back as it is
    }
    return isEmpty(output) ? undefined : output;
}

// (1.9.43) one answer of the checker: `{id, kind, systems, reason, ms, model}`; a checker that throws or answers nothing usable is `error` (the harness then makes a card),
// one that Copilot does not allow here (an error marked `unavailable`) is `unavailable` (the harness then does what it does with the checker off).
// (A9) The answer for each part of the line is `segments` (a list of `{id, kind, grave, systems, reason}`), carried as it came: the harness checks every item. An answer with
// no kind of its own is `segments`, which an older harness reads as no answer (a card).
export async function checkOnce(check, wanted) {
    const t0 = Date.now();
    try {
        const got = await check(wanted);
        const parts = got && typeof got === "object" && Array.isArray(got.segments) ? got.segments.slice(0, 50) : undefined;
        const kind = got && typeof got === "object" && typeof got.kind === "string" ? got.kind : parts ? "segments" : "error";
        return { id: wanted.id, kind, ...(parts ? { segments: parts } : {}), systems: Array.isArray(got && got.systems) ? got.systems : [], reason: String((got && got.reason) || ""), ms: Date.now() - t0, model: String((got && got.model) || "") };
    } catch (error) {
        return { id: wanted.id, kind: error && error.unavailable === true ? "unavailable" : "error", systems: [], reason: String((error && error.message) || error).slice(0, 300), ms: Date.now() - t0, model: "" };
    }
}

// one SDK hook call, whole: translate, judge, decide. Never throws: a PreToolUse that fails here is refused.
export async function handle(hook, input, invocation, opts = {}) {
    let event = HOOKS[hook];
    try {
        const made = translate(hook, input, invocation, opts.root || ROOT);
        if (!made) return undefined;
        event = made.event;
        const asks = event === "PreToolUse" && typeof opts.check === "function";
        if (asks) made.payload.harness_checker = { can: true };
        let result = await judgeCall(JSON.stringify(made.payload), opts);
        const wanted = asks && result && result.output && typeof result.output === "object" ? result.output.harnessCheck : undefined;
        if (wanted && typeof wanted === "object" && typeof wanted.id === "string") {
            // (1.9.43) the harness has no rule for this command: its checker reads it (a Copilot model, through the SDK), then the harness decides from the answer
            made.payload.harness_checker = await checkOnce(opts.check, wanted);
            result = await judgeCall(JSON.stringify(made.payload), opts);
        }
        // K1: the person stopped the run; Copilot CLI stops only the main turn. The extension cancels the session's running subagents (never waited for: the refusal goes out at once)
        if (result && result.output && result.output.harnessStopWorkers === true && typeof opts.stopWorkers === "function") Promise.resolve().then(opts.stopWorkers).catch(() => {});
        return decide(event, result);
    } catch {
        return event === "PreToolUse" ? { permissionDecision: "deny", permissionDecisionReason: DENIED } : undefined;
    }
}

// ---------------------------------------------------------------------------------------------- 2.5 item 2: the connection that says "here"
// Keeps one connection per extension process; it is made again (every 2 s) when it ends. `state()`: "connected" | "connecting" | "closed".
export function present(session, opts = {}) {
    const root = opts.root || ROOT;
    const beatMs = opts.beatMs || BEAT_MS;
    let closed = false;
    let connected = false;
    let current = null;
    let wake = null;
    const info = { session: String(session), pid: process.pid, node: process.version };
    const sleep = (ms) =>
        new Promise((resolve) => {
            const timer = setTimeout(resolve, ms);
            if (timer.unref) timer.unref();
            wake = () => {
                clearTimeout(timer);
                resolve();
            };
        });
    async function once() {
        const link = await connect(root);
        if (!link.sock) return false;
        const { sock, next, key, nonce } = link;
        current = sock;
        if (closed) {
            sock.destroy();
            return false;
        }
        sock.write(canonical({ v: 1, present: info, mac: sign(key, nonce, canonical(info)) }) + "\n");
        const reply = parse(await next(WINDOW));
        if (!reply || reply.ok !== true || !same(reply.mac, sign(key, nonce, "present"))) {
            sock.destroy();
            return false;
        }
        connected = true;
        let n = 0;
        let ended = false;
        sock.on("close", () => (ended = true));
        while (!closed && !ended && !sock.destroyed) {
            n += 1;
            sock.write(canonical({ beat: n, mac: sign(key, nonce, "beat:" + n) }) + "\n");
            await sleep(beatMs);
        }
        connected = false;
        sock.destroy();
        return true;
    }
    const loop = (async () => {
        while (!closed) {
            try {
                await once();
            } catch {}
            connected = false;
            if (closed) break;
            await sleep(beatMs);
        }
    })();
    return {
        state: () => (closed ? "closed" : connected ? "connected" : "connecting"),
        close() {
            closed = true;
            if (current) current.destroy();
            if (wake) wake();
        },
        done: loop,
    };
}
