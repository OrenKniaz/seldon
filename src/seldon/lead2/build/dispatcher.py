"""C12/C18. Only the controller integrates WORK returns or releases dependent work."""

import os
import shutil
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from uuid import uuid4

from seldon.lead2.common import context_files, crossings, inbox, repeated_work
from seldon.shared import desktop, gitwork, inference
from seldon.shared.processes import reconcile_call
from seldon.shared.providers import ProviderFailure
from seldon.shared.questions import AnswerRejected
from seldon.shared.schema import obj
from . import bead_checks, build_brief
from .build_return import recover_return


def _room(store, base, running):
    """Keep serial progress possible. Budget extra slots plus a replay checkout against free resources."""
    if not running:
        return True
    if os.name == "nt":
        import ctypes

        status = (ctypes.c_ulonglong * 8)(64)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(status):
            return False
        memory = status[2]
    else:
        memory = os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    sizes = gitwork.git(store.project, "ls-tree", "-rlz", base)
    checkout = sum(int(n) for line in sizes.split("\0") if line
                   and (n := line.split("\t", 1)[0].split()[-1]).isdigit())
    free = shutil.disk_usage(store.cursor().scratch).free
    return memory >= (running + 1) * 1024**3 and free >= (running + 2) * max(checkout, 1024**3)


def _work(store, provider, question, normalise):
    try:
        ref, answer = inference.call(store, provider, question, normalise=normalise)
        return store.read(ref)["attempt"], answer, ""
    except (ProviderFailure, AnswerRejected) as error:
        if isinstance(error, ProviderFailure):
            # A native provider pause (including quota) applies across its slots.
            if not error.cleanup_verified or error.quota or (error.receipt and not error.transient):
                raise
        name = question["execution"]["bead"]
        attempt = next(ref for ref, _, row in reversed(store.records("attempt")) if row.get("bead") == name)
        return attempt, None, str(error)
    finally:
        store.close()


def _resume(store, start, tasks, normalise):
    """Consume saved answers before reissuing only the unanswered turns of this delivery."""
    latest = {}
    for ref, _, row in store.records("attempt"):
        if row.get("beadStart") == start and row["bead"] in tasks:
            latest[row["bead"]] = ref, row["question"]
    if not latest:
        return
    consumed = {row["attempt"] for _, _, row in store.records("lead2_return")}
    revisions = [row for _, _, row in store.records("lead2_bead_revision")]
    results = {row["attempt"]: row["result"] for _, _, row in store.records("attempt_end")}
    folders = {row["attempt"]: Path(row["folder"]) for _, _, row in store.records("call_started")}
    for name, (ref, question) in latest.items():
        if ref in consumed:
            continue
        reconcile_call(store, ref)
        recorded = store.read(question)
        ex = recorded["execution"]
        if (any(r["revision"] > ex["revision"] and name in r["stale"] for r in revisions)
                or set(recorded["facts"]["Remaining outcomes"]) != set(tasks[name]["outcomes"])):
            store.record("lead2_bead_stale", dict(attempt=ref, bead=name, revision=ex["revision"],
                                                   workspace=ex["cwd"]))
            continue
        result = results.get(ref)
        if not result and ref in folders:
            with store.transaction():
                result, _ = recover_return(store, ref, question, folders[ref], normalise)
                if result:
                    store.record("attempt_end", dict(attempt=ref, result=result))
        if result:
            yield name, (ref, store.read(result)["answer"], "")
        else:
            task = tasks[name]
            task["idle"] = ex["idle"] + 1
            gitwork.remove_worktree(store.project, ex["cwd"])
            task["merge"] = ex.get("merge")
            if task["idle"] >= repeated_work.ROUTE_AFTER:
                yield name, (ref, None, "Controller stopped before WORK returned.")


