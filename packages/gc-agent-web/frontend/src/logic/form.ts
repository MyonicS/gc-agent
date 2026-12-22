/**
 * The settings form, a prototype: lab.yaml, models.toml and
 * each setup's setup.yaml as fields, as VS Code's Settings UI shows
 * settings.json. The backend is gc_agent_web/settings_form.py: it gives the
 * fields, turns the form's changes into the file's text (its comments
 * kept), and the loaders check that text before it can be saved.
 */

export type FieldKind = "text" | "number" | "integer" | "bool" | "choice" | "choices" | "names" | "fixed" | "block";

export interface FormField {
	key: string[];
	label: string;
	help: string;
	kind: FieldKind;
	choices: string[];
	optional: boolean;          // may be left out ("not set")
	nullable: boolean;          // null is a value of its own
	set: boolean;               // the key is in the file
	value: unknown;
	text: string | null;        // a block's value, as text
	in_effect: unknown;         // the value in the copy `up` put into effect
	changed: boolean;           // differs from it
}

export interface FormView {
	path: string;
	hash: string;
	fields: FormField[];
	text: string;               // the file as it is, for "Edit as text"
	in_effect_of: string | null;    // the setup whose copy "in effect" means; null: none yet
	editable: boolean;
	settings_dir?: string | null;   // the settings folder on the lab PC, for the git lines; only to an editor
}

/** One change the form sends: a value, or the key taken out. */
export interface Change {
	key: string[];
	value?: unknown;
	unset?: boolean;
}

export const keyName = (key: string[]) => key.join(".");

/** The files the form covers, as the Settings page lists them. */
export interface FormFile {
	path: string;
	setup: string | null;       // the setup a setup.yaml belongs to; null for lab-wide files
	title: string;
}

export function formFiles(setups: string[]): FormFile[] {
	return [
		{ path: "lab.yaml", setup: null, title: "Lab" },
		{ path: "models.toml", setup: null, title: "Models" },
		...setups.map((s) => ({ path: `setups/${s}/setup.yaml`, setup: s, title: s })),
	];
}

/**
 * A field's group within its file: a model's or backend's name ("models.m"),
 * the section a key is in ("gc", "page"), or "general" for top-level keys.
 */
export function groupOf(field: FormField, fields: FormField[]): string {
	const k = field.key;
	if ((k[0] === "models" || k[0] === "backends") && k.length === 3) return `${k[0]}.${k[1]}`;
	if (k.length > 1) return k[0];
	// a top-level key with fields under it heads its own group (gc_server, tiled)
	return fields.some((f) => f.key.length > 1 && f.key[0] === k[0]) ? k[0] : "general";
}

/** The groups in the order their first field comes. */
export function grouped(fields: FormField[]): [string, FormField[]][] {
	const groups = new Map<string, FormField[]>();
	for (const f of fields) {
		const g = groupOf(f, fields);
		groups.set(g, [...(groups.get(g) ?? []), f]);
	}
	return [...groups.entries()];
}

/** Whether a field matches the search: its label, key, help or value, any case. */
export function matches(field: FormField, query: string): boolean {
	const q = query.trim().toLowerCase();
	if (!q) return true;
	const value = typeof field.value === "string" ? field.value : JSON.stringify(field.value ?? "");
	return [field.label, keyName(field.key), field.help, value].some((s) => s.toLowerCase().includes(q));
}

/**
 * The field a loader's problem is about. The loaders name a key after the
 * file and ": " ("setup.yaml: gc.expected_injection_s: must be ...");
 * models.toml names a model's key as "models.m: context ...". The longest
 * key named wins; null when none is.
 */
export function problemField(problem: string | null, fields: FormField[]): string | null {
	if (!problem) return null;
	let best: string | null = null;
	for (const f of fields) {
		const name = keyName(f.key);
		const last = f.key.length - 1;
		const forms = last > 0 ? [name, `${f.key.slice(0, last).join(".")}: ${f.key[last]}`] : [name];
		const named = forms.some((form) => problem.includes(`: ${form}:`) || problem.includes(`: ${form} `));
		if (named && (!best || name.length > best.length)) best = name;
	}
	return best;
}

/** A problem as shown under its field: without the file's path, which the form already names. */
export function shortProblem(problem: string | null, path: string): string | null {
	if (!problem) return problem;
	const at = problem.indexOf(`${path}: `);
	return at < 0 ? problem : problem.slice(at + path.length + 2);
}

/** A field's value with the form's change on it, if any. */
export function current(field: FormField, changes: Map<string, Change>): { set: boolean; value: unknown } {
	const c = changes.get(keyName(field.key));
	if (!c) return { set: field.set, value: field.value };
	return c.unset ? { set: false, value: null } : { set: true, value: c.value };
}

/**
 * The changes after one more: a value back to what the file says drops the
 * change, so an undone edit leaves nothing to save.
 */
export function withChange(changes: Map<string, Change>, field: FormField, change: Change): Map<string, Change> {
	const out = new Map(changes);
	const same = change.unset ? !field.set : field.set && JSON.stringify(change.value) === JSON.stringify(field.value);
	if (same) out.delete(keyName(field.key));
	else out.set(keyName(field.key), change);
	return out;
}

/** A list of names as typed: commas or new lines between them, blanks dropped. */
export function parseNames(text: string): string[] {
	return text.split(/[,\n]/).map((s) => s.trim()).filter(Boolean);
}

/** A number as typed, for a number or integer field; null when it isn't one. */
export function parseNumber(text: string, integer: boolean): number | null {
	if (!/^\s*-?\d+(\.\d+)?([eE][-+]?\d+)?\s*$/.test(text)) return null;
	const n = Number(text);
	if (!Number.isFinite(n) || (integer && !Number.isInteger(n))) return null;
	return n;
}

/** How a value from the file reads in a line ("in effect: 540"). */
export function valueLine(value: unknown): string {
	if (value === null || value === undefined) return "not set";
	if (Array.isArray(value)) return value.length ? value.join(", ") : "none";
	if (typeof value === "boolean") return value ? "on" : "off";
	return String(value);
}
