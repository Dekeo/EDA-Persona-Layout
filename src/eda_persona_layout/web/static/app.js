"use strict";
/* EDA Persona Studio v0.23 — local console.
 * CSP: default-src 'self'. Every piece of user / model text is written with
 * textContent or text nodes. */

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
    "STM32F030F4P6 固件样板",
    "设计 STM32F030F4P6 最小系统，TSSOP-20，I2C1 接 J3，TEST_OUT 接 PA5，连接 TP1 测试点。",
  ],
  [
    "STM32F103 最小系统",
    "设计一块 STM32F103C8T6 最小系统板：Type-C 供电，AMS1117-3.3 稳压，8MHz 晶振，SWD 下载接口，复位按键和电源指示灯。",
  ],
  [
    "24V 转 5V Buck 电源控制板",
    "设计一块 24V 输入转 5V/2A 的 Buck 降压电源控制板，带输入防反接、保险丝、输出滤波电容、电源指示灯和接线端子。",
  ],
  [
    "单极点 RC 低通",
    "设计单极点 RC 低通，J1 接 IN 与 GND，R1 为 10k 串接 IN 和 OUT，C1 为 100nF 接 OUT 与 GND，输出空载。",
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
  if (method === "POST" || method === "PATCH" || method === "PUT") {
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
  if (!response.ok) {
    throw Object.assign(Error(result.error || "请求失败"), { code: result.code, status: response.status });
  }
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
  b.addEventListener("click", () => busy(b, handler));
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
$("toggle-sidebar").addEventListener("click", () => setCollapsed(true));
$("expand-sidebar").addEventListener("click", () => setCollapsed(false));
$("scrim").addEventListener("click", () => setCollapsed(true));
window.matchMedia("(max-width: 899px)").addEventListener("change", (event) => {
  if (event.matches) setCollapsed(true);
});
window.addEventListener("resize", () => {
  $("scrim").hidden = $("app").classList.contains("collapsed") || !narrow();
});

let view = "wish";
let wishMode = "welcome"; // welcome | chat
function showView(name) {
  openingSession = null;
  view = name;
  for (const id of ["wish", "persona", "providers", "eval", "settings"]) $(id).hidden = id !== name;
  document.querySelectorAll(".side-nav [data-view]").forEach((b) => {
    if (b.dataset.view === name) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  notice();
  closeMenus();
  syncChrome();
  $("scroll").scrollTop = 0;
  if (name === "settings") {
    markSettingsNav("set-group-models");
    void loadExtensions();
    if (!settingsData) loadSettings();
    else renderSettings();
  }
  if (name === "persona") loadPersona();
  if (name !== "wish") renderRuns();
  if (narrow()) setCollapsed(true);
}
function setWishMode(mode) {
  wishMode = mode;
  $("welcome").hidden = mode !== "welcome";
  $("wish-result").hidden = mode !== "chat";
  $("canvas").classList.toggle("chatting", mode === "chat");
  syncChrome();
}
document.querySelectorAll("[data-view]").forEach((b) => {
  b.addEventListener("click", () => showView(b.dataset.view));
});
$("side-provider").addEventListener("click", () => showView("providers"));

function newDesign(clear = true) {
  paneStatus("");
  clearPlan();
  detachPaneViews();
  switchChatDraft(null);
  session = null;
  if (clear) {
    wishFields.wish_text.value = "";
    syncComposer();
  }
  $("wish-result").replaceChildren();
  showView("wish");
  setWishMode("welcome");
  renderRuns();
  wishFields.wish_text.focus({ preventScroll: true });
}
for (const button of [$("new-design"), $("ws-new"), $("topbar-new")]) button.addEventListener("click", () => newDesign(true));
$("close-wish-result").addEventListener("click", () => {
  if (paneShown()) setPaneOpen(false);
  else newDesign(false);
});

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
  const intl = status?.active_lceda_edition === "international";
  const mode = status?.lceda_run_mode;
  const offline = mode === "OFFLINE";
  const label = { HALF_OFFLINE: "半离线", ONLINE: "在线", OFFLINE: "全离线" }[mode];
  const client = intl ? "EasyEDA Pro 国际版" : "嘉立创EDA 大陆版";
  const modeText = status?.lceda_offline_only ? "仅离线生成" : label || "模式未知";
  const text = ready ? client + " · " + modeText : "离线模式 · 未检测到客户端";
  $("side-eda").textContent = text;
  $("side-eda-btn").title = text + "\n当前客户端版本选择：" + editionChoiceLabel(status?.lceda_edition) + "\n点击切换版本";
  $("side-eda-btn").classList.toggle("offline", offline);
  $("switch-half-offline").hidden = !offline;
  $("side-eda-dot").className = $("eda-float-dot").className = "dot " + (offline ? "warn" : label ? "ok" : "idle");
  $("eda-float-text").textContent = text + (status?.version ? " · v" + status.version : "");
  syncSaveRoot();
  rebuildModelChoice();
}

$("switch-half-offline").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await api("/api/eda/switch-mode", "POST", { target: "half_offline" });
    toast("客户端已切换至半离线模式", "ok");
  } catch (error) {
    toast(error.message, "warn");
  } finally {
    await loadStatus();
    button.disabled = false;
  }
});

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
  const mirror = $("chat-model-choice");
  mirror.replaceChildren(...[...sel.children].map((n) => n.cloneNode(true)));
  if (session) syncChoiceFromSession(session);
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
  $("chat-model-choice").value = $("model-choice").value;
  $("chat-model-hint").textContent = choiceModelLabel(c);
  $("chat-model-hint").title = choiceVendorLabel(c) + " · " + choiceModelLabel(c);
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
$("chat-model-choice").onchange = () => {
  $("model-choice").value = $("chat-model-choice").value;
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
$("save-root-chip").addEventListener("click", async () => {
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
});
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
    b.addEventListener("click", () => {
      hideToast();
      handler();
    });
    t.append(b);
  }
  const close = btn("", "toast-close");
  close.setAttribute("aria-label", "关闭提示");
  close.append(icon("x"));
  close.addEventListener("click", hideToast);
  t.append(close);
  t.hidden = false;
  toastTimer = setTimeout(hideToast, actions.length ? 10000 : kind ? 4500 : 15000);
}

/* ------------------------------------------------------------------ composer */
function syncComposer() {
  const ta = wishFields.wish_text;
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight, 200) + "px";
  $("send").classList.toggle("ready", !!ta.value.trim());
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
$("template-btn").addEventListener("click", (e) => {
  e.stopPropagation();
  const open = $("template-menu").hidden;
  $("template-menu").hidden = !open;
  $("template-btn").setAttribute("aria-expanded", String(open));
});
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
  item.addEventListener("click", () => {
    closeTemplateMenu();
    fillTemplate(text);
  });
  $("template-menu").append(item);
});

/* ------------------------------------------------------------------ live monitor */
const STAGE_SHORT = ["Style", "Architect", "Schematic", "Placement", "Critic"];
function monitorClass(m) {
  return (
    "monitor " +
    m.state +
    (m.compact ? " compact" : "") +
    (m.ask ? " ask" : "") +
    (m.open ? " term-open" : "")
  );
}
function createMonitor(opts = {}) {
  const m = { base: 0, baseAt: performance.now(), state: "running", open: false, userToggled: false };
  m.compact = !!opts.compact;
  m.ask = !!opts.ask;
  m.thinkingCount = 0;
  m.root = el("section", undefined, "monitor running");
  m.root.setAttribute("aria-label", "模型实时执行监控");

  const head = el("div", undefined, "mon-head");
  const title = el("div", undefined, "mon-title");
  m.dot = el("span", undefined, "mon-dot");
  m.msg = el("span", m.ask ? "正在思考…" : "正在启动五角色硬件协同工作流…", "mon-msg");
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
    text.append(el("span", m.compact ? STAGE_SHORT[i] : i + 1 + ". " + name, "step-name"), time, model);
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
    ["output", m.ask ? "回答输出" : "电路 JSON"],
    ["events", "执行事件流"],
  ]) {
    const t = btn("", "term-tab");
    t.setAttribute("role", "tab");
    m.counts[key] = el("span", key === "events" ? "0" : "0 字", "term-count");
    t.append(document.createTextNode(label), m.counts[key]);
    t.addEventListener("click", () => {
      m.userTab = true;
      selectTab(m, key);
      setOpen(m, true, true);
    });
    m.tabs[key] = t;
    tabs.append(t);
  }
  m.toggle = btn("展开", "term-toggle", "chevron");
  m.toggle.addEventListener("click", () => setOpen(m, !m.open, true));
  if (m.compact) tabs.prepend(m.toggle);
  else tabs.append(el("span", undefined, "spacer"), m.toggle);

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
  m.toggle.lastChild.textContent = m.compact
    ? open
      ? "收起思考过程"
      : "查看思考过程（已思考 " + num(m.thinkingCount) + " 字）"
    : open
      ? "收起"
      : "展开";
  m.toggle.classList.toggle("open", open);
  m.root.className = monitorClass(m);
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
    s.model.textContent = label ? roleLabel(label) : "";
    s.model.title = label || "";
    s.model.className = "step-model" + (isLlmLabel(label) ? " llm" : "");
  });
}
function updateMonitor(m, live, traces, finalState) {
  const state = finalState || "running";
  m.state = state;
  m.root.className = monitorClass(m);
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
  if (m.thinkingCount !== (live.thinking_chars || 0)) {
    m.thinkingCount = live.thinking_chars || 0;
    if (m.compact && !m.open) setOpen(m, false);
  }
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
    if (!m.compact && !m.userToggled && !m.open && (live.active_agent === "Architect" || live.channel !== "idle"))
      setOpen(m, true);
  } else if (!m.userToggled) {
    setOpen(m, false);
  }
}

/* ------------------------------------------------------------------ sessions & chat state */
const runningJobs = new Map(); // temporary wish ID or real session ID → independent request
const chatDrafts = new Map();
let openingSession = null;
let runsSeq = 0;
let session = null; // full payload of the open session (GET /api/runs/<id>)
let sessionId = null;
let runsCache = [];
let runFilter = ""; // "" | "__pinned__" | tag
let chatMode = "revise";
const QUICK_TAGS = ["已验证", "待修改", "给老师看", "外壳待调", "多模型协同"];
const ROLE_NAMES = {
  style_profiler: "Style Profiler",
  architect: "Architect",
  schematic: "Schematic",
  placement: "Placement",
  critic: "Critic",
};

function roleLabel(label) {
  if (!label) return "";
  if (label === "确定性算法") return "确定性";
  return String(label).replace(" / ", " · ");
}
function collabText(roles) {
  return Object.entries(ROLE_NAMES)
    .filter(([role]) => roles && role in roles)
    .map(([role, name]) => name + "(" + roles[role] + ")")
    .join(" → ");
}
function stripCollab(content, roles) {
  const tail = collabText(roles);
  let text = String(content || "");
  if (tail && text.endsWith(tail)) text = text.slice(0, -tail.length);
  return text.trim();
}
const secs = (ms) => ((Number(ms) || 0) / 1000).toFixed(1) + " s";
function tracesFromEvents(events) {
  const starts = {},
    out = [];
  for (const ev of events || []) {
    if (ev.type === "phase_start") starts[ev.agent] = Number(ev.ts_ms) || 0;
    if (ev.type === "phase_done") {
      const status = String(ev.text || "").split(" · ")[0];
      out.push({
        agent: ev.agent,
        status: status in SEVERITY_RANK ? status : "ok",
        duration_ms: ev.agent in starts ? Math.max(0, (Number(ev.ts_ms) || 0) - starts[ev.agent]) : 0,
        summary: String(ev.text || "").split(" · ").slice(1).join(" · "),
      });
    }
  }
  return out;
}
function revisionOf(rev) {
  return (session?.revisions || []).find((r) => r.rev === rev) || null;
}
function revisionTraces(rev) {
  if (session && rev === session.revision && session.traces?.length) return session.traces;
  const msg = (session?.messages || []).find(
    (m) => m.role === "assistant" && m.mode !== "ask" && m.revision === rev,
  );
  return tracesFromEvents(msg?.live_summary?.events);
}
function stagesDone(traces) {
  const ok = new Set();
  for (const t of traces || [])
    if (t.status !== "failed" && STAGE_OF[t.agent] !== undefined) ok.add(STAGE_OF[t.agent]);
  return ok.size;
}

/* ------------------------------------------------------------------ chrome: topbar + pane visibility */
function inChat() {
  return view === "wish" && wishMode === "chat";
}
function syncChrome() {
  const chat = inChat();
  const title =
    view === "persona"
      ? "个人风格与旧图重排"
      : view === "providers"
      ? "供应商管理"
      : view === "eval"
        ? "兼容性评测"
        : view === "settings"
          ? "设置"
          : chat
            ? session?.title || runningJobs.get(sessionId)?.title || "新设计"
            : "";
  $("topbar-title").textContent = title;
  $("topbar-title").title = chat && session ? "双击重命名" : "";
  $("topbar-rev").hidden = !(chat && session);
  if (chat && session) $("topbar-rev").textContent = "v" + session.revision;
  $("topbar-tags").replaceChildren(
    ...(chat && session ? (session.tags || []).map((t) => el("span", t, "mini-tag")) : []),
  );
  $("topbar-new").hidden = !chat;
  $("close-wish-result").hidden = !chat;
  $("pane-toggle").hidden = !(chat && session);
  $("chat-form").hidden = !(chat && sessionId && session);
  if (!chat || planPreview?.sid !== sessionId) clearPlan();
  syncChatComposer();
  syncPane();
}
function updateTopbar() {
  syncChrome();
}

