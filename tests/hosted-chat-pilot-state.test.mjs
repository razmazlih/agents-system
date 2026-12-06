import {test} from "node:test";
import assert from "node:assert/strict";
import {authorizedHostedChatProject, hostedChatTaskPath, hostedChatRequest, hostedChatTaskID, hostedChatResult} from "../frontend/hosted-chat-pilot-state.js";

const worker = "local-mac-worker";
const model = "sha256:" + "a".repeat(64);
const taskID = "b".repeat(32);
const build = (options={}) => hostedChatRequest({
  text:"שלום",worker,model,requestKey:"request_a",...options,
});

test("hosted task routes are restricted to the supplied isolated project and role", () => {
  assert.equal(hostedChatTaskPath("demo", false, "demo"), "cluster/member/projects/demo/tasks");
  assert.equal(hostedChatTaskPath("demo", true, "demo"), "cluster/projects/demo/tasks");
  for (const project of ["", "default", "../demo", undefined]) assert.equal(hostedChatTaskPath(project, false, "demo"), null);
});

test("new turn is text only, deterministically pinned and limited to one attempt", () => {
  assert.deepEqual(build(), {request_key:"request_a",kind:"prompt",payload:{prompt:"שלום"},
    requirements:{worker_id:worker,model_digest:model},max_attempts:1});
});

test("follow-up passes a server-resolved prior task ID without copying prior text", () => {
  const body = build({previousTaskID:taskID});
  assert.deepEqual(body.payload, {prompt:"שלום",include_dependencies:true});
  assert.deepEqual(body.dependencies,[taskID]);
  assert.equal(build({previousTaskID:"../foreign"}),null);
});

test("reject empty prompts, missing model pin, malformed worker/key and oversized prompt", () => {
  for (const change of [{text:" "},{text:"א".repeat(2001)},{model:"mock"},{worker:".."},{requestKey:""}]) assert.equal(build(change), null);
});

test("only retain valid task IDs", () => {
  assert.equal(hostedChatTaskID({id:taskID}), taskID);
  assert.equal(hostedChatTaskID({id:"https://others.invalid/"}), null);
});

test("fails closed for wrong ID, foreign ownership, missing result evidence, or mismatched pin", () => {
  const record = {id:taskID,owned:true,status:"succeeded",worker_id:worker,
    selected_model:{digest:model},result:{answer:"יאללה",model_digest:model}};
  assert.equal(hostedChatResult({...record,id:"wrong"},taskID,build(),true).status, "denied");
  assert.equal(hostedChatResult({...record,owned:false},taskID,build(),false).status, "denied");
  assert.equal(hostedChatResult({...record,result:{answer:"לא אומת"}},taskID,build(),false).status, "unverified");
  assert.equal(hostedChatResult({...record,worker_id:"different"},taskID,build(),false).status, "unverified");
  assert.equal(hostedChatResult(record,taskID,build(),false).answer, "יאללה");
});

test("waiting or failure cannot fabricate a result", () => {
  assert.deepEqual(hostedChatResult({id:taskID,owned:true,status:"queued",waiting_reason:"no_eligible_worker"},taskID,build(),false),
    {status:"queued",reason:"no_eligible_worker"});
  assert.deepEqual(hostedChatResult({id:taskID,owned:true,status:"failed"},taskID,build(),false),{status:"failed"});
});

test("chat mount is off by default and requires the authenticated synthetic-project flag and member submit grant", () => {
  const authorized = {hosted:true,admin:false,pilot:{project_id:"demo",synthetic_only:true},project:"demo",permissions:["read","submit"]};
  assert.equal(authorizedHostedChatProject(authorized),"demo");
  for (const denied of [{project:"other"},{pilot:null},{pilot:{project_id:"demo",synthetic_only:"true"}},
    {permissions:["read"]},{hosted:false},{admin:true}]) assert.equal(authorizedHostedChatProject({...authorized,...denied}),null);
});
