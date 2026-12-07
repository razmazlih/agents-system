import assert from "node:assert/strict";
import test from "node:test";
import { areaOf, areas, readRoute, routeURL } from "../frontend/routes.js";

const root = "http://127.0.0.1:8780/";
test("each single-host destination has one home", () => {
  const ids = Object.values(areas).flat();
  assert.equal(ids.length, 14);
  for (const retired of ["cluster", "clusterPeer"]) {
    assert.equal(areaOf(retired), undefined);
    assert.equal(readRoute(root + "?relay-view=" + retired, {tasks:"Tasks"}, "tasks").unavailable, true);
  }
  assert.equal(new Set(ids).size, ids.length);
  assert.equal(areaOf("operations"),"management");
});
test("direct tabs and projects round trip; denied destinations do not inherit their scope", () => {
  const route = {view:"intelligence",project:"sample",tab:"simulators"};
  const url = routeURL(root, route);
  assert.deepEqual(readRoute(url,{intelligence:"allowed"},"tasks"),{...route,record:null,unavailable:false});
  assert.deepEqual(readRoute(url,{tasks:"allowed"},"tasks"),{view:"tasks",project:"default",record:null,tab:null,unavailable:true});
});
test("pairing and unrecognized route data never enter app history", () => {
  assert.equal(routeURL(root+"#relay-pair=placeholder",{view:"tasks"}),null);
  const url = routeURL(root,{view:"tasks",project:"x/abc",record:"x%20y",tab:"decision"});
  assert.equal(url.href,root+"?relay-view=tasks");
  assert.equal(readRoute(root+"?relay-view=constructor",{tasks:"allowed"},"tasks").unavailable,true);
});
