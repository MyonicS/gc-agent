/**
 * The settings: the files
 * in the settings folder against the copy `up` put into effect, the
 * loaders' verdict, the diff, the commands to type on the lab PC and the fresh
 * start's record. Read only, unless lab.yaml's page.edit_settings lets an
 * admin edit a file here (a prototype: Editor.tsx); even then
 * the page commits nothing and puts nothing into effect: it gives the git
 * lines, with the reason typed here as the message, and `gc-agent up`, typed
 * by a person in a terminal on the lab PC (ADR-0022, ADR-0024).
 *
 * The files are read again when the setup's "settings" event changes (a
 * save in the settings folder, an `up`), so a mark appears within seconds.
 */
import { useEffect, useRef, useState } from "react";
import { get, setupApi } from "../api.ts";
import {
	type Command, commands, commitCommands, diffKind, type FreshStart, grouped, inEffectLine, type SettingsFile,
	type SetupSettings, shortName, statusLine, type Verdict,
} from "../logic/settings.ts";
import { go } from "../router.ts";
import { useLive } from "../store.ts";
import { SettingsEditor } from "./Editor.tsx";
import { Markdown } from "./Markdown.tsx";

/**
 * The setup's settings, read again whenever its "settings" event changes,
 * and again a second later while what was read isn't what the event says
 * (its fingerprint): a read can catch a file between two saves that the
 * watcher, which lets saves settle, never reports.
 */
export function useSetupSettings(setup: string): { view: SetupSettings | null; error: string | null } {
	const live = useLive().state[setup]?.settings;
	const key = JSON.stringify(live ?? null);
	const [view, setView] = useState<SetupSettings | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [again, setAgain] = useState(0);
	useEffect(() => {
		let gone = false;
		let timer: ReturnType<typeof setTimeout> | undefined;
		get(`${setupApi(setup)}/settings`).then((v) => {
			if (gone) return;
			setView(v);
			setError(null);
			if (live?.fingerprint && v.fingerprint !== live.fingerprint) timer = setTimeout(() => setAgain((n) => n + 1), 1000);
		}, (e) => { if (!gone) setError(String(e.message ?? e)); });
		return () => { gone = true; clearTimeout(timer); };
	}, [setup, key, again]);
	return { view, error };
}

export function VerdictLine({ verdict }: { verdict: Verdict }) {
	return verdict.ok ? (
		<p className="verdict ok"><span className="state-running">Every file loads</span>{" "}
			<span className="muted small">(not checked here: {verdict.not_checked})</span></p>
	) : (
		<p className="verdict state-alert"><strong>A file doesn't load</strong>, so <code>gc-agent up</code> would refuse
			it: <span className="mono">{verdict.problem}</span></p>
	);
}

/** A line with its `quoted` parts as code. */
export function WithCode({ text }: { text: string }) {
	return <>{text.split("`").map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part))}</>;
}

function Mark({ file }: { file: SettingsFile }) {
	const line = statusLine(file.status);
	return line ? <span className={`file-mark ${file.status}`}><WithCode text={line} /></span> : null;
}

/** Whether the Settings page has a form for a file (lab.yaml, models.toml, a setup.yaml). */
function hasForm(path: string): boolean {
	return path === "lab.yaml" || path === "models.toml" || /^setups\/[^/]+\/setup\.yaml$/.test(path);
}

/** Whether a file can be opened in the editor: an existing text file, shown. */
function editableFile(file: SettingsFile): boolean {
	return file.kind === "text" && !file.refused && file.text !== null && !!file.hash && file.status !== "deleted";
}

/**
 * One file: its text (Markdown rendered, with its source), an image, or why
 * it isn't shown; the diff for a changed one. With `edit`, an Edit button
 * that opens it in the editor (`edit.setup`: null on the Settings page).
 */
