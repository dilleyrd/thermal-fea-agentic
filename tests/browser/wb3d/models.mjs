// Seeded models of the visual drivers: two drilled plates in contact, and a thin crowded strip.
const Q = (value, unit) => ({ value, unit });
const edge = (name, box) => ({ op: "add_selection", name, target: { dim: 1, unit: "mm", ...box } });

/** Two 50 x 40 mm plates, 10 mm deep, a 5 mm hole near the joint, 1,000 W/(m2 K) contact. */
export const DRILLED = [
  { op: "add_geometry", kind: "rectangle", id: "left_plate", fields: { x: Q(0, "mm"), y: Q(0, "mm"), width: Q(50, "mm"), height: Q(40, "mm") } },
  { op: "add_geometry", kind: "rectangle", id: "right_plate", fields: { x: Q(50, "mm"), y: Q(0, "mm"), width: Q(50, "mm"), height: Q(40, "mm") } },
  { op: "cut_hole", object: "left_plate", x: Q(43, "mm"), y: Q(20, "mm"), radius: Q(5, "mm") },
  { op: "add_material", name: "Aluminium", fields: { k: Q(50, "W/(m K)") } },
  { op: "add_part", name: "Left part", target: { dim: 2, x: [0, 50], y: [0, 40], unit: "mm" }, material: "Aluminium", thickness: Q(10, "mm") },
  { op: "add_part", name: "Right part", target: { geometry: ["right_plate"] }, material: "Aluminium", thickness: Q(10, "mm") },
  edge("Hot end", { x: [0, 0] }), edge("Cold end", { x: [100, 100] }), edge("Joint", { x: [50, 50] }),
  edge("Outer long edges", { status: "exterior", y: [0, 0] }),
  { op: "add_load", kind: "fixed_temperature", name: "Hot side", target: "Hot end", fields: { T: Q(400, "K") } },
  { op: "add_load", kind: "fixed_temperature", name: "Cold side", target: "Cold end", fields: { T: Q(300, "K") } },
  { op: "add_load", kind: "adiabatic", name: "Long edges", target: "Outer long edges", fields: {} },
  { op: "add_contact", name: "Joint contact", target: "Joint", conductance: Q(1000, "W/(m^2 K)") },
  { op: "set_mesh", fields: { global_size: Q(5, "mm") } },
];

const strip = (i) => ({ op: "add_geometry", kind: "rectangle", id: `cell_${i + 1}`, fields: { x: Q(20 * i, "mm"), y: Q(0, "mm"), width: Q(20, "mm"), height: Q(1, "mm") } });
const top = (i) => edge(`Top of cell ${i + 1}`, { x: [20 * i, 20 * (i + 1)], y: [1, 1], status: "exterior" });
/** Six 20 x 1 mm cells in a row with every kind of condition on their edges. */
export const CROWDED = [
  ...[0, 1, 2, 3, 4, 5].map(strip),
  { op: "add_material", name: "Copper strip", fields: { k: Q(400, "W/(m K)") } },
  { op: "add_part", name: "Strip", target: { geometry: [1, 2, 3, 4, 5, 6].map((i) => `cell_${i}`) }, material: "Copper strip", thickness: Q(10, "mm") },
  ...[0, 1, 2, 3, 4, 5].map(top),
  edge("Strip start", { x: [0, 0] }), edge("Strip end", { x: [120, 120] }), edge("Strip bottom", { y: [0, 0], status: "exterior" }),
  { op: "add_selection", name: "Heated cell", target: { dim: 2, x: [40, 60], y: [0, 1], unit: "mm" } },
  { op: "add_load", kind: "heat_flux", name: "Lamp", target: "Top of cell 1", fields: { q: Q(5000, "W/m^2") } },
  { op: "add_load", kind: "heat_flux", name: "Extraction", target: "Top of cell 2", fields: { q: Q(-2000, "W/m^2") } },
  { op: "add_load", kind: "heat_flow", name: "Heater wire", target: "Top of cell 3", fields: { P: Q(2, "W") } },
  { op: "add_load", kind: "convection", name: "Fan air", target: "Top of cell 4", fields: { h: Q(25, "W/(m^2 K)"), T_inf: Q(300, "K") } },
  { op: "add_load", kind: "radiation_ambient", name: "Sky", target: "Top of cell 5", fields: { emissivity: 0.9, T_inf: Q(290, "K") } },
  { op: "add_load", kind: "symmetry", name: "Mirror", target: "Strip end", fields: {} },
  { op: "add_load", kind: "fixed_temperature", name: "Cold clamp with a rather long descriptive name", target: "Strip start", fields: { T: Q(300, "K") } },
  { op: "add_load", kind: "adiabatic", name: "Underside", target: "Strip bottom", fields: {} },
  { op: "add_load", kind: "heat_generation", name: "Current", target: "Heated cell", fields: { Q: Q(1e6, "W/m^3") } },
  { op: "add_load", kind: "convection", name: "Second film", target: "Top of cell 4", fields: { h: Q(10, "W/(m^2 K)"), T_inf: Q(310, "K") } },
  { op: "set_mesh", fields: { global_size: Q(1, "mm") } },
];
