"use strict";
const data=window.boardfitEvidence;
const $=id=>document.getElementById(id);
const node=(tag,text,cls)=>{
  const el=document.createElement(tag);
  if(text!==undefined) el.textContent=text;
  if(cls) el.className=cls;
  return el;
};
function add(el,items){for(const child of items) el.append(child); return el;}
function link(text,path){const a=node("a",text);a.href=path;return a;}
function button(text,action,on=false){
  const b=node("button",text); b.onclick=action; b.setAttribute("aria-pressed",String(on));return b;
}
function copyPath(path,display,label="复制工程路径"){
  const copy=button(label,async()=>{
    const absolute=decodeURIComponent(new URL(path,location.href).pathname).replace(/^\/(?=[A-Za-z]:)/,"").replaceAll("/","\\");
    try{await navigator.clipboard.writeText(absolute);copy.textContent="已复制";}
    catch{display.textContent=absolute;const range=document.createRange();range.selectNodeContents(display);const sel=getSelection();sel.removeAllRanges();sel.addRange(range);copy.textContent="按 Ctrl+C";}
  });
  return copy;
}
function gallery(pictures,folder=data.browserDir,available=data.browser.shots) {
  const box=node("div",undefined,"thumbs");
  for(const [name,label] of pictures) {
    if(available&&!available.includes(name)) continue;
    const src=folder+"/screenshots/"+name+".png";
    const a=link("",src),img=node("img"); img.src=src;img.alt=label;img.loading="lazy";
    a.append(img,node("span",label));box.append(a);
  }
  if(!box.childElementCount) box.append(node("p","浏览器截图待验证。","small"));
  return box;
}
function grid(rows,selected=-1){
  const table=node("table");
  rows.forEach((row,i)=>{
    const tr=node("tr");
    row.forEach((v,j)=>{
      const td=node(i?"td":"th",undefined,j===selected?"active":"");
      td.append(v);tr.append(td);
    });
    table.append(tr);
  });return table;
}
const fmt=(v,n=3)=>Number(v.toFixed(n)).toString();
const keys=["B","B2","A","C"];
const titles={A:"八灯环随面板移动",B:"保留原壳，避开横梁",B2:"加宽限高区",C:"按键冲突与回滚"};
const labels={baseline:"原板",panel:"面板",radial:"随环",local:"局部",full:"整体",retrace:"同位置重布",keep:"留线",rejoin:"重接",grid:"网格对照"};
const shots={
  A:[["A-result","八灯环回读"],["A-drag","拖动整组"],["A-plan","确认前审核"],["A-radial","随环布局对照"]],
  B:[["B-diff","局部与整体"],["B-C3","定位 C3"],["B-RAMP","定位 RAMP"],["B-contact","保留线与焊盘交点"]],
  B2:[["B2-retrace","同位置重布，额外变化 "+(data.cases.B2.candidates.retrace.other_nets.join("、")||"0 网")],["B2-diff","加宽限高区的候选"],["B-stale","第二个标签页被拦截"]],
  C:[["C-overlap","拦截开孔重叠"],["C-accepted","接受修正"],["C-editable","生成编辑副本"],["C-restored","恢复原版"],["C-timeline","同一基准的评审记录"]]
};
const B=data.cases.B;
const local=B.candidates.local,full=B.candidates.full;
const registered=data.roundFiles||[];
const verified=registered.filter(r=>r.status==="passed").length;
const official=registered.length?{...data.checks.official,count:registered.length,verified,
  status:verified===registered.length?"passed":registered.some(r=>r.status==="failed")?"failed":"not_run"}:data.checks.official;
const native=data.native;
const nativeState=native?"主案例 "+native.confirmed+"/"+native.main+" 份候选保存重开后通过原生 ERC/DRC。":"";
if(native) {
  const nav=link("立创 EDA 实测",native.index);
  nav.id="native-evidence";
  document.querySelector("header nav").append(nav);
}
$("stamp").textContent="本机记录　"+data.timestamp;
$("phase").textContent=data.stage;
$("lead").textContent="案例 B 将移动器件从 "+full.moved.length+" 件减到 "+local.moved.length+" 件，变化网络从 "+full.changed_nets.length+" 个减到 "+local.changed_nets.length+" 个。"+B.locks.length+" 个锁定对象保持原位，两版未布通连接均为 0。"+(data.checks.pytest?"pytest 通过 "+data.checks.pytest.passed+"，失败 "+data.checks.pytest.failed+"，跳过 "+data.checks.pytest.skipped+"。":"完整回归待验证。");
$("limits").textContent=(official?.status==="passed"?"本轮官方格式已通过。":official?.status==="failed"?"有文件未通过官方格式校验，请查看逐文件清单。":official?.reason?"本机未找到可运行的 EDA CLI，官方格式待验证。":"官方格式待验证。")+
  (native?nativeState+"仍需核对实际高度、插头空间、STEP 与实物装配。":"离线检查覆盖铜线连通、二维净距和装配包围盒。原生 ERC/DRC、STEP、插头空间和实物仍需复核。");
