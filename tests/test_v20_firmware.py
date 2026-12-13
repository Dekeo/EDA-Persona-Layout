"""v0.20 executable acceptance, using only local snapshots and a staged compiler double."""

import json
import subprocess
from pathlib import Path

import pytest
from test_v10_routing_workspace_desktop import serving
from typer.testing import CliRunner

from eda_persona_layout.agents.topologies import breathing_light, controller, stm32_fixture
from eda_persona_layout.cli import app
from eda_persona_layout.core.models import NetConnection, PinDef
from eda_persona_layout.core.revision_meta import RevisionError, sha256
from eda_persona_layout.firmware import build
from eda_persona_layout.firmware.build import (
    Observation,
    build_firmware,
    discover_arm_gcc,
    inspect_build,
    record_observation,
)
from eda_persona_layout.firmware.generate import APP, generate_firmware
from eda_persona_layout.firmware.part_db import PINS
from eda_persona_layout.firmware.pinmap import resolve_pins
from eda_persona_layout.firmware.workflow import firmware_check
from eda_persona_layout.llm.store import ProviderStoreManager
from eda_persona_layout.placement.autorouter import RoutingResult


def endpoints(design):
    return {f"{r}.{p}": net.net_name for net in design.nets for r, p in net.nodes}


def save_snapshot(folder, design):
    (folder / "design_snapshot.json").write_bytes(design.model_dump_json().encode())


@pytest.fixture
def gcc(monkeypatch):
    state = {"version": "test gcc 1", "emit": {"elf", "map"}, "stages": []}

    def run(args, cwd=None):
        if "--version" in args:
            return subprocess.CompletedProcess(args, 0, state["version"])
        assert cwd and "-mcpu=cortex-m0" in args and "-mthumb" in args
        assert not list(cwd.glob("*.elf")) and not list(cwd.glob("*.map"))
        if "-c" in args:
            state["stages"].append(cwd)
            if "syntax error" in (cwd / APP).read_text("utf-8"):
                return subprocess.CompletedProcess(
                    args, 1, "user/app_main.c:2:7: error: invalid C\n"
                )
        else:
            for ext in state["emit"]:
                (cwd / ("firmware." + ext)).write_bytes(b"fresh")
        return subprocess.CompletedProcess(args, 0, "")

    monkeypatch.setattr(build, "_run", run)
    monkeypatch.setattr(build, "discover_arm_gcc", lambda: "arm-none-eabi-gcc")
    return state


def test_20_01_import_old_stm32_pinmap_and_provenance(tmp_path):
    design = stm32_fixture("old")
    save_snapshot(tmp_path, design)
    assert [p.pin_number for p in PINS] == list(range(1, 21))
    assert [p.port_pin for p in PINS] == [
        "BOOT0",
        "PF0",
        "PF1",
        "NRST",
        "VDDA",
        "PA0",
        "PA1",
        "PA2",
        "PA3",
        "PA4",
        "PA5",
        "PA6",
        "PA7",
        "PB1",
        "VSS",
        "VDD",
        "PA9",
        "PA10",
        "PA13",
        "PA14",
    ]
    assert all(p.package == "TSSOP-20" and p.doc_ref == "ST DS9773 Rev 5" for p in PINS)
    data = firmware_check(tmp_path, generate=True)
    pins = json.loads((tmp_path / "firmware/pinmap.json").read_bytes())
    assert data["pinmap"] == pins
    assert not pins["pcb_verified"] and not pins["can_deliver"] and pins["can_generate"]
    rows = {m["signal"]: m for m in pins["mappings"]}
    for net, number, port, function, af, peer in (
        ("SCL", "17", "PA9", "I2C1_SCL", "AF4", "J3.3"),
        ("SDA", "18", "PA10", "I2C1_SDA", "AF4", "J3.2"),
        ("TEST_OUT", "11", "PA5", "GPIO_OUT", None, "TP1.1"),
    ):
        row = rows[net]
        assert [
            row[k]
            for k in (
                "mcu_ref",
                "physical_pin",
                "port_pin",
                "function",
                "alternate_function",
                "peer_endpoints",
            )
        ] == ["U2", number, port, function, af, [peer]]
        assert "ST DS9773 Rev 5" in row["source"] and "Figure 9, Table 11" in row["source"]
        assert not af or "Table 12" in row["source"]
        assert row["confidence"] == "snapshot_only"
    design.nets.reverse()
    design.components.reverse()
    assert pins["pinmap_hash"] == resolve_pins(design, source_rev=7).pinmap_hash
    pads = endpoints(design)
    verified = resolve_pins(design, sch_pins=pads, pcb_pads=pads)
    assert verified.pcb_verified and verified.can_deliver
    assert all(m.confidence == "verified_datasheet" for m in verified.mappings)
    assert verified.pinmap_hash == pins["pinmap_hash"]
    assert not resolve_pins(design, sch_pins={}, pcb_pads={}).pcb_verified


