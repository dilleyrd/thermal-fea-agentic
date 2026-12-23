/**
 * Resizable Workbench layout (3C, UX-03): left | center | right, and Explorer / Selection in the
 * left sidebar. It only sets CSS custom properties and classes (and adds its own separators and
 * buttons); it never reads or writes application state. Sizes are CSS px.
 */

export const LIMITS = { leftMin: 180, rightMin: 280, centerMin: 360, explorerMin: 120, splitMin: 80, gaps: 14 };
const CHEVRON = { up: "M7 14l5-5 5 5", down: "M7 10l5 5 5-5", left: "M14 7l-5 5 5 5", right: "M10 7l5 5-5 5" };
const NAMES = ["left", "right", "split"];

const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), Math.max(lo, hi));

/**
 * Fit wanted sizes into the space. ``size`` is {left, right, split, collapsed}; null means "use the
 * stylesheet default" and stays null unless that default (``natural`` {left, right}, as measured)
 * no longer fits. The right sidebar gives way first. Returns the shown sizes and their maxima.
 */
export function clampLayout(size, { width, height, natural = {} }, limits = LIMITS) {
  const L = { ...LIMITS, ...limits }, collapsed = { left: false, right: false, split: false, ...size.collapsed };
  const room = Math.max(0, width - L.gaps - L.centerMin);
  const want = (name, min) => (collapsed[name] ? 0 : size[name] === null || size[name] === undefined ? null : Math.max(min, size[name]));
  let left = want("left", L.leftMin), right = want("right", L.rightMin);
  const taken = (v, min, name) => (collapsed[name] ? 0 : v ?? natural[name] ?? min);
  let over = taken(left, L.leftMin, "left") + taken(right, L.rightMin, "right") - room;
  const give = (v, min, name) => {
    const now = taken(v, min, name), cut = Math.min(over, now - min);
    if (!(cut > 0)) return v;
    over -= cut;
    return now - cut;
  };
  right = give(right, L.rightMin, "right");
  left = give(left, L.leftMin, "left");
  const max = {
    left: Math.max(L.leftMin, room - taken(right, L.rightMin, "right")),
    right: Math.max(L.rightMin, room - taken(left, L.leftMin, "left")),
    split: Math.max(L.splitMin, height - L.explorerMin),
  };
  let split = want("split", L.splitMin);
  if (split > max.split) split = max.split;
  return { left, right, split, collapsed, max };
}

/**
 * New pane size for a separator key, or null when the key is not a resize key. ``dir`` is the arrow
 * that grows the pane: "ArrowRight", "ArrowLeft" or "ArrowUp".
 */
export function keyStep(value, key, { min, max, shift = false, dir }) {
  const step = shift ? 50 : 10;
  const shrink = { ArrowRight: "ArrowLeft", ArrowLeft: "ArrowRight", ArrowUp: "ArrowDown" }[dir];
  if (key === dir) return clamp(value + step, min, max);
  if (key === shrink) return clamp(value - step, min, max);
  if (key === "Home") return min;
  if (key === "End") return Math.max(min, max);
  return null;
}

/** Stored preferences; anything unreadable falls back to the defaults. */
export function parseStored(text) {
  const out = { left: null, right: null, split: null, collapsed: { left: false, right: false, split: false } };
  let data;
  try { data = JSON.parse(text); } catch { return out; }
  if (!data || typeof data !== "object") return out;
  for (const name of NAMES) {
    if (typeof data[name] === "number" && Number.isFinite(data[name]) && data[name] > 0 && data[name] < 1e5) out[name] = Math.round(data[name]);
    out.collapsed[name] = data.collapsed?.[name] === true;
  }
  return out;
}

const TITLE = { left: "Model Explorer sidebar", right: "Task panel sidebar", split: "Selection panel" };
const DIR = { left: "ArrowRight", right: "ArrowLeft", split: "ArrowUp" };

