"""C8/C26: read owner dispositions retained on earlier deliveries."""


def remaining(report):
    return {row["id"]: row["check"] for row in report.get("remaining", ()) if row["id"]}


def prerequisites(report):
    return {row["id"]: row["why"] for row in report.get("prerequisites", ()) if row["why"]}


def owner_items(store, revision, disposition):
    items = {}
    for _, _, row in store.records("lead2_build_direction"):
        if row.get("revision") != revision or row.get("disposition") != disposition:
            continue
        report = store.read(row["source"])
        work, needs = remaining(report), prerequisites(report)
        items.update({key: {"check": work[key], "why": needs.get(key) or "The owner will check this at C."}
                      for key in row["ids"]})
    return items
