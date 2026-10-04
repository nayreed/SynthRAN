"""Failure injection for the permanent reader operation lifecycle."""

from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from synthran.core.errors import read_failure
from synthran.execution import runner
from synthran.testbed.state import content_hash
from tests.fixtures.reader_path import executions, service
from tests.fixtures.reader_service import fixture


class PublisherReadinessTests(unittest.TestCase):
    def test_preparation_is_followed_by_live_binding_checks(self):
        for mutation in (None, "before", "after"):
            with (
                self.subTest(mutation=mutation),
                tempfile.TemporaryDirectory() as tmp,
                ExitStack() as stack,
            ):
                run = Path(tmp)
                runner.write_json(run / "mqtt-service.json", service()[1])
                graph = executions(shared=True)
                graph["live_evidence_observed_at"] = datetime.now(
                    timezone.utc
                ).isoformat()
                graph["execution_hash"] = content_hash(
                    {k: v for k, v in graph.items() if k != "execution_hash"}
                )
                plan = runner.build_reader_path_plan(graph, service()[1])
                identity = run / "identity.json"
                identity.write_text(
                    json.dumps(
                        {
                            "deployment": {
                                "core": "oai",
                                "topology": {"namespace": "oai"},
                            }
                        }
                    )
                )
                attachment = {
                    "deployment": {},
                    "identity_file": str(identity),
                    "configuration_hash": "sha256:configuration-a",
                }
                calls = []
                probes = []

                def refresh(*args):
                    phase = "before" if not probes else "after"
                    probes.append(phase)
                    calls.append(phase)
                    if mutation == phase:
                        graph["readers"][0]["live"]["address"] = "192.0.2.22"
                        graph["execution_hash"] = content_hash(
                            {k: v for k, v in graph.items() if k != "execution_hash"}
                        )
                    return graph

                stack.enter_context(
                    patch.object(runner, "refresh", side_effect=refresh)
                )
                stack.enter_context(
                    patch.object(
                        runner,
                        "resolve_live_reader_executions",
                        side_effect=lambda _, live: live,
                    )
                )
                stack.enter_context(
                    patch.object(
                        runner,
                        "publisher_inventory",
                        return_value=run / "inventory.yml",
                    )
                )
                stack.enter_context(
                    patch.object(
                        runner,
                        "playbook",
                        side_effect=lambda name, *a, **kw: calls.append(name),
                    )
                )

                def action():
                    return runner.publish_paths(
                        run,
                        run,
                        {
                            "synthran_operation_id": "op-1",
                            "synthran_translation_core": "oai",
                        },
                        attachment,
                        {},
                        plan,
                    )

                if mutation:
                    with self.assertRaises(ValueError):
                        action()
                    if mutation == "before":
                        self.assertNotIn("publish.yml", calls)
                else:
                    action()
                    self.assertEqual(
                        calls, ["prepare.yml", "before", "publish.yml", "after"]
                    )
                    self.assertEqual(len(list(run.glob("execution-*.json"))), 2)


