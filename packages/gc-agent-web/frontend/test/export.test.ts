import assert from "node:assert/strict";
import { test } from "node:test";
import { type ExportState, exportView, sizeText, whenText } from "../src/logic/export.ts";

const NOW = new Date(2026, 11, 4, 14, 0);
const at = (h: number, m: number, day = 4) => new Date(2026, 11, day, h, m).toISOString();
const SLUG = "2026-12-01-alcohol-mixuture";
const NONE: ExportState = { state: "none", since: null, by: null, size: null, made: null, reason: null };

test("nothing yet: what the zip holds, in two lines, and Prepare", () => {
	const v = exportView(NONE, SLUG, true, NOW);
	assert.equal(v.lines.length, 2);
	assert.match(v.lines[0], /data\.h5 .*companion notebook/);
	assert.deepEqual(v.action, { label: "Prepare the export", large: false });
	assert.equal(v.download, null);
	assert.equal(v.poll, false);
});

test("preparing: since when and by whom, no button, asked again", () => {
	const v = exportView({ ...NONE, state: "preparing", since: at(13, 37), by: "anna" }, SLUG, false, NOW);
	assert.deepEqual(v.lines, ["Preparing… since 13:37 (by anna)"]);
	assert.equal(v.action, null);
	assert.equal(v.poll, true);
});

test("ready: the link with its size and time, Export again; the active campaign's note", () => {
	const ready: ExportState = { ...NONE, state: "ready", size: 44_123_456, made: at(13, 38) };
	const v = exportView(ready, SLUG, true, NOW);
	assert.equal(v.download, `Download ${SLUG}.zip (44 MB), made 13:38`);
	assert.deepEqual(v.action, { label: "Export again", large: false });
	assert.deepEqual(v.lines, ["The campaign is still active: its logs go on, and a later export has more."]);
	assert.equal(v.poll, false);
	assert.deepEqual(exportView(ready, SLUG, false, NOW).lines, []);
});

test("a zip made another day says the day", () => {
	assert.equal(whenText(at(9, 5, 1), NOW), "2026-12-01 09:05");
	assert.equal(whenText(at(9, 5), NOW), "09:05");
});

test("refused: the reason and Try again; the last zip still offered", () => {
	const v = exportView({ ...NONE, state: "refused", reason: "run(s) ['u1'] are still going", size: 3e6, made: at(9, 0) },
		SLUG, false, NOW);
	assert.deepEqual(v.lines, ["Not exported: run(s) ['u1'] are still going"]);
	assert.deepEqual(v.action, { label: "Try again", large: false });
	assert.equal(v.download, `Download ${SLUG}.zip (3 MB), made 09:00`);
});

test("past 2 GB: the total, the biggest files, and Export anyway", () => {
	const v = exportView({
		...NONE, state: "large", total: 3.4e9, reason: "...",
		biggest: [{ path: "agent/analysis/s3/pool.csv", size: 2.9e9 }, { path: "data.h5", size: 7.4e6 }],
	}, SLUG, false, NOW);
	assert.deepEqual(v.lines, ["The export would pack 3.4 GB, more than 2 GB. The biggest files:"]);
	assert.deepEqual(v.biggest, ["agent/analysis/s3/pool.csv (2.9 GB)", "data.h5 (7 MB)"]);
	assert.deepEqual(v.action, { label: "Export anyway", large: true });
});

test("sizes", () => {
	assert.equal(sizeText(44_000_000), "44 MB");
	assert.equal(sizeText(2_400_000_000), "2.4 GB");
	assert.equal(sizeText(12_300), "12 KB");
	assert.equal(sizeText(10), "1 KB");
});
