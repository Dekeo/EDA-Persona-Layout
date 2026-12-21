"""Connector evidence and write barriers. No catalogue, desktop or network required."""

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from eda_persona_layout.boardfit.b3_examples import B3_TEXT, _confirmed_fixture, make_original
from eda_persona_layout.boardfit.port_records import PortRecord, inspect_record
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.port_exchange import read_identity


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    return make_original(tmp_path_factory.mktemp("b4"))


def blocked(source, tmp_path, record):
    root = tmp_path / "no-candidate"
    studio = Studio(root)
    before = project_hash(source[0])
    proposal = studio.plan_replacement(
        studio.open_project(*source),
        B3_TEXT,
        ref="J1",
        old=_confirmed_fixture("original"),
        new=record,
        approve_scope=True,
    )
    assert not proposal["id"] and not studio._plans and not root.exists()
    assert project_hash(source[0]) == before
    result = proposal["replacement"]
    assert result["outcome"] == "blocked"
    return result, "\n".join(i["message"] for i in result["issues"])


def test_all_structural_features_are_counted_and_identified(source, tmp_path):
    new = _confirmed_fixture("direct")
    new.pattern.locators = ["P1 ⌀0.6", "P2 ⌀0.6"]
    new.pattern.shields = ["S1 GND", "S2 GND", "S3 CHASSIS"]
    new.pattern.slots = ["槽 A 0.6 × 1.2"]
    result, text = blocked(source, tmp_path, new)
    for key, label, reason in (
        ("locators", "定位孔", "钻孔"),
        ("shields", "屏蔽脚", "接地"),
        ("slots", "开槽", "铣槽"),
    ):
        items = getattr(new.pattern, key)
        assert f"{label} {len(items)}" in text and reason in text
        assert all(item in text for item in items)
        report = result["new"]["structure_checks"][key]
        assert report["count"] == len(items) and report["items"] == items
    assert all(i["kind"] == "blocked" for i in result["issues"])


def test_each_land_has_both_sides_even_for_duplicates_and_missing(source, tmp_path):
    new = _confirmed_fixture("shift")
    pins = new.pattern.pads
    pins[0].x += 0.075
    pins[0].y += 0.125
    pins[0].width = 0.5
    pins[0].height = 0.55
    pins[0].layer = 12
    pins[0].shape = "OVAL"
    pins[0].drill_mm = 0.45
    pins[1].number = "D9"
    pins.append(deepcopy(pins[0]))
    result, text = blocked(source, tmp_path, new)
    for term in (
        "期望",
        "实际",
        "A5",
        "B5",
        "D9",
        "钻孔",
        "0.45",
        "OVAL",
        "0.55",
        "重复",
        "缺失",
        "多出",
        "焊盘数量",
    ):
        assert term in text
    rows = result["pattern_checks"]["new"]
    mismatched = [row for row in rows if row["pin"] == "A5"]
    assert len(mismatched) == 2
    for row in mismatched:
        assert set(row["differences"]) == {
            "count",
            "x",
            "y",
            "width",
            "height",
            "layer",
            "shape",
            "drill_mm",
        }
        assert row["board_mm"]["x"] == pytest.approx(-2.9875)
        assert row["record"]["x"] == pytest.approx(-2.9125)
        assert row["record"]["drill_mm"] == 0.45
    assert next(row for row in rows if row["pin"] == "B5")["record"] is None
    assert next(row for row in rows if row["pin"] == "D9")["board_mm"] is None


def test_unknown_structures_are_not_zero_and_dual_unit_evidence_survives():
    new = _confirmed_fixture("shift")
    new.pattern.locators = None
    new.fields["mouth_width"].raw = "6.60 mm [0.260 in]"
    new.fields["mouth_width"].method = "cloud_vision"
    profile = inspect_record(PortRecord.decode(new.model_dump_json().encode()))
    assert profile["structure_checks"]["locators"]["count"] is None
    assert profile["structure_checks"]["slots"]["count"] == 0
    assert profile["mm"]["mouth_width"] == 6.60
    assert profile["rows"][0]["method"] == "cloud_vision"
    assert "定位孔资料缺失" in profile["issues"][0]["message"]


@pytest.fixture(scope="module")
def script():
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
        import boardfit_b4_real_ports

        return boardfit_b4_real_ports


