"""Behavior of the standard-library primitives in synthran.core."""

from __future__ import annotations

import datetime as dt
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import subprocess
import sys
import textwrap
import tempfile
import unittest
from unittest import mock

from synthran.qualification.policy import software as live_policy
from synthran.qualification.campaign import physical as physical_campaign
from synthran.core import (
    hashing,
    jsonio,
    locks,
    errors,
    paths,
    process,
    redaction,
    ssh,
    timeutil,
    validate,
)
from synthran.agents import route
from synthran.execution import runner
from synthran.agents import wrong_route


class PathTests(unittest.TestCase):
    def test_roots_describe_the_package_and_its_checkout(self) -> None:
        self.assertEqual(paths.PACKAGE_ROOT, Path(paths.__file__).resolve().parents[1])
        self.assertEqual(paths.SOURCE_ROOT, paths.PACKAGE_ROOT.parent)
        self.assertTrue((paths.PACKAGE_ROOT / "__init__.py").is_file())

    def test_checkout_requirement_names_the_operation_and_missing_path(self) -> None:
        self.assertEqual(
            paths.require_checkout("pyproject.toml", purpose="fixture"),
            paths.SOURCE_ROOT,
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "deployment").mkdir()
            self.assertEqual(
                paths.require_checkout("deployment", purpose="fixture", root=root), root
            )
            with self.assertRaisesRegex(
                FileNotFoundError,
                "^deployment rendering requires a SynthRAN source checkout; "
                f"missing {root / 'third_party'}$",
            ):
                paths.require_checkout(
                    "deployment",
                    "third_party",
                    purpose="deployment rendering",
                    root=root,
                )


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

    def test_every_replacement_flushes_the_file_and_its_directory(self) -> None:
        target = self.root / "state.json"
        synced = []

        def fsync(descriptor: int) -> None:
            synced.append(stat.S_ISDIR(os.fstat(descriptor).st_mode))

        with mock.patch.object(jsonio.os, "fsync", side_effect=fsync):
            jsonio.write_json_atomic(target, {"status": "ok"})
        self.assertEqual(synced, [False, True])
        self.assertEqual(
            target.read_text(encoding="utf-8"), jsonio.dumps_document({"status": "ok"})
        )

    def test_unsupported_directory_flush_is_tolerated_and_other_errors_are_not(
        self,
    ) -> None:
        target = self.root / "state.json"
        real = os.fsync

        def fsync(code: int):
            def run(descriptor: int) -> None:
                if stat.S_ISDIR(os.fstat(descriptor).st_mode):
                    raise OSError(code, os.strerror(code))
                real(descriptor)

            return run

        with mock.patch.object(jsonio.os, "fsync", side_effect=fsync(errno.EINVAL)):
            jsonio.write_json_atomic(target, {"a": 1})
        with mock.patch.object(jsonio.os, "fsync", side_effect=fsync(errno.EIO)):
            with self.assertRaises(OSError):
                jsonio.write_json_atomic(target, {"a": 2})
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"a": 2})

    def test_failed_replacement_keeps_the_previous_file_and_no_temporary(
        self,
    ) -> None:
        target = self.root / "state.json"
        jsonio.write_json_atomic(target, {"version": 1})
        with mock.patch.object(jsonio.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                jsonio.write_json_atomic(target, {"version": 2})
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"version": 1})
        self.assertEqual([path.name for path in self.root.iterdir()], ["state.json"])

    def test_temporary_names_never_reuse_an_existing_file(self) -> None:
        target = self.root / "state.json"
        taken = self.root / "state.json.0000000000000000.tmp"
        taken.write_text("someone else's", encoding="utf-8")
        tokens = iter(["0000000000000000", "1111111111111111"])
        with mock.patch.object(jsonio.secrets, "token_hex", lambda _: next(tokens)):
            jsonio.write_json_atomic(target, {"a": 1})
        self.assertEqual(taken.read_text(encoding="utf-8"), "someone else's")
        self.assertEqual(
            sorted(path.name for path in self.root.iterdir()),
            ["state.json", taken.name],
        )

    def test_new_files_follow_the_process_umask(self) -> None:
        target = self.root / "state.json"
        previous = os.umask(0o027)
        try:
            jsonio.write_json_atomic(target, {})
        finally:
            os.umask(previous)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)

    def test_parent_creation_can_be_declined(self) -> None:
        target = self.root / "absent/state.json"
        with self.assertRaises(FileNotFoundError):
            jsonio.write_json_atomic(target, {}, parents=False)
        self.assertFalse(target.parent.exists())


