import { test } from "node:test";
import assert from "node:assert/strict";
import {
	addMessage, autoCompaction, buildRows, compactionLine, filterRows, inCampaign, journalRow, lastAgentKey, latestPage, Live, mergeJournal, messageTime, nextTurn, plotRows, prepend,
	subagentsLine, workersOf, type Entry, type Row, type Step,
} from "../src/logic/chat.ts";
import { clock, contextLine, answerGiven, countdown, dialogTitle, duration, flowsLine, nextDialogs, openQuestions, runCard } from "../src/logic/run.ts";

const user = (text: string, ts: number): Entry => ({ type: "message", id: `u${ts}`, message: { role: "user", content: text, timestamp: ts } });
const assistant = (content: any[], ts: number): Entry => ({ type: "message", id: `a${ts}`, message: { role: "assistant", content, timestamp: ts } });
const result = (id: string, text: string, ts: number, extra: any = {}): Entry => ({
	type: "message", id: `r${ts}`,
	message: { role: "toolResult", toolCallId: id, toolName: "bash", content: [{ type: "text", text }], isError: false, timestamp: ts, ...extra },
});
const call = (id: string, name: string, args: any = {}) => ({ type: "toolCall", id, name, arguments: args });

test("steps are folded into one row per run of tool calls, with each command and its output", () => {
	const rows = buildRows([
		user("go", 1),
		assistant([{ type: "text", text: "Looking." }, call("c1", "bash", { command: "ls" }), call("c2", "read", { path: "x" })], 2),
		result("c1", "a\nb", 3), result("c2", "content", 4),
		assistant([{ type: "text", text: "Done." }], 5),
	], null, new Map());
	assert.deepEqual(rows.map((r) => r.kind), ["user", "assistant", "steps", "assistant"]);
	const steps = (rows[2] as Extract<Row, { kind: "steps" }>).steps;
	assert.deepEqual(steps.map((s) => [s.name, s.result, s.done]), [["bash", "a\nb", true], ["read", "content", true]]);
});

test("a question is a card of its own, done once its result is in", () => {
	const args = { mode: "blocking", header: "Next", question: "Which?", options: [{ label: "A" }, { label: "B" }] };
	const open = buildRows([assistant([call("q1", "ask_operator", args)], 1)], null, new Map());
	assert.deepEqual(open.map((r) => r.kind), ["question"]);
	assert.equal((open[0] as any).done, false);
	const done = buildRows([assistant([call("q1", "ask_operator", args)], 1), result("q1", "The operator (Anna) chose: 1. A", 2)], null, new Map());
	assert.equal((done[0] as any).done, true);
	assert.match((done[0] as any).result, /Anna/);
});

test("a file the agent wrote in its folder is a chip; a figure in a tool result is shown", () => {
	const rows = buildRows([
		assistant([call("w1", "write", { path: "/scratch/campaigns/c1/spec.md", content: "x" }), call("v1", "read", { path: "plots/a.png" })], 1),
		result("w1", "ok", 2),
		result("v1", "", 3, { content: [{ type: "image", data: "AAAA", mimeType: "image/png" }] }),
	], null, new Map(), "/scratch/campaigns/c1");
	assert.deepEqual(rows.map((r) => r.kind), ["steps", "chip", "steps", "figure"]);
	assert.deepEqual([(rows[1] as any).path, (rows[1] as any).action], ["spec.md", "wrote"]);
	assert.equal(inCampaign("/etc/passwd", "/scratch/campaigns/c1"), null);
});

