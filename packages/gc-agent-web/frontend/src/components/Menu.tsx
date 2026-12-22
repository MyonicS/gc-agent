/**
 * A small menu under a button (the theme, the chats, the model): the button opens it;
 * a click outside it or Esc closes it, and so does picking an item
 * (`children` gets `close`). Its buttons are never a form's submit (the new
 * campaign's page has the model picker inside its form).
 */
import { type ReactNode, useEffect, useRef, useState } from "react";

interface Props {
	button: ReactNode;            // what the button shows
	title: string;                // its words: its tooltip and its name for a screen reader
	buttonClass?: string;
	align?: "left" | "right";     // the menu's edge under the button
	up?: boolean;                 // opens above the button (the message box is at the page's bottom)
	onToggle?: (open: boolean) => void;    // told when it opens and closes (to clear what was left in it)
	children: (close: () => void) => ReactNode;
}

export function Menu({ button, title, buttonClass = "", align = "right", up = false, onToggle, children }: Props) {
	const [open, setOpenState] = useState(false);
	const setOpen = (now: boolean) => {
		setOpenState(now);
		onToggle?.(now);
	};
	const box = useRef<HTMLSpanElement>(null);
	useEffect(() => {
		if (!open) return;
		const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
		const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
		document.addEventListener("mousedown", away);
		document.addEventListener("keydown", esc);
		return () => {
			document.removeEventListener("mousedown", away);
			document.removeEventListener("keydown", esc);
		};
	}, [open]);
	return (
		<span className="menu" ref={box}>
			<button type="button" className={buttonClass} aria-haspopup="menu" aria-expanded={open} title={title} aria-label={title}
				onClick={() => setOpen(!open)}>{button}</button>
			{open && <div className={`menu-list ${align}${up ? " up" : ""}`} role="menu">{children(() => setOpen(false))}</div>}
		</span>
	);
}
