from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import Document, DocumentVersion, NodeVersion, Selection
from app.schemas import (
    ChangeResponse,
    DocumentSummary,
    GenerateRequest,
    GenerationResponse,
    IngestionResponse,
    NodeDetail,
    NodeSummary,
    SelectionCreate,
    SelectionItemResponse,
    SelectionResponse,
    VersionSummary,
)
from app.services.llm import GenerationValidationError
from app.services.versioning import lightweight_diff, resolve_version

router = APIRouter(prefix="/api/v1")


def node_summary(node: NodeVersion) -> NodeSummary:
    return NodeSummary(
        id=node.id,
        logical_node_id=node.logical_node_id,
        version_id=node.version_id,
        heading=node.heading,
        level=node.level,
        content_hash=node.content_hash,
        changed_from_previous=node.changed_from_previous,
        position=node.position,
    )


def selection_response(selection: Selection) -> SelectionResponse:
    items = sorted(selection.items, key=lambda item: item.ordinal)
    return SelectionResponse(
        id=selection.id,
        name=selection.name,
        created_at=selection.created_at,
        items=[
            SelectionItemResponse(
                node_id=item.node_id,
                version_id=item.version_id,
                logical_node_id=item.logical_node_id,
                heading=item.heading_snapshot,
                content_hash=item.content_hash_snapshot,
                ordinal=item.ordinal,
            )
            for item in items
        ],
    )


@router.get("/health")
def health() -> dict:
    return {"status": "ok"}


@router.post("/documents/ingest", response_model=IngestionResponse, status_code=status.HTTP_201_CREATED)
async def ingest_document(
    request: Request,
    document_name: Annotated[str, Form(min_length=1)],
    version_label: Annotated[str, Form(min_length=1)],
    file: Annotated[UploadFile, File()],
    db: Session = Depends(get_db),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are accepted.")
    payload = await file.read()
    if not payload.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="The uploaded file does not have a valid PDF header.")
    try:
        result = request.app.state.versioning_service.ingest(
            db,
            document_name=document_name,
            version_label=version_label,
            source_filename=file.filename,
            pdf_bytes=payload,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return IngestionResponse(
        document=DocumentSummary(id=result.document.id, name=result.document.name, slug=result.document.slug),
        version=VersionSummary(
            id=result.version.id,
            version_label=result.version.version_label,
            source_filename=result.version.source_filename,
            source_sha256=result.version.source_sha256,
            created_at=result.version.created_at,
        ),
        node_count=result.node_count,
        matched_logical_nodes=result.matched_logical_nodes,
        new_logical_nodes=result.new_logical_nodes,
        changed_nodes=result.changed_nodes,
        extraction_report=result.extraction_report,
    )


@router.get("/documents", response_model=list[DocumentSummary])
def list_documents(db: Session = Depends(get_db)):
    documents = list(db.scalars(select(Document).order_by(Document.created_at)))
    return [DocumentSummary(id=item.id, name=item.name, slug=item.slug) for item in documents]


@router.get("/documents/{document_id}/versions", response_model=list[VersionSummary])
def list_versions(document_id: str, db: Session = Depends(get_db)):
    if db.get(Document, document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    versions = list(
        db.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.created_at)
        )
    )
    return [
        VersionSummary(
            id=item.id,
            version_label=item.version_label,
            source_filename=item.source_filename,
            source_sha256=item.source_sha256,
            created_at=item.created_at,
        )
        for item in versions
    ]


@router.get("/documents/{document_id}/sections", response_model=list[NodeSummary])
def list_top_level_sections(
    document_id: str,
    version: str | None = Query(default="latest"),
    db: Session = Depends(get_db),
):
    resolved = resolve_version(db, document_id, version)
    if resolved is None:
        raise HTTPException(status_code=404, detail="Document version not found.")
    nodes = list(
        db.scalars(
            select(NodeVersion)
            .where(and_(NodeVersion.version_id == resolved.id, NodeVersion.parent_node_id.is_(None)))
            .order_by(NodeVersion.position)
        )
    )
    return [node_summary(node) for node in nodes]


@router.get("/nodes/{node_id}", response_model=NodeDetail)
def get_node(node_id: str, include_children: bool = True, db: Session = Depends(get_db)):
    node = db.get(NodeVersion, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail="Node not found.")
    children = sorted(node.children, key=lambda item: item.position) if include_children else []
    return NodeDetail(
        **node_summary(node).model_dump(),
        parent_node_id=node.parent_node_id,
        body_text=node.body_text,
        full_text=f"{node.heading}\n{node.body_text}".strip(),
        path_key=node.path_key,
        page_start=node.page_start,
        page_end=node.page_end,
        extraction_method=node.extraction_method,
        children=[node_summary(child) for child in children],
    )


