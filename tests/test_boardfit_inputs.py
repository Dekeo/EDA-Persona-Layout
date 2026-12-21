"""Local models, plan boundaries and workspace ownership, independent of any client."""

import hashlib
import json
from types import SimpleNamespace

import httpx
import pytest

from eda_persona_layout.boardfit.cases import B_ZONE, example_folder
from eda_persona_layout.boardfit.planner import Intent, design_template, extract, parse_mock
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.llm.local_gguf import LocalGGUF, _disk, _weights, offline_model
from eda_persona_layout.llm.provider import LLMMessage
from eda_persona_layout.web.boardfit import PanelWorkspace


def test_existing_results_are_never_reused_as_output(tmp_path):
    folder = example_folder(tmp_path / "examples")
    report = folder / "summary.json"
    report.write_text("old summary", "utf8")
    runs = [example_folder(folder) for _ in range(2)]
    assert len(set(runs)) == 2 and all(p.parent == folder for p in runs)
    assert report.read_text("utf8") == "old summary"
    design = tmp_path / "demo"
    design.mkdir()
    (design / "demo.eprj3").write_bytes(b"{}")
    for writer in (example_folder, Studio):
        with pytest.raises(ValueError, match="现有 EDA 工程"):
            writer(design / "out")
    assert not (design / "out").exists()
    assert list(design.iterdir()) == [design / "demo.eprj3"]
    for value in [r"\\server\assets\weights", "//lab/share/files"]:
        with pytest.raises(ValueError, match="本机"):
            _disk(value)


def test_mock_and_local_model_identity_guard(tmp_path, monkeypatch):
    with offline_model("mock") as inactive:
        assert inactive is None
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path))
    manifest = tmp_path / "manifests/registry.ollama.ai/library/qwen3-vl/4b"
    manifest.parent.mkdir(parents=True)
    raw = b"GGUFfixture"
    checksum = hashlib.sha256(raw).hexdigest()
    weight = tmp_path / "blobs" / ("sha256-" + checksum)
    weight.parent.mkdir()
    weight.write_bytes(raw)
    manifest.write_text(
        json.dumps(
            {
                "layers": [
                    {
                        "mediaType": "application/vnd.ollama.image.model",
                        "digest": "sha256:" + checksum,
                    }
                ]
            }
        ),
        "utf8",
    )
    assert _weights("qwen3-vl:4b") == (weight, checksum)
    weight.write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="摘要"):
        _weights("qwen3-vl:4b")
    called = []

    def impostor(request):
        called.append((request.method, request.url.path))
        return httpx.Response(200, json={"data": [{"id": "wrong-instance"}]})

    with httpx.Client(
        base_url="http://127.0.0.1:1", transport=httpx.MockTransport(impostor)
    ) as client:
        model = LocalGGUF(
            "fixture", checksum, client, SimpleNamespace(poll=lambda: None), "expected"
        )
        with pytest.raises(ValueError, match="身份不符"):
            model.chat([LLMMessage(role="user", content="案例如下")])
    assert called == [("GET", "/v1/models")]


def test_template_switch_review_includes_actual_motion(tmp_path):
    service = PanelWorkspace(tmp_path)
    fresh = service.handle("open", {"template": "ring"})
    request = {
        "draft": fresh["id"],
        "text": "用 555 生成单灯板，板宽 70、高 48，S1 设为 X=31 mm，Y=45 mm",
    }
    plan = service.handle("plan", request)
    assert plan["template"] == "single"
    assert len(plan["resized_draft"]["board"]["parts"]) == 24
    assert plan["requested_moves_mm"] == {"S1": {"from": [30, 45], "to": [31, 45]}}
    assert plan["intent"]["positions"]["S1"]["x"] == 31
    with pytest.raises(ValueError, match="切换模板"):
        service.handle("plan", dict(request, edits={"D1": {"x": 41, "y": 39, "locked": True}}))
    with pytest.raises(ValueError, match="版本号"):
        service.handle("review", {"id": "ignored", "action": "accept", "choice": "panel"})
    assert not list(tmp_path.iterdir())


