import assert from "node:assert/strict";
import test from "node:test";
import { learningSetupCommand } from "../frontend/learning-worker-enrollment.js";

const cluster="b".repeat(32);
test("learning install command carries HTTPS and public identifiers only",()=>{
  const cmd=learningSetupCommand("https://relay.example.test","office-2",cluster);
  assert.equal(cmd,`python -m scripts.learning_worker_setup install --origin https://relay.example.test --worker-id office-2 --cluster-id ${cluster}`);
  assert(!/token|bearer|password/i.test(cmd));
  assert(learningSetupCommand("https://relay.example.test:8443","office-2",cluster).includes(":8443"));
});
test("unsafe and noncanonical command arguments are rejected",()=>{
  for(const input of ["http://relay.example.test","https://localhost",
    "https://a.example.test/child","https://a.example.test#fragment","https://x@a.example.test","https://a.example.test?key=yes"]) {
    assert.equal(learningSetupCommand(input,"office",cluster),null);
  }
  assert.equal(learningSetupCommand("https://a.example.test","office;date",cluster),null);
  assert.equal(learningSetupCommand("https://a.example.test","office","$/secret"),null);
});
