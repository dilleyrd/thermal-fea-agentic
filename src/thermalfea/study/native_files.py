"""Files entering and leaving the Workbench: examples, uploads, models and study archives.

Everything uploaded is untrusted: content is checked against the extension, sizes are bounded,
paths inside a file are never followed, and stored names are chosen here. All values are SI.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import io
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import zipfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

import h5py
import numpy as np

from .. import api
from ..core.assets import ASSET_PREFIX
from ..core.errors import GeometryError, ModelError, ThermalFEAError
from ..core.units import UnitSettings
from ..geometry.gmsh_session import GmshSession
from ..geometry.importers import import_shapes
from ..model.geometry_ops import ImportFile
from ..model.model import Model
from ..model.serialize import from_json, to_json
from ..post.results import Results
from .record import _atomic_write_text

log = logging.getLogger(__name__)

MIB = 1024 * 1024
#: Largest accepted upload of each kind [bytes].
LIMITS = {
    "model": 10 * MIB,
    "results": 512 * MIB,
    "geometry": 50 * MIB,
    "study": 512 * MIB,
}
MAX_ZIP_ENTRIES = 5000
MAX_ZIP_ENTRY = 1024 * MIB
MAX_ZIP_TOTAL = 2048 * MIB
MAX_ZIP_RATIO = 200
MAX_H5_OBJECTS = 100_000
MAX_H5_DATA = 2048 * MIB

#: Path written into a model in place of a file that was not provided.
UNRESOLVED = "unresolved:"
#: Path prefix of a file carried inside a portable study archive.
IN_STUDY = "study:"
PORTABLE_SCHEMA = "thermalfea-portable/1"

_EXAMPLES = Path(__file__).resolve().parents[1] / "gui" / "examples"
_GEOMETRY_SUFFIXES = {".step": "step", ".stp": "step", ".brep": "brep", ".dxf": "dxf"}
_ASSET_ID = re.compile(r"[0-9a-f]{32}(\.tfea|\.tfea\.h5|\.step|\.brep|\.dxf|\.zip)")


# ------------------------------------------------------------------------------ examples


def examples() -> list[dict[str, str]]:
    """The shipped example models: ``id``, ``title``, ``description`` and ``file``."""
    index = json.loads((_EXAMPLES / "index.json").read_text(encoding="utf-8"))
    out = []
    for row in index:
        match = re.match(r"\s*(V-\d+)\s*(?:—|–|-)\s*(.*)", row["title"])
        ident, title = (match[1], match[2]) if match else (Path(row["file"]).stem, row["title"])
        out.append(
            {
                "id": ident,
                "title": title.rstrip("."),
                "description": row["title"],
                "file": row["file"],
            }
        )
    return out


def load_example(example_id: str) -> Model:
    """Load one example by its ``id`` (see :func:`examples`)."""
    for row in examples():
        if row["id"] == example_id:
            return api.load(_EXAMPLES / row["file"])
    raise ModelError(f"unknown example {example_id!r}; choose one from the example list")


# ---------------------------------------------------------------------- models and links


def _display_name(name: str) -> str:
    base = str(name).replace("\\", "/").rsplit("/", 1)[-1]
    return "".join(c for c in base if c.isprintable())[:200] or "file"


def _basename(path: str) -> str:
    return _display_name(path.removeprefix(UNRESOLVED))


#: In an ``assets`` folder: what the owner called each stored file (stored names are hashes).
NAMES_FILE = "names.json"


def asset_names(folder: str | Path) -> dict[str, str]:
    """The owner's file name of every asset stored in ``folder``."""
    try:
        raw = json.loads((Path(folder) / NAMES_FILE).read_text("utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: _display_name(v) for k, v in raw.items()
            if _ASSET_ID.fullmatch(k) and isinstance(v, str)}


def remember_name(folder: str | Path, asset_id: str, name: str) -> None:
    """Record what the owner calls a stored file."""
    names = asset_names(folder)
    if names.get(asset_id) != name:
        _atomic_write_text(Path(folder) / NAMES_FILE, json.dumps(
            {**names, asset_id: name}, indent=1, sort_keys=True))


def named(value: Any, names: Mapping[str, str]) -> Any:
    """``value`` with stored file names replaced by the owner's in every text."""
    if isinstance(value, str):
        for stored, name in names.items():
            value = value.replace(stored, name)
        return value
    if isinstance(value, dict):
        return {k: named(v, names) for k, v in value.items()}
    return [named(v, names) for v in value] if isinstance(value, list) else value


def _parse_model(data: bytes) -> tuple[Model, int]:
    if len(data) > LIMITS["model"]:
        raise ModelError(f"the model file is larger than {LIMITS['model'] // MIB} MiB")
    try:
        raw = json.loads(data.decode("utf-8-sig"))
        version = raw.get("schema_version") if isinstance(raw, dict) else None
        return from_json(raw), version
    except ThermalFEAError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError) as exc:
        raise ModelError(f"this is not a readable ThermalFEA model: {exc}") from None


