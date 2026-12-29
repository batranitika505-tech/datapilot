from collections import defaultdict, deque
from typing import Sequence
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.schema_metadata import DiscoveredRelationship
from app.schemas.context import JoinHopItem, JoinPathItem
from app.services.connection import get_connection


def _full_name(schema_name: str, table_name: str) -> str:
    return f"{schema_name}.{table_name}"


def discover_join_paths(
    db: Session,
    connection_id: uuid.UUID,
    source_table: str,
    target_table: str,
    *,
    max_depth: int | None = None,
    max_paths: int = 10,
    relationships: Sequence[DiscoveredRelationship] | None = None,
    skip_connection_check: bool = False,
) -> list[JoinPathItem]:
    """
    Deterministically discover valid foreign-key join paths between two fully qualified
    tables ('schema.table') using bidirectional BFS over confirmed DiscoveredRelationship rows.

    - Preserves exact source/target column pairs (including composite FKs).
    - Prevents cycles by tracking visited tables per path.
    - Stops early once max_paths shortest-first paths are collected.
    """
    if not skip_connection_check:
        get_connection(db, connection_id)
    depth_limit = max_depth if max_depth is not None else settings.CONTEXT_MAX_JOIN_DEPTH
    if depth_limit < 1:
        depth_limit = 1

    if source_table == target_table or max_paths < 1:
        return []

    if relationships is not None:
        rels = list(relationships)
    else:
        rels = list(
            db.execute(
                select(DiscoveredRelationship)
                .where(DiscoveredRelationship.connection_id == connection_id)
                .order_by(
                    DiscoveredRelationship.source_schema.asc(),
                    DiscoveredRelationship.source_table.asc(),
                    DiscoveredRelationship.constraint_name.asc(),
                )
            )
            .scalars()
            .all()
        )

    adj: dict[str, list[tuple[str, JoinHopItem]]] = defaultdict(list)
    for r in rels:
        src = _full_name(r.source_schema, r.source_table)
        tgt = _full_name(r.target_schema, r.target_table)
        adj[src].append(
            (
                tgt,
                JoinHopItem(
                    source_table=src,
                    target_table=tgt,
                    source_columns=list(r.source_columns or []),
                    target_columns=list(r.target_columns or []),
                    constraint_name=r.constraint_name,
                    direction="outgoing",
                ),
            )
        )
        adj[tgt].append(
            (
                src,
                JoinHopItem(
                    source_table=tgt,
                    target_table=src,
                    source_columns=list(r.target_columns or []),
                    target_columns=list(r.source_columns or []),
                    constraint_name=r.constraint_name,
                    direction="incoming",
                ),
            )
        )

    # Sort adjacency deterministically
    for node in adj:
        adj[node].sort(key=lambda item: (item[0], item[1].constraint_name, item[1].direction))

    found_paths: list[list[JoinHopItem]] = []
    seen_signatures: set[tuple[tuple[str, str, str], ...]] = set()

    queue: deque[tuple[str, list[JoinHopItem], set[str]]] = deque()
    queue.append((source_table, [], {source_table}))

    while queue and len(found_paths) < max_paths:
        current, hops, visited = queue.popleft()
        if len(hops) >= depth_limit:
            continue

        for next_node, hop in adj.get(current, ()):
            if next_node in visited:
                continue
            new_hops = [*hops, hop]
            if next_node == target_table:
                sig = tuple((h.source_table, h.target_table, h.constraint_name) for h in new_hops)
                if sig not in seen_signatures:
                    seen_signatures.add(sig)
                    found_paths.append(new_hops)
                    if len(found_paths) >= max_paths:
                        break
            elif len(new_hops) < depth_limit:
                queue.append((next_node, new_hops, visited | {next_node}))

    # Rank deterministically: shorter path first, then lexicographical signature
    found_paths.sort(
        key=lambda path: (
            len(path),
            tuple((h.source_table, h.target_table, h.constraint_name) for h in path),
        )
    )

    results: list[JoinPathItem] = []
    for path in found_paths[:max_paths]:
        score = round(1.0 / len(path), 4)
        results.append(
            JoinPathItem(
                source_table=source_table,
                target_table=target_table,
                path_length=len(path),
                score=score,
                relationships=path,
            )
        )
    return results
