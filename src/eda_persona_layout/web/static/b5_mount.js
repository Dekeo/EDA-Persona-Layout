/* Orthographic views restricted to the saved, top-mounted B5 teaching fixture.
 * Positions are re-read from the PCB. Dimensions are taken from the frozen
 * enclosure and drawing. An imported sheet never creates this page. */
window.BoardFitMount = (ctx, review) => {
  "use strict";
  const {draw, num, signed, chip, div, el, p, head, row, link, toggle, group, figure, split,
    keyVal, bold, table, box, note, quote, details, hash, redraw, decision, unit, label} = ctx;
  const {cut, accent, bed, old, part, faint} = draw.colors;
  const title = {mounting_hole:"安装孔", button:"按键窗", led:"灯窗"};
  const pair = p => p.map(v => num(v,2)).join(" / ");
  const size = p => p.map(v => num(v,2)).join(" × ");
  const gap = p => signed(Math.min(...p)) + " mm";
  let focus = "J1", snap = "after", section = false, active, heightRef;

  function select(key) {
    focus = key;
    section = false;
    redraw();
  }

  function inset(d, item, port, measured, tone) {
    const {rect, circle, line, cross, text, hatch} = d;
    const x = 670, y = 161;
    rect(552,21,236,385,"#497481","#0e3347",1.5,null,7);
    const hole = item?.kind === "mounting_hole";
    const name = item ? title[item.kind] : "插接面";
    text(x,57,focus + "  " + name + "局部",cut,21,"middle",true);
    let spec, limit, hint;
    if (hole) {
      const s = 139 / item.boss_diameter_mm;
      circle(x,y,s*item.boss_diameter_mm/2,cut,hatch,2);
      circle(x,y,s*item.drill_mm/2,tone,bed,2.8);
      cross(x,y,13,tone);
      spec = "Ø" + num(item.drill_mm,2) + "  /  柱 Ø" + num(item.boss_diameter_mm,2);
      limit = gap(item.face_remaining_mm);
      hint = "柱外缘距壳内壁";
    } else {
      const [w,h] = item ? item.window_mm : port.slot_mm;
      const s = Math.min(173/w,133/h);
      const [dx,dy] = item ? item.delta_mm : [port.along_error_mm,port.z_error_mm];
      const [pw,ph] = item ? item.body_mm : [measured.width_mm,measured.height_mm];
      const cx = x + dx*s, cy = y - dy*s;
      rect(x-w*s/2-10,y-h*s/2-10,w*s+20,h*s+20,"none",hatch);
      rect(x-w*s/2,y-h*s/2,w*s,h*s,cut,bed,2.2);
      rect(cx-pw*s/2,cy-ph*s/2,pw*s,ph*s,tone,tone+"26",2.7);
      line(x-104,y,x+104,y,faint,1.1,"10 4 2 4");
      line(x,y-h*s/2-17,x,y+h*s/2+17,faint,1.1,"10 4 2 4");
      cross(cx,cy,12,tone,2.4);
      spec = size([w,h]);
      limit = item ? gap(item.part_remaining_mm) : signed(port.z_error_mm) + " mm";
      hint = item ? "窗沿到器件最小边距" : "中心高度偏差 ΔZ";
    }
    text(x,271,hole ? "板孔径与柱径" : "原壳开孔",accent,16);
    text(x,300,spec,cut,19,"middle",true);
    line(573,320,767,320,"#416277",1.2);
    text(x,349,hint,accent,16);
    text(x,384,limit,tone,24,"middle",true);
  }

  function plate(scene, board, measured, tone) {
    const port = scene.ports.J1;
    const [w,h] = scene.board_mm;
    const d = draw.drawing("原板坐标系俯视图，当前定位 " + focus + "，右侧为独立放大图");
    const {root, rect, circle, dim, rise, text, cross, axes, line, hatch} = d;
    const scale = Math.min(428/w,294/h);
    const x = v => 298 + (v-w/2)*scale, y = v => 210 - (v-h/2)*scale;
    const [l,b,r,t] = scene.inner_edges_mm, wall = scene.wall_mm;
    const center = port.slot_center_mm[0], half = port.slot_mm[0]/2;
    rect(x(l-wall),y(t+wall),(r-l+wall*2)*scale,(t-b+wall*2)*scale,cut,hatch,1.9);
    rect(x(l),y(t),(r-l)*scale,(t-b)*scale,cut,bed,1.3);
    // The missing hatch denotes the projection of the side opening, not a PCB notch.
    rect(x(l-wall)-2,y(center+half),wall*scale+4,half*2*scale,"none",bed);
    for (const u of [center-half,center+half]) line(x(l-wall)-4,y(u),x(l),y(u),cut,2.8);
    dim(x(0),x(w),30,y(h)-3,"PCB   " + num(w,1));
    rise(y(0),y(h),34,x(0)-2,num(h,1));
    const pcb = rect(x(0),y(h),w*scale,h*scale,"#60a4aa","#104958",1.7,null,
      (board.corner_radius_mm || 0)*scale);
    pcb.setAttribute("data-board","xy");
    const body = (a,c,width,height,stroke,fill,weight) =>
      rect(x(a-width/2),y(c+height/2),width*scale,height*scale,stroke,fill,weight);
    for (const item of board.parts) {
      if (scene.fixed[item.ref] || item.ref === "J1" || item.layer !== "top") continue;
      const [width,height] = item.rotation%180 ? [item.h,item.w] : [item.w,item.h];
      body(item.x,item.y,width,height,"#739ca8","#4e818e80",1);
    }
    const hits = [];
    function locator(ref, point, radius, dx, dy) {
      const cx = x(point[0]), cy = y(point[1]), chosen = ref === focus;
      const ink = chosen ? tone : cut;
      if (chosen) circle(cx,cy,radius+8,tone,"none",2.6,"5 3");
      text(cx+dx,cy+dy,ref,ink,chosen?21:17,"middle",chosen);
      hits.push({cx,cy,ref,r:Math.max(radius+10,21),point});
    }
    for (const item of Object.values(scene.fixed)) {
      const [cx,cy] = item.center_mm, [a,c] = item.part_mm;
      if (item.kind === "mounting_hole") {
        const radius = item.boss_diameter_mm*scale/2;
        circle(x(cx),y(cy),radius,cut,hatch,1.5);
        circle(x(a),y(c),item.drill_mm*scale/2,tone,bed,2.2);
        cross(x(a),y(c),5,tone);
        locator(item.ref,item.part_mm,radius,cx < w/2 ? 47 : -47,6);
      } else {
        body(cx,cy,...item.window_mm,cut,bed,2.6);
        body(a,c,...item.body_mm,tone,tone+"80",1.6);
        locator(item.ref,item.part_mm,Math.max(...item.window_mm)*scale/2,0,41);
      }
    }
    const j = board.parts.find(p => p.ref === "J1");
    const [cx,cy] = port.origin_mm;
    body(cx,cy,j.w,j.h,tone,tone+"22",2.3);
    const [mx,my] = port.mouth_mm;
    line(x(mx),y(my-measured.width_mm/2),x(mx),y(my+measured.width_mm/2),tone,4.5);
    line(x(l-wall)-6,y(center),x(cx)+50,y(center),cut,1.8,"8 4 2 4");
    cross(x(cx),y(cy),8,tone,2.5);
    locator("J1",port.origin_mm,Math.hypot(j.w,j.h)*scale/2,19,69);
    axes(39,414);
    text(301,410,"俯视  /  板框左下角为原点",accent,17);
    inset(d,scene.fixed[focus],port,measured,tone);
    for (const {cx,cy,ref,r,point} of hits) {
      const hit = circle(cx,cy,r,"none","transparent",1.6);
      hit.setAttribute("data-mount-ref",ref);
      hit.setAttribute("data-center",point.join(","));
      hit.addEventListener("click",() => select(ref));
    }
    root.setAttribute("data-selection",focus);
    return root;
  }

  function profile(scene, board, measured, tone) {
    const port = scene.ports.J1;
    const {root, line, rect, cross, text, rise, axes, hatch, path} =
      draw.drawing("通过插接轴线的 XZ 剖面，Z 从壳体外底起算");
    const floor = scene.wall_mm;
    const underside = floor + scene.standoff_mm, surface = underside + scene.board_thickness_mm;
    const roof = surface + scene.top_room_mm, outer = roof + floor;
    const [mx,,mz] = port.mouth_mm, [,cz] = port.slot_center_mm;
    const low = cz - port.slot_mm[1]/2, high = cz + port.slot_mm[1]/2;
    const j = board.parts.find(p => p.ref === "J1");
    const scale = 318 / outer, z = v => 377-v*scale, x = v => 191+v*scale;
    const outside = x(-scene.fit_mm-floor), inside = x(-scene.fit_mm), end = 536;
    rect(outside,z(outer),end-outside,floor*scale,cut,hatch);
    rect(outside,z(floor),end-outside,floor*scale,cut,hatch);
    rect(outside,z(roof),inside-outside,(roof-high)*scale,cut,hatch);
    rect(outside,z(low),inside-outside,(low-floor)*scale,cut,hatch);
    const base = rect(x(0),z(surface),end-x(0),scene.board_thickness_mm*scale,old,"#1a615f",2);
    base.setAttribute("data-z", [underside,surface,roof].join(","));
    const body = rect(x(j.x-j.w/2),z(surface+j.z),j.w*scale,j.z*scale,tone,tone+"22",2.7);
    body.setAttribute("data-height",j.z);
    line(x(mx),z(mz+measured.height_mm/2),x(mx),z(mz-measured.height_mm/2),tone,5);
    line(outside-15,z(cz),end-16,z(cz),cut,1.2,"10 5 2 5");
    const axis = line(outside-22,z(mz),x(j.x+j.w/2)+26,z(mz),tone,2.4,"7 4");
    axis.setAttribute("data-axis",mz);
    cross(x(mx),z(mz),10,tone,2.5);
    line(105,z(0),end+8,z(0),cut,1.6);
    rise(z(high),z(low),73,outside-5,num(high-low,2));
    rise(z(low),z(0),73,outside-5,num(low,2));
    text(73,z(high)-15,"侧孔",cut,17);
    text((outside+end)/2,35,"左侧  /  经过插接轴线",accent,18);
    text(270,z(surface+j.z)-16,"接口本体",tone,18);
    text(382,z(surface)+24,"PCB    " + num(scene.board_thickness_mm,2),cut,17);
    text(363,z(floor)-16,"支柱定高    "+num(scene.standoff_mm,2),accent,17);
    text(382,407,"外底基准   Z = 0",cut,17);
    for (const [a,b] of [[z(outer),z(roof)],[z(floor),z(0)],[z(surface),z(underside)]]) {
      path("M"+end+" "+a+"L"+(end-5)+" "+(a+b)/2+"L"+end+" "+b,bed,5);
    }
    axes(26,100,"X","Z");
    rect(557,23,229,382,"#497481","#0e3347",1.5,null,7);
    text(672,63,"高度链   /   Z",cut,20,"middle",true);
    const data = [["底板内侧",floor],["板底面",underside],["板顶面",surface],
      ["侧孔中心",cz],["插接轴线",mz],["顶盖内侧",roof]];
    data.forEach(([name,value],i) => {
      const ink = i === 4 ? tone : accent, y = 105+38*i;
      text(573,y,name,ink,17,"start"); text(768,y,num(value),ink,18,"end",i===4);
    });
    line(574,316,768,316,"#416277",1.2);
    text(672,349,"轴线高于板顶",accent,16);
    text(672,383,num(mz-surface)+" mm",tone,24,"middle",true);
    root.setAttribute("data-selection","xz");
    return root;
  }

  function heightChart(scene, keys, tone) {
    const {root, line, rect, text, hatch} = draw.drawing(
      "固定顶面器件标称高度，由净空最小到最大。下方放大所选位号的名义净空。");
    const rows = scene.fixed_heights;
    const scale = 182 / scene.top_room_mm, pitch = 689 / keys.length;
    const top = 55, base = 237, left = 81, margin = rows[heightRef];
    rect(left, top-15, 689, 15, cut, hatch, 1.8);
    text(left, 23, "顶盖内侧", accent, 16, "start");
    text(left+689, 23, "板上净高   " + num(scene.top_room_mm) + " mm", cut, 17, "end");
    for (const y of [0, 2, 4, 6]) {
      const yy = base-y*scale;
      text(left-13, yy+4, num(y,0), faint, 15, "end");
      line(left, yy, left+689, yy, faint, 1.2, y ? "4 6" : null);
    }
    keys.forEach((name,i) => {
      const item = rows[name], selected = name === heightRef;
      const x = left + pitch*(i+.5), h = item.height_mm*scale;
      const r = rect(x-pitch*.32,base-h,pitch*.64,h,
        selected?tone:"#91b7c2",selected?tone+"70":"#416677",selected?2.2:1.3);
      r.setAttribute("data-fixed-height", name);
      text(x,261,name,selected?tone:accent,16,"middle",selected);
      const hit = rect(x-pitch/2,top,pitch,218,"none","transparent");
      hit.setAttribute("data-height-ref",name);
      hit.addEventListener("click",()=>{heightRef=name;redraw();});
    });
    line(35,282,768,282,"#4e7281",1.2);
    text(44,311,heightRef + " 距顶盖   " + num(margin.to_inner_mm) + " mm",cut,19,"start",true);
    text(759,311,"名义净空分解  /  独立比例",accent,16,"end");
    let start=44;
    const terms=[
      ["板壳叠差",margin.stack_loss_mm,"#eea183"],
      ["装配预留",margin.reserve_mm,"#95b7d6"],
      ["净空剩余",margin.remaining_mm,old],
    ];
    terms.forEach(([name,v,color],i) => {
      const width = 712 * v / margin.to_inner_mm;
      const block = rect(start,329,width,25,bed,color,1.5);
      block.setAttribute("data-gap-term",name);
      start += width;
      const x=49 + i*244;
      rect(x,381,10,10,color,color);
      text(x+19,392,name+"  "+num(v),color,18,"start",i===2);
    });
    root.setAttribute("data-selection",heightRef);
    root.setAttribute("data-plot-scale",scale);
    return root;
  }

  function heightInfo(scene, keys) {
    const rows = scene.fixed_heights, item = rows[heightRef];
    return [
      div("line", label("height-ref","固定件"), chip("合成顶面 · "+keys.length+" 件","fixture")),
      ctx.select("height-ref",keys.map(k=>[k,k+"   ·   高 "+num(rows[k].height_mm,2)+" mm"]),
        heightRef,key=>{heightRef=key;redraw();}),
      p(heightRef + " 扣除预留后的净空","sub"),unit(signed(item.remaining_mm),"positive"),
      keyVal([
        ["板顶至顶盖内侧",num(scene.top_room_mm)],
        ["器件高度 / 登记上限",pair([item.height_mm,item.listed_limit_mm])],
        ["名义净空",num(item.to_inner_mm)],
        ["板壳叠差",signed(-item.stack_loss_mm)],
        ["装配预留",signed(-item.reserve_mm)],
      ]),
      p(scene.height_scope,"hint"),
    ];
  }

  function dimensionList(scene, first, board) {
    const mark = scene.fixed[focus], port = scene.ports.J1;
    if (mark) {
      const bore = mark.kind === "mounting_hole";
      const initial = first.fixed[focus];
      const measures = bore ?
        [["原壳 / PCB 孔径",pair([mark.listed_hole_mm,mark.drill_mm])],
          ["柱外径",num(mark.boss_diameter_mm,2)],["最小柱壁间距",gap(mark.face_remaining_mm)]] :
        [["顶窗尺寸",size(mark.window_mm)],["器件投影",size(mark.body_mm)],
          ["窗内最小余量",gap(mark.part_remaining_mm)]];
      return keyVal([["固定中心 XY",pair(mark.center_mm)],["原板 XY",pair(initial.part_mm)],
        ["所选版本 XY",pair(mark.part_mm)],["中心偏差",bold(num(mark.center_error_mm)+" mm")],
        ...measures,["旋转 / 板面",num(mark.angle_deg,0)+"° / 顶层"]]);
    }
    const [ox,oy] = first.ports.J1.origin_mm, [x,y] = port.origin_mm;
    const [,my,mz] = port.mouth_mm;
    const z = scene.wall_mm + scene.standoff_mm + scene.board_thickness_mm;
    if (section) return keyVal([
      ["底板 / 支柱",pair([scene.wall_mm,scene.standoff_mm])],
      ["板厚",num(scene.board_thickness_mm,2)],["板上表面 Z",num(z)],
      ["本体高度",num(board.parts.find(p => p.ref === "J1").z,2)],
      ["板顶至轴线",num(mz-z)],["轴线 Z",bold(num(mz))],
      ["孔心 Z",num(port.slot_center_mm[1])],["高度偏差",signed(port.z_error_mm)+" mm"],
    ]);
    return keyVal([
      ["原板原点 XY",pair([ox,oy])],["所选原点 XY",pair([x,y])],
      ["本体平移 Y",bold(signed(y-oy)+" mm")],["原点至口心 Y",signed(my-y)+" mm"],
      ["口心 Y / Z",pair([my,mz])],["固定孔心 Y / Z",pair(port.slot_center_mm)],
      ["沿边 / Z 偏差",signed(port.along_error_mm)+" / "+signed(port.z_error_mm)],
    ]);
  }

  return function fixed() {
    const current = review(), audit = current?.audit, data = audit?.installation;
    if (!data?.after || !data?.before || !current.synthetic) return [
      head("固定安装点", "仅显示已复核的十焊盘测试副本。"),
      box(p("当前没有可用的磁盘记录。请先在回读页选择原板和副本。"),
        row(link("readback","返回回读"),link("choose","合成试改"))),
    ];
    if (active !== current.id) {
      active = current.id;
      focus = "J1"; section = false; snap = "after"; heightRef = null;
    }
    const scene = data[snap], board = current[snap], saved = snap === "after";
    const items = Object.keys(scene.fixed).sort();
    const heights = scene.fixed_heights || {};
    const keys = Object.keys(heights).filter(k => heights[k].layer === "top")
      .sort((a,b) => heights[a].remaining_mm-heights[b].remaining_mm || a.localeCompare(b));
    const checking = section === "heights" && keys.length > 0;
    if (!heights[heightRef]) heightRef = keys[0];
    const selected = scene.fixed[focus], port = scene.ports.J1;
    const tone = saved ? part : old, measured = saved ? audit.measured : audit.old_measured;
    const model = saved ? current.model : current.prior_model;
    const legend = [["cut","原壳轮廓"],[saved?"limit":"old",model],
      section ? ["old","PCB"] : ["base","其余顶面器件"]];
    const controls = div("mount-controls",
      group("投影视图",toggle("mount-top","俯视定位",!section,()=>select(focus)),
        toggle("mount-side","J1 高度剖面",section===true,()=>{section=true;focus="J1";redraw();}),
        keys.length>0 && toggle("mount-heights","固定件净空",checking,()=>{
          section="heights";heightRef=keys[0];focus="J1";redraw();
        })),
      !section && group("定位固定点",["J1",...items].map(v =>
        toggle("mark-"+v,v,focus===v,()=>select(v)))));
    const drawFigure = checking ? figure("顶盖净空  /  固定件",
      heightChart(scene,keys,tone),[["base","其余顶面固定件"],[saved?"limit":"old",heightRef]],
      "点柱形查看扣减项。横向按净空排序，位置不代表 PCB 坐标。J1 在高度剖面单列。",controls) :
      figure(section ? "侧剖  /  XZ" : "安装点  /  XY",
      (section ? profile : plate)(scene,board,measured,tone),legend,
      section ? "底板厚按原壳壁厚。只画 J1 本体包络和轴线，支柱用于定高，未画螺柱实体。" :
        "点图中标记或位号定位。左侧斜线缺口为侧孔投影，板边未切割。右图独立放大。",controls);
    const info = el("section",{id:"mount-info",class:"verdict mount-source"},
      group("档案版本",["before","after"].map(k =>
        toggle("mount-"+k,k==="before"?"冻结原板":"保存副本",k===snap,()=>{snap=k;redraw();}))),
      checking ? heightInfo(scene,keys) : [
      div("line",el("h2","",focus+" · "+(selected ? title[selected.kind] : "插接面")),chip(model,"fixture")),
      dimensionList(scene,data.before,board),
      selected ? p("顶窗按矩形投影，孔柱按圆核对。未计螺钉、倒角或透镜。","hint") :
        p("本体原点加图纸口心偏移决定沿边位置。高度从壳体外底起算。","hint")]);
    return [
      head(checking ? "哪一件离顶盖最近？" : "原壳上的 "+items.length+" 个固定点还对得上吗？",
        checking ? "对照原板和副本上的 "+keys.length+" 个固定器件。安装孔单列，J1 另看接口剖面。单位 mm。" :
          "从 PCB 读回 "+audit.fixed_components+" 个未移动器件。按原壳逐项核对安装孔、按键、灯窗和 J1。单位 mm。",
        link("readback","返回磁盘对照")),
      current.historical_only && note("已拒绝的历史记录，仅供核查。"),
      div({id:"mount-drawing","data-snap":snap},split(drawFigure,info)),
      box(div("line",el("h2","","两份工程的安装位置"),chip("合成试验 · "+decision[current.status],"fixture")),
        table(["位置","壳体中心 XY","原板 XY","副本 XY","中心偏差 mm","最小边距 mm"],
          items.map(k => {
            const a = data.before.fixed[k], b = data.after.fixed[k];
            return [k+" "+title[a.kind],pair(b.center_mm),pair(a.part_mm),pair(b.part_mm),
              num(b.center_error_mm),(b.part_remaining_mm ? "窗内 " : "柱壁 ")+
                num(Math.min(...(b.part_remaining_mm || b.face_remaining_mm)))];
          }),"安装固定点"),
        p("侧孔四边扣除已登记公差后，距壳内壁、底板或顶盖最小距离为 " +
          gap(port.face_after_tolerances_mm)+"。此值不代表插头的通行余量。","hint"),
        p(scene.scope,"hint")),
      details("mount-data","固定点、侧孔、支柱与工程摘要",
        keyVal([["原板",hash(audit.base_hash)],["原壳",hash(audit.shell_hash)],
          ["副本",hash(audit.observed_hash)]]),quote(data)),
      row(link("readback","回看改动网络"),link("proof","证据与复现")),
    ];
  };
};
