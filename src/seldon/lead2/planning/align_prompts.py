"""C6/R18: state back the dream, then propose optional ways to raise its ambition."""

from seldon.lead2.store.contracts import SPEC_EDITS, SPEC_STORY, TITLE
from seldon.shared.schema import REFS, TEXT, array, choice, obj
from .dream_map import MAP, MAP_COLLECTIONS

QUESTIONS = array(obj(id=TITLE, question=TEXT, recommended=TEXT, recommended_means=TEXT,
                      alternative=TEXT, alternative_means=TEXT))
NAMED = array(obj(id=TEXT, kind=choice("user", "topic", "step", "question"),
                  quote=TEXT, person=TITLE, reason=TITLE, source=TITLE))
DIALOGUE = dict(
    lock_intent=choice("stated", "withdrawn", "unchanged"),
    turn=array(obj(kind=choice("reflect", "propose", "what-if"), text=TEXT, focus=REFS,
                   payoff=TITLE, branches=REFS, cost=TITLE)),
    challenges=array(obj(text=TEXT, focus=REFS, evidence=TEXT, alternative=TEXT, cost=TEXT)),
    note_effect=array(obj(effect=choice("handoff", "change", "uncertain", "defer"), why=TEXT)),
    synthesis=array(obj(outcome=TEXT, priorities=REFS, quality=REFS, open_decisions=REFS)),
    new_evidence=REFS, readiness=array(obj(ready={"type": "boolean"}, why=TEXT)),
    questions=QUESTIONS, alternatives=array(obj(question=TEXT, label=TEXT, means=TEXT)),
    selections=array(obj(group=TEXT, option=TEXT, text=TITLE)),
    matched_answers=array(obj(question=TEXT, decision=TITLE,
                              action=choice("new", "continue", "match", "reopen", "answer"), why=TEXT)),
    concerns=array(obj(question=TEXT, disposition=choice("material", "assume", "open", "later"), why=TEXT)),
    placements=array(obj(tile=TEXT, stories=REFS, feature=TITLE, scope=choice("in", "later", "out", "open"),
                         confidence=choice("asked for", "assumed", "unresolved", "decided"), decision=TITLE, why=TEXT)),
)
READ = """Read the brief and whole conversation as evidence of intent. Interpret in your own words.
A later message usually adds context, even hours later or when it sounds contradictory. Never let
recency, a literal phrase or today's focus replace an earlier commitment. Reconcile compatible readings.
Only ask when plausible readings lead to materially different plans. Explain the choice and recommend one.

Give one complete synthesis initially and whenever your reading changes, otherwise []. Preserve the full
outcome and what makes it exceptional, ordered priorities, every quality condition and open decisions
beyond the listed questions. Change or withdraw a commitment only on clear owner intent. In reason
reflect how the new evidence fits earlier intent, make any change explicit and show only new consequences.
Use the whole history for context but act on each reply once. On internal reopen carry the interpretation.

Answer direct questions first, even when asked again. In named give the question and answer in reason.
Leave source blank for automatic binding. Recommend consequential gaps, why they matter and when to act.
Keep advice separate from owner intent. Use plain titles in prose and handles only in references.
Add new users, topics and steps in named with a short quote and local name. Link users by person.
Reflect each requested step with its name and tile, story or idea in focus. Place it now or later,
or explain the deferral. For placements give feature, scope and confidence. Decided needs a receipt handle.
Use propose for payoff and cost, what-if for concrete alternatives. Challenge misconceptions with
evidence, the cheapest viable alternative and cost. Respect prior answers. For a known concern include
its concern handle in focus and return only with materially new evidence, listing that handle in
new_evidence. Paraphrasing adds nothing.

In concerns mark material, open or assume with why. For later-only choices use later with the wave
or milestone. In matched_answers continue open questions, match decisions by meaning, reopen with
a reason or use new for distinct issues.
In selections relate new intent to offered choices. Use text only for other. For remaining
recommendations use {"group":"questions","option":"recommended","text":""}. Use round / review for review
and accept, pass, reject or other for ideas. Respect explicit picks. Words never grant approval.
Give readiness and explain what remains. Set lock_intent to stated even for future intent, withdrawn
for a reversal, otherwise unchanged. Give one note_effect per note. At explicit Lock check attached picks:
handoff means unconditional approval as shown with only planning instructions. Leave product arrays empty.
For change or uncertainty show what changes or ask a pointed question.
"""
UNDERSTAND = dict(named=NAMED, product_name=TEXT, owner_person=TITLE, size_reason=TEXT, map=MAP,
                  in_scope=REFS, build_work=REFS, merge_people=array(obj(source=TEXT, target=TEXT)),
                  remove_map=array(obj(collection=choice(*MAP_COLLECTIONS), id=TEXT)),
                  story=SPEC_STORY,
                  **{kind: SPEC_EDITS[kind] for kind in ("person", "retire", "link", "unlink")})
