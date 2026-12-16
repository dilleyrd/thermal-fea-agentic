/**
 * SVG engineering viewport for ThermalFEA Workbench.
 * Drives all geometry strictly from `snapshot.geometry` and `snapshot.entity_map`
 * using Y-up engineering coordinates (y_svg = -y_m).
 */

import { formatNumber, formatTemp, normalizeUnits } from "./state.js";

const SVG_W = 680;
const SVG_H = 500;
const CX = 340;
const CY = 250;
const PAD_X = 162;
const PAD_Y = 86;

const STRETCH_STEPS = [2, 3, 4, 5, 8, 10, 15, 20, 30, 50];

export function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

/**
 * Compute world-to-SVG projection and optional display stretch from geometry bbox.
 */
export function computeProjection(snapshot, stretchMode = "auto") {
  const rawBbox = snapshot?.geometry?.bbox_m;
  const [xmin, ymin, xmax, ymax] =
    Array.isArray(rawBbox) && rawBbox.length === 4
      ? rawBbox
      : [0, 0, 0.02, 0.1];

  const wx = Math.max(xmax - xmin, 1e-9);
  const wy = Math.max(ymax - ymin, 1e-9);

  let stretchAxis = null;
  let stretchFactor = 1;

  const ratioYX = wy / wx;
  const ratioXY = wx / wy;
  if (ratioYX >= 2.2) {
    stretchAxis = "x";
    if (stretchMode === "auto") {
      stretchFactor = pickStretchFactor(ratioYX);
    }
  } else if (ratioXY >= 2.2) {
    stretchAxis = "y";
    if (stretchMode === "auto") {
      stretchFactor = pickStretchFactor(ratioXY);
    }
  }

  const sx = stretchAxis === "x" && stretchMode === "auto" ? stretchFactor : 1;
  const sy = stretchAxis === "y" && stretchMode === "auto" ? stretchFactor : 1;

  const drawW = SVG_W - PAD_X * 2;
  const drawH = SVG_H - PAD_Y * 2;
  const pxPerMeter = Math.min(drawW / (wx * sx), drawH / (wy * sy));

  const cxWorld = ((xmin + xmax) / 2) * sx;
  const cyWorld = ((ymin + ymax) / 2) * sy;

  const project = (xM, yM) => [
    CX + (xM * sx - cxWorld) * pxPerMeter,
    CY - (yM * sy - cyWorld) * pxPerMeter,
  ];

  const potentialFactor =
    ratioYX >= 2.2
      ? pickStretchFactor(ratioYX)
      : ratioXY >= 2.2
        ? pickStretchFactor(ratioXY)
        : 1;

  return {
    bbox: [xmin, ymin, xmax, ymax],
    wx,
    wy,
    sx,
    sy,
    stretchAxis,
    stretchFactor: sx > 1 ? sx : sy > 1 ? sy : 1,
    potentialFactor,
    pxPerMeter,
    project,
  };
}

function pickStretchFactor(aspect) {
  let best = STRETCH_STEPS[0];
  let bestDist = Infinity;
  for (const step of STRETCH_STEPS) {
    const resulting = aspect / step;
    const penalty = resulting < 0.7 ? 10 : 0;
    const dist = Math.abs(resulting - 1.1) + penalty;
    if (dist < bestDist) {
      bestDist = dist;
      best = step;
    }
  }
  return best;
}

function loopsToPath(loops, project) {
  if (!Array.isArray(loops) || !loops.length) return "";
  const segs = [];
  for (const loop of loops) {
    if (!Array.isArray(loop) || loop.length < 2) continue;
    const pts = loop.map(([x, y]) => {
      const [px, py] = project(x, y);
      return `${px.toFixed(2)} ${py.toFixed(2)}`;
    });
    segs.push(`M${pts.join(" L")} Z`);
  }
  return segs.join(" ");
}

function pointsToPath(points, project) {
  if (!Array.isArray(points) || points.length < 2) return "";
  const pts = points.map(([x, y]) => {
    const [px, py] = project(x, y);
    return `${px.toFixed(2)} ${py.toFixed(2)}`;
  });
  return `M${pts.join(" L")}`;
}

function polylineMidAndTangent(points, project) {
  if (!Array.isArray(points) || points.length < 2) return null;
  const svgPts = points.map(([x, y]) => project(x, y));
  let totalLen = 0;
  const segLens = [];
  for (let i = 0; i < svgPts.length - 1; i++) {
    const dx = svgPts[i + 1][0] - svgPts[i][0];
    const dy = svgPts[i + 1][1] - svgPts[i][1];
    const len = Math.hypot(dx, dy);
    segLens.push(len);
    totalLen += len;
  }
  if (totalLen < 1e-6) {
    return { x: svgPts[0][0], y: svgPts[0][1], tx: 1, ty: 0, len: 0 };
  }
  const target = totalLen * 0.5;
  let acc = 0;
  for (let i = 0; i < segLens.length; i++) {
    const len = segLens[i];
    if (acc + len >= target && len > 1e-9) {
      const t = (target - acc) / len;
      const x = svgPts[i][0] + t * (svgPts[i + 1][0] - svgPts[i][0]);
      const y = svgPts[i][1] + t * (svgPts[i + 1][1] - svgPts[i][1]);
      return {
        x,
        y,
        tx: (svgPts[i + 1][0] - svgPts[i][0]) / len,
        ty: (svgPts[i + 1][1] - svgPts[i][1]) / len,
        len: totalLen,
      };
    }
    acc += len;
  }
  const last = svgPts[svgPts.length - 1];
  const prev = svgPts[svgPts.length - 2];
  const len = Math.max(Math.hypot(last[0] - prev[0], last[1] - prev[1]), 1e-9);
  return {
    x: last[0],
    y: last[1],
    tx: (last[0] - prev[0]) / len,
    ty: (last[1] - prev[1]) / len,
    len: totalLen,
  };
}

function outwardNormal(curve, mid, index, project) {
  let nx = -mid.ty;
  let ny = mid.tx;
  const domainTag = Array.isArray(curve.domain_tags) ? curve.domain_tags[0] : null;
  const surf = domainTag != null ? index.surfacesByTag.get(Number(domainTag)) : null;
  if (surf && Array.isArray(surf.center_m)) {
    const [scx, scy] = project(surf.center_m[0], surf.center_m[1]);
    const vx = mid.x - scx;
    const vy = mid.y - scy;
    if (vx * nx + vy * ny < 0) {
      nx = -nx;
      ny = -ny;
    }
  }
  return [nx, ny];
}