if(native) $("limits").append(" ",link("查看原生截图与检查边界",native.index));
const setup="Set-Location '"+data.root.replaceAll("'","''")+"'\n$env:EDA_PERSONA_OFFLINE_ONLY = '1'\n.\\.venv\\Scripts\\eda-persona.exe ";
$("launch").textContent=setup+"ui --output-root outputs/boardfit/workbench";
$("repeat").textContent=setup+"boardfit --case all --out outputs/boardfit/replay";
document.querySelectorAll("[data-copy]").forEach(b=>b.onclick=async()=>{
  const pre=$(b.dataset.copy);
  try {await navigator.clipboard.writeText(pre.textContent);b.textContent="已复制";}
  catch {const r=document.createRange();r.selectNodeContents(pre);const s=getSelection();s.removeAllRanges();s.addRange(r);b.textContent="按 Ctrl+C";}
});
const reviews={...data.stressViews,...data.cases};
if(data.reimport) reviews.reimport=data.reimport.view;
if(data.launcher) $("launch-tip").textContent="本页展示回读快照。要拖动窗口、生成工程，请双击同目录的「启动工作台.cmd」，或复制 PowerShell 命令。";
if(data.installation) $("launch-tip").append(" ",link("复核快照与启动记录","#local-proof"));
if(data.editable) {
  const samples=link("打开可编辑示例","#project-files");
  samples.onclick=()=>{if(!data.editable.cases[key]) select("B");};
  $("launch-tip").append("　",samples);
}
const info=$("location");
function updateMore(){
  const b=$("more-info");
  b.hidden=info.scrollHeight<=info.clientHeight+1;
  b.textContent=info.scrollTop+info.clientHeight>=info.scrollHeight-1?"回到明细顶部":"查看下方明细";
}
$("more-info").onclick=()=>{
  const top=info.scrollTop+info.clientHeight>=info.scrollHeight-1;
  info.scrollTop=top?0:info.scrollTop+info.clientHeight-20;
  info.focus({preventScroll:true});
};
info.addEventListener("scroll",updateMore);
info.addEventListener("toggle",updateMore,true);
new ResizeObserver(updateMore).observe(info);
let key="B", choice="local", mode="delta", focus=null;
function select(k){key=k;choice=reviews[k].demonstrated||reviews[k].recommended;mode="delta";focus=null;$("layer").value="0";render();}
function revealBoard() {
  const box=document.querySelector(".graphic").getBoundingClientRect();
  if(box.top<0||box.bottom>innerHeight) {
    const work=document.querySelector(".work").getBoundingClientRect();
    window.scrollBy({top:work.top-8,behavior:"instant"});
  }
}
function locate(target){
  focus=target;mode="delta";if(target.hit)$("layer").value="0";
  render();revealBoard();
}
$("layer").onchange=()=>render();
$("lookup").onsubmit=event=>{
  event.preventDefault();
  const raw=$("part").value.trim().toUpperCase();
  const b=reviews[key].drawings[choice];
  const ref=b.parts.find(p=>p.ref.toUpperCase()===raw)?.ref;
  const net=Object.keys(b.nets).find(n=>n.toUpperCase()===raw);
  if(ref||net) locate(ref?{ref}:{net});
  else $("lookup-note").textContent="本案例里找不到此位号或网络。";
};
function render(){
  const active=document.activeElement;
  const restore=active.matches("button:focus-visible")&&active.closest("#comparison,#cases-nav,#modes,#focus-list");
  const c=reviews[key],current=c.candidates[choice],drawings=c.drawings;
  const drawing=drawings[choice];
  $("part").value=focus?.ref||focus?.net||"";
  $("lookup-note").textContent="";
  $("targets").replaceChildren(...drawing.parts.map(p=>new Option("器件",p.ref)),...Object.keys(drawing.nets).map(n=>new Option("网络",n)));
  $("cases-nav").replaceChildren(...keys.map(k=>button(k+"　"+({A:"灯环",B:"限高",B2:"变体",C:"冲突"}[k]),()=>select(k),key===k)));
  $("case-name").textContent=c.title||key+"　"+titles[key];
  if(c.title) $("cases-nav").append(key==="reimport"?link("返回二次改版","#reimport"):link("返回压力表","#scene-"+key));
  const cols=Object.keys(c.candidates);
  const rows=[["指标",...cols.map(k=>button(labels[k],()=>{choice=k;focus=null;render();revealBoard();},choice===k))]];
  for(const [title,get] of [["移动器件",r=>r.moved.length],["布线变化网络",r=>r.changed_nets.length],["其中其他网络",r=>r.other_nets.length],["保留布线",r=>r.preserved_nets.length],["总位移 / mm",r=>fmt(r.displacement_mm)],["走线总长 / mm",r=>fmt(r.track_length_mm)],["过孔",r=>r.via_count],["未布通连接",r=>r.checks.unrouted_pairs]]) rows.push([title,...cols.map(k=>get(c.candidates[k]))]);
  $("comparison").replaceChildren(grid(rows,cols.indexOf(choice)+1));
  $("case-links").replaceChildren(link(labels[choice]+"工程与记录","#project-files"));
  if(keys.includes(key)) $("case-links").append(link(key+" 操作与截图","#case-"+key));
  else if(key==="reimport") $("case-links").append(link("二次改版与截图","#reimport"));
  else $("case-links").append(link("场景输入与实测","#scene-"+key));
  const length=c.candidates.full?.track_length_mm-c.candidates.local?.track_length_mm;
  $("tradeoff").textContent=Number.isFinite(length)?"局部优先保留器件与无关布线，总线长比整体方案"+(length<0?"多":"少")+fmt(Math.abs(length))+" mm。可切换表头选择方案。":"相对初始模板的改动。核查对象为实际写入并回读的副本。";
  if(c.candidates.radial) $("tradeoff").textContent="面板方案优先只移动窗口对应的灯。随环方案同时移动环内未锁定器件，保留器件间相对位置。两者都按输入窗口单独复验。";
  $("scope").textContent="其他网络指未连接任何移动件却发生改变的网络。整体重排中，每个改变的网络都可能直接连到移动件。";
  if(c.evidence.comparison) {
    const alt=c.evidence.comparison;
    $("tradeoff").textContent="同位置重布保持局部方案的位姿，线长"+(alt.length_delta_mm<0?"缩短 ":"增加 ")+fmt(Math.abs(alt.length_delta_mm),3)+" mm，过孔"+(alt.via_delta<0?"减少 ":"增加 ")+Math.abs(alt.via_delta)+" 个。额外改变的无关网络为 "+(alt.extra_other.join("、")||"无")+"。";
  }
  if(c.title) {
    const hits=current.impact.other_pad_conflicts.map(net=>{
      const hit=current.impact.changed[net].pad_conflict;
      return hit.pad+(hit.mount_radius_mm?" 安装禁区":" 焊盘")+"与原 "+net+" 净距不足";
    });
    $("tradeoff").textContent="输入　"+c.input+"　"+(hits.length?hits.join("，")+"。点击网络查看位置和净距。":"");
  }
  if(c.plated) $("tradeoff").textContent+=" 合成压力样例，在 "+c.plated.pad+" 加入 Ø"+fmt(c.plated.drill_mm)+" mm 的通孔。只验证布线与钻孔，封装不供实物选型。";
  if(c.gridFolder) {
    const prior=c.candidates.grid, current=c.candidates.local;
    $("tradeoff").textContent="同一原板和横梁。网格对照关闭窄槽搜索，其他检查保持相同。开启后 C3 总位移从 "+fmt(prior.displacement_mm,3)+" 降至 "+fmt(current.displacement_mm,3)+" mm。"+
      (prior.other_nets.length?"原先还会改变 "+prior.other_nets.join("、")+"。":"两者都未改变其他网络。")+"点 C3 可量取它与加强肋的间隔。";
  }
  if(current.trace.adjusted_for_mounts?.length) $("tradeoff").textContent+=" 为满足焊盘至安装禁区的净距，补调 "+current.trace.adjusted_for_mounts.join("、")+"。";
  if(c.post) {
    const [x,y,r]=c.post.mount;
    $("tradeoff").textContent+=" M9 中心 ("+x+", "+y+") mm，禁区半径 "+r+" mm，要求铜线净距 ≥ "+fmt(c.post.required_mm)+" mm。";
    for(const net of c.post.affected) {
      const entry=c.post.after[choice][net];
      if(entry) $("tradeoff").textContent+=" "+net+" 净距 "+fmt(c.post.before[net].gap_mm,6)+" → "+fmt(entry.gap_mm,6)+" mm。";
    }
  }
  const otherRoute=c.candidates.keep||c.candidates.rejoin;
  for(const h of current.trace.retired_vias||[]) $("tradeoff").textContent+=" "+h.pad+" 通孔焊盘承接 "+h.net+" 的双层连接。只移除冲突过孔，保留该网原线段。";
  if(otherRoute) $("tradeoff").textContent+=" "+BoardFitDrawing.routeChoice(otherRoute,labels);
  for(const note of BoardFitDrawing.measuredSizes(current.checks,drawings[choice])) $("tradeoff").textContent+=" "+note+"。";
  if(current.checks.protected_nets?.length) {
    $("tradeoff").textContent+=" 指定保护并回读不变　"+current.checks.protected_nets.join("、")+"。";
    if(current.trace.held_endpoints?.length) $("tradeoff").textContent+=" 端点保留原位　"+current.trace.held_endpoints.join("、")+"。";
    if(Object.keys(current.trace.relocated_endpoints||{}).length) $("tradeoff").textContent+=" 沿用局部方案复验过的端点位置　"+Object.keys(current.trace.relocated_endpoints).join("、")+"。";
    if(current.trace.held_neighbours?.length) $("tradeoff").textContent+=" 为避开原线而留在原位　"+current.trace.held_neighbours.join("、")+"。";
    if(current.trace.held_terminals?.length) $("tradeoff").textContent+=" 试布受阻后沿用原端点　"+current.trace.held_terminals.join("、")+"。";
  }
  if(focus?.hit?.historyWidth!==undefined) {
    const hit=focus.hit;
    $("tradeoff").replaceChildren(
      node("strong","历史候选 "+fmt(hit.historyWidth)+" → 本轮 "+fmt(hit.geometry.width)+" mm。"),
      " 黄圈定位本轮线段。下方差异按本轮原板与候选计算。",link("回到线宽对照","#historic-widths"));
  }
  $("focus-list").replaceChildren();
  if(c.post) $("focus-list").append(node("strong","安装禁区"),add(node("div",undefined,"tags"),[button("M9",()=>locate({ref:"M9"}),focus?.ref==="M9")]));
  for(const [title,type,list] of [["移动位号","ref",current.moved],["直接相连的变化网络","net",current.direct_nets],["其他受影响网络","net",current.other_nets],["保留布线","net",current.preserved_nets]]) {
    const chunk=node("div",undefined,"tags");
    for(const name of list) chunk.append(button(name,()=>locate({[type]:name}),focus?.[type]===name));
    $("focus-list").append(node("strong",title+" · "+list.length),chunk);
  }
  $("modes").replaceChildren(...[["baseline","原板"],["after","候选"],["delta","差异"]].map(([id,title])=>button(title,()=>{mode=id;render();},mode===id)));
  BoardFitDrawing.draw($("drawing"),{board:drawings[mode==="baseline"?"baseline":choice],zones:c.zones,mounts:current.checks.mounting_keepouts_mm,mode,before:drawings.baseline,diff:current.diff,focus,zoom:!!focus,layer:Number($("layer").value)});
  const meter=mode!=="baseline"&&focus?.hit?.heightZone;
  $("layer").hidden=!!meter;
  document.querySelector(".legend span").textContent=BoardFitDrawing.legend(mode,focus,meter,drawings[mode==="baseline"?"baseline":choice],current.diff);
  const detail=$("location");
  detail.replaceChildren();
  detail.scrollTop=0;
  if(focus?.ref) {
    const describe=b=>{const p=b.parts.find(r=>r.ref===focus.ref);return "("+fmt(p.x)+", "+fmt(p.y)+") mm · "+fmt(p.rotation)+"° · "+(p.layer==="top"?"顶面":"底面");};
    detail.append(node("strong",focus.ref+"　"+describe(drawings.baseline)+" → "+describe(drawings[choice])));
    const radius=current.checks.mounting_keepouts_mm[focus.ref];
    detail.append(BoardFitDrawing.margins(current.checks,focus.ref,locate,focus.hit));
    if(radius) detail.append(node("p","原壳安装禁区半径 "+fmt(radius)+" mm，非金属化钻孔直径 "+fmt(current.checks.mounting_drills_mm[focus.ref])+" mm。","small"));
    const related=Object.keys(drawings[choice].nets).filter(n=>drawings[choice].nets[n].includes(focus.ref));
    detail.append(add(node("div",undefined,"tags"),[node("span",c.locks.includes(focus.ref)?"按计划固定":"可调整","small"),...related.map(net=>button(net,()=>locate({net})))]));
  } else if(focus?.net) {
    const change=current.diff.routing.changes[focus.net];
    const summary=r=>r.tracks.length+" 段线、"+r.vias.length+" 个过孔";
    detail.append(node("strong",focus.net+"　"+(change?"移除 "+summary(change.removed)+"，新增 "+summary(change.added):"几何保留")));
    const retained=current.impact.record_retention?.[focus.net];
    if(retained) detail.append(BoardFitDrawing.retained(retained));
    const role=change?(change.affected_refs.length?"直接相连的变化网络":"其他受影响网络"):"保留布线";
    detail.append(add(node("div",undefined,"tags"),[node("span",role,"small"),...drawings[choice].nets[focus.net].map(ref=>button(ref,()=>locate({ref})))]));
    if(change) {
      const info=current.impact.changed[focus.net];
      if(info) detail.append(BoardFitDrawing.impact(info,locate));
      detail.append(BoardFitDrawing.breakdown(change,focus.net,locate,focus.hit));
    }
    for(const item of current.impact.retained_contacts||[]) {
      if(item.net===focus.net) detail.append(BoardFitDrawing.contact(item,locate));
    }
  } else {
    detail.append(node("strong",labels[choice]+"方案　"+current.moved.length+" 件移动 · "+current.changed_nets.length+" 网变化"));
    detail.append(node("p","选择右侧位号、网络或板上器件进行定位。点击全图取消高亮。","small"));
    for(const [ref,rows] of Object.entries(current.checks.height_margins||{})) {
      if(rows[0].gap_mm<=0) detail.append(button(ref+" 零余量 · 复核装配公差",()=>locate({ref,hit:{heightZone:rows[0]}})));
    }
    for(const item of current.checks.contact_review||[]) detail.append(BoardFitDrawing.contact(item,locate));
    if(current.checks.size_review?.length) detail.append(node("p","线宽或过孔规格需复核，点击对应网络查看　"+current.checks.size_review.join("、"),"caution"));
    const s=current.checks.offline_schematic;
    if(s?.status==="passed") detail.append(node("p","由嵌入符号和原理图线段独立追踪 "+s.traced_pins+" 个引脚，其中 "+s.connected_pins+" 个已连接，"+s.nets+" 个网络端点与 PCB 一致。","small"));
  }
  $("project-files").replaceChildren();
  const runDir=c.paths.baseline.split("/").slice(0,-2).join("/")+"/";
  $("project-files").append(add(node("div",undefined,"links"),[node("strong","评审输入"),link("审核计划",runDir+"plan.json"),link("冻结约束",runDir+"constraints.json"),link("候选汇总",runDir+"comparison.json")]));
  if(c.dimensions?.length) $("project-files").firstChild.append(button("核对结构尺寸与来源",()=>{
    window.showBoardFitDimensions(c.dimensions,ref=>{
      locate({ref}); $("compare").scrollIntoView();
    });
  }));
  const handoff=data.editable?.cases[key]?.[choice];
  const receipt=native?.receipts[key+"/"+choice];
  if(receipt) {
    const label="原生 ERC/DRC"+(receipt.passed?" 通过":" 需复核")+(receipt.saved?" · 已保存重开":"");
    const links=add(node("div",undefined,"links native-receipt"),[
      node("strong",label,receipt.passed?"ok":"caution"),
      link("检查记录",receipt.file),link("原生对照",native.index+"#"+encodeURIComponent(key+"/"+choice))]);
    if(receipt.pcb) links.append(link("PCB 截图",receipt.pcb));
    if(receipt.sch) links.append(link("原理图截图",receipt.sch));
    $("project-files").append(links);
  }
  if(handoff) {
    const index=handoff.index, folder=index.slice(0,index.lastIndexOf("/")+1);
    const sample=node("div",undefined,"editable-sample");
    const path=node("p",index,"sample-index");
    sample.append(add(node("div",undefined,"links"),[
      node("strong",key+" · "+labels[choice]+"可编辑示例"),
      copyPath(index,path,"复制可编辑工程路径"),link("工程所在目录",folder),
      link("全部可编辑示例",data.editable.folder+"/")]),
      path,node("p","切换表头方案可更换编辑副本。请在本机编辑器打开此索引，保留整套文件。手工修改独立保存，下方评审档案请保持只读。","small"));
    $("project-files").prepend(sample);
  }
  if(c.post) {
    const dir=data.stressDir+"/"+key+"/";
    const row=add(node("div",undefined,"fileline"),[node("strong","重现安装干涉"),link("输入工程",dir+c.post.project),link("原壳清单",dir+c.post.shell),link("逐网测距",dir+"post.json")]);
    const field=node("p","导入这份输入工程与原壳清单，核对 M9 后输入「"+c.input+"」。","small");
    row.append(copyPath(dir+c.post.project,field,"复制输入工程路径"),copyPath(dir+c.post.shell,field,"复制原壳路径"));
    $("project-files").append(row,field);
  }
  for(const [k,path] of Object.entries(c.paths)) {
    const dir=path.slice(0,path.lastIndexOf("/")+1);
    const fileline=add(node("div",undefined,"fileline"),[node("strong",labels[k]),link("工程目录",path+"/"),link("原理图",dir+"sch_preview.svg"),link("PCB 预览",dir+"pcb_preview.svg"),link("开孔规格",dir+"enclosure_spec.json"),link("格式检查",dir+"format.json")]);
    if(k!=="baseline") fileline.append(link("逐网差异",dir+"diff.json"),link("装配报告",dir+"assembly.json"),link("核查结果",dir+"checks.json"));
    if(c.candidates[k]?.impactFile) fileline.append(link("改线原因",c.candidates[k].impactFile));
    if(k==="retrace") fileline.append(link("与局部方案逐网对照",dir+"routing-comparison.json"));
    const index=path+"/"+path.split("/").at(-1)+".eprj3";
    const relative=node("p",index,"small project-index");
    if(k===choice) {
      fileline.setAttribute("aria-current","true");
      fileline.firstChild.append(node("span"," · 当前"));
    }
    fileline.append(copyPath(index,relative));
    $("project-files").append(fileline,relative);
  }
  if(restore) {
    const replacement=Array.from(restore.querySelectorAll("button")).find(b=>b.textContent===active.textContent);
    replacement?.focus({preventScroll:true});
  }
  requestAnimationFrame(updateMore);
}
$("drawing").onclick=e=>{
  const p=e.target.closest("[data-part],[data-net]");
  if(p) locate(p.dataset.net?{net:p.dataset.net}:{ref:p.dataset.part});
};
$("fit").onclick=()=>{focus=null;render();};
function shortcut(title,id,kind,target){
  const b=button(title,()=>{
    select(id);choice=kind;locate(target);
  });
  b.removeAttribute("aria-pressed");
  $("quick").append(b);
}
shortcut("查看 C3 避让","B","local",{ref:"C3"});
shortcut("定位 RAMP 改线","B","local",{net:"RAMP"});
const sideEffect=reviews.B2.candidates.retrace?.other_nets[0];
if(sideEffect) shortcut("追踪额外改线 "+sideEffect,"B2","retrace",{net:sideEffect});
render();

