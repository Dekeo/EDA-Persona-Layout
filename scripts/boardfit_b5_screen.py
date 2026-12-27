"""Recount a previously archived local catalogue without opening a client.

Use --archive to point to an existing B4 receipt set. Never performs a lookup,
opens a supplier link, or creates a board. Outputs must be new and independent.
"""

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from io import StringIO
from pathlib import Path

from eda_persona_layout.boardfit.b5_catalogue_evidence import (
    group_terminals,
    structure_observations,
    structure_summary,
)
from eda_persona_layout.boardfit.b5_drawings import (
    drawing_for,
    grid_totals,
    supplemental_check,
    usb4125_grid,
)
from eda_persona_layout.boardfit.b5_reference import panel_sources
from eda_persona_layout.boardfit.b5_survey_view import (
    PAIRS,
    SURVEY_FILES,
    candidate_csv,
    load_catalogue,
)
from eda_persona_layout.boardfit.port_alignment import survey_alignment
from eda_persona_layout.boardfit.port_survey import compare_pair, pad_inventory, read_footprint
from eda_persona_layout.boardfit.store import file_hash, local_path, output_path
from eda_persona_layout.core.revision_meta import digest, sha256

if __package__:
    from . import boardfit_b4_real_ports as b4
else:
    import boardfit_b4_real_ports as b4


