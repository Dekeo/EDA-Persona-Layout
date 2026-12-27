import "/copper.js";
import "/dimensions.js";
import "/port_views.js";
import "/b3.js";
import "/approval_evidence.js";
import {renderContrast,inspectContrast} from "/contrast.js";

const $ = name => document.getElementById("bf-" + name);
const fmt = (v, n=2) => String(+Number(v).toFixed(n));
const svg = $("board");
const role = { led:"发光二极管", button:"按键", connector:"接口", mounting_hole:"安装孔" };
function roleName(part) {
  if(part.role==="led" && ["single","ring"].includes(draft?.template)) {
    return part.ref==="D2" ? "充电指示灯" : "呼吸主灯";
  }
  return role[part.role] || part.role;
}
function conflictText(conflict) {
  const message=conflict.message.replace(/^Height exceeds (.+)$/, "超出$1限高");
  return conflict.designators.join(" / ")+" "+message;
}
const edges = {left:"左侧",right:"右侧",top:"上侧",bottom:"下侧"};
const names = {panel:"面板",radial:"随环",local:"局部",full:"整体",retrace:"重布",keep:"留线",rejoin:"重接",balance:"微调"};
const states={pending:"待选择",accepted:"已接受",rejected:"已拒绝",rolled_back:"已回滚"};
const views = ["panel","baseline","after","delta"];
const sessionKey="boardfit.review.v1";
let draft, items={}, selection, zones=[], undo=[], plan, run, choice, detail, view="panel";
let beforePreview=null, pendingSource=null, pendingPlan=null, coordinatesTyped=false;
let drag, focus, zoom=false, invalid=[], busy=false, input, currentCase="A";
let portDesk;
let pair=null, pairView=false, preference="changes";
const create = (tag,text,cls) => {
  const node=document.createElement(tag);
  if(text!==undefined) node.textContent=text;
  if(cls) node.className=cls;
  return node;
};
const button = (text,fn,id,cls) => {
  const b=create("button",text,cls);
  if(id) b.id="bf-"+id;
  b.addEventListener("click",fn);
  return b;
};
const pressed = (el,yes) => el.setAttribute("aria-pressed",String(yes));
function error(text="") {
  $("error").hidden=!text;
  $("error").textContent=text;
}
async function api(action,body) {
  let response,data;
  try {
    response=await fetch("/api/boardfit/"+action,{
      method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),
    });
    data=await response.json();
  } catch {
    throw Object.assign(new Error("本机服务连接中断，请核对服务是否仍在运行。"),{connectionLost:true});
  }
  if(!response.ok) {
    if(data.code==="review_committed") {
      throw Object.assign(new Error(data.error),{committed:true});
    }
    if(data.code==="review_store"&&run&&!pendingSource) {
      withholdComparison(data.error);
    }
    if(response.status===409 && (["review","detail","contrast"].includes(action) ||
        (["editable-copy","native"].includes(action)&&data.code==="stale")) && run && body.id===run.id) {
      if(["detail","contrast"].includes(action)) withholdComparison(data.error);
      else {
        try {run=await api("resume",{id:run.id});}
        catch(e) {withholdComparison(e.message);throw e;}
        if(run.evidence_error||!detail) withholdComparison(run.evidence_error||data.error);
        else {
          if(run.events) {
            detail.events=run.events;
            detail.earlier_seq=run.earlier_seq;
          }
          run.stale=true;
          reviewPanel();
        }
      }
    }
    throw new Error(data.error||"本机请求失败");
  }
  return data;
}
async function task(text,fn) {
  if(busy) return;
  busy=true;
  error();
  $("busy").hidden=false;
  $("busy").textContent=text;
  const areas=document.querySelectorAll(".mast,.source,.tools,.plan,#bf-edit,#bf-inspect");
  areas.forEach(a=>a.inert=true);
  try {await fn();}
  catch(e) {error(e.message);}
  finally {
    areas.forEach(a=>a.inert=false);
    busy=false;
    $("busy").hidden=true;
  }
}
function snapshot() {
  undo.push(structuredClone({items,zones,selection}));
  if(undo.length>60) undo.shift();
}
function restore() {
  if(!undo.length||plan||run||busy||pendingSource) return;
  ({items,zones,selection}=undo.pop());
  focus=null;zoom=false;view="panel";
  zoneFields();
  refresh();
}
function conflict() {
  const rows=Object.values(items), errors=[];
  const {width,height,corner_radius_mm:r}=draft.board;
  if(r==null) errors.push("板框或槽线暂不支持改版，请核对原工程。");
  invalid=[];
  for(const a of rows) {
    const hole=a.role==="mounting_hole";
    const dx=Math.min(a.x,width-a.x)-(hole?0:a.w/2),dy=Math.min(a.y,height-a.y)-(hole?0:a.h/2);
    const gap=(dx<r&&dy<r?r-Math.hypot(r-dx,r-dy):Math.min(dx,dy))-(hole?a.w/2:0);
    if(gap < -1e-6) {
      errors.push(a.ref+" 越界，请移回板框。");
      invalid.push(a.ref);
    }
    for(const b of rows) if(a.ref<b.ref && Math.abs(a.x-b.x)<(a.w+b.w)/2-1e-7 && Math.abs(a.y-b.y)<(a.h+b.h)/2-1e-7) {
      errors.push(a.ref+" 与 "+b.ref+" 开孔重叠，请移动或撤销。");
      invalid.push(a.ref,b.ref);
    }
  }
  for(const z of zones) {
    const b=z.bbox;
    if(!(0<=b.min_x && b.min_x<b.max_x && b.max_x<=draft.board.width && 0<=b.min_y && b.min_y<b.max_y &&
      b.max_y<=draft.board.height && z.max_height_mm>=0)) errors.push(z.name+" 的范围或限高无效。");
  }
  error(errors.join(" "));
  if($("plan")) $("plan").disabled=errors.length>0;
  return errors.length>0;
}
function render() {
  if(!draft) return;
  const withheld=!!run?.evidence_error;
  $("withheld").hidden=!withheld;
  for(const key of ["panel","baseline","fit"]) $(key).disabled=withheld;
  for(const area of [$("find-form"),$("sources"),document.querySelector(".inventory")]) area.hidden=withheld;
  if(withheld) {
    $("dimensions").hidden=true;
    svg.replaceChildren();
    $("caption").textContent="评审证据待复核 · 暂停显示";
    $("cursor").textContent="";
    for(const key of ["layer","edit","inspect","delta","after","undo"]) $(key).hidden=true;
    return;
  }
  const drawing=pairView?pair:detail;
  const board=drawing?(view==="baseline"?drawing.before:drawing.after):draft.board;
  $("baseline").textContent=pairView?names[pair.left.kind]:"原板";
  $("after").textContent=pairView?names[pair.right.kind]:"候选";
  $("delta").textContent=pairView?"两案差异":"差异";
  const meter=zoom&&["delta","after"].includes(view)&&focus?.hit?.heightZone;
  $("layer").hidden=view==="panel"||!board.copper||!!meter;
  $("undo").hidden=!!run;
  window.BoardFitDrawing.draw(svg,{
    board,panel:items,zones,selection,mode:view,before:drawing?.before,diff:drawing?.diff,focus,zoom,invalid,
    mounts:run?.plan.mounting_keepouts_mm||plan?.mounting_keepouts_mm,
    layer:Number($("layer").value),
  });
  for(const key of views) {
    pressed($(key),view===key);
    if(key==="delta" || key==="after") $(key).hidden=!detail;
  }
  let legend=window.BoardFitDrawing.legend(view,focus,meter,board,drawing?.diff);
  if(pairView&&view!=="panel") {
    const a=names[pair.left.kind],b=names[pair.right.kind];
    legend=legend.replace("回读候选",b).replace("原板",a).replace("候选量距",b+"量距");
    if(view==="delta"&&!meter) legend=a+" → "+b+" · "+legend;
    if(zoom&&focus?.landing) legend=(view==="baseline"?a:b)+" · 焊盘轮廓与走线实宽 · 线边余量仅供几何比较";
  }
  $("caption").textContent=legend;
  const corner=board.corner_radius_mm;
  $("cursor").textContent=fmt(board.width)+" × "+fmt(board.height)+" mm"+(corner==null?" · 板边待核":corner?" · R"+fmt(corner):"");
  $("undo").disabled=!undo.length||!!plan||!!run;
  const showInfo=!run && (view==="baseline"||!!focus);
  $("edit").hidden=!!run||showInfo||!selection;
  $("inspect").hidden=!run&&!showInfo;
  if(showInfo) inspectOriginal();
  const p=items[selection];
  if(currentCase==="B3"&&!run) describePort(p);
  coordinatesTyped=false;
  if(!p) return;
  $("ref").textContent=p.ref+" · "+roleName(p);
  $("kind").textContent=(edges[p.edge]||"顶面")+"　"+fmt(p.w)+" × "+fmt(p.h)+" mm　"+fmt(p.rotation)+"°";
  if(p.keepout_radius_mm) $("kind").textContent="孔径 "+fmt(p.w)+" · 孔柱外径 "+fmt(p.boss_outer_diameter_mm)+" · 禁区 R"+fmt(p.keepout_radius_mm)+" mm";
  if(p.opening_width_mm) $("kind").textContent=edges[p.edge]+"开孔 "+fmt(p.opening_width_mm)+" × "+fmt(p.opening_height_mm)+" mm　底边高 "+fmt(p.z_bottom_mm)+" mm　"+fmt(p.rotation)+"°";
  const fixed=p.locked||!!plan||!!run;
  $("x").value=fmt(p.x,5);
  $("y").value=fmt(p.y,5);
  $("x").disabled=fixed||["left","right"].includes(p.edge);
  $("y").disabled=fixed||["top","bottom"].includes(p.edge);
  $("place").disabled=fixed;
  $("lock").disabled=draft.items[p.ref].fixed||!!plan;
  $("lock").textContent=p.locked?($("lock").disabled?"已锁定":"解锁"):"锁定";
  $("grouplabel").hidden=!p.group;
  $("group").disabled=fixed;
}
function refresh() {
  if(!plan&&!run) conflict();
  $("count").textContent=Object.keys(items).length+" 件";
  const list=$("items");
  const scroll=list.scrollTop;
  list.replaceChildren();
  for(const p of Object.values(items)) {
    const b=button("",()=> {
      if(run) locate({ref:p.ref});
      else if(currentCase==="B3") locateOriginal({ref:p.ref});
      else {selection=p.ref;focus=null;zoom=false;view="panel";refresh();}
    },null,"part "+p.role+(invalid.includes(p.ref)?" invalid":""));
    b.dataset.ref=p.ref;
    pressed(b,p.ref===selection);
    b.title=roleName(p)+(p.locked?" · 已锁定":"");
    b.append(create("b",p.ref),create("span",fmt(p.x)),create("span",fmt(p.y)));
    list.append(b);
  }
  list.scrollTop=scroll;
  render();
}
function move(source,ref,x,y,group) {
  const a=source[ref];
  const targets=Object.values(source).filter(p=>p.ref===ref || (group&&a.group&&p.group===a.group));
  const fixed=targets.find(p=>p.locked);
  if(fixed) {error(fixed.ref+" 已锁定，不能移动整组。"); return;}
  for(const p of targets) {
    const dest=items[p.ref];
    if(!["left","right"].includes(p.edge)) dest.x=p.x+(x-a.x);
    if(!["top","bottom"].includes(p.edge)) dest.y=p.y+(y-a.y);
  }
  view="panel";
  refresh();
}
function xy(event) {
  const point=new DOMPoint(event.clientX,event.clientY).matrixTransform(svg.getScreenCTM().inverse());
  return {x:point.x,y:draft.board.height-point.y};
}
function inspectOriginal() {
  const board=draft.board,box=$("inspect");
  box.replaceChildren();
  if(focus?.net) {
    const tracks=board.copper?.tracks.filter(t=>t.net===focus.net)||[];
    const vias=board.copper?.vias.filter(v=>v.net===focus.net)||[];
    box.append(create("strong",focus.net+" · 原板连接"),
      create("p",(board.nets[focus.net]||[]).join("、")),
      create("p",board.copper?tracks.length+" 段线 · "+vias.length+" 个过孔":"模板尚未保存，暂无磁盘铜线证据。"));
  } else if(focus?.ref) {
    const p=board.parts.find(p=>p.ref===focus.ref);
    if(!p) return;
    const nets=Object.entries(board.nets).filter(([,refs])=>refs.includes(p.ref)).map(([n])=>n);
    box.append(create("strong",p.ref+" · "+(p.value||roleName(p))+"　"+p.package),
      create("p","原位置 ("+fmt(p.x,4)+", "+fmt(p.y,4)+") mm，"+(p.layer==="top"?"顶面":"底面")+" "+fmt(p.rotation)+"°"),
      create("p","封装 "+fmt(p.w)+" × "+fmt(p.h)+" mm　高度 "+(p.height_source==="缺失，待补录"?p.height_source:fmt(p.z)+" mm · "+p.height_source)+(nets.length?"　"+nets.join("、"):"")));
    if(items[p.ref]) box.append(button("查看面板开孔",()=>{selection=p.ref;focus=null;zoom=false;view="panel";refresh();},null,"link"));
  } else box.append(create("strong","原板 · "+board.parts.length+" 个器件"),
    create("p","点选器件或铜线查看位置、尺寸和网络。通过左侧查找框定位。"));
}
function locateOriginal(target) {
  if(!draft || !target || (!target.ref&&!target.net)) return;
  focus=target;zoom=true;view="baseline";
  if(target.ref&&items[target.ref]) selection=target.ref;
  refresh();
}
function pick(target) {
  if(run) locate(target); else locateOriginal(target);
}
$("find-form").onsubmit=e=>{
  e.preventDefault();
  if(!draft||busy) return;
  const value=$("find").value.trim().toUpperCase();
  const board=detail?.after||draft.board;
  const ref=board.parts.find(p=>p.ref.toUpperCase()===value)?.ref;
  const net=Object.keys(board.nets).find(n=>n.toUpperCase()===value);
  if(!ref&&!net) return error("未找到位号或网络 "+value);
  error();
  pick(ref?{ref}:{net});
};
svg.addEventListener("pointerdown",e=>{
  if(busy||e.button!==0) return;
  const g=e.target.closest("[data-ref],[data-ring],[data-part],[data-net]");
  if(!g) return;
  if(g.dataset.net) return pick({net:g.dataset.net});
  if(g.dataset.part) return pick({ref:g.dataset.part});
  if(run) {locate({ref:g.dataset.part||g.dataset.ref});return;}
  if(view!=="panel"||plan) return;
  const ring=!!g.dataset.ring;
  const ref=ring?Object.values(items).find(p=>p.group).ref:g.dataset.ref;
  selection=ref;focus=null;zoom=false;
  if(ring) $("group").checked=true;
  const p=items[ref];
  if(!p.locked) {
    svg.setPointerCapture(e.pointerId);
    drag={from:xy(e),ref,original:structuredClone(items),group:$("group").checked,changed:false};
  }
  refresh();
});
svg.addEventListener("pointermove",e=>{
  if(!draft || busy) return;
  const pos=xy(e);
  if(drag) {
    const a=drag.original[drag.ref];
    const dx=Math.round((pos.x-drag.from.x)*10)/10;
    const dy=Math.round((pos.y-drag.from.y)*10)/10;
    if(!drag.changed && (dx||dy)) {snapshot();drag.changed=true;}
    if(drag.changed) move(drag.original,drag.ref,a.x+dx,a.y+dy,drag.group);
  }
  $("cursor").textContent="X "+fmt(pos.x)+"　Y "+fmt(pos.y)+" mm";
});
for(const name of ["pointerup","pointercancel","lostpointercapture"]) svg.addEventListener(name,()=>{drag=null;});
svg.addEventListener("keydown",e=>{
  const ref=e.target.closest("[data-ref]")?.dataset.ref;
  if(!ref||busy||plan||run) return;
  if(e.key==="Enter"||e.key===" ") {selection=ref;refresh();e.preventDefault();}
  const delta={ArrowUp:[0,1],ArrowDown:[0,-1],ArrowLeft:[-1,0],ArrowRight:[1,0]}[e.key];
  if(delta&&!items[ref].locked) {
    selection=ref; e.preventDefault(); snapshot();
    const p=items[ref],step=e.shiftKey?1:0.1;
    move(undo.at(-1).items,ref,p.x+delta[0]*step,p.y+delta[1]*step,$("group").checked);
  }
  Array.from(svg.querySelectorAll("[data-ref]")).find(g=>g.dataset.ref===ref)?.focus();
});
function placeTyped() {
  if(!draft||run||plan||pendingSource||!items[selection]) return false;
  const x=$("x").valueAsNumber,y=$("y").valueAsNumber;
  if(!Number.isFinite(x)||!Number.isFinite(y)) {
    error("请输入有效的 X、Y 坐标。");
    return false;
  }
  const item=items[selection];
  const fixed=Object.values(items).find(p=>p.locked&&(p.ref===item.ref||item.group&&$("group").checked&&p.group===item.group));
  if(fixed) {
    error(fixed.ref+" 已锁定，请先取消整组移动或检查锁定范围。");
    return false;
  }
  snapshot();
  move(undo.at(-1).items,selection,x,y,$("group").checked);
  return true;
}
$("place").addEventListener("click",placeTyped);
for(const key of ["x","y"]) {
  $(key).oninput=()=>{coordinatesTyped=true;};
  $(key).onkeydown=e=>{if(e.key==="Enter") $("place").click();};
}
$("lock").addEventListener("click",()=>{
  if(coordinatesTyped&&!placeTyped()) return;
  snapshot();items[selection].locked=!items[selection].locked;refresh();
});
$("undo").addEventListener("click",restore);
document.addEventListener("keydown",e=>{
  if(document.querySelector("dialog[open]")) return;
  if(e.ctrlKey&&e.key.toLowerCase()==="z"&&!e.target.closest("input,textarea")) {e.preventDefault();restore();}
});
for(const key of views) $(key).addEventListener("click",()=>{
  view=key;zoom=false;
  if(focus?.contactSide) {focus={net:focus.net};inspect();}
  if(!run&&key==="panel") {focus=null;selection=items[selection]?selection:Object.keys(items)[0];}
  render();
});
$("layer").onchange=render;
$("fit").addEventListener("click",()=>{focus=null;zoom=false;render();if(run) inspect();});