def _external_links(model: Model) -> Iterator[tuple[str, Any, str]]:
    """``(address, owner, attribute)`` of every file the model reads."""
    for op in model.geometry:
        if isinstance(op, ImportFile):
            yield f"geometry:{op.id}", op, "path"
    initial = model.initial_condition
    if initial.kind == "from_results" and initial.results_path:
        yield "initial:settings", initial, "results_path"


def dependencies(model: Model) -> list[dict[str, Any]]:
    """Files the model needs: ``object``, ``kind``, ``file`` and ``resolved``."""
    out = []
    for address, owner, attr in _external_links(model):
        path = getattr(owner, attr)
        out.append(
            {
                "object": address,
                "kind": "geometry_file" if attr == "path" else "results_file",
                "file": _basename(path),
                "resolved": not path.startswith(UNRESOLVED) and Path(path).is_file(),
            }
        )
    return out


def read_model(data: bytes, name: str = "model.tfea") -> tuple[Model, dict[str, Any]]:
    """Read (and migrate) an uploaded model file.

    File paths stored in the upload are replaced by ``unresolved:<name>``: an uploaded file
    never makes the server read a path of its choosing. Use :func:`relink`.

    Returns
    -------
    model : Model
    source : dict
        ``name``, ``sha256`` and ``schema_version`` of the file as uploaded.
    """
    model, version = _parse_model(data)
    for _address, owner, attr in _external_links(model):
        setattr(owner, attr, UNRESOLVED + _basename(getattr(owner, attr)))
    source = {
        "name": _display_name(name),
        "sha256": hashlib.sha256(data).hexdigest(),
        "schema_version": version,
    }
    return model, source


def relink(model: Model, op_id: str, asset_path: str | Path) -> Model:
    """Return a copy of ``model`` that reads ``asset_path`` for one dependency.

    Parameters
    ----------
    model : Model
    op_id : str
        Geometry operation id, ``geometry:<id>`` or ``initial:settings``.
    asset_path : str or Path
        Stored asset (see :func:`asset_path`).
    """
    path = Path(asset_path)
    if not path.is_file():
        raise ModelError(f"the file for {op_id!r} does not exist; upload it first")
    copied = copy.deepcopy(model)
    for address, owner, attr in _external_links(copied):
        if op_id not in (address, address.partition(":")[2]):
            continue
        if attr == "path" and _GEOMETRY_SUFFIXES.get(path.suffix.lower()) != owner.format:
            raise ModelError(f"{address} needs a {owner.format} file, not {path.suffix!r}")
        if attr == "results_path":
            _open_results(path)
        setattr(owner, attr, str(path))
        return copied
    raise ModelError(f"{op_id!r} does not read a file; nothing to relink")


