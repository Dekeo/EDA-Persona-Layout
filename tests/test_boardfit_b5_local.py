"""Offline-only driver. Test data and generated review folders live under tmp_path."""

import json
from pathlib import Path

import pytest


@pytest.fixture
def runner(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    import boardfit_b5_local as local

    monkeypatch.setattr(local, "ROOT", tmp_path)
    monkeypatch.setattr(local, "B5", tmp_path / "outputs" / "boardfit-b5")
    monkeypatch.setenv("EDA_PERSONA_OFFLINE_ONLY", "1")
    return local


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost", b"localhost"])
def test_loopback_only(runner, host):
    runner.network_guard("socket.connect", (None, (host, 8000)))
    runner.network_guard("socket.getaddrinfo", (host, 8000))
    runner.network_guard("socket.bind", (None, (host, 0)))


@pytest.mark.parametrize(
    "host",
    ["0.0.0.0", "::", "192.0.2.10", "example.invalid", "localhost.invalid", "127.0.0.1.invalid"],
)
def test_no_external_probe_even_for_a_failed_name(runner, host):
    for event in ("socket.bind", "socket.connect", "socket.sendto"):
        with pytest.raises(PermissionError):
            runner.network_guard(event, (None, (host, 0)))
    for event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"):
        with pytest.raises(PermissionError):
            runner.network_guard(event, (host,))


def test_protect_old_projects_inputs_and_sessions(runner, tmp_path):
    a = runner.output_folder(None)
    b = runner.output_folder(None)
    assert a != b and not a.exists() and not b.exists()
    for key in ("boardfit", "boardfit-b3", "boardfit-b4"):
        with pytest.raises(ValueError):
            runner.output_folder(tmp_path / "outputs" / key / "preview")
    source = tmp_path / "independent"
    source.mkdir()
    (source / "immutable.txt").write_text("do not change", "utf8")
    with pytest.raises(ValueError):
        runner.output_folder(source, workbench=True)
    with pytest.raises(ValueError):
        runner.output_folder(source / "inside", inputs=(source,))
    (source / "independent.eprj3").write_text("{}", "utf8")
    with pytest.raises(ValueError):
        runner.output_folder(source / "app", workbench=True)
    assert sorted(p.name for p in source.iterdir()) == ["immutable.txt", "independent.eprj3"]


def test_defaults_and_explicit_opt_ins(runner, tmp_path):
    core = runner.parse(["core"])
    full = runner.parse(["full"])
    assert not any((core.optics, core.browser, core.archive, core.validate))
    assert core.model == full.model == "mock"
    assert not full.optics
    assert not full.archive
    assert runner.parse(["workbench"]).survey is None
    with pytest.raises(ValueError, match="读图"):
        runner.generate(runner.parse(["full", "--optics"]))
    assert not list(tmp_path.iterdir())
    invalid = {
        "full": True,
        "model": False,
        "archive": True,
        "optics": False,
        "validate": True,
        "browser": False,
    }
    with pytest.raises(ValueError, match="本机参数"):
        runner.parameters(tmp_path, {**invalid, "model": "https"})
    output = runner.parameters(tmp_path, invalid)
    assert output["survey"] == tmp_path / "survey" and output["sweep"] and output["locks"]
    assert output["optics"] is None


def test_clean_core_reopen_and_refuse_to_overwrite(runner, tmp_path):
    home = tmp_path / "new"
    args = runner.parse(["core", "--out", str(home)])
    page = runner.generate(args)
    assert page.is_file()
    assert page.parent == home
    assert not (home / "survey").exists()
    assert not (home / "format").exists()
    assert not (home / "optics").exists()
    assert not (home / "browser").exists()
    result = runner.check(home)
    assert result["fixture_reviews"] == 3
    assert result["real_write_count"] == 0
    assert result["links"] == 3
    with pytest.raises(ValueError, match="新目录"):
        runner.generate(args)
    with pytest.raises(ValueError, match="未使用"):
        runner.check(home, archive=tmp_path)
    receipt = home / "run.json"
    saved = json.loads(receipt.read_bytes())
    saved["settings"]["full"] = "false"
    receipt.write_text(json.dumps(saved), "utf8")
    with pytest.raises(ValueError, match="本机参数"):
        runner.check(home)
