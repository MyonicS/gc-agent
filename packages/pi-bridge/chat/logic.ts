/**
 * The logic of `pi-bridge chat`, with no terminal: what it draws from the
 * bridge's records, and what it sends back (packages/pi-bridge/protocol.md).
 * draw.ts draws the chat with pi's own components,
 * chat.ts puts it on the screen with pi-tui; test/chat.test.ts
 * tests this file with plain `node --test`.
 *
 * The chat runs as root in the agent's container and draws what the agent
 * wrote, so every string that comes from the bridge goes through clean()
 * before anything else looks at it (receiveLine): no escape sequence the
 * agent wrote reaches pi's components or the terminal. The chat adds only
 * its own, for colours.
 */

import { MAX_ANSWER, mmss, TYPE_SOMETHING } from "../../lab-agent-gate/pi-extensions/lab-agent-ask/logic.ts";

// --- what the agent wrote can't control the terminal -----------------------------------------

// An escape sequence: CSI (colours, cursor moves, clearing), then OSC, DCS, SOS, PM and APC
// (a window title, OSC 52 the clipboard), each up to BEL or ST, then any other two-character
// escape; and their one-byte C1 forms. Removed whole, so that no payload is left as text.
const SEQUENCE = new RegExp([
	"\\x1b\\[[0-?]*[ -/]*[@-~]",
	"\\x9b[0-?]*[ -/]*[@-~]",
	"(?:\\x1b[\\]PX^_]|[\\x90\\x98\\x9d\\x9e\\x9f])[^\\x07\\x1b\\x9c]*(?:\\x07|\\x1b\\\\|\\x9c)",
	"\\x1b[ -~]",
].join("|"), "g");

// Every control character but the newline (C0, DEL, C1: ESC among them), and the format
// characters (bidi overrides, zero-width spaces), which can make text read other than it is.
const CONTROL = /[\p{Cc}\p{Cf}]/gu;

/** Text from the bridge, safe to draw: no escape sequence and no control character but `\n`. */
export function clean(text: string): string {
	return text
		.replace(/\r\n?|[\u2028\u2029]/g, "\n")
		.replace(/\t/g, "  ")
		.replace(SEQUENCE, "")
		.replace(CONTROL, (c) => (c === "\n" ? c : ""));
}

/** A record from the bridge with every string in it cleaned, at any depth. */
export function cleanRecord(value: unknown): unknown {
	if (typeof value === "string") return clean(value);
	if (Array.isArray(value)) return value.map(cleanRecord);
	if (value !== null && typeof value === "object") {
		return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, cleanRecord(v)]));
	}
	return value;
}

// --- what is drawn ---------------------------------------------------------------------------

type Rec = Record<string, any>;

/**
 * One entry of the chat, in the shape pi's components take. `rev` goes up
 * with every change, so the drawing knows which components to update.
 */
export type Item = { rev: number } & (
	| { kind: "you"; text: string }
	/** A reply: pi's assistant message, its text, thinking and tool calls; built from the deltas while it streams. */
	| { kind: "agent"; message: Rec; streaming: boolean }
	/** A tool call: its arguments, then its result (partial while it runs). */
	| { kind: "tool"; id: string; name: string; args: Rec; started: boolean; result: Rec | null; partial: boolean; isError: boolean }
	| { kind: "compaction"; summary: string; tokensBefore: number }
	| { kind: "info" | "error"; text: string });

export type ItemKind = Item["kind"];
type ToolItem = Extract<Item, { kind: "tool" }>;
type AgentItem = Extract<Item, { kind: "agent" }>;

/** ask_operator's arguments, as the card draws them. */
export interface AskArgs {
	mode: string;
	header: string;
	question: string;
	options: { label: string; description?: string }[];
	recommended?: number;
}

/** A question from ask_operator, drawn from its tool call. */
export interface Card {
	toolCallId: string;
	ask: AskArgs;
	/** The dialog to answer, or null while there is none (after a hold, until it reopens). */
	dialogId: string | null;
	/** When the agent takes its recommendation, in epoch ms; null: no clock. */
	deadline: number | null;
	/** The option selected, 0-based; `ask.options.length` is free text. */
	index: number;
	/** Writing free text. */
	editing: boolean;
	/** This chat sent "hold". */
	held: boolean;
	/** An answer given while no dialog was open, sent when it reopens. */
	waiting: Rec | null;
}

