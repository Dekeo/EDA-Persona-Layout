/* Real references and conditional fits never see a write or a review ID. */
window.BoardFitReal = ctx => {
  "use strict";
  const {
    data, state, staticView, draw, $, el, div, p, small, bold, chip, tag, quote, hash, bullets,
    label, link, btn, toggle, group, box, details, split, row, keyVal, metric, unit, head, note,
    table, select, range, figure, download, period, margins, message, attempt, redraw, api, num, signed,
  } = ctx;
  const survey = data.survey, summary = survey.summary;
  const parts = new Map(survey.items.map(x => [x.code, x]));
  const counter = survey.pairs.find(x => x.from === "C2880644" && x.to === "C2686967");
  const lens = {t: 0, mark: "holes"};
  const lookup = {
    pair: survey.pairs.find(x => x.from === "C2688790" && x.to === "C2919646") || survey.pairs[0],
    mark: "tabs", code: "", offset: 0, search: "", filter: "any", drill: "",
  };
  let panel = survey.panel;
  let standoff = panel.nominal.standoff_mm, lateral = 0, overmold = false, recess = 0;
  let raw = "", imported = null, draft = null, touched = false, pending = null;
  const editor = window.BoardFitEditor(ctx);
  const tabNames = {holes: "错孔实验", catalogue: "料号核查",
    ...(survey.shortlist?.observations ? {shortlist:"原件比选"} : {}),
    ...(survey.aligned?.length ? {register:"逐脚配准"} : {}), panel: "插头试算",
    ...(ctx.report?.optics ? {optics:"读图纠错"} : {}), intake: "量测导入"};
  const tabs = () => el("nav", {class: "subnav", "aria-label": "实件资料与条件算例"},
    Object.entries(tabNames).map(([key, title]) =>
      el("a", {href: "#" + key, "aria-current": state.phase === key ? "page" : null}, title)));
  function rawPart(item) {
    const drawing = item.drawing, check = item.drawing_check;
    const curve = item.features_verified;
    const attrs = [
      ["厂商 / 型号", item.manufacturer + "  /  " + item.model],
      ["安装字段", item.mount || "未知"],
      ["库 UUID" + (item.excerpt ? " 前缀" : ""), hash(item.uuid)],
      ["几何回执", item.geometry_receipt || "内置摘录"],
      ["SHA-256" + (item.excerpt ? " 前缀" : ""), hash(item.geometry_sha256)],
      ["单独资料", item.library?.join(" / ") || "无完整资料"],
      ["独立孔 / 切口", curve
        ? [Object.keys(item.circles_mil || {}).length + " 个圆", (item.edges_mil || []).length + " 条可绘折线"].join(" / ")
        : "待核。不能按不存在处理"],
      ["图纸", drawing ? [drawing.model, drawing.revision, "第 " + drawing.page + " 页"].filter(Boolean).join(" · ") : "未核到匹配的厂商图纸"],
    ];
    if (drawing) attrs.push(["图签关系", drawing.note], ["图纸 SHA-256", hash(drawing.sha256)]);
    if (item.source_sha256) attrs.push(["封装源流 SHA-256", hash(item.source_sha256)]);
    if (item.bbox_mil) attrs.push(["包围框（mil）", item.bbox_mil.join(" / ")]);
    if (check) attrs.push(
      ["图纸触点", check.drawing_contacts.join(" / ") || "待核"],
      ["库触点", check.library_contacts.join(" / ") || "待核"],
    );
    return details("source-" + item.code, item.code + "  /  " + item.model + " · 资料与缺口",
      keyVal(attrs), el("h3", "", "须补证"), bullets(item.missing),
      item.conflicts.length > 0 && el("h3", "", "当前冲突"),
      item.conflicts.length > 0 && bullets(item.conflicts),
      check && drawingEvidence(item, check),
      item.structure && sourceStructure(item),
      (item.circles_mil || item.edges_mil) && details("cuts-" + item.code, "独立孔、切口原始坐标 · mil",
        quote({circles_mil: item.circles_mil, edges_mil: item.edges_mil})));
  }
  function pointTo(item, id, hole = false) {
    if (state.phase !== "catalogue") {
      lookup.pair = null;
      lookup.code = item.code;
    }
    const key = item.code + "/" + id;
    if (hole) lookup.drill = key;
    const mark = hole ? "drill" : key;
    if (state.phase === "catalogue") markItem(mark, true);
    else {
      lookup.mark = mark;
      ctx.jump("catalogue");
    }
  }
  function sourceStructure(item) {
    const s = item.structure;
    const forms = s.hole_forms;
    const drawCount = item.outline.paths_mil.length;
    return details("source-structure-" + item.code, "源流独立结构与孔记录",
      keyVal([
        ["无孔 · null / 零尺寸", (forms.null || 0) + " / " + (forms.zero_size || 0)],
        ["有偏移字段但无孔", forms.offset_without_hole || 0],
        ["槽孔 / 圆孔", (forms.SLOT || 0) + " / " + (forms.ROUND || 0)],
        ["多层圆 / 板框路径", s.multilayer_circles + " / " + s.board_paths],
        ["48 层轮廓", s.component_shapes + " 项，" + drawCount + " 条可绘直线路径"],
        ["其他铜层或孔图元", s.other_conductive_or_drill.length ?
          s.other_conductive_or_drill.map(r => r.id + " " + r.type + " · 层 " + r.layer).join(" / ") : "在已核类型中未见"],
      ]),
      p(summary.source_structure.scope, "hint"),
      item.outline.not_drawn.length > 0 && note("未绘制曲线或不支持的路径 " + item.outline.not_drawn.join(" / ")),
      table(["实体", "编号", "层号", "孔长 × 宽 / mil", "孔偏移 X / Y", "孔相对角", "孔壁"],
        item.pads.map(r => {
          const z = r.source_hole, d = z.definition_mil;
          return [btn(null, r.id, () => pointTo(item,r.id,z.drilled), "quiet"), r.pin, z.layer,
            d ? d.holeType + " " + d.width + " × " + d.height : "无孔",
            z.offset_mil.map(v => v ?? "待核").join(" / "),
            z.relative_angle_deg == null ? "待核" : z.relative_angle_deg + "°",
            z.drilled ? z.plated_flag ? "金属化" : "非金属化" : "不适用"];
        }), item.code + " 源流孔定义"),
      quote({graphic_counts:item.graphic_counts, graphics:item.other_graphics}));
  }
  function terminalTable(item) {
    if (!item.terminal_groups) return null;
    return details("symbol-" + item.code, item.code + "  /  实体焊盘与符号脚",
      p("仅按编号汇总，保留每个实体。符号名不能证明板上实际接网。缺少完整符号时不推断用途。","hint"),
      table(["编号", "实体 PAD", "符号 PIN / 标注", "原板实网"],
        item.terminal_groups.map(g => [
          g.number, g.physical_ids.length ? row(g.physical_ids.map(id =>
            btn(null,id,() => pointTo(item,id),"quiet"))) : "无同号实体",
          g.symbol_entries === null ? "待补符号" :
            g.symbol_entries.map(v => v.id + " / " + (v.label || "无标注")).join("，") || "无同号引脚",
          g.board_net ?? "待核",
        ]), item.code + " 符号与实体按脚号列示"));
  }
  function drawingEvidence(item, check) {
    const code = item.code;
    const count = check.dimensions.length;
    const dimension = v => {
      const id = v.dimension.split(" ")[0];
      const pad = item.pads.find(pad => pad.id === id);
      return pad ? btn(null,v.dimension,() => pointTo(item,id,Boolean(pad.hole && /[孔槽]/.test(v.dimension))),"quiet") :
        v.dimension;
    };
    return details("drawing-" + code, "图纸与库的逐项核对",
      count ? p("核对 " + count + " 项推荐尺寸，" + check.outside_tolerance + " 项超出标注公差。") :
        p("没有足够的推荐焊盘尺寸。只有结构线索。"),
      check.caveats && note(check.caveats, "amber"),
      check.drawing_signals && div("actions", small("图纸信号 · 原板网络待核"),
        Object.entries(check.drawing_signals).map(([pin, signal]) => {
          const matches = item.pads.filter(p => p.pin === pin);
          const title = pin + " / " + signal;
          if (pin === "SHELL" || matches.length !== 1 || !check.contact_labels_match) return chip(title);
          return btn("signal-" + code + "-" + pin, title, () => pointTo(item, matches[0].id), "compact");
        })),
      check.contact_labels_match === false && note("图纸与库触点标注不一致。", "amber"),
      count > 0 && table(["尺寸 / mm", "图纸", "回执", "差值", "公差", "判定"], check.dimensions.map(v =>
        [dimension(v), num(v.drawing_mm,4), num(v.library_mm,6), signed(v.delta_mm,6),
          "±" + num(v.tolerance_mm,4), v.within_tolerance ? "范围内" : el("strong","negative","超差")]),
        "图纸与库尺寸"),
        check.additional_grid && gridTable(item,check.additional_grid),
        details("measurements-" + code, "核对记录", quote(check)));
  }
  function gridTable(item, grid) {
    return div({id:"grid-"+item.code},el("h3","","增查横距、外铜与排距"),
      p(grid.source+"，原 "+grid.base_dimensions_rechecked+" 项重新核过，另查 "+grid.dimensions.length+
        " 项。合计 "+grid.total_count+" 项中 "+grid.total_outside+" 项超差。"),
      p(grid.method,"hint"),
      table(["图示尺寸 / mm","实体定位","图纸","库回执","差值","判定"],
        grid.dimensions.map(v=>[v.dimension,
          row(v.pad_ids.map(id=>btn(null,id,()=>pointTo(item,id),"quiet"))),
          num(v.drawing_mm,2)+" ±"+num(v.tolerance_mm,2),num(v.library_mm,7),signed(v.delta_mm,7),
          v.within_tolerance ? "范围内" : el("strong","negative","超差")]),"补充布局尺寸与实体编号"));
  }
  function holeReading() {
    if (!counter) return [tabs(), note("当前资料缺少主反例的完整坐标。仅可在料号核查中查看已有读数。")];
    const a = parts.get(counter.from), b = parts.get(counter.to);
    const delta = counter.holes[0].residual_mm;
    const [aa, bb] = counter.registration.map(x => x.holes[0]);
    const update = value => {
      lens.t = value / 100;
      $("alignment").value = value;
      const shift = draw.holeOffset(a, b, lens.t);
      $("hole-svg").replaceChildren(draw.holes(a, b, lens.t, lens.mark));
      $("hole-rest").textContent = num(shift.holes, 6) + " mm";
      $("pad-rest").textContent = num(shift.pads, 6) + " mm";
      $("shift-label").textContent = "ΔY " + signed(shift.dy * 0.0254, 6) + " mm";
      $("alignment").setAttribute("aria-valuetext", $("shift-label").textContent);
      for (const pct of [0, 50, 100]) $("align-" + pct).setAttribute("aria-pressed", String(value === pct));
    };
    const controls = div("ruler",
      div("line", label("alignment", "整体平移 " + b.code), el("output", {id: "shift-label", for: "alignment"})),
      range("alignment", {min: 0, max: 100, step: 1, value: lens.t * 100}, update),
      group("对齐基准", [0, 50, 100].map((pct, i) => toggle("align-" + pct,
        ["焊盘对齐", "各让一半", "定位孔对齐"][i], false, () => update(pct)))));
    const current = draw.holeOffset(a, b, lens.t);
    const body = div({id: "hole-svg"}, draw.holes(a, b, lens.t, lens.mark));
    const why = [
      ["holes", "两个定位孔同时错开", "孔径相同，孔心到焊盘排的垂距不同。"],
      ["pads", "六枚焊盘可重合", "以 A12 与 B12 定轴。再平移会带走整排焊盘。"],
      ["edge", "板边切口不一致", "两条切口轮廓分别取自封装源流。禁止改槽。"],
    ];
    const right = el("section", "verdict",
      div("line", tag("blocked"), small("真实料号 · 只读")),
      el("h2", "", "移动封装无法同时对齐"),
      unit(num(delta, 6), "negative"),
      p("孔中心到焊盘排的垂距差", "sub"),
      div({class: "readings", "aria-live": "polite"},
        div("", small("孔中心偏差"), el("strong", {id: "hole-rest"}, num(current.holes, 6) + " mm")),
        div("", small("焊盘排偏差"), el("strong", {id: "pad-rest"}, num(current.pads, 6) + " mm"))),
      div("reasons", why.map(([key, title, explanation]) =>
        toggle("reason-" + key, [bold(title), small(explanation)], key === lens.mark, () => {
          lens.mark = key;
          for (const [k] of why) $("reason-" + k).setAttribute("aria-pressed", String(key === k));
          update(Math.round(lens.t * 100));
        }, "reason"))));
    const chart = figure("局部坐标  /  顶视", body, [["old", a.code], ["part", b.code]],
      "拖动滑块观察孔与焊盘的偏差。此图只检验几何重合，不设未经证实的装配公差。", controls);
    // Populate the initial readouts without waiting for the node to be mounted.
    controls.querySelector("output").textContent = "ΔY " + signed(current.dy * 0.0254, 6) + " mm";
    controls.querySelector("input").setAttribute("aria-valuetext", controls.querySelector("output").textContent);
    controls.querySelectorAll("button").forEach((button, i) => {
      button.setAttribute("aria-pressed", String(lens.t === i / 2));
    });
    return [
      tabs(), head("焊盘重合，定位孔仍然错位", a.model + "  →  " + b.model,
        chip(survey.full ? "来自本机封装回执" : "真实尺寸摘录", "real")),
      split(chart, right),
      div("next-strip", div("", bold("换一个候选，代价会更小吗？"),
        p("真实件缺少换型证据。下一步使用独立十焊盘合成夹具。")),
        link("choose", "比选合成候选  →", "button primary")),
      details("holes-calculation", "复算两侧孔距 · 原始坐标和换算式",
        table(["料号", "孔", "X / mil", "Y / mil", "孔径 / mm", "垂距 / mm"],
          counter.registration.flatMap((reg, i) => reg.holes.map(r =>
            [[a, b][i].code, r.id, r.center_mil[0], r.center_mil[1], num(r.diameter_mm, 7), num(r.distance_mm, 6)])),
          "孔距复算"),
        p("六个电气焊盘均位于 y = 0。取两侧孔心的垂直距离差，|" + aa.center_mil[1] +
          " − (" + bb.center_mil[1] + ")| × 0.0254 = " + num(delta, 6) + " mm。刚体平移不会改变各自的垂距。"),
        p("另有安装方式与图纸标注待核，孔心有偏差已足以拒绝直接复用原孔。", "hint")),
      rawPart(a), rawPart(b),
    ];
  }

  function markItem(mark, scroll = false) {
    lookup.mark = mark;
    redraw();
    if (scroll) $("part-plate").scrollIntoView({block: "start"});
  }
  function selectPair(pair) {
    lookup.code = "";
    lookup.pair = pair;
    markItem(pair === counter ? "holes" :
      pair.conflicts.some(x => x.includes("安装")) ? "mount" :
        parts.get(pair.from).pad_count === 10 ? "tabs" : "pads");
  }
  function selectItem(code) {
    lookup.code = code;
    lookup.pair = null;
    const item = parts.get(code);
    markItem(Object.keys(item.repeated_numbers || {})[0] || (item.pads.length ? "pads" : "mount"), true);
    $("part-plate").focus({preventScroll: true});
  }
  function documentFocus() {
    const picks = [
      ["C5438410", "贴片固定脚"], ["C709355", "脚号冲突"], ["C3034192", "圆孔与槽"],
      ["C53431226", "两个 7 号"], ["C3151650", "焊盘超差"], ["C5246813","四个 7 号槽"], ["C3198015", "厂商待核"],
    ].filter(([code]) => parts.get(code)?.drawing_check);
    if (!picks.length) return null;
    return div("actions", small("查图纸"), picks.map(([code, text]) =>
      toggle("inspect-doc-" + code, text, lookup.code === code, () => {
        selectItem(code);
        const item = parts.get(code);
        if (item.drawing_check.tab_details?.length && item.top_only) markItem("tabs");
      })));
  }
  function documentSummary(item) {
    const check = item.drawing_check;
    if (!check || !item.drawing) return null;
    const rows = check.dimensions;
    const notes = [
      ["本机图签", [item.drawing.model, item.drawing.revision].filter(Boolean).join(" / ")],
      ["核对位置", "第 " + item.drawing.page + " 页"],
    ];
    if (rows.length) {
      const shortOnly = rows.every(v => v.dimension.endsWith("孔短轴"));
      notes.push([shortOnly ? "仅比孔短轴" : "推荐尺寸", rows.length + " 项，" + check.outside_tolerance + " 项超差"]);
      if (shortOnly) notes.push(["孔型待核", check.caveats || "短轴不能确认孔型。"]);
      const worst = Math.max(...rows.map(v => Math.abs(v.delta_mm)));
      notes.push(["最大绝对差", num(worst, 6) + " mm"]);
    }
    const extra = check.additional_grid;
    if (extra) {
      notes[2][0]="基础项目";
      notes[3][0]="基础项最大差";
      notes.push(["增查布局",extra.dimensions.length+" 项，"+extra.outside_tolerance+" 项超差"],
        ["全部超差",extra.total_outside+" / "+extra.total_count+" 项"]);
    }
    if (check.contact_labels_match === false) {
      notes.push(["图纸触点", check.drawing_contacts.join(" / ")], ["库触点", check.library_contacts.join(" / ")]);
    }
    const receiver = [survey.panel, survey.panel.direct_axis].find(q =>
      q.conditions.receiver === item.drawing.name &&
      q.source_records.some(r => r.sha256 === item.drawing.sha256 && r.local_hash_match));
    return div({id: "doc-check"}, keyVal(notes),
      p(item.drawing.note, "hint"), btn("show-callouts", "看图纸与库的核对记录  ↓", () => {
        const source = $("source-" + item.code), trace = $("drawing-" + item.code);
        source.open = true;
        trace.open = true;
        trace.scrollIntoView({block: "start"});
        trace.querySelector("summary").focus({preventScroll: true});
      }, "quiet"),
      ctx.report?.optics?.documents[item.drawing.name]?.sha256===item.drawing.sha256 &&
        link("optics","对照整页与局部抄录","quiet"),
      receiver && btn("doc-panel", "按此图纸做条件试算", () => {
        panel = receiver;
        overmold = false;
        standoff = receiver.nominal.standoff_mm;
        recess = lateral = 0;
        ctx.jump("panel");
      }, "compact"));
  }
  function inventory() {
    const filters = [
      ["any", "全部安装形式"], ["top", "焊盘均顶层无钻孔"], ["review", "需补证"], ["blocked", "有冲突"],
      ["ten", "十焊盘"], ["eight", "八焊盘"], ["six", "六焊盘"], ["drawing", "有图纸对照"],
      ["repeat", "同号多焊盘"], ["features", "已核独立结构"],
    ];
    const list = div({id: "catalogue-rows"});
    const limit = 12;
    function matches(item) {
      const key = lookup.search.toLowerCase().trim();
      if (![item.code, item.manufacturer, item.model, item.mount, item.uuid].some(
        raw => String(raw || "").toLowerCase().includes(key))) return false;
      switch (lookup.filter) {
        case "any": return true;
        case "top": return item.top_only;
        case "drawing": return Boolean(item.drawing_check);
        case "features": return item.features_verified;
        case "repeat": return Object.keys(item.repeated_numbers || {}).length > 0;
        case "ten": return item.pad_count === 10;
        case "eight": return item.pad_count === 8;
        case "six": return item.pad_count === 6;
        default: return item.status === lookup.filter;
      }
    }
    function update(index) {
      const values = survey.items.filter(matches);
      lookup.offset = index < values.length ? Math.max(0, index) : 0;
      const first = lookup.offset, last = Math.min(values.length, first + limit);
      const page = values.slice(first, last);
      const info = div("line", el("span", {role: "status"},
        values.length ? (first + 1) + "–" + last + " / " + values.length + " 个料号" : "没有符合条件的料号"),
        row(btn("catalogue-prev", "上页", () => update(first - limit), "compact", first === 0),
          btn("catalogue-next", "下页", () => update(first + limit), "compact", last === values.length)));
      list.replaceChildren(info);
      if (values.length) list.append(table(["料号", "厂商与型号", "封装 UUID", "安装字段", "焊盘", "判定"],
        page.map(r => [btn("part-" + r.code, r.code, () => selectItem(r.code), "quiet"),
          div("modelname", bold(r.model), small(r.manufacturer)), r.uuid.slice(0, 8), r.mount || "待核",
          r.pad_count, tag(r.status)]), "本机候选筛查"));
    }
    update(lookup.offset);
    return box(div("line", el("h2", "", survey.full ? "全部筛查记录" : "内置尺寸摘录"),
      small("选料号定位到图纸与来源")),
      p(survey.scope, "hint"),
      div("filters",
        label("catalogue-search", "查找"),
        el("input", {id: "catalogue-search", type: "search", value: lookup.search,
          placeholder: "料号、型号、厂商、UUID", oninput: e => {lookup.search = e.target.value; update(0);}}),
        label("catalogue-filter", "条件"),
        select("catalogue-filter", filters, lookup.filter, key => {lookup.filter = key; update(0);})),
      list);
  }
  function padTable(item) {
    if (!item.pads.length) return note(item.code + " 仅有目录摘录，无可绘坐标。");
    const flag = x => x == null ? "待核" : x ? "是" : "否";
    return details("raw-" + item.code, item.code + "  /  实体 PAD 清单 · mil",
      table(["编号", "实体 ID", "X", "Y", "宽", "高", "文件角度", "形状", "仅顶层", "镀层", "钻孔 / 槽"],
        item.pads.map(r => [btn(null, r.pin || "?",
          () => r.id ? pointTo(item,r.id) : markItem(r.pin, true), "quiet"),
          r.id || "摘录", r.x, r.y, r.w, r.h, num(r.angle, 3) + "°", r.shape, flag(r.top),
          r.hole ? flag(r.plated) : item.excerpt ? "待核" : "无孔不适用",
          r.hole ? (r.slot ? r.slot.length + " × " + r.slot.width + " 槽" : "Ø" + r.diameter) :
            (item.excerpt ? "待核" : "无")]), item.code + " 焊盘坐标"),
      p("显示文件旋转角，转为领域逆时针角需取 (360 − 文件角) mod 360。点击编号定位单枚实体。", "hint"));
  }

  const showItem = code => {
    lookup.code = code;
    lookup.pair = null;
    lookup.mark = "pads";
    ctx.jump("catalogue");
  };
  const registration = survey.aligned?.length &&
    window.BoardFitRegistration.create(ctx, tabs, showItem, rawPart, requestFill);
  const pool = survey.shortlist?.observations ?
    window.BoardFitShortlist(ctx, tabs, showItem, (a,b) => registration.enter(a,b), requestFill) : null;
  function catalogue() {
    const pair = lookup.pair;
    const items = (pair ? [pair.from, pair.to] : [lookup.code]).map(code => parts.get(code));
    const a = items[0], b = items[1], selected = pair || a;
    const drilled = items.flatMap(item => item.pads.filter(r => r.hole && (r.slot || r.diameter))
      .map(pad => ({key:item.code + "/" + pad.id, item, pad})));
    const selectedHole = drilled.find(r => r.key === lookup.drill) || drilled[0];
    const holeView = selectedHole && lookup.mark === "drill";
    const outlines = items.filter(r => r.outline?.paths_mil.length);
    const isTabs = items.some(x => x.pads.some(p => ["7", "8", "9", "10"].includes(p.pin)));
    const tabsBelow = group("图纸定位",
      isTabs && toggle("mark-tabs", "7–10 号脚", lookup.mark === "tabs", () => markItem("tabs")),
      a.pads.length > 0 && toggle("mark-pads", "焊盘", lookup.mark === "pads", () => markItem("pads")),
      a.bbox_mil && toggle("mark-bbox", "包围框", lookup.mark === "bbox", () => markItem("bbox")),
      outlines.length > 0 && toggle("mark-outline", "元件轮廓", lookup.mark === "outline", () => markItem("outline")),
      drilled.length > 0 && toggle("mark-drill", "钻孔展开", Boolean(holeView), () => markItem("drill")),
      items.some(x => Object.keys(x.circles_mil || {}).length > 0) &&
        toggle("mark-holes", "独立孔", lookup.mark === "holes", () => markItem("holes")),
      items.some(x => x.edges_mil?.length) &&
        toggle("mark-edge", "切口", lookup.mark === "edge", () => markItem("edge")),
      toggle("mark-mount", "安装", lookup.mark === "mount", () => markItem("mount")));
    const summaryLine = pair
      ? pair.same_pad_records ? "焊盘记录相同" : "焊盘记录不同"
      : a.model;
    const intro = pair
      ? (pair.same_uuid ? "共用封装 UUID。" : "封装 UUID 不同。") +
        (pair.same_pad_records ? "排序后仅移除 padId 比较。" : "按脚号保留重复项。") +
        (pair.same_body_bbox === false ? "库包围框不同。" : "")
      : a.manufacturer + " · " + a.pad_count + " 个焊盘";
    const conflict = selected.conflicts;
    const missing = selected.missing || [...new Set(items.flatMap(r => r.missing))];
    const locate = reason => {
      if (reason.includes("安装") || reason.includes("方向")) return "mount";
      if (reason.includes("切口")) return "edge";
      if (reason.includes("定位孔")) return "holes";
      if (drilled.length && (reason.includes("钻孔") || reason.includes("孔型"))) return "drill";
      if (reason.includes("包围")) return "bbox";
      return "pads";
    };
    const actions = conflict.slice(0, 3).map((reason, i) =>
      btn("conflict-" + i, reason + " ↗", () => markItem(locate(reason)), "reason"));
    const attachment = details("all-findings", "完整判据与补证项（" + (conflict.length + missing.length) + "）",
      conflict.length > 0 && el("h3", "", "冲突"), conflict.length > 0 && bullets(conflict),
      el("h3", "", "待补证"), bullets(missing));
    const right = el("section", "verdict", div("line", tag(selected.status), small("真实资料 · 禁止写入")),
      el("h2", "", summaryLine), p(intro, "explain"),
      conflict.length ? div("reasons", actions) :
        note(isTabs ? "先查固定脚的功能与实际网络。7–10 号不能默认接地。" :
          "仍需器件、符号、安装基准和壳体尺寸等独立证据。", "amber"),
      !conflict.length && bullets(missing.slice(0, 3)),
      !pair && documentSummary(a),
      pair === counter && link("holes", "实验对齐两处孔位", "quiet"),
      attachment);
    const legend = [["old", a.code]];
    if (b) legend.push(["part", b.code]);
    const holeChart = () => {
      const {item,pad} = selectedHole, circle = item.drawing_round_hole_mm;
      const holeKeys = [["limit", "库回执孔型"]];
      if (circle) holeKeys.push(["old","图纸圆孔"]);
      return figure("孔型  /  " + item.code + " · " + pad.id,
        draw.drill(item,pad,circle), holeKeys,
        "单孔形状比较，长轴横放。位置、角度和偏移另查源流。回执单位已由 mil 换算。",
        div("ruler",div("actions", label("drill-entity", "选择孔"),
          select("drill-entity", drilled.map(r => [r.key, r.item.code + " · " + r.pad.pin + " 号 / " + r.pad.id]),
            selectedHole.key, id => {lookup.drill = id; redraw();}),
          btn("drill-locate", "定位焊盘", () => pointTo(item,pad.id), "compact")), tabsBelow));
    };
    const chart = holeView ? holeChart() : figure("库坐标  /  " + (pair ? "叠图" : "单件定位"),
      draw.catalogue(items, lookup.mark), legend,
      lookup.mark === "outline" ?
        "加粗为封装 48 层直线轮廓，仅绘 " + outlines.map(r => r.code).join(" / ") + "。不能代替插接面或三维包络。" :
        "只绘可用坐标。板边仅画可解析的直线。多边形用外界框表示，钻孔及槽见下表。包围框不代表实体。",
      tabsBelow, "坐标 mil");
    const pairKeys = survey.pairs.map((item, i) => [String(i), item.from + " / " + item.to]);
    const selectedIndex = String(survey.pairs.indexOf(pair));
    const nextPair = () => selectPair(survey.pairs[(Number(selectedIndex) + 1) % survey.pairs.length]);
    const variants = survey.aligned?.filter(z => [z.from, z.to].includes(a.code));
    const binding = b && a.code + "-" + b.code;
    const seed = binding && data.sheets[binding];
    const seedButton = seed && (staticView
      ? download("B5-" + binding + ".json", seed, "下载这对料号的量测底稿")
      : btn("take-pair", "带入这对料号", () => {
        requestFill(seed);
        ctx.jump("intake");
      }, "primary"));
    return [
      tabs(), head("哪些料号还值得补证？", survey.full ? summary.criteria : survey.scope,
        chip("真实换型未达成", "blocked")),
      survey.full && div("stats", metric("料号", summary.codes, summary.rows_hash_checked + " 项摘要复核"),
        metric("独立 UUID", summary.unique_footprints, summary.geometry_receipts + " 份几何回执"),
        metric("仅顶层且焊盘无钻孔", summary.top_only_footprints, "另查独立孔、槽与切口"),
        metric("冲突 / 待证", summary.status_counts.blocked + " / " + summary.status_counts.review,
          "均不生成换型计划")),
      div({id: "part-plate", class: "pair-select", tabindex: "-1"},
        label("pair-select", "重点配对"),
        select("pair-select", [["-1", "请选择配对"], ...pairKeys], selectedIndex, key => {
          if (key !== "-1") selectPair(survey.pairs[Number(key)]);
          else $("pair-select").value = selectedIndex;
        }),
        btn("pair-next", "下一对", nextPair),
        pool && survey.shortlist.bases[a.code] &&
          btn("open-shortlist", "以此为原件比选", () => pool.enter(a.code, b?.code)),
        registration && a.top_only && (!b || b.top_only) &&
          btn("reg-open", "逐脚叠图", () => registration.enter(a.code, b?.code)), seedButton,
        link("intake", staticView ? "量测表说明" : "录入实测值")),
      documentFocus(),
      split(chart, right),
      div("source-list", items.map(rawPart), items.map(terminalTable), items.map(padTable),
        pair?.body_bbox_delta_mm && details("bbox-delta", "包围框坐标差 · 候选减原件 / mm",
          keyVal(Object.entries(pair.body_bbox_delta_mm).map(([k, v]) => [k, signed(v, 7)]))),
        variants?.length > 0 && details("registration", a.code + " 相关的正交配准记录",
          p(summary.alignment.criteria, "hint"), p(summary.alignment.limits, "hint"),
          table(["基准件", "比较件", "比较件逆时针", "触点最大中心差 / mm", "全部矩形", "原始记录同形"],
            variants.map(v => [v.from, btn(null, v.to, () => registration.enter(v.from,v.to), "quiet"),
              v.quarter_turn_deg + "°", num(v.contact_center_max_mm, 6),
              v.all_rectangles_registered ? "是" : "否", v.raw_equal_except_id ? "是" : "否"]), "正交配准"))),
      inventory(), period("choose", "转到合成换型"),
    ];
  }

  function panelContent(m) {
    const condition = panel.conditions;
    const limit = condition.reserve_mm;
    const ok = overmold ? m.mold >= 0 : m.clear;
    const explanation = overmold ?
      "若最大包胶截面进入开孔，较窄一侧余量 " + signed(m.side) + " mm。是否进入取决于插深和面板位置。" :
      "最坏角间隙 " + num(m.corner, 5) + " mm，再扣 " + num(limit, 2) + " mm 预留。直线插入，不含侧向摆动。";
    const badge = overmold ? ok ? "截面可容纳" : "包胶截面受阻" : ok ? "金属端满足预留" : "金属端余量不足";
    return div({class: "panel-result", "aria-live": "polite"},
      chip(badge, ok ? "eligible" : "blocked"),
      p(overmold ? "包胶角相对孔壁" : "金属端最坏剩余", "sub"),
      unit(signed(overmold ? m.mold : m.remaining, 5), ok ? "positive" : "negative"),
      p(explanation, "explain"));
  }
  function axialView() {
    const c = panel.conditions;
    const result = m => {
      const status = {outside: "肩部仍在外侧", inside: "肩部进入面板", boundary: "可能接触外壁"}[m.state];
      const explain = m.state === "outside" ?
        "此假设下包胶不进入。母座前端会进入开孔，必须另查母座外形。" :
        "即使横向居中，若最大截面也进入，单侧短缺 " + num(-panel.nominal.overmold_side_mm) +
        " mm。缺包胶过渡段和真实插深，不能直接判定实物干涉。";
      return div({class: "panel-result", "aria-live": "polite"},
        chip(status, m.state === "inside" ? "blocked" : "review"),
        p("包胶肩部距外壁 · 向壳内为正", "sub"),
        unit(signed(m.low, 2) + " 至 " + signed(m.high, 2)),
        p(explain, "explain"));
    };
    const set = value => {
      recess = value;
      const m = draw.shoulderAt(panel, value);
      $("mouth-x").value = value;
      $("mouth-value").textContent = signed(value, 2) + " mm";
      $("mouth-x").setAttribute("aria-valuetext", $("mouth-value").textContent);
      $("shoulder-result").replaceChildren(result(m));
      $("shoulder-drawing").replaceChildren(draw.shoulder(panel, m));
    };
    const m = draw.shoulderAt(panel, recess);
    const controls = div("ruler",
      div("line", label("mouth-x", "口沿相对面板内壁"),
        el("output", {id: "mouth-value", for: "mouth-x"}, signed(recess, 2) + " mm")),
      range("mouth-x", {min: -1, max: 1, step: 0.01, value: recess,
        "aria-valuetext": signed(recess, 2) + " mm"}, set),
      row(btn("mouth-forward", "前伸 0.50", () => set(-0.5), "compact"),
        btn("mouth-reset", "内壁齐平", () => set(0), "compact"),
        btn("mouth-back", "内缩 0.20", () => set(0.2), "compact")));
    return split(
      figure("沿插入方向  /  肩部会进入开孔吗？",
        div({id:"shoulder-drawing"}, draw.shoulder(panel, m)),
        [["old", "面板和母座"], ["part", "插头"], ["limit", "下方短线为肩部区间"]],
        "仅轴向尺寸按比例。按插合示意取肩距 " + num(c.shoulder_mm, 2) +
        " ±" + num(c.shoulder_uncertainty_mm, 2) + " mm，缺过渡段外形。"),
      el("section", "verdict", div({id:"shoulder-result"}, result(m)), controls,
        p("肩部位置 = 面板厚度 + 口沿内缩量 − 肩距。只改变基准假设，不修改原板。", "hint")));
  }
  function panelView() {
    const c = panel.conditions, ref = panel.nominal;
    const direct = c.axis_basis === "feet_to_center";
    const gauge = c.overmold_max_mm.map(v => num(v, 2)).join(" × ");
    const source = group("母座轴线基准",
      toggle("axis-assumed", "USB4125 · 假设半高", !direct, () => {panel = survey.panel; redraw();}),
      toggle("axis-drawing", "USB4135 · 图示轴高", direct, () => {panel = survey.panel.direct_axis; redraw();}));
    const type = group("插头截面",
      toggle("tip", "金属端", !overmold, () => {overmold = false; redraw();}),
      toggle("mold", "假设包胶进入", overmold, () => {overmold = true; redraw();}));
    const at = () => draw.panelAt(panel, standoff, lateral);
    const height = () => num(standoff, Number.isInteger(standoff * 100) ? 2 : 8) + " mm";
    const limits = m => keyVal([
      ["金属端 · 支柱范围", m.low === null ? "此横偏下无解" : num(m.low, 5) + " 至 " + num(m.high, 5) + " mm"],
      ["金属端 · 横向上限", m.shift === null ? "此高度下无解" : "±" + num(m.shift, 5) + " mm"],
    ]);
    function set(value, shift = lateral) {
      standoff = value;
      lateral = shift;
      const m = at();
      $("post-z").value = value;
      $("height").textContent = height();
      $("post-z").setAttribute("aria-valuetext", height());
      $("tip-y").value = shift;
      $("offset-y").textContent = signed(shift, 2) + " mm";
      $("tip-y").setAttribute("aria-valuetext", $("offset-y").textContent);
      $("panel-drawing").replaceChildren(draw.panel(panel, m, overmold));
      $("trial-value").replaceChildren(panelContent(m));
      $("post-limits").replaceChildren(limits(m));
      for (let i = 0; i < 3; ++i) $("limit-" + i).disabled = m.high === null;
    }
    const current = at();
    const controls = div("ruler",
      div("line", label("post-z", "调整支柱高度"),
        el("output", {id: "height", for: "post-z"}, height())),
      range("post-z", {min: 3.8, max: 9.6, step: 0.01, value: standoff, "aria-valuetext": height()}, set),
      row(btn("post-reset", "恢复标称", () => set(ref.standoff_mm, 0), "compact"),
        [-0.01, 0, 0.01].map((step, i) => btn("limit-" + i, ["上限 −0.01", "取上限", "上限 +0.01"][i],
          () => {
            const high = at().high;
            if (high !== null) set(high + step);
          }, "compact", current.high === null))));
    const shift = div("ruler",
      div("line", label("tip-y", "轴线相对孔心 Y · 向右为正"),
        el("output", {id: "offset-y", for: "tip-y"}, signed(lateral, 2) + " mm")),
      range("tip-y", {min: -2.5, max: 2.5, step: 0.01, value: lateral,
        "aria-valuetext": signed(lateral, 2) + " mm"}, v => set(standoff, v)),
      row(btn("tip-center", "横向居中", () => set(standoff, 0), "compact"),
        btn("tip-compare", "对比 +1.64", () => set(ref.standoff_mm, 1.64), "compact"),
        btn("tip-far", "偏左 −1.76", () => set(standoff, -1.76), "compact")));
    const chart = figure("C 面板  /  左侧圆角孔",
      div({id: "panel-drawing"}, draw.panel(panel, current, overmold)),
      [["old", "固定开孔"], ["part", "金属端标称位置"], ["limit", "实线为最坏位置"]],
      "试试「对比 +1.64」并切换轴线基准。两套条件共用同一块面板，均假设安装脚贴平。", type);
    const verdict = el("section", "verdict", div({id: "trial-value"}, panelContent(current)), controls, shift,
      div({id:"post-limits", "aria-live":"polite"}, limits(current)),
      p("滑动步长 0.01 mm。上限按钮取当前横向偏移的金属端支柱上限，用未舍入值判断。", "hint"));
    const related = [...parts.values()].filter(item => item.drawing?.name === c.receiver &&
      panel.source_records.some(r => r.sha256 === item.drawing.sha256 && r.local_hash_match));
    return [
      tabs(), head("金属端能进，包胶也能过吗？", "TAKACHI 面板 × GCT 母座 × USB-IF 插头。仅检验给定条件下的截面和轴高。",
        chip("条件算例 · 无旧壳实测", "review")),
      div("line", source, div({id:"axis-note"}, small((direct ? "A2 安装脚底至中心线" : "A6 外高的一半 · 假设") +
        "  " + num(c.axis_mm, 2) + " ±" + num(c.axis_uncertainty_mm, 3) + " mm"))),
      split(chart, verdict),
      axialView(),
      details("panel-model", "核对公式、条件和图纸页码",
        bullets(c.conditions), keyVal([
          ["开孔宽 / 高 / 圆角", c.aperture_mm.join(" / ") + " mm"],
          ["金属端最大宽 / 高", ref.tip_max_mm.slice(0, 2).map(v => num(v, 2)).join(" / ") + " mm"],
          ["最大包胶截面", gauge + " mm"],
          ["轴心 Z", "底板厚 + 支柱 + PCB 板厚 + " + (direct ? "安装脚底到中心线" : "母座外高 / 2")],
          ["轴高叠差", "±(" + c.board_uncertainty_mm + " + " + c.axis_uncertainty_mm + ") mm"],
          ["装配预留", c.reserve_mm + " mm"],
        ]), p("最远矩形角到圆角孔边界的有符号距离为最坏角间隙。正值在孔内，负值越界。金属端按预留缩小圆角半径，再反算支柱与偏移的界限。"),
        table(["资料 / 文件页", "采用的尺寸与条件 · mm", "来源状态"], panel.source_records.map(r =>
          [r.title + " · 第 " + r.file_pages.join("、") + " 页", r.dimensions_mm,
            r.local_hash_match ? "本轮筛查摘要匹配" : "尺寸摘录"]), "算例尺寸来源"),
        related.length > 0 && row(small("核对同图纸料号"), related.map(item =>
          btn("panel-code-" + item.code, item.code, () => {
            lookup.pair = null;
            lookup.code = item.code;
            lookup.mark = item.top_only ? "tabs" : "pads";
            ctx.jump("catalogue");
          }, "compact"))),
        quote({conditions:c, sources:panel.source_records})),
      period("choose", "返回合成候选比选"),
    ];
  }

  function inspectResult(value) {
    const {states, fields, models, sources} = value;
    const binding = value.sheet?.copy_binding;
    const current = states?.direct?.ok ? states.direct : states?.aligned;
    const charts = current && states.original && states.direct ? div("twocol",
      figure("原位  /  外部录入", draw.face(states.original, states.direct),
        [["old", "原件"], ["part", "候选"]], "仅按提供的尺寸核对。"),
      figure("尝试对中  /  未写入", draw.face(states.original, states.aligned),
        [["old", "原件"], ["part", "候选"]], states.limits)) : null;
    return box(div("line", el("h2", "", "只读量测结果"), tag(value.status)),
      keyVal([["录入类型", value.origin === "synthetic" ? "合成数据" :
        value.origin === "mixed" ? "含合成记录 · 不可视为实测" :
          value.origin === "catalogue" ? "库回执底稿 · 非实测" : "自报实测 · 未核验"],
        ["原件 → 候选", (models.original || "待填") + " → " + (models.candidate || "待填")],
        ["输入摘要", hash(value.input_sha256)]]),
      binding && div("hint", p("制表时绑定 " + binding.ref + " · 当前页面仅读量测表，未访问工程或壳体文件。"),
        keyVal([["工程摘要", hash(binding.project_sha256)],
          ["原壳摘要", binding.shell_sha256 ? hash(binding.shell_sha256) : "未绑定"]]),
        p("用 boardfit-inspect --file 量测表 --project 已关闭的独立副本" +
          (binding.shell_sha256 ? " --shell 配套原壳" : "") + " 复核原始文件。")),
      editor.findingGroups(value),
      window.BoardFitBounds(ctx, value.independent.original, value.independent.candidate, "intake-bounds", true),
      charts, current && margins("intake-gaps", current),
      details("intake-readings", "原始值、人工更正与规则换算",
        quote({sources, fields, pads: value.pads})),
      download("B5-inspection.json", value, "导出只读诊断"),
      download("B5-measurements.json", value.sheet, "另存当前量测表"));
  }
  function replaceDraft(item) {
    const file = typeof item === "string";
    draft = file || !item ? null : structuredClone(item);
    raw = draft ? JSON.stringify(draft, null, 2) : item || "";
    touched = false;
    imported = pending = null;
    editor.reset();
  }
  function requestFill(item) {
    if (touched) pending = {next: item};
    else replaceDraft(item);
    if (state.phase === "intake") redraw();
  }
  function intake() {
    const limit = 512 * 1024;
    const change = (value, form = false) => {
      raw = value;
      imported = null;
      if (!form) {
        draft = null;
        $("save-draft")?.remove();
        $("form-fields").replaceChildren();
      }
      touched = true;
      $("intake-result").replaceChildren();
      $("inspect").disabled = !raw.trim();
      $("dirty").hidden = false;
    };
    const fromForm = () => {
      change(JSON.stringify(draft, null, 2), true);
      $("sheet").value = raw;
    };
    const review = () => attempt("本机核对量测字段…", async () => {
      if (new Blob([raw]).size > limit) throw new Error("量测表需要小于等于 512 KiB。");
      imported = await api("inspect", {raw});
      draft = structuredClone(imported.sheet);
      redraw();
      $("intake-result").scrollIntoView({block: "start"});
    });
    const file = el("input", {type: "file", id: "input-sheet", accept: ".json,application/json",
      onchange: e => {
        const chosen = e.target.files[0];
        if (!chosen) return;
        attempt("仅在本机读取量测表…", async () => {
          if (chosen.size > limit) throw new Error("量测表超过 512 KiB，未读取。");
          if (!chosen.name.toLowerCase().endsWith(".json")) throw new Error("只支持 UTF-8 JSON 量测表。");
          const value = new TextDecoder("utf-8", {fatal: true, ignoreBOM: true}).decode(await chosen.arrayBuffer());
          requestFill(value);
        });
      }});
    const sheets = Object.entries(data.sheets);
    const pairOptions = [["", "从已核对的 PAD 读取"], ...sheets.map(([k]) => [k, k.replace("-", " → ")])];
    const selected = draft?.receipts ? draft.receipts.original.code + "-" + draft.receipts.candidate.code : "";
    if (selected && !Object.hasOwn(data.sheets,selected)) {
      pairOptions.push([selected,selected.replace("-", " → ") + " · 当前输入"]);
    }
    const conflict = pending && note(div("source-list", bold("当前量测表有手工修改。是否替换？"),
      p("替换会丢弃标签页内的修改。本机文件不受影响。"),
      row(btn("keep-sheet", "保留当前输入", () => {pending = null; redraw();}),
        btn("replace-sheet", "替换本页输入", () => {replaceDraft(pending.next); redraw();}, "danger"))), "amber");
    const rawPanel = details("sheet-text", "核对或修改 JSON 原文",
      label("sheet", "原文改动后需重新核对字段，已存在的原文件不会被覆盖。"),
      el("textarea", {id: "sheet", rows: 10, spellcheck: "false", autocomplete: "off",
        oninput: e => change(e.target.value)}, raw));
    if (!draft && raw) rawPanel.open = true;
    const buttons = row(btn("fill-blank", "填入空表", () => requestFill(data.template)),
      btn("fill-example", "填入合成示例", () => requestFill(data.teaching)),
      btn("clear-sheet", "清空", () => requestFill("")),
      sheets.length > 0 && label("pair-sheet", "库回执"),
      sheets.length > 0 && select("pair-sheet", pairOptions, selected,
        key => {if (Object.hasOwn(data.sheets,key)) requestFill(data.sheets[key]);
          else $("pair-sheet").value = selected;}));
    return [tabs(), head("带着实测值回来复核",
      "用目录读数、手录或本机 JSON 比对图纸、原板和原壳。缺项保留 null。", chip("量测只读", "real")),
      !staticView && box(el("h2", "", "本机录入 · UTF-8 JSON，最多 512 KiB"),
        buttons, conflict, row(label("input-sheet", "选择已有量测表"), file),
        draft?.receipts && note("已载入 " + selected.replace("-", " → ") +
          " 的局部几何读数。只有 PAD 坐标、旋转、层、镀层和形状等有依据的字段已填。独立孔槽、实际网络和安装基准仍待核。"),
        draft?.origin === "synthetic" && note("合成数据，只用于检查流程。不要当作旧壳或真实器件的测量结果。", "amber"),
        div({id: "form-fields"}, draft && editor.form(draft, fromForm)),
        rawPanel, div({id: "dirty", class: "hint", hidden: !touched || imported},
          "尚未核对本次修改。关闭或刷新页面会丢失未另存的输入。"),
        row(btn("inspect", "只读核对", review, "primary", !raw.trim()),
          draft && download("B5-unchecked.json",draft,"另存表单草稿","save-draft"),
          small("不会创建工程或候选计划。核对后可导出量测表和诊断。"))),
      div({id: "intake-result"}, imported && inspectResult(imported)),
      box(el("h2", "", "量测表 · BoardFit-B5/1"),
        p("空表用于手录。示例为合成件，可查看逐脚网络、插接面、孔口与公差的填法。请勿把示例尺寸当作实测。"),
        row(download("B5-blank.json", data.template, "下载空表"),
          download("B5-teaching.json", data.teaching, "合成示例")),
        sheets.length > 0 && details("all-templates", "按料号下载量测底稿 · " + sheets.length + " 对",
          p("只预填原始库读数，不推断功能或确认用途。安装方式冲突的料号也保留，供只读复核。"),
          registration && link("register","从 " + Object.keys(data.readings).length + " 个可预填料号中自行配对","quiet"),
          row(sheets.map(([key, sheet]) => download("B5-" + key + ".json", sheet, key.replace("-", " → "))))),
        bullets(["给出型号及图纸版本、页码和来源摘要，记录原始读数、人工更正和确认依据。",
          "独立孔、槽、切口无法确认时保留 null。核实不存在才给空数组。壳脚网络逐脚填写。",
          "工程坐标用 mm，板左下为原点，逆时针为正。未知值和未测公差不能填 0。"])),
      staticView && box(el("h2", "", "静态报告只读"),
        p("在回环工作台打开“真实错孔 → 量测导入”进行本机检查，或在项目目录使用 CLI。"),
        quote(".\\.venv\\Scripts\\eda-persona.exe boardfit-inspect --file .\\B5-blank.json"),
        link("proof", "查看工作台启动命令")),
    ];
  }
  return {holes: holeReading, panel: panelView, catalogue, intake, register:registration?.view,
    shortlist: pool?.view,
    optics:ctx.report?.optics && window.BoardFitOptics(ctx,tabs,pointTo)};
};
