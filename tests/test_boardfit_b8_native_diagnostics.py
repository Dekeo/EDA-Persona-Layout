"""Tamper with real disposable native documents, independently of their file manifest."""

import json
import shutil

import pytest
from test_boardfit_b7_generation_check import encode, payloads, rebuild_index
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate
from test_boardfit_b8_readback import _bom_damage

from eda_persona_layout.boardfit.generation_check import check_generation
from eda_persona_layout.core.revision_meta import sha256
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks

FAULTS = [
    ("pcb_role", "export", "pcb", "D1"),
    ("pcb_power", "export", "pcb", "2S"),
    ("pcb_contradiction", "export", "pcb", "电池"),
    ("pad_net", "export", "pcb", "主灯"),
    ("pad_power", "export", "pcb", "J2"),
    ("sch_role", "export", "schematic", "D2"),
    ("wire_net", "export", "schematic", "原理图"),
    ("wire_end", "export", "schematic", "原理图"),
    ("bom_lights", "export", "bom", "D1"),
    ("bom_value", "export", "bom", "5.1kΩΩ"),
    ("bom_supply", "export", "bom", "J2"),
    ("snapshot", "proposal", "logical", "D1"),
    ("contract", "materials", "contract", "需求"),
    ("attachment", "materials", "manifest", "摘要"),
    ("summary", "materials", "review", "复验"),
]


def _damage_native(file, fault):
    blocks = parse_document_blocks(file.read_text(encoding="utf-8"))
    block = blocks[-1]
    assert block.doc_type in {"PCB", "SCH_PAGE"}
    components = dict(block.active("COMPONENT"))
    attrs = list(block.active("ATTR"))
    if block.doc_type == "PCB":
        by_ref = {v["attrs"]["Designator"]: k for k, v in components.items()}
    else:
        by_ref = {v["value"]: v["parentId"] for _, v in attrs if v["key"] == "Designator"}
    names = {
        "pcb_role": ("D1", "Charge LED (red)"),
        "pcb_power": ("J2", "Protected 2S battery"),
        "pcb_contradiction": ("J2", "Protected 1S battery (two cells in series)"),
        "sch_role": ("D2", "Breathing LED (red)"),
    }
    if fault in names:
        ref, name = names[fault]
        descriptor = components[by_ref[ref]]["attrs"]
        source = json.loads(descriptor["DeviceName"])
        assert source["name"] != name
        source["name"] = name
        descriptor["DeviceName"] = json.dumps(source, ensure_ascii=False, separators=(",", ":"))
    elif fault in {"pad_net", "pad_power"}:
        ref, previous, replacement = (
            ("D1", "LEDK", "CHG") if fault == "pad_net" else ("J2", "BAT", "VBUS")
        )
        records = [
            body
            for raw, body in block.active("PAD_NET")
            if json.loads(raw)[1:3] == [by_ref[ref], "1"]
        ]
        assert len(records) == 1 and records[0]["padNet"] == previous
        records[0]["padNet"] = replacement
    elif fault in {"wire_net", "wire_end"}:
        selected = next(v for _, v in attrs if v["key"] == "NET" and v["value"] == "LEDK")
        if fault == "wire_net":
            selected["value"] = "CHG"
        else:
            link = next(
                v for _, v in block.active("LINE") if v["lineGroup"] == selected["parentId"]
            )
            link["startX"] += 3.125
            link["startY"] += 2.625
    else:
        raise ValueError(fault)
    changed = serialize_document_blocks(blocks)
    assert changed != file.read_text(encoding="utf-8")
    file.write_bytes(changed.encode())


def damage(root, fault):
    """Change only a new self-contained output. Rebuild indexes except for raw damage."""
    origin = root / "module_origin.json"
    if fault == "attachment":
        with (root / "module_bom.csv").open("ab") as f:
            f.write(b"unindexed")
        return
    if fault.startswith("bom_"):
        ref, field, value = {
            "bom_lights": ("D1", 1, "Signal diode"),
            "bom_value": ("R1", 2, "5.1kΩΩ"),
            "bom_supply": ("J2", 1, "Unprotected 1S battery"),
        }[fault]
        _bom_damage(root / "module_bom.csv", ref, field, value)
    elif fault in {"contract", "summary", "snapshot"}:
        file = (
            root
            / {
                "contract": "generation_requirements.json",
                "summary": "generation_review.json",
                "snapshot": "design_snapshot.json",
            }[fault]
        )
        record = json.loads(file.read_bytes())
        if fault == "contract":
            record["items"]["main_count"]["expected"] = 8
        elif fault == "summary":
            record["rows"][0]["actual"] = 8
        else:
            next(x for x in record["components"] if x["designator"] == "D1")["name"] = "Charge LED"
        encode(file, record)
    else:
        sheet = fault.startswith(("sch", "wire"))
        file = next(root.rglob("*.esch2" if sheet else "*.epcb2"))
        _damage_native(file, fault)
        receipt = json.loads(origin.read_bytes())
        name = file.relative_to(root).as_posix()
        assert receipt["files"][name] != sha256(file.read_bytes())
        receipt["files"][name] = sha256(file.read_bytes())
        encode(origin, receipt)
    rebuild_index(root)


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    root = tmp_path_factory.mktemp("diagnose") / "baseline"
    result, _ = generate(root, WISH, "modules")
    assert result.ok and check_generation(root, WISH)["passed"]
    return root


@pytest.mark.parametrize("fault,category,source,keyword", FAULTS)
def test_detect_which_document_diverged(original, tmp_path, fault, category, source, keyword):
    root = shutil.copytree(original, tmp_path / "copy")
    damage(root, fault)
    before = payloads(root)
    result = check_generation(root, WISH)
    assert before == payloads(root)
    assert not result["passed"], fault
    assert bool(result["checks"].get("manifest")) == (fault != "attachment")
    why = result.get("error")
    assert result.get("failure_kind") == category, why
    assert source in result["failed_sources"], why
    assert keyword in why
