/**
 * The run card's numbers, the questions' cards and the times the page shows.
 * Words and commas, never "·".
 */

export interface Plan {
	running?: boolean;
	phase?: string;
	plan?: string;
	tag?: string;
	campaign?: string;
	iteration?: number | null;
	injections_planned?: number | null;
	method_id?: string | null;
	running_since?: string;
	iteration_at?: string;
	ends_at?: string;            // when the run should end (lab-agent-gate's eta.py)
	ends_rough?: boolean;        // no gap between injections measured yet
	started?: string;
	stop_requested?: { by: string; at: string } | null;
	gas_safe_at?: string;
	finished?: string;
	error?: string | null;
}

/** "1 h 50", "12 min", "40 s". */
export function duration(seconds: number): string {
	const s = Math.max(0, Math.round(seconds));
	if (s < 60) return `${s} s`;
	const min = Math.round(s / 60);
	if (min < 60) return `${min} min`;
	const h = Math.floor(min / 60);
	const m = min % 60;
	return m ? `${h} h ${m}` : `${h} h`;
}

/** "14:02", in the box's clock as the browser shows it. */
export function clock(iso: string | null | undefined): string {
	if (!iso) return "";
	const d = new Date(iso);
	if (Number.isNaN(d.getTime())) return "";
	return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/** "3 min ago", for a reading's age. */
export function ago(iso: string | null | undefined, now: number): string {
	if (!iso) return "never";
	const t = Date.parse(iso);
	if (Number.isNaN(t)) return "unknown";
	return `${duration((now - t) / 1000)} ago`;
}

export interface RunCard {
	title: string;          // "injections, run t_003"
	progress: string;       // "7 of 20, about 1 h 50 left, ends around 16:40, m07"
	done: number;
	planned: number | null;
	stopRequested: string | null;
	phase: string;
}

/**
 * The live run card from plan.json: injection n of N (n is the one going
 * now, 1-based), the time left, the method. Null when no plan runs.
 *
 * The time left counts down to `ends_at`, which the run works out from each
 * method's run length and what it has measured between injections (eta.py);
 * "roughly" until it has measured a gap. Past it, the run is late. Once a
 * stop is asked for the run ends before its next injection, so no time is shown.
 */
export function runCard(plan: Plan | null | undefined, now: number): RunCard | null {
	if (!plan || !plan.running) return null;
	const planned = typeof plan.injections_planned === "number" ? plan.injections_planned : null;
	const n = typeof plan.iteration === "number" ? plan.iteration + 1 : 0;
	const parts: string[] = [];
	if (n && planned) parts.push(`${n} of ${planned}`);
	else if (n) parts.push(`injection ${n}`);
	else parts.push(plan.phase === "requested" ? "waiting for the runner" : "starting");
	const stop = plan.stop_requested;
	const ends = plan.ends_at ? Date.parse(plan.ends_at) : NaN;
	if (!stop && !Number.isNaN(ends)) {
		if (ends > now) {
			parts.push(`${plan.ends_rough ? "roughly" : "about"} ${duration((ends - now) / 1000)} left`);
			parts.push(`ends around ${clock(plan.ends_at)}`);
		} else {
			parts.push(`running late, due ${clock(plan.ends_at)}`);
		}
	}
	if (plan.method_id) parts.push(plan.method_id);
	return {
		title: [plan.plan, plan.tag ? `run ${plan.tag}` : null].filter(Boolean).join(", "),
		progress: parts.join(", "),
		done: Math.max(0, n - 1),
		planned,
		stopRequested: stop ? `stops before the next injection (asked by ${stop.by} at ${clock(stop.at)})` : null,
		phase: plan.phase ?? "",
	};
}

/** An ask_operator dialog's title: its tool call and deadline (lab-agent-ask's dialogTitle). */
export function dialogTitle(title: unknown): { toolCallId: string; deadline: number | null } | null {
	if (typeof title !== "string") return null;
	try {
		const t = JSON.parse(title);
		if (t && typeof t.ask_operator === "string") {
			return { toolCallId: t.ask_operator, deadline: typeof t.deadline === "number" ? t.deadline : null };
		}
	} catch {
		return null;
	}
	return null;
}

/** An open dialog; `reopening`: a hold closed it, and it opens again under a new id. */
export interface OpenDialog {
	request: any;
	tool: any;
	reopening?: boolean;
}

/**
 * The open dialogs after an event. A hold (`answered`, with no `answer`:
 * pi-bridge's protocol.md) closes the dialog and the extension opens it again
 * for the same tool call: the question keeps its place in between, so its card
 * keeps what was picked and typed. It goes for good with its tool call.
 */
export function nextDialogs(dialogs: OpenDialog[], e: any, tools: any[]): OpenDialog[] {
	switch (e?.type) {
		case "extension_ui_request": {
			if (!["select", "confirm", "input", "editor"].includes(e.method)) return dialogs;
			const call = dialogTitle(e.title)?.toolCallId;
			const opened = { request: e, tool: call ? tools.find((t) => t.toolCallId === call) ?? null : null };
			const again = (d: OpenDialog) => !!d.reopening && dialogTitle(d.request.title)?.toolCallId === call;
			return dialogs.some(again) ? dialogs.map((d) => (again(d) ? opened : d)) : [...dialogs, opened];
		}
		case "dialog_closed":
			if (e.reason === "answered" && !e.answer) {
				return dialogs.map((d) => (d.request.id === e.id ? { ...d, reopening: true } : d));
			}
			return dialogs.filter((d) => d.request.id !== e.id);
		case "tool_execution_end":
			return dialogs.filter((d) => !(d.reopening && dialogTitle(d.request.title)?.toolCallId === e.toolCallId));
		case "session_changed":
			return dialogs.filter((d) => !d.reopening);
		case "bridge_state":
			return e.state === "running" ? dialogs : dialogs.filter((d) => !d.reopening);
		default:
			return dialogs;
	}
}

/**
 * What "Answer" sends: what was touched last. Picking an option makes it the
 * choice; typing takes the choice off (null), and the text is the answer.
 */
export function answerGiven(choice: number | null, text: string): { chose: number } | { wrote: string } | null {
	if (choice !== null) return { chose: choice };
	return text.trim() ? { wrote: text.trim() } : null;
}

export interface OpenQuestion {
	dialogId: string;
	toolCallId: string;
	deadline: number | null;
	reopening: boolean;
	args: any;
}

/** The open questions, in the order asked, each with the card it belongs to. */
export function openQuestions(dialogs: OpenDialog[]): OpenQuestion[] {
	const out: OpenQuestion[] = [];
	for (const d of dialogs ?? []) {
		const t = dialogTitle(d.request?.title);
		if (!t) continue;
		out.push({ dialogId: d.request.id, toolCallId: t.toolCallId, deadline: t.deadline,
			reopening: !!d.reopening, args: d.tool?.args ?? null });
	}
	return out;
}

/** "14:32 left", from a deadline in epoch ms. */
export function countdown(deadline: number, now: number): string {
	const s = Math.max(0, Math.floor((deadline - now) / 1000));
	return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export interface GasDevice {
	setpoint: number | null;
	readback: number | null;
	unit: string | null;
	safe_value: number | null;
	max?: number | null;           // the top of the device's limits (gas.json, since 2026-11-18); null: not known
	error: string | null;
}

/** How far the readback may be from a set flow before it is marked: the dashboard's default rtol (gc-dash's mfcs.py). */
export const FLOW_RTOL = 0.05;

/**
 * A gas device as the setup page draws it, as gc-dash's gauge: a bar of its
 * range (0 to its max) filled to the readback, a mark at the setpoint; `off`
 * when the readback is more than FLOW_RTOL from a set flow. Null: no bar (no
 * reading, or no max known).
 */
export function flowBar(d: GasDevice): { fill: number; mark: number | null; off: boolean } | null {
	if (d.error || d.readback === null || !d.max || d.max <= 0) return null;
	const pct = (v: number) => Math.min(Math.max(v / d.max!, 0), 1) * 100;
	const set = d.setpoint ?? 0;
	return {
		fill: pct(d.readback),
		mark: set > 0 ? pct(set) : null,
		off: set > 0 && Math.abs(d.readback - set) > FLOW_RTOL * set,
	};
}

/** A flow's number as the page shows it: one decimal under 100, none above. */
export function flowNumber(v: number | null | undefined): string {
	if (v === null || v === undefined || Number.isNaN(v)) return "?";
	return Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(1);
}

/**
 * What the red band says about the flows, from gas.json alone:
 * never inferred from the button. No gas.json: "flows unknown".
 */
export function flowsLine(gas: { read_at?: string; devices?: Record<string, GasDevice> | null } | null,
	now: number): { ok: boolean; text: string; unsafe: string[] } {
	if (!gas || !gas.devices) return { ok: false, text: "flows unknown: no reading of the gas devices", unsafe: [] };
	const names = Object.keys(gas.devices);
	if (!names.length) return { ok: true, text: "no gas lines", unsafe: [] };
	const age = ago(gas.read_at, now);
	const unsafe = names.filter((n) => {
		const d = gas.devices![n];
		if (d.error || d.readback === null || d.safe_value === null) return true;
		const tolerance = Math.max(0.5, Math.abs(d.safe_value) * 0.05);
		return Math.abs(d.readback - d.safe_value) > tolerance;
	});
	if (!unsafe.length) return { ok: true, text: `all flows at their safe values (read ${age})`, unsafe };
	const said = unsafe.map((n) => {
		const d = gas.devices![n];
		return d.error ? `${n}: no reading (${d.error})` : `${n} at ${d.readback} ${d.unit ?? ""}`.trim();
	});
	return { ok: false, text: `not at their safe values: ${said.join(", ")} (read ${age})`, unsafe };
}

/** "unknown until the next reply" when pi has no figure yet (after a compaction). */
export function contextLine(stats: any): string {
	const usage = stats?.contextUsage;
	const parts: string[] = [];
	if (!usage) parts.push("context: unknown");
	else if (usage.tokens === null || usage.percent === null) parts.push("context: unknown until the next reply");
	else parts.push(`context: ${Math.round(usage.tokens / 1000)}k of ${Math.round(usage.contextWindow / 1000)}k (${Math.round(usage.percent)}%)`);
	return parts.join(", ");
}

/** One thing that waits for a person, as notifications need it. */
export interface NeedKeyed {
	setup: string;
	kind: "question" | "alert";
	text: string;
	dialogId?: string;
}

/** A need's key: one per question (its dialog), one per kind of alert. */
export function needKey(n: NeedKeyed): string {
	return n.kind === "question" ? `${n.setup}:q:${n.dialogId}` : `${n.setup}:a:${n.text}`;
}

/**
 * The needs not seen before, for a browser notification; `seen` is updated.
 * A need that went away and comes back is new again (a second emergency
 * stop); the same question after a reconnect is not.
 */
export function newNeeds<T extends NeedKeyed>(seen: Set<string>, needs: T[]): T[] {
	const now = new Set(needs.map(needKey));
	const fresh = needs.filter((n) => !seen.has(needKey(n)));
	for (const k of [...seen]) if (!now.has(k)) seen.delete(k);
	for (const k of now) seen.add(k);
	return fresh;
}
