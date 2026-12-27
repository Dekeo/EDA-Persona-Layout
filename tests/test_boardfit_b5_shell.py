"""Only the 6+4 fixture can write. All tests use a freshly made board and shell."""

import json
from copy import deepcopy

import pytest

from eda_persona_layout.boardfit.b5_examples import B5_TEXT, make_original
from eda_persona_layout.boardfit.b5_intake import example_sheet
from eda_persona_layout.boardfit.b5_review import fixture_pair, rank_fixture, select_fixture
from eda_persona_layout.boardfit.b5_sweep import Sweep
from eda_persona_layout.boardfit.port_audit import audit_replacement
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    base = tmp_path_factory.mktemp("base")
    pcb, shell = make_original(base / "source")
    initial = project_hash(pcb)
    raw = shell.read_bytes()
    yield pcb, shell, json.loads(raw)
    assert project_hash(pcb) == initial and shell.read_bytes() == raw


def transform(data, key, value):
    clone = deepcopy(data)
    current = clone
    *parents, last = key.split(".")
    for field in parents:
        current = current[int(field) if field.isdecimal() else field]
    current[last] = value
    return clone


def offer(studio, source, case):
    return studio.plan_replacement(
        studio.open_project(source, case),
        B5_TEXT,
        ref="J1",
        approve_scope=True,
        **fixture_pair("direct"),
    )


@pytest.mark.parametrize(
    "field,value,ref",
    [
        ("top_windows.0.width_mm", 99, "D1"),
        ("top_windows.1.height_mm", 11, "D2"),
        ("top_windows.2.width_mm", 21, "S1"),
        ("side_cutouts.0.width_mm", 43, "J1"),
        ("side_cutouts.0.width_mm", 42.342, "J1"),
        ("top_windows.2.height_mm", 6.402, "S1"),
        ("max_component_height_mm", 99, "净高"),
        ("max_bottom_height_mm", 5, "板底"),
    ],
)
def test_aperture_must_fit_inside_its_face_and_keep_windows_separate(
    original, tmp_path, field, value, ref
):
    source, _, data = original
    changed = transform(data, field, value)
    other = tmp_path / "other.json"
    other.write_text(json.dumps(changed), encoding="utf8")
    studio = Studio(tmp_path / "never")
    proposal = offer(studio, source, other)
    assert proposal["id"] is None
    assert proposal["replacement"]["outcome"] == "blocked"
    assert any(ref in r["message"] for r in proposal["replacement"]["issues"])
    assert not studio._plans and not studio.root.exists()


@pytest.mark.parametrize(
    "field,value",
    [
        ("side_cutouts.0.width_mm", 42.34),
        ("side_cutouts.0.width_mm", 42.338),
        ("top_windows.2.height_mm", 6.40),
        ("top_windows.2.height_mm", 6.398),
    ],
)
def test_nominal_boundary_and_micron_inside_do_not_loosen_other_checks(
    original, tmp_path, field, value
):
    source, _, data = original
    raw = json.dumps(transform(data, field, value)).encode()
    other = tmp_path / "other.json"
    other.write_bytes(raw)
    studio = Studio(tmp_path / "never")
    proposal = offer(studio, source, other)
    assert proposal["id"] and proposal["replacement"]["outcome"] == "direct"
    studio.discard(proposal["id"])
    assert not studio.root.exists()


def test_saved_locks_and_actual_mouth_are_measured_separately(original, tmp_path):
    source, shell, _ = original
    studio = Studio(tmp_path / "new")
    plan = studio.plan_replacement(
        studio.open_project(source, shell),
        B5_TEXT,
        ref="J1",
        approve_scope=True,
        **fixture_pair("shift"),
    )
    with format_edition(None):
        run = studio.confirm(plan["id"], approval_digest=plan["approval_digest"])
    report = audit_replacement(studio.root / run["id"])
    assert report["passed"]
    proof = report["installation"]
    a, b = proof["before"], proof["after"]
    assert not a["issues"] and not b["issues"]
    assert a["fixed"] == b["fixed"]
    assert sorted(a["fixed"]) == ["D1", "D2", "H1", "H2", "H3", "H4", "S1"]
    assert a["fixed"]["D2"]["center_mm"] == [18.5, 45]
    assert b["fixed"]["S1"]["window_mm"] == [5.4, 3.4]
    assert all(row["center_error_mm"] == 0 for row in a["fixed"].values())
    assert all(a["fixed"]["H" + str(i)]["drill_mm"] == 3.2 for i in range(1, 5))
    for row in (a, b):
        assert row["ports"]["J1"]["along_error_mm"] == 0
        assert row["ports"]["J1"]["mouth_mm"][:2] == [0, 27]
    assert a["ports"]["J1"]["origin_mm"] == [3.4, 27]
    assert b["ports"]["J1"]["origin_mm"] == [3.4, 26.65]
    assert b["ports"]["J1"]["mouth_mm"][2] == 7.25
    for row in (a, b):
        envelope = row["fixed_heights"]
        assert len(envelope) == 19 and "J1" not in envelope and "H1" not in envelope
        assert envelope["J2"]["height_mm"] == 6
        assert envelope["J2"]["to_inner_mm"] == 0.2
        assert envelope["J2"]["stack_loss_mm"] == 0.06
        assert envelope["J2"]["remaining_mm"] == 0.04
        assert envelope["C3"]["remaining_mm"] == 0.54
    assert a["fixed_heights"] == b["fixed_heights"]


