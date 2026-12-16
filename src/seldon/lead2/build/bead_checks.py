"""Only a delivered result and a clean local replay on this head release a consumer."""

import sys
import time
from dataclasses import replace
from pathlib import Path

from seldon.lead2.common import inbox, preparation
from seldon.shared import desktop, gitwork

PENDING = "merged-checks-pending"


def begin(state, ex, answer, progress, assigned, candidate, attempt):
    name = ex["bead"]
    proof = state["beadProof"]
    if all(progress[key]["status"] == "met" for key in assigned):
        proof[name] = dict(attempt=attempt, outcomes=list(assigned), file=answer.get("check_file", ""),
                           data=answer.get("data_paths", []))
        if ex["crossings"]:
            proof[name].update(crossings=ex["crossings"], crossing_file=answer.get("crossing_file", ""))
    # There is no complete file-to-check index. A disjoint diff can break any earlier interface.
    for key, row in proof.items():
        if row.get("candidate") != candidate and (key == name or row["status"] == "checked"):
            row.pop("checkedAt", None)
            row.pop("crossingReceipts", None)
            row.update(candidate=candidate, status=PENDING, receipt=None, reason="")
    state.update(integrated=name, checking=True)


def _command(project, candidate, file):
    try:
        gitwork.safe_path(file)
    except ValueError:
        return []
    if not any(entry.startswith(b"100") and entry.split(b"\t", 1)[1].decode() == file
               for entry in gitwork.tree_entries(project, candidate)):
        return []
    runner = {".py": [sys.executable, "-I", "-B"], ".cjs": [desktop.NODE], ".js": [desktop.NODE]}
    return [*runner[Path(file).suffix], "./" + file] if Path(file).suffix in runner else []


def finish(store, spec):
    from seldon.lead2.walk import builder_proof

    cursor = store.cursor()
    ref = cursor.leadReturn
    merged = store.read(ref)
    if not merged.get("checking"):
        return merged
    if (merged["revision"] != spec.snapshot().revision or cursor.candidate != merged["candidate"]
            or gitwork.git(merged["workspace"], "rev-parse", "HEAD") != cursor.candidate):
        raise RuntimeError("Reconcile the saved integration with the active assignment before replay.")
    proof = merged["beadProof"]
    progress = merged["outcomes"]
    failed = {}
    # A single integrated replay owns final preparation, never a branch worker.
    bundle = merged.get("prepared", "")
    if bundle:
        merged["runtime"] = preparation.brief(store, cursor)["path"]
    for name, row in proof.items():
        if row["status"] == PENDING and not row["receipt"]:
            argv = _command(store.project, cursor.candidate, row["file"])
            result = builder_proof.replay(store, ref, dict(merged, builder_test=argv, item=name, prepared=bundle))
            bundle = ""
            row.update(receipt=result["id"], reason="")
            for case in row.get("crossings", []):
                if result["status"] != "proven" or inbox.unread(store):
                    break
                argv = _command(store.project, cursor.candidate, row["crossing_file"])
                result = builder_proof.replay(store, ref, dict(merged, builder_test=argv, item=name,
                                                               crossing=case, prepared=""))
                row.setdefault("crossingReceipts", {})[case["producer"]] = result["id"]
                if result["status"] != "proven":
                    detail = result.get("reason") or f"{row['crossing_file']} exited {result['exitCode']}."
                    row["reason"] = f"Crossing {case['producer']} -> {name} failed. {detail}"
            row["status"] = "checked" if result["status"] == "proven" else "unverified"
            if "crossing" in result and result["status"] == "unexercised":
                row["status"] = PENDING  # Keep the receipt until the coached WORK returns.
            if inbox.unread(store):
                return None
            if row["status"] == "checked":
                row["checkedAt"] = time.time()
                merged["beadIdle"][name] = 0
            else:
                merged["beadIdle"][name] = merged["beadIdle"].get(name, 0) + 1
                row["reason"] = (row["reason"] or result.get("reason") or
                                 f"{row['file']} exited {result['exitCode']} on the integrated build.")
        if row["status"] != "checked":
            failed[name] = row["reason"]
            for key in row["outcomes"]:
                progress[key] = dict(label=progress[key]["label"], status="not_yet", progress=row["reason"],
                                     advanced=False, reported=False)
    with store.transaction():
        if inbox.unread(store) or store.cursor().leadReturn != ref or spec.snapshot().revision != merged["revision"]:
            return None  # A queued change gets first use of the existing planner and scope path.
        if merged["prepared"]:
            paths = sorted({path for row in proof.values() for path in row["data"]})
            merged["runtime"] = preparation.capture(store, merged, cursor.candidate, dict(data_paths=paths), {})
        if not failed and not any(r["status"] == "not_yet" for r in progress.values()):
            merged.update(merged["onSuccess"])
        merged.update(checking=False, failedChecks=failed, idle=max(merged["beadIdle"].values(), default=0))
        delivery = store.record("lead2_return", merged)
        store.cursor(replace(store.cursor(), leadReturn=delivery))
    return merged