@pytest.fixture(scope="module")
def replay(tmp_path_factory, script):
    def deny(*args, **kwargs):
        pytest.fail("offline replay cannot launch a client or request a catalogue")

    root = tmp_path_factory.mktemp("replay") / "b4"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("eda_persona_layout.boardfit.verification.discover_lceda_executable", deny)
        patch.setattr(script, "international", deny)
        report = script.replay(root)
    assert report == json.loads((root / "summary.json").read_bytes())
    original = Path(report["source"])
    assert project_hash(original) == report["before"] == report["after"]
    assert not report["library_receipts_checked"] and report["native"] == "not_run"
    with pytest.raises(FileExistsError):
        script.replay(root)
    return root, report


def test_r1_gct_pair_cannot_be_authorized_by_translating_the_origin(replay):
    root, _ = replay
    r1 = json.loads((root / "R1.json").read_bytes())
    assert not r1["compatible_real_exchange"] and r1["outcome"] == "blocked"
    pair = r1["pair"]
    assert not pair["rigid_translation_possible"]
    assert [len(x) for x in pair["independent_shields"]] == [4, 4]
    assert [len(x) for x in pair["plated_slots"]] == [4, 4]
    pins = pair["contact_differences"]
    assert len(pins) == 6 and pins[0]["pin"] == "B12"
    assert pins[0]["old"]["width"] == pytest.approx(1, abs=0.0001)
    assert pins[0]["new"]["width"] == pytest.approx(1.2, abs=0.0001)
    assert pins[0]["within_drawing_size_tolerance"] == [False, True]
    assert pins[1]["within_drawing_size_tolerance"] == [False, False]
    assert r1["project_probe"]["result"]["identity"]["PCB"]["value"] == "BF-610"
    assert r1["project_probe"]["plan_id"] is None


def test_isolated_positive_control_and_original_on_disk(replay):
    root, report = replay
    original = Path(report["source"])
    synthetic = json.loads((root / "synthetic.json").read_bytes())
    assert synthetic["synthetic"] and synthetic["copper_equal"]
    assert len(synthetic["unchanged_components"]) == 23 and len(synthetic["protected_nets"]) == 14
    assert synthetic["origin_after_mm"] == [4.45, 26.65] and synthetic["center_error_mm"] == 0
    assert all(row["status"] == "not_run" for row in synthetic["formats"])
    assert Path(synthetic["project"]) != original
    actual = Eprj3IO.read(synthetic["project"])
    prior = Eprj3IO.read(original)
    assert Eprj3IO.read_copper(prior) == Eprj3IO.read_copper(actual)
    for part in synthetic["unchanged_components"]:
        assert actual.get_component(part) == prior.get_component(part)
    assert all(
        r["manufacturer_part"] == r["value"] == "BF-612"
        for r in read_identity(actual, "J1").values()
    )
    assert all(r["value"] == "BF-610" for r in read_identity(prior, "J1").values())


def test_r2_each_real_pattern_gives_a_detailed_veto_and_no_project(replay):
    root, report = replay
    r2 = json.loads((root / "R2.json").read_bytes())
    for code, (shields, slots) in {
        "C3151650": (4, 4),
        "C5246813": (4, 4),
        "C709355": (4, 4),
        "C283540": (4, 4),
        "C53431226": (2, 0),
        "C3034192": (0, 6),
        "C3034190": (0, 1),
        "C3034188": (0, 0),
        "C2880644": (0, 1),
        "C2686967": (0, 1),
    }.items():
        sample = r2[code]
        assert sample["candidate"] is None and not sample["plan_id"]
        assert sample["before"] == sample["after"] == report["before"]
        assert sample["result"]["outcome"] == "blocked"
        checks = sample["result"]["new"]["structure_checks"]
        assert checks["shields"]["count"] == shields and checks["slots"]["count"] == slots
        assert checks["locators"]["count"] == (
            2 if code in {"C3034190", "C3034188", "C2880644", "C2686967"} else 0
        )
        reasons = [i for i in sample["result"]["issues"] if i.get("feature") == "slots"]
        assert len(reasons) == bool(slots)
        if slots:
            assert reasons[0]["kind"] == "blocked" and reasons[0]["count"] == slots
    kh = r2["C709355"]["result"]
    assert kh["new"]["record"]["model"] == "KH-TYPE-C-6P"
    assert kh["new"]["record"]["pattern"]["name"] == "TYPE-C-SMD_TYPE-C-31-M-16"
    rows = kh["pattern_checks"]["new"]
    assert len(rows) == 10
    assert rows[0]["pin"] == "B12" and rows[0]["record"]["x"] == pytest.approx(2.05, abs=0.0001)
    assert rows[0]["record"]["y"] == pytest.approx(2.75, abs=0.0002)
    assert rows[-1]["record"]["layer"] == 12
    assert rows[-1]["record"]["drill_mm"] == pytest.approx(0.5, abs=0.0001)
    assert "e68 / 1" in kh["new"]["structure_checks"]["slots"]["items"][-1]
    assert (
        len([r for r in r2["C283540"]["result"]["pattern_checks"]["new"] if r["pin"] == "0"]) == 4
    )


