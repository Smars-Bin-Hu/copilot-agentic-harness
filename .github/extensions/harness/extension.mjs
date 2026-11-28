// The harness as a Copilot extension: the nine hooks of .github/hooks/harness.json, answered by the board's judging service in one long-lived process instead of one Python process per call.
// Only the wiring is here; all logic is in hooks.mjs (the translation of each input, the judging request with its fallback, the answer, the "present" connection).
import { joinSession } from "@github/copilot-sdk/extension";
import { HOOKS, ROOT, handle, present } from "./hooks.mjs";

const options = { root: ROOT };
let here = null; // the connection that says this extension is present for the chat; made once the session id is known

function known(id) {
    if (!here && id) here = present(id, options);
}

const hooks = {};
for (const hook of Object.keys(HOOKS)) {
    hooks[hook] = async (input, invocation) => {
        known((invocation && invocation.sessionId) || (input && input.sessionId));
        return handle(hook, input, invocation, options);
    };
}

const session = await joinSession({ hooks });
known(session && session.sessionId);