def test_words_for_physical_constraints_and_prohibitions():
    raw = "在 X 为 40–44 mm、Y 为 22–26 mm 的矩形区域内设置 2 mm 限高。"
    (zone,) = parse_mock(raw).zones
    assert zone.bbox.model_dump() == B_ZONE["bbox"] and zone.max_height_mm == 2
    assert parse_mock("X40~44、Y22~26，高度不超过 2mm").zones == [zone]
    assert parse_mock("U2 不可移动").locks == ["U2"]
    assert parse_mock("D1、D3 一起右移 0.25 mm").translations == {"D1": (0.25, 0), "D3": (0.25, 0)}
    with pytest.raises(ValueError, match="禁止"):
        parse_mock("不要把 C3 移到 (42,19.5)")
    with pytest.raises(ValueError, match="毫米"):
        design_template("板宽 12 cm")
    with pytest.raises(ValueError, match="单灯或八灯环"):
        design_template("做一个有 4 个 LED 的板")
    assert design_template("做一个 8 颗 LED 灯环") == "ring"
    assert design_template("使用八灯环") == "ring"
    assert design_template("移动 1 颗 LED") is None


@pytest.mark.parametrize(
    "extra",
    [
        {"positions": {"S1": {"x": 31, "y": 45}}},
        {"board_size_mm": [70, 48]},
        {"zones": [B_ZONE]},
        {"translations": {"S1": [1, 0]}},
    ],
)
def test_invented_model_geometry_does_not_become_a_constraint(extra):
    model = SimpleNamespace(chat=lambda *_args, **_kwargs: SimpleNamespace(parsed_json=extra))
    with pytest.raises(ValueError, match="模型提取"):
        extract("生成单灯板，锁定 J1", {"J1", "S1"}, model)


def test_accepted_window_lock_survives_restart_and_rollback(tmp_path):
    s = Studio(tmp_path)
    original = s.open_template("single")
    plan = s.plan(original, "锁定 D2", edits={"S1": {"x": 31, "y": 45, "locked": True}})
    first = s.confirm(plan["id"])
    s.review(first["id"], "accept", "panel")

    s = Studio(tmp_path)
    current = s.open_template("single", key=original.key)
    assert current.items()["D2"]["locked"]
    assert current.items()["S1"]["locked"] and not current.items()["S1"]["fixed"]
    assert current.items()["H2"]["locked"] and current.items()["H2"]["fixed"]
    with pytest.raises(ValueError, match="锁定"):
        s.plan(current, "把 S1 移到 (32,45)")
    with pytest.raises(ValueError, match="锁定"):
        s.plan(current, "手工更改", edits={"S1": {"x": 32, "y": 45}})
    with pytest.raises(ValueError, match="锁定"):
        s.plan(current, "改安装孔", edits={"H2": {"x": 60, "y": 5, "locked": False}})
    preview = s.plan(current, "调整按键", edits={"S1": {"x": 32, "y": 45, "locked": False}})
    assert preview["items"]["S1"]["x"] == 32 and not preview["items"]["S1"]["locked"]
    via_history = PanelWorkspace(tmp_path).handle("open", first["context"])
    assert via_history["items"]["S1"]["locked"]
    s.review(first["id"], "rollback")
    restored = s.open_template("single", key=original.key)
    assert not restored.items()["S1"]["locked"]
    assert not restored.items()["D2"]["locked"]
    assert restored.items()["S1"]["x"] == 30


def test_conflicting_limits_and_weakening_are_rejected_before_writes(tmp_path):
    from eda_persona_layout.placement.constraints import HeightKeepoutZone

    s = Studio(tmp_path)
    current = s.open_template("single", reuse=True)
    with pytest.raises(ValueError, match="限高值冲突"):
        s.plan(current, "X 40-44 Y 22-26 限高 3 mm", zones=[B_ZONE])
    current.zones.append(HeightKeepoutZone.model_validate(B_ZONE))
    with pytest.raises(ValueError, match="已冻结"):
        s.plan(current, "X 40-44 Y 22-26 限高 3 mm")
    plan = s.plan(current, "X 40-44 Y 22-26 限高 1 mm", zones=[B_ZONE])
    assert plan["frozen_zone_count"] == 1
    assert [z["max_height_mm"] for z in plan["zones"]] == [2, 1]
    assert len(current.zones) == 1 and not list(tmp_path.iterdir())
    current.zones.append(HeightKeepoutZone.model_validate(plan["zones"][-1]))
    with pytest.raises(ValueError, match="已冻结的 1 mm"):
        s.plan(current, "X 40-44 Y 22-26 限高 2 mm")
    assert not list(tmp_path.iterdir())


