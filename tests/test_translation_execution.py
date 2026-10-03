"""Exercise the actual publisher tasks and helper across the Ansible boundary."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

from synthran.execution import translation
from synthran.execution.evidence import attest_delivery
from tests.fixtures.reader_service import nat_fixture

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "synthran/execution/ansible/roles/reader_service/tasks/main.yml"


class TranslationRuntimeTests(unittest.TestCase):
    def test_capture_falls_back_to_pinned_containerd_task_netns(self):
        values, record, authority, context = nat_fixture()
        authority["observed_at"] = datetime.now(timezone.utc).isoformat()
        authority.pop("authority_hash")
        translation.seal(authority, "authority_hash")
        session = values[2][0]
        calls = []

        def run(argv):
            calls.append(argv)
            if "configmap" in argv:
                return subprocess.CompletedProcess(
                    argv,
                    0,
                    json.dumps(
                        {
                            "data": {
                                "manifest.json": json.dumps(
                                    {
                                        "configuration_hash": context[
                                            "configuration_hash"
                                        ]
                                    }
                                )
                            }
                        }
                    ),
                    "",
                )
            if len(argv) > 1 and argv[0] == "kubectl" and argv[1] == "get":
                return subprocess.CompletedProcess(
                    argv,
                    0,
                    json.dumps(
                        {
                            "metadata": {"name": "upf1", "uid": "pod-uid"},
                            "status": {
                                "containerStatuses": [
                                    {
                                        "name": "upf",
                                        "containerID": "containerd://test",
                                        "ready": True,
                                        "state": {"running": {}},
                                    }
                                ]
                            },
                        }
                    ),
                    "",
                )
            if len(argv) > 1 and argv[0] == "kubectl" and argv[1] == "exec":
                return subprocess.CompletedProcess(argv, 1, "", "procfs hidden")
            if argv[:5] == ["ctr", "-n", "k8s.io", "tasks", "list"]:
                return subprocess.CompletedProcess(
                    argv, 0, "TASK PID STATUS\ntest 4321 RUNNING\n", ""
                )
            if argv == ["cat", "/proc/4321/net/nf_conntrack"]:
                return subprocess.CompletedProcess(argv, 0, record["line"] + "\n", "")
            return subprocess.CompletedProcess(argv, 1, "", "unexpected command")

        with patch.object(translation, "_run", side_effect=run):
            captured = translation.attest(authority, session)

        self.assertEqual(captured["capture_method"], "containerd_task_proc")
        self.assertEqual(captured["task_pid"], 4321)
        self.assertEqual(captured["container_id"], "containerd://test")
        self.assertIn(["cat", "/proc/4321/net/nf_conntrack"], calls)

    def test_capture_falls_back_to_pinned_containerd_netlink_conntrack(self):
        values, record, authority, context = nat_fixture()
        authority["observed_at"] = datetime.now(timezone.utc).isoformat()
        authority.pop("authority_hash")
        translation.seal(authority, "authority_hash")
        session = values[2][0]
        calls = []

        def run(argv):
            calls.append(argv)
            if "configmap" in argv:
                return subprocess.CompletedProcess(
                    argv,
                    0,
                    json.dumps(
                        {
                            "data": {
                                "manifest.json": json.dumps(
                                    {
                                        "configuration_hash": context[
                                            "configuration_hash"
                                        ]
                                    }
                                )
                            }
                        }
                    ),
                    "",
                )
            if len(argv) > 1 and argv[0] == "kubectl" and argv[1] == "get":
                return subprocess.CompletedProcess(
                    argv,
                    0,
                    json.dumps(
                        {
                            "metadata": {"name": "upf1", "uid": "pod-uid"},
                            "status": {
                                "containerStatuses": [
                                    {
                                        "name": "upf",
                                        "containerID": "containerd://test",
                                        "ready": True,
                                        "state": {"running": {}},
                                    }
                                ]
                            },
                        }
                    ),
                    "",
                )
            if len(argv) > 1 and argv[0] == "kubectl" and argv[1] == "exec":
                return subprocess.CompletedProcess(argv, 1, "", "procfs hidden")
            if argv[:5] == ["ctr", "-n", "k8s.io", "tasks", "list"]:
                return subprocess.CompletedProcess(
                    argv, 0, "TASK PID STATUS\ntest 4321 RUNNING\n", ""
                )
            if argv and argv[0] == "cat":
                return subprocess.CompletedProcess(argv, 1, "", "procfs absent")
            if argv == [
                "nsenter",
                "-t",
                "4321",
                "-n",
                "conntrack",
                "-L",
                "-p",
                "tcp",
                "-o",
                "extended",
            ]:
                return subprocess.CompletedProcess(argv, 0, record["line"] + "\n", "")
            return subprocess.CompletedProcess(argv, 1, "", "unexpected command")

        with patch.object(translation, "_run", side_effect=run):
            captured = translation.attest(authority, session)

        self.assertEqual(captured["capture_method"], "containerd_task_netlink")
        self.assertEqual(captured["task_pid"], 4321)
        self.assertEqual(captured["container_id"], "containerd://test")
        self.assertIn(
            [
                "nsenter",
                "-t",
                "4321",
                "-n",
                "conntrack",
                "-L",
                "-p",
                "tcp",
                "-o",
                "extended",
            ],
            calls,
        )

    def test_capture_rejects_replaced_upf_and_wrong_cluster(self):
        for failure in ("cluster", "before", "during", "unreadable", "ambiguous"):
            with self.subTest(failure=failure):
                values, record, authority, context = nat_fixture()
                authority["observed_at"] = datetime.now(timezone.utc).isoformat()
                authority.pop("authority_hash")
                translation.seal(authority, "authority_hash")
                calls = []

                def run(argv):
                    calls.append(argv)
                    if "configmap" in argv:
                        output = json.dumps(
                            {
                                "data": {
                                    "manifest.json": json.dumps(
                                        {
                                            "configuration_hash": "wrong"
                                            if failure == "cluster"
                                            else context["configuration_hash"]
                                        }
                                    )
                                }
                            }
                        )
                    elif argv[1] == "get":
                        reads = sum("pod" in command for command in calls)
                        changed = (
                            failure == "before" or failure == "during" and reads > 1
                        )
                        output = json.dumps(
                            {
                                "metadata": {
                                    "name": "upf1",
                                    "uid": "changed" if changed else "pod-uid",
                                },
                                "status": {
                                    "containerStatuses": [
                                        {
                                            "name": "upf",
                                            "containerID": "containerd://test",
                                            "ready": True,
                                            "state": {"running": {}},
                                        }
                                    ]
                                },
                            }
                        )
                    elif argv and argv[0] == "ctr":
                        return subprocess.CompletedProcess(argv, 1, "", "unavailable")
                    elif argv and argv[0] == "cat":
                        return subprocess.CompletedProcess(argv, 1, "", "unavailable")
                    else:
                        if failure == "unreadable":
                            return subprocess.CompletedProcess(
                                argv, 1, "", "unavailable"
                            )
                        output = record["line"] + "\n"
                        if failure == "ambiguous":
                            output *= 2
                    return subprocess.CompletedProcess(argv, 0, output, "")

                with (
                    patch.object(translation, "_run", side_effect=run),
                    self.assertRaises(ValueError),
                ):
                    translation.attest(authority, values[2][0])


class PermanentYamlTests(unittest.TestCase):
    def test_every_permanent_role_file_parses(self):
        for path in (ROOT / "synthran").glob("**/ansible/**/*.yml"):
            with self.subTest(path=path.relative_to(ROOT)):
                yaml.safe_load(path.read_text())


@unittest.skipUnless(
    shutil.which("ansible-playbook"), "Ansible deployment extra is required"
)
class PublisherTaskExecutionTests(unittest.TestCase):
    def run_play(self, root, play, variables, *, syntax=False):
        (root / "play.yml").write_text(yaml.safe_dump(play, sort_keys=False))
        (root / "vars.yml").write_text(yaml.safe_dump(variables))
        (root / "ansible.cfg").write_text("[defaults]\nretry_files_enabled = false\n")
        command = [
            shutil.which("ansible-playbook"),
            "-i",
            "localhost,",
            "-e",
            "@" + str(root / "vars.yml"),
        ]
        if syntax:
            command.append("--syntax-check")
        environment = {
            **os.environ,
            "ANSIBLE_CONFIG": str(root / "ansible.cfg"),
            "ANSIBLE_ROLES_PATH": str(ROOT / "synthran/execution/ansible/roles"),
        }
        result = subprocess.run(
            [*command, str(root / "play.yml")],
            env=environment,
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_static_loading_covers_the_actual_publisher_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_play(
                Path(tmp),
                [
                    {
                        "hosts": "localhost",
                        "gather_facts": False,
                        "tasks": [
                            {"ansible.builtin.import_role": {"name": "reader_service"}}
                        ],
                    }
                ],
                {},
                syntax=True,
            )

    def test_real_socket_reader_and_translation_script_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            values, record, _, context = nat_fixture()
            session = values[2][0]
            session["anchor_epoch_ns"] = int(
                datetime.now(timezone.utc).timestamp() * 1e9
            )
            (root / "publisher.jsonl").write_text(json.dumps(session) + "\n")
            (root / "venv/bin").mkdir(parents=True)
            (root / "venv/bin/python").symlink_to(sys.executable)
            pod = {
                "metadata": {"name": "upf1", "uid": "pod-uid", "labels": {"nf": "upf"}},
                "status": {
                    "phase": "Running",
                    "containerStatuses": [
                        {
                            "name": "upf",
                            "containerID": "containerd://test",
                            "ready": True,
                            "state": {"running": {}},
                        }
                    ],
                },
            }
            kubectl = root / "kubectl"
            kubectl.write_text(f"""#!{sys.executable}