def _question(store, template, task, start, progress):
    cursor = store.cursor()
    base, turn = cursor.candidate, uuid4().hex
    root = gitwork.admit(store.project, cursor.scratch, base)
    facts = dict(template["facts"])
    facts.pop("Runtime", None)  # A branch's dependency set may differ from the combined checkout.
    facts["Remaining outcomes"] = {k: facts["Remaining outcomes"][k] for k in task["outcomes"]}
    if progress:
        facts["Previous progress"] = progress
    mission = dict(facts["Mission"], base=base, bead=task["id"], outcomes=task["outcomes"], area=task["area"])
    facts["Mission"] = mission
    facts["Replay argv"] = {ext: [*runner, "./<file>"] for ext, runner in bead_checks.RUNNERS.items()}
    prompt = template["prompt"] + """
Build only this bead's Remaining outcomes. The file area is a hint. Run your focused check from
the project root using Replay argv with <file> replaced by the tracked relative check_file path.
Replay uses a fresh integrated checkout, no stdin, TMP/TEMP/TMPDIR set to SELDON_EVIDENCE_DIR
and Playwright at SELDON_PLAYWRIGHT. Python ignores PYTHON* settings and user site packages,
keeps sibling imports and writes no bytecode. Exit zero on success.
Keep checks repeatable, offline and local with no external effects. Leave check_file empty if unsafe.
Do not stage a branch runtime. Only when the replay supplies
SELDON_PREPARED_DIR, prepare the combined project there. Reuse SELDON_RUNTIME_DIR read-only
or build missing dependencies there once from the combined lockfiles. Give launch_recipe and list
large read-only inputs in data_paths for the final manifest."""
    if task.get("repair"):
        facts["Integration repair"] = task["repair"]
        prompt += "\nRepair the combined behavior, preserving both intents and the failing check."
    if "Approved look" in facts:
        desktop.stage_mock(cursor.scratch, Path(root), external=bool(template["execution"].get("projectRules")))
    if patch := task.get("merge"):
        try:
            gitwork.git(root, "-c", "user.name=Seldon", "-c", "user.email=seldon@local",
                        "merge", "--squash", "--no-commit", patch)
        except RuntimeError:
            if not gitwork.git(root, "ls-files", "-u"):
                raise
        prompt += ("\nRepair the merge in this checkout. Resolve conflicts, keep both the integrated "
                   "outcomes and this bead's work, stage resolutions with git add or git rm, "
                   "and test the combined result. Leave commits to Seldon.")
        mission["merge"] = patch
    ex = template["execution"]
    output = Path(cursor.scratch) / "build-evidence" / turn
    execution = dict(ex, cwd=root, session=None, continued=False, bead=task["id"], beadStart=start,
                     idle=task["idle"], merge=task.get("merge"), mission=dict(ex["mission"], base=base),
                     markTool=dict(ex["markTool"], turn=turn, candidate=base, bead=task["id"]),
                     evidence=str(output / "findings"), prepared="")
    fields = dict(template["schema"]["properties"], check_file=build_brief.STRING)
    if task.get("crossings"):
        from seldon.lead2.walk.builder_proof import READ_CASE

        facts["Crossing checks"] = task["crossings"]
        fields["crossing_file"] = build_brief.STRING
        prompt += """
Use the same Replay argv and rules for a separate tracked crossing_file. It runs after check_file
per direct input. SELDON_CROSSING_FILE points to JSON with one Crossing checks entry, input and
expected strings and a fresh nonce. Exercise the real producer into this consumer and compare
the full result with the supplied expectation. Exit nonzero on mismatch. Preserve it on repair.
""" + READ_CASE
    schema = obj(**fields)
    question = dict(template, schema=schema, facts=facts, prompt=prompt, execution=execution)
    context_files.work(store, question)
    return question


def _merge(ex, current):
    """Leave the shared builder checkout untouched until there is a clean tree."""
    root, base = ex["cwd"], ex["mission"]["base"]
    if gitwork.git(root, "branch", "--show-current") or gitwork.git(root, "rev-parse", "HEAD") != base:
        raise RuntimeError("The bead checkout changed its Git base.")
    gitwork.git(root, "add", "-A")
    tree = gitwork.git(root, "write-tree")
    if base == current:
        return tree, None
    if gitwork.git(root, "merge-base", base, current) != base:
        raise RuntimeError("The bead base is no longer an ancestor of the integrated build.")
    patch = gitwork.commit(root, tree, base)
    try:
        return gitwork.git(root, "merge-tree", "--write-tree", current, patch).splitlines()[0], None
    except RuntimeError:
        # Replay the merge in the repair checkout, where Git exposes the conflicting stages.
        return None, patch


