"use strict";
/* EDA Persona Studio v0.10 — local console.
 * CSP: default-src 'self'. Every piece of user / model text is written with
 * textContent or text nodes; no innerHTML, no inline handlers in markup. */

const $ = (id) => document.getElementById(id);
const SVGNS = "http://www.w3.org/2000/svg";
const form = $("provider-form"),
  fields = form.elements;
const wishForm = $("wish-form"),
  wishFields = wishForm.elements;
let providers = null,
  presets = { styles: [], style_labels: {}, cases: [] },
  status = null;
let mapped = new Set(),
  discovered = [],
  editId = 0;
const latency = new Map();

const TEMPLATES = [
  [
    "555 呼吸灯 + Type-C 充电",
    "做一块锂电池供电的 555 呼吸灯板，带 TP4056 Type-C 充电管理、电源开关和充电状态指示灯。",
  ],
  [
    "STM32F103 最小系统",
    "设计一块 STM32F103C8T6 最小系统板：Type-C 供电，AMS1117-3.3 稳压，8MHz 晶振，SWD 下载接口，复位按键和电源指示灯。",
  ],
  [
    "24V 转 5V Buck 电源控制板",
    "设计一块 24V 输入转 5V/2A 的 Buck 降压电源控制板，带输入防反接、保险丝、输出滤波电容、电源指示灯和接线端子。",
  ],
];
const STAGES = ["Style Profiler", "Architect", "Schematic", "Placement", "Critic"];
const STAGE_OF = { "Style Profiler": 0, Architect: 1, Schematic: 2, Placement: 3, Critic: 4, Delivery: 4 };
const SEVERITY_RANK = { ok: 0, repaired: 1, warning: 2, failed: 3 };

