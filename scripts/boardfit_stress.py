"""Deterministic, local stress matrix. Every input is generated from repository templates."""

import argparse
import os
from dataclasses import asdict, dataclass
from datetime import datetime
from math import dist
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import boardfit_contact
import boardfit_drills
import boardfit_mounts
import boardfit_post_timing

from eda_persona_layout.agents.orchestrator import route_offline_design
from eda_persona_layout.boardfit.panel import template
from eda_persona_layout.boardfit.store import local_path, project_hash, verify_artifact
from eda_persona_layout.boardfit.verification import read_verified, save
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.copper_diff import compare_copper
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.placement.enclosure_handoff import (
    build_enclosure_spec,
    write_enclosure_spec,
)
from eda_persona_layout.placement.extractor import ConstraintExtractor


def zone(name, left, bottom, right, top, height):
    return {
        "name": name,
        "bbox": {"min_x": left, "max_x": right, "min_y": bottom, "max_y": top},
        "max_height_mm": height,
    }


POST = zone("压柱", 30, 23, 34, 25, 0.9)
RIB = zone("壳内横梁", 40, 22, 44, 26, 2)
WIDE = zone("加宽横梁", 40, 18, 44, 26, 2)


@dataclass(frozen=True)
class Scenario:
    key: str
    title: str
    expected: str
    zones: tuple = ()
    instruction: str = "保留原壳，避开限高区域"
    size: tuple = (70, 48)
    name: str = "single"
    reuse: bool = True
    moves: tuple | None = None
    error: str = ""
    edits: str = ""
    shell: str = ""
    other_at_most: int | None = None
    blocked_on_confirm: bool = False
    required_protection: tuple = ()
    compare_routing: bool = False
    mount: tuple | None = None
    plated: tuple | None = None
    contact: tuple | None = None


def contact_cases():
    for key, title, area, delta, width in (
        ("base", "保护 GND，沿斜线找接点", RIB, 0, 0),
        ("left", "横梁向左加宽 0.5 mm", zone("偏置横梁", 39.5, 22, 44, 26, 2), 0, 0),
        ("lower", "GND 两个折点下移 0.25 mm", RIB, -0.25, 0),
        ("wide", "GND 水平段加宽至 0.75 mm", RIB, 0, 0.75),
        ("bad", "上移折点，原板净距不足", RIB, 0.25, 0),
        ("short", "上移折点，原板发生异网接触", RIB, 0.50, 0),
    ):
        error = {"bad": "不同网络净距", "short": "不同网络接触"}.get(key, "")
        yield Scenario(
            "contact-" + key,
            title,
            "原板异常，禁止生成候选" if error else "保持 GND，C3 仍接触原线，只重布 RAMP",
            (area,),
            instruction="仅允许移动 C3，禁止重布 GND。",
            moves=("C3",),
            other_at_most=0,
            contact=(delta, width),
            required_protection=("GND",),
            error=error,
        )


def rib_slot(low, high, left=None, right=None):
    zones = [zone("上方横梁", 20, high, 70, 48, 3.5), zone("下方横梁", 20, 0, 70, low, 3.5)]
    if left is not None:
        zones.extend(
            [zone("左加强肋", 20, 0, left, 48, 3.5), zone("右加强肋", right, 0, 70, 48, 3.5)]
        )
    return tuple(zones)


def slot_cases():
    for key, title, zones in (
        ("twin", "两道横梁，净宽 4.45 mm", rib_slot(17.65, 22.1)),
        ("four", "四面加强肋，双轴窄槽", rib_slot(17.65, 22.1, 39.90, 44.35)),
        ("shift", "横梁上移，避开额外改线", rib_slot(20.05, 24.5, 39.90, 44.35)),
        ("tight", "仅余 0.01 mm，需实测", rib_slot(17.65, 21.96, 39.88, 44.19)),
        ("short", "槽宽不足 4.3 mm", rib_slot(17.65, 21.90, 39.9, 44.35)),
    ):
        yield Scenario(
            "slot-" + key,
            title,
            "不挤入窄槽，另找有效位置" if key == "short" else "仅 C3，进入窄槽，保留其他网络",
            zones,
            moves=("C3",),
            other_at_most=0,
        )


