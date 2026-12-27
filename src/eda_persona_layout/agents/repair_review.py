"""Compare two independent audits of a proposed electrical change."""

import re
from dataclasses import asdict, dataclass

from ..core.revision_meta import digest

_OUTCOMES = {
    "repaired": "复验通过",
    "improved": "部分改善，仍有阻断项",
    "regressed": "复验出现新问题",
    "stalled": "复验未见改善",
}
_OPEN = re.compile(r"(?:NC|NO[_ -]?CONNECT|MECH(?:ANICAL)?|SHELL|SHIELD)[_ -]?\d*", re.IGNORECASE)


def topology_id(design):
    """Ignore presentation, list order and coordinates when detecting a cycle."""
    parts = {
        c.designator: (
            c.role,
            c.name,
            c.package,
            c.value,
            c.polarity,
            c.rated_voltage,
            c.is_series_passive,
            sorted((p.number, p.name, p.net or "") for p in c.pins),
        )
        for c in design.components
    }
    nodes = {n.net_name: sorted(n.nodes) for n in design.nets}
    rails = sorted(
        (r.net_name, r.nominal_v, r.source_designator or "", r.is_ground)
        for r in design.power_rails
    )
    return digest([parts, nodes, rails])


def repair_scope_errors(original, revised):
    """A repair request grants no authority to remove existing circuitry."""
    errors = []
    parts = {c.designator: c for c in revised.components}
    nets = {tuple(node): net.net_name for net in revised.nets for node in net.nodes}
    for part in original.components:
        ref = part.designator
        other = parts.get(ref)
        if other is None:
            errors.append(f"{ref} 缺失")
            continue
        if part.role in {"protection", "led", "power"} and other.role != part.role:
            errors.append(f"{ref} 的 {part.role} 功能被移除")
        pins = {p.number: p for p in other.pins}
        for old in part.pins:
            p = pins.get(old.number)
            if p is None:
                errors.append(f"{ref}.{old.number} 引脚缺失")
            elif old.net and not _OPEN.fullmatch(old.net) and not _OPEN.fullmatch(old.name):
                new_net = nets.get((ref, p.number))
                if not new_net or _OPEN.fullmatch(new_net) or _OPEN.fullmatch(p.name):
                    errors.append(f"{ref}.{old.number} 原接 {old.net}，现断开或标为 NC")
    return errors


@dataclass(frozen=True, order=True)
class _Issue:
    code: str
    severity: str
    designators: tuple[str, ...]
    net_names: tuple[str, ...]
    terminals: tuple[tuple[str, str, str], ...]
    detail: str


def _blockers(design, report):
    # One issue may be indexed under several references in a CriticReport.
    nodes = {n.net_name: n.nodes for n in design.nets}
    issues = set()
    for ref, entries in report.findings_by_designator.items():
        for item in entries:
            code = item["code"]
            if (
                item["severity"] not in {"P0", "P1"}
                and code != "A4_TITLE_BLOCK"
                and not any(
                    v.code == code for v in getattr(report.layout_metrics, "violations", ())
                )
            ):
                continue
            refs = tuple(sorted(item.get("designators") or [ref]))
            nets = tuple(sorted(item.get("net_names") or []))
            pins = sorted(
                (r, pin, net) for net in nets for r, pin in nodes.get(net, ()) if r in refs
            )
            detail = item.get("message", "") if not pins else ""
            issues.add(_Issue(code, item["severity"], refs, nets, tuple(pins), detail))
    return issues


@dataclass(frozen=True)
class ReviewBaseline:
    topology: str
    issues: frozenset[_Issue]
    origin: str

    @classmethod
    def capture(cls, design, report, origin):
        return cls(topology_id(design), frozenset(_blockers(design, report)), origin)

    def compare(self, design, report):
        after = _blockers(design, report)
        added = after - self.issues
        resolved = self.issues - after
        remaining = self.issues & after
        now = topology_id(design)
        if report.passed and not after:
            outcome = "repaired"
        elif added:
            outcome = "regressed"
        elif resolved and remaining:
            outcome = "improved"
        else:
            outcome = "stalled"
        result = {
            "origin": self.origin,
            "outcome": outcome,
            "recheck_passed": report.passed,
            "before_topology": self.topology,
            "after_topology": now,
            "same_topology": now == self.topology,
            "resolved": [asdict(i) for i in sorted(resolved)],
            "remaining": [asdict(i) for i in sorted(remaining)],
            "added": [asdict(i) for i in sorted(added)],
        }
        summary = (
            f"{_OUTCOMES[outcome]} · 消除 {len(resolved)}，保留 {len(remaining)}，新增 {len(added)}"
        )
        if result["same_topology"]:
            summary += " · 电气拓扑未变"
        return outcome, summary, result
