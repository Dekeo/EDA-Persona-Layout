/* Local smoke and recovery checks. Uses an installed Chrome and Playwright, no downloads.
   Launch and stop only our own loopback Python process. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const {chromium} = require("playwright");
const dir = path.resolve(process.argv[2] || "outputs/boardfit/browser");
const modelName = process.argv.includes("--model") ? process.argv[process.argv.indexOf("--model")+1] : "";
if(fs.existsSync(dir)) throw new Error("请指定全新的浏览器测试目录");
const screenshots = path.join(dir,"screenshots");
fs.mkdirSync(screenshots,{recursive:true});
const python = path.resolve(".venv/Scripts/python.exe");
let server, base, browser;
const failures=[], blocked=[], observations=[];
function log(row) {
  observations.push(row);
  fs.writeFileSync(path.join(dir,"browser.json"),JSON.stringify({observations,failures,blocked},null,2));
  console.log(JSON.stringify(row));
}
async function start(port=0,outputRoot=path.join(dir,"projects")) {
  // Start the installed application's CLI for Mock. The independent stdin
  // channel controls only our child, even when the user's own UI is open.
  const cli=[
    "import _thread, os, sys",
    "from threading import Thread",
    "from eda_persona_layout.cli import app",
    "def listen():",
    "    if sys.stdin.readline().strip() == 'interrupt': os._exit(79)",
    "    _thread.interrupt_main()",
    "Thread(target=listen,daemon=True).start()",
    "sys.argv=['eda-persona','ui','--port',sys.argv[1],'--output-root',sys.argv[2],'--no-browser']",
    "app()"
  ];
  const measured=[
    "import sys",
    "from pathlib import Path",
    "from eda_persona_layout.web.server import create_server",
    "from eda_persona_layout.llm.local_gguf import offline_model",
    "from eda_persona_layout.boardfit.verification import save",
    "from threading import Thread",
    "with offline_model(sys.argv[3]) as model, create_server(port=int(sys.argv[1]),output_root=Path(sys.argv[2]),boardfit_model=model,offline_models=True) as server:",
    "    t=Thread(target=server.serve_forever)",
    "    t.start()",
    "    try:",
    "        print(server.server_port,flush=True)",
    "        sys.stdin.readline()",
    "    finally:",
    "        server.shutdown(); t.join()",
    "        if model: save(Path(sys.argv[2]).parent/'model.json',model.measurements)"
  ];
  server=spawn(python,["-u","-c",(modelName?measured:cli).join("\n"),String(port),outputRoot,modelName||"mock"],{
    windowsHide:true,stdio:["pipe","pipe","inherit"],
    env:{...process.env,EDA_PERSONA_CONFIG_DIR:path.join(dir,"config"),EDA_PERSONA_OFFLINE_ONLY:"1",PYTHONUTF8:"1",NO_COLOR:"1"}
  });
  const [buf]=await Promise.race([once(server.stdout,"data"), once(server,"exit").then(()=>{throw Error("server exited");})]);
  const address=buf.toString().trim();
  if(!modelName) assert.match(address,/^http:\/\/127\.0\.0\.1:\d+\/$/);
  const actual=Number(modelName?address:new URL(address).port);
  assert(actual>0);
  base="http://127.0.0.1:"+actual;
  return actual;
}
async function stop(interrupt=false) {
  if(!server||server.exitCode!==null) return;
  const ended=once(server,"exit");
  server.stdin.end(interrupt?"interrupt\n":"stop\n");
  const [code]=await ended;
  assert.equal(code,interrupt?79:0,"unexpected service shutdown status");
  server=null;
  if(interrupt) log({step:"interrupted-cli",exitCode:code});
}
async function capture(page,name) {
  await page.screenshot({path:path.join(screenshots,name+".png"),fullPage:true,animations:"disabled"});
}
async function inspect(page) {
  await page.waitForLoadState("networkidle");
  return page.evaluate(()=>({
    title:document.title,
    heading:document.querySelector("h2")?.textContent,
    content:document.body.innerText.slice(0,570),
    svg:document.querySelector("svg#bf-board")?.getBoundingClientRect().toJSON(),
    actions:[...document.querySelectorAll("button")].filter(b=>b.offsetWidth>0).map(b=>b.id||b.innerText).slice(-15),
    overflow:[...document.querySelectorAll("body, main, aside, button, .coords, .tools, .group, .compare, .actions")]
      .filter(e=>e.clientWidth&&e.scrollWidth>e.clientWidth+2).map(e=>e.id||e.className||e.nodeName),
  }));
}
async function main() {
  const port=await start();
  browser=await chromium.launch({channel:"chrome",headless:true,args:["--no-first-run","--disable-background-networking","--disable-component-update","--disable-sync","--disable-extensions","--no-default-browser-check","--disable-domain-reliability","--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"]});
  const context=await browser.newContext({locale:"zh-CN",viewport:{width:1440,height:920},serviceWorkers:"block",reducedMotion:"reduce"});
  await context.route("**/*",route=>{
    if(new URL(route.request().url()).origin===base) return route.continue();
    blocked.push(new URL(route.request().url()).protocol);
    return route.abort();
  });
  context.on("page",page=>{
    page.setDefaultTimeout(30000);
    page.on("pageerror",err=>failures.push(err.message));
    page.on("console",msg=>{ if(msg.type()==="error"&&!msg.text().includes("Failed to load resource")) failures.push(msg.text()); });
  });
  const page=await context.newPage();
  await page.goto(base+"/");
  const info=await inspect(page);
  log({step:"load",...info});
  await capture(page,"00-panel");
  if(process.argv.includes("--inspect")) return;
  if(modelName) await exerciseModel(page);
  else if(process.argv.includes("--native-only")) await exerciseNative(page,context,port);
  else if(process.argv.includes("--edit-only")) await exerciseEdits(page);
  else if(process.argv.includes("--lost-only")) await exerciseResponseLoss(page);
  else if(process.argv.includes("--checkpoint-only")) await exerciseCheckpointLock(page);
  else if(process.argv.includes("--review-only")) await exercise(page,context,port);
  else if(process.argv.includes("--distance-only")) await exerciseDistance(page);
  else if(process.argv.includes("--meter-only")) await exerciseMeter(page);
  else if(process.argv.includes("--bundle-only")) await exerciseBundle(page);
  else if(process.argv.includes("--guide-only")) await exerciseGuide(page);
  else if(process.argv.includes("--size-only")) await exerciseSizes(page);
  else if(process.argv.includes("--history-only")) await exerciseSequence(context);
  else if(process.argv.includes("--mounts-only")) await exerciseMounts(page);
  else if(process.argv.includes("--plated-only")) await exercisePlated(page);
  else if(process.argv.includes("--classic-only")) await exerciseClassic(page);
  else {
    if(!process.argv.includes("--legacy-only")) {
      await exerciseEdits(page);
      await exerciseResponseLoss(page);
      if(process.platform==="win32") await exerciseCheckpointLock(page);
      await exercise(page,context,port);
    }
    const legacyPage=await context.newPage();
    await exerciseLegacy(legacyPage);
    if(!process.argv.includes("--legacy-only")){
      const postPage=await context.newPage();
      await exerciseMounts(postPage);
      await postPage.close();
      const platedPage=await context.newPage();
      await exercisePlated(platedPage);
      await platedPage.close();
      const meterPage=await context.newPage();
      await meterPage.goto(base+"/");
      await meterPage.waitForSelector("#bf-board [data-ring]");
      await exerciseMeter(meterPage);
      await exerciseBundle(meterPage);
      await exerciseGuide(meterPage);
      await exerciseSizes(meterPage);
      await meterPage.close();
    }
    if(!process.argv.includes("--legacy-only")) await exerciseDistance(legacyPage);
    await legacyPage.close();
    if(!process.argv.includes("--legacy-only")) await exerciseSequence(context);
  }
  await stop();
  assert.deepEqual(failures,[]);
  assert.deepEqual(blocked,[]);
  log({step:"complete",passed:true});
}
main().catch(e=>{
  failures.push(e.message);log({step:"failed",reason:e.message});process.exitCode=1;
}).finally(async()=>{
  if(browser) await browser.close();
  await stop();
});

