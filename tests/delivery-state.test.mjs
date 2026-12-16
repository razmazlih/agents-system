import assert from "node:assert/strict";
import test from "node:test";
import { deliveryState } from "../frontend/delivery-state.js";

const state = (status, completion, extra = {}) => deliveryState({
  status, result: {delivery:{revision:"saved"}, completion:{status:completion}, ...extra},
}, en => en)[0];

test("saved links do not by themselves prove verification", () => {
  assert.equal(state("completed"), "waiting");
  assert.equal(state("completed", "verified"), "verified");
  assert.equal(state("completed", "waiting_for_delivery"), "waiting");
  assert.equal(state("completed", "verified_checks"), "passed");
  assert.equal(state("completed", "verified", {simulated:true}), "waiting");
  assert.equal(state("completed", "verified", {repository:{adoption:{candidate_id:"candidate"}}}), "review");
  assert.equal(state("completed", "verified", {application:{candidate_revision:"candidate"}}), "review");
});

test("incomplete, stopped and unsuccessful runs override stale receipts", () => {
  assert.equal(state("running", "verified"), "running");
  assert.equal(state("failed", "verified"), "failed");
  assert.equal(state("cancelled", "verified"), "inactive");
  assert.equal(state("completed", "partial"), "waiting");
  assert.equal(state("completed", "project_conflict"), "waiting");
  assert.equal(state("cancelled", "project_conflict"), "inactive");
  assert.equal(state("completed", "blocked"), "failed");
});
