# Merkle DAG Content-Addressed Store Engine

A content-addressed storage engine built from scratch in pure Python
(standard library only for the core): content-defined chunking,
SHA-256 content addressing, deduplication across file versions, Merkle
tree roots with inclusion proofs, corruption detection and localisation,
mark-and-sweep garbage collection, and CRC-checked persistence to disk.

The idea is the one behind Git objects, IPFS and restic/borg-style
backup tools: split a file into chunks whose boundaries depend on the
*content*, name each chunk by its hash, and store each unique chunk
once. A new version of a file then costs only the chunks that actually
changed, and a 32-byte Merkle root commits to the whole file.

## Results (measured, synthetic corpus)

Benchmark corpus, honestly labelled: **synthetic** seeded text-like
documents (4 documents, 128 KiB each initially), each carried through
15 versions where every version applies 3 small edits (replace / insert
/ delete spans of 64–384 bytes). Naive baseline keeps a whole-file copy
of every version. All numbers below are copied from the `results.json`
produced by the same benchmark run; re-running the benchmark regenerates
both the numbers and the plots.

| Metric | Naive whole-file copies | This store |
|---|---|---|
| Stored bytes (60 file versions) | 7,858,896 | 1,613,373 |
| Unique chunks stored | — | 289 |
| Dedup ratio (logical / stored) | 1.0x | **4.871x** |
| Space saved | — | **79.47%** |
| Put throughput | — | 1.09 MB/s |
| Get throughput (hash-verified) | — | 484.27 MB/s |
| Files verified byte-exact on read-back | — | 60 / 60 |

Put throughput is modest because chunking is a pure-Python per-byte
rolling hash; that is the honest cost of a stdlib-only implementation,
and it is reported rather than hidden.

### Merkle inclusion proof size vs file size

| File bytes | Chunks | Proof hashes | Proof bytes |
|---:|---:|---:|---:|
| 16,384 | 4 | 2 | 72 |
| 65,536 | 11 | 4 | 136 |
| 262,144 | 57 | 6 | 200 |
| 1,048,576 | 195 | 8 | 264 |
| 4,194,304 | 821 | 10 | 328 |

A 328-byte proof lets anyone who trusts only the 32-byte root verify a
chunk of a 4 MiB file: proof size grows as O(log2 chunks).

![Storage growth across versions](docs/images/storage_growth.png)
![Dedup ratio by version](docs/images/dedup_ratio.png)
![Proof size scaling](docs/images/proof_scaling.png)

## How it works

- **Content-defined chunking** (`chunker.py`) — Gear rolling hash
  `fp = (fp << 1) + GEAR[byte]`; a boundary fires when the top
  `log2(avg_size)` bits of the fingerprint are zero (min 1 KiB, avg
  4 KiB, max 16 KiB). Top bits are used deliberately: the low bits of a
  Gear fingerprint depend on only the last few bytes and almost never
  fire on low-entropy text, which balloons chunks to max size and kills
  dedup (found by measurement, locked in by a regression test).
  Because boundaries follow content, inserting bytes near the start of
  a file leaves later chunks untouched — the property fixed-size
  chunking lacks, also covered by a test.
- **Content addressing + manifests** (`store.py`) — each chunk is keyed
  by `SHA-256(chunk)`; a file is a manifest of ordered chunk ids plus
  its Merkle root. Identical chunks across files/versions exist once.
- **Merkle tree + proofs** (`merkle.py`) — leaf `SHA-256(0x00 || id)`,
  node `SHA-256(0x01 || left || right)` (domain separation against
  second-preimage tricks). `prove`/`verify_proof` implement inclusion
  proofs; verification rejects wrong chunks, wrong indices, tampered
  or truncated proofs, and wrong roots.
- **Corruption localisation** — `verify_manifest` re-hashes every chunk
  and reports the exact corrupt/missing chunk indices; `get` refuses
  to return corrupt data.
- **Garbage collection** (`gc.py`) — mark every chunk reachable from a
  live manifest, sweep the rest, with a dry-run mode. Safety invariant:
  a referenced chunk is never collected (property-tested over random
  put/delete/GC sequences).
- **Persistence** (`persistence.py`) — chunks written as
  `[id][length][CRC-32][data]` records plus a JSON manifest file.
  On load, CRC-32 and SHA-256 are both re-checked; a bit-rotted record
  is reported and skipped, surfacing as a precise missing-chunk report
  instead of silent bad data.

## Layout

```
src/merkle_dag_store/
  chunker.py      Gear-hash content-defined chunking (+ fixed baseline)
  merkle.py       Merkle roots and inclusion proofs
  store.py        Content-addressed store, manifests, corruption checks
  gc.py           Mark-and-sweep garbage collection
  persistence.py  CRC-checked on-disk format
  benchmark.py    Synthetic versioned-corpus benchmark + plots
  cli.py          demo / put / get command line
tests/            48 unittest tests (property/oracle style)
docs/images/      Plots from the actual benchmark run
results.json      Measured benchmark numbers
```

## Run it

```bash
# demo: version a file, prove a chunk, corrupt + localise, GC
PYTHONPATH=src python3 -m merkle_dag_store demo

# store and retrieve a real file
PYTHONPATH=src python3 -m merkle_dag_store put ./mystore notes README.md
PYTHONPATH=src python3 -m merkle_dag_store get ./mystore notes > README.copy.md

# tests (48 tests)
PYTHONPATH=src python3 -m unittest discover -s tests -v

# benchmark: regenerates results.json and docs/images/*.png
pip install -r requirements.txt   # matplotlib, only for plots
PYTHONPATH=src python3 -m merkle_dag_store.benchmark
```

## Honesty notes

- The benchmark corpus is synthetic (seeded, generated in
  `benchmark.py`); dedup numbers will differ on real data — highly
  compressible or already-encrypted data deduplicates differently.
- Core engine is stdlib-only; matplotlib is used only for plots.
- This is an educational engine, not a production backup tool: no
  encryption, no compression, no concurrent-writer locking.

## License

MIT — see [LICENSE](LICENSE).
