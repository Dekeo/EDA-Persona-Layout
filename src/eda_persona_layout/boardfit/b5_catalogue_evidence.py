"""Evidence that can be checked without asserting any board-level connection."""

from collections import Counter, defaultdict


def group_terminals(row):
    """Compare physical PAD and symbolic PIN counts, without collapsing repeated labels."""
    pads, pins = defaultdict(list), defaultdict(list)
    for pad in row["geometry"]["pads"]:
        pads[pad["padNumber"]].append(pad["padId"])
    symbols = row.get("symbol_pins")
    for uid, number, function in symbols or ():
        pins[number].append({"id": uid, "label": function})
    return [
        {
            "number": number,
            "physical_ids": ids,
            "symbol_entries": pins.get(number, []) if symbols is not None else None,
            "board_net": None,
        }
        for number, ids in [
            *pads.items(),
            *((n, []) for n in pins if n not in pads),
        ]
    ]


def structure_observations(row):
    """Keep a blank source distinct from a source with no matching feature."""
    source = row["source_stream"]
    if source is None:
        return None
    holes = source["hole_records"]
    pads = {p["padId"]: p for p in row["geometry"]["pads"]}
    if (
        set(holes) != set(pads)
        or len(pads) != source["verified_pad_count"]
        or source["uuid"] != row["uuid"]
    ):
        raise ValueError("封装源流的焊盘实体或 UUID 不对应")
    counts = Counter()
    for uid, record in holes.items():
        p = pads[uid]
        hole = record["definition_mil"]
        if hole is None:
            counts["null"] += 1
        elif hole["width"] == hole["height"] == 0:
            counts["zero_size"] += 1
        else:
            counts[hole["holeType"]] += 1
        if (
            bool(p.get("holeType")) != record["drilled"]
            or bool(hole and hole["height"]) != record["drilled"]
            or record["plated_flag"] != p["plated"]
        ):
            raise ValueError(f"{uid} 孔或镀层记录不一致")
        if not record["drilled"] and any(record["offset_mil"]):
            counts["offset_without_hole"] += 1
    circles = {}
    edges = {}
    other = []
    for f in source["features"]:
        path = f["path_mil"]
        if (f["type"], f["layer"], f["poly_type"]) == ("POLY", 11, "BOARD_OUTLINE"):
            edges[f["id"]] = path
        elif (
            (f["type"], f["layer"], f["fill_style"]) == ("FILL", 12, "SOLID")
            and isinstance(path, list)
            and len(path) == 4
            and path[0] == "CIRCLE"
        ):
            # A multi-layer circle alone has not been identified as a locating hole.
            circles[f["id"]] = path[1:]
        else:
            other.append({"id": f["id"], "layer": f["layer"], "type": f["type"]})
    if row["features_verified"] and (circles != row["circles_mil"] or edges != row["edge_mil"]):
        raise ValueError("独立圆形图元或板框记录与已有结构核对不符")
    return {
        "hole_forms": dict(counts),
        "multilayer_circles": len(circles),
        "board_paths": len(edges),
        "component_shapes": len(source["component_shapes"]),
        "other_conductive_or_drill": other,
        "special_pads": list(source["special_pad_counts"]),
        "verified_as_locators": row["features_verified"] and bool(circles),
        "allows_exclusion_of_other_features": False,
    }


def structure_summary(rows):
    sources = [row for row in rows if row["source_stream"]]
    observed = {row["code"]: structure_observations(row) for row in sources}
    readings = list(observed.values())
    holes = Counter()
    for result in readings:
        holes.update(result["hole_forms"])
    return {
        "footprints": len(sources),
        "pads": sum(r["source_stream"]["verified_pad_count"] for r in sources),
        "hole_forms": dict(holes),
        "with_symbols": sum(r["symbol_pins"] is not None for r in sources),
        "multilayer_circles": sum(r["multilayer_circles"] for r in readings),
        "board_paths": sum(r["board_paths"] for r in readings),
        "component_shapes": sum(r["component_shapes"] for r in readings),
        "other_conductive_or_drill": {
            code: r["other_conductive_or_drill"]
            for code, r in observed.items()
            if r["other_conductive_or_drill"]
        },
        "scope": (
            "封装源流的 PAD 与批量几何逐实体核对。孔为 null 或长宽均为零表示该 PAD 无孔。"
            "非零孔偏移不是孔，plated 不能证明存在钻孔或屏蔽接地。"
            "另列多层圆、板框和元件轮廓，未见图元不等于厂商不要求。符号同号仅提示对应关系。"
        ),
    }


def outline_segments(source):
    """Only display unambiguous straight paths. Never silently drop an arc command."""
    segments = []
    skipped = []
    if source is None:
        return None
    for feature in source["component_shapes"]:
        path = feature.get("path_mil")
        if not path or not isinstance(path, list):
            skipped.append(feature["id"])
            continue
        paths = path if isinstance(path[0], list) else [path]
        converted = []
        for sequence in paths:
            if not isinstance(sequence, list) or any(
                v != "L" and type(v) not in (int, float) for v in sequence
            ):
                break
            coords = [v for v in sequence if v != "L"]
            if len(coords) < 4 or len(coords) % 2:
                break
            converted.append(coords)
        if len(converted) != len(paths):
            skipped.append(feature["id"])
        else:
            segments.extend(converted)
    return {"paths_mil": segments, "not_drawn": skipped}
