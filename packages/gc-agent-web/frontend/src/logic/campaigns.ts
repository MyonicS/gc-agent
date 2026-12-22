/**
 * A new campaign's folder name (its slug), as the backend will make it from
 * the name (lab_agent_gate.campaigns.make_slug): the date, then the name's
 * words in plain ASCII, lowercased, at most SLUG_MAX characters, cut at a
 * word. The backend adds "-2" if the slug is taken; this preview doesn't
 * know that. Plain TypeScript, tested with `node --test`.
 */

const SLUG_MAX = 48;      // campaigns.SLUG_MAX

/** The words of a text in ASCII letters and digits, lowercased; accents dropped (Ölen: olen). */
export function slugWords(text: string): string[] {
	const plain = text.normalize("NFKD").replace(/[^\x00-\x7f]/g, "").toLowerCase();
	return plain.match(/[a-z0-9]+/g) ?? [];
}

/** "2026-11-16-co-co2-split"; null while the name has no usable word (the backend then adds the time). */
export function slugPreview(name: string, now: Date): string | null {
	const two = (n: number) => String(n).padStart(2, "0");
	const date = `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
	let base = date;
	for (const word of slugWords(name)) {
		const longer = `${base}-${word}`;
		if (longer.length > SLUG_MAX) {
			if (base === date) base = longer.slice(0, SLUG_MAX);
			break;
		}
		base = longer;
	}
	return base === date ? null : base;
}
