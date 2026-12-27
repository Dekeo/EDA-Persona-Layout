"""Read-only import of measured drawing, board and enclosure values.

No write path or review database is used here. An optional *explicitly supplied*
local copy can be read for an additional disk-to-sheet comparison. A JSON
document alone is never resolved as a file name or a URL.
"""

import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from itertools import zip_longest
from math import isclose, isfinite
from typing import Annotated, Literal

from pydantic import Field, ValidationError

from ..core.revision_meta import digest, sha256
from ..eda.port_exchange import compare_pattern, read_identity
from ..mechanical.port import Mouth, Placement, solve_pose
from .b5_copy_sheet import CopyBinding, compare_source, copy_inputs, explicit_readings
from .b5_library_sheet import IntakeRecord, PairReceipts, UnclassifiedPattern, verify_links
from .b5_margins import B5_CENTER_LIMIT_MM, independent_margins, report_conflicts
from .b6_checklist import evidence_checklist
from .b6_comparison import comparison, physical_datum
from .b6_limits import shift_limit, travel_study
from .port_drawing import CALLOUTS
from .port_fit import fit_gaps
from .port_records import (
    AnchoredPattern,
    PortConditions,
    Reading,
    Source,
    _Strict,
    inspect_record,
)
from .replacement import _project
from .store import local_path
from .verification import verify_saved_design

Positive = Annotated[float, Field(gt=0, le=1000)]
Distance = Annotated[float, Field(ge=0, le=1000)]
MAX_BYTES = 512 * 1024
_SAME_LIMIT = object()


class BoardMeasurements(_Strict):
    width_mm: Positive | None = None
    height_mm: Positive | None = None
    board_thickness_mm: Positive | None = None
    x_mm: Distance | None = None
    y_mm: Distance | None = None
    angle_deg: float | None = None
    layer: Literal["top", "bottom"] | None = None
    evidence: str = Field(default="", max_length=240)


class Opening(_Strict):
    edge: Literal["left", "right", "top", "bottom"] | None = None
    center_along_edge_mm: Distance | None = None
    width_mm: Positive | None = None
    height_mm: Positive | None = None
    z_bottom_mm: Distance | None = None
    tolerance_mm: Distance | None = None


class Housing(_Strict):
    wall_thickness_mm: Positive | None = None
    standoff_height_mm: Distance | None = None
    xy_fit_per_side_mm: Distance | None = None
    max_component_height_mm: Positive | None = None
    evidence: str = Field(default="", max_length=240)


class MeasuredTip(_Strict):
    width_mm: float | None = Field(default=None, gt=0, le=500)
    height_mm: float | None = Field(default=None, gt=0, le=500)
    depth_mm: float | None = Field(default=None, gt=0, le=500)


class MeasuredConditions(PortConditions):
    """Keep incomplete observations on the intake side of the write barrier."""

    evidence: str = Field(default="", max_length=240)
    plug: MeasuredTip | None = None
    tolerances_mm: dict[
        Literal["wall", "standoff", "board", "edge", "along", "width", "z_bottom", "height"],
        Annotated[float, Field(ge=0, le=500)] | None,
    ] = Field(default_factory=dict)


class InspectionSheet(_Strict):
    version: Literal["BoardFit-B5/1"]
    origin: Literal["measured", "synthetic", "catalogue"]
    receipts: PairReceipts | None = None
    copy_binding: CopyBinding | None = None
    ref: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,31}$")
    unit: Literal["mm"]
    board: BoardMeasurements
    housing: Housing
    opening: Opening
    conditions: MeasuredConditions | None
    original: IntakeRecord
    candidate: IntakeRecord


def blank_sheet():
    """Empty quantities stay null. Explicit empty feature arrays mean verified absent."""

    def record():
        return IntakeRecord(
            model="",
            drawing_model="",
            unit="mm",
            source=Source(name="", page=1),
            pattern=UnclassifiedPattern(
                name="",
                family="unclassified",
                evidence="",
                mount="",
                datum="",
                face="",
                pads=[],
            ),
            fields={k: Reading(unit="mm") for k in CALLOUTS},
        )

    return InspectionSheet(
        version="BoardFit-B5/1",
        origin="measured",
        ref="J1",
        unit="mm",
        board=BoardMeasurements(),
        housing=Housing(),
        opening=Opening(),
        conditions=None,
        original=record(),
        candidate=record(),
    ).model_dump()


