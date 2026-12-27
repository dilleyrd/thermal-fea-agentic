"""Scripted offline stand-in for a model in general 3C studies (fixture only).

It reads the engineer's words with a few patterns, emits real tool calls and composes its reply
from the real tool results. No number in a reply is written here: each one comes from a tool
result or from the question. Production code never uses these patterns; a live model chooses its
own tools.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .revision_label import rev_name

Call = tuple[str, dict[str, Any]]
_NUM = r"(\d+(?:\.\d+)?)"
_RUNS = re.compile(r"(run-[0-9a-z-]+) \((?:r|Rev)(\d+)\)")
ANSWER = "\n[[thermalfea-intent: answer]]"
CLARIFY = "\n[[thermalfea-intent: clarification]]"


def _q(value: float, unit: str) -> dict[str, Any]:
    return {"value": value, "unit": unit}


def _first(pattern: str, q: str, default: float) -> float:
    hit = re.search(pattern, q)
    return float(hit.group(1)) if hit else default


def two_parts(q: str) -> Call:
    """The owner walkthrough's two adjoining parts, with the scripted 4 mm mesh deviation."""
    size = re.search(rf"{_NUM}\s*(?:x|×|by)\s*{_NUM}\s*mm", q)
    w, h = (float(size.group(1)), float(size.group(2))) if size else (50.0, 40.0)
    depth = _first(rf"{_NUM}\s*mm deep", q, 10.0)
    k = _first(rf"k\s*=\s*{_NUM}", q, 50.0)
    hot = _first(rf"{_NUM}\s*k\s*(?:at|on)\s*the\s*left", q, 400.0)
    cold = _first(rf"{_NUM}\s*k\s*(?:at|on)\s*the\s*right", q, 300.0)
    asked = _first(rf"{_NUM}\s*mm\s*(?:global\s*)?mesh", q, 5.0)
    ops: list[dict[str, Any]] = []
    for name, x in (("left", 0.0), ("right", w)):
        ops.append({"op": "add_geometry", "kind": "rectangle", "id": name, "fields": {
            "x": _q(x, "mm"), "y": _q(0, "mm"), "width": _q(w, "mm"), "height": _q(h, "mm")}})
    ops.append({"op": "add_material", "name": "Solid", "fields": {"k": _q(k, "W/(m·K)")}})
    for name in ("left", "right"):
        ops.append({"op": "add_part", "name": f"{name.capitalize()} part", "target": {
            "geometry": [name]}, "material": "Solid", "thickness": _q(depth, "mm")})
    for side, part, x, t in (("Hot", "Left", 0.0, hot), ("Cold", "Right", 2 * w, cold)):
        ops.append({"op": "add_load", "kind": "fixed_temperature", "name": f"{side} side",
                    "target": {"part": f"{part} part", "status": "exterior", "x": [x, x],
                               "unit": "mm"}, "fields": {"T": _q(t, "K")}})
    contact = re.search(r"conductance\D*?([\d,]+(?:\.\d+)?)\s*w", q)
    if contact:
        ops.append({"op": "add_contact", "name": "Joint", "target": {
            "between": ["Left part", "Right part"]},
            "conductance": _q(float(contact.group(1).replace(",", "")), "W/(m²·K)")})
    ops.append({"op": "set_mesh", "fields": {"global_size": _q(asked - 1, "mm")}})
    return "propose_changes", {
        "purpose": "Create two adjoining parts" + (" with a contact joint" if contact else ""),
        "operations": ops, "assumptions": [
            "Top and bottom are outer boundaries without a load, so they are insulated."]}


_GROWS = "The refinement grows to the part size between 0.5 mm and 8 mm from the rim."
_NO_RIM = ("The draft has no hole or distance refinement to work from, or no size was given. "
           "Which boundary and size do you want?" + CLARIFY)


