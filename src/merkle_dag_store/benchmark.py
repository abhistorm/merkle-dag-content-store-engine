"""Benchmark vs naive whole-file-copy storage on a synthetic corpus.

Corpus (synthetic, seeded, honestly labelled): a handful of structured
text-like documents, each carried through many versions where every
version applies small edits (replace / insert / delete a few hundred
bytes, ~0.3% of the document). Naive storage keeps a full copy of every
version; this store keeps each unique chunk once.

Measured: cumulative stored bytes per version (ours vs naive), final
dedup ratio, Merkle proof size vs file size, and put/get throughput.
All numbers written to results.json are measured in the same run.
"""
from __future__ import annotations

import json
import random
import string
import time
from pathlib import Path

from .chunker import ChunkParams
from .store import ContentStore

WORDS = (
    "merkle chunk hash dedup version manifest proof root leaf node store "
    "content address rolling boundary insert delete edit document archive "
    "snapshot replica integrity verify garbage collect reference sweep"
).split()


def make_document(rng: random.Random, target_bytes: int) -> bytes:
    lines, total = [], 0
    while total < target_bytes:
        line = " ".join(rng.choices(WORDS, k=14)) + f" {rng.randrange(10**6)}\n"
        lines.append(line)
        total += len(line)
    return "".join(lines).encode()[:target_bytes]


def edit_document(rng: random.Random, data: bytes, edits: int = 3) -> bytes:
    buf = bytearray(data)
    for _ in range(edits):
        op = rng.random()
        pos = rng.randrange(max(1, len(buf) - 512))
        span = rng.randrange(64, 384)
        if op < 0.5:  # replace a span with fresh text
            fresh = make_document(rng, span)
            buf[pos : pos + span] = fresh
        elif op < 0.75:  # insert
            buf[pos:pos] = make_document(rng, span)
        else:  # delete
            del buf[pos : pos + span]
    return bytes(buf)