def intro_sheet(key="shift"):
    from .b5_examples import fixture_profile

    design, _, fields = fixture_profile()
    sample = "shift" if key in ("gap", "drawing", "stack") else key
    sheet = _teaching_sheet(design, fields, sample, "BF-SYNTH-6+4 合成尺寸表，未写入工程")
    if key == "gap":
        sheet["candidate"]["pattern"]["insertion_mm"] = None
    elif key == "stack":
        # The two connectors require incompatible vertical datums even if the
        # common post has not been measured. This is a worksheet-only variant.
        sheet["housing"]["standoff_height_mm"] = None
        sheet["candidate"]["fields"]["center_z"].update(
            corrected=2.015, annotation="Z · 合成练习的假设更正，原图读数保留"
        )
    elif key == "drawing":
        # Keep the pad geometry intact. The separate mismatch sample moves a pad.
        sheet["candidate"]["drawing_model"] = sheet["original"]["model"]
    return sheet


def example_sheet(draft, key="shift"):
    """Fill a teaching sheet exclusively from a fresh synthetic fixture and drawing."""
    return _teaching_sheet(
        draft.design, draft.original_fields, key, "BF-SYNTH-6+4 合成原板磁盘读数"
    )


def _teaching_sheet(design, fields, key, evidence):
    from .b5_review import fixture_pair

    pair = fixture_pair(key)
    if design.project_name != "BoardFit-Synthetic-10":
        raise ValueError("示例量测表只能由十焊盘合成原板生成")
    listed = explicit_readings(fields or {}, "J1")
    pose = Placement.on_board(design.get_component("J1"), design.board)
    width, height = design.board.width_mm, design.board.height_mm
    return InspectionSheet(
        version="BoardFit-B5/1",
        origin="synthetic",
        ref="J1",
        unit="mm",
        board=BoardMeasurements(
            width_mm=width,
            height_mm=height,
            board_thickness_mm=listed["board"].get("board_thickness_mm"),
            x_mm=pose.x,
            y_mm=pose.y,
            angle_deg=pose.angle,
            layer=pose.layer,
            evidence=evidence,
        ),
        opening=Opening(**listed["opening"]),
        housing=Housing(
            **listed["housing"],
            evidence="合成原壳 S-10" if listed["housing"] else "",
        ),
        conditions=listed["conditions"],
        original=pair["old"].model_dump(),
        candidate=pair["new"].model_dump(),
    ).model_dump()


def measurement_json(raw):
    """Decode an assessment request or its embedded sheet before any numeric rounding."""

    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("量测表中有重名字段，请核对原始记录")
        return obj

    def number(token):
        value = float(token)
        if not isfinite(value) or Decimal(str(value)) != Decimal(token):
            raise ValueError("量测表或上限中的数值精度超出支持范围，请核对原始十进制值")
        return value

    try:
        return json.loads(
            raw.decode("utf-8-sig"),
            object_pairs_hook=unique,
            parse_float=number,
            parse_constant=number,
        )
    except (json.JSONDecodeError, UnicodeError, RecursionError, InvalidOperation) as exc:
        raise ValueError("请导入单份 UTF-8 JSON 量测表") from exc