def _rim_operations(q: str, part: str, x: float, y: float, r: float) -> list[dict[str, Any]]:
    """The part target and the rim refinement a request states; lengths in mm."""
    ops: list[dict[str, Any]] = []
    target = re.search(rf"(?:part|left)\D{{0,30}}?(?:target|size)\D*?{_NUM}\s*mm", q)
    if target:
        ops.append({"op": "set_mesh_rule", "rule": "part_sizes", "target": part,
                    "size": _q(float(target.group(1)), "mm")})
    fine = re.search(rf"(?:toward|to|near the rim)\s*{_NUM}\s*mm", q)
    if fine:
        ops.append({"op": "set_refinement", "target": {
            "name": "Rim", "part": part, "status": "exterior", "x": [x - r, x + r],
            "y": [y - r, y + r], "unit": "mm"}, "size_min": _q(float(fine.group(1)), "mm"),
            "size_max": _q(float(target.group(1)) if target else 2.0, "mm"),
            "dist_min": _q(0.5, "mm"), "dist_max": _q(8, "mm")})
    return ops


def _hole(q: str, model: dict[str, Any]) -> Call:
    at = re.search(rf"\(\s*{_NUM}\s*,\s*{_NUM}\s*\)", q)
    x, y = (float(at.group(1)), float(at.group(2))) if at else (43.0, 20.0)
    r = _first(rf"radius\D*?{_NUM}", q, 5.0)
    parts = [o for o in model["objects"] if str(o["address"]).startswith("part:")]
    left = parts[0]["label"]
    shape = next(o["address"].split(":", 1)[1] for o in model["objects"]
                 if str(o["address"]).startswith("geometry:"))
    ops: list[dict[str, Any]] = [{"op": "cut_hole", "object": shape, "x": _q(x, "mm"),
                                  "y": _q(y, "mm"), "radius": _q(r, "mm")}]
    rim = _rim_operations(q, left, x, y, r)
    ops += rim
    fine = any(o["op"] == "set_refinement" for o in rim)
    return "propose_changes", {
        "purpose": f"Cut a {r:g} mm radius hole" + (" and refine the mesh" if fine else ""),
        "operations": ops, "assumptions": ["The hole rim has no load, so it is insulated."] + (
            [_GROWS] if fine else [])}


def _finer(q: str, model: dict[str, Any]) -> Call | None:
    rows = [r for r in model.get("mesh_rules") or []
            if str(r["address"]).startswith("meshrule:refinement:")]
    size = re.search(rf"toward\s*{_NUM}\s*mm", q) or re.search(rf"{_NUM}\s*mm", q)
    if not rows and size:  # no refinement yet: read where the hole is before proposing one
        hole = next((o["address"] for o in model["objects"]
                     if str(o["address"]).startswith("geometry:")
                     and str(o.get("summary")).startswith("circle")), None)
        return ("read_object", {"address": hole}) if hole else None
    if not size:
        return None
    return "propose_changes", {
        "purpose": f"Refine near {rows[0]['label']} to {size.group(1)} mm", "assumptions": [
            "Geometry, loads and the other mesh settings stay as they are."],
        "operations": [{"op": "set_refinement", "index": int(rows[0]["address"].split(":")[-1]),
                        "size_min": _q(float(size.group(1)), "mm")}]}


def _refine_hole(q: str, model: dict[str, Any], hole: dict[str, Any]) -> Call | None:
    at = {f["name"]: 1e3 * float(f["si"]) for f in hole.get("fields") or []
          if f["name"] in ("xc", "yc", "radius")}
    parts = [o["label"] for o in model["objects"] if str(o["address"]).startswith("part:")]
    if len(at) != 3 or not parts:
        return None
    ops = _rim_operations(q, parts[0], at["xc"], at["yc"], at["radius"])
    if not any(o["op"] == "set_refinement" for o in ops):
        return None
    return "propose_changes", {"purpose": f"Refine the mesh at the rim of {hole['label']}",
                               "operations": ops, "assumptions": [
        "Geometry and loads stay as they are.", _GROWS]}


def scripted_operations(question: str) -> Call | None:
    """``scripted operations: [...]`` in a question: the test names the exact proposal."""
    marker = "scripted operations:"
    at = question.lower().find(marker)
    if at < 0:
        return None
    text = question[at + len(marker):].strip()
    try:
        operations, _end = json.JSONDecoder().raw_decode(text)
    except ValueError:
        return None
    return "propose_changes", {"purpose": "Scripted change", "operations": operations}


