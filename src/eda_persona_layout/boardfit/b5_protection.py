"""Exhaust the five direct lock switches on one saved, synthetic board.

This is an experiment, never a source of approvals. The reference for each
fixed placement is the independent copper test from a disk re-read. Only
already saved, lower-bound-matching B5 fixtures are eligible for this study.
"""

import csv
import io
from collections import Counter

from ..core.revision_meta import digest
from .b5_examples import B5_TEXT
from .b5_review import rank_fixture, select_fixture
from .b5_sweep import KEYS


def _require(ok, reason):
    if not ok:
        raise ValueError("锁线复验失败 · " + reason)


def _by_key(result):
    return {row["key"]: row for row in result["candidates"]}


def snapshot_reference(ranking, reviews):
    cards = _by_key(ranking)
    scope = ranking["scope"]
    nets = scope["direct_nets"]
    _require(
        ranking["synthetic"]
        and len(set(nets)) == len(nets) == 5
        and nets == scope["allowed_nets"]
        and scope["text"] == B5_TEXT
        and not (ranking["protected"] or ranking["locked"] or scope["preview_only"])
        and {k for k, v in cards.items() if v["status"] == "eligible"} == set(KEYS),
        "需要默认文字和五个未另行保护的合成直连网络",
    )
    result = {}
    for k in KEYS:
        row = cards[k]
        rec = reviews[k]
        audit = rec["audit"]
        proof = audit["necessary_changes"]
        _require(
            rec["synthetic"]
            and audit["passed"]
            and audit["byte_identical"]
            and audit["original_unchanged"]
            and audit["source_hash"] == scope["source_hash"]
            and audit["base_hash"] == scope["base_hash"]
            and audit["shell_hash"] == scope["shell_hash"]
            and rec["model"] == row["model"]
            and audit["records_digest"] == row["records_digest"]
            and not audit["other_nets"]
            and not audit["unrouted_pairs"]
            and proof["equals_lower_bound"]
            and not (proof["additional_nets"] or proof["unresolved"])
            and proof["required_nets"] == audit["changed_nets"] == row["metrics"]["changed_nets"]
            and set(proof["required_nets"]) <= set(nets)
            and sorted(r["net"] for r in proof["required"]) == proof["required_nets"],
            f"{row['model']} 的副本、来源或必要变化网络未一致",
        )
        result[k] = {
            "model": row["model"],
            "delta_mm": row["delta_mm"],
            "observed_hash": audit["observed_hash"],
            "needs": proof["required_nets"],
            "disconnected": sorted(r["net"] for r in proof["required"] if r["connectivity"]),
            "gaps": sorted(
                [
                    [v["prior"]["net"], v["prior"]["pad"], v["prior"]["gap_mm"]]
                    for r in proof["required"]
                    for v in r["spacing"]
                ]
            ),
            "limit_mm": proof["limit_mm"],
        }
    return result


def _check_card(current, original, locked, reference):
    model = original["model"]
    _require(
        current["model"] == model and current["records_digest"] == original["records_digest"],
        f"{model} 资料发生变化",
    )
    result = {"status": current["status"], "collisions": [], "changed_nets": None}
    if not reference:
        _require(
            current["status"] == original["status"] != "eligible",
            f"{model} 的缺项或冲突被保护条件覆盖",
        )
        return result
    _require(current["delta_mm"] == reference["delta_mm"], f"{model} 移动位置不同")
    conflict = locked.intersection(reference["needs"])
    if not conflict:
        expected = current["metrics"]
        _require(
            current["status"] == "eligible"
            and expected
            and not expected["other_nets"]
            and not locked.intersection(expected["changed_nets"])
            and expected == original["metrics"]
            and not current.get("frozen_copper"),
            f"{model} 在无交集时走线试算发生变化",
        )
        result["changed_nets"] = expected["changed_nets"]
        return result
    f = current.get("frozen_copper")
    _require(
        current["status"] == "blocked"
        and current["metrics"] is None
        and f
        and f["nets"] == sorted(conflict)
        and f["limit_mm"] == reference["limit_mm"]
        and sorted(f["disconnected"]) == sorted(locked.intersection(reference["disconnected"]))
        and sorted(
            [r["current"]["net"], r["current"]["pad"], r["current"]["gap_mm"]] for r in f["gaps"]
        )
        == [r for r in reference["gaps"] if r[0] in locked],
        f"{model} 拒绝依据与磁盘铜线复算不符",
    )
    result["collisions"] = sorted(conflict)
    return result


