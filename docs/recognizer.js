// Sheet metal feature recognition on a B-rep, in the browser (or Node).
// JavaScript port of smfr/recognizer.py running on OpenCASCADE compiled to
// WebAssembly. The reasoning steps are the same as in the Python version.
// Where this OCCT build lacks a class (TopExp maps, face classifier,
// gp_Lin/gp_Cone bindings), the same result is computed another way:
// a hash+IsSame shape index, point-in-triangulation tests, and
// circle fitting for cone axes.

import { FormedAnalysis } from "./formed.js";

// ---------------------------------------------------------------- vectors
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const mul = (a, s) => [a[0] * s, a[1] * s, a[2] * s];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm = (a) => Math.hypot(a[0], a[1], a[2]);
const unit = (a) => { const n = norm(a); return n > 0 ? mul(a, 1 / n) : a; };
const neg = (a) => [-a[0], -a[1], -a[2]];
const DEG = 180 / Math.PI;

function canonDir(a) {
  a = unit(a);
  for (const c of a) if (Math.abs(c) > 1e-9) return c > 0 ? a : neg(a);
  return a;
}
function perpBasis(a) {
  const x = unit(Math.abs(a[0]) < 0.9 ? cross(a, [1, 0, 0]) : cross(a, [0, 1, 0]));
  return [x, cross(a, x)];
}
const radialOf = (p, origin, axis) => { const d = sub(p, origin); return sub(d, mul(axis, dot(d, axis))); };

function rd(x, n = 3) {
  if (x === null || x === undefined || Number.isNaN(x)) return null;
  const f = 10 ** n;
  return Math.round(x * f) / f + 0;
}
const rv = (v, n = 3) => (v ? v.map((c) => rd(c, n)) : null);

class UnionFind {
  constructor() { this.p = new Map(); }
  find(x) {
    if (!this.p.has(x)) this.p.set(x, x);
    while (this.p.get(x) !== x) { this.p.set(x, this.p.get(this.p.get(x))); x = this.p.get(x); }
    return x;
  }
  union(a, b) { const ra = this.find(a), rb = this.find(b); if (ra !== rb) this.p.set(rb, ra); }
  groups(items) {
    const g = new Map();
    for (const i of items) { const r = this.find(i); if (!g.has(r)) g.set(r, []); g.get(r).push(i); }
    return [...g.values()];
  }
}

function intervalUnionLength(intervals, tol) {
  const iv = [...intervals].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  let total = 0, cur = null;
  for (const [a, b] of iv) {
    if (!cur || a > cur[1] + tol) { if (cur) total += cur[1] - cur[0]; cur = [a, b]; }
    else cur[1] = Math.max(cur[1], b);
  }
  if (cur) total += cur[1] - cur[0];
  return total;
}

function unwrap(angles) {
  const out = [angles[0]];
  for (let i = 1; i < angles.length; i++) {
    let d = angles[i] - angles[i - 1];
    while (d > Math.PI) d -= 2 * Math.PI;
    while (d < -Math.PI) d += 2 * Math.PI;
    out.push(out[i - 1] + d);
  }
  return out;
}

function angularCoverage(faces, axis, origin) {
  const [x, y] = perpBasis(axis);
  const ivs = [];
  for (const f of faces) {
    const ang = unwrap(f.samples.map((p) => { const d = sub(p, origin); return Math.atan2(dot(d, y), dot(d, x)); }))
      .map((a) => a * DEG);
    const lo = Math.min(...ang), hi = Math.max(...ang);
    if (hi - lo >= 359.999) return 360;
    const a0 = ((lo % 360) + 360) % 360, a1 = a0 + (hi - lo);
    ivs.push([a0, Math.min(a1, 360)]);
    if (a1 > 360) ivs.push([0, a1 - 360]);
  }
  return Math.min(intervalUnionLength(ivs, 1e-6), 360);
}

function coaxial(fa, fb, angTol = 1e-3, distTol = 1e-2) {
  if (Math.abs(Math.abs(dot(fa.axis, fb.axis)) - 1) > angTol) return false;
  return norm(radialOf(fb.origin, fa.origin, fa.axis)) < distTol;
}

function circumcenter(a, b, c) {
  const ab = sub(b, a), ac = sub(c, a), n = cross(ab, ac);
  const n2 = dot(n, n);
  if (n2 < 1e-20) return null;
  const t = add(mul(cross(n, ab), dot(ac, ac)), mul(cross(ac, n), dot(ab, ab)));
  return { center: add(a, mul(t, 1 / (2 * n2))), normal: unit(n) };
}

// ---------------------------------------------------------------- OCCT glue
class ShapeIndex {
  constructor(oc) { this.oc = oc; this.buckets = new Map(); this.items = []; }
  hash(s) { return this.oc.ReplicadShapeHasher.HashCode(s, 2147483647); }
  add(s) {
    const h = this.hash(s);
    let b = this.buckets.get(h);
    if (!b) { b = []; this.buckets.set(h, b); }
    for (const i of b) if (this.items[i].IsSame(s)) return i + 1;
    this.items.push(s); b.push(this.items.length - 1);
    return this.items.length;              // 1-based like OCCT maps
  }
  find(s) {
    const b = this.buckets.get(this.hash(s)) || [];
    for (const i of b) if (this.items[i].IsSame(s)) return i + 1;
    return 0;
  }
}

function* explore(oc, shape, kind) {
  const ex = new oc.TopExp_Explorer(shape, kind, oc.TopAbs_ShapeEnum.TopAbs_SHAPE);
  for (; ex.More(); ex.Next()) yield ex.Current();
  ex.delete();
}
const P3 = (p) => [p.X(), p.Y(), p.Z()];

