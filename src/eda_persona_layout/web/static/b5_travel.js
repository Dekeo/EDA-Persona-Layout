/* Micrometre samples are read-only. No interpolation of the routing result. */
window.BoardFitTravel = (ctx, active) => {
  "use strict";
  const {report, staticView, draw, $, el, div, p, small, bold, chip, hash, link, btn, toggle, group,
    box, details, split, row, keyVal, metric, head, note, table, select, range, label, figure,
    attempt, redraw, api, jump, num, signed, safeLink} = ctx;
  const states = {inside: "≥ 半线宽", near: "浅入", edge: "贴边", outside: "在外", no_trace: "未见走线"};
  const labels = {checked: "离线试布通过", review: "待复核", blocked: "拦截"};
  const names = list => list?.length ? list.join("、") : "无";
  const delta = v => signed(v / 1000, 3) + " mm";
  const prototype = ["direct", "negative", "shift"];
  const available = key => {
    const a = active(), s = a.ranking?.scope;
    if (!s || !a.ok || !prototype.includes(key) || s.locked) return false;
    if (staticView) return Boolean(report?.sweep?.[key]);
    const c = a.ranking.candidates.find(v => v.key === key);
    const matches = model => model.toUpperCase() === c.model.toUpperCase();
    return Boolean(a.session && c && c.states.direct && !s.excluded_models.some(matches)
      && s.requested_models.every(matches));
  };
  const tint = x => x === "checked" ? "eligible" : x;
  const traceTag = row => chip(states[row.state], row.state === "inside" ? "eligible" :
    row.state === "near" ? "review" : "blocked");
  let dataset = report?.sweep?.shift, um = dataset?.info.picked_um;
  let selectedPad = "J1.B5";
  const projection = {trial:false, disk:false};
  const defaultPad = key => key === "negative" ? "J1.A5" : "J1.B5";

  function warning(rows) {
    if (!rows?.length) return null;
    const pending = rows.filter(x => x.state !== "near");
    const near = rows.filter(x => x.state === "near");
    const describe = r => r.pad + " · " + r.net + " " + num(r.inset_mm) + " mm";
    return note([
      pending.length > 0 && p("未核到中心线进入焊盘内部。请检查 " + pending.map(describe).join("、") + "。"),
      near.length > 0 && p("走线中心线进入焊盘的深度不足半线宽，需人工复核。"
        + near.map(describe).join("、") + "。"),
    ], "amber");
  }
  function contactTable(rows, choose) {
    const measure = r => r.inset_mm == null ? "未核到" : signed(r.inset_mm);
    const area = r => r.strip ? num(r.strip.area_mm2, 5) : "待核";
    return table(["实体脚", "网络", "中心 XY", "宽 × 高", "原线内缩", "当前内缩", "半线宽", "接触", "该网",
      "原线投影 mm²", "当前投影 mm²"],
      rows.map(r => [btn(null, r.pad + " ↗", () => choose(r.pad), "quiet"), r.net,
        r.center_mm.map(v => num(v)).join(", "), r.size_mm.map(v => num(v)).join(" × "),
        measure(r.prior), measure(r.current), r.current.width_mm ? num(r.current.width_mm / 2, 4) : "—",
        traceTag(r.current), r.retained ? "原样" : "改变", area(r.prior), area(r.current)]),
      "同层同网中心线对焊盘的最大内缩，单位 mm。单段等宽带相交面积，单位 mm²");
  }
  function contactFigure(rows, saved) {
    const pane = div("travel-detail");
    const pick = pad => {
      const z = rows.find(r => r.pad === pad) || rows[0];
      if (!saved) selectedPad = z.pad;
      const lookup = select("contact-pad", rows.map(v => [v.pad, v.pad + "  ·  " + v.net]), z.pad,
        v => {pick(v); $("contact-pad").focus({preventScroll: true});});
      const suffix = z.retained ? "该网沿用原线" : "该网有修改";
      const mode = saved ? "disk" : "trial", strip = projection[mode];
      const switchMode = value => {
        projection[mode] = value;
        pick(z.pad);
        $(value ? "contact-area" : "contact-depth").focus({preventScroll:true});
      };
      const caption = "矩形焊盘 " + z.size_mm.map(v => num(v)).join(" × ") + " mm。" + suffix + "。" +
        (strip ? "仅算所示线段两端之间的等宽矩形，排除圆端、过孔及其他线段。即使投影重叠，也要分别通过中心线连通与异网净距检查。"
          : "同层同网只绘最深入的一段，点为中心线上最深入处。");
      const drawing = figure(z.pad + "  /  " + z.net, draw.contact(z, saved, strip),
        strip ? [["cut","焊盘边界"],["old","单段等宽带"],["limit","平面重叠"]]
          : [["cut", "焊盘边界"], ["old", "≥ 半线宽"], ["limit", "浅入"], ["fault", "贴边或在外"]],
        caption, row(label("contact-pad", "切换焊盘"), lookup,
          group("接触读数", toggle("contact-depth","中心线",!strip,()=>switchMode(false)),
            toggle("contact-area","线宽投影",strip,()=>switchMode(true)))),
        strip ? "投影 mm²" : "尺寸 mm");
      pane.replaceChildren(drawing);
    };
    pick(saved ? (rows.find(r => r.current.review)?.pad || rows[0].pad) : selectedPad);
    const selectRow = pad => {
      pick(pad);
      pane.scrollIntoView({block: "nearest"});
      $("contact-pad").focus({preventScroll: true});
    };
    return {pane, table: contactTable(rows, selectRow)};
  }
  function diagnostics(audit) {
    const proof = audit.necessary_changes;
    if (!proof?.contacts?.length) return null;
    const chart = contactFigure(proof.contacts, true);
    return div("source-list", warning(audit.connector_trace_review),
      details("pad-contacts", "保存前后逐脚核对 · " + proof.contacts.length + " 个接触点",
        p(proof.contact_method, "hint"), chart.pane, chart.table));
  }

  function load(key, target) {
    const {session, ranking} = active();
    if (!available(key)) return;
    if (staticView) {
      dataset = report.sweep[key];
      um = target ?? dataset.info.picked_um;
      selectedPad = defaultPad(key);
      jump("travel");
      return;
    }
    attempt("从冻结原板重算该位置的几何、走线与接触…", async () => {
      const received = await api("sample", {...session, review_digest: ranking.review_digest, key, um: target});
      if (dataset?.info.key !== key || target == null) selectedPad = defaultPad(key);
      dataset = {...received, revision: session.revision};
      um = received.sample.um;
      jump("travel");
    });
  }

  function bar(info, samples, current) {
    const ns = "http://www.w3.org/2000/svg";
    const root = document.createElementNS(ns, "svg");
    const bands = samples || Array.from({length: info.to_um - info.from_um + 1}, (_, i) => {
      const v = info.from_um + i;
      const outside = v / 1000 < info.window.low_mm || v / 1000 > info.window.high_mm ||
        (info.max_shift_mm != null && Math.abs(v / 1000) > info.max_shift_mm);
      return {um: v, status: outside ? "blocked" : "possible"};
    });
    root.setAttribute("viewBox", "0 0 " + (bands.length * 10) + " 40");
    root.setAttribute("preserveAspectRatio", "none");
    root.setAttribute("aria-hidden", "true");
    const add = (x,y,w,h,fill) => {
      const r = document.createElementNS(ns, "rect");
      for (const [k,v] of Object.entries({x,y,width:w,height:h,fill})) r.setAttribute(k,v);
      root.append(r);
    };
    const tones = ["#c4e9df", "#8adac5", "#43b99f", "#168576", "#0b5753", "#123944"];
    for (const [i, b] of bands.entries()) {
      const color = b.status === "checked" ? tones[b.changed_nets.length] :
        b.status === "possible" ? "#b2d3d7" : b.status === "review" ? "#e9a332" : "#b23631";
      add(i * 10 + .3, 9, 9.4, 24, color);
    }
    const tick = (current - info.from_um) * 10;
    add(tick - 4, 0, 18, 7, "#142f3e");
    add(tick - 4, 34, 18, 6, "#142f3e");
    for (const x of [tick - 2,tick + 10]) add(x,7,2,27,"#fff");
    return root;
  }

  function boundLabel(proof) {
    return proof.lower_bound ? "至少要改 " + proof.lower_bound + " 个网络" : "尚未发现必改网络";
  }

  function requiredChanges(info) {
    const proof = info.axis_bound;
    if (!proof) return null;
    const title = "换个位置能少改线吗？" + boundLabel(proof);
    const panel = div("source-list");
    const witnesses = proof.witnesses;
    const span = signed(proof.low_mm) + " 到 " + signed(proof.high_mm) + " mm";
    const first = Math.max(0, witnesses.findIndex(w => w.reason === "contact" && w.pad === "J1.B5"));
    const selectAt = (i, focus) => {
      const w = witnesses[i], contact = w.reason === "contact";
      const which = select("bound-pick", witnesses.map((v,k) => [
        k, v.pad + " · " + v.net + (v.reason === "contact" ? " 入盘" : " 净距"),
      ]), i, v => selectAt(Number(v),true));
      const argument = contact
        ? "沿这段区间平移，焊盘占过的所有位置合起来是一个矩形。核对同层同网的 " + w.tested
          + " 段原线，中心线都没进入这个矩形的内部。"
        : "同一段原线和同一枚焊盘在区间两端的净距都不足。沿直线移动时，它们之间的距离不会比两端中较大的一端更大。";
      const conclusion = contact
        ? (w.tested ? "最深也只有 " + signed(w.max_swept_inset_mm) + " mm" : "没有同层同网原线")
        : "净距最多 " + signed(w.gap_upper_bound_mm) + " mm";
      const caption = contact
        ? "橙色虚线框为焊盘扫过的范围。图中只画最接近入盘的一段原线。两端读数指这同一段线在各自焊盘中的内缩。"
        : "橙色虚线在焊盘外扩 " + num(proof.spacing_mm) + " mm。异网铜线若侵入这个范围就需要改线。净距为负表示平面轮廓重叠。";
      const plot = figure(w.pad + "  /  原线 " + w.net,draw.axisBound(w, proof),
        [["cut","焊盘"],["fault","原线"],["limit",contact ? "移动范围" : "净距边界"]],
        caption, row(label("bound-pick","切换证据"),which));
      const explain = el("section","verdict",chip(contact ? "中心线未进入" : "异网净距不足","review"),
        el("h2","",conclusion), p(argument),
        keyVal([["原线网络",w.net],["焊盘网络",w.pad_net],["整段位移",span],
          ["检查条件",contact ? "中心线内缩 > 0" : "净距 ≥ "+ num(proof.spacing_mm)+" mm"]]),
        p(contact ? "只贴边也要复核。内缩大于零、但不足半线宽时，仍需人工确认。" :
          "两端分别由不同线段挡住时，中间可能留有空隙，不能据此断定整段都冲突。","hint"));
      panel.replaceChildren(split(plot,explain));
      if (focus) $("bound-pick").focus({preventScroll:true});
    };
    if (witnesses.length) selectAt(first,false);
    return details("travel-required",title,
      p("只让 J1 沿 " + proof.axis + " 轴移动 " + span + "，原板其他器件及网络关系固定。"
        + (proof.lower_bound ? "为了让中心线进入焊盘内部、异网净距达标，必须改动 "
          + names(proof.required_nets) + "。同一网络只计一次。" : "在该区间内，两项检查均未证明某条网络必须改动。")),
      proof.protected_conflicts.length > 0 && note("保护范围包含 " + names(proof.protected_conflicts)
        + "，与整段位移上的必改网络冲突。","amber"),
      panel, p("下限按连续位移计算。它不保证每个位置都能布通，也不比较线长或过孔。原线与焊盘在顶层，图示单位为 mm。", "hint"),
      details("bound-raw","逐条核对端点和原线坐标",ctx.quote(proof)));
  }

  function intervals(bundle, at) {
    const s = bundle.summary;
    if (!s) return null;
    const index = s.intervals.map((r, i) => [
      btn("from-" + i, signed(r.start_um / 1000), () => at(r.start_um), "quiet"),
      btn("to-" + i, signed(r.end_um / 1000), () => at(r.end_um), "quiet"),
      r.end_um - r.start_um + 1, chip(labels[r.status], tint(r.status)),
      r.changed_nets ? names(r.changed_nets) : "未试布",
    ]);
    return box(div("line", el("h2", "", "在哪一点多改了一条线？"),
      small("点选分段端点可回看对应采样")),
    table(["起点 mm","终点 mm","点数","判定","改动网络"],index,"按连续采样的状态和网络合并"),
    p("仅在通过的离散样本内，按改网数、位移绝对值、线长、过孔依次比较。排在前面的是 "
      + (s.fewest_changes_um == null ? "无" : delta(s.fewest_changes_um)) + "。该位置的最坏剩余 "
      + signed(bundle.samples.find(r => r.um === s.fewest_changes_um)?.remaining_mm) + " mm。"
      + "比选位置优先保留对中余量。", "hint"),
    p("在 " + s.routed + " 个试布点中，" + s.lower_bound_equal +
      " 个的变化网络与原铜线放回后单独查出的必改网络相同。该对照只适用于相同位置和离线线模。", "hint"),
    row(safeLink("验收资源/positions.csv", "另存逐点表"), safeLink("验收资源/positions.json","全部数值")));
  }

  function result(info, point) {
    if (!point) return note("此位置尚未试算。按下“重算此点”即可重新核对，不会改变比选位置或生成计划。");
    const flag = point.um === info.picked_um ? (staticView ? "与磁盘回读逐项一致" : "比选计算位置") : "独立试算点";
    const metrics = div("stats",
      metric("位移 Δ" + info.axis, delta(point.um), flag),
      metric("开孔偏差", signed(point.along_error_mm) + " mm", "中心约束 ±" + num(info.threshold_mm) + " mm"),
      metric("最坏剩余", signed(point.remaining_mm) + " mm", point.label,
        point.remaining_mm < 0 ? "negative" : ""),
      metric("改动网络", point.routed ? point.changed_nets.length + " 个" : "—",
        point.routed ? names(point.changed_nets) : "未完成试布"));
    const badge = chip(labels[point.status], tint(point.status));
    if (!point.routed) return div({class: "travel-readings", "data-status": point.status}, metrics,
      box(div("line", bold("停止在当前位置"), badge), p(names(point.reasons)),
        p("未获得可复核走线，本点不显示保留网络、线长或过孔等读数。", "hint")));
    const chart = contactFigure(point.contacts, false);
    const pending = point.status === "review";
    return div({class: "travel-readings", "data-status": point.status}, metrics,
      split(chart.pane, el("section", "verdict",
        div("line", badge, small("合成 · 只读")),
        el("h2", "", pending ? "仍需复核接触" :
          point.remaining_mm === 0 ? "机械余量已用尽" :
          point.changed_nets.length === 0 ? "原线能够保留" : "保住 " + point.preserved_nets.length + " / " + info.net_count + " 个网络"),
        keyVal([
          ["原线必须改", names(point.required_nets)],
          ["无关网改动", point.other_nets.length + " 条"],
          ["全板线长", num(point.track_length_mm) + " mm"],
          ["过孔 / 未布通", point.via_count + " 个 / " + point.unrouted_pairs + " 对"],
          ["J1 原点 XY", point.placement_mm.map(v => num(v)).join(" / ") + " mm"],
        ]),
        pending ? note(names(point.reasons), "amber") : warning(point.contact_review),
        p("中心线正值为进入焊盘，零为贴边。小于半线宽须复核，贴边或无法量测的点不能进入写入预览。", "hint"))),
      details("travel-contacts", "逐脚内缩量与线宽 · " + point.contacts.length + " 个焊盘",
        chart.table, p("从同层同网线段找最深入点，取到四边的最小有符号距离。另列单段与焊盘的平面投影，不能代表实际铜接触面积或焊接质量。负内缩仅表示中心线在外，不能用于异网净距。", "hint"),
        details("travel-raw", "当前采样原始记录", ctx.quote(point))));
  }

  function page() {
    const a = active(), info = dataset?.info;
    const valid = info && available(info.key) && info.review_digest === a.ranking.review_digest &&
      (staticView || dataset.revision === a.session.revision);
    if (!valid) return [head("试算前先核对改动范围", "只支持合成原板。请先比选，撤销预览并更新范围。"),
      link("choose", "返回候选比选", "button primary")];
    const samples = dataset.samples, s = dataset.summary;
    const caption = s ? "已从同一原板独立试算 " + s.total + " 个位置，滑动查看各点原始结果。" :
      "选择位置，在本机从冻结原板重算。这里只能试算，不能授权、下发或改写计划。";
    const subtitle = s ? "绿色越深，改网越多。黄色待核，红色拦截。" :
      "浅蓝为开孔及位移上限内的位置，布线与接触要逐点试算。";
    const low = info.from_um + 1, high = info.to_um - 1;
    const near = Math.abs(high) < Math.abs(low) ? high : low;
    const toward = near === low ? 1 : -1;
    const readout = el("output", {id: "travel-value", for: "travel-um"});
    const strip = div({id: "travel-bar"});
    const resultBox = div({id: "travel-result"});
    const compute = staticView ? null :
      btn("travel-run", "重算此点", () => load(info.key, um), "primary");
    const slider = range("travel-um", {min: info.from_um, max: info.to_um, value: um, step: 1}, next => show(next));
    function show(value) {
      um = value;
      slider.value = um;
      slider.setAttribute("aria-valuetext", delta(um));
      readout.textContent = delta(um);
      const point = samples ? samples[um - info.from_um] : (dataset.sample.um === um ? dataset.sample : null);
      strip.replaceChildren(bar(info, samples, um));
      resultBox.replaceChildren(result(info, point));
      if (compute) compute.disabled = false;
    }
    show(um);
    const go = at => {
      show(at);
      if (!samples) load(info.key, at);
    };
    const cap = info.max_shift_mm == null ? "" : "，另有限移 " + num(info.max_shift_mm) + " mm";
    const shortcuts = [
      ["outside", "越界 0.001", near - toward], ["edge", "临界 " + signed(near / 1000), near],
      ["inside", "向内 0.001", near + toward], ["center", "对中", info.center_um],
      ["opposite", "另一端", near === low ? high : low],
    ];
    if (info.picked_um != null && info.picked_um !== info.center_um) shortcuts.push(["picked", "比选位置", info.picked_um]);
    const picks = group("按合成件查看位移", prototype.filter(available).map(k =>
      toggle("travel-" + k, a.ranking.candidates.find(c => c.key === k).model, k === info.key, () => load(k, null))));
    const values = info.window;
    return [
      head("再挪 0.001 mm，哪条线要重布？", caption, link("choose", "返回候选比选")),
      div("travel-grid", box(div("line", picks, chip("位移试算 · 合成", "fixture")),
        div("line", label("travel-um", "J1 沿 " + info.axis + " 轴移动"), readout),
        strip, slider,
        div("line travel-legend", small(delta(info.from_um)), small(subtitle), small(delta(info.to_um))),
        row(...shortcuts.map(([id, text, at]) => btn("travel-" + id, text, () => go(at), "compact")), compute)),
      box(el("h2", "", "开孔允许的位移"),
        bold(signed(values.low_mm) + " ~ " + signed(values.high_mm) + " mm" + cap),
        p("以原板原点为基准，只移动 J1。其余 " + info.fixed_components + " 个器件位置、板边与壳不动。", "hint"),
        s && p("试布通过 " + (s.counts.checked || 0) + " 点，待核 " + (s.counts.review || 0) +
          " 点，拦截 " + (s.counts.blocked || 0) + " 点。"),
        !s && p("保护网络 " + names(info.locked_nets) + "。"),
        info.axis_bound && btn("travel-proof",boundLabel(info.axis_bound) + " · 看依据 ↘", () => {
          const proof = $("travel-required");
          proof.open = true;
          proof.querySelector("summary").focus({preventScroll:true});
          proof.scrollIntoView({block:"start"});
        },"quiet"),
        p("中心公差、左右净距和插头包络同时生效。区间外两点专用于检验拦截。", "hint"))),
      resultBox, requiredChanges(info), intervals(dataset, at => {
        show(at);
        readout.scrollIntoView({block: "start"});
        slider.focus({preventScroll: true});
      }),
      details("travel-bounds", "区间推导、基准与结果边界",
        p(info.scope),
        p("把沿边偏差加上位移。中心限值减去对中不确定度，左右净距分别加上、减去位移。各下界取最大值，上界取最小值。其余方向独立检查。"),
        table(["判据","下界 mm","上界 mm"], [
          ["中心偏差","center","center"],["口部边界","left","right"],["金属端扫掠","plug_left","plug_right"],
        ].map(([title,l,r]) => [title,signed(values.low_constraints[l]),signed(values.high_constraints[r])]), "位移约束"),
        keyVal([["原板", hash(info.old_hash)], ["原壳", hash(info.shell_hash)], ["候选", hash(info.records_digest)],
          ["比选记录", hash(info.review_digest)], ["保存副本", dataset.saved_hash ? hash(dataset.saved_hash) : "试算未保存"]])),
      ctx.period("choose", "回到候选与授权范围"),
    ];
  }

  return {page, diagnostics, warning, available, open: key => load(key, null)};
};
