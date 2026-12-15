# M4 · Contact sensitivity and model limitations (v1.0.0)

- Show the contact location, both sides, area, conductance units and heat direction. A
  shared continuous interface is not a finite contact resistance, and an exterior
  insulated boundary is neither.
- When several contacts join the same parts (for example the closure's main seat and seal
  land), do not guess. Return the candidates and let the analyst choose or point at the
  geometry.
- For the two-slab joint, check the series resistance and the temperature jump
  (`check_reference series_slabs`). For the closure, compare the contact heat with the part
  balances and name the other heat paths. A seal-land heat rate can change even when its
  law does not.
- A change of conductance and a change of seat width are distinct investigations. Record
  every resulting geometry and selection change.
- **Formulation limit.** The cooler streams are quasi-steady. If asked when a hot fluid
  front reaches the outlet, state that the streams have no transport storage or delay. The
  solver can only calculate the wall response to instantaneous fluid temperatures, and a
  smaller time step cannot restore missing physics. Give an independent residence-time
  estimate only when the analyst asks for one, labelled as such and tied to its assumptions.
