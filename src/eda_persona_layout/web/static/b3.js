// B3 reuses the BoardFit review lifecycle. Only this dialog can supply a bounded exchange.
(() => {
  "use strict";
  const el=(tag,text,cls)=>{
    const item=document.createElement(tag);
    if(text!==undefined) item.textContent=text;
    if(cls) item.className=cls;
    return item;
  };
  const add=(parent,...children)=>{parent.append(...children);return parent;};
  const box=(cls,...children)=>add(el("div",undefined,cls),...children);
  const button=(text,fn,id,cls)=>{
    const b=el("button",text,cls);
    b.type="button";
    if(id) b.id="b3-"+id;
    b.addEventListener("click",fn);
    return b;
  };
  const input=(label,value,id,type="text")=>{
    const i=el("input");
    i.type=type;
    i.autocomplete="off";
    i.setAttribute("aria-label",label);
    if(id) i.id="b3-"+id;
    if(type==="checkbox") i.checked=!!value;
    else i.value=value??"";
    return i;
  };
  const field=(label,item)=>add(el("label",label,"b3-field"),item);
  const check=(id,text,checked,handler)=>{
    const i=input(text,checked,id,"checkbox");
    i.onchange=()=>handler(i.checked);
    return add(el("label",undefined,"b3-check"),i,el("span",text));
  };
  const fmt=(v,n=3)=>v==null?"—":String(+Number(v).toFixed(n));
  const signed=v=>(v>0?"+":"")+fmt(v,4);
  const names={old:"原件",new:"替换件"};
  const examples={original:"原件",direct:"同基准",shift:"偏移 +0.35",tall:"高度冲突",missing:"缺中心高",negative:"偏移 −0.25",reroute:"局部改线"};
  const outcomes={direct:"直接兼容",compensated:"补偿后兼容",blocked:"已拦截",review:"资料待确认"};
  const methods={manual:"手工录入",fixture:"合成夹具",local_vision:"本机视觉",json:"JSON 导入",mock:"Mock"};
  const length=(row,unit)=>{
    const scale=new Map(Object.entries({mm:1,mil:.0254,mils:.0254,英丝:.0254,in:25.4,inch:25.4,inches:25.4,毫米:1,英寸:25.4}));
    const text=String(row.corrected??row.raw??"").replace("−","-").trim();
    const found=/^([+-]?(?:\d{1,9}(?:\.\d{0,10})?|\.\d{1,10}))\s*([A-Za-z毫米英寸丝]*)$/.exec(text);
    const factor=scale.get(row.unit.trim().toLowerCase());
    if(!found||text.length>60||!factor||scale.get(unit.trim().toLowerCase())!==factor||
        (found[2]&&factor!==scale.get(found[2].toLowerCase()))) return null;
    const value=Number(found[1])*factor;
    return Math.abs(value)>500?null:value;
  };
  const mm=(row,unit)=>fmt(length(row,unit),5);
  function objectURL(data) {
    const raw=atob(data.content),u8=new Uint8Array(raw.length);
    for(let i=0;i<raw.length;i++) u8[i]=raw.charCodeAt(i);
    return URL.createObjectURL(new Blob([u8],{type:data.mime}));
  }
  async function bytes(file) {
    if(!file.size||file.size>16*1024**2) throw new Error("请选用 16 MiB 以内的非空文件。");
    try {return new Uint8Array(await file.arrayBuffer());}
    catch {throw new Error("文件已更新或不可读，请重新选择本机文件。");}
  }
  async function hash(raw) {
    const b=await crypto.subtle.digest("SHA-256",raw);
    return Array.from(new Uint8Array(b),n=>n.toString(16).padStart(2,"0")).join("");
  }
  async function base64(file) {
    const raw=await bytes(file);
    const chunks=[];
    for(let i=0;i<raw.length;i+=16384) chunks.push(String.fromCharCode(...raw.subarray(i,i+16384)));
    return btoa(chunks.join(""));
  }
  window.BoardFitPortDesk=(api,revokeOnExit)=>{
    const dialog=el("dialog",undefined,"b3-desk");
    dialog.id="b3-desk";
    dialog.setAttribute("aria-labelledby","b3-title");
    const header=el("header",undefined,"b3-header"),main=el("main",undefined,"b3-main");
    const footer=el("footer",undefined,"b3-footer"),notice=el("div",undefined,"b3-notice");
    notice.hidden=true;
    notice.setAttribute("role","status");
    dialog.append(header,main,notice,footer);
    document.body.append(dialog);
    let draft,ref,options,submit,plan,measured,readonly=false,locked=false,side="old",key="offset",scope=false;
    let pending=null,version=0,expired=false;
    let cards={},urls=[],marking=false,zoomed=false,patternError="";
    let activeField,sourceTitle,graphic,rect,srcAnnotation,sourceUnit,allFields;
    const get=id=>dialog.querySelector("#b3-"+id);
    const current=()=>cards[side].record;
    const revoke=()=>{for(const u of urls) URL.revokeObjectURL(u);urls=[];};
    function message(value="",bad=false) {
      notice.hidden=!value;
      notice.textContent=value;
      notice.classList.toggle("b3-fail",bad);
      notice.setAttribute("role",bad?"alert":"status");
    }
    async function task(progress,fn) {
      if(locked) return;
      locked=true;
      message(progress);
      for(const area of [main,header,footer]) area.inert=true;
      try {await fn();message();}
      catch(e) {message(e.message,true);}
      finally {
        locked=false;
        for(const area of [main,header,footer]) area.inert=false;
      }
    }
    function discard() {
      version++;
      if(pending) api("discard",pending).catch(()=>{});
      pending=null;
      if(plan?.id&&!readonly&&draft?.id) {
        const id=plan.id;
        api("b3-discard",{draft:draft.id,id}).catch(()=>{});
      }
      if(!readonly) plan=null;
    }
    function exitPreview() {
      if(readonly||(!dialog.open&&!pending&&!plan?.id)) return;
      version++;
      if(pending||plan?.id) revokeOnExit(pending||{id:plan.id});
      pending=plan=null;
      scope=false;
      expired=true;
    }
    function restorePreview(event) {
      if(!event.persisted||!expired||readonly||!dialog.open) return;
      expired=false;
      sheet();
      message("已离开过此页面。请重新确认换型范围并预览。");
    }
    window.addEventListener("pagehide",exitPreview);
    window.addEventListener("pageshow",restorePreview);
    dialog.oncancel=e=>{
      if(locked) e.preventDefault();
      else discard();
    };
    dialog.onclose=()=>{revoke();message();};
    function close() {if(!locked) {discard();dialog.close();}}
    function head(title,step) {
      const heading=el("h2",ref+"　"+title);
      heading.id="b3-title";
      const context=el("span",readonly?"冻结档案":"B3　/　原壳不改","b3-eyebrow");
      header.replaceChildren(box("b3-heading",context,heading),
        el("span",step,"b3-step"),button("关闭",close,"close","link"));
      main.scrollTop=0;
    }
    function show() {
      if(!dialog.open) dialog.showModal();
      message();
    }
    async function getCard(example,target=side) {
      return api("b3-load",{draft:draft.id,side:target,example});
    }
    function install(card) {
      cards[side]=card;
      patternError="";
      scope=false;
      key="offset";
      sheet();
    }
    async function selectFile(file,page=1,path="") {
      const target=cards[side];
      const link=target.imported&&current().source.kind==="drawing"&&!target.image;
      if(link) page=target.record.source.page;
      const name=file?.name||path;
      if(!name) throw new Error("请先选择本机文件。");
      const payload=path?{path}:{name,content:await base64(file)};
      const card=await api("b3-file",{...payload,draft:draft.id,side,page,link:link?target.token:null});
      if(file) {
        if(name.toLowerCase().endsWith(".json")) card.jsonFile=file;
        else card.file=file;
      }
      if(link&&!name.toLowerCase().endsWith(".json")) card.jsonFile=target.jsonFile;
      if(path) card.localPath=path;
      install(card);
    }
    async function fileCheck() {
      for(const c of Object.values(cards)) {
        if(c.image&&c.viewCheck&&!(await c.viewCheck)) {
          // The user may have switched tabs before decoding finished.
          const image=new Image(),url=objectURL(c.image);
          image.src=url;
          try {await image.decode();}
          catch {throw new Error("无法显示所选页，请重新导出图片或重新选页。");}
          finally {URL.revokeObjectURL(url);}
        }
        for(const [file,digest] of [[c.file,c.record.source.sha256],[c.jsonFile,c.json_sha256]]) {
          if(file&&await hash(await bytes(file))!==digest)
            throw new Error(file.name+" 已改变，请重新载入。");
        }
      }
    }
    function readVision() {
      task("正在离线读图。只解析所选页，通常需约一分钟。",async()=>{
        await fileCheck();
        const original=cards[side];
        const card=await api("b3-vision",{draft:draft.id,side,token:original.token});
        card.file=original.file;
        card.localPath=original.localPath;
        install(card);
      });
    }

    function toolbar() {
      const card=cards[side],source=card.record.source;
      const pick=el("select");
      pick.id="b3-preset";
      pick.setAttribute("aria-label","选择型号或手工记录");
      if(!card.example) pick.append(new Option(card.imported?"已导入 JSON":"已载入本机图纸","source"));
      for(const [id,name] of Object.entries(draft.b3.examples)) pick.append(new Option(name+"　"+examples[id],id));
      pick.append(new Option("手工录入","manual"));
      pick.value=card.example||"source";
      pick.onchange=()=>{
        if(pick.value!=="source") task("正在载入示例",async()=>install(await getCard(pick.value)));
      };
      const file=input("选择图纸或 JSON","","file","file");
      file.accept=".png,.jpg,.jpeg,.pdf,.json";
      file.hidden=true;
      const picker=button("选图 / JSON",()=>file.click(),"pick");
      file.onchange=()=>{
        const chosen=file.files?.[0];
        if(chosen) task("正在本机读取 "+chosen.name,()=>selectFile(chosen));
        file.value="";
      };
      const vision=button("本机读图",readVision,"vision");
      vision.title="将本页送给本机 Qwen3-VL 4B，生成一份未核对记录。原有填写内容会被重置。";
      vision.disabled=!card.image;
      const row=box("b3-loader",pick,file,picker,vision);
      const page=input("PDF 页码",source.page,"page","number");
      page.min=1;page.max=10000;page.step=1;
      const path=input("本地文件路径",card.localPath||"","path");
      path.placeholder="本机图纸或 JSON 路径";
      const open=button("载入",()=>task("正在本机读取文件",()=>selectFile(null,page.valueAsNumber,path.value.trim())),"read-path");
      const local=add(el("details",undefined,"b3-local"),el("summary","按本机路径载入"),
        box("b3-path",path,open),el("p","使用路径时，生成与接受前还会检查磁盘原件的摘要。"));
      const area=box("b3-filebar",local);
      if(/\.pdf$/i.test(card.file?.name||card.localPath||"")) {
        const turn=()=>task("正在渲染 PDF 所选页",()=>selectFile(card.file,page.valueAsNumber,card.localPath));
        area.prepend(box("b3-pager",el("span","PDF 第"),page,button("载入此页",turn,"load-page")));
      }
      if(card.imported&&!card.image&&source.kind==="drawing")
        area.append(el("p","请继续选择 JSON 所引原图第 "+source.page+" 页。","caution"));
      return box("b3-toolbox",row,area);
    }
    function sourceCaption(card) {
      const src=card.record.source;
      const type=card.vision?"本机视觉 · "+fmt(card.vision.total_seconds,1)+" s":
        card.imported?"本地 JSON · "+card.imported:src.kind==="synthetic"?"合成夹具 · 无模型":src.kind==="manual"?"手工记录":"本机图纸 · 人工核对";
      const title=src.name||"请填写量测记录名称";
      const line=box("b3-proof",el("b",title+"　P."+src.page),el("span",type));
      line.title=[title,"原件 "+(src.sha256||"手工"),"图像 "+(src.image_sha256||"无"),"JSON "+(card.json_sha256||"无")].join("\n");
      return line;
    }
    function markArea(region) {
      rect.hidden=!region;
      if(!region) return;
      for(const [i,style] of ["left","top","width","height"].entries()) rect.style[style]=region[i]*100+"%";
    }
    function locate(name,focus=false) {
      if(!current().fields[name]) return;
      key=name;
      const row=current().fields[key],label=draft.b3.fields[key];
      for(const b of dialog.querySelectorAll("[data-field]")) b.classList.toggle("b3-active",b.dataset.field===key);
      activeField.textContent=label.code+"　"+label.title;
      markArea(row.region);
      sourceTitle.textContent=(methods[row.method]||"待核对")+"   "+(row.region?"已定位标注":"请框选或填写位置");
      srcAnnotation.value=row.annotation;
      sourceUnit.value=row.unit;
      if(focus) {
        const target=get("corrected-"+key);
        target?.scrollIntoView({block:"nearest"});
        if(!readonly) target?.focus({preventScroll:true});
      }
      if(zoomed&&row.region) {
        const [x,y,w,h]=row.region;
        const area=graphic.parentElement;
        area.scrollLeft=graphic.offsetWidth*(x+w/2)-area.clientWidth/2;
        area.scrollTop=graphic.offsetHeight*(y+h/2)-area.clientHeight/2;
      }
    }
    function viewer(card) {
      const image=el("img");
      image.alt=card.record.source.name+" 机械图";
      image.draggable=false;
      rect=el("span",undefined,"b3-region");
      graphic=box("b3-graphic",image,rect);
      const paper=box("b3-paper",graphic);
      if(card.image) {
        const url=objectURL(card.image);
        urls.push(url);
        if(card.image.ratio) {
          image.classList.add("b3-vector");
          image.style.setProperty("--sheet-ratio",String(card.image.ratio));
        }
        image.src=url;
        // Ignore a stale viewer after changing tabs. Never approve an unreadable picture.
        if(!readonly) {
          const decoded=image.decode().then(()=>true,()=>false);
          card.viewCheck=decoded;
          decoded.then(ok=>{
            if(!ok&&image.isConnected&&dialog.open&&card.viewCheck===decoded)
              message("图片无法显示，请重新导出 PNG、JPG 或另选一页。",true);
          });
        }
      } else {
        graphic.hidden=true;
        paper.append(box("b3-no-image",el("strong",card.imported?"尺寸记录":"手工量测卡"),
          el("p","每项尺寸请标明出处。可写图号、表格行号或量具记录编号。"),
          el("p","选择本机 PNG、JPG 或 PDF 可直接在原图上框选依据。")));
      }
      const zoom=button("放大",()=>{
        zoomed=!zoomed;
        paper.classList.toggle("b3-zoom",zoomed);
        zoom.textContent=zoomed?"适应":"放大";
        locate(key);
      },"zoom","link");
      const draw=button("框选标注",()=>{
        marking=!marking;
        draw.setAttribute("aria-pressed",String(marking));
        draw.textContent=marking?"拖动框选":"框选标注";
        graphic.classList.toggle("b3-drag",marking);
      },"mark");
      if(!card.image) zoom.hidden=draw.hidden=true;
      if(readonly) draw.hidden=true;
      let start;
      const relative=e=>{
        const r=graphic.getBoundingClientRect();
        const clamp=x=>Math.min(1,Math.max(0,x));
        return [clamp((e.clientX-r.left)/r.width),clamp((e.clientY-r.top)/r.height)];
      };
      const region=e=>{
        const [x,y]=relative(e),[a,b]=start;
        return [Math.min(a,x),Math.min(b,y),Math.abs(a-x),Math.abs(b-y)].map(n=>+n.toFixed(6));
      };
      graphic.onpointerdown=e=>{
        if(!marking||readonly||e.button!==0) return;
        start=relative(e);
        graphic.setPointerCapture(e.pointerId);
        e.preventDefault();
      };
      graphic.onpointermove=e=>{if(start) markArea(region(e));};
      graphic.onpointercancel=()=>{start=null;locate(key);};
      graphic.onpointerup=e=>{
        if(!start) return;
        const r=region(e);
        start=null;
        if(r[2]>.004&&r[3]>.004) {
          current().fields[key].region=r;
          dirty(key);
          draw.click();
        }
        locate(key);
      };
      sourceTitle=el("span");
      activeField=el("b");
      srcAnnotation=input("原标注位置","","annotation");
      srcAnnotation.placeholder="图号、标注编号或量测记录";
      sourceUnit=input("字段单位","","field-unit");
      srcAnnotation.oninput=()=>{current().fields[key].annotation=srcAnnotation.value;dirty(key);};
      sourceUnit.oninput=()=>{current().fields[key].unit=sourceUnit.value;dirty(key);};
      if(readonly) srcAnnotation.readOnly=sourceUnit.readOnly=true;
      const tools=box("b3-focus",activeField,sourceTitle,zoom,draw);
      const locateRow=box("b3-location",field("标注位置或补测依据",srcAnnotation),field("字段单位",sourceUnit));
      return box("b3-drawing",paper,tools,locateRow);
    }

    function invalidateApproval() {
      scope=false;
      if(side==="old") {
        cards.old.identified=false;
        if(get("assigned")) get("assigned").checked=false;
      }
      if(get("scope")) get("scope").checked=false;
      const c=current();
      c.confirmed=c.pattern.confirmed=false;
      if(get("verify")) get("verify").checked=false;
      if(get("pattern-check")) get("pattern-check").checked=false;
      counts();
    }
    function dirty(name) {
      if(readonly) return;
      const record=current();
      if(name&&record.fields[name]) {
        const row=record.fields[name];
        row.confirmed=false;
        get("check-"+name).checked=false;
        get("mm-"+name).textContent=mm(row,record.unit);
      }
      invalidateApproval();
    }
    function counts() {
      readingWarnings();
      for(const k of ["old","new"]) {
        const r=cards[k].record;
        const count=Object.values(r.fields).filter(item=>item.confirmed).length;
        const complete=r.confirmed&&r.pattern.confirmed&&count===Object.keys(draft.b3.fields).length;
        const label=get("tab-"+k);
        if(!label) continue;
        label.textContent=names[k]+"　"+(r.model||"未选定")+"　"+(complete?"✓":count+"/9");
        label.dataset.done=String(complete);
      }
      if(get("next")) get("next").textContent=side==="old"?"核对替换件 →":"预览对齐与改动";
    }
    function readingWarnings() {
      const root=get("reading-warnings");
      if(!root) return;
      root.replaceChildren();
      const r=current(),keys=Object.keys(draft.b3.fields);
      const warning=(msg,fields)=>{
        const line=box("b3-anomaly",el("span",msg));
        for(const field of fields) {
          const code=draft.b3.fields[field].code;
          const focus=button(code,()=>locate(field,true),null,"link");
          focus.dataset.inspect=code;
          focus.title="核对"+draft.b3.fields[field].title;
          line.append(focus);
        }
        root.append(line);
      };
      const v=Object.fromEntries(keys.map(k=>[k,length(r.fields[k],r.unit)]));
      const complete=(...names)=>names.every(k=>v[k]!=null);
      const missing=keys.filter(k=>v[k]==null);
      if(missing.length&&(cards[side].vision||cards[side].imported||r.source.kind==="synthetic"))
        warning("缺值或单位未核对，请查原图。空白不按零处理。",missing);
      if(complete("center_z","mouth_height")&&v.center_z<v.mouth_height/2-1e-7)
        warning("插口下沿低于安装面，请核对中心高度和开槽。",["center_z","mouth_height"]);
      if(complete("center_z","mouth_height","body_z")&&v.center_z+v.mouth_height/2>v.body_z+1e-7)
        warning("上沿 Z + H/2 为 "+fmt(v.center_z+v.mouth_height/2)+" mm，超过本体 T "+fmt(v.body_z)+" mm。",["center_z","mouth_height","body_z"]);
      if(complete("mouth_width","offset","body_y")&&v.mouth_width+2*Math.abs(v.offset)>v.body_y+1e-7)
        warning("插口超出本体宽度，请核对宽度、偏移和基准。",["mouth_width","offset","body_y"]);
      root.hidden=!root.childElementCount;
    }
    function rowsTable(record) {
      const table=el("table",undefined,"b3-dims");
      const titles=el("tr");
      for(const h of ["尺寸","原值","校正","± 公差","换算 mm","核对"]) titles.append(el("th",h));
      table.append(add(el("thead"),titles));
      const body=el("tbody");
      for(const [k,def] of Object.entries(draft.b3.fields)) {
        const state=record.fields[k],r=el("tr");
        r.dataset.field=k;
        const locateRow=()=>locate(k);
        r.addEventListener("focusin",locateRow);
        r.addEventListener("click",locateRow);
        const b=button("",()=>locate(k),"field-"+k);
        b.title=def.title+" · "+def.label;
        const name=def.title.split("（")[0];
        b.append(el("b",def.code),el("span",name));
        r.append(add(el("td"),b));
        for(const [kind,text] of [["raw","原值"],["corrected","校正"],["tolerance","公差"]]) {
          const i=input(name+text,state[kind],kind+"-"+k);
          i.inputMode="decimal";
          i.readOnly=readonly||(kind==="raw"&&state.method!=="manual");
          i.placeholder=kind==="corrected"?"—":"待核";
          i.oninput=()=>{state[kind]=i.value===""?null:i.value;dirty(k);};
          r.append(add(el("td"),i));
        }
        const converted=el("td",mm(state,record.unit));
        converted.id="b3-mm-"+k;
        const yes=input(name+"已核对",state.confirmed,"check-"+k,"checkbox");
        yes.disabled=readonly;
        yes.onchange=()=>{
          state.confirmed=yes.checked;
          if(!yes.checked) invalidateApproval();
          counts();
        };
        r.append(converted,add(el("td"),yes));
        body.append(r);
      }
      table.append(body);
      return table;
    }
    function identity(record) {
      const model=input("选用型号",record.model,"model"),drawing=input("图纸型号",record.drawing_model,"drawing-model");
      model.placeholder="请输入选用型号";
      drawing.placeholder="核对图号";
      const unit=input("全图单位",record.unit,"unit");
      unit.placeholder="mm / mil / in";
      if(readonly) model.readOnly=drawing.readOnly=unit.readOnly=true;
      model.oninput=()=>{record.model=model.value;invalidateApproval();};
      drawing.oninput=()=>{record.drawing_model=drawing.value;invalidateApproval();};
      unit.oninput=()=>{
        const prior=record.unit;
        record.unit=unit.value;
        for(const [k,row] of Object.entries(record.fields)) {
          if(!row.unit||row.unit===prior) row.unit=unit.value;
          dirty(k);
        }
        locate(key);
      };
      const result=box("b3-identity",field("选用型号",model),field("图纸型号",drawing),field("全图单位",unit));
      if(record.source.kind==="manual"&&!cards[side].imported&&!readonly) {
        const name=input("量测记录名称",record.source.name,"source-name");
        const page=input("记录页码",record.source.page,"source-page","number");
        name.oninput=()=>{record.source.name=name.value;invalidateApproval();};
        page.oninput=()=>{record.source.page=page.valueAsNumber;invalidateApproval();};
        result.prepend(field("量测记录名称",name),field("页码",page));
      }
      return result;
    }
    function sourceLog(card) {
      const source=card.record.source;
      const detail=el("details",undefined,"b3-log");
      detail.append(el("summary","来源、原始识别与摘要"),
        el("p",source.name+"　P."+source.page),el("p","文件　"+(source.sha256||"手录")),
        el("p","图像　"+(source.image_sha256||"无")));
      if(card.json_sha256) detail.append(el("p","导入　"+card.json_sha256));
      if(card.vision) {
        detail.append(el("p","本机 Qwen3-VL　"+fmt(card.vision.total_seconds,1)+" s"),
          el("pre",JSON.stringify(card.vision.values,null,2)),
          el("p","模型　"+card.vision.model_sha256),el("p","视觉投影　"+card.vision.projector_sha256));
      }
      return detail;
    }

    function patternView(record) {
      const p=record.pattern;
      const detail=el("details",undefined,"b3-pattern");
      detail.id="b3-pattern";
      const missing=!p.pads?.length;
      detail.open=missing;
      detail.append(el("summary","安装方式与焊盘　"+(p.name||"待补录")+" · "+(p.pads?.length||0)+" 个"));
      if(!readonly) {
        const load=button("引用合成 BF-6P 焊盘表",()=>{
          record.pattern=structuredClone(draft.b3.pattern);
          patternError="";
          invalidateApproval();
          sheet();
          get("pattern").open=true;
          get("pattern").scrollIntoView({block:"nearest"});
        },"use-pattern","link");
        detail.append(el("p","仅对照同一套演示图使用。其他器件请填入独立的焊盘表。","caution"),load);
      }
      const line=x=>Array.isArray(x)?(x.join("、")||"无"):"待核对";
      const facts=box("b3-pattern-summary",el("p",p.evidence||"未填封装依据"),
        el("p","安装 "+(p.mount||"待核")+" · 基准 "+(p.datum||"待核")+" · 朝向 "+(p.face||"待核")),
        el("p","屏蔽脚 "+line(p.shields)+"　定位孔 "+line(p.locators)+"　开槽 "+line(p.slots)));
      const text=el("textarea");
      text.rows=7;
      text.id="b3-pads";
      text.readOnly=readonly;
      text.spellcheck=false;
      text.value=JSON.stringify(p,(k,v)=>k==="confirmed"?undefined:v,2);
      text.oninput=()=>{
        invalidateApproval();
        try {
          const parsed=JSON.parse(text.value);
          if(!parsed||!Array.isArray(parsed.pads)) throw new Error();
          record.pattern={...parsed,confirmed:false};
          patternError="";
          facts.textContent="请核对修改后的独立焊盘表，预览时将与磁盘焊盘逐项比对。";
        } catch {
          patternError="请先修正焊盘表 JSON。";
          facts.textContent=patternError;
        }
      };
      const table=el("table",undefined,"b3-landtable");
      const head=el("tr");
      for(const h of ["编号","功能","X","Y","宽","高","层","形状"]) head.append(el("th",h));
      table.append(head);
      for(const pad of p.pads||[]) {
        if(!pad) continue;
        const row=el("tr");
        for(const k of ["number","function","x","y","width","height","layer","shape"]) row.append(el("td",pad[k]??"—"));
        table.append(row);
      }
      const extra=add(el("details"),el("summary",readonly?"已保存的焊盘表":"编辑焊盘表 JSON · mm"),text);
      extra.open=missing;
      detail.append(facts,table,extra);
      return detail;
    }
    function attest(record) {
      const checkPattern=check("pattern-check","我已核对安装面、基准、焊盘表、屏蔽脚、定位孔和开槽",record.pattern.confirmed,value=>{
        record.pattern.confirmed=value;
        if(!value) invalidateApproval();
        counts();
      });
      allFields=check("verify","我已逐项核对该型号、来源与上表 9 项读数",record.confirmed,value=>{
        record.confirmed=value;
        for(const [k,r] of Object.entries(record.fields)) {
          r.confirmed=value;
          get("check-"+k).checked=value;
        }
        if(!value) invalidateApproval();
        counts();
      });
      return box("b3-attest",checkPattern,allFields);
    }
    function identifyOld(card) {
      const evidence=input("旧件料号依据",card.assignment||"","assignment");
      evidence.placeholder="实物标识、采购记录或 BOM 的具体行号";
      evidence.maxLength=240;
      evidence.oninput=()=>{card.assignment=evidence.value;invalidateApproval();};
      const linked=check("assigned","我确认此原板 "+ref+" 的旧料与上方旧件记录一致",card.identified,value=>{
        card.identified=value;
        if(!value) invalidateApproval();
      });
      return box("b3-attest",el("p","原板未标型号。请用独立旧料依据确认关联。","caution"),evidence,linked);
    }
    function switchSide(k) {
      if(patternError) return message(patternError,true);
      side=k;
      message();
      sheet();
    }
    function sheet() {
      revoke();
      marking=zoomed=false;
      const card=cards[side],record=card.record;
      head("核对接口资料",readonly?"冻结原件与替换件":"01　图纸与尺寸　 /　 02　原壳对齐");
      const tabs=box("b3-tabs");
      for(const k of ["old","new"]) {
        const b=button(names[k],()=>switchSide(k),"tab-"+k);
        b.setAttribute("aria-pressed",String(side===k));
        tabs.append(b);
      }
      const left=box("b3-left",tabs);
      if(!readonly) left.append(toolbar());
      left.append(sourceCaption(card),viewer(card));
      const right=box("b3-right",identity(record));
      if(side==="old"&&!readonly&&!draft.board.parts.find(p=>p.ref===ref)?.value)
        right.append(identifyOld(card));
      const warnings=box("b3-anomalies");
      warnings.id="b3-reading-warnings";
      warnings.setAttribute("aria-live","polite");
      right.append(warnings);
      right.append(rowsTable(record));
      const extras=box("b3-extra");
      if(!readonly&&record.source.kind==="drawing"&&card.table_layout) {
        extras.append(button("按 BF 合成图定位 9 项标注",()=>{
          for(const [k,row] of Object.entries(record.fields)) {
            row.region=draft.b3.regions[k];
            row.annotation=draft.b3.fields[k].code+" / 合成图标注格";
            dirty(k);
          }
          locate(key);
        },"map","link"));
      }
      if(!readonly&&record.source.kind==="drawing"&&card.image&&!card.table_layout)
        extras.append(el("p","请逐项框选标注或写明图号与位置。","hint"));
      if(!readonly&&record.source.kind==="manual") {
        extras.append(button("采用 W、H 等字母为本记录的标注编号",()=>{
          for(const [k,row] of Object.entries(record.fields)) {
            row.annotation=draft.b3.fields[k].code+" / 手工量测";
            dirty(k);
          }
          locate(key);
        },"map","link"));
      }
      extras.append(sourceLog(card));
      right.append(extras,patternView(record));
      if(!readonly) right.append(attest(record));
      main.className="b3-main b3-sheet";
      main.replaceChildren(left,right);
      footer.replaceChildren();
      if(readonly) {
        footer.append(el("span","本页只读，保留核定数值与原图。"),button("返回三态叠图",compare,"back-views","primary"));
      } else {
        const statement=check("scope","保留原壳及其他器件，只允许 "+ref+" 换型和必要的直连走线",scope,v=>{scope=v;});
        const nav=button("",()=>{
          if(patternError) return message(patternError,true);
          if(side==="old") switchSide("new"); else preview();
        },"next","primary");
        footer.append(statement,nav);
      }
      counts();
      locate(key);
    }
    async function preview() {
      await task("正在核对原壳、焊盘和局部改线范围",async()=>{
        const current=++version;
        await fileCheck();
        if(version!==current||!dialog.open) return;
        const marker={draft:draft.id,request_id:crypto.randomUUID().replaceAll("-","")};
        const data={...options,...marker,ref,approve_scope:scope};
        if(cards.old.identified&&cards.old.assignment?.trim()) data.original_assignment={
          base_hash:draft.base_hash,ref,model:cards.old.record.model,evidence:cards.old.assignment,confirmed:true,
        };
        for(const k of ["old","new"]) data[k]={token:cards[k].token,record:cards[k].record};
        pending=marker;
        try {
          const response=await api("b3-plan",data);
          if(pending!==marker||version!==current||!dialog.open) {
            if(response.id) await api("discard",{id:response.id});
            return;
          }
          plan=response;
          compare();
        } catch(e) {
          if(pending===marker) {
            plan=null;
            await api("discard",marker).catch(()=>{});
            throw e;
          }
        } finally {
          if(pending===marker) pending=null;
        }
      });
    }
    function goToField(k,name) {
      side=k;
      key=draft.b3.fields[name]?name:"offset";
      discard();
      sheet();
      if(name==="pattern") {
        get("pattern").open=true;
        get("pattern").scrollIntoView({block:"nearest"});
      } else if(name==="model") get("model").focus();
      else if(name==="assignment") get("assignment")?.focus();
      else if(name==="scope") get("scope")?.focus();
      else locate(key,true);
    }

    function showTravel(container,info) {
      const scope=info.scope,cap=scope.max_shift_mm;
      // Show the exact limit even when it has finer precision than the
      // dimension table. A missing old field does not mean unlimited travel.
      const millimetres=value=>Number.isFinite(value)&&Number(value.toFixed(3))===value
        ?value.toFixed(3):String(value);
      const terms=(scope.basis||[]).filter(x=>x.action==="shift"&&x.subject===info.ref);
      const deferred=terms.some(x=>x.effect==="pending");
      const constraints=terms.filter(x=>x.effect==="limit"||x.value===0);
      const limit=deferred?"位移上限待核":cap===undefined?"旧档未记录位移上限":
        cap===null?"原话未指定限移值":"位移上限 "+millimetres(cap)+" mm"+(cap===0?" · 只可原位":"");
      const evidence=[...new Set(constraints.map(x=>"「"+x.text+"」"))].join("、");
      const source=el("p",limit+(evidence?"　原话 "+evidence:""),deferred?"caution":"");
      source.id="b3-travel-limit";
      container.append(source);
      if(!readonly) return;
      const raw=measured?.pcb_displacement;
      if(!raw || !Number.isFinite(measured.travel_mm)) {
        container.append(el("p","缺少 PCB 位移回读记录，请从原板重新比选。","caution"));
        return;
      }
      const value=el("p","PCB 回读位移 "+millimetres(measured.travel_mm)+" mm　·　其余 "+
        raw.unchanged_other_components+" 件位姿未变",measured.passed?"pv-ok":"caution");
      value.id="b3-travel-measured";
      container.append(value);
      const axes=position=>["x","y"].map(k=>position[k]).join(", ");
      container.append(add(el("details",undefined,"b3-trace"),el("summary","查看 PCB 原始坐标"),
        el("p","原位　("+axes(raw.origin)+") mil"),
        el("p","回读　("+axes(raw.destination)+") mil"),
        el("p","每 mil 为 "+raw.mm_per_mil+" mm，按未舍入坐标核对二维位移。")));
    }

    function compare() {
      revoke();
      const info=plan.replacement,old=info.old.record,next=info.new.record;
      head("原壳对齐",readonly?"已生成候选 · 原始资料只读":"01　图纸与尺寸　 /　 02　原壳对齐");
      const ready=!!plan.id,route=info.routing_preview;
      const fieldsDone=info.old.issues.length+info.new.issues.length===0&&
        !info.issues.some(row=>row.kind==="review"&&row.field!=="scope");
      const restricted=info.scope.preview_only&&info.outcome==="review"&&info.routing_preview;
      const fits=info.states[info.selected]?.ok;
      const status=box("b3-status",el("b",old.model+" → "+next.model),
        el("strong",restricted?"仅评估":outcomes[info.outcome],ready?"pv-ok":"pv-negative"),
        el("span",fieldsDone?"资料已核对":"资料待确认"),
        el("span",fits?"数字几何符合":fits===false?"数字几何超限":"数字几何待算",fits?"pv-ok":""),
        el("span",measured?.passed?"工程回读通过":"工程尚未生成",measured?.passed?"pv-ok":""),el("span","实物待试装","caution"));
      const root=el("div");
      const pv=window.BoardFitPortViews(root,info,{onSource:goToField,measured});
      const errors=box("b3-issues");
      for(const item of info.issues) {
        const row=box("b3-issue");
        const where=button(item.source+" · 第 "+item.page+" 页",()=>goToField(item.record,item.field),null,"link");
        if(item.direction) {
          const locateButton=button(item.message,()=>{
            pv.select(item.record==="old"?"original":info.selected,item.direction);
            pv.readout.scrollIntoView({block:"nearest"});
          });
          locateButton.dataset.direction=item.direction;
          row.append(locateButton);
        } else row.append(el("span",item.message));
        row.append(where);
        errors.append(row);
      }
      errors.hidden=!info.issues.length;
      const d=info.delta_mm;
      const change=box("b3-change",el("h3","改动范围"),
        el("p",d?ref+" 封装原点　ΔX "+signed(d[0])+"　ΔY "+signed(d[1])+" mm　·　其余器件固定":"未取得可用的补偿位姿"),
        el("p",plan.must_not_change.join("、")+"保持原样。"),
        el("p","直连可改　"+(info.scope.allowed.join("、")||"无")+"　·　保护 "+info.scope.protected.length+" 网"));
      showTravel(change,info);
      if(route) change.append(el("p","预演改线　"+(route.changed_nets.join("、")||"无")+"　·　总长 "+fmt(route.track_length_mm)+" mm　·　"+route.via_count+" 个过孔","pv-ok"));
      if(info.original_assignment) change.append(el("p","原板未标型号，旧料经人工核定　"+info.original_assignment.evidence,"caution"));
      const limits=info.conditions||{},sweep=measured?.plug||info.plug;
      const depth=limits.projection_limit_mm==null?"伸出变化暂按原壳单侧装配余量限制。":"伸出变化限值 "+fmt(limits.projection_limit_mm)+" mm。";
      const lower=box("b3-lower",change,box("b3-limits",el("h3","复核边界"),
        el("p","每格为最坏值减装配要求。沿边中心阈值 "+fmt(info.threshold_mm)+" mm。"+depth),
        el("p",plan.pending.at(-1),"caution")));
      if(limits.evidence) lower.lastChild.append(el("p","原壳依据　"+limits.evidence));
      if(sweep?.plug_clearance_verified) lower.lastChild.append(el("p","矩形插头名义扫掠 "+fmt(sweep.sweep_mm)+" mm，最小净距 "+fmt(sweep.plug_min_clearance_mm)+" mm。","pv-ok"));
      const missing=[...info.old.missing_tolerances,...info.new.missing_tolerances];
      if(missing.length) lower.lastChild.append(el("p","缺公差　"+[...new Set(missing)].map(k=>draft.b3.fields[k].code).join("、"),"caution"));
      const trace=add(el("details",undefined,"b3-trace"),el("summary","原板、原壳与核定尺寸摘要"),
        el("p","原板　"+info.source_hash),el("p","本次基准　"+info.base_hash),el("p","原壳　"+info.shell_hash),el("p","尺寸　"+info.records_digest),
        el("p","固定　"+plan.locks.join("、")),el("p","保护网络　"+info.scope.protected.join("、")));
      main.className="b3-main b3-compare";
      main.replaceChildren(status,errors,root,lower,trace);
      main.scrollTop=0;
      footer.replaceChildren(button(readonly?"查看原始标注":"返回核对资料",()=>goToField(side,key),"back"));
      if(readonly) footer.append(el("span","回读列采用工程中的实际位姿。"),button("返回工程评审",close,"finish","primary"));
      else if(ready) {
        footer.append(el("span","写入独立工程副本，随后可拒绝、接受或回滚。"),
          button("确认生成换型副本",()=>task("正在核对文件摘要",async()=>{
            const result=plan;
            await fileCheck();
            if(plan!==result||!result?.id||!dialog.open) return;
            plan=null;
            dialog.close();
            submit(result);
          }),"confirm","primary"));
      } else if(restricted) footer.append(el("span","已按文字限定为只读预览。"),
        button("关闭并修改文字",close,"revise","primary"));
      else footer.append(el("span","未授权写入。请核对上方问题。","pv-negative"),
        button("定位首项问题",()=>goToField(info.issues[0]?.record||"new",info.issues[0]?.field),"fix","primary"));
    }

    return {
      async edit(active,target,form,next) {
        readonly=false;
        measured=null;
        if(active.id!==draft?.id||ref!==target) {
          draft=active;ref=target;
          const part=draft.board.parts.find(p=>p.ref===target);
          const old=Object.entries(draft.b3.examples).find(([,m])=>m===part?.value)?.[0];
          cards={};
          try {
            cards.old=await getCard(old||"manual","old");
            cards.new=await getCard(!old?"manual":old==="shift"?"tall":"shift","new");
          } catch(e) {draft=null;throw e;}
          side="old";key="offset";scope=false;patternError="";
        }
        if(JSON.stringify(options)!==JSON.stringify(form)) scope=false;
        options=form;submit=next;plan=null;
        sheet();show();
      },
      async frozen(run,row) {
        const frozen=await api("b3-frozen",{id:run.id});
        readonly=true;cards=frozen;measured=row.exchange;plan=run.plan;
        const info=plan.replacement;
        draft={b3:{fields:Object.fromEntries(info.new.rows.map(v=>[v.key,{title:v.label,code:v.code,label:v.annotation}]))}};
        ref=info.ref;side="new";key="offset";patternError="";
        compare();show();
      },
      dispose(){
        discard();
        window.removeEventListener("pagehide",exitPreview);
        window.removeEventListener("pageshow",restorePreview);
        revoke();dialog.remove();cards={};
      },
    };
  };
})();
