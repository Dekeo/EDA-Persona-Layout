"""Nominal values must keep their dimension and original spelling across the workflow."""

from copy import deepcopy

import pytest

from eda_persona_layout.agents.normalization import normalize_plan
from eda_persona_layout.agents.schemas import ArchitecturePlan
from eda_persona_layout.boardfit.panel import template
from eda_persona_layout.core.passives import passive_si, passive_value
from eda_persona_layout.critic.breathing import requests_breathing, review_breathing
from eda_persona_layout.critic.critic import DesignCritic
from eda_persona_layout.critic.electrical_audit import run_electrical_audit
from eda_persona_layout.eda.eprj3 import Eprj3IO, _parts
from eda_persona_layout.eda.eprj3_stream import (
    _Editor,
    parse_document_blocks,
    serialize_document_blocks,
)
from eda_persona_layout.eda.lcsc_resolver import (
    _suggested_lcsc_id,
    search_terms,
    select_candidate,
)


@pytest.fixture(scope="module")
def clean():
    return template("single")


@pytest.mark.parametrize(
    "brief",
    [
        "ＴＬＣ５５５ 锂电呼吸灯，ＵＳＢ－Ｃ 充电",
        "ＴＹＰＥ－Ｃ 给锂电池充电，５５５ 让发光管渐亮渐暗",
        "ＴＬＣ５５５，Ｌｉ－Ｉｏｎ ｃｈａｒｇｅ ＵＳＢ－Ｃ ｂｒｅａｔｈｉｎｇ ＬＥＤ",
    ],
)
def test_full_width_briefs_keep_the_same_functional_obligation(brief):
    assert requests_breathing(brief)
    assert not requests_breathing(brief.replace("５５５", "３３３"))


INVALID = [
    ("R1", "5.Ω1k"),
    ("R1", "5.1kΩΩ"),
    ("R1", "5.1kΩ.0"),
    ("R1", "5.1kF"),
    ("R1", "5100H"),
    ("R1", "5.1kk"),
    ("R1", "5.kΩ"),
    ("R1", ".51kΩ"),
    ("R1", "-5.1k"),
    ("R1", "5.1k / 10k"),
    ("R1", "5.1 kΩ\r\ncmd"),
    ("R1", "5.1kΩ\n"),
    ("R1", "NaN"),
    ("R1", "inf"),
    ("R1", "1e3000"),
    ("R1", "0"),
    ("R1", " "),
    ("C2", "10uFΩ"),
    ("C2", "10uFF"),
    ("C2", "10µFµF"),
    ("C2", "10μH"),
    ("C2", "10µΩ"),
    ("C2", "10u"),
    ("C2", "10"),
    ("C2", "10.uF"),
    ("C2", "10.0.0uF"),
    ("C2", "10µF!"),
    ("C2", "Infinity"),
    ("C2", "0µF"),
]


@pytest.mark.parametrize("ref,value", INVALID)
def test_reject_before_model_defaults_or_name_recovery(clean, ref, value):
    raw = clean.model_dump(mode="json")
    part = next(c for c in raw["components"] if c["designator"] == ref)
    part["name"] += " " + part["value"]  # Do not fall back to the old correct label.
    part["value"] = value
    before = deepcopy(raw)
    with pytest.raises(ValueError) as exc:
        normalize_plan(raw)
    assert ref in str(exc.value) and repr(value) in str(exc.value)
    assert raw == before
    with pytest.raises(ValueError, match=ref):
        ArchitecturePlan.model_validate(raw)


@pytest.mark.parametrize("value", [None, False, 0, 5100, float("inf"), float("nan")])
def test_falsey_or_non_string_values_cannot_trigger_name_recovery(clean, value):
    raw = clean.model_dump(mode="json")
    part = next(c for c in raw["components"] if c["designator"] == "R1")
    part.update(name="Resistor 5.1k", value=value)
    with pytest.raises(ValueError, match="R1"):
        normalize_plan(raw)


