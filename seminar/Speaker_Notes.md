# Feature Recognition of Sheet Metal Parts from STEP Files — Seminar: speaker notes

48 slides. Part numbers follow the agenda.

## 1. Feature recognition of sheet metal parts from STEP files

Welcome. Today we go from a STEP file, which is just geometry, to a list of manufacturing features: thickness, flanges, bends with angle and radius, holes, slots, cutouts, and a flat-pattern estimate. By the end of the seminar you will have written the core of such a recognizer yourselves in Python. The part on the right is one of our test parts: a U-channel with two 90-degree bends, an obround slot, a rectangular cutout and two holes.

## 2. By the end of this seminar you can…

Four outcomes, matching the four big blocks of the day. Outcome 1 and 2 are understanding; 3 and 4 are doing. The lab at the end is designed so that every student leaves with running code for outcomes 3 and 4. Check the prerequisites now: if someone has never written a Python function, pair them with someone who has.

## 3. Six parts, from theory to running code

Timing is a guide. Parts 1 to 3 build the mental model, part 4 is the core algorithm, part 5 maps the algorithm onto real code, part 6 is where students write it. Use the break to make sure everyone has a working Python environment with cadquery-ocp installed: that is the single most common blocker in the lab.

## 4. A STEP file has geometry, not design intent

Ask the class: if a supplier emails you a STEP file and asks for a price in ten minutes, what do you need to know? Thickness, number of bends, cut length, number of holes, flat size. The native CAD file (SolidWorks, Inventor, Creo) knows these because the designer created a Sheet Metal Bend feature. But STEP is a neutral exchange format: it stores the final shape only, the feature tree is gone. So we must recover the features from the shape. That is feature recognition.

## 5. The finished tool, running in a browser

Live demo if you have a projector and internet: open the web app, pick the U-channel sample, click a bend and a slot in the list, change the K-factor and re-run. Then drop a STEP file exported from the CAD system the students use. Point out that the algorithm takes about a tenth of a second. The same algorithm exists as a Python command-line tool, which is the reference implementation we will dissect.

## 6. Sheet metal fundamentals

Short theory block, about 20 minutes. Many students have used sheet metal tools in CAD but never thought about what the resulting geometry looks like. That is exactly what we need here.

## 7. Anatomy of a bent sheet

This cross-section is the key picture of the day. Point out three things. First, the two wall faces are parallel and exactly t apart: that is how we will find walls and thickness. Second, the bend is made of two cylinders sharing one axis, with radii Ri and Ri plus t: that is how we will find bends. Third, the neutral axis: material on the inside is compressed, on the outside stretched, and somewhere in between a fibre keeps its length. Its position is described by the K-factor, which we need for the flat pattern.

## 8. From a bent part to a flat blank

Do the example on the board. Two ways to the same flat length: add straight lengths plus bend allowances, or subtract bend deductions from outside dimensions. Both must agree; that is a good self-check in the lab. The K-factor is not something the geometry can tell us: it comes from the material and the press brake tooling, so the recognizer takes it as an input, default 0.44. Ask: why can't we read K from the STEP file? Because the bent part looks the same whatever K is; K only matters for the flat state.

## 9. Every feature leaves a geometric fingerprint

This is the thesis of the whole seminar. Rule-based feature recognition is pattern matching on geometry and topology. If you can describe a feature in terms of surface types, their relations (parallel, coaxial, adjacent) and simple measurements (distance, radius, angle), you can write a rule for it. Pause here and ask students for the fingerprint of a round hole before showing the next slide.

## 10. What each feature looks like in the geometry

This table is the specification of the recognizer. Each row becomes a rule in part 4. Let students guess some rows before revealing. Note the pattern: walls and bends are found from pairs of faces (parallel planes, coaxial cylinders), holes and cutouts are found from inner loops of wall faces, and contour features from the outer loop. Anything that matches no row is reported as unclassified, possibly a formed feature such as a louver or an emboss.

