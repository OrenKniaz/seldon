"""C8/C9/C19: the living spec's SQLite writer and decision bindings."""

import json
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime

from seldon.shared.schema import validate
from seldon.shared.store import Store, encode
from seldon.lead2.common.build_status import build_status
from .contracts import BATCH_SCHEMA, NODE_BODIES, normalise_edits
from .graph import Delta, Graph, edited
from .spec_observations import OBSERVATION_BODY as OBSERVATION_BODY
from .spec_observations import OBSERVATIONS, Observation, read_observations, record_observation

SNAPSHOTS = """
    CREATE TABLE IF NOT EXISTS lead2_spec (
        id INTEGER PRIMARY KEY, parent INTEGER NOT NULL, graph TEXT NOT NULL,
        mode TEXT NOT NULL, author TEXT NOT NULL, reason TEXT NOT NULL, time TEXT NOT NULL
    )
"""
DECISIONS = """
    CREATE TABLE IF NOT EXISTS lead2_spec_decision (
        gate TEXT NOT NULL, revision INTEGER NOT NULL, approval TEXT NOT NULL UNIQUE,
        PRIMARY KEY(gate, revision)
    )
"""
@dataclass(frozen=True)
class Snapshot:
    revision: int = 0
    parent: int | None = None
    graph: Graph = field(default_factory=Graph)
    mode: str = ""
    author: str = ""
    reason: str = ""
    time: str = ""
    accepted: bool = True


@dataclass(frozen=True)
class EditResult:
    revision: int
    accepted: bool
    names: dict[str, str] = field(default_factory=dict)


class Conflict(ValueError):
    def __init__(self, expected: int, current: int, delta: Delta):
        self.current = current
        self.changes = delta.describe()
        changes = "\n".join(self.changes) or "The graph has no net changes."
        super().__init__(f"Revision {expected} is out of date. Read revision {current} and retry.\n{changes}")


