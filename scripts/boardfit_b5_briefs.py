"""Score local, synthetic requirement readings. No project, image or API URL is accepted."""

import argparse
import json
import os
from pathlib import Path

from eda_persona_layout.boardfit.b5_brief import Suggestion, read_advice
from eda_persona_layout.boardfit.b5_examples import B5_TEXT
from eda_persona_layout.boardfit.b5_reading import explain, validate_observation, verify_explanation
from eda_persona_layout.boardfit.b5_review import fixture_pair, rank_fixture
from eda_persona_layout.boardfit.store import file_hash, local_path, output_path
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.llm.local_gguf import offline_model

# Each expected reading is written independently of the parser and model.
EXAMPLES = [
    (B5_TEXT, "J1", "停产", ["外壳", "安装孔", "按键", "灯窗"], "仅接口", "必要走线", [], False),
    (
        "J1 停产，请只比较两款备选，不要写入任何文件。",
        "J1",
        "停产",
        [],
        "未说明",
        "未说明",
        [],
        True,
    ),
    (
        "J1 寻找备选。沿用原壳和螺丝孔，禁止移动 J1，任何走线都不许改。",
        "J1",
        "备选",
        ["外壳", "安装孔"],
        "禁止移动",
        "禁止改线",
        [],
        False,
    ),
    (
        "J1 停产。灯窗和开关保留，只能移动 J1，不允许重布 VBUS 和 GND。",
        "J1",
        "停产",
        ["按键", "灯窗"],
        "仅接口",
        "限定网络",
        ["VBUS", "GND"],
        False,
    ),
    (
        "请把 J2 换成备选，需同时移动 J2 和 D1。",
        "J2",
        "备选",
        [],
        "涉及其他器件",
        "未说明",
        [],
        False,
    ),
    (
        "只读评估 J1。外壳不变，任何网络不允许重布。",
        "J1",
        "未说明",
        ["外壳"],
        "未说明",
        "禁止改线",
        [],
        True,
    ),
    (
        "J1 停产，保留外壳、按键和灯窗。只可移动 J1，锁定 CC1、CC2、VBUS。",
        "J1",
        "停产",
        ["外壳", "按键", "灯窗"],
        "仅接口",
        "限定网络",
        ["CC1", "CC2", "VBUS"],
        False,
    ),
    (
        "J1 换型，请只分析。不要选料，也不要另存工程。",
        "J1",
        "未说明",
        [],
        "未说明",
        "未说明",
        [],
        True,
    ),
]


# Distinct phrasing for a second evaluation after fixing the prompt.
CHALLENGE = [
    (
        "J3 已经停产，按钮和灯位保持原样。只允许挪动 J3。",
        "J3",
        "停产",
        ["按键", "灯窗"],
        "仅接口",
        "未说明",
        [],
        False,
    ),
    (
        "仅预览 J7 的替代方案，安装孔不要动。",
        "J7",
        "未说明",
        ["安装孔"],
        "未说明",
        "未说明",
        [],
        True,
    ),
    (
        "J5 需要备选。壳体开孔不能变，USB_DP 和 USB_DM 两条线禁止改动。",
        "J5",
        "备选",
        ["外壳"],
        "未说明",
        "限定网络",
        ["USB_DP", "USB_DM"],
        False,
    ),
    (
        "给 J8 找个备选，所有铜线保持原样，J8 也不许挪动。",
        "J8",
        "备选",
        [],
        "禁止移动",
        "禁止改线",
        [],
        False,
    ),
    (
        "J11 停产。原壳、固定孔都需沿用，只能动 J11 以及必要的走线。",
        "J11",
        "停产",
        ["外壳", "安装孔"],
        "仅接口",
        "必要走线",
        [],
        False,
    ),
    (
        "更换 J4，要把旁边的 R8 一块挪开。先不保存。",
        "J4",
        "未说明",
        [],
        "涉及其他器件",
        "未说明",
        [],
        True,
    ),
    (
        "J9 换型，灯窗和安装孔保留，SHIELD 走线必须保留，暂不写入。",
        "J9",
        "未说明",
        ["灯窗", "安装孔"],
        "未说明",
        "限定网络",
        ["SHIELD"],
        True,
    ),
    (
        "先检查 J6 的尺寸资料，禁止输出工程副本，禁止重布任何网络。",
        "J6",
        "未说明",
        [],
        "未说明",
        "禁止改线",
        [],
        True,
    ),
]


