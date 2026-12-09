// General (surface-type independent) analysis for formed / drawn sheet metal.
// JavaScript port of smfr/formed.py: same steps, same thresholds.
//  1. mesh nodes with exact surface normals   2. rays into the material -> skins, t
//  3. two sides (2-colouring)   4. Gauss map -> flat / single / double curved
//  5. regions: walls, bends (circle fit), formed (drawn) regions   6. holes = boundary loops
//  7. developable? blank area = volume / t

const RAYS_PER_FACE = 12;
const SKIN_TOL = 0.10;
const SKIN_SHARE = 0.5;
const FLAT_DEG = 2.0;
const SINGLE_RATIO = 0.03;
const AXIS_DEG = 5.0;
const RADIUS_REL = 0.15;
const DEVELOPABLE_SHARE = 0.02;

// ---------------------------------------------------------------- small maths
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const mul = (a, s) => [a[0] * s, a[1] * s, a[2] * s];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm = (a) => Math.hypot(a[0], a[1], a[2]);
const unit = (a) => { const n = norm(a); return n > 1e-300 ? mul(a, 1 / n) : a; };
const DEG = 180 / Math.PI;

function rd(x, n = 3) {
  if (x === null || x === undefined || Number.isNaN(x)) return null;
  const f = 10 ** n;
  return Math.round(x * f) / f + 0;
}
const rv = (v, n = 3) => v.map((c) => rd(c, n));
const canon = (a) => { for (const c of a) if (Math.abs(c) > 1e-9) return c < 0 ? mul(a, -1) : a; return a; };
function perpBasis(a) {
  const h = Math.abs(a[0]) < 0.9 ? [1, 0, 0] : [0, 1, 0];
  const x = unit(cross(a, h));
  return [x, cross(a, x)];
}
const ptp = (arr) => { let lo = Infinity, hi = -Infinity; for (const v of arr) { if (v < lo) lo = v; if (v > hi) hi = v; } return hi - lo; };
const sumBy = (arr, f) => arr.reduce((s, x) => s + f(x), 0);
const byStr = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

// symmetric 3x3 eigen-decomposition (Jacobi): ascending values, vectors as columns
function eigh3(A) {
  const a = A.map((r) => [...r]);
  const V = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
  for (let sweep = 0; sweep < 50; sweep++) {
    const off = a[0][1] ** 2 + a[0][2] ** 2 + a[1][2] ** 2;
    if (off < 1e-30) break;
    for (const [p, q] of [[0, 1], [0, 2], [1, 2]]) {
      if (Math.abs(a[p][q]) < 1e-300) continue;
      const th = (a[q][q] - a[p][p]) / (2 * a[p][q]);
      const t = Math.sign(th || 1) / (Math.abs(th) + Math.sqrt(th * th + 1));
      const c = 1 / Math.sqrt(t * t + 1), s = t * c;
      for (let k = 0; k < 3; k++) {
        const akp = a[k][p], akq = a[k][q];
        a[k][p] = c * akp - s * akq; a[k][q] = s * akp + c * akq;
      }
      for (let k = 0; k < 3; k++) {
        const apk = a[p][k], aqk = a[q][k];
        a[p][k] = c * apk - s * aqk; a[q][k] = s * apk + c * aqk;
      }
      for (let k = 0; k < 3; k++) {
        const vkp = V[k][p], vkq = V[k][q];
        V[k][p] = c * vkp - s * vkq; V[k][q] = s * vkp + c * vkq;
      }
    }
  }
  const order = [0, 1, 2].sort((i, j) => a[i][i] - a[j][j]);
  return { values: order.map((i) => a[i][i]), vectors: order.map((i) => [V[0][i], V[1][i], V[2][i]]) };
}

function solve3(M, b) {          // Gaussian elimination with partial pivoting
  const A = M.map((r, i) => [...r, b[i]]);
  for (let c = 0; c < 3; c++) {
    let p = c;
    for (let r = c + 1; r < 3; r++) if (Math.abs(A[r][c]) > Math.abs(A[p][c])) p = r;
    [A[c], A[p]] = [A[p], A[c]];
    if (Math.abs(A[c][c]) < 1e-300) return [0, 0, 0];
    for (let r = c + 1; r < 3; r++) {
      const f = A[r][c] / A[c][c];
      for (let k = c; k < 4; k++) A[r][k] -= f * A[c][k];
    }
  }
  const x = [0, 0, 0];
  for (let r = 2; r >= 0; r--) {
    let s = A[r][3];
    for (let k = r + 1; k < 3; k++) s -= A[r][k] * x[k];
    x[r] = s / A[r][r];
  }
  return x;
}