# ------------------------------------------------------------- the drilled-joint investigation (3F)
def _error(r: dict[str, Any]) -> bool:
    return bool(r.get("error"))


def _rim(at: dict[str, float], part: str, size_min: float, size_max: float) -> dict[str, Any]:
    x, y, r = at["xc"], at["yc"], at["radius"]
    return {"op": "set_refinement", "target": {
        "name": "Rim", "part": part, "status": "exterior", "x": [x - r, x + r],
        "y": [y - r, y + r], "unit": "mm"}, "size_min": _q(size_min, "mm"),
        "size_max": _q(size_max, "mm"), "dist_min": _q(1, "mm"), "dist_max": _q(10, "mm")}


def _change(row: dict[str, Any]) -> str:
    if row.get("delta") is None:
        return f"{row['name']}: no change is stated because {row.get('reason')}"
    pct = "" if row.get("percent") is None else f" ({row['percent']:+.3g} %)"
    return (f"{row['name']}: {row['baseline']:.6g} W to {row['comparison']:.6g} W, change "
            f"{row['delta']:+.4g} W{pct}")


def investigate(q: str, names: set[Any], runs: list[tuple[str, str]],
                results: list[dict[str, Any]]) -> Call | list[Call] | str:
    """Scripted steps for "Investigate how the hole affects heat transfer ...".

    The first refinement request deliberately carries a field ThermalFEA does not know
    (``reason_note``), so that a refusal and its correction can be followed. The sizes are the
    script's own choice. This shows that the program parts work together; it is no evidence
    that a model would reason this way.
    """
    if not {"read_model", "generate_mesh"} <= names or len(runs) != 2:
        return _access_reply(results[-1]) if results else ("request_access", {
            "need": ["plan", "model", "mesh", "results"], "reason": "I need to read the model, "
            "its mesh and the stored results with and without the hole. For the effect of the "
            "hole, share both runs, the one without the hole first."})
    if not results:
        return [("read_model", {}), ("generate_mesh", {}), ("compare_results", {})]
    bad = next((r for r in results[:3] if _error(r)), None)
    if bad:
        return _failed(bad)
    model, mesh, pair = results[:3]
    parts = [o["label"] for o in model["objects"] if str(o["address"]).startswith("part:")]
    if len(results) == 3:
        hole = next((o["address"] for o in model["objects"]
                     if str(o["address"]).startswith("geometry:")
                     and str(o.get("summary")).startswith("circle")), None)
        return ("read_object", {"address": hole}) if hole else (
            "I found no hole in the model. Which feature do you mean?" + CLARIFY)
    at = {f["name"]: 1e3 * float(f["si"]) for f in results[3].get("fields") or []
          if f["name"] in ("xc", "yc", "radius")}
    rows = pair["result"]["loads"]
    propose = {"purpose": "Refine the mesh at the rim of the hole", "assumptions": [
        "Geometry, loads and the size of the rest of the mesh stay as they are."],
        "operations": [_rim(at, parts[0], 1, 5)]}
    if len(results) == 4:
        return [("suggest_plan", {
            "question": "How does the hole affect the heat transfer through the assembly, and is "
                        "the mesh fine enough to say so?",
            "quantity": "Total heat rate through the assembly [W], read at the hot side.",
            "assumptions": "Steady conduction in the plane. The rim of the hole is insulated.",
            "next_step": "Refine the mesh at the rim, solve, and compare the heat rate with the "
                         "coarse result.",
            "decision": "Which change of the heat rate between two meshes is small enough for "
                        "you?", "keep_loads": [rows[0]["name"]]}),
            ("propose_changes", {**propose, "operations": [
                {**propose["operations"][0], "reason_note": "coarse polygon at the rim"}]})]
    if len(results) == 6 and _error(results[5]):
        return "propose_changes", propose
    if results[-1].get("outcome") != "proposed_for_review":
        return _proposal_reply(results[-1])
    a, b = (rev_name(pair[k]["revision"]) for k in ("baseline", "comparison"))
    cells = (mesh.get("mesh") or {}).get("cells")
    return (
        f"Scripted offline example. Stored heat rates, {a} to {b}:\n\n"
        + "\n".join(f"- {_change(r)}" for r in rows)
        + f"\n\nThis difference holds two effects: the hole itself and the new mesh around it. "
          f"The saved mesh has {cells} elements and the rim follows the general size, so the "
          "circle is a coarse polygon. The strip between the hole and the joint is narrow, and "
          "the contact lies just behind it. One mesh does not show whether the heat rate is "
          "settled.\n\nMy first refinement request was refused because it had an unknown field. "
          "The corrected one is ready for your review: 1 mm at the rim, growing to 5 mm. Nothing "
          "is saved or solved. If you save and run it, compare the heat rate with the coarse "
          "result. How large a change is still acceptable is your decision." + ANSWER)


