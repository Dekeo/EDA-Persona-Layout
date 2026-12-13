import os

import pytest


@pytest.fixture(scope="session", autouse=True)
def offline_default(tmp_path_factory):
    """Isolate module fixtures too, before any function-scoped monkeypatch runs."""
    previous = os.getenv("EDA_PERSONA_OFFLINE_ONLY")
    with pytest.MonkeyPatch.context() as defaults:
        defaults.setenv("EDA_PERSONA_OFFLINE_ONLY", "1")
        defaults.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path_factory.mktemp("session-config")))
        yield previous


@pytest.fixture(autouse=True)
def isolate_catalogue_access(request, monkeypatch, offline_default, tmp_path):
    """Only live-catalogue tests open projects as a side effect of a mock workflow.

    Official CLI format validation and explicit editor tests run independently.
    """
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "config"))
    if request.node.get_closest_marker("live_catalogue") is not None and offline_default != "1":
        monkeypatch.delenv("EDA_PERSONA_OFFLINE_ONLY")
