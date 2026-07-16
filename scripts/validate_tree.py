from __future__ import annotations

import argparse
from collections import Counter

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import build_session_factory
from app.models import DocumentVersion, NodeVersion


def main():
    parser = argparse.ArgumentParser(description="Print suspicious hierarchy cases for a stored version.")
    parser.add_argument("version", help="Version ID or version label")
    args = parser.parse_args()

    _, session_factory = build_session_factory(get_settings().database_url)
    with session_factory() as db:
        version = db.get(DocumentVersion, args.version)
        if version is None:
            version = db.scalar(select(DocumentVersion).where(DocumentVersion.version_label == args.version))
        if version is None:
            raise SystemExit("Version not found")
        nodes = list(
            db.scalars(
                select(NodeVersion)
                .where(NodeVersion.version_id == version.id)
                .order_by(NodeVersion.position)
            )
        )
        headings = Counter((node.parent_node_id, node.normalized_heading) for node in nodes)
        print(f"Version: {version.version_label} | Nodes: {len(nodes)}")
        for node in nodes:
            flags = []
            if node.level > 1 and node.parent_node_id is None:
                flags.append("ORPHAN")
            if not node.body_text and not node.children:
                flags.append("EMPTY_LEAF")
            if headings[(node.parent_node_id, node.normalized_heading)] > 1:
                flags.append("DUPLICATE_SIBLING")
            prefix = "  " * max(0, node.level - 1)
            print(f"{node.position:03d} {prefix}{node.heading} [{','.join(flags) or 'ok'}] pages={node.page_start}-{node.page_end}")


if __name__ == "__main__":
    main()
