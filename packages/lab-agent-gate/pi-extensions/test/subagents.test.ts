import { test } from "node:test";
import assert from "node:assert/strict";
import { type ChildProcess, execFileSync, spawn } from "node:child_process";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { fileURLToPath, pathToFileURL } from "node:url";
import {
	callLines, capped, childArgs, finalText, finish, handleLine, invalid, kindFrom, newWorker, onAbort,
	OUTPUT_CAP_BYTES, parseModels, progressOf, resultText, sessionsFolder, stopChild, subagentModel, subagentModelFor,
	throttle, toolCalls, usageLine,
} from "../lab-subagents/engine.ts";

const ROLES_DIR = fileURLToPath(new URL("../../src/lab_agent_gate/agent-instructions/roles", import.meta.url));

// A role file's header as pi's parseFrontmatter gives it (the real files: the last tests)
const HEADER = {
	name: "analyst", description: "Run 1-{max_tasks} tasks, all at once.",
	tools: "read, grep, find, ls, bash", tool: "analyze", snippet: "Hand out analyses",
	guidelines: ["Use analyze for long work.", "Analysts never run plans."],
	task: "The complete task.", work: "analyses", max_tasks: 4, timeout_minutes: 30,
	sessions: "analysts", files_hint: "and any files it wrote under analysis/ in the campaign folder",
};
const BODY = "\nYou are an analyst, one of up to {max_tasks}.\n";
const ANALYST = kindFrom("roles/analyst.md", HEADER, BODY);

const assistant = (content: any[], extra: object = {}) =>
	JSON.stringify({ type: "message_end", message: { role: "assistant", content, stopReason: "stop", ...extra } });

// LAB_AGENT_GATE_MODELS, the agent's view of models.toml
const VIEW = JSON.stringify({
	start: "glm", roles: { analyst: "sol" },
	models: {
		glm: { context: 250000, images: true, max_tokens: 65536, thinking: null },
		sol: { context: 272000, images: true, max_tokens: 65536, thinking: "high" },
	},
});

test("a kind comes from its file's header and body, with its numbers filled in", () => {
	assert.equal(ANALYST.name, "analyst");
	assert.equal(ANALYST.tool, "analyze");
	assert.equal(ANALYST.label, "Analyze");
	assert.equal(ANALYST.description, "Run 1-4 tasks, all at once.");
	assert.deepEqual(ANALYST.tools, ["read", "grep", "find", "ls", "bash"]);
	assert.deepEqual(kindFrom("analyst.md", { ...HEADER, tools: ["read", "bash"] }, BODY).tools, ["read", "bash"]);
	assert.equal(ANALYST.timeoutMs, 30 * 60_000);
	assert.equal(ANALYST.prompt, "You are an analyst, one of up to 4.");
});

test("a header that is not exactly a kind is refused, naming the file and the field", () => {
	const refused = (header: object, pattern: RegExp, body = BODY) =>
		assert.throws(() => kindFrom("roles/analyst.md", header as any, body), pattern);
	refused({ ...HEADER, model: "lab/sol" }, /roles\/analyst.md: no model here: .*\[roles\] in models.toml/);
	refused({ ...HEADER, colour: "red" }, /unknown field colour/);
	refused({ ...HEADER, name: "reviewer" }, /name must be "analyst"/);
	const { tool: _, ...noTool } = HEADER;
	refused(noTool, /tool must be a non-empty text/);
	refused({ ...HEADER, max_tasks: 0 }, /max_tasks must be a whole number/);
	refused({ ...HEADER, max_concurrency: 4 }, /unknown field max_concurrency/);   // max_tasks run at once
	refused({ ...HEADER, tools: 5 }, /tools must be a list/);
	refused({ ...HEADER, guidelines: "one text" }, /guidelines must be a list/);
	refused({ ...HEADER, sessions: "../x" }, /sessions may hold only/);
	refused(HEADER, /no instructions after the header/, "  \n");
});

