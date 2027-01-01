"""C1/C6/C9/C11: the product briefs and typed planning answers."""

import os
import re

from seldon.shared import desktop
from seldon.shared.questions import labelled
from seldon.shared.store import encode
from seldon.shared.schema import REFS, TEXT, array, choice, obj
from seldon.lead2.common.repeated_work import RETURN_FIELDS
from seldon.lead2.store.contracts import REF_GUIDE, OPTION_FIELDS, STORY_EDIT, SPEC_EDITS, SPEC_STORY, TITLE, YES_NO, bind_edit_references
from seldon.lead2.store.graph import CONTEXT, LINEAGE
from seldon.lead2.common import beads, context_files
from . import align_prompts
from .prices import DELIVERY_PRICES

SIZES = {"micro": "Minutes of agent work.", "small": "An hour or two of agent work.",
         "medium": "Days of agent work across sessions.", "big": "Weeks or months of agent work."}
QUESTION_FIELDS = dict(question=TEXT, recommended=TEXT, recommended_means=TEXT,
                       alternative=TEXT, alternative_means=TEXT)
QUESTIONS = array(obj(**QUESTION_FIELDS))
MOCKUPS = array(obj(id=TEXT, label=TEXT, means=TEXT, css=TITLE))
PIXELS = {"type": "integer", "minimum": 1}
SCREENS = array(obj(id=TEXT, stories=REFS, width=PIXELS, height=PIXELS,
                    drawings=array(obj(look=TEXT, html=TITLE))))
VISUALS = dict(mockups=MOCKUPS, screens=SCREENS, screen_css=TITLE)
LOOK_GUIDE = """Design a bold, polished product in use. Follow the owner's references and usage conditions.
For each confirmed Product surface ID (main without a map), choose its key decision and placed feature refs.
Give the intended viewport width and height in CSS pixels, e.g. desktop 1440×900, tablet 1024×768,
phone 390×844. Fill the canvas edge to edge. Check box sizes, reset body margin and fit the first view.
Show the normal job already underway with rich, realistic sample records and a clear next action.
Lead with what the person uses to decide. Give that artifact most of the space. Replace slogans,
disclaimers and lists of features with the actual work. Keep warnings at the affected control. The
gallery labels illustrative data once. Never claim access or real results. Keep reason to one line.
Design each mockup from a blank canvas. Start with a different organizing idea for each workflow:
a dense instrument with a working matrix and linked detail, a calm guided flow built around one
annotated comparison, a daring data-first composition with oversized figures and a panoramic graphic.
Adapt to the product. Make them unmistakable in grayscale, even on the smallest surface. Vary the
central visualization, navigation, reading order, type and geometry. Avoid repeating the same shell.
Keep facts consistent across looks. For analysis, draw the full working view in inline SVG and HTML:
readable plots with numeric ticks on both axes, units, legend, selected values and a populated matrix
or table for comparison. For other products give the core artifact the same specificity and craft.
For each screen supply separate HTML in drawings for each mockup ID (look).
Use self-contained static HTML and CSS, no scripts or external assets. Each mockup runs in isolation.
Give it a complete independent stylesheet in css, including body colours and type. Put only basic
resets in screen_css. Check contrast, selector matches and SVG fills. Describe the practical tradeoff
in means. Only the owner approves."""
PICK = obj(id={"type": "string"}, reason={"type": "string"})
DELIVERY = array(obj(outcome=TEXT, stories=REFS, after=REFS, access=REFS, demo=TITLE, recommend_demo=YES_NO))
WAVES = """Name build stages at meaningful handoffs and changes in real access (equipment, services, people).
Separate work that can run locally or with fixtures from checks that require outside access or input.
Apply Owner decisions before proposing new needs. Keep local work independent of those checks,
including through intermediate stages. Put the access ID
only on the stage that needs it. Name the exact acceptance check that must wait and what can proceed.
List each feature in exactly one delivery. When something starts small and grows, split it: one feature
for the first working part and one for each later part, each with its own promise and check. Each delivery
then holds every part its demo needs. A delivery builds something. Put pure trials in a demo.
Leave wave numbers out of titles and demos. Seldon numbers the agreed build order.
Give each outcome, feature refs, access IDs and a demo or "". For each demo, name who can do what with
this and earlier deliveries, and how they can see success without explanation or future work. Pull forward
the minimum agreed prerequisites or call the stage setup. Set recommend_demo from owner priorities.
In after, give prerequisite feature refs or access IDs from earlier stages. An access setup stage can deliver
no features directly. Use [] for no features, prerequisites or access.
Honor the owner's milestones at every size. Use one delivery when there is no meaningful boundary."""
ACCESS = array(obj(id=TITLE, need=TEXT, owner_line=TITLE, supplier=TITLE, stand_in=TITLE,
                   deferred=YES_NO, promises=REFS))
