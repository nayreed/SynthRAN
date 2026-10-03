"""The staged publisher/collector runtime and host scripts run without a checkout."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import tomllib
import unittest
import uuid

import yaml

from synthran.execution import runner
from tests.fixtures.source_analysis import (
    ROOT,
    dynamic_imports,
    imports_of,
    internal_target,
    module_name,
    tracked_files,
)

FAKE_MQTT = ROOT / "tests/fixtures/fake_mqtt"
STDLIB = set(sys.stdlib_module_names) | {"__future__"}
THIRD_PARTY = {"paho": "paho-mqtt"}
# Imports in staged modules that the remote commands never reach, and why.
UNSTAGED_IMPORTS = {
    (
        "synthran.cli",
        "synthran.execution.runner",
    ): "reader commands run on the controller",
    ("synthran.cli", "synthran.workload.trace"): "model runs happen on the controller",
    ("synthran.cli", "synthran.commands"): (
        "testbed, qualification, path and archive commands run on the controller"
    ),
    ("synthran.cli", "synthran.results.reconcile"): (
        "reconciliation runs on the controller"
    ),
    ("synthran.workload", "synthran.workload.trace"): (
        "the package generate() wrapper serves controller model runs"
    ),
    ("synthran.workload.bundle", "synthran.composition.readers"): (
        "validate_bundle and import_bundle run on the controller; the hosts receive "
        "events.jsonl without its source-manifest.json"
    ),
    ("synthran.workload.bundle", "synthran.ambient_iot.scenario"): (
        "import_bundle runs on the controller"
    ),
}
# Standalone host scripts and the file name each one has on the host.
HOST_SCRIPTS = {
    "synthran/agents/route.py": "route.py",
    "synthran/agents/wrong_route.py": "wrong_route.py",
    "synthran/execution/translation.py": "translation.py",
    "synthran/agents/publisher_cleanup.py": "cleanup.py",
}
PREPARE_TASKS = (
    ROOT / "synthran/execution/ansible/roles/reader_service/tasks/prepare.yml"
)
HEAVY_MODULES = {"numpy", "pandas", "simpy", "yaml", "jsonschema", "matplotlib"}
# Bootstrap for an interpreter started with -S -E -s from an empty directory.
_BOOTSTRAP = textwrap.dedent(
    """
    import json, runpy, sys
    paths, report, mode, target = sys.argv[1:5]
    sys.path[:0] = json.loads(paths)
    sys.argv = [target, *sys.argv[5:]]
    try:
        if mode == "module":
            runpy.run_module(target, run_name="__main__", alter_sys=True)
        else:
            runpy.run_path(target, run_name="__main__")
    finally:
        loaded = {
            name: getattr(module, "__file__", None)
            for name, module in list(sys.modules.items())
        }
        with open(report, "w", encoding="utf-8") as stream:
            json.dump(loaded, stream)
    """
)


def _isolated(
    directory: Path,
    paths: list[Path],
    mode: str,
    target: str,
    argv: list[str],
    environment: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], dict[str, str | None]]:
    report = directory / f"modules-{uuid.uuid4().hex}.json"
    completed = subprocess.run(
        [
            sys.executable,
            "-S",
            "-E",
            "-s",
            "-c",
            _BOOTSTRAP,
            json.dumps([str(path) for path in paths]),
            str(report),
            mode,
            target,
            *argv,
        ],
        cwd=directory,
        env={"PATH": os.environ.get("PATH", ""), **(environment or {})},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return completed, json.loads(report.read_text(encoding="utf-8"))


def _staged_modules() -> dict[str, str]:
    return {
        module_name(f"synthran/{relative}"): f"synthran/{relative}"
        for relative in runner.STAGED_RUNTIME
    }


class StagedRuntimeClosureTests(unittest.TestCase):
    def test_staged_modules_import_only_staged_code_and_declared_packages(self) -> None:
        staged = _staged_modules()
        unexpected, seen = [], set()
        for source, relative in staged.items():
            for edge in imports_of(source, relative):
                target = internal_target(edge.target)
                root = edge.target.split(".")[0]
                if target:
                    if target in staged or target == "synthran":
                        continue
                    seen.add((source, target))
                    if (source, target) not in UNSTAGED_IMPORTS:
                        unexpected.append(edge)
                elif root not in STDLIB and root not in THIRD_PARTY:
                    unexpected.append(edge)
                elif root in THIRD_PARTY and not edge.lazy:
                    unexpected.append(edge)
            for line, call, name in dynamic_imports(relative):
                if name is None or name.split(".")[0] not in STDLIB:
                    unexpected.append((relative, line, call, name))
        self.assertEqual(unexpected, [])
        self.assertEqual(seen, set(UNSTAGED_IMPORTS), "remove resolved exclusions")

    def test_staged_runtime_matches_its_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "runtime"
            copied = runner.stage_runtime(destination)
            staged = sorted(
                path.relative_to(destination).as_posix()
                for path in destination.rglob("*")
                if path.is_file()
            )
            self.assertEqual(
                staged, sorted(f"synthran/{name}" for name in runner.STAGED_RUNTIME)
            )
            self.assertEqual(len(copied), len(runner.STAGED_RUNTIME))
            for relative in staged:
                self.assertEqual(
                    (destination / relative).read_bytes(),
                    (ROOT / relative).read_bytes(),
                )

    def test_remote_dependency_pin_matches_the_package(self) -> None:
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        pins = [
            requirement
            for requirement in project["project"]["optional-dependencies"]["model"]
            if requirement.startswith("paho-mqtt==")
        ]
        self.assertEqual(len(pins), 1)
        installers = {}
        for relative in tracked_files("synthran"):
            if relative.endswith(".yml"):
                text = (ROOT / relative).read_text(encoding="utf-8")
                found = set(re.findall(r"paho-mqtt==[0-9.]+", text))
                if found:
                    installers[relative] = found
        self.assertEqual(
            set(installers),
            {
                "synthran/execution/ansible/roles/reader_service/tasks/physical.yml",
                "synthran/execution/ansible/roles/reader_service/tasks/software.yml",
                "synthran/services/ansible/roles/mqtt_service/tasks/main.yml",
            },
        )
        for relative, found in installers.items():
            self.assertEqual(found, set(pins), relative)

    def test_hosts_receive_the_runtime_and_trace_without_its_manifest(self) -> None:
        for relative in (
            "synthran/execution/ansible/roles/reader_service/tasks/physical.yml",
            "synthran/execution/ansible/roles/reader_service/tasks/software.yml",
            "synthran/services/ansible/roles/mqtt_service/tasks/main.yml",
        ):
            text = (ROOT / relative).read_text(encoding="utf-8")
            self.assertIn("{{ run_dir }}/runtime/", text, relative)
            self.assertNotIn("source-manifest", text, relative)


class IsolatedRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.runtime = self.root / "runtime"
        runner.stage_runtime(self.runtime)
        self.work = self.root / "work"
        self.work.mkdir()

    def _assert_isolated(self, modules: dict[str, str | None]) -> None:
        for name, origin in modules.items():
            top = name.split(".")[0]
            self.assertNotIn(top, HEAVY_MODULES, name)
            if top == "synthran":
                self.assertTrue(
                    origin and Path(origin).is_relative_to(self.runtime), (name, origin)
                )
            if top == "paho":
                self.assertTrue(
                    origin and Path(origin).is_relative_to(FAKE_MQTT), (name, origin)
                )

    def _trace(self) -> Path:
        trace = self.work / "events.jsonl"
        rows = []
        for index, offset in enumerate((0.0, 0.05, 0.1)):
            payload = json.dumps(
                {"event_id": f"e{index}", "device": "sensor-a"}, sort_keys=True
            )
            rows.append(
                {
                    "event_id": f"e{index}",
                    "device": "sensor-a",
                    "reader_id": "reader-0",
                    "topic": "synthran/sensor-a",
                    "payload": payload,
                    "payload_sha256": hashlib.sha256(payload.encode()).hexdigest(),
                    "time_offset_s": offset,
                }
            )
        trace.write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
        )
        return trace

    def test_replay_publishes_a_trace_from_the_staged_runtime(self) -> None:
        trace = self._trace()
        password = self.work / "password"
        password.write_text("secret\n", encoding="utf-8")
        password.chmod(0o600)
        broker_log = self.root / "fake-broker.jsonl"
        completed, modules = _isolated(
            self.work,
            [self.runtime, FAKE_MQTT],
            "module",
            "synthran.cli",
            [
                "workload",
                "replay",
                "--trace",
                str(trace),
                "--broker",
                "127.0.0.1",
                "--bind-address",
                "127.0.0.2",
                "--username",
                "publisher",
                "--password-file",
                str(password),
                "--drain-seconds",
                "0",
                "--reader",
                "reader-0",
                "--output",
                str(self.work / "publisher.jsonl"),
            ],
            {"FAKE_MQTT_LOG": str(broker_log)},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self._assert_isolated(modules)
        self.assertIn("synthran.workload.replay", modules)
        records = [
            json.loads(line)
            for line in (self.work / "publisher.jsonl").read_text().splitlines()
        ]
        kinds = [record["record_type"] for record in records]
        self.assertEqual(kinds[0], "session")
        self.assertEqual(kinds.count("publish"), 3)
        self.assertEqual(kinds.count("ack"), 3)
        self.assertEqual(kinds[-1], "session_end")
        self.assertTrue(
            all(
                record["accepted"] and record["publish_rc"] == 0
                for record in records
                if record["record_type"] == "publish"
            )
        )
        published = [
            json.loads(line)
            for line in broker_log.read_text().splitlines()
            if json.loads(line)["call"] == "publish"
        ]
        self.assertEqual(
            [json.loads(row["payload"])["event_id"] for row in published],
            ["e0", "e1", "e2"],
        )

    def test_collect_records_receipts_from_the_staged_runtime(self) -> None:
        inbox = self.root / "inbox.jsonl"
        inbox.write_text(
            json.dumps(
                {
                    "topic": "synthran/sensor-a",
                    "payload": json.dumps({"event_id": "e0", "device": "sensor-a"}),
                }
            )
            + "\n"
            + json.dumps({"topic": "synthran/sensor-a", "payload": "not json"})
            + "\n",
            encoding="utf-8",
        )
        ready = self.work / "ready/collector-ready.json"
        completed, modules = _isolated(
            self.work,
            [self.runtime, FAKE_MQTT],
            "module",
            "synthran.cli",
            [
                "workload",
                "collect",
                "--output",
                str(self.work / "broker.jsonl"),
                "--ready-file",
                str(ready),
            ],
            {
                "FAKE_MQTT_LOG": str(self.root / "fake-broker.jsonl"),
                "FAKE_MQTT_INBOX": str(inbox),
            },
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self._assert_isolated(modules)
        records = [
            json.loads(line)
            for line in (self.work / "broker.jsonl").read_text().splitlines()
        ]
        self.assertEqual(
            [record["record_type"] for record in records],
            [
                "collector_ready",
                "receipt",
                "invalid_receipt",
                "collector_disconnected",
                "collector_end",
            ],
        )
        self.assertEqual(records[1]["event_id"], "e0")
        self.assertFalse(ready.exists(), "ready marker must not outlive the collector")

    def test_agents_keep_their_names_on_the_host(self) -> None:
        tasks = yaml.safe_load(PREPARE_TASKS.read_text(encoding="utf-8"))
        staged = {}
        for task in tasks:
            copy = task.get("ansible.builtin.copy", {})
            source = str(copy.get("src", ""))
            if source.startswith("{{ synthran_source_root }}/"):
                staged[source.split("}}/", 1)[1]] = Path(copy["dest"]).name
        self.assertEqual(
            staged,
            {
                relative: name
                for relative, name in HOST_SCRIPTS.items()
                if relative.startswith("synthran/agents/")
            },
        )

    def test_host_scripts_run_standalone_with_the_standard_library(self) -> None:
        checks = {
            "route.py": (
                "validate_path",
                {
                    "source": {
                        "address": "12.1.1.11",
                        "interface": "oaitun_ue1",
                        "execution": {
                            "kind": "software_namespace",
                            "namespace": "oai",
                            "pod": "oai-nr-ue-abc",
                            "container": "nr-ue",
                        },
                    },
                    "destination": {"address": "172.28.2.77"},
                },
            ),
            "translation.py": (
                "parse_conntrack_line",
                "ipv4 2 tcp 6 431999 ESTABLISHED src=12.1.1.11 dst=172.28.2.77 "
                "sport=40000 dport=1883 src=172.28.2.77 dst=10.0.0.5 sport=1883 "
                "dport=40000 [ASSURED] mark=0 use=1",
            ),
        }
        for relative, name in HOST_SCRIPTS.items():
            script = self.work / name
            shutil.copyfile(ROOT / relative, script)
            with self.subTest(script=relative):
                completed, modules = _isolated(
                    self.work, [], "path", str(script), ["--help"]
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertTrue(completed.stdout.startswith("usage:"))
                self.assertFalse(
                    [name for name in modules if name.split(".")[0] == "synthran"]
                )
                self.assertFalse(
                    [name for name in modules if name.split(".")[0] in HEAVY_MODULES]
                )
        for name, (function, argument) in checks.items():
            probe = self.work / f"probe_{name}"
            probe.write_text(
                textwrap.dedent(
                    f"""
                    import json, runpy, sys
                    namespace = runpy.run_path({str(self.work / name)!r})
                    print(json.dumps(namespace[{function!r}](json.loads(sys.argv[1]))))
                    """
                ),
                encoding="utf-8",
            )
            with self.subTest(function=function):
                completed, _ = _isolated(
                    self.work, [], "path", str(probe), [json.dumps(argument)]
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                result = json.loads(completed.stdout)
                if function == "parse_conntrack_line":
                    self.assertEqual(
                        result["original"]["destination"], ["172.28.2.77", 1883]
                    )
                else:
                    self.assertIsNone(result)
        marker = f"/nonexistent-{uuid.uuid4().hex}/publisher.jsonl"
        completed, _ = _isolated(
            self.work,
            [],
            "path",
            str(self.work / "cleanup.py"),
            ["--marker", marker],
        )
        self.assertEqual((completed.returncode, completed.stdout), (0, "0\n"))
        override = self.work / "probe_wrong_route.py"
        override.write_text(
            textwrap.dedent(
                f"""
                import runpy
                namespace = runpy.run_path({str(self.work / "wrong_route.py")!r})
                try:
                    namespace["WrongRouteOverride"](
                        {{"source": {{"execution": {{"kind": "physical_host"}}}}}},
                        "journal.json",
                    )
                except ValueError as error:
                    print(error)
                """
            ),
            encoding="utf-8",
        )
        completed, _ = _isolated(self.work, [], "path", str(override), [])
        self.assertEqual(
            completed.stdout,
            "wrong-route qualification is restricted to a software UE namespace\n",
        )


if __name__ == "__main__":
    unittest.main()
