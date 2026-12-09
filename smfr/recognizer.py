"""Rule-based feature recognition for sheet metal parts read from STEP files.

Pipeline (per solid)
--------------------
1. Read the B-rep and build a face adjacency graph (faces share edges).
2. Characterise every face: surface type, outward normal, axis, radius,
   convexity, angular coverage, axial extent, area.
3. Thickness: for every planar face find the nearest anti-parallel planar
   face that overlaps it when projected along the normal; the area-weighted
   mode of those distances is the sheet thickness t.
4. Walls (flanges): planar face pairs at distance t (union-find over pairs).
   All other planar faces are edge (thickness) faces.
5. Bends: coaxial concave/convex cylinder pairs whose radii differ by t.
   360 deg pairs are extruded holes (collars). A convex cylinder of radius t
   between two walls with no inner partner is a sharp bend (r = 0).
6. Cutouts: inner wires of wall faces. The faces bounding each wire are
   classified as round hole / countersunk / counterbored hole, obround slot,
   rectangular or rounded-rectangular cutout, or irregular cutout.
7. Contour features: leftover concave cylinders become radius notches,
   leftover convex cylinders become corner rounds.
8. Remaining non-analytic faces are reported as unclassified form features.
9. Topology: base wall = largest wall; breadth-first walk over bends gives
   bend direction (up/down relative to the base top side), hems, offsets,
   bend allowance/deduction (K-factor) and a developed (flat) estimate.

If these plane/cylinder rules do not explain the part (stamped or drawn sheet
metal, free-form skins), run() falls back to the general analysis in
formed.py, which does not depend on surface types.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepGProp import BRepGProp, BRepGProp_Face
from OCP.BRepTools import BRepTools
from OCP.Bnd import Bnd_Box
from OCP.GeomAbs import (GeomAbs_BezierSurface, GeomAbs_BSplineSurface, GeomAbs_Circle,
                         GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Line, GeomAbs_Plane,
                         GeomAbs_Sphere, GeomAbs_Torus)
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_ON, TopAbs_SOLID, TopAbs_VERTEX, TopAbs_WIRE
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.collections import (IndexedDataMap_TopoDS_Shape_List_TopoDS_Shape_TopTools_ShapeMapHasher
                             as TopTools_IndexedDataMapOfShapeListOfShape,
                             IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher as TopTools_IndexedMapOfShape)
from OCP.BRep import BRep_Tool

SURF_NAMES = {GeomAbs_Plane: "plane", GeomAbs_Cylinder: "cylinder", GeomAbs_Cone: "cone",
              GeomAbs_Sphere: "sphere", GeomAbs_Torus: "torus", GeomAbs_BSplineSurface: "bspline",
              GeomAbs_BezierSurface: "bezier"}


# ----------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------
def v3(p):
    return np.array([p.X(), p.Y(), p.Z()], dtype=float)


def unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 0 else v


def canon_dir(a):
    """Direction with a deterministic sign (first significant component > 0)."""
    a = unit(np.asarray(a, dtype=float))
    for c in a:
        if abs(c) > 1e-9:
            return a if c > 0 else -a
    return a


def perp_basis(a):
    x = np.cross(a, [1, 0, 0]) if abs(a[0]) < 0.9 else np.cross(a, [0, 1, 0])
    x = unit(x)
    return x, np.cross(a, x)


def iter_list(lst):
    yield from lst


def explore(shape, kind):
    exp = TopExp_Explorer(shape, kind)
    while exp.More():
        yield exp.Current()
        exp.Next()


class UnionFind:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra

    def groups(self, items):
        g = defaultdict(list)
        for i in items:
            g[self.find(i)].append(i)
        return list(g.values())


def r(x, n=3):
    return None if x is None else round(float(x), n)


def rv(v, n=3):
    return None if v is None else [round(float(c), n) + 0.0 for c in v]


# ----------------------------------------------------------------------------
# face characterisation
# ----------------------------------------------------------------------------
@dataclass
class FaceInfo:
    idx: int
    face: object
    kind: str
    area: float
    centroid: np.ndarray
    normal: np.ndarray | None = None        # planes: outward unit normal
    origin: np.ndarray | None = None        # plane point / axis point
    xdir: np.ndarray | None = None          # plane parametrisation
    ydir: np.ndarray | None = None
    axis: np.ndarray | None = None          # cylinders / cones (canonical sign)
    radius: float | None = None
    concave: bool | None = None
    semi_angle: float | None = None
    axial: tuple | None = None              # (smin, smax) along canonical axis, absolute
    samples: list = field(default_factory=list)   # interior 3D points
    role: str = "unassigned"
    feature: str | None = None


def _interior_samples(face, ad, n=5, max_pts=6):
    u0, u1 = ad.FirstUParameter(), ad.LastUParameter()
    v0, v1 = ad.FirstVParameter(), ad.LastVParameter()
    pts = []
    for grid in (n, 11):
        fr = [(i + 0.5) / grid for i in range(grid)]
        for a in fr:
            for b in fr:
                u, v = u0 + a * (u1 - u0), v0 + b * (v1 - v0)
                if BRepClass_FaceClassifier(face, gp_Pnt2d(u, v), 1e-7).State() == TopAbs_IN:
                    pts.append(v3(ad.Value(u, v)))
        if pts:
            break
    if len(pts) > max_pts:
        idx = np.linspace(0, len(pts) - 1, max_pts).astype(int)
        pts = [pts[i] for i in idx]
    return pts


def analyze_face(idx, face):
    ad = BRepAdaptor_Surface(face, True)
    st = ad.GetType()
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    info = FaceInfo(idx, face, SURF_NAMES.get(st, "other"), props.Mass(), v3(props.CentreOfMass()))
    u0, u1, v0, v1 = ad.FirstUParameter(), ad.LastUParameter(), ad.FirstVParameter(), ad.LastVParameter()
    um, vm = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
    gf = BRepGProp_Face(face)
    P, N = gp_Pnt(), gp_Vec()
    gf.Normal(um, vm, P, N)                 # oriented (outward) normal
    n_out = unit(v3(N))
    if st == GeomAbs_Plane:
        pos = ad.Plane().Position()
        info.normal = n_out
        info.origin = v3(pos.Location())
        info.xdir = v3(pos.XDirection())
        info.ydir = v3(pos.YDirection())
        info.samples = _interior_samples(face, ad)
    elif st in (GeomAbs_Cylinder, GeomAbs_Cone):
        if st == GeomAbs_Cylinder:
            cyl = ad.Cylinder()
            ax = cyl.Axis()
            info.radius = cyl.Radius()
        else:
            cone = ad.Cone()
            ax = cone.Axis()
            info.semi_angle = abs(cone.SemiAngle())
        loc, a = v3(ax.Location()), canon_dir(v3(ax.Direction()))
        info.axis, info.origin = a, loc
        p = v3(P)
        radial = (p - loc) - np.dot(p - loc, a) * a
        info.concave = bool(np.dot(n_out, radial) < 0)
        s = [np.dot(v3(ad.Value(um, v)), a) for v in (v0, v1)]
        info.axial = (min(s), max(s))
        # u-coverage sample points (for angular coverage in a common frame)
        nu = max(8, int(math.degrees(abs(u1 - u0)) * 2) + 2)
        info.samples = [v3(ad.Value(u0 + (u1 - u0) * k / (nu - 1), vm)) for k in range(nu)]
    return info


def coaxial(fa, fb, ang_tol=1e-3, dist_tol=1e-2):
    if abs(abs(np.dot(fa.axis, fb.axis)) - 1) > ang_tol:
        return False
    d = fb.origin - fa.origin
    off = d - np.dot(d, fa.axis) * fa.axis
    return np.linalg.norm(off) < dist_tol


def angular_coverage(faces, axis, origin):
    """Exact union of the angular coverage (deg) of cylinder/cone faces about an axis."""
    x, y = perp_basis(axis)
    ivs = []
    for f in faces:
        ang = np.degrees(np.unwrap([math.atan2(np.dot(p - origin, y), np.dot(p - origin, x))
                                    for p in f.samples]))
        a0, a1 = float(ang.min()), float(ang.max())
        if a1 - a0 >= 359.999:
            return 360.0
        a0 %= 360.0
        a1 = a0 + (float(ang.max()) - float(ang.min()))
        ivs += [(a0, min(a1, 360.0))] + ([(0.0, a1 - 360.0)] if a1 > 360.0 else [])
    total = interval_union_length(ivs, 1e-6)
    return min(total, 360.0)


def interval_union_length(intervals, tol):
    iv = sorted(intervals)
    total, cur = 0.0, None
    for a, b in iv:
        if cur is None or a > cur[1] + tol:
            if cur:
                total += cur[1] - cur[0]
            cur = [a, b]
        else:
            cur[1] = max(cur[1], b)
    if cur:
        total += cur[1] - cur[0]
    return total


def edge_length(edge):
    props = GProp_GProps()
    BRepGProp.LinearProperties_s(edge, props)
    return props.Mass()


# ----------------------------------------------------------------------------
# recognizer
# ----------------------------------------------------------------------------
class SheetMetalRecognizer:
    def __init__(self, solid, thickness=None, k_factor=0.44, mode="auto"):
        self.solid = solid
        self.mode = mode
        self.k = k_factor
        self.user_t = thickness
        self.fmap = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(solid, TopAbs_FACE, self.fmap)
        self.emap = TopTools_IndexedDataMapOfShapeListOfShape()
        TopExp.MapShapesAndAncestors_s(solid, TopAbs_EDGE, TopAbs_FACE, self.emap)
        bb = Bnd_Box()
        BRepBndLib.Add_s(solid, bb)
        self.bbox = (v3(bb.CornerMin()), v3(bb.CornerMax()))
        diag = float(np.linalg.norm(self.bbox[1] - self.bbox[0]))
        self.lin_tol = max(1e-5 * diag, 1e-4)
        self.faces = [analyze_face(i, TopoDS.Face(self.fmap.FindKey(i)))
                      for i in range(1, self.fmap.Extent() + 1)]
        self.F = {f.idx: f for f in self.faces}
        self.adj = self._adjacency()
        self.warnings = []

    # -- topology -----------------------------------------------------------
    def _adjacency(self):
        adj = defaultdict(set)
        for i in range(1, self.emap.Extent() + 1):
            ids = {self.fmap.FindIndex(f) for f in iter_list(self.emap.FindFromIndex(i))}
            for a in ids:
                adj[a] |= ids - {a}
        return adj

    def edge_faces(self, edge):
        return {self.fmap.FindIndex(f) for f in iter_list(self.emap.FindFromKey(edge))}

    def vertex_index(self, v):
        if not hasattr(self, "vmap"):
            self.vmap = TopTools_IndexedMapOfShape()
            TopExp.MapShapes_s(self.solid, TopAbs_VERTEX, self.vmap)
        return self.vmap.FindIndex(v)

    # -- step 3: thickness ----------------------------------------------------
    def _point_on_plane_face(self, f, q):
        d = q - f.origin
        u, v = float(np.dot(d, f.xdir)), float(np.dot(d, f.ydir))
        st = BRepClass_FaceClassifier(f.face, gp_Pnt2d(u, v), 1e-6).State()
        return st in (TopAbs_IN, TopAbs_ON)

    def _nearest_partners(self):
        planes = [f for f in self.faces if f.kind == "plane"]
        nearest = {}
        for fi in planes:
            cands = []
            for fj in planes:
                if fj is fi or np.dot(fi.normal, fj.normal) > -0.9999:
                    continue
                d = float(np.dot(fi.origin - fj.origin, fi.normal))
                if d > self.lin_tol:
                    cands.append((d, fj))
            for d, fj in sorted(cands, key=lambda c: c[0]):
                if any(self._point_on_plane_face(fj, p - fi.normal * d) for p in fi.samples):
                    nearest[fi.idx] = (fj.idx, d)
                    break
        return nearest

    def _thickness(self, nearest):
        if self.user_t:
            return float(self.user_t), "user"
        votes = []
        for i, (j, d) in nearest.items():
            votes.append((d, self.F[i].area))
        if not votes:
            return None, "none"
        votes.sort()
        clusters = []          # [sum_w, sum_wd, rep]
        for d, w in votes:
            if clusters and abs(d - clusters[-1][2]) <= max(0.01 * d, self.lin_tol):
                c = clusters[-1]
                c[0] += w
                c[1] += w * d
            else:
                clusters.append([w, w * d, d])
        best = max(clusters, key=lambda c: c[0])
        return best[1] / best[0], "detected"

    # -- main -----------------------------------------------------------------
    def run(self):
        """Bent-part rules first; if they do not explain the part (stamped or
        drawn sheet metal with free-form skins) use the general analysis."""
        res = self._run_bent() if self.mode != "formed" else None
        if self.mode == "bent" or (res is not None and res.get("is_sheet_metal")):
            if res is not None:
                res.setdefault("analysis", "bent")
            return res
        from .formed import FormedAnalysis
        self.warnings = []
        fa = FormedAnalysis(self)
        formed = fa.run()
        if not formed.get("is_sheet_metal") and res is not None:
            res = self._run_bent()            # restore the face roles of the bent analysis
            res["analysis"] = "bent"
            res["formed_check"] = dict(skin_area_ratio=formed.get("skin_area_ratio"),
                                       reason=formed.get("reason"))
            return res
        base = dict(k_factor=self.k, bounding_box=dict(min=rv(self.bbox[0]), max=rv(self.bbox[1]),
                                                        size=rv(self.bbox[1] - self.bbox[0])),
                    face_count=len(self.faces))
        base.update(formed)
        if res is not None and base.get("is_sheet_metal"):
            base["warnings"] = ["plane/cylinder rules did not explain this part; "
                                "used the general (formed sheet) analysis"] + base.get("warnings", [])
        return base

    def _contour_features_formed(self, region_of):
        self.wall_of = region_of
        return self._contour_features()

    def _run_bent(self):
        for f in self.faces:
            f.role, f.feature = "unassigned", None
        self.warnings = []
        nearest = self._nearest_partners()
        t, t_src = self._thickness(nearest)
        result = dict(thickness=r(t, 4), thickness_source=t_src, k_factor=self.k,
                      bounding_box=dict(min=rv(self.bbox[0]), max=rv(self.bbox[1]),
                                        size=rv(self.bbox[1] - self.bbox[0])),
                      face_count=len(self.faces))
        if t is None:
            result.update(is_sheet_metal=False, reason="no parallel planar face pairs found")
            return result
        self.t = t
        self.t_tol = max(0.02 * t, 5 * self.lin_tol)
        walls = self._walls(nearest)
        bends, collars = self._bends(walls)
        cutouts = self._cutouts(walls)
        contour = self._contour_features()
        unclassified = self._unclassified()
        topo = self._topology(walls, bends)

        total = sum(f.area for f in self.faces)
        sheet_area = sum(f.area for f in self.faces if f.role in ("wall", "bend_inner", "bend_outer"))
        result.update(
            is_sheet_metal=bool(walls) and sheet_area / total > 0.7 and not self._thickness_conflict(),
            sheet_area_ratio=r(sheet_area / total),
            walls=[w["report"] for w in walls],
            bends=[b["report"] for b in bends],
            extruded_holes=collars,
            cutouts=cutouts,
            contour_features=contour,
            unclassified_features=unclassified,
            topology=topo,
            summary=self._summary(walls, bends, collars, cutouts, contour, unclassified, topo),
            warnings=self.warnings,
        )
        return result

    def _thickness_conflict(self):
        """A sheet must be thin compared with its two largest dimensions."""
        dims = sorted(self.bbox[1] - self.bbox[0])
        return self.t > 0.2 * dims[1]

    # -- step 4: walls ----------------------------------------------------------
    def _walls(self, nearest):
        uf = UnionFind()
        main = set()
        for i, (j, d) in nearest.items():
            if abs(d - self.t) <= self.t_tol:
                main |= {i, j}
                uf.union(i, j)
        # faces on the same side of the same wall can be split (e.g. by a slot
        # running to the edge): join coplanar main faces sharing a partner.
        walls = []
        for gi, grp in enumerate(uf.groups(sorted(main))):
            n0 = self.F[grp[0]].normal
            side_a = [i for i in grp if np.dot(self.F[i].normal, n0) > 0]
            side_b = [i for i in grp if np.dot(self.F[i].normal, n0) <= 0]
            area_a = sum(self.F[i].area for i in side_a)
            area_b = sum(self.F[i].area for i in side_b)
            wid = f"W{gi + 1}"
            for i in grp:
                self.F[i].role, self.F[i].feature = "wall", wid
            walls.append(dict(id=wid, faces=grp, sides={"A": side_a, "B": side_b}, normal=n0,
                              area=0.5 * (area_a + area_b), bends=[]))
        for f in self.faces:
            if f.kind == "plane" and f.role == "unassigned":
                f.role = "edge"
        walls.sort(key=lambda w: -w["area"])
        for k, w in enumerate(walls):            # renumber by size: W1 = base
            w["id"] = f"W{k + 1}"
            for i in w["faces"]:
                self.F[i].feature = w["id"]
        self.wall_of = {i: w["id"] for w in walls for i in w["faces"]}
        self.W = {w["id"]: w for w in walls}
        return walls

    def _side_of(self, wall, face_ids):
        for s in ("A", "B"):
            if set(wall["sides"][s]) & set(face_ids):
                return s
        return None

    # -- step 5: bends ------------------------------------------------------------
    def _bends(self, walls):
        cyl = [f for f in self.faces if f.kind == "cylinder"]
        conc = [f for f in cyl if f.concave]
        conv = [f for f in cyl if not f.concave]
        uf, members = UnionFind(), set()
        dist_tol = max(10 * self.lin_tol, 0.01 * self.t)
        for fi in conc:
            for fo in conv:
                if abs(fo.radius - fi.radius - self.t) > self.t_tol or not coaxial(fi, fo, dist_tol=dist_tol):
                    continue
                if min(fi.axial[1], fo.axial[1]) - max(fi.axial[0], fo.axial[0]) < -self.lin_tol:
                    continue
                uf.union(fi.idx, fo.idx)
                members |= {fi.idx, fo.idx}
        # sharp bends: convex cylinder of radius ~t touching two different walls
        sharp = []
        for fo in conv:
            if fo.idx in members or abs(fo.radius - self.t) > self.t_tol:
                continue
            ws = {self.wall_of[n] for n in self.adj[fo.idx] if n in self.wall_of}
            if len(ws) == 2:
                sharp.append(fo.idx)
                members.add(fo.idx)
        bends, collars = [], []
        for grp in uf.groups(sorted(members - set(sharp))) + [[i] for i in sharp]:
            fs = [self.F[i] for i in grp]
            inner = [f for f in fs if f.concave]
            outer = [f for f in fs if not f.concave]
            ref = inner[0] if inner else outer[0]
            cover = angular_coverage(inner or outer, ref.axis, ref.origin)
            ri = min(f.radius for f in inner) if inner else 0.0
            ro = max(f.radius for f in outer)
            if cover >= 358:
                for f in fs:
                    f.role, f.feature = "collar", f"X{len(collars) + 1}"
                height = max(f.axial[1] for f in fs) - min(f.axial[0] for f in fs)
                walls_adj = sorted({self.wall_of[n] for f in fs for n in self.adj[f.idx] if n in self.wall_of})
                collars.append(dict(id=f"X{len(collars) + 1}", type="extruded_hole", inner_diameter=r(2 * ri),
                                    outer_diameter=r(2 * ro), overall_height=r(height),
                                    height_above_sheet=r(height - self.t), axis=rv(ref.axis),
                                    axis_point=rv(ref.origin), wall=walls_adj[0] if walls_adj else None))
                continue
            bid = f"B{len(bends) + 1}"
            for f in fs:
                f.role, f.feature = ("bend_inner" if f.concave else "bend_outer"), bid
            ws = sorted({self.wall_of[n] for f in fs for n in self.adj[f.idx] if n in self.wall_of})
            # effective bend length from area (robust to holes crossing the bend)
            th = math.radians(cover)
            if inner and ri > 1e-9:
                length_eff = sum(f.area for f in inner) / (th * ri)
            else:
                length_eff = sum(f.area for f in outer) / (th * ro)
            length = interval_union_length([f.axial for f in (inner or outer)], self.lin_tol)
            kind = "sharp_bend" if not inner else ("hem" if cover >= 170 else "bend")
            ba = th * (ri + self.k * self.t)
            ossb = (ri + self.t) * math.tan(th / 2) if cover < 175 else None
            bd = 2 * ossb - ba if ossb is not None else None
            b = dict(id=bid, faces=grp, inner_faces=[f.idx for f in inner], outer_faces=[f.idx for f in outer],
                     walls=ws, angle=cover, ri=ri, axis=ref.axis, origin=ref.origin, kind=kind,
                     report=dict(id=bid, type=kind, angle_deg=r(cover, 2), inner_radius=r(ri), outer_radius=r(ro),
                                 radius_to_thickness=r(ri / self.t, 2), length=r(length),
                                 effective_length=r(length_eff), axis_direction=rv(ref.axis),
                                 axis_point=rv(ref.origin), connects=ws,
                                 bend_allowance=r(ba), outside_setback=r(ossb), bend_deduction=r(bd)))
            if len(ws) != 2:
                self.warnings.append(f"{bid}: connects {len(ws)} walls (expected 2)")
            for w in ws:
                self.W[w]["bends"].append(bid)
            bends.append(b)
        self.B = {b["id"]: b for b in bends}
        return bends, collars

    # -- step 6: cutouts -----------------------------------------------------------
    def _cutouts(self, walls):
        records = []                      # (wall id, side, face idx, wire, boundary faces)
        for w in walls:
            for side, ids in w["sides"].items():
                for i in ids:
                    face = self.F[i].face
                    outer = BRepTools.OuterWire_s(face)
                    for wire in explore(face, TopAbs_WIRE):
                        if wire.IsSame(outer):
                            continue
                        bnd = set()
                        for e in explore(wire, TopAbs_EDGE):
                            bnd |= self.edge_faces(e)
                        bnd.discard(i)
                        if any(self.F[b].role == "collar" for b in bnd):
                            continue          # bore of an extruded hole, reported there
                        bnd = self._flood_non_sheet(bnd)
                        records.append((w["id"], side, i, TopoDS.Wire(wire), bnd))
        uf = UnionFind()
        owner = {}
        for k, rec in enumerate(records):
            uf.find(k)
            for fidx in rec[4]:
                if fidx in owner:
                    uf.union(owner[fidx], k)
                owner[fidx] = k
        cutouts = []
        for grp in uf.groups(range(len(records))):
            recs = [records[k] for k in grp]
            bnd = set().union(*(rc[4] for rc in recs))
            bnd = {b for b in bnd if self.F[b].role not in ("wall", "bend_inner", "bend_outer")}
            wall_id = recs[0][0]
            sides = {rc[1] for rc in recs}
            # opening = smallest wire (e.g. hole diameter of a countersink)
            opening = None
            for rc in recs:
                fi = self.F[rc[2]]
                try:
                    ad = BRepAdaptor_Surface(fi.face)
                    mf = BRepBuilderAPI_MakeFace(ad.Plane(), rc[3])
                    if mf.IsDone():
                        props = GProp_GProps()
                        BRepGProp.SurfaceProperties_s(mf.Face(), props)
                        a = abs(props.Mass())
                        if opening is None or a < opening[0]:
                            opening = (a, v3(props.CentreOfMass()), rc[3], fi)
                except Exception:          # pragma: no cover - defensive
                    pass
            cid = f"C{len(cutouts) + 1}"
            desc = self._classify_cutout(bnd, opening, wall_id)
            desc.update(id=cid, wall=wall_id, through=len(sides) == 2,
                        opening_area=r(opening[0]) if opening else None,
                        center=rv(opening[1]) if opening else None,
                        normal=rv(self.W[wall_id]["normal"]), boundary_faces=sorted(bnd))
            for b in bnd:
                self.F[b].role, self.F[b].feature = "cutout", cid
            cutouts.append(desc)
        return cutouts

    def _flood_non_sheet(self, seeds):
        """Grow a set of faces through neighbours that are not sheet faces
        (walls/bends), e.g. cylinder -> countersink cone."""
        sheet = ("wall", "bend_inner", "bend_outer")
        out = {i for i in seeds if self.F[i].role not in sheet}
        stack = list(out)
        while stack:
            i = stack.pop()
            for j in self.adj[i]:
                if j not in out and self.F[j].role not in sheet:
                    out.add(j)
                    stack.append(j)
        return out

    def _classify_cutout(self, bnd, opening, wall_id):
        fs = [self.F[b] for b in bnd]
        planes = [f for f in fs if f.kind == "plane"]
        cyls = [f for f in fs if f.kind == "cylinder" and f.concave]
        cones = [f for f in fs if f.kind == "cone"]
        others = [f for f in fs if f not in planes + cyls + cones]
        perim = None
        if opening is not None:
            perim = sum(edge_length(TopoDS.Edge(e)) for e in explore(opening[2], TopAbs_EDGE))
        base = dict(perimeter=r(perim))
        revs = cyls + cones
        if not planes and not others and revs and all(coaxial(revs[0], f, dist_tol=10 * self.lin_tol)
                                                      for f in revs[1:]):
            ax = revs[0]
            cone_r = []
            for cone in cones:
                verts = [v3(BRep_Tool.Pnt_s(TopoDS.Vertex(v))) for v in explore(cone.face, TopAbs_VERTEX)]
                cone_r += [np.linalg.norm((p - ax.origin) - np.dot(p - ax.origin, ax.axis) * ax.axis)
                           for p in verts + cone.samples]
            radii = sorted({round(f.radius, 4) for f in cyls}) or [min(cone_r)]
            depth = max(f.axial[1] for f in cyls + cones) - min(f.axial[0] for f in cyls + cones)
            d = dict(type="round_hole", diameter=r(2 * radii[0]), depth=r(depth), axis=rv(ax.axis), **base)
            if cones:
                cone = cones[0]
                d.update(type="countersunk_hole", countersink_diameter=r(2 * max(cone_r)),
                         countersink_angle_deg=r(2 * math.degrees(cone.semi_angle), 2))
            elif len(radii) > 1:
                big = [f for f in cyls if abs(f.radius - radii[-1]) < 1e-3]
                d.update(type="counterbored_hole", counterbore_diameter=r(2 * radii[-1]),
                         counterbore_depth=r(max(f.axial[1] for f in big) - min(f.axial[0] for f in big)))
            return d
        if len(planes) == 2 and len(cyls) == 2 and not cones and not others \
                and abs(cyls[0].radius - cyls[1].radius) < 1e-3 \
                and np.dot(planes[0].normal, planes[1].normal) < -0.9999:
            c0, c1 = cyls[0].origin, cyls[1].origin
            a = cyls[0].axis
            dc = (c1 - c0) - np.dot(c1 - c0, a) * a
            L = np.linalg.norm(dc)
            return dict(type="obround_slot", length=r(L + 2 * cyls[0].radius), width=r(2 * cyls[0].radius),
                        direction=rv(canon_dir(dc)), **base)
        if len(planes) == 4 and not cones and not others and len(cyls) in (0, 4):
            dims = self._rect_dims(planes)
            if dims:
                if not cyls:
                    return dict(type="rectangular_cutout", length=r(dims[0]), width=r(dims[1]),
                                direction=rv(dims[2]), **base)
                if all(abs(f.radius - cyls[0].radius) < 1e-3 for f in cyls):
                    return dict(type="rounded_rect_cutout", length=r(dims[0]), width=r(dims[1]),
                                corner_radius=r(cyls[0].radius), direction=rv(dims[2]), **base)
        if planes and not cyls and not cones and not others:
            names = {3: "triangular", 5: "pentagonal", 6: "hexagonal"}
            return dict(type="polygonal_cutout", sides=len(planes),
                        shape=names.get(len(planes), f"{len(planes)}-sided"), **base)
        n = dict(plane=len(planes), cylinder=len(cyls), cone=len(cones), other=len(others))
        return dict(type="irregular_cutout", boundary_surface_counts=n, **base)

    def _rect_dims(self, planes):
        pairs = []
        used = set()
        for i, a in enumerate(planes):
            for j, b in enumerate(planes):
                if j <= i or i in used or j in used:
                    continue
                if np.dot(a.normal, b.normal) < -0.9999:
                    pairs.append((abs(np.dot(a.origin - b.origin, a.normal)), a.normal))
                    used |= {i, j}
        if len(pairs) != 2 or abs(np.dot(pairs[0][1], pairs[1][1])) > 1e-3:
            return None
        (d0, n0), (d1, n1) = sorted(pairs, key=lambda p: -p[0])
        return d0, d1, canon_dir(n0)

    # -- step 7: contour features ---------------------------------------------------
    def _contour_features(self):
        out = []
        left = [f for f in self.faces if f.role == "unassigned" and f.kind in ("cylinder", "cone")]
        uf = UnionFind()
        for a in left:
            uf.find(a.idx)
            for b in left:
                if b.idx > a.idx and a.concave == b.concave and coaxial(a, b, dist_tol=10 * self.lin_tol) \
                        and min(a.axial[1], b.axial[1]) - max(a.axial[0], b.axial[0]) > -self.lin_tol:
                    uf.union(a.idx, b.idx)
        for grp in uf.groups([f.idx for f in left]):
            fs = [self.F[i] for i in grp]
            f0 = fs[0]
            cover = angular_coverage(fs, f0.axis, f0.origin)
            depth = max(f.axial[1] for f in fs) - min(f.axial[0] for f in fs)
            walls = sorted({self.wall_of[n] for f in fs for n in self.adj[f.idx] if n in self.wall_of})
            if f0.kind == "cone":
                typ = "chamfer_or_cone"
            elif f0.concave:
                typ = "round_notch" if cover < 358 else "round_hole"
            else:
                typ = "corner_round" if abs(depth - self.t) <= self.t_tol else "convex_round"
            fid = f"N{len(out) + 1}"
            for f in fs:
                f.role, f.feature = "contour", fid
            out.append(dict(id=fid, type=typ, radius=r(f0.radius), arc_deg=r(cover, 1), depth=r(depth),
                            axis=rv(f0.axis), axis_point=rv(f0.origin), walls=walls))
        return out

    # -- step 8: unclassified ----------------------------------------------------------
    def _unclassified(self):
        left = [f.idx for f in self.faces if f.role == "unassigned"]
        uf = UnionFind()
        for i in left:
            uf.find(i)
            for j in self.adj[i]:
                if j in left:
                    uf.union(i, j)
        out = []
        for k, grp in enumerate(uf.groups(left)):
            fs = [self.F[i] for i in grp]
            area = sum(f.area for f in fs)
            c = sum(f.centroid * f.area for f in fs) / max(area, 1e-12)
            kinds = defaultdict(int)
            for f in fs:
                kinds[f.kind] += 1
                f.role, f.feature = "unclassified", f"U{k + 1}"
            out.append(dict(id=f"U{k + 1}", hint="form feature (emboss/louver/lance/dimple) or non-uniform region",
                            surface_counts=dict(kinds), area=r(area), center=rv(c), faces=sorted(grp)))
        return out

    # -- step 9: topology ------------------------------------------------------------------
    def _wall_extent(self, w, axis_dir=None):
        side = w["sides"]["A"] or w["sides"]["B"]
        pts = [v3(BRep_Tool.Pnt_s(TopoDS.Vertex(v))) for i in side
               for v in explore(BRepTools.OuterWire_s(self.F[i].face), TopAbs_VERTEX)]
        n = w["normal"]
        if axis_dir is None:      # longest straight outer edge gives the orientation
            best = (0, None)
            for i in side:
                for e in explore(BRepTools.OuterWire_s(self.F[i].face), TopAbs_EDGE):
                    c = BRepAdaptor_Curve(TopoDS.Edge(e))
                    if c.GetType() == GeomAbs_Line:
                        L = c.LastParameter() - c.FirstParameter()
                        if L > best[0]:
                            best = (L, v3(c.Line().Direction()))
            axis_dir = best[1] if best[1] is not None else perp_basis(n)[0]
        a = unit(axis_dir - np.dot(axis_dir, n) * n)
        b = np.cross(n, a)
        pa = [np.dot(p, a) for p in pts]
        pb = [np.dot(p, b) for p in pts]
        if not pts:
            return 0.0, 0.0, a, b
        return max(pa) - min(pa), max(pb) - min(pb), a, b

    def _topology(self, walls, bends):
        if not walls:
            return {}
        base = walls[0]
        top = {base["id"]: "A"}
        parent = {base["id"]: None}
        order, queue = [], [base["id"]]
        while queue:
            wid = queue.pop(0)
            order.append(wid)
            for bid in self.W[wid]["bends"]:
                b = self.B[bid]
                others = [x for x in b["walls"] if x != wid]
                if not others or others[0] in top:
                    continue
                nxt = others[0]
                w_from, w_to = self.W[wid], self.W[nxt]
                if b["inner_faces"]:
                    inner_from = self._side_of(w_from, {n for i in b["inner_faces"] for n in self.adj[i]})
                    inner_to = self._side_of(w_to, {n for i in b["inner_faces"] for n in self.adj[i]})
                else:   # sharp bend: inner side = side not touching the outer round
                    of = self._side_of(w_from, {n for i in b["outer_faces"] for n in self.adj[i]})
                    ot = self._side_of(w_to, {n for i in b["outer_faces"] for n in self.adj[i]})
                    inner_from = {"A": "B", "B": "A"}.get(of)
                    inner_to = {"A": "B", "B": "A"}.get(ot)
                up = inner_from == top[wid]
                flip = {"A": "B", "B": "A"}
                top[nxt] = inner_to if up else flip.get(inner_to, "A")
                b["report"]["direction"] = "up" if up else "down"
                b["report"]["from_wall"], b["report"]["to_wall"] = wid, nxt
                parent[nxt] = (wid, bid)
                queue.append(nxt)
        # wall reports
        for w in walls:
            axis = None
            if w["bends"]:
                axis = self.B[w["bends"][0]]["axis"]
            L, Wd, a, b = self._wall_extent(w, axis)
            side = top.get(w["id"], "A")
            n_top = w["normal"] if side == "A" else -w["normal"]
            w["extent"] = (L, Wd, a, b)
            w["report"] = dict(id=w["id"], role="base" if w is base else "flange", area=r(w["area"]),
                               size=[r(L), r(Wd)], size_axes=[rv(a), rv(b)], top_normal=rv(n_top),
                               bends=w["bends"], face_count=len(w["faces"]),
                               connected=w["id"] in top,
                               parent=parent.get(w["id"])[0] if parent.get(w["id"]) else None)
        unconnected = [w["id"] for w in walls if w["id"] not in top]
        if unconnected:
            self.warnings.append(f"walls not connected to base by bends: {unconnected}")

        # offsets / joggles: wall with two bends of opposite direction, parallel neighbours
        offsets = []
        for w in walls:
            if len(w["bends"]) != 2 or w is base:
                continue
            b1, b2 = (self.B[x] for x in w["bends"])
            d1, d2 = b1["report"].get("direction"), b2["report"].get("direction")
            if not d1 or d1 == d2 or abs(b1["angle"] - b2["angle"]) > 1:
                continue
            w1 = [x for x in b1["walls"] if x != w["id"]]
            w2 = [x for x in b2["walls"] if x != w["id"]]
            if not w1 or not w2:
                continue
            A, B = self.W[w1[0]], self.W[w2[0]]
            if abs(abs(np.dot(A["normal"], B["normal"])) - 1) > 1e-3:
                continue
            fa, fb = self.F[A["faces"][0]], self.F[B["faces"][0]]
            h = abs(np.dot(fa.origin - fb.origin, A["normal"]))
            # convert face-to-face distance into mid-plane offset
            mids = []
            for W_ in (A, B):
                f = self.F[W_["faces"][0]]
                mid = f.origin - f.normal * self.t / 2
                mids.append(np.dot(mid, A["normal"]))
            h = abs(mids[0] - mids[1])
            offsets.append(dict(type="offset" if h > 5 * self.t else "joggle", middle_wall=w["id"],
                                bends=w["bends"], offset_height_mid=r(h), outer_walls=[A["id"], B["id"]]))

        # developed (flat) estimate
        mid_area = sum(w["area"] for w in walls)
        bend_flat = 0.0
        for b in bends:
            th = math.radians(b["angle"])
            bend_flat += th * (b["ri"] + self.k * self.t) * (b["report"]["effective_length"] or 0)
        topo = dict(base_wall=base["id"], wall_tree=self._tree_text(base["id"], parent),
                    offsets=offsets, developed_area_estimate=r(mid_area + bend_flat, 2))
        # flat blank (chain of parallel bends)
        chain = self._flat_blank(walls, bends, parent)
        if chain:
            topo["flat_blank_estimate"] = chain
        return topo

    def _tree_text(self, base, parent):
        children = defaultdict(list)
        for w, p in parent.items():
            if p:
                children[p[0]].append((w, p[1]))
        lines = []

        def rec(w, depth):
            for c, b in children[w]:
                br = self.B[b]["report"]
                lines.append("  " * depth + f"└─ {b} ({br['type']}, {br['angle_deg']}°, "
                                            f"R{br['inner_radius']}, {br.get('direction', '?')}) → {c}")
                rec(c, depth + 1)
        lines.insert(0, f"{base} (base)")
        rec(base, 1)
        return lines

    def _flat_blank(self, walls, bends, parent):
        if not bends:
            if len(walls) == 1:
                L, Wd, *_ = walls[0]["extent"]
                return dict(length=r(L), width=r(Wd), method="single wall")
            return None
        a0 = bends[0]["axis"]
        if any(abs(abs(np.dot(b["axis"], a0)) - 1) > 1e-3 for b in bends):
            return None
        if any(len(w["bends"]) > 2 for w in walls) or len(bends) != len(walls) - 1:
            return None
        total = 0.0
        widths = []
        for w in walls:
            L, Wd, a, b = self._wall_extent(w, a0)
            # extent across the bend axis is the second component
            total += Wd
            widths.append(L)
        ba = sum(b["report"]["bend_allowance"] for b in bends)
        return dict(length=r(total + ba), width=r(max(widths)), method="sum of flange lengths + bend allowances",
                    note="flange lengths measured on the wall faces; assumes straight bend lines")

    # -- summary -------------------------------------------------------------------------
    def _summary(self, walls, bends, collars, cutouts, contour, unclassified, topo):
        s = defaultdict(int)
        s["wall"] = len(walls)
        for b in bends:
            s[b["kind"]] += 1
        s["extruded_hole"] = len(collars)
        for c in cutouts:
            s[c["type"]] += 1
        for c in contour:
            s[c["type"]] += 1
        for o in (topo or {}).get("offsets", []):
            s[o["type"]] += 1
        s["unclassified"] = len(unclassified)
        return {k: v for k, v in s.items() if v}


# ----------------------------------------------------------------------------
# public API
# ----------------------------------------------------------------------------
def read_step(path):
    rd = STEPControl_Reader()
    if rd.ReadFile(str(path)) != IFSelect_RetDone:
        raise IOError(f"cannot read STEP file {path}")
    rd.TransferRoots()
    return rd.OneShape()


def solids_of(shape):
    return [TopoDS.Solid(s) for s in explore(shape, TopAbs_SOLID)]


def recognize_shape(shape, thickness=None, k_factor=0.44, mode="auto"):
    out = []
    for k, solid in enumerate(solids_of(shape)):
        rec = SheetMetalRecognizer(solid, thickness=thickness, k_factor=k_factor, mode=mode)
        res = rec.run()
        res["solid"] = k + 1
        res["_recognizer"] = rec
        out.append(res)
    return out


def recognize_step(path, thickness=None, k_factor=0.44, mode="auto"):
    return recognize_shape(read_step(path), thickness, k_factor, mode)


def load_faces(path):
    """Steps 1-2 only, for the seminar lab: read a STEP file and characterise
    the faces of its first solid. Returns (faces, inside): FaceInfo records and
    a test inside(plane_face, point) -> bool."""
    rec = SheetMetalRecognizer(solids_of(read_step(path))[0])
    return rec.faces, rec._point_on_plane_face