STACK = obj(stack=SPEC_EDITS["design"], questions=QUESTIONS, revisions=align_prompts.REVISIONS)
LINKS = "\n".join(f"{kind} → {', '.join(sorted(b for a, b in LINEAGE | CONTEXT if a == kind))}"
                  for kind in sorted({a for a, _ in LINEAGE | CONTEXT} - {"dream"}))
REVIEW = obj(retry=RETURN_FIELDS["retry"], findings=TEXT, build_order=DELIVERY,
             cannot_complete=dict(RETURN_FIELDS["cannot_complete"], description=(
                 "Only parts of the plan review you could not perform. Explain each limit to the owner. "
                 "Running the planned checks belongs to delivery.")),
             unresolved_issue=dict(TITLE, description="Remaining gap in the plan itself, or empty."),
             finding_id=TITLE, same_as_previous=YES_NO,
             verified=REFS, investigations=array(obj(ref=TEXT, reason=TEXT)),
             questions=array(obj(id=TEXT, recommended_id=TEXT, alternative_id=TEXT, **QUESTION_FIELDS)),
             **OPTION_FIELDS)
TASK = {
    "LEAD2-STACK": align_prompts.CONTINUITY + """In reason tell the owner first, in plain words, where
it runs, what they pay per month (estimate or unknown if needed), and who handles startup, backups
and updates. For a small group or one place recommend running locally without monthly fees unless
the owner's needs require more. Explain any unavoidable cost or upkeep. Save technical names for stack.
Return the complete updated stack ready for approval, with one short reason per choice. Keep stable
refs and unaffected choices. Previous stack is a draft. Replace conflicting entries directly.
Offer alternatives only when the answer changes the build.""",
    "LEAD2-SPEC": """Cover the agreed build in the fewest features that fit the deliveries. Keep connected jobs and recovery together.
Use build_work under Alignment in plan.json for constraints and sequence. Team activities outside the plan are context only.
For new features, core_job means essential (must), nice means optional, both false means should.
Keep existing priorities. Give one line of rationale. For core use nice_why "" and nice false.
""" + WAVES + "\n" + LOOK_GUIDE + "\nFor a product without a screen leave screens and mockups empty.",
    "REVIEW": """Trace each commitment from the owner's words and choices to a working result,
its delivery, dependencies, design and a check that would fail without it. Try the counterexample.
Amend weak tests directly. Show any changed obligation or gap and the cheapest earlier slice for choice.
Only for an agreed investigation, give its promise ref in investigations and cite the owner's agreement
in reason. A negative finding can finish that inquiry. Evidence of the inquiry itself is still due.
Use the existing field ID for an access issue. Reuse the finding_id or give a new blocker a short ID.
Answer same_as_previous yes (true) if it is the same unresolved condition as the previous finding, even
if the wording or proposed fix differs. Give unresolved_issue and finding_id "" when no blocker remains.
Revise build_order if the review or owner's direction changes dependencies. Otherwise return [].
Use questions only for decisions that change the product. State any remaining gap plainly in unresolved_issue.
Use the finding ID as the question ID for an owner choice about that finding.
Attach edits to the chosen question_id and its local option_id.
New refs belong to their option. Keep access [] unless changed.\n""" + WAVES,
}

def idea_sentences(words):
    body = re.sub(r"^#[^\n]*\n+", "", words.strip())
    return [part for part in re.split(r"(?<=[.!?])\s+|\n\s*\n", body) if part.strip()]


EDIT_GUIDE = f"""{REF_GUIDE} Locked choices are design:
{LINKS}
Return only changed records and links. The array name supplies the node kind shown in Current proposal.
For each check, include action and expected. Leave evidence empty if there are no citations. Leave unchanged arrays empty.
Apply explicit owner corrections directly. Keep every other agreed behavior, including side jobs and recovery.
If you propose dropping or reversing one, preserve it through drafting. In REVIEW ask a specific
question with keep as the recommended option and change as the alternative. Attach the
change only to its option. General plan approval is not a choice to remove a particular behavior.
Keep a promise's ID when revising it. If reissuing under new IDs, retire the old ID once and
declare replaces: {{"source":"v1","targets":["v2"]}}. This carries its proof links.
Leave old links alone. Retire without a replacement only for an explicit removal by the owner."""
PROMISE_GUIDE = """Carry each choice into delivery or make the deferral explicit. Link each design
to the promises it serves. The builder owns implementation, checks
and a fresh-copy guide. Plan an independent cumulative walk across the interfaces and roles involved.
Separate investigation from success. Give each promise the action, observable result and not_met_if.
A missing or different result fails even when documented. Write a check that exposes the difference.
For real access give a stable ID. In need say what to enable, why, the exact check and limits, and
the estimated time needed (say if unknown). Give who supplies it in supplier and exactly
what stand_in proves locally. In promises list the refs that need this input, including shared refs.
Link prerequisites in build_order.access. Defer only follow-up observations
outside the offered result. Return only changed access rows."""


