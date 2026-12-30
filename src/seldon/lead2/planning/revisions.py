"""A and Stack share the owner's change list and keep-or-change ballot."""

from .align_questions import decisions, picked_label, save

HEADING = "Changed since your last answer"


def previous_stack(store):
    return next((r["subject"]["stack"] for _, _, r in reversed(store.records("decision_request"))
                 if r["gate"] == "Stack"), None)


def comparison(title, before, after):
    if before == after:
        return []
    text = " · ".join(before or ["None"]) + " → " + " · ".join(after or ["None"])
    return [dict(title=title + " updated", summary=text, text=text)]


def ballots(answer, current):
    prior = decisions(current)
    return [r for r in answer["revisions"] if r["needs_choice"]
            or r["before"] in prior and not current.get("newDirection")]


def present(answer, current, source, *, stack=False):
    prior = decisions(current)
    rows, questions, links = [], [], []
    votes = ballots(answer, {} if stack else current)
    for i, change in enumerate(votes or answer["revisions"], 1):
        ref, after, why = change["before"], change["after"], change["why"]
        before = picked_label(prior[ref][1]) if ref in prior else ref
        title = f"{before} → {after}"
        if votes:
            key = f"q-change-{source}-{i}"
            questions.append(dict(id=key, question=f"Change {before}?" if stack else f"Change this choice? {why}",
                                  recommended=before, recommended_means="Keep the current choice.",
                                  alternative=after, alternative_means=why))
            if ref in prior:
                links.append(dict(question=key, decision=ref, action="reopen", why=why))
            title = "Proposed · " + title
        else:
            title = "Updated: " + title
            if not stack and ref in prior:
                old, choice = prior[ref]
                pick = dict(group=choice["group"], question=choice["question"], optionId="other",
                            label="Other", text=after, meaning=why)
                save(current, f"{source}/{ref}", pick, current["trigger"], current["revision"],
                     dict(issueId=choice.get("issueId"), supersedes=old))
        rows.append(dict(title=title, summary=why, text=why))
    return rows, questions, links
