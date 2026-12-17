"""Copilot stdin boundary for the large W3 journey. No network or model."""
import json
import os
import sys
from pathlib import Path

SOURCE = "docs/Counter_fresh_copy.md"
RECIPE = "Follow " + SOURCE + "#revision-65-current-wave-4-campaign-handoff"
SECTION = "## Revision 65 current wave 4 campaign handoff\nRead each counter twice.\n".ljust(4607) + "\n"
GUIDE = ("# Earlier handoffs\n" + "Archived instruction.\n" * 8640 + SECTION + "## Future work\n")
HISTORY = "\n".join(f"Decision {i}: keep row references independent." for i in range(4000))


def invoke():
    from w3_fixture import Walker

    prompt = sys.stdin.buffer.read()
    Path("stdin.bytes").write_text(str(len(prompt)))
    # Synthetic byte budget, not an estimate of model tokens. No model event or answer on refusal.
    if len(prompt) > 272000:
        print(json.dumps(dict(type="session.error", data=dict(message="Request exceeds prompt budget"))))
        sys.exit(1)
    assert RECIPE in prompt.decode() and b"checklist.json" in prompt and b"row167" not in prompt
    file = Path(os.environ["SELDON_WALK_CHECKLIST"])
    assert file == Path.cwd() / "checklist.json" and not file.stat().st_mode & 0o222
    for data in (prompt, file.read_bytes()):
        assert b"Archived instruction" not in data and b"Decision 3999" not in data
    locations = dict(execution=dict(walk=str(Path.cwd()), product=os.environ["SELDON_PRODUCT_DIR"]))
    walker = Walker(locations)
    count, = [k for k, node in walker.nodes.items() if node["scenario"] == "count"]
    walker.record("countordinary", [count], observed=(walker.product / "count").read_text(), expected="4")
    del walker, count, prompt

    # Resume using only locations and files, with no prompt or remembered handles.
    walker = Walker(locations)
    walker.ledger = json.loads(Path("findings/findings.json").read_bytes())
    runner = walker.checklist["Local runner"]
    assert runner["startRecipe"] == RECIPE
    assert any(HISTORY in str(row) for row in walker.context["Owner decisions"].values())
    guide = runner["freshCopyGuide"]
    assert guide["source"] == SOURCE and not Path(guide["path"]).stat().st_mode & 0o222
    text = Path(guide["path"]).read_bytes().decode()
    assert text == GUIDE and text[text.index("## Revision"):text.index("## Future")] == SECTION
    assert runner["startRecipe"].split("#")[1] == SECTION.splitlines()[0][3:].lower().replace(" ", "-")
    assert Path("steps.jsonl").is_file()
    # An edited copy and a stale ordinal cannot mint a receipt.
    changed = json.loads(file.read_bytes())
    changed["steps"]["e1"] = next(iter(walker.steps.values()))
    file.chmod(0o600)
    file.write_text(json.dumps(changed))
    walker.ledger["positiveProofClaims"].append(dict(
        claim="Old reading", evidenceIds=["e1"], witness="findings/countordinary.txt"))
    for key, step in walker.steps.items():
        if key in walker.ledger["positiveProofClaims"][0]["evidenceIds"]:
            continue
        name = walker.nodes[step["scenario"]]["scenario"]
        expected = walker.checklist["nodes"][step["promise"]]["result"]
        walker.record(name + step["phase"], [step["scenario"]], phase=step["phase"],
                      observed=(walker.product / name).read_text(), expected=expected)
    print(json.dumps(dict(type="assistant.message", data=dict(content=json.dumps(walker.save())))))


if __name__ == "__main__":
    invoke()
