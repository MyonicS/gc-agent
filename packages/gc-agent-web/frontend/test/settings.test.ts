import { test } from "node:test";
import assert from "node:assert/strict";
import {
	acceptancePending, changedMark, commands, diffKind, fileOnSetupPage, grouped, inEffectLine, otherSetupFiles, rolesLine,
	statusLine,
} from "../src/logic/settings.ts";

const MODELS = { start: "opus", test: "glm", thinking: { glm: null, opus: "high" },
	roles: { reviewer: "opus", analyst: "glm" } };

test("the subagents' line names each role's model; on the test model, test for all", () => {
	assert.equal(rolesLine(MODELS, "opus"), "Subagents: analyst glm, reviewer opus");
	assert.equal(rolesLine(MODELS, "glm"), "Subagents: analyst glm, reviewer glm (this chat is on glm, the test model)");
	assert.equal(rolesLine({ ...MODELS, roles: {} }, "opus"), null);
	assert.equal(rolesLine({ ...MODELS, test: null }, "glm"), "Subagents: analyst glm, reviewer opus");
	const labelled = { ...MODELS, labels: { glm: "GLM-5.3-flash", opus: "Opus 5.5" } };
	assert.equal(rolesLine(labelled, "glm"),
		"Subagents: analyst GLM-5.3-flash, reviewer GLM-5.3-flash (this chat is on GLM-5.3-flash, the test model)");
});

test("the lines to type: up highlighted when a file changed, acceptance only while needed", () => {
	const quiet = commands("sim-gc", 0, null);
	assert.deepEqual(quiet.map((c) => c.line), ["gc-agent up sim-gc", "gc-agent backup sim-gc",
		"gc-agent fresh-start sim-gc <name>", "gc-agent chat sim-gc"]);
	assert.equal(quiet[0].highlight, false);
	const pending = { check: { ok: false, lines: [], failed: ["the agent's acceptance checks: not yet, they need pi"] } };
	const changed = commands("sim-gc", 2, pending);
	assert.equal(changed[0].highlight, true);
	assert.match(changed[0].why, /2 changed files/);
	assert.equal(changed[3].line, "gc-agent acceptance sim-gc");
	assert.equal(acceptancePending({ check: { ok: true, lines: [], failed: [] } }), false);
});

test("in effect since, with the dev marks", () => {
	const at = "2026-11-18T14:02:00";
	assert.equal(inEffectLine({ settings: "5e77".repeat(10), code: "c0de".repeat(10), at, by: "Anna" }),
		"Settings in effect since 14:02 (5e775e775e77, by Anna)");
	assert.equal(inEffectLine({ settings: "dev-0123456789abcdef", code: "dev", at, by: "Anna" }),
		"Settings in effect since 14:02 (dev-0123456789abcdef, by Anna): settings not committed, a dev build");
	assert.match(inEffectLine(null), /never started/);
});

test("the marks and the groups", () => {
	assert.equal(statusLine("changed"), "changed since `up`, not in effect yet");
	assert.equal(statusLine("deleted"), "deleted since `up`, still in effect");
	assert.equal(statusLine("unchanged"), null);
	assert.equal(statusLine(null), null);
	assert.equal(changedMark([]), null);
	assert.equal(changedMark(["lab.yaml"]), "Settings changed since `up`: 1 file");
	const f = (path: string) => ({ path, kind: "text", status: null, text: "", refused: null });
	const groups = grouped([f("setups/s/gc/SKILL.md"), f("setups/s/setup.yaml"), f("models.toml"), f("lab.yaml"),
		f("setups/s/devices/gc.yaml")], "s");
	assert.deepEqual(groups.map(([g, fs]) => [g, fs.map((x) => x.path)]), [
		["lab-wide", ["lab.yaml", "models.toml"]], ["s", ["setups/s/setup.yaml"]],
		["s/devices", ["setups/s/devices/gc.yaml"]], ["s/gc", ["setups/s/gc/SKILL.md"]]]);
	assert.deepEqual(["--- a", "+++ b", "@@ -1 +1 @@", "-x", "+y", " z"].map(diffKind),
		["file", "file", "hunk", "del", "add", "same"]);
});

test("other setup settings: the setup's files but setup.yaml, grouped; a query keeps those whose path has it", () => {
	const f = (path: string) => ({ path, kind: "text", status: null, text: "", refused: null });
	const files = [f("lab.yaml"), f("models.toml"), f("setups/bran/setup.yaml"), f("setups/bran/limits.json"),
		f("setups/bran/devices/gc.yaml"), f("setups/bran/gc/SKILL.md")];
	const paths = (gs: ReturnType<typeof otherSetupFiles>) => gs.map(([g, fs]) => [g, fs.map((x) => x.path)]);
	assert.deepEqual(paths(otherSetupFiles(files, "bran")), [
		["bran", ["setups/bran/limits.json"]], ["bran/devices", ["setups/bran/devices/gc.yaml"]],
		["bran/gc", ["setups/bran/gc/SKILL.md"]]]);
	assert.deepEqual(paths(otherSetupFiles(files, "bran", " Limits ")), [["bran", ["setups/bran/limits.json"]]]);
	assert.deepEqual(otherSetupFiles(files, "bran", "lab.yaml"), []);
	assert.equal(fileOnSetupPage("sim gc", "setups/sim gc/limits.json"), "/setups/sim%20gc#setups/sim gc/limits.json");
});
