"""Compare two independently assessed measurement sheets, never two verdicts from a client."""

from itertools import zip_longest

_SIDES = ("original", "candidate")


def physical_datum(sheet):
    """Include the placement and all dimensional assumptions that accompanied the readings."""
    return {
        "board": sheet.board.model_dump(),
        "opening": sheet.opening.model_dump(),
        "housing": sheet.housing.model_dump(),
        "conditions": sheet.conditions.model_dump() if sheet.conditions else None,
        "copy_binding": sheet.copy_binding.model_dump() if sheet.copy_binding else None,
        "receipts": sheet.receipts.model_dump() if sheet.receipts else None,
        **{key: getattr(sheet, key).pattern.model_dump() for key in _SIDES},
    }


def _edits(before, after, path=()):
    if before == after:
        return
    if isinstance(before, dict) or isinstance(after, dict):
        left, right = before or {}, after or {}
        for key in sorted(left.keys() | right.keys()):
            yield from _edits(left.get(key), right.get(key), (*path, key))
    elif path[-1] == "pads":
        # A repeated pin is still a distinct input row. Do not coalesce by name.
        for index, (a, b) in enumerate(zip_longest(before or (), after or ())):
            yield from _edits(a, b, (*path, str(index)))
    else:
        yield path, before, after


def _source(sheet, path):
    section = path[0]
    if section in _SIDES:
        record = sheet[section]
        source = dict(record["source"])
        if path[1] == "fields":
            source.update(record["fields"].get(path[2], {}))
        elif path[1] == "pattern":
            field = "insertion_evidence" if path[2].startswith("insertion_") else "evidence"
            source["evidence"] = record["pattern"].get(field)
        return source
    if section in {"board", "opening", "housing", "conditions"}:
        # The opening is measured against the housing, with the same evidence.
        obj = sheet["housing" if section == "opening" else section]
        return {"evidence": obj and obj["evidence"]}
    return {"name": "用户试算上限" if section == "max_shift_mm" else "量测表标识"}


def _snapshot(report):
    study = report["travel"]
    return {
        "input_sha256": report["input_sha256"],
        "models": report["models"],
        "ref": report["ref"],
        "origin": report["origin"],
        **{k: v for k, v in study.items() if k not in {"labels", "method", "probe"}},
    }


def _problems(summary, kind):
    fields = {row["field"] for row in summary[kind]}
    if kind == "blockers" and summary["status"] == "shortfall":
        fields.add("max_shift_mm")
    return fields


def comparison(before, prior, after, report):
    left, right = before.model_dump(), after.model_dump()
    previous = _snapshot(prior)
    current = _snapshot(report)
    left["max_shift_mm"] = previous["limit_mm"]
    right["max_shift_mm"] = current["limit_mm"]
    changes, identity = [], []
    for path, old, new in _edits(left, right):
        field = ".".join(path)
        if path[0] in {"ref", "origin", "copy_binding", "receipts"} or field in {
            "original.model",
            "candidate.model",
        }:
            identity.append(field)
        changes.append(
            {
                "field": field,
                "previous": old,
                "current": new,
                "source_before": _source(left, path),
                "source_after": _source(right, path),
            }
        )
    delta = {}
    for kind in ("missing", "blockers"):
        a, b = _problems(previous, kind), _problems(current, kind)
        delta["cleared_" + kind] = sorted(a - b)
        delta["added_" + kind] = sorted(b - a)
    # Losing the ability to check a prior conflict does not prove resolution.
    unresolved = []
    for name in delta["cleared_blockers"]:
        if (
            identity
            or current["missing"]
            or (name == "max_shift_mm" and current["geometry"] is None)
        ):
            unresolved.append(name)
    delta["unassessed_blockers"] = unresolved
    delta["cleared_blockers"] = sorted(set(delta["cleared_blockers"]) - set(unresolved))
    return {
        "writable": False,
        "same_subject": not identity,
        "identity_changes": identity,
        "previous": previous,
        "current": current,
        "changes": changes,
        **delta,
    }
