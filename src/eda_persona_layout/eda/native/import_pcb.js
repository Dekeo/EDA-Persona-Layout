if (!await eda.pcb_Document.importChanges(undefined, true)) throw Error('PCB importChanges failed');
let parts, entries;
for (let i=0; i<30; i++) {
    parts = await eda.pcb_PrimitiveComponent.getAll();
    entries = Object.values(JSON.parse(await eda.pcb_Net.getNetlist()).components);
    if (parts.length === input.refs.length && entries.length === input.refs.length) break;
    await new Promise(resolve => setTimeout(resolve, 200));
}
const geometries = new Map();
const output = {};
for (const part of parts) {
    const ref = part.getState_Designator();
    const fp = part.getState_Footprint();
    if (!fp?.uuid || output[ref]) throw Error('Missing footprint or duplicate ref: ' + ref);
    if (!geometries.has(fp.uuid)) {
        const geometry = await eda.lib_Footprint.getGeometry(fp.uuid, 'project');
        if (!geometry?.pads?.length) throw Error('Missing imported pads for ' + ref);
        geometries.set(fp.uuid, {bbox:geometry.fullBBox, pads:geometry.pads.map(
            ({padNumber,x,y,bbox,layerIds,holeDiameter}) => ({number:padNumber,x,y,bbox,layerIds,holeDiameter}))});
    }
    const entry = entries.find(e => e.props?.Designator === ref);
    if (!entry) throw Error('Missing PCB netlist entry for ' + ref);
    const nets = {};
    for (const [number, pin] of Object.entries(entry.pinInfoMap || {})) {
        if (pin.net) nets[number] = pin.net;
    }
    output[ref] = {id:part.getState_PrimitiveId(), footprint:fp.name, footprintUuid:fp.uuid,
                   ...geometries.get(fp.uuid),
                   model3d:part.getState_Model3D()?.uuid || null, nets};
}
return output;