export function FileView({ setup, file, diffUrl, edit }: {
	setup: string; file: SettingsFile; diffUrl?: string; edit?: { setup: string | null };
}) {
	const [editing, setEditing] = useState(false);
	const [source, setSource] = useState(false);
	const [diff, setDiff] = useState<string[] | null>(null);
	const [showDiff, setShowDiff] = useState(file.status === "changed");
	const url = diffUrl ?? `${setupApi(setup)}/settings/diff`;
	const differs = file.status === "changed" || file.status === "new" || file.status === "deleted";
	useEffect(() => {
		setDiff(null);
		if (differs && file.kind === "text") get(url, { path: file.path }).then((d) => setDiff(d.lines ?? []), () => setDiff([]));
	}, [url, file.path, file.status, file.text]);
	const markdown = file.path.toLowerCase().endsWith(".md");
	if (editing && edit) return <SettingsEditor setup={edit.setup} file={file} onClose={() => setEditing(false)} />;
	let body;
	if (file.refused) body = <p className="muted">{file.refused}</p>;
	else if (file.kind === "image") body = <img className="settings-image" alt={file.path}
		src={`${setupApi(setup)}/settings/file?path=${encodeURIComponent(file.path)}`} />;
	else if (file.text === null) body = <p className="muted">Not text: not shown here.</p>;
	else if (showDiff && diff) body = <DiffView lines={diff} />;
	else if (markdown && !source) body = <div className="settings-markdown"><Markdown text={file.text} /></div>;
	else body = <pre className="settings-text">{file.text}</pre>;
	return (
		<div className="file-view">
			<div className="row small">
				<strong className="mono grow">{file.path}</strong>
				{differs && file.kind === "text" && (
					<button className="link" onClick={() => setShowDiff(!showDiff)}>{showDiff ? "the file" : "what changed"}</button>)}
				{markdown && !(showDiff && diff) && (
					<button className="link" onClick={() => setSource(!source)}>{source ? "rendered" : "source"}</button>)}
				{edit && hasForm(file.path) && <button className="link small" onClick={() => go(`/settings#${file.path}`)}>
					in the settings form</button>}
				{edit && editableFile(file) && <button className="small" onClick={() => setEditing(true)}>Edit</button>}
			</div>
			<Mark file={file} />
			{body}
		</div>
	);
}

export function DiffView({ lines }: { lines: string[] }) {
	if (!lines.length) return <p className="muted small">No difference in its text.</p>;
	return (
		<pre className="diff">
			{lines.map((l, i) => <div key={i} className={`diff-${diffKind(l)}`}>{l || " "}</div>)}
		</pre>
	);
}

/**
 * The setup's files, grouped by folder, each with its mark; one opened below.
 * A file named after the address's # (a link from the Settings page) is open
 * at first, scrolled to.
 */
export function SettingsFiles({ setup, files, diffUrl, edit }: {
	setup: string; files: SettingsFile[]; diffUrl?: string; edit?: { setup: string | null };
}) {
	const [linked] = useState(() => {
		const path = decodeURIComponent(location.hash.slice(1));
		return files.some((f) => f.path === path) ? path : null;
	});
	const [open, setOpen] = useState<string | null>(linked);
	const box = useRef<HTMLDivElement>(null);
	useEffect(() => { if (linked) box.current?.scrollIntoView({ block: "start" }); }, []);
	const opened = files.find((f) => f.path === open) ?? null;
	return (
		<div className="settings-files" ref={box}>
			<ul className="settings-list">
				{grouped(files, setup).map(([group, fs]) => (
					<li key={group}>
						<div className="small muted">{group}</div>
						<ul>
							{fs.map((f) => (
								<li key={f.path}>
									<button className={`link${f.path === open ? " on" : ""}`}
										onClick={() => setOpen(f.path === open ? null : f.path)}>{shortName(f.path)}</button>
									{f.status && f.status !== "unchanged" && <span className={`dot-mark ${f.status}`} title={statusLine(f.status) ?? ""} />}
								</li>
							))}
						</ul>
					</li>
				))}
			</ul>
			{opened ? <FileView key={opened.path} setup={setup} file={opened} diffUrl={diffUrl} edit={edit} />
				: <p className="muted small file-view">Pick a file to read it.</p>}
		</div>
	);
}

async function copyText(text: string): Promise<boolean> {
	try {
		await navigator.clipboard.writeText(text);
		return true;
	} catch {
		return false;
	}
}

function CommandRow({ c }: { c: Command }) {
	const [copied, setCopied] = useState<string | null>(null);
	return (
		<li className={c.highlight ? "command highlight" : "command"}>
			<code className={c.missing ? "muted" : ""}>{c.line}</code>
			<button className="small" disabled={!!c.missing} title={c.missing ?? ""}
				onClick={async () => setCopied(await copyText(c.line) ? "copied" : "select it to copy")}>
				{copied ?? "copy"}
			</button>
			<span className="small muted">{c.why}</span>
		</li>
	);
}

