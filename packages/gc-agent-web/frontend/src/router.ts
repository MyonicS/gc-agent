/**
 * The page's routes, in the address bar: Home `/`, a setup
 * `/setups/<setup>`, a campaign `/setups/<setup>/campaigns/<slug>` (with
 * `#q-<toolCallId>` for a question's card: the Mattermost link), a new
 * campaign `/setups/<setup>/new`, the lab's settings `/settings`.
 */
import { useSyncExternalStore } from "react";

export type Route =
	| { page: "home" }
	| { page: "settings" }
	| { page: "setup"; setup: string }
	| { page: "campaign"; setup: string; slug: string }
	| { page: "new"; setup: string };

export function parse(path: string): Route {
	const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
	if (parts[0] === "settings" && parts.length === 1) return { page: "settings" };
	if (parts[0] === "setups" && parts[1]) {
		if (parts[2] === "campaigns" && parts[3]) return { page: "campaign", setup: parts[1], slug: parts[3] };
		if (parts[2] === "new") return { page: "new", setup: parts[1] };
		return { page: "setup", setup: parts[1] };
	}
	return { page: "home" };
}

export function href(route: Route): string {
	const s = (x: string) => encodeURIComponent(x);
	switch (route.page) {
		case "home": return "/";
		case "settings": return "/settings";
		case "setup": return `/setups/${s(route.setup)}`;
		case "campaign": return `/setups/${s(route.setup)}/campaigns/${s(route.slug)}`;
		case "new": return `/setups/${s(route.setup)}/new`;
	}
}

const listeners = new Set<() => void>();
window.addEventListener("popstate", () => listeners.forEach((l) => l()));

export function go(to: string): void {
	if (to === location.pathname + location.search + location.hash) return;
	history.pushState(null, "", to);
	listeners.forEach((l) => l());
}

export function useRoute(): Route {
	const path = useSyncExternalStore((l) => { listeners.add(l); return () => listeners.delete(l); },
		() => location.pathname + location.search + location.hash);   // a new #q- redraws: its card
	return parse(path.split(/[?#]/)[0]);
}

/** A query value of the address (`?chat=...`), redrawn when it changes. */
export function useQuery(name: string): string | null {
	const search = useSyncExternalStore((l) => { listeners.add(l); return () => listeners.delete(l); },
		() => location.search);
	return new URLSearchParams(search).get(name);
}
