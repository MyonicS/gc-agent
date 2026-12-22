import assert from "node:assert/strict";
import { test } from "node:test";
import { chatTitle, lastActive, modelsOf } from "../src/logic/chats.ts";

test("a chat's title is its first message on one line, cut at a word", () => {
	assert.equal(chatTitle("say hello"), "say hello");
	assert.equal(chatTitle("This is a check of the lab page,\nnot a real campaign. Start no review and no analyst."),
		"This is a check of the lab page, not a real…");
	assert.equal(chatTitle(""), "a chat with no message yet");
	assert.equal(chatTitle(null), "a chat with no message yet");
});

test("when a chat was last active: the time today, the day before", () => {
	const now = new Date(2026, 10, 16, 18, 0).getTime();
	assert.equal(lastActive(new Date(2026, 10, 16, 16, 24).getTime() / 1000, now), "16:24");
	assert.equal(lastActive(new Date(2026, 10, 15, 9, 5).getTime() / 1000, now), "15 Nov, 09:05");
	assert.equal(lastActive(new Date(2025, 11, 31, 23, 59).getTime() / 1000, now), "31 Dec 2025, 23:59");
});

test("each chat's model comes from the campaign's record, by its file's name", () => {
	const record = { sessions: [{ file: "/scratch/sessions/c/a.jsonl", model: "glm" }, { file: "/scratch/sessions/c/b.jsonl", model: "opus" }] };
	assert.deepEqual(modelsOf(record), { "a.jsonl": "glm", "b.jsonl": "opus" });
	assert.deepEqual(modelsOf(null), {});
});
