from collections import defaultdict

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.api.routes.recipe_route import router
from app.core import rate_limit
from app.core.db import get_db
from app.models import Base, User
from app.models.user_model import UserRole
from app.services import recipe_import_service
from app.services.public_page_service import InvalidPageAddress, PageUnavailable

URL = "https://example.com/kuchen"
PAGE = """<script type="application/ld+json">
{"@type": "Recipe", "name": "Kuchen", "recipeIngredient": ["250 g Mehl"]}
</script>"""


@pytest.fixture
def import_client(tmp_path, monkeypatch):
    monkeypatch.setattr(rate_limit, "_imports_by_user", defaultdict(list))
    engine = create_engine(f"sqlite:///{tmp_path / 'recipes.db'}")
    Base.metadata.create_all(engine)

    def test_db():
        with Session(engine) as session:
            yield session

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = test_db
    app.dependency_overrides[get_current_user] = lambda: User(id=1, role=UserRole.EDITOR)
    try:
        with TestClient(app) as client:
            yield client
    finally:
        engine.dispose()


def test_import_returns_a_draft_without_creating_a_recipe(import_client, monkeypatch):
    fetched = []
    monkeypatch.setattr(
        recipe_import_service, "fetch_public_page", lambda url: fetched.append(url) or PAGE
    )
    response = import_client.post("/recipes/import", json={"url": f" {URL}#zutaten "})
    assert response.status_code == 200
    assert response.json()["title"] == "Kuchen"
    assert response.json()["ingredients"] == ["250 g Mehl"]
    assert response.json()["source_url"] == URL
    assert fetched == [URL]
    assert import_client.get("/recipes").json()["total"] == 0


@pytest.mark.parametrize(("result", "detail"), [
    (InvalidPageAddress(), "Invalid recipe address."),
    (PageUnavailable(), "Recipe page could not be accessed."),
    ("<p>Kein Rezept</p>", "No recipe found on this page."),
])
def test_import_failures_have_clear_messages(import_client, monkeypatch, result, detail):
    def fetch(_url):
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(recipe_import_service, "fetch_public_page", fetch)
    response = import_client.post("/recipes/import", json={"url": URL})
    assert (response.status_code, response.json()["detail"]) == (422, detail)


def test_import_requires_permission_to_create_recipes(import_client, monkeypatch):
    monkeypatch.setattr(
        recipe_import_service, "fetch_public_page", lambda _url: pytest.fail("no request expected")
    )
    overrides = import_client.app.dependency_overrides
    overrides[get_current_user] = lambda: User(id=2, role=UserRole.READER)
    assert import_client.post("/recipes/import", json={"url": URL}).status_code == 403
    del overrides[get_current_user]
    assert import_client.post("/recipes/import", json={"url": URL}).status_code == 401


def test_imports_are_limited_per_user(import_client, monkeypatch):
    monkeypatch.setattr(rate_limit, "IMPORT_RATE_LIMIT_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(recipe_import_service, "fetch_public_page", lambda _url: PAGE)
    statuses = [
        import_client.post("/recipes/import", json={"url": URL}).status_code for _ in range(3)
    ]
    assert statuses == [200, 200, 429]
    import_client.app.dependency_overrides[get_current_user] = lambda: User(id=2, role=UserRole.EDITOR)
    assert import_client.post("/recipes/import", json={"url": URL}).status_code == 200
