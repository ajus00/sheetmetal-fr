# Sheet Metal Feature Recognition from STEP files

[![tests](https://github.com/ajus00/sheetmetal-fr/actions/workflows/tests.yml/badge.svg)](https://github.com/ajus00/sheetmetal-fr/actions/workflows/tests.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776ab)
![OpenCASCADE](https://img.shields.io/badge/geometry-OpenCASCADE-2f5d84)
![MIT licence](https://img.shields.io/badge/licence-MIT-6b7280)
![runs in the browser](https://img.shields.io/badge/web%20app-runs%20in%20your%20browser-c94f24)

**[▶ Open the web app](https://ajumenon.com/sheetmetal-fr/)** · **[Seminar slides](https://ajumenon.com/sheetmetal-fr/seminar/)** · **[Project page](https://ajumenon.com/feature-recognition/)**

Give it a STEP file of a sheet metal part and it tells you what a sheet metal engineer would see: the
**thickness**, the **walls**, every **bend and hem**, every **hole, slot and cutout**, any **drawn (stretched) regions**,
and the **bend allowance and flat blank**. It handles both press-brake parts (flat walls, cylindrical bends) and
**stamped or deep-drawn parts** whose surfaces are free-form B-splines.

The web app runs entirely in your browser. The STEP file is never uploaded, so it is safe for confidential designs.

![The web app with a press-brake U-channel: bends, cutouts and walls listed next to the 3D view](docs/screenshot.png)

![The web app with a drawn cup made of B-spline surfaces: the drawn region in purple, flange and holes recognised, no exact flat pattern](docs/screenshot-drawn.jpg)

---

## Contents

- [Why](#why)
- [Quick start](#quick-start)
- [What is recognised](#what-is-recognised)
- [How it works](#how-it-works)
- [Validation](#validation)
- [Seminar and lab](#seminar-and-lab)
- [Repository layout](#repository-layout)
- [Known limitations](#known-limitations)
- [Credits](#credits)
- [Licence](#licence)

## Why

A STEP file describes a part as surfaces, edges and points. It never says *bend*, *hole* or *thickness*,
yet that is what manufacturing needs: thickness picks the material and machine, bends set up the press brake,
holes and cutouts become the laser program, and the flat blank drives nesting and cost. **Feature recognition**
rebuilds that design intent from geometry alone. This project does it with explicit, readable rules, so every
result can be traced back to the geometry that produced it.

## Quick start

### In the browser

Open **[ajumenon.com/sheetmetal-fr](https://ajumenon.com/sheetmetal-fr/)**, drop a `.step` / `.stp` file, or pick a sample part.
You get a 3D view coloured by feature class (click a face or list entry to highlight a feature), the feature list with
dimensions, bend allowance for your K-factor, a flat-blank estimate, and JSON / CSV export.
`?sample=z_bracket` in the URL opens a given sample.

Offline, on your own computer:

```bash
git clone https://github.com/ajus00/sheetmetal-fr.git
cd sheetmetal-fr
python run_webapp.py          # serves docs/ on http://localhost:8000 and opens the browser
```

### Python command line

Needs Python 3.11 or newer.

```bash
pip install -r requirements.txt

python -m smfr part.step                                   # summary in the terminal
python -m smfr parts/*.step --json out/json --plot out/plots -k 0.40
python -m smfr part.step --mode formed                     # force the general (formed-part) analysis
```

| option | meaning |
|---|---|
| `-t`, `--thickness` | use this sheet thickness instead of detecting it |
| `-k`, `--k-factor` | K-factor for bend allowance and flat estimates (default 0.44) |
| `--mode bent\|formed\|auto` | which analysis to run (default `auto`, see below) |
| `--json` | full machine-readable result (a file, or a directory for several inputs) |
| `--plot` | PNG with faces coloured by feature class and labelled with feature IDs |

### Python library

```python
from smfr.recognizer import recognize_step

for solid in recognize_step("part.step"):
    solid.pop("_recognizer")          # OpenCASCADE objects, not serialisable
    print(solid["analysis"], solid["summary"])
    print(solid["bends"])
```

## What is recognised

| class | features | parameters reported |
|---|---|---|
| Sheet | thickness, sheet-metal yes/no | *t*, bounding box, share of the surface that is sheet |
| Walls | base and flanges | size, area, top normal, connected bends, parent |
| Bends | bend, **hem** (≥ 170°), **sharp bend** (R = 0) | angle, inner/outer R, R/t, length, axis, up/down, BA, OSSB, BD |
| Cutouts | round, **countersunk** and **counterbored** holes, obround slot, rectangular, rounded-rectangle, polygonal and irregular cutouts | diameter(s), cone angle, length × width, corner R, area, perimeter, centre |
| Formed | extruded hole (collar), offset / joggle (Z-bend pair) | ID/OD, height; offset height |
| Drawn | **drawn (double-curved) regions** on free-form skins | area, draw depth, minimum radius |
| Contour | radius notch, corner round | radius, arc angle, location |
| Other | unclassified regions (louvers, embosses, lances, …) | surface types, area, centre |
| Flat | developed area, flat-blank length × width; blank area for drawn parts | K-factor based; volume / *t* for drawn parts |

## How it works

There are two analyses. The first is fast and exact for press-brake parts. The second does not care how the
surfaces are stored, so it also handles stamped and drawn parts and CAD exports that write everything as B-splines.
In `auto` mode the first runs, and the second takes over when the first cannot explain the part.

### 1. Press-brake parts: rules on planes and cylinders

1. **Face analysis.** For every face: surface type, outward normal, axis, radius, concave or convex, angular coverage and area.
2. **Thickness by voting.** Each planar face finds the nearest opposite plane that overlaps it, and votes for that distance with its area. The winner is *t*.
3. **Walls.** Plane pairs exactly *t* apart are grouped (union-find). The largest wall is the base.
4. **Bends.** A coaxial pair of concave and convex cylinders with radii *t* apart is a bend. Covering ≥ 170° makes it a hem, 360° an extruded hole. A lone convex cylinder of radius *t* is a sharp bend.
5. **Cutouts.** Each inner loop of a wall is flood-filled through the faces around it (so a countersink's cone and cylinder become one feature) and classified by its surfaces.
6. **Contour.** Leftover concave cylinders are notches, convex ones are corner rounds.
7. **Topology.** A breadth-first walk from the base over the bends gives bend directions, offsets and joggles, and the flat blank.

### 2. Stamped and drawn parts: general analysis on the mesh

`smfr/formed.py` (in the browser: `docs/formed.js`) works on the face triangulation and never looks at the surface type.

1. **Mesh** every face, with exact surface normals at every node.
2. **Skins and thickness.** From each face, cast rays into the material. Faces whose rays leave it at the same depth are skins of the sheet, and that depth is *t*.
3. **Two sides.** Neighbouring skins are on the same side; a ray crosses to the other. A 2-colouring splits them into side A and side B.
4. **Curvature from the Gauss map.** Compare a face's node normals: all equal means **flat**, all in one plane means **single-curved** (a bend, developable), spread over an area means **double-curved** (the sheet was stretched or drawn).
5. **Regions.** Neighbouring faces of one class merge into walls, bends (axis, radius and angle from a least-squares circle fit) and drawn regions (area, depth, minimum radius).
6. **Holes.** The boundary of side A splits into closed loops. The longest is the outer contour; every other loop is a hole (round if a circle fits, otherwise a cutout with length × width).
7. **Blank.** Drawn regions cannot be unfolded. The result says so and estimates the blank area as volume / *t*.

Forced onto the press-brake samples, the general analysis finds the same bends and holes as the rules (tested). It also
recognises the L-bracket after it is converted to B-spline surfaces, which the plane/cylinder rules cannot.

### Bend maths

```
Bend allowance     BA   = θ · (Ri + K·t)
Outside setback    OSSB = (Ri + t) · tan(θ/2)
Bend deduction     BD   = 2·OSSB − BA
Flat length        L    = Σ straight wall lengths + Σ BA
```

Example, U-channel: 30 + 80 + 30 + 2 · (π/2) · (3 + 0.44 · 1.5) = **151.498 mm**, which is what the tool reports.

### Robustness

All tolerances are relative to the part size and *t*, and no rule uses x, y or z directly, so moving or rotating
a part does not change the result (a test rotates a part 37° about a skew axis).

### Two implementations, one answer

| | where | geometry kernel |
|---|---|---|
| **Python** | `smfr/` — reference, batch runs, JSON and PNG output | OpenCASCADE via [`cadquery-ocp`](https://github.com/CadQuery/OCP) |
| **Browser** | `docs/` — static site, analysis in a Web Worker | OpenCASCADE compiled to WebAssembly ([replicad-opencascadejs](https://github.com/sgenoud/replicad)) |

On every push, GitHub Actions runs the Python tests, checks the lab solution, and then checks that the browser
recognizer gives the same results as Python on every sample part (`tests/web_crosscheck.mjs`).

## Validation

```bash
python -m smfr.samples samples     # rebuild the sample parts
python -m pytest -q tests          # 21 tests
```

The sample parts are built in code from known dimensions, so the right answer is known exactly:

| part | what it tests |
|---|---|
| `flat_plate` | every cutout type: holes, countersink, counterbore, slots, rectangle, corner rounds |
| `l_bracket` | one bend with holes on both walls; flat length 94.524 mm |
| `u_channel` | two bends to the same side, cutouts in the base |
| `z_bracket` | up and down bends, offset, radius notch |
| `hemmed_bracket` | a 45° bend followed by a 180° hem |
| `mixed_features` | sharp bend, extruded hole, rounded rectangle, triangle |
| `drawn_cup` | a deep-drawn cup with a square flange, exported as B-spline surfaces |
| `block` | a solid block that must be rejected as not sheet metal |

The general analysis has also been tried on one real stamped bracket (a SolidWorks export with 196 faces and
B-spline skins). That part is not in this repository.

## Seminar and lab

The project is also teaching material: a 4½-hour seminar for BSc mechanical engineering students, from sheet metal
fundamentals and the inside of a STEP file to the full pipeline, followed by a hands-on lab.

- **Slides:** [online](https://ajumenon.com/sheetmetal-fr/seminar/) (→/← to move, N for notes, F for full screen), or `seminar/` as one offline HTML file and a [PDF](seminar/Sheet_Metal_Feature_Recognition_Seminar.pdf), with [speaker notes](seminar/Speaker_Notes.md).
- **Lab (about 75 minutes):** students fill in the TODOs in `lab/lab.py` — list faces with OpenCASCADE, find thickness and walls, find bends and check the bend allowance, then write a rule of their own.

```bash
python lab/lab.py samples/l_bracket.step   # run your functions on one part
python lab/check.py                        # ✓ or ✗ for every exercise on every sample part
python lab/check.py --solution             # the same checks on the reference solution
```

## Repository layout

```
smfr/                  Python package
  recognizer.py          plane/cylinder rules for press-brake parts
  formed.py              general analysis for stamped and drawn parts
  cli.py                 command line (python -m smfr)
  samples.py             builds the sample parts with known features
docs/                  web app, served by GitHub Pages
  app.js, worker.js      user interface and Web Worker
  recognizer.js          browser port of recognizer.py
  formed.js              browser port of formed.py
  samples/               sample STEP files for the site
  seminar/               the slides as served online
  vendor/occt/           OpenCASCADE WebAssembly build (LGPL-2.1)
  vendor/three/          three.js (MIT)
seminar/               slides (offline HTML + PDF), speaker notes, slide sources and build scripts
lab/                   seminar lab: starter with TODOs, checker, reference solution
samples/               sample STEP files, ground truth for the tests
tests/                 pytest suite and the browser-vs-Python cross-check
run_webapp.py          serves the web app offline
```

## Known limitations

- **Formed features are not named yet.** Louvers, embosses, lances, dimples and beads appear as unclassified or drawn regions.
- **Edge cases on the outline.** Cutouts that cross a bend, and rectangular notches or bend reliefs on the outer contour, show up as edge faces.
- **The general analysis gives less.** For free-form parts it reports walls, bends, drawn regions and holes, but not yet bend directions, offsets or a flat-blank length × width.
- **Flat blanks are estimates.** Length × width is computed only for a single chain of parallel bends. For drawn parts, the blank area assumes constant thickness, while real drawing thins the sheet. Exact blanks for drawn parts need forming simulation.
- **Few real parts so far.** Validated on synthetic parts and one real stamped bracket. Exports from SolidWorks, Inventor, Creo, CATIA or NX may need tolerances tuned. Real test parts are welcome.

Results are geometric estimates. Check against your CAD system or forming simulation before production.

## Credits

Made by **[Aju Sukumaran Menon](https://ajumenon.com)**, PhD student in sheet metal tooling design at Jönköping University, Sweden.

Built on [Open CASCADE Technology](https://dev.opencascade.org) (LGPL-2.1), [OCP](https://github.com/CadQuery/OCP),
[replicad-opencascadejs](https://github.com/sgenoud/replicad), [three.js](https://threejs.org) (MIT), numpy, matplotlib and pytest.

Further reading: Joshi & Chang (1988), *Graph-based heuristics for recognition of machined features from a 3D solid model*,
Computer-Aided Design 20(2); Han, Pratt & Regli (2000), *Manufacturing feature recognition from solid models: a status report*,
IEEE Trans. Robotics and Automation 16(6); Jayaraman et al. (2021) *UV-Net* and Lambourne et al. (2021) *BRepNet*, CVPR.

## Licence

The code, slides and lab in this repository are released under the [MIT licence](LICENSE).

Third-party code in `docs/vendor/` keeps its own licence: the OpenCASCADE WebAssembly build is LGPL-2.1
(see `docs/vendor/occt/`) and three.js is MIT. The seminar fonts in `seminar/fonts/` are under the SIL Open Font Licence
(licence files included).
