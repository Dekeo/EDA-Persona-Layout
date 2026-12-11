import pytest


@pytest.fixture(autouse=True)
def isolate_catalogue_access(request, monkeypatch):
    """Only live-catalogue tests open projects as a side effect of a mock workflow.

    Official CLI format validation and explicit editor tests run independently.
    """
    if request.node.get_closest_marker("live_catalogue") is None:
        monkeypatch.setenv("EDA_PERSONA_OFFLINE_ONLY", "1")