def question(kind, *, nodes, references, qualification=None, owner_cards=False, walk_findings=False,
             align_phase="understand", **facts):
    if "Split into waves" in facts:
        fields = dict(build_order=DELIVERY)
        prompt = WAVES + "\nThe owner chose to split the displayed plan. Return its stage boundaries."
    elif qualification or "Owner answer ID" in facts or "Build in progress" in facts:
        fields = {} if qualification else dict(SPEC_EDITS)
        prompt = """Propose the smallest change to the displayed agreement. Keep unrelated clauses verbatim.
For in-scope build advice leave edits empty and give the builder direction in reason.
Keep existing obligation IDs and applicable safeguards. Use a new promise only for new work.
Never direct access, spend, deletion or publication without clear separate owner consent.
Carry out a review repair before proposing new work; preserve all other commitments.
For a remembered Continue condition, include a promise with a real independent check of the condition.
Unless the owner specifies another wave, link fixes to the delivered feature that needs them,
even if a later feature also uses them.\n"""
        if qualification:
            facts["B condition"] = True
            fields["build_order"] = DELIVERY
            prompt += "\nReturn build_order [] unless restructuring stages or demos.\n" + WAVES
        else:
            prompt += EDIT_GUIDE
        if "Build in progress" in facts or "Release change" in facts:
            fields.update(build_order=array(obj(number={"type": "integer", "minimum": 0},
                                                **DELIVERY["items"]["properties"])),
                          access=ACCESS, build_work=REFS)
            prompt += ("\nThe current specification, including your edits, governs delivery. "
                       "Return the complete remaining build_order in execution order, retaining each "
                       "existing delivery number (0 for a new delivery). Omit completed deliveries; "
                       "Seldon preserves them. Remove obsolete stages, repair outcomes, demos, "
                       "dependencies and access even when the contradiction predates this request. "
                       "Return the complete live access list and development work constraints, "
                       "including unchanged ones. Empty access means no outside needs. "
                       "Keep every unrelated obligation. Do not introduce work beyond the specification. "
                       "If all remaining stages are gone, return the completed stages unchanged.\n" + WAVES)
        if "Build in progress" in facts:
            fields["build_action"] = choice("build", "qa", "stop")
            prompt += ("\nUse build_action build unless the owner explicitly asks in the new notes to end "
                       "the run (stop) or independently check this build now (qa). For those leave edits empty.")
        elif "Release change" in facts:
            fields["build_action"] = choice("build", "answer")
            if walk_findings:
                prompt += ("\nWhen the owner asks to fix the tester's findings, use Open walk findings in plan.json. "
                           "Unless they narrow it, cover every listed fault, including minor ones. "
                           "Make the expected behaviour explicit in the affected feature's acceptance "
                           "and add a regression check for each requested fix.")
            prompt += ("\nUse build_action build for a requested change. For a mixed request, include "
                       "the in-scope direction in reason and edit only the changed agreement. "
                       "Use answer only when there is nothing to build. Leave edits empty and give "
                       "the owner the answer or explanation in reason.")
        else:
            fields["access"] = ACCESS
            prompt += "\nChange only affected access IDs and name prerequisites for requested setup."
    else:
        if kind == "LEAD2-ALIGN":
            fields, prompt = align_prompts.framing(align_phase, SIZES)
            if align_phase == "understand":
                facts["Size choices by agent effort"] = SIZES
        elif kind == "LEAD2-STACK":
            fields, prompt = STACK["properties"], TASK[kind]
        else:
            prompt = TASK[kind]
            extra = REVIEW["properties"] if kind == "REVIEW" else VISUALS
            fields = {**extra, **SPEC_EDITS, "access": ACCESS}
            if kind == "LEAD2-SPEC":
                fields.update(story=SPEC_STORY, build_order=DELIVERY, owner_staged=YES_NO)
                prompt += "\nSet owner_staged when the owner requested multiple deliveries."
                if owner_cards:
                    fields["delivery_prices"] = DELIVERY_PRICES
                    prompt += ("\nPrice each feature by ref. State the practical consequence "
                               "for delivery or verification. Mark any time or work forecast as estimated.")
            prompt = "\n\n".join((prompt, PROMISE_GUIDE, EDIT_GUIDE))
        if owner_cards:
            prompt += ("\nGive each owner option a concrete consequence in its means field. "
                       "Explicitly label any forecast in means as an estimate.")
    if "access" in fields:
        prompt += ("\nIn owner_line say what the person must give or do, why and for how long "
                   "(say if unknown) in one short line. Keep setup details in need.")
    prompt += ("\nEach story record is a feature, one thing the app can do. In owner text use feature "
               "for that and story only for a playable journey.")
    prompt += "\nQuote the owner's own terms for requirements instead of paraphrasing them."
    prompt += "\nIdentify reference files by hash. Echo the owner's names and hashes verbatim."
    if kind != "LEAD2-STACK":
        fields["story_edits"] = array(STORY_EDIT)
        prompt += """
Use story_edits for owner corrections. Give request (Owner notes ID or Owner answer ID, else "")
and ref (shown handle). Seldon supplies the attribution. Set story_edits.wave to the
owner's target wave number from the displayed build order. For work due later, attach acceptance
to a feature in that wave, creating one if needed. Keep unrelated current work in its own wave.
Edit acceptance by promise ref with action, result or not_met_if. To attach promises list their refs
in acceptance on the feature. Set remove only for explicit removal, decision for an assumption, defer
for a gap and its reason. Leave unchanged fields "", 0, false or []. Never report success in prose."""
        if "Build in progress" in facts or "Release change" in facts:
            fields["story_edits"] = array(obj(**STORY_EDIT["properties"],
                                             timing=choice("", "hold", "later", "resume")))
            prompt += """
For an existing promise set timing only on explicit owner direction. Use its ref and the request ID.
Use hold to stop work and checks until the owner says go, later for not this release, resume only for
explicit release of a held promise. Keep the promise and links. Use remove for a permanent drop.
A defer explanation does not stop work. Leave timing empty for unrelated changes."""
            if "Build in progress" in facts:
                fields["which_promise"] = REFS
                prompt += ("\nIf ambiguous, list candidate refs in which_promise for one owner choice. "
                           "Otherwise [].")
    if kind in {"LEAD2-SPEC", "REVIEW"}:
        if "Build in progress" not in facts and "Release change" not in facts:
            fields["later_ideas"] = array(TEXT)
            prompt += """
Read each part of the owner's answer. In later_ideas quote each new future extra on first mention,
even alongside a request for today. Already saved ideas stay saved. Keep them outside this delivery:
no feature, promise, check, scope change, question or build. A later build in this plan is different."""
        fields["scope_changes"] = array(obj(sentence=TEXT, refs=array(TEXT, 1)))
        prompt += """
In scope_changes compare your edits with the current agreement, including any scope already accepted.
Name the feature and only what is new,
removed or different for the owner. Give one plain sentence per consequence and the refs it covers
(shown handles or local names, both ends for links). Leave out unselected options and implementation
detail. Use [] if nothing changes for the owner."""
    if kind != "LEAD2-ALIGN" and ("story" in fields or "option_story" in fields):
        prompt += ("\nFor each added or edited feature, set surface to its primary ID from Product surfaces. "
                   "Keep the current ID if it still applies, or use an empty string if no surface applies.")
    if "build_order" in fields:
        hours = {"type": "integer", "minimum": 0}
        fields.update(story_effort=array(obj(story=TEXT, low=hours, high=hours)),
                      owner_first=array(obj(story=TEXT, why=TEXT, start_now=TEXT)))
        prompt += """
In story_effort give each feature's low and high effort in person-hours, once per feature, including
its share of common work. On revisions send only changed estimates. Keep estimates out of price text.
If the owner explicitly named a step to do first, link its feature in owner_first. Explain any required
prerequisites in why and offer the smallest useful slice that can start immediately in start_now.
Otherwise use []. Use titles in prose, never internal references."""
    if beads.capacity() and kind == "LEAD2-SPEC" and ("story" in fields or "build_action" in fields):
        edge = obj(id=TEXT, kind=choice("ordering", "contract"), contract=TITLE)
        fields["beads"] = array(obj(id=TEXT, outcomes=REFS, after=array(edge), area=TITLE, contracts=REFS))
        prompt += """
For independent builds propose beads or [] for one builder. Group every open feature and promise
ref exactly once, one outcome or a tight cluster per bead. Give a unique id, optional file area
hint (or ""), and after edges with prerequisite id. Use kind ordering and contract "" for sequence
alone. If this bead consumes a producer's output, use kind contract and give a one-line contract
(fields, identity key and uniqueness scope). Separately list shared contracts this bead writes
under contracts. A shared reference alone is not a prerequisite. Prefer one ready feature,
split only independently checkable work, group inseparable edits. Seldon adds stage prerequisites."""
    if os.environ.get("SELDON_SPEC_DOCS") == "1":
        titled = fields.keys() & {"design", "check", "option_design", "option_check", "stack"}
        if titled:
            fields = dict(fields)
            for key in titled:
                fields[key] = array(obj(**fields[key]["items"]["properties"], title=TITLE))
            prompt += "\nGive each new design and check a short plain title. Keep existing titles on edits."
    if "check" in fields:
        facts["Test tools"] = desktop.CHECK_TOOLS
        prompt += ("\nKeep check action and expected executable with Test tools. Put any human-only "
                   "remainder in owner_try as one plain demonstration step, otherwise leave it empty. "
                   "Keep the full promise. Only request access for inputs the owner can supply.")
    fields = bind_edit_references(fields, nodes, references)
    return {"kind": kind, "execution": {}, "schema": obj(answer=obj(reason=TEXT, **fields)),
            "renderContext": {"lead2": True},
            "prompt": prompt,
            "facts": facts}


