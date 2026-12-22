import { test } from "node:test";
import assert from "node:assert/strict";
import {
	askOverDialog, type AskParams, asksOperator, banner, Countdown, dialogOptions, dialogTitle, invalid, MAX_ANSWER, mmss,
	notifyArgs, notifyProblem, parseAnswer, resultText, timedWait, timing, TIMED_WAIT_MS,
} from "../lab-agent-ask/logic.ts";

const base: AskParams = {
	mode: "timed",
	header: "Next phase",
	question: "Screen oven temperatures next, or pressures?",
	options: [{ label: "Temperatures" }, { label: "Pressures" }],
	recommended: 1,
};

test("the wait is fixed at 15 minutes", () => {
	assert.equal(TIMED_WAIT_MS, 15 * 60_000);
});

test("a shorter wait only for a test, away from the gateway; refused anywhere else", () => {
	assert.deepEqual(timedWait({}), { ms: TIMED_WAIT_MS });
	assert.deepEqual(timedWait({ LAB_AGENT_ASK_TEST_WAIT_MS: "300" }), { ms: 300 });
	// in the agent's container (and wherever pi talks to the gateway) it is a misconfiguration
	const box = timedWait({ LAB_AGENT_ASK_TEST_WAIT_MS: "300", LAB_AGENT_GATE_SOCK: "/run/lab-agent-gate/agent.sock" });
	assert.match((box as { error: string }).error, /LAB_AGENT_ASK_TEST_WAIT_MS is for tests only/);
	for (const bad of ["", "0", "-5", "abc", "1.5", "1e3", " 300", String(TIMED_WAIT_MS + 1)]) {
		const r = timedWait({ LAB_AGENT_ASK_TEST_WAIT_MS: bad });
		assert.ok("error" in r, `${JSON.stringify(bad)} gave ${JSON.stringify(r)}`);
	}
});

test("invalid calls are named", () => {
	assert.equal(invalid(base), null);
	assert.equal(invalid({ ...base, mode: "blocking", recommended: undefined }), null);
	assert.match(invalid({ ...base, recommended: undefined }) ?? "", /timed question needs recommended/);
	assert.match(invalid({ ...base, recommended: 3 }) ?? "", /recommended must be/);
	assert.match(invalid({ ...base, options: [{ label: "only" }] }) ?? "", /2 to 4 options/);
	assert.equal(invalid({ ...base, header: "Hints to keep" }), null);
	assert.equal(invalid({ ...base, header: "Which detector settings?!" }), "header is 25 characters; the limit is 24, shorten it");
	assert.match(invalid({ ...base, mode: "urgent" as never }) ?? "", /mode must be/);
});

test("the text limits match the gateway's (notify.py)", () => {
	const two = (o: { label: string; description?: string }) => ({ ...base, options: [{ label: "a" }, o] });
	assert.equal(invalid({ ...base, question: "x".repeat(1000) }), null);
	assert.equal(invalid({ ...base, question: "line one\nline two" }), null);
	assert.match(invalid({ ...base, question: "x".repeat(1001) }) ?? "", /is 1001 characters; the limit is 1000/);
	assert.match(invalid(two({ label: "" })) ?? "", /option 2 has no label/);
	assert.match(invalid(two({ label: "x".repeat(61) })) ?? "", /option 2 label is 61 characters; the limit is 60/);
	assert.match(invalid(two({ label: "b", description: "x".repeat(201) })) ?? "", /is 201 characters; the limit is 200/);
	assert.match(invalid({ ...base, question: "run ```x```" }) ?? "", /backtick/);
	assert.match(invalid({ ...base, question: "see https://example.org" }) ?? "", /link/);
	assert.match(invalid(two({ label: "WWW.example.org" })) ?? "", /link/);
	assert.match(invalid({ ...base, question: "hidden\u202eevil" }) ?? "", /control character/);
	assert.match(invalid({ ...base, header: "two\nlines" }) ?? "", /control character/);
});

test("what the model reads back for each outcome", () => {
	assert.equal(resultText(base, { kind: "chose", index: 2 }), "The operator chose: 2. Pressures");
	const wrote = resultText(base, { kind: "wrote", text: "do both" });
	assert.match(wrote, /^The operator wrote: do both\n/);
	assert.match(wrote, /chooses none of your options.*approval.*not given.*ask again/);
	assert.equal(resultText(base, { kind: "timeout" }),
		"No answer within 15 minutes. Proceed with your recommendation: 1. Temperatures, and say so in the journal.");
	assert.match(resultText(base, { kind: "dismissed" }), /closed the question without answering.*wait/);
	assert.match(resultText(base, { kind: "no_ui" }), /^Error: no operator can be asked here/);
});

test("the countdown expires unless the operator touches it", () => {
	const c = new Countdown(0);
	assert.equal(c.expired(TIMED_WAIT_MS - 1), false);
	assert.equal(c.expired(TIMED_WAIT_MS), true);
	const touched = new Countdown(0);
	touched.touch();
	assert.equal(touched.expired(10 * TIMED_WAIT_MS), false);
	assert.equal(touched.running, false);
});

