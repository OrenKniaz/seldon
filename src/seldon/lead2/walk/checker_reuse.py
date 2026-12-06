from . import checker_execution as checks


def rerun(store, work, source, excluded=()):
    """Play every earlier local suite file once, reusing earlier receipts on this target."""
    target = work["target"]
    prior_targets = {ref for ref, _, _ in store.records("lead2_walk_target") if ref != target}
    roots, tests, current = {}, {}, {}
    for ref, _, row in store.records(checks.EXECUTION):
        if (row["revision"] != work["revision"] or not row.get("suite")
                or checks.filename(row["file"]) in excluded):
            continue
        earlier = row.get("earlier")
        root = roots[ref] = roots.get(earlier, earlier or ref)
        if row["target"] in prior_targets:
            if root == ref:
                tests[ref] = row
        elif row["target"] == target and row.get("earlier"):
            current[roots.get(row["earlier"], row["earlier"])] = ref
    for ref, row in tests.items():
        if ref not in current:
            current[ref] = checks.execute(store, source, work, row["suite"], row["candidate"],
                                          checks.filename(row["file"]), earlier=ref)
    return {ref: current[ref] for ref in tests}