test("the message being written, then its end, is shown once", () => {
	const live = new Live();
	let entries: Entry[] = [user("hi", 1)];
	const on = (m: any) => { entries = addMessage(entries, m); };
	live.apply({ type: "message_start", message: { role: "assistant", content: [], timestamp: 2 } }, on);
	live.apply({ type: "message_update", assistantMessageEvent: { type: "text_delta", contentIndex: 0, delta: "Hel" } }, on);
	live.apply({ type: "message_update", assistantMessageEvent: { type: "text_delta", contentIndex: 0, delta: "lo" } }, on);
	let rows = buildRows(entries, live.streaming, live.running);
	assert.deepEqual(rows.map((r) => [r.kind, (r as any).text, (r as any).streaming]), [["user", "hi", undefined], ["assistant", "Hello", true]]);
	const final = { role: "assistant", content: [{ type: "text", text: "Hello" }], timestamp: 2 };
	live.apply({ type: "message_end", message: final }, on);
	entries = addMessage(entries, final);            // also read from the session file: once
	rows = buildRows(entries, live.streaming, live.running);
	assert.deepEqual(rows.map((r) => [r.kind, (r as any).streaming]), [["user", undefined], ["assistant", false]]);
});

test("earlier entries are added before, each once", () => {
	const shown = [user("b", 2), user("c", 3)];
	const all = prepend([user("a", 1), user("b", 2)], shown);
	assert.deepEqual(all.map((e) => e.message!.content), ["a", "b", "c"]);
});

test("after a reconnect, what was missed comes behind what is shown", () => {
	const text = (es: Entry[]) => es.map((e) => e.message?.content ?? e.summary);
	const live = (t: string, ts: number): Entry => ({ type: "message", message: { role: "user", content: t, timestamp: ts } });
	const restarted: Entry = { type: "divider", summary: "restarted" };
	const page = [user("b", 2), user("c", 3), user("d", 4), user("e", 5)];
	// an earlier part, a divider seen live, and a message newer than the page
	assert.deepEqual(text(latestPage(page, [user("a", 1), user("b", 2), restarted, user("c", 3), live("f", 6)])),
		["a", "b", "restarted", "c", "d", "e", "f"]);
	assert.deepEqual(text(latestPage(page, [])), ["b", "c", "d", "e"]);
	assert.deepEqual(text(latestPage(page, [live("f", 6)])), ["b", "c", "d", "e", "f"]);
	// so many missed that nothing shown is in the page: the older ones are read again as earlier parts
	assert.deepEqual(text(latestPage(page, [user("a", 1)])), ["b", "c", "d", "e"]);
	const twice = latestPage(page, latestPage(page, []));
	assert.equal(twice.length, 4);
	const seen: Entry = { type: "compaction", summary: "kept", auto: true };
	assert.deepEqual(latestPage([{ type: "compaction", id: "c1", summary: "kept" }], [seen]), [seen]);
});

test("parallel tool results with one timestamp are each kept", () => {
	const both = [result("c1", "a", 3), result("c2", "b", 3)].reduce((es, e) => addMessage(es, e.message!), [] as Entry[]);
	assert.deepEqual(both.map((e) => e.message!.toolCallId), ["c1", "c2"]);
	assert.equal(addMessage(both, both[0].message!).length, 2);
});

test("the turn a chat opens with: only what is being written now", () => {
	const update = (id: string, n: number) => ({ type: "tool_execution_update", toolCallId: id, n });
	let turn: any[] = [];
	for (const e of [{ type: "message_update" }, update("a", 1), update("b", 1), update("a", 2), { type: "queue_update" }]) turn = nextTurn(turn, e);
	assert.deepEqual(turn, [{ type: "message_update" }, update("b", 1), update("a", 2)]);
	assert.deepEqual(nextTurn([...turn], { type: "message_end" }), []);
	assert.deepEqual(nextTurn([...turn], { type: "session_changed" }), []);
	assert.deepEqual(nextTurn([...turn], { type: "bridge_state", state: "restarting" }), []);
	assert.equal(nextTurn(turn, { type: "bridge_state", state: "running" }), turn);
});

