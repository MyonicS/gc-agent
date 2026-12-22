/**
 * A new campaign's Options: the lab's start model, shown,
 * and another listed model or thinking level picked before the first
 * message. The names and levels come from the backend (`/api/models`).
 */

export interface Models {
	start: string | null;                       // the lab's default: a new campaign's model unless one is picked
	test: string | null;                        // the model for checks and trials
	thinking: Record<string, string | null>;    // a model's name -> its thinking level (null: none)
	backends?: Record<string, string>;          // a model's name -> its backend's name
	roles?: Record<string, string>;             // a subagent's role -> its model (models.toml's [roles], lab-wide)
	labels?: Record<string, string>;            // a model's name -> how the page names it ("GLM-5.3-flash"), if it has a label
}

/** How the page names a model: its label in models.toml, or its short name. The journal keeps the short name. */
export function modelName(models: Models | null | undefined, id: string): string {
	return models?.labels?.[id] ?? id;
}

/** pi's levels, as models.toml takes them (lab_agent_gate.llm_config.THINKING). */
export const LEVELS = ["off", "minimal", "low", "medium", "high", "xhigh", "max"];

/**
 * What the form sends: a model only if it isn't the start model, a level
 * only if the model takes one and it isn't the model's own. Nothing picked:
 * nothing sent, and pi starts as models.toml says.
 */
export function optionsToSend(models: Models, model: string | null, level: string | null): { model?: string; thinking?: string } {
	const out: { model?: string; thinking?: string } = {};
	const chosen = model ?? models.start;
	if (chosen === null || !(chosen in models.thinking)) return out;
	if (chosen !== models.start) out.model = chosen;
	const own = models.thinking[chosen];
	if (own !== null && level !== null && level !== own && LEVELS.includes(level)) out.thinking = level;
	return out;
}

/** What each model is for, as the lab's settings say it. */
export function modelNote(models: Models, m: string): string {
	if (m === models.start && m === models.test) return "the lab's default, and the test model";
	if (m === models.start) return "the lab's default";
	if (m === models.test) return "the test model, for checks and trials";
	return "";
}

/** A backend the LLM proxy has marked down (its flag, as watch.py reads it); `backend` null: one it can't name. */
export interface Down {
	backend: string | null;
	since: string | null;
	failures: number | null;
	reason: string;
}

/**
 * The outage a chat on `model` shows: its own backend's, or one that names no
 * backend; any, when the page doesn't know the model's backend (an outage is
 * never hidden for want of knowing). Null: the chat's model can be reached.
 */
export function chatDown(down: Down[] | null | undefined, models: Models | null, model: string | null | undefined): Down | null {
	if (!down?.length) return null;
	const backend = model ? models?.backends?.[model] : undefined;
	return down.find((d) => backend === undefined || d.backend === null || d.backend === backend) ?? null;
}

/**
 * "The model can't be reached: glm, through institute, no answer since 14:02 (3
 * failures in a row: connection refused). Plans keep running." Without a
 * backend's name: "The model can't be reached, no answer since 14:02 (...)".
 */
export function chatDownLine(d: Down, model: string | null | undefined, clock: (iso: string | null) => string): string {
	const which = d.backend ? `: ${model ? `${model}, through ` : ""}${d.backend},` : ",";
	const why = [d.failures ? `${d.failures} failure${d.failures === 1 ? "" : "s"} in a row` : "", d.reason].filter(Boolean).join(": ");
	return `The model can't be reached${which} no answer since ${clock(d.since) || "?"}${why ? ` (${why})` : ""}. Plans keep running.`;
}

/**
 * A setup's line, every backend down: "the model can't be reached: institute since
 * 14:02, anthropic since 14:05"; "the model can't be reached since 14:02"
 * when the flag names none.
 */
export function setupDownLine(down: Down[] | null | undefined, clock: (iso: string | null) => string): string | null {
	if (!down?.length) return null;
	const at = (d: Down) => clock(d.since) || "?";
	const named = down.filter((d) => d.backend);
	if (!named.length) return `the model can't be reached since ${at(down[0])}`;
	const unnamed = down.length - named.length;
	return `the model can't be reached: ${named.map((d) => `${d.backend} since ${at(d)}`).join(", ")}`
		+ (unnamed ? `, and ${unnamed === 1 ? "a backend" : `${unnamed} backends`} not named` : "");
}

/** "GLM-5.3-flash", "Opus 5.5, thinking high": a model as the picker shows it, by its label if it has one. */
export function modelLine(id: string | null | undefined, level: string | null | undefined, models?: Models | null): string {
	if (!id) return "";
	const name = modelName(models, id);
	return level && level !== "off" ? `${name}, thinking ${level}` : name;
}
