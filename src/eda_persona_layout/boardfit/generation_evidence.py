"""Reconstruct the supported lamp, charge and supply paths from each delivered view.

No requirement parsing or topology builder is used here. The snapshot, wires and
embedded symbols, PCB PAD_NET records and CSV each provide their own endpoints.
A declaration of cell protection is design evidence only, never a measurement.
"""

import csv
import io
import json
import re
import unicodedata
from dataclasses import dataclass

from ..agents.generation_quantities import BATTERY, MAIN, STATUS, TOTAL, RequirementError
from ..core.passives import nominal_si, validate_passive_value
from ..core.revision_meta import digest

CONTRACT_FILE = "generation_requirements.json"
REVIEW_FILE = "generation_review.json"
BOM_FIELDS = ["位号", "名称", "数值", "封装", "模型选择项", "读回的逻辑接线"]
PARAMETERS = {
    "program": ("充电设定电阻", "resistor"),
    "timing_r": ("定时电阻", "resistor"),
    "timing_c": ("定时电容", "capacitor"),
    "emitter": ("发射极电阻", "resistor"),
    "indicator_series": ("充电指示顺序", None),
}
_METHOD = {
    "modules": "模型选择模块",
    "terminals": "模型逐脚选网",
    "mock": "合成样板规则",
    "reference": "工作台样板选择",
    "direct": "直接生成方案",
}
_SOURCES = {"logical": "逻辑网表", "pcb": "PCB", "schematic": "原理图", "bom": "BOM"}


def read_bom(data):
    """Parse the concrete component list. Never fill missing values from a design."""
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    if next(reader, None) != BOM_FIELDS:
        raise ValueError("BOM 列定义异常")
    parts = {}
    for line, row in enumerate(reader, 2):
        if len(row) != len(BOM_FIELDS):
            raise ValueError(f"BOM 第 {line} 行列数不完整")
        ref, name, value, package, choices, raw = row
        if not ref or ref in parts:
            raise ValueError(f"BOM 位号缺失或重复 {ref}")
        validate_passive_value(ref, name, "other", value)
        pins = {}
        for entry in raw.split():
            pin, sep, net = entry.partition("=")
            if not pin or not sep or not net or pin in pins or "=" in net:
                raise ValueError(f"BOM 第 {line} 行接线异常 {ref}.{entry}")
            pins[pin] = net
        parts[ref] = {
            "name": name,
            "value": value,
            "package": package,
            "pins": pins,
            "choices": choices,
        }
    if not parts:
        raise ValueError("BOM 未列器件")
    return parts


def check_bom(data, parts, links):
    actual = read_bom(data) if isinstance(data, bytes) else data
    if actual.keys() != parts.keys():
        raise ValueError("BOM 位号与图纸不符 " + "、".join(sorted(actual.keys() ^ parts.keys())))
    for ref, part in parts.items():
        row = actual[ref]
        expected = {pin: net for pin, net in part["pins"].items() if net}
        if (
            any(row[k] != part[k] for k in ("name", "value", "package"))
            or row["choices"] != "、".join(k for k, refs in links.items() if ref in refs)
            or row["pins"] != expected
        ):
            raise ValueError(f"BOM 中 {ref} 的名称、数值、封装、来源或接线与原生文件不符")
    return actual


def _inventory(design, section=None):
    """A PCB component's embedded 'pins' is not proof of its pad nets."""
    parts = {}
    for c in design.components:
        ref = c.designator
        if ref in parts:
            raise ValueError(f"重复位号 {ref}")
        parts[ref] = {"name": c.name, "value": c.value, "package": c.package, "pins": {}}
    for net in design.nets:
        for ref, pin in net.nodes:
            if ref not in parts or pin in parts[ref]["pins"]:
                raise ValueError(f"{ref}.{pin} 端点缺失或重复")
            parts[ref]["pins"][pin] = net.net_name
    native = getattr(design, "_eprj3_source", None)
    if section and native and section in native.docs:
        # A page resolves the name via DEVICE. Its COMPONENT descriptor can
        # disagree, so inspect the actual descriptor as a second observation.
        from ..eda.eprj3 import _parts

        for _, _, attrs in _parts(native.main(section)):
            ref = attrs.get("Designator")
            if ref not in parts or "DeviceName" not in attrs:
                continue
            descriptor = attrs["DeviceName"]
            if isinstance(descriptor, str) and descriptor.startswith("{"):
                descriptor = json.loads(descriptor).get("name")
            if descriptor != parts[ref]["name"]:
                parts[ref]["descriptor_mismatch"] = descriptor
    return parts


