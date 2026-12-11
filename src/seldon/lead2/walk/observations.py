"""C9/C26: read persisted walk evidence by its record address."""


def observation(store, ref):
    row = store.read(ref)
    return {"coverage": [], **row, "ref": ref, "id": row.get("finding") or ref}


def historical_hunt(store, ref):
    return next((row for _, _, row in reversed(store.records("lead2_hunt")) if row["walk"] == ref), {})


def read_walk(store, ref, run):
    if hunt := historical_hunt(store, ref):
        run = {**run, "notes": [*run["notes"], *hunt["notes"]]}
    return {**run, "ref": ref, "results": {key: observation(store, value) for key, value in run["results"].items()}}


def observations(store, run):
    return {row["id"]: row for row in (*run["results"].values(), *(observation(store, r) for r in run["notes"]))}


def observed_reason(row):
    reproduction = row.get("reproduction", {})
    assertion = reproduction.get("assertionOutput", {})
    if reproduction.get("candidate") == row.get("candidate") and assertion.get("outcome") == "failed":
        return assertion.get("diagnostic") or row["reason"]
    return row["reason"]


def evidence_rows(store, run):
    refs = [*(row["ref"] for row in run["results"].values()), *run["notes"], *run.get("evidence", ())]
    return [row for ref in dict.fromkeys(refs)
            if "observations" not in (row := observation(store, ref))]
