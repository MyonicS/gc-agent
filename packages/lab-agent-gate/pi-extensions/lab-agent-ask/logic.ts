/**
 * The logic of `ask_operator`, without any pi or TUI imports, so it can be
 * tested with plain `node --test` (test/ask.test.ts).
 *
 * Two kinds of question (docs/agent/overview.md):
 * - blocking: the tool call waits until the operator answers;
 * - timed: with no answer within TIMED_WAIT_MS the agent proceeds with its
 *   recommendation. The first key the operator presses stops the clock.
 */

/** How long a timed question waits. Fixed on purpose, not a tool parameter. */
export const TIMED_WAIT_MS = 15 * 60_000;

/** A shorter wait, for the test against the real pi (packages/pi-bridge). */
export const TEST_WAIT_VARIABLE = "LAB_AGENT_ASK_TEST_WAIT_MS";

/**
 * The timed wait: TIMED_WAIT_MS, or the test's shorter one. The test's is
 * read only where pi has no gateway (LAB_AGENT_GATE_SOCK unset, which the
 * agent's container always sets); set anywhere else, or not a whole number
 * of ms up to TIMED_WAIT_MS, it is an error, and every question is refused
 * with it: an operator's 15 minutes are never cut short quietly.
 */
export function timedWait(env: Record<string, string | undefined>): { ms: number } | { error: string } {
	const value = env[TEST_WAIT_VARIABLE];
	if (value === undefined) return { ms: TIMED_WAIT_MS };
	if (env.LAB_AGENT_GATE_SOCK !== undefined) {
		return { error: `${TEST_WAIT_VARIABLE} is for tests only, and pi here talks to the gateway: unset it` };
	}
	const ms = /^[1-9][0-9]*$/.test(value) ? Number(value) : NaN;
	if (!(ms <= TIMED_WAIT_MS)) {
		return { error: `${TEST_WAIT_VARIABLE} must be a whole number of ms up to ${TIMED_WAIT_MS}, not ${JSON.stringify(value)}` };
	}
	return { ms };
}

/**
 * Limits on what the question may say. The gateway sends the question to the
 * operator's Mattermost and refuses one that breaks these (notify.py,
 * safety doc §4 "Notifier"); checking here too gives the agent the error
 * before a dialog opens. Keep the two in step.
 */
export const MAX_HEADER = 24;
export const MAX_QUESTION = 1000;
export const MAX_LABEL = 60;
export const MAX_DESCRIPTION = 200;
const CONTROL = /[\p{Cc}\p{Cf}]/u;
const LINK = /:\/\/|www\./i;

function textProblem(name: string, text: string, limit: number, newlines = false): string | null {
	if (text.length > limit) return `${name} is ${text.length} characters; the limit is ${limit}, shorten it`;
	if (CONTROL.test(newlines ? text.replaceAll("\n", "") : text)) return `${name} contains a control character`;
	if (text.includes("`")) return `${name} contains a backtick`;
	if (LINK.test(text)) return `${name} contains a link; links are not allowed`;
	return null;
}

export const MODES = ["blocking", "timed"] as const;
export type Mode = (typeof MODES)[number];

export interface Option {
	label: string;
	description?: string;
}

export interface AskParams {
	mode: Mode;
	header: string;
	question: string;
	options: Option[];
	/** 1-based number of the recommended option; required for a timed question. */
	recommended?: number;
}

/**
 * How the question ended. `by` is who answered, as the bridge's client named
 * them (RPC mode only; the TUI has one operator at its keyboard).
 */
export type Outcome =
	| { kind: "chose"; index: number; by?: string } // 1-based
	| { kind: "wrote"; text: string; by?: string }
	| { kind: "timeout" }
	| { kind: "dismissed"; by?: string }
	| { kind: "cancelled" }
	| { kind: "no_ui" };

/** The pi modes with an operator who can answer: the TUI, and RPC through pi-bridge. */
export function asksOperator(mode: string): boolean {
	return mode === "tui" || mode === "rpc";
}

/** Why the call cannot be asked as given, or null if it can. */
export function invalid(p: AskParams): string | null {
	if (!MODES.includes(p.mode)) return `mode must be one of ${MODES.join(", ")}`;
	if (!p.question.trim()) return "question is empty";
	if (p.options.length < 2 || p.options.length > 4) return "give 2 to 4 options";
	const checks: [string, string, number, boolean][] = [
		["header", p.header, MAX_HEADER, false],
		["question", p.question, MAX_QUESTION, true],
	];
	for (const [i, o] of p.options.entries()) {
		if (!o.label.trim()) return `option ${i + 1} has no label`;
		checks.push([`option ${i + 1} label`, o.label, MAX_LABEL, false]);
		if (o.description !== undefined) {
			checks.push([`option ${i + 1} description`, o.description, MAX_DESCRIPTION, false]);
		}
	}
	for (const [name, text, limit, newlines] of checks) {
		const problem = textProblem(name, text, limit, newlines);
		if (problem) return problem;
	}
	if (p.recommended !== undefined &&
		(!Number.isInteger(p.recommended) || p.recommended < 1 || p.recommended > p.options.length)) {
		return `recommended must be an option number, 1 to ${p.options.length}`;
	}
	if (p.mode === "timed" && p.recommended === undefined) {
		return "a timed question needs recommended: it is what happens without an answer";
	}
	return null;
}

