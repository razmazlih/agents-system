import { el } from "./dom.js";

// The server sorts by creation time. Titles can repeat, including multiple
// identical opening prompts created within the same minute.
export function historyEntries(records, language) {
  const date = new Intl.DateTimeFormat(language, {
    year: "numeric", month:"short", day:"numeric", hour:"2-digit", minute:"2-digit",
  });
  const titles = new Map();
  const timestamps = new Map();
  for (const record of records) titles.set(record.title, (titles.get(record.title) ?? 0) + 1);
  const entries = records.map(({id, title, created_at}) => {
    const stamp = Date.parse(created_at);
    const duplicateLabel = titles.get(title) > 1 && Number.isFinite(stamp) ? date.format(stamp) : "";
    if (duplicateLabel) {
      const key = JSON.stringify([title, duplicateLabel]);
      timestamps.set(key, (timestamps.get(key) ?? 0) + 1);
    }
    return {id, title, created_at, duplicateLabel};
  });
  const ordinals = new Map();
  for (const entry of entries) {
    const key = JSON.stringify([entry.title, entry.duplicateLabel]);
    const total = timestamps.get(key);
    if (total > 1) {
      const position = (ordinals.get(key) ?? 0) + 1;
      ordinals.set(key, position);
      entry.duplicateLabel += ` · ${position}/${total}`;
    }
  }
  return entries;
}

export function forgetHistoryEntry(saved, id) {
  saved.recents = saved.recents?.filter(item => item.id !== id);
  saved.drafts?.delete(id);
  if (saved.conversationRecord?.id === id) delete saved.conversationRecord;
  if (saved.conversation === id) saved.conversation = null;
}

export function historyRow(item, {t, open, erase, selected}) {
  const label = t("Delete chat", "מחיקת שיחה");
  const row = el("div", {class:"chat-history-row", "data-title":item.title},
    el("button", {
      type:"button", class:"item", "data-conversation":item.id, "data-title":item.title,
      "aria-pressed":selected, title:item.title, onclick:open,
    }, el("span", {dir:"auto"}, item.title),
    item.duplicateLabel ? el("time", {datetime:item.created_at}, item.duplicateLabel) : null),
  );
  if (erase) {
    const remove = el("button", {
      type:"button", class:"chat-history-delete", title:label,
      "aria-label":label + " · " + item.title,
      "aria-haspopup":"dialog",
      onclick:() => {
        const question = t("Permanently delete this chat?", "למחוק את השיחה לצמיתות?");
        const dialog = el("dialog", {class:"chat-delete-dialog", "aria-label":question},
          el("form", {method:"dialog"},
            el("h2", {}, question),
            el("p", {dir:"auto"}, item.title),
            el("div", {class:"actions"},
              el("button", {value:"cancel", autofocus:true}, t("Cancel", "ביטול")),
              el("button", {value:"delete", class:"danger"}, t("Delete chat", "מחיקת שיחה"))),
          ),
        );
        dialog.addEventListener("close", async () => {
          dialog.remove();
          if (dialog.returnValue !== "delete") return;
          remove.disabled = true;
          try {
            await erase();
          } finally {
            remove.disabled = false;
          }
        }, {once:true});
        row.append(dialog);
        dialog.showModal();
      },
    });
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(svg.namespaceURI, "path");
    path.setAttribute("d", "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 10v7m4-7v7");
    svg.append(path);
    remove.append(svg);
    row.append(remove);
  }
  return row;
}
