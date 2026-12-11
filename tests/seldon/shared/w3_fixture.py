"""Report actual scripted observations through the W3 ledger boundary."""

import json
from pathlib import Path


class Walker:
    def __init__(self, question):
        self.target = Path(question["execution"]["walk"])
        self.product = Path(question["execution"]["product"])
        self.ledger = {key: [] for key in ("findings", "positiveProofClaims", "ownerQuestions", "notTried")}
        self.nodes = question["facts"]["Approved scenario IDs"]
        self.links = question["facts"]["Approved plan"]["links"]

    def scenarios(self, promise):
        return [target for source, target in self.links if source == promise and target in self.nodes]

    def record(self, key, scenarios, *, observed, expected, replay=None, failure=None, screenshots=()):
        artifact = f"findings/{key}.txt"
        (self.target / artifact).write_text(str(observed), encoding="utf-8")
        if observed == expected:
            self.ledger["positiveProofClaims"].append(dict(
                scenarioIds=scenarios, claim=f"Observed {observed}.", witness=artifact, screenshots=list(screenshots)))
        else:
            self.ledger["findings"].append(dict(
                id=key, scenarioIds=scenarios, symptom=failure or f"Observed {observed}.",
                expected=str(expected), severity="major", mustFix=True, replayPath=replay or artifact,
                screenshots=list(screenshots)))
        self.save()

    def save(self):
        (self.target / "findings/findings.json").write_text(json.dumps(self.ledger), encoding="utf-8")
        return dict(note="Walked the candidate.")
