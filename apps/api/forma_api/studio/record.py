"""Draft of design record version 2: what parts are, how they are connected, and in which order they are made.

The application does not use this yet. ``docs/decisions/ai-native-system.md`` explains it, and
``tests/test_record.py`` holds the eight hard cases it must carry before the format is frozen.
There is no geometry here. ``plan`` gives the order of work, ``open_points`` what nobody has confirmed.
"""
from graphlib import CycleError, TopologicalSorter
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .model import CATALOG, EditError

Id = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,47}$")]
Text = Annotated[str, Field(min_length=1, max_length=2000)]
Value = float | Annotated[str, Field(min_length=1, max_length=500)]  # a number, or a formula with parameters
Point = Annotated[list[Value], Field(min_length=3, max_length=3)]
Freedom = Literal["axial", "radial", "tilt", "turn"]  # seen along the axis of the connection
KINDS = ("bolted", "stud", "rivet", "dowel", "press_fit", "bearing_arrangement", "plain_bearing", "key", "spline",
         "retaining_ring", "shaft_seal", "o_ring", "gasket", "gear_mesh", "worm_mesh", "rack", "lead_screw", "linear_guide",
         "belt", "chain", "coupling", "spring_seat", "weld", "solder", "glue", "snap", "clamp", "pipe_flange", "hinge",
         "slide", "ball_joint", "contact", "custom")
JOINING = {"bolted", "stud", "rivet", "press_fit", "weld", "solder", "glue", "clamp"}  # afterwards the parts are one piece to work on


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Given(Strict):
    """A number that matters is never typed without saying where it comes from."""
    source: str | None = Field(None, alias="from", pattern=r"^(requirement|loadcase|material|result)\.[A-Za-z0-9_.-]{1,120}$")
    assumed: Value | None = None
    why: Text | None = None

    @model_validator(mode="after")
    def one(self):
        if (self.source is None) == (self.assumed is None):
            raise ValueError("say where the value comes from, or give an assumed value")
        if self.assumed is not None and not self.why:
            raise ValueError("an assumed value needs a reason")
        return self


class FaceRef(Strict):
    face: Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,47}/.{1,100}$")]


Place = Id | FaceRef  # something in the skeleton, or a face that is already there


class Requirement(Strict):
    id: Id
    revision: int = 1
    words: Text
    source: Text
    limit: str | None = None
    confirmed: bool = False


class LoadCase(Strict):
    id: Id
    name: Text
    values: dict[Id, Value]
    source: Text | None = None
    confirmed: bool = False


class Material(Strict):
    id: Id
    name: Text
    condition: str | None = None
    values: dict[Id, Value]
    source: Text | None = None  # without it every value is an assumption


class Stage(Strict):
    id: Id
    after: list[Id] = []  # connections that must be made first


class Feature(Strict):
    id: Id
    type: Id
    inputs: dict
    stage: Id | None = None
    name: str | None = None


class Component(Strict):
    id: Id
    kind: Literal["part", "group", "bought", "imported"]
    name: Text
    material: Id | None = None
    file: str | None = None
    stages: list[Stage] = []
    features: list[Feature] = []


class Occurrence(Strict):
    id: Id
    component: Id
    within: Id | None = Field(None, alias="in")


class Axis(Strict):
    id: Id
    point: Point
    direction: Point


class Plane(Strict):
    id: Id
    point: Point
    normal: Point


class Station(Strict):
    id: Id
    axis: Id
    at: Value


class Circle(Strict):
    id: Id
    axis: Id
    station: Id
    diameter: Value
    count: Annotated[int, Field(ge=1, le=1000)]
    start: Value = 0


class Skeleton(Strict):
    axes: list[Axis] = []
    planes: list[Plane] = []
    stations: list[Station] = []
    circles: list[Circle] = []
    sizes: dict[Id, Value] = {}


class Shape(Strict):
    """A part that changes shape has a free and an installed size."""
    free: dict[Id, Value]
    installed: dict[Id, Value] | None = None


class Member(Strict):
    part: Id
    role: Id
    at: Place | None = None
    station: Place | None = None
    change: Literal["cut", "add_and_cut", "verify_only"] = "verify_only"
    shape: Shape | None = None


