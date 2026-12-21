// Read-only measurements in a private desktop session. No library or cloud lookups.
const offline = () => eda.sys_Environment.isClient() &&
  eda.sys_Environment.isOfflineMode() && !eda.sys_Environment.isHalfOfflineMode();
const requireOffline = () => { if (!offline()) throw Error("Not an offline client"); };
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function activate(id) {
  requireOffline();
  for (let pass = 0; pass < 60; ++pass) {
    if (await eda.dmt_Project.getReadyState() === "ready" &&
        await eda.dmt_Project.waitForReady(undefined, 3000)) {
      const tab = await eda.dmt_EditorControl.openDocument(id);
      if (tab && await eda.dmt_EditorControl.activateDocument(tab) &&
          await eda.dmt_EditorControl.waitForDocumentReady(tab)) return;
    }
    await sleep(300);
  }
  throw Error("Document not ready");
}
function connections(raw) {
  // Protel2 lists each net in (...) with reference-pin in the first column.
  const pins = [];
  let group = null;
  for (const line of raw.split(/\r?\n/).map(x => x.trim()).filter(Boolean)) {
    if (line === "(" && group === null) group = "";
    else if (line === ")" && group) group = null;
    else if (group === "") group = line;
    else if (group !== null) pins.push([line.split(/\s+/)[0], group]);
  }
  if (group !== null) throw Error("Incomplete netlist");
  return pins;
}
// Protel2 carries connected pins. The editor also matches the channel of
// unconnected instances (notably mounting holes) when comparing documents.
const connector = [];
function readChannels(raw) {
  const full = typeof raw === "string" ? JSON.parse(raw) : raw;
  if (input.connector) {
    const matches = Object.values(full.components).filter(({props}) =>
      props.Designator === input.connector);
    if (matches.length !== 1) throw Error("Connector link is not unique");
    const {props} = matches[0];
    connector.push({ref: props.Designator, value: props.Value ?? "",
      manufacturer_part: props["Manufacturer Part"] ?? ""});
  }
  return Object.values(full.components).map(({props}) => [
    props.Designator, props["Channel ID"] ?? ""
  ]);
}
requireOffline();
await activate(input.sheet);
if (!(await eda.sch_Document.waitForAllDocsConsistent()).ok) throw Error("Sheet not ready");
const erc = {
  details: await eda.sch_Drc.check(true, false, true),
  passed: await eda.sch_Drc.check(true, false, false)
};
const overlaps = await eda.sch_Document.checkComponentOverlaps();
const sheet = connections(await eda.sch_Netlist.getNetlist("Protel2"));
const channels = {sheet: readChannels(await eda.sch_Netlist.getNetlist("JLCEDA"))};
await activate(input.pcb);
const board = connections(await eda.pcb_Net.getNetlist("Protel2"));
channels.board = readChannels(await eda.pcb_Net.getNetlist("JLCEDA"));
const parts = (await eda.pcb_PrimitiveComponent.getAll()).map(c => ({
  ref: c.getState_Designator(), x: c.getState_X(), y: c.getState_Y(),
  angle: c.getState_Rotation(), layer: c.getState_Layer(),
  pads: c.getState_Pads().map(p => [p.padNumber, p.net])
}));
const lengths = [];
for (const net of (await eda.pcb_Net.getAllNetsName()).filter(Boolean))
  lengths.push([net, await eda.pcb_Net.getNetLength(net)]);
await eda.pcb_Document.startCalculatingRatline();
async function ratlines() {
  const status = await eda.pcb_Document.getCalculatingRatlineStatus();
  const value = await eda.pcb_Document.getRatlines({limit: 100});
  return {status, count: value.total, nets: value.items.map(p => p.net), more: value.hasMore};
}
await sleep(650);
const before = await ratlines();
const drc = await eda.pcb_Drc.checkDetailed({includeGroups: true});
const passed = await eda.pcb_Drc.check(true, false, false);
await sleep(350);
const after = await ratlines();
requireOffline();
return {
  offline: true, version: eda.sys_Environment.getEditorCurrentVersion(),
  erc, overlaps, sheet, board, channels, parts, lengths, drc, passed, before, after,
  ...(input.connector ? {connector} : {})
};
