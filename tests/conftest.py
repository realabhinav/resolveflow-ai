import pytest
from fastapi.testclient import TestClient

from scripts.seed_db import seed
from src.api.main import app
from src.db import get_session, sandbox


@pytest.fixture(autouse=True)
def local(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "local")
    monkeypatch.delenv("API_KEY", raising=False)


@pytest.fixture(scope="session")
def sessions():
    with sandbox() as factory:
        with factory.begin() as db:
            seed(db)
        yield factory


@pytest.fixture
def client(sessions):
    def dependency():
        with sessions() as session:
            yield session

    app.dependency_overrides[get_session] = dependency
    try:
        with TestClient(app) as test:
            yield test
    finally:
        app.dependency_overrides.clear()
