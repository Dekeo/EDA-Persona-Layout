/* Only prelabelled dimensions drive these sketches. Model strings stay in text nodes. */
window.BoardFitOptics = (ctx, tabs, pointTo) => {
  "use strict";
  const {report, el, div, p, bold, small, box, chip, note, hash, link, row, figure, split, keyVal,
    group, toggle, head, metric, table, label, select, redraw, details, quote, draw, num, signed} = ctx;
  const data = report.optics;
  const names = ["USB4135", "USB4125"];
  const {old, part, cut, bad, faint, bed} = draw.colors;
  const groups = {land:"推荐布局", front:"插口与轴高", mate:"插合剖面"};
  const brief = name => name + " · " + data.documents[name].revision;
  const expected = name => Object.fromEntries(data.rows.filter(r => r.name === name)
    .map(r => [r.field, r.expected]));
  const [a,b] = names.map(expected);
  const status = {match:"吻合", absent:"留空正确", missed:"漏读", extra:"多填", different:"不符", failed:"失败"};
  const yes = item => ["match","absent"].includes(item.status);
  const right = r => yes(r.page) && yes(r.crop);
  const filters = {
    all: ["全部", () => true], wrong: ["任一视图有误", r => !right(r)],
    recovered: ["局部纠正", r => !yes(r.page) && yes(r.crop)],
    agree: ["一致但有误", r => r.agree && !right(r)],
    blank: ["图上未标", r => !r.expected],
  };
  let scene = "land", mode = "all", doc = "both", region = "all";

  function picture() {
    const diagram = draw.drawing("按两份实件图纸的直接标注绘制 · " + groups[scene],382);
    const {root, rect, line, text, dim, rise, cross, circle} = diagram;
    root.setAttribute("data-optics",scene);
    const scale = 24;
    [a,b].forEach((r,i) => {
      const x = 202 + 396*i, color = i ? part : old;
      text(x,34,brief(names[i]),color,21,"middle",true);
      const span = k => Number(r[k])*scale, mm = k => span(k)/2;
      if (scene === "land") {
        const d = mm("tabX"), y = 164, h = span("tabY");
        const slot = r.tabForm === "slot";
        for (const sign of [-1,1]) {
          for (const j of [0,1]) {
            const tx = x+d*sign, ty = y+h*j;
            // Icons distinguish the fixing technology. Only the distances
            // between the centre marks are drawn to a physical scale.
            if (slot) {
              rect(tx-12,ty-20,24,40,color,"#614b2d",2,null,12);
              rect(tx-6,ty-14,12,28,color,bed,1.6,null,6);
            } else rect(tx-18,ty-15,36,30,color,"#155058",2);
            cross(tx,ty,7,cut);
          }
          for (const k of ["outer","middle","inner"]) {
            const cx = x+mm(k)*sign;
            rect(cx-6,y-15,12,30,faint,"#335365",1.4);
            circle(cx,y,2.3,cut,cut);
          }
        }
        dim(x-mm("outer"),x+mm("outer"),103,y-16,r.outer,cut);
        text(x,70,"六触点 · 外对跨度",faint,16);
        dim(x-d,x+d,322,y+h+21,r.tabX,color);
        rise(y,y+h,x+d+42,x+d+21,r.tabY,color);
        text(x,222,slot ? "长槽" : "矩形贴片",color,20);
        text(x,360,"推荐布局 ±"+r.layoutTol,color,17);
      } else if (scene === "front") {
        const w = span("W"), h = span("H"), y = 176;
        line(x-160,y,x+160,y,faint,1.5,"6 5");
        rect(x-w/2,y-h/2,w,h,color,"none",3.5,null,h/2);
        rect(x-w*.31,y-6,w*.62,12,faint,"#496775",1.4,null,3);
        dim(x-w/2,x+w/2,100,y-h/2,r.W+"  "+r.Wplus+" / "+r.Wminus,color);
        rise(y-h/2,y+h/2,x+w/2+36,x+w/2,r.H,color);
        text(x,259,"高度  ±" + r.Htol,color,17);
        if (r.Z) {
          const foot = y + span("Z");
          line(x-135,foot,x+123,foot,faint,2,"8 4");
          rise(y,foot,x-148,x-105,r.Z,cut);
          text(x,309,"安装脚底至中心线",faint,18);
          text(x,344,r.Z + " mm",color,21,"middle",true);
        } else {
          text(x,309,"未核到同基准直标",bad,18);
          text(x,344,"轴高待核",bad,21,"middle",true);
        }
      } else {
        const start = x-121, length = k => Number(r[k])*37;
        const mouth = start+length("short"), stop = start+length("long");
        rect(start-34,164,34,90,faint,"#315063",1.6);
        rect(start,192,stop-start,34,faint,"#315063",1.6);
        for(const y of [174,234]) rect(mouth,y,stop-mouth+27,10,color,"none",2);
        for(const pos of [mouth,stop]) line(pos,155,pos,265,color,1.5,"4 5");
        dim(start,stop,92,165,r.long,color);
        dim(start,mouth,137,165,r.short,cut);
        dim(mouth,stop,299,254,"相减  "+num(Number(r.long)-Number(r.short),2),faint);
        text(x,350,"最小有效插深仍待核",bad,18);
      }
    });
    line(400,20,400,362,"#486779",1);
    return root;
  }

  function decision() {
    const pitches = data.spacing;
    const pair = (key,digits=2) => [a,b].map(r => num(Number(r[key]),digits)).join(" / ");
    if (scene === "front") return box(el("h2","","同样的开口，轴高证据有别"),
      keyVal([["插口宽",pair("W")+" mm"], ["插口高",pair("H")+" mm"],
        ["宽下偏差",pair("Wminus")+" mm"], ["安装脚底至轴心",a.Z+" / 待核"]]),
      note("A6 试算用外高的一半推测轴高。拿到焊后基准前，应保持待核。","amber"),
      row(link("panel","换两种轴高试算"), link("intake","查看补测项","quiet")));
    if (scene === "mate") return box(el("h2","","两道尺寸不能替代插深要求"),
      keyVal([["同起点长尺寸",pair("long")+" mm"],["同起点短尺寸",pair("short")+" mm"],
        ["名义差值",num(Number(a.long)-Number(a.short),2)+" mm · 推算"],
        ["最小有效插深","两图均未核到直标"]]),
      note("还需确认实际插头、接触行程、壳壁厚度、插口缩进和包胶止挡。","amber"),
      link("panel","检查包胶是否进入孔口"));
    const dx = pitches.tabX, dy = pitches.tabY;
    return box(el("h2","","同一插口，固定脚不能照搬"),
      p("两款的六触点横向跨度吻合。USB4125 还需要四处长槽，直接复用 USB4135 的矩形贴片布局会缺槽。"),
      keyVal([["固定脚横距差",signed(dx.nominal_mm,2)+" mm"],
        ["居中后单侧偏差",num(Math.abs(dx.half_mm))+" mm"],
        ["固定脚排距差",signed(dy.nominal_mm,2)+" mm"],
        ["最小间距差 X / Y",num(dx.min_pitch_difference_mm,2)+" / "+num(dy.min_pitch_difference_mm,2)+" mm"]]),
      note("按 A2 减 A6，假定两张图的布局公差分别作用于标注间距。平移无法消除间距差。","amber"));
  }

  function slotEvidence() {
    // A drawing comparison is not enough to claim the four apertures.
    // Tie every jump to the physical ID in the checksummed library stream.
    const parts=report.catalogue.survey.items.filter(item=>item.drawing?.sha256===data.documents.USB4125.sha256 &&
      item.drawing_check?.additional_grid && item.source_sha256).sort((x,y)=>x.code.localeCompare(y.code));
    if (!parts.length) return null;
    const tab = data.rows.find(r=>r.name==="USB4125" && r.field==="tabForm");
    const title=tab.agree && !right(tab) ? "两次都答错了固定脚，怎样查证？" : "固定脚究竟有没有槽？";
    const card=item=>{
      const check=item.drawing_check, add=check.additional_grid;
      const slots=item.pads.filter(r=>r.hole==="SLOT" && r.source_hole?.drilled);
      const pins=item.terminal_groups.filter(t=>slots.some(s=>s.pin===t.number));
      const bad=check.dimensions.filter(r=>!r.within_tolerance).sort((a,b)=>Math.abs(b.delta_mm)-Math.abs(a.delta_mm))[0];
      const slotLabels=pins.map(z=>z.number+" 号 × "+z.physical_ids.length+" · "+
        (z.symbol_entries.map(e=>e.label).join(" / ") || "无符号证据")).join("，");
      return box(div("line",el("h3","",item.model),chip(item.code,"blocked")),
        p(item.drawing.note,"hint"),
        keyVal([["固定脚与符号",slotLabels],["原板接网","待核"],
          ["图纸与库超差",add.total_outside+" / "+add.total_count+" 项"]]),
        bad && row(ctx.btn("optic-pad-"+item.code,bad.dimension,
          ()=>pointTo(item,bad.dimension.split(" ")[0]),"quiet"),
          small("图纸 "+num(bad.drawing_mm,2)+" → 库 "+num(bad.library_mm,7)+" mm")),
        row(small("查实际槽孔"),slots.map(r=>ctx.btn("optic-slot-"+item.code+"-"+r.id,
          r.id,()=>pointTo(item,r.id,true),"compact"))));
    };
    const answer = item => item.value===null ? "失败" : item.value || "留空";
    return div("optic-library",
      div("line",el("h2","",title),chip("库源流 · "+parts.length+" 个料号","real")),
      p("USB4125 A6 · 图示为 "+tab.expected+"，整页回答 "+answer(tab.page)+"，局部回答 "+answer(tab.crop)+
        "。以下独立读取封装记录，点实体编号可查看孔型与长短轴。"),
      div("twocol",parts.map(card)));
  }

  function records() {
    const rows = data.rows.filter(r => (doc==="both" || r.name===doc) &&
      (region==="all" || r.group===region) && filters[mode][1](r));
    const measured = item => div("optic-answer",bold(item.value===null ? "无回执" : item.value || "空"),
      chip(status[item.status],yes(item) ? "real" : "blocked"));
    const list = rows.map(r => [
      brief(r.name), groups[r.group], bold(r.title), r.expected || "未标",
      measured(r.page), measured(r.crop), r.agree ? (right(r) ? "一致" : chip("同误","blocked")) : "—",
    ]);
    return box(div("line",el("h2","","逐项核对 · mm"),chip(rows.length+" / "+data.rows.length+" 项")),
      row(label("optic-doc","图纸"),select("optic-doc",[["both","两份图纸"],...names.map(k=>[k,brief(k)])],doc,
        v=>{doc=v;redraw();}),
        label("optic-region","区域"),select("optic-region",[["all","全部区域"],...Object.entries(groups)],region,
          v=>{region=v;redraw();}),
        label("optic-filter","结果"),select("optic-filter",Object.entries(filters).map(([k,f])=>[k,f[0]]),mode,
          v=>{mode=v;redraw();})),
      p("核对值取自两份版次的直接标注。rect 表示矩形，slot 表示有槽。未标的项目只接受留空。","hint"),
      div({id:"optic-table"},list.length ? table(["图纸","视图","字段","预置核对值","整页回答","局部回答","两次"],
        list,"整页与局部独立作答和核对值") : note("该条件下无记录。可切换视图或放宽显示筛选。")));
  }

  return () => {
    const {page,crop} = data.summary;
    const score = s => s.correct+" / "+s.total;
    const printed = s => "直接标注 "+s.match+"/"+s.printed+" · 正确留空 "+s.absent+"/"+(s.total-s.printed);
    const model = data.model.model || "无完整模型回执";
    const buttons = group("对照区域",Object.entries(groups).map(([k,v])=>
      toggle("optic-"+k,v,scene===k,()=>{scene=k;region=k;redraw();})));
    const pictureNote = {land:"只比较标注跨度。固定脚和触点均用示意符号，不能据此制板。",
      front:"开口宽高来自标注。圆角、舌片仅作示意。旧壳的面板开孔需另测。",
      mate:"插合图共用同一起点。相减为规则推算，包胶、壁面与接触行程待核。"};
    return [tabs(),head("放大图纸，哪些读数仍会错？",
      "GCT 两份真实图纸 · " + model + " 本机抄录。下图只使用事先核对的尺寸。",chip("只读 · 禁止直接换型","blocked")),
      split(figure(groups[scene]+" · 两款母座",picture(),[["old",brief(names[0])],["limit",brief(names[1])]],
        pictureNote[scene],buttons),decision()),
      div("stats",metric("整页吻合",score(page),printed(page)),metric("局部吻合",score(crop),printed(crop)),
        metric("两次读数相同",data.agreement+" 项","同页不同视图，不能当成两份证据"),
        metric("一致但有误",data.false_agreement+" 项","含同样漏读或误填，仍需查图","negative")),
      slotEvidence(),records(),
      details("optic-evidence","查看抄录原文、视区像素和图纸摘要",
        p(data.scope),p(data.scoring),
        keyVal([["预置方案",hash(data.protocol_sha256)],["模型",hash(data.model.model_sha256)],
          ["视觉投影",hash(data.model.projector_sha256)],
          ...names.map(k=>[brief(k)+" · 第 "+data.documents[k].page+" 页",hash(data.documents[k].sha256)])]),
        ...Object.entries(data.observations).map(([key,r])=>{
          const [name,g,v]=key.split("-");
          return div("optic-raw",bold([brief(name),groups[g],v==="page"?"整页":"局部",r.pixels.join(" × ")+" px",
            r.ok ? num(r.seconds,2)+" s" : "失败"].join(" · ")),quote(r.raw || "未读到有效结果"),hash(r.sha256));
        })),
      row(link("catalogue","回到料号核查"),link("panel","插头与支柱"),link("proof","回执与证据","quiet"))];
  };
};
