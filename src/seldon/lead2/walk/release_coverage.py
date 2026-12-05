"""C15/C26: derive release claims and unverified scenarios from the independent walk."""

from collections import defaultdict

from seldon.lead2.store import SpecStore
from . import coverage
from .observations import evidence_rows
from .owner_guide import owner_text

OWNER_CHECK = "Try the listed scenarios through the normal entry point for each role."
PRIORITY = {"must": 0, "should": 1, "nice": 2}


def _scenario(graph, ref):
    return graph.nodes[ref].get("title") or graph.nodes[ref]["scenario"]


def _claim(graph, row, scopes, candidate, scratch):
    labels = [f"{graph.nodes[r]['role']} · {_scenario(graph, s)}" for _, s, r in sorted(scopes)]
    replay = [f"replay {row['replay']}"] if row.get("earlier") and row["source"] == row.get("replay") else []
    return dict(id=row["ref"], text=owner_text(row["reason"], scratch),
                citation=" · ".join([row["ref"], *replay, " / ".join(dict.fromkeys(labels))]),
                artifact=row.get("artifact"), candidate=candidate,
                coverage=[dict(promise=p, scenario=s, role=r) for p, s, r in sorted(scopes)])


def _by_role(graph, pairs):
    roles = defaultdict(set)
    for scenario, role in pairs:
        person = graph.nodes[role]
        roles[person.get("name") or person["role"]].add(_scenario(graph, scenario))
    return {role: sorted(scenarios) for role, scenarios in sorted(roles.items())}


def release_coverage(store, run):
    graph = SpecStore(store, readonly=True).snapshot(run["revision"]).graph
    witnesses = coverage.witnesses(evidence_rows(store, run), run)
    scratch = store.cursor().scratch
    works, gaps = {}, []
    excluded = store.read(run["checker2"]).get("excludedLinks", ()) if run.get("checker2") else ()
    for story, info in sorted(run["stories"].items(), key=lambda pair: PRIORITY.get(pair[1]["priority"], 2)):
        required, spec_gap = coverage.obligations(graph, story, info)
        required = coverage.local_required(required, excluded)
        observed = coverage.scoped(witnesses, story, required)
        seen = {row["ref"]: _claim(graph, row, scopes, run["candidate"], scratch) for row, scopes in observed}
        supporting = [_claim(graph, row, scopes, run["candidate"], scratch)
                      for row, scopes in coverage.scoped(witnesses, story, required, owner_path=False)]
        missing = {(s, r) for _, s, r in coverage.outstanding(required, observed)}
        if missing or spec_gap:
            by_role = _by_role(graph, missing)
            detail = f" · Spec gap — missing {' and '.join(spec_gap)} links" if spec_gap else ""
            section = "unverified" if by_role else "spec"
            gaps.append(dict(id=story, text=info["title"] + detail, artifact=None,
                             label="Unverified here" if by_role else "Spec gap", section=section,
                             candidate=run["candidate"], revision=run["revision"], blocked=False, repair=False,
                             repeated=False, fixable=False, stories=[story], observation=None, byRole=by_role,
                             observed=list(seen.values()), supporting=supporting))
        elif seen and run["results"][story]["outcome"] != "broken":
            works.update(seen)
    return list(works.values()), gaps
