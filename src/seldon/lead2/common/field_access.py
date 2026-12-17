"""C9/C26: identify field checks consistently from planning to release."""


def access_fields(plan):
    return {row.get("id") or f"field-{i}": row for i, row in enumerate(plan.get("access", []), 1)}


def access_ids(wave):
    return list(dict.fromkeys(key for value in wave.get("access", ()) if (key := value.strip().lstrip("$"))))


def merge_access(previous, updates, references):
    fields = access_fields(previous)
    for i, row in enumerate(updates, 1):
        key = row["id"].strip().lstrip("$") or f"field-{i}"
        promises = [references.get(ref, ref) for label in row["promises"]
                    if (ref := label.strip().lstrip("$"))]
        field = {k: v for k, v in row.items() if k not in {"id", "promises"} and v != ""}
        if row["id"]:
            field["id"] = key
        if links := promises or fields.get(key, {}).get("promises"):
            field["promises"] = list(dict.fromkeys(links))
        fields[key] = field
    return list(fields.values())
