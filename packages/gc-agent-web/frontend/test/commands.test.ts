import assert from "node:assert/strict";
import { test } from "node:test";
import { parseCommand, suggestions } from "../src/logic/commands.ts";
import type { Models } from "../src/logic/models.ts";

const MODELS: Models = { start: "opus", test: "glm", thinking: { glm: null, opus: "high" } };

test("the three commands, and what is not one", () => {
	assert.deepEqual(parseCommand("/new", MODELS), { kind: "new" });
	assert.deepEqual(parseCommand("  /compact keep the retention table ", MODELS), { kind: "compact", instructions: "keep the retention table" });
	assert.deepEqual(parseCommand("/compact", MODELS), { kind: "compact", instructions: "" });
	assert.deepEqual(parseCommand("/model glm", MODELS), { kind: "model", model: "glm", level: null });
	assert.deepEqual(parseCommand("/model opus medium", MODELS), { kind: "model", model: "opus", level: "medium" });
	assert.equal(parseCommand("/scratch/campaigns/x/spec.md says what?", MODELS), null);
	assert.equal(parseCommand("hello /new", MODELS), null);
	assert.equal(parseCommand("/clear", MODELS), null);
});

test("a command that can't run says why", () => {
	assert.equal(parseCommand("/new please", MODELS)?.kind, "refused");
	assert.match((parseCommand("/model", MODELS) as any).reason, /name a model.*glm, opus/);
	assert.match((parseCommand("/model gpt-9", MODELS) as any).reason, /no model gpt-9/);
	assert.match((parseCommand("/model glm high", MODELS) as any).reason, /glm has no thinking level/);
	assert.match((parseCommand("/model opus huge", MODELS) as any).reason, /no thinking level huge/);
});

test("as you type: the commands, then the models, then the levels", () => {
	assert.deepEqual(suggestions("/", MODELS).map((s) => s.label), ["/new", "/compact [what to keep]", "/model <name> [thinking level]"]);
	assert.deepEqual(suggestions("/m", MODELS).map((s) => s.insert), ["/model "]);
	assert.deepEqual(suggestions("/model ", MODELS).map((s) => [s.insert, s.hint]),
		[["/model glm", "the test model, for checks and trials"], ["/model opus ", "the lab's default"]]);
	const labelled: Models = { ...MODELS, labels: { opus: "Opus 5.5" } };
	assert.deepEqual(suggestions("/model o", labelled).map((s) => [s.label, s.hint]), [["opus", "Opus 5.5, the lab's default"]]);
	assert.deepEqual(suggestions("/model opus h", MODELS).map((s) => [s.label, s.hint]), [["high", "opus's own level"]]);
	assert.deepEqual(suggestions("/new", MODELS), []);          // typed in full: Enter runs it
	assert.deepEqual(suggestions("hello", MODELS), []);
	assert.deepEqual(suggestions("/model glm ", MODELS), []);   // glm has no levels
	const more: Models = { ...MODELS, thinking: { ...MODELS.thinking, "glm-or": null } };
	assert.deepEqual(suggestions("/model glm", more), []);      // glm in full, though glm-or starts the same
	assert.deepEqual(suggestions("/model gl", more).map((s) => s.label), ["glm", "glm-or"]);
});
