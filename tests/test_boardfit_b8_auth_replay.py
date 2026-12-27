"""The server owns one active offer per draft, across analysis and write paths."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Event

import pytest

from eda_persona_layout.boardfit import workflow
from eda_persona_layout.boardfit.store import StalePlan, require_write_instruction
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.web.boardfit import PanelWorkspace


@pytest.fixture
def board(tmp_path):
    with format_edition(None):
        studio = Studio(tmp_path / "work")
        draft = studio.open_template("single", reuse=True)
        yield studio, draft


def assert_expired(studio, preview):
    with pytest.raises(ValueError, match="失效|更新|重新|使用"):
        studio.confirm(preview["id"])
    assert not (studio.root / preview["id"]).exists()


@pytest.mark.parametrize("change", ["instruction", "protection", "invalid", "comparison"])
def test_draft_edit_invalidates_old_offer_before_new_preflight(board, change, monkeypatch):
    studio, draft = board
    other = studio.plan(studio.open_template("single"), "按面板生成单灯板。")
    first = studio.plan(draft, "只动 C3。")
    if change == "instruction":
        studio.plan(draft, "保持原壳。")
    elif change == "protection":
        studio.plan(draft, "只动 C3。", protected=["GND"])
    elif change == "invalid":

        def unsupported(_):
            raise ValueError("不支持的电池配置")

        monkeypatch.setattr(workflow, "design_template", unsupported)
        with pytest.raises(ValueError, match="不支持"):
            studio.plan(draft, "按尚未支持的供电方案改板。")
        assert draft.key not in studio._active
    else:
        studio.begin_comparison(draft, session_bound=True)
    assert_expired(studio, first)
    assert other["id"] in studio._plans


@pytest.mark.parametrize("bad", [{"tolerance": 2}, {"edits": []}, {"model": True}])
def test_failed_preflight_drops_the_input_revision(board, bad):
    studio, draft = board
    with pytest.raises(ValueError):
        studio.plan(draft, "检查壳内限高。", **bad)
    assert not studio._active and not studio._plans


@pytest.mark.parametrize("key", ["instruction", "protected_nets", "write_permission", "items"])
def test_ordinary_offer_checks_exact_issued_values(board, key):
    studio, draft = board
    first = studio.plan(draft, "只动 C3。")
    frozen = studio._plans[first["id"]][1]
    frozen[key] = {
        "instruction": "保持原壳。",
        "protected_nets": ["GND"],
        "write_permission": {"allowed": True},
        "items": {},
    }[key]
    assert_expired(studio, first)


def test_slow_preview_cannot_reissue_old_scope(board, monkeypatch):
    studio, draft = board
    started, release = Event(), Event()
    read = workflow.extract

    def delayed(text, *args, **kwargs):
        if text == "只动 C3。":
            started.set()
            assert release.wait(15)
        return read(text, *args, **kwargs)

    monkeypatch.setattr(workflow, "extract", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        prior = pool.submit(studio.plan, draft, "只动 C3。")
        try:
            assert started.wait(15)
            new = studio.plan(draft, "保持原壳。", protected=["GND"])
        finally:
            release.set()
        with pytest.raises(StalePlan):
            prior.result(timeout=15)
    assert set(studio._plans) == {new["id"]}


def test_cancel_during_confirm_preflight_prevents_writes(board, monkeypatch):
    studio, draft = board
    first = studio.plan(draft, "只动 C3。")
    started, release = Event(), Event()
    guard = studio._guard

    def delayed(draft):
        started.set()
        assert release.wait(15)
        guard(draft)

    monkeypatch.setattr(studio, "_guard", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        confirm = pool.submit(copy_context().run, studio.confirm, first["id"])
        try:
            assert started.wait(15)
            studio.discard(first["id"])
        finally:
            release.set()
        with pytest.raises(StalePlan):
            confirm.result(timeout=15)
    assert not studio.root.exists()


@pytest.mark.parametrize("text", [None, "", " ", 1, False])
def test_missing_instruction_in_saved_ordinary_plan_is_historical_only(text):
    with pytest.raises(StalePlan, match="原话"):
        require_write_instruction({"instruction": text})


@pytest.mark.parametrize(
    "action,extra",
    [
        ("discard", {}),
        ("confirm", {"approve_scope": True}),
        ("confirm", {"protected_nets": ["GND"]}),
        ("confirm", {"text": "本单已撤销。"}),
        ("plan", {"model": False, "text": "本单已取消，停止写入。"}),
        ("plan", {}),
    ],
)
def test_panel_edit_cancel_and_forged_confirm_are_enforced_by_server(tmp_path, action, extra):
    with format_edition(None):
        app = PanelWorkspace(tmp_path / "web")
        draft = app.handle("open", {"mode": "reuse", "template": "single"})
        first = app.handle("plan", {"draft": draft["id"], "text": "只动 C3。"})
        if action == "discard":
            assert app.handle("discard", {"id": first["id"]})["discarded"]
            assert not app.handle("discard", {"id": first["id"]})["discarded"]
        else:
            body = {"draft": draft["id"]} if action == "plan" else {"id": first["id"]}
            with pytest.raises(ValueError):
                app.handle(action, {**body, **extra})
        assert_expired(app.studio, first)


def test_api_cannot_override_readonly_original_statement(tmp_path):
    with format_edition(None):
        app = PanelWorkspace(tmp_path / "web")
        draft = app.handle("open", {"mode": "reuse", "template": "single"})
        first = app.handle("plan", {"draft": draft["id"], "text": "只动 C3。"})
        original = "只动 C3。不允许你把修改落到任何文件。"
        view = app.handle("plan", {"draft": draft["id"], "text": original, "approve_scope": True})
        assert view["preview_only"] and "id" not in view and "approval_digest" not in view
        reading = view["write_permission"]
        assert not reading["allowed"] and reading["status"] == "blocked"
        assert reading["reason"] in view["pending"][0]
        assert reading["events"]
        assert_expired(app.studio, first)


def test_superseded_panel_layout_cannot_replace_the_resized_offer(tmp_path):
    with format_edition(None):
        desk = PanelWorkspace(tmp_path / "desk")
        draft = desk.handle("open", {"template": "ring"})
        request = {"draft": draft["id"], "text": "板框为 80×50 mm，灯环向右移动 1 mm"}
        preview = desk.handle("plan", request)
        current = preview["resized_draft"]["id"]
        assert current != draft["id"]
        with pytest.raises(StalePlan, match="草稿"):
            desk.handle("plan", {"draft": draft["id"], "text": "灯环向右移动 1 mm"})
        assert set(desk.studio._plans) == {preview["id"]}
        assert desk.handle("discard", {"id": preview["id"]})["discarded"]
        fresh = desk.handle("plan", request)
        assert fresh["id"] != preview["id"]
        assert_expired(desk.studio, preview)


@pytest.mark.parametrize("resized", [True, False])
@pytest.mark.parametrize("unsupported", [True, False])
def test_resize_cannot_keep_a_revoked_or_unsupported_offer(
    tmp_path, monkeypatch, resized, unsupported
):
    with format_edition(None):
        desk = PanelWorkspace(tmp_path / "desk")
        draft = desk.handle("open", {"template": "ring"})
        preview = desk.handle("plan", {"draft": draft["id"], "text": "板框为 80×50 mm"})
        token = preview["resized_draft"]["id"] if resized else draft["id"]
        if unsupported:

            def reject(_):
                raise ValueError("不支持当前模板")

            monkeypatch.setattr(workflow, "design_template", reject)
            with pytest.raises(ValueError, match="不支持"):
                desk.handle("plan", {"draft": token, "text": "请按新要求设计。"})
        else:
            data = {"draft": token, "text": "本单已撤销，之前的授权不再生效。"}
            if resized:
                assert desk.handle("plan", data)["preview_only"]
            else:
                with pytest.raises(StalePlan, match="草稿"):
                    desk.handle("plan", data)
        assert_expired(desk.studio, preview)
        assert not desk.studio._plans and not desk.studio._active


def test_failed_resize_response_cannot_leave_an_unseen_plan(tmp_path, monkeypatch):
    with format_edition(None):
        desk = PanelWorkspace(tmp_path / "desk")
        original = desk.handle("open", {"template": "ring"})

        def lose_layout(_):
            raise StalePlan("已更换模板")

        monkeypatch.setattr(desk, "_open", lose_layout)
        request = {"draft": original["id"], "text": "板框为 80×50 mm"}
        with pytest.raises(StalePlan, match="更换模板"):
            desk.handle("plan", request)
        assert not desk.studio._plans and not desk.studio._active


@pytest.mark.parametrize("key,value", [("protected_nets", ["GND"]), ("locked", ["D1"])])
def test_resize_cannot_retain_the_unprotected_offer(tmp_path, key, value):
    with format_edition(None):
        desk = PanelWorkspace(tmp_path / "desk")
        original = desk.handle("open", {"template": "ring"})
        request = {"draft": original["id"], "text": "板框为 80×50 mm"}
        preview = desk.handle("plan", request)
        with pytest.raises(StalePlan, match="草稿"):
            desk.handle("plan", {**request, key: value})
        assert_expired(desk.studio, preview)
