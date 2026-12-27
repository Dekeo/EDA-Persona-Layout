"""Read a signed position on a fixed axis without changing the solution or a prior comparison."""

import json
from decimal import Decimal

import pytest
from typer.testing import CliRunner

from eda_persona_layout.boardfit.b5_intake import inspect_sheet, intro_sheet
from eda_persona_layout.cli import app
from eda_persona_layout.web.b5_workspace import B5Workspace


def encoded(sheet):
    return json.dumps(sheet, ensure_ascii=False, allow_nan=False).encode()


@pytest.mark.parametrize(
    "limit,position,expect,nearest",
    [
        (None, "-0.401", "geometry", "-0.4"),
        (None, "-.400", "boundary", "-0.4"),
        (None, "-.399", "inside", "-0.399"),
        ("0.32", "-.35", "limit", "-0.32"),
        (".32", "-.321", "limit", "-0.32"),
        (".32", "-.32000000000000006", "limit", "-0.32"),
        (".32", "-.32", "inside", "-.32"),
        (".32", "-.31", "inside", "-.31"),
        (".32", "-.301", "inside", "-.301"),
        (".32", "-.300", "boundary", "-.3"),
        (".32", "-.29999999999999993", "geometry", "-.3"),
        (".32", "-.299", "geometry", "-.3"),
        (".32", "+.321", "both", "-.3"),
        (".32", "-.401", "both", "-.32"),
        (".30", "-0.3", "boundary", "-.3"),
        (".299", "-0.299", "geometry", None),
        (".299", "-0.301", "limit", None),
        ("0", "-0", "geometry", None),
        ("0", "+.010", "both", None),
    ],
)
def test_signed_clearance_and_nearest_correction(limit, position, expect, nearest):
    raw = encoded(intro_sheet())
    actual = inspect_sheet(raw, max_shift_mm=limit, probe_mm=position)
    detail = actual["travel"].pop("probe")
    assert actual == inspect_sheet(raw, max_shift_mm=limit)
    assert actual["writable"] is detail["writable"] is False
    assert not detail.keys() & {"plan", "approval_digest", "review_digest", "session"}
    assert "CC2" not in json.dumps(detail)
    x = Decimal(position)
    margin = Decimal("0.05") - abs(x + Decimal(".35"))
    budget = None if limit is None else Decimal(limit) - abs(x)
    assert detail["shift_mm"] == float(x)
    assert detail["status"] == expect
    assert detail["feasible"] is (expect in {"inside", "boundary"})
    assert detail["clear"] is (margin >= 0)
    assert detail["within_limit"] is (budget is None or budget >= 0)
    assert detail["boundary"] is (margin == 0)
    assert detail["remaining_mm"] == float(margin)
    assert detail["residual_mm"] == float(x + Decimal(".35"))
    assert detail["geometry_gap_mm"] == float(max(0, -margin))
    assert detail["active"] and min(detail["clearance"].values()) == float(margin)
    assert detail["over_limit_mm"] == (None if budget is None else float(max(0, -budget)))
    assert detail["limit_remaining_mm"] == (None if budget is None else float(budget))
    assert detail["nearest_mm"] == (float(nearest) if nearest else None)
    assert detail["correction_mm"] == (float(Decimal(nearest) - x) if nearest else None)


@pytest.mark.parametrize(
    "edge,x,y,angle,axis,sign",
    [
        ("left", 3.4, 27, 0, "Y", -1),
        ("right", 66.6, 27, 180, "Y", 1),
        ("top", 27, 44.6, 270, "X", -1),
        ("bottom", 27, 3.4, 90, "X", 1),
    ],
)
def test_probe_uses_board_axis_and_does_not_change_the_comparison(edge, x, y, angle, axis, sign):
    sheet = intro_sheet()
    sheet["board"].update(x_mm=x, y_mm=y, angle_deg=angle)
    sheet["opening"]["edge"] = edge
    sheet["candidate"].update(model="ANOTHER", drawing_model="ANOTHER")
    raw = encoded(sheet)
    opts = {"max_shift_mm": ".32", "before_raw": raw, "before_max_shift_mm": ".299"}
    report = inspect_sheet(raw, probe_mm=sign * 0.299, **opts)
    p = report["travel"]["probe"]
    assert report["travel"]["axis"] == axis
    assert p["status"] == "geometry" and p["correction_mm"] == sign * 0.001
    assert p["nearest_mm"] == sign * 0.300 and p["residual_mm"] == -sign * 0.051
    assert report["comparison"] == inspect_sheet(raw, **opts)["comparison"]


@pytest.mark.parametrize("blocked", [False, True])
def test_probe_cannot_fill_missing_evidence_or_erase_a_conflict(blocked):
    sheet = intro_sheet()
    sheet["candidate"]["pattern"]["insertion_mm"] = None
    if blocked:
        sheet["candidate"]["fields"]["body_z"]["raw"] = "6.1"
    t = inspect_sheet(encoded(sheet), max_shift_mm=".32", probe_mm="-.35")["travel"]
    p = t["probe"]
    assert p["status"] == t["status"] == ("blocked" if blocked else "missing")
    assert p["shift_mm"] == -0.35 and p["over_limit_mm"] == 0.03
    assert not p["within_limit"] and not p["writable"] and p["feasible"] is False
    for key in (
        "clear",
        "nearest_mm",
        "correction_mm",
        "remaining_mm",
        "geometry_gap_mm",
        "residual_mm",
    ):
        assert p[key] is None
    assert not p["active"] and not p["clearance"] and t["best"] is None


@pytest.mark.parametrize(
    "bad",
    [
        True,
        {},
        [],
        "1e-3",
        "0mm",
        "1.",
        " 0",
        "",
        "−0.32",
        "++4",
        "+-0",
        "-0.3200000000000000001",
        float("nan"),
        float("inf"),
        -float("inf"),
        10**400,
        "0" * 65,
    ],
)
def test_reject_ambiguous_or_unrepresentable_positions(bad):
    with pytest.raises(ValueError, match="选点"):
        inspect_sheet(encoded(intro_sheet()), probe_mm=bad)


def test_cli_and_workspace_isolate_a_probe_from_plan_generation(tmp_path):
    raw = encoded(intro_sheet())
    path = tmp_path / "measurement.json"
    path.write_bytes(raw)
    cmd = ["boardfit-inspect", "--file", str(path), "--max-shift-mm", ".32", "--probe-mm", "-.31"]
    reply = CliRunner().invoke(app, cmd)
    assert reply.exit_code == 0, reply.output
    desk = B5Workspace(tmp_path / "never-created")
    body = {"raw": raw.decode(), "max_shift_mm": ".32", "probe_mm": "-.31"}
    result = desk.handle("b5-inspect", body)
    assert result.pop("sheet") == intro_sheet()
    assert json.loads(reply.stdout) == result
    assert result["travel"]["probe"]["status"] == "inside"
    assert result["travel"]["probe"]["remaining_mm"] == 0.01
    assert result["travel"]["best"]["shift_mm"] == -0.32
    with pytest.raises(ValueError):
        desk.handle("b5-inspect", {**body, "confirm": True})
    assert not desk.sessions and not desk.studio._plans and not desk.studio.root.exists()
    assert path.read_bytes() == raw
    assert CliRunner().invoke(app, ["boardfit-inspect", "--template", "--probe-mm", "0"]).exit_code
