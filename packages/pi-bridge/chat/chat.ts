/**
 * pi-bridge chat: a chat in the terminal, attached to pi-bridge as the
 * browser is. Adapted from pi 1.1.0's
 * examples/rpc-extension-ui.ts (MIT, the pi authors): that example starts its
 * own pi; this one connects to the bridge's socket, and pi runs on after it
 * quits. Any number of chats can be open at once; a question can be answered
 * from any of them, and the first answer wins. The chat so far is drawn with
 * pi's own components (draw.ts).
 *
 * Started by `pi-bridge chat` (pi_bridge/chat.py), never directly: it runs as
 * root in the agent's container, so chat.py starts it in `/`, with HOME on a
 * new empty folder, a short environment, and Node's permission model: it may
 * read only its own folder and pi's, and nothing the agent can write.
 * Everything it draws from the bridge is cleaned first (logic.ts,
 * receiveLine); the colours are its own.
 *
 *   node chat.ts --socket /run/pi-bridge/bridge.sock --by operator --pi DIR
 *
 * DIR is pi's package folder (@earendil-works/pi-coding-agent). The screen is
 * built on pi-tui's Container, Input, SelectList, ProcessTerminal and
 * TuiMainScreen, as the example is (1.1.0; 1.5.2 only adds to them).
 */

import { createConnection, type Socket } from "node:net";
import { StringDecoder } from "node:string_decoder";
import { parseArgs } from "node:util";

import { type Component, Drawing, loadPi } from "./draw.ts";
import { type Bottom, type Card, type CardKey, ChatModel, type Choice, type Entry } from "./logic.ts";

const GREEN = "\x1b[32m";
const YELLOW = "\x1b[33m";
const MAGENTA = "\x1b[35m";
const DIM = "\x1b[2m";
const BOLD = "\x1b[1m";
const RESET = "\x1b[0m";

/** The rows of the chat kept on screen; older ones are in the terminal's scrollback. */
const MAX_ROWS = 1000;

function connect(path: string): Promise<Socket> {
	return new Promise((resolve, reject) => {
		const socket = createConnection(path);
		socket.once("connect", () => resolve(socket));
		socket.once("error", reject);
	});
}