/** What `lab-agent-gate notify question` returned (pi.exec's result). */
/**
 * The command line that tells the operator: `lab-agent-gate notify question`,
 * with the tool call's id, so the message links to the question's card on
 * the lab page (the gateway builds the link).
 */
export function notifyArgs(campaign: string, p: AskParams, toolCallId: string): string[] {
	const question = JSON.stringify({
		header: p.header, question: p.question, options: p.options, recommended: p.recommended,
	});
	return ["notify", "question", "--campaign", campaign, "--mode", p.mode, "--json", question, "--tool-call", toolCallId];
}

export interface ExecResult {
	code: number;
	stdout: string;
	stderr: string;
	killed?: boolean;
}

/** Why the operator was not notified, or null if they were. */
export function notifyProblem(r: ExecResult): string | null {
	if (r.killed) return "the notification call timed out";
	if (r.code !== 0) {
		try {
			const e = JSON.parse(r.stderr);
			return `${e.error}: ${e.detail}`;
		} catch {
			return `lab-agent-gate exited with ${r.code}`;
		}
	}
	try {
		const answer = JSON.parse(r.stdout);
		return answer.sent ? null : (answer.reason ?? "not sent");
	} catch {
		return "unreadable answer from lab-agent-gate";
	}
}

/**
 * What the model reads back. `notifyFailure` is why the operator was not
 * notified; it matters only when a timed question ran out without them.
 */
export function resultText(p: AskParams, o: Outcome, notifyFailure: string | null = null): string {
	const who = (by: string | undefined) => (by === undefined ? "The operator" : `The operator (${by})`);
	switch (o.kind) {
		case "chose":
			return `${who(o.by)} chose: ${o.index}. ${p.options[o.index - 1].label}`;
		case "wrote":
			// Free text is an answer, not a choice: the Bran campaign read a reply
			// to its approval question as approval (2026-10-10).
			return `${who(o.by)} wrote: ${o.text}\n` +
				"This chooses none of your options. If the question asked for an approval, it is " +
				"not given: answer what they wrote and ask again.";
		case "timeout": {
			const n = p.recommended as number;
			const unseen = notifyFailure
				? ` The operator was not notified (${notifyFailure}), so they have not seen the question; say that too.`
				: "";
			return `No answer within ${TIMED_WAIT_MS / 60_000} minutes. Proceed with your recommendation: ` +
				`${n}. ${p.options[n - 1].label}, and say so in the journal.${unseen}`;
		}
		case "dismissed":
			return `${who(o.by)} closed the question without answering. Do not continue what it ` +
				"was about; wait for their message.";
		case "cancelled":
			return "The question was cancelled before it was answered.";
		case "no_ui":
			return "Error: no operator can be asked here (pi is not running interactively). " +
				"Continue only with what does not need an answer, and say so.";
	}
}

/**
 * When the question was asked and what time it is now, appended to every
 * answer: a blocking question can wait for hours, and the model has no
 * other clock it can trust across that (review A3).
 */
export function timing(askedMs: number, nowMs: number): string {
	const utc = (ms: number) => new Date(ms).toISOString().slice(0, 16).replace("T", " ") + " UTC";
	const minutes = Math.round((nowMs - askedMs) / 60_000);
	return `(Asked ${utc(askedMs)}; now ${utc(nowMs)}, ${minutes} min later.)`;
}

/**
 * The timed question's clock. Runs until it expires or the operator touches
 * the dialog; after a touch it never expires (the question then waits like
 * a blocking one).
 */
export class Countdown {
	readonly deadline: number;
	private stopped = false;

	constructor(start: number, ms: number = TIMED_WAIT_MS) {
		this.deadline = start + ms;
	}

	touch(): void {
		this.stopped = true;
	}

	get running(): boolean {
		return !this.stopped;
	}

	remainingMs(now: number): number {
		return Math.max(0, this.deadline - now);
	}

	expired(now: number): boolean {
		return !this.stopped && now >= this.deadline;
	}
}