def test_invalid_constraints_cannot_bypass_review(tmp_path):
    ui = PanelWorkspace(tmp_path)
    for body in (
        {"project": ""},
        {"shell": "a.json"},
        {"mode": "bad"},
        {"size": []},
        {"size": [True, 70]},
    ):
        with pytest.raises(ValueError):
            ui.handle("open", body)
    s = ui.handle("open", {"template": "single"})
    for malformed in (
        {"protected_nets": [1]},
        {"locked": "C3"},
        {"tolerance": True},
        {"compare_routing": "false"},
        {"zones": {}},
        {"zones": [dict(B_ZONE, max_height_mm=True)]},
        {"zones": [dict(B_ZONE, bbox=dict(B_ZONE["bbox"], min_y=True))]},
        {"zones": [dict(B_ZONE, unit="mil")]},
        {"zones": [dict(B_ZONE, name="  ")]},
        {"protect_others": 1},
        {"edits": {"S1": {"x": True, "y": 42}}},
        {"edits": {"S1": {"x": 30, "y": float("nan")}}},
    ):
        with pytest.raises((TypeError, ValueError)):
            ui.handle("plan", {"draft": s["id"], "text": "生成计划", **malformed})
    assert not list(tmp_path.iterdir())
    assert design_template("做一个灯环") == "ring"


def test_model_zone_fields_are_not_coerced():
    with pytest.raises(TypeError, match="矩形列表"):
        Intent.model_validate_json('{"zones":{}}')
    for malformed in (
        dict(B_ZONE, bbox={**B_ZONE["bbox"], "units": "inch"}),
        dict(B_ZONE, max_height_mm=True),
        dict(B_ZONE, max_height_mm="2 mm"),
    ):
        with pytest.raises(ValueError):
            Intent.model_validate_json(json.dumps({"zones": [malformed]}))
    assert Intent.model_validate_json(json.dumps({"zones": [B_ZONE]})).zones[0].max_height_mm == 2


@pytest.mark.parametrize(
    "words,nets",
    [
        ("只移动 C3，禁止重布 LEDK，C3 下移 4.5 mm。", ["LEDK"]),
        ("C3 下移 4.5 mm，GND 和 RAMP 的原布线不要动。", ["GND", "RAMP"]),
        ("不要改变 LEDK 的走线，C3 保持原位。", ["LEDK"]),
        ("锁定网络 BAT、VBUS，R5 移到 (24.25,27.125)", ["BAT", "VBUS"]),
        ("不能改变 BAT 与 VBUS 网络的原始铜线。", ["BAT", "VBUS"]),
        ("把 C3 移至 (42,19.5)mm，LEDK 布线保持不变。", ["LEDK"]),
        ("禁止对 CC1 和 CC2 重布，C3 向下挪4.5mm。", ["CC1", "CC2"]),
        ("不要调整 LEDK 的原有过孔，固定 BAT 的走线。", ["LEDK", "BAT"]),
        ("固定网络 GND、RAMP，BAT 布线保持原样。", ["GND", "RAMP", "BAT"]),
    ],
)
def test_copper_names_are_not_conflated_with_movements(words, nets):
    assert parse_mock(words).protected_nets == nets


def test_net_names_that_look_like_parts_do_not_create_spurious_locks(tmp_path):
    app = Studio(tmp_path)
    draft = app.open_template("single", reuse=True)
    plan = app.plan(draft, "固定 CC1 的过孔和 CC2 的铜线，只有 C3 可调整。", zones=[B_ZONE])
    assert plan["protected_nets"] == ["CC1", "CC2"]
    assert plan["intent"]["locks"] == []
    assert len(plan["locks"]) == 23
    intent = parse_mock("不要重布 LED_A1，D2 原位固定")
    assert intent.protected_nets == ["LED_A1"]
    assert intent.locks == ["D2"]
    assert not parse_mock("检查 CC1 的布线和 CC2 的过孔").protected_nets
    assert not list(tmp_path.iterdir())


