import * as THREE from "three";
import { OrbitControls } from "three/addons/OrbitControls.js";

// ------------------------------------------------------------------ constants
const ROLE = {
  wall: { color: "#c9ced6", label: "Wall (flange) faces" },
  edge: { color: "#8a929c", label: "Edge / thickness faces" },
  bend_inner: { color: "#f28e2b", label: "Bend – inner radius" },
  bend_outer: { color: "#f6b26b", label: "Bend – outer radius" },
  cutout: { color: "#4e79a7", label: "Holes & cutouts" },
  collar: { color: "#76b7b2", label: "Extruded hole" },
  contour: { color: "#59a14f", label: "Notch / corner round" },
  formed: { color: "#b07aa1", label: "Drawn (double-curved) region" },
  unclassified: { color: "#e15759", label: "Unclassified region" },
};
const TYPE_LABEL = {
  bend: "Bend", hem: "Hem", sharp_bend: "Sharp bend", round_hole: "Round hole",
  countersunk_hole: "Countersunk hole", counterbored_hole: "Counterbored hole", obround_slot: "Obround slot",
  rectangular_cutout: "Rectangular cutout", rounded_rect_cutout: "Rounded rect. cutout",
  polygonal_cutout: "Polygonal cutout", irregular_cutout: "Irregular cutout", extruded_hole: "Extruded hole",
  round_notch: "Radius notch", corner_round: "Corner round", convex_round: "Convex round",
  chamfer_or_cone: "Chamfer / cone", offset: "Offset (Z-bend)", joggle: "Joggle", wall: "Wall",
  unclassified: "Unclassified", cutout: "Cutout", drawn_region: "Drawn region", formed_region: "Drawn region",
};
const SAMPLES = [
  ["flat_plate", "Flat plate"], ["l_bracket", "L-bracket"], ["u_channel", "U-channel"],
  ["z_bracket", "Z-bracket"], ["hemmed_bracket", "Hem + 45°"], ["mixed_features", "Sharp bend + collar"],
  ["drawn_cup", "Drawn cup (B-spline)"], ["block", "Not sheet metal"],
];
const REPO_URL = document.querySelector('meta[name="repo"]')?.content ||
  (location.hostname.endsWith("github.io")
    ? `https://github.com/${location.hostname.split(".")[0]}/${location.pathname.split("/")[1] || ""}`
    : "https://github.com/");
document.getElementById("repo-link").href = REPO_URL;

const $ = (id) => document.getElementById(id);
const fmt = (x, n = 2) => {
  if (x === null || x === undefined || Number.isNaN(Number(x))) return "–";
  const s = Number(x).toFixed(n);
  return s.includes(".") ? s.replace(/\.?0+$/, "") : s;
};

// ------------------------------------------------------------------ legend & samples
$("legend").innerHTML = Object.values(ROLE)
  .map((r) => `<li><span class="swatch" style="background:${r.color}"></span>${r.label}</li>`).join("");
for (const [file, label] of SAMPLES) {
  const b = document.createElement("button");
  b.className = "chip"; b.textContent = label; b.dataset.file = file;
  b.onclick = () => loadSample(file, b);
  $("samples").appendChild(b);
}

// ------------------------------------------------------------------ 3D viewer
const container = $("viewer");
const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
container.appendChild(renderer.domElement);
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(35, 1, 0.1, 1e6);
camera.up.set(0, 0, 1);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
scene.add(new THREE.HemisphereLight(0xffffff, 0x8a8f98, 1.6));
const key = new THREE.DirectionalLight(0xffffff, 1.6);
scene.add(key);
const fill = new THREE.DirectionalLight(0xffffff, 0.6);
scene.add(fill);
const partGroup = new THREE.Group();
scene.add(partGroup);
let edgeLines = null;
let faceMeshes = [];
let partRadius = 100, partCenter = new THREE.Vector3();