class SpecStore:
    def __init__(self, store: Store, *, readonly=False):
        self._store = store
        if readonly:
            return
        with store.transaction():
            for statement in (SNAPSHOTS, DECISIONS, OBSERVATIONS):
                store.db.execute(statement)

    def _initialized(self):
        return self._store.db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'lead2_spec'"
        ).fetchone() is not None

    def revisions(self) -> list[tuple[int, str]]:
        if not self._initialized():
            return []
        return self._store.db.execute("SELECT id, time FROM lead2_spec ORDER BY id").fetchall()

    def snapshot(self, revision: int | None = None) -> Snapshot:
        if revision is None:
            if not self._initialized():  # Model setup precedes the first spec writer.
                return Snapshot()
            revision = self._store.db.execute("""
                SELECT COALESCE(MAX(id), 0) FROM lead2_spec
                WHERE mode != 'scope-proposal' OR id IN
                    (SELECT revision FROM lead2_spec_decision WHERE gate = 'scope')
            """).fetchone()[0]
        if revision == 0:
            return Snapshot()
        row = self._store.db.execute("""
            SELECT parent, graph, mode, author, reason, time,
                   mode != 'scope-proposal' OR id IN
                       (SELECT revision FROM lead2_spec_decision WHERE gate = 'scope')
            FROM lead2_spec WHERE id = ?
        """, (revision,)).fetchone()
        if row is None:
            raise ValueError(f"Unknown spec revision {revision}. Read the current spec before editing.")
        parent, body, mode, author, reason, time, accepted = row
        graph = json.loads(body)
        return Snapshot(revision, parent, Graph(graph["nodes"], tuple(map(tuple, graph["links"])),
                                               graph.get("story_keys", {}), graph.get("replacements", {})),
                        mode, author, reason, time, bool(accepted))

    def read_slice(self, node: str, revision: int | None = None) -> tuple[int, Graph]:
        snapshot = self.snapshot(revision)
        graph = snapshot.graph
        kind = graph.nodes.get(node, {}).get("kind")
        if kind not in {"story", "promise"}:
            raise ValueError(f"Choose an active feature or promise in revision {snapshot.revision}: {node}")
        refs = graph.follow(node) | graph.follow(node, upstream=True)
        if kind == "story":
            refs.update(target for source, target in graph.links
                        if source == node and graph.nodes[target]["kind"] == "walk")
        return snapshot.revision, graph.select(refs)

    def apply(self, batch: dict, *, author: str, owner_answer=None, draft=None, reply=None) -> EditResult:
        validate(batch, BATCH_SCHEMA, "batch")
        if not batch["reason"].strip() or not author.strip():
            raise ValueError("Supply an author and a reason for the edit.")
        with self._store.transaction():
            current = self.snapshot()
            requested = self.snapshot(batch["revision"])
            self._require_head(requested, current)
            if draft and (draft.parent != current.revision or draft.accepted or batch["mode"] != "scope-proposal"):
                raise ValueError("Refine the displayed pending proposal against its accepted parent.")
            base = draft.graph if draft else current.graph
            graph, names = edited(base, batch)
            if reply and (draft or graph != current.graph or batch["mode"] != "scope-proposal"):
                # The owner's words and the stories changed by that reply share one revision.
                targets = Delta(base, graph).affected_stories() & graph.nodes.keys()
                words = dict(op="add", name="$reply", node=dict(kind="dream", words=reply))
                links = [dict(op="link", source="$reply", target=ref) for ref in sorted(targets)]
                graph, _ = edited(graph, {"edits": [words, *links]})
            delta = Delta(current.graph, graph)
            mode = batch["mode"]
            if graph == current.graph:
                return EditResult(current.revision, True)
            scope = self._needs_scope(delta)
            if owner_answer and owner_answer == self._store.cursor().requestedChange:
                self._record("approval", owner_answer)
                batch["reason"] += f" (owner answer {owner_answer})"
            mode = ("scope-proposal" if mode == "scope-proposal" or scope else
                    "wording-only" if mode == "wording-only" and _wording_only(delta) else "substantive")
            row = self._store.db.execute("""
                INSERT INTO lead2_spec(parent, graph, mode, author, reason, time) VALUES (?, ?, ?, ?, ?, ?)
            """, (current.revision, encode(asdict(graph)), mode, author, batch["reason"],
                  datetime.now(UTC).isoformat()))
            return EditResult(row.lastrowid, mode != "scope-proposal",
                              {name: ref for name, ref in names.items() if ref in graph.nodes})

    def proposals(self) -> tuple[Snapshot, ...]:
        rows = self._store.db.execute("""
            SELECT id FROM lead2_spec WHERE mode = 'scope-proposal'
                AND id NOT IN (SELECT revision FROM lead2_spec_decision WHERE gate = 'scope')
            ORDER BY id
        """)
        return tuple(self.snapshot(revision) for revision, in rows)

    def pins(self) -> dict[str, int]:
        return dict(self._store.db.execute(
            "SELECT gate, revision FROM lead2_spec_decision WHERE gate IN ('A', 'B')"))

    def build_status(self) -> dict:
        return build_status(self, self._store)

    def bind_decision(self, gate: str, revision: int, approval: str) -> None:
        """Bind the displayed revision and materialize A's accepted defaults in the same transaction."""
        if gate not in {"A", "B", "scope"}:
            raise ValueError("Choose A, B or scope.")
        with self._store.transaction():
            if approval and self.decision(gate, revision) == approval:
                return
            request, words = self._check_approval(gate, revision, approval)
            if self._store.db.execute(
                "SELECT 1 FROM lead2_spec_decision WHERE gate = ? AND approval = ?", (gate, approval),
            ).fetchone():
                return
            snapshot = self.snapshot(revision)
            current = self.snapshot()
            if gate == "scope":
                if snapshot.mode != "scope-proposal" or snapshot.accepted:
                    raise ValueError("Bind scope approval to a pending proposal.")
                self._require_head(self.snapshot(snapshot.parent), current)
                if plan := request["subject"].get("proposed_plan"):
                    self._store.cursor(replace(self._store.cursor(), leadPlan=plan))
            else:
                pins = self.pins()
                if revision == 0 or gate in pins or (gate == "B" and "A" not in pins):
                    raise ValueError("Pin A then B, each once, on a saved spec.")
                self._require_head(snapshot, current)
            if gate == "A" and "alignment" in request["subject"]:
                from seldon.lead2.planning.align_reply import lock_picks

                revision = lock_picks(self, self._store, request, words, self._store.read(approval))
            if gate == "A" and (edits := accepted_defaults(
                    request, self._store.read(approval).get("choices", {}))):
                revision = self.apply(dict(revision=revision, mode="substantive", edits=edits,
                                           reason="Record defaults accepted at A"), author="owner").revision
            if gate == "B" and (priorities := self._store.read(approval).get("priorities")):
                from seldon.lead2.common import inbox

                answer = dict(story_edits=[dict(ref=k, priority=v) for k, v in priorities.items()])
                refs = {ref: ref for ref in priorities}
                edits, errors = normalise_edits(snapshot.graph, answer, refs)
                if errors:
                    raise ValueError(errors[0])
                for edit in edits:
                    edit["node"]["planner_priority"] = snapshot.graph.nodes[edit["id"]].get("priority", "must")
                revision = self.apply(dict(revision=revision, reason="Record the owner's feature priorities",
                                           edits=edits, mode="substantive"), author="owner").revision
                context = dict(requests={approval: "Your priority choices"}, revision=snapshot.revision)
                inbox.record(self._store, approval, context, answer, refs, revision)
            self._store.db.execute("INSERT INTO lead2_spec_decision VALUES (?, ?, ?)",
                                   (gate, revision, approval))

    def bind_direction(self, revision, candidate, verdict):
        """Bind an owner-directed scope revision to its actual instructions and review."""
        with self._store.transaction():
            draft = self._record("lead2_scope_candidate", candidate)
            review = self._record("answer", verdict)
            snapshot = self.snapshot(revision)
            self._require_head(self.snapshot(draft["parent"]), self.snapshot())
            if (draft["revision"] != revision or not draft["requests"]
                    or (snapshot.parent != draft["parent"] if not snapshot.accepted else revision != draft["parent"])
                    or review["kind"] != "REVIEW"
                    or review["binding"] != {"scope": revision, "candidate": candidate}
                    or review["answer"]["disposition"] != "directed" or review["answer"]["findings"]):
                raise ValueError("Use the owner's instructions and review bound to the pending scope revision.")
            for ref, words in draft["requests"].items():
                if ref == draft["change"]:
                    direction = self._record("approval", ref)
                    raw = self._record("user_words", direction["userWords"])
                    original = self._record("decision_request", direction["request"])
                    refined = direction.get("previousDirection")
                    if refined:
                        offer = self._record("decision_request", raw["request"])
                        bound = offer["subject"].get("change") == refined
                    else:
                        offer, bound = original, raw["request"] == direction["request"]
                        if not bound and original["gate"] == "C":
                            accepted = self._record("approval", raw["request"])
                            bound = (accepted["effect"] == "approve" and accepted["request"] == direction["request"]
                                     and accepted["subject"] == original["subject"])
                    if (direction["effect"] != "direct" or raw["words"] != words or not bound
                            or raw.get("rejected") or raw["origin"] != offer["origin"]
                            or original["subject"]["lead2_revision"] != draft["parent"]):
                        raise ValueError("Use the original release direction.")
                elif self._record("owner_note", ref)["words"] != words:
                    raise ValueError("Use the original owner note.")
            subject = dict(lead2_revision=revision, change=draft["change"], plan_answer=draft["source"],
                           proposed_plan=draft["plan"])
            receipt = self._store.record("lead2_directed_scope", dict(
                subject=subject, candidate=candidate, review=verdict, requests=draft["requests"],
                reason=review["answer"]["reason"]))
            self._store.cursor(replace(self._store.cursor(), leadPlan=draft["plan"]))
            if not snapshot.accepted:
                self._store.db.execute("INSERT INTO lead2_spec_decision VALUES (?, ?, ?)",
                                       ("scope", revision, receipt))
            return receipt

    def decision(self, gate: str, revision: int) -> str | None:
        row = self._store.db.execute(
            "SELECT approval FROM lead2_spec_decision WHERE gate = ? AND revision = ?",
            (gate, revision)).fetchone()
        return row[0] if row else None

    def apply_review_options(self, revision, approval):
        """The displayed choice authorizes exactly its saved patch on the offered revision."""
        with self._store.transaction():
            request, words = self._check_approval("Review choices", revision, approval)
            saved = self._record("lead2_review_options", request["subject"]["options"])
            picks = {pick["group"]: pick["optionId"] for pick in request["ask"]["retained"]}
            picks.update((pick["groupId"], pick["optionId"]) for pick in words.get("selections", []))
            if ref := words.get("directionAnswer"):
                direction = self._record("answer", ref)
                if (direction["kind"] != "LEAD2-PLAN-DIRECTION"
                        or direction["binding"] != dict(request=words["request"], replyId=words["replyId"],
                                                        revision=revision)):
                    raise ValueError("Use the interpretation of this owner's reply to these review choices.")
                if direction["answer"]["option"] == "recommend":
                    for group in request["ask"]["groups"]:
                        picks.setdefault(group["id"], group["default"])
            edits = [edit for group, options in saved["patches"].items()
                     for edit in options.get(picks.get(group), [])]
            if not edits:
                return revision
            result = self.apply(dict(revision=revision, mode="substantive", edits=edits,
                                     reason=f"Apply the owner's review choices ({approval})"), author="owner",
                                reply=words["words"])
            if not result.accepted:
                self._store.db.execute("INSERT INTO lead2_spec_decision VALUES (?, ?, ?)",
                                       ("scope", result.revision, approval))
            return result.revision

    def observe(
        self,
        revision: int,
        *,
        promises: list[str],
        witness: str,
        commit: str,
        session: str,
        outcome: str,
        result: str,
        walk_verdict=False,
    ) -> Observation:
        return record_observation(
            self,
            self._store,
            revision,
            promises=promises,
            witness=witness,
            commit=commit,
            session=session,
            outcome=outcome,
            result=result,
            walk_verdict=walk_verdict,
        )

    def observations(self) -> tuple[Observation, ...]:
        return read_observations(self._store)

    def _require_head(self, requested: Snapshot, current: Snapshot) -> None:
        if requested.revision != current.revision:
            raise Conflict(requested.revision, current.revision, Delta(requested.graph, current.graph))

    def scope_revision(self):
        return self._store.db.execute(
            "SELECT MAX(revision) FROM lead2_spec_decision WHERE gate = 'scope'").fetchone()[0]

    def _needs_scope(self, delta: Delta) -> bool:
        pins = self.pins()
        if "B" not in pins:
            return False
        if promise_changes(delta):
            return True
        locked = self.snapshot(max(pins["B"], self.scope_revision() or 0)).graph.nodes
        for ref in delta.nodes & locked.keys():
            if locked[ref]["kind"] == "story":
                old = delta.before.nodes[ref]["story"]
                new = delta.after.nodes.get(ref, {}).get("story", "")
                if new != old and not new.startswith(old + "\n"):
                    return True
        return False

    def _check_approval(self, gate: str, revision: int, approval: str) -> dict:
        receipt = self._record("approval", approval)
        request = self._record("decision_request", receipt.get("request"))
        words = self._record("user_words", receipt.get("userWords"))
        subject = request.get("subject", {})
        effects = {"approve", "waive"} if gate == "B" else {"approve"}
        if (request.get("gate") != gate or subject.get("lead2_revision") != revision
                or type(subject.get("lead2_revision")) is not int or not request.get("origin")
                or receipt.get("subject") != subject or receipt.get("effect") not in effects
                or words.get("request") != receipt["request"] or words.get("origin") != request.get("origin")
                or not words.get("words")):
            raise ValueError(f"Use the person's approval bound to {gate} revision {revision}.")
        return request, words

    def _record(self, kind: str, ref: str | None) -> dict:
        if isinstance(ref, str) and ref.startswith("r") and ref[1:].isascii() and ref[1:].isdigit():
            row = self._store.db.execute("SELECT body FROM record WHERE id = ? AND kind = ?",
                                         (ref[1:], kind)).fetchone()
            if row:
                return json.loads(row[0])
        raise ValueError(f"Use a stored {kind} record, got {ref!r}.")