test("the banner says what happens when", () => {
	const c = new Countdown(0);
	assert.equal(banner(base, c, 0), "Next phase · without an answer in 15:00 the agent takes 1. Temperatures");
	assert.equal(mmss(845_000), "14:05");
	c.touch();
	assert.match(banner(base, c, 0), /clock stopped/);
	assert.match(banner({ ...base, mode: "blocking" }, null, 0), /waits for your answer/);
});

test("a notification that was not sent is named, from the gateway's answer", () => {
	assert.equal(notifyProblem({ code: 0, stdout: '{"sent": true}', stderr: "" }), null);
	assert.equal(notifyProblem({ code: 0, stdout: '{"sent": false, "reason": "ConnectionError: down"}', stderr: "" }),
		"ConnectionError: down");
	assert.equal(notifyProblem({ code: 3, stdout: "", stderr: '{"error": "gateway_unreachable", "detail": "no socket"}' }),
		"gateway_unreachable: no socket");
	assert.match(notifyProblem({ code: 1, stdout: "", stderr: "Traceback" }) ?? "", /exited with 1/);
	assert.match(notifyProblem({ code: 0, stdout: "", stderr: "", killed: true }) ?? "", /timed out/);
});

test("a timed question that timed out says the operator was not notified", () => {
	const text = resultText(base, { kind: "timeout" }, "ConnectionError: down");
	assert.match(text, /Proceed with your recommendation/);
	assert.match(text, /operator was not notified \(ConnectionError: down\)/);
	assert.doesNotMatch(resultText(base, { kind: "timeout" }, null), /not notified/);
});

// --- RPC mode: the question as a `select` dialog ---

test("the dialog's title links it to the tool call and carries the deadline", () => {
	assert.deepEqual(JSON.parse(dialogTitle("call_7", 1_700_000_000_000)),
		{ ask_operator: "call_7", deadline: 1_700_000_000_000 });
	assert.deepEqual(JSON.parse(dialogTitle("call_7", null)), { ask_operator: "call_7", deadline: null });
});

test("the dialog's options are the labels plus free text", () => {
	assert.deepEqual(dialogOptions(base), ["Temperatures", "Pressures", "Type something."]);
});

test("answers in the bridge's format are read", () => {
	assert.deepEqual(parseAnswer('{"chose": 2, "by": "Anna"}', base), { kind: "chose", index: 2, by: "Anna" });
	assert.deepEqual(parseAnswer('{"wrote": " do both ", "by": "Anna"}', base), { kind: "wrote", text: "do both", by: "Anna" });
	assert.deepEqual(parseAnswer('{"dismissed": true, "by": "Anna"}', base), { kind: "dismissed", by: "Anna" });
	assert.deepEqual(parseAnswer('{"hold": true, "by": "Anna"}', base), { kind: "hold", by: "Anna" });
	assert.deepEqual(parseAnswer('{"chose": 1}', base), { kind: "chose", index: 1 });
});

test("a plain option label counts as that choice; cancelled is dismissed", () => {
	assert.deepEqual(parseAnswer("Pressures", base), { kind: "chose", index: 2 });
	assert.deepEqual(parseAnswer(undefined, base), { kind: "dismissed" });
});

test("an answer that can't be read is not an answer", () => {
	for (const value of [
		"Type something.",                         // free text chosen, but no text
		"neither",                                 // not a label, not JSON
		"42",                                      // JSON, but not an object
		"[1]",
		'{"chose": 0}', '{"chose": 3}', '{"chose": 1.5}', '{"chose": "1"}',
		'{"wrote": "   "}', `{"wrote": "${"x".repeat(MAX_ANSWER + 1)}"}`, '{"wrote": 5}',
		'{"dismissed": false}', '{"hold": "yes"}',
		'{"chose": 1, "wrote": "x"}',              // two answers in one
		'{"chose": 1, "extra": 1}',                // a key we don't know
		"{}",
		'{"chose": 1, "by": "Anna\\u001b]0;x"}',   // not a short name
		`{"chose": 1, "by": "${"a".repeat(41)}"}`,
		'{"chose": 1, "by": ""}',
		'{"chose": 1, "by": 7}',
	]) {
		assert.equal(parseAnswer(value, base), null, value);
	}
	assert.notEqual(parseAnswer(`{"wrote": "${"x".repeat(MAX_ANSWER)}"}`, base), null);
	assert.notEqual(parseAnswer('{"chose": 1, "by": "Dr. A-b_c 2"}', base), null);
});

test("the result names who answered", () => {
	assert.equal(resultText(base, { kind: "chose", index: 2, by: "Anna" }), "The operator (Anna) chose: 2. Pressures");
	assert.match(resultText(base, { kind: "wrote", text: "do both", by: "Anna" }), /^The operator \(Anna\) wrote: do both\n/);
	assert.match(resultText(base, { kind: "dismissed", by: "Anna" }), /^The operator \(Anna\) closed the question/);
});