def test_motion_limit_variants_and_ambiguity(tmp_path):
    app = Studio(tmp_path)
    draft = app.open_template("single", reuse=True)
    preview = app.plan(draft, "除了 C3 以外都不要动，把 C3 沿 Y 轴下移 4.5 mm。")
    assert preview["internal_targets"] == {"C3": {"x": 42, "y": 19.5}}
    assert len(preview["locks"]) == 24
    plan = app.plan(draft, "限高 2 mm 的区域从 (44,26) 到 (40,22)，只让 C3 动。其他网络的走线不变")
    assert plan["zones"][0]["bbox"] == B_ZONE["bbox"]
    assert len(plan["protected_nets"]) == 12
    assert len(plan["locks"]) == 23
    for text, match in [
        ("只允许移动 C3。只允许移动 C4。", "仅允许移动"),
        ("C3 沿 Y 轴向左移动 2 mm", "方向"),
        ("禁止把 C3 平移 (+1,-1)", "禁止"),
        ("C3 不要向下移动2mm", "禁止"),
        ("禁止把 C3 沿 Y 轴向上挪 1 mm", "禁止"),
        ("C3 保持原位。C3 下移 4.5 mm", "冲突"),
        ("S1 的中心置于 X=31 mm，Y=45 mm", "锁定"),
    ]:
        with pytest.raises(ValueError, match=match):
            app.plan(draft, text)
    assert not list(tmp_path.iterdir())


def test_vector_and_ring_center_resolve_to_the_same_windows(tmp_path):
    app = Studio(tmp_path)
    draft = app.open_template("ring")
    center = app.plan(draft, "将八灯环中心移动到 (51,23.5) mm，保持接口位置。")
    vector = app.plan(draft, "将灯环整体平移 (+1,-0.5) mm，严禁移动按键、接口。")
    assert len(center["requested_moves_mm"]) == 8
    assert "J1" in center["intent"]["locks"]
    assert center["requested_moves_mm"] == vector["requested_moves_mm"]
    assert center["intent"]["positions"] == vector["intent"]["positions"]
    with pytest.raises(ValueError, match="冲突"):
        app.plan(draft, "灯环中心移至 (51,23.5)，D3 设为 (12,24)")
    with pytest.raises(ValueError, match="冲突"):
        app.plan(draft, "灯环中心移至 (51,23.5)，灯环左移 3 mm")
    assert not list(tmp_path.iterdir())


def test_grounded_model_uses_source_text_and_real_board_names(tmp_path):
    seen = []

    class Constrained:
        config = SimpleNamespace(model="constrained-test")

        def chat_structured(self, messages, schema):
            choices = json.loads(messages[-1].content)
            seen.append(choices)
            assert "zones" not in schema["properties"]
            assert "positions" not in schema["properties"]
            assert choices["可选名称"] == {
                "locks": [],
                "only_move": ["C3"],
                "protected_nets": ["LEDK"],
            }
            return SimpleNamespace(
                parsed_json={
                    "1": "必须完成",
                    "2": "禁止改动",
                    "3": "禁止改动",
                    "only_move": ["C3"],
                    "protected_nets": ["LEDK"],
                }
            )

    app = Studio(tmp_path, Constrained())
    draft = app.open_template("single", reuse=True)
    text = "限高 2 mm 的区域从 (40,18) 到 (44,26)，只让 C3 动。禁止重布 LEDK。"
    plan = app.plan(draft, text, model=True)
    assert plan["zones"][0]["bbox"]["max_y"] == 26
    assert plan["must_do"][0] == seen[0]["原文编号"]["1"] == "限高 2 mm 的区域从 (40,18) 到 (44,26)"
    assert plan["must_not_change"][0] == "禁止重布 LEDK"
    assert plan["allowed"][0] == "只让 C3 动"
    assert len(plan["intent"]["classification_checks"]) == 1
    assert "归为禁止改动" in plan["intent"]["classification_checks"][0]
    assert plan["intent"]["classification_checks"][0] in plan["pending"]
    assert plan["intent"]["protected_nets"] == ["LEDK"]
    assert plan["protected_nets"] == ["LEDK"] and len(plan["locks"]) == 23
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "replacement",
    [
        {"1": "把 26 改成 28"},
        {"1": True},
        {"1": [9]},
        {"1": "待确认", "2": "允许调整"},
        {"locks": ["D2"]},
        {"positions": {"C3": {"x": 42, "y": 19.5}}},
    ],
)
def test_out_of_schema_model_cannot_insert_new_actions(replacement):
    class BadModel:
        def chat_structured(self, messages, schema):
            raw = {"1": "禁止改动", "locks": ["C3"]}
            return SimpleNamespace(parsed_json={**raw, **replacement})

    with pytest.raises(ValueError, match="模型"):
        extract("锁定 C3", {"C3", "D2"}, BadModel())


