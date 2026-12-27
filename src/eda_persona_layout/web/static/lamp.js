import "/copper.js";
import "/approval_evidence.js";
import { choiceEvidence, showDrawing, showPart } from "/lamp_drawing.js";

const $ = name => document.getElementById("lamp-" + name);
const narrow = matchMedia("(max-width:880px)");
const input = $("text");
const fields = {
  timing_r: $("timing-r"), timing_c: $("timing-c"), emitter: $("emitter"),
  program: $("program"), indicator_series: $("indicator")
};
const source = {explicit:"原话", default:"默认", selection:"样板选项", physical:"实物资料"};
const stateLabel = {pass:"通过", conflict:"冲突", not_run:"未执行", missing:"缺证"};
const channels = {logical:"逻辑网表", schematic:"原理图", pcb:"PCB", bom:"BOM"};
const views = {pcb:"PCB", sheet:"原理图", pads:"实体焊盘", bom:"BOM"};
const actions = {main_count:"主灯", indicator_count:"充电指示", battery:"电池"};
let session, epoch = 0, plan, data, example, history = [], light = "single_red";
let readonly = false;
let rows = [], selected, ref, net, pad, view = "pcb", zoom = false, expanded = false, working = false;
const node = (tag, text, cls) => {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
};
function button(text, click, cls) {
  const el = node("button", text, cls);
  el.type = "button";
  el.addEventListener("click", click);
  return el;
}
function pressed(el, active) { el.setAttribute("aria-pressed", String(!!active)); }
function status(title, messages=[], tone="") {
  $("status").dataset.tone = tone;
  $("status").replaceChildren(node("strong", title), ...messages.filter(Boolean).map(s => node("p",s)));
}
function display(key, value) {
  if (value == null) return "待核";
  if (key === "light" || key === "main_count") {
    if (value === "single_red") return "1 颗";
    if (value === "ring8_red") return "8 颗";
  }
  if (value === "protected_1S") return "1S";
  if (key === "main_branches" || key === "cc_paths") return value+" 路";
  if (["usb_port","cell_port","power_switch"].includes(key)) return value+" 个";
  if (["TLC555","TP4056","BCV47"].includes(key)) return value+" 颗";
  if (key === "indicator_series") return value === "R_LED" ? "先电阻" : value === "LED_R" ? "先灯" : value;
  if (["main_count", "indicator_count", "led_total"].includes(key)) return value + " 颗";
  if (["program","timing_r","emitter"].includes(key) || /^R\d+$/.test(key)) {
    return /[ΩΩ]$/.test(value) ? value : value+"Ω";
  }
  return String(value);
}
async function api(action, payload) {
  let response, body;
  try {
    response = await fetch("/api/boardfit/lamp-"+action, {
      method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify(payload), cache:"no-store", keepalive:action === "discard"
    });
    body = await response.json();
  } catch {
    throw new Error("本机服务未响应。若已确认生成，请先查看已存副本，避免重复生成。");
  }
  if (!response.ok) throw new Error(body.error || "本次请求未完成，请重新核对。");
  return body;
}
function inputs() {
  const choice = {light};
  for (const [k, el] of Object.entries(fields)) choice[k] = el.value;
  return {session, seq:epoch, text:input.value, choice};
}
function labels() {
  pressed($("single"), light === "single_red");
  pressed($("ring"), light === "ring8_red");
  $("values").textContent = [
    ...Object.keys(fields).map(k => display(k,fields[k].value))
  ].join(" · ");
}
function fill(text, choice) {
  input.value = text;
  light = choice.light;
  for (const [key, el] of Object.entries(fields)) el.value = choice[key];
  labels();
}
function clearPlan() {
  plan = null;
  $("agree").checked = false;
  $("confirm").disabled = true;
  $("gate").hidden = true;
}
function busy(active) {
  working = active;
  $("check").disabled = active;
  $("reopen").disabled = active;
  $("check").textContent = active ? "处理中…" : "核对方案";
}
function clearResult() {
  clearPlan();
  data = selected = ref = net = pad = null;
  rows = [];
  zoom = false;
  view = "pcb";
  $("review").hidden = $("copy").hidden = $("locator").hidden = $("back").hidden = true;
  $("focus-title").textContent = "核对依据";
  $("proof").replaceChildren(node("p","核对后可以查看原句位置、样板接线和实物资料的缺口。","lamp-note"));
  for (const k of ["rows","board","physical","part","quick","file-list","ref","authorization"]) $(k).replaceChildren();
  $("files").open = false;
  $("origin").hidden = true;
  $("origin").replaceChildren();
}
function invalidate(reason="输入已变化，原结论和确认已失效。") {
  if (!session) return;
  const notify = !!(working || plan || data);
  const seq = ++epoch;
  clearResult();
  busy(false);
  labels();
  status(reason, ["核对当前原话与样板后，再决定是否保存。"]);
  // Discard is tied to the input sequence, even if the preview response has
  // not arrived. A delayed discard can never invalidate a newer check.
  if (notify) api("discard",{session,seq}).catch(err => {
    if (epoch === seq) status("无法确认撤销结果", [err.message], "bad");
  });
}
function leave() {
  if (readonly || !session || !(working || plan)) return;
  const seq = ++epoch;
  clearPlan();
  api("discard",{session,seq}).catch(()=>{});
}
window.addEventListener("pagehide",leave);
window.addEventListener("pageshow",e=>{ if (e.persisted) location.reload(); });