/** A list to choose from: a question that isn't ask_operator's, /resume, /model, a confirmation. */
export interface Choice {
	title: string;
	items: { value: string; label: string; description?: string }[];
	/** The value chosen, or undefined for Esc. */
	choose(value: string | undefined): void;
}

/** A line of text to type: an extension's input or editor dialog. */
export interface Entry {
	title: string;
	prefill: string;
	/** The text, or undefined for Esc. */
	submit(value: string | undefined): void;
}

/** What the bottom of the screen shows. */
export type Bottom =
	| { kind: "prompt" }
	| { kind: "card"; card: Card }
	| { kind: "choice"; choice: Choice }
	| { kind: "entry"; entry: Entry };

export type CardKey = "up" | "down" | "enter" | "escape" | "other";

/** Items kept; older ones are dropped. */
const MAX_ITEMS = 2000;

export const HELP = "Enter sends; while the agent works it steers. Esc aborts the turn. " +
	"/new a new chat, /resume another chat, /model the model, /compact [instructions] compacts the chat, " +
	"/quit leaves pi running. Ctrl+T shows or hides the thinking, Ctrl+O opens or folds the tools' output. " +
	"In a question: arrows and Enter choose, Esc closes it without an answer.";

/** The question's tool call and deadline, from its dialog's title, or null. */
export function askTitle(title: unknown): { toolCallId: string; deadline: number | null } | null {
	if (typeof title !== "string") return null;
	let data: unknown;
	try {
		data = JSON.parse(title);
	} catch {
		return null;
	}
	if (data === null || typeof data !== "object") return null;
	const { ask_operator: toolCallId, deadline } = data as Rec;
	if (typeof toolCallId !== "string") return null;
	if (deadline !== null && typeof deadline !== "number") return null;
	return { toolCallId, deadline };
}

/** ask_operator's arguments, if they are what the card needs, or null. */
export function askArgs(args: unknown): AskArgs | null {
	if (args === null || typeof args !== "object") return null;
	const a = args as Rec;
	if (typeof a.header !== "string" || typeof a.question !== "string" || !Array.isArray(a.options)) return null;
	if (!a.options.every((o: Rec) => o && typeof o.label === "string" &&
		(o.description === undefined || typeof o.description === "string"))) return null;
	const recommended = Number.isInteger(a.recommended) ? a.recommended : undefined;
	return { mode: String(a.mode), header: a.header, question: a.question, options: a.options, recommended };
}

/** The text of a message's content: a string, or its text blocks. */
export function textOf(content: unknown): string {
	if (typeof content === "string") return content;
	if (!Array.isArray(content)) return "";
	return content.filter((b) => b?.type === "text" && typeof b.text === "string").map((b) => b.text).join("\n");
}

/** "2026-11-14 10:00" from an ISO time. */
function minute(iso: unknown): string {
	return typeof iso === "string" ? iso.slice(0, 16).replace("T", " ") : "";
}

/** A token count in a few characters: 950, 1.2k, 60k. */
export function tokens(n: number): string {
	if (n < 1000) return String(Math.round(n));
	if (n < 10_000) return `${(n / 1000).toFixed(1)}k`;
	return `${Math.round(n / 1000)}k`;
}

/** The agent's latest reply (finished, with text), which shows when it came, as the page does; null if none. */
export function lastAgentItem(items: readonly Item[]): AgentItem | null {
	for (let i = items.length - 1; i >= 0; i--) {
		const item = items[i];
		if (item.kind === "agent" && !item.streaming && textOf(item.message.content).trim()
			&& typeof item.message.timestamp === "number") return item;
	}
	return null;
}

/** When a message came, as a chat app says it: "14:10" today, "18 Nov, 14:10" before. */
export function messageTime(ts: number, now: number): string {
	const d = new Date(ts);
	if (Number.isNaN(d.getTime())) return "";
	const time = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
	if (d.toDateString() === new Date(now).toDateString()) return time;
	return `${d.getDate()} ${d.toLocaleString("en-GB", { month: "short" })}, ${time}`;
}