test("a switch of the model is a divider with who switched", () => {
	const row = journalRow({ seq: 4, ts: "2026-11-16T14:02:00Z", author: "human", by: "Anna", text: "MODEL: glm, no thinking" });
	assert.deepEqual(row, { kind: "divider", key: "j:4", text: "Anna: the model glm, no thinking" });
	const named = journalRow({ seq: 5, ts: "2026-11-16T14:03:00Z", author: "human", by: "Anna", text: "MODEL: opus, thinking high" },
		(id) => (id === "opus" ? "Opus 5.5" : id));
	assert.deepEqual(named, { kind: "divider", key: "j:5", text: "Anna: the model Opus 5.5, thinking high" });
});

test("the history read again adds no compaction twice", () => {
	const compaction: Entry = { type: "compaction", id: "c1", summary: "kept", tokensBefore: 144_000 };
	const once = prepend([user("a", 1), compaction, user("b", 2)], []);
	const twice = prepend([user("a", 1), compaction, user("b", 2)], once);
	assert.equal(twice.filter((e) => e.type === "compaction").length, 1);
	assert.equal(twice.length, 3);
});

test("a compaction seen live keeps that pi started it when the history is read again", () => {
	const live: Entry = { type: "compaction", summary: "kept", tokensBefore: 144_000, auto: true };    // no id
	const fromFile: Entry = { type: "compaction", id: "c1", summary: "kept", tokensBefore: 144_000 };
	const merged = prepend([user("a", 1), fromFile], [live]);
	assert.deepEqual(merged.filter((e) => e.type === "compaction"), [live]);
	const rows = buildRows(merged, null, new Map());
	assert.equal(compactionLine(rows.find((r) => r.kind === "compaction") as any), "context auto-compacted (144k tokens summarized)");
});

test("the compaction's divider says whether pi started it", () => {
	assert.ok(autoCompaction("threshold") && autoCompaction("overflow"));
	assert.ok(!autoCompaction("manual") && !autoCompaction(undefined));
	assert.equal(compactionLine({ tokensBefore: 144_000, auto: true }), "context auto-compacted (144k tokens summarized)");
	assert.equal(compactionLine({ tokensBefore: 61_400 }), "context compacted (61k tokens summarized)");
	assert.equal(compactionLine({}), "context compacted");
});

test("a tool call running shows its subagents' state", () => {
	const live = new Live();
	live.apply({ type: "tool_execution_start", toolCallId: "s1", toolName: "analyze", args: { tasks: [{ task: "fit" }] } }, () => {});
	live.apply({ type: "tool_execution_update", toolCallId: "s1", partialResult: { content: [{ type: "text", text: "0/1 done" }], details: { workers: [{ task: "fit", state: "running" }] } } }, () => {});
	const rows = buildRows([], null, live.running);
	assert.deepEqual(rows.map((r) => r.kind), ["subagents"]);
	const step = (rows[0] as Extract<Row, { kind: "subagents" }>).step;
	assert.equal(step.workers![0].state, "running");
	assert.equal(step.done, false);
	assert.equal(subagentsLine(step), "1 analyst at work, 0 done");
});

test("subagents are a row of their own, never folded into the steps", () => {
	const entries: Entry[] = [
		{ type: "message", message: { role: "assistant", content: [
			{ type: "toolCall", id: "b1", name: "bash", arguments: { command: "ls" } },
			{ type: "toolCall", id: "r1", name: "review", arguments: { tasks: [{ task: "the report" }] } },
			{ type: "toolCall", id: "b2", name: "bash", arguments: { command: "ls plots" } },
		] } },
		{ type: "message", message: { role: "toolResult", toolCallId: "b1", content: [{ type: "text", text: "spec.md" }] } },
		{ type: "message", message: { role: "toolResult", toolCallId: "r1", content: [{ type: "text", text: "1/1 reviews done" }],
			details: { workers: [{ task: "the report", state: "done" }] } } },
	];
	const rows = buildRows(entries, null, new Map());
	assert.deepEqual(rows.map((r) => r.kind), ["steps", "subagents", "steps"]);
	assert.equal(subagentsLine((rows[1] as Extract<Row, { kind: "subagents" }>).step), "1 reviewer, done");
	assert.deepEqual(filterRows(rows, "conversation").map((r) => r.kind), ["subagents"]);
});