async function check() {
  if (!session || working || !input.reportValidity()) return;
  const seq = ++epoch;
  clearResult();
  busy(true);
  status("正在核对原话和样板",["只读分析，不生成工程。"],"busy");
  try {
    const query = inputs();
    const result = await api("check",query);
    if (seq !== epoch) return;
    present(result);
    if (result.ready) {
      plan = {...query, id:result.id, approval_digest:result.approval_digest};
      $("gate").hidden = false;
      status("方案符合当前要求，等待确认", ["未写盘。确认后将在本机创建一个新目录，原有工程保持不变。"],"ok");
    } else {
      const issues = [...new Set(result.review.problems.map(p=>p.message))];
      status("未生成工程", issues, "bad");
    }
  } catch (err) {
    if (seq === epoch) status("核对未完成", [err.message], "bad");
  } finally {
    if (epoch === seq) busy(false);
  }
}
async function confirmCopy() {
  if (!plan || working || !$("agree").checked) return;
  const current = inputs();
  if (current.seq !== plan.seq || current.text !== plan.text ||
      JSON.stringify(current.choice) !== JSON.stringify(plan.choice)) return invalidate();
  const seq = epoch;
  const body = {...plan, confirmed:true};
  clearPlan();
  busy(true);
  status("正在私有目录生成并复验",["原理图、PCB、BOM 和需求全部核对后才会保存。"],"busy");
  try {
    const result = await api("confirm",body);
    if (seq !== epoch) return;
    history.unshift({id:result.copy.id, modified:result.copy.created});
    present(result);
    status("新副本已生成，盘上核对通过", [physicalSummary(result.review.physical)],"ok");
  } catch (err) {
    if (seq === epoch) {
      clearResult();
      status("未取得有效的生成回执", [err.message, "确认已失效。请先检查已存副本，再核对方案。"], "bad");
    }
  } finally {
    if (epoch === seq) busy(false);
  }
}
async function readCopy(id) {
  const seq = ++epoch;
  clearResult();
  busy(true);
  status("正在从盘上重读", ["重新核对原话摘要、原理图导线、焊盘网络与 BOM。"], "busy");
  try {
    const result = await api("read",readonly ? {session} : {session,seq,copy:id});
    if (seq !== epoch) return;
    if(readonly) showOrigin(result);
    else fill(result.requirements.text,result.choice);
    present(result);
    status("已从盘上重新打开，逐项核对通过", [physicalSummary(result.review.physical)],"ok");
  } catch (err) {
    if (seq !== epoch) return;
    clearResult();
    status("副本复验未通过", [err.message, "保留盘上原件，查清差异后重新生成独立副本。"], "bad");
    if (readonly) {
      $("status").append(button("重新核对",()=>readCopy(),"link"));
      $("proof").replaceChildren(node("p","本次没有可核实的图纸或 BOM，不显示旧结论。","lamp-note"));
    }
  } finally {
    if (epoch === seq) busy(false);
  }
}
function showOrigin(result) {
  const box=$("origin"), p=result.provenance;
  const method=({modules:"模块组装",terminals:"逐脚选网",reference:"工作台样板",mock:"离线规则",direct:"直接生成"})[p.method];
  const provenance=p.local_evidence ? "本机推理记录已核对" :
    ({rules:"纯规则",synthetic:"模拟答复",direct_unattested:"未核实推理来源"})[p.source] || "缺少完整回复凭据";
  const facts=node("details");
  const calls=p.response_hashes.length;
  const duration=p.request_seconds.reduce((total,n)=>total+n,0).toFixed(3);
  const stats=calls ? calls+" 次"+(p.source==="synthetic"?"模拟":"")+"回复 · "+duration+" 秒" : "生成来源";
  facts.append(node("summary",stats+" · 查看依据"));
  if (p.program) facts.append(node("div","由程序完成的部分包括"+p.program+"。"));
  if (p.terminal_review) facts.append(node("div","端子复查有独立记录，本页展示最终方案。"));
  if (p.critic_advice) facts.append(node("div","可选评语仅核对记录，不参与确定性判定。"));
  function checksum(label,hash) {
    const item=node("div",label);
    item.append(node("code",hash));
    facts.append(item);
  }
  if(p.local_evidence) checksum("权重 SHA-256",p.weight_sha256);
  p.response_hashes.forEach((hash,i)=>checksum("第 "+(i+1)+" 次回复 SHA-256",hash));
  if (p.selection_sha256) checksum("选项 SHA-256",p.selection_sha256);
  checksum("需求版本",result.requirements.revision);
  checksum("最终拓扑 SHA-256",result.topology_sha256);
  box.replaceChildren(node("strong",method+" · "+provenance));
  if (p.requirements_source==="legacy_original_text") {
    box.append(node("p","旧档 · 使用启动时提供的原话，摘要一致，按现行规则重新核对。"));
  }
  box.append(node("p",result.requirements.text),facts);
  box.hidden=false;
}
function physicalSummary(physical) {
  const c = physical.counts;
  return "接网端点 "+c.logical+" 个，金属焊盘 "+c.pads+" 个。实物仍有 "+c.pending+" 项待核。";
}
// Keep the reviewed engineering evidence intact. Supplement it with the
// unsupported constraints and the separate (never inferred) physical status.
function reviewRows(review) {
  const facts = review.rows;
  const other = review.problems.filter(p=>!facts.some(row=>p.key===row.key));
  const issueNames={
    permission:"写入许可",scope:"样板范围",unsupported:"未覆盖要求",
    wiring:"支路接法",physical:"实物脚位",nominal:"器件数值",cc_paths:"USB-C · CC 支路"
  };
  const pending = other.map((issue,i)=>{
    const permit = issue.key==="permission";
    return {
      key:"issue-"+i, label:issueNames[issue.key] || (/^[RC]\d+$/.test(issue.key)?issue.key+" 标称值":"输入要求"),
      spans:issue.spans || [], source:"explicit", expected:permit?"限制写入":"待澄清",
      choice:permit?"只读分析":"无法核对", status:"conflict", reason:issue.message,
      refs:[], related:[], choice_source:"输入核对"
    };
  });
  const physical=review.physical;
  const row={
    key:"physical", label:"实物封装", spans:[], source:"physical", expected:"脚位与尺寸",
    choice:"合成封装", choice_source:"缺原厂封装资料", refs:["U1","U2"], related:[],
    actual:physical ? physical.counts.pending+" 项待核" : null,
    status:physical ? (physical.status==="conflict" ? "conflict" : "missing") : "not_run",
    reason:physical ? physical.scope : "尚未导出。生成后可查看 U1、U2 的逻辑脚、焊盘和缺少的实物依据。"
  };
  return [...pending,...facts.slice(0,3),row,...facts.slice(3)];
}
function present(result) {
  data = result;
  rows = reviewRows(data.review);
  $("review").hidden = false;
  const permit = data.requirements.permission;
  const proof = window.BoardFitApprovalEvidence(data.requirements.text,permit,{
    held: !permit?.allowed, archived: Boolean(data.copy || readonly)
  });
  $("authorization").replaceChildren(...(proof ? [proof] : []));
  $("back").hidden = !narrow.matches;
  $("rows").replaceChildren();
  if (data.copy) {
    $("copy").hidden = false;
    $("folder").textContent = "副本 "+data.copy.id.slice(0,10)+" · 路径与文件摘要";
    const list = $("file-list");
    list.replaceChildren(node("p",data.copy.path));
    for (const [file, hash] of Object.entries(data.copy.hashes)) {
      const row=node("div",file);
      row.append(node("code",hash));
      list.append(row);
    }
    const choices = Object.keys(data.bom).sort((a,b)=>a.localeCompare(b, "en",{numeric:true}));
    $("ref").replaceChildren(...choices.map(s=>new Option(s,s)));
  }
  for (const row of rows) {
    const btn = button(undefined,()=>chooseRow(row.key,true),"lamp-row");
    btn.dataset.key=row.key;
    const name = node("span");
    name.append(node("strong",row.label));
    const literal = [...row.spans,...(row.role_spans || [])].map(s=>s.text).join(" / ") ||
      (row.source === "default" || row.source === "selection" ? "原话未指定" : row.choice_source);
    name.append(node("small",literal,"excerpt"));
    name.title = literal;
    const req = node("span",display(row.key,row.expected));
    req.append(node("small",source[row.source]));
    const option = node("span",display(row.key,row.choice));
    const origin = choiceEvidence(data,row);
    if(origin) option.append(node("small",origin[0]));
    const disk = node("span",data.copy ? display(row.key,row.actual) : "—");
    req.dataset.name="要求";
    option.dataset.name=$("column").textContent;
    disk.dataset.name="盘上读回";
    const verdict = node("span",row.package_ref && row.status==="pass"?"图纸一致":stateLabel[row.status],"lamp-verdict");
    verdict.dataset.status = row.status;
    btn.append(name,req,option,disk,verdict);
    btn.setAttribute("aria-label",[row.label,"要求 "+req.firstChild?.textContent,option.dataset.name+" "+option.textContent,
      "盘上读回 "+disk.textContent,verdict.textContent].join("，"));
    $("rows").append(btn);
  }
  const previous = data.requirements.history.filter(s=>s.superseded);
  $("replaced").hidden = !previous.length;
  $("replaced").querySelector("div").replaceChildren(
    ...previous.map(s=>node("p",position(s)+" "+s.text,"lamp-note"))
  );
  const conflict=rows.find(r=>r.status==="conflict");
  chooseRow((conflict || rows[0]).key,false);
}
function position(s) { return "第 "+(s.start+1)+" 至 "+s.end+" 字符"; }
function quote(row) {
  const scope = [...row.spans,...(row.role_spans || [])];
  if (!scope.length) return node("p",row.source==="default" ?
    "原话未指定该项，按样板默认值核对。" : "原话未指定数值，按本次选项与库内允许值核对。","lamp-note");
  const characters = Array.from(data.requirements.text);
  const out=node("div"), text=node("div",undefined,"lamp-quote");
  let previous=false, part="";
  characters.forEach((ch,i)=>{
    const hit=scope.some(s=>s.start<=i&&i<s.end);
    if (hit!==previous) { text.append(node(previous?"mark":"span",part)); part=""; }
    previous=hit;
    part+=ch;
  });
  if (part) text.append(node(previous?"mark":"span",part));
  out.append(text,node("p",[...new Set(scope.map(position))].join("、")+" · 原文从 1 开始计数","lamp-note"));
  return out;
}
function showInspector() {
  if (narrow.matches) {
    $("inspector").focus({preventScroll:true});
    $("inspector").scrollIntoView({block:"start"});
  } else $("inspector").scrollTop=0;
}
function chooseRow(key, moved) {
  selected=rows.find(r=>r.key===key);
  ref = selected.refs[0] || selected.related[0] || "D1";
  if (key==="indicator_series" && selected.refs.includes("D2")) ref="D2";
  net=pad=null;
  if (selected.endpoint && data.copy) {
    net=selected.actual;
    const lands=data.review.physical.parts[ref]?.pads || [];
    const hits=lands.filter(p=>p.pin===selected.endpoint.pin && p.net===net);
    if(hits.length===1) pad=hits[0].number;
  }
  view=key==="physical" || selected.package_ref ? "pads":"pcb";
  zoom=expanded=false;
  for (const row of $("rows").children) pressed(row,row.dataset.key===key);
  $("focus-title").textContent=selected.label+" · 核对依据";
  const proof=$("proof"), grid=node("div",undefined,"lamp-proof-grid");
  proof.replaceChildren();
  if(key!=="physical" && (selected.proof || selected.spans.length)) proof.append(quote(selected));
  const origin=choiceEvidence(data,selected);
  if(origin) proof.append(node("p",origin.join(" · "),"lamp-source"));
  proof.append(node("p",selected.reason,"lamp-reason"));
  if(!selected.proof){
    $("locator").hidden=!data.copy;
    if(key==="physical" && data.copy) {
      const c=data.review.physical.counts;
      for(const [label,n] of [["接网端点",c.logical],["金属焊盘",c.pads],["图示未接",c.unconnected],["待核项",c.pending]]) {
        const item=node("div");
        item.append(node("small",label),node("strong",String(n)));
        grid.append(item);
      }
      proof.append(grid,node("p","焊盘图只列工程中确有记录的实体。未见记录的脚位仍需查证。","lamp-note"));
      paintLocator();
    } else {
      proof.append(node("p","没有可交付的盘上证据。原理图、PCB 与 BOM 的独立回读均未执行。","lamp-note"));
    }
    if(moved) showInspector();
    return;
  }
  for (const [name,label] of Object.entries(channels)) {
    const v=selected.proof[name];
    const item=node("div");
    item.append(node("small",label),node("strong",v?display(key,v.value):"未执行"));
    grid.append(item);
  }
  proof.append(grid);
  if (["main_branches","indicator_pair","cc_paths"].includes(key)) branchLinks(proof);
  if (key==="battery") proof.append(node("p",selected.proof.logical.scope,"lamp-note"));
  if (key==="main_count" || key==="indicator_count") {
    const comparison=node("div",undefined,"lamp-comparison");
    for(const row of data.review.rows.filter(r=>r.key==="main_count"||r.key==="indicator_count")){
      const branch=data.copy ? row.proof.pcb : row.proof.logical;
      const part=branch.refs[0];
      if(!part) continue;
      const nets=Object.entries(branch.terminals).filter(([p])=>p.startsWith(part+".")).map(([,n])=>n);
      const target=button(part+" "+actions[row.key],()=>chooseRow(row.key,true));
      target.append(node("small",nets.join(" · ")));
      pressed(target,row.key===key);
      comparison.append(target);
    }
    proof.append(comparison);
  }
  if (!data.copy) {
    paintLogic();
  } else {
    $("locator").hidden=false;
    paintLocator();
  }
  if(moved) showInspector();
}

