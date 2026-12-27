"""The default forward check and the complete review have different subjects."""

import json
from hashlib import sha256
from pathlib import Path

import pytest
from typer.testing import CliRunner

from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.b5_review import fixture_pair
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.cli import app


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    with format_edition(None):
        source, shell = make_original(tmp_path_factory.mktemp("review-input"))
        before = project_hash(source)
        yield source, shell
        assert project_hash(source) == before


@pytest.fixture
def saved(source, tmp_path):
    studio = Studio(tmp_path / "check")
    draft = studio.open_project(*source)
    plan = studio.plan_replacement(
        draft, "J1原位换型，允许保存新副本", ref="J1", approve_scope=True, **fixture_pair("direct")
    )
    run = studio.confirm(plan["id"], approval_digest=plan["approval_digest"])
    return studio, run, studio.root / run["id"]


def snapshot(root):
    return {
        p.relative_to(root): (p.stat().st_mtime_ns, sha256(p.read_bytes()).hexdigest())
        for p in root.rglob("*")
        if p.is_file()
    }


def check(root, *args, code):
    before = snapshot(root.parent)
    reply = CliRunner().invoke(app, ["boardfit-recheck", str(root), *args])
    assert reply.exit_code == code, reply.output[-500:]
    assert before == snapshot(root.parent)
    return json.loads(reply.output)


@pytest.mark.parametrize("name", ["exchange.json", "checks.json", "routing-impact.json"])
@pytest.mark.parametrize("missing", [False, True])
def test_per_file_review_failures_leave_the_project_intact(saved, name, missing):
    studio, run, root = saved
    target = root / "local" / name
    if missing:
        target.rename(target.with_suffix(".aside"))
    else:
        target.write_text("{}", encoding="utf8")
    forward = check(root, code=0)
    assert forward["passed"] and forward["project_passed"]
    assert not forward["review_integrity"]["checked"]
    assert forward["review_integrity"]["passed"] is None
    strict = check(root, "--strict", code=1)
    assert not strict["passed"] and strict["project_passed"]
    assert strict["review_integrity"]["checked"] and not strict["review_integrity"]["passed"]
    assert name in str(strict["review_integrity"]["issues"]) and name in str(strict["issues"])
    with pytest.raises(StalePlan, match=name):
        studio.review(run["id"], "accept", "local", run["generation"])


def test_clean_review_and_editable_copy_checked_independently(saved):
    studio, run, root = saved
    clean = check(root, "--strict", code=0)
    assert clean["passed"] and clean["project_passed"] and clean["review_integrity"]["passed"]
    decision = studio.review(run["id"], "accept", "local", run["generation"])
    copied = studio.store.editable_copy(run["id"], decision["generation"], "local")
    external = Path(copied["project"])
    for option in ([], ["--strict"]):
        data = check(root, "--project", str(external), *option, code=0)
        assert data["passed"] and data["project_passed"]
        assert Path(data["project"]) == external.parent
        assert data["review_integrity"]["checked"] == bool(option)
    external.write_bytes(external.read_bytes() + b"\n")
    data = check(root, "--project", str(external), "--strict", code=1)
    assert not data["passed"] and not data["project_passed"]
    assert data["review_integrity"]["passed"] and not data["byte_identical"]
    assert check(root, "--strict", code=0)["passed"]


def test_invalid_folder_stays_a_structured_failure(tmp_path):
    root = tmp_path / "unrelated"
    root.mkdir()
    data = check(root, "--strict", code=1)
    assert data["issues"] and not data["project_passed"]
    assert data["review_integrity"]["issues"] and not data["review_integrity"]["passed"]
