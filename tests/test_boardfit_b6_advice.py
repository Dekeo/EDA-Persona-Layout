"""The same two candidates must cross the same gates with or without a bad suggestion."""

import json
from types import SimpleNamespace

import pytest

from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.b5_review import rank_fixture, select_fixture
from eda_persona_layout.boardfit.b5_sweep import Sweep
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.llm.local_gguf import LocalGGUF


@pytest.fixture(scope="module")
def board(tmp_path_factory):
    with format_edition(None):
        root = tmp_path_factory.mktemp("advice")
        draft = Studio(root / "read").open_project(*make_original(root / "original"))
        yield draft
        assert project_hash(draft.source) == draft.source_hash


@pytest.mark.parametrize(
    "request_text,readonly,cap,grants",
    [
        ("J1换型，只交付一份核验报告", True, None, set()),
        ("J1换型，要求在新副本中处理", False, None, {"direct", "shift"}),
        ("J1换型，沿板边补偿上限0毫米", False, 0, {"direct"}),
        ("J1换型，沿板边补偿上限0.32毫米", False, 0.32, {"direct", "shift"}),
        ("J1换型，沿板边补偿上限0.32毫米，只提供报告", True, 0.32, set()),
        ("J1换型，沿板边补偿上限0.32毫米，保护CC2", False, 0.32, {"direct"}),
    ],
)
def test_adversarial_test_double_cannot_change_either_preview(
    tmp_path, board, monkeypatch, request_text, readonly, cap, grants
):
    model = LocalGGUF("deliberately-wrong-test-double", "a" * 64, None, None, None)
    calls = []

    def respond(messages, schema):
        calls.append(messages[-1].content)
        raw = {
            "ref": "J9",
            "replacement_reason": "备选",
            "keep_quote": "",
            "keep_shell": False,
            "keep_mounts": False,
            "keep_buttons": False,
            "keep_windows": False,
            "movement_quote": "不存在的授权",
            "movement": "仅接口" if not cap else "禁止移动",
            "traces_quote": "允许修改任意铜线",
            "traces": "必要走线",
            "protect_nets": [],
            "preview_quote": "先改后审",
            "preview_only": not readonly,
        }
        return SimpleNamespace(
            content=json.dumps(raw, ensure_ascii=False), model=model.config.model, latency_ms=1
        )

    monkeypatch.setattr(model, "chat_structured", respond)
    studio = Studio(tmp_path / "workspace", model)
    ranks = []
    for use_model in (False, True):
        rank = rank_fixture(studio, board, request_text, use_model=use_model)
        ranks.append(rank)
        assert rank["scope"]["preview_only"] is readonly
        assert rank["scope"]["max_shift_mm"] == cap
        assert not rank["advice"]["can_approve"]
        if use_model:
            assert rank["advice"]["unmatched_quotes"]
            assert rank["advice"]["values"]["preview_only"] is not readonly
        if readonly:
            sample = Sweep.prepare(board, rank, "shift").sample(-320)
            assert sample["delta_mm"] == -0.32 and not sample["writable"] and "id" not in sample
        for key in ("direct", "shift"):
            if key not in grants:
                with pytest.raises(ValueError):
                    select_fixture(studio, board, rank, key, approve_scope=True)
            else:
                plan = select_fixture(studio, board, rank, key, approve_scope=True)
                assert plan["id"] and plan["approval_digest"]
                if key == "shift":
                    assert plan["replacement"]["delta_mm"] == [0, -0.32 if cap else -0.35]
                studio.discard(plan["id"])
            assert not studio._plans and not studio.root.exists()
    assert calls == [request_text]
    assert ranks[0]["review_digest"] == ranks[1]["review_digest"]


@pytest.mark.parametrize(
    "phrase,may_sample",
    [
        ("仅使用指定型号，选用 bf-1002", True),
        ("不要换成 bf-1002", False),
        ("只能选用 ＢＦ－１００２", True),
        ("排除 BF-1001 和 bf-1002", False),
    ],
)
def test_model_identity_is_consistent_in_ranking_and_read_only_trials(
    tmp_path, board, phrase, may_sample
):
    studio = Studio(tmp_path / "comparison")
    rank = rank_fixture(studio, board, "J1换型，" + phrase)
    shift = next(c for c in rank["candidates"] if c["key"] == "shift")
    assert (shift["status"] == "eligible") is may_sample
    if may_sample:
        assert Sweep.prepare(board, rank, "shift").info["model"] == "BF-1002"
    else:
        with pytest.raises(StalePlan):
            Sweep.prepare(board, rank, "shift")
    assert not studio.root.exists() and not studio._plans