## 11. STEP files and B-rep

About 25 minutes. Goal: students should be able to open a STEP file in a text editor and recognise the structure, and know the B-rep vocabulary that every CAD kernel (Parasolid, ACIS, OpenCASCADE) uses.

## 12. Inside a STEP file: plain text, one entity per line

If possible, open the actual file in a text editor and scroll. Make the point that STEP is not a mesh like STL: the cylinder is stored as an exact cylinder with an axis and a radius, so we can read the bend radius directly instead of estimating it. The .F. orientation flag is the single most common source of bugs in hand-written recognizers; we come back to it in the pitfalls.

## 13. B-rep: topology plus geometry

Separate the two ideas clearly. Topology is the connectivity graph, geometry is the maths attached to each node. Sanity check you can show: the Euler–Poincaré formula V − E + F − (L − F) = 2(S − G). For the L-bracket: 24 − 36 + 14 − (22 − 14) = −6 = 2(1 − 4), so genus 4: the four holes. This is a nice way to convince students the counts are consistent. The same structure exists in every CAD kernel; OpenCASCADE calls these TopoDS_Solid, TopoDS_Shell, TopoDS_Face, TopoDS_Wire, TopoDS_Edge and TopoDS_Vertex.

## 14. Three surface types cover almost every part

Because a STEP file stores exact analytic surfaces, every bend and every hole is a true cylinder with a known axis and radius. The convexity test is the first piece of real geometry reasoning in the seminar, so draw it on the board as well. The normal must be the outward normal of the solid, which means respecting the face orientation (the .F. flag); OpenCASCADE gives you the oriented normal if you ask through BRepGProp_Face.

## 15. The face adjacency graph

Walk through the graph: the top surface of the sheet runs base top, bend inner, flange inner; the bottom surface runs base bottom, bend outer, flange outer. Bend faces meet walls tangentially, so there is no sharp edge to see, only a B-rep edge. Hole walls bridge the two sides of one wall. The thin edge faces all around the outline touch everything. In OpenCASCADE the graph comes from one call, TopExp.MapShapesAndAncestors(solid, EDGE, FACE, map), which we will see in the code part. Classic AAG work also labels each link convex or concave; for sheet metal the face attributes do most of the work.

## 16. The recognition pipeline

This is the core of the seminar, about an hour. For each step show the rule, the picture and the numbers on a sample part. Encourage students to predict the output before you show it.

## 17. Nine steps from a STEP file to a feature list

The order matters. Thickness must come first because every later rule compares distances and radii with t. Walls come before bends because a bend is defined as something that connects two walls. Cutouts come after bends so a hole crossing a bend is not confused with the bend itself. Whatever is left at the end is reported, not silently dropped: a recognizer should say what it did not understand.

## 18. Turn every face into a row of numbers

This table is literally what the code builds in step 2: a FaceInfo record per face. Ask the class to label the faces before revealing the last column: two big planes with opposite normals and equal area, those are a wall; two cylinders on the same axis with radii 2 and 4, that is a bend; a small concave cylinder, a hole. The students are now doing feature recognition by hand, which is exactly what the code automates.

## 19. Thickness is a vote, not a measurement

Why not just take the smallest distance? Because small features create small distances too: a narrow strip of material between a cutout and the edge of the part can be only a few millimetres wide, and its two edge faces form an opposite, overlapping pair. Why the overlap test? The two sides of a sheet must face each other. Faces that are parallel and opposite but sit side by side, for example on two different flanges, are not the two sides of one sheet, and the overlap test rejects them. Area weighting makes the method robust: the sheet faces are by far the largest faces of any sheet metal part. If no pair exists at all, the part is not sheet metal.

## 20. Walls are face pairs exactly t apart

