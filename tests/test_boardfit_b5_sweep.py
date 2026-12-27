"""Aperture interval, single-trial evidence and why a boundary is not an approval."""

import csv
import io
import runpy
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.b5_impact import _inset, trace_contacts
from eda_persona_layout.boardfit.b5_review import rank_fixture, select_fixture
from eda_persona_layout.boardfit.b5_sweep import Sweep, lateral_window, summarize, verify_position
from eda_persona_layout.boardfit.port_audit import audit_replacement
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio

SCRIPT = Path(__file__).parents[1] / "scripts" / "boardfit_b5_report.py"
scan_csv = runpy.run_path(str(SCRIPT))["scan_csv"]


@pytest.fixture(scope="module")
def trial(tmp_path_factory):
    root = tmp_path_factory.mktemp("trial")
    source, shell = make_original(root / "source")
    studio = Studio(root / "never-write")
    draft = studio.open_project(source, shell)
    ranking = rank_fixture(studio, draft)
    yield studio, draft, ranking
    assert not studio.root.exists()
    assert not studio._plans and project_hash(source) == draft.source_hash
    studio._guard(draft)


@pytest.mark.parametrize(
    "key,expected",
    [
        ("direct", (-51, 0, 51)),
        ("negative", (199, 250, 301)),
        ("shift", (-401, -350, -299)),
    ],
)
def test_limits_from_margins_not_from_approved_displacement(trial, key, expected):
    _, draft, ranking = trial
    run = Sweep.prepare(draft, ranking, key)
    start, center, stop = expected
    assert [run.info[k] for k in ("from_um", "center_um", "to_um")] == [start, center, stop]
    assert run.info["axis"] == "Y" and run.info["fixed_components"] == 23
    for um in (start, stop):
        p = run.sample(um)
        assert p["status"] == "blocked" and p["remaining_mm"] == -0.001
        assert p["reasons"] and "changed_nets" not in p and not p["writable"]
    for um, remaining in [
        (start + 1, 0),
        (start + 2, 0.001),
        (center, 0.05),
        (stop - 2, 0.001),
        (stop - 1, 0),
    ]:
        p = run.sample(um)
        assert p["routed"] and not p["writable"]
        assert p["remaining_mm"] == remaining and not p["unrouted_pairs"]
        assert p["required_nets"] == p["changed_nets"] and not p["other_nets"]
        assert len(p["contacts"]) == 10 and len(p["preserved_nets"]) + len(p["changed_nets"]) == 15
        assert p["along_error_mm"] == pytest.approx((um - center) / 1000)
    assert run.sample(center) == Sweep.prepare(draft, ranking, key).sample(center)


def test_aperture_intersection_preserves_asymmetric_and_fixed_conflicts():
    m = {
        "center": {"uncertainty_mm": 0.05},
        "left": {"remaining_mm": 0.01},
        "right": {"remaining_mm": 1},
        "plug_left": {"remaining_mm": 1},
        "plug_right": {"remaining_mm": 0.017},
        "plug_shoulder": {"remaining_mm": 0},
    }
    data = {"margins": m, "center_limit_mm": 0.10, "along_error_mm": 0, "edge": "bottom"}
    interval = lateral_window(data)
    assert interval["axis"] == "X" and (interval["low_mm"], interval["high_mm"]) == (-0.01, 0.017)
    assert interval["possible"]
    m["plug_shoulder"]["remaining_mm"] = -0.001
    assert lateral_window(data)["independent_conflicts"] == ["plug_shoulder"]
    assert not lateral_window(data)["possible"]
    m["plug_shoulder"]["remaining_mm"] = 0.1
    m["center"]["uncertainty_mm"] = 0.101
    assert not lateral_window(data)["possible"]


