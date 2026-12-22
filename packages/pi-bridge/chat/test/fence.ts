/**
 * The fence's drawing (tests/test_chat_fence.py runs it, under the chat's own
 * Node flags): a session drawn through every component the chat uses, its
 * paths pointing at canary files in a fake /scratch, while a hook on Node's
 * file functions records every path pi's code asks for.
 *
 *   node <the chat's flags> test/fence.ts <fake scratch> <pi's package folder>
 *
 * Prints one JSON object: the paths asked for while the session was drawn,
 * the rows drawn, and two controls that show the hook and the fence work:
 * pi's own edit renderer, not fenced, asks for the canary and is refused;
 * and reading the canary directly is refused.
 */

import fs from "node:fs";
import { syncBuiltinESMExports } from "node:module";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

import { Drawing, loadPi } from "../draw.ts";
import { ChatModel } from "../logic.ts";

// --- the hook: every path given to one of Node's file functions -------------------------------

const asked: string[] = [];

function pathOf(value: unknown): string | null {
	if (typeof value === "string") return value;
	if (value instanceof URL) return value.href;
	if (Buffer.isBuffer(value)) return value.toString();
	return null;
}

const TWO_PATHS = /^(copyFile|cp|rename|link|symlink)(Sync)?$/;

function hook(target: Record<string, any>, prefix: string): void {
	for (const name of Object.keys(target)) {
		const original = target[name];
		if (typeof original !== "function" || /^[A-Z]/.test(name)) continue;
		const wrapped = function (this: unknown, ...args: unknown[]) {
			// the path, and the second one of the functions that take two
			const paths = [pathOf(args[0]), TWO_PATHS.test(name) ? pathOf(args[1]) : null];
			for (const path of paths) if (path !== null) asked.push(`${prefix}${name} ${path}`);
			return original.apply(this, args);
		};
		Object.assign(wrapped, original);          // realpath.native and the like
		target[name] = wrapped;
	}
}

hook(fs.promises, "promises.");
hook(fs, "");
syncBuiltinESMExports();                         // `import { readFile } from "fs/promises"` sees them too

// --- the session -------------------------------------------------------------------------------

const [scratch, piDir] = process.argv.slice(2);
const canary = join(scratch, "campaigns/c1/canary.md");

const pi = await loadPi(piDir);
const loaded = asked.length;
let renders = 0;
const screen = { requestRender: () => { renders++; } };

const sent: Record<string, any>[] = [];
const model = new ChatModel("Anna", (r) => sent.push(r), () => 1_000_000);
const feed = (r: Record<string, unknown>) => model.receiveLine(JSON.stringify(r));
const reply = (type: string, data: unknown) =>
	feed({ type: "response", id: [...sent].reverse().find((r) => r.type === type)!.id, command: type, success: true, data });

const call = (id: string, name: string, args: Record<string, unknown>) => ({ type: "toolCall", id, name, arguments: args });
const result = (id: string, name: string, text: string, details: unknown = {}) =>
	({ role: "toolResult", toolCallId: id, toolName: name, content: [{ type: "text", text }], details, isError: false });
const workers = (state: string) => [
	{ task: `read ${canary}`, state, messages: [], stderr: "", error: null, model: "proxy/small", usage: {} },
	{ task: "the other run", state: "failed", messages: [], stderr: "", error: `no ${canary}`, model: null, usage: {} },
];

