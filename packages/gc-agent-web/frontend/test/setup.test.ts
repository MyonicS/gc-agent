import { test } from "node:test";
import assert from "node:assert/strict";
import { band, costLine, gcLine, gcStatus, idleLine, keyWarning, setupState } from "../src/logic/setup.ts";
import { flowBar, flowNumber } from "../src/logic/run.ts";

const now = Date.parse("2026-11-16T14:05:00");
const kill = (by: string | null = "Anna") => ({ engaged: true, since: "2026-11-16T14:02:00", by });
const off = { engaged: false, since: null, by: null };

test("the band comes from KILL alone, never from a button", () => {
	assert.equal(band({ kill: off, gas: null, plan: { running: true, phase: "gc_finishing" } }, null, now), null);
	assert.equal(band(null, null, now), null);
	const b = band({ kill: kill(), gas: null, plan: null }, null, now)!;
	assert.equal(b.title, "Emergency stop engaged at 14:02 by Anna");
	const hand = band({ kill: kill(null), gas: null, plan: null }, null, now)!;
	assert.match(hand.title, /made by hand, no name/);
});

test("the band's flows come from gas.json alone: a KILL with no gas.json is unknown, never safe", () => {
	const b = band({ kill: kill(), gas: null, plan: null }, { busy: false }, now)!;
	assert.equal(b.flows.ok, false);
	assert.match(b.flows.text, /flows unknown/);
	const safe = band({ kill: kill(), plan: null, gas: { read_at: "2026-11-16T14:04:00",
		devices: { N2: { setpoint: 0, readback: 0, unit: "ml/min", safe_value: 0, error: null } } } }, null, now)!;
	assert.equal(safe.flows.ok, true);
	assert.match(safe.flows.text, /all flows at their safe values \(read 1 min ago\)/);
	const open = band({ kill: kill(), plan: null, gas: { read_at: "2026-11-16T14:04:00",
		devices: { N2: { setpoint: 20, readback: 19.8, unit: "ml/min", safe_value: 0, error: null } } } }, null, now)!;
	assert.deepEqual([open.flows.ok, open.flows.unsafe], [false, ["N2"]]);
});

test("GC: method finishing from plan.json, else what the GC server said and when", () => {
	assert.equal(gcLine({ running: true, phase: "gc_finishing", gas_safe_at: "2026-11-16T14:02:30" }, null), "GC: method finishing, since 14:02");
	assert.equal(gcLine(null, null), "GC: asking the GC server");
	assert.equal(gcLine(null, { busy: true, status: null, asked: now }), "GC: busy (asked at 14:05)");
	assert.equal(gcLine(null, { busy: false, status: "idle", asked: now }), "GC: idle (asked at 14:05)");
	assert.equal(gcLine(null, { error: "no answer from the GC server (ConnectError)", asked: now }),
		"GC: unknown, no answer from the GC server (ConnectError)");
	assert.ok(!gcLine(null, { busy: false, status: { a: 1 } as any, asked: now }).includes("object"));
});

test("the Tiled key: a warning only within a month, and once it has expired", () => {
	assert.equal(keyWarning(null, now), null);
	assert.equal(keyWarning("2027-03-01T00:00:00Z", now), null);
	assert.equal(keyWarning("2026-12-01T12:00:00Z", now), "the Tiled key expires on 2026-12-01");
	assert.equal(keyWarning("2026-11-01T00:00:00Z", now), "the Tiled key has expired");
});

test("the watchdog's idle finding shows only while the agent is quiet", () => {
	const idle = { detail: "x", since: "2026-11-16T13:40:00" };
	assert.equal(idleLine(idle, { working: false, asking: false }), "the agent is idle since 13:40");
	assert.equal(idleLine(idle, { working: true, asking: false }), null);
	assert.equal(idleLine(idle, { working: false, asking: true }), null);
	assert.equal(idleLine(null, { working: false, asking: false }), null);
});

test("a setup's state: the emergency stop first, even with no connection to its bridge", () => {
	const s = (extra: any = {}) => ({ connected: true, bridge: {}, dialogs: [], files: { kill: off, plan: null }, ...extra });
	assert.equal(setupState(undefined).text, "no connection");
	assert.equal(setupState(s({ connected: false, files: { kill: kill(), plan: null } })).text, "emergency stop engaged");
	assert.equal(setupState(s({ connected: false })).text, "no connection");
	assert.equal(setupState(s({ dialogs: [{}] })).text, "waiting for you");
	assert.equal(setupState(s({ bridge: { state: "running", working: true, compacting: true } })).text, "compacting");
	assert.equal(setupState(s({ bridge: { state: "no_campaign" }, files: { kill: off, plan: { running: true } } })).text, "running a plan");
	assert.equal(setupState(s({ bridge: { state: "running", working: true } })).text, "working");
	assert.equal(setupState(s({ bridge: { state: "running" } })).text, "idle");
});

test("the GC's card: a word, a line below, its state's colour", () => {
	const now = Date.parse("2026-11-16T14:05:00");
	assert.deepEqual(gcStatus(null, { busy: true, status: null, asked: now }), { word: "Busy", detail: "asked at 14:05", cls: "running" });
	assert.deepEqual(gcStatus(null, { busy: false, status: "idle", asked: now }), { word: "Idle", detail: "asked at 14:05", cls: "" });
	assert.equal(gcStatus(null, null).cls, "offline");
	assert.deepEqual(gcStatus(null, { error: "no answer", asked: now }), { word: "Unknown", detail: "no answer", cls: "offline" });
	assert.equal(gcStatus({ running: true, phase: "gc_finishing", gas_safe_at: "2026-11-16T14:02:30" }, null).word, "Method finishing");
});

test("a gas device's bar: filled to the readback, a mark at the setpoint, off beyond 5 %", () => {
	const d = { setpoint: 20, readback: 19.9, unit: "ml/min", safe_value: 0, max: 50, error: null };
	assert.deepEqual(flowBar(d), { fill: 39.8, mark: 40, off: false });
	assert.equal(flowBar({ ...d, readback: 18.5 })!.off, true);                 // 7.5 % below
	assert.deepEqual(flowBar({ ...d, setpoint: 0, readback: 0 }), { fill: 0, mark: null, off: false });
	assert.equal(flowBar({ ...d, readback: 80 })!.fill, 100);                   // never past the bar's end
	assert.equal(flowBar({ ...d, max: null }), null);                           // no max known: the numbers only
	assert.equal(flowBar({ ...d, max: undefined }), null);                      // a gas.json from before the max
	assert.equal(flowBar({ ...d, error: "no answer", readback: null }), null);
	assert.deepEqual([flowNumber(19.94), flowNumber(150.4), flowNumber(null)], ["19.9", "150", "?"]);
});

test("the active campaign's cost: dollars, under a cent, replies not priced", () => {
	assert.equal(costLine(null), null);
	const none = costLine({ usd: 0, unknown: 0, since: null })!;
	assert.equal(none.text, "Model cost: $0.00");
	assert.match(none.title, /nothing billed yet/);
	assert.equal(costLine({ usd: 0.004, unknown: 0, since: "2026-11-30T08:01:00+00:00" })!.text,
		"Model cost: under $0.01");
	const some = costLine({ usd: 3.4171, unknown: 2, since: "2026-11-30T08:01:00+00:00" })!;
	assert.equal(some.text, "Model cost: $3.42 + 2 replies not priced");
	assert.match(some.title, /counted since 2026-11-30/);
	assert.equal(costLine({ usd: 1, unknown: 1, since: null })!.text, "Model cost: $1.00 + 1 reply not priced");
});
