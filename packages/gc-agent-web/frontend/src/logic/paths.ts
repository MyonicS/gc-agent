/** Paths inside a campaign's folder, as a document links them. */

/** `rel` from the folder of `from` (both inside the campaign folder); null
 * for anything that leaves it, an absolute path or a web address. */
export function resolve(from: string, rel: string): string | null {
	if (!rel || /^[a-z][a-z0-9+.-]*:/i.test(rel) || rel.startsWith("//") || rel.startsWith("/")) return null;
	let clean = rel.split("#")[0].split("?")[0];
	try {
		clean = decodeURIComponent(clean);       // Markdown gives a space or an ö percent-encoded
	} catch { /* a % that is only a %: as written */ }
	if (!clean) return null;
	const parts = from.split("/").slice(0, -1);
	for (const p of clean.split("/")) {
		if (p === "" || p === ".") continue;
		if (p === "..") {
			if (!parts.length) return null;
			parts.pop();
		} else parts.push(p);
	}
	return parts.length ? parts.join("/") : null;
}

/** A web address: shown as text, never something to click. */
export function isWebAddress(url: string): boolean {
	return /^[a-z][a-z0-9+.-]*:/i.test(url) || url.startsWith("//");
}
