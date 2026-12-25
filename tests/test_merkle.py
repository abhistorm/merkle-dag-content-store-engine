import hashlib
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from merkle_dag_store.merkle import EMPTY_ROOT, merkle_root, prove, verify_proof


def ids(n, seed=0):
    rng = random.Random(seed)
    return [hashlib.sha256(rng.randbytes(64)).hexdigest() for _ in range(n)]


class TestMerkle(unittest.TestCase):
    def test_empty_root_is_stable(self):
        self.assertEqual(merkle_root([]), EMPTY_ROOT)

    def test_single_chunk_proof_has_no_steps(self):
        chunk_ids = ids(1)
        proof = prove(chunk_ids, 0)
        self.assertEqual(len(proof.steps), 0)
        self.assertTrue(verify_proof(merkle_root(chunk_ids), chunk_ids[0], proof))

    def test_every_index_proves_for_many_sizes(self):
        for n in (2, 3, 4, 5, 7, 8, 9, 16, 17, 31, 33, 64, 100):
            chunk_ids = ids(n, seed=n)
            root = merkle_root(chunk_ids)
            for i in range(n):
                self.assertTrue(
                    verify_proof(root, chunk_ids[i], prove(chunk_ids, i)),
                    f"n={n} i={i}",
                )

    def test_root_changes_when_any_chunk_changes(self):
        chunk_ids = ids(16)
        root = merkle_root(chunk_ids)
        for i in range(16):
            mutated = chunk_ids.copy()
            mutated[i] = hashlib.sha256(b"different").hexdigest()
            self.assertNotEqual(merkle_root(mutated), root)

    def test_root_is_order_sensitive(self):
        chunk_ids = ids(8)
        swapped = chunk_ids.copy()
        swapped[0], swapped[1] = swapped[1], swapped[0]
        self.assertNotEqual(merkle_root(chunk_ids), merkle_root(swapped))

    def test_wrong_chunk_fails_verification(self):
        chunk_ids = ids(16)
        proof = prove(chunk_ids, 3)
        impostor = hashlib.sha256(b"impostor").hexdigest()
        self.assertFalse(verify_proof(merkle_root(chunk_ids), impostor, proof))

    def test_proof_for_other_index_fails(self):
        chunk_ids = ids(16)
        root = merkle_root(chunk_ids)
        self.assertFalse(verify_proof(root, chunk_ids[5], prove(chunk_ids, 3)))

    def test_tampered_sibling_fails(self):
        chunk_ids = ids(16)
        proof = prove(chunk_ids, 3)
        from dataclasses import replace

        bad_step = replace(proof.steps[0],
                           sibling_hex=hashlib.sha256(b"x").hexdigest())
        bad = replace(proof, steps=(bad_step,) + proof.steps[1:])
        self.assertFalse(verify_proof(merkle_root(chunk_ids), chunk_ids[3], bad))

    def test_truncated_proof_fails(self):
        chunk_ids = ids(16)
        proof = prove(chunk_ids, 3)
        from dataclasses import replace

        bad = replace(proof, steps=proof.steps[:-1])
        self.assertFalse(verify_proof(merkle_root(chunk_ids), chunk_ids[3], bad))

    def test_wrong_root_fails(self):
        chunk_ids = ids(16)
        proof = prove(chunk_ids, 0)
        self.assertFalse(verify_proof(merkle_root(ids(16, seed=99)), chunk_ids[0], proof))

    def test_proof_length_is_logarithmic(self):
        for n, expected in ((2, 1), (4, 2), (8, 3), (1024, 10), (1025, 11)):
            self.assertEqual(len(prove(ids(n), 0).steps), expected)

    def test_prove_out_of_range_raises(self):
        with self.assertRaises(IndexError):
            prove(ids(4), 4)
        with self.assertRaises(IndexError):
            prove([], 0)


if __name__ == "__main__":
    unittest.main()
