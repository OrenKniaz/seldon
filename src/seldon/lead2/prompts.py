"""C1/C6/C9/C11: the product briefs and typed planning answers."""

import re

from ..questions import labelled
from ..schema import REFS, TEXT, array, choice, obj
from .contracts import OPTION_FIELDS, SPEC_EDITS, SPEC_STORY, TITLE, YES_NO
from .graph import CONTEXT, LINEAGE

SIZES = {"micro": "Minutes of agent work.", "small": "An hour or two of agent work.",
         "medium": "Days of agent work across sessions.", "big": "Weeks or months of agent work."}
QUESTION_FIELDS = dict(question=TEXT, recommended=TEXT, recommended_means=TEXT,
                       alternative=TEXT, alternative_means=TEXT)
QUESTIONS = array(obj(**QUESTION_FIELDS))
MOCKUPS = array(obj(id=TEXT, label=TEXT, means=TEXT, html=TEXT))
PICK = obj(id={"type": "string"}, reason={"type": "string"})
DELIVERY = array(obj(outcome=TEXT, stories=REFS))
ACCESS = array(obj(need=TEXT, supplier={"type": "string"}, deferred={"type": "boolean"}))
ALIGN_CHOICES = array(obj(question=TEXT, default=TEXT, recommended_means=TEXT, alternative=TEXT,
                          alternative_means=TEXT, her_words_quote={"type": "string"},
                          bet_why=TEXT, would_bet_she_picks_default=YES_NO,
                          wrong_costly_why=TEXT, wrong_costly=YES_NO))
ALIGN = obj(aligned=YES_NO, product_name=TEXT, idea_sentence=array({"type": "integer", "minimum": 1}),
            idea_headline=TITLE, owner_person=TITLE, size=choice(*SIZES), size_reason=TEXT, questions=ALIGN_CHOICES,
            **{kind: SPEC_EDITS[kind] for kind in ("person", "story", "retire", "link", "unlink")})
STACK = obj(stack=SPEC_EDITS["design"], questions=QUESTIONS)
LINKS = "\n".join(f"{kind} → {', '.join(sorted(b for a, b in LINEAGE | CONTEXT if a == kind))}"
                  for kind in sorted({a for a, _ in LINEAGE | CONTEXT}))
REVIEW = obj(findings=TEXT, unresolved_issue={"type": "string"},
             questions=array(obj(id=TEXT, recommended_id=TEXT, alternative_id=TEXT, **QUESTION_FIELDS)),
             **OPTION_FIELDS)
TASK = {
    "LEAD2-ALIGN": """Give the product a short name. Put the number of the sentence that states what the owner
wants in idea_sentence and leave idea_headline empty. If one sentence cannot express it, give idea_sentence []
and a short idea_headline using her words. Do not use the opening scene in place of the idea.
If the owner gives their name, put it in their person node and return its ref in owner_person. Otherwise use "".
Walk one real job end to end: functions, roles, hosting,
logins, backup, offline, permission, cost, and the key screen (device, language, direction, accessibility, style).
Preserve exact values, handoffs, races and recovery. For micro and small dreams, suggest the simplest stack.
Offer one skippable look question (calm, playful, pro, or an app she loves) unless her words give a vibe.
Put choices in questions even when assumed. Ask if a wrong guess matters and her words leave doubt.
Give a one-line why before each yes/no. Quote her exact words when they settle that default, else use "".
Bakery list: ask who may cancel paid orders. Assume the order she explicitly named for today's pickups.
Size by builder effort; a shared bakery queue with retries, restart and CSV is small. Honor her chosen size.
Link brief/replies and people to short story refs, e.g. {"source":"brief","targets":["save"]}.""",
    "LEAD2-STACK": """For medium and larger dreams, recommend a stack with one plain reason per choice.
Offer alternatives only when the answer changes the build. Incorporate the latest reply.""",
    "LEAD2-SPEC": """Use the fewest stories covering the owner's words; keep connected jobs and recovery together.
Give a core_job why then boolean for each story. Saving bakery orders is core; icons are nice, search is should.
For core use nice_why "" and nice false. Give a named delivery with story refs. Split only independently useful
outcomes, and include every story exactly once, e.g. {"outcome":"Run the bakery order list","stories":["save"]}.
For a visual product, return three phone-first HTML mocks with inline CSS and real sample data: A clean & simple,
B refined (type, meaningful colours, empty states and confirmations), C bold (moving CSS, illustration, playful copy).
In each HTML mock, name one CSS treatment per meaningful action result or saved state. Show opposing outcomes
together on a populated screen and use the same treatment wherever that state appears.
Keep each core action or waiting item called out by the design visible in the first populated 390px-wide
viewport. Show representative records and readable local dates and times in the mock.
In means, say what each adds and C's extra build time. Redraw all three after a mix or a missing screen.
Give mockups [] for a product without a screen, or when asked to choose: return a shown id and why in pick.
Only the owner's reply approves a look.""",
    "REVIEW": """Fix behavior and proof gaps. Agree executable local checks before Build, with fixtures and results.
Resolve access before B. Use access for each field check that needs real people, devices or venues. Give the
exact check in need and who or what can supply it in supplier. If the owner can do an unavailable check after
delivery, mark it deferred so B can show the field ID they are agreeing to. Raise a material choice if waiting
would change the scope. Include needs raised by the owner even when local fixtures cover the main story.
Give unresolved_issue only for an issue still blocking the build, else "". Ask only a material choice.
For id "pickup" with recommended_id "counter" or alternative_id "locker", use those IDs in option_id.
New refs belong to their option. Keep access [] unless changed.""",
}

