"""Pairwise review has no write authority. The two candidates share an immutable source."""

from copy import deepcopy
from pathlib import Path

import pytest

from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.web.boardfit import PanelWorkspace


def prepared(path, *, zone=None, **settings):
    panel = PanelWorkspace(path)
    with format_edition(None):
        draft = panel.handle("open", {"mode": "reuse", "template": "single"})
        plan = panel.handle(
            "plan",
            {
                "draft": draft["id"],
                "text": "保留原壳，避开横梁，尽量少动器件和布线。",
                "zones": [zone or B_ZONE],
                **settings,
            },
        )
        run = panel.handle("confirm", {"id": plan["id"]})
    return panel, run


@pytest.fixture(scope="module")
def review(tmp_path_factory):
    return prepared(tmp_path_factory.mktemp("pair"))


def args(run, left="local", right="keep"):
    return {"id": run["id"], "generation": run["generation"], "left": left, "right": right}


def test_reversing_pair_preserves_every_project_and_negates_signed_metrics(review):
    panel, run = review
    old = panel.handle("resume", {"id": run["id"]})
    a = panel.handle("contrast", args(run))
    b = panel.handle("contrast", args(run, "keep", "local"))
    assert panel.handle("resume", {"id": run["id"]}) == old
    assert run["recommended"] == "local" and a["same_poses"] and not a["equivalent"]
    assert a["baseline_hash"] == b["baseline_hash"] == project_hash(run["baseline"]["project"])
    assert a["left"] == b["right"] and a["right"] == b["left"]
    assert set(a["left"]["moved"]) == set(a["right"]["moved"]) == {"C3"}
    assert a["left"]["moved"]["C3"]["dist_mm"] == pytest.approx(4.25)
    assert a["left"]["margins"]["C3"][0]["gap_mm"] == pytest.approx(0.1)
    assert a["left"]["margins"]["C3"][0]["kind"] == "xy"
    assert a["right"]["hash"] == project_hash(run["candidates"]["keep"]["project"])
    assert a["preserved_instead"] == b["newly_changed"] == ["RAMP"]
    assert b["preserved_instead"] == a["newly_changed"] == []
    assert a["delta"]["length_mm"] == pytest.approx(7.678858, abs=1e-6)
    assert a["delta"]["changed"] == -1 and a["delta"]["vias"] == 0
    assert b["delta"] == {k: -v for k, v in a["delta"].items()}
    assert set(a["diff"]["routing"]["changed_nets"]) == {"RAMP", "GND"}
    assert (
        a["diff"]["routing"]["changes"]["RAMP"]["added"]
        == b["diff"]["routing"]["changes"]["RAMP"]["removed"]
    )
    assert len(a["net_rows"]) == 14
    assert sum(r["length_mm"] for r in a["net_rows"]) == pytest.approx(
        a["delta"]["length_mm"], abs=1e-5
    )
    assert all(r["left"] != "other" and r["right"] != "other" for r in a["net_rows"])
    assert a["checks"]["locks"] == 8 and a["checks"]["pieces"] == 24
    assert a["checks"]["rechecked"] and a["checks"]["unrouted"] == 0
    assert not a["checks"]["native_verified"]
    assert a["before"]["copper"] != a["after"]["copper"]


def test_position_changes_and_indirect_networks_use_the_original_board_as_reference(review):
    panel, run = review
    result = panel.handle("contrast", args(run, "keep", "full"))
    assert not result["same_poses"] and result["delta"]["moved"] > 0
    assert result["delta"]["changed"] == len(result["newly_changed"]) == 13
    assert result["delta"]["length_mm"] < 0
    for row in result["net_rows"]:
        assert (row["right"] == "other") == (row["net"] in run["candidates"]["full"]["other_nets"])
    assert result["left"]["track_length_mm"] == run["candidates"]["keep"]["track_length_mm"]


@pytest.mark.parametrize(
    "extra",
    [
        {"left": "keep"},
        {"left": None},
        {"right": "outside"},
        {"id": ""},
        {"generation": True},
        {"generation": -1},
        {"approve_scope": True},
        {"project": "./other"},
        {"action": "accept"},
        {"preference": "shorter"},
        {"changed_nets": []},
    ],
)
def test_contrast_accepts_only_frozen_candidate_ids(review, extra):
    panel, run = review
    with pytest.raises(ValueError):
        panel.handle("contrast", args(run) | extra)
    assert panel.studio.store.get(run["id"])["status"] == "pending"


