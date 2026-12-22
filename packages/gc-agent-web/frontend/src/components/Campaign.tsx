/**
 * A campaign's page: its chat and the side panel.
 * The active campaign's current chat is live; an earlier chat,
 * or another campaign, opens read only ("Resume this chat", "Make this the
 * active campaign").
 */
import { type CSSProperties, type PointerEvent as ReactPointerEvent, useEffect, useRef, useState } from "react";
import { campaignApi, get, post, setupApi } from "../api.ts";
import { type ChatListed, useCampaignFiles, useChats, useJournal, useModels } from "../campaignData.ts";
import { type Filter } from "../logic/chat.ts";
import { chatTitle } from "../logic/chats.ts";
import { chatDown, chatDownLine, modelName } from "../logic/models.ts";
import { clock, contextLine, openQuestions, runCard } from "../logic/run.ts";
import { go, href, useQuery } from "../router.ts";
import { store, useLive } from "../store.ts";
import { Chat } from "./Chat.tsx";
import { Composer } from "./Composer.tsx";
import { RenameIcon } from "./Icons.tsx";
import { Menu } from "./Menu.tsx";
import { ModelPicker } from "./ModelPicker.tsx";
import { Question } from "./Question.tsx";
import { RunProgress } from "./RunProgress.tsx";
import { SidePanel } from "./SidePanel.tsx";

