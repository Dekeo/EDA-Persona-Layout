/* Smoke-check the double-clickable evidence file with Chrome offline. */
const {chromium}=require("playwright");
const {pathToFileURL,fileURLToPath}=require("node:url");
const fs=require("node:fs");
const path=require("node:path");
const {createHash}=require("node:crypto");
const assert=require("node:assert/strict");
const root=path.resolve(process.argv[2]||"outputs/boardfit");
const errors=[],network=[];
async function checkEvidenceReturn(p,home){
  // A fresh navigation rather than the browser's back-forward cache must
  // preserve state too. Follow a real JSON link from the chosen candidate.
  await p.goto(home+"?return");
  if(await p.locator("#quick button").count()<3) return null;
  await p.locator("#quick button").last().focus();
  await p.keyboard.press("Enter");
  await p.locator("#case-links a").last().click();
  await p.locator("#case-B2").getByRole("button",{name:"查看B2的工程与差异"}).click();
  assert.equal(await p.inputValue("#part"),"LEDK");
  await p.selectOption("#layer","2");
  const other=p.locator("#project-files .fileline").filter({hasText:"同位置重布"});
  await Promise.all([p.waitForURL(/diff[.]json$/),other.getByRole("link",{name:"逐网差异",exact:true}).click()]);
  assert.match(await p.innerText("body"),/LEDK/);
  await p.goBack();
  await p.locator("#drawing g").first().waitFor();
  assert.match(await p.innerText("#case-name"),/^B2/);
  assert.equal(await p.inputValue("#layer"),"2");
  assert.equal(await p.inputValue("#part"),"LEDK");
  assert.equal(await p.innerText("#comparison [aria-pressed=true]"),"同位置重布");
  await p.locator("#location summary").click();
  await p.locator("#location [data-geometry]").first().click();
  const filters=p.locator(".matrix-search");
  if(await filters.count()){
    await filters.locator("input").fill("LEDK");
    await filters.locator("select").nth(0).selectOption("other");
    await filters.locator("select").nth(1).selectOption("time");
  }
  const read=()=>p.evaluate(()=>({
    board:document.getElementById("case-name").textContent,
    choice:document.querySelector("#comparison [aria-pressed=true]").textContent,
    layer:document.getElementById("layer").value,
    net:document.getElementById("part").value,
    open:document.querySelector("#location details")?.open,
    zoom:document.querySelector("#drawing").getAttribute("viewBox"),
    filtered:document.querySelector(".matrix-search [role=status]")?.textContent
  }));
  const before=await read();
  const report=other.getByRole("link",{name:"改线原因",exact:true});
  await Promise.all([p.waitForURL(/routing-impact[.]json$/),report.click()]);
  assert((await p.innerText("body")).includes(before.net));
  await p.goBack();
  await p.locator("#drawing g").first().waitFor();
  assert.deepEqual(await read(),before);
  const control=p.locator("#comparison").getByRole("button",{name:"局部",exact:true});
  await control.focus();
  await p.keyboard.press("Enter");
  assert.equal(await p.locator("#comparison :focus").innerText(),"局部");
  assert.match(await p.innerText("#project-files [aria-current]"),/局部 · 当前/);
  assert.match(before.board,/B2/);
  assert.equal(before.net,"LEDK");
  assert(before.open&&before.zoom);
  return {first:"B2 / 同位置重布 / LEDK / 底层",second:before};
}
async function checkCopyActions(p) {
  // Observe text inside this one test tab. Do not change the system clipboard.
  await p.evaluate(()=>{
    const writes=[];
    const buffer={writes,denied:false,async writeText(s){
      if(this.denied) throw new Error("Clipboard permission disabled for test");
      writes.push(s);
    }};
    Object.defineProperty(navigator,"clipboard",{value:buffer});
  });
  const launch=await p.innerText("#launch"),repeat=await p.innerText("#repeat");
  assert.match(launch,/ui --output-root outputs\/boardfit\/workbench$/);
  assert.match(repeat,/boardfit --case all --out outputs\/boardfit\/replay$/);
  for(const action of ["launch","repeat"]) {
    const cmd=p.locator("[data-copy="+action+"]");
    await cmd.click();
    assert.equal(await cmd.textContent(),"已复制");
  }
  const file=await p.locator("#project-files .project-index").first().textContent();
  const target=path.join(root,file);
  const button=p.locator("#project-files .fileline button").first();
  await button.click();
  const writes=await p.evaluate(()=>navigator.clipboard.writes);
  assert.deepEqual(writes,[launch,repeat,target]);
  assert(fs.existsSync(target)&&target.endsWith(".eprj3"));
  await p.evaluate(()=>{navigator.clipboard.denied=true;});
  await p.locator("[data-copy=repeat]").click();
  assert.equal(await p.evaluate(()=>getSelection().toString()),repeat);
  await button.click();
  assert.equal(await p.evaluate(()=>getSelection().toString()),target);
  assert.equal(await button.innerText(),"按 Ctrl+C");
  const handoff=await p.locator("#local-proof").count();
  if(handoff){
    await p.locator('#launch-tip a[href="#local-proof"]').click();
    const proof=await p.innerText("#local-proof");
    assert.match(proof,/复核验收\.cmd/);
    assert.match(proof,/位姿、网表和铜线一致/);
  }
  const sampleFiles=new Set();
  const trial=await p.evaluate(()=>window.boardfitEvidence.editable);
  if(trial) {
    await p.evaluate(()=>{navigator.clipboard.denied=false;});
    await p.locator('#launch-tip a[href="#project-files"]').click();
    for(const [id,options] of Object.entries(trial.cases)){
      await p.locator("#cases-nav button").filter({hasText:new RegExp("^"+id+"\\s")}).click();
      assert.equal(await p.locator("#comparison button").count(),Object.keys(options).length);
      for(const [i,row] of Object.values(options).entries()){
        await p.locator("#comparison button").nth(i).click();
        const sample=p.locator("#project-files .editable-sample");
        assert.equal(await sample.locator(".sample-index").innerText(),row.index);
        await sample.locator("button").click();
        const copied=await p.evaluate(()=>navigator.clipboard.writes.at(-1));
        assert.equal(copied,path.join(root,row.index));
        assert(fs.existsSync(copied)&&copied.endsWith(".eprj3"));
        assert(!sampleFiles.has(copied));
        sampleFiles.add(copied);
      }
    }
  }
  const receipts=await p.locator("#editable-evidence").count();
  if(receipts) {
    await p.locator("#editable-evidence summary").click();
    assert.equal(await p.locator("#editable-evidence tr").count(),4);
    assert.match(await p.innerText("#editable-evidence"),/独立编辑与回滚/);
  }
  return {commands:2,index:1,manual:2,editable:sampleFiles.size,receipt:!!receipts,local_summary:Boolean(handoff),system_clipboard:false};
}
async function main(){
  const browser=await chromium.launch({channel:"chrome",headless:true,
    args:["--no-first-run","--disable-background-networking","--disable-sync","--disable-extensions","--host-resolver-rules=MAP * ~NOTFOUND"]});
  try {
    const context=await browser.newContext({offline:true,locale:"zh-CN",viewport:{width:1440,height:920}});
    const p=await context.newPage();
    p.on("pageerror",e=>errors.push(e.message));
    p.on("console",m=>{if(m.type()==="error") errors.push(m.text());});
    p.on("request",r=>{if(!r.url().startsWith("file:"))network.push(r.url());});
    await p.goto(pathToFileURL(path.join(root,"验收入口.html")).href,{waitUntil:"load"});
    assert.equal(errors.length,0,errors.join(","));
    await p.locator("svg#drawing g[data-part]").first().waitFor({timeout:5000});
    const links=new Set(),indices=new Set();
    async function inspectTargets(){
      const attrs=await p.evaluate(()=>Array.from(document.querySelectorAll("[href], [src]"),n=>n.getAttribute("href")||n.getAttribute("src")));
      for(const url of attrs) {
        if(url.startsWith("#")){assert.equal(await p.locator(url).count(),1,url);continue;}
        assert(!url.includes(":")&&!url.startsWith("/")&&!url.startsWith("\\"),"reference must be relative");
        const f=fileURLToPath(new URL(url,p.url()));
        assert(!path.relative(root,f).startsWith(".."),url);
        assert(fs.existsSync(f),url);
        links.add(url);
      }
      const files=await p.locator("#project-files p.project-index").allTextContents();
      assert(files.length>1,"missing candidate project index");
      for(const file of files){
        assert(file.endsWith(".eprj3")&&fs.existsSync(path.join(root,file)),file);
        indices.add(file);
      }
    }
    await inspectTargets();
    await p.evaluate(async()=>{await Promise.all([...document.images].map(img=>{img.loading="eager";return img.decode();}));});
    const header=await p.innerText("#lead");
    await p.screenshot({path:path.join(root,"验收首页.png")});
    const stages=await p.evaluate(()=>Object.keys(window.boardfitEvidence.round?.steps||{}).length);
    const language=await p.evaluate(()=>window.boardfitEvidence.language?.mock?.length||0);
    if(language) {
      const rows=p.locator("#language tr");
      assert.equal(await rows.count(),language+1);
      assert.match(await rows.nth(1).innerText(),/灯环中心/);
      const column=(await rows.nth(0).locator("th").allTextContents()).indexOf("位姿和铜线摘要");
      assert(column>0);
      const fingerprint=await rows.nth(1).locator("td").nth(column).innerText();
      assert.match(fingerprint,/^[a-f0-9]{12}$/);
      assert.equal(fingerprint,await rows.nth(5).locator("td").nth(column).innerText());
      if(language>=8) {
        assert.match(await rows.nth(7).innerText(),/锁定 13 网/);
        assert.match(await rows.nth(8).innerText(),/优先 RAMP/);
      }
      if(language>=10) {
        assert.match(await rows.nth(9).innerText(),/只锁尺寸/);
        assert.match(await rows.nth(10).innerText(),/锁定 1 网.*RAMP/s);
      }
      if(await p.evaluate(()=>!!window.boardfitEvidence.language.local)) {
        assert.equal(await p.locator("#language table a").count(),4*language);
        assert.match(await p.innerText("#language"),/回读一致/);
      }
    }
    if(stages) {
      const details=p.locator("#checks details").filter({hasText:"空目录彩排与分步日志"});
      await details.locator("summary").click();
      assert.equal((await details.locator("tr").count())-1,stages);
      await details.locator("summary").click();
    }
    if(await p.evaluate(()=>window.boardfitEvidence.legacy!==null)) {
      assert.equal(await p.locator("#legacy button").count(),3);
      const gauges=await p.evaluate(()=>window.boardfitEvidence.legacy.gauges);
      assert.equal(await p.locator("#legacy img").count(),gauges?5:3);
      if(gauges) {
        assert.equal(await p.locator("#legacy table tr").count(),4);
        assert.match(await p.innerText("#legacy"),/0\.32 \/ 0\.68/);
      }
      assert.match(await p.innerText("#legacy"),/C3.*缺少尺寸/);
      for(const link of await p.locator("#legacy .fileline a").all()) {
        assert(fs.existsSync(path.join(root,await link.getAttribute("href"))));
      }
    }
    for(const id of ["C3","RAMP"]){
      await p.locator("#focus-list").getByRole("button",{name:id,exact:true}).click();
      assert((await p.innerText("#location")).includes(id));
    }
    const marks=async(net,stats)=>{
      const tones=new Set();
      for(const [state,count] of Object.entries({
        preserved:stats.intact,removed:stats.before-stats.intact,added:stats.after-stats.intact
      })) {
        const lines=p.locator('#drawing [data-copper-state="'+state+'"] [data-net="'+net+'"]');
        assert.equal(await lines.count(),count,net+" "+state);
        if(count) tones.add(await lines.first().evaluate(el=>el.getAttribute(el.tagName==="line"?"stroke":"fill")));
      }
      assert.equal(tones.size,1+Number(stats.before>stats.intact)+Number(stats.after>stats.intact));
      assert.match(await p.innerText(".legend span"),/淡蓝保留/);
    };
    const counts=await p.evaluate(()=>window.boardfitEvidence.cases.B.candidates.local.impact.record_retention.RAMP);
    assert(counts.intact>0&&counts.intact<counts.after);
    await marks("RAMP",counts);
    await p.click("#location summary");
    assert.match(await p.innerText("#location"),/新增.*宽/);
    assert.match(await p.innerText("#location"),/最小线宽/);
    const tracked=await p.locator("#location [data-geometry]").evaluateAll(items=>{
      const first=pattern=>items.find(r=>pattern.test(r.textContent))?.dataset.geometry;
      return [first(/移除.*宽/),first(/新增.*宽/),first(/过孔.*孔径/)].filter(Boolean);
    });
    assert.equal(tracked.length,3);
    for(const key of tracked){
      await p.locator('#location button[data-geometry="'+key+'"]').click();
      assert.equal(await p.locator('#drawing g[data-geometry="'+key+'"]').count(),1);
      const located=await p.locator("#drawing").evaluate((el,id)=>{
        const [side,index]=id.split("-");
        const scene=window.boardfitEvidence.cases.B;
        const records=scene.candidates.local.diff.routing.changes.RAMP[side==="after"?"added":"removed"];
        const item=[...records.tracks,...records.vias][Number(index)];
        const [x,y]=item.center||item.start.map((v,i)=>(v+item.end[i])/2);
        const bounds=el.viewBox.baseVal;
        return Math.abs(x-bounds.x-bounds.width/2)<1e-5&&Math.abs(scene.drawings.baseline.height-y-bounds.y-bounds.height/2)<1e-5;
      },key);
      assert(located,"copper geometry position "+key);
    }
    await p.locator("#location").getByRole("button",{name:"C3",exact:true}).click();
    assert.match(await p.innerText("#location"),/C3.*mm/);
    await p.fill("#part","ramp");
    await p.press("#part","Enter");
    assert.match(await p.innerText("#location"),/RAMP/);
    for(const layer of [1,2]){
      await p.selectOption("#layer",String(layer));
      assert.equal(await p.locator('#drawing [data-layer="'+(3-layer)+'"]').count(),0);
      assert(await p.locator('#drawing [data-layer="'+layer+'"]').count()>0);
    }
    await p.selectOption("#layer","0");
    await p.locator("#comparison").getByRole("button",{name:"留线"}).click();
    await p.locator("#location").getByRole("button",{name:/定位保留线/}).click();
    assert.equal(await p.locator('#drawing [data-contact="C3.1"]').count(),1);
    await marks("RAMP",await p.evaluate(()=>window.boardfitEvidence.cases.B.candidates.keep.impact.record_retention.RAMP));
    assert.match(await p.innerText("#location"),/RAMP.*0\.0075 mm/);
    await p.screenshot({path:path.join(root,"保留线与焊盘.png")});
    await p.locator("#comparison").getByRole("button",{name:"整体"}).click();
    assert.match(await p.innerText("#location"),/整体/);
    for(const id of ["B2","A","C","B"]) {
      await p.locator("#cases-nav button").filter({hasText:new RegExp("^"+id+"\\s")}).click();
      assert((await p.innerText("#case-name")).startsWith(id+"　"));
      await inspectTargets();
      if(id==="B2") {
        await p.locator("#comparison").getByRole("button",{name:"同位置重布"}).click();
        const other=await p.evaluate(()=>window.boardfitEvidence.cases.B2.candidates.retrace.other_nets);
        for(const net of other){
          await p.locator("#focus-list").getByRole("button",{name:net,exact:true}).click();
          assert.match(await p.innerText("#location"),/其他受影响网络/);
        }
        await p.screenshot({path:path.join(root,"同位置重布.png")});
      }
      if(id==="A") {
        if(await p.evaluate(()=>Boolean(window.boardfitEvidence.cases.A.candidates.radial))) {
          await p.locator("#comparison").getByRole("button",{name:"随环"}).click();
          assert.match(await p.innerText("#location"),/随环/);
        }
        const windows=p.locator("#examples details").filter({hasText:"核对八个窗口"});
        await windows.locator("summary").click();
        assert.equal(await windows.locator("table tr").count(),9);
      }
      if(id==="C"&&stages) {
        const events=p.locator("#examples details").filter({hasText:"核对操作时间线"});
        await events.locator("summary").click();
        const rows=events.locator("table tr");
        assert.equal(await rows.count(),4);
        assert.equal(await rows.nth(1).locator("td").last().innerText(),await rows.nth(3).locator("td").last().innerText());
        assert.notEqual(await rows.nth(1).locator("td").last().innerText(),await rows.nth(2).locator("td").last().innerText());
      }
      for(const name of ["原板","候选","差异"]) {
        await p.locator("#modes").getByRole("button",{name}).click();
        assert(await p.locator("#drawing [data-part]").count()>=24);
      }
    }
    const casesProjects=indices.size;
    const late=await p.evaluate(()=>window.boardfitEvidence.recovery?.interleave?.records?.length||0);
    if(late) {
      const changes=p.locator("#during-commit");
      await changes.locator("summary").click();
      assert.equal(((await changes.locator("tr").count())-1)*3,late);
      assert.equal(await changes.locator("td .good").count(),late);
      assert.match(await changes.innerText(),/当前工程回到原板/);
      await changes.locator("summary").click();
    }
    const scenes=await p.locator("#stress [data-scene]").evaluateAll(els=>els.map(n=>n.dataset.scene));
    assert.equal(scenes.length,await p.evaluate(()=>Object.keys(window.boardfitEvidence.stressViews).length));
    let conflicts=0,posts=0,plated=0,meters=0;
    let contactViews=0;
    if(scenes.includes("contact-base")){
      const table=p.locator("#fixed-contacts");
      const buttons=table.getByRole("button");
      contactViews=await buttons.count();
      assert.equal(contactViews,scenes.filter(k=>k.startsWith("contact-")).length);
      for(let i=0;i<contactViews;i++){
        await buttons.nth(i).click();
        assert.equal(await p.locator('#drawing [data-contact="C3.2"]').count(),1);
        assert.match(await p.innerText("#location"),/GND.*几何保留/);
        assert(await p.locator('#drawing [data-copper-state="preserved"] [data-net="GND"]').count()>0);
        assert.equal(await p.locator('#drawing [data-copper-state="added"] [data-net="GND"]').count(),0);
        if(i===0) await p.screenshot({path:path.join(root,"沿原线避让.png")});
      }
      if(await p.evaluate(()=>window.boardfitEvidence.stress.rows.some(r=>r.key==="contact-short"))) assert.match(await table.innerText(),/原板净距 -0\.09 mm/);
    }
    if(scenes.includes("post-track")) {
      const rows=await p.evaluate(()=>window.boardfitEvidence.stress.rows.filter(r=>r.pair).length);
      assert.equal(await p.locator("#post-perf tr").count(),rows+1);
      if(scenes.includes("post-channel")) assert.match(await p.innerText("#post-perf"),/未布通/);
      await p.getByRole("button",{name:"定位 M9 与 LEDK"}).click();
      const mark=p.locator('#drawing [data-conflict="M9"]');
      assert.match(await mark.textContent(),/禁区 R5.*-0\.625/);
      assert.match(await p.innerText("#tradeoff"),/LEDK 净距 -0\.625 → 3\.125 mm/);
      await p.screenshot({path:path.join(root,"安装禁区定位.png")});
    }
    if(scenes.includes("slot-four")){
      await p.locator("#slot-results button").first().click();
      assert.equal(await p.locator("#drawing [data-height-zone]").count(),1);
      assert.match(await p.locator('#drawing [data-ruler="value"]').textContent(),/平面间隔 0\.075 mm/);
      assert.equal(await p.locator("#drawing [data-ruler=overview]").count(),1);
      await p.screenshot({path:path.join(root,"加强肋间隔.png")});
    }
    for(const key of scenes) {
      await p.locator('#stress [data-scene="'+key+'"]').click();
      await inspectTargets();
      const entry=await p.evaluate(k=>window.boardfitEvidence.stressViews[k].title,key);
      assert.equal(await p.innerText("#case-name"),entry);
      if(key==="size-only") {
        const table=p.locator("#size-guard");
        await table.getByRole("button",{name:"局部",exact:true}).click();
        assert.match(await p.innerText("#tradeoff"),/RAMP 回读.*候选无过孔/);
        await table.getByRole("button",{name:"整体",exact:true}).click();
        assert.match(await p.innerText("#tradeoff"),/RAMP 回读.*4 个过孔孔径 0\.32 mm、外径 0\.68 mm/);
        assert.match(await p.innerText("#location"),/RAMP/);
      }
      if(key==="flush"){
        await p.locator("#location").getByRole("button",{name:/C3 零余量/}).click();
        assert.match(await p.locator('#drawing [data-ruler="value"]').textContent(),/高度余量 0 mm/);
        assert.match(await p.innerText("#location"),/核对实物尺寸/);
      }
      if(key.startsWith("slot-")){
        const expected=await p.evaluate(k=>window.boardfitEvidence.stressViews[k].candidates.local.checks.height_margins.C3,key);
        await p.locator("#focus-list").getByRole("button",{name:"C3",exact:true}).click();
        assert.equal(await p.locator("#location [data-measure]").count(),expected.length);
        for(const m of expected){
          await p.locator('#location [data-measure="'+m.index+'"]').click();
          const actual=await p.locator("#drawing [data-distance-line]").evaluate(n=>["x1","y1","x2","y2"].map(k=>+n.getAttribute(k)));
          assert.deepEqual(actual,[m.body_point_mm[0],48-m.body_point_mm[1],m.zone_point_mm[0],48-m.zone_point_mm[1]]);
          assert(Math.abs(Math.hypot(actual[2]-actual[0],actual[3]-actual[1])-m.gap_mm)<1e-5);
          meters++;
        }
        if(key==="slot-four"||key==="slot-shift"){
          await p.locator("#comparison").getByRole("button",{name:"网格对照"}).click();
          assert.equal(await p.locator("#drawing [data-height-zone]").count(),0);
          if(key==="slot-shift") {
            assert.match(await p.innerText("#tradeoff"),/CHG/);
            await p.locator("#focus-list").getByRole("button",{name:"CHG",exact:true}).click();
            assert.match(await p.innerText("#location"),/其他受影响网络/);
          }
          await p.locator("#comparison").getByRole("button",{name:"局部"}).click();
        }
      }
      if(key.startsWith("pth-")){
        const proof=await p.evaluate(k=>window.boardfitEvidence.stressViews[k].plated,key);
        assert.match(await p.innerText("#tradeoff"),/合成压力样例/);
        await p.locator("#comparison").getByRole("button",{name:"留线"}).click();
        assert.match(await p.innerText("#tradeoff"),/只移除冲突过孔/);
        await p.locator("#focus-list").getByRole("button",{name:proof.net,exact:true}).click();
        const record=await p.locator("#location [data-records]").innerText();
        assert(record.includes(proof.records.intact+" 条保留原 ID"));
        await p.getByRole("button",{name:"定位同网钻孔 "+proof.pad}).click();
        const actual=await p.locator("#drawing [data-bore] circle").evaluateAll(list=>list.map(n=>[n.cx.baseVal.value,48-n.cy.baseVal.value,n.r.baseVal.value*2]));
        const expected=[[...proof.pad_xy_mm,proof.drill_mm],[...proof.via.center,proof.via.drill]];
        assert.equal(actual.length,2);
        actual.forEach((row,i)=>row.forEach((value,j)=>assert(Math.abs(value-expected[i][j])<1e-5)));
        if(key==="pth-ledk") await p.screenshot({path:path.join(root,"同网钻孔对照.png")});
        plated++;
      }
      if(key.startsWith("post-")){
        if(key==="post-track") {
          await p.locator("#project-files").getByRole("button",{name:"核对结构尺寸与来源"}).click();
          const sheet=p.locator(".bf-dimensions");
          await sheet.getByRole("searchbox").fill("M9");
          assert.equal(await sheet.locator("tbody tr").count(),5);
          await sheet.getByRole("button",{name:/只看待复核/}).click();
          assert.equal(await sheet.locator("tbody tr").count(),3);
          await sheet.locator('[data-field="hole_diameter_mm"] button').click();
          assert.match(await p.innerText("#location"),/安装禁区半径 5 mm/);
        }
        const expected=await p.evaluate(k=>window.boardfitEvidence.stressViews[k].post.mount,key);
        const observed=await p.locator('#drawing [data-post="M9"]').evaluate(c=>[c.cx.baseVal.value,48-c.cy.baseVal.value,c.r.baseVal.value]);
        assert.deepEqual(observed,expected);
        assert.equal(await p.locator("#project-files").getByRole("button",{name:"复制原壳路径"}).count(),1);
        await p.locator("#focus-list").getByRole("button",{name:"M9"}).click();
        assert.match(await p.innerText("#location"),/安装禁区半径 5 mm/);
        const nets=await p.evaluate(k=>window.boardfitEvidence.stressViews[k].post.affected,key);
        if(nets.length){
          await p.locator("#focus-list").getByRole("button",{name:nets[0],exact:true}).click();
        }
        posts++;
      }
      if(key.startsWith("hold-")) {
        await p.locator("#comparison").getByRole("button",{name:"整体"}).click();
        assert.match(await p.innerText("#tradeoff"),/指定保护并回读不变/);
        if(key==="hold-redraw") {
          await p.locator("#comparison").getByRole("button",{name:"同位置重布"}).click();
          assert.match(await p.innerText("#tradeoff"),/LEDK/);
        }
        await p.locator("#comparison").getByRole("button",{name:"局部"}).click();
      }
      const jump=p.locator("#location").getByRole("button",{name:/定位原线干涉处/});
      if(await jump.count()){
        await jump.first().click();
        const check=await p.locator("#drawing").evaluate((b,k)=>{
          const scene=window.boardfitEvidence.stressViews[k],c=scene.candidates[scene.demonstrated];
          const hit=c.impact.changed[c.other_nets[0]].pad_conflict;
          const [x,y]=hit.pad_xy_mm;
          const [u,v,w,h]=b.getAttribute("viewBox").split(/\s+/).map(Number);
          const marker=b.querySelector("[data-nearest]");
          const center=hit.mount_radius_mm||marker&&Math.hypot(marker.cx.baseVal.value-hit.xy_mm[0],scene.drawings.baseline.height-marker.cy.baseVal.value-hit.xy_mm[1])<1e-5;
          return center&&b.querySelector("[data-conflict]")?.dataset.conflict===hit.pad&&
            Math.abs(u+w/2-x)<1e-5 && Math.abs(v+h/2-(scene.drawings.baseline.height-y))<1e-5;
        },key);
        assert(check,"interference locator "+key);
        if(key==="preserve-escape") await p.screenshot({path:path.join(root,"焊盘干涉定位.png")});
        conflicts++;
      }
      if(key==="coupled"){
        await p.locator("#focus-list").getByRole("button",{name:"GND",exact:true}).click();
        const all=await p.evaluate(()=>window.boardfitEvidence.stressViews.coupled.candidates.local.impact.changed.GND.pad_conflicts);
        assert(all.length>1);
        assert.equal(await p.locator("#location [data-interference]").count(),all.length);
        for(const hit of all){
          await p.locator('#location [data-interference="'+hit.pad+'"]').click();
          const point=await p.locator("#drawing [data-nearest]").evaluate(el=>[el.cx.baseVal.value,48-el.cy.baseVal.value]);
          assert(Math.hypot(point[0]-hit.xy_mm[0],point[1]-hit.xy_mm[1])<1e-5);
        }
      }
      await p.locator("#cases-nav a").click();
      assert.equal(new URL(p.url()).hash,"#scene-"+key);
    }
    if(scenes.includes("preserve-escape")) assert(conflicts>=1);
    let matrixSummary=null;
    if(scenes.includes("size-only")&&scenes.includes("contact-base")){
      const matrix=p.locator("#matrix-table");
      const scenarioRows=matrix.locator("tr[id]:visible");
      const filters=p.locator(".matrix-search");
      const keyword=filters.getByRole("searchbox");
      const category=filters.getByRole("combobox",{name:"场景结果"});
      const sort=filters.getByRole("combobox",{name:"场景排序"});
      const reference=await p.evaluate(()=>window.boardfitEvidence.stress.rows.map(r=>({key:r.key,ok:r.ok,other:r.other,seconds:r.seconds,candidate:r.candidate})));
      const visibleKeys=()=>scenarioRows.evaluateAll(rows=>rows.map(r=>r.id.slice("scene-".length)));
      await p.locator('#evidence-nav a[href="#matrix"]').click();
      assert.deepEqual(await visibleKeys(),reference.map(r=>r.key));
      await category.selectOption("blocked");
      assert.deepEqual(await visibleKeys(),reference.filter(r=>r.ok&&!r.candidate).map(r=>r.key));
      await keyword.fill("no-wire");
      assert.deepEqual(await visibleKeys(),["no-wire"]);
      await keyword.fill("TEST_NONE_777");
      assert.match(await filters.innerText(),/没有匹配项/);
      await keyword.fill("");
      await category.selectOption("other");
      await sort.selectOption("time");
      const extra=reference.filter(r=>r.ok&&r.other?.length).sort((a,b)=>b.seconds-a.seconds).map(r=>r.key);
      assert.deepEqual(await visibleKeys(),extra);
      await filters.getByRole("button",{name:"清空筛选"}).click();
      await keyword.fill("contact- GND");
      assert((await visibleKeys()).includes("contact-base"));
      await matrix.locator('[data-scene="contact-base"]').click();
      await p.locator("#cases-nav a").click();
      assert.equal(new URL(p.url()).hash,"#scene-contact-base");
      assert.equal(await keyword.inputValue(),"contact- GND");
      assert(await matrix.locator("#scene-contact-base").isVisible());
      await category.selectOption("blocked");
      await p.locator("#size-guard button").first().click();
      await p.locator("#cases-nav a").click();
      await matrix.locator("#scene-size-only").waitFor();
      assert.equal(await keyword.inputValue(),"");
      assert.deepEqual(await visibleKeys(),reference.map(r=>r.key));
      await category.selectOption("solved");
      await sort.selectOption("nets");
      assert.deepEqual(await visibleKeys(),reference.filter(r=>r.ok&&r.candidate).sort((a,b)=>b.other.length-a.other.length).map(r=>r.key));
      await p.locator('#evidence-nav a[href="#matrix"]').click();
      await p.screenshot({path:path.join(root,"额外改线筛选.png")});
      await filters.getByRole("button",{name:"清空筛选"}).click();
      matrixSummary={total:reference.length,extra:extra.length,blocked:reference.filter(r=>r.ok&&!r.candidate).length};
    }
    const widthLinks=p.locator("#historic-widths");
    let locatedWidths=0;
    if(await widthLinks.count()) {
      const targets=await p.evaluate(()=>window.boardfitEvidence.history.routing_perf.flatMap(r=>r.widths||[]));
      await widthLinks.locator("summary").click();
      assert.equal(await widthLinks.locator("tr").count(),targets.length+1);
      for(const [i,entry] of targets.entries()){
        const jump=widthLinks.locator("tr").nth(i+1).locator("button");
        if(!(await jump.count())) continue;
        await jump.click();
        assert.equal(await p.inputValue("#part"),entry.net);
        const item=entry.track;
        const heading=await p.innerText("#tradeoff");
        assert(heading.includes("历史候选 "+entry.prior+" → 本轮 "+item.width+" mm"));
        const [x,y,w,h]=(await p.locator("#drawing").getAttribute("viewBox")).split(" ").map(Number);
        const height=await p.evaluate(()=>reviews[key].drawings[choice].height);
        assert(Math.abs(x+w/2-(item.start[0]+item.end[0])/2)<1e-5);
        assert(Math.abs(height-y-h/2-(item.start[1]+item.end[1])/2)<1e-5);
        const selected=p.locator('#location button[data-geometry][aria-pressed=true]');
        assert.match(await selected.innerText(),/新增.*宽/);
        if(!locatedWidths) await p.screenshot({path:path.join(root,"历史线宽定位.png")});
        await p.locator("#tradeoff a").click();
        locatedWidths++;
      }
      assert(locatedWidths>0);
      await widthLinks.locator("summary").click();
    }
    await p.locator("#cases-nav button").filter({hasText:/^B\s/}).click();
    const tests=p.locator(".test-log");
    let testRows=0;
    if(await tests.count()){
      await p.locator("summary").filter({hasText:"查询全部用例"}).click();
      await p.locator(".test-log tr").first().waitFor();
      testRows=(await tests.locator("tr").count())-1;
      assert.equal(testRows,await p.evaluate(()=>window.boardfitEvidence.checks.pytest.rows.length));
      await p.selectOption(".search-tests select","skipped");
      assert.equal((await tests.locator("tr").count())-1,await p.evaluate(()=>window.boardfitEvidence.checks.pytest.skipped));
      await p.selectOption(".search-tests select","");
      await p.fill(".search-tests input","test_simultaneous_approvals");
      assert.equal(await tests.locator("tr").count(),2);
    }
    const formats=p.locator("#round-formats");
    if(await p.evaluate(()=>window.boardfitEvidence.browser.observations.some(r=>r.step==="long-history"))) {
      assert.equal(await p.locator("#long-history tr").count(),4);
      assert.match(await p.innerText("#long-history"),/68 次操作/);
    }
    let streams=0;
    if(await formats.count()){
      await formats.locator("summary").click();
      const rows=formats.locator("tr");
      await rows.first().waitFor();
      streams=await p.evaluate(()=>window.boardfitEvidence.roundFiles.length);
      assert.equal(await rows.count(),streams+1);
      await inspectTargets();
      await formats.getByRole("searchbox").fill(".esch2");
      assert.equal(await rows.count(),1+await p.evaluate(()=>window.boardfitEvidence.roundFiles.filter(r=>r.file.toLowerCase().includes(".esch2")).length));
      await formats.getByRole("searchbox").fill("");
      await formats.locator("select").selectOption("not_run");
      const pending=await p.evaluate(()=>window.boardfitEvidence.roundFiles.filter(r=>r.status==="not_run").length);
      assert.equal(await rows.count(),pending+1);
      if(pending) assert.deepEqual(await formats.locator("td:nth-child(3)").allTextContents(),Array(pending).fill("未返回"));
      await formats.locator("summary").click();
    }
    let reimport=null;
    if(await p.locator("#show-reimport").count()) {
      await p.locator("#examples a[href='#reimport']").first().click();
      assert.equal(await p.locator("#reimport img").count(),3);
      const table=await p.locator("#reimport tr").allInnerTexts();
      assert.equal(table.length,3);
      await p.click("#show-reimport");
      await inspectTargets();
      assert.match(await p.innerText("#case-name"),/二次改版/);
      assert.match(await p.innerText("#tradeoff"),/指定保护并回读不变.*LEDK/);
      const position=await p.locator("#location strong").first().innerText();
      assert.match(position,/C3.*19\.75.*15\.75/);
      await p.locator("#focus-list").getByRole("button",{name:"LEDK",exact:true}).click();
      assert.match(await p.innerText("#location"),/LEDK.*几何保留/);
      for(const option of ["整体","局部"]) {
        await p.locator("#comparison").getByRole("button",{name:option,exact:true}).click();
        await p.locator("#focus-list").getByRole("button",{name:"LEDK",exact:true}).click();
        assert.match(await p.innerText("#location"),/LEDK.*几何保留/);
      }
      await p.locator("#cases-nav a").click();
      await p.locator("#reimport").getByRole("button",{name:"回看原板做 B2"}).click();
      assert.match(await p.innerText("#location"),/C3.*24.*28\.25/);
      await p.click("#show-reimport");
      await p.locator('#launch-tip a[href="#project-files"]').click();
      assert.match(await p.innerText("#project-files .editable-sample"),/B · 局部/);
      reimport={position,table,protected:"LEDK",sample:true};
    }
    const viewports=[];
    for(const [width,height] of [[1366,675],[1093,590],[1024,600],[768,840],[390,844]]){
      await p.setViewportSize({width,height});
      await p.evaluate(()=>scrollTo(0,0));
      const overflow=await p.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
      assert(overflow<=1,"page overflow "+width+" by "+overflow);
      const firstScreen=await p.evaluate(()=>["launch","repeat","limits"].every(id=>{
        const el=document.getElementById(id);
        return el.getBoundingClientRect().bottom<=innerHeight&&el.scrollWidth<=el.clientWidth+1;
      }));
      assert(firstScreen,"first-screen help clipped "+width);
      await p.locator("#quick button").first().click();
      assert.match(await p.innerText("#location"),/C3/);
      await p.locator("#focus-list").getByRole("button",{name:"GND",exact:true}).click();
      const fits=await p.evaluate(()=>["drawing","location"].every(id=>{
        const b=document.getElementById(id).getBoundingClientRect();
        return b.top>=-1&&b.bottom<=innerHeight+1;
      }));
      assert(fits,"locator scrolled off-screen "+width);
      if(width===1093) {
        await p.locator("#more-info").click();
        assert(await p.locator("#location").evaluate(n=>n.scrollTop>0));
      }
      await p.locator("#quick button").nth(1).click();
      assert.match(await p.innerText("#location"),/RAMP/);
      if(await p.locator("#quick button").count()===3){
        await p.locator("#quick button").last().click();
        assert.match(await p.innerText("#location"),/其他受影响网络/);
      }
      viewports.push([width,height]);
    }
    const home=pathToFileURL(path.join(root,"验收入口.html")).href;
    const navigateBack=await checkEvidenceReturn(p,home);
    await p.goto(home+"?copy",{waitUntil:"load"});
    assert.match(await p.innerText("#case-name"),/^B\s/);
    const copyActions=await checkCopyActions(p);
    assert.deepEqual(errors,[]);
    assert.deepEqual(network,[]);
    const result={title:await p.title(),header,files:links.size,projects:indices.size,casesProjects,stages,language,scenes:scenes.length,matrixSummary,posts,plated,late,meters,conflicts,contactViews,segmentLocators:tracked.length,testRows,streams,viewports,offline:true,network,errors,passed:true};
    result.entry_sha256=createHash("sha256").update(fs.readFileSync(path.join(root,"验收入口.html"))).digest("hex");
    result.copyActions=copyActions;
    if(locatedWidths) result.locatedWidths=locatedWidths;
    if(navigateBack) result.navigateBack=navigateBack;
    if(reimport) result.reimport=reimport;
    fs.mkdirSync(path.join(root,"logs"),{recursive:true});
    const record=path.join(root,"round.json");
    const committed=fs.existsSync(record)&&JSON.parse(fs.readFileSync(record,"utf8")).phase==="passed";
    const logName=committed?"offline-merged.json":"offline.json";
    fs.writeFileSync(path.join(root,"logs",logName),JSON.stringify(result,null,2));
    console.log(result);
  } finally { await browser.close(); }
}
main().catch(err=>{console.error(err);process.exitCode=1;});
