"""Design quantities bind to an object; independent restrictions are retained."""

import pytest
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate, native

from eda_persona_layout.agents.generation_scope import inspect_request


@pytest.mark.parametrize(
    "prompt",
    [
        "做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电",
        "设计 1 块锂电供电的呼吸灯 PCB，用 TLC555 和 USB-C 充电",
        "需要一块由锂电池供电的呼吸灯电路板，带 Type-C 和 TLC555",
        "制作１块可充电的锂电池供电的 TLC555 呼吸灯板，带 USB-C 充电",
    ],
)
def test_number_of_boards_is_not_a_declared_battery_count(prompt):
    record = inspect_request(prompt)
    assert not record["problems"]
    assert record["items"]["battery"]["source"] == "default"
    explicit = inspect_request(prompt + "。供电采用两块串联的锂电池。")
    assert explicit["items"]["battery"]["expected"] == "2S"
    assert explicit["problems"][0]["code"] == "REQUIREMENT_UNSUPPORTED"
    assert "2S" in explicit["problems"][0]["message"]


@pytest.mark.parametrize(
    "text,pack,cells",
    [
        ("板上用一块锂电池供电", "1S", 1),
        ("由单颗锂电芯供电", "1S", 1),
        ("锂电池两节，串联", "2S", 2),
        ("电池为两块。串联供电。", "2S", 2),
        ("电芯2节，2S", "2S", 2),
        ("2S电芯两只", "2S", 2),
        ("两串电池，一共两节", "2S", 2),
        ("两块电池并联，1S2P", "1S2P", 2),
        ("共需两节电芯，采用一串两并的接法", "1S2P", 2),
        ("供电用的电芯是两块，接法要求并联", "1S2P", 2),
        ("电池数量要求两枚，两个电芯串联", "2S", 2),
        ("电池用两颗锂电，供电电池是串起来的", "2S", 2),
        ("电源以双节锂电为准，两块须串起来", "2S", 2),
        ("电池总共六颗，分成三串两并", "3S2P", 6),
        ("电池总共六颗，分成两串三并", "2S3P", 6),
    ],
)
def test_group_count_is_distinct_from_total_cell_count(text, pack, cells):
    record = inspect_request(WISH + "。" + text)
    battery = record["items"]["battery"]
    assert battery["source"] == "explicit"
    assert (battery["expected"], battery["cells"]) == (pack, cells)
    assert battery["series"] * battery["parallel"] == cells
    assert bool(record["problems"]) == (cells != 1)
    for span in battery["spans"]:
        assert record["text"][span["start"] : span["end"]] == span["text"]


@pytest.mark.parametrize(
    "tail",
    [
        "电池是1S，同时供电电池要两节",
        "两节电芯并联供电，要求1S",
        "要求1S2P，电池共三颗",
        "电池用一节，要求并联",
        "锂电池多于1个",
        "锂电池需要2 pieces",
        "电池数量少于2节",
        "锂电池至少一节",
        "锂电池串联或并联均可",
        "一节电池必须再串联",
        "电池用1节，按2S走",
        "两节电池。更正，接法改为串联或并联。",
        "电池数量应该是1到2节",
        "电池两块。接线方式未定",
        "电池用一节。串联。",
        "供电一节电芯，原来两串，再改方案",
    ],
)
def test_partial_incompatible_and_non_exact_battery_statements_stay_blocked(tail):
    record = inspect_request(WISH + "。" + tail)
    assert any(p["key"] == "battery" for p in record["problems"])


@pytest.mark.parametrize(
    "tail,count",
    [
        ("用于呼吸效果的LED灯珠，数量请调整到8个", 8),
        ("主灯数量，要求8只", 8),
        ("主灯×8pcs", 8),
        ("需要8 PCS LED做主灯", 8),
        ("呼吸灯的发光件用8个", 8),
        ("呼吸灯一颗，指示一颗，改主灯为8颗", 8),
        ("做呼吸的灯珠8枚，指示灯不计在这个数里", 8),
        ("主灯最后定为八颗，状态灯单独一颗", 8),
        ("主灯只用一颗，充电另用一个指示灯", 1),
    ],
)
def test_nominal_head_and_units(tail, count):
    record = inspect_request(WISH + "。" + tail)
    assert not record["problems"], record["problems"]
    assert record["items"]["main_count"]["source"] == "explicit"
    assert record["items"]["main_count"]["expected"] == count


