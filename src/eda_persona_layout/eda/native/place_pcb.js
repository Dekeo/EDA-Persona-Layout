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
if (!await eda.pcb_PrimitiveString.create(3, input.titleX, input.titleY, input.title,
                                         'default', 32, 5, 3, 0, false, 0, false, false))
    throw Error('Cannot create silkscreen title');
if (!await eda.pcb_Document.save()) throw Error('PCB save failed');
const barrier = await eda.sch_SourceDocument.waitForPersistReady({projectId:input.projectId});
if (!barrier.ok) throw Error(JSON.stringify(barrier.error));
return true;