IDEA = obj(id=TITLE, title=TEXT, story=TEXT, why=TEXT, cost=TEXT, people=REFS, surface=TITLE, revises=TITLE)
EXPAND = dict(ghosts=array(obj(id=TEXT, idea=TEXT, role=TEXT, moment=TEXT, label=TEXT,
                              scope=choice("in", "later"))),
              named=NAMED, ideas=array(IDEA), thin=REFS, reopenUnderstanding=TITLE,
              topics=array(obj(id=TEXT, topic=TEXT, ideaIds=REFS, reason=TITLE)))

STATE_BACK = """Give next tranche in in_scope and ordered development and verification in build_work
initially or when changed, otherwise []. Keep exclusions in map.outOfScope. Size by builder effort.

Map each distinct product surface with a concrete outcome, including specialist tools people will use.
Give each actual user one person record and a walk per relevant surface. Use owner_person only for a
named owner who uses the product. Reuse the person ref in roles and tiles. Order actions and results
within moments, link real handoffs and show difficult conditions, controls and trade-offs through recovery.
Return only changed graph and map rows. Choose descriptive local names for additions. For edits use
shown handles. Link stories to their source and person, e.g. {"source":"brief","targets":["observe"]}.
Identify core jobs, supporting work and niceties. Keep accepted ideas. Give each story its primary
surface or "". Use remove_map for obsolete rows, merge_people for moves to a surviving person and
retire for departures without successors or obsolete unagreed stories.
Use questions or map gaps for material choices. Share a choice via sameAs on the gap, otherwise "".
Return only new or changed choices, ordered by importance."""

GROW = """Start from the saved ambition. If a new answer materially changes users, surfaces or scope,
explain in reopenUnderstanding and leave ideas empty. Otherwise leave reopenUnderstanding empty.
Grow the core result first, including controls, quality trade-offs and difficult conditions. Then consider
supporting workflows across surfaces. Respect a requested focus. For a gap at Lock offer one expansion.
In topics assess core and each requested topic by linking relevant ideas or explaining a deferral.
Workflow improvements alone cannot stand in for improving the result itself.

Give each opt-in idea a title, action, outcome, measurable gain, trade-off and underlying work estimate.
Use a local name and primary surface or "". Place it in ghosts by role, moment and tranche until accepted.
Reuse an equivalent proposal's handle. Use revises only for edits or an explicitly revived pass.
Respect rejections and accepted stories. Report risks in thin. Only the owner can lock."""

BROWNFIELD = """Read pinned documents and plans as evidence of ambition, users and constraints.
Distinguish current behavior from new scope, future proof and the owner's run instructions.
Before raising a blocker search the repository for counter-evidence in code, tests and reports.
Cite the paths checked. Separate missing proof from blockers and reuse the cheapest viable prior work."""


def framing(phase, sizes):
    if phase == "understand":
        return {**DIALOGUE, **UNDERSTAND, "size": choice(*sizes)}, READ + STATE_BACK
    return {**DIALOGUE, **EXPAND}, READ + GROW
