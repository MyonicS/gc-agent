/**
 * The side panel's logic:
 * figures grouped by phase, the journal's kinds and filter, an
 * analyst's step in the chat. Plain TypeScript, tested with `node --test`.
 */
import { JOURNAL_LABELS } from "./chat.ts";

export interface JournalEntry {
	seq: number;
	ts: string;
	author: string;
	text: string;
	by?: string;
}

export interface Figure {
	path: string;
	name: string;
	modified: number;      // seconds, as the backend lists it
}

type ListedFile = { path: string; name: string; kind: string; modified: number; too_large?: boolean };

/**
 * The files Documents shows under "For you", the rest folded as working
 * files: names, `*` any characters but "/", any case. The agent's AGENTS.md
 * (§1) names the same list, so a file meant for the operator gets one of
 * these names; a test keeps the two the same.
 */
export const FOR_YOU_NAMES = ["spec*.md", "rules*.md", "report*.md", "report/*.md", "post-mortem*.md", "postmortem*.md", "hint*.md"];

const FOR_YOU = new RegExp(`^(${FOR_YOU_NAMES.map((n) => n.replace(/[.]/g, "\\.").replace(/\*/g, "[^/]*")).join("|")})$`, "i");

/** A file of the campaign's folder (its path in it) that is for the operator. */
export function forYou(path: string): boolean {
	return FOR_YOU.test(path);
}

/**
 * A figure is any image in the campaign's folder, at any depth the listing
 * goes: the agent's AGENTS.md asks for `plots/`, but a figure saved
 * elsewhere is still shown.
 */
const isFigure = (f: ListedFile) => f.kind === "image";

/** The campaign's figures, newest first; none over the cap. */
export function figuresOf(files: ListedFile[]): Figure[] {
	return files.filter((f) => isFigure(f) && !f.too_large).sort((a, b) => b.modified - a.modified);
}

/** The figures over the cap: named, never fetched (the backend refuses them). */
export function tooLargeFigures(files: ListedFile[]): Figure[] {
	return files.filter((f) => isFigure(f) && f.too_large);
}

/** A journal line's phase name, if it starts one ("PHASE: S2a processing"). */
function phaseOf(e: JournalEntry): string | null {
	return journalKind(e) === "PHASE" ? e.text.slice("PHASE".length + 1).trim() : null;
}

/**
 * Figures by phase, newest phase first: each figure in the phase that had
 * begun when it was saved (the journal's PHASE lines, as the chat's
 * dividers); before the first, "before the first phase".
 */
export function groupByPhase(figures: Figure[], journal: JournalEntry[]): { phase: string; figures: Figure[] }[] {
	const phases = journal.map((e) => ({ name: phaseOf(e), at: Date.parse(e.ts) / 1000 }))
		.filter((p): p is { name: string; at: number } => p.name !== null && !Number.isNaN(p.at))
		.sort((a, b) => a.at - b.at);
	const groups = new Map<string, Figure[]>();
	const order: string[] = [];
	for (const f of [...figures].sort((a, b) => b.modified - a.modified)) {
		let name = "before the first phase";
		for (const p of phases) if (p.at <= f.modified) name = p.name;
		if (!groups.has(name)) {
			groups.set(name, []);
			order.push(name);
		}
		groups.get(name)!.push(f);
	}
	return order.map((phase) => ({ phase, figures: groups.get(phase)! }));
}

export type JournalKindName = "DECISION" | "PHASE" | "ANSWER" | "MODEL" | "NOTE" | "other";

/** A journal line's kind: its label, a person's note, or other. */
export function journalKind(e: JournalEntry): JournalKindName {
	const label = JOURNAL_LABELS.find((l) => e.text.startsWith(`${l}:`) || e.text.startsWith(`${l} `));
	if (label) return label as JournalKindName;
	return e.author === "human" ? "NOTE" : "other";
}

/** The journal, newest first, by author ("agent", "human" or all) and kind (or all). */
export function filterJournal(entries: JournalEntry[], author: string, kind: string): JournalEntry[] {
	return entries.filter((e) => (author === "all" || e.author === author) && (kind === "all" || journalKind(e) === kind))
		.sort((a, b) => b.seq - a.seq);
}

/**
 * Whether a subagent's task (as the chat's step has it) is the one an
 * analyst's session starts with; the listing shortens a long task with "…"
 * and folds its white space.
 */
export function sameTask(listed: string | null | undefined, task: string | null | undefined): boolean {
	if (!listed || !task) return false;
	const fold = (s: string) => s.split(/\s+/).join(" ").trim();
	const a = fold(listed), b = fold(task);
	return a.endsWith("…") ? b.startsWith(a.slice(0, -1)) : a === b;
}

/** A run as the Runs tab needs it to sort: its tag (`<label>_<NNN>`) and when its sidecar was written. */
type ListedRun = { tag: string; written: string | null; injections: { injection_time: string | null }[] | null };

function runNumber(tag: string): number {
	const n = Number(tag.split("_").pop());
	return Number.isNaN(n) ? 0 : n;
}

function stamp(iso: string | null | undefined): number {
	const t = iso ? Date.parse(iso) : NaN;
	return Number.isNaN(t) ? 0 : t;
}

/**
 * The runs, newest first by date and time (the sidecar's `written`), then by
 * run number. The backend lists them by file name, which puts each label's
 * runs together, not in the order they ran.
 */
export function newestRunsFirst<R extends ListedRun>(runs: R[]): R[] {
	return [...runs].sort((a, b) => stamp(b.written) - stamp(a.written) || runNumber(b.tag) - runNumber(a.tag));
}

/**
 * A run's injections, newest first by date and time, each with its entry
 * number (1 for the plan's first entry), which stays its name.
 */
export function newestInjectionsFirst<I extends { injection_time: string | null }>(injections: I[]): { injection: I; n: number }[] {
	return injections.map((injection, i) => ({ injection, n: i + 1 }))
		.sort((a, b) => stamp(b.injection.injection_time) - stamp(a.injection.injection_time) || b.n - a.n);
}