// --- the chat --------------------------------------------------------------------------------

/**
 * The chat's state, built from the bridge's records. `send` writes a record
 * to the bridge; `now` is the clock (the tests set it).
 */
export class ChatModel {
	readonly by: string;
	private readonly send: (record: Rec) => void;
	private readonly now: () => number;

	items: Item[] = [];
	state = "connecting";
	campaign = "";
	session: Rec | null = null;
	/** The agent is working: Enter steers, Esc aborts. */
	streaming = false;
	/** pi is compacting the chat. */
	compacting = false;
	/** The questions open, by tool call. */
	cards = new Map<string, Card>();
	/** A list this chat opened (/resume, /model, a confirmation), shown before anything else. */
	choice: Choice | null = null;
	/** The footer's sources: pi's get_session_stats and get_state, or null until they answer. */
	stats: Rec | null = null;
	piState: Rec | null = null;

	/** The other extensions' dialogs, by id, shown one at a time. */
	private dialogs = new Map<string, Choice | Entry>();
	/** tool_execution_start of each tool call running, by id: what a card is drawn from. */
	private tools = new Map<string, Rec>();
	/** The item drawn for each tool call. */
	private toolItems = new Map<string, ToolItem>();
	/** The events since the last message_end, as the bridge keeps them. */
	private turn: Rec[] = [];
	/** False until the history has arrived: live events are kept in `turn`, not drawn. */
	private historyLoaded = false;
	private historyRequest = 0;
	/** The agent's message being written. */
	private agentItem: AgentItem | null = null;
	private replies = new Map<string, (reply: Rec) => void>();
	private ids = 0;

	constructor(by: string, send: (record: Rec) => void, now: () => number = Date.now) {
		this.by = by;
		this.send = send;
		this.now = now;
	}

	/** One line from the bridge. Everything in it is cleaned first. */
	receiveLine(line: string): void {
		let record: unknown;
		try {
			record = JSON.parse(line);
		} catch {
			return;
		}
		if (record === null || typeof record !== "object" || Array.isArray(record)) return;
		this.receive(cleanRecord(record) as Rec);
	}

	/** What the bottom of the screen shows: this chat's own list first, then a question. */
	bottom(): Bottom {
		if (this.choice) return { kind: "choice", choice: this.choice };
		const card = this.cards.values().next().value;
		if (card) return { kind: "card", card };
		const dialog = this.dialogs.values().next().value;
		if (dialog) return "items" in dialog ? { kind: "choice", choice: dialog } : { kind: "entry", entry: dialog };
		return { kind: "prompt" };
	}

	/**
	 * The footer: the context used, the model and its thinking level. Right
	 * after a compaction pi doesn't know the context used until the next
	 * reply, so the footer says so rather than 0.
	 */
	footer(): string {
		const parts: string[] = [];
		const usage = this.stats?.contextUsage;
		if (this.compacting) parts.push("compacting the chat");
		else if (usage && typeof usage.tokens === "number" && typeof usage.contextWindow === "number") {
			const percent = typeof usage.percent === "number" ? ` (${Math.round(usage.percent)}%)` : "";
			parts.push(`context ${tokens(usage.tokens)} of ${tokens(usage.contextWindow)}${percent}`);
		} else if (usage && usage.tokens === null) parts.push("context: after compaction, known after the next reply");
		const model = this.piState?.model;
		if (model?.provider && model?.id) parts.push(`${model.provider}/${model.id}`);
		// a level only where pi sets one (models.toml's `thinking`); for any other model pi reports
		// "off", which only means it sends no level: the model may think by its own default
		if (model?.reasoning === true && this.piState?.thinkingLevel) parts.push(`thinking ${this.piState.thinkingLevel}`);
		return parts.join("   ");
	}

	// ---- from the bridge ----------------------------------------------------------------------