/* ------------------------------------------------------------------ helpers */
function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function icon(name, cls = "ic") {
  const svg = document.createElementNS(SVGNS, "svg");
  svg.setAttribute("class", cls);
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(SVGNS, "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}
function btn(label, cls = "btn", iconName) {
  const b = el("button", undefined, cls);
  b.type = "button";
  if (iconName) b.append(icon(iconName));
  if (label) b.append(document.createTextNode(label));
  return b;
}
function notice(message = "", kind = "") {
  $("status").textContent = message;
  $("status").className = "notice" + (kind ? " " + kind : "");
  $("status").hidden = !message;
}
async function api(path, method = "GET", data) {
  const opts = { method };
  if (method === "POST") {
    opts.headers = { "Content-Type": "application/json" };
    opts.body = JSON.stringify(data ?? {});
  }
  const response = await fetch(path, opts);
  let result;
  try {
    result = await response.json();
  } catch {
    throw Error("服务器返回了无法解析的响应（HTTP " + response.status + "）");
  }
  if (!response.ok) throw Error(result.error || "请求失败");
  return result;
}
async function busy(button, task) {
  button.disabled = true;
  notice();
  try {
    await task();
  } catch (e) {
    notice(e.message, "bad");
  } finally {
    button.disabled = false;
  }
}
function action(label, handler, cls = "btn") {
  const b = btn(label, cls);
  b.onclick = () => busy(b, handler);
  return b;
}
function table(headers, rows) {
  const wrap = el("div", undefined, "tablewrap"),
    t = el("table");
  const tr = t.createTHead().insertRow();
  headers.forEach((h) => tr.append(el("th", h)));
  const body = t.createTBody();
  for (const row of rows) {
    const r = body.insertRow();
    row.forEach((cell) => r.append(cell instanceof Node ? wrapCell(cell) : el("td", String(cell ?? ""))));
  }
  wrap.append(t);
  return wrap;
}
function wrapCell(node) {
  const td = el("td");
  td.append(node);
  return td;
}
function check(name, value, label, selected) {
  const node = el("label", undefined, "check"),
    input = el("input");
  Object.assign(input, { type: "checkbox", name, value, checked: selected });
  node.append(input, el("span", label));
  return node;
}
const num = (n) => Number(n || 0).toLocaleString("en-US");
function fmtMs(ms) {
  ms = Number(ms) || 0;
  return ms < 1000 ? ms.toFixed(1) + " ms" : (ms / 1000).toFixed(1) + " s";
}
function ago(seconds) {
  const d = Date.now() / 1000 - seconds;
  if (d < 60) return "刚刚";
  if (d < 3600) return Math.floor(d / 60) + "分钟前";
  if (d < 86400) return Math.floor(d / 3600) + "小时前";
  return Math.floor(d / 86400) + "天前";
}
function styleLabel(name) {
  return presets.style_labels[name] || name || "默认风格";
}
const narrow = () => window.matchMedia("(max-width: 899px)").matches;

/* ------------------------------------------------------------------ layout */
function setCollapsed(collapsed) {
  $("app").classList.toggle("collapsed", collapsed);
  $("expand-sidebar").hidden = !collapsed;
  $("scrim").hidden = collapsed || !narrow();
}
$("toggle-sidebar").onclick = () => setCollapsed(true);
$("expand-sidebar").onclick = () => setCollapsed(false);
$("scrim").onclick = () => setCollapsed(true);
window.addEventListener("resize", () => {
  $("scrim").hidden = $("app").classList.contains("collapsed") || !narrow();
});

let view = "wish";
let wishMode = "welcome";
let resultTitle = "";
function showView(name) {
  view = name;
  for (const id of ["wish", "providers", "eval", "settings"]) $(id).hidden = id !== name;
  document.querySelectorAll(".side-nav [data-view]").forEach((b) => {
    if (b.dataset.view === name) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  notice();
  updateTopbar();
  $("scroll").scrollTop = 0;
  if (name === "settings") {
    markSettingsNav("set-group-models");
    if (!settingsData) loadSettings();
    else renderSettings();
  }
  if (narrow()) setCollapsed(true);
}
function setWishMode(mode) {
  wishMode = mode;
  $("welcome").hidden = mode !== "welcome";
  $("wish-result").hidden = mode !== "result";
  updateTopbar();
}
function updateTopbar() {
  const inResult = view === "wish" && wishMode === "result";
  $("topbar-title").textContent =
    view === "providers"
      ? "供应商管理"
      : view === "eval"
        ? "兼容性评测"
        : view === "settings"
          ? "设置"
          : inResult
          ? "硬件工作台 · " + (resultTitle || "新设计")
          : "";
  $("topbar-new").hidden = !inResult;
  $("close-wish-result").hidden = !inResult;
}
document.querySelectorAll("[data-view]").forEach((b) => {
  b.onclick = () => showView(b.dataset.view);
});
$("side-provider").onclick = () => showView("providers");

function newDesign(clear = true) {
  displayed = null;
  selectedRun = null;
  if (clear && !job) {
    wishFields.wish_text.value = "";
    syncComposer();
  }
  $("wish-result").replaceChildren();
  showView("wish");
  setWishMode("welcome");
  renderRuns();
  wishFields.wish_text.focus({ preventScroll: true });
}
$("new-design").onclick = $("ws-new").onclick = $("topbar-new").onclick = () => newDesign(true);
$("close-wish-result").onclick = () => newDesign(false);

/* ------------------------------------------------------------------ status */
const ROLES = ["style_profiler", "architect", "schematic", "placement", "critic"];
const MOCK_REF = { profile: "mock", model: "deterministic" };
let settingsData = null; // last payload from GET/POST /api/settings
let draftSettings = null; // editable copy shown on the settings page
let sessionOutputRoot = null; // folder picked from the workbench chip for this session

function shortModel(label) {
  if (!label) return "";
  if (label === "确定性算法") return "确定性";
  const i = String(label).lastIndexOf(" / ");
  return i >= 0 ? label.slice(i + 3) : String(label);
}
function isLlmLabel(label) {
  return !!label && label !== "确定性算法" && label !== "跟随激活供应商";
}
function roleModelCount() {
  return new Set(Object.values(status?.role_models || {}).filter(isLlmLabel)).size;
}
function baseName(path) {
  const parts = String(path || "").split(/[\\/]+/).filter(Boolean);
  return parts.at(-1) || String(path || "");
}

async function loadStatus() {
  try {
    status = await api("/api/status");
  } catch {
    status = null;
  }
  const ready = !!status?.lceda_available;
  $("side-model").textContent =
    status?.execution_mode === "role_routing"
      ? "五角色协同 · " + (shortModel(status.role_models?.architect) || "主模型")
      : status?.active_profile
        ? status.active_profile + " · " + (status.active_model || "default")
        : "未激活供应商 · Mock 离线";
  $("side-eda").textContent = ready ? "嘉立创EDA 已就绪" : "离线生成模式";
  $("side-eda-dot").className = "dot " + (ready ? "ok" : "idle");
  $("eda-float-dot").className = "dot " + (ready ? "ok" : "idle");
  $("eda-float-text").textContent =
    (ready ? "嘉立创EDA就绪" : "离线生成模式") + (status?.version ? " · v" + status.version : "");
  syncSaveRoot();
  rebuildModelChoice();
}

/* Composer model selector: orchestration modes + every saved model, grouped by provider. */
function defaultChoice() {
  if (status?.execution_mode === "role_routing") return "mode:role_routing";
  return status?.active_profile ? "mode:active" : "mode:mock";
}
function rebuildModelChoice() {
  const sel = $("model-choice");
  const prev = sel.value;
  while (sel.children.length > 1) sel.lastElementChild.remove();
  const activeOpt = sel.querySelector('option[value="mode:active"]');
  activeOpt.disabled = !status?.active_profile;
  activeOpt.textContent = status?.active_profile
    ? "⚡ 当前激活供应商（" + status.active_profile + "）"
    : "⚡ 当前激活供应商（未配置）";
  for (const p of settingsData?.model_catalog || []) {
    const group = el("optgroup");
    group.label = p.profile + (p.vendor && p.vendor !== p.profile ? " · " + p.vendor : "");
    for (const model of p.models || [])
      group.append(new Option(model, "single:" + JSON.stringify({ profile: p.profile, model })));
    if (group.children.length) sel.append(group);
  }
  const usable = [...sel.options].filter((o) => !o.disabled).map((o) => o.value);
  sel.value = sel.dataset.user === "1" && usable.includes(prev) ? prev : defaultChoice();
  syncModelLabels();
}
function currentChoice() {
  const value = $("model-choice").value || "mode:mock";
  if (value.startsWith("single:")) {
    const ref = JSON.parse(value.slice(7));
    return { mode: "single", profile: ref.profile, model: ref.model };
  }
  return { mode: value.slice(5) };
}
function choiceModelLabel(c = currentChoice()) {
  if (c.mode === "single") return c.model;
  if (c.mode === "mock") return "Mock 离线";
  if (c.mode === "role_routing") {
    const n = roleModelCount();
    return "五角色协同 · " + (n ? n + " 模型" : "确定性");
  }
  return status?.active_model || "未激活供应商";
}
function choiceVendorLabel(c = currentChoice()) {
  if (c.mode === "single") return c.profile;
  if (c.mode === "mock") return "mock";
  if (c.mode === "role_routing") {
    const arch = status?.role_models?.architect || "";
    return arch.includes(" / ") ? arch.split(" / ")[0] : "五角色协同";
  }
  return status?.active_vendor || status?.active_profile || "—";
}
function currentModel() {
  return choiceModelLabel();
}
function currentVendor() {
  return choiceVendorLabel();
}
function syncModelLabels() {
  const c = currentChoice();
  $("model-hint").textContent = choiceModelLabel(c);
  $("model-hint").title = choiceVendorLabel(c) + " · " + choiceModelLabel(c);
  $("model-pill").textContent =
    c.mode === "single"
      ? c.profile + " · " + c.model
      : c.mode === "role_routing"
        ? "架构师 · " + (shortModel(status?.role_models?.architect) || "主模型")
        : c.mode === "active"
          ? status?.active_profile
            ? (status.active_vendor || status.active_profile) + " · " + status.active_model
            : "未激活供应商"
          : "Mock · 离线生成";
}
$("model-choice").onchange = () => {
  $("model-choice").dataset.user = "1";
  syncModelLabels();
};

/* Save location chip and the native folder picker. */
function effectiveRoot() {
  return sessionOutputRoot || status?.effective_output_root || "";
}
function syncSaveRoot() {
  const root = effectiveRoot();
  $("save-root-label").textContent =
    "保存至：" + (root ? baseName(root) : "默认目录") + (sessionOutputRoot ? "（本次）" : "");
  $("save-root-chip").title = root
    ? "工程保存位置：" + root + "\n点击选择其他文件夹"
    : "点击选择工程保存位置";
}
async function pickDirectory(initial) {
  const response = await fetch("/api/pick-directory", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(initial ? { initial_dir: initial } : {}),
  });
  let data = {};
  try {
    data = await response.json();
  } catch {
    /* handled below */
  }
  if (response.status === 501) {
    const err = Error(data.error || "当前环境无法打开文件夹选择窗口。");
    err.noGui = true;
    throw err;
  }
  if (!response.ok) throw Error(data.error || "请求失败");
  return data.cancelled ? null : data.path;
}
function focusOutputRootInput() {
  const input = $("set-output-root");
  input.scrollIntoView({ block: "center", behavior: "smooth" });
  input.focus({ preventScroll: true });
}
$("save-root-chip").onclick = async () => {
  const chip = $("save-root-chip");
  chip.disabled = true;
  toast("正在打开文件夹选择窗口…");
  try {
    const path = await pickDirectory(effectiveRoot());
    if (!path) {
      hideToast();
      return;
    }
    sessionOutputRoot = path;
    syncSaveRoot();
    toast("本次设计将保存至 " + path, "ok", [["设为默认目录", () => saveDefaultRoot(path)]]);
  } catch (e) {
    if (e.noGui) {
      showView("settings");
      focusOutputRootInput();
      toast("当前环境无法打开文件夹选择窗口，请在「默认工程保存位置」中直接填写本地目录。", "warn");
    } else toast(e.message, "bad");
  } finally {
    chip.disabled = false;
  }
};
async function saveDefaultRoot(path) {
  if (!settingsData) await loadSettings();
  const wasDirty = settingsDirty();
  try {
    const body = normalizeSettings({ ...clone(settingsData.settings), output_root: path });
    settingsData = await api("/api/settings", "POST", body);
    if (wasDirty) draftSettings.output_root = settingsData.settings.output_root;
    else draftSettings = clone(settingsData.settings);
    sessionOutputRoot = null;
    await loadStatus();
    renderSettings(true);
    toast("已将默认工程保存位置设为 " + settingsData.settings.output_root, "ok");
  } catch (e) {
    toast("设为默认失败：" + e.message, "bad");
  }
}

/* Lightweight toast in the canvas corner. */
let toastTimer = 0;
function hideToast() {
  clearTimeout(toastTimer);
  $("toast").hidden = true;
}
function toast(message, kind = "", actions = []) {
  const t = $("toast");
  clearTimeout(toastTimer);
  t.className = "toast" + (kind ? " " + kind : "") + (view === "settings" ? " raised" : "");
  t.replaceChildren(el("span", message, "toast-text"));
  for (const [label, handler] of actions) {
    const b = btn(label, "toast-action");
    b.onclick = () => {
      hideToast();
      handler();
    };
    t.append(b);
  }
  const close = btn("", "toast-close");
  close.setAttribute("aria-label", "关闭提示");
  close.append(icon("x"));
  close.onclick = hideToast;
  t.append(close);
  t.hidden = false;
  toastTimer = setTimeout(hideToast, actions.length ? 10000 : kind ? 4500 : 15000);
}

/* ------------------------------------------------------------------ composer */
function syncComposer() {
  const ta = wishFields.wish_text;
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight, 200) + "px";
  $("send").classList.toggle("ready", !!ta.value.trim() && !job);
}
wishFields.wish_text.addEventListener("input", syncComposer);
wishFields.wish_text.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    submitWish();
  }
});
wishForm.onsubmit = (e) => {
  e.preventDefault();
  submitWish();
};
function fillTemplate(text) {
  wishFields.wish_text.value = text;
  syncComposer();
  wishFields.wish_text.focus();
  wishFields.wish_text.setSelectionRange(text.length, text.length);
}
function closeTemplateMenu() {
  $("template-menu").hidden = true;
  $("template-btn").setAttribute("aria-expanded", "false");
}
$("template-btn").onclick = (e) => {
  e.stopPropagation();
  const open = $("template-menu").hidden;
  $("template-menu").hidden = !open;
  $("template-btn").setAttribute("aria-expanded", String(open));
};
document.addEventListener("click", (e) => {
  if (!$("template-menu").hidden && !$("template-menu").contains(e.target)) closeTemplateMenu();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeTemplateMenu();
});
$("template-pick").onchange = () => {
  const i = $("template-pick").value;
  if (i !== "") fillTemplate(TEMPLATES[Number(i)][1]);
  $("template-pick").value = "";
};
TEMPLATES.forEach(([title, text], i) => {
  $("template-pick").append(new Option(title, String(i)));
  const item = btn("", "tpl-item");
  item.setAttribute("role", "menuitem");
  item.append(el("strong", title), el("small", text));
  item.onclick = () => {
    closeTemplateMenu();
    fillTemplate(text);
  };
  $("template-menu").append(item);
});