test("a subagent call shows its tasks before its first update, and how it ended", () => {
	const starting: Step = { toolCallId: "a", name: "analyze", args: { tasks: [{ task: "fit" }, { task: "plot" }] }, done: false };
	assert.deepEqual(workersOf(starting).map((w) => [w.task, w.state]), [["fit", "running"], ["plot", "running"]]);
	assert.equal(subagentsLine(starting), "2 analysts at work, 0 done");
	const ended: Step = { ...starting, done: true, workers: [{ task: "fit", state: "done" }, { task: "plot", state: "failed" }] };
	assert.equal(subagentsLine(ended), "2 analysts, 1 done, 1 failed");
});

test("the filter: everything, the conversation, the decisions", () => {
	const rows: Row[] = [
		{ kind: "user", key: "u", text: "go" },
		{ kind: "steps", key: "s", steps: [] },
		{ kind: "journal", key: "j", label: "DECISION", text: "S1 next" },
		{ kind: "question", key: "q", toolCallId: "q", args: {}, done: false },
	];
	assert.equal(filterRows(rows, "everything").length, 4);
	assert.deepEqual(filterRows(rows, "conversation").map((r) => r.key), ["u", "j", "q"]);
	assert.deepEqual(filterRows(rows, "decisions").map((r) => r.key), ["j", "q"]);
});

test("journal lines: decisions highlighted, phases as dividers, notes with who", () => {
	assert.equal(journalRow({ seq: 1, ts: "2026-11-16T14:00:00Z", author: "agent", text: "PHASE: S2a processing" })!.kind, "divider");
	const d = journalRow({ seq: 2, ts: "2026-11-16T14:00:00Z", author: "agent", text: "DECISION: go on" }) as any;
	assert.deepEqual([d.label, d.text], ["DECISION", "go on"]);
	const n = journalRow({ seq: 3, ts: "2026-11-16T14:00:00Z", author: "human", text: "septum changed", by: "Anna" }) as any;
	assert.deepEqual([n.label, n.by], ["NOTE", "Anna"]);
	assert.equal(journalRow({ seq: 4, ts: "2026-11-16T14:00:00Z", author: "agent", text: "plain note" }), null);
	const merged = mergeJournal([{ kind: "user", key: "u1", text: "a", ts: 1000 }, { kind: "user", key: "u2", text: "b", ts: 3000 }],
		[{ kind: "journal", key: "j", label: "DECISION", text: "x", ts: 2000 }]);
	assert.deepEqual(merged.map((r) => r.key), ["u1", "j", "u2"]);
});

test("the run card: n of N, the time left, the method, no middle dot", () => {
	const now = Date.parse("2026-11-16T15:00:00Z");
	const plan = { running: true, phase: "running", plan: "injections", tag: "t_003", iteration: 6,
		injections_planned: 20, method_id: "m07", ends_at: "2026-11-16T16:50:00Z", ends_rough: false };
	const card = runCard(plan, now)!;
	assert.equal(card.progress, `7 of 20, about 1 h 50 left, ends around ${clock(plan.ends_at)}, m07`);
	assert.equal(card.title, "injections, run t_003");
	assert.ok(!card.progress.includes("·") && !card.title.includes("·"));
	// it counts down between the run's writes
	assert.match(runCard(plan, now + 50 * 60_000)!.progress, /about 1 h left/);
	assert.match(runCard({ ...plan, ends_rough: true }, now)!.progress, /roughly 1 h 50 left/);
	assert.equal(runCard(plan, Date.parse("2026-11-16T17:00:00Z"))!.progress,
		`7 of 20, running late, due ${clock(plan.ends_at)}, m07`);
	// a run from before the estimate: no time
	assert.equal(runCard({ ...plan, ends_at: undefined }, now)!.progress, "7 of 20, m07");
	assert.equal(runCard({ running: false }, now), null);
	const asked = runCard({ ...plan, stop_requested: { by: "Anna", at: "2026-11-16T14:02:00Z" } }, now)!;
	assert.match(asked.stopRequested!, /asked by Anna/);
	assert.equal(asked.progress, "7 of 20, m07");      // it ends after this injection
});

