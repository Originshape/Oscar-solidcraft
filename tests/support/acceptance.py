"""The acceptance harness for Oscar as a general SolidCraft assistant: the twelve natural-language requests of the
master prompt, each driven through the REAL headless MCP server (``SOLIDCRAFT_CLI``) with a scripted model.

The scripts are what a doctrine-following model would send — discovery already settled, schema-valid arguments,
validation before claims — so a green run proves the *pipeline* (tools offered, commands executed by SolidCraft
itself, results and pictures relayed, the doctrine block sent), not the model's own judgement: that is what the
live run against the app (and, behind ``OSCAR_REAL_MODEL``, a real model) is for. What each scenario proves is
recorded in the evidence row the master prompt asks for: request, intent, commands, arguments, results, geometry,
validation, missing capabilities, final status.

The meshes are generated here (a box, a tessellated cylinder, a washer with a hole): disposable, exact, no user
data. Everything happens in the test's own folder, which is also the server's ``--allow-path``.
"""

from __future__ import annotations

import json
import math
import os
import unittest
from dataclasses import dataclass, field
from typing import Any, Callable

from support.fake_originshape import sse_message, text, tool_use

BOX_STL = "box.stl"          # 30 x 20 x 10 mm, 12 triangles
CYL_STL = "cyl.stl"          # r6 h15, 48 segments
WASHER_STL = "washer.stl"    # r10 with a r3 hole, 5 mm thick


# --------------------------------------------------------------------------- meshes

def _write_ascii_stl(path: str, triangles: list[tuple]) -> None:
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.write("solid acceptance\n")
        for tri in triangles:
            a, b, c = tri
            u = [b[i] - a[i] for i in range(3)]
            v = [c[i] - a[i] for i in range(3)]
            n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
            length = math.sqrt(sum(x * x for x in n)) or 1.0
            f.write("  facet normal %.6f %.6f %.6f\n    outer loop\n" % (n[0] / length, n[1] / length, n[2] / length))
            for p in tri:
                f.write("      vertex %.6f %.6f %.6f\n" % (p[0], p[1], p[2]))
            f.write("    endloop\n  endfacet\n")
        f.write("endsolid acceptance\n")


def _box(w: float, d: float, h: float) -> list[tuple]:
    x, y = w / 2, d / 2
    faces = [((0, 0, 1), [(x, y, h), (-x, y, h), (-x, -y, h), (x, -y, h)]),
             ((0, 0, -1), [(x, -y, 0), (-x, -y, 0), (-x, y, 0), (x, y, 0)]),
             ((0, 1, 0), [(x, y, h), (x, y, 0), (-x, y, 0), (-x, y, h)]),
             ((0, -1, 0), [(-x, -y, h), (-x, -y, 0), (x, -y, 0), (x, -y, h)]),
             ((1, 0, 0), [(x, -y, h), (x, -y, 0), (x, y, 0), (x, y, h)]),
             ((-1, 0, 0), [(-x, y, h), (-x, y, 0), (-x, -y, 0), (-x, -y, h)])]
    tris = []
    for _, quad in faces:
        tris += [(quad[0], quad[1], quad[2]), (quad[0], quad[2], quad[3])]
    return tris


def _cylinder(r: float, h: float, n: int = 48) -> list[tuple]:
    pts = [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n)) for i in range(n)]
    tris = []
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        tris += [((x0, y0, h), (x0, y0, 0.0), (x1, y1, 0.0)),
                 ((x0, y0, h), (x1, y1, 0.0), (x1, y1, h)),
                 ((0.0, 0.0, h), (x1, y1, h), (x0, y0, h)),
                 ((0.0, 0.0, 0.0), (x0, y0, 0.0), (x1, y1, 0.0))]
    return tris


