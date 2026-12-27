"""The B5 reading display has no influence on permission or engineering evidence."""

import json
import runpy
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from eda_persona_layout.boardfit.b5_brief import decode_observation, read_advice
from eda_persona_layout.boardfit.b5_examples import B5_TEXT, make_original
from eda_persona_layout.boardfit.b5_reading import explain, verify_explanation
from eda_persona_layout.boardfit.b5_review import describe_scope, rank_fixture, select_fixture
from eda_persona_layout.boardfit.replacement import _scope
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.llm.local_gguf import LocalGGUF

LAB = runpy.run_path(str(Path(__file__).parents[1] / "scripts" / "boardfit_b5_briefs.py"))
RAW = {
    "ref": "J9",
    "replacement_reason": "停产",
    "keep_quote": "保留灯窗",
    "keep_shell": True,
    "keep_mounts": True,
    "keep_buttons": False,
    "keep_windows": True,
    "movement_quote": "只动 J9",
    "movement": "仅接口",
    "traces_quote": "保护 CC1",
    "traces": "必要走线",
    "protect_nets": [],
    "preview_quote": "",
    "preview_only": False,
}
TEXT = "🧭 Ｊ１换型，保留灯窗。只能原位更换，保护 CC1。暂　不　落盘。保留灯窗。"


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    return make_original(tmp_path_factory.mktemp("source"))


@pytest.fixture
def use_wrong_model(monkeypatch):
    model = LocalGGUF("qwen3-vl:4b", "a" * 64, None, None, None)

    def respond(_messages, _schema):
        return SimpleNamespace(
            content=json.dumps(RAW, ensure_ascii=False),
            parsed_json=RAW,
            latency_ms=125,
            model="qwen3-vl:4b",
        )

    monkeypatch.setattr(model, "chat_structured", respond)
    return model


def setup(original, tmp_path, text=TEXT):
    studio = Studio(tmp_path / "untouched")
    draft = studio.open_project(*original)
    scope = _scope(draft, "J1", text, (), (), anchored=True)
    return studio, draft, describe_scope(draft, scope, text, "J1")


def test_wrong_observations_are_visible_and_do_not_create_plans(
    original, tmp_path, use_wrong_model
):
    studio, draft, _ = setup(original, tmp_path)
    before = project_hash(draft.source)
    studio.model = use_wrong_model
    data = rank_fixture(studio, draft, TEXT, use_model=True)
    advice = verify_explanation(data["scope"], data["advice"])
    fields = {r["key"]: r for r in advice["fields"]}
    assert len(fields) == 7 and not any(r["same"] for r in fields.values())
    assert fields["keep"]["quote"]["count"] == 2
    assert fields["movement"]["quote"]["start"] is None
    assert fields["movement"]["rule"] == "禁止移动"
    assert fields["preview_only"]["literals"][0]["text"] == "暂　不　落盘"
    assert fields["ref"]["literals"] == [{"text": "Ｊ１", "start": 2, "end": 4}]
    assert fields["protect_nets"]["rule"] == ["CC1"]
    assert "移动范围" in advice["differences"][0]
    assert not data["recommended"] and data["scope"]["preview_only"]
    assert "CC1" not in data["scope"]["allowed_nets"]
    assert not studio._plans and not studio.root.exists()
    assert project_hash(draft.source) == before
    baseline = rank_fixture(studio, draft, TEXT)
    assert baseline["review_digest"] == data["review_digest"]
    baseline["advice"] = {"can_approve": True, "fields": []}
    with pytest.raises(ValueError, match="硬约束"):
        select_fixture(studio, draft, baseline, "direct", approve_scope=True)
    assert not studio._plans and not studio.root.exists()


@pytest.mark.parametrize(
    "field",
    [
        "positions",
        "values",
        "raw",
        "input_sha256",
        "prompt_sha256",
        "can_approve",
        "human_corrections",
        "differences",
        "unmatched_quotes",
        "model",
    ],
)
def test_tampering_with_observation_or_projection_fails_closed(
    field, original, tmp_path, use_wrong_model
):
    _, _, scope = setup(original, tmp_path)
    a = explain(scope, read_advice(TEXT, use_wrong_model))
    assert verify_explanation(scope, a) == a
    if field == "positions":
        a["fields"][0]["literals"][0]["start"] = 0
    elif field == "values":
        a["values"]["preview_only"] = True
    elif field == "raw":
        a["raw"] = a["raw"].replace("停产", "备选")
    elif field == "can_approve":
        a[field] = True
    elif field == "human_corrections":
        a[field] = {"verified": True}
    elif field in ("differences", "unmatched_quotes"):
        a[field] = []
    else:
        a[field] = ""
    with pytest.raises(ValueError):
        verify_explanation(scope, a)


