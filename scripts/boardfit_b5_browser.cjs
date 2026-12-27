/* Local B5 only. Invoke through boardfit_b5_browser.py. */
"use strict";
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const {fileURLToPath} = require("node:url");
const [url, dest, ...options] = process.argv.slice(2);
const errors = [], denied = [], requests = [], captures = [], checks = [];
const results = {errors, denied, requests, captures, checks};
const home = new URL(url);
const root = home.protocol === "file:" ? path.dirname(fileURLToPath(home)) : null;
const args = [
  "--disable-background-networking", "--disable-sync", "--disable-component-update",
  "--disable-breakpad", "--disable-domain-reliability", "--disable-default-apps",
  "--disable-client-side-phishing-detection", "--safebrowsing-disable-auto-update",
  "--disable-crash-reporter", "--disable-extensions", "--disable-translate",
  "--no-first-run", "--no-default-browser-check", "--metrics-recording-only",
  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost",
  "--proxy-server=http://127.0.0.1:9", "--proxy-bypass-list=127.0.0.1;localhost;[::1]",
];
let browser, context, page;
const json = () => fs.writeFileSync(path.join(dest, "browser.json"), JSON.stringify(results, null, 2), {flag:"wx"});
const installed = [
  process.env.BOARDFIT_CHROME,
  path.resolve(process.env.ProgramFiles || ".", "Google/Chrome/Application/chrome.exe"),
  path.resolve(process.env["ProgramFiles(x86)"] || ".", "Microsoft/Edge/Application/msedge.exe"),
  chromium.executablePath(),
].find(f => f && fs.existsSync(f));
async function begin() {
  assert(process.env.EDA_PERSONA_OFFLINE_ONLY === "1");
  assert(installed, "Select installed Chrome or Edge via BOARDFIT_CHROME");
  assert(root || (home.protocol === "http:" && home.hostname === "127.0.0.1"));
  browser = await chromium.launch({executablePath: installed, headless: true, args});
  results.browser = browser.version();
  context = await browser.newContext({serviceWorkers: "block", offline: Boolean(root),
    viewport: {width:1440,height:900}, reducedMotion:"reduce", locale:"zh-CN"});
  await context.route("**/*", async r => {
    const request = r.request(), target = new URL(request.url());
    const allowed = root
      ? target.protocol === "file:" && !target.host && !path.relative(root, fileURLToPath(target)).startsWith("..")
      : target.origin === home.origin;
    if (!allowed) {
      denied.push(target.protocol + "//" + target.host);
      return r.abort("blockedbyclient");
    }
    requests.push(request.method() + " " + (root ? path.relative(root,fileURLToPath(target)) : target.pathname));
    return r.continue();
  });
  context.on("page", p => {
    p.on("pageerror", e => errors.push("exception: " + e.message));
    p.on("console", m => {
      if(m.type() === "error") errors.push("console: " + m.text().slice(0, 200));
    });
  });
  page = await context.newPage();
  page.setDefaultTimeout(12500);
  const response = await page.goto(url);
  const csp = root ? await page.locator('meta[http-equiv="Content-Security-Policy"]').getAttribute("content")
                   : response.headers()["content-security-policy"];
  assert(csp && csp.includes("default-src 'self'") && !csp.includes("unsafe-inline"));
  if(root) assert(csp.includes("connect-src 'none'"));
  results.csp = csp;
  await page.locator("#try-fit").waitFor();
  await phase("fit");
  checks.push("local CSP and boot");
}
async function shot(label, fullPage = false) {
  const info = await page.evaluate(() => ({
    width: innerWidth, height: innerHeight, document: document.documentElement.scrollWidth,
    title: document.title, body: document.documentElement.scrollHeight,
    visible: [...document.querySelectorAll("main h2")].filter(x => x.clientWidth > 0).map(x => x.textContent),
  }));
  captures.push({label, ...info});
  assert(info.document <= info.width, "horizontal overflow " + label + " at " + info.width);
  await page.screenshot({path: path.join(dest,label+".png"),fullPage});
  console.log(label, info.width, info.document, info.title);
}
const click = sel => page.locator(sel).click();
const visit = async k => {
  await click('a[href="#'+ k +'"]:visible >> nth=0');
  await page.waitForURL(u => u.hash === "#"+k);
  await phase(k);
};

const fixture = JSON.parse(fs.readFileSync(path.join(dest, "expected.json"), "utf8"));
const waits = {timeout: 90000};
const visible = (sel) => page.locator(sel).waitFor({state: "visible", ...waits});
const text = (sel) => page.locator(sel).innerText();
const noNotice = async () => assert(!(await page.locator("#notice.error").isVisible()),
  "the local UI rejected an expected action");
async function phase(name) {
  await page.locator('body[data-phase="' + name + '"]').waitFor(waits);
  await page.locator("#wait").waitFor({state:"hidden", ...waits});
}
async function perform(sel, action) {
  const url = "/api/boardfit/b5-" + action;
  const done = page.waitForResponse(r => new URL(r.url()).pathname === url, waits);
  await click(sel);
  const response = await done;
  assert(response.ok(), action + " failed " + response.status());
  const payload = await response.json();
  await page.locator("#wait").waitFor({state: "hidden", ...waits});
  await noNotice();
  return payload;
}
async function figures() {
  await shot("01-fit");
  assert.match(await text(".verdict"), /明确冲突[\s\S]*\+0\.350[\s\S]*-0\.300/);
  await page.locator("#try-fit").focus();
  await page.keyboard.press("Enter");
  assert.match(await text(".verdict"), /对中通过[\s\S]*\+0\.050/);
  await shot("01-aligned");
  await click("#fit-direct");
  checks.push("keyboard switches between frozen opening and shifted J1");
  await visit("holes");
  assert.equal(await text("#hole-rest"), "0.226822 mm");
  assert.equal(await text("#pad-rest"), "0.000000 mm");
  await shot("02-holes");
  await click("#align-50");
  assert.equal(await text("#hole-rest"), "0.113411 mm");
  assert.equal(await text("#pad-rest"), "0.113411 mm");
  await page.locator("#alignment").focus();
  await page.keyboard.press("End");
  assert.equal(await text("#pad-rest"), "0.226822 mm");
  assert.equal(await text("#hole-rest"), "0.000000 mm");
  await click("#reason-edge");
  assert.equal(await page.getAttribute("#reason-edge","aria-pressed"), "true");
  await shot("02-hole-centers");
  await click("#reason-pads");
  await click("#align-0");
  await click("#holes-calculation summary");
  const table = await text("#holes-calculation");
  assert(table.includes("5.976874") && table.includes("5.750052"));
  checks.push("paired residuals at 0, 50 and 100 percent, two holes, cutout and PAD focus");

  await visit("panel");
  await shot("03-tip");
  const sample = async (button, sign) => {
    await click(button);
    const result = await text("#trial-value");
    assert(result.includes(sign ? "满足预留" : "余量不足"));
    return result;
  };
  await sample("#limit-0", true);
  const edge = await sample("#limit-1", true);
  assert(edge.includes("0.00000"));
  await sample("#limit-2", false);
  await shot("03-above-limit");
  await click("#post-reset");
  await click("#mold");
  assert.match(await text("#trial-value"), /受阻[\s\S]*-1\.26985/);
  await shot("03-overmold");
  await click("#tip");
  const values = await page.evaluate(({data, values}) => values.map(r =>
    window.BoardFitDraw.panelAt(data, r.z)), fixture.panel);
  for(const [i, expected] of fixture.panel.values.entries()) {
    const got = values[i];
    assert.equal(got.clear, expected.clear);
    assert.equal(got.remaining, expected.remaining);
    assert.equal(got.mold, expected.mold);
    assert.equal(got.corner, expected.corner);
  }
  results.intervals = values.length;
  checks.push("rounded-slot and overmold conditions at " + values.length + " heights");
  await click("#tip-compare");
  assert.match(await text("#trial-value"), /满足预留[\s\S]*\+0\.00159/);
  assert.match(await text("#offset-y"), /\+1\.64/);
  await click("#axis-drawing");
  assert.match(await text("#axis-note"), /A2[\s\S]*1\.68/);
  assert.match(await text("#trial-value"), /余量不足[\s\S]*-0\.00559/);
  assert.match(await text("#post-limits"), /1\.63416/);
  await page.evaluate(()=>window.scrollTo(0,0));
  await shot("03-axis");
  await sample("#limit-1", true);
  await sample("#limit-2", false);
  await click("#tip-far");
  assert(await page.isDisabled("#limit-1"));
  assert.match(await text("#post-limits"), /横偏下无解/);
  await click("#mold");
  assert.match(await text("#trial-value"), /-1\.935/);
  await page.locator("#tip-y").press("ArrowRight");
  assert.equal(await page.inputValue("#tip-y"), "-1.75");
  await click("#tip");
  await click("#post-reset");
  assert.equal(await page.inputValue("#tip-y"), "0");
  assert.match(await text("#trial-value"), /\+1\.48098/);
  await click("#panel-model > summary");
  assert.match(await text("#panel-model table"), /USB4135 A2/);
  if(fixture.full) {
    await click("#panel-code-C5438410");
    await phase("catalogue");
    assert.match(await text("#doc-check"), /SHELL \/ GND/);
    await click("#show-callouts");
    assert.equal(await page.locator("#drawing-C5438410 [id^=signal-]").count(),6);
    assert.equal(await page.locator("#signal-C5438410-SHELL").count(),0);
    await click("#signal-C5438410-A5");
    await click("#doc-panel");
    await phase("panel");
    assert.match(await text("#axis-note"), /A2/);
  } else {
    assert.equal(await page.locator("#panel-code-C5438410").count(),0);
    await click("#panel-model > summary");
  }
  await click("#axis-assumed");
  const offsets = await page.evaluate(({data, points}) => points.map(([direct,z,y]) => {
    const m = window.BoardFitDraw.panelAt(direct ? data.direct_axis : data, z, y);
    return [m.clear,m.remaining,m.mold,m.side,m.shift,m.low,m.high];
  }), {data:fixture.panel.data,points:fixture.offsets.map(row => row.slice(0,3))});
  for(const [i, row] of fixture.offsets.entries()) {
    const got = offsets[i], expected = row.slice(3);
    assert.deepEqual(got.slice(0,4),expected.slice(0,4),"rounded slot at " + row.slice(0,3));
    for(let j = 4; j < 7; ++j) {
      if(expected[j] === null) assert.equal(got[j], null);
      else assert(Number.isFinite(got[j]) && Math.abs(got[j]-expected[j]) < 1e-12);
    }
  }
  results.offsets = offsets.length;
  checks.push("two axis sources, lateral offsets, inverse limits and missing intervals at " + offsets.length + " points");
  const shoulders = await page.evaluate(({panel, shoulders}) => shoulders.map(r =>
    window.BoardFitDraw.shoulderAt(panel.data, r.recess_mm)), {panel:fixture.panel, shoulders:fixture.shoulders});
  for (const [i, expected] of fixture.shoulders.entries()) {
    const got = shoulders[i];
    assert.equal(got.mouth, expected.mouth_x_mm);
    assert.equal(got.nominal, expected.shoulder_x_mm);
    assert.equal(got.low, expected.low_mm);
    assert.equal(got.high, expected.high_mm);
    assert.equal(got.state, expected.state);
  }
  await click("#mouth-back");
  assert.match(await text("#shoulder-result"), /进入面板[\s\S]*\+0\.10 至 \+0\.60/);
  await click("#mouth-forward");
  assert.match(await text("#shoulder-result"), /仍在外侧[\s\S]*-0\.60 至 -0\.10/);
  await click("#mouth-reset");
  assert.match(await text("#shoulder-result"), /可能接触[\s\S]*-0\.10 至 \+0\.40/);
  await page.locator("#mouth-x").evaluate(el => el.scrollIntoView({block:"center"}));
  await shot("03-shoulder");
  await click("#panel-model > summary");
  assert.match(await text("#panel-model table"), /印刷页 44[\s\S]*第 53 页/);
  await click("#panel-model > summary");
  results.shoulders = shoulders.length;
  checks.push("shoulder, mouth and partial stack at " + shoulders.length + " depths");
}

