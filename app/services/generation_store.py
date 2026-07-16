from __future__ import annotations

import json
import os
import threading
from pathlib import Path


class JsonGenerationStore:
    """Small immutable JSON store with an atomic index.

    It is intentionally simple for the assignment. A production deployment should use
    MongoDB or another transactional document store once concurrent writes matter.
    """

    def __init__(self, root: Path):
        self.root = Path(root)
        self.generations_dir = self.root / "generations"
        self.index_path = self.root / "index.json"
        self.generations_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        if not self.index_path.exists():
            self._atomic_write(self.index_path, {"selection": {}, "node": {}, "fingerprint": {}})

    def save(self, record: dict) -> None:
        generation_id = record["generation_id"]
        path = self.generations_dir / f"{generation_id}.json"
        with self._lock:
            if path.exists():
                raise ValueError(f"Generation '{generation_id}' already exists.")
            self._atomic_write(path, record)
            index = self._read_index()
            selection_id = record["selection_id"]
            index["selection"].setdefault(selection_id, []).append(generation_id)
            for source in record.get("source_snapshots", []):
                index["node"].setdefault(source["node_id"], []).append(generation_id)
                index["node"].setdefault(source["logical_node_id"], []).append(generation_id)
            if record.get("status") == "completed":
                index["fingerprint"][record["input_fingerprint"]] = generation_id
            self._atomic_write(self.index_path, index)

    def get(self, generation_id: str) -> dict | None:
        path = self.generations_dir / f"{generation_id}.json"
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def find_by_fingerprint(self, fingerprint: str) -> dict | None:
        generation_id = self._read_index().get("fingerprint", {}).get(fingerprint)
        return self.get(generation_id) if generation_id else None

    def list_by_selection(self, selection_id: str) -> list[dict]:
        ids = self._read_index().get("selection", {}).get(selection_id, [])
        return [record for generation_id in ids if (record := self.get(generation_id)) is not None]

    def list_by_node(self, node_or_logical_id: str) -> list[dict]:
        ids = self._read_index().get("node", {}).get(node_or_logical_id, [])
        seen: set[str] = set()
        output: list[dict] = []
        for generation_id in ids:
            if generation_id in seen:
                continue
            seen.add(generation_id)
            record = self.get(generation_id)
            if record:
                output.append(record)
        return output

    def _read_index(self) -> dict:
        try:
            return json.loads(self.index_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {"selection": {}, "node": {}, "fingerprint": {}}

    @staticmethod
    def _atomic_write(path: Path, payload: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)
