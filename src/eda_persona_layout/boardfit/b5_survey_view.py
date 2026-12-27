"""Build a bounded, read-only browser view of the locally checked B5 inventory."""

import csv
import json
import re
from collections import Counter, defaultdict
from io import StringIO

from ..core.revision_meta import digest, sha256
from .b5_catalogue_evidence import (
    group_terminals,
    outline_segments,
    structure_observations,
    structure_summary,
)
from .b5_drawings import drawing_for, grid_totals, supplemental_check, usb4125_grid
from .b5_reference import panel_example, reference_excerpt
from .b5_shortlist import shortlist
from .b5_span import span_packet
from .port_alignment import survey_alignment
from .port_survey import compare_pair, pad_inventory
from .store import file_hash, local_path

SURVEY_FILES = (
    "筛查摘要.json",
    "候选明细.json",
    "配对复算.json",
    "来源摘要.json",
    "全配准.json",
    "候选表.csv",
)


PAIRS = (
    ("C2688790", "C2919646"),
    ("C2688790", "C2689836"),
    ("C2919646", "C2689836"),
    ("C18357553", "C2927027"),
    ("C19274013", "C22447379"),
    ("C19274013", "C42463335"),
    ("C22447379", "C42463335"),
    ("C2880644", "C2686967"),
    ("C3034190", "C3034188"),
    ("C3151650", "C5246813"),
)


def candidate_csv(models):
    """Human-readable companion to the complete JSON observations."""
    table = StringIO(newline="")
    writer = csv.writer(table)
    writer.writerow(
        [
            "料号",
            "型号",
            "制造商",
            "安装方式",
            "封装 UUID",
            "焊盘数",
            "判据",
            "结论",
            "冲突",
            "缺证",
            "几何回执",
            "SHA-256",
        ]
    )
    for row in models:
        fields = [
            row[k] for k in ("code", "model", "manufacturer", "mount", "uuid", "pad_count", "class")
        ]
        fields.extend(
            [
                "明确冲突" if row["conflicts"] else "证据不足",
                " / ".join(row["conflicts"]),
                " / ".join(row["missing"]),
                row["geometry_receipt"],
                row["geometry_sha256"],
            ]
        )
        writer.writerow(
            [
                "'" + str(v) if str(v).lstrip().startswith(("=", "+", "-", "@")) else v
                for v in fields
            ]
        )
    return table.getvalue().encode("utf-8-sig")


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _feature_paths(paths):
    if paths is None:
        return None
    lines = []
    for path in paths.values():
        if any(v != "L" and type(v) not in (float, int) for v in path):
            continue
        coords = [v for v in path if v != "L"]
        if len(coords) >= 4 and len(coords) % 2 == 0:
            lines.append(coords)
    return lines


def _part(r):
    box = r["geometry"]["bodyBBox"]
    source = r["source_stream"]
    return {
        **{
            k: r[k]
            for k in (
                "code",
                "model",
                "manufacturer",
                "mount",
                "uuid",
                "geometry_sha256",
                "geometry_receipt",
                "pad_count",
                "status",
                "missing",
                "conflicts",
                "circles_mil",
                "repeated_numbers",
                "features_verified",
                "unassigned_additional_pads",
                "device_uuid",
                "symbol_uuid",
                "structure",
                "terminal_groups",
                "drawing",
                "drawing_check",
            )
        },
        "excerpt": False,
        "write_allowed": False,
        "top_only": r["class"].startswith("top_only"),
        "class": r["class"],
        "library": sorted(r["library_receipts"]),
        "source_sha256": source["source_sha256"] if source else None,
        "drawing_round_hole_mm": 0.8 if (r["drawing"] or {}).get("name") == "HYCW243" else None,
        "outline": outline_segments(source),
        "graphic_counts": source["graphic_counts"] if source else None,
        "other_graphics": source["features"] if source else None,
        "edges_mil": _feature_paths(r["edge_mil"]),
        "bbox_mil": [box[k] for k in ("minX", "minY", "maxX", "maxY")],
        "pads": [
            {
                "id": p["padId"],
                "pin": p["padNumber"],
                "x": p["x"],
                "y": p["y"],
                "w": p["width"],
                "h": p["height"],
                "angle": p["rotation"],
                "shape": p["shape"],
                "bbox_mil": [p["bbox"][k] for k in ("minX", "minY", "maxX", "maxY")],
                "top": p["layerIds"] == [1],
                "plated": p["plated"],
                "source_hole": source["hole_records"][p["padId"]] if source else None,
                "hole": p.get("holeType"),
                "slot": p.get("slotSize"),
                "diameter": p.get("holeDiameter"),
            }
            for p in r["geometry"]["pads"]
        ],
    }