@pytest.mark.parametrize("ref,value", INVALID)
def test_invalid_values_are_located_on_the_actual_graph_and_never_written(
    clean, tmp_path, ref, value
):
    board = clean.model_copy(deep=True)
    board.get_component(ref).value = value
    graph = review_breathing(board)
    assert not graph["passed"]
    assert any(ref in row["function"] and repr(value) in row["function"] for row in graph["errors"])
    findings = run_electrical_audit(board)
    finding = next(r for r in findings if r.code == "E10_INVALID_VALUE")
    assert finding.designators == [ref] and repr(value) in finding.message
    assert not finding.auto_fixable
    assert (ref, "1") in finding.terminals
    report = DesignCritic.audit(board)
    assert not report.passed and ref in report.findings_by_designator
    assert any(ref in problem for problem in board.validate_integrity())
    with pytest.raises(ValueError, match=ref):
        Eprj3IO.write(board, tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "ref,kind,value,si",
    [
        ("R1", "resistor", "5.1k", 5100),
        ("R1", "resistor", "5.1kΩ", 5100),
        ("R1", "resistor", "5.1 KΩ", 5100),
        ("R1", "resistor", "5.10 kΩ", 5100),
        ("R1", "resistor", "5100", 5100),
        ("R1", "resistor", "5100R", 5100),
        ("R1", "resistor", "5100 Ohms", 5100),
        ("C2", "capacitor", "10uF", 1e-5),
        ("C2", "capacitor", "10µF", 1e-5),
        ("C2", "capacitor", "10 μF", 1e-5),
        ("C2", "capacitor", "10000nF", 1e-5),
        ("C2", "capacitor", "0.010mF", 1e-5),
    ],
)
def test_dimensionally_equivalent_nominals_survive_literal_round_trip(
    clean, tmp_path, ref, kind, value, si
):
    raw = clean.model_dump(mode="json")
    part = next(c for c in raw["components"] if c["designator"] == ref)
    part["value"] = value
    board = ArchitecturePlan.model_validate(normalize_plan(raw)).to_design()
    assert passive_si(kind, value) == si
    assert board.get_component(ref).value == value
    assert review_breathing(board)["passed"]
    assert DesignCritic.audit(board, require_breathing=True).passed
    root = Eprj3IO.write(board, tmp_path)
    for read in (Eprj3IO.read, Eprj3IO.read_schematic):
        copy = read(root)
        assert copy.get_component(ref).value == value
        assert not copy.validate_integrity()
    assert review_breathing(Eprj3IO.read(root))["values"][ref] == value


@pytest.mark.parametrize(
    "ref,value",
    [
        ("R1", "5.1MΩ"),
        ("R1", "5.1mΩ"),
        ("R1", "5.10000000000000000000001kΩ"),
        ("R4", "1Ω"),
        ("C2", "10nF"),
    ],
)
def test_supported_dimension_is_not_permission_to_round_or_change_the_magnitude(clean, ref, value):
    board = clean.model_copy(deep=True)
    board.get_component(ref).value = value
    assert not board.validate_integrity()
    result = review_breathing(board)
    assert not result["passed"]
    assert ref in str(result["errors"]) and value in str(result["errors"])


@pytest.mark.parametrize(
    "kind,name",
    [
        ("resistor", "Resistor 5.Ω1k"),
        ("resistor", "Resistor 5.1kΩΩ"),
        ("resistor", "Resistor 5..1k"),
        ("resistor", "Resistor -5.1k"),
        ("capacitor", "Capacitor 10uFΩ"),
        ("capacitor", "Capacitor 10uF.0"),
    ],
)
def test_free_text_cannot_salvage_a_partial_invalid_value(kind, name):
    assert passive_value(kind, name) == ""


def _catalogue(part, value):
    return {
        "uuid": "device",
        "symbol": {"uuid": "symbol"},
        "footprint": {"uuid": "footprint", "title": part.package},
        "displayTitle": part.name,
        "pins": [{"pinNumber": p.number, "pinName": p.name} for p in part.pins],
        "attributes": {"Supplier Part": "C12345", "Value": value, "Voltage Rating": "16V"},
    }


@pytest.mark.parametrize(
    "ref,bad",
    [("R1", "5.Ω1k"), ("R1", "5.1kΩΩ"), ("R1", "5.1kF"), ("C2", "10uFΩ"), ("C2", "10uΩ")],
)
def test_catalogue_request_and_response_keep_units_even_for_exact_ids(clean, ref, bad):
    part = clean.get_component(ref).model_copy(deep=True)
    part.name += " " + part.value
    part.lcsc_part = "C12345"
    good = _catalogue(part, part.value)
    assert select_candidate(part, [good], "project", "project-library", exact=True)
    assert not select_candidate(
        part, [_catalogue(part, bad)], "project", "project-library", exact=True
    )
    part.value = bad
    assert not search_terms(part)
    assert not _suggested_lcsc_id(part)
    assert not select_candidate(part, [good], "project", "project-library", exact=True)


@pytest.mark.parametrize("document", ["PCB", "SCH_PAGE"])
def test_readback_rejects_malformed_native_values_even_when_the_other_drawing_is_clean(
    clean, tmp_path, document
):
    root = Eprj3IO.write(clean, tmp_path)
    path = next(root.rglob("*.epcb2" if document == "PCB" else "*.esch2"))
    blocks = parse_document_blocks(path.read_text(encoding="utf8"))
    page = blocks[-1]
    assert page.doc_type == document
    parent = next(
        a["parentId"]
        for _, a in page.active("ATTR")
        if a["key"] == "Designator" and a["value"] == "C2"
    )
    if document == "PCB":
        target = dict(page.active("COMPONENT"))[parent]["attrs"]
        target["Value"] = "10uFΩ"
        read = Eprj3IO.read
    else:
        target = next(
            a for _, a in page.active("ATTR") if a["parentId"] == parent and a["key"] == "Value"
        )
        target["value"] = "10uFΩ"
        read = Eprj3IO.read_schematic
    path.write_text(serialize_document_blocks(blocks), encoding="utf8")
    copy = read(root)
    assert any("C2" in error and "10uFΩ" in error for error in copy.validate_integrity())


