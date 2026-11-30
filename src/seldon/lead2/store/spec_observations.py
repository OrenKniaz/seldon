"""C9/C15: validate and persist proof observations against accepted spec revisions."""

import json
import re
from dataclasses import dataclass

from seldon.shared.schema import TEXT, array, choice, obj, validate
from seldon.shared.store import encode
from .graph import PROOF

OBSERVATIONS = """
    CREATE TABLE IF NOT EXISTS lead2_observation (
        id INTEGER PRIMARY KEY, revision INTEGER NOT NULL, body TEXT NOT NULL
    )
"""


OBSERVATION_BODY = obj(
    promises=array(TEXT, 1),
    witness=TEXT,
    commit=TEXT,
    session=TEXT,
    outcome=choice("built", "passed", "failed", "not-verifiable-here", "pending"),
    result=TEXT,
    walk_verdict={"type": "boolean"},
)


@dataclass(frozen=True)
class Observation:
    id: int
    revision: int
    promises: tuple[str, ...]
    witness: str
    commit: str
    session: str
    outcome: str
    result: str
    walk_verdict: bool = False


def record_observation(
    spec,
    store,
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
    body = dict(
        promises=promises,
        witness=witness,
        commit=commit,
        session=session,
        outcome=outcome,
        result=result,
        walk_verdict=walk_verdict,
    )
    validate(body, OBSERVATION_BODY, "observation")
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit, re.IGNORECASE):
        raise ValueError("Use the observed candidate's full Git commit ID.")
    body["commit"] = commit.lower()
    with store.transaction():
        snapshot = spec.snapshot(revision)
        if not snapshot.accepted:
            raise ValueError("Record an observation against an accepted revision.")
        graph = snapshot.graph
        if graph.nodes.get(witness, {}).get("kind") not in {"check", "walk"}:
            raise ValueError("Name a check or walk in the observed spec revision.")
        for promise in promises:
            if graph.nodes.get(promise, {}).get("kind") != "promise" or witness not in graph.follow(
                promise, PROOF
            ):
                raise ValueError(f"Link {witness} to promise {promise} in the observed revision.")
            origins = graph.follow(promise, upstream=True)
            if outcome != "not-verifiable-here" and not any(
                graph.nodes[ref]["kind"] == "dream" for ref in origins
            ):
                raise ValueError(f"Trace promise {promise} to the person's words before recording proof.")
        body["promises"] = list(dict.fromkeys(promises))
        row = store.db.execute(
            "INSERT INTO lead2_observation(revision, body) VALUES (?, ?)", (revision, encode(body))
        )
        return _observation(row.lastrowid, revision, body)


def read_observations(store) -> tuple[Observation, ...]:
    rows = store.db.execute("SELECT id, revision, body FROM lead2_observation ORDER BY id")
    return tuple(_observation(ref, revision, json.loads(body)) for ref, revision, body in rows)


def _observation(ref: int, revision: int, body: dict) -> Observation:
    return Observation(ref, revision, **{**body, "promises": tuple(body["promises"])})