def after_refinement(names: set[Any], runs: list[tuple[str, str]],
                     results: list[dict[str, Any]]) -> Call | list[Call] | str:
    """Scripted reply to "What did the refinement change ...", from the two permitted runs."""
    if len(runs) != 2 or "compare_results" not in names:
        return _access_reply(results[-1]) if results else ("request_access", {
            "need": ["plan", "results"], "reason": "I need the coarse and the refined result. "
            "Earlier access ended when the revision was saved."})
    if not results:
        return "compare_results", {}
    if _error(results[0]):
        return _failed(results[0])
    rows = results[0]["result"]["loads"]
    if len(results) == 1:
        return "suggest_plan", {
            "next_step": "Halve the rim size once more and compare again. Stop when the change "
                         "is below the criterion.",
            "decision": "Is the measured change small enough, or do you want one more "
                        "refinement?", "keep_loads": [rows[0]["name"]]}
    a, b = (rev_name(results[0][k]["revision"]) for k in ("baseline", "comparison"))
    return (f"Scripted offline example. Stored heat rates, {a} to {b}:\n\n"
            + "\n".join(f"- {_change(r)}" for r in rows)
            + "\n\nOnly the mesh changed between these two runs. The change measures how much this "
              "heat rate depends on that one refinement. It does not prove that a finer mesh "
              "would give the same value, and it says nothing about local temperatures at the "
              "rim. I suggested the next step for the plan." + ANSWER)


# --------------------------------------------------- the electronics cooling investigation (3G)
_CARD = re.compile(
    rf"(metal base|ceramic substrate|component a|component b)\s+x\s*{_NUM}-{_NUM},?\s*"
    rf"y\s*{_NUM}-{_NUM}\s*mm,\s*k\s*{_NUM}(?:[^.]*?,\s*{_NUM}\s*w total)?")
_JOINT = "Ceramic/base contact"


def _coefficient(q: str, words: str) -> float | None:
    hit = re.search(rf"(?:{words})\D*?([\d,]+(?:\.\d+)?)\s*w/", q)
    return float(hit.group(1).replace(",", "")) if hit else None


