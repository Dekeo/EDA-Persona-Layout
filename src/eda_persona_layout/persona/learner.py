"""Suggest style changes from edited sheets. Never replace existing components."""

from collections import defaultdict

from ..eda.eprj3 import Eprj3IO
from .profile import PERSONAL_FIELDS, STYLE_LOCK, Preference, load_personal, save_personal
from .profiler import GROUND, VOLTAGE, StyleProfiler, case_size, is_passive


def learn_from_edit(generated_dir, edited_dir):
    before, after = (Eprj3IO.read_schematic(p) for p in (generated_dir, edited_dir))
    old, new = (StyleProfiler.extract_from_designs([d]) for d in (before, after))
    rules = []
    warnings = []

    def suggest(key, previous, value, evidence):
        if previous != value:
            rules.append(
                {
                    "key": key,
                    "previous": previous,
                    "value": value,
                    "evidence": evidence,
                    "source": after.project_name,
                    "actions": ["once", "save", "ignore"],
                }
            )

    for key in (
        "use_module_boxes",
        "add_module_notes",
        "wiring_style",
        "signal_flow",
        "component_pitch_x_mm",
        "component_pitch_y_mm",
        "min_pin_stub_mm",
    ):
        if key in old.fallback_fields or key in new.fallback_fields:
            continue
        a, b = getattr(old.profile, key), getattr(new.profile, key)
        if key.endswith("_mm") and abs(a - b) < 0.25:
            continue
        evidence = f"{a} → {b}"
        if key == "wiring_style":
            evidence += f"（网标 {len(before.net_labels)} → {len(after.net_labels)}，线段 {len(before.wires)} → {len(after.wires)}）"
        suggest(key, a, b, evidence)
    packages = defaultdict(list)
    for c in before.components:
        d = after.get_component(c.designator)
        if not d or not is_passive(c) or not is_passive(d):
            continue
        a, b = case_size(c.package), case_size(d.package)
        if a != b and a and b and b.isdigit():
            packages[b].append((c.designator, a))
    if len(packages) == 1:
        package, parts = next(iter(packages.items()))
        suggest(
            "preferred_passive_package",
            parts[0][1],
            package,
            "，".join(f"{ref} {a} → {package}" for ref, a in parts)
            + "。用于新图，已有器件替换仍需单独确认",
        )
    elif packages:
        warnings.append("封装改动方向不一致，未学习")
    # A rename is only evidenced by an unchanged, nonempty equivalence class.
    names = {n.net_name for n in before.nets}
    updated = {frozenset(n.nodes): n.net_name for n in after.nets if n.nodes}
    styles = defaultdict(list)
    for n in before.nets:
        other = updated.get(frozenset(n.nodes))
        if not other or other == n.net_name:
            continue
        if other in names:
            warnings.append(f"{other} 重名，保留原网名")
            continue
        a, b = VOLTAGE.fullmatch(n.net_name), VOLTAGE.fullmatch(other)
        if a and b and a["voltage"].upper() == b["voltage"].upper():
            styles[
                {"VCC_": "vcc_prefix", "+": "plus_prefix", "": "bare_voltage"}[
                    (b["prefix"] or "").upper()
                ]
            ].append(f"{n.net_name} → {other}")
        elif GROUND.fullmatch(n.net_name) and GROUND.fullmatch(other):
            suggest("gnd_name", n.net_name, other, f"{n.net_name} → {other}")
        elif n.net_name.replace("_", "").casefold() == other.replace("_", "").casefold():
            suggest(
                "net_naming_case",
                old.profile.net_naming_case,
                new.profile.net_naming_case,
                f"{n.net_name} → {other}",
            )
    if len(styles) == 1:
        value, events = next(iter(styles.items()))
        suggest("power_rail_style", old.profile.power_rail_style, value, "，".join(events))
    elif styles:
        warnings.append("电源网命名冲突，未学习")
    if set(updated) != {frozenset(n.nodes) for n in before.nets if n.nodes}:
        warnings.append("引脚拓扑改变，未将拆网或并网作为改名学习")
    return {"candidates": rules, "warnings": warnings}


def apply_learning(candidates):
    if not isinstance(candidates, list):
        raise TypeError("请选择学习项")
    with STYLE_LOCK:
        style = load_personal()
        saved = {}
        once = {}
        previous = {}
        for rule in candidates:
            key, action = rule["key"], rule["action"]
            if key not in PERSONAL_FIELDS or action not in ("once", "ignore", "save"):
                raise ValueError("无效学习项或动作")
            if action == "ignore":
                continue
            if key in once or key in saved:
                raise ValueError("同一项只能确认一次")
            value = rule["value"]
            if action == "once":
                once[key] = value
                continue
            old = style.preferences[key]
            previous[key] = old.model_dump()
            sources = old.sources.copy() if old.value == value else []
            sources.append(rule["source"])
            style.preferences[key] = Preference(
                value=value,
                sources=list(dict.fromkeys(sources)),
                confidence=1,
                support_count=(old.support_count if old.value == value else 0) + 1,
            )
            saved[key] = {"value": value, "source": rule["source"], "evidence": rule["evidence"]}
        effective = style.effective(once)
        if saved:
            style.history.append({"changes": saved, "previous": previous})
            save_personal(style)
        return {**style.payload(), "once": once, "effective_profile": effective.model_dump()}


def undo_learning():
    with STYLE_LOCK:
        style = load_personal()
        if not style.history:
            raise ValueError("没有可撤销的学习记录")
        last = style.history.pop()
        for key, old in last["previous"].items():
            style.preferences[key] = Preference.model_validate(old)
        return save_personal(style).payload()
