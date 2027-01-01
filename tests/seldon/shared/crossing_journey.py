"""A happy-path round trip cannot distinguish a clock key from an opaque booking ID."""

import asyncio
import csv
import io
import json
import subprocess
import sys
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from seldon.shared import frontdoor
from seldon.shared.run import Run
from shared.align_fixture import expanding, expansion, met, understanding, project_records
from shared.w3_fixture import Walker

LINE = "Export slot_id, starts_at, capacity_seats, staff_name once per globally unique opaque slot_id."
PRODUCER = """import json, sys

def book(booking):
    return dict(booking['selection'], staff_name=booking['name'])

if __name__ == '__main__':
    print(json.dumps(book(json.load(sys.stdin))))
"""
EXPORT = """import csv, json, sys

def export(rows, output):
    writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator='\\n')
    writer.writeheader()
    writer.writerows({KEY: r for r in rows}.values())

if __name__ == '__main__':
    export(json.load(sys.stdin), sys.stdout)
"""
# Builder checks use the delivered modules. The independent walk runs both CLI entry points.
CHECK = """import csv, io, json, os
from collections import Counter
from pathlib import Path
from book import book
from export import export

def check(inputs, expected):
    rows = [book(booking) for booking in inputs]
    output = io.StringIO()
    export(rows, output)
    actual = list(csv.DictReader(io.StringIO(output.getvalue())))
    def bag(entries):
        return Counter(tuple(str(r[k]) for k in ('slot_id', 'starts_at', 'capacity_seats', 'staff_name'))
                       for r in entries)
    print([r['slot_id'] for r in actual], flush=True)
    assert bag(rows) == bag(expected) == bag(actual)
"""


def example(second):
    rows = [dict(slot_id="008", starts_at="2033-03-11T14:15", capacity_seats=3, staff_name="Sam"),
            dict(slot_id="8", starts_at="2033-03-12T" + second, capacity_seats=12, staff_name="Tara")]
    inputs = [dict(selection={k: v for k, v in row.items() if k != "staff_name"}, name=row["staff_name"])
              for row in rows]
    return dict(input=json.dumps(inputs), expected=json.dumps(rows))


