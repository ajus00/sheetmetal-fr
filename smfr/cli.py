"""Command line interface: python -m smfr part.step [more.step ...]"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .recognizer import recognize_step

ROLE_COLORS = {
    "wall": "#c9ced6", "edge": "#7d8590", "bend_inner": "#f28e2b", "bend_outer": "#f6b26b",
    "cutout": "#4e79a7", "collar": "#76b7b2", "contour": "#59a14f", "unclassified": "#e15759",
    "unassigned": "#e15759", "formed": "#b07aa1",
}


def text_report(path, res):
    L = []
    L.append(f"=== {os.path.basename(path)} — solid {res['solid']} ===")
    L.append(f"Sheet metal: {'yes' if res.get('is_sheet_metal') else 'NO'}"
             f"   thickness t = {res['thickness']} ({res['thickness_source']})"
             f"   K = {res['k_factor']}   faces = {res['face_count']}")
    if not res.get("walls"):
        L.append("  " + res.get("reason", "no walls found"))
        return "\n".join(L)
    L.append(f"Bounding box: {res['bounding_box']['size']}")
    if res.get("analysis") == "formed":
        return formed_report(L, res)
    L.append("Summary: " + ", ".join(f"{k}={v}" for k, v in res["summary"].items()))
    L.append("\nTopology:")
    for line in res["topology"]["wall_tree"]:
        L.append("  " + line)
    L.append("\nWalls:")
    for w in res["walls"]:
        L.append(f"  {w['id']:<4} {w['role']:<7} size {w['size'][0]} x {w['size'][1]}  area {w['area']}"
                 f"  top normal {w['top_normal']}  bends {w['bends']}")
    if res["bends"]:
        L.append("\nBends:")
        for b in res["bends"]:
            L.append(f"  {b['id']:<4} {b['type']:<10} {b['angle_deg']:>7}°  Ri {b['inner_radius']}"
                     f"  (Ri/t {b['radius_to_thickness']})  length {b['length']}  {b.get('direction', '?'):<4}"
                     f"  {b.get('from_wall', '')}->{b.get('to_wall', '')}"
                     f"  BA {b['bend_allowance']}  BD {b['bend_deduction']}")
    if res["cutouts"]:
        L.append("\nCutouts:")
        for c in res["cutouts"]:
            keys = [k for k in ("diameter", "countersink_diameter", "countersink_angle_deg",
                                "counterbore_diameter", "length", "width", "corner_radius", "shape",
                                "opening_area") if c.get(k) is not None]
            dims = "  ".join(f"{k}={c[k]}" for k in keys)
            L.append(f"  {c['id']:<4} {c['type']:<20} on {c['wall']:<4} at {c['center']}  {dims}"
                     f"{'' if c['through'] else '  (blind)'}")
    if res["extruded_holes"]:
        L.append("\nExtruded holes:")
        for x in res["extruded_holes"]:
            L.append(f"  {x['id']}  ID {x['inner_diameter']}  OD {x['outer_diameter']}  height above sheet {x['height_above_sheet']}")
    if res["contour_features"]:
        L.append("\nContour features:")
        for c in res["contour_features"]:
            L.append(f"  {c['id']:<4} {c['type']:<14} R {c['radius']}  arc {c['arc_deg']}°  walls {c['walls']}"
                     f"  axis point {c['axis_point']}")
    for o in res["topology"].get("offsets", []):
        L.append(f"\n{o['type'].capitalize()}: middle wall {o['middle_wall']}, bends {o['bends']},"
                 f" mid-plane offset {o['offset_height_mid']}")
    if res["unclassified_features"]:
        L.append("\nUnclassified regions:")
        for u in res["unclassified_features"]:
            L.append(f"  {u['id']}  {u['surface_counts']}  area {u['area']}  at {u['center']}")
    topo = res["topology"]
    L.append(f"\nDeveloped area (K-factor estimate): {topo['developed_area_estimate']}")
    if "flat_blank_estimate" in topo:
        fb = topo["flat_blank_estimate"]
        L.append(f"Flat blank estimate: {fb['length']} x {fb['width']}  ({fb['method']})")
    for w in res["warnings"]:
        L.append(f"WARNING: {w}")
    return "\n".join(L)


def formed_report(L, res):
    topo = res["topology"]
    L.append(f"Analysis: general (formed sheet) — process: {res['process']},"
             f" {'developable' if topo['developable'] else 'NOT developable'}")
    L.append("Summary: " + ", ".join(f"{k}={v}" for k, v in res["summary"].items()))
    L.append("\nTopology (draw direction " + str(topo["draw_direction"]) + "):")
    for line in topo["wall_tree"]:
        L.append("  " + line)
    if res["formed_regions"]:
        L.append("\nFormed (double-curved) regions:")
        for f in res["formed_regions"]:
            L.append(f"  {f['id']:<4} area {f['area']}  depth {f['depth']}  min radius {f['min_radius']}"
                     f"  normal spread {f['normal_spread_deg']}°  {f['surface_counts']}")
    L.append("\nWalls (flat regions):")
    for w in res["walls"]:
        L.append(f"  {w['id']:<4} {w['role']:<7} size {w['size'][0]} x {w['size'][1]}  area {w['area']}"
                 f"  normal {w['normal']}  bends {w['bends']}")
    if res["bends"]:
        L.append("\nBends (single-curved regions):")
        for b in res["bends"]:
            L.append(f"  {b['id']:<4} {b['type']:<5} {b['angle_deg']:>6}°  Ri {b['inner_radius']}"
                     f"  (Ri/t {b['radius_to_thickness']})  length {b['length']}  connects {b['connects']}"
                     f"  [{b['fitted_surface']}]")
    if res["cutouts"]:
        L.append("\nHoles / cutouts:")
        for c in res["cutouts"]:
            dims = f"Ø {c['diameter']}" if c["type"] == "round_hole" else f"{c['length']} x {c['width']}"
            L.append(f"  {c['id']:<4} {c['type']:<11} {dims:<14} on {c['wall']:<4} at {c['center']}")
    if res["extruded_holes"]:
        L.append("\nExtruded holes:")
        for x in res["extruded_holes"]:
            L.append(f"  {x['id']}  ID {x['inner_diameter']}  OD {x['outer_diameter']}  height {x['overall_height']}")
    if res["contour_features"]:
        L.append("\nContour features:")
        for c in res["contour_features"]:
            L.append(f"  {c['id']:<4} {c['type']:<14} R {c['radius']}  arc {c['arc_deg']}°  on {c['walls']}")
    if res["unclassified_features"]:
        L.append("\nUnclassified regions:")
        for u in res["unclassified_features"]:
            L.append(f"  {u['id']}  {u['surface_counts']}  area {u['area']}  {u['hint']}")
    L.append(f"\nBlank area estimate (volume / t): {topo['developed_area_estimate']} mm²")
    L.append("  " + topo["blank_note"])
    for w in res["warnings"]:
        L.append(f"WARNING: {w}")
    return "\n".join(L)


def plot(rec, path, title=""):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from mpl_toolkits.mplot3d.art3d import Line3DCollection, Poly3DCollection
    from matplotlib.patches import Patch
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    from .recognizer import explore

    BRepMesh_IncrementalMesh(rec.solid, 0.05, False, 0.3, True)
    fig = plt.figure(figsize=(9, 7), dpi=150)
    ax = fig.add_subplot(111, projection="3d")
    ax.computed_zorder = False           # draw in insertion order: features on top
    order = ["edge", "wall", "formed", "bend_outer", "bend_inner", "contour", "collar", "cutout", "unclassified", "unassigned"]
    allpts, used, centers = [], set(), {}
    for role in order:
        for f in (f for f in rec.faces if f.role == role):
            loc = TopLoc_Location()
            tri = BRep_Tool.Triangulation_s(f.face, loc)
            if tri is None:
                continue
            tr = loc.Transformation()
            P = np.array([[q.X(), q.Y(), q.Z()] for q in
                          (tri.Node(i).Transformed(tr) for i in range(1, tri.NbNodes() + 1))])
            polys = [P[[a - 1, b - 1, c - 1]] for a, b, c in
                     (tri.Triangle(i).Get() for i in range(1, tri.NbTriangles() + 1))]
            col = ROLE_COLORS.get(role, "#e15759")
            alpha = 0.55 if role == "wall" else 1.0
            ax.add_collection3d(Poly3DCollection(polys, facecolor=col, edgecolor="none", alpha=alpha))
            used.add(role)
            allpts.append(P)
            if f.feature and role != "wall" and role != "edge":
                centers.setdefault(f.feature, []).append((f.centroid, f.area))
            if role not in ("wall", "edge"):
                segs = []
                for e in explore(f.face, TopAbs_EDGE):
                    c = BRepAdaptor_Curve(TopoDS.Edge(e))
                    u = np.linspace(c.FirstParameter(), c.LastParameter(), 24)
                    pts = [c.Value(x) for x in u]
                    pts = np.array([[q.X(), q.Y(), q.Z()] for q in pts])
                    segs += [pts[k:k + 2] for k in range(len(pts) - 1)]
                ax.add_collection3d(Line3DCollection(segs, colors=col, linewidths=1.4))
    P = np.vstack(allpts)
    lo, hi = P.min(0), P.max(0)
    c, rng = (lo + hi) / 2, np.maximum(hi - lo, 0.25 * (hi - lo).max())
    for setter, k in ((ax.set_xlim, 0), (ax.set_ylim, 1), (ax.set_zlim, 2)):
        setter(c[k] - rng[k] / 2, c[k] + rng[k] / 2)
    ax.set_box_aspect(tuple(rng))
    ax.view_init(elev=32, azim=-58)
    ax.set_axis_off()
    for fid, items in centers.items():
        a = sum(w for _, w in items)
        p = sum(c_ * w for c_, w in items) / a
        ax.text(p[0], p[1], p[2] + 0.02 * rng.max(), fid, fontsize=7, color="#1f2328", zorder=20,
                bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.75))
    labels = {"wall": "wall faces", "edge": "edge faces", "bend_inner": "bend (inner)",
              "bend_outer": "bend (outer)", "cutout": "holes / cutouts", "collar": "extruded hole",
              "contour": "notch / corner round", "unclassified": "unclassified", "formed": "drawn (double-curved)"}
    ax.legend(handles=[Patch(color=ROLE_COLORS[k], label=v) for k, v in labels.items() if k in used],
              loc="upper left", fontsize=8, frameon=False)
    ax.set_title(title, fontsize=10)
    fig.subplots_adjust(0, 0, 1, 0.95)
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Recognise sheet metal features in STEP files.")
    ap.add_argument("files", nargs="+", help="STEP files (.step/.stp)")
    ap.add_argument("-t", "--thickness", type=float, help="override sheet thickness (mm)")
    ap.add_argument("-k", "--k-factor", type=float, default=0.44, help="K-factor for bend allowance (default 0.44)")
    ap.add_argument("--json", help="write results to this JSON file (or directory when several inputs)")
    ap.add_argument("--plot", help="write a feature-coloured PNG (file, or directory when several inputs)")
    ap.add_argument("--mode", choices=["auto", "bent", "formed"], default="auto",
                    help="bent = plane/cylinder rules only, formed = general analysis only, "
                         "auto = bent rules, general analysis if they fail (default)")
    ap.add_argument("-q", "--quiet", action="store_true", help="no text report")
    args = ap.parse_args(argv)

    import contextlib
    all_results = {}
    for path in args.files:
        # OCC prints transfer chatter on stdout: silence it
        with open(os.devnull, "w") as dn, contextlib.redirect_stdout(dn):
            res = recognize_step(path, args.thickness, args.k_factor, args.mode)
        stem = os.path.splitext(os.path.basename(path))[0]
        for r in res:
            rec = r.pop("_recognizer")
            if not args.quiet:
                print(text_report(path, r))
                print()
            if args.plot:
                out = args.plot
                if len(args.files) > 1 or os.path.isdir(out):
                    os.makedirs(out, exist_ok=True)
                    out = os.path.join(out, f"{stem}_solid{r['solid']}.png")
                plot(rec, out, f"{os.path.basename(path)} — t={r['thickness']}")
        all_results[path] = res
    if args.json:
        if len(args.files) > 1 or os.path.isdir(args.json):
            os.makedirs(args.json, exist_ok=True)
            for path, res in all_results.items():
                stem = os.path.splitext(os.path.basename(path))[0]
                with open(os.path.join(args.json, stem + ".json"), "w") as fh:
                    json.dump(res, fh, indent=2)
        else:
            with open(args.json, "w") as fh:
                json.dump(next(iter(all_results.values())), fh, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
