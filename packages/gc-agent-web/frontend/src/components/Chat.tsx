/**
 * One chat of a campaign: its history from the session
 * file, the latest part first and earlier parts as you scroll; live, the
 * bridge's events. Steps folded, subagents shown (never folded into the
 * steps), file chips, figures, questions as cards, the journal's decisions
 * and phases among the rows, thinking folded,
 * compaction summaries, "the agent restarted here".
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { campaignApi, fileUrl, get } from "../api.ts";
import { type Listed, useModels } from "../campaignData.ts";
import {
	addMessage, autoCompaction, buildRows, compactionLine, filterRows, FOLDED, journalRow, lastAgentKey, latestPage, Live, mergeJournal, messageTime, plotRows, prepend,
	subagentsLine, workersOf, type Entry, type Filter, type Row, type Step, type View,
} from "../logic/chat.ts";
import { modelName } from "../logic/models.ts";
import { clock, openQuestions } from "../logic/run.ts";
import { store, useLive } from "../store.ts";
import { Markdown } from "./Markdown.tsx";
import { Question } from "./Question.tsx";

interface Props {
	setup: string;
	slug: string;
	file: string | null;          // the session file's name in the campaign's sessions folder
	live: boolean;                // the chat pi runs now: live events join it
	filter: Filter;
	view?: View;                  // how thinking and steps fold
	onOpenFile: (path: string) => void;
	onExplain: () => void;
	jump: number;                 // changes when "jump to latest" is pressed
	first?: boolean;              // the campaign has no chat yet: this is its first
	files: Listed[];              // the campaign folder's listing: its images are thumbnails among the rows
}

const PAGE = 200;

export function Chat({ setup, slug, file, live, filter, view = FOLDED, onOpenFile, onExplain, jump, files, first = false }: Props) {
	const st = useLive();
	const s = st.state[setup];
	const models = useModels();
	const [entries, setEntries] = useState<Entry[]>([]);
	const [start, setStart] = useState(0);
	const [error, setError] = useState<string | null>(null);
	const liveRef = useRef(new Live());
	const box = useRef<HTMLDivElement>(null);
	const atBottom = useRef(true);
	const keepFrom = useRef<number | null>(null);
	const startedFor = useRef<unknown>(null);     // why the compaction under way began (compaction_start's reason)
	const target = location.hash.startsWith("#q-") ? decodeURIComponent(location.hash.slice(3)) : null;

	const shownFile = useRef(file);               // a reply for a chat left meanwhile is dropped
	shownFile.current = file;

	const load = useCallback(async () => {
		if (!file) {
			setEntries([]);
			return;
		}
		try {
			const page = await get(`${campaignApi(setup, slug)}/chats/${encodeURIComponent(file)}/entries`, { limit: PAGE });
			if (shownFile.current !== file) return;
			setEntries((now) => latestPage(page.entries, now));
			setStart(page.start);
			setError(null);
		} catch (e: any) {
			if (shownFile.current !== file) return;
			// a new chat has no file yet: nothing to show
			if (e.status === 422 && /not found/.test(e.message)) setEntries((now) => now);
			else setError(e.message);
		}
	}, [setup, slug, file]);

	useEffect(() => {
		setEntries([]);
		setStart(0);
		liveRef.current.reset();
		if (live && s) liveRef.current.fromTurn(s.turn, s.tools);
		void load();
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [load, live]);

	useEffect(() => {
		if (!live) return;
		return store.listen((name, m) => {
			if (name !== setup) return;
			const l = liveRef.current;
			if (m.type === "bridge_snapshot") {
				l.fromTurn(m.turn, m.tools);
				void load();              // what was missed while away
			} else if (m.type === "event") {
				const e = m.event;
				if (e.type === "compaction_start") {
					startedFor.current = e.reason;
				} else if (e.type === "compaction_end" && e.result) {
					const auto = autoCompaction(e.reason ?? startedFor.current);
					setEntries((now) => [...now, { type: "compaction", summary: e.result.summary, tokensBefore: e.result.tokensBefore, auto }]);
				} else if (e.type === "bridge_state" && e.state === "restarting") {
					setEntries((now) => [...now, { type: "divider", summary: "the agent restarted here" }]);
				}
				l.apply(e, (msg) => setEntries((now) => addMessage(now, msg)));
			}
		});
	}, [setup, live, load]);

	async function earlier() {
		if (!file || start <= 0) return;
		let page: any;
		try {
			page = await get(`${campaignApi(setup, slug)}/chats/${encodeURIComponent(file)}/entries`,
				{ limit: PAGE, before: start });
		} catch (e: any) {
			if (shownFile.current === file) setError(e.message);
			return;
		}
		if (shownFile.current !== file) return;
		keepFrom.current = box.current ? box.current.scrollHeight - box.current.scrollTop : null;
		setEntries((now) => prepend(page.entries, now));
		setStart(page.start);
	}

	const campaignDir = `/scratch/campaigns/${slug}`;
	const rows = (() => {
		const l = liveRef.current;
		const built = buildRows(entries, live ? l.streaming : null, live ? l.running : new Map(), campaignDir);
		const stamped = entries.filter((e) => e.message?.timestamp);
		const first = stamped[0]?.message?.timestamp ?? 0;
		const last = stamped.length ? stamped[stamped.length - 1].message!.timestamp! : first;
		const journal = (live && s?.files?.journal ? s.files.journal : [])
			.map((e) => journalRow(e, (id) => modelName(models, id))).filter((r): r is Row => !!r && (!("ts" in r) || (r.ts ?? 0) >= first));
		const plots = file ? plotRows(files, first, live ? null : last) : [];
		const ts = (r: Row) => ("ts" in r && typeof r.ts === "number" ? r.ts : 0);
		const shown = filterRows(mergeJournal(built, [...journal, ...plots].sort((a, b) => ts(a) - ts(b))), filter);
		return shown;
	})();
	const lastAgent = lastAgentKey(rows);

	useLayoutEffect(() => {
		const el = box.current;
		if (!el) return;
		if (keepFrom.current !== null) {
			el.scrollTop = el.scrollHeight - keepFrom.current;
			keepFrom.current = null;
		} else if (atBottom.current && !target) {
			el.scrollTop = el.scrollHeight;
		}
	});

	useEffect(() => {
		if (box.current) box.current.scrollTop = box.current.scrollHeight;
		atBottom.current = true;
	}, [jump]);

	const questions = live && s ? openQuestions(s.dialogs) : [];
	const openFor = (toolCallId: string) => {
		const q = questions.find((x) => x.toolCallId === toolCallId);
		return q ? { dialogId: q.dialogId, deadline: q.deadline } : null;
	};

	return (
		<div className="rows" ref={box} onScroll={(e) => {
			const el = e.currentTarget;
			atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
			if (el.scrollTop < 30 && start > 0) void earlier();
		}}>
			{start > 0 && <button className="link small" onClick={earlier}>Earlier parts of this chat</button>}
			{error && <div className="error">{error}</div>}
			{!file && !rows.length && (first
				? <p className="muted">A new campaign. Write the problem in your words, in as much detail as you like; the agent asks for
					what is missing and writes spec.md as you talk. Drop files (a mixture table, a vendor sheet) on the message box.</p>
				: <p className="muted">A fresh start: the agent knows the campaign from the journal and its folder, not from the earlier chats.</p>)}
			{rows.map((r) => <RowView key={r.key} row={r} setup={setup} slug={slug} view={view} stamped={r.key === lastAgent}
				open={r.kind === "question" ? openFor(r.toolCallId) : null} target={target} readOnly={!live}
				onOpenFile={onOpenFile} onExplain={onExplain} />)}
			{live && s?.queued.map((text, i) => (
				<div key={`q${i}`} className="msg user queued" title={QUEUED}>
					<div className="who">You, waiting: the agent reads it when its current tool calls are done</div>{text}</div>
			))}
			{live && s?.compacting && <div className="divider compacting"><span>compacting<span className="loading-dots" /></span></div>}
		</div>
	);
}

/** A message sent while the agent works, not read by it yet (a steer): greyed, as in Claude Code. */
const QUEUED = "Sent while the agent works: it reaches the agent when its current tool calls are done. The stop button takes it back into the box.";

