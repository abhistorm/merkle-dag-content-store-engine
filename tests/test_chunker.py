import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from merkle_dag_store.chunker import ChunkParams, chunk_bytes, chunk_fixed

SMALL = ChunkParams(min_size=64, avg_size=256, max_size=1024)


class TestChunker(unittest.TestCase):
    def test_empty_input(self):
        self.assertEqual(chunk_bytes(b""), [])

    def test_single_byte(self):
        self.assertEqual(chunk_bytes(b"x", SMALL), [b"x"])

    def test_concatenation_is_identity_random(self):
        rng = random.Random(1)
        for size in (1, 63, 64, 255, 1000, 65536, 200000):
            data = rng.randbytes(size)
            self.assertEqual(b"".join(chunk_bytes(data, SMALL)), data)

    def test_chunk_size_bounds(self):
        data = random.Random(2).randbytes(300000)
        chunks = chunk_bytes(data, SMALL)
        for c in chunks[:-1]:
            self.assertGreaterEqual(len(c), SMALL.min_size)
            self.assertLessEqual(len(c), SMALL.max_size)

    def test_deterministic(self):
        data = random.Random(3).randbytes(50000)
        self.assertEqual(chunk_bytes(data, SMALL), chunk_bytes(data, SMALL))

    def test_average_size_near_target(self):
        data = random.Random(4).randbytes(2_000_000)
        chunks = chunk_bytes(data)  # default avg 4096
        avg = len(data) / len(chunks)
        self.assertTrue(2048 < avg < 8192, f"avg chunk {avg}")

    def test_average_size_on_low_entropy_text(self):
        # Regression: a low-bit boundary test degenerates on text and
        # chunks balloon to max_size. Top-bit test must stay near avg.
        from merkle_dag_store.benchmark import make_document

        data = make_document(random.Random(6), 512 * 1024)
        chunks = chunk_bytes(data)
        avg = len(data) / len(chunks)
        self.assertTrue(2048 < avg < 8192, f"text avg chunk {avg}")

    def test_insertion_resynchronises(self):
        # The key CDC property: inserting bytes early must leave most
        # later chunks identical, unlike fixed-size chunking.
        rng = random.Random(5)
        data = rng.randbytes(200000)
        edited = data[:1000] + b"INSERTED-BYTES" * 4 + data[1000:]
        cdc_before, cdc_after = set(chunk_bytes(data, SMALL)), set(chunk_bytes(edited, SMALL))
        fixed_before = set(chunk_fixed(data, 256))
        fixed_after = set(chunk_fixed(edited, 256))
        cdc_shared = len(cdc_before & cdc_after) / len(cdc_before)
        fixed_shared = len(fixed_before & fixed_after) / len(fixed_before)
        self.assertGreater(cdc_shared, 0.9)
        self.assertLess(fixed_shared, cdc_shared)

    def test_all_same_byte_terminates_with_max_chunks(self):
        chunks = chunk_bytes(b"\x00" * 100000, SMALL)
        self.assertEqual(b"".join(chunks), b"\x00" * 100000)
        self.assertTrue(all(len(c) <= SMALL.max_size for c in chunks))

    def test_invalid_params_rejected(self):
        with self.assertRaises(ValueError):
            ChunkParams(min_size=100, avg_size=50, max_size=200)
        with self.assertRaises(ValueError):
            ChunkParams(min_size=10, avg_size=100, max_size=200)  # not power of 2

    def test_fast_path_matches_reference_scan(self):
        # The min-size skip must produce identical boundaries to rolling
        # the fingerprint over every byte from each chunk start.
        from merkle_dag_store.chunker import DEFAULT_PARAMS, GEAR

        def reference(data, params):
            chunks, start, fp = [], 0, 0
            for i in range(len(data)):
                fp = ((fp << 1) + GEAR[data[i]]) & ((1 << 64) - 1)
                length = i - start + 1
                if length >= params.max_size or (
                    length >= params.min_size and (fp >> params.boundary_shift) == 0
                ):
                    chunks.append(data[start : i + 1])
                    start, fp = i + 1, 0
            if start < len(data):
                chunks.append(data[start:])
            return chunks

        rng = random.Random(12)
        for params in (DEFAULT_PARAMS, SMALL, ChunkParams(10, 64, 256)):
            data = rng.randbytes(120000)
            self.assertEqual(chunk_bytes(data, params), reference(data, params))

    def test_fixed_chunker(self):
        self.assertEqual(chunk_fixed(b"abcdefg", 3), [b"abc", b"def", b"g"])
        self.assertEqual(chunk_fixed(b"", 3), [])
        with self.assertRaises(ValueError):
            chunk_fixed(b"abc", 0)


if __name__ == "__main__":
    unittest.main()
