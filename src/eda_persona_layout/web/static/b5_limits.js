/* Measured travel. This view consumes the same signed numbers as boardfit-inspect.
 * No engineering decision, plan or confirmation is computed in the browser. */
window.BoardFitLimits = ctx => {
  "use strict";
  const {el, div, p, small, bold, row, btn, chip, box, details, table, note, bullets, hash} = ctx;
  const edge = {left:"左边",right:"右边",top:"上边",bottom:"下边"};
  const status = {within:"几何有交集",shortfall:"限移不够",missing:"待补证",blocked:"存在独立冲突"};
  const side = {candidate:"候选", original:"原件", conditions:"插头与公差", opening:"开孔",
    board:"原板", housing:"原壳", receipts:"库回执", copy_binding:"原板副本"};
  const names = {insertion_mm:"有效插深",insertion_evidence:"插深依据",insertion_tolerance_mm:"插深公差",
    model:"所选型号", drawing_model:"图签型号", confirmed:"确认状态", evidence:"依据", pattern:"封装",
    pads:"焊盘",mount:"安装方式",face:"插接面",datum:"局部基准",family:"封装类型",height_mm:"高度",
    width_mm:"宽度",depth_mm:"长度", offset:"沿边偏移",reach:"伸出距离", plug:"金属端", method:"读取方式",
    raw:"原值",corrected:"更正",annotation:"标注",unit:"单位",tolerance:"公差",tolerances_mm:"制造公差",
    max_shift_mm:"位移上限", source:"来源", name:"名称", ref:"位号", origin:"录入类型",limits:"几何约束",
    z_bottom_mm:"开孔下沿",center_along_edge_mm:"开孔中心",projection:"伸出基准",center_z:"轴高",
    body_z:"本体高度", mouth_width:"插口宽度",mouth_height:"插口高度", center:"对中",body:"本体限高",
    shared_height:"共同支柱高度",bottom:"插口下沿",top:"插口上沿",plug_bottom:"金属端下沿",plug_top:"金属端上沿",
    shields:"固定脚清单",locators:"定位孔",slots:"开槽",edge_cutouts:"板边切口",body_x:"本体长度",body_y:"本体宽度",
    along:"沿边位置",edge:"板边",wall:"壁厚",width:"宽度",height:"高度",standoff:"支柱高",z_bottom:"孔下沿",
    projection_limit_mm:"伸出限值",min_tip_length_mm:"金属端最短长度",board_thickness_mm:"板厚",
    wall_thickness_mm:"壁厚",max_component_height_mm:"限高",standoff_height_mm:"支柱高",xy_fit_per_side_mm:"单侧装配间隔",
    x:"中心 X",y:"中心 Y",rotation_deg:"旋转角",shape:"形状",plated:"镀层标记",hole:"孔型",drill_mm:"孔径",
    angle_deg:"旋转角",layer:"安装面",function:"引脚功能",role:"用途",net:"实际网络",x_mm:"水平位置",y_mm:"竖直位置"};
  const title = field => {
    const parts=field.split(".");
    return parts.map((k,i) => i===0 ? side[k] || names[k] || k :
      parts[i-1]==="pads" && /^\d+$/.test(k) ? "第 "+(Number(k)+1)+" 枚" :
      k==="board" ? "板厚" : names[k] || k).filter(k=>k!=="fields").join(" · ");
  };
  const kind = {fixture:"教学读数",synthetic:"合成资料",manual:"人工",drawing:"图纸",mock:"模拟",
    json:"导入记录",local_vision:"本机读图",cloud_vision:"表内标注的外部读图"};
  function number(v, sign = false) {
    if (!Number.isFinite(v)) return "待核";
    const value = Math.abs(v);
    const fixed = value.toFixed(3);
    // In particular a tiny nonzero gap must never be displayed as zero.
    const digits = Number(fixed) === value ? fixed : String(value);
    return (v < 0 ? "−" : sign && v > 0 ? "+" : "") + digits;
  }
  const signed = v => number(v, true);
  const mm = v => Number.isFinite(v) ? number(v) + " mm" : "未设置";
  const span = a => !a ? "无交集" : a[0] === a[1] ? signed(a[0])+" mm · 单点" :
    "[" + a.map(signed).join(", ") + "] mm";
  const windowText = t => !t.geometry ? "无法计算" : span(t.intersection);
  const limitText = v => v == null ? "未设上限" : v === 0 ? "只许原位" : "±" + mm(v);
  const labelList = (t, keys) => keys.map(k => t.labels[k] || k).join("、");

  function scale(t,query) {
    const g = t.geometry, cap = t.limit_mm;
    const reach = Math.max(Math.abs(g.low_mm), Math.abs(g.high_mm), Math.abs(g.center_mm), 0.001);
    const magnitude = Math.max(reach, Math.min(cap ?? 0, reach * 1.5));
    const decade = 10 ** Math.floor(Math.log10(magnitude / 4));
    const step = [1,1.25,1.5,2,2.5,3,4,5,6,8,10].find(x => x*decade*4 >= magnitude || x===10) * decade;
    const half = 4 * step;
    const cropped = cap != null && cap > half;
    const pos = v => (50 + 43 * Math.max(-1, Math.min(1,v / half))) + "%";
    const alt = [edge[t.edge] + "沿 " + t.axis + " 轴的位移图", "原位 0 mm", "对中 " + mm(g.center_mm),
      "几何 " + span([g.low_mm,g.high_mm]), "允许 " + limitText(cap), "交集 " + windowText(t)].join("，");
    const svg = (type, attrs, parent, text) => {
      const node = document.createElementNS("http://www.w3.org/2000/svg", type);
      for (const [k,v] of Object.entries(attrs)) node.setAttribute(k,v);
      if (text !== undefined) node.textContent = text;
      parent?.append(node);
      return node;
    };
    const chart = svg("svg",{role:"img","aria-label":alt,width:"100%",height:202});
    svg("title",{},chart,alt);
    const line = (x1,x2,y1,y2,attrs) => svg("line",{x1,x2,y1,y2,...attrs},chart);
    const text = (x,y,label,cls="",anchor="middle") => svg("text",{x,y,class:cls,"text-anchor":anchor},chart,label);
    for (let i=-16; i<=16; i++) {
      const v = step * i / 4, x = pos(v);
      line(x,x,i%4 === 0 ? 34 : 163,170,{stroke:i === 0 ? "#f6fcff" : "#436477"});
      if (i%4 === 0) {
        const tick = Number(v.toPrecision(5));
        text(x,190,i===0 ? "0" : (tick < 0 ? "−" : "+")+String(Math.abs(tick)),
          i%8 === 0 ? "tick" : "tick tick-fine");
      }
    }
    line("7%","93%",163,163,{stroke:"#b9d4dd"});
    function band(y, range, ink, label) {
      line("7%","93%",y,y,{stroke:"#315466","stroke-width":2});
      if (range) {
        const [a,b] = range;
        line(pos(a),pos(b),y,y,{stroke:ink,"stroke-width":11,"stroke-linecap":"round"});
        for (const v of [a,b]) line(pos(v),pos(v),y-10,y+10,{stroke:ink,"stroke-width":2});
      }
      text("1%",y-16,label,"band-title","start");
    }
    band(56,[g.low_mm,g.high_mm],"#7dbce2","几何");
    band(97,cap == null ? null : [-cap,cap],"#ffc163","允许");
    band(138,t.intersection,"#76ead1","交集");
    if (cap == null || cropped) {
      for (const label of ["‹","›"]) text(label === "‹" ? "5%" : "95%",103,label,"limit-arrow");
    }
    if (!t.intersection) text("50%",143,"无交集","gap-note");
    const cx = pos(g.center_mm);
    line(cx,cx,27,156,{"stroke-dasharray":"4 4",stroke:"#e2f5f0","stroke-width":2});
    const together = Math.abs(g.center_mm) / half < .34;
    text("50%",19,together ? "原位 0" : "原位","zero");
    if (together) {
      svg("circle",{cx,cy:31,r:4,fill:"#e2f5f0"},chart);
    } else text(cx,19,"对中","zero");
    if (t.best) {
      svg("circle",{cx:pos(t.best.shift_mm),cy:138,r:7,fill:"#0c2c3f",stroke:"#fff","stroke-width":3},chart);
    }
    const axis = t.axis === "Y" ? "向下为负，向上为正" : "向左为负，向右为正";
    const marker=svg("g",{class:"probe-mark","aria-hidden":"true",visibility:"hidden"},chart);
    const mark=v=>{
      marker.replaceChildren();
      marker.setAttribute("visibility",v==null || Math.abs(v)>half ? "hidden" : "visible");
      if (v==null || Math.abs(v)>half) return;
      const x=pos(v);
      svg("line",{x1:x,x2:x,y1:30,y2:163,stroke:"#ffb3dd","stroke-width":2.5},marker);
      svg("circle",{cx:x,cy:31,r:5,fill:"#ffb3dd",stroke:"#3d2442","stroke-width":2},marker);
    };
    const probe=probeControls(t,query,mark,half);
    chart.addEventListener("click",event=>{
      const area=chart.getBoundingClientRect();
      const ratio=((event.clientX-area.left)/area.width-.5)/.43;
      if (Math.abs(ratio)<=1.01) probe.pick((Math.max(-1,Math.min(1,ratio))*half).toFixed(3));
    });
    return el("figure","limit-plot",
      div("limit-plot-head",bold(edge[t.edge] + " · Δ" + t.axis + " / mm"),small(axis)),
      chart,
      el("figcaption","",el("span","","虚线为沿边对中 " + mm(g.center_mm)),
        t.best && el("span","","○ 受限解 " + mm(t.best.shift_mm)),
        cropped && el("span","","允许范围超出图幅，按数值判断"),
        cap == null && el("span","","未设置上限")),
      probe.node);
  }

  // Keep finer manual readings intact when moving one micrometre with the keyboard.
  function nudge(value,direction) {
    if (value.length>64 || !/^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$/.test(value)) return null;
    const [whole,frac=""]=value.replace(/^[+-]/,"").split(".");
    const digits=Math.max(3,frac.length);
    const origin=BigInt((whole||"0")+frac.padEnd(digits,"0"))*(value[0]==="-" ? -1n : 1n);
    const x=origin+BigInt(direction)*10n**BigInt(digits-3);
    const parts=String(x<0n ? -x : x).padStart(digits+1,"0");
    return (x<0n ? "-" : "")+parts.slice(0,-digits)+"."+parts.slice(-digits);
  }
  function probeControls(t,query,mark,half) {
    const info=div({id:"probe-result",role:"status","aria-live":"polite","aria-atomic":"true"});
    const inputText=value=>value.toLocaleString("en-US",{useGrouping:false,minimumFractionDigits:3,maximumFractionDigits:20});
    const exactText=value=>Number(inputText(value))===value ? inputText(value) : "";
    const start=exactText((t.best||t.closest).shift_mm);
    const field=el("input",{id:"probe-mm",type:"text",autocomplete:"off",spellcheck:"false",
      value:start,placeholder:"输位移","aria-describedby":"probe-help probe-result"});
    let sequence=0;
    const clear=()=>{
      ++sequence;
      delete t.probe;
      mark(null);
      field.removeAttribute("aria-invalid");
      info.removeAttribute("data-status");
      info.replaceChildren();
    };
    const invalid=message=>{
      field.setAttribute("aria-invalid","true");
      info.dataset.status="error";
      info.textContent=message;
    };
    function render(v) {
      t.probe=v;
      mark(v.shift_mm);
      const heading={inside:"在交集内",boundary:"几何边界，余量为零",limit:"符合几何，超出上限",
        geometry:"不满足几何",both:"几何和上限均不满足"};
      const gaps=[v.clear ? "几何余量 "+mm(v.remaining_mm) : "几何还差 "+mm(v.geometry_gap_mm)];
      if (!v.within_limit) gaps.push("超限 "+mm(v.over_limit_mm));
      else if (t.limit_mm!=null) gaps.push("上限余量 "+mm(v.limit_remaining_mm));
      gaps.push("残差 "+signed(v.residual_mm)+" mm");
      const correction=v.nearest_mm==null ? "无交集，当前上限内没有可行点。" :
        v.feasible ? "仅核对几何，接触与走线仍待核。" :
        "最近交集点 "+signed(v.nearest_mm)+" mm，需再移 "+signed(v.correction_mm)+" mm。";
      info.dataset.status=v.status;
      info.replaceChildren(bold("选点 "+signed(v.shift_mm)+" mm · "+heading[v.status]),
        p(gaps.join(" · ")),small((Math.abs(v.shift_mm)>half ? "选点在图外。":"")+
          "最紧约束为"+labelList(t,v.active)+"。"+correction));
    }
    async function pick(position) {
      clear();
      if (position==null || !position) {
        invalid("请填写有符号的十进制位移，单位 mm。");
        return;
      }
      field.value=position;
      const ticket=sequence;
      info.textContent="正在核对选点…";
      const current=()=>ticket===sequence && info.isConnected && field.value===position;
      try {
        const v=await query(position);
        if (v && current()) render(v);
      } catch (err) {
        if (current()) invalid(err.message);
      }
    }
    const step=direction=>pick(nudge(field.value || start,direction));
    field.addEventListener("input",clear);
    field.addEventListener("keydown",event=>{
      if (event.isComposing) return;
      if (event.key==="Enter") { event.preventDefault(); pick(field.value); }
      if (["ArrowUp","ArrowDown"].includes(event.key)) {
        event.preventDefault();
        step(event.key==="ArrowUp"?1:-1);
      }
    });
    if (t.probe) {
      field.value=exactText(t.probe.shift_mm);
      render(t.probe);
    }
    const node=div("probe-panel",
      div("probe-entry",el("label",{for:"probe-mm"},"选点 Δ"+t.axis+" / mm"),field,
        btn("check-probe","核对选点",()=>pick(field.value)),
        btn("clear-probe","清除选点",()=>{field.value="";clear();field.focus();})),
      div("probe-step",btn("probe-minus","−0.001",()=>step(-1)),btn("probe-plus","+0.001",()=>step(1)),
        el("span",{id:"probe-help"},"点击刻度图或按 ↑ ↓ 微调，回车核对。上限不变。")),info);
    return {node,pick};
  }

  function block(label,value,hint) {
    return div("limit-stat",small(label),bold(value),hint && small(hint));
  }
  function solution(t,query) {
    const g = t.geometry, best = t.best;
    const room = p => "几何余量 " + mm(p.remaining_mm);
    const at = p => signed(p.shift_mm) + " mm";
    const lead = !best ? "至少需要 " + mm(t.min_mm) + "，当前" + limitText(t.limit_mm) +
        "，还差 " + mm(t.shortfall_mm) + "。" :
      best.boundary ? "仅满足几何边界，余量为零。不能据此认定焊盘接触或装配可行。" :
      t.center_permitted ? "沿板边可完全对中。还需核对移动后的接触、走线和实体装配。" :
        "可在限移内减小偏差。完全对中" + (t.centered.within_limit ? "超出板边范围。" : "超出用户上限。");
    const limits = [...Object.keys(g.low_constraints),
      ...Object.keys(g.high_constraints).filter(k => !(k in g.low_constraints))];
    const cell = value => value == null ? "—" : signed(value);
    const points = [["原位",t.original],["最小补偿",t.closest],["沿边对中",t.centered],["受限解",best]]
      .filter(([,x])=>x);
    return div("limit-answer",
      note(lead, best && !best.boundary ? "" : "amber"),
      div("limit-layout", scale(t,query), div("limit-stats",
        block("几何可行范围",span([g.low_mm,g.high_mm]),
          "下界 "+labelList(t,g.active_low)+" · 上界 "+labelList(t,g.active_high)),
        block("用户允许范围",limitText(t.limit_mm), "原位为 0 mm"),
        div("limit-result",block("交集",windowText(t), t.center_permitted ? "含沿边对中位置" : "不含沿边对中位置")),
        block("最小绝对补偿",mm(t.min_mm),"移至 " + at(t.closest) + " · " + room(t.closest)),
        best ? block("最接近对中的受限解",at(best),"沿边残差 " + signed(best.residual_mm) + " mm · " + room(best)) :
          block("还差的位移量",mm(t.shortfall_mm),"没有受限解"))),
      details("travel-detail","上下界、最紧约束与余量 · mm",
        p(t.method,"hint"),
        table(["沿边约束","下界","上界","决定几何端点","受限解余量"],limits.map(k => [
          t.labels[k],cell(g.low_constraints[k]),cell(g.high_constraints[k]),
          [g.active_low.includes(k) ? "下界" : "",g.active_high.includes(k) ? "上界" : ""].filter(Boolean).join(" / ") || "—",
          cell(best?.clearance[k])]),"逐项约束对位移的限制"),
        table(["位置","位移","残差","几何余量","限移余量","最紧约束"],points.map(([k,v]) =>
          [k,at(v),cell(v.residual_mm),cell(v.remaining_mm),cell(v.limit_remaining_mm),labelList(t,v.active)]),
          "不同位置的余量"),
        p("负值为超出，0 为边界。几何余量和限移余量分别计算。公差扣减见下方的分项明细。","hint")));
  }

  function display(v) {
    if (v == null || v === "") return "未填";
    if (typeof v === "boolean") return v ? "已确认" : "待核对";
    return typeof v === "object" ? JSON.stringify(v) : String(v);
  }
  function provenance(s) {
    return [kind[s.kind],s.name,s.page ? "第 " + s.page + " 页" : null,
      s.method && (kind[s.method] || s.method),s.annotation,s.evidence].filter(Boolean).join(" · ") || "来源待补";
  }
  const heightBrief = v => {
    if (v.gap_mm>0) return "竖向至少差 "+mm(v.gap_mm);
    if (v.status==="blocked") return "固定高度不满足";
    if (!v.complete) return "竖向依据待补";
    if (v.datum_mm==null) return "实际板高待核";
    return "固定支柱余量 "+mm(v.standoff.remaining_mm);
  };
  function heightView(v,go,parts) {
    const measured = n=>n==null ? "待核" : mm(n);
    const bound = n=>n==null ? "待核" : number(n);
    const ends = keys=>keys.map(title).join("、") || "待核";
    const post=v.standoff;
    const interval = post.low_mm==null ? "不可反推" : v.gap_mm>0 ? "无共同区间" :
      post.low_mm===post.high_mm ? "仅边界 "+mm(post.low_mm) : number(post.low_mm)+" 至 "+mm(post.high_mm);
    const rows = ["original","candidate"].map(k=>[side[k],bound(v.sides[k].low_mm),bound(v.sides[k].high_mm)]);
    const limits=[parts.original.standoff,parts.candidate.standoff];
    const readable=limits.every(s=>Number.isFinite(s.low_mm) && Number.isFinite(s.high_mm)) &&
      ![v.gap_mm,post.remaining_mm,...limits.map(s=>s.remaining_mm)].some(n=>n!=null && n!==0 && Math.abs(n)<.001);
    const chart=readable && ctx.figure("两款支柱高度要求",ctx.draw.standoff(parts.original,parts.candidate),
      [["old","原件"],["limit","候选"],...(post.current_mm==null ? [] : [["cut","固定支柱"]])],
      "高度和开孔已锁定。图示只比较插口与金属端的上下净距。");
    const detail=details("shared-height","锁定支柱与开孔上下沿 · "+heightBrief(v),
      v.conflict && note(v.conflict,"amber"),
      div(chart ? "height-split" : "height-single",div("height-values",
        p(v.reference,"hint"),
        ctx.keyVal([["表内支柱高",measured(post.current_mm)],["支柱交集",interval],
          ["板顶高差",measured(v.datum_mm)],["支柱余量",post.remaining_mm==null ? "不可判定" : mm(post.remaining_mm)]]),
        table(["板顶高差","下界 mm","上界 mm"],rows,"板顶相对孔下沿 · 两款插口与金属端对同一板顶的要求"),
        v.active_low.length>0 && v.active_high.length>0 &&
          p("下界由"+ends(v.active_low)+"决定，上界由"+ends(v.active_high)+"决定。","hint"),
        p(v.complete ? "共同支柱范围还要求支柱非负。区间不代替实测，也不能用于调整原壳。" :
          "资料不全时不推算可行范围。仅扣已知公差后仍相差的距离，是冲突的下限。","hint")),chart),
      go && row(go("housing.standoff_height_mm","核对支柱"),go("opening.z_bottom_mm","核对孔下沿"),
        go("original.fields.center_z.raw","核对原件轴高"),go("candidate.fields.center_z.raw","核对候选轴高")));
    if (v.status==="blocked") detail.open=true;
    return detail;
  }
  function compare(d) {
    const state = v => div("compare-state", bold(status[v.status] + " · " + limitText(v.limit_mm)),
      small("交集 " + windowText(v) + (v.shortfall_mm ? "，差 " + mm(v.shortfall_mm) : "")),
      v.vertical && small(heightBrief(v.vertical)));
    const delta = (k,label) => d[k]?.length > 0 && div("study-delta",bold(label + " " + d[k].length),
      p(d[k].slice(0,4).map(title).join("，")+(d[k].length>4 ? " 等" : "")));
    const fields = d.changes.map(c => {
      const before=provenance(c.source_before), after=provenance(c.source_after);
      return [title(c.field),display(c.previous),display(c.current),before===after ? after : before+" → "+after];
    });
    const changes = fields.length > 0 && table(["变更项","上次","本次","读数或量测依据"],fields,"修改前后读数与来源");
    return div({class:"limit-compare",id:"travel-comparison"},
      div("line",el("h3","","与上次核对相比"),chip(d.changes.length+" 项变更")),
      !d.same_subject && note("对照对象或绑定有变动，请独立核对两份记录。涉及 " +
        d.identity_changes.slice(0,4).map(title).join("，"),"amber"),
      div("compare-pair",div("",small("上次"),state(d.previous)),div("",small("本次"),state(d.current))),
      div("study-deltas",delta("cleared_missing",d.same_subject ? "已补缺项" : "原表缺项"),
        delta("added_missing","新增缺项"),delta("cleared_blockers","已消除冲突"),
        delta("added_blockers","新增冲突"),delta("unassessed_blockers","上次冲突暂无法复核")),
      fields.length > 5 ? details("all-deltas","查看全部读数和来源变化",changes) : changes,
      details("compare-id","对照输入摘要与未核事项",p("上次输入"),hash(d.previous.input_sha256),
        p("本次输入"),hash(d.current.input_sha256),bullets(d.current.unverified)));
  }
  function groupedGaps(items,list) {
    const sections = ["身份与来源","原板与原壳","封装与插深","引脚与网络","图纸与读数","插头与公差"];
    const groups=sections.map(label=>[label,items.filter(x=>x.group===label)]).filter(([,rows])=>rows.length);
    const normal = s => s.normalize("NFKC").toLowerCase();
    const panels = groups.map(([label,rows],i)=>{
      const ul=list(rows), panel=details("gap-group-"+i,label+" · "+rows.length+" 项",ul);
      const entries=rows.map((item,k)=>({item,li:ul.children[k],
        index:normal([label,ul.children[k].textContent,item.pad?.number].join(" "))}));
      return {label,panel,entries};
    });
    const state=el("span",{id:"evidence-count",role:"status",class:"muted"});
    const search=el("input",{id:"evidence-filter",type:"search",placeholder:"例：实际网络、插深、offset",
      autocomplete:"off","aria-describedby":"evidence-count",oninput:filter});
    const scope=ctx.select("evidence-side",[["","全部对象"],["original","原件"],["candidate","候选"],
      ["assembly","原板、原壳与插头"]],"",filter);
    const numbers=Array.from(new Set(items.map(x=>x.pad?.number).filter(Boolean)));
    const pin=numbers.length ? ctx.select("evidence-pin",
      [["","全部脚号"],...numbers.map(n=>[n,n])],"",filter) : null;
    const clear=btn("evidence-clear","清除筛选",()=>{
      scope.value=search.value="";
      if (pin) pin.value="";
      filter();
      search.focus({preventScroll:true});
    },"quiet");
    function filter() {
      const words=normal(search.value).split(/\s+/).filter(Boolean);
      const active=!!(words.length || scope.value || pin?.value);
      let count=0;
      for (const {label,panel,entries} of panels) {
        let found=0;
        for (const {item,li,index} of entries) {
          li.hidden=!!((scope.value && scope.value!==item.side) ||
            (pin?.value && pin.value!==item.pad?.number) || words.some(w=>!index.includes(w)));
          if (!li.hidden) found++;
        }
        panel.hidden=!found;
        panel.open=!!(active && found && found<=8);
        panel.firstElementChild.textContent=label+" · "+found+" 项";
        count+=found;
      }
      state.textContent=count ? "已显示 "+count+" 项，共 "+items.length+" 项" : "没有匹配的缺项，请更换关键词或清除筛选。";
      clear.disabled=!active;
    }
    filter();
    const control=(label,node)=>div("field",ctx.label(node.id,label),node);
    return div("evidence-gaps",
      div("gap-tools",control("查找缺项",search),control("范围",scope),pin && control("脚号",pin)),
      div("line",state,clear),div("gap-index",panels.map(p=>p.panel)));
  }
  function padChanges(changes,go) {
    const value=(change,side)=>{
      const v=change[side], key=change.key;
      if (key==="count") return v ? "有此焊盘" : "缺少焊盘";
      if (key==="plated") return v ? "有镀层" : "无镀层";
      return v==null ? "未填" : String(v)+(change.unit ? " "+change.unit : "");
    };
    const rows=changes.map(c=>{
      const item=c.key==="count" ? "数量" : names[c.key] || c.key;
      const target=c.candidate_row ? "candidate" : c.original_row && c.key==="count" ? "original" : null;
      const index=target && c[target+"_row"];
      const locate=go && target && go(target+".pattern.pads."+(index-1)+"."+(c.key==="count" ? "number" : c.key),
        side[target]+"第 "+index+" 枚");
      const delta=c.delta ? (Number(c.delta)>0 ? "+" : "")+c.delta+" mm" : "—";
      return [c.pin,item,value(c,"original"),value(c,"candidate"),delta,locate || "需逐行核对"];
    });
    const labels=["脚号","差异项","原件","候选","候选减原件","物理行"];
    const grid=table(labels,rows,"逐枚焊盘差异");
    grid.classList.add("pad-comparison");
    grid.querySelectorAll("td").forEach(cell=>cell.dataset.label=labels[cell.cellIndex]);
    return rows.length>4 ? el("details","gap-notes",el("summary","","逐枚查看差异 · "+rows.length+" 项"),grid) : grid;
  }
  function issues(items,name,go,filterable=false,download=null) {
    if (!items.length) return null;
    const heading=div("line",el("h3","",name+" · "+items.length+" 项"),download);
    const list = rows => el("ul","limit-issues",rows.map(x => el("li","",
      div("gap-description",bold(title(x.field)),p(x.message),
        x.pad_changes && padChanges(x.pad_changes,go),
        x.needed_source && small("核对依据 · "+x.needed_source),
        x.additional?.length && el("details","gap-notes",
          el("summary","","同一字段的其他说明 · "+x.additional.length),x.additional.map(reason=>p(reason))),
        el("code","",x.field)),
      go && !x.pad_changes && go(x.field))));
    if (filterable && items.length>6 && items.every(item=>item.group)) {
      return div("evidence-gaps",heading,
        p("先核对型号与基准。展开各组可定位到量测字段，筛选只改变显示范围。","hint"),
        groupedGaps(items,list));
    }
    return div("evidence-gaps",
      heading, list(items.slice(0,4)),
      items.length > 4 && details("travel-"+name, "其余 " + (items.length-4) + " 项",list(items.slice(4))));
  }
  function view(value,go,query) {
    const t=value.travel;
    const checklist=value.checklist;
    const download=checklist?.items.length>0 && ctx.download(
      "BoardFit-evidence.json",checklist,"导出完整核对清单","export-checklist");
    const f=t.status,model=value.models,ok=f==="within";
    const warning = !t.geometry && (f==="blocked" ? "已有冲突无法靠沿边平移消除，请先核对下面的具体条件。" :
      "资料还不足，暂不计算位移区间。先补一项、有依据后再复算。");
    return box(div({class:"limit-view",id:"travel-study","data-status":f},
      div("line",el("h2",{id:"travel-title",tabindex:"-1"},status[f]),
        chip("只读 · 不签发计划",ok && !t.best?.boundary ? "real" : "review")),
      p(value.ref+" · "+(model.original || "原件未填")+" → "+(model.candidate || "候选未填")+
        " · "+({synthetic:"合成教学",catalogue:"库回执",mixed:"含合成记录",measured:"自报量测"}[value.origin] || "待核"),"limit-part"),
      value.sheet?.receipts && p(value.sheet.receipts.original.code+" → "+value.sheet.receipts.candidate.code+
        (value.catalogue?.verified ? " · 已对照本机库回执，只核对了可追溯的几何字段。" :
          " · 这份底稿尚未与本机库几何回执核对一致。"),"hint"),
      t.geometry ? solution(t,query) : note(warning,"amber"),
      t.vertical && heightView(t.vertical,go,value.independent),
      value.comparison && compare(value.comparison),
      issues(checklist?.items.filter(x=>x.kind==="blocked") || t.blockers,"需先核对的冲突",go,false,download),
      issues(checklist?.items.filter(x=>x.kind==="missing") || t.missing,"还需要的依据",go,true,
        !t.blockers.length && download),
      div("limit-pending",bold("仍未验证"),bullets(t.unverified))));
  }
  return {view};
};