def journey(tmp_path, monkeypatch, late, fault=None, before_digest=False):
    monkeypatch.setenv("SELDON_CONCURRENT", "2")
    monkeypatch.delenv("SELDON_OFF", raising=False)
    product = tmp_path / "bookings"
    # Only the late contract needs a downstream step to test release ordering.
    names = ["Book", "Export", "Publish"] if late else ["Book", "Export"]
    beads, calls, reviews, walks = [], [], [], []
    challenge = example("14:15")
    control = example("16:10")

    def reply(q):
        kind, facts = q["kind"], project_records(q)
        if kind == "LEAD2-ALIGN":
            return expansion() if expanding(q) else understanding(dict(
                reason="Preserve bookings", product_name="Bookings", size="small", size_reason="Booking export",
                story=[dict(ref=k, story="Run " + k, title=k) for k in names],
                link=[dict(source="brief", targets=names)]))
        if "Rejected draft addresses" in facts:
            assert not calls and not reviews
            assert all(word in q["prompt"] for word in ("Book", "Export", "blank", "uniqueness"))
            beads[1]["after"][0]["contract"] = LINE
            return dict(changes=[dict(field="beads", id="Export", value=beads[1])], correction_note="")
        if kind == "LEAD2-SPEC":
            stories = {json.loads(row.split("] ", 1)[1])["title"]: row[1:].split("]")[0]
                       for row in facts["Current proposal"].splitlines() if row.startswith("[s")}
            if "Build in progress" in facts:
                promises = {json.loads(row.split("] ", 1)[1])["action"]: row[1:].split("]")[0]
                            for row in facts["Current proposal"].splitlines() if row.startswith("[v")}
                for row in beads:
                    row["outcomes"] = [stories[row["id"]], promises[row["id"]]]
                beads[1]["after"] = [dict(id="Book", kind="contract", contract=LINE)]
                return dict(reason="Cross the booking boundary", build_action="build", beads=beads)
            beads.extend(dict(id=k, outcomes=[stories[k], "$value" + k], after=[]) for k in names)
            beads[1]["after"] = [dict(id="Book", kind="ordering" if late else "contract")]
            if late:
                beads[2]["after"] = [dict(id="Export", kind="ordering")]
            return dict(reason="Publish only after export", beads=beads,
                        link=[edge for k in names for edge in (dict(source=stories[k], targets=["value" + k]),
                              dict(source="value" + k, targets=["read" + k]))],
                        promise=[dict(ref="value" + k, action=k, result="Complete " + k, not_met_if="Lost ID")
                                 for k in names],
                        walk=[dict(ref="read" + k, scenario="Run " + k, interruption="Reopen") for k in names])
        if kind == "REVIEW":
            reviews.append(kind)
            if late and not calls:
                assert "Contract edges" not in facts
                return dict(reason="Sequence only", findings="Ready")
            (key, pair), = facts["Contract edges"].items()
            assert pair == dict(producer="Book", consumer="Export", contract=LINE)
            if late:
                if "Exact instructions" in facts:
                    return dict(disposition="directed", findings=[], reason="Review the booking boundary",
                                condition_promises=[], crossings={key: challenge})
                return dict(crossings={key: challenge})
            return dict(reason="Clock time can collide across days", findings="Ready", crossings={key: challenge})
        if kind == "LEAD2-W3":
            assert calls == ["Book", "Export", "Export", *names[2:]]
            walker = Walker(q)
            walks.append(walker.product)

            def run_cli(script, data):
                return subprocess.check_output([sys._base_executable, "-IBS", script], cwd=walker.product,
                                               input=json.dumps(data), text=True)

            expected = [dict(row, capacity_seats=str(row["capacity_seats"])) for row in json.loads(challenge["expected"])]
            for phase in ("ordinary", "recovery"):
                bookings = [json.loads(run_cli("book.py", item)) for item in json.loads(challenge["input"])]
                rows = list(csv.DictReader(io.StringIO(run_cli("export.py", bookings))))
                if fault:
                    assert [r["slot_id"] for r in rows] == ["8"]
                walker.record(phase, list(walker.nodes), observed=sorted(rows, key=lambda r: r["slot_id"]),
                              expected=expected, phase=phase)
            return walker.save()
        assert kind == "WORK"
        root = Path(q["execution"]["cwd"])
        name = facts["Mission"]["bead"]
        calls.append(name)
        answer = dict(outcome="done", outcomes=met(facts, "Local run"), check_file="check_" + name + ".py")
        if name == "Export":
            case, = facts["Crossing checks"]
            assert case["input"] == challenge["input"] and case["expected"] == challenge["expected"]
            repair = "Integration repair" in facts
            if repair:
                assert not walks
                proof = frontdoor.state(product)["build"]["beads"]["Export"]
                assert "Book" in proof["reason"]
                with frontdoor.opened(product, readonly=True) as store:
                    failed = store.read(proof["crossingReceipts"]["Book"])
                    assert store.read(proof["receipt"])["status"] == "proven"
                    assert failed["candidate"] == facts["Mission"]["base"]
                    if fault:
                        assert proof["status"] == "merged-checks-pending" and failed["exitCode"] == 0
                        assert "SELDON_CROSSING_FILE" in facts["Integration repair"]["reason"]
                        other = sha256((root / "control.json").read_bytes()).hexdigest() if fault == "wrong-file" else None
                        assert failed["readSha256"] == other != failed["inputSha256"]
                    elif before_digest:
                        assert failed["status"] == "unexercised" and not failed["readSha256"]
                    else:
                        assert proof["status"] == "unverified" and failed["status"] == "failed"
                        assert (Path(failed["evidenceDir"]) / "stdout.bin").read_text().splitlines()[-1] == "['8']"
                    if not fault:
                        reason = facts["Integration repair"]["reason"]
                        error = "ValueError: unreadable booking" if before_digest else "AssertionError"
                        assert json.dumps(failed["argv"], ensure_ascii=False) in reason and error in reason
                        assert "expected exit 0" in reason and "got exit 1" in reason
                        if before_digest:
                            assert failed["inputSha256"] in reason and "no digest" in reason
            key = "r['slot_id']" if repair and not fault else "r['starts_at'].split('T')[1]"
            (root / "export.py").write_text(EXPORT.replace("KEY", key))
            answer["crossing_file"] = "cross.py"
            easy = f"check({json.loads(control['input'])!r}, {json.loads(control['expected'])!r})"
            script = CHECK + easy
            read = """import hashlib
data = Path(os.environ['SELDON_CROSSING_FILE']).read_bytes()
print(hashlib.sha256(data).hexdigest(), flush=True)
case = json.loads(data)
"""
            if fault == "ignored" and not repair:
                read = ""
            if before_digest and not repair:
                read = "raise ValueError('unreadable booking')\n" + read
            if fault == "wrong-file" and not repair:
                (root / "control.json").write_text(json.dumps(control))
                read = read.replace("os.environ['SELDON_CROSSING_FILE']", "'control.json'")
            # Even a correct digest cannot show that the script used the case.
            check = easy if fault else "check(json.loads(case['input']), json.loads(case['expected']))"
            (root / "cross.py").write_text(CHECK + read + check)
        else:
            assert "Crossing checks" not in facts
            if name == "Book":
                if late:
                    tool = frontdoor.server()
                    result = asyncio.run(tool.call_tool("note", dict(run=str(product), words=LINE, now=True)))
                    assert not result.is_error
                (root / "book.py").write_text(PRODUCER)
                booking = json.loads(control["input"])[0]
                script = f"from book import book\nassert book({booking!r})['slot_id'] == '008'"
            else:
                assert frontdoor.state(product)["build"]["beads"]["Export"]["status"] == "checked"
                script = "from pathlib import Path\nassert Path('README.md').is_file()"
        if name == names[-1]:
            (root / "README.md").write_text("Run python book.py, then python export.py with the booking list.")
            answer["fresh_copy_guide"] = "README.md"
        (root / answer["check_file"]).write_text(script)
        subprocess.check_call([sys._base_executable, "-EsBS", answer["check_file"]], cwd=root)
        return answer

    def user(item):
        return dict(request=item["request"], replyId=item["gate"], selections=[
            dict(groupId=g["id"], optionId=g["default"]) for g in item["ask"]["groups"]
            if item["gate"] != "A" or g["id"] == "round"])

    with closing(Run(product, tmp_path / "work", LINE, {}, lambda q: json.dumps(reply(q)), user)) as run:
        while run.store.cursor().state != "C":
            run.step()
            if fault and run.store.records("lead2_walk_repair"):
                repair = run.store.records("lead2_walk_repair")[-1][2]
                assert len(walks) == 1 and repair["candidate"] == run.store.cursor().candidate
                issues = [run.store.read(ref) for ref in repair["observations"].values()]
                assert any(row["wrong_or_lost_result"] and "008" in row["reproduction"]["expected"]
                           and "008" not in row["reproduction"]["observed"] for row in issues)
                assert frontdoor.state(product)["build"]["beads"]["Export"]["status"] == "checked"
                break
        else:
            assert not fault, "W3 released a broken exporter"
        assert len(walks) == 1 and len(reviews) == (2 if late else 1)
        receipts = [row for _, _, row in run.store.records("lead2_builder_proof") if row.get("crossing")]
        first = "unexercised" if fault or before_digest else "failed"
        assert [r["status"] for r in receipts] == [first, "proven"] + (["proven"] if late else [])
        assert len({r["inputSha256"] for r in receipts}) == len(receipts)
        for row in receipts:
            data = (Path(row["evidenceDir"]) / "crossing.json").read_bytes()
            assert sha256(data).hexdigest() == row["inputSha256"]
            if row["status"] != "unexercised":
                assert row["readSha256"] == row["inputSha256"]
        assert receipts[-1]["candidate"] == run.store.cursor().candidate
        assert all(r["crossing"] == receipts[0]["crossing"] for r in receipts)