def _electronics_model(q: str) -> list[dict[str, Any]] | None:
    """Operations of a model card in the question; ``None`` while a needed value is missing."""
    rows = _CARD.findall(q)
    joint, film = _coefficient(q, "contact conductance"), _coefficient(q, "coolant coefficient")
    fluid, depth = (re.search(p, q) for p in (rf"fluid\s*{_NUM}\s*°c", rf"{_NUM}\s*mm depth"))
    if len(rows) != 4 or joint is None or film is None or not fluid or not depth:
        return None
    ops: list[dict[str, Any]] = []
    loads = []
    for name, *box, k, watts in rows:
        x0, x1, y0, y1 = map(float, box)
        label = {"metal base": "Metal base", "ceramic substrate": "Ceramic substrate"}.get(
            name, f"Component {name[-1].upper()}")
        shape = label.lower().replace(" ", "_")
        ops += [{"op": "add_geometry", "kind": "rectangle", "id": shape, "fields": {
                    "x": _q(x0, "mm"), "y": _q(y0, "mm"), "width": _q(x1 - x0, "mm"),
                    "height": _q(y1 - y0, "mm")}},
                {"op": "add_material", "name": f"{label} material",
                 "fields": {"k": _q(float(k), "W/(m·K)")}},
                {"op": "add_part", "name": label, "target": {"geometry": [shape]},
                 "material": f"{label} material", "thickness": _q(float(depth.group(1)), "mm")}]
        if watts:
            loads.append({"op": "add_load", "kind": "heat_power", "name": f"Power {label[-1]}",
                          "target": {"part": label}, "fields": {"P": _q(float(watts), "W")}})
    return [*ops, *loads,
            {"op": "add_load", "kind": "convection", "name": "Coolant", "target": {
                "part": "Metal base", "status": "exterior", "y": [0, 0], "unit": "mm"},
             "fields": {"h": _q(film, "W/(m²·K)"), "T_inf": _q(float(fluid.group(1)), "degC")}},
            {"op": "add_contact", "name": _JOINT, "target": {
                "between": ["Metal base", "Ceramic substrate"]},
             "conductance": _q(joint, "W/(m²·K)")},
            {"op": "set_mesh", "fields": {"global_size": _q(1, "mm")}},
            {"op": "set_mesh_rule", "rule": "part_sizes", "target": {
                "geometry": ["ceramic_substrate", "component_a", "component_b"]},
             "size": _q(0.5, "mm")}]


def _peaks(r: dict[str, Any]) -> str:
    verdict = r.get("limits") if isinstance(r.get("limits"), dict) else {}
    states = {p["part"]: p for p in verdict.get("parts") or []}
    out = []
    for p in r["result"]["parts"]:
        judged = states.get(p["name"])
        if judged is None or not p.get("max"):
            continue
        m = judged.get("margin_K")
        out.append(f"{p['name']} {p['max']['value']:.2f} {p['max']['unit']}, " + (
            "no margin known" if m is None else f"margin {m:+.2f} K, {judged['state']}"))
    return "; ".join(out) or "no limit is shared for a part"


def _jump(r: dict[str, Any]) -> float | None:
    c = next(iter(r["result"].get("contacts") or []), None)
    means = [s["mean"]["value"] for s in c["sides"]] if c else []
    return abs(means[0] - means[1]) if len(means) == 2 else None


