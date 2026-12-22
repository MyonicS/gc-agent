import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { FOR_YOU_NAMES, forYou } from "../src/logic/panel.ts";

const AGENTS = new URL("../../../lab-agent-gate/src/lab_agent_gate/agent-instructions/AGENTS.md", import.meta.url);

test("the files for the operator, as Documents sorts them", () => {
	for (const p of ["spec.md", "Spec-v2.md", "rules.md", "report.md", "report_final.md", "report/summary.md",
		"post-mortem.md", "postmortem-s2.md", "hints.md", "hint.md"]) assert.ok(forYou(p), p);
	for (const p of ["notes.md", "spec.txt", "plots/spec.md", "report/deep/x.md", "todo.md", "inputs/report.md"]) assert.ok(!forYou(p), p);
});

test("the agent's AGENTS.md names the same files as the page's For you", () => {
	const text = readFileSync(AGENTS, "utf8").replace(/\n\s*/g, " ");
	const bullet = text.split(/ - /).find((b) => b.includes('under "For you"'));
	assert.ok(bullet, 'AGENTS.md has a bullet naming what goes under "For you"');
	const named = [...bullet.matchAll(/`([^`]+\.md)`/g)].map((m) => m[1]);
	assert.deepEqual([...named].sort(), [...FOR_YOU_NAMES].sort());
});