function branchPaths(facts) {
  if(selected.key==="cc_paths") return (facts.paths || []).map(p=>({
    id:p.net, from:p.port, to:p.resistor, link:p.net, pin:p.pin, ohm:p.ohm, ground:p.to
  }));
  const pairs=selected.key==="main_branches" ? Object.entries(facts.branches || {}) :
    (facts.refs.includes("D2") && facts.refs.includes("R4") ? [["D2","R4"]] : []);
  const entries=Object.entries(facts.terminals);
  const signals=part=>entries.filter(([id])=>id.split(".")[0]===part).map(([,n])=>n);
  const paths=[];
  for (const [from,to] of pairs.sort(([a],[b])=>a.localeCompare(b,"en",{numeric:true}))) {
    const shared=[...new Set(signals(from).filter(n=>n && signals(to).includes(n)))];
    if(shared.length===1) paths.push({id:from,from,to,link:shared[0]});
  }
  return paths;
}
function branchLinks(proof) {
  const facts=data.copy ? selected.proof.pcb : selected.proof.logical;
  if(!facts) return;
  const list=node("div",undefined,"lamp-branches");
  for (const {id,from,to,link,pin,ohm,ground} of branchPaths(facts)) {
    const pair=node("div",undefined,"lamp-pair");
    pair.dataset.branch=id;
    pair.setAttribute("role","group");
    pair.setAttribute("aria-label",from+" 与 "+to+" · "+link);
    for (const name of [from,to]) {
      const label=pin && name===from ? name+"."+pin : name;
      const member=button(label,()=>{
        if(!data.copy) {
          ref=name;
          net=link;
          paintLogic();
          return;
        }
        const lands=data.review.physical.parts[name]?.pads.filter(p=>p.net===link) || [];
        moveTo(name,view,link,lands.length===1?lands[0].number:null);
        if(narrow.matches) $("locator").scrollIntoView({block:"start"});
      });
      member.dataset.member=name;
      member.dataset.signal=link;
      member.setAttribute("aria-label","定位 "+label+" · "+link);
      if(pair.childElementCount) pair.append(node("span",link,"lamp-mono"));
      pair.append(member);
    }
    if(pin) pair.append(node("small",to+" · "+ohm+" Ω → "+ground));
    list.append(pair);
  }
  if(list.childElementCount) proof.append(node("p",data.copy ?
    "点选两端的位号，定位中间的网络。" : "点选位号查看方案端点。中间为两者共用的网络。","lamp-note"),list);
}
function markBranch() {
  for(const member of $("proof").querySelectorAll("button[data-member]")) {
    pressed(member,member.dataset.member===ref && (selected.key!=="cc_paths" || member.dataset.signal===net));
  }
}

