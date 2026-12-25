"""Merkle tree over chunk content-addresses, with inclusion proofs.

Leaf hash     = SHA-256(0x00 || chunk_id)
Internal hash = SHA-256(0x01 || left || right)

The 0x00/0x01 domain separation prevents second-preimage tricks where an
internal node is presented as a leaf. When a level has an odd number of
nodes the last node is duplicated (Bitcoin-style), which keeps proof
verification a simple fold.

An inclusion proof for chunk i is the list of sibling hashes on the path
from leaf i to the root: O(log2 n) hashes, so a verifier who trusts only
the 32-byte root can check a chunk of a multi-megabyte file with a few
hundred bytes of proof.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

EMPTY_ROOT = hashlib.sha256(b"merkle-dag-store:empty").hexdigest()


def _leaf(chunk_id_hex: str) -> bytes:
    return hashlib.sha256(b"\x00" + bytes.fromhex(chunk_id_hex)).digest()


def _node(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


def _levels(chunk_ids: list[str]) -> list[list[bytes]]:
    if not chunk_ids:
        return []
    level = [_leaf(c) for c in chunk_ids]
    levels = [level]
    while len(level) > 1:
        if len(level) % 2:
            level = level + [level[-1]]
        level = [_node(level[i], level[i + 1]) for i in range(0, len(level), 2)]
        levels.append(level)
    return levels


def merkle_root(chunk_ids: list[str]) -> str:
    """Hex Merkle root committing to the ordered list of chunk ids."""
    if not chunk_ids:
        return EMPTY_ROOT
    return _levels(chunk_ids)[-1][0].hex()


@dataclass(frozen=True)
class ProofStep:
    sibling_hex: str
    sibling_is_left: bool


@dataclass(frozen=True)
class InclusionProof:
    chunk_index: int
    chunk_count: int
    steps: tuple[ProofStep, ...]

    @property
    def size_bytes(self) -> int:
        """Wire size: 32 bytes per sibling hash + 8 bytes of indices."""
        return 32 * len(self.steps) + 8


def prove(chunk_ids: list[str], index: int) -> InclusionProof:
    """Build an inclusion proof for chunk_ids[index]."""
    if not 0 <= index < len(chunk_ids):
        raise IndexError(f"chunk index {index} out of range for {len(chunk_ids)} chunks")
    levels = _levels(chunk_ids)
    steps: list[ProofStep] = []
    idx = index
    for level in levels[:-1]:
        padded = level + [level[-1]] if len(level) % 2 else level
        if idx % 2 == 0:
            steps.append(ProofStep(padded[idx + 1].hex(), sibling_is_left=False))
        else:
            steps.append(ProofStep(padded[idx - 1].hex(), sibling_is_left=True))
        idx //= 2
    return InclusionProof(index, len(chunk_ids), tuple(steps))


def verify_proof(root_hex: str, chunk_id_hex: str, proof: InclusionProof) -> bool:
    """Fold the proof from the leaf up and compare against the root."""
    if proof.chunk_count <= 0 or not 0 <= proof.chunk_index < proof.chunk_count:
        return False
    # Expected proof length for this chunk count; reject truncated proofs.
    expected, n = 0, proof.chunk_count
    while n > 1:
        n = (n + 1) // 2
        expected += 1
    if len(proof.steps) != expected:
        return False
    cur = _leaf(chunk_id_hex)
    idx = proof.chunk_index
    for step in proof.steps:
        try:
            sibling = bytes.fromhex(step.sibling_hex)
        except ValueError:
            return False
        if len(sibling) != 32:
            return False
        # The claimed side must match the index bit at this level.
        if step.sibling_is_left != (idx % 2 == 1):
            return False
        cur = _node(sibling, cur) if step.sibling_is_left else _node(cur, sibling)
        idx //= 2
    return cur.hex() == root_hex
