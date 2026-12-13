import { el } from "./dom.js";
import { icon } from "./icons.js";

// Build on demand from the mounted turns only. Never clone live links or
// trigger reads, approvals or preview activation while navigating a thread.
export function chatOutline(messages, t) {
  const title = t("In this chat", "בשיחה הזו");
  const contents = el("nav", {"aria-label":title});
  const filter = el("input", {
    type:"search", autofocus:true, dir:"auto",
    placeholder:t("Find a message", "חיפוש הודעה"),
    "aria-label":t("Search loaded messages", "חיפוש בהודעות שנטענו"),
    oninput:draw, onkeydown:event => {
      if (event.isComposing) return;
      if (event.key === "Enter" || event.key === "ArrowDown") {
        event.preventDefault();
        const first = contents.querySelector("button");
        if (event.key === "Enter" && filter.value.trim()) first?.click();
        else first?.focus();
      }
    },
  });
  const popover = el("section", {id:"chat-outline", class:"chat-outline", popover:"auto", "aria-label":title},
    el("header", {class:"chat-project-header"}, el("h2", {}, title),
      el("button", {class:"icon-button", type:"button", popovertarget:"chat-outline",
        "aria-label":t("Close chat index", "סגירת תוכן השיחה")}, icon("close"))),
    filter, contents);
  const trigger = el("button", {type:"button", class:"icon-button outline-toggle", title,
    "aria-label":title, popovertarget:popover.id}, icon("list"));
  const row = (target, symbol, label) => el("button", {type:"button", onclick:() => {
    popover.hidePopover();
    if (!target.isConnected) return;
    if (target.matches("details")) target.open = true;
    const destination = target.matches("details") ? target.querySelector("summary") : target;
    if (destination.tabIndex < 0) destination.tabIndex = -1;
    destination.focus({preventScroll:true});
    destination.scrollIntoView({block:"start"});
  }}, icon(symbol), el("bdi", {dir:"auto"}, label));
  function draw() {
    const search = filter.value.trim().toLocaleLowerCase();
    const entries = [];
    for (const node of messages.children) {
      if (search) {
        const body = node.querySelector(".message-text, .user-message-bubble")?.textContent || "";
        const start = body.toLocaleLowerCase().indexOf(search);
        if (start !== -1) entries.push(row(node, "chat", body.slice(Math.max(0,start - 18), start + 95)));
        continue;
      }
      const prompt = node.querySelector(".user-message-bubble");
      if (prompt) entries.push(row(node, "chat", prompt.textContent.slice(0,120)));
      const delivery = node.querySelector(".chat-delivery");
      if (delivery) entries.push(row(delivery, "archive", t("Project delivery", "תוצר הפרויקט")));
      const sources = node.querySelector(".chat-sources");
      if (sources) entries.push(row(sources, "knowledge", t("Sources", "מקורות")));
      const review = node.querySelector(".chat-review-notice:not([hidden])");
      if (review) entries.push(row(review, "file", review.textContent));
      const approval = node.querySelector(".chat-approval:not([hidden])");
      if (approval) entries.push(row(approval, "alert", t("Waiting for approval", "ממתין לאישור")));
    }
    contents.replaceChildren(...entries);
    if (!entries.length) contents.append(el("p", {class:"muted", role:"status"},
      t("No matches in loaded messages.", "לא נמצאו התאמות בהודעות שנטענו.")));
  }
  popover.addEventListener("beforetoggle", event => {
    if (event.newState === "open") {
      filter.value = "";
      draw();
      contents.scrollTop = 0;
    }
  });
  return {trigger, popover};
}