function roleName(r) {
  for (const row of data.review.rows) if(actions[row.key] && row.refs.includes(r)) return actions[row.key];
  return ({U1:"充电管理",U2:"定时器",S1:"供电开关",J1:"USB-C 输入",Q1:"主灯驱动"})[r] || "";
}
function paintLogic() {
  markBranch();
  $("locator").hidden = true;
  $("logic")?.remove();
  const logic = node("div");
  logic.id="lamp-logic";
  const evidence=selected.proof.logical;
  const strip=node("div",undefined,"lamp-signal");
  strip.append(node("b",ref));
  for (const [pin,signal] of Object.entries(evidence.terminals)) {
    if(pin.split(".")[0]===ref) strip.append(node("span",pin.split(".")[1]+" · "+signal,"lamp-mono"));
  }
  if (strip.childElementCount===1) strip.append(node("span","未读到关联端点"));
  strip.append(node("small","样板逻辑端点 · 尚无盘上文件"));
  logic.append(strip);
  const tokens=node("div",undefined,"lamp-tokens");
  for (const candidate of [...new Set([...selected.refs,...selected.related])]) {
    const pick=button(candidate,()=>{ref=candidate;paintLogic();});
    pressed(pick,ref===candidate);
    tokens.append(pick);
  }
  logic.append(node("h3","关联器件"),tokens);
  logic.append(node("h3","方案网络"),node("p",evidence.nets.join(" · ") || "无网络记录","lamp-mono"));
  if(evidence.rails?.length) {
    logic.append(node("p",evidence.rails.map(r=>r.ref+" "+r.net+" "+r.nominal_v+" V").join(" · "),"lamp-note"));
  }
  logic.append(node("h3","实物资料"),node("p","焊盘、原理图导线和 BOM 尚未复验。生成后可点选 U1、U2 查看每个端点的依据。","lamp-note"));
  $("proof").append(logic);
}

