/* Verbatim local observations and literal anchors. No approval or write action. */
window.BoardFitLiteral = (el, text, spans, id, kind) => {
  // Python offsets are Unicode code points. Keep the original text, including
  // newlines, full-width digits and spaces, and never parse it as markup.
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
};

// One rendering for candidate selection and the final, signed confirmation.
// The server computes the effects. Links here only select the cited words.
window.BoardFitScope = (ctx, ranking, capLabel, lastSubmitted) => {
  "use strict";
  const {el, div, p, small, bold, chip, toggle, details, keyVal, link, staticView, report} = ctx;
  const s = ranking.scope;
  const gaps = (s.coverage_gaps || []).map(gap => ({
    ...gap, subject: ({shift: "位移", route: "走线", pour: "铜区", model: "型号"})[gap.action] || "操作范围",
    effect: "pending",
  }));
  const basis = [...(s.basis || []), ...gaps].sort((a, b) => a.start - b.start || a.end - b.end);
  const cap = s.max_shift_mm;
  const caps = basis.filter(x => x.effect === "limit" && x.subject === s.ref);
  const unclear = basis.filter(x => x.effect === "pending");
  const motionGaps = unclear.filter(x => x.action === "shift");
  const pending = s.clarifications?.length > 0 || s.coverage_gaps?.length > 0;
  const held = s.preview_only || s.locked || pending;
  const approval = s.approval;
  const permission = s.locked ? "仅分析 · 禁止换型" :
    approval?.state === "pending" ? "等待批准 · 仅分析" : s.preview_only ? "仅分析" :
    pending ? (approval?.edge ? "对象待澄清" : "待澄清 · 暂停写入") :
    staticView ? "合成副本 · 存档" : "可申请副本预览";
  const known = cap === 0 ? "仅原位 · " + capLabel(0) :
    cap != null ? "位移上限 " + capLabel(cap) : "";
  const motion = motionGaps.length ? (known && known + " · ") + "位移待澄清" :
    known || "位移未另限制";
  const protectedDirect = s.direct_nets.filter(n => s.protected_nets.includes(n));
  const names = values => values?.join("、") || "无";
  const summary = row => ({
    limit: row.value === 0 ? "保持原位" : "最多移动 " + capLabel(row.value),
    part_lock: "禁止更换", copy_request: "要求在副本操作", mention: "原文提及",
    analysis_only: row.when === "after_confirmation" ? "尚待确认，本次仅分析" : "本次仅分析",
    preserve: row.action === "orientation" ? "朝向与板面固定" : "保持不变",
    route_only: "仅在指定网络内评估", pending: "需要澄清",
    hypothetical: "试算条件", not_required: "本句未另限位置",
    reference: "原壳对照值 " + row.value + " mm",
    exclude_model: "已排除该型号", select_model: "指定型号",
  })[row.effect] || "待核对";
  const explanation = div({id: "scope-explanation", class: "literal-hint", role: "status", hidden: true});
  const source = div("literal-text");
  const render = rows => source.replaceChildren(
    window.BoardFitLiteral(el, s.text, rows, "scope-words", "rule"));
  render([]);
  const buttons = [];
  function cite(key, title, rows, why, cls = "") {
    const button = toggle("basis-" + key, title, false, e => {
      if (!e.currentTarget.isConnected) return;
      const active = button.getAttribute("aria-pressed") !== "true";
      for (const item of buttons) item.setAttribute("aria-pressed", String(active && item === button));
      render(active ? rows : []);
      explanation.hidden = !active;
      explanation.textContent = active ? why : "";
      if (active) (source.querySelector("mark") || source).scrollIntoView({block: "nearest"});
    }, "literal-action " + cls);
    button.setAttribute("aria-controls", "scope-words scope-explanation");
    buttons.push(button);
    return button;
  }
  const veto = basis.filter(x => x.effect === "analysis_only");
  const locks = basis.filter(x => x.effect === "part_lock");
  const copy = basis.filter(x => x.effect === "copy_request");
  const selection = basis.filter(x => x.action === "target");
  const readings = basis.filter(x => x.action === "measure");
  const events = approval?.events || [];
  const allow = s.locked ? locks : s.preview_only ? veto :
    pending ? (approval?.edge ? [approval.edge] : [...unclear, ...readings]) :
    [...events, ...copy].sort((a,b) => a.start - b.start || b.end - a.end);
  const reason = s.locked ? s.ref + " 已锁定。请核对禁止更换的要求和原板锁定。" :
    approval?.state === "pending" ? "批准条件尚未满足。可核对几何、试算位移，当前不能生成写入计划。" :
    s.preview_only ? "许可范围不含本次副本换型。可以继续比较与试算。" :
    approval?.edge ? "板边与接口是两个对象。明确移动的是接口后，才能把这个上限用于 J1。" :
    pending ? s.clarifications.join(" ") : staticView ? "存档只读，所列范围对应当时的合成演示。" :
    "只评估合成副本。候选通过硬约束后，还须确认允许范围与具体计划。原工程始终只读。";
  const winning = motionGaps.length ? motionGaps :
    cap == null ? basis.filter(x => x.effect === "not_required")
    : caps.filter(x => x.value === cap);
  const distance = motionGaps.length ? s.clarifications.join(" ") :
    cap != null ? (caps.length > 1 ? "多项限制取最严。" : "") +
      "以冻结的原板位置为基准，" + s.ref + " 二维位移不得超过 " + capLabel(cap) + "。" :
      "原话未另设数值上限。仍须满足原壳、板边、接触和布线要求。";
  return [
    div("literal-line",
      el("span", {id: "scope-caption", class: "muted"}, lastSubmitted ? "上次提交" : "本次原话"),
      source, chip("合成原件 " + ranking.source.model, "fixture")),
    div({class: "literal-facts", role: "group", "aria-label": "点选生效范围，定位原话"},
      lastSubmitted ? el("button", {id: "basis-permission", class: "literal-action held", disabled: true},
        "已失效 · 请重算") : cite("permission", permission, allow, reason, held ? "held" : "eligible"),
      cite("motion", motion, winning, distance, motionGaps.length ? "held" : ""),
      readings.length ? cite("dimensions", "原壳读数 " + readings.length + " 项", readings,
        readings.map(x=>x.subject + " " + x.value + " mm").join("、") +
        "。按冻结原壳核对，这些尺寸不增加可用位移。" +
        (s.clarifications || []).filter(x=>x.includes("冻结原壳")).join(" ")) : null,
      cite("target", s.ref + (s.locked ? " 已锁定" : " 换型 · 另 " + s.fixed_components.length + " 件固定"),
        s.locked ? locks : selection,
        (selection.length ? "" : "原话未指明位号，按当前选择展示分析。") +
        "固定" + names(s.fixed_structure) + "及其他 " + s.fixed_components.length + " 件。原板和原壳不写入。"),
      cite("protected", protectedDirect.length ? "保护直连 " + names(protectedDirect) :
        "锁定 " + s.protected_nets.length + " 条网络",
        basis.filter(x => x.action === "route"),
        "锁定网络 " + names(s.protected_nets) + "。可评估的直连网络 " + names(s.allowed_nets) + "。另受本次操作权限约束。"),
      small("点选查看依据"),
      link("reading", report?.readings ? "模型漏判时怎么办？ ↗" : "原文与规则 ↗", "quiet")),
    explanation,
    details("scope-basis", "原文依据与固定范围" + (basis.length ? " · " + basis.length + " 处" : ""),
      events.length > 0 && div("approval-events", events.map((event,i) => {
        const timing = event.physical ? "待核对" :
          {pending:"等待批准", denied:"未获许可", analysis:"仅分析", stated:"原话声明"}[event.timing];
        const action = event.action ? event.action.text : "未指定动作";
        const destination = {original:"原件", copy:"副本", analysis:"分析材料", unspecified:"未指定文件"}[event.destination];
        const meaning = [event.physical ? "工程条件" : event.actors?.join("、") || event.actor || "未指明审批人", event.medium, timing,
          event.object, action, destination].filter(Boolean).join(" · ");
        return cite("approval-" + i, [bold("「" + event.text + "」"), el("span", "", meaning)],
          [event, event.action].filter(Boolean).sort((a,b) => a.start - b.start),
          "第 " + (event.start + 1) + " 至 " + event.end + " 字。" + meaning + "。原文声明仍须核对。", "literal-term");
      })),
      basis.length ? div("literal-index", basis.map((row, i) => {
        const meaning = row.subject + " · " + summary(row);
        return cite("term-" + i, [el("span", "", "「" + row.text + "」"), bold(meaning)], [row],
          (row.reason || meaning + "。") + "原文第 " + (row.start + 1) + " 至 " + row.end + " 字。", "literal-term");
      })) : p("没有可定位的原句片段。请直接核对本页原话与保护范围。", "hint"),
      keyVal([["固定结构", names(s.fixed_structure)], ["固定器件", names(s.fixed_components)],
        ["锁定网络", names(s.protected_nets)], ["可评估的直连网络", names(s.allowed_nets)]])),
  ];
};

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
  const mark = (...args) => window.BoardFitLiteral(el, ...args);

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