function zoneFields() {
  const list=$("zones");
  list.replaceChildren();
  zones.forEach((z,i)=>{
    const block=create("div",undefined,"zone");
    const head=create("div",undefined,"line");
    const fixed=i<draft.zones.length;
    head.append(create("strong",z.name),fixed?create("span","原壳锁定"):button("移除",()=>{
      snapshot();zones.splice(i,1);zoneFields();refresh();
    },null,"link"));
    block.append(head);
    function field(c,key) {
      const f=create("input");
      f.type="number"; f.step="0.001"; f.value=c[key]; f.disabled=fixed;
      f.setAttribute("aria-label",z.name+" "+key);
      f.onchange=()=>{
        snapshot();
        c[key]=f.valueAsNumber;
        refresh();
      };
      return f;
    }
    for (const axis of ["x","y"]) {
      const line=create("label",axis.toUpperCase());
      line.append(field(z.bbox,"min_"+axis),create("span","至"),field(z.bbox,"max_"+axis));
      block.append(line);
    }
    const line=create("label","Z");
    line.append(field(z,"max_height_mm"),create("span","mm 限高"));
    block.append(line);
    list.append(block);
  });
}
$("add").addEventListener("click",()=>{
  snapshot();
  const x=Math.floor(draft.board.width/2),y=Math.floor(draft.board.height/2);
  zones.push({name:"区域 "+(zones.length+1),bbox:{min_x:x-2,max_x:x+2,min_y:y-2,max_y:y+2},max_height_mm:2});
  zoneFields(); refresh();
});
function setActions(...children) { $("buttons").replaceChildren(...children); }
function viewDimensions() {
  if(!draft||pendingSource||busy) return;
  const frozen=run?.plan||plan;
  const rows=structuredClone(frozen?.dimensions||draft.dimensions||[]);
  if(!frozen) {
    for(const row of rows) {
      const p=items[row.ref],before=draft.items[row.ref];
      if(!p||!before||(p.x===before.x&&p.y===before.y)) continue;
      if(row.field==="center_mm") row.value=[p.x,p.y];
      else if(row.field==="center_along_edge_mm") row.value=["left","right"].includes(p.edge)?p.y:p.x;
      else continue;
      row.source="未确认的面板草稿";
    }
    for(const z of zones.slice(draft.zones.length)) {
      const b=z.bbox;
      rows.push({target:z.name,name:"左下 X、Y / 右上 X、Y / 限高",field:"height_zone",
        source:"未确认的限高要求",value:[b.min_x,b.min_y,b.max_x,b.max_y,z.max_height_mm]});
    }
  }
  window.showBoardFitDimensions(rows,ref=>{
    if(run) locate({ref});
    else {focus=null;selection=ref;view="panel";zoom=false;refresh();}
  });
}
$("dimensions").addEventListener("click",viewDimensions);
function describeDraft() {
  const exchange=currentCase==="B3";
  document.body.classList.toggle("b3-mode",exchange);
  $("connector").hidden=$("freeze").hidden=!exchange;
  pressed($("replace"),exchange);
  $("case").value=currentCase;
  $("b5").hidden=draft.mode!=="reuse";
  $("tip").textContent=tips[currentCase];
  $("w").value=fmt(draft.board.width,4);
  $("h").value=fmt(draft.board.height,4);
  $("info").textContent=draft.board.parts.length+" 个器件 · "+Object.keys(draft.board.nets).length+" 个网络";
  const missing=draft.dimensions?.filter(r=>r.review).length;
  $("dimensions").hidden=!draft.dimensions;
  $("dimensions").textContent="核对结构尺寸"+(missing?" · "+missing+" 项待复核":"");
  $("find").value="";
  $("suggestions").replaceChildren(...draft.board.parts.map(p=>new Option("器件",p.ref)),
    ...Object.keys(draft.board.nets).map(n=>new Option("网络",n)));
  $("origin").replaceChildren(create("p",draft.origin),...draft.notes.map(n=>create("p",n)),
    create("p","工程 "+draft.source_hash),create("p","原壳 "+draft.shell_hash));
  $("sources").open=!!draft.notes.length;
}
async function discardPreview() {
  if(!plan||run) return;
  if(plan.id) await api("discard",{id:plan.id});
  editMode();
}
function revokeOnExit(request) {
  // The server may already have issued a plan while the response is in flight.
  const url="/api/boardfit/discard", body=JSON.stringify(request);
  try {
    if(navigator.sendBeacon?.(url,new Blob([body],{type:"application/json"}))) return;
  } catch {}
  fetch(url,{method:"POST",keepalive:true,headers:{"Content-Type":"application/json"},body}).catch(()=>{});
}
window.addEventListener("pagehide",()=>{
  if(run||(!pendingPlan&&!plan?.id)) return;
  revokeOnExit(pendingPlan||{id:plan.id});
  pendingPlan=null;
});
window.addEventListener("pageshow",event=>{
  if(event.persisted&&plan&&!run) task("正在撤销旧预览",discardPreview);
});
function editMode() {
  // A preview can add text-only limits or change the entire template. Going
  // back must never quietly promote those suggestions to manual form inputs.
  if(beforePreview) {
    ({draft,items,zones,selection,undo,input,currentCase}=beforePreview);
    beforePreview=null;
    describeDraft();
    zoneFields();
  }
  plan=run=choice=detail=focus=null;
  pair=null;pairView=false;preference="changes";
  view="panel";zoom=false;
  sessionStorage.removeItem(sessionKey);
  $("input").hidden=false;
  $("output").hidden=true;
  if(currentCase==="B3") {
    view="baseline";
    if(selection) focus={ref:selection};
    setActions(button("核对换型图纸",openPort,"port","primary wide"));
  } else setActions(button("预览设计计划",makePlan,"plan","primary wide"));
  refresh();
}
function describePort(p) {
  const valid=p?.role==="connector"&&p.edge;
  const box=$("connector"),part=draft.board.parts.find(c=>c.ref===p?.ref);
  box.replaceChildren(create("span","B3　/　原壳不改","b3-eyebrow"));
  if(valid) {
    box.append(create("h2",p.ref+"　"+(part.value||"原型号待核实")),
      create("p",part.package+"　"+(part.layer==="top"?"顶面":"底面")+" "+fmt(part.rotation)+"°"),
      create("p",edges[p.edge]+"开孔 "+fmt(p.opening_width_mm)+" × "+fmt(p.opening_height_mm)+" mm"),
      create("p","板框、安装孔、按键、灯窗与其他器件锁定。","hint"));
  } else {
    box.append(create("h2","点选侧边接口"),create("p","请在原板或位号列表中选择需要换型的接口。"));
  }
  if($("port")) {
    $("port").disabled=!valid;
    $("port").textContent=valid?"核对 "+p.ref+" 和图纸":"请先选择接口";
  }
}
function openPort() {
  if(busy||pendingSource||!draft||!selection||run) return;
  const threshold=$("tol").valueAsNumber;
  if(!(threshold>0&&threshold<=1)) return error("请核对中心偏差上限，应在 0 到 1 mm 之间。");
  const options={text:$("wish").value,tolerance:threshold,
    locked:$("locked").value.toUpperCase().split(/[,，、\s]+/).filter(Boolean),
    protected_nets:$("protected").value.split(/[,，、\s]+/).filter(Boolean)};
  portDesk??=window.BoardFitPortDesk(api,revokeOnExit);
  task("正在载入换型资料",()=>portDesk.edit(draft,selection,options,next=>{
    plan=next;
    confirmPlan();
  }));
}
function preview() {
  const output=$("output");
  $("input").hidden=true;
  output.hidden=false;
  output.replaceChildren();
  const title=section("审核设计计划 · "+plan.model);
  if(plan.preview_only) title.append(create("p","本次仅分析。"+(plan.write_permission?.reason||
    "更新原话并重新核对后，才能申请生成副本。"),"caution"));
  const circuit=plan.template==="ring"?"555 八灯环":plan.template==="single"?"555 单灯与按键":"导入电路";
  title.append(create("p",plan.instruction),create("p",circuit+" · "+plan.board_size_mm.join(" × ")+" mm · "+plan.locks.length+" 个固定位姿","hint"));
  const evidence=window.BoardFitApprovalEvidence(plan.instruction,plan.write_permission,{held:!!plan.preview_only});
  if(evidence) title.append(evidence);
  if(plan.dimensions?.length) title.append(button("查看本次尺寸及来源",viewDimensions,"plan-dimensions","link"));
  const moves=Object.entries(plan.requested_moves_mm||{});
  if(moves.length) {
    const table=create("table",undefined,"compare");
    table.append(create("tr"));
    for(const label of ["位号","起点 / mm","目标 / mm"]) table.lastChild.append(create("th",label));
    for(const [ref,m] of moves) {
      const row=create("tr");
      const show=p=>p.map(v=>fmt(v,4)).join(", ");
      row.append(create("td",ref),create("td",show(m.from)),create("td",show(m.to)));
      table.append(row);
    }
    title.append(table);
  }
  if(plan.zones.length) {
    for(const z of plan.zones) {
      const b=z.bbox;
      title.append(create("p",z.name+"　X "+b.min_x+"–"+b.max_x+"，Y "+b.min_y+"–"+b.max_y+"，限高 "+z.max_height_mm+" mm"));
    }
  }
  if(plan.conflicts.length) {
    title.append(create("p","当前冲突　"+plan.conflicts.map(conflictText).join("，"),"caution"));
  }
  const scopeTitle=plan.preview_only?"模拟调整范围（仅试算）":"允许调整";
  for(const [key,label] of [["must_do","必须完成"],["must_not_change","禁止改动"],["allowed",scopeTitle],["pending","待复核"]]) {
    const box=section(label);
    const ul=create("ul");
    for(const text of plan[key]) ul.append(create("li",text));
    box.append(ul);
    if(key==="must_not_change") box.append(create("p","固定 "+plan.locks.join("、")));
    if(key==="allowed"&&plan.routing_rules) box.append(create("p",plan.routing_rules.sizing,"hint"));
  }
  output.scrollTop=0;
  const actions=[button("返回编辑",()=>task("正在撤销本次预览",discardPreview),"back")];
  if(!plan.preview_only && plan.id) actions.push(button("确认并生成",confirmPlan,"confirm","primary"));
  setActions(...actions);
}
function section(label) {
  const s=create("section",undefined,"group");
  s.append(create("h2",label));
  $("output").append(s);
  return s;
}
function makePlan() {
  if(pendingSource||!draft||(coordinatesTyped&&!placeTyped())) return;
  if(conflict()) return;
  task("正在提取并检查结构要求",async()=>{
    const edits={};
    for(const [ref,p] of Object.entries(items)) {
      if(!draft.items[ref].fixed) edits[ref]={x:p.x,y:p.y,locked:p.locked};
    }
    const request={draft:draft.id,request_id:crypto.randomUUID().replaceAll("-","")};
    pendingPlan=request;
    try {
      const next=await api("plan",{...request,text:$("wish").value,edits,zones:zones.slice(draft.zones.length),
        locked:$("locked").value.toUpperCase().split(/[,，、\s]+/).filter(Boolean),
        protected_nets:$("protected").value.split(/[,，、\s]+/).filter(Boolean),
        protect_others:$("preserve").checked,
        compare_routing:$("retrace").checked,
        balance_contacts:!$("balance-option").hidden&&$("balance").checked,
        tolerance:$("tol").valueAsNumber, model:$("model").value});
      if(pendingPlan!==request) {
        if(next.id) await api("discard",{id:next.id});
        return;
      }
      plan=next;
    } finally {
      if(pendingPlan===request) pendingPlan=null;
    }
    beforePreview={draft,items,zones,selection,undo,input,currentCase};
    if(plan.resized_draft) {
      draft=plan.resized_draft;
      input={...input,template:plan.template,size:plan.board_size_mm};
      currentCase=plan.template==="ring"?"A":"C";
      describeDraft();
      selection=currentCase==="A"?"D1":"S1";
      undo=[];
    }
    items=structuredClone(plan.items); zones=structuredClone(plan.zones);
    focus=null;zoom=false;view="panel"; zoneFields(); preview(); refresh();
  });
}
async function reconcile(id,committed=false) {
  // A server can commit before a connection drops. Query this review by
  // ID instead of resending the mutation or inferring its resulting state.
  const saved={id,input,caseId:currentCase};
  sessionStorage.setItem(sessionKey,JSON.stringify(saved));
  try {
    await loadCase(currentCase,input,saved);
    const reason=committed?"操作已提交，检查点写入延迟。":"未收到上一次操作的完整响应，";
    const note=create("p",reason+"已从本机版本库重读，当前状态为「"+states[run.status]+"」。","hint");
    note.id="bf-reconciled";
    note.setAttribute("role","status");
    $("output").prepend(note);
  } catch(e) {
    setActions(button("重读评审记录",()=>task("正在核对已保存的版本",()=>reconcile(id)),"recover","primary"));
    error("尚未确认操作结果，请先重读记录。"+e.message);
  }
}
function confirmPlan() {
  if(pendingSource||!plan?.id||plan.preview_only||run) return;
  task("正在生成独立工程、布线并回读",async()=>{
    try {run=await api("confirm",{id:plan.id,approval_digest:plan.approval_digest});}
    catch(e) {
      if(e.connectionLost||e.committed) return reconcile(plan.id,e.committed);
      editMode();
      if(e.message.includes("基准已更新")) {
        setActions(button("重载当前版本",()=>open(currentCase,input),"restart","primary"));
      }
      throw e;
    }
    beforePreview=null;
    sessionStorage.setItem(sessionKey,JSON.stringify({id:run.id,input,caseId:currentCase}));
    try {await showChoice(run.recommended);}
    catch(e) {
      if(e.connectionLost||e.committed) return reconcile(run.id,e.committed);
      throw e;
    }
  });
}
const tips={
  A:"可拖动环心、输入单灯坐标或填写“板框 80×50 mm，灯环右移 1 mm”。",
  B:"原壳的八个结构件已锁定。横梁下方只允许 2 mm 高的器件。",
  B2:"横梁向下加宽至 Y = 18 mm，比较电容的新避让方向。",
  B3:"按原壳开孔反算封装原点。可修改文字或额外锁定。BF 系列为合成演示型号。",
  C:"选中 S1，将 X 改为 18.5、Y 改为 45，与 D2 重合。修正为 (31, 45) 后继续。",
  import:"原板与开孔文件只读。提交前请核对所有推算尺寸。",
};
// A typed path or board size is not a new baseline until it has loaded.
// Keep the previous draft and its undo stack intact during a failed import.
function sourceReadOnly(locked) {
  $("dimensions").disabled=locked;
  document.querySelectorAll(".canvas,.inventory,#bf-find-form,#bf-input,#bf-output")
    .forEach(area=>area.inert=locked);
  document.querySelector(".bench").classList.toggle("awaiting-source",locked);
  drag=null;
}
function cancelSource() {
  if(!pendingSource||!draft) return;
  const {buttons,message}=pendingSource;
  pendingSource=null;
  sourceReadOnly(false);
  $("case").value=currentCase;
  $("import").hidden=currentCase!=="import";
  $("project").value=input.project||"";
  $("shell").value=input.shell||"";
  $("w").value=fmt(draft.board.width,4);
  $("h").value=fmt(draft.board.height,4);
  $("w").disabled=$("h").disabled=$("resize").hidden=draft.mode==="reuse";
  setActions(...buttons);
  error(message);
  if(!plan&&!run) conflict();
}
function stageSource(kind) {
  if(!draft) return;
  if(plan&&!run&&!busy) return task("正在撤销旧面板的预览",async()=>{
    await discardPreview();
    stageSource(kind);
  });
  if(!pendingSource) pendingSource={buttons:[...$("buttons").children],message:$("error").textContent};
  sourceReadOnly(true);
  const imported=kind==="import";
  $("w").disabled=$("h").disabled=$("resize").hidden=imported;
  setActions(button("返回当前面板",cancelSource,"cancel-source","wide"));
  error(imported?"工程或原壳尚未读取。请点「读取原板」，当前面板只供查看。":
    "板框尺寸尚未应用。点「更新」会按新尺寸重新载入模板，或返回当前面板保留草稿。");
}
for(const id of ["project","shell"]) $(id).oninput=()=>stageSource("import");
for(const id of ["w","h"]) $(id).oninput=()=>stageSource("size");
async function loadCase(c, params, saved, resumed) {
  if(plan&&!run&&(!saved||saved.id!==plan.id)) await discardPreview();
  const reuse=["B","B2","B3","import"].includes(c);
  const data=params||{mode:reuse?"reuse":"new",template:c==="A"?"ring":"single"};
  if(c==="import"&&!data.project) {
    $("import").hidden=false;
    $("case").value="import";
    stageSource("import");
    if(params) error("请填写本地工程路径并读取。");
    return;
  }
  const previous=saved?(resumed||await api("resume",{id:saved.id})):null;
  // Historical views belong to the frozen evidence, even if the source has
  // since moved or changed. Only reloading a panel opens a new editable draft.
  const frozen=previous?await api("detail",{id:previous.id,choice:previous.choice||previous.recommended}):null;
  const next=previous?{
    id:null,workspace:previous.key,board:frozen.before,items:previous.plan.items,
    zones:previous.plan.zones,mode:previous.plan.mode,generation:previous.generation,
    source_hash:previous.inputs.source_hash,shell_hash:previous.inputs.shell_hash,
    dimensions:previous.plan.dimensions,
    origin:"评审时冻结的原板与开孔",notes:previous.warning?[previous.warning]:[],
  }:await api(c==="B3"?"b3-open":"open",data);
  portDesk?.dispose();
  portDesk=null;
  pendingSource=null;
  sourceReadOnly(false);
  input={...data,workspace:next.workspace};
  if(c==="B3"&&!previous) input={mode:"reuse",project:next.project,shell:next.shell};
  beforePreview=null;
  currentCase=c;
  draft=next;
  items=structuredClone(draft.items);
  zones=structuredClone(draft.zones);
  undo=[];invalid=[];drag=null;
  if(!previous&&(c==="B"||c==="B2")&&!draft.generation) zones.push({name:"壳内横梁",bbox:{min_x:40,max_x:44,min_y:c==="B"?22:18,max_y:26},max_height_mm:2});
  selection=c==="C"?"S1":c==="A"?"D1":Object.keys(items)[0];
  if(c==="B3") selection=previous?.plan.replacement?.ref||Object.values(items).find(p=>p.role==="connector"&&p.edge)?.ref;
  describeDraft();
  $("import").hidden=c!=="import";
  $("project").value=data.project||"";
  $("shell").value=data.shell||"";
  pressed($("reuse"),reuse&&c!=="B3");
  pressed($("new"),!reuse);
  $("w").disabled=$("h").disabled=reuse;
  $("resize").hidden=reuse;
  $("layer").value="0";
  $("wish").value=c==="A"?"按面板开孔生成 555 八灯环呼吸灯，保持接口朝向。":c==="C"?"按面板调整按键和指示灯位置。":"保留原壳与网表，避开限高区，尽量少移动器件并保留原布线。";
  if(c==="B3") {
    $("wish").value=previous?.plan.instruction||draft.b3.instruction.replaceAll("J1",selection||"J1");
    $("tol").value="0.1";
  }
  $("locked").value="";
  $("protected").value="";
  $("preserve").checked=false;
  $("retrace").checked=c==="B2";
  $("balance-option").hidden=!reuse||c==="B3";
  $("balance").checked=false;
  $("group").checked=true;
  $("model").replaceChildren(new Option("Mock 离线","mock"));
  if(draft.model) $("model").append(new Option(draft.model,"local"));
  zoneFields();
  editMode();
  if(saved) {
    run=previous;
    plan=run.plan;
    items=structuredClone(plan.items);zones=structuredClone(plan.zones);
    $("wish").value=plan.instruction;
    $("tol").value=plan.tolerance_mm;
    zoneFields();
    sessionStorage.setItem(sessionKey,JSON.stringify(saved));
    await showChoice(run.choice||run.recommended,frozen);
  }
}
function open(c,params,saved) {
  return task("正在读取模板与面板",async()=>{
    try { await loadCase(c,params,saved); }
    catch(e) {
      if(draft) {
        if(c==="import"&&!saved) stageSource("import");
        $("case").value=pendingSource&&!$("import").hidden?"import":currentCase;
      }
      throw e;
    }
  });
}
$("case").onchange=()=>open($("case").value);
$("new").addEventListener("click",()=>open("A"));
$("reuse").addEventListener("click",()=>open("B"));
$("replace").addEventListener("click",()=>open("B3"));
$("load-b3").addEventListener("click",()=>{
  if(!$("project").value.trim()||!$("shell").value.trim()) return error("请填写本机工程和完整原壳 JSON 路径。");
  open("B3",{project:$("project").value.trim(),shell:$("shell").value.trim()});
});
$("load").addEventListener("click",()=>open("import",{project:$("project").value.trim(),shell:$("shell").value.trim()}));
$("resize").addEventListener("click",()=>{
  if(!input) return error("请先读取工程或载入模板。");
  open(currentCase,{template:input.template,size:[$("w").valueAsNumber,$("h").valueAsNumber]});
});

