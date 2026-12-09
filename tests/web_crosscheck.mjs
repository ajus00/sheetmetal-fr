// Cross-check: the browser (JavaScript/WASM) recognizer must give the same
// results as the Python reference implementation on every sample part.
//   python -m smfr samples/*.step -q --json out/json
//   node tests/web_crosscheck.mjs out/json samples/*.step
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { readStep, recognizeShape } from "../docs/recognizer.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const occt = path.join(here, "..", "docs", "vendor", "occt");
const { default: init } = await import(path.join(occt, "replicad_single.js"));
const oc = await init({ locateFile: () => path.join(occt, "replicad_single.wasm") });

const [jsonDir, ...files] = process.argv.slice(2);
const close = (a, b, tol = 2e-3) => (a === null && b === null) || Math.abs(a - b) <= tol * Math.max(1, Math.abs(b));
let failures = 0;
const check = (ok, msg) => { if (!ok) { failures++; console.log("   FAIL", msg); } };

for (const file of files) {
  const stem = path.basename(file).replace(/\.(step|stp)$/i, "");
  const py = JSON.parse(fs.readFileSync(path.join(jsonDir, stem + ".json"), "utf8"))[0];
  const t0 = Date.now();
  const js = recognizeShape(oc, readStep(oc, fs.readFileSync(file)))[0].result;
  console.log(`${stem.padEnd(16)} ${String(Date.now() - t0).padStart(5)} ms  ${JSON.stringify(js.summary)}`);
  check(JSON.stringify(js.summary) === JSON.stringify(py.summary), `summary py=${JSON.stringify(py.summary)}`);
  check(js.is_sheet_metal === py.is_sheet_metal, "is_sheet_metal");
  check(close(js.thickness, py.thickness), `thickness ${js.thickness} vs ${py.thickness}`);
  const key = (b) => `${b.type}|${b.angle_deg}|${b.inner_radius}|${b.direction}`;
  check(JSON.stringify(js.bends.map(key).sort()) === JSON.stringify(py.bends.map(key).sort()),
    `bends js=${js.bends.map(key)} py=${py.bends.map(key)}`);
  const ck = (c) => [c.type, c.diameter, c.length, c.width, c.countersink_diameter, c.corner_radius].join("|");
  check(JSON.stringify(js.cutouts.map(ck).sort()) === JSON.stringify(py.cutouts.map(ck).sort()),
    `cutouts js=${js.cutouts.map(ck)} py=${py.cutouts.map(ck)}`);
  check(js.analysis === py.analysis, `analysis ${js.analysis} vs ${py.analysis}`);
  const fk = (f) => [f.area, f.depth, f.min_radius].join("|");
  check(JSON.stringify((js.formed_regions || []).map(fk)) === JSON.stringify((py.formed_regions || []).map(fk)),
    `formed regions js=${(js.formed_regions || []).map(fk)} py=${(py.formed_regions || []).map(fk)}`);
  check((js.topology?.developable ?? null) === (py.topology?.developable ?? null), "developable");
  const fb = (r) => r.topology?.flat_blank_estimate?.length ?? null;
  check(close(fb(js), fb(py)), `flat blank ${fb(js)} vs ${fb(py)}`);
  check(close(js.topology?.developed_area_estimate ?? null, py.topology?.developed_area_estimate ?? null, 5e-3),
    `developed area ${js.topology?.developed_area_estimate} vs ${py.topology?.developed_area_estimate}`);
}
console.log(failures ? `\n${failures} mismatches` : "\nJS and Python results agree on all parts.");
process.exit(failures ? 1 : 0);
