/**
 * The chat drawn with pi's own components:
 * replies as Markdown with their thinking (AssistantMessageComponent), tool
 * calls as pi draws them, bash output and edit diffs among them
 * (ToolExecutionComponent with pi's renderers), compaction summaries. The
 * items come from logic.ts, every string in them already cleaned.
 *
 * The fence. The chat runs as root, so pi's code in it must read nothing the
 * agent can write. It is started with Node's permission model
 * (pi_bridge/chat.py): it may read only its own folder and pi's, so Node
 * refuses anything else. On top of that, nothing here asks pi to read:
 * - pi's edit renderer reads the file being edited for a preview of the diff
 *   once the arguments are complete; here it never is told they are
 *   (`argsComplete` false), so the diff comes from the tool's result alone;
 * - images are not drawn (`showImages` false);
 * - every component gets `/` as its working folder.
 * tests/test_chat_fence.py proves both, with canary files.
 *
 * The components' constructors are not a stable API: this is written for
 * pi 1.5.2, the image's version (deployment/pi/package-lock.json), and the
 * fence test runs only against that version.
 */

import { createRequire } from "node:module";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

import type { Item } from "./logic.ts";
import { lastAgentItem, messageTime, textOf } from "./logic.ts";

type Rec = Record<string, any>;

/** What a component is to pi-tui: rows of a given width. */
export interface Component {
	render(width: number): string[];
	invalidate(): void;
}

/** What a ToolExecutionComponent needs of the screen: a redraw. */
export interface Screen {
	requestRender(): void;
}

/** The parts of pi the chat uses, loaded from pi's package folder. */
export interface Pi {
	tui: any;
	theme: any;
	markdownTheme: any;
	AssistantMessageComponent: any;
	UserMessageComponent: any;
	ToolExecutionComponent: any;
	CompactionSummaryMessageComponent: any;
	/** How each built-in tool is drawn, by tool name, with the fence. */
	renderers: Record<string, Rec>;
}

/** pi's modules, by their place in pi 1.5.2's package. */
async function piModule(piDir: string, path: string): Promise<any> {
	return import(pathToFileURL(join(piDir, "dist", path)).href);
}

/**
 * pi's components and pi-tui, from pi's package folder (in the image,
 * /opt/pi/node_modules/@earendil-works/pi-coding-agent). pi-tui is the copy
 * pi itself resolves, so the chat and pi's components share it.
 */
export async function loadPi(piDir: string): Promise<Pi> {
	const tuiPath = createRequire(join(piDir, "package.json")).resolve("@earendil-works/pi-tui");
	const tui = await import(pathToFileURL(tuiPath).href);
	const themes = await piModule(piDir, "modes/interactive/theme/theme.js");
	themes.initTheme("dark");
	// pi's default keys, for the hints its components draw ("ctrl+o to expand"); made from
	// an empty set of the user's own, so no keybindings.json is read
	const keys = await piModule(piDir, "core/keybindings.js");
	tui.setKeybindings(new keys.KeybindingsManager({}));
	const [assistant, user, tool, compaction, renderers] = await Promise.all([
		piModule(piDir, "modes/interactive/components/assistant-message.js"),
		piModule(piDir, "modes/interactive/components/user-message.js"),
		piModule(piDir, "modes/interactive/components/tool-execution.js"),
		piModule(piDir, "modes/interactive/components/compaction-summary-message.js"),
		piModule(piDir, "core/tools/renderers/index.js"),
	]);
	return {
		tui,
		theme: themes.theme,
		markdownTheme: themes.getMarkdownTheme(),
		AssistantMessageComponent: assistant.AssistantMessageComponent,
		UserMessageComponent: user.UserMessageComponent,
		ToolExecutionComponent: tool.ToolExecutionComponent,
		CompactionSummaryMessageComponent: compaction.CompactionSummaryMessageComponent,
		renderers: fenced(renderers.createAllToolRenderers()),
	};
}

