"""Per-board quantities keep their noun, original glyphs and actual board evidence."""

import pytest
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate, native

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.boardfit.generation_check import check_generation


@pytest.mark.parametrize(
    "noun,key,quantity,value",
    [
        ("呼吸主灯", "main_count", "捌顆", 8),
        ("主 LED", "main_count", "８ 枚", 8),
        ("充电指示灯", "indicator_count", "壹只", 1),
        ("呼吸灯", "main_count", "一颗", 1),
        ("锂电池", "battery", "壹塊", "1S"),
    ],
)
@pytest.mark.parametrize("template", ["{}每块板{}", "{}每板用{}", "每块板{}{}", "每块板装{1}{0}"])
def test_quantifier_scopes_over_the_whole_board(noun, key, quantity, value, template):
    text = WISH + "。\n📋 " + template.format(noun, quantity)
    record = inspect_request(text)
    assert not record["problems"]
    item = record["items"][key]
    assert item["expected"] == value and item["source"] == "explicit"
    (row,) = item["spans"]
    assert text[row["quantity_start"] : row["quantity_end"]] == quantity


@pytest.mark.parametrize(
    "noun",
    ["锂电池", "电芯", "充电指示灯", "主灯"],
)
@pytest.mark.parametrize("quantity", ["贰只", "貳枚", "二个", "2 颗", "２ 粒"])
def test_board_clause_does_not_hide_an_unsupported_number(noun, quantity):
    record = inspect_request(WISH + f"。{noun}每块板要用{quantity}")
    assert record["problems"]
    assert any(quantity in p["message"] for p in record["problems"])


@pytest.mark.parametrize(
    "spec",
    [
        "2-cell LiPo",
        "Li-ion 2 cells",
        "２－ｃｅｌｌ",
        "2 cells in series",
        "LiPo ×2",
        "2 个 Li-ion",
        "供电 1 cell + 1 cell",
        "用1+1块电池",
        "锂电池 1+1 两组",
        "电池 1S×2",
        "要求1S1P两组",
        "电池串连贰节",
        "另挂一枚备用电芯",
        "电池有两排",
        "1 节电芯加一节备用",
        "主灯壹颗，电芯贰枚",
        "电池数量 ２pcs",
    ],
)
def test_cell_evidence_never_silently_defaults_to_single_cell(spec):
    text = WISH + "。" + spec
    record = inspect_request(text)
    cell = record["items"]["battery"]
    assert cell["source"] == "explicit" and cell["expected"] != "1S"
    assert any(p["key"] == "battery" and "1S" in p["message"] for p in record["problems"])
    assert all(text[r["start"] : r["end"]] == r["text"] for r in cell["spans"])


@pytest.mark.parametrize("text", ["1-cell LiPo", "Li-Ion 1 cell", "1 cell", "壹节锂电", "LiPo ×1"])
def test_one_cell_when_stated_is_explicit(text):
    report = inspect_request(WISH + "。" + text)
    assert not report["problems"]
    cell = report["items"]["battery"]
    assert (cell["source"], cell["expected"], cell["cells"]) == ("explicit", "1S", 1)


@pytest.mark.parametrize(
    "tail",
    [
        "要接裸锂电",
        "电池用未加保护的锂离子电芯",
        "不要保护板",
        "用 unprotected LiPo",
        "直接用裸电芯",
        "还要备用电源",
        "一块锂电池和备用电池",
        "电池翻倍",
        "驱动部分必须用恒流驱动",
    ],
)
def test_unsupported_protection_or_power_constraints_keep_their_original_evidence(tail):
    record = inspect_request(WISH + "。" + tail)
    assert any(tail in error["message"] for error in record["problems"])


@pytest.mark.parametrize(
    "statement,key",
    [
        ("两只 Type-C 接口", "usb_port"),
        ("USB-C 充电口两个", "usb_port"),
        ("USB-C 充电口有2个", "usb_port"),
        ("电池接口必须两个", "cell_port"),
        ("电池接口须装两个", "cell_port"),
        ("USB-C 充电口每板需两个", "usb_port"),
        ("USB-C 接口×2", "usb_port"),
        ("需要贰个 USB Type-C", "usb_port"),
        ("充电口两个", "usb_port"),
        ("USB-C接口数量为两个", "usb_port"),
        ("电池接口装两个", "cell_port"),
        ("锂电池连接器数量为2只", "cell_port"),
        ("电源开关×2", "power_switch"),
        ("总共 2 个开关", "power_switch"),
        ("TLC555 × 2", "TLC555"),
        ("充电芯片 TP4056 数量为 2 颗", "TP4056"),
        ("BCV47 x2", "BCV47"),
    ],
)
def test_accessories_are_not_counts_of_lamps_or_cells(statement, key):
    report = inspect_request(WISH + "。" + statement)
    assert report["items"][key]["expected"] == 2
    assert report["items"]["battery"]["source"] == "default"
    assert report["items"]["main_count"]["source"] == "default"
    assert any(p["key"] == key for p in report["problems"])


