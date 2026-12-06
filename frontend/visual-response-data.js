// The only model-controlled values accepted by the shared visual components.
const MAX_BLOCK_CHARS = 4096;
const CALCULATORS = new Set(["learning", "hardware", "fallback"]);
const TYPES = new Set(["bars", "kpi", "table", "flow", "calculator"]);

const count = (values, max) => Array.isArray(values) && values.length >= 1 && values.length <= max;
const record = (value, required, optional = []) =>
  value !== null && typeof value === "object" && !Array.isArray(value) &&
  required.every(key => Object.hasOwn(value, key)) &&
  Object.keys(value).every(key => required.includes(key) || optional.includes(key));
const text = (value, max = 96) =>
  typeof value === "string" && value.length <= max && !!value.trim() &&
  !/[\p{Cc}\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/u.test(value);
const number = value => Number.isFinite(value) && Math.abs(value) <= 1e12;
const cell = value => number(value) || text(value, 160) || value === null;

function readData(source) {
  if (source.length > MAX_BLOCK_CHARS) return null;
  let data;
  try {
    data = JSON.parse(source);
  } catch {
    return null;
  }
  if (data?.version !== 1 || !TYPES.has(data.type) || !text(data.title)) return null;
  const shape = (...keys) => record(data, ["version", "type", "title", ...keys]);
  switch (data.type) {
    case "bars":
      return shape("items") && count(data.items, 8) && data.items.every(item =>
        record(item, ["label", "value"]) && text(item.label) && number(item.value) && item.value >= 0)
        ? data : null;
    case "kpi":
      return shape("items") && count(data.items, 4) && data.items.every(item =>
        record(item, ["label", "value"], ["detail"]) && text(item.label) && cell(item.value) &&
        (!Object.hasOwn(item, "detail") || text(item.detail, 160))) ? data : null;
    case "table":
      return shape("columns", "rows") && count(data.columns, 6) && data.columns.every(label => text(label)) &&
        count(data.rows, 12) && data.rows.every(row =>
          Array.isArray(row) && row.length === data.columns.length && row.every(cell)) ? data : null;
    case "flow":
      return shape("steps") && count(data.steps, 8) && data.steps.every(step =>
        record(step, ["label"], ["detail"]) && text(step.label) &&
        (!Object.hasOwn(step, "detail") || text(step.detail, 160))) ? data : null;
    case "calculator":
      return shape("calculator") && CALCULATORS.has(data.calculator) ? data : null;
    default:
      return null;
  }
}

export function finalVisualResponse(tokens) {
  const index = tokens.findLastIndex(token => token.type !== "space");
  if (index < 1) return null;
  const token = tokens[index];
  if (token.type !== "code" || token.lang !== "relay-visual" ||
      token.raw.length > MAX_BLOCK_CHARS + 32 ||
      !/^```relay-visual\n[\s\S]*\n```[ \t]*\n*$/.test(token.raw)) return null;
  const preceding = tokens.slice(0, index);
  if (!preceding.some(item => item.type === "paragraph" && item.text.trim()) ||
      preceding.some(item => item.type === "code" && item.lang === "relay-visual")) return null;
  const data = readData(token.text);
  return data ? {data, index} : null;
}