def dense_cases():
    """Nine poses which used to fail even though they satisfy placement rules."""
    for area, refs, x, y, limit in (
        ("grid", ("R5", "R6"), 14.25, 27.125, 1),
        ("escape", ("R5", "R6"), 24.25, 27.125, 1),
        ("pocket", ("R1", "R2", "R3", "R4", "R7"), 53.875, 21.5, 1),
    ):
        for ref in refs:
            yield Scenario(
                f"{area}-{ref.lower()}",
                f"{ref} 密集区 ({x}, {y})",
                f"只移 {ref}，最多 {limit} 个其他网络，保护 LEDK",
                instruction=f"仅允许移动 {ref}，{ref} 移到 ({x},{y})，禁止重布 LEDK",
                moves=(ref,),
                other_at_most=limit,
            )


CASES = (
    Scenario("zero", "无新增限制", "保留全部铜线与位姿", moves=()),
    *slot_cases(),
    *contact_cases(),
    Scenario(
        "pth-emit",
        "通孔焊盘 Q1.2 遇到 EMIT 过孔",
        "移 Q1，提供仅移除同网冲突过孔的留线选择",
        (zone("竖条", 32.3, 23, 33.4, 24.5, 0.8), zone("横条", 29.3, 25, 33.4, 25.15, 0.8)),
        plated=("Q1", "2", 0.35),
        moves=("Q1",),
        other_at_most=0,
    ),
    Scenario(
        "pth-ledk",
        "通孔焊盘 Q1.3 遇到 LEDK 过孔",
        "移 Q1，保留 LEDK 原线段及剩余过孔 ID",
        (zone("竖条", 30.6, 23, 31.7, 25, 0.8), zone("横条", 30.6, 22.8, 34.7, 23.27, 0.8)),
        plated=("Q1", "3", 0.35),
        moves=("Q1",),
        other_at_most=0,
    ),
    Scenario(
        "pth-locked",
        "禁止移除 EMIT 过孔",
        "同网钻孔重叠，保护线不放开，无可接受候选",
        instruction="仅允许移动 Q1，Q1 移到 (30.75,23.75)，禁止重布 EMIT",
        plated=("Q1", "2", 0.35),
        blocked_on_confirm=True,
        error="保护网络 EMIT 原过孔与 Q1.2 钻孔重叠",
    ),
    Scenario(
        "post-track",
        "M9 孔柱挤占 LEDK",
        "全部位姿不变，只改 LEDK，原孔位置与孔径不变",
        instruction="保持原壳，避开原安装禁区",
        mount=(39, 32, 5),
        moves=(),
    ),
    Scenario(
        "post-protected",
        "M9 孔柱遇到受保护的 LEDK",
        "在预览拦截，指出 M9 与 LEDK",
        instruction="禁止重布 LEDK",
        mount=(39, 32, 5),
        error="M9 安装禁区与保护网络 LEDK 冲突",
    ),
    Scenario(
        "post-double",
        "M9 附近同时经过两个网络",
        "不移器件，只改 BAT 和 GND",
        instruction="保持原壳，处理安装干涉",
        mount=(25, 17, 5),
        moves=(),
    ),
    Scenario(
        "post-pad",
        "M9 与 R7 焊盘接近",
        "仅微调 R7，保留全部铜线",
        instruction="保持原壳，处理安装干涉",
        mount=(31, 14, 5),
        moves=("R7",),
    ),
    Scenario(
        "post-channel",
        "孔柱靠近 C5 焊盘边角",
        "只微调 C5，全部原线不变，整体重排也可连通",
        instruction="保持原壳，处理安装干涉",
        mount=(44, 32, 5),
        moves=("C5",),
    ),
    Scenario(
        "post-locked",
        "原位锁定 R7",
        "在预览明确指出 R7.1 与安装禁区的净距不足",
        instruction="锁定 R7",
        mount=(31, 14, 5),
        error="M9 安装禁区到 R7.1",
    ),
    Scenario(
        "one-wire",
        "限高下只允许改 GND",
        "C3 避开横梁，局部和整板都只改 GND，保留其余网络",
        (RIB,),
        instruction="只允许重布 GND，RAMP 的布线不要动。只让 C3 动。",
        moves=("C3",),
        other_at_most=0,
    ),
    Scenario(
        "size-only",
        "保留线宽和过孔尺寸，允许改变路径",
        "C3 避让，GND 线宽 0.5，RAMP 线宽 0.25，如使用 RAMP 过孔，其孔径和外径为 0.32 / 0.68 mm",
        (RIB,),
        instruction="只准 C3 动。GND 线宽不能改，保持 RAMP 的线宽和过孔尺寸。",
        moves=("C3",),
        other_at_most=0,
    ),
    Scenario(
        "missing-via",
        "原板无该网过孔",
        "拦截无法从原板确定的孔径要求",
        (RIB,),
        instruction="保持 GND 的过孔孔径。",
        error="GND 原板没有过孔",
    ),
    Scenario(
        "no-wire",
        "限高下冻结所有网络",
        "阻止破坏原铜线且不发布待审方案",
        (RIB,),
        instruction="禁止重布所有网络，只有 C3 允许移动",
        error="保护网络 GND",
        blocked_on_confirm=True,
    ),
    Scenario(
        "retain-contact",
        "限高冲突同时保护直连网",
        "移动 C3 后仍与 RAMP 原线相交，局部和整体均保留该线",
        (RIB,),
        instruction="保留原壳，避开横梁，禁止重布 RAMP",
        moves=("C3",),
        required_protection=("RAMP",),
    ),
    Scenario(
        "tiny",
        "C3 微调 0.25 mm",
        "保持 GND、RAMP 和所有其他网络原铜线",
        instruction="C3 移到 (42.25,24)，禁止重布 GND、RAMP",
        moves=("C3",),
    ),
    *dense_cases(),
    Scenario(
        "preserve-escape",
        "保护原先阻断试布的相邻网络",
        "保持 BAT 不动，在过孔边缘绕行",
        instruction="仅允许移动 R5，R5 移到 (24.25,27.125)，禁止重布 BAT",
        moves=("R5",),
        other_at_most=1,
    ),
    Scenario(
        "deny-escape",
        "保护与新焊盘重叠的铜线",
        "禁止重布 GND，仍保留原版",
        instruction="仅允许移动 R5，R5 移到 (24.25,27.125)，禁止重布 GND",
        error="GND",
        blocked_on_confirm=True,
    ),
    Scenario(
        "panel-switch",
        "按键 S1 占用 R4 原位",
        "移动按键并仅调整 R4，不改变其他网络",
        reuse=False,
        instruction="把 S1 移到 (14,45)",
        moves=("R4", "S1"),
        other_at_most=0,
    ),
    Scenario(
        "panel-light",
        "D2 灯窗移到 (14,45)",
        "只移动 D2 和 R4，工程独立落盘",
        reuse=False,
        instruction="D2 移到 (14,45)",
        moves=("D2", "R4"),
        other_at_most=0,
    ),
    Scenario(
        "panel-usb",
        "左边接口 J1 沿边下移 7 mm",
        "原朝向不变，仅调 J1",
        reuse=False,
        instruction="接口下移 7 mm",
        moves=("J1",),
    ),
    Scenario(
        "neighbour",
        "R4 定点落在 R3 原位置",
        "只调整 R3 与 R4",
        instruction="R4 移到 (18.5,23)",
        moves=("R3", "R4"),
    ),
    Scenario(
        "coupled",
        "C2 定点与电源回路联动",
        "C2、Q1、U1 和 C1，保持其他器件",
        instruction="C2 移到 (32,24)",
        moves=("C1", "C2", "Q1", "U1"),
    ),
    Scenario(
        "pad-first",
        "U1 移动与焊盘净距",
        "只调 U1、C1 与 C2，异网无接触",
        instruction="U1 移到 (24,29)",
        moves=("C1", "C2", "U1"),
    ),
    Scenario(
        "hard-overlap",
        "指定位置与允许范围冲突",
        "C4 不可调整，阻断",
        instruction="仅允许移动 C3，C3 移到 (50,18)",
        error="C4",
    ),
    Scenario(
        "connector-body",
        "指定位置侵占 USB 接口",
        "锁定 J1，阻断",
        instruction="J2 移到 (12,23)",
        error="J1",
    ),
    Scenario(
        "flush",
        "恰好等于 5.5 mm",
        "边界允许等高，不移动",
        (zone("齐平", 41, 22, 43, 26, 5.5),),
        moves=(),
    ),
    Scenario(
        "near", "接近 C5 的低区", "只移 C5", (zone("凹槽", 46, 27, 53, 32, 1.2),), moves=("C5",)
    ),
    Scenario(
        "socket",
        "电池座侧限高",
        "只移 J2，保持 J1",
        (zone("支柱", 13, 13, 15, 15, 3),),
        moves=("J2",),
    ),
    Scenario("pair", "两处独立障碍", "C3 与 Q1 同时避让", (RIB, POST), moves=("C3", "Q1")),
    Scenario(
        "equivalent",
        "等效输入倒序与别名",
        "与两处障碍结果相同",
        (dict(POST, name="柱"), dict(RIB, name="梁")),
        moves=("C3", "Q1"),
    ),
    Scenario(
        "cross",
        "交叉筋条",
        "只移 C3，避开两个区",
        (zone("纵", 40, 17, 44, 31, 2), zone("横", 36, 22, 48, 26, 2)),
        moves=("C3",),
    ),
    Scenario(
        "regression-u1",
        "接口旁单芯片避让",
        "优先重试阻塞网络，只移 U1",
        (zone("筋条", 16, 26, 21, 33, 1.5),),
        moves=("U1",),
    ),
    Scenario("broad", "多器件受限", "连通，分列间接改线", (zone("长条", 30, 18, 56, 30, 1.2),)),
    Scenario(
        "preserve",
        "禁止改变其他网络",
        "保留初始冲突以外的布线",
        (WIDE,),
        "不要改动其他网络，锁定 J1、S1",
        moves=("C3",),
    ),
    Scenario(
        "hold-redraw",
        "同位姿重布时锁定 LEDK",
        "局部、整体与重布均保留 LEDK",
        (WIDE,),
        "保留原壳，禁止重布 LEDK",
        moves=("C3",),
        required_protection=("LEDK",),
        compare_routing=True,
    ),
    Scenario(
        "hold-neighbour",
        "原线与电阻焊盘冲突",
        "整体方案避开 BAT，局部保持其他网",
        (WIDE,),
        "禁止重布 BAT",
        moves=("C3",),
        required_protection=("BAT",),
    ),
    Scenario(
        "hold-terminal",
        "受阻端点与 CTRL 保护",
        "两方案均布通，保持 CTRL 原线",
        (WIDE,),
        "禁止重布 CTRL",
        moves=("C3",),
        required_protection=("CTRL",),
    ),
    Scenario(
        "hold-multiple",
        "保护充电指示与 CC1",
        "整体保留两网，局部无额外改线",
        (WIDE,),
        "禁止重布 CC1、CHG",
        moves=("C3",),
        required_protection=("CC1", "CHG"),
    ),
    Scenario(
        "light-lock",
        "指示灯下方 0.5 mm",
        "锁定 D2 时阻断",
        (zone("灯窗", 17, 44, 20, 46, 0.5),),
        error="D2",
    ),
    Scenario("locked", "限高与额外锁定冲突", "拒绝移动锁定的 C3", (RIB,), "锁定 C3", error="C3"),
    Scenario(
        "outside", "限高区越界", "指出板框越界", (zone("界外", 68, 12, 71, 17, 2),), error="板框"
    ),
    Scenario("offset", "原孔沿边错开 1 mm", "原壳检出 J1 偏差", shell="offset", error="J1"),
    Scenario("short-wall", "原壳扣除壁厚后过窄", "拦截过小内腔", shell="small", error="内腔"),
    Scenario(
        "resize",
        "80 × 50 mm 面板",
        "八灯随组移动，零重叠",
        size=(80, 50),
        name="ring",
        reuse=False,
        edits="translate",
    ),
    Scenario(
        "ring-boundary",
        "灯环移动越界",
        "写入前拒绝越界",
        name="ring",
        reuse=False,
        edits="outside",
        error="越界",
    ),
    Scenario(
        "small",
        "48 × 32 mm 小板",
        "指出灯环空间不足",
        size=(48, 32),
        name="ring",
        reuse=False,
        error="板框",
    ),
)


