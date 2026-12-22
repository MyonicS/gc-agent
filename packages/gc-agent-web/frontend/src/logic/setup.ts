/**
 * What the page says about a setup: the red
 * band of an engaged emergency stop, the GC's line, the Tiled key's warning,
 * the watchdog's "the agent is idle". Plain TypeScript, tested with
 * `node --test`.
 *
 * The band comes from `KILL` alone and the flows from `gas.json` alone:
 * never from what a button did.
 */
import { clock, flowsLine, type GasDevice, type Plan } from "./run.ts";

export interface Kill {
	engaged: boolean;
	since: string | null;
	by: string | null;
}

/** What the GC server's `/health` said, through the backend, and when the page asked (ms). */
export interface Gc {
	busy?: boolean;
	status?: unknown;
	error?: string;
	asked?: number;
}

export interface Band {
	title: string;
	flows: { ok: boolean; text: string; unsafe: string[] };
	gc: string;
}

type Gas = { read_at?: string; devices?: Record<string, GasDevice> | null } | null;

/** The red band while `KILL` exists; null when it doesn't. */
export function band(files: { kill: Kill; gas: Gas; plan: Plan | null } | null, gc: Gc | null, now: number): Band | null {
	if (!files?.kill?.engaged) return null;
	const { since, by } = files.kill;
	const when = clock(since);
	const who = by ? ` by ${by}` : " (KILL made by hand, no name)";
	return {
		title: `Emergency stop engaged${when ? ` at ${when}` : ""}${who}`,
		flows: flowsLine(files.gas, now),
		gc: gcLine(files.plan, gc),
	};
}

/**
 * The GC as the setup page's card says it: a word, a line below it, and its
 * state's colour ("" none; "offline" grey: not knowing is never red).
 */
export function gcStatus(plan: Plan | null | undefined, gc: Gc | null): { word: string; detail: string; cls: string } {
	if (plan?.running && plan.phase === "gc_finishing") {
		const since = clock(plan.gas_safe_at);
		return { word: "Method finishing", detail: since ? `since ${since}, after the emergency stop` : "after the emergency stop", cls: "waiting" };
	}
	if (!gc) return { word: "Asking", detail: "the GC server", cls: "offline" };
	if (gc.error) return { word: "Unknown", detail: gc.error, cls: "offline" };
	const asked = gc.asked ? `asked at ${clock(new Date(gc.asked).toISOString())}` : "";
	return gc.busy ? { word: "Busy", detail: asked, cls: "running" } : { word: "Idle", detail: asked, cls: "" };
}

/**
 * The GC's line: "method finishing" while the aborted run waits for it
 * (plan.json's `gc_finishing`), else what the GC server said when the page
 * last asked. The page asks again when plan.json changes, or on a click.
 */
export function gcLine(plan: Plan | null | undefined, gc: Gc | null): string {
	if (plan?.running && plan.phase === "gc_finishing") {
		const since = clock(plan.gas_safe_at);
		return since ? `GC: method finishing, since ${since}` : "GC: method finishing";
	}
	if (!gc) return "GC: asking the GC server";
	if (gc.error) return `GC: unknown, ${gc.error}`;
	const asked = gc.asked ? ` (asked at ${clock(new Date(gc.asked).toISOString())})` : "";
	return `GC: ${gc.busy ? "busy" : "idle"}${asked}`;
}

const DAY = 24 * 3600 * 1000;

function date(t: number): string {
	const d = new Date(t);
	return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** The read-only Tiled key: a warning a month ahead, and once it has expired. */
export function keyWarning(expires: string | null | undefined, now: number): string | null {
	if (!expires) return null;
	const t = Date.parse(expires);
	if (Number.isNaN(t)) return null;
	if (t <= now) return "the Tiled key has expired";
	if (t - now > 30 * DAY) return null;
	return `the Tiled key expires on ${date(t)}`;      // no "in n days": the same words every day, one notification
}

/**
 * The watchdog's "the agent is idle" (its last sweep, every five minutes),
 * shown only while the bridge says the agent is quiet and nothing is asked:
 * the sweep may be older than the agent's next turn.
 */
export function idleLine(idle: { detail?: string; since?: string | null } | null | undefined,
	now: { working: boolean; asking: boolean }): string | null {
	if (!idle || now.working || now.asking) return null;
	const since = clock(idle.since);
	return since ? `the agent is idle since ${since}` : "the agent is idle";
}

/** What the active campaign's model calls cost, from llm-proxy's log (watch.py's CostLog). */
export interface Cost {
	usd: number;
	unknown: number;      // replies the proxy couldn't price
	since: string | null; // the first one with a cost
}

/**
 * The setup page's line under "Active campaign:",
 * and its tooltip.
 */
export function costLine(cost: Cost | null | undefined): { text: string; title: string } | null {
	if (!cost) return null;
	const usd = cost.usd > 0 && cost.usd < 0.005 ? "under $0.01" : `$${cost.usd.toFixed(2)}`;
	const unknown = cost.unknown === 0 ? "" :
		` + ${cost.unknown} ${cost.unknown === 1 ? "reply" : "replies"} not priced`;
	const t = cost.since ? Date.parse(cost.since) : NaN;
	const since = Number.isNaN(t) ? "nothing billed yet" : `counted since ${date(t)}`;
	return {
		text: `Model cost: ${usd}${unknown}`,
		title: `What OpenRouter billed for this campaign's model calls, subagents and compaction included; ` +
			`${since}. Models whose provider reports no price count nothing.`,
	};
}

/** The few things `setupState` reads of a setup's live state (store.ts's SetupState). */
interface Live {
	connected: boolean;
	bridge: { state?: string; working?: boolean; compacting?: boolean };
	dialogs: unknown[];
	files: { kill: Kill; plan: Plan | null } | null;
}

/** One word for a setup's state, and its colour. */
export function setupState(s: Live | undefined): { text: string; cls: string } {
	if (s?.files?.kill.engaged) return { text: "emergency stop engaged", cls: "alert" };
	if (!s || !s.connected) return { text: "no connection", cls: "offline" };
	if (s.dialogs.length) return { text: "waiting for you", cls: "waiting" };
	if (s.files?.plan?.running) return { text: "running a plan", cls: "running" };
	if (s.bridge.state === "no_campaign") return { text: "no campaign", cls: "" };
	if (s.bridge.compacting) return { text: "compacting", cls: "running" };
	if (s.bridge.working) return { text: "working", cls: "running" };
	if (s.bridge.state === "restarting") return { text: "the agent is restarting", cls: "offline" };
	return { text: "idle", cls: "" };
}
