"""General (surface-type independent) analysis for formed / drawn sheet metal.

The rule set in recognizer.py works on planes and cylinders, which is what a
press-brake part is made of. Stamped and deep-drawn parts are made of
free-form (B-spline) and toroidal skins, so it finds only fragments of them.
This module recognises such parts with rules that do not depend on the
surface type. Everything runs on the face triangulation, so the browser port
(docs/formed.js) does exactly the same.

1. Mesh every face. Exact unit normals at the mesh nodes come from the
   surface (BRepGProp_Face at the node's UV).
2. Skins: from the biggest triangles of every face cast a ray into the
   material (along -normal). A face whose rays leave the material at the
   same depth is a skin face; that depth (area-weighted vote) is t.
3. Sides: the skin faces form two sides of the sheet. Neighbouring skin faces
   are on the same side; a ray goes from one side to the other (2-colouring).
4. Curvature from the Gauss map of each side-A face (its node normals):
   all equal -> flat; normals on a plane (one bending direction) ->
   single-curved, developable; normals spread over an area -> double-curved
   (stretched/drawn, not developable).
5. Regions: adjacent faces of the same class are merged: flat -> walls,
   single-curved with a common axis and radius -> bends (axis, radius and
   angle by a least-squares circle fit), double-curved -> formed regions
   (area, depth from the base wall, minimum radius).
6. Holes: the boundary of side A splits into closed loops; the longest one is
   the outer contour, every other loop is a hole (circle fit -> round hole,
   otherwise a cutout with its length and width).
7. Blank: if formed regions exist the part cannot be unfolded exactly; the
   blank area is estimated from volume / t (constant thickness assumption).
"""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepGProp import BRepGProp, BRepGProp_Face
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE, TopAbs_VERTEX
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt, gp_Vec

# thresholds (shared with docs/formed.js)
RAYS_PER_FACE = 12
SKIN_TOL = 0.10          # |depth - t| <= SKIN_TOL * t
SKIN_SHARE = 0.5         # share of a face's rays that must hit at depth t
FLAT_DEG = 2.0           # max angle between node normals and their mean
SINGLE_RATIO = 0.03      # sqrt(lambda_min / lambda_max) of the normal covariance
AXIS_DEG = 5.0           # bend patches: axes within this angle ...
RADIUS_REL = 0.15        # ... and radii within this fraction are one bend
DEVELOPABLE_SHARE = 0.02  # formed area / side area above this -> not developable


def _r(x, n=3):
    return None if x is None else round(float(x), n)


def _rv(v, n=3):
    return [round(float(a), n) + 0.0 for a in v]


def _unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-300 else v


def _perp_basis(a):
    h = np.array([1.0, 0, 0]) if abs(a[0]) < 0.9 else np.array([0, 1.0, 0])
    x = _unit(np.cross(a, h))
    return x, np.cross(a, x)


def _canon(a):
    for c in a:
        if abs(c) > 1e-9:
            return -a if c < 0 else a
    return a


def _wcov(v, w):
    m = (w[:, None] * v).sum(0) / w.sum()
    d = v - m
    return m, (w[:, None, None] * np.einsum("ij,ik->ijk", d, d)).sum(0) / w.sum()


def _coverage_deg(angles):
    """Angular range (deg) covered by a set of angles (rad): 360 - largest gap."""
    a = np.sort(np.mod(angles, 2 * math.pi))
    if len(a) < 2:
        return 0.0
    gaps = np.diff(np.concatenate([a, [a[0] + 2 * math.pi]]))
    return math.degrees(2 * math.pi - gaps.max())


class _UF:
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
            self.p[max(ra, rb)] = min(ra, rb)

    def groups(self, items):
        g = defaultdict(list)
        for i in items:
            g[self.find(i)].append(i)
        return sorted((sorted(v) for v in g.values()), key=lambda v: v[0])


