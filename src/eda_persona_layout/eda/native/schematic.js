const components = eda.sch_PrimitiveComponent;
const wires = [];
const flags = new Map(Object.entries(input.rails));
for (const p of input.parts) {
    const item = await components.create(p.device, p.x, p.y, undefined, p.rotation, false, true, true);
    if (!item) throw Error('Cannot place ' + p.ref);
    const id = item.getState_PrimitiveId();
    if (!await components.modify(id, {designator:p.ref, name:p.name, supplierId:p.lcsc,
                                      otherProperty:{Value:p.value}})) throw Error('Cannot label ' + p.ref);
    const pins = await components.getAllPinsByPrimitiveId(id);
    for (const [number, terminal] of Object.entries(p.terminals)) {
        const hits = pins.filter(pin => pin.pinNumber === number);
        if (hits.length !== 1) throw Error('Unresolved pin ' + p.ref + '.' + number);
        const {x, y} = hits[0];
        const {net, dx, dy} = terminal;
        const endX = x + dx * p.stub, endY = y + dy * p.stub;
        if (!await eda.sch_PrimitiveWire.create([x, y, endX, endY], net))
            throw Error('Wire creation failed for ' + p.ref + '.' + number);
        if (flags.has(net) && !await components.createNetFlag(flags.get(net), net, endX, endY, 0))
            throw Error('Cannot create net flag for ' + net);
        wires.push({net, x, y, endX, endY});
    }
}
for (const box of input.boxes) {
    if (!await eda.sch_PrimitiveRectangle.create(box.x, box.y, box.w, box.h, 0, 0, '#628783',
                                                 null, 1, 1)) throw Error('Cannot draw module');
    for (const [index, label] of [box.name, box.note].entries()) {
        if (label && !await eda.sch_PrimitiveText.create(box.x+5, box.y-12-index*12, label, 0,
                                                        null, null, index ? 6 : 9))
            throw Error('Cannot label module');
    }
}
if (!(await eda.sch_Document.waitForAllDocsConsistent()).ok) throw Error('Schematic not ready');
const erc = await eda.sch_Drc.check(true, false, true);
if (!Array.isArray(erc)) throw Error('Missing ERC result');
if (!await eda.sch_Document.save()) throw Error('Schematic save failed');
return {erc, wires};

