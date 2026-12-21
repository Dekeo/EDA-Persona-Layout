"""B3 acceptance controls. Every mutation targets a newly created synthetic copy."""

import argparse
import json
import os
from datetime import datetime
from itertools import product
from math import cos, isclose, radians, sin
from pathlib import Path
from shutil import copytree
from types import SimpleNamespace

from eda_persona_layout.boardfit.b3_examples import B3_TEXT, _confirmed_fixture, make_original
from eda_persona_layout.boardfit.cases import example_folder
from eda_persona_layout.boardfit.port_audit import audit_replacement
from eda_persona_layout.boardfit.port_records import PortRecord
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.units import mm_to_pcb_mil
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import serialize_document_blocks
from eda_persona_layout.eda.port_exchange import instance
from eda_persona_layout.mechanical.port import Mouth, Placement, evaluate_port, solve_pose
from eda_persona_layout.placement.enclosure_handoff import SideCutoutSpec


def _ensure(test, reason):
    if not test:
        raise ValueError(reason)


def _matrix(root):
    """Independent comparison using trig, a specified face point and a Z stack."""
    spec = SimpleNamespace(
        board_size_mm=(93, 64),
        board_thickness_mm=1.6,
        wall_thickness_mm=2,
        standoff_height_mm=2.0,
        xy_fit_per_side_mm=0.2,
        max_bottom_height_mm=3.8,
        max_component_height_mm=6.0,
    )
    rows = []
    for layer, angle, u, offset, depth in product(
        ("top", "bottom"),
        (0, 90, 180, 270),
        (13.2, 25, 27.45, 34.975, 50),
        (0, 0.35, -0.35, 0.08, -0.62, 0.73, -0.02),
        (0, 0.15, -0.12),
    ):
        mirror = 1 if layer == "top" else -1
        a = radians(angle)
        nx, ny = round(-mirror * cos(a)), round(-mirror * sin(a))
        edge = {(-1, 0): "left", (1, 0): "right", (0, -1): "bottom", (0, 1): "top"}[(nx, ny)]
        z = 7.2 if layer == "top" else 2.4
        face_x = (93 if nx == 1 else 0 if nx == -1 else u) + nx * depth
        face_y = (64 if ny == 1 else 0 if ny == -1 else u) + ny * depth
        expected = [
            round(face_x + 4.45 * mirror * cos(a) + offset * sin(a), 9),
            round(face_y + 4.45 * mirror * sin(a) - offset * cos(a), 9),
        ]
        slot = SideCutoutSpec(
            designator="J1",
            edge=edge,
            center_along_edge_mm=u,
            width_mm=8.4,
            height_mm=3.6,
            z_bottom_mm=z - 1.8,
            tolerance_mm=0.4,
        )
        mouth = Mouth(6.6, 2.6, offset, 1.6, 4.45, depth, 3.2)
        q = solve_pose(slot, spec.board_size_mm, Placement(8, 17, angle, layer), mouth)
        result = evaluate_port(
            spec,
            slot,
            q,
            mouth,
            {"offset": 0.03, "reach": 0.02, "center_z": 0.04},
            center_limit=0.1,
            reference_projection=depth,
        )
        passed = (
            result["ok"]
            and result["origin_mm"] == expected
            and all(
                isclose(x, y, abs_tol=1e-8)
                for x, y in zip(result["center_mm"], [face_x, face_y, z], strict=True)
            )
            and result["along_error_mm"] == 0
        )
        rows.append(
            {
                "layer": layer,
                "angle": angle,
                "edge": edge,
                "slot": u,
                "offset": offset,
                "projection": depth,
                "expected_origin": expected,
                "measured_origin": result["origin_mm"],
                "center": result["center_mm"],
                "passed": passed,
            }
        )
    save(root / "poses.json", rows)
    _ensure(all(r["passed"] for r in rows), "独立矩阵存在位姿差异")
    picked = [
        r
        for r in rows
        if r["layer"] == "top" and r["offset"] == 0.35 and r["projection"] == 0 and r["slot"] == 25
    ]
    _ensure(picked[0]["measured_origin"][1] == 24.65, "25.00 − 0.35 的原点不正确")
    return {"checked": len(rows), "passed": sum(r["passed"] for r in rows), "example": picked}


