"""The secondary contact trial never moves a second part or changes any more copper."""

from copy import deepcopy
from math import hypot

import pytest
from test_boardfit_b7_comparison import args, prepared

from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import format_edition, read_verified
from eda_persona_layout.eda.board_copy import copper_records
from eda_persona_layout.placement.autorouter import Pad
from eda_persona_layout.placement.contact_balance import _options, _shifts, landing_measurements
from eda_persona_layout.placement.local_revision import moved_parts
from eda_persona_layout.web.boardfit import PanelWorkspace


@pytest.mark.parametrize("height", [22, 23])
def test_one_translation_balances_both_pads_on_the_same_saved_tracks(tmp_path, height):
    zone = deepcopy(B_ZONE)
    zone["bbox"]["min_y"] = height
    panel, run = prepared(tmp_path, zone=zone, balance_contacts=True)
    assert run["plan"]["balance_contacts"] is True
    assert run["recommended"] == "local"
    assert set(run["candidates"]) == {"local", "full", "keep", "balance"}
    a, b = (run["candidates"][name] for name in ("keep", "balance"))
    assert a["moved"] == b["moved"] == ["C3"]
    assert a["changed_nets"] == b["changed_nets"] == ["GND"]
    assert a["checks"]["contact_review"] and not b["checks"]["contact_review"]
    assert a["track_length_mm"] == b["track_length_mm"]
    assert a["via_count"] == b["via_count"]
    assert b["reference_kind"] == "keep"
    assert b["displacement_mm"] == pytest.approx(hypot(26.25 - height, 0.1875), abs=1e-6)
    old, _ = read_verified(a["project"])
    new, _ = read_verified(b["project"])
    assert moved_parts(old, new) == {"C3": pytest.approx(0.1875)}
    assert new.get_component("C3").pcb_pos.x == pytest.approx(42.1875)
    records = copper_records(old, new, {n.net_name for n in old.nets})
    assert len(records) == 14 and all(r["intact"] == r["before"] for r in records.values())
    assert b["landing"]["same_copper"] and b["landing"]["shift_mm"] == [0.1875, 0]
    assert not (b["checks"]["lock_drift"] or b["checks"]["unrouted_pairs"])
    direct = panel.handle("contrast", args(run, "keep", "balance"))
    reverse = panel.handle("contrast", args(run, "balance", "keep"))
    assert not direct["same_poses"] and not direct["equivalent"]
    assert direct["delta"]["length_mm"] == direct["delta"]["vias"] == 0
    assert not direct["diff"]["routing"]["changed_nets"]
    assert direct["left"] == reverse["right"] and direct["right"] == reverse["left"]
    assert len(direct["left"]["contacts"]) == len(direct["right"]["contacts"]) == 1
    assert direct["left"]["contacts"][0]["midpoint_inset_mm"] == 0.0075
    assert direct["right"]["contacts"][0]["midpoint_inset_mm"] == 0.195
    left = direct["left"]["landings"]["C3"]
    right = direct["right"]["landings"]["C3"]
    assert left["minimum_mm"] == pytest.approx(-0.1175)
    assert right["minimum_mm"] == pytest.approx(0.07)
    assert {v["net"]: v["reserve_mm"] for v in right["pads"]} == {"RAMP": 0.07, "GND": 0.07}
    assert b["landing"]["before"] == left and b["landing"]["after"] == right
    assert direct["left"]["hash"] != direct["right"]["hash"]
    third = panel.handle("contrast", args(run, "full", "balance"))
    assert third["right"] == direct["right"]
    chosen = panel.handle(
        "review",
        {"id": run["id"], "choice": "balance", "generation": run["generation"], "action": "accept"},
    )
    assert chosen["current_hash"] == b["hash"]
    copied = panel.handle(
        "editable-copy",
        {"id": run["id"], "choice": "balance", "generation": chosen["generation"]},
    )
    rolled = panel.handle(
        "review",
        {
            "id": run["id"],
            "choice": "balance",
            "generation": chosen["generation"],
            "action": "rollback",
        },
    )
    assert project_hash(copied["project"]) == b["hash"]
    assert project_hash(rolled["current_project"]) == run["baseline"]["hash"]


