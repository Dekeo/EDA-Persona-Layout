"""Extract evidence from domain data or folder projects; report sparse evidence."""

import itertools
import re
from collections import Counter, defaultdict
from math import dist
from pathlib import Path
from statistics import mean, median
from typing import Any

from pydantic import BaseModel

from ..core.models import CircuitDesign, ComponentSpec
from ..eda.eprj3 import Eprj3IO
from .profile import (
    PersonalStyle,
    Preference,
    StyleProfile,
    load_profile,
    load_profile_safe,
    save_profile,
)

__all__ = [
    "StyleExtractionReport",
    "StyleProfiler",
    "load_profile",
    "load_profile_safe",
    "save_profile",
]

VOLTAGE = re.compile(r"(?P<prefix>VCC_|\+)?(?P<voltage>\d+(?:V\d*|\.\d+V))$", re.IGNORECASE)
GROUND = re.compile(r"(?:GND|GROUND|VSS|0V)$", re.IGNORECASE)


class StyleExtractionReport(BaseModel):
    profile: StyleProfile
    source_projects: list[str]
    stats: dict[str, Any]
    warnings: list[str]
    fallback_fields: list[str]


def case_size(package):
    match = re.search(r"(?<!\d)(0201|0402|0603|0805|1206|1210|2010|2512)(?!\d)", package)
    return match[1] if match else package


def stage(c: ComponentSpec) -> int:
    label = f"{c.name} {c.module}".lower()
    if c.role == "connector":
        return 2 if any(s in label for s in ("output", "swd", "uart", "debug")) else 0
    if c.role == "power" or any(s in label for s in ("regulator", "ldo", "usb")):
        return 0
    if c.role in ("mcu", "ic", "crystal") or c.designator.startswith(("U", "Y")):
        return 1
    return 2


def is_passive(c: ComponentSpec) -> bool:
    return c.role in ("passive", "decoupling") or (
        c.role == "other" and bool(re.fullmatch(r"[RC]\d+", c.designator, re.IGNORECASE))
    )


