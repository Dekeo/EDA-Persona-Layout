"""A same-land USB connector must also honor the displacement agreed in the brief."""

from fractions import Fraction

import pytest

from eda_persona_layout.boardfit.b3_examples import _confirmed_fixture, make_original
from eda_persona_layout.boardfit.pcb_travel import disk_displacement
from eda_persona_layout.boardfit.port_audit import recheck
from eda_persona_layout.boardfit.replacement import exchange_for
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.eda.eprj3 import Eprj3IO


@pytest.fixture(scope="module")
def reference(tmp_path_factory):
    return make_original(tmp_path_factory.mktemp("same-land"))


@pytest.fixture
def prepare(reference, tmp_path):
    with format_edition(None):
        studio = Studio(tmp_path / "reviews")
        draft = studio.open_project(*reference)
        before = project_hash(draft.base)

        def plan(text, key="shift"):
            return studio.plan_replacement(
                draft,
                text + "请在新副本里更换。",
                ref="J1",
                approve_scope=True,
                old=_confirmed_fixture("original"),
                new=_confirmed_fixture(key),
            )

        yield studio, draft, plan
        assert project_hash(draft.base) == before


@pytest.mark.parametrize(
    "text",
    [
        "J1 沿板边最多可挪 0.030 mm。",
        "J1 沿板边位移上限 0.249 mm。",
        "J1 沿板边位移上限 0.250 mm。",
        "J1 沿板边位移上限 0.279 mm。",
        "J1 仅限原位换型。",
        "J1 原位换型，沿板边最多可挪 ０．３２０ ㎜。",
        "J1 位移上限待定。",
    ],
)
def test_scope_confirmation_cannot_waive_a_too_small_or_unresolved_budget(prepare, text):
    studio, _, preview = prepare
    plan = preview(text)
    assert not plan["id"] and "approval_digest" not in plan
    issues = plan["replacement"]["issues"]
    assert any("位移" in entry["message"] for entry in issues), issues
    assert not studio.root.exists()


@pytest.mark.parametrize(
    "text,key,limit,dy",
    [
        ("J1 原位换型。", "direct", 0, 0),
        ("J1 沿板边位移上限 0.280 mm。", "shift", 0.28, -0.28),
        ("J1 沿板边最多可挪 ０．３２０ ㎜。", "shift", 0.32, -0.32),
        ("J1 最多移动0.200毫米。", "negative", 0.2, 0.2),
        ("J1 沿板边最多可挪0.5 mm。", "shift", 0.5, -0.35),
    ],
)
def test_same_land_consent_survives_roundtrip_and_exact_pcb_measurement(
    prepare, text, key, limit, dy
):
    studio, draft, preview = prepare
    plan = preview(text, key)
    info = plan["replacement"]
    assert plan["id"], info["issues"]
    assert info["scope"]["max_shift_mm"] == limit
    assert info["delta_mm"] == [0, dy]
    run = studio.confirm(plan["id"], approval_digest=plan["approval_digest"])
    folder = studio.root / run["id"]
    result = recheck(folder, strict=True)
    assert result["passed"], result["issues"]
    assert result["max_shift_mm"] == limit
    measured = disk_displacement(
        Eprj3IO.read(draft.base), Eprj3IO.read(run["candidates"]["local"]["project"]), "J1"
    )
    assert result["pcb_displacement"] == measured
    assert measured["unchanged_other_components"] == 23
    assert Fraction(measured["dx_mm"]) == 0
    assert Fraction(measured["squared_mm2"]) <= Fraction(str(limit)) ** 2
    assert float(measured["dy_mm"]) == pytest.approx(dy, abs=1e-12)


def test_a_preview_alone_does_not_authorize_the_same_land_writer(prepare):
    _, draft, preview = prepare
    plan = preview("J1 可换型。", "direct")
    with pytest.raises(ValueError, match="本次确认"):
        exchange_for(plan["replacement"]).check_write(draft.design, draft.design)


def test_worst_case_center_not_just_nominal_determines_the_limit(prepare):
    _, _, preview = prepare
    result = preview("J1 沿板边位移上限 0.250 mm。")["replacement"]
    state = result["states"]["direct"]
    assert state["along_error_mm"] == 0.35
    assert state["center_limit_mm"] == 0.10
    assert state["margins"]["center"]["uncertainty_mm"] == 0.03
    assert result["states"]["compensated"]["margins"]["center"]["remaining_mm"] == -0.03
    issue = next(i for i in result["issues"] if "minimum_shift_mm" in i)
    assert issue["shortfall_mm"] == 0.03 and issue["minimum_shift_mm"] == 0.28
