/**
 * The emergency stop:
 * the button in the top bar (two clicks), "Stop all" (two clicks), the red
 * band on every page of an engaged setup, and clearing it by typing the
 * setup's name.
 *
 * The button only writes `KILL` (the backend's `engage`). Whether it is
 * engaged is read from `KILL` alone, and the flows from `gas.json` alone:
 * the page never infers either from what a button did.
 */
import { useEffect, useState } from "react";
import { get, post, setupApi } from "../api.ts";
import { band, type Gc } from "../logic/setup.ts";
import { useLive } from "../store.ts";

const ARMED_MS = 5000;     // the second click must come within this, or the button goes back

/** A red button that asks once more before it acts. */
function TwoClicks({ label, ask, title, act }: { label: string; ask: string; title: string; act: () => Promise<void> }) {
	const [armed, setArmed] = useState(false);
	useEffect(() => {
		if (!armed) return;
		const t = setTimeout(() => setArmed(false), ARMED_MS);
		return () => clearTimeout(t);
	}, [armed]);
	if (!armed) return <button className="danger" title={title} onClick={() => setArmed(true)}>{label}</button>;
	return (
		<span className="row">
			<button className="danger" autoFocus onClick={() => { setArmed(false); void act(); }}>{ask}</button>
			<button onClick={() => setArmed(false)}>Cancel</button>
		</span>
	);
}

/** The emergency stop of one setup, in the top bar. */
export function EmergencyStop({ setup }: { setup: string }) {
	const st = useLive();
	const [error, setError] = useState<string | null>(null);
	if (st.state[setup]?.files?.kill.engaged) return <span className="state-alert small">Emergency stop engaged</span>;
	return (
		<span className="row">
			<TwoClicks label={`Emergency stop, ${setup}`} ask="Gas off and abort now?"
				title="the kill switch: gas to its safe values now, the plan aborted, every instrument action refused until cleared"
				act={async () => {
					setError(null);
					try {
						await post(`${setupApi(setup)}/emergency-stop`);
					} catch (e: any) {
						setError(`not engaged: ${e.message}. In a terminal on the lab PC: gc-agent kill ${setup} --engage`);
					}
				}} />
			{error && <span className="error small">{error}</span>}
		</span>
	);
}

/** The emergency stop of every setup, on Home and in its top bar. */
export function StopAll() {
	const st = useLive();
	const [error, setError] = useState<string | null>(null);
	if (!st.setups.length) return null;
	return (
		<span className="row">
			<TwoClicks label="Stop all" ask="Gas off and abort on every setup now?"
				title="the emergency stop of every setup at once"
				act={async () => {
					setError(null);
					try {
						const r = await post("/api/stop-all");
						const failed = Object.entries(r ?? {}).filter(([, v]: [string, any]) => v?.error).map(([n]) => n);
						if (failed.length) setError(`not engaged on ${failed.join(", ")}. In a terminal on the lab PC: gc-agent kill all --engage`);
					} catch (e: any) {
						setError(`not engaged: ${e.message}. In a terminal on the lab PC: gc-agent kill all --engage`);
					}
				}} />
			{error && <span className="error small">{error}</span>}
		</span>
	);
}

/**
 * What the GC server says (busy or idle), asked when the page opens, when
 * the setup's plan.json or KILL changes, and on "check again": no timer.
 */
export function useGc(setup: string): { gc: Gc | null; again: () => void } {
	const st = useLive();
	const files = st.state[setup]?.files;
	const [gc, setGc] = useState<Gc | null>(null);
	const [nonce, setNonce] = useState(0);
	const plan = files?.plan;
	const moved = `${plan?.running}:${plan?.phase}:${plan?.iteration}:${plan?.finished}:${files?.kill.engaged}`;
	useEffect(() => {
		let gone = false;
		get(`${setupApi(setup)}/gc`)
			.then((r) => { if (!gone) setGc({ ...r, asked: Date.now() }); })
			.catch((e) => { if (!gone) setGc({ error: e.message, asked: Date.now() }); });
		return () => { gone = true; };
	}, [setup, moved, nonce]);
	return { gc, again: () => setNonce((n) => n + 1) };
}

/** The red band, on every page of a setup while its `KILL` exists. */
export function Band({ setup }: { setup: string }) {
	const st = useLive();
	const files = st.state[setup]?.files ?? null;
	const engaged = !!files?.kill.engaged;
	return engaged ? <EngagedBand setup={setup} /> : null;
}

function EngagedBand({ setup }: { setup: string }) {
	const st = useLive();
	const files = st.state[setup]?.files ?? null;
	const { gc, again } = useGc(setup);
	const [, tick] = useState(0);
	useEffect(() => {      // the reading's age, as words, once a minute; nothing is asked
		const t = setInterval(() => tick((n) => n + 1), 60_000);
		return () => clearInterval(t);
	}, []);
	const b = band(files, gc, Date.now());
	if (!b) return null;
	return (
		<div className="band">
			<div className="row">
				<strong>{setup}: {b.title}.</strong>
				<span className="grow" />
				<ClearStop setup={setup} />
			</div>
			<div className={b.flows.ok ? "" : "state-alert"}>Flows, as read: {b.flows.text}</div>
			<div className="row">
				<span>{b.gc}</span>
				<button className="link small" onClick={again}>check again</button>
			</div>
			<div className="small muted">Every instrument action is refused until it is cleared. The GC is never stopped mid-method.</div>
		</div>
	);
}

/** Clearing the emergency stop: only by typing the setup's name (the backend checks it too). */
function ClearStop({ setup }: { setup: string }) {
	const [open, setOpen] = useState(false);
	const [typed, setTyped] = useState("");
	const [error, setError] = useState<string | null>(null);
	if (!open) return <button onClick={() => setOpen(true)}>Clear the emergency stop</button>;
	return (
		<form className="row" onSubmit={async (e) => {
			e.preventDefault();
			setError(null);
			try {
				await post(`${setupApi(setup)}/emergency-stop/clear`, { typed });
				setOpen(false);
				setTyped("");
			} catch (err: any) {
				setError(err.message);
			}
		}}>
			<label className="small">Type <strong>{setup}</strong> to clear it:{" "}
				<input type="text" autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} spellCheck={false} />
			</label>
			<button type="submit" disabled={!typed}>Clear</button>
			<button type="button" onClick={() => { setOpen(false); setTyped(""); setError(null); }}>Cancel</button>
			{error && <span className="error small">{error}</span>}
		</form>
	);
}

