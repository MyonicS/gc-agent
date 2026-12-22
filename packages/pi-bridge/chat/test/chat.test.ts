// The logic of `pi-bridge chat` (logic.ts), with no terminal:
//   cd packages/pi-bridge/chat && node --test test/*.test.ts
import assert from "node:assert/strict";
import { test } from "node:test";

import { type Card, ChatModel, type Choice, clean, type Item, lastAgentItem, messageTime } from "../logic.ts";

const ESC = "\x1b";
const QUESTION_ARGS = {
	mode: "timed", header: "Next phase", question: "Go on to phase 2?",
	options: [{ label: "Go on", description: "phase 2 now" }, { label: "Stop" }], recommended: 1,
};

/** A model and what it sent; `reply` answers the last request of a type. */
function chat(by = "Anna") {
	const sent: Record<string, any>[] = [];
	const model = new ChatModel(by, (r) => sent.push(r), () => 1_000_000);
	const feed = (r: Record<string, unknown>) => model.receiveLine(JSON.stringify(r));
	const last = (type: string) => [...sent].reverse().find((r) => r.type === type);
	const reply = (type: string, data: unknown, success = true) =>
		feed({ type: "response", id: last(type)!.id, command: type, success, data });
	return { model, sent, feed, last, reply };
}

function hello(extra: Record<string, unknown> = {}) {
	return {
		type: "hello", bridge: { state: "running", campaign: "camp-1", protocol: 1 },
		session: { sessionFile: "/scratch/sessions/camp-1/a.jsonl", sessionId: "a" },
		dialogs: [], tools: [], turn: [], ...extra,
	};
}

const delta = (text: string) => ({
	type: "message_update", assistantMessageEvent: { type: "text_delta", contentIndex: 0, delta: text },
});
const askStart = (id = "call-1", args: Record<string, unknown> = QUESTION_ARGS) =>
	({ type: "tool_execution_start", toolCallId: id, toolName: "ask_operator", args });
const askDialog = (id: string, deadline: number | null, toolCallId = "call-1") => ({
	type: "extension_ui_request", id, method: "select",
	title: JSON.stringify({ ask_operator: toolCallId, deadline }), options: ["Go on", "Stop", "Type something."],
});

/** Every string in a value, at any depth. */
function strings(value: unknown): string[] {
	if (typeof value === "string") return [value];
	if (Array.isArray(value)) return value.flatMap(strings);
	if (value !== null && typeof value === "object") return Object.values(value).flatMap(strings);
	return [];
}

/** Every string the model hands to pi's components or draws itself. */
function drawn(model: ChatModel): string {
	const card = (c: Card) => [c.ask.header, c.ask.question, ...c.ask.options.flatMap((o) => [o.label, o.description ?? ""])];
	return [...strings(model.items), ...[...model.cards.values()].flatMap(card), model.footer(),
		model.choice?.title ?? "", ...(model.choice?.items.map((i) => i.label) ?? [])].join("\n");
}

/** The items of a kind, in a short form: a text, a reply's text, a tool's name and result. */
function shown(model: ChatModel, kind: Item["kind"]): unknown[] {
	return model.items.filter((i) => i.kind === kind).map((i) => {
		if (i.kind === "agent") return i.message.content.filter((b: any) => b.type === "text").map((b: any) => b.text).join("");
		if (i.kind === "tool") return [i.name, i.result === null ? "running" : i.isError ? "failed" : i.partial ? "partial" : "ok"];
		if (i.kind === "compaction") return i.summary;
		return i.text;
	});
}

/** A control character, an escape among them: no C0 but newline, no DEL, no C1, no format controls. */
const CONTROL = /[\u0000-\u0009\u000b-\u001f\u007f-\u009f\p{Cf}]/u;

// --- what the agent wrote can't control the terminal ----------------------------------------

