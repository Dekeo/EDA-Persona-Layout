// Same projections on the interactive workbench and the disconnected evidence page.
// The supplied geometry uses millimetres. Both projections keep a common scale across parts.
(() => {
  "use strict";
  const element=(type,text,cls)=>{
    const e=document.createElement(type);
    if(text!==undefined) e.textContent=text;
    if(cls) e.className=cls;
    return e;
  };
  const num=(x,n=3)=>x==null?"—":String(+Number(x).toFixed(n));
  const signed=x=>(x>0?"+":"")+num(x);
  const views={original:"原件",direct:"直接替换",compensated:"补偿后"};
  const axes={left:"左沿",right:"右沿",top:"上沿",bottom:"下沿",center:"中心",body:"本体",datum:"伸出量",recess:"内缩",protrusion:"外凸",
    plug_left:"插头左",plug_right:"插头右",plug_bottom:"插头下",plug_top:"插头上"};
  const nums=(values,n=2)=>values.map(x=>num(x,n)).join(" × ");
  const colors={ink:"#142d43",gray:"#526e80",axis:"#7890a1",teal:"#006c69",alert:"#ad3f29",amber:"#b16b0a",paper:"#fafcfd"};
  const frontScale=entries=>Math.min(25,...entries.map(({state:s})=>{
    const [w,h]=s.slot_size_mm;
    return Math.min(214/Math.max(w,Math.max(s.width_mm,s.plug_envelope_mm?.width_mm||0)+2*Math.abs(s.along_error_mm)),
      88/Math.max(h,Math.max(s.height_mm,s.plug_envelope_mm?.height_mm||0)+2*Math.abs(s.z_error_mm)));
  }));
  const sideScale=entries=>Math.min(15,...entries.map(({state:s,profile:p})=>{
    const maxZ=Math.max(s.board_top_mm+p.mm.body_z,s.slot_center_mm[1]+s.slot_size_mm[1]/2);
    return Math.min(85/maxZ,146/(p.mm.body_x+Math.abs(s.projection_mm)));
  }));
  function projection(state,profile,scale,zScale,focus) {
    const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
    svg.setAttribute("viewBox","0 0 332 263");
    svg.setAttribute("role","img");
    svg.setAttribute("aria-label","正视开孔与插口、侧视 PCB 高度。沿边偏移 "+signed(state.along_error_mm)+" mm，高度偏差 "+signed(state.z_error_mm)+" mm");
    const add=(type,attrs={})=>{
      const item=document.createElementNS(svg.namespaceURI,type);
      for(const [k,v] of Object.entries(attrs)) item.setAttribute(k,String(v));
      svg.append(item);
      return item;
    };
    const line=(x1,y1,x2,y2,stroke,width=1,dash="none")=>add("line",{x1,y1,x2,y2,stroke,"stroke-width":width,"stroke-dasharray":dash});
    const box=(x,y,width,height,fill,stroke="none",r=0,sw=1)=>add("rect",{x,y,width,height,rx:r,fill,stroke,"stroke-width":sw});
    const label=(x,y,text,color=colors.gray,size=11,anchor="start",weight=500)=>{
      add("text",{x,y,fill:color,"text-anchor":anchor,"font-size":size,"font-weight":weight}).textContent=text;
    };
    const {ink,gray,teal,axis,alert,amber,paper}=colors;
    const good=state.ok,color=good?teal:alert;
    const shade=good?"#d1f0e9":"#ffe3d8";
    const [sw,sh]=state.slot_size_mm,[u,z]=state.slot_center_mm;
    const w=sw*scale,h=sh*scale,cx=156,cy=78;
    const x=cx-w/2,y=cy-h/2,dx=state.along_error_mm*scale,dy=-state.z_error_mm*scale;
    const mw=state.width_mm*scale,mh=state.height_mm*scale,mx=cx+dx,my=cy+dy;
    const which=focus||state.conflicts[0]?.direction;
    const edgeFocus=which?.replace(/^plug_/,"");
    label(12,16,"正视",ink,11,"start",680);
    label(319,16,"孔 "+nums([sw,sh])+" mm",gray,11,"end");
    box(20,25,272,106,"#e6edf1","none",4);
    for(let i=28;i<285;i+=9) {
      line(i,26,i-6,32,"#bdccd5",.9);
      line(i+6,124,i,130,"#bdccd5",.9);
    }
    box(x,y,w,h,paper,ink,4,1.5);
    const reserve=state.margins.left.required_mm*scale;
    if(reserve>0&&Math.min(w,h)>2*reserve) {
      box(x+reserve,y+reserve,w-2*reserve,h-2*reserve,"none","#8ea9b5",3).setAttribute("stroke-dasharray","3 3");
    }
    box(mx-mw/2,my-mh/2,mw,mh,shade,color,Math.min(mw/2,mh*.32),2);
    if(state.plug_envelope_mm) {
      const pw=state.plug_envelope_mm.width_mm*scale,ph=state.plug_envelope_mm.height_mm*scale;
      box(mx-pw/2,my-ph/2,pw,ph,"none",amber,0,1.5).setAttribute("stroke-dasharray","4 2");
    }
    if(mw>35&&mh>13) box(mx-mw*.33,my-mh*.075,mw*.66,mh*.15,"#fff",color,2,.9);
    line(cx,22,cx,134,axis,1,"4 3");
    line(17,cy,294,cy,axis,1,"4 3");
    add("circle",{cx:mx,cy:my,r:3.5,fill:color,stroke:"white","stroke-width":1});
    if(Math.abs(dx)>.1||Math.abs(dy)>.1) {
      line(cx,cy,mx,my,amber,1.8);
      line(cx-3,cy,cx+3,cy,ink,1.5);
      line(cx,cy-3,cx,cy+3,ink,1.5);
    }
    const edgeLines={
      top:[x,y,x+w,y],bottom:[x,y+h,x+w,y+h],left:[x,y,x,y+h],right:[x+w,y,x+w,y+h],
      center:[cx,31,cx,125],
    };
    if(edgeFocus in edgeLines) line(...edgeLines[edgeFocus],state.margins[which].remaining_mm<0?alert:amber,2.8);
    label(301,82,"+"+(["left","right"].includes(state.edge)?"Y":"X"),gray);
    label(12,148,"沿边 "+num(u)+" → "+num(state.along_mm),ink,12);
    label(319,148,"Δ "+signed(state.along_error_mm)+" mm",color,12,"end",680);
    line(0,157,332,157,"#d6e1e5");
    // Edge-normal section. The board extends to the right, z = 0 at the case bottom.
    const floor=253,edge=64,top=floor-state.board_top_mm*zScale,base=floor-state.board_bottom_mm*zScale;
    const lo=floor-(z-sh/2)*zScale,hi=lo-sh*zScale;
    const face=edge-state.projection_mm*zScale;
    const mid=floor-state.center_mm[2]*zScale;
    const normal=profile.mm.reach,body=profile.mm.body_x,bodyH=profile.mm.body_z*zScale;
    const origin=face+normal*zScale;
    const bodyTop=state.layer==="bottom"?base:top-bodyH;
    label(12,175,"侧视",ink,11,"start",680);
    line(32,floor,220,floor,axis,1);
    box(edge-17,163,10,Math.max(0,hi-163),"#c3d1db");
    box(edge-17,lo,10,Math.max(0,floor-lo),"#c3d1db");
    box(edge,top,155,base-top,"#accfc5","#387d72",0,1);
    box(origin-body*zScale/2,bodyTop,body*zScale,bodyH,"#e4eef2",which==="body"?alert:gray,2,1.2);
    line(edge,166,edge,floor,axis,1,"3 3");
    line(origin,bodyTop-4,origin,bodyTop+bodyH+3,axis,1,"2 2");
    box(face,mid-state.height_mm*zScale/2,Math.min(18,state.height_mm*zScale*.7),state.height_mm*zScale,shade,color,2,1.6);
    line(35,floor-z*zScale,213,floor-z*zScale,axis,1,"3 3");
    line(face-3,mid,209,mid,color,1.2);
    if(edgeFocus==="top"||edgeFocus==="bottom") line(edge-19,edgeFocus==="top"?hi:lo,edge+22,edgeFocus==="top"?hi:lo,color,2.6);
    if(["recess","protrusion","datum"].includes(which)) line(face,mid-state.height_mm*zScale/2,face,mid+state.height_mm*zScale/2,amber,3);
    add("circle",{cx:face+4,cy:mid,r:2.6,fill:color});
    label(321,178,"Z "+num(state.center_mm[2])+" mm",color,12,"end",680);
    label(321,197,"孔心 "+num(z),gray,11,"end");
    label(321,214,"板顶 "+num(state.board_top_mm),gray,11,"end");
    label(321,231,"伸出 "+signed(state.projection_mm),gray,11,"end");
    label(321,251,"壳底 0",gray,11,"end");
    return svg;
  }

  function draw(root,info,{onSource,measured,initial}={}) {
    const items=[];
    for(const [id,title] of Object.entries(views)) {
      const fromDisk=measured?.passed&&id===info.selected;
      const state=fromDisk?measured.measured:info.states[id];
      if(!state) continue;
      const side=id==="original"?"old":"new";
      items.push({id,title,profile:info[side],state,side,fromDisk});
    }
    root.classList.add("pv-root");
    root.replaceChildren();
    if(!items.length) {
      root.append(element("p","资料不足，暂不画叠图。请核对下方来源。","pv-empty"));
      return {};
    }
    const grid=element("div",undefined,"pv-grid");
    const legend=element("div",undefined,"pv-legend");
    for(const [text,cls] of [["原壳开孔","hole"],["插口","mouth"],["超限","fail"],["装配余量线","reserve"]])
      legend.append(element("span",text,"pv-"+cls));
    if(info.conditions?.plug) legend.append(element("span","插头包络","pv-plug"));
    legend.append(element("span","正视沿边为正向 · 侧视按壳底测高 · 单位 mm","pv-note"));
    const readout=element("div",undefined,"pv-readout");
    readout.setAttribute("aria-live","polite");
    const scale=frontScale(items),zScale=sideScale(items);
    root.append(legend,grid,readout);
    function select(id,key) {
      const current=items.find(i=>i.id===id);
      if(!current||!current.state.margins[key]) return;
      for(const item of items) {
        item.graph.replaceChildren(projection(item.state,item.profile,scale,zScale,item===current?key:null));
        item.card.classList.toggle("pv-active",item===current);
        for(const btn of item.card.querySelectorAll("[data-margin]"))
          btn.setAttribute("aria-pressed",String(item===current&&btn.dataset.margin===key));
      }
      const margin=current.state.margins[key],row=current.profile.rows.find(r=>r.key===margin.field);
      const reason=margin.remaining_mm<0?"差 "+num(-margin.remaining_mm):"余 "+num(margin.remaining_mm);
      readout.replaceChildren(element("b",current.title+" · "+margin.label),
        element("span","名义 "+num(margin.nominal_mm)+"　最坏 "+num(margin.worst_mm)+"　要求 ≥ "+num(margin.required_mm)),
        element("strong",reason+" mm",margin.remaining_mm<0?"pv-negative":"pv-ok"));
      if(row) {
        const link=element(onSource?"button":"span",row.source+" · 第 "+row.page+" 页 · "+row.code+" "+num(row.mm)+" mm","pv-source");
        if(onSource) {
          link.type="button";
          link.title="定位原图上的尺寸标注";
          link.addEventListener("click",()=>onSource(current.side,row.key));
        }
        readout.append(link);
      }
    }
    for(const item of items) {
      const {state:s,profile:p,id}=item;
      const card=item.card=element("article",undefined,"pv-panel");
      card.dataset.view=id;
      const head=element("header");
      const status=item.fromDisk?"磁盘回读":s.ok?"几何符合":"存在超限";
      head.append(element("b",item.title),element("span",p.record.model),element("strong",status,s.ok?"pv-ok":"pv-negative"));
      const origin=element("div","封装原点　("+s.origin_mm.map(v=>num(v,4)).join(", ")+")　"+num(s.angle)+"°","pv-origin");
      const graph=item.graph=element("div",undefined,"pv-graphic");
      const metrics=element("div",undefined,"pv-metrics");
      for(const key of ["left","right","bottom","top","center","body","datum","recess","protrusion","plug_left","plug_right","plug_bottom","plug_top"]) {
        const m=s.margins[key];
        if(!m) continue;
        const btn=element("button",undefined,m.remaining_mm<0?"pv-bad":"");
        btn.type="button";
        btn.title=m.label+"，已扣公差和装配要求";
        btn.dataset.margin=key;
        btn.append(element("span",axes[key]),element("b",num(m.remaining_mm)));
        btn.addEventListener("click",()=>select(id,key));
        metrics.append(btn);
      }
      card.append(head,origin,graph,metrics);
      grid.append(card);
    }
    const primary=items.find(i=>i.id===(initial||info.selected))||items[items.length-1];
    select(primary.id,primary.state.conflicts[0]?.direction||"center");
    return {select,readout};
  }
  window.BoardFitPortViews=draw;
})();
