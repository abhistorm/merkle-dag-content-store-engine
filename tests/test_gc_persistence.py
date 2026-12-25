import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from merkle_dag_store.benchmark import edit_document, make_document, run_benchmark
from merkle_dag_store.chunker import ChunkParams
from merkle_dag_store.gc import collect_garbage
from merkle_dag_store.persistence import load_store, save_store
from merkle_dag_store.store import ContentStore

SMALL = ChunkParams(min_size=64, avg_size=256, max_size=1024)


class TestGC(unittest.TestCase):
    def setUp(self):
        self.store = ContentStore(SMALL)
        self.rng = random.Random(21)

    def test_gc_collects_nothing_when_all_referenced(self):
        self.store.put("a", self.rng.randbytes(30000))
        report = collect_garbage(self.store)
        self.assertEqual(report.collected_chunks, 0)
        self.assertEqual(report.reclaimed_bytes, 0)

    def test_gc_after_delete_reclaims_and_keeps_survivors(self):
        keep = self.rng.randbytes(30000)
        self.store.put("keep", keep)
        self.store.put("drop", self.rng.randbytes(30000))
        self.store.delete("drop")
        report = collect_garbage(self.store)
        self.assertGreater(report.collected_chunks, 0)
        self.assertGreater(report.reclaimed_bytes, 0)
        self.assertEqual(self.store.get("keep"), keep)

    def test_gc_never_collects_referenced_shared_chunks(self):
        data = self.rng.randbytes(40000)
        self.store.put("a", data)
        self.store.put("b", data)  # shares every chunk with a
        self.store.delete("a")
        report = collect_garbage(self.store)
        self.assertEqual(report.collected_chunks, 0)
        self.assertEqual(self.store.get("b"), data)

    def test_gc_after_overwrite(self):
        self.store.put("x", self.rng.randbytes(30000))
        new = self.rng.randbytes(30000)
        self.store.put("x", new)
        report = collect_garbage(self.store)
        self.assertGreater(report.collected_chunks, 0)
        self.assertEqual(self.store.get("x"), new)
        # Second GC is a no-op: everything left is referenced.
        self.assertEqual(collect_garbage(self.store).collected_chunks, 0)

    def test_gc_dry_run_changes_nothing(self):
        self.store.put("a", self.rng.randbytes(20000))
        self.store.put("b", self.rng.randbytes(20000))
        self.store.delete("b")
        before = dict(self.store.chunks)
        report = collect_garbage(self.store, dry_run=True)
        self.assertGreater(report.collected_chunks, 0)
        self.assertEqual(self.store.chunks, before)

    def test_gc_safety_randomised_versions(self):
        # Property: after any sequence of puts/deletes + GC, every live
        # manifest still reads back byte-exactly.
        rng = random.Random(99)
        store = ContentStore()
        live = {}
        data = make_document(rng, 64 * 1024)
        for v in range(12):
            data = edit_document(rng, data) if v else data
            store.put(f"doc/v{v}", data)
            live[f"doc/v{v}"] = data
            if v % 3 == 2:
                victim = f"doc/v{v - 2}"
                store.delete(victim)
                del live[victim]
                collect_garbage(store)
                for name, expected in live.items():
                    self.assertEqual(store.get(name), expected)
        collect_garbage(store)
        for name, expected in live.items():
            self.assertEqual(store.get(name), expected)


class TestPersistence(unittest.TestCase):
    def setUp(self):
        self.store = ContentStore(SMALL)
        rng = random.Random(31)
        self.files = {f"f{i}": rng.randbytes(25000) for i in range(4)}
        for name, data in self.files.items():
            self.store.put(name, data)

    def test_save_load_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_store(self.store, tmp)
            loaded, report = load_store(tmp)
            self.assertEqual(report.corrupt_records, [])
            self.assertEqual(report.manifests_loaded, 4)
            for name, data in self.files.items():
                self.assertEqual(loaded.get(name), data)
                self.assertEqual(loaded.manifests[name].root,
                                 self.store.manifests[name].root)

    def test_params_survive_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_store(self.store, tmp)
            loaded, _ = load_store(tmp)
            self.assertEqual(loaded.params, SMALL)

    def test_bit_rot_on_disk_is_caught_by_crc(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_store(self.store, tmp)
            blob = bytearray(Path(tmp, "chunks.bin").read_bytes())
            blob[-10] ^= 0xFF  # flip a byte inside the last chunk record
            Path(tmp, "chunks.bin").write_bytes(bytes(blob))
            loaded, report = load_store(tmp)
            self.assertEqual(len(report.corrupt_records), 1)
            # The damage is localised, not silent: some manifest reports it.
            self.assertTrue(any(not r.ok for r in loaded.verify_all().values()))

    def test_bad_magic_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_store(self.store, tmp)
            Path(tmp, "chunks.bin").write_bytes(b"NOTASTORE" + b"\x00" * 64)
            with self.assertRaises(ValueError):
                load_store(tmp)


class TestBenchmarkSmoke(unittest.TestCase):
    def test_small_benchmark_beats_naive(self):
        results = run_benchmark(docs=2, versions=6, doc_bytes=64 * 1024, seed=5)
        s = results["storage"]
        self.assertLess(s["ours_bytes"], s["naive_bytes"])
        self.assertGreater(s["dedup_ratio"], 1.5)
        self.assertEqual(len(s["naive_cumulative_by_version"]), 6)
        self.assertEqual(results["throughput"]["files_verified_byte_exact"], 12)
        for row in results["proof_scaling"]:
            self.assertEqual(row["proof_bytes"], 32 * row["proof_hashes"] + 8)


if __name__ == "__main__":
    unittest.main()