class StyleProfiler:
    save_profile = staticmethod(save_profile)
    load_profile = staticmethod(load_profile)
    load_profile_safe = staticmethod(load_profile_safe)

    @staticmethod
    def extract_from_designs(
        designs: list[CircuitDesign], profile_name: str = "extracted"
    ) -> StyleExtractionReport:
        profile = StyleProfile(profile_name=profile_name)
        warnings: list[str] = []
        fallback: set[str] = set()
        packages: Counter[str] = Counter()
        parts: dict[str, Counter[str]] = defaultdict(Counter)
        rail_styles: Counter[str] = Counter()
        grounds: Counter[str] = Counter()
        directions: Counter[str] = Counter()
        lengths = []
        labels = 0
        signal_lengths = []
        signal_labels = 0
        missing_package, missing_lcsc = 0, 0
        for design in designs:
            labels += len(design.net_labels)
            lengths.extend(dist((w.start.x, w.start.y), (w.end.x, w.end.y)) for w in design.wires)
            rails = {r.net_name for r in design.power_rails} | {
                n.net_name
                for n in design.nets
                if VOLTAGE.fullmatch(n.net_name) or GROUND.fullmatch(n.net_name)
            }
            signal_lengths.extend(
                dist((w.start.x, w.start.y), (w.end.x, w.end.y))
                for w in design.wires
                if w.net_name not in rails
            )
            signal_labels += sum(label.net_name not in rails for label in design.net_labels)
            known_grounds = {r.net_name for r in design.power_rails if r.is_ground}
            for name in sorted(
                {n.net_name for n in design.nets} | {r.net_name for r in design.power_rails}
            ):
                if name in known_grounds or GROUND.fullmatch(name):
                    grounds[name] += 1
                elif match := VOLTAGE.fullmatch(name):
                    prefix = (match["prefix"] or "").upper()
                    rail_styles[
                        {"+": "plus_prefix", "VCC_": "vcc_prefix", "": "bare_voltage"}[prefix]
                    ] += 1
            stages = defaultdict(list)
            for c in design.components:
                stages[stage(c)].append(c.sch_pos)
                if not is_passive(c):
                    continue
                if not c.package:
                    missing_package += 1
                else:
                    packages[case_size(c.package)] += 1
                if not c.lcsc_part:
                    missing_lcsc += 1
                elif c.package and c.value:
                    parts[f"{c.value}:{c.package}"][c.lcsc_part] += 1
            centers = [
                (mean(p.x for p in stages[i]), mean(p.y for p in stages[i])) for i in sorted(stages)
            ]
            if len(centers) >= 2:
                dx = centers[-1][0] - centers[0][0]
                dy = centers[0][1] - centers[-1][1]
                if max(dx, dy) > 0:
                    directions["left_to_right" if dx >= dy else "top_to_bottom"] += 1
            if not design.net_labels:
                warnings.append(f"{design.project_name}: no network labels")

        def missing(field: str, reason: str) -> None:
            warnings.append(f"{field}: {reason}")
            fallback.add(field)

        ratio = labels / max(1, len(lengths))
        average = mean(lengths) if lengths else 0.0
        # Supply labels are common even on direct-wired sheets. Prefer signal-net evidence.
        signal_ratio = signal_labels / len(signal_lengths) if signal_lengths else ratio
        typical = mean(signal_lengths) if signal_lengths else average
        if not labels and not lengths:
            missing("wiring_style", "no wires or labels, using modular default")
        elif not labels:
            profile.wiring_style = "direct_signal_flow"
            missing("net_labels", "no labels sampled; inferred from wires only")
        elif signal_ratio >= 0.65 and (
            typical <= 2.5 * profile.min_pin_stub_mm or signal_ratio >= 1
        ):
            profile.wiring_style = "net_label_modular"
        elif signal_ratio <= 0.45 or (
            signal_ratio < 0.60 and typical > 3 * profile.min_pin_stub_mm
        ):
            profile.wiring_style = "direct_signal_flow"
        else:
            profile.wiring_style = "hybrid"
        profile.use_module_boxes = profile.wiring_style != "direct_signal_flow"
        for key, votes in (
            ("signal_flow", directions),
            ("preferred_passive_package", packages),
            ("power_rail_style", rail_styles),
            ("gnd_name", grounds),
        ):
            if votes:
                setattr(profile, key, votes.most_common(1)[0][0])
            else:
                missing(key, "insufficient evidence, using default")
        profile.preferred_lcsc_parts = {k: v.most_common(1)[0][0] for k, v in parts.items()}
        if missing_package:
            missing("preferred_passive_package", f"{missing_package} missing packages excluded")
        if missing_lcsc or not parts:
            missing(
                "preferred_lcsc_parts",
                f"{missing_lcsc} missing parts; only observed matches retained",
            )
        boxes = [
            d.metadata["sheet_module_boxes"] for d in designs if "sheet_module_boxes" in d.metadata
        ]
        if boxes:
            profile.use_module_boxes = sum(bool(v) for v in boxes) > len(boxes) / 2
            profile.add_module_notes = (
                sum(
                    d.metadata.get("sheet_notes", 0) > d.metadata.get("sheet_module_boxes", 0)
                    for d in designs
                )
                > len(designs) / 2
            )
        for axis in ("x", "y"):
            pitches = []
            for d in designs:
                rows = defaultdict(set)
                for c in d.components:
                    p = c.sch_pos
                    rows[round(p.y if axis == "x" else p.x, 3)].add(getattr(p, axis))
                for row in rows.values():
                    coords = sorted(row)
                    pitches.extend(b - a for a, b in itertools.pairwise(coords) if b - a >= 2.54)
            key = f"component_pitch_{axis}_mm"
            if pitches:
                setattr(profile, key, round(median(pitches), 3))
            else:
                fallback.add(key)
        stubs = [v for v in lengths if 0.5 <= v <= 15.24]
        if labels and stubs:
            profile.min_pin_stub_mm = round(median(stubs), 3)
        else:
            fallback.add("min_pin_stub_mm")
        signals = [
            n.net_name
            for d in designs
            for n in d.nets
            if not VOLTAGE.fullmatch(n.net_name)
            and not GROUND.fullmatch(n.net_name)
            and not n.net_name.startswith("$")
        ]
        if signals:
            profile.net_naming_case = Counter(
                "UPPER_SNAKE"
                if name.isupper()
                else "PascalCase"
                if re.fullmatch("[A-Z][a-zA-Z0-9]+", name)
                else "preserve"
                for name in signals
            ).most_common(1)[0][0]
        else:
            fallback.add("net_naming_case")
        return StyleExtractionReport(
            profile=profile,
            source_projects=[d.project_name for d in designs],
            stats={
                "project_count": len(designs),
                "wire_count": len(lengths),
                "label_count": labels,
                "mean_wire_length_mm": average,
                "labels_per_wire": ratio,
                "signal_labels_per_wire": signal_ratio,
                "package_votes": dict(packages),
                "rail_style_votes": dict(rail_styles),
            },
            warnings=warnings,
            fallback_fields=sorted(fallback),
        )

    @classmethod
    def extract_from_projects(
        cls, project_dirs: list[Path], profile_name: str = "extracted"
    ) -> StyleExtractionReport:
        designs, paths, warnings = [], [], []
        for directory in project_dirs:
            try:
                designs.append(Eprj3IO.read_schematic(directory))
                paths.append(str(directory))
            except (OSError, ValueError) as exc:
                warnings.append(f"{directory}: skipped ({exc})")
        report = cls.extract_from_designs(designs, profile_name)
        report.source_projects = paths
        report.warnings.extend(warnings)
        if warnings:
            report.fallback_fields.append("source_projects")
        return report