export function Campaign({ setup, slug }: { setup: string; slug: string }) {
	const st = useLive();
	const s = st.state[setup];
	const [record, setRecord] = useState<any>(null);
	const chats = useChats(setup, slug);
	const [filter, setFilter] = useState<Filter>("everything");
	const [showThinking, setShowThinking] = useState(false);     // ticked: every thinking block open
	const [openPath, setOpenPath] = useState<string | null>(null);
	const [jump, setJump] = useState(0);
	const [error, setError] = useState<string | null>(null);
	const box = useRef<HTMLTextAreaElement>(null);
	const chatParam = useQuery("chat");
	const [asked, setAsked] = useState(0);
	const [namingChat, setNamingChat] = useState(false);
	const piState = useAsked(setup, "state", asked);
	const models = useModels();
	const { files, error: filesError } = useCampaignFiles(setup, slug);
	const journal = useJournal(setup, slug);

	const active = s?.files?.active?.campaign === slug;
	const live = active && s?.bridge.campaign === slug;
	const current = s?.session?.sessionFile ? s.session.sessionFile.split("/").pop()! : null;
	// "+ New chat" opens an empty chat on the page only (?chat=new): nothing is
	// made until its first message, which starts it; leaving it makes nothing
	const draft = live && chatParam === NEW_CHAT;
	const viewing = draft ? null : chatParam ?? (live ? current : chats[0]?.file ?? null);
	const isLiveChat = live && viewing === current;
	const shownChat: ChatListed | undefined = chats.find((c) => c.file === viewing);

	useEffect(() => {
		get(`${setupApi(setup)}/campaigns`).then((r) => setRecord(r.campaigns.find((c: any) => c.slug === slug) ?? null))
			.catch((e) => setError(e.message));
	}, [setup, slug]);

	const openQuestion = (s?.dialogs ?? []).length > 0;
	async function act(fn: () => Promise<unknown>) {
		setError(null);
		try {
			await fn();
		} catch (e: any) {
			setError(e.message);
		}
	}

	/** The new chat's first message: false when the operator backs out of ending a question. */
	function startingNewChat(): { end_open_questions: boolean } | false {
		if (openQuestion && warnedFor !== `${setup}/${slug}` && !confirm(NEW_CHAT_ENDS)) return false;
		return { end_open_questions: openQuestion };
	}

	async function resume(file: string) {
		if (openQuestion && !confirm("This chat has an open question; switching ends it. Go on?")) return;
		await act(() => post(`${setupApi(setup)}/chats/resume`, { file, end_open_questions: openQuestion }));
		go(href({ page: "campaign", setup, slug }));
	}

	/** "Show in chat": the first row that matches, its folds opened, scrolled to and marked. */
	function showInChat(match: (el: HTMLElement) => boolean) {
		const el = Array.from(document.querySelectorAll<HTMLElement>(".chat .rows [data-plot], .chat .rows [data-task]")).find(match);
		if (!el) {
			setError("Not in the part of this chat that is loaded: scroll up for earlier parts, or open the chat it was in.");
			return;
		}
		setError(null);
		for (let p = el.parentElement; p; p = p.parentElement) if (p instanceof HTMLDetailsElement) p.open = true;
		el.scrollIntoView({ block: "center" });
		el.classList.remove("flash");
		void el.offsetWidth;          // restart the mark's animation
		el.classList.add("flash");
	}

	const card = live ? runCard(s?.files?.plan, Date.now()) : null;
	// only an outage of the backend this chat's model goes through
	const down = live ? chatDown(s?.files?.llm_down, models, piState?.model?.id) : null;
	const plan = s?.files?.plan;
	// idle, nothing asked: the agent ended its turn and waits for you
	const waiting = isLiveChat && s?.connected && s.bridge.state === "running" && !s.bridge.working && !openQuestion;
	// the oldest open question takes the message box's place; the next follows once it is answered
	const questions = isLiveChat && s ? openQuestions(s.dialogs) : [];
	const pinned = questions[0];
	const target = location.hash.startsWith("#q-") ? decodeURIComponent(location.hash.slice(3)) : null;
	// "None of these, I'll explain": the cursor into the box once it is back
	const [explained, setExplained] = useState(0);
	useEffect(() => {
		if (explained && !pinned) box.current?.focus();
	}, [explained, pinned]);

	const split = useSplit();
	return (
		<div className={`campaign${split.dragging ? " resizing" : ""}`} ref={split.box}
			style={split.width ? { "--panel-width": `${split.width}px` } as CSSProperties : undefined}>
			<div className="chat">
				<div className="chat-head">
					<div className="row">
						<Title setup={setup} slug={slug} record={record} onSaved={setRecord} />
						<span className="slug">{slug}</span>
					</div>
					<div className="row small">
						{namingChat && shownChat ? (
							<NameEdit initial={shownChat.name ?? ""} label="the chat's name" allowEmpty
								placeholder={`empty: "${chatTitle(shownChat.first_message)}"`}
								onSave={async (value) => {
									await post(`${campaignApi(setup, slug)}/chats/${encodeURIComponent(shownChat.file)}/name`, { name: value });
									store.chatsChanged();
								}}
								onDone={() => setNamingChat(false)} />
						) : (
							<>
								<span className="chat-name"><span className="muted">Chat:</span>{" "}
									{live && viewing === current && viewing ? <span className="state-running">● </span> : null}
									{draft || (viewing && !shownChat) ? "a new chat" : shownChat ? shownChat.name || chatTitle(shownChat.first_message) : "none yet"}</span>
								{shownChat && <button className="icon rename" onClick={() => setNamingChat(true)} title={RENAME_CHAT}
									aria-label={RENAME_CHAT}><RenameIcon /></button>}
							</>
						)}
					</div>
					{!active && (
						<div className="row small">
							<span className="muted">Read only: not the setup's active campaign.</span>
							<button onClick={() => act(() => post(`${campaignApi(setup, slug)}/activate`))}
								disabled={!!plan?.running || openQuestion || !!s?.bridge.working}
								title="only when no plan runs and the agent is quiet">Make this the active campaign</button>
						</div>
					)}
					{live && viewing && viewing !== current && (
						<div className="row small">
							<span className="muted">An earlier chat, read only.</span>
							<button onClick={() => resume(viewing)}>Resume this chat</button>
						</div>
					)}
					{error && <div className="error small">{error}</div>}
				</div>
				{card && (
					<div className="runcard">
						<div className="row">
							<strong>Run: {card.title}</strong>
							<span><RunProgress plan={plan} /></span>
							<span className="grow" />
							{card.stopRequested ? <span className="small muted">{card.stopRequested}</span> :
								<button onClick={() => act(() => post(`${setupApi(setup)}/stop-run`))}
									title="ends the plan before its next injection; the gas goes to its safe values as after any run">
									Stop before the next injection</button>}
						</div>
					</div>
				)}
				{down && (
					<div className="alertline" style={{ padding: "0 16px" }}>{chatDownLine(down, piState?.model?.id ? modelName(models, piState.model.id) : null, clock)}</div>
				)}
				<Chat setup={setup} slug={slug} file={viewing} live={isLiveChat} filter={filter}
					view={{ thinking: showThinking ? "open" : "folded", steps: "folded" }}
					onOpenFile={setOpenPath} onExplain={() => box.current?.focus()} jump={jump} files={files}
					first={chats.length === 0} />
				{waiting && (
					<div className="row small" style={{ padding: "4px 16px" }}>
						<span className="muted">The agent is waiting.</span>
						<button onClick={() => act(() => post(`${setupApi(setup)}/message`, { text: "continue" }))}>Continue</button>
					</div>
				)}
				{draft && (
					<div className="row small" style={{ padding: "4px 16px" }}>
						<span className="muted">A new chat, made with its first message; until then the agent's chat goes on.</span>
					</div>
				)}
				{(isLiveChat || draft) && <Composer key={draft ? "new" : "live"} setup={setup} slug={slug} working={!!s?.bridge.working}
					connected={!!s?.connected} box={box}
					asking={pinned && !draft ? (
						<>
							<Question key={pinned.toolCallId} setup={setup} toolCallId={pinned.toolCallId} args={pinned.args}
								open={pinned} target={target === pinned.toolCallId}
								onExplain={() => setExplained((n) => n + 1)} />
							{questions.length > 1 && <div className="muted small">{questions.length - 1} more
								question{questions.length > 2 ? "s" : ""} after this one</div>}
						</>
					) : null}
					newChat={draft ? {
						start: startingNewChat,
						started: () => { warnedFor = null; go(href({ page: "campaign", setup, slug })); },
					} : undefined}
					models={models}
					onCommand={async (c) => {
						if (c.kind === "new") openNewChat(setup, slug, openQuestion);
						else if (c.kind === "compact") await post(`${setupApi(setup)}/compact`, { instructions: c.instructions });
						else {
							await post(`${setupApi(setup)}/model`, { model: c.model, ...(c.level ? { thinking: c.level } : {}) });
							setAsked((n) => n + 1);
						}
					}}
					picker={models && piState?.model?.id ? (
						<ModelPicker up models={models} model={piState.model.id} level={piState.thinkingLevel ?? null}
							disabled={s?.bridge.working ? "the agent is working: the model can change when its turn is done" : null}
							note="From the next turn on, for this chat and its new chats; the switch goes into the journal."
							onPick={(model, level) => act(async () => {
								await post(`${setupApi(setup)}/model`, { model, ...(level ? { thinking: level } : {}) });
								setAsked((n) => n + 1);
							})} />
					) : null} />}
				{/* under the box, small: the context line, and its tools behind "⋯" */}
				{isLiveChat && <StatusLine setup={setup} filter={filter} setFilter={setFilter} showThinking={showThinking}
					setShowThinking={setShowThinking} onJump={() => setJump((n) => n + 1)} again={asked} />}
				{!isLiveChat && (
					<div className="status row">
						<FilterSelect filter={filter} setFilter={setFilter} />
						<button className="link" onClick={() => setJump((n) => n + 1)}>Jump to latest</button>
					</div>
				)}
			</div>
			<div className={`splitter${split.dragging ? " dragging" : ""}`} role="separator" aria-orientation="vertical"
				title={SPLIT} aria-label={SPLIT} onPointerDown={split.start} onDoubleClick={split.reset} />
			<SidePanel setup={setup} slug={slug} files={files} filesError={filesError} journal={journal}
				openPath={openPath} onOpen={setOpenPath} onShowInChat={showInChat} />
		</div>
	);
}