def expect(ok, message):
    if not ok:
        raise AssertionError(message)


def fixture(root):
    base = template("single")
    spec = build_enclosure_spec(base, ConstraintExtractor.extract(base))
    if route_offline_design(base).unrouted_pairs:
        raise ValueError("试验模板未布通")
    project = Eprj3IO.write(base, root)
    read_verified(project)
    return project, write_enclosure_spec(spec, root / "enclosure_spec.json")


def execute(s, root, project, spec):
    here = root / s.key
    here.mkdir()
    inputs = asdict(s)
    for key in ("required_protection", "compare_routing", "mount", "plated", "contact"):
        if not inputs[key]:
            del inputs[key]
    save(here / "input.json", inputs)
    original = project
    if s.mount:
        project, spec = boardfit_mounts.prepare(here, original, s.mount)
    if s.plated:
        project = boardfit_drills.prepare(here, original, s.plated)
    if s.contact:
        project = boardfit_contact.prepare(here, original, s.contact)
    run = None
    studio = Studio(here / "review")
    row = {"key": s.key, "title": s.title, "expected": s.expected, "ok": False}
    started = perf_counter()
    try:
        if s.reuse:
            file = spec
            if s.shell:
                file = here / "measurement.json"
                update = (
                    {"outer_size_mm": [72, 52, 16]}
                    if s.shell == "small"
                    else {"openings": [{"designator": "J1", "x_mm": 4.45, "y_mm": 28}]}
                )
                save(file, update)
            draft = studio.open_project(project, file)
        else:
            draft = studio.open_template(s.name, size=s.size)
        edits = {}
        if s.edits:
            dx, dy = (0.75, 0.25) if s.edits == "translate" else (12, 0)
            edits = {
                r: {"x": w["x"] + dx, "y": w["y"] + dy}
                for r, w in draft.items().items()
                if w["group"]
            }
        plan = studio.plan(
            draft,
            "按面板定位八灯环" if s.edits else s.instruction,
            zones=s.zones,
            edits=edits,
            compare_routing=s.compare_routing,
        )
        expect(not studio.root.exists(), "确认之前写入了文件")
        row["id"] = plan["id"]
        if s.key in ("one-wire", "no-wire"):
            allowed = {"GND"} if s.key == "one-wire" else set()
            protected = {net.net_name for net in draft.design.nets} - allowed
            expect(set(plan["protected_nets"]) == protected, "重布清单未覆盖其他网络")
            expect(
                {c.designator for c in draft.design.components} - set(plan["locks"]) == {"C3"},
                "仅允许移动范围不符",
            )
        run = studio.confirm(plan["id"])
        expect(not s.error, "未正确阻断硬冲突")
        key = "local" if s.reuse else "panel"
        expect(key in run["candidates"], str(run["failures"]))
        info = run["candidates"][key]
        verify_artifact(info)
        board, copper = read_verified(info["project"])
        baseline, before = read_verified(run["baseline"]["project"])
        nets = compare_copper(before, copper)
        expect(nets["changed_nets"] == info["changed_nets"], "差异清单与独立回读不一致")
        poses = {
            c.designator: [c.pcb_pos.x, c.pcb_pos.y, c.pcb_rotation, c.layer]
            for c in board.components
        }
        moved = sorted(
            c.designator
            for c in baseline.components
            if dist(poses[c.designator][:2], (c.pcb_pos.x, c.pcb_pos.y)) > 1e-5
            or poses[c.designator][2:] != [c.pcb_rotation, c.layer]
        )
        expect(moved == sorted(info["moved"]), "回读位姿差异不一致")
        if s.moves is not None:
            expect(moved == sorted(s.moves), "非预期移动 " + ",".join(moved))
        if not moved and not s.mount:
            expect(nets["changed_nets"] == [], "不必要的重布")
        if s.mount:
            expect("full" in run["candidates"], "没有整体对照")
            expected_nets = {
                "post-track": ["LEDK"],
                "post-double": ["BAT", "GND"],
                "post-pad": [],
                "post-channel": [],
            }
            expect(nets["changed_nets"] == expected_nets[s.key], "安装禁区周围的重布范围不符")
            if s.key == "post-channel":
                expect(info["displacement_mm"] < 0.061, "斜向投影移动过多")
        if edits:
            expect(
                len(edits) == 8
                and all(dist(poses[r][:2], (p["x"], p["y"])) <= 0.1 for r, p in edits.items()),
                "面板偏差超限",
            )
        if s.key == "preserve":
            expect(info["preserved_nets"] == plan["protected_nets"], "初始冲突范围外发生改线")
        if s.required_protection or s.key == "one-wire":
            if s.required_protection:
                protected = set(s.required_protection)
            expect(protected == set(plan["protected_nets"]), "保护网络提取不符")
            expect(not info["other_nets"], "局部方案额外改线")
            required = {"local", "full"} | ({"retrace"} if s.compare_routing else set())
            expect(run["candidates"].keys() >= required, "缺少可行的保护布线方案")
            for kind in sorted(required):
                option = run["candidates"][kind]
                verify_artifact(option)
                _, output = read_verified(option["project"])
                observed = compare_copper(before, output)
                if s.key == "one-wire":
                    expect(observed["changed_nets"] == ["GND"], "改线超出允许清单")
                expect(protected.issubset(observed["preserved_nets"]), kind + " 保护线已改变")
                expect(
                    not protected.intersection(option["routing_trace"]["released"]),
                    kind + " 试布中释放了保护线",
                )
            row["protected_options"] = sorted(required)
        expect(
            not info["checks"]["lock_drift"]
            and not info["checks"]["violations"]
            and not board.find_pcb_overlaps()
            and not info["checks"]["unrouted_pairs"]
            and info["checks"]["netlist_equal"],
            "硬约束未满足",
        )
        changed = set(info["changed_nets"])
        expect(not changed.intersection(plan["protected_nets"]), "保护网络意外改变")
        if s.key == "tiny":
            expect(not changed, "微移时原铜线可保留却被重布")
        if s.key == "size-only":
            expect(
                plan["gauge_locks"]
                == {
                    "GND": {"width_mm": 0.5},
                    "RAMP": {"width_mm": 0.25, "drill_mm": 0.32, "diameter_mm": 0.68},
                }
                and not plan["protected_nets"]
                and len(plan["locks"]) == 23,
                "尺寸保护范围不符",
            )
            expect(changed == {"GND", "RAMP"}, "未测试到保护尺寸时允许的路径变化")
            via_counts = {}
            for name, record in run["candidates"].items():
                _, saved = read_verified(record["project"])
                via_counts[name] = sum(v["net"] == "RAMP" for v in saved["vias"])
                for wire in saved["tracks"]:
                    net = wire["net"]
                    if net in plan["gauge_locks"]:
                        expect(
                            abs(wire["width"] - plan["gauge_locks"][net]["width_mm"]) <= 1e-5,
                            "原线宽改变",
                        )
                for via in saved["vias"]:
                    if via["net"] == "RAMP":
                        expect(
                            abs(via["drill"] - 0.32) <= 1e-5
                            and abs(via["diameter"] - 0.68) <= 1e-5,
                            "过孔规格改变",
                        )
        if s.key == "preserve-escape":
            expect(
                "BAT" in plan["protected_nets"] and "BAT" in info["preserved_nets"], "未保留 BAT"
            )
        if s.other_at_most is not None:
            expect(len(info["other_nets"]) <= s.other_at_most, "间接改线超出回归上限")
        if s.key.startswith("slot-"):
            body = board.get_component("C3").pcb_bbox()
            if s.key == "slot-short":
                expect(body.max_x <= 20, "槽宽不足，器件越过了实体边界")
            else:
                top, bottom, *sides = (z["bbox"] for z in s.zones)
                expect(
                    bottom["max_y"] <= body.min_y < body.max_y <= top["min_y"], "没有进入横梁之间"
                )
                if sides:
                    expect(
                        sides[0]["max_x"] <= body.min_x < body.max_x <= sides[1]["min_x"],
                        "未避开加强肋",
                    )
            if s.key in ("slot-four", "slot-shift"):
                # Isolate the search change. This process owns a second disposable
                # review; all routing, file and assembly gates remain enabled.
                grid = Studio(here / "grid")
                preview = grid.plan(grid.open_project(project, spec), s.instruction, zones=s.zones)
                with patch("eda_persona_layout.placement.local_revision._slots", return_value=()):
                    control = grid.confirm(preview["id"])
                other = control["candidates"]["local"]
                verify_artifact(other)
                expect(
                    control["baseline"]["hash"] == run["baseline"]["hash"]
                    and control["plan"]["locks"] == run["plan"]["locks"]
                    and control["plan"]["zones"] == run["plan"]["zones"],
                    "网格对照的输入不同",
                )
                expect(info["displacement_mm"] < other["displacement_mm"], "窄槽位置没有减少位移")
                row["grid_control"] = control["id"]
        impact = info["routing_impact"]
        if s.key.startswith(("grid-", "escape-", "pocket-", "preserve-escape")):
            expect(impact["other_pad_conflicts"] == info["other_nets"], "存在额外重布的非直接网络")
            expect(len(impact["other_pad_conflicts"]) == 1, "没有检查到指定位置与原铜线的干涉")
        if "禁止重布 LEDK" in s.instruction:
            expect("LEDK" in plan["protected_nets"], "没有提取保护网络")
        connected = {n.net_name for n in board.nets if any(ref in moved for ref, _ in n.nodes)}
        expect(changed - connected == set(info["other_nets"]), "间接改线归类不一致")
        text = ("、".join(moved) if len(moved) <= 4 else f"移动 {len(moved)} 件") or "原位"
        if s.required_protection:
            text += f"，{len(required)} 个方案均保留 " + "、".join(s.required_protection)
        if s.key == "size-only":
            expect(
                via_counts["local"] == 0 and via_counts["full"] > 0, "未对照无过孔与有过孔的版本"
            )
            text += f"，线宽保持，RAMP 局部无过孔，整体 {via_counts['full']} 孔尺寸已核对"
        if s.key.startswith("slot-"):
            gap = info["checks"]["height_margins"]["C3"][0]["gap_mm"]
            text += f"，平面间隔最小 {gap:g} mm"
        row.update(
            ok=True,
            actual=f"{text}，改 {len(changed)} 网，其他 {('、'.join(info['other_nets']) or '0')}，未通 0",
            candidate=key,
            moved=moved,
            changed=sorted(changed),
            other=info["other_nets"],
            other_pad_conflicts=impact["other_pad_conflicts"],
            other_without_pad_conflict=impact["other_without_pad_conflict"],
            displacement_mm=info["displacement_mm"],
            track_length_mm=info["track_length_mm"],
            via_count=info["via_count"],
            scopes=info.get("scopes", []),
            pruned=info.get("pruned", 0),
            solve_seconds=info["seconds"],
            trace=info.get("routing_trace"),
            fingerprint=digest([poses, copper]),
        )
    except (AssertionError, ValueError, OSError) as exc:
        preserved = not studio.root.exists()
        if s.blocked_on_confirm and row.get("id"):
            report = studio.root / row["id"] / "failures.json"
            preserved = (
                report.is_file()
                and not studio.store.history()
                and not (report.parent / "comparison.json").exists()
            )
            if report.exists():
                row["failure_report"] = report.relative_to(here).as_posix()
        row.update(
            ok=bool(s.error and isinstance(exc, ValueError) and s.error in str(exc) and preserved),
            actual=str(exc)[:300],
        )
    row["seconds"] = round(perf_counter() - started, 3)
    if s.contact:
        proof = boardfit_contact.audit(here, original, s.contact, run)
        save(here / "contact.json", proof)
        row["contact"] = proof
    if s.plated:
        proof = boardfit_drills.audit(here, original, s.plated, run)
        save(here / "plated.json", proof)
        row["plated"] = digest(proof)
        if run and row["ok"]:
            row["actual"] += f"。{proof['net']} 留线保留 {proof['records']['intact']} 条原记录"
    if s.mount:
        proof = boardfit_mounts.audit(here, original, s.mount, run)
        save(here / "post.json", proof)
        row["post"] = digest(proof)
        if run and row["ok"]:
            row["pair"] = boardfit_post_timing.paired(here, run, measure=True)
    return row


