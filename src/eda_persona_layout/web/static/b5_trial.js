/* Ten-pad teaching fixture only. An inspection or real part has no session. */
window.BoardFitTrial = async ctx => {
  "use strict";
  const {
    data, report, staticView, draw, $, el, div, p, small, bold, chip, tag, quote, hash,
    bullets, label, link, btn, toggle, group, box, details, split, row, keyVal, metric, unit,
    head, note, table, select, figure, period, margins, message, attempt, redraw, api, jump, decision,
    num, signed, safeLink,
  } = ctx;
  const names = list => list?.length ? list.join("、") : "无";
  const delta = d => d ? d.map(v => signed(v)).join(" / ") + " mm" : "未计算";
  const capLabel = v => v === null ? "未另加限制" :
    Number.isFinite(v) ? num(v, Number(v.toFixed(3)) === v ? 3 : 6) + " mm" : "缺少记录";
  let ranking = report?.ranking, session, preview, pendingPreview, declined, invalid = false;
  let selected = ranking?.recommended, mark = "", view = "face", position = "final";
  let text = data.text, protect = [], useModel = false, changed = false;
  let amendment = "", scopeError = "";
  let current = report?.reviews.shift, archive, editable, uncertain = false;
  let layer = "diff", net = "", zoom = false, record = "shift", witness = 0;
  const validReview = () => current && !uncertain && (!current.stale || current.historical_only)
    && current.audit.passed;
  const fixed = window.BoardFitMount(ctx, () => validReview() ? current : null);
  const travel = window.BoardFitTravel(ctx, () => ({
    ranking, session, ok: !changed && !invalid && !preview,
  }));
  const selectKey = key => {
    selected = key;
    const candidate = card();
    const focus = candidate?.issues[0]?.focus;
    view = focus?.view || "face";
    mark = focus?.mark || "center";
    position = "final";
  };
  const card = () => ranking?.candidates.find(x => x.key === selected);
  const canPreview = () => session && !changed && !invalid && ranking?.scope.preview_only === false
    && ranking.scope.approval?.state === "request"
    && ranking.scope.clarifications?.length === 0 && card()?.status === "eligible";
  // Keep only an opaque comparison handle in this tab. Never store the text,
  // plan ID, approval digest or either checkbox. A reload revokes any preview.
  const handle = "boardfit-b5-comparison";
  let reloadNotice = "", revoking = null;
  if (!staticView) {
    window.addEventListener("pagehide", () => {
      if (!session || (!pendingPreview && !preview?.id)) return;
      const url = "/api/boardfit/b5-discard";
      const body = JSON.stringify(pendingPreview || {...session, id: preview.id});
      pendingPreview = preview = null;
      if (!navigator.sendBeacon?.(url, new Blob([body], {type: "application/json"}))) {
        fetch(url, {method: "POST", keepalive: true, headers: {"Content-Type": "application/json"}, body}).catch(() => {});
      }
    });
    window.addEventListener("pageshow", event => {
      if (event.persisted && session) redraw(true);
    });
  }
  function remember() {
    if (staticView) return;
    try {
      if (session) sessionStorage.setItem(handle, JSON.stringify({...session, changed}));
      else sessionStorage.removeItem(handle);
    } catch {
      reloadNotice = "浏览器未启用标签页存储。刷新后请重新输入需求并比选。";
    }
  }
  if (!staticView) {
    try {
      const saved = JSON.parse(sessionStorage.getItem(handle));
      if (saved) {
        const result = await api("refresh", {session: saved.session, revision: saved.revision});
        session = {session: result.session, revision: result.revision};
        ranking = result.ranking;
        text = ranking.scope.text;
        protect = ranking.protected;
        selected = ranking.recommended || ranking.candidates[0].key;
        changed = saved.changed === true || result.requires_rank === true;
        amendment = result.amending || "";
        if (changed && !result.requires_rank) {
          // A reload can interrupt dispatch of the first edit. Keep the old
          // page unusable even if session storage is subsequently cleared.
          const locked = await api("edit", session);
          session.revision = locked.revision;
          amendment = locked.amending || "";
        }
        if (amendment === "connector") text = connectorText(ranking.scope);
        reloadNotice = amendment ? "仍在补充原比选条件。未提交的文字已清除。请复核原话后重新提交，或撤回补充。" :
          changed ? "刷新后仅保留上次提交的要求。请重新输入未提交的变更并比选。" :
          "已恢复上次比选。刷新前的预览和确认已失效。";
        remember();
      }
    } catch {
      ranking = session = null;
      reloadNotice = "无法恢复上次比选。请新建合成原板并重新输入要求。";
      remember();
    }
  }
  if (ranking) selectKey(selected);
  function start() {
    attempt("新建十焊盘合成原板，核对七个候选…", async () => {
      const result = await api("open");
      revoking = null;
      session = {session: result.session, revision: result.revision};
      ranking = result.ranking;
      text = ranking.scope.text;
      useModel = false;
      amendment = "";
      scopeError = "";
      declined = null;
      reloadNotice = "";
      changed = invalid = false;
      protect = [];
      remember();
      selectKey(ranking.recommended || ranking.candidates[0].key);
      redraw(true);
    });
  }

  function chooseKey(key) {
    if (changed || invalid || preview) return;
    selectKey(key);
    redraw();
  }
  function revokeOnEdit() {
    if (changed) return;
    reloadNotice = "";
    changed = true;
    remember();
    // Send only the handle and amendment reference, once per edit session. Typing never
    // transmits unpublished text or waits for a geometry calculation.
    const previous = session;
    const link = amendment ? {amend:{kind:amendment,review_digest:ranking.review_digest}} : {};
    revoking = api("edit", {...previous, ...link}).then(locked => {
      if (session !== previous) return;
      previous.revision = locked.revision;
      if (locked.amending && amendment !== locked.amending) {
        const input = $("instruction");
        const wasActive = input && document.activeElement === input;
        const caret = input?.selectionStart;
        amendment = locked.amending;
        redraw();
        if (wasActive && $("instruction")) {
          $("instruction").focus({preventScroll:true});
          $("instruction").setSelectionRange(caret,caret);
        }
      }
      remember();
    }).catch(error => {
      if (session !== previous) return;
      invalid = true;
      if ($("scope-edit")) redraw();
      message("未收到撤销回执。请核对已有记录并重建合成原板。" + error.message, true);
      return error;
    });
  }
  async function afterEdit() {
    const error = await revoking;
    if (error) throw error;
  }
  const live = event => event.currentTarget.isConnected && $(event.currentTarget.id) === event.currentTarget;
  function processScope(event) {
    if (!live(event) || preview) return;
    attempt("重新核对原板、原壳、文字范围和走线约束…", async () => {
      invalid = true;
      scopeError = "";
      try {
        await afterEdit();
        const update = amendment ? {amend: {kind: amendment, review_digest: ranking.review_digest}} : {};
        const result = await api("rank", {...session, text, protected: protect, use_model: useModel, ...update});
        session.revision = result.revision;
        ranking = result.ranking;
        amendment = "";
        revoking = null;
        invalid = changed = false;
        reloadNotice = "";
        remember();
        selectKey(ranking.recommended || ranking.candidates[0].key);
      } catch (error) {
        if (error.status !== 400 || !changed) throw error;
        scopeError = error.message;
      } finally {
        redraw();
        if (scopeError) $("scope-problem")?.scrollIntoView({block: "center"});
        if (!invalid && ranking.amendment) {
          $("scope-edit").open = false;
          $("scope-summary").scrollIntoView({block: "start"});
        }
      }
    });
  }

  function decline(event) {
    if (!live(event)) return;
    attempt("撤销本次比选…", async () => {
      await afterEdit();
      declined = await api("decline", session);
      revoking = null;
      ranking = session = preview = null;
      amendment = "";
      reloadNotice = "";
      remember();
      redraw(true);
    });
  }
  function prepare(event) {
    if (!live(event) || preview || !canPreview() || !$("scope-ok")?.checked) return;
    attempt("复核计划、冻结材料摘要…", async () => {
      const request = {...session, request_id: crypto.randomUUID().replaceAll("-", "")};
      pendingPreview = request;
      try {
        const next = await api("preview", {
          ...request, review_digest: ranking.review_digest, key: selected, approve_scope: true,
        });
        if (pendingPreview !== request) {
          await api("discard", {...session, id: next.id});
          return;
        }
        preview = next;
      } finally {
        if (pendingPreview === request) pendingPreview = null;
      }
      redraw(true);
      window.scrollTo(0, 0);
    });
  }
  function discard(event) {
    if (!live(event) || !preview) return;
    attempt("取消预览…", async () => {
      const prior = preview;
      preview = null;
      try {
        await api("discard", {...session, id: prior.id});
      } finally {
        redraw(true);
      }
    });
  }
  function save(event) {
    if (!live(event) || !preview || !canPreview() || preview.key !== selected ||
        preview.review_digest !== ranking.review_digest || !$("save-ok")?.checked) return;
    attempt("写入独立合成副本，再从磁盘读取原理图、PCB 和附件…", async () => {
      const payload = {...session, id: preview.id, approval_digest: preview.approval_digest};
      preview = null;
      try {
        const result = await api("save", payload);
        loadView(result);
        session = ranking = archive = declined = null;
        reloadNotice = "";
        remember();
        jump("readback");
      } catch (error) {
        invalid = true;
        redraw(true);
        throw error;
      }
    });
  }

  function opening() {
    return [
      head("换哪一款，改动最小？", "真实器件筛查停在只读。这里使用独立的十焊盘合成夹具演示试改。", chip("合成演示", "fixture")),
      reloadNotice && note(reloadNotice, "amber"),
      declined && note(declined.source_unchanged && !declined.copy_created
        ? "已拒绝全部候选。原板摘要未变，未生成候选副本。" : "已撤销。请核对原板的摘要。"),
      current && note(["已有保存记录。", link("readback", "回到磁盘回读", "quiet"),
        validReview() && current.reading && link("reading", "查看当时的原话", "quiet")]),
      split(figure("合成原壳  /  J1",
        draw.face(data.intro.states.original, data.intro.states.direct),
        [["cut", "固定开孔"], ["old", data.intro.models.original], ["part", data.intro.models.candidate]],
        "独立合成原板，固定焊盘 7–10 连接 SHIELD。"),
      el("section", "verdict", chip("BF-SYNTH-6+4", "fixture"), el("h2", "", "只允许改 J1 和必要走线"),
        p(data.text, "explain"),
        bullets(["锁住外壳、板框、安装孔、按键与灯窗。", "逐枚核对六个触点和四个固定焊盘。", "比选时不生成可写计划。"]),
        btn("start-ranking", "新建合成原板并比选", start, "primary full"),
        link("readback", "打开已有评审记录", "quiet"))),
    ];
  }

  function advice(ranking) {
    const a = ranking.advice;
    return details("read-text", "文字解析与来源 · " + (a.status === "observed" ? "本机模型 + 规则" : "规则核对"),
      p("模型只提取原文意见。约束按原板和规则计算，改动范围需人工确认。", "hint"),
      link("reading", "逐项核对原话 ↗", "quiet"),
      a.status === "failed" && note(a.reason, "amber"),
      keyVal([
        ["规则提及", names(ranking.scope.mentioned)],
        ["锁定 J1", ranking.scope.locked ? "是" : "否"],
        ["只读指令", ranking.scope.preview_only ? "是" : "否"],
        ["指定型号", names(ranking.scope.requested_models)],
        ["排除型号", names(ranking.scope.excluded_models)],
        ["位移上限", capLabel(ranking.scope.max_shift_mm)],
        ["模型", a.model || "未运行本机模型"],
        ["模型差异", names(a.differences)],
        ["人工更正", Object.keys(a.human_corrections || {}).length ? quote(a.human_corrections) : "无"],
        ["Mock", a.mock ? "有" : "未使用"],
      ]),
      a.raw && details("advice-observation", "模型原文 · 仅供核对", quote(a.raw), hash(a.sha256)),
      details("scope-intent", "规则推算、保护与明确锁定", quote(ranking.scope.intent)));
  }

  // A text diff is only explanatory. All constraints and applicability come
  // back from a new server comparison. Use code points for emoji and CJK.
  function briefDiff(before, after) {
    const a = Array.from(before), b = Array.from(after);
    let left = 0, tail = 0;
    while (left < Math.min(a.length, b.length) && a[left] === b[left]) left++;
    while (left + tail < Math.min(a.length, b.length) &&
      a[a.length - tail - 1] === b[b.length - tail - 1]) tail++;
    function line(title, chars, kind) {
      const right = chars.length - tail;
      return div("brief-change", small(title), el("p", "",
        chars.slice(0, left).join(""), right > left && el(kind, "", chars.slice(left, right).join("")),
        chars.slice(right).join("")));
    }
    return [line("原话", a, "del"), line("更新后", b, "ins")];
  }
  function changeRecord(change) {
    if (!change) return null;
    const {before, after} = change;
    const limit = v => v.approval.edge ? "对象待澄清" : capLabel(v.max_shift_mm);
    const labels = {pending:"等待批准", analysis:"仅分析", request:"可申请副本预览", clarify:"待澄清"};
    const phrase = change.kind === "connector" ? "位移对象已明确为 J1" : "已更新审批依据";
    const head = phrase + "，" + labels[before.approval.state] + " → " + labels[after.approval.state];
    return details("amendment-record", head, div("brief-changes", briefDiff(before.text, after.text)),
      keyVal([["位移上限", limit(before) + " → " + limit(after)],
        ["原保护网络", names(before.protected_nets)], ["现保护网络", names(after.protected_nets)],
        ["上次比选", hash(change.previous_digest)]]),
      p("更新记录只说明工单内容的变化。请另行核实实际审批文件。", "hint"));
  }
  function connectorText(s) {
    const chars = Array.from(s.text), edge = s.approval.edge;
    if (!edge || chars.slice(edge.start, edge.end).join("") !== edge.text) {
      throw new Error("板边位置与原文不符，请重建比选。");
    }
    chars.splice(edge.start, 0, s.ref + " 沿");
    return chars.join("");
  }
  function beginAmendment(event, kind) {
    if (!live(event) || changed || invalid || !session || preview) return;
    const s = ranking.scope, chars = Array.from(s.text);
    amendment = kind;
    text = kind === "connector" ? connectorText(s) : s.text;
    revokeOnEdit();
    redraw();
    const input = $("instruction");
    input.focus({preventScroll:true});
    if (kind === "authority") {
      const item = s.approval.events.find(e => e.timing !== "stated");
      if (item) {
        // A sheet decision spans intervening columns. Select just its
        // answer so replacing a value cannot erase names or other limits.
        const focus = item.answer || (item.field ? {start:item.end,text:""} : item);
        const start = chars.slice(0, focus.start).join("").length;
        input.setSelectionRange(start, start + focus.text.length);
      }
    }
    $("scope-edit").scrollIntoView({block:"nearest"});
  }
  function withdrawAmendment(event) {
    if (!live(event) || !amendment || !session || preview) return;
    attempt("撤回补充，重新核对服务端留存的原话…", async () => {
      await afterEdit();
      const result = await api("edit", {...session,
        amend:{kind:"restore",review_digest:ranking.review_digest}});
      ranking = result.ranking;
      session.revision = result.revision;
      text = ranking.scope.text;
      protect = ranking.protected;
      amendment = scopeError = "";
      changed = invalid = useModel = false;
      revoking = null;
      reloadNotice = "已撤回补充。原话和保护范围已重新比选，旧确认已作废。";
      remember();
      selectKey(ranking.recommended || ranking.candidates[0].key);
      redraw(true);
    });
  }
  function updateActions(s) {
    if (staticView || !s.approval || changed || invalid) return null;
    const {edge, events, state} = s.approval;
    if (edge) {
      return div({id:"scope-guidance", class:"brief-answer"},
        p("这项位移上限约束谁？当前开孔与板框均固定。"),
        row(btn("clarify-connector", s.ref + " 沿板边移动", e => beginAmendment(e, "connector"), "primary"),
          btn("clarify-board", "移动板边", e => {
            if (!live(e)) return;
            $("edge-refusal").hidden = false;
            $("edge-refusal").scrollIntoView({block:"nearest"});
          })),
        p("保留原数值及其他要求。选择后先查看修改，再重新比选。", "hint"),
        div({id:"edge-refusal",role:"status",class:"note amber",hidden:true},
          "这里保留原壳和板框，不能移动板边。这项上限不能用于移动 J1。仍可比较与试算。"));
    }
    if (s.locked || s.clarifications?.length || !["pending","analysis"].includes(state)) return null;
    const hold = events.find(e => e.timing !== "stated");
    if (!hold || events.some(e => e.timing === "analysis")) return null;
    const pending = events.filter(e => ["pending","denied"].includes(e.timing));
    const required = [...new Set(pending.flatMap(e =>
      (e.actors || [e.actor]).filter(actor => actor && !["我","本人","我方"].includes(actor))))];
    const forms = [...new Set(pending.filter(e => e.medium).map(e =>
      (e.actors?.join("、") || e.actor || "审批方") + "的" + e.medium + "许可"))];
    const checks = s.approval.prerequisites || [];
    const evidence = hold.field
      ? hold.field.text + " · " + (hold.answer?.text || "空白或缺列") : hold.text;
    return div({id:"scope-guidance", class:"brief-answer"},
      div("line",p([bold("「" + evidence + "」"),
        state === "pending" ? " 是后续条件。本次只读，可试算位移。" : " 未授予写入许可。本次只读，可试算位移。"]),
        btn("update-approval","补充审批依据",e => beginAmendment(e,"authority"))),
      checks.length > 0 && p("待核实的条件有 " + checks.map(c => "「" + c.text + "」").join("、") +
        "。请先核对实物或原始记录，单独的批准不能替代检验。", "hint"),
      small("获得" + (required.join("、") || "审批方") + "对本次副本换型的明确许可后，更新原话并重新比选。" +
        (forms.length ? "请注明" + forms.join("及") + "。请自行核实原始凭据。" : "")));
  }
  function scopeControls() {
    const s = ranking.scope;
    const guidance = updateActions(s);
    function touched() {
      revokeOnEdit();
      scopeError = "";
      $("scope-problem")?.remove();
      $("approval-evidence")?.remove();
      $("instruction")?.removeAttribute("aria-invalid");
      $("instruction")?.removeAttribute("aria-describedby");
      $("scope-caption").textContent = "上次提交";
      $("scope-summary").classList.add("superseded");
      $("basis-permission").textContent = "已失效 · 请重算";
      $("basis-permission").disabled = true;
      $("scope-explanation").hidden = true;
      if ($("scope-guidance")) $("scope-guidance").hidden = true;
      if ($("amend-diff")) $("amend-diff").replaceChildren(...briefDiff(s.text, text));
      if ($("scope-ok")) $("scope-ok").checked = false;
      if ($("preview")) $("preview").disabled = true;
      $("changed-scope").hidden = false;
      $("scoreboard").inert = true;
      $("scoreboard").classList.add("outdated");
    }
    function preset(addition) {
      text = data.text + addition;
      $("instruction").value = text;
      touched();
      $("instruction").focus({preventScroll: true});
    }
    const authority = amendment === "authority";
    const editor = staticView ? null : details("scope-edit", !amendment ? "修改需求或增加保护网络" :
      authority ? "补充审批依据，核对完整原话" : "确认位移对象，核对原上限",
      authority && p("请按实际审批改写已解决的条件，写清审批人和当前允许的副本操作。未解决的否定仍有效。", "hint"),
      authority && s.approval.prerequisites?.length > 0 &&
        p("工程条件请保留原来的对象、动作和结果，按实际情况加上“已”或“已经”，每项用句号隔开。工作台无法代验实物。", "hint"),
      label("instruction", amendment ? "待提交的完整要求" : "换型要求"),
      el("textarea", {id: "instruction", rows: 3, maxlength: 1200, spellcheck: "false", readonly: amendment === "connector",
        ...(scopeError ? {"aria-invalid":"true", "aria-describedby":"scope-problem"} : {}),
        oninput: e => {text = e.target.value; touched();}}, text),
      scopeError && div({id:"scope-problem", role:"alert", class:"note amber"}, bold("本次比选未通过。"), scopeError),
      amendment && div({id:"amend-diff",class:"brief-changes"}, briefDiff(s.text, text)),
      amendment && p((s.approval.edge ? "重新核对原上限。" : "原上限 " + capLabel(s.max_shift_mm) + "。") +
        "保留原板、原壳和保护网络 " + names(s.protected_nets) + "。", "hint"),
      !amendment && row(small("替换文字为示例"),
        btn("preset-fixed", "只能原位", () => preset("只能原位换型。"), "compact"),
        btn("preset-limit", "限移 0.320 mm", () => preset("位移最多 0.320 mm。"), "compact"),
        btn("preset-read", "只作比较", () => preset("仅对比，先不另存。"), "compact")),
      p("在 J1 直连网络中勾选需要原样保留的铜线。其他网络已全锁。", "hint"),
      div("choices", s.direct_nets.map(name => el("label", "",
        el("input", {type: "checkbox", checked: protect.includes(name), value: name,
          disabled: Boolean(amendment && s.protected_nets.includes(name) && protect.includes(name)),
          onchange: e => {
            protect = e.target.checked ? [...protect, name] : protect.filter(z => z !== name);
            touched();
          }}), name))),
      data.model ? el("label", "check", el("input", {id: "ask-local", type: "checkbox", checked: useModel,
        onchange: e => {useModel = e.target.checked; touched();}}),
      "使用本机 " + data.model + " 提取需求，不授予写入权限") :
        p("当前为本机规则模式，未加载模型。", "hint"),
      row(btn("rerank", amendment ? "按更新的原话重新比选" : "重新核对并排序", processScope, "primary"),
        amendment ? btn("amend-cancel", "撤回补充，恢复原话", withdrawAmendment) :
        btn("reset-instruction", "恢复初始要求", () => {
          text = data.text;
          protect = [];
          useModel = false;
          touched();
          redraw();
        })));
    if (editor && (changed || invalid)) editor.open = true;
    return div("scope-panel",
      div({id: "scope-summary", class: changed || invalid ? "superseded" : ""},
        window.BoardFitScope(ctx, ranking, capLabel, changed || invalid)),
      (report?.protection || s.requested_models.length > 0 || s.excluded_models.length > 0) &&
      div("scope-meta",
        report?.protection && link("locks", "锁住 VBUS 会怎样？ ↗", "quiet"),
        s.requested_models.length > 0 && chip("指定 " + names(s.requested_models)),
        s.excluded_models.length > 0 && chip("排除 " + names(s.excluded_models))),
      guidance,
      !changed && !invalid && window.BoardFitApprovalEvidence(s.text, s.approval, {
        held: Boolean(s.preview_only || s.locked || s.clarifications?.length), archived: Boolean(staticView)
      }),
      !changed && !invalid && changeRecord(ranking.amendment),
      s.preview_only && !guidance && !changed && !invalid &&
        note("本次只读，可查看候选、冲突和位移试算。不会生成写入计划或改版副本。"),
      s.clarifications?.length > 0 && !changed && !invalid &&
        (s.approval?.edge ? details("edge-questions", "查看位移依据与待澄清事项", bullets(s.clarifications)) :
          note("待澄清 · " + s.clarifications.join(" "), "amber")),
      reloadNotice && note(reloadNotice),
      editor,
      !staticView && div({id: "changed-scope", hidden: !changed && !invalid, role: "status", class: "note amber"},
        scopeError ? "本次未生成计划。可在上方修正原话并重新比选。" :
        invalid ? "上次比选已作废，请更正输入后重算。若服务已重启，请建立新的合成原板。" :
          "范围已编辑，下方显示上次比选，重算之前不能生成计划。"),
      invalid && !scopeError && row(btn("new-session", "重建合成原板", start), link("readback", "核对已有记录")));
  }

  function cards() {
    const {candidates} = ranking;
    const filters = candidates.map((r, i) => {
      const hint = r.status === "eligible" ?
        (r.outcome === "direct" ? "原位" : "Y " + signed(r.delta_mm[1])) :
        r.status === "review" ? (ranking.scope.preview_only && r.metrics ? "只读" : "需核对") : "冲突";
      return toggle("card-" + r.key,
        [small(String(i + 1).padStart(2, "0")), bold(r.model), el("span", "", hint)],
        r.key === selected, () => chooseKey(r.key), "candidate " + r.status);
    });
    return div({class: "cards", role: "group", "aria-label": "按约束与改动量排序的合成候选"}, filters);
  }

  function routeMetrics(m, after = false) {
    return div("stats",
      metric("保留网络", m.preserved_nets.length + " / " + m.net_count, "无关网变化 " + m.other_nets.length),
      metric("移动 " + m.moved.length + " 件", num(m.displacement_mm) + " mm", names(m.moved)),
      metric("全板线长", num(m.track_length_mm) + " mm", m.via_count + " 个过孔"),
      metric(after ? "未布通" : "改动网络", after ? m.unrouted_pairs + " 对" : m.changed_nets.length + " 个",
        names(m.changed_nets)));
  }

  const verdictTag = c => c.status === "review" ? chip(c.label, c.status) : tag(c.status);
  function compareRows() {
    const render = ranking.candidates.map(c => {
      const m = c.metrics;
      return [btn("row-" + c.key, c.model, () => {
        chooseKey(c.key);
        $("scoreboard").scrollIntoView({block: "start"});
      }, "quiet"), verdictTag(c),
        m ? m.other_nets.length : "—", m ? m.moved.length : "—", m ? num(m.displacement_mm) : "—",
        m ? num(m.track_length_mm) : "—", m ? m.via_count : "—",
        m ? m.preserved_nets.length + "/" + m.net_count : "—",
        m ? names(m.changed_nets) : c.issues[0]?.message || "不可试改"];
    });
    return details("compare-all", "为什么这样排序 · 查看全部候选",
      p(ranking.order.join(" → "), "hint"),
      table(["合成型号", "判定", "无关网", "移动件", "位移 mm", "线长 mm", "过孔", "保留网络", "变化网或首项原因"],
        render, "候选排序"),
      p("仅可试改项参与改动量比较。器件型号都需变更，移动件只计位置改变。缺失读数或未得到布线预览时显示横线。", "hint"));
  }

  function highlight(focus) {
    if (focus.view === "scope") {
      const loc = $("read-text");
      loc.open = true;
      loc.scrollIntoView({block: "center"});
      return;
    }
    view = focus.view;
    mark = focus.mark;
    redraw();
    $("plate").scrollIntoView({block: "nearest"});
  }

  function plate(c) {
    const dimensions = ranking.independent;
    const geometry = c.selected && c.states[c.selected];
    const isDirect = position === "direct" || c.selected === "direct";
    const f = isDirect ? c.states.direct : geometry;
    const wall = ranking.source.wall_thickness_mm;
    const tab = (key, text, target) => toggle("view-" + key, text, view === key,
      () => highlight({view: key, mark: target}));
    const controls = group("候选图纸",
      c.frozen_copper?.gaps.length > 0 && tab("frozen", "锁线", "0"),
      c.pads.length > 0 && tab("pads", "焊盘", c.issues.find(r => r.focus.view === "pads")?.focus.mark || ""),
      geometry && tab("face", "开孔", "center"),
      dimensions && tab("band", "限高", "top"),
      geometry?.insertion && tab("side", "插深", "plug_shoulder"));
    const when = geometry && c.selected === "compensated" && c.delta_mm?.some(v => v !== 0) && !["band","pads","frozen"].includes(view)
      ? group("安装位置", toggle("candidate-initial", "原位", isDirect, () => {position = "direct"; redraw();}),
        toggle("candidate-final", "补偿后", !isDirect, () => {position = "final"; redraw();})) : null;
    const keys = [["old", "原板"], ["part", c.model]];
    let icon, caption, title;
    if (view === "frozen" && c.frozen_copper?.gaps.length) {
      const proof = c.frozen_copper;
      const evidence = proof.gaps[Number(mark)] || proof.gaps[0];
      icon = draw.compareGap(proof,evidence,true);
      const f = evidence.current;
      title = f.net + " 与 " + f.pad;
      keys.splice(0,keys.length,["old","原位"],["fault","试摆"],["limit","异网焊盘"]);
      caption = "净距要求 " + num(proof.limit_mm) + " mm，试摆少 " + num(evidence.shortfall_mm) +
        " mm。" + proof.scope;
    } else if (view === "band" && dimensions) {
      const orig = dimensions.original, cand = dimensions[c.key], s = cand.standoff;
      icon = draw.standoff(orig,cand);
      title = "支柱高度区间";
      const lo = Math.max(orig.standoff.low_mm,s.low_mm), hi = Math.min(orig.standoff.high_mm,s.high_mm);
      caption = (lo > hi ? "两段不相交，差 " + num(lo-hi) + " mm。" :
        "共同区间为 " + num(lo) + " 到 " + num(hi) + " mm。") +
        "仅考虑插口及金属端上下沿。支柱锁定，不能为换型而挪板。";
      keys[0][1] = "原件";
      keys[1][0] = "limit";
      keys.push(["cut", "支柱锁定"]);
    } else if (view === "side" && f?.insertion) {
      icon = draw.side(f, wall);
      caption = "按有效插深和金属端最短长度求止挡位置。红线表示包胶止挡与外壁的间隙不足。";
      title = "插入行程";
      keys[0][1] = "插接面";
      keys[1][1] = "金属端";
    } else if ((view === "pads" || !geometry) && c.pads.length) {
      icon = draw.pads(c.pads, mark);
      title = "实体焊盘";
      caption = "以封装原点重合比较。7–10 号壳脚应逐枚接 SHIELD，缺失不得推为 GND。";
    } else if (f) {
      icon = draw.face(c.states.original, f, mark);
      title = "原壳开孔";
      keys.unshift(["cut", "开孔"]);
      const axis = ["left","right"].includes(f.edge) ? "Y" : "X";
      caption = (isDirect ? "原位" : "补偿后") + " · Δ" + axis + " " + signed(f.along_error_mm) +
        " mm，ΔZ " + signed(f.z_error_mm) + " mm。最坏对中剩余 " + signed(f.margins.center.remaining_mm) + " mm。";
    } else {
      return box(el("h2", "", "先核对范围"), p(c.next_step));
    }
    return div({id: "plate"}, figure(title + "  /  " + c.model, icon, keys, caption, row(controls, when)));
  }

  function checkbox(id, statement, button) {
    return el("label", "check", el("input", {id, type: "checkbox", onchange: e => {
      if (live(e) && $(button)) $(button).disabled = !canPreview() || !e.target.checked;
    }}), statement);
  }

  function verdict(c) {
    const yes = c.status === "eligible";
    const measured = c.status === "review" && c.metrics && c.states[c.selected]?.ok;
    const index = ranking.candidates.indexOf(c);
    const next = ranking.candidates[(index + 1) % ranking.candidates.length];
    const title = yes ? (c.outcome === "direct" ? "可原位替换" : "须沿板边补偿") :
      c.status === "blocked" ? "当前方案被拦截" : measured ?
        (c.selected === "direct" ? "原位满足开孔条件" : "补偿后满足开孔条件") : "需要进一步核对";
    const baseline = c.selected && c.states[c.selected];
    const why = div("reasons", c.issues.map((issue, i) =>
      btn("issue-" + i, [bold(issue.message), small(
        (issue.source || "范围规则") + (issue.page ? " · 第 " + issue.page + " 页" : "") + " ↗")],
      () => highlight(issue.focus), "reason" + (mark === issue.focus.mark ? " focused" : ""))));
    let submit = null;
    if (yes && (staticView || canPreview())) {
      submit = staticView
        ? btn("open-record", "看这款的保存回读  →", () => {
          record = c.key;
          loadView(report.reviews[record]);
          jump("readback");
        }, "primary full")
        : div("approval",
          checkbox("scope-ok", "只在合成副本更换 J1，允许必要的直连走线变更。", "preview"),
          btn("preview", "确认范围，生成预览", prepare, "primary full", true));
    }
    return el("section", "verdict", div("line", verdictTag(c), small(c.model)),
      el("h2", "", title),
      (yes || measured) && keyVal([
        [yes ? "位移 ΔX / ΔY" : "试算 ΔX / ΔY", delta(c.delta_mm)],
        [yes ? "变化网" : "预计变化网", names(c.metrics.changed_nets)],
        ["最紧项", c.worst?.label],
        ["接口最坏剩余", el("strong", "positive", signed(c.worst?.remaining_mm) + " mm")],
      ]),
      why.childNodes.length > 0 && why,
      yes && travel.warning(c.contact_review),
      travel.available(c.key) && btn("open-travel", "试算位移与铜线接触  ↗", () => travel.open(c.key)),
      baseline && position === "direct" && view !== "band" && !c.states.direct.ok &&
        note("当前查看原位冲突，判定和保存针对补偿后的位置。", "amber"),
      p(c.next_step, "explain"), submit,
      btn("candidate-next", "下一款 · " + next.model + " →", () => chooseKey(next.key), "quiet"));
  }
  function sourceFacts(c) {
    const s = ranking.source;
    const fmt = q => q == null ? "待核" : [num(q.x), num(q.y)].join(", ");
    return details("card-data", c.model + " 与原件的来源、读数和逐脚核查",
      keyVal([["原件", s.source.name], ["原件摘要", hash(s.source.sha256)],
        ["候选", c.source.name], ["候选摘要", hash(c.source.sha256)],
        ["孔口与插头", s.conditions.evidence], ["封装依据", c.pattern?.evidence]]),
      table(["尺寸", "原件 mm", "新件原值", "人工更正", "新件 mm", "公差 ±mm", "标注"],
        c.readings.map(r => [r.label, num(s.readings.find(k => k.key === r.key)?.mm),
          r.raw ?? "缺", r.corrected ?? "无", num(r.mm), num(r.tolerance_mm), r.annotation]),
        "尺寸输入与单位归一化"),
      c.pads.length > 0 && table(["脚号", "原板实体", "原网", "候选网", "原板 XY", "候选 XY", "差异"],
        c.pads.map((r, i) => [
          btn("find-pad-" + i, r.pin + " ↗", () => highlight({view: "pads", mark: r.pin}), "quiet"),
          r.pad_id, r.board?.net, r.record?.net, fmt(r.board), fmt(r.record), names(r.differences)]),
        "逐枚焊盘与原板网络"),
      details("pattern", "封装、尺寸及插深原始记录", quote({pattern: c.pattern, values: c.readings})));
  }

  function confirmation() {
    const c = card();
    return [
      head("再核对一次，另存独立副本", "已生成预览。原件、原壳和候选资料摘要将在保存前重新核对。", chip("未写入候选", "review")),
      div("scope-panel", window.BoardFitScope(ctx, ranking, capLabel), changeRecord(preview.amendment)),
      routeMetrics(c.metrics),
      split(figure("待保存位置  /  " + c.model, draw.face(c.states.original, c.states[c.selected]),
        [["cut", "固定开孔"], ["old", "原件"], ["part", "候选"]], c.source.name),
      el("section", "verdict", el("h2", "", ranking.source.model + " → " + preview.model),
        keyVal([["J1 位移 ΔX / ΔY", delta(preview.delta_mm)], ["必要变化网", names(preview.routing.changed_nets)],
          ["接口最坏剩余", signed(c.worst?.remaining_mm) + " mm"],
          ["位移上限", capLabel(ranking.scope.max_shift_mm)],
          ["全程保护", names(preview.protected)], ["固定器件", ranking.scope.fixed_components.length + " 件"]]),
        travel.warning(c.contact_review),
        p("只在本机创建全新的待评审版本。保存不会接受候选，也不会覆盖原件。", "hint"),
        checkbox("save-ok", "已核对目标、位移和保护范围，同意保存合成测试副本。", "save-copy"),
        btn("save-copy", "保存副本并回读", save, "primary full", true),
        row(btn("discard-preview", "取消预览", discard), btn("decline", "拒绝全部", decline, "quiet")))),
      details("confirmation-digests", "预览绑定的资料摘要 · 授权 v" + preview.authorization_version,
        keyVal([["原文依据", hash(preview.basis_digest)],
          ["可评估的直连网络", names(preview.operation.writable_nets)],
          ["原板", hash(preview.base_hash)], ["原壳", hash(ranking.scope.shell_hash)],
          ["候选记录", hash(preview.records_digest)], ["比选记录", hash(preview.review_digest)],
          ["确认摘要", hash(preview.approval_digest)]])),
    ];
  }
  function choose() {
    if (!ranking) return opening();
    if (preview) return confirmation();
    const c = card();
    const {counts} = ranking;
    const f = c.selected && c.states[c.selected];
    const focusMargin = key => highlight({
      view: ["plug_shoulder", "recess", "protrusion", "datum"].includes(key) ? "side" : "face",
      mark: key,
    });
    return [
      head("换哪一款，改动最小？",
        counts.eligible + " 款可在副本试改，" + counts.review + " 款待核对，" + counts.blocked + " 款冲突。" +
          (staticView ? "下方为已保存的合成比选记录。" : "先按硬约束筛选，再按改动排序。"),
        staticView ? link("proof", "启动动态工作台") : btn("decline", "拒绝全部候选", decline, "danger")),
      scopeControls(),
      div({id: "scoreboard", inert: changed || invalid, class: changed || invalid ? "outdated" : ""},
        cards(), split(plate(c), verdict(c)), c.metrics && routeMetrics(c.metrics),
        div("source-list", compareRows(), sourceFacts(c),
          ranking.independent && window.BoardFitBounds(ctx, ranking.independent.original, ranking.independent[c.key], "trial-bounds"),
          f && margins("trial-margins", f, focusMargin), advice(ranking),
          details("scope-refs", "范围与摘要",
            keyVal([["允许动的网络", names(ranking.scope.allowed_nets)], ["固定网络", names(ranking.scope.protected_nets)],
              ["固定件", names(ranking.scope.fixed_components)], ["原板", hash(ranking.scope.source_hash)],
              ["原壳", hash(ranking.scope.shell_hash)], ["比选记录", hash(ranking.review_digest)]]),
            bullets(ranking.scope.notes)))),
    ];
  }

  function loadView(result) {
    current = result;
    layer = "diff";
    witness = 0;
    zoom = false;
    net = "";
    editable = null;
    uncertain = false;
  }
  function history(before) {
    attempt("读取本机评审记录…", async () => {
      archive = await api("history", before ? {before} : {});
      redraw();
    });
  }
  function resume(id) {
    attempt("从磁盘重读原板与副本…", async () => {
      try {
        loadView(await api("resume", {id}));
        archive = null;
        redraw(true);
        window.scrollTo(0, 0);
      } catch (error) {
        if (current?.id === id) uncertain = true;
        redraw();
        throw error;
      }
    });
  }
  function updateReview(action) {
    if (uncertain || !current || current.stale || !current.audit.passed) return;
    const version = {id: current.id, generation: current.generation};
    const copy = action === "copy";
    attempt(copy ? "创建独立编辑副本并重新复核…" : "重新核验磁盘资料和评审版本…", async () => {
      try {
        if (copy) editable = await api("copy", version);
        else {
          current = await api("review", {...version, action});
          net = "";
          archive = null;
        }
      } catch (error) {
        uncertain = true;
        throw error;
      } finally {
        redraw();
      }
    });
  }

  function archivePanel() {
    const list = archive?.reviews;
    return box(div("line", el("h2", "", "本机评审记录"),
      row(btn("history", "刷新评审记录", () => history()),
        archive?.earlier && btn("history-more", "更早记录", () => history(archive.earlier)))),
      !archive && p("刷新本工作区的历史记录。打开记录会重新读盘，不会接受或撤销方案。", "hint"),
      list?.length === 0 && p("本工作区尚无保存的合成试改。"),
      list?.length > 0 && div("record-list", list.map(r =>
        btn("resume-" + r.id, [bold(r.created), small(r.instruction),
          chip(r.stale ? "已失效" : decision[r.status], r.stale ? "blocked" : "")], () => resume(r.id), "record-row"))));
  }

  function actions() {
    if (staticView) {
      return div("proof-actions",
        note("已完成的隔离实验。此页仅切换已保存的回读结果。"),
        report.artifacts?.[record]?.audit && safeLink(report.artifacts[record].audit, "原始回读 JSON"),
        link("proof", "启动动态工作台", "quiet"));
    }
    const buttons = [btn("reread", "重新读盘", () => resume(current.id))];
    if (!current.stale && current.audit.passed && !uncertain) {
      if (current.status === "pending") {
        buttons.unshift(btn("accept", "接受此副本", () => updateReview("accept"), "primary"),
          btn("reject", "拒绝", () => updateReview("reject"), "danger"));
      } else if (current.status === "accepted") {
        buttons.unshift(btn("copy", "另存编辑副本", () => updateReview("copy"), "primary"),
          btn("rollback", "回滚到原板", () => updateReview("rollback"), "danger"));
      }
    }
    return div("review-actions", row(buttons),
      editable && note([bold("编辑副本已复核"), hash(editable.project),
        "回滚只切换当前版本，不会删除独立编辑副本。"]));
  }

  function boardWidget() {
    const a = current.audit;
    const labels = {before: "原板", after: "保存副本", diff: "变化叠图"};
    const controls = div("board-tools",
      group("铜线叠图", Object.entries(labels).map(([key, title]) =>
        toggle("layer-" + key, title, layer === key, () => {layer = key; redraw();}))),
      row(label("net", "网络"), select("net", [["", "所有变化网"],
        ...[...a.changed_nets, ...a.preserved_nets].map(k => [k, k])],
      net, value => {net = value; redraw();}),
      toggle("zoom", zoom ? "全板" : "局部 J1", zoom, () => {zoom = !zoom; redraw();})));
    const caption = net ? net + " · " + (a.changed_nets.includes(net) ? "有铜线变化" : "铜线保留") :
      a.changed_nets.length ? "变化网络 " + names(a.changed_nets) : "所有网络铜线均保留，仅型号与资料变更。";
    const legend = [["base", "其余铜线"]];
    if (layer !== "after") legend.push(["old", "原板"]);
    if (layer !== "before") legend.push(["part", "副本"]);
    return figure("磁盘读数  /  " + labels[layer], draw.copper(current, layer, net, zoom),
      legend, caption, controls);
  }
  function formatTitle() {
    const list = [...current.before_formats, ...current.formats];
    const ok = list.filter(r => r.status === "passed" && r.errors === 0).length;
    if (!ok && list.every(r => r.status === "not_run")) return "未验证";
    return ok + " / " + list.length + " 份通过";
  }

  function diskInfo() {
    const a = current.audit, sch = a.schematic, g = a.measured;
    const closest = Object.entries(a.installation?.after.fixed_heights || {})
      .sort(([,l],[,r])=>l.remaining_mm-r.remaining_mm)[0];
    const activity = current.active_hash === current.baseline_hash ? "当前为原板" :
      current.active_hash === a.observed_hash ? "当前为候选副本" : "当前版本待核对";
    return el("section", "verdict", div("line", chip("独立回读通过", "eligible"),
      chip(decision[current.status])), el("h2", "", activity),
      p("切换原板与副本进行对照。下列读数来自保存后的磁盘文件。", "hint"),
      keyVal([
        ["型号", current.prior_model + " → " + current.model],
        ["J1 实测位移 / 确认上限", capLabel(a.travel_mm) + " / " + capLabel(a.max_shift_mm)],
        ["固定件", div("", a.fixed_components + " 件未移动",
          a.installation && div("", link("fixed", "查看孔窗、剖面与固定件净空 ↗", "quiet")))],
        ["原理图端点", sch.connected_pins + " / " + sch.traced_pins],
        ["开孔偏差 沿边 / Z", signed(g.along_error_mm) + " / " + signed(g.z_error_mm) + " mm"],
        ["接口最坏剩余", bold(signed(a.worst_remaining_mm) + " mm")],
        ...(closest ? [["固定件净空¹",closest[0]+"   "+signed(closest[1].remaining_mm)+" mm"]] : []),
        ["官方格式", formatTitle()],
        ["原工程", a.original_unchanged ? "摘要未变" : "需复核"],
      ]), closest && p("¹ 另扣板壳叠差和装配预留，固定件高度取标称值。","hint"), actions());
  }
  function traceProof() {
    const a = current.audit, proof = a.necessary_changes;
    if (!proof) return null;
    const options = proof.required.flatMap(item => item.spacing.map(pair => ({item, pair})))
      .sort((x, y) => x.pair.prior.gap_mm - y.pair.prior.gap_mm);
    const title = !a.changed_nets.length && proof.equals_lower_bound ? "旧铜线可以全部保留" :
      proof.equals_lower_bound ? "这 " + a.changed_nets.length + " 条网为什么必须改？" : "哪些改动能从几何上解释？";
    if (!options.length) return div({id: "trace-proof"}, box(el("h2", "", title),
      keyVal([["旧铜线冲突", names(proof.required_nets)], ["实际有变动", names(a.changed_nets)]]),
      p(proof.scope, "hint")));
    const {pair, item} = options[witness] || options[0];
    const prior = pair.prior, saved = pair.current;
    const effects = proof.required.filter(v => v.connectivity).map(v => v.net);
    const deltas = [
      ["网络与邻近焊盘", item.net + " 与 " + prior.pad],
      ["最小间距要求", num(proof.limit_mm) + " mm"],
      ["沿用旧线", signed(prior.gap_mm) + " mm"],
      ["保存后", saved ? signed(saved.gap_mm) + " mm" : "未见同层走线"],
      ["旧线连通中断", names(effects)],
      ["额外改线", names(proof.additional_nets)],
    ];
    const controls = group("定位间距不足处", options.map(({pair: q}, i) =>
      toggle("trace-" + i, q.prior.net + " / " + q.prior.pad, q === pair, () => {
        witness = i;
        redraw();
      })));
    const caption = prior.gap_mm < 0 ? "负值表示朱红色铜线已侵入焊盘包络。白圈标出重叠处。" :
      "白色短线标出铜边到焊盘的最近距离。这两处采用相同的器件位置和比例。";
    return div({id: "trace-proof"}, split(
      figure("固定新焊盘，对比同层铜线", draw.compareGap(current, pair),
        [["fault", "沿用旧线"], ["limit", "同一邻近焊盘"], ["old", "保存后"]], caption, controls),
      el("section", "verdict", el("h2", "", title),
        p("原线净距不足的网络为 " + names(proof.required.filter(r => r.spacing.length).map(r => r.net)) + "。"),
        keyVal(deltas), p(proof.scope, "hint"),
        btn("locate-trace", "在全板上看 " + item.net + "  ↑", () => {
          net = item.net;
          zoom = false;
          layer = "diff";
          redraw();
          $("read-plot").scrollIntoView({block: "start"});
          $("net").focus({preventScroll: true});
        }, "quiet"))));
  }
  function readEvidence() {
    const a = current.audit;
    const handoff = staticView ? current.proofs?.handoff : editable?.handoff;
    const sheet = current.proofs?.measurement;
    const formats = (r, name) => r.map(item =>
      [name, item.file, item.status === "passed" ? "通过" : item.status === "failed" ? "失败" : "未验证",
        item.errors ?? "—", hash(item.sha256)]);
    return div("source-list",
      !staticView && !ranking && current.reading && row(link("reading", "查看已保存指令和原始读数 ↗")),
      details("copper-diff", "逐网铜线与过孔记录",
        keyVal([["允许范围", names(current.allowed)], ["全程保护", names(current.protected)],
          ["实际有变动", names(a.changed_nets)], ["无关变化", names(a.other_nets)]]),
        table(["网络", "原板", "副本", "保留记录", "判定"], Object.entries(a.records).map(([key, r]) =>
          [btn("disk-" + key, key + " ↗", () => {
            net = key;
            redraw();
            $("read-plot").scrollIntoView({block: "start"});
          }, "quiet"), r.before, r.after, r.intact, a.changed_nets.includes(key) ? "变更" : "保留"]),
        "网络记录")),
      details("proof-hash", "核对当前版本与磁盘摘要",
        keyVal([["评审编号", hash(current.id)], ["原始工程", hash(a.source_hash)],
          ["冻结原板", hash(a.base_hash)], ["原壳", hash(a.shell_hash)], ["候选资料", hash(a.records_digest)],
          ["冻结副本", hash(a.reviewed_hash)], ["重新读盘", hash(a.observed_hash)],
          ["当前版本", hash(current.active_hash)]]),
        p("文件差异为 " + names(a.file_differences) + "。", "hint"),
        quote({identity: a.identity, library_blocks: a.library_blocks, retention: a.retention, attachments: a.attachments})),
      handoff && details("disk-delivery", "独立编辑副本与附件清单",
        p("移交时已核对 " + handoff.project_files + " 个工程文件、" +
          Object.keys(handoff.attachments).length + " 个附件，以及接受版本的移交回执。修改副本后需要重新核验。"),
        keyVal([["评审编号",hash(current.id)],["接受版本",handoff.generation],
          ["工程摘要",hash(a.observed_hash)],["移交回执",hash(handoff.receipt_sha256)]]),
        sheet && p("另附教学量测表的 " + sheet.fields_checked + " 项明示值已与原板和原壳对照。量测表只读。"),
        table(["配套文件","SHA-256"],Object.entries(handoff.attachments).map(([k,v])=>[k,hash(v)]),"移交配套文件")),
      details("proof-qa", "官方格式与本机复核边界",
        table(["对象", "文件", "状态", "error", "SHA-256"], [
          ...formats(current.before_formats, "基准"), ...formats(current.formats, "副本")], "格式校验回执"),
        p(a.limits, "hint"),
        keyVal([["原理图追踪端点", a.schematic.traced_pins], ["接口实体焊盘", a.pads.length],
          ["安装孔直径 mm", Object.entries(a.drills_mm).map(([ref, diameter]) =>
            ref + " Ø" + num(diameter, 2)).join("、")],
          ["J1 金属端包络", a.plug.plug_clearance_verified ? "通过" : "未验证"],
          ["整机 STEP", a.assembly_reason || "待复核"],
          ["原生 ERC / DRC / 飞线", "未验证"], ["实物试装", "未验证"]])),
      margins("disk-margins", a.measured));
  }

  function readback() {
    const heading = head("副本保存后，究竟改了什么？",
      "对照冻结原板和重新解析的副本。回滚只改变当前版本，保留副本及记录。", chip("合成回读", "fixture"));
    if (!current) return [heading, archivePanel(), period("choose", "开始合成试改")];
    const picker = staticView ? group("保存记录", Object.entries(report.reviews).map(([key, item]) =>
      toggle("record-" + key, item.model + " · " + decision[item.status], key === record, () => {
        record = key;
        loadView(item);
        redraw();
      }))) : null;
    if (!validReview()) return [
      heading, picker, box(chip(current.historical_only ? "仅查阅历史" : "暂不可用", "blocked"),
        el("h2", "", current.historical_only ? "历史记录未通过当前复核" : "当前回读或评审状态已失效"),
        current.historical_only && el("p", "brief-source", current.instruction),
        p(current.warning || (current.historical_only ? "不能接受或另存。请按当前原话重新比选。" :
          "请重新读盘。若文件发生变更，请返回比选并使用新的合成原板。")),
        bullets(current.audit.issues || []), actions()), !staticView && archivePanel(),
    ];
    return [heading, picker,
      changeRecord(current.amendment),
      current.historical_only && note("已拒绝的历史版本，资料经重新核验。只能查看，不能恢复或再次接受。"),
      current.checkpoint_warning && note(current.checkpoint_warning, "amber"),
      routeMetrics(current.audit, true),
      div({id: "read-plot"}, split(boardWidget(), diskInfo())),
      traceProof(),
      travel.diagnostics(current.audit),
      report?.comparison && div("next-strip",
        div("", bold("如果把整块板重新排一遍？"), p("对比局部改版、整体重排和固定位置重布。")),
        link("compare", "看同板实测  →", "button primary")),
      note("已核对局部包络与离线连通。整机 STEP、客户端 ERC / DRC / 飞线与实物试装均未验证。", "amber"),
      readEvidence(), !staticView && archivePanel(), period("proof", "看证据与复现命令")];
  }
  const reading = window.BoardFitReading(ctx, () => ({
    ranking: ranking || (validReview() && current.reading), stale: Boolean(ranking && (changed || invalid)),
  }));
  return {choose, readback, travel: travel.page, fixed, reading};
};
