/**
 * lab-subagents — pi extension: one tool per kind of subagent, each kind one
 * file, agent-instructions/roles/<name>.md, in the format of pi's agent
 * files (`analyst.md`: the `analyze` tool; `reviewer.md`: `review`).
 *
 * The agent hands out independent tasks (up to 8 analyses of existing data,
 * one run or chromatogram each, say); each runs as its own `pi -p` process,
 * all at once, and only their summaries come back, so the agent's context
 * stays small. Adapted from pi 0.85.1's examples/extensions/subagent (MIT).
 *
 * A subagent has only its kind's tools (an analyst: read, grep, find, ls and
 * bash): no extensions (so no ask_operator and no subagents of its own), no
 * AGENTS.md, no skills but the GC's description; its kind's instructions
 * (the file's body) say what it may do. That is an
 * instruction, not a fence: a subagent runs in the same container as the
 * agent, and the gateway refuses what it must either way.
 *
 * Its model is the one models.toml's [roles] names for its kind, at that
 * model's thinking level (LAB_AGENT_GATE_MODELS), never the agent's current
 * model: the agent does not pick it (docs/agentic_GC_multi_model.md §8). The
 * one exception: a chat on models.toml's `test` model runs its subagents on
 * `test`, decided at each call from the chat's model then (subagentModelFor).
 * A kind without a model is not registered;
 * every file is checked all the same.
 * It is killed after its kind's timeout, or when the agent's call is aborted.
 * The display shows what each one used (turns, tokens, model), as pi's
 * example does.
 *
 * CLI flags and JSON output verified against pi 0.85.1 docs/usage.md, json.md,
 * and against 1.1.0 and 1.5.2 (cli.md, json.md; a system message now has its own
 * message_end, which every reader here skips: they read assistant messages).
 */

import { spawn } from "node:child_process";
import { readdirSync, readFileSync } from "node:fs";
import { type ExtensionAPI, parseFrontmatter } from "@earendil-works/pi-coding-agent";
import { Text } from "@earendil-works/pi-tui";
import { Type } from "typebox";

import {
	callLines, childArgs, finalText, finish, handleLine, invalid, type Kind, kindFrom, newWorker, onAbort,
	parseModels, type Progress, progressOf, resultText, sessionsFolder, stopChild, subagentModel, subagentModelFor,
	throttle, usageLine, type Worker, type Models,
} from "./engine.ts";

// A running call's update shows each worker's progress (engine.ts, Progress);
// its result, the whole workers.
interface Details {
	workers: (Worker | Progress)[];
}

// At most one update a second while subagents stream; one at once when a worker ends.
const UPDATE_MS = 1000;

const SCRATCH = process.env.LAB_AGENT_GATE_SCRATCH ?? "/scratch";
// the kinds' instructions, from the image's read-only repo (dev/local_agent.sh points elsewhere)
const ROLES_DIR = process.env.LAB_AGENT_GATE_ROLES_DIR ?? "/opt/gc-agent/agent-instructions/roles";
// the GC's description, as the agent gets it: the setup's folder, bound read only (deployment/compose.yaml)
const INSTRUMENT = process.env.LAB_AGENT_GATE_INSTRUMENT;
const SKILL = INSTRUMENT ? `/setups/${INSTRUMENT}/gc` : undefined;

/** Every kind in ROLES_DIR; a file that is not exactly a kind stops the extension. */
function loadKinds(): Kind[] {
	const kinds = readdirSync(ROLES_DIR).filter((f) => f.endsWith(".md")).sort().map((f) => {
		const path = `${ROLES_DIR}/${f}`;
		const { frontmatter, body } = parseFrontmatter<Record<string, unknown>>(readFileSync(path, "utf8"));
		return kindFrom(path, frontmatter, body);
	});
	const tools = kinds.map((k) => k.tool);
	const twice = tools.find((t, i) => tools.indexOf(t) !== i);
	if (twice) throw new Error(`${ROLES_DIR}: two kinds have the tool ${twice}`);
	return kinds;
}

function runWorker(kind: Kind, w: Worker, cwd: string, sessionDir: string, model: string,
	thinking: string | undefined, signal: AbortSignal | undefined,
	update: { soon: () => void; now: () => void }): Promise<void> {
	return new Promise((resolve) => {
		if (signal?.aborted) {     // the call was aborted before this one started: start nothing
			w.error = "aborted";
			finish(kind, w, 1, false);
			update.now();
			resolve();
			return;
		}
		const proc = spawn("pi", childArgs(kind, w.task, sessionDir, SKILL, model, thinking),
			{ cwd, stdio: ["ignore", "pipe", "pipe"] });
		let buffer = "";
		let timedOut = false;
		const kill = () => stopChild(proc);
		const timer = setTimeout(() => { timedOut = true; kill(); }, kind.timeoutMs);
		const forgetAbort = onAbort(signal, kill);

		proc.stdout.on("data", (data) => {
			buffer += data.toString();
			const lines = buffer.split("\n");
			buffer = lines.pop() ?? "";
			for (const line of lines) handleLine(w, line);
			update.soon();
		});
		proc.stderr.on("data", (data) => { w.stderr = (w.stderr + data.toString()).slice(-4000); });
		const done = (code: number) => {
			clearTimeout(timer);
			forgetAbort();
			handleLine(w, buffer);
			buffer = "";
			if (signal?.aborted && !w.error) w.error = "aborted";
			finish(kind, w, code, timedOut);
			update.now();
			resolve();
		};
		proc.on("close", (code) => done(code ?? 1));
		proc.on("error", (e) => { w.stderr += String(e); done(1); });
	});
}