// ---------------------------------------------------------------- recognizer
export class SheetMetalRecognizer {
  constructor(oc, solid, { thickness = null, kFactor = 0.44, mode = "auto" } = {}) {
    this.oc = oc;
    this.mode = mode;
    this.solid = solid;
    this.k = kFactor;
    this.userT = thickness;
    this.warnings = [];
    const T = oc.TopAbs_ShapeEnum;

    const bb = new oc.Bnd_Box();
    oc.BRepBndLib.Add(solid, bb, false);
    this.bbox = [P3(bb.CornerMin()), P3(bb.CornerMax())];
    const diag = norm(sub(this.bbox[1], this.bbox[0]));
    this.linTol = Math.max(1e-5 * diag, 1e-4);

    // tessellation: used for display, interior samples and point-in-face tests
    new oc.BRepMesh_IncrementalMesh(solid, Math.max(diag * 4e-4, 0.005), false, 0.2, false);

    this.fIndex = new ShapeIndex(oc);
    this.eIndex = new ShapeIndex(oc);
    const edgeFaces = new Map();
    for (const fs of explore(oc, solid, T.TopAbs_FACE)) {
      const fid = this.fIndex.add(fs);
      for (const es of explore(oc, fs, T.TopAbs_EDGE)) {
        const eid = this.eIndex.add(es);
        if (!edgeFaces.has(eid)) edgeFaces.set(eid, new Set());
        edgeFaces.get(eid).add(fid);
      }
    }
    this.edgeFaces = edgeFaces;
    this.adj = new Map();
    for (const ids of edgeFaces.values())
      for (const a of ids) {
        if (!this.adj.has(a)) this.adj.set(a, new Set());
        for (const b of ids) if (b !== a) this.adj.get(a).add(b);
      }
    this.faces = this.fIndex.items.map((s, i) => this.analyzeFace(i + 1, oc.TopoDS.Face(s)));
    this.F = new Map(this.faces.map((f) => [f.idx, f]));
  }

  nbrs(i) { return this.adj.get(i) || new Set(); }
  edgeFacesOf(edge) { return new Set(this.edgeFaces.get(this.eIndex.find(edge)) || []); }

  // -- face characterisation ---------------------------------------------------
  analyzeFace(idx, face) {
    const oc = this.oc, ST = oc.GeomAbs_SurfaceType;
    const ad = new oc.BRepAdaptor_Surface(face, true);
    const st = ad.GetType();
    const props = new oc.GProp_GProps();
    oc.BRepGProp.SurfaceProperties(face, props, false, false);
    const kindName = { GeomAbs_Plane: "plane", GeomAbs_Cylinder: "cylinder", GeomAbs_Cone: "cone",
      GeomAbs_Sphere: "sphere", GeomAbs_Torus: "torus", GeomAbs_BSplineSurface: "bspline",
      GeomAbs_BezierSurface: "bezier" };
    const stName = Object.keys(ST).find((k) => ST[k] === st) || String(st);
    const info = { idx, face, kind: kindName[stName] || "other", area: props.Mass(), centroid: P3(props.CentreOfMass()),
      role: "unassigned", feature: null, samples: [] };
    info.mesh = this.faceMesh(face);
    const u0 = ad.FirstUParameter(), u1 = ad.LastUParameter(), v0 = ad.FirstVParameter(), v1 = ad.LastVParameter();
    const um = 0.5 * (u0 + u1), vm = 0.5 * (v0 + v1);
    const gf = new oc.BRepGProp_Face(face, false);
    const P = new oc.gp_Pnt(), N = new oc.gp_Vec();
    gf.Normal(um, vm, P, N);
    const nOut = unit([N.X(), N.Y(), N.Z()]);
    const val = (u, v) => P3(ad.Value(u, v));
    if (info.kind === "plane") {
      const pos = ad.Plane().Position();
      info.normal = nOut;
      info.origin = P3(pos.Location());
      info.xdir = P3(pos.XDirection());
      info.ydir = P3(pos.YDirection());
      this.prepPlaneMesh(info);
    } else if (info.kind === "cylinder" || info.kind === "cone") {
      let loc, a;
      if (info.kind === "cylinder") {
        const cyl = ad.Cylinder(), ax = cyl.Axis();
        info.radius = cyl.Radius();
        loc = P3(ax.Location()); a = canonDir(P3(ax.Direction()));
      } else {
        // gp_Cone is not bound: fit the axis through two parallel circles
        const us = [u0, u0 + (u1 - u0) / 3, u0 + 2 * (u1 - u0) / 3];
        const c0 = circumcenter(...us.map((u) => val(u, v0)));
        const c1 = circumcenter(...us.map((u) => val(u, v1)));
        if (!c0 || !c1) { info.kind = "other"; return info; }
        const dc = sub(c1.center, c0.center);
        a = canonDir(norm(dc) > 1e-9 ? dc : c0.normal);
        loc = c0.center;
        const r0 = norm(sub(val(u0, v0), c0.center)), r1 = norm(sub(val(u0, v1), c1.center));
        info.semiAngle = Math.atan2(Math.abs(r1 - r0), Math.max(norm(dc), 1e-12));
      }
      info.axis = a; info.origin = loc;
      info.concave = dot(nOut, radialOf(P3(P), loc, a)) < 0;
      const s = [v0, v1].map((v) => dot(val(um, v), a));
      info.axial = [Math.min(...s), Math.max(...s)];
      const nu = Math.max(8, Math.floor(Math.abs(u1 - u0) * DEG * 2) + 2);
      for (let k = 0; k < nu; k++) info.samples.push(val(u0 + ((u1 - u0) * k) / (nu - 1), vm));
    }
    return info;
  }