def test_no_request_does_not_add_candidates_and_still_explains_the_existing_contact(tmp_path):
    panel, run = prepared(tmp_path)
    assert "balance" not in run["candidates"]
    pair = panel.handle("contrast", args(run))
    assert pair["left"]["contacts"] == []
    assert pair["right"]["contacts"][0]["pad"] == "C3.1"
    assert pair["right"]["contacts"][0]["edge_review"] is True


def test_hard_protection_survives_the_independent_placement_trial(tmp_path):
    panel, run = prepared(tmp_path, balance_contacts=True, protected_nets=["RAMP"])
    ref = run["candidates"]["balance"]["reference_kind"]
    pair = panel.handle("contrast", args(run, ref, "balance"))
    assert pair["protected"] == ["RAMP"]
    assert pair["right"]["changed_nets"] == ["GND"]
    assert not pair["right"]["contacts"][0]["edge_review"]


@pytest.mark.parametrize("flag", ["false", None, 0, 1, [], {}])
def test_option_is_not_writable_text(tmp_path, flag):
    panel = PanelWorkspace(tmp_path)
    with format_edition(None):
        draft = panel.handle("open", {"mode": "reuse", "template": "single"})
        with pytest.raises(ValueError):
            panel.handle(
                "plan", {"draft": draft["id"], "text": "保留原壳。", "balance_contacts": flag}
            )
    assert not panel.studio._plans


def test_read_only_and_panel_new_cannot_create_contact_trials(tmp_path):
    panel = PanelWorkspace(tmp_path)
    with format_edition(None):
        draft = panel.handle("open", {"mode": "reuse", "template": "single"})
        body = {"draft": draft["id"], "text": "只分析，不要改板。", "balance_contacts": True}
        analysis = panel.handle("plan", body)
        assert analysis["preview_only"] and "id" not in analysis
        fresh = panel.handle("open", {"mode": "new", "template": "single"})
        with pytest.raises(ValueError, match="原壳"):
            panel.handle("plan", {**body, "draft": fresh["id"], "text": "设计新板。"})
    assert not panel.studio._plans


@pytest.mark.parametrize("axis,sign", [(0, 1), (1, 1), (0, -1), (1, -1)])
def test_finite_segments_in_both_directions_and_a_nonzero_origin(axis, sign):
    def xy(u, v):
        u, v = (u, v) if axis == 0 else (v, u)
        return (12 + sign * u, -20 + sign * v)

    pads = [
        Pad("Z2", "K", "load", xy(0, 0), 1, 1, (2,)),
        Pad("Z2", "A", "feed", xy(3, 0), 1, 1, (2,)),
    ]
    tracks = [
        {"net": "load", "layer": 2, "start": xy(0.46, -1), "end": xy(0.46, 1), "width": 0.2},
        {"net": "feed", "layer": 2, "start": xy(3, 0), "end": xy(1, 0), "width": 0.4},
    ]
    options = _options("Z2", pads, tracks)
    assert landing_measurements("Z2", pads, tracks)["minimum_mm"] == -0.06
    assert sign * 0.18 in _shifts(options, axis)
    assert not _shifts(options, 1 - axis)
    tracks[1]["end"] = xy(3, 0.6)
    tracks[1]["start"] = xy(3, 1)
    assert landing_measurements("Z2", pads, tracks) is None


@pytest.mark.parametrize(
    "change", ["via", "shape", "oblique", "layer", "diagonal", "extra", "unassigned"]
)
def test_no_guessing_from_missing_or_unsupported_contacts(change):
    from dataclasses import replace

    a = Pad("Z2", "1", "A", (1, 1), 1, 1, (1,))
    b = Pad("Z2", "2", "K", (5, 1), 1, 1, (1,))
    tracks = [
        {"net": "A", "layer": 1, "start": (1, 1), "end": (1, 3), "width": 0.2},
        {"net": "K", "layer": 1, "start": (5, 1), "end": (5, 4), "width": 0.2},
    ]
    options = {
        "via": {"layers": (1, 2)},
        "shape": {"shape": "OVAL"},
        "oblique": {"local_size": (1, 1)},
        "layer": {"layers": (2,)},
        "unassigned": {"net": None},
    }
    pads = [replace(a, **options.get(change, {})), b]
    if change == "diagonal":
        tracks[0]["end"] = (2, 3)
    if change == "extra":
        pads.append(replace(a, number="3"))
    assert landing_measurements("Z2", pads, tracks) is None
