import assert from "node:assert/strict";
import test from "node:test";
import { finalVisualResponse } from "../frontend/visual-response-data.js";
import { Lexer } from "../frontend/vendor/message-grammar.js";

const explanation = "The example compares two alternatives.\n\n";
const marker = "```relay-visual\n";
const close = "\n```";
const block = data => marker + JSON.stringify({version: 1, title: "Example", ...data}) + close;
const parse = source => finalVisualResponse(Lexer.lex(source, {gfm: true}))?.data ?? null;
const sample = {type: "bars", items: [{label: "Available", value: 8}, {label: "Zero", value: 0}]};

test("all supported visual blocks preserve numeric zero and missing cells", () => {
  for (const data of [
    sample,
    {type: "kpi", items: [{label: "Missing", value: null}, {label: "Zero", value: 0}]},
    {type: "table", columns: ["Tokens", "Metric"], rows: [[0, "input"], [null, "output"]]},
    {type: "flow", steps: [{label: "Step one"}, {label: "Step two", detail: "Proposed step"}]},
    ...["learning", "hardware", "fallback"].map(calculator => ({type: "calculator", calculator})),
  ]) {
    assert.deepEqual(parse(explanation + block(data) + "\n\n"), {version: 1, title: "Example", ...data});
  }
});

test("malformed JSON, unsafe shapes and unsupported values keep the Markdown fallback", () => {
  for (const data of [
    {...sample, version: 3},
    {...sample, type: "html"},
    {...sample, items: [{label: "Negative", value: -1}]},
    {...sample, items: [{label: "Out of range", value: 1e13}]},
    {...sample, items: [{label: "Invalid type", value: "0"}]},
    {...sample, items: [{label: "ABC\u202e", value: 0}]},
    {...sample, items: [{label: "Unexpected option", value: 0, href: "https://example.com"}]},
    {...sample, title: "x".repeat(4096)},
    {type: "kpi", items: []},
    {type: "table", columns: ["A", "B"], rows: [[0]]},
    {type: "flow", steps: [{label: "Unknown status", status: "completed"}]},
    {type: "calculator", calculator: "hardware", defaults: {purchaseCost: 0}},
  ]) assert.equal(parse(explanation + block(data)), null);
  assert.equal(parse(explanation + marker + "{" + close), null);
  assert.equal(parse(explanation + block(sample).replace('"value":0', '"value":1e400')), null);
});

test("visuals require one closed trailing block after readable prose", () => {
  const valid = block(sample);
  for (const invalid of [
    valid,
    explanation + valid.slice(0, -close.length),
    explanation + valid + "\n\nMore text.",
    explanation + valid + "\n\n" + valid,
    explanation + valid.split("\n").map(line => "> " + line).join("\n"),
    explanation + valid.replaceAll("```", "~~~"),
  ]) assert.equal(parse(invalid), null);
});