class Bought(Strict):
    family: Id
    size: Text


class Position(Strict):
    id: Id
    role: Literal["fixed", "floating", "adjusted", "support"]
    station: Place
    bought: Bought | None = None


class Pattern(Strict):
    on: Id  # a circle of the skeleton
    copies: list[Annotated[int, Field(ge=1)]]
    next: int

    @model_validator(mode="after")
    def numbers(self):
        if len(set(self.copies)) != len(self.copies) or self.next <= max(self.copies, default=0):
            raise ValueError("every copy has its own number, and numbers are never used again")
        return self


class Connection(Strict):
    id: Id
    kind: Literal[KINDS]
    because: Id | None = None
    members: Annotated[list[Member], Field(min_length=2)]
    positions: list[Position] = []
    bought: Bought | None = None
    pattern: Pattern | None = None
    locates: list[Freedom] = []
    owner: Id | None = None  # the group that is machined, for cuts in parts that are already joined; other parts are cut alone
    stage: Id | None = None
    group: Id | None = None
    load: Given | None = None
    life: Given | None = None
    note: str | None = None


class JointGroup(Strict):
    """What belongs to several connections together."""
    id: Id
    kind: Literal["bolt_circle", "bearing_stack", "snap_closure", "other"]
    preload: Given | None = None
    load: Given | None = None


class Drawing(Strict):
    id: Id
    of: Id
    stage: Id | None = None


class Decision(Strict):
    what: Text
    why: Text
    by: Literal["person", "ai"]


class Record(Strict):
    schemaVersion: Literal[2]
    units: Literal["mm"] = "mm"
    requirements: list[Requirement] = []
    loadcases: list[LoadCase] = []
    materials: list[Material] = []
    components: list[Component] = []
    occurrences: list[Occurrence] = []
    skeleton: Skeleton = Skeleton()
    connections: list[Connection] = []
    groups: list[JointGroup] = []
    drawings: list[Drawing] = []
    decisions: list[Decision] = []


def _table(rows, what):
    table = {}
    for row in rows:
        if row.id in table:
            raise EditError(f"'{row.id}' is used twice in {what}.")
        table[row.id] = row
    return table