test("clean removes escape sequences, their payload and every control character", () => {
	assert.equal(clean(`a${ESC}]0;evil title${ESC}\\b`), "ab");                    // OSC: the window title
	assert.equal(clean(`a${ESC}]52;c;ZXZpbA==\x07b`), "ab");                       // OSC 52: the clipboard
	assert.equal(clean(`a${ESC}[31mred${ESC}[0m b`), "ared b");                    // CSI: colours
	assert.equal(clean(`a${ESC}[2J${ESC}[Hb`), "ab");                              // CSI: clear, move
	assert.equal(clean(`a${ESC}P1$qm${ESC}\\b`), "ab");                            // DCS
	assert.equal(clean(`a\u009b31mb\u009d0;t\u0007c`), "abc");                     // their C1 forms
	assert.equal(clean(`a${ESC}c b`), "a b");                                      // a two-character escape
	assert.equal(clean("a\rb\u0007c\u0008d\u007fe"), "a\nbcde");
	assert.equal(clean("a\u202eb\u2066c\u200bd"), "abcd");                         // bidi and zero-width
	assert.equal(clean("one\ntwo\u2028three\tfour"), "one\ntwo\nthree  four");
	assert.equal(clean("°C, résumé, 色"), "°C, résumé, 色");
	assert.equal(clean(`${ESC}]0;unterminated`), "0;unterminated");               // still no escape
});

test("an escape the agent wrote is removed from its text, tool calls, questions and chats", () => {
	const { model, feed, reply, last } = chat();
	const evil = `x${ESC}]0;title${ESC}\\${ESC}]52;c;ZXZpbA==\x07${ESC}[2J\u009b1m\r\u202ey`;
	feed(hello({ session: { sessionFile: "/s/a.jsonl", sessionName: evil } }));
	reply("get_messages", { messages: [{ role: "user", content: evil }, { role: "assistant", content: [{ type: "text", text: evil }] }] });
	feed({ type: "message_start", message: { role: "assistant", content: [] } });
	feed(delta(evil));
	feed({ type: "tool_execution_start", toolCallId: "t1", toolName: `bash${ESC}[2J`, args: { command: evil } });
	feed({ type: "tool_execution_end", toolCallId: "t1", toolName: "bash", isError: false, result: { content: [] } });
	feed({ type: "extension_ui_request", id: "n1", method: "notify", message: evil });
	feed(askStart("call-1", {
		...QUESTION_ARGS, header: evil, question: evil, options: [{ label: evil, description: evil }, { label: "Stop" }],
	}));
	feed(askDialog("d1", null));
	model.submit("/resume");
	feed({ type: "sessions", id: last("sessions")!.id, sessions: [{ path: "/s/b.jsonl", modified: "2026-11-14T10:00:00+00:00", first_message: evil }] });
	const text = drawn(model);
	assert.ok(text.includes("x"), text);
	assert.ok(!CONTROL.test(text.replaceAll("\n", "")), JSON.stringify(text));
	assert.ok(!text.includes("]0;") && !text.includes("52;"), JSON.stringify(text));
});

// --- the snapshot, then live -------------------------------------------------------------------

test("the snapshot is drawn before any live event: the history, then the turn in progress", () => {
	const { model, feed, reply, sent } = chat();
	feed(hello({ turn: [{ type: "message_start", message: { role: "assistant", content: [] } }, delta("Hel")] }));
	assert.ok(sent.some((r) => r.type === "get_messages"));
	feed(delta("lo"));                                  // live, while the history is on its way
	assert.equal(shown(model, "agent").length, 0);
	reply("get_messages", { messages: [{ role: "user", content: "Say hello" }] });
	assert.deepEqual(model.items.filter((i) => i.kind !== "info").map((i) => i.kind), ["you", "agent"]);
	assert.deepEqual([shown(model, "you"), shown(model, "agent")], [["Say hello"], ["Hello"]]);
	feed(delta(", Anna"));                              // live, drawn as it comes
	assert.deepEqual(shown(model, "agent"), ["Hello, Anna"]);
});

test("a message that ended before the history arrived is drawn once, from the history", () => {
	const { model, feed, reply } = chat();
	feed(hello({ turn: [{ type: "message_start", message: { role: "assistant", content: [] } }, delta("Hi")] }));
	feed({ type: "message_end", message: { role: "assistant", content: [{ type: "text", text: "Hi there" }] } });
	reply("get_messages", { messages: [{ role: "assistant", content: [{ type: "text", text: "Hi there" }] }] });
	assert.deepEqual(shown(model, "agent"), ["Hi there"]);
});

