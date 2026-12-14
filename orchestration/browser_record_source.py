"""Render a validated record schema as a standalone local collection."""

from hashlib import sha256
from html import escape
import json

from .browser_static import ENTRY_FORM_STYLE, static_page


def render_records(title: str, fields: list[dict], *, hebrew: bool) -> dict[str, str]:
    def label(en, he):
        return he if hebrew else en

    schema = json.dumps([title, fields], sort_keys=True, ensure_ascii=False)
    key = "relay-records-v1-" + sha256(schema.encode()).hexdigest()
    controls = []
    for i, field in enumerate(fields):
        kind = field["type"]
        attrs = f'id="field{i}" data-kind="{escape(kind)}" required'
        if kind == "status":
            control = (f'<select {attrs}><option value="open">{label("Open", "פתוח")}</option>'
                       f'<option value="done">{label("Done", "הושלם")}</option></select>')
        else:
            options = {"text": 'maxlength="160" dir="auto"', "amount": 'step="0.01"', "number": 'step="any"'}
            input_type = "number" if kind == "amount" else escape(kind)
            control = f'<input {attrs} type="{input_type}" {options.get(kind, "")}>'
        controls.append(f'<label><span>{escape(field["label"])}</span>{control}</label>')
    body = f"""  <main data-key="{key}">
    <header><h1>{escape(title)}</h1><div>{label("Records", "רשומות")} <output id="count">0</output></div></header>
    <form>
      {"".join(controls)}
      <div class="actions"><button id="save" type="button">{label("Save", "שמירה")}</button>
        <button id="cancel" type="button" hidden>{label("Cancel", "ביטול")}</button></div>
    </form>
    <div id="notice" role="alert"></div><div id="storage" role="status"></div>
    <section><label>{label("Search", "חיפוש")} <input type="search" id="search" dir="auto"></label>
      <div id="totals" aria-live="polite"></div></section>
    <ul id="entries"></ul><p id="empty"></p>
  </main>"""
    return static_page(title, body, styles=_STYLE, script=_SCRIPT, hebrew=hebrew, color_scheme=True)


_STYLE = ENTRY_FORM_STYLE + """
:root { --card:#fff; --line:#d9e3f2; --muted:#52627a; --sub:#eaf2ff; --error:#aa2338; }
@media (prefers-color-scheme: dark) {
  :root { --card:#12213d; --line:#354967; --muted:#c4d2ea; --sub:#20385c; --error:#ffadb6; }
}
* { box-sizing:border-box; min-inline-size:0; }
main { max-inline-size:66rem; overflow-wrap:anywhere; font-variant-numeric:tabular-nums; }
header,section,.actions,#totals { display:flex; flex-wrap:wrap; align-items:center; gap:.75rem; }
header,section { justify-content:space-between; margin-block:1.5rem 1rem; }
h1 { margin:0; font-size:clamp(1.6rem,4vw,2.35rem); }
header div,#totals span { background:var(--sub); padding:.5rem 1rem; border-radius:1.5rem; }
form,li { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,10rem),1fr));
  gap:1rem; align-items:end; padding:1rem; background:var(--card); border:1px solid var(--line);
  border-radius:1rem; box-shadow:0 .25rem 1.25rem #071a3a08; }
label span,small,#empty,#storage { color:var(--muted); }
input,select,button { min-block-size:2.75rem; font:inherit; padding:.625rem; border-radius:.625rem; }
input,select { inline-size:100%; background:var(--card); color:inherit; border:1px solid #7b8ba5; }
button { flex:auto; font-weight:600; }
button:not(#save) { color:inherit; background:var(--sub); }
button.delete,#notice { color:var(--error); }
button:hover { box-shadow:inset 0 0 0 2px #7b8ba5; }
:focus-visible { outline:3px solid #155eef; outline-offset:2px; }
ul { list-style:none; padding:0; } li { align-items:center; } bdi { display:block; white-space:pre-wrap; }
output { font-weight:700; } #empty { text-align:center; padding-block:2rem; }
"""

