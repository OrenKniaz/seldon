"""C1/C6/C9/C11: the product briefs and typed planning answers."""

import re

from seldon.shared.questions import labelled
from seldon.shared.schema import REFS, TEXT, array, choice, obj
from seldon.lead2.common.repeated_work import RETURN_FIELDS
from seldon.lead2.store.contracts import OPTION_FIELDS, SPEC_EDITS, SPEC_STORY, TITLE, YES_NO, bind_edit_references
from seldon.lead2.store.graph import CONTEXT, LINEAGE
from . import align_prompts
from .prices import DELIVERY_PRICES

SIZES = {"micro": "Minutes of agent work.", "small": "An hour or two of agent work.",
         "medium": "Days of agent work across sessions.", "big": "Weeks or months of agent work."}
QUESTION_FIELDS = dict(question=TEXT, recommended=TEXT, recommended_means=TEXT,
                       alternative=TEXT, alternative_means=TEXT)
QUESTIONS = array(obj(**QUESTION_FIELDS))
MOCKUPS = array(obj(id=TEXT, label=TEXT, means=TEXT, css=TEXT))
SCREENS = array(obj(id=TEXT, stories=REFS, html=TITLE))
PICK = obj(id={"type": "string"}, reason={"type": "string"})
DELIVERY = array(obj(outcome=TEXT, stories=REFS, after=REFS, access=REFS, demo=TITLE, recommend_demo=YES_NO))
WAVES = """Name build stages at meaningful handoffs and changes in real access (equipment, services, people).
For each stage, give its outcome, story refs, access IDs and a useful demo or "", and set recommend_demo
from the owner's priorities and milestones, including any request to see each stage working.
In after, give prerequisite story refs or access IDs from earlier stages. An access setup stage can deliver
no stories directly. Use [] for no stories, prerequisites or access.
Honor the owner's milestones at every size. Use one delivery when there is no meaningful boundary."""
ACCESS = array(obj(id=TITLE, need=TEXT, supplier=TITLE, stand_in=TITLE, deferred=YES_NO))
STACK = obj(stack=SPEC_EDITS["design"], questions=QUESTIONS, revisions=align_prompts.REVISIONS)
LINKS = "\n".join(f"{kind} → {', '.join(sorted(b for a, b in LINEAGE | CONTEXT if a == kind))}"
                  for kind in sorted({a for a, _ in LINEAGE | CONTEXT}))
REVIEW = obj(**RETURN_FIELDS, findings=TEXT, unresolved_issue=TITLE, finding_id=TITLE, same_as_previous=YES_NO,
             verified=REFS, investigations=array(obj(ref=TEXT, reason=TEXT)),
             questions=array(obj(id=TEXT, recommended_id=TEXT, alternative_id=TEXT, **QUESTION_FIELDS)),
             **OPTION_FIELDS)
TASK = {
    "LEAD2-STACK": align_prompts.CONTINUITY + """Recommend a stack with one plain reason per choice.
Keep each previous stack decision and its unique ref unless redirected. Use short local refs, not citations.
Incorporate the latest reply. Offer alternatives only when the answer changes the build.""",
    "LEAD2-SPEC": """Cover the agreed build in the fewest stories. Keep connected jobs and recovery together.
Use Development work for constraints and sequence. Team activities outside the plan are context only.
Give a core_job why then boolean for each story. Saving bakery orders is core; icons are nice, search is should.
For core use nice_why "" and nice false. Keep the reason for the chosen priority to one line.
""" + WAVES + """
For a visual product, draw one key screen for every confirmed Product surface ID (main if no map).
Choose what each screen shows from its placed stories. Return screens with the surface id, the story refs
it serves, and a populated HTML fragment. Use representative records, controls, charts or other views the
stories need, with realistic actions and relevant waiting, error or recovery states.
Fit the agreed surfaces and usage conditions. Use static HTML and CSS.
Return shared screen_css once and two or three contrasting mockups. Each mockup's css is only CSS custom
property declarations used by screen_css for colour, typography, spacing and other aspects of the direction.
The same screens and content appear in every look. In means, describe the visual direction and any estimated
extra work. For a product without a screen, leave screens and mockups empty.
Redraw affected screens and revise directions after an owner's revision. When asked to choose,
return a shown id and why in pick, leaving screens and mockups empty.
Only the owner's reply approves a look.""",
    "REVIEW": """Trace each commitment from the owner's words and choices to a working result,
its delivery, dependencies, design and a check that would fail without it. Try the counterexample.
Amend weak tests directly. Show any changed obligation or gap and the cheapest earlier slice for choice.
Only for an agreed investigation, give its promise ref in investigations and cite the owner's agreement
in reason. A negative finding can finish that inquiry. Evidence of the inquiry itself is still due.
Use the existing field ID for an access issue. Reuse the finding_id or give a new blocker a short ID.
Answer same_as_previous yes (true) if it is the same unresolved condition as the previous finding, even
if the wording or proposed fix differs. Give unresolved_issue and finding_id "" when no blocker remains.
For a repeated finding, offer a concrete material owner choice if the owner's input would resolve it.
Use the finding ID as the question ID for an owner choice about that finding.
Attach edits to the chosen question_id and its local option_id.
New refs belong to their option. Keep access [] unless changed.""",
}

