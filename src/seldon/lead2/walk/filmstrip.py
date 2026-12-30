"""C26/C29: bind captioned release frames and owner feedback to the walked story."""

from seldon.lead2.common import chat

from .observations import evidence_rows


def frames(store, run):
    rows = []
    current = run["candidate"], run["revision"]
    for row in sorted(evidence_rows(store, run), key=lambda item: int(item["ref"][1:])):
        if not row.get("artifact") or (row["candidate"], row["revision"]) != current:
            continue
        for story in row["stories"]:
            if story in run["stories"]:
                rows.append({
                    "id": f"frame:{row['ref']}:{story}", "observation": row["ref"], "story": story,
                    "title": run["stories"][story]["title"], "caption": row["reason"],
                })
    return rows


def groups(rows):
    return [chat.group(row["id"], f"{row['title']} · {row['caption']}", [
        {"id": "other", "label": "Describe a fix", "means": "Request a fix for this feature and frame."}])
        for row in rows]