def test_hro_signal_identity_uses_symbol_names_without_renumbering(replay):
    root, summary = replay
    hro = json.loads((root / "R2.json").read_bytes())["C283540"]["result"]
    pins = summary["samples"]["C283540"]["pins"]
    assert [p[2] for p in pins if p[1] != "0"] == ["B12", "B9", "A5", "B5", "A9", "A12"]
    actual = hro["new"]["record"]["pattern"]["pads"]
    signals = {p["number"]: p["function"] for p in actual if p["number"] != "0"}
    assert signals == {"1": "GND", "2": "VBUS", "3": "CC1", "4": "CC2", "5": "VBUS", "6": "GND"}
    assert [p["function"] for p in actual if p["number"] == "0"] == ["SHIELD"] * 4


def test_matching_signal_pads_cannot_hide_multilayer_locator_circles(replay):
    root, _ = replay
    pair = json.loads((root / "R1.json").read_bytes())["same_six_contacts"]
    assert pair["equal"] and len(pair["pins"]) == 6
    assert pair["ear_spacing_mm"] == [15.1, 14.1]
    assert all(
        p["layer"] == 1 and p["shape"] == "RECT" and p["drill_mm"] is None
        for p in pair["pins"].values()
    )
    vetoes = json.loads((root / "R2.json").read_bytes())
    for code, ids in (("C3034190", ["e25", "e26"]), ("C3034188", ["e31", "e32"])):
        check = vetoes[code]["result"]
        features = check["new"]["structure_checks"]
        items = features["locators"]["items"]
        assert [item.split()[0] for item in items] == ids
        assert all("Ø1.2 mm" in item and "层 12 FILL" in item for item in items)
        msgs = [i["message"] for i in check["issues"] if i.get("feature") == "locators"]
        assert len(msgs) == 1 and all(item in msgs[0] for item in items)
    assert "e27 / e28 / e29" in pair["outline_cutouts"][0][0]
    assert not pair["outline_cutouts"][1]


def test_xkb_real_dual_units_and_single_poly_cutout(replay):
    root, _ = replay
    case = json.loads((root / "R2.json").read_bytes())["C2880644"]
    new = case["result"]["new"]
    assert new["mm"] == {
        "mouth_width": 8.34,
        "mouth_height": 2.56,
        "center_z": 1.68,
        "body_y": 18.50,
    }
    assert new["record"]["fields"]["center_z"]["raw"] == "1.68 [0.066]"
    assert not new["record"]["confirmed"]
    structures = new["structure_checks"]
    assert "e33" in structures["slots"]["items"][0]
    assert all("Ø1.6 mm" in s for s in structures["locators"]["items"])
    slot = case["drawing_review"]["dimensions"][-1]
    assert slot["drawing_mm"] == 10.90 and slot["library_mm"] == pytest.approx(10.933989)
    assert slot["within_tolerance"] and not case["candidate"]


def test_matching_signal_contacts_cannot_compensate_for_post_depth(replay):
    root, report = replay
    pair = json.loads((root / "R1.json").read_bytes())["same_contacts_different_post_depth"]
    assert pair["order"] == ["C2880644", "C2686967"]
    assert pair["equal_contacts"] and pair["mounts"][1] == "Laminated board"
    assert pair["absolute_difference_mm"] == pytest.approx((235.31 - 226.38) * 0.0254)
    new = json.loads((root / "R2.json").read_bytes())["C2686967"]
    assert new["before"] == new["after"] == report["before"]
    assert not new["candidate"] and new["result"]["outcome"] == "blocked"
    pattern = new["result"]["new"]["record"]["pattern"]
    assert pattern["mount"] == "mid-mount" and "e35" in pattern["slots"][0]
    assert all("Ø1.6 mm" in s for s in pattern["locators"])
    assert "GT-USB-7042A" in new["drawing_review"]["caveats"]
    assert new["drawing_review"]["dimensions"][-1]["library_mm"] == pytest.approx(10.90, abs=0.0001)


