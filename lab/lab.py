"""Seminar lab: build your own sheet metal feature recognizer.

    python lab/lab.py samples/l_bracket.step     run your functions on one part
    python lab/check.py                          check every exercise on all sample parts

Work through the TODOs in order. Each exercise has a slide with hints.
lab/solution.py has one possible answer: try first, look later.
"""
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # so "smfr" can be imported
from smfr.recognizer import UnionFind, angular_coverage, load_faces   # given helpers  # noqa: E402,F401


# ----------------------------------------------------------------------------
# Exercise 1: read a STEP file and list its faces, using OCP directly
# ----------------------------------------------------------------------------
def list_faces(path):
    """Return one tuple (index, type, area, radius) per face.

    type is "plane", "cylinder", "cone" or "other"; radius is None unless the
    face is a cylinder. Use STEPControl_Reader, TopExp.MapShapes_s,
    BRepAdaptor_Surface and BRepGProp.SurfaceProperties_s (see the slides).
    """
    raise NotImplementedError("exercise 1")


# ----------------------------------------------------------------------------
# From here on, faces come from load_faces(path): a list of records with
#   idx, kind ("plane"/"cylinder"/"cone"/...), area,
#   normal (planes, outward), origin, axis and radius (cylinders),
#   concave (cylinders), samples (points inside the face), axial (extent along the axis)
# and inside(face, point) tells whether a point lies on a planar face.
# ----------------------------------------------------------------------------

# ----------------------------------------------------------------------------
# Exercise 2: thickness and walls
# ----------------------------------------------------------------------------
def thickness(faces, inside, tol=1e-4):
    """Return (t, partners).

    partners maps a plane's idx to (partner idx, distance d): the nearest plane
    with opposite normal that lies behind it (d > tol) and overlaps it.
    t is the area-weighted most common d (round d to 0.01 mm).
    """
    raise NotImplementedError("exercise 2")


def walls(partners, t):
    """Group the faces whose partner is t away (within 2 %) into walls.

    Return a list of sets of face indices, one set per wall. Use UnionFind.
    """
    raise NotImplementedError("exercise 2")


# ----------------------------------------------------------------------------
# Exercise 3: bends and bend allowance
# ----------------------------------------------------------------------------
def coaxial(a, b, ang_tol=1e-3, dist_tol=1e-2):
    """True if cylinders a and b share an axis (copy it from the slides)."""
    raise NotImplementedError("exercise 3")


def overlap(a, b, tol=1e-4):
    """Given: True if the two faces' extents along their axis overlap."""
    return min(a.axial[1], b.axial[1]) - max(a.axial[0], b.axial[0]) > -tol


def bends(faces, t, k=0.44):
    """Return one dict per coaxial concave/convex cylinder group with Ro - Ri = t:

        dict(kind="bend" | "hem" | "extruded_hole", angle=deg, ri=mm, ba=mm)

    angle: angular_coverage(inner_faces, inner_faces[0].axis, inner_faces[0].origin)
    kind:  >= 358 deg extruded_hole, >= 170 deg hem, else bend
    ba:    radians(angle) * (ri + k * t)
    """
    raise NotImplementedError("exercise 3")


# ----------------------------------------------------------------------------
# Exercise 4 (challenge): write your own function here, see the slide.
# ----------------------------------------------------------------------------


def main(path):
    try:
        rows = list_faces(path)
        counts = defaultdict(int)
        for i, kind, area, radius in rows:
            counts[kind] += 1
            print(f"F{i:<3} {kind:9} area {area:9.2f}" + (f"  R {radius:.2f}" if radius else ""))
        print("Faces by type:", dict(counts))
    except NotImplementedError as e:
        print("not done yet:", e)
    faces, inside = load_faces(path)
    try:
        t, partners = thickness(faces, inside)
        print("Thickness:", t)
        print("Walls:", walls(partners, t))
    except NotImplementedError as e:
        print("not done yet:", e)
        return
    try:
        for b in bends(faces, t):
            print("Bend:", b)
    except NotImplementedError as e:
        print("not done yet:", e)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "samples/l_bracket.step")