function loadHistory(before) {
  return task("正在读取本地评审记录",()=>appendHistory(before));
}
async function appendHistory(before) {
  const list=$("recent");
  let page;
  try {page=await api("history",{before});}
  catch(e) {
    if(!before) throw e;
    $("archive-status").textContent=e.message;
    return;
  }
  const {reviews,earlier}=page;
  if(before) $("older")?.remove();
  else list.replaceChildren();
  let first;
  for(const entry of reviews) {
    const b=button("",()=>{
      if(busy) return;
      $("archive").close();
      task("正在核对评审记录",async()=>{
        const saved=await api("resume",{id:entry.id});
        const ctx=saved.context;
        if(!ctx) throw new Error("此记录缺少原始输入信息，请从对应输出目录打开工程。");
        const key=saved.plan.replacement?"B3":ctx.project?"import":ctx.template==="ring"?"A":ctx.mode==="new"?"C":
          saved.plan.zones.some(z=>z.bbox.min_y===18)?"B2":"B";
        await loadCase(key,ctx,{id:entry.id,caseId:key,input:ctx},saved);
      });
    });
    b.dataset.review=entry.id;
    b.append(create("strong",states[entry.status]+(entry.stale?" · 基准已更新":entry.status==="accepted"?" · 当前版本":"")+
      (entry.choice?" · "+names[entry.choice]+"方案":"")),
      create("span",entry.instruction),
      create("time",entry.created.slice(0,19).replace("T"," ")+"　"+entry.id.slice(0,8)));
    list.append(b);
    first??=b;
  }
  const count=list.querySelectorAll("[data-review]").length;
  $("archive-status").textContent=count?(earlier?"已加载 ":"共 ")+count+" 条，按生成时间排列。打开记录不会接受改动。":
    "尚无评审记录。确认计划并生成候选后可从这里重开。";
  if(earlier) list.append(button("加载更早的评审",()=>loadHistory(earlier),"older","link"));
  if(before) first?.focus();
  else {
    $("archive").showModal();
    list.scrollTop=0;
  }
}
$("history").addEventListener("click",()=>loadHistory());

