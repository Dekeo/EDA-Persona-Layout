const report = {pcb_warnings:[]};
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
            lineWidth:5, alignMode:5, rotation:((label.angle ?? 0) + 360) % 360, mirror:false
        })) throw Error('Designator silk failed for '+ref);
        report.silkscreen.designators.push(ref);
    } else {
        if (!await eda.pcb_PrimitiveString.create(3,x,y,text,'default',size,5,5,label.angle ?? 0,false,0,false,false))
            throw Error('Silkscreen failed for '+text);
        if (kind==='title') report.silkscreen.title=text;
        else report.silkscreen.functions.push({ref,text});
    }
}
for (const part of input.parts) {
    if (part.properties.layer===1 && !report.silkscreen.designators.includes(part.ref))
        report.pcb_warnings.push('No safe silk position for '+part.ref);
}
if (!await eda.pcb_Document.save()) throw Error('PCB save failed');
const barrier = await eda.sch_SourceDocument.waitForPersistReady({projectId:input.projectId});
if (!barrier.ok) throw Error(JSON.stringify(barrier.error));
return report;