	private receive(r: Rec): void {
		const reply = typeof r.id === "string" && ["response", "sessions", "pong", "refused"].includes(r.type)
			? this.replies.get(r.id) : undefined;
		if (reply) {
			this.replies.delete(r.id);
			if (r.type === "refused") return this.error(`refused: ${r.reason}`);
			return reply(r);
		}
		switch (r.type) {
			case "hello":
				return this.hello(r);
			case "refused":
				return r.command === "extension_ui_response"
					? this.info(`that answer was not passed on: ${r.reason}`)
					: this.error(`refused: ${r.reason}`);
			case "bridge_state":
				return this.bridgeState(r);
			case "session_changed":
				return this.sessionChanged(r.session);
			case "dialog_closed":
				return this.dialogClosed(r);
			case "extension_ui_request":
				return this.openDialog(r);
			case "response":
			case "sessions":
			case "pong":
				return;
			default:
				return this.event(r);
		}
	}

	private hello(r: Rec): void {
		this.state = r.bridge?.state ?? "";
		this.campaign = r.bridge?.campaign ?? "";
		this.reset(r.session ?? null);
		this.compacting = r.bridge?.compacting === true;
		for (const tool of r.tools ?? []) this.tools.set(tool.toolCallId, tool);
		this.turn = [...(r.turn ?? [])];
		for (const { request, tool } of r.dialogs ?? []) {
			if (tool) this.tools.set(tool.toolCallId, tool);
			this.openDialog(request);
		}
		this.askState();
		this.loadHistory();
	}

	/** A new chat on the screen: what was drawn and every question go. */
	private reset(session: Rec | null): void {
		this.session = session;
		this.items = [];
		this.cards.clear();
		this.dialogs.clear();
		this.tools.clear();
		this.toolItems.clear();
		this.turn = [];
		this.agentItem = null;
		this.streaming = false;
		this.compacting = false;
		this.stats = null;
	}

	/** The chat so far (get_messages), then the message in progress, then live. */
	private loadHistory(): void {
		this.historyLoaded = false;
		const request = ++this.historyRequest;
		this.request({ type: "get_messages" }, (reply) => {
			if (request !== this.historyRequest) return;   // a later switch asked again
			this.items = [];
			this.toolItems.clear();
			this.info(`campaign ${this.campaign}, chat ${this.chatName()}`);
			if (reply.success) {
				for (const message of reply.data?.messages ?? []) this.drawMessage(message);
			} else {
				this.error(`the chat so far could not be read: ${reply.error}`);
			}
			this.agentItem = null;
			for (const event of this.turn) this.drawEvent(event);
			this.historyLoaded = true;
		});
		this.askStats();
	}

	/**
	 * pi's state: the model and thinking level for the footer, and whether the
	 * agent is working. A reply comes in order with pi's events, so it is
	 * never older than the events before it.
	 */
	private askState(): void {
		this.request({ type: "get_state" }, (reply) => {
			if (!reply.success) return;
			this.streaming = reply.data?.isStreaming === true;
			this.piState = reply.data ?? null;
		});
	}

	/** The context used, for the footer; only while pi runs, as nothing else answers. */
	private askStats(): void {
		if (this.state !== "running") return;
		this.request({ type: "get_session_stats" }, (reply) => {
			if (reply.success) this.stats = reply.data ?? null;
		});
	}

	/** Everything the footer shows, asked for again. */
	private refreshFooter(): void {
		this.askStats();
		this.askState();
	}

	private chatName(): string {
		const s = this.session;
		if (!s) return "(none yet)";
		return s.sessionName || String(s.sessionFile ?? "").split("/").pop() || "(new)";
	}

	private bridgeState(r: Rec): void {
		this.state = r.state;
		if (r.state === "restarting") {
			// pi exited: its turn is cut off and its questions are gone
			this.streaming = false;
			this.compacting = false;
			this.cards.clear();
			this.dialogs.clear();
			this.tools.clear();
			this.turn = [];
			this.agentItem = null;
			this.error(`pi exited; the bridge is starting it again in ${r.retry_in_s} s`);
		} else if (r.state === "running") {
			this.info("pi is running");
			this.refreshFooter();
		}
	}

