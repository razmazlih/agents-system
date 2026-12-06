import { strict as assert } from "node:assert";
import { test } from "node:test";
import { concurrentPairs, groupTrace, observedInterval } from "../frontend/execution-trace.js";

function event(kind, node, at) {
  return {kind, detail:{node_id:node}, created_at:at == null ? null : new Date(at).toISOString()};
}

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
