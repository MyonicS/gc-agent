/**
 * The settings on the page, read only:
 * each file against the copy `up` put into effect, the loaders' verdict,
 * the commands to type on the lab PC, and the fresh start's record. The backend is
 * gc_agent_web/settings_view.py; nothing here acts.
 */
import { clock } from "./run.ts";
import { gitLines, shellWord } from "./editing.ts";
import { modelName, type Models } from "./models.ts";

/** A file against the copy in effect; null: nothing is in effect yet (no `up`). */
export type Status = "unchanged" | "changed" | "new" | "deleted" | null;

export interface SettingsFile {
	path: string;               // relative to the settings folder: lab.yaml, setups/<setup>/...
	kind: string;               // "text", "image", "other", "link"
	status: Status;
	text: string | null;        // a text file's contents (the copy's, for one deleted since)
	refused: string | null;     // why it isn't shown: "not shown: a link", "too large"
	hash?: string | null;       // the settings folder's bytes, hashed: what an edit starts from
}

export interface Verdict {
	ok: boolean;
	problem: string | null;     // the loader's refusal, naming the file
	not_checked: string;        // what is left to `gc-agent doctor`
}

export interface InEffect {
	settings: string;           // the copy: a commit, or dev-<hash>
	code: string;               // the code's commit, or "dev"
	dev_context?: string | null;
	at: string;
	by: string;
}

export interface FreshStart {
	name?: string;
	started?: string;
	by?: string;
	check?: { ok: boolean; lines: [boolean, string][]; failed: string[] };
}

export interface SetupSettings {
	files: SettingsFile[];
	verdict: Verdict;
	in_effect: InEffect | null;
	fresh_start: FreshStart | null;
	fingerprint?: string | null;  // the files as read; the live event's, once settled; null: changed during the read
	editable?: boolean;         // this person may edit the files here (lab.yaml's page.edit_settings)
	settings_dir?: string | null;
}

/** What the mark beside a file says. */
export function statusLine(status: Status): string | null {
	switch (status) {
		case "changed": return "changed since `up`, not in effect yet";
		case "new": return "new since `up`, not in effect yet";
		case "deleted": return "deleted since `up`, still in effect";
		default: return null;
	}
}

/** The folder a file is shown under: "lab-wide" for lab.yaml and models.toml, else its folder in the setup. */
export function groupOf(path: string, setup: string): string {
	const prefix = `setups/${setup}/`;
	if (!path.startsWith(prefix)) return "lab-wide";
	const rest = path.slice(prefix.length);
	const slash = rest.lastIndexOf("/");
	return slash < 0 ? setup : `${setup}/${rest.slice(0, slash)}`;
}

/** The name a file is shown by, within its group. */
export function shortName(path: string): string {
	return path.slice(path.lastIndexOf("/") + 1);
}

/** The files grouped as shown: lab-wide first, then the setup's folder, then its subfolders, each sorted. */
export function grouped(files: SettingsFile[], setup: string): [string, SettingsFile[]][] {
	const groups = new Map<string, SettingsFile[]>();
	for (const f of files) {
		const g = groupOf(f.path, setup);
		groups.set(g, [...(groups.get(g) ?? []), f]);
	}
	const order = (g: string) => (g === "lab-wide" ? "0" : g === setup ? "1" : `2${g}`);
	return [...groups.entries()].sort(([a], [b]) => order(a).localeCompare(order(b)))
		.map(([g, fs]) => [g, [...fs].sort((x, y) => x.path.localeCompare(y.path))]);
}

/**
 * A setup's files but its setup.yaml (that one has a form), grouped as on its
 * page: what the Settings page lists under "Other <setup> settings". With a
 * query, only the files whose path has it.
 */
export function otherSetupFiles(files: SettingsFile[], setup: string, query = ""): [string, SettingsFile[]][] {
	const q = query.trim().toLowerCase();
	const own = files.filter((f) => groupOf(f.path, setup) !== "lab-wide" && f.path !== `setups/${setup}/setup.yaml`
		&& (!q || f.path.toLowerCase().includes(q)));
	return grouped(own, setup);
}

/** The setup's page with one of its files open (SettingsFiles reads the hash). */
export function fileOnSetupPage(setup: string, path: string): string {
	return `/setups/${encodeURIComponent(setup)}#${path}`;
}

/** A copy's name as shown: a commit's first 12, or the dev copy's name. */
export function shortCopy(name: string): string {
	return name.startsWith("dev-") ? name : name.slice(0, 12);
}