/**
 * ``root`` is the three-column grid; ``panes`` is {left, center, right, selection, splitBefore?}
 * (``splitBefore``: the element of the left sidebar above which the horizontal separator goes,
 * e.g. the "Selection" heading; default ``selection``). ``onResize({left,right,split,collapsed})``.
 */
export function initLayout({ root, panes, storageKey = "wb-layout", onResize }) {
  const doc = root.ownerDocument, win = doc.defaultView;
  let pref;
  try { pref = parseStored(win.localStorage.getItem(storageKey)); } catch { pref = parseStored(null); }
  const store = () => { try { win.localStorage.setItem(storageKey, JSON.stringify(pref)); } catch { /* private mode */ } };
  root.classList.add("wb-layout");
  panes.selection.classList.add("wb-selection");

  const made = [], separators = {}, toggles = {};
  const add = (parent, before, tag, attrs) => {
    const el = doc.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    parent.insertBefore(el, before);
    made.push(el);
    return el;
  };
  const splitAnchor = panes.splitBefore || panes.selection;
  let shown = null;

  const measure = (name) => {
    const r = panes[name === "split" ? "selection" : name].getBoundingClientRect();
    return Math.round(name === "split" ? r.height : r.width);
  };

  function apply() {
    const box = root.getBoundingClientRect(), column = panes.left.getBoundingClientRect();
    const head = splitAnchor === panes.selection ? 0 : splitAnchor.getBoundingClientRect().height;
    const natural = {};
    for (const [name, props] of [["left", ["--wb-left", "--sx-l"]], ["right", ["--wb-right", "--sx-r"]]]) {
      if (pref[name] !== null || pref.collapsed[name]) continue;
      for (const p of props) root.style.removeProperty(p);
      panes[name].classList.remove("wb-collapsed");
      root.classList.remove(`wb-${name}-collapsed`);
      natural[name] = measure(name);
    }
    shown = clampLayout(pref, { width: box.width, height: column.height - head, natural });
    // --sx-l and --sx-r are the study page's grid variables
    for (const [name, props] of [["left", ["--wb-left", "--sx-l"]], ["right", ["--wb-right", "--sx-r"]], ["split", ["--wb-split"]]]) {
      for (const p of props) {
        if (shown[name] === null) root.style.removeProperty(p);
        else root.style.setProperty(p, `${shown[name]}px`);
      }
      root.classList.toggle(`wb-${name}-collapsed`, shown.collapsed[name]);
    }
    panes.selection.classList.toggle("wb-sized", shown.split !== null);
    panes.left.classList.toggle("wb-collapsed", shown.collapsed.left);
    panes.right.classList.toggle("wb-collapsed", shown.collapsed.right);
    panes.selection.classList.toggle("wb-collapsed", shown.collapsed.split);
    // a collapsed sidebar takes the split separator with it
    for (const name of NAMES) {
      const sep = separators[name], min = LIMITS[name === "split" ? "splitMin" : `${name}Min`];
      const now = shown.collapsed[name] ? 0 : shown[name] ?? measure(name);
      sep.setAttribute("aria-valuemin", String(min));
      sep.setAttribute("aria-valuemax", String(Math.round(shown.max[name])));
      sep.setAttribute("aria-valuenow", String(Math.round(now)));
      sep.setAttribute("aria-valuetext", shown.collapsed[name] ? "collapsed" : `${Math.round(now)} pixels`);
      const off = shown.collapsed[name], button = toggles[name];
      const points = name === "split" ? (off ? "up" : "down") : (name === "left") === off ? "right" : "left";
      if (button.dataset.points !== points) {
        button.dataset.points = points;
        button.innerHTML = `<svg class="wb-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="${CHEVRON[points]}"/></svg>`;
      }
      const label = `${off ? "Restore" : "Collapse"} ${TITLE[name]}`;
      button.setAttribute("aria-label", label);
      button.setAttribute("title", label);
      button.setAttribute("aria-expanded", String(!off));
    }
    onResize?.({ left: shown.left, right: shown.right, split: shown.split, collapsed: { ...shown.collapsed } });
  }

  const commit = () => { store(); apply(); };
  const setSize = (name, value) => {
    pref[name] = Math.round(clamp(value, LIMITS[name === "split" ? "splitMin" : `${name}Min`], shown.max[name]));
    pref.collapsed[name] = false;
    apply();
  };
  const toggle = (name, off = !pref.collapsed[name]) => { pref.collapsed[name] = off; commit(); };
  const reset = (name) => {
    for (const n of name ? [name] : NAMES) { pref[n] = null; pref.collapsed[n] = false; }
    commit();
  };

  for (const name of NAMES) {
    const horizontal = name === "split";
    const host = horizontal ? splitAnchor.parentNode : root;
    const before = horizontal ? splitAnchor : null;
    const sep = add(host, before, "div", {
      class: `wb-sep wb-sep-${name}`, role: "separator", tabindex: "0", "data-testid": `wb-sep-${name}`,
      "aria-orientation": horizontal ? "horizontal" : "vertical", "aria-label": `Resize ${TITLE[name]}`,
    });
    const tools = add(host, before, "div", { class: `wb-sep-tools wb-tools-${name}` });
    const button = doc.createElement("button");
    button.type = "button";
    button.setAttribute("data-testid", `wb-collapse-${name}`);
    button.addEventListener("click", () => toggle(name));
    tools.appendChild(button);
    if (name === "left") {
      const all = doc.createElement("button");
      all.type = "button";
      all.textContent = "↺";
      all.title = "Reset layout";
      all.setAttribute("aria-label", "Reset layout");
      all.setAttribute("data-testid", "wb-layout-reset");
      all.addEventListener("click", () => reset());
      tools.appendChild(all);
    }
    separators[name] = sep;
    toggles[name] = button;

    let drag = null;
    sep.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || pref.collapsed[name]) return;
      e.preventDefault();
      sep.focus({ preventScroll: true });
      sep.setPointerCapture?.(e.pointerId);
      drag = { at: horizontal ? e.clientY : e.clientX, size: measure(name) };
      sep.classList.add("dragging");
    });
    sep.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const delta = (horizontal ? e.clientY : e.clientX) - drag.at;
      if (delta) setSize(name, drag.size + (name === "left" ? delta : -delta));
    });
    const stop = () => { if (drag) { drag = null; sep.classList.remove("dragging"); store(); } };
    sep.addEventListener("pointerup", stop);
    sep.addEventListener("pointercancel", stop);
    sep.addEventListener("dblclick", () => reset(name));
    sep.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); toggle(name); return; }
      const value = pref.collapsed[name] ? 0 : shown[name] ?? measure(name);
      const next = keyStep(value, e.key, { min: LIMITS[horizontal ? "splitMin" : `${name}Min`], max: shown.max[name], shift: e.shiftKey, dir: DIR[name] });
      if (next === null) return;
      e.preventDefault();
      setSize(name, next);
      store();
    });
  }

  const observer = win.ResizeObserver ? new win.ResizeObserver(() => apply()) : null;
  if (observer) observer.observe(root); else win.addEventListener("resize", apply);
  apply();

  return {
    reset,
    collapse: (name) => toggle(name, true),
    restore: (name) => toggle(name, false),
    toggle: (name) => toggle(name),
    getLayout: () => ({ left: shown.left, right: shown.right, split: shown.split, collapsed: { ...shown.collapsed } }),
    destroy() {
      observer?.disconnect();
      win.removeEventListener("resize", apply);
      for (const el of made) el.remove();
      for (const name of NAMES) root.classList.remove(`wb-${name}-collapsed`);
      root.classList.remove("wb-layout");
      for (const p of ["--wb-left", "--wb-right", "--wb-split", "--sx-l", "--sx-r"]) root.style.removeProperty(p);
      for (const el of [panes.left, panes.right, panes.selection]) el.classList.remove("wb-selection", "wb-sized", "wb-collapsed");
    },
  };
}