Union-find (disjoint sets) is a five-line data structure every engineering student should know: each item points to a parent, find follows the pointers to the root, union links two roots. Here it merges face pairs into walls. On the U-channel the result is W1, the 100 × 80 base, and two 100 × 30 flanges W2 and W3. The tolerance on t is 2 percent, or five times the model's linear tolerance, whichever is larger: exact comparisons of floating-point numbers never work on CAD data.

## 21. A bend is a coaxial cylinder pair with Ro − Ri = t

Why the union of intervals for the angle? A bend can be split into several cylinder faces, for example when a hole crosses it, and simply adding their angles double-counts. The collar case shows why classification by angle matters: an extruded hole is also a concave and convex cylinder pair with a radius difference of t, but it goes all the way round. The walls a bend connects are simply the wall faces next to its cylinders in the adjacency graph. A sharp bend, modelled with zero inside radius, has no inner cylinder at all: the inside is just an edge between two walls, while the outside is a cylinder of radius t.

## 22. Up or down? Walk the part from the base

This step turns a set of features into a structure, the wall tree, which is what a press brake operator needs: the bend sequence and the direction of each bend. The trick is that up and down are only meaningful relative to a chosen reference side, so we fix one side of the base and propagate it through the tree. The offset height 34.5 mm is measured between the mid-planes of the two outer walls. This step also prepares the flat pattern, which we compute at the end of part 4.

## 23. Every hole starts as an inner loop of a wall face

The B-rep gives us holes almost for free: a face with a hole in it has an extra wire. The flood fill was added after a real bug: the first version reported the countersink as two separate cutouts, one for the cylinder and one for the cone, because only the cylinder touches the top loop. Lesson for the students: build test parts for each feature and look at the output. Loops whose faces belong to an extruded hole are skipped here, since the collar was already reported in step 5.

## 24. Name the cutout from the faces around it

The rules are checked in this order and the first match wins. Each rule is a few lines of code counting surface types and checking one or two geometric relations, such as coaxial, equal radius or opposite normals. Point out the last row: when nothing matches, the recognizer says so and keeps the evidence. In the lab, exercise 4 asks students to add a row to this table.

## 25. What is left: the outline, and what we cannot name

The same convexity test from the surfaces slide separates notches from corner rounds. Step 8 is about engineering honesty: formed features such as louvers, embosses and lances are made of B-spline or toroidal faces that our simple rules do not cover. Instead of forcing them into a category, the recognizer reports them with their location and area. A designer or a later, smarter rule can take it from there. This is also a natural place to discuss the limits of rule-based recognition, which we return to at the end.

## 26. From the wall tree to a flat blank

Two independent numbers that agree are the best test there is: the blank size computed from lengths and the developed area computed from face areas use different data, yet blank area minus cutouts equals the developed area to the square millimetre. Use this as an exercise check. The flat blank only handles a chain of parallel bends, which covers brackets, channels and Z-profiles. Real unfolding of arbitrary parts is what CAD sheet metal modules do, and it is a good topic for a project.

## 27. Rules that survive real CAD files

This slide is the difference between a demo and a tool. Every item here came from a real bug or a real file during development. Emphasise the tolerance rule: students will instinctively write if radius_outer - radius_inner == t, and it will fail on the first STEP file from another CAD system. The rotation test is a cheap and powerful idea they can reuse in any geometry project.

## 28. A stamped bracket breaks the plane/cylinder rules

This happened during the development of the course tool: a real bracket from industry was rejected as "not sheet metal". It is the best teaching moment in the seminar. The rules were correct for the parts we designed them on, and silently wrong on the first real part from a different process. Ask the class which assumption broke. Answer: surface type. Stamped and drawn parts, and many CAD exports of ordinary parts, describe the skins as B-spline surfaces even where they are flat or cylindrical. The next slide shows a method that asks only geometric questions.

## 29. Rays find the sheet, normals find the shape