	private sessionChanged(session: Rec): void {
		this.reset(session ?? null);
		this.askState();
		this.loadHistory();
	}

	/** One of pi's events: kept, as the bridge keeps the turn, and drawn once the history is in. */
	private event(r: Rec): void {
		if (r.type === "message_end") this.turn = [];
		else this.turn.push(r);
		if (r.type === "tool_execution_start") this.tools.set(r.toolCallId, r);
		if (r.type === "tool_execution_end") {
			this.tools.delete(r.toolCallId);
			this.cards.delete(r.toolCallId);
		}
		if (r.type === "agent_start") this.streaming = true;
		if (r.type === "agent_settled") this.streaming = false;
		if (r.type === "compaction_start") this.compacting = true;
		if (r.type === "compaction_end") this.compacting = false;
		if (this.historyLoaded) this.drawEvent(r);
		if (r.type === "compaction_end" && r.result) this.loadHistory();      // the chat as pi now keeps it
		else if (r.type === "agent_settled" || r.type === "thinking_level_changed" ||
			(r.type === "message_end" && r.message?.role === "assistant")) this.refreshFooter();
	}

	private drawEvent(r: Rec): void {
		switch (r.type) {
			case "message_start":
				if (r.message?.role === "assistant") {
					const message = { ...r.message, content: Array.isArray(r.message.content) ? [...r.message.content] : [] };
					this.agentItem = this.add({ kind: "agent", message, streaming: true });
				}
				return;
			case "message_update":
				return this.streamed(r.assistantMessageEvent);
			case "message_end":
				return this.drawMessage(r.message);
			case "tool_execution_start": {
				const item = this.toolItem(r.toolCallId, r.toolName, r.args);
				item.started = true;
				return this.touch(item);
			}
			case "tool_execution_update": {
				const item = this.toolItems.get(r.toolCallId);
				if (item && r.partialResult) this.toolResult(item, r.partialResult, false, true);
				return;
			}
			case "tool_execution_end": {
				const item = this.toolItems.get(r.toolCallId) ?? this.toolItem(r.toolCallId, r.toolName, r.args);
				return this.toolResult(item, r.result ?? {}, r.isError === true, false);
			}
			case "agent_settled":
				if (r.aborted) this.info("the turn was aborted");
				return;
			case "compaction_end":
				if (r.aborted) this.info("the compaction was cancelled");
				else if (!r.result && r.errorMessage) this.error(`the compaction failed: ${r.errorMessage}`);
				return;
			case "auto_retry_start":
				this.info(`the model failed (${r.errorMessage}); retrying`);
				return;
		}
	}

	/** A delta of the reply being written, put into its content block (pi's docs/json.md). */
	private streamed(e: Rec | undefined): void {
		const item = this.agentItem;
		if (!item || !e || typeof e.type !== "string") return;
		const blocks: Rec[] = item.message.content;
		const i = Number.isInteger(e.contentIndex) ? e.contentIndex : 0;
		switch (e.type) {
			case "text_start":
				blocks[i] = { type: "text", text: "" };
				break;
			case "thinking_start":
				blocks[i] = { type: "thinking", thinking: "" };
				break;
			case "text_delta":
				blocks[i] ??= { type: "text", text: "" };
				blocks[i].text += String(e.delta ?? "");
				break;
			case "thinking_delta":
				blocks[i] ??= { type: "thinking", thinking: "" };
				blocks[i].thinking += String(e.delta ?? "");
				break;
			case "text_end":
				if (typeof e.content === "string") blocks[i] = { type: "text", text: e.content };
				break;
			case "thinking_end":
				if (typeof e.content === "string") blocks[i] = { ...blocks[i], type: "thinking", thinking: e.content };
				break;
			case "toolcall_start":
				blocks[i] = { type: "toolCall", id: e.id, name: e.toolName, arguments: {} };
				if (typeof e.id === "string") this.toolItem(e.id, e.toolName, {});
				break;
			case "toolcall_end":
				if (e.toolCall && typeof e.toolCall.id === "string") {
					blocks[i] = e.toolCall;
					const tool = this.toolItem(e.toolCall.id, e.toolCall.name, e.toolCall.arguments);
					tool.args = e.toolCall.arguments ?? {};
					this.touch(tool);
				}
				break;
			default:
				return;
		}
		this.touch(item);
	}