@pytest.mark.parametrize(
    "document, fault, bad",
    [
        ("PCB", "primary", 0),
        ("PCB", "primary", False),
        ("PCB", "primary", None),
        ("PCB", "primary", ""),
        ("PCB", "secondary", "5.Ω1k"),
        ("PCB", "masked", "5.1kΩΩ"),
        ("SCH_PAGE", "primary", "5.1kF"),
        ("SCH_PAGE", "primary", "10kΩ"),
        ("SCH_PAGE", "primary", 0),
        ("SCH_PAGE", "masked", "5.1kΩΩ"),
        ("PCB", "device", "5.1kF"),
        ("SCH_PAGE", "device", "5.1kF"),
    ],
)
def test_readback_does_not_replace_an_explicit_wrong_value_with_a_clean_copy(
    clean, tmp_path, document, fault, bad
):
    root = Eprj3IO.write(clean, tmp_path)
    assert Eprj3IO.validate(root).is_valid
    path = next(root.rglob("*.epcb2" if document == "PCB" else "*.esch2"))
    blocks = parse_document_blocks(path.read_text(encoding="utf8"))
    main = blocks[-1]
    uid, body, attrs = next(row for row in _parts(main) if row[2].get("Designator") == "R1")
    good = attrs["Value"]
    if fault == "device":
        device = next(b for b in blocks if b.uuid == attrs["Device"])
        next(device.active("META"))[1]["attributes"]["Value"] = bad
    elif fault == "secondary":
        for value in (bad, good):
            _Editor(main).add("ATTR", {"key": "Value", "value": value, "parentId": uid})
    elif fault == "masked":
        body["attrs"]["Value"] = bad
        if document == "PCB":
            _Editor(main).add("ATTR", {"key": "Value", "value": good, "parentId": uid})
    elif document == "PCB":
        body["attrs"]["Value"] = bad
    else:
        for _, row in main.active("ATTR"):
            if row.get("parentId") == uid and row.get("key") == "Value":
                row["value"] = bad
    original = serialize_document_blocks(blocks)
    path.write_text(original, encoding="utf8")
    result = Eprj3IO.validate(root)
    assert not result.is_valid
    assert any("R1" in error and repr(bad) in error for error in result.errors)
    assert path.read_text(encoding="utf8") == original


@pytest.mark.parametrize("document", ["PCB", "SCH_PAGE"])
@pytest.mark.parametrize("fault", ["missing", "masked", "equivalent"])
def test_functional_graph_includes_nominals_from_both_active_drawings(
    clean, tmp_path, document, fault
):
    root = Eprj3IO.write(clean, tmp_path)
    path = next(root.rglob("*.epcb2" if document == "PCB" else "*.esch2"))
    blocks = parse_document_blocks(path.read_text(encoding="utf8"))
    main = blocks[-1]
    uid, body, attrs = next(row for row in _parts(main) if row[2].get("Designator") == "R1")
    value = attrs["Value"]
    if fault == "masked":
        body["attrs"]["Value"] = "5.Ω1k"
        if document == "PCB":
            _Editor(main).add("ATTR", {"key": "Value", "value": value, "parentId": uid})
    else:
        body["attrs"].pop("Value", None)
        _Editor(main).remove(
            lambda kind, _, row: (
                kind == "ATTR" and row.get("parentId") == uid and row.get("key") == "Value"
            )
        )
        if fault == "equivalent":
            _Editor(main).add("ATTR", {"key": "Value", "value": "5100 Ω", "parentId": uid})
    encoded = serialize_document_blocks(blocks).encode()
    path.write_bytes(encoded)
    board = Eprj3IO.read(root)
    review = review_breathing(board)
    if fault == "equivalent":
        assert Eprj3IO.validate_loaded(board).is_valid
        assert review["passed"]
    else:
        assert not review["passed"]
        error = next(row for row in review["errors"] if "R1.1" in row["terminals"])
        assert document in error["function"]
        assert ("5.Ω1k" if fault == "masked" else "缺少") in error["function"]
        with pytest.raises(ValueError, match="R1"):
            Eprj3IO.write(board, tmp_path / "revision")
        assert not (tmp_path / "revision").exists()
    assert path.read_bytes() == encoded