CONTACT_NUMBERS = {"A5", "B5", "A9", "B9", "A12", "B12"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(items):
    result = dict(items)
    require(len(result) == len(items), "回执包含重复键")
    return result


def check_link(device, code):
    props = device["otherProperty"]
    require(
        props["Supplier"] == "LCSC"
        and all(
            device[key]["uuid"] == props[key.title()] == device[key + "Uuid"]
            for key in ("symbol", "footprint")
        ),
        f"{code} 器件内的供应商、符号或封装关联不一致",
    )


class Archive:
    """Pin files by their actual bytes. Resolve receipt names inside library/ only."""

    def __init__(self, root):
        self.base = local_path(root)
        self.hashes = {}
        self.receipts = {}

    def read(self, filename, *, expected=None):
        path = local_path(self.base / filename)
        require(path.is_relative_to(self.base), "超出本地资料目录")
        data = path.read_bytes()
        checksum = sha256(data)
        if expected is not None:
            require(checksum == expected, f"{filename} 摘要不符")
        require(self.hashes.setdefault(filename, checksum) == checksum, "筛查期间资料改变")
        return data

    def doc(self, filename):
        return json.loads(self.read(filename), object_pairs_hook=unique)

    def receipt(self, name, expected=None):
        require(re.fullmatch(r"[A-Za-z0-9_-]+\.json", name), "无效回执文件名")
        key = "library/" + name
        if key not in self.receipts:
            raw = self.read(key, expected=expected)
            value = json.loads(raw, object_pairs_hook=unique)
            require(value["ok"] is True, f"{name} 不是成功回执")
            self.receipts[key] = value["value"]
        if expected is not None:
            require(self.hashes[key] == expected, f"{name} 摘要不符")
        return self.receipts[key]

    def geometry(self, row):
        values = self.receipt(row["geometry_receipt"], row["geometry_sha256"])
        lookup = unique(values)
        uid = row["uuid"]
        data = lookup[uid]
        require(
            data["uuid"] == uid and len(data["pads"]) == int(row["pad_count"]),
            f"{row['code']} 封装身份或焊盘数量不符",
        )
        return data

    def identity(self, row):
        references = row["search_receipts"].split("|")
        found = set()
        aliases = []
        hints = defaultdict(set)
        for name in references:
            matches = [
                d
                for d in self.receipt(name)["devices"]
                if d["otherProperty"].get("Supplier Part") == row["code"]
            ]
            require(len(matches) == 1, f"{row['code']} 未找到唯一检索记录 {name}")
            device = matches[0]
            check_link(device, row["code"])
            info = device["otherProperty"]
            require(
                device["footprintUuid"] == row["uuid"]
                and info["Connector Type"] == "Type-C"
                and info["Number of Contacts"] == "6P"
                and all(
                    (info.get(k) or "") == row[col]
                    for k, col in (
                        ("Manufacturer Part", "model"),
                        ("Manufacturer", "manufacturer"),
                        ("Mounting Type", "mount"),
                        ("Datasheet", "catalogue"),
                    )
                ),
                f"{row['code']} 检索与目录不符 {name}",
            )
            found.add((device["uuid"], device["symbolUuid"], device["libraryUuid"]))
            if device["footprintName"] != row["footprint"]:
                aliases.append({"receipt": name, "name": device["footprintName"]})
            for key in (
                "Length",
                "Gender",
                "Center Height",
                "Current Rating-Power",
                "Voltage Rating",
            ):
                if info.get(key) and info[key] not in ("-", "--"):
                    hints[key].add(info[key])
        require(len(found) == 1, f"{row['code']} 器件或符号 UUID 出现分歧")
        uid, symbol, library = found.pop()
        return {
            "device_uuid": uid,
            "supplier": "LCSC",
            "symbol_uuid": symbol,
            "library_uuid": library,
            "catalogue_hints": {k: sorted(v) for k, v in hints.items()},
            "search_receipts": references,
            "name_discrepancies": aliases,
        }

    def drawings(self):
        result = {}
        for file in sorted(local_path(self.base / "sources").glob("*.pdf")):
            filename = "sources/" + file.name
            record = self.doc("sources/" + file.stem + ".json")
            raw = self.read(filename, expected=record["sha256"])
            require(
                raw.startswith(b"%PDF-") and len(raw) == record["length"], f"{filename} 文件不符"
            )
            result[file.stem] = record["sha256"]
        return result

    def cross_index(self, models):
        """Read sidecars separately. Never import a non-catalogue part or retry a request."""
        uuid_to_row = {row["uuid"]: row for row in models.values()}
        geometries = {}
        search_ids = defaultdict(set)
        kinds = Counter()
        additional = set()
        material_hits = 0
        for path in sorted(local_path(self.base / "library").glob("*.json")):
            require(re.fullmatch(r"[A-Za-z0-9_-]+\.json", path.name), "回执文件名无效")
            doc = self.doc("library/" + path.name)
            if "ok" not in doc and {"uuid", "pads", "bodyBBox"} <= doc.keys():
                kinds["geometry_copy"] += 1
                uid = doc["uuid"]
                require(geometries.setdefault(uid, doc) == doc, "同一 UUID 的缓存几何不一致")
                if uid in uuid_to_row:
                    require(doc == uuid_to_row[uid]["geometry"], f"缓存与几何回执不符 {uid}")
                continue
            if doc.get("ok") is not True:
                kinds["old_request_unsuccessful"] += 1
                continue
            value = doc["value"]
            if value is None:
                kinds["empty_value"] += 1
                continue
            if isinstance(value, dict) and "devices" in value:
                devices = value["devices"]
                kinds["search"] += 1
            elif isinstance(value, list) and all(isinstance(v, dict) for v in value) and value:
                devices = value
                kinds["device_list"] += 1
            elif isinstance(value, list):
                kinds["batch_geometry"] += 1
                continue
            elif isinstance(value, dict) and "source" in value:
                kinds["source"] += 1
                continue
            else:
                kinds["other"] += 1
                continue
            for device in devices:
                props = device["otherProperty"]
                code = props.get("Supplier Part")
                search_ids[device["footprintUuid"]].add(code)
                if code in models:
                    r = models[code]
                    require(
                        device["uuid"] == r["device_uuid"]
                        and device["footprintUuid"] == r["uuid"]
                        and device["symbolUuid"] == r["symbol_uuid"],
                        f"{code} 额外索引与目录器件绑定不一致",
                    )
                    material_hits += 1
                elif (
                    props.get("Connector Type") == "Type-C"
                    and props.get("Number of Contacts") == "6P"
                    and code
                ):
                    additional.add(code)
        matched = geometries.keys() & uuid_to_row.keys()
        unrelated = geometries.keys() - uuid_to_row.keys()
        count = Counter()
        for uid in unrelated:
            record = pad_inventory(geometries[uid])
            if record["class"].startswith("top_only") and record["pad_count"] in (6, 8, 10):
                count[str(record["pad_count"])] += 1
        return {
            "files": sum(kinds.values()),
            "types": dict(kinds),
            "catalogue_geometry_matches": len(matched),
            "catalogue_geometry_not_duplicated": len(uuid_to_row) - len(matched),
            "other_geometry_copies": len(unrelated),
            "other_top_by_pad_count": dict(sorted(count.items())),
            "other_geometry_with_device": sum(bool(search_ids[u] - {None}) for u in unrelated),
            "identity_hits_including_lists": material_hits,
            "uncatalogued_type_c_6p": sorted(additional),
            "note": (
                "额外扫描本机 library 中的 JSON。独立几何副本与批量回执分别统计。"
                "批量回执文件包括非目标料号。目录外只在检索字段同时为 Type-C 与 6P 时另列。"
                "历史失败及空回执不补查、不当作本轮检索或料号。"
            ),
        }

    def verify_unchanged(self):
        for name, expected in self.hashes.items():
            require(
                file_hash(local_path(self.base / name)) == expected, f"筛查期间 {name} 发生变化"
            )


def review_row(data, item, geometry, pinned, drawings):
    """Inventory only. A source footprint proves neither assembly fit nor pin use."""
    code = item["code"]
    identity = data.identity(item)
    inventory = pad_inventory(geometry)
    row = {
        k: item[k]
        for k in (
            "code",
            "model",
            "manufacturer",
            "mount",
            "footprint",
            "uuid",
            "geometry_receipt",
            "geometry_sha256",
        )
    }
    row.update(identity, **inventory, geometry=geometry, write_allowed=False)
    structure = None
    files = {}
    for kind in ("device", "meta", "land", "symbol"):
        name = f"{kind}-{code}.json"
        if local_path(data.base / "library" / name, must_exist=False).exists():
            value = data.receipt(name)
            files[kind] = name
            if kind == "land":
                structure = read_footprint(value, geometry)
            elif kind == "device":
                props = value["otherProperty"]
                check_link(value, code)
                require(
                    value["uuid"] == identity["device_uuid"]
                    and value["libraryUuid"] == identity["library_uuid"]
                    and value["symbolUuid"] == identity["symbol_uuid"]
                    and value["footprintUuid"] == item["uuid"]
                    and props["Supplier Part"] == code
                    and props["Manufacturer"] == item["manufacturer"]
                    and props["Manufacturer Part"] == item["model"],
                    f"{code} 器件关联不一致",
                )
    row.update(library_receipts=files, source_stream=structure)
    row["drawing"] = drawing_for(row, drawings)
    row["circles_mil"] = None
    row["edge_mil"] = None
    row["features_verified"] = False
    row["drawing_check"] = supplemental_check(row["drawing"], geometry)
    row["symbol_pins"] = None
    if code in pinned:
        reference = pinned[code]
        check = b4.drawing_review(code, reference)
        check.pop("source", None)
        row.update(
            circles_mil=reference["locator_circles_mil"],
            edge_mil=reference["edge_cutout_mil"],
            drawing_check=check if row["drawing"] else None,
            symbol_pins=reference["pins"],
            features_verified=True,
        )
    row["structure"] = structure_observations(row)
    if layout := usb4125_grid(row["drawing"], geometry, row["drawing_check"]):
        row["drawing_check"]["additional_grid"] = layout
    row["terminal_groups"] = group_terminals(row)
    pads = geometry["pads"]
    row["unassigned_additional_pads"] = (
        [
            {"id": pad["padId"], "number": pad["padNumber"], "function": None, "board_net": None}
            for pad in pads
            if pad["padNumber"] not in CONTACT_NUMBERS
        ]
        if CONTACT_NUMBERS.issubset({p["padNumber"] for p in pads})
        else None
    )
    missing = [
        "原板 J1 身份与实际逐脚网络",
        "原壳开孔、板厚、支柱实测与公差",
        "原点到插接面的基准变换、轴高及公差",
        "有效插深、止挡与线缆包胶扫掠",
    ]
    conflicts = []
    if not item["mount"]:
        missing.append("安装方向")
    elif item["mount"] != "Surface Mount, Right Angle":
        conflicts.append(f"安装方式 {item['mount']} 超出顶贴卧式范围")
    if "Gender" not in identity["catalogue_hints"]:
        missing.append("公母类型证明")
    elif "Male" in identity["catalogue_hints"]["Gender"]:
        conflicts.append("目录标为公头")
    if not row["drawing"]:
        missing.append("该型号独立厂商图纸")
    elif not row["drawing_check"]:
        missing.append("图纸与封装逐项核对")
    elif row["drawing"]["match"] in ("model_conflict", "description_conflict"):
        conflicts.append(row["drawing"]["note"])
        missing.append("与该型号及用途一致的厂商图纸")
    elif row["drawing"]["match"] == "manufacturer_unverified":
        missing.append(row["drawing"]["note"])
    if not files.get("device"):
        missing.append("器件完整回执及供应商关联")
    if not files.get("symbol"):
        missing.append("符号引脚功能与映射")
    if not structure:
        missing.append("完整封装源流")
    elif row["structure"]["other_conductive_or_drill"] or row["structure"]["special_pads"]:
        missing.append("另有内层、铜层、孔图元或分层焊盘，需逐实体核定适用性")
    if not row["features_verified"]:
        missing.append("图纸确认的定位孔、槽孔及板边切口要求")
    if len(pads) > 6:
        missing.append("固定脚功能、屏蔽归属与板上实际网络")
    if inventory["class"] != "top_only_rectangles":
        conflicts.append("存在钻孔、非顶层或非矩形焊盘，超出当前写入范围")
    elif len(pads) not in (6, 8, 10):
        conflicts.append("超出可核对的触点和固定脚组合")
    if row["circles_mil"]:
        conflicts.append("存在独立定位孔")
    if row["edge_mil"]:
        conflicts.append("存在板边切口")
    if row["drawing_check"]:
        check = row["drawing_check"]
        if (
            check["outside_tolerance"]
            or check["contact_labels_match"] is False
            or check.get("additional_grid", {}).get("outside_tolerance")
        ):
            if row["drawing"]["match"] == "manufacturer_unverified":
                missing.append("同名图纸与库尺寸不一致，需先确认版本和适用性")
            else:
                conflicts.append("厂商图纸与库的标注或焊盘尺寸矛盾")
        if check.get("tabs_checked") is False:
            conflicts.append("库固定脚类型与需核对的结构不同")
        if code == "C3034192" and any(
            pad.get("holeType") != "ROUND" for pad in pads if pad["padNumber"] in CONTACT_NUMBERS
        ):
            conflicts.append("图纸第 1 页要求圆孔，库中触点孔型不符")
        if check["caveats"]:
            missing.append(check["caveats"])
    if identity["name_discrepancies"]:
        missing.append("封装名称与检索回执有差异，核实库版本")
    row.update(missing=missing, conflicts=conflicts, status="blocked" if conflicts else "review")
    return row


def screen(archive):
    data = Archive(archive)
    survey = data.doc("survey-summary.json")
    old = data.doc("smt-screen.json")
    raw = data.read("catalogue.csv", expected=survey["csv_sha256"])
    table = list(csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline="")))
    require(table and len({row["code"] for row in table}) == len(table), "重复料号或清单为空")
    require(
        all(
            re.fullmatch(r"C[0-9]+", r["code"]) and re.fullmatch(r"[0-9a-f]{32}", r["uuid"])
            for r in table
        ),
        "料号或 UUID 无效",
    )
    drawings = data.drawings()
    for code in b4.DRAWINGS:
        for kind in ("device", "meta", "land", "symbol"):
            data.receipt(f"{kind}-{code}.json")
    pinned = b4.samples(local_path(data.base / "library"))
    models = {}
    footprints = {}
    for row in table:
        geom = data.geometry(row)
        require(footprints.setdefault(row["uuid"], geom) == geom, "同一 UUID 的几何回执不一致")
        models[row["code"]] = review_row(data, row, geom, pinned, drawings)
    pairs = [compare_pair(models[a], models[b]) for a, b in PAIRS if a in models and b in models]
    groups = defaultdict(list)
    for row in models.values():
        if row["class"].startswith("top_only"):
            groups[row["pad_signature"]].append(row["code"])
    counts = Counter(len(g["pads"]) for g in footprints.values())
    inventory = {uid: pad_inventory(g) for uid, g in footprints.items()}
    top = {u: r for u, r in inventory.items() if r["class"].startswith("top_only")}
    top_counts = Counter(r["pad_count"] for r in top.values())
    prior = {r["uuid"]: (r["pads"], r["layers_and_holes"]) for r in old["top_only"] + old["other"]}
    actual = {u: (v["pad_count"], v["class"]) for u, v in inventory.items()}
    changes = sorted(k for k in set(prior) | set(actual) if prior.get(k) != actual.get(k))
    discrepancies = {
        k: {"previous": survey[k], "observed": observed}
        for k, observed in (
            ("type_c_6p_codes", len(table)),
            ("type_c_6p_uuids", len(footprints)),
            ("per_pad_count", {str(k): v for k, v in counts.items()}),
        )
        if observed != survey[k]
    }
    summary = {
        "scope": "只读核验所提供的本地 Type-C 6P 目录。未重新查库，范围不涵盖所有市场料号。",
        "criteria": "逐料号校验检索与几何摘要，按完整 UUID 去重。顶层且 PAD 本身无钻孔不表示没有独立孔槽。所有真实件禁止写入。",
        "catalogue_sha256": survey["csv_sha256"],
        "codes": len(table),
        "unique_footprints": len(footprints),
        "geometry_receipts": len({r["geometry_receipt"] for r in table}),
        "rows_hash_checked": len(models),
        "search_hits_checked": sum(len(r["search_receipts"]) for r in models.values()),
        "search_receipts": len({s for r in models.values() for s in r["search_receipts"]}),
        "name_discrepancies": [r["code"] for r in models.values() if r["name_discrepancies"]],
        "source_footprints": sum(bool(r["source_stream"]) for r in models.values()),
        "source_structure": structure_summary(models.values()),
        "archive_cross_index": data.cross_index(models),
        "verified_drawing_files": len(drawings),
        "panel_sources": panel_sources(drawings),
        "direct_axis_sources": panel_sources(drawings, receiver="USB4135"),
        "compared_b4_drawings": sum(bool(models[code]["drawing_check"]) for code in pinned),
        "drawing_links": {
            "extended_land_schedules": grid_totals(models.values()),
            "codes": sum(bool(r["drawing"]) for r in models.values()),
            "documents": len({r["drawing"]["sha256"] for r in models.values() if r["drawing"]}),
            "basis": dict(Counter(r["drawing"]["match"] for r in models.values() if r["drawing"])),
            "interpreted_by_agent": "按本机图签和订购表复核，非用户确认。保留型号、厂家和描述矛盾。",
            "supplemental": {
                r["code"]: {
                    "count": len(r["drawing_check"]["dimensions"]),
                    "outside": r["drawing_check"]["outside_tolerance"],
                }
                for r in models.values()
                if r["code"] not in pinned and r["drawing_check"]
            },
        },
        "by_pad_count": dict(sorted(counts.items())),
        "top_only_footprints": len(top),
        "top_by_pad_count": dict(sorted(top_counts.items())),
        "top_only_codes": sum(len(v) for v in groups.values()),
        "top_pad_equivalence_classes": [codes for codes in groups.values() if len(codes) > 1],
        "status_counts": dict(Counter(r["status"] for r in models.values())),
        "comparison_differences": {"by_footprint": changes, "summary": discrepancies},
        "route": "B",
        "real_write_count": 0,
        "confirmed_physical_fit": False,
        "reason": "缺原板与旧壳实测基准。首选料号尚不能同时确认完整封装、符号、固定脚网络与插接基准。",
    }
    alignment = survey_alignment(models.values())
    summary["alignment"] = alignment["summary"]
    data.verify_unchanged()
    return summary, list(models.values()), pairs, data.hashes, alignment


