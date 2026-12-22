/**
 * The page's frame: the top bar, the sidebar with the
 * setups and the current setup's campaigns, the red band of an engaged
 * emergency stop on every page of that setup, and the page itself. The top
 * bar carries the emergency stop: the setup's on its pages, "Stop all" on
 * Home.
 */
import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { get, postForm, setupApi } from "./api.ts";
import { useModels } from "./campaignData.ts";
import { Campaign } from "./components/Campaign.tsx";
import { ModelPicker } from "./components/ModelPicker.tsx";
import { SettingsPage } from "./components/SettingsForm.tsx";
import { Home, SetupPage } from "./components/Setups.tsx";
import { Sidebar } from "./components/Sidebar.tsx";
import { Menu } from "./components/Menu.tsx";
import { Band, EmergencyStop, StopAll } from "./components/Stops.tsx";
import { slugPreview } from "./logic/campaigns.ts";
import { modelName, optionsToSend } from "./logic/models.ts";
import { newNeeds } from "./logic/run.ts";
import { go, href, useRoute } from "./router.ts";
import { type Need, needsYou, store, useLive } from "./store.ts";

export type Theme = "system" | "light" | "dark";

function readTheme(): Theme {
	try {
		const t = localStorage.getItem("theme");
		return t === "light" || t === "dark" ? t : "system";
	} catch {
		return "system";
	}
}

function applyTheme(t: Theme) {
	if (t === "system") delete document.documentElement.dataset.theme;
	else document.documentElement.dataset.theme = t;
	try {
		localStorage.setItem("theme", t);
	} catch {
		// the browser keeps nothing: the system's setting next time
	}
}

export function App() {
	const st = useLive();
	const route = useRoute();
	const [me, setMe] = useState<{ name: string; role: string } | null>(null);
	const [theme, setTheme] = useState<Theme>(readTheme);
	const needs = needsYou(st);

	useEffect(() => { get("/api/me").then(setMe).catch(() => setMe(null)); }, []);
	useEffect(() => applyTheme(theme), [theme]);
	useEffect(() => { document.title = needs.length ? `(${needs.length}) GC-agent` : "GC-agent"; }, [needs.length]);
	const notify = useNotifications(needs);

	const setup = route.page === "home" || route.page === "settings" ? null : route.setup;
	return (
		<div className="app">
			<div className="topbar">
				<a className="brand" href="/" onClick={(e) => { e.preventDefault(); go("/"); }}>GC-agent</a>
				<span className="grow" />
				{needs.length > 0 && <span className="needs">Needs you ({needs.length})</span>}
				{notify.ask && <button className="link small" onClick={notify.ask}
					title="a notification when the agent asks or an alert comes while this tab is in the background">Notify me</button>}
				<ThemeSwitch theme={theme} setTheme={setTheme} />
				<span className="muted small">{me?.name ?? ""}</span>
				{setup ? <EmergencyStop setup={setup} /> : <StopAll />}
			</div>
			<div>
				{st.everConnected && !st.online && <div className="reconnecting">reconnecting...</div>}
				{setup && <Band setup={setup} />}
			</div>
			<div className="body">
				<Sidebar route={route} />
				<div className="main">
					{route.page === "home" && <Home />}
					{route.page === "settings" && <SettingsPage />}
					{route.page === "setup" && <SetupPage setup={route.setup} />}
					{route.page === "new" && <NewCampaign setup={route.setup} />}
					{route.page === "campaign" && <Campaign key={`${route.setup}/${route.slug}`} setup={route.setup} slug={route.slug} />}
					{setup && !st.setups.includes(setup) && st.setups.length > 0 && <div className="page error">No setup {setup}.</div>}
				</div>
			</div>
		</div>
	);
}

/** The three themes, each with its word and its icon: the sun, the moon, a screen (the system's setting). */
const THEMES: [Theme, string, ReactNode][] = [
	["light", "Light", <><circle cx="7" cy="7" r="2.6" /><path d="M7 1v1.6M7 11.4V13M1 7h1.6M11.4 7H13M2.8 2.8l1.1 1.1M10.1 10.1l1.1 1.1M2.8 11.2l1.1-1.1M10.1 3.9l1.1-1.1" /></>],
	["dark", "Dark", <path d="M11.5 8.6A5 5 0 0 1 5.4 2.5a5 5 0 1 0 6.1 6.1z" />],
	["system", "System", <><rect x="1.5" y="2" width="11" height="7.5" rx="1" /><path d="M5 12h4M7 9.5V12" /></>],
];

/** A theme's icon, drawn in the text's colour. */
function ThemeIcon({ theme }: { theme: Theme }) {
	return (
		<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.3"
			strokeLinecap="round" strokeLinejoin="round">{THEMES.find(([t]) => t === theme)![2]}</svg>
	);
}

/**
 * The theme switch: one small button with the current theme's icon; a click
 * opens a menu of the three, each with its icon and its word. A click
 * outside or Esc closes it.
 */