def check_counts(summary, rows, hashes, drawings):
    """Recount code-level and UUID-level statistics separately."""
    footprints, groups = {}, defaultdict(list)
    receipts = set()
    hits = 0
    for row in rows:
        uid = row["uuid"]
        _require(
            bool(re.fullmatch(r"C[0-9]+", row["code"]))
            and bool(re.fullmatch(r"[0-9a-f]{32}", uid)),
            "料号或封装 UUID 无效",
        )
        g = row["geometry"]
        _require(footprints.setdefault(uid, g) == g, "同一 UUID 的几何记录不一致")
        if row["class"].startswith("top_only"):
            groups[row["pad_signature"]].append(row["code"])
        hits += len(row["search_receipts"])
        receipts.update(row["search_receipts"])
    stats = [pad_inventory(g) for g in footprints.values()]
    top = [s for s in stats if s["class"].startswith("top_only")]
    docs = [r["drawing"] for r in rows if r["drawing"]]
    linked = summary["drawing_links"]
    _require(
        summary["by_pad_count"] == Counter(str(s["pad_count"]) for s in stats)
        and summary["top_by_pad_count"] == Counter(str(s["pad_count"]) for s in top)
        and summary["top_only_footprints"] == len(top)
        and summary["top_only_codes"] == sum(map(len, groups.values()))
        and summary["top_pad_equivalence_classes"] == [q for q in groups.values() if len(q) > 1]
        and summary["source_footprints"] == sum(bool(r["source_stream"]) for r in rows)
        and summary["name_discrepancies"] == [r["code"] for r in rows if r["name_discrepancies"]]
        and summary["search_hits_checked"] == hits
        and summary["search_receipts"] == len(receipts)
        and all("library/" + name in hashes for name in receipts)
        and summary["verified_drawing_files"] == len(drawings)
        and linked["codes"] == len(docs)
        and linked["documents"] == len({d["sha256"] for d in docs})
        and linked["basis"] == Counter(d["match"] for d in docs)
        and summary["route"] == "B",
        "料号、封装分组、图纸或回执统计与明细不符",
    )


