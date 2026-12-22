/**
 * The page's live state: one WebSocket per tab, every setup's snapshot then
 * its live events (the backend's hub). The page draws from this; a chat also
 * listens to its setup's raw events.
 *
 * A dropped WebSocket is "reconnecting", grey, never red: the agent and the
 * plan go on. On reconnecting the backend sends fresh snapshots.
 */
import { useSyncExternalStore } from "react";
import { get, setupApi } from "./api.ts";
import { nextTurn } from "./logic/chat.ts";
import { type Down, setupDownLine } from "./logic/models.ts";
import { clock, dialogTitle, nextDialogs, type OpenDialog } from "./logic/run.ts";
import { type Cost, idleLine, keyWarning } from "./logic/setup.ts";

export interface Files {
	plan: any;
	gas: any;
	kill: { engaged: boolean; since: string | null; by: string | null };
	active: { campaign: string; since: string; by: string } | null;
	llm_down: Down[] | null;          // the backends that are down (llm-proxy's flag)
	idle: { detail: string; since: string | null } | null;   // the watchdog's last sweep
	journal: { seq: number; ts: string; author: string; text: string; by?: string }[];
	cost: Cost | null;                // the active campaign's model cost (llm-proxy's log)
}

export interface SetupState {
	name: string;
	connected: boolean;
	// working: in a run or compacting, as the bridge has it
	bridge: { state?: string; campaign?: string | null; working?: boolean; compacting?: boolean };
	inRun: boolean;
	compacting: boolean;
	session: { sessionFile?: string; sessionId?: string; sessionName?: string } | null;
	dialogs: OpenDialog[];
	tools: any[];
	turn: any[];
	queued: string[];            // the messages sent while the agent works that pi hasn't read yet (its queue_update)
	files: Files | null;
	// the settings files changed since `up`, and what is in effect (settings_view.py)
	settings: { changed: string[]; in_effect: any; fingerprint?: string } | null;
	settledAt: number | null;    // when the agent last went quiet (the page's clock)
}

type Listener = (setup: string, message: any) => void;

const RECONNECT = [1000, 2000, 5000];
// The page draws again at most this often: a streamed reply sends many
// pieces a second, and a draw for each made a long chat fall seconds behind.
// A timer, not an animation frame, so a hidden tab still updates its title
// and notifications.
const REDRAW_MS = 50;

class Store {
	setups: string[] = [];
	state: Record<string, SetupState> = {};
	keys: Record<string, string | null> = {};    // when each setup's read-only Tiled key expires
	online = false;
	everConnected = false;
	version = 0;
	campaigns = 0;      // goes up when this tab made or renamed a campaign: the lists read the records again
	chats = 0;          // goes up when this tab renamed a chat: the lists of chats are read again
	private subscribers = new Set<() => void>();
	private listeners = new Set<Listener>();
	private attempt = 0;
	private redrawSoon: ReturnType<typeof setTimeout> | null = null;

	subscribe = (fn: () => void) => {
		this.subscribers.add(fn);
		return () => { this.subscribers.delete(fn); };
	};

	getVersion = () => this.version;

	/** This tab made or renamed a campaign: the sidebar and the setup page read the records again. */
	campaignsChanged() {
		this.campaigns++;
		this.changed();
	}

	/** This tab renamed a chat: the sidebar and the chat's header read the chats again. */
	chatsChanged() {
		this.chats++;
		this.changed();
	}

	/** The setup's raw messages, for a chat or a panel; returns how to stop. */
	listen(fn: Listener): () => void {
		this.listeners.add(fn);
		return () => { this.listeners.delete(fn); };
	}

	private changed() {
		this.version++;
		if (this.redrawSoon !== null) return;
		this.redrawSoon = setTimeout(() => {
			this.redrawSoon = null;
			this.subscribers.forEach((fn) => fn());
		}, REDRAW_MS);
	}

	private setup(name: string): SetupState {
		if (!this.state[name]) {
			this.state[name] = { name, connected: false, bridge: {}, inRun: false, compacting: false, session: null, dialogs: [],
				tools: [], turn: [], queued: [], files: null, settings: null, settledAt: null };
		}
		return this.state[name];
	}

	connect() {
		const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
		ws.onopen = () => {
			this.online = true;
			this.everConnected = true;
			this.attempt = 0;
			this.changed();
		};
		ws.onmessage = (e) => {
			let message: any;
			try {
				message = JSON.parse(e.data);
			} catch {
				return;
			}
			this.handle(message);
		};
		ws.onclose = () => {
			this.online = false;
			this.changed();
			const delay = RECONNECT[Math.min(this.attempt++, RECONNECT.length - 1)];
			setTimeout(() => this.connect(), delay);
		};
	}

