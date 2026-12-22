/**
 * Editing a settings file in the page, a prototype. The
 * backend is gc_agent_web/settings_edit.py: it checks an unsaved edit with
 * the same loaders as `gc-agent up`, and saves only an edit that loads,
 * into a file nobody saved meanwhile. Saving puts nothing into effect:
 * people commit and type `gc-agent up` on the lab PC (ADR-0022, ADR-0023).
 */

/** The loaders' verdict on an unsaved edit (POST /api/settings/check). */
export interface Check {
	ok: boolean;
	problem: string | null;     // the first refusal, naming its file
	here: boolean;              // the problem is in the file being edited
	line: number | null;        // the line it names in that file, if any
}

/** What the status line under the editor says. */
export type EditState =
	| { kind: "checking" }
	| { kind: "ok" }
	| { kind: "problem"; check: Check }
	| { kind: "unreachable"; why: string };

/** The language the editor highlights a file in, by its name. */
export function languageOf(path: string): "yaml" | "json" | "toml" | "text" {
	const name = path.toLowerCase();
	if (name.endsWith(".yaml") || name.endsWith(".yml")) return "yaml";
	if (name.endsWith(".json")) return "json";
	if (name.endsWith(".toml")) return "toml";
	return "text";
}

/**
 * Where the editor marks a problem: the line it names (1-based, kept within
 * the file), or the first line when it is in this file without one; null
 * when the problem is in another file (only the status line says it).
 */
export function problemLine(check: Check, lines: number): number | null {
	if (check.ok || !check.here) return null;
	const line = check.line ?? 1;
	return Math.min(Math.max(1, line), Math.max(1, lines));
}

/** The status line under the editor. */
export function stateLine(state: EditState, dirty: boolean): string {
	switch (state.kind) {
		case "checking": return "Checking with the loaders...";
		case "unreachable": return `Not checked: ${state.why}`;
		case "ok": return dirty ? "Loads: `gc-agent up` would take it. Not saved yet." : "Loads.";
		case "problem": return state.check.here
			? "Doesn't load, so it can't be saved:"
			: "Another file doesn't load, so nothing can be saved until it does:";
	}
}

/** Whether Save is offered: an edit that loads, not while it is being checked. */
export function canSave(state: EditState, dirty: boolean, saving: boolean): boolean {
	return dirty && !saving && state.kind === "ok";
}

/**
 * A reason as one line of a commit message: line breaks, control and
 * formatting characters (an escape, a direction mark) become one space, so
 * what is pasted into a terminal is what the page shows.
 */
export function oneLine(reason: string): string {
	return reason.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]+/gu, " ").replace(/\s+/g, " ").trim();
}

/** A word for the shell: as it is when it needs no quotes, else in single quotes, which nothing expands in. */
export function shellWord(s: string): string {
	return /^[\w@%+=:,./-]+$/.test(s) ? s : `'${s.replaceAll("'", "'\\''")}'`;
}

/** The message, always in single quotes, so a one-word reason reads like a longer one. */
function quoted(s: string): string {
	return `'${s.replaceAll("'", "'\\''")}'`;
}

/**
 * The lines to look at and commit what was saved, typed on the lab PC:
 * `up` refuses settings that aren't committed. The commit is the person's
 * who types it, under their own git name, as with an edit in VS Code; the
 * message is the reason typed in the page. `commit` is null until there is
 * one. The page never commits: a page that could write `.git` could make
 * the next git command typed there run anything (its hooks, its config).
 */
export function gitLines(settingsDir: string, reason: string): { diff: string; commit: string | null } {
	const dir = shellWord(settingsDir);
	const message = oneLine(reason);
	return {
		diff: `git -C ${dir} diff`,
		commit: message ? `git -C ${dir} commit -a -m ${quoted(message)}` : null,
	};
}