/* ------------------------------------------------------------------ live monitor */
function createMonitor() {
  const m = { base: 0, baseAt: performance.now(), state: "running", open: false, userToggled: false };
  m.root = el("section", undefined, "monitor running");
  m.root.setAttribute("aria-label", "模型实时执行监控");

  const head = el("div", undefined, "mon-head");
  const title = el("div", undefined, "mon-title");
  m.dot = el("span", undefined, "mon-dot");
  m.msg = el("span", "正在启动五角色硬件协同工作流…", "mon-msg");
  m.msg.setAttribute("aria-live", "polite");
  title.append(m.dot, m.msg);
  const meta = el("div", undefined, "mon-meta");
  m.attempt = el("span");
  m.budget = el("span");
  m.timer = el("span", "0.0 s", "mon-timer");
  meta.append(m.attempt, m.budget, m.timer);
  head.append(title, meta);

  const stepper = el("ol", undefined, "stepper");
  m.steps = STAGES.map((name, i) => {
    const li = el("li", undefined, "step wait");
    const mark = el("span", undefined, "step-mark");
    const text = el("span", undefined, "step-text");
    const time = el("span", "等待中", "step-time");
    const model = el("span", undefined, "step-model");
    text.append(el("span", i + 1 + ". " + name, "step-name"), time, model);
    li.append(mark, text, el("span", undefined, "step-bar"));
    stepper.append(li);
    return { li, mark, time, model };
  });

  const term = el("div", undefined, "term");
  const tabs = el("div", undefined, "term-tabs");
  tabs.setAttribute("role", "tablist");
  m.tabs = {};
  m.counts = {};
  for (const [key, label] of [
    ["thinking", "思考过程"],
    ["output", "电路 JSON 输出"],
    ["events", "执行事件流"],
  ]) {
    const t = btn("", "term-tab");
    t.setAttribute("role", "tab");
    m.counts[key] = el("span", key === "events" ? "0" : "0 字", "term-count");
    t.append(document.createTextNode(label), m.counts[key]);
    t.onclick = () => {
      m.userTab = true;
      selectTab(m, key);
      setOpen(m, true, true);
    };
    m.tabs[key] = t;
    tabs.append(t);
  }
  m.toggle = btn("展开", "term-toggle", "chevron");
  m.toggle.onclick = () => setOpen(m, !m.open, true);
  tabs.append(el("span", undefined, "spacer"), m.toggle);

  m.body = el("div", undefined, "term-body");
  m.thinking = el("pre", undefined, "term-pane mono");
  m.output = el("pre", undefined, "term-pane mono code");
  m.events = el("ol", undefined, "term-pane events");
  m.body.append(m.thinking, m.output, m.events);
  term.append(tabs, m.body);
  m.fallback = el("div", undefined, "mon-fallback");
  m.fallback.hidden = true;
  m.root.append(head, m.fallback, stepper, term);
  selectTab(m, "thinking");
  setOpen(m, false);
  m.thinkingText = m.outputText = null;
  m.eventsKey = "";
  return m;
}
function selectTab(m, key) {
  m.tab = key;
  for (const [k, t] of Object.entries(m.tabs)) {
    t.classList.toggle("on", k === key);
    t.setAttribute("aria-selected", String(k === key));
  }
  m.thinking.hidden = key !== "thinking";
  m.output.hidden = key !== "output";
  m.events.hidden = key !== "events";
}
function setOpen(m, open, byUser = false) {
  if (byUser) m.userToggled = true;
  m.open = open;
  m.body.hidden = !open;
  m.toggle.lastChild.textContent = open ? "收起" : "展开";
  m.toggle.classList.toggle("open", open);
}
function tickMonitor(m) {
  if (m.state !== "running") return;
  m.timer.textContent = ((m.base + performance.now() - m.baseAt) / 1000).toFixed(1) + " s";
}
function writePane(pre, text, placeholder, cursor) {
  const stick = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 24;
  pre.replaceChildren(document.createTextNode(text || placeholder));
  pre.classList.toggle("empty", !text);
  if (cursor) pre.append(el("span", "▍", "cursor"));
  if (stick) pre.scrollTop = pre.scrollHeight;
}
function renderSteps(m, live, traces, state, roleModels) {
  const agg = STAGES.map(() => ({ ms: 0, rank: -1, n: 0 }));
  for (const t of traces || []) {
    const i = STAGE_OF[t.agent];
    if (i === undefined) continue;
    agg[i].ms += Number(t.duration_ms) || 0;
    agg[i].rank = Math.max(agg[i].rank, SEVERITY_RANK[t.status] ?? 0);
    agg[i].n++;
  }
  const active = live ? Math.max(0, Math.min(4, (live.stage_index || 1) - 1)) : 0;
  m.steps.forEach((s, i) => {
    const a = agg[i];
    let cls, mark, time;
    if (state === "running" && i === active) {
      cls = "run";
      mark = "";
      time = live?.active_agent && live.active_agent !== STAGES[i] ? live.active_agent + " 运行中" : "运行中";
    } else if (state === "running" && i > active) {
      cls = "wait";
      mark = "";
      time = "等待中";
    } else if (a.n) {
      cls = ["done", "done repaired", "warn", "fail"][a.rank];
      mark = a.rank === 3 ? "✕" : a.rank === 2 ? "!" : "✓";
      time = (a.rank === 1 ? "已修复 · " : "") + fmtMs(a.ms);
    } else if (state === "running") {
      cls = "done";
      mark = "✓";
      time = "已完成";
    } else {
      cls = "wait skipped";
      mark = "";
      time = "未执行";
    }
    s.li.className = "step " + cls;
    s.mark.textContent = mark;
    s.time.textContent = time;
    const label = roleModels?.[ROLES[i]];
    s.model.textContent = label ? shortModel(label) : "";
    s.model.title = label || "";
    s.model.className = "step-model" + (isLlmLabel(label) ? " llm" : "");
  });
}
function updateMonitor(m, live, traces, finalState) {
  const state = finalState || "running";
  m.state = state;
  m.root.className = "monitor " + state;
  if (live?.role_models) m.roleModels = live.role_models;
  renderSteps(m, live, traces, state, m.roleModels);
  if (!live) {
    if (finalState) {
      m.msg.textContent = finalState === "done" ? "已完成" : "已中止";
      m.dot.textContent = finalState === "done" ? "✓" : "✕";
    }
    return;
  }
  const model = live.model || "模型";
  if (state === "running") {
    m.dot.textContent = "";
    m.msg.textContent = live.message || "正在运行五角色硬件协同工作流…";
  } else if (state === "done") {
    m.dot.textContent = "✓";
    m.msg.textContent =
      live.thinking_chars || live.output_chars
        ? "已完成 · " + model + " 思考 " + num(live.thinking_chars) + " 字，输出 " + num(live.output_chars) + " 字"
        : "已完成 · " + model + " 完成五角色协同设计";
  } else {
    m.dot.textContent = "✕";
    const failed = (traces || []).filter((t) => t.status === "failed").pop();
    m.msg.textContent = "已中止 · " + (failed ? failed.agent + "：" + failed.summary : live.message || "工作流未完成");
  }
  m.attempt.textContent = live.max_attempts ? "第 " + (live.attempt || 1) + "/" + live.max_attempts + " 次" : "";
  m.budget.textContent =
    state !== "running" && live.completion_tokens
      ? "用量 " + num(live.prompt_tokens) + " + " + num(live.completion_tokens) + " tokens"
      : live.max_tokens
        ? "预算 " + num(live.max_tokens) + " tokens"
        : "";
  m.base = Number(live.elapsed_ms) || 0;
  m.baseAt = performance.now();
  m.timer.textContent = (m.base / 1000).toFixed(1) + " s";

  m.counts.thinking.textContent = num(live.thinking_chars) + " 字";
  m.counts.output.textContent = num(live.output_chars) + " 字";
  const running = state === "running";
  if (live.thinking_preview !== m.thinkingText || running !== m.wasRunning) {
    m.thinkingText = live.thinking_preview;
    writePane(
      m.thinking,
      live.thinking_preview,
      running ? "等待模型返回思考过程…" : "本次运行没有返回思考过程（Mock 离线或非推理模型）。",
      running && live.channel === "thinking",
    );
  }
  if (live.output_preview !== m.outputText || running !== m.wasRunning) {
    m.outputText = live.output_preview;
    writePane(
      m.output,
      live.output_preview,
      running ? "等待模型输出电路拓扑 JSON…" : "本次运行没有流式 JSON 输出记录。",
      running && live.channel === "content",
    );
  }
  m.wasRunning = running;
  const events = live.events || [];
  m.counts.events.textContent = String(events.length);
  const key = events.length + ":" + (events.at(-1)?.ts_ms ?? "");
  if (key !== m.eventsKey) {
    m.eventsKey = key;
    const stick = m.events.scrollTop + m.events.clientHeight >= m.events.scrollHeight - 24;
    m.events.replaceChildren(
      ...(events.length
        ? events.map((ev) => {
            const li = el("li", undefined, "ev ev-" + String(ev.type || "").replace(/[^a-z_]/g, ""));
            const text = el("span", undefined, "ev-text");
            if (ev.type === "llm_fallback") text.append(el("span", "自动回退", "ev-flag"));
            text.append(document.createTextNode(ev.text || ev.type || ""));
            li.append(
              el("span", ((Number(ev.ts_ms) || 0) / 1000).toFixed(1) + "s", "ev-ts mono"),
              el("span", ev.agent || "—", "ev-agent"),
              text,
            );
            return li;
          })
        : [el("li", "暂无事件", "ev empty")]),
    );
    if (stick) m.events.scrollTop = m.events.scrollHeight;
  }
  const fallback = events.filter((ev) => ev.type === "llm_fallback").at(-1);
  m.fallback.hidden = !fallback;
  if (fallback)
    m.fallback.replaceChildren(
      el("span", "自动回退", "ev-flag"),
      document.createTextNode(
        (fallback.from_model || "主模型") +
          " 请求失败，已切换至 " +
          (fallback.to_model || "回退模型") +
          (fallback.text ? " · " + fallback.text : ""),
      ),
    );

  if (running) {
    if (!m.userTab) {
      if (live.channel === "content" && m.tab !== "output") selectTab(m, "output");
      else if (live.channel === "thinking" && m.tab !== "thinking") selectTab(m, "thinking");
    }
    if (!m.userToggled && !m.open && (live.active_agent === "Architect" || live.channel !== "idle"))
      setOpen(m, true);
  } else if (!m.userToggled) {
    setOpen(m, false);
  }
}