async function catalogue() {
  await visit("catalogue");
  await shot("04-catalogue");
  const inspect = async (from, to) => {
    const target = await page.locator("#pair-select option").filter({hasText: from + " / " + to}).getAttribute("value");
    await page.selectOption("#pair-select", target);
  };
  await inspect("C2688790","C2919646");
  assert.match(await text(".verdict"), /证据不足[\s\S]*焊盘记录相同/);
  await click("#mark-bbox");
  await click("#bbox-delta > summary");
  assert((await text("#bbox-delta")).includes("maxY"));
  await click("#pair-next");
  assert((await text(".legend")).includes("C2689836"));
  await inspect("C19274013","C42463335");
  await click("#conflict-0");
  assert((await text(".verdict")).includes("明确冲突"));
  assert((await page.locator(".canvas").textContent()).includes("Vertical"));
  await shot("04-mount");
  if(fixture.full) {
    await inspect("C18357553","C2927027");
    assert((await text(".verdict")).includes("共用封装 UUID"));
    await page.selectOption("#catalogue-filter","review");
    assert.match(await text("#catalogue-rows"), new RegExp("/ " + fixture.status_counts.review + " 个料号"));
    await page.selectOption("#catalogue-filter","any");
    await click("#catalogue-next");
    assert.match(await text("#catalogue-rows"), /13–24/);
    await click("#catalogue-prev");
    await click("#inspect-doc-C5438410");
    assert.match(await text("#doc-check"), /USB4135[\s\S]*29 项，0 项超差/);
    assert.match(await text(".verdict"), /证据不足/);
    await shot("04-drawing-review");
    await click("#show-callouts");
    assert.equal(await page.locator("#drawing-C5438410 tbody tr").count(),29);
    await click("#inspect-doc-C3151650");
    assert.match(await text("#doc-check"), /USB4125 \/ A6/);
    assert.match(await text("#doc-check"), /10 项超差/);
    assert.match(await text("#doc-check"), /21 \/ 37 项/);
    await click("#show-callouts");
    assert.equal(await page.locator("#grid-C3151650 tbody tr").count(),17);
    assert.equal(await page.locator("#grid-C3151650 strong.negative").count(),11);
    await click("#grid-C3151650 button:first-of-type >> nth=0");
    await click("#inspect-doc-C5246813");
    assert.match(await text("#doc-check"), /2 \/ 37 项/);
    await click("#show-callouts");
    assert.equal(await page.locator("#grid-C5246813 tbody tr").count(),17);
    assert.equal(await page.locator("#grid-C5246813 strong.negative").count(),0);
    await click("#inspect-doc-C709355");
    assert.match(await text("#doc-check"), /A1 .*B4/);
    await click("#inspect-doc-C3198015");
    assert.match(await text("#doc-check"), /SAME SKY/);
    await click("#inspect-doc-C3034192");
    assert.match(await text("#doc-check"), /圆孔/);
    await click("#mark-drill");
    assert.match(await text(".canvas"), /SLOT[\s\S]*0\.839978[\s\S]*Ø0\.80/);
    await shot("04-round-vs-slot");
    assert.equal(await page.locator("#drill-entity option").count(),6);
    await page.selectOption("#drill-entity","C3034192/e28");
    assert.match(await text(".canvas"),/e28/);
    await click("#drill-locate");
    assert.equal(await page.locator("#drill-entity").count(),0);
    await click("#mark-outline");
    assert.equal(await page.locator('.canvas [data-layer="48"]').count(),1);
    await click("#inspect-doc-C53431226");
    await click("#symbol-C53431226 > summary");
    assert.match(await text("#symbol-C53431226"),/EH/);
    assert.equal(await page.locator("#symbol-C53431226 button").count(),8);
    await click("#source-C53431226 > summary");
    await click("#source-structure-C53431226 > summary");
    assert.match(await text("#source-structure-C53431226"), /零尺寸[\s\S]*0 \/ 8/);
    assert.equal(await page.locator("#mark-drill").count(),0);
    checks.push("round hole vs slot, component outline and two physical pads on one symbol pin");
    checks.push("checked document identities, 29 dimensions, model and pin conflicts");
    for(const code of ["C709355","C3034192","C53431226"]) {
      await page.fill("#catalogue-search",code);
      await click("#part-" + code);
      assert((await text(".verdict")).includes("明确冲突"));
      await click("#raw-" + code + " > summary");
      if(code === "C53431226") {
        const labels = await page.locator("#raw-C53431226 button").allInnerTexts();
        assert.equal(labels.filter(x => x === "7").length,2);
        await page.locator("#raw-C53431226 button").last().click();
      }
    }
    await page.selectOption("#catalogue-filter","repeat");
    assert((await text("#catalogue-rows")).includes("C53431226"));
    await page.selectOption("#catalogue-filter","any");
  }
  await page.fill("#catalogue-search","no-such-component");
  assert((await text("#catalogue-rows")).includes("没有符合条件"));
  await page.fill("#catalogue-search","C2688790");
  await click("#part-C2688790");
  await click("#source-C2688790 > summary");
  assert((await text("#source-C2688790")).includes("SHA-256"));
  if (fixture.full) {
    await click("#source-structure-C2688790 > summary");
    assert.match(await text("#source-structure-C2688790"), /零尺寸[\s\S]*10 \/ 0/);
    await click("#symbol-C2688790 > summary");
    assert.equal(await page.locator("#symbol-C2688790 tbody tr").count(),10);
    assert.match(await text("#symbol-C2688790"), /待补符号/);
  }
  assert.equal(await page.locator("#preview,#save-copy,#accept").count(),0);
  if(root) {
    const observed = await page.evaluate(() => {
      const list = window.BoardFitB5Report.catalogue.survey.items;
      const bad = [];
      for (const item of list) {
        const result = window.BoardFitDraw.catalogue([item],"pads");
        if(/(?:NaN|undefined|Infinity)/.test(result.outerHTML) ||
          result.querySelector('rect[width^="-"],rect[height^="-"]')) bad.push(item.code);
      }
      return {count:list.length, bad};
    });
    assert.deepEqual(observed.bad,[]);
    assert.equal(observed.count,fixture.count);
    results.plots = observed.count;
  }
  checks.push("matching pads, distinct UUID, mount conflict, per-part source and filters");
  if (fixture.full) {
    await shortlist();
    await registered();
  }
  await visit("intake");
  if(root) {
    assert.equal(await page.locator("#inspect").count(),0);
    assert((await text("#page")).includes("静态报告只读"));
    if(fixture.full) {
      await click("#all-templates > summary");
      await downloadSheet("#all-templates button >> nth=0");
    }
    return;
  }
  await click("#fill-blank");
  assert.equal((await perform("#inspect","inspect")).writable,false);
  await checkMissingFields();
  await click("#fill-example");
  const example = JSON.parse(await page.inputValue("#sheet"));
  const observed = await perform("#inspect","inspect");
  assert.deepEqual([observed.states.direct.ok, observed.states.aligned.ok],[false,true]);
  assert(!observed.writable);
  await measuredTravel(observed);
  example.candidate.pattern.pads.find(p => p.number === "10").net = null;
  example.origin = "measured";
  example.candidate.source.name = "<b>外部尺寸录入</b>";
  await page.setInputFiles("#input-sheet",{
    name:"dimensions.json", mimeType:"application/json", buffer:Buffer.from(JSON.stringify(example)),
  });
  await page.waitForFunction(() => document.querySelector("#sheet").value.includes("外部尺寸录入"));
  const missing = await perform("#inspect","inspect");
  assert(!missing.writable);
  assert.equal(missing.origin,"mixed");
  assert.match(await text("#intake-result"),/含合成记录/);
  await click("#intake-readings > summary");
  assert.equal(await page.locator("#intake-result b").count(),0);
  await click("#clear-sheet");
  assert(await page.locator("#inspect").isDisabled());
  checks.push("UTF-8 intake, null shield, mixed evidence, displayed text and no plan");
  await manualSheet();
  if(fixture.full) await editSheet();
}

async function checkMissingFields() {
  const source=await page.inputValue("#sheet");
  await page.selectOption("#evidence-side","candidate");
  await page.fill("#evidence-filter","pattern.insertion_mm");
  const matches=page.locator(".gap-index .limit-issues > li:not([hidden])");
  assert.equal(await matches.count(),1);
  assert.equal(await matches.locator("code").textContent(),"candidate.pattern.insertion_mm");
  await matches.locator(".find-field").focus();
  await page.keyboard.press("Enter");
  assert.equal(await page.evaluate(()=>document.activeElement.id),"candidate-insertion_mm");
  assert.equal(await page.inputValue("#sheet"),source);
  await page.selectOption("#more-teaching","mismatch");
  const report=await perform("#inspect","inspect");
  const changes=report.checklist.items.find(x=>x.field==="candidate.pattern.pads").pad_changes;
  assert.deepEqual(changes.map(x=>[x.pin,x.key,x.delta]),[["8","x","0.15"]]);
  await click(".gap-description .find-field");
  assert.equal(await page.inputValue("#candidate-physical"),"7");
  assert.equal(await page.evaluate(()=>document.activeElement.id),"candidate-physical");
  const request=page.waitForEvent("download");
  await click("#export-checklist");
  const file=await request;
  assert.equal(file.suggestedFilename(),"BoardFit-evidence.json");
  assert.deepEqual(JSON.parse(fs.readFileSync(await file.path(),"utf8")),report.checklist);
  assert(!report.checklist.writable && !report.writable && !report.travel.geometry);
  await page.selectOption("#more-teaching","drawing");
  const conflict=await perform("#inspect","inspect");
  assert(conflict.travel.blockers.some(x=>x.field==="candidate.drawing_model"));
  assert(!conflict.travel.geometry && !conflict.writable);
  checks.push("filtered worksheet, keyboard focus, physical pad differences and checklist export");
}

async function measuredTravel(observed) {
  assert.equal(observed.travel.limit_mm,null);
  assert.deepEqual(observed.travel.intersection,[-.4,-.3]);
  for (const [key,limit,interval] of [
    ["0",0,null], ["0299",.299,null], ["0300",.3,[-.3,-.3]], ["0320",.32,[-.32,-.3]],
  ]) {
    const report = await perform("#cap-"+key,"inspect");
    await visible('#travel-study[data-status="'+(interval?"within":"shortfall")+'"]');
    const t=report.travel;
    assert.equal(report.input_sha256,observed.input_sha256);
    assert.deepEqual([t.limit_mm,t.intersection,t.min_mm],[limit,interval,.3]);
    assert(!report.writable && !t.writable && !report.approval_digest && !report.plan);
    if (key==="0299") assert.equal(t.shortfall_mm,.001);
    if (key==="0300") assert(t.best.boundary && t.best.remaining_mm===0);
    if (key==="0320") assert.deepEqual([t.best.shift_mm,t.best.residual_mm,t.best.remaining_mm],[-.32,.03,.02]);
  }
  await page.fill("#probe-mm","-.321");
  const over=(await perform("#check-probe","inspect")).travel.probe;
  await visible('#probe-result[data-status="limit"]');
  assert.deepEqual([over.writable,over.over_limit_mm,over.correction_mm],[false,.001,.001]);
  const exact=await perform("#probe-plus","inspect");
  await visible('#probe-result[data-status="inside"]');
  assert.deepEqual(exact.travel.probe.clearance,exact.travel.best.clearance);
  assert(!exact.travel.probe.writable && !exact.writable);
  await page.locator("#travel-study").scrollIntoViewIfNeeded();
  await shot("04-measured-travel");
  const clear=await perform("#cap-clear","inspect");
  assert.deepEqual(clear.travel,observed.travel);
  await visible("#travel-comparison");
  const gap=await perform("#practice-gap","inspect");
  assert.equal(gap.travel.status,"missing");
  assert.equal(gap.checklist.items[0].field,"candidate.pattern.insertion_mm");
  await visible("#export-checklist");
  assert.equal(await page.locator("#probe-mm").count(),0);
  const filled=await perform("#apply-depth","inspect");
  assert.equal(await page.locator("#export-checklist").count(),0);
  assert.deepEqual(filled.comparison.cleared_missing,["candidate.pattern.insertion_mm"]);
  assert.deepEqual(filled.comparison.changes.map(x=>x.field),["candidate.pattern.insertion_mm"]);
  assert.equal(filled.travel.best.shift_mm,-.32);
  assert(!filled.writable && !filled.travel.writable);
  const back=await perform("#step-back","inspect");
  assert.deepEqual(back.travel,gap.travel);
  assert.equal(await page.locator("#preview,#save-copy,#accept").count(),0);
  await click("#fill-example");
  assert.equal((await perform("#inspect","inspect")).input_sha256,observed.input_sha256);
  checks.push("external travel, signed probe, supplement and undo stay read-only");
}

