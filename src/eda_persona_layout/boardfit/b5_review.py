"""Read-only comparison cards and explicit consent for a single synthetic trial."""

import re
import weakref
from collections import Counter
from math import hypot
from uuid import uuid4

from ..core.revision_meta import digest
from .b5_authorization import comparison_choice
from .b5_brief import FIXTURES, mentioned, read_advice
from .b5_examples import B5_TEXT, DRAWINGS, demo_record
from .b5_margins import B5_CENTER_LIMIT_MM, independent_margins
from .b5_reading import explain
from .brief_approval import approval_record
from .brief_update import amendment
from .replacement import READY, SourceBundle, _scope, assess
from .store import StalePlan

STATUS = {"eligible": "可在副本试改", "review": "证据不足", "blocked": "明确冲突"}
ORDER = ["硬约束", "无关网络改动数", "移动器件数", "位移 mm", "线长 mm", "过孔数"]
CANDIDATES = tuple(k for k in DRAWINGS if k != "original")


class _Catalogue(dict):
    """Keep deterministic evidence separate from its in-memory comparison.

    Saved JSON remains a reproducible report. It does not carry the permission
    to request a write preview, even if its public digest is reproduced.
    """

    def __init__(self, report, issuer):
        super().__init__(report)
        self.issuer = weakref.ref(issuer)
        self._revision = uuid4().hex

    def binding(self):
        return digest([self._revision, self.get("review_digest")])


def fixture_pair(key):
    if key not in CANDIDATES:
        raise ValueError("请选择本轮合成候选")
    return {k: demo_record(v, reviewed=True) for k, v in (("old", "original"), ("new", key))}


def _bind(issue):
    """A finding can point directly to a pad or an edge in the drawing."""
    if "obstacle" in issue:
        return {"view": "frozen", "mark": str(issue["obstacle"])}
    text = issue["message"]
    pin = re.search(r"(?:J1\.|焊盘\s+)([A-Za-z0-9]+)", text)
    if pin:
        return {"view": "pads", "mark": pin[1]}
    if direction := issue.get("direction"):
        return {
            "view": "side"
            if direction in {"plug_shoulder", "recess", "protrusion", "datum"}
            else "face",
            "mark": direction,
        }
    if issue["field"] == "pattern":
        return {"view": "pads", "mark": issue.get("feature", "")}
    return {"view": "scope", "mark": issue["field"]}


def _next_step(status, info):
    if info.get("frozen_copper"):
        return "保留指定铜线。点选冲突查看原位置与试摆位置，改看不需动这条网的候选。"
    if any(i["field"] == "copper" for i in info["issues"]):
        return "请检查铜线接触位置，改看其他候选或重新核对可移动范围。"
    if info["scope"]["clarifications"]:
        return "请先明确约束对象和允许的动作，再重新比选。"
    if "centered" in info["states"] and info["states"].get("compensated", {}).get("ok") is False:
        return "可试算开孔中心位置与允许位移的差距。试算不会改变位移上限。"
    if info["scope"]["preview_only"] and info.get("routing_preview"):
        return "可继续查看公差与铜线接触。以上为离线试算，尚未做实物验证。"
    if status == "eligible":
        return (
            "原位即可替换，复核型号后再另存。"
            if info["selected"] == "direct"
            else "检查位移和直接关联的走线，确认后另存。"
        )
    directions = {r.get("direction") for r in info["issues"]}
    if "plug_shoulder" in directions:
        return "选择所需插深更小的接口，或补充包胶实测。保留现有壁厚。"
    if any(r.get("field") == "scope" for r in info["issues"]):
        return "核对文字中的锁定范围和铜线保护。当前没有可写计划。"
    if any(r.get("field") == "pattern" for r in info["issues"]):
        return (
            "按图纸逐一补齐触点、壳脚网络和结构依据。"
            if status == "review"
            else "核对实体焊盘表。不能改孔、改槽或重画封装。"
        )
    if status == "review":
        return "先补齐来源、原板及壳体依据，再重新比对。"
    return "检查接口轴高和插头扫掠，改看下一个不改变开孔的候选。"