/** pi's renderers, but the edit renderer is never told its arguments are complete: no preview, so no read. */
export function fenced(renderers: Record<string, Rec>): Record<string, Rec> {
	const edit = renderers.edit;
	if (!edit?.renderCall) throw new Error("pi has no edit renderer: the chat is written for pi 1.5.2");
	return {
		...renderers,
		edit: { ...edit, renderCall: (args: unknown, theme: unknown, context: Rec) => edit.renderCall(args, theme, { ...context, argsComplete: false }) },
	};
}

// --- our own tools, drawn as pi draws its own -------------------------------------------------

/** lab-subagents' tools (agent-instructions/roles/: analyst.md is `analyze`, reviewer.md `review`). */
const SUBAGENT_TOOLS = new Set(["analyze", "review"]);
const STATE_ICON: Record<string, [string, string]> = {
	running: ["warning", "…"], done: ["success", "✓"], failed: ["error", "✗"],
};

function short(text: unknown, max: number): string {
	const line = String(text ?? "").replace(/\s+/g, " ").trim();
	return line.length > max ? `${line.slice(0, max - 1)}…` : line;
}

/** How ask_operator and the subagents are drawn: the question's header; each subagent running, done or failed. */
function ourRenderers(pi: Pi, name: string): Rec | undefined {
	const Text = pi.tui.Text;
	if (name === "ask_operator") {
		return {
			renderCall: (args: Rec, theme: any) =>
				new Text(theme.fg("toolTitle", theme.bold("ask_operator ")) + theme.fg("muted", String(args?.header ?? "")), 0, 0),
			renderResult: (result: Rec, _options: Rec, theme: any) => {
				// how the question ended, the first line the model read
				const answer = textOf(result.content).split("\n")[0].replace(/ \(Asked .*$/, "");
				return new Text(theme.fg("accent", answer), 0, 0);
			},
		};
	}
	if (SUBAGENT_TOOLS.has(name)) {
		return {
			renderCall: (args: Rec, theme: any) => {
				const tasks: Rec[] = Array.isArray(args?.tasks) ? args.tasks : [];
				let text = theme.fg("toolTitle", theme.bold(`${name} `)) + theme.fg("accent", `${tasks.length} task${tasks.length === 1 ? "" : "s"}`);
				for (const t of tasks.slice(0, 4)) text += `\n  ${theme.fg("dim", short(t?.task, 70))}`;
				if (tasks.length > 4) text += `\n  ${theme.fg("muted", `and ${tasks.length - 4} more`)}`;
				return new Text(text, 0, 0);
			},
			renderResult: (result: Rec, options: Rec, theme: any) => {
				const workers: Rec[] = Array.isArray(result.details?.workers) ? result.details.workers : [];
				if (workers.length === 0) return new Text(theme.fg("toolOutput", textOf(result.content)), 0, 0);
				const rows = workers.map((w, i) => {
					const [colour, icon] = STATE_ICON[w.state] ?? ["muted", "?"];
					let row = `${theme.fg(colour, icon)} ${theme.fg("accent", `${name} ${i + 1}`)} ${theme.fg("muted", String(w.state ?? ""))}` +
						`  ${theme.fg("dim", short(w.task, 60))}`;
					if (w.model) row += `\n  ${theme.fg("dim", String(w.model))}`;
					if (w.state === "failed") row += `\n  ${theme.fg("error", String(w.error ?? "failed"))}`;
					return row;
				});
				let text = rows.join("\n");
				if (options.expanded && !options.isPartial) text += `\n\n${theme.fg("toolOutput", textOf(result.content))}`;
				return new Text(text, 0, 0);
			},
		};
	}
	return undefined;    // pi's own fallback: the call's arguments, the result's text
}

// --- the drawing ---------------------------------------------------------------------------------

interface Drawn {
	/** One of pi's components; each kind has its own methods (updateContent, updateResult, setExpanded). */
	component: any;
	rev: number;
	/** For a tool call: what has been handed to its component already. */
	args?: Rec;
	started?: boolean;
	result?: Rec | null;
}

/**
 * The chat's items as pi's components, each made once and updated when its
 * item changes. Ctrl+T (thinking) and Ctrl+O (the tools' output) apply to
 * every component.
 */
export class Drawing {
	hideThinking = false;
	expanded = false;
	private drawn = new Map<Item, Drawn>();
	private readonly pi: Pi;
	private readonly screen: Screen;

	constructor(pi: Pi, screen: Screen) {
		this.pi = pi;
		this.screen = screen;
	}

	/** Every item's rows at this width, a blank row between them; the agent's latest reply ends with when it came. */
	render(items: readonly Item[], width: number): string[] {
		const rows: string[] = [];
		const seen = new Set<Item>();
		const stamped = lastAgentItem(items);
		for (const item of items) {
			seen.add(item);
			const drawn = this.component(item);
			const lines = drawn.render(width);
			if (lines.length === 0) continue;
			if (item.kind !== "tool" && rows.length > 0) rows.push("");    // pi's tool boxes bring their own space
			rows.push(...lines);
			if (item === stamped) rows.push(this.pi.theme.fg("dim", ` Agent, ${messageTime(stamped.message.timestamp, Date.now())}`));
		}
		for (const item of this.drawn.keys()) if (!seen.has(item)) this.drawn.delete(item);
		return rows;
	}

	toggleThinking(): void {
		this.hideThinking = !this.hideThinking;
		for (const [item, d] of this.drawn) if (item.kind === "agent") d.component.setHideThinkingBlock(this.hideThinking);
	}

	toggleExpanded(): void {
		this.expanded = !this.expanded;
		for (const [item, d] of this.drawn) if (item.kind === "tool" || item.kind === "compaction") d.component.setExpanded(this.expanded);
	}

	/** The item's component, made or brought up to date. */
	private component(item: Item): any {
		let d = this.drawn.get(item);
		if (!d) {
			d = { component: this.make(item), rev: item.rev };
			this.drawn.set(item, d);
			if (item.kind === "tool") this.updateTool(item, d);
		} else if (d.rev !== item.rev) {
			d.rev = item.rev;
			if (item.kind === "agent") d.component.updateContent(item.message, item.streaming);
			else if (item.kind === "tool") this.updateTool(item, d);
			else {
				d = { component: this.make(item), rev: item.rev };    // a line of text: made again
				this.drawn.set(item, d);
			}
		}
		return d.component;
	}

	private make(item: Item): any {
		const { pi } = this;
		switch (item.kind) {
			case "you":
				return new pi.UserMessageComponent(item.text, pi.markdownTheme);
			case "agent": {
				const c = new pi.AssistantMessageComponent(undefined, this.hideThinking, pi.markdownTheme);
				c.updateContent(item.message, item.streaming);
				return c;
			}
			case "tool": {
				const renderers = pi.renderers[item.name] ?? ourRenderers(pi, item.name);
				const c = new pi.ToolExecutionComponent(item.name, item.id, item.args, { showImages: false }, renderers, this.screen, "/");
				c.setExpanded(this.expanded);
				return c;
			}
			case "compaction": {
				const message = { role: "compactionSummary", summary: item.summary, tokensBefore: item.tokensBefore, timestamp: 0 };
				const c = new pi.CompactionSummaryMessageComponent(message, pi.markdownTheme);
				c.setExpanded(this.expanded);
				return c;
			}
			case "info":
				return new pi.tui.Text(pi.theme.fg("dim", item.text), 0, 0);
			case "error":
				return new pi.tui.Text(pi.theme.fg("error", item.text), 0, 0);
		}
	}

	/** Hand a tool call's arguments, start and result to its component, each when it changes. */
	private updateTool(item: Extract<Item, { kind: "tool" }>, d: Drawn): void {
		const c = d.component;
		if (d.args !== item.args) {
			if (d.args !== undefined) c.updateArgs(item.args);
			d.args = item.args;
		}
		if (item.started && !d.started) {
			c.markExecutionStarted();
			d.started = true;
		}
		if (item.result && d.result !== item.result) {
			c.updateResult({ content: Array.isArray(item.result.content) ? item.result.content : [],
				details: item.result.details, isError: item.isError }, item.partial);
			d.result = item.result;
		}
	}
}
