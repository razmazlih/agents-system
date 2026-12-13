import { el } from "./dom.js";

const text = value => typeof value === "number" && Number.isFinite(value) || typeof value === "string" ? String(value) : "—";
const number = value => typeof value === "number" && Number.isFinite(value);
const locale = () => document.documentElement.lang || "en";
const translated = (en, he) => locale() === "he" ? he : en;
const format = value => number(value) ? new Intl.NumberFormat(locale(), { maximumFractionDigits: 2 }).format(value) : "—";

export function visualKpis(items) {
  return el("dl", {class:"visual-kpis"}, items.map(({label, value, detail}) =>
    el("div", {class:"visual-kpi"},
      el("dt", {}, text(label)),
      el("dd", {class:"visual-kpi-value"}, el("bdi", {dir:"auto"}, text(value))),
      detail == null ? null : el("dd", {class:"visual-kpi-detail"}, text(detail)))));
}

export function visualBars({label, items, max}) {
  const limit = number(max) && max > 0 ? max : Math.max(1, ...items.map(item => number(item.value) ? item.value : 0));
  return el("ul", {class:"visual-bars", "aria-label":text(label)}, items.map(item => {
    const track = el("span", {class:"visual-bar-track", "aria-hidden":"true"});
    if (number(item.value) && item.value >= 0) {
      const fill = el("span", {class:"visual-bar-fill"});
      if (["completed","failed","interrupted","cancelled","active"].includes(item.tone))
        fill.dataset.tone = item.tone;
      fill.style.inlineSize = Math.min(100, item.value / limit * 100) + "%";
      track.append(fill);
    }
    return el("li", {}, el("span", {dir:"auto"}, text(item.label)), track,
      el("bdi", {}, item.display == null ? format(item.value) : text(item.display)));
  }));
}

export function visualFlow({label, steps}) {
  return el("ol", {class:"visual-flow", "aria-label":text(label)}, steps.map(step =>
    el("li", {}, el("strong", {dir:"auto"}, text(step.label)),
      step.status == null ? null : el("span", {class:"visual-flow-status", dir:"auto"}, text(step.status)),
      step.detail == null ? null : el("p", {dir:"auto"}, text(step.detail)))));
}

export function visualTable({label, columns, rows, sortState = {}}) {
  const body = el("tbody");
  const sortButtons = [];
  let sortKey = sortState.key;
  let descending = sortState.descending === true;
  function draw() {
    const column = columns.find(item => item.key === sortKey);
    const sorted = column ? [...rows].sort((left, right) => {
      const a = left[column.key], b = right[column.key];
      const valid = value => column.numeric ? number(value) : value != null;
      if (!valid(a) || !valid(b)) return Number(valid(b)) - Number(valid(a));
      const order = column.numeric ? a - b : text(a).localeCompare(text(b), locale());
      return descending ? -order : order;
    }) : rows;
    for (const [key, header] of sortButtons) {
      if (key === sortKey) header.setAttribute("aria-sort", descending ? "descending" : "ascending");
      else header.removeAttribute("aria-sort");
      header.querySelector("span").textContent = key === sortKey ? (descending ? "↓" : "↑") : "↕";
    }
    body.replaceChildren(...sorted.map(row => el("tr", {}, columns.map(({key, numeric, display}) =>
      el("td", {class:numeric ? "numeric" : null}, el("bdi", {dir:numeric ? "ltr" : "auto"}, display ? text(display(row[key], row)) : numeric ? format(row[key]) : text(row[key])))))));
  }
  const headers = columns.map(({key, label:title}) => {
    const header = el("th", {scope:"col"}, el("button", {type:"button", onclick:() => {
      descending = sortKey === key && !descending;
      sortKey = key;
      Object.assign(sortState,{key,descending});
      draw();
    }}, text(title), el("span", {"aria-hidden":"true"}, "↕")));
    sortButtons.push([key, header]);
    return header;
  });
  draw();
  return el("div", {class:"visual-table-scroll", tabindex:"0", role:"region", "aria-label":text(label)},
    el("table", {class:"visual-table"}, el("caption", {class:"visual-sr"}, text(label)),
      el("thead", {}, el("tr", {}, headers)), body));
}

export function visualTrend({label, points, series}) {
  const max = Math.max(1, ...points.flatMap(point => series.map(({key}) => point[key]).filter(number)));
  const ns = "http://www.w3.org/2000/svg";
  function svg(tag, attrs) {
    const node = document.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    return node;
  }
  const chart = svg("svg", {viewBox:"0 0 500 145", class:"visual-trend-plot", "aria-hidden":"true"});
  const figure = el("figure", {class:"visual-trend", "aria-label":text(label)});
  for (const y of [12, 68, 124]) chart.append(svg("line", {x1:28, y1:y, x2:484, y2:y, class:"visual-trend-grid"}));
  for (const [value, y] of [[max, 12], [0, 124]]) {
    const axis = svg("text", {x:23, y:y+4, "text-anchor":"end"});
    axis.textContent = format(value);
    chart.append(axis);
  }
  series.forEach(({key, label:seriesLabel}, index) => {
    const style = index % 2 ? "visual-trend-alt" : "visual-trend-main";
    let path = "", continuing = false;
    const marks = [];
    points.forEach((point, position) => {
      const value = point[key];
      if (!number(value) || value < 0) {
        continuing = false;
        return;
      }
      const x = points.length > 1 ? 28 + position / (points.length - 1) * 456 : 256;
      const y = 124 - value / max * 112;
      path += (continuing ? " L" : " M") + x + " " + y;
      const mark = svg("circle", {cx:x, cy:y, r:points.length > 30 ? 2 : 4, class:style});
      const title = svg("title", {});
      title.textContent = [text(point.date), text(seriesLabel), format(value)].join(" · ");
      mark.append(title);
      marks.push(mark);
      continuing = true;
    });
    chart.append(svg("path", {d:path, class:style}), ...marks);
  });
  figure.append(chart, el("div", {class:"visual-trend-axis", dir:"ltr"},
    el("span", {}, text(points[0]?.date)), el("span", {}, points.length > 1 ? text(points.at(-1).date) : "")),
  el("figcaption", {}, series.map(({label:title}, i) =>
    el("span", {class:i % 2 ? "visual-trend-alt" : "visual-trend-main"}, text(title)))),
  el("details", {class:"visual-details"}, el("summary", {}, translated("View chart data", "נתוני התרשים")),
    visualTable({label, rows:points, columns:[{label:translated("UTC date","תאריך UTC"),key:"date"},
      ...series.map(item => ({...item,numeric:true}))]})));
  return figure;
}
