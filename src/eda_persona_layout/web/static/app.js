"use strict";
const $ = (id) => document.getElementById(id);
const form = $("provider-form"),
  fields = form.elements;
let providers, presets;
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
  form.reset();
  $("form-title").textContent = existing ? "编辑供应商" : "添加新供应商";
  $("form-error").textContent = "";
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
  form.querySelector("details").open = !fields.model.value;
  $("editor").showModal();
  (existing ? fields.note : fields.name).focus();
}
fields.prefix_mode.onchange = () => {
  $("custom-prefix").hidden = fields.prefix_mode.value !== "custom";
};
fields.vendor.onchange = () => {
  const p = providers.presets.find((p) => p.vendor === fields.vendor.value);
  if (p && !fields.name.readOnly) {
    for (const k of ["model", "base_url", "api_style", "api_key_env"]) fields[k].value = p[k] ?? "";
  }
};
fields.model.oninvalid = () => {
  form.querySelector("details").open = true;
};
form.onsubmit = async (event) => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(form));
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
$("add").onclick = () => edit({ api_style: "openai_compatible", enabled_for_eval: true });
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
    if (p.enabled_for_eval)
      choices.append(check("profiles", p.name, p.name + " · " + p.model, true));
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
function showDelivery(r) {
  const d = $("delivery"),
    report = r.critic_report;
  d.replaceChildren(el("h2", r.ok ? "设计预览" : "生成中止"));
  const gallery = el("div", undefined, "gallery");
  for (const [key, title] of [
    ["sch_preview", "原理图"],
    ["pcb_preview", "PCB 布局"],
    ["enclosure_preview", "板壳叠加"],
  ]) {
    if (!r.previews[key]) continue;
    const fig = el("figure"),
      img = el("img"),
      link = el("a");
    img.src = r.previews[key];
    img.alt = title;
    link.href = img.src;
    link.target = "_blank";
    link.rel = "noopener";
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
    const selected = { profiles: data.getAll("profiles"), case_ids: data.getAll("case_ids") };
    if (!selected.profiles.length || !selected.case_ids.length)
      throw Error("请选择至少一个供应商和一个案例");
    $("ranking").replaceChildren(el("p", "正在运行所选案例…", "muted"));
    try {
      const r = await api("/api/eval-saved", "POST", selected);
      const rows = r.models.sort(
        (a, b) => b.passed_cases - a.passed_cases || a.total_latency_ms - b.total_latency_ms,
      );
      $("ranking").replaceChildren(
        el("h2", "评测结果 · v" + r.app_version),
        table(
          ["供应商", "模型", "通过案例", "通过率", "总耗时", "模型请求"],
          rows.map((m) => [
            m.profile_name || m.vendor,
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
