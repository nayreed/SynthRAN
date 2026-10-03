"""Execute recovery tasks locally with a deterministic Kubernetes boundary."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

from synthran.execution.path import build_reader_path_plan
from tests.fixtures.reader_path import executions, service

ROOT = Path(__file__).resolve().parents[1]


class ReaderKubernetesContextContractTests(unittest.TestCase):
    def test_split_worker_reader_plays_reuse_deployment_root_context(self):
        join = (
            ROOT / "deployment/roles/setup/k8s/cluster_join/tasks/main.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("dest: /root/.kube/config", join)

        live = yaml.safe_load(
            (ROOT / "deployment/playbooks/verify_live_testbed.yml").read_text(
                encoding="utf-8"
            )
        )
        software_probe = next(
            play
            for play in live
            if play.get("name")
            == "Recheck software UE identity and source-bound user plane"
        )
        self.assertEqual(software_probe["hosts"], "ran_node")
        self.assertTrue(software_probe["become"])
        self.assertNotIn("KUBECONFIG", software_probe.get("environment", {}))

        for name in ("prepare.yml", "publish.yml", "recover.yml"):
            with self.subTest(playbook=name):
                path = ROOT / "synthran/execution/ansible/playbooks" / name
                source = path.read_text(encoding="utf-8")
                play = yaml.safe_load(source)[0]
                self.assertEqual(play["hosts"], "reader_hosts")
                self.assertTrue(play["become"])
                self.assertNotIn("KUBECONFIG", play.get("environment", {}))


@unittest.skipUnless(
    shutil.which("ansible-playbook"), "Ansible deployment extra is required"
)
class RecoveryPlaybookTests(unittest.TestCase):
    def recover(self, *, software=False, state="running", replaced=False, staged=True):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        staging = root / "runtime"
        if staged:
            staging.mkdir()
            (staging / "password").write_text("private-fixture")
            (staging / "publisher.jsonl").write_text('{"partial": true}\n')
        path = build_reader_path_plan(executions(shared=not software), service()[1])[
            "paths"
        ][0]
        key = hashlib.sha256(path["path_id"].encode()).hexdigest()
        container = "sr-test-" + key[:12]
        status = {
            "metadata": {"uid": "replacement" if replaced else "fixture-pod-uid"},
            "spec": {"ephemeralContainers": [{"name": container}]},
            "status": {
                "ephemeralContainerStatuses": [
                    {"name": container, "state": {state: {}}}
                ]
            },
        }
        state_file = root / "pod.json"
        state_file.write_text(json.dumps(status))
        kubectl = root / "kubectl"
        kubectl.write_text(f"""#!{sys.executable}
import json, sys
from pathlib import Path
p = Path({str(state_file)!r})
pod = json.loads(p.read_text())
with Path({str(root / "commands.jsonl")!r}).open('a') as stream:
    stream.write(json.dumps(sys.argv[1:]) + '\\n')
if sys.argv[1] == 'get':
    print(json.dumps(pod))
elif sys.argv[-1] == 'kill -TERM 1':
    pod['status']['ephemeralContainerStatuses'][0]['state'] = {{'terminated': {{'exitCode': 0}}}}
    p.write_text(json.dumps(pod))
elif sys.argv[1] != 'exec':
    raise SystemExit(1)
""")
        kubectl.chmod(0o700)
        variables = {
            "reader_path": path,
            "reader_service_directory": str(staging),
            "synthran_operation_id": "test",
            "run_dir": str(root),
            "kubectl_bin": str(kubectl),
        }
        (root / "vars.yml").write_text(yaml.safe_dump(variables))
        (root / "ansible.cfg").write_text("[defaults]\nretry_files_enabled = false\n")
        (root / "recover.yml").write_text(
            yaml.safe_dump(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "tasks": [
                            {
                                "ansible.builtin.include_role": {
                                    "name": "reader_service",
                                    "tasks_from": "recover.yml",
                                }
                            }
                        ],
                    }
                ]
            )
        )
        env = {
            **os.environ,
            "ANSIBLE_CONFIG": str(root / "ansible.cfg"),
            "ANSIBLE_ROLES_PATH": str(ROOT / "synthran/execution/ansible/roles"),
        }
        result = subprocess.run(
            [
                shutil.which("ansible-playbook"),
                "-i",
                "localhost,",
                "-e",
                "@" + str(root / "vars.yml"),
                str(root / "recover.yml"),
            ],
            env=env,
            text=True,
            capture_output=True,
            timeout=90,
        )
        return result, root, staging, key

    def test_partial_physical_preparation_removes_credential_and_keeps_evidence(self):
        result, root, staging, key = self.recover()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((staging / "password").exists())
        self.assertEqual(
            json.loads((root / f"publisher-{key}.jsonl").read_text()), {"partial": True}
        )

    def test_unattempted_path_requires_no_remote_runtime(self):
        result, root, _, _ = self.recover(software=True, staged=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((root / "commands.jsonl").exists())

    def test_partial_software_preparation_terminates_owned_container(self):
        result, root, _, _ = self.recover(software=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        pod = json.loads((root / "pod.json").read_text())
        self.assertIn(
            "terminated", pod["status"]["ephemeralContainerStatuses"][0]["state"]
        )

    def test_pending_container_retains_operation_for_recovery(self):
        result, root, _, _ = self.recover(software=True, state="waiting")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("still pending", result.stdout)
        self.assertNotIn("kill -TERM", (root / "commands.jsonl").read_text())

    def test_replacement_pod_is_never_mutated(self):
        result, root, _, _ = self.recover(software=True, replaced=True)
        self.assertNotEqual(result.returncode, 0)
        commands = [
            json.loads(line)
            for line in (root / "commands.jsonl").read_text().splitlines()
        ]
        self.assertTrue(commands)
        self.assertTrue(all(command[0] == "get" for command in commands))


if __name__ == "__main__":
    unittest.main()
