/**
 * How a study revision is written for people (3F): "Rev" and the stored number, so that it
 * cannot be mistaken for a radius such as r0. The same rule as revision_label.py; both are
 * checked with tests/data/revision_labels.json. Keys, requests and stored data keep the number.
 */

export const UNKNOWN_REV = "an unrecorded revision";
export const REV0_NOTE = "Rev0 is the study before its first saved model.";

/** "Rev2" for 2. An absent or malformed number is said to be unrecorded, never Rev0. */
export const revName = (n) => (Number.isInteger(n) && n >= 0 ? `Rev${n}` : UNKNOWN_REV);

/** "Rev1 → Rev2": the order of a comparison, baseline first. */
export const revChange = (baseline, comparison) => `${revName(baseline)} → ${revName(comparison)}`;
