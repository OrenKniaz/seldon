"""A and Stack share the owner's change list and keep-or-change ballot."""

from .align_questions import decisions, picked_label

HEADING = "Changed since your last answer"


def previous_stack(store):
    return next((r["subject"]["stack"] for _, _, r in reversed(store.records("decision_request"))
                 if r["gate"] == "Stack"), None)


def comparison(title, before, after, reason):
    """Keep the two offers intact when a planner supplied no semantic links."""
    if before == after:
        return []
    text = "\n".join(["Previously", *before, "Now", *after, reason])
    return [dict(title=title + " updated", summary=reason, text=text)]


def present(answer, current, source):
    prior = decisions(current)
    rows, questions, links = [], [], []
    for i, change in enumerate(answer["revisions"], 1):
        ref, after, why = change["before"], change["after"], change["why"]
        before = picked_label(prior[ref][1]) if ref in prior else ref
        title = f"{before} → {after}"
        if change["needs_choice"]:
            key = f"q-change-{source}-{i}"
            questions.append(dict(id=key, question=f"Change this choice? {why}",
                                  recommended=before, recommended_means="Keep the current choice.",
                                  alternative=after, alternative_means=why))
            if ref in prior:
                links.append(dict(question=key, decision=ref, action="reopen", why=why))
            title = "Proposed · " + title
        rows.append(dict(title=title, summary=why, text=why))
    return rows, questions, links