def _same(a, b):
    return a and b and a == b


def _single(items):
    return items[0] if len(items) == 1 else None


@dataclass
class _Observer:
    """Follow conductor endpoints without assuming D1/D2, J2 or a specific net name."""

    parts: dict
    rails: tuple | None = None

    def refs(self, pattern, *, package=False):
        return sorted(
            ref
            for ref, row in self.parts.items()
            if re.search(
                pattern,
                row["name"] + " " + row["value"] + (" " + row["package"] if package else ""),
                re.IGNORECASE,
            )
        )

    def one(self, pattern, **kwargs):
        return _single(self.refs(pattern, **kwargs))

    def net(self, ref, pin):
        return self.parts.get(ref, {}).get("pins", {}).get(str(pin))

    def bridge(self, start, end, *, kind="resistor", allowed=None):
        if not start or not end or start == end:
            return None
        found = []
        for ref, row in self.parts.items():
            if len(row["pins"]) != 2 or set(row["pins"].values()) != {start, end}:
                continue
            pattern = "resistor|电阻" if kind == "resistor" else "capacitor|mlcc|电容"
            if not re.search(pattern, row["name"], re.IGNORECASE):
                continue
            value = nominal_si(kind, row["value"])
            if allowed is None or value in allowed:
                found.append(ref)
        return _single(found)

    def evidence(self, value, refs, related=(), *, issues=(), **extra):
        names = sorted({r for r in refs if r})
        scope = sorted({*names, *(r for r in related if r)})
        terms = {
            f"{ref}.{pin}": net
            for ref in scope
            for pin, net in sorted(self.parts[ref]["pins"].items())
        }
        problems = list(issues)
        for ref in scope:
            raw = self.parts[ref]
            if "descriptor_mismatch" in raw:
                problems.append(
                    f"{ref} 实例名称 {raw['descriptor_mismatch']} 与库名 {raw['name']} 不符"
                )
        return {
            "value": value,
            "refs": names,
            "related": scope,
            "labels": {ref: self.parts[ref]["name"] for ref in names},
            "terminals": terms,
            "nets": sorted(set(terms.values())),
            "issues": problems,
            **extra,
        }

    def measure(self, items):
        chip = self.one(r"\bTP4056\b")
        timer = self.one(r"\bTLC555\b")
        driver = self.one(r"\bBCV47\b")
        accessories = {
            "power_switch": self.refs(r"\bSPST\b", package=True),
            "usb_port": self.refs(r"(?:USB|TYPE)[ -]?C\b"),
            "cell_port": self.refs(r"\bbattery\b|电池|\bprotected\b.+\b1S\b"),
        }
        switch = _single(accessories["power_switch"])
        port = _single(accessories["usb_port"])
        battery = _single(accessories["cell_port"])
        gnd, bat, prog = self.net(chip, 3), self.net(chip, 5), self.net(chip, 2)
        vbus, sink = self.net(chip, 4), self.net(chip, 7)
        vin, ramp, dis = self.net(timer, 8), self.net(timer, 2), self.net(timer, 7)
        collector, emitter = self.net(driver, 3), self.net(driver, 2)
        power = self._power(battery, chip, switch, timer, port, bat, gnd, vin, vbus)
        cc = self._cc_paths(port, gnd)
        if "cc_paths" not in items:
            power["issues"].extend(cc["issues"])

        lamps = self.refs(r"(?<![a-z])LED(?![a-z])|发光二极管|呼吸灯|指示灯")
        loads, indicators, resistors, order = [], [], [], []
        bad_main, bad_status = [], []
        if not _same(ramp, self.net(timer, 6)) or not _same(ramp, self.net(driver, 1)):
            bad_main.append("未找到定时斜坡与驱动基极的共同网络")
        branches = {}
        for ref in lamps:
            plus, minus = self.net(ref, 2), self.net(ref, 1)
            name = self.parts[ref]["name"]
            if _same(minus, collector):
                loads.append(ref)
                limiter = self.bridge(vin, plus, allowed={51})
                if limiter:
                    branches[ref] = limiter
                if not _same(plus, vin) and not limiter:
                    bad_main.append(f"{ref} 阳极缺少开关电源或独立均流支路")
                if re.search("charge|indicator|指示|状态", name, re.IGNORECASE):
                    bad_main.append(f"{ref} 标作指示灯却接在呼吸驱动回路")
                continue
            if _same(minus, sink):
                resistor = self.bridge(vbus, plus, allowed={1000, 2200})
                placement = "R_LED"
            elif _same(plus, vbus):
                resistor = self.bridge(minus, sink, allowed={1000, 2200})
                placement = "LED_R"
            else:
                resistor = None
            if resistor:
                indicators.append(ref)
                resistors.append(resistor)
                order.append(placement)
                if re.search("breath|主灯|呼吸", name, re.IGNORECASE):
                    bad_status.append(f"{ref} 标作主灯却接在充电指示支路")
            else:
                bad_status.append(f"{ref} 无法归入呼吸驱动或充电指示支路")
        ballast = set(branches.values())
        if len(loads) == 8 and len(ballast) != 8:
            bad_main.append("八颗主灯没有各自独立的均流支路")
        if not indicators:
            bad_status.append("找不到从输入电源经指示灯和电阻到充电状态脚的完整路径")
        answer = {
            MAIN: self.evidence(len(loads), loads, [driver, timer, *ballast], issues=bad_main),
            STATUS: self.evidence(
                len(indicators), indicators, [chip, *resistors], issues=bad_status
            ),
            TOTAL: self.evidence(len(lamps), lamps, issues=bad_main + bad_status),
            BATTERY: power,
            "indicator_series": self.evidence(
                _single(order), [*resistors, *indicators], [chip], issues=bad_status
            ),
        }
        if "cc_paths" in items:
            answer["cc_paths"] = cc
        if "main_branches" in items:
            answer["main_branches"] = self.evidence(
                len(ballast), loads, [driver, *ballast], branches=branches, issues=bad_main
            )
        if "indicator_pair" in items:
            pair = None
            if len(indicators) == len(resistors) == 1:
                pair = f"{indicators[0]} 串联 {resistors[0]}"
            answer["indicator_pair"] = self.evidence(
                pair, [*indicators, *resistors], [chip], issues=bad_status
            )
        for key, x, y in (
            ("program", prog, gnd),
            ("timing_r", dis, ramp),
            ("timing_c", ramp, gnd),
            ("emitter", emitter, gnd),
        ):
            ref = self.bridge(x, y, kind=PARAMETERS[key][1])
            value = self.parts[ref]["value"] if ref else None
            answer[key] = self.evidence(value, [ref])
        for ref, item in items.items():
            if device := item.get("device_count"):
                refs = (
                    accessories[device]
                    if device in accessories
                    else self.refs(rf"\b{re.escape(device)}\b")
                )
                answer[ref] = self.evidence(len(refs), refs)
            elif package_ref := item.get("package_ref"):
                part = self.parts.get(package_ref)
                answer[ref] = self.evidence(
                    part["package"] if part else None,
                    [package_ref] if part else [],
                    issues=[] if part else [f"未见所需器件 {package_ref}"],
                )
            elif endpoint := item.get("endpoint"):
                name = endpoint["ref"]
                net = self.net(name, endpoint["pin"])
                answer[ref] = self.evidence(
                    net,
                    [name] if name in self.parts else [],
                    issues=[] if net else [f"未见所需端点 {ref} 的网络"],
                )
            elif item.get("passive_kind"):
                part = self.parts.get(ref)
                answer[ref] = self.evidence(
                    part["value"] if part else None,
                    [ref] if part else [],
                    issues=[] if part else [f"未见所需器件 {ref}"],
                )
        return answer

    def _cc_paths(self, port, gnd):
        """Follow each configuration pin to its own resistor and the common return."""
        paths, issues = [], []
        for pin in ("A5", "B5"):
            net = self.net(port, pin)
            resistor = self.bridge(net, gnd, allowed={5100})
            attached = [
                (ref, number)
                for ref, row in self.parts.items()
                for number, signal in row["pins"].items()
                if _same(signal, net)
            ]
            if not resistor or len(attached) != 2 or {r for r, _ in attached} != {port, resistor}:
                ends = "、".join(f"{ref}.{n}" for ref, n in attached)
                issues.append(
                    f"{port or '?'}.{pin} 的 CC 支路应独立经 5.1kΩ 接地，"
                    f"读到 {net or '缺网'}（{ends or '无端点'}）"
                )
                continue
            paths.append(
                {
                    "port": port,
                    "pin": pin,
                    "net": net,
                    "resistor": resistor,
                    "ohm": int(nominal_si("resistor", self.parts[resistor]["value"])),
                    "to": gnd,
                }
            )
        return self.evidence(
            len(paths), [port, *(p["resistor"] for p in paths)], issues=issues, paths=paths
        )

    def _power(self, battery, chip, switch, timer, port, bat, gnd, vin, vbus):
        issues = []
        label = self.parts.get(battery, {})
        description = unicodedata.normalize(
            "NFKC", label.get("name", "") + " " + label.get("value", "")
        )
        cells = set(
            re.findall(
                r"(?<![a-z0-9])([0-9]+S(?:[0-9]+P)?)(?![a-z0-9])",
                description.upper(),
                re.IGNORECASE,
            )
        )
        if not cells and re.search("单节", description):
            cells.add("1S")
        cell = _single(sorted(cells))
        if not re.search(r"\bprotected\b|带保护", description, re.IGNORECASE) or re.search(
            r"\b(?:unprotected|not|without|fake|series|parallel)\b"
            r"|无保护|未保护|不带保护|未接|并联|串联",
            description,
            re.IGNORECASE,
        ):
            issues.append(f"{battery or '电池'} 电池保护或配置声明缺失或相互矛盾")
        pairs = (
            (battery, 1, bat),
            (battery, 2, gnd),
            (switch, 1, bat),
            (switch, 2, vin),
            (timer, 4, vin),
            (timer, 1, gnd),
            (port, "A9", vbus),
            (port, "B9", vbus),
            (port, "A12", gnd),
            (port, "B12", gnd),
        )
        for ref, pin, expected in pairs:
            if not _same(expected, self.net(ref, pin)):
                issues.append(f"{ref or '?'}.{pin} 与充电、供电或回流路径不符")
        if not all([bat, gnd, vin, vbus]) or len({bat, gnd, vin, vbus}) != 4:
            issues.append("电池、电源输入、开关输出和公共地不独立")
        rails = []
        if self.rails is not None:
            for net, ref, volts in [(bat, battery, 3.7), (vin, switch, 3.7), (vbus, port, 5)]:
                rail = _single([r for r in self.rails if r.net_name == net])
                if not rail or rail.source_designator != ref or rail.nominal_v != volts:
                    issues.append(f"{net} 标称电压或供电来源不符")
                if rail:
                    rails.append(
                        {"net": net, "ref": rail.source_designator, "nominal_v": rail.nominal_v}
                    )
        return self.evidence(
            cell,
            [battery],
            [chip, switch, timer, port],
            issues=issues,
            rails=rails,
            scope="外部受保护电池为设计假设，保护电路、充电行为与实物安全未核实。",
        )