def electronics(q: str, names: set[Any], runs: list[tuple[str, str]],
                results: list[dict[str, Any]]) -> Call | list[Call] | str | None:
    """Scripted steps for two heated components on a cooled base.

    Its choices (an unknown field in the first proposal, a coarse first mesh, the contact as
    the first remedy) are written here. They show that the program parts work together and are
    no evidence that a model would reason this way. A remedy value always comes from the
    engineer.
    """
    if "two heat-generating components share" in q:
        return (
            "Scripted offline example. Before I can propose a model I need:\n\n"
            "- the size and place of the base, the ceramic and both components, and the depth\n"
            "- the conductivity of each part\n- the total heat of each component [W]\n"
            "- the conductance of the contact when it is good and when it has deteriorated, and "
            "whether the components are bonded\n- the coolant coefficient and temperature, and "
            "which faces are insulated\n\nI would then solve the good contact first, change only "
            "the contact for the second case, and compare the highest temperature of each "
            "component with its limit. After a remedy I would change one input only, repeat the "
            "case that decides on a finer mesh, and check that the heat balance closes. You "
            "approve each change and start each solution." + CLARIFY)
    if "model card:" in q:
        ops = _electronics_model(q)
        if ops is None:
            return ("The model card is not complete. I need the four parts, the depth, both "
                    "powers, the contact conductance, the coolant coefficient and the fluid "
                    "temperature." + CLARIFY)
        call = {"purpose": "Create the electronics model with the good contact", "assumptions": [
            "Component footprints are bonded.", "Every other outer face is insulated.",
            "The mesh sizes are my suggestion."], "operations": ops}
        if not results:
            first = {**ops[-2], "reason_note": "coarse first look"}
            return "propose_changes", {**call, "operations": [*ops[:-2], first, ops[-1]]}
        if len(results) == 1 and _error(results[0]):
            return "propose_changes", call
        return _proposal_reply(results[-1])
    value, film = _coefficient(q, "contact to|contact at"), _coefficient(q, "coolant to")
    if value is not None or film is not None:
        if results:
            return _proposal_reply(results[-1])
        ops = []
        if value is not None:
            ops.append({"op": "edit_contact", "contact": _JOINT,
                        "conductance": _q(value, "W/(m²·K)")})
        if film is not None:
            ops.append({"op": "edit_load", "load": "Coolant",
                        "fields": {"h": _q(film, "W/(m²·K)")}})
        return "propose_changes", {"purpose": "Change " + " and ".join(
            (["the contact"] if value is not None else [])
            + (["the coolant"] if film is not None else [])), "operations": ops,
            "assumptions": ["Everything else stays as it is."]}
    named = re.search(r"read run (run-[0-9a-z-]+)", q)
    if named and "read_results" in names:
        if results:
            return _failed(results[0]) if _error(results[0]) else _peaks(results[0]) + ANSWER
        return "read_results", {"run_id": named.group(1), "reading": "part_temperatures"}
    if not re.search(r"which component exceeds|compare the two remedies", q):
        return None
    if len(runs) != 2 or "compare_results" not in names:
        return _access_reply(results[-1]) if results else ("request_access", {
            "need": ["plan", "results"], "reason": "I need the limits in the study plan and the "
            "stored results of the two cases."})
    if not results:
        return [("read_results", {"run_id": rid, "reading": reading})
                for reading in ("part_temperatures", "contacts") for rid, _rev in runs] + [
                    ("compare_results", {})]
    bad = next((r for r in results if _error(r)), None)
    if bad:
        return _failed(bad)
    peaks, joints, pair = results[:2], results[2:4], results[4]
    lines = [f"- {rev_name(int(rev))}: {_peaks(r)}"
             for (_rid, rev), r in zip(runs, peaks, strict=True)]
    differs = "; ".join(pair["input_differences"]) or "no input"
    head = "Scripted offline example. Stored results:\n\n" + "\n".join(lines) + (
        f"\n\nThe two cases differ in: {differs}.")
    if "compare the two remedies" in q:
        return (head + "\n\nBoth are read with the same limits. The margin compares numbers of "
                "this model. It does not include the effort, the wear or the tolerance of either "
                "remedy. A finer mesh of the case with the smaller margin shows how firm that "
                "margin is. Which remedy to use is your decision." + ANSWER)
    jumps = [_jump(r) for r in joints]
    rows = {p["name"]: p for p in pair["result"]["parts"]}
    rise = rows.get("Component A", {}).get("delta")
    more = "" if None in (*jumps, rise) else (
        f" The mean temperature jump over the contact changed by {jumps[1] - jumps[0]:+.2f} K and "
        f"the peak of Component A by {rise:+.2f} K. The mean jump is an average over the whole "
        "interface. Under the hotter component more heat crosses each area, so its peak changes "
        "by more than the average.")
    return (head + more + "\n\nI recommend a better contact as the first remedy, because the "
            "contact is the input that changed. To check it, change only the contact, solve, and "
            "compare the peak of each component with its limit. Which conductance can you reach? "
            "I do not choose that value." + CLARIFY)


def _result_call(q: str, rid: str, two: bool) -> Call | None:
    def read(reading: str, **options: Any) -> Call:
        return "read_results", {"run_id": rid, "reading": reading,
                                **({"options": options} if options else {})}
    if "compare" in q and two:
        at = re.search(rf"\(\s*{_NUM}\s*,\s*{_NUM}\s*\)\s*mm", q)
        return "compare_results", ({"probes": [[float(at.group(1)) / 1e3,
                                                float(at.group(2)) / 1e3]]} if at else {})
    if "interface" in q or "contact" in q:
        return read("contacts")
    if "heat" in q or "balance" in q:
        return read("heat_flows")
    for word in ("stream", "network", "film", "energy"):
        if word in q:
            return read({"stream": "streams", "film": "films"}.get(word, word))
    if "minimum" in q or "maximum" in q or "hottest" in q or "times" in q:
        return read("info")
    return None