class Design:
    """A checked record with everything found by name."""

    def __init__(self, data):
        try:
            self.record = Record.model_validate(data)
        except ValidationError as exc:
            problem = exc.errors()[0]
            raise EditError(f"{'.'.join(str(x) for x in problem['loc'])}: {problem['msg'].removeprefix('Value error, ')}") from None
        r, s = self.record, self.record.skeleton
        for name in ("requirements", "loadcases", "materials", "components", "occurrences", "connections", "groups"):
            setattr(self, name, _table(getattr(r, name), name))
        self.axes, self.stations, self.circles = _table(s.axes, "axes"), _table(s.stations, "stations"), _table(s.circles, "circles")
        self.planes = _table(s.planes, "planes")
        self.features = _table([f for c in r.components for f in c.features], "features")
        self.maker = {f.id: c.id for c in r.components for f in c.features}
        clash = set(self.features) & set(self.connections) | set(self.features) & set(self.components)
        if clash:
            raise EditError(f"'{sorted(clash)[0]}' is the name of two different things.")
        self._names()
        for connection in r.connections:
            self._connection(connection)
        for group in r.groups:
            for given in (group.preload, group.load):
                self._source(given, f"Group '{group.id}'")
        self._located_once()

    # ---- does everything that is named exist? -----------------------------
    def _get(self, table, key, what, where):
        if key not in table:
            raise EditError(f"{where}: there is no {what} '{key}'.")
        return table[key]

    def _names(self):
        for station in self.stations.values():
            self._get(self.axes, station.axis, "axis", f"Station '{station.id}'")
        for circle in self.circles.values():
            self._get(self.axes, circle.axis, "axis", f"Circle '{circle.id}'")
            if self._get(self.stations, circle.station, "station", f"Circle '{circle.id}'").axis != circle.axis:
                raise EditError(f"Circle '{circle.id}': its station lies on another axis.")
        for part in self.occurrences.values():
            self._get(self.components, part.component, "component", f"'{part.id}'")
            if part.within and self._get(self.components, part.within, "group", f"'{part.id}'").kind != "group":
                raise EditError(f"'{part.id}': '{part.within}' is not a group.")
        for part in self.occurrences.values():
            seen, at = set(), part.component
            waiting = [at]
            while waiting:
                at = waiting.pop()
                if at in seen:
                    continue
                seen.add(at)
                if at == part.within:
                    raise EditError(f"Group '{part.within}' contains itself.")
                waiting += [o.component for o in self.occurrences.values() if o.within == at]
        for component in self.components.values():
            where = f"Component '{component.id}'"
            if component.material:
                self._get(self.materials, component.material, "material", where)
            if component.kind == "imported" and not component.file:
                raise EditError(f"{where}: an imported part needs its file.")
            if component.kind == "bought" and component.features:
                raise EditError(f"{where}: a bought part is not changed. Use an own part, or say that it is reworked.")
            stages = _table(component.stages, f"the stages of '{component.id}'")
            for stage in component.stages:
                for key in stage.after:
                    self._get(self.connections, key, "connection", f"Stage '{stage.id}'")
            for feature in component.features:
                if feature.type not in CATALOG["features"]:
                    raise EditError(f"'{feature.type}' is not a feature type.")
                if feature.stage:
                    self._get(stages, feature.stage, "stage", f"Feature '{feature.id}'")
                elif component.kind == "group":
                    raise EditError(f"Feature '{feature.id}': a cut in a group needs the stage in which it is made.")
        for drawing in self.record.drawings:
            of = self._get(self.components, drawing.of, "component", f"Drawing '{drawing.id}'")
            if drawing.stage:
                self._get({s.id: s for s in of.stages}, drawing.stage, "stage", f"Drawing '{drawing.id}'")

    def _source(self, given, where):
        if given is None or given.source is None:
            return
        kind, key = given.source.split(".", 1)
        table = {"requirement": self.requirements, "loadcase": self.loadcases, "material": self.materials}.get(kind)
        if table is not None:
            row = self._get(table, key.split(".")[0], kind, where)
            rest = key.split(".")[1:]
            if rest and rest[0] not in getattr(row, "values", {}):
                raise EditError(f"{where}: '{key.split('.')[0]}' has no value '{rest[0]}'.")

    def inside(self, group):
        """Every occurrence in a group, also in groups inside it."""
        found = set()
        for part in self.occurrences.values():
            if part.within == group:
                found |= {part.id} | self.inside(part.component)
        return found

    # ---- rules of one connection -------------------------------------------
    def _connection(self, c):
        where = f"Connection '{c.id}'"
        if c.because:
            self._get(self.requirements, c.because, "requirement", where)
        for given in (c.load, c.life):
            self._source(given, where)
        if c.group:
            self._get(self.groups, c.group, "joint group", where)
        if c.kind == "custom" and not c.note:
            raise EditError(f"{where}: a custom connection needs a note that says how it works.")
        parts = [m.part for m in c.members]
        if len(set(parts)) != len(parts):
            raise EditError(f"{where}: a part is named twice. Give it two connections or two positions.")
        axes = set()
        for member in c.members:
            part = self._get(self.occurrences, member.part, "part", where)
            kind = self.components[part.component].kind
            if member.change != "verify_only" and kind == "bought":
                raise EditError(f"{where}: '{member.part}' is bought, so it can only be checked (verify_only).")
            if member.change != "verify_only" and member.at is None:
                raise EditError(f"{where}: '{member.part}' is cut, so it needs a place (at).")
            for place in (member.at, member.station):
                self._place(place, where)
            for place, table, what in ((member.at, self.axes | self.planes, "axis"), (member.station, self.stations, "station")):
                if isinstance(place, str) and place not in table:
                    raise EditError(f"{where}: '{place}' is not an {what} of the skeleton." if what == "axis"
                                    else f"{where}: '{place}' is not a station of the skeleton.")
            if isinstance(member.at, str):
                axes.add(member.at)
                if isinstance(member.station, str) and self.stations[member.station].axis != member.at:
                    raise EditError(f"{where}: station '{member.station}' lies on another axis than '{member.part}'.")
        _table(c.positions, f"the positions of '{c.id}'")
        for position in c.positions:
            self._place(position.station, where)
            if isinstance(position.station, str) and position.station not in self.stations:
                raise EditError(f"{where}: '{position.station}' is not a station of the skeleton.")
        self._arrangement(c, where)
        if c.pattern:
            if self._get(self.circles, c.pattern.on, "circle", where).count != len(c.pattern.copies):
                raise EditError(f"{where}: '{c.pattern.on}' has {self.circles[c.pattern.on].count} places, "
                                f"but {len(c.pattern.copies)} copies are numbered.")
        self._order_along_axis(c, where)
        self._stage(c, where)

    def _place(self, place, where):
        if isinstance(place, FaceRef):
            root = place.face.split("/", 1)[0]
            if root not in self.features and root not in self.connections and root not in self.components:
                raise EditError(f"{where}: nothing makes the face '{place.face}'.")

    def _arrangement(self, c, where):
        if c.kind not in ("bearing_arrangement", "plain_bearing"):
            return
        roles = [p.role for p in c.positions]
        if not roles:
            raise EditError(f"{where}: say where the bearings sit (positions).")
        held = roles.count("fixed") + roles.count("adjusted") / 2
        if held > 1:
            raise EditError(f"{where}: the shaft is held along its axis more than once, so heat would jam it. "
                            "Use one fixed position, or two that are adjusted together.")
        if "axial" in c.locates and held != 1:
            raise EditError(f"{where}: nothing holds the shaft along its axis. Make one position fixed, or adjust two together.")
        if held == 1 and "axial" not in c.locates:
            raise EditError(f"{where}: a fixed position holds the shaft along its axis, so the connection locates 'axial'.")
        group = self.groups.get(c.group)
        if group and group.preload and roles.count("adjusted") != 2:
            raise EditError(f"{where}: preload needs two positions that are adjusted together.")

    def _order_along_axis(self, c, where):
        """A stack is named from one end to the other, so its grip length is clear."""
        if c.kind not in ("bolted", "stud", "rivet"):
            return
        heights = [self.stations[m.station].at for m in c.members if isinstance(m.station, str)]
        numbers = [h for h in heights if isinstance(h, float | int)]
        if numbers not in (sorted(numbers), sorted(numbers, reverse=True)) or len(set(numbers)) != len(numbers):
            raise EditError(f"{where}: name the clamped parts in their order along the screw.")

    def _stage(self, c, where):
        cut = [m for m in c.members if m.change != "verify_only"]
        if c.owner:
            group = self._get(self.components, c.owner, "group", where)
            if group.kind != "group":
                raise EditError(f"{where}: '{c.owner}' is not a group.")
            if not c.stage:
                raise EditError(f"{where}: a cut in a group needs the stage in which it is made.")
            self._get({s.id: s for s in group.stages}, c.stage, "stage", where)
            if not any(m.part in self.inside(c.owner) for m in cut):
                raise EditError(f"{where}: none of its cut parts is in group '{c.owner}'.")
        elif c.stage:
            raise EditError(f"{where}: a stage belongs to a group, so name the owner.")
        shared = {}
        for m in cut:
            shared.setdefault((m.role, str(m.at)), []).append(m.part)
        for (role, _), parts in shared.items():
            if len(parts) > 1 and role in ("housing", "seat") and not self._joined(parts, c.owner, c.stage):
                raise EditError(f"{where}: {' and '.join(parts)} share one {role}. Cut it in a group, in a stage after they are joined.")

    def _joined(self, parts, owner, stage):
        """Are these parts one piece at this stage?"""
        if not owner:
            return False
        stages, links = self.components[owner].stages, []
        for step in stages:
            links += [{m.part for m in self.connections[key].members} for key in step.after if self.connections[key].kind in JOINING]
            if step.id == stage:
                break
        together, grew = {parts[0]}, True
        while grew:
            more = together.union(*(link for link in links if link & together))
            grew, together = more != together, more
        return set(parts) <= together

    def _located_once(self):
        """Two connections that fix the same freedom of the same parts fight each other."""
        seen = {}
        for c in self.record.connections:
            ends = [m for m in c.members if self.components[self.occurrences[m.part].component].kind != "bought"]
            axis = next((m.at for m in c.members if isinstance(m.at, str)), None)
            line = tuple(self.axes[axis].direction) if axis in self.axes else axis
            pairs = [tuple(sorted((ends[0].part, m.part))) for m in ends[1:]] if c.kind not in ("bolted", "stud", "rivet") \
                else [tuple(sorted((a.part, b.part))) for a, b in zip(ends, ends[1:])]
            for pair in pairs:
                for freedom in c.locates:
                    other = seen.setdefault((pair, line, freedom), c.id)
                    if other != c.id:
                        raise EditError(f"'{other}' and '{c.id}' both fix '{freedom}' between {pair[0]} and {pair[1]}. Let one of them only hold.")


