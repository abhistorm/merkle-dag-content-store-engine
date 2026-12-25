"""Content-addressed store: chunks keyed by SHA-256 of their bytes.

A file is stored as a *manifest*: the ordered list of its chunk ids plus
the Merkle root over them. Identical chunks (within a file, across files,
or across versions of a file) are stored exactly once -- that is the
deduplication. Because the address is the hash, any silent corruption of
a stored chunk is detectable by re-hashing, and the manifest tells us
exactly which chunk positions are affected (localisation).
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from .chunker import DEFAULT_PARAMS, ChunkParams, chunk_bytes
from .merkle import InclusionProof, merkle_root, prove, verify_proof


def content_id(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class CorruptionError(Exception):
    """Raised when stored bytes no longer match their content address."""


@dataclass
class Manifest:
    name: str
    root: str
    chunk_ids: tuple[str, ...]
    size: int


@dataclass
class PutResult:
    manifest: Manifest
    new_chunks: int
    reused_chunks: int
    new_bytes: int


@dataclass
class CorruptionReport:
    name: str
    corrupt_indices: list[int] = field(default_factory=list)
    missing_indices: list[int] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.corrupt_indices and not self.missing_indices


class ContentStore:
    def __init__(self, params: ChunkParams = DEFAULT_PARAMS) -> None:
        self.params = params
        self.chunks: dict[str, bytes] = {}
        self.manifests: dict[str, Manifest] = {}

    # -- write ---------------------------------------------------------
    def put(self, name: str, data: bytes) -> PutResult:
        """Store *data* under *name* (replacing any previous manifest).

        Chunks of a replaced manifest stay in the store until garbage
        collection reclaims the ones nothing references any more.
        """
        pieces = chunk_bytes(data, self.params)
        ids: list[str] = []
        new_chunks = reused = new_bytes = 0
        for piece in pieces:
            cid = content_id(piece)
            ids.append(cid)
            if cid in self.chunks:
                reused += 1
            else:
                self.chunks[cid] = piece
                new_chunks += 1
                new_bytes += len(piece)
        manifest = Manifest(name, merkle_root(ids), tuple(ids), len(data))
        self.manifests[name] = manifest
        return PutResult(manifest, new_chunks, reused, new_bytes)

    # -- read ----------------------------------------------------------
    def get(self, name: str, verify: bool = True) -> bytes:
        """Reassemble a file byte-exactly, verifying every chunk hash."""
        manifest = self.manifests[name]
        out = bytearray()
        for i, cid in enumerate(manifest.chunk_ids):
            piece = self.chunks.get(cid)
            if piece is None:
                raise CorruptionError(f"{name}: chunk {i} ({cid[:12]}...) is missing")
            if verify and content_id(piece) != cid:
                raise CorruptionError(f"{name}: chunk {i} ({cid[:12]}...) is corrupt")
            out += piece
        if len(out) != manifest.size:
            raise CorruptionError(f"{name}: size mismatch {len(out)} != {manifest.size}")
        return bytes(out)

    def delete(self, name: str) -> Manifest:
        return self.manifests.pop(name)

    # -- integrity -----------------------------------------------------
    def verify_manifest(self, name: str) -> CorruptionReport:
        """Localise corruption: which chunk positions are bad/missing."""
        manifest = self.manifests[name]
        report = CorruptionReport(name)
        for i, cid in enumerate(manifest.chunk_ids):
            piece = self.chunks.get(cid)
            if piece is None:
                report.missing_indices.append(i)
            elif content_id(piece) != cid:
                report.corrupt_indices.append(i)
        return report

    def verify_all(self) -> dict[str, CorruptionReport]:
        return {name: self.verify_manifest(name) for name in self.manifests}

    def root_matches(self, name: str) -> bool:
        m = self.manifests[name]
        return merkle_root(list(m.chunk_ids)) == m.root

    # -- proofs --------------------------------------------------------
    def prove_chunk(self, name: str, index: int) -> InclusionProof:
        return prove(list(self.manifests[name].chunk_ids), index)

    @staticmethod
    def verify_chunk(root: str, chunk: bytes, proof: InclusionProof) -> bool:
        return verify_proof(root, content_id(chunk), proof)

    # -- accounting ----------------------------------------------------
    @property
    def stored_bytes(self) -> int:
        return sum(len(c) for c in self.chunks.values())

    @property
    def logical_bytes(self) -> int:
        return sum(m.size for m in self.manifests.values())

    def referenced_chunk_ids(self) -> set[str]:
        refs: set[str] = set()
        for m in self.manifests.values():
            refs.update(m.chunk_ids)
        return refs

    def stats(self) -> dict:
        logical, stored = self.logical_bytes, self.stored_bytes
        return {
            "files": len(self.manifests),
            "unique_chunks": len(self.chunks),
            "logical_bytes": logical,
            "stored_bytes": stored,
            "dedup_ratio": (logical / stored) if stored else 1.0,
            "bytes_saved": logical - stored,
        }