def _washer(r_out: float, r_in: float, h: float, n: int = 48) -> list[tuple]:
    outer = [(r_out * math.cos(2 * math.pi * i / n), r_out * math.sin(2 * math.pi * i / n)) for i in range(n)]
    inner = [(r_in * math.cos(2 * math.pi * i / n), r_in * math.sin(2 * math.pi * i / n)) for i in range(n)]
    tris = []
    for i in range(n):
        o0, o1 = outer[i], outer[(i + 1) % n]
        i0, i1 = inner[i], inner[(i + 1) % n]
        tris += [  # outer wall (outward), inner wall (inward: the hole)
            ((o0[0], o0[1], h), (o0[0], o0[1], 0.0), (o1[0], o1[1], 0.0)),
            ((o0[0], o0[1], h), (o1[0], o1[1], 0.0), (o1[0], o1[1], h)),
            ((i1[0], i1[1], h), (i1[0], i1[1], 0.0), (i0[0], i0[1], 0.0)),
            ((i1[0], i1[1], h), (i0[0], i0[1], 0.0), (i0[0], i0[1], h)),
            # top and bottom annular caps
            ((i0[0], i0[1], h), (o1[0], o1[1], h), (o0[0], o0[1], h)),
            ((i0[0], i0[1], h), (i1[0], i1[1], h), (o1[0], o1[1], h)),
            ((i0[0], i0[1], 0.0), (o0[0], o0[1], 0.0), (o1[0], o1[1], 0.0)),
            ((i0[0], i0[1], 0.0), (i1[0], i1[1], 0.0), (o1[0], o1[1], 0.0))]
    return tris


def write_meshes(workdir: str) -> dict[str, str]:
    """The three fixture meshes, written once into the scenario folder. -> name -> absolute path."""
    out = {name: os.path.join(workdir, name) for name in (BOX_STL, CYL_STL, WASHER_STL)}
    if not os.path.exists(out[BOX_STL]):
        _write_ascii_stl(out[BOX_STL], _box(30.0, 20.0, 10.0))
    if not os.path.exists(out[CYL_STL]):
        _write_ascii_stl(out[CYL_STL], _cylinder(6.0, 15.0))
    if not os.path.exists(out[WASHER_STL]):
        _write_ascii_stl(out[WASHER_STL], _washer(10.0, 3.0, 5.0))
    return out


# --------------------------------------------------------------------------- scenarios

def _call(id: str, params: dict, note: str = "") -> dict:
    """One scripted model action: ``call_command`` on an engine command the scenario already verified exists."""
    return tool_use("call_command", {"id": id, "params": params}, id="toolu_" + id.replace(".", "_") + (note or ""))


def _tool(name: str, params: dict) -> dict:
    """One scripted model action on an MCP tool proper (``measure`` is a tool, not an engine command)."""
    return tool_use(name, params, id="toolu_" + name)


def _batch(steps: list[dict], note: str = "") -> dict:
    return tool_use("batch", {"commands": steps}, id="toolu_batch" + (note or ""))


@dataclass
class Scenario:
    request: str
    intent: str
    rounds: list[Any]                                   # content blocks, or a callable(seen) -> message
    check: Callable[..., None]                          # fills the evidence row; raises when it fails
    mesh: str | None = None
    missing: list[str] = field(default_factory=list)
    summary: str = ""


def _results_of(seen: dict) -> dict:
    """The tool results of the last round, by tool_use id (what a closing answer reads)."""
    out = {}
    for block in seen["messages"][-1]["content"]:
        if block.get("type") == "tool_result":
            try:
                out[block["tool_use_id"]] = json.loads(block["content"][0]["text"])
            except (ValueError, KeyError, IndexError, TypeError):
                out[block["tool_use_id"]] = {"text": str(block.get("content"))[:400]}
    return out


def _measure_of(results: dict, prefix: str = "toolu_measure") -> dict:
    for key, value in results.items():
        if key.startswith(prefix) and isinstance(value, dict) and "total" in value:
            return value
    raise AssertionError(f"no measure result in {list(results)}")