test("a streamed reply is rebuilt block by block, thinking and tool calls too, then replaced by the final one", () => {
	const { model, feed, reply } = chat();
	feed(hello());
	reply("get_messages", { messages: [] });
	const update = (e: Record<string, unknown>) => feed({ type: "message_update", assistantMessageEvent: e });
	feed({ type: "message_start", message: { role: "assistant", content: [] } });
	update({ type: "thinking_start", contentIndex: 0 });
	update({ type: "thinking_delta", contentIndex: 0, delta: "Let me " });
	update({ type: "thinking_delta", contentIndex: 0, delta: "think" });
	update({ type: "text_start", contentIndex: 1 });
	update({ type: "text_delta", contentIndex: 1, delta: "**Bold**" });
	update({ type: "toolcall_start", contentIndex: 2, id: "t1", toolName: "bash" });
	const agent = model.items.find((i) => i.kind === "agent") as Extract<Item, { kind: "agent" }>;
	assert.equal(agent.streaming, true);
	assert.deepEqual(agent.message.content, [{ type: "thinking", thinking: "Let me think" }, { type: "text", text: "**Bold**" },
		{ type: "toolCall", id: "t1", name: "bash", arguments: {} }]);
	assert.deepEqual(shown(model, "tool"), [["bash", "running"]]);
	const rev = agent.rev;
	update({ type: "toolcall_end", contentIndex: 2, toolCall: { type: "toolCall", id: "t1", name: "bash", arguments: { command: "ls" } } });
	assert.ok(agent.rev > rev);
	assert.deepEqual((model.items.find((i) => i.kind === "tool") as any).args, { command: "ls" });
	const final = { role: "assistant", content: [{ type: "text", text: "**Bold**" }, { type: "toolCall", id: "t1", name: "bash", arguments: { command: "ls" } }] };
	feed({ type: "message_end", message: final });
	assert.equal(agent.streaming, false);
	assert.deepEqual(agent.message, final);
	assert.equal(model.items.filter((i) => i.kind === "tool").length, 1);     // drawn once
});

test("a tool call has its arguments, a partial result while it runs, then its result", () => {
	const { model, feed, reply } = chat();
	feed(hello());
	reply("get_messages", { messages: [] });
	feed({ type: "message_end", message: { role: "assistant", content: [
		{ type: "toolCall", id: "t1", name: "bash", arguments: { command: "ls -la /scratch" } },
		{ type: "toolCall", id: "t2", name: "analyze", arguments: { tasks: [{ task: "run 1" }] } }] } });
	feed({ type: "tool_execution_start", toolCallId: "t1", toolName: "bash", args: { command: "ls -la /scratch" } });
	feed({ type: "tool_execution_start", toolCallId: "t2", toolName: "analyze", args: { tasks: [{ task: "run 1" }] } });
	const workers = [{ task: "run 1", state: "running" }];
	feed({ type: "tool_execution_update", toolCallId: "t2", toolName: "analyze", args: {},
		partialResult: { content: [{ type: "text", text: "0/1 done" }], details: { workers } } });
	assert.deepEqual(shown(model, "tool"), [["bash", "running"], ["analyze", "partial"]]);
	const analyze = model.items.find((i) => i.kind === "tool" && i.name === "analyze") as any;
	assert.deepEqual(analyze.result.details.workers, workers);
	assert.equal(analyze.started, true);
	feed({ type: "tool_execution_end", toolCallId: "t1", toolName: "bash", isError: false, result: { content: [{ type: "text", text: "x" }] } });
	feed({ type: "tool_execution_end", toolCallId: "t2", toolName: "analyze", isError: true, result: { content: [] } });
	assert.deepEqual(shown(model, "tool"), [["bash", "ok"], ["analyze", "failed"]]);
});

test("the history draws each tool call with its result; a reply cut off leaves its calls failed", () => {
	const { model, feed, reply } = chat();
	feed(hello());
	reply("get_messages", { messages: [
		{ role: "assistant", content: [{ type: "toolCall", id: "t1", name: "read", arguments: { path: "/scratch/a.md" } }] },
		{ role: "toolResult", toolCallId: "t1", toolName: "read", content: [{ type: "text", text: "A" }], details: {}, isError: false },
		{ role: "assistant", stopReason: "aborted", content: [{ type: "toolCall", id: "t2", name: "bash", arguments: { command: "sleep 9" } }] },
	] });
	assert.deepEqual(shown(model, "tool"), [["read", "ok"], ["bash", "failed"]]);
	assert.deepEqual((model.items.find((i) => i.kind === "tool") as any).result, { content: [{ type: "text", text: "A" }], details: {} });
});

