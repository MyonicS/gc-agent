/**
 * Home and the setup page.
 *
 * - Home: "Needs you" across every setup, then a card per setup (idle,
 *   running with its campaign and run, waiting for you, emergency stop
 *   engaged, no connection, the Tiled key's warning), and "Stop all".
 * - The setup page (as cards since 2026-11-18): its name and state, the
 *   alerts, the GC (from its server, with the plan's run) beside the gas
 *   (from `gas.json`, each device as the dashboard's bar, with the reading's
 *   age), the last chromatogram, and its settings, read only, with the
 *   commands to type (Settings.tsx). Its campaigns are in the
 *   sidebar, not here (the operator, 2026-11-18).
 */
import { useEffect, useState } from "react";
import { get, setupApi } from "../api.ts";
import { ago, clock, flowBar, flowNumber, FLOW_RTOL, type GasDevice, runCard } from "../logic/run.ts";
import { setupDownLine } from "../logic/models.ts";
import { changedMark } from "../logic/settings.ts";
import { costLine, gcStatus, idleLine, keyWarning, setupState } from "../logic/setup.ts";
import { go, href, type Route } from "../router.ts";
import { needsYou, useLive } from "../store.ts";
import { Chromatogram } from "./Chromatogram.tsx";
import { RunProgress } from "./RunProgress.tsx";
import { SetupSettingsSection, WithCode } from "./Settings.tsx";
import { StopAll, useGc } from "./Stops.tsx";

export function link(route: Route, text: string, cls = "") {
	return <a className={cls} href={href(route)} onClick={(e) => { e.preventDefault(); go(href(route)); }}>{text}</a>;
}

export function Home() {
	const st = useLive();
	const needs = needsYou(st);
	return (
		<div className="page">
			<h2>Needs you</h2>
			{needs.length === 0 ? <p className="muted">Nothing waits for you.</p> : (
				<ul>
					{needs.map((n, i) => (
						<li key={i} className={n.kind === "alert" ? "state-alert" : ""}>
							<strong>{n.setup}</strong>: {n.kind === "question" ? "the agent asks: " : ""}{n.text}
							{" "}{n.campaign && n.toolCallId
								? link({ page: "campaign", setup: n.setup, slug: n.campaign }, "open")
								: link({ page: "setup", setup: n.setup }, "open")}
						</li>
					))}
				</ul>
			)}
			<div className="row"><h2 className="grow">Setups</h2><StopAll /></div>
			<div className="cards">
				{st.setups.map((n) => <SetupCard key={n} name={n} />)}
			</div>
		</div>
	);
}

function SetupCard({ name }: { name: string }) {
	const st = useLive();
	const s = st.state[name];
	const state = setupState(s);
	const campaign = s?.files?.active?.campaign;
	const card = runCard(s?.files?.plan, Date.now());
	const key = keyWarning(st.keys[name], Date.now());
	const down = setupDownLine(s?.files?.llm_down, clock);
	const settingsMark = changedMark(s?.settings?.changed);
	return (
		<div className={`card${state.cls === "alert" ? " engaged" : ""}`}>
			<div className="row"><span className={`dot ${state.cls}`} /><strong>{link({ page: "setup", setup: name }, name)}</strong></div>
			<div className={`small state-${state.cls}`}>{state.text}</div>
			{campaign && <div className="small">Campaign: {link({ page: "campaign", setup: name, slug: campaign }, campaign)}</div>}
			{card && <div className="small">Run: {card.title}, <RunProgress plan={s?.files?.plan} /></div>}
			{down && <div className="small state-alert">{capital(down)}; plans keep running.</div>}
			{key && <div className="small state-alert">{key}</div>}
			{settingsMark && <div className="small state-waiting"><WithCode text={settingsMark} /></div>}
		</div>
	);
}

function capital(s: string): string {
	return s.charAt(0).toUpperCase() + s.slice(1);
}

export function SetupPage({ setup }: { setup: string }) {
	const st = useLive();
	const s = st.state[setup];
	const state = setupState(s);
	const files = s?.files;
	const { gc, again } = useGc(setup);
	const idle = s?.connected ? idleLine(files?.idle, { working: !!s.bridge.working, asking: s.dialogs.length > 0 }) : null;
	const key = keyWarning(st.keys[setup], Date.now());
	const down = setupDownLine(files?.llm_down, clock);
	const active = files?.active?.campaign ?? null;
	const cost = costLine(files?.cost);
	return (
		<div className="page setup-page">
			<header className="setup-header">
				<h2>{setup}</h2>
				<span className={`pill ${state.cls}`}><span className={`dot ${state.cls}`} />{state.text}</span>
				<span className="grow" />
				{active && (
					<span className="active-campaign small muted">
						<span>Active campaign: {link({ page: "campaign", setup, slug: active }, active)}</span>
						{cost && <span title={cost.title}>{cost.text}</span>}
					</span>
				)}
			</header>
			{down && <p className="callout alert">{capital(down)}; plans keep running.</p>}
			{idle && <p className="callout waiting" title={files?.idle?.detail ?? ""}>The watchdog: {idle}.</p>}
			{key && <p className="callout alert">{capital(key)}: make new keys as `deployment/README.md` says ("When the key job refuses").</p>}

			<div className="instrument">
				<GcCard setup={setup} gc={gc} again={again} />
				<GasCard gas={files?.gas ?? null} />
			</div>
			<LastChromatogram setup={setup} />

			<section className="card setup-settings">
				<SetupSettingsSection setup={setup} />
			</section>
		</div>
	);
}

