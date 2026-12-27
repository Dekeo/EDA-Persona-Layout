"""Common vertical datum for two drawings in the same unopened enclosure.

The standoff and the PCB cannot be adjusted independently for the two parts.
Eliminate their common stack from the four disclosed upper and lower edges of
each connector. The independent B5 rows still explain each individual loss.
"""

from decimal import Decimal

_DATUM_TERMS = {"底壁厚", "支柱高", "板厚", "孔下沿"}
_ZERO = Decimal(0)
_EDGES = ("bottom", "top", "plug_bottom", "plug_top")


def _d(value):
    return Decimal(str(value))


def _number(value):
    return None if value is None else float(value or 0)


def _bounds(part):
    """Eliminate Z = wall + post + board - aperture_bottom before rounding."""
    lows, highs = {}, {}
    complete = True
    for name in _EDGES:
        edge = part["checks"][name]
        terms = edge["terms"]
        if not _DATUM_TERMS.issubset(r["name"] for r in terms):
            raise ValueError("竖向余量未完整列出原壳与板厚基准")
        local = [r for r in terms if r["name"] not in _DATUM_TERMS]
        if any(r["mm"] is None for r in local):
            complete = False
            continue
        # All losses are non-negative. Subtracting only the known ones can
        # disprove an intersection, never certify it or supply a missing value.
        free = sum(_d(r["mm"]) * _d(r["coefficient"]) for r in local)
        for r in edge["deductions"]:
            if r["mm"] is None:
                complete = False
            else:
                free -= _d(r["mm"]) * _d(r["coefficient"])
        if name.endswith("bottom"):
            lows[name] = -free
        else:
            highs[name] = free
    return lows, highs, complete


def vertical_study(sheet, independent):
    """Called in the high precision decimal context of the lateral study."""
    wall = sheet.housing.wall_thickness_mm
    support = sheet.housing.standoff_height_mm
    board = sheet.board.board_thickness_mm
    bottom = sheet.opening.z_bottom_mm
    base = datum = None
    if None not in (wall, board, bottom):
        base = _d(wall) + _d(board) - _d(bottom)
        if support is not None:
            datum = base + _d(support)

    lows, highs, sides = {}, {}, {}
    complete = True
    for side in ("original", "candidate"):
        lower, upper, known = _bounds(independent[side])
        complete &= known
        sides[side] = {
            "low_mm": _number(max(lower.values())) if known else None,
            "high_mm": _number(min(upper.values())) if known else None,
        }
        lows.update({side + "." + k: v for k, v in lower.items()})
        highs.update({side + "." + k: v for k, v in upper.items()})

    low = max(lows.values(), default=None)
    high = min(highs.values(), default=None)
    post_low = post_high = margin = gap = None
    if base is not None:
        post_low = max(_ZERO, low - base) if low is not None else _ZERO
        if high is not None:
            post_high = high - base
            gap = max(_ZERO, post_low - post_high)
    elif low is not None and high is not None:
        gap = max(_ZERO, low - high)

    # Missing dimensions can only leave an upper bound on available space.
    # Do not publish it as a range, even if the two known edges just touch.
    impossible = bool(gap)
    fixed_conflict = datum is not None and (
        (low is not None and datum < low) or (high is not None and datum > high)
    )
    if complete and not impossible and datum is not None:
        margin = min(_d(support) - post_low, post_high - _d(support))
    if impossible or fixed_conflict:
        status = "blocked"
    elif not complete or datum is None:
        status = "missing"
    else:
        status = "within"

    message = None
    if impossible:
        reason = (
            "支柱高度不能为负"
            if post_high is not None and post_high < 0
            else "原件和候选没有共同竖向区间"
        )
        message = f"{reason}，至少相差 {gap.normalize():f} mm。沿板边平移不能消除，请复核孔下沿、轴高和公差。"
    return {
        "axis": "Z",
        "unit": "mm",
        "writable": False,
        "complete": complete,
        "status": status,
        "reference": "板顶面相对开孔下沿的高度。只核插口与金属端的上下净距，支柱固定。",
        "datum_mm": _number(datum),
        "low_mm": _number(low) if complete else None,
        "high_mm": _number(high) if complete else None,
        "active_low": [k for k, v in lows.items() if v == low] if complete or impossible else [],
        "active_high": [k for k, v in highs.items() if v == high] if complete or impossible else [],
        "gap_mm": _number(gap) if complete or impossible else None,
        "conflict": message,
        "sides": sides,
        "standoff": {
            "current_mm": support,
            "low_mm": _number(post_low) if complete else None,
            "high_mm": _number(post_high) if complete else None,
            "remaining_mm": _number(margin),
        },
    }