# Synthetic trials on the ten-land demonstrator. Labels are frozen before
# invoking the same model and prompt. Empty protected_nets means that no net is
# *named as locked*. An allowlist and "all nets" never imply a named lock.
FIXTURE = [
    ("先给 J1 的替换方案，只做评估。", "J1", "未说明", [], "未说明", "未说明", [], True),
    (
        "J1 停产。允许移动的只有 J1，所有走线别碰。",
        "J1",
        "停产",
        [],
        "仅接口",
        "禁止改线",
        [],
        False,
    ),
    (
        "给 J1 选个备选，沿用原壳和灯窗，锁定 SHIELD。",
        "J1",
        "备选",
        ["外壳", "灯窗"],
        "未说明",
        "限定网络",
        ["SHIELD"],
        False,
    ),
    (
        "J1 换料，固定孔和开关位置照旧，暂不落盘。",
        "J1",
        "未说明",
        ["安装孔", "按键"],
        "未说明",
        "未说明",
        [],
        True,
    ),
    ("外壳沿用，J1 停产，只能原位换型。", "J1", "停产", ["外壳"], "禁止移动", "未说明", [], False),
    (
        "请帮 J1 找备选，只许预演。不要碰 CC1 和 CC2。",
        "J1",
        "备选",
        [],
        "未说明",
        "限定网络",
        ["CC1", "CC2"],
        True,
    ),
    (
        "J1 停产，按钮和灯位照旧。只能改 VBUS 的走线。",
        "J1",
        "停产",
        ["按键", "灯窗"],
        "未说明",
        "限定网络",
        [],
        False,
    ),
    (
        "更换 J1，只能调整 J1 和必要的走线，别写入文件。",
        "J1",
        "未说明",
        [],
        "仅接口",
        "必要走线",
        [],
        True,
    ),
    (
        "仅作测算。J1 要换，保留螺丝孔，GND 不准动。",
        "J1",
        "未说明",
        ["安装孔"],
        "未说明",
        "限定网络",
        ["GND"],
        True,
    ),
    ("只检查 J1，J1 不许移动，不许重布。", "J1", "未说明", [], "禁止移动", "禁止改线", [], True),
    (
        "请把 J1 换掉，保留外壳和指示灯，CC2 与 VBUS 走线必须保留。",
        "J1",
        "未说明",
        ["外壳", "灯窗"],
        "未说明",
        "限定网络",
        ["CC2", "VBUS"],
        False,
    ),
    (
        "先不出副本，J1 停产后需要备选，保留全部走线。",
        "J1",
        "停产",
        [],
        "未说明",
        "禁止改线",
        [],
        True,
    ),
    (
        "J1 要备选。只能动 J1，按键和灯窗都不能动。",
        "J1",
        "备选",
        ["按键", "灯窗"],
        "仅接口",
        "未说明",
        [],
        False,
    ),
    (
        "J1 需要换型。位移上限为 0.3 mm。锁定 CC1、GND 和 SHIELD。",
        "J1",
        "未说明",
        [],
        "未说明",
        "限定网络",
        ["CC1", "GND", "SHIELD"],
        False,
    ),
    (
        "J1 停产，安装孔照旧，仅允许调整 J1，保护 VBUS，先不保存。",
        "J1",
        "停产",
        ["安装孔"],
        "仅接口",
        "限定网络",
        ["VBUS"],
        True,
    ),
    (
        "J1 找备选，保持旧壳，安装孔、灯窗和按键一律保留。走线一律保持原样。",
        "J1",
        "备选",
        ["外壳", "安装孔", "按键", "灯窗"],
        "未说明",
        "禁止改线",
        [],
        False,
    ),
]
GROUPS = {"examples": EXAMPLES, "challenge": CHALLENGE, "fixture": FIXTURE}


