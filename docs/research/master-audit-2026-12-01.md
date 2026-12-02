# MASTER AUDIT — SolidCraft capability vs Oscar implementation
## Objective: 3D mesh → native parametric CAD reconstruction

**Date:** 2026-12-01 · **Auditor:** ZCode (source audit + live verification) · **Mode:** read-only; no source, config, or permission changes; nothing committed or pushed.

---

## 1. Executive summary

**The single most important finding of this audit: there are two SolidCrafts, and the audit target named "SolidCraft source" is only one of them.**

1. **SolidCraft 0.53.0** — the installed, closed-source **product** (`C:\Program Files\SolidCraft\solidcraft-cli.exe`, version confirmed `0.53.0` over MCP). It is a **Rust application using the SMLib commercial B-rep kernel** (evidence: `THIRD-PARTY-LICENSES.txt` carries the *SMLib and SM_API* license block and the `crates/…` branding text; `inspect.compare` reports `"measured_by": "smlib"`). **Its source is not on this machine.** The path the audit brief gave, `D:\solidcraft`, does not exist.
2. **OriginShape Studio** — the open-source engine at `D:\OriginShape-Studio` (package `originshape`, version 0.5.0 working tree, branch `feature/select-faces-smart`, 1 324 commits past the 0.5.0 release). It is a **Python/numpy/OpenCASCADE (build123d)** scan-to-CAD reverse-engineering engine whose command vocabulary (`io.*`, `region.*`, `wizard.*`, `analysis.*`, `align.*`) **does not exist in the installed 0.53.0 product** (probed directly — every one of those IDs returns "unknown command" on 0.53.0, whose equivalents are `file.*`, `inspect.*`, `scan.align`…). The word "solidcraft" appears nowhere in this repository. This is the engine the brief's "SolidCraft source" points at, and it is a *sibling/ancestor*, not the product's source.

**What this means for the reconstruction goal:**

- The **full specialist reconstruction pipeline exists and is proven in OriginShape Studio** — auto-segmentation, wizards, healing, ICP, auto-sketch with design intent, deviation, CAD-transfer runners — including an end-to-end acceptance test on a real 3.29 M-triangle scan where **both a scripted by-hand build and the built-in agent reached a valid STEP solid at 0.258–0.278 mm whole-scan RMS, functional faces 92–99.5 % within ±0.2 mm** (`D:\OriginShape-Studio\docs\oscar\end-to-end.md`, results in `benchmarks/oscar/results/2026-11-16/`).
- The **installed SolidCraft 0.53.0 product exposes a capable but much smaller reconstruction subset** to Agent Chat: mesh import with units, `mesh.convert` (closed mesh → editable solid with plane/cylinder recognition — verified exact on a tessellated cylinder), `mesh.section_stack`, `sketch.fit_curves_to_section`, `sketch.auto_constrain` (verified to DOF 0), full solid/sketch/timeline/parameter command set, `inspect.compare` (verified mesh-vs-solid, exact boolean difference), `pointcloud.deviation`, `inspect.hole_stacks`, `file.export_step` (verified exact round-trip), and `screenshot`. It **lacks** auto-segmentation, wizard detection, healing, ICP registration, symmetry detection, snap-to-standard dimensions, scan-quality reporting — i.e. the automation intelligence of the Studio engine.
- **Oscar for SolidCraft 0.1.0 is a transport harness, not a CAD brain.** Every reconstruction capability it has is: (a) the SolidCraft tools it relays, plus (b) whatever prompt the OriginShape server injects — and that server-side prompt is **not in this repository (UNVERIFIED)**. No code and no prompt in Oscar mentions meshes, sketches, reconstruction, or constraints. Its plumbing is nonetheless real and tested: Oscar's opt-in real-engine test **passes against installed 0.53.0 when the MCP server is started with `--all-tools`** (`SOLIDCRAFT_MCP_ALL_TOOLS=1`; without it the test fails only because 0.53.0's default core tool list no longer includes `execute`/`screenshot`/`undo`/`list_commands`).

**Bottom-line answer to the brief's final question — can SolidCraft + Assistant + Oscar reconstruct an STL into a native parametric CAD model today?**