def _patch(project, kind, fn):
    source = Eprj3IO.read(project)._eprj3_source
    fn(*instance(source.main(kind), "J1"))
    target = next(project.rglob("*.epcb2" if kind == "PCB" else "*.esch2"))
    target.write_bytes(serialize_document_blocks(source.docs[kind]).encode())


def _alter_mpn(_uid, _body, _attrs, owned):
    next(a for a in owned if a.get("key") == "Manufacturer Part")["value"] = "WRONG-SYNTHETIC-MPN"


def exercise(root):
    d = root / "evidence"
    d.mkdir()
    stable = root / "valid"
    faults = root / "faults"
    project, shell = make_original(stable / "source")
    source_hash = project_hash(project)
    studio = Studio(stable / "reviews")
    draft = studio.open_project(project, shell)
    cases = {}
    report = {
        "started": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": str(project),
        "fixture": "自动确认仅限新生成的本地合成测试副本",
        "original_hash": source_hash,
        "poses": _matrix(root),
        "cases": cases,
    }
    save(root / "controls.json", report)

    def outcome(key, ok, **extra):
        cases[key] = {
            "passed": bool(ok),
            "source_unchanged": project_hash(project) == source_hash,
            **extra,
        }
        save(root / "controls.json", report)
        _ensure(ok and cases[key]["source_unchanged"], "对照未通过 " + key)

    def assess(record, active=draft, **kw):
        return studio.plan_replacement(
            active,
            B3_TEXT,
            ref="J1",
            old=_confirmed_fixture("original"),
            new=record,
            approve_scope=kw.pop("approve_scope", True),
            **kw,
        )

    def expect(key, record, word, status="blocked", active=draft, **kw):
        p = assess(record, active, **kw)
        save(d / (key + ".json"), p)
        info = p["replacement"]
        issues = info["issues"]
        outcome(
            key,
            not p["id"] and info["outcome"] == status and any(word in i["message"] for i in issues),
            expected=status,
            actual=info["outcome"],
            issues=issues,
            plan_id=p["id"],
        )

    def shift():
        return _confirmed_fixture("shift")

    for field, bad, word in (
        ("function", "GND", "引脚功能冲突"),
        ("number", "A4", "焊盘"),
        ("width", 2.09, "焊盘 width"),
        ("shape", "OVAL", "焊盘形状"),
        ("layer", 2, "层"),
        ("drill_mm", 0.2, "钻孔"),
    ):
        r = shift()
        setattr(r.pattern.pads[0], field, bad)
        expect("pad-" + field, r, word)
    for field, bad, word in (
        ("locators", ["P1"], "定位孔"),
        ("shields", ["S1"], "屏蔽脚"),
        ("slots", ["slot-1"], "开槽"),
        ("datum", "wrong", "基准"),
        ("mount", "mid-mount", "安装方式"),
        ("face", "+X", "方向"),
    ):
        r = shift()
        setattr(r.pattern, field, bad)
        expect("pattern-" + field, r, word)
    r = shift()
    r.pattern.locators = None
    expect("unknown-locator", r, "定位孔资料缺失", "review")
    r = shift()
    r.fields["mouth_width"].unit = "mil"
    expect("unit-mismatch", r, "矛盾", "review")
    r = shift()
    r.model = "BF-613"
    expect("different-model", r, "不符", "review")
    r = shift()
    r.fields["offset"].raw = "0.35 / -0.35"
    expect("ambiguous", r, "多义", "review")
    r = shift()
    r.fields["offset"].method = "mock"
    expect("mock", r, "Mock", "review")
    r = shift()
    r.fields["offset"].raw = "0.00"
    r.fields["offset"].annotation = ""
    r.fields["offset"].region = None
    expect("unsupported-zero", r, "来源位置", "review")
    expect("unapproved", shift(), "先确认", "review", approve_scope=False)
    expect("user-lock", shift(), "用户锁定", locked=["J1"])
    expect("protected", _confirmed_fixture("reroute"), "VBUS", protected=["VBUS"])
    expect("height", _confirmed_fixture("tall"), "上沿")
    r = _confirmed_fixture("missing")
    expect("missing", r, "中心距安装面", "review")
    r.fields["center_z"].corrected = "1.60"
    r.fields["center_z"].annotation = "补测 Z / 合成测量卡"
    corrected = assess(r)
    save(d / "corrected.json", corrected)
    outcome(
        "corrected",
        bool(corrected["id"]),
        before=None,
        after=corrected["replacement"]["new"]["mm"]["center_z"],
    )
    studio.discard(corrected["id"])
    locked = copytree(project, faults / "hard-lock" / project.name)
    _patch(locked, "PCB", lambda _, body, *a: body.update(locked=True))
    locked_before = project_hash(locked)
    expect("file-lock", shift(), "工程硬锁", active=studio.open_project(locked, shell))
    _ensure(project_hash(locked) == locked_before, "硬锁副本发生改变")

    def condition(key, **opts):
        source = json.loads(shell.read_bytes())
        source["connector_checks"] = {"J1": {"evidence": "合成量测卡 " + key, **opts}}
        path = stable / (key + "-shell.json")
        save(path, source)
        return studio.open_project(project, path)

    for tol, ok in ((0.069, True), (0.070, True), (0.071, False)):
        key = f"tolerance-{tol:.3f}"
        p = assess(shift(), condition(key, tolerances_mm={"along": tol}))
        save(d / (key + ".json"), p)
        row = p["replacement"]["states"]["compensated"]["margins"]["center"]
        outcome(
            key,
            bool(p["id"]) == ok and isclose(row["remaining_mm"], 0.07 - tol, abs_tol=1e-8),
            expected_feasible=ok,
            actual=p["replacement"]["outcome"],
            margin=row,
        )
        studio.discard(p["id"])

    for key, w, h, ok in (
        ("plug-fits", 6, 2, True),
        ("plug-board", 6, 3.1, False),
        ("plug-tall", 6, 3.45, False),
        ("plug-wide", 9, 2, False),
    ):
        p = assess(shift(), condition(key, plug={"width_mm": w, "height_mm": h, "depth_mm": 6.5}))
        save(d / (key + ".json"), p)
        info = p["replacement"]
        outcome(
            key,
            bool(p["id"]) == ok and (not ok or info["plug"]["plug_clearance_verified"]),
            status=info["outcome"],
            sweep=info.get("plug"),
            issues=info["issues"],
        )
        studio.discard(p["id"])

    for kind in ("dimension", "shell", "baseline", "drawing"):
        folder = faults / ("changed-" + kind)
        baseline = copytree(project, folder / project.name)
        enclosure = folder / "shell.json"
        enclosure.write_bytes(shell.read_bytes())
        record = shift()
        card = folder / "record.json"
        image = folder / "source.png"
        kwargs = {}
        if kind == "drawing":
            from eda_persona_layout.boardfit.b3_examples import DEMO
            from eda_persona_layout.boardfit.port_drawing import drawing_pdf
            from eda_persona_layout.boardfit.port_records import Source
            from eda_persona_layout.boardfit.source_page import SourcePage

            page = SourcePage.decode("synthetic.pdf", drawing_pdf(DEMO["shift"]))
            image.write_bytes(page.image)
            record.source = Source(
                name=image.name,
                page=1,
                kind="drawing",
                sha256=page.image_hash,
                image_sha256=page.image_hash,
            )
            kwargs["new_page"] = image
        save(card, record.model_dump())
        p = assess(card, studio.open_project(baseline, enclosure), **kwargs)
        target = {
            "dimension": card,
            "shell": enclosure,
            "baseline": baseline / (baseline.name + ".eprj3"),
            "drawing": image,
        }[kind]
        target.write_bytes(target.read_bytes() + b" ")
        try:
            studio.confirm(p["id"], approval_digest=p["approval_digest"])
        except StalePlan as exc:
            outcome("changed-" + kind, not (studio.root / p["id"]).exists(), reason=str(exc))
        else:
            raise ValueError("输入已变却通过写入 " + kind)

    p = assess(shift())
    run = studio.confirm(p["id"], approval_digest=p["approval_digest"])
    review = studio.root / p["id"]
    candidate = Path(run["candidates"]["local"]["project"])
    passed = audit_replacement(review)
    save(d / "untouched.json", passed)
    outcome("untouched", passed["passed"], center=passed["measured"]["center_mm"])
    for key in ("position", "minor-position", "mpn"):
        duplicate = copytree(candidate, faults / key / candidate.name)
        if key == "mpn":
            _patch(duplicate, "SCH_PAGE", _alter_mpn)
        else:
            dy = 0.35 if key == "position" else 0.01
            _patch(
                duplicate,
                "PCB",
                lambda _, body, *a, dy=dy: body.update(y=body["y"] + mm_to_pcb_mil(dy)),
            )
        check = audit_replacement(review, duplicate)
        save(d / (key + ".json"), check)
        words = " / ".join(check["issues"])
        ok = not check["passed"] and not check["byte_identical"]
        if key == "position":
            ok = ok and "沿边中心" in words and not check["readback_passed"]
        if key == "mpn":
            ok = ok and "manufacturer_part" in words and not check["readback_passed"]
        outcome(
            key,
            ok,
            issues=check["issues"],
            actual=check.get("placement"),
            measured=check.get("measured", {}).get("center_mm"),
        )

    active = studio.review(p["id"], "accept", "local")
    exported = studio.store.editable_copy(p["id"], active["generation"], "local")
    editable = audit_replacement(review, exported["project"])
    save(d / "editable.json", editable)
    outcome("editable-recheck", editable["passed"], project=exported["project"])
    first_record = Path(exported["project"]).parent.parent / "new-connector.json"
    actual_record = PortRecord.load(first_record)[0]
    _ensure(actual_record.model == "BF-612", "编辑交付缺少独立型号记录")
    second = studio.open_project(project, shell)
    later = studio.plan_replacement(
        second,
        B3_TEXT,
        ref="J1",
        old=actual_record,
        new=_confirmed_fixture("negative"),
        approve_scope=True,
    )
    _ensure(later["id"], "连续替换未通过 " + str(later["replacement"]["issues"]))
    run2 = studio.confirm(later["id"], approval_digest=later["approval_digest"])
    _ensure(audit_replacement(studio.root / run2["id"])["passed"], "二次替换未能独立复验")
    studio.review(run2["id"], "accept", "local")
    back = Studio(studio.root).review(run2["id"], "rollback")
    outcome(
        "back-to-first", back["current_hash"] == active["current_hash"], hash=back["current_hash"]
    )
    initial = Studio(studio.root).review(run["id"], "rollback")
    outcome(
        "back-to-original",
        initial["current_hash"] == source_hash
        and audit_replacement(review, exported["project"])["passed"],
        hash=initial["current_hash"],
    )
    report["original_after"] = project_hash(project)
    report["review"] = str(review)
    report["finished"] = datetime.now().astimezone().isoformat(timespec="seconds")
    report["passed"] = sum(row["passed"] for row in cases.values())
    report["failed"] = len(cases) - report["passed"]
    save(root / "controls.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1":
        parser.error("请先打开 EDA_PERSONA_OFFLINE_ONLY")
    root = example_folder(args.out)
    print(root, flush=True)
    record = exercise(root)
    print(record["poses"]["checked"], "poses", record["passed"], "controls passed")
