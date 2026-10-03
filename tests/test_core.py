"""Behavior of the standard-library primitives in synthran.core."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from synthran.core import hashing, jsonio, paths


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


class JsonDocumentTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_document_format_is_indented_sorted_and_terminated(self) -> None:
        self.assertEqual(
            jsonio.dumps_document({"b": 1, "a": ["é"]}),
            '{\n  "a": [\n    "\\u00e9"\n  ],\n  "b": 1\n}\n',
        )

    def test_object_reader_reports_through_the_callers_exception(self) -> None:
        class DomainError(RuntimeError):
            pass

        missing = self.root / "missing.json"
        with self.assertRaises(DomainError) as raised:
            jsonio.read_json_object(missing, "fixture record", error=DomainError)
        self.assertEqual(str(raised.exception), f"fixture record is missing: {missing}")
        self.assertIsInstance(raised.exception.__cause__, FileNotFoundError)

        broken = self.root / "broken.json"
        broken.write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(
            ValueError, rf"^fixture record is unreadable: {broken}: Expecting"
        ):
            jsonio.read_json_object(str(broken), "fixture record")

        listed = self.root / "list.json"
        listed.write_text("[]", encoding="utf-8")
        with self.assertRaisesRegex(
            ValueError, rf"^fixture record must be a JSON object: {listed}$"
        ):
            jsonio.read_json_object(listed, "fixture record")

        valid = self.root / "valid.json"
        valid.write_text('{"name": "ü"}', encoding="utf-8")
        self.assertEqual(jsonio.read_json_object(valid, "x"), {"name": "ü"})

    def test_atomic_writers_create_parents_and_replace_content(self) -> None:
        target = self.root / "nested/dir/record.json"
        jsonio.write_json_atomic(target, {"a": 1})
        jsonio.write_json_atomic(target, {"a": "é"})
        self.assertEqual(target.read_text(encoding="utf-8"), '{\n  "a": "\\u00e9"\n}\n')
        jsonio.write_bytes_atomic(target, b"raw")
        self.assertEqual(target.read_bytes(), b"raw")
        jsonio.write_text_atomic(target, "ü\n")
        self.assertEqual(target.read_bytes(), "ü\n".encode("utf-8"))
        self.assertEqual(
            [path.name for path in target.parent.iterdir()], ["record.json"]
        )

    def test_durable_write_flushes_the_file_before_replacing(self) -> None:
        target = self.root / "state.json"
        with mock.patch.object(jsonio.os, "fsync", wraps=jsonio.os.fsync) as fsync:
            jsonio.write_json_atomic(target, {"status": "ok"}, durable=True)
        self.assertGreaterEqual(fsync.call_count, 1)
        self.assertEqual(
            target.read_text(encoding="utf-8"), jsonio.dumps_document({"status": "ok"})
        )


if __name__ == "__main__":
    unittest.main()
