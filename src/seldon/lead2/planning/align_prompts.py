"""C6/R18: state back the dream, then propose optional ways to raise its ambition."""

from seldon.lead2.store.contracts import SPEC_EDITS, SPEC_STORY, TITLE
from seldon.shared.schema import REFS, TEXT, array, choice, obj
from .dream_map import MAP, MAP_COLLECTIONS

QUESTIONS = array(obj(id=TITLE, question=TEXT, recommended=TEXT, recommended_means=TEXT,
                      alternative=TEXT, alternative_means=TEXT))
NAMED = array(obj(id=TEXT, kind=choice("user", "topic", "step", "question"),
                  quote=TEXT, person=TITLE, reason=TITLE, source=TITLE))
REVISIONS = array(obj(before=TEXT, after=TEXT, why=TEXT, needs_choice={"type": "boolean"}))
CONTINUITY = """Keep earlier owner decisions unless the owner explicitly redirects.
Apply the owner's request now, including all dependent changes, even when phrased as a question.
Your previous offer is not an owner decision. Never ask them to choose their request again.
In revisions show each update with needs_choice false, before (recorded decision ID if any,
otherwise the old choice in plain words), after (short answer only) and why. Use [] for no change.
Only when YOU propose reversing an owner decision, keep it intact and set needs_choice true
with its decision ID and your alternative. The card asks for you. Give that reversal its own turn
without other edits, after applying any owner requests.
Lead with the lightest design that works and serves what the owner puts first. For your recommendation
and the alternative alike, means shows in one or two short sentences what the same people gain and give up
in the same ordinary moment. Name what they notice themselves, never the work inside the software.
If nothing is given up, don't invent it.\n"""
DIALOGUE = dict(
    revisions=REVISIONS,
    lock_intent=choice("stated", "continue", "withdrawn", "unchanged"),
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
READ = CONTINUITY + """Distil one living synthesis from the brief, documents, roadmap and whole conversation.
Lead reason and each note_effect.why with one short sentence for the owner: what their answer changed
in use, or the main outcome on the first turn. Leave planning bookkeeping out.
From round one keep two short lists in the owner's terms, with names, never IDs:
in_scope — the product and capabilities to build, each naming its users (people, agents or both).
uses — team activities and separate later projects outside this plan. For each, name the enabling capability
or say it needs no software. Put use answers here and any needed capability in in_scope. The team chooses
inputs, procedure and conclusions. Features, ideas, questions and gaps concern only the build. Ask only about
material choices and explain recommendations. Give agents scriptable paths with machine-readable results.
When agents use the product, propose task-specific usage guides or skills in scope and have an
independent agent test them by completing the tasks from those instructions alone.
Check shared paths agree on identical inputs. Give synthesis and both lists initially. Replace each changed
one in full. [] keeps it. Preserve earlier items, exceptional outcome, ordered priorities, all quality conditions
and open decisions unless clearly redirected. Explain changes and consequences. Act once per reply across reopens.
Answer direct questions first even on repeat (named question, answer in reason, source blank). Separate advice
from intent. Recommend consequential gaps, why and when. Use handles only in references. In named quote new
product users, topics and steps with local names. Link users by person. Reflect each requested product step
in focus by name with its enabling tile, feature or idea. Place now or later or explain deferral.
Place each new or changed step under the feature that performs it. In placements use the exact step
ID (map tile, never surface) in tile, its feature IDs in stories and part name in feature.
Give setup its own placement. Share a step only if it performs both jobs. Give scope and confidence.
Decided needs a receipt handle. Give payoff and cost for proposals, branches for what-if.
Challenge with evidence, cheapest viable alternative and cost. Revisit only with materially new evidence, citing
the concern in focus and new_evidence. Explain dispositions and wave for later.
Recorded product answers are settled, including notes. Remove resolved open decisions. Never ask them again
under a new name or as a map gap. In matched_answers use IDs only: question is the local question ID or gap:id,
decision is d... for match by meaning or reopen with new evidence, i... for continue, "" for new.
Recast inherited use questions and options under their IDs around product capabilities.
Use selections only for the previous offer. Respect explicit picks and their notes. For remaining recommendations
use {"group":"questions","option":"recommended","text":""}, round / review for review, accept, pass, reject or other
for ideas. Interpret the full reply including attached notes. A choice with an unconditional wish settles
the idea with that change; return its revised idea and select accept for its original group in the same turn.
A condition or preview request leaves the choice open; a question or example is not agreement.
Words never grant vision or build approval. Explain readiness. Set lock_intent to stated even for future intent,
continue when they agree or want to go on, withdrawn for reversal, else unchanged. Give one note_effect per note. At explicit Lock check attached picks:
handoff means unconditional approval with planning instructions only (empty product arrays). Otherwise explain
the change or ask a pointed question.\n"""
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

STATE_BACK = """Order development and verification of in_scope in build_work initially or on change,
else []. Link each person to their features. Size by builder effort. In impossible_sizes
list estimates clearly ruled out by the work, leaving plausible alternatives. Put exclusions
in map.outOfScope. Map each surface, including specialist tools, to an outcome.
For over six parts, use up to six surfaces as areas. Place each named part under one.
Give each human or agent
one person ref across roles and tiles and a walk per relevant surface. Use owner_person only for a named
owner using the product. Order actions and results within moments. Use map.links for handoffs. Show
controls, trade-offs, difficult conditions and recovery. Return changed graph and map rows only, local
names for additions and shown handles for edits. Keep accepted ideas. Give every new feature, including
owner additions, a story row with title, priority and primary surface. Link its steps in placements.
Use remove_map for obsolete rows, merge_people for moves, retire for
departures without successors or obsolete unagreed features. Order changed or new material choices by
importance. Ask each decision once. For a question on the map set gap.sameAs to its question ID and options
to []. Only independent gaps have their own options and empty sameAs."""

GROW = """Update uses even without a build change. Incorporate a requested refinement to an idea here using
revises and its changed story; the revised idea can be accepted in selections in the same answer.
For material changes of mind about users, surfaces or scope give new
capabilities and checks in reopenUnderstanding with ideas [], else leave reopenUnderstanding empty.
Grow the core result first through controls, trade-offs and difficult conditions,
then supporting workflows across surfaces. Respect requested focus. Offer one expansion for a Lock gap.
In step_coverage give every named user, topic and step. Put its unique ID in step, the existing
features that cover it in features, or [] if missing. For an item the owner set aside cite the
recorded decision ID in decision, otherwise "". Keep optional ideas separate.
Cover core and requested topics with idea links or reasons to defer. Offer the most useful improvement.
Every optional proposal, even a refinement of an existing feature, needs its own entry in ideas for
the owner's yes or no. In story use one plain sentence showing who does what and the visible result.
Give title, measurable gain, trade-off, estimate, local name and primary surface or "". Place in ghosts
by role, moment and tranche until accepted. Use revises "" unless editing or reviving a previous IDEA
by its idea ID, never a feature ID. Respect rejections and accepted features. Put planning risks in thin.
In owner_alerts give only other missing outcomes or risks the owner must know now, one plain line each.
Use [] if none. Avoid process terms, stage numbers and references to earlier rounds."""

BROWNFIELD = """Read pinned documents and plans as evidence of ambition, users and constraints.
Distinguish current behavior from new scope, future proof and the owner's run instructions.
Before raising a blocker search the repository for counter-evidence in code, tests and reports.
Cite the paths checked. Separate missing proof from blockers and reuse the cheapest viable prior work."""


def framing(phase, sizes):
    if phase == "understand":
        return {**DIALOGUE, **UNDERSTAND, "size": choice(*sizes),
                "impossible_sizes": array(choice(*sizes))}, READ + STATE_BACK
    return {**DIALOGUE, **EXPAND}, READ + GROW
