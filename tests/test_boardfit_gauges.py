"""Hard dimensions may stay fixed while a net changes its path."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit.planner import extract
from eda_persona_layout.boardfit.verification import read_verified
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.placement.wire_sizes import WireSizes, gauge_locks, require_gauges

NETS = {"GND", "RAMP", "CC1"}


@pytest.mark.parametrize(
    "text", ["只准 C3 动", "只能让 C3 移动", "C3 以外不动", "只让 C3 位置变化"]
)
def test_size_does_not_implicitly_lock_every_branch_or_an_unrelated_part(text):
    phrase = text + "，严禁更换 CC1 的线宽。GND 线宽不能改。保持 RAMP 的过孔规格。"
    intent = extract(phrase, {"C3", "R3"}, nets=NETS)
    assert intent.only_move == ["C3"] and not intent.only_route
    assert intent.trace_locks == {
        "CC1": ["width_mm"],
        "GND": ["width_mm"],
        "RAMP": ["diameter_mm", "drill_mm"],
    }
    assert not intent.protected_nets and not intent.locks


def test_dimension_and_net_locks_coexist_with_incomplete_model_output():
    missing = SimpleNamespace(chat=lambda *a, **kw: SimpleNamespace(parsed_json={}))
    phrase = "保持 CC1 和 RAMP 的过孔孔径。RAMP 的过孔外径不能改，禁止重布 GND。"
    intent = extract(phrase, {"C3"}, missing, nets=NETS)
    assert intent.trace_locks == {"CC1": ["drill_mm"], "RAMP": ["diameter_mm", "drill_mm"]}
    assert intent.protected_nets == ["GND"]
    wrong = SimpleNamespace(
        chat=lambda *a, **kw: SimpleNamespace(parsed_json={"protected_nets": ["CC1"]})
    )
    with pytest.raises(ValueError, match="保留尺寸误设"):
        extract(phrase, {"C3"}, wrong, nets=NETS)
    with pytest.raises(ValueError, match="请逐项写明"):
        extract("将 GND 线宽改为 0.75 mm", set(), nets=NETS)
    with pytest.raises(ValueError, match="请逐项写明"):
        extract("尽量保留 RAMP 的过孔尺寸", set(), nets=NETS)


@pytest.fixture
def copper():
    return {
        "tracks": [
            {"net": "BUS", "layer": 1, "width": 0.5, "start": [0, 2], "end": [30, 2]},
            {"net": "BUS", "layer": 2, "width": 0.5, "start": [30, 2], "end": [31, 2]},
        ],
        "vias": [
            {"net": "BUS", "center": [x, 2], "drill": 0.32, "diameter": 0.68} for x in (30, 31)
        ],
    }


@pytest.mark.parametrize(
    "kind,field,value,match",
    [
        ("tracks", "width", 0.49, "线宽"),
        ("tracks", "width", 0.55, "线宽"),
        ("vias", "drill", 0.30, "过孔孔径"),
        ("vias", "diameter", 0.7, "过孔外径"),
    ],
)
def test_same_counts_and_main_width_never_substitute_for_all_primitives(
    copper, kind, field, value, match
):
    dims = {"BUS": ["width_mm", "drill_mm", "diameter_mm"]}
    original = gauge_locks(copper, dims)
    trial = deepcopy(copper)
    trial[kind][-1][field] += 0.000009
    require_gauges(trial, original)
    trial[kind][-1][field] = value
    assert WireSizes.read(trial).main_width("BUS") == 0.5
    with pytest.raises(ValueError, match=f"BUS {match}需保持"):
        require_gauges(trial, original)
    with pytest.raises(ValueError, match="多种规格"):
        gauge_locks(trial, dims)


def test_drill_rule_does_not_change_outer_diameter_or_require_redundant_vias(copper):
    locks = gauge_locks(copper, {"BUS": ["drill_mm"]})
    copper["vias"][0]["diameter"] += 0.05
    require_gauges(copper, locks)
    copper["vias"] = []
    require_gauges(copper, locks)
    with pytest.raises(ValueError, match="原板没有过孔"):
        gauge_locks(copper, locks)


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "eda_persona_layout.boardfit.verification.discover_lceda_executable", lambda: None
    )
    return Studio(tmp_path / "review")


def test_preview_freezes_sizes_in_memory_and_all_saved_options_match(studio):
    draft = studio.open_template("single", reuse=True)
    plan = studio.plan(
        draft, "只准 C3 动。GND 线宽不能改，保持 RAMP 的线宽和过孔尺寸。", zones=[B_ZONE]
    )
    assert not studio.root.exists()
    assert not draft.design.metadata.get("routing")
    assert not plan["protected_nets"]
    assert plan["gauge_locks"] == {
        "GND": {"width_mm": 0.5},
        "RAMP": {"width_mm": 0.25, "drill_mm": 0.32, "diameter_mm": 0.68},
    }
    run = studio.confirm(plan["id"])
    assert run["candidates"]["local"]["changed_nets"] == ["GND", "RAMP"]
    assert "full" in run["candidates"]
    for record in run["candidates"].values():
        assert record["checks"]["gauge_locks"] == plan["gauge_locks"]
        _, saved = read_verified(record["project"])
        require_gauges(saved, plan["gauge_locks"])


def test_missing_source_size_and_mixed_width_block_preview_without_files(
    studio, tmp_path, monkeypatch
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from boardfit_contact import prepare
    from boardfit_stress import fixture

    with pytest.raises(ValueError, match="没有原板铜线"):
        studio.plan(studio.open_template("single"), "GND 线宽不能改")
    project, spec = fixture(tmp_path / "fixture")
    with pytest.raises(ValueError, match="GND 原板没有过孔"):
        studio.plan(studio.open_project(project, spec), "保持 GND 的过孔孔径")
    mixed = prepare(tmp_path, project, (0, 0.75))
    with pytest.raises(ValueError, match=r"GND.*多种规格.*0\.5、0\.75"):
        studio.plan(studio.open_project(mixed, spec), "GND 线宽不变。")
    assert not studio.root.exists()


def test_failed_search_names_the_actual_conflict_without_suggesting_panel_unlock(studio):
    draft = studio.open_template("single", reuse=True)
    plan = studio.plan(draft, "禁止重布所有网络，只有 C3 允许移动", zones=[B_ZONE])
    with pytest.raises(ValueError) as failure:
        studio.confirm(plan["id"])
    reason = str(failure.value)
    assert reason.count("保护网络 GND") == 1 and "RAMP" in reason
    assert "C3.2 接 GND" in reason and "5.5 mm" in reason and "限高 2 mm" in reason
    assert "采样" in reason and "搜索范围" in reason
    assert "J1" not in reason and "Fixed cavity" not in reason
    assert not studio.store.history()
