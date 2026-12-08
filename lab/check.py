"""Check the lab exercises on every sample part.

    python lab/check.py              check your lab/lab.py
    python lab/check.py --solution   check lab/solution.py

The reference answers come from the full recognizer in smfr/.
"""
import contextlib
import importlib
import io
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lab"))
from smfr.recognizer import load_faces, recognize_step  # noqa: E402

PARTS = ["flat_plate", "l_bracket", "u_channel", "z_bracket", "hemmed_bracket", "mixed_features"]
mod = importlib.import_module("solution" if "--solution" in sys.argv else "lab")
ok = bad = 0


def report(passed, text):
    global ok, bad
    ok, bad = ok + passed, bad + (not passed)
    print(("  ✓ " if passed else "  ✗ ") + text)


def attempt(name, fn):
    try:
        fn()
    except NotImplementedError:
        print(f"  … {name}: not done yet")
    except Exception as e:                                # show the student's error, keep going
        report(False, f"{name}: {type(e).__name__}: {e}")


for part in PARTS:
    path = ROOT / "samples" / f"{part}.step"
    with contextlib.redirect_stdout(io.StringIO()):
        ref = recognize_step(path)[0]
    faces, inside = load_faces(path)
    print(part)

    def ex1():
        rows = mod.list_faces(path)
        kinds = sorted(r[1] for r in rows)
        report(kinds == sorted(f.kind for f in faces), f"ex1  {len(rows)} faces, types {dict((k, kinds.count(k)) for k in set(kinds))}")
    attempt("ex1", ex1)

    state = {}

    def ex2():
        t, partners = mod.thickness(faces, inside)
        state["t"] = t
        report(t is not None and abs(t - ref["thickness"]) < 1e-3, f"ex2  thickness {t} (expected {ref['thickness']})")
        w = mod.walls(partners, t)
        report(len(w) == len(ref["walls"]), f"ex2  {len(w)} walls (expected {len(ref['walls'])})")
    attempt("ex2", ex2)

    def ex3():
        if "t" not in state:
            return
        got = mod.bends(faces, state["t"])
        mine = sorted((b["kind"], round(b["angle"], 1), round(b["ri"], 2), round(b["ba"], 2)) for b in got if b["kind"] != "extruded_hole")
        want = sorted((b["type"], round(b["angle_deg"], 1), round(b["inner_radius"], 2), round(b["bend_allowance"], 2))
                      for b in ref["bends"] if b["type"] in ("bend", "hem"))
        report(mine == want, f"ex3  bends {mine} (expected {want})")
        n_x = sum(b["kind"] == "extruded_hole" for b in got)
        if ref["extruded_holes"] or n_x:
            report(n_x == len(ref["extruded_holes"]), f"ex3  {n_x} extruded holes (expected {len(ref['extruded_holes'])})")
        if part == "l_bracket" and mine:
            L = 50 + 40 + got[0]["ba"]
            report(math.isclose(L, 94.524, abs_tol=0.01), f"ex3  flat length 50 + 40 + BA = {L:.3f} (expected 94.524)")
        if part == "u_channel" and len(mine) == 2:
            L = 30 + 80 + 30 + sum(b["ba"] for b in got)
            report(math.isclose(L, 151.498, abs_tol=0.01), f"ex3  flat length 30 + 80 + 30 + 2 BA = {L:.3f} (expected 151.498)")
    attempt("ex3", ex3)

print(f"\n{ok} passed, {bad} failed")
sys.exit(1 if bad else 0)