function moveTo(nextRef, nextView, nextNet, nextPad) {
  if (!data?.copy) return;
  ref=nextRef;
  view=nextView;
  net=nextNet;
  pad=nextPad;
  paintLocator();
}
function showRef(nextRef) {
  moveTo(nextRef,view,null,null);
}
function paintLocator() {
  markBranch();
  $("ref").value=ref;
  const picks=$("quick");
  picks.replaceChildren();
  const names={D1:"主灯",D2:"指示",J2:"电池",U1:"充电",U2:"定时"};
  const more=[...new Set([...selected.refs,...selected.related])].filter(r=>!names[r] && data.bom[r]);
  more.sort((a,b)=>a.localeCompare(b,"en",{numeric:true}));
  const core=node("div",undefined,"lamp-core");
  picks.append(core);
  for (const r of Object.keys(names)) {
    if(!data.bom[r]) continue;
    const jump=button(r+" ",()=>showRef(r));
    jump.append(node("span",names[r]));
    jump.dataset.ref=r;
    pressed(jump,r===ref);
    core.append(jump);
  }
  if(more.length>4) {
    const toggle=button(expanded?"收起关联器件":"另有 "+more.length+" 个关联器件",()=>{
      expanded=!expanded;
      paintLocator();
      $("quick").querySelector("[aria-expanded]").focus({preventScroll:true});
    },"link");
    toggle.setAttribute("aria-expanded",String(expanded));
    picks.append(toggle);
  }
  for (const r of more) {
    if(more.length>4 && !expanded && ref!==r) continue;
    const jump=button(r,()=>showRef(r));
    jump.dataset.ref=r;
    pressed(jump,r===ref);
    picks.append(jump);
  }
  for(const tab of $("tabs").children) pressed(tab,tab.dataset.view===view);
  $("board").dataset.view=view;
  $("physical").hidden=selected.key==="physical";
  $("physical").textContent=physicalSummary(data.review.physical);
  $("viewport").hidden=view==="bom";
  const current={data,ref,net,pad,view,zoom,role:roleName(ref),move:moveTo};
  if(view!=="bom") {
    const message=showDrawing($("board"),current);
    $("board").setAttribute("aria-label",views[view]+" · "+ref+" · "+message);
    $("key").textContent=message;
    $("zoom").hidden=view==="pads";
    pressed($("zoom"),zoom);
    $("zoom").textContent=zoom?"查看整图":"放大选中";
  }
  showPart($("part"),current);
}

