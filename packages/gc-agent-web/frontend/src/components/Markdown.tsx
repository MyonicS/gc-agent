/**
 * Markdown, the safe way: the one component that draws
 * Markdown, so swapping the library touches this file only. Through
 * react-markdown with no raw HTML (skipHtml), tables (remark-gfm), formulas
 * (remark-math, rehype-katex: KaTeX) and code with colours (rehype-highlight,
 * which uses highlight.js's grammars through lowlight).
 *
 * The agent's file is data: an image only from the campaign's own folder; a
 * link to another of its files opens it in the side panel; a web address is
 * text, not something to click.
 *
 * A text is parsed once, not at every draw: the chat draws again for each
 * piece of a streamed reply, and parsing every message again each time made
 * a long chat fall seconds behind the agent (the stop button seemed slow).
 * `open` and `fileUrl` are read when used, so the newest ones are called.
 */
import { useMemo, useRef } from "react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import "katex/dist/katex.min.css";
import { isWebAddress, resolve } from "../logic/paths.ts";

interface Props {
	text: string;
	/** where the document is in the campaign's folder, for its links and images */
	from?: string;
	fileUrl?: (path: string) => string;
	open?: (path: string) => void;
}

export function Markdown({ text, from = "", fileUrl, open }: Props) {
	const latest = useRef({ fileUrl, open });
	latest.current = { fileUrl, open };
	const canOpen = !!open;
	const showsImages = !!fileUrl;
	const parsed = useMemo(() => (
		<div className="markdown">
			<ReactMarkdown
				skipHtml
				remarkPlugins={[remarkGfm, remarkMath]}
				rehypePlugins={[rehypeKatex, [rehypeHighlight, { detect: false, ignoreMissing: true }]]}
				urlTransform={(url) => url}
				components={{
					a({ href, children }) {
						const target = href && !isWebAddress(href) ? resolve(from, href) : null;
						if (target && canOpen) return <button className="link" onClick={() => latest.current.open?.(target)}>{children}</button>;
						return <span title={href}>{children}{href && isWebAddress(href) ? ` (${href})` : ""}</span>;
					},
					img({ src, alt }) {
						const target = typeof src === "string" ? resolve(from, src) : null;
						if (target && showsImages) return <img className="frame" src={latest.current.fileUrl!(target)} alt={alt ?? ""} />;
						return <span className="muted">[image not shown: {alt || String(src ?? "")}]</span>;
					},
					iframe: () => null,
				}}
			>
				{text}
			</ReactMarkdown>
		</div>
	), [text, from, canOpen, showsImages]);
	return parsed;
}

/** A file's text as code with colours, through the same Markdown path. */
export function Code({ text, language }: { text: string; language: string }) {
	const fence = "`".repeat(Math.max(3, ...Array.from(text.matchAll(/`+/g), (m) => m[0].length + 1)));
	return <Markdown text={`${fence}${language}\n${text}\n${fence}`} />;
}