/* ------------------------------------------------------------------ run views */
let job = null; // the in-flight wish (only one at a time)
let displayed = null; // run view currently mounted in #wish-result
let selectedRun = null;
let runsCache = [];

function buildRunView(meta) {
  const v = { meta };
  v.root = el("div", undefined, "run-view");
  const req = el("div", undefined, "request");
  const bubble = el("div", undefined, "bubble");
  bubble.append(el("p", meta.wish_text, "bubble-text"));
  v.tags = el("div", undefined, "tags");
  bubble.append(v.tags);
  req.append(bubble);
  v.monitor = createMonitor();
  v.delivery = el("div", undefined, "delivery");
  v.delivery.id = "delivery";
  v.root.append(req, v.monitor.root, v.delivery);
  setTags(v, meta);
  return v;
}
function setTags(v, meta) {
  v.tags.replaceChildren(
    ...(meta.mode_label ? [el("span", meta.mode_label, "tag accent")] : []),
    el("span", styleLabel(meta.style_preset), "tag"),
    el("span", meta.model || "—", "tag"),
    el("span", meta.vendor || "—", "tag"),
  );
}
function mountRunView(v, title) {
  displayed = v;
  resultTitle = title;
  $("wish-result").replaceChildren(v.root);
  showView("wish");
  setWishMode("result");
}
function finishRunView(v, r) {
  const info = r.provider_info || {};
  const live = r.live_summary;
  v.meta.model = live?.model || info.model || v.meta.model;
  v.meta.vendor = live?.vendor || info.vendor || v.meta.vendor;
  setTags(v, v.meta);
  if (r.role_models && Object.keys(r.role_models).length) v.monitor.roleModels = r.role_models;
  updateMonitor(v.monitor, live, r.traces, r.ok ? "done" : "failed");
  showDelivery(v.delivery, r);
}

async function submitWish() {
  if (job) {
    notice("已有一个设计正在生成，请等待完成。", "warn");
    return;
  }
  const text = wishFields.wish_text.value.trim();
  if (!text) {
    wishFields.wish_text.focus();
    return;
  }
  closeTemplateMenu();
  notice();
  const choice = currentChoice();
  const data = {
    wish_text: text,
    style_preset: wishFields.style_preset.value || "modular_netlabel",
    model_mode: choice.mode,
    progress_id: crypto.randomUUID(),
  };
  if (choice.mode === "single") {
    data.profile = choice.profile;
    data.model = choice.model;
  }
  if (sessionOutputRoot) data.output_root = sessionOutputRoot;
  const v = buildRunView({
    wish_text: text,
    style_preset: data.style_preset,
    model:
      choice.mode === "role_routing"
        ? "架构师 · " + (shortModel(status?.role_models?.architect) || "主模型")
        : choiceModelLabel(choice),
    vendor: choiceVendorLabel(choice),
    mode_label: choice.mode === "role_routing" ? "五角色协同" : "",
  });
  if (choice.mode === "role_routing" && status?.role_models) v.monitor.roleModels = status.role_models;
  const title = text.length > 22 ? text.slice(0, 22) + "…" : text;
  job = { view: v, title, started: Date.now() };
  selectedRun = null;
  mountRunView(v, title);
  setSending(true);
  renderRuns();
  const m = v.monitor;
  const ticker = setInterval(() => tickMonitor(m), 100);
  let running = true;
  const poll = async () => {
    if (!running) return;
    try {
      const p = await api("/api/progress?id=" + encodeURIComponent(data.progress_id));
      if (running) {
        if (p.live) updateMonitor(m, p.live, p.traces);
        else if (p.traces?.length) renderSteps(m, null, p.traces, "running");
      }
    } catch {
      /* The final response carries the complete trace. */
    }
    if (running) setTimeout(poll, 350);
  };
  poll();
  try {
    const r = await api("/api/wish", "POST", data);
    running = false;
    finishRunView(v, r);
    v.runId = r.run_id;
    const shown = displayed === v;
    job = null;
    await loadRuns();
    const summary = runsCache.find((x) => x.id === r.run_id);
    if (shown) {
      selectedRun = r.run_id;
      resultTitle = summary?.title || title;
      updateTopbar();
      renderRuns();
    } else {
      notice("设计「" + (summary?.title || title) + "」已" + (r.ok ? "完成" : "中止") + "，可在左侧工作区查看。", r.ok ? "ok" : "warn");
    }
  } catch (e) {
    running = false;
    updateMonitor(m, null, [], "failed");
    m.msg.textContent = "已中止 · " + e.message;
    showError(v.delivery, e.message, text);
    job = null;
    renderRuns();
  } finally {
    clearInterval(ticker);
    setSending(false);
  }
}
function setSending(on) {
  $("send").classList.toggle("loading", on);
  $("send").setAttribute("aria-label", on ? "正在生成" : "开始生成");
  syncComposer();
}

async function openRun(id) {
  if (job && job.view.runId === undefined && id === "__job__") {
    mountRunView(job.view, job.title);
    selectedRun = null;
    renderRuns();
    return;
  }
  selectedRun = id;
  renderRuns();
  try {
    const r = await api("/api/runs/" + encodeURIComponent(id));
    if (selectedRun !== id) return;
    const summary = runsCache.find((x) => x.id === id);
    const v = buildRunView({
      wish_text: r.wish_text || summary?.wish_text || summary?.title || id,
      style_preset: r.style_preset,
      model: summary?.model,
      vendor: summary?.vendor,
      mode_label: summary?.provider === "role_routing" ? "五角色协同" : "",
    });
    v.runId = id;
    finishRunView(v, r);
    mountRunView(v, summary?.title || String(r.wish_text || id).slice(0, 22));
  } catch (e) {
    notice(e.message, "bad");
    await loadRuns();
  }
}

/* ------------------------------------------------------------------ history */
async function loadRuns() {
  try {
    runsCache = (await api("/api/runs")).runs || [];
  } catch {
    /* keep the last known list */
  }
  renderRuns();
}
function runItem(title, timeText, dotCls, selected, onClick, tip) {
  const li = el("li");
  const b = btn("", "run-item" + (selected ? " on" : ""));
  if (selected) b.setAttribute("aria-current", "true");
  b.title = tip || title;
  const meta = el("span", undefined, "run-meta");
  meta.append(el("span", undefined, "dot " + dotCls), el("span", timeText));
  b.append(el("span", title, "run-title ellipsis"), meta);
  b.onclick = onClick;
  li.append(b);
  return li;
}
function renderRuns() {
  const q = $("run-search").value.trim().toLowerCase();
  const list = $("run-list");
  const items = [];
  if (job && !q)
    items.push(runItem(job.title, "生成中", "live", displayed === job.view, () => openRun("__job__"), job.title));
  for (const r of runsCache) {
    const hay = (r.title + " " + r.wish_text + " " + r.model).toLowerCase();
    if (q && !hay.includes(q)) continue;
    const tip =
      r.wish_text + "\n" + (r.ok ? "✓ 通过" : "✕ 中止") + " · " + r.model + " · " + fmtMs(r.elapsed_ms);
    items.push(
      runItem(r.title, ago(r.created_at), r.ok ? "ok" : "bad", selectedRun === r.id, () => openRun(r.id), tip),
    );
  }
  if (!items.length)
    items.push(el("li", q ? "没有匹配的设计记录" : "新建一条硬件需求开始设计", "run-empty"));
  list.replaceChildren(...items);
}
$("search-toggle").onclick = () => {
  const box = $("run-search");
  box.hidden = !box.hidden;
  if (box.hidden) {
    box.value = "";
    renderRuns();
  } else box.focus();
};
$("run-search").oninput = renderRuns;
setInterval(renderRuns, 30000);

/* ------------------------------------------------------------------ delivery */
const lightbox = $("lightbox");
let zoom = 1;
function setZoom(value) {
  zoom = Math.min(6, Math.max(0.25, value));
  $("lightbox-img").style.width = zoom * 100 + "%";
  $("lightbox-zoom").textContent = Math.round(zoom * 100) + "%";
}
$("zoom-in").onclick = () => setZoom(zoom * 1.25);
$("zoom-out").onclick = () => setZoom(zoom / 1.25);
$("zoom-reset").onclick = () => setZoom(1);
$("lightbox-close").onclick = () => lightbox.close();
lightbox.onclick = (event) => {
  if (event.target === lightbox) {
    const box = lightbox.getBoundingClientRect();
    if (
      event.clientX < box.left ||
      event.clientX > box.right ||
      event.clientY < box.top ||
      event.clientY > box.bottom
    )
      lightbox.close();
  }
};
function openLightbox(title, src) {
  $("lightbox-title").textContent = title;
  $("lightbox-img").src = $("lightbox-original").href = src;
  $("lightbox-img").alt = title;
  setZoom(1);
  lightbox.showModal();
}