/** The GC: its state in a word, and the plan's run with its progress while one runs. */
function GcCard({ setup, gc, again }: { setup: string; gc: any; again: () => void }) {
	const st = useLive();
	const plan = st.state[setup]?.files?.plan;
	const status = gcStatus(plan, gc);
	const card = runCard(plan, Date.now());
	return (
		<section className="card gc-card">
			<div className="card-head">
				<h3>GC</h3>
				<span className="grow" />
				<button className="link small" onClick={again}>check again</button>
			</div>
			<div className={`big-state state-${status.cls}`}>{status.word}</div>
			<div className="small muted">{status.detail}</div>
			{card ? (
				<div className="run">
					<div className="small"><strong>Run: {card.title}</strong></div>
					{card.planned ? <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={card.planned} aria-valuenow={card.done}>
						<span style={{ width: `${(100 * card.done) / card.planned}%` }} /></div> : null}
					<div className="small muted"><RunProgress plan={plan} /></div>
					{card.stopRequested && <div className="small state-waiting">{capital(card.stopRequested)}</div>}
				</div>
			) : <div className="run small muted">No plan running.</div>}
		</section>
	);
}

/**
 * Each gas device as the runner last read it, as the dashboard draws it: its
 * readback, a bar of its range filled to it with a mark at the setpoint (the
 * setpoint's number in the tooltip); how long ago it was read.
 */
function GasCard({ gas }: { gas: { read_at?: string; devices?: Record<string, GasDevice> | null } | null }) {
	const [, tick] = useState(0);
	useEffect(() => {      // the reading's age, as words, once a minute; nothing is asked
		const t = setInterval(() => tick((n) => n + 1), 60_000);
		return () => clearInterval(t);
	}, []);
	const names = gas?.devices ? Object.keys(gas.devices) : [];
	return (
		<section className="card gas-card">
			<div className="card-head">
				<h3>Gas</h3>
				<span className="grow" />
				{gas?.read_at && <span className="small muted">read {ago(gas.read_at, Date.now())}</span>}
			</div>
			{!gas || !gas.devices ? <p className="muted small">No reading of the gas devices yet (the runner writes one every few seconds).</p>
				: !names.length ? <p className="muted small">No gas lines.</p> : (
					<div className="flows">
						{names.map((n) => <Flow key={n} name={n} d={gas.devices![n]} />)}
					</div>
				)}
		</section>
	);
}

function Flow({ name, d }: { name: string; d: GasDevice }) {
	if (d.error) {
		return (
			<div className="flow">
				<span className="flow-name">{name}</span>
				<span className="flow-error state-alert small">no reading: {d.error}</span>
			</div>
		);
	}
	const bar = flowBar(d);
	const unit = d.unit ?? "";
	const off = bar?.off ? `; the readback is more than ${FLOW_RTOL * 100} % from the setpoint` : "";
	return (
		<div className="flow" title={`set ${flowNumber(d.setpoint)} ${unit}, read ${flowNumber(d.readback)} ${unit}, safe value ${flowNumber(d.safe_value)}${d.max ? `, up to ${flowNumber(d.max)}` : ""}${off}`}>
			<span className="flow-name">{name}</span>
			<span className={`flow-read${bar?.off ? " state-waiting" : ""}`}>{flowNumber(d.readback)}</span>
			<span className="flow-unit small muted">{unit}</span>
			{bar ? (
				<span className="bar" aria-hidden="true">
					<span className={`bar-fill${bar.off ? " off" : ""}`} style={{ width: `${bar.fill}%` }} />
					{bar.mark !== null && <span className="bar-mark" style={{ left: `${bar.mark}%` }} />}
				</span>
			) : <span />}
			<span className="flow-max small muted">{d.max ? flowNumber(d.max) : ""}</span>
		</div>
	);
}

/** The setup's last chromatogram from Tiled, read again when the plan moves on. */
function LastChromatogram({ setup }: { setup: string }) {
	const st = useLive();
	const plan = st.state[setup]?.files?.plan;
	const moved = `${plan?.iteration}:${plan?.running}`;
	const [chrom, setChrom] = useState<any>(null);
	const [error, setError] = useState<string | null>(null);
	useEffect(() => {
		let gone = false;
		get(`${setupApi(setup)}/chromatogram`)
			.then((r) => { if (!gone) { setChrom(r.chromatogram); setError(null); } })
			.catch((e) => { if (!gone) setError(e.message); });
		return () => { gone = true; };
	}, [setup, moved]);
	return (
		<section className="card trace">
			<div className="card-head">
				<h3>Last chromatogram</h3>
				{chrom && <span className="small muted">{chrom.tag ?? chrom.run_uid}{chrom.method ? `, ${chrom.method}` : ""}
					{chrom.injected ? `, injected at ${clock(chrom.injected)}` : ""}</span>}
			</div>
			{error ? <p className="muted small">{error}</p>
				: !chrom ? <p className="muted small">No chromatogram yet.</p>
				: <Chromatogram traces={chrom.traces} units={chrom.units ?? {}} />}
		</section>
	);
}
