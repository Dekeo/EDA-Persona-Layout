"use strict";
const $ = (id) => document.getElementById(id);
const form = $("provider-form"),
  fields = form.elements;
let providers, presets;
let mapped = new Set(), discovered = [], editId = 0;
const latency = new Map();

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function notice(message = "") {
  $("status").textContent = message;
  $("status").hidden = !message;
}
async function api(path, method = "GET", data) {
  const opts = { method };
  if (method === "POST") {
    opts.headers = { "Content-Type": "application/json" };
    opts.body = JSON.stringify(data ?? {});
  }
  const response = await fetch(path, opts);
  const result = await response.json();
  if (!response.ok) throw Error(result.error || "请求失败");
  return result;
}
async function busy(button, action) {
  button.disabled = true;
  notice();
  try {
    await action();
  } catch (e) {
    notice(e.message);
  } finally {
    button.disabled = false;
  }
}
function action(label, handler) {
  const btn = el("button", label);
  btn.type = "button";
  btn.onclick = () => busy(btn, handler);
  return btn;
}
function table(headers, rows) {
  const wrap = el("div", undefined, "tablewrap"),
    t = el("table");
  const tr = t.createTHead().insertRow();
  headers.forEach((h) => tr.append(el("th", h)));
  const body = t.createTBody();
  for (const row of rows) {
    const r = body.insertRow();
    row.forEach((cell) => r.append(el("td", cell)));
  }
  wrap.append(t);
  return wrap;
}
function check(name, value, label, selected) {
  const node = el("label", undefined, "check"),
    input = el("input");
  Object.assign(input, { type: "checkbox", name, value, checked: selected });
  node.append(input, document.createTextNode(label));
  return node;
}
function edit(profile, existing = false) {
  editId++;
  form.reset();
  mapped = new Set(profile.models || []);
  discovered = [];
  fields.api_key.type = "password";
  $("show-key").setAttribute("aria-pressed", "false");
  $("show-key").setAttribute("aria-label", "显示密钥");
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
  if (!existing) fields.name.value = "";
  fields.name.readOnly = existing;
  fields.api_key.placeholder =
    existing && profile.has_key ? "留空保留现有凭据" : "输入密钥或使用环境变量";
  fields.full_url.checked = profile.full_url;
  fields.enabled_for_eval.checked = profile.enabled_for_eval;
  fields.prefix_mode.value =
    profile.auth_prefix == null ? "auto" : profile.auth_prefix === "" ? "none" : "custom";
  fields.prefix_mode.onchange();
  form.querySelector("details").open = false;
  updateHint();
  renderModels();
  $("editor").showModal();
  (existing ? fields.note : fields.name).focus();
}
fields.prefix_mode.onchange = () => {
  $("custom-prefix").hidden = fields.prefix_mode.value !== "custom";
};
function updateHint() {
  const style = fields.api_style.selectedOptions[0].textContent;
  $("protocol-hint").textContent = style + " · " + (fields.api_style.value === "mock"
    ? "离线运行" : fields.full_url.checked ? "生成请求使用完整地址" : "按协议自动补全请求路径");
}
fields.full_url.onchange = fields.api_style.onchange = updateHint;
$("show-key").onclick = () => {
  const show = fields.api_key.type === "password";
  fields.api_key.type = show ? "text" : "password";
  $("show-key").setAttribute("aria-pressed", String(show));
  $("show-key").setAttribute("aria-label", show ? "隐藏密钥" : "显示密钥");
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
  const placeholder = new Option(
    filtered.length
      ? "下拉选择模型（共 " + filtered.length + " 个可选）"
      : discovered.length
        ? "无匹配模型，请清空搜索词"
        : "点击「获取模型列表」拉取可选模型",
    "",
  );
  picker.append(placeholder);
  for (const name of filtered) {
    const opt = new Option(name === fields.model.value ? name + "（当前默认）" : name, name);
    if (name === fields.model.value) opt.selected = true;
    picker.append(opt);
    const row = el("div", undefined, "model-row");
    row.append(el("span", name));
    if (name === fields.model.value) row.append(el("small", "默认模型"));
    else {
      row.append(action("设为默认", () => {
        if (fields.model.value) mapped.add(fields.model.value);
        fields.model.value = name;
        mapped.add(name);
        renderModels();
      }));
      row.append(action(mapped.has(name) ? "移除" : "添加", () => {
        if (mapped.has(name)) mapped.delete(name);
        else mapped.add(name);
        renderModels();
      }));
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
  const query = $("model-query"), id = query.value.trim();
  if (!id) { query.focus(); return; }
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
    data.prefix_mode === "auto"
      ? null
      : data.prefix_mode === "none"
        ? ""
        : fields.auth_prefix.value;
  delete data.prefix_mode;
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
      $("form-error").textContent = msg;
      $("model-picker").scrollIntoView({ block: "nearest", behavior: "smooth" });
    } else {
      if (Array.isArray(result.models) && result.models.length) {
        discovered = result.models;
        renderModels();
        setInlineStatus("models-status", "已自动发现 " + discovered.length + " 个模型，可在下方下拉框选择", "ok");
      }
      const msg = result.ok
        ? "✓ " + result.latency_ms.toFixed(1) + " ms · " + (result.message || "连通正常")
        : "✗ " + (result.message || "测速失败");
      setInlineStatus("ping-status", msg, result.ok ? "ok" : "bad");
      $("form-error").textContent = result.ok ? result.latency_ms.toFixed(1) + " ms" : result.message;
    }
  } catch (e) {
    if (current === editId) {
      setInlineStatus(statusId, "✗ " + e.message, "bad");
      $("form-error").textContent = e.message;
    }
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
  const button = event.submitter;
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
$("add").onclick = () => edit({ api_style: "openai_compatible", model: "gpt-4.1-mini", enabled_for_eval: true });
$("editor").addEventListener("close", () => { fields.api_key.value = ""; editId++; });
document.querySelectorAll("[data-tab]").forEach((btn) => {
  btn.onclick = () => {
    notice();
    document.querySelectorAll("[data-tab]").forEach((tab) => {
      $(tab.dataset.tab).hidden = tab !== btn;
      if (tab === btn) tab.setAttribute("aria-current", "page");
      else tab.removeAttribute("aria-current");
    });
  };
});

async function refresh() {
  providers = await api("/api/providers");
  const cards = $("cards"),
    choices = $("choices");
  cards.replaceChildren();
  choices.replaceChildren();
  $("wish-form").elements.provider.options[1].disabled = !providers.active_profile;
  if (!providers.active_profile) $("wish-form").elements.provider.value = "mock";
  providers.profiles.forEach((p) => {
    const active = p.name === providers.active_profile;
    const path = "/api/providers/" + encodeURIComponent(p.name);
    const card = el("article", undefined, "card" + (active ? " active" : ""));
    const top = el("div", undefined, "cardtop");
    top.append(el("h3", p.name));
    if (active) top.append(el("span", "当前激活", "badge"));
    card.append(top, el("p", p.vendor + " / " + p.model), el("small", p.note || p.api_style));
    const buttons = el("div", undefined, "row");
    const ping = latency.get(p.name);
    if (ping)
      card.append(
        el(
          "p",
          ping.ok ? ping.latency_ms.toFixed(1) + " ms" : ping.message,
          ping.ok ? "badge" : "badge bad",
        ),
      );
    buttons.append(
      action("测速", async () => {
        latency.set(p.name, await api(path + "/test", "POST"));
        await refresh();
      }),
    );
    if (!active)
      buttons.append(
        action("激活", async () => {
          await api(path + "/activate", "POST");
          await refresh();
        }),
      );
    buttons.append(
      action("编辑", () => edit(p, true)),
      action("删除", async () => {
        if (confirm("删除供应商「" + p.name + "」？")) {
          await api(path, "DELETE");
          latency.delete(p.name);
          await refresh();
        }
      }),
    );
    card.append(buttons);
    cards.append(card);
    if (p.enabled_for_eval) {
      const group = el("details");
      group.open = true;
      group.append(el("summary", p.name));
      for (const model of new Set([p.model, ...p.models]))
        group.append(check("selections", JSON.stringify({profile: p.name, model}), model, true));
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
    const btn = action("", () => edit(p));
    btn.className = "preset";
    const label = el("span");
    label.append(el("strong", p.vendor), el("small", p.model));
    btn.append(el("span", p.vendor.slice(0, 2).toUpperCase(), "icon"), label);
    $("presets").append(btn);
    $("vendors").append(new Option(p.vendor));
  });
}

function showTraces(traces) {
  if (!traces.length) return;
  $("traces").replaceChildren(
    table(
      ["角色", "状态", "步骤", "耗时"],
      traces.map((s) => [s.agent, s.status, s.summary, Math.round(s.duration_ms) + " ms"]),
    ),
  );
}
const lightbox = $("lightbox");
let zoom = 1;
function setZoom(value) {
  zoom = Math.min(6, Math.max(0.25, value));
  $("lightbox-img").style.width = (zoom * 100) + "%";
}
$("zoom-in").onclick = () => setZoom(zoom * 1.25);
$("zoom-out").onclick = () => setZoom(zoom / 1.25);
$("zoom-reset").onclick = () => setZoom(1);
$("lightbox-close").onclick = () => lightbox.close();
lightbox.onclick = (event) => {
  if (event.target === lightbox) {
    const box = lightbox.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right ||
        event.clientY < box.top || event.clientY > box.bottom) lightbox.close();
  }
};
$("close-wish-result").onclick = () => {
  $("wish-result").hidden = true;
  $("wish-form").querySelector("textarea").focus({preventScroll:true});
  $("wish-form").scrollIntoView({behavior:"smooth"});
};
function deliveryActions(r) {
  const bar = el("div", undefined, "delivery-actions");
  const status = el("span");
  status.setAttribute("role", "status");
  const open = action("🚀 在嘉立创EDA中打开工程", async () => {
    try {
      await api("/api/open-project", "POST", {project_dir:r.project_dir});
      status.textContent = "已在嘉立创EDA中打开工程";
    } catch (e) { status.textContent = e.message; }
  });
  open.classList.add("primary");
  const download = el("a", "📦 下载 .eprj3 工程包 (.zip)");
  download.href = "/api/download-project?id=" + encodeURIComponent(r.run_id);
  download.download = "";
  const copy = action("📂 复制工程路径", async () => {
    await navigator.clipboard.writeText(r.project_dir);
    copy.textContent = "已复制";
  });
  bar.append(open, download, copy, status);
  return bar;
}
function showDelivery(r) {
  const d = $("delivery"),
    report = r.critic_report;
  d.replaceChildren();
  if (r.project_dir) d.append(deliveryActions(r));
  d.append(el("h2", r.ok ? "设计预览" : "生成中止"));
  const gallery = el("div", undefined, "gallery");
  for (const [key, title] of [
    ["sch_preview", "原理图"],
    ["pcb_preview", "PCB 布局"],
    ["enclosure_preview", "板壳叠加"],
  ]) {
    if (!r.previews[key]) continue;
    const fig = el("figure"),
      img = el("img"),
      link = el("button");
    img.src = r.previews[key];
    img.alt = title;
    link.onclick = () => {
      $("lightbox-title").textContent = title;
      $("lightbox-img").src = $("lightbox-original").href = img.src;
      $("lightbox-img").alt = title;
      setZoom(1);
      lightbox.showModal();
    };
    link.append(img);
    fig.append(el("figcaption", title), link);
    gallery.append(fig);
  }
  d.append(gallery);
  if (r.metrics.overall_score != null)
    d.append(
      el("h2", "布局指标"),
      table(
        ["布局评分", "飞线总长", "预计交叉"],
        [
          [
            r.metrics.overall_score.toFixed(2),
            r.metrics.total_ratline_length_mm.toFixed(2) + " mm",
            r.metrics.estimated_ratline_crossings,
          ],
        ],
      ),
    );
  d.append(
    el("h2", "Critic 审查"),
    table(
      ["P0", "P1", "P2", "P3"],
      [["P0", "P1", "P2", "P3"].map((s) => report.summary_by_severity[s] ?? 0)],
    ),
  );
  const findings = Object.entries(report.findings_by_designator).flatMap(([ref, items]) =>
    items.map((i) => [ref, i.severity, i.code, i.message]),
  );
  if (findings.length) d.append(table(["器件", "等级", "规则", "说明"], findings));
  d.append(el("p", "输出目录 · " + r.output_dir, "muted"));
  const links = el("div", undefined, "gridlinks");
  if (r.project_dir) links.append(el("p", "解压工程包后，在工程目录打开 " + r.artifacts.eprj3.split(/[\\/]/).pop()));
  Object.entries(r.previews).forEach(([name, url]) => {
    const a = el("a", name);
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener";
    links.append(a);
  });
  d.append(links);
}
$("wish-form").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const data = Object.fromEntries(new FormData(e.target));
    data.progress_id = crypto.randomUUID();
    $("wish-result").hidden = false;
    $("delivery").replaceChildren();
    $("traces").textContent = "正在运行五角色工作流…";
    let running = true;
    const poll = async () => {
      try {
        const p = await api("/api/progress?id=" + data.progress_id);
        if (running) showTraces(p.traces);
      } catch {
        /* The final response carries the complete trace. */
      }
      if (running) setTimeout(poll, 600);
    };
    poll();
    try {
      const r = await api("/api/wish", "POST", data);
      showTraces(r.traces);
      showDelivery(r);
    } catch (e) {
      $("traces").textContent = "生成请求失败";
      throw e;
    } finally {
      running = false;
    }
  });
};
$("eval-form").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const data = new FormData(e.target);
    const selected = { selections: data.getAll("selections").map((s) => JSON.parse(s)), case_ids: data.getAll("case_ids") };
    if (!selected.selections.length || !selected.case_ids.length)
      throw Error("请选择至少一个模型和一个案例");
    $("ranking").replaceChildren(el("p", "正在运行所选案例…", "muted"));
    try {
      const r = await api("/api/eval-saved", "POST", selected);
      const rows = r.models.sort(
        (a, b) => b.passed_cases - a.passed_cases || a.total_latency_ms - b.total_latency_ms,
      );
      $("ranking").replaceChildren(
        el("h2", "评测结果 · v" + r.app_version),
        el("p", "通过所选案例的独立厂商数：" + r.passed_vendors),
        table(
          ["配置 / 厂商", "模型", "通过案例", "通过率", "总耗时", "模型请求"],
          rows.map((m) => [
            [m.profile_name, m.vendor].filter(Boolean).join(" / "),
            m.model,
            m.passed_cases + "/" + m.total_cases,
            Math.round((100 * m.passed_cases) / m.total_cases) + "%",
            Math.round(m.total_latency_ms) + " ms",
            m.model_requests,
          ]),
        ),
      );
    } catch (e) {
      $("ranking").replaceChildren();
      throw e;
    }
  });
};

async function init() {
  await refresh();
  presets = await api("/api/presets");
  const select = $("wish-form").elements.style_preset;
  presets.styles.forEach((s) => select.add(new Option(presets.style_labels[s], s)));
  select.value = "modular_netlabel";
  presets.cases.forEach((c, i) =>
    $("cases").append(check("case_ids", c.case_id, c.title, i === 0)),
  );
  if (!presets.cases.length)
    $("cases").textContent = "当前目录没有案例，请从含 cases 的仓库目录启动控制台。";
}
init().catch((e) => notice(e.message));