@pytest.mark.parametrize(
    "text,allowed,locks,protected",
    [
        ("仅允许移动 C3，D2 锁定", ["C3"], ["D2"], []),
        ("仅移动 C3，C4，D2 的位置保持不变", ["C3", "C4"], ["D2"], []),
        ("禁止重布 LEDK，S1 不允许移动", [], ["S1"], ["LEDK"]),
        ("禁止移动 C3 和 R5，LEDK 的走线保持原样", [], ["C3", "R5"], ["LEDK"]),
        ("仅移动 C3，CC1 走线不变", ["C3"], [], ["CC1"]),
        ("S1 和 D2 的位置保持不变", [], ["D2", "S1"], []),
        ("C3、D2 不准挪动", [], ["C3", "D2"], []),
        ("锁定除 C3 之外的所有器件", ["C3"], [], []),
        ("固定 C3，GND 不得重布", [], ["C3"], ["GND"]),
        ("GND，CC1 禁止重布", [], [], ["GND", "CC1"]),
        ("RAMP、LEDK 走线不得变更", [], [], ["RAMP", "LEDK"]),
        ("不得重新布线 RAMP", [], [], ["RAMP"]),
        ("不得重布 GND，C3 可移动，禁止其余器件改动", ["C3"], [], ["GND"]),
    ],
)
def test_mixed_network_and_component_commands(text, allowed, locks, protected):
    v = extract(text, {"C3", "C4", "D2", "S1", "R5"}, nets={"GND", "RAMP", "CC1", "LEDK"})
    assert (v.only_move, v.locks, v.protected_nets) == (allowed, locks, protected)
    assert not v.protect_all and not v.only_route


def test_partial_motion_or_incompatible_instruction_stays_in_preview(tmp_path):
    app = Studio(tmp_path)
    draft = app.open_template("single")
    for text, reason in [
        ("做 4 灯环", "八灯环"),
        ("生成十六灯环", "八灯环"),
        ("S1 右移 1", "毫米数"),
        ("S1 移至 X=31", "毫米数"),
        ("S1 向右 1 mm，再向下 2", "后续"),
        ("把 J1 旋转 90 度", "旋转"),
        ("不要移动 C3 到 (42,18)", "禁止"),
        ("不要保护 LEDK 走线", "解除"),
        ("只允许重布 GND，仅允许改线 RAMP", "重布范围"),
        ("只允许改线指定网络", "完整网络名称"),
        ("只允许重布 GND，同时禁止重布 GND", "冲突"),
        ("只重布 UNKNOWN", "不存在"),
    ]:
        with pytest.raises(ValueError, match=reason):
            app.plan(draft, text)
    plan = app.plan(draft, "单灯板 80×50 mm，把 S1 放到 31,45")
    assert plan["board_size_mm"] == [80, 50]
    assert plan["requested_moves_mm"]["S1"]["to"] == [31, 45]
    assert design_template("做 555 灯环") == "ring"
    assert design_template("制作 1 个灯环") == "ring"
    assert design_template("使用 8 颗灯环") == "ring"
    assert parse_mock("限高区范围待确认").pending == ["限高区范围待确认"]
    assert not list(tmp_path.iterdir())


def test_only_route_protects_every_other_net_including_direct_connections(tmp_path):
    app = Studio(tmp_path)
    draft = app.open_template("single", reuse=True)
    text = "只允许重布 gnd，RAMP 的布线不要动。只让 C3 动。X=40–44，Y=22–26，限制高度为 2 mm。"
    plan = app.plan(draft, text)
    nets = {net.net_name for net in draft.design.nets}
    assert plan["protected_nets"] == sorted(nets - {"GND"})
    assert plan["intent"]["only_route"] == ["gnd"]
    assert plan["intent"]["protected_nets"] == ["RAMP"]
    assert len(plan["zones"]) == 1
    assert len(plan["locks"]) == 23
    run = app.confirm(plan["id"])
    candidate = run["candidates"]["local"]
    assert candidate["changed_nets"] == ["GND"]
    assert set(candidate["preserved_nets"]) == nets - {"GND"}
    assert not candidate["checks"]["unrouted_pairs"]
    assert not candidate["other_nets"]
    for text in ("不得重布任何网络", "所有走线保持原样", "禁止重布"):
        frozen = app.plan(draft, text)
        assert frozen["protected_nets"] == sorted(nets)
    for text in ("其余走线不动", "保留无关网络的原始布线", "其他网络不要改线"):
        protected = app.plan(draft, text, zones=[B_ZONE])
        assert set(protected["protected_nets"]) == nets - {"RAMP", "GND"}