test("times as the page says them", () => {
	assert.equal(duration(40), "40 s");
	assert.equal(duration(12 * 60), "12 min");
	assert.equal(duration(110 * 60), "1 h 50");
	assert.equal(duration(120 * 60), "2 h");
	assert.equal(countdown(Date.now() + 90_500, Date.now()), "1:30");
	assert.match(clock("2026-11-16T14:02:00"), /^\d\d:\d\d$/);
});

test("which dialog belongs to which card", () => {
	const qs = openQuestions([
		{ request: { id: "d1", title: JSON.stringify({ ask_operator: "t1", deadline: 1000 }) }, tool: { args: { header: "H" } } },
		{ request: { id: "d2", title: "Pick one" }, tool: null },
	]);
	assert.deepEqual(qs, [{ dialogId: "d1", toolCallId: "t1", deadline: 1000, reopening: false, args: { header: "H" } }]);
	assert.equal(dialogTitle("not json"), null);
});

test("a held question keeps its place until it opens again", () => {
	const ask = (id: string, call: string, deadline: number | null) => ({ type: "extension_ui_request", method: "select", id,
		title: JSON.stringify({ ask_operator: call, deadline }) });
	const tools = [{ toolCallId: "t1", args: { header: "H" } }];
	const ids = (ds: any[]) => ds.map((d) => [d.request.id, !!d.reopening]);
	const open = [ask("d1", "t1", 1000), ask("d2", "t2", null)].reduce((ds, e) => nextDialogs(ds, e, tools), [] as any[]);
	const held = nextDialogs(open, { type: "dialog_closed", id: "d1", reason: "answered", toolCallId: "t1" }, tools);
	assert.deepEqual(ids(held), [["d1", true], ["d2", false]]);
	const again = nextDialogs(held, ask("d3", "t1", null), tools);
	assert.deepEqual(ids(again), [["d3", false], ["d2", false]]);
	assert.deepEqual(openQuestions(again)[0], { dialogId: "d3", toolCallId: "t1", deadline: null, reopening: false, args: { header: "H" } });
	// an answer closes it; so do an abort, a chat switch and pi's exit while it reopens
	assert.deepEqual(ids(nextDialogs(open, { type: "dialog_closed", id: "d1", reason: "answered", answer: { chose: 1 } }, tools)), [["d2", false]]);
	assert.deepEqual(ids(nextDialogs(open, { type: "dialog_closed", id: "d1", reason: "timeout" }, tools)), [["d2", false]]);
	assert.deepEqual(ids(nextDialogs(held, { type: "tool_execution_end", toolCallId: "t1" }, tools)), [["d2", false]]);
	assert.deepEqual(ids(nextDialogs(held, { type: "session_changed" }, tools)), [["d2", false]]);
	assert.deepEqual(ids(nextDialogs(held, { type: "bridge_state", state: "stopped" }, tools)), [["d2", false]]);
	assert.deepEqual(ids(nextDialogs(held, { type: "bridge_state", state: "running" }, tools)), ids(held));
});

test("what was touched last is the answer", () => {
	assert.deepEqual(answerGiven(1, "typed before"), { chose: 1 });
	assert.deepEqual(answerGiven(null, " my own "), { wrote: "my own" });
	assert.equal(answerGiven(null, "  "), null);
});

