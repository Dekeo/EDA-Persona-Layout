for (const p of input.parts) {
    const changed = await eda.pcb_PrimitiveComponent.modify(p.id, p.properties);
    if (!changed) throw Error('PCB placement failed for ' + p.ref);
}
for (const h of input.holes) {
    const npth = await eda.pcb_PrimitivePad.create(12, h.ref, h.x, h.y, 0,
        ['ELLIPSE',h.diameter,h.diameter], '', ['ROUND',h.diameter], 0, 0, 0, false, 0);
    if (!npth) throw Error('Cannot create NPTH for ' + h.ref);
}
const outline = eda.pcb_MathPolygon.createPolygon(input.outline);
if (!outline || !await eda.pcb_PrimitivePolyline.create('', 11, outline, 4, true))
    throw Error('Cannot create rounded board outline');
const report = {written_tracks:[],written_vias:[],pour_layers:[],poured_regions:0,pcb_warnings:[],pcb_drc:null};
async function attempt(label, fn) {
    try { await fn(); } catch (err) { report.pcb_warnings.push(label + ': ' + String(err)); }
}
const mil = mm => mm / 0.0254;
for (const [i,t] of input.tracks.entries()) {
    await attempt('Track '+t.net, async () => {
        if (!await eda.pcb_PrimitiveLine.create(t.net,t.layer,...t.start.map(mil),...t.end.map(mil),mil(t.width))) throw Error('create failed');
        report.written_tracks.push(i);
    });
}
for (const [i,v] of input.vias.entries()) {
    await attempt('Via '+v.net, async () => {
        if (!await eda.pcb_PrimitiveVia.create(v.net,...v.center.map(mil),mil(v.drill),mil(v.diameter))) throw Error('create failed');
        report.written_vias.push(i);
    });
}
if (input.ground) {
    for (const layer of [1,2]) await attempt('Pour '+layer, async () => {
        if (!await eda.pcb_PrimitivePour.create(input.ground,layer,outline,'solid',false,input.ground+'-'+layer)) throw Error('create failed');
        report.pour_layers.push(layer);
    });
    await attempt('Rebuild copper', async () => {
        report.poured_regions = (await eda.pcb_PrimitivePour.rebuildAllCopperRegions()).length;
        if (report.poured_regions < report.pour_layers.length) throw Error('missing copper regions');
    });
}
// Apply the planned top silk only after the final copper rebuild.
report.silkscreen = {designators:[], functions:[], title:null};
const attrs = (await eda.pcb_PrimitiveAttribute.getAll()).filter(a=>a.getState_Key()==='Designator');
for (const label of input.silk) {
    const {text,ref,kind,x,y,size} = label;
    if (kind==='designator') {
        const id = input.parts.find(p=>p.ref===ref).id;
        const attr = attrs.find(a=>a.getState_ParentPrimitiveId()===id);
        if (!attr || !await eda.pcb_PrimitiveAttribute.modify(attr, {
            layer:3, x, y, keyVisible:false, valueVisible:true, fontSize:size,
            lineWidth:5, alignMode:5, rotation:0, mirror:false
        })) throw Error('Designator silk failed for '+ref);
        report.silkscreen.designators.push(ref);
    } else {
        if (!await eda.pcb_PrimitiveString.create(3,x,y,text,'default',size,5,5,0,false,0,false,false))
            throw Error('Silkscreen failed for '+text);
        if (kind==='title') report.silkscreen.title=text;
        else report.silkscreen.functions.push({ref,text});
    }
}
for (const part of input.parts) {
    if (part.properties.layer===1 && !report.silkscreen.designators.includes(part.ref))
        report.pcb_warnings.push('No safe silk position for '+part.ref);
}
await attempt('PCB DRC', async () => {
    const findings = await eda.pcb_Drc.check(true,false,true);
    if (!Array.isArray(findings)) throw Error('missing detailed result');
    report.pcb_drc = findings;
});
if (!await eda.pcb_Document.save()) throw Error('PCB save failed');
const barrier = await eda.sch_SourceDocument.waitForPersistReady({projectId:input.projectId});
if (!barrier.ok) throw Error(JSON.stringify(barrier.error));
return report;