for(const id of ["A","B","B2","C"]) {
  const c=data.cases[id],row=c.candidates[c.recommended],before=c.drawings.baseline;
  const steps={
    A:["选八灯环，拖动环心向右 1 mm、向下 0.5 mm。预览计划，确认生成。","八扇灯窗与中心偏差不超过 0.1 mm，无重叠、无未布通连接。"],
    B:["选保留原壳改版。70 × 48 mm 的原板含 "+before.parts.length+" 个器件、"+Object.keys(before.nets).length+" 个网络。C3 原位置 (42, 24) mm，高 5.5 mm。X 为 40–44，Y 为 22–26 mm，限高 2 mm。","固定 "+c.locks.join("、")+"，保持网表，局部方案减少移动件和改线网络。"],
    B2:["把同一矩形延伸到 Y 为 18–26 mm，其他条件与 B 相同。","原向下避让位置失效，自动选取其他可行位置。"],
    C:["选单灯与按键，将 S1 设为 (18.5, 45) mm。修正到 (31, 45) mm 后确认、接受、回滚。","指出 S1 和 D2，禁止冲突写入。回滚前后基准工程哈希相同。"]
  };
  const result=id==="A"?"八灯最大偏差 "+fmt(Math.max(...Object.values(c.evidence.windows)),6)+" mm，重叠 "+row.checks.overlaps.length+" 对。":
    id==="C"?"已拦截 “"+c.evidence.intercepted+"”。接受后回滚，原版哈希"+(c.hash===c.evidence.restored_hash?"一致":"不一致")+"。":
    "C3 自动移至 ("+c.evidence.center.x+", "+c.evidence.center.y+") mm。局部改变 "+row.changed_nets.join("、")+"，保留 "+row.preserved_nets.length+" 网，锁定漂移 "+row.checks.lock_drift.length+" 件。";
  const example=node("article",undefined,"example");
  example.id="case-"+id;
  const copy=add(node("div"),[node("h3",id+"　"+titles[id]),node("p",steps[id][0]),node("p","预期　"+steps[id][1],"small"),
      node("p","实测　"+result+"未布通连接 "+row.checks.unrouted_pairs+"。","ok"),
      node("p","Mock 确认到回读 "+c.seconds.toFixed(2)+" 秒。","small")]);
  copy.append(button("查看"+id+"的工程与差异",()=>{if(key!==id) select(id);location.hash="compare";$("compare").scrollIntoView();}));
  copy.append(add(node("div",undefined,"links"),[link("计划",c.folder+"/plan.json"),
    link("冻结约束",c.folder+"/constraints.json"),link("回读记录",c.folder+"/case.json")]));
  if(data.reimport&&["B","B2"].includes(id)) copy.lastChild.append(link("从 B 继续做 B2","#reimport"));
  if(c.events?.length>1){
    const actions={saved:"候选保存",accept:"接受",rollback:"回滚"};
    copy.append(add(node("details"),[node("summary","核对操作时间线与当前工程"),
      grid([["版本","操作","本机时间","哈希前 12 位"],...c.events.map(e=>
        [e.generation,actions[e.action],e.at.slice(11,23),e.current.slice(0,12)])])]));
  }
  const hash=node("details");
  hash.append(node("summary","查看工程与原壳 SHA-256"),node("p","原版　"+c.hash,"small"),node("p","候选　"+row.hash,"small"),node("p","原始开孔规格　"+c.shellHash,"small"));
  if(c.evidence.restored_hash) hash.append(node("p","回滚以后　"+c.evidence.restored_hash,"small"));
  if(c.evidence.windows){
    const table=[["灯位","原板中心 / mm","候选中心 / mm","窗口误差 / mm"]];
    for(const [ref,value] of Object.entries(c.evidence.windows)) {
      const center=b=>{const p=b.parts.find(r=>r.ref===ref);return [fmt(p.x),fmt(p.y)].join(", ");};
      table.push([ref,center(before),center(c.drawings[c.recommended]),fmt(value,6)]);
    }
    copy.append(add(node("details"),[node("summary","核对八个窗口"),grid(table)]));
  }
  copy.append(hash);
  if(id==="C"&&data.browser.handoff) {
    const h=data.browser.handoff;
    const section=node("details");
    section.id="editable-evidence";
    section.append(node("summary","查看独立编辑与回滚"),
      node("p","在另一次浏览器验证中，点「生成编辑副本」，复核 "+h.files+" 个文件后仅在副本索引末尾添加换行。刷新、回滚后，换行保留，原设计恢复。继续手工画图时请使用该按钮另存，避免改动评审记录。"),
      grid([["版本","工程 SHA-256 前 12 位"],["已接受",h.accepted.slice(0,12)],["编辑副本",h.edited.slice(0,12)],["回滚后",h.restored.slice(0,12)]]),
      link("生成编辑副本时的记录",h.receipt));
    copy.append(section);
  }
  example.append(copy,gallery(shots[id]));$("examples").append(example);
}
if(data.legacy) {
  const details=data.legacy, box=node("article",undefined,"example");
  box.id="legacy";
  const how=add(node("div"),[
    node("h3","导入旧工程与补录尺寸"),
    node("p","在工作台选「导入本地工程」，将下方前两项分别粘贴到工程路径与原壳 JSON。读取并预览计划，应提示 C3 缺少尺寸。"),
    node("p","把原壳路径改成第三项，重新读取。将下行文字填入设计要求，预览后确认生成并拒绝候选。"),
    node("blockquote",details.instruction)
  ]);
  for(const [key,label] of [["project","测试工程"],["incomplete","原壳清单"],["shell","补录清单"]]){
    const file=details[key], visible=node("p",file,"small");
    how.append(add(node("div",undefined,"fileline"),[node("strong",label),link("查看文件",file),copyPath(file,visible,"复制路径")]),visible);
  }
  const c3=details.part;
  how.append(node("p","补录 C3 的宽、深、高为 "+[c3.width_mm,c3.footprint_depth_mm,c3.height_mm].join(" × ")+" mm。来源为"+c3.source+"。","small"),
    node("p","实测读回 "+details.pads+" 个焊盘。局部仅改变 "+details.changed.join("、")+"。拒绝后源工程哈希一致。","ok"),
    add(node("div",undefined,"links"),[link("样例摘要",details.fixture),link("补录计划",details.plan)]));
  const proof=[["legacy-candidate","旧板回读与 C3 定位"],["legacy-missing","缺项拦截"],["legacy-source","补录来源"]];
  if(details.gauges) {
    const {profiles,rules,geometry}=details.gauges;
    const holes=a=>a.vias.map(v=>v.drill_mm+" / "+v.diameter_mm+" × "+v.count).join("、")||"无";
    const prev=profiles.local.sizes.before;
    how.append(node("h4","去掉模板扩展信息后复验 GND"),
      node("p","此夹具保留了原始封装、引脚和铜线。补录 "+details.count+" 件的外形、高度及面板角色。原板没有可核对的电源分类和制造规则，离线铜间距下限暂用 "+rules.minimum_mm.min_trace_spacing_mm+" mm，需核对板厂要求。","small"),
      grid([["版本","主线宽 / mm","孔径 / 外径 × 数量","核对"],["原板",prev.main_mm,holes(prev),link("夹具",details.project)],
        ...Object.entries(profiles).map(([k,r])=>[link(labels[k],r.project),r.sizes.after.main_mm,holes(r.sizes.after),link("逐网尺寸",r.file)])]),
      node("p","在浏览器点击原线、新线和过孔，放大中心与回读坐标一致。"+geometry.map(g=>"("+g.xy.map(x=>fmt(x)).join(", ")+")").join("、")+" mm。请复核新增过孔的载流与工艺。","small"));
    proof.unshift(["legacy-via","新增过孔定位"],["legacy-width","线宽与过孔回读"]);
  }
  box.append(how,gallery(proof));
  $("examples").append(box);
}
if(data.reimport) {
  const {view,folder,receipt}=data.reimport;
  const c=view.candidates[view.demonstrated];
  const panel=node("article",undefined,"example");
  panel.id="reimport";
  const row=(title,v,kind)=>{
    const y=k=>fmt(v.drawings[k].parts.find(p=>p.ref==="C3").y);
    const r=v.candidates[kind];
    return [title,y("baseline")+" → "+y(kind),fmt(r.track_length_mm),r.via_count];
  };
  const jump=button("查看二次改版的 C3",()=>{select("reimport");locate({ref:"C3"});});
  jump.id="show-reimport";
  const copy=add(node("div"),[
    node("h3",view.title),
    node("p","复制 B 的局部工程及同级开孔规格，给测试副本加上手工备注和装配附件后重新导入。原横梁保留，新增区域向下覆盖到 Y = 18 mm。这次还要求 LEDK 保持原线。"),
    node("blockquote",view.input),
    grid([["起点","C3 的 Y / mm","线长 / mm","过孔"],row("原板做 B2",reviews.B2,"local"),row("从 B 继续",view,view.demonstrated)]),
    node("p","两次横梁的有效范围一致。原板的 C3 靠近上沿，B 的 C3 已靠近下沿，所以就近避让的方向相反。","small"),
    node("p","二次改版移动 "+c.moved.join("、")+"，改变 "+c.changed_nets.join("、")+"，其余 "+c.preserved_nets.length+" 网保持原线。未布通连接 "+c.checks.unrouted_pairs+"。","ok"),
    node("p","接受后生成编辑副本，备注和附件保留。回滚恢复到导入时的手工版本，旧窗口再次另存被拦截。","small"),
    add(node("div",undefined,"links"),[jump,button("回看原板做 B2",()=>{select("B2");locate({ref:"C3"});})]),
    add(node("div",undefined,"links"),[link("确认计划",view.folder+"/plan.json"),link("副本交接记录",receipt),link("浏览器记录",folder+"/browser.json")])
  ]);
  panel.append(copy,gallery([["reimport-accepted","回读后定位 C3"],["reimport-copy","保留手工编辑"],["stale-copy","旧窗口拦截"]],folder,null));
  $("examples").append(panel);
}
for(const [id,title] of [["case-B","B 原壳限高"],["case-B2","B2 加宽横梁"],["case-A","A 八灯环"],["case-C","C 冲突回滚"],["legacy","旧板补录"],["reimport","二次改版"]]){
  if($(id)) $("case-jumps").append(link(title,"#"+id));
}
const test=data.checks.pytest;
const browser=data.browser.status==="passed";
const browserLabel={passed:"通过",failed:"失败",not_run:"待验证",partial:"部分验证"}[data.browser.status];
const status=ok=>ok===undefined?"待验证":ok?"通过":"失败";
const proof=[
  ["检查项","状态","核查范围与限制","证据"],
  ["pytest",test?test.passed+" 通过 / "+test.failed+" 失败 / "+test.skipped+" 跳过":"待最终回归","含历史功能与新增失效对照",test?link("逐项结果",test.file):"待验证"],
  ["Ruff",status(data.checks.lint?.passed),"静态检查与格式",data.checks.lint?link("查看记录",data.checks.lint.file):"待验证"],
  ["本机 Chrome",browserLabel,"拖动、拒绝、恢复、双标签页、服务重启、窄屏布局",data.browser.status==="not_run"?"待验证":link("操作记录",data.browserDir+"/browser.json")],
  ["PCB 回读", "已执行","两层直线、过孔、物理端点和锁定位姿",link("原始结果",data.runDir+"/summary.json")],
  ["官方格式",official?.status==="passed"?"通过":official?.status==="failed"?"失败":"待验证",official?(registered.length?"本轮 ":"")+official.count+" 份 .esch2 / .epcb2，"+official.verified+" 份 error = 0":"需要有效的 lceda-pro CLI",official?link("全部轮次清单",official.file):"见各工程格式记录"],
  native?["原生 ERC/DRC",native.passed+" / "+native.direct+" 通过",nativeState+"客户端 "+native.client+" 直接检查 "+native.direct+" 份工程，共 "+native.visits+" 次。",link("实测和反例",native.index)]:
    ["原生 ERC/DRC","未运行","本机没有可用的原生检查证据","需原生复核"],
  ["装配与实物","部分验证","仅检查包围盒、开孔、限高与安装孔。缺插头、STEP 和实物高度。",link("装配报告",B.paths.local+"/../assembly.json")]
];
if(data.streamReview) {
  const s=data.streamReview;
  proof.splice(4,0,["本地流编解码","字节一致",s.schematics+" 张原理图、"+s.boards+" 份 PCB 原样回读。另对 "+s.projects+" 个主案例工程核对前置库与 A4 标题栏。",link("往返记录",s.file)]);
}
if(data.stability) {
  const s=data.stability;
  proof.push(["求解稳定性","结果一致","与 "+s.previous+" 同输入比较。"+s.solved+" 组可行、"+s.blocked+" 组拦截，"+s.pairs+" 对原板及候选的位姿、网表与铜线相同。",link("两轮逐板对照",s.file)]);
}
if(data.relocation) {
  proof.push(["独立目录迁移","通过","中文、空格、#、% 路径。离线打开 6 种文件或目录。等长改线和截图缺失均被拦截。",add(node("div",undefined,"links"),[link("迁移记录",data.relocation.file),link("现场截图",data.relocation.image)])]);
}
$("checks").append(grid(proof));
if(data.toolchain) $("checks").append(add(node("p",undefined,"small"),[link("本机工具探测",data.toolchain),"　官方格式要求逐文件返回 error = 0。本地流回读只能核对文件结构与保存前后的字节。"]));
if(registered.length) {
  const details=node("details"),search=node("input"),select=node("select"),log=node("div",undefined,"formats-log"),count=node("span","","small");
  const names={passed:"通过",failed:"失败",not_run:"待验证"};
  const n=code=>registered.filter(r=>r.status===code).length;
  search.type="search";search.placeholder="输入案例目录、文件名或摘要";search.setAttribute("aria-label","筛选本轮工程文件");
  select.setAttribute("aria-label","官方格式状态");
  select.add(new Option("全部状态",""));
  for(const [code,text] of Object.entries(names)) select.add(new Option(text+" "+n(code),code));
  const update=()=>{
    const rows=registered.filter(r=>(!select.value||r.status===select.value)&&(r.file+" "+r.sha256).toLowerCase().includes(search.value.trim().toLowerCase()));
    count.textContent=rows.length+" / "+registered.length;
    log.replaceChildren(grid([["文件路径","官方格式","error","SHA-256 前 12 位"],...rows.map(r=>[
      link(r.file.slice(data.prefix.length),r.file),names[r.status],r.error??"未返回",r.sha256.slice(0,12)])]));
    log.scrollTop=0;
  };
  select.onchange=update;search.oninput=update;
  details.id="round-formats";
  details.append(node("summary","查询本轮 "+registered.length+" 份工程流的官方格式状态"),
    node("p","本轮目录 "+(data.prefix||"./")+"。全目录登记了 "+data.checks.official.count+" 份文件，其中 "+(data.checks.official.count-registered.length)+" 份不计入本轮。"+
      (data.checks.official.development?"包含单独标识的 "+data.checks.official.development+" 份开发试验文件。":"")+
      (data.checks.official.failed?"全部目录共有 "+data.checks.official.failed+" 份未通过，请查阅全部轮次清单。":"")+"未运行的检查没有错误数。","small"),
    add(node("div",undefined,"formats-search"),[search,select,count]),log);
  details.addEventListener("toggle",()=>{if(details.open) update();});
  $("checks").append(details);
}
if(test?.rows) {
  const details=node("details"),search=node("input"),select=node("select"),log=node("div",undefined,"test-log"),count=node("span","","small");
  const labels={passed:"通过",failed:"失败",skipped:"跳过"};
  search.type="search";search.placeholder="筛选用例或原因";search.setAttribute("aria-label","筛选测试用例");
  select.setAttribute("aria-label","测试状态");
  select.add(new Option("全部状态",""));
  for(const [code,text] of Object.entries(labels)) select.add(new Option(text,code));
  const update=()=>{
    const rows=test.rows.filter(r=>(!select.value||r.status===select.value) && (r.name+" "+(r.reason||"")).toLowerCase().includes(search.value.toLowerCase()));
    count.textContent=rows.length+" / "+test.rows.length;
    log.replaceChildren(grid([["用例和原因","状态","耗时 / s"],...rows.map(r=>[r.reason?add(node("div"),[node("span",r.name),node("p",r.reason,"small")]):r.name,labels[r.status],r.seconds])]));
    log.scrollTop=0;
  };
  select.onchange=update;search.oninput=update;
  details.append(node("summary","查询全部用例与实际耗时"),add(node("div",undefined,"search-tests"),[search,select,count,link("脱敏日志",test.log)]),log);
  details.addEventListener("toggle",()=>{if(details.open) update();});
  $("checks").append(details);
  if(test.failures?.length) for(const line of test.failures) $("checks").append(node("p",line,"warning"));
}
if(test?.skips?.length) {
  const d=node("details");d.append(node("summary","查看跳过项与原因"));
  for(const line of test.skips) d.append(node("p",line,"small"));
  $("checks").append(d);
}
$("checks").append(node("p","代码和测试文件摘要　"+data.hash,"small"));
if(data.checks.tag) {
  $("checks").append(link("本轮回归原始汇总","logs/"+data.checks.tag+"/checks.json"));
}
if(data.round) {
  const round=data.round, prefix=data.prefix, complete=round.phase==="passed";
  const names={examples:"模板案例 · Mock",stress:"约束压力",controls:"检错对照",recovery:"进程恢复",
    browser:"Chrome · Mock",model:"模板案例 · 本机模型","model-ui":"Chrome · 本机模型",language:"文字输入 · Mock",
    "model-language":"文字输入 · 本机模型",report:"独立验收页",offline:"离线操作与引用"};
  const files=add(node("div",undefined,"links"),[link("彩排阶段与文件摘要",prefix+"round.json")]);
  if(complete) files.append(link("独立入口离线检查",prefix+"logs/offline.json"));
  const d=node("details");
  d.append(node("summary","空目录彩排与分步日志"),
    node("p","开始于 "+round.started.replace("T"," ")+(complete?" ，完成于 "+round.finished.replace("T"," ")+"。":"。此页面生成时尚未执行独立入口离线检查，请查阅彩排阶段记录。"),"small"),
    grid([["步骤","执行","耗时 / s","证据文件数","脱敏记录"],...Object.entries(round.steps).map(([name,r])=>
      [names[name]||name,status(r.return_code===0),r.seconds,r.evidence?.files??"—",link("日志",prefix+"logs/"+name+".txt")])]),files);
  $("checks").append(d);
}
if(data.installation) {
  const info=data.installation;
  const paths=info.paths;
  const box=node("div");
  box.id="local-proof";
  box.append(node("h3","复核快照与启动记录"),
    node("p","在验收页所在文件夹双击「复核验收.cmd」，可检查本轮工程、截图、回归日志和源码与本页是否一致。另开工作台或执行复现命令产生的新结果单独保存，不会更新本页。"),
    grid([["独立检查","实际结果","记录"],
      ["本机启动","脚本和命令均进入 Mock 工作台，仅预览。第二个服务不能占用相同端口。",link("端口与预览",paths.launcher+"/startup.json")],
      ["隔离安装","版本 "+info.version+"，"+info.modules+" 份包内文件与当前源码一致，实测 "+info.assets+" 项静态资源。",link("安装记录",paths.install+"/wheel-check.json")],
      ["含中文和空格的路径","无旧工程或输出目录，"+info.clean+" 项通过。",link("独立目录日志",paths.clean+"/pytest.txt")],
      ["并发复现","回读 "+info.pairs+" 对工程，位姿、网表和铜线一致。两个进程同时生成新副本，保留已有 "+info.retained+" 份文件。",link("逐对核对",info.file)]]),
    add(node("div",undefined,"links"),[link("脚本预览",paths.launcher+"/double-click.png"),link("命令预览",paths.launcher+"/packaged-cli.png"),
      link("包内资源",paths.install+"/installed.json"),link("构建与安装日志",paths.install+"/wheel-check.log"),link("并发运行全部案例",paths.logs.all),link("同目录追加案例 C",paths.logs.C)]),
    node("p","安装验证时间 "+info.installed.replace("T"," ")+"，启动验证时间 "+info.launched.replace("T"," ")+"。这里检查的是同版程序的启动和独立运行，完整彩排与测试以本轮记录为准。","small"));
  $("checks").append(box);
}
if(data.controls) {
  const dir=data.controlsDir+"/";
  $("controls").append(node("p","所有破坏性对照均在临时副本中进行。原板试验前后哈希"+(data.controls.original_hash===data.controls.original_after?"一致":"不一致")+"。表中“通过”表示系统给出了预期判断。"));
  const proof=r=>{
    const links=add(node("div",undefined,"links"),[link("查看",dir+r.file)]);
    for(const [kind,project] of Object.entries(r.projects||{})) links.append(link(labels[kind]+"工程",dir+"standalone/"+project+"/"));
    return links;
  };
  $("controls").append(grid([["对照条件","预期","实际判定","检错结果","证据"],...data.controls.rows.map(r=>[r.title,r.expected,r.actual,status(r.ok),proof(r)])]));
  $("controls").append(link("对照汇总与基准摘要",dir+"controls.json"));
} else $("controls").append(node("p","对照实验待验证。"));
$("models").append(node("p","上方主表为 Mock 离线复现。未使用云端服务，尚无第二个独立模型的对照。"));
if(data.model.length) {
  $("models").append(node("p",(data.round?"本轮":"另次开发记录，不计入当前回归。")+"本机 GGUF 模型实测，首例记录于 "+data.model[0].created.replace("T"," "),"small"));
  $("models").append(grid([["案例","模型","模型用时","确认到回读","回读","变化网络","副本"],...data.model.map(m=>[m.case,m.model,m.seconds+" s",m.runSeconds+" s",status(m.outcome==="passed"),m.changes.join("、"),link("工程",m.project+"/")])]));
  $("models").append(add(node("div",undefined,"links"),[link("模型耗时与权重摘要",data.modelDir+"/model.json"),link("模型案例记录",data.modelDir+"/summary.json")]));
} else $("models").append(node("p","本机模型案例待验证。"));
if(data.modelUi?.passed) {
  const dir=data.modelUiDir+"/";
  $("models").append(node("p","本机 Chrome 另行选择离线模型，直接检查文字切换模板、计划预览、拒绝、接受及回滚。"));
  const rows=data.modelUi.rows.map(r=>[r.model,r.step==="local-template"?"八灯环切到单灯":"保留原壳避开横梁",r.moves.join("、"),r.seconds+" s",r.state==="rejected"?"已拒绝":"接受后回滚",link("审核计划",r.plan)]);
  $("models").append(grid([["模型","界面操作","移动位号","推理用时","最终状态","计划"],...rows]));
  $("models").append(add(node("div",undefined,"links"),[link("模板切换截图",dir+"screenshots/model-template.png"),link("C3 定位截图",dir+"screenshots/model-C3.png"),link("两次模型用时",dir+"model.json"),link("交互日志",dir+"browser.json")]));
} else $("models").append(node("p",data.modelUi?"本机模型界面联调未通过，请复核。":"本机模型界面联调待验证。","small"));
if(data.language?.mock?.length) {
  const mock=data.language.mock,local=data.language.local;
  const corrections=(local||[]).flatMap(row=>row.corrections);
  const box=node("div");box.id="language";
  box.append(node("h3","同一要求的不同说法"),
    node("p","共 "+mock.length+" 组输入。灯环中心与平移向量两种写法生成相同位姿和铜线。"+
      (local?"本机模型与 Mock 各组回读一致。本地规则纠正了 "+corrections.length+" 处原文分类，计划中保留复核提示。":"本机模型的补充输入待验证。")));
  const evidence=(folder,row)=>{
    const dir=data.prefix+folder+"/";
    if(!row) return "待验证";
    return add(node("div",undefined,"links"),[link("计划",dir+row.plan),link("副本",dir+row.project+"/")]);
  };
  const rows=mock.map((r,i)=>[r.input,r.goal,r.moved.join("、"),r.key==="sizes"?"只锁尺寸":r.preferred?.length?"优先 "+r.preferred.join("、"):"锁定 "+r.protected.length+" 网",r.changed.join("、")||"无",
    r.unrouted,r.fingerprint.slice(0,12),evidence("language",r),evidence("model-language",local?.[i])]);
  box.append(grid([["原文","预期（mm）","实际移动","保留范围","实际改线","未布通","位姿和铜线摘要","Mock","本机模型"],...rows]));
  for(const message of corrections) box.append(node("p",message,"small"));
  const links=add(node("div",undefined,"links"),[link("Mock 逐组结果",data.prefix+"language/language.json")]);
  if(local) links.append(link("实模分类与推理用时",data.prefix+"model-language/language.json"));
  box.append(links);$("models").append(box);
}
$("stress").append(node("p",browser?"双窗口验收中，第一个标签页接受后，第二个标签页的旧候选被 409 拦截。服务重启后已接受和待审核状态分开恢复。":"浏览器并发验收待验证。"));
if(data.recovery) {
  const proof=data.recovery;
  const words={process_race:"两个进程并发接受",before_commit:"提交前强制中断",after_commit:"已提交但丢失响应",replayed_requests:"重发两个旧请求"};
  $("stress").append(node("h3","跨进程恢复与幂等检查"),
    node("p","两个独立进程从同一原版接受不同候选。一个生效，另一个收到基准已更新提示。随后在回滚提交前、提交后分别强制退出，重新打开数据库和工程检查。"),
    grid([["恢复检查点","版本号","当前状态","C3 中心 / mm","另一候选","操作记录数","工程 SHA-256 前 12 位"],
      ...proof.checkpoints.map(r=>[words[r.step],r.generation,r.state==="accepted"?"已接受":"已回滚",r.C3_mm.join(", "),"待选择 · 已过期",r.count,r.current.slice(0,12)])]),
    link("进程结果、记录与哈希",data.recoveryDir+"/recovery.json"));
  if(proof.faults?.length){
    const labels={"missing-head":"丢失当前版本指针","changed-head":"版本指针错指原板","lost-journal":"缺少最新操作","old-db":"数据库被旧版替换",
      "missing-earlier":"先前操作记录丢失","changed-earlier":"先前操作记录改变","missing-pending":"待选择评审丢失","wrong-template":"模板基准错指其他评审","bad-review-structure":"评审内容缺少必需字段",
      "lag-deleted":"待同步期间丢失待审方案","lag-template":"待同步期间模板基准改变","lag-foreign":"待同步期间出现额外版本指针","lag-orphan":"出现无记录的评审",
      "lag-broken":"最新事件内容损坏","lag-gap":"最新操作序号跳跃","lag-repeat":"接受事件重复",
      "missing-db":"数据库丢失","unreadable-db":"版本库文件损坏","altered-review":"回滚目标被改动","bad-checkpoint":"检查点损坏","delayed-checkpoint":"事务已提交，检查点尚未写入"};
    const d=node("details");
    d.append(node("summary","查看 "+proof.faults.length+" 个版本库故障副本的恢复结果"),
      node("p","只在单独的数据库副本内制造故障。检查每个副本的拒绝原因与哈希，并核对最后一个副本能恢复的实际工程。","small"),
      grid([["模拟故障","处理","实际诊断"],...proof.faults.map(r=>[labels[r.name],r.blocked?"阻止旧请求":"恢复已提交版本",r.reason.split("。")[0]])]));
    $("stress").append(d);
  }
  if(proof.interleave){
    const test=proof.interleave;
    const names={saved:"保存候选",accept:"接受",rollback:"回滚"};
    const namesByFile=new Map();
    for(const r of test.records){
      if(!namesByFile.has(r.path)) namesByFile.set(r.path,{});
      namesByFile.get(r.path)[r.action]=r;
    }
    const details=node("details");
    details.id="during-commit";
    const confirmation=r=>{
      const stamp=r.before.checkpoint;
      return add(node("div"),[node("span","已拦截 · 版本 "+r.after.generation+" 不变","good"),
        node("p",(stamp?"检查点 "+stamp.slice(0,10):"尚无检查点")+" · 事件 "+r.after.events.length+" 条","small")]);
    };
    details.append(node("summary","展开 "+test.records.length+" 次跨进程文件改写的复验"),
      node("p","在 SQLite 事务写完操作记录、尚未提交时，第二个进程改动临时副本中的一个字节。逐次检查版本、事件、检查点和还原后的文件哈希。"),
      grid([["测试副本中的文件","原始 → 改动后 SHA-256 前 10 位",...Object.values(names)],
        ...Array.from(namesByFile,([file,events])=>[file,events.saved.original.slice(0,10)+" → "+events.saved.modified.slice(0,10),
          ...Object.keys(names).map(action=>confirmation(events[action]))])]),
      node("p","全部还原后完成保存、接受和回滚，最终版本号 "+test.final.generation+"，当前工程回到原板。"),
      link("逐次诊断、前后状态及完整哈希",data.recoveryDir+"/interleave/observed.json"));
    $("stress").append(details);
  }
}
if(data.stress) {
  const dir=data.stressDir+"/";
  const rows=data.stress.rows;
  const feasible=rows.filter(r=>r.ok&&r.candidate);
  const intercepted=rows.filter(r=>r.ok&&!r.candidate);
  const contacts=rows.filter(r=>r.ok&&r.contact);
  if(contacts.length){
    const detail=contacts.map(r=>{
      const v=r.contact, hit=v.contact;
      const files=add(node("div",undefined,"links"),[link("回读",dir+r.key+"/contact.json")]);
      if(v.input_changes.length) files.append(link("输入副本",dir+r.key+"/input-board/"));
      const jump=hit?button("查看 "+hit.pad+" 接点",()=>{
        select(r.key);locate({net:hit.net,hit});
      }):"已拦截";
      const issue=v.issues?.[0];
      return [r.title,fmt(v.line_y_mm)+" / "+fmt(v.width_mm),
        hit?"("+v.center_mm.join(", ")+")":"未生成",
        hit?"仅改 "+v.changed.join("、"):"原板净距 "+fmt(issue.actual_mm)+" mm，要求 "+fmt(issue.required_mm)+" mm",
        hit?fmt(hit.inside_length_mm,4)+" mm":"—",jump,files];
    });
    const table=grid([["输入变化","原水平段 Y / 线宽 (mm)","C3 中心 (mm)","逐网结果","焊盘内线长","原线定位","证据"],...detail]);
    table.id="fixed-contacts";
    $("stress").append(node("h3","锁住 GND 后如何避开横梁？"),
      node("p","常规避让遗漏了原斜线中段的接点。沿受保护线段搜索焊盘可接触的位置后，再检查另一焊盘的净距。下表将横梁边界、原折线和线宽分开改变。负净距表示不同网络的铜线或过孔相交。"),
      table,gallery([["guide-pad","沿原 GND 斜线定位 C3.2"],["preference","保留 RAMP 和改线长度的取舍"]]));
  }
  if(reviews["size-only"]) {
    const scene=reviews["size-only"];
    const rows=Object.entries(scene.candidates).map(([kind,v])=>{
      const [ground,signal]=BoardFitDrawing.measuredSizes(v.checks,scene.drawings[kind]);
      const jump=button(labels[kind],()=>{select("size-only");choice=kind;locate({net:"RAMP"});});
      return [jump,ground,signal,v.other_nets.length];
    });
    const table=grid([["定位 RAMP","地线","定时网络","其他变化网络"],...rows]);
    table.id="size-guard";
    $("stress").append(node("h3","路径可以调整，指定的尺寸保持不变"),node("p",scene.input),
      node("p","从原板逐段提取线宽和过孔尺寸，试布和工程回读时分别检查。没有使用过孔的网络单列，主线宽相同也会检查短线段。"),
      table,gallery([["gauge-local","局部方案 · 无 RAMP 过孔"],["gauge-locks","整体方案 · 逐孔核对 RAMP"]]));
  }
  const slotTrials=feasible.filter(r=>reviews[r.key]?.gridFolder);
  if(slotTrials.length){
    const measures=slotTrials.map(r=>{
      const d=reviews[r.key],a=d.candidates.grid,b=d.candidates.local;
      const row=b.checks.height_margins.C3[0];
      const jump=button("量距 "+row.gap_mm+" mm",()=>{
        select(r.key);locate({ref:"C3",hit:{heightZone:row}});
        location.hash="compare";$("compare").scrollIntoView();
      });
      return [link(r.title,"#scene-"+r.key),fmt(a.displacement_mm,3)+" → "+fmt(b.displacement_mm,3),
        (a.other_nets.join("、")||"无")+" → "+(b.other_nets.join("、")||"无"),
        fmt(a.track_length_mm)+" → "+fmt(b.track_length_mm),a.via_count+" → "+b.via_count,
        link("网格记录",d.gridFolder+"/comparison.json"),jump];
    });
    const comparison=grid([["同一输入","位移 / mm","其他网络","线长 / mm","过孔","对照","最近限高区"],...measures]);
    comparison.id="slot-results";
    $("stress").append(node("h3","加强肋之间的窄槽能否利用？"),
      node("p","4.3 mm 宽的 C3 放进 4.45 mm 的槽后，中心可选范围只有 0.15 mm。若 0.25 mm 网格跳过整段范围，求解器会补试相对两壁的中点。下表从网格对照切换到局部方案。平面间隔按回读的器件包围框计算，实物仍需复核公差。"),
      comparison,gallery([["slot-C3","四面加强肋中的 C3"],["slot-meter","定位最近边界和端点坐标"]]));
  }
  if(data.stressViews["post-track"]) {
    const proof=data.stressViews["post-track"].post;
    const focus=button("定位 M9 与 LEDK",()=>{
      select("post-track");
      const hit=reviews[key].candidates[choice].impact.changed.LEDK.pad_conflict;
      locate({net:"LEDK",hit});location.hash="compare";$("compare").scrollIntoView();
    });
    $("stress").append(node("h3","孔柱变大，原走线还放得下吗？"),
      node("p","独立安装孔 M9 周围的禁区扩大到半径 "+proof.mount[2]+" mm。局部方案不移动器件，只改 LEDK。按 PCB 原始记录独立测量，净距从 "+fmt(proof.before.LEDK.gap_mm)+" 变为 "+fmt(proof.after.local.LEDK.gap_mm)+" mm，要求至少 "+fmt(proof.required_mm)+" mm。保护 LEDK 时会在写入前停止。"),
      add(node("div",undefined,"links"),[focus,link("打开旧线与候选测距",dir+"post-track/post.json"),link("开孔清单",dir+"post-track/measurement.json")]),
      gallery([["post-locked","保护原线时拦截"],["post-radius","定位孔柱与原线最近点"],["dimensions-source","按位号核对输入与推算值"]]));
  }
  $("stress").append(node("p",rows.length+" 种约束组合，符合预期 "+rows.filter(r=>r.ok).length+" 项。生成候选 "+feasible.length+" 组，其中 "+feasible.filter(r=>r.other?.length).length+" 组改变了其他网络。按预期拦截 "+intercepted.length+" 组，其中 "+intercepted.filter(r=>r.failure_report).length+" 组在试布阶段拦截。耗时包含读入、生成、落盘与复查。","small"));
  if(data.stressViews["pth-ledk"]){
    const p=data.stressViews["pth-ledk"].plated;
    const jump=button("查看 "+p.pad+" 双孔叠放",()=>{
      select("pth-ledk");choice=p.kind;
      const info=reviews[key].candidates[choice].impact.changed[p.net];
      locate({net:p.net,hit:info.pad_conflict});
      location.hash="compare";$("compare").scrollIntoView();
    });
    $("stress").append(node("h3","通孔焊盘可以接替同网过孔吗？"),
      node("p","在合成测试封装上，"+p.pad+" 的新钻孔会与 "+p.net+" 原过孔重叠 "+fmt(-p.gap_mm)+" mm。留线方案只从这个网移除冲突过孔，保留剩余 "+p.records.intact+" 条线段和过孔的 ID、属性及顺序。实物封装与生产间距待复核。"),
      add(node("div",undefined,"links"),[jump,link("核对记录",dir+"pth-ledk/plated.json")]),
      gallery([["bore-locked","保护原过孔时拦截"],["bore-locator","原孔位置与通孔焊盘"]]));
  }
  const proof=r=>r.post?link("逐网测距",dir+r.key+"/post.json"):r.failure_report?link("拦截原因",dir+r.key+"/"+r.failure_report):r.plated?link("原孔与记录",dir+r.key+"/plated.json"):
    r.id&&r.candidate?link("对照",dir+r.key+"/review/"+r.id+"/comparison.json"):"计划拦截";
  const preview=r=>{
    if(!data.stressViews[r.key]) return "—";
    const b=button("看 PCB",()=>{
      select(r.key);
      if(reviews[r.key].plated) locate({net:reviews[r.key].plated.net});
      if(r.other?.length) locate({net:r.other[0]});
      location.hash="compare";$("compare").scrollIntoView();
    });
    b.dataset.scene=r.key;
    return b;
  };
  const table=grid([["场景与输入","预期","实测","耗时 / s","一致性","工程","证据"],...rows.map(r=>[link(r.title,dir+r.key+"/input.json"),r.expected,r.actual,r.seconds,status(r.ok),preview(r),proof(r)]) ]);
  table.id="matrix-table";
  const cells=rows.map((r,i)=>{
    const tr=table.rows[i+1], scene=data.stressViews[r.key];
    tr.id="scene-"+r.key;
    const terms=[r.key,r.title,r.expected,r.actual,scene?.input,...(r.moved||[]),...(r.changed||[])];
    tr.cells[0].append(node("div",r.key,"small"));
    return {tr,r,i,words:terms.join(" ").toLowerCase()};
  });
  const find=node("input"),group=node("select"),order=node("select"),count=node("span","","small");
  const search=node("div",undefined,"matrix-search"),heading=node("h3","按输入核对结果");
  heading.id="matrix";
  $("evidence-nav").prepend(link(rows.length+" 组压力输入","#matrix"));
  count.setAttribute("role","status");
  find.type="search";find.placeholder="位号、网络、约束或拦截原因";
  find.setAttribute("aria-label","筛选压力输入");
  group.setAttribute("aria-label","场景结果");
  order.setAttribute("aria-label","场景排序");
  const types=[
    ["","全部结果",()=>true],["solved","生成候选",r=>r.ok&&r.candidate],
    ["other","改动其他网络",r=>r.ok&&r.other?.length],
    ["blocked","按预期拦截",r=>r.ok&&!r.candidate],["error","未达预期",r=>!r.ok]
  ];
  for(const [id,title,accept] of types) group.add(new Option(title+" "+rows.filter(accept).length,id));
  order.add(new Option("按输入顺序","input"));order.add(new Option("耗时从长到短","time"));
  order.add(new Option("其他改线从多到少","nets"));
  function update(){
    const test=types.find(([id])=>id===group.value)[2];
    const words=find.value.trim().toLowerCase().split(/\s+/);
    const shown=[];
    const sorted=[...cells].sort((a,b)=>(order.value==="time"?b.r.seconds-a.r.seconds:
      order.value==="nets"?(b.r.other?.length??-1)-(a.r.other?.length??-1):0)||a.i-b.i);
    for(const {tr,r,words:text} of sorted){
      tr.hidden=!test(r)||!words.every(w=>text.includes(w));
      if(!tr.hidden) shown.push(r.seconds);
      table.append(tr);
    }
    shown.sort((a,b)=>a-b);
    const n=shown.length,k=Math.floor(n/2);
    const median=n%2?shown[k]:(shown[k]+shown[k-1])/2;
    count.textContent=n?n+" / "+rows.length+" 组　耗时中位 "+fmt(median,3)+" s，95 分位 "+fmt(shown[Math.ceil(.95*n)-1],3)+" s":"没有匹配项，请修改筛选条件";
  }
  const clear=()=>{find.value="";group.value="";order.value="input";update();};
  const reset=node("button","清空筛选");
  reset.onclick=()=>{clear();find.focus();};
  find.oninput=group.onchange=order.onchange=update;
  search.append(find,group,order,reset,count);
  $("stress").append(heading,search,table,add(node("div",undefined,"links"),[
    link("约束与实测明细",dir+"stress.json"),link("继续查看性能回归","#performance"),link("返回核查目录","#proof")
  ]));
  // A comparison, timing table, or browser history link can point at a
  // filtered row. Preserve the current filter whenever that row is visible.
  const showTarget=()=>{
    if(!location.hash.startsWith("#scene-")) return;
    const row=$(location.hash.slice(1));
    if(row?.hidden){clear();row.scrollIntoView({block:"center"});}
  };
  addEventListener("hashchange",showTarget);
  update();showTarget();
}
for(const [label,file] of data.references) $("references").append(link(label,file));
const perf=$("performance");
const historyRows=data.history;
const postTimings=(data.stress?.rows||[]).filter(r=>r.pair);
if(postTimings.length) {
  const sum=(mode,what)=>postTimings.reduce((n,r)=>n+r.pair[mode][what],0);
  const result=t=>t.unrouted.length?("未布通 "+[...new Set(t.unrouted.map(p=>p[0]))].join("、")):
    fmt(t.length_mm)+" / "+t.vias;
  const observed=postTimings.filter(r=>!r.pair.circle_first.unrouted.length);
  const rows=postTimings.map(r=>{
    const a=r.pair.box_first,b=r.pair.circle_first;
    return [link(r.title,"#scene-"+r.key),r.pair.moved.length,a.passes+" → "+b.passes,
      fmt(a.seconds)+" → "+fmt(b.seconds),result(a),result(b),
      link("每轮铜线",data.stressDir+"/"+r.key+"/routing-pair.json")];
  });
  const measured=grid([["固定的整体布局","移动数","轮次","布线 / s","常规优先 · mm / 孔","圆形优先 · mm / 孔","记录"],...rows]);
  measured.id="post-perf";
  perf.append(node("h3","同一布局上对照孔柱避让策略"),
    node("p",postTimings.length+" 组输入，试布从 "+sum("box_first","passes")+" 轮变为 "+sum("circle_first","passes")+" 轮，用时 "+
      fmt(sum("box_first","seconds"))+" → "+fmt(sum("circle_first","seconds"))+" s。圆形优先得到 "+observed.length+" 组可回读方案。"),
    node("p","每组固定整体重排后的器件位姿、原线宽与孔柱尺寸。常规策略先试矩形包围盒，受阻后再精算距离。新策略从圆形净距开始，比较不同布线顺序和网格。每种策略单次计时，覆盖布线及其内部校验，未计入工程读写。只保留复验合格的候选。","small"),measured);
}
if(historyRows.routing_perf?.length) {
  const jobs=historyRows.routing_perf;
  const total=k=>jobs.reduce((sum,r)=>sum+r[k],0);
  const previous=total("before"),current=total("after");
  const equal=jobs.filter(r=>r.same).length;
  const change=current-previous;
  const detail=node("details");
  detail.append(node("summary","逐组核对耗时和全部候选"),
    grid([["压力输入","历史 / s","本轮 / s","差值 / s","候选数","位姿、网表和布线","历史","本轮"],
    ...jobs.map(r=>[r.title,fmt(r.before),fmt(r.after),fmt(r.after-r.before),r.projects,r.same?"一致":r.widths?.length?"仅线宽变化":"有变化",
      link("原记录",r.source),link("回读",r.target)])]));
  perf.append(node("h3","相同输入下的完整改版耗时"),
    node("p",jobs.length+" 组实测，从 "+fmt(previous)+" s 到 "+fmt(current)+" s，总耗时"+(change<=0?"减少":"增加")+" "+
      fmt(Math.abs(change))+" s（"+fmt(100*Math.abs(change)/previous,1)+"%）。本轮生成 "+total("projects")+" 份候选，"+equal+" 组的全部候选与历史记录一致。"),
    node("p","从优化前彩排中耗时最长的 12 组成功输入取样，只比较原板和操作相同的项目。逐组单次计时，包含读入、规划、试布、写盘和复核，不含初始样板制作。系统负载、磁盘状态会影响读数。","small"),detail);
  const changed=jobs.filter(r=>r.widths?.length);
  if(changed.length){
    const rows=[["输入与方案","网络","线宽 / mm","层","起点 → 终点 / mm","本轮工程"]];
    for(const item of changed) for(const entry of item.widths) {
      const {net,kind,prior,track}=entry;
      const xy=point=>"("+point.map(n=>fmt(n,6)).join(", ")+")";
      const added=reviews[item.key]?.candidates[kind].diff.routing.changes[net]?.added.tracks||[];
      const index=added.findIndex(t=>t.layer===track.layer&&t.width===track.width&&
        ["start","end"].every(k=>t[k].every((v,i)=>v===track[k][i])));
      const jump=button("定位",()=>{
        select(item.key);choice=kind;
        locate({net,hit:{key:"after-"+index,side:"after",geometry:track,historyWidth:prior}});
      });
      rows.push([item.title+" · "+labels[kind],net,fmt(prior)+" → "+fmt(track.width),
        track.layer===1?"顶":"底",xy(track.start)+" → "+xy(track.end),index<0?link("核查",item.target):jump]);
    }
    const widths=node("details");
    widths.id="historic-widths";
    widths.append(node("summary","追踪 "+changed.length+" 组历史方案中的 "+(rows.length-1)+" 段线宽变化"),
      node("p","这里将优化前的同一候选与本轮结果配对。位姿、网表、走线层与端点、过孔均相同。总长和数量无法揭示这些变化。点「定位」查看本轮线段，图上的新增与移除仍以本轮原板为基准。","small"),
      grid(rows));
    perf.append(widths);
  }
}
if(historyRows.profiles.length===2) {
  perf.append(node("h3","性能剖析与失败回归"),
    node("p","把 U1 的中心指定为 (24, 29) mm。将焊盘净距检查提前到试布前，直接排除不符合间距的摆放。下表为开发阶段同一输入的 cProfile 记录，只计算局部搜索，不含写盘，不能当作本轮端到端耗时。","small"));
  perf.append(grid([["历史阶段","网格布线调用次数","分析器用时 / s","原始记录"],
    ...historyRows.profiles.map(p=>[p.label,p.calls,p.seconds,link("cProfile",p.file)])]));
}
if(historyRows.continuity) {
  const chains=historyRows.continuity;
  perf.append(node("h3","铜线连通性检查耗时"),
    node("p","开发阶段的单次测量。各组为端点相接的水平线段，每段 0.05 mm。仅计连通性检查，不含工程读写或重新布线。","small"),
    grid([["方法",...chains[0].series.map(p=>p.tracks+" 段 / ms"),"实测"],
      ...chains.map(s=>[s.label,...s.series.map(p=>fmt(p.seconds*1000)),link("记录",s.file)])]));
}
if(historyRows.moves.length) {
  perf.append(node("p","指定位置与邻件发生冲突时，先搜索受影响的邻件，再扩大可调整范围。以下为同一目标下的历史方案与本轮回读。","small"),
    grid([["输入","旧移动数","本轮移动数","旧位移 / mm","本轮位移 / mm","旧记录"],
      ...historyRows.moves.map(m=>[m.name,m.before,m.after,fmt(m.distance),fmt(m.updated),link("记录",m.file)])]));
}
if(historyRows.regressions.length) {
  const records=historyRows.regressions;
  perf.append(node("p",records.length+" 个原本未布通的位置本轮均已回读。先改变网格和布线顺序，仍受阻才尝试重布邻线。最后两列分别给出局部方案用时和实际布线证据。"),
    grid([["目标 / mm","历史失效","最终网格 / mm","试布轮数","额外试放","实际改变的其他网","局部 / s","本轮"],
      ...records.map(m=>[m.name,m.old,m.grid,m.retry,m.neighbour?.net||"无",m.other.join("、")||"无",m.seconds,
      link("记录",data.stressDir+"/"+m.key+"/review/"+m.id+"/local/report.json")])]),
    link("开发阶段 55 个位置的搜索记录","logs/dense-probe.jsonl"));
}
if(historyRows.protection?.length) {
  const pairs=historyRows.protection;
  const total=k=>pairs.reduce((sum,r)=>sum+r[k].length,0);
  const saved=pairs.filter(r=>r.current.length<r.prior.length);
  const signed=n=>(n>0?"+":"")+fmt(n);
  perf.append(node("h3","密集区的无关网络保护"),
    node("p",pairs.length+" 组输入逐一核对原板铜线、网表和改后器件位姿。其他网络改线从历史版本的 "+total("prior")+" 网次变为本轮 "+total("current")+" 网次。其中 "+saved.length+" 组减少了改线，"+saved.filter(r=>r.length>0).length+" 组为此增加了走线长度。"),
    node("p","同一网络在不同输入下分别计数。线长和过孔均为本轮减历史，正数表示增加。历史记录仅用于说明取舍。","small"),
    grid([["输入 / mm","原先改变的其他网","本轮改变的其他网","线长差 / mm","过孔差","历史","本轮"],
      ...pairs.map(r=>[r.title,r.prior.join("、")||"无",r.current.join("、")||"无",signed(r.length),signed(r.vias),
      link("记录",r.first),link("记录",r.second)])]));
}
if(browser){
  const pictures=[["B-stale","旧窗口被阻止"],["B-restart","服务重启"],["history","评审恢复"],["size-390","窄屏检查"]];
  const switched=data.browser.observations.find(r=>r.step==="switch-after-commit");
  if(switched) {
    pictures.push(["B-switched-choice","切换查看整体，仍选中局部"],["B-switched-stale","切图后过期版本只读"]);
    $("session").append(node("p","四个标签页查看同一原板。其中两页分别生成候选，另两页在接受前打开评审。局部方案获接受后，切换 PCB 图会同步当前工程路径、操作记录和可用按钮。旧窗口直接提交也被拦截。"),
      grid([["旁观窗口","版本","可用操作","当前工程哈希前 12 位"],
        ["已接受局部，查看整体",switched.selected.generation,"回滚",switched.accepted.slice(0,12)],
        ["另一计划，查看重布",switched.superseded.generation,"只读",switched.accepted.slice(0,12)],
        ["重启并回滚后再切图",switched.rolledBack.generation,"只读",switched.restored.slice(0,12)]]));
  }
  const held=data.browser.observations.find(r=>r.step==="held-checkpoint");
  if(held){
    pictures.push(["checkpoint-held","检查点写入延迟"]);
    $("session").append(node("p","在 Windows 中用独立进程占用测试检查点。数据库提交后，页面重读已接受版本，刷新后仍能核对状态。释放占用并回滚，操作序号从 "+held.first+" 到 "+held.last+"，只增加一次接受和一次回滚，原板哈希已恢复。"));
  }
  const lost=data.browser.observations.find(r=>r.step==="lost-responses");
  if(lost) {
    const labels={pending:"待选择",accepted:"已接受",rolled_back:"已回滚"};
    $("session").append(node("p","Chrome 在确认、接受、回滚时各丢弃一次服务器成功响应。页面重读已保存的评审，核对操作未重复。"),
      grid([["重读状态","版本","写请求次数","操作记录数","工程哈希前 12 位"],
        ...lost.observed.map(r=>[labels[r.status],r.generation,r.deliveries,r.events,r.hash.slice(0,12)])]));
    pictures.push(["lost-response","丢失响应后重读"],["checkpoint-blocked","检查点损坏被阻止"]);
  }
  const bundle=data.browser.observations.find(r=>r.step==="sibling-proof");
  if(bundle) {
    pictures.push(["blocked-full","其他方案损坏，停止切图"],["blocked-keep","接受前发现差异文件变化"],["bundle-restored","恢复原文件，重新读取"]);
    $("session").append(node("p","浏览器中分别改动整体、留线方案的 diff.json。切换局部与接受局部均被拦截，旧图和数字已撤下。原文件恢复后仍是待选状态。最后主动拒绝，工程哈希与原板一致。"),
      grid([["损坏的候选","触发检查","结果"],...bundle.blockedCases.map(r=>[r.kind,r.button==="accept"?"接受局部":"查看局部",r.error])]));
  }
  const series=data.browser.observations.find(r=>r.step==="long-history");
  if(series){
    const times=series.times;
    const stats=(label,column)=>{
      const values=times.map(row=>row[column]*1000).sort((a,b)=>a-b);
      const ms=n=>n.toFixed(1);
      const i=Math.floor(values.length/2);
      return [label,ms((values[i-1]+values[i])/2),ms(values[Math.ceil(values.length*0.95)-1]),ms(values.at(-1))];
    };
    pictures.push(["history-older","翻页找到最早的当前版"],["history-timeline","展开更早的操作"]);
    const panel=node("div");
    panel.id="long-history";
    panel.append(node("h3","翻页时另一窗口新增候选"),
      node("p","打开列表后保留 "+series.listed.length+" 条原记录的顺序，新生成的候选重新打开列表后显示为待审。最早一块板的 S1 横坐标回读为 "+series.oldest+" mm。另一块板连续改版 "+times.length+" 次，最后为 "+series.latest+" mm，逐条核对了 "+series.sequence.length+" 次操作。"),
      grid([["连续改版 · 毫秒","中位数","95 分位","最大值"],stats("生成及回读",0),stats("接受",1),stats("重新载入并核对哈希",2)]),
      link("查看每次位置、哈希与耗时（秒）",data.browserDir+"/sequence/bench.json"));
    $("session").append(panel);
  }
  if(data.browser.shots.includes("changed-input")) pictures.push(["changed-input","未读取新路径时旧面板只读"]);
  if(data.browser.shots.includes("protected-BAT")) pictures.push(["protected-BAT","保留 BAT 与焊盘干涉定位"]);
  if(data.browser.observations.some(r=>r.step==="stale-measurement-readonly")) pictures.splice(2,0,["stale-shell","原壳变更后只读查看"]);
  const box=node("div",undefined,"links");
  for(const [name,label] of pictures) {
    if(!data.browser.shots.includes(name)) continue;
    const src=data.browserDir+"/screenshots/"+name+".png";
    const a=link("",src),img=node("img");img.src=src;img.alt=label;img.loading="lazy";a.append(img,node("span",label));
    box.append(a);
  }
  $("session").append(box,link("全部操作、状态和哈希",data.browserDir+"/browser.json"));
} else $("session").append(node("p","浏览器操作证据缺失或测试失败，请查阅记录。"));