def idea_sentences(words):
    body = re.sub(r"^#[^\n]*\n+", "", words.strip())
    return [part for part in re.split(r"(?<=[.!?])\s+|\n\s*\n", body) if part.strip()]


EDIT_GUIDE = f"""Edit exact refs. Give additions new refs. Brief and replies are dream; locked choices are design:
{LINKS}
Keep every agreed behavior through edits, including side jobs and recovery. If you recommend dropping or
narrowing one, keep it in the plan and ask a specific review question with keep and change options. Attach the
change only to its option. General plan approval is not a choice to remove a particular behavior.
Retire once and leave old links alone. To copy a shown promise's proof links to a declared replacement,
use replaces: {{"source":"v1","targets":["new-save"]}}. Otherwise use []."""
PROMISE_GUIDE = """Give each promise an action, result and failure condition. Link it to design and observable
checks executable with disposable data. Cover every role, real restart and switching accounts for pending actions.
For every multi-user story, plan simultaneous actions on the same data and verify other open sessions see changes
without Refresh. Name deliberate exceptions as release-note limits. Fit 44px targets and results at 390 × 844.
Give access needs and suppliers ("" means unavailable), or [] to keep them. Defer only by agreement."""

def question(kind, words, current, *, qualification=None, **facts):
    if qualification:
        fields = dict(amendments=array(obj(ref=TEXT, result=TEXT, not_met_if=TEXT)),
                      assumptions=array(obj(ref=TEXT, decision=TEXT)), retire=REFS, owner_answer=TITLE)
        prompt = ("Use shown refs for promises and assumptions changed by the B condition. Put the change "
                  "in their result and failure condition or revised decision. For an explicit removal, give its "
                  "ref in retire and cite the Owner answer ID. Keep unrelated clauses verbatim.")
        facts = {"B condition": qualification, "Owner answer ID": facts.get("Owner answer ID")}
    elif "Owner answer ID" in facts:
        fields = {**SPEC_EDITS, "owner_answer": TITLE}
        prompt = ("Apply only the owner's reply and cite its ID in owner_answer for any explicit removal. Preserve recorded choices "
                  "and unrelated nodes and links.\n\n" + EDIT_GUIDE)
    else:
        prompt = TASK[kind]
        if kind == "LEAD2-STACK":
            fields = STACK["properties"]
        elif kind == "LEAD2-ALIGN":
            fields = ALIGN["properties"]
            facts["Size choices by agent effort"] = SIZES
            facts["Numbered sentences from the brief"] = dict(enumerate(idea_sentences(words), 1))
        else:
            extra = REVIEW["properties"] if kind == "REVIEW" else {"mockups": MOCKUPS, **({"pick": PICK} if "She asked you to choose the look" in facts else {})}
            fields = {**extra, **SPEC_EDITS, "access": ACCESS}
            if kind == "LEAD2-SPEC":
                fields.update(story=SPEC_STORY, build_order=DELIVERY)
            prompt = "\n\n".join((prompt, PROMISE_GUIDE, EDIT_GUIDE))
    return {"kind": kind, "execution": {}, "schema": obj(answer=obj(reason=TEXT, **fields)),
            "renderContext": {"lead2": True},
            "prompt": prompt,
            "facts": {"Owner's words": words, "Current proposal": current, **facts}}

def render(question):
    if question["renderContext"].get("flatAnswer"):
        prompt, facts = question["prompt"], labelled(question["facts"])
        if question["kind"] == "WORK":
            from ..desktop import WRITE_RULE
            rule = "" if question["execution"].get("session") else WRITE_RULE
            return "\n\n".join(filter(None, (prompt, facts, rule))), (
                "Work here. Keep checks headless and generated files out of Git. Do not commit.")
        if question["kind"] == "LEAD2-WALK":
            return prompt + "\n\n" + facts, (
                "Walk the real product headlessly and return the typed verdict. "
                "Use the disposable checkout. Never modify product source, open a visible window or commit.")
        return prompt + "\n\n" + facts, "Read the supplied facts and return one typed decision."
    facts = {**question["facts"]}
    prompt = "\n\n".join((facts.pop("Owner's words"), question["prompt"], labelled(facts)))
    return prompt, ("Plan in the typed answer. Do not write product code or open desktop windows."
                    " To check a draft saved here, run python -m seldon.frontdoor check-answer <file>.")