import json, sys
pod = {pod!r}
if 'configmap' in sys.argv:
    print(json.dumps({{'data': {{'manifest.json': json.dumps({{'configuration_hash': {context["configuration_hash"]!r}}})}}}}))
elif 'pods' in sys.argv:
    print(json.dumps({{'items': [pod]}}))
elif 'pod' in sys.argv:
    print(json.dumps(pod))
elif sys.argv[1] == 'exec':
    print({record["line"]!r})
else:
    sys.exit(1)
""")
            kubectl.chmod(0o700)
            # Run task definitions from production, including their Jinja, delegates,
            # executable selection, socket JSON reader, and evidence-file persistence.
            names = {
                "Pin UPF runtime authority before publication",
                "Retain independently pinned UPF authority",
                "Create operation-owned UPF evidence directory",
                "Stage pinned UPF authority for the capture helper",
                "Wait for the active publisher socket identity",
                "Record the active publisher socket identity",
                "Attest selected UPF translation while the MQTT socket is active",
                "Retain active UPF translation evidence",
            }
            block = next(
                task["block"]
                for task in yaml.safe_load(ROLE.read_text())
                if "block" in task
            )
            tasks = [task for task in block if task.get("name") in names]
            self.assertEqual(len(tasks), len(names))
            variables = {
                "ansible_become": False,
                "ansible_connection": "local",
                "reader_service_directory": str(root),
                "reader_service_runtime_directory": str(root),
                "reader_service_software": False,
                "reader_service_exec_prefix": [],
                "reader_service_key": "fixture",
                "reader_path": values[0]["paths"][0],
                "core_node_name": "localhost",
                "kubectl_bin": str(kubectl),
                "synthran_source_root": str(ROOT),
                "synthran_translation_context": context,
                "synthran_translation_core": context["core"],
                "run_dir": str(root),
            }
            self.run_play(
                root,
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "tasks": tasks,
                    }
                ],
                variables,
            )
            captured = json.loads((root / "translation-fixture.json").read_text())
            authority = json.loads(
                (root / "translation-authority-fixture.json").read_text()
            )
            values[2][-1]["ended_utc"] = datetime.now(timezone.utc).isoformat()
            path_id = values[0]["paths"][0]["path_id"]
            result = attest_delivery(
                *values,
                {path_id: captured},
                translation_authorities={path_id: authority},
                translation_context=context,
            )
            self.assertEqual(result["status"], "verified-delivery")


if __name__ == "__main__":
    unittest.main()