@router.get("/documents/{document_id}/search", response_model=list[NodeSummary])
def search_nodes(
    document_id: str,
    q: str = Query(min_length=1),
    version: str | None = Query(default="latest"),
    db: Session = Depends(get_db),
):
    resolved = resolve_version(db, document_id, version)
    if resolved is None:
        raise HTTPException(status_code=404, detail="Document version not found.")
    pattern = f"%{q}%"
    nodes = list(
        db.scalars(
            select(NodeVersion)
            .where(
                and_(
                    NodeVersion.version_id == resolved.id,
                    or_(NodeVersion.heading.ilike(pattern), NodeVersion.body_text.ilike(pattern)),
                )
            )
            .order_by(NodeVersion.position)
        )
    )
    return [node_summary(node) for node in nodes]


@router.get("/nodes/{node_id}/changes", response_model=ChangeResponse)
def node_changes(
    node_id: str,
    compare_to: str = Query(default="latest"),
    db: Session = Depends(get_db),
):
    source = db.get(NodeVersion, node_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Node not found.")
    source_version = db.get(DocumentVersion, source.version_id)
    if source_version is None:
        raise HTTPException(status_code=500, detail="Source version is missing.")
    target_version = resolve_version(db, source_version.document_id, compare_to)
    if target_version is None:
        raise HTTPException(status_code=404, detail="Comparison version not found.")
    target = db.scalar(
        select(NodeVersion).where(
            and_(
                NodeVersion.version_id == target_version.id,
                NodeVersion.logical_node_id == source.logical_node_id,
            )
        )
    )
    if target is None:
        return ChangeResponse(
            node_id=source.id,
            logical_node_id=source.logical_node_id,
            compared_from_version=source_version.version_label,
            compared_to_version=target_version.version_label,
            changed=True,
            missing_in_target=True,
            old_hash=source.content_hash,
            diff_summary="The logical node is not present in the target version.",
        )
    changed = source.content_hash != target.content_hash
    return ChangeResponse(
        node_id=source.id,
        logical_node_id=source.logical_node_id,
        compared_from_version=source_version.version_label,
        compared_to_version=target_version.version_label,
        changed=changed,
        old_hash=source.content_hash,
        new_hash=target.content_hash,
        diff_summary=(
            lightweight_diff(f"{source.heading}\n{source.body_text}", f"{target.heading}\n{target.body_text}")
            if changed
            else None
        ),
    )


@router.post("/selections", response_model=SelectionResponse, status_code=status.HTTP_201_CREATED)
def create_selection(payload: SelectionCreate, request: Request, db: Session = Depends(get_db)):
    try:
        selection = request.app.state.selection_service.create(db, name=payload.name, node_ids=payload.node_ids)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return selection_response(selection)


@router.get("/selections/{selection_id}", response_model=SelectionResponse)
def get_selection(selection_id: str, db: Session = Depends(get_db)):
    selection = db.get(Selection, selection_id)
    if selection is None:
        raise HTTPException(status_code=404, detail="Selection not found.")
    return selection_response(selection)


@router.post("/selections/{selection_id}/generate", response_model=GenerationResponse)
def generate_test_cases(
    selection_id: str,
    payload: GenerateRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    try:
        record = request.app.state.generation_service.generate(
            db, selection_id=selection_id, force_regenerate=payload.force_regenerate
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except GenerationValidationError as exc:
        raise HTTPException(status_code=502, detail=f"LLM output remained invalid after retries: {exc}") from exc
    return request.app.state.staleness_service.decorate(db, record)


@router.get("/generations/{generation_id}", response_model=GenerationResponse)
def get_generation(generation_id: str, request: Request, db: Session = Depends(get_db)):
    record = request.app.state.generation_store.get(generation_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Generation not found.")
    return request.app.state.staleness_service.decorate(db, record)


@router.get("/selections/{selection_id}/generations", response_model=list[GenerationResponse])
def generations_by_selection(selection_id: str, request: Request, db: Session = Depends(get_db)):
    records = request.app.state.generation_store.list_by_selection(selection_id)
    return [request.app.state.staleness_service.decorate(db, item) for item in records]


@router.get("/nodes/{node_id}/generations", response_model=list[GenerationResponse])
def generations_by_node(node_id: str, request: Request, db: Session = Depends(get_db)):
    node = db.get(NodeVersion, node_id)
    lookup = node.logical_node_id if node else node_id
    records = request.app.state.generation_store.list_by_node(lookup)
    return [request.app.state.staleness_service.decorate(db, item) for item in records]


@router.get("/documents/{document_id}/extraction-report")
def extraction_report(
    document_id: str,
    version: str | None = Query(default="latest"),
    db: Session = Depends(get_db),
):
    resolved = resolve_version(db, document_id, version)
    if resolved is None:
        raise HTTPException(status_code=404, detail="Document version not found.")
    return json.loads(resolved.extraction_report_json)
