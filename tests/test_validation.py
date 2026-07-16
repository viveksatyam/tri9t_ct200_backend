import json

import pytest

from app.schemas import TestCaseBatch as OutputBatch
from app.services.llm import GenerationService


def test_json_extractor_accepts_fenced_json():
    raw = "```json\n" + json.dumps({"test_cases": []}) + "\n```"
    assert GenerationService._parse_json(raw) == {"test_cases": []}


def test_structured_output_rejects_fewer_than_three_cases():
    with pytest.raises(Exception):
        OutputBatch.model_validate(
            {
                "test_cases": [
                    {
                        "id": "TC-1",
                        "title": "One test",
                        "objective": "Check one requirement",
                        "preconditions": [],
                        "steps": ["Perform the check"],
                        "expected_result": "Requirement is met",
                        "source_node_ids": ["node-1"],
                        "priority": "medium",
                    }
                ]
            }
        )