// --- typing ----------------------------------------------------------------------------------

test("Enter sends a prompt, and while the agent works a steer; Esc aborts the turn", () => {
	const { model, feed, reply, sent } = chat();
	feed(hello());
	reply("get_messages", { messages: [] });
	model.submit("first");
	assert.deepEqual([sent.at(-1)!.type, sent.at(-1)!.message], ["prompt", "first"]);
	feed({ type: "agent_start" });
	model.submit("  change course  ");
	assert.deepEqual([sent.at(-1)!.type, sent.at(-1)!.message], ["steer", "change course"]);
	model.escape();
	assert.equal(sent.at(-1)!.type, "abort");
	feed({ type: "agent_settled", aborted: true });
	model.submit("again");
	assert.equal(sent.at(-1)!.type, "prompt");
	const count = sent.length;
	model.escape();                                     // nothing to abort
	model.submit("   ");
	assert.equal(sent.length, count);
});

test("a chat that connects mid-turn knows the agent is working, from get_state", () => {
	const { model, feed, reply, sent } = chat();
	feed(hello());
	reply("get_state", { isStreaming: true });
	model.submit("hurry");
	assert.equal(sent.at(-1)!.type, "steer");
});

test("/quit leaves pi running: nothing is sent", () => {
	const { model, feed, sent } = chat();
	feed(hello());
	const count = sent.length;
	assert.equal(model.submit("/quit"), "quit");
	assert.equal(sent.length, count);
});

// --- questions -------------------------------------------------------------------------------

test("a question is a card drawn from its tool call, the recommendation selected", () => {
	const { model, feed } = chat();
	feed(hello({ dialogs: [{ request: askDialog("d1", 1_600_000), tool: askStart() }] }));
	const card = model.cards.get("call-1")!;
	assert.equal(card.ask.question, "Go on to phase 2?");
	assert.equal(card.dialogId, "d1");
	assert.equal(card.deadline, 1_600_000);
	assert.equal(card.index, 0);
	assert.equal(model.bottom().kind, "card");
	assert.match(model.cardBanner(card), /without an answer in 10:00 the agent takes 1\. Go on/);
});

test("the first key in a timed card stops the clock: hold, once, with who", () => {
	const { model, feed, sent } = chat();
	feed(hello({ dialogs: [{ request: askDialog("d1", 1_600_000), tool: askStart() }] }));
	const card = model.cards.get("call-1")!;
	model.cardKey(card, "down");
	const holds = sent.filter((r) => r.type === "extension_ui_response");
	assert.equal(holds.length, 1);
	assert.deepEqual(holds[0], { type: "extension_ui_response", id: "d1", value: JSON.stringify({ hold: true, by: "Anna" }) });
	assert.equal(card.index, 1);
	model.cardKey(card, "up");
	assert.equal(sent.filter((r) => r.type === "extension_ui_response").length, 1);
});

test("an answer given before the held question reopens is sent to the reopened dialog", () => {
	const { model, feed, sent } = chat();
	feed(hello({ dialogs: [{ request: askDialog("d1", 1_600_000), tool: askStart() }] }));
	const card = model.cards.get("call-1")!;
	model.cardKey(card, "down");                        // hold sent for d1
	feed({ type: "dialog_closed", id: "d1", reason: "answered", toolCallId: "call-1" });
	model.cardKey(card, "enter");                       // choose 2 while the dialog is closed
	assert.equal(sent.filter((r) => r.type === "extension_ui_response").length, 1);
	feed(askDialog("d2", null));                        // the extension reopens it, no clock
	assert.deepEqual(sent.at(-1), { type: "extension_ui_response", id: "d2", value: JSON.stringify({ chose: 2, by: "Anna" }) });
	assert.equal(model.cards.size, 0);
	assert.equal(model.bottom().kind, "prompt");
});

test("a blocking question, or one held elsewhere, sends no hold", () => {
	const { model, feed, sent } = chat();
	feed(hello({ dialogs: [{ request: askDialog("d1", null), tool: askStart() }] }));
	model.cardKey(model.cards.get("call-1")!, "down");
	assert.equal(sent.filter((r) => r.type === "extension_ui_response").length, 0);
	assert.match(model.cardBanner(model.cards.get("call-1")!), /clock stopped, the agent waits for your answer/);
});

