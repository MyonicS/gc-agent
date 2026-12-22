/**
 * The side panel:
 * Documents, Figures, Runs, Subagents, Journal, and Export (the campaign in
 * one zip, an icon alone at the end). Every file comes through the
 * backend's reader, and the panel never asks for a path the backend didn't
 * list.
 */
import { type ComponentType, useEffect, useState } from "react";
import { campaignApi, fileUrl, get, hintUrl, post, setupApi } from "../api.ts";
import { type Listed, useProposedHints } from "../campaignData.ts";
import { buildRows, type Entry } from "../logic/chat.ts";
import { type ExportState, exportView } from "../logic/export.ts";
import {
	figuresOf, forYou, tooLargeFigures, filterJournal, groupByPhase, journalKind, newestInjectionsFirst, newestRunsFirst, sameTask,
	type Figure, type JournalEntry,
} from "../logic/panel.ts";
import { clock } from "../logic/run.ts";
import { store, useLive } from "../store.ts";
import { RowView } from "./Chat.tsx";
import { Chromatogram } from "./Chromatogram.tsx";
import { DocumentsIcon, ExportIcon, FiguresIcon, JournalIcon, RunsIcon, SubagentsIcon } from "./Icons.tsx";
import { Code, Markdown } from "./Markdown.tsx";

const LANGUAGES: Record<string, string> = { py: "python", json: "json", yaml: "yaml", yml: "yaml", toml: "toml", sh: "bash" };

type Tab = "documents" | "figures" | "runs" | "subagents" | "journal" | "export";
const TABS: [Tab, string, ComponentType][] = [
	["documents", "Documents", DocumentsIcon], ["figures", "Figures", FiguresIcon], ["runs", "Runs", RunsIcon],
	["subagents", "Subagents", SubagentsIcon], ["journal", "Journal", JournalIcon],
];
const EXPORT = "Export: the whole campaign in one zip, its data, folder, sessions and logs";

/** Finds the first element of the chat that matches and shows it (Campaign's). */
export type ShowInChat = (match: (el: HTMLElement) => boolean) => void;

interface Props {
	setup: string;
	slug: string;
	files: Listed[];
	filesError: string | null;
	journal: JournalEntry[];
	openPath: string | null;
	onOpen: (p: string | null) => void;
	onShowInChat: ShowInChat;
}

export function SidePanel({ setup, slug, files, filesError, journal, openPath, onOpen, onShowInChat }: Props) {
	const [tab, setTab] = useState<Tab>("documents");
	const hints = useProposedHints(setup, slug);
	const [openHint, setOpenHint] = useState<string | null>(null);
	useEffect(() => { if (openPath) { setTab("documents"); setOpenHint(null); } }, [openPath]);

	return (
		<div className="panel">
			<div className="tabs">
				{TABS.map(([t, label, TabIcon]) => (
					<button key={t} className={tab === t ? "on" : ""}
						onClick={() => { setTab(t); if (t === "documents") { onOpen(null); setOpenHint(null); } }}>
						<TabIcon /><span className="tab-word">{label}</span>
					</button>
				))}
				<button className={`export ${tab === "export" ? "on" : ""}`} title={EXPORT} aria-label={EXPORT}
					onClick={() => setTab("export")}><ExportIcon /></button>
			</div>
			<div className="panel-body">
				{tab === "documents" && <Documents setup={setup} slug={slug} files={files} error={filesError} openPath={openPath} onOpen={onOpen}
					hints={hints} openHint={openHint} onOpenHint={setOpenHint} />}
				{tab === "figures" && <Figures setup={setup} slug={slug} files={files} journal={journal} onShowInChat={onShowInChat} />}
				{tab === "runs" && <Runs setup={setup} slug={slug} />}
				{tab === "subagents" && <Subagents setup={setup} slug={slug} onShowInChat={onShowInChat} />}
				{tab === "journal" && <Journal entries={journal} />}
				{tab === "export" && <Export setup={setup} slug={slug} />}
			</div>
		</div>
	);
}

// ---- Documents ------------------------------------------------------------------------------

