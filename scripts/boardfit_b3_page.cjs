/* Exercise the double-clickable file with DNS disabled and no server. */
"use strict";
const fs=require("node:fs");
const path=require("node:path");
const {pathToFileURL,fileURLToPath}=require("node:url");
const {createHash}=require("node:crypto");
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
const repo=fs.realpathSync(process.cwd());
const input=fs.realpathSync(process.argv[2]);
const output=path.resolve(process.argv[3]);
assert(input.startsWith(repo+path.sep));
if(fs.existsSync(output)) throw Error("需使用新的浏览器证据目录");
fs.mkdirSync(output,{recursive:true});
const report={started:new Date().toISOString(),status:"running",file:input,
  sha256:createHash("sha256").update(fs.readFileSync(input)).digest("hex"),
  external:[],errors:[],missing:[],captures:[],cases:[],localResources:[],links:[],
  clipboard:"captured only by the test page, no system clipboard writes"};
const save=()=>fs.writeFileSync(path.join(output,"page.json"),JSON.stringify(report,null,2));
function checkFile(href) {
  if(href==="data:,") return true;
  const url=new URL(href);
  if(url.protocol!=="file:"||url.host) { report.external.push(href);return false; }
  const p=fileURLToPath(url);
  if(!path.resolve(p).startsWith(repo+path.sep)||!fs.existsSync(p)||!fs.realpathSync(p).startsWith(repo+path.sep)){
    report.missing.push(p);
    return false;
  }
  return true;
}
async function run() {
  const browser=await chromium.launch({channel:"chrome",headless:true,args:[
    "--no-first-run","--disable-background-networking","--disable-component-update","--disable-sync",
    "--disable-extensions","--no-default-browser-check","--disable-domain-reliability",
    "--disable-features=OptimizationHints,MediaRouter","--host-resolver-rules=MAP * ~NOTFOUND"]});
  try {
    report.browser=browser.version();
    const context=await browser.newContext({locale:"zh-CN",serviceWorkers:"block",reducedMotion:"reduce",viewport:{width:1440,height:920}});
    await context.route("**/*",route=>{
      const href=route.request().url();
      if(!checkFile(href)) return route.abort();
      report.localResources.push(href);
      return route.continue();
    });
    await context.addInitScript(()=>{
      Object.defineProperty(navigator,"clipboard",{configurable:true,value:{
        writeText:async value=>{window.copied=value;}
      }});
    });
    const page=await context.newPage();
    page.setDefaultTimeout(6000);
    page.on("pageerror",e=>report.errors.push(e.message));
    page.on("console",m=>{if(m.type()==="error")report.errors.push(m.text());});
    page.on("requestfailed",req=>report.errors.push(req.url()+" "+req.failure()?.errorText));
    await page.goto(pathToFileURL(input).href,{waitUntil:"load"});
    const find=s=>page.locator(s);
    const click=s=>find(s).click();
    const text=s=>find(s).innerText();
    async function snap(name) {
      await page.evaluate(()=>document.fonts.ready);
      await page.evaluate(()=>Promise.all([...document.images].filter(i=>i.src).map(i=>{i.loading="eager";return i.decode();})));
      const layout=await page.evaluate(()=>{
        const nodes=[...document.querySelectorAll("body,main,.pv-panel,.pv-metrics button,.command,.wrap,.handoff,.board,.gallery,.source-grid,.field-alert,.caution,.tabs,.chapter,dialog[open]")].filter(x=>x.clientWidth);
        return {width:innerWidth,height:innerHeight,
          overflow:nodes.filter(n=>n.scrollWidth>n.clientWidth+3).map(n=>[n.tagName,n.className,n.clientWidth,n.scrollWidth]),
          limitBottom:Math.round(document.querySelector(".caution").getBoundingClientRect().bottom+scrollY),
          figures:document.querySelectorAll("#plates svg").length};
      });
      await page.screenshot({path:path.join(output,name+".png"),animations:"disabled"});
      report.captures.push({name,...layout});
      save();
      assert.deepEqual(layout.overflow,[],name+" 版面溢出");
      if(name.startsWith("home"))assert(layout.limitBottom<=layout.height,"桌面首屏应显示重点限制");
    }
    async function links() {
      const entries=await page.evaluate(()=>[...document.querySelectorAll("a[href],img[src]")].map(n=>n.href||n.src));
      for(const url of entries) if(!report.links.includes(url)) {
        assert(checkFile(url),url);
        const dst=new URL(url);
        if(dst.hash&&fileURLToPath(dst)===input)assert(await page.evaluate(hash=>!!document.getElementById(hash.slice(1)),dst.hash),dst.hash);
        report.links.push(url);
      }
    }
    await snap("home-1440");
    assert.equal(await find(".pv-panel").count(),3);
    assert.match(await text(".headline"),/26.65 mm/);
    assert.match(await text("#project"),/\.eprj3$/);
    assert(fs.existsSync(await text("#project")));
    for(const [width,height] of [[1280,720],[1366,768],[1024,768],[390,844]]) {
      await page.setViewportSize({width,height});
      await snap((width>=1024?"home-":"mobile-")+width);
    }
    await page.setViewportSize({width:1440,height:920});
    const visit=async id=>page.evaluate(id=>document.getElementById(id).scrollIntoView(),id);
    for(const id of ["launch","replay","project","recheck"]) {
      await click('[data-copy="'+id+'"]');
      const contents=await find("#"+id).textContent();
      assert.equal(await page.evaluate(()=>window.copied),contents);
      if(id!=="project") assert.match(contents,/EDA_PERSONA_OFFLINE_ONLY = '1'/);
      assert.match(await text("#notice"),/已复制/);
    }
    await click('.caution a[href="#misread"]');
    assert.match(await text("#misread"),/3\.28 改为 1\.64/);
    assert.match(await text("#misread"),/未生成候选/);
    await visit("misread");
    await snap("misread");
    await click("#import-set summary");
    for(const id of ["file-sample","file-index","file-shell","file-old","file-new","file-pdf"]) {
      await click('[data-copy="'+id+'"]');
      const contents=await find("#"+id).textContent();
      assert(fs.existsSync(contents) && fs.realpathSync(contents).startsWith(repo+path.sep));
      if(id==="file-sample")assert.equal(contents,fileURLToPath(await find("#source .bar a").evaluate(n=>n.href)));
      assert.equal(await page.evaluate(()=>window.copied),contents);
      assert.match(await text("#notice"),/已复制输入文件路径/);
    }
    await visit("import-set");
    await snap("import-set");
    await click("#import-set summary");
    await page.evaluate(()=>Object.defineProperty(navigator,"clipboard",{value:undefined}));
    await page.evaluate(()=>{document.execCommand=()=>false;});
    await click('[data-copy="project"]');
    assert.equal(await page.evaluate(()=>getSelection().toString()),await text("#project"));
    assert.match(await text("#notice"),/Ctrl\+C/);
    await page.evaluate(()=>getSelection().removeAllRanges());
    await page.reload();
    await click('a[data-case="tall"]');
    for(const id of ["tall","direct","negative","reroute","protected","missing","shift"]) {
      await click('#switch [data-case="'+id+'"]');
      const conclusion=await text("#conclusion");
      const n=await find(".pv-panel").count();
      assert.equal(n,id==="missing"?0:3);
      assert.equal(await find(".pv-panel header strong").getByText("磁盘回读").count(),["tall","missing","protected"].includes(id)?0:1);
      if(id==="tall"||id==="shift") {
        await visit("compare");
        await snap("compare-"+id);
        if(id==="tall")assert.match(await text(".pv-readout"),/0\.545/);
        else assert.match(await text(".pv-readout"),/0\.35/);
        await click(".pv-readout .pv-source");
        await snap("source-"+id);
        assert.match(await text("#source-title"),id==="tall"?/BF-613.*Z/:/BF-612.*D/);
        assert(await find("#spot").isVisible());
        await links();
        await page.keyboard.press("Escape");
        assert(!(await find("dialog").isVisible()));
      }
      for(const src of await find("#drawings button").all()){
        await src.click();
        assert(await find("dialog").isVisible());
        await page.evaluate(()=>document.getElementById("sheet-image").decode());
        await links();
        await click("#close");
      }
      let cells=0;
      for(const btn of await find(".pv-metrics button").all()) {
        await btn.click();
        assert.equal(await btn.getAttribute("aria-pressed"),"true");
        assert(await find(".pv-readout").isVisible());
        cells++;
      }
      report.cases.push({id,conclusion,panels:n,cells});
      save();
    }
    for(const id of ["source","proof","screens"]) {
      await visit(id);
      await snap(id);
    }
    for(const summary of await find("summary").all())await summary.click();
    await links();
    await page.setViewportSize({width:390,height:844});
    await visit("compare");
    await snap("mobile-comparison");
    await click('#switch [data-case="tall"]');
    await click(".pv-readout .pv-source");
    await snap("mobile-source");
    await links();
    await click("#close");
    await visit("misread");
    await snap("mobile-misread");
    await visit("proof");
    await snap("mobile-proof");
    assert.deepEqual(report.errors,[]);
    assert.deepEqual(report.external,[]);
    assert.deepEqual(report.missing,[]);
    report.status="passed";
  } finally {
    await browser.close();
  }
}
run().catch(err=>{report.status="failed";report.errors.push(String(err.stack));process.exitCode=1;})
.finally(()=>{
  report.finished=new Date().toISOString();
  save();
  console.log(JSON.stringify({status:report.status,cases:report.cases.length,links:report.links.length,shots:report.captures.length,errors:report.errors,missing:report.missing,external:report.external}));
});