test("the card's answers: a choice, free text, a dismissal", () => {
	const answer = (keys: ("up" | "down" | "enter" | "escape")[], text?: string) => {
		const { model, feed, sent } = chat("Bob");
		feed(hello({ dialogs: [{ request: askDialog("d1", null), tool: askStart() }] }));
		const card = model.cards.get("call-1")!;
		for (const k of keys) model.cardKey(card, k);
		if (text !== undefined) model.cardWrite(card, text);
		return sent.filter((r) => r.type === "extension_ui_response").map((r) => JSON.parse(r.value));
	};
	assert.deepEqual(answer(["enter"]), [{ chose: 1, by: "Bob" }]);
	assert.deepEqual(answer(["down", "enter"]), [{ chose: 2, by: "Bob" }]);
	assert.deepEqual(answer(["down", "down", "down", "enter"], "  wait for me  "), [{ wrote: "wait for me", by: "Bob" }]);
	assert.deepEqual(answer(["escape"]), [{ dismissed: true, by: "Bob" }]);
	assert.deepEqual(answer(["down", "down", "enter"], "   "), []);        // empty text: back to the list
	assert.deepEqual(answer(["down", "down", "enter"], "x".repeat(4001)), []);
});

test("Esc while writing goes back to the list instead of dismissing", () => {
	const { model, feed, sent } = chat();
	feed(hello({ dialogs: [{ request: askDialog("d1", null), tool: askStart() }] }));
	const card = model.cards.get("call-1")!;
	model.cardKey(card, "down");
	model.cardKey(card, "down");
	model.cardKey(card, "enter");
	assert.equal(card.editing, true);
	model.cardKey(card, "escape");
	assert.equal(card.editing, false);
	assert.equal(sent.filter((r) => r.type === "extension_ui_response").length, 0);
});

test("a question answered elsewhere closes when its tool call ends", () => {
	const { model, feed, reply } = chat();
	feed(hello());
	reply("get_messages", { messages: [] });
	feed(askStart());
	feed(askDialog("d1", null));
	feed({ type: "dialog_closed", id: "d1", reason: "answered", toolCallId: "call-1" });
	assert.equal(model.cards.size, 1);
	feed({ type: "tool_execution_end", toolCallId: "call-1", toolName: "ask_operator", isError: false,
		result: { content: [{ type: "text", text: "The operator (Bob) chose: 1. Go on (Asked ...)" }] } });
	assert.equal(model.cards.size, 0);
	assert.deepEqual(shown(model, "tool"), [["ask_operator", "ok"]]);    // draw.ts shows the answer's first line
});

test("a dialog that isn't ask_operator's is a plain list, answered with its value", () => {
	const { model, feed, sent } = chat();
	feed(hello());
	feed({ type: "extension_ui_request", id: "x1", method: "select", title: "Pick", options: ["A", "B"] });
	const shown = () => {
		const bottom = model.bottom();
		assert.equal(bottom.kind, "choice");
		return (bottom as { choice: Choice }).choice;
	};
	assert.deepEqual(shown().items.map((i) => i.label), ["A", "B"]);
	shown().choose("B");
	assert.deepEqual(sent.at(-1), { type: "extension_ui_response", id: "x1", value: "B" });
	feed({ type: "extension_ui_request", id: "x2", method: "confirm", title: "Sure?" });
	shown().choose(undefined);
	assert.deepEqual(sent.at(-1), { type: "extension_ui_response", id: "x2", cancelled: true });
	assert.equal(model.bottom().kind, "prompt");
});

// --- switching chats ---------------------------------------------------------------------------

test("/new with a question open asks first, then ends it explicitly", () => {
	const { model, feed, sent } = chat();
	feed(hello({ dialogs: [{ request: askDialog("d1", null), tool: askStart() }] }));
	model.submit("/new");
	assert.ok(!sent.some((r) => r.type === "new_session"));    // nothing sent yet
	assert.equal(model.bottom().kind, "choice");
	model.choice!.choose("yes");
	assert.deepEqual({ ...sent.at(-1), id: undefined }, { type: "new_session", end_open_questions: true, id: undefined });
});