/* ------------------------------------------------------------------ preview pane */
const narrowPane = () => window.matchMedia("(max-width: 1023px)").matches;
let panePref = localStorage.getItem("eda.pane") !== "0";
let paneOpen = narrowPane() ? false : panePref;
let paneRev = null;
let paneTab = "sch";
function paneShown() {
  return inChat() && !!session && paneOpen;
}
function setPaneOpen(open) {
  paneOpen = open;
  if (!open) resetDiffState();
  if (!narrowPane()) {
    panePref = open;
    try {
      localStorage.setItem("eda.pane", open ? "1" : "0");
    } catch {
      /* storage may be unavailable */
    }
  }
  syncPane();
}
function syncPane(resizing = false) {
  const shown = paneShown();
  $("preview-pane").hidden = !shown;
  $("pane-resizer").hidden = !shown || narrowPane();
  $("canvas").classList.toggle("with-pane", shown);
  $("pane-toggle-label").textContent = shown ? "隐藏预览" : "预览";
  $("pane-toggle").setAttribute("aria-pressed", String(shown));
  const width = Number(localStorage.getItem("eda.paneWidth")) || 0;
  $("preview-pane").style.width = shown && width && !narrowPane() ? width + "px" : "";
  // Preserve an unsent quote or a running delivery check while the viewport changes.
  if (shown && !(resizing && paneTab === "delivery" && $("pane-body").querySelector(".delivery-view"))) renderPane();
}
$("pane-toggle").addEventListener("click", () => setPaneOpen(!paneShown()));
$("pane-close").addEventListener("click", () => setPaneOpen(false));
$("pane-rev").onchange = () => {
  selectRevision(Number($("pane-rev").value));
};
/* Keep keyboard navigation in document order, including when tabs wrap. */
const paneTabButtons = Array.from(document.querySelectorAll(".pane-tabs [data-pane]"));
const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
function syncPaneTabEdges() {
  const bar = $("pane-tabs");
  const max = bar.scrollWidth - bar.clientWidth;
  bar.classList.toggle("fade-start", max > 1 && bar.scrollLeft > 1);
  bar.classList.toggle("fade-end", max > 1 && bar.scrollLeft < max - 1);
}
function revealPaneTab(b, smooth = true) {
  const bar = $("pane-tabs");
  if (bar.scrollWidth <= bar.clientWidth) return syncPaneTabEdges();
  const pad = 28;
  const left = b.getBoundingClientRect().left - bar.getBoundingClientRect().left + bar.scrollLeft;
  const right = left + b.offsetWidth;
  let to = bar.scrollLeft;
  if (left - pad < to) to = Math.max(0, left - pad);
  else if (right + pad > to + bar.clientWidth) to = right + pad - bar.clientWidth;
  if (Math.abs(to - bar.scrollLeft) > 1) {
    const animate = smooth && !reducedMotion();
    bar.scrollTo({ left: to, behavior: animate ? "smooth" : "instant" });
    // A smooth scroll can be cancelled by a concurrent layout change; settle it explicitly.
    clearTimeout(revealPaneTab.timer);
    revealPaneTab.timer = setTimeout(() => {
      if (Math.abs(bar.scrollLeft - to) > 1) bar.scrollTo({ left: to, behavior: "instant" });
      syncPaneTabEdges();
    }, animate ? 420 : 0);
  }
  syncPaneTabEdges();
}
function choosePaneTab(name) {
  paneTab = name;
  renderPane();
}
paneTabButtons.forEach((b, i) => {
  b.setAttribute("aria-controls", "pane-body");
  b.addEventListener("click", () => choosePaneTab(b.dataset.pane));
  b.addEventListener("keydown", (e) => {
    const n = paneTabButtons.length;
    const next = { ArrowRight: i + 1, ArrowLeft: i - 1 + n, Home: 0, End: n - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    const target = paneTabButtons[next % n];
    choosePaneTab(target.dataset.pane);
    target.focus({ preventScroll: true });
  });
});
$("pane-tabs").addEventListener("scroll", syncPaneTabEdges, { passive: true });
$("pane-tabs").addEventListener("scrollend", syncPaneTabEdges, { passive: true });
// Vertical wheel over the tab strip scrolls it sideways (mouse users without a horizontal wheel).
$("pane-tabs").addEventListener(
  "wheel",
  (e) => {
    const bar = $("pane-tabs");
    if (bar.scrollWidth <= bar.clientWidth || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
    e.preventDefault();
    bar.scrollLeft += e.deltaY;
  },
  { passive: false },
);
window.addEventListener("resize", syncPaneTabEdges, { passive: true });
function paneStatus(text, kind = "") {
  const p = $("pane-status");
  p.textContent = text;
  p.className = "action-status" + (kind ? " " + kind : "");
  p.hidden = !text;
}
$("pane-open").addEventListener("click", async () => {
  const rev = revisionOf(paneRev);
  if (!rev?.project_dir) return;
  const b = $("pane-open");
  b.disabled = true;
  paneStatus("正在调用本机嘉立创EDA…");
  try {
    await api("/api/open-project", "POST", { project_dir: rev.project_dir });
    paneStatus("已在嘉立创EDA中打开 v" + rev.rev, "ok");
  } catch (e) {
    paneStatus(e.message, "bad");
  } finally {
    b.disabled = false;
  }
});
async function copyText(text, label) {
  try {
    await navigator.clipboard.writeText(text);
    paneStatus("已复制" + (label ? label : "") + "：" + text, "ok");
  } catch {
    paneStatus(text);
  }
}
$("pane-copy").addEventListener("click", () => {
  const rev = revisionOf(paneRev);
  if (rev?.project_dir) copyText(rev.project_dir, "工程路径");
});

function deliveryWarning(rev) {
  const delivery = rev?.delivery;
  if (delivery?.mode !== "offline") return "";
  return "当前为离线降级工程（无立创原生符号与铺铜）：" + (delivery.fallback_reason || "未记录降级原因");
}

const PANE_DISCLAIMER = "自动生成、仿真与报价仅供参考，打样上电前请人工复核";
function renderPane() {
  syncDiffSession();
  const revs = session?.revisions || [];
  if (!revs.some((r) => r.rev === paneRev)) paneRev = revs.at(-1)?.rev ?? null;
  const sel = $("pane-rev");
  sel.replaceChildren(
    ...revs
      .slice()
      .reverse()
      .map(
        (r) =>
          new Option(
            revLabel(r),
            String(r.rev),
          ),
      ),
  );
  sel.value = String(paneRev);
  sel.disabled = revs.length < 2;
  syncCompareButton();
  const rev = revisionOf(paneRev);
  const warning = deliveryWarning(rev);
  $("pane-warning").textContent = warning;
  $("pane-warning").hidden = !warning;
  const bare = rev?.delivery?.include_enclosure === false;
  const structure = document.querySelector('[data-pane="enclosure"]');
  structure.classList.toggle("bare", bare);
  structure.title = bare ? "当前为裸板 Demo 模式（未启用外壳装配约束）" : "查看板壳装配约束";
  $("pane-open").disabled = $("pane-copy").disabled = !rev?.project_dir;
  const dl = $("pane-download");
  renderReviewHeader(rev);
  if (rev?.project_dir) {
    const official = rev.rev === session.accepted_revision;
    dl.replaceChildren(icon("download"), official ? "下载正式交付 .eprj3" : "下载候选评审副本");
    dl.href =
      "/api/download-project?id=" + encodeURIComponent(session.id) + "&rev=" + encodeURIComponent(rev.rev) +
      (official ? "&official=1" : "&allow_candidate=1");
    dl.classList.remove("disabled");
    dl.removeAttribute("aria-disabled");
  } else {
    dl.removeAttribute("href");
    dl.classList.add("disabled");
    dl.setAttribute("aria-disabled", "true");
  }
  paneTabButtons.forEach((b) => {
    const on = b.dataset.pane === paneTab;
    b.classList.toggle("on", on);
    b.setAttribute("aria-selected", String(on));
    b.tabIndex = on ? 0 : -1;
    if (on) {
      $("pane-body").setAttribute("aria-labelledby", b.id);
      revealPaneTab(b);
    }
  });
  const nodes = paneContent(rev);
  const body = $("pane-body");
  // The diff view is a persistent subtree: keep it (and its scroll position) across re-renders.
  if (body.childNodes.length !== nodes.length || nodes.some((n, i) => body.childNodes[i] !== n)) {
    body.replaceChildren(...nodes);
    body.scrollTop = 0;
  }
  if (paneTab !== "diff") $("preview-pane").classList.remove("diff-wide");
  let foot =
    paneTab === "diff" && diffState.base != null
      ? "对照 v" + diffState.base + " → v" + diffState.target + " · " + baselineLabel()
      : rev
        ? "v" + rev.rev + " 保存于 " + (rev.output_dir || "—") + " · 点击预览图可全屏缩放查看"
        : "";
  if (rev && paneTab === "firmware")
    foot = "v" + rev.rev + " · 仅在本地生成和编译，不烧录、不占用串口";
  if (rev && paneTab === "simulation")
    foot = "v" + rev.rev + " · 仅验证所选 RC 子电路，不能推断整板稳定性或 EMC。";
  if (rev && paneTab === "delivery")
    foot = "v" + rev.rev + " · 报价仅用于估算，流程止于导出，不自动下单。";
  const footText = el("span", foot, "pane-foot-text");
  footText.title = rev?.output_dir || foot;
  $("pane-foot").replaceChildren(footText, el("span", PANE_DISCLAIMER, "pane-disclaimer"));
}
const PANE_IMAGES = {
  sch: ["sch_preview", "原理图"],
  pcb: ["pcb_preview", "PCB 布局"],
  enclosure: ["enclosure_preview", "结构约束预览"],
};
function paneContent(rev) {
  if (!rev) return [el("p", "该会话暂无可预览的工程版本。", "pane-empty")];
  if (paneTab === "diff") return [diffContent()];
  if (paneTab === "firmware") return [firmwareContent(rev)];
  if (paneTab === "simulation") return [simulationContent(rev)];
  if (paneTab === "delivery") return [deliveryContent(rev)];
  if (paneTab === "enclosure" && rev.delivery?.include_enclosure === false)
    return [el("p", "当前为裸板 Demo 模式（未启用外壳装配约束）", "pane-note")];
  if (paneTab in PANE_IMAGES) {
    const [key, title] = PANE_IMAGES[paneTab];
    const nodes = [];
    if (paneTab === "enclosure")
      nodes.push(
        el(
          "p",
          "结构约束预览 / 外壳装配预留：板边接口开孔位、M3 安装孔禁布区与限高分区，供后续外壳结构设计对接。",
          "pane-note",
        ),
      );
    const url = rev.previews?.[key];
    if (!url) {
      nodes.push(el("p", "v" + rev.rev + " 没有生成" + title + "（可能在审查阶段中止）。", "pane-empty"));
      return nodes;
    }
    const frame = btn("", "pane-figure");
    frame.setAttribute("aria-label", "全屏查看" + title);
    const img = el("img");
    img.src = url;
    img.alt = title + " · v" + rev.rev;
    frame.append(img, el("span", "点击放大", "pane-zoom-hint"));
    frame.addEventListener("click", () => openLightbox(title + " · v" + rev.rev, url));
    nodes.push(frame);
    return nodes;
  }
  if (paneTab === "metrics") return metricsContent(rev);
  return filesContent(rev);
}
function metricsContent(rev) {
  const nodes = [];
  const metrics = rev.metrics || {};
  const report = rev.critic_report || {};
  const kpis = el("div", undefined, "kpis");
  if (metrics.overall_score != null)
    kpis.append(
      kpi("布局评分", Number(metrics.overall_score).toFixed(1)),
      kpi("飞线总长", Math.round(Number(metrics.total_ratline_length_mm) || 0), "mm"),
      kpi("预计交叉", String(metrics.estimated_ratline_crossings ?? "—")),
    );
  else kpis.append(el("p", "该版本未产生布局指标。", "pane-empty"));
  nodes.push(kpis);
  const sev = report.summary_by_severity || {};
  const badges = el("div", undefined, "sev-row");
  for (const s of ["P0", "P1", "P2", "P3"]) {
    const n = sev[s] ?? 0;
    badges.append(el("span", s + ":" + n, "sev " + s.toLowerCase() + (n ? " hit" : "")));
  }
  nodes.push(sectionTitle("Critic E0–E6 审查", badges));
  const findings = Object.entries(report.findings_by_designator || {}).flatMap(([ref, items]) =>
    items.map((i) => [
      ref,
      el("span", i.severity, "sev " + String(i.severity).toLowerCase() + " hit"),
      i.code,
      i.message,
    ]),
  );
  if (findings.length) nodes.push(table(["器件", "等级", "规则", "说明"], findings));
  else nodes.push(el("p", "未发现器件级问题。", "muted small"));
  const traces = revisionTraces(rev.rev);
  const agg = STAGES.map(() => ({ ms: 0, rank: -1 }));
  for (const t of traces) {
    const i = STAGE_OF[t.agent];
    if (i === undefined) continue;
    agg[i].ms += Number(t.duration_ms) || 0;
    agg[i].rank = Math.max(agg[i].rank, SEVERITY_RANK[t.status] ?? 0);
  }
  const statusText = ["通过", "已修复", "警告", "失败"];
  nodes.push(
    sectionTitle("五角色耗时与分工"),
    table(
      ["角色", "模型", "状态", "耗时"],
      STAGES.map((name, i) => [
        name,
        roleLabel(rev.role_models?.[ROLES[i]]) || "—",
        agg[i].rank >= 0 ? statusText[agg[i].rank] : "未执行",
        agg[i].rank >= 0 ? fmtMs(agg[i].ms) : "—",
      ]),
    ),
  );
  return nodes;
}
function filesContent(rev) {
  const nodes = [];
  const dl = el("dl", undefined, "paths");
  for (const [label, value] of [
    ["工程目录", rev.project_dir],
    ["输出目录", rev.output_dir],
    ["保存根目录", session?.saved_root],
  ]) {
    if (!value) continue;
    const row = el("div", undefined, "path-row");
    const dd = el("dd");
    const copy = btn("", "icon-btn sm");
    copy.setAttribute("aria-label", "复制" + label);
    copy.title = "复制" + label;
    copy.append(icon("copy"));
    copy.addEventListener("click", () => copyText(value, label));
    dd.append(el("span", value, "mono-path"), copy);
    row.append(el("dt", label), dd);
    dl.append(row);
  }
  nodes.push(dl);
  const links = el("div", undefined, "files");
  const order = ["enclosure_spec", "critic_report", "workflow_trace", "style_profile"];
  const entries = Object.entries(rev.previews || {})
    .filter(([name]) => name !== "enclosure_shell" && !name.endsWith("_preview"))
    .sort(([a], [b]) => (order.indexOf(a) + 99) % 99 - (order.indexOf(b) + 99) % 99);
  for (const [name, url] of entries) {
    const a = el("a", undefined, "file-link");
    const label = rev.delivery?.include_enclosure === false ? "裸板 Demo" : "结构接口坐标";
    a.append(icon("file"), document.createTextNode(name === "enclosure_spec" ? "enclosure_spec.json · " + label : name + ".json"));
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener";
    links.append(a);
  }
  if (links.children.length) nodes.push(sectionTitle("产物文件"), links);
  const latest = session && rev.rev === session.revision;
  if (rev.rev === session.accepted_revision && rev.delivery?.mode === "native" && rev.project_dir) {
    const mfg = btn("导出制造文件（BOM / Gerber / 坐标 / STEP）", "btn", "download");
    const downloads = el("div", "", "artifact-links");
    mfg.addEventListener("click", async () => {
      mfg.disabled = true;
      paneStatus("正在导出 BOM、Gerber、贴片坐标和 STEP…");
      try {
        const result = await api("/api/export-mfg", "POST", { run_id: session.id, rev: rev.rev, official: true });
        downloads.replaceChildren();
        for (const [name, url] of Object.entries(result.links || {})) {
          const a = el("a", name);
          a.href = url;
          a.download = name;
          downloads.append(a);
        }
        for (const [name, error] of Object.entries(result.errors || {})) {
          downloads.append(el("p", name + "：" + error, "inline-warn"));
        }
        paneStatus(
          "制造文件已保存至 " + result.directory + (result.step_scope === "board_only" ? "（STEP 仅含板体）" : ""),
          "ok",
        );
      } catch (e) {
        paneStatus(e.message, "bad");
      } finally {
        mfg.disabled = false;
      }
    });
    nodes.push(sectionTitle("制造输出"), mfg, downloads);
  }
  const warnings = latest ? [...(session.warnings || []), session.open_warning].filter(Boolean) : [];
  for (const w of warnings) nodes.push(el("p", String(w), "inline-warn"));
  return nodes;
}

/* ------------------------------------------------------------------ v0.18 revision diff */
// Read-only by design: nothing here writes, accepts or rolls back a revision.
const DIFF_VIEWS = [
  ["pcb", "pcb_preview", "PCB 布局"],
  ["sch", "sch_preview", "原理图"],
  ["enclosure", "enclosure_preview", "结构约束"],
];
const DIFF_REF_ATTRS = ["data-designator", "data-cutout", "data-window", "data-boss"];
const DIFF_REF_SELECTOR = DIFF_REF_ATTRS.map((a) => "[" + a + "]").join(",");
const RECHECK_LABELS = {
  netlist_erc: "网表/ERC",
  schematic_review: "原理图复核",
  pcb_layout_drc: "PCB 布局/DRC",
  enclosure_cutouts: "侧孔开孔",
  gerber_pnp: "Gerber/贴片",
  bom_cost: "BOM/成本",
};
const STRUCTURE_LABELS = { side_cutouts: "侧孔", top_windows: "顶窗", mounting_bosses: "孔柱" };
const STRUCTURE_STATUS = {
  compared: ["已比对", "ok"],
  not_applicable: ["裸板不适用", "muted"],
  mode_changed: ["装配模式变化", "warn"],
  missing_input: ["缺结构清单未核对", "warn"],
};
const FIELD_LABELS = {
  lcsc_part: "料号",
  lcsc_status: "料号状态",
  value: "取值",
  package: "封装",
  role: "角色",
  name: "名称",
  assembly: "装配",
  edge: "板边",
  kind: "类型",
};
const SVG_DROP = new Set([
  "script",
  "foreignobject",
  "iframe",
  "embed",
  "object",
  "audio",
  "video",
  "canvas",
  "set",
  "animate",
  "animatetransform",
  "animatemotion",
  "handler",
  "listener",
]);

let diffSeq = 0;
function freshDiffState(sessionKey = null) {
  return {
    sessionKey,
    base: null,
    target: null,
    key: "",
    data: null,
    error: null,
    loading: false,
    view: "pcb",
    selectedDiffRef: null,
    wide: false,
    svgCache: new Map(),
    figSeq: 0,
    figs: [],
    rows: [],
    refs: new Set(),
    root: null,
    ui: null,
  };
}
let diffState = freshDiffState();
function resetDiffState() {
  diffSeq++;
  $("preview-pane").classList.remove("diff-wide");
  diffState = freshDiffState();
}
function syncDiffSession() {
  const key = session?.id ?? null;
  if (diffState.sessionKey !== key) {
    resetDiffState();
    diffState.sessionKey = key;
  }
}
function sortedRevs() {
  return (session?.revisions || []).slice().sort((a, b) => a.rev - b.rev);
}
function previousRevision(rev) {
  const earlier = sortedRevs().filter((r) => r.rev < rev);
  return (earlier.filter((r) => r.ok).at(-1) || earlier.at(-1))?.rev ?? null;
}
function ensureDiffSelection() {
  const revs = sortedRevs().map((r) => r.rev);
  const has = (v) => revs.includes(v);
  if (has(diffState.base) && has(diffState.target)) return true;
  if (revs.length < 2) return false;
  let target = has(paneRev) ? paneRev : revs.at(-1);
  let base = revisionOf(target)?.plan_check?.base_rev ?? previousRevision(target);
  if (base == null) {
    target = revs.at(-1);
    base = previousRevision(target);
  }
  diffState.base = base;
  diffState.target = target;
  diffState.key = "";
  return base != null;
}
function setDiffPair(base, target) {
  if (diffState.base === base && diffState.target === target) return;
  diffState.base = base;
  diffState.target = target;
  diffState.key = "";
}
function syncCompareButton() {
  const b = $("pane-compare-prev");
  const enough = (session?.revisions || []).length >= 2;
  const prev = enough && paneRev != null ? previousRevision(paneRev) : null;
  b.disabled = prev == null;
  b.title = !enough
    ? "需至少 2 个版本才可对比"
    : prev == null
      ? "v" + paneRev + " 之前没有可对比的版本"
      : "对比 v" + prev + " → v" + paneRev;
}
$("pane-compare-prev").addEventListener("click", () => {
  const base = paneRev == null ? null : previousRevision(paneRev);
  if (base == null) return;
  setDiffPair(base, paneRev);
  paneTab = "diff";
  renderPane();
});
const diffWideAllowed = () => window.innerWidth > 1200 && !narrowPane();
function syncDiffWide() {
  const allowed = diffWideAllowed();
  const on = paneShown() && paneTab === "diff" && diffState.wide && allowed;
  $("preview-pane").classList.toggle("diff-wide", on);
  const b = diffState.ui?.wide;
  if (!b) return;
  b.hidden = !allowed;
  b.textContent = on ? "收窄" : "宽屏对照";
  b.setAttribute("aria-pressed", String(on));
  b.title = on ? "恢复拖拽设定的面板宽度" : "临时拉宽预览面板，便于左右双图对照";
}

/* number / text formatting */
function fmtNum(v, digits = 1) {
  const n = Number(v);
  return v == null || !Number.isFinite(n) ? "—" : n.toFixed(digits);
}
function fmtSigned(v, digits = 1) {
  const n = Number(v);
  if (v == null || !Number.isFinite(n)) return "—";
  const s = n.toFixed(digits);
  if (Number(s) === 0) return (0).toFixed(digits);
  return n > 0 ? "+" + s : s;
}
function fmtValue(v) {
  if (v == null) return "—";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : String(Math.round(v * 1000) / 1000);
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}
function revLabel(r) {
  return "v" + r.rev + " · " + revisionStatus(r)[0];
}
function fillRevSelect(sel, value) {
  sel.replaceChildren(
    ...sortedRevs()
      .reverse()
      .map((r) => new Option(revLabel(r), String(r.rev))),
  );
  if (value != null) sel.value = String(value);
}

/* ---- shell: built once per session, kept across renderPane() calls */
function buildDiffRoot() {
  const root = el("section", undefined, "diff-view");
  root.setAttribute("aria-label", "改版对照与候选审核");
  const head = el("div", undefined, "diff-head");
  const baseSel = el("select", undefined, "pane-rev");
  baseSel.setAttribute("aria-label", "基准版");
  const targetSel = el("select", undefined, "pane-rev");
  targetSel.setAttribute("aria-label", "候选版");
  const baseLab = el("label", undefined, "diff-pick");
  baseLab.append(el("span", "基准版"), baseSel);
  const targetLab = el("label", undefined, "diff-pick");
  targetLab.append(el("span", "候选版"), targetSel);
  const swap = btn("⇄ 调换", "btn xs");
  swap.title = "调换基准版与候选版";
  const wide = btn("宽屏对照", "btn xs ghost");
  const exportLink = el("a", undefined, "btn xs disabled");
  exportLink.append(icon("download"), document.createTextNode("导出 JSON"));
  exportLink.setAttribute("aria-disabled", "true");
  head.append(baseLab, swap, targetLab, el("span", undefined, "spacer"), wide, exportLink);
  const body = el("div", undefined, "diff-main");
  root.append(head, body);

  baseSel.onchange = () => {
    setDiffPair(Number(baseSel.value), diffState.target);
    renderPane();
  };
  targetSel.onchange = () => {
    setDiffPair(diffState.base, Number(targetSel.value));
    paneRev = diffState.target;
    renderPane();
  };
  swap.addEventListener("click", () => {
    setDiffPair(diffState.target, diffState.base);
    paneRev = diffState.target;
    renderPane();
  });
  wide.addEventListener("click", () => {
    diffState.wide = !$("preview-pane").classList.contains("diff-wide");
    syncDiffWide();
  });
  diffState.root = root;
  diffState.ui = { baseSel, targetSel, swap, wide, exportLink, body };
}
function diffContent() {
  if (!diffState.root) buildDiffRoot();
  const ui = diffState.ui;
  const ready = ensureDiffSelection();
  fillRevSelect(ui.baseSel, diffState.base);
  fillRevSelect(ui.targetSel, diffState.target);
  ui.baseSel.disabled = ui.targetSel.disabled = ui.swap.disabled = !ready;
  syncDiffWide();
  if (!ready) {
    diffState.key = "";
    setDiffExport(null);
    ui.body.replaceChildren(
      el("p", "需至少 2 个版本才可对比。继续对话改板生成新版本后，可在这里只读查看两版差异。", "pane-empty"),
    );
    return diffState.root;
  }
  if (diffState.key !== diffState.base + ":" + diffState.target) loadDiff();
  return diffState.root;
}
function setDiffExport(data, base, target) {
  const a = diffState.ui.exportLink;
  if (data?.download_url) {
    a.href = data.download_url;
    a.download = "revision_diff_v" + base + "_to_v" + target + ".json";
    a.title = "下载只读对照报告 JSON";
    a.classList.remove("disabled");
    a.removeAttribute("aria-disabled");
  } else {
    a.removeAttribute("href");
    a.removeAttribute("download");
    a.title = "对照结果就绪后可导出";
    a.classList.add("disabled");
    a.setAttribute("aria-disabled", "true");
  }
}
async function loadDiff() {
  const state = diffState;
  const seq = ++diffSeq;
  const { base, target } = state;
  state.key = base + ":" + target;
  state.loading = true;
  state.error = null;
  state.data = null;
  renderDiffBody();
  let data = null,
    error = null;
  try {
    data = await api(
      "/api/runs/" +
        encodeURIComponent(session.id) +
        "/diff?base=" +
        encodeURIComponent(base) +
        "&target=" +
        encodeURIComponent(target),
    );
    if (!data || typeof data.diff !== "object" || data.diff === null) throw Error("对照接口返回格式异常");
  } catch (e) {
    error = e.message || "对照请求失败";
  }
  // A newer request (or another session) superseded this one: drop the stale response.
  if (seq !== diffSeq || state !== diffState) return;
  state.loading = false;
  state.data = data;
  state.error = error;
  renderDiffBody();
}
function retryDiff() {
  diffState.key = "";
  renderPane();
}

/* ---- body */
function renderDiffBody() {
  const s = diffState,
    ui = s.ui;
  s.rows = [];
  s.refs = new Set();
  s.figs = [];
  s.figSeq++;
  if (s.loading) {
    setDiffExport(null);
    const p = el("p", "正在比对 v" + s.base + " → v" + s.target + " …", "pane-empty diff-loading");
    p.setAttribute("role", "status");
    ui.body.replaceChildren(p);
    return;
  }
  if (s.error) {
    setDiffExport(null);
    ui.body.replaceChildren(diffErrorBox(s.error));
    return;
  }
  const d = s.data.diff;
  setDiffExport(s.data, d.base_rev, d.target_rev);
  const nodes = [diffAlerts(d), diffKpis(d), reviewPanel(d), diffRechecks(d), diffViewer(), diffDetails(d)];
  ui.body.replaceChildren(...nodes.filter(Boolean));
  syncDiffRows();
  loadDiffFigures();
}
function diffErrorBox(message) {
  const box = el("div", undefined, "diff-alert bad");
  box.setAttribute("role", "alert");
  const text = el("div", undefined, "diff-alert-text");
  text.append(el("strong", "对照失败"), el("p", message));
  const retry = btn("重试", "btn xs");
  retry.addEventListener("click", retryDiff);
  box.append(text, retry);
  return box;
}
function diffAlerts(d) {
  const missing = d.missing_inputs || [];
  const warnings = d.integrity_warnings || [];
  if (!missing.length && !warnings.length) return null;
  const stale = warnings.filter((w) => /^cached_diff_invalidated|diff_cache_unwritable/.test(w));
  const bad = stale.length > 0;
  const box = el("div", undefined, "diff-alert " + (bad ? "bad" : "warn"));
  box.setAttribute("role", "status");
  const text = el("div", undefined, "diff-alert-text");
  const parts = [];
  if (missing.length) parts.push("缺少 " + missing.length + " 项输入，相关维度未核对");
  if (stale.length) parts.push("缓存对照已失效并按当前文件重算");
  if (warnings.length > stale.length) parts.push(warnings.length - stale.length + " 条完整性提示");
  text.append(el("strong", parts.join(" · ")));
  const more = el("details", undefined, "diff-alert-more");
  more.append(el("summary", "查看原因"));
  const list = el("ul", undefined, "mono");
  for (const m of missing) list.append(el("li", "missing_input: " + m));
  for (const w of warnings) list.append(el("li", w));
  more.append(list);
  text.append(more);
  const retry = btn("重试", "btn xs");
  retry.addEventListener("click", retryDiff);
  box.append(text, retry);
  return box;
}
function diffKpi(label, value, sub, tone) {
  const card = el("div", undefined, "diff-kpi" + (tone ? " " + tone : ""));
  card.append(el("div", label, "kpi-label"), el("div", value, "diff-kpi-value mono"));
  if (sub) card.append(el("div", sub, "diff-kpi-sub"));
  return card;
}
function diffKpis(d) {
  const c = d.summary_counts || {};
  const comp = c.added + c.removed + c.modified;
  const ends = c.endpoints_added + c.endpoints_removed;
  const st = d.structure || {};
  const lay = d.layout || {};
  const box = el("div", undefined, "diff-kpis");
  box.append(
    diffKpi(
      "器件变化",
      "+" + c.added + " / -" + c.removed + " / ~" + c.modified,
      comp ? "新增 / 移除 / 属性" : "器件清单一致",
      comp ? "warn" : "",
    ),
    diffKpi(
      "电气端点",
      "+" + c.endpoints_added + " / -" + c.endpoints_removed,
      "网络数 " + (d.electrical?.base_net_count ?? "—") + " → " + (d.electrical?.target_net_count ?? "—"),
      ends ? "warn" : "",
    ),
    diffKpi("位姿移动", d.moved_count + " 项", d.moved_count ? "含目标与联动移动" : "位姿一致", d.moved_count ? "accent" : ""),
  );
  let structValue, structSub;
  if (st.status === "compared") {
    const sideAdded = c.side_cutouts_added || 0;
    const sideRemoved = c.side_cutouts_removed || 0;
    structValue = "侧孔 +" + sideAdded + (sideRemoved ? " / -" + sideRemoved : "") + " / 换边 " + (c.edge_changes || 0);
  } else {
    structValue = (STRUCTURE_STATUS[st.status] || [st.status || "—"])[0];
  }
  const boardSame = !lay.delta_width_mm && !lay.delta_height_mm && !lay.origin_shift;
  structSub = boardSame ? "板框未变" : "板框 " + fmtSigned(lay.delta_width_mm) + " × " + fmtSigned(lay.delta_height_mm) + " mm";
  const structTone =
    !boardSame || c.edge_changes || st.status === "mode_changed" || st.status === "missing_input" ? "warn" : "";
  box.append(diffKpi("板框与结构", structValue, structSub, structTone));
  return box;
}
function diffRechecks(d) {
  const row = el("div", undefined, "diff-rechecks");
  row.append(el("span", "建议重做的检查：", "diff-rechecks-label"));
  const checks = d.recommended_rechecks || [];
  if (!checks.length) row.append(el("span", "无（两版证据一致）", "muted small"));
  for (const item of checks) {
    const chip = el("span", RECHECK_LABELS[item.check] || item.check, "diff-chip");
    chip.title = item.reason || "";
    row.append(chip);
  }
  return row;
}

/* ---- side-by-side figures */
function diffViewer() {
  const s = diffState;
  const d = s.data.diff;
  const wrap = el("div", undefined, "diff-viewer");
  const bar = el("div", undefined, "diff-viewbar");
  const seg = el("div", undefined, "diff-seg");
  seg.setAttribute("role", "group");
  seg.setAttribute("aria-label", "对照视图");
  for (const [view, key, title] of DIFF_VIEWS) {
    const b = btn(title, "diff-seg-btn");
    b.dataset.view = view;
    const has = s.data.base_previews?.[key] || s.data.target_previews?.[key];
    if (!has) b.title = "两版均无该视图预览";
    b.addEventListener("click", () => {
      if (s.view === view) return;
      s.view = view;
      seg.querySelectorAll("button").forEach((x) => {
        x.classList.toggle("on", x.dataset.view === view);
        x.setAttribute("aria-pressed", String(x.dataset.view === view));
      });
      loadDiffFigures();
    });
    b.classList.toggle("on", s.view === view);
    b.setAttribute("aria-pressed", String(s.view === view));
    seg.append(b);
  }
  const cur = el("div", undefined, "diff-current");
  cur.append(el("span", "当前高亮：", "muted small"));
  const chip = el("span", "未选择", "diff-ref-chip mono empty");
  const clear = btn("清除高亮", "btn xs ghost");
  clear.addEventListener("click", () => selectDiffRef(null));
  cur.append(chip, clear);
  bar.append(seg, cur);
  const figs = el("div", undefined, "diff-figs");
  const sides = [
    ["base", "原图", "Base", d.base_rev],
    ["target", "候选图", "Target", d.target_rev],
  ];
  for (const [side, label, en, rev] of sides) {
    const fig = el("figure", undefined, "diff-fig");
    const cap = el("figcaption", undefined, "diff-fig-head");
    cap.append(el("span", label + " · v" + rev + " (" + en + ")"));
    const zoom = btn("放大", "btn xs ghost");
    zoom.disabled = true;
    cap.append(zoom);
    const host = el("div", undefined, "diff-svg-host");
    const miss = el("p", "", "diff-miss");
    miss.hidden = true;
    miss.setAttribute("role", "status");
    fig.append(cap, host, miss);
    figs.append(fig);
    const entry = { side, label, rev, host, miss, zoom, svg: null, url: null };
    zoom.addEventListener("click", () => {
      if (entry.url) openLightbox(entry.zoomTitle, entry.url);
    });
    host.addEventListener("click", (e) => onDiffSvgClick(entry, e));
    s.figs.push(entry);
  }
  const hint = el("p", "", "diff-hint");
  hint.hidden = true;
  s.ui.chip = chip;
  s.ui.clear = clear;
  s.ui.hint = hint;
  wrap.append(bar, figs, hint);
  return wrap;
}
function fetchDiffSvg(url) {
  const cache = diffState.svgCache;
  let p = cache.get(url);
  if (!p) {
    p = fetch(url).then((r) => {
      if (!r.ok) throw Error("HTTP " + r.status);
      return r.text();
    });
    p.catch(() => cache.delete(url));
    cache.set(url, p);
  }
  return p;
}
function loadDiffFigures() {
  const s = diffState;
  const token = ++s.figSeq;
  const [, key, title] = DIFF_VIEWS.find((v) => v[0] === s.view) || DIFF_VIEWS[0];
  for (const fig of s.figs) {
    const url = (fig.side === "base" ? s.data.base_previews : s.data.target_previews)?.[key] || null;
    fig.svg = null;
    fig.url = url;
    fig.miss.hidden = true;
    fig.zoom.disabled = !url;
    fig.zoomTitle = title + " · " + fig.label + " v" + fig.rev;
    if (!url) {
      fig.host.replaceChildren(
        el("p", "v" + fig.rev + " 没有" + title + "预览（裸板模式或审查阶段中止）", "pane-empty"),
      );
      continue;
    }
    fig.host.replaceChildren(el("p", "加载" + title + "…", "pane-empty diff-loading"));
    fetchDiffSvg(url).then(
      (text) => {
        if (token !== s.figSeq || s !== diffState) return;
        const svg = safeSvg(text, "dv" + token + fig.side);
        if (!svg) {
          // Unparseable SVG: fall back to a passive image (no highlighting).
          const img = el("img");
          img.src = url;
          img.alt = title + " · v" + fig.rev;
          fig.host.replaceChildren(img);
          return;
        }
        fig.host.replaceChildren(svg);
        applyCssomStyles(svg);
        fig.svg = svg;
        applyDiffHighlight();
      },
      (e) => {
        if (token !== s.figSeq || s !== diffState) return;
        fig.host.replaceChildren(el("p", title + "加载失败：" + e.message, "pane-empty"));
      },
    );
  }
  applyDiffHighlight();
}

/* ---- CSP-safe SVG mounting: DOMParser -> scrub -> importNode, styles via CSSOM only */
function safeSvg(text, prefix) {
  let doc;
  try {
    doc = new DOMParser().parseFromString(text, "image/svg+xml");
  } catch {
    return null;
  }
  const root = doc.documentElement;
  if (
    !root ||
    root.localName !== "svg" ||
    root.namespaceURI !== SVGNS ||
    doc.getElementsByTagName("parsererror").length
  )
    return null;
  scrubSvg(root, prefix);
  const svg = document.importNode(root, true);
  if (!svg.getAttribute("viewBox")) {
    const w = parseFloat(svg.getAttribute("width")),
      h = parseFloat(svg.getAttribute("height"));
    if (w > 0 && h > 0) svg.setAttribute("viewBox", "0 0 " + w + " " + h);
  }
  svg.removeAttribute("width");
  svg.removeAttribute("height");
  svg.setAttribute("class", ((svg.getAttribute("class") || "") + " diff-svg").trim());
  svg.setAttribute("role", "img");
  return svg;
}
function scrubSvg(root, prefix) {
  // 1. Drop active content recursively (descendants go with their parent).
  for (const n of [...root.querySelectorAll("*")])
    if (SVG_DROP.has(n.localName.toLowerCase()) && n.parentNode) n.remove();
  // 2. Inline <style> sheets are resolved into per-element declarations, never inserted as markup.
  const stylesByNode = new Map();
  const queue = (node, css) => {
    if (css) stylesByNode.set(node, (stylesByNode.get(node) || "") + css + ";");
  };
  for (const styleEl of [...root.querySelectorAll("style")]) {
    try {
      const sheet = new CSSStyleSheet();
      sheet.replaceSync(styleEl.textContent || "");
      for (const rule of sheet.cssRules) {
        if (!rule.selectorText) continue;
        try {
          root.querySelectorAll(rule.selectorText).forEach((n) => queue(n, rule.style.cssText));
        } catch {
          /* unsupported selector */
        }
      }
    } catch {
      /* constructable sheets unavailable: the SVG keeps its presentation attributes */
    }
    styleEl.remove();
  }
  // 3. Attribute scrub + per-instance id prefixing (two SVGs share one document).
  const ids = new Map();
  for (const n of root.querySelectorAll("[id]")) {
    const id = n.getAttribute("id");
    ids.set(id, prefix + "-" + id);
  }
  const remapUrl = (value) =>
    value.replace(/url\(\s*(['"]?)#([^'")\s]+)\1\s*\)/g, (m, q, id) => (ids.has(id) ? "url(#" + ids.get(id) + ")" : m));
  for (const n of [root, ...root.querySelectorAll("*")]) {
    for (const attr of [...n.attributes]) {
      const name = attr.name.toLowerCase();
      const value = attr.value;
      if (name.startsWith("on") || /javascript:/i.test(value)) {
        n.removeAttributeNode(attr);
      } else if (name === "style") {
        queue(n, value);
        n.removeAttributeNode(attr);
      } else if (name === "href" || name === "xlink:href" || attr.localName === "href") {
        if (!value.startsWith("#")) n.removeAttributeNode(attr);
        else if (ids.has(value.slice(1))) n.setAttributeNS(attr.namespaceURI, attr.name, "#" + ids.get(value.slice(1)));
      } else if (name === "id") {
        n.setAttribute("id", ids.get(value) || value);
      } else if (value.includes("url(")) {
        n.setAttributeNS(attr.namespaceURI, attr.name, remapUrl(value));
      }
    }
  }
  for (const [node, css] of stylesByNode) node.setAttribute("data-diff-style", remapUrl(css));
}
function applyCssomStyles(svg) {
  // CSSOM writes are not inline-markup styles, so the strict CSP stays intact.
  for (const n of svg.querySelectorAll("[data-diff-style]")) {
    n.style.cssText = n.getAttribute("data-diff-style");
    n.removeAttribute("data-diff-style");
  }
}

/* ---- highlight */
function findRefNodes(svg, ref) {
  const hits = [];
  for (const n of svg.querySelectorAll(DIFF_REF_SELECTOR))
    if (DIFF_REF_ATTRS.some((a) => n.getAttribute(a) === ref)) hits.push(n);
  if (hits.length || svg.querySelector("[data-designator]")) return { hits, fallback: false };
  // Native EasyEDA exports carry no data-designator: match the designator text exactly.
  for (const t of svg.querySelectorAll("text"))
    if (t.textContent.trim() === ref) hits.push(t);
  return { hits, fallback: hits.length > 0 };
}
function addRing(node) {
  let box;
  try {
    box = node.getBBox();
  } catch {
    return;
  }
  if (!box || (!box.width && !box.height)) return;
  const pad = Math.max(box.width, box.height) * 0.12 + 1.5;
  const ring = document.createElementNS(SVGNS, "rect");
  ring.setAttribute("x", box.x - pad);
  ring.setAttribute("y", box.y - pad);
  ring.setAttribute("width", box.width + 2 * pad);
  ring.setAttribute("height", box.height + 2 * pad);
  ring.setAttribute("rx", pad);
  ring.setAttribute("class", "diff-svg-ring");
  ring.setAttribute("aria-hidden", "true");
  if (node.localName === "g") node.append(ring);
  else {
    const t = node.getAttribute("transform");
    if (t) ring.setAttribute("transform", t);
    node.after(ring);
  }
}
function highlightRefs(svg, refs) {
  svg.querySelectorAll(".diff-svg-ring").forEach((n) => n.remove());
  svg.querySelectorAll(".diff-svg-hit, .diff-svg-dim, .is-hl").forEach((n) =>
    n.classList.remove("diff-svg-hit", "diff-svg-dim", "is-hl"),
  );
  const matches = refs.map((ref) => findRefNodes(svg, ref));
  const hits = new Set(matches.flatMap((match) => match.hits));
  const fallback = matches.some((match) => match.fallback);
  svg.classList.toggle("diff-has-hl", hits.size > 0);
  if (hits.size && !fallback) {
    for (const n of svg.querySelectorAll(DIFF_REF_SELECTOR))
      n.classList.toggle("diff-svg-dim", ![...hits].some((h) => h.contains(n) || n.contains(h)));
  }
  for (const node of hits) {
    node.classList.add("diff-svg-hit", "is-hl");
    addRing(node);
  }
  return { fallback, missing: refs.filter((_, i) => !matches[i].hits.length) };
}
function applyDiffHighlight() {
  const s = diffState;
  const ref = s.selectedDiffRef;
  let fallback = false;
  for (const fig of s.figs) {
    fig.miss.hidden = true;
    const svg = fig.svg;
    if (!svg) continue;
    const found = highlightRefs(svg, ref ? [ref] : []);
    fallback ||= found.fallback;
    if (found.missing.length) {
      fig.miss.textContent = fig.label + " (v" + fig.rev + ") 中无 " + ref;
      fig.miss.hidden = false;
    }
  }
  if (s.ui?.hint) {
    s.ui.hint.textContent = fallback
      ? "该原理图为嘉立创EDA原生导出、未带位号属性，已按位号文字精确匹配高亮。"
      : "";
    s.ui.hint.hidden = !fallback;
  }
}
function syncDiffRows() {
  const s = diffState;
  const ref = s.selectedDiffRef;
  for (const row of s.rows) {
    const on = ref != null && row.dataset.ref === ref;
    row.classList.toggle("on", on);
    row.setAttribute("aria-pressed", String(on));
  }
  if (s.ui?.chip) {
    s.ui.chip.textContent = ref ?? "未选择";
    s.ui.chip.classList.toggle("empty", ref == null);
    s.ui.clear.disabled = ref == null;
  }
}
function selectDiffRef(ref, reveal = false) {
  diffState.selectedDiffRef = ref || null;
  syncDiffRows();
  applyDiffHighlight();
  if (!reveal || !ref) return;
  const row = diffState.rows.find((r) => r.dataset.ref === ref);
  if (!row) return;
  for (let p = row.parentElement; p; p = p.parentElement) if (p.localName === "details") p.open = true;
  row.scrollIntoView({ block: "nearest" });
}
function onDiffSvgClick(fig, e) {
  if (!fig.svg || !(e.target instanceof Element)) return;
  const node = e.target.closest(DIFF_REF_SELECTOR);
  let ref = null;
  if (node && fig.svg.contains(node)) ref = DIFF_REF_ATTRS.map((a) => node.getAttribute(a)).find(Boolean);
  else {
    const t = e.target.closest("text");
    const text = t?.textContent.trim();
    if (text && diffState.refs.has(text)) ref = text;
  }
  if (ref) selectDiffRef(ref, true);
}

/* ---- read-only change list */
function diffRow(ref, tag, tone, text, extra) {
  const row = btn("", "diff-row");
  row.dataset.ref = ref;
  row.setAttribute("aria-pressed", "false");
  row.title = "在左右双图中高亮 " + ref;
  row.append(el("span", tag, "diff-tag " + tone), el("span", text, "diff-row-text mono"));
  if (extra) row.append(extra);
  row.addEventListener("click", () => selectDiffRef(diffState.selectedDiffRef === ref ? null : ref));
  diffState.rows.push(row);
  diffState.refs.add(ref);
  return row;
}
function diffLine(text, cls = "") {
  return el("p", text, "diff-line" + (cls ? " " + cls : ""));
}
function diffSection(title, count, body, open = true) {
  const sec = el("details", undefined, "diff-sec");
  sec.open = open;
  const sum = el("summary");
  sum.append(el("span", title, "diff-sec-title"));
  if (count) sum.append(el("span", count, "diff-sec-count"));
  sec.append(sum, ...body);
  return sec;
}
function pinText(pins) {
  const list = (pins || [])
    .slice()
    .sort((a, b) => String(a.number).localeCompare(String(b.number), undefined, { numeric: true }))
    .map((p) => p.number + "(" + p.net + ")");
  return list.length ? "pin: " + list.join(", ") : "无引脚连接";
}
function partText(p) {
  return [
    p.ref,
    p.package || "—",
    p.value || null,
    p.lcsc_part ? "料号 " + p.lcsc_part : "料号缺失",
    pinText(p.pins),
  ]
    .filter(Boolean)
    .join(" · ");
}
function changesText(changes) {
  return Object.entries(changes || {})
    .map(([k, v]) => (FIELD_LABELS[k] || k) + " " + fmtValue(v?.old) + " → " + fmtValue(v?.new))
    .join(" · ");
}
function diffDetails(d) {
  const wrap = el("div", undefined, "diff-details");
  wrap.append(
    el("h3", "变更明细（只读 · 点击任意位号/条目同步高亮左右双图）", "diff-details-title"),
    componentsSection(d),
    electricalSection(d),
    layoutSection(d),
    structureSection(d),
  );
  return wrap;
}
function componentsSection(d) {
  const c = d.components || {};
  const body = [];
  for (const p of c.added_details || []) body.push(diffRow(p.ref, "新增", "ok", partText(p)));
  for (const p of c.removed_details || []) body.push(diffRow(p.ref, "移除", "bad", partText(p)));
  for (const m of c.modified || []) body.push(diffRow(m.ref, "属性", "warn", m.ref + " · " + changesText(m.changes)));
  for (const h of c.possible_renames || []) {
    const hint = el("div", undefined, "diff-hint-row");
    hint.append(el("span", "疑似改名（未合并）：", "small"));
    const from = btn(h.from, "diff-ref-link mono");
    from.addEventListener("click", () => selectDiffRef(h.from));
    const to = btn(h.to, "diff-ref-link mono");
    to.addEventListener("click", () => selectDiffRef(h.to));
    hint.append(from, el("span", " → "), to, el("span", " · 封装、取值与引脚网络一致", "muted small"));
    body.push(hint);
  }
  const missing = c.lcsc_missing?.target || [];
  if (missing.length) body.push(diffLine("候选版料号缺失：" + missing.join(", "), "muted mono"));
  const n = (c.added || []).length + (c.removed || []).length + (c.modified || []).length;
  if (!n && !body.length) body.push(diffLine("器件清单与属性一致。", "muted"));
  return diffSection("器件与属性变化", "(" + n + ")", body);
}
function electricalSection(d) {
  const e = d.electrical || {};
  const body = [];
  for (const [net, ref, pin] of e.endpoints_added || []) body.push(diffRow(ref, "+端点", "ok", net + " · " + ref + "." + pin));
  for (const [net, ref, pin] of e.endpoints_removed || [])
    body.push(diffRow(ref, "-端点", "bad", net + " · " + ref + "." + pin));
  for (const [from, to] of Object.entries(e.net_rename_hints || {}))
    body.push(diffLine("疑似纯改网名（未合并）：" + from + " → " + to, "hint mono"));
  const n = (e.endpoints_added || []).length + (e.endpoints_removed || []).length;
  if (!body.length) body.push(diffLine("所有电气端点一致。", "muted"));
  const count = "(" + n + ") · 两版网络数：" + (e.base_net_count ?? "—") + " → " + (e.target_net_count ?? "—") + "（按端点逐项比对）";
  return diffSection("电气端点变化", count, body);
}
function layoutSection(d) {
  const lay = d.layout || {};
  const body = [];
  const bb = lay.base_board || {},
    tb = lay.target_board || {};
  const boardParts = [];
  if (lay.delta_width_mm) boardParts.push("宽度 " + fmtSigned(lay.delta_width_mm) + " mm");
  if (lay.delta_height_mm) boardParts.push("高度 " + fmtSigned(lay.delta_height_mm) + " mm");
  else if (boardParts.length) boardParts.push("高度不变");
  if (lay.origin_shift)
    boardParts.push(
      "原点平移 Δx " + fmtSigned(lay.origin_shift.dx_mm, 2) + " / Δy " + fmtSigned(lay.origin_shift.dy_mm, 2) + " mm",
    );
  body.push(
    diffLine(
      "板框：" +
        (boardParts.length ? boardParts.join(" / ") : "未变") +
        "（" +
        fmtNum(bb.width_mm) +
        "×" +
        fmtNum(bb.height_mm) +
        " → " +
        fmtNum(tb.width_mm) +
        "×" +
        fmtNum(tb.height_mm) +
        " mm）",
      "mono",
    ),
  );
  for (const x of lay.edge_changes || []) body.push(diffRow(x.ref, "换边", "accent", "板边 " + x.ref + " " + x.from + " → " + x.to));
  for (const x of lay.layer_flips || []) body.push(diffRow(x.ref, "换层", "warn", x.ref + " " + x.from + " → " + x.to));
  for (const x of lay.edge_preference_changes || [])
    body.push(diffRow(x.ref, "偏好", "muted", x.ref + " 板边偏好 " + x.from + " → " + x.to));
  const moved = lay.moved || [];
  if (moved.length) {
    const more = el("details", undefined, "diff-moved");
    more.append(el("summary", "展开全部 " + moved.length + " 项位姿明细"));
    const grid = el("div", undefined, "diff-moved-list");
    for (const m of moved) {
      const extra = el("span", undefined, "diff-moved-cols mono");
      extra.append(
        el("span", "Δx " + fmtSigned(m.dx_mm) + "mm"),
        el("span", "Δy " + fmtSigned(m.dy_mm) + "mm"),
        el("span", "Δθ " + fmtNum(m.d_rot_deg) + "°"),
      );
      if (m.layer_changed) extra.append(el("span", m.old?.layer + "→" + m.new?.layer));
      grid.append(diffRow(m.ref, "需确认", "accent", m.ref, extra));
    }
    more.append(grid);
    body.push(more);
  } else body.push(diffLine("没有器件发生位姿移动。", "muted"));
  return diffSection("位姿与板框变化", "(" + (lay.moved_count ?? moved.length) + " 项 · 仅标需确认，不判违规)", body);
}
function structureItemText(group, item) {
  const label = STRUCTURE_LABELS[group] || group;
  if (group === "side_cutouts") return item.designator + " " + (item.edge || "") + " 侧开孔";
  if (group === "top_windows") return item.designator + " 顶窗" + (item.kind ? "（" + item.kind + "）" : "");
  return item.designator + " " + label;
}
function structureSection(d) {
  const st = d.structure || {};
  const body = [];
  const [label, tone] = STRUCTURE_STATUS[st.status] || [st.status || "未知", "muted"];
  const head = el("div", undefined, "diff-line");
  head.append(el("span", "结构状态：", ""), el("span", label, "diff-tag " + tone));
  body.push(head);
  if (st.status === "compared") {
    let any = false;
    for (const group of Object.keys(STRUCTURE_LABELS)) {
      const g = st[group] || {};
      for (const item of g.added || []) {
        any = true;
        body.push(diffRow(item.designator, "新增", "ok", structureItemText(group, item)));
      }
      for (const item of g.removed || []) {
        any = true;
        body.push(diffRow(item.designator, "移除", "bad", structureItemText(group, item)));
      }
      for (const m of g.modified || []) {
        any = true;
        const changes = { ...(m.changes || {}) };
        if (group === "side_cutouts" && changes.edge) {
          body.push(
            diffRow(m.designator, "换边", "accent", m.designator + " 侧孔 " + changes.edge.old + " → " + changes.edge.new),
          );
          delete changes.edge;
        }
        if (Object.keys(changes).length)
          body.push(
            diffRow(m.designator, "变更", "warn", m.designator + " " + STRUCTURE_LABELS[group] + " · " + changesText(changes)),
          );
      }
    }
    if (!any) body.push(diffLine("侧孔、顶窗与孔柱均一致。", "muted"));
  }
  const r = d.routing || {};
  const names = [
    ["track_segments", "线段"],
    ["via_count", "过孔"],
    ["unrouted_pairs", "未布通"],
  ];
  const routeText = names
    .map(([k, n]) => n + " " + fmtValue(r.base?.[k]) + " → " + fmtValue(r.target?.[k]))
    .join(" · ");
  body.push(diffLine("走线统计：" + routeText, "mono"));
  const pairs = (list) => (list || []).map((p) => (Array.isArray(p) ? p.join("–") : String(p))).join(", ");
  if (r.unrouted_pairs_added?.length) body.push(diffLine("新增未布通：" + pairs(r.unrouted_pairs_added), "mono warn"));
  if (r.unrouted_pairs_removed?.length) body.push(diffLine("已布通：" + pairs(r.unrouted_pairs_removed), "mono"));
  body.push(
    diffLine(
      (r.status === "unverified" ? "部分走线统计缺失，未核对。" : "") + "注：段数一致不证铜线相同。",
      "muted small",
    ),
  );
  return diffSection("结构与走线核对", "", body);
}

/* drag-to-resize divider */
(() => {
  const bar = $("pane-resizer");
  let dragging = false;
  const apply = (width) => {
    const total = $("canvas").getBoundingClientRect().width;
    const w = Math.round(Math.min(Math.max(width, 360), total * 0.62));
    $("preview-pane").style.width = w + "px";
    return w;
  };
  bar.addEventListener("pointerdown", (e) => {
    if (diffState.wide) {
      diffState.wide = false;
      syncDiffWide();
    }
    dragging = true;
    bar.setPointerCapture(e.pointerId);
    bar.classList.add("dragging");
  });
  bar.addEventListener("pointermove", (e) => {
    if (dragging) apply($("canvas").getBoundingClientRect().right - e.clientX);
  });
  const stop = () => {
    if (!dragging) return;
    dragging = false;
    bar.classList.remove("dragging");
    try {
      localStorage.setItem("eda.paneWidth", String(parseInt($("preview-pane").style.width, 10) || 0));
    } catch {
      /* ignore */
    }
  };
  bar.addEventListener("pointerup", stop);
  bar.addEventListener("pointercancel", stop);
  bar.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const w = apply($("preview-pane").getBoundingClientRect().width + (e.key === "ArrowLeft" ? 24 : -24));
    try {
      localStorage.setItem("eda.paneWidth", String(w));
    } catch {
      /* ignore */
    }
  });
})();
window.addEventListener("resize", () => syncPane(true));
// Overlay drawer mode: a click on the chat column closes the drawer.
$("main-col").addEventListener("click", (e) => {
  if (narrowPane() && paneShown() && !$("pane-toggle").contains(e.target)) setPaneOpen(false);
});

/* ------------------------------------------------------------------ chat stream */
function userBubble(text, tags) {
  const wrap = el("div", undefined, "msg user");
  const bubble = el("div", undefined, "bubble");
  bubble.append(el("p", text, "bubble-text"));
  const row = el("div", undefined, "tags");
  for (const [label, cls] of tags) row.append(el("span", label, "tag" + (cls ? " " + cls : "")));
  if (row.children.length) bubble.append(row);
  wrap.append(bubble);
  return wrap;
}
function userMessage(m) {
  const tags = [];
  if (m.mode === "ask") tags.push(["问答", "accent"]);
  else if (m.mode === "revise") tags.push(["改板 → v" + m.revision, "accent"]);
  else tags.push(["首次需求 · v" + m.revision, "accent"]);
  if (m.created_at) tags.push([ago(m.created_at), ""]);
  return userBubble(m.content, tags);
}
function roleBadges(roles) {
  const row = el("div", undefined, "role-badges");
  for (const role of ROLES) {
    const label = roles?.[role];
    if (!isLlmLabel(label)) continue;
    const b = el("span", undefined, "role-badge");
    b.title = ROLE_NAMES[role] + " · " + label;
    b.append(el("strong", ROLE_NAMES[role] + ":"), document.createTextNode(" " + roleLabel(label)));
    row.append(b);
  }
  if (!row.children.length) row.append(el("span", "全部环节使用确定性算法", "role-badge muted"));
  return row;
}
function assistantMessage(m) {
  const wrap = el("div", undefined, "msg assistant");
  const ask = m.mode === "ask";
  wrap.append(el("div", "助手 · " + (ask ? "问答" : "v" + m.revision), "msg-who"));
  const card = el("div", undefined, "done-card" + (m.ok === false ? " failed" : ""));
  const traces = ask ? [] : revisionTraces(m.revision);
  const done = stagesDone(traces);
  const summary = btn("", "done-summary");
  summary.setAttribute("aria-expanded", "false");
  summary.append(
    el("span", m.ok === false ? "✕" : "✓", "done-mark"),
    el(
      "span",
      ask
        ? (m.ok === false ? "问答失败" : "已回答") + " · " + secs(m.elapsed_ms)
        : (m.ok === false ? "本轮未通过 · 已思考 " : "已思考 ") + secs(m.elapsed_ms) + " · " + done + "/5 环节完成",
      "done-text",
    ),
    el("span", "展开思考过程与事件流", "done-more"),
    icon("chevron", "ic chev"),
  );
  const details = el("div", undefined, "done-details");
  details.hidden = true;
  let built = false;
  summary.addEventListener("click", () => {
    if (!built) {
      const mon = createMonitor({ compact: true, ask });
      mon.roleModels = m.role_models || m.live_summary?.role_models;
      updateMonitor(mon, m.live_summary || null, traces, m.ok === false ? "failed" : "done");
      setOpen(mon, true, true);
      details.append(mon.root);
      built = true;
    }
    details.hidden = !details.hidden;
    summary.setAttribute("aria-expanded", String(!details.hidden));
    summary.classList.toggle("open", !details.hidden);
    summary.querySelector(".done-more").textContent = details.hidden ? "展开思考过程与事件流" : "收起";
  });
  card.append(summary, details);
  const body = el("div", undefined, "msg-body");
  body.append(el("p", stripCollab(m.content, m.role_models), "msg-text"));
  if (!ask) {
    const rev = revisionOf(m.revision);
    const warning = deliveryWarning(rev);
    if (warning) body.prepend(el("p", warning, "delivery-warning"));
    const sev = rev?.critic_report?.summary_by_severity;
    if (sev) {
      const row = el("div", undefined, "sev-row");
      row.append(el("span", "Critic", "sev-label"));
      for (const s of ["P0", "P1", "P2", "P3"]) {
        const n = sev[s] ?? 0;
        row.append(el("span", s + ":" + n, "sev " + s.toLowerCase() + (n ? " hit" : "")));
      }
      body.append(row);
      const serious = Object.entries(rev.critic_report.findings_by_designator || {})
        .flatMap(([ref, items]) => items.map((i) => ({ ref, ...i })))
        .filter((i) => i.severity === "P0" || i.severity === "P1")
        .slice(0, 5);
      if (serious.length) {
        const ul = el("ul", undefined, "issue-list");
        serious.forEach((i) => ul.append(el("li", i.severity + " · " + i.ref + " · " + i.code + "：" + i.message)));
        body.append(ul);
      }
    }
  }
  body.append(roleBadges(m.role_models));
  if (!ask && revisionOf(m.revision)) {
    const open = btn("打开 v" + m.revision + " 工程预览", "btn sm preview-link", "pane");
    open.addEventListener("click", () => {
      paneRev = m.revision;
      paneTab = revisionOf(m.revision)?.ok ? "sch" : "metrics";
      setPaneOpen(true);
    });
    body.append(open);
  }
  card.append(body);
  wrap.append(card);
  return wrap;
}
function pendingCard(ask) {
  const wrap = el("div", undefined, "msg assistant");
  wrap.append(el("div", "助手 · " + (ask ? "问答中…" : "思考中…"), "msg-who"));
  const mon = createMonitor({ compact: true, ask });
  wrap.append(mon.root);
  return { node: wrap, mon };
}
function chatStream() {
  const stream = el("div", undefined, "chat-stream");
  stream.id = "chat-stream";
  return stream;
}
function scrollChatToEnd() {
  const id = sessionId;
  requestAnimationFrame(() => {
    if (inChat() && id === sessionId) $("scroll").scrollTop = $("scroll").scrollHeight;
  });
}
function renderChat() {
  const stream = chatStream();
  for (const m of session?.messages || [])
    stream.append(m.role === "user" ? userMessage(m) : assistantMessage(m));
  const job = runningJobs.get(sessionId);
  if (job) stream.append(job.userNode, job.cardNode);
  $("wish-result").replaceChildren(stream);
  scrollChatToEnd();
}
function switchChatDraft(id) {
  if (sessionId === id) return;
  if (session && chatText.value) chatDrafts.set(sessionId, chatText.value);
  chatText.value = chatDrafts.get(id) || "";
  chatDrafts.delete(id);
  sessionId = id;
}
function showPendingNew(job) {
  clearPlan();
  detachPaneViews();
  switchChatDraft(job.tempId);
  session = null;
  showView("wish");
  setWishMode("chat");
  renderChat();
  renderRuns();
}

/* poll /api/progress while a request is in flight */
async function runTracked(job, request) {
  const { mon, jobId } = job;
  const key = job.tempId || job.sessionId;
  const running = () => runningJobs.get(key) === job;
  job.ticker = setInterval(() => tickMonitor(mon), 100);
  const poll = async () => {
    if (!running()) return;
    try {
      const p = await api("/api/progress?id=" + encodeURIComponent(jobId));
      if (running()) {
        if (p.live) updateMonitor(mon, p.live, p.traces);
        else if (p.traces?.length) renderSteps(mon, null, p.traces, "running", mon.roleModels);
      }
    } catch {
      /* the final response carries the complete record */
    }
    if (running()) job.pollTimer = setTimeout(poll, 350);
  };
  poll();
  try {
    return await request();
  } finally {
    clearInterval(job.ticker);
    clearTimeout(job.pollTimer);
    if (running()) runningJobs.delete(key);
  }
}
function viewingJob(id) {
  return inChat() && sessionId === id && !openingSession;
}
function completedInBackground(r, action) {
  const label = r.ok ? action : "已中止";
  toast("《" + r.title + "》" + label + "，可在左侧工作区查看", r.ok ? "ok" : "warn", [
    ["查看", () => openSession(r.id)],
  ]);
}
function refreshCompletedRun(r) {
  // Publish immediately. A late list response must not remove a newer completion.
  runsCache = [r, ...runsCache.filter((item) => item.id !== r.id)];
  renderRuns();
  void loadRuns();
}
function choicePayload(target) {
  const c = currentChoice();
  target.model_mode = c.mode;
  if (c.mode === "single") {
    target.profile = c.profile;
    target.model = c.model;
  }
  return c;
}

async function submitWish() {
  if (wishMode !== "welcome" || view !== "wish") return;
  const text = wishFields.wish_text.value.trim();
  if (!text) {
    wishFields.wish_text.focus();
    return;
  }
  closeTemplateMenu();
  notice();
  const jobId = crypto.randomUUID();
  const tempId = "pending-" + jobId;
  const data = {
    wish_text: text,
    require_acceptance: true,
    include_enclosure: enclosureUse,
    style_preset: wishFields.style_preset.value || "modular_netlabel",
    progress_id: jobId,
  };
  const choice = choicePayload(data);
  const usedOnce = personaPayload(data);
  if (sessionOutputRoot) data.output_root = sessionOutputRoot;
  const title = text.length > 24 ? text.slice(0, 24) + "…" : text;
  const card = pendingCard(false);
  if (choice.mode === "role_routing" && status?.role_models) card.mon.roleModels = status.role_models;
  const job = {
    kind: "wish",
    tempId, jobId,
    title,
    userNode: userBubble(text, [
      ["首次需求", "accent"],
      [data.use_personal_style ? "参考个人工程" : styleLabel(data.style_preset), data.use_personal_style ? "accent" : ""],
      [choiceModelLabel(choice), ""],
    ]),
    cardNode: card.node,
    mon: card.mon,
  };
  // Consume the submitted draft synchronously, before another design can be started.
  runningJobs.set(tempId, job);
  wishFields.wish_text.value = "";
  syncComposer();
  if (usedOnce) consumePersonaOnce();
  showPendingNew(job);
  try {
    const r = await runTracked(job, () => api("/api/wish", "POST", data));
    if (viewingJob(tempId)) {
      if (status?.lceda_run_mode === "OFFLINE") void loadStatus();
      switchChatDraft(r.id);
      session = r;
      paneStatus("");
      paneRev = r.revision;
      paneTab = r.ok ? "sch" : "metrics";
      if (!narrowPane()) paneOpen = true;
      renderChat();
      syncChrome();
    } else {
      completedInBackground(r, "已完成");
    }
    refreshCompletedRun(r);
  } catch (e) {
    updateMonitor(card.mon, null, [], "failed");
    card.mon.msg.textContent = "已中止 · " + e.message;
    card.node.append(abortCard("生成请求失败：" + e.message, text));
    if (!viewingJob(tempId)) toast("《" + title + "》生成失败 · " + e.message, "bad");
    renderRuns();
  }
}


/* v0.22 • revision-bound delivery, closed pose and purchasing estimate */
const deliveryScopes = { pcb_only: "PCB 制板", pcba: "加做贴片", full_assembly: "带壳整机" };
const deliveryStates = {
  passed: "通过", blocked: "阻断", failed: "未通过", missing: "缺失", not_run: "未核查",
  needs_manual_review: "需人工复核", not_applicable: "不适用", expired: "已过期",
  version_mismatch: "版本不符", tampered: "文件已篡改", export_failed: "导出失败",
};
function deliveryBadge(state) {
  const kind = state === "passed" ? "ok" : ["not_run", "not_applicable"].includes(state) ? "" :
    state === "needs_manual_review" ? "warn" : "bad";
  return el("span", deliveryStates[state] || state, "review-badge " + kind);
}
function deliveryCard(title, status) {
  const card = el("section", undefined, "delivery-card");
  const bar = el("div", undefined, "delivery-line");
  bar.append(el("h3", title));
  if (status) bar.append(deliveryBadge(status));
  card.append(bar);
  return card;
}
function deliveryContent(rev) {
  const root = el("section", undefined, "delivery-view");
  root.setAttribute("aria-labelledby", "pane-tab-delivery");
  const url = "/api/runs/" + encodeURIComponent(session.id) + "/delivery-check";
  const query = "?rev=" + rev.rev;
  const message = el("p", "正在读取本版交付记录…", "pane-note");
  message.setAttribute("role", "status");
  root.append(message);
  async function load(params) {
    try {
      const data = params ? await api(url + "/run", "POST", { ...params, rev: rev.rev }) : await api(url + query);
      if (!root.isConnected || data.rev !== rev.rev) return;
      if (params) toast("已完成 v" + rev.rev + " 核查 · " + deliveryStates[data.scope_status[data.scope]]);
      draw(data);
    } catch (err) {
      if (root.isConnected) {
        message.className = "review-note bad";
        message.textContent = err.message;
      }
    }
  }
  function draw(data) {
    const form = el("form", undefined, "delivery-form");
    const bar = el("div", undefined, "delivery-line delivery-toolbar");
    const scope = el("select", undefined, "pane-rev");
    scope.setAttribute("aria-label", "交付范围");
    for (const [key, name] of Object.entries(deliveryScopes)) scope.append(new Option(name, key));
    scope.value = data.scope;
    const run = btn("核查交付并计价", "btn primary sm");
    run.type = "submit";
    bar.append(scope, run);
    message.className = data.candidate || data.stale ? "review-note warn" : "delivery-hint";
    message.textContent = data.notice + (data.stale ? " · 来源已更新，请重新核查" : "");
    const outputs = data.integrity?.ok === false || data.stale ? null : url + query;
    const costing = deliveryCost(data, outputs);
    const release = deliveryManifest(data, outputs);
    const dirty = el("p", "参数已调整，请重新核查后导出。", "review-note warn");
    dirty.hidden = true;
    form.append(bar, message, dirty, deliveryAssembly(data, rev), costing.card, release);
    root.replaceChildren(form);
    form.addEventListener("input", (event) => {
      if (!costing.card.contains(event.target) && event.target !== scope) return;
      dirty.hidden = false;
      costing.result.hidden = true;
      release.hidden = true;
    });
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (run.disabled) return;
      const inputs = Array.from(form.querySelectorAll("input,textarea,select,button")).filter(node => !node.disabled);
      try {
        const params = costing.read();
        inputs.forEach(node => { node.disabled = true; });
        run.textContent = "核查中…";
        await load({ ...params, scope: scope.value });
      } catch (err) {
        message.className = "review-note bad";
        message.textContent = err.message;
      } finally {
        inputs.forEach(node => { node.disabled = false; });
        run.textContent = "核查交付并计价";
      }
    });
  }
  load();
  return root;
}

function deliveryAssembly(data, rev) {
  const report = data.assembly_report;
  const bare = data.include_enclosure === false;
  const card = deliveryCard("装配核查", bare ? "not_applicable" : report?.status || "not_run");
  const controls = el("div", undefined, "delivery-actions");
  const board = btn("裸板", "btn sm"), closed = btn("带壳", "btn sm");
  closed.disabled = bare;
  controls.append(board, closed);
  const figure = el("div", undefined, "delivery-figure");
  const detail = el("div", undefined, "delivery-readout");
  const ports = el("div", undefined, "delivery-actions");
  const findings = el("div", undefined, "delivery-findings");
  const mm = xyz => xyz ? xyz.map(n => Number(n).toFixed(2)).join(", ") + " mm" : "未测得";
  const names = { floor: "底壳", lid: "上盖", top: "上侧壁", bottom: "下侧壁", left: "左侧壁", right: "右侧壁", enclosure: "外壳" };
  function pair(problem) {
    return problem.objects.map(key => Object.hasOwn(names, key) ? names[key] :
      key.replace(/^plug:/, "插头 ").replace(/^cutout:/, "侧孔 ").replace(/^boss:/, "支柱 ")).join(" ↔ ");
  }
  function show(withShell, selected, problem) {
    board.setAttribute("aria-pressed", String(!withShell));
    closed.setAttribute("aria-pressed", String(withShell));
    ports.hidden = findings.hidden = !withShell;
    figure.replaceChildren();
    detail.replaceChildren();
    if (withShell && report?.transform) {
      const objects = problem?.objects || (selected ? [selected.ref, "cutout:" + selected.ref] : []);
      figure.append(deliveryDrawing(report, objects, problem, port => show(true, port)));
      ports.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(b.textContent === selected?.ref)));
      if (problem) {
        detail.append(el("strong", pair(problem), "delivery-error"),
          el("span", "问题位置 " + mm(problem.position_mm)));
        if (problem.intersection_volume_mm3 > 0)
          detail.append(el("span", "穿透 " + problem.intersection_volume_mm3.toFixed(3) + " mm³"));
        if (problem.min_clearance_mm != null)
          detail.append(el("span", "间隙 " + problem.min_clearance_mm.toFixed(3) + " mm"));
      }
      if (selected) {
        detail.append(el("strong", selected.ref + " · " + edges[selected.edge] + "接口"),
          el("span", "开孔中心 " + mm(selected.cutout_center_mm)),
          el("span", "插入方向 [" + selected.insertion_direction.join(", ") + "]"),
          el("span", "孔边最小间隙 " + (selected.min_clearance_mm == null ? "未测得" : selected.min_clearance_mm.toFixed(3) + " mm")),
          el("span", selected.plug_clearance_verified ? "插拔最小间隙 " + selected.plug_min_clearance_mm.toFixed(3) + " mm" : "插拔空间未验证"));
      }
      detail.append(el("span", report.registration.residuals_mm.length ?
        "三点残差 " + report.registration.residuals_mm.map(n => n.toFixed(3)).join(" / ") + " mm" : "基准点无效"));
    } else {
      const src = rev.previews?.[withShell ? "enclosure_preview" : "pcb_preview"];
      if (src) {
        const image = el("img");
        image.src = src;
        image.alt = withShell ? "外壳约束预览" : "本版 PCB 布局";
        figure.append(image);
      }
      detail.append(el("span", bare ? "裸板模式，外壳核查不适用" : withShell ?
        "核查后可点选接口，查看开孔位置和插拔空间。" : "PCB 布局预览，切换视图不会修改装配要求。"));
    }
  }
  for (const port of report?.interfaces || []) {
    const button = btn(port.ref, "btn sm");
    button.addEventListener("click", () => show(true, port));
    ports.append(button);
  }
  if (report && !bare) {
    const coverage = report.coverage;
    findings.append(el("p", report.reason, "delivery-hint"));
    if (coverage.missing_models.length)
      findings.append(el("p", "缺少 STEP 模型 · " + coverage.missing_models.join("、"), "review-note warn"));
    for (const problem of report.issues) {
      const row = el("div", undefined, "delivery-problem");
      const labels = { penetration: "穿透", cutout_edge_mismatch: "侧孔错边", cutout_margin: "孔边距不足",
        missing_cutout: "缺少侧孔", insufficient_clearance: "间隙不足", registration_failed: "配准失败",
        boss_mismatch: "支柱与安装孔错位" };
      const locate = btn(pair(problem) + " · " +
        (labels[problem.status] || problem.reason || "需复核"), "delivery-locate");
      locate.addEventListener("click", () => {
        show(true, null, problem);
        figure.scrollIntoView({ block: "nearest" });
      });
      row.append(locate);
      if (problem.instruction) {
        const revise = btn("从该问题发起改板", "btn sm");
        revise.disabled = data.candidate || data.stale === true;
        revise.addEventListener("click", async () => {
          if (runningJobs.has(sessionId) || rev.rev !== session.accepted_revision) return;
          if (chatText.value.trim() && !await confirmDialog("替换当前改板草稿？", problem.instruction)) return;
          if (!card.isConnected || rev.rev !== session.accepted_revision) return;
          document.querySelector('[data-chat-mode="revise"]').click();
          setEnclosure(true);
          chatText.value = problem.instruction;
          syncChatComposer();
          if (matchMedia("(max-width: 1023px)").matches) setPaneOpen(false);
          await previewPlan();
        });
        row.append(revise);
      }
      findings.append(row);
    }
  }
  board.addEventListener("click", () => show(false));
  closed.addEventListener("click", () => show(true, report?.interfaces[0]));
  card.append(controls, figure, ports, detail, findings);
  show(!bare, report?.interfaces[0]);
  return card;
}

function deliveryDrawing(report, selected, issue, onPort) {
  const [width, height] = report.outer_size_mm;
  const [ox, oy] = report.transform.board_origin_mm;
  const [w, h] = report.board_size_mm;
  const wall = report.wall_thickness_mm || ox;
  const svg = document.createElementNS(SVGNS, "svg");
  svg.setAttribute("viewBox", [-1, -1, width + 2, height + 2].join(" "));
  svg.setAttribute("aria-label", "闭合装配俯视图，左下角为板框原点");
  function rect(ref, x, y, dx, dy, cls) {
    const shape = document.createElementNS(SVGNS, "rect");
    const hit = selected.includes(ref) || selected.includes("plug:" + ref);
    const attributes = { x, y: height - y - dy, width: dx, height: dy,
      class: cls + (hit ? (issue ? " problem" : " selected") : "") };
    for (const [name, value] of Object.entries(attributes)) shape.setAttribute(name, value);
    const title = document.createElementNS(SVGNS, "title");
    title.textContent = ref;
    shape.append(title);
    svg.append(shape);
    return shape;
  }
  rect("enclosure", 0, 0, width, height, "shell");
  rect("PCB", ox, oy, w, h, "pcb");
  for (const [ref, x, y, dx, dy] of [["left", 0, 0, wall, height], ["right", width - wall, 0, wall, height],
    ["top", 0, height - wall, width, wall], ["bottom", 0, 0, width, wall], ["lid", 0, 0, width, height],
    ["floor", 0, 0, width, height]]) {
    if (selected.includes(ref)) rect(ref, x, y, dx, dy, "panel");
  }
  for (const boss of report.bosses || []) {
    const [x, y] = boss.center_mm;
    for (const d of [boss.diameter_mm, boss.hole_mm])
      rect(boss.ref, x - d / 2, y - d / 2, d, d, d === boss.hole_mm ? "hole" : "boss").setAttribute("rx", d / 2);
  }
  for (const box of report.boxes) {
    const [x, y] = box.low, [right, top] = box.high;
    const port = report.interfaces.find(p => p.ref === box.ref);
    const shape = rect(box.ref, x, y, right - x, top - y, port ? "port" : "part " + box.layer);
    if (port) {
      shape.addEventListener("click", () => onPort(port));
      if (port.cutout_center_mm) {
        const [cx, cy] = port.cutout_center_mm;
        const span = port.cutout_width_mm || 1.6;
        const [dx, dy] = ["left", "right"].includes(port.cutout_edge) ? [wall, span] : [span, wall];
        rect("cutout:" + port.ref, cx - dx / 2, cy - dy / 2, dx, dy, "slot");
      }
      if (port.sweep_bounds_mm && (selected.includes(box.ref) || selected.includes("plug:" + box.ref))) {
        const [[ax, ay], [bx, by]] = port.sweep_bounds_mm;
        const left = Math.min(ax, 0), upper = Math.max(by, height);
        svg.setAttribute("viewBox", [left - 1, height - upper - 1,
          Math.max(width, bx) - left + 2, upper - Math.min(ay, 0) + 2].join(" "));
        rect("plug:" + box.ref, ax, ay, bx - ax, by - ay, "sweep");
      }
    }
  }
  if (issue?.position_mm) {
    const [x, y] = issue.position_mm;
    rect("问题位置", x - .65, y - .65, 1.3, 1.3, "marker");
  }
  return svg;
}

function deliveryLink(url, name, label) {
  const link = el("a", label, "btn sm");
  link.download = name;
  link.href = url + "&file=" + name;
  return link;
}

function deliveryCost(data, outputs) {
  const cost = data.cost;
  const settings = cost?.inputs || {};
  const card = deliveryCard("批次成本核算");
  const grid = el("div", undefined, "delivery-fields");
  const inputs = {};
  const amounts = { pcb_unit_cost: "制板 · 元/板", setup_cost: "开机 · 元/批", smt_point_cost: "贴片 · 元/点" };
  for (const [name, text] of Object.entries({ board_count: "板数", spare_ratio: "备料率（0.1 为 10%）", ...amounts })) {
    const label = el("label", text);
    const input = el("input");
    const count = name === "board_count";
    Object.assign(input, { type: "number", name, step: count ? 1 : "any", min: count ? 1 : 0,
      required: count || name === "spare_ratio", placeholder: "待补价",
      value: settings[name] ?? (count ? 10 : name === "spare_ratio" ? "0.10" : "") });
    inputs[name] = input;
    label.append(input);
    grid.append(label);
  }
  const components = el("details");
  const refs = el("div", undefined, "delivery-actions");
  for (const part of data.components) {
    if (part.status === "mounting_hole") continue;
    const fixed = part.status === "dnp";
    const row = check("dnp_refs", part.ref, part.ref + (part.status === "manual" ? " 手插" : ""),
      fixed || settings.dnp_refs?.includes(part.ref));
    row.querySelector("input").disabled = fixed;
    refs.append(row);
  }
  components.append(el("summary", "未装件 DNP · 勾选后不计用量和贴装点"), refs);
  const quotes = el("details");
  const quoteSource = el("select", undefined, "pane-rev");
  quoteSource.setAttribute("aria-label", "报价来源");
  quoteSource.append(new Option("手填或导入报价", ""));
  for (const id of presets.price_tables || []) quoteSource.append(new Option(id, id));
  quoteSource.hidden = quoteSource.options.length === 1;
  const editor = el("textarea");
  editor.rows = 5;
  editor.spellcheck = false;
  editor.setAttribute("aria-label", "阶梯价格表 JSON");
  editor.placeholder = JSON.stringify([{lcsc_part: "C100", source: "供应商报价", currency: "CNY",
    valid_until: "2026-12-31", tiers: [[1, "0.12"], [30, "0.08"]], moq: 25, pack_multiple: 10}], null, 2);
  if (cost?.price_table_id) {
    // Historical estimates keep their original inputs, without reusing a disabled plugin.
    if (presets.price_tables?.includes(cost.price_table_id)) {
      quoteSource.value = cost.price_table_id;
      quotes.hidden = true;
    } else {
      card.append(el("p", "原报价表已停用或卸载，请在下次核算前重新选价。", "review-note warn"));
    }
  } else if (settings.price_table?.length) editor.value = JSON.stringify(settings.price_table, null, 2);
  const file = el("input");
  Object.assign(file, { type: "file", accept: ".json,application/json" });
  file.setAttribute("aria-label", "加载本地报价文件");
  file.addEventListener("change", async () => {
    if (file.files[0]) {
      editor.value = await file.files[0].text();
      editor.dispatchEvent(new Event("input", { bubbles: true }));
    }
  });
  quotes.append(el("summary", "导入或粘贴阶梯报价"), file, el("p", "人民币报价数组，金额建议用十进制字符串。", "delivery-hint"), editor);
  quoteSource.addEventListener("change", () => { quotes.hidden = !!quoteSource.value; });
  const result = el("div", undefined, "delivery-results");
  if (cost) {
    const total = el("div", undefined, "delivery-line");
    if (cost.complete && cost.grand_total != null) {
      total.append(el("strong", "整批 ¥" + cost.grand_total), el("span", "¥" + cost.per_board + " / 板"));
    } else {
      total.append(el("strong", "已知小计 ¥" + cost.known_subtotal), el("span", "报价不完整", "review-badge warn"));
    }
    result.append(total, el("p", cost.as_of_date + " · " + cost.board_count + " 块板 · " +
      cost.smt_points + " 个贴装点", "delivery-hint"));
    const lines = cost.lines.map(line => {
      const label = el("span", line.lcsc_part);
      label.append(el("small", line.refs.join("、")));
      const price = line.unit_price != null ? el("span", "¥" + line.unit_price) : line.status === "dnp" ?
        "DNP" : deliveryBadge(line.price_status === "expired" ? "expired" : "missing");
      if (line.unit_price != null) price.append(el("small", "≥ " + line.tier_min_qty + " 只"));
      return [label, line.with_spare, line.purchase_qty ?? "—", price, line.subtotal ?? "—"];
    });
    result.append(table(["料号 / 位号", "含备料", "采购", "阶梯价", "小计"], lines));
    if (cost.missing_or_expired_parts.length || cost.missing_fees.length) {
      const warning = el("div", undefined, "review-note warn");
      for (const action of new Set(cost.lines.map(line => line.action).filter(Boolean))) {
        const names = cost.lines.filter(line => line.action === action).flatMap(line => line.refs);
        warning.append(el("p", names.join("、") + " · " + action));
      }
      if (cost.missing_fees.length) warning.append(el("p", "请补充 " + cost.missing_fees.map(k => amounts[k]).join("、")));
      result.append(warning);
    }
    result.append(el("p", cost.note, "delivery-hint"));
    if (outputs) result.append(deliveryLink(outputs, "cost.json", "导出 cost.json"));
  }
  card.append(grid, components, quoteSource, quotes, result);
  function read() {
    const params = { dnp_refs: Array.from(refs.querySelectorAll("input:checked"), n => n.value) };
    for (const [key, input] of Object.entries(inputs)) {
      if (input.value !== "") params[key] = key === "board_count" ? Number(input.value) : input.value;
    }
    if (quoteSource.value) return { ...params, price_table_id: quoteSource.value };
    try {
      params.price_table = JSON.parse(editor.value.trim() || "[]");
      if (!Array.isArray(params.price_table)) throw Error();
    } catch {
      throw Error("请提供有效的 JSON 报价数组，检查括号、引号和逗号。");
    }
    return params;
  }
  return { card, result, read };
}

function deliveryManifest(data, outputs) {
  const card = deliveryCard("制造包校验与交付清单");
  const manifest = data.delivery_manifest;
  const summary = el("div", undefined, "delivery-scopes");
  for (const [key, label] of Object.entries(deliveryScopes)) {
    const item = el("div", label);
    item.append(deliveryBadge(data.scope_status[key]));
    if (key === data.scope) item.classList.add("current");
    summary.append(item);
  }
  card.append(summary);
  if (data.integrity?.ok === false)
    card.append(el("p", "篡改或文件丢失 · " + data.integrity.tampered_files.join("、") + "，已停用下载。", "review-note bad"));
  if (!manifest) {
    card.append(el("p", "在「产物文件」页导出原生制造包，再核查当前版本。缺少文件仍可单独估算成本。", "delivery-hint"));
    return card;
  }
  const labels = {
    version_mismatch: "版本或哈希不符", missing_file: "缺少文件", missing_drill: "缺少钻孔文件",
    corrupt_zip: "压缩包损坏", bottom_mirror: "底层坐标镜像", missing_bom: "BOM 漏件",
    missing_placement: "漏贴", duplicate_ref: "重复位号", wrong_part: "错料", missing_readback: "无 PCB 回读",
    format_unverified: "缺少零错误格式校验证据", netlist_unverified: "网表未确认一致", electrical_unverified: "电气核查未通过",
    routing_unverified: "布线或 DRC 未通过", incomplete_step: "装配 STEP 覆盖不足",
    assembly_unverified: "整机装配未通过", candidate_not_accepted: "候选未接受",
    position_mismatch: "贴装坐标不符", angle_mismatch: "贴装角度不符", wrong_layer: "板面不符",
    invalid_pnp_frame: "贴装坐标系无效", board_only: "仅含板体", unverified: "未确认模型覆盖",
    missing_top_copper: "缺少顶层铜", missing_bottom_copper: "缺少底层铜",
    missing_top_mask: "缺少顶层阻焊", missing_bottom_mask: "缺少底层阻焊",
    unexpected_placement: "存在不应贴装的位号", unexpected_ref: "多余位号", unreadable_table: "无法解析清单",
    outline_size_mismatch: "板框尺寸不符", missing_outline: "缺少板框",
  };
  for (const issue of manifest.issues) {
    const row = [deliveryScopes[issue.scope], issue.filename, issue.ref, labels[issue.code] ||
      deliveryStates[issue.code] || issue.code, labels[issue.detail] || deliveryStates[issue.detail] || issue.detail].filter(Boolean);
    card.append(el("p", row.join(" · "), "delivery-alert"));
  }
  const rows = manifest.files.map(file => {
    const label = el("span", file.filename);
    label.append(el("small", (file.required_for_scope ? "必需" : "附加") + (file.source_rev ? " · v" + file.source_rev : "")));
    const hash = el("details", undefined, "delivery-hash");
    if (file.sha256) hash.append(el("summary", file.sha256.slice(0, 10) + "…"), el("code", file.sha256));
    return [label, file.sha256 ? hash : "—", deliveryBadge(file.status)];
  });
  card.append(table(["文件", "SHA-256", "状态"], rows));
  if (manifest.placement.checks?.length) {
    const detail = el("details");
    const modes = { dnp: "未装", manual: "手插", mounting_hole: "安装孔", fitted: "贴片" };
    const checks = manifest.placement.checks.map(item => [item.ref, modes[item.assembly],
      item.deviation_mm?.toFixed(3) ?? "—", item.angle_error_deg?.toFixed(2) ?? "—"]);
    detail.append(el("summary", "逐位号核查与豁免"), table(["位号", "装配", "偏差 mm", "角差 °"], checks));
    card.append(detail);
  }
  if (outputs) card.append(deliveryLink(outputs, "delivery_manifest.json", "下载 delivery_manifest.json"));
  return card;
}

/* v0.21 • selected RC branch, local measurements only */
function simulationContent(rev) {
  const root = el("section", undefined, "simulation-view");
  root.setAttribute("aria-labelledby", "pane-tab-simulation");
  const url = "/api/runs/" + encodeURIComponent(session.id) + "/simulation";
  const head = el("div", undefined, "sim-bar");
  const history = el("select", undefined, "pane-rev");
  history.setAttribute("aria-label", "本版仿真任务");
  head.append(el("strong", "单极点 RC 低通"), history);
  const setup = el("details", undefined, "sim-setup");
  const output = el("div", undefined, "sim-output");
  output.setAttribute("aria-live", "polite");
  root.append(head, setup, output);
  output.append(el("p", "正在读取本版任务…", "pane-note"));
  const jobs = [];
  const form = el("form", undefined, "sim-form");
  const fields = {};
  function field(name, title, value, numeric = false) {
    const label = el("label", title);
    const input = el("input");
    input.name = name;
    if (numeric) Object.assign(input, { type: "number", step: "any", min: "0" });
    input.value = value;
    fields[name] = input;
    label.append(input);
    form.append(label);
    return input;
  }
  const branches = el("select");
  branches.setAttribute("aria-label", "选择 RC 支路");
  const peers = el("div", undefined, "sim-peers");
  form.append(branches, peers);
  field("refs", "所选位号", "R1, C1");
  field("locked_refs", "锁定位号", "C1");
  field("input_net", "输入网", "IN");
  field("output_net", "输出网", "OUT");
  field("ground_net", "参考地", "GND");
  field("load_ohm", "纯阻负载 (Ω)", "", true).placeholder = "留空为空载";
  field("target_hz", "目标频率 (Hz)", 100, true).placeholder = "留空仅测量";
  field("nominal_pct", "标称要求 (±%)", 1, true);
  field("candidates", "电阻候选 (E24)", "15k, 16k, 18k");
  field("capacitor_candidates", "电容候选 (E24)", "").placeholder = "留空保持原值";
  field("r_tol_pct", "R 容差 (±%)", 1, true);
  field("c_tol_pct", "C 容差 (±%)", 5, true);
  field("tolerance_pct", "全容差要求 (±%)", 3, true);
  field("stop_hz", "扫频上限 (Hz)", 100000, true);
  const confirm = check("load_confirmed", "yes", "已确认输出空载或上述等效纯阻负载", false);
  const load = confirm.querySelector("input");
  load.required = true;
  const run = btn("运行仿真", "btn primary sm");
  run.type = "submit";
  const actions = el("div", undefined, "sim-bar");
  actions.append(confirm, run);
  form.append(actions);
  const summary = el("summary", "子电路与参数");
  setup.append(summary, form);
  let options = [];
  function selectBranch() {
    const b = options[branches.selectedIndex];
    if (!b) return;
    fields.refs.value = b.r_ref + ", " + b.c_ref;
    fields.locked_refs.value = b.c_ref;
    for (const k of ["input_net", "output_net", "ground_net"]) fields[k].value = b[k];
    fields.load_ohm.value = "";
    const terminals = nodes => nodes.map(pair => pair.join(".")).join("、");
    peers.textContent = "输入端 " + (terminals(b.external_input) || b.input_net) +
      " · 输出外接 " + (terminals(b.external_load) || "无") + " · 请核对负载";
    load.checked = false;
  }
  branches.addEventListener("change", selectBranch);
  for (const key of ["refs", "input_net", "output_net", "ground_net", "load_ohm"]) {
    fields[key].addEventListener("input", () => {
      load.checked = false;
      peers.textContent = "已手动调整边界，请重新确认输出负载。";
    });
  }
  const statuses = { ok: "已完成", not_run: "未运行", timeout: "运行超时", failed: "失败",
    out_of_range: "量程不足", stale: "已失效" };
  function show(job) {
    output.replaceChildren();
    if (!job) return;
    const request = job.request;
    if (request) {
      const idx = options.findIndex(o => request.refs.includes(o.r_ref) && request.refs.includes(o.c_ref));
      branches.selectedIndex = idx;
      if (idx >= 0) selectBranch();
      for (const [key, input] of Object.entries(fields)) {
        const v = key === "stop_hz" ? request.sweep.stop_hz : request[key];
        input.value = Array.isArray(v) ? v.join(", ") : v ?? "";
      }
      load.checked = false;
    }
    setup.open = job.status !== "ok";
    summary.textContent = "子电路与参数" + (job.spec ? " · " + job.spec.r_ref + " / " + job.spec.c_ref : "");
    const status = el("div", undefined, "sim-bar");
    status.append(badge(statuses[job.status] || "未知", job.status === "ok" ? "ok" : "bad"),
      el("span", job.engine_info?.version?.split(" : ")[0] || "ngspice"));
    if (job.result_url) status.append(simDownload("结果 JSON", job.result_url));
    output.append(status);
    if (job.status !== "ok") {
      output.append(el("p", job.error || "任务没有可用数据。", "review-note bad"));
      setup.before(output);
      return;
    }
    setup.after(output);
    const m = job.metrics, b = job.spec;
    const line = el("div", undefined, "sim-reading");
    line.append(el("strong", b.input_net + " → " + b.output_net),
      el("span", b.r_ref + " " + simValue(b.r_ohm, "Ω") + " · " + b.c_ref + " " + simValue(b.c_f, "F")),
      el("span", b.load_ohm === null ? "空载" : "负载 " + simValue(b.load_ohm, "Ω")));
    output.append(line);
    if (job.assessment) {
      const a = job.assessment;
      const verdict = el("div", undefined, "sim-bar");
      verdict.append(el("span", "目标 " + request.target_hz + " Hz"), simPass("标称", a.nominal_pass),
        simPass("全容差", a.tolerance_pass), el("span", simRange(a)));
      output.append(verdict);
    }
    output.append(simChart(job.ac_curve, m, true, job.csv_links.ac_curve),
      simChart(job.tran_curve, m, false, job.csv_links.tran_curve));
    if (job.candidates.length) output.append(simCandidates(job, rev));
    for (const row of job.excluded || []) {
      output.append(el("p", "已剔除 " + simValue(row.r_ohm, "Ω") + " / " + simValue(row.c_f, "F") +
        " · " + row.reason, "pane-note"));
    }
    if (job.message) output.append(el("p", job.message, "review-note warn"));
  }
  function refresh() {
    history.hidden = !jobs.length;
    history.replaceChildren(...jobs.map((job, i) => {
      const date = new Date(Number(job.job_id.slice(0, 13)));
      return new Option(date.toLocaleString() + " · " + statuses[job.status], String(i));
    }));
    show(jobs[0]);
  }
  history.addEventListener("change", () => show(jobs[history.selectedIndex]));
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const body = { rev: rev.rev, load_confirmed: load.checked };
    for (const [k, input] of Object.entries(fields)) {
      const value = input.value.trim();
      if (["refs", "locked_refs", "candidates", "capacitor_candidates"].includes(k))
        body[k] = value.split(/[,，]/).map(s => s.trim()).filter(Boolean);
      else body[k] = input.type === "number" ? (value ? Number(value) : null) : value;
    }
    if (body.target_hz === null) {
      body.candidates = [];
      body.capacitor_candidates = [];
    }
    body.sweep = { stop_hz: body.stop_hz };
    delete body.stop_hz;
    history.disabled = run.disabled = true;
    history.selectedIndex = -1;
    paneStatus("");
    setup.before(output);
    output.replaceChildren(el("p", "正在运行本地 ngspice…", "review-note"));
    try {
      const job = await api(url + "/run", "POST", body);
      if (!root.isConnected || job.rev !== rev.rev) return;
      jobs.unshift(job);
      refresh();
      root.scrollIntoView({ block: "start" });
    } catch (err) {
      output.replaceChildren(el("p", err.message, "review-note bad"));
    } finally {
      history.disabled = run.disabled = false;
    }
  });
  async function loadJobs() {
    try {
      const data = await api(url + "?rev=" + rev.rev);
      if (!root.isConnected || data.rev !== rev.rev) return;
      options = data.subcircuits;
      branches.append(...options.map((b, i) => new Option(b.input_net + " → " + b.r_ref + " → " +
        b.output_net + " → " + b.c_ref + " → " + b.ground_net, String(i))));
      branches.hidden = !options.length;
      if (options.length) selectBranch();
      else peers.textContent = "未发现匹配支路。请手动指定，或用离线示例生成「RC 低通」。";
      jobs.push(...data.jobs);
      setup.open = !jobs.length;
      refresh();
    } catch (err) {
      output.replaceChildren(el("p", err.message, "review-note bad"));
    }
  }
  void loadJobs();
  return root;
}