test("a subagent's model is the one its role names, at that model's thinking level", () => {
	const view = parseModels(VIEW);
	assert.deepEqual(subagentModel(view, "analyst"), { model: "lab/sol", thinking: "high" });
	const onGlm = parseModels(VIEW.replace('"analyst":"sol"', '"analyst":"glm"'));
	assert.deepEqual(subagentModel(onGlm, "analyst"), { model: "lab/glm", thinking: undefined });
	assert.equal(subagentModel(view, "reviewer"), null);   // no line under [roles]: not offered
});

test("a chat on the test model runs its subagents on test; any other chat, the role's model", () => {
	// decided at each subagent's start from the chat's model then
	const view = parseModels(VIEW.replace('"start":"glm"', '"start":"glm","test":"glm"'));
	assert.equal(view.test, "glm");
	assert.deepEqual(subagentModelFor(view, "analyst", { provider: "lab", id: "glm" }), { model: "lab/glm", thinking: undefined });
	assert.deepEqual(subagentModelFor(view, "analyst", { provider: "lab", id: "sol" }), { model: "lab/sol", thinking: "high" });
	assert.deepEqual(subagentModelFor(view, "analyst", undefined), { model: "lab/sol", thinking: "high" });
	assert.deepEqual(subagentModelFor(view, "analyst", { provider: "other", id: "glm" }), { model: "lab/sol", thinking: "high" });
	assert.equal(subagentModelFor(view, "reviewer", { provider: "lab", id: "glm" }), null);   // no role: still not offered
	// without a test model, every chat's subagents are on their role's model
	assert.deepEqual(subagentModelFor(parseModels(VIEW), "analyst", { provider: "lab", id: "glm" }),
		{ model: "lab/sol", thinking: "high" });
	assert.throws(() => parseModels(VIEW.replace('"start":"glm"', '"start":"glm","test":"nope"')), /test model "nope"/);
});

test("without the models there are no subagents; a broken view is refused", () => {
	assert.equal(subagentModel(parseModels(undefined), "analyst"), null);
	assert.throws(() => parseModels("{not json"), /LAB_AGENT_GATE_MODELS/);
	assert.throws(() => parseModels('{"roles": {"analyst": "x"}, "models": {}}'), /analyst.*x/);
});

test("an analyst gets no extensions, no context files and only the analysis tools; its session is kept", () => {
	const args = childArgs(ANALYST, "look at run abc\nand plot it", "/scratch/sessions/analysts",
		"/setups/bran/gc", "lab/glm", "high");
	assert.equal(args[args.indexOf("--skill") + 1], "/setups/bran/gc");
	for (const flag of ["--no-extensions", "--no-context-files", "--no-skills", "--no-prompt-templates"])
		assert.ok(args.includes(flag), flag);
	assert.ok(!args.includes("--no-session"));
	assert.equal(args[args.indexOf("--session-dir") + 1], "/scratch/sessions/analysts");
	assert.equal(args[args.indexOf("--name") + 1], "analyst: look at run abc");
	assert.equal(args[args.indexOf("--tools") + 1], "read,grep,find,ls,bash");
	assert.equal(args[args.indexOf("--model") + 1], "lab/glm");
	assert.equal(args[args.indexOf("--thinking") + 1], "high");
	assert.equal(args[args.indexOf("--append-system-prompt") + 1], ANALYST.prompt);
	assert.deepEqual(args.slice(-2), ["--", "Task: look at run abc\nand plot it"]);   // a task starting with - stays a prompt
	const plain = childArgs(ANALYST, "t", "/s", undefined, "lab/glm");
	assert.ok(!plain.includes("--thinking") && !plain.includes("--skill"));
});

