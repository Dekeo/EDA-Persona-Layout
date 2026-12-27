"""Synthetic in-memory transports never count as actual model trials."""

import csv
import hashlib
import json
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest
from typer.testing import CliRunner

from eda_persona_layout.agents.functional_plan import (
    assemble_modules,
    choice_schema,
    module_messages,
)
from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.core.revision_inputs import read_revision_files
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.critic.breathing import review_breathing
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.llm.circuit_gguf import CircuitGGUF, direct_schema
from eda_persona_layout.llm.provider import LLMError

WISH = "需要锂电供电的呼吸灯，用 TLC555，带 USB-C 充电"
SELECTION = {
    "inlet": "USB-C_CC",
    "cell": "protected_1S",
    "charger": "TP4056",
    "timer": "TLC555",
    "drive": "BCV47",
    "light": "single_red",
    "charger_input": "inlet.VBUS",
    "load_power": "switch.OUT",
    "brightness": "timer.RAMP",
    "return_path": "common_GND",
    "indicator_series": "R_LED",
    "program": "12k",
    "timing_r": "82k",
    "timing_c": "22uF",
    "emitter": "270",
}


def brief():
    return DesignBrief(wish_text=WISH, project_name="Session")


def freeze(parts):
    return {c.designator: c.model_dump(exclude={"pcb_pos", "sch_pos"}) for c in parts}


@contextmanager
def client_for(body, *, strategy="modules", stop="eos", verify=None, terminal_review=False):
    def reply(request):
        assert request.method == "POST" and request.url.path == "/completion"
        payload = json.loads(request.content)
        assert payload["stream"] is True
        if strategy == "modules":
            assert payload["json_schema"] == choice_schema()
            assert WISH in payload["prompt"]
        value = body(payload) if callable(body) else body
        if isinstance(value, Exception):
            raise value
        if value is None:
            return httpx.Response(200, content=b"")
        if isinstance(value, bytes):
            return httpx.Response(200, content=value)
        text = value if isinstance(value, str) else json.dumps(value)
        frames = [
            {"content": text[:1], "stop": False},
            {"content": text[1:], "stop": False},
            {
                "content": "",
                "stop": True,
                "stop_type": stop,
                "tokens_predicted": 7,
                "tokens_evaluated": 9,
            },
        ]
        return httpx.Response(200, text="".join("data: " + json.dumps(x) + "\n\n" for x in frames))

    with httpx.Client(
        base_url="http://127.0.0.1:1",
        trust_env=False,
        follow_redirects=False,
        transport=httpx.MockTransport(reply),
    ) as transport:
        local = SimpleNamespace(
            config=SimpleNamespace(model="synthetic"),
            _client=transport,
            _verify=verify or (lambda: None),
            checksum="0" * 64,
        )
        opts = {"terminal_review": True} if terminal_review else {}
        yield CircuitGGUF(local, strategy, timeout=5, threads=1, context_size=4096, **opts)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("charger", "none"),
        ("timer", "external_clock"),
        ("drive", "logic_only"),
        ("cell", "2S"),
        ("inlet", "DC_jack"),
        ("light", "none"),
        ("charger_input", "cell.BAT"),
        ("load_power", "inlet.VBUS"),
        ("brightness", "timer.OUT"),
        ("return_path", "isolated"),
        ("approve_scope", True),
        ("program", "short"),
        ("timing_r", 82),
        ("timing_c", None),
    ],
)
def test_module_contract_cannot_default_a_missing_function_or_connection(key, value):
    broken = {**SELECTION, key: value}
    with pytest.raises(ValueError):
        assemble_modules(brief(), broken)
    if key in SELECTION:
        broken.pop(key)
        with pytest.raises(ValueError):
            assemble_modules(brief(), broken)


def test_changing_each_supported_parameter_changes_its_physical_part():
    before, source = assemble_modules(brief(), SELECTION)
    a = freeze(before.components)
    changes = {
        "program": ("15k", ["R3"]),
        "timing_r": ("150k", ["R6"]),
        "timing_c": ("10uF", ["C3"]),
        "emitter": ("330", ["R7"]),
        "indicator_series": ("LED_R", ["R4", "D2"]),
    }
    for key, (value, refs) in changes.items():
        after, updated = assemble_modules(brief(), SELECTION | {key: value})
        b = freeze(after.components)
        assert set(a) == set(b)
        assert {r for r in a if a[r] != b[r]} == set(refs)
        assert after.board == before.board and after.dfm == before.dfm
        assert updated["parts_sha256"] != source["parts_sha256"]
        assert set(refs) <= set(updated["links"][key])
        assert review_breathing(after.to_design())["passed"]


