/* Drive the local B3 workbench. Requires an installed Chrome and Playwright.
   Only synthetic fixtures are confirmed. No downloaded runtime, customer files or network. */
"use strict";
const fs=require("node:fs");
const path=require("node:path");
const assert=require("node:assert/strict");
const {once}=require("node:events");
const {spawn}=require("node:child_process");
const {chromium}=require("playwright");
const root=path.resolve(process.argv[2]||"outputs/boardfit-b3/browser");
const captures=path.join(root,"screenshots");
if(fs.existsSync(root)) throw Error("浏览器验收需单独指定新目录");
fs.mkdirSync(captures,{recursive:true});
const env={...process.env,EDA_PERSONA_OFFLINE_ONLY:"1",EDA_PERSONA_CONFIG_DIR:path.join(root,"config"),
  PYTHONUTF8:"1",HF_HUB_OFFLINE:"1",PIP_NO_INDEX:"1",NO_COLOR:"1",NO_PROXY:"localhost,127.0.0.1,::1"};
const python=path.resolve(".venv/Scripts/python.exe");
let server,browser,base,page;
const report={started:new Date().toISOString(),syntheticOnly:true,steps:[],errors:[],external:[],responses:[],status:"running"};
const save=()=>fs.writeFileSync(path.join(root,"browser.json"),JSON.stringify(report,null,2));
function note(action,details={}) {
  const row={at:new Date().toISOString(),action,...details};
  report.steps.push(row);
  console.log(JSON.stringify(row).slice(0,480));
  save();
}
async function launch(port=0) {
  const code=[
    "import _thread,sys",
    "from threading import Thread",
    "from eda_persona_layout.cli import app",
    "def stop():",
    "    sys.stdin.readline()",
    "    _thread.interrupt_main()",
    "Thread(target=stop,daemon=True).start()",
    "sys.argv=['eda-persona','ui','--port',sys.argv[1],'--output-root',sys.argv[2],'--no-browser','--case','B3']",
    "app()",
  ];
  server=spawn(python,["-u","-c",code.join("\n"),String(port),path.join(root,"projects")],{
    windowsHide:true,stdio:["pipe","pipe","pipe"],env});
  server.stderr.on("data",msg=>fs.appendFileSync(path.join(root,"service.log"),msg));
  const [buf]=await Promise.race([once(server.stdout,"data"),once(server,"exit").then(()=>{throw Error("启动服务失败");})]);
  const url=buf.toString().trim();
  assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/\?case=B3$/);
  base=new URL(url).origin;
  note("workbench",{url});
  return Number(new URL(url).port);
}
async function stop() {
  if(!server||server.exitCode!==null) return;
  const ended=once(server,"exit");
  server.stdin.end("stop\n");
  const [exit]=await ended;
  assert.equal(exit,0);
  server=null;
}
async function setup() {
  browser=await chromium.launch({channel:"chrome",headless:true,
    args:["--no-first-run","--disable-background-networking","--disable-component-update",
    "--disable-sync","--disable-extensions","--no-default-browser-check","--disable-domain-reliability",
    "--disable-features=OptimizationHints,MediaRouter","--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"]});
  report.browser=browser.version();
  const context=await browser.newContext({locale:"zh-CN",serviceWorkers:"block",reducedMotion:"reduce",viewport:{width:1440,height:920}});
  await context.route("**/*",route=>{
    const url=new URL(route.request().url());
    if(url.origin===base) return route.continue();
    report.external.push(url.origin);
    return route.abort();
  });
  page=await context.newPage();
  page.setDefaultTimeout(12000);
  page.on("pageerror",e=>report.errors.push(e.message));
  page.on("console",m=>{if(m.type()==="error"&&!m.text().includes("Failed to load resource")) report.errors.push(m.text());});
  page.on("response",res=>{
    const url=new URL(res.url());
    if(url.pathname.startsWith("/api/")) report.responses.push({path:url.pathname,status:res.status()});
  });
  await page.goto(base+"/?case=B3");
}
const loc=s=>page.locator(s);
const click=s=>loc(s).click();
const check=s=>loc(s).check();
const text=s=>loc(s).innerText();
const see=(s,timeout=15000)=>loc(s).waitFor({state:"visible",timeout});
async function capture(name,verify=true) {
  await page.evaluate(()=>document.fonts.ready);
  await page.evaluate(()=>Promise.all([...document.images].filter(i=>i.src).map(i=>i.decode())));
  const layout=await page.evaluate(()=>{
    const nodes=[...document.querySelectorAll("body,main,aside,.b3-desk,.b3-right,.b3-left,.b3-footer,.pv-panel,.b3-row,.pv-metrics button,.b3-dims,.b3-issue")];
    const over=nodes.filter(el=>el.clientWidth&&el.scrollWidth>el.clientWidth+3);
    const diagram=document.querySelector(".b3-graphic img");
    return {width:innerWidth,height:innerHeight,
      overflow:over.map(el=>[el.id||el.className||el.nodeName,el.scrollWidth-el.clientWidth]),
      visibleErrors:[...document.querySelectorAll("#bf-error,.b3-fail")].filter(el=>el.offsetWidth).map(e=>e.textContent),
      image:diagram?.clientWidth?[diagram.clientWidth,diagram.clientHeight]:null};
  });
  await page.screenshot({path:path.join(captures,name+".png"),animations:"disabled"});
  note(name,layout);
  if(verify) {
    assert.deepEqual(layout.visibleErrors,[]);
    assert.deepEqual(layout.overflow,[]);
  }
}
async function respond(action,fn,timeout=30000) {
  const [response]=await Promise.all([
    page.waitForResponse(r=>new URL(r.url()).pathname==="/api/boardfit/"+action,{timeout}),
    fn(),
  ]);
  const data=await response.json();
  assert.equal(response.status(),200,action+" "+(data.error||""));
  return data;
}
async function sign() {
  await check("#b3-pattern-check");
  await check("#b3-verify");
}
async function preset(key) {
  await respond("b3-load",()=>loc("#b3-preset").selectOption(key));
  await page.waitForFunction(key=>document.querySelector("#b3-preset")?.value===key&&
    document.querySelector("#b3-model")?.value===document.querySelector("#b3-preset")?.selectedOptions[0].textContent.split("　")[0],key);
}
async function preview(expect) {
  await sign();
  await check("#b3-scope");
  const plan=await respond("b3-plan",()=>click("#b3-next"));
  await see(".b3-status");
  assert.equal(plan.replacement.outcome,expect);
  assert.equal(!!plan.id,["direct","compensated"].includes(expect));
  note(expect,{target:plan.replacement.new.record.model,issues:plan.replacement.issues,delta:plan.replacement.delta_mm,id:plan.id});
  return plan;
}
async function board() {
  await see("#bf-port");
  assert.equal(await loc("#bf-case").inputValue(),"B3");
  await click("#bf-items [data-ref=J1]");
  await click("#bf-baseline");
  await click("#bf-fit");
  await capture("01-board");
  await click("#bf-port");
  await see("#b3-model");
  assert.equal(await loc("#b3-model").inputValue(),"BF-610");
  assert.equal(await loc("#b3-verify").isChecked(),false);
  await sign();
  await click("#b3-next");
  await click("#b3-field-offset");
  await see(".b3-region");
  await capture("02-source");
  for(const [width,height] of [[1280,720],[390,844],[1440,920]]) {
    await page.setViewportSize({width,height});
    const frame=await loc(".b3-graphic img").boundingBox();
    const callout=await loc(".b3-region").boundingBox();
    assert(frame.width>200&&frame.height>130);
    assert(Math.abs(frame.width/frame.height-1000/740)<.002,"mechanical drawing aspect ratio");
    assert(Math.abs(callout.width/frame.width-.30)<.001,"callout alignment");
    if(width<1440) await capture("02-source-"+width);
  }
}

