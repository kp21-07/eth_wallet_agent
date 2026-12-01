"""`make app`: the backend serves the built UI at / next to /api (one port), and only answers to
localhost / 127.0.0.1 (a website using DNS rebinding sends its own name as the Host)."""

from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

from app import server
from tests.offline_tests.test_server import client  # noqa: F401  (fixture)


def ui_client(tmp_path):
    """The app with a UI build mounted: the real frontend/dist if `make setup` built one, else a
    tiny fake build (CI has no frontend/dist)."""
    if not any(getattr(r, "name", None) == "ui" for r in server.app.routes):
        (tmp_path / "index.html").write_text("<!doctype html><title>sawal</title><div id=root></div>")
        server.app.mount("/", StaticFiles(directory=str(tmp_path), html=True), name="ui")
    return TestClient(server.app)


def test_the_ui_is_served_at_the_root(tmp_path):
    r = ui_client(tmp_path).get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"] and "<title>" in r.text


def test_api_routes_still_win_over_the_ui(tmp_path):
    c = ui_client(tmp_path)
    assert c.get("/api/health").headers["content-type"].startswith("application/json")
    assert c.get("/api/sessions").status_code == 200
    assert c.get("/api/does-not-exist").status_code == 404


def test_a_foreign_host_is_refused(client):  # noqa: F811
    assert client.get("/api/health").status_code == 200                    # testserver: allowed in tests
    evil = TestClient(server.app, base_url="http://attacker.example")
    r = evil.get("/api/sessions")
    assert r.status_code == 400 and "Invalid host" in r.text
    local = TestClient(server.app, base_url="http://127.0.0.1:8000")
    assert local.get("/api/health").status_code == 200
    assert TestClient(server.app, base_url="http://localhost:8000").get("/api/health").status_code == 200
