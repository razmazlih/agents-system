import assert from "node:assert/strict";
import test from "node:test";
import { learningControlState } from "../frontend/learning-control-state.js";

test("reports a known model, idle state and authorized toggle", () => {
  assert.deepEqual(learningControlState({status:"idle", model:"test-model", enabled:true},{generation:0}),
    {status:"idle",model:"test-model",enabled:true,canChange:true});
});
test("does not substitute a model or idle state for missing data", () => {
  assert.deepEqual(learningControlState({model:"  "},{}),
    {status:"unreported",model:null,enabled:null,canChange:false});
});
test("disables changes for unsupported status or incomplete control data", () => {
  for (const control of [{status:"later",enabled:true},{status:"constructor",enabled:true},{status:"running",enabled:1}]) {
    assert.equal(learningControlState(control,{generation:2}).canChange,false);
  }
  assert.equal(learningControlState({status:"offline",enabled:false},{}).canChange,false);
});
