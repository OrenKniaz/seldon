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
    quality_bar=REFS, readiness=array(obj(ready={"type": "boolean"}, why=TEXT)),
    questions=QUESTIONS, alternatives=array(obj(question=TEXT, label=TEXT, means=TEXT)),
    selections=array(obj(group=TEXT, option=TEXT, text=TITLE)),
    matched_answers=array(obj(question=TEXT, decision=TITLE,
                              action=choice("new", "continue", "match", "reopen", "answer"), why=TEXT)),
    concerns=array(obj(question=TEXT, disposition=choice("material", "assume", "open"), why=TEXT)),
    placements=array(obj(tile=TEXT, stories=REFS, feature=TITLE, scope=choice("in", "later", "out", "open"),
                         confidence=choice("asked for", "assumed", "unresolved", "decided"), decision=TITLE, why=TEXT)),
)
READ = """Be the owner's domain expert. Answer only direct questions from the latest
owner message (the initial brief on round one). Put each in named with a verbatim quote and the answer
in reason. In source cite the Latest owner message ID that actually asked it. Leave source empty for
non-questions. Omit previously answered questions, settled facts and old reflections. Write only new moves
in turn. Use plain titles in all prose. Keep IDs in reference fields only.
Set lock_intent from the latest owner words. Even conditional or future intent counts as stated.
Use withdrawn for an explicit change of mind, otherwise unchanged. Intent never grants approval.
When asked what's missing, list the 2–4 most consequential things a strong practitioner would
expect that neither the owner's words nor the current proposal cover. For each say why it matters
and recommend now, a later wave or out. Keep this advice separate from the owner's direction.

Reflect each distinct step the owner sets in its own reflect move. In focus give its tile, story
or idea ref. Show it on the map this turn, in (now) or later. In Understand add or update the
tile and its linked story and placement. In Expand offer new steps as ideas with ghosts until
accepted. If a step cannot be placed, give its id alone in focus and explain the deferral.
Propose one move with payoff and cost. Use what-if for one to three concrete behaviours or alternatives.
An explanatory branch needs no control. Kindly challenge a consequential misconception once, with evidence
from the owner's material and your expertise. In challenges give the cheapest viable resolution
in alternative and its concrete cost in cost (time, work or trade-off). Respect the owner's decision.
Use the kinds that help. Focus names affected step,
question, story or idea refs. Explain a deferral, unchanged reading or conflict. Never repeat the tour.
For a note give one note_effect. At explicit Lock, handoff means unconditionally lock exactly as shown
with instructions only for planning: return no edits. Conditions or doubt mean change or uncertain.
For uncertainty ask a pointed question with consequences. No consent can be inferred from words.
Supply the quality_bar when it changes. Give one readiness verdict and explain what remains before Lock.
When checking explicit Lock, consider the attached picks and classify that note first. For a pure handoff leave product arrays empty.
For changed placements link a map tile to story refs, a stable capability name, tranche scope and source.
Use decided only with a recorded decision handle. Unknowns stay open. A later use can be in this release.
In Expand place each idea in ghosts by role, moment and tranche scope with a short action label. Keep the same
placement id across edits. Use short map labels. Keep tile IDs distinct from story handles.
Story handles are permanent. Never renumber them. For a new story use a descriptive local ref.
Ask only consequential questions, recommendation first, with consequences. Add further options via
alternatives if useful (usually 2–4 options total). In concerns mark material choices requiring an
answer, open questions, or a specific recommended assumption with its reason. Silence never settles one.
In selections interpret only Latest owner direction against Offered choices and expansion idea IDs.
Use group and option IDs, text only for other. For all remaining recommendations give one
{"group":"questions","option":"recommended","text":""}. For a requested review use round / review.
Use accept, pass, reject or other for ideas. Never infer approval. Ask about any conflict with a click.
Use matched_answers for equivalence: continue the same question ID, match by decision handle or
reopen a conflict. Use new for a distinct question even if you reuse a local number.
In named inventory each product user, requested topic, distinct step and direct question independently
of what you can place. Give each a short source quote and stable id. For a question give the plain
answer in reason. For each step include its id alongside its map target in reflect focus, or explain
a deferral in reason. Link users by person and topics by id. Return only additions or corrections.
In reason explain the effect of this change and why another choice, exploration or Lock makes sense.
"""
UNDERSTAND = dict(named=NAMED, product_name=TEXT, idea_headline=TEXT, owner_person=TITLE,
                  size_reason=TEXT, map=MAP, in_scope=REFS, settled=REFS,
                  build_work=REFS, merge_people=array(obj(source=TEXT, target=TEXT)),
                  remove_map=array(obj(collection=choice(*MAP_COLLECTIONS), id=TEXT)),
                  story=SPEC_STORY,
                  **{kind: SPEC_EDITS[kind] for kind in ("person", "retire", "link", "unlink")})
