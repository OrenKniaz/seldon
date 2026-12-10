"""C1/C6/C9/C11: the product briefs and typed planning answers."""

import re

from seldon.shared.questions import labelled
from seldon.shared.schema import REFS, TEXT, array, choice, obj
from seldon.lead2.common.repeated_work import RETURN_FIELDS
from seldon.lead2.store.contracts import OPTION_FIELDS, SPEC_EDITS, SPEC_STORY, TITLE, YES_NO, bind_edit_references
from seldon.lead2.store.graph import CONTEXT, LINEAGE
from .dream_map import MAP
from .prices import DELIVERY_PRICES

SIZES = {"micro": "Minutes of agent work.", "small": "An hour or two of agent work.",
         "medium": "Days of agent work across sessions.", "big": "Weeks or months of agent work."}
QUESTION_FIELDS = dict(question=TEXT, recommended=TEXT, recommended_means=TEXT,
                       alternative=TEXT, alternative_means=TEXT)
QUESTIONS = array(obj(**QUESTION_FIELDS))
MOCKUPS = array(obj(id=TEXT, label=TEXT, means=TEXT, css=TEXT))
PICK = obj(id={"type": "string"}, reason={"type": "string"})
DELIVERY = array(obj(outcome=TEXT, stories=REFS))
ACCESS = array(obj(id=TITLE, need=TEXT, supplier=TITLE, stand_in=TITLE, deferred=YES_NO))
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
REVIEW = obj(**RETURN_FIELDS, findings=TEXT, unresolved_issue=TITLE, finding_id=TITLE, same_as_previous=YES_NO,
             verified=REFS,
             questions=array(obj(id=TEXT, recommended_id=TEXT, alternative_id=TEXT, **QUESTION_FIELDS)),
             **OPTION_FIELDS)
