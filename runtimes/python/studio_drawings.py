"""Drawing sheets of a studio design.

A saved dimension points at a face the same way a feature does ("the hole made
by bolt_hole"), so it follows the design when sizes change. Here each of those
references is turned into measured geometry for the shared drawing code.
"""
from __future__ import annotations

import json

import cadquery as cq

from bom import generate_bom
from drawing_export import export_drawings
from drawings import feature_inventory, generate_drawings
from topology import ReferenceError_, describe, select

SHOWN = ("id", "title", "componentId", "status", "widthMm", "heightMm", "scale", "primitives", "features", "dimensions", "issues")
MAX_LISTED = 1500


class Faces:
    """The flat and round faces of the shown parts, by part and by drawing feature."""

    def __init__(self, engine, items):
        self.engine, self.items = engine, {i["id"]: i for i in items}
        self.features, self.where = {}, {}
        for item in items:
            for index, face in enumerate(engine.bodies[item["body"]].faces):
                for feature in feature_inventory(face.moved(item["location"])):
                    self.features[item["id"], index] = feature
                    self.where.setdefault(feature["id"], (item["id"], index))

    def measured(self, reference):
        """The saved reference with the position it has in the design as it is now."""
        if not reference:
            return reference
        part, item = reference["part"], self.items.get(reference["part"])
        try:
            if item is None:
                raise ReferenceError_(f"The part '{part}' is not on this sheet any more.")
            found = select(self.engine.bodies[item["body"]], reference["ref"], "face", self.engine.number)
            feature = self.features.get((part, found[0])) if len(found) == 1 else None
            if feature is None or feature["kind"] != reference["kind"]:
                raise ReferenceError_("This annotation needs exactly one flat or round face. Choose it again.")
        except (ReferenceError_, ValueError) as exc:
            return {"kind": reference["kind"], "problem": str(exc)}
        return {"kind": feature["kind"], "origin": feature["origin"], "direction": feature["direction"], "featureId": feature["id"]}

    def callouts(self):
        """Thread names and depths, which a round face alone cannot tell. "|" stands for the measured diameter."""
        made = {f["id"]: f for f in self.engine.model["features"] if f["type"] == "hole"}
        found = {}
        for (part, index), feature in self.features.items():
            hole = made.get(self.engine.bodies[self.items[part]["body"]].owners[index])
            if not hole or feature["kind"] != "cylinder":
                continue
            values = hole["inputs"]
            thread = values.get("size", "custom")
            depth = values.get("depth")
            depth = None if depth in (None, "") else self.engine.number(depth, "Depth")
            drilled = abs(feature["span"][1] - feature["span"][0])
            before, after = "", ""
            if thread != "custom" and values.get("fit") == "tapped":
                before, after = f"{thread} (", ")"
            if depth and drilled <= depth + 1e-3 and not values.get("head_diameter"):
                after += f" x {round(depth, 3):g} deep"
            if before or after:
                found[feature["id"]] = before + "|" + after
        return found

    def listed(self, features):
        """What a person can choose from, each with the reference that will be saved."""
        rows, groups, seen = [], {}, set()
        for feature in features[:MAX_LISTED]:
            if feature["id"] not in self.where or feature["id"] in seen:
                continue
            seen.add(feature["id"])
            part, index = self.where[feature["id"]]
            body = self.items[part]["body"]
            rows.append({"id": feature["id"], "kind": feature["kind"], "part": part, "feature": self.engine.bodies[body].owners[index],
                         "radiusMm": feature.get("radiusMm"), "center": feature["center"],
                         "ref": describe(self.engine.bodies[body], "face", index, groups.setdefault(body, {}))})
        return rows


def part_list(engine, items, title, root):
    """The design in the form the shared drawing and parts-list code reads."""
    settings = {b["id"]: b for b in engine.model.get("bodies", [])}

    def definition(body):
        own = settings.get(body, {})
        from feature_engine import material_of
        return {"id": body, "name": own.get("name") or body, "kind": "part", "material": {"name": (material_of(own) or {}).get("name") or ""},
                "partMetadata": {k: own.get(k) or "" for k in ("partNumber", "revision", "description")}}
    return {"rootComponentId": root, "components": [{"id": root, "name": title, "kind": "assembly"}, *map(definition, engine.bodies)],
            "instances": [{"id": i["id"], "definitionId": i["body"]} for i in items]}


def draw(engine, items, sheets, output, title="Design"):
    """Returns (short result, file names)."""
    root = "assembly"
    while root in engine.bodies:
        root += "_"
    manifest = part_list(engine, items, title, root)
    accepted = {i["id"] for i in items}
    parts = generate_bom(manifest, validated_occurrences=accepted, identity={})
    shapes, known, specs = {}, {}, []
    for sheet in sheets:
        body = sheet.get("componentId")
        if body and body not in engine.bodies:
            raise ValueError(f"The drawing '{sheet['title']}' shows '{body}', which is not in the design any more. Remove that sheet.")
        target = body or root
        if target not in shapes:
            shown = [{"id": body, "body": body, "location": cq.Location()}] if body else items
            shapes[target] = engine.bodies[body].shape if body else cq.Compound.makeCompound([i["shape"] for i in items])
            known[target] = Faces(engine, shown)
        spec = {**sheet, "componentId": target}
        for section in ("dimensions", "datums", "controls"):
            spec[section] = [{**row, **{k: known[target].measured(row[k]) for k in ("reference", "secondReference") if row.get(k)}}
                             for row in sheet.get(section, [])]
        specs.append(spec)
    document = generate_drawings(shapes, {**manifest, "drawings": specs}, {}, parts,
                                 occurrence_shapes={i["id"]: i["shape"] for i in items}, validated_occurrences=accepted,
                                 callouts={k: v.callouts() for k, v in known.items()})
    files = [a["name"] for a in export_drawings(document, output)]
    rows = []
    for sheet in document["sheets"]:
        sheet["features"] = known[sheet["componentId"]].listed(sheet["features"])
        sheet["dimensions"] = [{k: d.get(k) for k in ("id", "viewId", "kind", "axis", "value", "text")} for d in sheet["dimensions"]]
        rows.append({"id": sheet["id"], "title": sheet["title"], "status": sheet["status"], "scale": sheet["scale"], "issues": sheet["issues"],
                     "dimensions": [f"{d['viewId']} {d['kind']}: {d['text']}" for d in sheet["dimensions"]]})
    shown = {"sheets": [{k: s[k] for k in SHOWN} for s in document["sheets"]]}
    (output / "drawings.json").write_text(json.dumps(shown, default=lambda v: v.tolist()), encoding="utf-8")
    return rows, ["drawings.json", *files]
