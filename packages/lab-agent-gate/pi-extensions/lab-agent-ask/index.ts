/**
 * lab-agent-ask — pi extension: the `ask_operator` tool.
 *
 * The agent asks its operator one question with 2-4 options (plus free text).
 * Blocking: the call waits for the answer. Timed: without an answer in 15
 * minutes the agent proceeds with its recommendation; the operator stops that
 * clock by touching the question. Two ways to ask, by pi's mode:
 * - RPC (the agent container, behind pi-bridge): pi's `select` dialog, which
 *   the bridge keeps open for every client; the first answer wins. The
 *   format and the clock are in logic.ts (askOverDialog) and
 *   packages/pi-bridge/protocol.md.
 * - TUI (dev/local_agent.sh): a dialog in pi's screen, built on pi's own
 *   examples/extensions/question.ts.
 * Any other mode has no operator and returns "no operator can be asked".
 *
 * On ask, in both modes, `lab-agent-gate notify question` sends the question to the operator
 * through the gateway's notifier, which refuses text over its limits (the
 * same limits as invalid(); safety doc §4 "Notifier"). If a timed question
 * runs out and the notification had failed, the result says why. Questions are not a
 * safety control (docs/agent/safety.md §7); the gateway refuses what
 * must be refused whatever the answer.
 *
 * Environment: LAB_AGENT_GATE_CAMPAIGN (for the notification);
 * LAB_AGENT_ASK_TEST_WAIT_MS, a shorter timed wait for a test only (logic.ts,
 * timedWait), refused where pi talks to the gateway.
 * Hook and UI contract verified against pi 0.85.1 docs/extensions.md, and
 * against 1.1.0's and 1.5.2's types (core/extensions/types.d.ts, pi-tui's Editor).
 */

import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { StringEnum } from "@earendil-works/pi-ai";
import { Editor, type EditorTheme, Key, matchesKey, Text, visibleWidth, wrapTextWithAnsi } from "@earendil-works/pi-tui";
import { Type } from "typebox";

import {
	askOverDialog, type AskParams, asksOperator, banner, Countdown, invalid, notifyArgs, notifyProblem, type Outcome, resultText,
	timedWait, timing, TYPE_SOMETHING,
} from "./logic.ts";

const Params = Type.Object({
	mode: StringEnum(["blocking", "timed"] as const, {
		description: "blocking: wait for the answer. timed: without an answer in 15 minutes, proceed with `recommended`.",
	}),
	header: Type.String({ description: "Short label, at most 24 characters, e.g. 'Next phase'" }),
	question: Type.String({
		description: "The complete question, with the context the operator needs; at most 1000 characters. " +
			"Write short paragraphs; separate topics with a blank line",
	}),
	options: Type.Array(
		Type.Object({
			label: Type.String({ description: "1-5 words, at most 60 characters" }),
			description: Type.Optional(Type.String({ description: "What choosing it means, at most 200 characters" })),
		}),
		{ minItems: 2, maxItems: 4, description: "2-4 choices; free text is always added" },
	),
	recommended: Type.Optional(Type.Integer({
		minimum: 1, description: "Number of the option you recommend (1-based). Required for timed.",
	})),
});

interface Details {
	params: AskParams;
	outcome: Outcome | null;
}

function toolResult(params: AskParams, outcome: Outcome | null, text: string) {
	return { content: [{ type: "text" as const, text }], details: { params, outcome } as Details };
}

/**
 * Runs alongside the dialog, never holding it up. Resolves to why the
 * operator was not notified, or null if they were.
 */
function notifyOperator(pi: ExtensionAPI, p: AskParams, toolCallId: string): Promise<string | null> {
	const campaign = process.env.LAB_AGENT_GATE_CAMPAIGN;
	if (!campaign) return Promise.resolve("LAB_AGENT_GATE_CAMPAIGN is not set");
	return pi.exec("lab-agent-gate", notifyArgs(campaign, p, toolCallId),
		{ timeout: 10_000 }).then(notifyProblem, (e) => `could not run lab-agent-gate: ${e}`);
}

export default function (pi: ExtensionAPI) {
	pi.registerTool({
		name: "ask_operator",
		label: "Ask operator",
		description:
			"Ask your human operator one question in pi, with 2-4 options and free text. " +
			"mode 'blocking' waits for the answer; mode 'timed' waits 15 minutes and then you proceed with " +
			"the option given as `recommended`.",
		promptSnippet: "Ask the human operator a blocking or timed multiple-choice question",
		promptGuidelines: [
			"Use ask_operator with mode 'blocking' for anything only a human can do or decide: bench work, a suspected physical or safety problem, a limit to change.",
			"Use ask_operator with mode 'timed' for judgement calls the operator may want to weigh in on; always give `recommended`, it is what happens without an answer.",
			"Put the recommended option first in ask_operator's options and say why in its description.",
			"ask_operator text is also sent to the operator as a message: no links, no backticks, within the length limits.",
		],
		parameters: Params,
		executionMode: "sequential",

		async execute(toolCallId, raw, signal, _onUpdate, ctx) {
			const params = raw as AskParams;
			const problem = invalid(params);
			if (problem) return toolResult(params, null, `Error: ${problem}`);
			const wait = timedWait(process.env);
			if ("error" in wait) return toolResult(params, null, `Error: ${wait.error}`);
			if (!asksOperator(ctx.mode)) {
				const o: Outcome = { kind: "no_ui" };
				return toolResult(params, o, resultText(params, o));
			}
			if (signal?.aborted) {
				const o: Outcome = { kind: "cancelled" };
				return toolResult(params, o, resultText(params, o));
			}
			const asked = Date.now();
			const notified = notifyOperator(pi, params, toolCallId);
			const outcome = ctx.mode === "rpc"
				? await askOverDialog(params, toolCallId, signal, (title, options, opts) => ctx.ui.select(title, options, opts),
					wait.ms)
				: await askInTui(ctx, params, signal, wait.ms);

			// only a timed question that ran out depends on whether they were told
			const failure = outcome.kind === "timeout" ? await notified : null;
			return toolResult(params, outcome,
				`${resultText(params, outcome, failure)} ${timing(asked, Date.now())}`);
		},

		renderCall(args, theme) {
			const mode = args.mode === "timed" ? "timed" : "blocking";
			return new Text(theme.fg("toolTitle", theme.bold(`ask_operator (${mode}) `)) +
				theme.fg("muted", String(args.question ?? "")), 0, 0);
		},

		renderResult(result, _options, theme) {
			const details = result.details as Details | undefined;
			const text = result.content[0]?.type === "text" ? result.content[0].text : "";
			const good = details?.outcome?.kind === "chose" || details?.outcome?.kind === "wrote";
			return new Text(good ? theme.fg("success", "✓ ") + theme.fg("accent", text) : theme.fg("warning", text), 0, 0);
		},
	});
}