// weighted mean and covariance of 3-vectors stored flat
function wcov(V, w) {
  let W = 0; const m = [0, 0, 0];
  for (let i = 0; i < w.length; i++) { W += w[i]; for (let k = 0; k < 3; k++) m[k] += w[i] * V[3 * i + k]; }
  for (let k = 0; k < 3; k++) m[k] /= W;
  const C = [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
  for (let i = 0; i < w.length; i++) {
    const d = [V[3 * i] - m[0], V[3 * i + 1] - m[1], V[3 * i + 2] - m[2]];
    for (let r = 0; r < 3; r++) for (let c = 0; c < 3; c++) C[r][c] += w[i] * d[r] * d[c];
  }
  for (let r = 0; r < 3; r++) for (let c = 0; c < 3; c++) C[r][c] /= W;
  return { mean: m, C };
}

function percentile(arr, p) {     // numpy 'linear'
  const s = Float64Array.from(arr).sort();
  if (!s.length) return 0;
  const pos = (s.length - 1) * p / 100, lo = Math.floor(pos), hi = Math.ceil(pos);
  return s[lo] + (s[hi] - s[lo]) * (pos - lo);
}

function coverageDeg(angles) {
  const a = angles.map((x) => ((x % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI)).sort((p, q) => p - q);
  if (a.length < 2) return 0;
  let gap = a[0] + 2 * Math.PI - a[a.length - 1];
  for (let i = 1; i < a.length; i++) gap = Math.max(gap, a[i] - a[i - 1]);
  return (2 * Math.PI - gap) * DEG;
}

class UF {                        // same tie-breaking as smfr/formed.py _UF
  constructor() { this.p = new Map(); }
  find(x) {
    if (!this.p.has(x)) this.p.set(x, x);
    while (this.p.get(x) !== x) { this.p.set(x, this.p.get(this.p.get(x))); x = this.p.get(x); }
    return x;
  }
  union(a, b) { const ra = this.find(a), rb = this.find(b); if (ra !== rb) this.p.set(Math.max(ra, rb), Math.min(ra, rb)); }
  groups(items) {
    const g = new Map();
    for (const i of items) { const r = this.find(i); if (!g.has(r)) g.set(r, []); g.get(r).push(i); }
    return [...g.values()].map((v) => v.sort((a, b) => a - b)).sort((a, b) => a[0] - b[0]);
  }
}

function* explore(oc, shape, kind) {
  const ex = new oc.TopExp_Explorer(shape, kind, oc.TopAbs_ShapeEnum.TopAbs_SHAPE);
  for (; ex.More(); ex.Next()) yield ex.Current();
  ex.delete();
}
const countKinds = (kinds) => {
  const d = {};
  for (const k of kinds) d[k] = (d[k] || 0) + 1;
  return Object.fromEntries(Object.keys(d).sort(byStr).map((k) => [k, d[k]]));
};
const idKey = (s) => [s[0], parseInt(s.slice(1), 10)];

// ---------------------------------------------------------------- analysis
export class FormedAnalysis {
  constructor(rec) {
    this.rec = rec;
    this.oc = rec.oc;
    this.F = rec.F;
    this.diag = norm(sub(rec.bbox[1], rec.bbox[0]));
    this.linTol = rec.linTol;
    this.k = rec.k;
    this.warnings = [];
    this.mesh();
  }

  nbrs(i) { return this.rec.nbrs(i); }

  // -- 1. mesh: the recognizer already meshed the solid (same parameters as Python)
  mesh() {
    const oc = this.oc;
    this.M = new Map();
    for (const f of this.rec.faces) {
      const loc = new oc.TopLoc_Location();
      let tri;
      try { tri = oc.BRep_Tool.Triangulation(f.face, loc, 0); } catch (e) { tri = null; }
      if (!tri || tri.isNull?.() || tri.NbTriangles() === 0 || !tri.HasUVNodes()) continue;
      const tr = loc.Transformation();
      const gf = new oc.BRepGProp_Face(f.face, false);
      const nn = tri.NbNodes(), nt = tri.NbTriangles();
      const P = new Float64Array(3 * nn), N = new Float64Array(3 * nn);
      const q = new oc.gp_Pnt(), v = new oc.gp_Vec();
      for (let i = 1; i <= nn; i++) {
        const p = tri.Node(i).Transformed(tr);
        P[3 * i - 3] = p.X(); P[3 * i - 2] = p.Y(); P[3 * i - 1] = p.Z();
        const uv = tri.UVNode(i);
        gf.Normal(uv.X(), uv.Y(), q, v);
        const m = v.Magnitude();
        if (m > 1e-12) { N[3 * i - 3] = v.X() / m; N[3 * i - 2] = v.Y() / m; N[3 * i - 1] = v.Z() / m; }
      }
      const I = new Uint32Array(3 * nt);
      for (let i = 1; i <= nt; i++) {
        const t = tri.Triangle(i);
        I[3 * i - 3] = t.Value(1) - 1; I[3 * i - 2] = t.Value(2) - 1; I[3 * i - 1] = t.Value(3) - 1;
      }
      this.M.set(f.idx, this.meshRecord(P, N, I));
    }
  }

  meshRecord(P, N, I) {
    const nt = I.length / 3, nn = P.length / 3;
    const a = new Float64Array(3 * nt), e1 = new Float64Array(3 * nt), e2 = new Float64Array(3 * nt);
    const area = new Float64Array(nt), tn = new Float64Array(3 * nt), tc = new Float64Array(3 * nt);
    const w = new Float64Array(nn);
    for (let t = 0; t < nt; t++) {
      const i0 = I[3 * t], i1 = I[3 * t + 1], i2 = I[3 * t + 2];
      const A = [P[3 * i0], P[3 * i0 + 1], P[3 * i0 + 2]];
      const B = [P[3 * i1], P[3 * i1 + 1], P[3 * i1 + 2]];
      const C = [P[3 * i2], P[3 * i2 + 1], P[3 * i2 + 2]];
      const u = sub(B, A), v = sub(C, A);
      const ar = norm(cross(u, v)) / 2;
      area[t] = ar;
      let n = [0, 0, 0];
      for (const k of [i0, i1, i2]) n = add(n, [N[3 * k], N[3 * k + 1], N[3 * k + 2]]);
      const ln = Math.max(norm(n), 1e-300);
      for (let k = 0; k < 3; k++) {
        a[3 * t + k] = A[k]; e1[3 * t + k] = u[k]; e2[3 * t + k] = v[k];
        tn[3 * t + k] = n[k] / ln; tc[3 * t + k] = (A[k] + B[k] + C[k]) / 3;
      }
      w[i0] += ar / 3; w[i1] += ar / 3; w[i2] += ar / 3;
    }
    const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    for (let i = 0; i < nn; i++) for (let k = 0; k < 3; k++) {
      lo[k] = Math.min(lo[k], P[3 * i + k]); hi[k] = Math.max(hi[k], P[3 * i + k]);
    }
    return { P, N, I, a, e1, e2, area, tn, tc, w, lo, hi, nt, nn };
  }

  // -- 2. rays -----------------------------------------------------------------------
  cast(o, d, lmax, from) {
    let best = [null, null];
    for (let c = 0; c < this.ids.length; c++) {
      const idx = this.ids[c];
      if (idx === from) continue;
      const m = this.M.get(idx);
      let tmin = -Infinity, tmax = Infinity;
      for (let k = 0; k < 3; k++) {
        const lo = m.lo[k] - this.linTol, hi = m.hi[k] + this.linTol;
        if (d[k] === 0) { if (o[k] < lo || o[k] > hi) { tmin = Infinity; break; } continue; }
        const t1 = (lo - o[k]) / d[k], t2 = (hi - o[k]) / d[k];
        tmin = Math.max(tmin, Math.min(t1, t2)); tmax = Math.min(tmax, Math.max(t1, t2));
      }
      if (!(tmax >= Math.max(tmin, 0) && tmin <= lmax)) continue;
      const { a, e1, e2, nt } = m;
      for (let t = 0; t < nt; t++) {
        const j = 3 * t;
        const px = d[1] * e2[j + 2] - d[2] * e2[j + 1], py = d[2] * e2[j] - d[0] * e2[j + 2], pz = d[0] * e2[j + 1] - d[1] * e2[j];
        const det = e1[j] * px + e1[j + 1] * py + e1[j + 2] * pz;
        if (Math.abs(det) <= 1e-14) continue;
        const idet = 1 / det;
        const sx = o[0] - a[j], sy = o[1] - a[j + 1], sz = o[2] - a[j + 2];
        const u = (sx * px + sy * py + sz * pz) * idet;
        if (u < -1e-9) continue;
        const qx = sy * e1[j + 2] - sz * e1[j + 1], qy = sz * e1[j] - sx * e1[j + 2], qz = sx * e1[j + 1] - sy * e1[j];
        const v = (qx * d[0] + qy * d[1] + qz * d[2]) * idet;
        if (v < -1e-9 || u + v > 1 + 1e-9) continue;
        const w = (e2[j] * qx + e2[j + 1] * qy + e2[j + 2] * qz) * idet;
        if (w > 1e-9 && w <= lmax && (best[0] === null || w < best[0])) best = [w, idx];
      }
    }
    return best;
  }

  rays(lmax) {
    this.ids = [...this.M.keys()].sort((a, b) => a - b);
    this.hits = new Map();
    for (const idx of this.ids) {
      const m = this.M.get(idx);
      const order = [...Array(m.nt).keys()].sort((p, q) => m.area[q] - m.area[p] || p - q).slice(0, RAYS_PER_FACE);
      this.hits.set(idx, order.map((k) => {
        const o = [m.tc[3 * k], m.tc[3 * k + 1], m.tc[3 * k + 2]];
        const d = [-m.tn[3 * k], -m.tn[3 * k + 1], -m.tn[3 * k + 2]];
        return this.cast(o, d, lmax, idx);
      }));
    }
  }

  thickness() {
    const votes = [];
    for (const [idx, hs] of this.hits)
      for (const [d] of hs) if (d !== null) votes.push([d, this.F.get(idx).area / hs.length]);
    if (!votes.length) return null;
    votes.sort((p, q) => p[0] - q[0] || p[1] - q[1]);
    const clusters = [];
    for (const [d, w] of votes) {
      const c = clusters[clusters.length - 1];
      if (c && d - c[2] <= 0.03 * c[2]) { c[0] += w; c[1] += w * d; }
      else clusters.push([w, w * d, d]);
    }
    let best = clusters[0];
    for (const c of clusters) if (c[0] > best[0]) best = c;
    return best[1] / best[0];
  }

  // -- main -------------------------------------------------------------------------------
  run() {
    const rec = this.rec, oc = this.oc;
    for (const f of rec.faces) { f.role = "unassigned"; f.feature = null; }
    const hint = rec.userT || rec.t || null;
    let tRay = null;
    if (hint) {
      this.rays(3 * hint);
      tRay = this.thickness();
      if (tRay === null || Math.abs(tRay - hint) > 0.03 * hint) tRay = null;
    }
    if (tRay === null) { this.rays(this.diag); tRay = this.thickness(); }
    let t = tRay, src = "detected (ray casting)";
    if (rec.userT) { t = Number(rec.userT); src = "user"; }
    else if (rec.t && tRay && Math.abs(rec.t - tRay) <= 0.03 * tRay) { t = rec.t; src = "detected"; }
    if (t === null) return { is_sheet_metal: false, reason: "no constant wall thickness found" };
    this.t = t;
    rec.t = t; rec.tTol = Math.max(0.02 * t, 5 * this.linTol);
    const tol = Math.max(SKIN_TOL * t, 5 * this.linTol);
    this.partners = new Map();
    for (const [idx, hs] of this.hits) {
      const good = hs.filter(([d]) => d !== null && Math.abs(d - t) <= tol).map(([, j]) => j);
      if (hs.length && good.length >= SKIN_SHARE * hs.length) this.partners.set(idx, good);
    }
    const skin = new Set(this.partners.keys());
    const total = sumBy(rec.faces, (f) => f.area);
    const skinArea = sumBy([...skin], (i) => this.F.get(i).area);
    const side = this.sides(skin);
    const A = [...skin].filter((i) => side.get(i) === 0).sort((a, b) => a - b);
    const B = [...skin].filter((i) => side.get(i) === 1).sort((a, b) => a - b);
    const areaA = sumBy(A, (i) => this.F.get(i).area), areaB = sumBy(B, (i) => this.F.get(i).area);
    const dims = sub(rec.bbox[1], rec.bbox[0]).sort((a, b) => a - b);
    const isSm = skinArea / total > 0.7 && A.length > 0 && B.length > 0 && !(t > 0.2 * dims[1]);
    const out = { thickness: rd(t, 4), thickness_source: src, analysis: "formed",
      skin_area_ratio: rd(skinArea / total), is_sheet_metal: isSm };
    if (!isSm) { out.reason = "faces do not pair up into two skins at a constant distance"; return out; }

    this.A = new Set(A);
    const cls = new Map(A.map((i) => [i, this.classify(i)]));
    const regions = this.regions(A, cls);
    const walls = regions.filter((g) => g.kind === "wall");
    const bends = regions.filter((g) => g.kind === "bend");
    const formed = regions.filter((g) => g.kind === "formed");
    const collars = regions.filter((g) => g.kind === "collar");
    walls.forEach((g, k) => { g.id = `W${k + 1}`; });
    bends.forEach((g, k) => { g.id = `B${k + 1}`; });
    formed.forEach((g, k) => { g.id = `F${k + 1}`; });
    collars.forEach((g, k) => { g.id = `X${k + 1}`; });
    for (const g of regions) g.nbrs = g.nbIdx.map((j) => regions[j].id).sort(byStr);
    const cands = [...walls.slice(0, 1), ...formed.slice(0, 1)];
    const base = cands.length ? cands.reduce((p, q) => (q.area > p.area ? q : p)) : null;
    const all = this.nodes(A);
    this.drawDir = canon(unit(this.wsum(all.N, all.w)));
    this.assignRoles(regions, B);
    for (const g of regions) g.report = this.report(g, base);
    const holes = this.holes();
    rec.wallOf = this.regionOf;
    const contour = rec.contourFeatures();
    const unclassified = this.leftovers(t);

    const rid = new Map(regions.map((g) => [g.id, g]));
    for (const b of bends) {
      b.report.connects = b.nbrs.filter((h) => rid.get(h).kind !== "bend");
      if (!b.report.connects.length) this.warnings.push(`${b.id}: touches no wall or formed region`);
    }
    const [tree, reached] = base ? this.tree(base, regions) : [[], new Set()];
    for (const w of walls) {
      w.report.bends = w.nbrs.filter((h) => rid.get(h).kind === "bend");
      w.report.connected = reached.has(w.id);
    }
    for (const f of formed) f.report.connects = f.nbrs.filter((h) => rid.get(h).kind !== "formed");

    const formedArea = sumBy(formed, (g) => g.area);
    const developable = formedArea <= DEVELOPABLE_SHARE * areaA;
    const props = new oc.GProp_GProps();
    oc.BRepGProp.VolumeProperties(rec.solid, props, false, false, false);
    const vol = props.Mass();
    const proj = []; for (let i = 0; i < all.w.length; i++) proj.push(all.P[3 * i] * this.drawDir[0] + all.P[3 * i + 1] * this.drawDir[1] + all.P[3 * i + 2] * this.drawDir[2]);
    const topo = { base_wall: base ? base.id : null, wall_tree: tree, offsets: [],
      draw_direction: rv(this.drawDir), draw_depth: rd(ptp(proj)), merged_transition_patches: this.absorbed,
      developed_area_estimate: rd(vol / t, 2), developable, side_areas: [rd(areaA, 1), rd(areaB, 1)] };
    if (developable) {
      topo.blank_note = "all skin regions are flat or single-curved: the part can be unfolded; blank area = volume / t";
    } else {
      topo.blank_note = `${formed.length} double-curved (stretched/drawn) region(s), ${(100 * formedArea / areaA).toFixed(0)}% ` +
        "of the sheet: the part cannot be unfolded exactly. Blank area estimated from volume / t (constant " +
        "thickness); a real blank needs forming simulation or trials.";
      this.warnings.push("not developable: no exact flat pattern");
    }
    const summary = {};
    const inc = (k, n = 1) => { summary[k] = (summary[k] || 0) + n; };
    inc("wall", walls.length);
    for (const b of bends) inc(b.report.type);
    inc("formed_region", formed.length);
    inc("extruded_hole", collars.length);
    for (const c of holes) inc(c.type);
    for (const c of contour) inc(c.type);
    inc("unclassified", unclassified.length);
    for (const k of Object.keys(summary)) if (!summary[k]) delete summary[k];
    Object.assign(out, {
      process: developable ? "bent (press brake)" : "stamped / drawn",
      sheet_area_ratio: rd(skinArea / total),
      walls: walls.map((g) => g.report), bends: bends.map((g) => g.report),
      formed_regions: formed.map((g) => g.report), extruded_holes: collars.map((g) => g.report),
      cutouts: holes, contour_features: contour, unclassified_features: unclassified,
      topology: topo, summary, warnings: this.warnings,
    });
    return out;
  }

  // -- 3. sides ------------------------------------------------------------------------------
  sides(skin) {
    const side = new Map();
    let conflicts = 0;
    const order = [...skin].sort((i, j) => rd(this.F.get(j).area, 6) - rd(this.F.get(i).area, 6) || i - j);
    for (const st of order) {
      if (side.has(st)) continue;
      side.set(st, 0);
      const stack = [st];
      while (stack.length) {
        const i = stack.pop();
        for (const j of [...this.nbrs(i)].sort((a, b) => a - b)) {
          if (!skin.has(j)) continue;
          if (!side.has(j)) { side.set(j, side.get(i)); stack.push(j); }
          else if (side.get(j) !== side.get(i)) conflicts++;
        }
        for (const j of this.partners.get(i)) {
          if (!skin.has(j)) continue;
          if (!side.has(j)) { side.set(j, 1 - side.get(i)); stack.push(j); }
          else if (side.get(j) === side.get(i)) conflicts++;
        }
      }
    }
    if (conflicts) this.warnings.push(`${conflicts} side conflicts between skin faces (hem or touching layers?)`);
    return side;
  }

  // -- 4. curvature class ------------------------------------------------------------------------
  wsum(N, w) {
    const s = [0, 0, 0];
    for (let i = 0; i < w.length; i++) for (let k = 0; k < 3; k++) s[k] += w[i] * N[3 * i + k];
    return s;
  }

  classify(i) {
    const m = this.M.get(i);
    const mean = unit(this.wsum(m.N, m.w));
    let mn = 1;
    for (let k = 0; k < m.nn; k++) mn = Math.min(mn, m.N[3 * k] * mean[0] + m.N[3 * k + 1] * mean[1] + m.N[3 * k + 2] * mean[2]);
    const spread = Math.acos(Math.min(1, mn)) * DEG;
    if (spread <= FLAT_DEG) return "flat";
    const ev = eigh3(wcov(m.N, m.w).C).values;
    return ev[0] <= SINGLE_RATIO ** 2 * ev[2] ? "single" : "double";
  }

  // -- 5. regions ------------------------------------------------------------------------------------
  nodes(ids) {
    const ms = ids.map((i) => this.M.get(i));
    const n = sumBy(ms, (m) => m.nn);
    const P = new Float64Array(3 * n), N = new Float64Array(3 * n), w = new Float64Array(n);
    let o = 0;
    for (const m of ms) { P.set(m.P, 3 * o); N.set(m.N, 3 * o); w.set(m.w, o); o += m.nn; }
    return { P, N, w };
  }

  bendFit(ids) {
    const { P, N, w } = this.nodes(ids);
    const { vectors } = eigh3(wcov(N, w).C);
    const axis = canon(vectors[0]);
    const [x, y] = perpBasis(axis);
    const M = [[0, 0, 0], [0, 0, 0], [0, 0, 0]], b = [0, 0, 0];
    const ang = [];
    let W = 0, S = 0, smin = Infinity, smax = -Infinity;
    for (let i = 0; i < w.length; i++) {
      const p = [P[3 * i], P[3 * i + 1], P[3 * i + 2]], n = [N[3 * i], N[3 * i + 1], N[3 * i + 2]];
      const px = dot(p, x), py = dot(p, y), nx = dot(n, x), ny = dot(n, y), wi = w[i];
      M[0][0] += wi; M[1][1] += wi; M[0][2] += wi * nx; M[1][2] += wi * ny; M[2][2] += wi * (nx * nx + ny * ny);
      b[0] += wi * px; b[1] += wi * py; b[2] += wi * (nx * px + ny * py);
      ang.push(Math.atan2(ny, nx));
      const s = dot(p, axis);
      W += wi; S += wi * s; smin = Math.min(smin, s); smax = Math.max(smax, s);
    }
    M[2][0] = M[0][2]; M[2][1] = M[1][2];
    const [cx, cy, rho] = solve3(M, b);
    const origin = add(add(mul(x, cx), mul(y, cy)), mul(axis, S / W));
    return { axis, origin, rho, angle: coverageDeg(ang), axial: [smin, smax] };
  }

  meanNormal(i) { const m = this.M.get(i); return unit(this.wsum(m.N, m.w)); }

  regions(A, cls) {
    const uf = new UF();
    const fit = new Map(A.filter((i) => cls.get(i) === "single").map((i) => [i, this.bendFit([i])]));
    const meanN = new Map(A.map((i) => [i, this.meanNormal(i)]));
    for (const i of A) {
      uf.find(i);
      for (const j of this.nbrs(i)) {
        if (!this.A.has(j) || j <= i || cls.get(i) !== cls.get(j)) continue;
        if (cls.get(i) === "flat" && dot(meanN.get(i), meanN.get(j)) < Math.cos(FLAT_DEG / DEG)) continue;
        if (cls.get(i) === "single") {
          const a = fit.get(i), b = fit.get(j);
          if (Math.abs(dot(a.axis, b.axis)) < Math.cos(AXIS_DEG / DEG) || a.rho * b.rho < 0 ||
            Math.abs(Math.abs(a.rho) - Math.abs(b.rho)) > RADIUS_REL * Math.max(Math.abs(a.rho), Math.abs(b.rho))) continue;
        }
        uf.union(i, j);
      }
    }
    const kindOf = { flat: "wall", single: "bend", double: "formed" };
    let regions = uf.groups(A).map((g) => ({ faces: g, kind: kindOf[cls.get(g[0])] }));
    const link = () => {
      const owner = new Map();
      regions.forEach((g, k) => { for (const i of g.faces) owner.set(i, k); });
      regions.forEach((g, k) => {
        const s = new Set();
        for (const i of g.faces) for (const j of this.nbrs(i)) if (owner.has(j) && owner.get(j) !== k) s.add(owner.get(j));
        g.nbIdx = [...s].sort((a, b) => a - b);
      });
    };
    link();
    for (const g of regions) {
      if (g.kind !== "bend") continue;
      Object.assign(g, this.bendFit(g.faces));
      if (g.angle >= 340) g.kind = g.nbIdx.length <= 1 ? "collar" : "formed";
    }
    let changed = true;
    while (changed) {
      changed = false;
      link();
      for (const g of regions) {
        if (g.kind !== "bend" || !g.nbIdx.length) continue;
        if (g.nbIdx.every((j) => regions[j].kind === "formed")) { g.kind = "formed"; changed = true; }
      }
      const uf2 = new UF();
      regions.forEach((g, k) => {
        uf2.find(k);
        if (g.kind === "formed") for (const j of g.nbIdx) if (regions[j].kind === "formed") uf2.union(k, j);
      });
      const merged = [];
      for (const grp of uf2.groups([...regions.keys()])) {
        if (grp.length > 1) changed = true;
        const faces = grp.flatMap((k) => regions[k].faces).sort((a, b) => a - b);
        merged.push({ ...regions[grp[0]], faces });
      }
      regions = merged;
    }
    for (const g of regions) g.area = sumBy(g.faces, (i) => this.F.get(i).area);
    this.absorbSmall(regions, link);
    regions.sort((p, q) => rd(q.area, 4) - rd(p.area, 4) || p.faces[0] - q.faces[0]);
    link();
    return regions;
  }

  small(g) {
    const t = this.t;
    if (g.kind === "wall") return g.area < 4 * t * t || Math.min(...this.extent(g.faces)) < t;
    if (g.kind === "bend") {
      const th = g.angle / DEG;
      return g.area < 4 * t * t || th < 1e-9 || g.area / (Math.abs(g.rho) * th) < t;
    }
    return false;
  }

  extent(ids) {
    const { P, N, w } = this.nodes(ids);
    const n = unit(this.wsum(N, w));
    const [x, y] = perpBasis(n);
    const { a } = this.planeAxes(P, w, x, y);
    const b = cross(n, a);
    const pa = [], pb = [];
    for (let i = 0; i < w.length; i++) {
      const p = [P[3 * i], P[3 * i + 1], P[3 * i + 2]];
      pa.push(dot(p, a)); pb.push(dot(p, b));
    }
    return [ptp(pa), ptp(pb)];
  }

  // principal in-plane direction of a set of points (2x2 PCA in the x,y frame)
  planeAxes(P, w, x, y) {
    let W = 0, mx = 0, my = 0;
    const q = [];
    for (let i = 0; i < w.length; i++) {
      const p = [P[3 * i], P[3 * i + 1], P[3 * i + 2]];
      const u = dot(p, x), v = dot(p, y);
      q.push([u, v]); W += w[i]; mx += w[i] * u; my += w[i] * v;
    }
    mx /= W; my /= W;
    let cxx = 0, cxy = 0, cyy = 0;
    q.forEach(([u, v], i) => { cxx += w[i] * (u - mx) ** 2; cxy += w[i] * (u - mx) * (v - my); cyy += w[i] * (v - my) ** 2; });
    cxx /= W; cxy /= W; cyy /= W;
    // largest eigenvector of [[cxx,cxy],[cxy,cyy]]
    const l = (cxx + cyy) / 2 + Math.sqrt(((cxx - cyy) / 2) ** 2 + cxy * cxy);
    let e = Math.abs(cxy) > 1e-300 ? [l - cyy, cxy] : (cxx >= cyy ? [1, 0] : [0, 1]);
    const ln = Math.hypot(e[0], e[1]); e = [e[0] / ln, e[1] / ln];
    return { a: unit(add(mul(x, e[0]), mul(y, e[1]))) };
  }

  // narrow transition patches (smaller than the sheet is thick) join a neighbour
  absorbSmall(regions, link) {
    const prio = { formed: 0, wall: 1, bend: 2, collar: 3 };
    this.absorbed = 0;
    for (;;) {
      link();
      const cand = [...regions.keys()].filter((k) => regions[k].nbIdx.length && this.small(regions[k]))
        .sort((p, q) => regions[p].area - regions[q].area || regions[p].faces[0] - regions[q].faces[0]);
      if (!cand.length) return;
      const k = cand[0], g = regions[k];
      const j = [...g.nbIdx].sort((p, q) => prio[regions[p].kind] - prio[regions[q].kind] ||
        regions[q].area - regions[p].area || p - q)[0];
      const h = regions[j];
      h.faces = [...h.faces, ...g.faces].sort((a, b) => a - b);
      h.area += g.area;
      if (h.kind === "bend" || h.kind === "collar") Object.assign(h, this.bendFit(h.faces));
      regions.splice(k, 1);
      this.absorbed++;
    }
  }

  report(g, base) {
    const t = this.t;
    const { P, N, w } = this.nodes(g.faces);
    const meanN = unit(this.wsum(N, w));
    const ctr = mul(this.wsum(P, w), 1 / sumBy(w, (x) => x));
    if (g.kind === "wall") {
      const [x, y] = perpBasis(meanN);
      const { a } = this.planeAxes(P, w, x, y);
      const b = cross(meanN, a);
      const pa = [], pb = [];
      for (let i = 0; i < w.length; i++) { const p = [P[3 * i], P[3 * i + 1], P[3 * i + 2]]; pa.push(dot(p, a)); pb.push(dot(p, b)); }
      return { id: g.id, role: g === base ? "base" : "flange", area: rd(g.area), size: [rd(ptp(pa)), rd(ptp(pb))],
        size_axes: [rv(a), rv(b)], normal: rv(meanN), center: rv(ctr), face_count: g.faces.length };
    }
    if (g.kind === "bend" || g.kind === "collar") {
      const rho = Math.abs(g.rho), convex = g.rho > 0;
      const ri = convex ? rho - t : rho, ro = ri + t;
      const th = g.angle / DEG;
      if (g.kind === "collar")
        return { id: g.id, type: "extruded_hole", inner_diameter: rd(2 * ri), outer_diameter: rd(2 * ro),
          overall_height: rd(g.axial[1] - g.axial[0]), axis: rv(g.axis), axis_point: rv(g.origin) };
      const length = th > 1e-9 ? g.area / (rho * th) : 0;
      const ba = th * (ri + this.k * t);
      const ossb = g.angle < 175 ? (ri + t) * Math.tan(th / 2) : null;
      return { id: g.id, type: g.angle >= 170 ? "hem" : "bend", angle_deg: rd(g.angle, 1),
        inner_radius: rd(ri, 2), outer_radius: rd(ro, 2), radius_to_thickness: rd(ri / t, 2),
        length: rd(length), effective_length: rd(length), axis_direction: rv(g.axis), axis_point: rv(g.origin),
        bend_allowance: rd(ba), outside_setback: rd(ossb), bend_deduction: ossb !== null ? rd(2 * ossb - ba) : null,
        fitted_surface: g.faces.every((i) => this.F.get(i).kind === "cylinder") ? "cylinder" : "free-form (B-spline)" };
    }
    const ks = [];
    const both = [...this.regionOf].filter(([i, gid]) => gid === g.id && this.M.has(i)).map(([i]) => i).sort((a, b) => a - b);
    for (const i of both) {
      const m = this.M.get(i);
      for (const [a_, b_] of [[0, 1], [1, 2], [2, 0]])
        for (let tt = 0; tt < m.nt; tt++) {
          const ia = m.I[3 * tt + a_], ib = m.I[3 * tt + b_];
          const dp = Math.hypot(m.P[3 * ia] - m.P[3 * ib], m.P[3 * ia + 1] - m.P[3 * ib + 1], m.P[3 * ia + 2] - m.P[3 * ib + 2]);
          const dn = Math.hypot(m.N[3 * ia] - m.N[3 * ib], m.N[3 * ia + 1] - m.N[3 * ib + 1], m.N[3 * ia + 2] - m.N[3 * ib + 2]);
          if (dp > 1e-3 * t) ks.push(dn / dp);
        }
    }
    const kmax = ks.length ? percentile(ks, 98) : 0;
    let mn = 1;
    const proj = [];
    for (let i = 0; i < w.length; i++) {
      mn = Math.min(mn, N[3 * i] * meanN[0] + N[3 * i + 1] * meanN[1] + N[3 * i + 2] * meanN[2]);
      proj.push(P[3 * i] * this.drawDir[0] + P[3 * i + 1] * this.drawDir[1] + P[3 * i + 2] * this.drawDir[2]);
    }
    const rep = { id: g.id, type: "drawn_region", area: rd(g.area), center: rv(ctr),
      min_radius: kmax > 1e-9 ? rd(1 / kmax, 2) : null, normal_spread_deg: rd(Math.acos(Math.min(1, mn)) * DEG, 1),
      face_count: g.faces.length, surface_counts: countKinds(g.faces.map((i) => this.F.get(i).kind)),
      depth: rd(ptp(proj)) };
    if (g === base) rep.role = "base";
    return rep;
  }

  assignRoles(regions, B) {
    this.regionOf = new Map();
    const roleOf = (g, sideA) => {
      if (g.kind === "bend") return (g.rho > 0) === sideA ? "bend_outer" : "bend_inner";
      return { wall: "wall", formed: "formed", collar: "collar" }[g.kind];
    };
    for (const g of regions)
      for (const i of g.faces) {
        this.regionOf.set(i, g.id);
        const f = this.F.get(i); f.role = roleOf(g, true); f.feature = g.id;
      }
    const rid = new Map(regions.map((g) => [g.id, g]));
    for (const i of B) {
      const votes = new Map();
      for (const j of this.partners.get(i)) if (this.regionOf.has(j)) votes.set(this.regionOf.get(j), (votes.get(this.regionOf.get(j)) || 0) + 1);
      if (!votes.size) continue;
      const keys = [...votes.keys()].sort(byStr);
      let gid = keys[0];
      for (const k of keys) if (votes.get(k) > votes.get(gid)) gid = k;
      const g = rid.get(gid);
      this.regionOf.set(i, gid);
      const f = this.F.get(i); f.role = roleOf(g, false); f.feature = gid;
    }
  }

  // -- 6. holes ------------------------------------------------------------------------------------------
  holes() {
    const oc = this.oc, rec = this.rec, T = oc.TopAbs_ShapeEnum;
    if (!rec.vIndex) {
      rec.vIndex = new (rec.eIndex.constructor)(oc);
    }
    const edges = new Map();
    for (const i of [...this.A].sort((a, b) => a - b))
      for (const es of explore(oc, this.F.get(i).face, T.TopAbs_EDGE)) {
        const e = oc.TopoDS.Edge(es);
        const fs = rec.edgeFacesOf(e);
        if ([...fs].every((j) => this.A.has(j)) || oc.BRep_Tool.Degenerated(e)) continue;
        edges.set(rec.eIndex.find(e), e);
      }
    const vmap = new Map();
    const uf = new UF();
    for (const [k, e] of edges) {
      uf.find(k);
      for (const v of explore(oc, e, T.TopAbs_VERTEX)) {
        const h = rec.vIndex.add(v);
        if (vmap.has(h)) uf.union(vmap.get(h), k);
        vmap.set(h, k);
      }
    }
    const loops = uf.groups([...edges.keys()].sort((a, b) => a - b)).map((grp) => {
      const pts = [];
      let perim = 0;
      const faces = new Set();
      for (const k of grp) {
        const e = edges.get(k);
        const c = new oc.BRepAdaptor_Curve(e);
        const u0 = c.FirstParameter(), u1 = c.LastParameter();
        for (let s = 0; s < 9; s++) { const p = c.Value(u0 + (u1 - u0) * s / 8); pts.push([p.X(), p.Y(), p.Z()]); }
        c.delete();
        perim += rec.edgeLength(e);
        for (const j of rec.edgeFacesOf(e)) if (!this.A.has(j)) faces.add(j);
      }
      return { edges: grp, pts, perim, faces };
    });
    if (!loops.length) return [];
    loops.sort((p, q) => q.perim - p.perim);
    const holes = loops.slice(1).map((L) => this.hole(L, edges));
    const key = (h) => h.center.map((c) => rd(c, 1));
    holes.sort((p, q) => { const a = key(p), b = key(q); return a[0] - b[0] || a[1] - b[1] || a[2] - b[2]; });
    holes.forEach((h, k) => {
      h.id = `C${k + 1}`;
      for (const j of h._faces) { const f = this.F.get(j); f.role = "cutout"; f.feature = h.id; }
      delete h._faces;
    });
    return holes.map((h) => ({ id: h.id, ...h }));
  }

  hole(L, edges) {
    const P = L.pts;
    const n0 = P.length;
    const flat = new Float64Array(3 * n0);
    P.forEach((p, i) => flat.set(p, 3 * i));
    const { mean: ctr, C } = wcov(flat, new Float64Array(n0).fill(1));
    const { vectors } = eigh3(C);
    const n = canon(vectors[0]), x = vectors[2], y = vectors[1];
    const q = P.map((p) => { const d = sub(p, ctr); return [dot(d, x), dot(d, y)]; });
    const M = [[0, 0, 0], [0, 0, 0], [0, 0, 0]], b = [0, 0, 0];
    for (const [u, v] of q) {
      const row = [u, v, 1], rhs = -(u * u + v * v);
      for (let r = 0; r < 3; r++) { b[r] += row[r] * rhs; for (let c = 0; c < 3; c++) M[r][c] += row[r] * row[c]; }
    }
    const [D, E, Fc] = solve3(M, b);
    const cx = -D / 2, cy = -E / 2;
    const rad = Math.sqrt(Math.max(cx * cx + cy * cy - Fc, 0));
    let dev = 0;
    for (const [u, v] of q) dev = Math.max(dev, Math.abs(Math.hypot(u - cx, v - cy) - rad));
    const rim = ptp(P.map((p) => dot(sub(p, ctr), n)));
    const faces = this.floodEdgeFaces(L.faces);
    const on = new Map();
    for (const k of L.edges)
      for (const j of this.rec.edgeFacesOf(edges.get(k)))
        if (this.A.has(j)) { const r = this.regionOf.get(j) ?? null; on.set(r, (on.get(r) || 0) + 1); }
    let region = null;
    if (on.size) {
      const keys = [...on.keys()].sort((a, b) => byStr(String(a), String(b)));
      region = keys[0];
      for (const k of keys) if (on.get(k) > on.get(region)) region = k;
    }
    const base = { perimeter: rd(L.perim), center: rv(add(ctr, add(mul(x, cx), mul(y, cy)))), normal: rv(n),
      wall: region, through: true, rim_height: rd(rim), _faces: [...faces].sort((a, b) => a - b) };
    if (rad > 0 && dev <= Math.max(0.02 * rad, 0.05 * this.t) && Math.abs(2 * Math.PI * rad - L.perim) <= 0.03 * L.perim)
      return { type: "round_hole", diameter: rd(2 * rad), ...base };
    return { type: "cutout", length: rd(ptp(q.map((p) => p[0]))), width: rd(ptp(q.map((p) => p[1]))), ...base };
  }

  floodEdgeFaces(seeds) {
    const out = new Set([...seeds].filter((i) => !this.partners.has(i)));
    const stack = [...out];
    while (stack.length) {
      const i = stack.pop();
      for (const j of this.nbrs(i))
        if (!out.has(j) && !this.partners.has(j) && this.F.get(j).role === "unassigned") { out.add(j); stack.push(j); }
    }
    return out;
  }

  leftovers(t) {
    const left = this.rec.faces.filter((f) => f.role === "unassigned");
    for (const f of left) f.role = "edge";
    const wide = [];
    for (const f of left) {
      const m = this.M.get(f.idx);
      if (!m) continue;
      const ext = norm(sub(m.hi, m.lo));
      if (ext > 0 && f.area / ext > 2.5 * t) wide.push(f.idx);
    }
    const wideSet = new Set(wide);
    const uf = new UF();
    for (const i of wide) { uf.find(i); for (const j of this.nbrs(i)) if (wideSet.has(j)) uf.union(i, j); }
    return uf.groups(wide).map((grp, k) => {
      const area = sumBy(grp, (i) => this.F.get(i).area);
      const c = mul(grp.reduce((s, i) => add(s, mul(this.F.get(i).centroid, this.F.get(i).area)), [0, 0, 0]), 1 / area);
      for (const i of grp) { const f = this.F.get(i); f.role = "unclassified"; f.feature = `U${k + 1}`; }
      return { id: `U${k + 1}`, hint: "thickness is not constant here (ironed, coined or solid block?)",
        surface_counts: countKinds(grp.map((i) => this.F.get(i).kind)), area: rd(area), center: rv(c), faces: grp };
    });
  }

  tree(base, regions) {
    const rid = new Map(regions.map((g) => [g.id, g]));
    const label = (h) => {
      const g = rid.get(h), r = g.report;
      if (g.kind === "bend") return `${h} (bend, ${r.angle_deg}°, R${r.inner_radius})`;
      if (g.kind === "formed") return `${h} (drawn region, ${r.area.toFixed(0)} mm², depth ${r.depth.toFixed(1)})`;
      if (g.kind === "collar") return `${h} (extruded hole)`;
      return h;
    };
    const lines = [base.kind === "formed" ? label(base.id).replace(")", ", base)") : `${base.id} (base)`];
    const seen = new Set([base.id]), reached = new Set([base.id]);
    const recur = (h, depth) => {
      const nb = [...rid.get(h).nbrs].sort((a, b) => { const p = idKey(a), q = idKey(b); return byStr(p[0], q[0]) || p[1] - q[1]; });
      for (const j of nb) {
        if (seen.has(j)) continue;
        seen.add(j);
        if (["wall", "formed"].includes(rid.get(j).kind)) reached.add(j);
        lines.push("  ".repeat(depth) + "└─ " + label(j));
        recur(j, depth + 1);
      }
    };
    recur(base.id, 1);
    return [lines, reached];
  }
}