@pytest.mark.parametrize(
    "key,names", [("direct", []), ("negative", ["VBUS"]), ("shift", ["CC1", "CC2", "VBUS"])]
)
def test_unavoidable_across_the_whole_lateral_interval(trial, key, names):
    _, draft, ranking = trial
    run = Sweep.prepare(draft, ranking, key)
    bound = run.info["axis_bound"]
    assert bound["required_nets"] == names
    assert bound["lower_bound"] == len(names)
    assert not bound["protected_conflicts"] and not bound["writable"]
    assert run.sample(run.info["center_um"])["changed_nets"] == names
    for entry in bound["witnesses"]:
        if entry["reason"] == "contact":
            assert entry["max_swept_inset_mm"] <= 0
        else:
            assert max(entry["gaps_mm"]) < bound["spacing_mm"]
    if key == "shift":
        edge = run.sample(-300)
        assert edge["status"] == "review"
        assert set(names) - set(edge["changed_nets"]) == {"CC2"}
        assert any(
            w["pad"] == "J1.B5" and w.get("max_swept_inset_mm") == 0 for w in bound["witnesses"]
        )
    if key == "negative":
        assert any(
            w.get("gaps_mm") == [0.25, 0.15] and w["pad"] == "J1.A5" for w in bound["witnesses"]
        )


@pytest.mark.parametrize("value", [True, False, None, -402, -298, -350.0, "-300", [], {}, 10**50])
def test_trial_step_is_a_bounded_integer(trial, value):
    _, draft, ranking = trial
    with pytest.raises(ValueError, match="步长"):
        Sweep.prepare(draft, ranking, "shift").sample(value)