/** One row of a chat (also an analyst's session in the side panel). */
export function RowView({ row, setup, slug, view = FOLDED, stamped = false, open, target, readOnly, onOpenFile, onExplain }: {
	row: Row; setup: string; slug: string; view?: View; stamped?: boolean; open: { dialogId: string; deadline: number | null } | null;
	target: string | null; readOnly: boolean; onOpenFile: (p: string) => void; onExplain: () => void;
}) {
	switch (row.kind) {
		case "user":
			return <div className="msg user"><div className="who">You{row.ts ? `, ${clock(new Date(row.ts).toISOString())}` : ""}</div>{row.text}</div>;
		case "assistant":
			return (
				<div className="msg">
					{view.thinking !== "hidden" && row.thinking.map((t, i) => (
						<Thinking key={i} text={t} open={view.thinking === "open"} />
					))}
					{row.text && <Markdown text={row.text} from="" open={onOpenFile} />}
					{row.streaming && <span className="muted small">writing...</span>}
					{row.error && <div className="alertline">{row.error}</div>}
					{stamped && row.ts && <div className="who" title={new Date(row.ts).toLocaleString()}>Agent, {messageTime(row.ts)}</div>}
				</div>
			);
		case "steps":
			return (
				<details className="steps" open={view.steps === "open"}>
					<summary>{stepsSummary(row.steps)}</summary>
					<StepList steps={row.steps} />
				</details>
			);
		case "subagents":
			return <Subagents step={row.step} />;
		case "question":
			// an open question is answered in its card, in the message box's place
			if (open && !readOnly) return <div className="question asked-below">The agent asks: {row.args?.header ?? "a question"}. Answer it below.</div>;
			return <Question setup={setup} toolCallId={row.toolCallId} args={row.args} open={row.done ? null : open}
				result={row.result} target={target === row.toolCallId} readOnly={readOnly} onExplain={onExplain} />;
		case "figure":
			return <div className="figure"><img src={`data:${safeMime(row.mimeType)};base64,${row.data}`} alt="a figure the agent looked at" /></div>;
		case "chip":
			return <button className="chip" onClick={() => onOpenFile(row.path)}>{row.action} {row.path}</button>;
		case "plot":
			return (
				<button className="plot-thumb" data-plot={row.path} title={`saved ${row.path}: open it in the panel`} onClick={() => onOpenFile(row.path)}>
					<img className="frame" src={fileUrl(setup, slug, row.path)} alt={row.path} loading="lazy" />
					<span className="muted small">saved {row.path}</span>
				</button>
			);
		case "compaction":
			return (
				<details className="compaction">
					<summary className="divider"><span className="caret" />{compactionLine(row)}</summary>
					<Markdown text={row.summary} />
				</details>
			);
		case "divider":
			return <div className="divider"><span className="clip" title={row.text}>{row.text}</span></div>;
		case "journal":
			return (
				<div className={row.label === "DECISION" ? "decision" : "msg small"}>
					<strong>{row.label === "NOTE" ? "Note" : row.label === "ANSWER" ? "Answer" : "Decision"}</strong>
					{row.by ? ` (${row.by})` : ""}: {row.text}
				</div>
			);
	}
	return null;
}

