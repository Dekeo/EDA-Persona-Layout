/* A pair is read-only. Only the existing single-candidate review can be accepted. */
const fmt=(v,n=3)=>String(Number(v.toFixed(n)));
const signed=(v,n=3)=>v===0?"0":(v>0?"+":"−")+fmt(Math.abs(v),n);
const title={direct:"直接改线",other:"间接改线",kept:"原线保留"};
const joined=values=>values.length?values.join("、"):"无";
const moveText=row=>row ? fmt(row.dist_mm,5)+" mm"+(row.d_rot_deg?" · "+signed(row.d_rot_deg)+"°":"")+
  (row.layer_changed?" · 换层":""):"未移动";
const mm=v=>fmt(v,Math.abs(v)<.01?6:2)+"\u00a0mm";
const label=(a,b)=>a+" → "+b;

export function pairSummary(pair) {
  if(pair.equivalent) return "器件位姿、网表和铜线几何等价。";
  const moved=pair.diff.layout.moved;
  if(!pair.diff.routing.changed_nets.length&&moved.length===1) {
    return moved[0].ref+" 位姿相差 "+moveText(moved[0])+"，全部走线和过孔几何一致。";
  }
  const delta=pair.delta,parts=[];
  if(pair.preserved_instead.length) parts.push("留住 "+joined(pair.preserved_instead));
  if(pair.newly_changed.length) parts.push("新增改线 "+joined(pair.newly_changed));
  parts.push(delta.changed===0?"改网数不变":(delta.changed>0?"多改 ":"少改 ")+Math.abs(delta.changed)+" 个网络");
  parts.push(!delta.length_mm?"走线等长":"走线"+(delta.length_mm>0?"增加":"缩短")+"约 "+mm(Math.abs(delta.length_mm)));
  parts.push(!delta.vias?"过孔数不变":"过孔"+(delta.vias>0?"增加 ":"减少 ")+Math.abs(delta.vias)+" 个");
  return parts.join("，")+"。";
}

export function displayAdvice(pair, preference, names) {
  const a=pair.left,b=pair.right;
  const badge=side=>names[side.kind];
  const compared=landingPair(pair);
  if(preference==="contact"&&compared) {
    const [ra,rb]=compared;
    const x=ra.minimum_mm,y=rb.minimum_mm;
    const winner=x===y?"两案持平":"倾向"+badge(x>y?a:b);
    return winner+"。"+ra.ref+" 两脚取较小余量，"+badge(a)+" "+signed(x,6)+" mm，"+badge(b)+" "+signed(y,6)+" mm。";
  }
  const reason=pair.preferred.filter(n=>a.changed_nets.includes(n)!==b.changed_nets.includes(n));
  const missed=c=>pair.preferred.filter(n=>c.changed_nets.includes(n)).length;
  const choices=[
    [c=>Object.keys(c.moved).length,"移动件数","件"],
    [c=>c.other_nets.length,"间接改网","网"],
    [c=>c.displacement_mm,"总位移","mm"],
    [missed,"优先网络中的改动","网"],
    [c=>c.changed_nets.length,"改网总数","网"],
    [c=>c.track_length_mm,"走线长度","mm"],
    [c=>c.via_count,"过孔","个"],
  ];
  const priority=preference==="length"?[5,6,0,1,2,3,4]:[0,1,2,3,4,5,6];
  for(const i of priority) {
    const [get,key,unit]=choices[i],x=get(a),y=get(b);
    if(x===y) continue;
    const what=(key==="优先网络中的改动"?"优先网 "+joined(reason)+" 受影响数":key);
    const places=unit==="mm"?(Math.abs(x-y)<.01?6:2):0;
    const preferred=x<y?a:b;
    return "倾向"+badge(preferred)+"。"+what+(unit==="mm"?"更短，":"更少，")+badge(a)+" "+fmt(x,places)+" "+unit+"，"+
      badge(b)+" "+fmt(y,places)+" "+unit+"。"+(preferred.contacts.some(p=>p.edge_review!==false)?"仍需核对焊盘搭接。":"");
  }
  return pair.equivalent?"两案几何等价，没有优先项。":"两案统计持平，仍需核对逐网几何。";
}

