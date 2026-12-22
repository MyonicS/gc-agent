/**
 * How the sidebar names a campaign's chats: a title from the first
 * message, cut at a word; when each was last active; the model it ran on,
 * from the campaign's record. Plain TypeScript, tested with `node --test`.
 */

const TITLE = 48;      // characters, before the cut
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "Ask me a timed question with ask_operator…": the first message on one line, cut at a word. */
export function chatTitle(firstMessage: string | null | undefined): string {
	const text = (firstMessage ?? "").split(/\s+/).join(" ").trim();
	if (!text) return "a chat with no message yet";
	if (text.length <= TITLE) return text;
	const cut = text.slice(0, TITLE);
	const space = cut.lastIndexOf(" ");
	return `${(space > TITLE / 2 ? cut.slice(0, space) : cut).replace(/[\s,.;:]+$/, "")}…`;
}

const two = (n: number) => String(n).padStart(2, "0");

/** "16:24" today, "15 Nov, 16:24" before; `modified` in seconds, as the backend lists it. */
export function lastActive(modified: number, now: number): string {
	const d = new Date(modified * 1000);
	const today = new Date(now);
	const time = `${two(d.getHours())}:${two(d.getMinutes())}`;
	const sameDay = d.getFullYear() === today.getFullYear() && d.getMonth() === today.getMonth() && d.getDate() === today.getDate();
	if (sameDay) return time;
	const year = d.getFullYear() === today.getFullYear() ? "" : ` ${d.getFullYear()}`;
	return `${d.getDate()} ${MONTHS[d.getMonth()]}${year}, ${time}`;
}

/** Each chat's model, by its session file's name, from the campaign record's `sessions`. */
export function modelsOf(record: { sessions?: { file?: string; model?: string | null }[] } | null): Record<string, string> {
	const out: Record<string, string> = {};
	for (const s of record?.sessions ?? []) {
		const name = s.file?.split("/").pop();
		if (name && s.model) out[name] = s.model;
	}
	return out;
}
