"""C9/C26: read builder field checks and the field access deferred at B."""

from seldon.lead2.common.field_access import access_fields


def field_checks(delivery):
    fields = {}
    for position, row in enumerate(delivery.get("field_checks", []), 1):
        if isinstance(row, dict):
            fields[row["id"]] = row
        else:
            fields[f"field-{position}"] = {
                "check": row,
                "why": "The builder needs access to the real place or device.",
            }
    for key, row in delivery.get("outcomes", {}).items():
        # Access debts and verified checks are already accounted for by environment.release.
        if row["status"] == "not_yet":
            fields[key] = dict(check=row["label"], why="Unfinished by the builder.")
    return fields


def deferred_fields(plan):
    return {
        ref: {"check": row["need"], "why": row["supplier"] or "Requires field access."}
        for ref, row in access_fields(plan).items()
        if row.get("deferred")
    }