/** One thinking block, folded unless opened; its text is drawn only while open (a long one is slow to draw). */
function Thinking({ text, open }: { text: string; open: boolean }) {
	const [shown, setShown] = useState(open);
	useEffect(() => setShown(open), [open]);
	return (
		<details className="thinking" open={shown} onToggle={(e) => setShown(e.currentTarget.open)}>
			<summary>thinking</summary>
			{shown && <Markdown text={text} />}
		</details>
	);
}

function StepList({ steps }: { steps: Step[] }) {
	return (
		<>
			{steps.map((s) => (
				<div key={s.toolCallId} className={`step${s.isError ? " failed" : ""}`}>
					<div className="mono small">{s.name}: {argLine(s.args)}</div>
					{s.result !== undefined && <pre>{s.result.length > 20000 ? s.result.slice(0, 20000) + "\n[cut]" : s.result}</pre>}
					{!s.done && <span className="muted small">running</span>}
				</div>
			))}
		</>
	);
}

/**
 * Analysts or reviewers the agent started: always in view, marked while they
 * work, each one's task and state; their results fold under them.
 */
function Subagents({ step }: { step: Step }) {
	const workers = workersOf(step);
	const working = !step.done;
	return (
		<div className={`subagents${working ? " working" : ""}${step.isError ? " failed" : ""}`}>
			<div className="head">{subagentsLine(step)}{working && <span className="loading-dots" />}</div>
			{workers.map((w, i) => (
				<div key={i} className={`worker ${w.state ?? ""}`} data-task={w.task ?? ""}>
					<span className="state">{w.state ?? "?"}</span>
					<span className="task" title={w.task}>{w.task}</span>
					{w.summary && <span className="muted">{w.summary}</span>}
					{w.error && <span className="alertline">{w.error}</span>}
				</div>
			))}
			{step.done && step.result !== undefined && (
				<details className="steps">
					<summary>{step.isError ? "the error" : "their results"}</summary>
					<pre>{step.result.length > 20000 ? step.result.slice(0, 20000) + "\n[cut]" : step.result}</pre>
				</details>
			)}
		</div>
	);
}

function stepsSummary(steps: { done: boolean; isError?: boolean }[]): string {
	const failed = steps.filter((s) => s.isError).length;
	const running = steps.filter((s) => !s.done).length;
	const parts = [`${steps.length} step${steps.length === 1 ? "" : "s"}`];
	if (running) parts.push(`${running} running`);
	if (failed) parts.push(`${failed} failed`);
	return parts.join(", ");
}

function argLine(args: any): string {
	if (!args) return "";
	if (typeof args.command === "string") return args.command;
	if (typeof args.path === "string") return args.path;
	const text = JSON.stringify(args);
	return text.length > 200 ? text.slice(0, 200) + "..." : text;
}

function safeMime(m: string): string {
	return m === "image/png" || m === "image/jpeg" || m === "image/gif" || m === "image/webp" ? m : "application/octet-stream";
}
