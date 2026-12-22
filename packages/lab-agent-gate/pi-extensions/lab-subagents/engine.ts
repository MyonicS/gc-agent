/**
 * The subagent engine, with no pi imports so it can be tested without pi.
 * See index.ts. A kind of subagent is one file,
 * agent-instructions/roles/<name>.md, in the format of pi's agent files
 * (examples/extensions/subagent): a YAML header, then its instructions.
 * index.ts parses it with pi's parseFrontmatter; `kindFrom` checks it.
 */

export const OUTPUT_CAP_BYTES = 10_000;         // per subagent, in what the calling agent sees

/** One kind of subagent: one pi tool. Its model is the one models.toml's [roles] names. */
export interface Kind {
	name: string;                // the role, and one of them in the display and result ("analyst")
	tool: string;                // the pi tool the agent calls
	label: string;
	description: string;
	promptSnippet: string;
	promptGuidelines: string[];
	taskDescription: string;     // of one task, for the tool's parameters
	work: string;                // what they do, in the result's first line ("analyses")
	maxTasks: number;            // per call, all running at once
	timeoutMs: number;           // one still running then is killed
	tools: string[];             // pi's tools it gets, and no others
	sessionsDir: string;         // its sessions, under /scratch/sessions/
	filesHint: string;           // where else a failed one's work may be
	prompt: string;              // its instructions, appended to its system prompt (it gets no AGENTS.md)
}

const TEXT_FIELDS = ["description", "tool", "snippet", "task", "work", "sessions", "files_hint"] as const;
const NUMBER_FIELDS = ["max_tasks", "timeout_minutes"] as const;
const FIELDS = new Set<string>(["name", "tools", "guidelines", ...TEXT_FIELDS, ...NUMBER_FIELDS]);
const NAME = /^[a-z0-9-]+$/;

/**
 * A kind from its file's parsed header and body. Refuses a header that is not
 * exactly ours: a missing or unknown field (a `model` too: the operator names
 * it in models.toml), a name that is not the file's, a bad number or list.
 * {max_tasks} and {timeout_minutes} in the texts and the
 * instructions become the numbers, so each number is written once.
 */
export function kindFrom(file: string, header: Record<string, unknown>, body: string): Kind {
	const refuse = (what: string): never => {
		throw new Error(`${file}: ${what}`);
	};
	if (header.model !== undefined)
		refuse("no model here: the line for this role under [roles] in models.toml names it");
	for (const key of Object.keys(header)) if (!FIELDS.has(key)) refuse(`unknown field ${key}`);
	const stem = file.split("/").pop()!.replace(/\.md$/, "");
	if (header.name !== stem) refuse(`name must be ${JSON.stringify(stem)}, the file's name`);
	if (!NAME.test(stem)) refuse("the name may hold only a-z, 0-9 and -");

	const numbers: Record<string, number> = {};
	for (const key of NUMBER_FIELDS) {
		const n = header[key];
		if (typeof n !== "number" || !Number.isInteger(n) || n < 1) refuse(`${key} must be a whole number of at least 1`);
		numbers[key] = n as number;
	}
	const fill = (text: string) => text
		.replaceAll("{max_tasks}", String(numbers.max_tasks))
		.replaceAll("{timeout_minutes}", String(numbers.timeout_minutes));
	const texts: Record<string, string> = {};
	for (const key of TEXT_FIELDS) {
		const t = header[key];
		if (typeof t !== "string" || !t.trim()) refuse(`${key} must be a non-empty text`);
		texts[key] = fill((t as string).trim());
	}
	if (!NAME.test(texts.tool)) refuse("tool may hold only a-z, 0-9 and -");
	if (!NAME.test(texts.sessions)) refuse("sessions may hold only a-z, 0-9 and -");

	// tools as pi's agent files take them: "read, bash" or [read, bash]
	const raw = typeof header.tools === "string" ? header.tools.split(",") : header.tools;
	if (!Array.isArray(raw) || raw.some((t) => typeof t !== "string" || !t.trim()))
		refuse("tools must be a list of pi's tools");
	const tools = (raw as string[]).map((t) => t.trim());
	if (tools.length === 0) refuse("tools must be a list of pi's tools");

	const guidelines = header.guidelines;
	if (!Array.isArray(guidelines) || guidelines.length === 0 ||
		guidelines.some((g) => typeof g !== "string" || !g.trim()))
		refuse("guidelines must be a list of texts");
	const prompt = fill(body.trim());
	if (!prompt) refuse("no instructions after the header");

	return {
		name: stem,
		tool: texts.tool,
		label: texts.tool[0].toUpperCase() + texts.tool.slice(1),
		description: texts.description,
		promptSnippet: texts.snippet,
		promptGuidelines: (guidelines as string[]).map((g) => fill(g.trim())),
		taskDescription: texts.task,
		work: texts.work,
		maxTasks: numbers.max_tasks,
		timeoutMs: numbers.timeout_minutes * 60_000,
		tools,
		sessionsDir: texts.sessions,
		filesHint: texts.files_hint,
		prompt,
	};
}

