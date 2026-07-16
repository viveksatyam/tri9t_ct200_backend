from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    versions: Mapped[list["DocumentVersion"]] = relationship(back_populates="document", cascade="all, delete-orphan")


class DocumentVersion(Base):
    __tablename__ = "document_versions"
    __table_args__ = (UniqueConstraint("document_id", "version_label", name="uq_document_version_label"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version_label: Mapped[str] = mapped_column(String(80), nullable=False)
    source_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    extraction_report_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    document: Mapped[Document] = relationship(back_populates="versions")
    nodes: Mapped[list["NodeVersion"]] = relationship(back_populates="version", cascade="all, delete-orphan")


class LogicalNode(Base):
    __tablename__ = "logical_nodes"
    __table_args__ = (UniqueConstraint("document_id", "stable_key", name="uq_document_stable_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    stable_key: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NodeVersion(Base):
    __tablename__ = "node_versions"
    __table_args__ = (UniqueConstraint("version_id", "logical_node_id", name="uq_version_logical_node"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    version_id: Mapped[str] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    logical_node_id: Mapped[str] = mapped_column(ForeignKey("logical_nodes.id", ondelete="CASCADE"), index=True)
    parent_node_id: Mapped[str | None] = mapped_column(ForeignKey("node_versions.id", ondelete="SET NULL"), nullable=True, index=True)

    heading: Mapped[str] = mapped_column(String(500), nullable=False)
    normalized_heading: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    body_text: Mapped[str] = mapped_column(Text, default="")
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    path_key: Mapped[str] = mapped_column(String(1200), nullable=False)
    occurrence_index: Mapped[int] = mapped_column(Integer, default=1)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    page_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extraction_method: Mapped[str] = mapped_column(String(30), default="pdf-text")
    changed_from_previous: Mapped[bool] = mapped_column(Boolean, default=False)
    change_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    version: Mapped[DocumentVersion] = relationship(back_populates="nodes")
    parent: Mapped["NodeVersion | None"] = relationship(remote_side=[id], backref="children")


class Selection(Base):
    __tablename__ = "selections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    items: Mapped[list["SelectionItem"]] = relationship(back_populates="selection", cascade="all, delete-orphan")


class SelectionItem(Base):
    __tablename__ = "selection_items"
    __table_args__ = (UniqueConstraint("selection_id", "node_id", name="uq_selection_node"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    selection_id: Mapped[str] = mapped_column(ForeignKey("selections.id", ondelete="CASCADE"), index=True)
    node_id: Mapped[str] = mapped_column(ForeignKey("node_versions.id", ondelete="RESTRICT"), index=True)
    version_id: Mapped[str] = mapped_column(ForeignKey("document_versions.id", ondelete="RESTRICT"), index=True)
    logical_node_id: Mapped[str] = mapped_column(ForeignKey("logical_nodes.id", ondelete="RESTRICT"), index=True)
    heading_snapshot: Mapped[str] = mapped_column(String(500), nullable=False)
    text_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash_snapshot: Mapped[str] = mapped_column(String(64), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)

    selection: Mapped[Selection] = relationship(back_populates="items")
