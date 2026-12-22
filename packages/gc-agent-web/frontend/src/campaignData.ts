/**
 * What the chat and the side panel both read of a campaign: its folder's
 * listing (through the backend's reader) and its journal. Read again when
 * the backend says they changed (inotify behind it), never on a timer. And
 * the lab's models, the same for every campaign.
 */
import { useEffect, useState } from "react";
import { campaignApi, get } from "./api.ts";
import type { Models } from "./logic/models.ts";
import type { JournalEntry } from "./logic/panel.ts";
import { store, useLive } from "./store.ts";

export interface Listed {
	path: string;
	name: string;
	kind: string;          // text, image, session, other, folder, link
	size: number;
	modified: number;      // seconds
	too_large: boolean;    // over its kind's cap: the backend won't serve it
}

export function useCampaignFiles(setup: string, slug: string): { files: Listed[]; error: string | null } {
	const [files, setFiles] = useState<Listed[]>([]);
	const [error, setError] = useState<string | null>(null);
	useEffect(() => {
		setFiles([]);
		const load = () => get(`${campaignApi(setup, slug)}/files`)
			.then((r) => { setFiles(r.files ?? []); setError(r.refused ?? null); })
			.catch((e) => setError(e.message));
		void load();
		// the watcher sees the campaign's folder and plots/, not deeper: a figure
		// saved elsewhere (AGENTS.md asks for plots/) shows at the turn's end
		return store.listen((name, m) => {
			if (name !== setup) return;
			if (m.type === "files_changed" ? m.campaign === slug
				: m.type === "event" && m.event.type === "agent_settled" && store.state[setup]?.bridge.campaign === slug) void load();
		});
	}, [setup, slug]);
	return { files, error };
}

/**
 * The hints the agent proposed in the campaign (its AGENTS.md, §8): outside
 * its folder, so listed apart. Read again as the campaign's files are.
 */
export function useProposedHints(setup: string, slug: string): Listed[] {
	const [hints, setHints] = useState<Listed[]>([]);
	useEffect(() => {
		setHints([]);
		const load = () => get(`${campaignApi(setup, slug)}/hints`).then((r) => setHints(r.hints ?? [])).catch(() => {});
		void load();
		return store.listen((name, m) => {
			if (name !== setup) return;
			if (m.type === "files_changed" ? m.campaign === slug
				: m.type === "event" && m.event.type === "agent_settled" && store.state[setup]?.bridge.campaign === slug) void load();
		});
	}, [setup, slug]);
	return hints;
}

/** The campaign's journal, its last 200 lines; read again when the active campaign's changes. */
export function useJournal(setup: string, slug: string): JournalEntry[] {
	const [entries, setEntries] = useState<JournalEntry[]>([]);
	useEffect(() => {
		setEntries([]);
		let last: number | null = null;
		const load = () => get(`${campaignApi(setup, slug)}/journal`).then((r) => setEntries(r.entries ?? [])).catch(() => {});
		void load();
		return store.listen((name, m) => {
			if (name !== setup || m.type !== "files" || m.active?.campaign !== slug) return;
			const seq = m.journal?.length ? m.journal[m.journal.length - 1].seq : null;
			if (seq !== last) {
				last = seq;
				void load();
			}
		});
	}, [setup, slug]);
	return entries;
}

/** The models a chat may run on (`/api/models`): the same for every setup, asked once per page load. */
let modelsAsked: Promise<Models | null> | null = null;

export function useModels(): Models | null {
	const [models, setModels] = useState<Models | null>(null);
	useEffect(() => {
		modelsAsked ??= get("/api/models").catch(() => { modelsAsked = null; return null; });
		void modelsAsked.then(setModels);
	}, []);
	return models && Object.keys(models.thinking).length ? models : null;
}

/** A chat of a campaign, as `/chats` lists it: newest first. */
export interface ChatListed {
	file: string;
	modified: number;
	name: string | null;               // the name it was given (the record), if any
	first_message: string | null;
}

/**
 * A campaign's chats (the sidebar and the chat's header both show them),
 * read again when pi switches or ends a turn, when the session changes, and
 * when this tab renamed one. `slug` null: none.
 */
export function useChats(setup: string, slug: string | null): ChatListed[] {
	const st = useLive();
	const current = st.state[setup]?.session?.sessionFile ?? null;
	const [chats, setChats] = useState<ChatListed[]>([]);
	useEffect(() => {
		if (!slug) {
			setChats([]);
			return;
		}
		const load = () => get(`${campaignApi(setup, slug)}/chats`).then((r) => setChats(r.chats)).catch(() => setChats([]));
		void load();
		return store.listen((name, m) => {
			if (name === setup && m.type === "event" && (m.event.type === "session_changed" || m.event.type === "agent_settled")) void load();
		});
	}, [setup, slug, current, st.chats]);
	return chats;
}