def _compare(key, expected, actual, *, kind=None):
    if actual is None or expected is None:
        return False
    kind = kind or PARAMETERS.get(key, ("", None))[1]
    if kind:
        return nominal_si(kind, actual) == nominal_si(kind, expected)
    return type(actual) is type(expected) and actual == expected


def _choice(key, assembly, value):
    selected = assembly.get("choices", {})
    if key == MAIN and "light" in selected:
        return selected["light"], {"single_red": 1, "ring8_red": 8}.get(selected["light"])
    if key == BATTERY and "cell" in selected:
        return selected["cell"], "1S" if selected["cell"] == "protected_1S" else None
    if key in selected:
        return selected[key], selected[key]
    return value, value


def _expected_items(record, assembly, logical):
    items = dict(record["items"])
    for key, (label, kind) in PARAMETERS.items():
        # Free model choices are checked against the approved set, not presented
        # as if the user had specified a numeric requirement.
        _, target = _choice(key, assembly, logical[key]["value"])
        if key not in items:
            items[key] = {
                "label": label,
                "expected": target,
                "source": "selection",
                "spans": [],
                "unit": {"resistor": "Ω", "capacitor": "F"}.get(kind, "从 VBUS 到 CHRG"),
            }
    return items


def _quantity(key, value):
    if value is None:
        return "待核"
    if key in {MAIN, STATUS, TOTAL}:
        return f"{value} 颗"
    if key == "indicator_series":
        return {"R_LED": "先电阻", "LED_R": "先灯"}.get(value, str(value))
    return str(value)


