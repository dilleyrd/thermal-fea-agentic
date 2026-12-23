"""Do the per-step datasets of a results file agree on how many steps are stored?

``ResultsWriter`` extends every per-step dataset together, so in a file it wrote they all have
the same length, also after a cancellation or a continuation (values that do not exist yet are
stored as NaN, never left out). Any other length is damage: a shorter history would otherwise be
read as if its last value belonged to the last time. Only shapes are read here.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import h5py

from ..core.errors import ModelError
from .results_writer import ENERGY_COLUMNS, STATIC_FLUID

#: Datasets every file has; together they decide how many steps the file holds.
CORE = ("steps/time", "steps/dt", "steps/iterations", "steps/converged", "steps/energy",
        "steps/fields/T")


def step_lengths(f: h5py.File) -> dict[str, int]:
    """Stored steps of every per-step dataset by path; named ones carry their name."""
    out = {name: int(f[name].shape[0]) for name in CORE if name in f}
    for key, ds in f["steps/fields"].items():
        out.setdefault(f"steps/fields/{key}", int(ds.shape[0]))
    for group in ("reactions", "terms"):
        for key, ds in (f[group].items() if group in f else ()):
            out[f"{group}/{key} ({ds.attrs.get('name', '')})"] = int(ds.shape[0])
    for key, stream in (f["fluid"].items() if "fluid" in f else ()):
        for name, ds in stream.items():
            if name not in STATIC_FLUID:
                label = f"fluid/{key}/{name} ({stream.attrs.get('name', '')})"
                out[label] = int(ds.shape[0]) if ds.shape else 0
    return out


def step_count(lengths: dict[str, int]) -> int:
    """The number of steps most of the core datasets agree on (0 for none)."""
    counts = Counter(lengths[name] for name in CORE if name in lengths)
    return max(counts, key=lambda n: (counts[n], n)) if counts else 0


def alignment_problems(f: h5py.File) -> list[str]:
    """Every dataset whose stored steps disagree with the file, with both counts."""
    lengths = step_lengths(f)
    expected = step_count(lengths)
    out = [f"{name} is missing" for name in CORE if name not in lengths]
    out += [f"{name} holds {n} step(s), {expected} expected"
            for name, n in lengths.items() if n != expected]
    if "steps/energy" in lengths:
        ds = f["steps/energy"]
        columns = [str(c) for c in ds.attrs.get("columns", [])]
        if len(ds.shape) != 2 or ds.shape[1] != len(columns):
            out.append(f"steps/energy has shape {tuple(ds.shape)} for {len(columns)} named "
                       "columns")
        elif missing := [c for c in ENERGY_COLUMNS if c not in columns]:
            out.append(f"steps/energy has no column {', '.join(missing)}")
    return out


def require_aligned(path: str | Path) -> None:
    """Refuse a results file whose per-step datasets disagree.

    Raises
    ------
    ModelError
        Naming each dataset with its actual and expected number of steps.
    """
    with h5py.File(path, "r") as f:
        problems = alignment_problems(f)
    if problems:
        raise ModelError("the stored steps do not agree: " + "; ".join(problems))
