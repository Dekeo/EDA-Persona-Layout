"""Reject stale screenshots, edited check logs and unearned official passes."""

import json
from pathlib import Path

import pytest

from eda_persona_layout.boardfit.store import file_hash


@pytest.fixture
def report_modules(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import boardfit_evidence
    import boardfit_round

    return boardfit_evidence, boardfit_round


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf8")
    return file_hash(path)


def test_rehearsal_checks_every_group_and_generator(tmp_path, report_modules):
    _, module = report_modules
    proof = {
        "phase": "passed",
        "source": "here",
        "model": None,
        "generators": module.generators(),
        "steps": {},
    }
    for group in [*module.GROUPS, "report", "offline"]:
        row = {
            "return_code": 0,
            "log_digest": write(tmp_path / f"logs/{group}.txt", "exit 0, 1 s"),
        }
        if group in module.GROUPS:
            write(tmp_path / group / "result.json", {"id": group})
            row["evidence"] = module.group_digest(tmp_path / group)
        proof["steps"][group] = row
    proof["offline_digest"] = write(
        tmp_path / "logs/offline.json",
        {"passed": True, "offline": True, "errors": [], "network": []},
    )
    record = tmp_path / "round.json"
    write(record, proof)
    assert module.verify_round(tmp_path, "here", final=True) == proof
    with pytest.raises(ValueError, match="已变更"):
        module.verify_round(tmp_path, "changed", final=True)
    write(tmp_path / "browser/screenshots/extra.png", "not from this run")
    with pytest.raises(ValueError, match="截图"):
        module.verify_round(tmp_path, "here", final=True)
    proof["steps"].pop("browser")
    write(record, proof)
    with pytest.raises(ValueError, match="步骤"):
        module.verify_round(tmp_path, "here", final=True)


def test_offline_snapshot_distinguishes_new_work_and_damage(tmp_path, report_modules, monkeypatch):
    import boardfit_integrity
    from boardfit_report import publish

    _, module = report_modules
    monkeypatch.setattr(boardfit_integrity, "footprint", lambda: "here")
    run = tmp_path / "round-one"
    proof = {
        "phase": "passed",
        "source": "here",
        "model": None,
        "generators": module.generators(),
        "steps": {},
    }
    for group in [*module.GROUPS, "report", "offline"]:
        row = {
            "return_code": 0,
            "log_digest": write(run / f"logs/{group}.txt", "exit 0"),
        }
        if group in module.GROUPS:
            write(run / group / "result.json", {"id": group})
            row["evidence"] = module.group_digest(run / group)
        proof["steps"][group] = row
    offline = {"passed": True, "offline": True, "errors": [], "network": []}
    proof["offline_digest"] = write(run / "logs/offline.json", offline)
    write(run / "round.json", proof)
    data = {
        "hash": "here",
        "cases": {},
        "prefix": "round-one/",
        "round": proof,
        "checks": {},
        "attachments": {"proof.txt": write(tmp_path / "proof.txt", "accepted")},
    }
    publish(tmp_path, data)
    home = tmp_path / "验收入口.html"
    write(tmp_path / "logs/offline.json", {**offline, "entry_sha256": file_hash(home)})
    write(tmp_path / "new/unrelated.epcb2", "new trial")
    check = boardfit_integrity.check
    assert check(tmp_path)["files"] == len(module.GROUPS)
    for path, message in [
        (run / "examples/result.json", "工程或截图已变更"),
        (next(tmp_path.glob("assets/*/report.css")), "样式"),
        (tmp_path / "proof.txt", "文件摘要"),
        (home, "首页"),
    ]:
        original = path.read_bytes()
        path.write_bytes(b"!" + original[1:])
        with pytest.raises(ValueError, match=message):
            check(tmp_path)
        path.write_bytes(original)
    (tmp_path / "proof.txt").unlink()
    with pytest.raises(ValueError, match="缺少 proof.txt"):
        check(tmp_path)


def test_standalone_update_preserves_original_browser_proof(tmp_path, report_modules, monkeypatch):
    import boardfit_integrity
    from boardfit_report import publish

    _, module = report_modules
    monkeypatch.setattr(boardfit_integrity, "footprint", lambda: "here")
    run = {
        "phase": "render",
        "source": "here",
        "model": None,
        "generators": module.generators(),
        "steps": {},
    }
    for name in module.GROUPS:
        write(tmp_path / name / "file", name)
        run["steps"][name] = {
            "return_code": 0,
            "log_digest": write(tmp_path / "logs" / (name + ".txt"), name),
            "evidence": module.group_digest(tmp_path / name),
        }
    data = {"hash": "here", "prefix": "", "round": run, "cases": {}}
    publish(tmp_path, data)
    home = tmp_path / "验收入口.html"
    initial = file_hash(home)
    offline = {"passed": True, "offline": True, "errors": [], "network": []}
    run["offline_digest"] = write(
        tmp_path / "logs/offline.json", {**offline, "entry_sha256": initial}
    )
    for name in ("report", "offline"):
        run["steps"][name] = {
            "return_code": 0,
            "log_digest": write(tmp_path / "logs" / (name + ".txt"), name),
        }
    run["phase"] = "passed"
    write(tmp_path / "round.json", run)
    expected = boardfit_integrity.check(tmp_path)
    publish(tmp_path, data)
    assert file_hash(home) != initial
    assert file_hash(tmp_path / "验收-独立彩排.html") == initial
    with pytest.raises(ValueError, match="首页"):
        boardfit_integrity.check(tmp_path)
    write(tmp_path / "logs/offline-merged.json", {**offline, "entry_sha256": file_hash(home)})
    assert boardfit_integrity.check(tmp_path) == expected
    write(tmp_path / "验收-独立彩排.html", "changed")
    with pytest.raises(ValueError, match="首页"):
        boardfit_integrity.check(tmp_path)


def test_verifier_recounts_logs_checks_stream_inventory_and_missing_cli(tmp_path, report_modules):
    verifier, _ = report_modules
    counts = {"passed": 1, "failed": 0, "skipped": 0}
    common = {"return_code": 0, "seconds": 1}
    rows = [{"name": "fixture::ok", "status": "passed", "seconds": 1}]
    details = {"tests": rows, "counts": counts, **common}
    tests = {
        "file": "logs/trial/pytest.json",
        "log": "logs/trial/pytest.txt",
        "failures": [],
        "skips": [],
        **counts,
        **common,
    }
    lint = {
        "file": "logs/trial/ruff.txt",
        "passed": True,
        "checks": [
            {"cmd": "ruff check src tests", "rc": 0},
            {"cmd": "ruff format --check src tests", "rc": 0},
        ],
    }
    output = tmp_path / "project/board.epcb2"
    stream = {
        "file": "project/board.epcb2",
        "scope": "delivery",
        "sha256": write(output, "test fixture"),
        "status": "not_run",
        "error": None,
    }
    audit = {
        "cli": None,
        "count": 1,
        "delivery": 1,
        "verified": 0,
        "failed": 0,
        "status": "not_run",
    }
    name = "logs/trial/official.json"
    files = {
        tests["file"]: write(tmp_path / tests["file"], details),
        tests["log"]: write(tmp_path / tests["log"], "exit 0, 1 s"),
        lint["file"]: write(tmp_path / lint["file"], "exit 0, 1 s\nexit 0, 1 s"),
        name: write(tmp_path / name, {**audit, "files": [stream]}),
    }
    checks = {
        "tag": "trial",
        "files": files,
        "lint": lint,
        "pytest": tests,
        "official": {**audit, "file": name},
    }
    assert verifier.regression_evidence(tmp_path, checks) == rows
    details["tests"] = []
    signature = write(tmp_path / tests["file"], details)
    with pytest.raises(ValueError, match="明细或格式清单已变更"):
        verifier.regression_evidence(tmp_path, checks)
    files[tests["file"]] = signature
    with pytest.raises(ValueError, match="统计结果不一致"):
        verifier.regression_evidence(tmp_path, checks)
    details["tests"] = rows
    files[tests["file"]] = write(tmp_path / tests["file"], details)
    stream.update(status="passed", error=0, return_code=0)
    audit.update(status="passed", verified=1)
    checks["official"].update(audit)
    files[name] = write(tmp_path / name, {**audit, "files": [stream]})
    with pytest.raises(ValueError, match="缺少零错误"):
        verifier.regression_evidence(tmp_path, checks)
    write(output, "fixture changed")
    with pytest.raises(ValueError, match="工程已改变"):
        verifier.regression_evidence(tmp_path, checks)
