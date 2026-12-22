/**
 * The chat's rows from pi's session entries and the bridge's live events.
 * Plain TypeScript, no React, so
 * `node --test` checks it as the terminal chat's logic.ts is checked.
 *
 * Two sources, one list:
 * - the session file's entries (the history, read through the backend's
 *   file reader, the latest part first, earlier parts as you scroll);
 * - live events: each `message_end` is the same message as the entry pi
 *   writes, so it joins the list (one key per message: its role and its
 *   timestamp, so a message seen in both is shown once); the message being
 *   written is drawn from `message_start` / `message_update`; the tool calls
 *   running from `tool_execution_*`.
 */

export interface Message {
	role: string;
	content?: unknown;
	timestamp?: number;
	toolCallId?: string;
	toolName?: string;
	isError?: boolean;
	details?: any;
	stopReason?: string;
	errorMessage?: string;
	model?: string;
}

/** An entry of the session file (only the kinds the chat draws). */
export interface Entry {
	type: string;
	id?: string;
	timestamp?: string;
	message?: Message;
	summary?: string;
	tokensBefore?: number;
	auto?: boolean;          // a compaction pi started by itself (seen live; its file doesn't keep the reason)
}

export interface Worker {
	task?: string;
	state?: string;
	summary?: string;
	error?: string;
}

export interface Step {
	toolCallId: string;
	name: string;
	args: any;
	result?: string;
	isError?: boolean;
	done: boolean;
	workers?: Worker[];
}

export type Row =
	| { kind: "user"; key: string; text: string; ts?: number }
	| { kind: "assistant"; key: string; text: string; thinking: string[]; ts?: number; streaming: boolean; error?: string }
	| { kind: "steps"; key: string; steps: Step[] }
	| { kind: "subagents"; key: string; step: Step }
	| { kind: "question"; key: string; toolCallId: string; args: any; result?: string; done: boolean }
	| { kind: "figure"; key: string; mimeType: string; data: string; toolCallId: string }
	| { kind: "chip"; key: string; path: string; action: string }
	| { kind: "compaction"; key: string; summary: string; tokensBefore?: number; auto?: boolean }
	| { kind: "divider"; key: string; text: string }
	| { kind: "journal"; key: string; label: string; text: string; by?: string; ts?: number }
	| { kind: "plot"; key: string; path: string; ts: number };

/** How the chat shows the agent's work: its thinking (hidden, folded, open) and its steps (folded, open). */
export type Fold = "hidden" | "folded" | "open";
export interface View {
	thinking: Fold;
	steps: Exclude<Fold, "hidden">;
}
export const FOLDED: View = { thinking: "folded", steps: "folded" };

/** One block of the message being written. */
interface Block {
	type: "text" | "thinking" | "toolCall";
	text: string;
}

export interface Streaming {
	blocks: Block[];
	ts: number;
}

/** A message's text blocks, joined. */
export function textOf(content: unknown): string {
	if (typeof content === "string") return content;
	if (!Array.isArray(content)) return "";
	return content.filter((b: any) => b && b.type === "text" && typeof b.text === "string")
		.map((b: any) => b.text).join("\n");
}

function thinkingOf(content: unknown): string[] {
	if (!Array.isArray(content)) return [];
	return content.filter((b: any) => b && b.type === "thinking" && typeof b.thinking === "string" && b.thinking.trim())
		.map((b: any) => b.thinking);
}

function toolCallsOf(content: unknown): { id: string; name: string; arguments: any }[] {
	if (!Array.isArray(content)) return [];
	return content.filter((b: any) => b && b.type === "toolCall" && typeof b.id === "string");
}

/** A message's key: one per message, the same in the history and live. Tool
 * results that ran in parallel can have one timestamp: their call tells them apart. */
export function messageKey(m: Message, fallback: string): string {
	if (m.timestamp === undefined) return fallback;
	return m.toolCallId ? `${m.role}:${m.timestamp}:${m.toolCallId}` : `${m.role}:${m.timestamp}`;
}

/** The tools that write a file: their calls become a chip ("updated spec.md"). */
const WRITES: Record<string, string> = { write: "wrote", edit: "updated" };