def extract_personal(project_paths):
    """One vote per distinct project and habit, with explicit ties and unsupported settings."""
    if not isinstance(project_paths, list) or not project_paths:
        raise ValueError("至少需要一个参考工程")
    projects = {}
    for path in project_paths:
        root = Path(path).resolve()
        if root.is_file() and root.suffix.lower() == ".eprj3":
            root = root.parent
        if root not in projects:
            projects[root] = Eprj3IO.read_schematic(root)
    reports = [StyleProfiler.extract_from_designs([d]) for d in projects.values()]
    style = PersonalStyle()
    sampled = {
        "wiring_style",
        "signal_flow",
        "use_module_boxes",
        "power_rail_style",
        "net_naming_case",
        "preferred_passive_package",
        "preferred_lcsc_parts",
        "component_pitch_x_mm",
        "component_pitch_y_mm",
        "min_pin_stub_mm",
        "add_module_notes",
        "gnd_name",
    }
    for key in sampled:
        votes = defaultdict(list)
        values = {}
        for report in reports:
            value = getattr(report.profile, key)
            if key in report.fallback_fields and not (
                (key == "preferred_passive_package" and report.stats["package_votes"])
                or (key == "preferred_lcsc_parts" and value)
            ):
                continue
            token = repr(value)
            votes[token].extend(report.source_projects)
            values[token] = value
        if not votes:
            continue
        ordered = sorted(votes, key=lambda k: -len(votes[k]))
        winner = ordered[0]
        tied = len(ordered) > 1 and len(votes[winner]) == len(votes[ordered[1]])
        if tied:
            style.preferences[key].fallback_reason = "工程证据冲突，票数相同，使用默认值"
            style.preferences[key].sources = [s for group in votes.values() for s in group]
            continue
        count = len(votes[winner])
        style.preferences[key] = Preference(
            value=values[winner],
            sources=votes[winner],
            support_count=count,
            confidence=round(count / max(2, len(reports)), 3),
            fallback_reason="仅一份样本，待确认"
            if len(reports) == 1
            else "存在不同习惯，采用多数值"
            if len(votes) > 1
            else None,
        )
    return style