/** The question as a dialog in pi's TUI (`dev/local_agent.sh`); built on pi's examples/extensions/question.ts. */
async function askInTui(ctx: ExtensionContext, params: AskParams, signal: AbortSignal | undefined,
	waitMs: number): Promise<Outcome> {
	return (await ctx.ui.custom<Outcome>((tui, theme, _keybindings, done) => {
		const countdown = params.mode === "timed" ? new Countdown(Date.now(), waitMs) : null;
		const options = [...params.options, { label: TYPE_SOMETHING, description: undefined }];
		const other = options.length - 1;
		let index = params.recommended !== undefined ? params.recommended - 1 : 0;
		let editing = false;
		let finished = false;
		let cached: string[] | undefined;

		const editorTheme: EditorTheme = {
			borderColor: (s) => theme.fg("accent", s),
			selectList: {
				selectedPrefix: (t) => theme.fg("accent", t),
				selectedText: (t) => theme.fg("accent", t),
				description: (t) => theme.fg("muted", t),
				scrollInfo: (t) => theme.fg("dim", t),
				noMatch: (t) => theme.fg("warning", t),
			},
		};
		const editor = new Editor(tui, editorTheme);

		const refresh = () => {
			cached = undefined;
			tui.requestRender();
		};
		const finish = (o: Outcome) => {
			if (finished) return;
			finished = true;
			clearInterval(timer);
			done(o);
		};
		// once a second: redraw the countdown, or take the recommendation when it runs out
		const timer = setInterval(() => {
			if (countdown?.expired(Date.now())) finish({ kind: "timeout" });
			else if (countdown?.running) refresh();
		}, 1000);
		signal?.addEventListener("abort", () => finish({ kind: "cancelled" }), { once: true });

		editor.onSubmit = (value) => {
			const text = value.trim();
			if (text) {
				finish({ kind: "wrote", text });
			} else {
				editing = false;
				editor.setText("");
				refresh();
			}
		};

		function handleInput(data: string) {
			countdown?.touch();   // the operator is here: stop the clock
			if (editing) {
				if (matchesKey(data, Key.escape)) {
					editing = false;
					editor.setText("");
				} else {
					editor.handleInput(data);
				}
				refresh();
				return;
			}
			if (matchesKey(data, Key.up)) index = Math.max(0, index - 1);
			else if (matchesKey(data, Key.down)) index = Math.min(other, index + 1);
			else if (matchesKey(data, Key.enter)) {
				if (index === other) editing = true;
				else return finish({ kind: "chose", index: index + 1 });
			} else if (matchesKey(data, Key.escape)) return finish({ kind: "dismissed" });
			refresh();
		}

		function render(width: number): string[] {
			if (cached) return cached;
			const w = Math.max(1, width);
			const lines: string[] = [];
			const wrap = (prefix: string, text: string) => {
				const pw = visibleWidth(prefix);
				const parts = wrapTextWithAnsi(text, Math.max(1, w - pw));
				parts.forEach((part, i) => lines.push((i === 0 ? prefix : " ".repeat(pw)) + part));
			};
			lines.push(theme.fg("accent", "─".repeat(w)));
			wrap(" ", theme.fg("warning", banner(params, countdown, Date.now())));
			lines.push("");
			wrap(" ", theme.fg("text", params.question));
			lines.push("");
			options.forEach((opt, i) => {
				const selected = i === index;
				const mark = params.recommended === i + 1 ? " (recommended)" : "";
				const label = `${i + 1}. ${opt.label}${mark}${i === other && editing ? " ✎" : ""}`;
				wrap(selected ? theme.fg("accent", "> ") : "  ", theme.fg(selected ? "accent" : "text", label));
				if (opt.description) wrap("     ", theme.fg("muted", opt.description));
			});
			if (editing) {
				lines.push("");
				wrap(" ", theme.fg("muted", "Your answer:"));
				for (const line of editor.render(Math.max(1, w - 2))) lines.push(` ${line}`);
			}
			lines.push("");
			wrap(" ", theme.fg("dim", editing
				? "Enter to submit • Esc to go back"
				: "↑↓ navigate • Enter to select • Esc to close without answering"));
			lines.push(theme.fg("accent", "─".repeat(w)));
			cached = lines;
			return lines;
		}

		return {
			render,
			invalidate: () => {
				cached = undefined;
			},
			handleInput,
			dispose: () => clearInterval(timer),
		};
	})) ?? ({ kind: "no_ui" } as Outcome);   // custom() gives undefined outside a terminal
}