def decode_sheet(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES:
        raise ValueError("量测表需要 512 KiB 以内的 UTF-8 JSON")
    try:
        return InspectionSheet.model_validate(measurement_json(raw))
    except ValidationError as exc:
        fields = [".".join(map(str, e["loc"])) for e in exc.errors(include_input=False)]
        raise ValueError("字段类型、单位或范围不符，请核对 " + "、".join(fields[:12])) from None


def load_sheet(path):
    safe = local_path(path)
    if safe.suffix.lower() != ".json" or not safe.is_file() or safe.stat().st_size > MAX_BYTES:
        raise ValueError("请选择本机 512 KiB 以内的 JSON 量测表")
    return safe.read_bytes()


def _unknown(value):
    return value in (None, "", "?")


def _ordered(pattern):
    groups = defaultdict(list)
    for pad in pattern.pads:
        groups[pad.number].append(pad.model_dump())
    for rows in groups.values():
        rows.sort(key=lambda p: ((p["x"] is None, p["x"]), (p["y"] is None, p["y"]), digest(p)))
    return groups


_AXES = {"x", "y", "rotation_deg", "width", "height"}
_PHYSICAL = _AXES | {"layer", "shape", "plated", "hole", "drill_mm"}


def _differences(x, y, common_axes):
    conflict, pending = [], []
    for name in sorted(x.keys() | y.keys()):
        left, right = x.get(name), y.get(name)
        if not common_axes and name in _AXES:
            pending.append(name)
            continue
        if name == "drill_mm" and left is None and right is None:
            continue
        if name == "drill_mm" and (left is None or right is None):
            absent = x if left is None else y
            if absent.get("hole") == "none":
                conflict.append(name)
            else:
                pending.append(name)
            continue
        if _unknown(left) or _unknown(right):
            pending.append(name)
            continue
        if name == "rotation_deg":
            left, right = left % 360, right % 360
        same = (
            isclose(left, right, rel_tol=0, abs_tol=1e-5)
            if name in ("x", "y", "width", "height", "drill_mm")
            else left == right
        )
        if not same:
            conflict.append(name)
    return conflict, pending


def _associations(matrix):
    """Find a maximum one-to-one matching with no known contradiction.

    Unknown cells may be filled later. A greedy sort can strand a compatible
    land, so use augmenting paths. Never resolve a geometric ambiguity from an
    apparent electrical match. These associations do not feed the writer.
    """
    graph = [[j for j, (diff, _) in enumerate(row) if not diff] for row in matrix]
    owner = {}

    def assign(i, visited):
        for j in graph[i]:
            if j in visited:
                continue
            visited.add(j)
            if j not in owner or assign(owner[j], visited):
                owner[j] = i
                return True
        return False

    for i in sorted(range(len(graph)), key=lambda k: len(graph[k])):
        assign(i, set())
    result = {i: j for j, i in owner.items()}
    # Residual incompatible rows are diagnostic witnesses only. Keep their
    # physical coordinates together in preference to masking a net mismatch.
    left = set(range(len(matrix))) - result.keys()
    right = set(range(len(matrix[0]))) - owner.keys()
    if left and right:

        def rank(i, j):
            diff = matrix[i][j][0]
            return len(_PHYSICAL.intersection(diff)), len(diff), i, j

        for _, _, i, j in sorted(rank(i, j) for i in left for j in right):
            if i in left and j in right:
                result[i] = j
                owner[j] = i
                left.remove(i)
                right.remove(j)
    # An alternating cycle in the geometric graph gives another physical
    # assignment. Even a unique net name must not disambiguate that geometry.
    alternatives = {
        i: {
            owner[j]
            for j, (diff, _) in enumerate(matrix[i])
            if j in owner and j != matched and _PHYSICAL.isdisjoint(diff)
        }
        for i, matched in result.items()
    }
    for k in sorted(alternatives):
        for adjacent in alternatives.values():
            if k in adjacent:
                adjacent.update(alternatives[k])
    ambiguous = {i for i, adjacent in alternatives.items() if i in adjacent}
    return result, ambiguous


def _compare_group(a, b, common_axes, confirmed):
    if not a or not b:
        for x, y in zip_longest(a, b):
            yield x, y, (["count"], []) if confirmed else ([], ["count"])
        return
    if len(a) == len(b) == 1:
        yield a[0], b[0], _differences(a[0], b[0], common_axes)
        return
    matrix = [[_differences(x, y, common_axes) for y in b] for x in a]
    result, ambiguous = _associations(matrix)
    for i, x in enumerate(a):
        if i not in result:
            yield x, None, (["count"], []) if confirmed else ([], ["count"])
            continue
        j = result[i]
        conflicts, missing = matrix[i][j]
        if i in ambiguous:
            missing.append("association")
        yield x, b[j], (conflicts, missing)
    used = set(result.values())
    for j, y in enumerate(b):
        if j not in used:
            yield None, y, (["count"], []) if confirmed else ([], ["count"])


def compare_tables(old, new):
    """Match repeated occurrences within a pin number only, without losing rows."""
    a, b = _ordered(old), _ordered(new)
    common_axes = all(
        not _unknown(getattr(old, key)) and getattr(old, key) == getattr(new, key)
        for key in ("mount", "face", "datum")
    )
    confirmed = old.confirmed and new.confirmed
    rows = []
    for number in sorted(a.keys() | b.keys()):
        group = _compare_group(a[number], b[number], common_axes, confirmed)
        for seq, (x, y, (conflict, pending)) in enumerate(group, 1):
            rows.append(
                {
                    "pin": number,
                    "occurrence": seq,
                    "original": x,
                    "candidate": y,
                    "differences": conflict,
                    "missing": pending,
                }
            )
    return rows


def _check_copy(project, shell, sheet, add):
    with copy_inputs(project, shell, sheet.ref) as data:
        proof = {"before": data.binding.project_sha256, "patterns": {}}
        _inspect_board(data, sheet, proof, add)
    proof["after"] = data.after
    return proof


def _inspect_board(data, sheet, proof, add):
    from ..eda.anchored_port import check_project_links

    try:
        actual = data.design
        # A blank or partial sheet does not reach the strict pattern gate.
        # Keep its observations useful while reporting unresolved links.
        try:
            check_project_links(actual._eprj3_source, sheet.ref)
        except ValueError as exc:
            add("project.links", str(exc))
        try:
            proof["schematic"] = verify_saved_design(actual)["schematic"]
        except (KeyError, AttributeError, TypeError, ValueError) as exc:
            add("project", "原板连通或源记录待核对 · " + str(exc))
        compare_source(data, sheet, proof, add)
        identity = read_identity(actual, sheet.ref)
        proof["identity"] = identity
        part = identity["PCB"]["manufacturer_part"] or identity["PCB"]["value"]
        if not part:
            add("original.model", "原板缺少可读型号")
        elif sheet.original.model and sheet.original.model != part:
            add(
                "original.model",
                f"原板型号 {part} 与所选 {sheet.original.model} 不符",
                blocked=True,
            )
        for name in ("original", "candidate"):
            pattern = getattr(sheet, name).pattern
            # compare_pattern is also the strict write gate. A template has
            # not asserted that every absent row is a physically absent pad.
            if (
                not pattern.pads
                or isinstance(pattern, UnclassifiedPattern)
                or any(_unknown(getattr(pattern, k)) for k in ("name", "mount", "face", "datum"))
            ):
                proof["patterns"][name] = []
                add(name + ".pattern", "未明确封装类型或基准，暂不与原板逐脚配对")
                continue
            rows, problems = compare_pattern(actual, sheet.ref, pattern, identity)
            proof["patterns"][name] = rows
            for reason in problems:
                add(name + ".pattern", reason, blocked=True)
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        add("project", "未能核定原板身份、封装或实际端点 · " + str(exc))


def _geometry(sheet, profiles, add):
    from types import SimpleNamespace

    missing = []
    for key in ("board", "housing", "opening"):
        obj = getattr(sheet, key)
        for name, value in obj.model_dump().items():
            if _unknown(value):
                field = key + "." + name
                missing.append(field)
                add(field, "未填写原板、支柱或开孔量测依据")
    cond = sheet.conditions.model_dump(exclude_none=True) if sheet.conditions else {}
    if cond:
        cond["tolerances_mm"] = {k: v for k, v in cond["tolerances_mm"].items() if v is not None}
        if cond.get("plug") is not None:
            for field in sorted(MeasuredTip.model_fields.keys() - cond["plug"].keys()):
                add("conditions.plug." + field, "缺少金属端包络尺寸")
                missing.append(field)
            if len(cond["plug"]) != len(MeasuredTip.model_fields):
                del cond["plug"]
    gaps = fit_gaps(cond)
    tip = sheet.conditions and sheet.conditions.plug
    if (
        tip
        and tip.depth_mm is not None
        and sheet.conditions.min_tip_length_mm is not None
        and sheet.conditions.min_tip_length_mm > tip.depth_mm
    ):
        add(
            "conditions.min_tip_length_mm",
            "金属端最短长度大于给定的最大长度，请核对原始标注",
            blocked=True,
        )
    if not cond.get("evidence"):
        gaps.append("原壳及插头包络来源")
    for label in gaps:
        add("conditions", "缺少或待核对 · " + label)
    valid = True
    for side, profile in profiles.items():
        pattern = getattr(sheet, side).pattern
        if isinstance(pattern, UnclassifiedPattern):
            add(side + ".pattern.family", "只有几何读数，尚不能确认六触点与固定脚分类")
            valid = False
        elif not isinstance(pattern, AnchoredPattern):
            add(side + ".pattern", "缺少独立插深及壳脚表，仅比较已知焊盘")
            valid = False
        elif (
            pattern.insertion_mm is None
            or pattern.insertion_tolerance_mm is None
            or pattern.insertion_tolerance_mm >= pattern.insertion_mm
            or not pattern.insertion_evidence
        ):
            valid = False
        if (
            len(profile["mm"]) != len(CALLOUTS)
            or profile["missing_tolerances"]
            or any(i["field"] in CALLOUTS for i in profile["issues"])
            or pattern.mount != "top-smt"
            or pattern.face != "-X"
            or pattern.datum != "land-center"
        ):
            valid = False
    board, slot = sheet.board, sheet.opening
    # Incomplete drawing rows must not hide an already known board conflict.
    if board.layer == "bottom" or (board.angle_deg is not None and board.angle_deg % 90):
        add("board", "当前仅核对顶面正交侧插接口，其他朝向需另核", blocked=True)
        valid = False
    if any(
        center is not None and size is not None and center > size
        for center, size in ((board.x_mm, board.width_mm), (board.y_mm, board.height_mm))
    ):
        add("board", "接口本体中心在板框外，请核对原点", blocked=True)
        valid = False
    length = board.height_mm if slot.edge in ("left", "right") else board.width_mm
    if (
        slot.edge
        and length is not None
        and slot.center_along_edge_mm is not None
        and slot.center_along_edge_mm > length
    ):
        add("opening", "开孔沿边基准在整条板边范围以外", blocked=True)
        valid = False
    if board.layer == "top" and board.angle_deg is not None and slot.edge:
        try:
            Placement(0, 0, board.angle_deg, board.layer).check_edge(slot.edge)
        except ValueError as exc:
            add("opening.edge", str(exc), blocked=True)
            valid = False
    if not valid or gaps or missing:
        return {}
    cond = PortConditions.model_validate(cond).model_dump(exclude_none=True)
    spec = SimpleNamespace(
        **sheet.housing.model_dump(exclude={"evidence"}),
        board_size_mm=(board.width_mm, board.height_mm),
        board_thickness_mm=board.board_thickness_mm,
    )
    pos = Placement(board.x_mm, board.y_mm, board.angle_deg, board.layer)
    prior = profiles["original"]
    candidate = profiles["candidate"]
    try:
        original = _project(
            prior, pos, spec, slot, B5_CENTER_LIMIT_MM, prior["mm"]["projection"], cond
        )
        ref = original["projection_mm"]
        direct = _project(candidate, pos, spec, slot, B5_CENTER_LIMIT_MM, ref, cond)
        target = solve_pose(slot, spec.board_size_mm, pos, Mouth.from_mm(candidate["mm"]))
        aligned = _project(candidate, target, spec, slot, B5_CENTER_LIMIT_MM, ref, cond)
    except ValueError as exc:
        add("opening", str(exc), blocked=True)
        return {}
    for key, state in (("original", original), ("candidate", direct if direct["ok"] else aligned)):
        for row in state["conflicts"]:
            add(
                key + "." + row["field"],
                row["message"],
                blocked=True,
                pose="aligned" if state is aligned else "original",
            )
    return {
        "original": original,
        "direct": direct,
        "aligned": aligned,
        "alignment_delta_mm": [round(target.x - pos.x, 8), round(target.y - pos.y, 8)],
        "limits": "仅按量测值计算直线行程和对中假设，未验证挪动后的邻件、铜线、插头扫掠及实际装配。",
    }


def inspect_sheet(
    raw,
    *,
    project=None,
    shell=None,
    survey=None,
    max_shift_mm=None,
    probe_mm=None,
    before_raw=None,
    before_max_shift_mm=_SAME_LIMIT,
    include_sheet=False,
):
    """Pure assessment. Neither a matching table nor an imported project unlocks a writer."""
    if shell is not None and project is None:
        raise ValueError("请在指定原壳的同时提供独立工程副本")
    if before_max_shift_mm is not _SAME_LIMIT and before_raw is None:
        raise ValueError("对比前的位移上限需要同时提供前一份量测表")
    limit = shift_limit(max_shift_mm)
    sheet = decode_sheet(raw)
    if before_raw is not None:
        # An omitted prior cap means compare at a common limit. An explicit
        # None means the prior sheet was assessed without a user limit.
        previous_limit = (
            limit if before_max_shift_mm is _SAME_LIMIT else shift_limit(before_max_shift_mm)
        )
        previous = decode_sheet(before_raw)
        prior = _assess(before_raw, previous, project, shell, survey, previous_limit)
    report = _assess(raw, sheet, project, shell, survey, limit, probe_mm=probe_mm)
    if before_raw is not None:
        report["comparison"] = comparison(previous, prior, sheet, report)
    data = sheet.model_dump()
    report["checklist"] = evidence_checklist(report, data)
    if include_sheet:
        report["sheet"] = data
    return report


def _assess(raw, sheet, project, shell, survey, limit, *, probe_mm=None):
    simulated = any(
        r.source.kind in ("synthetic", "mock")
        or any(field.method in ("fixture", "mock") for field in r.fields.values())
        for r in (sheet.original, sheet.candidate)
    )
    findings = []

    def add(field, message, *, blocked=False, pose=None):
        findings.append(
            {
                "field": field,
                "message": message,
                "kind": "blocked" if blocked else "review",
                **({"pose": pose} if pose else {}),
            }
        )

    links = verify_links(sheet, survey, add)
    profiles = {}
    for key in ("original", "candidate"):
        record = getattr(sheet, key)
        check = inspect_record(record)
        profiles[key] = check
        for issue in check["issues"]:
            add(key + "." + issue["field"], issue["message"])
        if record.model and record.drawing_model and record.model != record.drawing_model:
            add(key + ".drawing_model", "选用型号与图签明确不一致", blocked=True)
        p = record.pattern
        if sheet.origin != "synthetic" and (
            record.source.kind in ("mock", "synthetic")
            or any(r.method in ("fixture", "mock") for r in record.fields.values())
        ):
            add(key + ".source", "含合成或 Mock 记录，不能作为实测证据")
        for prop in ("mount", "face", "datum", "name"):
            if _unknown(getattr(p, prop)):
                add(key + ".pattern." + prop, "缺少安装方式、方向、基准或封装名称")
        for prop, accepted, title in (
            ("mount", "top-smt", "安装方式"),
            ("face", "-X", "局部插接面"),
            ("datum", "land-center", "局部坐标基准"),
        ):
            value = getattr(p, prop)
            if not _unknown(value) and value != accepted:
                add(
                    key + ".pattern." + prop,
                    f"{title} {value} 超出本次核对范围，需要 {accepted}",
                    blocked=True,
                )
        for prop, feat in check["structure_checks"].items():
            if feat["message"]:
                add(key + ".pattern." + prop, feat["message"], blocked=True)
        if not p.pads:
            add(key + ".pattern.pads", "缺少实体焊盘表和引脚映射")
        if isinstance(p, AnchoredPattern):
            anchors = [r.number for r in p.pads if r.role == "anchor"]
            contacts = [r.number for r in p.pads if r.role == "contact"]
            if p.shields is not None and sorted(anchors) != sorted(p.shields):
                add(key + ".pattern.shields", "固定脚清单与实体 PAD 对应关系待核")
            required = {"power-6+4-smt": 4, "power-6+2-smt": 2}.get(p.family)
            if len(contacts) != 6 or required is None or len(anchors) != required:
                add(key + ".pattern.pads", "六个触点与独立固定脚数量或用途不完整")
            for pad in p.pads:
                if pad.hole in ("slot", "round") or pad.drill_mm is not None:
                    add(
                        key + ".pattern.pads",
                        f"{pad.number} 需要开孔或开槽，超出顶贴范围",
                        blocked=True,
                    )
                if pad.layer is not None and pad.layer != 1:
                    add(key + ".pattern.pads", f"{pad.number} 非顶层焊盘", blocked=True)
                if not _unknown(pad.shape) and pad.shape != "RECT":
                    add(
                        key + ".pattern.pads",
                        f"{pad.number} 不是矩形焊盘，需单独核对",
                        blocked=True,
                    )
    a, b = sheet.original.pattern, sheet.candidate.pattern
    for name in ("mount", "face", "datum"):
        left, right = getattr(a, name), getattr(b, name)
        if not _unknown(left) and not _unknown(right) and left != right:
            add("candidate.pattern." + name, f"安装或局部基准不同 · {left} / {right}", blocked=True)
    rows = compare_tables(a, b)
    for row in rows:
        prefix = f"{sheet.ref}.{row['pin']} 第 {row['occurrence']} 枚"
        if row["differences"]:
            add(
                "candidate.pattern.pads",
                prefix + " 不同 · " + "、".join(row["differences"]),
                blocked=True,
            )
        if row["missing"]:
            labels = {"association": "同号焊盘有多种可能对应，需逐枚核对实体", "count": "数量"}
            pending = "、".join(labels.get(k, k) for k in row["missing"])
            add("candidate.pattern.pads", prefix + " 待核 · " + pending)
    if sheet.original.model and sheet.original.model == sheet.candidate.model:
        add("candidate.model", "原件与候选为同一型号，不能算作换型")
    states = _geometry(sheet, profiles, add)
    independent = independent_margins(sheet, profiles)
    report_conflicts(independent, add)
    board = _check_copy(project, shell, sheet, add) if project is not None else None
    fixture = (sheet.copy_binding and sheet.copy_binding.synthetic_fixture) or (
        board and board.get("binding", {}).get("synthetic_fixture")
    )
    if sheet.copy_binding and sheet.copy_binding.ref != sheet.ref:
        add("copy_binding.ref", "量测位号和制表时不一致", blocked=True)
    if sheet.copy_binding and board is None:
        add("copy_binding", "仅有工程摘要。请通过 CLI 指定同一份独立副本和配套原壳进行复核")
    if board is None:
        add("project", "未提供已关闭的独立原板副本，无法核对实际端点和保护铜线")
    add("identity", "外部量测只读。需另核器件、封装、供应商、厂商图纸和原壳实测，不能据此写板。")
    travel = travel_study(sheet, profiles, independent, findings, limit, probe_mm=probe_mm)
    if message := travel["vertical"]["conflict"]:
        add("housing.limits.shared_height", message, blocked=True)
    blocked = any(f["kind"] == "blocked" for f in findings)
    return {
        "version": sheet.version,
        "mode": "read_only",
        "writable": False,
        "input_sha256": sha256(raw),
        "origin": "mixed"
        if ((simulated or fixture) and sheet.origin != "synthetic")
        or (links and sheet.origin == "synthetic")
        else sheet.origin,
        "catalogue": links,
        "ref": sheet.ref,
        "status": "blocked" if blocked else "review",
        "label": "明确冲突" if blocked else "证据不足",
        "findings": findings,
        "datum": physical_datum(sheet),
        "states": states,
        "travel": travel,
        "independent": independent,
        "pads": rows,
        "copy": board,
        "sources": {key: profile["record"]["source"] for key, profile in profiles.items()},
        "fields": {key: profile["rows"] for key, profile in profiles.items()},
        "models": {key: profile["record"]["model"] for key, profile in profiles.items()},
        "unit": "mm",
    }
