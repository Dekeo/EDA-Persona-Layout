/* Draw only the verified observations returned by the local workspace. */
const num = n => n == null ? "—" : String(Number(n.toFixed(4)));
const xy = point => point.map(num).join(", ");
const kinds = {signal:"信号", ep:"图示 EP", unassigned:"未接待核", mechanical:"机械固定", nc:"明确 NC", npth:"非金属化孔"};
const choiceNames={
  inlet:"输入接口", cell:"电池", charger:"充电管理", timer:"定时", drive:"驱动",
  charger_input:"充电输入", load_power:"负载供电", brightness:"亮度控制", return_path:"回流",
  program:"充电设定", indicator_series:"充电指示顺序", light:"主灯",
  timing_r:"定时电阻", timing_c:"定时电容", emitter:"发射极电阻"
};
const text = (name, value, cls) => {
  const n=document.createElement(name);
  n.textContent=value;
  if (cls) n.className=cls;
  return n;
};
// A component that follows from a selected option is not necessarily a
// separate model decision. Pin labels on a terminal plan are not part values.
function selectedBy(p) {
  if(!p || p.method==="reference") return "样板选项";
  if(p.local_evidence) return "模型选项";
  if(p.source==="synthetic") return "模拟选项";
  return "记录选项";
}
export function choiceEvidence(data,row) {
  if(!row.proof) return null;
  const p=data.provenance;
  const choices=p?.choices || data.choice;
  const key=({main_count:"light", battery:"cell"})[row.key] || row.key;
  if(choices && Object.hasOwn(choices,key))
    return [selectedBy(p),key+" = "+choices[key]];
  if(p?.method==="direct") return ["直接生成","从候选网表取得，推理来源未核实"];
  if(row.package_ref) return ["图纸标识","仅对照合成器件表，实际封装仍须核对"];
  if(["main_branches","indicator_pair","cc_paths"].includes(key)) return ["支路核对","由器件两端实际所接网络逐条比对"];
  if(p?.method==="terminals") {
    if(["main_count","indicator_count","battery","led_total"].includes(row.key))
      return ["器件表","程序固定器件与数量，端子连接另按逐脚选网核对"];
    if(row.endpoint || key==="indicator_series") return ["逐脚接线","由端子选网与实际连接确定"];
    return ["器件表","固定器件参数，非独立选项"];
  }
  if(key==="battery" || /^[RC]\d+$/.test(key)) return ["器件表","样板器件与固定值"];
  if(row.endpoint) return ["规则接线","由所选电路的接线规则确定"];
  return ["组装结果","按实际器件与连接计算"];
}
function showChoices(container,data,ref,bom) {
  const p=data.provenance, fields=bom.choices.split("、").filter(Boolean);
  if(!p || !fields.length) {
    const labels=fields.map(k=>choiceNames[k] || k).join("、");
    const fixed=p?.method==="direct"?"候选网表":"样板固定件";
    container.append(text("p","选项来源 "+(labels || fixed),"lamp-source"));
    return;
  }
  const details=text("details","","lamp-source lamp-choices-source");
  const names=fields.map(k=>choiceNames[k] || k.split("_")[0]);
  details.append(text("summary",selectedBy(p)+" · "+names.join("、")));
  for(const key of fields) {
    const pin=key.startsWith(ref+".") ? key.slice(ref.length+1).split("_")[0] : null;
    const connection=pin && Object.hasOwn(bom.pins,pin) ? " → 盘上 "+bom.pins[pin] : "";
    const value=Object.hasOwn(p.choices,key) ? p.choices[key] : "未记录";
    details.append(text("div",key+" = "+value+connection));
  }
  container.append(details);
}
function tag(parent, name, attrs, label) {
  const n=document.createElementNS("http://www.w3.org/2000/svg",name);
  for(const [k,v] of Object.entries(attrs)) n.setAttribute(k,v);
  if (label != null) n.textContent = label;
  parent.append(n);
  return n;
}
function interactive(element, title, activate) {
  element.setAttribute("role","button");
  element.setAttribute("tabindex","0");
  element.setAttribute("aria-label",title);
  element.addEventListener("click", activate);
  element.addEventListener("keydown",e=>{
    if([" ","Enter"].includes(e.key)) {e.preventDefault();activate();}
  });
}
function sheetView(svg, {data,ref,net,zoom}) {
  const {parts,wires,labels,size_mm,title_screen_mm}=data.sheet;
  const [width,height]=size_mm;
  const hot=parts[ref];
  const margin=5;
  const size=zoom ? [hot.x_mm-49,height-hot.y_mm-33,98,66] : [-margin,-margin,width+margin*2,height+margin*2];
  svg.setAttribute("viewBox",size.join(" "));
  tag(svg,"rect",{x:0,y:0,width,height,fill:"#f7fbfc",stroke:"#86afaf","stroke-width":0.55});
  const [x,y,x2,y2]=title_screen_mm;
  tag(svg,"rect",{x,y,width:x2-x,height:y2-y,fill:"#e6eeee",stroke:"#91a7ac","stroke-width":0.38});
  tag(svg,"text",{x:x+4,y:y+8,"font-size":4.8,fill:"#4a6c72"},"A4 标题栏禁区");
  const related = new Set(net ? [net] : Object.values(hot.pins));
  for (const wire of wires) {
    const highlighted=related.has(wire.net_name);
    const line=tag(svg,"line",{x1:wire.start.x,y1:height-wire.start.y,x2:wire.end.x,y2:height-wire.end.y,
      "data-net":wire.net_name,stroke:highlighted?"#bd481f":"#80a6a7","stroke-width":highlighted ? .94 : .42});
    tag(line,"title",{},wire.net_name);
  }
  for (const label of labels) {
    if (!related.has(label.net_name)) continue;
    tag(svg,"text",{x:label.pos.x, y:height-label.pos.y-1.1,
      "text-anchor":label.align_right?"end":"start",fill:"#843c21","font-size":zoom?2.65:3.2},
      label.net_name);
  }
  for (const [key,p] of Object.entries(parts)) {
    const selected=ref===key;
    const g=tag(svg,"g",{"data-part":key,transform:"translate("+p.x_mm+" "+(height-p.y_mm)+")"});
    tag(g,"rect",{x:-6.4,y:-3.5,width:12.8,height:7,rx:.7,
      fill:selected?"#026964":"#e1eeef",stroke:selected?"#026964":"#477482","stroke-width":.46});
    tag(g,"text",{x:0,y:1.3,fill:selected?"white":"#183b47","text-anchor":"middle","font-size":3.75,
      "font-weight":600},key);
    tag(g,"title",{},key+" · "+p.name);
  }
  return "符号中心与实际导线 · "+wires.length+" 段 · 左下原点";
}
function padView(svg, ctx) {
  const {data,ref,pad,move}=ctx;
  const p=data.review.physical.parts[ref];
  const pads=[...p.pads,...p.holes];
  const extent=[1,1];
  for(const point of pads) {
    for(const i of [0,1]) extent[i]=Math.max(extent[i],Math.abs(point.local_mm[i])+
      (point.size_mm?.[i]||point.drill_mm||0)/2);
  }
  const [w,h]=extent.map(v=>2*v);
  const scale=Math.max(w,h)/10;
  const extra=1.35*scale;
  svg.setAttribute("viewBox",[-w/2-extra,-h/2-extra,w+2*extra,h+2*extra].join(" "));
  const axis={stroke:"#6a98a1","stroke-width":.03*scale,"stroke-dasharray":.15*scale};
  tag(svg,"line",{x1:-w/2-extra,y1:0,x2:w/2+extra,y2:0,...axis});
  tag(svg,"line",{x1:0,y1:-h/2-extra,x2:0,y2:h/2+extra,...axis});
  tag(svg,"circle",{cx:0,cy:0,r:.085*scale,fill:"#d7f8f6"});
  for(const land of pads) {
    const [x,y]=land.local_mm;
    const [a,b]=land.size_mm||[land.drill_mm,land.drill_mm];
    const mark=land.number===pad;
    const g=tag(svg,"g",{"data-electrode":land.number,transform:"translate("+x+" "+(-y)+")"});
    const shape={
      fill:land.kind==="npth"?"#092634":land.kind==="ep"?"#81cec2":mark?"#f4ce76":"#d6a671",
      stroke:mark?"white":land.kind==="npth"?"#b0d7df":"#f6cda6","stroke-width":(mark ? .08 : .025)*scale
    };
    if(land.shape==="ELLIPSE"||land.kind==="npth") tag(g,"ellipse",{cx:0,cy:0,rx:a/2,ry:b/2,...shape});
    else tag(g,"rect",{x:-a/2,y:-b/2,width:a,height:b,rx:land.shape==="OVAL"?Math.min(a,b)/2:0,...shape});
    if(land.drill_mm && land.kind!=="npth") tag(g,"circle",{cx:0,cy:0,r:land.drill_mm/2,fill:"#092634"});
    const outside=land.drill_mm || land.kind==="npth";
    const size=outside ? .45*scale : Math.min(.58*scale,b*.66,a*1.1/Math.max(1,land.number.length));
    tag(g,"text",{x:0,y:outside?b/2+.53*scale:size*.33,fill:outside?"#c8e6e1":"#143947",
      "text-anchor":"middle","font-size":size,"font-weight":650},land.number);
    const title=ref+"."+land.number+" · "+(kinds[land.kind]||land.kind)+" · "+(land.net||"无网");
    tag(g,"title",{},title);
    interactive(g,title,()=>move(ref,"pads",land.net,land.number));
  }
  return "封装局部坐标 · 毫米 · 只绘制有记录的焊盘与孔";
}
export function showDrawing(svg,ctx) {
  const {data,ref,net,view,zoom,move}=ctx;
  svg.replaceChildren();
  let message;
  if(view==="pads") return padView(svg,ctx);
  if(view==="sheet") message=sheetView(svg,ctx);
  else {
    const focus=net?{net}:{ref};
    window.BoardFitDrawing.draw(svg,{board:data.board, mode:"after", focus, zoom});
    message=window.BoardFitDrawing.legend("after",focus,null,data.board).replace("回读候选","盘上 PCB");
  }
  for(const g of svg.querySelectorAll("[data-part]")) {
    const part = g.dataset.part;
    interactive(g,"定位 "+part,()=>move(part,view,null,null));
  }
  for(const line of svg.querySelectorAll("[data-net]")) {
    line.addEventListener("click",()=>move(ref,view,line.dataset.net,null));
  }
  return message;
}