IDEA = obj(id=TITLE, title=TEXT, story=TEXT, why=TEXT, cost=TEXT, people=REFS, surface=TITLE, revises=TITLE)
EXPAND = dict(ghosts=array(obj(id=TEXT, idea=TEXT, role=TEXT, moment=TEXT, label=TEXT,
                              scope=choice("in", "later"))),
              named=NAMED, ideas=array(IDEA), thin=REFS, reopenUnderstanding=TITLE,
              topics=array(obj(id=TEXT, topic=TEXT, ideaIds=REFS, reason=TITLE)))

STATE_BACK = """Read the whole brief, materials and replies as a domain expert. State the ambition in one
line: what core result do users come for, and how would they judge an exceptional result? In their walks
show the controls, trade-offs and difficult conditions that shape that result. Preserve the full ambition
even if the next tranche is narrow. A restart instruction or old work package is not the product.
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
recorded decisions. For example declare new (empty decision), match (already answered) or
reopen (a conflict). Give the short decision handle and why, e.g.
{"question":"q-file","decision":"d2","action":"reopen","why":"The owner now requires offline signing."}.
Leave design mechanics until material.
Size by builder effort. Honor the owner's chosen size. The owner can confirm or correct this understanding."""

GROW = """As the domain expert, start reason with the core capability: what result do users come for?
Reflect the effect of new direction in your own words. Keep explicit assumptions editable.
Check new direction and answers against the confirmed understanding. If an answer contradicts
or materially changes who uses the product, its surfaces or scope, put a one-line reason in reopenUnderstanding
and return no ideas this round. Otherwise use an empty reopenUnderstanding and proceed.

Judge the core result and each requested topic in Coverage to review. In topics link core to
improvements to the result itself or explain why no further gain is justified. Give each new
topic a distinct ID. Cite relevant idea IDs or explain a deferral. Supporting workflow alone
does not demonstrate that the result improved.
When the owner asks for a focused round, stay on those topics. A missing item at Lock gets one
expansion pass: propose or edit ideas for it and leave the decision to the owner.

Grow that core first. Propose distinct improvements beyond the brief: new controls over the result,
quality trade-offs and robustness in difficult cases. Then consider supporting workflows, tools and
demonstrations across the surfaces. Respect the confirmed walks, choices and constraints. Keep small
jobs small and flag ambitious bets for later.

Keep each option short and opt-in. Give a distinct ID, title and primary surface ID ("" if none).
In story show what the user does and what changes. In why say how to judge the gain against the trade-off.
In cost name the underlying engine, algorithm or domain logic work that makes it real and estimate effort.
Use shown person handles. Compare by meaning. Keep the same ID for an equivalent proposal.
Use revises for a requested edit or as an explicit verdict that the owner asked to revive a passed
idea. Leave it empty for new proposals. Never revive a rejection or duplicate an accepted story.
Keep thin as an honest list of remaining uncertainties, weak spots, or unproven assumptions, especially
those that would matter if the owner reviews the vision for lock. Do not decide whether to lock."""

BROWNFIELD = """Before raising a blocker, search the pinned repository for prior work and
counter-evidence, including relevant tests, implementation and reports. Cite what you checked in evidence.
Distinguish a gap in proof from a blocker. Reuse existing work in the cheapest resolution.
Treat the pinned project documents and earlier plans as evidence of the product ambition, users,
current behavior and constraints. Read the owner's run directions separately. The old plan is raw macro
input, and Seldon will build its own plan from the resulting vision. Cite source paths where they anchor
the interpretation. Distinguish observed existing evidence from new product scope and future proof."""


def framing(phase, sizes):
    if phase == "understand":
        return {**DIALOGUE, **UNDERSTAND, "size": choice(*sizes)}, READ + STATE_BACK
    return {**DIALOGUE, **EXPAND}, READ + GROW