function simDownload(text, href) {
  const link = el("a", text, "btn sm ghost");
  link.href = href;
  link.download = "";
  return link;
}
function simValue(value, unit) {
  const scales = unit === "Ω" ? [[1e6, "M"], [1e3, "k"], [1, ""]] :
    [[1, ""], [1e-3, "m"], [1e-6, "µ"], [1e-9, "n"], [1e-12, "p"]];
  const [scale, prefix] = scales.find(([s]) => value >= s) || scales.at(-1);
  return Number((value / scale).toPrecision(5)) + " " + prefix + unit;
}
function simPass(label, ok) {
  return badge(label + (ok ? "通过" : "未通过"), ok ? "ok" : "bad");
}
function simRange(a) {
  return a.min_hz.toFixed(2) + "–" + a.max_hz.toFixed(2) + " Hz";
}

function simCandidates(job, rev) {
  const panel = el("section", undefined, "sim-candidates");
  const request = job.request;
  panel.append(el("strong", "标准阻容筛选 · " + request.target_hz + " Hz"),
    el("p", "标称 ±" + request.nominal_pct + "% · 全容差 ±" + request.tolerance_pct +
      "%（R ±" + request.r_tol_pct + "%，C ±" + request.c_tol_pct + "%）", "pane-note"));
  const table = el("table", undefined, "sim-table");
  const header = table.createTHead().insertRow();
  for (const column of ["候选值", "截止频率", "绝对 / 相对误差", "标称通过", "全容差范围与通过", "选择依据"])
    header.append(el("th", column));
  const body = table.createTBody();
  const apply = btn("确认并创建改板候选 (v0.19)", "btn sm primary");
  const cancel = btn("取消", "btn sm");
  const note = el("p", undefined, "pane-note");
  const current = session.accepted_revision === rev.rev;
  let selected = null;
  function select(index) {
    selected = index;
    for (const [i, row] of Array.from(body.rows).entries()) {
      row.classList.toggle("selected", index === i);
      row.querySelector("input").checked = index === i;
    }
    apply.disabled = cancel.disabled = index === null;
    if (!current) note.textContent = "仅正式基准可创建调参候选。";
    else if (index === null) note.textContent = "请选择一项单器件改动。";
    else {
      const row = job.candidates[index];
      note.textContent = "仅改 " + Object.keys(row.changes)[0] + "，其余器件锁定。截止频率 " +
        row.before.cutoff_hz.toFixed(2) + " → " + row.after.cutoff_hz.toFixed(2) + " Hz";
    }
  }
  job.candidates.forEach((row, index) => {
    const tr = body.insertRow();
    const radio = el("input");
    radio.type = "radio";
    radio.name = "simulation-candidate";
    const name = simValue(row.r_ohm, "Ω") + " / " + simValue(row.c_f, "F");
    radio.setAttribute("aria-label", name);
    radio.disabled = !current || Object.keys(row.changes).length !== 1;
    radio.addEventListener("change", () => select(index));
    const label = el("label");
    label.append(radio, name);
    tr.insertCell().append(label);
    tr.insertCell().textContent = row.cutoff_hz.toFixed(2) + " Hz";
    tr.insertCell().textContent = row.abs_error_hz.toFixed(2) + " Hz / " + row.rel_error_pct.toFixed(2) + "%";
    tr.insertCell().append(simPass("标称", row.nominal_pass));
    tr.insertCell().append(el("div", simRange(row)), simPass("全容差", row.tolerance_pass));
    tr.insertCell().textContent = row.recommended ? "标称首选" : row.reason;
    if (row.recommended && !radio.disabled) selected = index;
  });
  select(selected);
  cancel.addEventListener("click", () => {
    select(null);
    note.textContent = "已取消调参，原版未变化。";
  });
  apply.addEventListener("click", async () => {
    if (selected === null || deciding || runningJobs.has(sessionId)) return;
    const index = selected, row = job.candidates[index];
    const ok = await confirmDialog("创建调参候选", note.textContent +
      "。标称" + (row.nominal_pass ? "通过" : "未通过") + "，全容差" +
      (row.tolerance_pass ? "通过" : "未通过") + "。保留原版，在新候选上复验。", "确认创建");
    if (!ok || !panel.isConnected) return;
    apply.disabled = true;
    try {
      await reviewAction("/simulation/apply", { rev: rev.rev, job_id: job.job_id,
        candidate_index: index, confirmed: true }, null, "已创建改板候选并复验，请查看改版对照。");
    } finally {
      apply.disabled = selected === null;
    }
  });
  const actions = el("div", undefined, "sim-actions");
  actions.append(cancel, apply);
  panel.append(table, note, actions);
  return panel;
}

