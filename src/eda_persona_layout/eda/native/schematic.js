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
    if (![a,b].every(([x,y])=>x>=10 && x<=1160 && y>=10 && y<=815 && (x<465 || y>190)))
        throw Error('Wire outside A4 drawing area: '+net);
    wires.push({net,x:a[0],y:a[1],endX:b[0],endY:b[1]});
}
const ids = new Map();
for (const p of input.parts) {
    if (p.device.libraryUuid==='project') {
        const placed=await eda.sch_SourcePrimitiveComponent.add({...input.identity,
            libraryUuid:'project', name:p.catalogName, x:p.x,y:p.y,rotation:p.rotation,designator:p.ref,
            properties:{...p.catalogProperties,'Supplier Part':p.lcsc}});
        if (!placed.ok) throw Error(p.ref+': '+JSON.stringify(placed.error));
        ids.set(p.ref,placed.value.primitiveId);
    } else {
        const item = await components.create(p.device, p.x, p.y, undefined, p.rotation, false, true, true);
        if (!item) throw Error('Cannot place ' + p.ref);
        const id = item.getState_PrimitiveId();
        // Keep the supplier's canonical Value (including Ω) and Name expression.
        // Functional names and the requested value remain in the domain model.
        if (!await components.modify(id, {designator:p.ref, supplierId:p.lcsc}))
            throw Error('Cannot label ' + p.ref);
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
        if (flags.has(net)) rails.push({net,tip,dx,dy,stub:p.stub,ref:p.ref});
        else {
            if (!tips.has(net)) tips.set(net,[]);
            tips.get(net).push({tip,module:p.module,ref:p.ref});
        }
    }
}
// Join adjacent, collinear power stubs on one symbol before placing a single flag.
const branches = [];
for (const pin of rails) {
    const {ref,net,tip,dx,dy}=pin;
    const axis=dx ? 1 : 0;
    const neighbor=branches.find(p=>p.ref===ref && p.net===net && p.dx===dx && p.dy===dy &&
        p.tip[1-axis]===tip[1-axis] && Math.abs(p.tip[axis]-tip[axis])<=35 && clear(p.tip,tip,net));
    if (neighbor) line(neighbor.tip,tip,net);
    else branches.push(pin);
}
for (const {net,tip,dx,dy,stub} of branches) {
    const sign = flags.get(net)==='Ground' ? -1 : 1;
    const half=Math.max(12,net.length*4);
    // Never fold a vertical stub 180° back onto itself when pin direction opposes flag direction.
    const offsets=dx ? [0,dx*35,dx*25,dx*15,dx*10] :
        (dy===sign ? [0,15,-15,30,-30] : [15,-15,25,-25,35,-35]);
    let choice;
    for (const offset of offsets) {
        const bend=[tip[0]+offset,tip[1]];
        const next=[bend[0],bend[1]+(dy===sign ? 0 : sign*Math.min(10,stub))];
        const [x,y]=next;
        if (x-half<10 || x+half>1160 || y<40 || y>785 || (x+half>=465 && y<=220)) continue;
        if (!clear(tip,bend,net) || !clear(bend,next,net)) continue;
        const collision=flagEnds.some(f=>Math.abs(x-f.end[0])<half+f.half+3 &&
            Math.abs(y+sign*13-f.end[1]-f.sign*13)<28);
        if (!choice || !collision) choice={bend,next};
        if (!collision) break;
    }
    // Opposing power/ground flags one pitch apart may have no free vertical elbow.
    // The already connected horizontal stub remains a valid attachment point.
    if (!choice && tip[0]-half>=10 && tip[0]+half<=1160 && tip[1]>=40 && tip[1]<=785 &&
        (tip[0]+half<465 || tip[1]>220)) choice={bend:tip,next:tip};
    if (!choice) throw Error('No safe A4 power flag for '+net+' at '+tip);
    line(tip,choice.bend,net);
    line(choice.bend,choice.next,net);
    flagEnds.push({net,end:choice.next,half,sign});
}
// Two legal endpoints can be an odd number of 5-unit grid steps apart.
// Snap only the intermediate bend, never the library pin or its stub.
const midpoint=(a,b)=>5*Math.round((a+b)/10);
for (const [net,pins] of tips) {
    if (pins.length!==2 || pins[0].module!==pins[1].module || pins[0].ref===pins[1].ref) continue;
    const [a,b]=pins.map(p=>p.tip);
    if (Math.hypot(a[0]-b[0],a[1]-b[1])>300) continue;
    const mx=midpoint(a[0],b[0]), my=midpoint(a[1],b[1]);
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