def _model_text(data: dict[str, Any]) -> bytes:
    return (json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _strip_folders(model: Model, names: Mapping[str, str]) -> tuple[Model, list[str]]:
    """A copy whose file references are bare file names, and a note for each."""
    copied = copy.deepcopy(model)
    notes = []
    for address, owner, attr in _external_links(copied):
        name = _basename(getattr(owner, attr))
        name = names.get(name, name)
        setattr(owner, attr, name)
        notes.append(f"{address}: put the file {name!r} beside the model; it is not embedded")
    return copied, notes


# ------------------------------------------------------------------- original (schema 1)

_V1_TOP = frozenset(
    "schema_version name analysis display_units geometry selections materials regions "
    "mesh_settings initial_condition bcs streams network enclosures contacts solution "
    "result_items".split()
)
_V1_MESH = frozenset(
    "global_size order element_shape algorithm curve_sizes point_sizes curve_divisions "
    "structured_surfaces refinements smoothing_passes".split()
)
#: Records of this application that describe intent or checking, not the solved physics.
_DROPPABLE = {
    "parts": "engineering parts (each region keeps its own name and material)",
    "parameters": "named parameters (their current values stay in the model)",
    "bindings": "parameter bindings",
    "configurations": "saved configurations",
    "template": "template information",
    "requests": "result requests",
    "criteria": "acceptance criteria",
    "expectations": "audit expectations",
    "reviews": "review records",
    "strict": "strict checking",
    "attributes": "rule-based attributes",
}


def _losses(data: dict[str, Any]) -> tuple[list[str], list[str]]:
    """``(dropped, refusals)`` for writing model JSON as schema 1."""
    dropped, refusals = [], []
    for key in sorted(set(data) - _V1_TOP):
        if not data[key]:
            continue
        if key == "attributes":
            refusals.append(
                "rule-based attributes assign properties when solving; remove them or make "
                "them ordinary loads and regions"
            )
        elif key == "parts" and all(p.get("linked") for p in data[key]):
            continue
        elif key in _DROPPABLE:
            dropped.append(_DROPPABLE[key])
        else:
            refusals.append(f"{key!r} is unknown to the original application")
    mesh = data.get("mesh_settings", {})
    for key in sorted(set(mesh) - _V1_MESH):
        if mesh[key]:
            refusals.append(
                f"mesh setting {key!r} changes the mesh and the original cannot use it; "
                "clear it first"
            )
    for name, selection in data.get("selections", {}).items():
        if selection.get("recipe"):
            refusals.append(
                f"selection {name!r} is defined by a rule; make it a picked selection first"
            )
        if selection.get("expectations"):
            dropped.append(f"checks expected of selection {name!r}")
    for contact in data.get("contacts", []):
        if contact.get("sides"):
            dropped.append(
                f"directed sides of contact {contact.get('name')!r} (the signed side-to-side "
                "heat flow is not reported)"
            )
    return dropped, refusals


def schema1_model_bytes(model: Model, names: Mapping[str, str] | None = None
                        ) -> tuple[bytes, list[str]]:
    """A schema 1 file for the original application, and what was left out of it.

    Raises
    ------
    ModelError
        If leaving something out would change the physical problem.
    """
    model, notes = _strip_folders(model, names or {})
    data = to_json(model)
    dropped, refusals = _losses(data)
    if refusals:
        raise ModelError(
            "cannot write a file for the original application: " + "; ".join(refusals)
        )
    out = {k: v for k, v in data.items() if k in _V1_TOP}
    out["schema_version"] = 1
    out["mesh_settings"] = {k: v for k, v in out["mesh_settings"].items() if k in _V1_MESH}
    for region in out["regions"]:
        region.pop("uid", None)
        region.pop("part_id", None)
    for selection in out["selections"].values():
        for key in ("uid", "recipe", "expectations"):
            selection.pop(key, None)
    for group in ("bcs", "contacts", "streams"):
        for row in out[group]:
            row.pop("uid", None)
    for contact in out["contacts"]:
        contact.pop("sides", None)
        contact.pop("legacy", None)
    dropped.append("internal object identities")
    return _model_text(out), dropped + notes


def compatible_model_bytes(model: Model, names: Mapping[str, str] | None = None
                           ) -> tuple[bytes, list[str]]:
    """The ``.tfea`` a user downloads, with everything the original reader cannot represent."""
    model, file_notes = _strip_folders(model, names or {})
    data = to_json(model)
    dropped, refusals = _losses(data)
    notes = [
        f"schema version {data['schema_version']}: the original application (schema 1) "
        "refuses this file; export the schema 1 copy for it"
    ]
    notes += [f"not represented by the original: {item}" for item in dropped]
    notes += [f"blocks a schema 1 copy: {item}" for item in refusals]
    notes.append("not represented by the original: internal object identities")
    return _model_text(data), notes + file_notes


# ------------------------------------------------------------------------ geometry preview


class _Collect(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _declared_units(path: Path, fmt: str) -> tuple[str | None, list[str]]:
    """The length unit a geometry file declares, and advice about ``scale``."""
    if fmt == "step":
        text = path.read_text("latin-1", errors="replace")
        unit = None
        if re.search(r"CONVERSION_BASED_UNIT\s*\(\s*'INCH'", text, re.I):
            unit = "in"
        elif found := re.search(r"SI_UNIT\s*\(\s*(\$|\.\w+\.)\s*,\s*\.METRE\.", text):
            unit = {"$": "m", ".MILLI.": "mm", ".CENTI.": "cm"}.get(found[1], found[1])
        return unit, [
            "STEP lengths are converted from the declared unit to millimetres when read: "
            "use scale 0.001"
        ]
    if fmt == "dxf":
        try:
            import ezdxf

            code = int(ezdxf.readfile(str(path)).header.get("$INSUNITS", 0))
        except ImportError:
            return None, ["ezdxf is not installed; DXF import is unavailable"]
        except (OSError, ValueError, ezdxf.DXFError) as exc:
            return None, [f"the drawing units could not be read: {exc}"]
        unit = {1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m"}.get(code)
        if unit is None:
            return None, ["the drawing declares no units; choose the scale to metres yourself"]
        scale = {"in": 0.0254, "ft": 0.3048, "mm": 0.001, "cm": 0.01, "m": 1.0}[unit]
        return unit, [f"the drawing declares {unit}: use scale {scale:g}"]
    return None, ["BREP files carry no units; choose the scale to metres yourself"]


def _unused_entities(path: Path, fmt: str) -> list[str]:
    """Free curves and points of a STEP or BREP file, which the importer leaves out."""
    session = GmshSession.get()
    with session.fresh_model(session.next_model_name("preview-free")) as gm:
        gm.model.occ.importShapes(str(path), highestDimOnly=False, format=fmt)
        gm.model.occ.synchronize()
        free = [
            sum(1 for _d, tag in gm.model.getEntities(dim)
                if not len(gm.model.getAdjacencies(dim, tag)[0]))
            for dim in (1, 0)
        ]
    return [
        f"{n} free {what} not part of any surface will be ignored"
        for n, what in zip(free, ("curve(s)", "point(s)"), strict=True)
        if n
    ]


_MAX_OUTLINE = 2000


def geometry_preview(path: str | Path, format: str, scale: float = 1.0) -> dict[str, Any]:
    """What the native importer makes of a STEP, BREP or DXF file.

    Building the preview replaces the process's gmsh model, so earlier ``BuiltGeometry``
    objects become stale.

    Returns
    -------
    dict
        ``ok``, ``error``, ``format``, ``scale``, ``counts`` (surfaces, curves, points),
        ``bbox_m`` ([x0, y0, x1, y1] or None), ``plane_ok`` (None if unknown),
        ``declared_unit``, ``warnings``, and ``curves`` (outline points [m]) when read.
    """
    path = Path(path)
    unit, warnings = _declared_units(path, format)
    out: dict[str, Any] = {
        "ok": False,
        "error": None,
        "format": format,
        "scale": float(scale),
        "counts": {"surfaces": 0, "curves": 0, "points": 0},
        "bbox_m": None,
        "plane_ok": None,
        "declared_unit": unit,
        "warnings": warnings,
    }
    collect = _Collect()
    logger = logging.getLogger("thermalfea.geometry")
    logger.addHandler(collect)
    session = GmshSession.get()
    try:
        outline: list[list[list[float]]] = []
        with session.fresh_model(session.next_model_name("preview")) as gm:
            shapes = import_shapes(gm.model.occ, str(path), format, float(scale))
            gm.model.occ.synchronize()
            boundary = gm.model.getBoundary(shapes, combined=False, oriented=False)
            curves = sorted({(d, abs(t)) for d, t in boundary})
            extents = []
            for n, (d, t) in enumerate(curves):
                lo, hi = (v[0] for v in gm.model.getParametrizationBounds(d, t))
                # the kernel's own box is loose for splines: take the extent of the curve itself
                xyz = np.reshape(gm.model.getValue(d, t, np.linspace(lo, hi, 193)), (-1, 3))
                extents += [xyz.min(axis=0), xyz.max(axis=0)]
                if n < _MAX_OUTLINE:
                    outline.append(xyz[::8, :2].tolist())
            points = {
                t for c in curves for _d, t in gm.model.getBoundary([c], False, False)
            }
        out["counts"] = {"surfaces": len(shapes), "curves": len(curves), "points": len(points)}
        low, high = np.min(extents, axis=0), np.max(extents, axis=0)
        out["bbox_m"] = [float(v) for v in (*low[:2], *high[:2])]
        out["curves"] = outline
        if len(curves) > _MAX_OUTLINE:
            warnings.append(f"The outline shows {_MAX_OUTLINE} of {len(curves)} curves; the "
                            "import keeps all of them.")
        out["ok"] = out["plane_ok"] = True
        if format != "dxf":
            warnings += _unused_entities(path, format)
    except Exception as exc:  # gmsh and ezdxf raise many types on a damaged file
        out["error"] = str(exc) if isinstance(exc, GeometryError) else f"cannot read: {exc}"
        if "plane z = 0" in out["error"]:
            out["plane_ok"] = False
    finally:
        logger.removeHandler(collect)
    warnings += collect.messages
    return out


# ------------------------------------------------------------------------------- uploads


def _check_h5(path: Path) -> None:
    """Refuse HDF5 files that reach outside themselves or expand without bound."""
    count = 0
    size = 0
    with h5py.File(path, "r") as f:
        stack = [f["/"]]
        seen = set()
        while stack:
            group = stack.pop()
            for key in group:
                count += 1
                if count > MAX_H5_OBJECTS:
                    raise ModelError("the results file has too many objects")
                if not isinstance(group.get(key, getlink=True), h5py.HardLink):
                    raise ModelError("the results file contains links; it is refused")
                item = group[key]
                if isinstance(item, h5py.Group):
                    if item.id not in seen:
                        seen.add(item.id)
                        stack.append(item)
                elif isinstance(item, h5py.Dataset):
                    if item.external or item.is_virtual:
                        raise ModelError("the results file reads other files; it is refused")
                    size += item.size * item.dtype.itemsize
                    if size > MAX_H5_DATA:
                        raise ModelError("the results data are too large")


def _open_results(path: Path) -> Results:
    try:
        _check_h5(path)
        results = Results(path)
        _ = results.n_steps, results.mesh.n_nodes
    except ThermalFEAError:
        raise
    except Exception as exc:  # h5py raises several types on damaged files
        raise ModelError(f"not a readable ThermalFEA results file: {exc}") from None
    return results


def _sniff(name: str, data: bytes) -> tuple[str, str]:
    """``(kind, stored suffix)`` from the extension, confirmed by the content."""
    lower = name.lower()
    head = data[:4096]
    if lower.endswith(".h5"):
        kind, suffix, ok = "results", ".tfea.h5", head.startswith(b"\x89HDF\r\n\x1a\n")
    elif lower.endswith(".tfea"):
        kind, suffix, ok = "model", ".tfea", head.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"{")
    elif lower.endswith(".zip"):
        kind, suffix, ok = "study", ".zip", head.startswith(b"PK\x03\x04")
    elif Path(lower).suffix in _GEOMETRY_SUFFIXES:
        fmt = _GEOMETRY_SUFFIXES[Path(lower).suffix]
        kind, suffix = "geometry", f".{fmt}"
        if fmt == "step":
            ok = head.lstrip().startswith(b"ISO-10303-21")
        elif fmt == "brep":
            ok = b"CASCADE Topology" in head or head.lstrip().startswith(b"DBRep_DrawableShape")
        else:
            ok = head.startswith(b"AutoCAD Binary DXF") or b"SECTION" in head
    else:
        raise ModelError(
            f"{name!r}: upload a .tfea, .tfea.h5, .step, .stp, .brep, .dxf or study .zip file"
        )
    if not ok:
        raise ModelError(f"{name!r}: the content is not what its extension says")
    if len(data) > LIMITS[kind]:
        raise ModelError(f"{name!r} is larger than the {LIMITS[kind] // MIB} MiB limit")
    return kind, suffix


def _model_summary(model: Model, version: int | None) -> dict[str, Any]:
    return {
        "title": model.name,
        "schema_version": version,
        "analysis": model.analysis,
        "counts": {
            "geometry": len(model.geometry),
            "selections": len(model.selections),
            "materials": len(model.materials),
            "regions": len(model.regions),
            "bcs": len(model.bcs),
            "contacts": len(model.contacts),
            "streams": len(model.streams),
        },
        "unit_hints": dataclasses.asdict(model.display_units),
        "dependencies": [d for d in dependencies(model) if not d["resolved"]],
    }


def inspect_upload(name: str, data: bytes, workdir: str | Path) -> dict[str, Any]:
    """Validate an uploaded file and store it under a name chosen by the server.

    Parameters
    ----------
    name : str
        Client file name (only its extension and base name are used).
    data : bytes
        File content.
    workdir : str or Path
        Asset folder.

    Returns
    -------
    dict
        ``asset_id``, ``kind`` (model, results, geometry or study), ``name``, ``sha256``,
        ``bytes``, ``summary`` (``title``, ``schema_version``, ``counts``, ``unit_hints``,
        ``dependencies`` missing) and ``warnings``.
    """
    name = _display_name(name)
    kind, suffix = _sniff(name, data)
    sha = hashlib.sha256(data).hexdigest()
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(suffix=suffix, dir=workdir)
    temporary = Path(temp)
    warnings: list[str] = []
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        summary: dict[str, Any] = {
            "title": name,
            "schema_version": None,
            "counts": {},
            "unit_hints": {},
            "dependencies": [],
        }
        if kind == "model":
            model, source = read_model(data, name)
            summary.update(_model_summary(model, source["schema_version"]))
        elif kind == "results":
            results = _open_results(temporary)
            try:
                if results.model is not None:
                    summary.update(
                        title=results.model.name,
                        unit_hints=dataclasses.asdict(results.model.display_units),
                    )
            except (ThermalFEAError, ValueError, TypeError, KeyError) as exc:
                warnings.append(f"the model stored in the results cannot be read: {exc}")
            summary["schema_version"] = results.meta["schema_version"]
            summary["counts"] = {
                "nodes": results.mesh.n_nodes,
                "elements": results.mesh.n_elements,
                "steps": results.n_steps,
            }
            if results.status != "complete":
                warnings.append(f"run status is {results.status!r}")
        elif kind == "geometry":
            preview = geometry_preview(temporary, suffix[1:], 1.0)
            if preview["error"]:  # name the owner's file, not the server's temporary copy
                preview["error"] = preview["error"].replace(temporary.name, name)
            preview["warnings"] = [w.replace(temporary.name, name) for w in preview["warnings"]]
            if not preview["ok"] and preview["plane_ok"] is None:
                raise ModelError(f"{name!r}: {preview['error']}")
            summary["counts"] = preview["counts"]
            summary["unit_hints"] = {
                "declared": preview["declared_unit"],
                "bbox_unscaled": preview["bbox_m"],
            }
            warnings += preview["warnings"]
            if preview["error"]:
                warnings.append(preview["error"])
        else:
            manifest, entries = _check_zip(data)
            summary.update(
                title=str(manifest.get("title", name))[:200],
                schema_version=manifest["schema"],
                counts={
                    "files": len(entries),
                    "models": sum(n.startswith("models/") for n in entries),
                    "results": sum(n.endswith(".h5") for n in entries),
                },
                dependencies=list(manifest.get("missing_assets", [])),
            )
        stored = sha[:32] + suffix
        known = (workdir / stored).is_file()
        os.replace(temporary, workdir / stored)
        try:
            remember_name(workdir, stored, name)
        except OSError:
            if not known:  # an upload is kept with its name or not at all
                (workdir / stored).unlink(missing_ok=True)
            raise
    finally:
        temporary.unlink(missing_ok=True)
    return {
        "asset_id": stored,
        "kind": kind,
        "name": name,
        "sha256": sha,
        "bytes": len(data),
        "summary": summary,
        "warnings": warnings,
    }


def asset_path(workdir: str | Path, asset_id: str) -> Path:
    """The stored file of an ``asset_id`` returned by :func:`inspect_upload`."""
    if not _ASSET_ID.fullmatch(asset_id):
        raise ModelError("unknown asset id")
    path = Path(workdir) / asset_id
    if not path.is_file():
        raise ModelError("the asset is no longer stored; upload it again")
    return path


# ------------------------------------------------------------------------ portable study

_SEG = r"[A-Za-z0-9_][A-Za-z0-9_.\- ]{0,120}"
_ALLOWED = re.compile(
    rf"(study\.json|draft\.json|views\.json|models/{_SEG}\.tfea"
    rf"|runs/{_SEG}/(case\.tfea|status\.json|{_SEG}\.h5)"
    rf"|reports(/{_SEG}){{1,3}}|assets(/{_SEG}){{1,3}})"
)
#: Files a model can refer to; nothing else travels under ``assets/``.
_ASSET_SUFFIXES = {".step", ".stp", ".brep", ".dxf", ".h5", ".tfea"}
_REPORT_SUFFIXES = {".md", ".csv", ".json", ".txt", ".png", ".svg", ".html"}
#: Manifest fields that confer authority or describe a provider; never carried between machines.
_AUTHORITY = {"envelopes": [], "approvals": [], "budget": {}, "context_attachments": []}
_SECRET_KEY = re.compile(r"lease|grant|secret|api_?key|password|(^|_)token$", re.I)
_ABSOLUTE = re.compile(
    r"""(?<![A-Za-z0-9])(?:[A-Za-z]:[\\/]|\\\\)[^"'<>|*?\r\n]+"""
    r"""|^/(?!/)[^"'<>\r\n]+/[^"'<>\r\n]*"""
    r"""|(?<![\w.^)/])/(?:home|Users|tmp|var|mnt|opt|private)/[^\s"'<>]+"""
)


def _scrub_text(text: str) -> str:
    return _ABSOLUTE.sub(lambda m: _basename(m[0].rstrip("\\/ ")), text)


def _scrub(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            _scrub_text(k): _scrub(v) for k, v in value.items() if not _SECRET_KEY.search(k)
        }
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return _scrub_text(value) if isinstance(value, str) else value


def _clean_manifest(data: dict[str, Any]) -> dict[str, Any]:
    data = _scrub(data)
    data.update(copy.deepcopy(_AUTHORITY))
    data["provider"] = {"enabled": False, "name": None, "model": None, "scope": None,
                        "remote_authorized": False, "calls": []}
    return data


class _Assets:
    """Rewrites the file references of exported models and collects the files."""

    def __init__(self, study: Path, roots: Sequence[Path]) -> None:
        self.study = study
        self.roots = [study, *roots]
        self.files: dict[str, Path] = {}
        self.missing: set[str] = set()

    def reference(self, path: str) -> str:
        if path.startswith((UNRESOLVED, IN_STUDY)):
            return path
        if path.startswith(ASSET_PREFIX) and _ALLOWED.fullmatch(path) and (
                self.study / path).is_file():
            self.files[path] = self.study / path  # already portable: the saved model stays equal
            return path
        source = Path(path)
        source = source if source.is_absolute() else self.study / source
        real = source.resolve()
        if source.is_file() and any(real.is_relative_to(r.resolve()) for r in self.roots):
            digest = hashlib.sha256(real.read_bytes()).hexdigest()[:16]
            arc = f"assets/{digest}/{real.name}"
            if _ALLOWED.fullmatch(arc):
                self.files[arc] = real
                return IN_STUDY + arc
        self.missing.add(_basename(path))
        return UNRESOLVED + _basename(path)

    def model(self, data: dict[str, Any]) -> dict[str, Any]:
        for op in data.get("geometry", []):
            if op.get("type") == "import_file":
                op["path"] = self.reference(op["path"])
        initial = data.get("initial_condition") or {}
        if initial.get("results_path"):
            initial["results_path"] = self.reference(initial["results_path"])
        return _scrub(data)


def _copy_results(source: Path, target: Path, assets: _Assets) -> None:
    """Rewrite a results file so that its stored JSON holds no paths."""
    with h5py.File(source, "r") as old, h5py.File(target, "w") as new:
        new.attrs.update(old.attrs)
        for key in old:
            if key != "meta":
                old.copy(key, new)
        meta = new.create_group("meta")
        for key, value in old["meta"].attrs.items():
            if key == "model" and value:
                value = json.dumps(assets.model(json.loads(value)))
            elif isinstance(value, str) and value.startswith(("{", "[")):
                value = json.dumps(_scrub(json.loads(value)))
            elif isinstance(value, str):
                value = _scrub_text(value)
            meta.attrs[key] = value
        for key in old["meta"]:
            old["meta"].copy(key, meta)


def export_portable(
    study_dir: str | Path,
    out_zip: str | Path,
    *,
    include_results: bool,
    asset_roots: Sequence[str | Path] = (),
) -> dict[str, Any]:
    """Write a study as a self-contained archive without paths, locks or grants.

    Parameters
    ----------
    study_dir : str or Path
        A ``.tfstudy`` folder.
    out_zip : str or Path
        Archive to write (replaced if present).
    include_results : bool
        Include the ``.h5`` results of the runs.
    asset_roots : sequence of str or Path
        Folders outside the study whose referenced files may be packed.

    Returns
    -------
    dict
        The archive manifest (``entries`` name -> sha256, ``missing_assets``).
    """
    study = Path(study_dir)
    if not (study / "study.json").is_file():
        raise ModelError("there is no study to export in that folder")
    assets = _Assets(study, [Path(r) for r in asset_roots])
    entries: dict[str, str] = {}
    title = "Study"
    out_zip = Path(out_zip)
    partial = out_zip.with_name(out_zip.name + ".tmp")
    try:
        with (
            tempfile.TemporaryDirectory() as scratch,
            zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive,
        ):

            def add(name: str, data: bytes) -> None:
                entries[name] = hashlib.sha256(data).hexdigest()
                archive.writestr(name, data)

            for path in sorted(study.rglob("*")):
                name = path.relative_to(study).as_posix()
                if path.is_symlink() or not path.is_file() or not _ALLOWED.fullmatch(name):
                    continue
                if not path.resolve().is_relative_to(study.resolve()):
                    continue
                suffix = path.suffix.lower()
                if name == f"assets/{NAMES_FILE}":
                    add(name, json.dumps(asset_names(path.parent), sort_keys=True).encode("utf-8"))
                elif name.startswith("assets/"):
                    if suffix in _ASSET_SUFFIXES:
                        assets.files[name] = path
                elif suffix == ".h5":
                    if include_results:
                        target = Path(scratch) / "results.h5"
                        _copy_results(path, target, assets)
                        add(name, target.read_bytes())
                elif name.startswith("reports/"):
                    if suffix not in _REPORT_SUFFIXES:
                        continue
                    data = path.read_bytes()
                    if suffix != ".png":
                        data = _scrub_text(data.decode("utf-8", "replace")).encode("utf-8")
                    add(name, data)
                else:
                    raw = json.loads(path.read_text("utf-8"))
                    if name == "study.json":
                        raw = _clean_manifest(raw)
                        title = str(raw.get("title", title))
                    elif suffix == ".tfea":
                        raw = assets.model(raw)
                    elif name == "draft.json":
                        for key in ("model", "base"):
                            if isinstance(raw.get(key), dict):
                                raw[key] = assets.model(raw[key])
                        raw = _scrub(raw)
                    else:
                        raw = _scrub(raw)
                    add(name, json.dumps(raw, indent=1, sort_keys=True).encode("utf-8"))
            for name, source in sorted(assets.files.items()):
                add(name, source.read_bytes())
            manifest = {
                "schema": PORTABLE_SCHEMA,
                "title": title,
                "include_results": include_results,
                "entries": entries,
                "missing_assets": sorted(assets.missing),
            }
            archive.writestr("manifest.json", json.dumps(manifest, indent=1, sort_keys=True))
        os.replace(partial, out_zip)
    finally:
        partial.unlink(missing_ok=True)
    return manifest


def _read_entry(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """One entry, never expanding past its declared (already bounded) size."""
    with archive.open(info) as stream:
        data = stream.read(info.file_size + 1)
    if len(data) != info.file_size:
        raise ModelError(f"archive entry {info.filename!r} does not have its declared size")
    return data


def _safe_name(name: str) -> bool:
    parts = PurePosixPath(name).parts
    reserved = re.compile(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?")
    return (
        bool(_ALLOWED.fullmatch(name))
        and (parts[0] != "assets" or Path(name).suffix.lower() in _ASSET_SUFFIXES
             or name == f"assets/{NAMES_FILE}")
        and "/".join(parts) == name
        and not any(p.endswith((".", " ")) or reserved.fullmatch(p) for p in parts)
    )


def _check_zip(data: bytes) -> tuple[dict[str, Any], dict[str, zipfile.ZipInfo]]:
    """Validate names, types, sizes and hashes of a portable archive without extracting it."""
    if len(data) > LIMITS["study"]:
        raise ModelError(f"the archive is larger than {LIMITS['study'] // MIB} MiB")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise ModelError("the archive has too many entries")
            seen: set[str] = set()
            entries: dict[str, zipfile.ZipInfo] = {}
            total = 0
            for info in infos:
                name = info.orig_filename
                if name.casefold() in seen:
                    raise ModelError(f"the archive holds {name!r} twice")
                seen.add(name.casefold())
                if stat.S_ISLNK(info.external_attr >> 16) or info.flag_bits & 1:
                    raise ModelError(f"archive entry {name!r} is a link or encrypted")
                if name != "manifest.json" and not _safe_name(name):
                    raise ModelError(f"archive entry {name!r} is not an allowed study file")
                total += info.file_size
                if (
                    info.file_size > MAX_ZIP_ENTRY
                    or total > MAX_ZIP_TOTAL
                    or (info.file_size > MIB
                        and info.file_size > MAX_ZIP_RATIO * max(info.compress_size, 1))
                ):
                    raise ModelError("the archive expands to more than is allowed")
                entries[name] = info
            listing = entries.pop("manifest.json", None)
            if listing is None or listing.file_size > LIMITS["model"]:
                raise ModelError("the archive has no readable manifest.json")
            manifest = json.loads(_read_entry(archive, listing))
            if not isinstance(manifest, dict) or manifest.get("schema") != PORTABLE_SCHEMA:
                raise ModelError("this is not a ThermalFEA portable study archive")
            hashes = manifest.get("entries")
            if not isinstance(hashes, dict) or set(hashes) != set(entries):
                raise ModelError("the archive content does not match its manifest")
            if "study.json" not in entries:
                raise ModelError("the archive has no study.json")
            for name, info in entries.items():
                if hashlib.sha256(_read_entry(archive, info)).hexdigest() != hashes[name]:
                    raise ModelError(f"archive entry {name!r} is damaged (hash mismatch)")
    except (zipfile.BadZipFile, ValueError, NotImplementedError, RecursionError) as exc:
        raise ModelError(f"the archive cannot be read: {exc}") from None
    return manifest, entries


def _restore_model(data: dict[str, Any], dest: Path, files: set[str]) -> dict[str, Any]:
    """Point the file references of an imported model into ``dest`` or mark them missing."""

    def place(path: str) -> str:
        rel = path.removeprefix(IN_STUDY)
        if path.startswith(IN_STUDY) and rel in files and rel.startswith("assets/"):
            return str(dest / rel)
        if path.startswith(ASSET_PREFIX) and path in files:
            return path
        return UNRESOLVED + _basename(path)

    for op in data.get("geometry", []):
        if op.get("type") == "import_file":
            op["path"] = place(str(op.get("path", "")))
    initial = data.get("initial_condition") or {}
    if initial.get("results_path"):
        initial["results_path"] = place(str(initial["results_path"]))
    return data


def _check_study(data: dict[str, Any]) -> None:
    """Refuse a manifest whose run records would lead outside the study folder."""
    if data.get("schema") != "thermalfea-study/1":
        raise ModelError("the archive holds an unsupported study format")
    plain = re.compile(_SEG)
    for key, run in (data.get("runs") or {}).items():
        names = [key, run.get("run_id", key), run.get("results") or "case.tfea.h5"]
        if not all(isinstance(n, str) and plain.fullmatch(n) for n in names):
            raise ModelError("a run record in the study has an unsafe name")


def import_portable(zip_bytes: bytes, dest_dir: str | Path, *,
                    adopt: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Check a portable study archive and unpack it into a new folder.

    Approvals, solve envelopes, budgets and provider settings are never imported. ``adopt`` may
    edit the manifest before the folder gets its final name, so the copy appears complete or
    not at all.

    Returns
    -------
    dict
        ``path`` (the study folder), ``title``, ``files``, ``missing_assets``.
    """
    dest = Path(dest_dir).resolve()
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise ModelError(f"{dest.name!r} already exists; import into a new folder")
    manifest, entries = _check_zip(zip_bytes)
    dest.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".import-", dir=dest.parent))
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            for name, info in entries.items():
                data = _read_entry(archive, info)
                target = stage / name
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if name == "study.json":
                        raw = _clean_manifest(json.loads(data))
                        _check_study(raw)
                        if adopt is not None:
                            adopt(raw)
                        data = json.dumps(raw, indent=2, sort_keys=True).encode("utf-8")
                    elif name.endswith(".tfea") and not name.startswith("assets/"):
                        raw = _restore_model(json.loads(data), dest, set(entries))
                        data = json.dumps(raw, indent=1, sort_keys=True).encode("utf-8")
                    elif name == "draft.json":
                        raw = json.loads(data)
                        for key in ("model", "base"):
                            if isinstance(raw.get(key), dict):
                                raw[key] = _restore_model(raw[key], dest, set(entries))
                        data = json.dumps(raw, indent=1, sort_keys=True).encode("utf-8")
                    elif name == "views.json":  # units, named plots and load groups, nothing else
                        raw = json.loads(data)
                        UnitSettings(**raw.get("units", {}))
                        plots = [{k: p[k] for k in ("name", "kind", "settings")}
                                 for p in raw.get("plots", [])]
                        groups = [{"name": str(g["name"])[:80], "loads": [
                            str(u)[:80] for u in g["loads"]]} for g in raw.get("load_groups", [])]
                        data = json.dumps({"units": raw.get("units", {}), "plots": plots,
                                           "load_groups": groups},
                                          indent=1, sort_keys=True).encode("utf-8")
                except (ValueError, TypeError, AttributeError, KeyError) as exc:
                    raise ModelError(f"archive entry {name!r} is not valid: {exc}") from None
                target.write_bytes(data)
                if name.endswith(".h5"):
                    _open_results(target)
        for sub in ("models", "runs", "reports"):
            (stage / sub).mkdir(exist_ok=True)
        if dest.exists():
            dest.rmdir()
        os.replace(stage, dest)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return {
        "path": str(dest),
        "title": str(manifest.get("title", ""))[:200],
        "files": len(entries),
        "missing_assets": list(manifest.get("missing_assets", [])),
    }