export function ThemeSwitch({ theme, setTheme }: { theme: Theme; setTheme: (t: Theme) => void }) {
	const words = (t: Theme) => THEMES.find(([x]) => x === t)![1];
	return (
		<Menu title={`Theme: ${words(theme).toLowerCase()}`} buttonClass="icon"
			button={<><ThemeIcon theme={theme} /><span className="caret-down" aria-hidden="true">▾</span></>}>
			{(close) => THEMES.map(([t, w]) => (
				<button key={t} role="menuitemradio" aria-checked={theme === t} className={theme === t ? "on" : ""}
					onClick={() => { setTheme(t); close(); }}>
					<ThemeIcon theme={t} /> {w}
				</button>
			))}
		</Menu>
	);
}

/**
 * Browser notifications, if the browser allows them:
 * one per question or alert, only while the tab is in the background (in
 * view, "Needs you" says it). A click opens the question's card. `ask` is
 * set while the browser hasn't been asked yet.
 */
function useNotifications(needs: Need[]): { ask: (() => void) | null } {
	const seen = useRef(new Set<string>());
	const supported = typeof Notification !== "undefined";
	const [permission, setPermission] = useState(supported ? Notification.permission : "denied");
	useEffect(() => {
		const fresh = newNeeds(seen.current, needs);
		if (!supported || permission !== "granted" || !document.hidden) return;
		for (const n of fresh) {
			const title = n.kind === "question" ? `${n.setup}: the agent asks` : `${n.setup}: ${n.text}`;
			const shown = new Notification(title, { body: n.kind === "question" ? n.text : undefined, tag: `${n.setup}:${n.text}` });
			shown.onclick = () => {
				window.focus();
				if (n.campaign && n.toolCallId) go(`${href({ page: "campaign", setup: n.setup, slug: n.campaign })}#q-${encodeURIComponent(n.toolCallId)}`);
				else go(href({ page: "setup", setup: n.setup }));
				shown.close();
			};
		}
	});
	const ask = supported && permission === "default"
		? () => { void Notification.requestPermission().then(setPermission); }
		: null;
	return { ask };
}

/**
 * A new campaign: its name and the model it starts on, nothing
 * else. Its folder name is shown as it will be made from the name. Then its
 * chat opens: the first message (the problem in your words) and any files go
 * there. Only when the setup is quiet.
 */
export function NewCampaign({ setup }: { setup: string }) {
	const st = useLive();
	const s = st.state[setup];
	const [name, setName] = useState("");
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const models = useModels();
	const [model, setModel] = useState<string | null>(null);
	const [level, setLevel] = useState<string | null>(null);
	const plan = s?.files?.plan;
	const quiet = !!s?.connected && !s.dialogs.length && !s.bridge.working && !plan?.running;
	const shown = model ?? models?.start ?? null;
	const slug = slugPreview(name, new Date());

	async function create(e: FormEvent) {
		e.preventDefault();
		const form = new FormData();
		form.append("title", name);
		if (models) {
			const picked = optionsToSend(models, model, level);
			if (picked.model) form.append("model", picked.model);
			if (picked.thinking) form.append("thinking", picked.thinking);
		}
		setBusy(true);
		setError(null);
		try {
			const r = await postForm(`${setupApi(setup)}/campaigns`, form);
			store.campaignsChanged();
			go(href({ page: "campaign", setup, slug: r.campaign.slug }));
		} catch (err: any) {
			setError(err.message);
			setBusy(false);
		}
	}

	return (
		<form className="page new-campaign" onSubmit={create}>
			<h2>New campaign on {setup}</h2>
			{!quiet && <p className="state-waiting">The setup is not quiet (a plan runs, a question is open, the agent works, or there is no connection): a new campaign starts when it is.</p>}
			<label className="field">Name
				<input type="text" value={name} autoFocus maxLength={120} placeholder="e.g. CO/CO2 split on the molsieve"
					onChange={(e) => setName(e.target.value)} />
			</label>
			<p className="small muted">Its folder: <span className="mono">{slug ?? "made from the date and the name"}</span>.
				The folder name stays; the name can change later.</p>
			{shown && models && (
				<div className="row">
					<span>Model</span>
					<ModelPicker align="left" models={models} model={shown} level={level ?? models.thinking[shown] ?? null}
						onPick={(m, l) => { setModel(m); setLevel(l); }} />
				</div>
			)}
			{models?.start && (
				<p className="small">{shown === models.start
					? <>It starts on <strong>{modelName(models, models.start)}</strong>, the lab's default.{models.test && models.test !== models.start
						? <> For a check or a trial, pick <strong>{modelName(models, models.test)}</strong>, the test model.</> : null}</>
					: <>It starts on <strong>{modelName(models, shown!)}</strong>{shown === models.test ? ", the test model" : ""}, not on the lab's default, {modelName(models, models.start)}.</>}</p>
			)}
			<div className="row">
				<button type="submit" className="primary" disabled={!name.trim() || busy || !quiet}>{busy ? "Creating..." : "Create the campaign"}</button>
				{error && <span className="error">{error}</span>}
			</div>
			<p className="small muted">Then its chat opens: the first message (the problem in your words) and any files go there.</p>
		</form>
	);
}
