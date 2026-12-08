import contextlib
import math
import os

import pytest
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from smfr.recognizer import recognize_shape, recognize_step
from smfr.samples import build_samples, write_step

SAMPLES = build_samples()


def run(shape, **kw):
    with open(os.devnull, "w") as dn, contextlib.redirect_stdout(dn):
        res = recognize_shape(shape, **kw)
    assert len(res) == 1
    res[0].pop("_recognizer")
    return res[0]


@pytest.fixture(scope="module")
def results():
    return {name: run(shape) for name, (shape, _) in SAMPLES.items()}


def count(res, typ):
    return res["summary"].get(typ, 0)


def test_thickness(results):
    for name, (_, gt) in SAMPLES.items():
        if "thickness" in gt:
            assert results[name]["thickness"] == pytest.approx(gt["thickness"], abs=1e-3), name
            assert results[name]["is_sheet_metal"], name


def test_block_is_not_sheet_metal(results):
    assert not results["block"]["is_sheet_metal"]


def test_flat_plate(results):
    r = results["flat_plate"]
    assert count(r, "round_hole") == 2
    assert count(r, "countersunk_hole") == 1
    assert count(r, "obround_slot") == 2
    assert count(r, "rectangular_cutout") == 1
    assert count(r, "corner_round") == 4
    assert not r["bends"]
    cs = next(c for c in r["cutouts"] if c["type"] == "countersunk_hole")
    assert cs["diameter"] == pytest.approx(5.0) and cs["countersink_diameter"] == pytest.approx(8.0)
    assert cs["countersink_angle_deg"] == pytest.approx(90.0)
    slots = sorted((c["length"], c["width"]) for c in r["cutouts"] if c["type"] == "obround_slot")
    assert slots == [pytest.approx((20, 6)), pytest.approx((30, 8))]
    rect = next(c for c in r["cutouts"] if c["type"] == "rectangular_cutout")
    assert (rect["length"], rect["width"]) == pytest.approx((25, 15))
    assert r["topology"]["flat_blank_estimate"]["length"] == pytest.approx(120)


@pytest.mark.parametrize("name", ["l_bracket", "u_channel", "z_bracket"])
def test_bends(results, name):
    r, gt = results[name], SAMPLES[name][1]
    assert len(r["bends"]) == gt["bends"]
    assert sorted(b["angle_deg"] for b in r["bends"]) == pytest.approx(sorted(gt["bend_angles"]), abs=0.01)
    for b in r["bends"]:
        assert b["inner_radius"] == pytest.approx(gt["inner_radius"], abs=1e-3)
    assert count(r, "round_hole") == gt["round_holes"]
    assert len(r["walls"]) == gt["bends"] + 1
    assert not r["warnings"]


def test_l_bracket_flat_length(results):
    gt = SAMPLES["l_bracket"][1]
    fb = results["l_bracket"]["topology"]["flat_blank_estimate"]
    assert fb["length"] == pytest.approx(gt["flat_length"], abs=1e-2)
    assert fb["width"] == pytest.approx(60)


def test_u_channel_cutouts(results):
    r = results["u_channel"]
    assert count(r, "obround_slot") == 1 and count(r, "rectangular_cutout") == 1
    # both flanges bend to the same side of the web
    assert len({b["direction"] for b in r["bends"]}) == 1


def test_z_bracket_offset_and_notch(results):
    r = results["z_bracket"]
    assert {b["direction"] for b in r["bends"]} == {"up", "down"}
    assert count(r, "round_notch") == 1
    assert r["contour_features"][0]["radius"] == pytest.approx(5.0)
    off = r["topology"]["offsets"]
    assert len(off) == 1 and off[0]["offset_height_mid"] == pytest.approx(30 + 2 * (1.5 + 0.75))


def test_hem(results):
    r = results["hemmed_bracket"]
    assert count(r, "hem") == 1 and count(r, "bend") == 1
    assert sorted(b["angle_deg"] for b in r["bends"]) == pytest.approx([45, 180], abs=0.01)


def test_mixed_features(results):
    r = results["mixed_features"]
    assert count(r, "sharp_bend") == 1
    assert count(r, "rounded_rect_cutout") == 1
    assert count(r, "polygonal_cutout") == 1
    assert count(r, "extruded_hole") == 1
    x = r["extruded_holes"][0]
    assert x["inner_diameter"] == pytest.approx(8.0) and x["outer_diameter"] == pytest.approx(10.4)
    assert x["height_above_sheet"] == pytest.approx(4.0, abs=0.01)


def test_rotation_invariance(results):
    """Results must not depend on how the part is placed in space."""
    shape = SAMPLES["u_channel"][0]
    tr = gp_Trsf()
    tr.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0.3, -0.5, 0.81)), math.radians(37))
    tr2 = gp_Trsf()
    tr2.SetTranslation(gp_Vec(13, -250, 42))
    moved = BRepBuilderAPI_Transform(BRepBuilderAPI_Transform(shape, tr).Shape(), tr2).Shape()
    a, b = results["u_channel"], run(moved)
    assert a["summary"] == b["summary"]
    assert a["thickness"] == pytest.approx(b["thickness"], abs=1e-4)
    assert a["topology"]["flat_blank_estimate"]["length"] == pytest.approx(
        b["topology"]["flat_blank_estimate"]["length"], abs=1e-3)


def test_step_roundtrip(tmp_path):
    path = str(tmp_path / "l.step")
    with open(os.devnull, "w") as dn, contextlib.redirect_stdout(dn):
        write_step(SAMPLES["l_bracket"][0], path)
        res = recognize_step(path)
    assert res[0]["summary"]["bend"] == 1 and res[0]["summary"]["round_hole"] == 4


def test_thickness_override():
    r = run(SAMPLES["l_bracket"][0], thickness=2.0, k_factor=0.33)
    assert r["thickness_source"] == "user"
    b = r["bends"][0]
    assert b["bend_allowance"] == pytest.approx(math.pi / 2 * (2 + 0.33 * 2), abs=1e-3)
