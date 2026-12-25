"""Content-defined chunking (CDC) with a Gear rolling hash.

Boundaries are decided by the *content* itself, not by fixed offsets.
That is the property that makes deduplication work across file versions:
inserting a few bytes near the start of a file only disturbs the chunks
around the insertion point; every later boundary re-synchronises, so the
rest of the chunks keep their old content addresses.

Gear hash (as used by FastCDC):  fp = (fp << 1) + GEAR[byte]
A boundary is declared when the top log2(avg_size) bits of fp are all
zero, subject to minimum / maximum chunk-size guards. The top bits are
used deliberately: the low bits of a Gear fingerprint are determined by
only the last few bytes, and on low-entropy text (small alphabet) the
low-bit test almost never fires, so chunks balloon to max_size and
deduplication collapses. The top bits mix the full 64-bit gear values
and stay near-uniform on both text and random data (measured in tests).
"""
from __future__ import annotations

import random
from dataclasses import dataclass

_MASK64 = (1 << 64) - 1

# Deterministic Gear table (fixed seed -> same boundaries on every machine).
_rng = random.Random(0x6EA12)
GEAR = tuple(_rng.getrandbits(64) for _ in range(256))


@dataclass(frozen=True)
class ChunkParams:
    min_size: int = 1024
    avg_size: int = 4096
    max_size: int = 16384

    def __post_init__(self) -> None:
        if not (0 < self.min_size <= self.avg_size <= self.max_size):
            raise ValueError("require 0 < min_size <= avg_size <= max_size")
        if self.avg_size & (self.avg_size - 1):
            raise ValueError("avg_size must be a power of two")

    @property
    def boundary_shift(self) -> int:
        # P(top log2(avg_size) bits all zero) = 1/avg_size.
        return 64 - (self.avg_size.bit_length() - 1)


DEFAULT_PARAMS = ChunkParams()


def chunk_bytes(data: bytes, params: ChunkParams = DEFAULT_PARAMS) -> list[bytes]:
    """Split *data* into content-defined chunks. Concatenation == data."""
    if not data:
        return []
    gear = GEAR
    shift = params.boundary_shift
    min_size, max_size = params.min_size, params.max_size
    chunks: list[bytes] = []
    n = len(data)
    start = 0
    while start < n:
        # Exact fast path: boundaries are only tested after min_size,
        # and bytes older than 64 positions have been shifted completely
        # out of the 64-bit fingerprint, so rolling can start at
        # start + min_size - 64 with identical boundaries.
        scan = max(start, start + min_size - 64)
        end = min(n, start + max_size)
        fp = 0
        cut = end
        for i in range(scan, end):
            fp = ((fp << 1) + gear[data[i]]) & _MASK64
            if i - start + 1 >= min_size and (fp >> shift) == 0:
                cut = i + 1
                break
        chunks.append(data[start:cut])
        start = cut
    return chunks


def chunk_fixed(data: bytes, size: int = 4096) -> list[bytes]:
    """Naive fixed-size chunking, kept only as a comparison baseline.

    A single inserted byte shifts every subsequent boundary, which is
    exactly why fixed chunking deduplicates versioned files badly.
    """
    if size <= 0:
        raise ValueError("size must be positive")
    return [data[i : i + size] for i in range(0, len(data), size)]