def accepted_defaults(request, choices):
    offered, edits = request.get("ask", {}).get("groups", []), []
    for group in [*offered, *request["subject"].get("assumed", [])]:
        if not group["id"].startswith(("q", "gap:")):
            continue
        picked = choices.get(group["id"], {}) if group in offered else {}
        if "alignment" in request["subject"] and group in offered and not (picked or group.get("assumed")):
            continue
        option_id = picked.get("optionId", group["default"])
        option = next((item for item in group["options"] if item["id"] == option_id), None)
        edits.append(dict(op="add", name=None, node=dict(
            kind="design", reason="Product choice", owner_choice=bool(picked),
            decision=f"{group['question']} {option['label'] if option else picked['text']}",
            words=option["means"] if option else picked["text"],
        )))
    return edits


def promise_changes(delta):
    return {ref for ref in delta.nodes
            if (delta.after.nodes.get(ref) or delta.before.nodes[ref])["kind"] == "promise"
            and not _presentation_only(delta.before.nodes.get(ref), delta.after.nodes.get(ref))}


def _wording_only(delta: Delta) -> bool:
    return not delta.links and all(_presentation_only(delta.before.nodes.get(ref), delta.after.nodes.get(ref))
                                   for ref in delta.nodes)


def _presentation_only(old, new):
    return old and new and all(old[key] == new[key] for key in NODE_BODIES[old["kind"]]["properties"])