async function main(): Promise<void> {
	const { values } = parseArgs({
		options: {
			socket: { type: "string", default: "/run/pi-bridge/bridge.sock" },
			by: { type: "string", default: "operator" },
			pi: { type: "string" },
		},
	});
	if (!values.pi) throw new Error("--pi is needed: pi's package folder");
	const pi = await loadPi(values.pi);
	const lib = pi.tui;
	const socket = await connect(values.socket);

	const model = new ChatModel(values.by, (record) => socket.write(`${JSON.stringify(record)}\n`));
	const ui = new lib.TuiMainScreen(new lib.ProcessTerminal());
	const drawing = new Drawing(pi, ui);

	/** Text in rows of at most `width`: the prefix on the first, its width in spaces on the rest. */
	function block(prefix: string, text: string, style: string, width: number): string[] {
		const indent = lib.visibleWidth(prefix);
		const rows: string[] = [];
		for (const paragraph of text.split("\n")) {
			const wrapped = paragraph ? lib.wrapTextWithAnsi(paragraph, Math.max(1, width - indent)) : [""];
			for (const part of wrapped) {
				const lead = rows.length === 0 ? prefix : " ".repeat(indent);
				rows.push(lib.truncateToWidth(`${lead}${style}${part}${RESET}`, width));
			}
		}
		return rows;
	}

	// ---- the chat so far, pi's components; the status and the footer ----------------------

	const output: Component = {
		render: (width) => drawing.render(model.items, width).slice(-MAX_ROWS),
		invalidate() {},
	};

	const status: Component = {
		render(width) {
			const what = model.compacting ? "pi is compacting the chat."
				: model.streaming ? "The agent is working: Enter steers, Esc aborts."
				: `Answering as ${values.by}. /help for the keys and commands.`;
			const footer = model.footer();
			return ["", lib.truncateToWidth(`${DIM}${what}${RESET}`, width),
				...(footer ? [lib.truncateToWidth(`${DIM}${footer}${RESET}`, width)] : [])];
		},
		invalidate() {},
	};

	// ---- the bottom: the prompt, a question, a list, a line to type --------------------------

	const promptInput = new lib.Input();
	promptInput.onSubmit = (value) => {
		promptInput.setValue("");
		if (model.submit(value) === "quit") quit();
		refresh();
	};
	promptInput.onEscape = () => {
		model.escape();
		refresh();
	};
	const prompt: Component = {
		render: (width) => [`${GREEN}${BOLD}You:${RESET}`, ...promptInput.render(width)],
		handleInput: (data) => promptInput.handleInput(data),
		invalidate: () => promptInput.invalidate(),
	};

	const KEYS: [string, CardKey][] = [[lib.Key.up, "up"], [lib.Key.down, "down"], [lib.Key.enter, "enter"], [lib.Key.escape, "escape"]];

	function cardView(card: Card): Component {
		const answer = new lib.Input();
		answer.onSubmit = (value) => {
			model.cardWrite(card, value);
			answer.setValue("");
			refresh();
		};
		return {
			render(width) {
				const rows = [`${MAGENTA}${"─".repeat(width)}${RESET}`];
				rows.push(...block(" ", model.cardBanner(card), YELLOW, width), "");
				rows.push(...block(" ", card.ask.question, "", width), "");
				model.cardOptions(card).forEach((option, i) => {
					const selected = i === card.index;
					const mark = card.ask.recommended === i + 1 ? " (recommended)" : "";
					rows.push(...block(selected ? `${MAGENTA}> ` : "  ", `${i + 1}. ${option.label}${mark}`, selected ? MAGENTA : "", width));
					if (option.description) rows.push(...block("     ", option.description, DIM, width));
				});
				if (card.editing) {
					answer.focused = true;
					rows.push("", ...block(" ", "Your answer:", DIM, width), ...answer.render(Math.max(1, width - 1)).map((r) => ` ${r}`));
				}
				const hint = card.editing ? "Enter to send • Esc to go back"
					: "↑↓ choose • Enter to answer • Esc to close without answering";
				rows.push("", ...block(" ", hint, DIM, width), `${MAGENTA}${"─".repeat(width)}${RESET}`);
				return rows;
			},
			handleInput(data) {
				const key = KEYS.find(([id]) => lib.matchesKey(data, id))?.[1] ?? "other";
				if (card.editing && key !== "escape") {
					model.cardKey(card, "other");      // any key stops the clock
					answer.handleInput(data);
				} else {
					model.cardKey(card, key);
				}
				refresh();
			},
			invalidate: () => answer.invalidate(),
		};
	}

	function choiceView(choice: Choice): Component {
		const list = new lib.SelectList(choice.items, Math.min(choice.items.length, 10), {
			selectedPrefix: (t) => `${MAGENTA}${t}${RESET}`,
			selectedText: (t) => `${MAGENTA}${t}${RESET}`,
			description: (t) => `${DIM}${t}${RESET}`,
			scrollInfo: (t) => `${DIM}${t}${RESET}`,
			noMatch: (t) => `${YELLOW}${t}${RESET}`,
		});
		list.onSelect = (item) => {
			choice.choose(item.value);
			refresh();
		};
		list.onCancel = () => {
			choice.choose(undefined);
			refresh();
		};
		return {
			render: (width) => [...block("", choice.title, `${MAGENTA}${BOLD}`, width), ...list.render(width),
				`${DIM}↑↓ choose • Enter to select • Esc to cancel${RESET}`],
			handleInput: (data) => list.handleInput(data),
			invalidate: () => list.invalidate(),
		};
	}

	function entryView(entry: Entry): Component {
		const input = new lib.Input();
		input.setValue(entry.prefill);
		input.onSubmit = (value) => {
			entry.submit(value);
			refresh();
		};
		input.onEscape = () => {
			entry.submit(undefined);
			refresh();
		};
		return {
			render: (width) => [...block("", entry.title, `${MAGENTA}${BOLD}`, width), ...input.render(width),
				`${DIM}Enter to send • Esc to cancel${RESET}`],
			handleInput: (data) => input.handleInput(data),
			invalidate: () => input.invalidate(),
		};
	}

	// ---- drawing -----------------------------------------------------------------------------

	const root = new lib.Container();
	ui.addChild(root);
	let shown: unknown = null;           // what the bottom shows now: a card, a list, an entry or "prompt"

	/** After every change: the bottom swapped if what it shows changed, then a redraw. */
	function refresh(): void {
		const bottom: Bottom = model.bottom();
		const what = bottom.kind === "card" ? bottom.card : bottom.kind === "choice" ? bottom.choice
			: bottom.kind === "entry" ? bottom.entry : "prompt";
		if (what !== shown) {
			shown = what;
			const view = bottom.kind === "card" ? cardView(bottom.card) : bottom.kind === "choice" ? choiceView(bottom.choice)
				: bottom.kind === "entry" ? entryView(bottom.entry) : prompt;
			root.clear();
			root.addChild(output);
			root.addChild(status);
			root.addChild(view);
			ui.setFocus(bottom.kind === "prompt" ? promptInput : view);
		}
		ui.requestRender();
	}

	function quit(code = 0, message?: string): never {
		ui.stop();
		socket.destroy();
		if (message) console.error(message);
		process.exit(code);
	}

	// ctrl+c and ctrl+d close the chat from anywhere; pi runs on. ctrl+t shows or hides the
	// thinking, ctrl+o opens or folds the tools' output, as in pi's own TUI. A terminal with
	// the kitty keyboard protocol also reports a key's release and its repeats, and listeners
	// get them all: a toggle acts on the press alone, or a release would toggle it back
	ui.addInputListener((data: string) => {
		if (lib.isKeyRelease(data) || lib.isKeyRepeat(data)) return undefined;
		if (lib.matchesKey(data, "ctrl+c") || lib.matchesKey(data, "ctrl+d")) quit();
		if (lib.matchesKey(data, "ctrl+t")) drawing.toggleThinking();
		else if (lib.matchesKey(data, "ctrl+o")) drawing.toggleExpanded();
		else return undefined;
		ui.requestRender();
		return { consume: true };
	});

	// the countdown on a timed question, and the tools' timers, once a second
	setInterval(() => {
		const bottom = model.bottom();
		if (model.streaming || model.compacting || (bottom.kind === "card" && bottom.card.deadline !== null)) ui.requestRender();
	}, 1000);

	// ---- the bridge ----------------------------------------------------------------------------

	// split on LF only, as pi's own records are (docs/json.md, "Framing")
	const decoder = new StringDecoder("utf8");
	let buffer = "";
	socket.on("data", (chunk: Buffer) => {
		buffer += decoder.write(chunk);
		let end: number;
		while ((end = buffer.indexOf("\n")) !== -1) {
			const line = buffer.slice(0, end);
			buffer = buffer.slice(end + 1);
			model.receiveLine(line.endsWith("\r") ? line.slice(0, -1) : line);
		}
		refresh();
	});
	socket.on("close", () => quit(1, "pi-bridge chat: the bridge closed the connection"));
	socket.on("error", (e) => quit(1, `pi-bridge chat: ${e.message}`));

	refresh();
	ui.start();
}

main().catch((e) => {
	console.error(`pi-bridge chat: ${e instanceof Error ? e.message : e}`);
	process.exit(1);
});