	/** A message from the history, or one that just ended. */
	private drawMessage(m: Rec | undefined): void {
		if (!m) return;
		if (m.role === "user") {
			const text = textOf(m.content);
			if (text) this.add({ kind: "you", text });
		} else if (m.role === "assistant") {
			const streamed = this.agentItem;
			this.agentItem = null;
			if (streamed) {
				streamed.message = m;                         // the authoritative message replaces the deltas
				streamed.streaming = false;
				this.touch(streamed);
			} else {
				this.add({ kind: "agent", message: m, streaming: false });
			}
			const failed = m.stopReason === "aborted" || m.stopReason === "error";
			for (const block of Array.isArray(m.content) ? m.content : []) {
				if (block?.type !== "toolCall" || typeof block.id !== "string") continue;
				const tool = this.toolItem(block.id, block.name, block.arguments);
				// as pi does: a reply cut off leaves its tool calls failed
				if (failed && !tool.result) {
					const why = m.stopReason === "aborted" ? "Operation aborted" : (m.errorMessage || "Error");
					this.toolResult(tool, { content: [{ type: "text", text: why }] }, true, false);
				}
			}
		} else if (m.role === "toolResult") {
			const item = this.toolItems.get(m.toolCallId);
			if (item) this.toolResult(item, { content: m.content, details: m.details }, m.isError === true, false);
		} else if (m.role === "compactionSummary") {
			this.add({ kind: "compaction", summary: String(m.summary ?? ""), tokensBefore: Number(m.tokensBefore) || 0 });
		}
	}

	/** The item of a tool call, made the first time it is seen. */
	private toolItem(id: string, name: unknown, args: unknown): ToolItem {
		let item = this.toolItems.get(id);
		if (!item) {
			const fields = { id, name: String(name ?? "tool"), args: (args ?? {}) as Rec, started: false, result: null, partial: false, isError: false };
			item = this.add({ kind: "tool", ...fields }) as ToolItem;
			this.toolItems.set(id, item);
		}
		return item;
	}

	private toolResult(item: ToolItem, result: Rec, isError: boolean, partial: boolean): void {
		item.result = result;
		item.isError = isError;
		item.partial = partial;
		this.touch(item);
	}

	// ---- the questions --------------------------------------------------------------------------

	private openDialog(r: Rec | undefined): void {
		if (!r || typeof r.id !== "string") return;
		const id: string = r.id;
		switch (r.method) {
			case "select": {
				const title = askTitle(r.title);
				const ask = title ? askArgs(this.tools.get(title.toolCallId)?.args) : null;
				if (title && ask) return this.openCard(id, title.toolCallId, title.deadline, ask);
				this.dialogs.set(id, {
					title: String(r.title ?? "Choose"),
					items: (r.options ?? []).map((o: unknown) => ({ value: String(o), label: String(o) })),
					choose: (value) => this.answerDialog(id, value === undefined ? { cancelled: true } : { value }),
				});
				return;
			}
			case "confirm":
				this.dialogs.set(id, {
					title: [r.title, r.message].filter(Boolean).join(": ") || "Confirm",
					items: [{ value: "yes", label: "Yes" }, { value: "no", label: "No" }],
					choose: (value) => this.answerDialog(id, value === undefined ? { cancelled: true } : { confirmed: value === "yes" }),
				});
				return;
			case "input":
			case "editor":
				this.dialogs.set(id, {
					title: String(r.title ?? "Type"),
					prefill: String(r.prefill ?? "").replace(/\n/g, " "),
					submit: (value) => this.answerDialog(id, value === undefined ? { cancelled: true } : { value }),
				});
				return;
			case "notify":
				if (r.notifyType === "error") this.error(String(r.message ?? ""));
				else this.info(String(r.message ?? ""));
				return;
			// setStatus, setWidget, setTitle, set_editor_text: nothing to draw here
		}
	}