function audit(run,name) {
  const script=[
    "import json,sys",
    "from pathlib import Path",
    "from eda_persona_layout.boardfit.verification import read_verified",
    "from eda_persona_layout.boardfit.store import project_hash",
    "from eda_persona_layout.core.copper_diff import compare_copper",
    "r=json.load(sys.stdin)",
    "a=r['baseline']; b=r['candidates'][sys.argv[1]]",
    "p,c=read_verified(Path(a['project']),measurements=r['plan'].get('component_measurements') or None)",
    "q,d=read_verified(Path(b['project']))",
    "assert project_hash(a['project'])==a['hash'] and project_hash(b['project'])==b['hash']",
    "assert compare_copper(c,d)['changed_nets']==b['changed_nets']",
    "assert project_hash(r['current_project'])==r['current_hash']",
    "for part in q.components:",
    "    if part.designator in r['plan']['items']:",
    "        i=r['plan']['items'][part.designator]",
    "        assert abs(part.pcb_pos.x-q.board.origin.x-i['x'])<=1e-4 and abs(part.pcb_pos.y-q.board.origin.y-i['y'])<=1e-4",
    "print(json.dumps(dict(parts=len(q.components),nets=len(q.nets),changes=b['changed_nets'],source=a['hash'],head=r['current_hash'])))",
  ].join("\n");
  const out=require("node:child_process").execFileSync(python,["-c",script,name],{
    input:JSON.stringify(run),encoding:"utf8",windowsHide:true,env:{...process.env,PYTHONUTF8:"1",EDA_PERSONA_OFFLINE_ONLY:"1"}});
  return JSON.parse(out);
}
async function call(page,button,endpoint,expected=200) {
  const timeout=endpoint==="native"?240000:90000;
  const res=page.waitForResponse(r=>r.url().endsWith("/api/boardfit/"+endpoint),{timeout});
  await page.locator("#bf-"+button).click();
  const response=await res;
  const data=await response.json();
  await page.locator("#bf-busy").waitFor({state:"hidden",timeout});
  assert.equal(response.status(),expected,JSON.stringify(data.error));
  return data;
}
async function generate(page) {
  const plan=await call(page,"plan","plan");
  assert.ok(plan.locks.length>=8);
  const data=await call(page,"confirm","confirm");
  await page.locator("#bf-accept").waitFor();
  assert.equal(data.status,"pending");
  return data;
}
async function select(page,id) {
  await page.selectOption("#bf-case",id);
  await page.locator("#bf-busy").waitFor({state:"hidden"});
}
// Explicit opt-in. This uses only generated templates and an offline desktop client.
async function exerciseNative(page,context,port) {
  const hash=file=>require("node:crypto").createHash("sha256").update(fs.readFileSync(file)).digest("hex");
  await select(page,"B");
  const run=await generate(page);
  const chosen=run.candidates.local;
  const pending=page.locator("#bf-native-result");
  assert.match(await pending.innerText(),/待运行/);
  const measured=await call(page,"native","native");
  assert.equal(measured.hash,chosen.hash);
  assert.equal(measured.review,run.id);
  assert.equal(measured.passed,true);
  assert.equal(hash(measured.file),measured.sha256);
  assert.deepEqual(measured.ratlines,[0,0]);
  assert.equal(measured.readback.length_mm,chosen.track_length_mm);
  assert.equal(measured.readback.channels_compared,measured.readback.parts);
  assert.deepEqual(measured.readback.channel_differences,[]);
  assert.match(await pending.innerText(),/原生核查通过/);
  assert.deepEqual((await inspect(page)).overflow,[]);
  await capture(page,"native-local");
  log({step:"native-result",review:run.id,hash:measured.hash,sha256:measured.sha256,
    client:measured.version,erc:measured.erc,drc:measured.drc,ratlines:measured.ratlines,readback:measured.readback});
  await call(page,"show-full","detail");
  assert.match(await pending.innerText(),/待运行/);
  await call(page,"show-local","detail");
  assert.match(await pending.innerText(),/原生核查通过/);
  await stop();
  await start(port);
  await page.reload();
  await page.waitForSelector("#bf-native-result strong");
  assert.match(await pending.innerText(),/原生核查通过/);
  await page.setViewportSize({width:390,height:844});
  await pending.scrollIntoViewIfNeeded();
  assert.deepEqual((await inspect(page)).overflow,[]);
  await capture(page,"native-resumed");
  await page.setViewportSize({width:1440,height:920});
  const other=await context.newPage();
  const saved=await page.evaluate(()=>sessionStorage.getItem("boardfit.review.v1"));
  await other.addInitScript(val=>sessionStorage.setItem("boardfit.review.v1",val),saved);
  await other.goto(base+"/");
  await other.waitForSelector("#bf-native-result strong");
  const root=path.dirname(path.dirname(measured.file));
  const attempts=()=>fs.readdirSync(root,{withFileTypes:true}).filter(e=>e.isDirectory()).length;
  const n=attempts();
  const second=call(page,"native","native",409);
  await page.waitForSelector("#bf-busy");
  for(let i=0;i<100&&attempts()===n;i++) await new Promise(resolve=>setTimeout(resolve,60));
  assert.equal(attempts(),n+1);
  const accepted=await call(other,"accept","review");
  assert.equal(accepted.current_hash,chosen.hash);
  const stopped=await second;
  assert.equal(stopped.code,"stale");
  assert.equal(await page.locator("#bf-native-result,#bf-accept").count(),0);
  await capture(page,"native-stale");
  const restored=await call(other,"rollback","review");
  assert.equal(restored.current_hash,run.baseline.hash);
  assert.equal(hash(measured.file),measured.sha256);
  log({step:"native-recovery",resumed:true,isolated:true,stale:stopped.code,accepted:chosen.hash,
    baseline:run.baseline.hash,restored:restored.current_hash});
  await other.close();
  if(process.argv.includes("--channel-fault")) await exerciseLegacyChannel(context,run.baseline);
}
async function exerciseLegacyChannel(context,baseline) {
  // Reproduce desktop 4.1.128 choosing a custom sheet channel from a
  // lower-case primitive ID. Change only a self-generated disposable copy.
  const source=path.join(dir,"channel-fixture");
  const prepare=[
    "from pathlib import Path",
    "from shutil import copytree",
    "import sys,json",
    "from eda_persona_layout.boardfit.store import project_hash",
    "from eda_persona_layout.eda.eprj3 import Eprj3IO,_parts",
    "src=Path(sys.argv[1]); assert project_hash(src)==sys.argv[3]",
    "dst=copytree(src,Path(sys.argv[2])/src.name)",
    "sheet=Eprj3IO.read(dst)._eprj3_source.main('SCH_PAGE')",
    "uid,=[i for i,_,a in _parts(sheet) if a.get('Designator')=='H3']",
    "file,=dst.rglob('*.esch2'); old=json.dumps(uid).encode()",
    "text=file.read_bytes(); assert text.count(old)>1 and file.stat().st_nlink==1",
    "file.write_bytes(text.replace(old,json.dumps('f096117809754141').encode()))",
    "assert project_hash(src)==sys.argv[3]",
    "print(json.dumps([str(dst), project_hash(dst)]))"
  ];
  const [project,initial]=JSON.parse(require("node:child_process").execFileSync(
    python,["-B","-c",prepare.join("\n"),baseline.project,source,baseline.hash],
    {windowsHide:true,encoding:"utf8",env:{...process.env,PYTHONUTF8:"1",EDA_PERSONA_OFFLINE_ONLY:"1"}}));
  const page=await context.newPage();
  await page.goto(base+"/");
  await page.waitForSelector("#bf-board [data-ring]");
  await select(page,"import");
  await page.fill("#bf-project",project);
  const opened=await call(page,"load","open");
  assert.equal(opened.source_hash,initial);
  await page.fill("#bf-wish","保留原壳，锁定面板和安装孔。X=40–44，Y=22–26，限高 2 mm。");
  const run=await generate(page);
  const result=await call(page,"native","native");
  assert.equal(result.passed,false);
  assert.deepEqual(result.ratlines,[0,0]);
  assert.equal(result.readback.sheet_match,true);
  assert.equal(result.readback.board_match,true);
  const [mismatch]=result.readback.channel_differences;
  assert.equal(mismatch.ref,"H3");
  assert.match(mismatch.sheet,/^\$1f\d+$/);
  assert.equal(mismatch.sheet.replace("f","I"),mismatch.board);
  const pane=page.locator("#bf-native-result");
  await pane.getByRole("button",{name:/定位 H3.*原理图通道/}).click();
  assert.match(await page.locator("#bf-inspect").innerText(),/H3/);
  assert.deepEqual((await inspect(page)).overflow,[]);
  await capture(page,"native-channel");
  const rejected=await call(page,"reject","review");
  assert.equal(rejected.current_hash,initial);
  log({step:"channel-fault",id:run.id,source:initial,unchanged:rejected.current_hash,
    mismatch,rule:result.drc.groups,pin_match:true,ratlines:result.ratlines,located:"H3"});
  await page.close();
}
async function exerciseEdits(page) {
  const x=await page.inputValue("#bf-x");
  const switchText="使用单灯模板，板框 80×50 mm。";
  await page.fill("#bf-wish",switchText);
  const switched=await call(page,"plan","plan");
  assert.equal(switched.template,"single");
  assert.deepEqual(switched.board_size_mm,[80,50]);
  await page.click("#bf-back");
  assert.equal(await page.inputValue("#bf-case"),"A");
  assert.equal(await page.inputValue("#bf-w"),"70");
  assert.equal(await page.inputValue("#bf-x"),x);
  assert.equal(await page.inputValue("#bf-wish"),switchText);
  await select(page,"C");
  await page.fill("#bf-x","31");
  await page.click("#bf-place");
  await page.fill("#bf-wish","D2 向右移动 1 mm，X 40–44，Y 22–26 限高 2 mm。");
  const initial=await call(page,"plan","plan");
  assert.equal(initial.zones.length,1);
  assert.equal(initial.items.D2.x,19.5);
  await page.click("#bf-back");
  assert.equal(await page.locator("#bf-zones .zone").count(),0);
  assert.equal(await page.inputValue("#bf-x"),"31");
  await page.fill("#bf-wish","D2 向左移动 1 mm，X 40–44，Y 22–26 限高 1 mm。");
  const revised=await call(page,"plan","plan");
  assert.equal(revised.items.D2.x,17.5);
  assert.equal(revised.items.S1.x,31);
  assert.deepEqual(revised.zones.map(z=>z.max_height_mm),[1]);
  await page.click("#bf-back");
  await page.click("#bf-undo");
  assert.equal(await page.inputValue("#bf-x"),"30");
  const count=await page.evaluate(async()=> (await (await fetch("/api/boardfit/history",{
    method:"POST",headers:{"Content-Type":"application/json"},body:"{}"
  })).json()).reviews.length);
  assert.equal(count,0);
  log({step:"edit-preview-back",draft:"A 70×48 → C 80×50 → A 70×48",D2:[initial.items.D2.x,revised.items.D2.x],S1:[31,30],reviews:count});
  await select(page,"A");
}
async function exerciseResponseLoss(page) {
  await select(page,"C");
  await page.fill("#bf-x","31");
  const plan=await call(page,"plan","plan");
  const observed=[];
  async function drop(button,endpoint,expected) {
    let deliveries=0;
    const url=base+"/api/boardfit/"+endpoint;
    const intercept=async route=>{
      const actual=await route.fetch({maxRedirects:0,maxRetries:0,timeout:90000});
      assert.equal(actual.status(),200);
      deliveries++;
      await route.abort("failed");
    };
    await page.route(url,intercept);
    let row;
    try {
      row=await call(page,button,"resume");
      await page.locator("#bf-reconciled").waitFor();
    } finally {await page.unroute(url,intercept);}
    assert.equal(deliveries,1);
    assert.equal(row.id,plan.id);
    assert.equal(row.status,expected);
    assert.equal(row.events.length,observed.length+1);
    observed.push({status:row.status,generation:row.generation,events:row.events.length,deliveries,hash:row.current_hash});
    return row;
  }
  const created=await drop("confirm","confirm","pending");
  assert.equal(created.current_hash,created.baseline.hash);
  const applied=await drop("accept","review","accepted");
  assert.equal(applied.current_hash,created.candidates.panel.hash);
  await capture(page,"lost-response");
  // Only the temporary service's newly created checkpoint is altered.
  const file=path.join(dir,"projects/boardfit/versions.checkpoint.json");
  const checkpoint=fs.readFileSync(file);
  try {
    fs.writeFileSync(file,"{");
    const blocked=await call(page,"rollback","review",503);
    assert.equal(blocked.code,"review_store");
    assert.match(blocked.error,/检查点/);
    assert.equal(await page.locator("#bf-rollback").count(),0);
    await capture(page,"checkpoint-blocked");
  } finally {fs.writeFileSync(file,checkpoint);}
  await page.reload();
  await page.locator("#bf-rollback").waitFor();
  const restored=await drop("rollback","review","rolled_back");
  assert.equal(restored.current_hash,created.baseline.hash);
  assert.deepEqual(restored.events.map(e=>e.action),["saved","accept","rollback"]);
  log({step:"lost-responses",id:restored.id,observed,checkpointStatus:503,...audit(restored,"panel")});
  await select(page,"A");
}
async function exerciseCheckpointLock(page) {
  await select(page,"C");
  await page.fill("#bf-x","31.375");
  const created=await generate(page);
  const file=path.join(dir,"projects/boardfit/versions.checkpoint.json");
  const original=fs.readFileSync(file);
  // Windows CRT readers do not share DELETE. Hold only our test marker.
  const holder=spawn(python,["-u","-c","import sys\nwith open(sys.argv[1],'rb') as f:\n print('held')\n sys.stdin.readline()",file],
    {windowsHide:true,stdio:["pipe","pipe","inherit"]});
  const ended=once(holder,"exit");
  let observed,code;
  try {
    const [ready]=await Promise.race([once(holder.stdout,"data"),ended.then(()=>{throw Error("marker reader exited");})]);
    assert.equal(ready.toString().trim(),"held");
    const result=page.waitForResponse(r=>r.url()===base+"/api/boardfit/review");
    observed=await call(page,"accept","resume");
    const response=await result;
    code=(await response.json()).code;
    assert.equal(response.status(),503);
    assert.equal(code,"review_committed");
    assert.equal(observed.status,"accepted");
    assert.equal(observed.id,created.id);
    assert.equal(observed.current_hash,created.candidates.panel.hash);
    assert.match(observed.checkpoint_warning,/尚未同步/);
    assert.match(await page.innerText("#bf-reconciled"),/已提交/);
    assert(!await page.locator("#bf-accept").count());
    assert.deepEqual(fs.readFileSync(file),original);
    await capture(page,"checkpoint-held");
    await page.reload();
    await page.locator("#bf-rollback").waitFor();
    assert.match(await page.innerText("#bf-output"),/尚未同步/);
  } finally {
    holder.stdin.end("close\n");
    const [exit]=await ended;
    assert.equal(exit,0);
  }
  const reverted=await call(page,"rollback","review");
  const first=JSON.parse(original),last=JSON.parse(fs.readFileSync(file));
  assert.equal(last.seq,first.seq+2);
  assert.equal(reverted.status,"rolled_back");
  assert.equal(reverted.generation,2);
  assert.equal(reverted.current_hash,created.baseline.hash);
  assert(!fs.readdirSync(path.dirname(file)).some(f=>f.startsWith(".versions-")));
  log({step:"held-checkpoint",id:created.id,code,accepted:observed.current_hash,
    first:first.seq,last:last.seq,...audit(reverted,"panel")});
  await select(page,"A");
}
async function exercisePlated(page) {
  const fixture=path.join(dir,"plated");
  require("node:child_process").execFileSync(python,["scripts/boardfit_drills.py","--out",fixture],{
    windowsHide:true,env:{...process.env,EDA_PERSONA_CONFIG_DIR:path.join(dir,"config"),PYTHONUTF8:"1",EDA_PERSONA_OFFLINE_ONLY:"1"}
  });
  const input=JSON.parse(fs.readFileSync(path.join(fixture,"fixture.json"),"utf8"));
  await page.goto(base+"/");
  await page.waitForSelector("#bf-board [data-ring]");
  await select(page,"import");
  await page.fill("#bf-project",path.join(fixture,input.project));
  await page.fill("#bf-shell",path.join(fixture,input.shell));
  const preview=await call(page,"load","open");
  assert.equal(preview.source_hash,input.project_hash);
  const goal="仅允许移动 Q1，Q1 移到 (33.25,24.5)";
  await page.fill("#bf-wish",goal+"，禁止重布 LEDK");
  const locked=await call(page,"plan","plan");
  assert.deepEqual(locked.protected_nets,["LEDK"]);
  const denied=await call(page,"confirm","confirm",400);
  assert.match(denied.error,/保护网络 LEDK 原过孔与 Q1.3 钻孔重叠/);
  assert.equal(await page.locator("#bf-accept").count(),0);
  await capture(page,"bore-locked");
  await page.fill("#bf-wish",goal);
  const run=await generate(page);
  const option=run.candidates.keep;
  assert.deepEqual(option.other_nets,[]);
  const details=await call(page,"show-keep","detail");
  const counts=option.routing_impact.record_retention.LEDK;
  assert(counts.in_order && counts.before-1===counts.intact && counts.intact===counts.after);
  await page.click('[data-key="LEDK"]');
  const box=page.locator("#bf-inspect");
  assert((await box.locator("[data-records]").innerText()).includes(counts.intact+" 条保留原 ID"));
  await box.getByRole("button",{name:"定位同网钻孔 Q1.3"}).click();
  const marker=page.locator('#bf-board [data-bore="Q1.3"]');
  const circles=await marker.locator("circle").evaluateAll(nodes=>nodes.map(n=>[n.cx.baseVal.value,48-n.cy.baseVal.value,2*n.r.baseVal.value]));
  const pad=details.after.pads.Q1.find(p=>p.number==="3");
  const old=details.diff.routing.changes.LEDK.removed.vias[0];
  const expected=[[pad.x,pad.y,pad.drill],[...old.center,old.drill]];
  assert.equal(circles.length,2);
  circles.forEach((row,i)=>row.forEach((value,j)=>assert(Math.abs(value-expected[i][j])<1e-5)));
  assert.match(await marker.textContent(),/与原过孔间距 -0\.285 mm/);
  await capture(page,"bore-locator");
  const accepted=await call(page,"accept","review");
  assert.equal(audit(accepted,"keep").head,option.hash);
  const restored=await call(page,"rollback","review");
  const proof=audit(restored,"keep");
  assert.equal(proof.head,input.project_hash);
  log({step:"hole-replacement",id:run.id,denied:denied.error,counts,circles,accepted:option.hash,state:restored.status,...proof});
}
async function exerciseMounts(page) {
  const fixture=path.join(dir,"mounts");
  require("node:child_process").execFileSync(python,["scripts/boardfit_mounts.py","--out",fixture],{
    windowsHide:true,env:{...process.env,EDA_PERSONA_CONFIG_DIR:path.join(dir,"config"),PYTHONUTF8:"1",EDA_PERSONA_OFFLINE_ONLY:"1"}
  });
  const input=JSON.parse(fs.readFileSync(path.join(fixture,"fixture.json"),"utf8"));
  await page.goto(base+"/");
  await page.waitForSelector("#bf-board [data-ring]");
  await select(page,"import");
  await page.fill("#bf-project",path.join(fixture,input.project));
  await page.fill("#bf-shell",path.join(fixture,input.shell));
  const preview=await call(page,"load","open");
  assert.equal(preview.source_hash,input.project_hash);
  assert.equal(preview.shell_hash,input.shell_hash);
  await page.click("#bf-dimensions");
  const sheet=page.locator(".bf-dimensions");
  async function showPost(){
    await sheet.getByRole("searchbox").fill("M9");
    assert.equal(await sheet.locator("tbody tr").count(),5);
    const hole=sheet.locator('[data-field="hole_diameter_mm"]');
    const radius=sheet.locator('[data-field="keepout_radius_mm"]');
    assert.match(await hole.innerText(),/PCB 钻孔代用.*待复核/);
    assert.match(await radius.innerText(),/5.*开孔清单/);
    await sheet.getByRole("button",{name:/只看待复核/}).click();
    assert.equal(await sheet.locator("tbody tr").count(),3);
    assert.equal(await radius.count(),0);
    await sheet.getByRole("button",{name:/只看待复核/}).click();
  }
  await showPost();
  await capture(page,"dimensions-source");
  await sheet.locator('[data-field="center_mm"] button').click();
  await sheet.waitFor({state:"detached"});
  assert.match(await page.innerText("#bf-ref"),/M9/);
  const post=page.locator('#bf-items [data-ref="M9"]');
  await post.click();
  assert(await page.isDisabled("#bf-x"));
  assert.match(await page.innerText("#bf-kind"),/孔径 3\.2 .*禁区 R5 mm/);
  const ring=page.locator('#bf-board [data-post="M9"]');
  assert.equal(Number(await ring.getAttribute("r")),5);
  await page.fill("#bf-wish","禁止重布 LEDK");
  const denied=await call(page,"plan","plan",400);
  assert.match(denied.error,/M9.*LEDK.*-0\.625.*0\.26/);
  assert.equal(await page.locator("#bf-confirm").count(),0);
  await capture(page,"post-locked");
  await page.fill("#bf-wish","保留原壳，处理安装干涉");
  const plan=await call(page,"plan","plan");
  assert.deepEqual(plan.mounting_copper.map(h=>h.net),["LEDK"]);
  assert.equal(plan.mounting_keepouts_mm.M9,5);
  assert.deepEqual(plan.dimensions,preview.dimensions);
  await page.click("#bf-plan-dimensions");
  await showPost();
  await sheet.getByRole("button",{name:"关闭"}).click();
  const run=await call(page,"confirm","confirm");
  assert.deepEqual(run.candidates.local.moved,[]);
  assert.deepEqual(run.candidates.local.other_nets,["LEDK"]);
  await page.locator('[data-key="LEDK"]').click();
  const box=page.locator("#bf-inspect");
  assert.match(await box.innerText(),/M9.*安装禁区.*重叠 0\.625 mm/);
  await box.getByRole("button",{name:"定位原线干涉处 M9"}).click();
  const marker=page.locator('#bf-board [data-conflict="M9"]');
  const shape=await ring.evaluate(c=>[c.cx.baseVal.value,c.cy.baseVal.value,c.r.baseVal.value]);
  const touch=await marker.locator("circle").evaluate(c=>[c.cx.baseVal.value,c.cy.baseVal.value]);
  assert.deepEqual(shape,[39,16,5]);
  assert.deepEqual(touch,[34.5,16]);
  assert.match(await marker.textContent(),/M9 禁区 R5.*-0\.625/);
  await capture(page,"post-radius");
  await post.click();
  assert.match(await box.innerText(),/原壳安装禁区半径 5 mm/);
  const rejected=await call(page,"reject","review");
  const proof=audit(rejected,"local");
  assert.equal(proof.source,input.project_hash);
  await page.reload();
  await page.locator("#bf-output").waitFor({state:"visible"});
  await page.click("#bf-dimensions");
  await showPost();
  await sheet.locator('[data-field="center_mm"] button').click();
  assert.match(await box.innerText(),/原壳安装禁区半径 5 mm/);
  log({step:"dimension-source",id:run.id,fields:plan.dimensions.length,pending:plan.dimensions.filter(r=>r.review).length,restored:true});
  log({step:"post-focus",id:run.id,shape,touch,denied:denied.error,state:rejected.status,...proof});
}
async function exerciseLegacy(page) {
  const fixture=path.join(dir,"legacy");
  require("node:child_process").execFileSync(python,["scripts/boardfit_legacy.py","--out",fixture,"--plain"],{
    windowsHide:true,env:{...process.env,EDA_PERSONA_CONFIG_DIR:path.join(dir,"config"),PYTHONUTF8:"1",EDA_PERSONA_OFFLINE_ONLY:"1"}
  });
  const input=JSON.parse(fs.readFileSync(path.join(fixture,"fixture.json"),"utf8"));
  await page.goto(base+"/");
  await page.waitForSelector("#bf-board [data-ring]");
  await select(page,"C");
  await page.fill("#bf-x","31.125");
  const precise=await call(page,"plan","plan");
  assert.equal(precise.items.S1.x,31.125);
  await page.click("#bf-back");
  await page.fill("#bf-w","81");
  assert.equal(await page.locator("#bf-plan").count(),0);
  await page.click("#bf-cancel-source");
  assert.equal(await page.inputValue("#bf-w"),"70");
  assert.equal(await page.inputValue("#bf-x"),"31.125");
  await page.click("#bf-undo");
  assert.equal(await page.inputValue("#bf-x"),"30");
  await select(page,"import");
  await page.fill("#bf-project",path.join(fixture,input.project));
  await page.fill("#bf-shell",path.join(fixture,input.incomplete));
  const preview=await call(page,"load","open");
  assert.equal(preview.source_hash,input.project_hash);
  assert.match(preview.notes.join(" "),/C3/);
  const missing=await call(page,"plan","plan",400);
  assert.match(missing.error,/C3/);
  await capture(page,"legacy-missing");
  await page.fill("#bf-shell",path.join(fixture,input.shell));
  const restored=await call(page,"load","open");
  assert.equal(restored.shell_hash,input.shell_hash);
  const cap=restored.board.parts.find(p=>p.ref==="C3");
  assert.equal(cap.z,input.measurements.C3.height_mm);
  assert.equal(cap.height_source,input.measurements.C3.source);
  await page.fill("#bf-wish","保留原壳。X 40–44 mm，Y 22–26 mm，限高 2 mm。");
  const substitute=path.join(dir,"other-source");
  fs.cpSync(fixture,substitute,{recursive:true});
  fs.appendFileSync(path.join(substitute,input.shell)," ");
  await page.fill("#bf-project",path.join(substitute,input.project));
  await page.fill("#bf-shell",path.join(substitute,input.shell));
  assert.equal(await page.locator("#bf-plan").count(),0);
  assert.equal(await page.locator(".canvas").evaluate(el=>el.inert),true);
  await page.click("#bf-cancel-source");
  assert.equal(await page.inputValue("#bf-project"),path.join(fixture,input.project));
  assert.equal(await page.inputValue("#bf-shell"),path.join(fixture,input.shell));
  const plan=await call(page,"plan","plan");
  assert.deepEqual(plan.component_measurements,input.measurements);
  assert.equal(Object.keys(input.measurements).length,24);
  assert.deepEqual(plan.locks,["D1","D2","H1","H2","H3","H4","J1","S1"]);
  assert(plan.routing_rules.using_defaults.includes("min_trace_spacing_mm"));
  assert.match(await page.innerText("#bf-output"),/铜间距 0\.1/);
  assert.match(await page.innerText("#bf-output"),/电源网络分类/);
  assert.equal(plan.shell_hash,input.shell_hash);
  await page.fill("#bf-project",path.join(substitute,"missing.eprj3"));
  const invalid=await call(page,"load","open",400);
  assert(invalid.error);
  assert.equal(await page.locator("#bf-confirm").count(),0);
  assert.equal(await page.locator("#bf-output").evaluate(el=>el.inert),true);
  await capture(page,"changed-input");
  await page.click("#bf-cancel-source");
  assert.equal(await page.inputValue("#bf-project"),path.join(fixture,input.project));
  assert.equal(await page.inputValue("#bf-shell"),path.join(fixture,input.shell));
  assert.equal(await page.locator("#bf-confirm").count(),1);
  log({step:"source-readonly",typedWidth:81,restoredWidth:70,S1:precise.items.S1.x,failedOpen:400,restoredShell:plan.shell_hash});
  await capture(page,"legacy-source");
  const run=await call(page,"confirm","confirm");
  assert.deepEqual(run.candidates.local.moved,["C3"]);
  assert.deepEqual(run.candidates.local.other_nets,[]);
  await page.locator('[data-key="C3"]').click();
  await capture(page,"legacy-candidate");
  await page.locator('[data-key="GND"]').click();
  const gauges={};
  for(const [key,value] of Object.entries(run.candidates)) {
    const sizes=value.routing_impact.changed.GND.sizes;
    assert.equal(sizes.before.main_mm,0.5);
    assert.equal(sizes.after.main_mm,sizes.before.main_mm);
    assert.equal(sizes.new_narrow_length_mm,0);
    assert(sizes.after.vias.every(v=>v.drill_mm===0.32&&v.diameter_mm===0.68));
    gauges[key]=sizes;
  }
  const info=page.locator("#bf-inspect");
  assert.match(await info.innerText(),/主线宽 0\.5 → 0\.5 mm/);
  assert.match(await info.innerText(),/该网络增加了原先未用的过孔规格/);
  await capture(page,"legacy-width");
  const folder=path.dirname(run.candidates.local.project);
  const diff=JSON.parse(fs.readFileSync(path.join(folder,"diff.json"),"utf8")).routing.changes.GND;
  await info.locator("summary").click();
  const geometry=[];
  for(const [side,i,entry] of [["baseline",0,diff.removed.tracks[0]],["after",0,diff.added.tracks[0]],["after",diff.added.tracks.length,diff.added.vias[0]]]){
    const key=side+"-"+i;
    await info.locator('button[data-geometry="'+key+'"]').click();
    const xy=entry.center||entry.start.map((v,k)=>(v+entry.end[k])/2);
    const marker=page.locator('#bf-board g[data-geometry="'+key+'"]');
    const center=await marker.locator("circle").first().evaluate(n=>[n.cx.baseVal.value,n.cy.baseVal.value]);
    const view=await page.locator("#bf-board").evaluate(n=>{
      const b=n.viewBox.baseVal;return [b.x+b.width/2,b.y+b.height/2];
    });
    for(const [x,y] of [center,view]) assert(Math.hypot(x-xy[0],y-(restored.board.height-xy[1]))<0.00001);
    const caption=await marker.textContent();
    assert.match(caption,entry.center?/孔径 0\.32 \/ 外径 0\.68/:/宽 0\.5/);
    geometry.push({key,xy,caption});
  }
  await capture(page,"legacy-via");
  log({step:"native-sizes",id:run.id,gauges,geometry});
  const rejected=await call(page,"reject","review");
  const proof=audit(rejected,"local");
  assert.equal(proof.source,input.project_hash);
  log({step:"measured-legacy",id:run.id,missing:missing.error,measured:cap.z,state:rejected.status,...proof});
}
async function exerciseSequence(context) {
  // Generate in a new directory before the UI server is started. No active
  // session, in-memory draft or previously populated HTTP cache is required.
  const folder=path.join(dir,"sequence");
  await stop();
  require("node:child_process").execFileSync(python,["scripts/boardfit_history.py","--out",folder],{
    windowsHide:true,env:{...process.env,PYTHONUTF8:"1",EDA_PERSONA_OFFLINE_ONLY:"1",EDA_PERSONA_CONFIG_DIR:path.join(dir,"config")}
  });
  await start(0,path.join(folder,"projects"));
  const data=JSON.parse(fs.readFileSync(path.join(folder,"bench.json"),"utf8")).cases;
  assert.equal(data.length,36);
  const viewer=await context.newPage(), writer=await context.newPage();
  for(const tab of [viewer,writer]){
    await tab.goto(base+"/");
    await tab.waitForSelector("#bf-board [data-ring]");
  }
  const page=await call(viewer,"history","history");
  assert.equal(page.reviews.length,32);
  await select(writer,"C");
  await writer.fill("#bf-x","34.125");
  await writer.click("#bf-place");
  await writer.click("#bf-lock");
  const later=await generate(writer);
  const old=await call(viewer,"older","history");
  assert.equal(old.earlier,null);
  const listed=await viewer.locator("#bf-recent [data-review]").evaluateAll(bs=>bs.map(b=>b.dataset.review));
  assert.deepEqual(listed,data.map(r=>r.id).reverse());
  const earliest=viewer.locator('[data-review="'+data[0].id+'"]');
  await earliest.scrollIntoViewIfNeeded();
  assert.match(await earliest.innerText(),/当前版本/);
  await capture(viewer,"history-older");
  await earliest.click();
  await viewer.waitForSelector("#bf-rollback");
  const restored=await call(viewer,"restart","open");
  assert.equal(restored.items.S1.x,data[0].s1);
  assert.equal(restored.workspace,data[0].key);
  const refreshed=await call(viewer,"history","history");
  assert.equal(refreshed.reviews[0].id,later.id);
  assert.equal(refreshed.reviews[0].status,"pending");
  await viewer.locator('[data-review="'+data.at(-1).id+'"]').click();
  await viewer.waitForSelector("#bf-rollback");
  await viewer.click("#bf-timeline summary");
  const items=viewer.locator("#bf-timeline .event");
  assert.equal(await items.count(),64);
  const continuation=await call(viewer,"earlier","events");
  assert.equal(continuation.earlier_seq,null);
  const sequence=await items.evaluateAll(es=>es.map(e=>Number(e.dataset.seq)));
  assert.equal(sequence.length,68);
  assert(sequence.every((n,i)=>!i||sequence[i-1]>n));
  assert.match(await items.last().innerText(),new RegExp(data[2].id.slice(0,8)));
  await items.last().scrollIntoViewIfNeeded();
  await capture(viewer,"history-timeline");
  const latest=await call(viewer,"restart","open");
  assert.equal(latest.workspace,data.at(-1).key);
  assert.equal(latest.items.S1.x,data.at(-1).s1);
  log({step:"long-history",listed,sequence,inserted:later.id,oldest:restored.items.S1.x,latest:latest.items.S1.x});
  await writer.close();await viewer.close();
}
async function exerciseGuide(page) {
  await page.click("#bf-reuse");
  await page.waitForSelector(".zone");
  await page.fill("#bf-wish","C3 避开横梁。尽量保留 RAMP 的原走线。");
  const proposal=await call(page,"plan","plan");
  assert.deepEqual(proposal.preferred_nets,["RAMP"]);
  assert.deepEqual(proposal.protected_nets,[]);
  assert.match(await page.innerText("#bf-output"),/尽量保留 RAMP/);
  const preferred=await call(page,"confirm","confirm");
  assert.equal(preferred.recommended,"keep");
  assert.match(await page.innerText("#bf-output"),/当前方案已全部保留/);
  await capture(page,"preference");
  await call(page,"show-local","detail");
  assert.match(await page.innerText("#bf-output"),/当前方案改动了 RAMP/);
  await call(page,"reject","review");
  await page.click("#bf-reuse");
  await page.waitForSelector(".zone");
  await page.fill("#bf-wish","仅允许移动 C3，禁止重布 GND。");
  const run=await generate(page);
  const chosen=run.candidates.local,search=chosen.contact_searches[0];
  assert(search.succeeded&&search.attempted>0&&search.ordinary>0);
  assert.deepEqual(chosen.changed_nets,["RAMP"]);
  await page.getByRole("button",{name:"查看 C3.2 与 GND 接点"}).click();
  assert.equal(await page.locator('#bf-board [data-contact="C3.2"]').count(),1);
  assert.match(await page.innerText("#bf-inspect"),/GND.*几何保留/);
  assert.match(await page.innerText("#bf-caption"),/淡蓝保留/);
  const kept=page.locator('#bf-board [data-copper-state="preserved"] [data-net="GND"]');
  assert.equal(await kept.count(),chosen.routing_impact.record_retention.GND.after);
  assert.equal(await kept.locator("title").first().textContent().then(s=>s.startsWith("保留 · GND")),true);
  assert.equal(await page.locator('#bf-board [data-copper-state="added"] [data-net]').count(),0);
  await capture(page,"guide-pad");
  const accepted=await call(page,"accept","review");
  assert.equal(accepted.current_hash,chosen.hash);
  await page.reload();
  await page.waitForSelector("#bf-rollback");
  const restored=await call(page,"rollback","review");
  assert.equal(restored.current_hash,run.baseline.hash);
  log({step:"guided-contact",id:run.id,preference:preferred.id,search,accepted:accepted.current_hash,
    ...audit(restored,"local")});
}
async function exerciseSizes(page) {
  await page.click("#bf-reuse");
  await page.waitForSelector(".zone");
  await page.fill("#bf-wish","保持 GND 的过孔孔径。");
  const missing=await call(page,"plan","plan",400);
  assert.match(missing.error,/GND 原板没有过孔/);
  await page.fill("#bf-wish","只准 C3 动。GND 线宽不能改，保持 RAMP 的线宽和过孔尺寸。");
  const plan=await call(page,"plan","plan");
  assert.equal(plan.locks.length,23);
  assert.deepEqual(plan.protected_nets,[]);
  assert.deepEqual(plan.gauge_locks,{GND:{width_mm:.5},RAMP:{width_mm:.25,drill_mm:.32,diameter_mm:.68}});
  assert.match(await page.innerText("#bf-output"),/保留 RAMP 原板线宽 0\.25 mm/);
  const run=await call(page,"confirm","confirm");
  const local=run.candidates.local;
  assert.deepEqual(local.changed_nets,["GND","RAMP"]);
  assert.deepEqual(local.checks.gauge_locks,plan.gauge_locks);
  const message=page.locator("#bf-output p").filter({hasText:"RAMP 回读"});
  assert.match(await message.innerText(),/线宽 0\.25 mm.*候选无过孔/);
  await message.scrollIntoViewIfNeeded();
  await capture(page,"gauge-local");
  await call(page,"show-full","detail");
  assert.match(await message.innerText(),/线宽 0\.25 mm.*4 个过孔孔径 0\.32 mm、外径 0\.68 mm/);
  await message.scrollIntoViewIfNeeded();
  await capture(page,"gauge-locks");
  const rejected=await call(page,"reject","review");
  log({step:"gauge-locks",id:run.id,missing:missing.error,sizes:plan.gauge_locks,...audit(rejected,"local")});
}
async function exerciseBundle(page) {
  await page.click("#bf-reuse");
  await page.waitForSelector(".zone");
  const row=await generate(page), blockedCases=[];
  const recorded=await page.innerText("#bf-output .compare");
  for(const [kind,button] of [["full","show-local"],["keep","accept"]]){
    // Damage only a disposable, unselected sibling's file, then restore it
    // byte-for-byte. Neither an old drawing nor a zero should survive.
    const project=row.candidates[kind].project;
    const file=path.join(path.dirname(project),"diff.json");
    assert(path.resolve(file).startsWith(path.resolve(dir,"projects","boardfit",row.id)+path.sep));
    const content=fs.readFileSync(file);
    try {
      fs.appendFileSync(file," ");
      const failure=await call(page,button,button==="accept"?"review":"detail",409);
      assert.match(failure.error,new RegExp(kind));
      assert.match(await page.innerText("#bf-output"),/证据不完整/);
      assert(await page.locator("#bf-withheld").isVisible());
      assert(await page.isDisabled("#bf-panel"));
      assert.equal(await page.locator("#bf-accept,#bf-rollback,#bf-output .compare,#bf-board [data-part],#bf-inspect p").count(),0);
      const retry=await call(page,"recover","detail",409);
      assert.match(retry.error,/diff.json/);
      assert.equal(await page.locator("#bf-accept").count(),0);
      await capture(page,"blocked-"+kind);
      blockedCases.push({kind,button,error:failure.error});
    } finally {fs.writeFileSync(file,content);}
    const restored=await call(page,"recover","resume");
    assert.equal(restored.status,"pending");
    assert.equal(restored.current_hash,row.baseline.hash);
    assert.deepEqual(restored.events.map(e=>e.action),["saved"]);
    await page.waitForSelector("#bf-accept");
    assert.equal(recorded,await page.innerText("#bf-output .compare"));
    assert(await page.locator("#bf-withheld").isHidden());
    assert(await page.isEnabled("#bf-panel"));
    assert.deepEqual(audit(restored,kind),audit(row,kind));
  }
  await capture(page,"bundle-restored");
  const rejected=await call(page,"reject","review");
  assert.equal(rejected.status,"rejected");
  log({step:"sibling-proof",id:row.id,blockedCases,state:rejected.status,...audit(rejected,"local")});
}
async function exerciseMeter(page) {
  await select(page,"B");
  const boxes=[[20,22.1,70,48],[20,0,70,17.65],[20,0,39.9,48],[44.35,0,70,48]];
  for(const [i,[min_x,min_y,max_x,max_y]] of boxes.entries()){
    if(i) await page.click("#bf-add");
    const area=page.locator(".zone").nth(i);
    for(const [name,value] of Object.entries({min_x,max_x,min_y,max_y,max_height_mm:3.5})){
      const input=area.locator('[aria-label$=" '+name+'"]');
      await input.fill(String(value));
      await input.press("Tab");
      assert(await input.evaluate(e=>e.validity.valid));
      if(i===3&&name==="min_x"){
        assert(await page.isDisabled("#bf-plan"));
        assert.match(await page.innerText("#bf-error"),/范围或限高无效/);
        assert.equal(await page.locator('#bf-board rect[width^="-"]').count(),0);
      }
    }
  }
  const run=await generate(page);
  const local=run.candidates.local, margins=local.checks.height_margins.C3;
  assert.deepEqual(local.moved,["C3"]);
  assert.deepEqual(local.other_nets,[]);
  assert.deepEqual(margins.map(r=>r.gap_mm),[0.075,0.075,0.075,0.075]);
  await page.click('[data-key="C3"]');
  await capture(page,"slot-C3");
  const measures=[];
  for(const row of margins) {
    await page.click('#bf-inspect [data-measure="'+row.index+'"]');
    const mark=page.locator('#bf-board [data-height-zone="'+row.index+'"]');
    assert.match(await mark.textContent(),/平面间隔 0\.075 mm/);
    assert.equal(await mark.locator('[data-ruler="overview"]').count(),1);
    assert(await page.isHidden("#bf-layer"));
    const line=await mark.locator("[data-distance-line]").evaluate(el=>["x1","y1","x2","y2"].map(n=>+el.getAttribute(n)));
    const [x,y]=row.body_point_mm,[u,v]=row.zone_point_mm;
    assert.deepEqual(line,[x,48-y,u,48-v]);
    measures.push({index:row.index,line,gap:Number(await mark.getAttribute("data-distance"))});
    if(!row.index) await capture(page,"slot-meter");
  }
  await page.click("#bf-baseline");
  assert.equal(await page.locator("#bf-board [data-height-zone]").count(),0);
  await page.click("#bf-fit");
  log({step:"height-meter",id:run.id,measures,...audit(run,"local")});
}
async function exerciseDistance(page) {
  await select(page,"B");
  await page.locator("#bf-zones").getByRole("button",{name:"移除"}).click();
  await page.fill("#bf-wish","仅允许移动 R5，R5 移到 (24.25,27.125)，禁止重布 BAT");
  const run=await generate(page);
  const local=run.candidates.local;
  assert.deepEqual(local.other_nets,["GND"]);
  assert(local.preserved_nets.includes("BAT"));
  assert.equal(local.routing_impact.changed.GND.pad_conflict.pad,"R5.1");
  await page.locator('[data-key="GND"]').click();
  await page.getByRole("button",{name:/定位原线干涉处 R5.1/}).click();
  await page.waitForSelector('#bf-board [data-conflict="R5.1"]');
  const bounds=await page.locator("#bf-board").evaluate(b=>b.getAttribute("viewBox").split(/\s+/).map(Number));
  const [x,y]=local.routing_impact.changed.GND.pad_conflict.pad_xy_mm;
  const [u,v]=local.routing_impact.changed.GND.pad_conflict.xy_mm;
  const near=page.locator('#bf-board [data-nearest="R5.1"]');
  const xy=await near.evaluate(n=>[n.cx.baseVal.value,48-n.cy.baseVal.value]);
  assert(Math.hypot(xy[0]-u,xy[1]-v)<1e-5);
  assert.ok(Math.abs(bounds[0]+bounds[2]/2-x)<1e-5 && Math.abs(bounds[1]+bounds[3]/2-(48-y))<1e-5);
  await capture(page,"protected-BAT");
  const rejected=await call(page,"reject","review");
  log({step:"clearance-focus",id:run.id,pad:"R5.1",x,y,kept:"BAT",state:rejected.status,...audit(rejected,"local")});
}
async function exerciseModel(page) {
  await page.selectOption("#bf-model","local");
  await page.fill("#bf-wish","使用单灯模板，将 S1 移到 (31,45)，其他窗口不动。");
  const step=await call(page,"plan","plan");
  assert.equal(step.model,modelName);
  assert.equal(step.template,"single");
  assert.equal(await page.inputValue("#bf-case"),"C");
  assert.deepEqual(step.requested_moves_mm.S1.to,[31,45]);
  await capture(page,"model-template");
  const first=await call(page,"confirm","confirm");
  assert.deepEqual(first.candidates.panel.moved,["S1"]);
  log({step:"local-template",id:first.id,model:step.model,...audit(first,"panel")});
  await call(page,"reject","review");
  await select(page,"B");
  await page.selectOption("#bf-model","local");
  await page.fill("#bf-wish","保留原壳，锁定面板和安装孔。X=40–44，Y=22–26，限高 2 mm，尽量少动器件和布线。");
  const second=await generate(page);
  assert.equal(second.plan.model,modelName);
  assert.deepEqual(second.candidates.local.moved,["C3"]);
  await page.locator('[data-key="C3"]').click();
  await capture(page,"model-C3");
  const accepted=await call(page,"accept","review");
  const restored=await call(page,"rollback","review");
  assert.equal(restored.current_hash,second.baseline.hash);
  log({step:"local-review-rollback",id:second.id,model:second.plan.model,restored:restored.current_hash,...audit(accepted,"local")});
}
async function exercise(page,context,port) {
  const loadCheck=async p=>{
    await p.waitForLoadState("networkidle");
    assert.equal((await inspect(p)).overflow.length,0);
  };
  const drag=async(sel,dx,dy)=>{
    const rect=await page.locator(sel).boundingBox();
    const scale=await page.locator("#bf-board").evaluate(s=>s.getScreenCTM().a);
    const x=rect.x+rect.width/2,y=rect.y+rect.height/2;
    await page.mouse.move(x,y);
    await page.mouse.down();
    await page.mouse.move(x+dx*scale,y-dy*scale,{steps:8});
    await page.mouse.up();
  };
  const startX=Number(await page.inputValue("#bf-x"));
  await page.click("#bf-lock");
  await drag("[data-ring]",1,-0.5);
  assert.equal(Number(await page.inputValue("#bf-x")),startX);
  await page.click("#bf-lock");
  await drag("[data-ring]",1,-0.5);
  assert.equal(Number(await page.inputValue("#bf-x")),startX+1);
  await page.click("#bf-undo");
  assert.equal(Number(await page.inputValue("#bf-x")),startX);
  await drag("[data-ring]",1,-0.5);
  await capture(page,"A-drag");
  const planA=await call(page,"plan","plan");
  await capture(page,"A-plan");
  const a=await call(page,"confirm","confirm");
  const arow=a.candidates.panel;
  assert.equal(Object.values(planA.items).filter(p=>p.group).length,8);
  assert.equal(a.recommended,"panel");
  assert.equal(arow.moved.length,8);
  assert(a.candidates.radial.moved.length>arow.moved.length);
  assert(Math.max(...Object.values(arow.checks.center_offsets_mm))<=0.1);
  await loadCheck(page);
  await capture(page,"A-result");
  await call(page,"show-radial","detail");
  assert(Math.max(...Object.values(a.candidates.radial.checks.center_offsets_mm))<=0.1);
  await capture(page,"A-radial");
  log({step:"A-alternate",id:a.id,moved:a.candidates.radial.moved,...audit(a,"radial")});
  await call(page,"show-panel","detail");
  const rejected=await call(page,"reject","review");
  assert.equal(rejected.status,"rejected");
  log({step:"A-drag-undo-reject",id:a.id,dx:1,dy:-0.5,...audit(rejected,"panel")});
  await select(page,"C");
  const s1=page.locator("#bf-x");
  await s1.fill("18.5");
  await page.click("#bf-place");
  const message=await page.innerText("#bf-error");
  assert(message.includes("S1")&&message.includes("D2"));
  assert(await page.isDisabled("#bf-plan"));
  await capture(page,"C-overlap");
  await s1.fill("31");
  await page.click("#bf-place");
  await page.click("#bf-lock");
  const c=await generate(page);
  assert.equal(await page.locator("#bf-make-copy").count(),0);
  const chosen=await call(page,"accept","review");
  assert.equal(chosen.status,"accepted");
  const ch=audit(chosen,"panel");
  assert.notEqual(ch.head,ch.source);
  await capture(page,"C-accepted");
  if(c.candidates.keep) {
    await call(page,"show-keep","detail");
    assert.equal(await page.locator("#bf-make-copy").count(),0);
    await call(page,"show-panel","detail");
  }
  const handoff=await call(page,"make-copy","editable-copy");
  const file=handoff.project;
  assert.equal(await page.innerText("#bf-copy-index"),file);
  assert.equal(handoff.hash,ch.head);
  const relative=path.relative(path.join(dir,"projects","boardfit","editable"),file);
  assert(!relative.startsWith("..")&&!path.isAbsolute(relative)&&file.endsWith(".eprj3"));
  assert.equal(fs.statSync(file).nlink,1);
  audit({...chosen,current_project:file},"panel");
  const receipt=path.join(path.dirname(path.dirname(file)),"handoff.json");
  assert.equal(JSON.parse(fs.readFileSync(receipt,"utf8")).hash,ch.head);
  await capture(page,"C-editable");
  // Persist a harmless, reversible whitespace edit in the independent test copy only.
  const unchanged=fs.readFileSync(file);
  fs.appendFileSync(file,"\n");
  const modifiedIndex=fs.readFileSync(file);
  assert.equal(modifiedIndex.length,unchanged.length+1);
  assert.deepEqual(JSON.parse(unchanged),JSON.parse(modifiedIndex));
  await page.reload();
  await page.waitForSelector("#bf-rollback");
  const fresh=await call(page,"restart","open");
  assert.equal(fresh.items.S1.x,31);
  assert.equal(fresh.items.S1.locked,true);
  assert(await page.isDisabled("#bf-x"));
  await page.click("#bf-lock");
  assert(await page.isEnabled("#bf-x"));
  await page.click("#bf-undo");
  assert(await page.isDisabled("#bf-x"));
  await call(page,"history","history");
  await page.locator('[data-review="'+c.id+'"]').click();
  await page.waitForSelector("#bf-rollback");
  log({step:"C-lock-reopen-unlock-undo",id:c.id,x:fresh.items.S1.x});
  const rollback=await call(page,"rollback","review");
  assert.equal(rollback.status,"rolled_back");
  const restored=audit(rollback,"panel");
  assert.equal(restored.source,restored.head);
  assert.equal(await page.locator("#bf-make-copy").count(),0);
  assert.deepEqual(fs.readFileSync(file),modifiedIndex);
  log({step:"editable-copy",id:c.id,source:ch.source,accepted:ch.head,restored:restored.head,
    index:path.relative(dir,file).replaceAll("\\","/"),files:handoff.files});
  await capture(page,"C-restored");
  await page.click("#bf-timeline summary");
  const actions=await page.locator("#bf-timeline .event").evaluateAll(events=>events.map(e=>e.dataset.action));
  assert.deepEqual(actions,["rollback","accept","saved"]);
  await page.locator("#bf-timeline .event").last().scrollIntoViewIfNeeded();
  await capture(page,"C-timeline");
  log({step:"rollback-timeline",id:c.id,actions});
  log({step:"C-overlap-correct-accept-refresh-rollback",id:c.id,message,accepted:ch.head,...restored});
  await page.click("#bf-reuse");
  await page.waitForSelector(".zone");
  await capture(page,"B-constraints");
  await page.fill("#bf-find","c3");
  await page.press("#bf-find","Enter");
  assert.match(await page.innerText("#bf-inspect"),/5\.5 mm/);
  await capture(page,"B-height");
  await page.click("#bf-panel");
  const b=await generate(page);
  const local=b.candidates.local, full=b.candidates.full;
  assert(local.moved.length<full.moved.length&&local.changed_nets.length<full.changed_nets.length);
  await loadCheck(page);
  await capture(page,"B-diff");
  await page.click('[data-key="C3"]');
  assert.match(await page.innerText("#bf-inspect"),/C3/);
  await capture(page,"B-C3");
  await page.click('[data-key="RAMP"]');
  assert.match(await page.innerText("#bf-inspect"),/RAMP/);
  await capture(page,"B-RAMP");
  await page.click("#bf-inspect summary");
  assert.match(await page.innerText("#bf-inspect"),/移除.*宽/);
  await page.selectOption("#bf-layer","2");
  assert.equal(await page.locator('#bf-board [data-layer="1"]').count(),0);
  assert.ok(await page.locator('#bf-board [data-layer="2"]').count()>0);
  await page.selectOption("#bf-layer","0");
  log({step:"search-and-layer-filter",id:b.id});
  const kept=b.candidates.keep;
  assert(kept && kept.comparison.same_poses && kept.comparison.also_preserved.includes("RAMP"));
  await call(page,"show-keep","detail");
  await page.click('[data-key="RAMP"]');
  await page.locator("#bf-inspect").getByRole("button",{name:/定位保留线/}).click();
  assert.equal(await page.locator('#bf-board [data-contact="C3.1"]').count(),1);
  assert.match(await page.innerText("#bf-inspect"),/0\.0075 mm/);
  await capture(page,"B-contact");
  log({step:"kept-contact",id:b.id,comparison:kept.comparison,measured:kept.checks.contact_review});
  await call(page,"show-full","detail");
  await capture(page,"B-full");
  assert.match(await page.innerText("#bf-inspect"),/整体/);
  await call(page,"show-local","detail");
  log({step:"B-locate-diff",id:b.id,local:audit(b,"local"),full:audit(b,"full")});
  const openImported=async(p,y,shell=b.baseline.spec)=>{
    await p.goto(base+"/");
    await p.waitForSelector("#bf-board [data-ring]");
    await select(p,"import");
    await p.fill("#bf-project",b.baseline.project);
    await p.fill("#bf-shell",shell);
    await call(p,"load","open");
    if(y===18) await p.check("#bf-retrace");
    await p.click("#bf-add");
    for(const [key,v] of Object.entries({max_x:44,min_x:40,min_y:y})) {
      await p.fill('[aria-label$=" '+key+'"]',String(v));
      await p.keyboard.press("Tab");
    }
    return generate(p);
  };
  const tab1=await context.newPage(),tab2=await context.newPage();
  const first=await openImported(tab1,22);
  const second=await openImported(tab2,18);
  await capture(tab2,"B2-diff");
  const branch=second.candidates.retrace;
  assert(branch.comparison.same_poses);
  await call(tab2,"show-retrace","detail");
  for(const net of branch.other_nets) {
    await tab2.locator('[data-key="'+net+'"]').click();
    assert.match(await tab2.innerText("#bf-inspect"),/其他受影响网络/);
  }
  await capture(tab2,"B2-retrace");
  log({step:"B2-same-poses",comparison:branch.comparison,other:branch.other_nets});
  await call(tab2,"show-local","detail");
  assert.equal(first.key,second.key);
  assert.equal(first.generation,second.generation);
  assert.notDeepEqual(first.candidates.local.alternatives[0].poses,second.candidates.local.alternatives[0].poses);
  // Reopen both pending reviews before the write. Switching a drawing in
  // either observer must update the decision buttons without a page reload.
  const observe=async id=>{
    const watcher=await context.newPage();
    await watcher.goto(base+"/");
    await watcher.waitForSelector("#bf-board [data-ring]");
    await call(watcher,"history","history");
    await watcher.locator('[data-review="'+id+'"]').click();
    await watcher.waitForSelector("#bf-accept");
    return watcher;
  };
  const selected=await observe(first.id),superseded=await observe(second.id);
  const accepted=await call(tab1,"accept","review");
  const baseline=audit(accepted,"local");
  const viewed=await call(selected,"show-full","detail");
  assert.match(await selected.innerText("#bf-output"),/已选择局部方案。正在查看整体方案/);
  assert.equal(await selected.locator("#bf-accept").count(),0);
  assert(await selected.isVisible("#bf-rollback"));
  assert.equal(await selected.locator(".report-path").first().innerText(),accepted.current_project);
  const outdated=await call(superseded,"show-retrace","detail");
  assert.match(await superseded.innerText("#bf-output"),/基准已更新，本次结果只供查阅/);
  assert.equal(await superseded.locator("#bf-accept,#bf-rollback").count(),0);
  assert.equal(await superseded.locator(".report-path").first().innerText(),accepted.current_project);
  assert.deepEqual(viewed.events,outdated.events);
  assert.equal(viewed.events.at(-1).current,baseline.head);
  await capture(selected,"B-switched-choice");
  await capture(superseded,"B-switched-stale");
  await superseded.close();
  const stale=await call(tab2,"accept","review",409);
  assert.match(stale.error,/基准已更新/);
  assert.deepEqual(audit(accepted,"local"),baseline);
  await capture(tab2,"B-stale");
  log({step:"two-tabs-stale-409",first:first.id,second:second.id,error:stale.error,...baseline});
  await stop(true);
  await start(port);
  await tab1.reload();
  await tab1.waitForSelector("#bf-rollback");
  await page.reload();
  await page.waitForSelector("#bf-accept");
  assert.match(await page.innerText("#bf-output"),/待选择/);
  await tab2.reload();
  await tab2.getByText(/基准已更新/).first().waitFor();
  assert.equal(await tab2.locator("#bf-accept").count(),0);
  await capture(tab1,"B-restart");
  // A completely new tab, with no session storage, must recover the same
  // reviewed project and the pending version after restarting the service.
  const reopened=await context.newPage();
  await reopened.goto(base+"/");
  await reopened.waitForSelector("#bf-board [data-ring]");
  assert.equal(await reopened.evaluate(()=>sessionStorage.length),0);
  const records=await call(reopened,"history","history");
  assert.equal(records.reviews.find(r=>r.id===b.id).status,"pending");
  assert.equal(records.reviews.find(r=>r.id===first.id).status,"accepted");
  await capture(reopened,"history");
  await reopened.locator('[data-review="'+first.id+'"]').click();
  await reopened.waitForSelector("#bf-rollback");
  assert.match(await reopened.innerText("#bf-output"),/已接受/);
  const recovered=await call(reopened,"rollback","review");
  assert.equal(recovered.current_hash,baseline.source);
  const undone=await call(selected,"show-local","detail");
  assert.match(await selected.innerText("#bf-output"),/已回滚/);
  assert.equal(await selected.locator("#bf-accept,#bf-rollback").count(),0);
  assert.equal(await selected.locator(".report-path").first().innerText(),recovered.current_project);
  assert.equal(undone.events.at(-1).current,recovered.current_hash);
  log({step:"switch-after-commit",first:first.id,second:second.id,selected:viewed.review,
    superseded:outdated.review,rolledBack:undone.review,accepted:baseline.head,restored:recovered.current_hash});
  await selected.close();
  await call(tab1,"rollback","review",409);
  await reopened.close();
  log({step:"empty-session-history-rollback",id:first.id,reviewCount:records.reviews.length});
  log({step:"server-restart-accepted-and-pending",accepted:first.id,pending:b.id,restored:recovered.current_hash});
  await tab1.close();await tab2.close();
  // This separate measurement is disposable. Neither the source nor any
  // stored enclosure spec is modified during the test.
  const extra=await context.newPage();
  const measurement=path.join(dir,"temporary-measurement.json");
  fs.copyFileSync(b.baseline.spec,measurement,fs.constants.COPYFILE_EXCL);
  const archived=await openImported(extra,22,measurement);
  const pristine=audit(archived,"local");
  fs.appendFileSync(measurement,"\n");
  const edited=await call(extra,"accept","review",409);
  assert.match(edited.error,/原壳/);
  await extra.reload();
  await extra.getByText(/本次结果只供查阅/).first().waitFor();
  assert.equal(await extra.locator("#bf-accept").count(),0);
  await extra.locator('[data-key="RAMP"]').click();
  assert.match(await extra.innerText("#bf-inspect"),/RAMP/);
  await capture(extra,"stale-shell");
  assert.deepEqual(audit(archived,"local"),pristine);
  log({step:"stale-measurement-readonly",id:archived.id,error:edited.error,...pristine});
  await extra.close();
  await page.click("#bf-new");
  await page.waitForSelector("#bf-board [data-ring]");
  for(const [width,height] of [[1280,720],[1024,768],[820,900],[390,844]]) {
    await page.setViewportSize({width,height});
    const info=await inspect(page);
    log({step:"viewport",width,height,overflow:info.overflow});
    await capture(page,"size-"+width);
    assert.deepEqual(info.overflow,[]);
  }
  await page.setViewportSize({width:1360,height:860});
  await page.fill("#bf-wish","板框 80×50 mm，灯环整体向右 1 mm、向下 0.5 mm");
  const resized=await call(page,"plan","plan");
  assert.deepEqual(resized.board_size_mm,[80,50]);
  assert.equal(await page.inputValue("#bf-w"),"80");
  assert.equal(await page.inputValue("#bf-h"),"50");
  const wider=await call(page,"confirm","confirm");
  await page.waitForSelector("#bf-reject");
  log({step:"NL-board-resize",id:wider.id,size:wider.plan.board_size_mm,...audit(wider,"panel")});
  await call(page,"show-radial","detail");
  const radial=await call(page,"accept","review");
  assert.equal(radial.choice,"radial");
  assert.equal(radial.current_hash,wider.candidates.radial.hash);
  const originalRing=await call(page,"rollback","review");
  assert.equal(originalRing.current_hash,wider.baseline.hash);
  log({step:"radial-accept-rollback",id:radial.id,...audit(originalRing,"radial")});
  await exerciseClassic(page);
}
async function exerciseClassic(page) {
  await page.click('a[href="/?classic=1"]');
  await page.waitForSelector("#wish-form",{state:"attached"});
  await page.waitForLoadState("networkidle");
  assert.equal(await page.locator("#bf-board").count(),0);
  assert.match(await page.innerText("#side-model"),/外部模型已禁用/);
  assert.equal(await page.inputValue("#model-choice"),"mode:mock");
  const isolated=await page.evaluate(async()=>{
    const paths=["providers/models","providers/ping","providers/fake/test","eval-saved","wish"];
    return Promise.all(paths.map(async path=>{
      const response=await fetch("/api/"+path,{
        method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({model_mode:"active"})
      });
      return {path,status:response.status,code:(await response.json()).code};
    }));
  });
  assert(isolated.every(r=>r.status===403&&r.code==="offline_models"));
  log({step:"classic-ready",title:await page.title(),isolated});
}

