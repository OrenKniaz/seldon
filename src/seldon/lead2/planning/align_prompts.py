"""C6/R18: state back the dream, then propose optional ways to raise its ambition."""

from seldon.lead2.store.contracts import SPEC_EDITS, SPEC_STORY, TITLE
from seldon.shared.schema import REFS, TEXT, array, choice, obj
from .dream_map import MAP, MAP_COLLECTIONS

QUESTIONS = array(obj(id=TITLE, question=TEXT, recommended=TEXT, recommended_means=TEXT,
                      alternative=TEXT, alternative_means=TEXT))
NAMED = array(obj(id=TEXT, kind=choice("user", "topic"), quote=TEXT, person=TITLE, reason=TITLE))
READ = """Read the owner's original words and new directions before proposing changes. In named, capture
each product user and requested topic separately with a short source quote and a distinct stable id.
Return only additions or corrections to the reading shown. Link users by person handle and topics by
the same id in topics during expansion. Give a reason for any deferral. Leave unused fields empty.
In reason explain the effect of this change and why another choice, exploration or Lock makes sense.
"""
UNDERSTAND = dict(named=NAMED, product_name=TEXT, idea_headline=TEXT, owner_person=TITLE,
                  size_reason=TEXT, questions=QUESTIONS, map=MAP, in_scope=REFS, settled=REFS,
                  build_work=REFS, merge_people=array(obj(source=TEXT, target=TEXT)),
                  remove_map=array(obj(collection=choice(*MAP_COLLECTIONS), id=TEXT)),
                  matched_answers=array(obj(question=TEXT, decision=TITLE, action=choice("new", "match", "reopen"),
                                            why=TEXT)),
                  story=SPEC_STORY,
                  **{kind: SPEC_EDITS[kind] for kind in ("person", "retire", "link", "unlink")})
IDEA = obj(id=TITLE, title=TEXT, story=TEXT, why=TEXT, cost=TEXT, people=REFS, surface=TITLE, revises=TITLE)
EXPAND = dict(named=NAMED, ideas=array(IDEA), thin=REFS, reopenUnderstanding=TITLE,
              topics=array(obj(id=TEXT, topic=TEXT, ideaIds=REFS, reason=TITLE)))

STATE_BACK = """First read the whole brief, source materials and owner replies for the scale of the ambition
and the quality the owner expects. State that ambition in one concrete line that covers the whole product
effort and its defining outcomes. Preserve an exceptional goal and articulate what would make it exceptional,
even if the next tranche is narrow. Raise the quality bar with product insight; keep a deliberately small
job excellent at its own scale. A restart instruction, old work package or planning procedure is not the product.
Show the next tranche in in_scope and the exclusions from that tranche in map.outOfScope.

Identify the distinct experiences or tools the product provides to its users. A specialist tool for testing,
tuning, research or demonstration can be part of the product when people use the delivered capability.
Include only surfaces supported by this dream. Name each in map.surfaces with a stable
id, a label, and a concrete outcome that says what excellent looks like there. Preserve consequential known
controls, modes and evidence in the relevant walks, including later work where it defines the larger ambition.

Use one person record per distinct product user or user group, even when that user does several distinct jobs.
Keep all those jobs in their walks. Ownership, reviewing or building this project belongs to development.
Include someone who also runs development only for the jobs where they use the delivered product. Set
owner_person only if the owner is also a named product user. Put requested implementation or verification
tasks in build_work, with their order and acceptance constraints where given. Keep them out of product stories.

Use the same ref in person and map.roles (reuse shown person handles). Give every product user a walk.
Walk their job on each relevant surface: use its id in each tile's
surface, with an action and result per step, from first setup through use, handoff, evidence or recovery as relevant.
Order steps within each moment; link real handoffs. Explain uncertainty in a gap where the documents leave a job unclear.

Return only new or changed map rows. Use [] for unchanged collections. Reuse IDs for moves and edits.
Omission preserves the existing rows and order.
Use remove_map with the collection and existing ID to remove obsolete surfaces, steps, links, gaps or
exclusions. Use merge_people with shown person IDs, one source per row and the final surviving user as
target. Seldon carries over the source's walks and trace links. Use retire for a person who should leave
the product map without a successor, or an obsolete unagreed story. Merge and retire each source only once.
Return the current build_work and next tranche in full.

Add or update linked base stories for the user's brief and choices. Give new stories only when supported
by that input. For each story, put its one primary map.surfaces ID in surface. Use "" if no surface applies.
Distinguish the core
job from useful supporting work and niceties. Edit shown refs, give new items distinct refs, and return
only changed graph records and links. For example {"source":"brief","targets":["observe-result"]}.
Keep the previously accepted expansion stories unless the owner explicitly changes them.

Put only newly settled facts from free text in settled. Never restate structured picks.
Return only new questions or changes to open IDs. Preserve unrelated open questions by omission.
Ask about your biggest remaining uncertainties about who, what, why or what counts as success. Prefer
concrete alternatives about the experience, capability, priorities and evidence. Put a question in either
questions or a role-specific map gap. Order questions and gaps by importance. If a map gap
represents a question in questions, set its sameAs to that question ID so only one group is asked.
Otherwise leave sameAs empty. Give a recommendation first and a practical consequence for each
option. Use a local q-prefixed ID or gap:<id>. Compare each question and gap by meaning with the
recorded decisions. In matched_answers declare new (empty decision), match (already answered) or
reopen (a conflict). Give the short decision handle and why, e.g.
{"question":"q-file","decision":"d2","action":"reopen","why":"The owner now requires offline signing."}.
Leave design mechanics until material.
Size by builder effort. Honor the owner's chosen size. The owner can confirm or correct this understanding."""