# ----------------------------------------------------------------------------
class FormedAnalysis:
    def __init__(self, rec):
        self.rec = rec
        self.F = rec.F
        self.adj = rec.adj
        lo, hi = rec.bbox
        self.diag = float(np.linalg.norm(hi - lo))
        self.lin_tol = rec.lin_tol
        self.k = rec.k
        self.warnings = []
        self._mesh()

    # -- 1. mesh -------------------------------------------------------------
    def _mesh(self):
        BRepMesh_IncrementalMesh(self.rec.solid, max(self.diag * 4e-4, 0.005), False, 0.2, False)
        self.M = {}
        for f in self.rec.faces:
            loc = TopLoc_Location()
            tr = BRep_Tool.Triangulation_s(f.face, loc)
            if tr is None or tr.NbTriangles() == 0 or not tr.HasUVNodes():
                continue
            T = loc.Transformation()
            gf = BRepGProp_Face(f.face)
            P, N = [], []
            for i in range(1, tr.NbNodes() + 1):
                p = tr.Node(i).Transformed(T)
                P.append((p.X(), p.Y(), p.Z()))
                uv = tr.UVNode(i)
                q, v = gp_Pnt(), gp_Vec()
                gf.Normal(uv.X(), uv.Y(), q, v)
                m = v.Magnitude()
                N.append((v.X() / m, v.Y() / m, v.Z() / m) if m > 1e-12 else (0.0, 0.0, 0.0))
            P, N = np.array(P), np.array(N)
            I = np.array([[tr.Triangle(i).Value(k) - 1 for k in (1, 2, 3)]
                          for i in range(1, tr.NbTriangles() + 1)])
            self.M[f.idx] = self._mesh_record(P, N, I)

    @staticmethod
    def _mesh_record(P, N, I):
        a, b, c = P[I[:, 0]], P[I[:, 1]], P[I[:, 2]]
        area = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2
        tn = N[I].sum(1)
        tn = tn / np.maximum(np.linalg.norm(tn, axis=1), 1e-300)[:, None]
        w = np.zeros(len(P))                      # node weights = 1/3 of adjacent triangle area
        for k in range(3):
            np.add.at(w, I[:, k], area / 3)
        return dict(P=P, N=N, I=I, a=a, e1=b - a, e2=c - a, area=area, tn=tn, tc=(a + b + c) / 3,
                    w=w, lo=P.min(0), hi=P.max(0))

    # -- 2. rays ----------------------------------------------------------------
    def _cast(self, o, d, lmax):
        """Nearest hit (distance, face idx) of the ray o + s d, 0 < s <= lmax,
        with the faces of the solid; hits on the starting face are ignored."""
        best = (None, None)
        with np.errstate(divide="ignore", invalid="ignore"):
            t1 = (self.LO - o) / d
            t2 = (self.HI - o) / d
        t1 = np.where(np.isnan(t1), -np.inf, t1)
        t2 = np.where(np.isnan(t2), np.inf, t2)
        tmin = np.minimum(t1, t2).max(1)
        tmax = np.maximum(t1, t2).min(1)
        cand = np.nonzero((tmax >= np.maximum(tmin, 0)) & (tmin <= lmax))[0]
        for c in cand:
            idx = self.ids[c]
            if idx == self._from:
                continue
            m = self.M[idx]
            p = np.cross(d, m["e2"])
            det = (m["e1"] * p).sum(1)
            ok = np.abs(det) > 1e-14
            idet = np.where(ok, 1 / np.where(ok, det, 1), 0)
            s = o - m["a"]
            u = (s * p).sum(1) * idet
            q = np.cross(s, m["e1"])
            v = (q @ d) * idet
            w = (m["e2"] * q).sum(1) * idet
            hit = ok & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9) & (w > 1e-9) & (w <= lmax)
            if hit.any():
                k = np.argmin(np.where(hit, w, np.inf))
                if best[0] is None or w[k] < best[0]:
                    best = (float(w[k]), idx)
        return best

    def _rays(self, lmax):
        self.ids = sorted(self.M)
        self.LO = np.array([self.M[i]["lo"] for i in self.ids]) - self.lin_tol
        self.HI = np.array([self.M[i]["hi"] for i in self.ids]) + self.lin_tol
        self.hits = {}
        for idx in self.ids:
            m = self.M[idx]
            order = np.argsort(-m["area"], kind="stable")[:RAYS_PER_FACE]
            self._from = idx
            self.hits[idx] = [self._cast(m["tc"][k], -m["tn"][k], lmax) for k in order]

    def _thickness(self):
        votes = []
        for idx, hs in self.hits.items():
            ds = [d for d, _ in hs if d is not None]
            for d in ds:
                votes.append((d, self.F[idx].area / len(hs)))
        if not votes:
            return None
        votes.sort()
        clusters = []
        for d, w in votes:
            if clusters and d - clusters[-1][2] <= 0.03 * clusters[-1][2]:
                c = clusters[-1]
                c[0] += w
                c[1] += w * d
            else:
                clusters.append([w, w * d, d])
        best = max(clusters, key=lambda c: c[0])
        return best[1] / best[0]

    # -- main ----------------------------------------------------------------------
    def run(self):
        rec = self.rec
        for f in rec.faces:
            f.role, f.feature = "unassigned", None
        # rays only need to reach the far side of the sheet: if the plane rules
        # found a thickness, cast short rays first (much faster)
        hint = rec.user_t or getattr(rec, "t", None)
        t_ray = None
        if hint:
            self._rays(3 * hint)
            t_ray = self._thickness()
            if t_ray is None or abs(t_ray - hint) > 0.03 * hint:
                t_ray = None
        if t_ray is None:
            self._rays(self.diag)
            t_ray = self._thickness()
        t = t_ray
        src = "detected (ray casting)"
        if rec.user_t:
            t, src = float(rec.user_t), "user"
        elif getattr(rec, "t", None) and t_ray and abs(rec.t - t_ray) <= 0.03 * t_ray:
            t, src = rec.t, "detected"             # exact value from parallel planes
        if t is None:
            return dict(is_sheet_metal=False, reason="no constant wall thickness found")
        self.t = t
        rec.t, rec.t_tol = t, max(0.02 * t, 5 * self.lin_tol)
        tol = max(SKIN_TOL * t, 5 * self.lin_tol)
        self.partners = {}
        for idx, hs in self.hits.items():
            good = [j for d, j in hs if d is not None and abs(d - t) <= tol]
            if hs and len(good) >= SKIN_SHARE * len(hs):
                self.partners[idx] = good
        skin = set(self.partners)
        total = sum(f.area for f in rec.faces)
        skin_area = sum(self.F[i].area for i in skin)
        side = self._sides(skin)
        A = sorted(i for i in skin if side[i] == 0)
        B = sorted(i for i in skin if side[i] == 1)
        area_a = sum(self.F[i].area for i in A)
        area_b = sum(self.F[i].area for i in B)
        dims = sorted(rec.bbox[1] - rec.bbox[0])
        is_sm = skin_area / total > 0.7 and bool(A) and bool(B) and not t > 0.2 * dims[1]
        out = dict(thickness=_r(t, 4), thickness_source=src, analysis="formed",
                   skin_area_ratio=_r(skin_area / total), is_sheet_metal=bool(is_sm))
        if not is_sm:
            out["reason"] = "faces do not pair up into two skins at a constant distance"
            return out

        self.A, self.side = set(A), side
        cls = {i: self._classify(i) for i in A}
        regions = self._regions(A, cls)
        walls = [g for g in regions if g["kind"] == "wall"]
        bends = [g for g in regions if g["kind"] == "bend"]
        formed = [g for g in regions if g["kind"] == "formed"]
        collars = [g for g in regions if g["kind"] == "collar"]
        self._name(walls, "W")
        self._name(bends, "B")
        self._name(formed, "F")
        self._name(collars, "X")
        for g in regions:
            g["nbrs"] = sorted(regions[j]["id"] for j in g["nb_idx"])
        cands = walls[:1] + formed[:1]
        base = max(cands, key=lambda g: g["area"]) if cands else None
        P, N, w = self._nodes(A)
        self.draw_dir = _canon(_unit((w[:, None] * N).sum(0)))
        self._assign_roles(regions, B)
        for g in regions:
            g["report"] = self._report(g, base)
        holes = self._holes()
        contour = rec._contour_features_formed(self.region_of)
        unclassified = self._leftovers(t)

        # graph: walls / formed regions joined through bends or directly
        rid = {g["id"]: g for g in regions}
        nb = defaultdict(set)
        for g in regions:
            for h in g["nbrs"]:
                nb[g["id"]].add(h)
        for b in bends:
            b["report"]["connects"] = sorted(h for h in b["nbrs"] if rid[h]["kind"] != "bend")
            if not b["report"]["connects"]:
                self.warnings.append(f"{b['id']}: touches no wall or formed region")
        tree, reached = self._tree(base, regions, nb) if base else ([], set())
        for w in walls:
            w["report"]["bends"] = sorted(h for h in w["nbrs"] if rid[h]["kind"] == "bend")
            w["report"]["connected"] = w["id"] in reached
        for f_ in formed:
            f_["report"]["connects"] = sorted(h for h in f_["nbrs"] if rid[h]["kind"] != "formed")

        formed_area = sum(g["area"] for g in formed)
        developable = formed_area <= DEVELOPABLE_SHARE * area_a
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(rec.solid, props)
        vol = props.Mass()
        topo = dict(base_wall=base["id"] if base else None, wall_tree=tree, offsets=[],
                    draw_direction=_rv(self.draw_dir), draw_depth=_r(float(np.ptp(P @ self.draw_dir))),
                    merged_transition_patches=self.absorbed,
                    developed_area_estimate=_r(vol / t, 2), developable=developable,
                    side_areas=[_r(area_a, 1), _r(area_b, 1)])
        if developable:
            topo["blank_note"] = ("all skin regions are flat or single-curved: the part can be unfolded; "
                                  "blank area = volume / t")
        else:
            topo["blank_note"] = (f"{len(formed)} double-curved (stretched/drawn) region(s), "
                                  f"{100 * formed_area / area_a:.0f}% of the sheet: the part cannot be "
                                  "unfolded exactly. Blank area estimated from volume / t (constant "
                                  "thickness); a real blank needs forming simulation or trials.")
            self.warnings.append("not developable: no exact flat pattern")
        process = "bent (press brake)" if developable else "stamped / drawn"
        summary = defaultdict(int)
        summary["wall"] = len(walls)
        for b in bends:
            summary[b["report"]["type"]] += 1
        summary["formed_region"] = len(formed)
        summary["extruded_hole"] = len(collars)
        for c in holes:
            summary[c["type"]] += 1
        for c in contour:
            summary[c["type"]] += 1
        summary["unclassified"] = len(unclassified)
        out.update(
            process=process,
            sheet_area_ratio=_r(skin_area / total),
            walls=[g["report"] for g in walls],
            bends=[g["report"] for g in bends],
            formed_regions=[g["report"] for g in formed],
            extruded_holes=[g["report"] for g in collars],
            cutouts=holes,
            contour_features=contour,
            unclassified_features=unclassified,
            topology=topo,
            summary={k: v for k, v in summary.items() if v},
            warnings=self.warnings,
        )
        return out

    # -- 3. sides ------------------------------------------------------------------
    def _sides(self, skin):
        side = {}
        conflicts = 0
        for st in sorted(skin, key=lambda i: (-round(self.F[i].area, 6), i)):
            if st in side:
                continue
            side[st] = 0
            stack = [st]
            while stack:
                i = stack.pop()
                for j in sorted(self.adj[i]):
                    if j in skin:
                        if j not in side:
                            side[j] = side[i]
                            stack.append(j)
                        elif side[j] != side[i]:
                            conflicts += 1
                for j in self.partners[i]:
                    if j in skin:
                        if j not in side:
                            side[j] = 1 - side[i]
                            stack.append(j)
                        elif side[j] == side[i]:
                            conflicts += 1
        if conflicts:
            self.warnings.append(f"{conflicts} side conflicts between skin faces (hem or touching layers?)")
        return side

    # -- 4. curvature class --------------------------------------------------------------
    def _classify(self, i):
        m = self.M[i]
        n, w = m["N"], m["w"]
        mean = _unit((w[:, None] * n).sum(0))
        spread = math.degrees(math.acos(min(1.0, float(np.min(n @ mean)))))
        if spread <= FLAT_DEG:
            return "flat"
        _, C = _wcov(n, w)
        ev = np.linalg.eigvalsh(C)
        return "single" if ev[0] <= SINGLE_RATIO ** 2 * ev[2] else "double"

    # -- 5. regions ------------------------------------------------------------------------
    def _nodes(self, ids):
        P = np.concatenate([self.M[i]["P"] for i in ids])
        N = np.concatenate([self.M[i]["N"] for i in ids])
        w = np.concatenate([self.M[i]["w"] for i in ids])
        return P, N, w

    def _bend_fit(self, ids):
        P, N, w = self._nodes(ids)
        _, C = _wcov(N, w)
        ev, evec = np.linalg.eigh(C)
        axis = _canon(evec[:, 0])
        x, y = _perp_basis(axis)
        p2 = np.c_[P @ x, P @ y]
        n2 = np.c_[N @ x, N @ y]
        # p = c + rho * n  (rho > 0: centre behind the surface -> convex)
        rows = np.zeros((2 * len(P), 3))
        rows[0::2, 0] = 1
        rows[1::2, 1] = 1
        rows[0::2, 2] = n2[:, 0]
        rows[1::2, 2] = n2[:, 1]
        sw = np.sqrt(np.repeat(w, 2))
        sol = np.linalg.lstsq(rows * sw[:, None], p2.reshape(-1) * sw, rcond=None)[0]
        cx, cy, rho = sol
        ang = np.arctan2(n2[:, 1], n2[:, 0])
        cover = _coverage_deg(ang)
        s = P @ axis
        origin = cx * x + cy * y + float((w * s).sum() / w.sum()) * axis
        return dict(axis=axis, origin=origin, rho=float(rho), angle=cover, axial=(float(s.min()), float(s.max())))

    def _regions(self, A, cls):
        uf = _UF()
        fit = {i: self._bend_fit([i]) for i in A if cls[i] == "single"}
        mean_n = {}
        for i in A:
            m = self.M[i]
            mean_n[i] = _unit((m["w"][:, None] * m["N"]).sum(0))
        for i in A:
            uf.find(i)
            for j in self.adj[i]:
                if j not in self.A or j <= i or cls[i] != cls[j]:
                    continue
                if cls[i] == "flat" and mean_n[i] @ mean_n[j] < math.cos(math.radians(FLAT_DEG)):
                    continue
                if cls[i] == "single":
                    a, b = fit[i], fit[j]
                    if abs(a["axis"] @ b["axis"]) < math.cos(math.radians(AXIS_DEG)) \
                            or a["rho"] * b["rho"] < 0 \
                            or abs(abs(a["rho"]) - abs(b["rho"])) > RADIUS_REL * max(abs(a["rho"]), abs(b["rho"])):
                        continue
                uf.union(i, j)
        groups = uf.groups(A)
        kind_of = {"flat": "wall", "single": "bend", "double": "formed"}
        regions = [dict(faces=g, kind=kind_of[cls[g[0]]]) for g in groups]

        def link():
            owner = {i: k for k, g in enumerate(regions) for i in g["faces"]}
            for k, g in enumerate(regions):
                g["nb_idx"] = sorted({owner[j] for i in g["faces"] for j in self.adj[i]
                                      if j in owner and owner[j] != k})
            return owner

        link()
        for g in regions:
            if g["kind"] == "bend":
                g.update(self._bend_fit(g["faces"]))
                if g["angle"] >= 340:          # closed ring (mesh sampling leaves a small gap)
                    # a collar has a free lip (one neighbour); a ring joined at both
                    # ends is the wall of a drawn cup
                    g["kind"] = "collar" if len(g["nb_idx"]) <= 1 else "formed"
        # a curved strip that only touches formed regions belongs to them
        changed = True
        while changed:
            changed = False
            link()
            for k, g in enumerate(regions):
                if g["kind"] != "bend" or not g["nb_idx"]:
                    continue
                if all(regions[j]["kind"] == "formed" for j in g["nb_idx"]):
                    g["kind"] = "formed"
                    changed = True
            # merge touching formed regions
            uf2 = _UF()
            for k, g in enumerate(regions):
                uf2.find(k)
                if g["kind"] == "formed":
                    for j in g["nb_idx"]:
                        if regions[j]["kind"] == "formed":
                            uf2.union(k, j)
            merged = []
            for grp in uf2.groups(range(len(regions))):
                if len(grp) > 1:
                    changed = True
                faces = sorted(i for k in grp for i in regions[k]["faces"])
                merged.append(dict(regions[grp[0]], faces=faces))
            regions = merged
        for g in regions:
            g["area"] = sum(self.F[i].area for i in g["faces"])
        regions = self._absorb_small(regions, link)
        regions.sort(key=lambda g: (-round(g["area"], 4), g["faces"][0]))
        link()
        return regions

    def _small(self, g):
        """Narrow transition patches (smaller than the sheet is thick) are
        not features of their own."""
        t = self.t
        if g["kind"] == "wall":
            return g["area"] < 4 * t * t or min(self._extent(g["faces"])) < t
        if g["kind"] == "bend":
            th = math.radians(g["angle"])
            return g["area"] < 4 * t * t or th < 1e-9 or g["area"] / (abs(g["rho"]) * th) < t
        return False

    def _extent(self, ids):
        P, N, w = self._nodes(ids)
        n = _unit((w[:, None] * N).sum(0))
        x, y = _perp_basis(n)
        _, C = _wcov(np.c_[P @ x, P @ y], w)
        ev, evec = np.linalg.eigh(C)
        a = _unit(evec[0, 1] * x + evec[1, 1] * y)
        return float(np.ptp(P @ a)), float(np.ptp(P @ np.cross(n, a)))

    def _absorb_small(self, regions, link):
        prio = {"formed": 0, "wall": 1, "bend": 2, "collar": 3}
        self.absorbed = 0
        while True:
            link()
            cand = sorted((k for k, g in enumerate(regions) if g["nb_idx"] and self._small(g)),
                          key=lambda k: (regions[k]["area"], regions[k]["faces"][0]))
            if not cand:
                return regions
            k = cand[0]
            g = regions[k]
            j = min(g["nb_idx"], key=lambda j: (prio[regions[j]["kind"]], -regions[j]["area"], j))
            h = regions[j]
            h["faces"] = sorted(h["faces"] + g["faces"])
            h["area"] += g["area"]
            if h["kind"] in ("bend", "collar"):
                h.update(self._bend_fit(h["faces"]))
            del regions[k]
            self.absorbed += 1

    def _name(self, regs, prefix):
        for k, g in enumerate(regs):
            g["id"] = f"{prefix}{k + 1}"

    def _report(self, g, base):
        t = self.t
        P, N, w = self._nodes(g["faces"])
        mean_n = _unit((w[:, None] * N).sum(0))
        ctr = (w[:, None] * P).sum(0) / w.sum()
        if g["kind"] == "wall":
            x, y = _perp_basis(mean_n)
            _, C = _wcov(np.c_[P @ x, P @ y], w)
            ev, evec = np.linalg.eigh(C)
            a = _unit(evec[0, 1] * x + evec[1, 1] * y)
            b = np.cross(mean_n, a)
            L, W = np.ptp(P @ a), np.ptp(P @ b)
            return dict(id=g["id"], role="base" if g is base else "flange", area=_r(g["area"]),
                        size=[_r(L), _r(W)], size_axes=[_rv(a), _rv(b)], normal=_rv(mean_n),
                        center=_rv(ctr), face_count=len(g["faces"]))
        if g["kind"] in ("bend", "collar"):
            rho = abs(g["rho"])
            convex = g["rho"] > 0
            ri = rho - t if convex else rho
            ro = ri + t
            th = math.radians(g["angle"])
            if g["kind"] == "collar":
                return dict(id=g["id"], type="extruded_hole", inner_diameter=_r(2 * ri),
                            outer_diameter=_r(2 * ro), overall_height=_r(g["axial"][1] - g["axial"][0]),
                            axis=_rv(g["axis"]), axis_point=_rv(g["origin"]))
            length = g["area"] / (rho * th) if th > 1e-9 else 0.0
            ba = th * (ri + self.k * t)
            ossb = (ri + t) * math.tan(th / 2) if g["angle"] < 175 else None
            return dict(id=g["id"], type="hem" if g["angle"] >= 170 else "bend", angle_deg=_r(g["angle"], 1),
                        inner_radius=_r(ri, 2), outer_radius=_r(ro, 2), radius_to_thickness=_r(ri / t, 2),
                        length=_r(length), effective_length=_r(length), axis_direction=_rv(g["axis"]),
                        axis_point=_rv(g["origin"]), bend_allowance=_r(ba), outside_setback=_r(ossb),
                        bend_deduction=_r(2 * ossb - ba) if ossb is not None else None,
                        fitted_surface="cylinder" if all(self.F[i].kind == "cylinder" for i in g["faces"])
                        else "free-form (B-spline)")
        # formed region
        ks = []
        both = [i for i, gid in self.region_of.items() if gid == g["id"] and i in self.M]
        for i in sorted(both):
            m = self.M[i]
            for a_, b_ in ((0, 1), (1, 2), (2, 0)):
                ia, ib = m["I"][:, a_], m["I"][:, b_]
                dp = np.linalg.norm(m["P"][ia] - m["P"][ib], axis=1)
                dn = np.linalg.norm(m["N"][ia] - m["N"][ib], axis=1)
                ok = dp > 1e-3 * t
                ks.append(dn[ok] / dp[ok])
        ks = np.concatenate(ks) if ks else np.zeros(1)
        kmax = float(np.percentile(ks, 98)) if len(ks) else 0.0
        spread = math.degrees(math.acos(min(1.0, float(np.min(N @ mean_n)))))
        rep = dict(id=g["id"], type="drawn_region", area=_r(g["area"]), center=_rv(ctr),
                   min_radius=_r(1 / kmax, 2) if kmax > 1e-9 else None,
                   normal_spread_deg=_r(spread, 1), face_count=len(g["faces"]),
                   surface_counts=dict(sorted(_count(self.F[i].kind for i in g["faces"]).items())))
        rep["depth"] = _r(float(np.ptp(P @ self.draw_dir)))
        if g is base:
            rep["role"] = "base"
        return rep

    def _assign_roles(self, regions, B):
        self.region_of = {}
        for g in regions:
            kind = g["kind"]
            for i in g["faces"]:
                self.region_of[i] = g["id"]
                if kind == "bend":
                    role = "bend_outer" if g["rho"] > 0 else "bend_inner"
                else:
                    role = {"wall": "wall", "formed": "formed", "collar": "collar"}[kind]
                self.F[i].role, self.F[i].feature = role, g["id"]
        rid = {g["id"]: g for g in regions}
        for i in B:                     # other side: follow the rays to side A
            votes = defaultdict(int)
            for j in self.partners[i]:
                if j in self.region_of:
                    votes[self.region_of[j]] += 1
            if not votes:
                continue
            gid = max(sorted(votes), key=lambda k: votes[k])
            g = rid[gid]
            self.region_of[i] = gid
            if g["kind"] == "bend":
                role = "bend_inner" if g["rho"] > 0 else "bend_outer"
            else:
                role = {"wall": "wall", "formed": "formed", "collar": "collar"}[g["kind"]]
            self.F[i].role, self.F[i].feature = role, gid

    # -- 6. holes -----------------------------------------------------------------------------
    def _holes(self):
        rec = self.rec
        edges = {}                        # edge index -> edge, for boundary edges of side A
        for i in sorted(self.A):
            for e in _explore(self.F[i].face, TopAbs_EDGE):
                fs = rec.edge_faces(e)
                if all(j in self.A for j in fs) or BRep_Tool.Degenerated_s(TopoDS.Edge(e)):
                    continue
                k = rec.emap.FindIndex(e)
                edges[k] = TopoDS.Edge(e)
        vmap = {}
        uf = _UF()
        for k, e in edges.items():
            uf.find(k)
            for v in _explore(e, TopAbs_VERTEX):
                h = rec.vertex_index(v)
                if h in vmap:
                    uf.union(vmap[h], k)
                vmap[h] = k
        loops = []
        for grp in uf.groups(sorted(edges)):
            pts, perim, side_faces = [], 0.0, set()
            for k in grp:
                e = edges[k]
                c = BRepAdaptor_Curve(e)
                u0, u1 = c.FirstParameter(), c.LastParameter()
                for s in range(9):
                    p = c.Value(u0 + (u1 - u0) * s / 8)
                    pts.append((p.X(), p.Y(), p.Z()))
                props = GProp_GProps()
                BRepGProp.LinearProperties_s(e, props)
                perim += props.Mass()
                side_faces |= {j for j in rec.edge_faces(e) if j not in self.A}
            loops.append(dict(edges=grp, pts=np.array(pts), perim=perim, faces=side_faces))
        if not loops:
            return []
        loops.sort(key=lambda L: -L["perim"])
        holes = []
        for L in loops[1:]:              # loops[0] is the outer contour
            holes.append(self._hole(L))
        holes.sort(key=lambda h: tuple(round(c, 1) for c in h["center"]))
        for k, h in enumerate(holes):
            h["id"] = f"C{k + 1}"
            for j in h.pop("_faces"):
                self.F[j].role, self.F[j].feature = "cutout", h["id"]
        return holes

    def _hole(self, L):
        P = L["pts"]
        ctr = P.mean(0)
        _, C = _wcov(P, np.ones(len(P)))
        ev, evec = np.linalg.eigh(C)
        n = _canon(evec[:, 0])
        x, y = evec[:, 2], evec[:, 1]
        q = np.c_[(P - ctr) @ x, (P - ctr) @ y]
        # algebraic circle fit x^2 + y^2 + D x + E y + F = 0
        Am = np.c_[q, np.ones(len(q))]
        D, E, Fc = np.linalg.lstsq(Am, -(q ** 2).sum(1), rcond=None)[0]
        cx, cy = -D / 2, -E / 2
        rad = math.sqrt(max(cx * cx + cy * cy - Fc, 0.0))
        dev = np.abs(np.hypot(q[:, 0] - cx, q[:, 1] - cy) - rad)
        rim = float(np.ptp((P - ctr) @ n))
        faces = self._flood_edge_faces(L["faces"])
        on = defaultdict(int)
        for k in L["edges"]:
            for j in self.rec.edge_faces(self._edge(k)):
                if j in self.A:
                    on[self.region_of.get(j)] += 1
        region = max(sorted(on, key=str), key=lambda r_: on[r_]) if on else None
        base = dict(perimeter=_r(L["perim"]), center=_rv(ctr + cx * x + cy * y), normal=_rv(n),
                    wall=region, through=True, rim_height=_r(rim), _faces=sorted(faces))
        if rad > 0 and dev.max() <= max(0.02 * rad, 0.05 * self.t) and abs(2 * math.pi * rad - L["perim"]) <= 0.03 * L["perim"]:
            return dict(type="round_hole", diameter=_r(2 * rad), **base)
        return dict(type="cutout", length=_r(np.ptp(q[:, 0])), width=_r(np.ptp(q[:, 1])), **base)

    def _edge(self, k):
        return TopoDS.Edge(self.rec.emap.FindKey(k))

    def _flood_edge_faces(self, seeds):
        """Faces of a hole wall: non-skin faces reachable from the loop."""
        out = {i for i in seeds if i not in self.partners}
        stack = list(out)
        while stack:
            i = stack.pop()
            for j in self.adj[i]:
                if j not in out and j not in self.partners and self.F[j].role == "unassigned":
                    out.add(j)
                    stack.append(j)
        return out

    def _leftovers(self, t):
        """Non-skin faces should be narrow thickness (edge) faces; wide ones
        mean the wall thickness is not constant there."""
        out = []
        left = [f for f in self.rec.faces if f.role == "unassigned"]
        for f in left:
            f.role = "edge"
        wide = []
        for f in left:
            m = self.M.get(f.idx)
            if m is None:
                continue
            ext = float(np.linalg.norm(m["hi"] - m["lo"]))
            if ext > 0 and f.area / ext > 2.5 * t:
                wide.append(f.idx)
        uf = _UF()
        for i in wide:
            uf.find(i)
            for j in self.adj[i]:
                if j in wide:
                    uf.union(i, j)
        for k, grp in enumerate(uf.groups(wide)):
            area = sum(self.F[i].area for i in grp)
            c = sum(self.F[i].centroid * self.F[i].area for i in grp) / area
            for i in grp:
                self.F[i].role, self.F[i].feature = "unclassified", f"U{k + 1}"
            out.append(dict(id=f"U{k + 1}", hint="thickness is not constant here (ironed, coined or solid block?)",
                            surface_counts=dict(sorted(_count(self.F[i].kind for i in grp).items())),
                            area=_r(area), center=_rv(c), faces=grp))
        return out

    def _tree(self, base, regions, nb):
        rid = {g["id"]: g for g in regions}
        seen = {base["id"]}
        reached = {base["id"]}

        def label(h):
            g = rid[h]
            r_ = g["report"]
            if g["kind"] == "bend":
                return f"{h} (bend, {r_['angle_deg']}°, R{r_['inner_radius']})"
            if g["kind"] == "formed":
                return f"{h} (drawn region, {r_['area']:.0f} mm², depth {r_['depth']:.1f})"
            if g["kind"] == "collar":
                return f"{h} (extruded hole)"
            return h

        lines = [label(base["id"]).replace(")", ", base)", 1) if base["kind"] == "formed" else f"{base['id']} (base)"]

        def rec_(h, depth):
            for j in sorted(nb[h], key=lambda s: (s[0], int(s[1:]))):
                if j in seen:
                    continue
                seen.add(j)
                if rid[j]["kind"] in ("wall", "formed"):
                    reached.add(j)
                lines.append("  " * depth + "└─ " + label(j))
                rec_(j, depth + 1)
        rec_(base["id"], 1)
        return lines, reached


def _count(it):
    d = defaultdict(int)
    for x in it:
        d[x] += 1
    return d


def _explore(shape, kind):
    from OCP.TopExp import TopExp_Explorer
    ex = TopExp_Explorer(shape, kind)
    while ex.More():
        yield ex.Current()
        ex.Next()