def order_key(row):
    if row["status"] != "eligible":
        return (1 if row["status"] == "review" else 2, row["model"])
    m = row["metrics"]
    return (
        0,
        len(m["other_nets"]),
        len(m["moved"]),
        m["displacement_mm"],
        m["track_length_mm"],
        m["via_count"],
        row["model"],
    )


def card(key, data, names):
    """All numbers and findings come from a fresh assessment, including failures."""
    status = "eligible" if data["outcome"] in READY else data["outcome"]
    metrics = None
    if route := data.get("routing_preview"):
        metrics = {
            **route,
            "displacement_mm": round(hypot(*data["delta_mm"]), 8),
            "preserved_nets": sorted(set(names) - set(route["changed_nets"])),
            "net_count": len(names),
        }
    states = data["states"]
    selected = data.get("selected")
    margins = states.get(selected, {}).get("margins", {})
    minimum = min(margins, key=lambda k: margins[k]["remaining_mm"]) if margins else None
    issues = [{**i, "focus": _bind(i)} for i in data["issues"]]
    label = STATUS[status]
    if status == "review" and metrics and all(i["field"] == "scope" for i in issues):
        if data["scope"]["preview_only"]:
            label = "只读分析"
        elif data["scope"]["clarifications"]:
            label = "待澄清"
    return {
        "key": key,
        "status": status,
        "label": label,
        "outcome": data["outcome"],
        "model": data["new"]["record"]["model"],
        "source": data["new"]["record"]["source"],
        "pattern": data["new"]["record"]["pattern"],
        "records_digest": data["records_digest"],
        "slot": data["slot"],
        "readings": data["new"]["rows"],
        "pads": data["pattern_checks"].get("new", []),
        "issues": issues,
        "next_step": _next_step(status, data),
        "metrics": metrics,
        "contact_review": data.get("contact_review", []),
        **({"frozen_copper": data["frozen_copper"]} if "frozen_copper" in data else {}),
        "states": states,
        "selected": selected,
        "delta_mm": data.get("delta_mm"),
        "worst": ({"direction": minimum, **margins[minimum]} if minimum else None),
        "plug": data.get("plug"),
        "identity": data.get("identity"),
    }


def describe_scope(draft, scope, text, ref):
    return {
        "text": text,
        "source": "deterministic_rules",
        "ref": ref,
        "mentioned": mentioned(text),
        "fixed_structure": list(FIXTURES.values()),
        "fixed_components": sorted(
            p.designator for p in draft.design.components if p.designator != ref
        ),
        "panel": draft.items(),
        "protected_nets": scope["protected"],
        "allowed_nets": scope["allowed"],
        "direct_nets": scope["direct"],
        "intent": scope["intent"],
        "locked": scope["user_locked"] or scope["file_locked"],
        "preview_only": scope["preview_only"],
        "approval": approval_record(text, scope, include_context=True),
        "clarifications": scope["clarifications"],
        "basis": scope["basis"],
        "coverage_gaps": scope["coverage_gaps"],
        "requested_models": scope["requested_models"],
        "excluded_models": scope["excluded_models"],
        "max_shift_mm": scope["max_shift_mm"],
        "origin": "PCB 左下角，mm。角度逆时针为正。",
        "threshold_mm": B5_CENTER_LIMIT_MM,
        "source_hash": draft.source_hash,
        "shell_hash": draft.shell_hash,
        "base_hash": draft.base_hash,
        "notes": draft.notes,
    }


