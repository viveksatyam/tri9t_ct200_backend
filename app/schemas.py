from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class VersionSummary(BaseModel):
    id: str
    version_label: str
    source_filename: str
    source_sha256: str
    created_at: datetime


class DocumentSummary(BaseModel):
    id: str
    name: str
    slug: str


class NodeSummary(BaseModel):
    id: str
    logical_node_id: str
    version_id: str
    heading: str
    level: int
    content_hash: str
    changed_from_previous: bool
    position: int


class NodeDetail(NodeSummary):
    parent_node_id: str | None
    body_text: str
    full_text: str
    path_key: str
    page_start: int | None
    page_end: int | None
    extraction_method: str
    children: list[NodeSummary] = Field(default_factory=list)


class IngestionResponse(BaseModel):
    document: DocumentSummary
    version: VersionSummary
    node_count: int
    matched_logical_nodes: int
    new_logical_nodes: int
    changed_nodes: int
    extraction_report: dict


class ChangeResponse(BaseModel):
    node_id: str
    logical_node_id: str
    compared_from_version: str
    compared_to_version: str
    changed: bool
    missing_in_target: bool = False
    old_hash: str
    new_hash: str | None = None
    diff_summary: str | None = None


class SelectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    node_ids: list[str] = Field(min_length=1)

    @field_validator("node_ids")
    @classmethod
    def unique_nodes(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("node_ids must not contain duplicates")
        return value


class SelectionItemResponse(BaseModel):
    node_id: str
    version_id: str
    logical_node_id: str
    heading: str
    content_hash: str
    ordinal: int


class SelectionResponse(BaseModel):
    id: str
    name: str
    created_at: datetime
    items: list[SelectionItemResponse]


class TestCaseIdea(BaseModel):
    id: str = Field(min_length=1)
    title: str = Field(min_length=3)
    objective: str = Field(min_length=3)
    preconditions: list[str] = Field(default_factory=list)
    steps: list[str] = Field(min_length=1)
    expected_result: str = Field(min_length=3)
    source_node_ids: list[str] = Field(min_length=1)
    priority: Literal["low", "medium", "high", "critical"] = "medium"


class TestCaseBatch(BaseModel):
    test_cases: list[TestCaseIdea] = Field(min_length=3, max_length=5)


class GenerateRequest(BaseModel):
    force_regenerate: bool = False


class SourceSnapshot(BaseModel):
    node_id: str
    logical_node_id: str
    version_id: str
    heading: str
    content_hash: str


class StaleSource(BaseModel):
    logical_node_id: str
    source_node_id: str
    heading: str
    status: Literal["unchanged", "changed", "missing"]
    old_hash: str
    latest_hash: str | None = None
    latest_node_id: str | None = None
    diff_summary: str | None = None


class GenerationResponse(BaseModel):
    generation_id: str
    selection_id: str
    status: Literal["completed", "failed"]
    provider: str
    model: str
    created_at: datetime
    input_fingerprint: str
    source_snapshots: list[SourceSnapshot]
    test_cases: list[TestCaseIdea] = Field(default_factory=list)
    validation_warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    stale: bool = False
    staleness: list[StaleSource] = Field(default_factory=list)
