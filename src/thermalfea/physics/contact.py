"""Thermal contact resistance across an interface (Theory §11).

Along a contact curve the mesh has duplicated nodes, one set per side
(:mod:`thermalfea.core.contact_split`). For each pair of matching edge elements with
contact conductance ``h_c`` [W/(m^2 K)] the term adds, over the 2n interface DOFs
``[side A; side B]``,

    K_c = sum_gp h_c g |J_s| w [[N^T N, -N^T N], [-N^T N, N^T N]].

Side A is the side of the lower region id (the parent element of the interface facets);
the geometry factor ``g`` is taken there.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
from numpy import ndarray

from ..core.errors import ModelError
from ..model.bcs import Contact
from ..solver.assembler import Assembler
from ..solver.terms import BaseTerm, State
from .batches import FIELD, FacetBatch, facet_batches
from .evaluate import at_points, interpolate

if TYPE_CHECKING:
    from ..solver.problem import CompiledProblem

#: Key of ``CompiledProblem.cache`` holding the partner arrays of the opened interfaces
#: (entity tag -> far-side node of every near-side node), set by the compiler.
PARTNERS = "contact_partners"
#: ``problem.cache`` key of the node origin of an opened mesh (``SplitMesh.origin``): for
#: every node, the node of the unopened mesh it was copied from.
ORIGIN = "contact_origin"


class ContactTerm(BaseTerm):
    """Contact conductance on the interface curves of one :class:`Contact`.

    Parameters
    ----------
    contact : Contact
        ``conductance`` [W/(m^2 K)] may depend on time and position, not on temperature
        (Theory §11 does not say which side's temperature would apply).
    """

    symmetric = True
    is_linear = True

    def __init__(self, contact: Contact) -> None:
        super().__init__(contact.name)
        if contact.conductance.depends_on_T:
            raise ModelError(
                f"contact {contact.name!r}: the conductance cannot depend on temperature; "
                "give a constant or a function of time and position"
            )
        self.contact = contact
        self.selection = contact.selection
        self.h = contact.conductance
        self.is_time_dependent = contact.conductance.depends_on_time
        self._sides: list[tuple[FacetBatch, ndarray]] = []
        self._batch_signs: list[float] = []
        self._resolved_sides: tuple[str, str] | None = None
        self._observed_pairs: list[tuple[int, int]] = []

    def _region_to_part(self, problem: CompiledProblem) -> dict[int, str]:
        model = problem.model
        if model is None:
            return {}
        by_sel = {r.selection: r.part_id for r in model.regions if r.part_id}
        out: dict[int, str] = {}
        for rid, rdata in problem.regions.items():
            if rdata.name in by_sel:
                out[int(rid)] = by_sel[rdata.name]
        return out

    def setup(self, problem: CompiledProblem) -> None:
        """Pair the facets of the contact curves with the DOFs on the far side."""
        mesh = problem.mesh
        _, tags = problem.selection_tags(self.selection, (mesh.dim - 1,))
        partners = problem.cache.get(PARTNERS, {})
        # Build elem_id -> region and node -> regions maps to identify both sides independently.
        max_eid = max((int(b.elem_ids.max()) for b in mesh.blocks if b.elem_ids.size), default=-1)
        elem_region = np.full(max_eid + 1, -1, dtype=int)
        node_regions: dict[int, set[int]] = {}
        for block in mesh.blocks:
            elem_region[block.elem_ids] = block.region
            for row, reg in zip(block.conn, block.region, strict=True):
                r_int = int(reg)
                for n in row:
                    node_regions.setdefault(int(n), set()).add(r_int)
        reg_part = self._region_to_part(problem)

        self._sides = []
        self._observed_pairs = []
        raw_part_pairs: list[tuple[str | None, str | None]] = []
        for tag in tags:
            partner = partners.get(int(tag))
            if partner is None:
                raise ModelError(
                    f"the mesh was not opened along curve {tag} (contact interfaces are "
                    "opened by the compiler)"
                )
            for batch in facet_batches(problem, [tag]):
                far = partner[batch.conn]
                if np.any(far < 0):
                    raise ModelError(f"curve {tag} has facets without a far side")
                near_candidates = set.intersection(
                    *(node_regions.get(int(n), set()) for n in batch.conn[0])
                )
                near_reg = next(iter(near_candidates), -1)
                far_candidates = set.intersection(
                    *(node_regions.get(int(n), set()) for n in far[0])
                )
                far_reg = next(iter(far_candidates), -1)
                self._observed_pairs.append((near_reg, far_reg))
                raw_part_pairs.append((reg_part.get(near_reg), reg_part.get(far_reg)))
                self._sides.append((batch, problem.dofs.node_dofs(FIELD, far)))
        if not self._sides:
            raise ModelError(f"selection {self.selection!r} contains no element edges")

        # Determine reproducible directed reporting pair [side_a, side_b].
        self._resolved_sides = None
        self._batch_signs = []
        if len(self.contact.sides) == 2 and self.contact.sides[0] != self.contact.sides[1]:
            self._resolved_sides = (self.contact.sides[0], self.contact.sides[1])
        else:
            valid = {(a, b) for a, b in raw_part_pairs if a and b and a != b}
            unique_parts = sorted({p for pair in valid for p in pair})
            if len(unique_parts) == 2:
                self._resolved_sides = (unique_parts[0], unique_parts[1])

        if self._resolved_sides is not None:
            sa, sb = self._resolved_sides
            for pa, pb in raw_part_pairs:
                if (pa, pb) == (sa, sb):
                    self._batch_signs.append(1.0)
                elif (pa, pb) == (sb, sa):
                    self._batch_signs.append(-1.0)
                else:
                    # Fallback if part IDs don't match cleanly
                    self._resolved_sides = None
                    self._batch_signs = []
                    break

    def association(self) -> dict[str, object] | None:
        """Direction evidence stored in results metadata for F12/F22."""
        if self._resolved_sides is None:
            return None
        signs = set(self._batch_signs)
        single_sign = int(next(iter(signs))) if len(signs) == 1 else None
        return {
            "sides": list(self._resolved_sides),
            "sign": single_sign,
            "mixed_orientation": len(signs) > 1,
            "region_pairs": [list(p) for p in self._observed_pairs],
        }

    def _weight(self, s: State, batch: FacetBatch) -> ndarray:
        """``h_c g |J_s| w`` at the integration points [W/K], shape (f, gp)."""
        return at_points(self.h, s.t, batch.geom.xgp) * batch.g * batch.geom.dS

    def conductance(self, s: State, asm: Assembler) -> None:
        """Add ``K_c`` to ``K``."""
        for batch, far in self._sides:
            N = batch.geom.N
            nn = np.einsum("fp,pn,pm->fnm", self._weight(s, batch), N, N)
            block = np.concatenate(
                [np.concatenate([nn, -nn], axis=2), np.concatenate([-nn, nn], axis=2)], axis=1
            )
            asm.add_matrix(np.concatenate([batch.dofs, far], axis=1), block)

    def heat_across(self, s: State) -> float:
        """Heat passing from side A to side B [W]: ``sum_gp h_c (T_A - T_B) g |J_s| w``."""
        total = 0.0
        for batch, far in self._sides:
            jump = interpolate(batch.geom.N, s.u[batch.dofs] - s.u[far])
            total += float((self._weight(s, batch) * jump).sum())
        return total

    def directed_heat_across(self, s: State) -> float:
        """Heat passing from named side A to side B [W], accumulated per oriented facet group."""
        total = 0.0
        for (batch, far), sign in zip(self._sides, self._batch_signs, strict=True):
            jump = interpolate(batch.geom.N, s.u[batch.dofs] - s.u[far])
            total += sign * float((self._weight(s, batch) * jump).sum())
        return total

    def results(self, s: State) -> dict[str, ndarray]:
        """Named result values: legacy ``contact_heat:<name>`` and ``directed_heat:<name>`` [W]."""
        out = {f"contact_heat:{self.name}": np.array([self.heat_across(s)])}
        mixed = len(set(self._batch_signs)) > 1
        if self._resolved_sides is not None and (len(self.contact.sides) == 2 or mixed):
            out[f"directed_heat:{self.name}"] = np.array([self.directed_heat_across(s)])
        return out

    def breakpoints(self) -> list[float]:
        """Breakpoints of the conductance function."""
        return self.h.breakpoints()
