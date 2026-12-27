"""In-place amendments reference a server-held comparison and preserve its limits."""

from .brief_approval import approval_record, current_copy_request
from .brief_conditions import require_completion
from .store import StalePlan


def _summary(text, scope):
    return {
        "text": text,
        "approval": approval_record(text, scope),
        "locked": scope["file_locked"] or scope["user_locked"],
        "max_shift_mm": scope["max_shift_mm"],
        "protected_nets": scope["protected"],
        "requested_models": scope["requested_models"],
        "excluded_models": scope["excluded_models"],
        "measurements": [
            [x["subject"], x["value"]] for x in scope["basis"] if x["action"] == "measure"
        ],
    }


def _check_limits(before, after):
    limit = before["max_shift_mm"]
    if limit is not None and (after["max_shift_mm"] is None or after["max_shift_mm"] > limit):
        raise ValueError("更新依据时须保留原位要求和更严的位移上限。")
    if before["locked"] and not after["locked"]:
        raise ValueError("不能通过更新审批解除器件锁定。")
    if not set(before["protected_nets"]) <= set(after["protected_nets"]):
        raise ValueError("请保留上次锁定的全部网络。")
    if any(before[k] != after[k] for k in ("measurements", "requested_models", "excluded_models")):
        raise ValueError("补充依据时请保留原壳读数及指定、排除的型号。")


def _check_grant(before, after):
    earlier = before["approval"]
    current = after["approval"]
    if earlier["state"] not in ("pending", "analysis") or not earlier["events"]:
        raise ValueError("原话没有可更新的审批条件。")
    if any(e["timing"] == "analysis" for e in earlier["events"]):
        raise ValueError("更新审批不能解除仅报告或仅评估要求。请核对独立限制。")
    if current["state"] != "request" or not current_copy_request(after["text"]):
        raise ValueError("请核对仍有效的限制，填写本次明确允许在新副本换型的完整原话。")
    require_completion(earlier.get("prerequisites"), after["text"])
    required = {
        actor
        for e in earlier["events"]
        if e["timing"] in ("pending", "denied")
        for actor in e.get("actors", [e["actor"]])
        if actor not in (None, "我", "本人", "我方")
    }
    grants = [
        e
        for e in current["events"]
        if e["timing"] == "stated" and e["object"] == "本次操作" and e["destination"] == "copy"
    ]
    addressed = {actor for e in grants for actor in e.get("actors", [e["actor"]])}
    if missing := sorted(required - addressed):
        raise ValueError(
            "缺少原审批方对本次副本换型的明确依据。请核对" + "、".join(missing) + "的许可。"
        )
    # A mail from a second party or a separate written quote cannot
    # discharge an explicitly qualified approval in the original order.
    for condition in earlier["events"]:
        if condition["timing"] not in ("pending", "denied") or not condition.get("medium"):
            continue
        medium = condition["medium"]
        for actor in condition.get("actors", [condition["actor"]]):
            if not any(_matches_form(e, actor, medium) for e in grants):
                raise ValueError(
                    f"请保留{actor or '审批方'}对本次副本换型的{medium}许可要求，按实际依据填写。"
                )


def _matches_form(event, actor, medium):
    parties = event.get("actors", [event["actor"]])
    if actor and actor not in parties:
        return False
    actual = event.get("medium")
    return medium == actual or (medium == "书面" and actual in ("邮件", "盖章"))


def amendment(kind, previous_digest, prior, updated, *, locked, protected):
    """Only the server derives the previous scope. No authorization is issued here."""
    before = _summary(*prior)
    after = _summary(*updated)
    if kind == "connector":
        edge = before["approval"]["edge"]
        if not edge:
            raise ValueError("没有可定位的板边位移对象，请核对完整原话。")
        old = before["text"]
        index = edge["start"]
        if after["text"] != old[:index] + "J1 沿" + old[index:] or after["max_shift_mm"] is None:
            raise ValueError("本次只能将原上限明确为 J1 沿板边位移，数值和其他条件须保持不变。")
    elif kind == "authority":
        if prior[1]["clarifications"]:
            raise ValueError("请先澄清原话里的限制对象和未决条件，再更新审批依据。")
        _check_grant(before, after)
    else:
        raise ValueError("此处仅支持确认接口位移对象或补充审批依据，板边和原壳固定。")
    _check_limits(before, after)
    return {
        "version": 1,
        "kind": kind,
        "previous_digest": previous_digest,
        "locked": sorted(locked),
        "protected": sorted(protected),
        "before": before,
        "after": after,
    }


def verify_amendment(plan):
    """Re-read both instructions from the confirmed plan, including at disk review."""
    from ..core.revision_meta import digest
    from .replacement import _scope_from_inputs

    try:
        record = plan["amendment"]
        auth = plan["replacement"]["authorization"]
        text = record["before"]["text"]
        locked = record["locked"]
        protected = record["protected"]
        if not plan.get("comparison_digest") or not record["previous_digest"]:
            raise ValueError("缺少更新前后的比选依据。")
        old = _scope_from_inputs(auth["board"], auth["ref"], text, locked, protected, anchored=True)
        rebuilt = amendment(
            record["kind"],
            record["previous_digest"],
            (text, old),
            (plan["instruction"], plan["replacement"]["scope"]),
            locked=locked,
            protected=protected,
        )
        if digest(rebuilt) != digest(record):
            raise ValueError("比选范围更新记录与原话不一致。")
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise StalePlan("不能核实更新前后的审批和限制。" + str(exc)) from exc
