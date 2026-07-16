from __future__ import annotations

import json
import tempfile
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app



def upload(client: TestClient, filename: str, version: str) -> dict:
    path = ROOT / "data" / filename
    with path.open("rb") as handle:
        response = client.post(
            "/api/v1/documents/ingest",
            data={"document_name": "CardioTrack CT-200 Manual", "version_label": version},
            files={"file": (filename, handle, "application/pdf")},
        )
    response.raise_for_status()
    return response.json()


def main():
    with tempfile.TemporaryDirectory(prefix="ct200-demo-") as temp:
        temp_path = Path(temp)
        settings = Settings(
            database_url=f"sqlite:///{temp_path / 'demo.db'}",
            generated_store_dir=temp_path / "generated",
            llm_provider="mock",
            ocr_enabled=False,
        )
        client = TestClient(create_app(settings))

        v1 = upload(client, "demo_ct200_manual_v1.pdf", "v1")
        document_id = v1["document"]["id"]
        print("V1 ingestion:", json.dumps({k: v1[k] for k in ["node_count", "new_logical_nodes", "changed_nodes"]}, indent=2))

        node = client.get(
            f"/api/v1/documents/{document_id}/search",
            params={"q": "Cuff Pressure Limits", "version": "v1"},
        ).json()[0]
        selection = client.post(
            "/api/v1/selections",
            json={"name": "Pressure safety", "node_ids": [node["id"]]},
        ).json()
        generation = client.post(
            f"/api/v1/selections/{selection['id']}/generate",
            json={"force_regenerate": False},
        ).json()
        print("\nGeneration ID:", generation["generation_id"])
        print("Generated cases:", len(generation["test_cases"]))
        print("Stale before v2:", generation["stale"])

        v2 = upload(client, "demo_ct200_manual_v2.pdf", "v2")
        print("\nV2 ingestion:", json.dumps({k: v2[k] for k in ["node_count", "matched_logical_nodes", "new_logical_nodes", "changed_nodes"]}, indent=2))

        refreshed = client.get(f"/api/v1/generations/{generation['generation_id']}").json()
        print("\nStale after v2:", refreshed["stale"])
        print("Impact:", json.dumps(refreshed["staleness"], indent=2))


if __name__ == "__main__":
    main()
