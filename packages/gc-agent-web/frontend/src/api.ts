/**
 * The backend's routes. Reads are GET; every action is a POST, which the
 * browser sends with this page's Origin (the backend refuses any other).
 * The name is never sent: Caddy sets it.
 */

export class ApiError extends Error {
	status: number;
	body: any;                  // the reply's JSON, when it was JSON
	constructor(status: number, message: string, body: any = null) {
		super(message);
		this.status = status;
		this.body = body;
	}
}

async function reply(r: Response): Promise<any> {
	const text = await r.text();
	let body: any = null;
	try {
		body = text ? JSON.parse(text) : null;
	} catch {
		body = text;
	}
	if (!r.ok) {
		const detail = body?.detail ?? body?.error ?? body?.refused ?? body?.problem ?? (typeof body === "string" ? body : r.statusText);
		throw new ApiError(r.status, typeof detail === "string" ? detail : JSON.stringify(detail), body);
	}
	return body;
}

export async function get(path: string, params: Record<string, string | number | undefined> = {}): Promise<any> {
	const q = new URLSearchParams();
	for (const [k, v] of Object.entries(params)) if (v !== undefined) q.set(k, String(v));
	const qs = q.toString();
	return reply(await fetch(qs ? `${path}?${qs}` : path, { credentials: "same-origin" }));
}

export async function post(path: string, body: unknown = {}): Promise<any> {
	return reply(await fetch(path, {
		method: "POST", credentials: "same-origin",
		headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
	}));
}

export async function postForm(path: string, form: FormData): Promise<any> {
	return reply(await fetch(path, { method: "POST", credentials: "same-origin", body: form }));
}

/** A setup's route prefix. */
export const setupApi = (setup: string) => `/api/setups/${encodeURIComponent(setup)}`;
export const campaignApi = (setup: string, slug: string) => `${setupApi(setup)}/campaigns/${encodeURIComponent(slug)}`;

/** A file of the campaign's folder, through the backend's reader. */
export const fileUrl = (setup: string, slug: string, path: string) =>
	`${campaignApi(setup, slug)}/file?path=${encodeURIComponent(path)}`;

/** A hint the agent proposed in a campaign (`hints/proposed/<campaign>/`), through the same reader. */
export const hintUrl = (setup: string, slug: string, path: string) =>
	`${campaignApi(setup, slug)}/hint?path=${encodeURIComponent(path)}`;