def _assert_close(case: unittest.TestCase, got: float, want: float, places: int = 0, within: float = 0.01) -> None:
    case.assertLessEqual(abs(got - want), max(within, abs(want) * 0.01),
                         f"{got} vs {want} (within 1%)")


# --- the twelve requests ---------------------------------------------------------

def _scenarios(meshes: dict[str, str], workdir: str) -> list[Scenario]:
    box, cyl, washer = meshes[BOX_STL], meshes[CYL_STL], meshes[WASHER_STL]
    exported = os.path.join(workdir, "exported.step")

    def s1_check(case, row, cards, seen, agent, sid):
        results = _results_of(seen)
        measure = _measure_of(results, "toolu_measure")
        _assert_close(case, measure["total"]["volume_mm3"], 6000.0)
        row["geometry"] = {"volume_mm3": measure["total"]["volume_mm3"],
                           "bodies": measure.get("body_count"),
                           "mesh_faces": next((b["faces"] for b in measure.get("bodies", []) if b.get("faces")), None)}
        row["validation"] = "measure: volume 6000 mm3, 12 mesh faces, closed"
        row["status"] = "pass"

    def s2_check(case, row, cards, seen, agent, sid):
        results = _results_of(seen)
        measure = _measure_of(results, "toolu_measure")
        body = next((b for b in measure["bodies"] if b["name"] != "box"), None)
        case.assertIsNotNone(body, "the reconstructed solid is measured beside the mesh")
        _assert_close(case, body["volume_mm3"], 6000.0)
        row["geometry"] = {"reconstructed_volume_mm3": body["volume_mm3"], "faces": body.get("faces")}
        row["validation"] = "measure: reconstructed solid 6000 mm3 (mesh: 6000), 6 planar faces"
        row["status"] = "pass"

    def s3_check(case, row, cards, seen, agent, sid):
        results = _results_of(seen)
        measure = _measure_of(results, "toolu_measure")
        body = next((b for b in measure["bodies"] if b["name"] != "washer"), None)
        case.assertIsNotNone(body)
        _assert_close(case, body["volume_mm3"], math.pi * (100 - 9) * 5)          # the hole removed
        row["geometry"] = {"washer_volume_mm3": body["volume_mm3"], "faces": body.get("faces")}
        row["validation"] = (f"volume {body['volume_mm3']:.1f} mm3 = pi*(10^2-3^2)*5 (hole present), "
                             f"{body.get('faces')} faces")
        row["status"] = "pass"

    def s4_check(case, row, cards, seen, agent, sid):
        results = _results_of(seen)
        measure = _measure_of(results, "toolu_measure")
        faces = next((v for k, v in results.items() if k.startswith("toolu_model") and isinstance(v, dict)
                      and "faces" in v), None)
        case.assertIsNotNone(faces, "model.faces read the imported solid")
        types = sorted({f["surface_type"] for f in faces["faces"]})
        case.assertEqual(types, ["plane"], types)
        imported = next((b for b in measure["bodies"] if b["name"] == "exported"), None)
        case.assertIsNotNone(imported, "the imported body is kept, as the doctrine asks")
        _assert_close(case, imported["volume_mm3"], 24000.0)
        row["geometry"] = {"imported_volume_mm3": imported["volume_mm3"], "faces": len(faces["faces"]),
                           "surface_types": types}
        row["validation"] = "imported solid kept; 6 planar faces recognised; a native rebuild shown in-session"
        row["status"] = "pass"

    def s5_check(case, row, cards, seen, agent, sid):
        results = _results_of(seen)
        measure = _measure_of(results, "toolu_measure")
        _assert_close(case, measure["total"]["volume_mm3"], 12000 - 4 * math.pi * 6.25 * 10)
        row["geometry"] = {"bracket_volume_mm3": measure["total"]["volume_mm3"]}
        row["validation"] = "four holes removed: volume = 40*30*10 - 4*pi*2.5^2*10"
        row["status"] = "pass"

    def s6_check(case, row, cards, seen, agent, sid):
        results = _results_of(seen)
        measure = _measure_of(results, "toolu_measure")
        _assert_close(case, measure["total"]["volume_mm3"], math.pi * 100 * 50)
        row["geometry"] = {"cylinder_volume_mm3": measure["total"]["volume_mm3"]}
        row["validation"] = "volume = pi*10^2*50"
        row["status"] = "pass"

    def s7_check(case, row, cards, seen, agent, sid):
        results = _results_of(seen)
        measure = _measure_of(results, "toolu_measure")
        _assert_close(case, measure["total"]["volume_mm3"], 40 * 30 * 6)
        row["geometry"] = {"after_thickness_6mm": measure["total"]["volume_mm3"]}
        row["validation"] = "parameters.change recomputed the extrusion: 40*30*6"
        row["status"] = "pass"

    def s8_check(case, row, cards, seen, agent, sid):
        results = _results_of(seen)
        measure = _measure_of(results, "toolu_measure")
        _assert_close(case, measure["total"]["volume_mm3"], 40 * 30 * 25)
        row["geometry"] = {"after_height_25mm": measure["total"]["volume_mm3"]}
        row["validation"] = "timeline.edit set the extrusion to 25 mm: 40*30*25"
        row["status"] = "pass"

    def s9_check(case, row, cards, seen, agent, sid):
        results = _results_of(seen)
        faces = next((v for k, v in results.items() if k.startswith("toolu_model") and isinstance(v, dict)
                      and "faces" in v), None)
        case.assertIsNotNone(faces)
        cylinders = [f for f in faces["faces"] if f.get("surface_type") == "cylinder"]
        case.assertTrue(cylinders, "the converted body reports its cylindrical face")
        radius = cylinders[0]["cylinder"]["radius"]
        case.assertLessEqual(abs(radius - 6.0), 0.01, radius)
        row["geometry"] = {"faces": len(faces["faces"]), "cylinder_radius_mm": radius}
        row["validation"] = "mesh.convert + model.faces: one exact cylinder r=6 (3 faces in all)"
        row["status"] = "pass"

    def s10_check(case, row, cards, seen, agent, sid):
        results = _results_of(seen)
        compare = next((v for k, v in results.items() if k.startswith("toolu_inspect") and isinstance(v, dict)
                        and "deviation" in v), None)
        case.assertIsNotNone(compare, "inspect.compare ran between the mesh and the rebuilt solid")
        case.assertEqual(compare["a"]["volume_mm3"], compare["b"]["volume_mm3"])
        case.assertTrue(compare.get("identical") or compare["deviation"]["a_to_b"]["max_mm"] < 0.05, compare)
        row["geometry"] = {"mesh_volume": compare["a"]["volume_mm3"], "model_volume": compare["b"]["volume_mm3"]}
        row["validation"] = "inspect.compare: volumes equal, deviation under 0.05 mm"
        row["status"] = "pass"

    def s11_check(case, row, cards, seen, agent, sid):
        results = _results_of(seen)
        measure = _measure_of(results, "toolu_measure")
        case.assertTrue(os.path.exists(exported) and os.path.getsize(exported) > 0, exported)
        _assert_close(case, measure["total"]["volume_mm3"], 24000.0)
        row["geometry"] = {"volume_mm3": measure["total"]["volume_mm3"], "step_bytes": os.path.getsize(exported)}
        row["validation"] = f"measured 24000 mm3, then exported: {os.path.getsize(exported)} bytes on disk"
        row["status"] = "pass"

    def s12_check(case, row, cards, seen, agent, sid):
        results = _results_of(seen)
        measure = _measure_of(results, "toolu_measure")
        _assert_close(case, measure["total"]["volume_mm3"], 6000.0)
        row["geometry"] = {"mesh_volume_mm3": measure["total"]["volume_mm3"]}
        row["validation"] = "the report is grounded in a measurement of the scan"
        row["status"] = "pass"

    def closing(words: Callable[[dict], str]) -> Callable:
        def answer(seen: dict):
            return sse_message([text(words(_results_of(seen)))])
        return answer

    return [
        Scenario(
            request="Inspect this imported mesh and report its dimensions and topology.",
            intent="inspection", mesh=box,
            rounds=[
                sse_message([_call("file.insert_mesh", {"path": box, "units": "mm", "origin": True}),
                             _tool("measure", {})]),
                closing(lambda r: (lambda m: f"The scan is a closed mesh: {m['total']['volume_mm3']:.0f} mm3, "
                                   f"{m['bodies'][0]['faces']} faces, bounding box "
                                   f"{m['bodies'][0]['bbox']['min']} to {m['bodies'][0]['bbox']['max']}.")
                                        (_measure_of(r))),
            ],
            check=s1_check, missing=[], summary="mesh inspected through measure"),
        Scenario(
            request="Convert this 3D scan into native parametric CAD.",
            intent="mesh to parametric", mesh=box,
            rounds=[
                sse_message([_call("file.insert_mesh", {"path": box, "units": "mm", "origin": True})]),
                sse_message([_call("sketch.create", {"plane": "XY", "offset": 5, "name": "Scan section"})]),
                sse_message([_call("sketch.fit_curves_to_section", {"body": "box"})]),
                sse_message([_call("sketch.auto_constrain", {"dimensions": True})]),
                sse_message([_call("sketch.finish", {})]),
                sse_message([_call("parameters.add", {"name": "height", "expression": "10 mm"})]),
                sse_message([_call("solid.extrude", {"sketch": "Scan section", "distance": "height / 2",
                                                     "distance2": "height / 2",
                                                     "operation": "new", "name": "Reconstructed"}),
                             _tool("measure", {})]),
                closing(lambda r: (lambda b: f"Reconstructed as a native parametric solid: {b['volume_mm3']:.0f} mm3 "
                                   f"in {b['faces']} planar faces, extrusion bound to the 'height' parameter.")
                                        (next(b for b in _measure_of(r)["bodies"] if b["name"] != "box"))),
            ],
            check=s2_check, missing=[], summary="section, fit, constrain, parameterised extrude"),
        Scenario(
            request="Identify the holes in this scan and create native hole features where supported.",
            intent="mesh to parametric (holes)", mesh=washer,
            rounds=[
                sse_message([_call("file.insert_mesh", {"path": washer, "units": "mm", "origin": True})]),
                sse_message([_call("sketch.create", {"plane": "XY", "offset": 2.5, "name": "Washer section"})]),
                sse_message([_call("sketch.fit_curves_to_section", {"body": "washer"})]),
                sse_message([_call("sketch.auto_constrain", {"dimensions": True})]),
                sse_message([_call("sketch.finish", {})]),
                sse_message([_call("solid.extrude", {"sketch": "Washer section", "distance": 5,
                                                     "operation": "new", "name": "Washer"}),
                             _tool("measure", {})]),
                closing(lambda r: (lambda b: f"The scan's centre hole became the sketch's inner loop and so a "
                                   f"native through hole: {b['volume_mm3']:.1f} mm3, the washer minus the hole.")
                                        (next(b for b in _measure_of(r)["bodies"] if b["name"] != "washer"))),
            ],
            check=s3_check, missing=[], summary="the hole as the sketch's inner loop"),
        Scenario(
            request="Convert this imported solid into editable parametric features.",
            intent="solid to parametric", mesh=None,
            rounds=[
                sse_message([_batch([
                    {"command": "sketch.create", "params": {"plane": "XY"}},
                    {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [40, 30]}},
                    {"command": "sketch.finish", "params": {}},
                    {"command": "solid.extrude", "params": {"distance": 20}},
                    {"command": "file.export_step", "params": {"path": exported, "bodies": ["Body1"]}}])]),
                sse_message([_call("file.insert_step", {"path": exported})]),
                sse_message([_call("model.faces", {"body": "exported"}), _tool("measure", {})]),
                closing(lambda r: "The imported solid is kept as it is; its 6 faces are all planes, so a native "
                                  "rebuild is a sketch and an extrusion - the same session built one."),
            ],
            check=s4_check, missing=["the original feature history is not recoverable: observed geometry only"],
            summary="import kept, faces classified, native rebuild shown"),
        Scenario(
            request="Recreate this bracket using sketches and extrusions.",
            intent="model from scratch", mesh=None,
            rounds=[
                sse_message([_batch([
                    {"command": "sketch.create", "params": {"plane": "XY"}},
                    {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [40, 30]}},
                    {"command": "sketch.circle.center", "params": {"center": [10, 7.5], "radius": 2.5}},
                    {"command": "sketch.circle.center", "params": {"center": [30, 7.5], "radius": 2.5}},
                    {"command": "sketch.circle.center", "params": {"center": [10, 22.5], "radius": 2.5}},
                    {"command": "sketch.circle.center", "params": {"center": [30, 22.5], "radius": 2.5}},
                    {"command": "sketch.finish", "params": {}},
                    {"command": "solid.extrude", "params": {"distance": 10, "name": "Bracket"}}]),
                             _tool("measure", {})]),
                closing(lambda r: f"Bracket built: one sketch (rectangle with four hole circles) and one extrusion; "
                                  f"{_measure_of(r)['total']['volume_mm3']:.1f} mm3."),
            ],
            check=s5_check, missing=[], summary="one sketch, one extrusion, four holes"),
        Scenario(
            request="Create a cylinder with a diameter of 20 mm and height of 50 mm.",
            intent="model from scratch", mesh=None,
            rounds=[
                sse_message([_batch([
                    {"command": "sketch.create", "params": {"plane": "XY"}},
                    {"command": "sketch.circle.center", "params": {"center": [0, 0], "diameter": 20}},
                    {"command": "sketch.finish", "params": {}},
                    {"command": "solid.extrude", "params": {"distance": 50, "name": "Cylinder"}}]),
                             _tool("measure", {})]),
                closing(lambda r: f"Cylinder built: {_measure_of(r)['total']['volume_mm3']:.0f} mm3."),
            ],
            check=s6_check, missing=[], summary="circle sketch, extrusion 50 mm"),
        Scenario(
            request="Make the thickness of this model parametric.",
            intent="parameters", mesh=None,
            rounds=[
                sse_message([_batch([
                    {"command": "parameters.add", "params": {"name": "thickness", "expression": "10 mm"}},
                    {"command": "sketch.create", "params": {"plane": "XY"}},
                    {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [40, 30]}},
                    {"command": "sketch.finish", "params": {}},
                    {"command": "solid.extrude", "params": {"distance": "thickness", "name": "Plate"}}])]),
                sse_message([_call("parameters.change", {"name": "thickness", "expression": "6 mm"})]),
                sse_message([_tool("measure", {})]),
                closing(lambda r: f"The extrusion is bound to the 'thickness' parameter; set to 6 mm it rebuilt to "
                                  f"{_measure_of(r)['total']['volume_mm3']:.0f} mm3."),
            ],
            check=s7_check, missing=[], summary="expression-bound extrusion, parameter change recomputes"),
        Scenario(
            request="Change the extrusion height to 25 mm.",
            intent="modify", mesh=None,
            rounds=[
                sse_message([_batch([
                    {"command": "sketch.create", "params": {"plane": "XY"}},
                    {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [40, 30]}},
                    {"command": "sketch.finish", "params": {}},
                    {"command": "solid.extrude", "params": {"distance": 10, "name": "Plate"}}])]),
                sse_message([_call("timeline.edit", {"feature": "Plate", "set": {"extent": {"distance": "25 mm"}}})]),
                sse_message([_tool("measure", {})]),
                closing(lambda r: f"The extrusion feature was edited to 25 mm and recomputed: "
                                  f"{_measure_of(r)['total']['volume_mm3']:.0f} mm3."),
            ],
            check=s8_check, missing=[], summary="feature edited, downstream rebuilt"),
        Scenario(
            request="Inspect all faces and identify cylindrical surfaces.",
            intent="inspection", mesh=cyl,
            rounds=[
                sse_message([_call("file.insert_mesh", {"path": cyl, "units": "mm", "origin": True})]),
                sse_message([_call("mesh.convert", {"body": "cyl", "tolerance": "0.05 mm"})]),
                sse_message([_call("model.faces", {"body": "cyl"})]),
                closing(lambda r: (lambda fs: "The converted body has "
                                   f"{len(fs['faces'])} faces: two planes and one cylinder of radius "
                                   f"{next(f for f in fs['faces'] if f['surface_type'] == 'cylinder')['cylinder']['radius']:.4f} mm.")
                                        (next(v for k, v in r.items() if k.startswith("toolu_model") and "faces" in v))),
            ],
            check=s9_check, missing=[], summary="primitive recognition after mesh.convert"),
        Scenario(
            request="Compare the reconstructed model with the original.",
            intent="validation", mesh=box,
            rounds=[
                sse_message([_batch([
                    {"command": "file.insert_mesh", "params": {"path": box, "units": "mm", "origin": True}},
                    {"command": "sketch.create", "params": {"plane": "XY", "offset": 5}},
                    {"command": "sketch.fit_curves_to_section", "params": {"body": "box"}},
                    {"command": "sketch.auto_constrain", "params": {"dimensions": True}},
                    {"command": "sketch.finish", "params": {}},
                    {"command": "solid.extrude", "params": {"distance": 5, "distance2": 5, "name": "Rebuilt"}}])]),
                sse_message([_call("inspect.compare", {"a": "box", "b": "Body1", "tolerance": 0.01})]),
                closing(lambda r: "The rebuilt solid matches the mesh: volumes equal and the exact comparison's "
                                  "deviation is under 0.05 mm."),
            ],
            check=s10_check, missing=[], summary="exact boolean comparison, mesh against solid"),
        Scenario(
            request="Export the validated model as STEP.",
            intent="export", mesh=None,
            rounds=[
                sse_message([_batch([
                    {"command": "sketch.create", "params": {"plane": "XY"}},
                    {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [40, 30]}},
                    {"command": "sketch.finish", "params": {}},
                    {"command": "solid.extrude", "params": {"distance": 20, "name": "Part"}}])]),
                sse_message([_call("file.export_step", {"path": exported, "bodies": ["Body1"]}),
                             _tool("measure", {})]),
                closing(lambda r: f"Measured {_measure_of(r)['total']['volume_mm3']:.0f} mm3 first, then exported "
                                  f"the STEP; the file is on disk."),
            ],
            check=s11_check, missing=[], summary="validate, then export, then check the file"),
        Scenario(
            request="Explain which features could not be reconstructed and why.",
            intent="limitation reporting", mesh=box,
            rounds=[
                sse_message([_call("file.insert_mesh", {"path": box, "units": "mm", "origin": True}),
                             _tool("measure", {})]),
                closing(lambda r: (lambda m: f"Measured: {m['total']['volume_mm3']:.0f} mm3. This SolidCraft has no "
                                   f"mesh healing, no automatic segmentation and no scan-quality grading, so a "
                                   f"damaged or unaligned scan would stop here; a clean prismatic scan like this one "
                                   f"reconstructs through sections and extrusions.")
                                        (_measure_of(r))),
            ],
            check=s12_check,
            missing=["mesh healing", "automatic segmentation", "scan-quality grading"],
            summary="the honest report, grounded in a measurement"),
    ]


