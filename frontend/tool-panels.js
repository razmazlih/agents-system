import { el } from "./dom.js";

// Native disclosure keeps draft fields mounted while the user inspects a list.
export function toolAction(label, ...content) {
  return el("details", { class: "tool-action" },
    el("summary", {}, label),
    ...content,
  );
}

export function toolOptions(label, ...fields) {
  return el("details", { class: "tool-options" },
    el("summary", {}, label),
    el("div", { class: "form" }, ...fields));
}

// Switch between related tasks without discarding their forms or results.
// Callers supply only the sections available to this session.
export function sectionSwitch(label, sections, initial, remember) {
  const controls = el("div", {class:"section-switch",role:"group","aria-label":label});
  function select(key) {
    sections.forEach(([id, , body], i) => {
      body.hidden = id !== key;
      controls.children[i].setAttribute("aria-pressed", String(!body.hidden));
    });
    remember?.(key);
  }
  for (const [key, title] of sections) {
    controls.append(el("button", {type:"button", onclick:() => select(key)}, title));
  }
  select(sections.some(([key]) => key === initial) ? initial : sections[0][0]);
  controls.hidden = sections.length < 2;
  return [controls, ...sections.map(([, , body]) => body)];
}

// Keep pending actions and cross-section links visible on long dashboards.
export function sectionLinks(label, destinations) {
  return el("nav", {class:"section-links", "aria-label":label}, destinations.map(([title, target]) =>
    el("button", {type:"button", onclick:() => {
      const node = target.querySelector("h2, h3") ?? target;
      node.tabIndex = -1;
      node.focus({preventScroll:true});
      node.scrollIntoView({block:"start"});
    }}, title)));
}