function inspect() {
  if(!detail) return;
  const box=$("inspect");
  const report=run.candidates[choice];
  box.replaceChildren();
  if(pairView) return inspectContrast(box,pair,focus,pairControls());
  if(focus?.ref) {
    const p=detail.after.parts.find(p=>p.ref===focus.ref);
    const prev=detail.before.parts.find(p=>p.ref===focus.ref);
    const pose=p=>"("+fmt(p.x,4)+", "+fmt(p.y,4)+") mm · "+fmt(p.rotation)+"° · "+(p.layer==="top"?"顶面":"底面");
    box.append(create("strong",p.ref+"　"+(p.value||p.role)+" · "+p.package),
      create("p","原板 "+pose(prev)+"　→　候选 "+pose(p)),
      create("p","关联网络 "+(Object.entries(detail.after.nets).filter(([,refs])=>refs.includes(p.ref)).map(([name])=>name).join("、")||"无")));
    const radius=report.checks.mounting_keepouts_mm?.[p.ref];
    box.append(window.BoardFitDrawing.margins(report.checks,p.ref,locate,focus.hit));
    if(radius) box.append(create("p","原壳安装禁区半径 "+fmt(radius)+" mm，非金属化钻孔直径 "+fmt(report.checks.mounting_drills_mm[p.ref])+" mm。","hint"));
  } else if(focus?.net) {
    const change=detail.diff.routing.changes[focus.net];
    const desc=ch=>ch.tracks.length+" 段线、"+ch.vias.length+" 个过孔";
    box.append(create("strong",focus.net+" · "+(change?(change.affected_refs.length?"直接相连":"其他受影响网络"):"几何保留")),
      create("p",change?"移除 "+desc(change.removed)+"　新增 "+desc(change.added):"线段和过孔几何一致"),
      create("p","连接 "+(detail.after.nets[focus.net]||[]).join("、")));
    if(change?.affected_refs.length) box.append(create("p","涉及移动位号 "+change.affected_refs.join("、")));
    const retained=report.routing_impact?.record_retention?.[focus.net];
    if(retained) box.append(window.BoardFitDrawing.retained(retained));
    const impact=report.routing_impact?.changed[focus.net];
    if(impact) box.append(window.BoardFitDrawing.impact(impact,locate));
    else for(const item of report.routing_trace?.blockers||[]) {
      if(item.net===focus.net) box.append(create("p",(item.mount_radius_mm?"安装禁区 ":"新焊盘 ")+item.pad+" 占用了原"+(item.kind==="track"?"线段":"过孔")+"的间距范围。","caution"));
    }
    if(change) box.append(window.BoardFitDrawing.breakdown(change,focus.net,locate,focus.hit));
    for(const item of report.routing_impact?.retained_contacts||[]) {
      if(item.net===focus.net) box.append(window.BoardFitDrawing.contact(item,locate));
    }
  } else {
    box.append(create("strong",names[choice]+"方案 · 逐网回读"),
      create("p","点击右侧位号或网络查看局部。图中虚线表示原位置或被替换的线段。"),
      create("p","移动 "+report.moved.length+" 件　保留 "+report.preserved_nets.length+" 网　未布通 "+report.checks.unrouted_pairs));
  }
}
function locate(target) {
  if(!detail||(!target.ref&&!target.net)) return;
  if(target.hit||target.landing) $("layer").value="0";
  focus=target;zoom=true;view=pairView&&target.contactSide?(target.contactSide==="left"?"baseline":"after"):"delta";selection=target.ref;
  for(const b of $("output").querySelectorAll("[data-key]")) pressed(b,b.dataset.key===(target.ref||target.net));
  refresh();inspect();
}