def dispatch(store, spec, provider, question, tasks, proposal, limit, last, normalise, consume):
    crossings.assign(store, provider, question, proposal, tasks)
    cursor = store.cursor()
    start = last.get("beadStart") or cursor.leadReturn or cursor.B
    idle = last.get("beadIdle", {}).copy()
    progress = question["facts"].get("Previous progress", {})
    for name, task in tasks.items():
        task["idle"] = idle.get(name, 0)
    waiting, running = dict(tasks), {}
    proof = last.get("beadProof", {})
    for name, reason in last.get("failedChecks", {}).items():
        if name in tasks:
            tasks[name]["repair"] = dict(failed=name, integrated=last["integrated"], reason=reason)

    def integrate(name, result):
        nonlocal progress, idle, proof
        attempt, answer, failure = result
        ex = store.read(store.read(attempt)["question"])["execution"]
        task = tasks[name]
        if inbox.unread(store) or store.cursor().decision or not ready(task):
            return  # Durable answer stays with its assignment until reconciliation.
        tree = None
        if answer is not None and ex.get("merge") and gitwork.git(ex["cwd"], "ls-files", "-u"):
            answer, failure = None, "Merge still has unresolved files. Resolve and stage both changes."
        if answer is not None:
            tree, patch = _merge(ex, store.cursor().candidate)
            if patch:
                task["merge"] = patch
                task["original"] = ex["cwd"]
                waiting[name] = task
                return
            answer = dict(answer, outcomes=[r for r in answer["outcomes"] if r["id"].lstrip("$") in task["outcomes"]])
        else:
            answer = normalise(dict(outcome="blocked", outcomes=[
                dict(id=k, status="not_yet", progress=failure) for k in task["outcomes"]]), question["schema"])
        facts = dict(question["facts"])
        facts["Remaining outcomes"] = {k: facts["Remaining outcomes"][k] for k in task["outcomes"]}
        # Carry the full open set without counting a sibling's earlier progress as this attempt's.
        previous = {k: dict(row, advanced=False) for k, row in progress.items()}
        for key, label in question["facts"]["Remaining outcomes"].items():
            previous.setdefault(key, dict(label=label, status="not_yet", reported=False, advanced=False))
        facts["Previous progress"] = previous
        current = store.cursor().candidate
        facts["Mission"] = dict(facts["Mission"], base=current)
        active = question["execution"]
        execution = dict(active, bead=name, idle=ex["idle"], evidence=ex["evidence"], prepared="",
                         crossings=task.get("crossings", []),
                         mission=dict(active["mission"], base=current))
        with store.transaction():
            consume(store, spec, attempt, answer, combined=dict(question, facts=facts, execution=execution),
                    tree=tree, bead_state=dict(beads=proposal, beadStart=start, beadIdle=idle, beadProof=proof))
        saved = bead_checks.finish(store, spec)
        if saved is None:
            gitwork.remove_worktree(store.project, ex["cwd"])
            return
        progress, idle, proof = saved["outcomes"], saved["beadIdle"], saved["beadProof"]
        task["idle"] = idle[name]
        if any(progress[k].get("advanced") for k in task["outcomes"]):
            waiting[name] = task
        for key, reason in saved["failedChecks"].items():
            if key in tasks and key not in running.values() and idle[key] < repeated_work.ROUTE_AFTER:
                tasks[key]["idle"] = idle[key]
                tasks[key]["repair"] = dict(failed=key, integrated=name, reason=reason,
                                             intents={k: proof[k]["outcomes"] for k in {key, name} if k in proof})
                waiting[key] = tasks[key]
        gitwork.remove_worktree(store.project, ex["cwd"])
        if original := task.pop("original", None):
            task.pop("merge")
            gitwork.remove_worktree(store.project, original)

    def ready(task):
        return all(proof.get(key, {}).get("status") == "checked"
                   and proof[key]["candidate"] == store.cursor().candidate for key in task["after"])

    for name, result in _resume(store, start, tasks, normalise):
        del waiting[name]
        integrate(name, result)
    with ThreadPoolExecutor(max_workers=limit) as pool:
        while waiting or running:
            if not store.cursor().decision and not inbox.unread(store):
                busy = {key for n in running.values() for key in tasks[n]["contracts"]}
                for name, task in sorted(waiting.items(), key=lambda pair: not (pair[1].get("merge") or pair[1].get("repair"))):
                    if len(running) == limit or not _room(store, store.cursor().candidate, len(running)):
                        break
                    if ready(task) and not busy.intersection(task["contracts"]):
                        busy.update(task["contracts"])
                        q = _question(store, question, task, start, progress)
                        running[pool.submit(_work, store, provider, q, normalise)] = name
                        del waiting[name]
            if not running:
                break
            for future in wait(running, return_when=FIRST_COMPLETED).done:
                integrate(running.pop(future), future.result())
