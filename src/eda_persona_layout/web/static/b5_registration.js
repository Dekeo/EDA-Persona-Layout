/* Measurements from the server's immutable survey. Only a display transform.
 * No selector, assignment or screen coordinate is accepted by the write API. */
window.BoardFitRegistration = (() => {
  "use strict";
  const mil = 0.0254;
  const round = v => Number(v.toFixed(10));
  function turn([x, y], angle) {
    switch (angle) {
      case 0: return [x, y];
      case 90: return [-y, x];
      case 180: return [-x, -y];
      case 270: return [y, -x];
      default: throw new Error("需要正交旋转角");
    }
  }

  function project(p, angle, shift) {
    const apply = xy => turn(xy, angle).map((v, i) => v * mil + shift[i]);
    const [x, y] = apply([p.x, p.y]);
    const [x1, y1] = apply(p.bbox_mil.slice(0, 2)), [x2, y2] = apply(p.bbox_mil.slice(2));
    return {id:p.id, pin:p.pin, x, y, shape:p.shape,
      rotation:(360 - p.angle + angle) % 360,
      bounds:[Math.min(x1,x2), Math.min(y1,y2), Math.max(x1,x2), Math.max(y1,y2)]};
  }

  function inspect(pair, a, b, spatial) {
    if (!pair || a.code === b.code || pair.write_allowed !== false ||
        ![pair.from, pair.to].includes(a.code) || ![pair.from, pair.to].includes(b.code)) {
      throw new Error("无法对应两份配准记录");
    }
    const reversed = a.code !== pair.from;
    const angle = reversed ? (360 - pair.quarter_turn_deg) % 360 : pair.quarter_turn_deg;
    const invert = values => turn(values, angle).map(v => round(-v));
    const shift = reversed ? invert(pair.translation_mm) : pair.translation_mm;
    const before = a.pads.map(p => project(p, 0, [0,0])), after = b.pads.map(p => project(p, angle, shift));
    const extra = (spatial && pair.spatial_other) || pair.other;
    const rows = [...pair.contacts, ...(extra || [])].map((r, i) => {
      const old = before.find(p => p.id === (reversed ? r.after_id : r.before_id));
      const next = after.find(p => p.id === (reversed ? r.before_id : r.after_id));
      if (!old || !next) throw new Error("配准缺少实体焊盘");
      const delta = reversed ? invert(r.delta_mm) : r.delta_mm;
      const issues = [
        old.pin !== next.pin && "脚号不同",
        r.center_error_mm !== 0 && "中心偏移",
        r.edge_error_mm !== 0 && "边界不重合",
        !r.same_size && "尺寸不同",
        !r.same_rotation && "方向不同",
        !r.same_material && "类型、层或镀层不同",
        !r.rectangular && "非矩形，仅比较外框",
      ].filter(Boolean);
      return {old, next, delta, issues, extra:i >= pair.contacts.length,
        center:r.center_error_mm, edge:r.edge_error_mm};
    });
    return {angle, shift, before, after, rows, reversed, write_allowed:false,
      counts:reversed ? pair.extra_counts.slice().reverse() : pair.extra_counts,
      max:spatial ? pair.spatial_center_max_mm : pair.extra_center_max_mm};
  }

  function worksheet(data, left, right) {
    const a = data.readings[left], b = data.readings[right];
    if (!a || !b || left === right) return null;
    return structuredClone({
      ...data.template,
      origin:"catalogue",
      original:a.record,
      candidate:b.record,
      receipts:{original:a.receipt, candidate:b.receipt, catalogue_sha256:data.survey.summary.catalogue_sha256},
    });
  }

  function create(ctx, tabs, showItem, rawPart, requestFill) {
    const {data, $, el, div, p, small, bold, btn, toggle, group, label, box, row, chip, link,
      keyVal, head, figure, select, details, note, table, split, num, signed, draw, jump, redraw} = ctx;
    const survey = data.survey, meta = survey.summary.alignment;
    const top = survey.items.filter(r => r.top_only).sort((a, b) => a.code.localeCompare(b.code));
    const byCode = new Map(top.map(r => [r.code, r]));
    const index = new Map(survey.aligned.map(r => [[r.from,r.to].sort().join("/"), r]));
    const picks = [
      ["C2688790","C5438410","附加脚左右对调"],
      ["C2688790","C2919646","十焊盘相同"],
      ["C18357553","C2894895","需旋转 180°"],
      ["C19274013","C42463335","安装方向相反"],
      ["C53431226","C2982523","同号多焊盘"],
      ["C2688790","C2880644","数量不同"],
      ["C42400240","C42400241","触点齐，固定脚错位",true],
    ].filter(([a,b]) => byCode.has(a) && byCode.has(b));
    let [left, right] = picks[0] || top.map(r => r.code);
    let spatial = false, selected = null, closeup = false, showSpan = false;
    function setPair(a, b) {
      if (!byCode.has(a)) return;
      if (!byCode.has(b) || b === a) b = top.find(x => x.code !== a).code;
      left = a;
      right = b;
      spatial = false;
      selected = null;
      closeup = false;
      showSpan = false;
    }
    function enter(a, b) {
      setPair(a, b);
      jump("register");
    }
    function proofPanel(span, points, leave, selectItem) {
      const f=x => x.toFixed(10).replace(/0+$/,"").replace(/\.$/,"")+" mm";
      const labels=span.pins.join("、");
      const ruled=span.lower_mm>0;
      const focus=span.left.ids.map((id,j)=>{
        const i=points.findIndex(r=>r.old.id===id);
        return i<0?null:btn("reg-span-id-"+j,"查 "+left+" · "+id,()=>selectItem(i),"compact");
      });
      const chart=figure("两点跨距  /  沿各自连线展开",
        div({id:"registration-plate"},draw.span(span)), [["old",left],["part",right]],
        "上方两段按相同比例绘制。位置和角度已归一，只比较焊盘中心的直线距离。",
        group("返回局部配准",btn("reg-back","返回逐脚叠图",leave,"compact"),...focus));
      const message=span.coverage==="contacts" ?
        "两侧的脚号或实体数不同，仅检查六个同名触点。未对附加脚强行配对。" :
        "两侧脚号及同号实体数一致，已计全部实体。";
      const amount=span.different && !ruled ? "小于显示精度" : f(span.lower_mm);
      const rightPanel=el("section",{class:"verdict",id:"reg-span-result"},
        div("line",chip(span.different?"无法精确重合":"尚不能判定适配",span.different?"blocked":"review"),
          small(span.entities+" 个中心 · "+span.spans+" 条跨距")),
        el("h2","","整体平移或旋转有用吗？"),
        p(ruled?"不论怎样调整姿态，按原脚号对应，至少一处中心偏差不小于":
          span.different?"原坐标存在差异，未把显示位数当作公差。":
            "本次跨距不能证明存在中心偏移。仍需查焊盘边界、附加结构与接网。"),
        el("strong",{id:"reg-span-min",class:ruled?"negative":""},amount),
        keyVal([["参与脚号",labels],["基准跨距",f(span.left.mm)],["比较跨距",f(span.right.mm)],
          ["间距差绝对值",f(span.gap_mm)],["同组由短到长","第 "+span.rank+" / "+span.group_size+" 条"]]),
        p(message,"hint"),note(span.group_size>1?survey.spans.repeated:survey.spans.limit,"amber"));
      return split(chart,rightPanel);
    }
    function spanNotes() {
      const all=survey.spans, n=all.summary;
      const csv=ctx.report?.links?.find(r=>r.path.endsWith("/spans.csv"));
      return details("reg-span-info","如何从跨距得到偏移下界？",p(all.method),p(all.repeated),p(all.limit),
        p(n.count+" 组料号中，"+n.whole+" 组核对所有实体，另外 "+(n.count-n.whole)+
          " 组仅核对六个同名触点。共查 "+n.spans+" 条跨距，"+n.nonzero+" 组得到正下界。"),
        csv && ctx.safeLink(csv.path,"逐组跨距依据 · CSV"));
    }
    function view() {
      const a = byCode.get(left), b = byCode.get(right);
      const pair = index.get([left,right].sort().join("/"));
      const v = inspect(pair, a, b, spatial);
      const r=survey.spans?.pairs[pair.from+"/"+pair.to];
      const span=r && {...r,
        left:{code:left,ids:v.reversed?r.after:r.before,mm:v.reversed?r.after_mm:r.before_mm},
        right:{code:right,ids:v.reversed?r.before:r.after,mm:v.reversed?r.before_mm:r.after_mm}};
      const toggleSpan=next=>{
        showSpan=next;
        redraw();
        $("registration-plate").scrollIntoView({block:"nearest"});
      };
      const worst = v.rows.reduce((i,r,j) => {
        const prev = v.rows[i];
        return r.center > prev.center || r.center === prev.center && r.edge > prev.edge ? j : i;
      }, 0);
      const indexRow = selected ?? worst, current = v.rows[indexRow];
      const jumpRow = (i, zoom = closeup) => {
        showSpan = false;
        selected = i;
        closeup = zoom;
        redraw();
        $("registration-plate").scrollIntoView({block:"nearest"});
      };
      const change = (aa, bb, show=showSpan) => {setPair(aa, bb); showSpan=show; redraw();};
      const options = code => top.filter(r => r.code !== code).map(r => [r.code,
        r.code + " · " + r.pad_count + " 盘 · " + r.model]);
      const selection = div("registration-picks",
        div("", label("reg-old", "基准件"), select("reg-old", options(right), left, k => change(k, right))),
        btn("reg-swap", "互换 ⇄", () => change(right, left)),
        div("", label("reg-new", "比较件"), select("reg-new", options(left), right, k => change(left, k))));
      const examples = row(picks.map(([a,b,title,initialSpan=false],i) =>
        toggle("reg-pick-" + i, title, a === left && b === right,
          () => change(a,b,initialSpan), "compact")));
      const why = current.issues.length ? current.issues.join("、") : "本条矩形与编号重合";
      const blocked = a.status === "blocked" || b.status === "blocked" || pair.same_mount === false ||
        !pair.raw_equal_except_id || !pair.all_rectangles_registered;
      const issue = pair.same_mount === false ? "安装字段不同。图上叠合也不能换用。" :
        pair.other === null ? "附加焊盘数量不同，不能一一对应。只画出两侧原有焊盘。" :
          pair.different_assignment ? "切到位置优先后，" + pair.spatial_mismatched_labels +
            " 枚附加脚编号不对应。不能据此改号或代接网络。" :
            pair.raw_equal_except_id ? "除实体 ID 外焊盘记录相同。另查固定脚功能、切口、插接面和原板网络。" :
              "分别核查位置、方向和焊盘边界。没有实际接网及图纸基准时不得写入。";
      const strategy = target => {
        spatial = target;
        if (selected !== null && !v.rows[selected]?.extra) selected = null;
        redraw();
      };
      const metric = value => value == null ? "不适用" : num(value,6) + " mm";
      const choice = pair.different_assignment && group("附加焊盘配对",
        toggle("reg-number", "脚号优先", !spatial, () => strategy(false)),
        toggle("reg-distance", "位置优先", spatial, () => strategy(true)));
      const showPad = r => r.pin + " (" + r.id + ")";
      const selector = select("reg-pad", v.rows.map((r,i) =>
        [String(i), showPad(r.old) + " → " + showPad(r.next)]), String(indexRow), key => jumpRow(Number(key)));
      const controls = div("ruler",
        div("line", row(label("reg-pad", "定位"), selector),
          row(span && btn("reg-span","检查跨距",()=>toggleSpan(true),"compact"),
            btn("reg-worst","最差项",() => jumpRow(worst),"compact"),
            toggle("reg-zoom", "只看所选", closeup, () => jumpRow(indexRow, !closeup), "compact"))),
        choice);
      const chart = figure("六个同名触点配准  /  " + (closeup ? "所选两枚" : "全部实体焊盘"),
        div({id:"registration-plate"}, draw.registration(v, current, closeup)),
        [["old", left], ["part", right], ["limit", "所选实体"]],
        "局部坐标，保留重复编号。按回执外界框绘制，多边形只显示包围框。", controls);
      const verdict = el("section", "verdict", div("line",
        chip(blocked ? "直接复用冲突" : "证据不足", blocked ? "blocked" : "review"), small("几何诊断 · 无写入")),
        el("h2", {id:"reg-pin"}, current.old.pin + " 号 → " + current.next.pin + " 号"),
        p(why,"explain"),
        keyVal([["中心差 ΔX / ΔY", current.delta.map(t => signed(t,6)).join(" / ") + " mm"],
          ["所选边界最大差", metric(current.edge)],
          ["触点最大中心差", metric(pair.contact_center_max_mm)],
          ["附加焊盘数量", v.counts.join(" / ")],
          ["附加脚最大中心差", metric(v.max)],
          ["比较件逆时针", v.angle + "°"],
          ["随后平移 X / Y", v.shift.map(t => signed(t,6)).join(" / ") + " mm"]]),
        note(issue,"amber"));
      const sourceBtn = part => btn("reg-show-" + part.code, "查看 " + part.code,
        () => showItem(part.code), "quiet");
      const sheet = worksheet(data, left, right);
      const seed = !sheet ? small("底稿只支持八或十枚顶层无孔矩形焊盘。") :
        ctx.staticView ? div({id:"reg-template"},ctx.download("B5-" + left + "-" + right + ".json",
          sheet, "下载量测底稿")) :
          btn("reg-seed","带入量测表",() => {requestFill(sheet); jump("intake");}, "primary");
      const matrix = box(div("line", el("h2", "", "每枚焊盘的对应关系"), row(sourceBtn(a), sourceBtn(b))),
        p("编号后为库内实体 ID。点击左列定位。方向为领域逆时针角度，边界差取包围框四边偏差的最大值。", "hint"),
        div({id:"reg-rows"}, table(["基准实体", "比较实体", "分组", "中心差 / mm", "边界差 / mm", "方向", "局部证据"],
          v.rows.map((r, i) => [
            toggle("reg-row-" + i, showPad(r.old), i === indexRow, () => jumpRow(i), "compact"),
            showPad(r.next), r.extra ? "附加脚" : "触点", num(r.center,7), num(r.edge,7),
            r.old.rotation + "° / " + r.next.rotation + "°", r.issues.join("、") || "矩形与编号重合",
          ]), "逐个实体的正交配准")));
      return [
        tabs(),
        head("位置接近，脚号也对得上吗？", meta.materials + " 个料号，" + meta.pairs + " 对几何复算。" +
          meta.different_assignments + " 对在两种配对方式下结果不同。", chip("真实回执 · 只读", "review")),
        selection, examples,
        showSpan && span ? proofPanel(span,v.rows,()=>toggleSpan(false),jumpRow) : split(chart, verdict),
        span && spanNotes(),
        div("next-strip", div("",bold("核查原始回执"), p("量测保留每枚焊盘的原脚号与原局部坐标。叠图的平移、旋转和配对均不带入。","hint")),seed),
        matrix,
        details("reg-method", "配准口径与判断边界", p(meta.criteria), p(meta.label_or_position),
          p(meta.limits), p("互换基准时使用同一配对的逆变换。最差项优先按中心差排序，再按边界差排序。"),
          keyVal([["共用 UUID", pair.same_uuid ? "是" : "否"],["安装字段", [a,b].map(r => r.mount || "待核").join(" / ")],
            ["原始焊盘除 ID 外", pair.raw_equal_except_id ? "相同" : "不同"],
            ["脚号优先全矩形重合", pair.all_rectangles_registered ? "是" : "否"]])),
        rawPart(a), rawPart(b), link("catalogue", "返回料号核查"),
      ];
    }
    return {view, enter};
  }
  return {create, inspect, worksheet};
})();
