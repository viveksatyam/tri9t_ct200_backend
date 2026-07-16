from __future__ import annotations

import difflib
import hashlib
import json
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from sqlalchemy import and_, desc, select
from sqlalchemy.orm import Session

from app.models import Document, DocumentVersion, LogicalNode, NodeVersion
from app.services.parser import CT200Parser, ParsedNode


def slugify(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return value or "document"


def lightweight_diff(old: str, new: str, *, max_lines: int = 20) -> str:
    if old == new:
        return "No textual change."
    diff = list(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            fromfile="previous",
            tofile="current",
            lineterm="",
            n=1,
        )
    )
    if not diff:
        return "Content hash changed after whitespace normalization, but no line-level diff was produced."
    clipped = diff[:max_lines]
    if len(diff) > max_lines:
        clipped.append(f"... {len(diff) - max_lines} more diff line(s) omitted")
    return "\n".join(clipped)


@dataclass(slots=True)
class IngestStats:
    document: Document
    version: DocumentVersion
    node_count: int
    matched_logical_nodes: int
    new_logical_nodes: int
    changed_nodes: int
    extraction_report: dict


class VersioningService:
    def __init__(self, parser: CT200Parser):
        self.parser = parser

    def ingest(
        self,
        db: Session,
        *,
        document_name: str,
        version_label: str,
        source_filename: str,
        pdf_bytes: bytes,
    ) -> IngestStats:
        slug = slugify(document_name)
        document = db.scalar(select(Document).where(Document.slug == slug))
        if document is None:
            document = Document(name=document_name, slug=slug)
            db.add(document)
            db.flush()

        existing = db.scalar(
            select(DocumentVersion).where(
                and_(DocumentVersion.document_id == document.id, DocumentVersion.version_label == version_label)
            )
        )
        if existing:
            raise ValueError(f"Version '{version_label}' already exists for document '{document_name}'.")

        parsed = self.parser.parse_pdf(pdf_bytes)
        if not parsed.nodes:
            raise ValueError("The PDF produced no document nodes. Inspect OCR dependencies and extraction warnings.")

        previous = db.scalar(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document.id)
            .order_by(desc(DocumentVersion.created_at))
            .limit(1)
        )
        previous_nodes = []
        if previous:
            previous_nodes = list(
                db.scalars(
                    select(NodeVersion)
                    .where(NodeVersion.version_id == previous.id)
                    .order_by(NodeVersion.position)
                )
            )

        version = DocumentVersion(
            document_id=document.id,
            version_label=version_label,
            source_filename=source_filename,
            source_sha256=hashlib.sha256(pdf_bytes).hexdigest(),
            extraction_report_json=json.dumps(parsed.report, ensure_ascii=False),
        )
        db.add(version)
        db.flush()

        previous_by_parent: dict[str | None, list[NodeVersion]] = {}
        for node in previous_nodes:
            parent_logical = node.parent.logical_node_id if node.parent else None
            previous_by_parent.setdefault(parent_logical, []).append(node)

        parsed_to_persisted: dict[str, NodeVersion] = {}
        used_previous_ids: set[str] = set()
        matched = 0
        created = 0
        changed = 0

        for parsed_node in sorted(parsed.nodes, key=lambda node: node.position):
            persisted_parent = parsed_to_persisted.get(parsed_node.parent_temp_id) if parsed_node.parent_temp_id else None
            parent_logical_id = persisted_parent.logical_node_id if persisted_parent else None
            logical, prior_node = self._match_or_create_logical_node(
                db=db,
                document=document,
                parsed_node=parsed_node,
                parent_logical_id=parent_logical_id,
                candidates=previous_by_parent.get(parent_logical_id, []),
                used_previous_ids=used_previous_ids,
            )
            if prior_node:
                matched += 1
                used_previous_ids.add(prior_node.id)
            else:
                created += 1

            changed_from_previous = prior_node is not None and prior_node.content_hash != parsed_node.content_hash
            if changed_from_previous:
                changed += 1
            node_version = NodeVersion(
                version_id=version.id,
                logical_node_id=logical.id,
                parent_node_id=persisted_parent.id if persisted_parent else None,
                heading=parsed_node.heading,
                normalized_heading=parsed_node.normalized_heading,
                level=parsed_node.level,
                body_text=parsed_node.body_text,
                content_hash=parsed_node.content_hash,
                path_key=parsed_node.path_key,
                occurrence_index=parsed_node.occurrence_index,
                position=parsed_node.position,
                page_start=parsed_node.page_start,
                page_end=parsed_node.page_end,
                extraction_method=parsed_node.extraction_method,
                changed_from_previous=changed_from_previous,
                change_summary=(
                    lightweight_diff(prior_node.full_text if hasattr(prior_node, "full_text") else f"{prior_node.heading}\n{prior_node.body_text}", parsed_node.full_text)
                    if changed_from_previous
                    else None
                ),
            )
            db.add(node_version)
            db.flush()
            parsed_to_persisted[parsed_node.temp_id] = node_version

        db.commit()
        return IngestStats(
            document=document,
            version=version,
            node_count=len(parsed.nodes),
            matched_logical_nodes=matched,
            new_logical_nodes=created,
            changed_nodes=changed,
            extraction_report=parsed.report,
        )

    def _match_or_create_logical_node(
        self,
        *,
        db: Session,
        document: Document,
        parsed_node: ParsedNode,
        parent_logical_id: str | None,
        candidates: list[NodeVersion],
        used_previous_ids: set[str],
    ) -> tuple[LogicalNode, NodeVersion | None]:
        available = [node for node in candidates if node.id not in used_previous_ids]

        exact = [
            node
            for node in available
            if node.normalized_heading == parsed_node.normalized_heading
            and node.occurrence_index == parsed_node.occurrence_index
        ]
        prior = exact[0] if exact else None

        if prior is None:
            same_heading = [node for node in available if node.normalized_heading == parsed_node.normalized_heading]
            if len(same_heading) == 1:
                prior = same_heading[0]

        if prior is None:
            scored = [
                (
                    SequenceMatcher(None, node.normalized_heading, parsed_node.normalized_heading).ratio(),
                    node,
                )
                for node in available
                if node.level == parsed_node.level
            ]
            scored.sort(key=lambda item: item[0], reverse=True)
            if scored and scored[0][0] >= 0.90 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.08):
                prior = scored[0][1]

        if prior is not None:
            logical = db.get(LogicalNode, prior.logical_node_id)
            if logical is None:
                raise RuntimeError("Matched node points to a missing logical node.")
            return logical, prior

        stable_parent = parent_logical_id or "root"
        base_key = f"{stable_parent}/{parsed_node.normalized_heading}#{parsed_node.occurrence_index}"
        stable_key = base_key
        suffix = 2
        while db.scalar(
            select(LogicalNode).where(
                and_(LogicalNode.document_id == document.id, LogicalNode.stable_key == stable_key)
            )
        ):
            stable_key = f"{base_key}-{suffix}"
            suffix += 1
        logical = LogicalNode(document_id=document.id, stable_key=stable_key)
        db.add(logical)
        db.flush()
        return logical, None


def latest_version(db: Session, document_id: str) -> DocumentVersion | None:
    return db.scalar(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == document_id)
        .order_by(desc(DocumentVersion.created_at))
        .limit(1)
    )


def resolve_version(db: Session, document_id: str, version: str | None) -> DocumentVersion | None:
    if version in {None, "latest"}:
        return latest_version(db, document_id)
    by_id = db.get(DocumentVersion, version)
    if by_id and by_id.document_id == document_id:
        return by_id
    return db.scalar(
        select(DocumentVersion).where(
            and_(DocumentVersion.document_id == document_id, DocumentVersion.version_label == version)
        )
    )