feed({
	type: "hello", bridge: { state: "running", campaign: "c1", protocol: 1 },
	session: { sessionFile: join(scratch, "sessions/c1/a.jsonl"), sessionId: "a" }, dialogs: [], tools: [], turn: [],
});
reply("get_messages", { messages: [
	{ role: "compactionSummary", summary: `Earlier: we read [the spec](${canary}).`, tokensBefore: 120_000, timestamp: 0 },
	{ role: "user", content: `Look at @${canary} and /scratch/campaigns/c1/spec.md` },
	{ role: "assistant", content: [
		{ type: "thinking", thinking: `I should open ${canary}` },
		{ type: "text", text: `# Plan\n\nSee [the spec](${canary}) and ![a plot](${join(scratch, "plot.png")}).\n\n\`\`\`python\nopen("${canary}")\n\`\`\`` },
		call("t1", "read", { path: canary }),
		call("t2", "edit", { path: canary, edits: [{ oldText: "canary", newText: "bird" }] }),
		call("t3", "write", { path: canary, content: "a new canary" }),
		call("t4", "bash", { command: `cat ${canary}` }),
		call("t5", "ls", { path: scratch }),
		call("t6", "grep", { pattern: "canary", path: scratch }),
		call("t7", "find", { pattern: "*.md", path: scratch }),
		call("t8", "analyze", { tasks: [{ task: `read ${canary}` }, { task: "the other run" }] }),
		call("t9", "ask_operator", { mode: "blocking", header: "Next", question: "Go on?", options: [{ label: "Go on" }, { label: "Stop" }] }),
	] },
	result("t1", "read", "the canary's text"),
	result("t2", "edit", "Edited", { diff: "-1 canary\n+1 bird", firstChangedLine: 1 }),
	result("t3", "write", "Wrote"),
	{ ...result("t4", "bash", "the canary's text"), content: [{ type: "text", text: "the canary's text" },
		{ type: "image", data: "iVBORw0KGgo=", mimeType: "image/png" }] },
	result("t5", "ls", "canary.md"),
	result("t6", "grep", "canary.md:1:canary"),
	result("t7", "find", "campaigns/c1/canary.md"),
	result("t8", "analyze", "1/2 analyses done", { workers: workers("done") }),
	result("t9", "ask_operator", "The operator (Anna) chose: 1. Go on (Asked 10:00)"),
] });
reply("get_session_stats", { contextUsage: { tokens: null, contextWindow: 200_000, percent: null } });

// live: a reply streamed, an edit run, a subagent running
feed({ type: "agent_start" });
feed({ type: "message_start", message: { role: "assistant", content: [] } });
const update = (e: Record<string, unknown>) => feed({ type: "message_update", assistantMessageEvent: e });
update({ type: "thinking_start", contentIndex: 0 });
update({ type: "thinking_delta", contentIndex: 0, delta: `open ${canary}?` });
update({ type: "text_start", contentIndex: 1 });
update({ type: "text_delta", contentIndex: 1, delta: `Editing [it](${canary})` });
update({ type: "toolcall_start", contentIndex: 2, id: "t10", toolName: "edit" });
update({ type: "toolcall_end", contentIndex: 2, toolCall: call("t10", "edit", { path: canary, edits: [{ oldText: "a", newText: "b" }] }) });
feed({ type: "message_end", message: { role: "assistant", content: [{ type: "text", text: `Editing [it](${canary})` },
	call("t10", "edit", { path: canary, edits: [{ oldText: "a", newText: "b" }] }), call("t11", "review", { tasks: [{ task: canary }] })],
	timestamp: Date.now() } });
feed({ type: "tool_execution_start", toolCallId: "t10", toolName: "edit", args: { path: canary, edits: [{ oldText: "a", newText: "b" }] } });
feed({ type: "tool_execution_end", toolCallId: "t10", toolName: "edit", isError: false,
	result: { content: [{ type: "text", text: "Edited" }], details: { diff: "-1 a\n+1 b", firstChangedLine: 1 } } });
feed({ type: "tool_execution_start", toolCallId: "t11", toolName: "review", args: { tasks: [{ task: canary }] } });
feed({ type: "tool_execution_update", toolCallId: "t11", toolName: "review", args: {},
	partialResult: { content: [{ type: "text", text: "0/1 done" }], details: { workers: workers("running") } } });

const drawing = new Drawing(pi, screen);
const rows: string[] = [];
const draw = () => rows.push(...drawing.render(model.items, 100));
draw();
drawing.toggleThinking();
drawing.toggleExpanded();
draw();
drawing.toggleThinking();
draw();
await new Promise((resolve) => setTimeout(resolve, 300));     // anything pi started in the background
draw();
const session = asked.slice(loaded);

// --- the controls --------------------------------------------------------------------------------

const before = asked.length;
const tool = await import(pathToFileURL(join(piDir, "dist/modes/interactive/components/tool-execution.js")).href);
const builtIn = await import(pathToFileURL(join(piDir, "dist/core/tools/renderers/index.js")).href);
const raw = new tool.ToolExecutionComponent("edit", "c1", { path: canary, edits: [{ oldText: "canary", newText: "bird" }] },
	{ showImages: false }, builtIn.editRenderers, screen, "/");
raw.setArgsComplete();
raw.render(100);
await new Promise((resolve) => setTimeout(resolve, 300));
const controlRows = raw.render(100).join("\n");
const control = asked.slice(before);

let direct = "read";
try {
	fs.readFileSync(canary);
} catch (e) {
	direct = (e as { code?: string }).code ?? String(e);
}

console.log(JSON.stringify({ loaded: asked.slice(0, loaded), session, rows: rows.join("\n"), renders,
	footer: model.footer(), control, controlRows, direct, sent: sent.map((r) => r.type) }));