function simChart(rows, m, ac, link) {
  const figure = el("figure", undefined, "sim-chart");
  const head = el("figcaption", undefined, "sim-bar");
  const title = ac ? "幅频特性" : "阶跃响应";
  const label = ac ? "−3 dB · " + m.cutoff_hz.toFixed(2) + " Hz" : "63.2% · τ " +
    (m.tau_s * 1000).toFixed(3) + " ms";
  head.append(el("strong", title), el("span", label),
    simDownload(ac ? "下载 AC CSV" : "下载瞬态 CSV", link));
  const readout = el("output");
  const hint = ac ? "对数频率轴 · 移动指针或按左右键读数" :
    "虚线输入 · 实线输出 · 1 ms 时 " + m.v_at_1ms.toFixed(4) + " V";
  readout.textContent = hint;
  function shape(tag, attrs, text) {
    const node = document.createElementNS(SVGNS, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (text !== undefined) node.textContent = text;
    return node;
  }
  const svg = shape("svg", { viewBox: "0 0 460 209", tabindex: 0, role: "img",
    "aria-label": title + "，" + label + "。左右键查看采样值。" });
  const xValue = r => ac ? Math.log10(r.freq_hz) : r.time_s * 1000;
  const yValue = r => ac ? r.mag_db : r.v_out_v;
  const x0 = ac ? xValue(rows[0]) : 0, x1 = xValue(rows.at(-1));
  const y0 = ac ? Math.floor(Math.min(...rows.map(yValue)) / 10) * 10 : 0;
  const y1 = ac ? Math.ceil(Math.max(...rows.map(yValue)) / 10) * 10 :
    Math.max(...rows.map(r => Math.max(r.v_in_v, r.v_out_v)));
  const x = v => 51 + (v - x0) / (x1 - x0) * 389;
  const y = v => 23 + (y1 - v) / (y1 - y0) * 149;
  const compact = v => String(Number(v.toPrecision(3)));
  const ticks = ac ? Math.min(5, Math.ceil(x1 - x0)) : 5;
  for (let i = 0; i <= ticks; i++) {
    const v = x0 + (x1 - x0) * (i / ticks);
    const f = ac ? 10 ** v : v;
    svg.append(shape("line", { x1: x(v), x2: x(v), y1: 23, y2: 172 }),
      shape("text", { x: x(v), y: 189, "text-anchor": "middle" },
        f >= 1000 ? compact(f / 1000) + "k" : compact(f)));
  }
  for (let i = 0; i <= 4; i++) {
    const v = y0 + (y1 - y0) * i / 4;
    svg.append(shape("line", { x1: 51, x2: 440, y1: y(v), y2: y(v) }),
      shape("text", { x: 43, y: y(v) + 4, "text-anchor": "end" }, compact(v)));
  }
  svg.append(shape("text", { x: 4, y: 13 }, ac ? "增益 dB" : "电压 V"),
    shape("text", { x: 245, y: 206, "text-anchor": "middle" }, ac ? "频率 Hz" : "时间 ms"));
  function trace(value, cls) {
    const points = rows.map(r => x(xValue(r)).toFixed(3) + "," + y(value(r)).toFixed(3));
    svg.append(shape("polyline", { class: cls, points: points.join(" "), fill: "none" }));
  }
  if (!ac) trace(r => r.v_in_v, "sim-input");
  trace(yValue, "sim-trace");
  const cx = x(ac ? Math.log10(m.cutoff_hz) : (m.step_start_s + m.tau_s) * 1000);
  const cy = y(ac ? m.cutoff_db : m.tau_v);
  svg.append(shape("line", { x1: cx, x2: cx, y1: cy, y2: 172, "stroke-dasharray": "4 3", class: "sim-mark" }),
    shape("circle", { cx, cy, r: 4.5, class: "sim-point" }),
    shape("text", { x: cx + (cx > 170 ? -9 : 9), y: cy + (cx > 170 && !ac && cy > 54 ? -12 : 25),
      class: "sim-label", "text-anchor": cx > 170 ? "end" : "start" }, label));
  const cursor = shape("circle", { r: 4, visibility: "hidden" });
  svg.append(cursor);
  let index = rows.findIndex(r => x(xValue(r)) >= cx);
  function inspect(i) {
    index = Math.max(0, Math.min(i, rows.length - 1));
    const r = rows[index];
    cursor.setAttribute("cx", x(xValue(r)));
    cursor.setAttribute("cy", y(yValue(r)));
    cursor.setAttribute("visibility", "visible");
    readout.textContent = ac ? compact(r.freq_hz) + " Hz · " + r.mag_db.toFixed(3) + " dB · " +
      r.phase_deg.toFixed(2) + "°" : (r.time_s * 1000).toFixed(4) + " ms · 输入 " +
      r.v_in_v.toFixed(3) + " V · 输出 " + r.v_out_v.toFixed(4) + " V";
  }
  svg.addEventListener("pointermove", e => {
    const px = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse()).x;
    let lo = 0, hi = rows.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (x(xValue(rows[mid])) < px) lo = mid + 1;
      else hi = mid;
    }
    inspect(lo && px - x(xValue(rows[lo-1])) < x(xValue(rows[lo])) - px ? lo - 1 : lo);
  });
  svg.addEventListener("keydown", e => {
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      inspect(index + (e.key === "ArrowLeft" ? -1 : 1));
    }
  });
  svg.addEventListener("pointerleave", () => {
    cursor.setAttribute("visibility", "hidden");
    readout.textContent = hint;
  });
  figure.append(head, svg, readout);
  return figure;
}