test("invalid calls are named", () => {
	assert.equal(invalid(ANALYST, [{ task: "a" }]), null);
	assert.match(invalid(ANALYST, []) ?? "", /1 to 4/);
	assert.match(invalid(ANALYST, Array(ANALYST.maxTasks + 1).fill({ task: "a" })) ?? "", /1 to 4/);
	assert.match(invalid(ANALYST, [{ task: "  " }]) ?? "", /non-empty/);
	assert.match(invalid(ANALYST, "nope") ?? "", /1 to 4/);
});

test("the summary is the last assistant text; tool calls are collected", () => {
	const a = newWorker("t");
	handleLine(a, '{"type":"message_update","delta":"x"}');   // ignored
	handleLine(a, "not json");                                // ignored
	handleLine(a, assistant([{ type: "text", text: "looking" },
		{ type: "toolCall", name: "bash", arguments: { command: "python fit.py" } }]));
	handleLine(a, JSON.stringify({ type: "message_end", message: { role: "toolResult", content: [] } }));
	handleLine(a, assistant([{ type: "text", text: "Peak at 3.2 min" }]));
	finish(ANALYST, a, 0, false);
	assert.equal(a.state, "done");
	assert.equal(finalText(a), "Peak at 3.2 min");
	assert.deepEqual(toolCalls(a), [{ name: "bash", args: { command: "python fit.py" } }]);
});

test("a running call's progress has no messages: the last calls, first line only, and the usage", () => {
	const a = newWorker("t");
	const big = "x".repeat(100_000);
	for (const n of [1, 2, 3, 4]) {
		handleLine(a, assistant([{ type: "toolCall", name: "bash", arguments: { command: `python step${n}.py\n${big}` } }],
			{ usage: { input: 1000, output: 10 }, provider: "lab", model: "glm" }));
		handleLine(a, JSON.stringify({ type: "message_end", message: { role: "toolResult", content: [{ type: "text", text: big }] } }));
	}
	handleLine(a, assistant([{ type: "toolCall", name: "read", arguments: { path: "/scratch/a.csv" } }]));
	const p = progressOf(a);
	assert.equal("messages" in p, false);
	assert.deepEqual(p.calls, [{ name: "bash", line: "python step3.py" }, { name: "bash", line: "python step4.py" },
		{ name: "read", line: "/scratch/a.csv" }]);
	assert.equal(p.ncalls, 5);
	assert.equal(usageLine(p), usageLine(a));
	assert.equal(p.model, "lab/glm");
	assert.ok(JSON.stringify(p).length < 2000, "small, whatever the messages hold");
	assert.equal(callLines(a)[0].line, "python step1.py");
});

test("the updates: at most one per interval, the last one sent; now and cancel", async () => {
	let t = 0, sent = 0;
	const u = throttle(() => { sent++; }, 1000, () => t);
	u.soon();                       // the first goes at once
	assert.equal(sent, 1);
	t = 10; u.soon(); u.soon(); u.soon();
	assert.equal(sent, 1);          // one pending, not three
	u.now();                        // a worker ended: at once, and the pending one is dropped
	assert.equal(sent, 2);
	t = 20; u.soon();
	u.cancel();                     // the call returned: nothing after its result
	await new Promise((r) => setTimeout(r, 1100));
	assert.equal(sent, 2);
	const real = throttle(() => { sent++; }, 50);
	real.soon(); real.soon();
	await new Promise((r) => setTimeout(r, 120));
	assert.equal(sent, 4);          // the first at once, the second when its interval was up
});

test("failures say why", () => {
	const err = newWorker("t");
	handleLine(err, assistant([], { stopReason: "error", errorMessage: "upstream 503" }));
	finish(ANALYST, err, 0, false);
	assert.equal(err.state, "failed");
	assert.equal(err.error, "upstream 503");

	const crashed = newWorker("t");
	crashed.stderr = "boom\n";
	finish(ANALYST, crashed, 2, false);
	assert.equal(crashed.error, "boom");

	const slow = newWorker("t");
	finish(ANALYST, slow, 0, true);
	assert.match(slow.error ?? "", /timed out after 30 minutes/);
});

