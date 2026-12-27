"""The engineering review is local, revocable, and consumes exactly one plan."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from test_boardfit_b7_generation_check import payloads
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import native

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.boardfit.generation_check import check_generation
from eda_persona_layout.boardfit.store import StalePlan
from eda_persona_layout.web.boardfit import PanelWorkspace


@pytest.fixture
def workspace(tmp_path):
    return PanelWorkspace(tmp_path / "local")


def start(workspace):
    return workspace.handle("lamp-start", {})


def request(initial, seq=1, text=WISH, **kwargs):
    return {
        "session": initial["session"],
        "seq": seq,
        "text": text,
        "choice": initial["choice"] | kwargs,
    }


def approve(workspace, query):
    report = workspace.handle("lamp-check", query)
    assert report["ready"] and not report["review"]["passed"], report["review"]["problems"]
    assert all(row["status"] == "not_run" for row in report["review"]["rows"])
    assert len(report["approval_digest"]) == 64 and report["id"]
    return query | {
        "id": report["id"],
        "approval_digest": report["approval_digest"],
        "confirmed": True,
    }


@pytest.mark.parametrize(
    "tail,key",
    [
        ("主灯需要八颗", "main_count"),
        ("两块串联锂电池供电", "battery"),
        ("定时电阻取82kΩ", "timing_r"),
        ("R1=5.1kΩΩ", "R1"),
        ("两颗充电状态灯", "indicator_count"),
        ("先只读分析，禁止写入", "permission"),
    ],
)
def test_blocked_case_preserves_text_and_has_no_plan(workspace, tmp_path, tail, key):
    initial = start(workspace)
    current = request(initial, text=WISH + "。" + tail)
    preview = workspace.handle("lamp-check", current)
    assert preview["requirements"]["text"] == current["text"]
    assert not preview["ready"] and not preview["review"]["passed"]
    assert preview["review"]["stage"] == "proposal"
    assert any(p["key"] == key for p in preview["review"]["problems"])
    assert {"id", "approval_digest"}.isdisjoint(preview)
    assert not preview["review"]["physical"]
    assert not native(tmp_path)
    with pytest.raises((StalePlan, ValueError)):
        workspace.handle(
            "lamp-confirm", current | {"id": "x", "confirmed": True, "approve_scope": True}
        )
    assert not native(tmp_path)


@pytest.mark.parametrize("count,light", [(1, "single_red"), (8, "ring8_red")])
def test_fix_explicitly_confirm_then_reopen_from_new_workspace(workspace, tmp_path, count, light):
    initial = start(workspace)
    preview = workspace.handle("lamp-check", request(initial, text=initial["text"]))
    assert not preview["ready"]
    assert not native(tmp_path)
    text = WISH + f"。呼吸主灯用{count}颗，充电指示灯另计，定时电阻用82kΩ"
    permission = approve(workspace, request(initial, 2, text, light=light, timing_r="82k"))
    assert not native(tmp_path)
    done = workspace.handle("lamp-confirm", permission)
    assert done["review"]["passed"]
    assert done["review"]["physical"]["status"] == "pending"
    assert len(native(tmp_path)) == 3
    assert done["copy"]["id"] and done["copy"]["path"]
    report = check_generation(done["copy"]["path"], text)
    assert report["passed"] and report["source"] == "rules" and report["method"] == "reference"
    assert not report["local_evidence"] and not report["response_hashes"]
    rows = {row["key"]: row for row in done["review"]["rows"]}
    assert rows["main_count"]["actual"] == count
    assert set(rows["indicator_count"]["refs"]) == {"D2"}
    assert rows["battery"]["refs"] == ["J2"]
    assert rows["timing_r"]["actual"] == "82k"
    assert "D1" in done["board"]["pads"]
    assert done["board"]["copper"]["tracks"]
    assert done["bom"]["R6"]["value"] == "82k"
    assert "D1" in done["sheet"]["parts"]
    with pytest.raises(StalePlan):
        workspace.handle("lamp-confirm", permission)
    assert len(native(tmp_path)) == 3
    other = PanelWorkspace(tmp_path / "local")
    new = start(other)
    assert new["history"][0]["id"] == done["copy"]["id"]
    with pytest.raises(StalePlan):
        other.handle("lamp-confirm", permission)
    before = payloads(tmp_path / "local" / "generation")
    read = other.handle(
        "lamp-read", {"session": new["session"], "seq": 1, "copy": done["copy"]["id"]}
    )
    assert read["review"] == done["review"] and read["requirements"]["text"] == text
    assert "approval_digest" not in read and "id" not in read
    assert payloads(tmp_path / "local" / "generation") == before


@pytest.mark.parametrize(
    "change",
    [
        "newer",
        "declined",
        "edit",
        "candidate",
        "restart",
        "tab",
        "bad_digest",
        "approve_scope",
        "sequence",
    ],
)
def test_any_edit_requires_a_fresh_review(workspace, tmp_path, change):
    initial = start(workspace)
    query = request(initial)
    original = approve(workspace, query)
    attempt = original.copy()
    if change == "newer":
        workspace.handle("lamp-check", request(initial, 2, WISH + "。本单已撤销"))
    elif change == "declined":
        workspace.handle("lamp-discard", {"session": initial["session"], "seq": 2})
    elif change == "edit":
        attempt["text"] += "。仅做评估"
    elif change == "candidate":
        attempt["choice"] = attempt["choice"] | {"timing_r": "68k"}
    elif change == "restart":
        workspace = PanelWorkspace(tmp_path / "local")
    elif change == "tab":
        start(workspace)
    elif change == "bad_digest":
        attempt["approval_digest"] = "0" * 64
    elif change == "approve_scope":
        attempt["approve_scope"] = True
    else:
        attempt["seq"] = True
    with pytest.raises((StalePlan, ValueError)):
        workspace.handle("lamp-confirm", attempt)
    with pytest.raises(StalePlan):
        workspace.handle("lamp-confirm", original)
    assert not native(tmp_path)


def test_text_edited_during_confirm_prevents_publication(workspace, tmp_path, monkeypatch):
    initial = start(workspace)
    query = request(initial)
    permission = approve(workspace, query)
    original = HardwareWorkflowOrchestrator.run_wish
    ready, resume = Event(), Event()

    def delay(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        assert result.ok
        ready.set()
        assert resume.wait(20)
        return result

    monkeypatch.setattr(HardwareWorkflowOrchestrator, "run_wish", delay)
    with ThreadPoolExecutor() as pool:
        running = pool.submit(workspace.handle, "lamp-confirm", permission)
        try:
            assert ready.wait(60)
            newer = workspace.handle(
                "lamp-check", request(initial, 2, WISH + "。只供分析，禁止写入")
            )
            assert not newer["ready"]
        finally:
            resume.set()
        with pytest.raises(StalePlan):
            running.result()
    assert not native(tmp_path)


def test_reopening_corrupt_physical_attachment_cannot_trust_summary(workspace, tmp_path):
    initial = start(workspace)
    done = workspace.handle("lamp-confirm", approve(workspace, request(initial)))
    folder = tmp_path / "local" / "generation" / done["copy"]["id"]
    path = folder / "generation_review.json"
    report = json.loads(path.read_bytes())
    report["physical"]["physical_verified"] = True
    path.write_text(json.dumps(report), encoding="utf-8")
    before = payloads(folder)
    read = {"session": initial["session"], "seq": 2, "copy": done["copy"]["id"]}
    with pytest.raises((ValueError, StalePlan), match="摘要|复验"):
        workspace.handle("lamp-read", read)
    assert payloads(folder) == before


@pytest.mark.parametrize("value", ["../relative", "C:/absolute", ":", "not-a-copy-id", None, True])
def test_caller_paths_are_never_opened(workspace, value):
    initial = start(workspace)
    with pytest.raises((ValueError, StalePlan)):
        workspace.handle("lamp-read", {"session": initial["session"], "seq": 1, "copy": value})


@pytest.mark.parametrize(
    "light,count,actual,alternative",
    [("single_red", 8, 1, "八灯环"), ("ring8_red", 1, 8, "单颗主灯")],
)
def test_mismatch_names_the_real_count_and_the_possible_correction(
    workspace, light, count, actual, alternative
):
    text = WISH + f"。需要{count}颗呼吸主灯"
    preview = workspace.handle("lamp-check", request(start(workspace), text=text, light=light))
    row = next(item for item in preview["review"]["rows"] if item["key"] == "main_count")
    assert row["status"] == "conflict" and row["actual"] is None
    issue = next(p for p in preview["review"]["problems"] if p["key"] == "main_count")
    assert issue["code"] == "PROPOSAL_MISMATCH"
    assert issue["message"] == row["reason"]
    assert light not in row["reason"]
    assert f"{actual} 颗" in row["reason"]
    assert alternative in row["reason"] and "D2" in row["reason"]
    assert row["choice"] == light and row["proof"]["logical"]["value"] == actual