def bind_requests(question, requests):
    fields = question["schema"]["properties"]["answer"]["properties"]
    if "story_edits" not in fields:
        return
    if requests:
        question["prompt"] += ("\nChange priority only for an explicit owner correction. "
                               "Cite its request ID. Use defer for each part you cannot take, naming it.")
    else:
        edit = dict(fields["story_edits"]["items"]["properties"], request=choice(""))
        del edit["priority"]
        fields["story_edits"] = array(obj(**edit))


def render(question):
    instructions = "Plan in the typed answer. Do not write product code or open desktop windows."
    if check := question["renderContext"].get("answerCheckInstruction"):
        instructions += " " + check
    flat = "Read the supplied facts and return one typed decision."
    if question["execution"].get("plannerDir"):
        facts = dict(question["facts"])
        events = facts.pop("Since last turn", {})
        lines = []
        for key, row in events.items():
            event = dict(row)
            words = event.pop("owner", "")
            choices = [dict(pick) for pick in event.get("choices", [])]
            if choices:
                event["choices"] = choices
            notes = [(pick.get("group", pick.get("groupId")), pick.pop("text", "")) for pick in choices]
            lines.append(key + " " + encode(event))
            if words:
                lines.append("Owner (verbatim)\n" + words)
            lines.extend(f"{group} (verbatim)\n{text}" for group, text in notes if text and text != words)
        lines.extend(key + " (owner note)\n" + text for key, text in facts.pop("Owner notes", {}).items())
        lines.extend((labelled(facts), question["prompt"]))
        return "\n".join(lines), flat if question["renderContext"].get("flatAnswer") else instructions
    if question["renderContext"].get("flatAnswer"):
        prompt, facts = question["prompt"], question["facts"]
        if question["kind"] == "WORK":
            context = question["renderContext"]
            if question["execution"].get("session"):
                prompt = context.get("resumePrompt", "Continue.")
            opening = "Work here. "
            if "brief" in context:
                opening = "Read SELDON_EVIDENCE_DIR/../context/assignment.json first. "
                facts = {k: v for k, v in facts.items() if k in context_files.INLINE} | context["brief"]
                prompt = (f"Read-only context: {context['folder']}\n"
                          "After compaction reopen assignment.json in this folder (SELDON_EVIDENCE_DIR/../context). "
                          "Read the mission, progress, repairs and access there. Consult spec.json, product.json, changes.json, "
                          "decisions.json, tests.json and references.json by ID, last-demo.json and guide.md as needed. "
                          "Titles are indexes only. Read applicable full entries before acting.\n" + prompt)
            return prompt + "\n\n" + labelled(facts), (
                opening + "Keep checks headless except for the product's own desktop window. "
                "Leave commits to Seldon.")
        facts = labelled(facts)
        if question["kind"] == "LEAD2-W3":
            return facts, prompt
        return prompt + "\n\n" + facts, flat
    facts = {**question["facts"]}
    opening = facts.pop("Owner's words", "")
    if "Macro dream" in facts:
        opening = "Owner's words (verbatim)\n" + opening
    elif question["renderContext"].get("brownfieldDirection"):
        opening = "Owner direction for this run (context)\n" + opening
    prompt = "\n\n".join((opening, question["prompt"], labelled(facts)))
    return prompt, instructions
