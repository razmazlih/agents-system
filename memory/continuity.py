"""Small durable extracts of older conversation turns with transcript provenance."""

import re

from .knowledge import clip, digest
from .passages import PassageQuery
from .store import decoded, now, packed

_RECENT = 12
_MAX_EXCERPTS = 8
_MAX_SCAN = 160
_EXCERPT_BYTES = 280
_EXACT = re.compile(r"\b(?:decid\w*|must|constraint\w*|requir\w*|correct(?:ion|ed)|instead|"
                    r"error|pending|blocked|resume)\b|החלט|דריש|צריך|חייב|מגבל|תקלה|נשאר|תיקון|במקום",
                    re.IGNORECASE)


def _extract(row, query):
    content = row["content"]
    if not content.strip():
        return
    excerpt = query.excerpt(content, _EXCERPT_BYTES) if query.score(content) else clip(content, _EXCERPT_BYTES)
    windows = [(query.score(excerpt), bool(_EXACT.search(excerpt)), content.index(excerpt), excerpt)]
    # Look for requirements and corrections throughout user text, even with a vague next turn.
    if row["role"] == "user" and len(excerpt) < len(content):
        previous_offset = -_EXCERPT_BYTES
        for match in _EXACT.finditer(content):
            offset = max(0, match.start() - 24)
            if offset < previous_offset + _EXCERPT_BYTES // 4:
                continue
            candidate = clip(content[offset:offset + _EXCERPT_BYTES], _EXCERPT_BYTES)
            windows.append((query.score(candidate), True, offset, candidate))
            previous_offset = offset
    ranked = sorted(windows, reverse=True)
    score, explicit, start, excerpt = ranked[0]
    end = start + len(excerpt)
    source = {"message_id": row["id"], "sha256": digest(content)}
    item = {"message_id": row["id"], "role": row["role"]}
    yield dict(item, text=excerpt, source=dict(source, start=start, end=end)), (score, explicit)
    # Permit a second, disjoint passage when one message contains several requirements.
    for score, explicit, offset, excerpt in ranked[1:]:
        if (score or explicit) and (offset >= end or offset + len(excerpt) <= start):
            yield (dict(item, text=excerpt, source=dict(source, start=offset, end=offset + len(excerpt))),
                   (score, explicit))
            break


def compact(store, conversation, run_id):
    """Compact only messages preceding the target turn, including on late resume."""
    with store._write():
        target = store._db.execute("""SELECT id,content FROM conversation_messages
                  WHERE conversation=? AND run_id=? AND role='user'""", (conversation, run_id)).fetchone()
        if target is None:
            return None
        recent = store._db.execute("""
            SELECT id FROM conversation_messages WHERE conversation=?
              AND id<?
            ORDER BY id DESC LIMIT ?
        """, (conversation, target["id"], _RECENT)).fetchall()
        if len(recent) < _RECENT:
            return None
        cutoff = recent[-1]["id"]
        row = store._db.execute("SELECT cursor,excerpts FROM conversation_compactions WHERE conversation=?",
                                (conversation,)).fetchone()
        candidates = store._db.execute("""
            SELECT id,role,content FROM conversation_messages WHERE conversation=? AND id<?
             ORDER BY id DESC LIMIT ?
        """, (conversation, cutoff, _MAX_SCAN)).fetchall()
        if not candidates:
            return None
        if row and row["cursor"] <= cutoff:
            # Resolve archived locators again on the same conversation. Older archive formats
            # supplied only a locator and a clipped string and never override the transcript.
            older = [item["message_id"] for item in decoded(row, "excerpts")["excerpts"][:_MAX_EXCERPTS]
                     if item["message_id"] < candidates[-1]["id"]]
            if older:
                placeholders = ",".join("?" for _ in older)
                candidates.extend(store._db.execute(f"""
                    SELECT id,role,content FROM conversation_messages WHERE conversation=? AND id IN ({placeholders})
                """, (conversation, *older)))
        query = PassageQuery(target["content"])
        # Scan a bounded history for matching messages. Locate precise windows only in
        # the best candidates since window selection walks a long message several times.
        shortlist = sorted(candidates, key=lambda row: (query.score(row["content"]), row["role"] == "user",
                                                        bool(_EXACT.search(row["content"])), row["id"]), reverse=True)
        matches = (excerpt for row in shortlist[:2 * _MAX_EXCERPTS] for excerpt in _extract(row, query))
        ranked = sorted(matches, key=lambda pair: (pair[1][0], pair[0]["role"] == "user", pair[1][1],
                                                   pair[0]["message_id"]), reverse=True)
        chosen, seen = [], set()
        remaining = 8_000
        for item, _ in ranked:
            identity = (item["role"], item["text"])
            size = len(packed(item).encode()) + 1
            if identity in seen or size > remaining:
                continue
            chosen.append(item)
            seen.add(identity)
            remaining -= size
            if len(chosen) == _MAX_EXCERPTS:
                break
        if not chosen:
            return None
        chosen.sort(key=lambda item: (item["message_id"], item["source"]["start"]))
        store._db.execute("""
            INSERT INTO conversation_compactions VALUES(?,?,?,?) ON CONFLICT(conversation) DO UPDATE
            SET cursor=excluded.cursor,excerpts=excluded.excerpts,updated_at=excluded.updated_at
            WHERE excluded.cursor>conversation_compactions.cursor
        """, (conversation, cutoff, packed(chosen, 8192), now()))
        return {"before_message": cutoff, "excerpts": chosen}
