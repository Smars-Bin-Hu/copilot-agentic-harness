// The harness as a Copilot extension: the nine hooks, answered by the board's judging service in one long-lived process instead of one Python process per call.
// Only the wiring is here; all logic is in hooks.mjs (the translation of each input, the judging request with its fallback, the answer, the "present" connection).
// (1.9.43) The checker: when gate.json `checker` is on and no rule decides a terminal command, the harness asks a Copilot model through the SDK's workflows (an agent
// with no tools, no skills and no chat), and decides from its answer. Workflows are an experimental part of the SDK: where they are missing, the harness is told
// the checker cannot run, and the gate does what it does with `checker` off.
import * as sdk from "@github/copilot-sdk/extension";
import { HOOKS, ROOT, handle, present } from "./hooks.mjs";

const AGENT_PROMPT = "You check terminal commands for a safety harness. You never run anything and you have no tools. Answer with the JSON asked for, nothing else.";
const CHECK_SECONDS = 60;
const options = { root: ROOT };
let here = null; // the connection that says this extension is present for the chat; made once the session id is known
let session = null;

function known(id) {
    if (!here && id) here = present(id, options);
}

const workflows = [];
if (typeof sdk.defineWorkflow === "function") {
    try {
        workflows.push(
            sdk.defineWorkflow({
                meta: { name: "harness-checker", description: "The harness's checker: what one terminal command would do. args: { prompt, schema, model? }", phases: [{ title: "Check" }] },
                agents: { checker: { name: "harness-checker", description: "Reads one terminal command for the harness.", prompt: AGENT_PROMPT, infer: false } },
                run: async (ctx) =>
                    ctx.agent(ctx.args.prompt, {
                        label: "check",
                        agent: ctx.agents.checker,
                        schema: ctx.args.schema,
                        reasoningEffort: "low",
                        timeoutSeconds: CHECK_SECONDS,
                        ...(ctx.args.model ? { model: ctx.args.model } : {}),
                    }),
            }),
        );
    } catch {
        workflows.length = 0;
    }
}

// Copilot turns workflows off for an account it finds not eligible (seen 2026-12-15: an ended Copilot subscription). Then the checker is not asked again in this process.
const NOT_AVAILABLE = /workflows are not available for this session/i;
let unavailable = false;

async function check(wanted) {
    let run;
    try {
        run = await session.workflow.run("harness-checker", { args: { prompt: wanted.prompt, schema: wanted.schema, ...(wanted.model ? { model: wanted.model } : {}) }, notifyOnComplete: false, logPhaseNames: false });
    } catch (error) {
        if (NOT_AVAILABLE.test(String((error && error.message) || error))) {
            unavailable = true;
            throw Object.assign(new Error(String((error && error.message) || error)), { unavailable: true });
        }
        throw error;
    }
    if (!run || run.status !== "completed" || !run.result || typeof run.result !== "object") throw new Error("checker run " + (run && run.status) + " " + JSON.stringify((run && (run.failure || run.error)) || null).slice(0, 200));
    return { ...run.result, model: wanted.model || "" };
}

// K1 (walk of 2026-12-21): a refusal that says the person stopped the run carries `harnessStopWorkers`: every subagent of this session that still runs is cancelled (`tasks` is an experimental part of the SDK:
// where it is missing or fails, the refusal of each of the subagent's calls stops it all the same, only later)
async function stopWorkers() {
    const tasks = session && session.rpc && session.rpc.tasks;
    if (!tasks || typeof tasks.list !== "function" || typeof tasks.cancel !== "function") return;
    const found = await tasks.list();
    for (const task of (found && Array.isArray(found.tasks) && found.tasks) || []) {
        if (task && task.type === "agent" && (task.status === "running" || task.status === "idle")) await Promise.resolve().then(() => tasks.cancel({ id: task.id })).catch(() => {}); // one that fails leaves the others to cancel
    }
}

const hooks = {};
for (const hook of Object.keys(HOOKS)) {
    hooks[hook] = async (input, invocation) => {
        known((invocation && invocation.sessionId) || (input && input.sessionId));
        const can = !unavailable && workflows.length > 0 && session && session.workflow && typeof session.workflow.run === "function";
        return handle(hook, input, invocation, can ? { ...options, check, stopWorkers } : { ...options, stopWorkers });
    };
}

session = await sdk.joinSession(workflows.length ? { hooks, workflows } : { hooks });
known(session && session.sessionId);
