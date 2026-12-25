"""Command-line demo: version a file, prove a chunk, corrupt, GC."""
from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

from .benchmark import edit_document, make_document
from .gc import collect_garbage
from .persistence import load_store, save_store
from .store import ContentStore


def demo() -> int:
    rng = random.Random(7)
    store = ContentStore()
    data = make_document(rng, 96 * 1024)
    for v in range(5):
        if v:
            data = edit_document(rng, data)
        r = store.put(f"notes/v{v}", data)
        print(f"v{v}: root={r.manifest.root[:16]}... chunks={len(r.manifest.chunk_ids)} "
              f"new={r.new_chunks} reused={r.reused_chunks}")
    print("stats:", store.stats())

    manifest = store.manifests["notes/v4"]
    idx = len(manifest.chunk_ids) // 2
    proof = store.prove_chunk("notes/v4", idx)
    chunk = store.chunks[manifest.chunk_ids[idx]]
    print(f"proof for chunk {idx}: {len(proof.steps)} hashes, "
          f"{proof.size_bytes} bytes, verifies="
          f"{ContentStore.verify_chunk(manifest.root, chunk, proof)}")

    # Corrupt one chunk in place and localise the damage.
    cid = manifest.chunk_ids[3]
    original = store.chunks[cid]
    store.chunks[cid] = bytes([original[0] ^ 0xFF]) + original[1:]
    report = store.verify_manifest("notes/v4")
    print(f"after flipping a byte in chunk 3: corrupt_indices={report.corrupt_indices}")
    store.chunks[cid] = original
    print("restored, verify ok:", store.verify_manifest("notes/v4").ok)

    store.delete("notes/v0")
    store.delete("notes/v1")
    print("gc:", collect_garbage(store))
    print("v4 still byte-exact:", store.get("notes/v4") == data)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="merkle-dag-store")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("demo", help="run the self-contained demo")
    p_put = sub.add_parser("put", help="store a file into a store directory")
    p_put.add_argument("store_dir"); p_put.add_argument("name"); p_put.add_argument("file")
    p_get = sub.add_parser("get", help="read a file back from a store directory")
    p_get.add_argument("store_dir"); p_get.add_argument("name")
    args = parser.parse_args(argv)

    if args.cmd in (None, "demo"):
        return demo()
    if args.cmd == "put":
        store = (load_store(args.store_dir)[0]
                 if Path(args.store_dir, "manifests.json").exists() else ContentStore())
        result = store.put(args.name, Path(args.file).read_bytes())
        save_store(store, args.store_dir)
        print(f"stored {args.name}: root={result.manifest.root} "
              f"new_chunks={result.new_chunks} reused={result.reused_chunks}")
        return 0
    if args.cmd == "get":
        store, report = load_store(args.store_dir)
        if report.corrupt_records:
            print(f"warning: {len(report.corrupt_records)} corrupt records skipped",
                  file=sys.stderr)
        sys.stdout.buffer.write(store.get(args.name))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