@pytest.mark.parametrize("placement", ["R_LED", "LED_R"])
def test_complete_workflow_proves_response_to_bom_and_raw_file_identity(tmp_path, placement):
    body = SELECTION | {"indicator_series": placement}
    with client_for(body) as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(brief(), tmp_path)
    assert result.ok, result.critic_report
    assert client.request_count == len(client.records) == 1
    assert result.delivery["disk_functions"]["passed"] and result.delivery["copper_verified"]
    assert not result.delivery["unrouted_pairs"]
    proof = json.loads((tmp_path / "module_origin.json").read_bytes())
    assert proof["proposal"]["assembly"]["choices"] == body
    assert (
        proof["model_call"]["response_sha256"]
        == hashlib.sha256(json.dumps(body).encode()).hexdigest()
    )
    assert proof["model_call"]["json_sha256"] == digest(body)
    assert not proof["proposal"]["fallback"]
    assert proof["readback"]["R6"]["value"] == body["timing_r"]
    for name, expected in proof["files"].items():
        assert hashlib.sha256((tmp_path / name).read_bytes()).hexdigest() == expected
    with (tmp_path / "module_bom.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = {r["位号"]: r for r in csv.DictReader(f)}
    assert rows["R6"]["数值"] == "82k" and "timing_r" in rows["R6"]["模型选择项"]
    design = Eprj3IO.read(tmp_path / "Session")
    assert design.get_component("R6").value == "82k"
    assert design.get_component("R3").value == "12k"
    files = read_revision_files(tmp_path, 1, direct=True)
    assert files.meta and files.meta.raw_hashes == files.hashes
    assert not files.load().integrity_warnings
    damaged = "module_origin.json" if placement == "R_LED" else "module_bom.csv"
    with (tmp_path / damaged).open("ab") as stream:
        stream.write(b"\n")
    assert read_revision_files(tmp_path, 1, direct=True).load().integrity_warnings == [
        f"v1 published hash changed: {damaged}"
    ]


@pytest.mark.parametrize(
    ("reply", "stop"),
    [
        (None, "eos"),
        ("", "eos"),
        (httpx.ReadTimeout("PRIVATE-DATA"), "timeout"),
        ("broken", "eos"),
        (SELECTION, "limit"),
        (b'data: {"content":"{"}\n\n', "eos"),
        (SELECTION | {"brightness": "unconnected"}, "eos"),
        (SELECTION | {"cell": "none"}, "eos"),
        (SELECTION | {"allow_write": True}, "eos"),
    ],
)
def test_failed_calls_do_not_publish_even_when_partial_json_is_complete(tmp_path, reply, stop):
    with client_for(reply, stop=stop) as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(brief(), tmp_path)
    assert client.request_count == 1
    assert not result.ok and not result.provider_info["generation"]["adopted"]
    assert not list(tmp_path.rglob("*.eprj3"))
    trace = (tmp_path / "workflow_trace.json").read_text(encoding="utf-8")
    assert "PRIVATE-DATA" not in trace and "127.0.0.1" not in trace
    if stop == "timeout":
        assert client.records[0]["error"] == "timeout"
    if stop == "limit":
        assert client.records[0]["truncated"]


@pytest.mark.parametrize(
    "other", ["做一个低通滤波器", WISH + "，不要充电", WISH + "，原板不动", WISH + "，40×30mm"]
)
def test_no_request_if_outside_supported_domain(tmp_path, other):
    with client_for(SELECTION) as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(
            DesignBrief(wish_text=other), tmp_path
        )
    assert not client.request_count and not result.ok
    assert not list(tmp_path.rglob("*.eprj3"))


@pytest.mark.parametrize("strategy", ["direct", "modules"])
@pytest.mark.parametrize(
    "restriction",
    [
        "等客户签核，再生成工程。",
        "方案还没批下来，现在无权改板。",
        "目前没有写入授权。请列出备选项。",
        "请只给评估报告。",
        "不允许保存工程副本。",
        "授权申请已提交。",
        "只有工程师同意后才允许写入。",
        "请只谈下可行性。",
        "仅聊一聊原理。",
        "只讨论设计思路。",
        "请给原理图，别给 PCB。",
        "只出原理图。",
        "只要接线说明。",
        "仅需电路图。",
    ],
)
def test_generating_a_new_project_cannot_bypass_a_write_hold(tmp_path, strategy, restriction):
    with client_for(SELECTION, strategy=strategy) as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(
            DesignBrief(wish_text=WISH + "。" + restriction), tmp_path
        )
    assert not result.ok
    assert not result.provider_info["generation"]["adopted"]
    assert not client.request_count
    assert not list(tmp_path.rglob("*.eprj3"))


@pytest.mark.parametrize(
    "condition",
    [
        "必须有两个灯",
        "8 个灯分别调光",
        "需要蓝牙控制",
        "蓝色 LED",
        "用三节串联锂电",
        "采用 2S锂电池",
        "用NE555定时",
        "不要用 555",
        "用无保护的锂电芯",
        "板子要兼容旧外壳",
        "板厚 1.0 毫米",
        "指定充电电流为 0.8 A",
        "USB-PD 供电",
        "充电需要 12 V 输入",
        "呼吸周期 4 秒",
        "定时电阻 81kΩ",
        "电阻用 150k",
        "定时电阻 82k，定时电阻 100k",
        "定时电容 22 uF 以内",
        "发射极电阻至少 270 Ω",
        "灯环和单个红灯",
        "灯珠 3 颗",
        "LED 用 2 个",
        "双色灯",
        "555 个灯",
        "两组八灯环",
        "灯环做二个",
        "用蓝 LED",
        "2P 并联单节锂电池",
        "16S 供电",
        "八灯环和单颗红色 LED",
        "3 个 2835 LED",
        "两个红色 LED",
        "两只呼吸灯",
        "双灯",
        "7 个发光二极管",
        "四颗红色灯珠",
        "两组三色 LED",
        "做成蓝光",
        "暖白 LED",
        "灯是黄绿色",
        "电池并联两块",
        "三块串联锂电池",
        "3 节 18650 电芯",
        "两颗电芯",
        "Type-C PD",
        "要有 Type-C 数据线",
        "灯位必须对着旧窗",
        "有断电记忆",
        "三档快慢调节",
        "支持流水模式",
        "定时约两秒",
        "充电芯片用 MCP73831",
        "换成双路驱动",
        "不使用充电管理芯片",
        "PCB 宽六十毫米",
        "长宽 50 乘 40",
        "采用两块 PCB 拼接",
        "充电设定电阻用 10k 而不是 12k",
        "充电编程电阻请用五千欧",
    ],
)
def test_unsupported_constraints_do_not_silently_default_to_the_reference_board(condition):
    b = DesignBrief(wish_text=WISH + "，" + condition)
    with pytest.raises(ValueError):
        module_messages(b)
    with pytest.raises(ValueError):
        assemble_modules(b, SELECTION)


@pytest.mark.parametrize(
    "request_text",
    [
        "八颗红色 LED",
        "8 只红灯",
        "八盏呼吸灯",
        "八个 LED 灯",
        "8 颗红色发光二极管",
        "8 个灯排成一圈",
        "八灯环",
        "灯珠八颗",
        "呼吸灯 8 个",
        "红色 LED 一共八颗",
        "红色 LED × 8",
        "8 颗红色呼吸 LED",
        "红色 LED 灯共 8 只，单独的充电指示灯",
        "８顆 LED",
        "8 LEDs",
    ],
)
def test_explicit_ring_is_not_silently_converted_to_a_single_light(request_text):
    b = DesignBrief(wish_text=WISH + "。" + request_text)
    with pytest.raises(ValueError, match="灯组"):
        assemble_modules(b, SELECTION)
    plan, record = assemble_modules(b, SELECTION | {"light": "ring8_red"})
    assert record["choices"]["light"] == "ring8_red"
    assert len([c for c in plan.components if c.role == "led" and c.designator != "D2"]) == 8
    assert review_breathing(plan.to_design())["passed"]


@pytest.mark.parametrize(
    "request_text",
    [
        "单灯",
        "一颗红色 LED",
        "一只红色呼吸灯",
        "单节带保护的锂电池，单颗灯珠，带充电状态指示灯",
        "用 TP4056、TLC555 和 BCV47",
        "用 1S 保护型电池",
        "只用一颗 LED 发出呼吸效果",
        "用 555 呼吸灯，单节 1S 锂电池供电",
        "用 TLC555 和带保护的 1S 锂电池",
        "做锂电池供电的 555 呼吸灯板，要能 Type-C 充电",
        "单灯加充电指示，已确认生成工程",
    ],
)
def test_supported_single_light_requests_still_work(request_text):
    b = DesignBrief(wish_text=WISH + "。" + request_text)
    plan, _ = assemble_modules(b, SELECTION)
    assert review_breathing(plan.to_design())["passed"]
    assert len(plan.components) == 24


@pytest.mark.parametrize(
    "wording, key, value, ref",
    [
        ("定时电阻用 150 kΩ", "timing_r", "150k", "R6"),
        ("定时电容 10 μF", "timing_c", "10uF", "C3"),
        ("充电设定电阻 15k", "program", "15k", "R3"),
        ("发射极电阻为 330 欧姆", "emitter", "330", "R7"),
    ],
)
def test_model_has_to_choose_the_specified_supported_value_itself(wording, key, value, ref):
    b = DesignBrief(wish_text=WISH + "。" + wording + "。已确认，现在请生成工程。")
    assert module_messages(b)[1].content == b.wish_text
    with pytest.raises(ValueError, match=key):
        assemble_modules(b, SELECTION)
    good = SELECTION | {key: value}
    plan, record = assemble_modules(b, good)
    assert plan.get_component(ref).value == value
    assert record["requested"] == {key: value}
    assert record["choices"] == good


def test_multiple_user_choices_and_model_discretion_remain_distinguishable():
    b = DesignBrief(wish_text=WISH + "，定时电阻 82 kΩ，定时电容用 22uF。")
    original, record = assemble_modules(b, SELECTION)
    alternate, _ = assemble_modules(b, SELECTION | {"emitter": "330"})
    assert record["requested"] == {"timing_r": "82k", "timing_c": "22uF"}
    assert original.get_component("R7").value != alternate.get_component("R7").value
    assert original.get_component("R6").value == alternate.get_component("R6").value == "82k"


@pytest.mark.parametrize(
    "phrase,order",
    [
        ("充电指示支路从电源端先电阻后 LED", "R_LED"),
        ("充电指示灯支路从 VBUS 先 LED 后限流电阻", "LED_R"),
        ("充电状态指示顺序为 LED → R", "LED_R"),
        ("充电指示灯串联顺序 R_LED", "R_LED"),
        ("充电指示支路从 VBUS 到 CHRG 为 R4 → D2", "R_LED"),
        ("充电指示支路从 VBUS 到 CHRG 为 D2 → R4", "LED_R"),
    ],
)
def test_indicator_order_comes_from_a_reply_and_agrees_with_the_instruction(phrase, order):
    from eda_persona_layout.agents.terminal_plan import terminal_messages

    b = DesignBrief(wish_text=WISH + "。" + phrase + "，定时电容 22uF。")
    system, user = module_messages(b)
    assert user.content == b.wish_text
    assert "LED_R 为先 LED 后电阻" in system.content and "R_LED 为先电阻后 LED" in system.content
    assert choice_schema()["properties"]["indicator_series"]["enum"] == ["R_LED", "LED_R"]
    terminal_system, terminal_user = terminal_messages(b)
    assert "the order of the two series components" in terminal_system.content
    assert terminal_user.content == b.wish_text
    with pytest.raises(ValueError, match="indicator_series"):
        assemble_modules(
            b, SELECTION | {"indicator_series": "R_LED" if order == "LED_R" else "LED_R"}
        )
    plan, record = assemble_modules(b, SELECTION | {"indicator_series": order})
    assert record["requested"] == {"indicator_series": order, "timing_c": "22uF"}
    assert record["choices"]["indicator_series"] == order
    nets = {p.number: p.net for p in plan.get_component("D2").pins}
    assert (nets["2"], nets["1"]) == (("IND", "CHG") if order == "R_LED" else ("VBUS", "IND"))
    assert review_breathing(plan.to_design())["passed"]


@pytest.mark.parametrize(
    "order",
    [
        "充电指示顺序 LED_R，充电指示顺序 R_LED",
        "充电指示顺序 D2 → R4 → D3",
        "充电指示灯支路从 CHRG 到 VBUS 为 D2 → R4",
        "充电指示灯支路先 LED，电阻待定",
        "充电指示灯并联限流电阻",
        "充电指示顺序 R_LED 或者 LED_R",
        "充电指示顺序不采用 LED_R",
        "禁止充电指示顺序 R_LED",
        "充电指示顺序 R_LED，指示灯接 BAT",
    ],
)
def test_unverified_indicator_wiring_cannot_be_silently_ignored(order):
    b = DesignBrief(wish_text=WISH + "。" + order + "。")
    with pytest.raises(ValueError):
        module_messages(b)
    with pytest.raises(ValueError):
        assemble_modules(b, SELECTION)


def test_model_identity_failure_is_not_a_sent_request():
    def invalid():
        raise ValueError("LOCAL-TOKEN")

    with client_for(SELECTION, verify=invalid) as client, pytest.raises(LLMError, match="核验失败"):
        client.chat(module_messages(brief()), schema=choice_schema())
    assert client.request_count == 0 and not client.records


def test_direct_schema_contains_no_reference_parts_or_links():
    text = json.dumps(direct_schema())
    assert all(k in text for k in ("components", "pins", "power_rails"))
    assert not any(k in text for k in ("TP4056", "555", "BCV47", "CC1", "RAMP", "J1", "Session"))


@pytest.mark.parametrize(
    "frame",
    [
        '{"stop":true}',
        '{"stop":true,"stop_type":"cancelled"}',
        '{"stop":true,"stop_type":"limit","stop_type":"eos"}',
        '{"stop":true,"stop_type":"eos","tokens_predicted":900}',
        '{"stop":true,"stop_type":"eos","tokens_predicted":-1}',
        '{"stop":true,"stop_type":"eos","truncated":"false"}',
        '{"stop":true,"stop_type":"eos","error":"private-token"}',
    ],
)
def test_an_ambiguous_final_frame_never_proves_a_successful_request(frame):
    raw = 'data: {"content":' + json.dumps(json.dumps(SELECTION)) + "," + frame[1:] + "\n\n"
    with client_for(raw.encode()) as client, pytest.raises(LLMError):
        client.chat(module_messages(brief()), schema=choice_schema())
    assert client.records[0]["error"]
    assert "private-token" not in json.dumps(client.records)


def test_generation_record_retains_only_a_bounded_valid_enum_reply():
    text = " \n" + json.dumps(SELECTION, indent=1) + "\n"
    with client_for(text) as client:
        client.chat(module_messages(brief()), schema=choice_schema())
    assert client.records[0]["response_json"] == text
    assert "response_json" not in client.settings
    for invalid in (SELECTION | {"url": "private-token"}, SELECTION | {"timer": "private-token"}):
        with client_for(invalid) as client:
            client.chat(module_messages(brief()), schema=choice_schema())
        assert "response_json" not in client.records[0]
        assert "private-token" not in json.dumps(client.records)


@pytest.mark.parametrize("cap", [-1, 0, 1.2, True, "0", float("nan")])
def test_invalid_token_limit_never_starts_generation(cap):
    with client_for(SELECTION) as client, pytest.raises(LLMError):
        client.chat(module_messages(brief()), schema=choice_schema(), max_tokens=cap)
    assert client.request_count == 0 and not client.records


@pytest.mark.parametrize(
    "flags",
    [
        ["--generation", "modules"],
        ["--local-timeout", "40"],
        ["--local-model", "synthetic"],
        ["--local-model", "synthetic", "--generation", "dynamic"],
        ["--local-model", "synthetic", "--generation", "direct", "--provider", "remote"],
        ["--local-model", "synthetic", "--generation", "modules", "--base-url", "unused"],
        ["--local-model", "synthetic", "--generation", "direct", "--critic-provider", "unused"],
        ["--local-model", "synthetic", "--generation", "direct", "--local-timeout", "1201"],
        ["--local-model", "synthetic", "--generation", "direct", "--local-timeout", "0"],
        ["--local-model", "mock", "--generation", "modules"],
    ],
)
def test_local_generation_fails_before_provider_or_file_access(tmp_path, monkeypatch, flags):
    from eda_persona_layout import cli
    from eda_persona_layout.llm import circuit_gguf

    def unexpected(*args, **kwargs):
        pytest.fail("must reject incompatible parameters before resolving any provider")

    monkeypatch.setattr(cli, "resolve_provider", unexpected)
    monkeypatch.setattr(circuit_gguf, "offline_model", unexpected)
    out = tmp_path / "new"
    run = CliRunner().invoke(cli.app, ["wish", WISH, "--out", str(out), *flags])
    assert run.exit_code == 3, run.output
    assert not out.exists()


@pytest.mark.parametrize(
    "mode, extra",
    [("modules", "需要客户批准。"), ("direct", "仅供分析。"), ("modules", "旧外壳不能动。")],
)
def test_local_wish_rejects_unapproved_scope_before_loading_weights(
    tmp_path, monkeypatch, mode, extra
):
    from eda_persona_layout import cli
    from eda_persona_layout.llm import circuit_gguf

    monkeypatch.setattr(circuit_gguf, "offline_model", lambda *a, **k: pytest.fail("no model"))
    out = tmp_path / "new"
    run = CliRunner().invoke(
        cli.app,
        [
            "wish",
            WISH + "。" + extra,
            "--out",
            str(out),
            "--local-model",
            "synthetic",
            "--generation",
            mode,
        ],
    )
    assert run.exit_code == 3 and not out.exists()


def test_local_cli_protects_existing_directories_and_projects(tmp_path, monkeypatch):
    from eda_persona_layout import cli
    from eda_persona_layout.llm import circuit_gguf

    monkeypatch.setattr(circuit_gguf, "offline_model", lambda *a, **k: pytest.fail("no model"))
    project = tmp_path / "Local"
    project.mkdir()
    index = project / "Local.eprj3"
    index.write_bytes(b"original")
    for target in (tmp_path, project / "child"):
        run = CliRunner().invoke(
            cli.app,
            [
                "run-cases",
                "--out",
                str(target),
                "--local-model",
                "synthetic",
                "--generation",
                "modules",
            ],
        )
        assert run.exit_code == 2, run.output
    assert list(project.iterdir()) == [index] and index.read_bytes() == b"original"


def test_local_cli_separates_successful_mock_workflow_from_owned_inference(tmp_path, monkeypatch):
    from eda_persona_layout import cli
    from eda_persona_layout.llm import circuit_gguf

    @contextmanager
    def simulation(name, strategy, timeout, on_record):
        assert (name, strategy, timeout) == ("simulated", "modules", 480)
        with client_for(SELECTION) as client:
            client.on_record = on_record
            yield client

    monkeypatch.setattr(circuit_gguf, "circuit_model", simulation)
    out = tmp_path / "run"
    folder = tmp_path / "cases" / "custom"
    folder.mkdir(parents=True)
    case = {
        "case_id": "unrelated_id",
        "title": "local",
        "description": "synthetic",
        "mode": "wish",
        "kind": "normal",
        "input": {"wish_text": WISH},
        "expected": {"exit_code": 0, "delivery_complete": True, "charging": True},
    }
    (folder / "case.json").write_text(json.dumps(case), encoding="utf8")
    run = CliRunner().invoke(
        cli.app,
        [
            "run-cases",
            "--cases-dir",
            str(folder.parent),
            "--out",
            str(out),
            "--local-model",
            "simulated",
            "--generation",
            "modules",
            "--skip-official-validate",
        ],
    )
    assert run.exit_code == 0, run.output
    report = json.loads((out / "suite_report.json").read_bytes())
    assert report["passed_normal"] == report["generation_tasks"] == 1
    assert report["model_successes"] == 0
    metrics = report["results"][0]["metrics"]
    assert metrics["generation_source"] == "modules"
    assert metrics["model_requests"] == metrics["model_replies"] == 1
    assert metrics["generation"]["adopted"] and not metrics["model_success"]
    assert metrics["adopted_response"] and metrics["disk_functions"]["passed"]