function prepare() {
  const folder=path.join(root,"materials");
  require("node:child_process").execFileSync(python,["scripts/boardfit_b3_materials.py","--out",folder],{env,windowsHide:true});
  const read=name=>JSON.parse(fs.readFileSync(path.join(folder,name),"utf8"));
  const wrong=read("shift.json");
  wrong.fields.offset.raw="0.53";
  fs.writeFileSync(path.join(folder,"fixture-transposition.json"),JSON.stringify(wrong,null,2));
  return read("inputs.json");
}
async function file(name) {
  const target=path.join(root,"materials",name);
  const card=await respond("b3-file",()=>loc("#b3-file").setInputFiles(target));
  await page.waitForFunction(name=>document.querySelector(".b3-proof")?.textContent.includes(name),name);
  return card;
}
async function editing(materials) {
  const adc=await file("fixture-transposition.json");
  assert.equal(adc.record.fields.offset.raw,"0.53");
  assert(await loc("#b3-raw-offset").isEditable()===false);
  await sign();
  await check("#b3-scope");
  await loc("#b3-corrected-offset").fill("0.35");
  assert.equal(await loc("#b3-verify").isChecked(),false);
  assert.equal(await loc("#b3-scope").isChecked(),false);
  assert.equal(await text("#b3-mm-offset"),"0.35");
  await capture("07-json-correction");
  const revised=await preview("compensated");
  const corrected=revised.replacement.new.record.fields.offset;
  assert.equal(corrected.raw,"0.53");
  assert.equal(corrected.corrected,"0.35");
  assert.equal(corrected.method,"json");
  note("correction-fixture",{source:"fixture-transposition.json",corrected});
  await click("#b3-back");
  await file("shift-linked.json");
  assert.equal(await loc(".b3-graphic").isVisible(),false);
  const link=await file("connectors.pdf");
  assert.equal(link.record.source.page,3);
  assert.equal(link.record.source.image_sha256,materials.pages.shift.image_sha256);
  assert.equal(link.record.fields.offset.method,"json");
  await see(".b3-region");
  const linked=await preview("compensated");
  assert(linked.replacement.attachments["new-source.json"]);
  assert(linked.replacement.attachments["new-drawing.png"]);
  await click("#b3-back");
  await preset("missing");
  const blank=await preview("review");
  assert(blank.replacement.issues.some(i=>i.field==="center_z"));
  assert.equal(await loc("#b3-confirm").count(),0);
  await capture("07-missing");
  await click("#b3-fix");
  await loc("#b3-corrected-center_z").fill("1.60");
  await loc("#b3-annotation").fill("合成补测夹具 · Z 独立量测 1.60 mm");
  await preview("compensated");
  await click("#b3-back");
  await preset("shift");
  await loc("#b3-model").fill("OTHER");
  await click("#b3-field-offset");
  await loc("#b3-field-unit").fill("mil");
  const mixed=await preview("review");
  assert(mixed.replacement.issues.some(i=>i.message.includes("矛盾")));
  assert(mixed.replacement.issues.some(i=>i.field==="model"));
  await capture("07-unit-model");
  await click("#b3-fix");
  await loc("#b3-model").fill("BF-612");
  await click("#b3-field-offset");
  await loc("#b3-field-unit").fill("mm");
  await preview("compensated");
  await click("#b3-back");
  await respond("b3-load",()=>loc("#b3-preset").selectOption("manual"));
  await see("#b3-source-name");
  await loc("#b3-source-name").fill("BF-611 合成测量卡");
  await loc("#b3-model").fill("BF-611");
  await loc("#b3-drawing-model").fill("BF-611");
  await loc("#b3-unit").fill("mm");
  await click("#b3-use-pattern");
  await click("#b3-pattern summary:first-child >> nth=0");
  await click("#b3-map");
  const sheet=materials.pages.direct;
  for(const control of await loc(".b3-dims tbody tr").all()) {
    const code=await control.locator("b").textContent();
    await control.locator('input[id^="b3-raw-"]').fill(String(sheet.dimensions[code]));
    await control.locator('input[id^="b3-tolerance-"]').fill(String(sheet.tolerance));
  }
  await capture("07-manual");
  const direct=await preview("direct");
  assert.equal(direct.replacement.new.record.source.kind,"manual");
  assert.deepEqual(direct.replacement.delta_mm,[0,0]);
  note("manual-record",{method:direct.replacement.new.record.source.kind,mm:direct.replacement.new.mm});
  await click("#b3-back");
  await preset("reroute");
  const rejoin=await preview("compensated");
  assert.deepEqual(rejoin.replacement.routing_preview.changed_nets,["VBUS"]);
  await capture("07-rejoin");
  await click("#b3-close");
  await loc("#bf-protected").fill("VBUS");
  await click("#bf-port");
  const blocked=await preview("blocked");
  assert(blocked.replacement.issues.some(i=>i.message.includes("VBUS")));
  await click("#b3-close");
  await loc("#bf-protected").fill("");
  await loc("#bf-locked").fill("J1");
  await click("#bf-port");
  const hard=await preview("blocked");
  assert(hard.replacement.issues.some(i=>i.message.includes("用户锁定")));
  assert(!hard.replacement.delta_mm);
  await click("#b3-close");
  await loc("#bf-locked").fill("");
  await click("#bf-port");
}
async function pages(materials) {
  for(const name of ["shift.jpg","tall.png"]) {
    const loaded=await file(name);
    assert.equal(loaded.image.mime,name.endsWith("png")?"image/png":"image/jpeg");
    assert(loaded.table_layout);
    assert.equal(loaded.record.fields.offset.raw,null);
    assert.equal(loaded.record.model,"");
    await see(".b3-graphic img");
    assert((await loc(".b3-graphic img").boundingBox()).width>250);
    note("local-image",{name,hash:loaded.record.source.sha256,noAutomaticDimensions:true});
  }
  const pos=await loc(".b3-graphic img").boundingBox();
  await click("#b3-mark");
  await page.mouse.move(pos.x+pos.width*.03,pos.y+pos.height*.70);
  await page.mouse.down();
  await page.mouse.move(pos.x+pos.width*.33,pos.y+pos.height*.78,{steps:4});
  await page.mouse.up();
  await see(".b3-region");
  const region=await loc(".b3-region").boundingBox();
  assert(Math.abs(region.width/pos.width-.30)<.005);
  await capture("07-mark");
  const first=await file("connectors.pdf");
  assert.equal(first.record.source.page,1);
  await loc("#b3-page").fill("3");
  const third=await respond("b3-file",()=>click("#b3-load-page"));
  assert.equal(third.table_layout,true);
  assert.equal(third.record.source.page,3);
  assert.equal(third.record.source.image_sha256,materials.pages.shift.image_sha256);
  assert.notEqual(third.record.source.image_sha256,first.record.source.image_sha256);
  assert.equal(third.record.fields.offset.raw,null);
  await see("#b3-vision");
  await capture("08-pdf");
  note("PDF-page",{page:3,hash:third.record.source.image_sha256});
  return third;
}
async function model(materials,third) {
  const record=await respond("b3-vision",()=>click("#b3-vision"),300000);
  const evidence=record.vision;
  fs.writeFileSync(path.join(root,"vision.json"),JSON.stringify(evidence,null,2));
  assert.equal(evidence.image_sha256,third.record.source.image_sha256);
  assert.equal(evidence.type,"local_vision");
  assert.equal(record.record.model,"");
  assert.equal(record.record.confirmed,false);
  assert.equal(record.record.pattern.confirmed,false);
  assert(Object.values(record.record.fields).every(x=>!x.confirmed&&x.method==="local_vision"));
  await page.waitForFunction(()=>document.querySelector(".b3-proof")?.textContent.includes("本机视觉"));
  await capture("09-local-vision");
  const truth=materials.pages.shift,corrections=[];
  const tolerance=String(evidence.values.tolerance).trim().replace(/^(?:±|\+\/-|\+-)\s*/,"").replace(/\s*mm$/i,"");
  const validTolerance=tolerance!==""&&Number(tolerance)===truth.tolerance;
  await loc("#b3-model").fill(truth.model);
  if(record.record.drawing_model!==truth.model) {
    corrections.push({key:"model",from:record.record.drawing_model,to:truth.model});
    await loc("#b3-drawing-model").fill(truth.model);
  }
  if(record.record.unit!==truth.unit) {
    corrections.push({key:"unit",from:record.record.unit,to:truth.unit});
    await loc("#b3-unit").fill(truth.unit);
  }
  await click("#b3-map");
  await click("#b3-use-pattern");
  for(const key of Object.keys(record.record.fields)) {
    const code=await loc("#b3-field-"+key+" b").textContent();
    const raw=record.record.fields[key].raw;
    if(!raw||Number(raw)!==truth.dimensions[code]) {
      corrections.push({key:code,from:raw,to:truth.dimensions[code]});
      await loc("#b3-corrected-"+key).fill(String(truth.dimensions[code]));
    }
    if(!validTolerance) {
      await loc("#b3-tolerance-"+key).fill(String(truth.tolerance));
    }
  }
  if(!validTolerance) corrections.push({key:"tolerance",from:evidence.values.tolerance,to:truth.tolerance});
  note("vision-result",{model:evidence.model,hash:evidence.image_sha256,values:evidence.values,corrections,seconds:evidence.total_seconds});
  await click("#b3-field-offset");
  const plan=await preview("compensated");
  const info=plan.replacement;
  assert.equal(info.new.record.source.page,3);
  assert(info.attachments["new-vision.json"]);
  assert.equal(info.new.record.fields.offset.method,"local_vision");
  await capture("10-vision-compensation");
  return plan;
}
async function acceptAndRestore(port,plan) {
  const decision=await respond("confirm",()=>click("#b3-confirm"));
  assert.equal(decision.id,plan.id);
  const actual=decision.candidates.local;
  assert.equal(actual.exchange.model,"BF-612");
  assert.equal(actual.exchange.measured.along_error_mm,0);
  assert.deepEqual(actual.changed_nets,[]);
  assert.equal(actual.checks.unrouted_pairs,0);
  await see("#bf-accept");
  if(process.argv.includes("--native")) {
    const native=await respond("native",()=>click("#bf-native"),240000);
    assert.equal(native.hash,actual.hash);
    assert.equal(native.review,decision.id);
    await see("#bf-native-result strong");
    await capture("11-native");
    note("native",native);
  }
  const accepted=await respond("review",()=>click("#bf-accept"));
  assert.equal(accepted.status,"accepted");
  await see("#bf-make-copy");
  const handoff=await respond("editable-copy",()=>click("#bf-make-copy"));
  assert.equal(handoff.hash,actual.hash);
  assert(fs.existsSync(handoff.project));
  await see("#bf-copy-index");
  assert.equal(await text("#bf-copy-index"),handoff.project);
  await capture("12-handoff");
  note("editable",{...handoff,review:decision.id,measured:actual.exchange.measured.center_mm,changed:actual.changed_nets});
  await stop();await launch(port);await page.reload();
  await see("#bf-rollback");
  await click("#bf-port-review");
  await see("#b3-finish");
  await click(".pv-readout .pv-source");
  await see("#b3-back-views");
  assert(await loc("#b3-model").isEditable()===false);
  if(process.argv.includes("--vision")) assert.match(await text(".b3-proof"),/本机视觉/);
  await capture("13-frozen-image");
  await click("#b3-back-views");
  await click("#b3-finish");
  const restored=await respond("review",()=>click("#bf-rollback"));
  assert.equal(restored.status,"rolled_back");
  assert.equal(restored.current_hash,decision.inputs.source_hash);
  await see("#bf-restart");
  await capture("14-restored");
  note("rollback",{id:decision.id,source:decision.inputs.source_hash,restored:restored.current_hash});
}
const fixturePython=(code,...args)=>require("node:child_process").execFileSync(
  python,["-c",code,...args],{env,windowsHide:true,encoding:"utf8"}).trim();
