// Web worker: loads OpenCASCADE (WASM) once and runs the recognizer off the UI thread.
import init from "./vendor/occt/replicad_single.js";
import { readStep, recognizeShape } from "./recognizer.js";

const WASM_URL = new URL("./vendor/occt/replicad_single.wasm", import.meta.url).href;
const WASM_BYTES = 22942327; // uncompressed size, for the progress bar

let ocPromise = null;
function loadKernel() {
  if (ocPromise) return ocPromise;
  ocPromise = init({
    locateFile: () => WASM_URL,
    instantiateWasm(imports, receiveInstance) {
      (async () => {
        const resp = await fetch(WASM_URL);
        if (!resp.ok) throw new Error(`HTTP ${resp.status} loading the geometry kernel`);
        const reader = resp.body.getReader();
        const chunks = [];
        let got = 0, last = 0;
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          chunks.push(value);
          got += value.length;
          if (got - last > 512 * 1024) {
            last = got;
            postMessage({ type: "progress", fraction: Math.min(got / WASM_BYTES, 1) });
          }
        }
        const buf = new Uint8Array(got);
        let o = 0;
        for (const c of chunks) { buf.set(c, o); o += c.length; }
        postMessage({ type: "progress", fraction: 1, text: "Compiling geometry kernel…" });
        const { instance, module } = await WebAssembly.instantiate(buf, imports);
        receiveInstance(instance, module);
      })().catch((e) => postMessage({ type: "error", message: `Could not load the geometry kernel: ${e.message || e}` }));
      return {};
    },
  });
  ocPromise.then(() => postMessage({ type: "ready" }));
  return ocPromise;
}

function errorText(e, oc) {
  if (e && e.message) return e.message;
  try {
    if (oc && typeof oc.OCJS?.getStandard_FailureData === "function") return oc.OCJS.getStandard_FailureData(e).GetMessageString();
  } catch (_) { /* ignore */ }
  return "The geometry kernel raised an exception while processing this file.";
}

self.onmessage = async (ev) => {
  const msg = ev.data;
  if (msg.type === "preload") { loadKernel(); return; }
  if (msg.type !== "analyze") return;
  const oc = await loadKernel();
  try {
    postMessage({ type: "status", text: "Reading STEP file…" });
    const shape = readStep(oc, new Uint8Array(msg.bytes));
    postMessage({ type: "status", text: "Recognising features…" });
    const t0 = performance.now();
    const solids = recognizeShape(oc, shape, { thickness: msg.thickness || null, kFactor: msg.kFactor ?? 0.44 });
    if (!solids.length) throw new Error("The file contains no solid bodies (surfaces or wireframes only).");
    const transfer = [];
    const payload = solids.map(({ result, recognizer }) => {
      const mesh = recognizer.exportMesh();
      for (const f of mesh.faces) transfer.push(f.pos.buffer, f.index.buffer);
      transfer.push(mesh.edges.buffer);
      return { result, mesh };
    });
    postMessage({ type: "result", id: msg.id, name: msg.name, ms: performance.now() - t0, solids: payload }, transfer);
  } catch (e) {
    postMessage({ type: "error", id: msg.id, message: errorText(e, oc) });
  }
};