def test_20_02_swapped_scl_sda_rejected_without_guessing():
    design = stm32_fixture("old")
    swap = {"SCL": "SDA", "SDA": "SCL"}
    for p in design.get_component("U2").pins:
        p.net = swap.get(p.net, p.net)
    for net in design.nets:
        if net.net_name in swap:
            net.nodes = [
                (r, ("18" if n == "17" else "17") if r == "U2" else n) for r, n in net.nodes
            ]
    report = resolve_pins(design)
    assert not report.can_generate
    assert [(e.endpoint, e.signals) for e in report.errors] == [
        ("U2.17", ["SDA"]),
        ("U2.18", ["SCL"]),
    ]
    assert all(e.code == "af_mismatch" and "I2C1_" in e.message for e in report.errors)
    assert {
        (m.signal, m.port_pin, m.alternate_function) for m in report.mappings if m.signal in swap
    } == {("SDA", "PA9", None), ("SCL", "PA10", None)}


def test_20_03_pa5_to_pa6_marks_old_build_stale_and_catches_sch_pcb_mismatch(tmp_path, gcc):
    before, after = stm32_fixture("old"), stm32_fixture("new")
    old, new = resolve_pins(before, source_rev=1), resolve_pins(after, source_rev=2)
    generate_firmware(old, tmp_path)
    assert build_firmware(old, tmp_path).compile_status == "passed"
    stale = inspect_build(new, tmp_path)
    assert stale.stale and stale.mapping_status == "stale" and not stale.artifacts
    assert stale.stale_reasons == ["TEST_OUT · U2.11 → U2.12 · PA5 → PA6"]
    assert not inspect_build(old, tmp_path).stale
    sch = endpoints(after)
    pcb = [
        {"ref": k.split(".")[0], "pin": k.split(".")[1], "net": n}
        for k, n in endpoints(before).items()
    ]
    report = resolve_pins(after, sch_pins=sch, pcb_pads=pcb)
    assert [(m.endpoint, m.sch_net, m.pcb_net) for m in report.pcb_mismatches] == [
        ("U2.11", None, "TEST_OUT"),
        ("U2.12", "TEST_OUT", None),
    ]
    assert report.pcb_sync_status == "mismatch" and not report.can_deliver
    with pytest.raises(ValueError):
        generate_firmware(report, tmp_path)
    before.get_component("Y1").name = "16MHz crystal"
    gcc["version"] = "test gcc 2"
    reasons = inspect_build(resolve_pins(before), tmp_path).stale_reasons
    assert any("时钟" in r for r in reasons) and any("test gcc 2" in r for r in reasons)


def assert_sources(folder):
    header = (folder / "generated/board_pins.h").read_text("ascii")
    init = (folder / "generated/board_init.c").read_text("ascii")
    assert "BOARD_TEST_OUT_PIN 6" in header and "PA5" not in header + init
    for key, pin in (("SCL", 9), ("SDA", 10)):
        assert f"BOARD_I2C1_{key}_PIN {pin}" in header and f"BOARD_I2C1_{key}_AF 4" in header
        assert f"BOARD_I2C1_{key}_AF <<" in init
    assert "GPIO_MODER(BOARD_TEST_OUT_PORT)" in init and "2u * BOARD_TEST_OUT_PIN" in init
    assert "GPIO_BSRR(BOARD_TEST_OUT_PORT)" in init and "BOARD_TEST_OUT_MASK" in init
    assert (
        init.index("RCC_AHBENR_GPIOAEN")
        < init.index("RCC_APB1ENR_I2C1EN")
        < init.index("GPIO_MODER")
        < init.index("I2C1_TIMINGR")
        < init.index("I2C1_CR1 |= I2C_PE")
    )
    assert "board_test_out_set(bool" in init and "board_i2c1_probe(uint8_t addr)" in init
    assert "probe(" not in (folder / APP).read_text("ascii")