function action(label,fn) {
  const control=text("button",label,"link");
  control.type="button";
  control.addEventListener("click",fn);
  return control;
}
function grid(container, headings) {
  const table=document.createElement("table");
  const heading=table.createTHead().insertRow();
  for(const label of headings) {
    const h=text("th",label);
    h.scope="col";
    heading.append(h);
  }
  container.append(table);
  const body=table.createTBody();
  return (fields, active=false) => {
    const row=body.insertRow();
    if(active) row.dataset.current="true";
    for(const f of fields) row.insertCell().append(f instanceof Node ? f : String(f??"—"));
  };
}
function origin(container,title,lines,expanded=false) {
  const disclosure=document.createElement("details");
  disclosure.className="lamp-source";
  disclosure.open=expanded;
  disclosure.append(text("summary",title));
  for(const s of lines) disclosure.append(text("p",s));
  container.append(disclosure);
}
function signal(container,ctx,names) {
  const {data,ref,net,view,move}=ctx;
  const list=document.createElement("div");
  list.className="lamp-tokens";
  for(const name of new Set(names.filter(Boolean))) {
    const item=text("button",name);
    item.setAttribute("aria-pressed",String(name===net));
    item.dataset.signal=name;
    item.addEventListener("click",()=>move(ref,view==="pads"?"pcb":view,view!=="pads" && net===name?null:name,null));
    list.append(item);
  }
  if(list.childElementCount) container.append(list);
  if(net) {
    const connections=[];
    for(const [ref,part] of Object.entries(data.bom)) {
      for(const [pin,signal] of Object.entries(part.pins)) if(net===signal) connections.push(ref+"."+pin);
    }
    container.append(text("p",net+" · "+connections.join(" / "),"lamp-source"));
  }
}
function pinTable(container,ctx,part) {
  const {ref,move,pad}=ctx;
  const pins=new Map(part.logical.map(pin=>[pin.number,pin]));
  const add=grid(container,["焊盘","逻辑脚","网络","板上中心 mm"]);
  for(const land of [...part.pads,...part.holes]) {
    const pin=pins.get(land.pin);
    const jump=action(land.number+" · "+(kinds[land.kind]||land.kind),
      ()=>move(ref,"pads",land.net,land.number));
    add([jump,pin?pin.number+" "+pin.name:"无逻辑脚",land.net||"未接",xy(land.center_mm)],land.number===pad);
  }
  for(const pin of part.logical) if(!pin.pads.length) add(["缺证",pin.number+" "+pin.name,pin.net||"未接","无记录"]);
  const picked=[...part.pads,...part.holes].find(p=>p.number===pad);
  if(picked) {
    const geometry="局部 ("+xy(picked.local_mm)+") mm"+
      (picked.size_mm?"，尺寸 "+picked.size_mm.map(num).join(" × ")+" mm":"")+
      (picked.drill_mm?"，孔径 "+num(picked.drill_mm)+" mm":"");
    const pin=pins.get(picked.pin);
    origin(container,ref+"."+picked.number+" · 读回依据",[geometry,picked.source,...(pin?[pin.source]:[])],true);
  }
}
function partBOM(container,ctx) {
  const {ref,data,move}=ctx;
  const add=grid(container,["位号","名称","标称值","封装"]);
  for(const [key,row] of Object.entries(data.bom)) {
    add([action(key,()=>move(key,"bom",null,null)),row.name,row.value||"—",row.package],key===ref);
  }
}
export function showPart(container,ctx) {
  const {data,ref,net,view,role,move}=ctx;
  const physical=data.review.physical;
  const part=physical.parts[ref];
  const drawing=data.sheet.parts[ref];
  const bom=data.bom[ref];
  const heading=ref+" · "+(role||bom.name);
  container.replaceChildren(text("h2",heading));
  container.append(text("p",[role && bom.name,bom.value,bom.package].filter(Boolean).join(" · "),"lamp-note"));
  if(view==="sheet") {
    container.append(text("p","符号中心 ("+xy([drawing.x_mm,drawing.y_mm])+") mm，旋转 "+
      num(drawing.rotation_deg)+"°。标题栏禁区内对象 "+data.geometry.title_intrusions+" 个。","lamp-source"));
    signal(container,ctx,[...Object.values(drawing.pins),net]);
    const add=grid(container,["脚号与名称","导线网络","PCB 焊盘"]);
    for(const pin of part.logical) add([pin.number+" "+pin.name,drawing.pins[pin.number]||"未接",
      pin.pads.length?action(pin.pads.join("、"),()=>move(ref,"pads",pin.net,pin.pads[0])):"缺证"]);
    origin(container,"原理图符号与端点来源",part.logical.map(p=>ref+"."+p.number+" · "+p.source));
    return;
  }
  if(view==="bom") {
    showChoices(container,data,ref,bom);
    signal(container,ctx,[...Object.values(bom.pins),net]);
    partBOM(container,ctx);
    return;
  }
  if(!part) {
    container.append(text("p","缺少盘上封装资料，请核对原始库与版本。","lamp-pending"));
    return;
  }
  const description="封装原点 ("+xy(part.origin_mm)+") mm · "+(part.layer==="bottom"?"底层":"顶层")+
    " · "+num(part.rotation_deg)+"° · 原生单位 "+part.native_unit;
  container.append(text("p",description,"lamp-source"));
  const questions=text("div","","lamp-pending");
  if(part.pending.length) {
    const list=document.createElement("ul");
    for(const item of part.pending) list.append(text("li",item));
    questions.append(list,text("p",part.next_step,"lamp-note"));
  }
  container.append(questions);
  signal(container,ctx,[...Object.values(bom.pins),net]);
  pinTable(container,ctx,part);
  origin(container,"封装来源、版本和计数口径",[
    part.source,"版本 "+(part.version||"缺证，待核"),physical.coordinates,physical.count_basis,physical.scope
  ]);
}