_SCRIPT = r"""const get = id => document.getElementById(id);
const form = document.querySelector("form"), fields = [...form.querySelectorAll("[data-kind]")];
const key = document.querySelector("main").dataset.key, search = get("search"), list = get("entries");
const t = (en, he) => document.documentElement.lang === "he" ? he : en;
const amounts = [], pairs = [], labels = fields.map(f => f.previousElementSibling.textContent);
fields.forEach((f, i) => {
  if (f.dataset.kind === "amount") amounts.push(i);
  if (f.type === "time" && fields[i+1]?.type === "time" && !pairs.includes(i-1)) pairs.push(i);
});
const minutes = time => Number(time.slice(0,2))*60 + Number(time.slice(3,5));
const duration = (row, i) => (minutes(row[i+1]) - minutes(row[i]) + 1440) % 1440;
const hours = value => String(Number((value/60).toFixed(2)));
const money = /^-?(?:\d+(?:\.\d{0,2})?|\.\d{1,2})$/;
function cents(value) {
  const [whole, part=""] = value.replace("-", "").split(".");
  return (value.startsWith("-") ? -1n : 1n) * BigInt(whole + part.padEnd(2, "0"));
}
function decimal(value) {
  const digits = String(value < 0n ? -value : value).padStart(3,"0");
  return (value < 0n ? "-" : "") + digits.slice(0,-2) + "." + digits.slice(-2);
}
function valid(row) {
  return Array.isArray(row) && row.length === fields.length && row.every((v,i) =>
    typeof v === "string" && v.trim() && (!amounts.includes(i) || money.test(v)) &&
    (fields[i].type !== "select-one" || v === "open" || v === "done")) && pairs.every(i => duration(row,i));
}
let records = [], editing = null, writable = true;
function temporary() {
  writable = false;
  get("storage").textContent = t("Changes are temporary in this view.", "השינויים בתצוגה זו זמניים.");
}
try {
  const saved = JSON.parse(localStorage.getItem(key) || "[]");
  if (!Array.isArray(saved) || !saved.every(valid)) throw new TypeError();
  records = saved;
} catch { temporary(); }
function add(parent, tag, text, cls="") {
  const node = document.createElement(tag);
  node.className = cls; node.textContent = text; parent.append(node);
  return node;
}
function edit(row) {
  editing = row; get("cancel").hidden = !row; get("notice").textContent = "";
  if (row) fields.forEach((f,i) => f.value = row[i]); else form.reset();
  fields[0].focus();
}
function commit(next) {
  if (writable) try { localStorage.setItem(key, JSON.stringify(next)); } catch { temporary(); }
  records = next; render();
}
function render() {
  const totals = get("totals"), visible = [], query = search.value.trim().toLowerCase();
  list.replaceChildren(); totals.replaceChildren();
  for (const row of records) {
    const values = row.map((v,i) => fields[i].type === "select-one" ? fields[i].options[Number(v==="done")].text : v);
    if (!values.some(v => v.toLowerCase().includes(query))) continue;
    visible.push(row);
    const item = add(list,"li","");
    function cell(label, value, cls) {
      const box = add(item,"div","");
      add(box,"small",label); add(box,"bdi",value,cls);
    }
    values.forEach((v,i) => cell(labels[i],v,"value"+i));
    pairs.forEach(i => cell(t("Hours","שעות"), hours(duration(row,i)), "hours"));
    const buttons = add(item,"div","","actions");
    add(buttons,"button",t("Edit","עריכה"),"edit").onclick = () => edit(row);
    add(buttons,"button",t("Delete","מחיקה"),"delete").onclick = () => {
      if (editing === row) edit(null);
      commit(records.filter(other => other !== row));
    };
  }
  get("count").textContent = visible.length;
  get("empty").textContent = visible.length ? "" : query ? t("No matches","אין תוצאות") : t("No records yet","עדיין אין רשומות");
  function total(label, value, id) {
    add(add(totals,"span",label+" "),"output",value).id = id;
  }
  amounts.forEach((i,n) => total(t("Total ","סה״כ ")+labels[i],
    decimal(visible.reduce((a,r) => a+cents(r[i]),0n)), "total"+(n||"")));
  pairs.forEach((i,n) => total(t("Total hours","סה״כ שעות"),
    hours(visible.reduce((a,r) => a+duration(r,i),0)), "hours"+(n||"")));
}
get("save").onclick = () => {
  const row = fields.map(f => f.value);
  if (!form.checkValidity() || !valid(row)) {
    get("notice").textContent = pairs.some(i => row[i] && row[i]===row[i+1])
      ? t("Choose different start and end times.","שעות ההתחלה והסיום חייבות להיות שונות.")
      : t("Check all required fields.","יש למלא את כל השדות בערכים תקינים.");
    return;
  }
  search.value = "";
  commit(editing ? records.map(old => old === editing ? row : old) : [row,...records]);
  edit(null);
};
get("cancel").onclick = () => edit(null);
form.onsubmit = event => event.preventDefault();
form.onkeydown = event => {
  if (event.key === "Enter" && !event.isComposing && event.target.matches("input")) {
    event.preventDefault(); get("save").click();
  }
};
search.oninput = render;
render();
"""
