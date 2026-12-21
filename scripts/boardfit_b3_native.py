"""Save only an isolated B3 copy. Reopen in a second offline session and compare evidence."""

import argparse
import json
import os
from pathlib import Path

from eda_persona_layout.boardfit.cases import example_folder
from eda_persona_layout.boardfit.native_check import SCRIPT, _documents, _stage, summarize
from eda_persona_layout.boardfit.store import (
    file_hash,
    local_path,
    project_files,
    project_hash,
    verify_project,
    verify_readback,
)
from eda_persona_layout.boardfit.verification import official, read_verified, save
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.offline_session import inspection_session, offline_desktop
from eda_persona_layout.eda.port_exchange import read_identity

SAVE_JS = """
function guard() {
  if (!eda.sys_Environment.isClient() || !eda.sys_Environment.isOfflineMode() ||
      eda.sys_Environment.isHalfOfflineMode()) throw Error('Offline desktop required');
}
async function activate(id) {
  guard();
  const tab = await eda.dmt_EditorControl.openDocument(id);
  if (!tab || !await eda.dmt_EditorControl.activateDocument(tab) ||
      !await eda.dmt_EditorControl.waitForDocumentReady(tab)) throw Error('Document not ready');
  guard();
}
await activate(input.sheet);
if (!(await eda.sch_Document.waitForAllDocsConsistent()).ok) throw Error('Sheet not ready');
const sheet = await eda.sch_Document.save();
await activate(input.pcb);
const board = await eda.pcb_Document.save();
guard();
return {sheet,board};
"""


def inspect_copy(project, root, ref="J1", *, edition="auto"):
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1":
        raise ValueError("只在离线开关打开后运行")
    client, version = offline_desktop(edition)
    source = Eprj3IO.project_root(local_path(project))
    fingerprint = project_hash(source)
    name = source.name + ".eprj3"
    copy = root / "copy" / source.name
    before = _stage(source, fingerprint, copy)
    original = json.loads((source / name).read_bytes())
    args = {**_documents(original), "connector": ref}
    design, _ = read_verified(copy)
    verify_readback(design, before)
    model = read_identity(design, ref)["PCB"]["manufacturer_part"]
    if not model:
        raise ValueError("仅适用于已换型且有明确型号的示例")
    script = SCRIPT.read_text(encoding="utf8")
    report = {
        "model": model,
        "bridge": version,
        "source_hash": fingerprint,
        "script_sha256": file_hash(SCRIPT),
        "before": before,
        "sessions": [],
    }
    for label in ("save", "reopen"):
        result = {"stage": label, "closed": False}
        report["sessions"].append(result)
        with inspection_session(client, copy / name) as editor:
            raw = editor.invoke(script, args, timeout=120)
            if label == "save":
                result["saved"] = editor.invoke(SAVE_JS, args, timeout=100)
        result["closed"] = True
        save(root / (label + ".json"), raw)
        result["native"] = summarize(raw, design)
        result["properties"] = raw.get("connector")
        expected = {"ref": ref, "value": model, "manufacturer_part": model}
        result["model_match"] = result["properties"] == [expected, expected]
        files = project_files(copy)
        result["after"] = files
        result["format"] = official(copy)
        result["streams_and_attachments_equal"] = {**files, name: before[name]} == before
        result["index_values_equal"] = json.loads((copy / name).read_bytes()) == original
        actual, _ = read_verified(copy)
        verify_readback(actual, files)
        result["identity_equal"] = read_identity(actual, ref) == read_identity(design, ref)
        result["passed"] = all(
            (
                result["native"]["passed"],
                result["model_match"],
                result["streams_and_attachments_equal"],
                result["index_values_equal"],
                result["identity_equal"],
                label != "save" or result["saved"] == {"sheet": True, "board": True},
                len(result["format"]) == 2
                and all(f["status"] == "passed" for f in result["format"]),
            )
        )
        verify_project(source, fingerprint)
        save(root / "native.json", report)
    report["passed"] = all(s["passed"] for s in report["sessions"])
    save(root / "native.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = example_folder(args.out)
    result = inspect_copy(args.project, root)
    print(root, result["model"], result["passed"])
    for s in result["sessions"]:
        print(s["stage"], s["properties"], s["native"])
    raise SystemExit(0 if result["passed"] else 1)
