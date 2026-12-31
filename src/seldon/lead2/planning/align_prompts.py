"""C6/R18: state back the dream, then propose optional ways to raise its ambition."""

from seldon.lead2.store.contracts import SPEC_EDITS, SPEC_STORY, TITLE
from seldon.shared.schema import REFS, TEXT, array, choice, obj
from .dream_map import MAP, MAP_COLLECTIONS

QUESTIONS = array(obj(id=TITLE, question=TEXT, recommended=TEXT, recommended_means=TEXT,
                      alternative=TEXT, alternative_means=TEXT))
NAMED = array(obj(id=TEXT, kind=choice("user", "topic", "step", "question"),
                  quote=TEXT, person=TITLE, reason=TITLE, source=TITLE))
REVISIONS = array(obj(before=TEXT, after=TEXT, why=TEXT, needs_choice={"type": "boolean"}))
CONTINUITY = """Keep owner decisions. Apply explicit corrections and dependent changes now.
For each revision give before (decision ID if settled), after and why. Set needs_choice false
unless you propose reversing a decision. Offer that separately with its ID, keeping it intact.
Recommend the lightest working design. Explain the cost of heavier options.\n"""
DIALOGUE = dict(
    revisions=REVISIONS,
    lock_intent=choice("stated", "withdrawn", "unchanged"),
    turn=array(obj(kind=choice("reflect", "propose", "what-if"), text=TEXT, focus=REFS,
                   payoff=TITLE, branches=REFS, cost=TITLE)),
    challenges=array(obj(text=TEXT, focus=REFS, evidence=TEXT, alternative=TEXT, cost=TEXT)),
    note_effect=array(obj(effect=choice("handoff", "change", "uncertain", "defer"), why=TEXT)),
    in_scope=REFS, uses=REFS, synthesis=array(obj(outcome=TEXT, priorities=REFS, quality=REFS, open_decisions=REFS)),
    new_evidence=REFS, readiness=array(obj(ready={"type": "boolean"}, why=TEXT)),
    questions=QUESTIONS, alternatives=array(obj(question=TEXT, label=TEXT, means=TEXT)),
    selections=array(obj(group=TEXT, option=TEXT, text=TITLE)),
    matched_answers=array(obj(question=TEXT, decision=TITLE,
                              action=choice("new", "continue", "match", "reopen", "answer"), why=TEXT)),
    concerns=array(obj(question=TEXT, disposition=choice("material", "assume", "open", "later"), why=TEXT)),
    placements=array(obj(tile=TEXT, stories=REFS, feature=TITLE, scope=choice("in", "later", "out", "open"),
                         confidence=choice("asked for", "assumed", "unresolved", "decided"), decision=TITLE, why=TEXT)),
)
READ = CONTINUITY + """Lead reason and note_effect.why with what changes for the owner. Answer direct questions
first (named question, source blank). Separate intent from advice. Quote newly named users, topics
and steps with local IDs. Link users to people and focus each step on its tile, feature or idea.
Return synthesis, in_scope (capabilities and users) and uses (team activities, future projects and
enabling needs) initially. Replace only changed lists in full, [] keeps the rest. Preserve priorities,
quality and unresolved decisions. Make agent paths scriptable with guides and independent checks.
For new or changed steps give placements with tile ID, feature refs in stories, part name in feature,
scope and confidence. Include setup. Cite decided choices by receipt. Explain deferrals and payoff.
Give costs for proposals, branches for what-if and evidence and cheaper alternatives for challenges.
Revisit concerns only with new_evidence and their concern-N reference in focus.
Resolve prior choices before asking material questions. In matched_answers use question or gap:id,
decision d... for match or reopen with evidence, i... for continue, "" for new. Use selections only
on unpicked items of the last card, including idea accept/pass/reject/other, round review or questions
recommended. Words cannot approve. Explain readiness. Set lock_intent stated even for future intent,
withdrawn for reversal, otherwise unchanged. Give a note_effect per note. At explicit Lock use handoff
only for unconditional approval with planning instructions alone and empty product arrays.
Otherwise explain the change or ask a specific question.\n"""
UNDERSTAND = dict(named=NAMED, product_name=TEXT, owner_person=TITLE, size_reason=TEXT, map=MAP,
                  build_work=REFS, merge_people=array(obj(source=TEXT, target=TEXT)),
                  remove_map=array(obj(collection=choice(*MAP_COLLECTIONS), id=TEXT)),
                  story=SPEC_STORY, **{kind: SPEC_EDITS[kind] for kind in ("person", "retire", "link", "unlink")})
IDEA = obj(id=TITLE, title=TEXT, story=TEXT, why=TEXT, cost=TEXT, people=REFS, surface=TITLE, revises=TITLE)
EXPAND = dict(ghosts=array(obj(id=TEXT, idea=TEXT, role=TEXT, moment=TEXT, label=TEXT,
                              scope=choice("in", "later"))),
              named=NAMED, ideas=array(IDEA), thin=REFS, reopenUnderstanding=TITLE,
              step_coverage=array(obj(step=TEXT, features=REFS, decision=TITLE)), owner_alerts=REFS,
              topics=array(obj(id=TEXT, topic=TEXT, ideaIds=REFS, reason=TITLE)))

STATE_BACK = """Order development and verification in build_work initially or on change. Size by agent effort.
Exclude only impossible_sizes. Map surfaces to outcomes, grouping over six parts under up to six areas.
Link people to features. Reuse each person across roles and tiles. Give each a walk per relevant surface,
ordered within moments, including controls, tradeoffs, recovery and handoffs via map.links.
Set owner_person only for a named owner using the product. Use map.outOfScope for exclusions.
Return changed rows only. Use local names for additions and plan handles for edits. Give every new
feature a story, title, priority and surface. Keep accepted ideas. Use remove_map, merge_people and
retire for explicit removals and moves. Order choices by importance. For a shared question set gap.sameAs
to its ID with options []. Independent gaps get options and empty sameAs."""

GROW = """For material changes to users, surfaces or scope give new capabilities and checks in
reopenUnderstanding with ideas [], else leave it empty. Update uses even without a build change.
In step_coverage give every named user, topic and step by ID and covering feature refs or [].
Cite the decision ID for items set aside. Cover core and requested topics with idea links or reasons.
Improve core workflows and difficult cases first. Offer an expansion for a Lock gap. Give every
optional idea its own entry for choice, with title, story, visible gain, trade-off, estimate, local name
and primary surface. Place in ghosts by role, moment and tranche. Use revises only for a prior idea ID.
Respect rejections. Keep risks in thin and only urgent missing outcomes or risks in owner_alerts."""


BROWNFIELD = """Read pinned documents and plans as evidence of ambition, users and constraints.
Distinguish current behavior from new scope, future proof and the owner's run instructions.
Before raising a blocker search the repository for counter-evidence in code, tests and reports.
Cite the paths checked. Separate missing proof from blockers and reuse the cheapest viable prior work."""


def framing(phase, sizes):
    if phase == "understand":
        return {**DIALOGUE, **UNDERSTAND, "size": choice(*sizes),
                "impossible_sizes": array(choice(*sizes))}, READ + STATE_BACK
    return {**DIALOGUE, **EXPAND}, READ + GROW
