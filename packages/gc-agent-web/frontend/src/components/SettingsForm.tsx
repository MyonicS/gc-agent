/**
 * The settings form, a prototype, as VS Code's Settings UI
 * shows settings.json: lab.yaml, models.toml and each setup's setup.yaml as
 * fields, each with its label, its key, one line of help and a control; a
 * search over all of them; the files down the side. A field changed here is
 * marked until it is saved, and a field that differs from the copy `up` put
 * into effect is marked so.
 *
 * Changes are kept in the page until Save. Each change asks the backend for
 * the file's new text (its comments kept) and the loaders' verdict; Save
 * sends that text the way the text editor does (Editor.tsx), refused unless
 * it loads and the file is still the one the form was made from. A nested
 * value the form doesn't edit (devices, a chemstation: block) is shown as
 * text, with the file one click away in the text editor.
 */
import { Fragment, useEffect, useRef, useState } from "react";
import { ApiError, get, post } from "../api.ts";
import {
	type Change, current, type FormField, type FormFile, formFiles, type FormView, grouped, keyName, matches,
	parseNames, parseNumber, problemField, shortProblem, valueLine, withChange,
} from "../logic/form.ts";
import { fileOnSetupPage, otherSetupFiles, shortName, statusLine } from "../logic/settings.ts";
import { go } from "../router.ts";
import { useLive } from "../store.ts";
import { SettingsEditor } from "./Editor.tsx";
import { LabSettings, ToTakeEffect, useSetupSettings } from "./Settings.tsx";

interface Check {
	ok: boolean;
	problem: string | null;
}

/** The Settings page: the form, or the files as before (with their diffs against each setup's copy). */
export function SettingsPage() {
	const [tab, setTab] = useState<"form" | "files" | null>(location.hash ? "form" : null);
	useEffect(() => {
		if (tab !== null) return;
		get("/api/settings").then((v) => setTab(v.editable ? "form" : "files"), () => setTab("files"));
	}, []);
	return (
		<>
			<div className="page settings-tabs">
				<h2>Settings</h2>
				<button className={`link${tab === "form" ? " on" : ""}`} onClick={() => setTab("form")}>Settings</button>
				<button className={`link${tab === "files" ? " on" : ""}`} onClick={() => setTab("files")}>Files and what changed</button>
			</div>
			{tab === "form" && <SettingsUI />}
			{tab === "files" && <LabSettings title={false} />}
		</>
	);
}

const GROUP_NAMES: Record<string, string> = {
	general: "General", page: "Page", notifier: "Notifier", rates: "Rates", gc: "GC", gc_server: "GC server",
	tiled: "Tiled", safe_state: "Safe values", roles: "Subagents", devices: "Devices",
};

/** models.toml's named entries, each shown in a box under its kind's heading. */
const ENTRY_KINDS: Record<string, string> = { backends: "Backends", models: "Models" };

function groupName(group: string): string {
	if (group.startsWith("models.")) return `Model ${group.slice(7)}`;
	if (group.startsWith("backends.")) return `Backend ${group.slice(9)}`;
	return GROUP_NAMES[group] ?? group;
}

/** Every file's form, one under the other, with a search and the files down the side. */
export function SettingsUI() {
	const st = useLive();
	const files = formFiles(st.setups);
	const [query, setQuery] = useState("");
	const [reason, setReason] = useState("");    // one commit message, shown under every file that waits for one
	return (
		<div className="page settings-ui">
			<input className="settings-search" type="search" placeholder="Search settings" value={query}
				onChange={(e) => setQuery(e.target.value)} aria-label="Search settings" />
			<div className="settings-ui-body">
				<nav className="settings-nav small">
					{files.map((f) => (
						<button key={f.path} className="link" onClick={() =>
							document.getElementById(`form-${f.path}`)?.scrollIntoView({ block: "start", behavior: "smooth" })}>
							{f.title}<span className="muted mono"> {f.path.split("/").pop()}</span>
						</button>
					))}
				</nav>
				<div className="settings-forms">
					{files.map((f) => (
						<Fragment key={f.path}>
							<FileForm file={f} query={query} reason={reason} onReason={setReason} />
							{f.setup && <OtherSetupSettings setup={f.setup} query={query} />}
						</Fragment>
					))}
				</div>
			</div>
		</div>
	);
}

/**
 * Under a setup's form: its other files (limits.json, devices/, gc/), which
 * have no form; each a link that opens it on the setup's page, where it is
 * read and edited.
 */