export function Documents({ setup, slug, files, error, openPath, onOpen, hints = [], openHint = null, onOpenHint = () => {} }: {
	setup: string; slug: string; files: Listed[]; error: string | null; openPath: string | null; onOpen: (p: string | null) => void;
	hints?: Listed[]; openHint?: string | null; onOpenHint?: (p: string | null) => void;
}) {
	const shown = files.filter((f) => f.kind !== "folder");
	const mine = shown.filter((f) => forYou(f.path));
	const working = shown.filter((f) => !forYou(f.path));
	const opened = openPath ? files.find((f) => f.path === openPath) : null;
	const hint = openHint ? hints.find((h) => h.path === openHint) : null;
	return (
		<>
			{error && <div className="error small">{error}</div>}
			{hint ? (
				<>
					<button className="link small" onClick={() => onOpenHint(null)}>All documents</button>
					<Document setup={setup} slug={slug} file={hint} onOpen={onOpen} urlOf={(p) => hintUrl(setup, slug, p)} />
				</>
			) : opened ? (
				<>
					<button className="link small" onClick={() => onOpen(null)}>All documents</button>
					<Document setup={setup} slug={slug} file={opened} onOpen={onOpen} />
				</>
			) : openPath ? (
				<p className="muted">{openPath}: not in the campaign's folder listing.</p>
			) : (
				<>
					<h4>For you</h4>
					<FileList files={mine} onOpen={onOpen} />
					<h4>Proposed hints</h4>
					<FileList files={hints} onOpen={onOpenHint} />
					<details>
						<summary>Working files ({working.length})</summary>
						<FileList files={working} onOpen={onOpen} />
					</details>
				</>
			)}
		</>
	);
}

function when(seconds: number): string {
	return new Date(seconds * 1000).toLocaleString();
}

function FileList({ files, onOpen }: { files: Listed[]; onOpen: (p: string) => void }) {
	if (!files.length) return <p className="muted small">None yet.</p>;
	return (
		<ul className="doclist">
			{files.map((f) => (
				<li key={f.path}>
					{f.kind === "link" ? <span className="muted">{f.name}: not shown: a link</span> :
						f.too_large ? <span className="muted">{f.name}: too large</span> :
							<button className="link" onClick={() => onOpen(f.path)}>{f.name}</button>}
					<span className="muted small"> {when(f.modified)}</span>
				</li>
			))}
		</ul>
	);
}

/** A file shown in the panel; `urlOf` says where its reader is (a campaign's file by default). */
export function Document({ setup, slug, file, onOpen, urlOf = (p) => fileUrl(setup, slug, p) }: {
	setup: string; slug: string; file: Listed; onOpen: (p: string) => void; urlOf?: (p: string) => string;
}) {
	const [text, setText] = useState<string | null>(null);
	const [refused, setRefused] = useState<string | null>(null);
	const url = urlOf(file.path);
	const ext = file.path.split(".").pop()?.toLowerCase() ?? "";

	useEffect(() => {
		setText(null);
		setRefused(null);
		if (file.kind === "link") { setRefused("not shown: a link"); return; }
		if (file.too_large) { setRefused("too large"); return; }
		if (file.kind !== "text") return;
		let gone = false;             // another file is open by the time this one is read
		fetch(url).then(async (r) => {
			const read = r.ok ? await r.text() : null;
			const why = r.ok ? null : (await r.json().catch(() => ({}))).refused ?? r.statusText;
			if (gone) return;
			setText(read);
			setRefused(why);
		}).catch((e) => { if (!gone) setRefused(e.message); });
		return () => { gone = true; };
	}, [url, file.kind, file.modified]);

	return (
		<div>
			<h4 className="mono">{file.name} <span className="muted small">changed {when(file.modified)}</span></h4>
			{refused && <p className="muted">{refused}</p>}
			{file.kind === "image" && !file.too_large && <img className="frame" src={`${url}&v=${file.modified}`} alt={file.name} style={{ maxWidth: "100%" }} />}
			{file.kind === "text" && text !== null && (
				ext === "md" ? <Markdown text={text} from={file.path} fileUrl={urlOf} open={onOpen} />
					: ext === "csv" || ext === "tsv" ? <Table text={text} sep={ext === "tsv" ? "\t" : ","} />
						: <Code text={text} language={LANGUAGES[ext] ?? "plaintext"} />
			)}
			{(file.kind === "other" || file.kind === "session") && !file.too_large && (
				<p>{file.size} bytes. <a href={url} download>Download</a></p>
			)}
		</div>
	);
}

