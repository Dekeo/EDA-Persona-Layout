const outline = eda.pcb_MathPolygon.createPolygon(input.outline);
if (input.replace) {
    // This document is a new private board. The editor merges collinear lines and
    // can change their IDs, so individual create() IDs cannot reliably rip them up.
    if (!await eda.pcb_Document.clearRouting('all')) throw Error('Cannot rip up prior pass');
    for (const layer of [1,2]) {
        if ((await eda.pcb_PrimitiveLine.getAll(undefined,layer)).length)
            throw Error('Prior copper tracks remain after rip-up');
    }
} else {
    for (const p of input.parts) {
        const changed = await eda.pcb_PrimitiveComponent.modify(p.id, p.properties);
        if (!changed) throw Error('PCB placement failed for ' + p.ref);
    }
    for (const h of input.holes) {
        const npth = await eda.pcb_PrimitivePad.create(12, h.ref, h.x, h.y, 0,
            ['ELLIPSE',h.diameter,h.diameter], '', ['ROUND',h.diameter], 0, 0, 0, false, 0);
        if (!npth) throw Error('Cannot create NPTH for ' + h.ref);
    }
    if (!outline || !await eda.pcb_PrimitivePolyline.create('', 11, outline, 4, true))
        throw Error('Cannot create rounded board outline');
}
const report = {written_tracks:[],written_vias:[],pour_layers:[],poured_regions:0,pcb_warnings:[],pcb_drc:null};
async function attempt(label, fn) {
    try { await fn(); } catch (err) { report.pcb_warnings.push(label + ': ' + String(err)); }
}
const mil = mm => mm / 0.0254;
for (const [i,t] of input.tracks.entries()) {
    await attempt('Track '+t.net, async () => {
        const obj=await eda.pcb_PrimitiveLine.create(t.net,t.layer,...t.start.map(mil),...t.end.map(mil),mil(t.width));
        if (!obj) throw Error('create failed');
        report.written_tracks.push(i);
    });
}
for (const [i,v] of input.vias.entries()) {
    await attempt('Via '+v.net, async () => {
        const obj=await eda.pcb_PrimitiveVia.create(v.net,...v.center.map(mil),mil(v.drill),mil(v.diameter));
        if (!obj) throw Error('create failed');
        report.written_vias.push(i);
    });
}
if (input.ground) {
    if (input.replace) report.pour_layers = input.replace.layers;
    else for (const layer of [1,2]) await attempt('Pour '+layer, async () => {
        if (!await eda.pcb_PrimitivePour.create(input.ground,layer,outline,'solid',false,input.ground+'-'+layer)) throw Error('create failed');
        report.pour_layers.push(layer);
    });
    await attempt('Rebuild copper', async () => {
        report.poured_regions = (await eda.pcb_PrimitivePour.rebuildAllCopperRegions()).length;
        if (report.poured_regions < report.pour_layers.length) throw Error('missing copper regions');
    });
}
await attempt('Ratlines', async () => {
    // A fresh import can still report the pre-pour ratlines (including zero-length
    // track/via junctions). Trigger calculation and wait for the updated page.
    await eda.pcb_Document.startCalculatingRatline();
    let page;
    for (let i=0;i<8;i++) {
        await new Promise(resolve=>setTimeout(resolve,250));
        page=await eda.pcb_Document.getRatlines();
        if (!page.items.length) break;
    }
    report.ratline_count=page.total ?? page.items.length;
    report.ratlines=page.items;
});
await attempt('PCB DRC', async () => {
    const findings = await eda.pcb_Drc.check(true,false,true);
    if (!Array.isArray(findings)) throw Error('missing detailed result');
    report.pcb_drc = findings;
});
return report;