def test_library_drawing_conflicts_are_recorded_separately(replay):
    root, report = replay
    cases = json.loads((root / "R2.json").read_bytes())
    for code, row in cases.items():
        review = row["drawing_review"]
        assert review["source"] == report["drawings"][code] and review["dimensions"]
        assert review["contact_labels_match"] is (code != "C709355")
    kh = cases["C709355"]["drawing_review"]
    assert kh["drawing_contacts"][::4] == ["A1", "B4"]
    assert kh["library_contacts"][::4] == ["B12", "A9"]
    assert sum(r["at_limit_when_rounded_to_1um"] for r in kh["dimensions"]) == 4
    hro = cases["C283540"]["drawing_review"]
    widths = [r for r in hro["dimensions"] if r["dimension"].endswith("槽宽")]
    assert len(widths) == 4 and all(not w["within_tolerance"] for w in widths)
    assert widths[0]["drawing_mm"] == 0.5 and widths[0]["library_mm"] == pytest.approx(
        0.6, abs=1e-4
    )
    assert cases["C3034188"]["drawing_review"]["outside_tolerance"] == 0
    assert cases["C3034188"]["result"]["outcome"] == "blocked"


def test_r3_conditional_height_limit_and_real_shoulder_interference(replay):
    root, _ = replay
    r3 = json.loads((root / "R3.json").read_bytes())
    assert r3["status"] == "conditional" and r3["measured_original_shell"] is None
    assert r3["margins"]["left"]["nominal_mm"] == 1.83
    assert r3["margins"]["bottom"]["worst_mm"] == 2.095
    assert r3["margins"]["top"]["worst_mm"] == 2.335
    assert r3["sweep"]["clear"] and r3["sweep"]["travel_mm"] == 8.75
    assert r3["sweep"]["remaining_mm"] == pytest.approx(1.49572, abs=1e-5)
    assert r3["outer_shell_if_entering"]["remaining_mm"] == pytest.approx(0.979343, abs=1e-6)
    assert r3["margins"]["plug_bottom"]["nominal_mm"] == 2.48
    assert r3["margins"]["plug_bottom"]["worst_mm"] == 2.18
    assert r3["overmold_if_entering"]["nominal_intrusion_mm"] == 0.15
    assert r3["overmold_if_entering"]["partial_worst_intrusion_mm"] == 0.40
    assert r3["overmold_if_entering"]["side_mm"] == -0.175
    assert not r3["overmold_if_entering"]["full_max_width_fits"]
    assert [r["clear"] for r in r3["height_limit_sweep"]] == [True, True, False]
    assert r3["height_limit_sweep"][1]["remaining_mm"] == 0
    thin, trial = r3["board_sensitivity"]
    assert (thin["thickness_mm"], thin["z_error_mm"]) == (1.0, -0.72)
    assert thin["tip_remaining_mm"] == pytest.approx(1.12540145)
    assert trial["tip_remaining_mm"] == r3["sweep"]["remaining_mm"]
    assert trial["stake_projection_mm"]["C3151650"] == [-1.01, -0.19]
    assert trial["stake_projection_mm"]["C5246813"] == [-0.11, 0.71]
    assert len(r3["pending"]) >= 4


def test_reject_disguised_client_and_wrong_official_error_count(tmp_path, script, monkeypatch):
    monkeypatch.setattr(script, "discover_lceda_executable", lambda edition: "lceda-pro.exe")
    with pytest.raises(ValueError, match="国际版"):
        script.international()
    monkeypatch.setattr(script, "discover_lceda_executable", lambda edition: "easyeda-pro.exe")
    path = tmp_path / "example.epcb2"
    path.write_bytes(b"fixture")
    body = {"ok": True, "value": {"ok": True, "input": {"path": str(path)}, "summary": {}}}

    def run(command, **kwargs):
        assert command == ["easyeda-pro.exe", "format", "validate", "--file", str(path)]
        return SimpleNamespace(stdout=json.dumps(body).encode(), stderr=b"", returncode=0)

    monkeypatch.setattr(script.subprocess, "run", run)
    for index, count in enumerate([None, "0", False, 1, 0]):
        body["value"]["summary"]["error"] = count
        receipt = tmp_path / str(index)
        if index == 4:
            assert script.validate_tree(tmp_path, receipt)["passed"]
        else:
            with pytest.raises(ValueError, match="格式校验"):
                script.validate_tree(tmp_path, receipt)
        assert json.loads((receipt / "0000-example.epcb2.json").read_bytes()) == body


