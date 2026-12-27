/* File-only playback. Each switch combination was evaluated from the original
 * board by both text and controls. Selecting a switch never asks for a plan. */
window.BoardFitProtection = ctx => {
  "use strict";
  const {report,draw,el,div,p,small,bold,tag,chip,btn,group,toggle,link,row,head,
    keyVal,table,figure,split,details,note,hash,redraw,num,signed} = ctx;
  const data = report.protection;
  const keys = Object.keys(data.reference);
  let locked = new Set(["VBUS"]), key = "shift", pick = 0;
  const names = list => list.length ? list.join("、") : "无";
  const choose = item => {key = item; pick = 0; redraw();};
  const reset = list => {locked = new Set(list); choose(key);};

  function settings(result) {
    return div("scope-panel",
      div("line",group("额外保护的直连网络",data.direct.map(net =>
        toggle("protect-"+net,net,locked.has(net),()=>{
          if (locked.has(net)) locked.delete(net); else locked.add(net);
          choose(key);
        }))),
      row(btn("protect-none","清除额外保护",()=>reset([]),"quiet"),
        btn("protect-all","全保护",()=>reset(data.direct),"quiet"))),
      div("scope-meta",div("",bold("另保护 "),names(result.protected)),
        div("",bold("始终保护 "),data.always_protected.length+" 个非直连网络"),
        el("span",{id:"protection-summary","aria-live":"polite"},"可试改 "+
          result.eligible.length+" 款 · 文字和控件一致")));
  }

  function illustration(facts,rec,conflicts) {
    const held = conflicts.length>0, proof = data.evidence[key];
    const a = rec.audit, saved = a.necessary_changes;
    if (!facts.needs.length) return figure("原位  /  "+rec.model,
      draw.face(a.old_measured,a.measured),[["cut","固定孔"],["old","原件"],["part",rec.model]],
      "此方案没有平移。保存后的副本保留了所有网络，额外保护不影响它。");
    const pairs = held ? proof.gaps.filter(r => conflicts.includes(r.current.net)) :
      saved.required.flatMap(r=>r.spacing);
    const pair = pairs[pick] || pairs[0];
    const heading = held ? "冻结铜线 · 比较焊盘位置" : "同一位置 · 比较改线前后";
    const labels = held ? [["old","原位"],["fault","试摆"],["limit","异网焊盘"]] :
      [["fault","放回旧线"],["old","读回新线"],["limit","异网焊盘"]];
    const chart = draw.compareGap(held ? proof : rec,pair,held);
    const note = held ? "两边均使用原铜线。右图只移动接口，净距低于要求 " +
      num(pair.shortfall_mm) + " mm。负值表示重叠。" :
      "两边的接口位置相同。左图保留旧线，右图为原先保存的合成副本。此组合重算的改网集合与该副本一致。";
    return figure(heading,chart,labels,note,
      group("查看净距",pairs.map(({prior},i)=>toggle("protect-gap-"+i,
        prior.net+" · "+prior.pad,i===pick,()=>{pick=i;redraw();}))));
  }

  return function page() {
    const mask = data.direct.reduce((v,n,i)=>v+(locked.has(n)?2**i:0),0);
    const result = data.rows.find(r => r.mask===mask);
    const facts = data.reference[key], item = result.items[key], rec = report.reviews[key];
    const conflicts = item.collisions, held = conflicts.length>0;
    const broken = facts.disconnected.filter(n=>conflicts.includes(n));
    const m = facts.delta_mm, stats = data.stats;
    const selection = div({class:"protection-compare",role:"group","aria-label":"切换合成候选"},
      keys.map(k=>{
        const r = result.items[k], bad = r.collisions.length;
        return toggle("protect-card-"+k,[bold(data.models[k]),tag(r.status),
          small(bad ? "触碰保护网 · "+names(r.collisions) : "需改网 · "+names(r.changed_nets))],k===key,()=>choose(k));
      }));
    const explanation = el("section",{id:"protect-verdict",class:"verdict"},
      div("line",tag(item.status),chip(rec.model,"fixture")),
      el("h2","",held?"必要改网碰到保护范围":facts.needs.length?"可保留指定铜线":"所有铜线都能保留"),
      keyVal([
        ["沿边位移 Y",signed(m[1])+" mm"],["净距要求",num(facts.limit_mm)+" mm"],
        ["此位置必须改",names(facts.needs)],["保护网冲突",bold(names(conflicts))],
        ["其中旧线失连",names(broken)],
        ["本次试布结果",held?"已拦截，未生成计划":names(item.changed_nets)+" · 无关网未动"],
      ]),
      p(held?"拒绝当前摆位。可以改看其他候选，原壳和已保护的铜线保持不动。" :
        "表示在此位置可按要求试改合成件。文件页只展示预先复算的组合，未另存新工程。","hint"),
      held && btn("protect-alternative","查看可选的 "+data.models[result.eligible[0]],
        ()=>choose(result.eligible[0]),"primary full"));
    return [
      head("哪条线一锁，就不能这样换？",
        "点选要额外保护的网络。逐一切换三款合成件，检查开孔对中后，哪些焊盘碰到旧线。",
        link("choose","返回默认比选")),
      settings(result),selection,
      div({id:"protection-plot","data-mask":mask,"data-key":key},split(illustration(facts,rec,conflicts),explanation)),
      note("共 "+stats.masks+" 种保护组合 × "+Object.keys(result.items).length+
        " 款合成件。"+stats.denied_previews+" 次因保护条件新增的拒绝均未生成计划。其余四款仍有缺项或冲突。"),
      details("protect-details","本组依据与全部候选",
        p(result.text),p(data.scope,"hint"),
        table(["合成件","当前判定","与必须改动的交集","实际试算改网"],
          Object.entries(result.items).map(([k,value])=>[data.models[k],tag(value.status),
            names(value.collisions),value.changed_nets?names(value.changed_nets):"—"]),"本组逐款实测"),
        keyVal([["始终保护",names(data.always_protected)],["原工程",hash(data.source_hash)],
          ["原壳",hash(data.shell_hash)],["文字比选",hash(result.text_digest)],["控件比选",hash(result.review_digest)],
          ["默认条件副本",hash(facts.observed_hash)]])),
      row(link("choose","默认比选"),link("readback","默认条件回读"),link("proof","打开原始数据")),
    ];
  };
};