/** What one subagent's calls used, summed over its turns (as pi's example shows it). */
export interface Usage {
	turns: number;
	input: number;
	output: number;
	cacheRead: number;
	cacheWrite: number;
	contextTokens: number;      // of its last turn
}

export interface Worker {
	task: string;
	state: "running" | "done" | "failed";
	messages: any[];      // pi AgentMessages from message_end events, in order
	stderr: string;
	error: string | null; // why it failed, if it did
	usage: Usage;
	model: string | null; // provider/id, from its first answer
}

export function newWorker(task: string): Worker {
	return {
		task, state: "running", messages: [], stderr: "", error: null, model: null,
		usage: { turns: 0, input: 0, output: 0, cacheRead: 0, cacheWrite: 0, contextTokens: 0 },
	};
}

export interface Models {
	roles: Record<string, string>;
	models: Record<string, { thinking: string | null }>;
	test: string | null; // models.toml's `test`: the model for checks and trials
}

/**
 * LAB_AGENT_GATE_MODELS, the agent's view of models.toml (gc-agent compose-env).
 * Unset: no roles, so no subagents. Malformed: refused.
 */
export function parseModels(text: string | undefined): Models {
	if (!text) return { roles: {}, models: {}, test: null };
	let view: any;
	try {
		view = JSON.parse(text);
	} catch {
		throw new Error("LAB_AGENT_GATE_MODELS is not JSON");
	}
	const roles = view?.roles ?? {}, models = view?.models ?? {};
	for (const [role, model] of Object.entries(roles))
		if (typeof model !== "string" || !(model in models))
			throw new Error(`LAB_AGENT_GATE_MODELS: role ${role}'s model ${JSON.stringify(model)} is not a model`);
	const testModel = view?.test ?? null;
	if (testModel !== null && !(typeof testModel === "string" && testModel in models))
		throw new Error(`LAB_AGENT_GATE_MODELS: the test model ${JSON.stringify(testModel)} is not a model`);
	return { roles, models, test: testModel };
}

/** The pi model and thinking level of a role, or null: the role has no model, so it is not offered. */
export function subagentModel(view: Models, role: string): { model: string; thinking: string | undefined } | null {
	const name = view.roles[role];
	if (!name) return null;
	return { model: `lab/${name}`, thinking: view.models[name].thinking ?? undefined };
}

/**
 * The model a subagent starts on, decided at its start from the chat's model
 * at that moment (pi's ctx.model): a chat on models.toml's `test` model runs
 * its subagents on `test` too, so a check never reaches the costly models;
 * any other chat, the role's model. null:
 * the role has no model.
 */
export function subagentModelFor(view: Models, role: string,
	chat: { provider?: string; id?: string } | undefined): { model: string; thinking: string | undefined } | null {
	const chosen = subagentModel(view, role);
	if (!chosen) return null;
	if (view.test && chat?.provider === "lab" && chat.id === view.test)
		return { model: `lab/${view.test}`, thinking: view.models[view.test].thinking ?? undefined };
	return chosen;
}

/** Why the call cannot run as given, or null if it can. */
export function invalid(kind: Kind, tasks: unknown): string | null {
	if (!Array.isArray(tasks) || tasks.length < 1 || tasks.length > kind.maxTasks)
		return `give 1 to ${kind.maxTasks} tasks`;
	if (tasks.some((t) => typeof t?.task !== "string" || !t.task.trim()))
		return "every task needs a non-empty `task` text";
	return null;
}

/**
 * Where a kind's sessions are kept: its `sessions:` folder inside the
 * campaign's own sessions folder, so they travel with the campaign and two
 * campaigns never share them. pi's `-c`
 * and the bridge list only the files directly in the campaign's folder, so a
 * subfolder is never taken for one of the agent's own chats. Null without a
 * campaign that is one folder name.
 */
export function sessionsFolder(scratch: string, campaign: string | undefined, kind: Kind): string | null {
	if (!campaign || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/.test(campaign)) return null;
	return `${scratch}/sessions/${campaign}/${kind.sessionsDir}`;
}

/** A session file's name for the subagent: its kind and its task's first line, shortened. */
export function sessionName(kind: Kind, task: string): string {
	return `${kind.name}: ${task.trim().split("\n")[0].slice(0, 60)}`;
}