test("the flows come from gas.json alone: unknown without it, never safe", () => {
	const now = Date.parse("2026-11-16T14:00:10Z");
	assert.deepEqual(flowsLine(null, now), { ok: false, text: "flows unknown: no reading of the gas devices", unsafe: [] });
	assert.equal(flowsLine({ read_at: "2026-11-16T14:00:00Z", devices: {} }, now).text, "no gas lines");
	const safe = flowsLine({ read_at: "2026-11-16T14:00:00Z", devices: { N2: { setpoint: 0, readback: 0.1, unit: "ml/min", safe_value: 0, error: null } } }, now);
	assert.equal(safe.ok, true);
	assert.match(safe.text, /all flows at their safe values \(read 10 s ago\)/);
	const open = flowsLine({ read_at: "2026-11-16T14:00:00Z", devices: {
		N2: { setpoint: 20, readback: 19.9, unit: "ml/min", safe_value: 0, error: null },
		CH4: { setpoint: null, readback: null, unit: null, safe_value: 0, error: "TimeoutError" } } }, now);
	assert.equal(open.ok, false);
	assert.deepEqual(open.unsafe, ["N2", "CH4"]);
});

test("the context window, and unknown after a compaction", () => {
	assert.equal(contextLine({ contextUsage: { tokens: 60000, contextWindow: 200000, percent: 30 } }), "context: 60k of 200k (30%)");
	assert.match(contextLine({ contextUsage: { tokens: null, contextWindow: 200000, percent: null } }), /unknown until the next reply/);
});

test("a document's links stay in the campaign's folder; web addresses are text", async () => {
	const { resolve, isWebAddress } = await import("../src/logic/paths.ts");
	assert.equal(resolve("report/report.md", "../plots/a.png"), "plots/a.png");
	assert.equal(resolve("spec.md", "./rules.md#x"), "rules.md");
	assert.equal(resolve("spec.md", "plots/my%20plot%C3%B6.png"), "plots/my plotö.png");
	assert.equal(resolve("spec.md", "plots/100%.png"), "plots/100%.png");
	assert.equal(resolve("spec.md", "%2e%2e/%2e%2e/etc/passwd"), null);
	assert.equal(resolve("spec.md", "../../etc/passwd"), null);
	assert.equal(resolve("spec.md", "/etc/passwd"), null);
	assert.equal(resolve("spec.md", "https://evil.example/x.png"), null);
	assert.equal(resolve("spec.md", "javascript:alert(1)"), null);
	assert.ok(isWebAddress("http://x") && isWebAddress("//x") && !isWebAddress("plots/a.png"));
});

test("a new campaign sends a model or a level only when it differs from what pi starts with", async () => {
	const { optionsToSend, modelLine } = await import("../src/logic/models.ts");
	const models = { start: "glm", thinking: { glm: null, opus: "high" } };
	assert.deepEqual(optionsToSend(models, null, null), {});
	assert.deepEqual(optionsToSend(models, "glm", "high"), {});                 // glm takes no level
	assert.deepEqual(optionsToSend(models, "opus", null), { model: "opus" });
	assert.deepEqual(optionsToSend(models, "opus", "high"), { model: "opus" }); // its own level
	assert.deepEqual(optionsToSend(models, "opus", "medium"), { model: "opus", thinking: "medium" });
	assert.deepEqual(optionsToSend(models, "gpt-9", null), {});                 // not on offer
	assert.deepEqual(optionsToSend({ start: null, thinking: {} }, null, null), {});
	assert.equal(modelLine("opus", "high"), "opus, thinking high");
	assert.equal(modelLine("glm", "off"), "glm");
	assert.equal(modelLine(null, null), "");
	const labelled = { start: "opus", test: "glm", thinking: { opus: "high", glm: null }, labels: { glm: "GLM-5.3-flash" } };
	assert.equal(modelLine("glm", null, labelled), "GLM-5.3-flash");
	assert.equal(modelLine("opus", "high", labelled), "opus, thinking high");      // no label: its short name
});