function landingPair(pair) {
  if(![pair.left.kind,pair.right.kind].includes("balance")||pair.diff.routing.changed_nets.length) return null;
  const ref=pair.diff.layout.moved[0]?.ref;
  const a=pair.left.landings[ref],b=pair.right.landings[ref];
  return a&&b?[a,b]:null;
}

function locatePad(pair,ui,side,pad,ref) {
  const hit=pair[side].contacts.find(h=>h.pad===pad.pad);
  ui.onInspect({net:pad.net,hit,contactSide:side,landing:{...pad,ref}});
}

function locateContact(pair,ui,side,hit) {
  const row=pair[side].landings[hit.ref]?.pads.find(p=>p.pad===hit.pad);
  if(row) return locatePad(pair,ui,side,row,hit.ref);
  ui.onInspect({net:hit.net,hit,contactSide:side});
}

function showLandings(group,pair,ui) {
  const {create,button,names,onInspect,balanceFrom,onCompare}=ui;
  const both=[pair.left,pair.right],sides=["left","right"];
  const hits=sides.flatMap(side=>pair[side].contacts.map(hit=>({hit,side})));
  const risk=hits.filter(p=>p.hit.edge_review!==false);
  const together=balanceFrom&&both.every(c=>[balanceFrom,"balance"].includes(c.kind));
  if(!risk.length&&!together&&!balanceFrom) return;
  const block=create("div",undefined,"trade-contact");
  block.id="bf-pair-contact";
  if(risk.length) {
    const {side,hit}=risk[0];
    const gap=hit.section?"，中点距边 "+fmt(hit.midpoint_inset_mm,6)+" mm":"";
    block.append(create("p",names[pair[side].kind]+" · "+hit.pad+" 与 "+hit.net+" 在焊盘边缘相接"+gap+
      (risk.length>1?"。共 "+risk.length+" 处待核":"")+"。请复核原生 DRC。","caution"));
  }
  if(together) {
    const part=hits.find(p=>p.hit.edge_review!==false)?.hit.ref;
    const a=pair.left.landings[part],b=pair.right.landings[part];
    if(a&&b) {
      const chart=create("table",undefined,"trade-reserve");
      const header=create("tr");
      for(const h of ["线边余量 / mm",...both.map(c=>names[c.kind])]) header.append(create("th",h));
      chart.append(header);
      for(const pad of a.pads) {
        const mate=b.pads.find(p=>p.pad===pad.pad&&p.net===pad.net);
        if(!mate) continue;
        const row=create("tr"),cell=create("td");
        const jump=button(pad.pad+" "+pad.net,()=>onInspect({net:pad.net}),null,"link");
        cell.append(jump);row.append(cell);
        for(const [i,entry] of [pad,mate].entries()) {
          const value=signed(entry.reserve_mm,6),cell=create("td");
          const measure=button(value,()=>locatePad(pair,ui,sides[i],entry,part),null,"link");
          measure.dataset.landing=entry.pad;
          measure.dataset.column=sides[i];
          measure.classList.add(entry.reserve_mm<=0?"caution":"good");
          measure.title=names[both[i].kind]+" · 放大 "+entry.pad+" · 余量 "+value+" mm";
          measure.setAttribute("aria-label",measure.title);
          cell.append(measure);
          row.append(cell);
        }
        chart.append(row);
      }
      block.append(chart,create("p","点数值看焊盘。每脚取相接线段中心线距最近盘边的最大值，再扣半线宽。负值表示线宽越过边缘。","hint"));
    }
  }
  const links=create("div",undefined,"trade-contact-actions");
  for(const {hit,side} of (together?hits:risk).slice(0,2)) {
    const b=button("看"+names[pair[side].kind]+" "+hit.pad,()=>locateContact(pair,ui,side,hit));
    b.dataset.contactSide=side;
    links.append(b);
  }
  if(balanceFrom&&!together) links.append(button("对比"+names[balanceFrom]+"与微调",()=>onCompare(balanceFrom,"balance"),"compare-balance"));
  block.append(links);
  group.append(block);
}