function samplePointsAlongCurve(points, project, fractions) {
  if (!Array.isArray(points) || points.length < 2) return [];
  const svgPts = points.map(([x, y]) => project(x, y));
  const segLens = [];
  let total = 0;
  for (let i = 0; i < svgPts.length - 1; i++) {
    const len = Math.hypot(
      svgPts[i + 1][0] - svgPts[i][0],
      svgPts[i + 1][1] - svgPts[i][1],
    );
    segLens.push(len);
    total += len;
  }
  if (total < 1e-6) return [];
  return fractions.map((f) => {
    const target = total * f;
    let acc = 0;
    for (let i = 0; i < segLens.length; i++) {
      const len = segLens[i];
      if (acc + len >= target && len > 1e-9) {
        const t = (target - acc) / len;
        return [
          svgPts[i][0] + t * (svgPts[i + 1][0] - svgPts[i][0]),
          svgPts[i][1] + t * (svgPts[i + 1][1] - svgPts[i][1]),
        ];
      }
      acc += len;
    }
    return svgPts[svgPts.length - 1];
  });
}

function isSurfaceSelected(surf, selectedId, selectedObj) {
  if (!selectedId || !selectedObj) return false;
  if (surf.part_uid === selectedId) return true;
  if (selectedObj.group === "Materials" && surf.material === selectedObj.name) {
    return true;
  }
  const ref = selectedObj.geometry_ref;
  if (ref && ref.dim === 2 && Array.isArray(ref.tags)) {
    return ref.tags.includes(Number(surf.tag));
  }
  return false;
}

function isCurveSelected(curveTag, objIds, selectedId, selectedObj) {
  if (!selectedId) return false;
  if (objIds.includes(selectedId)) return true;
  const ref = selectedObj?.geometry_ref;
  if (ref && ref.dim === 1 && Array.isArray(ref.tags)) {
    return ref.tags.includes(Number(curveTag));
  }
  return false;
}

/**
 * WB-03: Check whether a model object is active/effective (not suppressed).
 */
function isEffectiveObject(obj) {
  if (!obj) return false;
  if (obj.status === "suppressed") return false;
  if (obj.meta?.active === false) return false;
  return true;
}

/**
 * WB-03: Order object IDs so non-suppressed active IDs take priority on click hit-testing.
 */
function orderHitObjectIds(objIds, objectsById) {
  if (!Array.isArray(objIds) || !objIds.length) return [];
  const active = [];
  const inactive = [];
  for (const id of objIds) {
    const obj = objectsById.get(id);
    if (isEffectiveObject(obj)) active.push(id);
    else inactive.push(id);
  }
  return active.length ? [...active, ...inactive] : objIds;
}

/**
 * WB-03: Classify a curve's effective thermal treatment, skipping suppressed/inactive BCs.
 */
function classifyCurve(curve, objIds, objectsById) {
  let primary = null;
  for (const id of objIds) {
    const candidate = objectsById.get(id);
    if (isEffectiveObject(candidate)) {
      primary = candidate;
      break;
    }
  }

  if (!primary) {
    return {
      category: curve.kind === "shared" ? "contact" : "plain",
      obj: null,
      color: "#537080",
    };
  }
  if (primary.group === "Interfaces" || primary.kind === "Contact") {
    return { category: "contact", obj: primary, color: "#d29210" };
  }
  if (
    primary.group === "Uncovered exteriors" ||
    primary.status === "implicit_zero_flux"
  ) {
    return { category: "uncovered", obj: primary, color: "#d97706" };
  }
  const bcKind = primary.meta?.bc_kind;
  if (bcKind === "FixedTemperature") {
    const tK = primary.meta?.temperature_K;
    const color =
      typeof tK === "number" && tK > 320 ? "#c4452b" : "#135f95";
    return { category: "fixed_temp", obj: primary, color };
  }
  if (bcKind === "Adiabatic") {
    return { category: "adiabatic", obj: primary, color: "#2d6073" };
  }
  if (bcKind === "HeatFlux" || bcKind === "HeatFlow") {
    return {
      category: "heat_flux",
      obj: primary,
      color: primary.swatch_color || "#d96b27",
    };
  }
  if (bcKind === "Convection") {
    return {
      category: "convection",
      obj: primary,
      color: primary.swatch_color || "#0e7490",
    };
  }
  if (primary.group === "Loads & conditions") {
    return {
      category: "other_bc",
      obj: primary,
      color: primary.swatch_color || "#2c7fb8",
    };
  }
  return { category: "plain", obj: primary, color: "#537080" };
}

function boxesOverlap(a, b) {
  return !(a.x1 < b.x0 || a.x0 > b.x1 || a.y1 < b.y0 || a.y0 > b.y1);
}

function makeBox(cx, cy, w, h, anchor = "middle") {
  let x0 = cx - w / 2;
  let x1 = cx + w / 2;
  if (anchor === "start") {
    x0 = cx;
    x1 = cx + w;
  } else if (anchor === "end") {
    x0 = cx - w;
    x1 = cx;
  }
  return { x0: x0 - 4, y0: cy - h / 2 - 3, x1: x1 + 4, y1: cy + h / 2 + 3 };
}

/**
 * Simple non-overlapping label placement helper clamped inside the SVG canvas.
 */
function placeLabelBox(placedBoxes, cx, cy, w, h, nx, ny, anchor = "middle") {
  let x = cx;
  let y = cy;
  const clampX = (val) => {
    if (anchor === "start") return Math.max(8, Math.min(SVG_W - w - 8, val));
    if (anchor === "end") return Math.max(w + 8, Math.min(SVG_W - 8, val));
    return Math.max(w / 2 + 8, Math.min(SVG_W - w / 2 - 8, val));
  };
  const clampY = (val) => Math.max(h / 2 + 6, Math.min(SVG_H - h / 2 - 6, val));

  x = clampX(x);
  y = clampY(y);

  const stepX = Math.abs(nx) > 0.25 ? Math.sign(nx) * 14 : 0;
  const stepY = Math.abs(ny) >= 0.25 ? Math.sign(ny) * 20 : 20;

  for (let attempt = 0; attempt < 6; attempt++) {
    const box = makeBox(x, y, w, h, anchor);
    if (!placedBoxes.some((b) => boxesOverlap(box, b))) {
      placedBoxes.push(box);
      return [x, y];
    }
    x = clampX(x + stepX);
    y = clampY(y + stepY);
  }
  const finalBox = makeBox(x, y, w, h, anchor);
  placedBoxes.push(finalBox);
  return [x, y];
}

/**
 * Detect whether surfaces form a contiguous horizontal row of aligned slabs.
 */
