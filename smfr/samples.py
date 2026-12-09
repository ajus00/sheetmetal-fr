"""Generate synthetic sheet metal parts as STEP files with known features.

A part is described by a 2D centre-line made of straight flanges and bends.
The profile is thickened, extruded across its width, and cut with
holes, slots, rectangular cutouts, countersinks and edge notches.
The results serve as ground truth for the recognizer.
"""
from __future__ import annotations

import math
import os

import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace,
                                BRepBuilderAPI_MakeWire, BRepBuilderAPI_Transform)
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
from OCP.BRepPrimAPI import (BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone,
                             BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism, BRepPrimAPI_MakeRevol)
from OCP.GC import GC_MakeArcOfCircle, GC_MakeSegment
from OCP.gp import gp_Ax1, gp_Ax2, gp_Ax3, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.IFSelect import IFSelect_RetDone
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GeomAbs import GeomAbs_Line


def _p3(p2):
    """Map profile coordinates (x, z) to 3D; the part is extruded along +Y."""
    return gp_Pnt(float(p2[0]), 0.0, float(p2[1]))


def _rot(v, a):
    c, s = math.cos(a), math.sin(a)
    return np.array([c * v[0] - s * v[1], s * v[0] + c * v[1]])


class SheetPart:
    """Profile-based sheet metal part builder.

    segments: list of ("flange", length) and ("bend", angle_deg, inner_radius).
    A positive bend angle turns left (towards +normal of the current flange).
    """

    def __init__(self, segments, thickness, width, revolve=False):
        self.t = thickness
        self.w = width
        self.revolve = revolve
        self.flanges = []          # local frames of every flange
        self.shape = self._build(segments)

    def _build(self, segments):
        t = self.t
        p = np.array([0.0, 0.0])
        d = np.array([1.0, 0.0])
        left, right = [], []       # edges on +normal / -normal side
        for seg in segments:
            n = np.array([-d[1], d[0]])
            if seg[0] == "flange":
                L = seg[1]
                q = p + d * L
                self.flanges.append(dict(start=p.copy(), d=d.copy(), n=n.copy(), length=L))
                for s, lst in ((1, left), (-1, right)):
                    a, b = p + s * n * t / 2, q + s * n * t / 2
                    lst.append(GC_MakeSegment(_p3(a), _p3(b)).Value())
                p = q
            else:
                ang = math.radians(seg[1])
                r = seg[2]
                rm = r + t / 2
                sgn = 1 if ang > 0 else -1
                c = p + sgn * n * rm
                q = c + _rot(p - c, ang)
                d2 = _rot(d, ang)
                n2 = np.array([-d2[1], d2[0]])
                for s, lst in ((1, left), (-1, right)):
                    if s == sgn and r == 0:      # sharp inner corner: no inner arc
                        continue
                    a = p + s * n * t / 2
                    b = q + s * n2 * t / 2
                    m = c + _rot(a - c, ang / 2)
                    lst.append(GC_MakeArcOfCircle(_p3(a), _p3(m), _p3(b)).Value())
                p, d = q, d2
        mw = BRepBuilderAPI_MakeWire()
        edges = [BRepBuilderAPI_MakeEdge(c).Edge() for c in left]
        # end cap, right side (reversed order), start cap
        first_l, last_l = left[0], left[-1]
        first_r, last_r = right[0], right[-1]
        edges.append(BRepBuilderAPI_MakeEdge(GC_MakeSegment(last_l.EndPoint(), last_r.EndPoint()).Value()).Edge())
        edges += [BRepBuilderAPI_MakeEdge(c).Edge() for c in reversed(right)]
        edges.append(BRepBuilderAPI_MakeEdge(GC_MakeSegment(first_r.StartPoint(), first_l.StartPoint()).Value()).Edge())
        for e in edges:
            mw.Add(e)
        face = BRepBuilderAPI_MakeFace(mw.Wire()).Face()
        if self.revolve:            # turn the profile about the vertical line through its end
            self.axis_x = float(p[0])
            ax = gp_Ax1(gp_Pnt(self.axis_x, 0, 0), gp_Dir(0, 0, 1))
            return BRepPrimAPI_MakeRevol(face, ax).Shape()
        return BRepPrimAPI_MakePrism(face, gp_Vec(0, self.w, 0)).Shape()

    # -- placement helpers -------------------------------------------------
    def _place(self, tool, flange, s, y, angle_deg=0.0):
        """Move a tool built around the origin (Z = sheet normal, X = along
        flange) to position s (along flange) / y (across width) on a flange."""
        f = self.flanges[flange]
        c2 = f["start"] + f["d"] * s
        origin = gp_Pnt(c2[0], y, c2[1])
        dx = _rot(f["d"], 0)
        n3 = gp_Dir(f["n"][0], 0, f["n"][1])
        x3 = gp_Dir(dx[0], 0, dx[1])
        rot = gp_Trsf()
        rot.SetRotation(gp_Ax3().Axis(), math.radians(angle_deg))
        tool = BRepBuilderAPI_Transform(tool, rot).Shape()
        tr = gp_Trsf()
        tr.SetDisplacement(gp_Ax3(), gp_Ax3(origin, n3, x3))
        return BRepBuilderAPI_Transform(tool, tr).Shape()

    def _cut(self, tool):
        self.shape = BRepAlgoAPI_Cut(self.shape, tool).Shape()

    # -- features ------------------------------------------------------------
    def hole(self, flange, s, y, dia):
        t = self.t
        tool = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -t), gp_Dir(0, 0, 1)), dia / 2, 2 * t).Shape()
        self._cut(self._place(tool, flange, s, y))

    def countersink(self, flange, s, y, dia, cs_dia, angle_deg=90.0):
        t = self.t
        e = 0.2 * t
        half = math.radians(angle_deg / 2)
        r1 = cs_dia / 2 + e * math.tan(half)
        h = (r1 - dia / 2) / math.tan(half)
        cyl = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -t), gp_Dir(0, 0, 1)), dia / 2, 2 * t).Shape()
        cone = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, t / 2 + e), gp_Dir(0, 0, -1)), r1, dia / 2, h).Shape()
        self._cut(self._place(BRepAlgoAPI_Fuse(cyl, cone).Shape(), flange, s, y))

    def slot(self, flange, s, y, length, width, angle_deg=0.0):
        t = self.t
        a = length - width
        box = BRepPrimAPI_MakeBox(gp_Pnt(-a / 2, -width / 2, -t), a, width, 2 * t).Shape()
        tool = box
        for x in (-a / 2, a / 2):
            cyl = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, 0, -t), gp_Dir(0, 0, 1)), width / 2, 2 * t).Shape()
            tool = BRepAlgoAPI_Fuse(tool, cyl).Shape()
        self._cut(self._place(tool, flange, s, y, angle_deg))

    def rect_cutout(self, flange, s, y, a, b, angle_deg=0.0):
        t = self.t
        box = BRepPrimAPI_MakeBox(gp_Pnt(-a / 2, -b / 2, -t), a, b, 2 * t).Shape()
        self._cut(self._place(box, flange, s, y, angle_deg))

    def rounded_rect_cutout(self, flange, s, y, a, b, rc):
        t = self.t
        tool = BRepPrimAPI_MakeBox(gp_Pnt(-a / 2 + rc, -b / 2, -t), a - 2 * rc, b, 2 * t).Shape()
        tool = BRepAlgoAPI_Fuse(tool, BRepPrimAPI_MakeBox(gp_Pnt(-a / 2, -b / 2 + rc, -t), a, b - 2 * rc, 2 * t).Shape()).Shape()
        for x in (-a / 2 + rc, a / 2 - rc):
            for yy in (-b / 2 + rc, b / 2 - rc):
                cyl = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, yy, -t), gp_Dir(0, 0, 1)), rc, 2 * t).Shape()
                tool = BRepAlgoAPI_Fuse(tool, cyl).Shape()
        self._cut(self._place(tool, flange, s, y))

    def triangle_cutout(self, flange, s, y, size):
        t = self.t
        pts = [gp_Pnt(-size / 2, -size / 3, -t), gp_Pnt(size / 2, -size / 3, -t), gp_Pnt(0, 2 * size / 3, -t)]
        mw = BRepBuilderAPI_MakeWire()
        for i in range(3):
            mw.Add(BRepBuilderAPI_MakeEdge(GC_MakeSegment(pts[i], pts[(i + 1) % 3]).Value()).Edge())
        tool = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(mw.Wire()).Face(), gp_Vec(0, 0, 2 * t)).Shape()
        self._cut(self._place(tool, flange, s, y))

    def extruded_hole(self, flange, s, y, inner_dia, height):
        """Collar: tube of wall thickness t standing on the +normal side."""
        t = self.t
        ri = inner_dia / 2
        tube = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, t / 2 - 1e-3), gp_Dir(0, 0, 1)), ri + t, height).Shape()
        self.shape = BRepAlgoAPI_Fuse(self.shape, self._place(tube, flange, s, y)).Shape()
        hole = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -t), gp_Dir(0, 0, 1)), ri, height + 3 * t).Shape()
        self._cut(self._place(hole, flange, s, y))

    def round_corners(self, radius):
        """Fillet the edges running through the thickness (plate corners)."""
        mk = BRepFilletAPI_MakeFillet(self.shape)
        exp = TopExp_Explorer(self.shape, TopAbs_EDGE)
        seen = []
        while exp.More():
            e = TopoDS.Edge(exp.Current())
            exp.Next()
            c = BRepAdaptor_Curve(e)
            if c.GetType() != GeomAbs_Line:
                continue
            d = c.Line().Direction()
            length = c.LastParameter() - c.FirstParameter()
            if abs(abs(d.Z()) - 1) < 1e-6 and abs(length - self.t) < 1e-6:
                if not any(e.IsSame(x) for x in seen):
                    seen.append(e)
                    mk.Add(radius, e)
        self.shape = mk.Shape()

    def finish(self):
        u = ShapeUpgrade_UnifySameDomain(self.shape, True, True, True)
        u.Build()
        self.shape = u.Shape()
        return self.shape


