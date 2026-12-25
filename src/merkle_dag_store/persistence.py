"""On-disk persistence with per-chunk CRC-32 integrity.

Layout inside the target directory:
  chunks.bin      header + records of [chunk_id 32B][len u32][crc32 u32][data]
  manifests.json  name -> {root, chunk_ids, size}, plus chunk params

CRC-32 is a cheap tripwire for torn writes / bit rot on load; the real
integrity guarantee still comes from SHA-256 content addressing, which
is re-checked for every chunk as it is loaded. A record failing either
check is reported and skipped, so the damage shows up as a precise
"missing chunk" in verify_manifest instead of silent bad data.
"""
from __future__ import annotations

import json
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from .chunker import ChunkParams
from .store import ContentStore, Manifest, content_id

MAGIC = b"MDAGST01"
_RECORD = struct.Struct(">32sII")  # chunk id, length, crc32


@dataclass
class LoadReport:
    chunks_loaded: int = 0
    corrupt_records: list[str] = field(default_factory=list)
    manifests_loaded: int = 0


def save_store(store: ContentStore, directory: str | Path) -> Path:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with open(directory / "chunks.bin", "wb") as fh:
        fh.write(MAGIC)
        fh.write(struct.pack(">I", len(store.chunks)))
        for cid, data in sorted(store.chunks.items()):
            fh.write(_RECORD.pack(bytes.fromhex(cid), len(data), zlib.crc32(data)))
            fh.write(data)
    meta = {
        "params": {
            "min_size": store.params.min_size,
            "avg_size": store.params.avg_size,
            "max_size": store.params.max_size,
        },
        "manifests": {
            name: {"root": m.root, "chunk_ids": list(m.chunk_ids), "size": m.size}
            for name, m in store.manifests.items()
        },
    }
    (directory / "manifests.json").write_text(json.dumps(meta, indent=2))
    return directory


def load_store(directory: str | Path) -> tuple[ContentStore, LoadReport]:
    directory = Path(directory)
    meta = json.loads((directory / "manifests.json").read_text())
    store = ContentStore(ChunkParams(**meta["params"]))
    report = LoadReport()

    blob = (directory / "chunks.bin").read_bytes()
    if blob[: len(MAGIC)] != MAGIC:
        raise ValueError("not a merkle-dag store (bad magic)")
    offset = len(MAGIC)
    (count,) = struct.unpack_from(">I", blob, offset)
    offset += 4
    for _ in range(count):
        raw_id, length, crc = _RECORD.unpack_from(blob, offset)
        offset += _RECORD.size
        data = blob[offset : offset + length]
        offset += length
        cid = raw_id.hex()
        if len(data) != length or zlib.crc32(data) != crc or content_id(data) != cid:
            report.corrupt_records.append(cid)
            continue
        store.chunks[cid] = data
        report.chunks_loaded += 1

    for name, m in meta["manifests"].items():
        store.manifests[name] = Manifest(
            name, m["root"], tuple(m["chunk_ids"]), m["size"]
        )
        report.manifests_loaded += 1
    return store, report
