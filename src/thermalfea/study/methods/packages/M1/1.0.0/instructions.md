# M1 · Inspect and construct a thermal case (v1.0.0)

1. Check for an existing configuration or a packaged template before building anything new.
   State the idealization: a planar model with its out-of-plane depth, or an axisymmetric
   model with the full revolution.
2. Classify every critical input as supplied, retrieved, derived, assumed or unknown, and
   record them with `set_objective`. Ask (`ask_analyst`) for a consequential unknown such as
   a material, a boundary law or which of two plausible targets. Never invent one.
3. Build from supplied dimensions with explicit units (`create_model_from_dimensions`).
   Name the parts after their engineering role.
4. Resolve every target with `inspect_target` and read its owners, physical area, extent and
   reasons. Report watts (`heat_flow`, total) and watts per square metre (`heat_flux`,
   distributed) separately.
5. Account for the interfaces. A shared interface is continuous unless a finite contact is
   specified. An uncovered exterior is implicitly insulated (`audit_model`), so confirm or
   assign it explicitly. Check symmetry planes.
6. Check units at entry and again before the solve (`validate_case`). Refuse any phenomenon
   outside the supported physics and say which physics is missing.
7. Show the model to the analyst before solving when the analyst asks to see it.
