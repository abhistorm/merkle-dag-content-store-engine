"""Mark-and-sweep garbage collection of unreferenced chunks.

Mark:  every chunk id reachable from a live manifest.
Sweep: delete every stored chunk that was not marked.

Safety invariant: a chunk referenced by any live manifest is never
collected, so every live file stays readable after GC. The test-suite
checks this invariant directly, including after overwrites and deletes.
"""
from __future__ import annotations

from dataclasses import dataclass

from .store import ContentStore


@dataclass
class GCReport:
    scanned_chunks: int
    referenced_chunks: int
    collected_chunks: int
    reclaimed_bytes: int
    dry_run: bool


def collect_garbage(store: ContentStore, dry_run: bool = False) -> GCReport:
    referenced = store.referenced_chunk_ids()
    garbage = [cid for cid in store.chunks if cid not in referenced]
    reclaimed = sum(len(store.chunks[cid]) for cid in garbage)
    if not dry_run:
        for cid in garbage:
            del store.chunks[cid]
    return GCReport(
        scanned_chunks=len(store.chunks) + (0 if dry_run else len(garbage)),
        referenced_chunks=len(referenced),
        collected_chunks=len(garbage),
        reclaimed_bytes=reclaimed,
        dry_run=dry_run,
    )
