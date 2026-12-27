/* All decisions originate in the verified survey. This page can only
 * inspect a record, draw an alignment or carry its source into a worksheet. */
window.BoardFitShortlist = (ctx,tabs,showItem,enterPair,requestFill) => {
  "use strict";
  const {data,report,el,div,bold,small,chip,note,p,row,link,label,head,table,box,details,hash,bullets,
    btn,toggle,group,select,redraw,jump,safeLink,staticView,download} = ctx;
  const {items,aligned,shortlist:pool}=data.survey;
  const index=new Map(items.map(r=>[r.code,r]));
  const links=new Map(aligned.map(r=>[r.from+"/"+r.to,r]));
  const bases=Object.keys(pool.bases);
  const keys=Object.keys(pool.steps);
  const caption=code=>code+" · "+index.get(code).model;
  const first="C2688790";
  let base=bases.includes(first) ? first : bases[0], candidate="C2919646", picked="review";

  function selectPair(a,b=null) {
    base=a;
    candidate=b;
    picked="review";
  }
  function enter(a,b) {
    if (pool.bases[a]) {
      selectPair(a,b);
      if (a!==b && index.has(b)) picked=pool.bases[a].first[b]?.[0] || "blocked";
    }
    jump("shortlist");
  }
  const terms = item=>{
    const rows=item.unassigned_additional_pads;
    if (!rows) return "待核";
    if (!rows.length) return "无附加盘记录";
    const counts=new Map();
    for (const r of rows) counts.set(r.number,(counts.get(r.number)||0)+1);
    return Array.from(counts)
      .sort(([a],[b])=>String(a).localeCompare(String(b),"en",{numeric:true}))
      .map(([pin,n])=>pin+(n>1 ? " × "+n : "")).join("、");
  };
  function evidence(a,b) {
    const info=[
      ["型号",q=>q.model],["安装方式",q=>q.mount||"待核"],["封装 UUID 前缀",q=>hash(q.uuid.slice(0,12))],
      ["几何回执",q=>q.pad_count+" 个实体 · "+q.geometry_sha256.slice(0,10)],
      ["附加脚号",terms],["器件记录",q=>q.library.includes("device") ? "有器件回执" : "缺器件回执"],
      ["封装源流",q=>q.source_sha256 ? "有源流 · "+q.source_sha256.slice(0,10) : "仅几何回执"],
      ["符号记录",q=>q.library.includes("symbol") ? "有符号回执" : q.symbol_uuid ? "仅有引用 ID" : "待补"],
      ["型号图纸",q=>q.drawing ? [q.drawing.model,q.drawing.revision,"第 "+q.drawing.page+" 页"].filter(Boolean).join(" · ") : "缺独立图纸"],
      ["定位孔 / 板边",q=>q.features_verified ? Object.keys(q.circles_mil||{}).length+" 个圆 / "+
        (q.edges_mil||[]).length+" 条折线" : "未核定要求"],
      ["原板接网",()=>"待核"],["有效插深",()=>"待测"],
    ];
    const requests=[...new Set([...a.missing,...b.missing])];
    return box(div("line",el("h2","","下一步查什么"),
      chip("双方缺证并集 · "+requests.length+" 项","review")),
      table(["核对依据","假定基准 · "+a.code,"比较件 · "+b.code],
        info.map(([key,value])=>[key,value(a),value(b)]),"双方封装与资料依据"),
      p("有回执只表示本机保留了该项材料。必须再核版本、引脚映射、原板实际网络、板壳尺寸和插接条件。","hint"),
      details("short-needed","展开完整补证清单",bullets(requests)));
  }
  function shortlist() {
    const original=index.get(base);
    const selection=pool.bases[base];
    const codes=picked==="blocked"?pool.vetoed:Object.keys(selection.first).filter(k=>selection.first[k][0]===picked);
    candidate=codes.includes(candidate)?candidate:codes[0];
    const a=original,b=index.get(candidate);
    const remaining=selection.counts.review;
    const choices=div("short-choices",
      div("field",label("short-base","假定原件 · "+bases.length+" 款供核查"),
        select("short-base",bases.map(k=>[k,caption(k)]),base,v=>{selectPair(v);redraw();})),
      div("field",label("short-candidate",pool.steps[picked]+" · "+codes.length+" 款"),
        b ? select("short-candidate",codes.map(k=>[k,caption(k)]),candidate,v=>{candidate=v;redraw();}) :
          p("该组为空，可点选其他步骤。","hint")));
    let remain=items.length-1;
    const stages=keys.map((key,i)=>{
      const n=selection.counts[key],last=key==="review";
      if (!last) remain-=n;
      const button=toggle("short-"+key,[small((i+1)+"  /  "+pool.steps[key]),bold((last || !n?"":"−")+n),
        el("span","",last?"仍无真实放行":"余 "+remain+" 款")],picked===key,
        ()=>{picked=key;candidate=null;redraw();},"short-step"+(last?" end-step":""));
      button.setAttribute("data-value",String(n));
      button.setAttribute("data-left",String(remain));
      return button;
    });
    const short=div({class:"short-stages",role:"group","aria-label":"依首次不符逐步排除"},stages);
    function detail() {
      if (!b) return note(remaining ? "这一步没有排除料号。继续检查剩余对象。" :
        "本次基准没有通过原样复用初筛的其他料号。可查看首个冲突或更换假定原件。","amber");
      const reg=links.get([base,candidate].sort().join("/"));
      const reason=b.conflicts[0]||pool.reasons[selection.first[candidate][1]];
      const sheet=window.BoardFitRegistration.worksheet(data,base,candidate);
      const seed=sheet && picked==="review" && (staticView ?
        download("B5-"+base+"-"+candidate+".json",sheet,"下载量测底稿","short-sheet"):
        btn("short-sheet","带入只读量测表",()=>{requestFill(sheet);jump("intake");}));
      const message=reg && (reg.same_mount===false ? "安装字段不一致" :
        reg.same_mount===null ? "安装方向待核" : "安装字段相同");
      const rectangle=reg?.raw_equal_except_id;
      const jumpers=row(
        reg && btn("short-register","逐脚叠图",()=>enterPair(base,candidate),"primary"),
        btn("short-part","查比较件回执",()=>showItem(candidate)),
        seed,btn("short-source","查假定原件",()=>showItem(base),"quiet"));
      return div("short-report",
        div({class:"paper",id:"short-verdict"},
          div("line",chip(picked==="review" ? "证据不足" : "不满足原样复用",picked==="review"?"review":"blocked"),
            small((codes.indexOf(candidate)+1)+" / "+codes.length+" 款")),
          el("h2","",base+" → "+candidate),p(reason,"explain"),
          row(chip(a.uuid===b.uuid?"共用封装 UUID":"不同封装 UUID"),
              reg && chip(rectangle?"PAD 记录同形":"PAD 记录不同"),message && chip(message)),
          picked==="review" ? note("请先确认旧板实际装的器件与版本。未根据共用 UUID 或几何叠合推定接网及插深。","amber"):
            b.conflicts.length>1 && bullets(b.conflicts.slice(1)),
          jumpers,
          codes.length>1 && row(btn("short-prev","上一款",()=>{
            candidate=codes[(codes.indexOf(candidate)+codes.length-1)%codes.length];redraw();},"compact"),
          btn("short-next","下一款",()=>{candidate=codes[(codes.indexOf(candidate)+1)%codes.length];redraw();},"compact"))),
        evidence(a,b));
    }
    const jumpers=pool.pairs.map(([l,r])=>btn("short-pair-"+l+"-"+r,l+" / "+r,()=>{
      selectPair(l,r);redraw();window.scrollTo(0,0);
    },"compact"));
    const csv=report?.links?.find(v=>v.path.endsWith("/shortlist.csv"));
    return [tabs(),head("选定原件，哪些料号值得补证？",
      "从另 "+(items.length-1)+" 个料号中逐项排除。每款只在首次不符时计数，点击任一步查看依据。",
      chip("真实件只读 · 0 可写","blocked")),
      short,choices,detail(),
      box(el("h2","","全部基准 · "+pool.pairs.length+" 组不重复的待证配对"),
        p(pool.method+" 共 "+pool.observations.toLocaleString("zh-CN")+" 次有方向的比较。反向核对单独计入次数。"),
        row(jumpers),p(pool.limit,"hint"),
        row(csv && safeLink(csv.path,"完整逐项表 · CSV"),link("catalogue","回到料号核查","quiet"),
          link("choose","看合成试改 →","button primary")))];
  }
  return {view:shortlist,enter};
};
