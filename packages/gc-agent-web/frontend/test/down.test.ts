import { test } from "node:test";
import assert from "node:assert/strict";
import { chatDown, chatDownLine, type Down, type Models, setupDownLine } from "../src/logic/models.ts";

const MODELS: Models = { start: "opus", test: "glm", thinking: { glm: null, opus: "high" }, backends: { glm: "institute", opus: "anthropic" } };
const INSTITUTE: Down = { backend: "institute", since: "2026-11-16T14:02:00+00:00", failures: 3, reason: "connection refused" };
const UNNAMED: Down = { backend: null, since: "2026-11-16T14:05:00+00:00", failures: null, reason: "" };
const at = (iso: string | null) => (iso ? iso.slice(11, 16) : "");

test("a chat shows only its own model's backend being down", () => {
	assert.equal(chatDown([INSTITUTE], MODELS, "glm"), INSTITUTE);
	assert.equal(chatDown([INSTITUTE], MODELS, "opus"), null);
	assert.equal(chatDown(null, MODELS, "glm"), null);
	assert.equal(chatDown([], MODELS, "glm"), null);
});

test("an outage the page can't place is shown in every chat", () => {
	assert.equal(chatDown([UNNAMED], MODELS, "opus"), UNNAMED);       // the flag names no backend
	assert.equal(chatDown([INSTITUTE], null, "opus"), INSTITUTE);                  // the page doesn't know the backends
	assert.equal(chatDown([INSTITUTE], MODELS, "other"), INSTITUTE);               // nor this model's
	assert.equal(chatDown([INSTITUTE], MODELS, null), INSTITUTE);                  // nor the chat's model
});

test("the chat's line names the model, its backend, since when and why", () => {
	assert.equal(chatDownLine(INSTITUTE, "glm", at),
		"The model can't be reached: glm, through institute, no answer since 14:02 (3 failures in a row: connection refused). Plans keep running.");
	assert.equal(chatDownLine(UNNAMED, "glm", at), "The model can't be reached, no answer since 14:05. Plans keep running.");
	assert.equal(chatDownLine({ ...INSTITUTE, failures: 1, reason: "" }, null, at),
		"The model can't be reached: institute, no answer since 14:02 (1 failure in a row). Plans keep running.");
});

test("the setup's line names every backend that is down", () => {
	const anthropic: Down = { backend: "anthropic", since: "2026-11-16T14:05:10+00:00", failures: 5, reason: "529" };
	assert.equal(setupDownLine([INSTITUTE, anthropic], at), "the model can't be reached: institute since 14:02, anthropic since 14:05");
	assert.equal(setupDownLine([UNNAMED], at), "the model can't be reached since 14:05");
	assert.equal(setupDownLine([INSTITUTE, UNNAMED], at), "the model can't be reached: institute since 14:02, and a backend not named");
	assert.equal(setupDownLine(null, at), null);
});