const SPLIT = "Drag to make the chat or the side panel wider; double-click for the usual width";
const PANEL_MIN = 320;      // px: the side panel's tabs still fit
const CHAT_MIN = 360;       // px: the chat stays readable
const PANEL_KEY = "panelWidth";

/**
 * The side panel's width, dragged at the line between it and the chat (a
 * report or a chromatogram made bigger), kept in this browser. Null: the
 * usual width, 40% of the page.
 */
function useSplit() {
	const box = useRef<HTMLDivElement>(null);
	const [width, setWidth] = useState<number | null>(() => {
		try {
			const w = Number(localStorage.getItem(PANEL_KEY));
			return w >= PANEL_MIN ? w : null;
		} catch {
			return null;
		}
	});
	const [dragging, setDragging] = useState(false);

	function keep(w: number | null) {
		try {
			if (w === null) localStorage.removeItem(PANEL_KEY);
			else localStorage.setItem(PANEL_KEY, String(Math.round(w)));
		} catch {
			// the browser keeps nothing: the usual width next time
		}
	}

	function start(e: ReactPointerEvent<HTMLDivElement>) {
		const page = box.current?.getBoundingClientRect();
		if (!page || e.button !== 0) return;
		e.preventDefault();
		const handle = e.currentTarget;
		handle.setPointerCapture(e.pointerId);
		setDragging(true);
		let last = width;
		const move = (m: PointerEvent) => {
			last = Math.min(Math.max(page.right - m.clientX, PANEL_MIN), Math.max(page.width - CHAT_MIN, PANEL_MIN));
			setWidth(last);
		};
		const end = () => {
			handle.removeEventListener("pointermove", move);
			handle.removeEventListener("pointerup", end);
			handle.removeEventListener("pointercancel", end);
			setDragging(false);
			keep(last);
		};
		handle.addEventListener("pointermove", move);
		handle.addEventListener("pointerup", end);
		handle.addEventListener("pointercancel", end);
	}

	function reset() {
		setWidth(null);
		keep(null);
	}

	return { box, width, dragging, start, reset };
}

