"""Finished steps of the feature tree, kept so that no work is done twice.

Every step is one folder: ``record.json`` (small facts) and the shapes. Shapes are
read only when a later step needs them. ``pack`` puts what the next machine needs in
one file: the facts of all steps, and the shapes of only a few. A shape that is not
there is made again, so a missing or damaged file costs time and never changes a result.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time
import zipfile
import zlib

from OCP.BRep import BRep_Builder
from OCP.BRepTools import BRepTools
from OCP.TopoDS import TopoDS_Shape
import cadquery as cq

from identity import Named
from topology import Body

OFTEN = 0.5  # seconds of work after which a shape is written down
WORTH = 3.0  # seconds of new work before the pack is written again
APART = 2.0  # at most this much work is lost when an edit goes back between two kept shapes
MOST_READ, MOST_PACKED = 150 * 1024 * 1024, 25 * 1024 * 1024
INSIDE = re.compile(r"[0-9a-f]{2}/[0-9a-f]{16,64}/(record\.json|(tool)?names\d{1,4}\.json|(body|tool)\d{1,4}\.brep|sketch\.brep)|view/[0-9a-f]{16,64}-\d+\.npz")


class Gone(BaseException):
    """A saved shape is needed but is not here. Not an ordinary error, so that no feature can mistake it for its own."""

    def __init__(self, feature):
        super().__init__(feature)
        self.feature = feature


class Later:
    """A shape of a finished step. It is read when somebody asks for it."""

    def __init__(self, read, size=None):
        self._read, self._item, self.size = read, None, size

    def get(self):
        if self._item is None:
            self._item = self._read()
        return self._item


class Shelf(dict):
    """A dictionary that reads its values when they are used."""

    def __getitem__(self, key):
        value = super().__getitem__(key)
        return value.get() if isinstance(value, Later) else value

    def raw(self, key):
        return super().get(key)

    def get(self, key, default=None):
        return self[key] if key in self else default

    def values(self):
        return [self[key] for key in self]

    def items(self):
        return [(key, self[key]) for key in self]


def write_brep(shape, path):
    BRepTools.Write_s(shape.wrapped, str(path))


def read_brep(path):
    shape = TopoDS_Shape()
    if not BRepTools.Read_s(shape, str(path), BRep_Builder()) or shape.IsNull():
        raise ValueError("A saved shape could not be read.")
    return cq.Shape.cast(shape)


def mark(data):
    return hashlib.sha256(data).hexdigest()[:20]


class Steps:
    """The folder with the finished steps of one project."""

    def __init__(self, folder):
        self.folder, self._records = Path(folder), {}

    def place(self, key):
        return self.folder / key[:2] / key

    def record(self, key):
        if key not in self._records:
            try:
                found = json.loads((self.place(key) / "record.json").read_text(encoding="utf-8"))
                self._records[key] = found if isinstance(found["files"], dict) else None
            except (OSError, ValueError, KeyError, TypeError):
                self._records[key] = None
        return self._records[key]

    def has(self, key, body):
        """Is the shape of this body, as it was after this step, really here?"""
        record = self.record(key)
        if not record or body not in record["bodies"]:
            return False
        index = record["bodies"].index(body)
        return all(name in record["files"] and (self.place(key) / name).exists() for name in (f"body{index}.brep", f"names{index}.json"))

    def write(self, key, record, shapes, names):
        """Facts of a step, and the shapes worth keeping. The facts come last, so a half step never counts."""
        folder, marks = self.place(key), dict((self.record(key) or {}).get("files", {}))
        folder.mkdir(parents=True, exist_ok=True)
        for name, shape in shapes.items():
            marks[name] = self.put(folder / name, lambda path, shape=shape: write_brep(shape, path))
        for name, value in names.items():
            marks[name] = self.put(folder / name, lambda path, value=value: path.write_text(json.dumps(value), encoding="utf-8"))
        text = json.dumps({**record, "files": marks})
        self.put(folder / "record.json", lambda path: path.write_text(text, encoding="utf-8"))
        self._records[key] = json.loads(text)

    @staticmethod
    def put(target, make):
        """Write beside the target, then replace it in one move."""
        draft = target.with_name(f"{os.getpid()}-{target.name}")
        make(draft)
        found = mark(draft.read_bytes())
        for attempt in range(5):
            try:
                draft.replace(target)
                return found
            except PermissionError:  # Windows holds new files for a moment
                time.sleep(0.02 * (attempt + 1))
        draft.unlink(missing_ok=True)
        raise OSError("A finished step could not be saved.")

    def read(self, key, feature, name, how):
        """A file that is missing or not exactly as it was written counts as gone."""
        path = self.place(key) / name
        try:
            if mark(path.read_bytes()) == self.record(key)["files"].get(name):
                return how(path)
        except (OSError, ValueError):
            pass
        raise Gone(feature)

    def shape(self, key, feature, name):
        return self.read(key, feature, name, read_brep)

    def names(self, key, feature, name):
        return self.read(key, feature, name, lambda path: json.loads(path.read_text(encoding="utf-8")))

    def body(self, key, feature, index):
        """One body with its names. A damaged one counts as missing."""
        shape = self.shape(key, feature, f"body{index}.brep")
        owners, names = self.names(key, feature, f"names{index}.json")
        if not len(owners) == len(names) == len(shape.Faces()):
            raise Gone(feature)
        return Body(shape, owners, names)

    def tool(self, key, feature, index):
        return Named(self.shape(key, feature, f"tool{index}.brep"), self.names(key, feature, f"toolnames{index}.json"))


def _chosen(steps, order, apart):
    """Shapes for the next machine: the last of every body, and one after every `apart` seconds of work."""
    last, keep, since = {}, set(), {}
    for key, record in order:
        for name in record["bodies"]:
            last[name] = (key, name)
            since[name] = since.get(name, 0) + record.get("seconds", 0)
            if since[name] >= apart and steps.has(key, name):
                keep.add((key, name))
                since[name] = 0
        for name in record["removed"]:
            last.pop(name, None)
    return keep | set(last.values())


def pack(steps, keys, views, target, always=False):
    """One file with what the next machine needs. False when it is not worth it, or too large."""
    order = [(key, steps.record(key)) for key in keys]
    order = [(key, record) for key, record in order if record is not None]
    marker = steps.folder / "packed.json"
    try:
        before = set(json.loads(marker.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        before = set()
    fresh = [record.get("seconds", 0) for key, record in order if key not in before]
    if not fresh or not always and sum(fresh) < WORTH:
        return False

    def files(keep):
        for key, record in order:
            for index, body in enumerate(record["bodies"]):
                if (key, body) in keep and steps.has(key, body):
                    yield steps.place(key) / f"body{index}.brep"
                    yield steps.place(key) / f"names{index}.json"
            yield steps.place(key) / "record.json"
        yield from (path for path in views if path.exists())
    apart = APART
    while True:
        chosen = list(files(_chosen(steps, order, apart)))
        if sum(path.stat().st_size for path in chosen) <= MOST_READ:
            break
        if apart > 1000:
            return False
        apart *= 2
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as out:
        for path in chosen:
            out.write(path, path.relative_to(steps.folder).as_posix())
    if target.stat().st_size > MOST_PACKED:
        target.unlink()
        return False
    marker.write_text(json.dumps([key for key, _ in order]), encoding="utf-8")
    return True


def unpack(source, folder):
    """Fill an empty machine. A file that is not exactly what we wrote is left alone."""
    folder, room, keys = Path(folder), MOST_READ, []
    try:
        with zipfile.ZipFile(source) as pack_:
            for item in pack_.infolist():
                target = folder / item.filename
                room -= item.file_size
                if not INSIDE.fullmatch(item.filename) or room < 0:
                    return
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    draft = target.with_name(f"{os.getpid()}-{target.name}")
                    with pack_.open(item) as data, draft.open("wb") as out:
                        shutil.copyfileobj(data, out)
                    draft.replace(target)
                if target.name == "record.json":
                    keys.append(target.parent.name)
        (folder / "packed.json").write_text(json.dumps(keys), encoding="utf-8")
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, EOFError, zlib.error):
        return  # it is only a slower start
