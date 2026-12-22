// The little of Plotly's basic build the page uses (Chromatogram.tsx). Its
// own types (@types/plotly.js) describe Plotly 2, so the page names what it
// calls here: https://plotly.com/javascript/plotlyjs-function-reference/
declare module "plotly.js-basic-dist-min" {
	const Plotly: {
		react(el: HTMLElement, data: object[], layout: object, config?: object): Promise<unknown>;
		purge(el: HTMLElement): void;
		Plots: { resize(el: HTMLElement): Promise<unknown> | void };
	};
	export default Plotly;
}
