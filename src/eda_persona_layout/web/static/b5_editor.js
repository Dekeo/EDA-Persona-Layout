/* Read-only inspection worksheet. All edits stay in this tab. Only typed
 * starter values or the server's validated response can populate controls. */
window.BoardFitEditor = ctx => {
  "use strict";
  const {data, el, div, p, small, bold, chip, label, group, toggle, details, table, note, keyVal, num} = ctx;
  const layout = {board: "板与原壳", original: "原件图纸", candidate: "候选图纸", conditions: "公差与插头"};
  const lands = window.BoardFitLands(ctx);
  let section = "board";

  function form(draft, update) {
    // Blank fields stay null. Preserve a partially typed number as a string so
    // an invalid entry can never be serialized as a zero or silently rounded.
    function cast(value, kind) {
      if (kind === "text") return value;
      const t = value.trim();
      if (t === "") return null;
      if (kind === "literal") return value;
      const n = Number(t);
      if (!/^[-+]?(?:\d+\.?\d*|\.\d+)$/.test(t) || !Number.isFinite(n)) return value;
      // Keep unsupported precision invalid instead of rounding a smaller
      // or larger measurement onto a limiting boundary before submission.
      const decimal = t.replace(/^[-+]/,"").replace(/^\./,"0.").replace(/^0+(?=\d)/,"")
        .replace(/(\.\d*?)0+$/,"$1").replace(/\.$/,"");
      const normalized = String(Math.abs(n)).replace(/^(\d)(?:\.(\d+))?e-(\d+)$/,
        (_,first,rest,exponent) => "0." + "0".repeat(Number(exponent)-1) + first + (rest || ""));
      if (normalized !== decimal) return value;
      return n;
    }
    function input(id, title, obj, key, kind = "length", edited, plain = false, locked = false) {
      const control = el("input", {
        id, type: "text", inputmode: kind === "length" ? "decimal" : "text",
        "aria-label": title, value: obj[key] ?? "", readonly: locked,
        autocomplete: "off", spellcheck: "false", placeholder: "待核",
        oninput: e => {
          if (locked) return;
          const v = cast(e.target.value, kind);
          obj[key] = v;
          e.target.setAttribute("aria-invalid", String(kind === "length" && typeof v === "string"));
          if (edited) edited();
          update();
        },
      });
      return plain ? control : div("field", label(id, title), control);
    }
    function options(id, title, obj, key, list, edited, plain = false, unknown = null) {
      const value = obj[key] === unknown ? "" : (obj[key] ?? "");
      const choices = [["", "待核"], ...list];
      if (value && !choices.some(([k]) => value === k)) choices.push([value, value]);
      const control = el("select", {id, "aria-label": title, onchange: e => {
        obj[key] = e.target.value || unknown;
        if (edited) edited();
        update();
      }}, choices.map(([k, v]) => el("option", {value:k, selected:k === value}, v)));
      return plain ? control : div("field", label(id, title), control);
    }
    const fields = (prefix, item, items, edited) => div("field-grid", items.map(([key, title, kind]) =>
      input(prefix + "-" + key, title, item, key, kind, edited)));
    function check(id, title, obj, key) {
      return el("label", "check", el("input", {type:"checkbox", id, checked: obj[key],
        onchange: e => {obj[key] = e.target.checked; update();}}), title);
    }
    const uncheck = (id, obj) => {
      obj.confirmed = false;
      const target = document.getElementById(id);
      if (target) target.checked = false;
    };

    function board() {
      const b = draft.board, s = draft.housing, g = draft.opening;
      return div("worksheet",
        el("h3", "", "原板与接口原点 · mm"),
        p("坐标原点在 PCB 左下，逆时针为正。板厚需实测。", "hint"),
        fields("board", b, [["width_mm", "板宽"], ["height_mm", "板高"], ["board_thickness_mm", "板厚"],
          ["x_mm",draft.ref+" 原点 X"], ["y_mm",draft.ref+" 原点 Y"], ["angle_deg","旋转角 °"]]),
        div("field-grid",
          options("board-layer", "所在面", b, "layer", [["top","顶层"],["bottom","底层"]]),
          input("board-evidence", "原板尺寸依据", b, "evidence", "text")),
        el("h3", "", "原壳尺寸 · mm"),
        fields("housing", s, [["wall_thickness_mm","壁厚"], ["standoff_height_mm","支柱高"],
          ["xy_fit_per_side_mm","板边单侧装配间隔"], ["max_component_height_mm","顶面限高"],
          ["evidence","壳体尺寸依据","text"]]),
        el("h3", "", "开孔 · mm"),
        div("field-grid", options("opening-edge", "开孔所在边", g, "edge",
          [["left","左边"],["right","右边"],["bottom","下边"],["top","上边"]]),
          input("opening-center", "沿边中心", g, "center_along_edge_mm"),
          input("opening-z", "孔下沿距外底", g, "z_bottom_mm")),
        fields("opening", g, [["width_mm","孔宽"],["height_mm","孔高"],["tolerance_mm","两侧合计预留"]]),
        p("开孔预留是要求的间隔。开孔本身的制造误差另填在“公差与插头”。", "hint"));
    }
    function conditions() {
      const c = draft.conditions || {evidence:"",tolerances_mm:{}};
      const touch = () => {draft.conditions = c;};
      const tip = c.plug || {};
      const setTip = () => {touch(); c.plug = tip;};
      return div("worksheet",
        el("h3", "", "制造公差 · ±mm"),
        p("只填已知的绝对偏差上限，缺失的项目留空。", "hint"),
        fields("tolerance", c.tolerances_mm, [["wall","壁厚"],["standoff","支柱"],["board","板厚"],
          ["edge","板边基准"],["along","开孔沿边位置"],["width","开孔宽度"],
          ["z_bottom","开孔下沿"],["height","开孔高度"]], touch),
        el("h3", "", "金属端最大矩形包络 · mm"),
        fields("plug", tip, [["width_mm","最大宽"],["height_mm","最大高"],["depth_mm","最大长"]], setTip),
        fields("conditions", c, [["min_tip_length_mm","金属端最短长度"],
          ["projection_limit_mm","允许伸出量变化"],["evidence","插头与公差依据","text"]],touch),
        p("用金属端最短长度减去最大有效插深，核对包胶止挡是否仍留在外壁之外。", "hint"));
    }

    function dimensions(side) {
      const item = draft[side], stamp = item.source, shape = item.pattern;
      const source = doc => doc + " 来源";
      const unconfirm = () => uncheck(side + "-confirmed", item);
      const reset = () => {
        unconfirm();
        for (const [k,f] of Object.entries(item.fields)) uncheck(side + "-ok-" + k, f);
        uncheck(side + "-pattern-ok", shape);
      };
      const feature = () => {
        unconfirm();
        uncheck(side + "-pattern-ok", shape);
      };
      // Reinterpreting typed dimensions after a unit change can be dangerous.
      // Choose the unit before entering readings. Never rescale a pad table.
      const unitId = side+"-unit";
      const units = [["mm","毫米 mm"],["mil","密耳 mil"],["in","英寸 in"]];
      if (!units.some(([k])=>k===item.unit)) units.push([item.unit,item.unit || "待核"]);
      const selector = ctx.select(unitId,units,item.unit,code=>{
        if (selector.disabled) return;
        item.unit=code;
        for(const reading of Object.values(item.fields)) reading.unit=code;
        reset(); update(); paint();
        document.getElementById(unitId)?.focus({preventScroll:true});
      });
      const syncUnit=()=>{
        selector.disabled=stamp.kind!=="manual" || Object.values(item.fields).some(r=>
          r.method!=="manual" || [r.raw,r.corrected,r.tolerance].some(v=>v!=null && v!==""));
      };
      syncUnit();
      const dims = data.intro.fields.candidate.map(def => {
        const k = def.key;
        const reading = item.fields[k] || structuredClone(data.template[side].fields[k]);
        if (!item.fields[k]) reading.unit = item.unit;
        const onEdit = () => {
          if (!item.fields[k]) item.fields[k] = reading;
          uncheck(side + "-ok-" + k, reading);
          unconfirm(); syncUnit();
        };
        const field = (property, name, type, locked = false) =>
          input(side + "-" + k + "-" + property, def.label + name, reading, property, type, onEdit, true, locked);
        const typed = reading.method === "manual";
        return [div("modelname", bold(def.label), small(def.code + " · " + reading.unit + " · " + reading.method)),
          field("raw","原值","literal", !typed), field("corrected","人工更正","literal"),
          field("tolerance","公差","literal"), field("annotation","标注位置","text"),
          el("input", {type:"checkbox", "aria-label":def.label + "已核", id:side + "-ok-" + k, checked:reading.confirmed,
            onchange: e => {
              item.fields[k] = reading;
              reading.confirmed = e.target.checked;
              unconfirm();
              update();
            }})];
      });
      const anchored = "family" in shape;
      const manual = anchored && !draft.receipts && stamp.kind==="manual";
      const pads = manual ? [] : shape.pads.map((pad,i) => {
        const id = side + "-pad-" + i;
        const point = v => v == null ? "待核" : num(v, 6);
        return [pad.number, [point(pad.x), point(pad.y)].join(" / "),
          [point(pad.width), point(pad.height)].join(" × "),
          input(id + "-function", pad.number + " 功能", pad, "function", "literal", feature, true),
          anchored ? options(id + "-role", pad.number + " 用途", pad, "role",
            [["contact","触点"],["anchor","固定"]], feature, true) : "仅比对",
          anchored ? input(id + "-net", pad.number + " 实际网络", pad, "net", "literal", feature, true) : "待核"];
      });
      const statusFields = [
        ["locators","独立定位孔"],["slots","独立槽"],["edge_cutouts","板边切口"],["shields","固定脚号"],
      ];
      function featureField(name, title) {
        const id = side + "-" + name;
        if (!(name in shape)) return null;
        const value = shape[name], empty = Array.isArray(value) && !value.length;
        const hasItems = Array.isArray(value) && value.length > 0;
        const state = hasItems ? "items" : empty ? "absent" : "";
        const list = el("input", {id:id+"-items",type:"text","aria-label":title+"清单",
          value:hasItems ? value.join("，") : "", hidden:state !== "items", placeholder:"按逗号分隔，保留重复项",
          oninput: e => {
            const terms = e.target.value.split(/[，,]/).map(s => s.trim()).filter(Boolean);
            shape[name] = terms.length ? terms : null;
            feature(); update();
          }});
        const control = ctx.select(id, [["","待核"],["absent","核实不存在"],["items","逐项录入"]],state,key => {
          list.hidden = key !== "items";
          if (key === "items") {
            const terms = list.value.split(/[，,]/).map(s => s.trim()).filter(Boolean);
            shape[name] = terms.length ? terms : null;
          } else shape[name] = key === "absent" ? [] : null;
          feature(); update();
        });
        return div("field",label(id,title),control,list);
      }
      return div("worksheet",
        div("line",el("h3","",side === "original" ? "原件" : "候选"),
          ctx.row(label(unitId,"图纸单位"),selector)),
        p("没有厂商图签时请留空。合成件和模型的原值只读，人工更正另列。变更读数会撤销该项的确认。", "hint"),
        stamp.kind==="manual" && p("先选图纸单位。录入尺寸、公差或更正后即锁定单位。焊盘、插深及板壳尺寸始终使用 mm。","hint"),
        div("field-grid", input(side+"-model","目录或选用型号",item,"model","text",reset),
          input(side+"-drawing","图纸型号",item,"drawing_model","text",reset),
          input(side+"-doc",source("图纸或量测"),stamp,"name","text",reset),
          input(side+"-page","来源页",stamp,"page","length",reset),
          input(side+"-sha256","来源文件 SHA-256（如有）",stamp,"sha256","text",reset,false,stamp.kind!=="manual")),
        check(side+"-confirmed","已核对型号、基准与以上来源",item,"confirmed"),
        table(["尺寸与来源", "原值", "人工更正", "公差 ±", "标注位置", "已核"], dims, "逐项尺寸与来源"),
        anchored && div("field-grid",
          options(side+"-family","厂商确认的封装类型",shape,"family",
            [["power-6+4-smt","6 触点 + 4 固定脚"],["power-6+2-smt","6 触点 + 2 固定脚"]],
            feature,false,"unclassified"),
          input(side+"-pattern","封装标识",shape,"name","text",feature),
          input(side+"-evidence","封装依据",shape,"evidence","text",feature)),
        div("field-grid",
          options(side+"-mount","板面及安装方式",shape,"mount",[["top-smt","顶贴（top-smt）"]],feature,false,""),
          options(side+"-face","局部插接面",shape,"face",[["-X","局部 −X"]],feature,false,""),
          options(side+"-datum","局部坐标基准",shape,"datum",[["land-center","焊盘图形中心（land-center）"]],feature,false,"")),
        anchored && fields(side, shape, [["insertion_mm","有效插深 mm"],
          ["insertion_tolerance_mm","插深公差 ±mm"],["insertion_evidence","插接依据","text"]],feature),
        div("field-grid",statusFields.map(([k,v]) => featureField(k,v))),
        el("h3","","焊盘 · 原局部坐标 mm"),
        p("身份与网络逐枚填写。几何回执不能说明功能。固定脚号重复也需保留。", "hint"),
        manual && lands.fieldsFor(side,shape,true,{input,options,feature,update}),
        !manual && (pads.length ?
          table(["脚号","X / Y","宽 × 高","功能","用途","实际网络"],pads,"实体焊盘与电气归属") :
          note("当前没有焊盘表。可用目录预填，或从本机 JSON 录入。", "amber")),
        !manual && anchored && pads.length>0 && details(side+"-read-lands","逐枚查看旋转、孔型与镀层",
          lands.fieldsFor(side,shape,false,{input,options,feature,update})),
        check(side+"-pattern-ok","已核对封装、独立孔槽、安装基准及逐脚网络",shape,"confirmed"));
    }

    function paint() {
      const tabs = group("编辑字段", Object.entries(layout).map(([key,title]) =>
        toggle("edit-"+key, title, section === key, () => {
          section = key;
          paint();
          document.getElementById("edit-"+key)?.focus({preventScroll:true});
        })));
      const panel = section === "board" ? board() : section === "conditions" ? conditions() : dimensions(section);
      body.replaceChildren(tabs,panel);
    }
    const body = div("editor");
    paint();
    return body;
  }

  function findingGroups(value) {
    const groups = new Map();
    const area = field => {
      if (field === "identity") return "身份与放行";
      if (field.startsWith("board") || field.startsWith("project") || field.startsWith("copy_binding")) return "原板与工程";
      if (field.startsWith("conditions")) return "公差与插头";
      if (field.startsWith("housing") || field.startsWith("opening")) return "原壳与开孔";
      if (field.includes("receipt")) return "库回执";
      const ref = field.startsWith("candidate") ? "候选" : "原件";
      return ref + (field.includes("pattern") ? "焊盘与安装" : "图纸");
    };
    const alerts = value.findings.filter(x => x.kind === "blocked");
    for (const item of value.findings) {
      const name = area(item.field);
      if (!groups.has(name)) groups.set(name, []);
      groups.get(name).push(item);
    }
    const unique = new Set();
    const first = [];
    for (const r of [...alerts, ...value.findings]) {
      const category = area(r.field);
      if (unique.has(category)) continue;
      first.push((r.kind === "blocked" ? "冲突 · " : "") + category + " · " + r.message);
      unique.add(category);
    }
    const receipt = value.catalogue;
    return div("source-list",
      receipt && keyVal([
        ["目录料号",receipt.receipts.original.code + " → " + receipt.receipts.candidate.code],
        ["回执核对",receipt.verified ? "与当前筛查记录一致" : "未通过或未提供完整目录"],
        ["核对边界",receipt.scope],
      ]),
      p("共 " + value.findings.length + " 条记录，含 " + alerts.length + " 项明确冲突。以下每组先列一项。"),
      ctx.bullets(first),
      details("finding-groups","分组查看全部缺口与冲突",
        [...groups.entries()].map(([name, rows], i) =>
          details("group-" + i, name + " · " + rows.length,
            table(["位置","类型","详情"], rows.map(r => [r.field,ctx.tag(r.kind),r.message]),name)))));
  }
  return {form, findingGroups, reset: () => {section = "board"; lands.reset();}};
};

