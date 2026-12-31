"""Compact Understand replies for journeys exercising later stages."""


def understanding(answer, *, mapped=None):
    if mapped is None:
        roles = [dict(id=row["ref"], label=row["role"]) for row in answer.get("person", [])]
        mapped = dict(roles=roles, moments=[], links=[], gaps=[], outOfScope=[], tiles=[
            dict(id=role["id"], role=role["id"], moment="normal", label=answer["reason"])
            for role in roles])
    mapped = {**mapped, "surfaces": mapped.get("surfaces", [
        dict(id="main", label=answer["product_name"], outcome=answer.get("idea_headline", "Complete the agreed job."))])}
    mapped["tiles"] = [{"surface": "main", **row} for row in mapped["tiles"]]
    return {
        "synthesis": [dict(outcome=answer.get("idea_headline", answer["reason"]),
                           priorities=answer.get("settled", []), quality=answer.get("quality_bar", []),
                           open_decisions=[])],
        **answer,
        "map": mapped,
        "story": [dict(core_job=True, core_job_why="This is the job in the brief.",
                       nice=False, nice_why="", **row) for row in answer.get("story", [])],
    }


def expanding(question):
    return "ideas" in question["schema"]["properties"]["answer"]["properties"]


def expansion():
    return {"reason": "Review the agreed workflow.", "ideas": [], "thin": ["Try it with a new user."]}


def approve_alignment(run, reply):
    """Walk the displayed A controls while the caller owns the subsequent stage."""
    for option, next_state in (("confirm", "ALIGN"), ("review", "A")):
        reply(option)
        assert run.step() == next_state
        if next_state == "ALIGN":
            assert run.step() == "A"
    reply("approve")


def met(facts, evidence):
    return [dict(id=key, status="met", evidence=evidence) for key in facts["Remaining outcomes"]]


def project_records(question):
    """A scripted planner can consult the same exported files as a native planner."""
    import json
    from pathlib import Path

    facts = question["facts"]
    if not (directory := question["execution"].get("plannerDir")):
        return facts
    folder = Path(directory)
    plan = json.loads((folder / "plan.json").read_bytes())
    conversation = dict(json.loads((folder / "conversation.json").read_bytes()))
    return {**plan, **facts, "conversation": conversation}


def roles(records):
    return [{**r, "id": records["Handles"][r["id"]]} for r in records["Alignment"]["map"]["roles"]]


def last_words(records):
    row = next(r for r in reversed(records["conversation"].values()) if "owner" in r)
    return row["owner"] or next((c["text"] for c in row.get("choices", []) if c.get("text")), "")