test("/new with no question open switches at once; every chat redraws on session_changed", () => {
	const { model, feed, reply, sent } = chat();
	feed(hello());
	reply("get_messages", { messages: [{ role: "user", content: "old" }] });
	model.submit("/new");
	assert.equal(sent.at(-1)!.type, "new_session");
	assert.equal(sent.at(-1)!.end_open_questions, undefined);
	feed({ type: "session_changed", session: { sessionFile: "/s/b.jsonl", sessionId: "b" } });
	assert.deepEqual(shown(model, "you"), []);
	reply("get_messages", { messages: [{ role: "user", content: "new" }] });
	assert.deepEqual(shown(model, "you"), ["new"]);
});

test("/resume lists the campaign's chats and switches to the one chosen", () => {
	const { model, feed, last } = chat();
	feed(hello());
	model.submit("/resume");
	feed({ type: "sessions", id: last("sessions")!.id, sessions: [
		{ path: "/s/b.jsonl", modified: "2026-11-14T10:00:00+00:00", first_message: "second" },
		{ path: "/scratch/sessions/camp-1/a.jsonl", modified: "2026-11-13T09:00:00+00:00", first_message: null }] });
	assert.deepEqual(model.choice!.items.map((i) => i.value), ["/s/b.jsonl", "/scratch/sessions/camp-1/a.jsonl"]);
	assert.match(model.choice!.items[1].label, /\(this chat\)/);
	model.choice!.choose("/s/b.jsonl");
	assert.deepEqual({ ...last("switch_session"), id: undefined }, { type: "switch_session", sessionPath: "/s/b.jsonl", id: undefined });
});

test("/model lists the models and sets the one chosen", () => {
	const { model, feed, reply, last } = chat();
	feed(hello());
	model.submit("/model");
	reply("get_available_models", { models: [{ provider: "proxy", id: "big" }, { provider: "proxy", id: "small" }] });
	model.choice!.choose("proxy/small");
	assert.deepEqual({ ...last("set_model"), id: undefined }, { type: "set_model", provider: "proxy", modelId: "small", id: undefined });
});

// --- the bridge ------------------------------------------------------------------------------

test("pi restarting closes the cards and stops the turn; a refusal is shown", () => {
	const { model, feed, last } = chat();
	feed(hello({ dialogs: [{ request: askDialog("d1", null), tool: askStart() }] }));
	feed({ type: "agent_start" });
	feed({ type: "bridge_state", state: "restarting", retry_in_s: 2 });
	assert.equal(model.cards.size, 0);
	assert.equal(model.streaming, false);
	assert.match((model.items.at(-1) as any).text, /starting it again in 2 s/);
	model.submit("hi");
	feed({ type: "refused", id: last("prompt")!.id, command: "prompt", reason: "no" });
	assert.equal(model.items.at(-1)!.kind, "error");
});

// --- compaction and the footer -----------------------------------------------------------------

test("no thinking level for a model pi sets none for: its \"off\" only means no level is sent", () => {
	const { model, feed, reply } = chat();
	feed(hello());
	reply("get_state", { model: { provider: "proxy", id: "glm", reasoning: false }, thinkingLevel: "off", isStreaming: false });
	assert.equal(model.footer(), "proxy/glm");
});

test("the footer: the context used, the model, the thinking level, from pi's stats and state", () => {
	const { model, feed, reply } = chat();
	feed(hello());
	reply("get_messages", { messages: [] });
	reply("get_session_stats", { contextUsage: { tokens: 60_400, contextWindow: 200_000, percent: 30.2 } });
	reply("get_state", { model: { provider: "proxy", id: "big", reasoning: true }, thinkingLevel: "medium", isStreaming: false });
	assert.equal(model.footer(), "context 60k of 200k (30%)   proxy/big   thinking medium");
	feed({ type: "agent_settled", aborted: false });
	reply("get_session_stats", { contextUsage: { tokens: null, contextWindow: 200_000, percent: null } });
	assert.match(model.footer(), /^context: after compaction/);      // not 0
});

