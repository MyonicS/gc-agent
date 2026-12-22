/**
 * ask_operator's card: drawn from the tool call's
 * arguments; answered from the page, the terminal chat or any tab, the first
 * answer wins. A timed card shows its countdown and what happens at zero;
 * clicking into it stops the clock for good (a hold). The hold closes the
 * dialog, which opens again under a new id: the card stays, and an answer
 * given in between waits for it. An answered card collapses to one line: the
 * answer, who gave it.
 */
import { useEffect, useRef, useState } from "react";
import { post, setupApi } from "../api.ts";
import { answerGiven, countdown } from "../logic/run.ts";
import { Markdown } from "./Markdown.tsx";

export interface Open {
	dialogId: string;
	deadline: number | null;
	reopening?: boolean;        // a hold closed the dialog; it opens again under a new id
}

interface Props {
	setup: string;
	toolCallId: string;
	args: any;
	open: Open | null;          // the dialog, while the question is open
	result?: string;            // the tool's result, once it ended
	target?: boolean;           // the card a link pointed at (#q-...)
	readOnly?: boolean;
	onExplain?: () => void;     // "None of these, I'll explain": the cursor to the message box
}

export function Question({ setup, toolCallId, args, open, result, target, readOnly, onExplain }: Props) {
	const options: { label: string; description?: string }[] = args?.options ?? [];
	const recommended: number | undefined = args?.recommended;
	const [choice, setChoice] = useState<number | null>(recommended ?? null);   // null: the typed text is the answer
	const [text, setText] = useState("");
	const [held, setHeld] = useState<string | null>(null);        // the dialog this card sent a hold to
	const [waiting, setWaiting] = useState<Record<string, unknown> | null>(null);   // an answer, until the dialog is open again
	const [error, setError] = useState<string | null>(null);
	const [now, setNow] = useState(Date.now());
	const ref = useRef<HTMLDivElement>(null);

	useEffect(() => {
		if (!open?.deadline) return;
		const t = setInterval(() => setNow(Date.now()), 1000);
		return () => clearInterval(t);
	}, [open?.deadline]);

	useEffect(() => {
		if (target && ref.current) ref.current.scrollIntoView({ block: "center" });
	}, [target]);

	const reopening = !!open && (!!open.reopening || held === open.dialogId);

	useEffect(() => {
		if (!waiting || !open || reopening) return;
		setWaiting(null);
		void send(waiting);
	}, [waiting, open?.dialogId, reopening]);

	/** Post an answer to the open dialog; whether it was taken. */
	async function send(answer: Record<string, unknown>): Promise<boolean> {
		if (!open) return false;
		setError(null);
		try {
			await post(`${setupApi(setup)}/answer`, { dialog_id: open.dialogId, answer });
			return true;
		} catch (e: any) {
			setError(e.message);
			return false;
		}
	}

	async function hold() {
		// the first click into a timed card stops its clock for good
		if (!open?.deadline || reopening || readOnly) return;
		setHeld(open.dialogId);
		if (!(await send({ hold: true }))) setHeld(null);      // the clock still runs: the next click tries again
	}

	const given = answerGiven(choice, text);

	const header = args?.header ?? "Question";
	if (!open) {
		return (
			<div ref={ref} id={`q-${toolCallId}`} className={`question done${target ? " target" : ""}`}>
				<span className="muted small">{header}: </span>
				{result ? <span>{result}</span> : <span className="muted">no answer yet</span>}
			</div>
		);
	}
	const timed = open.deadline !== null;
	return (
		<div ref={ref} id={`q-${toolCallId}`} className={`question${target ? " target" : ""}`} onMouseDown={hold} onKeyDown={hold}>
			<h5>The agent asks, {timed ? "timed" : "blocking"}: {header}</h5>
			<Markdown text={args?.question ?? ""} />
			{timed && (
				<p className="small">
					{countdown(open.deadline!, now)} left; at zero it goes with
					{" "}<strong>{recommended ? options[recommended - 1]?.label : "its recommendation"}</strong>.
					{" "}Click into the card to stop the clock.
				</p>
			)}
			{options.map((o, i) => (
				<div key={i}>
					<label>
						<input type="radio" name={`q-${toolCallId}`} checked={choice === i + 1} disabled={readOnly}
							onChange={() => setChoice(i + 1)} /> {o.label}
						{recommended === i + 1 && <span className="muted small"> (recommended)</span>}
					</label>
					{o.description && <div className="desc">{o.description}</div>}
				</div>
			))}
			{!readOnly && (
				<>
					<div className="row" style={{ marginTop: 6 }}>
						<input type="text" className={`grow${given && "wrote" in given ? " picked" : ""}`}
							placeholder="Or type an answer" value={text} maxLength={4000}
							onChange={(e) => { setText(e.target.value); setChoice(null); }}
							onClick={() => { if (text.trim()) setChoice(null); }} />
					</div>
					<div className="row" style={{ marginTop: 6 }}>
						<button className="primary" disabled={!given || !!waiting} onClick={() => setWaiting(given)}>Answer</button>
						<button disabled={!!waiting} onClick={() => { setWaiting({ dismissed: true }); onExplain?.(); }}>
							None of these, I'll explain
						</button>
						{error && <span className="error small">{error}</span>}
					</div>
				</>
			)}
		</div>
	);
}
