/* Native DOM only, for both the same-origin workbench and a file:// review. */
(() => {
  "use strict";
  const report = window.BoardFitB5Report;
  const local = location.protocol === "file:";
  const staticView = local || Boolean(report);
  const draw = window.BoardFitDraw;
  const {num, signed} = draw;
  const state = {fit: "direct", panel: null, phase: "fit"};
  const $ = id => document.getElementById(id);
  const phases = {
    fit: "原壳目标", holes: "真实错孔", choose: "候选比选", readback: "保存回读", proof: "证据",
  };
  const parent = {catalogue: "holes", panel: "holes", intake: "holes", fixed: "readback"};
  const names = {...phases, catalogue: "料号核查", panel: "插头试算", intake: "量测导入", fixed: "固定安装点"};
  names.reading = "原文核对";
  if (report?.optics) {
    parent.optics = "holes";
    names.optics = "读图纠错";
  }
  parent.reading = "choose";
  if (!staticView || report?.sweep) {
    names.travel = "位移与接触";
    parent.travel = "choose";
  }
  if (report?.comparison) {
    names.compare = "同板对照";
    parent.compare = "proof";
  }
  if (report?.protection) {
    names.locks = "保护网络";
    parent.locks = "choose";
  }
  const statusName = {eligible: "可在副本试改", blocked: "明确冲突", review: "证据不足"};
  const decision = {rejected: "已拒绝", rolled_back: "已回滚", pending: "待评审", accepted: "已接受"};
  const pages = {};
  let data, busy = false;

  function el(tag, props, ...nodes) {
    const node = document.createElement(tag);
    if (typeof props === "string") node.className = props;
    else for (const [key, item] of Object.entries(props || {})) {
      if (item == null || item === false) continue;
      if (key.startsWith("on")) node.addEventListener(key.slice(2), item);
      else node.setAttribute(key, item === true ? "" : item);
    }
    node.append(...nodes.flat().filter(x => x !== null && x !== undefined && x !== false));
    return node;
  }
  const div = (cls, ...ch) => el("div", cls, ...ch);
  const p = (text, cls = "") => el("p", cls, text);
  const small = (...ch) => el("span", "muted", ...ch);
  const bold = text => el("strong", "", text);
  const chip = (text, cls = "") => el("span", "chip " + cls, text);
  const tag = key => chip(statusName[key] || key, key);
  const quote = value => el("pre", "raw", typeof value === "string" ? value : JSON.stringify(value, null, 2));
  const hash = value => el("code", "digest", value || "无");
  const bullets = items => el("ul", "points", items.map(item => el("li", "", item)));
  const label = (id, text) => el("label", {for: id}, text);
  const link = (page, text, cls = "button") => el("a", {href: "#" + page, class: cls}, text);
  const btn = (id, text, onclick, cls = "", disabled = false) =>
    el("button", {type: "button", id, onclick, class: cls, disabled}, text);
  const toggle = (id, text, active, onclick, cls = "") =>
    el("button", {type: "button", id, onclick, class: cls, "aria-pressed": String(active)}, text);
  const group = (name, ...items) => div({class: "segments", role: "group", "aria-label": name}, ...items);
  const box = (...ch) => el("section", "paper", ...ch);
  const details = (id, title, ...content) => el("details", {id, class: "fold"},
    el("summary", "", title), ...content);
  const split = (left, right) => div("split", left, right);
  const row = (...items) => div("actions", ...items);
  const keyVal = pairs => el("dl", "values",
    pairs.map(([k, v]) => div("", el("dt", "", k), el("dd", "", v ?? "待核"))));
  const metric = (title, value, hint, cls = "") => div("metric " + cls, small(title), bold(value),
    hint && el("span", "", hint));
  const unit = (value, cls = "", suffix = "mm") => div("number " + cls, bold(value), small(suffix));
  const head = (title, blurb, aside) => div("heading", div("", el("h1", "", title), p(blurb)), aside);
  const note = (text, cls = "") => div("note " + cls, text);

  function table(headings, rows, caption) {
    return div({class: "scroll", tabindex: "0", role: "region", "aria-label": caption},
      el("table", "", el("caption", "sr", caption),
        el("thead", "", el("tr", "", headings.map(value => el("th", {scope: "col"}, value)))),
        el("tbody", "", rows.map(r => el("tr", "", r.map(value => el("td", "", value ?? "待核")))))));
  }
  function select(id, values, current, onchange) {
    return el("select", {id, onchange: event => onchange(event.target.value)},
      values.map(([value, title]) => el("option", {value, selected: value === current}, title)));
  }
  function range(id, bounds, oninput) {
    return el("input", {type: "range", id, ...bounds,
      oninput: event => oninput(Number(event.target.value))});
  }
  function figure(title, drawing, legend, caption, controls, scaleLabel = "尺寸 mm") {
    const chart = div({class: "canvas", tabindex: "-1", role: "region", "aria-label": title}, drawing);
    const zoom = toggle(null, "放大", false, () => {
      const large = chart.classList.toggle("enlarged");
      zoom.textContent = large ? "适应" : "放大";
      zoom.setAttribute("aria-pressed", String(large));
      chart.tabIndex = large ? 0 : -1;
      if (large) chart.scrollLeft = Math.max(0, (chart.scrollWidth - chart.clientWidth) / 2);
    }, "enlarge");
    zoom.title = "切换图纸大小，放大后可左右滚动";
    chart.addEventListener("keydown", e => {
      if (e.key === "Escape" && chart.classList.contains("enlarged")) {
        zoom.click();
        zoom.focus();
      }
    });
    return el("figure", "drawing",
      div("drawhead", bold(title), row(small(scaleLabel), zoom)),
      chart, div("legend", legend.map(([key, text]) =>
        el("span", "key key-" + key, text))),
      el("figcaption", "", controls, caption && p(caption)));
  }
  function safeLink(href, title) {
    // Accept only report-relative documents. A data file cannot direct the
    // browser to the network, a drive root, or a registered protocol.
    if (!staticView || !href || /[:\\?#%]|^\/|(^|\/)\.\.?(\/|$)/.test(href)) {
      return small(title + " · 未附");
    }
    return el("a", {href, class: "evidence-link", target: "_blank", rel: "noopener"}, title, " ↗");
  }
  function download(name, value, title, id = null) {
    return btn(id, title, () => {
      const blob = new Blob([JSON.stringify(value, null, 2) + "\n"], {type: "application/json"});
      const url = URL.createObjectURL(blob);
      const anchor = el("a", {download: name, href: url});
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
  }
  const period = (next, title) => div("forward", link(next, title + "  →", "button primary"));

  async function api(action, params = {}) {
    if (staticView) throw new Error("本地报告只读，试改请启动本机工作台。");
    if (!["127.0.0.1", "localhost"].includes(location.hostname)) throw new Error("仅允许本机回环地址。");
    let response, value;
    try {
      response = await fetch("/api/boardfit/b5-" + action, {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(params),
        mode: "same-origin", cache: "no-store", redirect: "error", credentials: "omit",
        keepalive: action === "edit",
      });
      value = await response.json();
    } catch {
      throw new Error("与本机服务失去连接。若刚才执行了保存或评审，请先从“保存回读”查看记录。");
    }
    if (!response.ok) throw Object.assign(new Error(value.error || "操作未完成"),
      {code: value.code, status: response.status});
    return value;
  }

  function message(text, error = false) {
    const line = $("notice");
    if (!line) return;
    line.className = "notice" + (error ? " error" : "");
    line.hidden = !text;
    line.replaceChildren();
    if (text) line.append(el("span", {role: error ? "alert" : "status"}, text),
      btn("dismiss", "关闭", () => message(""), "quiet"));
  }
  async function attempt(label, job) {
    if (busy) return;
    busy = true;
    const active = document.activeElement?.id;
    $("wait").textContent = label;
    $("wait").hidden = false;
    $("workspace").inert = true;
    message("");
    try {
      await job();
    } catch (error) {
      message(error.message, true);
    } finally {
      busy = false;
      $("wait").hidden = true;
      $("workspace").inert = false;
      if (locationKey() !== state.phase) navigate();
      else if (active && $(active)) $(active).focus({preventScroll: true});
    }
  }
  function redraw(reset = false) {
    const main = $("page"), active = document.activeElement?.id;
    const folds = reset ? [] : [...main.querySelectorAll("details[open][id]")].map(v => v.id);
    const page = state.phase;
    main.replaceChildren(...pages[page]().filter(Boolean));
    for (const id of folds) if ($(id)) $(id).open = true;
    if (!reset && active) $(active)?.focus({preventScroll: true});
    for (const item of document.querySelectorAll(".steps a")) {
      if (item.hash === "#" + (parent[page] || page)) item.setAttribute("aria-current", "page");
      else item.removeAttribute("aria-current");
    }
    document.title = names[page] + " · BoardFit AI";
    document.body.dataset.phase = page;
  }
  function locationKey() {
    const key = location.hash.slice(1);
    return Object.hasOwn(names, key) ? key : "fit";
  }
  function navigate() {
    if (busy) return;
    state.phase = locationKey();
    message("");
    redraw(true);
    window.scrollTo(0, 0);
    $("page").focus({preventScroll: true});
  }
  function jump(key) {
    if (key === state.phase) redraw(true);
    else location.hash = key;
  }

  function brand() {
    const logo = el("span", "logo", el("i"), el("i"), el("i"));
    return el("a", {href: "#fit", class: "brand", "aria-label": "BoardFit AI 原壳目标"},
      logo, el("span", "", "BoardFit ", bold("AI")));
  }
  function shell() {
    const nav = el("nav", {class: "steps", "aria-label": "换型步骤"},
      Object.entries(phases).map(([key, name], i) => el("a", {href: "#" + key},
        el("span", "", "0" + (i + 1)), name)));
    const stamp = el("span", "stamp", "本机离线", small(staticView ? "只读报告" : "试改工作台"));
    document.body.replaceChildren(
      el("a", {class: "skip", href: "#page", onclick: e => {
        e.preventDefault();
        $("page").focus();
      }}, "跳到内容"),
      div({id: "workspace"}, el("header", "", div("bar", brand(), nav, stamp)),
        div("wrap", div("scope-line",
          el("span", "", bold("B5"), "  /  USB-C 原壳换型"),
          el("span", "boundary", "真实换型未达成 · 仅合成副本可试改")),
          el("main", {id: "page", tabindex: "-1"})),
        el("footer", "", div("wrap foot", small("BoardFit AI · B5"), link("proof", "验证边界与复现", "quiet")))),
      div({id: "notice", hidden: true}),
      div({id: "wait", role: "status", "aria-live": "polite", hidden: true}));
  }

  function margins(id, current, onmark) {
    return details(id, "逐项公差与余量 · mm",
      p("最坏余量 = 名义间隙或允许偏差余额 − 累计公差 − 最低要求。负值触发拦截。", "hint"),
      table(["检查项", "名义", "公差", "最坏", "要求", "余量"],
        Object.entries(current.margins).map(([key, r]) => [
          onmark ? btn(null, r.label + " ↗", () => onmark(key), "quiet") : r.label,
          num(r.nominal_mm), num(r.uncertainty_mm), num(r.worst_mm), num(r.required_mm),
          el("strong", r.remaining_mm < 0 ? "negative" : "positive", signed(r.remaining_mm)),
        ]), "逐项公差与余量"),
      p(current.limits, "hint"));
  }
  function fit() {
    const {models, states} = data.intro;
    const current = states[state.fit];
    const shifted = state.fit === "aligned";
    const [dx, dy] = states.alignment_delta_mm;
    const gap = current.margins.center;
    const ok = current.ok;
    const switchTo = key => {state.fit = key; redraw();};
    const move = "沿 Y " + signed(dy, 2) + " mm";
    const tabs = group("比较安装位置",
      toggle("fit-direct", "原位替换", !shifted, () => switchTo("direct")),
      toggle("fit-shift", "补偿后", shifted, () => switchTo("aligned")));
    const hero = head("J1 停产，能保住原壳吗？", data.text,
      div("marker", chip("合成演示", "fixture"), "S-10  /  " + models.original + " → " + models.candidate));
    const title = shifted ? "保持开孔，沿边补偿" : "原位替换超出对中限值";
    const chart = figure("J1  /  沿左板边观察", draw.face(states.original, current),
      [["cut", "原壳开孔"], ["old", "旧件 " + models.original], ["part", "新件 " + models.candidate]],
      "矩形为插口包络。沿板边为 Y，竖直为 Z。放大刻度表示沿边中心偏差。", tabs);
    const result = el("section", {class: "verdict", "aria-live": "polite"},
      div("line", chip(ok ? "对中通过" : "明确冲突", ok ? "eligible" : "blocked"), small("合成尺寸试算")),
      el("h2", "", title),
      p("沿边中心偏差 ΔY", "sub"),
      unit(signed(current.along_error_mm), ok ? "positive" : "negative"),
      keyVal([
        ["对中限值", "±" + num(current.center_limit_mm) + " mm"],
        ["累计公差", num(gap.uncertainty_mm) + " mm"],
        ["最坏剩余", el("strong", ok ? "positive" : "negative", signed(gap.remaining_mm) + " mm")],
      ]),
      p(shifted
        ? "板和开孔均未移动。还要核对固定焊盘、保护网络和写后铜线。"
        : "插口未碰孔壁，中心偏差仍超限。试着只移动 J1。", "explain"),
      btn("try-fit", shifted ? "还原原位比较" : "试移 J1  ·  " + move, () => switchTo(shifted ? "direct" : "aligned"), "primary full"));
    const summary = data.survey.summary;
    return [hero, split(chart, result),
      div("next-strip",
        div("", bold("真实料号能直接换吗？"),
          p((data.survey.full ? summary.codes + " 个料号已逐项核对。" : "本机尺寸摘录。") +
            "两款六触点的焊盘重合，定位孔却错开了。")),
        link("holes", "用真实孔位复算  →", "button primary")),
      details("fit-datum", "开孔为何固定 · 原始读数与计算依据",
        keyVal([
          ["数据来源", data.teaching.conditions.evidence],
          ["原板", data.teaching.board.evidence],
          ["开孔宽 × 高", current.slot_size_mm.map(v => num(v, 2)).join(" × ") + " mm"],
          ["中心 Y / Z", current.slot_center_mm.map(v => num(v, 2)).join(" / ") + " mm"],
          ["J1 中心 X / Y", current.origin_mm.map(v => num(v, 2)).join(" / ") + " mm"],
          ["补偿 ΔX / ΔY", [dx, dy].map(v => signed(v)).join(" / ") + " mm"],
        ]),
        p(states.limits, "hint"), download("B5-teaching.json", data.teaching, "导出合成量测表")),
      margins("fit-margins", current)];
  }

  function evidence() {
    const survey = data.survey;
    const script = ".\\.venv\\Scripts\\eda-persona.exe ui --case B5 --port 0 --no-browser --output-root outputs/boardfit-b5/workbench";
    const summary = survey.summary;
    const limits = box(
      el("h2", "", "哪些结论可以复核"),
      keyVal([
        ["真实器件", "只读核对。缺可替换的完整证据，未对原生供应商器件写入。"],
        ["合成器件", "六触点和四个独立固定焊盘。只有通过核对的测试副本可写。"],
        ["离线连通", "从保存后的原理图、封装、端点、铜线和过孔复算。"],
        ["官方格式", "逐文件查看回执。“未验证”表示无有效通过记录。"],
        ["原生 ERC / DRC / 飞线", "未验证。未在完全离线的客户端中打开测试工程。"],
        ["装配与实物", "仅局部包络与公差试算。缺完整 STEP、旧壳实测与实体试装。"],
      ]));
    const guide = box(el("h2", "", "两分钟走查"),
      el("ol", "guide",
        el("li", "", link("fit", "对比原位与补偿", "quiet"), "，看 Y 偏差是否越过对中限值。"),
        el("li", "", link("holes", "移动真实件", "quiet"), "，对齐孔位时再看焊盘排。"),
        el("li", "", link("choose", "比选十焊盘合成件", "quiet"), "，切到 BF-1002，查看必要走线。"),
        el("li", "", link("readback", "查保存后的铜线", "quiet"), "，复核固定件、网络和摘要。")),
      el("h3", "", "再用三分钟查边界"),
      row(link("catalogue", "真实料号"), survey.shortlist?.observations && link("shortlist","原件比选"),
        link("panel", "插头与支柱"), link("intake", "量测表"),
        report?.optics && link("optics", "读图纠错"),
        staticView && link("fixed", "固定安装点"), report?.protection && link("locks", "试锁 VBUS"),
        report?.readings && link("reading", "模型漏判与原文"), report?.comparison && link("compare", "同板对照")));
    return [
      head("验证边界与证据", "真实筛查、合成试改、条件算例分别留存。当前结果不能用于投产。",
        chip(staticView ? "本地只读" : "回环服务", "fixture")),
      div("twocol", guide, limits),
      report?.results?.length && box(el("h2", "", "本轮复测"),
        table(["检查", "实测", "范围"], report.results, "本轮复测结果")),
      report?.links?.length && box(el("h2", "", "本机证据索引"),
        div("evidence-list", report.links.map(r =>
          div("", safeLink(r.path, r.title), p(r.description, "hint"))))),
      details("audit-keys", "真实资料范围与摘要", p(survey.scope), quote(summary),
        survey.file_hashes && quote(survey.file_hashes)),
      box(el("h2", "", "启动回环工作台"),
        p("在项目根目录的 PowerShell 运行。复制终端打印的本机地址，端口由系统分配。Ctrl+C 关闭本次服务。"),
        quote(report?.command || "$env:EDA_PERSONA_OFFLINE_ONLY = '1'\n" + script),
        p("未指定本机筛查目录时使用少量尺寸摘录。默认按确定性规则核对，不连接外部模型。", "hint")),
    ];
  }

  async function start() {
    if (local && !report) throw new Error("只读验收数据未加载。请将验收入口与随附资源目录放在一起。");
    data = staticView ? report.catalogue : await api("catalogue");
    if (data.survey.aligned?.length) {
      names.register = "逐脚配准";
      parent.register = "holes";
    }
    if (data.survey.shortlist?.observations) {
      names.shortlist = "原件比选";
      parent.shortlist = "holes";
    }
    const context = {
      state, data, report, staticView, draw, $, el, div, p, small, bold, chip, tag, statusName, quote,
      hash, bullets, label, link, btn, toggle, group, box, details, split, row, keyVal, metric, unit,
      head, note, table, select, range, figure, download, period, margins, message, attempt, redraw,
      api, jump, decision, num, signed, safeLink,
    };
    Object.assign(pages, {fit, proof: evidence}, window.BoardFitReal(context), await window.BoardFitTrial(context));
    if (report?.comparison) pages.compare = window.BoardFitBench(context);
    if (report?.protection) pages.locks = window.BoardFitProtection(context);
    shell();
    window.addEventListener("hashchange", navigate);
    navigate();
  }
  start().catch(error => {
    document.body.replaceChildren(el("main", "loading", el("h1", "", "本机资料未就绪"),
      p(error.message, "negative"), p("检查配套资源及本机工作台是否仍在运行。")));
  });
})();
