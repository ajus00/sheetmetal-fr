"""One possible solution to the seminar lab. Try the exercises first!

    python lab/check.py --solution
"""
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS
from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher as ShapeMap

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from smfr.recognizer import UnionFind, angular_coverage, load_faces  # noqa: E402,F401

NAMES = {GeomAbs_Plane: "plane", GeomAbs_Cylinder: "cylinder", GeomAbs_Cone: "cone"}


# Exercise 1 --------------------------------------------------------------------
def list_faces(path):
    reader = STEPControl_Reader()
    reader.ReadFile(str(path))
    reader.TransferRoots()
    shape = reader.OneShape()
    faces = ShapeMap()
    TopExp.MapShapes_s(shape, TopAbs_FACE, faces)
    rows = []
    for i in range(1, faces.Extent() + 1):
        face = TopoDS.Face(faces.FindKey(i))
        surf = BRepAdaptor_Surface(face)
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        kind = NAMES.get(surf.GetType(), "other")
        radius = surf.Cylinder().Radius() if kind == "cylinder" else None
        rows.append((i, kind, props.Mass(), radius))
    return rows


# Exercise 2 --------------------------------------------------------------------
def thickness(faces, inside, tol=1e-4):
    planes = [f for f in faces if f.kind == "plane"]
    partners = {}
    for A in planes:
        cands = [(float(np.dot(A.origin - B.origin, A.normal)), B) for B in planes
                 if B is not A and np.dot(A.normal, B.normal) < -0.9999]
        for d, B in sorted((c for c in cands if c[0] > tol), key=lambda c: c[0]):
            if any(inside(B, p - A.normal * d) for p in A.samples):     # overlap test
                partners[A.idx] = (B.idx, d)
                break
    votes = defaultdict(float)
    area = {f.idx: f.area for f in faces}
    for i, (j, d) in partners.items():
        votes[round(d, 2)] += area[i]
    t = max(votes, key=votes.get) if votes else None
    return t, partners


def walls(partners, t):
    uf, members = UnionFind(), set()
    for i, (j, d) in partners.items():
        if abs(d - t) <= 0.02 * t:
            uf.union(i, j)
            members |= {i, j}
    return [set(g) for g in uf.groups(sorted(members))]


# Exercise 3 --------------------------------------------------------------------
def coaxial(a, b, ang_tol=1e-3, dist_tol=1e-2):
    if abs(abs(np.dot(a.axis, b.axis)) - 1) > ang_tol:                 # parallel axes?
        return False
    d = b.origin - a.origin
    return np.linalg.norm(d - np.dot(d, a.axis) * a.axis) < dist_tol   # same line?


def overlap(a, b, tol=1e-4):
    return min(a.axial[1], b.axial[1]) - max(a.axial[0], b.axial[0]) > -tol


def bends(faces, t, k=0.44):
    F = {f.idx: f for f in faces}
    cylinders = [f for f in faces if f.kind == "cylinder"]
    uf, paired = UnionFind(), set()
    for fi in [f for f in cylinders if f.concave]:
        for fo in [f for f in cylinders if not f.concave]:
            if abs(fo.radius - fi.radius - t) <= 0.02 * t and coaxial(fi, fo) and overlap(fi, fo):
                uf.union(fi.idx, fo.idx)
                paired |= {fi.idx, fo.idx}
    out = []
    for group in uf.groups(sorted(paired)):
        inner = [F[i] for i in group if F[i].concave]
        angle = angular_coverage(inner, inner[0].axis, inner[0].origin)
        kind = "extruded_hole" if angle >= 358 else "hem" if angle >= 170 else "bend"
        ri = min(f.radius for f in inner)
        out.append(dict(kind=kind, angle=round(angle, 2), ri=round(ri, 3),
                        ba=round(math.radians(angle) * (ri + k * t), 3)))
    return out

