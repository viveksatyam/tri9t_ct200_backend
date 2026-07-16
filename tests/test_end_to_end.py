from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


ROOT = Path(__file__).resolve().parents[1]


def build_client(tmp_path):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        generated_store_dir=tmp_path / "generated",
        llm_provider="mock",
        ocr_enabled=False,
    )
    return TestClient(create_app(settings))


def ingest(client: TestClient, filename: str, version: str):
    path = ROOT / "data" / filename
    with path.open("rb") as handle:
        response = client.post(
            "/api/v1/documents/ingest",
            data={"document_name": "CT-200 Manual", "version_label": version},
            files={"file": (filename, handle, "application/pdf")},
        )
    assert response.status_code == 201, response.text
    return response.json()


def test_versioning_selection_generation_and_staleness_flow(tmp_path):
    client = build_client(tmp_path)

    v1 = ingest(client, "demo_ct200_manual_v1.pdf", "v1")
    document_id = v1["document"]["id"]
    assert v1["node_count"] >= 15

    search = client.get(
        f"/api/v1/documents/{document_id}/search",
        params={"q": "Cuff Pressure Limits", "version": "v1"},
    )
    assert search.status_code == 200
    source_node = search.json()[0]

    selection = client.post(
        "/api/v1/selections",
        json={"name": "Pressure safety tests", "node_ids": [source_node["id"]]},
    )
    assert selection.status_code == 201, selection.text
    selection_id = selection.json()["id"]
    pinned_hash = selection.json()["items"][0]["content_hash"]

    generated = client.post(
        f"/api/v1/selections/{selection_id}/generate",
        json={"force_regenerate": False},
    )
    assert generated.status_code == 200, generated.text
    generation = generated.json()
    assert len(generation["test_cases"]) == 3
    assert generation["stale"] is False

    duplicate = client.post(
        f"/api/v1/selections/{selection_id}/generate",
        json={"force_regenerate": False},
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["generation_id"] == generation["generation_id"]

    v2 = ingest(client, "demo_ct200_manual_v2.pdf", "v2")
    assert v2["matched_logical_nodes"] >= 15
    assert v2["new_logical_nodes"] == 1
    assert v2["changed_nodes"] >= 1

    old_selection = client.get(f"/api/v1/selections/{selection_id}")
    assert old_selection.status_code == 200
    assert old_selection.json()["items"][0]["version_id"] == v1["version"]["id"]
    assert old_selection.json()["items"][0]["content_hash"] == pinned_hash

    retrieved = client.get(f"/api/v1/generations/{generation['generation_id']}")
    assert retrieved.status_code == 200, retrieved.text
    stale_generation = retrieved.json()
    assert stale_generation["stale"] is True
    assert stale_generation["staleness"][0]["status"] == "changed"
    diff = stale_generation["staleness"][0]["diff_summary"]
    assert "300" in diff
    assert "280" in diff

    changes = client.get(f"/api/v1/nodes/{source_node['id']}/changes", params={"compare_to": "v2"})
    assert changes.status_code == 200
    assert changes.json()["changed"] is True
