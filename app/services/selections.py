from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import NodeVersion, Selection, SelectionItem


class SelectionService:
    def create(self, db: Session, *, name: str, node_ids: list[str]) -> Selection:
        nodes = list(db.scalars(select(NodeVersion).where(NodeVersion.id.in_(node_ids))))
        by_id = {node.id: node for node in nodes}
        missing = [node_id for node_id in node_ids if node_id not in by_id]
        if missing:
            raise ValueError(f"Unknown node ID(s): {', '.join(missing)}")

        document_ids = {node.version.document_id for node in nodes}
        if len(document_ids) != 1:
            raise ValueError("A selection may only contain nodes from one document.")

        selection = Selection(name=name)
        db.add(selection)
        db.flush()
        for ordinal, node_id in enumerate(node_ids, start=1):
            node = by_id[node_id]
            item = SelectionItem(
                selection_id=selection.id,
                node_id=node.id,
                version_id=node.version_id,
                logical_node_id=node.logical_node_id,
                heading_snapshot=node.heading,
                text_snapshot=f"{node.heading}\n{node.body_text}".strip(),
                content_hash_snapshot=node.content_hash,
                ordinal=ordinal,
            )
            db.add(item)
        db.commit()
        db.refresh(selection)
        return selection