function OtherSetupSettings({ setup, query }: { setup: string; query: string }) {
	const { view } = useSetupSettings(setup);
	if (!view) return null;
	const groups = otherSetupFiles(view.files, setup, query);
	if (!groups.length) return null;
	return (
		<section className="card other-settings">
			<h4>Other {setup} settings</h4>
			<ul className="small">
				{groups.map(([group, fs]) => (
					<li key={group}>
						{group !== setup && <span className="mono muted">{group.slice(setup.length + 1)}/ </span>}
						{fs.map((f, i) => (
							<Fragment key={f.path}>
								{i > 0 && ", "}
								<a href={fileOnSetupPage(setup, f.path)} title={`Opens on ${setup}'s page`}
									onClick={(e) => { e.preventDefault(); go(fileOnSetupPage(setup, f.path)); }}>{shortName(f.path)}</a>
								{f.status && f.status !== "unchanged" && <> <span className={`dot-mark ${f.status}`}
									title={statusLine(f.status) ?? ""} /></>}
							</Fragment>
						))}
					</li>
				))}
			</ul>
		</section>
	);
}

/** One file's form, its own changes, check and Save. */
function FileForm({ file, query, reason, onReason }: {
	file: FormFile; query: string; reason: string; onReason: (r: string) => void;
}) {
	const st = useLive();
	// read again when a setup's settings change (a save here or in VS Code, an `up`)
	const live = JSON.stringify(st.setups.map((n) => st.state[n]?.settings?.fingerprint ?? null));
	const [view, setView] = useState<FormView | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [changes, setChanges] = useState<Map<string, Change>>(new Map());
	const [preview, setPreview] = useState<{ text: string; check: Check } | null>(null);
	const [checking, setChecking] = useState(false);
	const [saving, setSaving] = useState(false);
	const [notice, setNotice] = useState<string | null>(null);
	const [stale, setStale] = useState<FormView | null>(null);    // a newer file, while changes wait here
	const [asText, setAsText] = useState(false);
	const pending = useRef(0);
	const changed = useRef(0);          // how many changes wait here, for the read below
	changed.current = changes.size;
	const params = { path: file.path, setup: file.setup ?? undefined };
	const section = useRef<HTMLElement>(null);
	// opened from a setup's page (/settings#setups/<setup>/setup.yaml): this file, once it is shown
	const linked = useRef(decodeURIComponent(location.hash.slice(1)) === file.path);
	useEffect(() => {
		if (view && linked.current) {
			linked.current = false;
			section.current?.scrollIntoView({ block: "start" });
		}
	}, [view]);

	useEffect(() => {
		get("/api/settings/form", params).then((v: FormView) => {
			setError(null);
			setView((old) => {
				if (old && v.hash !== old.hash && changed.current) {
					setStale(v);
					return old;
				}
				return v;
			});
		}, (e) => setError(String(e.message ?? e)));
	}, [file.path, live]);

	// each change: the new text and the loaders' verdict on it, half a second after the last
	useEffect(() => {
		setPreview(null);
		if (!view || changes.size === 0) return;
		const n = ++pending.current;
		setChecking(true);
		const timer = setTimeout(() => {
			post("/api/settings/form/apply", { setup: file.setup, path: file.path, base: view.hash, changes: [...changes.values()] })
				.then((r) => { if (n === pending.current) setPreview(r); },
					(e) => { if (n === pending.current) setPreview({ text: "", check: { ok: false, problem: String(e.message ?? e) } }); })
				.finally(() => { if (n === pending.current) setChecking(false); });
		}, 500);
		return () => clearTimeout(timer);
	}, [changes, view?.hash]);

	async function save() {
		if (!view || !preview?.check.ok) return;
		setSaving(true);
		try {
			await post("/api/settings/save", { setup: file.setup, path: file.path, text: preview.text, base: view.hash });
			const v = await get("/api/settings/form", params);
			setView(v);
			setChanges(new Map());
			setStale(null);
			setNotice("Saved into the settings folder.");
		} catch (e) {
			setNotice(e instanceof ApiError && e.status === 409
				? "Not saved: the file was saved elsewhere meanwhile."
				: `Not saved: ${e instanceof Error ? e.message : String(e)}`);
		} finally {
			setSaving(false);
		}
	}

	function takeNewer() {
		if (!stale) return;
		setView(stale);
		setStale(null);
		setChanges(new Map());
		setNotice("Loaded the file as it is now; your changes here are dropped.");
	}

	if (error) return <section className="card form-file" id={`form-${file.path}`}><h3>{file.title}</h3>
		<p className="state-alert small">{error}</p></section>;
	if (!view) return <section className="card form-file" id={`form-${file.path}`}><h3>{file.title}</h3>
		<p className="muted small">Reading...</p></section>;
	const shown = view.fields.filter((f) => matches(f, query));
	if (query && !shown.length) return null;
	const problem = preview && !preview.check.ok ? preview.check.problem : null;
	const atField = problemField(problem, view.fields);
	const canSave = !!preview?.check.ok && !checking && !saving && !stale && changes.size > 0;
	return (
		<section className="card form-file" id={`form-${file.path}`} ref={section}>
			<div className="row form-file-head">
				<h3 className="grow">{file.title} <span className="mono muted small">{file.path}</span></h3>
				{view.editable && !asText && <button className="link small" onClick={() => setAsText(true)}
					disabled={changes.size > 0} title={changes.size ? "save or discard the changes here first" : ""}>Edit as text</button>}
			</div>
			{view.in_effect_of === null && <p className="small muted">Nothing in effect yet: no setup was started (gc-agent up).</p>}
			{asText ? (
				<SettingsEditor setup={file.setup} file={{ path: file.path, kind: "text", status: null, text: view.text,
					refused: null, hash: view.hash }} onClose={() => { setAsText(false); get("/api/settings/form", params).then(setView); }} />
			) : (
				<>
					{changes.size > 0 && (
						<div className="form-save-bar row small">
							<span className="grow">
								{changes.size === 1 ? "1 change" : `${changes.size} changes`} not saved:{" "}
								{checking ? <span className="muted">checking with the loaders...</span>
									: preview?.check.ok ? <span className="state-running">loads</span>
									: problem ? <span className="state-alert">doesn't load{atField ? ` (${atField})` : ""}</span> : null}
							</span>
							<button className="primary" disabled={!canSave} onClick={() => void save()}>{saving ? "Saving..." : "Save"}</button>
							<button disabled={saving} onClick={() => setChanges(new Map())}>Discard</button>
						</div>
					)}
					{stale && <p className="small state-waiting">The file was saved elsewhere while you changed it here, so this can't be
						saved over it. <button className="link" onClick={takeNewer}>Load it (your changes here are dropped)</button></p>}
					{problem && !atField && <p className="small state-alert mono form-problem">{problem}</p>}
					{notice && <p className="small form-notice"><WithCode text={notice} /></p>}
					{view.editable && view.settings_dir && view.fields.some((f) => f.changed) && changes.size === 0 && !query &&
						<ToTakeEffect settingsDir={view.settings_dir} setup={file.setup} reason={reason} onReason={onReason} />}
					{grouped(shown).map(([group, fields], i, all) => {
						// a model or backend of models.toml: a box of its own, under a heading for its kind,
						// apart from the file's general settings above
						const entry = ENTRY_KINDS[group.split(".")[0]] && group.includes(".") ? group.split(".")[0] : null;
						const first = entry !== null && (i === 0 || !all[i - 1][0].startsWith(`${entry}.`));
						return (
							<div key={group}>
								{first && <h4 className="form-entries-head">{ENTRY_KINDS[entry!]}</h4>}
								<div className={`form-group${entry ? " form-entry" : ""}`}>
									<h4>{groupName(group)}</h4>
									{fields.map((f) => (
										<FieldRow key={keyName(f.key)} field={f} editable={view.editable} changes={changes}
											problem={atField === keyName(f.key) ? shortProblem(problem, file.path) : null}
											onChange={(c) => { setNotice(null); setChanges((old) => withChange(old, f, c)); }} />
									))}
								</div>
							</div>
						);
					})}
				</>
			)}
		</section>
	);
}

/** One setting: its label and key, its marks, its help, its control, and its problem if it has one. */
function FieldRow({ field, editable, changes, problem, onChange }: {
	field: FormField; editable: boolean; changes: Map<string, Change>; problem: string | null; onChange: (c: Change) => void;
}) {
	const now = current(field, changes);
	const staged = changes.has(keyName(field.key));
	const disabled = !editable;
	return (
		<div className={`form-field${staged ? " staged" : ""}${problem ? " has-problem" : ""}`}>
			<div className="form-field-head">
				<strong>{field.label}</strong> <span className="mono muted small">{keyName(field.key)}</span>
				{staged && <span className="small state-waiting"> not saved</span>}
				{field.changed && !staged && <span className="small state-waiting"
					title="differs from the copy gc-agent up put into effect"> changed since up (in effect: {valueLine(field.in_effect)})</span>}
			</div>
			<div className="small muted">{field.help}</div>
			<Control field={field} value={now.value} set={now.set} disabled={disabled} onChange={onChange} />
			{field.optional && now.set && editable && field.kind !== "block" && (
				<button className="link small" onClick={() => onChange({ key: field.key, unset: true })}>leave out</button>)}
			{problem && <div className="small state-alert mono">{problem}</div>}
		</div>
	);
}

function Control({ field, value, set, disabled, onChange }: {
	field: FormField; value: unknown; set: boolean; disabled: boolean; onChange: (c: Change) => void;
}) {
	const change = (v: unknown) => onChange({ key: field.key, value: v });
	switch (field.kind) {
		case "fixed":
			return <div><code>{valueLine(value)}</code></div>;
		case "block":
			return <pre className="settings-text form-block">{field.text ?? "not set"}</pre>;
		case "bool":
			return (
				<label className="small form-bool">
					<input type="checkbox" disabled={disabled} checked={value === true} onChange={(e) => change(e.target.checked)} />
					{" "}{set ? (value ? "on" : "off") : "not set (off)"}
				</label>
			);
		case "choice":
			return (
				<select disabled={disabled} value={set && typeof value === "string" ? value : ""}
					onChange={(e) => e.target.value === "" ? onChange({ key: field.key, unset: true }) : change(e.target.value)}>
					{(field.optional || !set) && <option value="">{field.optional ? "not set" : "choose"}</option>}
					{field.choices.map((c) => <option key={c} value={c}>{c}</option>)}
				</select>
			);
		case "choices": {
			const chosen = Array.isArray(value) ? (value as string[]) : [];
			return (
				<div className="form-choices">
					{field.choices.map((c) => (
						<label key={c} className="small">
							<input type="checkbox" disabled={disabled} checked={chosen.includes(c)}
								onChange={(e) => change(e.target.checked ? [...chosen, c] : chosen.filter((x) => x !== c))} /> {c}
						</label>
					))}
				</div>
			);
		}
		case "names":
			return <NamesInput value={Array.isArray(value) ? (value as string[]) : []} disabled={disabled} onChange={change} />;
		case "number":
		case "integer":
			return <NumberInput value={typeof value === "number" ? value : null} integer={field.kind === "integer"}
				disabled={disabled} onChange={change} />;
		default:
			return <input type="text" className="form-text" disabled={disabled} value={value === null || value === undefined ? "" : String(value)}
				placeholder={field.nullable ? "null" : ""}
				onChange={(e) => change(field.nullable && e.target.value === "" ? null : e.target.value)} />;
	}
}

/** A number as typed: passed on once it is one; "not a number" meanwhile. */
function NumberInput({ value, integer, disabled, onChange }: {
	value: number | null; integer: boolean; disabled: boolean; onChange: (v: number) => void;
}) {
	const [text, setText] = useState(value === null ? "" : String(value));
	useEffect(() => { if (parseNumber(text, integer) !== value) setText(value === null ? "" : String(value)); }, [value]);
	const bad = text !== "" && parseNumber(text, integer) === null;
	return (
		<span>
			<input type="text" inputMode="decimal" className="form-number" disabled={disabled} value={text}
				onChange={(e) => {
					setText(e.target.value);
					const n = parseNumber(e.target.value, integer);
					if (n !== null) onChange(n);
				}} />
			{bad && <span className="small state-alert"> {integer ? "not a whole number" : "not a number"}</span>}
		</span>
	);
}

/** A list of names, separated by commas or new lines. */
function NamesInput({ value, disabled, onChange }: { value: string[]; disabled: boolean; onChange: (v: string[]) => void }) {
	const [text, setText] = useState(value.join(", "));
	useEffect(() => {
		if (JSON.stringify(parseNames(text)) !== JSON.stringify(value)) setText(value.join(", "));
	}, [JSON.stringify(value)]);
	return <textarea className="form-names mono" rows={Math.min(6, Math.max(2, Math.ceil(text.length / 70)))} disabled={disabled}
		value={text} onChange={(e) => { setText(e.target.value); onChange(parseNames(e.target.value)); }} />;
}

function WithCode({ text }: { text: string }) {
	return <>{text.split("`").map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part))}</>;
}