class TimeAndValidationTests(unittest.TestCase):
    def test_now_is_aware_utc_iso_text(self) -> None:
        parsed = dt.datetime.fromisoformat(timeutil.utc_now_iso())
        self.assertEqual(parsed.utcoffset(), dt.timedelta(0))

    def test_parse_accepts_z_and_keeps_offsets_and_naive_values(self) -> None:
        self.assertEqual(
            timeutil.parse_iso_datetime("2026-10-03T12:00:00Z"),
            dt.datetime(2026, 10, 3, 12, tzinfo=dt.timezone.utc),
        )
        offset = timeutil.parse_iso_datetime("2026-10-03T14:00:00+02:00")
        self.assertEqual(offset.utcoffset(), dt.timedelta(hours=2))
        self.assertIsNone(timeutil.parse_iso_datetime("2026-10-03T12:00:00").tzinfo)
        with self.assertRaises(ValueError):
            timeutil.parse_iso_datetime("not a time")
        with self.assertRaises(AttributeError):
            timeutil.parse_iso_datetime(None)  # type: ignore[arg-type]

    def test_require_and_mapping(self) -> None:
        validate.require(True, "unused")
        with self.assertRaisesRegex(ValueError, "^broken$"):
            validate.require(False, "broken")
        value = {"a": 1}
        self.assertIs(validate.require_mapping(value, "thing"), value)
        with self.assertRaisesRegex(ValueError, "^thing must be a mapping$"):
            validate.require_mapping([], "thing")


