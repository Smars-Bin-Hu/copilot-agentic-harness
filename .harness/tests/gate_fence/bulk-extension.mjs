// Lab only (gate_fence/run.py bulk): runs the harness's checker workflow, the same definition as .github/extensions/harness/extension.mjs, on every request of BULK_IN; writes BULK_OUT.
import * as sdk from "@github/copilot-sdk/extension";
import fs from "node:fs";
const IN = process.env.BULK_IN, OUT = process.env.BULK_OUT, MANY = Number(process.env.BULK_MANY || 4);
const AGENT_PROMPT = "You check terminal commands for a safety harness. You never run anything and you have no tools. Answer with the JSON asked for, nothing else.";
const flow = sdk.defineWorkflow({
    meta: { name: "harness-checker", description: "The harness's checker: what one terminal command would do. args: { prompt, schema, model? }", phases: [{ title: "Check" }] },
    agents: { checker: { name: "harness-checker", description: "Reads one terminal command for the harness.", prompt: AGENT_PROMPT, infer: false } },
    run: async (ctx) => ctx.agent(ctx.args.prompt, { label: "check", agent: ctx.agents.checker, schema: ctx.args.schema, reasoningEffort: "low", timeoutSeconds: 60 }),
});
let session = null;
async function runAll() {
    const items = JSON.parse(fs.readFileSync(IN, "utf8"));
    const done = fs.existsSync(OUT) ? JSON.parse(fs.readFileSync(OUT, "utf8")) : {};
    const todo = items.filter((item) => !done[item.id] || done[item.id].kind === "error");
    let next = 0;
    async function worker() {
        while (next < todo.length) {
            const item = todo[next++];
            const t0 = Date.now();
            try {
                const run = await session.workflow.run("harness-checker", { args: { prompt: item.check.prompt, schema: item.check.schema }, notifyOnComplete: false, logPhaseNames: false });
                done[item.id] = run.status === "completed" && run.result ? { ...run.result, ms: Date.now() - t0 } : { kind: "error", reason: "run " + run.status, ms: Date.now() - t0 };
            } catch (e) {
                done[item.id] = { kind: "error", reason: String(e && e.message || e).slice(0, 300), ms: Date.now() - t0 };
            }
            fs.writeFileSync(OUT, JSON.stringify(done, null, 1));
        }
    }
    await Promise.all(Array.from({ length: MANY }, worker));
    return `checked ${todo.length}`;
}
session = await sdk.joinSession({
    workflows: [flow],
    tools: [{ name: "run_checks", description: "Runs the lab's checks. No arguments.", parameters: { type: "object", properties: {} }, handler: async () => runAll() }],
});