def cuts(d, c):
    """{step: parts}: one step for each workpiece. Parts in the owner group are cut together, every other part alone."""
    together, steps = d.inside(c.owner) if c.owner else set(), {}
    for m in c.members:
        if m.change != "verify_only":
            piece = c.owner if m.part in together else d.occurrences[m.part].component
            steps.setdefault(f"cut:{c.id}.{piece}", []).append(m.part)
    return steps


def plan(data):
    """The steps in the one order that works: [(step, sorted steps it needs)]. A circle is refused with its reason."""
    d = data if isinstance(data, Design) else Design(data)
    needs = {"skeleton": set()}

    def made_by(place):
        """The steps that make this face."""
        root = place.face.split("/", 1)[0]
        if root in d.connections:
            return set(cuts(d, d.connections[root]))
        if root in d.features:
            stage = d.features[root].stage
            return {f"stage:{d.maker[root]}.{stage}" if stage else f"base:{d.maker[root]}"}
        return {f"base:{root}"}

    def ready(part):
        """The steps after which a single part has its own finished shape."""
        component = d.components[d.occurrences[part].component]
        own = {step for c in d.record.connections for step in cuts(d, c) if step.endswith(f".{component.id}")}
        if component.stages:
            own.add(f"stage:{component.id}.{component.stages[-1].id}")
        elif component.kind != "group":
            own.add(f"base:{component.id}")
        return own

    def face_refs(value):
        """Faces that the inputs of a feature are built on."""
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "id" and isinstance(item, str) and "/" in item:
                    yield FaceRef(face=item)
                elif key == "meets" and isinstance(item, list):
                    yield from (FaceRef(face=name) for name in item)
                else:
                    yield from face_refs(item)
        elif isinstance(value, list):
            for item in value:
                yield from face_refs(item)
    for component in d.components.values():
        if component.kind != "group":
            needs[f"base:{component.id}"] = {"skeleton"}
        before = f"base:{component.id}" if component.kind != "group" else None
        for stage in component.stages:
            step = f"stage:{component.id}.{stage.id}"
            needs[step] = {f"join:{key}" for key in stage.after} | ({before} if before else {"skeleton"})
            if component.kind == "group":
                needs[step] |= {f"place:{part}" for part in d.inside(component.id)}
            before = step
        for feature in component.features:
            home = f"stage:{component.id}.{feature.stage}" if feature.stage else f"base:{component.id}"
            needs[home] |= {step for ref in face_refs(feature.inputs) for step in made_by(ref)} - {home}
    for c in d.record.connections:
        places = [p for m in c.members for p in (m.at, m.station)] + [p.station for p in c.positions]
        given = {"skeleton"}.union(*(made_by(p) for p in places if isinstance(p, FaceRef)))
        for step, parts in cuts(d, c).items():
            piece = step.rsplit(".", 1)[1]
            component = d.components[piece]
            if piece == c.owner:
                before = {f"stage:{c.owner}.{c.stage}"}
            elif component.kind == "group":
                before = {f"stage:{piece}.{component.stages[-1].id}"} if component.stages else {f"place:{p}" for p in d.inside(piece)}
            else:
                before = {f"base:{piece}"}
            needs[step] = given | before
        needs[f"join:{c.id}"] = given | set(cuts(d, c)) | {f"place:{m.part}" for m in c.members}
    for part in d.occurrences:
        needs[f"place:{part}"] = ready(part) | {"skeleton"}
    needs["evidence"] = set(needs)
    for step, before in needs.items():
        missing = before - set(needs)
        if missing:
            raise EditError(f"'{step}' needs '{sorted(missing)[0]}', which does not exist.")
        if step in before:
            raise EditError(f"'{step.split(':', 1)[-1]}' is placed on a shape that it makes itself. Take the place from the skeleton.")
    try:
        order = list(TopologicalSorter({k: sorted(v) for k, v in sorted(needs.items())}).static_order())
    except CycleError as exc:
        names = " needs ".join(exc.args[1][::-1])
        raise EditError(f"This goes in a circle: {names}. Take one of the places from the skeleton.") from None
    return [(step, sorted(needs[step])) for step in order]


