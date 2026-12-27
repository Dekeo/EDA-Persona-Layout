"""An explicitly supplied bridge may validate files, never start a session in offline mode."""

import subprocess
from types import SimpleNamespace

import pytest

from eda_persona_layout.cli import demo_design
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.persona import audit
from eda_persona_layout.persona.profile import get_builtin_profile
from eda_persona_layout.persona.schematic_restyler import SchematicRestyler, layout_project_copy


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_OFFLINE_ONLY", "1")
    return LcedaCliBridge("easyeda-pro.exe", dry_run=False)


@pytest.mark.parametrize(
    "action",
    [
        ["open", "--headless"],
        ["open", "--project", "test.eprj3"],
        ["invoke", "--session", "fixture"],
        ["mode", "switch", "--target", "offline"],
        ["session", "close", "--session", "fixture"],
        ["session", "create"],
    ],
)
@pytest.mark.parametrize("name", ["easyeda-pro.exe", "lceda-pro", "test-interpreter"])
def test_offline_mode_stops_editor_commands_before_spawn(monkeypatch, bridge, action, name):
    def forbidden(*args, **kwargs):
        pytest.fail("attempted to start an editor")

    monkeypatch.setattr(subprocess, "run", forbidden)
    bridge.executable = name
    result = bridge.run_command([name, *action])
    assert not result.ok and not result.dry_run and result.returncode
    assert "离线" in result.stderr and "只读" in result.stderr


def test_real_validator_command_identifies_executable_to_process_guards(monkeypatch, bridge):
    def run(cmd, *, executable=None, **kwargs):
        assert executable == cmd[0] == bridge.executable
        assert cmd[1:3] == ["format", "validate"]
        return SimpleNamespace(
            returncode=0, stdout='{"ok":true,"value":{"summary":{"error":0}}}', stderr=""
        )

    monkeypatch.setattr(subprocess, "run", run)
    assert bridge.validate_file_official("test.epcb2").ok


def test_explicit_validator_preserves_validation_and_uses_offline_connectivity(
    monkeypatch, bridge, tmp_path
):
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        assert cmd[1:3] == ["format", "validate"]
        return SimpleNamespace(
            returncode=0, stdout='{"ok":true,"value":{"summary":{"error":0}}}', stderr=""
        )

    def no_editor(*args, **kwargs):
        pytest.fail("a validator is not permission to open a document")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(audit, "_client", no_editor)
    profile = get_builtin_profile("compact_signal_flow")
    design = SchematicRestyler.apply(demo_design(), profile).design
    source = Eprj3IO.write(design, tmp_path / "source")
    output = layout_project_copy(source, tmp_path / "generated", bridge=bridge)
    assert output["audit"]["verification_source"] == "offline_sch_geometry"
    assert output["audit"]["passed"] and output["audit"]["pin_count"] > 0
    assert len(calls) == 1 and str(calls[0][-1]).endswith(".esch2")
    monkeypatch.setattr(audit, "discover_lceda_executable", lambda: bridge.executable)
    replay = audit.verify_restyle_independent(source, source)
    assert replay.verification_source == "offline_sch_geometry" and replay.passed


def test_do_not_bind_anonymous_nets_by_invoking_the_desktop(monkeypatch, tmp_path, bridge):
    def forbidden(*args):
        pytest.fail("unexpected editor netlist export")

    monkeypatch.setattr(audit, "_client", forbidden)
    anonymous = SimpleNamespace(anonymous={"anonymous_name"}, root=tmp_path)
    audit.bind_automatic_names(SimpleNamespace(_eprj3_source=anonymous), bridge, tmp_path)