Walk through the four steps with the cup on the right. Step 1 replaces "find two parallel planes": a ray from a skin always leaves the material after t, whatever the surface. Step 3 is the key idea and needs one minute of geometry: collect the unit normals of a face as points on a sphere. A plane gives one point. A cylinder or cone gives points on a circle, so they lie in a plane and the smallest eigenvalue of their covariance is zero. A dome or a torus gives a patch of the sphere: the sheet was stretched, and a stretched region cannot be unfolded. That is why the tool reports a blank area, not a flat pattern, for drawn parts. As a check, the same general analysis, forced onto the press-brake samples, gives the same bends and holes as the original rules. Good project topic: name the drawn regions (emboss, bead, dimple, louver) from their shape.

## 30. Tools and code

About 40 minutes. We set up the environment, then read the four most important pieces of code. The goal is that every student leaves with a working installation and knows where each step of the pipeline lives in the code.

## 31. Free, open-source and pip-installable

OpenCASCADE is the open-source geometry kernel behind FreeCAD and many commercial tools. Commercial kernels such as Parasolid (SolidWorks, NX) and ACIS work the same way conceptually; what students learn here transfers. A native CAD API can tell you a feature was created as a sheet metal bend, but only for that CAD system's own files. Recognition from STEP works for any supplier's file, which is why it is used in quoting and manufacturing.

## 32. Install once, check four things

Do this during the break, or better, send it out before the seminar. The most common problems: an unsupported Python version (cadquery-ocp needs 3.11 to 3.14), installing into the wrong environment (check with which python or where python), and corporate proxies blocking pip. If one student cannot install, pair them with a neighbour for the lab. Everything else in the seminar only needs these four packages.

## 33. Read a STEP file and list its faces

Type this live if you can. It is the hello world of CAD programming, and it works on any STEP file the students bring. The odd import of ShapeMap is an OCP naming detail: in C++ the class is TopTools_IndexedMapOfShape. Tip: the OpenCASCADE reference documentation is written for C++, but the names map one to one, so students can search for the C++ class name.

## 34. Adjacency in one call, convexity in one line

MapShapesAndAncestors is the key call: for every edge of the solid it lists the faces that contain it, and in a closed solid that is always two faces. The second half is the convexity test from the surfaces slide in code. BRepGProp_Face returns the normal with the face orientation already applied, which is why we use it instead of the raw surface normal. u_mid and v_mid are the middle of the face's parameter range.

## 35. Thickness in 16 lines

Read it line by line with the class and map each line back to the rule on the thickness slide: opposite normals, behind, overlap, nearest, vote. A.samples are a few points inside face A, found with BRepClass_FaceClassifier in parameter space; inside(B, q) projects q into B's parameter space and asks the same classifier. The real code groups distances within 1 percent instead of rounding, which matters for inch parts and odd thicknesses. This simplified version gives the same partners and the same t on all seven sample parts.

## 36. Bends: pair, group, measure, classify

The coaxial test has two parts: the axis directions must be parallel (the absolute value of their dot product is 1), and the second axis point must lie on the first axis line (its distance from that line, the component perpendicular to the axis, is near zero). Union-find groups faces because one bend can consist of several inner and outer faces. The angle comes from the inner faces only; the sharp-bend rule, a lone convex cylinder of radius t between two walls, is a few extra lines in the real code. On the sample parts this snippet finds the same bends, hem and extruded hole as the full recognizer.

## 37. How do we know it works? Parts with known answers

Testing is the habit to take home. Most bugs in this project were found by a test part, not by reading code: the countersink split in two, the bend angle overestimated, the collar bore reported as a cutout, the block accepted as sheet metal. The negative test, a part that must not be recognised, is easy to forget and very valuable. After the seminar, students should test with real STEP files from their own CAD system, where the answer is known from the model tree.

## 38. From a Python script to a web app

This slide is optional. It shows that once the rules are clear and tested, moving them to another platform is straightforward, because OpenCASCADE exists in many forms: C++, Python, WebAssembly. The JavaScript port is about 850 lines, one to one with the Python. A nice student project: add a feature to both versions and extend the cross-check.

