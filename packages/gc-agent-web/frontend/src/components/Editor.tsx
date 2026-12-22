/**
 * A settings file edited in the page, a prototype: the file in
 * a code editor (CodeMirror, bundled), checked as you type by the same
 * loaders as `gc-agent up` (the problem marked on its line, as VS Code marks
 * one in settings.json), saved with Ctrl+S or the button. The backend
 * refuses a save that doesn't load, and one into a file saved elsewhere
 * since it was opened; the editor then offers theirs. Saving puts nothing
 * into effect: the commands below the files say what to type.
 */
import { useEffect, useRef, useState } from "react";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { json } from "@codemirror/lang-json";
import { yaml } from "@codemirror/lang-yaml";
import { bracketMatching, HighlightStyle, indentOnInput, StreamLanguage, syntaxHighlighting } from "@codemirror/language";
import { toml } from "@codemirror/legacy-modes/mode/toml";
import { type Diagnostic, forceLinting, linter, lintGutter } from "@codemirror/lint";
import { highlightSelectionMatches, searchKeymap } from "@codemirror/search";
import { EditorState, type Extension } from "@codemirror/state";
import { tags } from "@lezer/highlight";
import {
	drawSelection, EditorView, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers,
} from "@codemirror/view";
import { ApiError, post } from "../api.ts";
import { canSave, type Check, type EditState, languageOf, problemLine, stateLine } from "../logic/editing.ts";
import type { SettingsFile } from "../logic/settings.ts";

function language(path: string): Extension {
	switch (languageOf(path)) {
		case "yaml": return yaml();
		case "json": return json();
		case "toml": return StreamLanguage.define(toml);
		default: return [];
	}
}

/** The page's colours (styles.css), so the editor follows light and dark. */
const look = EditorView.theme({
	"&": { backgroundColor: "var(--panel)", color: "var(--text)", fontSize: "13px", border: "1px solid var(--line)", borderRadius: "6px" },
	"&.cm-focused": { outline: "2px solid var(--accent)", outlineOffset: "-1px" },
	".cm-scroller": { fontFamily: "var(--mono)", lineHeight: "1.5" },
	".cm-gutters": { backgroundColor: "var(--sunk)", color: "var(--muted)", border: "none", borderRight: "1px solid var(--line)" },
	".cm-activeLine": { backgroundColor: "color-mix(in srgb, var(--sunk) 60%, transparent)" },
	".cm-activeLineGutter": { backgroundColor: "var(--line)" },
	".cm-cursor": { borderLeftColor: "var(--text)" },
	"&.cm-focused .cm-selectionBackground, .cm-selectionBackground": { backgroundColor: "color-mix(in srgb, var(--accent) 25%, transparent)" },
	".cm-tooltip": { backgroundColor: "var(--panel)", color: "var(--text)", border: "1px solid var(--line)" },
	".cm-panels": { backgroundColor: "var(--sunk)", color: "var(--text)" },
	".cm-lintRange-error": { backgroundImage: "none", textDecoration: "underline wavy var(--alert)" },
});

/**
 * Quiet, as the page is (colour only for state, styles.css): the keys in the
 * link colour, comments muted, everything else plain text. Both themes.
 */
const highlight = HighlightStyle.define([
	{ tag: [tags.propertyName, tags.definition(tags.propertyName)], color: "var(--accent)" },
	{ tag: tags.comment, color: "var(--muted)", fontStyle: "italic" },
	{ tag: tags.invalid, color: "var(--alert)" },
]);