async function shortlist() {
  await click("#open-shortlist");
  await phase("shortlist");
  assert.equal(await page.inputValue("#short-base"), "C2688790");
  const measured = await page.evaluate(() => {
    const query = sel => document.querySelector(sel);
    const options = sel => Array.from(query(sel)?.options || [], o=>o.value);
    const codes=options("#short-base"), steps=[...document.querySelectorAll(".short-step")].map(b=>b.id);
    const rows=[];
    for (const code of codes) {
      const select=query("#short-base");
      select.value=code;
      select.dispatchEvent(new Event("change"));
      const observed=[];
      for (const id of steps) {
        query("#"+id).click();
        const step=query("#"+id), choices=options("#short-candidate");
        if (step.getAttribute("aria-pressed")!=="true" ||
            query("#preview,#save-copy,#accept") ||
            Boolean(choices.length)!==Boolean(query("#short-verdict")) ||
            (choices.length>0 && !query("#short-verdict h2").textContent.includes(code+" → "+choices[0]))) {
          throw new Error("shortlist selection or write boundary at "+code+" / "+id);
        }
        observed.push({id,count:Number(step.dataset.value),remaining:Number(step.dataset.left),choices});
      }
      rows.push({code,observed});
    }
    return rows;
  });
  assert.equal(measured.length,fixture.status_counts.review);
  const all=new Set(), retained=[];
  let comparisons=0;
  for (const {code,observed} of measured) {
    let remaining=fixture.count-1;
    const codes=new Set();
    assert.equal(observed.length,5);
    assert.equal(observed[0].count,fixture.status_counts.blocked);
    for (const {id,count,choices,remaining:left} of observed) {
      assert.equal(count,choices.length);
      if (id==="short-review") {
        assert.equal(count,remaining);
        for (const b of choices) retained.push([code,b]);
      } else remaining-=count;
      assert.equal(left,remaining);
      for(const b of choices) {
        assert(!codes.has(b) && b!==code);
        codes.add(b);
        all.add(b);
        comparisons++;
      }
    }
    assert.equal(codes.size,fixture.count-1);
  }
  assert.equal(all.size,fixture.count);
  for (const [a,b] of retained) assert(retained.some(([l,r]) => l===b && r===a));
  const pairs=retained.filter(([a,b])=>a<b);
  assert.equal(await page.locator('[id^="short-pair-"]').count(),pairs.length);
  for (const [a,b] of pairs) {
    await click("#short-pair-"+a+"-"+b);
    assert.equal(await page.inputValue("#short-base"),a);
    assert.equal(await page.inputValue("#short-candidate"),b);
    assert.equal(await page.locator("#short-sheet").count(),1);
    assert.match(await text("#short-verdict"), /证据不足/);
  }
  await click("#short-pair-C2688790-C2919646");
  assert.equal(await text("#short-other strong"),"0");
  assert.deepEqual(await page.locator(".short-report tr").filter({hasText:"附加脚号"})
    .locator("td").allTextContents(),["附加脚号","7、8、9、10","7、8、9、10"]);
  await shot("04-shortlist");
  await click("#short-next");
  assert.equal(await page.inputValue("#short-candidate"),"C2689836");
  await click("#short-prev");
  assert.equal(await page.inputValue("#short-candidate"),"C2919646");
  if (root) {
    const seed=await downloadSheet("#short-sheet","shortlist-sheet.json");
    assert.equal(seed.receipts.original.code,"C2688790");
    assert.equal(seed.receipts.candidate.code,"C2919646");
    assert.equal(await page.locator('a[href$="/shortlist.csv"]').count(),1);
  } else {
    await click("#short-sheet");
    await phase("intake");
    assert.equal(await page.inputValue("#pair-sheet"),"C2688790-C2919646");
    const review=await perform("#inspect","inspect");
    assert(review.catalogue.verified && !review.writable && review.status==="review");
    await click("#clear-sheet");
    await visit("shortlist");
  }
  await click("#short-register");
  await phase("register");
  assert.equal(await page.inputValue("#reg-old"),"C2688790");
  assert.equal(await page.inputValue("#reg-new"),"C2919646");
  await visit("shortlist");
  await click("#short-pair-C19274013-C22447379");
  await click("#short-blocked");
  await page.selectOption("#short-candidate","C42463335");
  assert.match(await text("#short-verdict"),/安装字段不一致/);
  assert.equal(await page.locator("#short-sheet").count(),0);
  await shot("04-shortlist-conflict");
  await click("#short-part");
  await phase("catalogue");
  await visible("#source-C42463335");
  await visit("shortlist");
  await click("#short-pair-C2688790-C2919646");
  await click("#short-source");
  await phase("catalogue");
  await visible("#source-C2688790");
  results.shortlist={bases:measured.length,comparisons,pairs};
  checks.push(comparisons + " distinct directed comparisons, reasons, review pairs and read-only worksheets");
}

async function spans() {
  await click("#reg-pick-6");
  assert.equal(await page.inputValue("#reg-old"),"C42400240");
  assert.equal(await text("#reg-span-min"),"0.0150495 mm");
  assert.match(await text("#reg-span-result"),/11\.089894[\s\S]*11\.119993[\s\S]*0\.030099 mm/);
  assert.equal(await page.locator("#preview,#save-copy,#accept").count(),0);
  await shot("04-span");
  await click("#reg-swap");
  assert.match(await text("#reg-span-result"),/11\.119993[\s\S]*11\.089894/);
  assert.equal(await text("#reg-span-min"),"0.0150495 mm");
  await click("#reg-span-id-0");
  assert.equal(await text("#reg-pin"),"8 号 → 8 号");
  assert.match(await text(".verdict"),/0\.030048 mm/);
  await click("#reg-pick-1");
  await click("#reg-span");
  assert.equal(await text("#reg-span-min"),"0 mm");
  assert.match(await text("#reg-span-result"),/尚不能判定/);
  await click("#reg-pick-5");
  await click("#reg-span");
  assert.match(await text("#reg-span-result"),/仅检查六个同名触点/);
  await click("#reg-back");
  if (!root) return;
  results.spans=await page.evaluate(()=>{
    const raw=window.BoardFitB5Report.catalogue.survey;
    const comp=new Map(raw.items.map(a=>[a.code,a.pads]));
    let n=0,positive=0,error=0,whole=0;
    const pins=["A5","A9","A12","B5","B9","B12"];
    const signature=p=>p.map(u=>u.pin).sort().join("/");
    function grouped(pads,all) {
      const values=all?pads:pads.filter(p=>pins.includes(p.pin));
      const groups=new Map();
      for(let i=0;i<values.length;i++) {
        for(const b of values.slice(i+1)) {
          const a=values[i], id=[a.pin,b.pin].sort().join("/");
          if (!groups.has(id)) groups.set(id,[]);
          groups.get(id).push(Math.hypot(a.x-b.x,a.y-b.y)*.0254);
        }
      }
      for (const group of groups.values()) group.sort((a,b)=>a-b);
      return groups;
    }
    function rawLength(pads,ids) {
      const [a,b]=ids.map(x=>pads.find(p=>p.id===x));
      return Math.hypot(a.x-b.x,a.y-b.y)*.0254;
    }
    for (const pair of raw.aligned) {
      const id=pair.from+"/"+pair.to;
      const v=raw.spans.pairs[id];
      const a=comp.get(pair.from), b=comp.get(pair.to), all=signature(a)===signature(b);
      if (all) whole++;
      const left=grouped(a,all), right=grouped(b,all);
      let m=0,c=0;
      for(const [key,distances] of left) {
        const next=right.get(key);
        distances.forEach((t,i)=>{m=Math.max(m,Math.abs(t-next[i]));c++;});
      }
      const key=v.pins.join("/");
      if (v.spans!==c || v.write_allowed!==false || v.group_size!==left.get(key).length ||
          (v.coverage==="whole")!==all || v.rank<1 || v.rank>v.group_size || v.lower_mm<0 ||
          v.lower_mm>m*.5+1e-13 || (m>1e-12)!==v.different) throw new Error("span constraint "+id);
      error=Math.max(error,Math.abs(m-v.gap_mm),Math.abs(m*.5-v.lower_mm),
        Math.abs(rawLength(a,v.before)-v.before_mm),Math.abs(rawLength(b,v.after)-v.after_mm),
        Math.abs(v.before_mm-left.get(key)[v.rank-1]),Math.abs(v.after_mm-right.get(key)[v.rank-1]));
      if (v.lower_mm>0) positive++;
      n+=c;
      const plot=window.BoardFitDraw.span({...v,left:{code:pair.from,ids:v.before,mm:v.before_mm},
        right:{code:pair.to,ids:v.after,mm:v.after_mm}});
      if (/NaN|Infinity|undefined/.test(plot.outerHTML)) throw new Error("span plot "+id);
    }
    const sum=raw.spans.summary;
    if (n!==sum.spans || positive!==sum.nonzero || whole!==sum.whole || sum.count!==raw.aligned.length ||
        Object.keys(raw.spans.pairs).length!==sum.count) throw new Error("span counts");
    return {...sum,error_mm:error};
  });
  // 10 fractional digits, always truncate the lower bound toward zero.
  assert(results.spans.error_mm<=1.02e-10);
  checks.push(results.spans.spans+" pose-independent centre spans, bound and all plotted pairs");
}

async function registered() {
  await click("#reg-open");
  await phase("register");
  assert.equal(await page.inputValue("#reg-old"), "C2688790");
  await page.selectOption("#reg-new", "C5438410");
  assert.equal(await page.locator("#reg-rows tbody tr").count(), 10);
  assert.match(await text(".verdict"), /10\.070321 mm/);
  assert.equal(await text("#reg-pin"), "7 号 → 7 号");
  await shot("04-receipt-pins");
  await click("#reg-distance");
  assert.match(await text(".verdict"), /0\.188269 mm/);
  assert.match(await text(".verdict"), /脚号不同/);
  await click("#reg-row-6");
  assert.equal(await text("#reg-pin"), "7 号 → 10 号");
  await click("#reg-zoom");
  await shot("04-receipt-detail");
  await click("#reg-swap");
  assert.equal(await page.inputValue("#reg-old"), "C5438410");
  assert.equal(await page.inputValue("#reg-new"), "C2688790");
  assert.match(await text(".verdict"), /10\.070321 mm/);
  await click("#reg-pick-1");
  assert.match(await text(".verdict"), /记录相同/);
  await click("#reg-pick-2");
  assert.match(await text(".verdict"), /180°/);
  await click("#reg-pick-3");
  assert.match(await text(".verdict"), /安装字段不同/);
  await click("#reg-pick-4");
  assert.equal(await page.locator("#reg-rows button").filter({hasText:"7 ("}).count(), 2);
  await click("#reg-pick-5");
  assert.equal(await page.locator("#reg-rows tbody tr").count(), 6);
  assert.match(await text(".verdict"), /不适用[\s\S]*数量不同/);
  assert.equal(await page.locator("#reg-seed,#reg-template").count(),0);
  assert.equal(await page.locator("#preview,#save-copy,#accept").count(),0);
  await spans();
  await click("#reg-pick-0");
  await click("#reg-distance");
  if (root) {
    const sheet = await downloadSheet("#reg-template button","user-pair.json");
    assert.deepEqual([sheet.receipts.original.code,sheet.receipts.candidate.code],["C2688790","C5438410"]);
    assert.deepEqual(sheet.candidate.pattern.pads.map(p => p.number),
      await page.evaluate(() => window.BoardFitB5Report.catalogue.survey.items
        .find(r => r.code === "C5438410").pads.map(p => p.pin)));
    results.registration = await page.evaluate(() => {
      const survey = window.BoardFitB5Report.catalogue.survey;
      const codes = new Map(survey.items.map(r => [r.code,r]));
      let transforms = 0, rows = 0, worst = 0;
      for (const pair of survey.aligned) {
        const orig = codes.get(pair.from), cand = codes.get(pair.to);
        for (const [a,b] of [[orig,cand],[cand,orig]]) {
          for (const option of pair.different_assignment ? [false,true] : [false]) {
            const v = window.BoardFitRegistration.inspect(pair, a, b, option);
            const links = v.rows;
            if(v.write_allowed !== false || new Set(links.map(r => r.old.id)).size !== links.length ||
              new Set(links.map(r => r.next.id)).size !== links.length) throw new Error("registration ID");
            for (const r of links) {
              const dx = r.next.x - r.old.x, dy = r.next.y - r.old.y;
              const edge = Math.max(...r.next.bounds.map((value,i) => Math.abs(value - r.old.bounds[i])));
              worst = Math.max(worst,Math.abs(dx - r.delta[0]),Math.abs(dy - r.delta[1]),
                Math.abs(Math.hypot(dx,dy) - r.center),Math.abs(edge - r.edge));
            }
            const reference = links.reduce((a,b) => a.center > b.center ? a : b);
            const image = window.BoardFitDraw.registration(v,reference,option);
            if (/(?:NaN|undefined|Infinity)/.test(image.outerHTML)) throw new Error("invalid registration figure");
            ++transforms;
            rows += links.length;
          }
        }
      }
      const data = window.BoardFitB5Report.catalogue;
      let sheets = 0;
      for(const a of Object.keys(data.readings)) {
        for (const b of Object.keys(data.readings)) {
          if(a === b) continue;
          const sheet = window.BoardFitRegistration.worksheet(data,a,b);
          if(sheet.receipts.original.code !== a || sheet.receipts.candidate.code !== b ||
            JSON.stringify(sheet.original) !== JSON.stringify(data.readings[a].record) ||
            JSON.stringify(sheet.candidate) !== JSON.stringify(data.readings[b].record)) throw new Error("sheet mismatch");
          sheets++;
        }
      }
      return {transforms, rows, worst, sheets, pairs:survey.aligned.length,
        extra:survey.aligned.filter(v => v.different_assignment).length};
    });
    const r = results.registration;
    assert.equal(r.transforms, 2 * (r.pairs + r.extra));
    assert(r.rows >= r.transforms * 6);
    // The source stores translated coordinates rounded to 10 fractional digits.
    assert(r.worst <= 1.3e-10);
    assert.equal(r.sheets,870);
    checks.push(r.transforms + " forward/inverse and alternative assignment transforms");
  } else {
    await click("#reg-seed");
    await phase("intake");
    assert.equal(await page.inputValue("#pair-sheet"),"C2688790-C5438410");
    const record = await perform("#inspect","inspect");
    assert.equal(record.status,"blocked");
    assert(record.catalogue.verified && !record.writable);
    assert(record.findings.some(r => r.field === "receipts.pad_records"));
    await click("#clear-sheet");
    await visit("register");
  }
  await click("#reg-show-C5438410");
  await phase("catalogue");
  assert.match(await text("#doc-check"), /USB4135/);
  checks.push("number vs position, repeated physical pads, inverse, rotation and unmatched quantity");
}