/**
 * A stand-in for pi's `ctx.ui.select` in RPC mode: each call takes the next
 * scripted answer. An answer of `WAIT` is never given, so the dialog stays
 * open until its signal aborts, as pi's does (it then gives `undefined`).
 */
const WAIT = Symbol("wait");
function fakeSelect(answers: (string | undefined | typeof WAIT)[]) {
	const calls: { title: string; options: string[] }[] = [];
	const select = (title: string, options: string[], opts?: { signal?: AbortSignal }) => {
		calls.push({ title, options });
		const next = answers.shift();
		if (next !== WAIT) return Promise.resolve(next as string | undefined);
		return new Promise<string | undefined>((resolve) => {
			if (opts?.signal?.aborted) return resolve(undefined);
			opts?.signal?.addEventListener("abort", () => resolve(undefined), { once: true });
		});
	};
	return { select, calls, deadlines: () => calls.map((c) => JSON.parse(c.title).deadline) };
}

test("RPC: an answer ends the question", async () => {
	const f = fakeSelect(['{"chose": 2, "by": "Anna"}']);
	const o = await askOverDialog(base, "call_1", undefined, f.select);
	assert.deepEqual(o, { kind: "chose", index: 2, by: "Anna" });
	assert.equal(JSON.parse(f.calls[0].title).ask_operator, "call_1");
});

test("RPC: a blocking question has no deadline", async () => {
	const f = fakeSelect(['{"chose": 1}']);
	await askOverDialog({ ...base, mode: "blocking", recommended: undefined }, "c", undefined, f.select);
	assert.deepEqual(f.deadlines(), [null]);
});

test("RPC: a timed question with no answer ends as a timeout, by the extension's own clock", async () => {
	const f = fakeSelect([WAIT]);
	const started = Date.now();
	const o = await askOverDialog(base, "c", undefined, f.select, 50);
	assert.deepEqual(o, { kind: "timeout" });
	const deadline = f.deadlines()[0];
	assert.ok(deadline >= started + 50 && deadline <= Date.now(), `deadline ${deadline}`);
});

test("RPC: hold stops the clock for good, and the dialog opens again without a deadline", async () => {
	const f = fakeSelect(['{"hold": true, "by": "Anna"}', WAIT, '{"chose": 1, "by": "Anna"}']);
	const tool = new AbortController();
	// the second dialog waits well past the 30 ms wait; only then is it answered
	const o = askOverDialog(base, "c", tool.signal, f.select, 30);
	const result = await Promise.race([o, new Promise((r) => setTimeout(() => r("still open"), 120))]);
	assert.equal(result, "still open");
	assert.equal(f.deadlines()[1], null);
	tool.abort();
	assert.deepEqual(await o, { kind: "cancelled" });
});

test("RPC: an unreadable answer opens the dialog again, with the deadline from the start", async () => {
	const f = fakeSelect(["neither", '{"chose": 9}', '{"chose": 1, "by": "Anna"}']);
	const o = await askOverDialog(base, "c", undefined, f.select, 60_000);
	assert.deepEqual(o, { kind: "chose", index: 1, by: "Anna" });
	assert.equal(f.calls.length, 3);
	const [first, ...rest] = f.deadlines();
	assert.equal(typeof first, "number");
	for (const d of rest) assert.equal(d, first);
});

test("RPC: the tool's signal cancels the question", async () => {
	const f = fakeSelect([WAIT]);
	const tool = new AbortController();
	const o = askOverDialog(base, "c", tool.signal, f.select, 60_000);
	tool.abort();
	assert.deepEqual(await o, { kind: "cancelled" });
	const aborted = new AbortController();
	aborted.abort();
	assert.deepEqual(await askOverDialog(base, "c", aborted.signal, fakeSelect([]).select), { kind: "cancelled" });
});

test("RPC: the client cancelling the dialog is a dismissal", async () => {
	const f = fakeSelect([undefined]);
	assert.deepEqual(await askOverDialog(base, "c", undefined, f.select, 60_000), { kind: "dismissed" });
});

test("the notification is sent in the TUI and in RPC mode, not without an operator", () => {
	assert.equal(asksOperator("tui"), true);
	assert.equal(asksOperator("rpc"), true);
	assert.equal(asksOperator("print"), false);
	assert.equal(asksOperator("json"), false);
});

test("every answer says when it was asked and what time it is now", () => {
	const asked = Date.UTC(2026, 9, 6, 2, 14);
	assert.equal(timing(asked, asked + 221 * 60_000),
		"(Asked 2026-10-06 02:14 UTC; now 2026-10-06 05:55 UTC, 221 min later.)");
});

test("the notification names the tool call, for the message's link to its card", () => {
	const args = notifyArgs("2026-11-16-hexane", base, "call_1");
	assert.deepEqual(args.slice(0, 6), ["notify", "question", "--campaign", "2026-11-16-hexane", "--mode", "timed"]);
	assert.deepEqual(args.slice(-2), ["--tool-call", "call_1"]);
	assert.equal(JSON.parse(args[args.indexOf("--json") + 1]).question, base.question);
});