function deliveryActions(r) {
  const bar = el("div", undefined, "delivery-actions");
  const msg = el("span", undefined, "action-status");
  msg.setAttribute("role", "status");
  const open = btn("在嘉立创EDA中打开工程", "btn primary", "open");
  open.onclick = async () => {
    open.disabled = true;
    msg.className = "action-status";
    msg.textContent = "正在调用本机嘉立创EDA…";
    try {
      await api("/api/open-project", "POST", { project_dir: r.project_dir });
      msg.textContent = "已在嘉立创EDA中打开工程";
      msg.classList.add("ok");
    } catch (e) {
      msg.textContent = e.message;
      msg.classList.add("bad");
    } finally {
      open.disabled = false;
    }
  };
  const download = el("a", undefined, "btn");
  download.append(icon("download"), document.createTextNode("下载 .eprj3 工程包"));
  download.href = "/api/download-project?id=" + encodeURIComponent(r.run_id);
  download.download = "";
  const copy = btn("复制工程路径", "btn", "copy");
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(r.project_dir);
      msg.className = "action-status ok";
      msg.textContent = "已复制：" + r.project_dir;
    } catch {
      msg.className = "action-status";
      msg.textContent = r.project_dir;
    }
  };
  bar.append(open, download, copy);
  if (r.delivery?.mode === "native") {
    const manufacture = btn("导出制造文件", "btn", "download");
    manufacture.onclick = async () => {
      manufacture.disabled = true;
      msg.textContent = "正在导出 BOM、Gerber、贴片坐标和 STEP…";
      try {
        const result = await api("/api/export-mfg", "POST", {run_id: r.run_id});
        msg.textContent = "制造文件已保存至 " + result.directory;
        if (result.step_scope === "board_only") msg.textContent += "（STEP 仅含板体）";
      } catch (e) {
        msg.textContent = e.message;
      } finally {
        manufacture.disabled = false;
      }
    };
    bar.append(manufacture);
  }
  msg.textContent = (r.warnings || []).join(" ");
  bar.append(msg);
  return bar;
}
function kpi(label, value, unit) {
  const card = el("div", undefined, "kpi");
  const v = el("div", undefined, "kpi-value mono");
  v.append(document.createTextNode(value));
  if (unit) v.append(el("small", unit));
  card.append(el("div", label, "kpi-label"), v);
  return card;
}
function sectionTitle(text, extra) {
  const h = el("div", undefined, "sec-head");
  h.append(el("h3", text));
  if (extra) h.append(extra);
  return h;
}
function showDelivery(d, r) {
  const report = r.critic_report || { summary_by_severity: {}, findings_by_designator: {} };
  d.replaceChildren();
  if (r.ok && r.project_dir) {
    const ready = el("div", undefined, "ready-card");
    const txt = el("div");
    txt.append(
      el("strong", "工程已交付"),
      el("span", "解压后在嘉立创EDA专业版中打开 " + String(r.artifacts?.eprj3 || "").split(/[\\/]/).pop(), "muted"),
    );
    if (r.saved_root || r.project_dir)
      txt.append(el("span", "已保存至 " + (r.project_dir || r.saved_root), "mono-path ready-path"));
    ready.append(el("span", "✓", "ready-mark"), txt);
    d.append(ready, deliveryActions(r));
    if (r.open_warning) d.append(el("p", r.open_warning, "inline-warn"));
  } else if (!r.ok) {
    const failed = (r.traces || []).filter((t) => t.status === "failed");
    const reason = failed.length
      ? failed.map((t) => t.agent + "：" + t.summary).join("；")
      : "Critic 退出码 " + report.exit_code + "，未通过交付审查。";
    d.append(abortCard(reason, r.wish_text));
  }

  const gallery = el("div", undefined, "gallery");
  for (const [key, title] of [
    ["sch_preview", "原理图预览"],
    ["pcb_preview", "PCB 布局预览"],
    ["enclosure_preview", "板壳叠加预览"],
  ]) {
    if (!r.previews?.[key]) continue;
    const fig = el("figure", undefined, "preview");
    const head = el("figcaption");
    head.append(el("span", title), icon("expand"));
    const frame = btn("", "preview-frame");
    frame.setAttribute("aria-label", "放大查看" + title);
    const img = el("img");
    img.src = r.previews[key];
    img.alt = title;
    img.loading = "lazy";
    frame.append(img);
    frame.onclick = () => openLightbox(title, img.src);
    fig.append(head, frame);
    gallery.append(fig);
  }
  if (gallery.children.length) d.append(sectionTitle("设计预览"), gallery);

  const metrics = r.metrics || {};
  const sev = report.summary_by_severity || {};
  const kpis = el("div", undefined, "kpis");
  if (metrics.overall_score != null) {
    kpis.append(
      kpi("布局评分", Number(metrics.overall_score).toFixed(1)),
      kpi("飞线总长", Math.round(Number(metrics.total_ratline_length_mm) || 0), "mm"),
      kpi("预计交叉", String(metrics.estimated_ratline_crossings ?? "—")),
    );
  }
  const critic = el("div", undefined, "kpi critic");
  const badges = el("div", undefined, "sev-row");
  for (const s of ["P0", "P1", "P2", "P3"]) {
    const n = sev[s] ?? 0;
    badges.append(el("span", s + ":" + n, "sev " + s.toLowerCase() + (n ? " hit" : "")));
  }
  critic.append(el("div", "Critic E0–E6 审查", "kpi-label"), badges);
  kpis.append(critic);
  d.append(sectionTitle("布局指标与审查"), kpis);

  const findings = Object.entries(report.findings_by_designator || {}).flatMap(([ref, items]) =>
    items.map((i) => [ref, el("span", i.severity, "sev " + String(i.severity).toLowerCase() + " hit"), i.code, i.message]),
  );
  if (findings.length) d.append(table(["器件", "等级", "规则", "说明"], findings));
  const notes = [...(report.title_block_intrusions || []), ...(report.llm_review_notes || [])];
  if (notes.length) {
    const ul = el("ul", undefined, "notes");
    notes.forEach((n) => ul.append(el("li", String(n))));
    d.append(ul);
  }

  const links = el("div", undefined, "files");
  Object.entries(r.previews || {}).forEach(([name, url]) => {
    const a = el("a", undefined, "file-link");
    a.append(icon("file"), document.createTextNode(name));
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener";
    links.append(a);
  });
  if (links.children.length) d.append(sectionTitle("产物文件"), links);
  const paths = [
    ["保存目录", r.saved_root],
    ["工程目录", r.project_dir],
    ["输出目录", r.output_dir],
  ].filter(([, value]) => value);
  if (paths.length) {
    const dl = el("dl", undefined, "paths");
    for (const [label, value] of paths) {
      const row = el("div", undefined, "path-row");
      row.append(el("dt", label), el("dd", value, "mono-path"));
      dl.append(row);
    }
    d.append(sectionTitle("本地保存位置"), dl);
  }
}
function abortCard(reason, wishText) {
  const card = el("div", undefined, "abort-card");
  card.append(el("strong", "生成中止"), el("p", reason));
  const row = el("div", undefined, "row");
  const again = btn("重新编辑需求", "btn", "edit");
  again.onclick = () => {
    newDesign(false);
    if (wishText) fillTemplate(wishText);
  };
  const switchP = btn("切换供应商", "btn", "plug");
  switchP.onclick = () => showView("providers");
  row.append(again, switchP);
  card.append(row);
  return card;
}
function showError(d, message, wishText) {
  d.replaceChildren(abortCard("生成请求失败：" + message, wishText));
}

/* ------------------------------------------------------------------ settings */
const clone = (o) => JSON.parse(JSON.stringify(o));
const sameRef = (a, b) => !!a && !!b && a.profile === b.profile && a.model === b.model;
const SLOT_TITLES = {
  default_model: "默认主模型",
  fallback: "添加回退模型",
  "role:style_profiler": "Style Profiler · 风格画像师",
  "role:architect": "Circuit Architect · 电路架构师",
  "role:schematic": "Schematic Restyler · 原理图师",
  "role:placement": "Placement Solver · 物理布局师",
  "role:critic": "Electrical Critic · 电气审查官",
};