	private answerDialog(id: string, fields: Rec): void {
		this.dialogs.delete(id);
		this.send({ type: "extension_ui_response", id, ...fields });
	}

	/** A question opens, or opens again (after a hold) with the same tool call. */
	private openCard(dialogId: string, toolCallId: string, deadline: number | null, ask: AskArgs): void {
		let card = this.cards.get(toolCallId);
		if (!card) {
			const index = ask.recommended !== undefined ? ask.recommended - 1 : 0;
			card = { toolCallId, ask, dialogId, deadline, index, editing: false, held: false, waiting: null };
			this.cards.set(toolCallId, card);
		}
		card.dialogId = dialogId;
		card.deadline = deadline;
		if (card.waiting) {
			const answer = card.waiting;
			card.waiting = null;
			this.answerCard(card, answer);
		}
	}

	private dialogClosed(r: Rec): void {
		this.dialogs.delete(r.id);
		const card = [...this.cards.values()].find((c) => c.dialogId === r.id);
		if (!card) return;
		card.dialogId = null;
		// answered (here or elsewhere): it may open again after a hold, and closes when its
		// tool call ends; any other reason ends the question
		if (r.reason !== "answered") this.cards.delete(card.toolCallId);
	}

	/** A key in the card. The first one stops a timed question's clock. */
	cardKey(card: Card, key: CardKey): void {
		this.hold(card);
		const free = card.ask.options.length;   // the free-text row
		if (card.editing) {
			if (key === "escape") card.editing = false;
			return;
		}
		if (key === "up") card.index = Math.max(0, card.index - 1);
		else if (key === "down") card.index = Math.min(free, card.index + 1);
		else if (key === "enter" && card.index === free) card.editing = true;
		else if (key === "enter") this.answerCard(card, { chose: card.index + 1 });
		else if (key === "escape") this.answerCard(card, { dismissed: true });
	}

	/** Free text typed in the card. Empty goes back to the list; too long is refused here. */
	cardWrite(card: Card, text: string): void {
		this.hold(card);
		const answer = text.trim();
		if (!answer) {
			card.editing = false;
		} else if (answer.length > MAX_ANSWER) {
			this.error(`the answer is ${answer.length} characters; the limit is ${MAX_ANSWER}`);
		} else {
			this.answerCard(card, { wrote: answer });
		}
	}

	private hold(card: Card): void {
		if (card.deadline === null || card.held) return;
		card.held = true;
		this.answerCard(card, { hold: true });
	}

	/** An answer in the card's format, with who gave it; kept if no dialog is open. */
	private answerCard(card: Card, answer: Rec): void {
		if (card.dialogId === null) {
			card.waiting = answer;
			return;
		}
		this.send({ type: "extension_ui_response", id: card.dialogId, value: JSON.stringify({ ...answer, by: this.by }) });
		card.dialogId = null;
		if (!answer.hold) this.cards.delete(card.toolCallId);
	}

	/** The card's first line: what kind of question, and for a timed one, what happens when. */
	cardBanner(card: Card): string {
		const { header, mode, recommended, options } = card.ask;
		if (card.deadline !== null) {
			const label = recommended !== undefined ? `${recommended}. ${options[recommended - 1]?.label}` : "its recommendation";
			return `${header}: without an answer in ${mmss(Math.max(0, card.deadline - this.now()))} the agent takes ${label}`;
		}
		if (mode === "timed") return `${header}: clock stopped, the agent waits for your answer`;
		return `${header}: the agent waits for your answer`;
	}

	/** The card's rows: the options, then free text. */
	cardOptions(card: Card): { label: string; description?: string }[] {
		return [...card.ask.options, { label: TYPE_SOMETHING }];
	}

	// ---- typing ---------------------------------------------------------------------------------

	/** Enter in the prompt: a command, or a message (a steer while the agent works). */
	submit(input: string): "quit" | undefined {
		const text = input.trim();
		if (!text) return;
		const [command, ...rest] = text.split(/\s+/);
		if (text === "/quit") return "quit";
		if (text === "/new") this.switchChat({ type: "new_session" });
		else if (text === "/resume") this.pickChat();
		else if (text === "/model") this.pickModel();
		else if (command === "/compact") this.compact(rest.join(" "));
		else if (text === "/help") this.info(HELP);
		else this.say(text);
	}

