from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone

import httpx
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import Selection
from app.schemas import TestCaseBatch
from app.services.generation_store import JsonGenerationStore


SYSTEM_PROMPT = """You are a senior medical-device QA engineer. Generate concrete, executable test-case ideas only from the supplied source text. Do not invent numeric thresholds or device behavior. Return JSON only, matching the requested schema. Every test case must list the source node IDs that support it."""


class GenerationValidationError(RuntimeError):
    pass


class MockLLMProvider:
    name = "mock"
    model = "deterministic-local-mock"

    def complete(self, *, prompt: str) -> str:
        node_ids = re.findall(r"SOURCE_NODE_ID:\s*([\w-]+)", prompt)
        source = node_ids[:1] or ["unknown"]
        test_cases = []
        titles = [
            "Verify specified normal behavior",
            "Verify boundary or safety response",
            "Verify user-visible error handling",
        ]
        for index, title in enumerate(titles, start=1):
            test_cases.append(
                {
                    "id": f"TC-{index:03d}",
                    "title": title,
                    "objective": "Confirm the selected requirement is implemented without adding unsupported behavior.",
                    "preconditions": ["Device is powered on", "Selected manual section is available to the tester"],
                    "steps": [
                        "Prepare the device according to the selected section.",
                        "Execute the behavior described by the selected source text.",
                        "Observe the device response and recorded result.",
                    ],
                    "expected_result": "The observed behavior matches the selected source text exactly.",
                    "source_node_ids": source,
                    "priority": "high" if index == 2 else "medium",
                }
            )
        return json.dumps({"test_cases": test_cases})


class OpenAICompatibleProvider:
    name = "openai-compatible"

    def __init__(self, settings: Settings):
        self.base_url = settings.llm_base_url.rstrip("/")
        self.api_key = settings.llm_api_key
        self.model = settings.llm_model
        if not self.api_key:
            raise ValueError("LLM_API_KEY is required when LLM_PROVIDER is not 'mock'.")

    def complete(self, *, prompt: str) -> str:
        response = httpx.post(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            json={
                "model": self.model,
                "temperature": 0.1,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                "response_format": {"type": "json_object"},
            },
            timeout=60.0,
        )
        response.raise_for_status()
        payload = response.json()
        return payload["choices"][0]["message"]["content"]


class GenerationService:
    def __init__(self, settings: Settings, store: JsonGenerationStore):
        self.settings = settings
        self.store = store
        self.provider = MockLLMProvider() if settings.llm_provider.lower() == "mock" else OpenAICompatibleProvider(settings)

    def generate(self, db: Session, *, selection_id: str, force_regenerate: bool = False) -> dict:
        selection = db.get(Selection, selection_id)
        if selection is None:
            raise ValueError(f"Selection '{selection_id}' was not found.")
        items = sorted(selection.items, key=lambda item: item.ordinal)
        snapshots = [
            {
                "node_id": item.node_id,
                "logical_node_id": item.logical_node_id,
                "version_id": item.version_id,
                "heading": item.heading_snapshot,
                "content_hash": item.content_hash_snapshot,
            }
            for item in items
        ]
        fingerprint_payload = {
            "selection_id": selection.id,
            "sources": snapshots,
            "provider": self.provider.name,
            "model": self.provider.model,
            "prompt_version": "v1",
        }
        fingerprint = hashlib.sha256(
            json.dumps(fingerprint_payload, sort_keys=True).encode("utf-8")
        ).hexdigest()
        if not force_regenerate:
            existing = self.store.find_by_fingerprint(fingerprint)
            if existing:
                return existing

        prompt = self._build_prompt(selection.name, items)
        raw_response = ""
        warnings: list[str] = []
        error: str | None = None
        batch: TestCaseBatch | None = None
        attempts = self.settings.llm_max_retries + 1

        for attempt in range(1, attempts + 1):
            try:
                attempt_prompt = prompt
                if attempt > 1:
                    attempt_prompt += (
                        "\n\nYour previous response failed validation. Return one valid JSON object only. "
                        f"Validation issue: {error}."
                    )
                raw_response = self.provider.complete(prompt=attempt_prompt)
                payload = self._parse_json(raw_response)
                batch = TestCaseBatch.model_validate(payload)
                valid_source_ids = {item.node_id for item in items}
                for test_case in batch.test_cases:
                    unknown = set(test_case.source_node_ids) - valid_source_ids
                    if unknown:
                        raise ValueError(f"Unknown source_node_ids in LLM output: {sorted(unknown)}")
                break
            except (ValidationError, ValueError, KeyError, json.JSONDecodeError, httpx.HTTPError) as exc:
                error = str(exc)
                warnings.append(f"Attempt {attempt} failed structured-output validation: {error}")
                batch = None

        record = {
            "generation_id": str(uuid.uuid4()),
            "selection_id": selection.id,
            "status": "completed" if batch else "failed",
            "provider": self.provider.name,
            "model": self.provider.model,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "input_fingerprint": fingerprint,
            "source_snapshots": snapshots,
            "test_cases": [item.model_dump() for item in batch.test_cases] if batch else [],
            "validation_warnings": warnings,
            "error": None if batch else (error or "Unknown generation failure"),
            "raw_response": raw_response,
        }
        self.store.save(record)
        if batch is None:
            raise GenerationValidationError(record["error"])
        return record

    @staticmethod
    def _build_prompt(selection_name: str, items) -> str:
        schema = TestCaseBatch.model_json_schema()
        sections = []
        for item in items:
            sections.append(
                f"SOURCE_NODE_ID: {item.node_id}\n"
                f"HEADING: {item.heading_snapshot}\n"
                f"CONTENT_HASH: {item.content_hash_snapshot}\n"
                f"TEXT:\n{item.text_snapshot}"
            )
        return (
            f"Selection: {selection_name}\n\n"
            "Generate 3 to 5 QA test-case ideas. Include normal, boundary/safety, and negative/error behavior when supported. "
            "Do not infer requirements that are absent. Each step must be repeatable.\n\n"
            f"JSON_SCHEMA:\n{json.dumps(schema)}\n\n"
            f"SOURCES:\n{'\n\n---\n\n'.join(sections)}"
        )

    @staticmethod
    def _parse_json(raw: str) -> dict:
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            start = cleaned.find("{")
            end = cleaned.rfind("}")
            if start == -1 or end == -1 or end <= start:
                raise
            return json.loads(cleaned[start : end + 1])
