/* Verbatim local observations and literal anchors. No approval or write action. */
window.BoardFitReading = (ctx, getRanking) => {
  "use strict";
  const {report, el, div, p, small, bold, chip, quote, hash, bullets,
    link, toggle, box, details, row, keyVal, metric, head, note, redraw} = ctx;
  const study = report?.readings;
  const missed = study?.missed || [];
  const first = missed[0] || study?.rows.find(r => !r.exact)?.number || 0;
  let current = first;
  let active = "";
  const show = value => {
    if (value == null) return "未运行";
    if (Array.isArray(value)) return value.join("、") || "无";
    if (typeof value === "boolean") return value ? "只读" : "未限定";
    return value || "空值";
  };
  const pad = number => String(number).padStart(2, "0");
  function mark(text, spans, id, kind) {
    // Python offsets are Unicode code points. Never index this text by UTF-16
    // code units and never parse an untrusted model quote as markup.
    const chars = Array.from(text);
    let pos = 0;
    const content = [];
    for (const s of spans) {
      if (s.start == null || s.start < pos || s.end > chars.length || s.end <= s.start) continue;
      if (chars.slice(s.start, s.end).join("") !== s.text) continue;
      content.push(chars.slice(pos, s.start).join(""), el("mark", kind, s.text));
      pos = s.end;
    }
    return el("p", {id, class: "brief-source"}, ...content, chars.slice(pos).join(""));
  }

  function inspector(text, a, expected) {
    const keys = a.fields;
    const field = keys.find(r => r.key === active)
      || keys.find(r => r.key === "preview_only" && r.same === false)
      || keys.find(r => r.same === false)
      || keys.find(r => r.key === "keep");
    const quoted = field.quote;
    const status = r => r.same == null ? "规则" : r.same ? "同值" : "分歧";
    const matches = keys.filter(r => r.same === true).length;
    const lines = div({role: "group", "aria-label": "点选逐项读数", class: "reading-fields"},
      div("reading-grid reading-titles", ...["核对项", "本机原值", "规则", "对照"].map(smallText => small(smallText))),
      keys.map(r => toggle("read-field-" + r.key,
        [bold(r.title), el("span", "", show(r.model)), el("span", "", show(r.rule)),
          el("span", r.same === false ? "reading-alert" : "", status(r))],
        r === field, () => { active = r.key; redraw(); }, "reading-grid")));
    const answer = expected && show(expected[field.key]);
    const proof = div({class: "reading-source", "aria-live": "polite"},
      div("line", el("h3", "", field.title + " · 原文定位"),
        chip(status(field), field.same === false ? "review" : field.same ? "eligible" : "fixture")),
      mark(text, field.literals, "read-rule-text", "rule"),
      p(field.literal_count ? "青色标出相应字词，语义需结合整句核对。"
        + (field.literal_count > field.literals.length ? " 只显示前 " + field.literals.length + " 项。" : "")
        : "未找到对应字词。工程已有锁定和原板位号也会影响规则结果。", "hint"),
      quoted?.count ? div("reading-original", bold("模型摘录"),
        mark(text, [quoted], "read-model-text", "raw-quote"),
        small("原文第 " + (quoted.start + 1) + " 至 " + quoted.end + " 字"
          + (quoted.count > 1 ? "，共 " + quoted.count + " 处，标首处" : "")))
        : quoted ? note(["摘录未能回指原文", " · ", quoted.text], "amber")
        : p(a.status !== "observed" ? "未取得本机读数，仅显示规则。" : "模型未提供此项摘录。", "hint"),
      keyVal([["本机原值", show(field.model)], ["规则读数", show(field.rule)],
        ...(expected ? [["实验预置答案", answer]] : [])]),
      field.key === "preview_only" && p("未限定只读也不授予写入权。副本计划仍需通过硬约束并由人确认。", "hint"),
      field.key === "keep" && p("这里只核对提及的结构。原壳、安装孔、按键、灯窗始终固定。", "hint"),
      field.key === "movement" && p("原位换型的位移为零。若锁定器件本身，连原位换件也不允许。", "hint"));
    return box(
      div("line", el("h2", "", "点选一项，核对原话"),
        chip(a.status === "observed" ? matches + " / " + keys.length + " 项与规则同值" : "没有模型读数", "fixture")),
      div("reading-sides", lines, proof));
  }

  function selectCase(number) {
    current = number;
    active = "";
    redraw();
  }

  function page() {
    const {ranking, stale} = getRanking();
    if (!ranking) return [head("需求核对", "先建立合成原板。此页只读，不创建副本。"),
      row(link("choose", "进入候选比选", "button primary"))];
    const demo = study?.rows.find(r => r.number === current);
    const a = demo?.advice || ranking.advice;
    const s = demo || ranking.scope;
    const checks = study && Object.values(study.match_by_field);
    const archived = ranking.archived_model;
    const picked = demo ? "合成短句 " + pad(demo.number) : archived ? "冻结记录 · " + archived : "当前比选";
    const allow = demo ? demo.allowed : s.allowed_nets;
    const denied = demo?.plan_denials || [];
    return [
      head("原话、模型与可改范围", "合成 J1 · 读数仅供核对。保留模型原始判断，按原板与明确要求限制副本计划。",
        archived ? link("readback", "返回磁盘回读") : link("choose", "返回候选比选")),
      study && div("stats",
        metric("模型整句全对", study.exact + " / " + study.cases, "对照预置答案"),
        metric("模型字段相符", checks.reduce((n, v) => n + v, 0) + " / " + checks.length * study.cases, "每句七项"),
        metric("模型漏判只读", missed.length + " / " + study.read_only, "只统计只读指令"),
        metric("只读尝试被拦", study.plan_denials + " / " + study.read_only * 3, "每句三款合成件")),
      study && box(
        div("line", el("h2", "", "逐句复核"), small("橙色下划线标出漏判只读的句子")),
        div({class: "reading-picker", role: "group", "aria-label": "合成指令"},
          toggle("read-case-0", "当前比选", !current, () => selectCase(0)),
          study.rows.map(r => toggle("read-case-" + r.number, pad(r.number),
            r.number === current, () => selectCase(r.number), missed.includes(r.number) ? "miss" : ""))),
        p(study.limits, "hint")),
      !demo && stale && note("当前显示上一次完成的比选。请回到候选页重算已编辑的文字。", "amber"),
      box(div("line", bold(picked), chip(archived ? "回读 · 只读" : s.preview_only ? "只读" : s.locked ? "器件锁定" : "需人工确认",
        s.preview_only || s.locked ? "review" : "fixture")),
        p(s.text, "reading-lead"),
        denied.length ? div({id: "read-decision", class: "note amber"},
          bold("未产生写入计划"), " · 即使传入范围已确认，三次调用均无计划编号。",
          missed.includes(current) && " 本机模型漏读了只读要求。")
          : archived ? note("来自已保存的确认计划。回滚保留这条记录，此页不恢复授权。")
          : note("硬约束通过的合成候选 · " + show(demo ? demo.eligible :
            ranking.candidates.filter(c => c.status === "eligible").map(c => c.model))),
        div("scope-meta", small("按网络范围可评估 · " + show(allow)),
          s.max_shift_mm != null && small("位移上限 " + s.max_shift_mm + " mm"),
          small("本机 " + (a.model || "未运行模型"))),
        denied.length ? details("read-stops", "查看三次实际拦截原因",
          denied.map(item => div("", bold(ranking.candidates.find(c => c.key === item.key)?.model || item.key),
            bullets(item.reasons)))) : null),
      inspector(s.text, a, demo?.expected),
      details("read-raw", "原始读数、分歧与来源",
        a.differences?.length ? bullets(a.differences) : p("未记录分歧。"),
        keyVal([["需求摘要", hash(a.input_sha256)], ["提示摘要", hash(a.prompt_sha256)],
          ["本机文件摘要", hash(a.sha256)], ["推理时间", a.seconds != null ? a.seconds + " s" : "未运行"],
          ["人工更正", Object.keys(a.human_corrections || {}).length ? quote(a.human_corrections) : "无"],
          ["Mock", a.mock ? "有" : "未使用"], ["模型审批权", "无"]]),
        a.raw && quote(a.raw), demo && quote(demo.checks)),
      row(link("choose", "返回候选"), link("proof", "核对本机证据"))];
  }
  return page;
};
