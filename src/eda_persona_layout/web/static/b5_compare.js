/* Optional, built only from the local trials named at report creation. */
window.BoardFitBench = ctx => {
  "use strict";
  const {
    report, draw, el, div, p, small, bold, chip, hash, label, link, btn, toggle, group,
    box, details, split, row, keyVal, metric, head, note, table, select, figure, period,
    redraw, num, signed,
  } = ctx;
  const {groups, definitions: info} = report.comparison;
  const titles = {
    B2: "B2 · 宽横梁", B: "B · 窄横梁", A: "A · 八灯环移位", C: "C · 开关移位",
    "B5-shift": "B5 · BF-1002", "B5-negative": "B5 · BF-1003", "B5-direct": "B5 · BF-1001",
  };
  const keys = Object.keys(titles).filter(k => Object.hasOwn(groups, k));
  const names = values => values?.length ? values.join("、") : "无";
  const fmt = v => v == null ? "未验证" : num(v) + " mm";
  const simple = v => v == null ? "—" : num(v);
  let selection = keys[0], strategy = groups[selection].recommended, net = "";
  function chooseCase(k) {
    selection = k;
    strategy = groups[k].recommended;
    net = "";
    redraw();
  }
  function chooseStrategy(value) {
    strategy = value;
    redraw();
  }
  function commentary(g) {
    const first = g.modes[g.recommended];
    const alt = g.modes.retrace || g.modes.redraw || g.modes.keep || g.modes.radial;
    if (!alt) return p("依次切换方案，核对网络与器件位移。");
    const changed = alt.changed_nets.filter(k => !first.changed_nets.includes(k));
    const kept = first.changed_nets.filter(k => !alt.changed_nets.includes(k));
    const difference = alt.track_length_mm - first.track_length_mm;
    const extra = alt.via_count - first.via_count;
    const verb = x => x < 0 ? "少 " : "多 ";
    return note([
      bold(alt.strategy + " 与 " + first.strategy + " 相比，"),
      (alt.poses_sha256 === first.poses_sha256 ? "各器件位置相同，" : "") +
        "总线长" + verb(difference) + num(Math.abs(difference), 3) + " mm，" +
        (extra ? "过孔" + verb(extra) + Math.abs(extra) + " 个。" : "过孔数相同。") +
        (changed.length ? "多改了 " + names(changed) + "。" : "") +
        (kept.length ? "保住了 " + names(kept) + "。" : ""),
    ]);
  }
  function diagram(g, mode) {
    const list = [...mode.changed_nets, ...mode.preserved_nets];
    const source = mode.source === "saved" ? "保存工程" : "内存对照";
    const focus = group("同板方案", Object.values(g.modes).map(v =>
      toggle("compare-" + v.mode, v.strategy, strategy === v.mode, () => chooseStrategy(v.mode))));
    const control = div("board-tools", focus, row(label("compare-net", "铜线"),
      select("compare-net", [["","全部变化网"], ...list.map(k => [k, k])], net, value => {
        net = value;
        redraw();
      })));
    const legend = [["base","固定或未动"], ["old", net ? "原位置与旧线" : "原位置"], ["limit","新位置与走线"]];
    if (g.zones.length) legend.push(["fault","限高区"]);
    const caption = net ? "选择网络后可切换方案，跟踪相同的网络。" :
      "白箭头指示移动方向。选择一条网查看原线与改线，叠图省略焊盘。";
    return figure(g.case + "  /  " + source, draw.strategy(g, mode, net), legend, caption, control);
  }
  function side(g, mode) {
    const q = mode.opening, zone = q.closest_zone;
    const normal = mode.source === "saved";
    const diff = mode.outside_original_nets;
    const verdict = diff.length ? diff.length + " 条网超出初始范围" :
      mode.not_necessary?.length ? "额外变更 " + mode.not_necessary.length + " 条网" :
      "改动限于初始范围";
    const definitions = [
      ["移动器件", names(mode.moved)],
      ["变化网", names(mode.changed_nets)],
      ["与移动件无关", names(mode.other_nets)],
      ["与初始对象无关", names(diff)],
      ["J1 沿边偏差", fmt(q.j1_along_error_mm)],
      ["J1 名义最小间隙", fmt(q.nominal_min_mm)],
      ["扣除公差后剩余", fmt(q.worst_remaining_mm)],
    ];
    if (zone) definitions.push(["距横梁最近", zone.ref + " · " + zone.kind.toUpperCase() + " " + fmt(zone.gap_mm)]);
    if (mode.not_necessary?.length) definitions.push(["可免改的网络", names(mode.not_necessary)]);
    return el("section", {id:"bench-side", class:"verdict", "aria-live":"polite"},
      div("line", chip(normal ? "保存后复算" : "仅在内存试算", normal ? "eligible" : "review"),
        small(mode.unrouted_pairs + " 对未布通")),
      el("h2", "", verdict),
      p("初始对象 " + names(g.initial_refs) + "。基准共 " + mode.net_count + " 条网。", "hint"),
      keyVal(definitions),
      g.note ? p(g.note, "hint") : p("未测量真实插头和制造公差。名义间隙不能代替最坏余量。", "hint"));
  }
  function comparison() {
    const g = groups[selection], mode = g.modes[strategy];
    const choices = group("按试验切换", keys.map(k =>
      toggle("bench-" + k, titles[k], k === selection, () => chooseCase(k))));
    const metrics = div({class:"stats", id:"bench-metrics"},
      metric("移动器件", mode.moved.length + " 件", "位移合计 " + num(mode.displacement_mm) + " mm"),
      metric("保留铜线网络", mode.preserved_nets.length + " / " + mode.net_count,
        mode.changed_nets.length + " 条网有变化"),
      metric("总线长", num(mode.track_length_mm), "比原板 " + signed(mode.track_length_mm - g.before.track_length_mm) + " mm"),
      metric("过孔", mode.via_count + " 个", "原板 " + g.before.via_count + " 个"));
    const rows = Object.values(g.modes).map(v => [
      btn("row-" + v.mode, v.strategy, () => chooseStrategy(v.mode), v.mode === strategy ? "primary" : "quiet"),
      v.moved.length, num(v.displacement_mm), v.changed_nets.length, v.other_nets.length,
      v.outside_original_nets.length, v.preserved_nets.length + "/" + v.net_count,
      num(v.track_length_mm), v.via_count, v.unrouted_pairs, simple(v.opening.j1_along_error_mm),
      simple(v.opening.j1_z_error_mm), simple(v.opening.worst_remaining_mm),
    ]);
    return [
      head("少改几条网，代价多大？", "每组从同一块原板出发，使用相同的目标壳和冻结约束。仅在组内比较。",
        div("marker", chip("合成板对照", "fixture"), link("proof", "回到证据", "quiet"))),
      choices, metrics, split(diagram(g, mode), side(g, mode)), commentary(g),
      box(el("h2", "", "同组读数  /  " + titles[selection]),
        table(["方案","移件","位移","改网","无关¹","范围外²","保留","线长","过孔","未通","沿边","Z 偏差","最坏剩余"],
          rows,"同板各策略实测"),
        p("长度均为 mm。沿边及 Z 偏差以 J1 插口为准。— 表示未验证。", "hint"),
        p("¹ " + info.other_nets + "  ² " + info.outside_original_nets, "hint")),
      details("compare-seal", "冻结条件与指纹",
        keyVal([["移动前的直接网络", names(g.initial_nets)], ["固定件", names(g.locked)],
          ["受保护网络", names(g.protected)], ["冻结摘要", hash(g.frozen_sha256)],
          ["原板", hash(g.inputs.baseline)], ["目标壳", hash(g.inputs.target)],
          ["约束", hash(g.inputs.constraints)], ["计划", hash(g.inputs.plan)],
          ["当前位姿摘要", hash(mode.poses_sha256)], ["当前工程", mode.project_sha256 ? hash(mode.project_sha256) : "仅内存，未写入"]]),
        p(info.preserved, "hint"), p(info.opening, "hint"), p(info.redraw, "hint")),
      note(info.limits,"amber"), period("proof","回到证据和复现命令"),
    ];
  }
  return comparison;
};