def assert_artifacts(folder, result):
    assert result.exit_code == 0 and result.compile_status == "passed"
    for key in ("elf", "map", "log"):
        artifact = result.artifacts[key]
        content = (folder / artifact["path"]).read_bytes()
        assert content and sha256(content) == artifact["sha256"]


def test_20_04_generate_and_compile_minimal_firmware(tmp_path, gcc):
    pins = resolve_pins(stm32_fixture("new"), source_rev=2)
    generate_firmware(pins, tmp_path)
    assert_sources(tmp_path)
    result = build_firmware(pins, tmp_path)
    assert_artifacts(tmp_path, result)
    assert result.rev == 2 and result.pinmap_hash == pins.pinmap_hash
    assert json.loads((tmp_path / "build.json").read_bytes()) == result.model_dump(mode="json")
    assert inspect_build(pins, tmp_path) == result
    (tmp_path / "generated/board_init.c").write_text("/* old PA5 */", encoding="ascii")
    assert inspect_build(pins, tmp_path).stale
    assert build_firmware(pins, tmp_path).compile_status == "failed"
    (tmp_path / "build.json").write_bytes(b'{"compile_status":"passed"}')
    invalid = inspect_build(pins, tmp_path)
    assert invalid.stale and not invalid.artifacts and invalid.compile_status == "not_run"


def test_20_05_pin_conflict_swd_reserved_and_unknown_package_blocked(tmp_path):
    conflict = stm32_fixture("old")
    conflict.metadata["gpio_outputs"] = ["SCL", "XI"]
    problems = resolve_pins(conflict).errors
    assert any(e.endpoint == "U2.2" and "Y1" in e.message for e in problems)
    assert any(e.endpoint == "U2.17" and e.signals == ["I2C1_SCL", "GPIO_OUT"] for e in problems)
    for number, name, reason in (
        ("19", "PA13", "SWDIO"),
        ("20", "PA14", "SWCLK"),
        ("4", "NRST", "NRST"),
        ("16", "VDD", "VDD"),
        ("2", "PF0", "Y1"),
        ("3", "PF1", "Y1"),
        ("17", "PA9", None),
    ):
        design = controller(None)
        mcu = design.get_component("U2")
        original = next(p.net for p in mcu.pins if p.number == number)
        mcu.pins.append(PinDef(number=number, name=name, net="TEST_OUT"))
        design.nets.append(NetConnection(net_name="TEST_OUT", nodes=[("U2", number)]))
        report = resolve_pins(design)
        assert any(
            e.code == "pin_conflict" and set(e.signals) == {original, "TEST_OUT"}
            for e in report.errors
        )
        assert not reason or any(
            e.code == "reserved_pin" and reason in e.message for e in report.errors
        )
        assert not report.can_deliver
        with pytest.raises(ValueError):
            generate_firmware(report, tmp_path)
    design = stm32_fixture("old")
    mcu = design.get_component("U2")
    mcu.package = "LQFP-32"
    assert resolve_pins(design).errors[0].code == "unsupported_package"
    mcu.package = "TSSOP-20"
    mcu.name = "STM32F030F4P6X"
    unknown = resolve_pins(design)
    assert unknown.errors[0].code == "missing_part_db" and not unknown.mappings
    assert not (tmp_path / "generated").exists()


