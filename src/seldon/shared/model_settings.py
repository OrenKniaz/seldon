"""C1/C19/C29: owner choices for the next calls of each role."""

import json
from dataclasses import replace

from . import card_run, copilot, provider_catalog
from .decisions import Waiting

GATE = "Model setup"
SETTING = "providerRoles"
ROLES = {"planner": ("planner", "reviewer", "decider"), "builder": ("build",), "checker": ("judge", "demo")}
FIELDS = ("provider", "model", "effort")
FUSION = ("fusion", "fusion:efficiency", "fusion:balance", "fusion:intelligence")
CHECKER_GUIDANCE = "The checker walks the built app and reports findings with evidence."


def effective(store, setup):
    labels = setup.get("providers", {})
    rows = store.records("provider_setup")
    if not rows:
        return labels
    value = dict(labels)
    for family, choice in rows[-1][2]["choices"].items():
        for role in ROLES[family]:
            prior = value[role]
            match = value["planner"] if role == "reviewer" else None
            independent = ("fresh cross-provider call" if match and match["provider"] != choice["provider"] else
                           "fresh same-provider call" if match else "same-provider")
            value[role] = {**prior, **choice, "independence": independent,
                           "version": rows[-1][2].get("versions", {}).get(choice["provider"])}
    return value


def _valid(choice, catalog):
    provider = catalog.get(choice.get("provider"), {})
    model = choice.get("model", "")
    fusion = choice.get("provider") == "copilot" and model in FUSION
    return (provider.get("installed") and provider.get("signedIn")
            and (fusion or choice.get("effort") in provider["models"].get(model, ())))


def _choices(store):
    setup = store.read(store.cursor().kickoff)["setup"]
    labels = effective(store, setup)
    return {family: {key: labels[roles[0]][key] for key in FIELDS} for family, roles in ROLES.items()}


def family_for(operation):
    from .providers import role_for
    role = role_for(operation, {})
    return next(key for key, members in ROLES.items() if role in members)


def routes(attempts, metrics):
    """Last reported model by owner role, paired with the request made at the time."""
    result = {}
    for ref, _, row in attempts:
        if model := metrics.get(ref, {}).get("routedModel"):
            requested = row["provider"].get("model")
            route = f"{requested} → {model}" if requested and requested != model else model
            result[family_for(row["operation"])] = f"{ref} · {route}"
    return result


def summary(setup):
    lines = []
    for role, row in setup["recommended"].items():
        effort = ("automatic routing" if row["provider"] == "copilot" and copilot.fusion(row["model"])
                  else row["effort"])
        lines.append(f"{role.title()} · {row['provider']} · {row['model']} · {effort}")
        if route := setup["routes"].get(role):
            lines.append(f"Last reported · {route}")
    return lines


def view(store, catalog=None):
    if catalog is None:
        from .providers import setup_facts

        catalog = provider_catalog.discover(setup_facts())
    installed = [name for name, row in catalog.items() if row["installed"]]
    catalog = {name: catalog[name] for name in installed if catalog[name]["signedIn"]}
    choices = _choices(store)
    fallback = next(((provider, model, efforts) for provider, row in catalog.items()
                     for model, efforts in row["models"].items() if efforts), None)
    defaults = {}
    saved = json.loads(card_run.setting(SETTING) or "{}")
    for family, choice in choices.items():
        if not _valid(choice, catalog) and fallback:
            provider, model, efforts = fallback
            choice = dict(provider=provider, model=model, effort="medium" if "medium" in efforts else efforts[0])
        if _valid(choice, catalog):
            defaults[family] = choice
    previous = saved if set(saved) == ROLES.keys() and all(_valid(c, catalog) for c in saved.values()) else {}
    metrics = {row["attempt"]: row for _, _, row in store.records("lead2_call_metric")}
    sign_in = ""
    if not catalog:
        commands = " or ".join(provider_catalog.LOGIN[name] for name in installed or provider_catalog.NAMES)
        first = "" if installed else "Install Codex, Claude Code or GitHub Copilot first. "
        sign_in = f"{first}Sign in to start planning. In a terminal, run {commands}, then check again."
    return dict(choices=defaults, recommended=defaults, catalog=catalog, previous=previous,
                routes=routes(store.records("attempt"), metrics), fusion=FUSION, signIn=sign_in,
                selected=defaults if store.records("provider_setup") else previous or defaults)


def start(store, catalog):
    setup = view(store, catalog)
    if setup["signIn"]:
        offer(store, setup)
        return False
    change(store, setup["recommended"], setup, automatic=True)
    return True