function normalizeSettings(s) {
  const c = clone(s);
  c.output_root = (c.output_root || "").trim() || null;
  c.lceda_path = (c.lceda_path || "").trim() || null;
  c.max_repair_rounds = Number(c.max_repair_rounds) || 3;
  c.auto_open_in_eda = !!c.auto_open_in_eda;
  return c;
}
function settingsDirty() {
  return (
    !!settingsData &&
    !!draftSettings &&
    JSON.stringify(normalizeSettings(draftSettings)) !==
      JSON.stringify(normalizeSettings(settingsData.settings))
  );
}
async function loadSettings() {
  try {
    settingsData = await api("/api/settings");
  } catch (e) {
    notice("读取设置失败：" + e.message, "bad");
    return;
  }
  if (!draftSettings || !settingsDirty()) draftSettings = clone(settingsData.settings);
  renderSettings();
  rebuildModelChoice();
}
function catalogHas(ref) {
  return (
    ref.profile === "mock" ||
    (settingsData?.model_catalog || []).some((p) => p.profile === ref.profile)
  );
}
function refLabel(ref) {
  return ref.profile === "mock" ? "Mock · 离线确定性" : ref.profile + " · " + ref.model;
}
function mainModelRef() {
  if (draftSettings?.default_model) return draftSettings.default_model;
  return status?.active_profile && status.active_model
    ? { profile: status.active_profile, model: status.active_model }
    : null;
}
function setValue(id, ref, emptyText) {
  const node = $(id);
  node.replaceChildren();
  node.classList.toggle("is-empty", !ref);
  if (ref) {
    node.append(el("span", refLabel(ref), "ellipsis"));
    if (!catalogHas(ref)) node.append(el("span", "供应商已删除", "tag warn"));
    node.title = refLabel(ref);
  } else {
    node.append(el("span", emptyText, "ellipsis"));
    node.title = emptyText;
  }
}
function renderSettings(force = false) {
  if (!draftSettings) return;
  const s = draftSettings;
  $("exec-mode")
    .querySelectorAll("button")
    .forEach((b) => {
      const on = b.dataset.mode === s.execution_mode;
      b.classList.toggle("on", on);
      b.setAttribute("aria-checked", String(on));
    });
  const routing = s.execution_mode === "role_routing";
  $("role-mode-hint").hidden = routing;
  $("role-mode-hint").closest(".set-card").classList.toggle("dim", !routing);

  setValue(
    "val-default_model",
    s.default_model,
    status?.active_profile
      ? "跟随当前激活供应商（" + status.active_profile + " · " + status.active_model + "）"
      : "跟随当前激活供应商（未配置）",
  );
  const list = $("fallback-list");
  list.replaceChildren();
  (s.fallback_models || []).forEach((ref, i) => {
    const chip = el("span", undefined, "ref-chip" + (catalogHas(ref) ? "" : " stale"));
    chip.title = refLabel(ref);
    chip.append(el("span", i + 1 + ". " + refLabel(ref), "ellipsis"));
    const x = btn("", "ref-chip-x");
    x.setAttribute("aria-label", "移除回退模型 " + refLabel(ref));
    x.append(icon("x"));
    x.onclick = () => {
      draftSettings.fallback_models.splice(i, 1);
      renderSettings();
    };
    chip.append(x);
    list.append(chip);
  });
  if (!list.children.length) list.append(el("span", "未配置回退模型", "set-value is-empty"));
  for (const role of ROLES)
    setValue(
      "val-role-" + role,
      s.role_models?.[role],
      role === "architect" ? "跟随默认主模型" : "确定性算法（默认）",
    );

  const out = $("set-output-root"),
    exe = $("set-lceda-path");
  if (force || document.activeElement !== out) out.value = s.output_root || "";
  if (force || document.activeElement !== exe) exe.value = s.lceda_path || "";
  $("output-root-hint").textContent =
    "当前生效：" +
    (settingsData?.effective_output_root || "—") +
    (s.output_root ? "" : "（控制台默认目录）");
  $("set-max-repair").value = String(s.max_repair_rounds || 3);
  $("set-auto-open").checked = !!s.auto_open_in_eda;
  syncSaveBar();
}
function syncSaveBar() {
  const dirty = settingsDirty();
  $("settings-savebar").classList.toggle("dirty", dirty);
  $("savebar-text").textContent = dirty ? "有未保存的设置更改" : "所有设置已保存";
  $("settings-save").disabled = $("settings-discard").disabled = !dirty;
}
$("exec-mode")
  .querySelectorAll("button")
  .forEach((b) => {
    b.onclick = () => {
      if (!draftSettings) return;
      draftSettings.execution_mode = b.dataset.mode;
      renderSettings();
    };
  });
$("set-output-root").oninput = () => {
  if (!draftSettings) return;
  draftSettings.output_root = $("set-output-root").value.trim() || null;
  syncSaveBar();
};
$("set-lceda-path").oninput = () => {
  if (!draftSettings) return;
  draftSettings.lceda_path = $("set-lceda-path").value.trim() || null;
  syncSaveBar();
};
$("set-max-repair").onchange = () => {
  if (!draftSettings) return;
  draftSettings.max_repair_rounds = Number($("set-max-repair").value);
  syncSaveBar();
};
$("set-auto-open").onchange = () => {
  if (!draftSettings) return;
  draftSettings.auto_open_in_eda = $("set-auto-open").checked;
  syncSaveBar();
};
$("reset-output-root").onclick = () => {
  if (!draftSettings) return;
  draftSettings.output_root = null;
  renderSettings(true);
};
$("pick-output-root").onclick = async () => {
  const b = $("pick-output-root");
  b.disabled = true;
  try {
    const path = await pickDirectory(
      draftSettings?.output_root || settingsData?.effective_output_root || "",
    );
    if (path && draftSettings) {
      draftSettings.output_root = path;
      renderSettings(true);
      toast("已选择 " + path + "，点击「保存设置」后生效。", "ok");
    }
  } catch (e) {
    if (e.noGui) {
      focusOutputRootInput();
      toast("当前环境无法打开文件夹选择窗口，请直接在输入框中填写本地目录路径。", "warn");
    } else toast(e.message, "bad");
  } finally {
    b.disabled = false;
  }
};
$("settings-discard").onclick = () => {
  if (!settingsData) return;
  draftSettings = clone(settingsData.settings);
  renderSettings(true);
};
$("settings-save").onclick = async () => {
  const b = $("settings-save");
  b.disabled = true;
  try {
    settingsData = await api("/api/settings", "POST", normalizeSettings(draftSettings));
    draftSettings = clone(settingsData.settings);
    $("model-choice").dataset.user = "";
    sessionOutputRoot = null;
    await loadStatus();
    renderSettings(true);
    toast("设置已保存", "ok");
  } catch (e) {
    toast("保存失败：" + e.message, "bad");
    syncSaveBar();
  }
};

/* Search filter across every setting row (title, description, field name, current value). */
$("settings-search").oninput = () => {
  const q = $("settings-search").value.trim().toLowerCase();
  let any = false;
  document.querySelectorAll("#settings .set-group").forEach((group) => {
    let groupVisible = false;
    group.querySelectorAll(".set-card").forEach((card) => {
      const headHit = !!q && card.querySelector(".set-card-head").textContent.toLowerCase().includes(q);
      let visible = 0;
      card.querySelectorAll(".set-row").forEach((row) => {
        const hay = (row.textContent + " " + (row.dataset.keywords || "")).toLowerCase();
        const hit = !q || headHit || hay.includes(q);
        row.hidden = !hit;
        if (hit) visible++;
      });
      card.hidden = !visible;
      if (visible) groupVisible = true;
    });
    group.hidden = !groupVisible;
    if (groupVisible) any = true;
  });
  $("settings-empty").hidden = any;
};

/* Sub-navigation: smooth scroll + scroll-spy highlight. */
function markSettingsNav(id) {
  $("settings-nav")
    .querySelectorAll("button")
    .forEach((b) => b.classList.toggle("on", b.dataset.target === id));
}
$("settings-nav")
  .querySelectorAll("button")
  .forEach((b) => {
    b.onclick = () => {
      const group = $(b.dataset.target);
      if (group.hidden) {
        $("settings-search").value = "";
        $("settings-search").oninput();
      }
      markSettingsNav(b.dataset.target);
      group.scrollIntoView({ behavior: "smooth", block: "start" });
    };
  });
$("scroll").addEventListener("scroll", () => {
  if (view !== "settings") return;
  const sc = $("scroll");
  const top = sc.getBoundingClientRect().top;
  const groups = [...document.querySelectorAll("#settings .set-group")].filter((g) => !g.hidden);
  if (!groups.length) return;
  let current = groups[0].id;
  for (const g of groups) if (g.getBoundingClientRect().top - top <= 96) current = g.id;
  if (sc.scrollTop + sc.clientHeight >= sc.scrollHeight - 4) current = groups.at(-1).id;
  markSettingsNav(current);
});

