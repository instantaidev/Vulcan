"""The API serves the built frontend from the same origin (Cloud Run image); local development is unchanged."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import main


@pytest.fixture
def dist(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "x.js").write_text("console.log(1)")
    (tmp_path / "index.html").write_text("<html>app</html>")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    return tmp_path


def make(static_dir):
    application = FastAPI()

    @application.get("/api/ping")
    def ping():
        return {"ok": True}

    mounted = main.mount_frontend(application, static_dir)
    return application, mounted


def test_deep_link_returns_index(dist):
    app, mounted = make(str(dist))
    assert mounted
    r = TestClient(app).get("/planning/delays?needsReason=1")
    assert r.status_code == 200 and "app" in r.text
    assert r.headers["cache-control"] == "no-cache"


def test_root_returns_index(dist):
    app, _ = make(str(dist))
    assert TestClient(app).get("/").text == "<html>app</html>"


def test_unknown_api_path_is_json_404(dist):
    app, _ = make(str(dist))
    r = TestClient(app).get("/api/nope")
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")
    assert TestClient(app).get("/api/ping").json() == {"ok": True}


def test_assets_are_immutable(dist):
    app, _ = make(str(dist))
    r = TestClient(app).get("/assets/x.js")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_root_files_served_and_no_path_escape(dist):
    app, _ = make(str(dist))
    c = TestClient(app)
    assert c.get("/favicon.svg").text == "<svg/>"
    r = c.get("/..%2f..%2fetc/passwd")
    assert r.status_code == 200 and r.text == "<html>app</html>"


@pytest.mark.parametrize("value", [None, "", "/does/not/exist"])
def test_nothing_mounted_without_a_build(value):
    app, mounted = make(value)
    assert not mounted
    assert TestClient(app).get("/").status_code == 404


def test_empty_directory_is_not_a_build(tmp_path):
    _, mounted = make(str(tmp_path))
    assert not mounted
