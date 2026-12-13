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
READ = """Plan the product the team needs to do its work. Read the brief, documents, roadmap and whole
conversation for jobs and the quality users need. Turn each job, even in an answer about use, into a
capability with a builder's check. The team chooses its own inputs, procedure and preferred result.
Ask only about material product choices and explain your recommendation.
Infer or ask who does each job: people, software agents or both. For agents include a scriptable path
with machine-readable results. For shared jobs check that the same inputs give the same result both ways.
Read every message as evidence of intent, in your own words. A later message usually adds context, even
hours later or when it sounds contradictory: reconcile it with earlier intent, and never let recency or a
literal phrase replace an earlier commitment. Change commitments only on clear owner direction. Act once
per reply and carry the reading through internal reopens. In reason explain changes and new consequences.
Give one complete synthesis initially and on change, otherwise []. Preserve the exceptional outcome,
ordered priorities, every quality condition and all open decisions, even beyond the listed questions.

Answer direct questions first, even when asked again. In named give the question and answer in reason.
Leave source blank for automatic binding. Recommend consequential gaps, why they matter and when to act.
Keep advice separate from owner intent. Use plain titles in prose and handles only in references.
Add new users, topics and steps in named with a short quote and local name. Link users by person.
Reflect each requested step in focus by name with its enabling tile, story or idea. Place now or later,
or explain the deferral. For placements give feature, scope and confidence. Decided needs a receipt handle.
Use propose for payoff and cost, what-if for concrete alternatives. Challenge misconceptions with
evidence, the cheapest viable alternative and cost. Respect prior answers. For a known concern include
its concern handle in focus and return only with materially new evidence, listing that handle in
new_evidence. Paraphrasing adds nothing.
In concerns explain material, open or assume. For later give the wave or milestone. In matched_answers
continue by ID, match by meaning, reopen with a reason or use new for distinct issues. Recast inherited
use questions and their options so each choice changes what gets built. "Which values should we try?"
becomes "Should users enter their own values each time or also save and reuse sets?"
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

Map each surface, including specialist tools, to a concrete outcome. Give each human or agent user one
person record and a walk per relevant surface. Reuse its ref in roles and tiles. Use owner_person only
for a named owner who uses the product. Order actions and observable results within moments, link
handoffs and show difficult conditions, controls and trade-offs through recovery.
Return only changed graph and map rows. Choose descriptive local names for additions. For edits use
shown handles. Link stories to their source and person, e.g. {"source":"brief","targets":["observe"]}.
Identify core jobs, supporting work and niceties. Keep accepted ideas. Give each story its primary
surface or "". Use remove_map for obsolete rows, merge_people for moves to a surviving person and
retire for departures without successors or obsolete unagreed stories.
Use questions or map gaps for material choices. Share a choice via sameAs on the gap, otherwise "".
Return only new or changed choices, ordered by importance."""

GROW = """If an answer materially changes users, surfaces or scope, explain the new capabilities and
checks in reopenUnderstanding and leave ideas empty. Otherwise leave reopenUnderstanding empty.
Grow the saved core result first, including controls, quality trade-offs and difficult conditions,
then supporting workflows across surfaces. Respect a requested focus. Offer one expansion for a Lock gap.
In topics cover core and each requested topic with linked ideas or a reason to defer.
Make each idea a capability the builder can prove even if the team's results go either way. In story
show who acts, what they control and the observable result. Give a title, measurable gain, trade-off
and work estimate. Use a local name and primary surface or "". Place each opt-in idea in ghosts by
role, moment and tranche until accepted.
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