/**
 * The pi command line for one subagent. Its session is kept in `sessionDir`,
 * named after its task, so its work can be read afterwards. `skill` is the
 * GC's description (the agent's `gc-instrument` skill), its only skill.
 */
export function childArgs(kind: Kind, task: string, sessionDir: string,
	skill: string | undefined, model: string, thinking?: string): string[] {
	const args = ["--mode", "json", "-p", "--session-dir", sessionDir, "--name", sessionName(kind, task),
		"--no-extensions", "--no-context-files", "--no-skills", "--no-prompt-templates",
		"--tools", kind.tools.join(","), "--model", model];
	if (skill) args.push("--skill", skill);
	if (thinking) args.push("--thinking", thinking);
	args.push("--append-system-prompt", kind.prompt, "--", `Task: ${task}`);
	return args;
}

/** Take one line of the subagent's JSON output (pi docs/json.md). */
export function handleLine(w: Worker, line: string): void {
	if (!line.trim()) return;
	let event: any;
	try {
		event = JSON.parse(line);
	} catch {
		return;
	}
	if (event?.type !== "message_end" || !event.message) return;
	w.messages.push(event.message);
	const m = event.message;
	if (m.role !== "assistant") return;
	w.usage.turns++;
	const u = m.usage;
	if (u) {
		w.usage.input += u.input || 0;
		w.usage.output += u.output || 0;
		w.usage.cacheRead += u.cacheRead || 0;
		w.usage.cacheWrite += u.cacheWrite || 0;
		w.usage.contextTokens = u.totalTokens || 0;
	}
	if (!w.model && m.model) w.model = m.provider ? `${m.provider}/${m.model}` : m.model;
	if (m.stopReason === "error" || m.stopReason === "aborted")
		w.error = m.errorMessage || `stopped: ${m.stopReason}`;
}

/**
 * Call `stop` when `signal` aborts, at once if it already has: an AbortSignal
 * never fires for a listener added after it aborted. Returns the function
 * that removes the listener, for when the subagent has ended.
 */
export function onAbort(signal: AbortSignal | undefined, stop: () => void): () => void {
	if (!signal) return () => {};
	if (signal.aborted) {
		stop();
		return () => {};
	}
	signal.addEventListener("abort", stop, { once: true });
	return () => signal.removeEventListener("abort", stop);
}

/** How long a subagent has after SIGTERM before SIGKILL. */
export const STOP_GRACE_MS = 5000;

/**
 * SIGTERM, then SIGKILL after `graceMs` unless the process has ended, by an
 * exit code or by a signal. (pi's subagent example checked `proc.killed`
 * until 1.5.1, which is true once a signal was sent, so a subagent that
 * ignored SIGTERM was never killed.)
 */
export function stopChild(proc: import("node:child_process").ChildProcess, graceMs = STOP_GRACE_MS): void {
	const running = () => proc.exitCode === null && proc.signalCode === null;
	if (!running()) return;
	proc.kill("SIGTERM");
	setTimeout(() => { if (running()) proc.kill("SIGKILL"); }, graceMs).unref();
}

/** Settle the subagent once its process has ended. */
export function finish(kind: Kind, w: Worker, exitCode: number, timedOut: boolean): void {
	if (timedOut) w.error = `timed out after ${kind.timeoutMs / 60_000} minutes`;
	else if (exitCode !== 0 && !w.error) w.error = w.stderr.trim().slice(-500) || `pi exited with ${exitCode}`;
	w.state = w.error ? "failed" : "done";
}

/** The subagent's last text reply. */
export function finalText(w: Worker): string {
	for (let i = w.messages.length - 1; i >= 0; i--) {
		const m = w.messages[i];
		if (m.role !== "assistant" || !Array.isArray(m.content)) continue;
		const text = m.content.filter((c: any) => c.type === "text").map((c: any) => c.text).join("\n").trim();
		if (text) return text;
	}
	return "";
}

/** The tool calls the subagent made, for the display. */
export function toolCalls(w: Worker): { name: string; args: any }[] {
	const calls: { name: string; args: any }[] = [];
	for (const m of w.messages) {
		if (m.role !== "assistant" || !Array.isArray(m.content)) continue;
		for (const c of m.content) if (c.type === "toolCall") calls.push({ name: c.name, args: c.arguments });
	}
	return calls;
}

/** A tool call as the display shows it: its name and the first line of its command or path. */
export interface CallLine {
	name: string;
	line: string;
}

export function callLines(w: Worker): CallLine[] {
	return toolCalls(w).map((c) => {
		const arg = c.name === "bash" ? c.args?.command : c.args?.path ?? JSON.stringify(c.args);
		return { name: c.name, line: String(arg ?? "").split("\n")[0].slice(0, PROGRESS_LINE) };
	});
}