def next_step(question: str, header: str, names: set[Any], results: list[dict[str, Any]]
              ) -> Call | list[Call] | str | None:
    """The next tool call or the final reply; ``None`` leaves the turn to the plate script."""
    q = question.lower()
    scripted = scripted_operations(question)
    runs = _RUNS.findall(header)
    rid = runs[-1][0] if runs else ""
    if scripted is not None:
        return _proposal_reply(results[-1]) if results else scripted
    if re.search(r"investigate how the hole", q):
        return investigate(q, names, runs, results)
    if re.search(r"what did the refinement change", q):
        return after_refinement(names, runs, results)
    step = electronics(q, names, runs, results)
    if step is not None:
        return step
    if re.search(r"\btwo\b.*\b(rectangles|parts|blocks)\b", q):
        return _proposal_reply(results[-1]) if results else two_parts(q)
    wants_hole = "hole" in q and any(w in q for w in ("cut", "add", "drill"))
    wants_finer = "finer" in q or "refine" in q
    if wants_hole or wants_finer:
        if "read_model" not in names:
            return _access_reply(results[-1]) if results else ("request_access", {
                "need": ["model"], "reason": "To find the part and boundaries this change "
                                             "applies to, I need to read the draft model."})
        if not results:
            return "read_model", {}
        if len(results) == 1:
            if results[0].get("error"):
                return _failed(results[0])
            call = _hole(q, results[0]) if wants_hole else _finer(q, results[0])
            return call or _NO_RIM
        if len(results) == 2 and "fields" in results[1]:
            return _refine_hole(q, *results) or _NO_RIM
        return _proposal_reply(results[-1])
    if "library" in q or "conductivity of" in q:
        hit = re.search(r"(?:of|for)\s+([a-z0-9 \-]+?)(?:[?.]|$| in )", q)
        if results:
            return _library_reply(results[-1])
        return "look_up", {"library": "fluids" if "fluid" in q else "materials",
                           **({"name": hit.group(1).strip()} if hit else {})}
    if "show" in q and "read_results" not in names and "read_model" in names:
        where = re.search(r"((?:part|load|contact|geometry|material|stream|selection):[^\s?]+)",
                          question)
        if where:
            return _shown_reply(results[-1]) if results else (
                "show_in_workbench", {"address": where.group(1).rstrip(".")})
    if ("what is in" in q or "describe" in q or "missing" in q) and "read_model" in names:
        return _model_reply(results[-1]) if results else ("read_model", {})
    if ("report" in q or "export" in q) and rid:
        return _export_reply(results[-1]) if results else (
            "prepare_export", {"kind": "report_html", "run_id": rid})
    if "read_results" in names and rid:
        call = _result_call(q, rid, len(runs) == 2)
        if call is not None and "edge" not in q and "center temperature" not in q:
            return _reading_reply(call, results[-1]) if results else call
    needs = [n for n, words, tool in (
        ("mesh", ("mesh", "element"), "generate_mesh"), ("prepare", ("prepare",), "prepare_solve"),
        ("results", ("compare", "heat rate", "interface", "temperature at"), "read_results"))
        if tool not in names and any(w in q for w in words)]
    if needs and re.search(r"\b(generate|read|prepare|compare|what|how)\b", q) and (
            "No approved model" not in header) and "target" not in q:
        return _access_reply(results[-1]) if results else ("request_access", {
            "need": needs, "reason": "I need this access to do what you asked."})
    return None


# -------------------------------------------------------------------- replies from results
def _failed(r: dict[str, Any]) -> str:
    return f"ThermalFEA did not do this: {r.get('error') or r.get('error_code')}" + ANSWER