/** "14:05" for 845 s. */
export function mmss(ms: number): string {
	const s = Math.ceil(ms / 1000);
	return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

// --- RPC mode -------------------------------------------------------------
//
// In RPC mode pi has no screen. The question travels as pi's `select` dialog
// (docs/rpc-extension-ui.md) to pi-bridge, which keeps it open for every
// client (the browser, `pi-bridge chat`). The card is drawn from the tool
// call's arguments, which the clients see in `tool_execution_start`; the
// dialog's title only links the two. The format is written down in
// packages/pi-bridge/protocol.md. pi's `select` returns whatever string the
// client sends as `value`, and the same `undefined` for a timeout, an abort
// and a cancel, so the extension keeps its own clock and passes pi no
// `timeout`: it then knows which of the three ended the dialog.

/** The free-text option, as in the TUI, for a client that knows nothing of the format. */
export const TYPE_SOMETHING = "Type something.";

/** The longest free-text answer read; a longer one is not an answer. */
export const MAX_ANSWER = 4000;

/** Who answered: a short name (letters, digits, `.-_ `, at most 40). pi-bridge checks the same. */
const SHORT_NAME = /^[\p{L}\p{N}._\- ]{1,40}$/u;

/** The dialog's title: JSON naming the tool call, and the deadline in epoch ms (null: no clock). */
export function dialogTitle(toolCallId: string, deadline: number | null): string {
	return JSON.stringify({ ask_operator: toolCallId, deadline });
}

/** The dialog's options: the labels, then free text. */
export function dialogOptions(p: AskParams): string[] {
	return [...p.options.map((o) => o.label), TYPE_SOMETHING];
}

/** An answer as the client sent it; `hold` is not an end, it stops the clock. */
export type Answer = Exclude<Outcome, { kind: "timeout" | "cancelled" | "no_ui" }> | { kind: "hold"; by?: string };

/**
 * The client's `value`, read. One of `{"chose": n}`, `{"wrote": "..."}`,
 * `{"dismissed": true}`, `{"hold": true}`, each with an optional `"by"`; a
 * plain option label is that choice; `undefined` (the client cancelled) is a
 * dismissal. Anything else gives null: an answer that can't be read is not
 * an answer, and the dialog is opened again.
 */
export function parseAnswer(value: string | undefined, p: AskParams): Answer | null {
	if (value === undefined) return { kind: "dismissed" };
	let data: unknown;
	try {
		data = JSON.parse(value);
	} catch {
		data = undefined;
	}
	if (data === null || typeof data !== "object" || Array.isArray(data)) {
		const index = p.options.findIndex((o) => o.label === value);
		return index >= 0 ? { kind: "chose", index: index + 1 } : null;
	}
	const { by, ...rest } = data as Record<string, unknown>;
	if (by !== undefined && (typeof by !== "string" || !SHORT_NAME.test(by))) return null;
	const who = by === undefined ? {} : { by };
	const keys = Object.keys(rest);
	if (keys.length !== 1) return null;
	const v = rest[keys[0]];
	switch (keys[0]) {
		case "chose":
			return Number.isInteger(v) && (v as number) >= 1 && (v as number) <= p.options.length
				? { kind: "chose", index: v as number, ...who } : null;
		case "wrote": {
			if (typeof v !== "string") return null;
			const text = v.trim();
			return text && text.length <= MAX_ANSWER ? { kind: "wrote", text, ...who } : null;
		}
		case "dismissed":
			return v === true ? { kind: "dismissed", ...who } : null;
		case "hold":
			return v === true ? { kind: "hold", ...who } : null;
		default:
			return null;
	}
}

/** pi's `ctx.ui.select`, as far as the question needs it. */
export type Select = (title: string, options: string[], opts?: { signal?: AbortSignal }) => Promise<string | undefined>;

/**
 * Ask over pi's `select` dialog until the question ends. A timed question
 * ends as a timeout at its deadline, set when it was asked; "hold" stops that
 * clock for good, and an unreadable answer opens the dialog again, keeping
 * the deadline. The tool's `signal` (the turn aborted, the chat switched)
 * cancels it. `waitMs` is the timed wait; only the tests change it.
 */
export async function askOverDialog(p: AskParams, toolCallId: string, signal: AbortSignal | undefined,
	select: Select, waitMs: number = TIMED_WAIT_MS): Promise<Outcome> {
	const countdown = p.mode === "timed" ? new Countdown(Date.now(), waitMs) : null;
	for (;;) {
		if (signal?.aborted) return { kind: "cancelled" };
		const deadline = countdown?.running ? countdown.deadline : null;
		const clock = new AbortController();
		const timer = deadline === null ? undefined : setTimeout(() => clock.abort(), Math.max(0, deadline - Date.now()));
		const value = await select(dialogTitle(toolCallId, deadline), dialogOptions(p),
			{ signal: signal ? AbortSignal.any([signal, clock.signal]) : clock.signal });
		clearTimeout(timer);
		if (signal?.aborted) return { kind: "cancelled" };
		if (clock.signal.aborted) return { kind: "timeout" };
		const answer = parseAnswer(value, p);
		if (answer === null) continue;
		if (answer.kind === "hold") {
			countdown?.touch();
			continue;
		}
		return answer;
	}
}

/** The dialog's first line: what kind of question, and for a timed one, what happens when. */
export function banner(p: AskParams, c: Countdown | null, now: number): string {
	if (p.mode === "blocking" || c === null) return `${p.header} · the agent waits for your answer`;
	if (!c.running) return `${p.header} · clock stopped, the agent waits for your answer`;
	return `${p.header} · without an answer in ${mmss(c.remainingMs(now))} the agent takes ` +
		`${p.recommended}. ${p.options[(p.recommended as number) - 1].label}`;
}
