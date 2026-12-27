"""Read one explicitly supplied project copy and optional enclosure on the local disk.

The resulting sheet holds digests and scalar facts, never a path. An imported
sheet cannot make the server open a project. No review store, writer, generated
hardware library or editor command participates in this inspection.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from math import isclose

from pydantic import Field

from ..core.revision_meta import digest, sha256
from ..eda.eprj3 import Eprj3IO
from ..eda.port_exchange import MPN, instance
from ..mechanical.port import Placement
from .b5_installation import installation, shell_gaps
from .panel import read_shell, shell_fields
from .port_records import _Strict, port_conditions
from .store import StalePlan, file_hash, local_path, project_files, verify_project, verify_readback


class CopyBinding(_Strict):
    ref: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,31}$")
    project_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    shell_sha256: str | None = Field(pattern=r"^[0-9a-f]{64}$")
    synthetic_fixture: bool


@dataclass
class ReadCopy:
    design: object
    binding: CopyBinding
    fields: dict
    after: str | None = None


@contextmanager
def copy_inputs(project, shell, ref):
    board = Eprj3IO.project_root(local_path(project))
    manifest = project_files(board)
    before = digest(manifest)
    path = local_path(shell) if shell is not None else None
    if path and (
        path.suffix.lower() != ".json" or not path.is_file() or path.stat().st_size > 1024**2
    ):
        raise ValueError("原壳需为已关闭副本配套的本地 JSON，最大 1 MiB")
    raw = path.read_bytes() if path else None
    source = sha256(raw) if raw is not None else None
    try:
        fields = shell_fields(raw)
        design = Eprj3IO.read(board, measurements=fields.pop("component_measurements", None))
        verify_readback(design, manifest)
        binding = CopyBinding(
            ref=ref,
            project_sha256=before,
            shell_sha256=source,
            synthetic_fixture=design.project_name == "BoardFit-Synthetic-10",
        )
        observed = ReadCopy(design, binding, fields)
        yield observed
    finally:
        after = digest(verify_project(board, before))
        if path and file_hash(path) != source:
            raise StalePlan("核对期间原壳文件已变更。")
    observed.after = after


def board_observations(data):
    design, ref = data.design, data.binding.ref
    part = design.get_component(ref)
    if part is None or part.role != "connector":
        raise ValueError(f"{ref} 不在所选板中，或不能核定为接口器件")
    pos = Placement.on_board(part, design.board)
    box = design.board.bbox()
    return {
        "width_mm": box.width,
        "height_mm": box.height,
        "x_mm": pos.x,
        "y_mm": pos.y,
        "angle_deg": pos.angle,
        "layer": pos.layer,
    }


def inventory(data):
    """Observe the raw identity for diagnostics. read_identity still owns the write gate."""
    result = {}
    ref = data.binding.ref
    source = data.design._eprj3_source
    for doc in ("SCH_PAGE", "PCB"):
        uid, body, attrs, owned = instance(source.main(doc), ref)
        row = {"id": uid}
        for key in (
            "Value",
            MPN,
            "Device",
            "Symbol",
            "Footprint",
            "Unique ID",
            "Supplier Part",
            "LCSC",
            "Manufacturer",
            "3D Model",
        ):
            vals = [a.get("value") for a in owned if a.get("key") == key]
            value = attrs.get(key)
            inline = body.get("attrs") or {}
            if len(vals) > 1 or (key in inline and inline[key] != value):
                raise ValueError(f"{ref} 在 {doc} 的 {key} 重复或矛盾，请核对")
            if value is not None and not isinstance(value, str):
                raise ValueError(f"{ref} 在 {doc} 的 {key} 不是可核对的文字字段")
            # Full source material is never copied into the resulting worksheet.
            if key == "3D Model":
                row["3D Model"] = bool(value)
            else:
                row[key] = value or None
        result[doc] = row
    return result


def _stamped_model(data):
    parts = inventory(data)
    names = {p[MPN] or p["Value"] for p in parts.values()}
    return names.pop() if len(names) == 1 else None


def explicit_readings(fields, ref):
    """Never promote an estimate from the panel editor to a measurement."""
    record = {"board": {}, "opening": {}, "housing": {}, "conditions": None}
    if "board_thickness_mm" in fields:
        record["board"]["board_thickness_mm"] = fields["board_thickness_mm"]
    for k in (
        "wall_thickness_mm",
        "standoff_height_mm",
        "xy_fit_per_side_mm",
        "max_component_height_mm",
    ):
        if k in fields:
            record["housing"][k] = fields[k]
    if "enclosure_name" in fields:
        rows = [row for row in fields.get("side_cutouts", []) if row.get("designator") == ref]
        if rows:
            record["opening"] = {k: v for k, v in rows[0].items() if k != "designator"}
    else:
        rows = [row for row in fields.get("openings", []) if row.get("designator") == ref]
        if rows:
            row = rows[0]
            target = record["opening"]
            for k in ("width_mm", "height_mm", "edge", "z_bottom_mm"):
                if k in row:
                    target[k] = row[k]
            if row.get("edge"):
                target["center_along_edge_mm"] = row[
                    "y_mm" if row["edge"] in ("left", "right") else "x_mm"
                ]
    record["conditions"] = deepcopy(fields.get("connector_checks", {}).get(ref))
    return record


def observed_fields(data):
    fields = data.fields
    spec = None
    if data.binding.shell_sha256:
        parsed, _, _, _ = read_shell(data.design, fields)
        if "enclosure_name" in fields:
            spec = parsed
    record = explicit_readings(fields, data.binding.ref)
    record["board"] = {**board_observations(data), **record["board"]}
    return record, spec


def fill_from_copy(template, project, shell=None):
    from .b5_intake import InspectionSheet

    item = deepcopy(template)
    with copy_inputs(project, shell, item["ref"]) as data:
        observed, _ = observed_fields(data)
        binding = data.binding
        item["copy_binding"] = binding.model_dump()
        for section in ("board", "opening", "housing"):
            item[section] = observed[section]
        item["conditions"] = observed["conditions"]
        item["board"]["evidence"] = (
            "独立工程副本 " + binding.project_sha256 + "。板厚仅取另附壳体明示值。"
        )
        if binding.shell_sha256:
            item["housing"]["evidence"] = (
                "独立原壳记录 " + binding.shell_sha256 + "。尚未实测核验。"
            )
        if not item["original"]["model"]:
            item["original"]["model"] = _stamped_model(data) or ""
        if binding.synthetic_fixture and not item.get("receipts"):
            item["origin"] = "synthetic"
        return InspectionSheet.model_validate(item).model_dump()


def _compare(sheet, observed, add):
    results = []

    def compare(path, stated, actual):
        if isinstance(actual, dict):
            for k, v in actual.items():
                compare(path + "." + k, stated.get(k) if isinstance(stated, dict) else None, v)
            return
        if actual is None or path.endswith(".evidence"):
            return
        if stated is None:
            match = None
        elif type(actual) in (float, int) and type(stated) in (float, int):
            a, b = actual, stated
            if path.endswith(".angle_deg"):
                a, b = a % 360, b % 360
            match = isclose(a, b, rel_tol=0, abs_tol=1e-5)
        else:
            match = actual == stated
        results.append({"field": path, "sheet": stated, "observed": actual, "match": match})
        if match is False:
            add(path, f"量测表 {stated} 与原板或原壳明示值 {actual} 不符", blocked=True)
        elif match is None:
            add(path, f"原板或原壳已有 {actual}，量测表待填写")

    for k, item in observed.items():
        obj = getattr(sheet, k)
        compare(k, obj.model_dump() if obj else {}, item)
    return results


def compare_source(data, sheet, proof, add):
    spec = None
    actual = data.binding
    expected = sheet.copy_binding
    proof["binding"] = actual.model_dump()
    proof["binding_match"] = None if expected is None else actual == expected
    if expected is not None:
        for k in ("project_sha256", "shell_sha256", "ref", "synthetic_fixture"):
            a, b = getattr(expected, k), getattr(actual, k)
            if a == b:
                continue
            if k == "shell_sha256" and (not a or not b):
                add("copy_binding.shell_sha256", "原壳未绑定或未同时提供，请复核同一份壳体记录")
            else:
                add("copy_binding." + k, "副本、位号或壳体与制表时的摘要绑定不一致", blocked=True)
    try:
        observed, spec = observed_fields(data)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        if not actual.shell_sha256:
            raise
        add("housing", "独立原壳记录与板件未能对应 · " + str(exc), blocked=True)
        observed = {"board": board_observations(data)}
    proof["observed"] = observed["board"]
    proof["comparisons"] = _compare(sheet, observed, add)
    if actual.shell_sha256:
        missing = shell_gaps(spec, data.fields) if spec is not None else []
        proof["shell_complete"] = spec is not None and not missing
        if spec is None:
            add("housing", "未取得完整的原壳安装清单，未公开的尺寸不采用推算值")
        elif missing:
            for reason in missing:
                add("housing", reason)
        else:
            geometry = installation(
                data.design,
                spec,
                actual.ref,
                conditions=port_conditions(data.fields).get(actual.ref),
            )
            proof["installation"] = geometry
            for message in geometry["issues"]:
                add("housing", message, blocked=True)
            for message in geometry["pending"]:
                add("housing", message)
    rows = inventory(data)
    proof["attributes"] = rows
    for field in (
        "Value",
        MPN,
        "Device",
        "Footprint",
        "Unique ID",
        "Supplier Part",
        "LCSC",
        "Manufacturer",
    ):
        left, right = rows["SCH_PAGE"][field], rows["PCB"][field]
        if left != right:
            add(
                "original.identity",
                f"原理图和 PCB 的 {field} 不同或缺少一端",
                blocked=bool(left and right),
            )
    receipt = sheet.receipts.original if sheet.receipts else None
    for doc, row in rows.items():
        model = row[MPN] or row["Value"]
        if model and sheet.original.model and model != sheet.original.model:
            add(
                "original.model",
                f"{doc} 的型号 {model} 与所选 {sheet.original.model} 不符",
                blocked=True,
            )
        for field in ("LCSC", "Supplier Part"):
            code = row[field]
            if receipt and code and code != receipt.code:
                add(
                    "original.receipt",
                    f"{doc} 的 {field} 与所选料号 {receipt.code} 不符",
                    blocked=True,
                )