def write_step(shape, path):
    w = STEPControl_Writer()
    w.Transfer(shape, STEPControl_AsIs)
    if w.Write(path) != IFSelect_RetDone:
        raise RuntimeError(f"could not write {path}")


def build_samples():
    """Return {name: (shape, ground_truth)}."""
    out = {}

    # 1. Flat plate with every interior cutout type and rounded corners
    p = SheetPart([("flange", 120)], thickness=2.0, width=80)
    p.round_corners(5.0)
    p.hole(0, 15, 15, 6.0)
    p.hole(0, 15, 65, 6.0)
    p.countersink(0, 105, 15, 5.0, 8.0, 90)
    p.slot(0, 60, 20, 30, 8)
    p.rect_cutout(0, 60, 55, 25, 15)
    p.slot(0, 100, 55, 20, 6, angle_deg=90)
    out["flat_plate"] = (p.finish(), dict(thickness=2.0, bends=0, round_holes=3, countersinks=1,
                                          slots=2, rect_cutouts=1, corner_rounds=4))

    # 2. L-bracket, 90 deg bend, holes in both flanges
    p = SheetPart([("flange", 50), ("bend", 90, 2.0), ("flange", 40)], thickness=2.0, width=60)
    for y in (15, 45):
        p.hole(0, 25, y, 6.5)
        p.hole(1, 22, y, 6.5)
    out["l_bracket"] = (p.finish(), dict(thickness=2.0, bends=1, bend_angles=[90], inner_radius=2.0,
                                         round_holes=4, flat_length=50 + 40 + math.pi / 2 * (2 + 0.44 * 2)))

    # 3. U-channel with a slot and a cutout in the base
    p = SheetPart([("flange", 30), ("bend", 90, 3.0), ("flange", 80), ("bend", 90, 3.0), ("flange", 30)],
                  thickness=1.5, width=100)
    p.slot(1, 40, 30, 40, 10)
    p.rect_cutout(1, 40, 75, 30, 20)
    p.hole(0, 15, 50, 5.0)
    p.hole(2, 15, 50, 5.0)
    out["u_channel"] = (p.finish(), dict(thickness=1.5, bends=2, bend_angles=[90, 90], inner_radius=3.0,
                                         round_holes=2, slots=1, rect_cutouts=1))

    # 4. Z-bracket (opposite bends) with a semicircular edge notch
    p = SheetPart([("flange", 40), ("bend", 90, 1.5), ("flange", 30), ("bend", -90, 1.5), ("flange", 40)],
                  thickness=1.5, width=50)
    p.hole(0, 20, 25, 5.0)
    p.hole(2, 20, 25, 5.0)
    p.hole(2, 40, 25, 10.0)      # centred on the free edge -> semicircular notch
    out["z_bracket"] = (p.finish(), dict(thickness=1.5, bends=2, bend_angles=[90, 90], inner_radius=1.5,
                                         round_holes=2, edge_notches=1, offsets=1))

    # 5. Bracket with an obtuse bend and a hem
    p = SheetPart([("flange", 60), ("bend", 45, 2.5), ("flange", 35), ("bend", 180, 1.0), ("flange", 15)],
                  thickness=1.0, width=40)
    p.hole(0, 30, 20, 8.0)
    out["hemmed_bracket"] = (p.finish(), dict(thickness=1.0, bends=2, bend_angles=[45, 180], round_holes=1,
                                              hems=1))
    # 6. Mixed features: sharp bend, rounded-rect and irregular cutouts, collar
    p = SheetPart([("flange", 80), ("bend", 90, 0.0), ("flange", 30)], thickness=1.2, width=60)
    p.rounded_rect_cutout(0, 25, 30, 24, 14, 3)
    p.triangle_cutout(0, 55, 18, 12)
    p.extruded_hole(0, 60, 42, 8.0, 4.0)
    out["mixed_features"] = (p.finish(), dict(thickness=1.2, sharp_bends=1, rounded_rect_cutouts=1,
                                              irregular_cutouts=1, extruded_holes=1))

    # 7. Drawn cup with a square flange, converted to NURBS: every face is a
    #    B-spline, as in many CAD exports of stamped parts
    out["drawn_cup"] = (drawn_cup(), dict(thickness=1.0, walls=2, formed_regions=1, round_holes=5,
                                          developable=False))

    # 8. Not sheet metal: a machined block
    out["block"] = (BRepPrimAPI_MakeBox(50, 30, 20).Shape(), dict(is_sheet_metal=False))
    return out