def rank_fixture(
    studio,
    draft,
    text=B5_TEXT,
    *,
    protected=(),
    locked=(),
    use_model=False,
    comparison_id=None,
    update=None,
    _ticket=None,
):
    """Never remember an approval, allocate an ID, or write candidate files while ranking."""
    from .b5_intake import InspectionSheet, example_sheet

    ref = "J1"
    ticket = _ticket if _ticket is not None else studio.begin_comparison(draft, session_bound=True)
    studio._guard(draft)
    scope = _scope(draft, ref, text, locked, protected, anchored=True)
    scope_card = describe_scope(draft, scope, text, ref)
    change = None
    if update is not None:
        kind, prior = update
        validate_ranking(draft, prior)
        previous = prior["scope"]["text"]
        old = _scope(draft, ref, previous, prior["locked"], prior["protected"], anchored=True)
        change = amendment(
            kind,
            prior["review_digest"],
            (previous, old),
            (text, scope),
            locked=prior["locked"],
            protected=prior["protected"],
        )
    advice = explain(scope_card, read_advice(text, studio.model if use_model else None))
    source = None
    cards = []
    choices = set()
    intervals = {}
    for key in CANDIDATES:
        bundle = SourceBundle()
        for side, record in fixture_pair(key).items():
            bundle.add(side, record)
        info, _, _ = assess(
            draft,
            bundle.checked(),
            ref,
            text,
            comparison_only=True,
            protected=protected,
            locked=locked,
        )
        raw = example_sheet(draft, key)
        sheet = InspectionSheet.model_validate(raw)
        if not source:
            source = {
                "model": info["old"]["record"]["model"],
                "source": info["old"]["record"]["source"],
                "readings": info["old"]["rows"],
                "pads": info["pattern_checks"].get("old", []),
                "conditions": info["conditions"],
                "slot": {"designator": ref, **raw["opening"]},
                "board_size_mm": [sheet.board.width_mm, sheet.board.height_mm],
                "board_thickness_mm": sheet.board.board_thickness_mm,
                "standoff_height_mm": sheet.housing.standoff_height_mm,
                "wall_thickness_mm": sheet.housing.wall_thickness_mm,
                "xy_fit_per_side_mm": sheet.housing.xy_fit_per_side_mm,
            }
        cards.append(card(key, info, [n.net_name for n in draft.design.nets]))
        if ticket is not None and info["outcome"] in READY:
            choices.add(comparison_choice(info, draft.generation, text))
        limits = independent_margins(sheet, {"original": info["old"], "candidate": info["new"]})
        if "original" not in intervals:
            intervals["original"] = limits["original"]
        intervals[key] = limits["candidate"]
        if info["outcome"] in READY and any(
            row["status"] != "within" for item in limits.values() for row in item["checks"].values()
        ):
            raise ValueError("合成候选的独立尺寸判据与试改判定不符，停止比选")
    studio._guard(draft)
    cards.sort(key=order_key)
    eligible = [row["key"] for row in cards if row["status"] == "eligible"]
    counts = Counter(row["status"] for row in cards)
    frozen = {
        "scope": scope_card,
        "source": source,
        "candidates": cards,
        "independent": intervals,
        "order": ORDER,
        "counts": {k: counts[k] for k in STATUS},
        "recommended": eligible[0] if eligible else None,
        "synthetic": True,
        "scenario": "BF-SYNTH-6+4",
        "locked": sorted(locked),
        "protected": sorted(protected),
        "generation": draft.generation,
    }
    if comparison_id is not None:
        # In the workbench a new submission must supersede the previous page
        # even if the user edited a field and then typed the original text.
        frozen["comparison_id"] = comparison_id
    if change:
        frozen["amendment"] = change
    reviewed = digest(frozen)
    report = {**frozen, "review_digest": reviewed, "advice": advice}
    if comparison_id is None:
        report = _Catalogue(report, studio)
        reviewed = report.binding()
    studio.finish_comparison(draft, ticket, reviewed, choices)
    return report