def test_20_06_user_source_preserved_and_deterministic_generation(tmp_path):
    report = resolve_pins(stm32_fixture("new"))
    generate_firmware(report, tmp_path)
    user = tmp_path / APP
    user.write_bytes(b"/* custom */\r\nvoid app_main(void) {}\r\n")
    style = tmp_path / "personal_style.json"
    style.write_bytes(b'{"unrelated":true}')
    before = sha256(user.read_bytes())

    def hashes():
        return {
            p.name: sha256(p.read_bytes())
            for p in [*(tmp_path / "generated").iterdir(), tmp_path / "pinmap.json"]
        }

    a = hashes()
    for _ in range(2):
        assert not generate_firmware(report, tmp_path)
        assert sha256(user.read_bytes()) == before and a == hashes()
    (tmp_path / "preferences.json").write_bytes(b'{"macro_prefix":"DEMO"}')
    generate_firmware(report, tmp_path)
    assert b"DEMO_TEST_OUT_PIN 6" in (tmp_path / "generated/board_pins.h").read_bytes()
    assert style.read_bytes() == b'{"unrelated":true}' and sha256(user.read_bytes()) == before


def test_20_07_missing_compiler_and_syntax_error_never_reuse_old_elf(tmp_path, gcc, monkeypatch):
    pins = resolve_pins(stm32_fixture("new"))
    generate_firmware(pins, tmp_path)
    assert_artifacts(tmp_path, build_firmware(pins, tmp_path))
    with monkeypatch.context() as patch:
        patch.setattr(build, "discover_arm_gcc", lambda: None)
        missing = build_firmware(pins, tmp_path)
        assert missing.compile_status == "not_run" and missing.exit_code is None
        assert "ARM_GCC_PATH" in missing.diagnostics[0].message
        assert set(missing.artifacts) == {"log"} and not list(tmp_path.rglob("*.elf"))
    assert_artifacts(tmp_path, build_firmware(pins, tmp_path))
    (tmp_path / APP).write_bytes(b"void app_main(void) {\n syntax error;\n}")
    failed = build_firmware(pins, tmp_path)
    assert failed.compile_status == "failed" and failed.exit_code == 1
    assert (failed.diagnostics[0].file, failed.diagnostics[0].line) == (APP, 2)
    assert set(failed.artifacts) == {"log"} and not list(tmp_path.rglob("*.elf"))
    (tmp_path / APP).write_bytes(b"void app_main(void) {}")
    gcc["emit"] = {"elf"}
    failed = build_firmware(pins, tmp_path)
    assert (
        failed.compile_status == "failed"
        and failed.exit_code == 0
        and "elf" not in failed.artifacts
    )
    assert len(set(gcc["stages"])) == 4


def test_20_08_compile_vs_bench_vs_hardware_status_separated(tmp_path, gcc):
    pins = resolve_pins(stm32_fixture("new"))
    generate_firmware(pins, tmp_path)
    result = build_firmware(pins, tmp_path)
    assert result.compile_status == "passed"
    assert result.bench_comm_status == result.hardware_run_status == "not_verified"
    obs = Observation(board_id="SAMPLE-02", address=0x42, ack=True, observation="测得应答")
    result = record_observation(pins, tmp_path, obs)
    assert result.bench_comm_status == "passed" and result.hardware_run_status == "not_verified"
    obs = obs.model_copy(update={"hardware_passed": False, "observation": "TP1 电平未变化"})
    result = record_observation(pins, tmp_path, obs)
    assert (
        result.compile_status == result.bench_comm_status == "passed"
        and result.hardware_run_status == "failed"
    )
    assert inspect_build(pins, tmp_path).observation == obs
    assert build_firmware(pins, tmp_path).observation is None


@pytest.mark.skipif(discover_arm_gcc() is None, reason="Arm GNU Toolchain unavailable")
def test_20_real_arm_gcc_and_real_c_error(tmp_path):
    report = resolve_pins(stm32_fixture("new"))
    generate_firmware(report, tmp_path)
    assert_sources(tmp_path)
    result = build_firmware(report, tmp_path)
    assert_artifacts(tmp_path, result)
    elf = tmp_path / result.artifacts["elf"]["path"]
    assert elf.read_bytes()[:4] == b"\x7fELF"
    mapping = (tmp_path / result.artifacts["map"]["path"]).read_bytes()
    assert b"board_test_out_set" in mapping and b"board_i2c1_probe" in mapping
    manifest = (tmp_path / "build.json").read_bytes()
    assert_artifacts(tmp_path, build_firmware(report, tmp_path))
    assert (tmp_path / "build.json").read_bytes() == manifest
    (tmp_path / APP).write_bytes(b"void app_main(void) {\n int invalid = ;\n}\n")
    failed = build_firmware(report, tmp_path)
    assert failed.compile_status == "failed" and failed.exit_code
    assert any(d.file == APP and d.line == 2 for d in failed.diagnostics)
    assert not elf.exists() and set(failed.artifacts) == {"log"}
    (tmp_path / APP).write_bytes(
        b"extern void missing(void);\nvoid app_main(void) {\n missing();\n}\n"
    )
    link_error = build_firmware(report, tmp_path)
    assert link_error.compile_status == "failed" and link_error.exit_code
    assert any(d.file == APP and d.line == 3 for d in link_error.diagnostics), (
        link_error.diagnostics
    )
    assert not elf.exists() and set(link_error.artifacts) == {"log"}