@pytest.mark.parametrize(
    "tail,expected",
    [
        ("壹节锂电池八颗主灯", {"main_count": 8, "battery": "1S"}),
        ("一枚充电指示灯八颗主灯", {"indicator_count": 1, "main_count": 8}),
        ("一枚充电指示灯一只电源开关", {"indicator_count": 1, "power_switch": 1}),
        ("壹颗TLC555一颗TP4056", {"TLC555": 1, "TP4056": 1}),
        ("电池接口需一个主灯要捌颗", {"cell_port": 1, "main_count": 8}),
        ("主灯八颗USB-C充电口一个", {"usb_port": 1, "main_count": 8}),
        ("一个USB-C充电口壹个电池接口", {"usb_port": 1, "cell_port": 1}),
        ("电源开关一个主灯八颗", {"power_switch": 1, "main_count": 8}),
        ("一颗TP4056 + 八颗主灯", {"TP4056": 1, "main_count": 8}),
        ("一颗TLC555 + 一枚充电指示灯", {"TLC555": 1, "indicator_count": 1}),
        ("TLC555×1，TP4056 x 1", {"TLC555": 1, "TP4056": 1}),
        ("BCV47 X 1", {"BCV47": 1}),
    ],
)
def test_ledger_entries_bind_independently(tail, expected):
    record = inspect_request(WISH + "。" + tail)
    assert not record["problems"]
    found = {k: v["expected"] for k, v in record["items"].items() if v["source"] == "explicit"}
    assert found == expected


@pytest.mark.parametrize("chip", ["TP4056", "TLC555", "BCV47"])
@pytest.mark.parametrize("count", ["两颗", "需两片", "需壹颗以上"])
def test_successive_quantity_and_noun_do_not_hide_a_second_chip(chip, count):
    record = inspect_request(WISH + f"。{chip}{count}主灯八颗")
    assert record["problems"]
    assert record["items"][chip]["source"] == "explicit"


@pytest.mark.parametrize("part", ["TLC555X1A", "TP4056X1X", "BCV47X1234", "TLC555X1.1"])
def test_part_suffix_cannot_imitate_a_one_piece_multiplier(part):
    assert inspect_request(WISH + "。" + part)["problems"]


@pytest.mark.parametrize(
    "tail",
    [
        "USB-C 有2根 CC 下拉电阻",
        "电池接口是 J2",
        "电池连接器用 J2",
        "USB-C 口的两个引脚",
        "开关旁有两个测试点",
        "每块板有1个开关和一颗主灯",
        "每板一节锂电，USB-C 接口一个",
        "R6 100k，主灯每块板一颗",
    ],
)
def test_board_or_port_is_not_the_quantity_of_an_adjacent_part(tail):
    record = inspect_request(WISH + "。" + tail)
    assert not record["problems"]
    assert record["items"]["battery"]["expected"] == "1S"
    assert record["items"]["main_count"]["expected"] == 1


def test_separate_cc_wiring_request_is_not_misread_as_a_port_count():
    report = inspect_request(WISH + "。USB-C 的 CC1 和 CC2 各用一个电阻")
    assert "usb_port" not in report["items"]
    assert not report["history"]
    assert not report["problems"]
    assert report["items"]["cc_paths"]["expected"] == 2


@pytest.mark.parametrize("strategy", ["terminals", "modules"])
def test_each_accessory_count_is_rechecked_in_the_actual_design(tmp_path, strategy):
    text = WISH + "。USB-C 充电口壹个，电池接口一个，电源开关×1。主灯每板壹颗。"
    result, calls = generate(tmp_path, text, strategy)
    assert result.ok and calls == 1, result.critic_report
    report = check_generation(tmp_path, text)
    assert report["passed"]
    rows = {row["key"]: row for row in report["requirement_check"]["rows"]}
    for key, ref in [("usb_port", "J1"), ("cell_port", "J2"), ("power_switch", "S1")]:
        row = rows[key]
        assert row["expected"] == row["actual"] == 1 and row["refs"] == [ref]
        assert set(row["proof"]) == {"logical", "schematic", "pcb", "bom"}
        assert all(x["value"] == 1 for x in row["proof"].values())


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
@pytest.mark.parametrize(
    "extra", ["主灯每块板捌顆", "锂电池每板贰节", "电池 2 cells", "USB-C 两个"]
)
def test_wrong_single_board_response_cannot_write(tmp_path, strategy, extra):
    result, calls = generate(tmp_path, WISH + "。" + extra, strategy)
    assert not result.ok and not native(tmp_path)
    assert calls == int(extra.startswith("主灯") and strategy == "modules")
    assert not result.provider_info["generation"]["adopted"]