test("the footer is asked for again after a reply, a settled turn, a thinking level, a model chosen", () => {
	const { model, feed, reply, sent } = chat();
	feed(hello());
	reply("get_messages", { messages: [] });
	const asked = () => sent.filter((r) => r.type === "get_session_stats").length;
	let before = asked();
	feed({ type: "message_end", message: { role: "assistant", content: [{ type: "text", text: "hi" }] } });
	assert.equal(asked(), before + 1);
	before = asked();
	feed({ type: "agent_settled", aborted: false });
	feed({ type: "thinking_level_changed", level: "high" });
	assert.equal(asked(), before + 2);
	before = asked();
	feed({ type: "message_end", message: { role: "user", content: "hi" } });
	assert.equal(asked(), before);                                   // not after the user's message
	model.submit("/model");
	reply("get_available_models", { models: [{ provider: "proxy", id: "small" }] });
	model.choice!.choose("proxy/small");
	reply("set_model", {});
	assert.equal(asked(), before + 1);
});

test("no footer is asked for while pi isn't running: nothing would answer", () => {
	const { feed, sent } = chat();
	feed(hello({ bridge: { state: "no_campaign", campaign: null, protocol: 1 } }));
	assert.ok(!sent.some((r) => r.type === "get_session_stats"));
});

test("/compact with instructions; the chat is read again after it, the summary first", () => {
	const { model, feed, reply, sent, last } = chat();
	feed(hello());
	reply("get_messages", { messages: [{ role: "user", content: "old" }] });
	model.submit("/compact  keep the plan's numbers ");
	assert.deepEqual({ ...last("compact"), id: undefined }, { type: "compact", customInstructions: "keep the plan's numbers", id: undefined });
	assert.equal(model.compacting, true);
	assert.match(model.footer(), /compacting/);
	model.submit("/compact");
	assert.equal(last("compact")!.customInstructions, undefined);
	const reads = sent.filter((r) => r.type === "get_messages").length;
	reply("compact", { summary: "S", tokensBefore: 150_000 });
	assert.equal(model.compacting, false);
	assert.equal(sent.filter((r) => r.type === "get_messages").length, reads + 1);
	reply("get_messages", { messages: [{ role: "compactionSummary", summary: "Earlier: the plan", tokensBefore: 150_000 }] });
	assert.deepEqual(shown(model, "compaction"), ["Earlier: the plan"]);
	assert.deepEqual(shown(model, "you"), []);
});

test("an automatic compaction: shown while it runs, and the chat read again after it", () => {
	const { model, feed, reply, sent } = chat();
	feed(hello());
	reply("get_messages", { messages: [] });
	feed({ type: "compaction_start", reason: "threshold" });
	assert.equal(model.compacting, true);
	const reads = sent.filter((r) => r.type === "get_messages").length;
	feed({ type: "compaction_end", reason: "threshold", result: { summary: "S", tokensBefore: 1 }, aborted: false });
	assert.equal(model.compacting, false);
	assert.equal(sent.filter((r) => r.type === "get_messages").length, reads + 1);
	reply("get_messages", { messages: [] });
	feed({ type: "compaction_start", reason: "manual" });
	feed({ type: "compaction_end", reason: "manual", aborted: false, errorMessage: "too short" });
	assert.match((model.items.at(-1) as any).text, /the compaction failed: too short/);
});

test("a chat opened while pi compacts says so", () => {
	const { model, feed } = chat();
	feed(hello({ bridge: { state: "running", campaign: "camp-1", protocol: 1, compacting: true } }));
	assert.equal(model.compacting, true);
});

test("/compact waits while the agent works", () => {
	const { model, feed, sent } = chat();
	feed(hello());
	feed({ type: "agent_start" });
	model.submit("/compact");
	assert.ok(!sent.some((r) => r.type === "compact"));
});

test("the agent's latest finished reply with text is the one that shows its time", () => {
	const agent = (text: string, timestamp: number, streaming = false): Item =>
		({ rev: 0, kind: "agent", streaming, message: { role: "assistant", content: [{ type: "text", text }], timestamp } });
	const items: Item[] = [agent("First.", 1), agent("Second.", 2), agent("", 3), agent("writing", 4, true)];
	assert.equal(lastAgentItem(items), items[1]);
	assert.equal(lastAgentItem([{ rev: 0, kind: "you", text: "go" }]), null);
	const now = new Date(2026, 10, 20, 15, 0).getTime();
	assert.equal(messageTime(new Date(2026, 10, 20, 9, 5).getTime(), now), "09:05");
	assert.equal(messageTime(new Date(2026, 10, 18, 14, 10).getTime(), now), "18 Nov, 14:10");
});