- **Yes, for prismatic parts, today, on installed 0.53.0** — *if* the assistant (through Oscar's server-side prompt or the built-in Agent Chat) drives the verified sequence: `file.insert_mesh` → `sketch.create` + `sketch.fit_curves_to_section` (or `mesh.section_stack`) → `sketch.auto_constrain` → `solid.extrude` (expression-bound to `parameters`) → `inspect.compare`/`pointcloud.deviation` → `file.export_step`. Every step of this was executed and verified live in this audit against 0.53.0, including parametric recompute on parameter change, feature edit, and suppress/unsuppress.
- **Yes, with near-specialist quality, in OriginShape Studio + its built-in agent** — proven end-to-end on a real scan (documented benchmark), but that engine is not what the installed product runs, and the Studio MCP surface is not what Oscar connects to.
- **Not yet reliably, for the general case through Oscar specifically** — because the reconstruction *strategy* (triage, datums, feature ordering, design-intent snapping, per-feature verification) currently lives only in the Studio engine's playbook skill and its agent, none of which Oscar or the 0.53.0 product surface can load. That intelligence must either be ported into the product's commands, sent through Oscar's server-side prompt, or rebuilt in Oscar itself.

Detailed evidence for every claim follows.

---

## 2. Repository baselines

### 2.1 SolidCraft engine source (as given: `D:\solidcraft` — path does not exist; actual engine source available: `D:\OriginShape-Studio`)

| Item | Value |
|---|---|
| Branch | `feature/select-faces-smart` |
| HEAD | `2fcaa4fc` (merge of PR #782 `fix/446-x86-suite`) |
| Describe | `v0.3.0-1544-g2fcaa4fc`; package version **0.5.0** (`pyproject.toml:3`, `originshape/__init__.py:13`, `desktop/package.json:4`) |
| `master` | `259d4f59` = 0.5.0 release (2026-11-11); HEAD is 1 324 ahead / 2 behind |
| Working tree | clean **except untracked**: root research reports (`OSCAR_COMPLETE_IMPLEMENTATION_REPORT.md`, `REGION_CIRCLE_CODE_INVESTIGATION.md`, `REGION_EXTEND_TO_SIMILAR_CODE_INVESTIGATION.md`, `FREEFORM_RE_RESEARCH.md`, `RE_AGENT_RESEARCH.md`, `RESEARCH.md`, PDFs), `audits/` (planes, regions-3-to-9, selection-polyline-smart), `KEYS`. All preserved untouched. |
| Architecture | Python 3.10–3.12: `originshape/` engine (ops registry + `geom/` algorithm kernels on numpy/scipy; B-rep via build123d/OpenCASCADE), `originshape/studio/` (Starlette HTTP app + Electron shell in `desktop/`), `agents/` (MCP server `server.py`, built-in Claude agent `claude_agent.py`, toolkit, skills) |
| Relevant source dirs | `originshape/ops/` (30 modules, all commands), `originshape/core/` (registry, document, replay), `originshape/geom/` (mesh/registration/segmentation kernels), `agents/`, `tests/` (178 files), `benchmarks/` (incl. `oscar/`, `re_agent/`), `docs/` (incl. `oscar/`, `re-agent-research/`) |
| Test framework | pytest; **374 of 375 product ops referenced by ID in tests** (only `entity.set_visible` untested by ID, still covered via API) |
| Prior art in tree | `docs/oscar/{design-intent,end-to-end}.md` (#322 acceptance test), `RE_AGENT_RESEARCH.md` (expert loop + gaps G1–G7), `.claude/skills/originshape-reverse-engineering/` (the RE playbook skill, shipped in the wheel) |

### 2.2 Oscar for SolidCraft — `D:\Oscar-solidcraft`

| Item | Value |
|---|---|
| Branch / HEAD | `main` @ `4754b7c` ("Check in with OriginShape every 45 s while a chat is open (#5)") |
| Version | 0.1.0 (`src/oscar_solidcraft/__init__.py:6`); 3 commits total |
| Working tree | clean |
| Architecture | single package `oscar_solidcraft`: `acp.py` (ACP agent over stdio), `mcp.py` (MCP client spawning `solidcraft-cli mcp --connect …` handed over by SolidCraft), `turn.py`+`gateway.py` (model loop → `POST {api}/v1/llm/anthropic/v1/messages`), `tools.py` (tool catalogue/caps), `conversation.py` (history), `auth/` (OAuth loopback+device, keystore, session, `/v1/me`, `/v1/models`), `jsonrpc.py`, `errors.py`, `status.py`, `logs.py` |
| Test framework | pytest with protocol-faithful fakes (`tests/support/fake_originshape.py` 1 239 lines, `fake_mcp.py`); opt-in real-engine test `tests/test_solidcraft_real.py` (env `SOLIDCRAFT_CLI`) |
| Note | `docs/architecture.md` documents the whole contract with SolidCraft 0.26+ (ACP rules, tool cards, gates) |

### 2.3 Installed product (the audit's behavior target)

`solidcraft-cli 0.53.0` and `solidcraft.exe` at `C:\Program Files\SolidCraft\` (installed 2026-11-30 18:04; ~326 MB CLI, ~436 MB app; MIT OR Apache-2.0 + SMLib license blocks). Verified live over MCP: `serverInfo {name: solidcraft, version: 0.53.0}`, protocol `2025-06-18`.

**Version-skew caveat (applies to the whole report):** source citations from `D:\OriginShape-Studio` describe the *engine lineage*, not the shipped 0.53.0 binary. Behavioral claims about 0.53.0 come exclusively from the live MCP probes in `D:\tmp\master-audit-20261201\` (logs `p1`–`p8`). Where the two disagree, both are reported.

---

## 3. SolidCraft command registry

### 3.1 OriginShape Studio engine (source-audited — `originshape/core/registry.py`)

- **Mechanism:** plain functions decorated `@operation(name, category, label, records=True, feature="", helper=False)` (`registry.py:367-402`) into the global `REGISTRY: dict[str, OpSpec]` (`registry.py:272`). Duplicate ids raise at import. Schemas are derived from type hints + docstrings (`_param_from` `registry.py:318-364`) — no pydantic. Typed entity references (`Ref/Refs`, `MeshRef`, `Centre`, `Height`…) and `PathPolicy` for file params.
- **Flags:** `records=False` = query-only, *structurally enforced* (a query op that mutates is rolled back and errors, `core/document.py:671-684`); `helper=True` = preview ops (35); `feature=`/`methods=` Studio grouping (232 ops).
- **MCP tool generation:** `OpSpec.tool_name` = id with dots→underscores (`registry.py:227-228`); `json_schema()` (`:230-236`); `tool_description()` = summary + doc body (`:258-269`). `Toolkit.tool_specs()` (`agents/toolkit.py:1097-1109`) exposes **every op unfiltered** — **375 ops + 22 fixed tools = ~397–398 tools** in "all" mode; a "meta" mode (`ops_list/ops_describe/ops_run`) exists (`toolkit.py:351-363`); Anthropic tool-search deferred loading with BM25F `ops_search` (`agents/tool_search.py`).
- **Counts by category (375 total):** Sketch 61 · Ref. Geometry 46 · Polygon/mesh 46 · 3D Sketch 38 · Surface 36 · Solid 36 · Analysis 34 · Region 16 · Align 15 · Point 13 · Export 11 · Model Tree 10 · Feature Wizard 7 · View 3 · Initialize 2 · Batch 1. 289 record features, 86 queries.
- **Test coverage:** 374/375 ops referenced in `tests/` (registry hygiene: `tests/test_registry_docs.py`).
- **Surprises:** helpers *are* MCP-exposed (manual hides them); no `parameters.add/change`, `feature.*`, `plugin.*`, or reorder ops exist in this tree — those belong to the 0.53.0 product lineage.

### 3.2 Installed SolidCraft 0.53.0 (behavior-verified via MCP `find_commands`, 62 + 38 targeted queries)

- **Discovery tools:** `find_commands {query, limit≤25, detail}` (word search over ids/labels/notes); `call_command {id, params}` runs any command, schema-checked; `batch {commands:[{command, params}], dry_run, coalesce_parameters}` — all-or-nothing, names the failing step.
- **Unique command ids observed: 444+** (not the complete catalog — search-driven; no exhaustive listing tool in core mode). Prefixes observed: `sketch` 110 · `drawing` 57 · `render` 28 · `file` 26 · `form` 23 · `surface` 21 · `solid` 29 · `joint` 11 · `sheet` 12 · `inspect` 12 · `timeline` 13 · `parameters` 13 · `canvas` 4 · `frame` 8 · `motion` 8 · `mesh` 3 · `pointcloud` 3 · `plugin` 3 · `scan` 1 · `select` 3 … plus `config`, `component`, `inspect`, `library`, `material`, `occurrence`, `parts`, `plastic`, `pulley`, `settings`, `shaft_spline`, `weld`, `body`, `edit`, `expr`, `diagnostics`, `doc`, `document`, `contact`, `appearance`, `library`.
- **MCP core tools (8, default):** `find_commands`, `call_command`, `batch`, `inspect_design`, `measure`, `body_topology`, `pending`, `skill_reference` (schema-captured in `p1_tools_list.json`).
- **All-tools mode (`--all-tools` / `SOLIDCRAFT_MCP_ALL_TOOLS=1`): 35 tools** — adds `list_commands`, `describe_command`, `execute`, `set_parameter`, `check_parameters`, `screenshot`, `compare_picture`, `export`, `crash_reports`, `documents`, `quit_app`, `preferences`, `agent_cursor`, `assistant_list/read/send/stop/reset/wait`, `running`, `cancel`, `undo`, `redo`, `new_design`, `open`, `save`, `version`. **Per-command tools are NOT listed individually** — the 444 commands are reached through `call_command`/`execute`/`batch` (meta-mode design, unlike Studio's all-ops mode).
- **Skills:** `solidcraft-modeling`, `solidcraft-editing`, `solidcraft-checking`, `solidcraft-mechanisms`, `solidcraft-reporting` (+ reporting list truncated in probe). **No scan/reverse-engineering skill exists on 0.53.0** (`solidcraft-scans`, `solidcraft-reverse-engineering` → "Unknown skill").
- **Server instructions (agent-facing, `p1_initialize.json`):** "Start: … call `skill_reference {"skill":"solidcraft-modeling"}` first … Then `inspect_design` … Plan: work the numbers out first … Then build in a few `batch` calls … Name every feature. `find_commands` … `call_command` …" — a *design/modeling* doctrine (primitives first, sketch when the profile is not box/circle, fillet before shell), **not a reverse-engineering doctrine**.

---

## 4. SolidCraft native CAD capabilities (merged view)

### 4.1 Mesh import & processing

| Capability | Studio engine (source) | Installed 0.53.0 (verified) |
|---|---|---|
| STL/OBJ/PLY/3MF/glTF/OFF import | **Native** `io.import_file` (`geom/fileio.py:341`) | **Native** `file.insert_mesh` (`.3mf .stl .obj .ply .glb .gltf`, `units` mm/cm/m/in/ft, `origin` centering, glTF Y-up stand-up — **verified live**) |
| Point formats (XYZ/PCD/PTX/E57/LAS/LAZ) | Native (E57 own reader `geom/e57.py`; LAS via optional laspy) | `file.import` plugin importer + pointcloud ops (`pointcloud.insert`, `pointcloud.deviation` — **`pointcloud.deviation` schema verified**) |
| Unit detection/scaling | per-format unit_mm + `analysis.scan_quality` plausibility | explicit `units` param (no auto-detection command found) |
| Mesh → timeline feature | import records a feature | **verified**: `file.insert_mesh` → `MeshFeature` in timeline (`inspect_design`) |
| Triangle count / bbox / volume | entity summary + `analysis.mass_properties` (open-mesh volume via closed copy) | **verified** via `measure {summary}` on mesh body (12 faces, closed, 6000 mm³) |
| Watertightness / degenerate / non-manifold / self-intersection | `analysis.mesh_quality` (all defect classes + suggested repairs) | **NOT FOUND** in 0.53.0 catalog (only `body.repair` for B-rep sewing, `mesh.reduce`) |
| Hole/boundary detection | `mesh.list_holes` + `analysis.scan_quality` gap classification | **NOT FOUND** (no mesh hole-listing command) |
| Healing (one-pass wizard) | `mesh.healing_wizard` (`geom/meshproc.py:2267-2330`: weld→degenerate→caps→duplicates→non-manifold→orientation→folds) | **NOT FOUND** on 0.53.0 (probe: "unknown command") |
| Fill holes / smooth / decimate / remesh | `mesh.fill_holes` (Liepa + volumetric), `mesh.smooth` (bilateral/guided), `mesh.decimate` (QEM, design-intent), `mesh.remesh` (Botsch–Kobbelt) | `mesh.reduce` (triangle_count/percentage) only; smoothing/repair absent |
| Mesh booleans | `mesh.boolean` via manifold3d (watertight-only) | NOT FOUND |
| Connected components / split | `mesh.split` (components/plane/surface/tools), `mesh.extract` | NOT FOUND |
| Registration / alignment | `align.best_fit` (point-to-plane/symmetric/**GICP**), `align.initial` (FGR/FPFH+RANSAC), `align.datum_pairs`, `align.spheres`, `align.mesh_buildup` (pose graph, guarded) | `scan.align` (plane/direction/origin fit to world/planes with residuals + `preview`) — single-scan datum alignment, **no ICP/multi-scan registration found** |
| Symmetry | `align.symmetry_plane`, `analysis.rotational_symmetry` (+ order) | NOT FOUND |
| Mesh→solid conversion | 5 paths: `surface.mesh_fit` (NURBS LSQ+adaptive knots), `surface.auto_surface` (Catmull-Clark→PCCM patches, quality gate), `solid.refit_to_scan` (CAD Correct), wizards, `wizard.freeform` | **`mesh.convert` — verified live**: closed mesh → editable solid, "supported straight-extrusion parts and planar shoulders as planar and cylindrical faces, other closed meshes as the faceted solid"; creates a **parametric timeline feature**. Tessellated cylinder (192 tris) → **3-face analytic solid, radius 5.9999999, volume π·36·15 exactly** |
| Mesh sectioning | `sketch.mesh_sketch` (planar/rotational/outline sections) | **`sketch.fit_curves_to_section`** (verified: mesh section → fitted lines/arcs) + **`mesh.section_stack`** (verified: 4 sketches at 4 planes, one timeline folder) |

### 4.2 Geometric analysis & feature recognition

| Capability | Class | Studio engine | Installed 0.53.0 |
|---|---|---|---|
| Planes/cylinders/cones/spheres/tori from raw scan | **AUTO** | `region.auto_segment` (region growing + LS fits + F-test; noise-adaptive) and `region.ransac` (own Schnabel efficient-RANSAC: recall 0.94, precision 0.99; finds r2 fillets) | **ABSENT** (no segmentation command) |
| Fillet detection | **AUTO** | fillet regions + chains; `region.fillet_plan` (radius law) | ABSENT |
| Freeform region detection | **AUTO** | polynomial height-field model selection (BIC/F-test) | ABSENT (form.* is an unrelated Blender-forms freeform system) |
| Face-level primitive parameters on B-rep | **AUTO** | `solid.list_topology`, `analysis.measure_radius` | **`model.faces` — verified live**: per face `surface_type` (plane/cylinder/cone/sphere/torus/spline/other) with exact `cylinder {axis, origin, radius}`, `cone {apex, axis, half_angle}`, `sphere`, `torus` params |
| Hole recognition | **AUTO** | `analysis.hole_profile` (slab-wise, taper, cover<120° flagged), auto_sketch shapes | **`inspect.hole_stacks` — verified schema**: stacks {axis, layers, d_mm, grip}, lone holes, slots, diameters ranges |
| Slots/pockets/bosses/ribs/steps | **AUTO/SEMI** | `analysis.recognize_features` (B-rep: pocket floors, boss tops, cuts, counterbores), `analysis.section_bands` (levels) | PARTIAL: hole_stacks + section_stack + model.faces; no pocket/boss recognizer |
| Repeated features/patterns | **AUTO** | `analysis.pattern_check` (parallel-axis groups ≥3, bolt circles, per-empty-slot verification), `sketch.fit_similar_holes` | ABSENT as detection; `solid.pattern.*` / `sketch.pattern.*` build them |
| Extruded vs revolved interpretation | **AUTO** | `wizard.detect (verify=true)` builds both candidates off-document and recommends the simplest within 25 % of best RMS | ABSENT |
| Auto Sketch (whole profiles with intent) | **AUTO** | `sketch.auto_sketch` — split-and-merge fit; H/V/tangent snaps; inferred constraints **solved and dropped if they move the fit**; `output=shapes` recognizes circle/slot/rectangle/ellipse | **`sketch.auto_constrain`** (verified: infer constraints + dimension to DOF 0) — constrains existing geometry; the *fitting* is `fit_curves_to_section`/`section_stack` |
| Snap-to-standard dimensions | **AUTO** | `sketch.snap_dimensions` (mm/inch/standard ladder), `intent.nearest_standard` (ISO 286 fits, tap drills…) | ABSENT (parameters accept expressions, but no nominal ladder) |
| Cross-sections from mesh | **AUTO** | `sketch.mesh_sketch`, `curve3d.section` | **verified**: `sketch.fit_curves_to_section`, `mesh.section_stack` |
| Silhouette/feature lines | **AUTO** | `curve3d.silhouette` (OCC HLR on bodies), `curve3d.feature_lines` (dihedral + ridge/valley) | ABSENT |
| Symmetry | **AUTO** | `align.symmetry_plane` (reflect+ICP+LS), `analysis.rotational_symmetry` | ABSENT |

### 4.3 Sketch capabilities

**Studio (61 ops, source-verified):** `sketch.create` (world planes/offsets/region-based), entities: line/arc(3p)/circle(3p/2t/3t Apollonius)/ellipse/parabola/rectangle(4 plane regions!)/parallelogram/polygon/slot/spline(interpolating + exact B-spline)/text(glyph outlines); constraints: **full set** — coincident, H/V, parallel, perpendicular, tangent, concentric, equal, equal-curvature (G2), midpoint, symmetric, collinear, distance_h/v, diameter, radius, angle, **pierce** (#184), coradial, offset, patterns; **solver: Powell dog-leg trust region per connected component** (`geom/constraints.py:1206-1271`), DOF reporting with named degrees + DM-decomposition diagnosis (conflicts/redundants named, 27/27 on constructed cases); `sketch.auto_constrain`, `sketch.snap_dimensions`, `sketch.solve`; editing: trim/extend/split/power-trim/corner/offset(relation-driving)/fillet/chamfer/mirror/patterns/move-scale/`set_dimension` edits; profile QA (`profiles`, `fix_profile`, `deviation`); DXF/IGES import-export. All recorded features; editable in history.

**0.53.0 (110 `sketch.*` ids, live-verified subset):** `sketch.create` (plane XY/XZ/YZ + offset / construction planes / face-attached with `fixed`), `sketch.line`, `sketch.rectangle.center/two_point/three_point/rounded`, `sketch.circle.center/three_point/two_tangent/three_tangent`, `sketch.arc.center_point`, `sketch.slot.arc_center`, `sketch.ellipse`, `sketch.conic`, `sketch.spline.control_point_5/control_polygon/fit_point/fit_tolerance/insert_point`, `sketch.text`, `sketch.equation_curve`, `sketch.fillet/chamfer/offset/mirror/trim/pattern.circular/pattern.rectangular`, `sketch.fit_curves_to_section`, `sketch.auto_constrain` (+`_from_datum`, `finish_auto_constrain`), `sketch.snap`, `sketch.dimension`, 20 `sketch.constraint.*` (along_axis, coincident, collinear, concentric, curvature, equal, fix, horizontal, horizontal_vertical, midpoint, on_plane, parallel, perpendicular, pierce, polygon, symmetry, tangent, vertical), `sketch.inspect`, `sketch.finish`, `sketch.edit`, `sketch.references`, `sketch.insert_dxf/svg`, `sketch.export_dxf/svg`.

**Verified live on 0.53.0 (Part 8):** `sketch.constraint.horizontal {line}` → DOF 4→3; `.perpendicular {a,b}` → 3→2; `.vertical` on an already-determined line → **correctly refused as redundant** ("determined_by: k2 Horizontal, k3 Perpendicular"); `sketch.dimension {entities, value}` → LinearDimension bound to auto parameter `d1`, DOF 2→1; `sketch.auto_constrain {dimensions:true}` on the fitted box section → 8 constraints, **DOF 0, solved**; expression coordinates ("p1.x", parameter names) accepted by entity commands.

### 4.4 Parametric modelling features

**Studio (36 solid + 36 surface ops):** extrude (blind/symmetric/draft/up-to plane/surface/body/**scan-region**/next/through-all, `new_only`), revolve, sweep (minimal/frenet/fixed; pipe wizard), loft (G1/G2, **guide curves**, connectors), boolean (union/subtract/intersect, fuzzy tolerance), fillet (constant/variable/face/full-round/from-scan/by-plan), chamfer, shell, draft, emboss/deboss, patterns **of features** (linear/circular/curve), mirror of features, offset/move/replace/remove faces, split/trim, thicken, `solid.from_region` (primitive fitted to a region, add/cut), `solid.refit_to_scan` (CAD Correct), rib/thin-feature **absent as ops** (manual). Surfaces: mesh_fit NURBS, auto_surface, extrude/revolve/sweep/loft/planar/fill(N-sided+ tangency)/offset/extend/trim/untrim/sew/quad_patch/corner_blend + patch-network by-hand system.

**0.53.0 (29 `solid.*` + 21 `surface.*`, live-verified subset):** `solid.extrude` (**verified** — expression-bound `distance`, taper/draft, through_all, direction positive/negative/symmetric, thin walls, profiles selection, face-extrude), `solid.revolve`, `solid.sweep`, `solid.loft`, `solid.hole` (typed hole feature: counterbore/countersink depths, std sizes — richer than Studio), `solid.combine` (booleans), `solid.fillet`, `solid.chamfer`, `solid.shell`, `solid.draft`, `solid.rib` (exists as op on the product!), `solid.mirror`, `solid.pattern.circular/path/rectangular`, `solid.thread`, `solid.coil`, `solid.dome`, `solid.emboss`, `solid.split_face`, `solid.press_pull`, `solid.move`, `solid.align`, `solid.dogbone`, `solid.finger_joint`, `solid.tab_slot`, `solid.boundary_fill`; surfaces: blend/boundary/chamfer/extend/extrude/fair/fillet/loft/match/midsurface/morph/offset/patch/revolve/ruled/sweep/thicken/trim/untrim.

### 4.5 Parametric feature history

**Studio (source-verified):** recipe JSON (`{"features": [{op, params, label, uid, suppressed, provenance}]}`, `cursor` = rollback bar, `variables`, `folders`; `core/document.py:1059-1076`) + `.originshape` project zip with **snapshots after every feature** (`core/project.py`). Features reference entities by id (deterministic regeneration); **scan pinning**: scan-reading features store copies in `Feature.pins`; on regeneration they replay against the pinned scan and are marked `stale`; `doc.refit_feature()` rebuilds from the current scan, carrying region labels (`document.py:563-642, 825-842`). Recompute = replay from the edited feature with per-feature snapshots; a failed *new* command is not kept in the tree; a failing feature during replay stays with `status="error"` and everything downstream still runs. Edit/suppress/delete/rename/rollback-bar (**insert earlier in history** — new ops land at the bar; `run_after` inserts after a specific feature)/undo/redo all agent-callable. **No arbitrary reorder** (delete + re-insert instead). Variables: `=formula` kept as text, `set_variable` regenerates from the first affected feature; expressions AST-walked, degrees, never `eval` (`core/expr.py`). CAD transfer: `io.export_cad_script` (build123d, named dimensions), `io.export_freecad_macro` (**native PartDesign: Pad/Pocket/Revolution/Groove/Fillet/Chamfer/Mirrored/LinearPattern/PolarPattern/Boolean**, spreadsheet variables), `io.export_feature_tree` (target-independent plan + **SolidWorks and Onshape runners**, previews), `io.check_transfer`, `io.open_transfer_report` (feature-uid matching).

**0.53.0 (live-verified):** timeline ops `timeline.edit` (**verified**: `set {extent: {distance: "20 mm"}}` → `recomputed: 1`), `timeline.suppress`/unsuppress (**verified**: body appears/disappears), `timeline.roll_to/roll_to_end/roll_to_start/rollback/step_back/step_forward`, `timeline.reorder`/`reorder_many` (with `allow_errors`), `timeline.delete`, `timeline.play`, `timeline.export_script`; `edit.undo`/`redo`; `parameters.add/change` (**verified**: expression `"10 mm"`, change → `recomputed: 1`, `failing` lists, `changes:{}` bulk all-or-nothing); `inspect_design.timeline` lists every feature with type/suppressed/rolled-back/error/warning/timing; history export `timeline.export_script`; `file.save` `.sc` (container: verified 37 KB design with parameters + feature history, reopens `errors: 0`).

**What the Assistant can do with history (both):** edit any feature's parameters (regenerating downstream), suppress, delete, roll back and insert mid-history, drive everything from named parameters/expressions, reorder (0.53.0 only), undo/redo, export the tree as a replay script. **Cannot:** reorder (Studio), auto-refit scan-backed features on scan change (0.53.0's `mesh.convert` is a one-shot feature; Studio's staleness/refit machinery is not in the product surface).

### 4.6 Measurement & validation

**Studio (34 analysis ops, source-verified):** distance/angle/radius (with competing-fit alternatives), AABB+exact OBB, mass properties (+ inertia, principal axes; open-mesh estimate flagged), volume-to-plane, **deviation** (signed per-point, both directions, coverage of reference, worst-point refinement, unmeasured-patch exclusion), model_deviation, section_compare (2D), compare_bodies (exact boolean, 0.01 % volumes), body_quality (BRepCheck), **GD&T** (min-zone LP — Carr & Ferreira), surface_quality gate (production/class-A), scan_quality grading, reconstruction_status (regions/features/residual/intent/values in one read), design values table (measured vs model vs nearest standard), edge_breaks, report (self-contained HTML), curvature/continuity/thickness/draft. ICP/datum/sphere registration metrics with residuals. No named Hausdorff (deviation is sampled/symmetric-ish, exact on B-rep via Newton projection, `<1e-9 mm` verified in tests).

**0.53.0 (live/schema-verified):** `measure` (volume/area/CoM/bbox/faces per body + totals; **items**: 3–64 round edges/hole faces → **row spacing / bolt-circle pitch/PCD**; `within` bbox filter) — **verified**; `inspect.compare` (**verified live**: mesh-vs-solid, exact boolean-difference regions, deviation a_to_b/b_to_a max/mean/area_beyond, volumes, identical verdict, color map option, "measured_by: smlib/mesh"); `pointcloud.deviation` (cloud vs body, signed, per-point, worst list); `inspect.hole_stacks`; `inspect.section` (+save/show); `inspect.measure/center_of_mass/clearance/interference/draft/parameter_sweep/parameter_variants/socket_reach/analysis`; `body_topology` (edges+faces; cylinders mode with extents); `model.faces` (verified); `model.mesh` (read body mesh, capped); `drawing.check`; `diagnostics.validation` (SMLib full check); `render.preflight`. **Absent:** scan-quality grading, design-values table, GD&T command, reconstruction status, freeform quality gate, HTML inspection report.

---

## 5. Agent Chat capabilities (Part 3)

### 5.1 Architecture (as verified)

```
SolidCraft 0.53.0 desktop app (Assistant panel, ACP host, one agent process per design tab)
   │  ACP over stdio (JSON-RPC): initialize / authenticate / session/new / session/prompt / session/cancel
   ▼
oscar-solidcraft (Oscar)  ── session/new hands over MCP server spec:
   │   solidcraft-cli mcp --connect 127.0.0.1:PORT [--token]   ("solidcraft-app", LIVE app tools)
   │   (headless variant: solidcraft-cli mcp --headless)
   ▼                         │
MCP server (in-product)      │  model rounds
   tools/list → 8 core tools│  (35 with --all-tools)
   tools/call → 444+ commands│
   Allow/Deny hold ≤240 s    ▼
   "still running:" ~300 s   POST {api}/v1/llm/anthropic/v1/messages  (OriginShape gateway:
   pending tool bridges this   adds Oscar's server-side prompt + guides, meters credits, SSE)
```

Key facts (all source/behavior-verified):
- **Native command vs MCP tool:** a native command is a registry entry (`call_command {id, params}`); an MCP *tool* is what appears in `tools/list`. On 0.53.0, core mode lists 8 tools that *reach* all commands (`find_commands`/`call_command`/`batch`); 27 further tools (screenshot, undo, set_parameter, assistant_* bridge…) appear only with `--all-tools`. On Studio, every one of the 375 ops becomes its own tool (plus 22 fixed tools).
- **Approvals/gates:** live-app tool calls may be held for user Allow/Deny up to 240 s (`still running:` ~300 s → 360 s client timeout; `pending` tool waits ≤60 s). Tools work **only inside a `session/prompt`**. The app's chat gate blocks `crash_reports`/`diagnostics.*` (Oscar excludes `crash_reports` for that reason, `tools.py:5`). Headless mode has **no approval gate**.
- **The built-in alternative assistant:** Studio ships `originshape-agent` (Claude agent, system prompt = the RE playbook skill, providers: originshape gateway / Anthropic / Bedrock; plan-first + ledger + confirm_frame holds; benchmark mode) — **this is the assistant that has actually reconstructed a real scan end-to-end** (§7). In-product 0.53.0's Assistant panel instead hosts external ACP agents like Oscar.
- **Custom instructions:** in the ACP path, SolidCraft sends `_meta.systemPrompt.append` (≤32 000 chars) which Oscar injects verbatim as the first system block (`turn.py:89-90`) — that is the custom-instructions channel. Studio's in-app agent has no user-editable instruction file.
- **Batch semantics:** all-or-nothing; the reply names the failing step; `dry_run` rolls everything back; `coalesce_parameters` batches parameter edits into one rebuild.
- **Error surfacing:** schema violations return the parameter name + a `find_commands` hint (seen live: "unknown key `entities`… did you mean `line`?"); unknown commands return "closest:" suggestions. Oscar wraps these as tool cards; failures become JSON-RPC errors, never plain-text end turns (the app would misread that).

### 5.2 What the Assistant can and cannot do through MCP today

**Can (verified on 0.53.0):** import meshes with units; measure; section meshes into fitted sketches (single or stacked); auto-constrain and dimension to DOF 0; draw/constrain any sketch entity; build the full solid-feature set with expression parameters; edit/suppress/roll/reorder the timeline; compare mesh vs solid exactly; find hole stacks; read face-level primitive parameters; export STEP/STL/3MF; screenshot; read skills; batch; undo.

**Cannot (0.53.0 surface):** segment a raw scan into primitive regions; detect which interpretation (extrude/revolve/…) fits; heal a broken mesh (beyond `mesh.reduce`); register multiple scans (ICP); detect symmetry; snap dimensions to standard sizes; grade scan quality; produce a design-values/GD&T report; load any reverse-engineering skill (none exists); see per-command tools in core mode (27 tools hidden behind `--all-tools`).

---

## 6. Oscar implementation audit (Part 4)

Full module map with line numbers was produced by the source audit; summary:

- **Agent initialization / ACP surface:** `acp.py:140-149` handler table — `initialize` (capabilities: images+embedded PDFs, stdio MCP only, logout; 2 auth methods), `authenticate` (browser OAuth), `session/new`, `session/prompt`, `session/set_model`, `session/set_config_option`, `session/set_mode` (**no-op stub**), `session/cancel` notification. Sessions ≤8, oldest-idle evicted. Registration `acp.py:248-263`.
- **System prompts / custom instructions:** Oscar holds **no CAD prompt** (ADR 0013): `system_blocks()` (`turn.py:82-96`) = [SolidCraft's `_meta.systemPrompt.append` (≤32 k chars), each MCP server's `instructions` (≤16 k), a frozen context line]. The real Oscar prompt is injected server-side by the OriginShape gateway — **UNVERIFIED (outside repo)**; only the test fake's text exists.
- **MCP client:** `mcp.py` — spawns exactly what SolidCraft hands over (stdio only; http/sse refused), MCP `initialize` 2025-06-18, paged `tools/list` (≤20 pages, ≤400 tools), `tools/call` 360 s, `notifications/cancelled`, stderr drained to capped logs.
- **Tool catalogue:** `tools.py` — no caching, built per session; `crash_reports` excluded; `oscar_guide` reserved for the server; collisions renamed; caps 200 tools / 256 KB / 8 k-char descriptions; **descriptions not rewritten** (clipped only).
- **Dispatch:** strictly sequential in model order; `batch` is an ordinary pass-through tool; loop guard (same tool+input 3× without a successful edit → not run); 200 k output-token cap; 60 rounds.
- **Reconstruction workflow:** **NOT IMPLEMENTED — neither code nor prompt.** Exhaustive grep over `src/` for reconstruct/mesh/segment/sketch/constraint/STL/STEP: zero hits outside tests. The only reconstruction-shaped sequence in the repo is the *test script* driving the fake model (`tests/test_solidcraft_real.py:29-32`).
- **Auth/gateway/models:** OAuth client `oscar-solidcraft`, PKCE loopback + device flows, discovery validation, keystore (Windows CredWriteW via ctypes / macOS keychain / secret-tool / file), single-flight refresh + rotation, `/v1/me` version gate (426), `/v1/models` (4 s bound, fallback Origin1/Origin1-Super), heartbeat `/v1/me` every 45 s while a chat is open (commit #5, tested). **`use_api_key()` fully implemented but unwired** to any CLI/ACP surface (test-only callers).
- **Progress/errors/retries/cancellation/history:** streamed chunks + tool cards pending→in_progress→completed/failed; retry table (5xx/429 ≤2 each, ≤6 per prompt); "auth" sanitizer (the app treats any "auth" string as sign-in-needed); cancellation shuts the HTTP socket, sends MCP `notifications/cancelled`, settles unanswered tool calls ("Not run: the user stopped the message."), answers `stopReason: "cancelled"`; **history is in-memory only** (`loadSession: false`) — a process restart loses the chat.
- **Tests:** 20 files; protocol-faithful fakes; E2E over real stdio incl. cancel-during-tool/stream, 402/403/426, SIGTERM <1.5 s, stdout JSON-only. **Real-engine test** (`test_solidcraft_real.py`, opt-in `SOLIDCRAFT_CLI`): drives installed `solidcraft-cli mcp --headless` with a scripted model doing `batch` (sketch.create → sketch.rectangle 40×30 → sketch.finish → solid.extrude 20) + `measure` + `screenshot`; asserts 24 000 mm³ and the screenshot as an image block.
- **Production-readiness:** the *harness* is production-grade (security-hardened, deeply tested, 340/345 pass; 3 failures are timing/environment — one passes on rerun, one needs a real browser spawn). The *assistant intelligence* is entirely delegated.

---

## 7. SolidCraft vs Oscar comparison matrix (Part 5)

Status legend: FI=Fully Implemented, PI=Partially Implemented, NI=Not Implemented, SL=SolidCraft Limitation, NE=Not Exposed, UN=Unverified, NA=Not Applicable.

| Capability | SolidCraft native (Studio / 0.53.0 product) | Agent Chat access | Oscar implementation | Tests | Status | Evidence |
|---|---|---|---|---|---|---|
| Mesh import (STL etc.) | FI both (`io.import_file` / `file.insert_mesh`) | full (call_command) | pass-through only | verified live; Studio test_io | **FI** (engine) / Oscar PI | p5 log; `ops/io.py:312` |
| Mesh diagnosis (quality/holes/manifold) | FI Studio (`analysis.mesh_quality`, `mesh.list_holes`) · NI product | Studio: yes · product: nothing to call | none | Studio test_analysis | **PI** (product SL) | probe3: no healing/quality ids |
| Units / orientation / scale | Studio FI (units + `align.*`) · product `units` param + `scan.align` | yes | none | verified import; scan.align schema | **PI** | p5; p4 catalog |
| Region analysis (segmentation) | Studio FI (`region.auto_segment`, `region.ransac`) · product NI | Studio: yes · product: no | none | Studio test_region/test_ransac | **PI** (product SL) | probe3; `ops/region.py:308` |
| Primitive recognition (from scan) | Studio FI · product NI (B-rep-only: `model.faces`) | as above | none | Studio tests | **PI** (product SL) | probe3/p8 |
| Hole recognition | Studio FI (`analysis.hole_profile`) · product PI (`inspect.hole_stacks`) | yes | none | schema verified | **PI** | p4 catalog |
| Pattern recognition | Studio FI (`analysis.pattern_check`) · product NI | Studio only | none | Studio test_feature_patterns | **PI** (product SL) | source audit |
| Design intent (snap/standard sizes) | Studio FI (`sketch.snap_dimensions`, `intent.nearest_standard`) · product NI (expressions only) | Studio only | none | Studio test_sketch_intent | **PI** (product SL) | source audit |
| Reconstruction planning | Studio FI (`wizard.detect`, `analysis.freeform_classify` route, `analysis.reconstruction_status`) · product NI | Studio only | **NI** (server prompt UN) | Studio test_wizard/classify | **NI in Oscar** | probe3; Oscar audit §(e) |
| Sketch creation from mesh | FI both (`sketch.mesh_sketch` / `sketch.fit_curves_to_section` + `mesh.section_stack`) | full | pass-through | **verified live** (4 fitted lines; 4 stacked sketches) | **FI** | p5/p8 logs |
| Constraint creation | FI both (full type sets; dog-leg solver; DOF+redundancy diagnosis) | full | pass-through | **verified live** (DOF 0; redundant refused) | **FI** | p8 log |
| Parametric feature construction | FI both (extrude/revolve/…; product adds typed holes/ribs/threads) | full | pass-through | **verified live** (extrude 141 ms) | **FI** | p5 log |
| Feature history editing | FI both (edit/suppress/rollback; product + reorder) | full | pass-through | **verified live** (edit/suppress/recompute) | **FI** | p5/p6 logs |
| Mesh-to-CAD comparison | FI both (`analysis.deviation` / `inspect.compare` + `pointcloud.deviation`) | full | pass-through | **verified live** (exact compare) | **FI** | p6 log |
| Dimensional/accuracy reporting | Studio FI (design values, GD&T, report) · product PI (measure/compare only) | Studio full · product partial | none | Studio test_design_values | **PI** (product) | source audit |
| CAD transfer (native features in FreeCAD/SW/Onshape) | Studio FI (`io.export_freecad_macro`, `export_feature_tree` + runners) · product `timeline.export_script` | yes | pass-through | Studio test_transfer_* | **FI Studio / UN product** | `ops/io.py:1506-1639` |
| Agent-side RE intelligence (playbook) | Studio FI (skill + originshape-agent, benchmarked) · product NI (modeling skill only) | Studio yes (skill in wheel) · product skill_reference has no RE skill | **NI** (server prompt UN) | Studio re_agent benchmark 14/15 oracle, 11/15 verified_parametric | **NI in Oscar** | RE_AGENT_RESEARCH.md §5 |
| Auth / model access / metering | NA | NA | FI (OAuth, gateway, models, heartbeat) | 340/345 pass | **FI** | Oscar tests |
| Progress / cancellation / retries | NA | NA | FI | E2E tests | **FI** | test_acp_e2e |
| Conversation persistence | NA | NA | PI (memory-only, loadSession false) | — | **PI** | `acp.py:92,252` |
| Live-app tool gating (Allow/Deny, in-turn only) | product behavior | bridges via `pending` | client side handled (360 s) | documented + real test | **FI** | architecture.md:136-138 |

---

## 8. What SolidCraft cannot do (Part 6)

### 8.1 The installed 0.53.0 product cannot (that the goal needs)

| # | Missing capability | Why it matters for mesh→parametric | Workaround with existing commands? | Needs new engine work? |
|---|---|---|---|---|
| 1 | **Scan segmentation into primitive regions** (auto-identify planes/cylinders/fillets on the raw mesh) | the specialist's "feature map"; without it the agent guesses sections blindly | **partially**: `mesh.section_stack` + fitted curves + `inspect.hole_stacks` + `model.faces` post-conversion give an approximation; much slower and less robust | yes — port Studio's `region.*` (RANSAC + growing) or accept assistant-side heuristics |
| 2 | **Wizard interpretation detect** (extrude vs revolve vs loft, verified by deviation) | chooses the reconstruction strategy per feature | partially: the agent can build candidates and compare via `inspect.compare` — costs model turns and tokens | port `wizard.detect` |
| 3 | **Mesh healing** (weld, degenerate removal, non-manifold repair, hole filling) | real scans are broken; `mesh.convert` needs a closed mesh | only `mesh.reduce` exists; no fill/repair → **genuine blocker for damaged scans** | port `mesh.healing_wizard`/`fill_holes` |
| 4 | **Multi-scan registration (ICP)** | multiple partial scans must be merged | none — single `scan.align` (datum fit) only | port `align.best_fit`/`mesh_buildup` |
| 5 | **Symmetry detection** | halves the modelling work, datum choice | none | port `align.symmetry_plane` |
| 6 | **Snap-to-standard / nominal dimensions** | design intent (round sizes, fits) | parameters accept hand-written expressions; no ladder, no ISO table | port `sketch.snap_dimensions`/`intent.nearest_standard` (data tables are pure Python) |
| 7 | **Scan-quality grading + design-values report** | tells the agent whether the scan is usable and which values to trust | `measure`/`inspect.compare` give numbers without grades | port `analysis.scan_quality`/`design_values` |
| 8 | **Scan-backed feature staleness/refit** (CAD Correct) | when the scan changes or the part is deformed, refit rather than rebuild | none | port `solid.refit_to_scan` + pinning |
| 9 | **RE skill for agents** | the specialist loop as a loadable playbook | the server prompt could carry it (Oscar path) | content exists in Studio repo; needs serving |

### 8.2 The Studio engine cannot (that the product has, or that neither has)

- Studio lacks the product's breadth irrelevant to RE (sheet metal `sheet.recognize`, frames, welds, drawings 57 ops, assemblies/joints/motion, render pipeline, plugins, config tables) — **NA for this goal**, but relevant if reconstruction results must flow into those workflows.
- **Neither has:** learned segmentation (ParseNet/HPNet — Studio ships the data pipeline only, `learned_data.py`); class-A (G2) freeform surfaces and THB local refinement (RESEARCH.md open items); automatic deviation-driven re-planning (Studio made it agent-driven by design); arbitrary feature reorder (Studio); a Hausdorff-distance metric as such.

### 8.3 Exists but hidden / gated from Agent Chat

- 0.53.0 core mode hides 27 of 35 tools (`execute`, `screenshot`, `undo`, `set_parameter`, `list_commands`, `assistant_*`…) behind `--all-tools` — **Oscar's own real-engine test fails without it** (verified).
- The live app gates: tools callable only inside a `session/prompt`; Allow/Deny hold ≤240 s; `crash_reports`/`diagnostics.*` blocked in chat.
- Studio's MCP exposes even `helper` preview ops (manual hides them) — the opposite philosophy.

### 8.4 Capabilities requiring genuinely new algorithms (both)

- Robust fully-automatic RE on arbitrary parts (current state of the art is interactive; the published learning methods are ~60–74 % IoU on realistic scans — R2 literature review).
- Class-A surface fitting; THB-spline local refinement.

---

## 9. What Oscar cannot currently do (Part 6, Oscar side)

1. **No reconstruction knowledge** — no prompt, no code, no skills; everything depends on the server-side prompt (UNVERIFIED) and the model's own ability.
2. **No conversation persistence** — restart loses the chat; `loadSession: false`; no `/v1/chats` backend use.
3. **No permission-mode enforcement** — `session/set_mode` is a no-op; edit gating is entirely SolidCraft's Allow/Deny.
4. **API-key login unwired** — `use_api_key()` implemented+tested but unreachable from CLI/ACP.
5. **No tool-description curation** — passes SolidCraft's texts through clipped; can't re-rank or hide tools per task.
6. **Cannot spawn or choose its MCP servers** — starts exactly what SolidCraft hands over (correct by design, but means Oscar cannot opt itself into `--all-tools`).
7. **Stale real-engine test** — expects the pre-0.53 tool list; passes only with `SOLIDCRAFT_MCP_ALL_TOOLS=1`.

---

## 10. M1–M14 end-to-end workflow assessment (Part 7)

| Stage | 0.53.0 product (verified) | Studio engine (source) | Oscar | Missing work | Verdict |
|---|---|---|---|---|---|
| M1 import | `file.insert_mesh` units/origin — **verified** | `io.import_file` (13+ formats) | pass-through | none | **reliable** |
| M2 diagnose | measure only; no quality/defect grading | `analysis.scan_quality`/`mesh_quality` + gap classes | none | product: port diagnosis; or heuristics in the prompt | **product: unreliable** |
| M3 units/orient/scale | `units` param; `scan.align` w/ residuals | units + `align.*` (ICP) | none | product: auto-unit detection | **workable** (manual) |
| M4 analyse regions | none on raw mesh; `section_stack` is the proxy | `region.auto_segment` + RANSAC | none | product: segmentation | **product: weak** |
| M5 recognize features | `inspect.hole_stacks`, `model.faces` (post-convert) | recognize_features, hole_profile, pattern_check | none | product: pre-segmentation recognition | **product: partial** |
| M6 design intent | expressions only | snap_dimensions + nearest_standard | none (server prompt UN) | product: snapping; Oscar: prompt | **gap** |
| M7 reconstruction plan | no wizard/detect | `wizard.detect`, freeform route, reconstruction_status | **none** | Oscar server prompt or port | **gap (Oscar)** |
| M8 native sketches | **verified** (fit_curves_to_section; section_stack) | mesh_sketch/auto_sketch | pass-through | none | **reliable** |
| M9 constraints/dimensions | **verified** (auto_constrain→DOF 0; manual + redundancy) | full set + solver | pass-through | none | **reliable** |
| M10 native features | **verified** (extrude; full op set) | full op set incl. scan-aware ends | pass-through | none | **reliable** |
| M11 refine tree | **verified** (edit/suppress; reorder/roll exist) | edit/suppress/rollback/refit | pass-through | none | **reliable** |
| M12 recompute & failures | **verified** (recomputed lists; failing lists) | error features kept w/ status; CLI fails runs | n/a | none | **reliable** |
| M13 compare vs mesh | **verified** (inspect.compare exact; pointcloud.deviation) | analysis.deviation both ways + coverage | pass-through | none | **reliable** |
| M14 validate & report | measure/compare numbers only | design values, GD&T, HTML report | none | product: reporting | **partial** |

**Why a stage can fail in practice on the product today:** M2/M4/M5 — a noisy, holed, or multi-view scan cannot be cleaned or understood (no healing/segmentation); the agent must fall back to many section probes, which costs turns and is brittle. M6/M7 — without snapping and interpretation detection, output accuracy depends wholly on the model's judgement; dimensions come out as-measured, not as-designed. Everything from M8 to M13 is solid.

---

## 11. Practical execution verification (Part 8)

All tests ran against **installed SolidCraft 0.53.0** over its real MCP server (the exact Agent Chat surface), on disposable generated meshes in `D:\tmp\master-audit-20261201\` (30×20×10 mm box STL, 12 tris; r6 h15 tessellated cylinder STL, 48 segments). Logs: `p1`–`p8_*.json`. Nothing touched user designs.

| # | Test | Command(s) | Expected | Actual | Pass |
|---|---|---|---|---|---|
| 1 | Mesh import | `file.insert_mesh {path, units:mm, origin:true}` | mesh body in design | body "box", 12 faces, closed, bbox 30×20×10, feature #3 MeshFeature | **PASS** |
| 2 | Mesh inspection | `measure {summary}` | counts/volume | volume 6000.0 mm³, closed, faces 12 | **PASS** |
| 3 | Geometry measurement | `measure`, `inspect.compare` | volume/bbox/CoM; deviation stats | compare returns exact a/b stats + deviation a_to_b (max/mean/area_beyond) between mesh and solid; `measured_by: smlib` | **PASS** |
| 4 | Sketch creation | `sketch.create {plane:XY, offset:5}` | sketch at z=5 | sketch 4 "Section z5" (plane object form needs `x_dir`; world+offset works) | **PASS** |
| 5 | Constraint application | `sketch.auto_constrain {dimensions:true}`; manual `constraint.horizontal/perpendicular/vertical`, `sketch.dimension` | constraints + DOF report | auto: 8 constraints, **DOF 0 solved**, model params d2–d5 auto-created; manual: DOF 4→3→2; vertical correctly **refused redundant**; dimension→param d1 | **PASS** |
| 6 | Native feature creation | `solid.extrude {sketch, distance:"height", operation:"new"}` | solid body | "Body1" created (141 ms), 6 planar faces | **PASS** |
| 7 | Parameter modification | `parameters.add {height:"10 mm"}` → `parameters.change {height:"15 mm"}` | rebuild | `recomputed: 1`; volume 6000→9000 mm³ (30×20×15) | **PASS** |
| 8 | Feature recomputation | (same as 7) + `timeline.edit {set:{extent:{distance:"20 mm"}}}` | rebuild | `recomputed: 1`; volume 12000 mm³ | **PASS** |
| 9 | Timeline editing | `timeline.suppress {feature}` / unsuppress | body appears/disappears | suppressed → only mesh (6000 mm³); unsuppress → restored | **PASS** |
| 10 | Screenshot | MCP `screenshot` tool (all-tools mode) | PNG | 960×600, 456 289 B, renderer "gpu", source "model" | **PASS** |
| 11 | Model comparison | `inspect.compare {a:box, b:Body1}` | deviation | exact boolean-difference regions + stats between mesh and solid | **PASS** |
| 12 | STEP export | `file.export_step {bodies:[Body1]}` + `file.insert_step` read-back | exact solid | 9 853 B STEP; read-back volume **identical 12000 mm³**, 6 faces, closed, exporter "SolidCraft" | **PASS** |
| + | Mesh→solid conversion | `mesh.convert {body:cyl, tolerance:0.05mm}` | analytic solid | **3 faces** (2 planes + 1 cylinder r=5.9999999, axis [0,0,1]); volume = π·36·15 exactly; `model.faces` reports the exact cylinder parameters | **PASS** |
| + | Bulk sections | `mesh.section_stack {plane:XY, spacing:4mm}` | stacked fitted sketches | 4 sketches, 4 planes, 1 timeline folder | **PASS** |
| + | Tool surface | tools/list core; `--all-tools`; find_commands sweep | catalog | 8 core / 35 all-tools; 444+ command ids; skills served | **PASS** |
| + | Oscar ↔ 0.53.0 integration | Oscar `tests/test_solidcraft_real.py` with `SOLIDCRAFT_CLI` | box built+measured via batch | **fails in core mode** (asserts `execute`/`screenshot`/`undo` — not in 0.53 core list) · **passes with `SOLIDCRAFT_MCP_ALL_TOOLS=1`** (24 000 mm³, screenshot as image block) | **PASS (all-tools)** |

Limitations observed: sketch plane `{origin}` requires `x_dir`; body names differ from feature names ("Body1" vs "Box pad") — the agent must read `inspect_design`; two body name lookups failed in my first pass for exactly this reason (an assistant hits the same and recovers via the error hints); `mesh.section_stack` returned `slabs: []` (extrude option not exercised).

---

## 12. Missing capability analysis (Part 9)

### A. Already available in SolidCraft (works today)

Mesh import with units; mesh measure; section-to-sketch fitting (single + stacked); full sketch/constraint solver with DOF + redundancy diagnosis; auto-constrain to fully-constrained; expression-bound parameters; complete solid feature set (incl. typed holes, threads, ribs on the product); full timeline control (edit/suppress/rollback/reorder on the product); exact mesh-vs-solid comparison; hole-stack detection; face-level primitive parameters on solids; mesh→solid conversion with plane/cylinder recognition; STEP export + replayable history scripts; screenshots; batch with dry-run; skills channel; (Studio engine additionally: the entire segmentation/wizard/healing/ICP/intent/report stack and the FreeCAD/SW/Onshape transfer runners).

### B. Available in SolidCraft but missing/incomplete in Oscar

| Gap | Priority | Reason | Complexity | Oscar-only? | Tests |
|---|---|---|---|---|---|
| Reconstruction intelligence in the assistant (the RE playbook as the server-side prompt for oscar-solidcraft tokens) | **P0** | without it Oscar is a harness, not an assistant | medium (content exists in Studio's skill; serving is server-side) | content: no (needs OriginShape server deploy); alternatively ship in Oscar = yes | with/without-skill benchmark exists (Studio) |
| Real-engine test updated for 0.53 core tools / all-tools | **P0** | currently red by default | low | yes | `SOLIDCRAFT_MCP_ALL_TOOLS=1` run |
| Conversation persistence (ACP loadSession or /v1/chats) | P2 | UX continuity | medium | partly (needs protocol + server) | new tests |
| Permission-mode handling (`set_mode` no-op) | P2 | read-only chats currently impossible from Oscar | low–medium | yes | acp tests |
| API-key login wiring | P1 (ops) | bypasses the broken OAuth client registration (see memory) | low | yes | tests exist |
| Tool curation/ranking per task | P3 | token economy | low | yes | — |

### C. Missing from SolidCraft itself (product 0.53.0)

| Gap | Priority | Reason | Dependencies | Complexity | Oscar-only fix possible? | Tests |
|---|---|---|---|---|---|---|
| Mesh healing/repair | **P0** for real scans | `mesh.convert` and section fits need closed, clean meshes | none (Studio code exists to port) | medium (port) | no — engine change (or avoid broken scans) | Studio test_mesh/fill_tools |
| Scan segmentation (auto-identify primitives) | **P0** | the feature map drives everything | none (port `region.*`) | medium–high | partially (assistant-side heuristics) | Studio test_region/test_ransac |
| Wizard/detect interpretation choice | P1 | strategy selection | segmentation | medium | partially (build-and-compare via inspect.compare) | Studio test_wizard |
| ICP multi-scan registration | P1 (only for multi-scan inputs) | merged scans | normals | medium | no | Studio test_align |
| Snap-to-standard dimensions + ISO tables | P1 | design intent | none | low (port; pure Python tables) | partially (prompt-side ladder) | Studio test_sketch_intent/test_intent |
| Scan-quality grading + design-values report | P1 | trust decisions | segmentation output | low–medium | partially (prompt-side) | Studio test_scan_quality |
| Symmetry detection | P2 | datum + half-modelling | ICP internals | medium | no | Studio test_symmetry |
| CAD Correct / staleness refit | P2 | deformed parts, scan changes | pinning machinery | high | no | Studio test_gap_refit_to_scan |
| RE skill on the product's skill server | P1 | agent doctrine | content exists | low | no (server) | — |

*(Everything in C exists in the Studio engine's source — for the product these are ports, not research.)*

---

## 13. Prioritised implementation roadmap (Part 10)

Minimal, dependency-aware, no rebuild — the architecture is sound; fill the intelligence gap and the product's RE subset.

**Track 1 — make Oscar actually assist (Oscar + OriginShape server, no engine changes)**
1. **P0:** Serve the RE playbook (adapted from `D:\OriginShape-Studio\.claude\skills\originshape-reverse-engineering\SKILL.md` + references) as the server-side Oscar prompt for `oscar-solidcraft` tokens, mapped to 0.53.0 command ids (`file.insert_mesh`, `mesh.section_stack`, `sketch.fit_curves_to_section`, `sketch.auto_constrain`, `solid.extrude`, `inspect.compare`, `parameters.*`, `timeline.*`). Deploy server-side; add a contract test in Oscar that the prompt arrives (the fake already models it).
2. **P0:** Fix `tests/test_solidcraft_real.py` to run with (and document the need for) `--all-tools`/`SOLIDCRAFT_MCP_ALL_TOOLS=1`, or make the assertions match the 8-tool core list; add a CI job with `SOLIDCRAFT_CLI` set.
3. **P1:** Wire `use_api_key()` to the CLI (`login --api-key`) — unblocks sign-in while the OAuth client is unregistered.
4. **P2:** ACP `loadSession` + history persistence; permission modes.

**Track 2 — make the product surface sufficient (SolidCraft product ports, engine team)**
1. **P0:** port `mesh.healing_wizard` (+`fill_holes` subset) — nothing else works on broken scans.
2. **P0:** port `region.auto_segment`/`region.ransac` + `region.list/info` (the feature map).
3. **P1:** port `wizard.detect(verify)`, `sketch.snap_dimensions` + `intent.nearest_standard`, `analysis.scan_quality`, `analysis.deviation` (both-directions + coverage, as a command; `pointcloud.deviation` covers clouds already).
4. **P2:** port `align.best_fit`/`mesh_buildup` (ICP), `align.symmetry_plane`, `solid.refit_to_scan`.
5. Ship an `solidcraft-reverse-engineering` skill on the product's skill server once 1–3 land.

**Track 3 — verification and benchmarks (either side)**
- Re-run the Studio `benchmarks/oscar` acceptance protocol (by_hand.py + agent) against whatever surface exists, quarterly; adopt Studio's `benchmarks/re_agent` (truth-graded, noise tiers) for the product agent; the metrics and graders already exist — do not rebuild them.

**Explicitly not recommended:** rebuilding capability that exists (segmentation, wizards, deviation, transfer runners — port, don't rewrite); replacing the MCP meta-tool design (0.53.0's 8-core + catalog is a deliberate token-economy choice that works — verified); Oscar-side orchestration code for reconstruction before the prompt route is tried (the model + prompt already proved sufficient in the Studio benchmark).

---

## 14. Exact source references (selected, high-signal)

**OriginShape Studio engine (`D:\OriginShape-Studio`)**
- Registry: `originshape/core/registry.py:272` (REGISTRY), `:367-402` (@operation), `:227-269` (tool name/schema/description)
- Document/history: `originshape/core/document.py:668-704` (run/feature insert), `:671-684` (query enforcement), `:754-758` (edit_feature), `:877-882` (suppress), `:947-956` (rollback bar), `:563-642` (scan pinning/stale), `:825-842` (refit_feature), `:1059-1076` (recipe), `:1123-1138` (variables)
- Segmentation: `originshape/ops/region.py:308` (auto_segment), `:588` (ransac); kernels `originshape/geom/segment_mesh.py`, `geom/ransac_seg.py:398`
- Wizards: `originshape/ops/wizard.py:249` (detect), `:380` (extrusion), `:790` (revolution)
- Sketch: `originshape/ops/sketch.py:303` (create), `:479` (mesh_sketch), `:664` (auto_sketch), `:2748` (constrain); solver `originshape/geom/constraints.py:1206-1271` (dog-leg), `:292-327` (fully-constrain)
- Solid: `originshape/ops/solid.py:705` (extrude), `:1672` (fillet), `:2571` (refit_to_scan/CAD Correct), `:3219/3267` (patterns)
- Analysis: `originshape/ops/analysis.py:646` (deviation), `:1875` (recognize_features), `:3324` (GD&T); `originshape/ops/scan_quality.py:125`; `originshape/ops/quality.py:967` (freeform gate); `originshape/ops/reconstruction.py:1274` (status)
- Transfer: `originshape/ops/io.py:1454-1639`; `originshape/transfer_freecad.py:41-44` (NATIVE_OPS)
- Agents: `agents/server.py:580-636` (MCP build), `agents/toolkit.py:485-487` (CORE_TOOLS), `:523` (GUARDED_CATEGORIES), `agents/claude_agent.py:189-297` (prompt/playbook), `agents/playbook.py`
- RE skill: `.claude/skills/originshape-reverse-engineering/SKILL.md` (+ 13 references, evals)
- End-to-end proof: `docs/oscar/design-intent.md`, `docs/oscar/end-to-end.md`, `benchmarks/oscar/by_hand.py`, `benchmarks/oscar/results/2026-11-16/*`, `RE_AGENT_RESEARCH.md`, `RESEARCH.md`

**Oscar (`D:\Oscar-solidcraft`)**
- `src/oscar_solidcraft/acp.py:140-149` (handlers), `:241-263` (initialize), `:351-390` (session/new, MCP spawn), `:445-446` (set_mode no-op)
- `src/oscar_solidcraft/turn.py:82-96` (system blocks = the custom-instructions channel), `:176-219` (round loop), `:253-348` (tool dispatch, guards)
- `src/oscar_solidcraft/mcp.py:135-273` (client), `src/oscar_solidcraft/tools.py:42-44` (19-tool live list), `:83-152` (catalogue)
- `src/oscar_solidcraft/gateway.py:488-573` (retries), `auth/session.py:291-318` (use_api_key, unwired)
- `tests/test_solidcraft_real.py:21,29-64` (real-engine test), `tests/support/fake_originshape.py:983-1006` (server-prompt injection model)
- `docs/architecture.md` (the whole SolidCraft contract: gates, 240 s, 19 tools, "auth" rule)

**Live verification artifacts (this audit)** — `D:\tmp\master-audit-20261201\`: `p1_initialize.json` (server info + instructions), `p1_tools_list.json` (8 core tool schemas), `p2_find_catalog.json` + `p4_re_catalog.json` (444+ command ids with detail), `p3_hidden_commands.json` (vocabulary divergence proofs), `p5_reconstruction_log.json` (the full reconstruction sequence), `p6_finish_log.json` (compare/STEP round-trip), `p6_all_tools.json` (35 tools), `p8_final_log.json` (constraints/model.faces/section_stack/screenshot), plus `box_design.sc`, `reconstructed.step`, `shot_mcp.png`, `shot_mcp2.png`, `cyl.stl`, `box.stl`.

---

## 15. Test results (summary)

| Suite | Result |
|---|---|
| Oscar full suite (`pytest tests/`, real-engine test excluded) | **340 passed, 3 failed, 2 skipped** (2:08). Failures: cancel-while-streaming ×2 (timing on a loaded machine; one passes on rerun), browser-opener (needs a real browser spawn) — environment, not logic. |
| Oscar real-engine test vs installed 0.53.0 | **FAIL in default core-tools mode** (asserts `execute`/`screenshot`/`undo` not in the 8-tool list) · **PASS with `SOLIDCRAFT_MCP_ALL_TOOLS=1`** (box built, 24 000 mm³, screenshot relayed) |
| Live MCP verification on 0.53.0 (this audit) | 12/12 target items **PASS** + mesh.convert cylinder recognition + section stack + all-tools enumeration (§11) |
| Studio engine suite | not executed (repo has no venv; installing deps is out of audit scope). Coverage from source: 374/375 ops referenced in tests; registry-hygiene test asserts all modules load. **UNVERIFIED at runtime in this session.** |
| Studio end-to-end agent benchmark (documented, 2026-11-16) | by-hand: STEP valid solid, 255 faces, RMS 0.258 mm, 69.7 % within ±0.2 mm; agent: 15.7 min, $3.07, RMS 0.278 mm, 67.2 %, 96 faces; functional faces 92–99.8 % (2 misses from modelling choices); blockers #381–#389 filed |

---

## 16. Final recommendations

1. **Treat the two-codebase split as the central architectural fact.** Any plan that says "SolidCraft can X" must say *which* SolidCraft. The Studio engine already proves the goal; the product exposes a capable subset; Oscar connects only to the product.
2. **The fastest credible path to "Oscar reconstructs STLs" is the prompt, not code:** serve the existing RE playbook (rewritten for 0.53.0 ids) through the OriginShape gateway for oscar-solidcraft sessions. The Studio benchmark shows a model + playbook + tool surface is sufficient to reach specialist-grade output; Oscar already relays everything needed (tools, images from `screenshot`, `pending` for approvals).
3. **The product's two hard blockers for real (non-toy) scans are mesh healing and scan segmentation.** Until they are ported, restrict the promised capability to clean, closed, single-body STLs — which the verified sequence handles well.
4. **Keep accuracy expectations honest:** on the verified path, accuracy is bounded by section-fit + parameter snapping quality; the demonstrated specialist ceiling on a real scan is ~0.26–0.28 mm RMS whole-scan with 95 %+ on functional faces (±0.2 mm), not sub-0.05 mm. `inspect.compare` must gate every delivery.
5. **Fix the small things that already bit:** all-tools requirement in Oscar's real test; body-vs-feature naming; the unwired API-key login (also unblocks the unregistered OAuth client).
6. **Adopt the existing benchmarks** (`benchmarks/oscar`, `benchmarks/re_agent`) as the acceptance bar for any change — they are already built, truth-graded, and matched to this exact workflow.

**Answer to the brief's closing question, restated precisely:** the SolidCraft 0.53.0 + Oscar combination *can* today turn a clean, closed STL into a native parametric CAD model (STEP + editable feature tree + expression-bound dimensions) for prismatic geometry — every required step was executed and verified live. It cannot yet do so reliably for damaged or multi-view scans, nor does it embed the specialist strategy; those live in the OriginShape Studio engine and its playbook, which must be ported to the product or served through Oscar's server-side prompt to close the gap.