def checked_catalogue(data):
    summary, rows, pairs, hashes, all_pairs = data
    by_code = {r["code"]: r for r in rows}
    _require(
        len(by_code) == len(rows) == summary["codes"] == summary["rows_hash_checked"]
        and len({r["uuid"] for r in rows}) == summary["unique_footprints"]
        and len({r["geometry_receipt"] for r in rows}) == summary["geometry_receipts"]
        and summary["catalogue_sha256"] == hashes["catalogue.csv"]
        and summary["status_counts"] == Counter(r["status"] for r in rows)
        and summary["real_write_count"] == 0
        and summary["confirmed_physical_fit"] is False,
        "本地筛查摘要与明细不符",
    )
    drawings = {
        k.split("/", 1)[1].rsplit(".", 1)[0]: v
        for k, v in hashes.items()
        if k.startswith("sources/") and k.lower().endswith(".pdf")
    }
    panel = panel_example(drawings)
    check_counts(summary, rows, hashes, drawings)
    _require(
        summary["drawing_links"].get("extended_land_schedules") == grid_totals(rows),
        "附加推荐尺寸的计数不符",
    )
    _require(
        summary.get("source_structure") == structure_summary(rows),
        "完整封装的结构统计不一致，请重新筛查",
    )
    _require(
        panel["source_records"] == summary.get("panel_sources")
        and panel["direct_axis"]["source_records"] == summary.get("direct_axis_sources"),
        "面板算例与本机图纸回执不符，请重新筛查",
    )
    for row in rows:
        g = row["geometry"]
        doc = drawing_for(row, drawings)
        _require(doc == row["drawing"], "图纸哈希或型号不一致，请重新筛查本机资料")
        if extra := supplemental_check(doc, g):
            _require(row["drawing_check"] == extra, "图纸尺寸与几何回执复算不一致")
        check = row["drawing_check"]
        _require(
            (check or {}).get("additional_grid") == usb4125_grid(doc, g, check),
            "固定脚附加对照与图纸不符",
        )
        _require(
            row["uuid"] == g["uuid"]
            and row["geometry_sha256"] == hashes["library/" + row["geometry_receipt"]]
            and all(row[k] == v for k, v in pad_inventory(g).items())
            and row["terminal_groups"] == group_terminals(row)
            and row["structure"] == structure_observations(row)
            and row["write_allowed"] is False
            and row["status"] == ("blocked" if row["conflicts"] else "review")
            and row["missing"],
            "筛查明细、SHA-256 或只读状态不一致",
        )
    expected = [(a, b) for a, b in PAIRS if a in by_code and b in by_code]
    _require([(p["from"], p["to"]) for p in pairs] == expected, "缺少指定配对或次序不一致")
    for pair in pairs:
        _require(
            pair == compare_pair(by_code[pair["from"]], by_code[pair["to"]]),
            "孔位或判据与配对复算不符",
        )
    _require(
        digest(all_pairs) == digest(survey_alignment(rows))
        and summary["alignment"] == all_pairs["summary"],
        "全目录配准与筛查明细不符",
    )
    _require(any("holes" in pair for pair in pairs), "缺少定位孔对比依据")
    items = [_part(r) for r in rows]
    return {
        "full": True,
        "summary": summary,
        "items": items,
        "shortlist": shortlist(items, all_pairs["pairs"]),
        "spans": span_packet(items, all_pairs["pairs"]),
        "pairs": pairs,
        "aligned": all_pairs["pairs"],
        "shared": all_pairs["shared"],
        "panel": panel,
        "scope": summary["scope"],
    }


def load_catalogue(folder=None):
    if folder is None:
        return reference_excerpt()
    root = local_path(folder)

    def unique(pairs):
        row = dict(pairs)
        _require(len(row) == len(pairs), "筛查 JSON 出现重名字段")
        return row

    def invalid_number(_):
        raise ValueError("筛查 JSON 包含非有限数值")

    def get(name):
        p = local_path(root / name)
        if not p.is_file() or p.stat().st_size > 12 * 1024**2:
            raise ValueError("请选择完整的本机 B5 筛查目录")
        return p.read_bytes()

    try:
        stamp = get("目录清单.json")
        manifest = json.loads(stamp, object_pairs_hook=unique)
        _require(set(manifest) == set(SURVEY_FILES), "筛查文件清单不完整")
        items = []
        for name in SURVEY_FILES:
            raw = get(name)
            _require(sha256(raw) == manifest[name], f"筛查文件已变更 · {name}")
            if name.endswith(".json"):
                items.append(
                    json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_number)
                )
            else:
                _require(raw == candidate_csv(items[1]), "候选表与逐料号 JSON 不一致")
        state = checked_catalogue(items)
        _require(
            all(file_hash(local_path(root / k)) == v for k, v in manifest.items())
            and get("目录清单.json") == stamp,
            "读取期间目录已变更",
        )
        state["file_hashes"] = manifest
        return state
    except (
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        json.JSONDecodeError,
        RecursionError,
    ) as exc:
        raise ValueError("本地候选目录缺少必要字段，请从已核验资料重新生成。") from exc