/**
 * A worker as a running call's update shows it: no messages and no stderr,
 * only its last few calls. An update goes out while subagents stream, and
 * pi-bridge keeps the turn's events: with every message in each, two
 * analysts filled the agent's 16 GB in under three minutes.
 * The call's result keeps the whole workers.
 */
export interface Progress {
	task: string;
	state: Worker["state"];
	error: string | null;
	model: string | null;
	usage: Usage;
	calls: CallLine[];     // the last PROGRESS_CALLS
	ncalls: number;
}

const PROGRESS_CALLS = 3;
const PROGRESS_LINE = 200;

export function progressOf(w: Worker): Progress {
	const calls = callLines(w);
	return { task: w.task, state: w.state, error: w.error, model: w.model, usage: { ...w.usage },
		calls: calls.slice(-PROGRESS_CALLS), ncalls: calls.length };
}

/**
 * At most one call of `fn` per `ms`: `soon` sends now if the last was long
 * enough ago, else once when it is; `now` sends at once (a worker ended);
 * `cancel` drops a pending one (the call has returned).
 */
export function throttle(fn: () => void, ms: number, clock: () => number = Date.now) {
	let last = -Infinity;
	let timer: ReturnType<typeof setTimeout> | null = null;
	const cancel = () => {
		if (timer !== null) clearTimeout(timer);
		timer = null;
	};
	const now = () => {
		cancel();
		last = clock();
		fn();
	};
	const soon = () => {
		if (timer !== null) return;
		const wait = last + ms - clock();
		if (wait <= 0) now();
		else timer = setTimeout(now, wait);
	};
	return { soon, now, cancel };
}

export function capped(text: string, worker = "subagent", cap = OUTPUT_CAP_BYTES): string {
	const bytes = Buffer.byteLength(text, "utf8");
	if (bytes <= cap) return text;
	let cut = text.slice(0, cap);
	while (Buffer.byteLength(cut, "utf8") > cap) cut = cut.slice(0, -1);
	return `${cut}\n\n[cut: ${bytes - Buffer.byteLength(cut, "utf8")} more bytes; ask the ${worker} for a shorter summary]`;
}

/**
 * A failed subagent may still have done most of the work: its last text, its
 * session and the files it wrote survive a timeout (round-2 review, H12).
 */
function failedBody(kind: Kind, w: Worker): string {
	const last = finalText(w);
	return `failed: ${w.error}` +
		(last ? `\n\nIts last text before it stopped:\n${capped(last, kind.name)}` : "") +
		`\n\nIts work: the session "${sessionName(kind, w.task)}" in /scratch/sessions/$LAB_AGENT_GATE_CAMPAIGN/${kind.sessionsDir}/, ` +
		`${kind.filesHint}. Read them before you redo the task.`;
}

/** What the calling agent reads: each subagent's summary, or why it failed. */
export function resultText(kind: Kind, workers: Worker[]): string {
	const ok = workers.filter((w) => w.state === "done").length;
	const title = kind.name[0].toUpperCase() + kind.name.slice(1);
	const parts = workers.map((w, i) => {
		const body = w.state === "done" ? capped(finalText(w) || "(no summary)", kind.name) : failedBody(kind, w);
		return `### ${title} ${i + 1}: ${w.state}\nTask: ${w.task.slice(0, 200)}\n\n${body}`;
	});
	return `${ok}/${workers.length} ${kind.work} done\n\n${parts.join("\n\n---\n\n")}`;
}

function tokens(n: number): string {
	if (n < 1000) return String(n);
	if (n < 10_000) return `${(n / 1000).toFixed(1)}k`;
	if (n < 1_000_000) return `${Math.round(n / 1000)}k`;
	return `${(n / 1_000_000).toFixed(1)}M`;
}

/** One line of what a subagent used, for the display: "3 turns ↑12k ↓2.1k R10k lab/glm". */
export function usageLine(w: Pick<Worker, "usage" | "model">): string {
	const u = w.usage, parts: string[] = [];
	if (u.turns) parts.push(`${u.turns} turn${u.turns > 1 ? "s" : ""}`);
	if (u.input) parts.push(`↑${tokens(u.input)}`);
	if (u.output) parts.push(`↓${tokens(u.output)}`);
	if (u.cacheRead) parts.push(`R${tokens(u.cacheRead)}`);
	if (u.cacheWrite) parts.push(`W${tokens(u.cacheWrite)}`);
	if (u.contextTokens) parts.push(`ctx:${tokens(u.contextTokens)}`);
	if (w.model) parts.push(w.model);
	return parts.join(" ");
}
