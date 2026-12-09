"""General (formed sheet) analysis: drawn parts, B-spline skins, and
agreement with the plane/cylinder rules on press-brake parts."""
import contextlib
import os
from pathlib import Path

import pytest
from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert

from smfr.recognizer import recognize_shape, recognize_step
from smfr.samples import build_samples, drawn_cup

SAMPLES = build_samples()
REAL = Path(__file__).resolve().parent.parent / "real" / "8526109001.STEP"


def run(shape, **kw):
    with open(os.devnull, "w") as dn, contextlib.redirect_stdout(dn):
        res = recognize_shape(shape, **kw)
    res[0].pop("_recognizer")
    return res[0]


def test_drawn_cup():
    r = run(drawn_cup())
    assert r["analysis"] == "formed" and r["is_sheet_metal"]
    assert r["thickness"] == pytest.approx(1.0, abs=2e-3)
    assert r["summary"] == {"wall": 2, "formed_region": 1, "round_hole": 5}
    assert sorted(c["diameter"] for c in r["cutouts"]) == [5.0, 5.0, 5.0, 5.0, 10.0]
    topo = r["topology"]
    assert not topo["developable"] and r["process"] == "stamped / drawn"
    # centre-line drop of the profile: 5.5(1-cos60) + 20 sin60 + 6.5(1-cos60)
    assert topo["draw_depth"] == pytest.approx(23.32, abs=0.05)
    f = r["formed_regions"][0]
    assert f["min_radius"] == pytest.approx(5.0, rel=0.05)      # die radius (inner)


@pytest.mark.parametrize("name", ["l_bracket", "u_channel", "z_bracket", "hemmed_bracket"])
def test_general_analysis_matches_bend_rules(name):
    shape = SAMPLES[name][0]
    bent = run(shape)
    formed = run(shape, mode="formed")
    key = lambda b: (round(b["angle_deg"]), round(b["inner_radius"], 1))
    assert sorted(map(key, formed["bends"])) == sorted(map(key, bent["bends"]))
    assert formed["summary"]["wall"] == bent["summary"]["wall"]
    assert formed["topology"]["developable"]
    holes = lambda r: sorted(c["diameter"] for c in r["cutouts"] if c["type"] == "round_hole")
    assert holes(formed) == holes(bent)


def test_bspline_skins_are_recognised():
    """The same L-bracket exported with every face as a B-spline surface."""
    shape = BRepBuilderAPI_NurbsConvert(SAMPLES["l_bracket"][0], True).Shape()
    r = run(shape)
    assert r["analysis"] == "formed" and r["is_sheet_metal"]
    assert r["process"] == "bent (press brake)"
    assert [(round(b["angle_deg"]), round(b["inner_radius"], 1)) for b in r["bends"]] == [(90, 2.0)]
    assert r["bends"][0]["fitted_surface"] == "free-form (B-spline)"
    assert r["summary"]["round_hole"] == 4


def test_collar_vs_drawn_wall():
    r = run(SAMPLES["mixed_features"][0], mode="formed")
    assert r["summary"]["extruded_hole"] == 1
    assert r["extruded_holes"][0]["inner_diameter"] == pytest.approx(8.0, abs=0.05)


@pytest.mark.skipif(not REAL.exists(), reason="real part not available")
def test_real_drawn_bracket():
    with open(os.devnull, "w") as dn, contextlib.redirect_stdout(dn):
        r = recognize_step(REAL)[0]
    r.pop("_recognizer")
    assert r["analysis"] == "formed" and r["is_sheet_metal"]
    assert r["thickness"] == pytest.approx(1.5, abs=1e-3)
    assert [c["diameter"] for c in r["cutouts"]] == [6.5, 6.5]
    assert not r["topology"]["developable"]
    assert r["summary"]["formed_region"] >= 1 and r["summary"]["wall"] >= 2