// Common read-only explanation for a field worksheet and the synthetic trial.
window.BoardFitBounds = (ctx, original, candidate, id, chart = false, vertical = null) => {
  const {el, div, p, small, bold, chip, table, details, btn, row, num, signed, keyVal, note, draw, figure} = ctx;
  const panel = div({id:id + "-breakdown",class:"bound-details"});
  const flag = r => chip(r.status === "blocked" ? "不足" : r.status === "review" ? "待核" : "单项满足",
    r.status === "within" ? "eligible" : r.status);
  const format = n => n == null ? "—" : n!==0 && Math.abs(n)<.0001 ? String(n) : signed(n,4);
  const bounds = [original.standoff,candidate.standoff];
  const complete = vertical ? vertical.standoff.low_mm!=null && vertical.standoff.high_mm!=null :
    bounds.every(s => Number.isFinite(s.low_mm) && Number.isFinite(s.high_mm));
  const low = complete && (vertical ? vertical.standoff.low_mm : Math.max(...bounds.map(s=>s.low_mm)));
  const high = complete && (vertical ? vertical.standoff.high_mm : Math.min(...bounds.map(s=>s.high_mm)));
  const overlap = vertical?.conflict || (!complete ? "缺少推导完整高度区间的依据。" : high < low ?
    "原件和候选没有共同支柱高度，区间相差 " + num(low-high) + " mm。" :
    "两款的共同竖向区间为 " + num(low) + " 到 " + num(high) + " mm。");
  const boundText = r => r.low_mm == null || r.high_mm == null ? "待核" :
    r.low_mm > r.high_mm ? "空集" : num(r.low_mm) + " ~ " + num(r.high_mm);
  function explain(k) {
    const cols = [original.checks[k],candidate.checks[k]];
    const render = (r, who) => {
      const item = (x, sign) => [x.name, num(x.mm,4), signed(x.coefficient * sign,1),
        x.mm == null ? "待核" : signed(x.mm * x.coefficient * sign,5)];
      const title = r.missing.length ? "仅扣已知项的上限" : "单项剩余";
      return div("source-list", div("line", bold(who), flag(r)),
        table(["尺寸或公差", "mm", "系数", "贡献 mm"],
          [...r.terms.map(x => item(x,1)),...r.deductions.map(x => item(x,-1))], who+" · "+r.label),
        keyVal([["名义值",format(r.nominal_mm)], [title,format(r.upper_bound_mm)]]),
        r.missing.length > 0 && p("待核 " + r.missing.join("、") + "。", "hint"));
    };
    panel.replaceChildren(el("h3","",cols[0].label+" · 分项依据"),
      div("twocol", render(cols[0],"原件"),render(cols[1],"候选")));
  }
  const keys=Object.keys(candidate.checks);
  const value = r => div("", bold(format(r.remaining_mm)),
    r.missing.length > 0 && r.upper_bound_mm != null && p("最多 " + format(r.upper_bound_mm),"hint"));
  const tableRows = keys.map(k => {
    const a = original.checks[k], b = candidate.checks[k];
    return [btn(id+"-"+k,b.label + " ↗", () => {
      explain(k);
      panel.scrollIntoView({block:"nearest"});
    },"quiet"),value(a),flag(a),value(b),flag(b)];
  });
  explain(keys.find(k=>candidate.checks[k].status==="blocked") || "top");
  return details(id,"分项扣除公差与预留 · 支柱高度反推",
    p("每行独立判断。点名称可查参与计算的原值和系数。横向、竖向合计只判断两侧余量之和，不能证明两侧各自满足。", "hint"),
    note(overlap+" 支柱、板厚及安装位置固定。高度区间只考虑插口和金属端上下沿，不授权改变支柱。",vertical?.conflict || complete && low>high ? "amber" : ""),
    keyVal([["锁定支柱高",bounds[0].current_mm == null ? "待核" : num(bounds[0].current_mm)+" mm"],
      ["原件区间 mm",boundText(bounds[0])], ["候选区间 mm",boundText(bounds[1])]]),
    chart && !vertical && complete && figure("竖向容许区间",draw.standoff(original,candidate),
      [["old","原件"],["limit","候选"],["cut","锁定支柱"]],"图示仅核对顶贴、矩形开孔和输入的竖向公差。"),
    p("读数未确认或资料不全时，最坏余量留空。仅扣已知项所得的上限若已为负，可独立判定冲突。", "hint"),
    table(["项目","原件 mm","原件状态","候选 mm","候选状态"],tableRows,"按分项与合计查看最坏空间"),
    panel);
};
