import { test } from "node:test";
import assert from "node:assert/strict";
import { canSave, gitLines, languageOf, oneLine, problemLine, shellWord, stateLine } from "../src/logic/editing.ts";
import { commands, commitCommands } from "../src/logic/settings.ts";

const OK = { ok: true, problem: null, here: false, line: null };

test("each settings file's language, by its name", () => {
	assert.equal(languageOf("lab.yaml"), "yaml");
	assert.equal(languageOf("setups/bran/devices/gc.YML"), "yaml");
	assert.equal(languageOf("setups/bran/limits.json"), "json");
	assert.equal(languageOf("models.toml"), "toml");
	assert.equal(languageOf("setups/bran/gc/SKILL.md"), "text");
});

test("a problem is marked on its line in this file, the first line without one, never in another file", () => {
	const here = { ok: false, problem: "lab.yaml: not YAML ... line 3", here: true, line: 3 };
	assert.equal(problemLine(here, 10), 3);
	assert.equal(problemLine({ ...here, line: 40 }, 10), 10);         // kept within the file
	assert.equal(problemLine({ ...here, line: null }, 10), 1);
	assert.equal(problemLine({ ...here, here: false }, 10), null);
	assert.equal(problemLine(OK, 10), null);
});

test("Save only for an edit that loads, once checked, not while saving", () => {
	const problem = { kind: "problem" as const, check: { ...OK, ok: false, problem: "x", here: true } };
	assert.equal(canSave({ kind: "ok" }, true, false), true);
	assert.equal(canSave({ kind: "ok" }, false, false), false);
	assert.equal(canSave({ kind: "ok" }, true, true), false);
	assert.equal(canSave({ kind: "checking" }, true, false), false);
	assert.equal(canSave(problem, true, false), false);
	assert.equal(canSave({ kind: "unreachable", why: "503" }, true, false), false);
	assert.match(stateLine(problem, true), /can't be saved/);
	assert.match(stateLine({ kind: "problem", check: { ...problem.check, here: false } }, true), /Another file/);
	assert.match(stateLine({ kind: "ok" }, true), /Not saved yet/);
});

test("with editing on and a file changed, the git lines come before up", () => {
	const lines = commands("sim-gc", 1, null, "/srv/gc-agent/settings", "Longer injections").map((c) => c.line);
	assert.deepEqual(lines.slice(0, 3), ["git -C /srv/gc-agent/settings diff",
		"git -C /srv/gc-agent/settings commit -a -m 'Longer injections'", "gc-agent up sim-gc"]);
	assert.equal(commands("sim-gc", 0, null, "/srv/gc-agent/settings")[0].line, "gc-agent up sim-gc");
	assert.equal(commands("sim-gc", 1, null)[0].line, "gc-agent up sim-gc");       // editing off: as before
});

test("no reason yet: the commit line can't be copied", () => {
	assert.equal(gitLines("/srv/gc-agent/settings", "  ").commit, null);
	const [, commit] = commitCommands("/srv/gc-agent/settings", "");
	assert.ok(commit.missing);
	assert.match(commit.line, /<the reason>/);
	assert.equal(commitCommands("/srv/gc-agent/settings", "why")[1].missing, undefined);
});

test("the reason reaches the shell as one quoted word, nothing in it expanded", () => {
	assert.equal(gitLines("/s", "it's $(rm -rf ~) `x` \"y\"").commit,
		`git -C /s commit -a -m 'it'\\''s $(rm -rf ~) \`x\` "y"'`);
	// line breaks, an escape and a direction mark become spaces: what is pasted is what is shown
	assert.equal(oneLine("one\ntwo\r\n\u001b[31mthree‮ four  "), "one two [31mthree four");
	assert.equal(gitLines("/s", "a\nrm -rf ~").commit, "git -C /s commit -a -m 'a rm -rf ~'");
	assert.equal(shellWord("/srv/gc-agent/settings"), "/srv/gc-agent/settings");
	assert.equal(shellWord("/srv/my lab"), "'/srv/my lab'");
});
