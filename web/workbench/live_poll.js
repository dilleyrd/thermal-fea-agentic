/**
 * Request-scoped polling ownership for server-owned progress (WB-28, WB-30).
 *
 * Each `start()` creates a new owner identified by its key (conversation, request and any
 * runner batch/slot) plus a monotonically increasing generation. Cursor, state token and
 * timer belong to that owner. Every asynchronous continuation re-checks ownership BEFORE
 * any state write, timer cancellation or scheduling, so a delayed reply for an older
 * question can never change a newer question's cursor, trace, usage or timer.
 *
 * WB-30: the server returns `unchanged: true` (no trace/usage) when its state token matches
 * the owner's last token; changed replies deliver trace and usage in one `onUpdate` call so
 * the store is updated once. The first poll of every owner sends no token (full sync).
 */

/**
 * @param {object} deps
 * @param {(owner: object) => Promise<{ok: boolean, data: object}>} deps.request
 *   Performs one poll for `owner` (uses `owner.cursor` and `owner.token`).
 * @param {(owner: object, data: object) => void} deps.onUpdate
 *   Applies a changed reply (trace + usage together). Only called for the current owner.
 * @param {(owner: object) => boolean} [deps.isCurrent] Extra validity check (epochs etc.).
 * @param {(owner: object) => boolean} [deps.shouldContinue] Whether to schedule another tick.
 * @param {(owner: object, data: object) => void} [deps.onTerminal]
 * @param {(owner: object, failures: number) => void} [deps.onError]
 *   WB-46: called once when `maxFailures` consecutive requests failed; polling then stops so
 *   the page can offer a manual refresh instead of a permanent spinner.
 * @param {number} [deps.maxFailures] Consecutive failures tolerated (default: unlimited).
 * @param {(fn: Function, ms: number) => any} [deps.schedule]
 * @param {(handle: any) => void} [deps.cancel]
 * @param {number} [deps.intervalMs]
 * @param {number} [deps.firstDelayMs]
 */
export function createPollManager({
  request,
  onUpdate,
  isCurrent = () => true,
  shouldContinue = () => true,
  onTerminal = () => {},
  onError = () => {},
  maxFailures = Infinity,
  schedule = (fn, ms) => setTimeout(fn, ms),
  cancel = (h) => clearTimeout(h),
  intervalMs = 260,
  firstDelayMs = 180,
}) {
  let current = null;
  let generation = 0;
  const stats = { requests: 0, updates: 0, unchanged: 0, stale: 0 };

  const owns = (owner) => current === owner;

  function release(owner) {
    if (!owns(owner)) return;
    if (owner.timer != null) cancel(owner.timer);
    owner.timer = null;
    current = null;
  }

  function arm(owner, ms) {
    if (!owns(owner)) return;
    owner.timer = schedule(() => tick(owner), ms);
  }

  async function tick(owner) {
    if (!owns(owner)) return;
    owner.timer = null;
    if (!isCurrent(owner)) {
      release(owner);
      return;
    }
    let res;
    stats.requests += 1;
    try {
      res = await request(owner);
    } catch {
      res = null; // transient; retried below if still the owner
    }
    // Ownership is re-checked after the await, before ANY state change (WB-28).
    if (!owns(owner)) {
      stats.stale += 1;
      return;
    }
    if (!isCurrent(owner)) {
      release(owner);
      return;
    }
    const data = res && res.ok ? res.data : null;
    if (!data) {
      owner.failures = (owner.failures || 0) + 1;
      if (owner.failures >= maxFailures) {
        release(owner);
        onError(owner, owner.failures);
        return;
      }
    }
    if (data) {
      owner.failures = 0;
      if (typeof data.last_seq === "number" && data.last_seq > owner.cursor) {
        owner.cursor = data.last_seq;
      }
      if (typeof data.state_token === "string") owner.token = data.state_token;
      if (data.unchanged) {
        stats.unchanged += 1;
      } else {
        stats.updates += 1;
        onUpdate(owner, data);
        if (!owns(owner)) return; // onUpdate may have started a newer owner
      }
      if (data.terminal) {
        onTerminal(owner, data);
        release(owner);
        return;
      }
    }
    if (owns(owner) && shouldContinue(owner)) arm(owner, intervalMs);
    else release(owner);
  }

  return {
    /** Start polling for `key`; supersedes (and silences) any previous owner. */
    start(key) {
      if (current) release(current);
      generation += 1;
      const owner = { ...key, generation, cursor: 0, token: null, timer: null };
      current = owner;
      arm(owner, firstDelayMs);
      return owner;
    },
    /** Stop the current owner, if any. Late replies for it are ignored. */
    stop() {
      if (current) release(current);
    },
    /** The current owner (read-only use), or null. */
    active() {
      return current;
    },
    stats,
  };
}

function sameJson(a, b) {
  if (a === b) return true;
  try {
    return JSON.stringify(a) === JSON.stringify(b);
  } catch {
    return false;
  }
}

/**
 * One store patch combining a server trace and usage (WB-30), or null when neither changes
 * what the page shows. Traces are merged by request identity (replace, never duplicate).
 */
export function liveTraceUsagePatch(cur, data) {
  const patch = {};
  const trace = data?.trace;
  if (trace && trace.request_id) {
    const existing = Array.isArray(cur.liveSession?.traces) ? cur.liveSession.traces : [];
    const prev = existing.find((t) => t.request_id === trace.request_id);
    if (!sameJson(prev, trace)) {
      patch.liveSession = {
        ...cur.liveSession,
        traces: [...existing.filter((t) => t.request_id !== trace.request_id), trace],
      };
    }
  }
  if (data?.usage && cur.liveStatus && !sameJson(cur.liveStatus.usage, data.usage)) {
    patch.liveStatus = { ...cur.liveStatus, usage: data.usage };
  }
  return Object.keys(patch).length ? patch : null;
}
