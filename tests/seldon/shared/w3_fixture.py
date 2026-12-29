"""Report actual scripted observations through the W3 ledger boundary."""

import json
from pathlib import Path


class Walker:
    def __init__(self, question):
        self.target = Path(question["execution"]["walk"])
        self.product = Path(question["execution"]["product"])
        self.ledger = {key: [] for key in ("findings", "positiveProofClaims", "ownerQuestions", "notTried")}
        self.checklist = json.loads((self.target / "checklist.json").read_bytes())
        self.context = json.loads((self.target / "context.json").read_bytes())
        self.steps = self.checklist["steps"]
        nodes = self.checklist["nodes"]
        self.nodes = {step["scenario"]: nodes[step["scenario"]] for step in self.steps.values()}

    def scenarios(self, promise):
        return [step["scenario"] for step in self.steps.values()
                if step["promise"] == promise and step["phase"] == "ordinary"]

    def evidence(self, scenarios, phase="ordinary"):
        return [key for key, step in self.steps.items()
                if step["scenario"] in scenarios and step["phase"] == phase]

    def record(self, key, scenarios, *, observed, expected, replay=None, failure=None, screenshots=(),
               phase="ordinary", modules=(), tests=(), rechecked=None):
        ids = self.evidence(scenarios, phase)
        artifact = f"findings/{key}.txt"
        (self.target / artifact).write_text(str(observed), encoding="utf-8")
        if observed == expected:
            self.ledger["positiveProofClaims"].append(dict(
                scenarioIds=scenarios, evidenceIds=ids, modules=list(modules), tests=list(tests),
                claim=f"Observed {observed}.", witness=artifact, screenshots=list(screenshots),
                rechecked=[k for k in (rechecked if rechecked is not None else ["w3:" + key])
                           if k in self.checklist.get("Repairs", {})]))
        else:
            self.ledger["findings"].append(dict(
                id=key, scenarioIds=scenarios, evidenceIds=ids, symptom=failure or f"Observed {observed}.",
                expected=str(expected), severity="major", mustFix=True, replayPath=replay or artifact,
                screenshots=list(screenshots)))
        self.save()

    def save(self):
        (self.target / "findings/findings.json").write_text(json.dumps(self.ledger), encoding="utf-8")
        return dict(note="Walked the candidate.")