## 39. Hands-on lab

Students work in pairs. The first three exercises rebuild the core of the pipeline; the fourth is open-ended. Walk around: the most common blockers are environment problems and forgetting the face orientation.

## 40. Fill in the TODOs in lab/lab.py, one exercise at a time

Students only write the recognition logic. Face characterisation (step 2) is given as load_faces, which returns face records with type, area, normal, axis, radius, convexity and sample points, so nobody gets stuck on OpenCASCADE details after exercise 1. Pair a stronger programmer with a stronger mechanical engineer. Checkpoints: after 15 minutes everyone should have exercise 1, after 35 minutes exercise 2.

## 41. Read a STEP file and list its faces

Answers: F5 and F12 are a coaxial pair with radii 2 and 4, so a bend with Ri = 2 and t = 2. F6, F7, F13 and F14 have radius 3.25: four holes of diameter 6.5. Thickness: the difference of the bend radii, 2 mm, which the big plane pairs will confirm in exercise 2. Students who finish early can print the outward normal of each plane, or try a STEP file from their own CAD system.

## 42. Find the thickness and the walls

Answer to the question: a sheet must be thin compared with its size. The recognizer rejects a part when t is more than 20 percent of its second-largest dimension (20 of 30 mm here), or when walls and bends cover less than 70 percent of the surface. Common mistakes: forgetting that d must be positive (the partner is behind the face), and comparing floats with ==. For the hemmed bracket, the two walls of the hem are only 2 mm apart, yet the nearest-partner rule still finds t: the face across the gap lies in front of a face, not behind it, so it is never a candidate.

## 43. Find the bends and check the flat length

Answer: with K = 0.33 the bend allowance is π/2 · (2 + 0.33 · 2) = 4.178 mm, so the flat length drops to 94.178 mm. The mixed-features part has a sharp bend, which this exercise ignores; it is only a few more lines, a lone convex cylinder of radius t touching two walls. Typical bugs: taking the angle from all faces instead of the inner ones, and forgetting abs() in the coaxial test, since two axes can point in opposite directions.

## 44. Add a rule of your own: pick one

Option A is the most "mechanical engineering" one and connects recognition to real value: automatic manufacturability checks are a main industrial use of feature recognition. Guideline values differ between suppliers and materials, so tell students to treat 2.5 t + Ri as a parameter. To see a violation, move a hole closer to the bend in smfr/samples.py, for example on the L-bracket. Option B on a bent part is harder, because loop edges along the bends are not cut edges and bend lengths change when unfolded; leave that as a follow-up project.

## 45. What goes wrong, and how to spot it

Each row is a real failure mode. The faceted STEP one surprises people: some STEP files are produced from scanned or mesh data and contain only small planar triangles, and no rule based on analytic surfaces can work on them. Ask the supplier for a native export. Have students say which of these they hit during the lab.

## 46. Where feature recognition goes next

Good thesis and project topics live here. Machine learning approaches learn feature labels directly from B-rep data, using the same face adjacency graph we built by hand as their input structure. They handle messy, real-world geometry better, but need labelled training data and give less exact parameters. A practical system often combines both: learning to propose, rules to measure. The industrial uses are all live businesses: online manufacturing platforms quote sheet metal parts within seconds of a STEP upload, using exactly this kind of recognition.

## 47. Can you do these now?

Give students two minutes to tick the boxes honestly, then ask for a show of hands on the ones nobody ticked; revisit those slides briefly. This list doubles as an exam or assignment blueprint: each item can be turned into a question or a small task.

## 48. To keep going

Point students at the OpenCASCADE Modeling Data guide first: it explains the topology and geometry classes we used today. The 1988 paper by Joshi and Chang introduced the attributed adjacency graph and is still the starting point of most surveys. Han, Pratt and Regli's status report is a readable overview of rule-based approaches. UV-Net and BRepNet are the entry points to the machine learning literature.