/* Unified grouped model selector dialog. */
let msSlot = null;
function slotRef(slot) {
  if (!draftSettings) return null;
  if (slot === "default_model") return draftSettings.default_model;
  if (slot.startsWith("role:")) return draftSettings.role_models?.[slot.slice(5)] || null;
  return null;
}
function quickOptions(slot) {
  if (slot === "fallback") return [];
  if (slot === "default_model" || slot === "role:architect") {
    return [
      {
        title: slot === "default_model" ? "跟随当前激活供应商" : "跟随默认主模型",
        desc: status?.active_profile
          ? "当前激活：" + status.active_profile + " · " + status.active_model
          : "尚未激活任何供应商",
        ref: null,
      },
      { title: "Mock · 离线确定性", desc: "不调用任何模型，适合离线演示与回归测试", ref: MOCK_REF },
    ];
  }
  const main = mainModelRef();
  return [
    { title: "确定性算法（不调用模型）", desc: "使用内置确定性算法完成该环节", ref: null },
    {
      title: "跟随主模型",
      desc: main ? "使用 " + refLabel(main) : "尚未配置主模型或激活供应商",
      ref: main,
      disabled: !main,
    },
  ];
}
function openModelSelector(slot) {
  if (!draftSettings) return;
  msSlot = slot;
  $("ms-title").textContent = "选择模型 · " + (SLOT_TITLES[slot] || "");
  $("ms-sub").textContent =
    slot === "fallback"
      ? "主模型失败或超时时按顺序切换到这些模型"
      : "单击即选定，点击「保存设置」后生效";
  $("ms-query").value = "";
  renderModelSelector();
  $("model-selector").showModal();
  $("ms-query").focus();
}
function applySlot(ref) {
  const slot = msSlot;
  if (slot === "default_model") draftSettings.default_model = ref ? clone(ref) : null;
  else if (slot === "fallback") {
    if (ref && !draftSettings.fallback_models.some((r) => sameRef(r, ref)))
      draftSettings.fallback_models.push(clone(ref));
  } else if (slot?.startsWith("role:")) draftSettings.role_models[slot.slice(5)] = ref ? clone(ref) : null;
  $("model-selector").close();
  renderSettings();
}
function renderModelSelector() {
  const q = $("ms-query").value.trim().toLowerCase();
  const list = $("ms-list");
  const current = slotRef(msSlot);
  const nodes = [];
  const quick = quickOptions(msSlot).filter(
    (o) => !q || (o.title + " " + o.desc).toLowerCase().includes(q),
  );
  if (quick.length) {
    const sec = el("div", undefined, "ms-section");
    sec.append(el("div", "快捷选项", "ms-section-title"));
    for (const o of quick) {
      const selected = o.ref === null ? current === null : o.ref === MOCK_REF ? sameRef(current, MOCK_REF) : false;
      const b = btn("", "ms-option" + (selected ? " on" : ""));
      b.disabled = !!o.disabled;
      const txt = el("span", undefined, "ms-option-text");
      txt.append(el("strong", o.title), el("small", o.desc));
      b.append(txt, el("span", selected ? "✓" : "", "ms-check"));
      b.onclick = () => applySlot(o.ref);
      sec.append(b);
    }
    nodes.push(sec);
  }
  const catalog = settingsData?.model_catalog || [];
  for (const p of catalog) {
    const head = (p.profile + " " + (p.vendor || "") + " " + (p.note || "")).toLowerCase();
    const models = (p.models || []).filter((m) => !q || head.includes(q) || m.toLowerCase().includes(q));
    if (!models.length) continue;
    const sec = el("div", undefined, "ms-section");
    const title = el("div", undefined, "ms-group-head");
    title.append(
      el("span", String(p.vendor || p.profile).slice(0, 2).toUpperCase(), "vendor-icon"),
      el("strong", p.profile, "ellipsis"),
    );
    if (p.vendor && p.vendor !== p.profile) title.append(el("small", p.vendor));
    if (p.is_active) title.append(el("span", "当前激活", "badge ok"));
    title.append(el("span", models.length + " 个模型", "ms-count"));
    const grid = el("div", undefined, "ms-models");
    for (const model of models) {
      const ref = { profile: p.profile, model };
      const inFallback =
        msSlot === "fallback" && draftSettings.fallback_models.some((r) => sameRef(r, ref));
      const selected = sameRef(current, ref) || inFallback;
      const b = btn("", "ms-model" + (selected ? " on" : ""));
      b.title = p.profile + " · " + model;
      b.disabled = inFallback;
      b.append(el("span", model, "ellipsis"), el("span", inFallback ? "已添加" : selected ? "✓" : "", "ms-check"));
      b.onclick = () => applySlot(ref);
      grid.append(b);
    }
    sec.append(title, grid);
    nodes.push(sec);
  }
  if (!catalog.length) {
    const empty = el("div", undefined, "ms-empty");
    empty.append(el("p", "尚未配置任何供应商，请先添加供应商并获取模型列表。"));
    const go = btn("前往供应商管理", "btn primary sm", "plug");
    go.onclick = () => {
      $("model-selector").close();
      showView("providers");
    };
    empty.append(go);
    nodes.push(empty);
  } else if (!nodes.length) nodes.push(el("p", "没有匹配的模型", "ms-empty"));
  list.replaceChildren(...nodes);
}
$("ms-query").oninput = renderModelSelector;
$("ms-close").onclick = () => $("model-selector").close();
$("model-selector").onclick = (event) => {
  if (event.target === $("model-selector")) $("model-selector").close();
};
document.querySelectorAll(".pick-model").forEach((b) => {
  b.onclick = () => openModelSelector(b.dataset.slot);
});

/* ------------------------------------------------------------------ provider editor */
function edit(profile, existing = false) {
  editId++;
  form.reset();
  mapped = new Set(profile.models || []);
  discovered = [];
  fields.api_key.type = "password";
  $("show-key").setAttribute("aria-pressed", "false");
  $("show-key").setAttribute("aria-label", "显示密钥");
  $("show-key").textContent = "显示";
  $("form-title").textContent = existing ? "编辑供应商" : "添加新供应商";
  $("form-error").textContent = "";
  setInlineStatus("ping-status", "");
  setInlineStatus("models-status", "");
  for (const key of [
    "name",
    "vendor",
    "model",
    "base_url",
    "api_style",
    "auth_header",
    "auth_prefix",
    "api_key_env",
    "homepage",
    "note",
  ]) {
    fields[key].value = profile[key] ?? "";
  }
  fields.max_tokens.value = profile.max_tokens && profile.max_tokens !== 8192 ? profile.max_tokens : "";
  if (!existing) fields.name.value = "";
  fields.name.readOnly = existing;
  fields.api_key.placeholder =
    existing && profile.has_key ? "留空保留现有凭据" : "输入密钥或使用环境变量";
  fields.full_url.checked = !!profile.full_url;
  fields.enabled_for_eval.checked = profile.enabled_for_eval !== false;
  fields.prefix_mode.value =
    profile.auth_prefix == null ? "auto" : profile.auth_prefix === "" ? "none" : "custom";
  fields.prefix_mode.onchange();
  form.querySelector("details").open = !!fields.max_tokens.value;
  updateHint();
  renderModels();
  $("editor").showModal();
  (existing ? fields.note : fields.name).focus();
}
fields.prefix_mode.onchange = () => {
  $("custom-prefix").hidden = fields.prefix_mode.value !== "custom";
};
function updateHint() {
  const style = fields.api_style.selectedOptions[0]?.textContent || "";
  $("protocol-hint").textContent =
    style +
    " · " +
    (fields.api_style.value === "mock"
      ? "离线运行"
      : fields.full_url.checked
        ? "生成请求使用完整地址"
        : "按协议自动补全请求路径");
}
fields.full_url.onchange = fields.api_style.onchange = updateHint;
$("show-key").onclick = () => {
  const show = fields.api_key.type === "password";
  fields.api_key.type = show ? "text" : "password";
  $("show-key").setAttribute("aria-pressed", String(show));
  $("show-key").setAttribute("aria-label", show ? "隐藏密钥" : "显示密钥");
  $("show-key").textContent = show ? "隐藏" : "显示";
};
function setInlineStatus(id, text, kind = "") {
  const box = $(id);
  box.textContent = text;
  box.className = "inline-status" + (kind ? " " + kind : "");
  box.hidden = !text;
}
function renderModels() {
  const list = $("model-list"),
    picker = $("model-picker"),
    query = $("model-query").value.trim().toLowerCase();
  list.replaceChildren();
  const names = [...new Set([fields.model.value, ...mapped, ...discovered])].filter(Boolean);
  const filtered = names.filter((name) => name.toLowerCase().includes(query));
  picker.replaceChildren();
  picker.append(
    new Option(
      filtered.length
        ? "下拉选择模型（共 " + filtered.length + " 个可选）"
        : discovered.length
          ? "无匹配模型，请清空搜索词"
          : "点击「获取模型列表」拉取可选模型",
      "",
    ),
  );
  for (const name of filtered) {
    const opt = new Option(name === fields.model.value ? name + "（当前默认）" : name, name);
    if (name === fields.model.value) opt.selected = true;
    picker.append(opt);
    const row = el("div", undefined, "model-row");
    row.append(el("span", name, "ellipsis"));
    if (name === fields.model.value) row.append(el("small", "默认模型", "tag accent"));
    else {
      row.append(
        action("设为默认", () => {
          if (fields.model.value) mapped.add(fields.model.value);
          fields.model.value = name;
          mapped.add(name);
          renderModels();
        }, "btn xs"),
      );
      row.append(
        action(mapped.has(name) ? "移除" : "添加", () => {
          if (mapped.has(name)) mapped.delete(name);
          else mapped.add(name);
          renderModels();
        }, "btn xs"),
      );
    }
    list.append(row);
  }
}
$("model-picker").onchange = () => {
  const chosen = $("model-picker").value;
  if (!chosen) return;
  if (fields.model.value) mapped.add(fields.model.value);
  fields.model.value = chosen;
  mapped.add(chosen);
  renderModels();
};
$("model-query").oninput = fields.model.oninput = renderModels;
$("add-model").onclick = () => {
  const query = $("model-query"),
    id = query.value.trim();
  if (!id) {
    query.focus();
    return;
  }
  mapped.add(id);
  if (!fields.model.value) fields.model.value = id;
  query.value = "";
  renderModels();
};
fields.model.oninvalid = () => {
  form.querySelector("details").open = true;
};
function draft() {
  const data = Object.fromEntries(new FormData(form));
  data.models = [...mapped];
  data.vendor ||= "custom";
  if (!data.model) delete data.model;
  data.full_url = fields.full_url.checked;
  data.enabled_for_eval = fields.enabled_for_eval.checked;
  data.auth_prefix =
    data.prefix_mode === "auto" ? null : data.prefix_mode === "none" ? "" : fields.auth_prefix.value;
  delete data.prefix_mode;
  const maxTokens = parseInt(String(data.max_tokens ?? "").trim(), 10);
  if (Number.isFinite(maxTokens) && maxTokens > 0) data.max_tokens = maxTokens;
  else delete data.max_tokens;
  for (const key of ["api_key_env", "auth_header"]) data[key] ||= null;
  return data;
}
async function probe(button, list) {
  const current = editId;
  const originalLabel = button.textContent;
  const statusId = list ? "models-status" : "ping-status";
  button.disabled = true;
  button.textContent = list ? "获取中..." : "测速中...";
  $("form-error").textContent = "";
  setInlineStatus(statusId, list ? "正在拉取模型列表..." : "正在测试连接...", "");
  try {
    const result = await api("/api/providers/" + (list ? "models" : "ping"), "POST", draft());
    if (current !== editId) return;
    if (list) {
      discovered = result.models || [];
      renderModels();
      const msg = discovered.length
        ? "已获取 " + discovered.length + " 个模型，可在下方下拉框选择"
        : "接口返回 0 个模型，可手动输入模型 ID";
      setInlineStatus("models-status", msg, discovered.length ? "ok" : "bad");
      $("model-picker").scrollIntoView({ block: "nearest", behavior: "smooth" });
    } else {
      if (Array.isArray(result.models) && result.models.length) {
        discovered = result.models;
        renderModels();
        setInlineStatus(
          "models-status",
          "已自动发现 " + discovered.length + " 个模型，可在下方下拉框选择",
          "ok",
        );
      }
      const msg = result.ok
        ? "✓ " + Number(result.latency_ms).toFixed(1) + " ms · " + (result.message || "连通正常")
        : "✗ " + (result.message || "测速失败");
      setInlineStatus("ping-status", msg, result.ok ? "ok" : "bad");
    }
  } catch (e) {
    if (current === editId) setInlineStatus(statusId, "✗ " + e.message, "bad");
  } finally {
    button.textContent = originalLabel;
    button.disabled = false;
  }
}
$("fetch-models").onclick = (e) => probe(e.currentTarget, true);
$("test-draft").onclick = (e) => probe(e.currentTarget, false);
form.onsubmit = async (event) => {
  event.preventDefault();
  const data = draft();
  const button = event.submitter || form.querySelector("[type=submit]");
  button.disabled = true;
  try {
    await api("/api/providers", "POST", data);
    latency.delete(data.name);
    $("editor").close();
    await refresh();
  } catch (e) {
    $("form-error").textContent = e.message;
  } finally {
    button.disabled = false;
  }
};
$("close").onclick = $("cancel").onclick = () => $("editor").close();
$("add").onclick = () =>
  edit({ api_style: "openai_compatible", model: "gpt-4.1-mini", enabled_for_eval: true });
