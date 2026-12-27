/* The offline report and the workbench share the same Y-up SVG renderer.
   No model-generated markup, external assets or fetches here. */
"use strict";
(() => {
  const fmt = x => Number(x.toFixed(3)).toString();
  const node = (parent, tag, attrs, label) => {
    const part = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attrs || {})) part.setAttribute(name, value);
    if (label !== undefined) part.textContent = label;
    parent.append(part);
    return part;
  };
  const colors = { old: "#ff9479", fresh: "#75f1d3", kept: "#b0c7ff", gold: "#ffca68", pale: "#d2edef" };
  function legend(mode, focus, meter, board, diff) {
    if(meter) return "候选量距 · "+meter.name+" · 再点选中间隔返回器件";
    if(mode==="panel") return "面板开孔 · 左下原点，Y ↑";
    if(mode==="delta") {
      if(diff?.routing.status!=="compared") return "差异 · 铜线未验证";
      return "差异 · 橙虚线移除 / 青色新增"+(focus?.net?" / 淡蓝保留":"");
    }
    if(!board.copper) return "原板位姿 · 铜线未回读";
    return (mode==="baseline"?"原板":"回读候选")+" · 顶层橙 / 底层蓝"+(focus?.net?" / 金色选中":"");
  }
  // 'added' holds the actual unmatched candidate primitives. The comparison
  // already applied its tolerance. Subtract exactly those occurrences here,
  // including duplicates, without re-matching a nearby preserved primitive.
  function remaining(route, net, added) {
    const key = r => r.center ? [r.drill,r.diameter,...r.center].join(",") :
      [r.layer,r.width,...[r.start.join(","),r.end.join(",")].sort()].join(",");
    function retained(kind) {
      const counts = new Map();
      for(const row of added?.[kind] || []) {
        const id=key(row);
        counts.set(id,1+(counts.get(id)||0));
      }
      return (route?.[kind]||[]).filter(row=>{
        if(row.net!==net) return false;
        const id=key(row);
        if(!counts.get(id)) return true;
        counts.set(id,counts.get(id)-1);
        return false;
      });
    }
    return {tracks:retained("tracks"),vias:retained("vias")};
  }
  function draw(svg, {board, panel = {}, zones = [], selection, mode, before, diff, focus, zoom, invalid = [],layer=0,mounts={}}) {
    svg.replaceChildren();
    const W = board.width, H = board.height;
    const unit = Math.max(0.85, Math.min(W / 70, H / 48));
    const pad = 6 * unit;
    svg.setAttribute("viewBox", [-pad, -pad, W + 2*pad, H + 2*pad].join(" "));
    const rect = (g, x, y, w, h, fill, props = {}) =>
      node(g, "rect", {x, y, width:w, height:h, fill, ...props});
    const circle = (g,cx,cy,r,fill,props={}) => node(g,"circle",{cx,cy,r,fill,...props});
    const line = (g,x1,y1,x2,y2,stroke,width,opts={}) =>
      node(g,"line",{x1,y1,x2,y2,stroke,"stroke-width":width,"stroke-linecap":"round",...opts});
    const label = (g, x, y, str, color = colors.pale, size = 1.25, props = {}) =>
      node(g, "text", {x, y, fill:color, "text-anchor":"middle", "font-size":size*unit, ...props}, str);
    const ring = Object.values(panel).filter(p => p.group);
    const selected = panel[selection];
    const delta = mode === "delta";
    const surface = mode === "panel";
    const title = (el, str) => node(el,"title",{},str);
    const def = node(svg,"defs");
    const id = "grid-" + svg.id;
    const pattern = node(def,"pattern",{id,width:5,height:5,patternUnits:"userSpaceOnUse",y:H%5});
    circle(pattern, 0.2, 0.2, 0.105, "#88bac1", {opacity:0.65});
    line(pattern,0,0,5,0,"#89b7bc",0.05,{opacity:0.32});
    line(pattern,0,0,0,5,"#89b7bc",0.05,{opacity:0.32});
    const rx=board.corner_radius_mm||0;
    rect(svg,0,0,W,H,"#194853",{rx,stroke:"#8fc1bd","stroke-width":0.16});
    rect(svg,0,0,W,H,"url(#"+id+")",{rx});
    for (const [len,axis] of [[W,"x"],[H,"y"]]) {
      const start = axis==="x";
      const interval = unit > 1.4 ? 10 : 5;
      for (let i=0;i<=len;i+=interval) {
        if(start) line(svg,i,H+0.5,i,H+1.1,"#95c4cc",0.1);
        else line(svg,-1.1,H-i,-0.5,H-i,"#95c4cc",0.1);
        if(i%(interval*2)===0) label(svg,start?i:-2.8*unit,start?H+3*unit:H-i+0.35,fmt(i),"#9acad0",1.1);
      }
    }
    line(svg,0,-2.7*unit,W,-2.7*unit,"#77a9b4",0.085);
    for(const x of [0,W]) line(svg,x,-3.3*unit,x,-1*unit,"#77a9b4",0.11);
    rect(svg,W/2-6*unit,-4*unit,12*unit,2.4*unit,"#12313e");
    label(svg,W/2,-2.24*unit,fmt(W)+" mm");
    label(svg,W+2.9*unit,H/2,fmt(H)+" mm",colors.pale,1.25,{transform:"rotate(90 "+(W+2.9*unit)+" "+(H/2)+")"});
    const changed = new Set(diff?.layout.moved.map(row=>row.ref) || []);
    const selectedRefs = new Set(focus?.net ? board.nets[focus.net] || [] : focus?.ref ? [focus.ref] : []);
    const hit=focus?.hit;
    const measure=zoom&&!surface&&mode!=="baseline"&&hit?.heightZone;
    const magnified=zoom&&(hit?.geometry||hit?.pad_drill_mm||measure);
    if(hit?.pad) selectedRefs.add(hit.mount_radius_mm?hit.pad:hit.pad.slice(0,hit.pad.lastIndexOf(".")));
    const points = [];
    function copper(route, color, opacity, onlyNet, state="board",changeNet) {
      const g = node(svg,"g",{opacity,"data-copper-state":state});
      const dash=state==="removed";
      const prefix=({preserved:"保留 · ",removed:"移除 · ",added:"新增 · "})[state]||"";
      for(const t of route?.tracks || []) {
        if(layer && t.layer!==layer) continue;
        if(onlyNet && t.net!==onlyNet) continue;
        const [[x,y],[u,v]]=[t.start,t.end];
        const net=t.net||changeNet;
        const path=line(g,x,H-y,u,H-v,color || (t.layer===1?"#d59f75":"#6ca7f2"),t.width,{
          "stroke-dasharray":dash ? "0.7 0.45":"none","data-net":net,"data-layer":t.layer
        });
        title(path,prefix+net+" · "+(t.layer===1?"顶层":"底层")+" · 宽 "+fmt(t.width)+" mm");
        if(onlyNet || net===focus?.net) points.push([x,H-y],[u,H-v]);
      }
      for(const v of route?.vias || []) {
        if(onlyNet && v.net!==onlyNet) continue;
        const [x,y]=v.center;
        const net=v.net||changeNet;
        const via=circle(g,x,H-y,v.diameter/2,color||"#ecbb7d",{"data-net":net});
        title(via,prefix+net+" · 孔径 "+fmt(v.drill)+" / 外径 "+fmt(v.diameter)+" mm");
        circle(g,x,H-y,v.drill/2,"#13343f",{"pointer-events":"none"});
        if(onlyNet || net===focus?.net) points.push([x,H-y]);
      }
    }
    if(!surface) {
      copper(board.copper,null,focus?0.14:delta?0.22:0.86);
      if(delta && diff?.routing.status==="compared") {
        if(focus?.net) {
          const kept=remaining(board.copper,focus.net,diff.routing.changes[focus.net]?.added);
          copper(kept,colors.kept,0.95,focus.net,"preserved");
        }
        const changes = Object.entries(diff?.routing.changes || {}).filter(([n,c]) =>
          !focus || n===focus.net || c.refs.includes(focus.ref));
        for (const [n,c] of changes) copper(c.removed,colors.old,0.92,null,"removed",n);
        for (const [n,c] of changes) copper(c.added,colors.fresh,0.95,null,"added",n);
      }
      if(!delta && focus?.net) copper(board.copper,colors.gold,0.95,focus.net,"selected");
    }
    const drawPart = (p,old) => {
      if(surface && panel[p.ref]) return;
      const hot=selectedRefs.has(p.ref), moved=changed.has(p.ref);
      if(old && !moved) return;
      const g=node(svg,"g",{transform:"translate("+p.x+" "+(H-p.y)+")",
        opacity:magnified?(hot?0.67:0.24):focus && !hot ? 0.33 : surface?0.56:1});
      if(!old) {
        g.dataset.part=p.ref;
        g.setAttribute("class","selectable");
      }
      const edge=old?colors.old:hot?colors.gold:moved&&delta?colors.fresh:surface?"#66939b":"#97bec5";
      const box=node(g,"g",{transform:"rotate("+(-p.rotation)+")"});
      if(p.role==="mounting_hole") {
        const bore=board.drills?.[p.ref]||p.w;
        circle(box,0,0,bore/2,"#102d38",{stroke:edge,"stroke-width":0.21});
      } else {
        rect(box,-p.w/2,-p.h/2,p.w,p.h,old||magnified?"none":hot?"#2e534c":surface?"#21444e":"#173745",{
          rx:0.16,stroke:edge,"stroke-width":magnified?0.06:moved||hot?0.24:0.105,
          "stroke-dasharray":old?"0.6 0.36":"none"});
        if(!old && !board.pads && ["ic","power","mcu"].includes(p.role)) {
          for (let i=0;i<4;i++) for(const side of [-1,1])
            rect(box,side*p.w/2-0.28,p.h*((i+0.5)/4-0.5)-0.2,0.56,0.4,"#82aeb4");
          circle(box,0.72-p.w/2,0.72-p.h/2,0.23,edge);
        }
      }
      if(!old && !surface) for(const pad of board.pads?.[p.ref]||[]) {
        if(layer&&!pad.layers.includes(layer)) continue;
        const x=pad.x-p.x,y=p.y-pad.y;
        const r=rect(g,x-pad.w/2,y-pad.h/2,pad.w,pad.h,focus?.net&&pad.net===focus.net?"#ffdb80":pad.layers[0]===1?"#c79362":"#6699de",{
          transform:"rotate("+(-pad.rotation)+" "+x+" "+y+")",
          rx:pad.shape==="ELLIPSE"?pad.w/2:pad.shape==="OVAL"?Math.min(pad.w,pad.h)/2:0,
          ry:pad.shape==="ELLIPSE"?pad.h/2:pad.shape==="OVAL"?Math.min(pad.w,pad.h)/2:0,
          opacity:0.78,
        });
        title(r,p.ref+"."+pad.number+" · "+(pad.net||"未连接")+(pad.drill?" · 孔径 "+fmt(pad.drill)+" mm":""));
        if(pad.drill) circle(g,x,y,pad.drill/2,"#0d2432",{"pointer-events":"none","data-plated":p.ref+"."+pad.number});
      }
      if(!old && !magnified && (!surface || p.w>2.6)) {
        label(g,0,p.h>=2.4?0.35:-p.h/2-0.35,p.ref,hot?colors.gold:"#d7eff2",hot?1.22:1.02,{
          "paint-order":"stroke",stroke:"#13333f","stroke-width":0.25});
      }
      if(hot) points.push([p.x-p.w/2,H-p.y-p.h/2],[p.x+p.w/2,H-p.y+p.h/2]);
      title(g,p.ref+" · "+p.package+" · "+(p.height_source==="缺失，待补录"?p.height_source:fmt(p.z)+" mm"+(p.height_source?" · "+p.height_source:"")));
    };
    if(delta) {
      for(const p of before.parts) drawPart(p,true);
      for(const m of diff.layout.moved) {
        if(magnified||focus && !selectedRefs.has(m.ref)) continue;
        line(svg,m.old.x_mm,H-m.old.y_mm,m.new.x_mm,H-m.new.y_mm,colors.gold,0.22,{"stroke-dasharray":"0.5 0.4"});
        circle(svg,m.old.x_mm,H-m.old.y_mm,0.34,colors.old);
      }
    }
    for(const part of board.parts) drawPart(part,false);
    for(const part of board.parts) {
      const r=mounts[part.ref]||panel[part.ref]?.keepout_radius_mm;
      if(part.role!=="mounting_hole"||!(r>0)||magnified) continue;
      const hot=hit?.pad===part.ref||focus?.ref===part.ref||part.ref===selection;
      const color=hot?"#ffc775":"#87bec0";
      circle(svg,part.x,H-part.y,r,color,{"data-post":part.ref,"pointer-events":"none",
        "fill-opacity":hot?0.13:0.045,stroke:color,"stroke-width":hot?0.13:0.09,"stroke-dasharray":"0.48 0.29"});
      if(hot) points.push([part.x-r,H-part.y-r],[part.x+r,H-part.y+r]);
    }
    for(const z of zones) {
      const {min_x:x,min_y:y,max_x:u,max_y:v}=z.bbox;
      // Numeric edits can temporarily reverse or clear just one bound.
      if(!(x>=0&&x<u&&u<=W&&y>=0&&y<v&&v<=H&&Number.isFinite(z.max_height_mm)&&z.max_height_mm>=0)) continue;
      const g=node(svg,"g",{"pointer-events":"none"});
      rect(g,x,H-v,u-x,v-y,"#f6976c",{"fill-opacity":0.18,stroke:"#ffab7e","stroke-width":0.21,"stroke-dasharray":"0.6 0.36"});
      if(!magnified&&!(zoom&&focus?.ref)) label(g,(x+u)/2,H-v-0.6,z.max_height_mm+" mm","#ffc491",1.18,{"paint-order":"stroke",stroke:"#18353e","stroke-width":0.25});
    }
    if(surface) {
      if(ring.length) {
        const cx=ring.reduce((s,p)=>s+p.x,0)/ring.length,cy=H-ring.reduce((s,p)=>s+p.y,0)/ring.length;
        const r=ring.reduce((s,p)=>s+Math.hypot(p.x-cx,H-p.y-cy),0)/ring.length;
        circle(svg,cx,cy,r,"none",{stroke:"#ffce7a","stroke-width":0.15,"stroke-dasharray":"0.5 0.62"});
        const grab=node(svg,"g",{"data-ring":"true",class:"grab",role:"button",tabindex:0,"aria-label":"拖动整组灯环"});
        rect(grab,cx-6.3,cy-1.8,12.6,3.6,"#103641",{rx:1.8,stroke:"#deba72","stroke-width":0.15,class:"hit"});
        label(grab,cx,cy+0.5,"✥  整组灯位","#ffdd93",1.29);
      }
      if(selected) {
        line(svg,selected.x,H-selected.y,0,H-selected.y,"#a2d9de",0.11,{"stroke-dasharray":"0.35 0.42"});
        line(svg,selected.x,H-selected.y,selected.x,H,"#a2d9de",0.11,{"stroke-dasharray":"0.35 0.42"});
      }
      for(const p of Object.values(panel)) {
        const g=node(svg,"g",{"data-ref":p.ref,role:"button",tabindex:0,"aria-label":p.ref,
          class:p.locked?"selectable":"grab", transform:"translate("+p.x+" "+(H-p.y)+")"});
        const accent=invalid.includes(p.ref)?"#ff795e":p.ref===selection?"#ffffff":p.role==="led"?colors.gold:"#a8e4ea";
        if(p.ref===selection || invalid.includes(p.ref)) {
          rect(g,-p.w/2-0.48,-p.h/2-0.48,p.w+0.96,p.h+0.96,"none",{rx:0.45,stroke:accent,"stroke-width":0.24});
        }
        if(p.role==="mounting_hole") {
          circle(g,0,0,p.w/2,"#12313e",{stroke:accent,"stroke-width":0.24});
          circle(g,0,0,p.w/2+0.43,"none",{stroke:"#639698","stroke-width":0.09});
          for(const s of [-1,1]) {
            line(g,s*0.94,0,s*2.15,0,accent,0.105);
            line(g,0,s*0.94,0,s*2.15,accent,0.105);
          }
        } else {
          rect(g,-p.w/2,-p.h/2,p.w,p.h,p.role==="led"?"#715b34":"#102e3e",{rx:0.35,stroke:accent,"stroke-width":0.21});
          if(p.role==="led") {
            circle(g,0,0,0.61,"#ffcb6c");
            circle(g,-0.14,-0.12,0.23,"#fff1c2");
          } else if(p.role==="button") {
            rect(g,-p.w*0.34,-p.h*0.32,p.w*0.68,p.h*0.64,"#8ad4cb",{rx:0.7});
            line(g,0,-0.6,0,0.6,"#204c4f",0.26);
          } else if(p.edge) {
            const slot=node(g,"g",{transform:"rotate("+({left:0,right:180,top:90,bottom:270}[p.edge])+")"});
            rect(slot,-3.7,-2.9,6.2,5.8,"#689aa7",{rx:0.42});
            rect(slot,-3.4,-2.25,1.35,4.5,"#193f4d",{rx:0.58});
            for(let i=0;i<6;i++) rect(slot,1.8,-2.2+i*0.8,1.7,0.4,"#f0b962");
          }
        }
        const dy=p.role==="mounting_hole" ? 0.42 : ((p.y>H-5)?1:-1)*(p.h/2+1)+0.34;
        const dx=p.role==="mounting_hole" ? (p.x>W/2?-3.5:3.5):0;
        label(g,dx,dy,p.ref,accent,1.28,{"font-weight":"600","paint-order":"stroke",stroke:"#173e48","stroke-width":0.34});
        rect(g,-Math.max(p.w/2,1.85),-Math.max(p.h/2,1.8),Math.max(p.w,3.7),Math.max(p.h,3.6),"transparent",{class:"hit",rx:0.45});
        title(g,p.ref+"   "+fmt(p.x)+", "+fmt(p.y)+" mm"+(p.locked?" · 已锁定":""));
      }
    }
    if(zoom&&focus?.landing&&["baseline","after"].includes(mode)) {
      const m=focus.landing;
      const land=(board.pads[m.ref]||[]).find(p=>m.ref+"."+p.number===m.pad&&p.net===m.net&&p.layers.includes(m.layer));
      if(!land) return;
      const x=land.x,y=H-land.y;
      const h=Math.max(land.h,land.w)*1.65,w=h*1.45;
      const left=x-.27*w,top=y-h/2,info=left+.765*w;
      svg.setAttribute("viewBox",[left,top,w,h].join(" "));
      const g=node(svg,"g",{"pointer-events":"none","data-contact":m.pad,"data-reserve":m.reserve_mm});
      const size=h/unit,ink=m.reserve_mm>0?colors.fresh:colors.old;
      const n=v=>String(Number(v.toFixed(7)));
      // A normal outline is wider than a near-edge contact. Draw the land
      // and the full-width touching tracks at PCB scale in this inspection.
      rect(g,left-5*w,top-5*h,11*w,11*h,"#12313e");
      rect(g,x-land.w/2,y-land.h/2,land.w,land.h,"#836339");
      const clamp=(p,a,b)=>Math.max(Math.min(a,b),Math.min(Math.max(a,b),p));
      let mark=null;
      if(!layer||m.layer===Number(layer)) for(const t of board.copper.tracks) {
        if(t.net!==m.net||t.layer!==m.layer) continue;
        const [a,b]=t.start,[u,v]=t.end;
        if(a!==u&&b!==v) continue;
        const px=clamp(x,a,u),py=clamp(land.y,b,v);
        const inset=Math.min(land.w/2-Math.abs(x-px),land.h/2-Math.abs(land.y-py));
        if(inset< -1e-7) continue;
        line(g,a,H-b,u,H-v,ink,t.width,{"data-true-width":t.width});
        line(g,a,H-b,u,H-v,"#12313e",h/285,{"stroke-dasharray":h/55+" "+h/70});
        if(!mark&&Math.abs(inset-m.inset_mm)<1e-6&&t.width===m.width_mm) mark=[px,H-py];
      }
      rect(g,x-land.w/2,y-land.h/2,land.w,land.h,"none",{stroke:colors.gold,"stroke-width":h/340});
      if(mark) circle(g,mark[0],mark[1],h/85,"#12313e",{stroke:"white","stroke-width":h/280});
      rect(g,left-5*w,top-5*h,11*w,h*5.167,"#12313e");
      rect(g,left-5*w,top+.84*h,11*w,h*5.2,"#12313e");
      rect(g,left+.54*w,top-5*h,6*w,h*11,"#102b39");
      label(g,x,top+.138*h,m.pad+"  ·  "+(m.layer===1?"顶层":"底层"),colors.gold,size*.047,{"font-weight":600});
      label(g,x,top+.91*h,n(land.w)+" × "+n(land.h)+" mm",colors.pale,size*.04);
      label(g,info,top+.19*h,m.pad+"  /  "+m.net,colors.pale,size*.052,{"font-weight":600});
      if(!mark) {
        label(g,info,top+.53*h,"该层未显示相应线段",colors.gold,size*.044);
        return;
      }
      label(g,info,top+.34*h,"线中心距边    "+n(m.inset_mm)+" mm",colors.pale,size*.041);
      label(g,info,top+.43*h,"减去半线宽    "+n(m.width_mm/2)+" mm",colors.pale,size*.041);
      line(g,info-w*.17,top+.49*h,info+w*.17,top+.49*h,"#48626d",h/450);
      label(g,info,top+.6*h,"线边余量",colors.pale,size*.044);
      label(g,info,top+.73*h,(m.reserve_mm>0?"+":"")+n(m.reserve_mm)+" mm",ink,size*.083,{"font-weight":650});
      label(g,info,top+.86*h,m.reserve_mm>0?"测点处线宽在盘内":"焊盘边缘需复核",ink,size*.044);
    } else if(measure) {
      const [x,y]=measure.body_point_mm,[u,v]=measure.zone_point_mm;
      const [x0,y0,x1,y1]=measure.body_mm;
      const cx=(x+u)/2,cy=H-(y+v)/2;
      const lateral=measure.kind==="xy";
      const h=lateral?Math.max(1.4,measure.gap_mm*2.4):Math.max(7,x1-x0+2,y1-y0+2);
      const w=h*1.45;
      svg.setAttribute("viewBox",[cx-w/2,cy-h/2,w,h].join(" "));
      const g=node(svg,"g",{"pointer-events":"none","data-height-zone":measure.index,"data-distance":measure.gap_mm});
      // Repaint only the measured envelopes in this view. At micron-scale
      // spacing the normal component and zone outlines would mask the gap.
      rect(g,cx-w,cy-h,2*w,2*h,"#12313e");
      const outline=(r,color)=>{
        const [l,b,a,t]=r;
        rect(g,l,H-t,a-l,t-b,color,{"fill-opacity":0.19,stroke:color,"stroke-width":h/320});
      };
      outline(measure.zone_mm,colors.old);
      outline(measure.body_mm,colors.fresh);
      const map=node(g,"g",{"data-ruler":"overview"});
      const k=Math.min(h*0.31/W,h*0.22/H),mx=cx-h*0.615,my=cy-h*0.295;
      const [l,b,r,t]=measure.zone_mm;
      rect(map,mx,my,W*k,H*k,"#143a45",{rx:rx*k,stroke:"#90b8bf","stroke-width":h*0.002});
      for(const part of board.parts) rect(map,mx+(part.x-part.w/2)*k,my+(H-part.y-part.h/2)*k,part.w*k,part.h*k,"#77a4aa",{
        transform:"rotate("+(-part.rotation)+" "+(mx+part.x*k)+" "+(my+(H-part.y)*k)+")",
      });
      rect(map,mx+l*k,my+(H-t)*k,(r-l)*k,(t-b)*k,colors.old,{"fill-opacity":0.49});
      rect(map,mx+x0*k,my+(H-y1)*k,(x1-x0)*k,(y1-y0)*k,colors.fresh);
      circle(map,mx+x*k,my+(H-y)*k,h*0.021,"none",{stroke:colors.gold,"stroke-width":h*0.004});
      if(lateral) {
        line(g,x,H-y,u,H-v,colors.gold,h/175,{"data-distance-line":"true"});
        for(const [a,b] of [[x,H-y],[u,H-v]]) {
          if(x===u) line(g,a-h*0.07,b,a+h*0.07,b,colors.gold,h/200);
          else if(y===v) line(g,a,b-h*0.07,a,b+h*0.07,colors.gold,h/200);
          else circle(g,a,b,h/120,colors.gold);
        }
        const direction=Math.abs(x-u)>Math.abs(y-v)?(x>u?1:-1):(y>v?1:-1);
        const tag=(px,py,sign,color)=>{
          const tx=cx+sign*h*0.41,ty=cy-sign*h*0.212;
          line(g,px,H-py,tx,ty,color,h/430,{"stroke-dasharray":h/90+" "+h/160});
          rect(g,tx-h*0.226,ty-h*0.049,h*0.452,h*0.098,"#102d38",{rx:h/50});
          label(g,tx,ty+h*0.012,"("+fmt(px)+", "+fmt(py)+")",color,h*0.034/unit);
        };
        tag(x,y,direction,colors.fresh);
        tag(u,v,-direction,colors.old);
      } else circle(g,cx,cy,h/90,colors.gold);
      const banner=(pos,text,color,tag)=>{
        rect(g,cx-w*0.45,cy+pos*h-h*0.055,w*0.9,h*0.11,"#102d38",{rx:h*0.016});
        label(g,cx,cy+pos*h+h*0.017,text,color,h*0.045/unit,{"data-ruler":tag});
      };
      banner(-0.405,focus.ref+" · "+marginName(measure)+" "+measure.gap_mm+" mm",colors.gold,"value");
      banner(0.405,"青色器件包围框　橙色限高区 "+measure.limit_mm+" mm",colors.pale,"key");
    } else if(zoom && hit?.geometry) {
      const item=hit.geometry, segment=!!item.start;
      const [x,y]=segment?item.start.map((v,i)=>(v+item.end[i])/2):item.center;
      const span=segment?Math.hypot(item.start[0]-item.end[0],item.start[1]-item.end[1]):0;
      const h=Math.max(12,span+4), w=h*4/3;
      svg.setAttribute("viewBox",[x-w/2,H-y-h/2,w,h].join(" "));
      const visible=(!layer||!segment||item.layer===layer)&&(delta||mode===hit.side);
      const overlay=node(svg,"g",{"pointer-events":"none","data-geometry":hit.key});
      const accent=visible?colors.gold:colors.pale;
      const radius=segment?Math.max(item.width,h/15):item.diameter/2+h/28;
      circle(overlay,x,H-y,radius,"none",{stroke:accent,"stroke-width":h/120,"stroke-dasharray":h/36+" "+h/65});
      if(visible&&segment) {
        line(overlay,item.start[0],H-item.start[1],item.end[0],H-item.end[1],accent,Math.min(item.width,h/70));
        for(const [u,v] of [item.start,item.end]) circle(overlay,u,H-v,h/65,accent);
      } else if(visible){
        circle(overlay,x,H-y,item.diameter/2,hit.side==="after"?colors.fresh:colors.old);
        circle(overlay,x,H-y,item.drill/2,"#0d2432");
      }
      rect(overlay,x-w*0.32,H-y-h*0.46,w*0.64,h*0.09,"#153745",{rx:h/40});
      const size=segment?"宽 "+fmt(item.width):"孔径 "+fmt(item.drill)+" / 外径 "+fmt(item.diameter);
      const legend=(hit.side==="after"?"新增":"移除")+" "+(segment?(item.layer===1?"顶层 ":"底层 "):"")+size+" mm";
      label(overlay,x,H-y-h*0.398,visible?legend:"该记录不在当前视图",accent,h*0.043/unit);
    } else if(zoom && hit?.pad_xy_mm) {
      const [x,y]=hit.pad_xy_mm;
      if(hit.pad_drill_mm) {
        const [u,v]=hit.xy_mm;
        const w=Math.max(2.8,6*Math.max(hit.pad_drill_mm,hit.via_drill_mm));
        const h=w*0.75;
        svg.setAttribute("viewBox",[x-w/2,H-y-h/2,w,h].join(" "));
        const g=node(svg,"g",{"pointer-events":"none","data-conflict":hit.pad,"data-bore":hit.pad});
        const ring=(a,b,diameter,color)=>circle(g,a,H-b,diameter/2,"#102837",{stroke:color,"stroke-width":w/125,"fill-opacity":0.45});
        ring(x,y,hit.pad_drill_mm,colors.fresh);
        ring(u,v,hit.via_drill_mm,colors.old);
        line(g,x,H-y,u,H-v,colors.gold,w/250);
        rect(g,x-w*0.46,H-y-h*0.48,w*0.92,h*0.16,"#153745",{rx:h/35});
        label(g,x,H-y-h*0.37,hit.pad+"  与原过孔间距 "+fmt(hit.gap_mm)+" mm",colors.gold,w*0.043/unit);
        rect(g,x-w*0.46,H-y+h*0.3,w*0.92,h*0.16,"#153745",{rx:h/35});
        label(g,x-w*0.22,H-y+h*0.405,"焊盘孔 Ø"+fmt(hit.pad_drill_mm),colors.fresh,w*0.041/unit);
        label(g,x+w*0.22,H-y+h*0.405,"原过孔 Ø"+fmt(hit.via_drill_mm),colors.old,w*0.041/unit);
        return;
      }
      if(hit.mount_radius_mm) {
        const r=hit.mount_radius_mm, h=Math.max(12,2*r+6), w=h*4/3;
        svg.setAttribute("viewBox",[x-w/2,H-y-h/2,w,h].join(" "));
        const g=node(svg,"g",{"pointer-events":"none","data-conflict":hit.pad});
        const [u,v]=hit.xy_mm;
        const scale=Math.min(1,1.75/Math.max(1e-6,Math.hypot(u-x,v-y)));
        line(g,x+scale*(u-x),H-y-scale*(v-y),u,H-v,colors.gold,0.095,{"stroke-dasharray":"0.3 0.18"});
        circle(g,u,H-v,0.37,"none",{stroke:colors.gold,"stroke-width":0.09});
        rect(g,x-w*0.34,H-y-h*0.47,w*0.68,h*0.086,"#153745",{rx:h/45});
        label(g,x,H-y-h*0.413,hit.pad+" 禁区 R"+fmt(r)+" · 原净距 "+fmt(hit.gap_mm)+" mm",colors.gold,h*0.04/unit);
        return;
      }
      svg.setAttribute("viewBox",[x-8,H-y-6,16,12].join(" "));
      const crossing=hit.kind==="crossing";
      const g=node(svg,"g",{"pointer-events":"none",[crossing?"data-contact":"data-conflict"]:hit.pad});
      if(crossing&&hit.section&&(!layer||Number(layer)===hit.layer)) {
        const [[x0,y0],[x1,y1]]=hit.section;
        line(g,x0,H-y0,x1,H-y1,colors.gold,0.11);
        for(const [cx,cy] of hit.section) circle(g,cx,H-cy,0.14,colors.gold);
      }
      if(!crossing&&hit.land_xy_mm&&hit.xy_mm) {
        const [u,v]=hit.xy_mm,[s,t]=hit.land_xy_mm;
        const visible=!layer||hit.layers.includes(layer);
        if(visible) {
          line(g,s,H-t,u,H-v,colors.gold,0.055,{"stroke-dasharray":"0.1 0.06"});
          circle(g,u,H-v,0.22,"none",{"data-nearest":hit.pad,stroke:colors.gold,"stroke-width":0.065});
          circle(g,s,H-t,0.065,colors.gold);
        }
        const text=visible?"原"+(hit.kind==="via"?"过孔":"线段")+" · 净距 "+fmt(hit.gap_mm)+" mm":"原线不在当前铜层";
        rect(g,x-4.5,H-y-5.6,9,1,"#153745",{rx:0.22});
        label(g,x,H-y-4.94,text,colors.gold,0.47/unit);
      }
      circle(g,x,H-y,1.0,"none",{stroke:colors.gold,"stroke-width":0.1,"stroke-dasharray":"0.3 0.15"});
      line(g,x+0.72,H-y-0.72,x+2.1,H-y-2.1,colors.gold,0.08);
      rect(g,x+2.1,H-y-2.75,4.7,1.2,"#153745",{rx:0.3});
      label(g,x+4.45,H-y-1.94,hit.pad,colors.gold,0.65/unit);
    } else if(zoom && points.length) {
      const xs=points.map(p=>p[0]),ys=points.map(p=>p[1]);
      const x=Math.min(...xs),y=Math.min(...ys);
      svg.setAttribute("viewBox",[x-5,y-5,Math.max(...xs)-x+10,Math.max(...ys)-y+10].join(" "));
    }
  }
  function breakdown(change,net,onFocus,active) {
    const details=document.createElement("details");
    const summary=document.createElement("summary");
    summary.textContent="逐段几何与过孔 · 点击定位 · mm";
    details.append(summary);
    details.open=!!active?.geometry;
    const n=x=>Number(x.toFixed(6)).toString();
    const xy=p=>"("+p.map(n).join(", ")+")";
    let lengthDelta=0;
    for(const [word,group,sign] of [["移除",change.removed,-1],["新增",change.added,1]]) {
      const side=sign>0?"after":"baseline";
      let index=0;
      const row=(caption,geometry)=>{
        const key=side+"-"+index++;
        const button=document.createElement("button");
        button.type="button";button.textContent=caption;
        button.dataset.geometry=key;
        button.setAttribute("aria-pressed",String(key===active?.key));
        button.addEventListener("click",()=>onFocus({net,hit:{key,side,geometry}}));
        details.append(button);
        if(key===active?.key) requestAnimationFrame(()=>{
          if(!button.isConnected) return;
          button.focus({preventScroll:true});
          button.scrollIntoView({block:"nearest"});
        });
      };
      for(const t of group.tracks) {
        lengthDelta+=sign*Math.hypot(t.end[0]-t.start[0],t.end[1]-t.start[1]);
        row(word+" "+(t.layer===1?"顶层":"底层")+" "+xy(t.start)+" → "+xy(t.end)+"　宽 "+n(t.width),t);
      }
      for(const v of group.vias) {
        row(word+" 过孔 "+xy(v.center)+"　孔径 "+n(v.drill)+"　外径 "+n(v.diameter),v);
      }
    }
    summary.textContent+="　线长变化 "+(lengthDelta>0?"+":"")+n(lengthDelta);
    return details;
  }
  function impact(info,onFocus) {
    const block=document.createElement("div");
    const hits=info.pad_conflicts||(info.pad_conflict?[info.pad_conflict]:[]);
    const amount=v=>(v>0?"+":"")+fmt(v);
    const summary=document.createElement("p");
    summary.textContent="线长变化 "+amount(info.length_delta_mm)+" mm　过孔变化 "+amount(info.via_delta)+" 个";
    block.append(summary);
    if(info.sizes) {
      const sizes=info.sizes,{before,after}=sizes;
      const widths=v=>v===null?"无":String(v);
      const sized=key=>widths(before[key])+" → "+widths(after[key])+" mm";
      const vias=r=>r.vias.map(v=>v.drill_mm+" / "+v.diameter_mm+" × "+v.count).join("、")||"无";
      const traces=r=>r.by_width.map(t=>t.width_mm+" × "+fmt(t.length_mm)).join("、")||"无";
      const p=document.createElement("p");
      p.dataset.sizing="true";
      p.textContent="主线宽 "+sized("main_mm")+"，最小线宽 "+sized("minimum_mm")+"。主线宽按累计长度最多的规格统计。";
      const dims=document.createElement("p");
      dims.textContent="各线宽 × 长度（mm） "+traces(before)+" → "+traces(after);
      block.append(p,dims);
      if(before.vias.length||after.vias.length) {
        const holes=document.createElement("p");
        holes.textContent="孔径 / 外径（mm）× 数量　"+vias(before)+" → "+vias(after);
        block.append(holes);
      }
      if(sizes.needs_review) {
        const warn=document.createElement("p");
        warn.className="caution";
        warn.textContent=(sizes.main_reduced?"主线宽减小。":"")+
          (sizes.new_narrow_length_mm?"有 "+sizes.new_narrow_length_mm+" mm 的走线比原网最小线宽更窄。":"")+
          (sizes.new_via_types.length?"该网络增加了原先未用的过孔规格。":"")+"请复核载流能力及制造要求。";
        block.append(warn);
      }
    }
    if(hits.length>1){
      const p=document.createElement("p");
      p.textContent=hits.length+" 个位置与该网原铜线干涉。每个对象列出最近的一处。";
      block.append(p);
    }
    for(const hit of hits){
      const message=document.createElement("p");
      const gap=hit.gap_mm<0?"重叠 "+fmt(-hit.gap_mm)+" mm":"只留 "+fmt(hit.gap_mm)+" mm";
      message.textContent=hit.pad_drill_mm?
        hit.pad+" 钻孔与同网原过孔"+gap+"。图示为新孔和原孔的叠放，候选已消除相交。":
        hit.pad+(hit.mount_radius_mm?" 半径 "+fmt(hit.mount_radius_mm)+" mm 的安装禁区":"")+"与原"+(hit.kind==="via"?"过孔":"线段")+gap+"，净距要求 "+fmt(hit.required_mm)+" mm。";
      block.append(message);
      if(hit.pad_xy_mm) {
        const button=document.createElement("button");
        button.type="button";button.textContent=(hit.pad_drill_mm?"定位同网钻孔 ":"定位原线干涉处 ")+hit.pad;
        button.dataset.interference=hit.pad;
        button.addEventListener("click",()=>onFocus({net:hit.net,hit}));
        block.append(button);
      }
    }
    if(!hits.length&&info.category==="other"){
      const message=document.createElement("p");
      message.textContent="该网络未连接移动件。未发现新焊盘或安装禁区与原铜线直接干涉。";
      block.append(message);
    }
    return block;
  }
  function contact(item,onFocus) {
    const box=document.createElement("div");
    const text=document.createElement("p");
    const n=v=>Number(v.toFixed(6));
    text.textContent=item.pad+" 与 "+item.net+" 的原线段相交。"+
      (item.section?"焊盘内中心线长 "+n(item.inside_length_mm)+" mm，中点距焊盘边缘 "+n(item.midpoint_inset_mm)+" mm，线宽 "+n(item.width_mm)+" mm。":"")+
      (item.edge_review!==false?"请用原生 DRC 复核焊盘边缘搭接。":"");
    if(item.edge_review!==false) text.className="caution";
    const target=document.createElement("button");
    target.type="button";target.textContent="定位保留线与 "+item.pad+" 的连接";
    target.addEventListener("click",()=>onFocus({net:item.net,hit:item}));
    box.append(text,target);
    return box;
  }
  const marginName=row=>row.kind==="xy"?"平面间隔":"高度余量";
  function margins(checks,ref,onFocus,selected) {
    const box=document.createElement("div");
    const rows=checks.height_margins?.[ref]||[];
    if(!rows.length) return box;
    const note=document.createElement("p");
    note.textContent="候选 "+ref+" 高 "+rows[0].height_mm+" mm。点击查看限高区量距，按轴对齐包围框计算，未扣装配公差。";
    box.append(note);
    for(const row of rows){
      const b=document.createElement("button");
      b.type="button";b.dataset.measure=row.index;
      b.setAttribute("aria-pressed",String(row.index===selected?.heightZone?.index));
      b.textContent=row.name+" · "+marginName(row)+" "+row.gap_mm+" mm";
      b.title="器件高 "+row.height_mm+" mm，限高 "+row.limit_mm+" mm";
      b.addEventListener("click",()=>onFocus(row.index===selected?.heightZone?.index?{ref}:{ref,hit:{heightZone:row}}));
      box.append(b);
    }
    if(rows[0].gap_mm<=0){
      const warning=document.createElement("p");
      warning.textContent="零余量。请核对实物尺寸和装配公差，必要时扩大限高区或降低高度上限后重新求解。";
      warning.className="caution";box.append(warning);
    }
    return box;
  }
  function retained(r) {
    const p=document.createElement("p");
    p.dataset.records="true";
    p.textContent="原有 "+r.before+" 条线段和过孔记录，候选共 "+r.after+" 条。"+r.intact+
      " 条保留原 ID 和全部属性"+(r.intact>1?(r.in_order?"，相对顺序不变":"，相对顺序有变动"):"")+"。";
    return p;
  }
  function routeChoice(alt,labels) {
    const c=alt.comparison;
    const relation=c.also_preserved.length?"多保留 "+c.also_preserved.join("、"):c.extra_nets.length?"多改动 "+c.extra_nets.join("、"):"改变的网络相同";
    return labels[alt.kind]+"与"+labels[alt.reference_kind]+"的器件位姿相同。"+relation+
      "，线长"+(c.length_delta_mm<0?"缩短 ":"增加 ")+fmt(Math.abs(c.length_delta_mm))+
      " mm，过孔"+(c.via_delta===0?"数相同":(c.via_delta>0?"增加 ":"减少 ")+Math.abs(c.via_delta)+" 个")+"。";
  }
  function measuredSizes(checks, board) {
    const all=Object.entries(checks.gauge_locks||{});
    return all.map(([net,sizes])=>{
      const values=[];
      const count=type=>board.copper[type].filter(r=>r.net===net).length;
      if(sizes.width_mm) values.push(count("tracks")+" 段线宽 "+sizes.width_mm+" mm");
      if(sizes.drill_mm||sizes.diameter_mm) {
        const n=count("vias");
        const dims=[];
        if(sizes.drill_mm) dims.push("孔径 "+sizes.drill_mm+" mm");
        if(sizes.diameter_mm) dims.push("外径 "+sizes.diameter_mm+" mm");
        values.push(n?n+" 个过孔"+dims.join("、"):"候选无过孔，未使用该孔规格");
      }
      return net+" 回读　"+values.join("，");
    });
  }
  window.BoardFitDrawing = {draw,legend,breakdown,impact,contact,routeChoice,retained,margins,measuredSizes};
})();