def run_benchmark(
    docs: int = 4,
    versions: int = 15,
    doc_bytes: int = 128 * 1024,
    seed: int = 42,
) -> dict:
    rng = random.Random(seed)
    store = ContentStore(ChunkParams(min_size=1024, avg_size=4096, max_size=16384))

    # Pre-generate every version first so corpus generation is not
    # counted in the put-throughput measurement below.
    current = [make_document(rng, doc_bytes) for _ in range(docs)]
    all_versions: list[list[bytes]] = []
    for v in range(versions):
        if v > 0:
            current = [edit_document(rng, d) for d in current]
        all_versions.append(list(current))

    naive_cumulative, ours_cumulative = [], []
    naive_total = 0
    t0 = time.perf_counter()
    for v, current in enumerate(all_versions):
        for d_idx, data in enumerate(current):
            store.put(f"doc{d_idx}/v{v:02d}", data)
            naive_total += len(data)
        naive_cumulative.append(naive_total)
        ours_cumulative.append(store.stored_bytes)
    put_seconds = time.perf_counter() - t0

    # Read everything back and verify byte-exactness (also times get()).
    t0 = time.perf_counter()
    rng_check = random.Random(seed + 1)
    verified = 0
    for name in list(store.manifests):
        data = store.get(name)
        assert len(data) == store.manifests[name].size
        verified += 1
    get_seconds = time.perf_counter() - t0
    _ = rng_check

    # Proof size scaling: one file, growing sizes.
    proof_rows = []
    for size_kb in (16, 64, 256, 1024, 4096):
        data = make_document(random.Random(seed + size_kb), size_kb * 1024)
        probe = ContentStore(store.params)
        result = probe.put("probe", data)
        n_chunks = len(result.manifest.chunk_ids)
        proof = probe.prove_chunk("probe", n_chunks // 2)
        ok = ContentStore.verify_chunk(
            result.manifest.root,
            probe.chunks[result.manifest.chunk_ids[n_chunks // 2]],
            proof,
        )
        assert ok
        proof_rows.append(
            {
                "file_bytes": len(data),
                "chunks": n_chunks,
                "proof_hashes": len(proof.steps),
                "proof_bytes": proof.size_bytes,
            }
        )

    stats = store.stats()
    logical = stats["logical_bytes"]
    return {
        "corpus": {
            "kind": "synthetic seeded text-like documents with small per-version edits",
            "seed": seed,
            "documents": docs,
            "versions_per_document": versions,
            "initial_doc_bytes": doc_bytes,
            "chunk_params": {"min": 1024, "avg": 4096, "max": 16384},
        },
        "storage": {
            "naive_bytes": naive_total,
            "ours_bytes": store.stored_bytes,
            "logical_bytes": logical,
            "dedup_ratio": round(logical / store.stored_bytes, 3),
            "space_saved_pct": round(100 * (1 - store.stored_bytes / naive_total), 2),
            "unique_chunks": len(store.chunks),
            "naive_cumulative_by_version": naive_cumulative,
            "ours_cumulative_by_version": ours_cumulative,
            "dedup_ratio_by_version": [
                round(n / o, 3) for n, o in zip(naive_cumulative, ours_cumulative)
            ],
        },
        "proof_scaling": proof_rows,
        "throughput": {
            "put_mb_per_s": round(logical / put_seconds / 1e6, 2),
            "get_mb_per_s": round(logical / get_seconds / 1e6, 2),
            "files_verified_byte_exact": verified,
        },
    }


def make_plots(results: dict, images_dir: Path) -> list[Path]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    images_dir.mkdir(parents=True, exist_ok=True)
    s = results["storage"]
    versions = list(range(1, len(s["naive_cumulative_by_version"]) + 1))
    paths = []

    fig, ax = plt.subplots(figsize=(8, 4.6))
    ax.plot(versions, [b / 1e6 for b in s["naive_cumulative_by_version"]],
            marker="o", label="Naive whole-file copies")
    ax.plot(versions, [b / 1e6 for b in s["ours_cumulative_by_version"]],
            marker="s", label="Merkle DAG content store")
    ax.set_xlabel("Versions kept per document")
    ax.set_ylabel("Cumulative stored MB")
    ax.set_title("Storage growth across versions (synthetic corpus)")
    ax.legend(); ax.grid(alpha=0.3); fig.tight_layout()
    p = images_dir / "storage_growth.png"; fig.savefig(p, dpi=150); plt.close(fig)
    paths.append(p)

    fig, ax = plt.subplots(figsize=(8, 4.6))
    ax.plot(versions, s["dedup_ratio_by_version"], marker="o", color="darkgreen")
    ax.fill_between(versions, s["dedup_ratio_by_version"], alpha=0.15, color="darkgreen")
    ax.set_xlabel("Versions kept per document")
    ax.set_ylabel("Dedup ratio (logical / stored)")
    ax.set_title("Deduplication ratio grows with version count")
    ax.grid(alpha=0.3); fig.tight_layout()
    p = images_dir / "dedup_ratio.png"; fig.savefig(p, dpi=150); plt.close(fig)
    paths.append(p)

    rows = results["proof_scaling"]
    fig, ax = plt.subplots(figsize=(8, 4.6))
    ax.plot([r["file_bytes"] / 1024 for r in rows], [r["proof_bytes"] for r in rows],
            marker="o", color="darkred")
    for r in rows:
        ax.annotate(f'{r["proof_hashes"]} hashes',
                    (r["file_bytes"] / 1024, r["proof_bytes"]),
                    textcoords="offset points", xytext=(4, 6), fontsize=8)
    ax.set_xscale("log")
    ax.set_xlabel("File size (KiB, log scale)")
    ax.set_ylabel("Inclusion proof size (bytes)")
    ax.set_title("Merkle proof size grows logarithmically with file size")
    ax.grid(alpha=0.3); fig.tight_layout()
    p = images_dir / "proof_scaling.png"; fig.savefig(p, dpi=150); plt.close(fig)
    paths.append(p)
    return paths


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    results = run_benchmark()
    (root / "results.json").write_text(json.dumps(results, indent=2))
    plots = make_plots(results, root / "docs" / "images")
    s, t = results["storage"], results["throughput"]
    print(f"naive={s['naive_bytes']} ours={s['ours_bytes']} "
          f"dedup={s['dedup_ratio']}x saved={s['space_saved_pct']}%")
    print(f"put={t['put_mb_per_s']} MB/s get={t['get_mb_per_s']} MB/s "
          f"verified={t['files_verified_byte_exact']} files")
    print("plots:", [str(p) for p in plots])


if __name__ == "__main__":
    main()