class BoundOperationTests(unittest.TestCase):
    """Publication and wrong-route qualification re-prove one path around use."""

    OPERATIONS = {
        "publish": {
            "playbook": "publish.yml",
            "before": "reader UE/session binding changed while preparing its runtime",
            "after": "reader UE/session binding changed during publication",
        },
        "wrong-route": {
            "playbook": "qualify_wrong_route.yml",
            "before": (
                "reader UE/session binding changed before wrong-route qualification"
            ),
            "after": "reader UE/session binding changed during wrong-route qualification",
        },
    }

    def _operate(self, operation, mutation, run):
        runner.write_json(run / "mqtt-service.json", service()[1])
        graph = executions()
        observed = datetime.now(timezone.utc).isoformat()
        graph["live_evidence_observed_at"] = (
            "2000-01-01T00:00:00+00:00" if mutation == "stale" else observed
        )

        def seal():
            graph["execution_hash"] = content_hash(
                {k: v for k, v in graph.items() if k != "execution_hash"}
            )

        seal()
        plan = runner.build_reader_path_plan(graph, service()[1])
        plan["paths"] = plan["paths"][:1]
        path = plan["paths"][0]
        key = hashlib.sha256(path["path_id"].encode()).hexdigest()
        identity = run / "identity.json"
        identity.write_text(
            json.dumps(
                {"deployment": {"core": "oai", "topology": {"namespace": "oai"}}}
            )
        )
        attachment = {
            "deployment": {},
            "identity_file": str(identity),
            "configuration_hash": "sha256:configuration-a",
        }
        calls, variables = [], {}

        def refresh(*_args):
            phase = "before" if "refresh:before" not in calls else "after"
            calls.append(f"refresh:{phase}")
            if mutation == phase:
                graph["readers"][0]["live"]["address"] = "192.0.2.22"
                seal()
            return graph

        def playbook(name, _run, _private, values, **_kwargs):
            calls.append(name)
            variables[name] = values
            if name == "qualify_wrong_route.yml":
                runner.write_json(
                    run / f"wrong-route-{key}.json",
                    {"status": "rejected-as-expected", "path_id": path["path_id"]},
                )

        with ExitStack() as stack:
            for name, value in (
                ("refresh", refresh),
                ("playbook", playbook),
                ("resolve_live_reader_executions", lambda _, live: live),
                ("publisher_inventory", lambda *a, **kw: run / "inventory.yml"),
            ):
                stack.enter_context(patch.object(runner, name, side_effect=value))
            arguments = (
                run,
                run,
                {"synthran_operation_id": "op-1", "synthran_translation_core": "oai"},
                attachment,
                {},
                plan,
            )
            try:
                if operation == "publish":
                    runner.publish_paths(*arguments)
                else:
                    runner.qualify_wrong_route_paths(*arguments)
            except ValueError as error:
                return calls, variables, key, str(error)
        return calls, variables, key, None

    def test_both_operations_prepare_then_reprove_the_binding_around_use(self):
        for operation, expected in self.OPERATIONS.items():
            for mutation in (None, "stale", "before", "after"):
                with (
                    self.subTest(operation=operation, mutation=mutation),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    run = Path(tmp)
                    calls, variables, key, error = self._operate(
                        operation, mutation, run
                    )
                    used = expected["playbook"]
                    written = sorted(p.name for p in run.glob("execution-*.json"))
                    if mutation in (None, "after"):
                        self.assertEqual(
                            calls,
                            ["prepare.yml", "refresh:before", used, "refresh:after"],
                        )
                        self.assertEqual(
                            variables[used]["synthran_binding_observed_at"],
                            json.loads((run / written[0]).read_text())[
                                "live_evidence_observed_at"
                            ],
                        )
                    else:
                        self.assertEqual(calls, ["prepare.yml", "refresh:before"])
                    if mutation is None:
                        self.assertIsNone(error)
                        self.assertEqual(
                            written,
                            [
                                f"execution-after-{key}.json",
                                f"execution-before-{key}.json",
                            ],
                        )
                    elif mutation == "stale":
                        self.assertEqual(error, "observation is stale or in the future")
                        self.assertEqual(written, [])
                    elif mutation == "before":
                        self.assertEqual(error, expected["before"])
                        self.assertEqual(written, [])
                    else:
                        self.assertEqual(error, expected["after"])
                        self.assertEqual(written, [f"execution-before-{key}.json"])
                    translated = "synthran_translation_context" in variables.get(
                        "prepare.yml", {}
                    )
                    self.assertIs(translated, operation == "publish")

    def test_wrong_route_accepts_only_one_software_path(self):
        graph = executions()
        graph["live_evidence_observed_at"] = datetime.now(timezone.utc).isoformat()
        graph["execution_hash"] = content_hash(
            {k: v for k, v in graph.items() if k != "execution_hash"}
        )
        plan = runner.build_reader_path_plan(graph, service()[1])
        with patch.object(runner, "playbook") as playbook:
            with self.assertRaisesRegex(ValueError, "exactly one resolved reader path"):
                runner.qualify_wrong_route_paths(None, None, {}, {}, {}, plan)
            physical = runner.build_reader_path_plan(
                executions(shared=True), service()[1]
            )
            physical["paths"] = physical["paths"][:1]
            with self.assertRaisesRegex(ValueError, "requires one software UE path"):
                runner.qualify_wrong_route_paths(None, None, {}, {}, {}, physical)
        playbook.assert_not_called()


class TranslationContextTests(unittest.TestCase):
    def test_translation_namespace_comes_from_sealed_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            identity = root / "identity.json"
            identity.write_text(
                json.dumps(
                    {
                        "deployment": {
                            "core": "oai",
                            "topology": {"namespace": "oai"},
                        }
                    }
                )
            )
            attachment = {
                "identity_file": str(identity),
                "configuration_hash": "sha256:config",
                "deployment": {"core": "oai"},
            }
            plan = {
                "deployment_hash": "sha256:deployment",
                "path_plan_hash": "sha256:path-plan",
            }
            context = runner.translation_context(
                attachment,
                plan,
                {"synthran_operation_id": "op-1", "synthran_translation_core": "oai"},
            )
            self.assertEqual(context["namespace"], "oai")
            self.assertEqual(context["core"], "oai")

    def test_reduced_attachment_cannot_supply_or_override_namespace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            identity = root / "identity.json"
            identity.write_text(
                json.dumps(
                    {
                        "deployment": {
                            "core": "oai",
                            "topology": {"namespace": "oai"},
                        }
                    }
                )
            )
            attachment = {
                "identity_file": str(identity),
                "configuration_hash": "sha256:config",
                "deployment": {"core": "oai", "topology": {"namespace": "wrong"}},
            }
            plan = {
                "deployment_hash": "sha256:deployment",
                "path_plan_hash": "sha256:path-plan",
            }
            context = runner.translation_context(
                attachment,
                plan,
                {
                    "synthran_operation_id": "op-1",
                    "synthran_translation_core": "oai",
                    "synthran_translation_namespace": "wrong",
                },
            )
            self.assertEqual(context["namespace"], "oai")


class OperationLifecycleTests(unittest.TestCase):
    def exercise(
        self, failure=None, qualification=None, unwritable=None, retained=None
    ):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        private = root / "private"
        private.mkdir()
        (private / "inventory.yml").write_text("all: {}\n")
        (root / ".synthran").mkdir()
        run = root / "run"
        values = fixture()
        plan, events, publishers, receipts, connections, routes = values
        identity = root / "identity.json"
        identity.write_text(
            json.dumps(
                {
                    "deployment": {
                        "core": "oai",
                        "topology": {"namespace": "oai"},
                    }
                }
            )
        )
        attachment = {
            "private_execution_dir": str(private),
            "deployment_hash": plan["deployment_hash"],
            "configuration_hash": "sha256:configuration-a",
            "identity_file": str(identity),
            "deployment": {"core": "oai", "nodes": {"ran": "ran"}},
        }
        calls = []

        def playbook(name, *args, **kwargs):
            calls.append(name)
            # The real adapter persists these before starting any remote mutation.
            (run / "service-vars.yml").write_text(__import__("yaml").safe_dump(args[2]))
            if name == failure:
                raise RuntimeError("injected " + name)

        def composition(*args):
            runner.write_json(
                run / "composition.json", {"composition_hash": plan["composition_hash"]}
            )
            return run / "composition.json"

        def publish(*args):
            calls.append("publish_paths")
            if failure == "prepare":
                raise RuntimeError("injected partial preparation")
            key = hashlib.sha256(plan["paths"][0]["path_id"].encode()).hexdigest()
            for name, rows in (
                (f"publisher-{key}.jsonl", publishers),
                ("broker.jsonl", receipts),
            ):
                (run / name).write_text("".join(json.dumps(row) + "\n" for row in rows))
            (run / "mqtt-connections.log").write_text(connections)
            route = routes[plan["paths"][0]["path_id"]]
            runner.write_json(run / f"route-{key}.json", route)
            runner.write_json(run / f"route-after-{key}.json", route["post_publish"])

        def qualify(*args):
            calls.append("qualify_wrong_route_paths")
            if failure == "wrong-route":
                raise RuntimeError("injected wrong-route qualification failure")
            return {
                "schema_version": 1,
                "status": "passed",
                "operation_id": "op-test",
                "deployment_hash": plan["deployment_hash"],
                "path_plan_hash": plan["path_plan_hash"],
                "paths": [
                    {
                        "status": "rejected-as-expected",
                        "path_id": plan["paths"][0]["path_id"],
                    }
                ],
            }

        def generate(*args):
            if failure == "model":
                raise RuntimeError("injected model failure")

        write_json = runner.write_json

        def write(path, value):
            if Path(path).name == unwritable:
                raise OSError("injected evidence write failure")
            write_json(path, value)

        replacements = {
            "ROOT": root,
            "load_scenario": lambda _: {"deployment": {}, "mqtt": {}},
            "cellular_reader_intent": lambda _: {},
            "requirements_from_deployment": lambda _: {},
            "attach_active_deployment": lambda _: attachment,
            "write_credentials": lambda _: None,
            "validate_bundle": lambda _: {"duration_seconds": 1},
            "write_resolved_readers": composition,
            "refresh": lambda *a: {},
            "resolve_live_reader_executions": lambda *a: {
                "live_evidence_observed_at": datetime.now(timezone.utc).isoformat()
            },
            "build_mqtt_service_intent": lambda *a, **kw: {},
            "playbook": playbook,
            "prepare_path_plan_files": lambda **kw: plan,
            "publish_paths": publish,
            "qualify_wrong_route_paths": qualify,
            "read_events": lambda _: events,
            "write_json": write,
        }
        with ExitStack() as stack:
            for name, value in replacements.items():
                stack.enter_context(patch.object(runner, name, value))
            stack.enter_context(
                patch("synthran.workload.trace.generate", side_effect=generate)
            )
            stack.enter_context(patch.object(runner.shutil, "copyfile"))
            action = (
                runner.qualify_wrong_route
                if qualification == "wrong-route"
                else runner.execute
            )
            if retained is not None:
                runner.write_json(
                    root / ".synthran/reader-service-claim.json", retained
                )
                with self.assertRaises(ValueError) as raised:
                    action("unused.yml", run)
                self.raised = raised.exception
            elif failure:
                with self.assertRaises(RuntimeError) as raised:
                    action("unused.yml", run)
                self.raised = raised.exception
            else:
                action("unused.yml", run)
        return root, run, calls

    def test_a_retained_claim_refuses_a_new_operation_until_recovery(self):
        retained = {"operation_id": "op-retained", "output": "/retained/run"}
        root, run, calls = self.exercise(retained=retained)
        self.assertIn(
            "a prior reader service requires cleanup/recovery", str(self.raised)
        )
        self.assertEqual(calls, [])
        self.assertEqual(
            runner.read_json(root / ".synthran/reader-service-claim.json"), retained
        )
        self.assertFalse((run / "operation.json").exists())

    def test_success_releases_claim_after_reader_and_service_cleanup(self):
        root, run, calls = self.exercise()
        self.assertEqual(calls[-2:], ["recover.yml", "cleanup.yml"])
        self.assertFalse((root / ".synthran/reader-service-claim.json").exists())
        self.assertEqual(runner.read_json(run / "operation.json")["status"], "complete")
        self.assertEqual(
            runner.read_json(run / "delivery-evidence.json")["status"],
            "verified-delivery",
        )

    def test_wrong_route_qualification_is_separate_from_delivery_and_cleans_normally(
        self,
    ):
        root, run, calls = self.exercise(qualification="wrong-route")
        self.assertIn("qualify_wrong_route_paths", calls)
        self.assertNotIn("publish_paths", calls)
        self.assertFalse((run / "delivery-evidence.json").exists())
        self.assertEqual(
            runner.read_json(run / "wrong-route-qualification.json")["status"], "passed"
        )
        self.assertEqual(calls[-2:], ["recover.yml", "cleanup.yml"])
        self.assertFalse((root / ".synthran/reader-service-claim.json").exists())
        self.assertEqual(runner.read_json(run / "operation.json")["status"], "complete")

    def test_partial_preparation_attempts_both_cleanups_and_retains_claim(self):
        root, run, calls = self.exercise("prepare")
        self.assertEqual(calls[-2:], ["recover.yml", "cleanup.yml"])
        self.assertTrue((root / ".synthran/reader-service-claim.json").exists())
        self.assertFalse((run / "delivery-evidence.json").exists())
        failure = runner.read_json(run / "failure.json")
        self.assertEqual(failure["status"], "failed")
        self.assertEqual(read_failure(failure)["stage"], "publish")
        self.assertEqual(failure["detail"]["message"], failure["error"])
        operation = runner.read_json(run / "operation.json")
        self.assertEqual(
            (operation["status"], operation["failed_stage"]),
            ("recovery-required", "publish"),
        )

    def test_reader_cleanup_failure_still_cleans_service_and_fences_deployment(self):
        root, run, calls = self.exercise("recover.yml")
        self.assertEqual(calls[-1], "cleanup.yml")
        self.assertTrue((root / ".synthran/reader-service-claim.json").exists())
        record = runner.read_json(run / "reader-cleanup-failure.json")
        self.assertEqual(record["status"], "recovery-required")
        self.assertEqual(read_failure(record)["stage"], "reader-recovery")
        operation = runner.read_json(run / "operation.json")
        self.assertEqual(operation["status"], "recovery-required")
        self.assertNotIn("failed_stage", operation)

    def test_service_cleanup_failure_retains_claim(self):
        root, run, _ = self.exercise("cleanup.yml")
        self.assertTrue((root / ".synthran/reader-service-claim.json").exists())
        record = runner.read_json(run / "cleanup-failure.json")
        self.assertEqual(read_failure(record)["stage"], "service-cleanup")

    def test_failure_before_remote_acquisition_does_not_leak_claim(self):
        root, run, calls = self.exercise("model")
        self.assertEqual(calls, [])
        self.assertFalse((root / ".synthran/reader-service-claim.json").exists())
        failure = runner.read_json(run / "failure.json")
        self.assertEqual(read_failure(failure)["stage"], "model")
        self.assertEqual(failure["error"], "injected model failure")
        self.assertEqual(
            runner.read_json(run / "operation.json")["failed_stage"], "model"
        )

    def test_unwritable_failure_record_does_not_replace_the_failure(self):
        root, run, calls = self.exercise("model", unwritable="failure.json")
        self.assertEqual(str(self.raised), "injected model failure")
        self.assertIn(
            "failure evidence could not be written: injected evidence write failure",
            self.raised.__notes__,
        )
        self.assertFalse((run / "failure.json").exists())
        self.assertEqual(runner.read_json(run / "operation.json")["status"], "failed")
        self.assertFalse((root / ".synthran/reader-service-claim.json").exists())

    def test_unwritable_cleanup_record_still_cleans_the_service(self):
        root, run, calls = self.exercise(
            "recover.yml", unwritable="reader-cleanup-failure.json"
        )
        self.assertEqual(calls[-1], "cleanup.yml")
        self.assertEqual(
            str(self.raised), "reader service cleanup failed; recovery required"
        )
        self.assertTrue((root / ".synthran/reader-service-claim.json").exists())
        self.assertEqual(
            runner.read_json(run / "operation.json")["status"], "recovery-required"
        )


class RecoveryOwnershipTests(unittest.TestCase):
    """Recovery cleans only what the retained claim's own operation acquired."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.private = self.root / "private"
        for operation in ("op-owned", "op-other"):
            secrets = self.private / "reader-services" / operation
            secrets.mkdir(parents=True)
            (secrets / "mqtt-secrets.yml").write_text("password: x\n")
        (self.root / ".synthran").mkdir()
        self.run = self.root / "run"
        self.run.mkdir()
        self.plan = fixture()[0]
        self.deployment_hash = self.plan["deployment_hash"]
        runner.write_json(
            self.run / "accepted-testbed.json",
            {"deployment_hash": self.deployment_hash},
        )
        runner.write_json(self.run / "reader-path-plan.json", self.plan)
        (self.run / "service-vars.yml").write_text("synthran_operation_id: op-owned\n")
        self.claim = self.root / ".synthran/reader-service-claim.json"
        runner.write_json(
            self.claim, {"operation_id": "op-owned", "output": str(self.run)}
        )
        self.calls = []

    def recover(self):
        attachment = {
            "private_execution_dir": str(self.private),
            "deployment_hash": self.deployment_hash,
            "deployment": {},
        }

        def playbook(name, *args, **kwargs):
            self.calls.append((name, args[2]["synthran_operation_id"]))

        with ExitStack() as stack:
            for name, value in {
                "ROOT": self.root,
                "attach_active_deployment": lambda _: attachment,
                "publisher_inventory": lambda *a: "inventory.yml",
                "playbook": playbook,
            }.items():
                stack.enter_context(patch.object(runner, name, value))
            return runner.recover(self.run)

    def assert_refused(self, message):
        claim = self.claim.read_bytes()
        with self.assertRaisesRegex(ValueError, message):
            self.recover()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.claim.read_bytes(), claim)
        self.assertFalse((self.run / "recovery.json").exists())
        for operation in ("op-owned", "op-other"):
            self.assertTrue(
                (
                    self.private / "reader-services" / operation / "mqtt-secrets.yml"
                ).exists()
            )

    def test_recovery_releases_only_the_owned_operation(self):
        record = self.recover()
        self.assertEqual(
            self.calls, [("recover.yml", "op-owned"), ("cleanup.yml", "op-owned")]
        )
        self.assertFalse(self.claim.exists())
        self.assertFalse(
            (self.private / "reader-services/op-owned/mqtt-secrets.yml").exists()
        )
        self.assertTrue(
            (self.private / "reader-services/op-other/mqtt-secrets.yml").exists()
        )
        self.assertEqual(
            runner.read_json(record), {"operation_id": "op-owned", "status": "cleaned"}
        )

    def test_recovery_refuses_another_output(self):
        runner.write_json(
            self.claim,
            {"operation_id": "op-owned", "output": str(self.root / "other-run")},
        )
        self.assert_refused("does not own the retained deployment claim")

    def test_recovery_refuses_another_operation(self):
        (self.run / "service-vars.yml").write_text("synthran_operation_id: op-other\n")
        self.assert_refused("differ from the retained operation")

    def test_recovery_refuses_a_changed_path_plan(self):
        runner.write_json(
            self.run / "reader-path-plan.json", {**self.plan, "operation_id": "x"}
        )
        self.assert_refused("path_plan_hash integrity check failed")

    def test_recovery_refuses_another_deployment(self):
        self.deployment_hash = "sha256:" + "0" * 64
        self.assert_refused("belongs to another deployment")

    def test_recovery_without_a_retained_claim_changes_nothing(self):
        self.claim.unlink()
        with self.assertRaises(FileNotFoundError):
            self.recover()
        self.assertEqual(self.calls, [])
        self.assertFalse((self.run / "recovery.json").exists())


if __name__ == "__main__":
    unittest.main()
