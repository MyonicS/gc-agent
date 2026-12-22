import assert from "node:assert/strict";
import { test } from "node:test";
import { slugPreview, slugWords } from "../src/logic/campaigns.ts";

const NOW = new Date(2026, 10, 16, 14, 3);

test("a folder name from the date and the name's words, as the backend makes it", () => {
	assert.equal(slugPreview("CO/CO2 split on the molsieve", NOW), "2026-11-16-co-co2-split-on-the-molsieve");
	assert.equal(slugPreview("Ölen, ÄÖÜ ß", NOW), "2026-11-16-olen-aou");
	assert.deepEqual(slugWords("  C4: isomers! "), ["c4", "isomers"]);
});

test("a long name is cut at a word; one long word is cut itself; no word, no preview", () => {
	assert.equal(slugPreview("word ".repeat(23), NOW), "2026-11-16" + "-word".repeat(7));
	assert.equal(slugPreview("x".repeat(60), NOW), ("2026-11-16-" + "x".repeat(60)).slice(0, 48));
	assert.equal(slugPreview("!!!", NOW), null);
});
