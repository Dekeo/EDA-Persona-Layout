"""Parse EasyEDA's grouped TSV and compare pick-and-place against physical PCB readback."""

import csv
import io
import math
import re
from collections import defaultdict

from ..core.units import pcb_mil_to_mm
from ..sourcing.cost import part_number, population


def _rows(blob):
    if blob.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif b"\0" in blob[:80]:
        encoding = "utf-16-be" if blob[:1] == b"\0" else "utf-16-le"
    else:
        encoding = "utf-8-sig"
    text = blob.decode(encoding).strip()
    if not text:
        raise ValueError("empty table")
    delimiter = "\t" if "\t" in text.splitlines()[0] else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    headers = [re.sub(r"[\s_-]+", "", key.lower()) for key in next(reader)]
    if len(set(headers)) != len(headers):
        raise ValueError("duplicate column")
    for values in reader:
        if not values:
            continue
        if len(values) != len(headers):
            raise ValueError("incomplete row")
        yield dict(zip(headers, (v.strip() for v in values)))


def _get(row, *keys):
    for key in keys:
        if row.get(key):
            return row[key]
    raise ValueError("missing column " + keys[0])


def parse_bom(blob: bytes):
    rows = []
    for row in _rows(blob):
        number = _get(
            row, "supplierpart", "lcscpart", "lcscpart#", "lcsc", "嘉立创编号", "供应商编号", "料号"
        )
        refs = re.split(r"[,，;；\s]+", _get(row, "designator", "ref", "reference", "位号"))
        for ref in refs:
            if not ref:
                raise ValueError("empty designator")
            rows.append({"ref": ref, "lcsc_part": number})
    return rows


def _mm(raw):
    value = raw.strip().lower()
    if value.endswith("mil"):
        return pcb_mil_to_mm(float(value[:-3]))
    return float(value.removesuffix("mm"))


def parse_pnp(blob: bytes):
    rows = []
    for row in _rows(blob):
        ref = _get(row, "designator", "reference", "ref", "位号")
        side = _get(row, "layer", "side", "boardlayer", "板面", "层").lower()
        layer = {
            "t": "top",
            "top": "top",
            "toplayer": "top",
            "顶层": "top",
            "b": "bottom",
            "bottom": "bottom",
            "bottomlayer": "bottom",
            "底层": "bottom",
        }.get(side)
        native = "refx" in row and "refy" in row
        x, y = (
            _mm(
                _get(row, "ref" + axis)
                if native
                else _get(row, "mid" + axis, axis, axis + "(mm)", axis + "mm", "center" + axis)
            )
            for axis in ("x", "y")
        )
        angle = float(_get(row, "rotation", "angle", "角度", "旋转").removesuffix("°"))
        if not layer or not all(map(math.isfinite, (x, y, angle))):
            raise ValueError(f"{ref} 坐标或板面无效")
        rows.append(
            {
                "ref": ref,
                "x_mm": x,
                "y_mm": y,
                "angle_deg": angle % 360,
                "layer": layer,
                "anchor": "footprint" if native else "center",
                "lcsc_part": row.get("supplierpart") or row.get("lcscpart"),
            }
        )
    return rows


def compare_placement(design, readback, data, export, *, dnp_refs=(), offsets=None):
    """One explicit transform for both faces. Never auto-fit the bottom to conceal a mirror."""
    flags = population(design, dnp_refs)
    parts = {part.designator: part for part in readback.components}
    issues, checks = [], []
    tolerance, degrees = 0.05, 0.1
    origin = export.get("pnp_origin_mm", [0, 0])
    rotation = export.get("pnp_rotation", "ccw")
    if (
        rotation not in ("cw", "ccw")
        or not isinstance(origin, list)
        or len(origin) != 2
        or not all(type(v) in (float, int) and math.isfinite(v) for v in origin)
    ):
        return {"checks": checks, "issues": [{"code": "invalid_pnp_frame", "filename": "pnp.csv"}]}

    def problem(code, ref, filename):
        issues.append({"code": code, "ref": ref, "filename": filename})

    def group(filename, parser):
        entries = defaultdict(list)
        if filename not in data:
            return entries
        try:
            for row in parser(data[filename]):
                ref = row["ref"]
                entries[ref].append(row)
                if ref not in flags:
                    problem("unexpected_ref", ref, filename)
                if len(entries[ref]) == 2:
                    problem("duplicate_ref", ref, filename)
        except (ValueError, csv.Error, OverflowError):
            problem("unreadable_table", "", filename)
        return entries

    bom = group("bom.csv", parse_bom)
    pnp = group("pnp.csv", parse_pnp)
    for part in design.components:
        ref = part.designator
        number = part_number(design, part)
        status = flags[ref]
        check = {
            "ref": ref,
            "lcsc_part": number,
            "assembly": status,
            "exemption": status if status != "fitted" else None,
        }
        checks.append(check)
        if status != "mounting_hole":
            if not bom[ref] and status != "dnp" and "bom.csv" in data:
                problem("missing_bom", ref, "bom.csv")
            if any(row["lcsc_part"] != number for row in bom[ref]):
                problem("wrong_part", ref, "bom.csv")
        if status in ("dnp", "mounting_hole"):
            if pnp[ref]:
                problem("unexpected_placement", ref, "pnp.csv")
            continue
        if not pnp[ref]:
            if status == "fitted" and "pnp.csv" in data:
                problem("missing_placement", ref, "pnp.csv")
            continue
        if ref not in parts:
            problem("missing_readback", ref, "pnp.csv")
            continue
        saved = parts[ref]
        row = pnp[ref][0]
        if row["lcsc_part"] and row["lcsc_part"] != number:
            problem("wrong_part", ref, "pnp.csv")
        if row["layer"] != saved.layer:
            problem("wrong_layer", ref, "pnp.csv")
        px, py = saved.pcb_pos.x, saved.pcb_pos.y
        if row["anchor"] == "footprint":
            dx, dy = (offsets or {}).get(ref, (0, 0))
            if saved.layer == "bottom":
                dx = -dx
            angle = math.radians(saved.pcb_rotation)
            px -= pcb_mil_to_mm(dx * math.cos(angle) - dy * math.sin(angle))
            py -= pcb_mil_to_mm(dx * math.sin(angle) + dy * math.cos(angle))
        x, y = row["x_mm"] + origin[0], row["y_mm"] + origin[1]
        angle = row["angle_deg"] if rotation == "ccw" else -row["angle_deg"]
        angle_error = abs((angle - saved.pcb_rotation + 180) % 360 - 180)
        error = math.hypot(x - px, y - py)
        check.update(
            expected=[px, py, saved.pcb_rotation, saved.layer],
            actual=[x, y, angle % 360, row["layer"]],
            anchor=row["anchor"],
            deviation_mm=error,
            angle_error_deg=angle_error,
            tolerance_mm=tolerance,
            angle_tolerance_deg=degrees,
        )
        if error > tolerance:
            board = readback.board.bbox()
            reflected = (
                min(
                    math.hypot(x + px - axis, y - py)
                    for axis in (2 * origin[0], board.min_x + board.max_x)
                )
                <= tolerance
                or min(
                    math.hypot(x - px, y + py - axis)
                    for axis in (2 * origin[1], board.min_y + board.max_y)
                )
                <= tolerance
            )
            code = "bottom_mirror" if saved.layer == "bottom" and reflected else "position_mismatch"
            problem(code, ref, "pnp.csv")
        if angle_error > degrees:
            problem("angle_mismatch", ref, "pnp.csv")
    return {"checks": checks, "issues": issues, "origin_mm": origin, "rotation": rotation}
