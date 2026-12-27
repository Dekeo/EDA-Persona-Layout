/* One read-only view for the live workbenches and the standalone B5 report.
 * Offsets are Python code points. Never rescan the text to infer a permission. */
(() => {
  "use strict";
  const scope = {
    original:"原件", report:"报告", procurement:"采购", calibration:"校准", manufacture:"生产",
    assessment:"评估", condition:"前置条件", quotation:"引用", example:"示例",
    question:"提问", signoff:"会签", withdrawal:"许可失效或撤回", retained:"工单未撤回"
  };
  const timing = {stated:"许可声明", analysis:"仅分析", denied:"不许可", pending:"待满足"};
  const destination = {copy:"副本",original:"原件",analysis:"评估"};
  const location = s => "第 " + (s.start + 1) + (s.end > s.start + 1 ? "–" + s.end : "") + " 字符";
  function make(tag, text) {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    return el;
  }

  window.BoardFitApprovalEvidence = (raw, record, {held, archived}={}) => {
    if (typeof raw !== "string" || !record) return null;
    const points = Array.from(raw);
    const literal = s => Number.isInteger(s?.start) && Number.isInteger(s.end)
      && s.start >= 0 && s.end <= points.length && s.end > s.start
      && points.slice(s.start,s.end).join("") === s.text;
    // The same source can be both a condition and a decision. Keep the
    // descriptions together, while preserving repeated words at other offsets.
    const groups = new Map();
    for (const rows of [record.events, record.context]) {
      if (!Array.isArray(rows)) continue;
      for (const row of rows) {
        if (!literal(row)) continue;
        const key = row.start + ":" + row.end;
        const item = groups.get(key) || {span:row, labels:new Set(), actions:new Set()};
        for (const label of [scope[row.scope], destination[row.destination], timing[row.timing],
          Array.isArray(row.actors) ? row.actors.join("、") : row.actor, row.medium]) {
          if (typeof label === "string" && label) item.labels.add(label);
        }
        if (literal(row.action)) item.actions.add("关联动作「" + row.action.text + "」" + location(row.action));
        if (Array.isArray(row.signers)) {
          for (const signer of row.signers.filter(literal)) {
            item.actions.add("审批人栏「" + signer.text + "」" + location(signer));
          }
        }
        item.held ||= row.timing === "denied" || row.timing === "pending" || row.timing === "analysis";
        groups.set(key,item);
      }
    }
    if (!groups.size) return null;
    const items = [];
    const ordered = [...groups.values()].sort((a,b)=>a.span.start-b.span.start || b.span.end-a.span.end);
    for (const item of ordered) {
      const prior = items[items.length-1];
      const a = prior?.span, b = item.span;
      // Actor and action detectors can describe the very same declaration
      // ("我同意写入" and "同意写入副本"). Never join distinct decisions.
      if (a && a.end > b.start && a.actor && a.actor === b.actor &&
          a.timing === "stated" && b.timing === "stated" && !prior.held && !item.held &&
          !a.actors && !b.actors && !a.action && b.action && a.destination === "unspecified") {
        const end = Math.max(a.end,b.end);
        prior.span = {...b, start:a.start,end,text:points.slice(a.start,end).join("")};
        for (const label of item.labels) prior.labels.add(label);
        for (const action of item.actions) prior.actions.add(action);
      } else items.push(item);
    }
    const panel = make("details");
    panel.id = "approval-evidence";
    panel.dataset.state = archived ? "archived" : held ? "held" : "review";
    const summary = make("summary", "写入依据 · " + items.length + " 处");
    summary.append(make("span", archived ? "存档原话" : held ? "仅分析" : "待人工确认"));
    const position = make("div");
    const original = make("div");
    position.className = "ae-position";
    position.setAttribute("aria-live","polite");
    original.className = "ae-original";
    const list = make("div");
    list.className = "ae-list";
    function cells(span) {
      const inside = s => literal(s) && span.start <= s.start && s.end <= span.end;
      if (!inside(span.field)) return null;
      if (span.answer === null) return [span.field];
      if (!inside(span.answer) || (span.field.end > span.answer.start &&
          span.answer.end > span.field.start)) return null;
      return [span.field, span.answer].sort((a,b)=>a.start-b.start);
    }
    function select(current) {
      for (const item of items) item.button.setAttribute("aria-pressed",String(item === current));
      const {span,actions} = current;
      const regions = cells(span) || [span];
      position.textContent = [...regions.map(location), ...actions].join(" · ");
      original.replaceChildren();
      let offset = 0;
      for (const region of regions) {
        const highlight = make("mark",region.text);
        if (region === span.answer) highlight.className = "ae-answer";
        original.append(points.slice(offset,region.start).join(""),highlight);
        offset = region.end;
      }
      original.append(points.slice(offset).join(""));
      const mark = original.querySelector(".ae-answer") || original.querySelector("mark");
      original.scrollTop = mark.offsetTop - (original.clientHeight - mark.offsetHeight) / 2;
    }
    for (const item of items) {
      const btn = item.button = make("button");
      btn.type = "button";
      btn.dataset.start = item.span.start;
      btn.dataset.end = item.span.end;
      if (item.held) btn.className = "ae-hold";
      const {field,answer} = item.span;
      const quote = make("span",cells(item.span)
        ? field.text + " · " + (answer?.text || "空白或缺列") : item.span.text);
      // If the associated action is outside a short span, include its
      // continuation in lighter type. The highlight stays on the exact span.
      const {action,end} = item.span;
      if (literal(action) && action.start >= end && action.end-end <= 24) {
        const tail = points.slice(end,end+32).join("").split(/[。！？；，,;!?\r\n]/u)[0];
        if (end + Array.from(tail).length >= action.end) quote.append(make("small",tail));
      }
      btn.append(make("strong",[...item.labels].join(" · ") || "提及范围"),quote);
      btn.addEventListener("click",()=>select(item));
      btn.addEventListener("focus",()=>select(item));
      list.append(btn);
    }
    panel.append(summary,make("p","点选片段查看工单原文。身份、签字和附件请另行核实。"),
      list,position,original);
    select(items.find(item=>item.held) || items[0]);
    panel.addEventListener("toggle",()=>{
      if (panel.open) select(items.find(item=>item.button.getAttribute("aria-pressed") === "true"));
    });
    return panel;
  };
})();
