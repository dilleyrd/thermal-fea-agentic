/**
 * SVG engineering viewport for ThermalFEA Workbench (Increment 1).
 * Drives all geometry strictly from `snapshot.geometry` and `snapshot.entity_map`
 * using Y-up engineering coordinates (y_svg = -y_m).
 */

import { formatNumber, formatTemp } from "./state.js";

const SVG_W = 600;
const SVG_H = 500;
const CX = 300;
const CY = 248;
const PAD_X = 114;
const PAD_Y = 74;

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

  if (stretchMode === "auto") {
    const ratioYX = wy / wx;
    const ratioXY = wx / wy;
    if (ratioYX >= 2.2) {
      stretchAxis = "x";
      stretchFactor = pickStretchFactor(ratioYX);
    } else if (ratioXY >= 2.2) {
      stretchAxis = "y";
      stretchFactor = pickStretchFactor(ratioXY);
    }
  } else {
    // Still compute whether the geometry is slender so the toggle button knows its factor.
    const ratioYX = wy / wx;
    const ratioXY = wx / wy;
    if (ratioYX >= 2.2) {
      stretchAxis = "x";
    } else if (ratioXY >= 2.2) {
      stretchAxis = "y";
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
    wy / wx >= 2.2
      ? pickStretchFactor(wy / wx)
      : wx / wy >= 2.2
        ? pickStretchFactor(wx / wy)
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
    // Prefer bringing rendered aspect close to 1.0–1.5 without squashing below 0.7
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

function classifyCurve(curve, objIds, objectsById) {
  const primary = objIds.length ? objectsById.get(objIds[0]) : null;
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
  if (primary.group === "Loads & conditions") {
    return {
      category: "other_bc",
      obj: primary,
      color: primary.swatch_color || "#2c7fb8",
    };
  }
  return { category: "plain", obj: primary, color: "#537080" };
}

/**
 * Simple non-overlapping label placement helper.
 */
function placeLabelBox(placedBoxes, cx, cy, w, h, nx, ny) {
  let x = cx;
  let y = cy;
  const stepX = Math.abs(nx) > 0.25 ? Math.sign(nx) * 14 : 0;
  const stepY = Math.abs(ny) >= 0.25 ? Math.sign(ny) * 20 : 18;
  for (let attempt = 0; attempt < 5; attempt++) {
    const box = {
      x0: x - w / 2 - 3,
      y0: y - h / 2 - 2,
      x1: x + w / 2 + 3,
      y1: y + h / 2 + 2,
    };
    const collides = placedBoxes.some(
      (b) => !(box.x1 < b.x0 || box.x0 > b.x1 || box.y1 < b.y0 || box.y0 > b.y1),
    );
    if (!collides) {
      placedBoxes.push(box);
      return [x, y];
    }
    x += stepX;
    y += stepY;
  }
  placedBoxes.push({ x0: x - w / 2, y0: y - h / 2, x1: x + w / 2, y1: y + h / 2 });
  return [x, y];
}

/**
 * Render the interactive SVG viewport, toolbar labels, mode banner, and legend.
 */
export function renderViewport(dom, state) {
  const { snapshot, index } = state;
  if (!snapshot || !index) {
    dom.graphic.innerHTML = "";
    dom.modeBanner.hidden = true;
    dom.legend.innerHTML = "";
    return;
  }

  const proj = computeProjection(snapshot, state.stretchMode);
  const { project, bbox } = proj;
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

  // 1. Surfaces (2D Part domains)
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
    const strokeW = selected ? 3.5 : 1.3;

    partsSvg.push(
      `<path d="${pathD}" fill="${esc(fill)}" fill-opacity="${fillOpacity}" fill-rule="evenodd" stroke="${stroke}" stroke-width="${strokeW}" stroke-linejoin="round" data-hit="surface" data-tag="${Number(surf.tag)}" data-obj-ids="${esc(objIds.join(","))}" pointer-events="${surfPointerEvents}" />`,
    );

    if (state.showLabels && Array.isArray(surf.center_m) && surf.part_name) {
      const [cx, cy] = project(surf.center_m[0], surf.center_m[1]);
      const sb = surf.bbox_m || [0, 0, 0, 0];
      const [bx0] = project(sb[0], sb[1]);
      const [bx1] = project(sb[2], sb[3]);
      const renderedW = Math.abs(bx1 - bx0);
      if (renderedW >= 54) {
        partLabelsSvg.push(
          `<text x="${cx.toFixed(1)}" y="${(cy - 18).toFixed(1)}" text-anchor="middle" font-size="13" font-weight="700" fill="#102c42">${esc(surf.part_name)}</text>`,
        );
        if (surf.material && renderedW >= 58) {
          partLabelsSvg.push(
            `<text x="${cx.toFixed(1)}" y="${(cy - 3).toFixed(1)}" text-anchor="middle" font-size="10" font-weight="550" fill="#355066">${esc(surf.material)}</text>`,
          );
        }
      } else {
        // Slender part in True scale: place clean compact label above surface
        const [lx, ly] = placeLabelBox(
          placedBoxes,
          cx,
          project(sb[0], sb[3])[1] - 18,
          surf.part_name.length * 6.8 + 10,
          16,
          0,
          -1,
        );
        partLabelsSvg.push(
          `<text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="middle" font-size="11" font-weight="700" fill="#102c42">${esc(surf.part_name)}</text>`,
        );
      }
    }
  }

  // 2. Curves (Contacts, Explicit BCs, Uncovered exteriors)
  const curvesSvg = [];
  const contactsSvg = [];
  const overlaySvg = [];
  const groupedLabels = new Map();

  for (const curve of curves) {
    const pathD = pointsToPath(curve.points, project);
    if (!pathD) continue;

    const objIds = entityCurves[String(curve.tag)] || [];
    const cls = classifyCurve(curve, objIds, index.objectsById);
    const selected = isCurveSelected(
      curve.tag,
      objIds,
      state.selectedId,
      selectedObj,
    );
    const ptr = curvePointerEventsFor(cls.category);
    const mid = polylineMidAndTangent(curve.points, project);
    const [nx, ny] = mid ? outwardNormal(curve, mid, index, project) : [0, -1];

    if (cls.category === "contact") {
      const haloW = selected ? 10 : 5;
      const seamColor = selected ? "#ffcf48" : "#d29210";
      const seamW = selected ? 5 : 2.6;
      contactsSvg.push(
        `<path d="${pathD}" fill="none" stroke="#103850" stroke-width="${haloW}" stroke-linecap="round" pointer-events="none" />`,
      );
      contactsSvg.push(
        `<path d="${pathD}" fill="none" stroke="${seamColor}" stroke-width="${seamW}" stroke-linecap="round" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${esc(objIds.join(","))}" pointer-events="${ptr}" />`,
      );
      contactsSvg.push(
        `<path d="${pathD}" fill="none" stroke="transparent" stroke-width="18" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${esc(objIds.join(","))}" pointer-events="${ptr}" />`,
      );

      // Render backend side_markers + callout when selected or on Review stage
      const showMarkers =
        selected ||
        activeStage === "review" ||
        (cls.obj && cls.obj.id === openPropTargetId);
      if (showMarkers && cls.obj && mid) {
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
          if (m.part) {
            const dxSign = mx >= mid.x ? 1 : -1;
            overlaySvg.push(
              `<text x="${(mx + dxSign * 8).toFixed(1)}" y="${(my + 14).toFixed(1)}" text-anchor="${dxSign > 0 ? "start" : "end"}" font-size="10.5" font-weight="650" fill="#18364a">${esc(m.part)}</text>`,
            );
          }
        }
        // Contact callout pill
        const badgeText = `${cls.obj.name} · ${cls.obj.subtitle || "Contact"}`;
        const boxW = Math.max(120, badgeText.length * 6.8 + 18);
        const callX = Math.min(SVG_W - boxW / 2 - 10, mid.x + 76);
        const callY = Math.max(36, mid.y - 44);
        overlaySvg.push(
          `<circle cx="${mid.x.toFixed(1)}" cy="${mid.y.toFixed(1)}" r="6" fill="#fbc548" stroke="#0f354a" stroke-width="2.5" pointer-events="none" />`,
        );
        overlaySvg.push(
          `<line x1="${mid.x.toFixed(1)}" y1="${mid.y.toFixed(1)}" x2="${callX.toFixed(1)}" y2="${callY.toFixed(1)}" stroke="#102f46" stroke-width="1.6" pointer-events="none" />`,
        );
        overlaySvg.push(
          `<rect x="${(callX - boxW / 2).toFixed(1)}" y="${(callY - 14).toFixed(1)}" width="${boxW.toFixed(1)}" height="24" rx="6" fill="#12364d" pointer-events="none" />`,
        );
        overlaySvg.push(
          `<text x="${callX.toFixed(1)}" y="${(callY + 2).toFixed(1)}" text-anchor="middle" font-size="11.5" font-weight="650" fill="#ffffff">${esc(badgeText)}</text>`,
        );
      }
      continue;
    }

    if (cls.category === "uncovered") {
      // Unmistakable amber warning dotted/dashed stroke + halo
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="#fde68a" stroke-opacity="0.7" stroke-width="${selected ? 11 : 8}" stroke-linecap="round" pointer-events="none" />`,
      );
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="${selected ? "#006c76" : "#d97706"}" stroke-width="${selected ? 6.5 : 4.5}" stroke-dasharray="3 4.5" stroke-linecap="round" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${esc(objIds.join(","))}" pointer-events="${ptr}" />`,
      );
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="transparent" stroke-width="16" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${esc(objIds.join(","))}" pointer-events="${ptr}" />`,
      );

      if (mid && (state.showLoads || selected)) {
        const label = "⚠ Uncovered · implicit q=0";
        const boxW = 148;
        const rawX = mid.x + nx * 28;
        const rawY = mid.y + ny * 28;
        const [lx, ly] = placeLabelBox(placedBoxes, rawX, rawY, boxW, 20, nx, ny);
        overlaySvg.push(
          `<line x1="${mid.x.toFixed(1)}" y1="${mid.y.toFixed(1)}" x2="${lx.toFixed(1)}" y2="${ly.toFixed(1)}" stroke="#d97706" stroke-width="1.2" stroke-dasharray="2 2" pointer-events="none" />`,
        );
        overlaySvg.push(
          `<rect x="${(lx - boxW / 2).toFixed(1)}" y="${(ly - 10).toFixed(1)}" width="${boxW}" height="20" rx="5" fill="#fff4dc" stroke="#e09a2b" stroke-width="1.2" pointer-events="none" />`,
        );
        overlaySvg.push(
          `<text x="${lx.toFixed(1)}" y="${(ly + 4).toFixed(1)}" text-anchor="middle" font-size="10.5" font-weight="700" fill="#9a4d00">${esc(label)}</text>`,
        );
      }
      continue;
    }

    if (cls.category === "adiabatic") {
      // Explicit adiabatic: crisp teal-slate dashed stroke + outward insulation ticks
      const stroke = selected ? "#006c76" : cls.color;
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="${stroke}" stroke-width="${selected ? 6 : 3.5}" stroke-dasharray="7 4" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${esc(objIds.join(","))}" pointer-events="${ptr}" />`,
      );
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="transparent" stroke-width="15" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${esc(objIds.join(","))}" pointer-events="${ptr}" />`,
      );

      if (state.showLoads) {
        const ticks = samplePointsAlongCurve(curve.points, project, [0.25, 0.5, 0.75]);
        for (const [px, py] of ticks) {
          const hx = px + (nx * 6 - mid.tx * 4);
          const hy = py + (ny * 6 - mid.ty * 4);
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

    if (cls.category === "fixed_temp" || cls.category === "other_bc") {
      const stroke = selected ? "#006c76" : cls.color;
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="${stroke}" stroke-width="${selected ? 7 : 5}" stroke-linecap="round" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${esc(objIds.join(","))}" pointer-events="${ptr}" />`,
      );
      curvesSvg.push(
        `<path d="${pathD}" fill="none" stroke="transparent" stroke-width="16" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${esc(objIds.join(","))}" pointer-events="${ptr}" />`,
      );

      if (state.showLoads && mid) {
        const arrowPts = samplePointsAlongCurve(
          curve.points,
          project,
          [0.18, 0.34, 0.66, 0.82],
        );
        for (const [px, py] of arrowPts) {
          const sx = px + nx * 36;
          const sy = py + ny * 36;
          const ex = px + nx * 10;
          const ey = py + ny * 10;
          // Arrowhead pointing inward toward the boundary curve (-nx, -ny)
          const ax = ex - nx * 7;
          const ay = ey - ny * 7;
          const px1 = ax + ny * 4.2;
          const py1 = ay - nx * 4.2;
          const px2 = ax - ny * 4.2;
          const py2 = ay + nx * 4.2;
          overlaySvg.push(
            `<line x1="${sx.toFixed(1)}" y1="${sy.toFixed(1)}" x2="${ex.toFixed(1)}" y2="${ey.toFixed(1)}" stroke="${stroke}" stroke-width="1.8" pointer-events="none" />`,
          );
          overlaySvg.push(
            `<polygon points="${(ex - nx * 1).toFixed(1)},${(ey - ny * 1).toFixed(1)} ${px1.toFixed(1)},${py1.toFixed(1)} ${px2.toFixed(1)},${py2.toFixed(1)}" fill="${stroke}" pointer-events="none" />`,
          );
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
      `<path d="${pathD}" fill="none" stroke="${selected ? "#006c76" : "#537080"}" stroke-width="${selected ? 4 : 1.5}" data-hit="curve" data-tag="${Number(curve.tag)}" data-obj-ids="${esc(objIds.join(","))}" pointer-events="${ptr}" />`,
    );
  }

  // Render grouped BC labels cleanly outside the wall
  for (const entry of groupedLabels.values()) {
    const avgX = entry.xs.reduce((a, b) => a + b, 0) / entry.xs.length;
    const avgY = entry.ys.reduce((a, b) => a + b, 0) / entry.ys.length;
    const { obj, color, nx, ny, category } = entry;

    if (category === "adiabatic") {
      const text = `${obj.name} · explicit q=0`;
      const boxW = Math.max(120, text.length * 6.2 + 12);
      const [lx, ly] = placeLabelBox(
        placedBoxes,
        avgX + nx * 24,
        avgY + ny * 24,
        boxW,
        18,
        nx,
        ny,
      );
      overlaySvg.push(
        `<rect x="${(lx - boxW / 2).toFixed(1)}" y="${(ly - 9).toFixed(1)}" width="${boxW}" height="18" rx="4" fill="#f3f7f9" stroke="#adc0cc" stroke-width="1" pointer-events="none" />`,
      );
      overlaySvg.push(
        `<text x="${lx.toFixed(1)}" y="${(ly + 3.5).toFixed(1)}" text-anchor="middle" font-size="10.5" font-weight="600" fill="${color}">${esc(text)}</text>`,
      );
    } else {
      const valueText =
        obj.meta?.bc_kind === "FixedTemperature" &&
        typeof obj.meta?.temperature_K === "number"
          ? formatTemp(obj.meta.temperature_K, state.tempUnit)
          : obj.subtitle || obj.kind;
      const offset = Math.abs(nx) > 0.4 ? 68 : 48;
      const anchor =
        nx < -0.35 ? "end" : nx > 0.35 ? "start" : "middle";
      const boxW = Math.max(72, valueText.length * 8.5);
      const rawX = avgX + nx * (anchor === "middle" ? offset : 44);
      const rawY = avgY + ny * offset;
      const [lx, ly] = placeLabelBox(placedBoxes, rawX, rawY, boxW, 28, nx, ny);
      overlaySvg.push(
        `<text x="${lx.toFixed(1)}" y="${(ly - 2).toFixed(1)}" text-anchor="${anchor}" font-size="14" font-weight="750" fill="${color}">${esc(valueText)}</text>`,
      );
      overlaySvg.push(
        `<text x="${lx.toFixed(1)}" y="${(ly + 12).toFixed(1)}" text-anchor="${anchor}" font-size="11" font-weight="600" fill="${color}">${esc(obj.name)}</text>`,
      );
    }
  }

  // 3. Dimension ticks when labels are enabled
  const dimsSvg = [];
  if (state.showLabels && surfaces.length) {
    const [xmin, ymin, xmax, ymax] = bbox;
    const [x0, yBot] = project(xmin, ymin);
    const [x1] = project(xmax, ymin);
    const [, yTop] = project(xmin, ymax);
    const dimY = Math.max(yBot + 42, ...placedBoxes.map((b) => b.y1 + 14));
    const clampedDimY = Math.min(SVG_H - 34, dimY);
    const dxMm = formatNumber((xmax - xmin) * 1000, 4);
    const dyMm = formatNumber((ymax - ymin) * 1000, 4);

    dimsSvg.push(
      `<line x1="${x0.toFixed(1)}" y1="${(clampedDimY - 6).toFixed(1)}" x2="${x0.toFixed(1)}" y2="${(clampedDimY + 6).toFixed(1)}" stroke="#5c7588" stroke-width="1.2" />`,
    );
    dimsSvg.push(
      `<line x1="${x1.toFixed(1)}" y1="${(clampedDimY - 6).toFixed(1)}" x2="${x1.toFixed(1)}" y2="${(clampedDimY + 6).toFixed(1)}" stroke="#5c7588" stroke-width="1.2" />`,
    );
    dimsSvg.push(
      `<line x1="${x0.toFixed(1)}" y1="${clampedDimY.toFixed(1)}" x2="${x1.toFixed(1)}" y2="${clampedDimY.toFixed(1)}" stroke="#5c7588" stroke-width="1.2" />`,
    );
    dimsSvg.push(
      `<text x="${((x0 + x1) / 2).toFixed(1)}" y="${(clampedDimY + 14).toFixed(1)}" text-anchor="middle" font-size="11.5" font-weight="600" fill="#466073">${esc(dxMm)} × ${esc(dyMm)} mm</text>`,
    );

    // Subtle Y-axis height callout if geometry doesn't have right-edge clutter
    const heightSpan = Math.abs(yBot - yTop);
    if (heightSpan > 40) {
      dimsSvg.push(
        `<text x="${(x0 - 8).toFixed(1)}" y="${(yTop - 10).toFixed(1)}" text-anchor="end" font-size="10" fill="#6b8396">y ↑</text>`,
      );
    }
  }

  dom.graphic.innerHTML = `<g id="vp-stage" transform="translate(${state.panX.toFixed(2)} ${state.panY.toFixed(2)}) translate(${CX} ${CY}) scale(${state.zoom.toFixed(4)}) translate(${-CX} ${-CY})">${partsSvg.join("")}${curvesSvg.join("")}${contactsSvg.join("")}${partLabelsSvg.join("")}${overlaySvg.join("")}${dimsSvg.join("")}</g>`;

  dom.drawing.classList.toggle("no-grid", !state.showGrid);

  // Mode banner (honest unavailability in Mesh or Temperature mode; geometry stays visible)
  if (state.viewMode === "Mesh") {
    dom.modeBanner.hidden = false;
    dom.modeBanner.innerHTML =
      "<strong>Mesh display unavailable in Increment 1</strong> — real Gmsh boundary geometry is shown below; mesh element rendering is deferred.";
  } else if (state.viewMode === "Temperature") {
    dom.modeBanner.hidden = false;
    dom.modeBanner.innerHTML =
      "<strong>FEM temperature field unavailable in Increment 1</strong> — no solved contour field is loaded; real geometry and BCs remain selectable below.";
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
        ? `Switch from display stretch ×${proj.stretchFactor} to true 1:1 scale`
        : `Switch to display stretch ×${proj.potentialFactor} for slender geometry`;
  }

  // Bottom viewport legend
  const chips = [];
  if (proj.stretchFactor > 1) {
    chips.push(
      `<span class="legend-chip stretch-note">Display stretch ×${proj.stretchFactor} (${proj.stretchAxis}-axis) — physical measurements unchanged</span>`,
    );
  } else {
    chips.push('<span class="legend-chip">True scale (1:1)</span>');
  }
  chips.push(
    `<span class="legend-chip">${selectedObj ? `Selected: <b>${esc(selectedObj.name)}</b>` : "No selection"}</span>`,
  );
  if (snapshot.meta?.counts?.uncovered_exteriors > 0) {
    chips.push(
      `<span class="legend-chip stretch-note">⚠ ${snapshot.meta.counts.uncovered_exteriors} uncovered exterior(s) · implicit q=0</span>`,
    );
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
    onSelectObject(ids[0] || null);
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