/** Where a path is relative to the campaign folder, or null if outside it. */
export function inCampaign(path: string, campaignDir: string | null): string | null {
	if (typeof path !== "string" || !path) return null;
	if (!path.startsWith("/")) return path.replace(/^\.\//, "");
	if (campaignDir && path.startsWith(campaignDir + "/")) return path.slice(campaignDir.length + 1);
	return null;
}

/**
 * The chat's rows. `entries` in order (the history, then each live
 * message_end appended); `streaming` the message being written; `running`
 * the tool calls still going (their partial results); `campaignDir` the
 * campaign's folder as the agent sees it, for the file chips.
 */
export function buildRows(entries: Entry[], streaming: Streaming | null, running: Map<string, Step>,
	campaignDir: string | null = null): Row[] {
	const rows: Row[] = [];
	const results = new Map<string, Message>();
	for (const e of entries) {
		if (e.type === "message" && e.message?.role === "toolResult" && e.message.toolCallId) {
			results.set(e.message.toolCallId, e.message);
		}
	}
	let steps: Extract<Row, { kind: "steps" }> | null = null;
	const endSteps = () => { steps = null; };

	const addStep = (call: { id: string; name: string; arguments: any }, key: string) => {
		const result = results.get(call.id);
		const live = running.get(call.id);
		if (call.name === "ask_operator") {
			endSteps();
			rows.push({ kind: "question", key: `q:${call.id}`, toolCallId: call.id, args: call.arguments ?? live?.args,
				result: result ? textOf(result.content) : undefined, done: !!result });
			return;
		}
		const step: Step = {
			toolCallId: call.id, name: call.name, args: call.arguments ?? live?.args,
			result: result ? textOf(result.content) : live?.result,
			isError: result ? !!result.isError : live?.isError, done: !!result,
			workers: (result?.details?.workers ?? live?.workers) as Worker[] | undefined,
		};
		if (call.name in SUBAGENTS || step.workers?.length) {
			// subagents get a row of their own, never folded into the steps
			endSteps();
			rows.push({ kind: "subagents", key: `sub:${call.id}`, step });
			return;
		}
		if (!steps) {
			steps = { kind: "steps", key: `steps:${key}`, steps: [] };
			rows.push(steps);
		}
		(steps as Extract<Row, { kind: "steps" }>).steps.push(step);
		const verb = WRITES[call.name];
		const where = verb ? inCampaign(call.arguments?.path, campaignDir) : null;
		if (verb && where && result && !result.isError) {
			endSteps();
			rows.push({ kind: "chip", key: `chip:${call.id}`, path: where, action: verb });
		}
		if (result && Array.isArray(result.content)) {
			result.content.forEach((b: any, i: number) => {
				if (b?.type === "image" && typeof b.data === "string") {
					endSteps();
					rows.push({ kind: "figure", key: `fig:${call.id}:${i}`, mimeType: b.mimeType, data: b.data, toolCallId: call.id });
				}
			});
		}
	};

	entries.forEach((e, i) => {
		const key = e.id ?? `${e.type}:${i}`;
		if (e.type === "compaction") {
			endSteps();
			rows.push({ kind: "compaction", key: `c:${key}`, summary: e.summary ?? "", tokensBefore: e.tokensBefore, auto: e.auto });
			return;
		}
		if (e.type === "divider") {
			endSteps();
			rows.push({ kind: "divider", key: `d:${key}`, text: e.summary ?? "" });
			return;
		}
		const m = e.message;
		if (e.type !== "message" || !m) return;
		const mkey = messageKey(m, key);
		if (m.role === "user") {
			endSteps();
			const text = textOf(m.content);
			if (text.trim()) rows.push({ kind: "user", key: mkey, text, ts: m.timestamp });
		} else if (m.role === "assistant") {
			const text = textOf(m.content);
			const thinking = thinkingOf(m.content);
			const error = m.stopReason === "error" ? (m.errorMessage || "the model answered with an error") : undefined;
			if (text.trim() || thinking.length || error) {
				endSteps();
				rows.push({ kind: "assistant", key: mkey, text, thinking, ts: m.timestamp, streaming: false, error });
			}
			for (const call of toolCallsOf(m.content)) addStep(call, mkey);
		}
	});

	if (streaming) {
		const text = streaming.blocks.filter((b) => b.type === "text").map((b) => b.text).join("");
		const thinking = streaming.blocks.filter((b) => b.type === "thinking" && b.text.trim()).map((b) => b.text);
		if (text || thinking.length) {
			endSteps();
			rows.push({ kind: "assistant", key: `streaming:${streaming.ts}`, text, thinking, ts: streaming.ts, streaming: true });
		}
	}
	// a tool call that started and isn't in any message yet (its message is still being written)
	const seen = new Set<string>();
	for (const r of rows) {
		if (r.kind === "steps") r.steps.forEach((s) => seen.add(s.toolCallId));
		if (r.kind === "subagents") seen.add(r.step.toolCallId);
		if (r.kind === "question") seen.add(r.toolCallId);
	}
	for (const step of running.values()) {
		if (seen.has(step.toolCallId)) continue;
		addStep({ id: step.toolCallId, name: step.name, arguments: step.args }, `live:${step.toolCallId}`);
	}
	return rows;
}

/**
 * The live part of a chat: the message being written and the tool calls
 * running, from the bridge's events; each finished message is handed to
 * `onMessage` (it joins the entries).
 */
export class Live {
	streaming: Streaming | null = null;
	running = new Map<string, Step>();

	apply(event: any, onMessage: (m: Message) => void): void {
		switch (event?.type) {
			case "message_start":
				if (event.message?.role === "assistant") this.streaming = { blocks: [], ts: event.message.timestamp ?? Date.now() };
				break;
			case "message_update": {
				const e = event.assistantMessageEvent;
				if (!this.streaming || !e) break;
				const i = e.contentIndex ?? 0;
				const kind = e.type?.startsWith("thinking") ? "thinking" : e.type?.startsWith("toolcall") ? "toolCall" : "text";
				if (!this.streaming.blocks[i]) this.streaming.blocks[i] = { type: kind, text: "" };
				if (e.type === "text_delta" || e.type === "thinking_delta") this.streaming.blocks[i].text += e.delta ?? "";
				if (e.type === "text_end" && typeof e.content === "string") this.streaming.blocks[i].text = e.content;
				if (e.type === "thinking_end" && typeof e.content === "string") this.streaming.blocks[i].text = e.content;
				break;
			}
			case "message_end":
				if (event.message?.role === "assistant") this.streaming = null;
				if (event.message) onMessage(event.message);
				break;
			case "tool_execution_start":
				this.running.set(event.toolCallId, { toolCallId: event.toolCallId, name: event.toolName, args: event.args, done: false });
				break;
			case "tool_execution_update": {
				const step = this.running.get(event.toolCallId);
				if (step) {
					step.result = textOf(event.partialResult?.content);
					step.workers = event.partialResult?.details?.workers ?? step.workers;
				}
				break;
			}
			case "tool_execution_end":
				this.running.delete(event.toolCallId);
				break;
		}
	}

	/** The turn in progress as the bridge's hello gives it. */
	fromTurn(turn: any[], tools: any[]): void {
		this.streaming = null;
		this.running.clear();
		for (const t of tools ?? []) this.apply(t, () => {});
		for (const e of turn ?? []) if (e?.type !== "tool_execution_start" || !this.running.has(e.toolCallId)) this.apply(e, () => {});
	}

	reset(): void {
		this.streaming = null;
		this.running.clear();
	}
}

/** The entries list with live messages added, each once (by its key). */
export function addMessage(entries: Entry[], m: Message): Entry[] {
	const key = messageKey(m, "");
	if (key && entries.some((e) => e.message && messageKey(e.message, "-") === key)) return entries;
	return [...entries, { type: "message", message: m }];
}

/**
 * History entries before what is shown, each once: a message by its key (it
 * may have come live, without the entry's id), a compaction by its id or its
 * summary (one seen live has no id, and keeps what only the live event said:
 * that pi started it), any other entry by its id. The history is read again
 * after a reconnect.
 */
export function prepend(earlier: Entry[], entries: Entry[]): Entry[] {
	const keys = new Set(entries.filter((e) => e.message).map((e) => messageKey(e.message!, "-")));
	const ids = new Set(entries.map((e) => e.id).filter((id) => id !== undefined));
	const summaries = new Set(entries.filter((e) => e.type === "compaction" && e.id === undefined).map((e) => e.summary));
	const fresh = (e: Entry) => (e.message ? !keys.has(messageKey(e.message, "+"))
		: e.type === "compaction" && summaries.has(e.summary) ? false
		: e.id === undefined || !ids.has(e.id));
	return [...earlier.filter(fresh), ...entries];
}

/**
 * The history's latest page, read again (after a reconnect), with what is
 * shown: the parts shown from before the page, then the page, each entry as
 * it was shown if it was; a divider seen live stays behind the entry it
 * followed, and a message newer than the page comes last. When nothing shown
 * is in the page (many messages were missed), what is older goes: "Earlier
 * parts" reads it again.
 */
export function latestPage(page: Entry[], shown: Entry[]): Entry[] {
	const keyOf = (e: Entry): string | null => (e.message ? messageKey(e.message, "") || null
		: e.type === "compaction" ? `compaction:${e.summary}` : e.id !== undefined ? `id:${e.id}` : null);
	const inPage = new Set(page.map(keyOf).filter((k) => k !== null));
	const asShown = new Map<string, Entry>();
	const behind = new Map<string, Entry[]>();
	const last: Entry[] = [];
	const newest = Math.max(0, ...page.map((e) => e.message?.timestamp ?? 0));
	const first = shown.findIndex((e) => inPage.has(keyOf(e)!));
	let after: string | null = null;
	for (const e of first < 0 ? shown : shown.slice(first)) {
		const key = keyOf(e);
		if (key !== null && inPage.has(key)) {
			asShown.set(key, e);
			after = key;
		} else if (e.message) {
			if ((e.message.timestamp ?? Infinity) > newest) last.push(e);
		} else if (after !== null) behind.set(after, [...(behind.get(after) ?? []), e]);
		else if (e.id === undefined) last.push(e);
	}
	return [...(first > 0 ? shown.slice(0, first) : []),
		...page.flatMap((e) => {
			const key = keyOf(e);
			return key === null ? [e] : [asShown.get(key) ?? e, ...(behind.get(key) ?? [])];
		}), ...last];
}

/**
 * What a chat opened now needs of the message being written (the snapshot's
 * `turn`), kept up by each event as the backend keeps it (bridges.py): the
 * events since the last message_end, of a tool's updates only the newest.
 */
export function nextTurn(turn: any[], e: any): any[] {
	switch (e?.type) {
		case "message_end":
		case "session_changed":
			return [];
		case "bridge_state":
			return e.state === "running" ? turn : [];
		case "tool_execution_update":
			return [...turn.filter((r) => !(r.type === e.type && r.toolCallId === e.toolCallId)), e];
		case "message_start":
		case "message_update":
		case "tool_execution_start":
		case "tool_execution_end":
			turn.push(e);           // in place: a reply is thousands of updates
			return turn;
		default:
			return turn;
	}
}

/**
 * The tools that start subagents (lab-subagents, one per kind in
 * agent-instructions/roles/), and what one of theirs is called.
 */
export const SUBAGENTS: Record<string, string> = { analyze: "analyst", review: "reviewer" };

/**
 * A subagent call's workers: from its updates and its result, or, before the
 * first update, its tasks (lab-subagents starts them all at once).
 */
export function workersOf(step: Step): Worker[] {
	if (step.workers?.length) return step.workers;
	const tasks = Array.isArray(step.args?.tasks) ? step.args.tasks : [];
	return tasks.map((t: any) => ({ task: typeof t?.task === "string" ? t.task : undefined, state: step.done ? undefined : "running" }));
}

/** "2 analysts at work, 1 done", "1 reviewer, done", "3 analysts, 2 done, 1 failed". */
export function subagentsLine(step: Step): string {
	const workers = workersOf(step);
	const one = SUBAGENTS[step.name] ?? "subagent";
	const n = workers.length;
	const done = workers.filter((w) => w.state === "done").length;
	const failed = workers.filter((w) => w.state === "failed").length;
	const head = `${n || "no"} ${n === 1 ? one : one + "s"}${step.done ? "" : " at work"}`;
	if (step.done && n === 1) return `${head}, ${workers[0].state ?? "ended"}`;
	const parts = [head];
	if (done || !step.done) parts.push(`${done} done`);
	if (failed) parts.push(`${failed} failed`);
	return parts.join(", ");
}

export type Filter = "everything" | "conversation" | "decisions";

/** The filter of long campaigns: everything; the conversation without the
 * steps; the decisions only (the journal's DECISION lines and the questions). */
export function filterRows(rows: Row[], filter: Filter): Row[] {
	if (filter === "everything") return rows;
	if (filter === "conversation") return rows.filter((r) => r.kind !== "steps" && r.kind !== "chip");
	return rows.filter((r) => (r.kind === "journal" && r.label === "DECISION") || r.kind === "question");
}

/** Journal lines the chat shows among its rows: decisions, phases, notes and answers. */
export const JOURNAL_LABELS = ["DECISION", "PHASE", "ANSWER", "MODEL"];

/**
 * A journal entry as a row of the chat, or null. `name` gives a model's label
 * for its short name: the journal keeps "MODEL: glm, no thinking", the divider
 * says "Anna: the model GLM-5.3-flash, no thinking".
 */
export function journalRow(entry: { seq: number; ts: string; author: string; text: string; by?: string },
	name: (id: string) => string = (id) => id): Row | null {
	const label = JOURNAL_LABELS.find((l) => entry.text.startsWith(`${l}:`) || entry.text.startsWith(`${l} `));
	if (label === "PHASE") return { kind: "divider", key: `j:${entry.seq}`, text: entry.text.slice(label.length + 1).trim() };
	// a switch of the model from the page: "Anna: the model glm, thinking off"
	if (label === "MODEL") {
		const [id, ...rest] = entry.text.slice(label.length + 1).trim().split(",");
		const said = [name(id.trim()), ...rest].join(",");
		return { kind: "divider", key: `j:${entry.seq}`, text: `${entry.by ?? "someone"}: the model ${said}` };
	}
	if (label) return { kind: "journal", key: `j:${entry.seq}`, label, text: entry.text.slice(label.length + 1).trim(), by: entry.by, ts: Date.parse(entry.ts) };
	if (entry.author === "human") return { kind: "journal", key: `j:${entry.seq}`, label: "NOTE", text: entry.text, by: entry.by, ts: Date.parse(entry.ts) };
	return null;
}

/**
 * A figure the agent saved (any image in the campaign's folder, as Figures
 * has them), as a thumbnail among the rows, at
 * the time it was saved; only those within the chat's time (`from` to
 * `to`, ms; `to` null for the live chat, which goes on). One over the cap
 * is left out: Figures names it as too large.
 */
export function plotRows(files: { path: string; kind: string; modified: number; too_large?: boolean }[], from: number,
	to: number | null): Row[] {
	return files.filter((f) => f.kind === "image" && !f.too_large)
		.map((f) => ({ kind: "plot" as const, key: `p:${f.path}`, path: f.path, ts: f.modified * 1000 }))
		.filter((r) => r.ts >= from && (to === null || r.ts <= to))
		.sort((a, b) => a.ts - b.ts);
}

/** Rows and journal rows merged by time; a row without a time keeps its place. */
export function mergeJournal(rows: Row[], journal: Row[]): Row[] {
	if (!journal.length) return rows;
	const out: Row[] = [];
	let j = 0;
	const tsOf = (r: Row) => ("ts" in r && typeof r.ts === "number" ? r.ts : undefined);
	for (const r of rows) {
		const t = tsOf(r);
		while (t !== undefined && j < journal.length && (tsOf(journal[j]) ?? 0) <= t) out.push(journal[j++]);
		out.push(r);
	}
	while (j < journal.length) out.push(journal[j++]);
	return out;
}

/** A compaction pi started by itself, not asked for: its context reached the threshold, or overflowed. */
export function autoCompaction(reason: unknown): boolean {
	return reason === "threshold" || reason === "overflow";
}

/** The compaction's divider: "context auto-compacted (144k tokens summarized)". */
export function compactionLine(row: { tokensBefore?: number; auto?: boolean }): string {
	return `context ${row.auto ? "auto-compacted" : "compacted"}`
		+ (row.tokensBefore ? ` (${Math.round(row.tokensBefore / 1000)}k tokens summarized)` : "");
}

/** The key of the agent's latest message (finished, with text), which shows when it came; null if none. */
export function lastAgentKey(rows: Row[]): string | null {
	for (let i = rows.length - 1; i >= 0; i--) {
		const r = rows[i];
		if (r.kind === "assistant" && !r.streaming && r.text.trim() && r.ts) return r.key;
	}
	return null;
}

/** When a message came, as a chat app says it: "14:10" today, "18 Nov, 14:10" before. */
export function messageTime(ts: number, now: number = Date.now()): string {
	const d = new Date(ts);
	if (Number.isNaN(d.getTime())) return "";
	const time = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
	if (d.toDateString() === new Date(now).toDateString()) return time;
	return `${d.getDate()} ${d.toLocaleString("en-GB", { month: "short" })}, ${time}`;
}