test("an abort stops a subagent, also one aborted before it was watched", () => {
	const early = new AbortController();
	early.abort();
	let stops = 0;
	onAbort(early.signal, () => stops++);
	assert.equal(stops, 1, "an AbortSignal never fires for a listener added after it aborted");

	const later = new AbortController();
	const forget = onAbort(later.signal, () => stops++);
	later.abort();
	assert.equal(stops, 2);

	const done = new AbortController();
	onAbort(done.signal, () => stops++)();     // the subagent ended: the listener goes
	done.abort();
	assert.equal(stops, 2);
	forget();
	assert.equal(onAbort(undefined, () => stops++)(), undefined);
});

/** A child that ignores SIGTERM, or one that ends on it; when it has started. */
function child(ignoresTerm: boolean): Promise<ChildProcess> {
	const code = `${ignoresTerm ? "process.on('SIGTERM', () => {});" : ""} console.log("up"); setInterval(() => {}, 1000);`;
	const proc = spawn(process.execPath, ["-e", code], { stdio: ["ignore", "pipe", "ignore"] });
	return new Promise((resolve) => proc.stdout!.once("data", () => resolve(proc)));
}

const ended = (proc: ChildProcess) =>
	new Promise<NodeJS.Signals | null>((resolve) => proc.once("exit", (_code, signal) => resolve(signal)));

test("a subagent that ignores SIGTERM is killed after the grace period", async () => {
	const proc = await child(true);
	const signal = ended(proc);
	stopChild(proc, 200);
	assert.equal(await signal, "SIGKILL");
});

test("a subagent that ends on SIGTERM gets nothing more", async () => {
	const proc = await child(false);
	const signal = ended(proc);
	let sent: string[] = [];
	const kill = proc.kill.bind(proc);
	proc.kill = (s?: NodeJS.Signals | number) => { sent.push(String(s)); return kill(s); };
	stopChild(proc, 200);
	assert.equal(await signal, "SIGTERM");
	await new Promise((r) => setTimeout(r, 400));
	assert.deepEqual(sent, ["SIGTERM"]);
});

