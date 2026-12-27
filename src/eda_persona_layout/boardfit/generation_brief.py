"""Short terminal view of the same verification result as the JSON command."""

from math import fsum


def _source(row):
    if row["source"] == "rules":
        return "离线规则，无真实推理"
    if row["source"] == "direct_unattested":
        return "直接生成，未核实推理来源"
    if row["source"] == "synthetic":
        return "合成应答"
    return "本机自启记录" if row["local_evidence"] else "历史记录，未核实逐字节回复"


def _proof(row):
    mode = {
        "modules": "模型选模块，程序组装",
        "terminals": "模型逐脚选网，程序生成图纸",
        "mock": "合成样板",
        "reference": "工作台选择样板",
        "direct": "整份拓扑",
    }
    calls = row["response_hashes"]
    summary = [
        f"{_source(row)} · {mode[row['method']]}",
        f"{row['parts']} 件 · {row['terminals']} 端子 · {row['logical_nets']} 网",
    ]
    if calls:
        summary.append(f"{len(calls)} 次回复 · {fsum(row['request_seconds']):.3f} 秒")
    if row["local_evidence"]:
        summary.append("权重 " + row["weight_sha256"][:12])
    if calls:
        summary.append("回复 " + " → ".join(h[:12] for h in calls))
    return " · ".join(summary)


def _review(row):
    review = row.get("terminal_review")
    if not review:
        return []
    pins = [f"{k.split('_', 1)[0]} {a} → {b}" for k, (a, b) in review["changed"].items()]
    return ["首答接线未通过，模型复查后全图通过。变化的选择为 " + "，".join(pins)]


def _physical(row):
    evidence = row.get("requirement_check", {}).get("physical") or row.get("physical_summary")
    if not evidence:
        return ["焊盘来源未复核，请补齐原理图和 PCB 库块。"]
    counts = evidence["counts"]
    if counts.get("pads") is None:
        return ["实物待核。" + " ".join(evidence["pending"])]
    summary = (
        f"接网端点 {counts['logical']} · 金属焊盘 {counts['pads']} · 未接 {counts['unconnected']} · "
        f"非金属化孔 {counts['holes']} · 实物待核 {counts['pending']} 项"
    )
    gaps = [s for s in evidence["pending"] if s.split(" ", 1)[0].count(".") == 1]
    return [summary, *gaps]


def _side(row, name):
    if not row["passed"]:
        return [f"{name}未通过  {row['error']}"]
    return [name + "  " + _proof(row), *_review(row), *_physical(row)]


def _changes(d):
    copper = d["copper"]
    lines = []
    for change in d["choices"]:
        refs = "、".join(change["refs"])
        lines.append(
            f"模型选项  {change['key']}  {change['before']} → {change['after']}  ·  {refs}"
        )
    for row in d["bom"]:
        lines.append(f"BOM  {row['ref']} {row['field']}  {row['before']} → {row['after']}")
    for row in d["terminals"]:
        lines.append(f"端子  {row['terminal']}  {row['before'] or '无'} → {row['after'] or '无'}")
    lines.append(
        f"新增 {len(d['added'])} 件，移除 {len(d['removed'])} 件，位姿改变 {len(d['layout'])} 件。"
        f"BOM 字段改变 {len(d['bom'])} 项，端子改变 {len(d['terminals'])} 个。"
    )
    lines.append(
        "板框"
        + ("有变化" if d["board_changed"] else "一致")
        + "，外壳记录"
        + ("有变化" if d["enclosure_record_changed"] else "一致")
        + "。"
    )
    lines.append(
        f"铜线  {copper['length_before_mm']:.6f} → {copper['length_after_mm']:.6f} mm"
        f"（{copper['length_delta_mm']:+.6f} mm） · 过孔 {copper['vias_before']} → {copper['vias_after']} 个"
    )
    lines.append("铜线几何变化  " + ("、".join(copper["changed_nets"]) or "无"))
    return lines


def generation_brief(result):
    paired = "before" in result
    if not result["passed"]:
        lines = ["未通过  " + result["error"]]
        if paired:
            for key, name in [("before", "前项"), ("after", "后项")]:
                if not result[key]["passed"]:
                    lines.extend(_side(result[key], name))
        return "\n".join(lines)
    if paired:
        lines = [
            "两份工程复核通过  ·  后项减前项",
            *_side(result["before"], "前项"),
            *_side(result["after"], "后项"),
        ]
        if result["same_artifacts"]:
            lines.append("文件摘要完全一致，无法证明是两次独立生成。")
        if not result["same_method"]:
            lines.append(
                f"生成方式不同，选项仅比较 {result['difference']['common_choices']} 个共同字段。"
            )
        lines.extend(_changes(result["difference"]))
    else:
        geometry = result["geometry"]
        w, h = geometry["board_mm"]
        lines = [
            "工程复核通过",
            _proof(result),
            *_review(result),
            (
                f"板框 {w:g} × {h:g} mm · 盘上焊盘 {geometry['saved_pad_count']} 个 · "
                f"重叠 {geometry['overlaps']} · 板外 {geometry['outside_board']} · 标题栏侵入 {geometry['title_intrusions']}"
            ),
            "已按原话复算所选方案，核对 BOM、原理图、PCB、铜连接和功能路径。",
            "外壳记录已复算。" if geometry["include_enclosure"] else "裸板模式，未核对外壳。",
        ]
        for row in result.get("requirement_check", {}).get("rows", []):
            origin = {"explicit": "原话", "default": "默认", "selection": "方案"}[row["source"]]
            objects = "、".join(row["refs"])
            lines.append(
                f"{row['label']}  {origin} {row['expected']} · 读回 {row['actual']} · {objects}"
            )
        lines.extend(_physical(result))
    lines.append("仅核实文件一致性。未独立认证推理方、原生 ERC/DRC 或实物。")
    return "\n".join(lines)
