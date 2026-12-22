/**
 * The page's icons, one thin-line style, drawn in the text's colour. Each
 * is decoration: the button that carries it has its words as its title and
 * its name for a screen reader.
 */
import type { ReactNode } from "react";

function Icon({ children, size = 14 }: { children: ReactNode; size?: number }) {
	return (
		<svg width={size} height={size} viewBox="0 0 14 14" aria-hidden="true" fill="none" stroke="currentColor"
			strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>{children}</svg>
	);
}

/** Send, in the message box's round button: an arrow up. */
export function SendIcon() {
	return (
		<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true" fill="none" stroke="currentColor"
			strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M7 12V2.5M2.8 6.5 7 2.3l4.2 4.2" /></svg>
	);
}

/** Stop the agent's turn, in the same button while it works: a square. */
export function StopIcon() {
	return (
		<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
			<rect x="2" y="2" width="8" height="8" rx="1.5" fill="currentColor" />
		</svg>
	);
}

/** The journal: a notebook with its spine and two lines. */
export function JournalIcon() {
	return <Icon><rect x="2.5" y="1.5" width="9" height="11" rx="1" /><path d="M5 1.5v11M7 5h2.5M7 7.5h2.5" /></Icon>;
}

/** Documents: a page with a folded corner and its lines. */
export function DocumentsIcon() {
	return <Icon><path d="M3 1.5h5l3 3v8H3z" /><path d="M8 1.5v3h3M5 7.5h4M5 10h4" /></Icon>;
}

/** Figures: a picture, a hill and the sun. */
export function FiguresIcon() {
	return <Icon><rect x="1.5" y="2.5" width="11" height="9" rx="1" /><path d="M1.5 10l3.5-3.5 3 3 1.5-1.5 3 3" /><circle cx="9.5" cy="5.5" r="1" /></Icon>;
}

/** Runs: a chromatogram, its baseline and three peaks. */
export function RunsIcon() {
	return <Icon><path d="M1.5 1.5v11h11" /><path d="M2.5 11h1.5l1-6 1 6h1.5l.8-3 .8 3h1l.7-8 .7 8h1" /></Icon>;
}

/** Subagents: two figures, the analysts and reviewers. */
export function SubagentsIcon() {
	return <Icon><circle cx="5" cy="4.5" r="2" /><path d="M1.5 12c0-2.2 1.6-3.8 3.5-3.8s3.5 1.6 3.5 3.8" /><circle cx="10" cy="5" r="1.6" /><path d="M9.5 8.3c1.8 0 3 1.4 3 3.2" /></Icon>;
}

/** Rename: a pencil. */
export function RenameIcon() {
	return <Icon size={12}><path d="M9.5 2l2.5 2.5-7 7H2.5V9z" /><path d="M8 3.5l2.5 2.5" /></Icon>;
}

/** Export: an arrow down into a tray. */
export function ExportIcon() {
	return <Icon><path d="M7 1.5v7.5M4 6l3 3 3-3" /><path d="M1.5 9.5v3h11v-3" /></Icon>;
}
