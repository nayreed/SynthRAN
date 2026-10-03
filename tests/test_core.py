"""Behavior of the standard-library primitives in synthran.core."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
import tempfile
import unittest

from synthran.core import hashing, paths


class PathTests(unittest.TestCase):
    def test_roots_describe_the_package_and_its_checkout(self) -> None:
        self.assertEqual(paths.PACKAGE_ROOT, Path(paths.__file__).resolve().parents[1])
        self.assertEqual(paths.SOURCE_ROOT, paths.PACKAGE_ROOT.parent)
        self.assertTrue((paths.PACKAGE_ROOT / "__init__.py").is_file())


class HashingTests(unittest.TestCase):
    def test_canonical_json_is_sorted_compact_and_ascii(self) -> None:
        value = {"b": [1, 2.5], "a": "é"}
        self.assertEqual(
            hashing.canonical_json(value, allow_nan=True),
            b'{"a":"\\u00e9","b":[1,2.5]}',
        )

    def test_non_finite_policy_is_explicit(self) -> None:
        self.assertEqual(
            hashing.canonical_json({"x": math.inf}, allow_nan=True), b'{"x":Infinity}'
        )
        with self.assertRaises(ValueError):
            hashing.canonical_json({"x": math.nan}, allow_nan=False)

    def test_content_hash_is_prefixed_digest_of_canonical_bytes(self) -> None:
        value = {"z": None, "a": [True, 1]}
        self.assertEqual(
            hashing.content_hash(value),
            "sha256:"
            + hashlib.sha256(hashing.canonical_json(value, allow_nan=True)).hexdigest(),
        )
        self.assertEqual(hashing.sha256_hex(b"abc"), hashlib.sha256(b"abc").hexdigest())

    def test_file_digest_spans_read_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data.bin"
            data = b"x" * (3 * 1024 * 1024 + 7)
            path.write_bytes(data)
            self.assertEqual(
                hashing.file_sha256(path), hashlib.sha256(data).hexdigest()
            )
            with self.assertRaises(FileNotFoundError):
                hashing.file_sha256(Path(directory) / "missing")


if __name__ == "__main__":
    unittest.main()