def test_endpoint_touch_and_two_distinct_net_transitions(trial):
    _, draft, ranking = trial
    s = Sweep.prepare(draft, ranking, "shift")
    less, exact, beyond = (s.sample(i) for i in (-301, -300, -299))
    assert less["status"] == "checked" and less["changed_nets"] == ["CC1", "CC2", "VBUS"]
    assert exact["status"] == "review" and "J1.B5" in exact["reasons"][0]
    assert exact["changed_nets"] == ["CC1", "VBUS"]
    pad = next(r for r in exact["contacts"] if r["net"] == "CC2")
    assert pad["prior"] == pad["current"] and pad["current"]["inset_mm"] == 0
    assert pad["center_mm"][1] + pad["size_mm"][1] / 2 == pad["current"]["point_mm"][1] == 26.5
    assert not beyond["routed"]
    assert s.sample(-391)["changed_nets"] == ["CC1", "CC2", "GND", "VBUS"]
    assert s.sample(-390)["changed_nets"] == less["changed_nets"]
    n = Sweep.prepare(draft, ranking, "negative")
    assert n.sample(265)["changed_nets"] == ["VBUS"]
    assert n.sample(266)["changed_nets"] == ["CC2", "VBUS"]
    assert "J1.A5" in n.sample(300)["reasons"][0]
    block = [less, exact, beyond]
    summary = summarize(block)
    assert summary["routed"] == summary["lower_bound_equal"] == 2
    assert summary["fewest_changes_um"] == summary["closest_checked_um"] == -301
    csv_bytes = scan_csv({"shift": {"info": s.info, "samples": block}})
    rows = list(csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
    assert [r[4] for r in rows[1:]] == ["checked", "review", "blocked"]
    assert all(len(r) == len(rows[0]) for r in rows)
    assert rows[-1][8:-1] == [""] * 10 and rows[-1][-1]


@pytest.mark.parametrize("cap,status", [(0.299, "blocked"), (0.3, "review"), (0.301, "eligible")])
def test_better_retention_on_the_edge_cannot_issue_a_plan(trial, tmp_path, cap, status):
    _, draft, _ = trial
    studio = Studio(tmp_path / "absent")
    rank = rank_fixture(studio, draft, f"J1 停产，位移最多 {cap} mm。")
    card = next(v for v in rank["candidates"] if v["key"] == "shift")
    assert card["status"] == status
    scope = Sweep.prepare(draft, rank, "shift")
    assert any("上限" in r for r in scope.sample(-350)["reasons"])
    if status == "eligible":
        plan = select_fixture(studio, draft, rank, "shift", approve_scope=True)
        assert plan["id"] and plan["replacement"]["delta_mm"] == [0, -0.301]
        studio.discard(plan["id"])
    else:
        with pytest.raises(ValueError):
            select_fixture(studio, draft, rank, "shift", approve_scope=True)
    assert not studio._plans and not studio.root.exists()


def test_scope_and_independent_disk_readback(trial, tmp_path):
    _, draft, ranking = trial
    changed = deepcopy(ranking)
    changed["scope"]["protected_nets"] = []
    with pytest.raises(StalePlan):
        Sweep.prepare(draft, changed, "shift")
    studio = Studio(tmp_path / "copy")
    limited = rank_fixture(studio, draft, "J1 换型，保护 CC2")
    sweep = Sweep.prepare(draft, limited, "shift")
    assert sweep.info["axis_bound"]["protected_conflicts"] == ["CC2"]
    point = sweep.sample(-350)
    assert point["status"] == "blocked" and "CC2" in point["reasons"][0]
    used = rank_fixture(studio, draft, "J1 换型，选 BF-1001")
    with pytest.raises(StalePlan):
        Sweep.prepare(draft, used, "shift")
    s = Sweep.prepare(draft, ranking, "shift")
    data = {"info": s.info, "samples": [s.sample(-350)]}
    plan = select_fixture(studio, draft, ranking, "shift", approve_scope=True)
    with format_edition(None):
        run = studio.confirm(plan["id"], approval_digest=plan["approval_digest"])
    disk = audit_replacement(studio.root / run["id"])
    assert verify_position(data, disk) == disk["observed_hash"]
    contradicted = deepcopy(data)
    contradicted["info"]["axis_bound"]["required_nets"].append("SHIELD")
    with pytest.raises(ValueError, match="下界"):
        verify_position(contradicted, disk)
    disk["necessary_changes"]["contacts"][0]["current"]["inset_mm"] += 0.001
    with pytest.raises(ValueError, match="焊盘"):
        verify_position(data, disk)


@pytest.mark.parametrize(
    "a,b,depth",
    [
        ((-3, 0), (3, 0), 1),
        ((-3, 1), (3, 1), 0),
        ((0, 1.001), (0, 4), -0.001),
        ((0.25, 0.25), (0.25, 0.25), 0.75),
        ((-3, -3), (2, 2), 1),
        ((-2, 0), (0, 2), 0),
        ((-2, -0.5), (0, 1.5), 0.25),
    ],
)
def test_signed_maximum_inset_is_direction_and_translation_invariant(a, b, depth):
    for shift in (0, 91.125, -137):
        pad = NS(center=(shift, -shift), width=2, height=2)

        def pos(p, shift=shift):
            return p[0] + shift, p[1] - shift

        one = _inset(pad, {"start": pos(a), "end": pos(b)})
        assert one == _inset(pad, {"start": pos(b), "end": pos(a)})
        assert one[0] == pytest.approx(depth)
        x, y = one[1]
        assert min(1 - abs(x - shift), 1 - abs(y + shift)) == pytest.approx(depth)


def test_wrong_net_or_layer_cannot_be_used_as_contact():
    pcb = NS(board=NS(origin=NS(x=10, y=21)))
    pad = NS(
        shape="RECT",
        ref="J1",
        net="CC1",
        number="A5",
        layers={1},
        center=(11, 23),
        width=2,
        height=2,
        local_size=None,
    )
    track = {"start": (10, 23), "end": (12, 23), "net": "CC1", "layer": 1, "width": 0.25}
    old = {"tracks": [dict(track, net="VBUS"), dict(track, layer=2)]}
    new = {"tracks": [track]}
    row = trace_contacts(pcb, [pad], old, new, "J1", ["CC1"])[0]
    assert row["prior"]["inset_mm"] is None and row["prior"]["review"]
    assert row["current"]["point_mm"] == row["center_mm"] == [1, 2]
    pad.shape = "ELLIPSE"
    with pytest.raises(ValueError, match="正交矩形"):
        trace_contacts(pcb, [pad], old, new, "J1", [])
