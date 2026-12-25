"""The fast proof that two faces are far apart must never be wrong; the kernel is the judge."""
from pathlib import Path
import random
import sys

import cadquery as cq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import walls  # noqa: E402
from topology import face_info  # noqa: E402


def random_face(chance):
    u, kind = chance.uniform, chance.choice(("box", "cylinder", "cone", "ball", "ring"))
    solid = {"box": lambda: cq.Solid.makeBox(u(1, 20), u(1, 20), u(1, 20)), "cylinder": lambda: cq.Solid.makeCylinder(u(1, 10), u(1, 20)),
             "cone": lambda: cq.Solid.makeCone(u(3, 10), u(0, 8), u(1, 20)), "ring": lambda: cq.Solid.makeTorus(u(6, 12), u(1, 5)),
             "ball": lambda: cq.Solid.makeSphere(u(1, 10), angleDegrees1=chance.choice([-90, -30]), angleDegrees2=chance.choice([90, 40]))}[kind]()
    place = cq.Location(cq.Vector(0, 0, u(-8, 8)))
    if chance.random() < 0.7:
        place = cq.Location(cq.Vector(u(-8, 8), u(-8, 8), u(-8, 8)), cq.Vector(u(-1, 1), u(-1, 1), u(-1, 1)), u(0, 360))
    return chance.choice(solid.moved(place).Faces())


def test_faces_called_far_apart_really_are():
    chance, proved = random.Random(3), 0
    for _ in range(500):
        a, b = random_face(chance), random_face(chance)
        one, two = (walls.Simple(face, face_info(face)) for face in (a, b))
        for limit in (0.05, 1.0):
            if walls.surely_apart(one, two.away, limit):
                proved += 1
                assert a.distance(b) > limit, (one.kind, two.kind)
    assert proved > 400


def test_a_box_beside_a_flat_face_or_in_its_hole_is_recognised():
    chance, proved = random.Random(5), 0
    for _ in range(120):
        u = chance.uniform
        plate = cq.Workplane().rect(u(30, 60), u(30, 60)).circle(u(5, 14)).extrude(2)
        if chance.random() < 0.5:
            plate = plate.edges("|Z").fillet(u(1, 9))
        turn = cq.Location(cq.Vector(u(-5, 5), 0, u(-5, 5)), cq.Vector(u(-1, 1), u(-1, 1), 1), chance.choice([0, u(0, 360)]))
        face = plate.faces(">Z").val().moved(turn)
        one = walls.Simple(face, face_info(face))
        for _ in range(6):
            size = [u(0.5, 8) for _ in range(3)]
            block = cq.Solid.makeBox(*size).moved(cq.Location(cq.Vector(*(u(-34, 30) for _ in range(2)), u(-9, 9))))
            limits = block.BoundingBox()
            if one.clear_of((limits.xmin, limits.ymin, limits.zmin, limits.xmax, limits.ymax, limits.zmax), 0.05):
                proved += 1
                assert face.distance(block) > 0.05
    assert proved > 150
