"""Exercise the last boundary between routing a confirmed plan and publishing files."""

from copy import deepcopy
from dataclasses import replace

import pytest

from eda_persona_layout.boardfit import workflow
from eda_persona_layout.boardfit.b5_authorization import bind_confirmed_write
from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.b5_review import fixture_pair
from eda_persona_layout.boardfit.replacement import exchange_for
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.eda.board_copy import write_board_copy
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.port_exchange import Exchange


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    root = tmp_path_factory.mktemp("prepublication")
    with format_edition(None):
        project, shell = make_original(root / "first")
        studio = Studio(root / "desk")
        draft = studio.open_project(project, shell)
        plan = studio.plan_replacement(
            draft,
            "只在新副本原位替换 J1，保护 VBUS",
            ref="J1",
            **fixture_pair("direct"),
            approve_scope=True,
        )
        assert plan["id"]
        studio.discard(plan["id"])
        yield draft.design, plan["replacement"]
        assert project_hash(project) == draft.source_hash


def test_an_old_preview_is_not_a_second_confirmation(original, tmp_path):
    design, info = original
    exchange = exchange_for(info)
    with pytest.raises(ValueError, match="确认|授权"):
        write_board_copy(design, deepcopy(design), tmp_path, exchange=exchange)
    assert not list(tmp_path.iterdir())


def test_the_actual_confirmed_exchange_writes_once(tmp_path, monkeypatch):
    seen = []

    def observed(source, target, parent, **options):
        seen.append((source, target, options["exchange"]))
        return write_board_copy(source, target, parent, **options)

    monkeypatch.setattr(workflow, "write_board_copy", observed)
    with format_edition(None):
        studio = Studio(tmp_path / "desk")
        draft = studio.open_project(*make_original(tmp_path / "source"))
        plan = studio.plan_replacement(
            draft, "原位替换 J1", ref="J1", **fixture_pair("direct"), approve_scope=True
        )
        saved = studio.confirm(plan["id"], approval_digest=plan["approval_digest"])
        updated = Eprj3IO.read(saved["candidates"]["local"]["project"])
        assert updated.get_component("J1").value == "BF-1001"
        ((source, target, exchange),) = seen
        with pytest.raises(ValueError, match="确认|授权|已使用"):
            write_board_copy(source, target, tmp_path / "repeated", exchange=exchange)
        assert not (tmp_path / "repeated").exists()
        assert project_hash(draft.source) == draft.source_hash


@pytest.mark.parametrize(
    "change",
    ["angle", "microscopic", "net_mask", "native_target", "drop_proof", "model", "height"],
)
def test_reject_even_last_moment_edits_before_the_copy_exists(original, tmp_path, change):
    design, info = original
    target = deepcopy(design)
    port = target.get_component("J1")
    exchange = bind_confirmed_write(exchange_for(info), info["authorization"])
    if change == "angle":
        port.pcb_rotation = 180
    elif change == "microscopic":
        port.pcb_pos.x += 1e-11
    elif change == "net_mask":
        exchange = replace(exchange, permitted_nets=exchange.permitted_nets | {"VBUS"})
    elif change == "native_target":
        exchange = replace(exchange, target_mil=None)
    elif change == "drop_proof":
        exchange = Exchange(
            "J1",
            "BF-1000",
            "BF-1001",
            exchange.height_mm,
            anchored_pattern=exchange.anchored_pattern,
        )
    elif change == "model":
        exchange = replace(exchange, model="unconfirmed")
    else:
        exchange = replace(exchange, height_mm=0.01)
    with pytest.raises(ValueError, match="确认|授权|位移|朝向"):
        write_board_copy(design, target, tmp_path, exchange=exchange)
    assert not list(tmp_path.iterdir())


def test_a_different_board_with_identical_layout_cannot_use_the_exchange(original, tmp_path):
    first, info = original
    with format_edition(None):
        other, _ = make_original(tmp_path / "another")
    design = Eprj3IO.read(other)
    assert project_hash(other) != info["base_hash"]
    assert design.get_component("J1").pcb_pos == first.get_component("J1").pcb_pos
    output = tmp_path / "out"
    exchange = bind_confirmed_write(exchange_for(info), info["authorization"])
    with pytest.raises(ValueError, match="确认|原板|工程内容"):
        write_board_copy(design, deepcopy(design), output, exchange=exchange)
    assert not output.exists()


def test_rederive_height_from_the_confirmed_record(original):
    _, info = original
    changed = deepcopy(info)
    changed["new"]["mm"]["body_z"] = 0.01
    with pytest.raises(ValueError, match="高度|尺寸|确认"):
        exchange_for(changed)