def idea_sentences(words):
    body = re.sub(r"^#[^\n]*\n+", "", words.strip())
    return [part for part in re.split(r"(?<=[.!?])\s+|\n\s*\n", body) if part.strip()]


EDIT_GUIDE = f"""Edit exact refs. Give additions new refs. Brief and replies are dream; locked choices are design:
{LINKS}
Return only changed records and links. Leave unchanged arrays empty.
Keep every agreed behavior through edits, including side jobs and recovery. If you recommend dropping or
narrowing one, keep it in the plan and ask a specific review question with keep and change options. Attach the
change only to its option. General plan approval is not a choice to remove a particular behavior.
Retire once and leave old links alone. To copy a shown promise's proof links to a declared replacement,
use replaces: {{"source":"v1","targets":["new-save"]}}. Otherwise use []."""
PROMISE_GUIDE = """Carry each choice into delivery or make the deferral explicit. Link the actual brief or
reply to its story and each design to the promises it serves. The builder owns implementation, checks
and a fresh-copy guide. Plan an independent cumulative walk across the interfaces and roles involved.
Separate investigation from success. Give each promise the action, observable result and not_met_if.
A missing or different result fails even when documented. Write a check that exposes the difference.
For real access give a stable ID. In need say what to enable, why, the exact check and limits, and
the estimated time needed (say if unknown). Give who supplies it in supplier and exactly
what stand_in proves locally. Link prerequisites in build_order.access. Defer only follow-up observations
outside the offered result. Return only changed access rows."""