function resize() {
  const w = container.clientWidth, h = container.clientHeight;
  renderer.setSize(w, h, false);
  renderer.domElement.style.width = w + "px";
  renderer.domElement.style.height = h + "px";
  camera.aspect = w / Math.max(h, 1);
  camera.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(container);
resize();
renderer.setAnimationLoop(() => {
  controls.update();
  key.position.copy(camera.position).add(new THREE.Vector3(partRadius, partRadius, partRadius * 2));
  fill.position.copy(partCenter).sub(camera.position.clone().sub(partCenter));
  renderer.render(scene, camera);
});

const materials = {};
function material(role, state) {
  const k = role + ":" + state;
  if (!materials[k]) {
    const base = new THREE.Color(ROLE[role]?.color || "#e15759");
    const m = new THREE.MeshStandardMaterial({ color: base, roughness: 0.55, metalness: 0.15, side: THREE.DoubleSide,
      polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
    if (state === "dim") { m.transparent = true; m.opacity = 0.18; m.depthWrite = false; }
    if (state === "sel") { m.color = new THREE.Color("#2563eb"); m.emissive = new THREE.Color("#1d4ed8"); m.emissiveIntensity = 0.35; }
    materials[k] = m;
  }
  return materials[k];
}

function showMesh(mesh) {
  for (const m of faceMeshes) m.geometry.dispose();
  partGroup.clear();
  faceMeshes = [];
  const box = new THREE.Box3();
  for (const f of mesh.faces) {
    if (!f.index.length) continue;
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(f.pos, 3));
    g.setIndex(new THREE.BufferAttribute(f.index, 1));
    g.computeVertexNormals();
    g.computeBoundingBox();
    box.union(g.boundingBox);
    const m = new THREE.Mesh(g, material(f.role, "normal"));
    m.userData = { idx: f.idx, role: f.role, feature: f.feature, kind: f.kind };
    partGroup.add(m);
    faceMeshes.push(m);
  }
  const eg = new THREE.BufferGeometry();
  eg.setAttribute("position", new THREE.BufferAttribute(mesh.edges, 3));
  edgeLines = new THREE.LineSegments(eg, new THREE.LineBasicMaterial({ color: 0x2b2f36, transparent: true, opacity: 0.55 }));
  edgeLines.visible = $("edges").checked;
  partGroup.add(edgeLines);
  const sphere = box.getBoundingSphere(new THREE.Sphere());
  partCenter = sphere.center; partRadius = Math.max(sphere.radius, 1e-3);
  camera.near = partRadius / 100; camera.far = partRadius * 100; camera.updateProjectionMatrix();
  fitView();
}

function fitView() {
  const vfov = (camera.fov * Math.PI) / 180;
  const hfov = 2 * Math.atan(Math.tan(vfov / 2) * camera.aspect);
  const dist = (partRadius / Math.sin(Math.min(vfov, hfov) / 2)) * 1.05;
  const dir = new THREE.Vector3(0.9, -1.25, 0.95).normalize();
  camera.position.copy(partCenter).addScaledVector(dir, dist);
  controls.target.copy(partCenter);
  controls.update();
}
$("fit").onclick = fitView;
$("edges").onchange = () => { if (edgeLines) edgeLines.visible = $("edges").checked; };

// ------------------------------------------------------------------ selection & hover
let current = null;       // { result, mesh }
let featureIndex = {};    // id -> { item, faceFeatureIds }
let selected = null;

function applySelection() {
  const ids = selected ? new Set(featureIndex[selected]?.ids || [selected]) : null;
  for (const m of faceMeshes) {
    const ud = m.userData;
    m.material = !ids ? material(ud.role, "normal") : ids.has(ud.feature) ? material(ud.role, "sel") : material(ud.role, "dim");
  }
  document.querySelectorAll(".feat").forEach((el) => el.classList.toggle("sel", el.dataset.id === selected));
  renderProps();
}
function select(id, scroll = false) {
  selected = selected === id ? null : id;
  applySelection();
  if (scroll && selected) document.querySelector(`.feat[data-id="${selected}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
}
$("clearsel").onclick = () => { selected = null; applySelection(); };

const raycaster = new THREE.Raycaster();
const pointer = new THREE.Vector2();
function pick(ev) {
  const r = renderer.domElement.getBoundingClientRect();
  pointer.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
  raycaster.setFromCamera(pointer, camera);
  const hits = raycaster.intersectObjects(faceMeshes, false);
  return hits[0]?.object || null;
}
let downAt = null;
renderer.domElement.addEventListener("pointerdown", (e) => { downAt = [e.clientX, e.clientY]; });
renderer.domElement.addEventListener("pointerup", (e) => {
  if (!downAt || Math.hypot(e.clientX - downAt[0], e.clientY - downAt[1]) > 4) return;
  const o = pick(e);
  if (o && o.userData.feature && featureIndex[o.userData.feature]) select(o.userData.feature, true);
  else if (!o) { selected = null; applySelection(); }
});
renderer.domElement.addEventListener("pointermove", (e) => {
  const tip = $("tooltip");
  if (!current || e.buttons) { tip.hidden = true; return; }
  const o = pick(e);
  if (!o) { tip.hidden = true; return; }
  const ud = o.userData;
  const it = featureIndex[ud.feature]?.item;
  tip.innerHTML = it ? `<b>${it.id} · ${it.title}</b><br>${it.detail}` : `${ROLE[ud.role]?.label || ud.role} · ${ud.kind} face #${ud.idx}`;
  const r = container.getBoundingClientRect();
  tip.style.left = Math.min(e.clientX - r.left + 14, r.width - 270) + "px";
  tip.style.top = (e.clientY - r.top + 14) + "px";
  tip.hidden = false;
});
renderer.domElement.addEventListener("pointerleave", () => { $("tooltip").hidden = true; });

// ------------------------------------------------------------------ results panel
function buildItems(res) {
  const groups = [];
  const items = (arr) => arr.filter(Boolean);
  groups.push(["Bends", items(res.bends.map((b) => ({ id: b.id, color: ROLE.bend_inner.color, data: b,
    title: `${TYPE_LABEL[b.type]} ${fmt(b.angle_deg, 1)}°`,
    detail: b.direction ? `Ri ${fmt(b.inner_radius)} · ${b.direction} · L ${fmt(b.length, 1)} · BA ${fmt(b.bend_allowance, 3)}`
      : `Ri ${fmt(b.inner_radius)} · L ${fmt(b.length, 1)} · joins ${(b.connects || []).join(", ") || "–"}` })))]);
  const cut = (c) => {
    const d = {
      round_hole: () => `Ø${fmt(c.diameter)}`,
      countersunk_hole: () => `Ø${fmt(c.diameter)} · CSK Ø${fmt(c.countersink_diameter)} × ${fmt(c.countersink_angle_deg, 1)}°`,
      counterbored_hole: () => `Ø${fmt(c.diameter)} · CB Ø${fmt(c.counterbore_diameter)} ↧${fmt(c.counterbore_depth)}`,
      obround_slot: () => `${fmt(c.length)} × ${fmt(c.width)}`,
      rectangular_cutout: () => `${fmt(c.length)} × ${fmt(c.width)}`,
      rounded_rect_cutout: () => `${fmt(c.length)} × ${fmt(c.width)} · R${fmt(c.corner_radius)}`,
      polygonal_cutout: () => `${c.shape} · area ${fmt(c.opening_area, 1)}`,
      irregular_cutout: () => `area ${fmt(c.opening_area, 1)} · perimeter ${fmt(c.perimeter, 1)}`,
      cutout: () => `${fmt(c.length)} × ${fmt(c.width)} · perimeter ${fmt(c.perimeter, 1)}`,
    }[c.type];
    return { id: c.id, color: ROLE.cutout.color, data: c, title: TYPE_LABEL[c.type] || c.type,
      detail: `${d ? d() : ""} · on ${c.wall}${c.through ? "" : " · blind"}` };
  };
  groups.push(["Holes & cutouts", res.cutouts.map(cut)]);
  groups.push(["Formed", [
    ...(res.formed_regions || []).map((f) => ({ id: f.id, color: ROLE.formed.color, data: f,
      title: f.role === "base" ? "Drawn region (base)" : "Drawn region",
      detail: `area ${fmt(f.area, 0)} · depth ${fmt(f.depth, 1)} · min R ${fmt(f.min_radius, 1)}` })),
    ...res.extruded_holes.map((x) => ({ id: x.id, color: ROLE.collar.color, data: x, title: "Extruded hole",
      detail: `ID ${fmt(x.inner_diameter)} · OD ${fmt(x.outer_diameter)} · h ${fmt(x.height_above_sheet ?? x.overall_height)}` })),
    ...(res.topology?.offsets || []).map((o, k) => ({ id: `O${k + 1}`, color: ROLE.bend_outer.color, data: o,
      title: TYPE_LABEL[o.type], detail: `offset ${fmt(o.offset_height_mid)} (mid-plane) · via ${o.middle_wall}`,
      ids: [...o.bends, o.middle_wall] })),
  ]]);
  groups.push(["Contour", res.contour_features.map((c) => ({ id: c.id, color: ROLE.contour.color, data: c,
    title: TYPE_LABEL[c.type] || c.type, detail: `R${fmt(c.radius)} · ${fmt(c.arc_deg, 1)}°` }))]);
  groups.push(["Walls", res.walls.map((w) => ({ id: w.id, color: ROLE.wall.color, data: w,
    title: w.role === "base" ? "Base wall" : "Flange", detail: `${fmt(w.size[0], 1)} × ${fmt(w.size[1], 1)} · area ${fmt(w.area, 0)}` }))]);
  groups.push(["Unclassified", res.unclassified_features.map((u) => ({ id: u.id, color: ROLE.unclassified.color, data: u,
    title: "Unclassified region", detail: Object.entries(u.surface_counts).map(([k, v]) => `${v} ${k}`).join(", ") }))]);
  return groups.filter(([, arr]) => arr.length);
}

function renderResults(entry) {
  const res = entry.result;
  $("results-empty").hidden = true;
  $("results").hidden = false;
  const v = $("verdict");
  v.className = "verdict " + (res.is_sheet_metal ? "ok" : "bad");
  v.innerHTML = res.is_sheet_metal
    ? `✓ Sheet metal part · t = ${fmt(res.thickness, 3)} mm<span>${res.thickness_source === "user" ? "thickness set by you" : "thickness detected"} · ${res.face_count} faces · ${fmt(res.sheet_area_ratio * 100, 0)}% of the surface is sheet` +
      (res.analysis === "formed" ? `<br>${res.process} · ${res.topology.developable ? "developable (can be unfolded)" : "not developable: no exact flat pattern"} · general (formed-sheet) analysis` : "") + `</span>`
    : `✗ Not recognised as sheet metal<span>${res.reason || `thickness ${fmt(res.thickness)} is too large or the surface is not mostly parallel walls`}</span>`;
  const s = res.summary || {};
  const holes = ["round_hole", "countersunk_hole", "counterbored_hole"].reduce((a, k) => a + (s[k] || 0), 0);
  const cuts = ["obround_slot", "rectangular_cutout", "rounded_rect_cutout", "polygonal_cutout", "irregular_cutout", "cutout"].reduce((a, k) => a + (s[k] || 0), 0);
  const fb = res.topology?.flat_blank_estimate;
  const bb = res.bounding_box.size;
  const formed = res.analysis === "formed";
  $("stats").innerHTML = [
    [res.bends.length, "bends"], [res.walls.length, "walls"], [holes, "holes"],
    formed ? [(res.formed_regions || []).length, "drawn regions"] : [cuts, "slots & cutouts"],
    formed ? [fmt(res.topology?.developed_area_estimate, 0), res.topology?.developable ? "developed area (mm²)" : "blank area est. (mm²)"]
      : [fb ? `${fmt(fb.length, 1)}×${fmt(fb.width, 1)}` : fmt(res.topology?.developed_area_estimate, 0), fb ? "flat blank (mm)" : "developed area (mm²)"],
    [`${fmt(bb[0], 0)}×${fmt(bb[1], 0)}×${fmt(bb[2], 0)}`, "bounding box (mm)"],
  ].map(([b, l]) => `<div class="stat"><b>${b}</b><small>${l}</small></div>`).join("");
  $("tree").textContent = (res.topology?.wall_tree || []).join("\n");
  $("tree").hidden = !(res.topology?.wall_tree || []).length;

  featureIndex = {};
  const html = [];
  for (const [name, arr] of buildItems(res)) {
    html.push(`<div class="group"><h3>${name}<span>${arr.length}</span></h3>`);
    for (const it of arr) {
      featureIndex[it.id] = { item: it, ids: it.ids || [it.id] };
      html.push(`<button class="feat" data-id="${it.id}"><span class="swatch" style="background:${it.color}"></span>` +
        `<span class="id">${it.id}</span><span class="desc">${it.title}<small>${it.detail}</small></span></button>`);
    }
    html.push("</div>");
  }
  $("features").innerHTML = html.join("");
  document.querySelectorAll(".feat").forEach((el) => { el.onclick = () => select(el.dataset.id); });
  const notes = [...(res.warnings || [])];
  if (formed && res.topology?.blank_note) notes.push(res.topology.blank_note);
  $("warnings").innerHTML = notes.map((w) => `<li>${w}</li>`).join("");
  selected = null;
  applySelection();
}

function renderProps() {
  const box = $("props");
  const it = selected && featureIndex[selected]?.item;
  if (!it) { box.hidden = true; return; }
  const rows = Object.entries(it.data)
    .filter(([k, v]) => !["boundary_faces", "faces", "id"].includes(k) && v !== null && v !== undefined)
    .map(([k, v]) => `<tr><td>${k.replace(/_/g, " ")}</td><td>${Array.isArray(v) ? v.map((x) => (typeof x === "number" ? fmt(x, 3) : x)).join(", ") : typeof v === "object" ? JSON.stringify(v) : typeof v === "number" ? fmt(v, 4) : v}</td></tr>`);
  box.innerHTML = `<h4>${it.id} · ${it.title}</h4><table>${rows.join("")}</table>`;
  box.hidden = false;
}

// ------------------------------------------------------------------ downloads
function download(name, text, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
$("dl-json").onclick = () => current && download(`${baseName}_features.json`, JSON.stringify(allResults, null, 2), "application/json");
$("dl-csv").onclick = () => {
  if (!current) return;
  const rows = [["id", "group", "type", "description"]];
  for (const [g, arr] of buildItems(current.result)) for (const it of arr) rows.push([it.id, g, it.title, it.detail]);
  download(`${baseName}_features.csv`, rows.map((r) => r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(",")).join("\n"), "text/csv");
};

// ------------------------------------------------------------------ worker plumbing
const worker = new Worker(new URL("./worker.js", import.meta.url), { type: "module" });
let jobId = 0, lastBytes = null, baseName = "part", allResults = [], kernelReady = false;

function setStatus(text, { busy = false, error = false, progress = null } = {}) {
  $("overlay").classList.remove("hidden");
  $("status").textContent = text;
  $("spinner").hidden = !busy;
  $("overlay").querySelector(".overlay-card").classList.toggle("error", error);
  $("progress").hidden = progress === null;
  if (progress !== null) $("progress-bar").style.width = `${Math.round(progress * 100)}%`;
}
const hideStatus = () => $("overlay").classList.add("hidden");

worker.onmessage = (ev) => {
  const m = ev.data;
  if (m.type === "progress") setStatus(m.text || `Loading geometry kernel… ${Math.round(m.fraction * 100)}%`, { busy: true, progress: m.fraction });
  else if (m.type === "ready") kernelReady = true;
  else if (m.type === "status") setStatus(m.text, { busy: true });
  else if (m.type === "error") setStatus(`⚠ ${m.message}`, { error: true });
  else if (m.type === "result" && m.id === jobId) {
    allResults = m.solids.map((s) => s.result);
    const sel = $("solid");
    sel.innerHTML = m.solids.map((s, i) => `<option value="${i}">Solid ${i + 1} of ${m.solids.length}</option>`).join("");
    sel.hidden = m.solids.length < 2;
    sel.onchange = () => showSolid(m.solids[Number(sel.value)]);
    showSolid(m.solids[0]);
    $("filename").textContent = `${m.name} · analysed in ${Math.round(m.ms)} ms`;
    hideStatus();
    $("rerun").disabled = false;
  }
};
worker.postMessage({ type: "preload" });

function showSolid(entry) {
  current = entry;
  showMesh(entry.mesh);
  renderResults(entry);
}

function analyze(bytes, name) {
  lastBytes = bytes;
  baseName = name.replace(/\.(step|stp)$/i, "");
  jobId += 1;
  setStatus(kernelReady ? "Analysing…" : "Loading geometry kernel…", { busy: true, progress: kernelReady ? null : 0 });
  const thick = parseFloat($("thick").value);
  worker.postMessage({ type: "analyze", id: jobId, name, bytes: bytes.slice(0), kFactor: parseFloat($("kfactor").value) || 0.44,
    thickness: Number.isFinite(thick) && thick > 0 ? thick : null });
}

async function loadSample(file, chip) {
  document.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c === chip));
  const resp = await fetch(`samples/${file}.step`);
  analyze(await resp.arrayBuffer(), `${file}.step`);
}
async function loadFile(f) {
  if (!f) return;
  document.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
  analyze(await f.arrayBuffer(), f.name);
}
$("file").onchange = (e) => loadFile(e.target.files[0]);
const drop = $("drop");
drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") $("file").click(); });
for (const t of ["dragenter", "dragover"]) drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); });
for (const t of ["dragleave", "drop"]) drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); });
document.body.addEventListener("dragover", (e) => e.preventDefault());
document.body.addEventListener("drop", (e) => { e.preventDefault(); loadFile(e.dataTransfer.files[0]); });
$("rerun").onclick = () => lastBytes && analyze(lastBytes, `${baseName}.step`);

// open a sample straight away so visitors see the tool working
const initial = new URLSearchParams(location.search).get("sample") || "u_channel";
const chip = [...document.querySelectorAll(".chip")].find((c) => c.dataset.file === initial);
if (chip) loadSample(initial, chip);