function register(pi: ExtensionAPI, kind: Kind, view: Models) {
	const Params = Type.Object({
		tasks: Type.Array(
			Type.Object({ task: Type.String({ description: kind.taskDescription }) }),
			{ minItems: 1, maxItems: kind.maxTasks, description: kind.maxTasks === 1 ? "one task" : `1-${kind.maxTasks} independent ${kind.work}, all run at once` },
		),
	});

	pi.registerTool({
		name: kind.tool,
		label: kind.label,
		description: kind.description,
		promptSnippet: kind.promptSnippet,
		promptGuidelines: kind.promptGuidelines,
		parameters: Params,
		executionMode: "sequential",

		async execute(_toolCallId, raw, signal, onUpdate, ctx) {
			const tasks = (raw as { tasks: { task: string }[] }).tasks;
			const problem = invalid(kind, tasks);
			if (problem) {
				return { content: [{ type: "text", text: `Error: ${problem}` }], details: { workers: [] } as Details };
			}
			const sessionDir = sessionsFolder(SCRATCH, process.env.LAB_AGENT_GATE_CAMPAIGN, kind);
			if (!sessionDir) {
				return { content: [{ type: "text", text: "Error: LAB_AGENT_GATE_CAMPAIGN is not a campaign's name" }],
					details: { workers: [] } as Details };
			}
			// decided now, from the chat's model at this moment: a chat on `test` runs them on `test`
			const { model, thinking } = subagentModelFor(view, kind.name, ctx.model)!;
			const workers = tasks.map((t) => newWorker(t.task));
			const update = throttle(() => {
				const running = workers.filter((w) => w.state === "running").length;
				onUpdate?.({
					content: [{ type: "text", text: `${workers.length - running}/${workers.length} done, ${running} running` }],
					details: { workers: workers.map(progressOf) } as Details,
				});
			}, UPDATE_MS);
			try {
				await Promise.all(workers.map((w) => runWorker(kind, w, ctx.cwd, sessionDir, model, thinking, signal, update)));
			} finally {
				update.cancel();
			}
			return { content: [{ type: "text", text: resultText(kind, workers) }], details: { workers } as Details };
		},

		renderCall(args, theme) {
			const tasks: { task: string }[] = args.tasks ?? [];
			let text = theme.fg("toolTitle", theme.bold(`${kind.tool} `)) + theme.fg("accent", `${tasks.length} task(s)`);
			for (const t of tasks.slice(0, 4)) {
				const preview = t.task.length > 70 ? `${t.task.slice(0, 70)}...` : t.task;
				text += `\n  ${theme.fg("dim", preview)}`;
			}
			if (tasks.length > 4) text += `\n  ${theme.fg("muted", `... +${tasks.length - 4} more`)}`;
			return new Text(text, 0, 0);
		},

		renderResult(result, { expanded }, theme) {
			const workers = (result.details as Details | undefined)?.workers ?? [];
			if (workers.length === 0) {
				const first = result.content[0];
				return new Text(first?.type === "text" ? first.text : "", 0, 0);
			}
			const icon = { running: theme.fg("warning", "…"), done: theme.fg("success", "✓"), failed: theme.fg("error", "✗") };
			let text = "";
			workers.forEach((w, i) => {
				text += `${i ? "\n\n" : ""}${icon[w.state]} ${theme.fg("accent", `${kind.name} ${i + 1}`)} ` +
					theme.fg("dim", w.task.length > 60 ? `${w.task.slice(0, 60)}...` : w.task);
				const calls = "messages" in w ? callLines(w) : w.calls;    // a result's worker, or a running one's progress
				for (const c of expanded ? calls : calls.slice(-3))
					text += `\n  ${theme.fg("muted", "→ ")}${theme.fg("toolOutput", `${c.name} ${c.line.slice(0, 70)}`)}`;
				const used = usageLine(w);
				if (used) text += `\n  ${theme.fg("dim", used)}`;
				if (w.state === "failed") text += `\n  ${theme.fg("error", w.error ?? "failed")}`;
				else if (expanded && w.state === "done" && "messages" in w) text += `\n${theme.fg("toolOutput", finalText(w))}`;
			});
			if (!expanded) text += `\n${theme.fg("muted", "(Ctrl+O to expand)")}`;
			return new Text(text, 0, 0);
		},
	});
}

export default function (pi: ExtensionAPI) {
	const view = parseModels(process.env.LAB_AGENT_GATE_MODELS);
	const kinds = loadKinds();
	for (const role of Object.keys(view.roles))
		if (!kinds.some((k) => k.name === role)) throw new Error(`[roles] names ${role}, but ${ROLES_DIR} has no ${role}.md`);
	for (const kind of kinds)
		if (subagentModel(view, kind.name)) register(pi, kind, view);
}