def validate_ranking(draft, ranking):
    """Check the evidence and reconstruct the scope without using model advice."""
    frozen = {k: v for k, v in ranking.items() if k not in ("review_digest", "advice")}
    if (
        digest(frozen) != ranking.get("review_digest")
        or draft.generation != ranking.get("generation")
        or ranking.get("synthetic") is not True
    ):
        raise StalePlan("候选清单、工程或约束已有变化，请重新比选。")
    try:
        text = ranking["scope"]["text"]
        scope = _scope(draft, "J1", text, ranking["locked"], ranking["protected"], anchored=True)
        if digest(describe_scope(draft, scope, text, "J1")) != digest(ranking["scope"]):
            raise StalePlan("比选记录与原文或原板约束不一致，请重新比选。")
    except (KeyError, TypeError) as exc:
        raise StalePlan("比选缺少原文或保护范围，请重新比选。") from exc


def select_fixture(studio, draft, ranking, key, *, approve_scope, _choice=None):
    """Re-evaluate the chosen fixture. Approval is bound to the actual comparison."""
    issuer = studio
    if "comparison_id" in ranking:
        reviewed = ranking.get("review_digest")
    elif isinstance(ranking, _Catalogue):
        reviewed = ranking.binding()
        issuer = ranking.issuer()
    else:
        raise StalePlan("保存的报告仅供查阅，请重新比选。")
    if issuer is studio and _choice is None:
        _choice = studio.choose_comparison(draft, reviewed)
    try:
        return _select_fixture(
            studio, draft, ranking, key, approve_scope, issuer, reviewed, _choice
        )
    finally:
        if _choice is not None:
            studio.release_choice(draft, _choice)


def _select_fixture(studio, draft, ranking, key, approve_scope, issuer, reviewed, choice):
    if approve_scope is not True:
        raise ValueError("请先确认仅允许在合成副本中更换 J1 和调整必要直连走线")
    validate_ranking(draft, ranking)
    if ranking["scope"]["preview_only"] is not False:
        raise ValueError("只读是本次硬约束，不能生成写入预览。请更新需求并重新比选。")
    if ranking["scope"]["clarifications"]:
        raise ValueError(
            "约束待澄清，请重新比选 · " + " / ".join(ranking["scope"]["clarifications"])
        )
    selected = next((r for r in ranking["candidates"] if r["key"] == key), None)
    if not selected or selected["status"] != "eligible":
        detail = ""
        if selected:
            reasons = [item["message"] for item in selected["issues"][:2]]
            detail = " · " + " / ".join([*reasons, selected["next_step"]])
        raise ValueError("只有通过硬约束和证据核对的合成候选才能预览写入" + detail)
    if issuer is not studio:
        if issuer is None or issuer.root == studio.root:
            raise StalePlan("本次比选已过期或服务已重启，请重新比选。")
        # A live, read-only inspection can be used as input in an independent
        # output workspace. Recompute there instead of transferring a grant.
        issuer.check_comparison(draft, reviewed)
        fresh = rank_fixture(
            studio,
            draft,
            ranking["scope"]["text"],
            protected=ranking["protected"],
            locked=ranking["locked"],
        )
        issuer.check_comparison(draft, reviewed)
        if fresh["review_digest"] != ranking["review_digest"]:
            raise StalePlan("独立工作区的复算与原比选不一致，请重新比选。")
        reviewed = fresh.binding()
    plan = studio.plan_replacement(
        draft,
        ranking["scope"]["text"],
        ref="J1",
        **fixture_pair(key),
        approve_scope=True,
        locked=ranking["locked"],
        protected=ranking["protected"],
        b5_advice=ranking["advice"],
        comparison_digest=reviewed,
        amendment=ranking.get("amendment"),
        _choice=choice,
    )
    observed = card(key, plan["replacement"], [n.net_name for n in draft.design.nets])
    if not plan.get("id") or digest(selected) != digest(observed):
        studio.discard(plan.get("id"))
        raise StalePlan("所选器件复算与候选清单不一致。")
    return plan