test("a notification for each need once; one that comes back is new again", async () => {
	const { newNeeds } = await import("../src/logic/run.ts");
	const seen = new Set<string>();
	const q = { setup: "a", kind: "question" as const, text: "Next", dialogId: "d1" };
	const kill = { setup: "a", kind: "alert" as const, text: "emergency stop engaged" };
	assert.deepEqual(newNeeds(seen, [q]), [q]);
	assert.deepEqual(newNeeds(seen, [q]), []);                 // a reconnect's snapshot: the same dialog
	assert.deepEqual(newNeeds(seen, [q, kill]), [kill]);
	assert.deepEqual(newNeeds(seen, [q]), []);
	assert.deepEqual(newNeeds(seen, [q, kill]), [kill]);       // engaged again
	assert.deepEqual(newNeeds(seen, [{ ...q, setup: "b" }]), [{ ...q, setup: "b" }]);
});

test("figures by the phase that had begun when each was saved, newest first", async () => {
	const { figuresOf, groupByPhase } = await import("../src/logic/panel.ts");
	const at = (iso: string) => Date.parse(iso) / 1000;
	const figures = figuresOf([
		{ path: "plots/a.png", name: "plots/a.png", kind: "image", modified: at("2026-11-16T10:00:00Z") },
		{ path: "plots/b.png", name: "plots/b.png", kind: "image", modified: at("2026-11-16T12:00:00Z") },
		{ path: "plots/c.png", name: "plots/c.png", kind: "image", modified: at("2026-11-16T14:00:00Z") },
		{ path: "figs/old/d.png", name: "figs/old/d.png", kind: "image", modified: at("2026-11-16T09:00:00Z") },
		{ path: "notes.md", name: "notes.md", kind: "text", modified: 0 },
	]);
	// every image in the campaign's folder, not only plots/
	assert.deepEqual(figures.map((f) => f.path), ["plots/c.png", "plots/b.png", "plots/a.png", "figs/old/d.png"]);
	const journal = [
		{ seq: 1, ts: "2026-11-16T11:00:00Z", author: "agent", text: "PHASE: S1 screening" },
		{ seq: 2, ts: "2026-11-16T13:00:00Z", author: "agent", text: "PHASE: S2a processing" },
		{ seq: 3, ts: "2026-11-16T13:30:00Z", author: "agent", text: "DECISION: keep the column" },
	];
	assert.deepEqual(groupByPhase(figures, journal).map((g) => [g.phase, g.figures.map((f) => f.path)]), [
		["S2a processing", ["plots/c.png"]], ["S1 screening", ["plots/b.png"]], ["before the first phase", ["plots/a.png", "figs/old/d.png"]],
	]);
});

test("the journal by author and kind, newest first", async () => {
	const { filterJournal, journalKind } = await import("../src/logic/panel.ts");
	const entries = [
		{ seq: 1, ts: "t", author: "agent", text: "DECISION: keep the column" },
		{ seq: 2, ts: "t", author: "human", text: "Changed the septum", by: "Anna" },
		{ seq: 3, ts: "t", author: "human", text: "ANSWER to \"Next\": chose 1 (A)", by: "Anna" },
		{ seq: 4, ts: "t", author: "agent", text: "ran the standard" },
	];
	assert.deepEqual(entries.map(journalKind), ["DECISION", "NOTE", "ANSWER", "other"]);
	assert.deepEqual(filterJournal(entries, "all", "all").map((e) => e.seq), [4, 3, 2, 1]);
	assert.deepEqual(filterJournal(entries, "human", "all").map((e) => e.seq), [3, 2]);
	assert.deepEqual(filterJournal(entries, "all", "DECISION").map((e) => e.seq), [1]);
});

test("an analyst's listed task finds its step, shortened or not", async () => {
	const { sameTask } = await import("../src/logic/panel.ts");
	assert.ok(sameTask("Integrate the peaks", "Integrate  the\npeaks"));
	assert.ok(sameTask("Integrate the peaks of run t_003 and…", "Integrate the peaks of run t_003 and compare them"));
	assert.ok(!sameTask("Integrate the peaks", "Integrate the peaks again"));
	assert.ok(!sameTask(null, "x"));
});