/** The chat not made yet, in the address (`?chat=new`): a session file's name ends in .jsonl. */
export const NEW_CHAT = "new";
const NEW_CHAT_ENDS = "This chat has an open question; a new chat ends it. Go on?";

/** The campaign ("setup/slug") whose open question was warned of at "+ New chat": its first message doesn't ask again. */
let warnedFor: string | null = null;

/**
 * "+ New chat" (the sidebar, or /new): the empty new chat, on the page only;
 * nothing is made until its first message. The warning comes now, and the
 * open question is ended only by that first message.
 */
export function openNewChat(setup: string, slug: string, openQuestion: boolean) {
	if (openQuestion && !confirm(NEW_CHAT_ENDS)) return;
	warnedFor = openQuestion ? `${setup}/${slug}` : null;
	go(`${href({ page: "campaign", setup, slug })}?chat=${NEW_CHAT}`);
}

/**
 * The campaign's name, which can change; its folder name (the slug, beside
 * it) can't. The pencil, or a click on the name, makes it a field.
 */
function Title({ setup, slug, record, onSaved }: { setup: string; slug: string; record: any; onSaved: (r: any) => void }) {
	const [editing, setEditing] = useState(false);
	if (editing) {
		return (
			<NameEdit initial={record?.title ?? ""} label="the campaign's name"
				onSave={async (value) => {
					const r = await post(`${campaignApi(setup, slug)}/title`, { title: value });
					onSaved(r.campaign);
					store.campaignsChanged();
				}}
				onDone={() => setEditing(false)} />
		);
	}
	return (
		<span className="row title">
			<strong onClick={() => setEditing(true)}>{record?.title ?? slug}</strong>
			<button className="icon rename" onClick={() => setEditing(true)} title={RENAME} aria-label={RENAME}><RenameIcon /></button>
		</span>
	);
}

/** A name as a field: Enter or Save saves, Esc or Cancel goes back; a refusal is shown. */
function NameEdit({ initial, label, allowEmpty = false, placeholder, onSave, onDone }: {
	initial: string; label: string; allowEmpty?: boolean; placeholder?: string;
	onSave: (value: string) => Promise<void>; onDone: () => void;
}) {
	const [value, setValue] = useState(initial);
	const [error, setError] = useState<string | null>(null);
	return (
		<form className="row" onSubmit={async (e) => {
			e.preventDefault();
			setError(null);
			try {
				await onSave(value);
				onDone();
			} catch (err: any) {
				setError(err.message);
			}
		}}>
			<input type="text" value={value} autoFocus onChange={(e) => setValue(e.target.value)} maxLength={120}
				placeholder={placeholder} onKeyDown={(e) => { if (e.key === "Escape") onDone(); }} aria-label={label} />
			<button type="submit" className="small" disabled={!allowEmpty && !value.trim()}>Save</button>
			<button type="button" className="link small" onClick={onDone}>Cancel</button>
			{error && <span className="error small">{error}</span>}
		</form>
	);
}

const RENAME_CHAT = "Rename this chat (empty: named by its first message)";
const RENAME = "Rename the campaign (its folder name stays)";

/** Which rows the chat shows, in the filter's words. */
const FILTERS: [Filter, string][] = [["everything", "Everything"], ["conversation", "Conversation"], ["decisions", "Decisions only"]];