@pytest.mark.parametrize(
    "tail",
    [
        "灯珠 8 对",
        "主灯用1对",
        "主灯1组，每组1个或8个",
        "D1要8颗",
        "D2指定为2个",
        "电阻改成100kΩ，主灯一颗。主灯要8颗。",
        "主灯一颗。C3改成10uF。主灯八颗。",
        "主灯八颗。更正定时电阻。主灯一颗。",
        "呼吸主灯超过1颗",
        "主灯要少于八盏",
        "主灯大于1个",
        "主灯不到一颗",
    ],
)
def test_unclear_roles_counts_and_independent_corrections(tail):
    r = inspect_request(WISH + "。" + tail)
    assert r["problems"]
    if "C3" in tail or "电阻" in tail:
        assert any(p["key"] == "main_count" for p in r["problems"])


@pytest.mark.parametrize(
    "text,key,value",
    [
        ("R1请取值为5.1kΩ", "R1", "5.1k"),
        ("电阻 R1 需要 5.1 kΩ", "R1", "5.1k"),
        ("R3需要定为10000 Ω", "program", "10k"),
        ("R6 使用 82kΩ", "timing_r", "82k"),
        ("定时电阻应为82kΩ", "timing_r", "82k"),
        ("R6换成82k", "timing_r", "82k"),
        ("请将R6调到 82 千欧", "timing_r", "82k"),
        ("R6必须采用82千欧姆", "timing_r", "82k"),
        ("电容C2要求是10微法", "C2", "10uF"),
        ("定时电容需要22 µF", "timing_c", "22uF"),
    ],
)
def test_explicit_verb_does_not_hide_the_value(text, key, value):
    record = inspect_request(WISH + "。" + text)
    assert not record["problems"]
    assert record["items"][key]["expected"] == value
    assert record["items"][key]["source"] == "explicit"


@pytest.mark.parametrize(
    "tail,key",
    [
        ("R1 必须用 5.1kΩΩ", "R1"),
        ("C2 要用10uFΩ", "C2"),
        ("C2应为十微法", "C2"),
        ("R1的阻值必须为5.Ω1k", "R1"),
        ("R6换成82千欧Ω", "timing_r"),
        ("C2必须选用5.1千欧", "C2"),
        ("R1需要10千伏", "R1"),
        ("C3 的容值须设为10微法法", "timing_c"),
    ],
)
def test_invalid_clauses_report_whole_unmodified_literal(tail, key):
    record = inspect_request(WISH + "。" + tail)
    assert any(p["key"] == key and tail in p["message"] for p in record["problems"])


@pytest.mark.parametrize(
    "tail",
    [
        "原板不许改，已批准这次新建副本。",
        "请创建新副本，禁止动原件。",
        "原件保持不变，可以写一个新副本。",
        "已批准本次在新副本中生成工程，原件保持只读。",
        "同意生成新副本，勿动源文件。量产另行审批。",
        "已批准生成新副本，不许覆写原文件。",
        "同意生成新副本，原件不能更改。",
        "只允许在新副本里写入，原始设计保持原样。",
        "原始板保持只读，批准本次在新副本生成工程。",
        "原工程仅供查看。我批准生成新板。",
        "只读要求限于原文件。现在允许新建工程。",
        "只禁止改原始文件，请将结果另存为独立副本。",
        "原项目只读，请新建一份工程副本。",
        "原始图纸不要动。已批准新建一块板。",
        "原板不动。允许生成全新的电路板。",
    ],
)
def test_protecting_an_original_does_not_forbid_an_independent_generation(tail):
    record = inspect_request(WISH + "。" + tail)
    assert record["permission"]["allowed"]
    assert not record["problems"]


@pytest.mark.parametrize(
    "tail",
    [
        "本次允许新副本，保留原壳。",
        "原板不动。",
        "原工程保持原样。",
        "不要改动原件，不要在任何工程生成。",
        "禁止修改副本和原件，评估通过。",
        "可以新建副本。原板外壳和尺寸保持不变。",
        "拒绝写入任何工程文件。原件保持只读。",
        "原件保持不变，可以生成新副本。但灯要改为蓝色。",
        "保护原件，新副本尚未批准。",
    ],
)
def test_protection_exception_is_never_a_general_bypass(tail):
    assert inspect_request(WISH + "。" + tail)["problems"]


def test_uncovered_requirements_are_not_lost_after_first_problem():
    record = inspect_request(WISH + "。接口位置固定，主灯用蓝色，增加蜂鸣提醒，板宽不超过35mm。")
    issues = [s for p in record["problems"] for s in p["spans"]]
    for phrase in ("接口位置固定", "主灯用蓝色", "增加蜂鸣提醒", "板宽不超过35mm"):
        assert any(s["text"] == phrase for s in issues)


def test_new_copy_and_readback_respects_the_current_scope(tmp_path):
    text = WISH + "。本次批准生成新副本，原件保持只读。R6需要82kΩ。"
    result, calls = generate(tmp_path / "new", text, "modules", values={"timing_r": "82k"})
    assert result.ok and calls == 1 and len(native(tmp_path)) == 3
