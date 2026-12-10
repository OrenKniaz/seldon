"""C6/R18: state back the dream, then propose optional ways to raise its ambition."""

from seldon.lead2.store.contracts import SPEC_EDITS, SPEC_STORY, TITLE
from seldon.shared.schema import REFS, TEXT, array, choice, obj
from .dream_map import MAP

QUESTIONS = array(obj(question=TEXT, recommended=TEXT, recommended_means=TEXT,
                      alternative=TEXT, alternative_means=TEXT))
UNDERSTAND = dict(product_name=TEXT, idea_headline=TEXT, owner_person=TITLE,
                  size_reason=TEXT, questions=QUESTIONS, map=MAP, in_scope=REFS, settled=REFS,
                  story=SPEC_STORY,
                  **{kind: SPEC_EDITS[kind] for kind in ("person", "retire", "link", "unlink")})
IDEA = obj(title=TEXT, story=TEXT, why=TEXT, cost=TEXT, people=REFS, surface=TITLE, revises=TITLE)
EXPAND = dict(ideas=array(IDEA), thin=REFS)

STATE_BACK = """First read the whole brief, source materials and owner replies for the scale of the ambition
and the quality the owner expects. State that ambition in one concrete line that covers the whole product
effort and its defining outcomes. Preserve an exceptional goal and articulate what would make it exceptional,
even if the next tranche is narrow. Raise the quality bar with product insight; keep a deliberately small
job excellent at its own scale. A restart instruction, old work package or planning procedure is not the product.
Show the next tranche in in_scope and the exclusions from that tranche in map.outOfScope.

Identify the distinct experiences or tools the ambition calls for. A core product, the way people develop,
tune, test or research it, and the way people demonstrate it can be separate surfaces with different users
and success criteria. Include only surfaces supported by this dream. Name each in map.surfaces with a stable
id, a label, and a concrete outcome that says what excellent looks like there. Preserve consequential known
controls, modes and evidence in the relevant walks, including later work where it defines the larger ambition.
Inventory every distinct role in the materials and owner replies before writing walks. Include behind-the-scenes
and specialist users with their actual jobs, even when one person fills multiple roles. Do not collapse tuning,
research, preparation, operation, evaluation, or other distinct jobs into a generic operator.
Use the same ref in person and map.roles (reuse shown person handles). Give every person a walk, including
people already in the graph. Walk their job separately on each relevant surface: use its id in each tile's
surface, with an action and result per step, from first setup through use, handoff, evidence or recovery as relevant.
Order steps within each moment; link real handoffs. Explain uncertainty in a gap where the documents leave a job unclear.
Add or update linked base stories
for the user's brief and choices. Give new stories only when supported by that input. Distinguish the core
job from useful supporting work and niceties. Edit shown refs, give new items distinct refs, and return
only changed graph records and links. For example {"source":"brief","targets":["observe-result"]}.
Keep the previously accepted expansion stories unless the owner explicitly changes them.

Show explicit decisions from the owner's words in settled and rely on the provided recorded choices.
Ask about your biggest remaining uncertainties about who, what, why or what counts as success. Prefer
concrete alternatives about the experience, capability, priorities and evidence. Put a question in either
questions or a role-specific map gap. Give a recommendation first and a practical consequence for each
option. Do not ask about a settled choice. Leave design mechanics until they are material to the outcome.
Size by builder effort. Honor the owner's chosen size. The owner can confirm or correct this understanding."""

GROW = """Use the confirmed ambition, surfaces, user walks, tranche and settled decisions. Work like a product
cofounder. For each named surface, look for an exceptional outcome: a breakthrough in a user's job, a leap in
quality or confidence, or a research bet with a measurable payoff. Develop the core experience and any tools,
evaluation or demonstration experiences on their own merits. Look for compound gains across surfaces, such as
better tuning evidence that also makes a demonstration more persuasive. Propose capabilities or improvements the
owner did not name. Link each idea to its primary surface id in surface, or use "" when none is recorded.
Consider strong near-term improvements and larger moves where warranted. Respect the ambition and constraints,
and say when a proposal belongs later. For a deliberately small dream, raise quality without inflating scope.
Routine hygiene and restating existing stories are not expansion. Name any surface where the opportunity is still thin.

Each idea is opt-in. Give it a short title, one observable user story, why it advances the ambition,
and rough work or cost (including a dependency or trade-off where it matters, labeled as an estimate).
Use the shown person handles for people. Do not reoffer accepted or rejected ideas. For an owner-edited
idea, return the revised proposal using its exact ID in revises. For new ideas use an empty revises.
Keep thin as an honest list of remaining uncertainties, weak spots, or unproven assumptions, especially
those that would matter if the owner reviews the vision for lock. Do not decide whether to lock."""

BROWNFIELD = """Treat the pinned project documents and earlier plans as evidence of the product ambition, users,
current behavior and constraints. Read the owner's run directions separately. The old plan is raw macro
input, and Seldon will build its own plan from the resulting vision. Cite source paths where they anchor
the interpretation. Distinguish observed existing evidence from new product scope and future proof."""


def framing(phase, sizes, editable):
    if phase == "understand":
        return {**UNDERSTAND, "size": choice(*sizes)}, STATE_BACK
    idea = {**IDEA["properties"], "revises": choice("", *editable)}
    return {**EXPAND, "ideas": array(obj(**idea))}, GROW