def announcement(store):
    choices = _choices(store)
    models = dict.fromkeys(f"{c['provider']} {c['model']}" for c in choices.values())
    return "Using " + ", ".join(models) + ". Say “change models” to switch."


def offer(store, setup, *, revision=0, reason="", waiting=False):
    from seldon.lead2.common import chat

    if message := setup["signIn"]:
        retry = chat.options(("retry", "Check again", "Use the recommended setup once you’re signed in."))
        chat.request(store, GATE, revision, [chat.group(chat.ROUND, message, retry)],
                     proposal="", summary=message, details={"modelSetup": setup})
        return
    choices = [("recommended", "Use recommended", "Use the displayed provider, model and effort for each role.")]
    if waiting:
        choices.append(("wait", "Wait for reset", "Pause with the current provider setup."))
    elif setup["previous"]:
        choices.append(("previous", "Same as last time", "Reuse your saved provider choices."))
    defaults = summary(setup)
    chat.request(store, GATE, revision, [chat.group(chat.ROUND, "Which models should Seldon use?",
                 chat.options(*choices))], proposal="\n".join(defaults + [CHECKER_GUIDANCE]),
                 summary=reason,
                 details={"modelSetup": setup})


def suggest_quota(store):
    from seldon.lead2.store import SpecStore

    cursor = store.cursor()
    kickoff = store.read(cursor.kickoff)["setup"]
    if cursor.decision or not store.records("provider_setup"):
        return
    attempts = store.records("attempt")
    if not attempts:
        return
    family = family_for(attempts[-1][2]["operation"])
    offer(store, view(store, kickoff.get("providerCatalog")), revision=SpecStore(store).snapshot().revision,
          reason=f"The {family} reached its usage limit. Choose an available provider or wait for reset.",
          waiting=True)


def change(store, updates, current, *, request=None, automatic=False):
    if not isinstance(updates, dict) or not updates or updates.keys() - ROLES.keys():
        raise ValueError("Supply planner, builder or checker choices.")
    choices = {**_choices(store), **updates}
    for role, choice in choices.items():
        if not isinstance(choice, dict) or choice.keys() != set(FIELDS) or not all(
                isinstance(value, str) for value in choice.values()) or not _valid(choice, current["catalog"]):
            raise ValueError(f"Choose an available provider, model and effort for {role}.")
    versions = {name: row["version"] for name, row in current["catalog"].items()}
    store.record("provider_setup", {"choices": choices, "request": request, "versions": versions})
    if not automatic:
        card_run.setting(SETTING, json.dumps(choices))
    return choices


def accept(store, user):
    from seldon.lead2.common import chat

    cursor = store.cursor()
    item = store.read(cursor.decision)
    reply, words, choices = chat.read_reply(store, user, cursor.decision, item)
    option = next(row for row in choices if row["group"] == chat.ROUND)
    setup = item["ask"]["modelSetup"]
    action = option["optionId"]
    if action == "wait":
        with store.transaction():
            store.record("user_words", {**reply, "words": words, "origin": item["origin"]})
            store.cursor(replace(cursor, decision=None))
            chat.set_paused(store, True)
        raise Waiting()
    try:
        kickoff = store.read(cursor.kickoff)["setup"]
        current = view(store, kickoff.get("providerCatalog"))
        if current["signIn"]:
            raise ValueError(current["signIn"])
        if action == "retry":
            updates = current["recommended"]
        else:
            updates = setup[action] if action in {"recommended", "previous"} else json.loads(words)
        if set(updates) != ROLES.keys():
            raise ValueError("Confirm choices for all three roles.")
        with store.transaction():
            change(store, updates, current, request=cursor.decision, automatic=action == "retry")
            store.record("user_words", {**reply, "words": words, "origin": item["origin"]})
            store.cursor(replace(cursor, decision=None, failure=""))
    except (TypeError, ValueError) as error:
        message = str(error)
        if isinstance(error, json.JSONDecodeError):
            levels = dict.fromkeys(level for provider in setup["catalog"].values() if provider["signedIn"]
                                   for efforts in provider["models"].values() for level in efforts)
            message = "Which effort should each role use? Choose from the levels shown for its model"
            message += f" ({', '.join(levels)})." if levels else "."
        with store.transaction():
            store.record("user_words", {**reply, "words": words, "origin": item["origin"],
                                        "rejected": True, "reason": message})
            store.cursor(replace(cursor, failure=message))
        raise Waiting() from error