function FilterSelect({ filter, setFilter }: { filter: Filter; setFilter: (f: Filter) => void }) {
	return (
		<select value={filter} onChange={(e) => setFilter(e.target.value as Filter)}>
			{FILTERS.map(([f, words]) => <option key={f} value={f}>{words}</option>)}
		</select>
	);
}

/**
 * Something pi says about the setup's chat (`stats`: get_session_stats,
 * `state`: get_state), asked again after each turn, compaction or switch,
 * and when `again` changes (after a change of model, which pi announces with
 * no event): no timer. The stats also after each of the agent's replies, as
 * pi's TUI updates its context line: a turn of many tool calls can run for
 * minutes (the operator, 2026-11-18: the context looked stuck).
 */
function useAsked(setup: string, what: "stats" | "state", again = 0): any {
	const [data, setData] = useState<any>(null);
	useEffect(() => {
		const load = () => get(`${setupApi(setup)}/${what}`).then(setData).catch(() => setData(null));
		void load();
		return store.listen((name, m) => {
			if (name !== setup) return;
			const t = m.type === "event" ? m.event.type : m.type;
			const replied = what === "stats" && t === "message_end" && m.event.message?.role === "assistant";
			if (replied || ["agent_settled", "compaction_end", "session_changed", "campaign_changed", "bridge_snapshot"].includes(t)) void load();
		});
	}, [setup, what, again]);
	return data;
}

/**
 * Under the message box: the context window, always; behind "⋯",
 * a small menu that opens above it, so they are not in the way: Compact now
 * (a field for what to keep; greyed while pi compacts), show thinking, which
 * rows to show, jump to latest.
 */
export function StatusLine({ setup, filter, setFilter, showThinking, setShowThinking, onJump, again = 0 }: {
	setup: string; filter: Filter; setFilter: (f: Filter) => void; showThinking: boolean;
	setShowThinking: (b: boolean) => void; onJump: () => void;
	again?: number;      // changes after a switch of model, so the window shown is the new model's
}) {
	const st = useLive();
	const busy = !!st.state[setup]?.compacting;
	const stats = useAsked(setup, "stats", again);
	const [compacting, setCompacting] = useState(false);     // the field for what to keep, open in the menu
	const [instructions, setInstructions] = useState("");
	const [error, setError] = useState<string | null>(null);

	return (
		<div className="status">
			<div className="row">
				<span>{contextLine(stats)}</span>
				<span className="grow" />
				<Menu up title={TOOLS} buttonClass="icon" button="⋯"
					onToggle={(open) => { if (!open) { setCompacting(false); setInstructions(""); setError(null); } }}>
					{(close) => (
						<div className="tools-menu">
							{compacting && !busy ? (
								<form onSubmit={async (e) => {
									e.preventDefault();
									setError(null);
									try {
										await post(`${setupApi(setup)}/compact`, { instructions });
										close();
									} catch (err: any) {
										setError(err.message);
									}
								}}>
									<input type="text" autoFocus placeholder="Optional: what to keep (e.g. the retention table)"
										value={instructions} onChange={(e) => setInstructions(e.target.value)} />
									<span className="row">
										<button type="submit" className="primary small">Compact</button>
										<button type="button" className="link small" onClick={() => setCompacting(false)}>Cancel</button>
									</span>
									{error && <span className="error small">{error}</span>}
								</form>
							) : (
								<button type="button" role="menuitem" disabled={busy} title={busy ? "pi is compacting the context now" : ""}
									onClick={() => setCompacting(true)}>{busy ? <>Compacting<span className="loading-dots" /></> : "Compact now..."}</button>
							)}
							<label className="menu-check" title="ticked: every block of the agent's thinking open; unticked: every one folded">
								<input type="checkbox" className="square" checked={showThinking}
									onChange={(e) => setShowThinking(e.target.checked)} /> show thinking</label>
							<hr />
							<div className="small muted menu-label">Show</div>
							{FILTERS.map(([f, words]) => (
								<button type="button" key={f} role="menuitemradio" aria-checked={filter === f}
									onClick={() => { setFilter(f); close(); }}>
									<span className="check" aria-hidden="true">{filter === f ? "✓" : ""}</span>{words}</button>
							))}
							<hr />
							<button type="button" role="menuitem" onClick={() => { onJump(); close(); }}>Jump to latest</button>
						</div>
					)}
				</Menu>
			</div>
		</div>
	);
}

const TOOLS = "The chat's tools: Compact now, show thinking, which rows to show, jump to latest";
