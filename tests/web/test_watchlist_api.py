"""Tests for watchlist API endpoints."""
import yaml
import pytest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from quantflow.web.api.watchlists import router, WATCHLISTS_DIR


@pytest.fixture
def app():
    """Create test FastAPI app with watchlist router."""
    app = FastAPI()
    app.include_router(router)
    return app


@pytest.fixture
def client(tmp_path, app):
    """Create TestClient with mocked watchlist dir."""
    (tmp_path / "watchlists").mkdir()

    # Mock the WATCHLISTS_DIR
    import quantflow.web.api.watchlists as wl_module
    original = wl_module.WATCHLISTS_DIR
    wl_module.WATCHLISTS_DIR = tmp_path / "watchlists"

    c = TestClient(app)
    yield c

    # Restore original
    wl_module.WATCHLISTS_DIR = original


def test_list_empty_watchlists(client):
    """Returns empty list when no watchlists exist."""
    resp = client.get("/api/watchlists")
    assert resp.status_code == 200
    assert resp.json() == []


def test_save_new_watchlist(client):
    """Can create a new watchlist."""
    resp = client.put("/api/watchlists/test.yaml", json={
        "name": "Test_List",
        "description": "Test watchlist",
        "items": [
            {"code": "002594.SZ", "name": "比亚迪", "tags": ["Personal"]},
        ],
    })
    assert resp.status_code == 201
    assert resp.json()["itemCount"] == 1


def test_get_watchlist(client):
    """Can retrieve a watchlist."""
    # First create one
    client.put("/api/watchlists/fetch_test.yaml", json={
        "name": "Fetch_Test",
        "items": [{"code": "NVDA.US", "name": "Nvidia"}],
    })

    resp = client.get("/api/watchlists/fetch_test.yaml")
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "Fetch_Test" if isinstance(data, dict) else data
    assert isinstance(data, dict)
    assert data["name"] == "Fetch_Test"
    assert len(data["items"]) == 1


def test_get_nonexistent_watchlist(client):
    """Returns 404 for missing watchlist."""
    resp = client.get("/api/watchlists/nonexistent.yaml")
    assert resp.status_code == 404


def test_delete_watchlist(client):
    """Can delete a watchlist."""
    # Create
    client.put("/api/watchlists/del_test.yaml", json={
        "name": "Delete_Test",
        "items": [],
    })

    # Delete
    resp = client.delete("/api/watchlists/del_test.yaml")
    assert resp.status_code == 200
    assert resp.json()["deleted"] is True

    # Verify gone
    resp = client.get("/api/watchlists/del_test.yaml")
    assert resp.status_code == 404


def test_search_stock_found(client, tmp_path):
    """Search finds stock in watchlists."""
    # Create watchlist with known stock
    wpath = tmp_path / "watchlists"
    wpath.mkdir(exist_ok=True)
    (wpath / "test.yaml").write_text(
        yaml.dump({
            "name": "Test",
            "items": [{"code": "NVDA.US", "name": "Nvidia"}],
        }),
        encoding="utf-8",
    )

    resp = client.post("/api/watchlists/search", json={"code": "NVDA.US"})
    assert resp.status_code == 200
    assert resp.json()["found"] is True
    assert "test.yaml" in resp.json()["inLists"]


def test_search_stock_not_found(client):
    """Search returns found=False for unknown stock."""
    resp = client.post("/api/watchlists/search", json={"code": "FAKE.XX"})
    assert resp.status_code == 200
    assert resp.json()["found"] is False
    assert resp.json()["inLists"] == []


