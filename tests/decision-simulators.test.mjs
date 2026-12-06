import assert from "node:assert/strict";
import test from "node:test";
import {
  calculateFallback, calculateHardware, calculateLearning,
} from "../frontend/decision-simulators.js";

const learning = { experimentCost: 100, savingPerTask: 0.05, tasks: 3000 };
const hardware = { purchaseCost: 1800, monthlyCloudCost: 180, monthlyOperatingCost: 55 };
const fallback = {
  relaySuccess: 70, relayCost: 0.03, failureDetection: 90, falsePositive: 5,
  fallbackSuccess: 80, fallbackCost: 0.2, tasks: 1000,
};
const near = (actual, expected) => assert.ok(
  Math.abs(actual - expected) < 1e-9, `${actual} differs from ${expected}`,
);

test("learning calculates cumulative and net savings and rounds break-even to whole tasks", () => {
  assert.deepEqual(calculateLearning(learning), { breakEvenTasks: 2000, grossSaving: 150, netSaving: 50 });
  assert.deepEqual(calculateLearning({ experimentCost: 0.28, savingPerTask: 0.01, tasks: 28 }),
    { breakEvenTasks: 28, grossSaving: 0.28, netSaving: 0 });
  assert.deepEqual(calculateLearning({ experimentCost: 1, savingPerTask: 0.3, tasks: 4 }),
    { breakEvenTasks: 4, grossSaving: 1.2, netSaving: 0.2 });
});

test("learning distinguishes zero costs, an empty horizon, and losses", () => {
  assert.deepEqual(calculateLearning({ experimentCost: 0, savingPerTask: 0, tasks: 0 }),
    { breakEvenTasks: 0, grossSaving: 0, netSaving: 0 });
  assert.deepEqual(calculateLearning({ ...learning, tasks: 0 }),
    { breakEvenTasks: 2000, grossSaving: 0, netSaving: -100 });
  assert.deepEqual(calculateLearning({ ...learning, savingPerTask: 0 }),
    { breakEvenTasks: null, grossSaving: 0, netSaving: -100 });
  assert.deepEqual(calculateLearning({ ...learning, savingPerTask: -0.05 }),
    { breakEvenTasks: null, grossSaving: -150, netSaving: -250 });
  assert.deepEqual(calculateLearning({ ...learning, tasks: 0, savingPerTask: -0.05 }),
    { breakEvenTasks: null, grossSaving: 0, netSaving: -100 });
});

test("hardware returns proportional payback months and distinguishes none from immediate", () => {
  assert.deepEqual(calculateHardware(hardware), { monthlySavings: 125, paybackMonths: 14.4 });
  assert.deepEqual(calculateHardware({ ...hardware, monthlyOperatingCost: 180 }),
    { monthlySavings: 0, paybackMonths: null });
  assert.deepEqual(calculateHardware({ ...hardware, monthlyOperatingCost: 181.25 }),
    { monthlySavings: -1.25, paybackMonths: null });
  assert.deepEqual(calculateHardware({ ...hardware, purchaseCost: 0 }),
    { monthlySavings: 125, paybackMonths: 0 });
  assert.deepEqual(calculateHardware({ ...hardware, monthlyCloudCost: 1.02, monthlyOperatingCost: 1.01 }),
    { monthlySavings: 0.01, paybackMonths: 180000 });
});

test("fallback bills for false alarms and only credits recovered failures", () => {
  const result = calculateFallback(fallback);
  near(result.fallbackRate, 0.305);
  near(result.combinedSuccess, 0.916);
  near(result.costPerTask, 0.091);
  near(result.totalCost, 91);
  near(result.costPerSuccessfulTask, 0.091 / 0.916);
  const noFalseAlarms = calculateFallback({ ...fallback, falsePositive: 0 });
  assert.equal(noFalseAlarms.combinedSuccess, result.combinedSuccess);
  assert.ok(noFalseAlarms.costPerTask < result.costPerTask);
});

test("fallback preserves successful originals and handles zero-success and empty scenarios", () => {
  const successfulOnly = calculateFallback({
    ...fallback, relaySuccess: 100, fallbackSuccess: 0, falsePositive: 100, tasks: 0,
  });
  assert.equal(successfulOnly.fallbackRate, 1);
  assert.equal(successfulOnly.combinedSuccess, 1);
  assert.equal(successfulOnly.totalCost, 0);
  near(successfulOnly.costPerSuccessfulTask, 0.23);

  const failuresOnly = calculateFallback({ ...fallback, relaySuccess: 0, failureDetection: 0, falsePositive: 100 });
  assert.deepEqual(failuresOnly, {
    fallbackRate: 0, combinedSuccess: 0, costPerTask: 0.03, totalCost: 30, costPerSuccessfulTask: null,
  });
  const recovered = calculateFallback({ ...fallback, relaySuccess: 3.3, failureDetection: 100, fallbackSuccess: 100 });
  assert.equal(recovered.combinedSuccess, 1);
  const noCost = calculateFallback({ ...fallback, relayCost: 0, fallbackCost: 0 });
  assert.equal(noCost.costPerSuccessfulTask, 0);
});

test("rejects missing, nonnumeric, out-of-range and excess-precision assumptions", () => {
  for (const value of [undefined, null, NaN, Infinity, "100", -1, 10_000_001, 0.001]) {
    assert.equal(calculateLearning({ ...learning, experimentCost: value }), null);
  }
  assert.equal(calculateLearning({ ...learning, tasks: 3.5 }), null);
  assert.equal(calculateHardware({ ...hardware, monthlyOperatingCost: -1 }), null);
  assert.equal(calculateHardware({}), null);
  for (const rate of [-0.1, 101, 99.99, "", undefined]) {
    assert.equal(calculateFallback({ ...fallback, failureDetection: rate }), null);
  }
  assert.equal(calculateFallback({ ...fallback, fallbackCost: 0.00001 }), null);
  assert.equal(calculateFallback(null), null);
});