export function renderContrast(parent, pair, ui) {
  const {create,button,names,keys,preference,onPreference,onSwap,onChoose,onInspect,onShow,viewing,choice}=ui;
  const a=pair.left,b=pair.right,n1=names[a.kind],n2=names[b.kind];
  const group=create("div",undefined,"trade");
  group.id="bf-pair";
  group.setAttribute("aria-label","任选两案比较");
  const prompt=create("div",undefined,"trade-heading");
  prompt.append(create("strong","同一原板 · 两案比较"),create("span","离线回读通过","good"));
  const selects=create("div",undefined,"trade-selects");
  const select=(name,side,other)=>{
    const field=create("label",name);
    const menu=create("select");
    menu.id="bf-pair-"+side;
    menu.setAttribute("aria-label",name);
    for(const key of keys) {
      const option=new Option(names[key],key);
      option.disabled=key===other;
      menu.add(option);
    }
    menu.value=pair[side].kind;
    menu.onchange=()=>onChoose(side,menu.value);
    field.append(menu);
    return field;
  };
  const reverse=button("⇄",onSwap,"pair-swap");
  reverse.title="对调两案";
  reverse.setAttribute("aria-label","对调两案");
  selects.append(select("从","left",b.kind),reverse,select("换到","right",a.kind));
  const summary=create("p",pairSummary(pair),"trade-summary");
  summary.id="bf-pair-summary";
  summary.setAttribute("aria-live","polite");
  const strip=create("div",undefined,"trade-strip");
  const delta=pair.delta;
  for(const [id,key,v,unit] of [["moved","移动",delta.moved,"件"],["changed","改网",delta.changed,"网"],
      ["length","线长",delta.length_mm,"mm"],["vias","过孔",delta.vias,"个"]]) {
    const cell=create("div");
    cell.id="bf-pair-delta-"+id;
    cell.append(create("span",key),create("b",signed(v,Math.abs(v)<.01?6:2)+" "+unit));
    strip.append(cell);
  }
  const jump=create("div",undefined,"trade-jumps");
  const refs=Array.from(new Set([...Object.keys(a.moved),...Object.keys(b.moved)]));
  const nets=[...pair.preserved_instead,...pair.newly_changed];
  const firstNet=nets[0]||pair.diff.routing.changed_nets[0]||a.contacts[0]?.net||b.contacts[0]?.net;
  const important=refs.find(r=>a.margins[r]?.length||b.margins[r]?.length)||refs[0];
  if(firstNet) jump.append(button("看 "+firstNet+" 铜线",()=>onInspect({net:firstNet}),"pair-net"));
  if(important) jump.append(button("定位 "+important,()=>onInspect({ref:important}),"pair-ref"));
  const measures=create("p",pair.same_poses?"两案位姿相同":"两案位姿有变化","hint");
  if(important) {
    const fa=moveText(a.moved[important]),fb=moveText(b.moved[important]);
    measures.textContent+=" · "+important+" "+(pair.same_poses?fa:label(fa,fb));
  }
  group.append(prompt,selects,summary,strip,measures,jump);
  showLandings(group,pair,ui);
  const picks=create("div",undefined,"trade-view");
  for(const [side,k] of [["left",a.kind],["right",b.kind]]) {
    const selected=choice===k&&!viewing;
    const pick=button((selected?"查看中 · ":"查看")+names[k],()=>onShow(k),"pair-show-"+side);
    pick.setAttribute("aria-pressed",String(selected));
    picks.append(pick);
  }
  group.append(picks);
  if(viewing) group.append(create("p","两案对照中。打开单案后才能接受。","hint"));
  const more=create("details",undefined,"trade-nets");
  more.id="bf-pair-breakdown";
  const rows=pair.net_rows.slice().sort((x,y)=>Number(y.different)-Number(x.different));
  more.append(create("summary","逐网差异 "+rows.filter(r=>r.different).length+" / "+rows.length+"　位移与限高"),
    create("p","列序为 "+label(n1,n2)+"，增减量按右减左。直接、间接均相对原板判断。","hint"));
  const grid=create("table");
  const tr=create("tr");
  for(const k of ["网络",n1,n2,"Δ mm","Δ 孔"]) tr.append(create("th",k));
  grid.append(tr);
  for(const row of rows) {
    const r=create("tr",undefined,row.different?"trade-different":"");
    const link=button(row.net,()=>onInspect({net:row.net}),null,"link");
    link.dataset.pairNet=row.net;
    link.title=row.different?"定位两案不同的铜线":"查看两案保留的相同铜线";
    const td=create("td");td.append(link);
    r.append(td);
    for(const side of ["left","right"]) {
      const word=title[row[side]];
      const state=create("td",row[side]==="kept"?"保留":word.slice(0,2));
      state.title=word;
      r.append(state);
    }
    r.append(create("td",signed(row.length_mm,Math.abs(row.length_mm)<.01?6:2)),create("td",signed(row.vias)));
    grid.append(r);
  }
  more.append(grid,create("p","间接改网　"+n1+" "+joined(a.other_nets)+"　"+n2+" "+joined(b.other_nets)));
  for(const ref of refs) {
    const item=button(ref+"　"+label(moveText(a.moved[ref]),moveText(b.moved[ref])),()=>onInspect({ref}),null,"trade-move");
    item.dataset.pairRef=ref;
    more.append(item);
    for(const side of [a,b]) {
      for(const m of side.margins[ref]||[]) more.append(create("p",names[side.kind]+" · "+m.name+" "+
        (m.kind==="z"?"高度余量":"平面间隔")+" "+fmt(m.gap_mm,5)+" mm",m.gap_mm<=0?"caution":"hint"));
    }
  }
  group.append(more);
  const gates=create("details",undefined,"trade-proof");
  gates.id="bf-pair-proof";
  gates.append(create("summary",pair.checks.locks+" 项锁定 · 原壳与电气复核"),
    create("p",pair.checks.pieces+" 件。已重读两份 PCB，锁定位姿、开孔、限高、网表、铜线连通和二维净距通过。"),
    create("p","硬保护网络　"+joined(pair.protected)),
    create("p","优先保留　"+joined(pair.preferred)),
    create("p","原板 SHA-256　"+pair.baseline_hash,"report-path"));
  for(const col of [a,b]) {
    gates.append(create("p",names[col.kind]+" SHA-256　"+col.hash,"report-path"));
    if(col.schematic!=="passed") gates.append(create("p",names[col.kind]+"的原理图追踪待核。","caution"));
  }
  for(const message of new Set([...a.manual,...b.manual])) gates.append(create("p",message,"caution"));
  gates.append(create("p","仅离线复验。原生 ERC、DRC 与实物装配需另核。","hint"));
  group.append(gates);
  const style=create("div",undefined,"trade-priority");
  const chooser=create("select");
  chooser.id="bf-pair-priority";
  chooser.setAttribute("aria-label","显示偏好");
  chooser.add(new Option("少动器件和网络","changes"));
  chooser.add(new Option("走线更短","length"));
  if(landingPair(pair)) chooser.add(new Option("焊盘搭接余量大","contact"));
  chooser.value=Array.from(chooser.options).some(o=>o.value===preference)?preference:"changes";
  const advice=create("p",displayAdvice(pair,chooser.value,names));
  advice.id="bf-pair-advice";
  advice.setAttribute("aria-live","polite");
  chooser.onchange=()=>{
    onPreference(chooser.value);
    advice.textContent=displayAdvice(pair,chooser.value,names);
  };
  style.append(create("span","显示偏好"),chooser);
  group.append(style,advice,create("p","偏好只影响这段建议。选定方案后需单独接受。","hint"));
  parent.append(group);
}