def _next_step(key, expected, views, method, delivered):
    if delivered:
        return "请检查相关文件中的器件和端点，再生成独立副本。"
    if key == MAIN and expected in (1, 8):
        indicator = views["logical"][STATUS]
        separate = (
            "D2 是独立的充电指示灯，不计入主灯。"
            if indicator["refs"] == ["D2"] and not indicator["issues"]
            else ""
        )
        name = {1: "单颗主灯", 8: "八灯环"}[expected]
        action = "选择" if method == "reference" else "提供"
        return f"{separate}请{action}“{name}”方案并重新核对。"
    if key in PARAMETERS:
        return "请按原话核对参数与接线顺序，再选择方案。"
    return "请核对原话与方案中的器件和接线，再重新选择。"


def _deviation(observation, logical):
    """Name the mismatched references without assuming that the PCB is correct."""
    refs = set(observation["refs"]) ^ set(logical["refs"])
    for field in ("labels", "terminals"):
        actual, proposed = observation[field], logical[field]
        refs.update(k for k in actual.keys() | proposed.keys() if actual.get(k) != proposed.get(k))
    return sorted(refs)


def discrepancy_sources(review):
    sources = []
    for row in review["rows"]:
        logical = row["proof"]["logical"]
        for source, observed in row["proof"].items():
            if source == "logical" or source in sources:
                continue
            if (
                observed["issues"]
                or _deviation(observed, logical)
                or observed["value"] != logical["value"]
            ):
                sources.append(source)
    return sources


