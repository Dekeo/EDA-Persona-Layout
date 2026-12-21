(() => {
  "use strict";
  const data=@@payload@@;
  const byId=id=>document.getElementById(id);
  const dialog=byId("source-box");
  const notice=byId("notice");
  let timer;
  function notify(message) {
    clearTimeout(timer);
    notice.textContent=message;
    timer=setTimeout(()=>{notice.textContent="";},3200);
  }
  async function copy(id) {
    const field=byId(id), value=field.textContent;
    try {
      await navigator.clipboard.writeText(value);
      notify(id==="project"?"已复制工程索引路径":id.startsWith("file-")?"已复制输入文件路径":"已复制 PowerShell 命令");
    } catch {
      const selection=window.getSelection(), range=document.createRange();
      range.selectNodeContents(field);
      selection.removeAllRanges();
      selection.addRange(range);
      let ok=false;
      try { ok=document.execCommand("copy"); } catch { /* selection remains available */ }
      notify(ok?"已复制":"文字已选中，请按 Ctrl+C 复制");
    }
  }
  for(const btn of document.querySelectorAll("[data-copy]")) btn.addEventListener("click",()=>copy(btn.dataset.copy));
  function showSource(entry,side,key) {
    const profile=entry.info[side], row=profile.rows.find(r=>r.key===key);
    if(!row) return;
    const image=entry.images[side], spot=byId("spot");
    byId("source-title").textContent=profile.record.model+"　/　"+row.code+"　"+row.label;
    byId("source-meta").textContent=row.source+" · 第 "+row.page+" 页　原读数 "+(row.raw??"缺失")+" "+(row.unit??"")+
      (row.corrected!=null?"　校正 "+row.corrected:"")+"　"+(row.mm==null?"资料待确认":("折合 "+row.mm+" mm　"+(row.tolerance_mm==null?"公差未核对":"公差 ±"+row.tolerance_mm+" mm")));
    byId("sheet-image").src=image;
    byId("sheet-link").href=image;
    byId("record-link").href=entry.records[side];
    spot.hidden=!row.region;
    if(row.region) {
      const [x,y,w,h]=row.region.map(n=>String(n*100)+"%");
      Object.assign(spot.style,{left:x,top:y,width:w,height:h});
    }
    dialog.showModal();
    dialog.scrollTop=0;
  }
  byId("close").addEventListener("click",()=>dialog.close());
  dialog.addEventListener("click",e=>{
    const r=dialog.getBoundingClientRect();
    if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom) dialog.close();
  });
  const sourceLinks=byId("drawings");
  function draw(key) {
    const entry=data[key];
    if(!entry) return;
    for(const button of byId("switch").querySelectorAll("button")) button.setAttribute("aria-pressed",String(button.dataset.case===key));
    byId("conclusion").textContent=entry.summary;
    byId("conclusion").classList.toggle("fail",!entry.measured);
    const onSource=(side,field)=>showSource(entry,side,field);
    const plates=window.BoardFitPortViews(byId("plates"),entry.info,{onSource,measured:entry.measured,initial:key==="tall"?"compensated":null});
    if(key==="tall"&&plates.select) plates.select("compensated","top");
    sourceLinks.replaceChildren();
    for(const [caption,side,field] of [["原件 D","old","offset"],["替换件 D","new","offset"],["替换件 Z","new","center_z"]]) {
      const button=document.createElement("button");
      button.textContent=caption;
      button.onclick=()=>onSource(side,field);
      sourceLinks.append(button);
    }
    for(const [text,url] of entry.links) {
      const a=document.createElement("a");
      a.href=url;
      a.textContent=text;
      sourceLinks.append(a);
    }
  }
  for(const btn of document.querySelectorAll("[data-case]")) btn.addEventListener("click",()=>draw(btn.dataset.case));
  draw("shift");
})();