export function SettingsEditor({ setup, file, onClose }: { setup: string | null; file: SettingsFile; onClose: () => void }) {
	const host = useRef<HTMLDivElement>(null);
	const view = useRef<EditorView | null>(null);
	const [saved, setSaved] = useState<{ text: string; hash: string }>({ text: file.text ?? "", hash: file.hash ?? "" });
	const savedRef = useRef(saved);
	savedRef.current = saved;
	const [dirty, setDirty] = useState(false);
	const [state, setState] = useState<EditState>({ kind: "checking" });
	const [saving, setSaving] = useState(false);
	const [notice, setNotice] = useState<string | null>(null);
	// The settings folder's text when it differs from what this editor started from (VS Code, another tab).
	const [theirs, setTheirs] = useState<{ text: string; hash: string } | null>(null);
	const saveRef = useRef<() => void>(() => {});

	async function save() {
		const v = view.current;
		if (!v) return;
		const text = v.state.doc.toString();
		setSaving(true);
		setNotice(null);
		try {
			const r = await post("/api/settings/save", { setup, path: file.path, text, base: savedRef.current.hash });
			setSaved({ text, hash: r.hash });
			setDirty(v.state.doc.toString() !== text);       // typed on while it was saved
			setTheirs(null);
			setNotice(r.saved ? "Saved into the settings folder. Not in effect until it is committed and `gc-agent up` runs." : "Nothing to save: the file already says this.");
		} catch (e) {
			if (e instanceof ApiError && e.status === 409) {
				setNotice("Not saved: the file was saved elsewhere since you opened it.");
				if (typeof e.body?.text === "string") setTheirs({ text: e.body.text, hash: e.body.hash });
			} else {
				setNotice(`Not saved: ${e instanceof Error ? e.message : String(e)}`);
				forceLinting(v);
			}
		} finally {
			setSaving(false);
		}
	}
	const canSaveNow = useRef(false);
	canSaveNow.current = canSave(state, dirty, saving) && !theirs;
	saveRef.current = () => { if (canSaveNow.current) void save(); };
	const dirtyRef = useRef(dirty);
	dirtyRef.current = dirty;

	useEffect(() => {
		if (!host.current) return;
		const check = linter(async (v): Promise<Diagnostic[]> => {
			setState({ kind: "checking" });
			let result: Check;
			try {
				result = await post("/api/settings/check", { setup, path: file.path, text: v.state.doc.toString() });
			} catch (e) {
				setState({ kind: "unreachable", why: e instanceof Error ? e.message : String(e) });
				return [];
			}
			setState(result.ok ? { kind: "ok" } : { kind: "problem", check: result });
			const at = problemLine(result, v.state.doc.lines);
			if (at === null) return [];
			const line = v.state.doc.line(at);
			return [{ from: line.from, to: Math.max(line.to, line.from), severity: "error", message: result.problem ?? "" }];
		}, { delay: 500 });
		const editor = new EditorView({
			parent: host.current,
			state: EditorState.create({
				doc: file.text ?? "",
				extensions: [
					lineNumbers(), highlightActiveLineGutter(), highlightActiveLine(), drawSelection(), history(),
					indentOnInput(), bracketMatching(), highlightSelectionMatches(),
					syntaxHighlighting(highlight), language(file.path),
					keymap.of([
						{ key: "Mod-s", preventDefault: true, run: () => { saveRef.current(); return true; } },
						indentWithTab, ...defaultKeymap, ...historyKeymap, ...searchKeymap,
					]),
					check, lintGutter(), look, EditorView.lineWrapping,
					EditorView.updateListener.of((u) => {
						if (u.docChanged) setDirty(u.state.doc.toString() !== savedRef.current.text);
					}),
				],
			}),
		});
		view.current = editor;
		editor.focus();
		return () => { editor.destroy(); view.current = null; };
	}, [setup, file.path]);

	// The settings folder changed under the editor: a save elsewhere, not ours.
	// Nothing typed here: take it, as VS Code does. Else: ask.
	useEffect(() => {
		if (!file.hash || file.hash === savedRef.current.hash || file.text === null) return;
		const now = { text: file.text, hash: file.hash };
		if (dirtyRef.current) setTheirs(now);
		else load(now, "The file was saved elsewhere: this is it now.");
	}, [file.hash]);

	function load(version: { text: string; hash: string }, why: string) {
		const v = view.current;
		if (!v) return;
		setSaved(version);
		savedRef.current = version;
		v.dispatch({ changes: { from: 0, to: v.state.doc.length, insert: version.text } });
		setDirty(false);
		setTheirs(null);
		setNotice(why);
	}

	function discard() {
		const v = view.current;
		if (!v) return;
		v.dispatch({ changes: { from: 0, to: v.state.doc.length, insert: savedRef.current.text } });
		setDirty(false);
		setNotice(null);
	}

	function close() {
		if (dirty && !window.confirm("Close without saving? Your changes to this file are lost.")) return;
		onClose();
	}

	const line = stateLine(state, dirty);
	return (
		<div className="settings-editor">
			<div className="row small editor-bar">
				<strong className="mono grow">{file.path}{dirty && <span className="dirty" title="not saved"> ●</span>}</strong>
				<button className="primary" disabled={!canSaveNow.current} onClick={() => void save()}
					title={theirs ? "a newer version is in the settings folder: load it first" : "Ctrl+S"}>{saving ? "Saving..." : "Save"}</button>
				<button disabled={!dirty || saving} onClick={discard}>Discard changes</button>
				<button onClick={close}>Close</button>
			</div>
			{theirs && (
				<p className="small state-waiting editor-notice">
					The file was saved elsewhere since you opened it (in VS Code, or another tab), so this can't be saved over it.{" "}
					<button className="link" onClick={() => theirs && load(theirs, "Loaded the file as it is in the settings folder.")}>Load that version{dirty ? " (yours is lost)" : ""}</button>
				</p>
			)}
			<p className={`small editor-state ${state.kind === "ok" ? "state-running" : state.kind === "problem" ? "state-alert" : "muted"}`}>
				<WithCode text={line} />{" "}
				{state.kind === "problem" && <span className="mono">{state.check.problem}</span>}
			</p>
			<div ref={host} className="editor-host" />
			{notice && <p className="small editor-notice"><WithCode text={notice} /></p>}
		</div>
	);
}

function WithCode({ text }: { text: string }) {
	return <>{text.split("`").map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part))}</>;
}