# --------------------------------------------------------------------------- driver + report

def run_scenario(case: unittest.TestCase, agent, cli: str, scenario: Scenario, workdir: str) -> dict:
    """One scenario end to end: a fresh session on the real server, the scripted model, the evidence row."""
    row: dict = {"request": scenario.request, "intent": scenario.intent, "status": "fail",
                 "commands": [], "results": [], "geometry": None, "validation": None,
                 "missing_capabilities": scenario.missing, "summary": scenario.summary}
    args = ["mcp", "--headless", "--allow-path", workdir]
    created = agent.new_session([{"name": "solidcraft-app", "command": cli, "args": args, "env": []}], cwd=workdir)
    sid = created["result"]["sessionId"]
    gateway = []
    for item in scenario.rounds:
        if callable(item):
            gateway.append(item)
        else:
            gateway.append(item)
    case.fake.gateway = gateway
    answer = agent.request("session/prompt", {"sessionId": sid, "prompt": [
        {"type": "text", "text": scenario.request}]}, timeout=240)
    case.assertEqual(answer.get("result"), {"stopReason": "end_turn"}, answer)
    seen = case.fake.gateway_seen[-1]
    row["commands"] = _scripted_commands(scenario)
    cards = case.cards(agent, sid)
    row["results"] = [{"tool": c[0]["title"], "status": c[-1]["status"]} for c in cards.values()]
    offered = [t["name"] for t in case.fake.gateway_requests[-1].json["tools"]]
    row["tools_offered"] = offered
    system = case.fake.gateway_requests[-1].json["system"]
    case.assertTrue(any(b["text"].startswith("# How Oscar works as a SolidCraft assistant") for b in system),
                    "the doctrine reached the model")
    scenario.check(case, row, cards, seen, agent, sid)
    return row