def test_cli_and_readback_files(tmp_path, gcc):
    save_snapshot(tmp_path, stm32_fixture("new"))
    out = tmp_path / "output"
    cmd = ["firmware-check", str(tmp_path), "--build", "--out", str(out)]
    result = CliRunner().invoke(app, cmd)
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["build"]["compile_status"] == "passed"
    assert_sources(out)
    for filename, rev in (("sch_pins.json", "new"), ("pcb_pads.json", "old")):
        (tmp_path / filename).write_text(
            json.dumps(endpoints(stm32_fixture(rev))), encoding="utf-8"
        )
    result = CliRunner().invoke(app, cmd)
    assert result.exit_code == 1
    data = json.loads(result.output)
    assert data["build"]["mapping_status"] == "conflict" and not data["build"]["artifacts"]
    assert data["pcb_sync_status"] == "mismatch" and not data["can_deliver"]
    assert len(gcc["stages"]) == 1


def test_firmware_api_revision_and_offline_demo(tmp_path, monkeypatch, gcc):
    # Keep the full session, snapshot, SVG and change-plan pipeline. The offline autorouter
    # does not supply independent pad evidence and is tested in its own suite.
    monkeypatch.setattr(
        "eda_persona_layout.agents.orchestrator.route_board",
        lambda *args, **kwargs: RoutingResult(),
    )
    monkeypatch.setenv("EDA_PERSONA_OFFLINE_ONLY", "1")
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "config"))
    with serving(
        output_root=tmp_path / "runs", manager=ProviderStoreManager(tmp_path / "providers.json")
    ) as client:

        def post(url, **params):
            response = client.post(url, json=params)
            assert response.is_success, response.text[:500]
            return response.json()

        run = post(
            "/api/wish",
            wish_text="STM32F030F4P6 最小系统，TEST_OUT 接 PA5，连接 TP1",
            model_mode="mock",
            include_enclosure=False,
            require_acceptance=True,
        )
        assert run["ok"], run.get("critic_report")
        folder = Path(run["output_dir"])
        url = "/api/runs/" + run["run_id"]
        fw = url + "/firmware"
        result = client.get(fw + "?rev=1").json()
        assert result["status"] == "supported" and result["previews"]["sch_preview"]
        assert not (folder / "firmware").exists()
        assert result["build"]["pins"]["TEST_OUT"] == ["U2.11", "PA5"]
        first = post(fw + "/generate", rev=1, build=True)
        assert first["source_changes"] and first["build"]["compile_status"] == "passed"
        assert not post(fw + "/generate", rev=1)["source_changes"]
        assert (
            json.loads((folder / "revision_meta.json").read_bytes())["checks"]["firmware"]["status"]
            == "passed"
        )
        assert client.get(url).json()["revisions"][0]["checks"]["firmware"] == first["check"]
        assert client.get(fw + "?rev=2").status_code == 404
        assert client.get(fw + "?rev=1&rev=2").status_code == 400
        for body in ({"rev": True}, {"build": "yes"}, {"out": "../other"}):
            assert client.post(fw + "/generate", json=body).status_code in {400, 404}
        instruction = "将 TEST_OUT 从 PA5 改接到 PA6"
        preview = post(
            url + "/change-plan/preview", instruction=instruction, include_enclosure=False
        )
        assert not preview["conflicts"]
        second = post(
            url + "/chat",
            message=instruction,
            change_plan=preview["plan"],
            base_rev=1,
            base_hash=preview["base_hash"],
            require_acceptance=True,
            include_enclosure=False,
        )
        assert second["ok"], second["critic_report"]
        assert second["plan_check"]["can_accept"], second["plan_check"]
        current = client.get(fw).json()
        assert (
            current["rev"] == 2 and current["build"]["stale"] and not current["build"]["artifacts"]
        )
        assert "PA5 → PA6" in current["build"]["stale_reasons"][0]
        assert "BOARD_TEST_OUT_PIN 6" in current["sources"]["board_pins.h"]
        assert not (folder / "rev_2/firmware").exists()
        new = post(fw + "/generate", rev=2, build=True)
        assert not new["build"]["stale"] and new["build"]["compile_status"] == "passed"
        assert new["pcb_sync_status"] == "not_verified" and not new["can_deliver"]
        assert_sources(folder / "rev_2/firmware")
        assert client.get(fw + "?rev=1").json()["build"] == first["build"]
        evidence = {
            "rev": 2,
            "pinmap_hash": new["pinmap"]["pinmap_hash"],
            "elf_sha256": new["build"]["artifacts"]["elf"]["sha256"],
            "evidence": {"board_id": "SAMPLE", "address": 66, "ack": False, "observation": "NACK"},
        }
        for field in ("pinmap_hash", "elf_sha256"):
            assert (
                client.post(fw + "/observation", json=evidence | {field: "0" * 64}).status_code
                == 400
            )
        assert client.get(fw).json()["build"]["observation"] is None
        recorded = post(fw + "/observation", **evidence)["build"]
        assert recorded["bench_comm_status"] == "failed"
        assert recorded["hardware_run_status"] == "not_verified"
        assert client.get(fw).json()["build"]["observation"]["board_id"] == "SAMPLE"
        assert client.get(fw + "?rev=1").json()["build"]["observation"] is None