def _proposal_reply(r: dict[str, Any]) -> str:
    if r.get("outcome") != "proposed_for_review":
        return (f"I could not complete a proposal. ThermalFEA says: {r.get('error')} Nothing "
                "was recorded." + CLARIFY)
    lines = [f"- {x['label']}" for x in r["results"] if x.get("label")]
    text = ("I prepared this change for your review (offline scripted fixture). Nothing was "
            "applied, saved or solved. It creates or changes:\n\n" + "\n".join(
                dict.fromkeys(lines)))
    notes = r.get("conversions_and_defaults") or []
    if notes:
        text += "\n\nDefaults and conversions:\n\n" + "\n".join(f"- {n}" for n in notes[:8])
    errors = [i["message"] for i in r.get("issues") or [] if i["severity"] == "error"]
    if errors:
        text += "\n\nStill open:\n\n" + "\n".join(f"- {e}" for e in errors[:8])
    return text + "\n\nCheck every value, including the mesh size, before you decide." + ANSWER


def _access_reply(r: dict[str, Any]) -> str:
    if r.get("error"):
        return _failed(r)
    return "I need your permission for this. The request is shown on the page." + CLARIFY


def _library_reply(r: dict[str, Any]) -> str:
    if r.get("error"):
        return _failed(r)
    if "names" in r:
        return "The library has: " + ", ".join(str(n.get("name")) for n in r["names"]) + ANSWER
    e = r["entry"]
    return f"The built-in library has {e['name']}. Source: {e.get('reference') or 'not stated'}." \
        + ANSWER


def _shown_reply(r: dict[str, Any]) -> str:
    return _failed(r) if r.get("error") else "It is highlighted on the page." + ANSWER


def _export_reply(r: dict[str, Any]) -> str:
    return _failed(r) if r.get("error") else (
        f"The {r['summary']} is prepared. Download it with the button if you want it." + ANSWER)


def _model_reply(r: dict[str, Any]) -> str:
    if r.get("error"):
        return _failed(r)
    rows = [f"- {o['group']}: {o['label']}" + (f" ({o['summary']})" if o.get("summary") else "")
            for o in r["objects"]]
    problems = [f"- {i['message']}" for i in r["issues"] if i["severity"] == "error"]
    return ("The draft contains:\n\n" + "\n".join(rows[:40]) + "\n\n" + (
        "Open before it can be solved:\n\n" + "\n".join(problems) if problems else
        "Nothing is open.") + ANSWER)


def _reading_reply(call: Call, r: dict[str, Any]) -> str:
    if r.get("error"):
        return _failed(r)
    if call[0] == "compare_results":
        res = r["result"]
        lines = [f"Stored results, {rev_name(r['baseline']['revision'])} (baseline) and "
                 f"{rev_name(r['comparison']['revision'])}:", ""]
        rows = [("Lowest", res["min"]), ("Highest", res["max"]),
                *((f"At {p['name']}", p) for p in res["probes"]),
                *((f"Heat of {p['name']}", p) for p in res["loads"])]
        for label, row in rows:
            unit = row.get("unit") or res["unit"]
            if row.get("delta") is not None:
                lines.append(f"- {label}: {row['baseline']:.6g} to {row['comparison']:.6g} "
                             f"{unit}, change {row['delta']:+.6g}")
            elif row.get("reason"):
                lines.append(f"- {label}: no change is stated because {row['reason']}")
        return "\n".join(lines) + ANSWER
    res, reading = r["result"], call[1]["reading"]
    rev = r["source"]["revision"]
    if reading == "contacts":
        lines = []
        for c in res["contacts"]:
            sides = ", ".join(f"{s['part_name']} side {s['mean']['value']:.3f} "
                              f"{s['mean']['unit']}" for s in c["sides"])
            lines.append(f"- {c['name']}: {sides}")
        return f"Stored interface temperatures of {rev_name(rev)}:\n\n" + "\n".join(lines) + ANSWER
    if reading == "heat_flows":
        lines = [f"- {f['name']}: {f['value_W']:+.4f} W" for f in res["flows"]]
        return (f"Stored heat rates of {rev_name(rev)}, positive into the solid:\n\n"
                + "\n".join(lines) + ANSWER)
    return (f"ThermalFEA read the {reading.replace('_', ' ')} of {rev_name(rev)}. The values are "
            "in the "
            "Inspector and on the page." + ANSWER)