async function bindPath(name) {
  const source=path.join(root,"materials",name);
  await click(".b3-local summary");
  await loc("#b3-path").fill(source);
  const data=await respond("b3-file",()=>click("#b3-read-path"));
  await page.waitForFunction(x=>document.getElementById("b3-path")?.value===x&&
    !document.querySelector(".b3-local").open,source);
  return data;
}
async function changedFile(action,clicker,name) {
  const item=path.join(root,"materials",name);
  const original=fs.readFileSync(item);
  // Only a new, script-created fixture is altered here.
  fs.appendFileSync(item,"\n ");
  try {
    const [response]=await Promise.all([
      page.waitForResponse(r=>new URL(r.url()).pathname==="/api/boardfit/"+action),click(clicker)]);
    const problem=await response.json();
    assert.equal(response.status(),409);
    assert.match(problem.error,/图纸或核定尺寸/);
    await see("#bf-error");
    assert.match(await text("#bf-error"),/图纸或核定尺寸/);
    note("stale-"+action,{name,reason:problem.error,status:response.status()});
  } finally {
    fs.writeFileSync(item,original);
  }
}
async function imported(port) {
  const material=prepare();
  const input=path.join(root,"input");
  const source=JSON.parse(fixturePython([
    "import sys,json",
    "from pathlib import Path",
    "from eda_persona_layout.boardfit.b3_examples import (template,build_enclosure_spec,ConstraintExtractor,route_offline_design,Eprj3IO,save,project_hash)",
    "root=Path(sys.argv[1]);root.mkdir()",
    "design=template('single')",
    "spec=build_enclosure_spec(design,ConstraintExtractor.extract(design))",
    "assert not route_offline_design(design).unrouted_pairs",
    "project=Eprj3IO.write(design,root,create_only=True)",
    "shell=root/'fixed-case.json';save(shell,spec.model_dump())",
    "print(json.dumps(dict(index=str(project/(project.name+'.eprj3')),shell=str(shell),original=project_hash(project))))"
  ].join("\n"),input));
  const hash=()=>fixturePython("import sys; from eda_persona_layout.boardfit.store import project_hash; print(project_hash(sys.argv[1]))",source.index);
  await see("#bf-port");
  await loc("#bf-case").selectOption("import");
  await loc("#bf-project").fill(source.index);
  await click("#bf-load-b3");
  assert.match(await text("#bf-error"),/原壳/);
  await loc("#bf-shell").fill(source.shell);
  const draft=await respond("b3-open",()=>click("#bf-load-b3"));
  assert.equal(draft.source_hash,source.original);
  assert.equal(draft.base_hash,source.original);
  await see("#bf-port");
  await click("#bf-items [data-ref=J1]");
  await click("#bf-port");
  await see("#b3-assignment");
  assert.equal(await loc("#b3-model").inputValue(),"");
  await bindPath("original.json");
  assert.equal(await loc("#b3-model").inputValue(),"BF-610");
  await sign();await click("#b3-next");
  await bindPath("shift-linked.json");
  const linked=await bindPath("connectors.pdf");
  assert.equal(linked.record.source.image_sha256,material.pages.shift.image_sha256);
  const incomplete=await preview("review");
  assert(incomplete.replacement.issues.some(i=>i.field==="assignment"));
  assert.equal(await loc("#b3-confirm").count(),0);
  await capture("01-unmarked-block");
  await click("#b3-fix");
  await see("#b3-assignment");
  await loc("#b3-assignment").fill("合成夹具 装配清单第 1 行 J1 = BF-610");
  await check("#b3-assigned");
  await sign();
  await capture("02-explicit-link");
  await click("#b3-next");
  const plan=await preview("compensated");
  assert.equal(plan.replacement.original_assignment.base_hash,source.original);
  assert.equal(plan.replacement.bindings.length,3);
  await changedFile("confirm","#b3-confirm","connectors.pdf");
  assert.equal(hash(),source.original);
  assert(!fs.existsSync(path.join(root,"projects","boardfit",plan.id)));
  await capture("03-input-stale",false);
  await respond("b3-open",()=>click("#bf-restart"));
  await click("#bf-port");
  await see("#b3-assignment");
  assert.equal(await loc("#b3-verify").isChecked(),false);
  await bindPath("original.json");
  await loc("#b3-assignment").fill("合成夹具 装配清单第 1 行 J1 = BF-610");
  await check("#b3-assigned");
  await sign();await click("#b3-next");
  await bindPath("shift-linked.json");
  await bindPath("connectors.pdf");
  const valid=await preview("compensated");
  assert.notEqual(valid.id,plan.id);
  const decision=await respond("confirm",()=>click("#b3-confirm"));
  assert.equal(decision.id,valid.id);
  assert.equal(decision.candidates.local.exchange.model,"BF-612");
  assert.deepEqual(decision.candidates.local.exchange.measured.center_mm,[0,27,7.2]);
  await see("#bf-accept");
  await changedFile("review","#bf-accept","shift-linked.json");
  assert.equal(hash(),source.original);
  await capture("04-accept-stale",false);
  await stop();await launch(port);await page.reload();
  await see("#bf-accept");
  const accepted=await respond("review",()=>click("#bf-accept"));
  assert.equal(accepted.status,"accepted");
  const handoff=await respond("editable-copy",()=>click("#bf-make-copy"));
  assert(fs.existsSync(handoff.project));
  assert.equal(handoff.hash,decision.candidates.local.hash);
  await capture("05-editor");
  const rolled=await respond("review",()=>click("#bf-rollback"));
  assert.equal(rolled.current_hash,source.original);
  assert.equal(hash(),source.original);
  note("unmarked-import",{...source,restored:rolled.current_hash,review:decision.id,...handoff});
}
async function constraints() {
  await see("#bf-port");
  const original=await loc("#bf-wish").inputValue();
  async function assess(extra, part, outcome) {
    await loc("#bf-wish").fill(original+" "+extra);
    await click("#bf-port");
    await see("#b3-next");
    if(await loc("#b3-tab-old").getAttribute("aria-pressed")==="true") {
      await sign();
      await click("#b3-next");
    }
    if(await loc("#b3-preset").inputValue()!==part) await preset(part);
    const plan=await preview(outcome);
    if(outcome==="review"||outcome==="blocked") assert.equal(await loc("#b3-confirm").count(),0);
    return plan;
  }
  const restricted=await assess("本次只评估，不要生成副本。","shift","review");
  assert(restricted.replacement.scope.preview_only);
  assert.equal(await loc(".pv-panel").count(),3);
  assert.match(await text(".b3-status"),/仅评估/);
  await capture("01-read-only");
  await click("#b3-revise");
  const incorrect=await assess("指定新型号 BF-613。","shift","review");
  assert(incorrect.replacement.issues.some(x=>x.field==="model"&&x.message.includes("BF-613")));
  assert.match(await text(".b3-status"),/资料待确认/);
  await capture("02-model-text");
  await click("#b3-close");
  const blocked=await assess("锁定 VBUS。","reroute","blocked");
  assert(blocked.replacement.scope.protected.includes("VBUS"));
  await capture("03-protect");
  await click("#b3-close");
  const unchanged=await assess("不改走线。","reroute","blocked");
  assert.equal(unchanged.replacement.scope.allowed.length,0);
  await click("#b3-close");
  const allowed=await assess("不改走线。","shift","compensated");
  assert.equal(allowed.replacement.scope.allowed.length,0);
  assert.equal(allowed.replacement.routing_preview.changed_nets.length,0);
  await capture("04-unchanged");
  await click("#b3-close");
  note("wording-protections",{model:"BF-612",locked:"VBUS",all:allowed.replacement.scope.protected,previewOnly:true});
}
async function leaderSheet() {
  const materials=path.join(root,"materials");
  require("node:child_process").execFileSync(python,["scripts/boardfit_b3_leaders.py","--prepare-only","--out",materials],{env,windowsHide:true});
  await see("#bf-port");
  await click("#bf-port");
  await sign();await click("#b3-next");
  const selected=await file("2.jpg");
  assert.equal(selected.table_layout,false);
  assert.equal(await loc("#b3-map").count(),0);
  const record=await respond("b3-vision",()=>click("#b3-vision"),300000);
  const evidence=record.vision;
  assert.equal(evidence.type,"local_vision");
  assert.equal(evidence.image_sha256,selected.record.source.image_sha256);
  assert.equal(record.table_layout,false);
  fs.writeFileSync(path.join(root,"vision.json"),JSON.stringify(evidence,null,2));
  await page.waitForFunction(()=>document.querySelector(".b3-proof")?.textContent.includes("本机视觉"));
  const truth=JSON.parse(fs.readFileSync(path.join(materials,"truth.json"),"utf8"))["2.jpg"];
  const before=evidence.values;
  const changes=[];
  // A missing D has no numeric ground truth. Never invent a number for it.
  assert.equal(truth.D,null);
  const invalidHeight=Number(before.Z)+Number(before.H)/2>Number(before.T);
  if(invalidHeight) assert.match(await text("#b3-reading-warnings"),/超过本体/);
  if(!Number.isFinite(parseFloat(before.D)))assert.match(await text("#b3-reading-warnings"),/缺值/);
  await capture("01-raw-observations");
  for(const [code,field] of [["Z","center_z"],["T","body_z"],["H","mouth_height"]]) {
    if(parseFloat(before[code])===truth[code]) continue;
    const alert=loc('[data-inspect="'+code+'"]');
    if(await alert.count()) {
      await alert.first().click();
      assert.equal(await page.evaluate(()=>document.activeElement.id),"b3-corrected-"+field);
    } else await click("#b3-field-"+field);
    const input=loc("#b3-corrected-"+field);
    assert.equal(await input.inputValue(),"");
    await input.fill(String(truth[code]));
    assert.equal(await loc("#b3-raw-"+field).inputValue(),before[code]);
    changes.push({code,raw:before[code],corrected:truth[code]});
  }
  assert(!(await text("#b3-reading-warnings")).includes("超过本体"));
  await capture("02-corrections");
  await loc("#b3-model").fill(truth.model);
  // Even explicit test confirmation must not bypass missing fields or incompatible land data.
  await sign();
  await check("#b3-scope");
  const plan=await respond("b3-plan",()=>click("#b3-next"));
  await see(".b3-status");
  assert(["review","blocked"].includes(plan.replacement.outcome)&&!plan.id);
  assert(!await loc("#b3-confirm").count());
  assert(plan.replacement.issues.some(e=>e.field==="offset"));
  await capture("03-incomplete");
  note("off-table",{values:before,changes,expectedMissing:"D",hasCandidate:!!plan.id,outcome:plan.replacement.outcome,issues:plan.replacement.issues,seconds:evidence.total_seconds});
}
async function run() {
  const port=await launch();
  await setup();
  if(process.argv.includes("--import")) return imported(port);
  if(process.argv.includes("--constraints")) return constraints();
  if(process.argv.includes("--leaders")) return leaderSheet();
  await board();
  await preset("tall");
  await preview("blocked");
  await click('[data-direction="top"]');
  await capture("03-height");
  await click("#b3-back");
  await preset("shift");
  await preview("compensated");
  await capture("04-compensated");
  const run=await respond("confirm",()=>click("#b3-confirm"));
  await see("#bf-port-review");
  assert.equal(run.candidates.local.exchange.model,"BF-612");
  await capture("05-readback");
  await stop();
  await launch(port);
  await page.reload();
  await see("#bf-port-review");
  await click("#bf-port-review");
  await see("#b3-finish");
  await capture("06-frozen");
  await click("#b3-finish");
  await click("#bf-reject");
  await see("#bf-restart");
  note("restart-and-reject",{id:run.id});
  if(process.argv.includes("--smoke")) return;
  const materials=prepare();
  await click("#bf-restart");
  await see("#bf-port");
  await click("#bf-port");
  await sign();
  await click("#b3-next");
  await editing(materials);
  const third=await pages(materials);
  let next;
  if(process.argv.includes("--vision")) next=await model(materials,third);
  else {
    await preset("shift");
    next=await preview("compensated");
  }
  await acceptAndRestore(port,next);
}

(async()=>{
  try {
    await run();
    assert.deepEqual(report.errors,[]);
    assert.deepEqual(report.external,[]);
    report.status="passed";
  } catch(e) {
    report.status="failed";
    report.errors.push(String(e.stack));
    console.error(e);
    if(page&&!page.isClosed()) {
      console.error(await page.locator("body").innerText({timeout:3000}).then(s=>s.slice(-560)).catch(()=>""));
      await page.screenshot({path:path.join(captures,"failure.png")}).catch(()=>{});
    }
    process.exitCode=1;
  } finally {
    if(browser) await browser.close();
    await stop();
    report.finished=new Date().toISOString();
    save();
  }
})();
