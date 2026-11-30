"""C9/C26: identify field checks consistently from planning to release."""


def access_fields(plan):
    return {row.get("id") or f"field-{i}": row for i, row in enumerate(plan.get("access", []), 1)}


def merge_access(previous, updates):
    fields = access_fields(previous)
    for i, row in enumerate(updates, 1):
        fields[row["id"] or f"field-{i}"] = {
            key: value for key, value in row.items() if key not in {"id", "stand_in"} or value
        }
    return list(fields.values())
