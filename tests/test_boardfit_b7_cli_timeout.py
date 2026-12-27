"""Preserve a timed-out offline validator's output without accepting partial data."""

import subprocess

import pytest

from eda_persona_layout.eda.cli_bridge import LcedaCliBridge


@pytest.mark.parametrize(
    "partial, expected",
    [
        (None, ""),
        ("图纸未校完", "图纸未校完"),
        ("片段".encode(), "片段"),
        (b"partial\xe4", "partial\ufffd"),
        ('{"ok":true}', '{"ok":true}'),
    ],
)
def test_validator_timeout_remains_a_failure(monkeypatch, partial, expected):
    def expired(cmd, *, timeout, **kwargs):
        raise subprocess.TimeoutExpired(cmd, timeout, output=partial)

    monkeypatch.setattr(subprocess, "run", expired)
    bridge = LcedaCliBridge(executable="test-only", dry_run=False)
    args = ["test-only", "format", "validate", "synthetic.epcb2"]
    result = bridge.run_command(args, timeout=7)
    assert result.command == args
    assert not result.ok and result.returncode == 124
    assert result.stdout == expected and "7s" in result.stderr
    assert result.parsed_json is None and not result.format_summary
