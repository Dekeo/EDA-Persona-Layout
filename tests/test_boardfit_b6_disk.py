"""Read native numbers independently, including digits invisible to binary floats."""

import json
import re
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from shutil import copytree

import pytest

from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.b5_review import fixture_pair
from eda_persona_layout.boardfit.port_audit import audit_replacement
from eda_persona_layout.boardfit.replacement import verify_exchange
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.eda.eprj3 import Eprj3IO

MIL = Decimal("0.0254")


def native_pcb(project):
    lines = next(Path(project).rglob("*.epcb2")).read_text(encoding="utf-8-sig").split("\n")
    decoder = json.JSONDecoder(parse_float=Decimal)
    entries, refs = {}, {}
    kind = unit = None
    for i, line in enumerate(lines):
        if not line:
            continue
        header, end = decoder.raw_decode(line)
        if line[end:] == "|||":
            continue
        body = decoder.decode(line[end + 2 : -1])
        if header["type"] == "DOCHEAD":
            entries, refs = {}, {}
            kind = body["docType"]
        elif kind != "PCB":
            continue
        elif header["type"] == "CANVAS":
            unit = body.get("unit")
        elif header["type"] == "COMPONENT":
            entries[header["id"]] = (i, body)
        elif header["type"] == "ATTR" and body.get("key") == "Designator":
            refs[body["value"]] = body["parentId"]
    assert kind == "PCB" and unit == "mil"
    return {ref: entries[uid] for ref, uid in refs.items()}


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    with format_edition(None):
        yield make_original(tmp_path_factory.mktemp("raw-positions"))


@pytest.fixture(scope="module", params=["0", "0.320", "0.330", "0.350"])
def saved(request, original, tmp_path_factory):
    cap = request.param
    key = "direct" if cap == "0" else "shift"
    studio = Studio(tmp_path_factory.mktemp("bounded"))
    with format_edition(None):
        draft = studio.open_project(*original)
        plan = studio.plan_replacement(
            draft,
            f"允许更换J1，位移上限{cap}毫米",
            ref="J1",
            **fixture_pair(key),
            approve_scope=True,
        )
        run = studio.confirm(plan["id"], approval_digest=plan["approval_digest"])
        folder = studio.root / run["id"]
        yield draft, plan, folder, Path(run["candidates"]["local"]["project"]), Decimal(cap)
        assert draft.source_hash == project_hash(draft.source)


def test_mil_written_distance_never_exceeds_approval(saved):
    draft, plan, root, path, cap = saved
    left, right = (native_pcb(p)["J1"][1] for p in (draft.source, path))
    dx, dy = ((right[k] - left[k]) * MIL for k in ("x", "y"))
    assert dx == 0 and -cap <= dy <= 0
    assert abs(dy + cap) < Decimal("1e-13")
    result = audit_replacement(root)
    assert result["passed"]
    raw = result["pcb_displacement"]
    assert raw["unit"] == "mil" and Decimal(raw["mm_per_mil"]) == MIL
    assert Decimal(raw["dx_mm"]) == dx and Decimal(raw["dy_mm"]) == dy
    assert Fraction(raw["squared_mm2"]) == Fraction(dx) ** 2 + Fraction(dy) ** 2
    assert raw["unchanged_other_components"] == 23
    assert raw["destination"] == plan["replacement"]["authorization"]["pcb"]["destination"]


def change_number(path, ref, key, new):
    pcb = next(path.rglob("*.epcb2"))
    lines = pcb.read_bytes().decode().split("\n")
    index, part = native_pcb(path)[ref]
    previous = part[key]
    line, count = re.subn(
        rf'("{key}":)[-+0-9.eE]+', lambda m: m[1] + str(new(previous)), lines[index], count=1
    )
    assert count == 1 and line != lines[index]
    lines[index] = line
    pcb.write_bytes("\n".join(lines).encode())


def test_same_imported_pose_can_hide_an_over_limit_native_number(saved, tmp_path):
    draft, plan, root, project, cap = saved
    copy = copytree(project, tmp_path / project.name)
    origin = native_pcb(draft.source)["J1"][1]["y"]
    change_number(copy, "J1", "y", lambda _: origin - (cap + Decimal("1e-20")) / MIL)
    dy = (native_pcb(copy)["J1"][1]["y"] - origin) * MIL
    assert abs(dy) > cap
    actual = Eprj3IO.read(copy)
    assert actual.get_component("J1").pcb_pos == Eprj3IO.read(project).get_component("J1").pcb_pos
    with pytest.raises(ValueError, match="位移上限"):
        verify_exchange(draft.design, actual, draft.spec, plan["replacement"])
    audit = audit_replacement(root, copy)
    assert not audit["passed"] and not audit["readback_passed"]
    assert any("位移上限" in issue for issue in audit["issues"])


def test_hidden_drift_of_another_part_is_detected(saved, tmp_path):
    draft, plan, root, project, _ = saved
    copy = copytree(project, tmp_path / project.name)
    change_number(copy, "R1", "x", lambda old: old + Decimal("0.00000000000000001"))
    actual = Eprj3IO.read(copy)
    assert actual.get_component("R1") == draft.design.get_component("R1")
    with pytest.raises(ValueError, match="R1|其他器件"):
        verify_exchange(draft.design, actual, draft.spec, plan["replacement"])
    assert not audit_replacement(root, copy)["readback_passed"]


def test_wrong_native_unit_is_never_measured_as_mil(saved, tmp_path):
    draft, plan, root, project, _ = saved
    copy = copytree(project, tmp_path / project.name)
    pcb = next(copy.rglob("*.epcb2"))
    frame, unit, tail = pcb.read_bytes().rpartition(b'"unit":"mil"')
    assert frame and unit and b'"type":"COMPONENT"' in tail
    pcb.write_bytes(frame + b'"unit":"mm"' + tail)
    with pytest.raises(ValueError, match="mil|单位|unit"):
        verify_exchange(draft.design, Eprj3IO.read(copy), draft.spec, plan["replacement"])
    result = audit_replacement(root, copy)
    assert not result["passed"] and not result["readback_passed"]


def test_tiny_second_axis_cannot_round_the_squared_distance_to_the_limit():
    from eda_persona_layout.boardfit.b5_authorization import travel_mm

    with pytest.raises(ValueError, match="位移上限"):
        travel_mm("J1", {"x": 0, "y": 0}, {"x": 1e-20, "y": 0.32}, 0.32)
