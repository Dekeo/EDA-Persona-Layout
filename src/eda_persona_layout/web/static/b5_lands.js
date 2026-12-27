/* Manual intake never has a writer. A repeated number adds another physical
 * row. A missing angle, size, layer or terminal stays missing throughout. */
window.BoardFitLands = ctx => {
  "use strict";
  const {el, div, p, small, chip, label, btn, row, select, figure, draw, num} = ctx;
  const {cut, bed, accent, part, old, faint} = draw.colors;
  const adequate = v => Number.isFinite(v) && Math.abs(v) <= 10000;
  const labelFor = (pad, i) => "第 " + (i+1) + " 枚 · " + (pad.number || "待编号");
  const index = {original:0,candidate:0};

  function preview(pads, pick, choose) {
    const {root,rect,text,line,circle,cross,axes} =
      draw.drawing("焊盘原局部坐标，选中"+labelFor(pads[pick],pick),502);
    const complete = p => [p.width,p.height,p.rotation_deg].every(adequate) &&
      p.width>0 && p.height>0 && p.shape==="RECT";
    const pts = pads.map((pad,i)=>({pad,i})).filter(({pad})=>adequate(pad.x)&&adequate(pad.y));
    const visible = pts.filter(({pad})=>complete(pad));
    if (!pts.length) {
      text(400,221,"还没有可以定位的焊盘",cut,28);
      text(400,275,"填写 X、Y 后显示中心。空值不会落在原点。",accent,23);
    } else {
      // Fit all rotated rectangles and the local origin without inferring a
      // missing orientation. Unknown shapes get a centre mark only.
      const span = axis => Math.max(.1, ...pts.map(({pad}) =>
        Math.abs(pad[axis]) + (complete(pad)?Math.hypot(pad.width,pad.height)/2:0)));
      const s = Math.min(322/span("x"),173/span("y"));
      const x = v=>400+v*s, y = v=>238-v*s;
      line(46,y(0),754,y(0),faint,1.4,"12 5 2 5");
      line(x(0),34,x(0),437,faint,1.4,"12 5 2 5");
      cross(400,238,7,cut);
      const hits = [];
      for (const {pad:q,i} of pts.sort((a,b)=>Number(a.i===pick)-Number(b.i===pick))) {
        const cx=x(q.x), cy=y(q.y), active=i===pick, ink = active?part:old;
        if (complete(q)) {
          const box=rect(cx-q.width*s/2,cy-q.height*s/2,q.width*s,q.height*s,
            ink,ink+(active?"50":"20"),active?3.6:2.2);
          box.setAttribute("transform","rotate("+(-q.rotation_deg%360)+" "+cx+" "+cy+")");
          box.setAttribute("data-geometry",i);
        }
        cross(cx,cy,active?8:5,ink,active?2.8:1.8);
        if(active) circle(cx,cy,15,ink,"none",2.3,"6 4");
        hits.push({i,cx,cy});
      }
      if (!adequate(pads[pick].x)||!adequate(pads[pick].y)) {
        text(400,38,"选中行缺坐标或超出示意范围",part,21);
      }
      for (const {i,cx,cy} of hits) {
        const area = circle(cx,cy,13,"none","transparent");
        area.setAttribute("data-land",i);
        area.addEventListener("click",()=>choose(i));
      }
      const bar = 10**Math.floor(Math.log10(127/s));
      const unit = bar >= .000001 ? Number(bar.toPrecision(6)) : bar.toExponential(2);
      line(737-s*bar,460,737,460,accent,3.4);
      for (const xx of [737-s*bar,737]) line(xx,453,xx,467,accent,2.3);
      text(737-s*bar/2,490,unit+" mm",accent,19);
    }
    axes(38,459);
    const q = pads[pick], point = v => adequate(v)?num(v,4):"待核";
    rect(127,446,443,44,"#406779",bed,1.1,null,4);
    text(349,476,"X "+point(q.x)+"    Y "+point(q.y),part,23,"middle",true);
    return figure("原坐标  /  "+(pick+1)+" · "+pads.length,root,[["limit","当前行"],["old","其他行"]],
      "可定位 "+pts.length+" 枚，含完整矩形 "+visible.length+
      " 枚。十字仅表中心。未模拟钻孔或镀层。");
  }

  function fieldsFor(side, shape, canEdit, controls) {
    const {input, options, feature, update} = controls;
    const pads = shape.pads, owner = div("land-entry"), menu = div("source-list");
    const response = p("","hint");
    response.setAttribute("role","status");
    const removeKey = side + "-remove", addKey = side + "-add";
    let last;
    const persist = () => {feature(); update();};
    const choose = i => {
      index[side] = i;
      paint();
      document.getElementById(side+"-physical")?.focus({preventScroll:true});
    };
    const entry = el("input",{type:"text",id:side+"-numbers",autocomplete:"off",
      placeholder:"多个脚号用逗号分隔，同号可重复", maxlength:4300});
    const undo = btn(side+"-undo","撤销删除",()=>{
      if (!last || pads.length>=128) return;
      pads.splice(last.i,0,last.removed);
      const focus = last.i;
      last = null;
      undo.disabled = true;
      response.textContent = "已恢复原行。需要重新确认封装。";
      persist();
      choose(focus);
    },"",true);
    function add() {
      const ids=entry.value.split(/[,，]/).map(s=>s.trim());
      if (ids.some(s=>!s || s.length>32) || pads.length+ids.length>128) {
        response.textContent="每个脚号需 1 至 32 个字符，不得留空。单表最多 128 枚。";
        return;
      }
      const first = pads.length;
      for(const number of ids) {
        pads.push({number,x:null,y:null,width:null,height:null,layer:null,shape:null,
          role:null,function:null,net:null,rotation_deg:null,drill_mm:null,hole:null,plated:null});
      }
      entry.value="";
      response.textContent = "新增 "+ids.length+" 枚，未填写用途、网络或尺寸。";
      undo.disabled = !last || pads.length>=128;
      persist();
      choose(first);
    }
    entry.addEventListener("keydown",e=>{
      if(e.key==="Enter" && !e.isComposing) {e.preventDefault(); add();}
    });
    if(canEdit) owner.append(div("land-pick",
      div("field",label(side+"-numbers","添加实体焊盘 · 输入脚号"),entry),
      row(btn(addKey,"加入表内",add),undo)),response);
    owner.append(menu);
    function paint() {
      if (!pads.length) {
        menu.replaceChildren(p("尚无焊盘。请按原图逐枚填写，封装原点和安装方向需另核。","hint"));
        return;
      }
      const i = Math.min(index[side],pads.length-1), pad = pads[i], id = side+"-land-"+i;
      const optionsList = pads.map((q,j)=>[String(j),labelFor(q,j)]);
      const selectId=side+"-physical";
      const picker=select(selectId,optionsList,String(i),v=>choose(Number(v)));
      const canvas = div("");
      const drawNow=()=>canvas.replaceChildren(preview(pads,i,choose));
      const updateRow=()=>{
        feature();
        picker.options[i].textContent=labelFor(pad,i);
        drawNow();
      };
      const cell=(k,title,type="length")=>input(id+"-"+k,title,pad,k,type,updateRow);
      const chooseValue=(k,title,values)=>options(id+"-"+k,title,pad,k,values,updateRow);
      const plated=id+"-plated";
      const body = canEdit ? div("field-grid",
        cell("number","脚号","text"),cell("x","中心 X"),cell("y","中心 Y"),
        cell("width","宽"),cell("height","高"),cell("rotation_deg","逆时针角 °"),
        cell("layer","层号"),chooseValue("shape","形状",[["RECT","矩形"],["OVAL","长圆"],["ELLIPSE","椭圆"]]),
        div("field",label(plated,"镀层标记"),select(plated,[["","待核"],["true","是"],["false","否"]],
          pad.plated==null?"":String(pad.plated),value=>{
            pad.plated=value===""?null:value==="true";
            updateRow(); update();
          })),
        chooseValue("hole","孔型",[["none","无孔"],["round","圆孔"],["slot","槽孔"]]),
        cell("drill_mm","孔径 mm"), chooseValue("role","用途",[["contact","触点"],["anchor","固定"]]),
        cell("function","引脚功能","literal"), cell("net","实际网络","literal")) :
        ctx.keyVal([["焊盘脚号",pad.number],["局部中心 XY",[num(pad.x,6),num(pad.y,6)].join(" / ")],
          ["尺寸",[num(pad.width,6),num(pad.height,6)].join(" × ")],
          ["旋转角 °",num(pad.rotation_deg)],["层 / 形状",(pad.layer??"待核")+" / "+(pad.shape??"待核")],
          ["孔型",({none:"无孔",round:"圆孔",slot:"槽孔"})[pad.hole]||"待核"],
          ["镀层标记",pad.plated==null?"待核":pad.plated?"是":"否"]]);
      const remove=canEdit && btn(removeKey,"移除此行",()=>{
        last={i,removed:pads.splice(i,1)[0]};
        response.textContent="已移除 "+labelFor(last.removed,i)+"，可撤销最近一次删除。";
        undo.disabled=false;
        persist();
        choose(Math.max(0,Math.min(i,pads.length-1)));
      },"quiet");
      menu.replaceChildren(div("land-pick",
        div("field",label(selectId,"实体行 · 同号分别查看"),picker),
        row(btn(side+"-prev","上一枚",()=>choose(i-1),"",i===0),
          btn(side+"-next","下一枚",()=>choose(i+1),"",i===pads.length-1),remove)),
        div("land-record",body,canvas),
        canEdit ? p("坐标、宽高和孔径用 mm。层号 1 为顶层，2 为底层。镀层标记不能代替孔型或实际网络。","hint") :
          div("line",chip("几何只读"),small("实际网络和固定脚用途在逐脚表中另列。")));
      drawNow();
    }
    paint();
    return owner;
  }
  return {fieldsFor, reset:()=>{index.original=index.candidate=0;}};
};
