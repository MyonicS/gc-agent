/**
 * The message box's slash commands: `/new`, `/compact [what to keep]`,
 * `/model <name> [thinking level]`, and the list shown as you type `/`.
 * A known command runs; anything else that starts with "/" (a path) is a
 * message. Plain TypeScript, tested with `node --test`.
 */
import { LEVELS, modelName, modelNote, type Models } from "./models.ts";

export const COMMANDS = [
	{ name: "new", args: "", help: "a new chat in this campaign, on this chat's model" },
	{ name: "compact", args: "[what to keep]", help: "compact the context now" },
	{ name: "model", args: "<name> [thinking level]", help: "the chat's model, from the next turn on" },
];

export type Command =
	| { kind: "new" }
	| { kind: "compact"; instructions: string }
	| { kind: "model"; model: string; level: string | null }
	| { kind: "refused"; reason: string };

/** The command the text is, or null: not a command, it goes to the agent as a message. */
export function parseCommand(text: string, models: Models | null): Command | null {
	const m = /^\/([a-z]+)(?:\s+([\s\S]*))?$/.exec(text.trim());
	if (!m || !COMMANDS.some((c) => c.name === m[1])) return null;
	const args = (m[2] ?? "").trim();
	switch (m[1]) {
		case "new":
			return args ? { kind: "refused", reason: "/new takes nothing after it" } : { kind: "new" };
		case "compact":
			return { kind: "compact", instructions: args };
		default: {
			const names = models ? Object.keys(models.thinking) : [];
			const [model, level, ...rest] = args ? args.split(/\s+/) : [];
			if (!model) return { kind: "refused", reason: `name a model: /model ${names[0] ?? "glm"} (the models: ${names.join(", ")})` };
			if (!models || !(model in models.thinking)) return { kind: "refused", reason: `no model ${model}; the models: ${names.join(", ")}` };
			if (rest.length) return { kind: "refused", reason: "/model takes a model's name and, at most, a thinking level" };
			if (level !== undefined) {
				if (models.thinking[model] === null) return { kind: "refused", reason: `${model} has no thinking level` };
				if (!LEVELS.includes(level)) return { kind: "refused", reason: `no thinking level ${level}; the levels: ${LEVELS.join(", ")}` };
			}
			return { kind: "model", model, level: level ?? null };
		}
	}
}

export interface Suggestion {
	insert: string;      // the box's text when it is chosen
	label: string;
	hint: string;
}

/** What to offer while a command is typed: the commands, then the models, then the levels. */
export function suggestions(text: string, models: Models | null): Suggestion[] {
	if (!text.startsWith("/") || text.includes("\n")) return [];
	let m: RegExpExecArray | null;
	let out: Suggestion[] = [];
	if ((m = /^\/(\S*)$/.exec(text))) {
		out = COMMANDS.filter((c) => c.name.startsWith(m![1]))
			.map((c) => ({ insert: `/${c.name}${c.args ? " " : ""}`, label: `/${c.name}${c.args ? ` ${c.args}` : ""}`, hint: c.help }));
	} else if (models && (m = /^\/model\s+(\S*)$/.exec(text))) {
		out = Object.keys(models.thinking).filter((n) => n.startsWith(m![1]))
			.map((n) => ({ insert: `/model ${n}${models.thinking[n] ? " " : ""}`, label: n,
				hint: [modelName(models, n) !== n ? modelName(models, n) : "", modelNote(models, n)].filter(Boolean).join(", ") }));
	} else if (models && (m = /^\/model\s+(\S+)\s+(\S*)$/.exec(text)) && models.thinking[m[1]]) {
		const own = models.thinking[m[1]];
		out = LEVELS.filter((l) => l.startsWith(m![2]))
			.map((l) => ({ insert: `/model ${m![1]} ${l}`, label: l, hint: l === own ? `${m![1]}'s own level` : "" }));
	}
	// typed in full already ("/new", "/model glm" even with glm-or on offer): nothing offered, Enter runs it
	return out.some((s) => s.insert.trim() === text.trim()) ? [] : out;
}
