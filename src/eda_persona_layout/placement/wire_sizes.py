"""Physical sizes of saved tracks and through vias, in millimetres.

Observed sizes are routing preferences, never a substitute for the original
fabrication rules or current-carrying capacity and impedance verification.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from math import dist, fsum


@dataclass(frozen=True)
class WireSizes:
    widths: dict[str, dict[float, float]]
    vias: dict[str, Counter]
    common_via: tuple[float, float] | None

    @classmethod
    def read(cls, copper):
        widths = defaultdict(lambda: defaultdict(list))
        vias = defaultdict(Counter)
        counts = Counter()
        for track in copper["tracks"]:
            length = dist(track["start"], track["end"])
            if length > 1e-9:
                widths[track["net"]][round(track["width"], 6)].append(length)
        for via in copper["vias"]:
            pair = (round(via["drill"], 6), round(via["diameter"], 6))
            vias[via["net"]][pair] += 1
            counts[pair] += 1
        weights = {
            name: {w: round(fsum(values), 6) for w, values in sorted(group.items())}
            for name, group in widths.items()
        }
        return cls(weights, dict(vias), cls._typical(counts))

    @staticmethod
    def _typical(weights):
        # Longer runs carry more weight than the number of short segments.
        # Ties favour the larger size, independently of serialization order.
        return max(weights, key=lambda n: (weights[n], n)) if weights else None

    def main_width(self, net):
        return self._typical(self.widths.get(net))

    def preferred_via(self, net):
        return self._typical(self.vias.get(net)) or self.common_via

    def report(self, net):
        group = self.widths.get(net, {})
        return {
            "main_mm": self.main_width(net),
            "minimum_mm": min(group, default=None),
            "by_width": [{"width_mm": w, "length_mm": length} for w, length in group.items()],
            "vias": [
                {"drill_mm": d, "diameter_mm": outer, "count": n}
                for (d, outer), n in sorted(self.vias.get(net, {}).items())
            ],
        }

    def compare(self, net, after):
        first, second = self.report(net), after.report(net)
        narrow = round(
            fsum(
                row["length_mm"]
                for row in second["by_width"]
                if first["minimum_mm"] is not None and row["width_mm"] < first["minimum_mm"] - 1e-5
            ),
            6,
        )
        via_types = [
            row
            for row in second["vias"]
            if not any(
                abs(row["drill_mm"] - d) <= 1e-5 and abs(row["diameter_mm"] - outer) <= 1e-5
                for d, outer in self.vias.get(net, {})
            )
        ]
        reduced = (
            first["main_mm"] is not None
            and second["main_mm"] is not None
            and second["main_mm"] < first["main_mm"] - 1e-5
        )
        return {
            "before": first,
            "after": second,
            "new_narrow_length_mm": narrow,
            "main_reduced": reduced,
            "new_via_types": via_types,
            "needs_review": bool(narrow or reduced or via_types),
        }


_LABELS = {"width_mm": "线宽", "drill_mm": "过孔孔径", "diameter_mm": "过孔外径"}


def gauge_locks(copper, requested):
    """Resolve only a single, provable dimension from the unmodified board."""
    sizes = WireSizes.read(copper)
    result = {}
    for net in sorted(requested):
        if net not in sizes.widths:
            raise ValueError(f"{net} 缺少可核对的原板线段，无法确定布线尺寸")
        result[net] = {}
        for name in sorted(requested[net]):
            if name not in _LABELS:
                raise ValueError(f"{net} 未知布线尺寸 {name}")
            if name == "width_mm":
                values = set(sizes.widths[net])
            else:
                index = 0 if name == "drill_mm" else 1
                values = {pair[index] for pair in sizes.vias.get(net, {})}
            if not values:
                raise ValueError(f"{net} 原板没有过孔，无法确定{_LABELS[name]}")
            if max(values) - min(values) > 1e-5:
                display = "、".join(f"{v:g}" for v in sorted(values))
                raise ValueError(
                    f"{net} 原板{_LABELS[name]}有多种规格（{display} mm），无法逐段指定。"
                    f"如需完整保留原线，可写“禁止重布 {net}”"
                )
            result[net][name] = min(values)
    return result


def describe_gauges(locked):
    for net, values in locked.items():
        dimensions = "，".join(
            f"{_LABELS[field]} {values[field]:g} mm" for field in _LABELS if field in values
        )
        vias = "（如有过孔，逐孔核对）" if values.keys() - {"width_mm"} else ""
        yield f"{net} 原板{dimensions}{vias}"


def require_gauges(copper, locked):
    """Re-check every saved primitive. Counts and main widths are insufficient."""
    if not locked:
        return
    sizes = WireSizes.read(copper)
    for net, values in locked.items():
        if net not in sizes.widths:
            raise ValueError(f"{net} 候选缺少可核对的线段")
        for field, target in values.items():
            if field == "width_mm":
                current = sizes.widths[net]
            else:
                current = {
                    pair[0 if field == "drill_mm" else 1] for pair in sizes.vias.get(net, {})
                }
            for value in sorted(current):
                if abs(value - target) > 1e-5:
                    raise ValueError(
                        f"{net} {_LABELS[field]}需保持 {target:g} mm，候选出现 {value:g} mm。请核对原板尺寸或调整器件位置。"
                    )