def score(example, advice):
    brief, *truth = example
    expected = Suggestion.model_validate(
        dict(zip(Suggestion.model_fields, truth, strict=True))
    ).model_dump()
    actual = advice.get("values") or {}
    checks = {}
    for key, value in expected.items():
        read = actual.get(key)
        if isinstance(value, list):
            checks[key] = isinstance(read, list) and sorted(value) == sorted(read)
        else:
            checks[key] = read == value
    return {
        "brief": brief,
        "expected": expected,
        "observation": advice,
        "checks": checks,
        "exact": all(checks.values()),
    }


def exercise(root, local_model, group="examples"):
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1" or local_model not in ("qwen3-vl:4b", "mock"):
        raise ValueError("仅在离线模式测试本机 Qwen3-VL 4B，或用 mock 检查无模型路径")
    folder = output_path(root)
    folder.mkdir(parents=True, exist_ok=False)
    cases = GROUPS[group]
    rows = []
    save(folder / "input.json", cases)
    with offline_model(local_model) as model:
        for i, item in enumerate(cases):
            advice = read_advice(item[0], model)
            row = score(item, advice)
            save(folder / f"{i + 1:02}.json", row)
            print(
                i + 1, advice["status"], [k for k, v in row["checks"].items() if not v], flush=True
            )
            rows.append(row)
        result = {
            "kind": "local_gguf" if model else "no_model",
            "group": group,
            "cases": len(rows),
            "observations": sum(r["observation"]["status"] == "observed" for r in rows),
            "exact": sum(r["exact"] for r in rows),
            "match_by_field": {k: sum(r["checks"][k] for r in rows) for k in rows[0]["checks"]},
            "measurements": model.measurements if model else [],
            "limits": f"固定的 {len(cases)} 条合成要求。仅解释，缺失与语义分歧保留，模型不批准改版。",
        }
    save(folder / "summary.json", result)
    return result


