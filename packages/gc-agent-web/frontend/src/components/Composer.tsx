/**
 * The message box: Enter
 * sends (a steer while the agent works, which reaches it when its current
 * tool calls are done); Shift+Enter is a new line. Files dropped on it go to
 * the exchange folder the agent reads. `@` completes a file of the
 * campaign's folder. One round button at the box's end, as in Claude's web
 * app: an arrow sends; while the agent works and the box is empty it is a
 * square that stops the agent's turn (a running plan goes on); with text
 * typed it is the arrow again, which steers. A stop is as Esc in pi: the
 * steers not yet read are taken back into the box, and the button is greyed
 * ("stopping") from the click until pi says the turn is over.
 *
 * The journal button (a notebook; its words in its tooltip) turns the box into a journal entry, which looks different (a
 * strip above it, its own placeholder and button): Enter adds the text to
 * the campaign's journal under your name, and tells the agent too unless
 * "notify agent?" is unticked; then the box is for messages again; Esc goes
 * back without adding.
 *
 * In a new chat not made yet (`newChat`), the first message makes it: it is
 * sent with `new_chat`, once the agent's turn in the other chat is done.
 *
 * While the agent asks a question (`asking`), its card takes the box's place,
 * as the terminal chat's does: the agent can't read a message until it is
 * answered. The journal button stays under it (an entry still goes in); the
 * box, and what was typed in it, come back once the question is answered.
 */
import { type ReactNode, type RefObject, useEffect, useState } from "react";
import { type Command, parseCommand, suggestions } from "../logic/commands.ts";
import type { Models } from "../logic/models.ts";
import { campaignApi, get, post, postForm, setupApi } from "../api.ts";
import { JournalIcon, SendIcon, StopIcon } from "./Icons.tsx";

interface Upload {
	name: string;
	path: string;
}

interface Props {
	setup: string;
	slug: string;
	working: boolean;
	connected: boolean;
	box: RefObject<HTMLTextAreaElement | null>;
	picker?: ReactNode;       // the model picker, at the row's end
	models?: Models | null;   // for /model
	onCommand?: (c: Exclude<Command, { kind: "refused" }>) => Promise<void>;   // runs /new, /compact, /model
	newChat?: NewChat;        // the box is a new chat's, not made until its first message
	asking?: ReactNode;       // the open question's card, in the box's place
}

/** A new chat's first message: `start` says what to send with it (false: not sent), `started` when it is made. */
interface NewChat {
	start: () => { end_open_questions: boolean } | false;
	started: () => void;
}

/** The `@word` being typed at the cursor, or null. */
export function atWord(text: string, cursor: number): { start: number; word: string } | null {
	const before = text.slice(0, cursor);
	const m = /(^|\s)@([^\s@]*)$/.exec(before);
	return m ? { start: cursor - m[2].length - 1, word: m[2] } : null;
}

/** The stop button's words: its tooltip and its name for a screen reader. */
const STOP = "Stop the agent's turn; a running plan goes on";
const STOPPING = "Stopping the agent's turn";


/** The journal button's words: its tooltip and its name for a screen reader. */
const JOURNAL = "Journal: write an entry under your name, e.g. what you changed at the instrument";


/** One thing offered under the box as you type (a file after `@`, a command after `/`): the box's text if chosen. */
interface Offer {
	key: string;
	label: string;
	hint?: string;
	result: string;
}