function pairControls() {
  return {create,button,names,keys:Object.keys(run.candidates),preference,choice,viewing:pairView,
    balanceFrom:run.candidates.balance?.reference_kind,onCompare:changePair,
    onInspect:inspectPair, onShow:k=>task("正在回读方案与原板",()=>showChoice(k)),
    onPreference:value=>{preference=value;},
    onSwap:()=>changePair(pair.right.kind,pair.left.kind),
    onChoose:(side,key)=>changePair(side==="left"?key:pair.left.kind,side==="right"?key:pair.right.kind)};
}
function inspectPair(target) {
  if(!pair||!run||run.evidence_error) return;
  if(!pairView) {
    pairView=true;
    reviewPanel();
  }
  locate(target);
  for(const b of $("output").querySelectorAll("[data-pair-net],[data-pair-ref]"))
    pressed(b,(b.dataset.pairNet||b.dataset.pairRef)===(target.net||target.ref));
  if(matchMedia("(max-width:720px)").matches) $("stage").scrollIntoView({block:"start"});
}
function pairReady() {
  return run.plan.mode==="reuse"&&!run.plan.replacement&&Object.keys(run.candidates).length>1&&
    !!run.evidence?.["constraints.json"]&&Object.values(run.candidates).every(c=>c.evidence?.["checks.json"]);
}
function initialPair(key) {
  const others=Object.keys(run.candidates).filter(k=>k!==key);
  if(pair?.id===run.id) {
    if([pair.left.kind,pair.right.kind].includes(key)) return [pair.left.kind,pair.right.kind];
    return [pair.left.kind,key];
  }
  // Prefer a second route at the same poses, then the closest feasible alternative.
  const base=run.candidates[key];
  const weight=k=>{
    const c=run.candidates[k];
    if((c.reference_kind===key&&c.comparison?.same_poses)||
      (base.reference_kind===k&&base.comparison?.same_poses)) return -1;
    return Math.abs(c.moved.length-base.moved.length);
  };
  return [key,others.sort((a,b)=>weight(a)-weight(b))[0]];
}
async function readPair(left,right) {
  const result=await api("contrast",{id:run.id,generation:run.generation,left,right});
  if(result.id!==run.id||result.generation!==run.generation||
    result.review.status!==run.status||(result.review.choice||null)!==(run.choice||null)||
    result.left.kind!==left||result.right.kind!==right||!result.checks.rechecked||
    result.baseline_hash!==run.baseline.hash||result.left.hash!==run.candidates[left].hash||
    result.right.hash!==run.candidates[right].hash) {
    throw new Error("两案对比与当前评审不一致，请重新读取。");
  }
  if(result.review.stale) run.stale=true;
  return result;
}
function changePair(left,right) {
  if(!pair||busy||pendingSource||left===right) return;
  task("正在复核两案的开孔、锁定与逐网铜线",async()=>{
    try {pair=await readPair(left,right);}
    catch(e) {withholdComparison(e.message);throw e;}
    // A pair that excludes the inspected candidate has no implicit selection.
    if(!pairView&&![left,right].includes(choice)) {
      pairView=true;
      focus=selection=null;
      $("layer").value="0";
    }
    if(pairView) {
      focus=focus?.ref?{ref:focus.ref}:focus?.net?{net:focus.net}:null;
      view="delta";zoom=!!focus;
    }
    refresh();reviewPanel();inspect();
  });
}
async function showChoice(key,frozen) {
  const data=frozen||await api("detail",{id:run.id,choice:key});
  const current=data.review;
  if(current && (current.status!==run.status || current.generation!==run.generation ||
    (current.choice||null)!==(run.choice||null) || (current.stale&&!run.stale))) {
    run=await api("resume",{id:run.id});
    data.events=run.events;
    data.earlier_seq=run.earlier_seq;
  }
  if(run.evidence_error) return withholdComparison(run.evidence_error);
  try {pair=pairReady()?await readPair(...initialPair(key)):null;}
  catch(e) {withholdComparison(e.message);throw e;}
  pairView=false;
  detail=data;choice=key;focus=null;zoom=false;$("layer").value="0";
  selection=null;
  view=run.status==="rolled_back"||run.status==="rejected"?"baseline":run.plan.mode==="reuse"?"delta":"after";
  refresh();reviewPanel();inspect();
}
function decision(action) {
  if(pendingSource||!run||pairView||(pair&&![pair.left.kind,pair.right.kind].includes(choice))) return;
  return task("正在核对工程和原壳哈希",async()=>{
    try {
      run=await api("review",{id:run.id,action,choice,generation:run.generation});
      await showChoice(choice);
    } catch(e) {
      if(e.connectionLost||e.committed) return reconcile(run.id,e.committed);
      throw e;
    }
  });
}
function editableCopy(head) {
  if(run.status!=="accepted"||run.stale) return;
  if(choice!==run.choice) {
    head.append(create("p","如需编辑，请切回已接受的"+names[run.choice]+"方案。","hint"));
    return;
  }
  const message=create("div");
  message.setAttribute("role","status");
  const action=button("生成编辑副本",()=>task("正在核对当前版本并复制完整工程",async()=>{
    const request={id:run.id,generation:run.generation,choice};
    let copy;
    try {copy=await api("editable-copy",request);}
    catch(e) {
      if(e.connectionLost) throw new Error("连接中断。请先检查工作台下的 boardfit/editable 目录，已生成的副本会保留。");
      throw e;
    }
    if(copy.hash!==run.current_hash) throw new Error("编辑副本与当前版本不符，请重读评审记录。");
    const path=create("div",copy.project,"report-path");
    path.id="bf-copy-index";
    const select=button("复制工程路径",async()=>{
      try {await navigator.clipboard.writeText(copy.project);select.textContent="已复制";}
      catch {
        const range=document.createRange();
        range.selectNodeContents(path);
        const selection=getSelection();
        selection.removeAllRanges();selection.addRange(range);select.textContent="按 Ctrl+C";
      }
    },"copy-path","link");
    message.replaceChildren(create("p","已核对 "+copy.files+" 份工程文件。请打开下方索引编辑，修改独立于评审和回滚。","good"),path,select);
    action.textContent="另建编辑副本";
  }),"make-copy");
  head.append(action,message);
}
function withholdComparison(reason) {
  // A previously valid cached drawing and a summary from SQLite cannot
  // establish the state of a missing PCB, plan or sibling diff.
  run.stale=true;
  run.evidence_error=reason;
  choice=detail=focus=selection=null;
  pair=null;pairView=false;
  $("inspect").replaceChildren();
  $("input").hidden=true;
  $("output").hidden=false;
  $("output").replaceChildren();
  const sectionNode=section("证据不完整 · 暂停对比");
  sectionNode.append(create("p","请按下方提示核对工作台目录。重读只查阅同一条评审，不会替你接受改动。"),
    create("strong","评审目录编号"),create("p",run.id,"report-path"));
  const saved={id:run.id,caseId:currentCase,input};
  setActions(button("重载面板",()=>open(currentCase,input),"restart"),
    button("重读评审记录",()=>open(saved.caseId,saved.input,saved),"recover","primary"));
  render();
}
function nativeChecks(parent,row) {
  if(run.stale||!(run.status==="pending"||(run.status==="accepted"&&choice===run.choice))) return;
  const box=create("div",undefined,"native-check");
  const result=create("div");
  result.id="bf-native-result";
  result.setAttribute("role","status");
  const action=button("在副本上核查 ERC / DRC",()=>task("正在独立副本上核查原生网表、飞线和规则",async()=>{
    const request={id:run.id,generation:run.generation,choice};
    result.replaceChildren(create("p","等待本机检查结果…","hint"));
    try {
      const measured=await api("native",request);
      if(run.id!==request.id||choice!==request.choice||run.generation!==request.generation||
         measured.review!==run.id||measured.choice!==choice||measured.generation!==run.generation||
         measured.hash!==row.hash) throw new Error("核查记录与当前方案不一致，请重新载入。");
      detail.native=measured;
      present(measured);
    } catch(e) {
      if(result.isConnected) {
        detail.native={warning:"本次检查未完成。"+e.message};
        present(detail.native);
      }
      throw e;
    }
  }),"native");
  function present(item) {
    result.replaceChildren();
    if(!item||item.warning) {
      result.append(create("p",item?.warning||"原生检查待运行。需要完全离线的嘉立创 EDA 专业版。",item?"caution":"hint"));
      return;
    }
    if(item.previous) {
      const previous=create("details");
      previous.append(create("summary","查看接受前的记录 · "+item.finished.slice(0,19).replace("T"," ")),
        create("div",item.file,"report-path"));
      result.append(create("p","接受时工程摘要一致。当前版本可另行核查。","hint"),previous);
      return;
    }
    const v=item.readback;
    const issue=(name,value)=>name+" "+value.issues+" 项"+(value.passed?"":" · 未通过");
    result.append(create("strong",names[choice]+"方案 · 原生核查"+(item.passed?"通过":"需处理"),item.passed?"good":"caution"),
      create("p",issue("ERC",item.erc)+"　"+issue("DRC",item.drc)+"　飞线 "+item.ratlines.join(" / ")),
      create("p",item.consistent?v.parts+" 个器件、"+v.endpoints+" 个连接端点和 "+v.nets+" 个网络一致，线长 "+fmt(v.length_mm,3)+" mm。":"客户端与磁盘记录不一致，请核对明细。",item.consistent?"hint":"caution"));
    if(item.drc.groups.length) result.append(create("p",item.drc.groups.join("、"),"caution"));
    for(const row of v.channel_differences||[]) {
      result.append(button("定位 "+row.ref+" · 原理图通道 "+(row.sheet||"缺失")+" / PCB 通道 "+(row.board||"缺失"),
        ()=>locate({ref:row.ref}),null,"link"));
    }
    if(v.unverified_channels?.length) result.append(create("p","缺少可比较的通道标识　"+v.unverified_channels.join("、"),"caution"));
    for(const net of new Set([...item.open_nets,...v.length_differences])) {
      result.append(button("定位 "+net,()=>locate({net}),null,"link"));
    }
    for(const ref of v.pose_differences) result.append(button("定位 "+ref,()=>locate({ref}),null,"link"));
    const sheet=item.sheet_layout;
    if(sheet.overlaps||sheet.unchecked) result.append(create("p","原理图包围盒重叠 "+sheet.overlaps+" 处，另有 "+sheet.unchecked+" 项未检。","caution"));
    const receipt=create("details");
    receipt.append(create("summary","核查记录 · "+item.finished.slice(0,19).replace("T"," ")),
      create("p","客户端 "+item.version+"　"+item.drc.rules+" 组规则。已核对 "+v.channels_compared+" 个器件的通道。两次飞线计数分别取自 DRC 前后。"),
      create("div",item.file,"report-path"),
      button("复制记录路径",async()=>{try{await navigator.clipboard.writeText(item.file);}catch{error("可选中记录路径复制。");}},null,"link"));
    result.append(receipt);
    action.textContent="重新核查";
  }
  present(detail.native);
  box.append(result,action);
  parent.append(box);
}
function reviewPanel() {
  const row=run.candidates[choice],checks=row.checks;
  $("input").hidden=true;
  $("output").hidden=false;
  $("output").replaceChildren();
  const head=section("方案对比 · "+states[run.status]);
  if(run.plan.replacement) {
    const item=row.exchange,info=run.plan.replacement;
    const measured=item?.measured;
    head.append(create("h3",info.ref+"　"+info.old.record.model+" → "+info.new.record.model),
      create("p",item?.passed?"工程回读通过 · 插口沿边偏差 "+fmt(measured.along_error_mm,5)+" mm":"工程回读待核对",item?.passed?"good":"caution"),
      create("p","实物待试装。BF 系列均为演示件。","caution"),
      button("复核叠图与尺寸依据",()=>task("正在核对冻结图纸",async()=>{
  portDesk??=window.BoardFitPortDesk(api,revokeOnExit);
        await portDesk.frozen(run,row);
      }),"port-review","wide"));
  }
  if(run.historical_only) head.append(create("p","历史文件仍可查阅。本次许可已失效，请重新输入完整要求并预览。","caution"));
  else if(run.stale) head.append(create("p","基准已更新，本次结果只供查阅。","caution"));
  if(run.warning) head.append(create("p",run.warning,"caution"));
  if(run.balance_omitted) head.append(create("p","未增加微调方案。"+run.balance_omitted,"hint"));
  if(run.checkpoint_warning) head.append(create("p",run.checkpoint_warning,"caution"));
  if(run.choice) head.append(create("p","已选择"+names[run.choice]+"方案。"+(pairView?"正在对照两案。":"正在查看"+names[choice]+"方案。"),"hint"));
  if(pair?.current?.verified&&!run.stale) {
    const proof=create("p","已回读 "+names[pair.current.choice]+" · SHA-256 "+pair.current.hash.slice(0,12)+"…","good");
    proof.id="bf-choice-proof";
    proof.title=pair.current.hash;
    head.append(proof);
  }
  if(!pairView) editableCopy(head);
  const table=create("table",undefined,"compare");
  const keys=Object.keys(run.candidates);
  const tr=create("tr");
  tr.append(create("th","磁盘回读"));
  for(const k of keys) {
    const th=create("th");
    const b=button(names[k],()=>task("正在核对铜线",()=>showChoice(k)),"show-"+k);
    if(k===run.recommended) {
      b.title="原评审推荐"+names[k]+"方案";
      b.setAttribute("aria-description",b.title);
    }
    pressed(b,k===choice&&!pairView);
    th.append(b);tr.append(th);
  }
  table.append(tr);
  for(const [key,get] of [["移动器件",c=>c.moved.length],["布线变化",c=>c.changed_nets.length],["其他网络",c=>c.other_nets.length],
    ["位移 / mm",c=>fmt(c.displacement_mm)],["线长 / mm",c=>fmt(c.track_length_mm)],["过孔",c=>c.via_count],["未布通",c=>c.checks.unrouted_pairs]]) {
    const r=create("tr");
    r.append(create("td",key),...keys.map(k=>create("td",get(run.candidates[k]),k===choice&&!pairView?"picked":"")));
    table.append(r);
  }
  if(pair) renderContrast(head,pair,pairControls());
  else if(!run.plan.replacement&&run.plan.mode==="reuse") {
    const reason=keys.length===1?"只有一份可行方案，暂无第二案可比。":"这份旧档缺少双案复核所需的约束或检查记录。";
    const message=create("p",reason,"hint");
    message.id="bf-no-pair";
    head.append(message);
  }
  head.append(table);
  if(pairView) {
    head.append(create("p","正在比较两案。点击列名或下方按钮打开单案，再决定是否接受。","hint"));
    const show=k=>button("查看"+names[k],()=>task("正在回读所选方案",()=>showChoice(k)),"single-"+k);
    setActions(show(pair.left.kind),show(pair.right.kind));
    $("output").scrollTop=0;
    return;
  }
  nativeChecks(head,row);
  const preferred=run.plan.preferred_nets||[];
  if(preferred.length) {
    const missed=preferred.filter(net=>row.changed_nets.includes(net));
    head.append(create("p","优先保留 "+preferred.join("、")+"。当前方案"+(missed.length?"改动了 "+missed.join("、"):"已全部保留")+"。",missed.length?"caution":"good"));
  }
  if(run.candidates.radial) head.append(create("p","面板方案尽量只调整灯位，随环方案让未锁定的环内器件一起平移。两者都以同一组窗口复验。","hint"));
  if(pair) {
    head.append(create("p","原评审推荐"+names[run.recommended]+"。先比较移动件数与间接改网，再看总位移、优先保留、线长和过孔。","hint"));
  } else if(keys.length>1) {
    const a=run.candidates[run.recommended],b=run.candidates[keys.find(k=>k!==run.recommended)];
    const signed=v=>(v>0?"+":"")+fmt(v);
    head.append(create("p","推荐"+names[run.recommended]+"方案。相比"+names[b.kind]+"方案，移动件数变化 "+signed(a.moved.length-b.moved.length)+"，改线网络数变化 "+signed(a.changed_nets.length-b.changed_nets.length)+"，线长变化 "+signed(a.track_length_mm-b.track_length_mm)+" mm。"));
    head.append(create("p","先比较移动件数与间接受影响的网络，再比较总位移、"+(preferred.length?"指定偏好的保留情况、":"")+"线长和过孔数。","hint"));
  }
  const alternate=run.candidates.retrace?.comparison;
  const otherRoute=run.candidates.keep||run.candidates.rejoin;
  if(otherRoute&&!pair) head.append(create("p",window.BoardFitDrawing.routeChoice(otherRoute,names),"hint"));
  if(alternate&&!pair) head.append(create("p","重布与"+names[run.candidates.retrace.reference_kind]+"方案的器件位姿完全一致。线长"+
    (alternate.length_delta_mm<0?"缩短 ":"增加 ")+fmt(Math.abs(alternate.length_delta_mm),3)+" mm。额外改动的无关网络为 "+(alternate.extra_other.join("、")||"无")+"。","hint"));
  if(run.omitted) head.append(create("p",run.omitted,"hint"));
  for(const [k,msg] of Object.entries(run.failures)) head.append(create("p",names[k]+"不可行 · "+msg,"caution"));
  const links=section("定位改动 · "+names[choice]);
  for(const step of row.contact_searches||[]) {
    const pads=Object.entries(step.protected_pads).map(([pin,net])=>step.ref+"."+pin+" / "+net).join("、");
    links.append(create("p","常规避让未找到可行位置。按 "+pads+" 的原线范围补试 "+step.attempted+" 个位置，"+(step.succeeded?"找到了可行方案。":"随后扩大搜索范围。"),"hint"));
    for(const hit of row.routing_impact.retained_contacts||[]) {
      if(step.ref===hit.ref&&Object.values(step.protected_pads).includes(hit.net)) {
        links.append(button("查看 "+hit.pad+" 与 "+hit.net+" 接点",()=>locate({net:hit.net,hit}),null,"link"));
      }
    }
  }
  const flush=Object.keys(checks.height_margins||{}).filter(r=>checks.height_margins[r][0].gap_mm<=0);
  if(flush.length) {
    links.append(create("p","以下器件与限高区零余量，请先复核装配公差。","caution"));
    for(const ref of flush) links.append(button("量距 "+ref,()=>locate({ref,hit:{heightZone:checks.height_margins[ref][0]}})));
  }
  const routing=row.routing_trace;
  if(routing?.strategy==="protected_full") {
    if(Object.keys(routing.relocated_endpoints||{}).length) links.append(create("p","沿用局部方案已复验的端点位置　"+Object.keys(routing.relocated_endpoints).join("、"),"hint"));
    links.append(create("p","整板试布从原铜线出发，每一轮都保留 "+routing.protected.join("、")+"。","hint"));
    if(routing.held_endpoints?.length) links.append(create("p","保护网络的端点保持原位　"+routing.held_endpoints.join("、"),"hint"));
    if(routing.held_neighbours?.length) links.append(create("p","为避开保护线而保留原位　"+routing.held_neighbours.join("、"),"hint"));
    if(routing.held_terminals?.length) links.append(create("p","试布受阻后沿用原端点　"+routing.held_terminals.join("、"),"hint"));
  }
  if(row.routing_trace?.blockers?.length) for(const item of row.routing_trace.blockers) {
    const cause=item.mount_radius_mm?" 的安装禁区与原":" 移入原";
    links.append(create("p",item.net+"　"+item.pad+cause+(item.kind==="track"?"走线":"过孔")+(item.mount_radius_mm?"净距不足，需要改线。":"的净空范围，需要一并改线。"),"caution"));
  }
  if(routing?.adjusted_for_mounts?.length) links.append(create("p","为满足焊盘至安装禁区的净距，补调 "+routing.adjusted_for_mounts.join("、")+"。","hint"));
  const escape=row.routing_trace?.neighbour;
  if(escape) links.append(create("p",escape.pad+" 附近多轮试布未通，额外尝试重布 "+escape.net+"。原铜线与该焊盘的间距为 "+fmt(escape.gap_mm,3)+" mm。","caution"));
  const intact=row.routing_trace?.still_connected;
  for(const h of routing?.retired_vias||[]) links.append(create("p",h.pad+" 通孔焊盘承接 "+h.net+" 的双层连接。只移除冲突过孔，保留该网原线段。","good"));
  if(intact?.length) links.append(create("p","移动后的焊盘仍与原铜线连通，保留 "+intact.join("、")+"。","good"));
  for(const item of row.checks.contact_review||[]) links.append(window.BoardFitDrawing.contact(item,locate));
  if(row.checks.size_review?.length) links.append(create("p","以下网络主线变窄、出现更窄线段或新增过孔规格。点击网络复核尺寸　"+row.checks.size_review.join("、"),"caution"));
  if(row.routing_fallback) links.append(create("p","局部试布未成功，已改用整板布线。"+row.routing_fallback,"caution"));
  for(const [title,type,values] of [["移动位号","ref",row.moved],["直接相连的变化网络","net",row.direct_nets],
    ["其他受影响网络","net",row.other_nets],["保留布线","net",row.preserved_nets]]) {
    links.append(create("h3",title+" · "+values.length));
    const tags=create("div",undefined,"tags");
    for(const v of values) {
      const b=button(v,()=>locate({[type]:v}));
      b.dataset.key=v; tags.append(b);
    }
    links.append(tags);
  }
  if(row.alternatives?.length>1) {
    const more=create("details");
    more.append(create("summary","局部搜索记录 · "+row.alternatives.length));
    for(const a of row.alternatives) more.append(create("p",Object.entries(a.poses).map(([ref,p])=>ref+" ("+fmt(p.x)+", "+fmt(p.y)+")").join(" ")+" · "+fmt(a.track_length_mm)+" mm · "+a.via_count+" 孔"));
    links.append(more);
  }
  if(row.routing_trace?.passes?.length>1) {
    const more=create("details");
    more.append(create("summary","试布记录 · "+row.routing_trace.passes.length+" 轮"));
    for(const pass of row.routing_trace.passes) more.append(create("p",pass.grid_mm+" mm 网格　"+
      (pass.distance_mask?"按原线宽与过孔圆形计算净距　":"")+
      (pass.start_parts?.length?"从 "+pass.start_parts.join("、")+" 开始　":"")+
      (pass.extra?.length?"尝试放开 "+pass.extra.join("、")+"　":"")+
      (pass.priority.length?"优先 "+pass.priority.join("、"):"默认顺序")+"　未布通 "+pass.unrouted_pairs.length+
      (pass.track_length_mm!==undefined?"　线长 "+fmt(pass.track_length_mm)+" mm，"+pass.via_count+" 个过孔，其他变化网络 "+pass.other_nets.length:"")+
      (pass.selected?"　采用本轮":"")+
      (pass.rejected_reason?"　复核拦截 "+pass.rejected_reason:"")+
      (pass.unrouted_pairs.length?"　"+pass.unrouted_pairs.map(p=>p.join(" / ")).join("，"):"")));
    links.append(more);
  }
  const validation=section("核查结果");
  if(checks.protected_nets?.length) validation.append(create("p","指定保留的网络已逐一核对　"+checks.protected_nets.join("、"),"good"));
  for(const label of window.BoardFitDrawing.measuredSizes(checks,detail.after)) validation.append(create("p",label,"good"));
  if(checks.offline_clearance?.status==="passed") validation.append(create("p","已回读 "+checks.saved_pad_count+" 个电气焊盘，二维净距检查通过。","good"));
  if(checks.offline_schematic?.status==="passed") {
    const sheet=checks.offline_schematic;
    validation.append(create("p","从原理图嵌入符号与导线独立追踪 "+sheet.traced_pins+" 个引脚，其中 "+sheet.connected_pins+" 个已连接。"+sheet.nets+" 个网络的端点与 PCB 一致。","good"));
  }
  if(checks.mounting_drills_mm) validation.append(create("p","非金属化钻孔　"+Object.entries(checks.mounting_drills_mm).map(([r,v])=>r+" Ø"+fmt(v)+" mm").join("、"),"hint"));
  if(checks.continuity_method) validation.append(create("p",checks.continuity_method,"hint"));
  validation.append(create("p","网表一致 · 离线铜线连通 · 无器件重叠","good"),
    create("p","开孔最大中心偏差 "+fmt(Math.max(0,...Object.values(checks.center_offsets_mm)),5)+" mm"),
    create("p",row.formats.length&&row.formats.every(r=>r.status==="passed")?"官方格式通过":"官方格式未验证"),
    create("p","STEP、插拔空间与实物仍需复核。","caution"));
  for(const p of checks.review) validation.append(create("p",p.objects.join("、")+"　"+p.reason,"hint"));
  const files=section("本地文件");
  files.append(create("p","下方是原工程或评审档案，请保持只读。接受方案后可在上方生成单独的编辑副本。","hint"));
  for(const [title,path] of [["当前工程",run.current_project],["候选副本",row.project]]) {
    files.append(create("h3",title),create("div",path,"report-path"),
      button("复制路径",async()=>{try{await navigator.clipboard.writeText(path);}catch{error("请选中路径复制。");}},null,"link"));
  }
  files.append(create("p","本轮基准 SHA-256　"+run.baseline.hash,"hint"),create("p","原壳 SHA-256　"+run.plan.shell_hash,"hint"));
  const history=detail.events||[];
  if(history.length){
    const log=create("details");
    log.id="bf-timeline";
    log.append(create("summary"));
    appendEvents(log,history,detail.earlier_seq);
    files.append(log);
  }
  const restart=button("重载面板",()=>open(currentCase,input),"restart");
  if(run.status==="pending"&&!run.stale) {
    setActions(button("拒绝",()=>decision("reject"),"reject"),
      button(run.plan.replacement?"接受换型副本":"接受"+names[choice]+"方案",()=>decision("accept"),"accept","primary"));
  } else if(run.status==="accepted"&&!run.stale) {
    setActions(restart,button(run.previous?"回滚到上一版":"回滚到原版",()=>decision("rollback"),"rollback","primary"));
  } else setActions(restart);
  $("output").scrollTop=0;
}
function appendEvents(log,events,before) {
  const labels={saved:"生成候选",accept:"接受",reject:"拒绝",rollback:"回滚"};
  log.querySelector("#bf-earlier")?.remove();
  for(const event of [...events].reverse()) {
    const item=create("div",undefined,"event");
    item.dataset.action=event.action;
    item.dataset.seq=String(event.seq);
    const title=labels[event.action]+(event.choice?" · "+names[event.choice]+"方案":"");
    item.append(create("strong",title+"　版本 "+event.generation),
      create("p",event.at.slice(0,19).replace("T"," ")+"　评审 "+event.review.slice(0,8)+(event.review===run.id?" · 本次":"")),
      create("p","当前 SHA-256　"+event.current,"hint"));
    log.append(item);
  }
  const n=log.querySelectorAll(".event").length;
  log.querySelector("summary").textContent="同一基准的操作记录 · "+(before?"最近 ":"")+n+" 条";
  if(before) log.append(button("加载更早的操作",()=>task("正在读取更早的操作",async()=>{
    const page=await api("events",{id:run.id,before});
    appendEvents(log,page.events,page.earlier_seq);
    log.querySelectorAll(".event")[n]?.scrollIntoView({block:"nearest"});
  }),"earlier","link"));
}
const saved=sessionStorage.getItem(sessionKey);
const requested=new URLSearchParams(location.search).get("case");
if(saved&&!requested) {
  task("正在恢复本地评审",async()=>{
    try {
      const prev=JSON.parse(saved);
      await loadCase(prev.caseId,prev.input,prev);
    } catch(e) {
      await loadCase("A");
      error("上次评审无法恢复，已打开新草稿。"+e.message);
    }
  });
} else {
  // A case link is a one-time starting point. Keeping it in the URL after
  // switching boards made a reload reopen that case instead of the saved review.
  const known=["A","B","B2","B3","C"].includes(requested);
  if(known) {
    const current=new URL(location.href);
    current.searchParams.delete("case");
    history.replaceState(history.state,"",current);
  }
  open(known?requested:"A");
}