/** "Settings in effect since 14:02 (5e775e775e77, by Anna)", with the dev marks. */
export function inEffectLine(effect: InEffect | null): string {
	if (!effect) return "No settings in effect yet: this setup was never started (gc-agent up).";
	const dev = [effect.settings.startsWith("dev-") ? "settings not committed" : null,
		effect.code === "dev" ? "a dev build" : null].filter(Boolean);
	return `Settings in effect since ${clock(effect.at)} (${shortCopy(effect.settings)}, by ${effect.by})`
		+ (dev.length ? `: ${dev.join(", ")}` : "");
}

const ACCEPTANCE = "the agent's acceptance checks: not yet";

/** Whether the period's acceptance checks are still to run (the fresh start's check says "not yet"). */
export function acceptancePending(about: FreshStart | null): boolean {
	return !!about?.check?.failed?.some((t) => t.startsWith(ACCEPTANCE));
}

export interface Command {
	line: string;
	why: string;
	highlight: boolean;
	missing?: string;       // why it can't be copied yet; `line` then shows what is missing
}

/**
 * The commands to type on the lab PC, each with why; `up` highlighted when a
 * file changed, `acceptance` only while needed. With `settingsDir` (settings
 * edited in the page), the git lines first: `up` takes only what is committed.
 */
export function commands(setup: string, changed: number, about: FreshStart | null, settingsDir?: string | null,
	reason = ""): Command[] {
	const out: Command[] = settingsDir && changed > 0 ? commitCommands(settingsDir, reason) : [];
	out.push(
		{ line: `gc-agent up ${setup}`, why: changed
			? `puts the ${changed === 1 ? "changed file" : `${changed} changed files`} into effect; refused while a plan runs`
			: "puts the settings into effect; refused while a plan runs", highlight: changed > 0 },
		{ line: `gc-agent backup ${setup}`, why: "stops the setup, packs its data, starts it again", highlight: false },
		{ line: `gc-agent fresh-start ${setup} <name>`, why: "archives this period and starts a clean one; replace <name>", highlight: false },
	);
	if (acceptancePending(about))
		out.push({ line: `gc-agent acceptance ${setup}`, why: "runs the new period's acceptance checks; needs its first campaign", highlight: false });
	out.push({ line: `gc-agent chat ${setup}`, why: "the same chat in your terminal", highlight: false });
	return out;
}

/** Home's mark on a setup's card, or null when nothing changed. */
export function changedMark(changed: string[] | undefined): string | null {
	if (!changed?.length) return null;
	return `Settings changed since \`up\`: ${changed.length === 1 ? "1 file" : `${changed.length} files`}`;
}

/**
 * The subagents' line in the model picker's menu: each role and its
 * model, set for the lab in models.toml. A chat on the test model runs them
 * on the test model. Null: no subagents.
 */
export function rolesLine(models: Models, chatModel: string | null): string | null {
	const roles = Object.entries(models.roles ?? {}).sort(([a], [b]) => a.localeCompare(b));
	if (!roles.length) return null;
	const onTest = !!models.test && chatModel === models.test;
	const name = (m: string) => modelName(models, m);
	const shown = roles.map(([role, model]) => `${role} ${name(onTest ? models.test! : model)}`).join(", ");
	return `Subagents: ${shown}` + (onTest ? ` (this chat is on ${name(models.test!)}, the test model)` : "");
}

/** A diff line's look: added, removed, a hunk's header, a file's, or context. */
export function diffKind(line: string): "add" | "del" | "hunk" | "file" | "same" {
	if (line.startsWith("+++") || line.startsWith("---")) return "file";
	if (line.startsWith("@@")) return "hunk";
	if (line.startsWith("+")) return "add";
	if (line.startsWith("-")) return "del";
	return "same";
}

/** The git lines for what was saved in the page: the diff, then the commit with the reason, or a gap for it. */
export function commitCommands(settingsDir: string, reason: string): Command[] {
	const git = gitLines(settingsDir, reason);
	return [
		{ line: git.diff, why: "what isn't committed yet, whoever saved it", highlight: false },
		git.commit
			? { line: git.commit, why: "commits everything not yet committed, under your git name: `up` takes only what is", highlight: true }
			: { line: `git -C ${shellWord(settingsDir)} commit -a -m '<the reason>'`, why: "type the reason above first",
				highlight: true, missing: "type the reason above first" },
	];
}
