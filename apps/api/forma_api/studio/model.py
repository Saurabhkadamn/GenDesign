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
SHAPE_ID = re.compile(r"[A-Za-z0-9_-]{1,48}")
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
        if shape.get("id") is not None and not (isinstance(shape["id"], str) and SHAPE_ID.fullmatch(shape["id"])):
            raise EditError(f"'{name}': the id of a shape is text with letters, digits, _ and -.")
    ids = [shape["id"] for shape in shapes if shape.get("id") is not None]
    if len(set(ids)) != len(ids):
        raise EditError(f"'{name}': two shapes have the same id.")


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
        # A face id starts with the feature that made the face ("hole1/2.wall") and names its copies ("@pattern1.3").
        if row["id"] != feature and re.search(rf'["@]{re.escape(feature)}["/.@]', json.dumps(row["inputs"])):
            found.append(row["id"])
    return found


def _same(value):
    return json.dumps({k: v for k, v in value.items() if k != "id"} if isinstance(value, dict) else value, sort_keys=True)


def renumber(old, ids, following, new):
    """Permanent numbers for a changed list: (numbers of the new list, the next free number).

    An item that did not change keeps its number wherever it moves to. Changed items keep theirs only when each
    gap between unchanged items holds as many new items as old ones. Anything else is a new item, because a
    guess could silently point a saved face at another hole. Numbers are never used again.
    """
    before, after = [_same(v) for v in old], [_same(v) for v in new]
    result, partner, free = [None] * len(new), {}, {}
    for index, text in enumerate(before):
        free.setdefault(text, []).append(index)
    for index, text in enumerate(after):
        if free.get(text):
            partner[index] = free[text].pop(0)
            result[index] = ids[partner[index]]
    used = set(partner.values())

    def gaps(count, taken, name):
        """Untouched items collected under the unchanged item in front of them."""
        rows, front = {}, None
        for i in range(count):
            if i in taken:
                front = name(i)
            else:
                rows.setdefault(front, []).append(i)
        return rows
    left, right = gaps(len(old), used, lambda i: i), gaps(len(new), partner, lambda i: partner[i])
    if {k: len(v) for k, v in left.items()} == {k: len(v) for k, v in right.items()}:
        for front, rows in right.items():
            for index, source in zip(rows, left[front]):
                result[index] = ids[source]
    for index, number in enumerate(result):
        if number is None:
            result[index] = following
            following += 1
    return result, following


def _numbers(old, keys, path, new):
    """keys: what the design remembers for this feature."""
    old = old if isinstance(old, list) else []
    known = (keys or {}).get(path) or {}
    ids = known.get("ids")
    if not isinstance(ids, list) or len(ids) != len(old):
        ids = list(range(1, len(old) + 1))  # a design from before the numbers were kept
    following = max([known.get("next") or 1, *(i + 1 for i in ids)])
    ids, following = renumber(old, ids, following, new)
    return {"ids": ids, "next": following}


def number_lists(model, previous):
    """Give holes, corners and sketch shapes a number that survives edits, so faces made from them stay the same faces."""
    earlier = {row.get("id"): row for row in previous.get("features", [])}
    for row in model["features"]:
        inputs, spec = row.get("inputs"), CATALOG["features"].get(row.get("type"))
        if not spec or not isinstance(inputs, dict):
            continue  # check() explains it
        last = earlier.get(row["id"], {})
        same = last.get("type") == row["type"]
        before, kept = (last.get("inputs") or {}) if same else {}, (last.get("keys") or {}) if same else {}
        keys = {}
        for name, field in spec["fields"].items():
            value = inputs.get(name)
            if not isinstance(value, list):
                continue
            if field["type"] in ("points2", "points3", "segments"):
                keys[name] = _numbers(before.get(name), kept, name, value)
            elif field["type"] == "profiles" and all(isinstance(shape, dict) for shape in value):
                old = [s for s in before.get(name) or [] if isinstance(s, dict)]
                inputs[name], keys[name] = _name_shapes(old, kept.get(name) or {}, value)
                table = {s.get("id") or str(i): s for i, s in enumerate(old, 1)}
                for shape in inputs[name]:
                    for part in ("points", "segments"):
                        if isinstance(shape.get(part), list):
                            path, source = f"{name}/{shape['id']}/{part}", table.get(shape["id"], {})
                            keys[path] = _numbers(source.get(part), kept if source.get("kind") == shape.get("kind") else {}, path, shape[part])
        row.pop("keys", None)
        if keys:
            row["keys"] = keys


def _name_shapes(old, kept, new):
    """Every sketch shape gets an id. A shape sent again without its id is recognised."""
    given = {s["id"] for s in new if s.get("id") is not None}
    known = [(s.get("id") or str(i), s) for i, s in enumerate(old, 1)]
    following = max([kept.get("next") or 1, *(int(i) + 1 for i in [*(k for k, _ in known), *map(str, given)] if i.isdecimal())])
    rest_old = [(i, s) for i, s in known if i not in given]
    rest_new = [n for n, s in enumerate(new) if s.get("id") is None]
    ids, after = renumber([s for _, s in rest_old], list(range(len(rest_old))), len(rest_old), [new[n] for n in rest_new])
    shapes = list(new)
    for n, number in zip(rest_new, ids):
        same = number < len(rest_old) and rest_old[number][1].get("kind") == new[n].get("kind")
        if same:
            word = rest_old[number][0]
        else:
            word, following = str(following), following + 1
        shapes[n] = {**new[n], "id": word}
    return shapes, {"next": following}


def for_reading(model):
    """The design as the AI sees it, without the numbers the application keeps for itself."""
    return {**model, "features": [{k: v for k, v in row.items() if k != "keys"} for row in model["features"]]}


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
    number_lists(result, model)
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
