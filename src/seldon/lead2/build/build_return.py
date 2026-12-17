"""C9/C18/C23: recover and record builder returns against a captured Git candidate."""

import json
from pathlib import Path

from seldon.lead2.common.delivery_plan import wave_number
from seldon.shared import copilot, gitwork
from seldon.shared.processes import UncertainCleanup, reconcile_call
from seldon.shared.providers import read_answer, recorded
from seldon.shared.schema import validate


def builder_attempts(store, assignment):
    return [(ref, body) for ref, _, body in store.records("attempt")
            if store.read(body["question"]).get("execution", {}).get("lead") == assignment]


def recover_recording(question, folder):
    """Read the native return and recover the thread from a stopped builder."""
    receipt = folder / "result.json"
    result = json.loads(receipt.read_text("utf-8")) if receipt.is_file() else None
    if result is not None and not result["cleanupVerified"]:
        raise UncertainCleanup("Builder cleanup is unverified. Inspect " + str(receipt))
    stdout = folder / "stdout.bin"
    output = stdout.read_text("utf-8", errors="replace") if stdout.is_file() else ""
    native = recorded(folder)
    session = native.session(output) or question["execution"].get("session")
    if result is None or result["timedOut"]:
        return None, session
    try:
        return read_answer(native, output, question, result.get("exitCode")), session
    except RuntimeError:
        if native is copilot and copilot.rejected_before_generation(output):
            return None, None
        return None, session


def recover_return(store, attempt, question, folder, normalise):
    """Recover a finished builder receipt, or carry its recorded thread into the next turn."""
    question = store.read(question)
    answer, session = recover_recording(question, folder)
    if answer is None:
        return None, session
    try:
        try:
            body = json.loads(answer)
        except ValueError:
            body = answer
        raw = normalise(body, question["schema"])
        validate(raw, question["schema"])
    except ValueError as error:
        store.record("invalid_lead_receipt", {"attempt": attempt, "error": str(error)})
        return None, session
    return store.record("answer", {"attempt": attempt, "kind": "WORK", "answer": raw,
                                   "recovered": True}), session


def _recover(store, spec, last, consume, normalise):
    attempts = builder_attempts(store, store.cursor().B)
    if not attempts or any(row["attempt"] == attempts[-1][0] for _, _, row in store.records("attempt_end")):
        return last.get("session"), False
    ref, attempt = attempts[-1]
    if "bead" in store.read(attempt["question"])["execution"]:
        return None, False  # The dispatcher reconciles all siblings, including completed receipts.
    reconcile_call(store, ref)
    folder = next(
        (Path(row["folder"]) for _, _, row in store.records("call_started") if row["attempt"] == ref), None
    )
    with store.transaction():
        result, session = (
            recover_return(store, ref, attempt["question"], folder, normalise)
            if folder
            else (None, last.get("session"))
        )
        if result:
            consume(store, spec, result, store.read(result)["answer"], session)
            store.record("attempt_end", {"attempt": ref, "result": result})
    return session, bool(result)


def returned_session(store, attempt, fallback):
    return next((row["session"] for _, _, row in reversed(store.records("call_session"))
                 if row["attempt"] == attempt), fallback)


def _wave_branch(workspace, job, last, candidate):
    # Only advance our previous tip. An owner may have checked it out or built on it.
    wave = wave_number(job["through"], job["build"][-1])
    name = f"seldon/wave-{wave}"
    refs = gitwork.git(workspace, "for-each-ref", "--format=%(refname:strip=2)%00%(objectname)%00%(worktreepath)",
                       "refs/heads").splitlines()
    branches = {ref: (oid, path) for ref, oid, path in (line.split("\0") for line in refs)}
    prior = last.get("branch")
    if (prior and last["mission"].get("through") == job["through"]
            and branches.get(prior) == (last["candidate"], "")):
        gitwork.git(workspace, "branch", "-f", prior, candidate)
        return prior
    branch, suffix = name, 1
    while branch in branches:
        suffix += 1
        branch = f"{name}-{suffix}"
    gitwork.git(workspace, "branch", branch, candidate)
    return branch


def _capture(workspace, job, last, summary):
    head = gitwork.git(workspace, "rev-parse", "HEAD")
    gitwork.git(workspace, "add", "-A")
    tree = gitwork.git(workspace, "write-tree")
    candidate = head
    if tree != gitwork.git(workspace, "rev-parse", f"{head}^{{tree}}"):
        if summary:
            subject, _, detail = summary.partition("\n")
            message = subject.strip() + ("\n\n" + detail.strip() if detail.strip() else "")
        else:
            files = gitwork.git(workspace, "diff", "--cached", "--name-only", head).splitlines()
            message = "Update " + files[0] + (f" and {len(files) - 1} more files" if len(files) > 1 else "")
        candidate = gitwork.commit(workspace, tree, head, message=message)
        gitwork.git(workspace, "update-ref", "HEAD", candidate, head)
    gitwork.git(workspace, "update-ref", f"refs/seldon/product/{candidate}", candidate)
    return candidate, _wave_branch(workspace, job, last, candidate)