def test_search_fuzzy_match(client, tmp_path):
    """Fuzzy search finds partial matches with watchlist field."""
    wpath = tmp_path / "watchlists"
    wpath.mkdir(exist_ok=True)
    (wpath / "fuzzy.yaml").write_text(
        yaml.dump({
            "name": "Fuzzy_Test",
            "items": [
                {"code": "NVDA.US", "name": "Nvidia"},
                {"code": "TSLA.US", "name": "Tesla"},
            ],
        }),
        encoding="utf-8",
    )

    resp = client.post("/api/watchlists/search", json={"code": "NV"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["found"] is True
    assert isinstance(data["fuzzyMatches"], list)
    match = next((m for m in data["fuzzyMatches"] if m["code"] == "NVDA.US"), None)
    assert match is not None
    assert match["watchlist"] == "fuzzy.yaml"


def test_path_traversal_blocked(client):
    """Blocks path traversal attempts."""
    # Encoded path to bypass Starlette URL normalization
    resp = client.put("/api/watchlists/%2E%2E/%2E%2E/etc/passwd.yaml", json={
        "name": "hack",
        "items": [],
    })
    assert resp.status_code == 400


def test_save_watchlist_preserves_all_items_after_edit(client):
    """PUT with modified items preserves all items correctly (inline edit round-trip)."""
    client.put("/api/watchlists/edit_test.yaml", json={
        "name": "Edit_Test",
        "items": [
            {"code": "AAPL.US", "name": "Apple", "tags": ["tech"]},
            {"code": "NVDA.US", "name": "Nvidia", "tags": ["tech"]},
            {"code": "TSLA.US", "name": "Tesla", "tags": ["EV"]},
        ],
    })

    resp = client.get("/api/watchlists/edit_test.yaml")
    data = resp.json()
    items = data["items"]
    assert len(items) == 3

    items[1]["name"] = "NVIDIA Corp"
    items[1]["tags"] = ["tech", "AI"]

    resp = client.put("/api/watchlists/edit_test.yaml", json={
        "name": data["name"],
        "description": data.get("description", ""),
        "items": items,
    })
    assert resp.status_code == 201

    resp = client.get("/api/watchlists/edit_test.yaml")
    data = resp.json()
    nvda = next(i for i in data["items"] if i["code"] == "NVDA.US")
    assert nvda["name"] == "NVIDIA Corp"
    assert "AI" in nvda["tags"]
    assert "tech" in nvda["tags"]
    aapl = next(i for i in data["items"] if i["code"] == "AAPL.US")
    assert aapl["name"] == "Apple"
    assert "AI" not in aapl["tags"]
    assert data["kind"] == "custom"
    assert data["readonly"] is False


def test_index_watchlist_readonly_metadata_and_refresh_endpoints(client, tmp_path):
    """Built-in index watchlists expose index metadata, block edits, and allow refresh."""
    wl_dir = tmp_path / "watchlists"
    (wl_dir / "hushen_300.yaml").write_text(
        yaml.dump(
            {
                "name": "沪深300_Components",
                "description": "HS 300",
                "updated_at": "2025-01-01T00:00:00Z",
                "items": [{"code": "600519.SH", "name": "贵州茅台", "tags": ["沪深300"]}],
            },
            sort_keys=False,
            allow_unicode=True,
        ),
        encoding="utf-8",
    )

    listing = client.get("/api/watchlists").json()
    hs300 = next(w for w in listing if w["filename"] == "hushen_300.yaml")
    assert hs300["kind"] == "index"
    assert hs300["readonly"] is True
    assert hs300["market"] == "CN"
    assert hs300["updateRecommended"] is True

    # Manual PUT/DELETE on built-in index watchlist must be rejected with 403
    put_resp = client.put(
        "/api/watchlists/hushen_300.yaml",
        json={"name": "hack", "items": []},
    )
    assert put_resp.status_code == 403

    del_resp = client.delete("/api/watchlists/hushen_300.yaml")
    assert del_resp.status_code == 403

    # Refreshing a custom watchlist returns 400
    assert client.post("/api/watchlists/custom.yaml/refresh").status_code == 400

    # Single-index refresh succeeds and forwards summary
    with patch(
        "quantflow.web.api.watchlists.refresh_index_watchlist",
        return_value={
            "ok": True,
            "filename": "hushen_300.yaml",
            "name": "沪深300_Components",
            "itemCount": 300,
            "previousCount": 1,
            "addedCount": 299,
            "removedCount": 0,
            "updatedAt": "2026-12-10T09:00:00Z",
            "error": None,
        },
    ) as mock_single:
        r_single = client.post("/api/watchlists/hushen_300.yaml/refresh")
        assert r_single.status_code == 200
        assert r_single.json()["itemCount"] == 300
        mock_single.assert_called_once_with("hushen_300.yaml", wl_dir)

    # Global refresh endpoint succeeds
    with patch(
        "quantflow.web.api.watchlists.refresh_all_index_watchlists",
        return_value={"success": True, "total": 7, "succeeded": 7, "failed": 0, "results": []},
    ) as mock_all:
        r_all = client.post("/api/watchlists/refresh-indices")
        assert r_all.status_code == 200
        assert r_all.json()["succeeded"] == 7
        mock_all.assert_called_once_with(wl_dir)