def main(root, only):
    if only and (invalid := set(only) - {case.key for case in CASES}):
        raise ValueError("未知场景 " + "、".join(sorted(invalid)))
    root = local_path(root, must_exist=False)
    root.mkdir(parents=True, exist_ok=False)
    project, spec = fixture(root / "original")
    source_hash = project_hash(project)
    evidence = {
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_hash": source_hash,
        "rows": [],
    }
    for scenario in CASES:
        if only and scenario.key not in only:
            continue
        row = execute(scenario, root, project, spec)
        if scenario.key == "equivalent":
            prior = next((r for r in evidence["rows"] if r["key"] == "pair"), None)
            if prior and prior.get("fingerprint") != row.get("fingerprint"):
                row.update(ok=False, actual="等价输入改变位姿或铜线")
        if project_hash(project) != source_hash:
            row.update(ok=False, actual="源工程哈希发生变化")
        evidence["rows"].append(row)
        save(root / "stress.json", evidence)
        print(scenario.key, row["ok"], row["seconds"], row["actual"], flush=True)
    evidence["passed"] = bool(evidence["rows"]) and all(r["ok"] for r in evidence["rows"])
    save(root / "stress.json", evidence)
    return int(not evidence["passed"])


if __name__ == "__main__":
    os.environ["EDA_PERSONA_OFFLINE_ONLY"] = "1"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--only", nargs="+", choices=[s.key for s in CASES])
    options = parser.parse_args()
    raise SystemExit(main(options.out, options.only))
