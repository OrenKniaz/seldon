"""C4/I3/I10; R6/R12: strict product-neutral answers, with requirement-local verdicts."""


def obj(**fields):
    return {"type": "object", "properties": fields, "required": list(fields),
            "additionalProperties": False}


def array(item, minimum=0):
    return {"type": "array", "items": item, "minItems": minimum}


def choice(*values):
    return {"type": "string", "enum": list(values)}


TEXT = {"type": "string", "minLength": 1}
REFS = array(TEXT)
OPTION = obj(label=TEXT, means=TEXT)
ASK = obj(question=TEXT, options=array(OPTION, 2))
VISION = obj(size=choice("tiny", "small", "medium", "large"), understanding=TEXT,
             users=array(TEXT, 1), scopeIn=array(TEXT, 1), scopeOut=REFS, improvements=REFS,
             quality=array(obj(criterion=TEXT, verification=TEXT), 1), alternatives=array(OPTION, 1))
GROWN_VISION = obj(size=VISION["properties"]["size"], sizeWhy=TEXT, understanding=TEXT,
    users=array(TEXT, 1), stories=array(obj(handle=TEXT, feature=TEXT, story=TEXT, outcome=TEXT,
        constraints=REFS, sources=REFS), 1),
    constraints=array(obj(handle=TEXT, value=TEXT, meaning=TEXT, source=TEXT)),
    quality=array(obj(handle=TEXT, criterion=TEXT, verification=TEXT, constraints=REFS, sources=REFS), 1),
    scopeOut=array(obj(outcome=TEXT, sources=REFS)))
ALIGN_ROUND = obj(vision=GROWN_VISION, changed=TEXT,
                  questions=array(obj(affects=TEXT, question=TEXT, options=array(OPTION, 2))),
                  recommendation=choice("revise", "done"), why=TEXT)


def declared_fields(value, contract):
    """Project a planner draft onto its schema without inventing missing values."""
    for branch in contract.get("anyOf", ()):
        candidate = declared_fields(value, branch)
        if not validation_errors(candidate, branch):
            return candidate
    if isinstance(value, dict) and "properties" in contract:
        return {key: declared_fields(value[key], field)
                for key, field in contract["properties"].items() if key in value}
    if isinstance(value, list) and "items" in contract:
        return [declared_fields(row, contract["items"]) for row in value]
    return value


def validate(value, contract, path="answer"):
    errors = validation_errors(value, contract, path)
    if errors:
        raise ValueError("\n".join(errors))


def validation_errors(value, contract, path="answer"):
    if "anyOf" in contract:
        branches = [validation_errors(value, child, path) for child in contract["anyOf"]]
        return [] if [] in branches else min(branches, key=len)
    kind = contract["type"]
    expected = {"object": dict, "array": list, "string": str, "boolean": bool,
                "integer": int, "null": type(None)}[kind]
    if type(value) is not expected:
        return [f"{path}: expected {kind}"]
    errors = []
    if "enum" in contract and value not in contract["enum"]:
        errors.append(f"{path}: expected one of {contract['enum']}")
    if kind == "object":
        fields = contract["properties"]
        errors += [f"{path}.{key}: required field missing"
                   for key in set(contract.get("required", fields)) - value.keys()]
        errors += [f"{path}.{key}: unexpected field" for key in value.keys() - fields.keys()]
        for key in fields.keys() & value.keys():
            errors += validation_errors(value[key], fields[key], f"{path}.{key}")
    elif kind == "array":
        if len(value) < contract.get("minItems", 0):
            errors.append(f"{path}: too few items")
        if "maxItems" in contract and len(value) > contract["maxItems"]:
            errors.append(f"{path}: too many items")
        for index, child in enumerate(value):
            errors += validation_errors(child, contract["items"], f"{path}[{index}]")
    elif kind == "string":
        if len(value) < contract.get("minLength", 0):
            errors.append(f"{path}: invalid text length")
    elif kind == "integer" and value < contract.get("minimum", value):
        errors.append(f"{path}: out of range")
    return errors