function detectSideBySideSlabs(surfaces) {
  if (!Array.isArray(surfaces) || surfaces.length < 2) return null;
  const valid = surfaces.filter((s) => Array.isArray(s.bbox_m) && s.bbox_m.length === 4);
  if (valid.length !== surfaces.length) return null;
  const sorted = [...valid].sort((a, b) => a.bbox_m[0] - b.bbox_m[0]);
  const y0 = sorted[0].bbox_m[1];
  const y1 = sorted[0].bbox_m[3];
  for (let i = 0; i < sorted.length; i++) {
    const b = sorted[i].bbox_m;
    if (Math.abs(b[1] - y0) > 1e-5 || Math.abs(b[3] - y1) > 1e-5) {
      return null;
    }
    if (i > 0 && Math.abs(sorted[i - 1].bbox_m[2] - b[0]) > 1e-4) {
      return null;
    }
  }
  return sorted;
}

/**
 * Render the interactive SVG viewport, toolbar labels, mode banner, and legend strip.
 */
export function renderViewport(dom, state) {
  const { snapshot, index } = state;
  if (!snapshot || !index) {
    dom.graphic.innerHTML = "";
    dom.modeBanner.hidden = true;
    dom.legend.innerHTML = "";
    return;
  }

  const drawW = dom.drawing?.clientWidth || SVG_W;
  const drawH = dom.drawing?.clientHeight || SVG_H;
  const compact = drawW < 460 || drawH < 300;
  const tight = drawW < 360 || drawH < 240;

  const proj = computeProjection(snapshot, state.stretchMode);
  const { project, bbox } = proj;
  const [geoXmin, geoYmin, geoXmax, geoYmax] = bbox;
  const [wallLeftX, wallBotY] = project(geoXmin, geoYmin);
  const [wallRightX, wallTopY] = project(geoXmax, geoYmax);

  const selectedObj = state.selectedId
    ? index.objectsById.get(state.selectedId) || null
    : null;
  const activeStage = snapshot.study?.workflow?.active_stage || "";
  const openPropTargetId = (snapshot.study?.proposals || []).find(
    (p) => p.status === "proposed",
  )?.targets?.[0]?.object_id;

  const filter = state.selectionFilter;
  const surfPointerEvents =
    filter === "Boundaries" || filter === "Contact" || filter === "Pan"
      ? "none"
      : "auto";
  const curvePointerEventsFor = (category) => {
    if (filter === "Pan" || filter === "Parts") return "none";
    if (filter === "Contact" && category !== "contact") return "none";
    if (
      filter === "Boundaries" &&
      (category === "contact" || category === "plain")
    ) {
      return "none";
    }
    return "auto";
  };

  const surfaces = snapshot.geometry?.surfaces || [];
  const curves = snapshot.geometry?.curves || [];
  const entitySurfaces = snapshot.entity_map?.surfaces || {};
  const entityCurves = snapshot.entity_map?.curves || {};

  const partsSvg = [];
  const partLabelsSvg = [];
  const placedBoxes = [];

  // 1. Surfaces (uniform flat fills, single label per part in upper third or outside callout)
  for (const surf of surfaces) {
    const pathD = loopsToPath(surf.loops, project);
    if (!pathD) continue;

    const partObj = surf.part_uid ? index.objectsById.get(surf.part_uid) : null;
    const objIds = entitySurfaces[String(surf.tag)] || (surf.part_uid ? [surf.part_uid] : []);
    const selected = isSurfaceSelected(surf, state.selectedId, selectedObj);

    let fill = "#ffffff";
    if (state.colorBy === "Part") {
      fill = partObj?.swatch_color || "#8da8bd";
    } else if (state.colorBy === "Material") {
      fill = index.materialColors.get(surf.material) || "#8da8bd";
    }

    const fillOpacity = state.colorBy === "None" ? "1" : "0.34";
    const stroke = selected ? "#006c76" : "#4b6275";
    const strokeW = selected ? 3.8 : 1.3;

    if (selected) {
      // High-contrast outer halo independent of hot/cold fill colors
      partsSvg.push(
        `<path d="${pathD}" fill="none" stroke="#ffffff" stroke-opacity="0.92" stroke-width="7.5" stroke-linejoin="round" pointer-events="none" />`,
      );
    }
    partsSvg.push(
      `<path d="${pathD}" fill="${esc(fill)}" fill-opacity="${fillOpacity}" fill-rule="evenodd" stroke="${stroke}" stroke-width="${strokeW}" stroke-linejoin="round" data-hit="surface" data-tag="${Number(surf.tag)}" data-obj-ids="${esc(objIds.join(","))}" pointer-events="${surfPointerEvents}" />`,
    );
    if (selected) {
      partsSvg.push(
        `<path d="${pathD}" fill="none" stroke="#006c76" stroke-width="2.2" stroke-dasharray="6 3" stroke-linejoin="round" pointer-events="none" />`,
      );
    }

    if (state.showLabels && Array.isArray(surf.center_m) && surf.part_name) {
      const [cx, cy] = project(surf.center_m[0], surf.center_m[1]);
      const sb = surf.bbox_m || [0, 0, 0, 0];
      const [bx0, syBot] = project(sb[0], sb[1]);
      const [bx1, syTop] = project(sb[2], sb[3]);
      const renderedW = Math.abs(bx1 - bx0);
      const renderedH = Math.abs(syBot - syTop);
      const showMatSub = Boolean(surf.material) && !compact;
      const matLen = showMatSub ? surf.material.length * 5.8 : 0;
      const nameLen = surf.part_name.length * (compact ? 8.4 : 7.6);
      const neededW = Math.max(nameLen, matLen) + 14;
      const partFontSize = compact ? 15 : 13;

      if (renderedW >= Math.max(76, neededW) && renderedH >= 64) {
        const labelY = syTop + Math.min(renderedH * 0.22, 40);
        const boxW = Math.max(nameLen, matLen);
        placedBoxes.push(makeBox(cx, labelY + 6, boxW, showMatSub ? 30 : 18, "middle"));
        partLabelsSvg.push(
          `<text x="${cx.toFixed(1)}" y="${labelY.toFixed(1)}" text-anchor="middle" font-size="${partFontSize}" font-weight="700" fill="#102c42">${esc(surf.part_name)}</text>`,
        );
        if (showMatSub) {
          partLabelsSvg.push(
            `<text x="${cx.toFixed(1)}" y="${(labelY + 15).toFixed(1)}" text-anchor="middle" font-size="10.5" font-weight="550" fill="#355066">${esc(surf.material)}</text>`,
          );
        }
      } else if (!tight) {
        // Narrow part (e.g. True scale): clean side callout in upper third with subtle leader
        const isLeftHalf = cx <= (wallLeftX + wallRightX) / 2;
        const anchor = isLeftHalf ? "end" : "start";
        const edgeX = isLeftHalf ? wallLeftX : wallRightX;
        const rawX = edgeX + (isLeftHalf ? -16 : 16);
        const rawY = syTop + Math.min(renderedH * 0.18, 32);
        const boxW = Math.max(nameLen, matLen) + 6;
        const [lx, ly] = placeLabelBox(
          placedBoxes,
          rawX,
          rawY,
          boxW,
          showMatSub ? 28 : 16,
          isLeftHalf ? -1 : 1,
          -1,
          anchor,
        );
        const targetY = Math.min(syBot - 16, Math.max(syTop + 18, ly + 4));
        partLabelsSvg.push(
          `<line x1="${lx.toFixed(1)}" y1="${(ly + 3).toFixed(1)}" x2="${cx.toFixed(1)}" y2="${targetY.toFixed(1)}" stroke="#647c8e" stroke-width="1" stroke-dasharray="2 2" pointer-events="none" />`,
        );
        partLabelsSvg.push(
          `<circle cx="${cx.toFixed(1)}" cy="${targetY.toFixed(1)}" r="2.2" fill="#355066" pointer-events="none" />`,
        );
        partLabelsSvg.push(
          `<text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="${anchor}" font-size="${compact ? 14 : 12}" font-weight="700" fill="#102c42">${esc(surf.part_name)}</text>`,
        );
        if (showMatSub) {
          partLabelsSvg.push(
            `<text x="${lx.toFixed(1)}" y="${(ly + 13).toFixed(1)}" text-anchor="${anchor}" font-size="10" font-weight="550" fill="#355066">${esc(surf.material)}</text>`,
          );
        }
      }
    }
  }

  // 2. Curves (Contacts, Explicit BCs, Uncovered exteriors)
  const curvesSvg = [];
  const contactsSvg = [];
  const overlaySvg = [];
  const groupedLabels = new Map();
  const uncoveredBySide = new Map();
  const pendingContacts = [];

  for (const curve of curves) {
    const pathD = pointsToPath(curve.points, project);
    if (!pathD) continue;

    const rawObjIds = entityCurves[String(curve.tag)] || [];
    const hitIds = orderHitObjectIds(rawObjIds, index.objectsById);
    const hitAttr = esc(hitIds.join(","));
    const cls = classifyCurve(curve, rawObjIds, index.objectsById);
    const selected = isCurveSelected(
      curve.tag,
      rawObjIds,
      state.selectedId,
      selectedObj,
    );
    const ptr = curvePointerEventsFor(cls.category);
    const mid = polylineMidAndTangent(curve.points, project);
    const [nx, ny] = mid ? outwardNormal(curve, mid, index, project) : [0, -1];

    if (cls.category === "contact") {
      if (selected) {
        contactsSvg.push(
          `<path d="${pathD}" fill="none" stroke="#ffffff" stroke-width="13" stroke-linecap="round" pointer-events="none" />`,
        );
        contactsSvg.push(
          `<path d="${pathD}" fill="none" stroke="#006c76" stroke-width="10.5" stroke-linecap="round" pointer-events="none" />`,
        );
      }
      const haloW = selected ? 7.5 : 5;
      const seamColor = selected ? "#ffcf48" : "#d29210";
      const seamW = selected ? 4.2 : 2.6;
      contactsSvg.push(
        `<path d="${pathD}" fill="none" stroke="#103850" stroke-width="${haloW}" stroke-linecap="round" pointer-events="none" />`,
      );
      contactsSvg.push(
        `<path d="${pathD}" fill="none" stroke="${seamColor}" stroke-width="${seamW}" stroke-linecap="round" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${hitAttr}" pointer-events="${ptr}" />`,
      );
      contactsSvg.push(
        `<path d="${pathD}" fill="none" stroke="transparent" stroke-width="18" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${hitAttr}" pointer-events="${ptr}" />`,
      );

      if (cls.obj && mid) {
        pendingContacts.push({ cls, mid, selected });
      }
      continue;
    }

    if (cls.category === "uncovered") {
      if (selected) {
        curvesSvg.push(
          `<path d="${pathD}" fill="none" stroke="#ffffff" stroke-width="14" stroke-linecap="round" pointer-events="none" />`,
        );
        curvesSvg.push(
          `<path d="${pathD}" fill="none" stroke="#006c76" stroke-width="10.5" stroke-linecap="round" pointer-events="none" />`,
        );
      }
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="#fde68a" stroke-opacity="0.82" stroke-width="${selected ? 8 : 8}" stroke-linecap="round" pointer-events="none" />`,
      );
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="#d97706" stroke-width="${selected ? 5 : 4.5}" stroke-dasharray="3 4.5" stroke-linecap="round" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${hitAttr}" pointer-events="${ptr}" />`,
      );
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="transparent" stroke-width="16" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${hitAttr}" pointer-events="${ptr}" />`,
      );

      if (mid && (state.showLoads || selected)) {
        const sideKey = cls.obj?.meta?.side || `curve:${curve.tag}`;
        const bucket = uncoveredBySide.get(sideKey) || {
          side: cls.obj?.meta?.side || "",
          points: [],
          nx,
          ny,
        };
        bucket.points.push([mid.x, mid.y]);
        uncoveredBySide.set(sideKey, bucket);
      }
      continue;
    }

    if (cls.category === "adiabatic") {
      if (selected) {
        curvesSvg.push(
          `<path d="${pathD}" fill="none" stroke="#ffffff" stroke-width="12" stroke-linecap="round" pointer-events="none" />`,
        );
        curvesSvg.push(
          `<path d="${pathD}" fill="none" stroke="#006c76" stroke-width="8.5" stroke-linecap="round" pointer-events="none" />`,
        );
      }
      const stroke = cls.color;
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="${stroke}" stroke-width="${selected ? 4.5 : 3.5}" stroke-dasharray="7 4" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${hitAttr}" pointer-events="${ptr}" />`,
      );
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="transparent" stroke-width="15" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${hitAttr}" pointer-events="${ptr}" />`,
      );

      if (state.showLoads) {
        const ticks = samplePointsAlongCurve(curve.points, project, [0.25, 0.5, 0.75]);
        for (const [px, py] of ticks) {
          const hx = px + (nx * 7 - mid.tx * 4);
          const hy = py + (ny * 7 - mid.ty * 4);
          overlaySvg.push(
            `<line x1="${px.toFixed(1)}" y1="${py.toFixed(1)}" x2="${hx.toFixed(1)}" y2="${hy.toFixed(1)}" stroke="${stroke}" stroke-width="1.5" pointer-events="none" />`,
          );
        }
        if (cls.obj && mid) {
          const entry = groupedLabels.get(cls.obj.id) || {
            obj: cls.obj,
            category: "adiabatic",
            color: stroke,
            xs: [],
            ys: [],
            nx,
            ny,
          };
          entry.xs.push(mid.x);
          entry.ys.push(mid.y);
          groupedLabels.set(cls.obj.id, entry);
        }
      }
      continue;
    }

    if (
      cls.category === "fixed_temp" ||
      cls.category === "heat_flux" ||
      cls.category === "convection" ||
      cls.category === "other_bc"
    ) {
      if (selected) {
        // High-contrast selection outline independent of hot (red) / cold (blue) colors
        curvesSvg.push(
          `<path d="${pathD}" fill="none" stroke="#ffffff" stroke-width="13" stroke-linecap="round" pointer-events="none" />`,
        );
        curvesSvg.push(
          `<path d="${pathD}" fill="none" stroke="#006c76" stroke-width="9.5" stroke-linecap="round" pointer-events="none" />`,
        );
      }
      const stroke = cls.color;
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="${stroke}" stroke-width="${selected ? 5 : 5.5}" stroke-linecap="round" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${hitAttr}" pointer-events="${ptr}" />`,
      );
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="transparent" stroke-width="16" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${hitAttr}" pointer-events="${ptr}" />`,
      );

      if (state.showLoads && mid) {
        // UX-06: Reserve directional arrows strictly for HeatFlux / HeatFlow BCs!
        if (cls.category === "heat_flux") {
          const arrowPts = samplePointsAlongCurve(
            curve.points,
            project,
            [0.2, 0.4, 0.6, 0.8],
          );
          const fluxVal = cls.obj?.meta?.flux_W_m2 ?? cls.obj?.meta?.power_W;
          const inward = fluxVal == null || fluxVal >= 0;
          for (const [px, py] of arrowPts) {
            const sx = px + nx * (inward ? 34 : 8);
            const sy = py + ny * (inward ? 34 : 8);
            const ex = px + nx * (inward ? 8 : 34);
            const ey = py + ny * (inward ? 8 : 34);
            const dirX = inward ? -nx : nx;
            const dirY = inward ? -ny : ny;
            const ax = ex - dirX * 7;
            const ay = ey - dirY * 7;
            const px1 = ax - dirY * 4;
            const py1 = ay + dirX * 4;
            const px2 = ax + dirY * 4;
            const py2 = ay - dirX * 4;
            overlaySvg.push(
              `<line x1="${sx.toFixed(1)}" y1="${sy.toFixed(1)}" x2="${ex.toFixed(1)}" y2="${ey.toFixed(1)}" stroke="${stroke}" stroke-width="1.8" pointer-events="none" />`,
            );
            overlaySvg.push(
              `<polygon points="${ex.toFixed(1)},${ey.toFixed(1)} ${px1.toFixed(1)},${py1.toFixed(1)} ${px2.toFixed(1)},${py2.toFixed(1)}" fill="${stroke}" pointer-events="none" />`,
            );
          }
        } else if (cls.category === "convection") {
          const ticks = samplePointsAlongCurve(curve.points, project, [0.25, 0.5, 0.75]);
          for (const [px, py] of ticks) {
            const hx = px + nx * 8;
            const hy = py + ny * 8;
            overlaySvg.push(
              `<circle cx="${hx.toFixed(1)}" cy="${hy.toFixed(1)}" r="2.8" fill="none" stroke="${stroke}" stroke-width="1.4" pointer-events="none" />`,
            );
          }
        }

        if (cls.obj) {
          const entry = groupedLabels.get(cls.obj.id) || {
            obj: cls.obj,
            category: cls.category,
            color: stroke,
            xs: [],
            ys: [],
            nx,
            ny,
          };
          entry.xs.push(mid.x);
          entry.ys.push(mid.y);
          groupedLabels.set(cls.obj.id, entry);
        }
      }
      continue;
    }

    // Plain curve
    curvesSvg.push(
      `<path d="${pathD}" fill="none" stroke="${selected ? "#006c76" : "#537080"}" stroke-width="${selected ? 4 : 1.5}" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${hitAttr}" pointer-events="${ptr}" />`,
    );
  }

  // Render grouped explicit BC labels cleanly outside the wall
  for (const entry of groupedLabels.values()) {
    const avgX = entry.xs.reduce((a, b) => a + b, 0) / entry.xs.length;
    const avgY = entry.ys.reduce((a, b) => a + b, 0) / entry.ys.length;
    const { obj, color, nx, ny, category } = entry;

    if (category === "adiabatic") {
      if (tight && ny > 0) continue; // Keep hatch marks; omit redundant bottom pill in tight panes
      const text = compact ? "Insulated · q = 0" : `${obj.name} · explicit q = 0`;
      const boxW = Math.max(compact ? 108 : 132, text.length * (compact ? 6.6 : 6.1) + 14);
      const [lx, ly] = placeLabelBox(
        placedBoxes,
        avgX + nx * 24,
        avgY + ny * 24,
        boxW,
        20,
        nx,
        ny,
      );
      overlaySvg.push(
        `<rect x="${(lx - boxW / 2).toFixed(1)}" y="${(ly - 10).toFixed(1)}" width="${boxW.toFixed(1)}" height="20" rx="4" fill="#f3f7f9" stroke="#adc0cc" stroke-width="1" pointer-events="none" />`,
      );
      overlaySvg.push(
        `<text x="${lx.toFixed(1)}" y="${(ly + 3.5).toFixed(1)}" text-anchor="middle" font-size="${compact ? 11.5 : 10.5}" font-weight="600" fill="${color}">${esc(text)}</text>`,
      );
    } else {
      const valueText =
        obj.meta?.bc_kind === "FixedTemperature" &&
        typeof obj.meta?.temperature_K === "number"
          ? formatTemp(obj.meta.temperature_K, state.tempUnit)
          : normalizeUnits(obj.subtitle || obj.kind);
      const anchor = nx < -0.35 ? "end" : nx > 0.35 ? "start" : "middle";
      const offsetX = category === "heat_flux" ? 42 : 16;
      const offsetY = category === "heat_flux" ? 44 : 26;
      const rawX = avgX + nx * (anchor === "middle" ? 18 : offsetX);
      const rawY = avgY + ny * (anchor === "middle" ? offsetY : 0);
      const showSubName = !tight;
      const boxW = Math.max(valueText.length * 8.6, showSubName ? obj.name.length * 6.5 : 0) + 6;
      const [lx, ly] = placeLabelBox(
        placedBoxes,
        rawX,
        rawY,
        boxW,
        showSubName ? 30 : 18,
        nx,
        ny,
        anchor,
      );
      overlaySvg.push(
        `<text x="${lx.toFixed(1)}" y="${(ly - (showSubName ? 2 : -4)).toFixed(1)}" text-anchor="${anchor}" font-size="${compact ? 16 : 15}" font-weight="750" fill="${color}">${esc(valueText)}</text>`,
      );
      if (showSubName) {
        overlaySvg.push(
          `<text x="${lx.toFixed(1)}" y="${(ly + 13).toFixed(1)}" text-anchor="${anchor}" font-size="${compact ? 12 : 11.5}" font-weight="600" fill="${color}">${esc(obj.name)}</text>`,
        );
      }
    }
  }

  // Render uncovered exterior warning pills (grouped cleanly per edge side)
  for (const bucket of uncoveredBySide.values()) {
    const avgX = bucket.points.reduce((a, p) => a + p[0], 0) / bucket.points.length;
    const avgY = bucket.points.reduce((a, p) => a + p[1], 0) / bucket.points.length;
    const count = bucket.points.length;
    const label =
      count > 1
        ? `⚠ Uncovered · implicit q = 0 (${count} segments)`
        : "⚠ Uncovered · implicit q = 0";
    const boxW = Math.max(158, label.length * 6.1 + 18);
    const [lx, ly] = placeLabelBox(
      placedBoxes,
      avgX + bucket.nx * 28,
      avgY + bucket.ny * 28,
      boxW,
      21,
      bucket.nx,
      bucket.ny,
    );
    for (const [px, py] of bucket.points) {
      overlaySvg.push(
        `<line x1="${px.toFixed(1)}" y1="${py.toFixed(1)}" x2="${lx.toFixed(1)}" y2="${(ly + (ly < py ? 10 : -10)).toFixed(1)}" stroke="#d97706" stroke-width="1.2" stroke-dasharray="2 2" pointer-events="none" />`,
      );
    }
    overlaySvg.push(
      `<rect x="${(lx - boxW / 2).toFixed(1)}" y="${(ly - 10.5).toFixed(1)}" width="${boxW.toFixed(1)}" height="21" rx="5" fill="#fff4dc" stroke="#e09a2b" stroke-width="1.2" pointer-events="none" />`,
    );
    overlaySvg.push(
      `<text x="${lx.toFixed(1)}" y="${(ly + 3.5).toFixed(1)}" text-anchor="middle" font-size="10.5" font-weight="700" fill="#9a4d00">${esc(label)}</text>`,
    );
  }

  // Render contact side markers (on selection or Layers toggle, NO repeated names) & badge (collision-free)
  for (const { cls, mid, selected } of pendingContacts) {
    const showMarkers = selected || state.showContactMarkers;
    if (showMarkers) {
      const markers = cls.obj.geometry_ref?.side_markers || [];
      for (const m of markers) {
        if (typeof m.x !== "number" || typeof m.y !== "number") continue;
        const [mx, my] = project(m.x, m.y);
        overlaySvg.push(
          `<line x1="${mid.x.toFixed(1)}" y1="${mid.y.toFixed(1)}" x2="${mx.toFixed(1)}" y2="${my.toFixed(1)}" stroke="#0f354a" stroke-width="1.2" stroke-dasharray="2 2" pointer-events="none" />`,
        );
        overlaySvg.push(
          `<circle cx="${mx.toFixed(1)}" cy="${my.toFixed(1)}" r="4.5" fill="#fbc548" stroke="#0f354a" stroke-width="2" pointer-events="none" />`,
        );
      }
    }

    const showBadge =
      selected ||
      activeStage === "review" ||
      cls.obj.id === openPropTargetId;
    if (showBadge) {
      const subText = normalizeUnits(cls.obj.subtitle || "Contact");
      const badgeText = compact
        ? `${cls.obj.name} · ${subText.replace(/\s*W\/\(m²·K\)/, "")}`
        : `${cls.obj.name} · ${subText}`;
      const boxW = Math.max(compact ? 104 : 136, badgeText.length * (compact ? 7.2 : 6.5) + 18);
      const boxH = 24;
      const anchorY = showMarkers ? mid.y + 22 : mid.y;

      const candidates = [
        [wallRightX + 18 + boxW / 2, Math.min(SVG_H - 42, wallBotY - 38)],
        [wallRightX + 18 + boxW / 2, Math.max(24, wallTopY + 78)],
        [wallLeftX - 18 - boxW / 2, Math.min(SVG_H - 42, wallBotY - 38)],
        [mid.x + 86, Math.max(24, wallTopY - 52)],
      ];

      let chosen = null;
      for (const [cx0, cy0] of candidates) {
        const cx = Math.max(boxW / 2 + 8, Math.min(SVG_W - boxW / 2 - 8, cx0));
        const cy = Math.max(boxH / 2 + 8, Math.min(SVG_H - boxH / 2 - 8, cy0));
        const candBox = makeBox(cx, cy, boxW, boxH, "middle");
        if (!placedBoxes.some((b) => boxesOverlap(candBox, b))) {
          placedBoxes.push(candBox);
          chosen = [cx, cy];
          break;
        }
      }
      if (!chosen) {
        chosen = placeLabelBox(
          placedBoxes,
          wallRightX + 18 + boxW / 2,
          wallBotY - 38,
          boxW,
          boxH,
          1,
          1,
        );
      }

      const [callX, callY] = chosen;
      const leaderEndX =
        callX > mid.x
          ? callX - boxW / 2
          : callX < mid.x
            ? callX + boxW / 2
            : callX;
      overlaySvg.push(
        `<circle cx="${mid.x.toFixed(1)}" cy="${anchorY.toFixed(1)}" r="5.5" fill="#fbc548" stroke="#0f354a" stroke-width="2.3" pointer-events="none" />`,
      );
      overlaySvg.push(
        `<line x1="${mid.x.toFixed(1)}" y1="${anchorY.toFixed(1)}" x2="${leaderEndX.toFixed(1)}" y2="${callY.toFixed(1)}" stroke="#102f46" stroke-width="1.5" pointer-events="none" />`,
      );
      overlaySvg.push(
        `<rect x="${(callX - boxW / 2).toFixed(1)}" y="${(callY - boxH / 2).toFixed(1)}" width="${boxW.toFixed(1)}" height="${boxH}" rx="6" fill="#12364d" pointer-events="none" />`,
      );
      overlaySvg.push(
        `<text x="${callX.toFixed(1)}" y="${(callY + 4).toFixed(1)}" text-anchor="middle" font-size="11.5" font-weight="650" fill="#ffffff">${esc(badgeText)}</text>`,
      );
    }
  }

  // 3. UX-07: Independent slab horizontal dimensions + vertical height dimension
  const dimsSvg = [];
  if (state.showLabels && surfaces.length) {
    const dimY = Math.min(
      SVG_H - 22,
      Math.max(wallBotY + 38, ...placedBoxes.map((b) => b.y1 + 14)),
    );
    const slabs = detectSideBySideSlabs(surfaces);

    if (slabs) {
      // Independent width tick per slab
      for (let i = 0; i < slabs.length; i++) {
        const sb = slabs[i].bbox_m;
        const [sx0] = project(sb[0], sb[1]);
        const [sx1] = project(sb[2], sb[3]);
        const widthMm = formatNumber((sb[2] - sb[0]) * 1000, 4);
        const segW = Math.abs(sx1 - sx0);

        dimsSvg.push(
          `<line x1="${sx0.toFixed(1)}" y1="${(dimY - 5).toFixed(1)}" x2="${sx0.toFixed(1)}" y2="${(dimY + 5).toFixed(1)}" stroke="#5c7588" stroke-width="1.2" />`,
        );
        if (i === slabs.length - 1) {
          dimsSvg.push(
            `<line x1="${sx1.toFixed(1)}" y1="${(dimY - 5).toFixed(1)}" x2="${sx1.toFixed(1)}" y2="${(dimY + 5).toFixed(1)}" stroke="#5c7588" stroke-width="1.2" />`,
          );
        }
        dimsSvg.push(
          `<line x1="${sx0.toFixed(1)}" y1="${dimY.toFixed(1)}" x2="${sx1.toFixed(1)}" y2="${dimY.toFixed(1)}" stroke="#5c7588" stroke-width="1.2" />`,
        );

        let lx = (sx0 + sx1) / 2;
        let ly = dimY + 15;
        let anchor = "middle";
        if (segW < 52) {
          if (slabs.length === 2) {
            anchor = i === 0 ? "end" : "start";
            lx = i === 0 ? sx1 - 6 : sx0 + 6;
          } else {
            ly = dimY + 14 + (i % 2) * 13;
          }
        }
        dimsSvg.push(
          `<text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="${anchor}" font-size="11.5" font-weight="600" fill="#466073">${esc(widthMm)} mm</text>`,
        );
      }
    } else {
      // Arbitrary non-wall geometry: overall x × y extent
      const dxMm = formatNumber((geoXmax - geoXmin) * 1000, 4);
      const dyMm = formatNumber((geoYmax - geoYmin) * 1000, 4);
      dimsSvg.push(
        `<line x1="${wallLeftX.toFixed(1)}" y1="${(dimY - 5).toFixed(1)}" x2="${wallLeftX.toFixed(1)}" y2="${(dimY + 5).toFixed(1)}" stroke="#5c7588" stroke-width="1.2" />`,
      );
      dimsSvg.push(
        `<line x1="${wallRightX.toFixed(1)}" y1="${(dimY - 5).toFixed(1)}" x2="${wallRightX.toFixed(1)}" y2="${(dimY + 5).toFixed(1)}" stroke="#5c7588" stroke-width="1.2" />`,
      );
      dimsSvg.push(
        `<line x1="${wallLeftX.toFixed(1)}" y1="${dimY.toFixed(1)}" x2="${wallRightX.toFixed(1)}" y2="${dimY.toFixed(1)}" stroke="#5c7588" stroke-width="1.2" />`,
      );
      dimsSvg.push(
        `<text x="${((wallLeftX + wallRightX) / 2).toFixed(1)}" y="${(dimY + 15).toFixed(1)}" text-anchor="middle" font-size="11.5" font-weight="600" fill="#466073">${esc(dxMm)} × ${esc(dyMm)} mm</text>`,
      );
    }

    // Vertical height dimension on outer left (clear of left BC labels)
    const heightSpan = Math.abs(wallBotY - wallTopY);
    if (heightSpan > 44) {
      const leftBoxes = placedBoxes.filter((b) => b.x0 < wallLeftX);
      const minLeftX = leftBoxes.length
        ? Math.min(...leftBoxes.map((b) => b.x0))
        : wallLeftX;
      const vDimX = Math.max(36, minLeftX - 24);
      const dyMm = formatNumber((geoYmax - geoYmin) * 1000, 4);
      const vMidY = (wallTopY + wallBotY) / 2;
      const pillW = Math.max(46, dyMm.length * 6.5 + 24);

      dimsSvg.push(
        `<line x1="${(vDimX - 5).toFixed(1)}" y1="${wallTopY.toFixed(1)}" x2="${(wallLeftX - 6).toFixed(1)}" y2="${wallTopY.toFixed(1)}" stroke="#8ea3b2" stroke-width="0.9" stroke-dasharray="3 3" />`,
      );
      dimsSvg.push(
        `<line x1="${(vDimX - 5).toFixed(1)}" y1="${wallBotY.toFixed(1)}" x2="${(wallLeftX - 6).toFixed(1)}" y2="${wallBotY.toFixed(1)}" stroke="#8ea3b2" stroke-width="0.9" stroke-dasharray="3 3" />`,
      );
      dimsSvg.push(
        `<line x1="${vDimX.toFixed(1)}" y1="${wallTopY.toFixed(1)}" x2="${vDimX.toFixed(1)}" y2="${wallBotY.toFixed(1)}" stroke="#5c7588" stroke-width="1.2" />`,
      );
      dimsSvg.push(
        `<line x1="${(vDimX - 5).toFixed(1)}" y1="${wallTopY.toFixed(1)}" x2="${(vDimX + 5).toFixed(1)}" y2="${wallTopY.toFixed(1)}" stroke="#5c7588" stroke-width="1.2" />`,
      );
      dimsSvg.push(
        `<line x1="${(vDimX - 5).toFixed(1)}" y1="${wallBotY.toFixed(1)}" x2="${(vDimX + 5).toFixed(1)}" y2="${wallBotY.toFixed(1)}" stroke="#5c7588" stroke-width="1.2" />`,
      );
      dimsSvg.push(
        `<rect x="${(vDimX - pillW / 2).toFixed(1)}" y="${(vMidY - 9).toFixed(1)}" width="${pillW.toFixed(1)}" height="18" rx="4" fill="#edf3f7" stroke="#c8d6e0" stroke-width="0.9" />`,
      );
      dimsSvg.push(
        `<text x="${vDimX.toFixed(1)}" y="${(vMidY + 3.5).toFixed(1)}" text-anchor="middle" font-size="11" font-weight="600" fill="#466073">${esc(dyMm)} mm</text>`,
      );
    }
  }

  dom.graphic.innerHTML = `<g id="vp-stage" transform="translate(${state.panX.toFixed(2)} ${state.panY.toFixed(2)}) translate(${CX} ${CY}) scale(${state.zoom.toFixed(4)}) translate(${-CX} ${-CY})">${partsSvg.join("")}${curvesSvg.join("")}${contactsSvg.join("")}${partLabelsSvg.join("")}${overlaySvg.join("")}${dimsSvg.join("")}</g>`;

  dom.drawing.classList.toggle("no-grid", !state.showGrid);

  // Mode banner (honest unavailability in Mesh or Temperature mode; geometry stays visible)
  if (state.viewMode === "Mesh") {
    dom.modeBanner.hidden = false;
    dom.modeBanner.innerHTML =
      "<strong>Mesh display unavailable</strong> — boundary geometry is shown below; no finite-element mesh is loaded.";
  } else if (state.viewMode === "Temperature") {
    dom.modeBanner.hidden = false;
    dom.modeBanner.innerHTML =
      "<strong>Temperature field unavailable</strong> — no solved field is loaded; geometry and boundary conditions remain selectable.";
  } else {
    dom.modeBanner.hidden = true;
    dom.modeBanner.textContent = "";
  }

  // Toolbar scale button label
  if (proj.potentialFactor <= 1) {
    dom.scaleBtn.textContent = "True scale (1:1)";
    dom.scaleBtn.disabled = true;
    dom.scaleBtn.title = "Geometry aspect ratio fits cleanly at true 1:1 scale";
  } else {
    dom.scaleBtn.disabled = false;
    dom.scaleBtn.textContent =
      state.stretchMode === "auto"
        ? "True scale"
        : `Stretch ×${proj.potentialFactor}`;
    dom.scaleBtn.title =
      state.stretchMode === "auto"
        ? `Switch from schematic stretch ×${proj.stretchFactor} to true 1:1 scale`
        : `Switch to schematic stretch ×${proj.potentialFactor} for slender geometry`;
  }

  // Non-overlapping viewport footer legend (UX-07, UX-12)
  const meta = snapshot.meta || {};
  const depthChip =
    meta.depth_m != null
      ? `Depth: ${formatNumber(meta.depth_m * 1000, 4)} mm`
      : meta.analysis === "axisymmetric"
        ? "Axisymmetric"
        : "Planar";

  const chips = [];
  if (proj.stretchFactor > 1) {
    chips.push(
      `<span class="legend-chip stretch-note">Schematic stretch ×${proj.stretchFactor} (${proj.stretchAxis}-axis) · physical measurements unchanged</span>`,
    );
  } else {
    chips.push('<span class="legend-chip">True scale (1:1)</span>');
  }
  chips.push(`<span class="legend-chip">${esc(depthChip)}</span>`);
  chips.push(
    `<span class="legend-chip">${selectedObj ? `Selected: <b>${esc(selectedObj.name)}</b>` : "No selection"}</span>`,
  );

  const uncovCount = Number(meta.counts?.uncovered_exteriors || 0);
  const uncovGroups = Number(meta.counts?.uncovered_edge_groups || 0);
  if (uncovCount > 0) {
    const uncovText =
      uncovGroups > 0
        ? `⚠ ${uncovGroups} uncovered edge (${uncovCount} segment${uncovCount === 1 ? "" : "s"}) · implicit q = 0`
        : `⚠ ${uncovCount} uncovered exterior${uncovCount === 1 ? "" : "s"} · implicit q = 0`;
    chips.push(`<span class="legend-chip stretch-note">${esc(uncovText)}</span>`);
  }
  dom.legend.innerHTML = chips.join("");
}