/* v0.20 • read-only preview until an explicit generation or build request. */
function firmwareContent(rev) {
  const root = el("section", undefined, "firmware-view");
  root.setAttribute("aria-labelledby", "pane-tab-firmware");
  const url = "/api/runs/" + encodeURIComponent(session.id) + "/firmware";
  async function loadFirmware(build = null) {
    root.setAttribute("aria-busy", "true");
    const progress = build === null ? "正在核对引脚…" : build ? "正在生成并构建…" : "正在生成源码…";
    root.replaceChildren(el("p", progress, "pane-empty"));
    try {
      const data = build === null
        ? await api(url + "?rev=" + rev.rev)
        : await api(url + "/generate", "POST", { rev: rev.rev, build });
      if (!root.isConnected || data.rev !== rev.rev) return;
      renderFirmware(root, data, loadFirmware, build !== null, url);
    } catch (err) {
      const retry = btn("重新核对", "btn sm");
      retry.addEventListener("click", () => loadFirmware());
      root.replaceChildren(el("p", err.message, "review-note bad"), retry);
    } finally {
      root.removeAttribute("aria-busy");
    }
  }
  loadFirmware();
  return root;
}
function firmwareStatus(data) {
  const { build, pcb_sync_status } = data;
  const group = el("div", undefined, "firmware-status");
  group.setAttribute("role", "status");
  const card = (label, field, lines) => {
    const box = el("section");
    box.dataset.status = field;
    box.append(el("h4", label));
    for (const [text, tone] of lines) box.append(el("span", text, "review-badge " + tone));
    group.append(box);
  };
  const mapping = { valid: ["映射有效", "ok"], stale: ["旧构建已过期", "warn"], conflict: ["引脚冲突", "bad"] };
  const pads = { verified: ["焊盘一致", "ok"], not_verified: ["焊盘未核实", "warn"], mismatch: ["焊盘不一致", "bad"] };
  const compile = { not_run: ["未运行", ""], passed: ["编译通过", "ok"], failed: ["编译失败", "bad"] };
  const observed = (label, status) => {
    const [name, tone] = { not_verified: ["未验证", ""], passed: ["通过", "ok"], failed: ["失败", "bad"] }[status];
    return [label + name, tone];
  };
  card("映射与焊盘同步", "mapping", [mapping[build.mapping_status], pads[pcb_sync_status]]);
  card("固件编译 (Arm GCC)", "compile", [compile[build.compile_status]]);
  card("台架通信与实板运行", "bench", [
    observed("通信", build.bench_comm_status), observed("实板", build.hardware_run_status),
  ]);
  return group;
}
function firmwareMapping(data) {
  const panel = el("div", undefined, "firmware-mapping");
  const bar = el("div", undefined, "firmware-bar");
  const label = el("strong", "点击信号行定位两端", "mono");
  label.setAttribute("aria-live", "polite");
  const host = el("div", undefined, "diff-svg-host firmware-svg");
  const note = el("p", "", "diff-line");
  const toggles = el("div", undefined, "diff-seg");
  bar.append(label, toggles);
  const wrap = el("div", undefined, "tablewrap");
  const table = el("table", undefined, "firmware-table");
  table.setAttribute("aria-label", "引脚映射");
  const head = table.createTHead().insertRow();
  for (const title of ["信号", "MCU 实体脚", "端口/复用", "对端端点", "手册依据", "状态"])
    head.append(el("th", title));
  const body = table.createTBody();
  let selected = null, svg = null, view = null;
  function highlightSignal() {
    const peers = selected ? selected.peer_endpoints : [];
    const refs = selected ? [selected.mcu_ref, ...peers.map((peer) => peer.split(".")[0])] : [];
    label.textContent = selected
      ? selected.mcu_ref + "." + selected.physical_pin + " ↔ " + (peers.join("、") || "无对端")
      : "点击信号行定位两端";
    if (!svg) return;
    const { missing } = highlightRefs(svg, [...new Set(refs)]);
    note.textContent = missing.length ? "图中未找到 " + missing.join("、") : "";
    note.hidden = !missing.length;
  }
  async function showPreview(key) {
    const url = data.previews[key];
    view = key;
    svg = null;
    note.hidden = true;
    for (const b of toggles.children) {
      b.classList.toggle("on", b.dataset.view === key);
      b.setAttribute("aria-pressed", String(b.dataset.view === key));
    }
    host.replaceChildren(el("p", "正在加载图纸…", "diff-line"));
    try {
      const text = await fetchDiffSvg(url);
      if (!panel.isConnected || view !== key) return;
      svg = safeSvg(text, "firmware-" + data.rev + "-" + key);
      if (!svg) throw Error("无法安全显示此预览");
      host.replaceChildren(svg);
      applyCssomStyles(svg);
      highlightSignal();
    } catch (err) {
      if (view === key) host.replaceChildren(el("p", err.message, "diff-line"));
    }
  }
  for (const [key, title] of [["sch_preview", "原理图"], ["pcb_preview", "PCB"]]) {
    if (!data.previews[key]) continue;
    const button = btn(title, "diff-seg-btn");
    button.dataset.view = key;
    button.addEventListener("click", () => showPreview(key));
    toggles.append(button);
  }
  if (toggles.firstChild) showPreview(toggles.firstChild.dataset.view);
  else host.append(el("p", "此版本没有可定位的图纸", "diff-line"));
  const rows = [...data.pinmap.mappings].sort((a, b) => Number(a.reserved) - Number(b.reserved));
  for (const m of rows) {
    const tr = body.insertRow();
    const endpoint = m.mcu_ref + "." + m.physical_pin;
    const hit = data.pinmap.errors.some((e) => e.endpoint === endpoint || m.peer_endpoints.includes(e.endpoint));
    const button = btn(m.signal, "firmware-signal");
    button.setAttribute("aria-pressed", "false");
    tr.insertCell().append(button);
    tr.insertCell().textContent = endpoint;
    const port = tr.insertCell();
    port.append(m.port_pin + (m.alternate_function ? " / " + m.alternate_function : ""), el("small", m.function));
    tr.insertCell().textContent = m.peer_endpoints.join("、") || "—";
    tr.insertCell().textContent = m.source;
    const state = hit ? "冲突" : m.reserved ? "保留" : m.confidence === "snapshot_only" ? "快照" : "已核对";
    tr.insertCell().append(el("span", state, "review-badge " + (hit ? "bad" : m.reserved ? "" : "accent")));
    tr.addEventListener("click", () => {
      selected = selected === m ? null : m;
      for (const row of body.rows) {
        const active = row === tr && !!selected;
        row.classList.toggle("selected", active);
        row.querySelector("button").setAttribute("aria-pressed", String(active));
      }
      highlightSignal();
      if (selected) bar.scrollIntoView({ block: "nearest" });
    });
  }
  wrap.append(table);
  panel.append(bar, host, note, wrap);
  return panel;
}
function observationForm(data, url, load) {
  const details = el("details", undefined, "firmware-detail");
  const form = el("form", undefined, "firmware-observation");
  const field = (name, input) => {
    const label = el("label", name);
    label.append(input);
    form.append(label);
    return input;
  };
  const result = (label, yes, no) => {
    const select = field(label, el("select"));
    select.append(new Option("未验证", ""), new Option(yes, "yes"), new Option(no, "no"));
    return select;
  };
  const board = field("板号", el("input"));
  board.required = true;
  board.maxLength = 100;
  const addr = field("I2C 地址（十六进制）", el("input"));
  addr.placeholder = "0x42";
  addr.pattern = "(0[xX])?[0-7]?[0-9A-Fa-f]";
  const ack = result("台架通信", "ACK", "NACK");
  ack.addEventListener("change", () => { addr.required = !!ack.value; });
  const run = result("实板运行", "通过", "失败");
  const note = field("观测结果", el("textarea"));
  note.required = true;
  note.maxLength = 4096;
  const save = btn("保存观测记录", "btn sm");
  save.type = "submit";
  const error = el("p", "", "diff-line");
  error.setAttribute("role", "alert");
  form.append(save, error);
  details.append(el("summary", "手动记录本次构建的台架与实板观测"), form);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    save.disabled = true;
    const flag = (select) => select.value ? select.value === "yes" : null;
    try {
      await api(url + "/observation", "POST", {
        rev: data.rev, pinmap_hash: data.pinmap.pinmap_hash, elf_sha256: data.build.artifacts.elf.sha256,
        evidence: { board_id: board.value.trim(), address: addr.value ? parseInt(addr.value, 16) : null,
          ack: flag(ack), observation: note.value.trim(), hardware_passed: flag(run) },
      });
      if (details.isConnected) await load();
    } catch (err) {
      error.textContent = err.message;
      save.disabled = false;
    }
  });
  return details;
}
function renderFirmware(root, data, load, generated, url) {
  const { pinmap, build } = data;
  root.replaceChildren();
  if (data.status !== "supported") {
    const reason = data.status === "not_applicable" ? "此工程没有 MCU。" : "不支持该型号或封装。";
    root.append(el("h3", reason), el("p", "当前仅支持 STM32F030F4P6（TSSOP-20）的 GPIO 输出与 I2C1。", "diff-line"));
    for (const issue of pinmap.errors) root.append(el("p", issue.message, "review-note warn"));
    return;
  }
  root.append(firmwareStatus(data));
  const bar = el("div", undefined, "firmware-bar");
  bar.append(el("strong", pinmap.mcu_ref + " · " + pinmap.part + " · " + pinmap.package, "mono"));
  const actions = el("div", undefined, "review-line");
  const generate = btn("生成源码", "btn sm");
  const compile = btn(build.stale ? "重新生成并构建" : "生成并构建", "btn primary sm");
  generate.disabled = compile.disabled = !pinmap.can_generate;
  generate.addEventListener("click", () => load(false));
  compile.addEventListener("click", () => load(true));
  actions.append(generate);
  if (build.stale) {
    const banner = el("div", undefined, "firmware-stale review-note warn");
    banner.setAttribute("role", "alert");
    banner.append(el("strong", "旧构建已过期"));
    for (const reason of build.stale_reasons) banner.append(el("p", reason, "mono"));
    banner.append(compile);
    root.append(banner);
  } else actions.append(compile);
  bar.append(actions);
  root.append(bar);
  if (!pinmap.pcb_verified && data.pcb_sync_status !== "mismatch")
    root.append(el("p", "缺少完整 PCB 回读，仅供预览与试编译。", "diff-line"));
  if (pinmap.unrouted_pairs.length) {
    const warning = el("details", undefined, "firmware-detail");
    warning.append(el("summary", "PCB 有 " + pinmap.unrouted_pairs.length + " 对焊盘未布通，暂不可交付"));
    for (const [net, a, b] of pinmap.unrouted_pairs)
      warning.append(el("p", net + " · " + a + " ↔ " + b, "diff-line mono"));
    root.append(warning);
  }
  if (pinmap.errors.length) {
    const errors = el("div", undefined, "review-note bad");
    errors.append(el("strong", "核对未通过，已阻止生成"));
    for (const issue of pinmap.errors) errors.append(el("p", issue.message));
    root.append(errors);
  }
  if (generated && pinmap.can_generate) {
    const names = data.source_changes.map((c) => c.file);
    const diff = el("details", undefined, "firmware-detail");
    diff.append(el("summary", names.length ? "已更新 " + names.length + " 个源码文件" : "生成源码没有变化"));
    for (const name of names) diff.append(el("p", name, "diff-line mono"));
    root.append(diff);
  }
  if (build.observation) {
    const o = build.observation;
    const address = o.address == null ? "" : " · 0x" + o.address.toString(16).padStart(2, "0");
    const ack = o.ack === null ? "" : o.ack ? " ACK" : " NACK";
    root.append(el("p", o.board_id + address + ack + " · " + o.observation, "diff-line"));
  }
  if (!build.compiler_version)
    root.append(el("p", "未检测到 arm-none-eabi-gcc。安装 Arm GNU Toolchain 后，设置 ARM_GCC_PATH 指向编译器或将 bin 加入 PATH。", "review-note warn"));
  if (pinmap.mappings.length) root.append(firmwareMapping(data));
  const fold = (title, text, open = false) => {
    const details = el("details", undefined, "firmware-detail");
    details.open = open;
    details.append(el("summary", title), el("pre", text));
    root.append(details);
  };
  const lines = [build.compiler_version || "Arm GCC 不可用", "退出码 " + (build.exit_code ?? "—")];
  for (const d of build.diagnostics) lines.push([d.file, d.line, d.message].filter(Boolean).join(":"));
  if (data.build_log) lines.push(data.build_log);
  for (const file of Object.values(build.artifacts)) lines.push(file.path + " · SHA-256 " + file.sha256);
  fold("构建日志", lines.join("\n"), build.compile_status === "failed");
  if (build.compile_status === "passed") root.append(observationForm(data, url, load));
  for (const name of ["board_pins.h", "board_init.c"]) {
    if (data.sources[name]) fold("源码预览 · " + name, data.sources[name]);
  }
  root.append(el("p", data.output_dir, "diff-line mono"));
}

/* v0.19 • one confirmed scope per request. Editing the input invalidates its preview. */
let planPreview = null, previewSeq = 0;
const categories = { must_do: "必须做到", must_not_change: "不允许改变", allowed_side_effect: "允许联动" };
const edges = { right: "右侧", left: "左侧", top: "上侧", bottom: "下侧" };
function scopeLabel(rule) {
  const p = rule.params, ref = rule.target;
  const labels = {
    edge_position: ref + " 移至" + edges[p.edge],
    cutout_edge: ref + " 侧孔同步至" + edges[p.edge],
    no_added_components: "禁止新增器件",
    no_removed_components: "禁止删除器件",
    preserve_board_size: "保持板框尺寸",
    preserve_endpoints: "保持原有网络端点",
    move_test_out: "仅改接 TEST_OUT · " + p.from_port + " → " + p.to_port,
    board_size_target: "板框 " + p.width_mm + " × " + p.height_mm + " mm",
    allow_added_component: "仅新增 " + ref + " · " + Object.values(p.pins || {}).join(" / ") +
      (p.require_cutout ? "，同步开孔" : ""),
    lock_component_pose: "锁定 " + ref + " · (" + p.x_mm + ", " + p.y_mm + ") mm · " +
      p.rotation_deg + "° · " + (p.layer === "top" ? "顶层" : "底层"),
  };
  return labels[rule.kind] || rule.kind;
}
function clearPlan() {
  previewSeq++;
  planPreview = null;
  $("change-plan").hidden = true;
  $("plan-preview").setAttribute("aria-expanded", "false");
  $("plan-generate").disabled = true;
}
async function previewPlan(policy = "notify_on_move") {
  const sid = sessionId, instruction = chatText.value.trim(), include = enclosureUse;
  if (!instruction || !sid || runningJobs.has(sid) || chatMode !== "revise") return;
  if (!session.accepted_revision) {
    setPaneOpen(true);
    paneStatus(session.needs_baseline_selection ? "请先设定历史基准。" : "暂无可用基准，请先完成首版设计。", "warn");
    return;
  }
  const seq = ++previewSeq;
  planPreview = null;
  $("plan-generate").disabled = true;
  $("plan-preview").setAttribute("aria-expanded", "true");
  $("change-plan").hidden = false;
  $("plan-base").textContent = "正在核对改板范围…";
  $("plan-rules").replaceChildren();
  $("plan-conflicts").hidden = true;
  try {
    const data = await api("/api/runs/" + encodeURIComponent(sid) + "/change-plan/preview", "POST", {
      instruction, other_parts_policy: policy, include_enclosure: include,
    });
    if (seq !== previewSeq || sid !== sessionId || instruction !== chatText.value.trim() || include !== enclosureUse) return;
    planPreview = { ...data, sid, instruction, include };
    $("plan-base").textContent = "基于已接受版本 v" + data.base_rev + " · " + data.base_hash.slice(0, 8);
    for (const kind of ["must_do", "must_not_change"]) {
      const row = el("div", undefined, "plan-rule-row");
      row.append(el("strong", categories[kind]));
      const pills = el("div", undefined, "review-line");
      for (const rule of data.plan.rules.filter((r) => r.category === kind)) {
        pills.append(el("span", scopeLabel(rule), "plan-chip"));
      }
      if (pills.childElementCount) {
        row.append(pills);
        $("plan-rules").append(row);
      }
    }
    for (const radio of document.querySelectorAll('[name="other-parts"]')) {
      radio.checked = radio.value === data.plan.other_parts_policy;
    }
    const conflicts = data.conflicts || [];
    $("plan-conflicts").replaceChildren(el("strong", "矛盾待澄清"), ...conflicts.map((c) => el("p", c.message)));
    $("plan-conflicts").hidden = !conflicts.length;
    $("plan-generate").disabled = conflicts.length > 0;
  } catch (err) {
    if (seq !== previewSeq) return;
    $("plan-base").textContent = "未能确认范围";
    $("plan-conflicts").textContent = err.message;
    $("plan-conflicts").hidden = false;
  }
}
$("plan-preview").addEventListener("click", () => previewPlan());
$("plan-edit").addEventListener("click", () => { clearPlan(); chatText.focus(); });
$("plan-cancel").addEventListener("click", () => { clearPlan(); chatText.focus(); });
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || $("change-plan").hidden || document.querySelector("dialog[open]")) return;
  const scope = e.target instanceof Node && ($("change-plan").contains(e.target) || chatForm.contains(e.target));
  if (!scope) return;
  clearPlan();
  chatText.focus();
});
$("plan-generate").addEventListener("click", () => submitChat(planPreview));
document.querySelectorAll('[name="other-parts"]').forEach((radio) => {
  radio.addEventListener("change", () => previewPlan(radio.value));
});

