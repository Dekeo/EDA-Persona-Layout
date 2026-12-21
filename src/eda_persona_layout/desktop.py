"""Standalone BoardFit AI window backed by the loopback HTTP application."""

import os
from pathlib import Path
from threading import Thread

from eda_persona_layout.web.server import create_server


def launch_desktop_app(
    output_root=Path("outputs/ui"),
    cases_dir=Path("cases"),
    width=1360,
    height=860,
    title="BoardFit AI",
):
    try:
        import webview
    except ImportError:
        raise RuntimeError(
            "桌面应用模式需要 pywebview，请先运行：uv pip install pywebview"
        ) from None

    def pick_directory(initial):
        selected = window.create_file_dialog(webview.FOLDER_DIALOG, directory=initial or "")
        return selected[0] if selected else None

    with create_server(
        host="127.0.0.1",
        port=0,
        output_root=output_root,
        cases_dir=cases_dir,
        pick_directory=pick_directory,
        offline_models=os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1",
    ) as server:
        window = webview.create_window(
            title, f"http://127.0.0.1:{server.server_port}/", width=width, height=height
        )
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            webview.start()
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    import sys

    launch_desktop_app(cases_dir=Path(getattr(sys, "_MEIPASS", ".")) / "cases")