  faceMesh(face) {
    const oc = this.oc;
    const loc = new oc.TopLoc_Location();
    let tri;
    try { tri = oc.BRep_Tool.Triangulation(face, loc, 0); } catch (e) { tri = null; }
    if (!tri) return { pos: new Float32Array(0), idx: new Uint32Array(0) };
    const tr = loc.Transformation();
    const nn = tri.NbNodes(), nt = tri.NbTriangles();
    const pos = new Float64Array(nn * 3);
    for (let i = 1; i <= nn; i++) {
      const p = tri.Node(i).Transformed(tr);
      pos[3 * i - 3] = p.X(); pos[3 * i - 2] = p.Y(); pos[3 * i - 1] = p.Z();
    }
    const idx = new Uint32Array(nt * 3);
    for (let i = 1; i <= nt; i++) {
      const t = tri.Triangle(i);
      idx[3 * i - 3] = t.Value(1) - 1; idx[3 * i - 2] = t.Value(2) - 1; idx[3 * i - 1] = t.Value(3) - 1;
    }
    return { pos, idx };
  }

  // planar faces: 2D triangles for point-in-face tests, centroids as samples
  prepPlaneMesh(f) {
    const { pos, idx } = f.mesh;
    const uv = [];
    for (let i = 0; i < pos.length; i += 3) {
      const d = [pos[i] - f.origin[0], pos[i + 1] - f.origin[1], pos[i + 2] - f.origin[2]];
      uv.push([dot(d, f.xdir), dot(d, f.ydir)]);
    }
    const tris = [];
    for (let t = 0; t < idx.length; t += 3) {
      const a = uv[idx[t]], b = uv[idx[t + 1]], c = uv[idx[t + 2]];
      const area = Math.abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2;
      tris.push({ a, b, c, area,
        min: [Math.min(a[0], b[0], c[0]), Math.min(a[1], b[1], c[1])],
        max: [Math.max(a[0], b[0], c[0]), Math.max(a[1], b[1], c[1])] });
    }
    f.tris2d = tris;
    const big = [...tris].sort((p, q) => q.area - p.area).slice(0, 6);
    f.samples = big.map(({ a, b, c }) => {
      const u = (a[0] + b[0] + c[0]) / 3, v = (a[1] + b[1] + c[1]) / 3;
      return add(f.origin, add(mul(f.xdir, u), mul(f.ydir, v)));
    });
  }

