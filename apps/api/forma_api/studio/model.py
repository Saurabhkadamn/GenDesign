"""The editable design: structure rules and edit operations. No geometry here."""
import json
import re
from copy import deepcopy
from pathlib import Path

from pydantic import ValidationError

from .drawings import Sheet

CATALOG = json.loads((Path(__file__).with_name("feature_catalog.json")).read_text(encoding="utf-8"))
ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,47}")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,47}")
LISTS = ("parameters", "features", "bodies", "instances", "checks", "studies", "drawings", "calculations", "allowedOverlaps")
MAX_BYTES, MAX_FEATURES, MAX_SHEETS = 1_000_000, 400, 30
PART_WORDS = {"partNumber": 64, "revision": 16, "description": 200}
STUDY_TYPES = ("static", "modal", "buckling", "thermal")


class EditError(ValueError):
    """Shown to the person or the model that made the edit."""


def empty():
    return {"schemaVersion": 1, "units": "mm", **{name: [] for name in LISTS}}


def find(rows, key, value, what):
    for index, row in enumerate(rows):
        if row.get(key) == value:
            return index
    raise EditError(f"There is no {what} '{value}'.")


SHAPE = '{"kind":"slot","x":0,"y":0,"length":30,"width":9}'


def check_shapes(name, shapes):
    """A wrong form gets an answer that shows the right one, so nobody has to guess."""
    known = CATALOG["profiles"]
    if not isinstance(shapes, list) or not all(isinstance(s, dict) for s in shapes):
        raise EditError(f"'{name}': profiles is a list of shapes, each like {SHAPE}.")
    for shape in shapes:
        kind = shape.get("kind")
        if not isinstance(kind, str) or kind not in known:
            raise EditError(f"'{name}': every shape needs a kind, for example {SHAPE}. The kinds are: {', '.join(known)}.")
        unknown = set(shape) - set(known[kind]) - {"kind", "id"}
        if unknown:
            raise EditError(f"'{name}': a {kind} has no value '{sorted(unknown)[0]}'. It has: {', '.join(known[kind])}.")


def check(model):
    """Catch structural mistakes before any CAD time is spent."""
    if set(model) - {"schemaVersion", "units", *LISTS}:
        raise EditError("The design has unknown sections.")
    if any(not isinstance(model.get(n), list) or not all(isinstance(r, list if n == "allowedOverlaps" else dict)
           for r in model[n]) for n in LISTS):
        raise EditError("Every design section must be a list.")
    if len(json.dumps(model)) > MAX_BYTES or len(model["features"]) > MAX_FEATURES:
        raise EditError("The design is too large for one model. Split it into several designs.")
    for section, key, pattern in (("parameters", "name", NAME), ("features", "id", ID), ("bodies", "id", ID),
                                  ("instances", "id", ID), ("checks", "id", ID), ("studies", "id", ID),
                                  ("drawings", "id", ID), ("calculations", "id", ID)):
        seen = set()
        for row in model[section]:
            value = row.get(key)
            if not isinstance(value, str) or not pattern.fullmatch(value):
                raise EditError(f"'{value}' is not a usable {key}. Use letters, digits and _, starting with a letter.")
            if value in seen:
                raise EditError(f"'{value}' is used twice in {section}.")
            seen.add(value)
    earlier = {}
    for feature in model["features"]:
        spec = CATALOG["features"].get(feature.get("type"))
        name = feature["id"]
        if not spec:
            raise EditError(f"'{feature.get('type')}' is not a feature type. Use one of: {', '.join(CATALOG['features'])}.")
        inputs = feature.get("inputs")
        if not isinstance(inputs, dict):
            raise EditError(f"'{name}' needs inputs.")
        unknown = set(inputs) - set(spec["fields"])
        if unknown:
            raise EditError(f"A {feature['type']} has no input '{sorted(unknown)[0]}'. It has: {', '.join(spec['fields'])}.")
        for key, field in spec["fields"].items():
            value = inputs.get(key)
            if value is None or value == "" or value == []:
                if field.get("required"):
                    raise EditError(f"'{name}' needs a value for {key}.")
                continue
            if field["type"] == "choice" and value not in field["choices"]:
                raise EditError(f"'{name}': {key} must be one of {', '.join(field['choices'])}.")
            if field["type"] == "profiles":
                check_shapes(name, value)
            if field["type"] in ("feature", "features"):
                for item in value if isinstance(value, list) else [value]:
                    if item not in earlier:
                        raise EditError(f"'{name}' uses '{item}', which does not exist before it.")
                    if field.get("of") and earlier[item] not in field["of"]:
                        raise EditError(f"'{name}': {key} must point to a {' or '.join(field['of'])}.")
        earlier[name] = feature["type"]
    for study in model["studies"]:
        if study.get("type") not in STUDY_TYPES:
            raise EditError("A study is static, modal, buckling or thermal.")
    for row in model["checks"]:
        if not isinstance(row.get("expression"), str) or not 1 <= len(row["expression"]) <= 500:
            raise EditError(f"Check '{row['id']}' needs an expression.")
    for body in model["bodies"]:
        for key, longest in PART_WORDS.items():
            if not isinstance(body.get(key, ""), str) or len(body.get(key, "")) > longest:
                raise EditError(f"The {key} of '{body['id']}' must be text of at most {longest} characters.")
    for row in model["calculations"]:
        lines = row.get("lines")
        if not isinstance(lines, list) or not 1 <= len(lines) <= 100:
            raise EditError(f"Calculation '{row['id']}' needs between 1 and 100 lines.")
        for line in lines:
            if not isinstance(line, dict) or not NAME.fullmatch(str(line.get("name"))) or not str(line.get("expression") or "").strip() \
                    or len(str(line["expression"])) > 500:
                raise EditError(f"Every line of calculation '{row['id']}' needs a name and an expression.")
        if len({line["name"] for line in lines}) != len(lines):
            raise EditError(f"Calculation '{row['id']}' uses the same name twice.")
    if len(model["drawings"]) > MAX_SHEETS:
        raise EditError(f"A design can have {MAX_SHEETS} drawing sheets.")
    for index, row in enumerate(model["drawings"]):
        try:
            model["drawings"][index] = Sheet.model_validate(row).model_dump()
        except ValidationError as exc:
            problem = exc.errors()[0]
            where = ".".join(str(x) for x in problem["loc"])
            raise EditError(f"Drawing '{row['id']}'{f', {where}' if where else ''}: {problem['msg'].removeprefix('Value error, ')}") from None
    return model