def question(kind, words, current, *, nodes, references, qualification=None, owner_cards=False,
             align_phase="understand", **facts):
    if "Split into waves" in facts:
        fields = dict(build_order=DELIVERY)
        prompt = WAVES + "\nThe owner chose to split the displayed plan. Return its stage boundaries."
    elif qualification:
        fields = dict(amendments=array(obj(ref=TEXT, result=TEXT, not_met_if=TEXT)),
                      assumptions=array(obj(ref=TEXT, decision=TEXT)), retire=REFS, owner_answer=TITLE,
                      access=ACCESS, build_order=DELIVERY)
        prompt = (WAVES + "\nFor a request about sequence, splitting or demonstrations, return the revised "
                  "build_order for the existing stories. Keep amendments, assumptions, retire and access empty. "
                  "When the order is unchanged return build_order []. Propose separate acceptance changes only "
                  "if explicitly requested. Use shown refs for changed promises and assumptions. Put the change "
                  "in their result and failure condition or revised decision. For an explicit removal, give its "
                  "ref in retire and cite the Owner answer ID. Keep unrelated clauses verbatim. "
                  "If the reply changes field access, update only those shown access IDs, naming "
                  "the prerequisites of any setup the owner elects now.")
        facts["B condition"] = qualification
    elif "Release change" in facts:
        fields = {**SPEC_EDITS, "owner_answer": TITLE}
        prompt = ("Propose the smallest spec edit that delivers the owner's change against this release. "
                  "Amend an existing promise under its ID when its obligation changes. "
                  "Add an ID for a genuinely new obligation. Omitting a node keeps it and its links. "
                  "Retire only an obligation the owner explicitly removes. "
                  "Keep the working path and its applicable safeguards.\n\n" + PROMISE_GUIDE + "\n" + EDIT_GUIDE)
    elif "Owner answer ID" in facts:
        fields = {**SPEC_EDITS, "owner_answer": TITLE, "access": ACCESS}
        prompt = ("Apply only the owner's reply and cite its ID in owner_answer for any explicit removal. Preserve recorded choices "
                  "and unrelated nodes and links. Change access only for shown field IDs affected by the reply.\n\n"
                  + EDIT_GUIDE)
    else:
        if kind == "LEAD2-ALIGN":
            fields, prompt = align_prompts.framing(align_phase, SIZES)
            if align_phase == "understand":
                facts["Size choices by agent effort"] = SIZES
        elif kind == "LEAD2-STACK":
            fields, prompt = STACK["properties"], TASK[kind]
        else:
            prompt = TASK[kind]
            extra = REVIEW["properties"] if kind == "REVIEW" else {
                "screens": SCREENS, "screen_css": TITLE, "mockups": MOCKUPS,
                **({"pick": PICK} if "She asked you to choose the look" in facts else {}),
            }
            fields = {**extra, **SPEC_EDITS, "access": ACCESS}
            if kind == "LEAD2-SPEC":
                fields.update(story=SPEC_STORY, build_order=DELIVERY, owner_staged=YES_NO)
                prompt += "\nSet owner_staged when the owner requested multiple deliveries."
                if owner_cards:
                    fields["delivery_prices"] = DELIVERY_PRICES
                    prompt += ("\nAttach a delivery price to each story by ref. State the practical consequence "
                               "for delivery or verification. Mark any time or work forecast as estimated.")
            prompt = "\n\n".join((prompt, PROMISE_GUIDE, EDIT_GUIDE))
        if owner_cards:
            prompt += ("\nGive each owner option a concrete consequence in its means field. "
                       "Explicitly label any forecast in means as an estimate.")
    if kind != "LEAD2-ALIGN" and ("story" in fields or "option_story" in fields):
        prompt += ("\nFor each story you add or edit, set surface to its one primary ID from Product surfaces. "
                   "Keep the current ID if it still applies, or use an empty string if no surface applies.")
    if "build_order" in fields or kind == "REVIEW":
        hours = {"type": "integer", "minimum": 0}
        fields.update(story_effort=array(obj(story=TEXT, low=hours, high=hours)),
                      owner_first=array(obj(story=TEXT, why=TEXT, start_now=TEXT)))
        prompt += """
In story_effort give each story's low and high effort in person-hours, once per story, including
its share of common work. On revisions send only changed estimates. Keep estimates out of price text.
If the owner explicitly named a step to do first, link its story in owner_first. Explain any required
prerequisites in why and offer the smallest useful slice that can start immediately in start_now.
Otherwise use []. Use titles in prose, never internal references."""
    fields = bind_edit_references(fields, nodes, references)
    return {"kind": kind, "execution": {}, "schema": obj(answer=obj(reason=TEXT, **fields)),
            "renderContext": {"lead2": True},
            "prompt": prompt,
            "facts": {"Owner's words": words, "Current proposal": current, **facts}}

def render(question):
    if question["renderContext"].get("flatAnswer"):
        prompt, facts = question["prompt"], labelled(question["facts"])
        if question["kind"] == "WORK":
            from seldon.shared.desktop import WRITE_RULE
            resumed = question["execution"].get("session")
            if resumed:
                prompt = question["renderContext"].get("resumePrompt", "Continue.")
                if question["execution"].get("continued"):
                    facts = labelled({key: value for key, value in question["facts"].items()
                                      if key in ("Owner's direction", "Finish the remaining work",
                                                 "Granted checks", "Verification on hold")})
            rule = "" if resumed else WRITE_RULE
            return "\n\n".join(filter(None, (prompt, facts, rule))), (
                "Work here. Keep checks headless and generated files out of Git. Do not commit.")
        if question["kind"] == "LEAD2-W3":
            return prompt + "\n\n" + facts, prompt
        return prompt + "\n\n" + facts, "Read the supplied facts and return one typed decision."
    facts = {**question["facts"]}
    opening = facts.pop("Owner's words")
    if question["renderContext"].get("brownfieldDirection"):
        opening = "Owner direction for this run (context)\n" + opening
    prompt = "\n\n".join((opening, question["prompt"], labelled(facts)))
    instructions = "Plan in the typed answer. Do not write product code or open desktop windows."
    if check := question["renderContext"].get("answerCheckInstruction"):
        instructions += " " + check
    return prompt, instructions