def collect_protection(studio, draft, ranking, reviews):
    """Check every mask by controls and separately by a written request."""
    base = _by_key(ranking)
    scope = ranking["scope"]
    ref = snapshot_reference(ranking, reviews)
    direct = scope["direct_nets"]
    rows = []
    blocked = Counter()
    counts = Counter()
    full = {}
    refused = 0
    _require(not studio._plans and not studio.root.exists(), "请用独立、无评审的基线会话")
    for mask in range(1 << len(direct)):
        chosen = [n for i, n in enumerate(direct) if mask & (1 << i)]
        locked = set(chosen)
        text = B5_TEXT + ("保护网络 " + "、".join(chosen) + "。" if chosen else "")
        prose = rank_fixture(studio, draft, text) if chosen else ranking
        # Each ranking supersedes its predecessor. Exercise the current
        # control selection below, so a refusal actually tests copper locks.
        study = rank_fixture(studio, draft, protected=chosen)
        for current in (study, prose):
            s = current["scope"]
            _require(
                s["protected_nets"] == sorted(set(scope["protected_nets"]) | locked)
                and s["allowed_nets"] == sorted(set(direct) - locked)
                and s["fixed_components"] == scope["fixed_components"]
                and s["source_hash"] == scope["source_hash"]
                and s["shell_hash"] == scope["shell_hash"]
                and s["base_hash"] == scope["base_hash"]
                and not s["preview_only"]
                and not s["locked"],
                f"{chosen} 的保护范围不符",
            )
        _require(
            digest(study["candidates"]) == digest(prose["candidates"])
            and prose["recommended"] == study["recommended"]
            and prose["counts"] == study["counts"],
            f"{chosen} 的文字和控件给出不同结论",
        )
        observed = _by_key(study)
        items = {}
        _require(set(observed) == set(base), "候选清单发生变化")
        for key, original in base.items():
            result = _check_card(observed[key], original, locked, ref.get(key))
            items[key] = result
            counts[result["status"]] += 1
            if conflicts := result["collisions"]:
                blocked.update(conflicts)
                # This call must fail before any plan exists. No confirm or save.
                try:
                    select_fixture(studio, draft, study, key, approve_scope=True)
                except ValueError as exc:
                    if "只有通过硬约束" not in str(exc):
                        raise
                    refused += 1
                else:
                    raise ValueError("锁线拦截后仍能生成计划")
        _require(not studio._plans and not studio.root.exists(), "只读比选产生计划或文件")
        eligible = [k for k in KEYS if items[k]["status"] == "eligible"]
        _require(eligible and eligible[0] == study["recommended"], "可用候选顺序不符")
        rows.append(
            {
                "mask": mask,
                "protected": chosen,
                "text": text,
                "eligible": eligible,
                "items": items,
                "review_digest": study["review_digest"],
                "text_digest": prose["review_digest"],
            }
        )
        if len(chosen) == len(direct):
            full = {k: v["frozen_copper"] for k, v in observed.items() if v.get("frozen_copper")}
    studio._guard(draft)
    return {
        "source_hash": scope["source_hash"],
        "shell_hash": scope["shell_hash"],
        "review_digest": ranking["review_digest"],
        "scope": "合成板按已保存位置复算，控件与文字独立比选，旧铜线保持不动。只适用于当前板、开孔、公差和三款固定位置。没有创建写入计划。",
        "direct": direct,
        "always_protected": scope["protected_nets"],
        "reference": ref,
        "evidence": full,
        "models": {k: v["model"] for k, v in base.items()},
        "rows": rows,
        "stats": {
            "masks": len(rows),
            "assessments": sum(counts.values()),
            "decisions": dict(counts),
            "denied_previews": refused,
            "blocked_by_net": dict(blocked),
        },
    }


def protection_csv(data):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(
        [
            "组合",
            "另保护直连网络",
            "合成型号",
            "状态",
            "与必要改网的交集",
            "预期改网（仅可试改）",
            "文字核对",
            "控件摘要",
            "文字摘要",
        ]
    )
    titles = {"eligible": "可在副本试改", "review": "证据不足", "blocked": "明确冲突"}
    for row in data["rows"]:
        for key, obs in row["items"].items():
            changed = obs["changed_nets"]
            writer.writerow(
                [
                    row["mask"],
                    " / ".join(row["protected"]) or "无",
                    data["models"][key],
                    titles[obs["status"]],
                    " / ".join(obs["collisions"]) or "无",
                    "" if changed is None else " / ".join(changed) or "无",
                    row["text"],
                    row["review_digest"],
                    row["text_digest"],
                ]
            )
    return out.getvalue().encode("utf-8-sig")