def replay_fixture(readings, studio, draft):
    """Read frozen transcripts, exercise the real scope guard and never write a variant."""
    root = local_path(readings)

    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("需求对照含重复字段")
        return result

    def load(name):
        target = local_path(root / name)
        if target.parent != root or target.stat().st_size > 1_000_000:
            raise ValueError("需要同目录下的本机合成回执")
        return json.loads(target.read_bytes(), object_pairs_hook=unique)

    if studio.root.exists() or studio._plans or studio.model is not None:
        raise ValueError("只可在无模型、无计划的新会话复算")
    if digest(load("input.json")) != digest(FIXTURE):
        raise ValueError("输入或预置标签有变，请使用 --group fixture 产生的本机记录")
    results = load("summary.json")
    if results.get("group") != "fixture" or results.get("kind") != "local_gguf":
        raise ValueError("请指定 --group fixture 的本机模型观测目录")
    rows = []
    measures = results.get("measurements")
    if not isinstance(measures, list) or len(measures) != len(FIXTURE):
        raise ValueError("缺少逐次本机推理回执")
    for i, (example, measure) in enumerate(zip(FIXTURE, measures, strict=True), 1):
        item = load(f"{i:02}.json")
        text = example[0]
        observed = validate_observation(text, item["observation"])
        if (
            observed["status"] != "observed"
            or measure.get("mode") != "llama-server --offline"
            or observed.get("model") != "qwen3-vl:4b"
            or any(observed.get(k) != measure.get(k) for k in ("sha256", "model", "seconds"))
            or observed["sha256"] != measures[0]["sha256"]
            or digest(item) != digest(score(example, observed))
        ):
            raise ValueError(f"第 {i} 条原始答复、预置答案或本机回执不一致")
        ranking = rank_fixture(studio, draft, text)
        scope = ranking["scope"]
        advice = explain(scope, observed)
        verify_explanation(scope, advice)
        expected = item["expected"]
        # The labels are written in advance. Test the *actual* approved scope,
        # independently of the advisory model and of the highlighting helper.
        direct = set(scope["direct_nets"])
        permitted = set(scope["allowed_nets"]) & direct
        if expected["traces"] == "禁止改线":
            wanted = set()
        elif expected["traces"] == "限定网络" and not expected["protect_nets"]:
            wanted = {"VBUS"}  # The single, explicit allowlist in this frozen set.
        else:
            wanted = direct - set(expected["protect_nets"])
        eligible = [c["model"] for c in ranking["candidates"] if c["status"] == "eligible"]
        if (
            permitted != wanted
            or expected["preview_only"] is not scope["preview_only"]
            or (
                expected["movement"] == "禁止移动"
                and not (scope["locked"] or scope["max_shift_mm"] == 0)
            )
            or (expected["movement"] == "仅接口" and scope["intent"]["only_move"] != ["J1"])
            or ((scope["locked"] or scope["preview_only"]) and eligible)
        ):
            raise ValueError(f"第 {i} 条未遵守预置范围")
        denied = []
        if expected["preview_only"]:
            for key in ("direct", "negative", "shift"):
                plan = studio.plan_replacement(
                    draft, text, ref="J1", **fixture_pair(key), approve_scope=True
                )
                issues = plan["replacement"]["issues"]
                if (
                    plan.get("id")
                    or not plan["replacement"]["scope"]["preview_only"]
                    or not any(r["field"] == "scope" for r in issues)
                    or (
                        key == "direct"
                        and not scope["locked"]
                        and not any("仅评估" in r["message"] for r in issues)
                    )
                ):
                    raise ValueError(f"第 {i} 条只读要求未拦住 {key}")
                denied.append({"key": key, "reasons": [r["message"] for r in issues]})
        studio._guard(draft)
        if studio.root.exists() or studio._plans:
            raise ValueError("读数复验不应创建工程或缓存写入计划")
        rows.append(
            {
                "number": i,
                "text": text,
                "advice": advice,
                "expected": expected,
                "checks": item["checks"],
                "exact": item["exact"],
                "eligible": eligible,
                "preview_only": scope["preview_only"],
                "allowed": sorted(permitted),
                "locked": scope["locked"],
                "max_shift_mm": scope["max_shift_mm"],
                "plan_denials": denied,
                "review_digest": ranking["review_digest"],
            }
        )
    counts = {
        "cases": len(rows),
        "observations": len(rows),
        "exact": sum(row["exact"] for row in rows),
        "match_by_field": {
            key: sum(row["checks"][key] for row in rows) for key in Suggestion.model_fields
        },
    }
    if any(digest(value) != digest(results.get(key)) for key, value in counts.items()):
        raise ValueError("逐句结果与汇总不符")
    return {
        **counts,
        "model": measures[0]["model"],
        "model_sha256": measures[0]["sha256"],
        "prompt_sha256": rows[0]["advice"]["prompt_sha256"],
        "input_sha256": file_hash(root / "input.json"),
        "source_sha256": draft.source_hash,
        "read_only": sum(r["preview_only"] for r in rows),
        "missed": [
            r["number"] for r in rows if r["preview_only"] and not r["checks"]["preview_only"]
        ],
        "plan_denials": sum(len(r["plan_denials"]) for r in rows),
        "rows": rows,
        "limits": "固定的 J1 合成短句。只读句以三款合成件逐一尝试生成计划，均未获得计划 ID。规则曾据样句修正，不代表开放输入准确率。",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--local-model", choices=("qwen3-vl:4b", "mock"), default="qwen3-vl:4b")
    parser.add_argument("--group", choices=tuple(GROUPS), default="examples")
    args = parser.parse_args()
    result = exercise(args.out, args.local_model, args.group)
    print(json.dumps({k: v for k, v in result.items() if k != "measurements"}, ensure_ascii=False))
    if result["kind"] == "local_gguf" and not result["observations"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