export function Composer({ setup, slug, working, connected, box, picker, models, onCommand, newChat, asking }: Props) {
	const [text, setText] = useState("");
	const [uploads, setUploads] = useState<Upload[]>([]);
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const [journal, setJournal] = useState(false);     // the box holds a journal entry, not a message
	const [notify, setNotify] = useState(true);        // a journal entry also goes to the agent
	const [over, setOver] = useState(false);
	const [files, setFiles] = useState<string[] | null>(null);
	const [suggest, setSuggest] = useState<{ items: Offer[]; on: number } | null>(null);
	const [stopping, setStopping] = useState(false);   // stop clicked, the turn not over yet

	useEffect(() => { setFiles(null); }, [slug]);
	useEffect(() => { if (!working) setStopping(false); }, [working]);

	// the round button's words, as it sends: its tooltip and its name for a screen reader
	const sendWords = newChat
		? (working ? "The agent is working in the other chat: the new chat starts when its turn is done" : "Send: starts the new chat")
		: working ? "Send (steer): reaches the agent when its current tool calls are done" : "Send";

	async function send() {
		if (!text.trim() || busy) return;
		const command = onCommand ? parseCommand(text, models ?? null) : null;
		if (command?.kind === "refused") {
			setError(command.reason);
			return;
		}
		const starting = !command && newChat ? newChat.start() : null;
		if (starting === false) return;
		setBusy(true);
		setError(null);
		try {
			if (command) await onCommand!(command);
			else await post(`${setupApi(setup)}/message`, { text, uploads, ...(starting ? { new_chat: true, ...starting } : {}) });
			setText("");
			setUploads([]);
			if (starting) newChat!.started();
		} catch (e: any) {
			setError(e.message);
		} finally {
			setBusy(false);
		}
	}

	/** Stop the agent's turn; the steers it had not read yet come back into the box. */
	async function stop() {
		setStopping(true);
		setError(null);
		try {
			const r = await post(`${setupApi(setup)}/pause`);
			const queued: string[] = r.queued ?? [];
			if (r.queue_kept) setError(`Stopped, but the messages the agent had not read yet could not be taken back (${r.queue_kept}): it may go on with them. If it does, stop it again.`);
			if (queued.length) setText((now) => [...queued, now].filter((t) => t.trim()).join("\n\n"));
		} catch (e: any) {
			setError(e.message);
			setStopping(false);
		}
	}

	/** The entry into the journal under your name; the agent told too, unless "notify agent?" is unticked. */
	async function addToJournal() {
		if (!text.trim() || busy) return;
		setBusy(true);
		setError(null);
		try {
			await post(`${setupApi(setup)}/note`, { text, tell_agent: notify });
			setText("");
			setJournal(false);
		} catch (e: any) {
			setError(e.message);
		} finally {
			setBusy(false);
		}
	}

	function journalMode(on: boolean) {
		setJournal(on);
		setError(null);
		box.current?.focus();
	}

	async function upload(list: FileList) {
		const form = new FormData();
		Array.from(list).forEach((f) => form.append("files", f));
		setError(null);
		try {
			const r = await postForm(`${setupApi(setup)}/uploads`, form);
			setUploads((u) => [...u, ...r.uploads]);
		} catch (e: any) {
			setError(e.message);
		}
	}

	async function complete(value: string, cursor: number) {
		const commands = onCommand && !journal ? suggestions(value, models ?? null) : [];
		if (commands.length) {
			setSuggest({ items: commands.map((c) => ({ key: c.insert, label: c.label, hint: c.hint, result: c.insert })), on: 0 });
			return;
		}
		const at = atWord(value, cursor);
		if (!at) {
			setSuggest(null);
			return;
		}
		let list = files;
		if (!list) {
			try {
				const r = await get(`${campaignApi(setup, slug)}/files`);
				list = (r.files ?? []).filter((f: any) => f.kind !== "folder" && f.kind !== "link").map((f: any) => f.path);
			} catch {
				list = [];
			}
			setFiles(list);
		}
		const items = list!.filter((p) => p.toLowerCase().includes(at.word.toLowerCase())).slice(0, 12)
			.map((p) => ({ key: p, label: p, result: value.slice(0, at.start) + `/scratch/campaigns/${slug}/${p}` + value.slice(cursor) }));
		setSuggest(items.length ? { items, on: 0 } : null);
	}

	function choose(offer: Offer) {
		setText(offer.result);
		setSuggest(null);
		box.current?.focus();
		void complete(offer.result, offer.result.length);      // "/model " goes on to offer the models
	}

	if (asking && !journal) {
		return (
			<div className="composer asking">
				{asking}
				<div className="row small">
					<span className="muted">The message box is back once the question is answered.</span>
					<span className="grow" />
					<button className="icon" onClick={() => journalMode(true)} title={JOURNAL} aria-label={JOURNAL}><JournalIcon /></button>
				</div>
			</div>
		);
	}

	return (
		<div className={`composer${over ? " drop" : ""}${journal ? " journal" : ""}`}
			onDragOver={(e) => { e.preventDefault(); setOver(true); }}
			onDragLeave={() => setOver(false)}
			onDrop={(e) => { e.preventDefault(); setOver(false); if (e.dataTransfer.files.length) void upload(e.dataTransfer.files); }}>
			{suggest && (
				<div className="suggest">
					{suggest.items.map((o, i) => (
						<div key={o.key} className={i === suggest.on ? "on" : ""} onMouseDown={(e) => { e.preventDefault(); choose(o); }}>
							{o.label}{o.hint ? <span className="muted"> {o.hint}</span> : null}</div>
					))}
				</div>
			)}
			{journal && (
				<div className="journal-strip small">
					<strong>Journal entry</strong>
					<span className="grow" />
					<label title="also send it to the agent as a message"><input type="checkbox" className="square" checked={notify}
						onChange={(e) => setNotify(e.target.checked)} /> notify agent?</label>
					<button className="link small" onClick={() => journalMode(false)}>back to {asking ? "the question" : "a message"} (Esc)</button>
				</div>
			)}
			{/* the text and its controls in one box, the round button at its corner, as in Claude's web app */}
			<div className="inputbox" onClick={(e) => { if (e.target === e.currentTarget) box.current?.focus(); }}>
				<textarea ref={box} value={text}
					placeholder={journal ? "What happened at the instrument, e.g. changed the septum at 14:10"
						: newChat && working ? "The agent is working in the other chat; the new chat can start when its turn is done"
					: stopping ? "Stopping the agent's turn..."
					: working ? "Steer the agent: it reads this when its current tool calls are done"
					: "Message the agent (@ a file, / a command, drop files here)"}
					onChange={(e) => { setText(e.target.value); void complete(e.target.value, e.target.selectionStart); }}
					onKeyDown={(e) => {
						if (suggest) {
							if (e.key === "ArrowDown" || e.key === "ArrowUp") {
								e.preventDefault();
								const d = e.key === "ArrowDown" ? 1 : -1;
								setSuggest({ ...suggest, on: (suggest.on + d + suggest.items.length) % suggest.items.length });
								return;
							}
							if (e.key === "Enter" || e.key === "Tab") {
								e.preventDefault();
								choose(suggest.items[suggest.on]);
								return;
							}
							if (e.key === "Escape") { setSuggest(null); return; }
						}
						if (e.key === "Escape" && journal) {
							journalMode(false);
							return;
						}
						if (e.key === "Enter" && !e.shiftKey) {
							e.preventDefault();
							void (journal ? addToJournal() : send());
						}
					}} />
				{uploads.length > 0 && <div className="small muted">Files with this message: {uploads.map((u) => u.name).join(", ")}</div>}
				<div className="row">
					<span className="grow" />
					<button aria-pressed={journal} className={`icon${journal ? " on" : ""}`} onClick={() => journalMode(!journal)}
						title={JOURNAL} aria-label={JOURNAL}><JournalIcon /></button>
					{picker}
					{journal
						? <button className="primary" onClick={addToJournal} disabled={busy || !text.trim()}>Add to the journal</button>
						: working && !text.trim()
							? <button className="primary round" onClick={stop} disabled={!connected || stopping}
								title={stopping ? STOPPING : STOP} aria-label={stopping ? STOPPING : STOP}><StopIcon /></button>
							: <button className="primary round" onClick={send} title={sendWords} aria-label={sendWords}
								disabled={busy || !text.trim() || !connected || (!!newChat && working)}><SendIcon /></button>}
				</div>
			</div>
			{error && <div className="error small">{error}</div>}
		</div>
	);
}
