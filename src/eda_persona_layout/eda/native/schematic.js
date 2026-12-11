const components = eda.sch_PrimitiveComponent;
const wires = [];
const flags = new Map(Object.entries(input.rails));
const tips = new Map();
const blocks = [];
const unused = [];
const rails = [];
const flagEnds = [];
const directNets = new Set();
function touch(a,b,c,d) {
    return [0,1].every(i => Math.max(Math.min(a[i],b[i]),Math.min(c[i],d[i])) <=
        Math.min(Math.max(a[i],b[i]),Math.max(c[i],d[i])) + 1e-6);
}
function clear(a,b,net) {
    return !blocks.some(([lo,hi]) => touch(a,b,lo,hi)) &&
        !wires.some(w => w.net !== net && touch(a,b,[w.x,w.y],[w.endX,w.endY]));
}
function line(a,b,net) {
    if (a[0]===b[0] && a[1]===b[1]) return;
    wires.push({net,x:a[0],y:a[1],endX:b[0],endY:b[1]});
}
const ids = new Map();
for (const p of input.parts) {
    if (p.device.libraryUuid==='project') {
        const placed=await eda.sch_SourcePrimitiveComponent.add({...input.identity,
            libraryUuid:'project', name:p.catalogName, x:p.x,y:p.y,rotation:p.rotation,designator:p.ref,
            properties:{'Value':p.value,'Supplier Part':p.lcsc,'Name':p.value || p.name}});
        if (!placed.ok) throw Error(p.ref+': '+JSON.stringify(placed.error));
        ids.set(p.ref,placed.value.primitiveId);
    } else {
        const item = await components.create(p.device, p.x, p.y, undefined, p.rotation, false, true, true);
        if (!item) throw Error('Cannot place ' + p.ref);
        const id = item.getState_PrimitiveId();
        if (!await components.modify(id, {designator:p.ref, name:p.value || p.name, supplierId:p.lcsc,
                                          otherProperty:{Value:p.value}})) throw Error('Cannot label ' + p.ref);
        ids.set(p.ref,id);
    }
}
if (!(await eda.sch_Document.waitForAllDocsConsistent()).ok) throw Error('Placed symbols not ready');
for (const p of input.parts) {
    const id=ids.get(p.ref);
    const queried = await eda.sch_SourcePin.getGeometry({...input.identity,primitiveId:id});
    const pins = queried.ok && queried.value.length ? queried.value : await components.getAllPinsByPrimitiveId(id);
    blocks.push([[p.x-p.extent[0],p.y-p.extent[1]],[p.x+p.extent[0],p.y+p.extent[1]]]);
    if (pins.some(pin => !Object.hasOwn(p.terminals,pin.pinNumber))) unused.push([id,p.terminals]);
    for (const [number, terminal] of Object.entries(p.terminals)) {
        const hits = pins.filter(pin => pin.pinNumber === number);
        if (hits.length !== 1) throw Error('Unresolved pin ' + p.ref + '.' + number);
        const {x, y} = hits[0];
        const {net, dx, dy} = terminal;
        const endX = x + dx * p.stub, endY = y + dy * p.stub;
        const tip=[endX,endY];
        line([x,y],tip,net);
        if (flags.has(net)) rails.push({net,tip,dx,dy,stub:p.stub});
        else {
            if (!tips.has(net)) tips.set(net,[]);
            tips.get(net).push({tip,module:p.module,ref:p.ref});
        }
    }
}
for (const {net,tip,dx,dy,stub} of rails) {
    const sign = flags.get(net)==='Ground' ? -1 : 1;
    let end=tip;
    if (dy!==sign) {
        for (const offset of (dx ? [0,dx*stub/2,dx*stub] : [stub,-stub])) {
            const bend=[tip[0]+offset,tip[1]];
            const next=[bend[0],bend[1]+sign*Math.min(10,stub)];
            if (!clear(tip,bend,net) || !clear(bend,next,net)) continue;
            line(tip,bend,net);
            line(bend,next,net);
            end=next;
            break;
        }
    }
    flagEnds.push({net,end});
}
for (const [net,pins] of tips) {
    if (pins.length!==2 || pins[0].module!==pins[1].module || pins[0].ref===pins[1].ref) continue;
    const [a,b]=pins.map(p=>p.tip);
    if (Math.hypot(a[0]-b[0],a[1]-b[1])>300) continue;
    const mx=(a[0]+b[0])/2, my=(a[1]+b[1])/2;
    for (const bends of [[[a[0],b[1]]],[[b[0],a[1]]],[[mx,a[1]],[mx,b[1]]],[[a[0],my],[b[0],my]]]) {
        const points=[a,...bends,b];
        if (!points.slice(1).every((q,i)=>clear(points[i],q,net))) continue;
        for (let i=1;i<points.length;i++) line(points[i-1],points[i],net);
        directNets.add(net);
        break;
    }
}
// Create each connected wire group once, so one name (or a flag) identifies it.
const pending = new Set(wires);
for (const first of pending) {
    const group = [first];
    pending.delete(first);
    const vertices = new Set();
    for (const w of group) {
        vertices.add([w.x,w.y].join());
        vertices.add([w.endX,w.endY].join());
        for (const candidate of pending) {
            if (candidate.net!==first.net) continue;
            if (!vertices.has([candidate.x,candidate.y].join()) &&
                !vertices.has([candidate.endX,candidate.endY].join())) continue;
            pending.delete(candidate);
            group.push(candidate);
        }
    }
    const segments = group.map(w=>[w.x,w.y,w.endX,w.endY]);
    if (!await eda.sch_PrimitiveWire.create(segments,flags.has(first.net) ? undefined : first.net))
        throw Error('Cannot wire '+first.net);
}
for (const {net,end} of flagEnds) {
    const name=input.flagDevices[flags.get(net)];
    const at={...input.identity,x:end[0],y:end[1],rotation:0};
    const flag=name ? await eda.sch_SourcePrimitiveComponent.add({...at,libraryUuid:'project',name,
        properties:{'Global Net Name':net,'Name':net}}) :
        await eda.sch_SourcePrimitiveComponent.addNetFlag({...at,type:flags.get(net),net});
    if (!flag.ok) throw Error('Cannot flag '+net+': '+JSON.stringify(flag.error));
    if (name) {
        const hidden=await eda.sch_SourcePrimitiveComponent.updateAttribute({...input.identity,
            primitiveId:flag.value.primitiveId,key:'Designator',keyVisible:false,valueVisible:false});
        if (!hidden.ok) throw Error('Cannot hide flag designator: '+JSON.stringify(hidden.error));
    }
}
if (!(await eda.sch_Document.waitForAllDocsConsistent()).ok) throw Error('Net flags not ready');
for (const hole of input.mechanical) {
    if (!await eda.sch_PrimitiveText.create(hole.x-12,hole.y,hole.label,0,null,null,7))
        throw Error('Cannot annotate '+hole.label);
}
for (const box of input.boxes) {
    if (!await eda.sch_PrimitiveRectangle.create(box.x, box.y, box.w, box.h, 0, 0, '#628783',
                                                 null, 1, 1)) throw Error('Cannot draw module');
    for (const [index, label] of [box.name, box.note].entries()) {
        if (label && !await eda.sch_PrimitiveText.create(box.x+5, index ? box.y-box.h+4 : box.y-12, label, 0,
                                                        null, null, index ? 6 : 9))
            throw Error('Cannot label module '+label);
    }
}
if (!(await eda.sch_Document.waitForAllDocsConsistent()).ok) throw Error('Schematic not ready');
let ncPins=0;
for (const [id,terminals] of unused) {
    const options = {...input.identity,primitiveId:id};
    const geometry = await eda.sch_SourcePin.getGeometry(options);
    if (!geometry.ok) throw Error(JSON.stringify(geometry.error));
    for (const pin of geometry.value) {
        if (Object.hasOwn(terminals,pin.pinNumber)) continue;
        const nc=await eda.sch_SourcePin.setNoConnect({...options,pinId:pin.pinId,noConnect:true});
        if (!nc.ok) throw Error(JSON.stringify(nc.error));
        ncPins++;
    }
}
if (ncPins && !(await eda.sch_Document.waitForAllDocsConsistent()).ok) throw Error('NC updates not ready');
const erc = await eda.sch_Drc.check(true, false, true);
if (!Array.isArray(erc)) throw Error('Missing ERC result');
if (!await eda.sch_Document.save()) throw Error('Schematic save failed');
return {erc, wires, direct_links:directNets.size, nc_pins:ncPins};