class ProcessTests(unittest.TestCase):
    def test_run_text_captures_text_and_reports_the_exit_status(self) -> None:
        completed = process.run_text(
            [
                sys.executable,
                "-c",
                "import sys; print(sys.stdin.read().upper()); "
                "print('é', file=sys.stderr); sys.exit(3)",
            ],
            input="probe",
        )
        self.assertEqual(
            (completed.returncode, completed.stdout, completed.stderr),
            (3, "PROBE\n", "é\n"),
        )

    def test_run_text_stdin_and_working_directory_are_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            completed = process.run_text(
                [
                    sys.executable,
                    "-c",
                    "import os, sys; print(os.getcwd()); print(repr(sys.stdin.read()))",
                ],
                cwd=directory,
                stdin=subprocess.DEVNULL,
            )
        self.assertEqual(
            completed.stdout.splitlines(),
            [str(Path(directory).resolve()), "''"],
        )
        with self.assertRaises(subprocess.TimeoutExpired):
            process.run_text(
                [sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.2
            )

    def test_redaction_replaces_secrets_in_order(self) -> None:
        self.assertEqual(
            process.redact("token=abc123; user=abc", ["abc123", "", "abc"]),
            "token=<redacted>; user=<redacted>",
        )
        with mock.patch.dict(os.environ, {"FIRST": "one", "EMPTY": ""}, clear=False):
            self.assertEqual(
                process.environment_values(["FIRST", "EMPTY", "ABSENT_FOR_TEST"]),
                ["one"],
            )

    def test_failure_evidence_errors_become_notes(self) -> None:
        error = RuntimeError("original")
        written = []
        process.record_failure(error, written.append, "evidence")
        self.assertEqual(written, ["evidence"])
        self.assertFalse(hasattr(error, "__notes__"))

        def broken(*_args: object) -> None:
            raise OSError("disk full")

        process.record_failure(error, broken)
        self.assertEqual(
            error.__notes__, ["failure evidence could not be written: disk full"]
        )


class FailureMetadataTests(unittest.TestCase):
    def test_package_errors_keep_their_ancestry_and_share_one_base(self) -> None:
        from synthran.qualification.baseline import SoftwareBaselineError
        from synthran.qualification.campaign.physical import PhysicalCampaignError
        from synthran.qualification.campaign.software import SoftwareCampaignError
        from synthran.results.archive import ArchiveError
        from synthran.testbed.attachment import AttachmentError
        from synthran.testbed.reservation import pos, release
        from synthran.testbed.support.phase_timing import PhaseTimingError
        from synthran.testbed.teardown.controller import TeardownControllerError
        from synthran.testbed.teardown.state import TeardownError

        runtime = (
            SoftwareBaselineError,
            PhysicalCampaignError,
            SoftwareCampaignError,
            ArchiveError,
            pos.ReservationError,
            pos.FreshNodePreparationError,
            pos.FreshNodePreparationCancelled,
            pos.FreshPreparationError,
            release.ReservationReleaseError,
            TeardownControllerError,
            TeardownError,
        )
        for kind in (*runtime, AttachmentError, PhaseTimingError):
            with self.subTest(kind=kind.__name__):
                self.assertTrue(issubclass(kind, errors.SynthranError))
                expected = (
                    ValueError
                    if kind in (AttachmentError, PhaseTimingError)
                    else RuntimeError
                )
                self.assertTrue(issubclass(kind, expected))
                self.assertIs(
                    kind.__mro__[1],
                    expected if kind.__bases__[0] is expected else kind.__bases__[0],
                )
        cause = OSError("disk")
        error = pos.FreshNodePreparationError(
            "sopnode-f2", "pos-reset", {"a": 1}, cause
        )
        self.assertEqual(
            (error.node, error.phase, error.record, error.cause),
            ("sopnode-f2", "pos-reset", {"a": 1}, cause),
        )
        with self.assertRaises(pos.ReservationError):
            raise error

    def test_innermost_stage_wins_and_the_exception_is_unchanged(self) -> None:
        original = ValueError("bad input")
        with self.assertRaises(ValueError) as raised:
            with errors.failure_stage("outer", code="outer-code"):
                with errors.failure_stage(
                    "inner", code="inner-code", evidence="a.json"
                ):
                    raise original
        self.assertIs(raised.exception, original)
        detail = errors.failure_detail(raised.exception)
        self.assertEqual(
            {
                key: detail[key]
                for key in ("schema", "type", "message", "stage", "code", "evidence")
            },
            {
                "schema": "synthran/failure-detail/v1",
                "type": "builtins.ValueError",
                "message": "bad input",
                "stage": "inner",
                "code": "inner-code",
                "evidence": "a.json",
            },
        )
        self.assertIsNone(detail["raised_in"])
        from synthran.testbed.candidates import deployment_row_by_id

        try:
            deployment_row_by_id("absent-row")
        except ValueError as error:
            self.assertEqual(
                errors.failure_detail(error)["raised_in"], "synthran.testbed.candidates"
            )

    def test_detail_names_the_cause_and_hides_credentials(self) -> None:
        with mock.patch.dict(os.environ, {"POS_PASSWORD": "s3cret"}):
            try:
                try:
                    raise OSError("connection with s3cret refused")
                except OSError as cause:
                    raise RuntimeError("reservation failed: s3cret") from cause
            except RuntimeError as error:
                detail = errors.failure_detail(error)
        self.assertEqual(detail["message"], "reservation failed: <redacted>")
        self.assertEqual(
            detail["cause"],
            {
                "type": "builtins.OSError",
                "message": "connection with <redacted> refused",
                "raised_in": None,
            },
        )
        self.assertIsNone(detail["stage"])

    def test_records_of_every_shape_read_as_failure_detail(self) -> None:
        current = {
            "status": "failed",
            "error": "x",
            "detail": errors.failure_detail(ValueError("x")),
        }
        self.assertEqual(errors.read_failure(current), current["detail"])
        without_detail = {
            "runner": ({"status": "failed", "error": "boom"}, (None, "boom", None)),
            "campaign": (
                {"phase": "deployment", "reason": "rc 2"},
                (None, "rc 2", "deployment"),
            ),
            "reservation": (
                {"type": "OSError", "message": "no route"},
                ("OSError", "no route", None),
            ),
            "teardown": (
                {"phase": "namespace", "exit_code": 3, "reason": "timeout"},
                (None, "timeout", "namespace"),
            ),
        }
        for name, (record, (kind, message, stage)) in without_detail.items():
            with self.subTest(shape=name):
                detail = errors.read_failure(record)
                self.assertEqual(
                    (
                        detail["schema"],
                        detail["type"],
                        detail["message"],
                        detail["stage"],
                    ),
                    ("synthran/failure-detail/v1", kind, message, stage),
                )

    def test_command_boundary_reports_expected_failures_in_one_line(self) -> None:
        def invalid() -> None:
            raise ValueError("unknown deployment matrix row: x")

        with self.assertRaises(SystemExit) as raised:
            errors.run_command(invalid, program="synthran qualify matrix")
        self.assertEqual(
            raised.exception.code,
            "synthran qualify matrix: error: unknown deployment matrix row: x",
        )
        self.assertIsInstance(raised.exception.__cause__, ValueError)
        self.assertEqual(errors.run_command(lambda: 7, program="p"), 7)

        def broken() -> None:
            raise KeyError("bug")

        with self.assertRaises(KeyError):
            errors.run_command(broken, program="p")

    def test_debug_diagnostics_add_the_redacted_traceback_on_stderr(self) -> None:
        script = textwrap.dedent(
            """
            from synthran.core.errors import run_command

            def fail():
                raise OSError("token t0ken rejected")

            run_command(fail, program="synthran workload validate")
            """
        )
        for level, traceback in (("WARNING", False), ("DEBUG", True)):
            with self.subTest(level=level):
                completed = subprocess.run(
                    [sys.executable, "-c", script],
                    capture_output=True,
                    text=True,
                    env={
                        **os.environ,
                        "SYNTHRAN_LOG_LEVEL": level,
                        "POS_TOKEN": "t0ken",
                    },
                    check=False,
                )
                self.assertEqual(completed.returncode, 1)
                self.assertEqual(completed.stdout, "")
                self.assertNotIn("t0ken", completed.stderr)
                self.assertEqual(
                    completed.stderr.splitlines()[-1],
                    "synthran workload validate: error: token <redacted> rejected",
                )
                self.assertIs(
                    "Traceback (most recent call last)" in completed.stderr, traceback
                )


class StructuredRedactionTests(unittest.TestCase):
    def test_secret_keys_are_masked_at_every_depth_without_mutation(self) -> None:
        source = {
            "_source_directory": "/home/operator/scenarios",
            "mqtt": {"password": "p", "Token_File": "t", "port": 1883},
            "ues": [{"name": "ue1", "opc": "x", "full_key": "k", "imsi": "001"}],
            "nested": {"private_key": {"value": "k"}, "credentials": ["a"]},
            "opcode": "kept",
        }
        original = json.loads(json.dumps(source))
        self.assertEqual(
            redaction.redacted(source),
            {
                "mqtt": {
                    "password": "<redacted>",
                    "Token_File": "<redacted>",
                    "port": 1883,
                },
                "ues": [
                    {
                        "name": "ue1",
                        "opc": "<redacted>",
                        "full_key": "<redacted>",
                        "imsi": "001",
                    }
                ],
                "nested": {"private_key": "<redacted>", "credentials": "<redacted>"},
                "opcode": "kept",
            },
        )
        self.assertEqual(source, original)

    def test_returned_values_do_not_share_state_with_the_input(self) -> None:
        source = {"values": ({"inner": [1]},)}
        clean = redaction.redacted(source)
        self.assertEqual(clean, source)
        self.assertIsNot(clean["values"], source["values"])


class SshProfileTests(unittest.TestCase):
    def test_only_faraday_ignores_the_controller_ssh_configuration(self) -> None:
        faraday = ssh.gateway_options(ssh.FARADAY_HOST, "/known")
        other = ssh.gateway_options("gateway.example", "/known")
        self.assertEqual(faraday[:2], ["-F", "/dev/null"])
        self.assertEqual(faraday[2:], other)
        self.assertNotIn("-F", ssh.node_probe_options())
        self.assertNotIn("-F", ssh.ansible_common_args(Path("/known")))

    def test_profiles_pin_host_keys_and_stay_non_interactive(self) -> None:
        for options in (
            ssh.gateway_options("gateway.example", "/known", "/id"),
            ssh.node_probe_options(),
        ):
            self.assertIn("BatchMode=yes", options)
            self.assertIn("StrictHostKeyChecking=accept-new", options)
        self.assertEqual(
            ssh.ansible_common_args(Path("/known dir/hosts"), "  -o A=b "),
            "-o 'UserKnownHostsFile=/known dir/hosts' "
            "-o StrictHostKeyChecking=accept-new -o A=b",
        )


_HOLD_LOCK = textwrap.dedent(
    """
    import sys, time
    from pathlib import Path
    from synthran.core import locks
    with locks.open_private_lock(Path(sys.argv[1])) as stream:
        locks.acquire_exclusive(stream)
        print("held", flush=True)
        sys.stdin.read()
    """
)


class LockTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def _hold(self, path: Path) -> subprocess.Popen[str]:
        holder = subprocess.Popen(
            [sys.executable, "-c", _HOLD_LOCK, str(path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(holder.wait, 30)
        self.addCleanup(holder.stdin.close)
        self.assertEqual(holder.stdout.readline(), "held\n")
        return holder

    def test_lock_held_by_another_process_is_reported_by_each_owner(self) -> None:
        live = self.root / "live"
        live.mkdir()
        self._hold(live / "campaign.lock")
        with self.assertRaisesRegex(ValueError, "holds the workspace lock"):
            with live_policy.workspace_lock(live):
                pass
        with self.assertRaisesRegex(ValueError, "holds the workspace lock"):
            with live_policy.campaign_lock(live):
                pass

        physical = self.root / "physical"
        physical.mkdir()
        self._hold(physical / "physical.lock")
        with self.assertRaisesRegex(
            physical_campaign.PhysicalCampaignError, "holds the workspace lock"
        ):
            with physical_campaign._campaign_lock(physical):
                pass

        state = self.root / ".synthran"
        state.mkdir()
        self._hold(state / "deploy.lock")
        with mock.patch.object(runner, "ROOT", self.root):
            with self.assertRaises(BlockingIOError):
                with runner.deployment_lock():
                    pass

    def test_private_lock_files_refuse_symlinks_and_stay_owner_only(self) -> None:
        target = self.root / "elsewhere.lock"
        target.touch()
        link = self.root / "linked.lock"
        link.symlink_to(target)
        with self.assertRaises(OSError):
            locks.open_private_lock(link)

        live = self.root / "live"
        with live_policy.workspace_lock(live):
            lock = live / "campaign.lock"
            inode = lock.stat().st_ino
            self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o600)
        with live_policy.workspace_lock(live):
            self.assertEqual(lock.stat().st_ino, inode)

    def test_locks_are_released_when_the_body_fails(self) -> None:
        live = self.root / "live"
        with self.assertRaisesRegex(RuntimeError, "body failed"):
            with live_policy.workspace_lock(live):
                raise RuntimeError("body failed")
        with live_policy.workspace_lock(live):
            pass

        path = self.root / "plain.lock"
        with path.open("a") as stream:
            locks.acquire_exclusive(stream)
            with path.open("a") as other:
                with self.assertRaises(BlockingIOError):
                    locks.acquire_exclusive(other)
            locks.release(stream)
            with path.open("a") as other:
                locks.acquire_exclusive(other)


class HostJournalTests(unittest.TestCase):
    def test_route_journals_are_durable_and_keep_their_format(self) -> None:
        for module, expected in (
            (route, json.dumps({"b": 1, "a": 2}, indent=2) + "\n"),
            (wrong_route, json.dumps({"a": 2, "b": 1}, indent=2) + "\n"),
        ):
            with self.subTest(module=module.__name__):
                with tempfile.TemporaryDirectory() as directory:
                    journal = Path(directory) / "route.json"
                    with mock.patch.object(
                        module.os, "fsync", wraps=module.os.fsync
                    ) as fsync:
                        module.write_json(journal, {"b": 1, "a": 2})
                    self.assertEqual(fsync.call_count, 2)
                    self.assertEqual(journal.read_text(encoding="utf-8"), expected)
                    with mock.patch.object(
                        module.os, "replace", side_effect=OSError("boom")
                    ):
                        with self.assertRaises(OSError):
                            module.write_json(journal, {"c": 3})
                    self.assertEqual(journal.read_text(encoding="utf-8"), expected)
                    self.assertEqual(
                        [path.name for path in Path(directory).iterdir()],
                        ["route.json"],
                    )


if __name__ == "__main__":
    unittest.main()
