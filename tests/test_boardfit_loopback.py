"""Two independent workbenches must not dispatch requests on the same address."""

import socket
from contextlib import closing
from http.client import HTTPConnection
from threading import Thread

import pytest

from eda_persona_layout.web.server import create_server


def _home(port):
    with closing(HTTPConnection("127.0.0.1", port, timeout=5)) as client:
        client.request("GET", "/")
        response = client.getresponse()
        assert response.status == 200 and "BoardFit AI" in response.read().decode("utf8")


def test_duplicate_port_is_rejected_before_use_and_released_after_shutdown(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "settings"))
    with create_server(port=0, output_root=tmp_path / "first", offline_models=True) as first:
        port = first.server_port
        thread = Thread(target=first.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                assert first.socket.getsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE)
            _home(port)
            with (
                pytest.raises(OSError, match=rf"端口 {port} 已占用.*--port 0"),
                create_server(port=port, output_root=tmp_path / "other", offline_models=True),
            ):
                pytest.fail("two workspaces bound to the same active port")
            _home(port)
            with create_server(
                port=0, output_root=tmp_path / "independent", offline_models=True
            ) as second:
                assert second.server_port != port
        finally:
            first.shutdown()
            thread.join(timeout=5)
        assert not thread.is_alive()
    with create_server(port=port, output_root=tmp_path / "first", offline_models=True) as after:
        assert after.server_port == port