def files_used(model):
    """Uploaded files a rebuild needs."""
    names = {f["inputs"].get("file") for f in model["features"] if f["type"] == "import"}
    names |= {p.get("file") for f in model["features"] if f["type"] == "sketch"
              for p in f["inputs"].get("profiles") or [] if isinstance(p, dict) and p.get("kind") == "dxf"}
    return {n for n in names if n}


def users_of(model, feature):
    """Later features that name this one, so a delete can say what breaks."""
    found = []
    for row in model["features"]:
        if row["id"] != feature and re.search(rf'"{re.escape(feature)}"', json.dumps(row["inputs"])):
            found.append(row["id"])
    return found


def place(rows, row, after):
    if after is None:
        rows.append(row)
    elif after == "":
        rows.insert(0, row)
    else:
        rows.insert(find(rows, "id", after, "feature") + 1, row)


SECTIONS = {"body": ("bodies", "id"), "instance": ("instances", "id"), "check": ("checks", "id"),
            "study": ("studies", "id"), "drawing": ("drawings", "id"), "calculation": ("calculations", "id"),
            "parameter": ("parameters", "name")}


def apply(model, operations):
    """Return a new model; the old one is never changed."""
    if not isinstance(operations, list) or not 1 <= len(operations) <= 200:
        raise EditError("Send between 1 and 200 edits.")
    result = {**empty(), **deepcopy(model)}
    for number, item in enumerate(operations, 1):
        try:
            _one(result, item)
        except EditError as exc:
            raise EditError(f"Edit {number}: {exc}") from None
        except KeyError as exc:
            raise EditError(f"Edit {number} has no {exc}.") from None
        except (TypeError, AttributeError):
            raise EditError(f"Edit {number} is incomplete or in the wrong form.") from None
    return check(result)


def _one(model, item):
    kind, features = item["op"], model["features"]
    if kind == "add_feature":
        row = {k: v for k, v in item["feature"].items() if k in ("id", "type", "name", "inputs", "suppressed")}
        place(features, row, item.get("after"))
    elif kind == "update_feature":
        row = features[find(features, "id", item["id"], "feature")]
        row["inputs"] = {**row["inputs"], **(item.get("inputs") or {})}
        # null puts an input back to its default
        row["inputs"] = {k: v for k, v in row["inputs"].items() if v is not None}
        row.update({k: item[k] for k in ("name", "suppressed") if k in item})
    elif kind == "remove_feature":
        index = find(features, "id", item["id"], "feature")
        users = users_of(model, item["id"])
        if users:
            raise EditError(f"'{item['id']}' is still used by {', '.join(users)}. Change or remove those first.")
        features.pop(index)
    elif kind == "move_feature":
        row = features.pop(find(features, "id", item["id"], "feature"))
        place(features, row, item.get("after"))
    elif kind.startswith("set_") and kind[4:] in SECTIONS:
        section, key = SECTIONS[kind[4:]]
        value = {k: v for k, v in item[kind[4:]].items()}
        for index, row in enumerate(model[section]):
            if row.get(key) == value[key]:
                model[section][index] = {k: v for k, v in {**row, **value}.items() if v is not None}
                break
        else:
            model[section].append({k: v for k, v in value.items() if v is not None})
    elif kind.startswith("remove_") and kind[7:] in SECTIONS:
        section, key = SECTIONS[kind[7:]]
        model[section].pop(find(model[section], key, item["id"], kind[7:]))
    elif kind == "allow_overlap":
        pair = sorted((item["a"], item["b"]))
        model["allowedOverlaps"] = [p for p in model["allowedOverlaps"] if sorted(p) != pair]
        if item.get("allowed", True):
            model["allowedOverlaps"].append(pair)
    else:
        raise EditError(f"'{kind}' is not an edit.")


def catalog_text():
    """The catalog in the fewest tokens that still name every input."""
    lines = []
    for key, spec in CATALOG["features"].items():
        inputs = []
        for name, field in spec["fields"].items():
            words = "|".join(field["choices"]) if field["type"] == "choice" else field["type"]
            if field.get("target"):
                words += f" to {field['target']}"
            default = field.get("default")
            inputs.append(f"{name}{'!' if field.get('required') else ''}: {words}"
                          + (f" = {json.dumps(default)}" if default not in (None, "") else "")
                          + (f" ({field['help']})" if field.get("help") else ""))
        lines.append(f"{key} - {spec['help']}\n  " + "; ".join(inputs))
    lines.append(f"Sketch shapes for profiles, each written like {SHAPE}. The kinds with their values, null = required: "
                 + json.dumps(CATALOG["profiles"]))
    lines.append("Materials: " + ", ".join(CATALOG["materials"]))
    return "\n".join(lines)