test("saved figures join the chat at their time, within the chat's time", () => {
	const files = [
		{ path: "plots/a.png", kind: "image", modified: 10 },
		{ path: "plots/b.png", kind: "image", modified: 30 },
		{ path: "figs/c.png", kind: "image", modified: 40 },
		{ path: "spec.md", kind: "text", modified: 20 },
	];
	assert.deepEqual(plotRows(files, 5000, null).map((r) => r.key), ["p:plots/a.png", "p:plots/b.png", "p:figs/c.png"]);
	assert.deepEqual(plotRows(files, 5000, 20000).map((r) => r.key), ["p:plots/a.png"]);
	const merged = mergeJournal([{ kind: "user", key: "u", text: "hi", ts: 20000 }], plotRows(files, 0, null));
	assert.deepEqual(merged.map((r) => r.key), ["p:plots/a.png", "u", "p:plots/b.png", "p:figs/c.png"]);
});

test("a figure over its cap is not a thumbnail: it is named as too large", async () => {
	const { figuresOf, tooLargeFigures } = await import("../src/logic/panel.ts");
	const files = [
		{ path: "plots/a.png", name: "plots/a.png", kind: "image", modified: 2, too_large: false },
		{ path: "plots/huge.png", name: "plots/huge.png", kind: "image", modified: 3, too_large: true },
	];
	assert.deepEqual(figuresOf(files).map((f) => f.path), ["plots/a.png"]);
	assert.deepEqual(tooLargeFigures(files).map((f) => f.path), ["plots/huge.png"]);
	assert.deepEqual(plotRows(files, 0, null).map((r: any) => r.path), ["plots/a.png"]);   // nor in the chat
});

test("runs and their injections newest first, by date and time, not by label", async () => {
	const { newestRunsFirst, newestInjectionsFirst } = await import("../src/logic/panel.ts");
	const runs = [
		{ tag: "injections_002", written: "2026-11-17T09:00:00Z", injections: [] },
		{ tag: "injections_010", written: "2026-11-18T15:00:00Z", injections: [] },
		{ tag: "sweep_003", written: "2026-11-17T11:00:00Z", injections: [] },
		{ tag: "sweep_011", written: null, injections: [] },
		{ tag: "standard_001", written: "2026-11-16T16:30:00Z", injections: [] },
	];
	assert.deepEqual(newestRunsFirst(runs).map((r) => r.tag), ["injections_010", "sweep_003", "injections_002", "standard_001", "sweep_011"]);
	const injections = [
		{ method_id: "a", injection_time: "2026-11-17T09:00:00Z" },
		{ method_id: "b", injection_time: "2026-11-17T09:20:00Z" },
		{ method_id: "c", injection_time: "2026-11-17T09:40:00Z" },
	];
	assert.deepEqual(newestInjectionsFirst(injections).map((x) => [x.injection.method_id, x.n]), [["c", 3], ["b", 2], ["a", 1]]);
});

test("the agent's latest finished message is the one that shows its time", () => {
	const rows = buildRows([
		user("go", 1),
		assistant([{ type: "text", text: "First." }], 2),
		assistant([{ type: "text", text: "Second." }, call("c1", "bash", { command: "ls" })], 3),
		result("c1", "a", 4),
		assistant([call("c2", "bash", { command: "pwd" })], 5),
	], { blocks: [{ type: "text", text: "writing" }], ts: 6 }, new Map());
	assert.equal(lastAgentKey(rows), "assistant:3");
	assert.equal(lastAgentKey(buildRows([user("go", 1)], null, new Map())), null);
});

test("a message's time is the clock today, with its date before", () => {
	const now = new Date(2026, 10, 20, 15, 0).getTime();
	assert.equal(messageTime(new Date(2026, 10, 20, 9, 5).getTime(), now), "09:05");
	assert.equal(messageTime(new Date(2026, 10, 18, 14, 10).getTime(), now), "18 Nov, 14:10");
});