def partial(data, kind):
    raw = deepcopy(data)
    if kind == "coordinate_system":
        del raw[kind]
    elif kind == "enclosure_name":
        raw[kind] = "  "
    else:
        slot = data["side_cutouts"][0]
        keep = [
            "wall_thickness_mm",
            "board_thickness_mm",
            "standoff_height_mm",
            "xy_fit_per_side_mm",
            "connector_checks",
        ]
        if kind == "sizes":
            keep.extend(["board_size_mm", "outer_size_mm", "inner_size_mm"])
        raw = {k: raw[k] for k in keep}
        raw["openings"] = [
            {
                "designator": "J1",
                "x_mm": 0,
                "y_mm": slot["center_along_edge_mm"],
                **{k: slot[k] for k in ("edge", "width_mm", "height_mm", "z_bottom_mm")},
            }
        ]
    return raw


@pytest.mark.parametrize(
    "kind,need",
    [
        ("openings", "D1"),
        ("sizes", "H4"),
        ("coordinate_system", "坐标"),
        ("enclosure_name", "名称"),
    ],
)
def test_inferred_openings_and_implicit_datum_cannot_authorize_a_fixture(
    original, tmp_path, kind, need
):
    source, _, data = original
    shell = tmp_path / "partial.json"
    raw = json.dumps(partial(data, kind)).encode()
    shell.write_bytes(raw)
    studio = Studio(tmp_path / "never")
    result = offer(studio, source, shell)
    assert result["id"] is None
    info = result["replacement"]
    assert info["outcome"] == "review"
    assert any(
        problem["field"] == "shell" and need in problem["message"] for problem in info["issues"]
    )
    assert not info.get("routing_preview")
    assert not studio._plans and not studio.root.exists() and shell.read_bytes() == raw


def test_partial_shell_never_reaches_selection_or_sweep(original, tmp_path):
    source, _, data = original
    shell = tmp_path / "partial.json"
    shell.write_text(json.dumps(partial(data, "sizes")), encoding="utf8")
    studio = Studio(tmp_path / "never")
    draft = studio.open_project(source, shell)
    ranking = rank_fixture(studio, draft)
    assert not ranking["counts"]["eligible"] and not ranking["recommended"]
    sheet = example_sheet(draft)
    assert sheet["opening"]["tolerance_mm"] is None
    assert sheet["housing"]["max_component_height_mm"] is None
    with pytest.raises(ValueError, match="硬约束"):
        select_fixture(studio, draft, ranking, "direct", approve_scope=True)
    with pytest.raises(ValueError, match="原壳"):
        Sweep.prepare(draft, ranking, "shift")
    assert not studio._plans and not studio.root.exists()


@pytest.mark.parametrize("kind", ["missing", "unbound"])
def test_missing_frozen_conditions_present_as_incomplete(original, tmp_path, kind):
    source, _, data = original
    shell = tmp_path / "missing.json"
    shell.write_text(
        json.dumps({k: v for k, v in data.items() if k != "connector_checks"}), encoding="utf8"
    )
    studio = Studio(tmp_path / "never")
    draft = studio.open_project(source, shell if kind == "missing" else None)
    ranking = rank_fixture(studio, draft)
    assert not ranking["counts"]["eligible"] and not ranking["recommended"]
    sheet = example_sheet(draft)
    assert sheet["conditions"] is None
    if kind == "unbound":
        assert sheet["opening"]["width_mm"] is None
        assert sheet["board"]["board_thickness_mm"] is None
        assert sheet["housing"]["wall_thickness_mm"] is None
    assert not studio._plans and not studio.root.exists()


@pytest.mark.parametrize("mutation", ["spec", "fields", "both", "zone"])
def test_mutated_draft_cannot_disagree_with_original_shell(original, tmp_path, mutation):
    source, _, data = original
    shell = tmp_path / "zone.json"
    zone = {
        "name": "still here",
        "bbox": {"min_x": 5.0, "min_y": 5.0, "max_x": 6.0, "max_y": 6.0},
        "max_height_mm": 6.0,
    }
    raw = json.dumps({**data, "height_keepout_zones": [zone]}).encode()
    shell.write_bytes(raw)
    studio = Studio(tmp_path / "never")
    draft = studio.open_project(source, shell)
    if mutation in ("spec", "both"):
        draft.spec.side_cutouts[0].width_mm += 0.01
    if mutation in ("fields", "both"):
        draft.original_fields["side_cutouts"][0]["width_mm"] += 0.01
    if mutation == "zone":
        draft.zones.clear()
    with pytest.raises(ValueError, match="原壳"):
        studio.plan_replacement(
            draft, B5_TEXT, ref="J1", approve_scope=True, **fixture_pair("direct")
        )
    assert shell.read_bytes() == raw and not studio.root.exists() and not studio._plans


@pytest.mark.parametrize(
    "limit,total_loss,ok",
    [
        (3.33, 0.06, False),
        (5.999, 0.06, False),
        (6, 0.099, True),
        (6, 0.1, True),
        (6, 0.101, False),
    ],
)
def test_ceiling_of_tallest_unchanged_component_includes_the_given_stack(
    original, tmp_path, limit, total_loss, ok
):
    source, _, data = original
    raw = {**deepcopy(data), "max_component_height_mm": limit}
    raw["connector_checks"]["J1"]["tolerances_mm"]["board"] = round(total_loss - 0.04, 8)
    shell = tmp_path / "max.json"
    shell.write_text(json.dumps(raw), encoding="utf8")
    studio = Studio(tmp_path / "never")
    plan = offer(studio, source, shell)
    assert bool(plan["id"]) == ok
    if ok:
        studio.discard(plan["id"])
    else:
        assert any(
            "J2" in v["message"] and "高度" in v["message"] for v in plan["replacement"]["issues"]
        )
    assert not studio._plans and not studio.root.exists()