function baselineLabel() {
  return session.accepted_revision ? "正式基准 v" + session.accepted_revision : "尚未指定正式基准";
}
function revisionStatus(rev) {
  if (rev.rollback_from_rev) return ["已接受 · 回滚自 v" + rev.rollback_from_rev, "rollback"];
  if (rev.status === "accepted") return [rev.rev === session.accepted_revision ? "已接受" : "历史基准", "ok"];
  if (rev.status === "rejected") return ["已拒绝", "bad"];
  if (!rev.ok) return ["生成失败", "bad"];
  if (rev.plan_check && rev.plan_check.base_rev !== session.accepted_revision) return ["基准过期", "warn"];
  if (rev.status === "plan_failed") return ["规则未通过", "bad"];
  if (rev.plan_check?.needs_confirmation) return ["候选待审 · 需确认", "warn"];
  return [session.needs_baseline_selection ? "历史版本" : "候选待审", "accent"];
}
function badge(text, tone) {
  return el("span", text, "review-badge " + tone);
}
function selectRevision(number) {
  paneRev = number;
  const rev = revisionOf(number);
  if (paneTab === "diff") {
    const base = rev?.plan_check?.base_rev ?? previousRevision(number);
    if (base) setDiffPair(base, number);
    else paneTab = rev?.ok ? "sch" : "metrics";
  }
  paneStatus("");
  renderPane();
}
function renderReviewHeader(rev) {
  if (!rev) return;
  const current = session.accepted_revision;
  $("rev-status").replaceChildren(badge(...revisionStatus(rev)));
  $("candidate-note").hidden = !rev.project_dir || rev.rev === current;
  $("candidate-note").textContent = rev.status === "accepted" ? "历史版本，仅作评审副本" : "尚未接受，仅作评审副本";
  $("pane-accepted").hidden = !current || rev.rev === current;
  $("pane-accepted").textContent = "切到已接受版 v" + current;
  $("pane-rollback").hidden = !rev.can_rollback;
  $("baseline-banner").hidden = session.needs_baseline_selection !== true;
  if (session.needs_baseline_selection) {
    const options = sortedRevs().filter((r) => r.ok && r.status !== "plan_failed" && r.status !== "rejected");
    $("baseline-rev").replaceChildren(...options.map((r) => new Option(revLabel(r), String(r.rev))));
    if (options.some((r) => r.rev === paneRev)) $("baseline-rev").value = String(paneRev);
    $("select-baseline").disabled = !options.length;
  }
  const history = session.session_index?.history || [];
  $("acceptance-history").hidden = !history.length;
  const labels = {
    accepted: ["接受", "ok"], rejected: ["拒绝", "bad"], plan_failed: ["规则失败", "bad"],
    generation_failed: ["生成失败", "bad"], rollback: ["回滚", "rollback"], baseline_selected: ["基准迁移", "ok"],
  };
  $("acceptance-records").replaceChildren(...history.slice().reverse().map((r) => {
    const line = el("li");
    const link = btn("v" + r.rev, "btn xs ghost");
    link.addEventListener("click", () => selectRevision(r.rev));
    line.append(link, badge(...labels[r.decision]), el("time", new Date(r.created_at * 1000).toLocaleString(), "review-sub"));
    if (r.rollback_from_rev) line.append(el("span", "回滚自 v" + r.rollback_from_rev));
    if (r.reason) line.append(el("p", r.reason, "review-sub"));
    return line;
  }));
}

let deciding = false;
async function reviewAction(path, body, rev, message) {
  if (deciding || runningJobs.has(sessionId)) return;
  const sid = sessionId, url = "/api/runs/" + encodeURIComponent(sid);
  deciding = true;
  $("preview-pane").setAttribute("aria-busy", "true");
  const locked = Array.from(
    document.querySelectorAll("#preview-pane .review-panel button, #pane-rollback, #select-baseline, .sim-actions button"),
  ).filter((b) => !b.disabled);
  locked.forEach((b) => { b.disabled = true; });
  const unlock = () => locked.splice(0).forEach((b) => { b.disabled = false; });
  paneStatus("正在核对版本与文件…");
  try {
    const updated = await api(url + path, "POST", body);
    unlock();
    if (sessionId !== sid) return;
    session = updated;
    clearPlan();
    if (path === "/select-baseline" || path === "/rollback" || path.endsWith("/accept")) {
      syncBaselineEnclosure();
    }
    resetDiffState();
    paneRev = rev ?? updated.revision;
    if (path === "/rollback") paneTab = "pcb";
    syncChrome();
    if (path === "/simulation/apply" && updated.simulation?.status !== "ok") {
      paneStatus(updated.simulation?.error || "候选未通过范围核对，请查看改版对照。", "bad");
    } else {
      paneStatus(message, "ok");
    }
    void loadRuns();
  } catch (err) {
    unlock();
    if (sessionId !== sid) return;
    if (err.status === 409 || err.code === "hard_rule_failed") {
      try {
        const fresh = await api(url);
        if (sessionId !== sid) return;
        session = fresh;
        resetDiffState();
        paneRev = rev ?? paneRev;
        renderPane();
      } catch {
        paneStatus("会话刷新失败，请重新打开该会话。", "bad");
        return;
      }
    }
    paneStatus(err.message, err.code === "stale_base" ? "warn" : "bad");
  } finally {
    unlock();
    deciding = false;
    $("preview-pane").removeAttribute("aria-busy");
  }
}
$("pane-accepted").addEventListener("click", () => selectRevision(session.accepted_revision));
$("select-baseline").addEventListener("click", () => {
  const rev = Number($("baseline-rev").value);
  reviewAction("/select-baseline", { rev }, rev, "已设 v" + rev + " 为正式基准。");
});
$("pane-rollback").addEventListener("click", async () => {
  const sid = sessionId, target = paneRev, base = session.accepted_revision;
  if (!revisionOf(target)?.can_rollback) return;
  const ok = await confirmDialog("回滚到 v" + target + "？",
    "将创建一个新的已接受版本，完整保留当前基准 v" + base + " 和全部历史记录。", "确认回滚");
  if (!ok || sid !== sessionId) return;
  reviewAction("/rollback", { target_rev: target, base_rev: base }, null,
    "已回滚自 v" + target + "，原历史版本已完整保留。");
});

function checkTable(report) {
  const verdict = { passed: ["通过", "ok"], failed: ["硬违规", "bad"], conflict: ["冲突", "bad"], needs_confirmation: ["需确认", "warn"] };
  const rows = report.evaluations.map((r) => [
    r.rule_id, categories[r.category], r.target === "board" ? "板框" : r.target, r.expected, r.actual, badge(...verdict[r.status]),
  ]);
  const grid = table(["规则", "类别", "对象", "期望", "实际", "结论"], rows);
  grid.classList.add("review-table");
  return grid;
}
function reviewPanel(diff) {
  const rev = revisionOf(diff.target_rev), report = rev?.plan_check;
  if (!report) return null;
  const box = el("section", undefined, "review-panel");
  const open = ["candidate", "plan_failed"].includes(rev.status);
  const title = el("div", undefined, "review-line");
  title.append(el("strong", "改板范围核对 · v" + rev.rev + " 对基准 v" + report.base_rev));
  title.append(!open ? badge(...revisionStatus(rev)) : !report.can_accept ? badge("硬违规拦截", "bad") :
    report.needs_confirmation ? badge("需确认", "warn") : badge("规则通过", "ok"));
  box.append(title);
  if (diff.base_rev !== report.base_rev) {
    const reset = btn("切回计划基准 v" + report.base_rev, "btn sm");
    reset.addEventListener("click", () => { setDiffPair(report.base_rev, rev.rev); renderPane(); });
    box.append(el("p", "当前对照基准与改板计划不一致，请切回后审核。", "review-note warn"), reset);
    return box;
  }
  const prefix = "/revisions/" + rev.rev;
  const stale = open && (report.base_rev !== session.accepted_revision || diff.base_hash !== report.base_hash);
  const changed = diff.target_hash !== report.target_hash;
  if (stale) {
    const note = el("div", "基准版本已更新，当前候选基于旧基准 v" + report.base_rev, "review-note warn");
    const refresh = btn("按最新基准重新对照", "btn sm");
    refresh.addEventListener("click", () => reviewAction(prefix + "/recheck", { rebase: true }, rev.rev, "已按最新基准重新对照。"));
    note.append(refresh);
    box.append(note);
  }
  if (changed) box.append(el("p", "候选文件已变化，请重新核对。", "review-note bad"));
  box.append(checkTable(report));
  if (report.routing_disclosure) box.append(el("p", report.routing_disclosure, "review-note"));
  const moved = report.evaluations.find((r) => r.kind === "other_components_policy")?.evidence.moved || [];
  if (moved.length) {
    const list = el("details", undefined, "review-history");
    list.append(el("summary", "联动移动明细 · " + moved.length + " 项"));
    for (const m of moved) {
      list.append(el("p", m.ref + " · " + Number(m.dist_mm.toFixed(4)) + " mm · " + m.d_rot_deg + "°" +
        (m.layer_changed ? " · 翻面" : "") + " · " + m.reason));
    }
    box.append(list);
  }
  const history = el("details", undefined, "review-history");
  history.append(el("summary", "历史复核记录 · " + rev.plan_checks.length + " 次"));
  rev.plan_checks.forEach((r, index) => {
    const policy = r.evaluations.find((e) => e.kind === "other_components_policy")?.evidence.policy;
    const row = el("details");
    row.append(el("summary", "第 " + (index + 1) + " 次 · v" + r.base_rev + " · " +
      (policy === "strict_lock" ? "严格锁定" : "移动后提示") + " · " +
      (!r.can_accept ? "硬违规" : r.needs_confirmation ? "需确认" : "通过")), checkTable(r));
    history.append(row);
  });
  box.append(history);
  if (!open) return box;
  const policyLine = el("div", undefined, "review-line");
  const policy = el("select", undefined, "pane-rev");
  policy.setAttribute("aria-label", "重核其余器件策略");
  policy.append(new Option("移动后提示确认", "notify_on_move"), new Option("严格锁定", "strict_lock"));
  policy.value = rev.change_plan.other_parts_policy;
  const recheck = btn("用新策略重核同一候选", "btn sm");
  function recheckWith(value) {
    reviewAction(prefix + "/recheck", { other_parts_policy: value }, rev.rev, "已重核同一候选，历史报告已保留。");
  }
  recheck.addEventListener("click", () => recheckWith(policy.value));
  policyLine.append(el("span", "策略重核"), policy, recheck);
  const valueOnly = rev.change_plan.rules.some(r => r.kind === "set_passive_value");
  if (!stale && !valueOnly) box.append(policyLine);
  const actions = el("div", undefined, "review-line plan-actions");
  const reject = btn("拒绝此候选", "btn sm ghost");
  reject.addEventListener("click", () => reviewAction(prefix + "/reject", {}, rev.rev, "已拒绝候选 v" + rev.rev + "，基准未变。"));
  actions.append(reject);
  if (!stale && !valueOnly && policy.value === "strict_lock") {
    const relax = btn("放宽锁定并重核", "btn sm");
    relax.addEventListener("click", () => recheckWith("notify_on_move"));
    actions.append(relax);
  }
  const accept = btn("接受为正式版本 v" + rev.rev, "btn sm primary");
  accept.id = "accept-revision";
  const blocked = report.can_accept !== true || stale || changed;
  accept.disabled = blocked || report.needs_confirmation;
  let confirmation = null;
  if (!report.can_accept) {
    box.append(el("p", "硬规则未通过，禁止接受。" + report.hard_failures.map((r) => r.message).join("；"), "review-note bad"));
  } else if (report.needs_confirmation && !stale && !changed) {
    const label = check("confirm-moves", "yes", "我已确认上述 " + moved.length + " 项联动移动并接受影响", false);
    label.classList.add("review-confirm");
    confirmation = label.querySelector("input");
    confirmation.addEventListener("change", () => { accept.disabled = blocked || !confirmation.checked; });
    box.append(label);
  }
  accept.addEventListener("click", () => {
    if (accept.disabled || blocked || (report.needs_confirmation && !confirmation?.checked)) return;
    reviewAction(prefix + "/accept", {
      base_rev: report.base_rev, base_hash: report.base_hash, confirm_soft_warnings: confirmation?.checked === true,
    }, rev.rev, "已接受 v" + rev.rev + "，下一次改板将以此版为基准。");
  });
  actions.append(accept);
  box.append(actions);
  return box;
}

/* bottom composer for follow-up turns */
const chatForm = $("chat-form"),
  chatText = chatForm.elements.message;
function syncChatComposer() {
  const running = !!session && runningJobs.has(sessionId);
  $("plan-preview").hidden = chatMode !== "revise";
  $("plan-preview").disabled = running || !chatText.value.trim();
  if (chatMode !== "revise" || planPreview?.instruction !== chatText.value.trim()) clearPlan();
  chatText.style.height = "auto";
  chatText.style.height = Math.min(chatText.scrollHeight, 180) + "px";
  $("chat-send").disabled = running;
  $("chat-send").classList.toggle("loading", running);
  $("chat-send").setAttribute("aria-label", running ? "正在生成" : "发送");
  $("chat-send").classList.toggle("ready", !!chatText.value.trim() && !running);
  $("chat-next-rev").textContent = session ? " v" + ((session.revision || 1) + 1) : "迭代";
  chatText.placeholder =
    chatMode === "ask"
      ? "直接提问当前板子的问题（不会生成新版本），例如：VBAT 电源轨经过哪些器件？"
      : "继续对话调整当前板子（如：把 USB-C 挪到左边缘、增加测试排针），或直接提问…";
}
chatText.addEventListener("input", syncChatComposer);
chatText.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    submitChat();
  }
});
chatForm.onsubmit = (e) => {
  e.preventDefault();
  submitChat();
};
$("chat-mode")
  .querySelectorAll("button")
  .forEach((b) => {
    b.addEventListener("click", () => {
      chatMode = b.dataset.chatMode;
      $("chat-mode")
        .querySelectorAll("button")
        .forEach((x) => {
          const on = x === b;
          x.classList.toggle("on", on);
          x.setAttribute("aria-checked", String(on));
        });
      syncChatComposer();
      chatText.focus();
    });
  });

async function submitChat(confirmed = null) {
  if (!sessionId || !session || runningJobs.has(sessionId)) return;
  const text = chatText.value.trim();
  if (!text) {
    chatText.focus();
    return;
  }
  const sid = sessionId;
  const mode = chatMode;
  if (mode === "revise" && (!confirmed || confirmed !== planPreview || confirmed.sid !== sid ||
      confirmed.instruction !== text || confirmed.include !== enclosureUse || confirmed.plan.conflicts.length)) {
    return previewPlan();
  }
  const body = { message: text, chat_mode: mode, include_enclosure: enclosureUse, progress_id: crypto.randomUUID() };
  if (mode === "revise") {
    Object.assign(body, {
      change_plan: confirmed.plan, base_rev: confirmed.base_rev, base_hash: confirmed.base_hash,
      other_parts_policy: confirmed.plan.other_parts_policy, require_acceptance: true,
    });
    clearPlan();
  }
  const choice = choicePayload(body);
  const usedOnce = personaPayload(body);
  const nextRev = (session.revision || 1) + 1;
  const card = pendingCard(mode === "ask");
  if (choice.mode === "role_routing" && status?.role_models) card.mon.roleModels = status.role_models;
  const job = {
    kind: "chat",
    jobId: body.progress_id,
    snapshot: session,
    sessionId: sid,
    title: session.title,
    userNode: userBubble(text, [
      [mode === "ask" ? "问答" : "改板 → v" + nextRev, "accent"],
      ...(body.use_personal_style && mode !== "ask" ? [["参考个人工程", ""]] : []),
      [choiceModelLabel(choice), ""],
    ]),
    cardNode: card.node,
    mon: card.mon,
  };
  runningJobs.set(sid, job);
  chatText.value = "";
  if (usedOnce) consumePersonaOnce();
  renderChat();
  syncChatComposer();
  renderRuns();
  try {
    const r = await runTracked(job, () =>
      api("/api/runs/" + encodeURIComponent(sid) + "/chat", "POST", body),
    );
    if (viewingJob(sid)) {
      if (mode !== "ask" && status?.lceda_run_mode === "OFFLINE") void loadStatus();
      session = r;
      if (mode !== "ask") {
        paneRev = r.revision;
        paneStatus("");
        paneTab = r.ok && r.plan_check ? "diff" : "metrics";
        paneOpen = true;
        syncDiffSession();
        if (r.plan_check) setDiffPair(r.plan_check.base_rev, paneRev);
      }
      renderChat();
      syncChrome();
    } else {
      completedInBackground(r, mode === "ask" ? "已回答" : "已更新至 v" + r.revision);
    }
    refreshCompletedRun(r);
  } catch (e) {
    updateMonitor(card.mon, null, [], "failed");
    card.mon.msg.textContent = "已中止 · " + e.message;
    if (viewingJob(sid) && card.node.isConnected) {
      syncChatComposer();
      const retry = el("div", undefined, "abort-card");
      retry.append(el("strong", "本轮请求失败"), el("p", e.message));
      const again = btn("恢复输入内容", "btn sm", "edit");
      again.addEventListener("click", () => {
        chatText.value = text;
        syncChatComposer();
        chatText.focus();
      });
      retry.append(again);
      card.node.after(retry);
      scrollChatToEnd();
    } else toast("《" + job.title + "》请求失败 · " + e.message, "bad");
    renderRuns();
  }
}

function detachPaneViews() {
  resetDiffState();
  $("pane-body").replaceChildren();
  $("pane-foot").replaceChildren();
  $("pane-warning").hidden = true;
}
async function openSession(id) {
  closeMenus();
  paneStatus("");
  clearPlan();
  const job = runningJobs.get(id);
  if (job?.kind === "wish") return showPendingNew(job);
  const intent = { id };
  openingSession = intent;
  try {
    const r = job?.snapshot || await api("/api/runs/" + encodeURIComponent(id));
    if (openingSession !== intent) return;
    if (id !== sessionId) detachPaneViews();
    switchChatDraft(id);
    session = r;
    resetDiffState();
    syncBaselineEnclosure();
    paneRev = r.revision;
    paneTab = r.ok ? "sch" : "metrics";
    paneOpen = r.needs_baseline_selection || (!narrowPane() && panePref);
    syncChoiceFromSession(r);
    showView("wish");
    setWishMode("chat");
    renderChat();
    renderRuns();
  } catch (e) {
    if (openingSession !== intent) return;
    openingSession = null;
    notice(e.message, "bad");
    await loadRuns();
  }
}
function syncChoiceFromSession(r) {
  const sel = $("model-choice");
  if (sel.dataset.user === "1") return;
  let value = "";
  if (r.provider === "single" && r.provider_info?.profile)
    value = "single:" + JSON.stringify({ profile: r.provider_info.profile, model: r.provider_info.model });
  else if (["mock", "active", "role_routing"].includes(r.provider)) value = "mode:" + r.provider;
  const opt = [...sel.options].find((o) => o.value === value && !o.disabled);
  if (opt) {
    sel.value = value;
    syncModelLabels();
  }
}

/* ------------------------------------------------------------------ workspace list */
async function loadRuns() {
  const seq = ++runsSeq;
  try {
    const items = (await api("/api/runs")).runs || [];
    if (seq !== runsSeq) return;
    runsCache = items;
  } catch {
    /* keep the last known list */
  }
  renderRuns();
}
function sessionItem(r) {
  const li = el("li", undefined, "run-li");
  const selected = inChat() && sessionId === r.id;
  const row = el("div", undefined, "run-row" + (selected ? " on" : ""));
  const main = btn("", "run-item");
  if (selected) main.setAttribute("aria-current", "true");
  main.title = [r.title, r.wish_text, r.note].filter(Boolean).join("\n");
  const top = el("span", undefined, "run-top");
  if (r.pinned) top.append(el("span", "📌", "run-pin"));
  top.append(el("span", r.title || "未命名设计", "run-title ellipsis"));
  const running = runningJobs.has(r.id);
  const meta = el("span", undefined, "run-meta");
  meta.append(
    el("span", undefined, "dot " + (running ? "live" : r.ok ? "ok" : "bad")),
    el("span", running ? "生成中" : ago(r.updated_at || r.created_at)),
  );
  top.append(meta);
  main.append(top);
  if ((r.tags || []).length || r.note) {
    const sub = el("span", undefined, "run-sub");
    for (const t of r.tags || []) sub.append(el("span", t, "mini-tag"));
    if (r.note) sub.append(el("span", r.note, "run-note ellipsis"));
    main.append(sub);
  }
  main.addEventListener("click", () => openSession(r.id));
  if (running) {
    row.classList.add("running");
    row.append(main);
    li.append(row);
    return li;
  }
  const more = btn("", "run-more");
  more.setAttribute("aria-label", "会话操作：" + (r.title || ""));
  more.setAttribute("aria-haspopup", "menu");
  more.append(icon("dots"));
  more.addEventListener("click", (e) => {
    e.stopPropagation();
    const rect = more.getBoundingClientRect();
    openSessionMenu(r, rect.left, rect.bottom + 4);
  });
  row.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    openSessionMenu(r, e.clientX, e.clientY);
  });
  row.append(main, more);
  li.append(row);
  return li;
}
function renderRuns() {
  const q = $("run-search").value.trim().toLowerCase();
  const items = [];
  for (const [id, job] of runningJobs) {
    const row = job.snapshot || { id, title: job.title };
    if (!q || [row.title, row.wish_text, row.note, ...(row.tags || [])].join(" ").toLowerCase().includes(q))
      items.unshift(sessionItem(row));
  }
  for (const r of runsCache) {
    if (runningJobs.has(r.id)) continue;
    const hay = [r.title, r.wish_text, (r.tags || []).join(" "), r.note].join(" ").toLowerCase();
    if (q && !hay.includes(q)) continue;
    if (runFilter === "__pinned__" && !r.pinned) continue;
    if (runFilter && runFilter !== "__pinned__" && !(r.tags || []).includes(runFilter)) continue;
    items.push(sessionItem(r));
  }
  if (!items.length)
    items.push(el("li", q || runFilter ? "没有匹配的会话" : "新建一条硬件需求开始设计", "run-empty"));
  $("run-list").replaceChildren(...items);
  const chip = $("run-filter-chip");
  chip.hidden = !runFilter;
  if (runFilter) {
    const clear = btn("", "chip-x");
    clear.setAttribute("aria-label", "清除筛选");
    clear.append(icon("x"));
    clear.addEventListener("click", () => {
      runFilter = "";
      renderRuns();
    });
    chip.replaceChildren(
      el("span", "筛选：" + (runFilter === "__pinned__" ? "📌 置顶" : runFilter)),
      clear,
    );
  }
}
$("search-toggle").addEventListener("click", () => {
  const box = $("run-search");
  box.hidden = !box.hidden;
  if (box.hidden) {
    box.value = "";
    renderRuns();
  } else box.focus();
});
$("run-search").oninput = renderRuns;
setInterval(renderRuns, 30000);

/* floating menus */
let menuRun = null;
function closeMenus() {
  $("session-menu").hidden = true;
  $("tag-filter-menu").hidden = true;
  $("tag-filter-btn").setAttribute("aria-expanded", "false");
}
function placeMenu(menu, x, y) {
  menu.hidden = false;
  const w = menu.offsetWidth,
    h = menu.offsetHeight;
  menu.style.left = Math.max(8, Math.min(x, innerWidth - w - 8)) + "px";
  menu.style.top = Math.max(8, Math.min(y, innerHeight - h - 8)) + "px";
}
function openSessionMenu(r, x, y) {
  closeMenus();
  menuRun = r;
  const menu = $("session-menu");
  menu.querySelector('[data-act="pin"] span').textContent = r.pinned ? "取消置顶" : "置顶";
  placeMenu(menu, x, y);
  menu.querySelector("button").focus();
}
document.addEventListener("click", (e) => {
  if (!$("session-menu").contains(e.target) && !$("tag-filter-menu").contains(e.target)) closeMenus();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeMenus();
});
$("scroll").addEventListener("scroll", closeMenus, { passive: true });
$("session-menu")
  .querySelectorAll("[data-act]")
  .forEach((b) => {
    b.addEventListener("click", () => {
      const r = menuRun;
      closeMenus();
      if (!r) return;
      const act = b.dataset.act;
      if (act === "pin") togglePin(r);
      else if (act === "rename") openRename(r);
      else if (act === "tags") openTags(r);
      else if (act === "delete") openDelete(r);
    });
  });
$("tag-filter-btn").addEventListener("click", (e) => {
  e.stopPropagation();
  const menu = $("tag-filter-menu");
  if (!menu.hidden) return closeMenus();
  closeMenus();
  const counts = new Map();
  for (const r of runsCache) for (const t of r.tags || []) counts.set(t, (counts.get(t) || 0) + 1);
  const pinned = runsCache.filter((r) => r.pinned).length;
  const option = (value, label, count) => {
    const b = btn("", "menu-item" + (runFilter === value ? " on" : ""));
    b.setAttribute("role", "menuitemradio");
    b.setAttribute("aria-checked", String(runFilter === value));
    b.append(el("span", label, "ellipsis"));
    if (count !== undefined) b.append(el("small", String(count)));
    b.addEventListener("click", () => {
      runFilter = value;
      closeMenus();
      renderRuns();
    });
    return b;
  };
  const items = [option("", "全部会话", runsCache.length), option("__pinned__", "📌 仅看置顶", pinned)];
  if (counts.size) items.push(el("div", "标签", "menu-label"));
  for (const [t, n] of [...counts].sort((a, b) => b[1] - a[1])) items.push(option(t, "🏷 " + t, n));
  menu.replaceChildren(...items);
  const rect = e.currentTarget.getBoundingClientRect();
  placeMenu(menu, rect.left, rect.bottom + 4);
  e.currentTarget.setAttribute("aria-expanded", "true");
});

/* session edits */
async function patchSession(id, changes) {
  const r = await api("/api/runs/" + encodeURIComponent(id), "PATCH", changes);
  if (session && session.id === id) {
    Object.assign(session, r.run);
    syncChrome();
  }
  await loadRuns();
  return r.run;
}
async function togglePin(r) {
  try {
    await patchSession(r.id, { pinned: !r.pinned });
    toast(r.pinned ? "已取消置顶" : "已置顶「" + r.title + "」", "ok");
  } catch (e) {
    toast(e.message, "bad");
  }
}
document.querySelectorAll("dialog [data-close]").forEach((b) => {
  b.addEventListener("click", () => b.closest("dialog").close());
});
let editRun = null;
function openRename(r) {
  editRun = r;
  $("rename-input").value = r.title || "";
  $("rename-error").textContent = "";
  $("rename-dialog").showModal();
  $("rename-input").select();
}
$("rename-form").onsubmit = async (e) => {
  e.preventDefault();
  const title = $("rename-input").value.trim();
  if (!title) {
    $("rename-error").textContent = "标题不能为空";
    return;
  }
  try {
    await patchSession(editRun.id, { title });
    $("rename-dialog").close();
  } catch (err) {
    $("rename-error").textContent = err.message;
  }
};
$("topbar-title").addEventListener("dblclick", () => {
  if (inChat() && session) openRename(session);
});
let tagDraft = [];
function renderTagEditor() {
  $("quick-tags").replaceChildren(
    ...QUICK_TAGS.map((t) => {
      const on = tagDraft.includes(t);
      const b = btn((on ? "✓ " : "") + t, "quick-tag" + (on ? " on" : ""));
      b.setAttribute("aria-pressed", String(on));
      b.addEventListener("click", () => {
        if (on) tagDraft = tagDraft.filter((x) => x !== t);
        else if (tagDraft.length < 8) tagDraft.push(t);
        else $("tags-error").textContent = "最多 8 个标签";
        renderTagEditor();
      });
      return b;
    }),
  );
  const custom = tagDraft.filter((t) => !QUICK_TAGS.includes(t));
  $("custom-tags").replaceChildren(
    ...custom.map((t) => {
      const chip = el("span", undefined, "ref-chip");
      chip.append(el("span", t, "ellipsis"));
      const x = btn("", "ref-chip-x");
      x.setAttribute("aria-label", "移除标签 " + t);
      x.append(icon("x"));
      x.addEventListener("click", () => {
        tagDraft = tagDraft.filter((v) => v !== t);
        renderTagEditor();
      });
      chip.append(x);
      return chip;
    }),
  );
}
function openTags(r) {
  editRun = r;
  tagDraft = [...(r.tags || [])];
  $("note-input").value = r.note || "";
  $("tag-input").value = "";
  $("tags-error").textContent = "";
  renderTagEditor();
  $("tags-dialog").showModal();
}
$("tag-input").addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || e.isComposing) return;
  e.preventDefault();
  const t = $("tag-input").value.trim();
  if (!t) return;
  if (t.length > 20) {
    $("tags-error").textContent = "单个标签最多 20 个字符";
    return;
  }
  if (!tagDraft.includes(t)) {
    if (tagDraft.length >= 8) {
      $("tags-error").textContent = "最多 8 个标签";
      return;
    }
    tagDraft.push(t);
  }
  $("tag-input").value = "";
  $("tags-error").textContent = "";
  renderTagEditor();
});
$("tags-form").onsubmit = async (e) => {
  e.preventDefault();
  const pendingTag = $("tag-input").value.trim();
  if (pendingTag && !tagDraft.includes(pendingTag) && tagDraft.length < 8 && pendingTag.length <= 20)
    tagDraft.push(pendingTag);
  try {
    await patchSession(editRun.id, { tags: tagDraft, note: $("note-input").value.trim() });
    $("tags-dialog").close();
    toast("标注已保存", "ok");
  } catch (err) {
    $("tags-error").textContent = err.message;
  }
};
function openDelete(r) {
  editRun = r;
  $("delete-text").textContent = "确定删除会话「" + (r.title || "未命名设计") + "」？会话将从工作区移除。";
  $("delete-files").checked = false;
  $("delete-error").textContent = "";
  $("delete-dialog").showModal();
}
$("delete-form").onsubmit = async (e) => {
  e.preventDefault();
  const r = editRun;
  const files = $("delete-files").checked;
  try {
    await api("/api/runs/" + encodeURIComponent(r.id) + "?delete_files=" + (files ? "1" : "0"), "DELETE");
    $("delete-dialog").close();
    if (sessionId === r.id) newDesign(false);
    await loadRuns();
    toast("已删除「" + r.title + "」" + (files ? "及本地工程文件夹" : ""), "ok");
  } catch (err) {
    $("delete-error").textContent = err.message;
  }
};

