import { strict as assert } from "node:assert";
import { test } from "node:test";
import grade from "./browser/grade-reasoning.cjs";

test("live browser reasoning judge checks that each price belongs to the right item", () => {
  assert.equal(grade.gradeReasoningPrices('{"notebook":10,"pen":2}'), true);
  for (const bad of ['{"pen":10,"notebook":2}', '{"pen":"2","notebook":10}', '{"pen":2,"notebook":10,"guess":true}', '2 and 10']) {
    assert.equal(grade.gradeReasoningPrices(bad), false, bad);
  }
});