def test_replay_checks_raw_geometry_and_rejects_drift(script):
    # A miniature stream checks the receipt parser independently of the real library.
    device = {
        "footprintUuid": "abc",
        "symbolUuid": "sym",
        "libraryUuid": "lib",
        "otherProperty": {
            "Supplier Part": "sample",
            "Connector Type": "Type-C",
            "Number of Contacts": "6P",
            "Gender": "Female",
            "Manufacturer": "fixture",
            "Manufacturer Part": "fixture",
            "Mounting Type": "fixture",
            "Datasheet": "fixture",
        },
    }
    meta = {"uuid": "abc", "libraryUuid": "lib", "name": "fixture"}
    body = {
        "layerId": 1,
        "num": "A5",
        "centerX": 4,
        "centerY": -2,
        "padAngle": 0,
        "hole": None,
        "defaultPad": {"width": 2, "height": 3, "padType": "RECT"},
    }
    stream = (
        '{"type":"DOCHEAD"}||{"docType":"FOOTPRINT","uuid":"abc"}|\n'
        '{"type":"PAD","id":"t"}|||\n'
        '{"type":"PAD","id":"e1"}||' + json.dumps(body) + "|"
    )
    pad = {
        "padId": "e1",
        "padNumber": "A5",
        "x": 4,
        "y": -2,
        "rotation": 0,
        "shape": "RECT",
        "width": 2,
        "height": 3,
        "layerIds": [1],
    }
    land = {"geometry": {"uuid": "abc", "pads": [pad]}, "source": stream}
    pin = {"pinId": "p", "pinNumber": "A5", "pinName": "CC1"}
    symbol = {
        "geometry": {"uuid": "sym", "pins": [pin]},
        "source": (
            '{"type":"DOCHEAD"}||{"docType":"SYMBOL","uuid":"sym"}|\n'
            '{"type":"PIN","id":"p"}||{"x":0}|\n'
            '{"type":"ATTR","id":"a"}||{"parentId":"p","key":"Pin Name","value":"CC1"}|\n'
            '{"type":"ATTR","id":"b"}||{"parentId":"p","key":"Pin Number","value":"A5"}|'
        ),
    }
    row = script.library_row("sample", device, meta, land, symbol)
    assert row["pads_mil"][0][2:4] == [4, -2] and row["pins"] == [["p", "A5", "CC1"]]
    pin["pinName"] = "CC2"
    with pytest.raises(ValueError, match="引脚名称"):
        script.library_row("sample", device, meta, land, symbol)
    pin["pinName"] = "CC1"
    pad["y"] = 2
    with pytest.raises(ValueError, match="API 几何"):
        script.library_row("sample", device, meta, land, symbol)
    pad["y"] = -2
    land["source"] = stream + '\n{"type":"FILL","id":"e9"}||{"layerId":12,"path":["CIRCLE",1,2,3]}|'
    with pytest.raises(ValueError, match="e9.*FILL.*12"):
        script.library_row("sample", device, meta, land, symbol)
    land["source"] = stream
    land["source"] += '\n{"type":"HOLE","id":"z"}||{}|'
    with pytest.raises(ValueError, match="独立孔"):
        script.library_row("sample", device, meta, land, symbol)


def test_lookup_offline_guard_and_session_ownership(script, monkeypatch, tmp_path):
    def forbidden():
        pytest.fail("offline guard must run before probing a client")

    monkeypatch.setattr(script, "international", forbidden)
    monkeypatch.setenv("EDA_PERSONA_OFFLINE_ONLY", "1")
    with pytest.raises(ValueError, match="离线"):
        script.capture_library(tmp_path / "forbidden")
    assert not (tmp_path / "forbidden").exists()
    monkeypatch.delenv("EDA_PERSONA_OFFLINE_ONLY")
    monkeypatch.setattr(script, "international", lambda: "easyeda-pro.exe")
    other = {
        "sessionId": "user",
        "path": None,
        "headless": True,
        "origin": "cli",
        "status": "alive",
    }
    state = [other]
    closed = []

    def command(argv, **kwargs):
        cmd = argv[1:3]
        if cmd == ["mode", "query"]:
            data = {"mode": "HALF_OFFLINE"}
        elif cmd == ["session", "list"]:
            data = state
        elif cmd == ["open", "--headless"]:
            data = dict(other, sessionId="ours")
            state.append(data)
        elif cmd == ["session", "close"]:
            closed.append(argv[4])
            state.pop()
            data = {"status": "closed"}
        else:
            assert cmd == ["invoke", "--session"] and argv[3] == "ours"
            raise ValueError("test failure")
        return SimpleNamespace(
            stdout=json.dumps({"ok": True, "value": data}).encode(), returncode=0
        )

    monkeypatch.setattr(script.subprocess, "run", command)
    with pytest.raises(ValueError, match="test failure"):
        script.capture_library(tmp_path / "failure")
    assert closed == ["ours"] and state == [other]