function dialog(title, note, entries) {
  $("dialog-title").textContent=title;
  $("dialog-note").textContent=note;
  $("dialog-items").replaceChildren(...entries.map(([name,description,fn])=>{
    const choice=button(name,()=>{$("dialog").close();fn();});
    choice.append(node("small",description));
    return choice;
  }));
  $("dialog").showModal();
}
$("history").addEventListener("click",()=>{
  dialog("已存副本",history.length?
    "选择一份副本将替换当前输入并重新读盘。未确认的计划会失效。":
    "此工作区尚无副本。核对并确认后，可以从这里再次打开。",
    history.map(h=>[new Date(h.modified*1000).toLocaleString("zh-CN"),h.id,()=>readCopy(h.id)]));
});
$("example").addEventListener("click",()=>{
  const base="需要锂电供电的呼吸灯，用 TLC555，带 USB-C 充电。";
  const samples=[
    ["八颗主灯",example],
    ["两节串联锂电池",base+"供电采用两块串联的锂电池。"],
    ["单灯与充电指示",base+"锂电池为1S，主灯要一颗，D2 仅作充电指示。"],
    ["明确电阻与电容",base+"定时电阻用 82 kΩ，定时电容用 22 µF。"],
    ["按引脚核对网络",base+"主灯1颗，J2.1 接 BAT，J2.2 接地，D1.1 接 LEDK，U2.6 接 RAMP。CC1、CC2 各接一只 5.1kΩ 下拉电阻到地。"],
    ["暂不批准写入",base+"仅做分析，不允许把修改落到任何文件。"],
    ["八路均流与封装核对",base+"主灯8颗并联，每颗串一个51Ω均流电阻，D2与R4串联，R1和R2均为5.1kΩ，C1与C2均用10µF。U1封装为ESOP-8，U2采用SOIC-8封装。"],
    ["缺少实物脚位依据",base+"U1 的 EP 接地，U2 第3脚留空。"]
  ];
  dialog("载入示例原话","选择后会替换输入框内的文字，保留当前样板选项，不会确认或写盘。",
    samples.map(([name,text])=>[name,text,()=>{
      input.value=text;invalidate("已载入示例，等待重新核对。");input.focus();
    }]));
});
$("reopen").addEventListener("click",()=>{if(data?.copy)readCopy(data.copy.id);});
$("back").addEventListener("click",()=> {
  const current=$("rows").querySelector('[aria-pressed="true"]');
  if(current) { current.focus({preventScroll:true}); current.scrollIntoView({block:"center"}); }
});
narrow.addEventListener("change",()=>{$("back").hidden=!data||!narrow.matches;});
$("single").addEventListener("click",()=>{if(light!=="single_red"){light="single_red";invalidate();}});
$("ring").addEventListener("click",()=>{if(light!=="ring8_red"){light="ring8_red";invalidate();}});
$("input").addEventListener("submit",e=>{e.preventDefault();check();});
input.addEventListener("input",()=>invalidate());
for (const field of Object.values(fields)) field.addEventListener("change",()=>invalidate());
$("agree").addEventListener("change",()=>{$("confirm").disabled=!plan||!$("agree").checked;});
$("confirm").addEventListener("click",confirmCopy);
$("discard").addEventListener("click",()=>invalidate("已撤销本次确认，没有保存。"));
$("ref").addEventListener("change",e=>showRef(e.target.value));
$("zoom").addEventListener("click",()=>{zoom=!zoom;paintLocator();});
$("tabs").addEventListener("click",e=>{
  const next=e.target.closest("[data-view]")?.dataset.view;
  if(next) moveTo(ref,next,net,pad);
});
async function start() {
  try {
    const config=await api("start",{});
    session=config.session;
    if (config.readonly) {
      readonly=true;
      document.body.classList.add("readonly");
      $("title").textContent="555 工程核对";
      $("intro").textContent="只读查看启动时指定的本机工程。重读不会调用模型或修改文件。";
      $("column").textContent="方案";
      source.selection="方案选项";
      await readCopy();
      return;
    }
    history=config.history;
    example=config.text;
    for(const [k,editor] of Object.entries(fields)) {
      editor.replaceChildren(...config.options[k].map(v=>new Option(display(k,v),v)));
    }
    fill(config.text,config.choice);
    $("fields").disabled=$("example").disabled=$("history").disabled=false;
    await check();
  } catch (err) {
    status("本地样板未载入", [err.message], "bad");
  }
}
start();
