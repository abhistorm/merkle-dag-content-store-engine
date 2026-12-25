import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from merkle_dag_store.benchmark import edit_document, make_document
from merkle_dag_store.chunker import ChunkParams
from merkle_dag_store.store import ContentStore, CorruptionError

SMALL = ChunkParams(min_size=64, avg_size=256, max_size=1024)


class TestStore(unittest.TestCase):
    def setUp(self):
        self.store = ContentStore(SMALL)
        self.rng = random.Random(11)

    def test_round_trip_byte_exact_random_sizes(self):
        for size in (0, 1, 10, 255, 4096, 100000):
            data = self.rng.randbytes(size)
            self.store.put(f"f{size}", data)
            self.assertEqual(self.store.get(f"f{size}"), data)

    def test_round_trip_text_and_binary(self):
        for name, data in (("t", b"hello world\n" * 500),
                           ("b", bytes(range(256)) * 200)):
            self.store.put(name, data)
            self.assertEqual(self.store.get(name), data)

    def test_identical_file_deduplicates_fully(self):
        data = self.rng.randbytes(50000)
        first = self.store.put("a", data)
        second = self.store.put("b", data)
        self.assertEqual(second.new_chunks, 0)
        self.assertEqual(second.reused_chunks, len(first.manifest.chunk_ids))
        self.assertEqual(first.manifest.root, second.manifest.root)

    def test_versioned_edits_dedup_most_chunks(self):
        data = make_document(random.Random(3), 128 * 1024)
        store = ContentStore()  # default 4 KiB average chunks
        store.put("doc/v0", data)
        edited = edit_document(random.Random(4), data)
        result = store.put("doc/v1", edited)
        self.assertGreater(result.reused_chunks, result.new_chunks * 3)
        self.assertEqual(store.get("doc/v0"), data)
        self.assertEqual(store.get("doc/v1"), edited)

    def test_overwrite_replaces_manifest(self):
        self.store.put("x", b"a" * 5000)
        self.store.put("x", b"b" * 3000)
        self.assertEqual(self.store.get("x"), b"b" * 3000)

    def test_delete_removes_manifest(self):
        self.store.put("x", b"data" * 100)
        self.store.delete("x")
        with self.assertRaises(KeyError):
            self.store.get("x")

    def test_corruption_detected_and_localised(self):
        data = self.rng.randbytes(50000)
        result = self.store.put("victim", data)
        cid = result.manifest.chunk_ids[5]
        original = self.store.chunks[cid]
        self.store.chunks[cid] = bytes([original[0] ^ 1]) + original[1:]
        report = self.store.verify_manifest("victim")
        self.assertFalse(report.ok)
        self.assertEqual(report.corrupt_indices, [5])
        with self.assertRaises(CorruptionError):
            self.store.get("victim")

    def test_missing_chunk_detected_and_localised(self):
        data = self.rng.randbytes(50000)
        result = self.store.put("victim", data)
        del self.store.chunks[result.manifest.chunk_ids[2]]
        report = self.store.verify_manifest("victim")
        self.assertEqual(report.missing_indices, [2])
        with self.assertRaises(CorruptionError):
            self.store.get("victim")

    def test_healthy_store_verifies_clean(self):
        for i in range(5):
            self.store.put(f"f{i}", self.rng.randbytes(20000))
        self.assertTrue(all(r.ok for r in self.store.verify_all().values()))
        self.assertTrue(all(self.store.root_matches(f"f{i}") for i in range(5)))

    def test_shared_chunk_corruption_hits_all_sharing_files(self):
        data = self.rng.randbytes(30000)
        result = self.store.put("a", data)
        self.store.put("b", data)
        cid = result.manifest.chunk_ids[0]
        chunk = self.store.chunks[cid]
        self.store.chunks[cid] = chunk[:-1] + bytes([chunk[-1] ^ 1])
        self.assertFalse(self.store.verify_manifest("a").ok)
        self.assertFalse(self.store.verify_manifest("b").ok)

    def test_prove_and_verify_chunk_through_store(self):
        data = make_document(random.Random(8), 64 * 1024)
        result = self.store.put("doc", data)
        for idx in (0, 1, len(result.manifest.chunk_ids) // 2,
                    len(result.manifest.chunk_ids) - 1):
            proof = self.store.prove_chunk("doc", idx)
            chunk = self.store.chunks[result.manifest.chunk_ids[idx]]
            self.assertTrue(ContentStore.verify_chunk(result.manifest.root, chunk, proof))
            self.assertFalse(ContentStore.verify_chunk(result.manifest.root, b"fake", proof))

    def test_stats_dedup_ratio(self):
        data = self.rng.randbytes(40000)
        self.store.put("a", data)
        self.store.put("b", data)
        stats = self.store.stats()
        self.assertAlmostEqual(stats["dedup_ratio"], 2.0, places=6)
        self.assertEqual(stats["bytes_saved"], len(data))

    def test_empty_file_root_and_round_trip(self):
        result = self.store.put("empty", b"")
        self.assertEqual(result.manifest.chunk_ids, ())
        self.assertEqual(self.store.get("empty"), b"")
        self.assertTrue(self.store.verify_manifest("empty").ok)


if __name__ == "__main__":
    unittest.main()
