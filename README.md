# smfr — Sheet Metal Feature Recognition from STEP files

**▶ Web app: [ajumenon.com/sheetmetal-fr](https://ajumenon.com/sheetmetal-fr/)** · **Slides: [seminar deck](https://ajumenon.com/sheetmetal-fr/seminar/)** · **About: [project page](https://ajumenon.com/feature-recognition/)**

Drop in a STEP file and see its features in 3D.
The file is processed entirely in your browser and is never uploaded.

![Web app screenshot](docs/screenshot.png)

`smfr` reads a STEP (AP203/AP214/AP242) solid and recognises its sheet metal features
by rule-based reasoning on the B-rep and its face adjacency graph.
There are two implementations of the same algorithm:

| | where | geometry kernel |
|---|---|---|
| **Web app** | `docs/` (GitHub Pages), runs client-side in a Web Worker | OpenCASCADE → WebAssembly ([replicad-opencascadejs](https://github.com/sgenoud/replicad)) |
| **Python CLI / library** | `smfr/`, batch processing, JSON + PNG output | OpenCASCADE via `cadquery-ocp` |

CI checks that the two give the same results on every sample part (`tests/web_crosscheck.mjs`).

## Web app

Open the page and drop a `.step`/`.stp` file, or pick one of the sample parts. You get:

* a 3D view coloured by feature class: hover for details, click a face or list entry to highlight a feature;
* thickness, a sheet metal yes/no verdict, the wall/bend tree, and every bend, hole, slot, cutout, notch and corner round with its dimensions;
* bend allowance / deduction for a K-factor you choose, plus a flat-blank estimate;
* JSON and CSV export.

To run it locally (any static file server works):

```bash
cd docs && python -m http.server 8000
```

Then open http://localhost:8000. `?sample=z_bracket` opens a given sample.

## Python CLI

### Install & run

```bash
pip install cadquery-ocp numpy matplotlib pytest
```

```bash
python -m smfr part.step
```

```bash
python -m smfr parts/*.step --json out/json --plot out/plots -k 0.40
```

| option | meaning |
|---|---|
| `-t/--thickness` | force the sheet thickness instead of detecting it |
| `-k/--k-factor` | K-factor for bend allowance / flat estimates (default 0.44) |
| `--json` | full machine-readable result (file, or directory for several inputs) |
| `--plot` | PNG with faces coloured by feature class and labelled with feature IDs |

Python API:

```python
from smfr.recognizer import recognize_step
for solid in recognize_step("part.step"):
    solid.pop("_recognizer")      # OCC objects, not serialisable
    print(solid["summary"], solid["bends"])
```

## What is recognised

| class | features | parameters reported |
|---|---|---|
| Sheet | thickness, sheet-metal check | t, bounding box, share of the area that is sheet faces |
| Walls | base + flanges | size, area, "top" normal, connected bends, parent |
| Bends | bend, **hem** (≥170°), **sharp bend** (R = 0) | angle, inner/outer R, R/t, length, axis, up/down, BA, OSSB, BD |
| Cutouts | round hole, **countersunk** / **counterbored** hole, obround slot, rectangular, rounded-rectangle, polygonal, irregular cutout | diameter(s), cone angle, length/width/direction, corner R, area, perimeter, centre, through/blind |
| Formed | extruded hole (collar), offset / joggle (Z-bend pairs) | ID/OD, height; offset height |
| Contour | radius notch, corner round | radius, arc angle, location |
| Other | unclassified regions (louvers, embosses, lances, non-uniform areas) | surface types, area, centre |
| Flat | developed-area estimate, flat-blank length × width (single chain of parallel bends) | K-factor based |

## Method

1. **Face analysis.** For each face: surface type, outward normal (orientation-aware), axis, radius,
   convexity (normal vs. radial direction), angular coverage, axial extent, area and interior sample points.
2. **Thickness.** For each planar face, find the nearest anti-parallel planar face that overlaps it when
   projected along the normal (checked with a face classifier). The area-weighted mode of those distances is *t*.
3. **Walls.** Planar face pairs at distance *t* are grouped with union-find. Other planar faces are edge faces.
4. **Bends.** A bend is a coaxial pair of concave and convex cylinders whose radii differ by *t*. A pair that
   covers 360° is an extruded hole. A lone convex cylinder of radius *t* between two walls is a sharp bend.
5. **Cutouts.** Inner wires of wall faces, flood-filled through the non-sheet faces that bound them
   (so a countersink's cone and cylinder become one feature), then classified by their bounding surfaces.
6. **Contour.** Leftover concave cylinders become notches; leftover convex cylinders become corner rounds.
7. **Topology.** Breadth-first walk from the largest wall over the bends. It gives each bend's direction
   relative to the base "top" side, the feature tree, offsets/joggles and the flat estimates.

All checks are relative to the part size and *t*, so results do not depend on position or orientation
(covered by a test).

## Validation

`python -m smfr.samples samples` builds 7 synthetic parts with known features (plate with every cutout
type, L-bracket, U-channel, Z-bracket with notch, 45°+hem bracket, sharp bend + collar + polygonal cutout,
and a non-sheet block). `pytest tests` checks the recognised features and dimensions against that ground truth.
Flat lengths match the textbook formula, e.g. U-channel 30+80+30 + 2·(π/2)(3+0.44·1.5) = 151.498.

## Offline use

* **Web app:** `python run_webapp.py` serves `docs/` on http://localhost:8000 and opens the browser. No internet needed.
* **Seminar slides:** `seminar/` holds the deck as a single HTML file and as a PDF, plus speaker notes (see `seminar/README.md`).
* **Python CLI and lab:** need only the packages in `requirements.txt`, installed once.

## Seminar lab

`lab/` holds a hands-on lab for teaching the method (four exercises, about 75 minutes):

```
python lab/lab.py samples/l_bracket.step   # run your functions on one part
python lab/check.py                        # check every exercise on all sample parts
python lab/check.py --solution             # the same checks on lab/solution.py
```

Students fill in the TODOs in `lab/lab.py`: listing faces with OpenCASCADE (exercise 1), thickness and walls
(exercise 2), bends and bend allowance (exercise 3), and a rule of their own (exercise 4).
`check.py` compares their answers with the full recognizer.

## Known limitations

* Cutouts that cross a bend, and rectangular notches/bend reliefs on the outer contour, are not classified as features.
  They show up as edge faces.
* Louvers, embosses, lances, dimples and beads are only flagged as *unclassified regions* (their surfaces are listed).
  Adding a rule per form type is the natural next step.
* Bends must be cylindrical (true for virtually all CAD sheet metal exports). Conical and rolled bends are not handled.
* The flat-blank length × width is only computed for a single chain of parallel bends. Otherwise use the developed area.
* Only tested so far on the synthetic parts. Real exports from SolidWorks, Inventor, Creo etc. should be checked;
  heavily split faces are handled by grouping, but tolerances may need tuning.

## Author

[Aju Sukumaran Menon](https://ajumenon.com), Jönköping University. Built as teaching material for a BSc seminar on sheet metal feature recognition.

## Repository layout

```
docs/                  GitHub Pages site (index.html, app.js, worker.js, recognizer.js)
docs/vendor/occt/      OpenCASCADE WebAssembly build (LGPL-2.1, see LICENSE there)
docs/vendor/three/     three.js (MIT)
docs/samples/          sample STEP files used by the site
docs/seminar/          the seminar deck and PDF, as served on the site
seminar/               seminar slides (offline HTML + PDF), speaker notes, sources
lab/                   seminar lab: starter with TODOs, checker, reference solution
smfr/                  Python package: recognizer, CLI, sample-part generator
samples/               sample STEP files (ground truth for the tests)
tests/                 pytest suite + JS/Python cross-check
```