async function downloadSheet(sel, filename="catalogue-template.json") {
  const event = page.waitForEvent("download");
  await click(sel);
  const download = await event;
  const item = path.join(dest,filename);
  await download.saveAs(item);
  const parsed = JSON.parse(fs.readFileSync(item,"utf8"));
  assert.equal(parsed.origin,"catalogue");
  assert(!parsed.original.confirmed && !parsed.candidate.confirmed);
  assert(parsed.candidate.pattern.pads.every(p => p.role === null && p.net === null));
  checks.push("downloaded real receipt sheet without inferred assignments");
  return parsed;
}
async function manualSheet() {
  await click("#fill-blank");
  await click("#edit-candidate");
  await page.selectOption("#candidate-unit","mil");
  assert(await page.locator("#candidate-unit").isEnabled());
  await page.fill("#candidate-mouth_width-raw","328.5");
  await page.fill("#candidate-mouth_width-tolerance","0.25");
  assert(await page.locator("#candidate-unit").isDisabled());
  await page.fill("#candidate-numbers","A5,,7");
  await click("#candidate-add");
  assert.equal(await page.locator("#candidate-physical").count(),0);
  await page.fill("#candidate-numbers","A5，7,7");
  await page.locator("#candidate-pattern-ok").check();
  await click("#candidate-add");
  assert(!await page.locator("#candidate-pattern-ok").isChecked());
  const id = "#candidate-land-0-";
  assert.equal(await page.inputValue(id+"x"),"");
  assert.equal(await page.inputValue(id+"plated"),"");
  assert.equal(await page.locator(".land-entry [data-land]").count(),0);
  for (const [key,value] of Object.entries({x:"2.45",y:"-0.5",width:"1.2",height:"0.6",
    layer:"1",function:"CC1",net:"CC1"})) await page.fill(id +key,value);
  for (const [key,value] of Object.entries({role:"contact",hole:"none",plated:"false",shape:"RECT"}))
    await page.selectOption(id+key,value);
  assert.equal(await page.locator(".land-entry [data-geometry]").count(),0);
  await page.fill(id+"rotation_deg","-90");
  assert.equal(await page.locator(".land-entry [data-geometry]").count(),1);
  assert.match(await page.locator(".land-entry [data-geometry]").getAttribute("transform"),/^rotate\(90 /);
  await click("#candidate-next");
  await page.fill("#candidate-land-1-x","-1.7");
  await page.fill("#candidate-land-1-y","4.45");
  await page.selectOption("#candidate-land-1-role","anchor");
  assert.equal(await page.locator(".land-entry [data-land]").count(),2);
  await click("#candidate-remove");
  assert.equal(await page.locator("#candidate-physical option").count(),2);
  await click("#candidate-undo");
  assert.equal(await page.inputValue("#candidate-land-1-y"),"4.45");
  await click(".land-entry [data-land='0']");
  assert.equal(await page.inputValue(id+"net"),"CC1");
  await page.locator(".land-record").scrollIntoViewIfNeeded();
  await shot("04-manual-pads");
  const event = page.waitForEvent("download");
  await click("#save-draft");
  const draft = await event;
  assert.equal(draft.suggestedFilename(),"B5-unchecked.json");
  const file=path.join(dest,"manual-sheet.json");
  await draft.saveAs(file);
  const raw=fs.readFileSync(file,"utf8");
  const source=JSON.parse(raw);
  const {pads}=source.candidate.pattern;
  assert.deepEqual(pads.map(p=>p.number),["A5","7","7"]);
  assert.equal(pads[0].plated,false);
  assert.equal(pads[0].drill_mm,null);
  assert.equal(pads[2].plated,null);
  assert.equal(pads[1].role,"anchor");
  assert.equal(pads[1].net,null);
  assert.equal(pads[2].rotation_deg,null);
  await click("#clear-sheet");
  await click("#replace-sheet");
  await page.setInputFiles("#input-sheet",file);
  await page.waitForFunction(()=>document.querySelector("#sheet").value.includes("328.5"));
  const inspected=await perform("#inspect","inspect");
  assert(!inspected.writable && inspected.status==="review");
  assert.deepEqual(inspected.sheet.candidate.pattern.pads,pads);
  const reading=inspected.fields.candidate.find(r=>r.key==="mouth_width");
  assert.equal(reading.mm,8.3439);
  assert.equal(reading.raw,"328.5");
  assert.equal(reading.unit,"mil");
  await click("#edit-candidate");
  await page.selectOption("#candidate-physical","1");
  await page.selectOption("#candidate-land-1-hole","slot");
  const bad=await perform("#inspect","inspect");
  assert(!bad.writable && bad.status==="blocked");
  assert(bad.findings.some(f=>f.kind==="blocked" && f.message.includes("开槽")));
  await click("#clear-sheet");
  await click("#replace-sheet");
  checks.push("manual pad rows and repeated numbers, orientation, mil, missing values, draft reload and slot rejection");
}

async function editSheet() {
  await visit("catalogue");
  await page.selectOption("#pair-select", "0");
  await click("#take-pair");
  await phase("intake");
  assert.equal(await page.inputValue("#pair-sheet"),"C2688790-C2919646");
  await click("#edit-board");
  assert.equal(await page.inputValue("#board-board_thickness_mm"),"");
  await page.fill("#board-board_thickness_mm","1.6");
  await page.fill("#housing-standoff_height_mm","2.2");
  await page.fill("#opening-center","12.3");
  await click("#edit-conditions");
  await page.fill("#plug-width_mm","8.23");
  await page.fill("#tolerance-along","0.03");
  await click("#edit-candidate");
  assert.equal(await page.locator("#candidate-add").count(),0);
  await click("#candidate-read-lands > summary");
  assert.equal(await page.locator(".land-entry [data-geometry]").count(),10);
  await page.selectOption("#candidate-physical","7");
  assert.equal(await page.locator("#candidate-land-7-x").count(),0);
  await click("#candidate-read-lands > summary");
  assert.equal(await page.inputValue("#candidate-pad-7-net"),"");
  await page.fill("#candidate-mouth_width-raw","8.30");
  await page.locator("#candidate-ok-mouth_width").check();
  await page.fill("#candidate-mouth_width-corrected","8.33");
  assert(!(await page.locator("#candidate-ok-mouth_width").isChecked()));
  await shot("04-candidate-sheet",true);
  const reviewed = await perform("#inspect","inspect");
  assert(reviewed.catalogue.verified && !reviewed.writable);
  assert.equal(reviewed.status,"review");
  assert.equal(reviewed.sheet.conditions.plug.height_mm,null);
  assert.equal(reviewed.sheet.board.board_thickness_mm,1.6);
  assert.equal(reviewed.sheet.conditions.tolerances_mm.along,0.03);
  assert.equal(reviewed.sheet.candidate.fields.mouth_width.corrected,"8.33");
  const row = reviewed.fields.candidate.find(r => r.key === "mouth_width");
  assert.equal(row.raw,"8.30");
  assert.equal(row.mm,8.33);
  await click("#fill-blank");
  await click("#keep-sheet");
  assert.equal(await page.inputValue("#candidate-mouth_width-corrected"),"8.33");
  await page.selectOption("#pair-sheet","C19274013-C42463335");
  await click("#replace-sheet");
  const incompatible = await perform("#inspect","inspect");
  assert.equal(incompatible.status,"blocked");
  assert(!incompatible.writable && incompatible.catalogue.verified);
  assert(await page.locator("#finding-groups").isVisible());
  await shot("04-measurement-block");
  await click("#fill-example");
  await click("#edit-board");
  await page.fill("#board-board_thickness_mm","");
  await page.fill("#opening-width_mm","7");
  const partial = await perform("#inspect","inspect");
  assert.equal(partial.status,"blocked");
  assert.equal(partial.sheet.board.board_thickness_mm,null);
  assert(!partial.states.direct && !partial.writable);
  assert.equal(partial.independent.candidate.standoff.low_mm,null);
  assert.equal(partial.independent.candidate.checks.mouth_width.remaining_mm,-1.89);
  await click("#intake-bounds > summary");
  await click("#intake-bounds-mouth_width");
  assert.match(await text("#intake-bounds-breakdown"),/-1\.8900/);
  await shot("04-insufficient-width");
  await click("#edit-conditions");
  await page.fill("#tolerance-width","");
  assert.equal(await page.locator("#intake-result h2").count(),0);
  const noTolerance = await perform("#inspect","inspect");
  const width = noTolerance.independent.candidate.checks.mouth_width;
  assert.equal(width.remaining_mm,null);
  assert.equal(width.upper_bound_mm,-1.87);
  assert.equal(width.status,"blocked");
  await click("#clear-sheet");
  await click("#replace-sheet");
  checks.push("a missing board thickness and manufacturing tolerance do not hide an impossible aperture");
  checks.push("reviewed model fields, corrections, retained unknowns, discard guard and vertical conflict");
}

async function compare() {
  await visit("choose");
  if(!root) {
    const first = await perform("#start-ranking","open");
    assert.equal(first.ranking.recommended, "direct");
  }
  assert.equal(await page.locator(".candidate").count(),7);
  await click("#card-direct");
  assert.match(await text(".verdict"), /可原位替换/);
  await click("#candidate-next");
  assert.match(await text(".verdict"), /\+0\.250/);
  await click("#card-shift");
  await click("#candidate-initial");
  assert((await text("#plate")).includes("-0.300 mm"));
  await click("#candidate-final");
  assert((await text("#plate")).includes("+0.050 mm"));
  await shot("05-ranking",true);
  for(const [id, label, view] of [["unknown",/焊盘 10/, "pads"],["mismatch",/J1\.8/,"pads"],
    ["tall",/上沿/, "face"],["shoulder",/止挡/, "side"]]) {
    await click("#card-"+id);
    assert.match(await text(".verdict"),label);
    await click("#issue-0");
    assert.equal(await page.getAttribute("#view-"+view,"aria-pressed"),"true");
    assert.equal(await page.locator("#preview,#save-copy,#open-record").count(),0);
    if (id === "tall") {
      await click("#view-band");
      assert.equal(await page.locator("#plate [data-band]").count(),2);
      assert.match(await text("#plate"),/0\.605 mm/);
      assert.match(await text("#plate"),/两段不相交，差 0\.390 mm/);
      await page.locator("#plate").scrollIntoViewIfNeeded();
      await shot("05-standoff");
      await click("#trial-bounds > summary");
      await click("#trial-bounds-top");
      assert.match(await text("#trial-bounds-breakdown"),/-0\.6050/);
      await shot("05-height-terms");
      await click("#trial-bounds > summary");
      checks.push("derive support intervals, distinguish 0.390 mm separation from 0.605 mm locked-height deficit");
    }
    if(id !== "tall") await shot("05-"+id);
  }
  await click("#card-shift");
  await click("#view-pads");
  await click("#card-data > summary");
  await click("#find-pad-8");
  assert((await page.getAttribute("#plate svg","aria-label")).includes("选中"));
  await click("#view-side");
  await click("#view-face");
  checks.push("rank order, select, localize axial/height/PAD findings, ineligible plans unavailable");
}
async function readOriginal() {
  await visit("reading");
  assert.equal(await page.locator("#save-copy,#scope-ok,#preview").count(),0);
  const frozen = await page.evaluate(() => {
    const r = window.BoardFitB5Report;
    return r && {source:r.ranking.scope.text,fields:r.ranking.advice.fields,study:r.readings};
  });
  const inspected = {cases:0, fields:0, quoted:0, source:0};
  async function verify(text, fields) {
    for (const f of fields) {
      await click("#read-field-"+f.key);
      const state = await page.evaluate(() => {
        const el = document.getElementById("read-rule-text");
        const marks = [...el.querySelectorAll("mark")];
        return {text:el.textContent,marks:marks.map(n=>n.textContent),
          quote:document.querySelector("#read-model-text mark")?.textContent};
      });
      assert.equal(state.text,text);
      if (f.literals.length) {
        assert(state.marks.length);
        for (const word of state.marks) assert(f.literals.some(r => r.text===word));
        inspected.source++;
      }
      if (f.quote?.count) {
        assert.equal(state.quote,f.quote.text);
        assert(text.includes(state.quote));
        inspected.quoted++;
      } else assert(!state.quote);
      inspected.fields++;
    }
    inspected.cases++;
  }
  if(frozen?.study) {
    const study = frozen.study;
    assert.equal(study.cases,study.rows.length);
    assert.equal(study.plan_denials,study.read_only*3);
    for (const r of study.rows) {
      await click("#read-case-"+r.number);
      await verify(r.text,r.advice.fields);
      if (r.preview_only) {
        assert.match(await text("#read-decision"),/未产生写入计划/);
        await click("#read-stops > summary");
        assert.equal(await page.locator("#read-stops ul").count(),3);
        await click("#read-stops > summary");
      }
    }
    if(study.missed.length) {
      await click("#read-case-"+study.missed[0]);
      await click("#read-field-preview_only");
      assert.match(await text("#read-decision"),/漏读/);
      await page.evaluate(()=>window.scrollTo(0,0));
      await shot("05-brief-miss",true);
    }
    await click("#read-case-0");
  }
  if (frozen) await verify(frozen.source,frozen.fields);
  await click("#read-field-keep");
  assert.equal(await page.locator("#read-rule-text mark").count(),4);
  await shot("05-brief",true);
  await visit("choose");
  if(!root) {
    await click("#scope-edit summary");
    const raw = "🧭 Ｊ１　停产，保留外壳和灯窗。暂　不　落盘。";
    await page.locator("#instruction").fill(raw);
    const read = (await perform("#rerank","rank")).ranking;
    assert(read.scope.preview_only && read.counts.eligible===0);
    await visit("reading");
    await verify(raw,read.advice.fields);
    await click("#read-field-ref");
    assert.equal(await text("#read-rule-text mark"),"Ｊ１");
    await click("#read-field-preview_only");
    assert.equal(await page.locator("#read-rule-text mark").textContent(),"暂　不　落盘");
    await visit("choose");
    if(!await page.locator("#reset-instruction").isVisible()) await click("#scope-edit summary");
    await click("#reset-instruction");
    assert.equal((await perform("#rerank","rank")).ranking.counts.eligible,3);
    if(await page.locator("#reset-instruction").isVisible()) await click("#scope-edit summary");
    await click("#card-shift");
  }
  results.readings = inspected;
  checks.push("literal Unicode positions, exact original model excerpts and prohibited writes remain distinct");
}
async function verifyScan() {
  const measured = await page.evaluate(() => {
    const {sweep, ranking, reviews} = window.BoardFitB5Report;
    const summary = {total:0, checked:0, blocked:0, review:0, contacts:0, max_error_mm:0, saved:0,
      areas:0, area_error_mm2:0, overlap_despite_outside:0};
    function compare(a,b) {
      const diff = Math.abs(a-b);
      if (!Number.isFinite(diff) || diff > 1e-7) throw new Error("sweep calculation " + a + " vs " + b);
      summary.max_error_mm = Math.max(summary.max_error_mm,diff);
    }
    // An independent segment-rectangle test. Shrink the pad on all sides
    // until the line segment leaves the inset rectangle, then bisect.
    function depth(row, contact) {
      const intersects = inset => {
        let lo = 0, hi = 1;
        for(const i of [0,1]) {
          const w = row.size_mm[i] / 2 - inset;
          if(w < 0) return false;
          const start = contact.start_mm[i] - row.center_mm[i];
          const d = contact.end_mm[i] - contact.start_mm[i];
          if (!d) {
            if(Math.abs(start)>w) return false;
          } else {
            const a = (-w - start)/d, b = (w - start)/d;
            lo = Math.max(lo, Math.min(a,b));
            hi = Math.min(hi, Math.max(a,b));
          }
        }
        return lo <= hi;
      };
      let a = -200, b = Math.min(...row.size_mm)/2;
      for(let k=0;k<50;k++) {
        const mid = (a+b)/2;
        if (intersects(mid)) a = mid;
        else b = mid;
      }
      return a;
    }
    // Independent integration in the axial frame of the trace. No polygon
    // clipping here. Intersect the functions limiting the transverse span
    // and integrate linearly between every possible change of active bound.
    function bandArea(row,c) {
      const [x,y] = c.start_mm;
      const dx = c.end_mm[0]-x, dy = c.end_mm[1]-y, len = Math.hypot(dx,dy);
      const axis = [dx/len, dy/len], normal = [-axis[1],axis[0]];
      const lo = [[-c.width_mm/2,0]], hi = [[c.width_mm/2,0]];
      let start = 0, stop = len;
      for (const i of [0,1]) {
        const d = row.center_mm[i] - c.start_mm[i], half = row.size_mm[i]/2;
        const p = d - half, q = d + half, a = axis[i], b = normal[i];
        if (Math.abs(b) < 1e-12) {
          start = Math.max(start,Math.min(p/a,q/a));
          stop = Math.min(stop,Math.max(p/a,q/a));
        } else {
          lo.push([Math.min(p/b,q/b),-a/b]);
          hi.push([Math.max(p/b,q/b),-a/b]);
        }
      }
      if (stop<=start) return 0;
      const all = lo.concat(hi), ts = [start,stop];
      for(const [i,[v,m]] of all.entries()) for(const [b,w] of all.slice(i+1)) {
        if (m === w) continue;
        const t = (b-v)/(m-w);
        if(t>start && t<stop) ts.push(t);
      }
      ts.sort((a,b)=>a-b);
      const span = t => Math.max(0,Math.min(...hi.map(([v,m])=>v+m*t))
        - Math.max(...lo.map(([v,m])=>v+m*t)));
      let total = 0;
      for(let i=1;i<ts.length;i++) total += (span(ts[i])+span(ts[i-1]))*(ts[i]-ts[i-1])/2;
      return total;
    }
    function checkArea(row,c) {
      const a = c.strip.area_mm2, poly = c.strip.polygon_mm;
      if ((a>0)!==(poly.length>=3)) throw new Error("empty intersection vs area");
      const px = row.center_mm[0], py = row.center_mm[1];
      const fromVertices = Math.abs(poly.reduce((n,[x,y],i) => {
        const [u,v] = poly[(i+1)%poly.length];
        return n + (x-px)*(v-py) - (y-py)*(u-px);
      },0))/2;
      const err = Math.max(Math.abs(a - bandArea(row,c)), Math.abs(a - fromVertices));
      if (!Number.isFinite(err) || err > 1e-9) throw new Error("projected area " + row.pad + " error " + err);
      summary.area_error_mm2 = Math.max(summary.area_error_mm2,err);
      summary.areas++;
      if (c.inset_mm<0 && a>0) summary.overlap_despite_outside++;
    }
    for(const [key, group] of Object.entries(sweep)) {
      const card = ranking.candidates.find(q=>q.key===key);
      const origin = card.states.direct;
      const {info, samples} = group;
      if(group.saved_hash !== reviews[key].audit.observed_hash) throw new Error("saved position digest");
      for(const [index, point] of samples.entries()) {
        summary.total++;
        summary[point.status]++;
        if(point.um !== info.from_um + index || point.writable !== false || info.writable !== false)
          throw new Error("grid or permissions");
        const actual = origin.along_error_mm + point.um / 1000;
        compare(actual,point.along_error_mm);
        compare(point.center.remaining_mm,origin.center_limit_mm - origin.margins.center.uncertainty_mm - Math.abs(actual));
        if(point.um === info.picked_um) {
          summary.saved++;
          compare(point.track_length_mm,reviews[key].audit.track_length_mm);
          if(JSON.stringify(point.contacts) !== JSON.stringify(reviews[key].audit.necessary_changes.contacts))
            throw new Error("saved placement and contact not identical");
        }
        if (!point.routed) {
          if(point.changed_nets || point.contacts || !point.reasons.length) throw new Error("failed point metrics");
          continue;
        }
        if(point.other_nets.length || point.unrouted_pairs || point.contacts.length!==10 ||
          point.changed_nets.length + point.preserved_nets.length !== info.net_count)
          throw new Error("calculated coverage");
        for(const row of point.contacts) for(const c of [row.prior,row.current]) {
          summary.contacts++;
          checkArea(row,c);
          compare(c.inset_mm,depth(row,c));
          compare(c.inset_mm,Math.min(...c.point_mm.map((x,i)=>row.size_mm[i]/2-Math.abs(x-row.center_mm[i]))));
        }
      }
    }
    return summary;
  });
  assert.equal(measured.total,309);
  assert.equal(measured.checked,301);
  assert.equal(measured.blocked,6);
  assert.equal(measured.review,2);
  assert.equal(measured.contacts,6060);
  assert.equal(measured.areas,measured.contacts);
  assert(measured.overlap_despite_outside>0);
  checks.push("independent strip integration and displayed vertex areas for every witness");
  assert.equal(measured.saved,3);
  checks.push("all 309 grid points, 6060 witness segments checked by independent bisection");
  return measured;
}

async function inspectBound(key, required) {
  await click("#travel-proof");
  const target = page.locator("#travel-required");
  assert.equal(await target.evaluate(el=>el.open),true);
  const proof = JSON.parse(await target.locator("#bound-raw .raw").textContent());
  assert.deepEqual(proof.required_nets,required);
  assert.equal(proof.lower_bound,required.length);
  assert.equal(proof.writable,false);
  const pair = target.locator("[data-bound]");
  if(!required.length) {
    assert.equal(proof.witnesses.length,0);
    assert.equal(await pair.count(),0);
    assert.match(await text("#travel-required"),/尚未发现必改网络/);
    return {required,witnesses:0};
  }
  const traces = [...new Set(proof.witnesses.map(w=>w.net))].sort();
  assert.deepEqual(traces,required);
  const data = {required,witnesses:0,readings:0,layouts:0,maxError:0};
  for(const [i,w] of proof.witnesses.entries()) {
    await page.selectOption("#bound-pick",String(i));
    const marks = await pair.evaluateAll(list=>list.map(p=>({...p.dataset})));
    assert.equal(marks.length,2);
    const contact=w.reason==="contact";
    assert.equal(contact,w.net===w.pad_net);
    // Minimum distance from a point of the fixed feature to the rectangle.
    // Minimise the convex distance (or negative signed inset) on the finite
    // segment. This does not reuse the Python edge or corner construction.
    const compute=(center,size,contact) => {
      const cost = t => {
        const u = [0,1].map(j => Math.abs(w.start_mm[j]+t*(w.end_mm[j]-w.start_mm[j])-center[j]) - size[j]/2);
        return contact ? Math.max(...u) : Math.hypot(...u.map(x=>Math.max(x,0)))-w.radius_mm;
      };
      let a=0,b=1;
      for(let k=0;k<96;k++) {
        const c=(2*a+b)/3,d=(a+2*b)/3;
        if(cost(c)<=cost(d)) b=d;
        else a=c;
      }
      return (contact?-1:1)*Math.min(cost(0),cost(1),cost((a+b)/2));
    };
    const check = (x,y) => {
      const e=Math.abs(x-y);
      assert(Number.isFinite(e) && e<1e-8,"interval witness disagrees");
      data.maxError=Math.max(e,data.maxError);
    };
    for(const [j,v] of marks.entries()) {
      assert.equal(v.net,w.net);
      assert.equal(v.bound,w.reason);
      assert.equal(Number(v.delta),j===0?proof.low_mm:proof.high_mm);
      const actual=compute(w.centers_mm[j],w.size_mm,contact);
      check(actual,Number(v.reading));
      check(actual,(contact?w.insets_mm:w.gaps_mm)[j]);
      data.readings++;
    }
    if(contact){
      const [a,b]=w.swept_mm;
      check(compute(a.map((m,j)=>(m+b[j])/2),a.map((m,j)=>b[j]-m),true),w.max_swept_inset_mm);
      assert(w.max_swept_inset_mm<=0);
    } else {
      assert(w.gap_upper_bound_mm<proof.spacing_mm);
      check(Math.max(...w.gaps_mm),w.gap_upper_bound_mm);
    }
    data.witnesses++;
  }
  const show = proof.witnesses.findIndex(w=>w.net===(key==="shift"?"CC2":"VBUS"));
  assert(show>=0);
  await page.selectOption("#bound-pick",String(show));
  await target.evaluate(el=>el.scrollIntoView({block:"start"}));
  await shot("05-interval-"+key);
  const original=page.viewportSize();
  for (const [width,height] of [[320,568],[390,844],[768,1024],[1440,900]]) {
    await page.setViewportSize({width,height});
    const valid=await target.evaluate(el=>{
      const chart=el.querySelector(".drawing"), pick=el.querySelector("select");
      return document.documentElement.scrollWidth===innerWidth && chart.clientWidth>0 &&
        [chart,pick].every(n=>n.getBoundingClientRect().left>=-1 && n.getBoundingClientRect().right<=innerWidth+1) &&
        !/(NaN|undefined|Infinity)/.test(chart.querySelector("svg").outerHTML);
    });
    if(!valid) await shot("overflow-bound-"+key+"-"+width,true);
    assert(valid,"interval figure overflow at "+width);
    data.layouts++;
    if(width===390 && key==="shift"){
      await target.evaluate(el=>el.scrollIntoView({block:"start"}));
      await shot("05-interval-mobile");
    }
  }
  await page.setViewportSize(original);
  return data;
}

async function trialTravel() {
  if(root && !(await page.evaluate(() => Boolean(window.BoardFitB5Report?.sweep)))) return;
  const poke = async id => {
    if (root) return click(id);
    const d = await perform(id,"sample");
    assert.equal(d.sample.writable,false);
    assert(!d.id);
    return d;
  };
  await poke("#open-travel");
  await phase("travel");
  results.travel = root ? await verifyScan() : {dynamic:true};
  assert.equal(await text("#travel-value"),"-0.350 mm");
  assert.match(await text("#travel-result"),/0\.050 mm/);
  assert.equal(await page.locator("#travel-result [data-pad='J1.B5']").count(),2);
  await shot("05-travel",true);
  const bounds={shift:await inspectBound("shift",["CC1","CC2","VBUS"])};
  await click("#travel-required > summary");
  await click("#contact-area");
  const areas = await page.locator("#travel-result [data-area]").evaluateAll(list=>
    list.map(shape=>Number(shape.dataset.area)));
  assert.deepEqual(areas,[.0525,.175]);
  assert.match(await text("#travel-result"),/-0\.050 mm/);
  assert.match(await text("#travel-result"),/投影重叠/);
  await page.locator("#travel-result .split").scrollIntoViewIfNeeded();
  await shot("05-area");
  await click("#contact-depth");
  assert.equal(await page.locator("#travel-result [data-area]").count(),0);
  checks.push("nonzero projected overlap does not erase negative centreline inset or clearance issues");
  await poke("#travel-edge");
  assert.equal(await text("#travel-value"),"-0.300 mm");
  assert.equal(await page.locator("#travel-result [data-state=edge]").count(),2);
  assert.equal(await page.locator("#travel-result [data-status=review]").count(),1);
  await page.locator("#travel-result .split").scrollIntoViewIfNeeded();
  await shot("05-touch");
  await page.locator("#travel-um").focus();
  await page.keyboard.press("ArrowLeft");
  if(!root) {
    assert.equal(await page.locator("#travel-result [data-pad]").count(),0);
    await poke("#travel-run");
  }
  assert.equal(await text("#travel-value"),"-0.301 mm");
  assert.equal(await page.locator("#travel-result [data-status=checked]").count(),1);
  assert.equal(await page.locator("#travel-result [data-state=outside]").count(),1);
  await page.selectOption("#contact-pad","J1.A12");
  assert.equal(await page.locator("#travel-result [data-net=GND]").count(),2);
  await poke("#travel-outside");
  assert.equal(await page.locator("#travel-result [data-status=blocked]").count(),1);
  assert.equal(await page.locator("#travel-result [data-pad]").count(),0);
  await poke("#travel-negative");
  assert.equal(await text("#travel-value"),"+0.250 mm");
  assert.equal(await page.inputValue("#contact-pad"),"J1.A5");
  bounds.negative=await inspectBound("negative",["VBUS"]);
  await poke("#travel-opposite");
  assert.equal(await page.locator("#travel-result [data-status=review]").count(),1);
  await poke("#travel-direct");
  assert.equal(await text("#travel-value"),"0.000 mm");
  bounds.direct=await inspectBound("direct",[]);
  results.travel.bounds=bounds;
  checks.push("continuous interval bound with independent old trace distances, entry, endpoints and narrow layouts");
  assert.equal(await page.locator("#preview,#save-copy,#scope-ok,#open-record").count(),0);
  await visit("choose");
  assert.equal(await page.getAttribute("#card-shift","aria-pressed"),"true");
  checks.push("same board trial contacts, edge, keyboard step, geometry rejection and no transfer of a sampled pose");
}

async function verifyMount() {
  await visit("fixed");
  await visible("#mount-info");
  const both = JSON.parse(await page.locator("#mount-data .raw").textContent());
  const positions = Object.keys(both.after.fixed).sort();
  assert.deepEqual(positions,["D1","D2","H1","H2","H3","H4","S1"]);
  assert.deepEqual(both.after.fixed,both.before.fixed);
  assert.deepEqual(both.after.fixed_heights,both.before.fixed_heights);
  const saved = both.after.ports.J1, base = both.before.ports.J1;
  assert.deepEqual(base.origin_mm,[3.4,27]);
  assert.deepEqual(saved.origin_mm,[3.4,26.65]);
  assert.equal(await page.locator("[data-mount-ref]").count(),8);
  assert.match(await text("#mount-info"),/-0\.350 mm/);
  assert.match(await text("#mount-info"),/\+0\.350 mm/);
  await shot("06-mount");
  const rows = [];
  for (const step of ["before","after"]) {
    const scene = both[step];
    await click("#mount-"+step);
    await click("#mark-J1");
    const drawn = await page.evaluate(() => {
      const pcb = document.querySelector("[data-board=xy]");
      const d = pcb.getBBox();
      const points = [...document.querySelectorAll("[data-mount-ref]")];
      return Object.fromEntries(points.map(el => [el.dataset.mountRef,
        [(el.cx.baseVal.value-d.x)*70/d.width,(d.y+d.height-el.cy.baseVal.value)*48/d.height]]));
    });
    let max = 0;
    for (const key of ["J1",...positions]) {
      const item = key==="J1" ? scene.ports.J1.origin_mm : scene.fixed[key].part_mm;
      const error = Math.hypot(...item.map((n,i)=>n-drawn[key][i]));
      assert(error < 0.00001,key+" drawing drifted by "+error+" mm");
      max = Math.max(max,error);
    }
    await click("#mount-side");
    const projection = await page.evaluate(() => {
      const pcb = document.querySelector("[data-z]"), box = pcb.getBBox();
      const [bottom,top,ceiling] = pcb.dataset.z.split(",").map(Number);
      const axis = document.querySelector("[data-axis]");
      const scale = box.height/(top-bottom);
      return {bottom,top,ceiling,axis:top+(box.y-axis.getPointAtLength(0).y)/scale,
        height:document.querySelector("[data-height]").getBBox().height/scale};
    });
    assert.equal(projection.top,scene.wall_mm+scene.standoff_mm+scene.board_thickness_mm);
    assert.equal(projection.ceiling,projection.top+scene.top_room_mm);
    assert(Math.abs(projection.axis-scene.ports.J1.mouth_mm[2]) < 0.00001);
    assert(Math.abs(projection.height-(step==="after"?3.3:3.2)) < 0.00001);
    if (step==="after") await shot("06-height");
    await click("#mount-heights");
    assert.equal(await page.inputValue("#height-ref"),"J2");
    assert.match(await text("#mount-info"),/\+0\.040/);
    const heights = await page.evaluate(() => {
      const svg = document.querySelector("svg[data-plot-scale]");
      const elements = [...svg.querySelectorAll("[data-fixed-height]")];
      const drawn = Object.fromEntries(elements.map(el => [el.dataset.fixedHeight,
        el.getBBox().height / Number(svg.dataset.plotScale)]));
      const widths = [...svg.querySelectorAll("[data-gap-term]")].map(el=>el.getBBox().width);
      return {drawn, fractions:widths.map(v=>v/widths.reduce((a,b)=>a+b,0))};
    });
    assert.equal(Object.keys(heights.drawn).length,19);
    for (const [ref, v] of Object.entries(heights.drawn)) {
      assert(Math.abs(v - scene.fixed_heights[ref].height_mm) < 1e-5,ref);
    }
    [0.3,0.5,0.2].forEach((v,i)=>assert(Math.abs(v-heights.fractions[i])<1e-6));
    if (step==="after") {
      await page.evaluate(()=>window.scrollTo(0,0));
      await shot("06-clearance");
    }
    await click('[data-height-ref="C3"]');
    assert.equal(await page.inputValue("#height-ref"),"C3");
    assert.match(await text("#mount-info"),/\+0\.540/);
    await page.selectOption("#height-ref","S1");
    assert.match(await text("#mount-info"),/\+3\.040/);
    rows.push({step,projection,drawn,max,heights});
    await click("#mount-top");
  }
  for(const name of positions) {
    if(name==="D2" || name==="H4") await click('[data-mount-ref="'+name+'"]');
    else await click("#mark-"+name);
    assert.equal(await page.locator("svg[data-selection]").getAttribute("data-selection"),name);
    assert.match(await text("#mount-info"),/0\.000 mm/);
    assert.match(await text("#mount-info"),/\+0\.200 mm/);
    if(name==="D2" || name==="H4") await shot("06-fixed-"+name);
  }
  await click("#mark-J1");
  results.mounts = rows;
  checks.push("two boards, 16 XY positions, two Z profiles and seven fixed-point selectors");
  checks.push("two 19-body cover envelopes and scaled reserve segments measured on SVG");
  await visit("readback");
}

async function verifyBoard() {
  await phase("readback");
  await visible("#layer-diff");
  assert.match(await text("#read-plot"), /独立回读通过/);
  assert.match(await text("#read-plot"), /60 \/ 60/);
  assert((await text(".stats")).includes("12 / 15"));
  assert.equal(await page.locator("[data-drill]").count(),4);
  assert.equal(await page.locator("#trace-proof [data-trace=VBUS]").count(),2);
  assert.match(await text("#trace-proof"), /-0\.025 mm/);
  assert.match(await text("#trace-proof"), /0\.450 mm/);
  await click("#trace-1");
  assert.equal(await page.locator("#trace-proof [data-trace=CC1]").count(),2);
  await click("#trace-2");
  assert.equal(await page.locator("#trace-proof [data-trace=CC2]").count(),2);
  await click("#trace-3");
  assert.match(await text("#trace-proof"), /J1.B12/);
  await click("#trace-0");
  await page.locator("#trace-proof").scrollIntoViewIfNeeded();
  await shot("06-why-copper");
  await click("#pad-contacts > summary");
  await page.selectOption("#contact-pad","J1.B12");
  assert.equal(await page.locator("#pad-contacts [data-state=near]").count(),2);
  await page.locator("#pad-contacts .drawing").scrollIntoViewIfNeeded();
  await shot("06-inset");
  await click("#pad-contacts > summary");
  await click("#locate-trace");
  assert.equal(await page.inputValue("#net"),"VBUS");
  checks.push("four nearest gaps from old copper at saved poses and three necessary networks");
  await click("#layer-before");
  await click("#layer-after");
  await click("#layer-diff");
  await page.selectOption("#net","VBUS");
  await click("#zoom");
  assert((await text("#read-plot")).includes("有铜线变化"));
  await shot("06-copper-detail");
  await click("#zoom");
  await page.selectOption("#net","VIN");
  assert((await text("#read-plot")).includes("铜线保留"));
  await page.selectOption("#net","");
  await click("#copper-diff > summary");
  await click("#disk-CC1");
  assert.equal(await page.inputValue("#net"),"CC1");
  await click("#copper-diff > summary");
  await page.selectOption("#net","");
  await shot("06-recheck",true);
  checks.push("read both board views and four drill diameters, isolate changed and retained traces");
  await verifyMount();
}

async function protectMasks() {
  if (!root || !await page.evaluate(()=>Boolean(window.BoardFitB5Report?.protection))) return;
  await visit("choose");
  await visit("locks");
  const source=JSON.parse(fs.readFileSync(path.join(root,"验收资源","locks.json"),"utf8"));
  const keys=Object.keys(source.reference);
  const sets={};
  for (const k of keys) {
    const audit=JSON.parse(fs.readFileSync(path.join(root,"验收资源",k+"-readback.json"),"utf8"));
    assert(audit.necessary_changes.equals_lower_bound);
    sets[k]=audit.necessary_changes.required_nets;
  }
  assert.match(await text("#protect-verdict"),/保护范围/);
  assert.equal(await page.locator("#protection-plot [data-trace=VBUS]").count(),2);
  await shot("05-vbus");
  await click("#protect-gap-1");
  assert.match(await text("#protection-plot"),/0\.010 mm/);
  await click("#protect-alternative");
  assert.equal(await page.getAttribute("#protection-plot","data-key"),"direct");
  assert.match(await text("#protect-verdict"),/所有铜线/);
  await click("#protect-none");
  const masks=[], counts={eligible:0,blocked:0};
  let last=0;
  for(let j=0;j<2**source.direct.length;j++){
    const mask=j^(j>>1);
    if(j) await click("#protect-"+source.direct[Math.log2(last^mask)]);
    last=mask;
    const nets=source.direct.filter((n,i)=>mask & 2**i);
    assert.equal(await page.getAttribute("#protection-plot","data-mask"),String(mask));
    let allowed=0;
    for (const k of keys) {
      const clashes=sets[k].filter(n=>nets.includes(n));
      const status=clashes.length?"blocked":"eligible";
      counts[status]++;
      if(!clashes.length) allowed++;
      const card="#protect-card-"+k;
      await click(card);
      assert.equal(await page.getAttribute(card,"aria-pressed"),"true");
      assert.equal(await page.locator("#protect-verdict .chip."+status).count(),1);
      assert.equal(await page.getAttribute("#protection-plot","data-key"),k);
      assert.deepEqual(source.rows[mask].items[k].collisions,clashes);
      assert.equal(await page.locator("#protect-alternative").count(),Number(clashes.length>0));
      if(clashes.length) {
        const names=await page.locator("#protection-plot [data-trace]").evaluateAll(
          rows=>rows.map(r=>r.dataset.trace));
        assert(names.length===2 && names.every(n=>clashes.includes(n)));
      }
    }
    assert((await text("#protection-summary")).includes("可试改 "+allowed+" 款"));
    masks.push(mask);
  }
  assert.deepEqual(counts,{eligible:52,blocked:44});
  assert.equal(new Set(masks).size,32);
  await click("#protect-all");
  await click("#protect-gap-2");
  assert.equal(await page.locator("#protection-plot [data-trace=CC2]").count(),2);
  await shot("05-all-locks",true);
  await click("#protect-none");
  await click("#protect-VBUS");
  await visit("readback");
  results.protection={masks:masks.length,selected:counts,assessments:source.stats.assessments};
  checks.push("32 protection combinations, 96 selections against independent saved net requirements");
}

async function staticReadback() {
  await click("#open-record");
  await verifyBoard();
  for (const key of ["direct","negative","shift"]) {
    await click("#record-"+key);
    assert((await text("#read-plot")).includes("独立回读通过"));
    if (key === "direct") assert.match(await text("#trace-proof"), /全部保留/);
    if (key === "negative") assert.match(await text("#trace-proof"), /0\.200 mm/);
    if(key !== "shift") assert((await text("#page")).includes("只能查看"));
    assert.equal(await page.locator("#disk-delivery").count(),key==="shift"?1:0);
  }
  await deliveryList();
  assert.equal(await page.locator("#rollback,#accept,#copy,#reject,#save-copy").count(),0);
  assert(!requests.some(x => x.startsWith("POST ")));
  checks.push("three verified historical records, no mutation or HTTP");
}

async function deliveryList() {
  await click("#disk-delivery > summary");
  if (root) assert.match(await text("#disk-delivery"),/30 项明示值/);
  assert.match(await text("#disk-delivery"), /6 个工程文件、10 个附件/);
  assert.equal(await page.locator("#disk-delivery tbody tr").count(),10);
  assert.equal(await page.locator("#disk-delivery a").count(),0);
  assert.equal(await page.locator("#disk-delivery tbody code").evaluateAll(list=>
    list.every(el=>/^[0-9a-f]{64}$/.test(el.textContent))),true);
  await page.locator("#disk-delivery").evaluate(el=>el.scrollIntoView({block:"center"}));
  await shot("06-delivery");
  await click("#disk-delivery > summary");
  checks.push("handoff receipt and 10 independent attachment digests");
}

async function rankAndSave() {
  await click("#scope-edit summary");
  const vbus = page.locator('.choices input[value="VBUS"]');
  await vbus.check();
  assert(await page.locator("#preview").isDisabled());
  const changed = (await perform("#rerank","rank")).ranking;
  assert(changed.scope.protected_nets.includes("VBUS"));
  assert.equal(changed.counts.eligible,1);
  await click("#card-shift");
  assert((await text(".verdict")).includes("VBUS"));
  const locked=changed.candidates.find(r=>r.key==="shift");
  assert.equal(locked.status,"blocked");
  assert.deepEqual(locked.frozen_copper.nets,["VBUS"]);
  assert.equal(await page.locator("#preview,#scope-ok,#save-copy").count(),0);
  assert.equal(await page.locator("#plate [data-trace=VBUS]").count(),2);
  await click("#issue-1");
  assert.match(await text("#plate"),/J1\.B12/);
  await click("#issue-0");
  assert.match(await text("#plate"),/J1\.B5/);
  assert.match(await text("#plate"),/0\.285 mm/);
  assert.match(await text("#plate"),/-0\.025 mm/);
  checks.push("lock refusal locates both VBUS violations without a preview");
  await shot("05-locked", true);
  await click("#reset-instruction");
  await click("#preset-limit");
  assert(await page.locator("#scoreboard").evaluate(el => el.inert));
  const limited = (await perform("#rerank","rank")).ranking;
  assert.equal(limited.scope.max_shift_mm,0.32);
  await click("#card-shift");
  assert.match(await text(".verdict"), /-0\.320/);
  assert.match(await text(".verdict"), /\+0\.020/);
  const bounded = await perform("#open-travel","sample");
  assert.equal(bounded.sample.um,-320);
  const restricted = await perform("#travel-center","sample");
  assert.equal(restricted.sample.status,"blocked");
  await visit("choose");
  await click("#scope-edit summary");
  await click("#preset-fixed");
  const fixed = (await perform("#rerank","rank")).ranking;
  assert.equal(fixed.scope.max_shift_mm,0);
  assert.equal(fixed.counts.eligible,1);
  await click("#preset-read");
  const view = (await perform("#rerank","rank")).ranking;
  assert.equal(view.counts.eligible,0);
  assert(view.scope.preview_only);
  assert.equal(await page.locator("#scope-ok,#save-copy,#preview").count(),0);
  checks.push("fixed, 0.320 mm cap, blocked trial above cap and read-only intent preclude a plan");
  await click("#reset-instruction");
  if(fixture.model) await page.locator("#ask-local").check();
  const original = (await perform("#rerank","rank")).ranking;
  assert.equal(original.counts.eligible,3);
  assert(!original.advice.can_approve);
  if(fixture.model) {
    assert.equal(original.advice.status,"observed");
    results.local_advice = original.advice;
    await visit("reading");
    await click("#read-field-keep");
    await click("#read-raw > summary");
    assert((await page.locator("#read-raw .raw").textContent()).includes(original.advice.raw));
    await visit("choose");
  }
  assert(await page.locator("#preview").isDisabled());
  await click("#scope-ok");
  await perform("#preview","preview");
  assert(await page.locator("#save-copy").isDisabled());
  assert((await perform("#discard-preview","discard")).discarded);
  const empty = await perform("#decline","decline");
  assert(empty.source_unchanged && !empty.copy_created);
  checks.push("protect VBUS, rank again, discard preview, decline all and verify baseline");
  await perform("#start-ranking","open");
  await click("#card-shift");
  await page.locator("#scope-ok").focus();
  await page.keyboard.press("Space");
  assert((await perform("#preview","preview")).model === "BF-1002");
  await shot("05-preview");
  await click("#save-ok");
  const disk = await perform("#save-copy","save");
  assert.equal(disk.status, "pending");
  assert.equal(disk.audit.passed,true);
  assert.equal(disk.active_hash,disk.baseline_hash);
  assert.deepEqual(disk.audit.changed_nets,["CC1","CC2","VBUS"]);
  results.saved = {id:disk.id,base:disk.baseline_hash,trial:disk.audit.observed_hash};
  await verifyBoard();
  const accepted = await perform("#accept","review");
  assert.equal(accepted.active_hash,results.saved.trial);
  assert.equal(accepted.status,"accepted");
  await shot("06-accepted");
  const writable = await perform("#copy","copy");
  assert(writable.rechecked);
  assert((await text(".review-actions")).includes("编辑副本已复核"));
  assert.equal(writable.handoff.project_files,6);
  assert.equal(Object.keys(writable.handoff.attachments).length,10);
  await deliveryList();
  checks.push("two separate explicit confirmations, pending review, accept and independent editable copy");
}

async function restart() {
  const {id,base,trial} = fixture.saved;
  await visit("readback");
  const list = await perform("#history","history");
  assert(list.reviews.some(r => r.id === id && r.status === "accepted"));
  const opened = await perform("#resume-"+id,"resume");
  assert.equal(opened.active_hash,trial);
  assert.equal(opened.reading.scope.text,opened.instruction);
  assert.equal(opened.reading.archived_model,opened.model);
  assert(!opened.reading.advice.can_approve);
  await visit("reading");
  assert.match(await text(".reading-lead"),/J1/);
  assert.match(await text("#page"),/冻结记录/);
  await visit("readback");
  const restored = await perform("#rollback","review");
  assert.deepEqual(restored.reading,opened.reading);
  assert.equal(restored.active_hash,base);
  assert.equal(restored.status,"rolled_back");
  assert.equal((await perform("#reread","resume")).active_hash,base);
  await shot("07-rollback");
  await page.reload();
  await phase("readback");
  await perform("#history","history");
  assert.equal((await perform("#resume-"+id,"resume")).status,"rolled_back");
  await visit("choose");
  await perform("#start-ranking","open");
  await click("#scope-ok");
  await perform("#preview","preview");
  await click("#save-ok");
  const trial2 = await perform("#save-copy","save");
  await phase("readback");
  const no = await perform("#reject","review");
  assert(no.status === "rejected" && no.active_hash === trial2.baseline_hash);
  results.recovered = {id,status:restored.status,base:restored.active_hash,rejected:no.id};
  checks.push("new Python server, reopen, rollback, reload, reject independent direct trial");
}

async function benchmark() {
  if (!root || !(await page.locator('a[href="#compare"]').count())) return;
  await visit("compare");
  await visible("#bench-B2");
  assert.match(await text("#bench-metrics"),/12 \/ 14/);
  await shot("07-b2-local",true);
  await click("#compare-full");
  assert.match(await text("#bench-side"),/12 条网超出初始范围/);
  assert.match(await text("#bench-metrics"),/16 件/);
  await shot("07-b2-full");
  await click("#compare-retrace");
  await page.selectOption("#compare-net", "LEDK");
  assert.match(await text("#bench-side"),/LEDK/);
  assert.match(await text(".canvas"),/LEDK · 铜线变化/);
  await shot("07-b2-retrace");
  await click("#row-local");
  assert.match(await text(".canvas"),/LEDK · 铜线保留/);
  await click("#bench-B5-shift");
  await click("#compare-redraw");
  assert.match(await text("#bench-side"),/仅在内存试算/);
  assert.match(await text("#bench-side"),/GND、SHIELD/);
  await page.selectOption("#compare-net","SHIELD");
  await shot("07-j1-redraw");
  await click("#compare-local");
  assert.match(await text(".canvas"),/SHIELD · 铜线保留/);
  for(const k of ["B5-direct","B5-negative","A","B","C","B2"]) {
    await click("#bench-"+k);
    assert(await page.locator("svg [data-part]").count()>=20);
    assert(!(await text("#page")).includes("undefined"));
  }
  results.comparison = true;
  checks.push("compare saved positions, LEDK, 3 limited redraws, all 7 synthetic groups");
}

async function openEvidence(a, file) {
  let popup, download, timer;
  const ready = new Promise((resolve,reject) => {
    popup = tab => resolve({tab});
    download = target => resolve({target});
    timer = setTimeout(() => reject(new Error("local evidence did not open: " + path.basename(file))),12500);
    page.on("popup",popup);
    page.on("download",download);
  });
  try {
    const [{tab,target}] = await Promise.all([ready,a.click()]);
    if (target) {
      assert.equal(fileURLToPath(target.url()),file);
      assert.deepEqual(fs.readFileSync(await target.path()),fs.readFileSync(file));
      return "download";
    }
    await tab.waitForLoadState();
    assert.equal(fileURLToPath(tab.url()),file);
    if (/\.png$/i.test(file)) {
      assert(await tab.locator("img").evaluate(img=>img.complete && img.naturalWidth>0));
    }
    await tab.close();
    return "opened";
  } finally {
    clearTimeout(timer);
    page.off("popup",popup);
    page.off("download",download);
  }
}
async function optics() {
  if (!root || !(await page.locator('a[href="#optics"]').count())) return;
  await visit("optics");
  const data = JSON.parse(fs.readFileSync(path.join(root,"验收资源","optics.json"),"utf8"));
  assert.equal(data.write_allowed,false);
  assert.equal(data.confirmed,false);
  assert.equal(data.rows.length,32);
  assert.equal(Object.keys(data.observations).length,12);
  assert.match(await text(".canvas"), /10\.25[\s\S]*8\.64/);
  assert.match(await text("#page"), /最小间距差[\s\S]*1\.51 \/ 0\.12/);
  await shot("08-optics");
  for(const [key,pattern] of [["front",/轴高待核/],["mate",/相减 +4\.80/],["land",/长槽/]]) {
    await click("#optic-"+key);
    assert.equal(await page.inputValue("#optic-region"),key);
    assert.match(await text(".canvas"), pattern);
    assert.equal(await page.locator(".canvas [data-optics="+key+"]").count(),1);
    if(key!=="land") await shot("08-optics-"+key);
  }
  const sum = {page:0,crop:0,agree:0,equal_miss:0};
  const exact = (v,target) => typeof v==="string" && (v.trim()===target.trim() ||
    [v.trim(),target.trim()].every(t => /^[+-]?([0-9]*\.)?\d+$/.test(t)) && Number(v)===Number(target));
  const prior=data.rows.map(r => {
    const q=exact(r.page.value,r.expected), s=exact(r.crop.value,r.expected);
    const agreed = typeof r.crop.value==="string" && exact(r.page.value,r.crop.value);
    sum.page+=Number(q);
    sum.crop+=Number(s);
    sum.agree+=Number(agreed);
    sum.equal_miss+=Number(agreed && !q);
    return {...r, wrong:!q || !s, recovered:!q && s, agree:agreed && !q, blank:!r.expected, all:true};
  });
  assert.equal(data.agreement,sum.agree);
  assert.equal(data.false_agreement,sum.equal_miss);
  assert.deepEqual([data.summary.page.correct,data.summary.crop.correct],[sum.page,sum.crop]);
  let cases=0;
  for(const doc of ["USB4135","USB4125","both"]) {
    await page.selectOption("#optic-doc",doc);
    for(const view of ["mate","front","land","all"]) {
      await page.selectOption("#optic-region",view);
      for(const filter of ["blank","wrong","recovered","all","agree"]) {
        await page.selectOption("#optic-filter",filter);
        const list=prior.filter(r=>(doc==="both" || r.name===doc) && (view==="all"||r.group===view) && r[filter]);
        const read=await page.locator("#optic-table tbody tr").evaluateAll(rows=>
          rows.map(row=>[row.cells[2].innerText,row.cells[3].innerText,...Array.from(row.cells).slice(4,6)
            .map(c=>c.querySelector("strong").textContent)]));
        assert.deepEqual(read,list.map(r=>[r.title,r.expected||"未标",
          ...[r.page,r.crop].map(o=>o.value===null?"无回执":o.value||"空")]));
        cases++;
      }
    }
  }
  await page.locator("#optic-filter").scrollIntoViewIfNeeded();
  await shot("08-optics-agree",true);
  await click("#optic-evidence > summary");
  assert.equal(await page.locator(".optic-raw").count(),12);
  await click("#optic-evidence > summary");
  await page.selectOption("#optic-filter","all");
  let drills=0;
  if (fixture.full) {
    assert.equal(await page.locator(".optic-library [id^=optic-slot-]").count(),8);
    assert.match(await text(".optic-library"), /21 \/ 37 项[\s\S]*2 \/ 37 项/);
    await page.locator(".optic-library").scrollIntoViewIfNeeded();
    await shot("08-optics-grid");
    for(const code of ["C3151650","C5246813"]) {
      for(const id of ["e39","e40","e41","e42"]) {
        await click("#optic-slot-"+code+"-"+id);
        await phase("catalogue");
        assert.equal(await page.inputValue("#drill-entity"),code+"/"+id);
        assert.equal(await page.locator("#drill-entity option").count(),4);
        assert.equal(await text(".drawhead strong"),"孔型 / "+code+" · "+id);
        const {pin,source_hole:hole}=await page.evaluate(([code,id])=>
          window.BoardFitB5Report.catalogue.survey.items.find(r=>r.code===code).pads.find(p=>p.id===id),[code,id]);
        assert.equal(hole.definition_mil.holeType,"SLOT");
        assert.equal(hole.drilled,true);
        const width=(Math.min(hole.definition_mil.width,hole.definition_mil.height)*.0254).toFixed(6);
        const length=(Math.max(hole.definition_mil.width,hole.definition_mil.height)*.0254).toFixed(6);
        assert.equal(await page.locator(".canvas svg").getAttribute("aria-label"),
          code+" · "+pin+" 号  /  "+id+"，局部孔型，长 "+length+" 宽 "+width+" mm");
        if (id==="e41") await shot("08-slot-"+code);
        await visit("optics");
        drills++;
      }
      await click("#optic-pad-"+code);
      await phase("catalogue");
      assert.equal(await page.locator("#drill-entity").count(),0);
      await visit("optics");
    }
  }
  results.optics={...sum,cases,drills};
  checks.push("2 drawing revisions, 12 literal reads, 60 document, view and result filters");
}

async function proof() {
  await visit("proof");
  await visible(".guide");
  await shot("08-proof",true);
  if(root) {
    const links = await page.locator(".evidence-link").all();
    assert(links.length >= 3);
    results.links = [];
    for(const a of links) {
      const href = await a.getAttribute("href");
      assert(!href.includes("..") && !href.includes(":") && !href.startsWith("/"));
      const file = path.resolve(root, href);
      assert(!path.relative(root,file).startsWith("..") && fs.statSync(file).isFile());
      const action = await openEvidence(a,file);
      results.links.push({href,action});
    }
    checks.push("all " + results.links.length + " local evidence links verified");
  }
}
async function narrow() {
  await page.setViewportSize({width:375, height:812});
  await visit("fit");
  await shot("09-mobile-home",true);
  await click(".enlarge");
  assert(await page.locator(".canvas.enlarged").evaluate(el => el.scrollWidth > el.clientWidth));
  await page.locator(".canvas.enlarged").focus();
  await page.keyboard.press("Escape");
  assert.equal(await page.locator(".canvas.enlarged").count(),0);
  await visit("holes");
  await click("#align-100");
  assert.equal(await text("#pad-rest"), "0.226822 mm");
  await shot("09-mobile-holes",true);
  await visit("catalogue");
  await page.fill("#catalogue-search","C2919646");
  await click("#part-C2919646");
  await click("#mark-tabs");
  if(fixture.full) {
    await click("#open-shortlist");
    await phase("shortlist");
    assert.equal(await page.inputValue("#short-base"),"C2919646");
    await page.selectOption("#short-candidate","C2688790");
    await click("#short-needed > summary");
    assert(await page.locator(".short-report .scroll").evaluate(e=>e.scrollWidth===e.clientWidth));
    await shot("09-mobile-shortlist",true);
    await visit("register");
    await click("#reg-pick-0");
    await click("#reg-distance");
    await click("#reg-zoom");
    await shot("09-mobile-register");
    await click("#reg-pick-6");
    await shot("09-mobile-spans",true);
    await click("#reg-back");
  }
  await visit("choose");
  if(root) {
    await visit("reading");
    await click("#read-field-preview_only");
    await shot("09-mobile-reading",true);
    await visit("choose");
    if (results.protection) {
      await visit("locks");
      await shot("09-mobile-locks",true);
      await visit("choose");
    }
    if (results.travel) {
      await click("#card-shift");
      await click("#open-travel");
      await phase("travel");
      await click("#travel-inside");
      await shot("09-mobile-travel",true);
      await visit("choose");
    }
    await click("#card-tall");
    await click("#issue-0");
    await shot("09-mobile-fault",true);
    await click("#card-negative");
  }
  await visit("readback");
  await shot("09-mobile-disk",true);
  await visit("fixed");
  await click("#mark-S1");
  await shot("09-mobile-mount",true);
  await click("#mount-side");
  await shot("09-mobile-height");
  await click("#mount-heights");
  await shot("09-mobile-cover",true);
  await click("#mount-top");
  checks.push("narrow keyboard enlargement, alignment, filtering and diagram focus");
  if (!options.includes("--matrix")) return;
  const widths = [[320,568],[360,740],[390,844],[568,320],[640,800],[768,1024],
    [820,1180],[931,680],[1024,768],[1280,720],[1366,768],[1440,900],[1920,1080]];
  const scenes = ["fit","holes","catalogue","panel","intake","choose","readback","fixed","proof"];
  if (root && results.travel) scenes.splice(scenes.indexOf("choose")+1,0,"travel");
  if(fixture.full) scenes.splice(3,0,"register");
  if(results.shortlist) scenes.splice(scenes.indexOf("catalogue")+1,0,"shortlist");
  if(results.optics) scenes.splice(scenes.indexOf("panel")+1,0,"optics");
  if (results.comparison) scenes.push("compare");
  if (results.protection) scenes.push("locks");
  scenes.push("reading");
  results.viewports = [];
  for(const [width,height] of widths) {
    await page.setViewportSize({width,height});
    for(const k of scenes) {
      if (k === "locks" || k === "reading") {
        await visit("choose");
        await visit(k);
      } else if (k === "travel") {
        await click("#open-travel");
        await phase(k);
        await click("#travel-proof");
      } else await visit(k);
      const stats = await page.evaluate(() => {
        const items = [...document.querySelectorAll("main button, main select, .steps a, .subnav a")];
        const cutOff = items.filter(el => el.clientWidth && !el.closest(".scroll") &&
          (el.getBoundingClientRect().left < -1 || el.getBoundingClientRect().right > innerWidth + 1));
        const invalid = [...document.querySelectorAll(".canvas svg")].filter(el =>
          /(?:NaN|undefined|Infinity)/.test(el.outerHTML));
        if ([...document.querySelectorAll(".short-report .scroll")].some(e=>e.scrollWidth!==e.clientWidth)) {
          throw new Error("shortlist table does not fit at "+innerWidth);
        }
        return {width:innerWidth,scroll:document.documentElement.scrollWidth,
          clipped:cutOff.map(el => el.innerText),invalid:invalid.length,
          page:document.body.dataset.phase};
      });
      results.viewports.push({...stats,height});
      if(stats.scroll !== width || stats.clipped.length || stats.invalid) {
        await page.screenshot({path:path.join(dest,"overflow-"+width+"-"+k+".png"),fullPage:true});
      }
    }
  }
  const failures = results.viewports.filter(v => v.width !== v.scroll || v.clipped.length || v.invalid);
  assert.deepEqual(failures,[]);
  assert.equal(results.viewports.length,widths.length * scenes.length);
  checks.push("13 viewports × " + scenes.length + " scenes without clipped controls or invalid drawing data");
}

async function run() {
  if(options.includes("--resume")) return restart();
  await figures();
  await catalogue();
  await compare();
  await readOriginal();
  await trialTravel();
  if(root) await staticReadback();
  else await rankAndSave();
  await protectMasks();
  await benchmark();
  await proof();
  await optics();
  await narrow();
}
(async () => {
  try {
    await begin();
    await run();
    assert.deepEqual(denied,[]);
    assert.deepEqual(errors,[]);
    results.passed = true;
  } catch(e) {
    results.passed = false;
    results.failure = e.message.slice(0,1500);
    console.error(e.stack?.slice(0,1700), errors);
    if(page?.isClosed() === false) {
      await page.screenshot({path:path.join(dest,"failure.png"),fullPage:true}).catch(() => {});
    }
    process.exitCode = 1;
  } finally {
    if(browser) await browser.close();
    json();
  }
})();