test("the result lists every analyst and caps each summary", () => {
	const ok = newWorker("run 1");
	handleLine(ok, assistant([{ type: "text", text: "x".repeat(OUTPUT_CAP_BYTES + 50) }]));
	finish(ANALYST, ok, 0, false);
	const bad = newWorker("run 2");
	finish(ANALYST, bad, 0, true);
	const text = resultText(ANALYST, [ok, bad]);
	assert.match(text, /^1\/2 analyses done/);
	assert.match(text, /Analyst 1: done[\s\S]*\[cut: 50 more bytes/);
	assert.match(text, /Analyst 2: failed\nTask: run 2\n\nfailed: timed out/);
	assert.equal(capped("short"), "short");
});

test("a timed-out analyst's last text and where its work is come back", () => {
	const slow = newWorker("fit the retention model");
	handleLine(slow, assistant([{ type: "text", text: "wrote analysis/fit.json, rms 0.03 min" }]));
	finish(ANALYST, slow, 0, true);
	const text = resultText(ANALYST, [slow]);
	assert.match(text, /failed: timed out[\s\S]*last text before it stopped:\nwrote analysis\/fit.json/);
	assert.match(text, /session "analyst: fit the retention model" in \/scratch\/sessions\/\$LAB_AGENT_GATE_CAMPAIGN\/analysts\//);
	assert.match(text, /any files it wrote under analysis\/ in the campaign folder/);
});

test("what each subagent used is summed over its turns, as pi's example shows it", () => {
	const w = newWorker("t");
	assert.equal(usageLine(w), "");
	const usage = (input: number, output: number, cacheRead: number, totalTokens: number) =>
		({ input, output, cacheRead, cacheWrite: 0, totalTokens });
	handleLine(w, assistant([{ type: "text", text: "a" }], { provider: "lab", model: "glm", usage: usage(9000, 300, 0, 9300) }));
	handleLine(w, JSON.stringify({ type: "message_end", message: { role: "toolResult", content: [] } }));
	handleLine(w, assistant([{ type: "text", text: "b" }], { provider: "lab", model: "glm", usage: usage(3000, 1800, 9000, 14100) }));
	assert.deepEqual(w.usage, { turns: 2, input: 12000, output: 2100, cacheRead: 9000, cacheWrite: 0, contextTokens: 14100 });
	assert.equal(usageLine(w), "2 turns ↑12k ↓2.1k R9.0k ctx:14k lab/glm");
});

// The repo's own role files, parsed as pi parses them: with pi's
// parseFrontmatter, from the pi installed on this host (skipped without pi).
function piFrontmatter(): string | null {
	let root = process.env.PI_PACKAGE;
	if (!root) {
		try {
			root = `${execFileSync("npm", ["root", "-g"], { encoding: "utf8" }).trim()}/@earendil-works/pi-coding-agent`;
		} catch {
			return null;
		}
	}
	const path = `${root}/dist/utils/frontmatter.js`;
	return existsSync(path) ? path : null;
}

test("every role file in the repo is a kind, each with its own tool", async (t) => {
	const parser = piFrontmatter();
	if (!parser) return t.skip("pi is not installed here (set PI_PACKAGE to its package folder)");
	const { parseFrontmatter } = await import(pathToFileURL(parser).href);
	const files = readdirSync(ROLES_DIR).filter((f) => f.endsWith(".md"));
	assert.ok(files.length > 0);
	const kinds = files.map((f) => {
		const { frontmatter, body } = parseFrontmatter(readFileSync(`${ROLES_DIR}/${f}`, "utf8"));
		return kindFrom(`${ROLES_DIR}/${f}`, frontmatter, body);
	});
	assert.equal(new Set(kinds.map((k) => k.tool)).size, kinds.length);

	// the analyst: analyses and searches; reviews are the reviewer's
	const analyst = kinds.find((k) => k.name === "analyst")!;
	assert.equal(analyst.tool, "analyze");
	assert.equal(analyst.description, "Run 1-4 independent tasks on existing data and files (analyses, searches), " +
		"each by its own analyst (a separate pi with read, grep, find, ls and bash; all at once). " +
		"Only each analyst's summary comes back.");
	assert.equal(analyst.promptGuidelines.length, 3);
	assert.match(analyst.promptGuidelines[1], /^An analyze task must be complete on its own \(run uids, file paths, what to compute and report\): the analyst sees nothing else, and cannot ask you or the operator\.$/);
	assert.match(analyst.prompt, /^You are an analyst working for the GC method-development agent, one of up to\n4 running in parallel\./);
	assert.match(analyst.prompt, /\$LAB_AGENT_GATE_CAMPAIGN_DIR\/analysis\//);
	assert.ok(!/[{}]/.test(analyst.prompt + analyst.description + analyst.promptGuidelines.join("")));
	assert.equal(analyst.sessionsDir, "analysts");

	// the reviewer: one review per call
	const reviewer = kinds.find((k) => k.name === "reviewer")!;
	assert.equal(reviewer.tool, "review");
	assert.equal(reviewer.maxTasks, 1);
	assert.match(reviewer.prompt, /Keep one file for your review/);
	assert.match(reviewer.prompt, /stopped after 20 minutes, and\n  then that file is what the agent gets/);
	assert.ok(!/[{}]/.test(reviewer.prompt + reviewer.description + reviewer.promptGuidelines.join("")));
});

test("a kind's sessions are in the campaign's own sessions folder", () => {
	assert.equal(sessionsFolder("/scratch", "2026-11-16-hexane", ANALYST), "/scratch/sessions/2026-11-16-hexane/analysts");
	for (const bad of [undefined, "", "../x", ".hidden", "a/b"]) {
		assert.equal(sessionsFolder("/scratch", bad, ANALYST), null, String(bad));
	}
});