$("editor").addEventListener("close", () => {
  fields.api_key.value = "";
  editId++;
});

/* ------------------------------------------------------------------ providers view */
async function refresh() {
  providers = await api("/api/providers");
  const cards = $("cards"),
    choices = $("choices");
  cards.replaceChildren();
  choices.replaceChildren();
  providers.profiles.forEach((p) => {
    const active = p.name === providers.active_profile;
    const path = "/api/providers/" + encodeURIComponent(p.name);
    const card = el("article", undefined, "card" + (active ? " active" : ""));
    const top = el("div", undefined, "card-top");
    const name = el("div", undefined, "card-name");
    name.append(el("span", String(p.vendor || "?").slice(0, 2).toUpperCase(), "vendor-icon"), el("h4", p.name, "ellipsis"));
    top.append(name);
    if (active) top.append(el("span", "当前激活", "badge ok"));
    card.append(top, el("p", p.vendor + " / " + p.model, "card-model mono ellipsis"));
    card.append(el("p", p.note || p.api_style, "card-note ellipsis"));
    const ping = latency.get(p.name);
    if (ping)
      card.append(
        el(
          "p",
          ping.ok ? "✓ " + Number(ping.latency_ms).toFixed(1) + " ms" : "✗ " + ping.message,
          ping.ok ? "badge ok" : "badge bad",
        ),
      );
    const buttons = el("div", undefined, "row card-actions");
    if (!active)
      buttons.append(
        action("启用", async () => {
          await api(path + "/activate", "POST");
          await refresh();
        }, "btn primary sm"),
      );
    buttons.append(
      action("测速", async () => {
        latency.set(p.name, await api(path + "/test", "POST"));
        await refresh();
      }, "btn sm"),
      action("编辑", () => edit(p, true), "btn sm"),
      action("删除", async () => {
        if (confirm("删除供应商「" + p.name + "」？")) {
          await api(path, "DELETE");
          latency.delete(p.name);
          await refresh();
        }
      }, "btn sm danger"),
    );
    card.append(buttons);
    cards.append(card);
    if (p.enabled_for_eval) {
      const group = el("details", undefined, "choice-group");
      group.open = true;
      group.append(el("summary", p.name));
      for (const model of new Set([p.model, ...(p.models || [])]))
        group.append(check("selections", JSON.stringify({ profile: p.name, model }), model, true));
      choices.append(group);
    }
  });
  if (!cards.children.length)
    cards.append(el("p", "尚未保存供应商。选择下方预设或添加自定义连接。", "empty"));
  if (!choices.children.length)
    choices.append(el("p", "请先添加供应商并开启「参与兼容性评测」。", "muted"));
  $("presets").replaceChildren();
  $("vendors").replaceChildren();
  providers.presets.forEach((p) => {
    const b = btn("", "preset");
    b.onclick = () => edit(p);
    const label = el("span", undefined, "preset-label");
    label.append(el("strong", p.vendor), el("small", p.model, "ellipsis"));
    b.append(el("span", String(p.vendor).slice(0, 2).toUpperCase(), "vendor-icon"), label);
    $("presets").append(b);
    $("vendors").append(new Option(p.vendor));
  });
  await loadStatus();
  await loadSettings();
}

/* ------------------------------------------------------------------ evaluation */
$("eval-form").onsubmit = (e) => {
  e.preventDefault();
  const button = e.submitter || e.target.querySelector("[type=submit]");
  busy(button, async () => {
    const data = new FormData(e.target);
    const selected = {
      selections: data.getAll("selections").map((s) => JSON.parse(s)),
      case_ids: data.getAll("case_ids"),
    };
    if (!selected.selections.length || !selected.case_ids.length)
      throw Error("请选择至少一个模型和一个案例");
    const wait = el("div", undefined, "wait-card");
    const timer = el("span", "0.0 s", "mono mon-timer");
    const txt = el("div");
    txt.append(
      el("strong", "正在评测 " + selected.selections.length + " 个模型 × " + selected.case_ids.length + " 个案例"),
      el("span", "每个模型会依次运行完整的五角色工作流，真实模型可能需要数分钟。", "muted"),
    );
    wait.append(el("span", undefined, "mon-dot"), txt, timer);
    $("ranking").replaceChildren(wait);
    const t0 = performance.now();
    const ticker = setInterval(() => {
      timer.textContent = ((performance.now() - t0) / 1000).toFixed(1) + " s";
    }, 100);
    try {
      const r = await api("/api/eval-saved", "POST", selected);
      const rows = r.models.sort(
        (a, b) => b.passed_cases - a.passed_cases || a.total_latency_ms - b.total_latency_ms,
      );
      $("ranking").replaceChildren(
        sectionTitle("评测结果 · v" + r.app_version, el("span", "通过所选案例的独立厂商数：" + r.passed_vendors, "pill")),
        table(
          ["#", "配置 / 厂商", "模型", "通过案例", "通过率", "总耗时", "模型请求"],
          rows.map((m, i) => {
            const rate = m.total_cases ? Math.round((100 * m.passed_cases) / m.total_cases) : 0;
            return [
              i + 1,
              [m.profile_name, m.vendor].filter(Boolean).join(" / "),
              m.model,
              m.passed_cases + "/" + m.total_cases,
              el("span", rate + "%", "badge " + (rate === 100 ? "ok" : rate ? "warn" : "bad")),
              fmtMs(m.total_latency_ms),
              m.model_requests,
            ];
          }),
        ),
      );
    } catch (err) {
      $("ranking").replaceChildren();
      throw err;
    } finally {
      clearInterval(ticker);
    }
  });
};

/* ------------------------------------------------------------------ boot */
async function init() {
  if (narrow()) setCollapsed(true);
  syncComposer();
  renderRuns();
  const tasks = [refresh(), loadRuns()];
  try {
    presets = await api("/api/presets");
  } catch (e) {
    notice(e.message, "bad");
  }
  const select = wishFields.style_preset;
  presets.styles.forEach((s) => select.add(new Option(styleLabel(s), s)));
  if (presets.styles.includes("modular_netlabel")) select.value = "modular_netlabel";
  presets.cases.forEach((c, i) => $("cases").append(check("case_ids", c.case_id, c.title, i === 0)));
  if (!presets.cases.length)
    $("cases").append(el("p", "当前目录没有案例，请从含 cases 的仓库目录启动控制台。", "muted"));
  await Promise.all(tasks);
}
init().catch((e) => notice(e.message, "bad"));