// Chrome can restore a layer selector on Back while re-running the script
// with the default board. Keep the whole view together in this history entry.
// No storage, clipboard, server, or review action is involved.
const version=document.querySelector('script[src$="/evidence.js"]').getAttribute("src");
const fields=()=>Array.from(document.querySelectorAll(".matrix-search :is(input,select),.search-tests :is(input,select),.formats-search :is(input,select)"));
const scrollBoxes=()=>Array.from(document.querySelectorAll("#location,.formats-log,.test-log,#stress,#checks"));
addEventListener("pagehide",()=>{
  const snapshot={
    version,key,choice,focus,mode,layer:$("layer").value,
    fields:fields().map(n=>n.value),
    opened:Array.from(document.querySelectorAll("details"),d=>d.open),
    offsets:scrollBoxes().map(n=>[n.scrollLeft,n.scrollTop])
  };
  history.replaceState({snapshot},"");
});
const returning=history.state?.snapshot;
if(returning?.version===version && Object.hasOwn(reviews,returning.key)
    && Object.hasOwn(reviews[returning.key].candidates,returning.choice)) {
  key=returning.key; choice=returning.choice; focus=returning.focus; mode=returning.mode;
  $("layer").value=returning.layer;
  render();
  document.querySelectorAll("details").forEach((d,i)=>{d.open=!!returning.opened[i];});
  fields().forEach((el,i)=>{el.value=returning.fields[i];});
  for(const input of document.querySelectorAll(".matrix-search input,.search-tests input,.formats-search input")) {
    if(!input.closest("details:not([open])")) input.oninput();
  }
  // Form restoration and lazy table rendering may happen just after pageshow.
  addEventListener("pageshow",()=>requestAnimationFrame(()=>{
    $("layer").value=returning.layer;
    $("part").value=focus?.ref||focus?.net||"";
    scrollBoxes().forEach((n,i)=>n.scrollTo(...returning.offsets[i]));
    updateMore();
  }),{once:true});
}