export function inspectContrast(box,pair,focus,ui) {
  const {names,create,button,onInspect,onShow,choice}=ui;
  const a=pair.left,b=pair.right;
  const path=label(names[a.kind],names[b.kind]);
  const top=create("div",undefined,"line");
  top.append(create("strong",path+" · "+(focus?.ref||focus?.net||"两案铜线")),
    button("回到"+names[choice]+"单案",()=>onShow(choice),"pair-return","link"));
  box.append(top);
  if(focus?.net) {
    const net=focus.net;
    const row=pair.net_rows.find(r=>r.net===net);
    if(!row) return box.append(create("p","此次比较没有该网的铜线。"));
    const txt=side=>names[pair[side].kind]+" "+title[row[side]]+" · "+fmt(row[side+"_mm"],4)+" mm / "+row[side+"_vias"]+" 孔";
    box.append(create("p",label(txt("left"),txt("right"))),
      create("p","线长 "+signed(row.length_mm,6)+" mm　过孔 "+signed(row.vias)+" 个　"+(row.different?"铜线几何不同":"几何一致")));
    const change=pair.diff.routing.changes[net];
    const contacts=["left","right"].flatMap(side=>pair[side].contacts.filter(p=>p.net===net).map(hit=>({side,hit})));
    const onBoard=contacts.find(c=>c.side===focus.contactSide&&c.hit===focus.hit);
    if(onBoard) {
      const {side,hit}=onBoard;
      box.append(create("p",names[pair[side].kind]+" · "+hit.pad+" · "+(hit.layer===1?"顶层":"底层")+
        (hit.section?" · 盘内中心线 "+fmt(hit.inside_length_mm,6)+" mm · 中点距边 "+fmt(hit.midpoint_inset_mm,6)+" mm":"")+
        " · 线宽 "+fmt(hit.width_mm,6)+" mm",hit.edge_review!==false?"caution":"hint"));
    } else if(focus.landing) {
      const entry=focus.landing;
      box.append(create("p",names[pair[focus.contactSide].kind]+" · "+entry.pad+" · 线中心距边 "+fmt(entry.inset_mm,6)+
        " mm · 半线宽 "+fmt(entry.width_mm/2,6)+" mm · 余量 "+signed(entry.reserve_mm,6)+" mm"));
    }
    if(change) box.append(window.BoardFitDrawing.breakdown(change,net,onInspect,focus.hit));
    if(contacts.length>1||!onBoard) {
      const bar=create("div",undefined,"trade-contact-actions");
      for(const {side,hit} of contacts) {
        const jump=button(names[pair[side].kind]+" · "+hit.pad+" 搭接",()=>locateContact(pair,ui,side,hit));
        jump.setAttribute("aria-pressed",String(hit===focus.hit));
        bar.append(jump);
      }
      box.append(bar);
    }
  } else if(focus?.ref) {
    const ref=focus.ref;
    const part=side=>{
      const p=side.parts.find(c=>c.ref===ref);
      return "("+fmt(p.x,4)+", "+fmt(p.y,4)+") mm · "+fmt(p.rotation)+"°";
    };
    box.append(create("p",label(part(pair.before),part(pair.after))),
      create("p","相对原板　"+label(moveText(a.moved[ref]),moveText(b.moved[ref]))));
    if(a.margins[ref]?.length) {
      const row=a.margins[ref][0];
      box.append(create("p",names[a.kind]+" · "+row.name+" "+(row.kind==="z"?"高度余量":"平面间隔")+" "+fmt(row.gap_mm,5)+" mm"));
    }
    if(b.margins[ref]?.length) {
      box.append(create("strong",names[b.kind]+" · 限高核对"),
        window.BoardFitDrawing.margins({height_margins:b.margins},ref,onInspect,focus.hit));
    }
  } else {
    box.append(create("p",pairSummary(pair)));
  }
}