	/** A message to the agent: a prompt, or a steer while it works. */
	private say(text: string): void {
		const type = this.streaming ? "steer" : "prompt";
		this.request({ type, message: text }, (reply) => {
			if (!reply.success) this.error(`${type}: ${reply.error}`);
		});
	}

	/** /compact: pi summarizes the chat so far, following the instructions if any. */
	private compact(instructions: string): void {
		if (this.streaming) return this.info("the agent is working: compact once it is done");
		const record: Rec = { type: "compact" };
		if (instructions) record.customInstructions = instructions;
		this.compacting = true;
		this.request(record, (reply) => {
			this.compacting = false;
			if (!reply.success) return this.error(`compact: ${reply.error}`);
			this.loadHistory();
		});
	}

	/** Esc in the prompt: abort the turn. */
	escape(): void {
		if (!this.streaming) return;
		this.request({ type: "abort" }, (reply) => {
			if (!reply.success) this.error(`abort: ${reply.error}`);
		});
	}

	/** /new and /resume: with a question open, ask first, then end it explicitly. */
	private switchChat(command: Rec): void {
		const go = (record: Rec) => this.request(record, (reply) => {
			if (!reply.success) this.error(`${command.type}: ${reply.error}`);
			else if (reply.data?.cancelled) this.info("an extension kept this chat");
		});
		if (this.cards.size === 0 && this.dialogs.size === 0) return go(command);
		this.choice = {
			title: "A question is open, and switching chats ends it. Switch anyway?",
			items: [{ value: "no", label: "No, stay" }, { value: "yes", label: "Yes, end the question and switch" }],
			choose: (value) => {
				this.choice = null;
				if (value === "yes") go({ ...command, end_open_questions: true });
			},
		};
	}

	private pickChat(): void {
		this.request({ type: "sessions" }, (reply) => {
			const current = this.session?.sessionFile;
			const items = (reply.sessions ?? []).map((s: Rec) => ({
				value: String(s.path),
				label: `${minute(s.modified)}  ${s.first_message ?? "(no message)"}${s.path === current ? "  (this chat)" : ""}`,
			}));
			if (items.length === 0) return this.info("no chats in this campaign yet");
			this.choice = {
				title: "Resume which chat?",
				items,
				choose: (value) => {
					this.choice = null;
					if (value !== undefined && value !== current) this.switchChat({ type: "switch_session", sessionPath: value });
				},
			};
		});
	}

	private pickModel(): void {
		this.request({ type: "get_available_models" }, (reply) => {
			if (!reply.success) return this.error(`get_available_models: ${reply.error}`);
			const models: Rec[] = reply.data?.models ?? [];
			this.choice = {
				title: "Which model?",
				items: models.map((m) => ({ value: `${m.provider}/${m.id}`, label: `${m.provider}/${m.id}`, description: m.name })),
				choose: (value) => {
					this.choice = null;
					const m = models.find((x) => `${x.provider}/${x.id}` === value);
					if (!m) return;
					this.request({ type: "set_model", provider: m.provider, modelId: m.id }, (r) => {
						if (!r.success) return this.error(`set_model: ${r.error}`);
						this.info(`model: ${m.provider}/${m.id}`);
						this.refreshFooter();
					});
				},
			};
		});
	}

	// ---- helpers --------------------------------------------------------------------------------

	private request(record: Rec, onReply: (reply: Rec) => void): void {
		const id = `c${++this.ids}`;
		this.replies.set(id, onReply);
		this.send({ ...record, id });
	}

	private add<T extends Item>(fields: Omit<T, "rev">): T {
		const item = { ...fields, rev: 0 } as T;
		this.items.push(item);
		if (this.items.length > MAX_ITEMS) this.items.splice(0, this.items.length - MAX_ITEMS);
		return item;
	}

	private touch(item: Item): void {
		item.rev++;
	}

	info(text: string): void {
		this.add({ kind: "info", text });
	}

	error(text: string): void {
		this.add({ kind: "error", text });
	}
}