GROW = """Check Latest owner direction and Newly answered product choices against the confirmed understanding. If an answer contradicts
or materially changes who uses the product, its surfaces or scope, put a one-line reason in reopenUnderstanding
and return no ideas this round. Otherwise use an empty reopenUnderstanding and proceed.

When Latest owner direction names topics to explore, cover every one before adding other ideas.
List each in topics with a distinct ID and a short topic description. For each topic give the
IDs of the ideas that cover it, or a one-line reason if you cannot propose or edit a covering idea.
When the owner asks for a focused round, stay on those topics. A missing item at Lock gets one
expansion pass: propose or edit ideas for it and leave the decision to the owner.

Use the confirmed ambition, surfaces, user walks, tranche and settled decisions. Work like a product
cofounder. For each named surface, look for an exceptional outcome: a breakthrough in a user's job, a leap in
quality or confidence, or a research bet with a measurable payoff. Develop the core experience and any tools,
evaluation or demonstration experiences on their own merits. Look for compound gains across surfaces, such as
better tuning evidence that also makes a demonstration more persuasive. Propose capabilities or improvements the
owner did not name. Link each idea to its primary surface id in surface, or use "" when none is recorded.
Consider strong near-term improvements and larger moves where warranted. Respect the ambition and constraints,
and say when a proposal belongs later. For a deliberately small dream, raise quality without inflating scope.
Routine hygiene and restating existing stories are not expansion. Name any surface where the opportunity is still thin.

Each idea is opt-in. Put the most important ideas first. Give each a distinct ID, a short title,
one observable user story, why it advances the ambition,
and rough work or cost (including a dependency or trade-off where it matters, labeled as an estimate).
Use the shown person handles for people. Do not reoffer accepted or rejected ideas. For an owner-edited
idea, return the revised proposal using its exact ID in revises. Leave passed ideas alone
unless Latest owner direction requests reviving one, then put that existing ID in revises. For new ideas use an empty revises.
Keep thin as an honest list of remaining uncertainties, weak spots, or unproven assumptions, especially
those that would matter if the owner reviews the vision for lock. Do not decide whether to lock."""

BROWNFIELD = """Treat the pinned project documents and earlier plans as evidence of the product ambition, users,
current behavior and constraints. Read the owner's run directions separately. The old plan is raw macro
input, and Seldon will build its own plan from the resulting vision. Cite source paths where they anchor
the interpretation. Distinguish observed existing evidence from new product scope and future proof."""


def framing(phase, sizes):
    if phase == "understand":
        return {**UNDERSTAND, "size": choice(*sizes)}, READ + STATE_BACK
    return EXPAND, READ + GROW
