"""Read-only, version-matched local desktop access to a unique inspection copy."""

from contextlib import contextmanager
from pathlib import Path

from .cli_bridge import LcedaCliBridge, discover_lceda_executable


class NativeCheckError(ValueError):
    """The client provided insufficient evidence. Never turn this into a pass."""


def _request(bridge, command, message):
    try:
        return bridge._value(bridge.run_command(command, timeout=60))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise NativeCheckError(message) from exc


def _offline(bridge):
    try:
        mode = bridge.run_mode()
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise NativeCheckError("无法确认嘉立创 EDA 的运行模式，未打开工程。") from exc
    if mode != "OFFLINE":
        raise NativeCheckError("仅支持完全离线的桌面客户端。请自行确认离线模式后再核查。")


def offline_desktop(edition="auto"):
    executable = discover_lceda_executable(edition)
    if not executable:
        raise NativeCheckError(
            "未找到嘉立创 EDA 专业版，请检查安装、EASYEDA_PRO_PATH 或 LCEDA_PRO_PATH。"
        )
    client = LcedaCliBridge(executable, dry_run=False)
    _offline(client)
    probe = _request(client, client.build_doctor_cmd(), "客户端连接检查没有返回结果。")
    if (
        not isinstance(probe, dict)
        or probe.get("connected") is not True
        or probe.get("versionMatch") is not True
        or not probe.get("bridgeVersion")
    ):
        raise NativeCheckError("无法确认客户端与 CLI 已连接且版本一致。")
    return client, probe["bridgeVersion"]


def _matches(bridge, index):
    sessions = _request(bridge, bridge.build_session_list_cmd(), "无法核实客户端中的工程会话。")
    if not isinstance(sessions, list) or any(not isinstance(s, dict) for s in sessions):
        raise NativeCheckError("客户端工程会话列表不完整。")
    return [
        row
        for row in sessions
        if row.get("status") != "closed"
        and row.get("path")
        and Path(row["path"]).absolute() == index
    ]


@contextmanager
def inspection_session(bridge, index):
    """Never reuse, save, close or abort a user's editor session."""
    index = index.resolve(strict=True)
    if _matches(bridge, index):
        raise NativeCheckError("检查副本已在编辑器中打开，已停止。")
    _offline(bridge)
    result = _request(
        bridge, bridge.build_open_project_cmd(index, headless=True), "未能打开独立的离线检查副本。"
    )
    if (
        not isinstance(result, dict)
        or result.get("headless") is not True
        or not result.get("sessionId")
        or not result.get("path")
        or Path(result["path"]).absolute() != index
    ):
        raise NativeCheckError("客户端返回的会话或工程路径与检查副本不符，未操作其他会话。")
    sid = result["sessionId"]

    def owned():
        return [
            row
            for row in _matches(bridge, index)
            if row.get("origin") == "cli" and row.get("sessionId") == sid
        ]

    if len(owned()) != 1:
        raise NativeCheckError("无法确认副本由本次命令独占，未操作其他会话。")
    try:
        yield LcedaCliBridge(bridge.executable, dry_run=False, session_id=sid)
    finally:
        if len(owned()) != 1:
            raise NativeCheckError("检查会话已变化，未关闭其他会话。")
        _request(
            bridge,
            [bridge.executable, "session", "close", "--session", str(sid), "--destroy", "true"],
            "无法确认离线检查副本已关闭。",
        )
        if _matches(bridge, index):
            raise NativeCheckError("检查副本仍有打开的会话，请在本机核对。")