/** A CSV as a table you can sort (a simple split: no quoted separators). */
function Table({ text, sep }: { text: string; sep: string }) {
	const [sort, setSort] = useState<{ col: number; up: boolean } | null>(null);
	const lines = text.split(/\r?\n/).filter((l) => l.length).map((l) => l.split(sep));
	const [head, ...body] = lines;
	if (!head) return <p className="muted">empty</p>;
	const rows = sort ? [...body].sort((a, b) => {
		const x = a[sort.col] ?? "", y = b[sort.col] ?? "";
		const nx = Number(x), ny = Number(y);
		const c = !Number.isNaN(nx) && !Number.isNaN(ny) ? nx - ny : x.localeCompare(y);
		return sort.up ? c : -c;
	}) : body;
	return (
		<table className="data">
			<thead><tr>{head.map((h, i) => <th key={i} onClick={() => setSort({ col: i, up: sort?.col === i ? !sort.up : true })}>{h}</th>)}</tr></thead>
			<tbody>{rows.slice(0, 2000).map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
		</table>
	);
}

// ---- Figures --------------------------------------------------------------------------------

export function Figures({ setup, slug, files, journal, onShowInChat }: {
	setup: string; slug: string; files: Listed[]; journal: JournalEntry[]; onShowInChat: ShowInChat;
}) {
	const figures = figuresOf(files);
	const groups = groupByPhase(figures, journal);
	const order = groups.flatMap((g) => g.figures);
	const [big, setBig] = useState<number | null>(null);
	const show = (f: Figure) => onShowInChat((el) => el.dataset.plot === f.path);

	useEffect(() => {
		if (big === null) return;
		const key = (e: KeyboardEvent) => {
			if (e.key === "ArrowRight") setBig((i) => (i === null ? i : Math.min(order.length - 1, i + 1)));
			else if (e.key === "ArrowLeft") setBig((i) => (i === null ? i : Math.max(0, i - 1)));
			else if (e.key === "Escape") setBig(null);
		};
		window.addEventListener("keydown", key);
		return () => window.removeEventListener("keydown", key);
	}, [big, order.length]);

	const tooLarge = tooLargeFigures(files);
	const tooLargeLine = tooLarge.length > 0 &&
		<p className="muted small">Too large to show: {tooLarge.map((f) => f.name).join(", ")}</p>;
	if (!figures.length) return <>{tooLargeLine}<p className="muted small">No figures yet: the agent saves them in plots/.</p></>;
	const shown = big !== null ? order[big] : null;
	return (
		<>
			{tooLargeLine}
			{groups.map((g) => (
				<div key={g.phase}>
					<h4 className="clip" title={g.phase}>{g.phase}</h4>
					<div className="thumbs">
						{g.figures.map((f) => (
							<button key={f.path} className="thumb" title={`${f.name}, ${when(f.modified)}`} onClick={() => setBig(order.indexOf(f))}>
								<img className="frame" src={`${fileUrl(setup, slug, f.path)}&v=${f.modified}`} alt={f.name} loading="lazy" />
							</button>
						))}
					</div>
				</div>
			))}
			{shown && (
				<div className="lightbox" onClick={() => setBig(null)}>
					<div className="lightbox-inner" onClick={(e) => e.stopPropagation()}>
						<div className="row">
							<span className="mono small">{shown.name}</span>
							<span className="muted small">{when(shown.modified)}, {big! + 1} of {order.length}; the arrow keys go to the next</span>
							<span className="grow" />
							<button onClick={() => { setBig(null); show(shown); }}>Show in chat</button>
							<button onClick={() => setBig(null)}>Close</button>
						</div>
						<img className="frame" src={`${fileUrl(setup, slug, shown.path)}&v=${shown.modified}`} alt={shown.name} />
					</div>
				</div>
			)}
		</>
	);
}

// ---- Runs -----------------------------------------------------------------------------------

interface Injection {
	method_id: string | null;
	row_key: number | null;
	run_id: string | null;
	injection_time: string | null;
}

interface Run {
	tag: string;
	plan: string | null;
	uid: string | null;
	written: string | null;
	error: string | null;
	injections: Injection[] | null;
	raw_rows_missing: string | null;
}

export function Runs({ setup, slug }: { setup: string; slug: string }) {
	const st = useLive();
	const plan = st.state[setup]?.files?.plan;
	const [runs, setRuns] = useState<Run[] | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [picked, setPicked] = useState<{ uid: string; row: number | null; label: string } | null>(null);

	// read again when the plan moves on: a new injection, a run that ended
	useEffect(() => {
		get(`${campaignApi(setup, slug)}/runs`).then((r) => { setRuns(r.runs); setError(null); }).catch((e) => setError(e.message));
	}, [setup, slug, plan?.iteration, plan?.running, plan?.finished]);

	if (error) return <div className="error small">{error}</div>;
	if (!runs) return <p className="muted small">Loading...</p>;
	if (!runs.length) return <p className="muted small">No runs in this campaign yet.</p>;
	return (
		<>
			{newestRunsFirst(runs).map((r) => (
				<details key={r.tag} open={runs.length === 1}>
					<summary>
						<strong>{r.plan ?? "a plan"}</strong>, {r.tag}, {r.injections?.length ?? 0} injection{r.injections?.length === 1 ? "" : "s"}
						{r.written ? `, ${new Date(r.written).toLocaleString()}` : ""}
						{r.error && <span className="error">, ended with an error</span>}
					</summary>
					{r.error && <p className="error small">{r.error}</p>}
					{r.raw_rows_missing && <p className="muted small">Raw rows missing: {r.raw_rows_missing}</p>}
					<ol className="injections">
						{newestInjectionsFirst(r.injections ?? []).map(({ injection: inj, n }) => {
							const label = `${r.tag}, injection ${n}`;
							return (
								<li key={n} value={n}>
									<button className="link" disabled={!r.uid} onClick={() => setPicked({ uid: r.uid!, row: inj.row_key, label })}>
										{inj.method_id ?? "no method"}{inj.injection_time ? `, ${clock(inj.injection_time)}` : ""}
									</button>
								</li>
							);
						})}
					</ol>
				</details>
			))}
			{picked && <InjectionTrace setup={setup} uid={picked.uid} row={picked.row} label={picked.label} />}
		</>
	);
}

export function InjectionTrace({ setup, uid, row, label }: { setup: string; uid: string; row: number | null; label: string }) {
	const [chrom, setChrom] = useState<any>(undefined);
	const [error, setError] = useState<string | null>(null);
	useEffect(() => {
		setChrom(undefined);
		setError(null);
		let gone = false;             // another injection is picked by the time this one is read
		get(`${setupApi(setup)}/chromatogram`, { run: uid, row: row ?? undefined })
			.then((r) => { if (!gone) setChrom(r.chromatogram); }).catch((e) => { if (!gone) setError(e.message); });
		return () => { gone = true; };
	}, [setup, uid, row]);
	return (
		<div className="trace">
			<h4>{label}</h4>
			{error && <p className="error small">{error}</p>}
			{chrom === undefined && !error && <p className="muted small">Reading from Tiled...</p>}
			{chrom === null && <p className="muted small">Not in Tiled (yet).</p>}
			{chrom && (
				<>
					<p className="muted small">{chrom.method ?? ""}{chrom.injected ? `, injected ${new Date(chrom.injected).toLocaleString()}` : ""}. Drag to zoom, double-click to reset.</p>
					<Chromatogram traces={chrom.traces} units={chrom.units ?? {}} />
				</>
			)}
		</div>
	);
}

// ---- Subagents: the analysts and reviewers -------------------------------------------------------------------------------

interface Subagent {
	kind: string;
	file: string;
	name: string;
	modified: number;
	size: number;
	task: string | null;
	ended: string;
}

/** Every analyst and reviewer the agent started in this campaign, newest first. */
export function Subagents({ setup, slug, onShowInChat }: { setup: string; slug: string; onShowInChat: ShowInChat }) {
	const [list, setList] = useState<Subagent[] | null>(null);
	const [opened, setOpened] = useState<Subagent | null>(null);
	const [error, setError] = useState<string | null>(null);

	useEffect(() => {
		const load = () => get(`${campaignApi(setup, slug)}/analysts`).then((r) => { setList(r.analysts); setError(null); })
			.catch((e) => setError(e.message));
		void load();
		// their sessions grow while they work: read again when a tool call ends
		return store.listen((name, m) => {
			if (name === setup && m.type === "event" && (m.event.type === "tool_execution_end" || m.event.type === "agent_settled")) void load();
		});
	}, [setup, slug]);

	if (error) return <div className="error small">{error}</div>;
	if (!list) return <p className="muted small">Loading...</p>;
	if (opened) {
		return (
			<>
				<div className="row">
					<button className="link small" onClick={() => setOpened(null)}>All subagents</button>
					<span className="grow" />
					<button className="small" onClick={() => onShowInChat((el) => sameTask(opened.task, el.dataset.task))}>Show in chat</button>
				</div>
				<h4>{opened.kind === "reviewers" ? "Reviewer" : "Analyst"}: {opened.task ?? opened.name}</h4>
				<p className="muted small">{when(opened.modified)}, {opened.ended}</p>
				<Session setup={setup} slug={slug} file={opened.file} />
			</>
		);
	}
	if (!list.length) return <p className="muted small">No subagents in this campaign yet: no analyst or reviewer has run.</p>;
	return (
		<ul className="doclist">
			{list.map((a) => (
				<li key={a.file}>
					<button className="link" onClick={() => setOpened(a)}>{a.task ?? a.name}</button>
					<div className="muted small">
						{a.kind === "reviewers" ? "reviewer" : "analyst"}, {when(a.modified)},{" "}
						<span className={a.ended.startsWith("failed") ? "error" : ""}>{a.ended}</span>
					</div>
				</li>
			))}
		</ul>
	);
}

/** A subagent's whole session, read only, drawn as the chat draws its rows. */
export function Session({ setup, slug, file }: { setup: string; slug: string; file: string }) {
	const [entries, setEntries] = useState<Entry[] | null>(null);
	const [error, setError] = useState<string | null>(null);
	useEffect(() => {
		const [kind, name] = file.split("/");
		get(`${campaignApi(setup, slug)}/analysts/${encodeURIComponent(kind)}/${encodeURIComponent(name)}`)
			.then((r) => (r.refused ? setError(r.refused) : setEntries(r.entries))).catch((e) => setError(e.message));
	}, [setup, slug, file]);
	if (error) return <p className="muted">{error}</p>;
	if (!entries) return <p className="muted small">Loading...</p>;
	const rows = buildRows(entries, null, new Map());
	return (
		<div className="session">
			{rows.map((r) => <RowView key={r.key} row={r} setup={setup} slug={slug} open={null}
				target={null} readOnly onOpenFile={() => {}} onExplain={() => {}} />)}
		</div>
	);
}

// ---- Journal --------------------------------------------------------------------------------

const KINDS = ["all", "DECISION", "PHASE", "ANSWER", "MODEL", "NOTE", "other"];

export function Journal({ entries }: { entries: JournalEntry[] }) {
	const [author, setAuthor] = useState("all");
	const [kind, setKind] = useState("all");
	const shown = filterJournal(entries, author, kind);
	return (
		<>
			<div className="row small">
				<label>Author <select value={author} onChange={(e) => setAuthor(e.target.value)}>
					<option value="all">everyone</option>
					<option value="agent">the agent</option>
					<option value="human">people</option>
				</select></label>
				<label>Kind <select value={kind} onChange={(e) => setKind(e.target.value)}>
					{KINDS.map((k) => <option key={k} value={k}>{k === "all" ? "every kind" : k.toLowerCase()}</option>)}
				</select></label>
			</div>
			{entries.length >= 200 && <p className="muted small">The last 200 lines; the export has all of them.</p>}
			{!shown.length ? <p className="muted small">Nothing here.</p> : (
				<ul className="timeline">
					{shown.map((e) => (
						<li key={e.seq} className={journalKind(e) === "DECISION" ? "decision" : ""}>
							<div className="muted small">
								{new Date(e.ts).toLocaleString()}, {e.author === "human" ? (e.by ?? "a person") : "the agent"}, {journalKind(e).toLowerCase()}
							</div>
							<div>{e.text}</div>
						</li>
					))}
				</ul>
			)}
		</>
	);
}

// ---- Export ---------------------------------------------------------------------------------

/**
 * The campaign in one zip (gc_agent_web/exports.py): prepared on the
 * server, asked about every 2 s while it is and the tab is open, then
 * downloaded; the last zip stays offered while the next is made.
 */
export function Export({ setup, slug }: { setup: string; slug: string }) {
	const st = useLive();
	const active = st.state[setup]?.files?.active?.campaign === slug;
	const url = `${campaignApi(setup, slug)}/export`;
	const [state, setState] = useState<ExportState | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [asking, setAsking] = useState(false);
	const view = state && exportView(state, slug, active, new Date());

	const read = () => get(url).then((s) => { setState(s); setError(null); }).catch((e) => setError(e.message));
	useEffect(() => { setState(null); read(); }, [url]);
	useEffect(() => {
		if (!view?.poll) return;
		const timer = setTimeout(read, 2000);
		return () => clearTimeout(timer);
	}, [state]);

	const start = (large: boolean) => {
		setAsking(true);
		post(url, { large }).then((s) => { setState(s); setError(null); }).catch((e) => setError(e.message)).finally(() => setAsking(false));
	};

	return (
		<>
			{error && <div className="error small">{error}</div>}
			{!view && !error && <p className="muted small">Loading...</p>}
			{view && (
				<>
					{view.lines.map((line) => <p key={line} className={state?.state === "refused" ? "error small" : "small"}>{line}</p>)}
					{view.biggest.length > 0 && <ul className="small">{view.biggest.map((b) => <li key={b}>{b}</li>)}</ul>}
					{view.download && <p><a href={`${url}/zip`} download>{view.download}</a></p>}
					{view.action && <button disabled={asking} onClick={() => start(view.action!.large)}>{view.action.label}</button>}
				</>
			)}
		</>
	);
}