def test_gpio_only_and_unrouted_pads(tmp_path):
    design = stm32_fixture("new")
    mcu = design.get_component("U2")
    for pin in mcu.pins:
        if pin.net in {"SCL", "SDA"}:
            pin.net = None
        if pin.name == "PB1":
            pin.net = "ENABLE"
    for net in design.nets:
        if net.net_name in {"SCL", "SDA"}:
            net.nodes = [node for node in net.nodes if node[0] != "U2"]
    design.nets.append(NetConnection(net_name="ENABLE", nodes=[("U2", "14")]))
    assert not resolve_pins(design).can_generate
    design.metadata["gpio_outputs"] = ["ENABLE"]
    design.metadata["routing"] = {"unrouted_pairs": [["TEST_OUT", "U2.12", "TP1.1"]]}
    report = resolve_pins(design, pcb_pads=endpoints(design))
    assert report.can_generate and report.pcb_verified and not report.can_deliver
    generate_firmware(report, tmp_path)
    header = (tmp_path / "generated/board_pins.h").read_text("ascii")
    source = (tmp_path / "generated/board_init.c").read_text("ascii")
    assert "BOARD_ENABLE_PORT GPIOB" in header and "BOARD_ENABLE_PIN 1" in header
    assert "RCC_AHBENR_GPIOBEN" in source and "I2C1" not in source
    mcu.pins[0].name = "PA8"
    assert any(e.code == "pin_name_mismatch" for e in resolve_pins(design).errors)


def test_unrelated_boards_and_unsafe_outputs(tmp_path, monkeypatch):
    for design, status in (
        (breathing_light(None), "not_applicable"),
        (controller(None, esp=True), "unsupported_mcu"),
    ):
        save_snapshot(tmp_path, design)
        result = firmware_check(tmp_path, generate=True)
        assert result["status"] == status and not result["sources"]
    save_snapshot(tmp_path, stm32_fixture("old"))
    protected = tmp_path / "untouched.txt"
    protected.write_bytes(b"user data")
    generated = tmp_path / "firmware/generated"
    generated.mkdir(parents=True)
    # Model a junction even on Windows accounts that cannot create filesystem links.
    orig = Path.resolve

    def redirect(path, *args, **kwargs):
        if path == generated / "board_pins.h":
            return protected
        return orig(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", redirect)
    with pytest.raises(RevisionError, match="重定向"):
        firmware_check(tmp_path, generate=True)
    assert protected.read_bytes() == b"user data"