def review_requirements(
    record, logical, *, method, assembly=None, pcb=None, schematic=None, bom=None
):
    """Compare a proposal or a completely re-opened set of engineering documents."""
    assembly = assembly or {}
    items = record["items"]
    views = {"logical": _Observer(_inventory(logical), tuple(logical.power_rails)).measure(items)}
    if pcb is not None:
        views["pcb"] = _Observer(_inventory(pcb, "PCB"), tuple(pcb.power_rails)).measure(items)
    if schematic is not None:
        views["schematic"] = _Observer(_inventory(schematic, "SCH_PAGE")).measure(items)
    if bom is not None:
        views["bom"] = _Observer(bom if isinstance(bom, dict) else read_bom(bom)).measure(items)
    delivered = len(views) > 1
    problems = list(record["problems"])
    physical = None
    if pcb is not None:
        from .physical_evidence import inspect_physical

        physical = inspect_physical(pcb)
        if physical["status"] == "conflict":
            problems.append(
                {
                    "key": "physical",
                    "code": "FOOTPRINT_CONFLICT",
                    "message": "实体焊盘或铜连接与盘上证据冲突。" + " / ".join(physical["errors"]),
                }
            )
    rows = []
    for key, item in _expected_items(record, assembly, views["logical"]).items():
        proof = {source: v[key] for source, v in views.items()}
        value = proof.get("pcb", proof["logical"])
        expected = item["expected"]
        kind = item.get("passive_kind")
        selection, chosen = _choice(key, assembly, proof["logical"]["value"])
        blocked = [p["message"] for p in record["problems"] if p["key"] == key]
        errors = []
        if not blocked and not _compare(key, expected, chosen, kind=kind):
            errors.append(f"要求 {_quantity(key, expected)}，方案为 {_quantity(key, chosen)}")
        if key in PARAMETERS and not any(
            _compare(key, option, chosen) for option in record["limits"][key]
        ):
            errors.append(f"方案的 {selection} 不在可核对范围内")
        for source, observed in proof.items():
            errors.extend(f"{_SOURCES[source]} · {issue}" for issue in observed["issues"])
            if (
                not blocked
                and not _compare(key, expected, observed["value"], kind=kind)
                and (delivered or observed["value"] != chosen)
            ):
                errors.append(f"{_SOURCES[source]}读到 {_quantity(key, observed['value'])}")
            for ref in item.get("required_refs", ()):
                if ref not in observed["refs"]:
                    errors.append(f"{_SOURCES[source]}中 {ref} 未承担此作用")
            for ref in item.get("excluded_refs", ()):
                if ref in observed["refs"]:
                    errors.append(f"{_SOURCES[source]}中 {ref} 不应承担此作用")
            changed = _deviation(observed, proof["logical"])
            if changed:
                errors.append(
                    f"{_SOURCES[source]}与逻辑网表的器件、名称或端点不一致（{'、'.join(changed)}）"
                )
        missing = [name for name in _SOURCES if name not in proof] if delivered else []
        if missing:
            errors.append("缺少 " + "、".join(_SOURCES[s] for s in missing))
        status = (
            ("missing" if missing else "conflict")
            if errors or blocked
            else ("pass" if delivered else "not_run")
        )
        reason = (
            "逻辑网表、原理图、PCB 和 BOM 一致。"
            if delivered
            else "方案逻辑符合要求。尚未导出，盘上复验未执行。"
        )
        if item.get("package_ref"):
            reason += "仅核对图纸封装名，实物版本、焊盘及装配待核。"
        if errors or blocked:
            spans = "、".join(dict.fromkeys("「" + s["text"] + "」" for s in item["spans"]))
            reason = " ".join(blocked) if blocked else f"{item['label']}{spans}，"
            if errors:
                reason += "，".join(dict.fromkeys(errors)).rstrip("。") + "。"
            if errors and not blocked:
                reason += _next_step(key, expected, views, method, delivered)
                problems.append(
                    {
                        "key": key,
                        "message": reason,
                        "spans": item["spans"],
                        "code": ("EXPORT_MISMATCH" if delivered else "PROPOSAL_MISMATCH"),
                    }
                )
        rows.append(
            {
                "key": key,
                **item,
                "choice": selection,
                "choice_source": _METHOD.get(method, method),
                "actual": value["value"] if delivered else None,
                "refs": value["refs"],
                "related": value["related"],
                "nets": value["nets"],
                "proof": proof,
                "status": status,
                "reason": reason,
            }
        )
    return {
        "version": 1,
        "input_sha256": record["input_sha256"],
        "revision": record["revision"],
        "method": method,
        "stage": "readback" if delivered else "proposal",
        "passed": delivered and not problems,
        "rows": rows,
        "problems": problems,
        "physical": physical,
        "scope": "根据各份文件的器件和端点分别复算。外接电池保护、充放电、封装与装配仍需实物核实。",
    }


def ensure_fulfilled(review):
    if review["problems"]:
        problem = review["problems"][0]
        raise RequirementError(
            " / ".join(dict.fromkeys(p["message"] for p in review["problems"])),
            code=problem["code"],
        )


def verify_contract(record, *, text, current):
    """A request and its exact evidence must survive the round trip as a unit."""
    if (
        record.get("text") != text
        or digest({k: v for k, v in record.items() if k != "revision"}) != record.get("revision")
        or digest(current) != digest(record)
    ):
        raise RequirementError(
            "原话或需求版本已变化，旧方案不能继续。请按当前原话重新核对。",
            code="STALE_REQUIREMENTS",
        )