TASK = {
    "LEAD2-ALIGN": """Give the product a short name. Put the number of the sentence that states what the owner
wants in idea_sentence and leave idea_headline empty. If one sentence cannot express it, give idea_sentence []
and a short idea_headline using her words. Do not use the opening scene in place of the idea.
If the owner gives their name, put it in their person node and return its ref in owner_person. Otherwise use "".
Walk one real job end to end: functions, roles, hosting,
logins, backup, offline, permission, cost, and the key screen (device, language, direction, accessibility, style).
Separate the locally deliverable job from the real setup. For hosting, a domain or HTTPS, third-party
accounts, off-machine backups, or devices not available here, recommend the closest runnable local
stand-in and a field check after delivery. Where this is a material choice, include an option to set up
the real infrastructure now, naming what the owner would need to supply. A desire for eventual hosted
access does not itself mean the owner has a provider or wants setup now.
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
For a visual product, write one populated phone-first HTML fragment in mock_content with real sample data.
Return three mockups with plain CSS for that same markup: clean and simple, refined, and bold.
Use the same named state classes in each treatment. Show opposing outcomes
together on a populated screen and use the same treatment wherever that state appears.
Keep each core action or waiting item called out by the design visible in the first populated 390px-wide
viewport. Show representative records and readable local dates and times in the mock.
In means, say what each adds and C's extra build time. Redraw all three after a mix or a missing screen.
Leave mockups [] and mock_content "" for a product without a screen, or when asked to choose:
return a shown id and why in pick.
Only the owner's reply approves a look.""",
    "REVIEW": """Fix behavior and proof gaps. Agree executable local checks before Build, with fixtures and results.
Keep agreed field checks out of local proof and build blockers. If a finding concerns an existing field
check, use its field ID. For a new blocking finding, use a stable short finding_id, reusing shown IDs.
Answer same_as_previous yes (true) if it is the same unresolved condition as the previous finding, even
if the wording or proposed fix differs. Give unresolved_issue and finding_id "" when no blocker remains.
For a repeated finding, offer a concrete material owner choice if the owner's input would resolve it.
Use the finding ID as the question ID for an owner choice about that finding.
For id "pickup" with recommended_id "counter" or alternative_id "locker", use those IDs in option_id.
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
PROMISE_GUIDE = """Give each promise an action, result and failure condition. Link it to design and observable
checks executable with disposable data. Cover every role, process restart and switching accounts for pending actions.
For every multi-user story, plan simultaneous actions on the same data and verify other open sessions see changes
without Refresh. Name deliberate exceptions as release-note limits. Fit 44px targets and results at 390 × 844.
For each unavailable external dependency (hosting, domain/HTTPS, third-party accounts, off-machine
backup, devices, venues), give access with a stable field ID (e.g. field-hosted-sign-in), exact real-world
check in need, prerequisite or setup in supplier, and the closest executable local stand_in.
Actual machine reboot, VM setup and host network isolation belong to the owner field check.
Use normal process restart and simulated interruption for the corresponding local stand-in. Reuse its ID
in later edits. Mark deferred for B approval unless the owner explicitly elects setup now. Keep local
promises, failure conditions, build order and walkthrough scoped to the local stand-in. E.g. test four
real local logins and recovery with disposable data. Put managed authentication, public HTTPS and the
off-machine restore in their field checks with the actual setup required. Do not count a local check as
hosted proof. For setup now, surface any missing prerequisite as a concrete owner choice before B.
Report changed access rows only, or [] to keep them."""

def question(kind, words, current, *, nodes, references, qualification=None, owner_cards=False, **facts):
    if qualification:
        fields = dict(amendments=array(obj(ref=TEXT, result=TEXT, not_met_if=TEXT)),
                      assumptions=array(obj(ref=TEXT, decision=TEXT)), retire=REFS, owner_answer=TITLE,
                      access=ACCESS)
        prompt = ("Use shown refs for promises and assumptions changed by the B condition. Put the change "
                  "in their result and failure condition or revised decision. For an explicit removal, give its "
                  "ref in retire and cite the Owner answer ID. Keep unrelated clauses verbatim. "
                  "If the reply changes field access, update only those shown access IDs, naming "
                  "the prerequisites of any setup the owner elects now.")
        facts = {"B condition": qualification, "Owner answer ID": facts.get("Owner answer ID"),
                 "Proposed access needs": facts.get("Proposed access needs")}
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
        prompt = TASK[kind]
        if kind == "LEAD2-STACK":
            fields = STACK["properties"]
        elif kind == "LEAD2-ALIGN":
            fields = ALIGN["properties"]
            if owner_cards:
                fields = {**fields, "map": MAP}
                prompt += ("\nMap the whole dream by role and the ordered moments setup, normal, failure and "
                           "growth. Use stable IDs from the prior map for the same people, tiles and gaps. "
                           "Link tiles for real handoffs and shared data. Put missing or uncertain steps in gaps, "
                           "with a recommended option first and each option's price. Put deliberate exclusions "
                           "on the outOfScope shelf. Keep each tile short and each concept in one place.")
            facts["Size choices by agent effort"] = SIZES
            facts["Numbered sentences from the brief"] = dict(enumerate(idea_sentences(words), 1))
        else:
            extra = REVIEW["properties"] if kind == "REVIEW" else {
                "mock_content": TITLE, "mockups": MOCKUPS,
                **({"pick": PICK} if "She asked you to choose the look" in facts else {}),
            }
            fields = {**extra, **SPEC_EDITS, "access": ACCESS}
            if kind == "LEAD2-SPEC":
                fields.update(story=SPEC_STORY, build_order=DELIVERY)
                if owner_cards:
                    fields["delivery_prices"] = DELIVERY_PRICES
                    prompt += ("\nAttach a delivery price to each story by ref. State the practical consequence "
                               "for delivery or verification. Mark any time or work forecast as estimated.")
            prompt = "\n\n".join((prompt, PROMISE_GUIDE, EDIT_GUIDE))
        if owner_cards:
            prompt += ("\nGive each owner option a concrete consequence in its means field. "
                       "Explicitly label any forecast in means as an estimate.")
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
                                      if key in ("Owner's direction", "Finish the remaining work")})
            rule = "" if resumed else WRITE_RULE
            return "\n\n".join(filter(None, (prompt, facts, rule))), (
                "Work here. Keep checks headless and generated files out of Git. Do not commit.")
        if question["kind"] in {"LEAD2-LEAN-CHECK", "LEAD2-HUNT"}:
            if question["kind"] != "LEAD2-HUNT":
                return prompt + "\n\n" + facts, (
                    "You are the independent checker. Use the disposable checkout. "
                    "Save tests and fixtures under checks/walk. Leave product files and Git history alone.")
            return prompt + "\n\n" + facts, (
                "Walk the real product headlessly and return the typed verdict. "
                "Use the disposable checkout. Never modify product source, open a visible window or commit.")
        return prompt + "\n\n" + facts, "Read the supplied facts and return one typed decision."
    facts = {**question["facts"]}
    prompt = "\n\n".join((facts.pop("Owner's words"), question["prompt"], labelled(facts)))
    return prompt, ("Plan in the typed answer. Do not write product code or open desktop windows."
                    " To check a draft saved here, run python -m seldon.shared.frontdoor check-answer <file>.")