  pointOnPlaneFace(f, q) {
    const d = sub(q, f.origin);
    const u = dot(d, f.xdir), v = dot(d, f.ydir);
    const eps = this.linTol;
    for (const t of f.tris2d) {
      if (u < t.min[0] - eps || u > t.max[0] + eps || v < t.min[1] - eps || v > t.max[1] + eps) continue;
      const { a, b, c } = t;
      const den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1]);
      if (Math.abs(den) < 1e-18) continue;
      const l1 = ((b[1] - c[1]) * (u - c[0]) + (c[0] - b[0]) * (v - c[1])) / den;
      const l2 = ((c[1] - a[1]) * (u - c[0]) + (a[0] - c[0]) * (v - c[1])) / den;
      const l3 = 1 - l1 - l2;
      const e = 1e-7;
      if (l1 >= -e && l2 >= -e && l3 >= -e) return true;
    }
    return false;
  }

  // -- thickness -----------------------------------------------------------------
  nearestPartners() {
    const planes = this.faces.filter((f) => f.kind === "plane");
    const nearest = new Map();
    for (const fi of planes) {
      const cands = [];
      for (const fj of planes) {
        if (fj === fi || dot(fi.normal, fj.normal) > -0.9999) continue;
        const d = dot(sub(fi.origin, fj.origin), fi.normal);
        if (d > this.linTol) cands.push([d, fj]);
      }
      cands.sort((p, q) => p[0] - q[0]);
      for (const [d, fj] of cands) {
        if (fi.samples.some((p) => this.pointOnPlaneFace(fj, sub(p, mul(fi.normal, d))))) {
          nearest.set(fi.idx, [fj.idx, d]);
          break;
        }
      }
    }
    return nearest;
  }

  detectThickness(nearest) {
    if (this.userT) return [Number(this.userT), "user"];
    const votes = [...nearest].map(([i, [, d]]) => [d, this.F.get(i).area]).sort((a, b) => a[0] - b[0]);
    if (!votes.length) return [null, "none"];
    const clusters = [];
    for (const [d, w] of votes) {
      const c = clusters[clusters.length - 1];
      if (c && Math.abs(d - c[2]) <= Math.max(0.01 * d, this.linTol)) { c[0] += w; c[1] += w * d; }
      else clusters.push([w, w * d, d]);
    }
    const best = clusters.reduce((a, b) => (b[0] > a[0] ? b : a));
    return [best[1] / best[0], "detected"];
  }

  // -- main -------------------------------------------------------------------------
  // Bent-part rules first; if they do not explain the part (stamped or drawn
  // sheet metal with free-form skins) use the general analysis (formed.js).
  run() {
    let res = this.mode !== "formed" ? this.runBent() : null;
    if (this.mode === "bent" || (res && res.is_sheet_metal)) {
      if (res && !res.analysis) res.analysis = "bent";
      return res;
    }
    this.warnings = [];
    const formed = new FormedAnalysis(this).run();
    if (!formed.is_sheet_metal && res) {
      res = this.runBent();             // restore the face roles of the bent analysis
      res.analysis = "bent";
      res.formed_check = { skin_area_ratio: formed.skin_area_ratio ?? null, reason: formed.reason ?? null };
      return res;
    }
    const out = { k_factor: this.k,
      bounding_box: { min: rv(this.bbox[0]), max: rv(this.bbox[1]), size: rv(sub(this.bbox[1], this.bbox[0])) },
      face_count: this.faces.length, ...formed };
    for (const k of ["walls", "bends", "formed_regions", "extruded_holes", "cutouts", "contour_features", "unclassified_features"])
      if (!out[k]) out[k] = [];
    if (!out.topology) out.topology = {};
    if (!out.summary) out.summary = {};
    if (!out.warnings) out.warnings = [];
    if (res && out.is_sheet_metal)
      out.warnings = ["plane/cylinder rules did not explain this part; used the general (formed sheet) analysis", ...out.warnings];
    return out;
  }

  runBent() {
    for (const f of this.faces) { f.role = "unassigned"; f.feature = null; }
    this.warnings = [];
    this.t = null;
    const nearest = this.nearestPartners();
    const [t, tSrc] = this.detectThickness(nearest);
    const result = { thickness: rd(t, 4), thickness_source: tSrc, k_factor: this.k,
      bounding_box: { min: rv(this.bbox[0]), max: rv(this.bbox[1]), size: rv(sub(this.bbox[1], this.bbox[0])) },
      face_count: this.faces.length };
    if (t === null) {
      Object.assign(result, { is_sheet_metal: false, reason: "no parallel planar face pairs found",
        walls: [], bends: [], extruded_holes: [], cutouts: [], contour_features: [], unclassified_features: [],
        topology: {}, summary: {}, warnings: [] });
      return result;
    }
    this.t = t;
    this.tTol = Math.max(0.02 * t, 5 * this.linTol);
    const walls = this.findWalls(nearest);
    const [bends, collars] = this.findBends();
    const cutouts = this.findCutouts(walls);
    const contour = this.contourFeatures();
    const unclassified = this.unclassifiedRegions();
    const topo = this.topology(walls, bends);
    const total = this.faces.reduce((s, f) => s + f.area, 0);
    const sheet = this.faces.filter((f) => ["wall", "bend_inner", "bend_outer"].includes(f.role))
      .reduce((s, f) => s + f.area, 0);
    const dims = sub(this.bbox[1], this.bbox[0]).sort((a, b) => a - b);
    Object.assign(result, {
      is_sheet_metal: walls.length > 0 && sheet / total > 0.7 && !(this.t > 0.2 * dims[1]),
      sheet_area_ratio: rd(sheet / total),
      walls: walls.map((w) => w.report),
      bends: bends.map((b) => b.report),
      extruded_holes: collars, cutouts, contour_features: contour, unclassified_features: unclassified,
      topology: topo,
      summary: this.summary(walls, bends, collars, cutouts, contour, unclassified, topo),
      warnings: this.warnings,
    });
    return result;
  }

  // -- walls ----------------------------------------------------------------------------
  findWalls(nearest) {
    const uf = new UnionFind(), main = new Set();
    for (const [i, [j, d]] of nearest)
      if (Math.abs(d - this.t) <= this.tTol) { main.add(i); main.add(j); uf.union(i, j); }
    let walls = uf.groups([...main].sort((a, b) => a - b)).map((grp) => {
      const n0 = this.F.get(grp[0]).normal;
      const A = grp.filter((i) => dot(this.F.get(i).normal, n0) > 0);
      const B = grp.filter((i) => dot(this.F.get(i).normal, n0) <= 0);
      const area = (ids) => ids.reduce((s, i) => s + this.F.get(i).area, 0);
      for (const i of grp) this.F.get(i).role = "wall";
      return { faces: grp, sides: { A, B }, normal: n0, area: 0.5 * (area(A) + area(B)), bends: [] };
    });
    for (const f of this.faces) if (f.kind === "plane" && f.role === "unassigned") f.role = "edge";
    walls.sort((a, b) => b.area - a.area);
    walls.forEach((w, k) => { w.id = `W${k + 1}`; for (const i of w.faces) this.F.get(i).feature = w.id; });
    this.wallOf = new Map();
    for (const w of walls) for (const i of w.faces) this.wallOf.set(i, w.id);
    this.W = new Map(walls.map((w) => [w.id, w]));
    return walls;
  }

  sideOf(wall, faceIds) {
    for (const s of ["A", "B"]) if (wall.sides[s].some((i) => faceIds.has(i))) return s;
    return null;
  }

  wallsTouching(fs) {
    const s = new Set();
    for (const f of fs) for (const n of this.nbrs(f.idx)) if (this.wallOf.has(n)) s.add(this.wallOf.get(n));
    return [...s].sort();
  }

  // -- bends --------------------------------------------------------------------------------
  findBends() {
    const cyl = this.faces.filter((f) => f.kind === "cylinder");
    const conc = cyl.filter((f) => f.concave), conv = cyl.filter((f) => !f.concave);
    const uf = new UnionFind(), members = new Set();
    const distTol = Math.max(10 * this.linTol, 0.01 * this.t);
    for (const fi of conc)
      for (const fo of conv) {
        if (Math.abs(fo.radius - fi.radius - this.t) > this.tTol || !coaxial(fi, fo, 1e-3, distTol)) continue;
        if (Math.min(fi.axial[1], fo.axial[1]) - Math.max(fi.axial[0], fo.axial[0]) < -this.linTol) continue;
        uf.union(fi.idx, fo.idx); members.add(fi.idx); members.add(fo.idx);
      }
    const sharp = [];
    for (const fo of conv) {
      if (members.has(fo.idx) || Math.abs(fo.radius - this.t) > this.tTol) continue;
      if (this.wallsTouching([fo]).length === 2) { sharp.push(fo.idx); members.add(fo.idx); }
    }
    const groups = uf.groups([...members].filter((i) => !sharp.includes(i)).sort((a, b) => a - b))
      .concat(sharp.map((i) => [i]));
    const bends = [], collars = [];
    for (const grp of groups) {
      const fs = grp.map((i) => this.F.get(i));
      const inner = fs.filter((f) => f.concave), outer = fs.filter((f) => !f.concave);
      const ref = inner.length ? inner[0] : outer[0];
      const cover = angularCoverage(inner.length ? inner : outer, ref.axis, ref.origin);
      const ri = inner.length ? Math.min(...inner.map((f) => f.radius)) : 0;
      const ro = Math.max(...outer.map((f) => f.radius));
      if (cover >= 358) {
        const id = `X${collars.length + 1}`;
        for (const f of fs) { f.role = "collar"; f.feature = id; }
        const height = Math.max(...fs.map((f) => f.axial[1])) - Math.min(...fs.map((f) => f.axial[0]));
        const wa = this.wallsTouching(fs);
        collars.push({ id, type: "extruded_hole", inner_diameter: rd(2 * ri), outer_diameter: rd(2 * ro),
          overall_height: rd(height), height_above_sheet: rd(height - this.t), axis: rv(ref.axis),
          axis_point: rv(ref.origin), wall: wa[0] || null, center: rv(ref.origin) });
        continue;
      }
      const bid = `B${bends.length + 1}`;
      for (const f of fs) { f.role = f.concave ? "bend_inner" : "bend_outer"; f.feature = bid; }
      const ws = this.wallsTouching(fs);
      const th = cover / DEG;
      const lengthEff = inner.length && ri > 1e-9
        ? inner.reduce((s, f) => s + f.area, 0) / (th * ri)
        : outer.reduce((s, f) => s + f.area, 0) / (th * ro);
      const length = intervalUnionLength((inner.length ? inner : outer).map((f) => f.axial), this.linTol);
      const kind = !inner.length ? "sharp_bend" : cover >= 170 ? "hem" : "bend";
      const ba = th * (ri + this.k * this.t);
      const ossb = cover < 175 ? (ri + this.t) * Math.tan(th / 2) : null;
      const bd = ossb !== null ? 2 * ossb - ba : null;
      const b = { id: bid, faces: grp, innerFaces: inner.map((f) => f.idx), outerFaces: outer.map((f) => f.idx),
        walls: ws, angle: cover, ri, axis: ref.axis, origin: ref.origin, kind,
        report: { id: bid, type: kind, angle_deg: rd(cover, 2), inner_radius: rd(ri), outer_radius: rd(ro),
          radius_to_thickness: rd(ri / this.t, 2), length: rd(length), effective_length: rd(lengthEff),
          axis_direction: rv(ref.axis), axis_point: rv(ref.origin), connects: ws,
          bend_allowance: rd(ba), outside_setback: rd(ossb), bend_deduction: rd(bd) } };
      if (ws.length !== 2) this.warnings.push(`${bid}: connects ${ws.length} walls (expected 2)`);
      for (const w of ws) this.W.get(w).bends.push(bid);
      bends.push(b);
    }
    this.B = new Map(bends.map((b) => [b.id, b]));
    return [bends, collars];
  }

  // -- cutouts -----------------------------------------------------------------------------------
  findCutouts(walls) {
    const oc = this.oc, T = oc.TopAbs_ShapeEnum;
    const records = [];
    for (const w of walls)
      for (const side of ["A", "B"])
        for (const i of w.sides[side]) {
          const face = this.F.get(i).face;
          const outer = oc.BRepTools.OuterWire(face);
          for (const ws of explore(oc, face, T.TopAbs_WIRE)) {
            if (ws.IsSame(outer)) continue;
            let bnd = new Set();
            for (const e of explore(oc, ws, T.TopAbs_EDGE)) for (const x of this.edgeFacesOf(e)) bnd.add(x);
            bnd.delete(i);
            if ([...bnd].some((b) => this.F.get(b).role === "collar")) continue;
            bnd = this.floodNonSheet(bnd);
            records.push({ wall: w.id, side, face: i, wire: oc.TopoDS.Wire(ws), bnd });
          }
        }
    const uf = new UnionFind(), owner = new Map();
    records.forEach((rc, k) => {
      uf.find(k);
      for (const f of rc.bnd) { if (owner.has(f)) uf.union(owner.get(f), k); owner.set(f, k); }
    });
    const sheet = ["wall", "bend_inner", "bend_outer"];
    const cutouts = [];
    for (const grp of uf.groups(records.map((_, k) => k))) {
      const recs = grp.map((k) => records[k]);
      const bnd = new Set();
      for (const rc of recs) for (const b of rc.bnd) if (!sheet.includes(this.F.get(b).role)) bnd.add(b);
      const wallId = recs[0].wall;
      const sides = new Set(recs.map((rc) => rc.side));
      let opening = null;
      for (const rc of recs) {
        try {
          const ad = new oc.BRepAdaptor_Surface(this.F.get(rc.face).face, true);
          const mf = new oc.BRepBuilderAPI_MakeFace(ad.Plane(), rc.wire, true);
          if (!mf.IsDone()) continue;
          const props = new oc.GProp_GProps();
          oc.BRepGProp.SurfaceProperties(mf.Face(), props, false, false);
          const a = Math.abs(props.Mass());
          if (!opening || a < opening.area) opening = { area: a, center: P3(props.CentreOfMass()), wire: rc.wire };
        } catch (e) { /* defensive: keep going without an opening */ }
      }
      const id = `C${cutouts.length + 1}`;
      const desc = this.classifyCutout(bnd, opening);
      Object.assign(desc, { id, wall: wallId, through: sides.size === 2,
        opening_area: opening ? rd(opening.area) : null, center: opening ? rv(opening.center) : null,
        normal: rv(this.W.get(wallId).normal), boundary_faces: [...bnd].sort((a, b) => a - b) });
      for (const b of bnd) { const f = this.F.get(b); f.role = "cutout"; f.feature = id; }
      cutouts.push(desc);
    }
    return cutouts;
  }

  floodNonSheet(seeds) {
    const sheet = ["wall", "bend_inner", "bend_outer"];
    const out = new Set([...seeds].filter((i) => !sheet.includes(this.F.get(i).role)));
    const stack = [...out];
    while (stack.length) {
      const i = stack.pop();
      for (const j of this.nbrs(i))
        if (!out.has(j) && !sheet.includes(this.F.get(j).role)) { out.add(j); stack.push(j); }
    }
    return out;
  }

  edgeLength(e) {
    const p = new this.oc.GProp_GProps();
    this.oc.BRepGProp.LinearProperties(e, p, false, false);
    return p.Mass();
  }

  classifyCutout(bnd, opening) {
    const oc = this.oc;
    const fs = [...bnd].map((b) => this.F.get(b));
    const planes = fs.filter((f) => f.kind === "plane");
    const cyls = fs.filter((f) => f.kind === "cylinder" && f.concave);
    const cones = fs.filter((f) => f.kind === "cone");
    const others = fs.filter((f) => !planes.includes(f) && !cyls.includes(f) && !cones.includes(f));
    let perim = null;
    if (opening) {
      perim = 0;
      for (const e of explore(oc, opening.wire, oc.TopAbs_ShapeEnum.TopAbs_EDGE)) perim += this.edgeLength(e);
    }
    const base = { perimeter: rd(perim) };
    const revs = cyls.concat(cones);
    if (!planes.length && !others.length && revs.length &&
        revs.slice(1).every((f) => coaxial(revs[0], f, 1e-3, 10 * this.linTol))) {
      const ax = revs[0];
      const coneR = [];
      for (const cone of cones) {
        const pts = [...explore(oc, cone.face, oc.TopAbs_ShapeEnum.TopAbs_VERTEX)]
          .map((v) => P3(oc.BRep_Tool.Pnt(oc.TopoDS.Vertex(v)))).concat(cone.samples);
        for (const p of pts) coneR.push(norm(radialOf(p, ax.origin, ax.axis)));
      }
      let radii = [...new Set(cyls.map((f) => rd(f.radius, 4)))].sort((a, b) => a - b);
      if (!radii.length) radii = [Math.min(...coneR)];
      const depth = Math.max(...revs.map((f) => f.axial[1])) - Math.min(...revs.map((f) => f.axial[0]));
      const d = { type: "round_hole", diameter: rd(2 * radii[0]), depth: rd(depth), axis: rv(ax.axis), ...base };
      if (cones.length) {
        Object.assign(d, { type: "countersunk_hole", countersink_diameter: rd(2 * Math.max(...coneR)),
          countersink_angle_deg: rd(2 * cones[0].semiAngle * DEG, 2) });
      } else if (radii.length > 1) {
        const big = cyls.filter((f) => Math.abs(f.radius - radii[radii.length - 1]) < 1e-3);
        Object.assign(d, { type: "counterbored_hole", counterbore_diameter: rd(2 * radii[radii.length - 1]),
          counterbore_depth: rd(Math.max(...big.map((f) => f.axial[1])) - Math.min(...big.map((f) => f.axial[0]))) });
      }
      return d;
    }
    if (planes.length === 2 && cyls.length === 2 && !cones.length && !others.length &&
        Math.abs(cyls[0].radius - cyls[1].radius) < 1e-3 && dot(planes[0].normal, planes[1].normal) < -0.9999) {
      const dc = radialOf(cyls[1].origin, cyls[0].origin, cyls[0].axis);
      return { type: "obround_slot", length: rd(norm(dc) + 2 * cyls[0].radius), width: rd(2 * cyls[0].radius),
        direction: rv(canonDir(dc)), ...base };
    }
    if (planes.length === 4 && !cones.length && !others.length && (cyls.length === 0 || cyls.length === 4)) {
      const dims = this.rectDims(planes);
      if (dims) {
        if (!cyls.length) return { type: "rectangular_cutout", length: rd(dims[0]), width: rd(dims[1]),
          direction: rv(dims[2]), ...base };
        if (cyls.every((f) => Math.abs(f.radius - cyls[0].radius) < 1e-3))
          return { type: "rounded_rect_cutout", length: rd(dims[0]), width: rd(dims[1]),
            corner_radius: rd(cyls[0].radius), direction: rv(dims[2]), ...base };
      }
    }
    if (planes.length && !cyls.length && !cones.length && !others.length) {
      const names = { 3: "triangular", 5: "pentagonal", 6: "hexagonal" };
      return { type: "polygonal_cutout", sides: planes.length,
        shape: names[planes.length] || `${planes.length}-sided`, ...base };
    }
    return { type: "irregular_cutout",
      boundary_surface_counts: { plane: planes.length, cylinder: cyls.length, cone: cones.length, other: others.length },
      ...base };
  }

  rectDims(planes) {
    const pairs = [], used = new Set();
    for (let i = 0; i < planes.length; i++)
      for (let j = i + 1; j < planes.length; j++) {
        if (used.has(i) || used.has(j)) continue;
        if (dot(planes[i].normal, planes[j].normal) < -0.9999) {
          pairs.push([Math.abs(dot(sub(planes[i].origin, planes[j].origin), planes[i].normal)), planes[i].normal]);
          used.add(i); used.add(j);
        }
      }
    if (pairs.length !== 2 || Math.abs(dot(pairs[0][1], pairs[1][1])) > 1e-3) return null;
    pairs.sort((a, b) => b[0] - a[0]);
    return [pairs[0][0], pairs[1][0], canonDir(pairs[0][1])];
  }

  // -- contour features ---------------------------------------------------------------------
  contourFeatures() {
    const out = [];
    const left = this.faces.filter((f) => f.role === "unassigned" && (f.kind === "cylinder" || f.kind === "cone"));
    const uf = new UnionFind();
    for (const a of left) {
      uf.find(a.idx);
      for (const b of left)
        if (b.idx > a.idx && a.concave === b.concave && coaxial(a, b, 1e-3, 10 * this.linTol) &&
            Math.min(a.axial[1], b.axial[1]) - Math.max(a.axial[0], b.axial[0]) > -this.linTol) uf.union(a.idx, b.idx);
    }
    for (const grp of uf.groups(left.map((f) => f.idx))) {
      const fs = grp.map((i) => this.F.get(i));
      const f0 = fs[0];
      const cover = angularCoverage(fs, f0.axis, f0.origin);
      const depth = Math.max(...fs.map((f) => f.axial[1])) - Math.min(...fs.map((f) => f.axial[0]));
      let type;
      if (f0.kind === "cone") type = "chamfer_or_cone";
      else if (f0.concave) type = cover < 358 ? "round_notch" : "round_hole";
      else type = Math.abs(depth - this.t) <= this.tTol ? "corner_round" : "convex_round";
      const id = `N${out.length + 1}`;
      for (const f of fs) { f.role = "contour"; f.feature = id; }
      out.push({ id, type, radius: rd(f0.radius), arc_deg: rd(cover, 1), depth: rd(depth), axis: rv(f0.axis),
        axis_point: rv(f0.origin), walls: this.wallsTouching(fs) });
    }
    return out;
  }

  unclassifiedRegions() {
    const left = this.faces.filter((f) => f.role === "unassigned").map((f) => f.idx);
    const leftSet = new Set(left);
    const uf = new UnionFind();
    for (const i of left) { uf.find(i); for (const j of this.nbrs(i)) if (leftSet.has(j)) uf.union(i, j); }
    return uf.groups(left).map((grp, k) => {
      const fs = grp.map((i) => this.F.get(i));
      const area = fs.reduce((s, f) => s + f.area, 0);
      const c = mul(fs.reduce((s, f) => add(s, mul(f.centroid, f.area)), [0, 0, 0]), 1 / Math.max(area, 1e-12));
      const kinds = {};
      for (const f of fs) { kinds[f.kind] = (kinds[f.kind] || 0) + 1; f.role = "unclassified"; f.feature = `U${k + 1}`; }
      return { id: `U${k + 1}`, hint: "form feature (emboss/louver/lance/dimple) or non-uniform region",
        surface_counts: kinds, area: rd(area), center: rv(c), faces: [...grp].sort((a, b) => a - b) };
    });
  }

  // -- topology ----------------------------------------------------------------------------------
  wallExtent(w, axisDir = null) {
    const oc = this.oc, T = oc.TopAbs_ShapeEnum;
    const side = w.sides.A.length ? w.sides.A : w.sides.B;
    const pts = [];
    for (const i of side)
      for (const v of explore(oc, oc.BRepTools.OuterWire(this.F.get(i).face), T.TopAbs_VERTEX))
        pts.push(P3(oc.BRep_Tool.Pnt(oc.TopoDS.Vertex(v))));
    const n = w.normal;
    if (!axisDir) {
      let best = [0, null];
      for (const i of side)
        for (const e of explore(oc, oc.BRepTools.OuterWire(this.F.get(i).face), T.TopAbs_EDGE)) {
          const c = new oc.BRepAdaptor_Curve(oc.TopoDS.Edge(e));
          if (c.GetType() === oc.GeomAbs_CurveType.GeomAbs_Line) {
            const p0 = P3(c.Value(c.FirstParameter())), p1 = P3(c.Value(c.LastParameter()));
            const L = norm(sub(p1, p0));
            if (L > best[0]) best = [L, unit(sub(p1, p0))];
          }
        }
      axisDir = best[1] || perpBasis(n)[0];
    }
    const a = unit(sub(axisDir, mul(n, dot(axisDir, n))));
    const b = cross(n, a);
    if (!pts.length) return [0, 0, a, b];
    const pa = pts.map((p) => dot(p, a)), pb = pts.map((p) => dot(p, b));
    return [Math.max(...pa) - Math.min(...pa), Math.max(...pb) - Math.min(...pb), a, b];
  }

  topology(walls, bends) {
    if (!walls.length) return {};
    const base = walls[0];
    const flip = { A: "B", B: "A" };
    const top = new Map([[base.id, "A"]]);
    const parent = new Map([[base.id, null]]);
    const queue = [base.id];
    const nbrSet = (ids) => { const s = new Set(); for (const i of ids) for (const n of this.nbrs(i)) s.add(n); return s; };
    while (queue.length) {
      const wid = queue.shift();
      for (const bid of this.W.get(wid).bends) {
        const b = this.B.get(bid);
        const others = b.walls.filter((x) => x !== wid);
        if (!others.length || top.has(others[0])) continue;
        const nxt = others[0], wFrom = this.W.get(wid), wTo = this.W.get(nxt);
        let innerFrom, innerTo;
        if (b.innerFaces.length) {
          const s = nbrSet(b.innerFaces);
          innerFrom = this.sideOf(wFrom, s); innerTo = this.sideOf(wTo, s);
        } else {
          const s = nbrSet(b.outerFaces);
          innerFrom = flip[this.sideOf(wFrom, s)]; innerTo = flip[this.sideOf(wTo, s)];
        }
        const up = innerFrom === top.get(wid);
        top.set(nxt, up ? innerTo : flip[innerTo] || "A");
        Object.assign(b.report, { direction: up ? "up" : "down", from_wall: wid, to_wall: nxt });
        parent.set(nxt, [wid, bid]);
        queue.push(nxt);
      }
    }
    for (const w of walls) {
      const axis = w.bends.length ? this.B.get(w.bends[0]).axis : null;
      const [L, Wd, a, b] = this.wallExtent(w, axis);
      const nTop = (top.get(w.id) || "A") === "A" ? w.normal : neg(w.normal);
      w.extent = [L, Wd, a, b];
      const p = parent.get(w.id);
      w.report = { id: w.id, role: w === base ? "base" : "flange", area: rd(w.area), size: [rd(L), rd(Wd)],
        size_axes: [rv(a), rv(b)], top_normal: rv(nTop), bends: w.bends, face_count: w.faces.length,
        connected: top.has(w.id), parent: p ? p[0] : null };
    }
    const unconnected = walls.filter((w) => !top.has(w.id)).map((w) => w.id);
    if (unconnected.length) this.warnings.push(`walls not connected to base by bends: ${unconnected.join(", ")}`);

    const offsets = [];
    for (const w of walls) {
      if (w.bends.length !== 2 || w === base) continue;
      const [b1, b2] = w.bends.map((x) => this.B.get(x));
      const d1 = b1.report.direction, d2 = b2.report.direction;
      if (!d1 || d1 === d2 || Math.abs(b1.angle - b2.angle) > 1) continue;
      const w1 = b1.walls.filter((x) => x !== w.id), w2 = b2.walls.filter((x) => x !== w.id);
      if (!w1.length || !w2.length) continue;
      const A = this.W.get(w1[0]), B = this.W.get(w2[0]);
      if (Math.abs(Math.abs(dot(A.normal, B.normal)) - 1) > 1e-3) continue;
      const mids = [A, B].map((W_) => {
        const f = this.F.get(W_.faces[0]);
        return dot(sub(f.origin, mul(f.normal, this.t / 2)), A.normal);
      });
      const h = Math.abs(mids[0] - mids[1]);
      offsets.push({ type: h > 5 * this.t ? "offset" : "joggle", middle_wall: w.id, bends: w.bends,
        offset_height_mid: rd(h), outer_walls: [A.id, B.id] });
    }
    let bendFlat = 0;
    for (const b of bends) bendFlat += (b.angle / DEG) * (b.ri + this.k * this.t) * (b.report.effective_length || 0);
    const midArea = walls.reduce((s, w) => s + w.area, 0);
    const topo = { base_wall: base.id, wall_tree: this.treeText(base.id, parent), offsets,
      developed_area_estimate: rd(midArea + bendFlat, 2) };
    const chain = this.flatBlank(walls, bends);
    if (chain) topo.flat_blank_estimate = chain;
    return topo;
  }

  treeText(base, parent) {
    const children = new Map();
    for (const [w, p] of parent) if (p) { if (!children.has(p[0])) children.set(p[0], []); children.get(p[0]).push([w, p[1]]); }
    const lines = [`${base} (base)`];
    const rec = (w, depth) => {
      for (const [c, b] of children.get(w) || []) {
        const br = this.B.get(b).report;
        lines.push(`${"  ".repeat(depth)}└─ ${b} (${br.type}, ${br.angle_deg}°, R${br.inner_radius}, ${br.direction || "?"}) → ${c}`);
        rec(c, depth + 1);
      }
    };
    rec(base, 1);
    return lines;
  }

  flatBlank(walls, bends) {
    if (!bends.length) {
      if (walls.length === 1) return { length: rd(walls[0].extent[0]), width: rd(walls[0].extent[1]), method: "single wall" };
      return null;
    }
    const a0 = bends[0].axis;
    if (bends.some((b) => Math.abs(Math.abs(dot(b.axis, a0)) - 1) > 1e-3)) return null;
    if (walls.some((w) => w.bends.length > 2) || bends.length !== walls.length - 1) return null;
    let total = 0;
    const widths = [];
    for (const w of walls) { const [L, Wd] = this.wallExtent(w, a0); total += Wd; widths.push(L); }
    const ba = bends.reduce((s, b) => s + b.report.bend_allowance, 0);
    return { length: rd(total + ba), width: rd(Math.max(...widths)), method: "sum of flange lengths + bend allowances",
      note: "flange lengths measured on the wall faces; assumes straight bend lines" };
  }

  summary(walls, bends, collars, cutouts, contour, unclassified, topo) {
    const s = {};
    const inc = (k, n = 1) => { if (n) s[k] = (s[k] || 0) + n; };
    inc("wall", walls.length);
    for (const b of bends) inc(b.kind);
    inc("extruded_hole", collars.length);
    for (const c of cutouts) inc(c.type);
    for (const c of contour) inc(c.type);
    for (const o of (topo && topo.offsets) || []) inc(o.type);
    inc("unclassified", unclassified.length);
    return s;
  }

  // -- geometry for the viewer ---------------------------------------------------------------------
  exportMesh() {
    const oc = this.oc, T = oc.TopAbs_ShapeEnum, CT = oc.GeomAbs_CurveType;
    const faces = this.faces.map((f) => ({ idx: f.idx, role: f.role, feature: f.feature, kind: f.kind,
      pos: Float32Array.from(f.mesh.pos), index: f.mesh.idx }));
    const seg = [];
    this.eIndex.items.forEach((es) => {
      const c = new oc.BRepAdaptor_Curve(oc.TopoDS.Edge(es));
      const t0 = c.FirstParameter(), t1 = c.LastParameter();
      const n = c.GetType() === CT.GeomAbs_Line ? 2 : 33;
      let prev = null;
      for (let k = 0; k < n; k++) {
        const p = P3(c.Value(t0 + ((t1 - t0) * k) / (n - 1)));
        if (prev) seg.push(...prev, ...p);
        prev = p;
      }
      c.delete();
    });
    return { faces, edges: Float32Array.from(seg) };
  }
}

// ---------------------------------------------------------------- public API
export function readStep(oc, bytes, name = "/input.step") {
  oc.FS.writeFile(name, bytes);
  const reader = new oc.STEPControl_Reader();
  const st = reader.ReadFile(name);
  if (st !== oc.IFSelect_ReturnStatus.IFSelect_RetDone) throw new Error("Could not read the STEP file (status " + String(st) + ")");
  reader.TransferRoots(new oc.Message_ProgressRange());
  const shape = reader.OneShape();
  try { oc.FS.unlink(name); } catch (e) { /* ignore */ }
  return shape;
}

export function recognizeShape(oc, shape, opts = {}) {
  const out = [];
  let k = 0;
  for (const s of explore(oc, shape, oc.TopAbs_ShapeEnum.TopAbs_SOLID)) {
    k += 1;
    const rec = new SheetMetalRecognizer(oc, oc.TopoDS.Solid(s), opts);
    const res = rec.run();
    res.solid = k;
    out.push({ result: res, recognizer: rec });
  }
  return out;
}
