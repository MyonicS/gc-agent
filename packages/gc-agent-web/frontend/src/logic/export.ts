/**
 * The side panel's Export tab:
 * what it says for each state of the campaign's export, as the
 * backend gives it (gc_agent_web/exports.py). Plain TypeScript, tested with
 * `node --test`.
 */
import { clock } from "./run.ts";

export interface ExportState {
	state: "none" | "preparing" | "ready" | "refused" | "large";
	since: string | null;        // when the build going on, or the last refused one, began
	by: string | null;           // who started it
	size: number | null;         // the kept zip's size in bytes; null: no zip
	made: string | null;         // when the kept zip was made
	reason: string | null;       // why the last build was refused
	total?: number;              // large: the bytes it would pack
	biggest?: { path: string; size: number }[];   // large: the biggest files
}

export interface ExportView {
	lines: string[];             // the tab's paragraphs
	biggest: string[];           // large: the biggest files, one a line
	download: string | null;     // the kept zip's link, when there is one
	action: { label: string; large: boolean } | null;   // the button, and whether it packs past 2 GB
	poll: boolean;               // ask again every 2 s while the tab is open
}

/** 44 MB, 3.4 GB, 12 KB. */
export function sizeText(bytes: number): string {
	if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
	if (bytes >= 1e6) return `${Math.round(bytes / 1e6)} MB`;
	return `${Math.max(1, Math.round(bytes / 1e3))} KB`;
}

/** 13:38 today, else the date too: 2026-12-01 13:38. */
export function whenText(iso: string, now: Date): string {
	const d = new Date(iso);
	const day = (x: Date) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, "0")}-${String(x.getDate()).padStart(2, "0")}`;
	return day(d) === day(now) ? clock(iso) : `${day(d)} ${clock(iso)}`;
}

const WHAT = [
	"One zip of the whole campaign, to work with elsewhere and to publish: data.h5 (the runs, the traces and the agent's final tables) and the campaign's folder with its companion notebook.",
	"With them the agent's sessions and logs, the campaign's record and the settings it ran on. It takes a minute or so.",
];

/** The tab for this state, on campaign `slug`; `active`: the setup's active campaign. */
export function exportView(s: ExportState, slug: string, active: boolean, now: Date): ExportView {
	const download = s.size !== null && s.made
		? `Download ${slug}.zip (${sizeText(s.size)}), made ${whenText(s.made, now)}`
		: null;
	const view: ExportView = { lines: [], biggest: [], download, action: null, poll: false };
	switch (s.state) {
		case "none":
			return { ...view, lines: WHAT, action: { label: "Prepare the export", large: false } };
		case "preparing": {
			const since = s.since ? ` since ${whenText(s.since, now)}` : "";
			return { ...view, lines: [`Preparing…${since}${s.by ? ` (by ${s.by})` : ""}`], poll: true };
		}
		case "ready":
			return {
				...view,
				lines: active ? ["The campaign is still active: its logs go on, and a later export has more."] : [],
				action: { label: "Export again", large: false },
			};
		case "refused":
			return { ...view, lines: [`Not exported: ${s.reason ?? "no reason given"}`], action: { label: "Try again", large: false } };
		case "large":
			return {
				...view,
				lines: [`The export would pack ${sizeText(s.total ?? 0)}, more than 2 GB. The biggest files:`],
				biggest: (s.biggest ?? []).map((f) => `${f.path} (${sizeText(f.size)})`),
				action: { label: "Export anyway", large: true },
			};
	}
}