/* ------------------------------------------------------------------ lightbox */
const lightbox = $("lightbox");
let zoom = 1;
function setZoom(value) {
  zoom = Math.min(6, Math.max(0.25, value));
  $("lightbox-img").style.width = zoom * 100 + "%";
  $("lightbox-zoom").textContent = Math.round(zoom * 100) + "%";
}
$("zoom-in").addEventListener("click", () => setZoom(zoom * 1.25));
$("zoom-out").addEventListener("click", () => setZoom(zoom / 1.25));
$("zoom-reset").addEventListener("click", () => setZoom(1));
$("lightbox-close").addEventListener("click", () => lightbox.close());
lightbox.addEventListener("click", (event) => {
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
});
function openLightbox(title, src) {
  $("lightbox-title").textContent = title;
  $("lightbox-img").src = $("lightbox-original").href = src;
  $("lightbox-img").alt = title;
  setZoom(1);
  lightbox.showModal();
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
function abortCard(reason, wishText) {
  const card = el("div", undefined, "abort-card");
  card.append(el("strong", "生成中止"), el("p", reason));
  const row = el("div", undefined, "row");
  const again = btn("重新编辑需求", "btn", "edit");
  again.addEventListener("click", () => {
    newDesign(false);
    if (wishText) fillTemplate(wishText);
  });
  const switchP = btn("切换供应商", "btn", "plug");
  switchP.addEventListener("click", () => showView("providers"));
  row.append(again, switchP);
  card.append(row);
  return card;
}

/* ------------------------------------------------------------------ personal style workbench */
const PREF_META = {
  wiring_style: {
    label: "连线风格",
    kind: "enum",
    options: { net_label_modular: "网络标签模块化", direct_signal_flow: "信号流直连", hybrid: "标签 + 直连混合" },
  },
  signal_flow: { label: "信号流向", kind: "enum", options: { left_to_right: "左进右出", top_to_bottom: "上进下出" } },
  use_module_boxes: { label: "模块虚线框", kind: "bool" },
  power_rail_style: {
    label: "电源命名风格",
    kind: "enum",
    options: { plus_prefix: "+5V 加号前缀", bare_voltage: "5V 裸电压", vcc_prefix: "VCC_5V 前缀" },
  },
  net_naming_case: {
    label: "网络大小写",
    kind: "enum",
    options: { UPPER_SNAKE: "大写下划线 UPPER_SNAKE", PascalCase: "帕斯卡 PascalCase", preserve: "保留原样" },
  },
  preferred_passive_package: { label: "默认阻容封装", kind: "package" },
  component_pitch_x_mm: { label: "器件横向间距", kind: "num" },
  component_pitch_y_mm: { label: "器件纵向间距", kind: "num" },
  min_pin_stub_mm: { label: "引脚短线长度", kind: "num" },
  add_module_notes: { label: "模块注释", kind: "bool" },
  module_gap_mm: { label: "模块间距", kind: "num", more: true },
  grid_mm: { label: "栅格", kind: "num", more: true },
  gnd_name: { label: "地网络名称", kind: "text", more: true },
  show_designator: { label: "显示位号", kind: "bool", more: true },
  show_value: { label: "显示参数值", kind: "bool", more: true },
  avoid_a4_title_block: { label: "避让 A4 标题栏", kind: "bool", more: true },
  preferred_lcsc_parts: { label: "偏好立创料号", kind: "dict", more: true },
};
/* Mirrors StyleProfile defaults: the value an item falls back to when it is switched off. */
const PREF_DEFAULTS = {
  wiring_style: "net_label_modular",
  signal_flow: "left_to_right",
  use_module_boxes: true,
  grid_mm: 2.54,
  min_pin_stub_mm: 5.08,
  module_gap_mm: 15.24,
  component_pitch_x_mm: 25.4,
  component_pitch_y_mm: 20.32,
  power_rail_style: "plus_prefix",
  gnd_name: "GND",
  net_naming_case: "UPPER_SNAKE",
  preferred_passive_package: "0603",
  preferred_lcsc_parts: {},
  avoid_a4_title_block: true,
  show_designator: true,
  show_value: true,
  add_module_notes: true,
};
const PACKAGES = ["0201", "0402", "0603", "0805", "1206"];
const MANUAL_SOURCE = "手动设置";

let persona = null; // saved payload from /api/style/personal
let personaPreview = null; // unsaved /api/style/extract result
let personaUse = false; // 「参考个人工程」 — always off on load
let enclosureUse = false;
let personaOnce = null; // one-shot overrides from diff-learn 「仅本次」
let histPaths = [];
let learnCands = [];
let learnWarnings = [];
let personaRequest = null;

function prefLabel(key) {
  return PREF_META[key]?.label || key;
}
function fmtPref(key, value) {
  const meta = PREF_META[key] || {};
  if (value === undefined || value === null) return "—";
  if (meta.kind === "enum") return meta.options[value] || String(value);
  if (meta.kind === "bool" || typeof value === "boolean") return value ? "开启" : "关闭";
  if (meta.kind === "num") return Number(value).toFixed(2).replace(/\.?0+$/, "") + " mm";
  if (meta.kind === "dict" || typeof value === "object") return Object.keys(value).length + " 条映射";
  return String(value);
}
function personaProjects(data = persona) {
  const set = new Set();
  for (const p of Object.values(data?.preferences || {}))
    for (const s of p.sources || []) if (s !== MANUAL_SOURCE) set.add(s);
  return set;
}
function personaCustomized(data = persona) {
  return Object.values(data?.preferences || {}).some((p) => (p.sources || []).length);
}
function storePersona(payload) {
  persona = {
    preferences: payload.preferences || {},
    history: payload.history || [],
    profile: payload.profile || {},
    builtin_profiles: payload.builtin_profiles || [],
  };
}

async function loadPersona(quiet = false) {
  if (personaRequest) return personaRequest;
  personaRequest = (async () => {
    try {
      storePersona(await api("/api/style/personal"));
    } catch (e) {
      if (!quiet) toast("读取个人风格失败：" + e.message, "bad");
    } finally {
      personaRequest = null;
    }
    renderPersona();
    syncPersonaToggles();
  })();
  return personaRequest;
}

/* ---- composer pill toggle (welcome + chat, kept in sync) */
const enclosureToggles = document.querySelectorAll("[data-enclosure-toggle]");
function syncBaselineEnclosure() {
  const include = revisionOf(session?.accepted_revision)?.include_enclosure;
  if (typeof include === "boolean") setEnclosure(include);
}
function setEnclosure(include) {
  enclosureUse = include;
  clearPlan();
  enclosureToggles.forEach((toggle) => {
    toggle.setAttribute("aria-checked", String(enclosureUse));
    toggle.classList.toggle("on", enclosureUse);
  });
}
enclosureToggles.forEach((button) => {
  button.addEventListener("click", () => setEnclosure(!enclosureUse));
});

function syncPersonaToggles() {
  document.querySelectorAll("[data-persona-toggle]").forEach((b) => {
    b.setAttribute("aria-checked", String(personaUse));
    b.classList.toggle("on", personaUse);
  });
  const projects = personaProjects().size;
  const onceCount = Object.keys(personaOnce || {}).length;
  document.querySelectorAll("[data-persona-state]").forEach((box) => {
    box.replaceChildren();
    if (!personaUse || !persona) return;
    if (projects || personaCustomized()) {
      const badge = el(
        "span",
        projects ? "已启用 · " + projects + " 个历史工程" : "个人配置已就绪",
        "persona-badge",
      );
      badge.prepend(icon("check"));
      if (onceCount) badge.append(el("span", " · 含 " + onceCount + " 项仅本次", "persona-once"));
      badge.title = "点击查看与调整个人习惯";
      badge.tabIndex = 0;
      badge.setAttribute("role", "link");
      const go = () => openPersona("habits");
      badge.addEventListener("click", go);
      badge.onkeydown = (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          go();
        }
      };
      box.append(badge);
    } else {
      const go = btn("导入旧图提取习惯 →", "persona-go");
      go.title = "还没有导入过历史工程：去「个人风格」页导入旧图";
      go.addEventListener("click", () => openPersona("habits", true));
      box.append(go);
    }
  });
}
document.querySelectorAll("[data-persona-toggle]").forEach((b) => {
  b.addEventListener("click", () => {
    personaUse = !personaUse;
    syncPersonaToggles();
    if (personaUse && !persona) loadPersona();
    toast(
      personaUse ? "已开启「参考个人工程」，按已保存的个人风格出图" : "已关闭「参考个人工程」，按所选风格预设出图",
      "",
    );
  });
});
/* Adds use_personal_style (+ one-shot overrides) to a wish/chat body; returns true if `once` was sent. */
function personaPayload(target) {
  target.use_personal_style = personaUse;
  if (personaUse && personaOnce && Object.keys(personaOnce).length) {
    target.once = { ...personaOnce };
    return true;
  }
  return false;
}
function consumePersonaOnce() {
  personaOnce = null;
  syncPersonaToggles();
  renderHistory();
}
function openPersona(tab, focusImport = false) {
  showView("persona");
  setPsTab(tab);
  if (focusImport) $("ps-hist-input").focus({ preventScroll: true });
}

/* ---- tabs */
function setPsTab(name) {
  document.querySelectorAll("[data-ps-tab]").forEach((t) => {
    const on = t.dataset.psTab === name;
    t.setAttribute("aria-selected", String(on));
    t.tabIndex = on ? 0 : -1;
    $(t.getAttribute("aria-controls")).hidden = !on;
  });
}
document.querySelectorAll("[data-ps-tab]").forEach((t, i, all) => {
  t.addEventListener("click", () => setPsTab(t.dataset.psTab));
  t.onkeydown = (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1, Home: -i, End: all.length - 1 - i }[e.key];
    if (step === undefined || (step === 0 && !e.key.startsWith("Arrow"))) return;
    e.preventDefault();
    const next = all[(i + step + all.length) % all.length];
    setPsTab(next.dataset.psTab);
    next.focus();
  };
});

/* ---- confirm dialog */
function confirmDialog(title, text, okLabel = "确认") {
  const dlg = $("confirm-dialog");
  $("confirm-title").textContent = title;
  $("confirm-text").textContent = text;
  $("confirm-ok").textContent = okLabel;
  dlg.returnValue = "";
  dlg.showModal();
  return new Promise((resolve) => {
    dlg.addEventListener("close", () => resolve(dlg.returnValue === "ok"), { once: true });
  });
}

/* ---- folder inputs */
function cleanPath(text) {
  return String(text || "")
    .trim()
    .replace(/^["']+|["']+$/g, "")
    .trim();
}
async function pickInto(input, button) {
  button.disabled = true;
  try {
    const path = await pickDirectory(cleanPath(input.value));
    if (path) input.value = path;
    return path;
  } catch (e) {
    if (e.noGui) {
      input.focus();
      toast("当前环境无法打开文件夹选择窗口，请直接粘贴本地工程目录路径。", "warn");
    } else toast(e.message, "bad");
    return null;
  } finally {
    button.disabled = false;
  }
}
document.querySelectorAll("[data-pick-into]").forEach((b) => {
  b.addEventListener("click", () => pickInto($(b.dataset.pickInto), b));
});

/* ---- Tab 1: history projects + preference list */
function addHistPath(path) {
  path = cleanPath(path);
  if (!path) return false;
  if (!histPaths.includes(path)) histPaths.push(path);
  renderHistList();
  return true;
}
function renderHistList() {
  const list = $("ps-hist-list");
  list.replaceChildren();
  histPaths.forEach((path, i) => {
    const chip = el("span", undefined, "ref-chip ps-path-chip");
    chip.title = path;
    chip.append(icon("folder"), el("span", baseName(path), "ellipsis"));
    const x = btn("", "ref-chip-x");
    x.setAttribute("aria-label", "移除 " + path);
    x.append(icon("x"));
    x.addEventListener("click", () => {
      histPaths.splice(i, 1);
      renderHistList();
    });
    chip.append(x);
    list.append(chip);
  });
  if (!histPaths.length)
    list.append(el("span", "尚未添加历史工程 · 可添加多个，样本越多习惯判断越稳定", "muted ps-empty-line"));
}
$("ps-hist-add").addEventListener("click", () => {
  const input = $("ps-hist-input");
  if (addHistPath(input.value)) input.value = "";
  else {
    input.focus();
    toast("请先输入或选择一个工程目录", "warn");
  }
});
$("ps-hist-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.isComposing) {
    e.preventDefault();
    $("ps-hist-add").click();
  }
});
$("ps-hist-pick").addEventListener("click", async () => {
  const input = $("ps-hist-input");
  const path = await pickInto(input, $("ps-hist-pick"));
  if (path) {
    addHistPath(path);
    input.value = "";
  }
});
async function runExtract(save, button) {
  const pendingText = cleanPath($("ps-hist-input").value);
  if (pendingText) {
    addHistPath(pendingText);
    $("ps-hist-input").value = "";
  }
  if (!histPaths.length) {
    $("ps-hist-input").focus();
    toast("请先添加至少一个历史工程目录", "warn");
    return;
  }
  const label = button.lastChild.textContent;
  button.disabled = true;
  button.classList.add("loading");
  button.lastChild.textContent = save ? "正在提取并保存…" : "正在提取…";
  try {
    const r = await api("/api/style/extract", "POST", { project_paths: [...histPaths], save });
    if (save) {
      storePersona(r);
      personaPreview = null;
      toast("已从 " + histPaths.length + " 个历史工程提取习惯并保存，重启后自动生效", "ok");
    } else {
      personaPreview = r;
      toast("预览已生成（尚未保存），确认无误后点击「保存此预览」", "");
    }
    renderPrefs();
    syncPersonaToggles();
  } catch (e) {
    toast("提取失败：" + e.message, "bad");
  } finally {
    button.disabled = false;
    button.classList.remove("loading");
    button.lastChild.textContent = label;
  }
}
$("ps-extract-preview").addEventListener("click", () => runExtract(false, $("ps-extract-preview")));
$("ps-extract-save").addEventListener("click", () => runExtract(true, $("ps-extract-save")));

async function resetPersona() {
  const ok = await confirmDialog(
    "恢复默认个人配置？",
    "将清空所有已提取的习惯、手动调整与学习历史，并恢复系统默认值。此操作不可撤销。",
    "恢复默认",
  );
  if (!ok) return;
  try {
    storePersona(await api("/api/style/reset", "POST", {}));
    personaPreview = null;
    personaOnce = null;
    renderPersona();
    syncPersonaToggles();
    toast("已恢复默认个人配置", "ok");
  } catch (e) {
    toast("重置失败：" + e.message, "bad");
  }
}
for (const button of [$("ps-reset"), $("ps-reset-bottom")]) button.addEventListener("click", resetPersona);

async function putPref(key, change) {
  try {
    storePersona(await api("/api/style/personal", "PUT", { preferences: { [key]: change } }));
    const what =
      "enabled" in change
        ? (change.enabled ? "已启用「" : "已关闭「") + prefLabel(key) + "」"
        : "「" + prefLabel(key) + "」已改为 " + fmtPref(key, change.value);
    toast(what + " · 已保存，重启后自动生效", "ok");
  } catch (e) {
    toast("保存失败：" + e.message, "bad");
  }
  renderPrefs();
  syncPersonaToggles();
}
function prefControl(key, pref, readOnly) {
  const meta = PREF_META[key] || { kind: typeof pref.value === "number" ? "num" : "text" };
  const label = prefLabel(key);
  let node;
  if (meta.kind === "bool") {
    node = el("div", undefined, "segmented sm ps-bool");
    node.setAttribute("role", "radiogroup");
    node.setAttribute("aria-label", label);
    for (const [v, text] of [
      [true, "开启"],
      [false, "关闭"],
    ]) {
      const b = btn(text);
      b.setAttribute("role", "radio");
      b.setAttribute("aria-checked", String(pref.value === v));
      b.classList.toggle("on", pref.value === v);
      b.disabled = readOnly;
      b.dataset.fk = key + ":" + v;
      b.addEventListener("click", () => pref.value !== v && putPref(key, { value: v }));
      node.append(b);
    }
    return node;
  }
  if (meta.kind === "enum" || meta.kind === "package") {
    node = el("select", undefined, "set-select ps-select");
    const opts =
      meta.kind === "enum"
        ? Object.entries(meta.options)
        : [...new Set([...PACKAGES, String(pref.value)])].map((p) => [p, p]);
    if (meta.kind === "enum" && !(pref.value in meta.options)) opts.push([pref.value, String(pref.value)]);
    for (const [v, text] of opts) node.add(new Option(text, v));
    node.value = String(pref.value);
    node.onchange = () => putPref(key, { value: node.value });
  } else if (meta.kind === "num") {
    node = el("span", undefined, "ps-num-wrap");
    const input = el("input", undefined, "set-input ps-num-input mono");
    Object.assign(input, { type: "number", min: "0.01", step: "0.01", value: String(pref.value) });
    input.setAttribute("aria-label", label + "（mm）");
    input.dataset.fk = key;
    input.disabled = readOnly;
    const commit = () => {
      const v = Number(input.value);
      if (!(v > 0) || !Number.isFinite(v)) {
        toast("「" + label + "」必须是大于 0 的数值", "warn");
        input.value = String(pref.value);
        return;
      }
      if (Math.abs(v - Number(pref.value)) > 1e-9) putPref(key, { value: v });
    };
    input.onchange = commit;
    input.onkeydown = (e) => {
      if (e.key === "Enter") input.blur();
    };
    node.append(input, el("small", "mm", "ps-unit"));
    return node;
  } else if (meta.kind === "dict") {
    node = el("span", fmtPref(key, pref.value), "set-value");
    node.title = JSON.stringify(pref.value);
    return node;
  } else {
    node = el("input", undefined, "set-input ps-text-input mono");
    Object.assign(node, { type: "text", value: String(pref.value ?? ""), maxLength: 32 });
    node.onchange = () => {
      const v = node.value.trim();
      if (!v) {
        toast("「" + label + "」不能为空", "warn");
        node.value = String(pref.value ?? "");
      } else if (v !== pref.value) putPref(key, { value: v });
    };
  }
  node.setAttribute("aria-label", label);
  node.dataset.fk = key;
  node.disabled = readOnly;
  return node;
}
function prefRow(key, pref, readOnly) {
  const row = el("div", undefined, "ps-pref" + (pref.enabled ? "" : " off"));
  const name = el("div", undefined, "ps-pref-name");
  name.append(el("strong", prefLabel(key)), el("small", key, "mono"));

  const val = el("div", undefined, "ps-pref-val");
  val.append(prefControl(key, pref, readOnly));
  val.append(
    el(
      "small",
      pref.enabled
        ? "生效值：" + fmtPref(key, pref.value)
        : "已关闭 · 使用默认（" + fmtPref(key, PREF_DEFAULTS[key]) + "）",
      "ps-eff" + (pref.enabled ? "" : " off"),
    ),
  );

  const ev = el("div", undefined, "ps-pref-ev");
  const sources = [...new Set(pref.sources || [])];
  if (sources.length) {
    const list = el("div", undefined, "ps-sources");
    list.append(el("span", "来源工程", "ps-ev-label"));
    for (const s of sources) {
      const chip = el("span", s === MANUAL_SOURCE ? s : baseName(s), "ps-src" + (s === MANUAL_SOURCE ? " manual" : ""));
      chip.title = s;
      list.append(chip);
    }
    ev.append(list);
  }
  const stats = el("div", undefined, "ps-stats");
  stats.append(el("span", "支持样本 " + num(pref.support_count), "ps-stat"));
  const conf = Math.round(100 * (Number(pref.confidence) || 0));
  const meter = el("span", undefined, "ps-stat ps-conf" + (conf >= 67 ? " hi" : conf >= 34 ? " mid" : ""));
  const bar = el("span", undefined, "ps-meter");
  const fill = el("span");
  fill.style.width = conf + "%";
  bar.append(fill);
  meter.append(document.createTextNode("置信度 " + conf + "%"), bar);
  stats.append(meter);
  ev.append(stats);
  if (pref.fallback_reason) ev.append(el("span", "回退：" + pref.fallback_reason, "ps-fallback"));

  const sw = el("label", undefined, "switch");
  const input = el("input");
  Object.assign(input, { type: "checkbox", checked: !!pref.enabled, disabled: readOnly });
  input.setAttribute("aria-label", "启用「" + prefLabel(key) + "」");
  input.dataset.fk = key + ":enabled";
  input.onchange = () => putPref(key, { enabled: input.checked });
  sw.append(input, el("span", undefined, "switch-track"));
  const swWrap = el("div", undefined, "ps-pref-sw");
  swWrap.append(sw, el("small", pref.enabled ? "已启用" : "已关闭", "ps-sw-text"));

  row.append(name, val, ev, swWrap);
  return row;
}
function renderPrefs() {
  const list = $("ps-pref-list");
  const focusKey = document.activeElement?.dataset?.fk;
  const moreOpen = list.querySelector("details.ps-more")?.open;
  list.replaceChildren();
  const data = personaPreview || persona;
  const banner = $("ps-preview-banner");
  banner.hidden = !personaPreview;
  if (personaPreview) {
    const n = personaProjects(personaPreview).size;
    banner.replaceChildren(
      el("span", "预览结果 · 尚未保存。以下是从 " + n + " 个工程提取的习惯，当前生效配置未改变。", "ps-banner-text"),
    );
    const save = btn("保存此预览", "btn primary sm", "check");
    save.addEventListener("click", () => runExtract(true, $("ps-extract-save")));
    const drop = btn("放弃预览", "btn sm");
    drop.addEventListener("click", () => {
      personaPreview = null;
      renderPrefs();
    });
    banner.append(save, drop);
  }
  if (!data) {
    list.append(el("p", "正在读取个人配置…", "muted ps-loading"));
    $("ps-pref-summary").textContent = "";
    return;
  }
  const prefs = data.preferences || {};
  const keys = [...Object.keys(PREF_META).filter((k) => k in prefs), ...Object.keys(prefs).filter((k) => !(k in PREF_META))];
  const head = el("div", undefined, "ps-pref ps-pref-head");
  for (const h of ["习惯项", "当前值 / 生效值", "来源与证据", "启用"]) head.append(el("span", h));
  list.append(head);
  const main = keys.filter((k) => !PREF_META[k]?.more);
  const more = keys.filter((k) => PREF_META[k]?.more);
  for (const k of main) list.append(prefRow(k, prefs[k], !!personaPreview));
  if (more.length) {
    const det = el("details", undefined, "ps-more");
    det.open = !!moreOpen;
    const sum = el("summary");
    sum.append(icon("chevron", "ic chev"), document.createTextNode("更多习惯项（" + more.length + "）"));
    det.append(sum);
    for (const k of more) det.append(prefRow(k, prefs[k], !!personaPreview));
    list.append(det);
  }
  const enabled = keys.filter((k) => prefs[k].enabled).length;
  const evidenced = keys.filter((k) => prefs[k].support_count > 0).length;
  $("ps-pref-summary").textContent =
    "已启用 " + enabled + "/" + keys.length + " · 有证据 " + evidenced + " 项 · " + personaProjects(data).size + " 个历史工程";
  if (focusKey) list.querySelector('[data-fk="' + CSS.escape(focusKey) + '"]')?.focus({ preventScroll: true });
}

