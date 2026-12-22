/**
 * A chromatogram, every channel (drawn with Plotly). The channels are
 * stacked on one time axis: zoom one and all follow; pointing at the plot
 * shows every channel's reading at that time; the unit is on each y axis.
 * Drag to zoom, double-click to reset; the toolbar also pans and saves a
 * PNG. The colours are the theme's. The traces come from the backend, read
 * from Tiled with the read-only key.
 *
 * Plotly (its basic build: no WebGL, nothing evaluated, so the page's
 * script policy holds) is loaded the first time a chromatogram is drawn,
 * not with the page.
 */
import { useEffect, useRef, useState } from "react";

export interface Trace {
	t: number[];
	y: number[];
}

const LIGHT = ["#2f5fb3", "#b26b00", "#2e7d4f", "#8e44ad", "#c0392b", "#16a085"];
const DARK = ["#8ab4f8", "#f2b84b", "#6fcf97", "#c39bd3", "#ff7b72", "#5fd3bc"];
const ROW = 170;            // px per channel

/** The plot's height: Plotly, being responsive, fills its box, so the box is given the height. */
const height = (channels: number) => ROW * channels + 50;

/** A colour of the theme, as the plot's own element has it. */
function css(el: Element, name: string): string {
	return getComputedStyle(el).getPropertyValue(name).trim() || "#888";
}

export function Chromatogram({ traces, units }: { traces: Record<string, Trace>; units: Record<string, string | null> }) {
	const box = useRef<HTMLDivElement>(null);
	const [error, setError] = useState<string | null>(null);
	const theme = document.documentElement.dataset.theme;

	useEffect(() => {
		const el = box.current;
		if (!el) return;
		let gone = false;
		const channels = Object.keys(traces);
		const n = channels.length;
		const colours = getComputedStyle(el).colorScheme === "dark" ? DARK : LIGHT;     // each theme sets color-scheme
		const text = css(el, "--text"), muted = css(el, "--muted"), line = css(el, "--line");
		const axis = { gridcolor: line, linecolor: line, zerolinecolor: line, tickfont: { color: muted }, automargin: true };

		const data = channels.map((c, i) => ({
			type: "scatter", mode: "lines", name: c, x: traces[c].t, y: traces[c].y,
			xaxis: "x", yaxis: i === 0 ? "y" : `y${i + 1}`,
			line: { color: colours[i % colours.length], width: 1.2 },
			hovertemplate: `%{y:.1f}${units[c] ? ` ${units[c]}` : ""}<extra>${c}</extra>`,
		}));
		const layout: Record<string, any> = {
			height: height(n), margin: { l: 70, r: 12, t: 8, b: 44 },
			paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
			font: { family: getComputedStyle(el).fontFamily, size: 12, color: text },
			showlegend: false, dragmode: "zoom",
			hovermode: "x unified", hoversubplots: "axis",
			hoverlabel: { bgcolor: css(el, "--panel"), bordercolor: line, font: { color: text } },
			modebar: { bgcolor: "rgba(0,0,0,0)", color: muted, activecolor: text },
			grid: { rows: n, columns: 1, pattern: "coupled", roworder: "top to bottom", ygap: 0.12 },
			xaxis: { ...axis, title: { text: "time (min)", font: { color: muted } }, showspikes: true, spikemode: "across",
				spikethickness: 1, spikecolor: muted, spikedash: "dot" },
		};
		channels.forEach((c, i) => {
			layout[i === 0 ? "yaxis" : `yaxis${i + 1}`] = {
				...axis, title: { text: `${c}${units[c] ? ` (${units[c]})` : ""}`, font: { color: muted, size: 12 } },
				fixedrange: false,
			};
		});
		const config = {
			displaylogo: false, responsive: true, doubleClick: "reset",
			modeBarButtonsToRemove: ["select2d", "lasso2d", "autoScale2d", "zoomIn2d", "zoomOut2d", "toggleSpikelines"],
			toImageButtonOptions: { format: "png", filename: "chromatogram" },
		};
		// `responsive` follows the window only: the side panel dragged wider is a resize of the box
		let drawn = false;
		const resized = new ResizeObserver(() => {
			if (drawn) void import("plotly.js-basic-dist-min").then(({ default: Plotly }) => { if (!gone) return Plotly.Plots.resize(el); });
		});
		resized.observe(el);
		import("plotly.js-basic-dist-min")
			.then(({ default: Plotly }) => { if (!gone) return Plotly.react(el, data, layout, config); })
			.then(() => { drawn = true; })
			.catch((e) => { if (!gone) setError(`the plot could not be drawn: ${e?.message ?? e}`); });
		return () => {
			gone = true;
			resized.disconnect();
			import("plotly.js-basic-dist-min").then(({ default: Plotly }) => Plotly.purge(el)).catch(() => {});
		};
	}, [traces, units, theme]);

	return (
		<>
			{error && <p className="error small">{error}</p>}
			<div className="plot" ref={box} style={{ height: height(Object.keys(traces).length) }} />
		</>
	);
}
