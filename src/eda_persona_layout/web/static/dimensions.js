/* Used directly by the offline report and imported by the workbench. */
"use strict";
(() => {
  const el=(type,text,name)=>{
    const part=document.createElement(type);
    if(text!==undefined) part.textContent=text;
    if(name) part.className=name;
    return part;
  };
  function display(row){
    const v=row.value;
    const mm=n=>Number.isFinite(n)?String(+n.toFixed(6)):"待填写";
    if(!Array.isArray(v)) return typeof v==="string"?v:mm(v);
    if(row.field==="height_zone") return "("+v.slice(0,2).map(mm).join(", ")+") – ("+
      v.slice(2,4).map(mm).join(", ")+") · "+mm(v[4]);
    return v.map(mm).join(row.field==="center_mm"?", ":" × ");
  }

  window.showBoardFitDimensions=(rows,onLocate)=>{
    const dialog=el("dialog",undefined,"bf-dimensions");
    dialog.setAttribute("aria-label","结构尺寸与来源");
    const header=el("div",undefined,"sheet-actions");
    const close=el("button","关闭");
    close.type="button";close.addEventListener("click",()=>dialog.close());
    header.append(el("h2","结构尺寸与来源"),close);
    const intro=el("p","单位 mm。XY 从板框左下角量起，Z 从外壳底面量起。待复核项含代用值与推算值。用户提供的数据仍需与实物核对。");
    const filter=el("div",undefined,"sheet-filters");
    const search=el("input");search.type="search";
    search.placeholder="查位号、尺寸或来源";
    search.setAttribute("aria-label",search.placeholder);
    search.autocomplete="off";
    const review=el("button","只看待复核");
    review.type="button";review.setAttribute("aria-pressed","false");
    const total=el("span");total.setAttribute("aria-live","polite");
    filter.append(search,review,total);
    const pane=el("div",undefined,"sheet-scroll");
    const table=el("table"), head=table.createTHead().insertRow(), body=table.createTBody();
    for(const title of ["对象","项目","数值 / mm","依据","复核"]) head.append(el("th",title));
    const empty=el("p","未找到对应尺寸。","sheet-empty");
    pane.append(table,empty);
    function update(){
      const only=review.getAttribute("aria-pressed")==="true";
      const text=search.value.trim().toLowerCase();
      const matches=rows.filter(r=>[r.target,r.name,r.source,r.field,display(r)].some(v=>v.toLowerCase().includes(text)));
      const pending=matches.filter(r=>r.review);
      review.textContent="只看待复核 · "+pending.length;
      const selected=only?pending:matches;
      body.replaceChildren();
      for(const row of selected){
        const line=body.insertRow();
        line.dataset.field=row.field;
        const target=line.insertCell();
        if(row.ref){
          const jump=el("button",row.ref);
          jump.type="button";jump.title="在板上定位 "+row.ref;
          jump.addEventListener("click",()=>{dialog.close();onLocate(row.ref);});
          target.append(jump);
        }else target.textContent=row.target;
        line.insertCell().textContent=row.name;
        line.insertCell().textContent=display(row);
        line.insertCell().textContent=row.source;
        if(row.review) line.insertCell().append(el("span","待复核","sheet-pending"));
        else line.insertCell().append(el("span","—"));
      }
      total.textContent=selected.length+" / "+matches.length+" 项";
      empty.hidden=selected.length>0;
      pane.scrollTop=0;
    }
    search.oninput=update;
    review.addEventListener("click",()=>{
      review.setAttribute("aria-pressed",String(review.getAttribute("aria-pressed")!=="true"));
      update();
    });
    dialog.append(header,intro,filter,pane);
    dialog.onclose=()=>dialog.remove();
    document.body.append(dialog);
    update();dialog.showModal();search.focus();
  };
})();
