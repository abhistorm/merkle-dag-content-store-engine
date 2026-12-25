"""Merkle DAG content-addressed store engine (stdlib core)."""
from .chunker import ChunkParams, chunk_bytes, chunk_fixed
from .gc import GCReport, collect_garbage
from .merkle import InclusionProof, merkle_root, prove, verify_proof
from .persistence import LoadReport, load_store, save_store
from .store import ContentStore, CorruptionError, Manifest, content_id

__all__ = [
    "ChunkParams", "chunk_bytes", "chunk_fixed",
    "GCReport", "collect_garbage",
    "InclusionProof", "merkle_root", "prove", "verify_proof",
    "LoadReport", "load_store", "save_store",
    "ContentStore", "CorruptionError", "Manifest", "content_id",
]
__version__ = "1.0.0"
