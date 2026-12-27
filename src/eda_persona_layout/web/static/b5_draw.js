/* BoardFit · drawings shared by the loopback server and the offline report.
 * Engineering measurements come from the supplied data. Screen coordinates
 * are local to each view. A circled detail always has its own scale. */
(() => {
  "use strict";
  const ns = "http://www.w3.org/2000/svg";
  const old = "#76ead1", part = "#ffc163", cut = "#f6fcff", faint = "#90b3c4";
  const bad = "#ff9287", bed = "#0c2c3f", accent = "#c6e2ed";
  const mil = 0.0254;
  const num = (v, n = 3) => Number.isFinite(v) ? v.toFixed(n) : "待核";
  const signed = (v, n = 3) => (v > 0 ? "+" : "") + num(v, n);
  let serial = 0;
  function svg(type, attributes, parent, value) {
    const el = document.createElementNS(ns, type);
    for (const [key, entry] of Object.entries(attributes)) {
      if (entry != null) el.setAttribute(key, entry);
    }
    if (value != null) el.textContent = value;
    if (parent) parent.append(el);
    return el;
  }

  function drawing(title, height = 428) {
    const root = svg("svg", {viewBox: "0 0 800 " + height, role: "img", "aria-label": title});
    svg("title", {}, root, title);
    const defs = svg("defs", {}, root);
    const uid = "fit" + (++serial);
    const hatch = "url(#" + uid + ")";
    const pat = svg("pattern", {id: uid, width: 12, height: 12, patternUnits: "userSpaceOnUse"}, defs);
    svg("path", {d: "M-1 1L1 -1M0 12L12 0M11 13L13 11", stroke: "#55798b", "stroke-width": 1.2}, pat);
    const path = (d, color = faint, w = 1.6, dash, fill = "none") =>
      svg("path", {d, stroke: color, fill, "stroke-width": w, "stroke-dasharray": dash}, root);
    const line = (x, y, xx, yy, ...rest) => path("M" + x + " " + y + "L" + xx + " " + yy, ...rest);
    const rect = (x, y, width, h, stroke, fill = "none", w = 1.8, dash, rx) =>
      svg("rect", {x, y, width, height: h, rx, stroke, fill, "stroke-width": w, "stroke-dasharray": dash}, root);
    const circle = (cx, cy, r, stroke, fill = "none", w = 1.8, dash) =>
      svg("circle", {cx, cy, r, stroke, fill, "stroke-width": w, "stroke-dasharray": dash}, root);
    function text(x, y, value, color = cut, size = 17, anchor = "middle", strong = false) {
      return svg("text", {
        x, y, "text-anchor": anchor, fill: color, "font-size": size, "font-weight": strong ? 680 : 460,
        "paint-order": "stroke", stroke: bed, "stroke-width": 4.5, "stroke-linejoin": "round",
      }, root, value);
    }
    function cross(x, y, size, color, w = 1.5) {
      line(x - size, y, x + size, y, color, w);
      line(x, y - size, x, y + size, color, w);
    }
    function dim(x1, x2, y, base, label, color = accent) {
      for (const x of [x1, x2]) {
        line(x, base, x, y + (y > base ? 9 : -9), color, 1.1);
        line(x - 5, y + 5, x + 5, y - 5, color, 2);
      }
      line(x1, y, x2, y, color, 1.2);
      text((x1 + x2) / 2, y - 10, label, color, 18);
    }
    function rise(y1, y2, x, base, label, color = accent) {
      for (const y of [y1, y2]) {
        line(base, y, x + (x > base ? 9 : -9), y, color, 1.1);
        line(x - 5, y + 5, x + 5, y - 5, color, 2);
      }
      line(x, y1, x, y2, color, 1.2);
      text(x, (y1 + y2) / 2 + 5, label, color, 17);
    }
    function axes(x, y, a = "X", b = "Y") {
      path("M" + x + " " + (y - 28) + "v28 h32 M" + (x - 4) + " " + (y - 22) +
        "l4 -6 4 6 M" + (x + 26) + " " + (y - 4) + "l6 4 -6 4", faint, 1.7);
      text(x + 46, y + 5, a, faint, 15);
      text(x, y - 35, b, faint, 15);
    }
    return {root, hatch, path, line, rect, circle, text, cross, dim, rise, axes};
  }

  function face(origin, next, mark = "center") {
    const {root, hatch, rect, line, text, cross, dim, rise, path, axes} = drawing(
      "原壳正投影，沿边偏差 " + signed(next.along_error_mm) + " mm，高度偏差 " + signed(next.z_error_mm) + " mm");
    const [sw, sh] = next.slot_size_mm;
    const s = Math.min(564 / sw, 190 / sh);
    const x = 384, y = 215, w = sw * s, h = sh * s;
    const a = x - w / 2, b = y - h / 2;
    const cx = x + next.along_error_mm * s, cy = y - next.z_error_mm * s;
    const edge = mark.replace(/^plug_/, ""), plug = mark.startsWith("plug_");
    const tone = next.margins[mark]?.remaining_mm < 0 ? bad : part;
    rect(a - 25, b - 24, w + 50, h + 48, "#50778b", hatch);
    rect(a, b, w, h, cut, bed, 2.6);
    dim(a, a + w, b - 53, b - 4, "固定开孔  " + num(sw, 2));
    rise(b, b + h, a + w + 59, a + w + 3, num(sh, 2));
    // Center band is the allowed nominal error, before subtracting uncertainty.
    const lim = next.center_limit_mm * s;
    rect(x - lim, b - 18, lim * 2, h + 36, "none", "#ffffff20");
    line(x, b - 32, x, b + h + 43, cut, 1.2, "11 5 2 5");
    line(a - 38, y, a + w + 38, y, faint, 1.2, "11 5 2 5");
    const ox = x + origin.along_error_mm * s, oy = y - origin.z_error_mm * s;
    const ow = origin.width_mm * s, oh = origin.height_mm * s;
    rect(ox - ow / 2, oy - oh / 2, ow, oh, old, "#65f2d509", 3.7);
    cross(ox, oy, 13, old, 2.4);
    const nw = next.width_mm * s, nh = next.height_mm * s;
    rect(cx - nw / 2, cy - nh / 2, nw, nh, part, "#ffc16315", 3, "10 6");
    cross(cx, cy, 9, part, 2.5);
    if (plug) {
      const gauge = next.plug_envelope_mm;
      rect(cx - gauge.width_mm * s / 2, cy - gauge.height_mm * s / 2,
        gauge.width_mm * s, gauge.height_mm * s, tone, "#cccccc08", 1.8, "3 4");
    }
    const ew = plug ? next.plug_envelope_mm.width_mm * s : nw;
    const eh = plug ? next.plug_envelope_mm.height_mm * s : nh;
    if (edge === "top" || edge === "bottom" || edge === "fit_z") {
      const y1 = cy + (edge === "bottom" ? 1 : -1) * eh / 2;
      line(cx - ew / 2, y1, cx + ew / 2, y1, tone, 6);
    } else if (edge === "left" || edge === "right" || edge === "fit_x") {
      const x1 = cx + (edge === "left" ? -1 : 1) * ew / 2;
      line(x1, cy - eh / 2, x1, cy + eh / 2, tone, 6);
    } else {
      line(cx, b - 13, cx, b + h + 23, tone, 2.2, "5 4");
    }
    path("M" + cx + " " + (cy + 14) + "l32 29 h134", tone, 1.7);
    const axis = ["left", "right"].includes(next.edge) ? "Y" : "X";
    text(cx + 43, cy + 34, "Δ" + axis + "  " + signed(next.along_error_mm), tone, 19, "start", true);
    axes(38, 385, axis, "Z");
    // Use a second, calibrated scale for offsets too small to see on the face.
    const zoom = Math.min(338, 222 / Math.max(Math.abs(next.along_error_mm), 0.01));
    const actual = x + next.along_error_mm * zoom;
    const pos = next.center_limit_mm * zoom;
    const lineY = 380;
    line(x - 236, lineY, x + 236, lineY, faint, 1.5);
    rect(x - pos, lineY - 9, pos * 2, 18, old, "#76ead120", 1.2);
    line(x, lineY - 11, x, lineY + 11, old, 2);
    path("M" + actual + " " + (lineY - 2) + "l-7 -12h14Z", tone, 1, null, tone);
    text(x, lineY + 32, "对中限值 ±" + num(next.center_limit_mm, 2), old, 16);
    text(148, 367, "偏差放大", accent, 16, "start");
    text(758, 387, "ΔZ  " + signed(next.z_error_mm), accent, 16, "end");
    return root;
  }

  function side(next, wall) {
    const {root, hatch, line, rect, text, dim, axes} = drawing("插接行程和包胶止挡，沿插入方向对比");
    const k = next.insertion;
    const gap = next.margins.plug_shoulder;
    // Depth has a physical scale. The outside outline of the sheath is unknown.
    const x = 380, s = 68;
    const outer = x - k.face_to_outer_wall_mm * s;
    const shoulder = x - (k.min_tip_length_mm - k.engagement_mm) * s;
    const tip = x + k.engagement_mm * s;
    const color = gap.remaining_mm < 0 ? bad : old;
    const half = next.plug_envelope_mm.height_mm * s / 2;
    const bottom = 205 + next.slot_size_mm[1] * s / 2;
    const top = 205 - next.slot_size_mm[1] * s / 2;
    for (const yy of [top - 48, bottom]) rect(outer, yy, wall * s, 48, cut, hatch, 2.4);
    const faceHalf = next.height_mm * s / 2;
    for (const yy of [205 - faceHalf - 22, 205 + faceHalf]) {
      rect(x, yy, 376, 22, old, "#70dfcd24");
    }
    line(outer, 27, outer, 366, cut, 1.8, "8 5");
    line(x, 38, x, 366, old, 2);
    rect(shoulder, 205 - half, tip - shoulder, 2 * half, part, "#ffc16315", 2.5);
    line(shoulder, 96, shoulder, 310, color, 5);
    line(35, 205, 767, 205, accent, 1.3, "10 6 2 6");
    dim(x, tip, 53, 205 - half - 5, "有效插深  " + num(k.engagement_mm, 2), part);
    dim(shoulder, tip, 380, 205 + half + 3, "金属端最短  " + num(k.min_tip_length_mm, 2), part);
    text(outer - 12, 53, "外壁", cut, 17, "end");
    text(418, 150, "插接面", old, 17, "start");
    text(shoulder - 12, 187, "包胶止挡", color, 17, "end", true);
    text(shoulder - 12, 231, "名义 " + signed(gap.nominal_mm, 2), color, 17, "end");
    text(562, 187, "最坏间隔 " + signed(gap.worst_mm), color, 21, "middle", true);
    text(562, 238, "要求 ≥ " + num(gap.required_mm, 2), cut);
    text(758, 411, "仅标止挡面，包胶外形未知", faint, 16, "end");
    axes(38, 383, "X", "Z");
    return root;
  }

  function pads(rows, mark) {
    const {root, line, rect, text, cross, axes, circle} = drawing(
      "J1 局部坐标。原板铜面与合成候选焊盘叠图" + (mark ? "，选中 " + mark : ""));
    // The connector spans more in Y than X. Rotate view clockwise 90°.
    const cx = 398, cy = 183, s = 56;
    line(70, cy, 716, cy, faint, 1.2, "9 6 2 6");
    line(cx, 28, cx, 372, faint, 1.2, "9 6 2 6");
    cross(cx, cy, 10, cut, 2);
    text(cx + 13, cy - 13, "原点", faint, 16, "start");
    function show(p, color, bg, w, dash) {
      const x = cx + p.y * s, y = cy + p.x * s;
      rect(x - p.height * s / 2, y - p.width * s / 2, p.height * s, p.width * s,
        color, bg, w, dash);
      return {x, y};
    }
    for (const row of rows) {
      const {x, y} = show(row.board, old, "#76ead11a", 3.6);
      const focus = row.pin === mark;
      const tone = row.differences.length || !row.record?.net ? bad : part;
      if (row.record) show(row.record, tone, "#ffc1630a", 2.2, "6 5");
      if (focus) circle(x, y, 57, tone, "none", 3, "4 4");
      text(x, y + 6, row.pin, focus ? tone : cut, 17, "middle", true);
      if (row.role === "anchor") {
        text(x, y + 70, row.record?.net || "网络待核", tone, 16);
      }
    }
    axes(35, 376, "Y", "−X");
    text(cx, 403, "局部坐标 · 俯视旋转 90° · 7–10 号固定焊盘逐一核对", accent, 16);
    return root;
  }

  function receiptLayer(d, item, x, y, scale, secondary, mark) {
    const color = secondary ? part : old;
    const dash = secondary ? "7 4" : null;
    if (mark === "outline") for (const coords of item.outline?.paths_mil || []) {
      const points = [];
      for (let i = 0; i + 1 < coords.length; i += 2) {
        points.push(x(coords[i]) + "," + y(coords[i+1]));
      }
      svg("polyline", {
        points:points.join(" "), fill:"none", stroke:color,
        "stroke-width":4, "stroke-dasharray":dash, "data-layer":"48",
      }, d.root);
    }
    for (const coords of item.edges_mil || []) {
      const points = [];
      for (let i = 0; i + 1 < coords.length; i += 2) {
        points.push(x(coords[i]) + "," + y(coords[i + 1]));
      }
      svg("polyline", {
        points: points.join(" "), fill: "none", stroke: color,
        "stroke-width": mark === "edge" ? 4.8 : 2, "stroke-dasharray": dash,
      }, d.root);
    }
    for (const [key, [hx, hy, r]] of Object.entries(item.circles_mil || {})) {
      const focus = mark === "holes" || key === mark;
      d.circle(x(hx), y(hy), r * scale, color, "none", focus ? 3 : 1.6, dash);
      d.cross(x(hx), y(hy), 6, color);
      if (mark === key) d.circle(x(hx), y(hy), r * scale + 6, bad, "none", 2.7);
    }
    for (const p of item.pads) {
      const w = p.w * scale, h = p.h * scale;
      const cx = x(p.x), cy = y(p.y);
      const selected = mark === item.code + "/" + p.id;
      const hit = selected || mark === p.pin || mark === p.id || mark === "pads" ||
        (mark === "tabs" && ["7", "8", "9", "10"].includes(p.pin));
      const style = {
        stroke: color, "stroke-width": hit ? 3 : 1.7,
        fill: color, "fill-opacity": hit ? 0.26 : 0.065, "stroke-dasharray": dash,
        // Clockwise file rotation, SVG Y increases down.
        transform: "rotate(" + p.angle + " " + cx + " " + cy + ")",
      };
      if (p.shape === "ELLIPSE") {
        svg("ellipse", {cx, cy, rx: w / 2, ry: h / 2, ...style}, d.root);
      } else {
        svg("rect", {
          x: cx - w / 2, y: cy - h / 2, width: w, height: h,
          rx: p.shape === "OVAL" ? Math.min(w, h) / 2 : 0, ...style,
        }, d.root);
      }
      if (selected || mark === p.pin || mark === p.id) {
        d.circle(cx, cy, Math.hypot(w, h) / 2 + 5, bad, "none", 3);
      }
    }
  }

  function holeOffset(a, b, t) {
    const right = r => Object.values(r.circles_mil).reduce((p, q) => p[0] > q[0] ? p : q);
    const ha = right(a), hb = right(b);
    const reference = a.pads.find(p => p.pin === "A12");
    const mate = b.pads.find(p => p.pin === "A12");
    const start = reference.y - mate.y;
    const residual = hb[1] + start - ha[1];
    const shift = -residual * t;
    return {ha, hb, dy: start + shift, dx: reference.x - mate.x,
      pads: Math.abs(shift) * mil, holes: Math.abs(residual + shift) * mil};
  }

  function holes(a, b, t, mark = "holes") {
    const v = holeOffset(a, b, t);
    const d = drawing("对齐实验。焊盘排偏差 " + num(v.pads, 6) + " mm，孔中心偏差 " + num(v.holes, 6) + " mm");
    const s = 0.655;
    const x = z => 268 + z * s, y = z => 90 - z * s;
    d.line(16, y(0), 520, y(0), faint, 1.2, "10 6 2 6");
    d.line(x(0), 12, x(0), 344, faint, 1.2, "10 6 2 6");
    for (const p of a.pads) {
      const slot = a.pads.slice().sort((p, q) => p.x - q.x).indexOf(p);
      const label = 112 + slot * 62;
      d.line(x(p.x), y(p.y) - 18, label, 49, faint, 1.2);
      d.text(label, 39, p.pin, cut, 16);
    }
    receiptLayer(d, a, x, y, s, false, mark);
    receiptLayer(d, b, z => x(z + v.dx), z => y(z + v.dy), s, true, mark);
    const yh = y(v.ha[1]);
    d.line(49, yh, 503, yh, old, 1.1, "6 6");
    d.line(49, y(v.hb[1] + v.dy), 503, y(v.hb[1] + v.dy), part, 1.1, "6 6");
    d.text(268, 182, "两侧切口", mark === "edge" ? part : accent, 17);
    d.text(268, 209, "库坐标 · 俯视", faint, 16);
    d.circle(x(v.ha[0]), yh, 39, accent, "none", 1.6);
    d.path("M" + (x(v.ha[0]) + 38) + " " + yh + "l28 -36 h24", accent, 1.4);
    d.axes(40, 383);
    d.dim(x(-50), x(50), 369, 351, "100 mil");
    d.text(268, 401, "1 mil = 0.0254 mm", faint, 16);
    d.rect(552, 23, 232, 371, "#406477", bed, 1.4, null, 8);
    d.text(668, 56, "右孔局部放大", accent, 18);
    const mag = 2.83, px = 668, py = 199;
    const qy = py - (v.hb[1] + v.dy - v.ha[1]) * mag;
    d.line(px, 75, px, 311, faint, 1.3, "8 5 2 5");
    d.circle(px, py, v.ha[2] * mag, old, "#70eaca0c", 3.2);
    d.circle(px, qy, v.hb[2] * mag, part, "#ffbe620c", 2.4, "8 6");
    d.cross(px, py, 9, old, 2);
    d.cross(px, qy, 7, part, 2);
    d.line(px - 100, py, px + 100, py, old, 1.7);
    d.line(px - 100, qy, px + 100, qy, part, 1.7, "8 5");
    d.text(px, 337, "剩余孔距差", accent, 17);
    d.text(px, 370, num(v.holes, 6) + " mm", v.holes ? bad : old, 22, "middle", true);
    return d.root;
  }

  function catalogue(items, mark) {
    const d = drawing("厂商目录局部坐标。展示 PAD、库包围框及有原始坐标的孔线");
    const extents = [];
    for (const item of items) {
      const bbox = item.bbox_mil;
      if (bbox) extents.push(bbox.slice(0, 2), bbox.slice(2, 4));
      for (const p of item.pads) {
        const r = Math.hypot(p.w, p.h) / 2;
        extents.push([p.x - r, p.y - r], [p.x + r, p.y + r]);
      }
      for (const [x, y, r] of Object.values(item.circles_mil || {})) {
        extents.push([x - r, y - r], [x + r, y + r]);
      }
      const outline = mark === "outline" ? item.outline?.paths_mil : null;
      for (const line of [...item.edges_mil || [], ...outline || []]) {
        for (let i = 0; i + 1 < line.length; i += 2) extents.push(line.slice(i, i + 2));
      }
    }
    if (!extents.length || mark === "mount") {
      d.text(400, 70, "目录安装字段", faint, 18);
      items.forEach((row, i) => {
        const color = i ? part : old;
        d.text(400, 130 + 106 * i, row.code, color, 20, "middle", true);
        d.text(400, 166 + 106 * i, row.mount || "安装方式待核", color, 22);
      });
      d.text(400, 362, "仍需厂商图、插接面和原板证据", accent, 17);
      return d.root;
    }
    const [xs, ys] = [0, 1].map(i => extents.map(p => p[i]));
    const scale = Math.min(640 / Math.max(1, Math.max(...xs) - Math.min(...xs)),
      312 / Math.max(1, Math.max(...ys) - Math.min(...ys)));
    const x = z => 400 + (z - (Math.min(...xs) + Math.max(...xs)) / 2) * scale;
    const y = z => 193 - (z - (Math.min(...ys) + Math.max(...ys)) / 2) * scale;
    d.line(60, y(0), 740, y(0), faint, 1, "9 6 2 6");
    d.line(x(0), 32, x(0), 357, faint, 1, "9 6 2 6");
    items.forEach((item, i) => {
      if (item.bbox_mil) {
        const [l, b, r, t] = item.bbox_mil;
        d.rect(x(l), y(t), (r - l) * scale, (t - b) * scale, i ? part : old,
          "none", mark === "bbox" ? 3.5 : 1.4, i ? "7 4" : "2 4");
      }
      receiptLayer(d, item, x, y, scale, i === 1, mark);
    });
    for (const p of items[0].pads) {
      d.text(x(p.x), y(p.y) + 5, p.pin || "?", cut, 15, "middle", true);
    }
    d.axes(37, 383);
    const gauge = [100, 50, 10, 1].find(v => v * scale < 158) || 1;
    d.dim(602, 602 + gauge * scale, 399, 388, gauge + " mil");
    d.text(115, 397, mark === "outline" ? "48 层元件轮廓 · 非插接面" :
      "同原点叠图 · 库包围框仅供定位", accent, 16, "start");
    return d.root;
  }

  function drill(item, pad, reference) {
    const slot = pad.hole === "SLOT";
    const length = mil * (slot ? pad.slot.length : pad.diameter);
    const width = mil * (slot ? pad.slot.width : pad.diameter);
    const title = item.code + " · " + pad.pin + " 号  /  " + pad.id;
    const {root, rect, dim, rise, line, text, circle} = drawing(
      title + "，局部孔型，长 " + num(length, 6) + " 宽 " + num(width, 6) + " mm");
    const scale = Math.min(446 / Math.max(reference || 0,length), 216 / Math.max(reference || 0,width));
    const w = length * scale, h = width * scale, cx = 392, cy = 210;
    text(34,34,title,cut,18,"start",true);
    text(766,34,slot ? "SLOT  /  槽孔" : "ROUND  /  圆孔",part,18,"end");
    line(108,cy,675,cy,faint,1.2,"10 6 2 6");
    line(cx,83,cx,339,faint,1.2,"10 6 2 6");
    rect(cx-w/2,cy-h/2,w,h,part,"#ffc16314",3.2,null,h/2);
    dim(cx-w/2,cx+w/2,cy-h/2-25,cy-h/2-2,num(length,6),part);
    rise(cy-h/2,cy+h/2,cx+w/2+80,cx+w/2+2,num(width,6),part);
    if (reference) {
      circle(cx,cy,reference*scale/2,old,"none",2.6,"5 4");
      text(45,cy-18,"图纸圆孔",old,18,"start");
      text(45,cy+30,"Ø" + num(reference,2),old,21,"start",true);
      text(cx,363,"长轴相差 " + signed(length-reference,6) + " mm",bad,20,"middle",true);
      text(cx,398,"短轴接近也不能替代指定孔型",accent,17);
    } else {
      text(cx,363,pad.plated ? "库标注金属化" : "库标注非金属化",cut,18);
      text(cx,398,"原始孔型 · 实际加工和图纸公差待核",accent,17);
    }
    return root;
  }

  function span(s) {
    const fmt = x => x.toFixed(10).replace(/0+$/,"").replace(/\.$/,"") || "0";
    const {root,rect,line,circle,text,dim,cross} = drawing(
      "脚号 "+s.pins.join("、")+" 的中心跨距。基准 "+fmt(s.left.mm)+"，比较件 "+fmt(s.right.mm)+
      "，差 "+fmt(s.gap_mm)+" mm。",420);
    const scale = 584 / Math.max(s.left.mm,s.right.mm,.001);
    const stride = (obj,y,color,kind) => {
      const w=obj.mm*scale, x1=400-w/2, x2=400+w/2;
      text(40,y-61,kind+"   "+obj.code,color,17,"start",true);
      text(760,y-61,obj.ids.join("    /    "),faint,16,"end");
      dim(x1,x2,y-29,y,fmt(obj.mm)+" mm",color);
      line(x1,y,x2,y,color,3.2);
      for(const [i,x] of [x1,x2].entries()) {
        circle(x,y,11,color,bed,2.4);
        cross(x,y,6,color,1.6);
        text(x+(i?21:-21),y+6,s.pins[i],color,18,i?"start":"end",true);
      }
    };
    line(400,25,400,246,faint,1.1,"4 7");
    stride(s.left,93,old,"基准");
    stride(s.right,211,part,"比较");
    rect(28,250,744,153,"#416676","#09283b",1,null,12);
    if (s.gap_mm>0) {
      text(50,282,"同起点，末端差单独放大",accent,16,"start");
      text(751,282,"差值  "+fmt(s.gap_mm)+" mm",cut,18,"end",true);
      const a=s.left.mm<s.right.mm?184:616, b=800-a;
      line(a,331,b,331,bad,2);
      for(const [x,c,t] of [[a,old,"基准末端"],[b,part,"比较件末端"]]) {
        line(x,309,x,355,c,2.3);
        circle(x,331,6,c,bed,2.6);
        text(x,382,t,c,17);
      }
      line(400,298,400,353,accent,1.6,"5 3");
      text(400,380,"等分点",accent,16);
      for (const x of [292,508]) text(x,321,"½",cut,20);
    } else {
      text(400,295,s.different?"存在低于显示精度的差值":"所查距离没有差值",cut,20,"middle",true);
      line(170,335,630,335,faint,1.6);
      circle(400,335,13,old,bed,2.7);
      cross(400,335,9,part,3);
      text(400,380,"跨距相同也需查孔槽、脚号、安装方向和网络",accent,17);
    }
    return root;
  }

  function registration(v, chosen, detail) {
    const d = drawing("两件配准，" + chosen.old.pin + " 号到 " + chosen.next.pin +
      " 号。中心相差 " + num(chosen.center,6) + " mm");
    const a = chosen.old, b = chosen.next;
    const items = detail ? [a,b] : [...v.before, ...v.after];
    const left = Math.min(...items.map(p => p.bounds[0])), right = Math.max(...items.map(p => p.bounds[2]));
    const bottom = Math.min(...items.map(p => p.bounds[1])), top = Math.max(...items.map(p => p.bounds[3]));
    const k = Math.min(640 / Math.max(0.001,right-left), 235 / Math.max(0.001,top-bottom));
    const x = z => 400 + k * (z - (left + right) / 2);
    const y = z => 192 - k * (z - (top + bottom) / 2);
    function paint(p, color, dashed, focus) {
      const [l,low,r,hi] = p.bounds;
      const style = p.shape !== "RECT" ? "3 5" : dashed ? "8 5" : null;
      d.rect(x(l),y(hi),k*(r-l),k*(hi-low),color, color + (focus ? "36" : "0a"),
        focus ? (dashed ? 3.1 : 4.3) : 1.7, style);
      if (focus) d.cross(x(p.x),y(p.y),dashed ? 6 : 10,color,2.2);
    }
    if (!detail) {
      for (const pad of v.before) if (pad !== a) paint(pad,old,false,false);
      for (const pad of v.after) if (pad !== b) paint(pad,part,true,false);
    }
    paint(a,old,false,true);
    paint(b,part,true,true);
    d.text(40,34,a.pin + " 号  /  " + a.id,old,19,"start",true);
    d.text(760,34,b.pin + " 号  /  " + b.id,part,19,"end",true);
    d.text(400,34,"中心差  " + num(chosen.center,6) + " mm",cut,18);
    d.path("M55 45H" + x(a.x) + "V" + y(a.y),old,1.3,"4 4");
    d.path("M746 51H" + x(b.x) + "V" + y(b.y),part,1.3,"5 5");
    const span = Math.hypot(x(b.x)-x(a.x), y(b.y)-y(a.y));
    if (span > 7) {
      d.line(x(a.x),y(a.y),x(b.x),y(b.y),bad,2.8);
      d.circle(x(a.x),y(a.y),4.5,old,bed,2);
      d.circle(x(b.x),y(b.y),4.5,part,bed,2);
    }
    if (!detail) {
      for (const p of v.before) {
        const w = k * (p.bounds[2] - p.bounds[0]);
        if (w > 20 && p !== a && Math.hypot(p.x - b.x, p.y - b.y) * k > 18) {
          d.text(x(p.x),y(p.y)+5,p.pin,faint,14);
        }
      }
    }
    const length = [5, 2, 1, .5, .2, .1, .05].find(s => s * k < 160) || .01;
    d.dim(762-length*k,762,392,381,length + " mm");
    d.text(116,383,chosen.extra ? "附加焊盘" : "同名触点", cut,17,"start");
    d.text(116,408,"基准中心  " + num(a.x,4) + " / " + num(a.y,4) + " mm",faint,16,"start");
    d.axes(44,391);
    return d.root;
  }

  // The same rounded-slot signed distance as b5_reference.panel_measurement.
  // No interpolation between pre-computed pass and fail samples.
  function panelAt(data, standoff, lateral = 0) {
    const c = data.conditions, ref = data.nominal;
    const [w, h, radius] = c.aperture_mm;
    const base = c.base_mm + c.board_mm + c.axis_mm;
    const z = base + standoff, dz = z - c.opening_z_mm;
    const span = c.board_uncertainty_mm + c.axis_uncertainty_mm;
    const rounded = v => Number(v.toFixed(8));
    function corner([width, height]) {
      const x = width / 2 + Math.abs(lateral) - (w / 2 - radius);
      const y = height / 2 + Math.abs(dz) + span - (h / 2 - radius);
      return radius - Math.hypot(Math.max(0, x), Math.max(0, y)) - Math.min(0, Math.max(x, y));
    }
    const limit = (fixed, other) => {
      const n = (radius - c.reserve_mm) ** 2 - Math.max(0, fixed) ** 2;
      if (n < 0) return null;
      const amount = Math.sqrt(n) - other;
      return amount >= 0 ? amount : null;
    };
    const u = ref.tip_max_mm[0] / 2 - (w / 2 - radius);
    const v = ref.tip_max_mm[1] / 2 + span - (h / 2 - radius);
    const reach = limit(u + Math.abs(lateral), v);
    const shift = limit(v + Math.abs(dz), u);
    const center = c.opening_z_mm - base;
    const low = reach === null ? null : center - reach;
    const high = reach === null ? null : center + reach;
    const tip = corner(ref.tip_max_mm), mold = corner(c.overmold_max_mm);
    const remaining = rounded(tip - c.reserve_mm);
    const side = rounded((w - c.overmold_max_mm[0]) / 2 - Math.abs(lateral));
    return {z, dz, span, lateral, low, high, shift, side, corner: rounded(tip), remaining,
      clear: low !== null && standoff >= low && standoff <= high, mold: rounded(mold)};
  }

  function panel(data, measured, overmold) {
    const c = data.conditions, ref = data.nominal;
    const [w, h, r] = c.aperture_mm;
    const {root, line, rect, text, circle, dim, rise, axes, cross, path} = drawing(
      "圆角孔 C，直线插入条件。金属端最坏剩余 " + num(measured.remaining, 4) + " mm");
    const [gw, gh] = overmold ? c.overmold_max_mm : ref.tip_max_mm;
    const s = Math.min(37, 284 / h, 154 / (Math.abs(measured.dz) + measured.span + gh / 2),
      243 / (gw / 2 + Math.abs(measured.lateral)));
    const cx = 398, cy = 212, z = cy - measured.dz * s;
    const ax = cx + measured.lateral * s, side = measured.lateral < 0 ? -1 : 1;
    const clear = overmold ? measured.mold >= 0 : measured.clear;
    const tone = clear ? part : bad;
    const sign = measured.dz >= 0 ? -1 : 1;
    const zx = z + sign * measured.span * s;
    const l = cx - w * s / 2, t = cy - h * s / 2;
    const u = cx + side * (w / 2 - r) * s, v = cy + sign * (h / 2 - r) * s;
    const x = ax + side * gw * s / 2, y = zx + sign * gh * s / 2;
    rect(l, t, w * s, h * s, old, "#76ead10a", 3.1, null, r * s);
    dim(l, l + w * s, t - 35, t + 40, "开孔  " + num(w, 2));
    rise(t, t + h * s, cx - side * (w * s / 2 + 48), cx - side * (w * s / 2 - 35), num(h, 2));
    line(l - 12, cy, l + w * s + 15, cy, faint, 1.2, "10 5 2 5");
    line(cx, t - 15, cx, t + h * s + 16, faint, 1.2, "10 5 2 5");
    cross(cx, cy, 7, old, 2.2);
    const [tw, th] = ref.tip_max_mm;
    rect(ax - tw * s / 2, z - th * s / 2, tw * s, th * s, part, "#ffc16312", 2.1, "8 5");
    rect(ax - gw * s / 2, zx - gh * s / 2, gw * s, gh * s, tone, "#ffc1630c", 2.2);
    cross(ax, z, 5, part, 1.8);
    line(u, v, x, y, tone, 1.6, "6 4");
    cross(u, v, 7, old);
    circle(x, y, 5, bed, tone, 1.3);
    const iy = Math.min(315, Math.max(82, y)), ix = cx + side * 313;
    line(x + side * 6, y, ix - side * 45, iy, tone, 1.7);
    text(ix, iy - 11, overmold ? "包胶角" : "最坏角", tone, 17);
    text(ix, iy + 21, signed(overmold ? measured.mold : measured.corner, 4), tone, 20, "middle", true);
    text(cx, 404, "R" + num(r, 1) + "    偏移 Y " + signed(measured.lateral, 2) + "    孔心 Z " + num(c.opening_z_mm, 2) +
      "    轴高 Z " + num(measured.z, 3) + " ±" + num(measured.span), accent);
    axes(38, 391, "Y", "Z");
    return root;
  }

  function shoulderAt(data, recess) {
    const c = data.conditions;
    const mouth = c.wall_mm + recess, nominal = mouth - c.shoulder_mm;
    const round = v => Number(v.toFixed(8));
    const low = round(nominal - c.shoulder_uncertainty_mm);
    const high = round(nominal + c.shoulder_uncertainty_mm);
    return {mouth: round(mouth), nominal: round(nominal), low, high,
      state: high < 0 ? "outside" : low > 0 ? "inside" : "boundary"};
  }

  function shoulder(data, measured) {
    const c = data.conditions, m = measured;
    const {root, line, rect, dim, path, text, hatch, circle} = drawing(
      "沿插入方向，包胶肩部相对面板外表面 " + signed(m.low, 2) + " 至 " + signed(m.high, 2) + " mm", 383);
    const x0 = 292, scale = 100;
    const off = n => x0 + scale * n;
    const inner = off(c.wall_mm), mouth = off(m.mouth), stop = off(m.nominal);
    const lo = off(m.low), hi = off(m.high);
    const tone = m.state === "outside" ? old : m.state === "inside" ? bad : part;
    for (const y of [63,232]) {
      rect(x0, y, inner - x0, 40, old, hatch, 2);
    }
    dim(x0, inner, 40, 61, "面板  " + num(c.wall_mm, 2));
    text(35, 51, "外侧", cut, 19, "start", true);
    text(765, 51, "壳内", cut, 19, "end", true);
    rect(56, 115, stop - 56, 105, tone, "#ffc1630a", 2.2);
    rect(stop, 148, 682 - stop, 39, part, "#ffc1630c", 2);
    for (const y of [123,199]) {
      rect(mouth, y, 708 - mouth, 13, old, "#76ead120", 1.8);
    }
    line(33, 167, 756, 167, faint, 1.3, "9 5 2 5");
    text(77, 152, "包胶", tone, 19, "start", true);
    text(77, 198, "插入 →", accent, 17, "start");
    line(mouth, 111, mouth, 226, old, 2.4, "7 4");
    path("M" + mouth + " 119L635 90H675", old, 1.6);
    text(694, 96, "母座口沿", old, 17);
    text(634, 175, "金属端", part, 17);
    line(stop, 107, stop, 226, tone, 4);
    dim(stop, mouth, 247, 225, "肩距  " + num(c.shoulder_mm, 2), cut);
    line(x0, 52, x0, 337, old, 1.8, "6 5");
    line(inner, 49, inner, 272, old, 1.5, "6 5");
    line(52, 307, 747, 307, faint, 1.4);
    line(lo, 307, hi, 307, tone, 7);
    for (const x of [lo, hi]) circle(x, 307, 5, tone, bed, 2.8);
    text(lo - 14, 314, signed(m.low, 2), tone, 18, "end");
    text(hi + 14, 314, signed(m.high, 2), tone, 18, "start");
    text(x0, 359, "外壁 0", old, 17);
    text(748, 359, "向内为正   X →", accent, 17, "end");
    return root;
  }

  function copper(review, stage, net, closeup) {
    const a = review.audit, board = stage === "before" ? review.before : review.after;
    const {root, rect, text, circle, line, dim, cross} = drawing(
      "从磁盘解析的 " + board.name + "，" + (stage === "before" ? "原板" : "副本") +
      "。突出 " + (net || a.changed_nets.join("、") || "J1"), 520);
    const focus = board.parts.find(p => p.ref === a.ref);
    const scale = closeup ? 27 : Math.min(680 / board.width, 434 / board.height);
    const left = closeup ? 36 : 400 - board.width * scale / 2;
    const base = closeup ? 260 + focus.y * scale : 260 + board.height * scale / 2;
    const x = value => left + value * scale, y = value => base - value * scale;
    const highlighted = name => net ? name === net : a.changed_nets.includes(name);
    const bg = name => highlighted(name) ? "#cae5e5" : "#7297a6";
    const chosen = stage === "before" ? old : part;
    rect(x(0), y(board.height), board.width * scale, board.height * scale, accent,
      "#10384a", 2, null, board.corner_radius_mm * scale);
    if (!closeup) dim(left, x(board.width), 27, y(board.height), num(board.width, 1) + " mm");
    const trace = (t, color, dashed) => line(x(t.start[0]), y(t.start[1]), x(t.end[0]), y(t.end[1]),
      color, Math.max(dashed ? 1.8 : 1.25, t.width * scale), dashed ? "6 4" : null);
    for (const t of board.copper.tracks) {
      if (!highlighted(t.net)) trace(t, t.layer === 1 ? "#4e8190" : "#345c75");
    }
    const via = (v, color) => circle(x(v.center[0]), y(v.center[1]), v.diameter * scale / 2, color,
      bed, Math.max(1, (v.diameter - v.drill) * scale / 2));
    for (const v of board.copper.vias) {
      if (!highlighted(v.net)) via(v, "#85a7b7");
    }
    if (stage === "diff") {
      for (const t of review.before.copper.tracks) {
        if (a.changed_nets.includes(t.net) && highlighted(t.net)) trace(t, old, true);
      }
      for (const v of review.before.copper.vias) {
        if (a.changed_nets.includes(v.net) && highlighted(v.net)) via(v, old);
      }
    }
    for (const t of board.copper.tracks) if (highlighted(t.net)) trace(t, chosen);
    for (const v of board.copper.vias) if (highlighted(v.net)) via(v, chosen);
    for (const [ref, pads] of Object.entries(board.pads)) {
      for (const p of pads) {
        const color = highlighted(p.net) ? chosen : bg(p.net);
        const dx = p.w * scale, dy = p.h * scale;
        const pad = rect(x(p.x) - dx / 2, y(p.y) - dy / 2, dx, dy, color, color, 0.6,
          null, ["OVAL", "ELLIPSE", "CIRCLE"].includes(p.shape) ? Math.min(dx, dy) / 2 : 0);
        pad.setAttribute("transform", "rotate(" + (-p.rotation) + " " + x(p.x) + " " + y(p.y) + ")");
        if (p.drill) circle(x(p.x), y(p.y), p.drill * scale / 2, accent, bed, 1.25);
        if (closeup && ref === a.ref) text(x(p.x), y(p.y) + 5, p.number, cut, 14);
      }
    }
    function outline(p, color, dash) {
      const body = rect(x(p.x - p.w / 2), y(p.y + p.h / 2), p.w * scale, p.h * scale,
        color, "none", p.ref === a.ref ? 2.4 : 1.1, dash, 2);
      body.setAttribute("transform", "rotate(" + (-p.rotation) + " " + x(p.x) + " " + y(p.y) + ")");
    }
    if (stage === "diff") outline(review.before.parts.find(p => p.ref === a.ref), old, "5 4");
    for (const p of board.parts) {
      const isJ = p.ref === a.ref;
      const drill = board.drills[p.ref];
      if (drill) {
        const diameter = drill * scale;
        const hole = circle(x(p.x), y(p.y), diameter / 2, cut, bed, 1.6);
        hole.setAttribute("data-drill", p.ref);
        svg("title", {}, hole, p.ref + " · Ø" + num(drill, 2) + " mm");
        cross(x(p.x), y(p.y), diameter * .75, faint, 1.1);
      } else outline(p, isJ ? chosen : "#719aad");
      if (isJ || closeup || ["button", "led", "connector"].includes(p.role) || board.drills[p.ref]) {
        const labelY = drill ? (p.y < board.height / 2 ? -20 : 29) : 5;
        text(x(p.x), y(p.y) + labelY, p.ref, isJ ? chosen : accent,
          isJ ? 18 : closeup ? 15 : 13, "middle", isJ);
      }
    }
    if (!closeup) text(400, 506, "从左下角量起   " + num(board.width, 1) + " × " +
      num(board.height, 1) + " mm   ·   双层铜线叠图", accent, 16);
    return root;
  }

  // Hold every saved pad still. Only swap the trace records in these views.
  function compareGap(review, pair, locked = false) {
    const net = pair.prior.net, pin = pair.prior.pad, [ref, number] = pin.split(".");
    const {root, rect, circle, line, text} = drawing(
      pin + " 与 " + net + (locked ? " 铜线冻结，原位 " : " 在同一位置的间距，旧线 ") +
      signed(pair.prior.gap_mm) + (locked ? "，试摆 " : "，保存后 ") + signed(pair.current?.gap_mm) + " mm", 416);
    const [px, py] = pair.prior.pad_xy_mm;
    const frames = [
      [206, review.before, pair.prior, locked ? old : bad, locked ? "原位" : "保留旧线"],
      [594, review.after, pair.current, locked ? bad : old, locked ? "试摆 · 铜线冻结" : "保存后的走线"],
    ];
    const size = Math.max(1.54, ...frames.filter(f => f[2]).map(([, , pt]) =>
      Math.hypot(px - pt.xy_mm[0], py - pt.xy_mm[1]) + pt.copper_radius_mm + .08));
    const scale = 139 / size;
    for (const [cx, board, hit, color, title] of frames) {
      const x = value => cx + (value - px) * scale, y = value => 198 - (value - py) * scale;
      text(cx, 33, title + "   /   " + net, color, 20, "middle", true);
      const aperture = svg("svg", {x: cx - 178, y: 54, width: 356, height: 288,
        viewBox: (cx - 178) + " 54 356 288", overflow: "hidden", "data-trace": net}, root);
      const add = node => aperture.append(node);
      add(rect(cx - 178, 54, 356, 288, "#386073", "#10384a", 2, null, 6));
      const pads = (locked ? board : review.after).pads[ref];
      const copper = locked ? review.copper : board.copper;
      for (const pad of pads) {
        const target = pad.number === number;
        const item = rect(x(pad.x - pad.w / 2), y(pad.y + pad.h / 2), pad.w * scale,
          pad.h * scale, target ? part : "#79a3b6", target ? "#625033" : "#24495b", 1.6);
        item.setAttribute("transform", "rotate(" + (-pad.rotation) + " " + x(pad.x) + " " + y(pad.y) + ")");
        add(item);
      }
      for (const t of copper.tracks) {
        if (t.net !== net || t.layer !== 1) continue;
        const track = line(x(t.start[0]), y(t.start[1]), x(t.end[0]), y(t.end[1]), color, t.width * scale);
        track.setAttribute("stroke-linecap", "round");
        track.setAttribute("stroke-opacity", ".82");
        add(track);
        add(line(x(t.start[0]), y(t.start[1]), x(t.end[0]), y(t.end[1]), bed, 1.2, "4 3"));
      }
      for (const v of copper.vias) {
        if (v.net === net) add(circle(x(v.center[0]), y(v.center[1]), v.diameter * scale / 2,
          color, bed, (v.diameter - v.drill) * scale / 2));
      }
      if (hit) {
        const [ax, ay] = hit.land_xy_mm, [bx, by] = hit.xy_mm;
        const d = Math.hypot(ax - bx, ay - by);
        if (d) {
          const r = hit.copper_radius_mm / d;
          const wx = bx + (ax - bx) * r, wy = by + (ay - by) * r;
          add(line(x(ax), y(ay), x(wx), y(wy), cut, 2.5));
          for (const [u, v] of [[ax, ay], [wx, wy]]) {
            add(line(x(u) - 10 * (ay - by) / d, y(v) - 10 * (ax - bx) / d,
              x(u) + 10 * (ay - by) / d, y(v) + 10 * (ax - bx) / d, cut, 2));
          }
          if (hit.gap_mm <= 0) add(circle(x(ax), y(ay), 15, cut, "none", 2, "4 4"));
        }
      }
      const p = pads.find(item => item.number === number);
      add(text(x(p.x), y(p.y) + 5, pin + " · " + p.net, part, 16, "middle", true));
      text(cx, 382, hit ? signed(hit.gap_mm) + " mm" : "同层未找到该网铜线", color, 23, "middle", true);
    }
    return root;
  }

  function strategy(group, result, net) {
    const source = group.before.projection, board = result.projection;
    const {root, rect, text, circle, line, path, hatch} = drawing(
      group.case + " · " + result.strategy + " · 移动 " + result.moved.length +
      " 个器件，显示" + (net || "所有改动网络"), 500);
    const [w, h] = board.size_mm;
    const scale = Math.min(700 / w, 420 / h), x = v => 400 + (v - w / 2) * scale;
    const y = v => 240 - (v - h / 2) * scale;
    rect(x(0), y(h), w * scale, h * scale, accent, "#10384a", 1.7);
    const moved = new Set(result.moved), changed = new Set(result.changed_nets);
    const active = k => net ? k === net : changed.has(k);
    function wires(data, faded, compare) {
      for (const [key, layer, width, ax, ay, bx, by] of data.tracks) {
        if (active(key) === faded) continue;
        const tint = faded ? layer === 1 ? "#3e687d" : "#254c64" : compare ? old : part;
        const node = line(x(ax), y(ay), x(bx), y(by), tint,
          faded ? 1 : Math.max(1.45, width * scale * (compare ? .55 : .84)), compare ? "5 4" : null);
        svg("title", {}, node, key + " · " + (layer === 1 ? "顶层" : "底层"));
      }
      for (const [key, diameter, px, py] of data.vias) if (active(key) !== faded) {
        circle(x(px), y(py), diameter * scale / 2, faded ? "#4a7690" : compare ? old : part,
          bed, faded ? 1 : 1.8);
      }
    }
    for (const zone of group.zones) {
      const b = zone.bbox;
      rect(x(b.min_x), y(b.max_y), (b.max_x - b.min_x) * scale, (b.max_y - b.min_y) * scale,
        bad, hatch, 2, "6 2");
    }
    wires(board, true, false);
    if (net && changed.has(net)) wires(source, false, true);
    wires(board, false, false);
    const center = p => [x(p.pos[0]), y(p.pos[1])];
    function body(name, p, color, prior) {
      const [cx, cy] = center(p), width = p.width * scale, height = p.depth * scale;
      const item = p.mount ? circle(cx, cy, width / 2, color, bed, 1.5) :
        rect(cx - width / 2, cy - height / 2, width, height, color, "none", prior ? 1.5 : 2,
          prior ? "5 3" : null, 2);
      item.setAttribute("transform", "rotate(" + (-p.rotation) + " " + cx + " " + cy + ")");
      item.setAttribute("data-part", name);
      svg("title", {}, item, name + (prior ? " · 原位置" : " · 当前位置") +
        " (" + p.pos.map(v => num(v, 2)).join(", ") + ") mm");
    }
    for (const [name, point] of Object.entries(board.parts)) {
      if (!moved.has(name)) body(name, point, "#7b9db0", false);
    }
    for (const name of moved) {
      const prev = source.parts[name], now = board.parts[name];
      const [a, b] = center(prev), [c, d] = center(now);
      body(name, prev, old, true);
      if (!net && Math.hypot(c - a, d - b) > 15) {
        line(a, b, c, d, cut, 1.6, "5 4");
        const tip = path("M0 0 l-10 -4 v8 Z", cut, 1, null, cut);
        tip.setAttribute("transform", "translate(" + c + " " + d + ") rotate(" +
          Math.atan2(d - b, c - a) * 180 / Math.PI + ")");
      }
      body(name, now, part, false);
    }
    for (const [name, point] of Object.entries(board.parts)) {
      if (!moved.has(name) && !group.initial_refs.includes(name) && name !== "J1") continue;
      const [cx, cy] = center(point);
      text(cx, cy + 5, name, moved.has(name) ? part : accent, 14, "middle", true);
    }
    const label = net ? net + (changed.has(net) ? " · 铜线变化" : " · 铜线保留") :
      moved.size + " 件移动  /  " + changed.size + " 网变化   ·   " + num(w, 1) + " × " + num(h, 1) + " mm";
    text(400, 482, label, accent, 17);
    return root;
  }

  // Same scale in both crops. Each depicts only the same-layer witness
  // segment with the deepest centreline point. This is not a copper pour.
  function contact(row, saved, strip = false) {
    const {root, rect, line, text, circle, axes} = drawing(
      row.pad + " · " + row.net + " 原线与" + (saved ? "回读" : "试布") +
      (strip ? "单段等宽带相交面积" : "中心线内缩"), 412);
    const [px, py] = row.center_mm, [w, h] = row.size_mm;
    const scale = Math.min(230 / w, 203 / h);
    const clip = root.querySelector("defs");
    for (const [i, sample] of [row.prior, row.current].entries()) {
      const cx = 206 + 388 * i, cy = 195;
      const color = !sample.review ? old : sample.state === "near" ? part : bad;
      const x = u => cx + (u - px) * scale, y = v => cy - (v - py) * scale;
      const title = !i ? "放回原线" : saved ? "磁盘回读" : "当前位置试布";
      text(cx, 32, title, cut, 20, "middle", true);
      const id = "band" + (++serial);
      const mask = svg("clipPath", {id}, clip);
      mask.append(rect(cx - 177, 51, 354, 288, "none", "#fff", 0, null, 5));
      const body = svg("g", {"clip-path": "url(#" + id + ")", "data-pad": row.pad,
        "data-net": row.net, "data-inset": sample.inset_mm, "data-state": sample.state}, root);
      body.append(rect(cx - 177, 51, 354, 288, "#386073", "#10384a", 2));
      const land = () => rect(x(px - w / 2), y(py + h / 2), w * scale, h * scale, cut, "none", 2);
      const filled = land();
      filled.setAttribute("fill", "#34546a");
      body.append(filled);
      if (sample.point_mm) {
        const [sx, sy] = sample.start_mm, [ex, ey] = sample.end_mm, [qx, qy] = sample.point_mm;
          const segment = line(x(sx), y(sy), x(ex), y(ey), strip ? old : color, sample.width_mm * scale);
          segment.setAttribute("stroke-linecap", strip ? "butt" : "round");
        segment.setAttribute("stroke-opacity", ".77");
          body.append(segment);
          if (strip && sample.strip?.polygon_mm.length) {
            svg("polygon", {points:sample.strip.polygon_mm.map(([u,v])=>x(u)+","+y(v)).join(" "),
              fill:part, "data-area":sample.strip.area_mm2}, body);
          }
          body.append(land(), line(x(sx), y(sy), x(ex), y(ey), bed, 2.3, "7 4"));
        const edges = [[px - w / 2, qy], [px + w / 2, qy], [qx, py - h / 2], [qx, py + h / 2]];
        const nearest = edges.find(([ax, ay]) =>
          Math.abs(Math.hypot(ax - qx, ay - qy) - sample.inset_mm) < 1e-7);
          if (!strip && nearest && sample.inset_mm > 0) {
          const [ax, ay] = nearest;
          body.append(line(x(qx), y(qy), x(ax), y(ay), bed, 5.4),
            line(x(qx), y(qy), x(ax), y(ay), cut, 2.7));
        }
          if (!strip) body.append(circle(x(qx), y(qy), 7, cut, bed, 2.8), circle(x(qx), y(qy), 2, cut, cut, 0));
      }
      const reading = sample.inset_mm == null ? "无同层同网线段" : signed(sample.inset_mm, 3) + " mm";
        if (strip && sample.strip) {
          text(cx, 375, num(sample.strip.area_mm2, 5) + " mm²", part, 24, "middle", true);
          text(cx, 400, "中心线内缩 " + reading, color, 16);
        } else {
          text(cx, 375, reading, color, 25, "middle", true);
          text(cx, 400, sample.point_mm ? "线宽 " + num(sample.width_mm) + " mm" : "需要复核", accent, 16);
        }
    }
    axes(51,316);
    return root;
  }

  // The board frame is identical at both ends. The old trace does not
  // follow the moving pad. Measurements are computed in board millimetres.
  function axisBound(w, proof) {
    const contact = w.reason === "contact";
    const label = contact ? "同网中心线内缩" : "异网铜线净距";
    const {root, rect, line, text, axes, circle} = drawing(w.pad + " 与 " + w.net +
      " 原线在沿边区间两端的" + label, 400);
    const [[x0,y0],[x1,y1]] = w.swept_mm;
    const [width,height] = w.size_mm;
    const band = contact ? 0 : proof.spacing_mm;
    const scale = Math.min(241/(x1-x0+band*2), 215/(y1-y0+band*2));
    for (const [i, amount] of [proof.low_mm,proof.high_mm].entries()) {
      const cx = 206+388*i, cy = 183;
      const x = u => cx + scale * (u - (x0+x1)/2);
      const y = v => cy - scale * (v - (y0+y1)/2);
      const [px,py] = w.centers_mm[i];
      const left=x(px-width/2), top=y(py+height/2);
      text(cx,31, "Δ" + proof.axis + "  " + signed(amount) + " mm", cut, 20,"middle",true);
      const id = "axial" + (++serial);
      const mask = svg("clipPath", {id}, root.querySelector("defs"));
      mask.append(rect(cx-176,46,352,274,"none","#fff",0,null,5));
      const reading = (contact ? w.insets_mm : w.gaps_mm)?.[i];
      const body = svg("g", {"clip-path":"url(#"+id+")", "data-bound":w.reason,
        "data-net":w.net, "data-reading":reading, "data-delta":amount}, root);
      body.append(rect(cx-176,46,352,274,"#386073","#10384a",2));
      const h=height*scale, d=width*scale, r=band*scale;
      if (band) body.append(rect(left-r,top-r,d+2*r,h+2*r,part,"#ffc1631c",2,"8 5",r));
      body.append(rect(left,top,d,h,"none","#34546a",0));
      if (w.start_mm) {
        const [a,b]=w.start_mm,[c,e]=w.end_mm;
        const feature = line(x(a),y(b),x(c),y(e),bad,w.radius_mm*scale*2);
        feature.setAttribute("stroke-linecap","round");
        feature.setAttribute("stroke-opacity",".8");
        body.append(feature,line(x(a),y(b),x(c),y(e),bed,2.5,"7 4"));
        for (const [s,t] of [w.start_mm,w.end_mm]) body.append(circle(x(s),y(t),4,cut,bed,1.6));
      }
      if (contact) body.append(rect(x(x0),y(y1),(x1-x0)*scale,(y1-y0)*scale,part,"none",3,"9 6"));
      body.append(rect(left,top,d,h,cut,"none",2));
      text(cx,357,reading == null ? "未见同网走线" : signed(reading)+" mm",bad,24,"middle",true);
      text(cx,383,label,accent,17);
    }
    axes(50,295);
    return root;
  }

  // The marked support height is fixed. A bar is the intersection of the
  // upper/lower aperture half-spaces for mouth and maximum metal tip.
  function standoff(first, next) {
    const a = first.standoff, b = next.standoff;
    const {root, rect, line, text, path} = drawing("固定支柱与两款侧插接口的竖向容许区间",408);
    const points = [a.low_mm,a.high_mm,b.low_mm,b.high_mm,a.current_mm].filter(Number.isFinite);
    const span = Math.max(.1,Math.max(...points) - Math.min(...points));
    const left = Math.min(...points) - .15 * span, right = Math.max(...points) + .15 * span;
    const x = v => 56 + (v-left) * 688 / (right-left);
    const h = a.current_mm, mark = Number.isFinite(h) ? x(h) : null;
    for (let i = 0; i <= 8; i++) {
      const t = i/8, pos = 56 + t*688;
      line(pos,61,pos,342,"#2e5062",1);
      if (i % 2 === 0) text(pos,368,num(left + (right-left)*t),accent,16);
    }
    text(400,397,"支柱名义高度  /  mm",accent,17);
    if (mark !== null) line(mark,48,mark,336,cut,2.5,"7 5");
    const ranges = [[a,130,"原件",old],[b,266,"候选",part]];
    for (const [r,cy,title,color] of ranges) {
      const {low_mm:lo, high_mm:hi} = r;
      const complete = Number.isFinite(lo) && Number.isFinite(hi);
      const summary = !complete ? "缺少区间依据" : lo <= hi ?
        num(lo) + "  到  " + num(hi) + " mm" : "下界超过上界";
      text(56,cy-37,title + "    " + summary,color,20,"start",true);
      const residual = Number.isFinite(r.remaining_mm) ?
        "上下沿最紧    " + signed(r.remaining_mm) + " mm" : "支柱高或公差待核";
      text(744,cy-37,residual,r.status === "blocked" ? bad : accent,18,"end");
      rect(56,cy-13,688,26,"#4a6b79","#10384a",1.1,null,3);
      if (!complete) continue;
      if (hi >= lo) {
        const box = rect(x(lo),cy-13,x(hi)-x(lo),26,color,color+"38",2.5,null,2);
        box.setAttribute("data-band", title);
        for (const u of [lo,hi]) line(x(u),cy-19,x(u),cy+19,color,3);
      }
      if (mark !== null && (h < lo || h > hi)) {
        const end = h > hi ? x(hi) : x(lo);
        line(mark,cy,end,cy,bad,3.4,"5 5");
        line(mark,cy+21,mark,cy+32,bad,1.8);
        line(end,cy+21,end,cy+32,bad,1.8);
        line(mark,cy+28,end,cy+28,bad,1.8);
        text((mark+end)/2,cy+52,"差 " + num(Math.abs(h-(h>hi ? hi : lo))) + " mm",bad,18);
      }
    }
    if (mark !== null) {
      for (const cy of [130,266]) line(mark,cy-18,mark,cy+18,cut,2.5,"7 5");
      path("M"+mark+" 57l-8-14h16Z",cut,1,null,cut);
      text(mark,30,"锁定 " + num(h) + " mm",cut,20,"middle",true);
    } else text(400,30,"支柱高度尚未量测",cut,19);
    return root;
  }

  window.BoardFitDraw = Object.freeze({
    drawing, colors: Object.freeze({old, part, cut, faint, bad, bed, accent}),
    face, side, pads, holes, holeOffset, catalogue, registration, span, drill, panelAt, panel, shoulderAt, shoulder,
    copper, compareGap, strategy, contact, axisBound, standoff, num, signed,
  });
})();