/* ---- Tab 2: restyle a foreign project */
function syncRestyleMode() {
  const on = $("ps-use-personal").getAttribute("aria-checked") === "true";
  $("ps-use-personal").classList.toggle("on", on);
  $("ps-preset-wrap").hidden = on;
}
$("ps-use-personal").addEventListener("click", () => {
  const b = $("ps-use-personal");
  b.setAttribute("aria-checked", String(b.getAttribute("aria-checked") !== "true"));
  syncRestyleMode();
});
syncRestyleMode();
function auditItem(item) {
  return typeof item === "string" ? item : JSON.stringify(item);
}
function metricChip(text, kind = "") {
  return el("span", text, "ps-metric" + (kind ? " " + kind : ""));
}
function renderRestyleResult(r) {
  const out = $("ps-restyle-result");
  const a = r.audit || {};
  const passed = !!a.passed;
  const nodes = [];

  const strip = el("div", undefined, "ps-audit " + (passed ? "ok" : "bad"));
  const title = el("div", undefined, "ps-audit-title");
  title.append(
    el("span", passed ? "✓" : "✕", "ps-audit-mark"),
    el("strong", passed ? "逐脚网表复核通过" : "逐脚网表复核未通过 · 已拦截"),
  );
  strip.append(title);
  const metrics = el("div", undefined, "ps-metrics");
  const src = a.verification_source;
  const intrusions = (r.title_block_intrusions || []).length;
  const renamed = Object.keys(r.net_rename_map || {}).length;
  const pcbSame = r.pcb_hash_unchanged ?? a.pcb_hash_unchanged;
  metrics.append(
    metricChip(
      "校验来源：" +
        (src === "lceda_cli_netlist" ? "嘉立创客户端独立网表" : src === "offline_sch_geometry" ? "离线几何校验" : src || "—"),
    ),
    metricChip("已核对引脚：" + num(a.pin_count)),
    metricChip("网络数：" + num(a.net_count)),
    metricChip(pcbSame ? "PCB 哈希未改动 ✓" : "PCB 哈希已改变 ✕", pcbSame ? "ok" : "bad"),
    metricChip("标题栏冲突：" + intrusions, intrusions ? "warn" : "ok"),
  );
  if (renamed) metrics.append(metricChip("网络改名：" + renamed + " 处"));
  strip.append(metrics);
  const problems = [
    ["断开的连接", a.broken_connections],
    ["缺失引脚", a.missing_pins],
    ["被合并的网络", a.merged_nets],
    ["标题栏侵入", r.title_block_intrusions],
  ].filter(([, items]) => items && items.length);
  for (const [label, items] of problems) {
    const box = el("div", undefined, "ps-problems");
    box.append(el("strong", label + "（" + items.length + "）"));
    const ul = el("ul");
    for (const it of items.slice(0, 30)) ul.append(el("li", auditItem(it), "mono"));
    if (items.length > 30) ul.append(el("li", "… 另有 " + (items.length - 30) + " 项"));
    box.append(ul);
    strip.append(box);
  }
  nodes.push(strip);

  if ((r.warnings || []).length) {
    const warn = el("div", undefined, "ps-warns");
    for (const w of r.warnings) warn.append(el("p", w, "ps-warn"));
    nodes.push(warn);
  }
  if (renamed) {
    const det = el("details", undefined, "ps-rename");
    det.append(el("summary", "查看网络改名对照（" + renamed + "）"));
    const ul = el("ul", undefined, "mono");
    for (const [from, to] of Object.entries(r.net_rename_map)) ul.append(el("li", from + " → " + to));
    det.append(ul);
    nodes.push(det);
  }

  const bar = el("div", undefined, "ps-result-bar");
  const open = btn("在嘉立创EDA中打开副本", "btn primary sm", "open");
  open.addEventListener("click", () =>
    busyToast(open, async () => {
      await api("/api/open-project", "POST", { project_dir: r.project_dir });
      toast("已在嘉立创EDA中打开副本：" + baseName(r.project_dir), "ok");
    }));
  const copy = btn("复制副本路径", "btn sm", "copy");
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(r.project_path);
      toast("已复制副本路径", "ok");
    } catch {
      toast(r.project_path);
    }
  });
  const path = el("code", r.project_path, "ps-path mono");
  path.title = r.project_path;
  bar.append(open, copy, path);
  nodes.push(bar);

  const grid = el("div", undefined, "ps-compare");
  for (const [label, url, tag] of [
    ["原图（Before）", r.before_svg_url, "只读原图"],
    ["重排副本（After）", r.after_svg_url, passed ? "复核通过" : "未通过复核"],
  ]) {
    const fig = el("figure", undefined, "ps-fig");
    const cap = el("figcaption");
    cap.append(el("strong", label), el("span", tag, "badge" + (label.startsWith("重排") ? (passed ? " ok" : " bad") : "")));
    if (url) {
      const frame = btn("", "ps-frame");
      frame.setAttribute("aria-label", "放大查看" + label);
      const img = el("img");
      img.src = url;
      img.alt = label;
      img.loading = "lazy";
      img.decoding = "async";
      frame.append(img, el("span", undefined, "ps-zoom-hint"));
      frame.lastChild.append(icon("expand"), document.createTextNode("点击放大"));
      frame.addEventListener("click", () => openLightbox(label + " · " + baseName(r.project_dir), url));
      fig.append(cap, frame);
    } else fig.append(cap, el("div", "该预览暂不可用", "ps-frame empty"));
    grid.append(fig);
  }
  nodes.push(grid);
  out.replaceChildren(...nodes);
}
async function busyToast(button, task) {
  button.disabled = true;
  try {
    await task();
  } catch (e) {
    toast(e.message, "bad");
  } finally {
    button.disabled = false;
  }
}
$("ps-restyle-run").addEventListener("click", async () => {
  const source = cleanPath($("ps-src").value);
  if (!source) {
    $("ps-src").focus();
    toast("请先填写或选择目标单页工程目录", "warn");
    return;
  }
  const usePersonal = $("ps-use-personal").getAttribute("aria-checked") === "true";
  const body = {
    source_path: source,
    output_dir: cleanPath($("ps-out").value),
    use_personal_style: usePersonal,
    style_preset: $("ps-preset").value || "modular_netlabel",
    preserve_net_names: $("ps-preserve").checked,
  };
  const usedOnce = usePersonal && personaOnce && Object.keys(personaOnce).length;
  if (usedOnce) body.once = { ...personaOnce };
  const run = $("ps-restyle-run");
  const progress = $("ps-restyle-progress");
  run.disabled = true;
  progress.hidden = false;
  $("ps-restyle-msg").textContent = "正在重排并逐脚复核网表…";
  const t0 = performance.now();
  const ticker = setInterval(() => {
    $("ps-restyle-timer").textContent = ((performance.now() - t0) / 1000).toFixed(1) + " s";
  }, 100);
  try {
    const r = await api("/api/restyle", "POST", body);
    if (usedOnce) consumePersonaOnce();
    renderRestyleResult(r);
    toast(
      r.audit?.passed ? "重排完成，逐脚网表复核通过" : "重排完成，但复核未通过，请查看拦截详情",
      r.audit?.passed ? "ok" : "warn",
    );
    $("ps-restyle-result").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (e) {
    const card = el("div", undefined, "abort-card");
    card.append(
      el("strong", "重排已拦截"),
      el("p", e.message),
      el("p", "常见原因：多页工程、子部件歧义、断线端点或路径不是嘉立创EDA专业版工程目录。原图未被修改。", "muted"),
    );
    $("ps-restyle-result").replaceChildren(card);
  } finally {
    clearInterval(ticker);
    run.disabled = false;
    progress.hidden = true;
  }
});

/* ---- Tab 3: learn from manual edits */
const ACTIONS = [
  ["once", "仅本次"],
  ["save", "保存到个人配置"],
  ["ignore", "忽略"],
];
function setCandAction(i, action) {
  const c = learnCands[i];
  c.action = action;
  // The backend accepts one decision per key: keep sibling candidates for the same key ignored.
  if (action !== "ignore")
    learnCands.forEach((o, j) => {
      if (j !== i && o.key === c.key) o.action = "ignore";
    });
  renderCandidates();
}
function renderCandidates() {
  const card = $("ps-cand-card");
  card.hidden = !learnCands.length && !learnWarnings.length;
  const warn = $("ps-cand-warn");
  warn.replaceChildren(...learnWarnings.map((w) => el("p", w, "ps-warn")));
  const list = $("ps-cand-list");
  list.replaceChildren();
  if (!learnCands.length)
    list.append(el("p", "没有发现可学习的风格差异（仅检测连线、间距、模块框、封装、网络命名等可复用习惯）。", "muted ps-empty-line"));
  learnCands.forEach((c, i) => {
    const row = el("div", undefined, "ps-cand" + (c.action === "ignore" ? " ignored" : ""));
    const main = el("div", undefined, "ps-cand-main");
    const head = el("div", undefined, "ps-cand-head");
    head.append(el("strong", prefLabel(c.key)), el("small", c.key, "mono muted"));
    const diff = el("div", undefined, "ps-diff");
    diff.append(
      el("span", fmtPref(c.key, c.previous), "ps-old"),
      el("span", "→", "ps-arrow"),
      el("span", fmtPref(c.key, c.value), "ps-new"),
    );
    main.append(head, diff);
    if (c.evidence) main.append(el("p", "依据：" + c.evidence, "ps-evidence"));
    if (c.source) main.append(el("small", "来自 " + c.source, "muted"));
    const seg = el("div", undefined, "segmented sm ps-act");
    seg.setAttribute("role", "radiogroup");
    seg.setAttribute("aria-label", prefLabel(c.key) + " 的处理方式");
    for (const [value, label] of ACTIONS) {
      const b = btn(label);
      b.setAttribute("role", "radio");
      b.setAttribute("aria-checked", String(c.action === value));
      b.classList.toggle("on", c.action === value);
      b.dataset.act = value;
      b.addEventListener("click", () => setCandAction(i, value));
      seg.append(b);
    }
    row.append(main, seg);
    list.append(row);
  });
  const counts = { once: 0, save: 0, ignore: 0 };
  for (const c of learnCands) counts[c.action]++;
  $("ps-cand-count").textContent =
    learnCands.length + " 条候选 · 保存 " + counts.save + " · 仅本次 " + counts.once + " · 忽略 " + counts.ignore;
  $("ps-learn-apply").disabled = !learnCands.length;
}
$("ps-learn-run").addEventListener("click", async () => {
  const generated = cleanPath($("ps-gen").value),
    edited = cleanPath($("ps-edit").value);
  if (!generated || !edited) {
    (generated ? $("ps-edit") : $("ps-gen")).focus();
    toast("请同时填写工具生成的原工程目录与手改后的工程目录", "warn");
    return;
  }
  const b = $("ps-learn-run");
  b.disabled = true;
  try {
    const r = await api("/api/style/learn-from-edit", "POST", { generated_dir: generated, edited_dir: edited });
    const seen = new Set();
    learnCands = (r.candidates || []).map((c) => {
      const first = !seen.has(c.key);
      seen.add(c.key);
      return { ...c, action: first ? "save" : "ignore" };
    });
    learnWarnings = r.warnings || [];
    renderCandidates();
    toast(
      learnCands.length ? "发现 " + learnCands.length + " 条候选偏好，请逐条确认" : "未发现可学习的风格差异",
      learnCands.length ? "ok" : "",
    );
    $("ps-cand-card").scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (e) {
    toast("分析失败：" + e.message, "bad");
  } finally {
    b.disabled = false;
  }
});
$("ps-learn-apply").addEventListener("click", async () => {
  const b = $("ps-learn-apply");
  b.disabled = true;
  try {
    const r = await api("/api/style/learn-apply", "POST", { candidates: learnCands.map((c) => ({ ...c })) });
    storePersona(r);
    const once = r.once || {};
    if (Object.keys(once).length) personaOnce = { ...(personaOnce || {}), ...once };
    const saved = learnCands.filter((c) => c.action === "save").length;
    const onceN = Object.keys(once).length;
    learnCands = [];
    learnWarnings = [];
    renderCandidates();
    renderPersona();
    syncPersonaToggles();
    toast(
      "已保存 " +
        saved +
        " 项" +
        (onceN ? "，暂存 " + onceN + " 项仅本次（下一次开启「参考个人工程」的出图或重排生效）" : ""),
      "ok",
    );
  } catch (e) {
    toast("应用失败：" + e.message, "bad");
    b.disabled = false;
  }
});
$("ps-learn-undo").addEventListener("click", async () => {
  const ok = await confirmDialog(
    "撤销上次保存的学习项？",
    "将把最近一批「保存到个人配置」的习惯恢复为学习前的值。",
    "撤销",
  );
  if (!ok) return;
  try {
    storePersona(await api("/api/style/learn-undo", "POST", {}));
    renderPersona();
    syncPersonaToggles();
    toast("已撤销最近一批学习项", "ok");
  } catch (e) {
    toast(e.message, "warn");
  }
});
function renderHistory() {
  const box = $("ps-history");
  box.replaceChildren();
  const history = persona?.history || [];
  $("ps-learn-undo").disabled = !history.length;
  if (personaOnce && Object.keys(personaOnce).length) {
    const once = el("div", undefined, "ps-once");
    once.append(el("strong", "待用的「仅本次」偏好"));
    for (const [k, v] of Object.entries(personaOnce)) once.append(el("span", prefLabel(k) + "：" + fmtPref(k, v), "ps-src"));
    const drop = btn("清除", "btn xs");
    drop.addEventListener("click", consumePersonaOnce);
    once.append(drop);
    box.append(once);
  }
  if (!history.length) {
    box.append(el("p", "还没有保存过学习项。", "muted ps-empty-line"));
    return;
  }
  const ol = el("ol", undefined, "ps-hist");
  history
    .map((h, i) => [h, i])
    .reverse()
    .slice(0, 10)
    .forEach(([h, i], n) => {
      const li = el("li", undefined, n === 0 ? "latest" : "");
      const changes = Object.entries(h.changes || {});
      const top = el("div", undefined, "ps-hist-top");
      top.append(el("strong", "第 " + (i + 1) + " 批 · 保存 " + changes.length + " 项"));
      if (n === 0) top.append(el("span", "可撤销", "badge"));
      li.append(top);
      for (const [k, c] of changes) {
        const prev = h.previous?.[k]?.value;
        li.append(
          el(
            "p",
            prefLabel(k) +
              "：" +
              (prev === c.value || JSON.stringify(prev) === JSON.stringify(c.value)
                ? "保持 " + fmtPref(k, c.value) + "（新增一份证据）"
                : fmtPref(k, prev) + " → " + fmtPref(k, c.value)) +
              (c.source ? " · 来自 " + c.source : ""),
            "ps-hist-line",
          ),
        );
      }
      ol.append(li);
    });
  box.append(ol);
}
function renderPersona() {
  renderHistList();
  renderPrefs();
  renderHistory();
}
renderPersona();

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
  c.lceda_edition = EDITIONS.includes(c.lceda_edition) ? c.lceda_edition : "auto";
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
    x.addEventListener("click", () => {
      draftSettings.fallback_models.splice(i, 1);
      renderSettings();
    });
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
  renderEdition();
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
    b.addEventListener("click", () => {
      if (!draftSettings) return;
      draftSettings.execution_mode = b.dataset.mode;
      renderSettings();
    });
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
/* EDA client edition: auto / mainland (嘉立创EDA) / international (EasyEDA Pro). */
const EDITIONS = ["auto", "mainland", "international"];
const EDITION_NAMES = { mainland: "大陆版 (嘉立创EDA)", international: "国际版 (EasyEDA Pro)" };
function editionChoiceLabel(value) {
  return value === "mainland" || value === "international" ? EDITION_NAMES[value] : "自动检测";
}
function renderEdition() {
  const choice = draftSettings?.lceda_edition || "auto";
  $("lceda-edition")
    .querySelectorAll("button")
    .forEach((b) => {
      const on = b.dataset.edition === choice;
      b.classList.toggle("on", on);
      b.setAttribute("aria-checked", String(on));
      b.tabIndex = on ? 0 : -1;
    });
  const detected = settingsData?.detected_editions || status?.detected_editions || {};
  const box = $("edition-detect");
  box.replaceChildren();
  for (const ed of ["mainland", "international"]) {
    const item = el("span", undefined, "ed-item" + (detected[ed] ? " ok" : ""));
    item.append(
      el("span", undefined, "dot " + (detected[ed] ? "ok" : "idle")),
      document.createTextNode(
        (ed === "mainland" ? "大陆版" : "国际版") + "：" + (detected[ed] ? "已检测" : "未安装"),
      ),
    );
    box.append(item);
  }
  const active = settingsData?.active_lceda_edition;
  box.append(
    el(
      "span",
      "当前生效：" + (active ? EDITION_NAMES[active] : "未检测到客户端（离线模式）"),
      "ed-active",
    ),
  );
  if (choice !== "auto" && !detected[choice] && !draftSettings?.lceda_path)
    box.append(el("span", "本机未检测到所选版本，可在下方手动填写客户端路径", "tag warn"));
}
$("lceda-edition")
  .querySelectorAll("button")
  .forEach((b) => {
    b.addEventListener("click", () => {
      if (!draftSettings) return;
      draftSettings.lceda_edition = b.dataset.edition;
      renderEdition();
      syncSaveBar();
    });
    b.onkeydown = (e) => {
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
      if (!step || !draftSettings) return;
      e.preventDefault();
      const i = EDITIONS.indexOf(draftSettings.lceda_edition || "auto");
      draftSettings.lceda_edition = EDITIONS[(i + step + EDITIONS.length) % EDITIONS.length];
      renderEdition();
      syncSaveBar();
      $("lceda-edition").querySelector('[data-edition="' + draftSettings.lceda_edition + '"]').focus();
    };
  });
$("side-eda-btn").addEventListener("click", () => {
  showView("settings");
  const group = $("set-group-desktop");
  markSettingsNav("set-group-desktop");
  group.scrollIntoView({ behavior: "smooth", block: "start" });
  const row = $("lceda-edition").closest(".set-row");
  row.classList.remove("flash");
  void row.offsetWidth;
  row.classList.add("flash");
});

$("reset-output-root").addEventListener("click", () => {
  if (!draftSettings) return;
  draftSettings.output_root = null;
  renderSettings(true);
});
$("pick-output-root").addEventListener("click", async () => {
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
});
$("settings-discard").addEventListener("click", () => {
  if (!settingsData) return;
  draftSettings = clone(settingsData.settings);
  renderSettings(true);
});
$("settings-save").addEventListener("click", async () => {
  const b = $("settings-save");
  b.disabled = true;
  try {
    settingsData = await api("/api/settings", "POST", normalizeSettings(draftSettings));
    draftSettings = clone(settingsData.settings);
    $("model-choice").dataset.user = "";
    sessionOutputRoot = null;
    await loadStatus();
    renderSettings(true);
    toast(
      "设置已保存 · EDA 客户端：" +
        (settingsData.active_lceda_edition
          ? EDITION_NAMES[settingsData.active_lceda_edition]
          : "未检测到（离线模式）"),
      "ok",
    );
  } catch (e) {
    toast("保存失败：" + e.message, "bad");
    syncSaveBar();
  }
});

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
    b.addEventListener("click", () => {
      const group = $(b.dataset.target);
      if (group.hidden) {
        $("settings-search").value = "";
        $("settings-search").oninput();
      }
      markSettingsNav(b.dataset.target);
      group.scrollIntoView({ behavior: "smooth", block: "start" });
    });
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

/* Local declarative extensions. Changes are saved separately from the settings draft. */
let extensionsSeq = 0;
function updatePresets(data) {
  presets = data;
  for (const select of [wishFields.style_preset, $("ps-preset")]) {
    const previous = select.value;
    select.replaceChildren(...data.styles.map((key) => new Option(styleLabel(key), key)));
    select.value = data.styles.includes(previous) ? previous : "modular_netlabel";
  }
}
function extensionButton(title, action, cls = "btn sm") {
  const button = btn(title, cls);
  button.addEventListener("click", () => busyToast(button, action));
  return button;
}
function extensionRow(name, description, labels = []) {
  const row = el("div", undefined, "set-row stack");
  const info = el("div", undefined, "set-label");
  const heading = el("div", undefined, "extension-labels");
  heading.append(el("strong", name), ...labels.map((label) => el("span", label, "mini-tag")));
  info.append(heading);
  if (description) info.append(el("small", description));
  const actions = el("div", undefined, "set-control wrap");
  row.append(info, actions);
  return { row, info, actions };
}
function extensionStatus(found, yes, no) {
  const state = el("span", undefined, "extension-status");
  state.append(el("span", undefined, "dot " + (found ? "ok" : "idle")), found ? yes : no);
  return state;
}
async function changeExtension(url, body, message, method = "POST") {
  const result = await api(url, method, body);
  await loadExtensions();
  toast(message, "ok");
  return result;
}
function extensionSwitch(item, url) {
  const control = el("label", undefined, "switch");
  const input = el("input");
  input.type = "checkbox";
  input.checked = item.effective_enabled ?? item.enabled;
  input.disabled = item.disabled_reason === "plugin_disabled";
  input.setAttribute("aria-label", "启用 " + item.name);
  input.addEventListener("change", async () => {
    const enabled = input.checked;
    input.disabled = true;
    try {
      await changeExtension(url, { id: item.id, enabled }, item.name + (enabled ? " 已启用" : " 已停用"));
    } catch (err) {
      input.checked = !enabled;
      toast(err.message, "bad");
    } finally {
      input.disabled = false;
    }
  });
  control.append(input, el("span", undefined, "switch-track"));
  return control;
}
function viewExtension(title, content) {
  $("extension-title").textContent = title;
  $("extension-content").textContent = content;
  $("extension-preview").showModal();
}
$("extension-close").addEventListener("click", () => $("extension-preview").close());
function removalButton(item, base, action, explanation) {
  return extensionButton(action, async () => {
    if (!await confirmDialog(action + "「" + item.name + "」？", explanation, action)) return;
    await changeExtension(base + encodeURIComponent(item.id), null, "已" + action + " " + item.name, "DELETE");
  }, "btn sm danger");
}
function pluginRow(plugin) {
  const { row, info, actions } = extensionRow(plugin.name, plugin.description, [
    plugin.skills_count + " Skills", plugin.style_presets_count + " 风格预设", plugin.price_tables_count + " 报价表",
  ]);
  info.append(el("small", plugin.id + " · v" + plugin.version + (plugin.author ? " · " + plugin.author : "")));
  info.title = plugin.install_dir;
  actions.append(
    extensionButton("查看清单", () => viewExtension("plugin.json · " + plugin.id, JSON.stringify(plugin.manifest, null, 2))),
    removalButton(plugin, "/api/extensions/plugins/", "卸载", "同时移除该插件提供的 Skill、风格预设和报价表。源文件保留。"),
    extensionSwitch(plugin, "/api/extensions/plugins/toggle"),
  );
  return row;
}
function builtinRow(module) {
  const { row, actions } = extensionRow(module.name, module.detected || module.hint);
  if (module.id === "builtin-eda-cli") {
    actions.append(extensionButton("配置客户端", () => {
      $("settings-nav").querySelector('[data-target="set-group-desktop"]').click();
    }));
  }
  actions.append(extensionStatus(module.available, "已检测到", "未检测到"));
  return row;
}
function skillRow(skill) {
  const source = skill.source === "builtin" ? "内置" : skill.source === "user" ? "本地" : skill.source.replace("plugin:", "插件 · ");
  const roles = skill.roles.map(role => role === "architect" ? "Architect" : "Critic");
  const { row, info, actions } = extensionRow(skill.name, skill.description, [source, ...roles]);
  info.append(el("small", skill.id + " · " + skill.chars + " 字符"));
  if (skill.disabled_reason === "plugin_disabled") info.append(el("small", "所属插件已停用", "extension-blocked"));
  actions.append(extensionButton("查看 SKILL.md", async () => {
    const detail = await api("/api/extensions/skills/" + encodeURIComponent(skill.id));
    viewExtension("SKILL.md · " + skill.id + " · " + detail.content_chars + " 字符", detail.content);
  }));
  if (skill.source === "user") {
    actions.append(removalButton(skill, "/api/extensions/skills/", "删除", "将删除保存在工作台中的 Skill 副本。此操作无法撤销。"));
  }
  actions.append(extensionSwitch(skill, "/api/extensions/skills/toggle"));
  return row;
}
async function installHost(target, dest) {
  const result = await changeExtension("/api/extensions/skills/install-host", { target, dest, force: true },
    "已安装 eda-persona-layout");
  if (target === "custom") $("host-custom-status").textContent = "已安装 · " + result.path;
}
function hostRow(host) {
  const names = { codex: "Codex", claude: "Claude Code", antigravity: "Antigravity" };
  const { row, actions } = extensionRow(names[host.target], host.path);
  actions.append(extensionStatus(host.installed, "已安装", "未安装"),
    extensionButton("安装 / 更新", () => installHost(host.target)));
  return row;
}
async function loadExtensions() {
  const seq = ++extensionsSeq;
  try {
    const [plugins, skills, data] = await Promise.all([
      api("/api/extensions/plugins"), api("/api/extensions/skills"), api("/api/presets"),
    ]);
    if (seq !== extensionsSeq) return;
    updatePresets(data);
    $("plugin-root").textContent = "本地配置目录 · " + plugins.config_dir;
    $("plugin-list").replaceChildren(...(plugins.installed.length ? plugins.installed.map(pluginRow) :
      [el("div", "尚未安装插件。可展开上方清单规范，下载示例模板后试用。", "set-row extension-empty")]));
    $("builtin-plugins").replaceChildren(...plugins.builtin.map(builtinRow));
    $("skill-list").replaceChildren(...skills.skills.map(skillRow));
    $("skill-hosts").replaceChildren(...skills.hosts.map(hostRow));
    const count = skills.skills.filter(item => item.effective_enabled).length;
    const usage = (role) => skills.active_chars[role] + " / " + skills.active_budget_chars + " 字符";
    $("skill-budget").textContent = "已启用 " + count + " 项 · Architect " + usage("architect") + " · Critic " + usage("critic");
    $("settings-search").dispatchEvent(new Event("input"));
  } catch (err) {
    if (seq === extensionsSeq) toast("读取扩展失败 · " + err.message, "bad");
  }
}
$("extensions-refresh").addEventListener("click", () => busyToast($("extensions-refresh"), loadExtensions));
$("host-install").addEventListener("click", () => busyToast($("host-install"), () =>
  installHost("custom", cleanPath($("host-path").value))));
$("plugin-copy").addEventListener("click", () => busyToast($("plugin-copy"), async () => {
  await navigator.clipboard.writeText($("plugin-example").textContent);
  toast("已复制 plugin.json", "ok");
}));
function bindLocalInstall(button, input, url, success) {
  button.addEventListener("click", () => busyToast(button, async () => {
    const path = cleanPath(input.value);
    if (!path) {
      input.focus();
      throw Error("请先选择或填写本地路径。");
    }
    try {
      await changeExtension(url, { path }, success);
    } catch (err) {
      if (err.code !== "extension_exists") throw err;
      if (!await confirmDialog("更新已安装的扩展？", err.message, "覆盖更新")) return;
      await changeExtension(url, { path, overwrite: true }, success);
    }
  }));
}
bindLocalInstall($("plugin-install"), $("plugin-path"), "/api/extensions/plugins/install", "已安装插件");
bindLocalInstall($("skill-import"), $("skill-path"), "/api/extensions/skills/import", "已导入 Skill");
$("skill-new").addEventListener("click", () => {
  $("skill-form").reset();
  $("skill-error").textContent = "";
  $("skill-dialog").showModal();
});
$("skill-cancel").addEventListener("click", () => $("skill-dialog").close());
$("skill-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const data = { ...Object.fromEntries(form), roles: form.getAll("roles") };
  $("skill-create").disabled = true;
  try {
    if (!data.roles.length) throw Error("请至少选择一个角色。");
    await changeExtension("/api/extensions/skills/create", data, "已创建并启用 Skill");
    $("skill-dialog").close();
  } catch (err) {
    $("skill-error").textContent = err.message;
  } finally {
    $("skill-create").disabled = false;
  }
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
      b.addEventListener("click", () => applySlot(o.ref));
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
    if (p.note) title.append(el("small", "· " + p.note, "ms-note ellipsis"));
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
      b.addEventListener("click", () => applySlot(ref));
      grid.append(b);
    }
    sec.append(title, grid);
    nodes.push(sec);
  }
  if (!catalog.length) {
    const empty = el("div", undefined, "ms-empty");
    empty.append(el("p", "尚未配置任何供应商，请先添加供应商并获取模型列表。"));
    const go = btn("前往供应商管理", "btn primary sm", "plug");
    go.addEventListener("click", () => {
      $("model-selector").close();
      showView("providers");
    });
    empty.append(go);
    nodes.push(empty);
  } else if (!nodes.length) nodes.push(el("p", "没有匹配的模型", "ms-empty"));
  list.replaceChildren(...nodes);
}
$("ms-query").oninput = renderModelSelector;
$("ms-close").addEventListener("click", () => $("model-selector").close());
$("model-selector").addEventListener("click", (event) => {
  if (event.target === $("model-selector")) $("model-selector").close();
});
document.querySelectorAll(".pick-model").forEach((b) => {
  b.addEventListener("click", () => openModelSelector(b.dataset.slot));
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
$("show-key").addEventListener("click", () => {
  const show = fields.api_key.type === "password";
  fields.api_key.type = show ? "text" : "password";
  $("show-key").setAttribute("aria-pressed", String(show));
  $("show-key").setAttribute("aria-label", show ? "隐藏密钥" : "显示密钥");
  $("show-key").textContent = show ? "隐藏" : "显示";
});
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
$("add-model").addEventListener("click", () => {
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
});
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
$("fetch-models").addEventListener("click", (e) => probe(e.currentTarget, true));
$("test-draft").addEventListener("click", (e) => probe(e.currentTarget, false));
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
for (const button of [$("close"), $("cancel")]) button.addEventListener("click", () => $("editor").close());
$("add").addEventListener("click", () =>
  edit({ api_style: "openai_compatible", model: "gpt-4.1-mini", enabled_for_eval: true }));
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
    b.addEventListener("click", () => edit(p));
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
    updatePresets(await api("/api/presets"));
  } catch (e) {
    notice(e.message, "bad");
  }
  tasks.push(loadPersona(true));
  presets.cases.forEach((c, i) => $("cases").append(check("case_ids", c.case_id, c.title, i === 0)));
  if (!presets.cases.length)
    $("cases").append(el("p", "当前目录没有案例，请从含 cases 的仓库目录启动控制台。", "muted"));
  await Promise.all(tasks);
}
init().catch((e) => notice(e.message, "bad"));