def test_invalid_model_output_is_visible_but_not_a_value(
    original, tmp_path, use_wrong_model, monkeypatch
):
    _, _, scope = setup(original, tmp_path)
    broken = '{"ref":"J1",' + json.dumps(RAW)[1:]
    with pytest.raises(ValueError, match="重复字段"):
        decode_observation(TEXT, broken)
    monkeypatch.setattr(
        use_wrong_model,
        "chat_structured",
        lambda *_: SimpleNamespace(
            content=broken, parsed_json=RAW, model="local-invalid", latency_ms=123
        ),
    )
    a = explain(scope, read_advice(TEXT, use_wrong_model))
    assert verify_explanation(scope, a)["status"] == "failed"
    assert a["raw"] == broken and a["values"] is None and not a["can_approve"]
    assert all(r["same"] is None for r in a["fields"])


def test_unobserved_and_soft_mentions_are_distinguished(original, tmp_path):
    text = "J1 没有停产，给个备选，不许动安装孔。"
    _, _, scope = setup(original, tmp_path, text)
    raw = read_advice(text)
    a = explain(scope, raw)
    assert verify_explanation(scope, a) == a
    assert a["fields"][1]["rule"] == "备选"
    assert all(f["model"] is None and f["same"] is None for f in a["fields"])
    assert a["fields"][2]["rule"] == ["安装孔"]
    assert not raw["mock"] and not raw["can_approve"]
    different = deepcopy(scope)
    different["text"] = B5_TEXT
    with pytest.raises(ValueError):
        verify_explanation(different, a)


def test_frozen_language_examples_exercise_project_policy_without_a_model(tmp_path, original):
    studio, draft, _ = setup(original, tmp_path)
    for sample in LAB["FIXTURE"]:
        text = sample[0]
        scope = describe_scope(draft, _scope(draft, "J1", text, (), (), anchored=True), text, "J1")
        advice = explain(scope, read_advice(text))
        expected = LAB["score"](sample, advice)["expected"]
        for field in advice["fields"]:
            key, val = field["key"], field["rule"]
            if isinstance(val, list):
                assert sorted(val) == sorted(expected[key]), (text, key)
            else:
                assert val == expected[key], (text, key)
            for hit in field["literals"]:
                assert text[hit["start"] : hit["end"]] == hit["text"]
    assert not studio._plans and not studio.root.exists()


def test_offline_receipt_recheck_rejects_mismatched_labels_before_inference(tmp_path, original):
    folder = tmp_path / "observation"
    folder.mkdir()
    (folder / "input.json").write_text("[]", encoding="utf-8")
    studio, draft, _ = setup(original, tmp_path)
    with pytest.raises(ValueError, match="预置"):
        LAB["replay_fixture"](folder, studio, draft)
    assert not studio._plans and not studio.root.exists()


def test_advice_is_sealed_with_approval_and_is_readable_after_model_free_restart(
    tmp_path, original, use_wrong_model
):
    from eda_persona_layout.boardfit.verification import format_edition
    from eda_persona_layout.web.b5_workspace import review_view

    studio, draft, _ = setup(original, tmp_path)
    studio.model = use_wrong_model
    data = rank_fixture(studio, draft, B5_TEXT, use_model=True)
    assert data["advice"]["fields"][0]["model"] == "J9"
    with format_edition(None):
        plan = select_fixture(studio, draft, data, "direct", approve_scope=True)
        rid = plan["id"]
        assert plan["b5_advice"] == data["advice"]
        plan["b5_advice"]["values"]["ref"] = "J1"
        studio.confirm(rid, approval_digest=plan["approval_digest"])
    reopened = Studio(studio.root)
    recovered = review_view(reopened, rid)
    assert recovered["reading"]["scope"]["text"] == B5_TEXT
    assert recovered["reading"]["advice"]["values"]["ref"] == "J9"
    assert recovered["reading"]["advice"]["raw"] == json.dumps(RAW, ensure_ascii=False)
    assert not recovered["reading"]["advice"]["can_approve"]
    path = reopened.root / rid / "plan.json"
    contents = json.loads(path.read_bytes())
    contents["b5_advice"]["fields"][0]["model"] = "J1"
    path.write_text(json.dumps(contents), encoding="utf8")
    corrupt = review_view(reopened, rid)
    assert corrupt["stale"] and not corrupt["audit"]["passed"] and "reading" not in corrupt


def test_advice_cannot_be_replaced_at_selection_time(tmp_path, original):
    studio, draft, _ = setup(original, tmp_path)
    data = rank_fixture(studio, draft)
    data["advice"]["fields"][0]["rule"] = "J99"
    with pytest.raises(ValueError, match="原文定位"):
        select_fixture(studio, draft, data, "direct", approve_scope=True)
    assert not studio._plans and not studio.root.exists()
