import { strict as assert } from "node:assert";
import { test } from "node:test";
import { concurrentPairs, groupTrace, observedInterval, updateModelRoutes } from "../frontend/execution-trace.js";

function event(kind, node, at) {
  return {kind, detail:{node_id:node}, created_at:at == null ? null : new Date(at).toISOString()};
}

test("draft actions stay in the execution trace and never count as a completed node", () => {
  const steps = ["node.started", "engineering.adapting", "engineering.advised", "engineering.observed"];
  const events = steps.map((kind, index) => event(kind, "implementation", index));
  assert.equal(observedInterval(events), null);
  const groups = groupTrace(events);
  assert.equal(groups.size, 1);
  assert.deepEqual(groups.get("implementation"), events);
});

test("the latest measured interval excludes an unfinished repeat and retains measured zero", () => {
  const start = event("node.started", "a", 1);
  const end = event("node.completed", "a", 1);
  const retry = event("node.started", "a", 3);
  assert.deepEqual(observedInterval([start, end]), [1, 1]);
  assert.equal(observedInterval([start, end, retry]), null);
  assert.equal(observedInterval([start, event("node.completed", "a")]), null);
  assert.equal(observedInterval([event("node.completed", "a", 3)]), null);
  assert.deepEqual(observedInterval([start, end, retry, event("node.failed", "a", 5)]), [3, 5]);
});

test("overlap requires positive measured intersection for an eligible pair", () => {
  const events = [
    event("node.started", "a", 0), event("node.completed", "a", 5),
    event("node.started", "b", 3), event("node.completed", "b", 7),
    event("node.started", "c", 7), event("node.completed", "c", 12),
    event("node.started", "d", 4),
    event("answer_delta", "d", 5),
  ];
  const groups = groupTrace(events);
  assert.equal(groups.get("d").length, 1);
  assert.deepEqual(concurrentPairs(groups, ["a", "b", "c", "d"]), [["a", "b"]]);
  assert.deepEqual(concurrentPairs(groups, ["a", "b", "c", "d"], () => false), []);
});

test("a failed dispatch clears only its live model and a later retry becomes active", () => {
  const pending = new Map();
  const update = (kind, detail) => updateModelRoutes(pending, {kind, detail});
  update("model.route", {node_id:"a", phase:"dispatch", model:"first"});
  update("model.route", {node_id:"b", phase:"queued", model:"other"});
  update("model.route", {node_id:"a", phase:"failed", model:"first"});
  assert.deepEqual([...pending.keys()], ["b"]);

  update("model.route", {node_id:"a", phase:"dispatch", model:"retry", fallback_reason:"timeout"});
  assert.equal(pending.get("a").model, "retry");
  update("model.call", {node_id:"a", model:"retry"});
  assert.deepEqual([...pending.keys()], ["b"]);
});
