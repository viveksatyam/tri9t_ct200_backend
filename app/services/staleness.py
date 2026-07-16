from __future__ import annotations

from sqlalchemy import and_, desc, select
from sqlalchemy.orm import Session

from app.models import DocumentVersion, LogicalNode, NodeVersion
from app.services.versioning import lightweight_diff


class StalenessService:
    def decorate(self, db: Session, record: dict) -> dict:
        staleness = []
        for source in record.get("source_snapshots", []):
            logical = db.get(LogicalNode, source["logical_node_id"])
            if logical is None:
                staleness.append(
                    {
                        "logical_node_id": source["logical_node_id"],
                        "source_node_id": source["node_id"],
                        "heading": source["heading"],
                        "status": "missing",
                        "old_hash": source["content_hash"],
                        "latest_hash": None,
                        "latest_node_id": None,
                        "diff_summary": "Logical node no longer exists in the relational store.",
                    }
                )
                continue

            latest_node = db.scalar(
                select(NodeVersion)
                .join(DocumentVersion, NodeVersion.version_id == DocumentVersion.id)
                .where(
                    and_(
                        NodeVersion.logical_node_id == logical.id,
                        DocumentVersion.document_id == logical.document_id,
                    )
                )
                .order_by(desc(DocumentVersion.created_at))
                .limit(1)
            )
            if latest_node is None:
                status = "missing"
                diff = "The logical node is absent from the latest available version."
                latest_hash = None
                latest_node_id = None
            elif latest_node.content_hash == source["content_hash"]:
                status = "unchanged"
                diff = None
                latest_hash = latest_node.content_hash
                latest_node_id = latest_node.id
            else:
                status = "changed"
                source_node = db.get(NodeVersion, source["node_id"])
                old_text = f"{source['heading']}\n{source_node.body_text}" if source_node else source["heading"]
                new_text = f"{latest_node.heading}\n{latest_node.body_text}"
                diff = lightweight_diff(old_text, new_text)
                latest_hash = latest_node.content_hash
                latest_node_id = latest_node.id

            staleness.append(
                {
                    "logical_node_id": source["logical_node_id"],
                    "source_node_id": source["node_id"],
                    "heading": source["heading"],
                    "status": status,
                    "old_hash": source["content_hash"],
                    "latest_hash": latest_hash,
                    "latest_node_id": latest_node_id,
                    "diff_summary": diff,
                }
            )
        decorated = dict(record)
        decorated["staleness"] = staleness
        decorated["stale"] = any(item["status"] != "unchanged" for item in staleness)
        decorated.pop("raw_response", None)
        return decorated