/**
 * The reason for the commit, typed here and put into the git line to copy
 * (the page never commits: logic/editing.ts, gitLines).
 */
function ReasonInput({ reason, onReason }: { reason: string; onReason: (r: string) => void }) {
	return (
		<label className="commit-reason small">
			<span>Commit message</span>
			<input type="text" value={reason} placeholder="Why did you change this?" maxLength={500}
				onChange={(e) => onReason(e.target.value)} />
		</label>
	);
}

/** The commands to type on the lab PC, and what is in effect now. */
export function CommandsPanel({ setup, changed, about, inEffect, settingsDir }: {
	setup: string; changed: number; about: FreshStart | null; inEffect: SetupSettings["in_effect"]; settingsDir?: string | null;
}) {
	const [reason, setReason] = useState("");
	const committing = !!settingsDir && changed > 0;
	return (
		<div className="commands">
			<p className="small">{inEffectLine(inEffect)}</p>
			{changed > 0 && <p className="small state-waiting">
				{changed === 1 ? "A settings file changed" : `${changed} settings files changed`} since then: not in effect until
				{committing ? " committed and " : " "}<code>gc-agent up {setup}</code>.</p>}
			<p className="small muted">Type these in a terminal on the lab PC (the page can't commit, start or change a container):</p>
			{committing && <ReasonInput reason={reason} onReason={setReason} />}
			<ul className="command-list">{commands(setup, changed, about, settingsDir, reason).map((c) => <CommandRow key={c.line} c={c} />)}</ul>
		</div>
	);
}

/**
 * Under a file of the settings form, while it differs from what is in
 * effect: the reason, the git lines and `up`. A setup's file needs that
 * setup's `up`; lab.yaml and models.toml every setup's.
 */
export function ToTakeEffect({ settingsDir, setup, reason, onReason }: {
	settingsDir: string; setup: string | null; reason: string; onReason: (r: string) => void;
}) {
	const up: Command = setup
		? { line: `gc-agent up ${setup}`, why: "puts it into effect; refused while a plan runs", highlight: true }
		: { line: "gc-agent up", why: "every setup: this file is lab-wide; refused while a plan runs", highlight: true };
	return (
		<div className="commands to-take-effect">
			<p className="small state-waiting">Not in effect yet. Type these in a terminal on the lab PC
				(the page can't commit or start anything):</p>
			<ReasonInput reason={reason} onReason={onReason} />
			<ul className="command-list">{[...commitCommands(settingsDir, reason), up].map((c) => <CommandRow key={c.line} c={c} />)}</ul>
		</div>
	);
}

/** The fresh start's record (state/ABOUT.json): the period and its check, line by line. */
export function FreshStartRecord({ about }: { about: FreshStart | null }) {
	if (!about) return <p className="muted small">This period didn't begin with a fresh start: nothing recorded.</p>;
	const check = about.check;
	return (
		<div className="fresh-start">
			<p className="small">Period <strong>{about.name ?? "?"}</strong>, started {about.started?.slice(0, 16).replace("T", " ") ?? "?"}
				{about.by ? ` by ${about.by}` : ""}: the check is{" "}
				{check?.ok ? <span className="state-running">green</span> : <span className="state-alert">red</span>}.</p>
			{check && (
				<ul className="check-lines small">
					{check.lines.map(([ok, text], i) => (
						<li key={i} className={ok ? "" : text.includes(": not yet") ? "state-waiting" : "state-alert"}>
							<span aria-hidden="true">{ok ? "✓" : text.includes(": not yet") ? "…" : "✗"}</span> {text}
						</li>
					))}
				</ul>
			)}
		</div>
	);
}

/** The setup page's part: the verdict on top, the files, the commands, the fresh start's record. */
export function SetupSettingsSection({ setup }: { setup: string }) {
	const { view, error } = useSetupSettings(setup);
	if (error) return <p className="state-alert">The settings can't be read: {error}</p>;
	if (!view) return <p className="muted">Reading the settings...</p>;
	const changed = view.files.filter((f) => f.status && f.status !== "unchanged").length;
	return (
		<>
			<h3>Settings</h3>
			<VerdictLine verdict={view.verdict} />
			{view.editable && <p className="small muted">You may edit these files here: a save goes into the settings folder,
				checked by the same loaders as <code>gc-agent up</code>. It is in effect only once committed and started, below.</p>}
			<SettingsFiles setup={setup} files={view.files} edit={view.editable ? { setup } : undefined} />
			<h3>Commands</h3>
			<CommandsPanel setup={setup} changed={changed} about={view.fresh_start} inEffect={view.in_effect}
				settingsDir={view.editable ? view.settings_dir : null} />
			<h3>This period</h3>
			<FreshStartRecord about={view.fresh_start} />
		</>
	);
}

interface LabFile {
	path: string;
	kind: string;
	text: string | null;
	refused: string | null;
	hash?: string | null;
	status: Record<string, SettingsFile["status"]>;
}

/** The Settings page: lab.yaml and models.toml, the verdict, and each one against every setup's copy in effect. */
export function LabSettings({ title = true }: { title?: boolean }) {
	const st = useLive();
	const key = JSON.stringify(st.setups.map((n) => st.state[n]?.settings ?? null));
	const [view, setView] = useState<{ files: LabFile[]; verdict: Verdict; editable?: boolean } | null>(null);
	const [editing, setEditing] = useState<string | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [diffFor, setDiffFor] = useState<{ path: string; setup: string } | null>(null);
	const [diff, setDiff] = useState<string[] | null>(null);
	useEffect(() => {
		get("/api/settings").then((v) => { setView(v); setError(null); }, (e) => setError(String(e.message ?? e)));
	}, [key]);
	useEffect(() => {
		setDiff(null);
		if (diffFor) get("/api/settings/diff", diffFor).then((d) => setDiff(d.lines ?? []), () => setDiff([]));
	}, [diffFor?.path, diffFor?.setup, key]);
	if (error) return <div className="page"><p className="state-alert">The settings can't be read: {error}</p></div>;
	if (!view) return <div className="page"><p className="muted">Reading the settings...</p></div>;
	return (
		<div className="page">
			{title && <h2>Settings</h2>}
			<p className="small muted">{view.editable
				? <>The lab's files, edited here or in the settings folder, committed by people and put into effect by{" "}
					<code>gc-agent up</code>, typed on the lab PC.</>
				: <>The lab's files, read only: edited and committed by people in the settings folder,
					put into effect by <code>gc-agent up</code>, typed on the lab PC.</>}{" "}
				Each setup's own files are on its page:{" "}
				{st.setups.map((s, i) => <span key={s}>{i > 0 && ", "}<a href={`/setups/${encodeURIComponent(s)}`}
					onClick={(e) => { e.preventDefault(); go(`/setups/${encodeURIComponent(s)}`); }}>{s}</a></span>)}.</p>
			<VerdictLine verdict={view.verdict} />
			{view.files.map((f) => editing === f.path ? (
				<div key={f.path} className="card">
					<SettingsEditor setup={null} file={{ ...f, status: null }} onClose={() => setEditing(null)} />
				</div>
			) : (
				<div key={f.path} className="card">
					<div className="row"><strong className="mono grow">{f.path}</strong>
						{view.editable && f.kind === "text" && f.text !== null && f.hash && !f.refused &&
							<button className="small" onClick={() => setEditing(f.path)}>Edit</button>}</div>
					<ul className="small lab-file-status">
						{Object.entries(f.status).map(([setup, status]) => (
							<li key={setup}>
								{setup}: {status === null ? <span className="muted">never started</span>
									: status === "unchanged" ? <span className="muted">in effect</span>
									: <><span className={`file-mark ${status}`}><WithCode text={statusLine(status) ?? ""} /></span>{" "}
										<button className="link" onClick={() => setDiffFor(diffFor?.path === f.path && diffFor.setup === setup ? null : { path: f.path, setup })}>
											{diffFor?.path === f.path && diffFor.setup === setup ? "hide" : "what changed"}</button></>}
							</li>
						))}
					</ul>
					{diffFor?.path === f.path && diff ? <DiffView lines={diff} />
						: f.refused ? <p className="muted">{f.refused}</p> : <pre className="settings-text">{f.text}</pre>}
				</div>
			))}
		</div>
	);
}