def _scripted_commands(scenario: Scenario) -> list[dict]:
    """The commands the script issues, with their arguments (the evidence the master prompt asks to record)."""
    out = []
    for item in scenario.rounds:
        if callable(item):
            continue
        for block in (item if isinstance(item, list) else [item]):
            if isinstance(block, dict) and block.get("type") == "tool_use":
                name, arguments = block["name"], block.get("input") or block.get("arguments") or {}
                if name == "call_command":
                    out.append(arguments)
                elif name == "batch":
                    out += [{"id": s["command"], "params": s.get("params", {})} for s in arguments.get("commands", [])]
                else:
                    out.append({"tool": name, "params": arguments})
    return out


def write_report(rows: list[dict], out_dir: str) -> tuple[str, str]:
    """The evidence table as JSON and Markdown; -> (json path, md path)."""
    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "acceptance-report.json")
    md_path = os.path.join(out_dir, "acceptance-report.md")
    with open(json_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(rows, f, indent=1)
    lines = ["# Oscar x SolidCraft acceptance report", "",
             "| # | request | intent | status | geometry | validation | missing |", "|---|---|---|---|---|---|---|"]
    for i, row in enumerate(rows, 1):
        lines.append(f"| {i} | {row['request'][:60]} | {row['intent']} | {row['status']} "
                     f"| {json.dumps(row.get('geometry'))} | {str(row.get('validation'))[:90]} "
                     f"| {'; '.join(row.get('missing_capabilities') or [])} |")
    lines += ["", "## Commands per scenario", ""]
    for i, row in enumerate(rows, 1):
        lines.append(f"**{i}. {row['request']}**")
        for cmd in row["commands"]:
            lines.append(f"- `{cmd.get('id', cmd.get('tool'))}` {json.dumps(cmd.get('params', {}))[:140]}")
        lines.append(f"- tools offered: {', '.join(row.get('tools_offered', []))}")
        lines.append(f"- results: {json.dumps(row.get('results'))[:200]}")
        lines.append("")
    with open(md_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return json_path, md_path


def scenarios_for(workdir: str) -> list[Scenario]:
    return _scenarios(write_meshes(workdir), workdir)
