/* Ephemeral, per-tab measurement comparison. The only endpoint used here is
 * b5-inspect. A sheet, its source bytes and the separate limit are never
 * transferred to a synthetic trial or a write plan. */
window.BoardFitIntake = (ctx, editor, diagnostics) => {
  "use strict";
  const {data, state, $, el, div, p, bold, small, box, row, btn, label, note, details,
    select, download, message, api, redraw} = ctx;
  const chart = window.BoardFitLimits(ctx);
  const limit = 512 * 1024;
  const encode = value => JSON.stringify(value,null,2);
  const teachingGap = structuredClone(data.teaching);
  teachingGap.candidate.pattern.insertion_mm = null;
  const gapRaw = encode(teachingGap);
  let raw = "", draft = null, imported = null, pending = null, touched = false;
  let cap = "", original = null, last = null, previous = null, exercise = false;
  let epoch = 0, timer, alert = "", problem = false;
  const input = () => ({raw,cap});
  const same = (a,b) => !!a && !!b && a.raw===b.raw && a.cap===b.cap;
  const undo = () => same(input(),last) ? previous : last;
  function tell(text, error=false) {
    alert=text;
    problem=error;
    const line=$("measure-status");
    if (line) {
      line.textContent=text;
      line.className=error ? "measure-error" : "hint";
      line.hidden=!text;
    }
  }
  function sync() {
    const toggle = (id,allow) => {if ($(id)) $(id).disabled=!allow;};
    toggle("inspect",raw.trim() && !pending);
    toggle("inspect-again",raw.trim() && !pending);
    toggle("step-back",undo() && !pending);
    toggle("restore-original",original && !pending);
    toggle("restore-cap",undo() && !pending);
    if ($("dirty")) $("dirty").hidden=!touched || !!imported;
  }
  function invalidate() {
    clearTimeout(timer);
    epoch++;
    imported=null;
    $("intake-result")?.replaceChildren();
    tell("");
    message("");
    $("max-shift-mm")?.removeAttribute("aria-invalid");
    sync();
    return epoch;
  }
  window.addEventListener("hashchange", () => {
    if (state.phase!=="intake") {
      clearTimeout(timer);
      epoch++;
      if (!problem) tell("");
    }
  });
  function replace(item,practice=false) {
    invalidate();
    draft=typeof item === "string" || !item ? null : structuredClone(item);
    raw=draft ? encode(draft) : item || "";
    cap=practice ? "0.320" : "";
    exercise=practice;
    original=raw ? input() : null;
    previous=last=pending=null;
    touched=false;
    editor.reset();
    if (state.phase==="intake") {
      redraw();
      if (practice) review();
    }
  }
  function requestFill(item,practice=false) {
    if (touched) {
      invalidate();
      pending={item,practice};
      if (state.phase==="intake") redraw();
    } else replace(item,practice);
  }
  function change(value,form=false) {
    raw=value;
    touched=raw!==original?.raw;
    invalidate();
    if (!form) {
      draft=null;
      $("save-draft")?.remove();
      $("form-fields")?.replaceChildren();
    }
  }
  function fromForm() {
    change(encode(draft),true);
    $("sheet").value=raw;
  }
  function locate(field,actionLabel="定位字段") {
    if (field.endsWith(".pattern.pads")) {
      const fields=imported?.travel.missing.filter(x=>x.field.startsWith(field+".")) || [];
      const missing=fields.find(x=>x.field.endsWith(".role")) || fields[0];
      if (missing) field=missing.field;
    }
    const [s,k,part,prop,extra] = field.split(".");
    const section = ["original","candidate","conditions"].includes(s) ? s : "board";
    const aliases={"opening.center_along_edge_mm":"opening-center","opening.z_bottom_mm":"opening-z",
      "conditions.tolerances_mm":"tolerance"};
    let id=aliases[field] || s+"-"+k;
    if (k==="fields") {
      if (prop==="confirmed") id=s+"-ok-"+part;
      else if (prop==="unit") id=s+"-unit";
      else if (prop==="method") id=s+"-doc";
      else id=s+"-"+part+"-"+(prop || "raw");
    }
    else if (k==="tolerances_mm") id="tolerance-"+part;
    else if (k==="plug") id="plug-"+part;
    else if (k==="source") id=s+"-doc";
    else if (k==="drawing_model") id=s+"-drawing";
    else if (k==="pattern") {
      if (part==="pads" && prop) id=s+"-pad-"+prop+"-"+extra;
      else if (part==="pads") id=s+"-pad-0-role";
      else if (part==="name") id=s+"-pattern";
      else if (part==="confirmed") id=s+"-pattern-ok";
      else if (part) id=s+"-"+part;
      else id=s+"-evidence";
    }
    if (!["candidate","original","board","housing","opening","conditions"].includes(s) || k==="limits") return null;
    return btn(null,actionLabel,()=>{
      $("edit-"+section)?.click();
      let target=$(id);
      if (part==="pads" && !target) {
        // On a manual sheet the form mounts only the selected pad.
        // Repeated pin numbers must be resolved by physical index.
        const detail=$(s+"-read-lands");
        if (detail) detail.open=true;
        const picker=$(s+"-physical");
        if (picker && prop && picker.value!==prop) {
          picker.value=prop;
          picker.dispatchEvent(new Event("change"));
        }
        target=$(s+"-land-"+prop+"-"+extra) || $(s+"-numbers") || $(s+"-physical");
      }
      if (target?.readOnly && prop==="raw") target=$(s+"-"+part+"-corrected");
      if (!target || target.disabled) {
        // Derived conflicts and immutable receipt fields have no editable cell.
        // The source text is available for independent verification.
        const editor=$("sheet-text");
        if (!editor) return;
        editor.open=true;
        target=$("sheet");
      }
      if (!target) return;
      target.focus({preventScroll:true});
      target.scrollIntoView({block:"center",inline:"nearest"});
    },"find-field");
  }
  function probeFor(report) {
    const ticket=epoch, source=input();
    return async position=>{
      const reply=await api("inspect",{raw:source.raw,max_shift_mm:source.cap || null,probe_mm:position});
      if (ticket!==epoch || imported!==report || state.phase!=="intake" || !same(source,input())) return;
      const travel=reply.travel, point=travel?.probe;
      if (reply.input_sha256!==report.input_sha256 || reply.writable!==false ||
          travel?.writable!==false || point?.writable!==false || !travel.geometry ||
          travel.limit_mm!==report.travel.limit_mm || travel.axis!==report.travel.axis ||
          point.shift_mm!==Number(position)) {
        throw new Error("选点与本次量测不一致，请重新核对量测表。");
      }
      return point;
    };
  }
  function show() {
    if (!imported) return [];
    const depth = data.teaching.candidate.pattern.insertion_mm;
    const practice=exercise && raw===gapRaw && note(div("teaching-prompt",
      div("",bold("补证练习 · 只改候选的有效插深"),p("合成尺寸表给出 " + depth.toFixed(3) +
        " mm，公差和止挡依据已在原表。可定位后手填，或从同一教学表带回此值。")),
      btn("apply-depth","补入 " + depth.toFixed(3) + " mm 并复算",()=>{
        if (exercise && raw===gapRaw) restore({raw:encode(data.teaching),cap});
      },"primary")));
    return [practice, chart.view(imported,locate,probeFor(imported)), diagnostics(imported)].filter(Boolean);
  }
  async function review(jump=true) {
    if (pending || !raw.trim()) return;
    const ticket = invalidate(), submitted=input();
    // A recheck at an unchanged input keeps the last meaningful comparison.
    const before=undo();
    const valid=()=>ticket===epoch && state.phase==="intake" && same(submitted,input());
    if (new Blob([raw]).size>limit) {
      tell("量测表超过 512 KiB，请缩小后再核对。",true);
      return;
    }
    const request={raw,max_shift_mm:cap || null};
    if (before) Object.assign(request,{before_raw:before.raw,before_max_shift_mm:before.cap || null});
    tell("正在本机核对量测与限移…");
    try {
      const value=await api("inspect",request);
      if (!valid()) return;
      if (value.writable!==false || value.travel?.writable!==false || !value.sheet) {
        throw new Error("未取得完整的只读诊断，请重试。");
      }
      if (!same(submitted,last)) {
        previous=last;
        last=submitted;
      }
      original ??= submitted;
      imported=value;
      tell("");
      if (!draft || jump) {
        draft=structuredClone(value.sheet);
        redraw();
      } else {
        $("intake-result").replaceChildren(...show());
        sync();
      }
      if (jump) {
        $("travel-title")?.focus({preventScroll:true});
        $("limit-controls")?.scrollIntoView({block:"start"});
      }
    } catch (err) {
      if (!valid()) return;
      imported=null;
      $("intake-result")?.replaceChildren();
      const msg=err.message || "本次核对没有完成";
      if (msg.includes("上限")) $("max-shift-mm")?.setAttribute("aria-invalid","true");
      tell(msg,true);
      message(msg,true);
      sync();
    }
  }
  function restore(snapshot) {
    if (!snapshot || pending) return;
    const editorOpen=$("sheet-text").open;
    invalidate();
    raw=snapshot.raw;
    cap=snapshot.cap;
    touched=raw!==original?.raw;
    draft=null;
    redraw();
    $("sheet-text").open=editorOpen;
    review();
  }
  function setLimit(value,manual=false) {
    cap=value;
    if ($("max-shift-mm")) $("max-shift-mm").value=value;
    invalidate();
    if (pending || !raw.trim()) return;
    if (manual) {
      tell("上限已改变，准备复算…");
      timer=setTimeout(()=>review(false),300);
    } else review(false);
  }
  async function readFile(event) {
    const field=event.target, chosen=field.files[0];
    if (!chosen) return;
    field.value="";
    const ticket=invalidate();
    tell("仅在本机读取量测表…");
    try {
      if (chosen.size>limit) throw new Error("量测表超过 512 KiB，未读取。");
      if (!chosen.size) throw new Error("量测表是空文件。");
      if (!chosen.name.toLowerCase().endsWith(".json")) throw new Error("只支持 UTF-8 JSON 量测表。");
      const value=new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(await chosen.arrayBuffer());
      if (ticket!==epoch) return;
      if (!value.trim()) throw new Error("量测表没有内容。");
      requestFill(value);
    } catch (err) {
      if (ticket!==epoch) return;
      const messageText=(err instanceof TypeError ? "量测表需要 UTF-8 编码。" : err.message)+" 未载入新表，原输入需重新核对。";
      tell(messageText,true);
      message(messageText,true);
    }
  }

  function controls() {
    const presets=[["0","原位 0"],["0.299","0.299"],["0.300","0.300"],["0.320","0.320"],["","清除上限"]];
    const input=el("input",{type:"text",inputmode:"decimal",id:"max-shift-mm",
      autocomplete:"off",spellcheck:"false",value:cap,placeholder:"未设置",
      "aria-describedby":"limit-tip measure-status", oninput:e=>setLimit(e.target.value,true),
      onkeydown:e=>{if (e.key==="Enter" && !e.isComposing) {e.preventDefault();review(false);}}});
    return div({class:"limit-controls",id:"limit-controls"},
      div("limit-entry",
        div("cap-entry",label("max-shift-mm","沿板边最多移动"),input,bold("mm")),
        div({class:"cap-presets",role:"group","aria-label":"常用毫米上限"},
          presets.map(([v,text])=>btn("cap-"+(v.replace(".","")||"clear"),text,()=>setLimit(v))),
          btn("restore-cap","恢复上限",()=>setLimit(undo()?.cap ?? ""),"",!undo() || !!pending)),
        btn("inspect","只读核对",()=>review(),"primary",!raw.trim() || !!pending)),
      div({id:"limit-tip",class:"hint"},"空白表示未设上限，0 表示只能原位。限制与量测表分开保存，改动上限会自动复算。"),
      div("limit-revert",
        btn("step-back","回到前值",()=>restore(undo()),"",!undo() || !!pending),
        btn("restore-original","重新载入原表",()=>restore(original),"",!original || !!pending),
        raw && btn("to-editor","编辑量测字段",()=>{
          const target=$("form-fields").querySelector("button[aria-pressed=true]") || $("sheet");
          if (target===$("sheet")) $("sheet-text").open=true;
          target.focus({preventScroll:true});
          target.scrollIntoView({block:"center"});
        })),
      div({id:"measure-status",role:"status","aria-live":"polite",
        class:problem ? "measure-error" : "hint",hidden:!alert},alert));
  }
  function view() {
    const sheets=Object.entries(data.sheets);
    const pairs=[["","从已核对的 PAD 读取"],...sheets.map(([key])=>[key,key.replace("-"," → ")])];
    const selected=draft?.receipts ? draft.receipts.original.code+"-"+draft.receipts.candidate.code : "";
    if (selected && !Object.hasOwn(data.sheets,selected)) pairs.push([selected,selected.replace("-"," → ")+" · 当前输入"]);
    const conflict=pending && note(div("source-list",bold("当前量测表有手工修改。是否替换？"),
      p("替换会丢弃标签页内的修改。本机文件不受影响。"),
      row(btn("keep-sheet","保留当前输入",()=>{pending=null;redraw();}),
        btn("replace-sheet","替换本页输入",()=>replace(pending.item,pending.practice),"danger"))),"amber");
    const rawPanel=details("sheet-text","核对或修改 JSON 原文",
      label("sheet","原文改动后需重新核对字段，已存在的原文件不会被覆盖。"),
      el("textarea",{id:"sheet",rows:10,spellcheck:"false",autocomplete:"off",
        oninput:e=>change(e.target.value)},raw));
    if (!draft && raw) rawPanel.open=true;
    const variants=data.teaching_variants || {};
    const titles={direct:"原位",negative:"正向补偿",tall:"高度冲突",shoulder:"止挡冲突",
      unknown:"网络待核",mismatch:"焊盘错位",drawing:"图签冲突",stack:"支柱区间不相交"};
    const examples=Object.entries(variants).map(([key,val])=>[key,val.candidate.model+" · "+titles[key]]);
    return [
      box(div("line",el("h2","","选择量测表"),small("仅在本机读取 UTF-8 JSON，最多 512 KiB")),
        row(btn("fill-example","填入合成示例",()=>requestFill(data.teaching),"primary"),
          btn("practice-gap","练习补一项",()=>requestFill(teachingGap,true)),
          examples.length>0 && label("more-teaching","对照"), examples.length>0 && select("more-teaching",[["","更多合成对照"],...examples],"",key=>{
            if (Object.hasOwn(variants,key)) requestFill(variants[key]);
          }),
          btn("fill-blank","填入空表",()=>requestFill(data.template)),btn("clear-sheet","清空",()=>requestFill(""))),
        row(label("input-sheet","本机文件"),
          el("input",{type:"file",id:"input-sheet",accept:".json,application/json",onchange:readFile}),
          sheets.length>0 && label("pair-sheet","库回执"),
          sheets.length>0 && select("pair-sheet",pairs,selected,key=>{
            if (Object.hasOwn(data.sheets,key)) requestFill(data.sheets[key]);
            else $("pair-sheet").value=selected;
          })),
        conflict,
        draft?.receipts && note("已载入 "+selected.replace("-"," → ")+" 的局部几何读数。实际网络、独立孔槽和安装基准仍待核。"),
        draft?.origin==="synthetic" && note("合成示例只供练习，不能当作真实器件或旧壳的实测记录。","amber"),
        controls()),
      div({id:"intake-result"},...show()),
      box(div("line",el("h2","","补录与更正"),small("修改字段后请重新核对")),
        div({id:"form-fields"},draft && editor.form(draft,fromForm)),
        rawPanel,div({id:"dirty",class:"hint",hidden:!touched || !!imported},
          "尚未核对本次修改。关闭或刷新页面会丢失未另存的输入。"),
        row(btn("inspect-again","按当前输入复算",()=>review(),"primary",!raw.trim() || !!pending),
          draft && download("B5-unchecked.json",draft,"另存表单草稿","save-draft"),
          small("不会创建工程或候选计划。核对后可导出量测表和诊断。"))),
    ];
  }
  return {requestFill,view};
};
