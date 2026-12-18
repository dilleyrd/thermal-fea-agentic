/**
 * Pure helpers for stepping through the server-owned execution event list (WB-24).
 *
 * Browser view state only: nothing here mutates server records or is exported into an
 * investigation. Events are addressed by their stable `seq`, and navigation follows the
 * actual ordered list so sequence gaps are handled naturally.
 */

/** Index of `seq` within ordered `events`, or -1. */
export function eventIndex(events, seq) {
  if (!Array.isArray(events) || seq == null) return -1;
  return events.findIndex((e) => e && e.seq === seq);
}

/** Neighbor seq at `delta` steps (clamped to the ends); null when no events. */
export function neighborSeq(events, seq, delta) {
  if (!Array.isArray(events) || events.length === 0) return null;
  const idx = eventIndex(events, seq);
  const base = idx < 0 ? (delta < 0 ? events.length : -1) : idx;
  const next = Math.max(0, Math.min(events.length - 1, base + delta));
  return events[next].seq;
}

/** `{ position, total, atStart, atEnd }` for the ordinal display ("11 of 16"). */
export function eventOrdinal(events, seq) {
  const total = Array.isArray(events) ? events.length : 0;
  const idx = eventIndex(events, seq);
  return {
    position: idx >= 0 ? idx + 1 : 0,
    total,
    atStart: idx <= 0,
    atEnd: idx < 0 || idx >= total - 1,
  };
}

/**
 * Minimal scroll needed to reveal a row inside a scroll viewport.
 * Returns the new `scrollTop`, or null when the row is already fully visible.
 */
export function minimalRevealScrollTop({ rowTop, rowBottom, viewTop, viewHeight }) {
  if (rowTop < viewTop) return Math.max(0, rowTop);
  if (rowBottom > viewTop + viewHeight) return Math.max(0, rowBottom - viewHeight);
  return null;
}

/** Fresh per-question view state. Running traces follow the newest event by default. */
export function createExecutionView(trace) {
  const events = Array.isArray(trace?.events) ? trace.events : [];
  const last = events.length ? events[events.length - 1].seq : null;
  const running = trace?.status === "running";
  return {
    selectedSeq: last,
    follow: running,
    seenMaxSeq: last ?? 0,
    anchorSeq: null,
    anchorOffset: 0,
    scrollTop: 0,
    pendingReveal: last != null,
  };
}

/**
 * Reconcile a view with the current event list (after a poll or completion).
 * Following: select and reveal the newest row. Paused: keep selection and view fixed and
 * report how many newer entries exist.
 */
export function reconcileExecutionView(view, events) {
  const list = Array.isArray(events) ? events : [];
  const maxSeq = list.length ? list[list.length - 1].seq : 0;
  const next = { ...view };
  if (next.follow) {
    if (maxSeq && next.selectedSeq !== maxSeq) {
      next.selectedSeq = maxSeq;
      next.pendingReveal = true;
    }
    next.seenMaxSeq = maxSeq;
  } else if (next.selectedSeq != null && eventIndex(list, next.selectedSeq) < 0) {
    // Selected seq no longer present (should not happen for monotonic streams): fall back
    // to the newest without enabling follow.
    next.selectedSeq = maxSeq || null;
  }
  next.newerCount = next.follow ? 0 : list.filter((e) => e.seq > (next.seenMaxSeq || 0)).length;
  return next;
}