	handle(m: any) {
		if (m.type === "lab") {
			this.setups = m.setups;
			m.setups.forEach((n: string) => this.setup(n));
			this.loadKeys();
			this.changed();
			return;
		}
		const name = m.setup;
		if (!name) return;
		const s = this.setup(name);
		switch (m.type) {
			case "bridge_snapshot":
				Object.assign(s, { connected: m.connected, bridge: m.bridge ?? {}, session: m.session, dialogs: m.dialogs ?? [],
					tools: m.tools ?? [], turn: m.turn ?? [], queued: queuedOf(m.queue) });
				// the snapshot says working, not why: in a run unless it is only compacting
				s.compacting = !!s.bridge.compacting;
				s.inRun = !!s.bridge.working && !s.bridge.compacting;
				break;
			case "connection":
				s.connected = m.connected;
				if (!m.connected) {
					s.dialogs = [];
					s.queued = [];
				}
				break;
			case "files":
				s.files = m as Files;
				break;
			case "settings":
				s.settings = { changed: m.changed ?? [], in_effect: m.in_effect ?? null, fingerprint: m.fingerprint };
				break;
			case "event":
				this.event(s, m.event);
				break;
		}
		this.listeners.forEach((fn) => fn(name, m));
		this.changed();
	}

	/** Each setup's Tiled key expiry, asked once per connection: it changes yearly. */
	private loadKeys() {
		for (const name of this.setups) {
			get(`${setupApi(name)}/tiled-key`)
				.then((r) => { this.keys[name] = r?.expires ?? null; this.changed(); })
				.catch(() => {});
		}
	}

	private event(s: SetupState, e: any) {
		s.turn = nextTurn(s.turn, e);
		s.dialogs = nextDialogs(s.dialogs, e, s.tools);
		switch (e?.type) {
			case "tool_execution_start":
				s.tools = [...s.tools, e];
				break;
			case "tool_execution_end":
				s.tools = s.tools.filter((t) => t.toolCallId !== e.toolCallId);
				break;
			case "agent_start":
				s.inRun = true;
				s.bridge = { ...s.bridge, working: true };
				break;
			case "agent_settled":
				s.inRun = false;
				s.bridge = { ...s.bridge, working: s.compacting };
				s.settledAt = Date.now();
				break;
			case "compaction_start":       // pi also compacts within a run, when the context is full
				s.compacting = true;
				s.bridge = { ...s.bridge, working: true, compacting: true };
				break;
			case "compaction_end":
				s.compacting = false;
				s.bridge = { ...s.bridge, working: s.inRun, compacting: false };
				break;
			case "queue_update":
				s.queued = queuedOf(e);
				break;
			case "bridge_state":
				if (e.state !== "running") {
					s.inRun = false;
					s.compacting = false;
					s.queued = [];          // pi's queue went with it
					s.tools = [];
				}
				s.bridge = { ...s.bridge, state: e.state, ...(e.state !== "running" ? { working: false, compacting: false } : {}) };
				break;
			case "campaign_changed":
				s.bridge = { ...s.bridge, campaign: e.campaign };
				s.session = null;
				break;
			case "session_changed":
				s.session = e.session;
				break;
		}
	}
}

export const store = new Store();

/** Redraw when anything live changes. */
export function useLive(): Store {
	useSyncExternalStore(store.subscribe, store.getVersion);
	return store;
}

/** What waits for a person, across every setup: open questions and alerts. */
export interface Need {
	setup: string;
	kind: "question" | "alert";
	text: string;
	dialogId?: string;
	toolCallId?: string;
	campaign?: string | null;
}

export function needsYou(st: Store): Need[] {
	const out: Need[] = [];
	for (const name of st.setups) {
		const s = st.state[name];
		if (!s) continue;
		for (const d of s.dialogs) {
			const toolCallId = dialogTitle(d.request.title)?.toolCallId;
			out.push({ setup: name, kind: "question", text: d.tool?.args?.header || d.tool?.args?.question || "a question",
				dialogId: d.request.id, toolCallId, campaign: s.bridge.campaign });
		}
		if (s.files?.kill.engaged) out.push({ setup: name, kind: "alert", text: "emergency stop engaged", campaign: s.bridge.campaign });
		const down = setupDownLine(s.files?.llm_down, clock);
		if (down) out.push({ setup: name, kind: "alert", text: down, campaign: s.bridge.campaign });
		const idle = s.connected ? idleLine(s.files?.idle, { working: !!s.bridge.working, asking: s.dialogs.length > 0 }) : null;
		if (idle) out.push({ setup: name, kind: "alert", text: idle, campaign: s.bridge.campaign });
		const key = keyWarning(st.keys[name], Date.now());
		if (key) out.push({ setup: name, kind: "alert", text: key });
	}
	return out;
}

/** pi's queue (a queue_update, or the snapshot's `queue`) as the texts waiting, steers first. */
export function queuedOf(q: any): string[] {
	const texts = (v: any) => (Array.isArray(v) ? v.filter((x) => typeof x === "string") : []);
	return [...texts(q?.steering), ...texts(q?.followUp)];
}