def write_result(directory, result):
    summary, models, pairs, hashes, alignment = result
    directory.mkdir(parents=True, exist_ok=False)
    for name, contents in (
        ("筛查摘要", summary),
        ("候选明细", models),
        ("配对复算", pairs),
        ("来源摘要", hashes),
        ("全配准", alignment),
    ):
        (directory / (name + ".json")).write_text(
            json.dumps(contents, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
    (directory / "候选表.csv").write_bytes(candidate_csv(models))
    manifest = {name: file_hash(directory / name) for name in SURVEY_FILES}
    (directory / "目录清单.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def verify_result(directory, result):
    """Recreate the facts from the archive. Its paths never come from a report."""
    root = local_path(directory)
    actual = load_catalogue(root)
    observed = actual["file_hashes"]
    documents = [name for name in SURVEY_FILES if name.endswith(".json")]
    for name, expected in zip(documents, result, strict=True):
        content = local_path(root / name).read_bytes()
        require(sha256(content) == observed[name], "核验期间筛查结果发生变化")
        # JSON coerces integer histogram keys to strings.
        normalized = json.loads(json.dumps(expected, ensure_ascii=False, allow_nan=False))
        require(digest(json.loads(content)) == digest(normalized), f"{name} 与本机归档复算不符")
    require(sha256(candidate_csv(result[1])) == observed["候选表.csv"], "候选 CSV 与本机归档不符")
    return {
        "codes": len(result[1]),
        "source_files": len(result[3]),
        "files_checked": len(observed),
        "real_write_count": sum(row["write_allowed"] for row in result[1]),
        "sha256": file_hash(local_path(root / "目录清单.json")),
        "scope": "重新读取所选本机资料，核对目录、全量明细、CSV、配对与配准结果。未查询外部库。",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path, help="本机归档，仅读取")
    parser.add_argument("--out", required=True, type=Path, help="生成用新目录，复验用既有筛查目录")
    parser.add_argument(
        "--verify", action="store_true", help="从原始本机归档重算，仅读取既有筛查目录"
    )
    args = parser.parse_args()
    archive = local_path(args.archive)
    if args.verify:
        print(json.dumps(verify_result(args.out, screen(archive)), ensure_ascii=False, indent=2))
        return
    out = output_path(args.out)
    require(not out.exists() and not out.is_relative_to(archive), "请使用资料目录以外的新目录")
    result = screen(archive)
    write_result(out, result)
    print(json.dumps(result[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
