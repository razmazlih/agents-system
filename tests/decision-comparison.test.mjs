import assert from "node:assert/strict";
import test from "node:test";
import { recordedComparison } from "../frontend/decision-comparison.js";

const fixture = () => ({
  version:1, evidence:"recorded", costBasis:"metered", reference:"fixture-receipt", protocol:"frozen-v1", grader:"rules-v1",
  tools:["read"], taskIds:["case-a","case-b"],
  arms:[["First", 1],["Second", 2]].map(([name,costUSD])=>({
    name, systemVersion:"revision", modelVersion:"model-v1", strategy:"direct",
    budget:{seconds:12,tokens:2048,costUSD:3},
    results:[
      {taskId:"case-a",status:"pass",seconds:2,tokens:40,costUSD},
      {taskId:"case-b",status:"pass",seconds:0,tokens:0,costUSD:0},
    ],
  })),
});

test("finds the lowest cost at a documented matched quality threshold and preserves zero", () => {
  const comparison = recordedComparison(fixture(), 1);
  assert.equal(comparison.budget, "equal");
  assert.equal(comparison.paired, true);
  assert.deepEqual(comparison.cheapest, ["First"]);
  assert.equal(comparison.summaries[0].seconds, 1);
  assert.equal(comparison.summaries[0].tokens, 40);
  assert.equal(comparison.summaries[0].costPerSuccess, .5);
});
test("shows paired regressions and refuses to rank under unequal or unknown limits", () => {
  const data = fixture();
  data.arms[1].results[0].status = "fail";
  data.arms[1].budget.seconds++;
  let result = recordedComparison(data, .4);
  assert.equal(result.summaries[1].regressions, 1);
  assert.equal(result.budget, "unequal");
  assert.deepEqual(result.cheapest, []);
  data.arms[0].budget.seconds = null;
  result = recordedComparison(data, .4);
  assert.equal(result.budget, "unknown");
  assert.deepEqual(result.cheapest, []);
});
test("blocks ranking for non-recorded evidence, missing outcomes and missing costs", () => {
  for (const evidence of ["fixture","mock","synthetic","estimate"]) {
    const data = fixture();
    data.evidence = evidence;
    assert.deepEqual(recordedComparison(data).cheapest, []);
  }
  const data = fixture();
  delete data.costBasis;
  assert.deepEqual(recordedComparison(data).cheapest, []);
  data.costBasis = "verified_incremental";
  data.arms[1].results[0].costUSD = null;
  assert.deepEqual(recordedComparison(data).cheapest, []);
  assert.equal(recordedComparison(data).summaries[1].costPerSuccess, null);
  data.arms[1].results[0].status = "blocked";
  assert.equal(recordedComparison(data).paired, false);
  data.arms[1].results = [];
  assert.equal(recordedComparison(data).summaries[1].quality, null);
});
test("rejects duplicate results, foreign tasks, invalid measurements and extra fields", () => {
  for (const change of [
    data=>{ data.arms[0].results[0].taskId = "case-b"; },
    data=>{ data.arms[0].results[0].taskId = "foreign"; },
    data=>{ data.arms[0].results[0].seconds = Infinity; },
    data=>{ data.arms[0].results[0].tokens = .5; },
    data=>{ data.arms[0].results[0].costUSD = -1; },
    data=>{ data.arms[0].results[0].token = 10; },
    data=>{ data.arms[0].name = "hidden\u202Etext"; },
  ]) {
    const data = fixture();
    change(data);
    assert.equal(recordedComparison(data).error,"schema");
  }
});

test("requires recorded resource use within the stated limits", () => {
  const data = fixture();
  data.arms[0].results[0].seconds = 20;
  const comparison = recordedComparison(data);
  assert.equal(comparison.exceeded, true);
  assert.deepEqual(comparison.cheapest, []);
});

test("preserves equal recorded costs despite floating point summation", () => {
  const data = fixture();
  data.arms[0].results[0].costUSD = .1;
  data.arms[0].results[1].costUSD = .2;
  data.arms[1].results[0].costUSD = .3;
  assert.deepEqual(recordedComparison(data).cheapest, ["First","Second"]);
});