def test_changed_height_rules_and_an_explicit_preference_are_replayed(tmp_path):
    zone = deepcopy(B_ZONE)
    zone["bbox"]["min_y"] = 23
    panel, run = prepared(
        tmp_path, zone=zone, compare_routing=True, text="保留原壳，优先保留 RAMP。"
    )
    result = panel.handle("contrast", args(run))
    assert result["preferred"] == ["RAMP"] and not result["protected"]
    assert result["left"]["moved"]["C3"]["dist_mm"] == pytest.approx(3.25)
    assert result["delta"]["length_mm"] == pytest.approx(6.149569, abs=1e-6)
    assert run["recommended"] == "keep"
    picked = panel.handle(
        "review",
        {"id": run["id"], "choice": "keep", "generation": run["generation"], "action": "accept"},
    )
    assert picked["current_hash"] == result["right"]["hash"]
    with pytest.raises(StalePlan):
        panel.handle("contrast", args(run))
    active = panel.handle("contrast", args(picked))
    assert active["current"] == {"choice": "keep", "hash": picked["current_hash"], "verified": True}
    editable = panel.handle(
        "editable-copy", {"id": picked["id"], "generation": picked["generation"], "choice": "keep"}
    )
    assert project_hash(editable["project"]) == editable["hash"] == picked["current_hash"]
    previous = panel.handle(
        "review",
        {
            "id": picked["id"],
            "generation": picked["generation"],
            "action": "rollback",
            "choice": "keep",
        },
    )
    assert (
        previous["current_hash"]
        == project_hash(previous["current_project"])
        == active["baseline_hash"]
    )
    assert project_hash(editable["project"]) == picked["current_hash"]


def test_missing_third_evidence_cannot_hide_behind_a_previously_viewed_pair(tmp_path):
    panel, run = prepared(tmp_path)
    assert panel.handle("contrast", args(run))["checks"]["rechecked"]
    extra = Path(run["candidates"]["full"]["project"]).parent / "checks.json"
    extra.write_bytes(b"{}")
    with pytest.raises(StalePlan):
        panel.handle("contrast", args(run))
    with pytest.raises(StalePlan):
        panel.handle(
            "review",
            {
                "id": run["id"],
                "choice": "keep",
                "generation": run["generation"],
                "action": "accept",
            },
        )
    assert panel.studio.store.get(run["id"])["status"] == "pending"


def test_equivalent_layouts_are_decided_by_geometry_not_files_or_key_names(tmp_path):
    panel, run = prepared(tmp_path, text="保留原壳，只能重布 GND。")
    result = panel.handle("contrast", args(run, "local", "full"))
    assert result["same_poses"] and result["equivalent"]
    assert not any(result["delta"].values())
    assert not result["preserved_instead"] and not result["newly_changed"]
    assert result["protected"] and "RAMP" in result["protected"]
    assert not any(r["different"] for r in result["net_rows"])
    assert result["right"]["changed_nets"] == ["GND"]


def test_hard_locks_remain_enforced_before_comparison(tmp_path):
    with pytest.raises(ValueError, match="C3.*限高"):
        prepared(tmp_path, locked=["C3"])
    assert not list(tmp_path.rglob("*.eprj3"))
    assert not list(tmp_path.rglob("comparison.json"))


def test_single_feasible_route_stays_reviewable_without_a_fictitious_second_option(tmp_path):
    zone = {
        "name": "壳内横梁",
        "bbox": {"min_x": 10, "min_y": 5, "max_x": 60, "max_y": 38},
        "max_height_mm": 0.4,
    }
    panel, run = prepared(tmp_path, zone=zone)
    assert set(run["candidates"]) == {"full"}
    assert run["recommended"] == "full"
    assert "未布通" in run["failures"]["local"]
    assert run["candidates"]["full"]["checks"]["unrouted_pairs"] == 0
    with pytest.raises(ValueError, match="两个不同方案"):
        panel.handle("contrast", args(run, "local", "full"))
    assert (
        panel.handle("detail", {"id": run["id"], "choice": "full"})["review"]["status"] == "pending"
    )
    rejected = panel.handle(
        "review",
        {"id": run["id"], "generation": run["generation"], "choice": "full", "action": "reject"},
    )
    assert rejected["current_hash"] == run["baseline"]["hash"]