def open_points(data):
    """What can never be reported as passed yet, and why."""
    d, found = data if isinstance(data, Design) else Design(data), []

    def given(where, value, what):
        if value is None:
            return
        if value.assumed is not None:
            found.append((where, f"{what} is assumed: {value.why}"))
            return
        kind, key = value.source.split(".", 1)
        row = {"requirement": d.requirements, "loadcase": d.loadcases, "material": d.materials}.get(kind, {}).get(key.split(".")[0])
        if row is not None and (not getattr(row, "confirmed", True) or getattr(row, "source", "x") is None):
            found.append((where, f"{what} comes from '{row.id}', which nobody has confirmed"))
    for c in d.record.connections:
        given(c.id, c.load, "the load")
        given(c.id, c.life, "the life")
        if c.kind == "custom":
            found.append((c.id, "a custom connection has no built-in checks"))
        elif c.load is None and not (c.group and d.groups[c.group].load) and c.kind in JOINING | {"bearing_arrangement", "plain_bearing", "snap", "gear_mesh", "key"}:
            found.append((c.id, "there is no load, so its strength is not checked"))
        for m in c.members:
            if m.shape and m.shape.installed is None:
                found.append((c.id, f"the installed shape of '{m.part}' is not given"))
    used = {}
    for part in d.occurrences.values():
        used.setdefault(part.component, []).append(part.id)
    for c in d.record.connections:
        for step in cuts(d, c):
            places = used.get(step.rsplit(".", 1)[1], [])
            if len(places) > 1:
                found.append((c.id, f"its cut shows in all {len(places)} places of '{step.rsplit('.', 1)[1]}'; it must be right in each of them"))
    for group in d.groups.values():
        given(group.id, group.preload, "the preload")
        given(group.id, group.load, "the load")
    for material in d.materials.values():
        if not material.source:
            found.append((material.id, "the strength values have no source"))
    return found


def grip(data, connection):
    """Clamped length of a screw joint, with soft parts at their installed thickness: a number, or None when it is not known."""
    d = data if isinstance(data, Design) else Design(data)
    total = 0.0
    for m in d.connections[connection].members:
        size = (m.shape.installed or {}).get("thickness") if m.shape else None
        if m.role in ("nut", "thread"):
            continue
        if not isinstance(size, float | int):
            return None
        total += size
    return total


def recount(data, connection, count):
    """Change how many copies a pattern has. Numbers that stay keep their meaning; new copies get new numbers."""
    c = next(row for row in data["connections"] if row["id"] == connection)
    kept = c["pattern"]["copies"][:count]
    fresh = count - len(kept)
    following = c["pattern"]["next"]
    pattern = {**c["pattern"], "copies": [*kept, *range(following, following + fresh)], "next": following + fresh}
    circles = [{**x, "count": count} if x["id"] == pattern["on"] else x for x in data["skeleton"]["circles"]]
    return {**data, "skeleton": {**data["skeleton"], "circles": circles},
            "connections": [{**row, "pattern": pattern} if row["id"] == connection else row for row in data["connections"]]}