def drawn_cup(t=1.0):
    """Flange - die radius - conical wall - punch radius - bottom, revolved,
    trimmed to a square flange, pierced (4 flange holes, 1 bottom hole) and
    converted to B-spline surfaces."""
    p = SheetPart([("flange", 22), ("bend", -60, 5.0), ("flange", 20), ("bend", 60, 6.0), ("flange", 18)],
                  thickness=t, width=0, revolve=True)
    cx = p.axis_x
    half = cx - 8.0
    box = BRepPrimAPI_MakeBox(gp_Pnt(cx - half, -half, -50), 2 * half, 2 * half, 100).Shape()
    shape = BRepAlgoAPI_Common(p.shape, box).Shape()
    a = cx - 15.0                # on the flange ring, clear of the trimmed edge
    for x, y, d in [(cx - a, 0.0, 5.0), (cx + a, 0.0, 5.0), (cx, -a, 5.0), (cx, a, 5.0), (cx, 0.0, 10.0)]:
        cyl = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, -60), gp_Dir(0, 0, 1)), d / 2, 120).Shape()
        shape = BRepAlgoAPI_Cut(shape, cyl).Shape()
    u = ShapeUpgrade_UnifySameDomain(shape, True, True, True)
    u.Build()
    return BRepBuilderAPI_NurbsConvert(u.Shape(), True).Shape()


def main(outdir):
    os.makedirs(outdir, exist_ok=True)
    for name, (shape, _) in build_samples().items():
        path = os.path.join(outdir, f"{name}.step")
        write_step(shape, path)
        print("wrote", path)


if __name__ == "__main__":
    import sys
    main(sys.argv[1] if len(sys.argv) > 1 else "samples")
