/**
 * The sidebar: every setup with its campaigns, and the
 * open campaign's chats under it, so any chat is one click away (the
 * operator, 2026-11-18).
 *
 * - A setup's line opens its setup page; its state beside it.
 * - Its campaigns, newest first, the active one marked, each with its chats
 *   folded under it: the triangle unfolds them, a click on the name opens
 *   the campaign. The campaign open on the page is unfolded. The chats: the
 *   agent's chat now marked, the one shown highlighted, "+ New chat" at the
 *   end (the active campaign only), "a new chat" while one is open and not
 *   made yet. No list of a setup's campaigns elsewhere: the setups are the
 *   sidebar (the operator, 2026-11-18).
 * - "+ New campaign" at the end of each setup's list.
 */
import { useEffect, useState } from "react";
import { get, setupApi } from "../api.ts";
import { useChats, useModels } from "../campaignData.ts";
import { chatTitle, lastActive, modelsOf } from "../logic/chats.ts";
import { modelName } from "../logic/models.ts";
import { setupState } from "../logic/setup.ts";
import { go, href, type Route, useQuery } from "../router.ts";
import { useLive } from "../store.ts";
import { NEW_CHAT, openNewChat } from "./Campaign.tsx";
import { link } from "./Setups.tsx";

export function Sidebar({ route }: { route: Route }) {
	const st = useLive();
	return (
		<nav className="sidebar">
			<h4>Setups</h4>
			{st.setups.map((n) => <SetupGroup key={n} setup={n} route={route} />)}
			<ul className="sidebar-end"><li>{link({ page: "settings" }, "Settings", route.page === "settings" ? "current" : "")}</li></ul>
		</nav>
	);
}

function SetupGroup({ setup, route }: { setup: string; route: Route }) {
	const st = useLive();
	const s = st.state[setup];
	const state = setupState(s);
	const active = s?.files?.active?.campaign ?? null;
	const [records, setRecords] = useState<any[]>([]);
	useEffect(() => {
		get(`${setupApi(setup)}/campaigns`).then((r) => setRecords(r.campaigns)).catch(() => setRecords([]));
	}, [setup, active, st.campaigns]);
	const here = route.page !== "home" && route.page !== "settings" && route.setup === setup;
	const open = here && route.page === "campaign" ? route.slug : null;
	const [unfolded, setUnfolded] = useState<Set<string>>(new Set());      // the campaigns whose chats were unfolded by a click
	const toggle = (slug: string) => setUnfolded((now) => {
		const next = new Set(now);
		if (!next.delete(slug)) next.add(slug);
		return next;
	});
	return (
		<div className="setup-group">
			<div className={`setup-head${here && route.page === "setup" ? " current" : ""}`}>
				<span className={`dot ${state.cls}`} />
				{link({ page: "setup", setup }, setup)}
				<span className={`small state-${state.cls}`}>{state.text}</span>
			</div>
			<ul className="campaigns">
				{records.map((r) => {
					// the campaign open on the page is always unfolded; another by its triangle
					const shown = r.slug === open || unfolded.has(r.slug);
					return (
						<li key={r.slug}>
							<span className="row campaign-line">
								<button className="caret" aria-expanded={shown} disabled={r.slug === open}
									title={shown ? "fold its chats" : "show its chats"} aria-label={`${shown ? "fold" : "show"} the chats of ${r.title}`}
									onClick={() => toggle(r.slug)}>{shown ? "▾" : "▸"}</button>
								{link({ page: "campaign", setup, slug: r.slug }, r.title, r.slug === open ? "current" : "")}
								{r.slug === active && <span className="active-mark" title="the setup's active campaign">●</span>}
							</span>
							{shown && <Chats setup={setup} slug={r.slug} record={r} onPage={r.slug === open} />}
						</li>
					);
				})}
				<li className="new">{link({ page: "new", setup }, "+ New campaign", here && route.page === "new" ? "current" : "")}</li>
			</ul>
		</div>
	);
}

/** A campaign's chats, newest first; `onPage`: it is the campaign open on the page, so the chat shown is highlighted. */
function Chats({ setup, slug, record, onPage }: { setup: string; slug: string; record: any; onPage: boolean }) {
	const st = useLive();
	const s = st.state[setup];
	const chats = useChats(setup, slug);
	const models = useModels();
	const chatParam = useQuery("chat");
	const live = s?.files?.active?.campaign === slug && s?.bridge.campaign === slug;
	const current = s?.session?.sessionFile ? s.session.sessionFile.split("/").pop()! : null;
	// as the chat on the page chooses it (Campaign.tsx)
	const draft = onPage && live && chatParam === NEW_CHAT;
	const viewing = !onPage ? null : draft ? null : chatParam ?? (live ? current : chats[0]?.file ?? null);
	const modelOf = modelsOf(record);
	const base = href({ page: "campaign", setup, slug });
	return (
		<ul className="chats">
			{chats.map((c) => {
				const running = live && c.file === current;
				const to = running ? base : `${base}?chat=${encodeURIComponent(c.file)}`;
				const model = modelOf[c.file] ? `, ${modelName(models, modelOf[c.file])}` : "";
				return (
					<li key={c.file} className={c.file === viewing ? "current" : ""}
						title={`${running ? "the agent's chat now" : "last active"} ${lastActive(c.modified, Date.now())}${model}`}>
						<a href={to} onClick={(e) => { e.preventDefault(); go(to); }}>
							{running && <span className="state-running">● </span>}{c.name || chatTitle(c.first_message)}</a>
					</li>
				);
			})}
			{!chats.length && !live && <li className="muted">no chat yet</li>}
			{draft && <li className="current"><em>a new chat</em></li>}
			{live && !draft && (
				<li className="new"><a href={`${base}?chat=${NEW_CHAT}`} onClick={(e) => { e.preventDefault(); openNewChat(setup, slug, (s?.dialogs ?? []).length > 0); }}>
					+ New chat</a></li>
			)}
		</ul>
	);
}