/**
 * Attach pointer pan, wheel zoom, and hit-test selection handlers to the SVG canvas.
 */
export function wireViewportInteraction(dom, store, onSelectObject) {
  const svg = dom.graphic;
  let dragStart = null;
  let moved = false;

  const toSvgPoint = (e) => {
    const ctm = svg.getScreenCTM();
    if (!ctm) return { x: 0, y: 0 };
    return new DOMPoint(e.clientX, e.clientY).matrixTransform(ctm.inverse());
  };

  svg.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 && e.button !== 1) return;
    const state = store.getState();
    const isPanTool = state.selectionFilter === "Pan" || e.button === 1;
    const hitEl = e.target.closest?.("[data-hit]");
    if (isPanTool || !hitEl) {
      dragStart = {
        pt: toSvgPoint(e),
        panX: state.panX,
        panY: state.panY,
        isPanTool,
      };
      moved = false;
      svg.setPointerCapture(e.pointerId);
    }
  });

  svg.addEventListener("pointermove", (e) => {
    if (!dragStart || !svg.hasPointerCapture(e.pointerId)) return;
    const pt = toSvgPoint(e);
    const dx = pt.x - dragStart.pt.x;
    const dy = pt.y - dragStart.pt.y;
    if (Math.hypot(dx, dy) > 3) {
      moved = true;
      store.setState({
        panX: dragStart.panX + dx,
        panY: dragStart.panY + dy,
      });
    }
  });

  svg.addEventListener("pointerup", (e) => {
    if (dragStart && svg.hasPointerCapture(e.pointerId)) {
      svg.releasePointerCapture(e.pointerId);
    }
    const wasMoved = moved;
    const wasPanTool = dragStart?.isPanTool;
    dragStart = null;
    moved = false;
    if (wasMoved || wasPanTool) return;

    const hitEl = e.target.closest?.("[data-hit]");
    if (!hitEl) {
      onSelectObject(null);
      return;
    }
    const rawIds = hitEl.getAttribute("data-obj-ids") || "";
    const ids = rawIds.split(",").filter(Boolean);
    const objectsById = store.getState().index?.objectsById;
    const chosenId = objectsById
      ? orderHitObjectIds(ids, objectsById)[0] || null
      : ids[0] || null;
    onSelectObject(chosenId);
  });

  svg.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      const state = store.getState();
      const factor = e.deltaY < 0 ? 1.14 : 0.88;
      const nextZoom = Math.max(0.35, Math.min(8, state.zoom * factor));
      store.setState({ zoom: nextZoom });
    },
    { passive: false },
  );
}
