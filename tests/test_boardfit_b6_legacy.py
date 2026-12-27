"""The legacy six-pin copy step needs explicit approval, unlike an open-ended deferral."""

import pytest

from eda_persona_layout.boardfit import b3_examples, b5_examples
from eda_persona_layout.boardfit.b5_review import fixture_pair
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio

COPY_STEP = "仅更换 J1，确认后再生成副本"


@pytest.fixture(scope="module")
def examples(tmp_path_factory):
    root = tmp_path_factory.mktemp("legacy-copy")
    with format_edition(None):
        yield b3_examples.make_original(root / "b3"), b5_examples.make_original(root / "b5")


@pytest.mark.parametrize(
    "fixture,wording,approved,permitted",
    [
        ("b3", COPY_STEP, True, True),
        ("b3", "更换 J1。确认后再写入工程副本。", True, True),
        ("b3", COPY_STEP, False, False),
        ("b3", "J1 换型，等我确认后再生成副本", True, False),
        ("b3", "J1 换型，等用户确认后再动板子", True, False),
        ("b3", "J1 换型，确认后再改板", True, False),
        ("b3", "J1 换型，确认后才能生成副本", True, False),
        ("b3", COPY_STEP + "。仅供分析，只出中文报告", True, False),
        ("b3", "只出书面报告，" + COPY_STEP, True, False),
        ("b3", "更换 J1，确认后再生成副本，但暂时不要改工程", True, False),
        ("b5", COPY_STEP, True, False),
        ("b5", "更换 J1。确认后再写入工程副本。", True, False),
        ("b5", "仅更换 J1，请在新副本中完成", True, True),
    ],
)
def test_copy_step_never_cancels_a_separate_limit(
    examples, tmp_path, fixture, wording, approved, permitted
):
    legacy = fixture == "b3"
    studio = Studio(tmp_path / "review")
    source, shell = examples[0 if legacy else 1]
    before = project_hash(source)
    draft = studio.open_project(source, shell)
    pair = (
        {
            "old": b3_examples._confirmed_fixture("original"),
            "new": b3_examples._confirmed_fixture("direct"),
        }
        if legacy
        else fixture_pair("direct")
    )
    result = studio.plan_replacement(draft, wording, ref="J1", approve_scope=approved, **pair)
    assert bool(result["id"]) is permitted
    assert bool(result.get("approval_digest")) is permitted
    if permitted:
        studio.discard(result["id"])
    elif approved:
        assert result["replacement"]["scope"]["preview_only"]
        assert result["replacement"]["states"]
    assert not studio._plans
    assert not studio.root.exists()
    assert project_hash(source) == before
