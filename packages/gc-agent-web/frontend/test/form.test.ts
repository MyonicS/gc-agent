import { test } from "node:test";
import assert from "node:assert/strict";
import {
	current, type FormField, formFiles, grouped, matches, parseNames, parseNumber, problemField, valueLine, withChange,
} from "../src/logic/form.ts";

function field(key: string, over: Partial<FormField> = {}): FormField {
	return { key: key.split("."), label: key, help: "", kind: "text", choices: [], optional: false, nullable: false,
		set: true, value: "x", text: null, in_effect: null, changed: false, ...over };
}

test("the files the form covers: the lab's two, then each setup's", () => {
	assert.deepEqual(formFiles(["bran", "sim-gc"]).map((f) => [f.path, f.setup]), [
		["lab.yaml", null], ["models.toml", null], ["setups/bran/setup.yaml", "bran"], ["setups/sim-gc/setup.yaml", "sim-gc"]]);
});

test("fields are grouped by section, a model or backend each its own, top-level keys under general", () => {
	const fields = [field("name"), field("gc.device"), field("gc.skill"), field("gc_server"), field("gc_server.chemstation.pc"),
		field("models.m.id"), field("models.n.id"), field("start")];
	assert.deepEqual(grouped(fields).map(([g, fs]) => [g, fs.length]),
		[["general", 2], ["gc", 2], ["gc_server", 2], ["models.m", 1], ["models.n", 1]]);
});

test("a loader's problem lands on the field it names, the longest one", () => {
	const fields = [field("name"), field("gc"), field("gc.expected_injection_s"), field("safe_state.N2_mfc"),
		field("models.m.context"), field("page.user")];
	const at = (p: string) => problemField(p, fields);
	assert.equal(at("/s/setup.yaml: gc.expected_injection_s: must be a positive number"), "gc.expected_injection_s");
	assert.equal(at("/s/setup.yaml: safe_state.N2_mfc: 300.0 is outside its limits [0, 200]"), "safe_state.N2_mfc");
	assert.equal(at("/s/models.toml: models.m: context must be a positive whole number of tokens"), "models.m.context");
	assert.equal(at("/s/lab.yaml: page.user: must be a user name"), "page.user");
	assert.equal(at("/s/setup.yaml: name 'X' must be lowercase letters"), "name");
	assert.equal(at("a name is lowercase letters, digits and '-'"), null);
	assert.equal(at(null as unknown as string), null);
});

test("a change back to the file's value leaves nothing to save", () => {
	const f = field("gc.expected_injection_s", { kind: "number", value: 540 });
	let changes = withChange(new Map(), f, { key: f.key, value: 600 });
	assert.deepEqual(current(f, changes), { set: true, value: 600 });
	changes = withChange(changes, f, { key: f.key, value: 540 });
	assert.equal(changes.size, 0);
	const optional = field("code", { optional: true, set: false, value: null });
	assert.equal(withChange(new Map(), optional, { key: optional.key, unset: true }).size, 0);
	assert.deepEqual(current(f, withChange(new Map(), f, { key: f.key, unset: true })), { set: false, value: null });
});

test("search: label, key, help or value, any case", () => {
	const f = field("gc.expected_injection_s", { label: "Expected injection (s)", help: "One cycle.", value: 540 });
	for (const q of ["expected", "GC.EXP", "cycle", "540", ""]) assert.equal(matches(f, q), true, q);
	assert.equal(matches(f, "tiled"), false);
});

test("names and numbers as typed", () => {
	assert.deepEqual(parseNames("A_1, B.2\n C-3 ,,"), ["A_1", "B.2", "C-3"]);
	assert.equal(parseNumber("540", true), 540);
	assert.equal(parseNumber("1.5", false), 1.5);
	assert.equal(parseNumber("1.5", true), null);
	assert.equal(parseNumber("1e3", false), 1000);
	for (const t of ["", "abc", "1,5", "12a"]) assert.equal(parseNumber(t, false), null, t);
	assert.equal(valueLine(["a", "b"]), "a, b");
	assert.equal(valueLine(null), "not set");
	assert.equal(valueLine(true), "on");
});

test("a problem under its field drops the file's path", async () => {
	const { shortProblem } = await import("../src/logic/form.ts");
	assert.equal(shortProblem("/srv/gc-agent/settings/setups/b/setup.yaml: gc.x: bad", "setups/b/setup.yaml"), "gc.x: bad");
	assert.equal(shortProblem("something else", "lab.yaml"), "something else");
});
