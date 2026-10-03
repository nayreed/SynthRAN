"""Manual, non-mutating controller qualification for the canonical deployment matrix."""

from __future__ import annotations

import argparse
from contextlib import chdir
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import tempfile
from typing import Any

import yaml

from synthran.testbed import scenario
from synthran.testbed.state import resolve_scenario
from synthran.testbed.inventory import main as render_production_inventory
from synthran.testbed.candidates import load_matrix
from synthran.core.jsonio import write_json_atomic
from synthran.core.paths import PACKAGE_ROOT, SOURCE_ROOT
from synthran.core.process import environment_values, redact, run_text
from synthran.core.redaction import redacted
from synthran.core.errors import run_command

ROOT = SOURCE_ROOT
POLICY_PATH = PACKAGE_ROOT / "configs" / "controller-qualification.yml"
SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
UNSUPPORTED_PHYSICAL_REASON = "UERANSIM cannot drive an R2Lab physical radio"

# Controller qualification may execute local/read-only inspection commands only.  Testbed/resource
# mutation is deliberately absent from this allowlist.
READ_ONLY_COMMANDS: dict[str, set[tuple[str, ...]]] = {
    "python3.11": {("--version",)},
    "git": {("--version",), ("rev-parse", "HEAD")},
    "ssh": {("-V",)},
    "ansible": {("--version",)},
    "ansible-playbook": {("--version",)},
    "helm": {("version", "--short")},
    "kubectl": {("version", "--client=true", "--output=json")},
}

PUBLIC_INVENTORY_ARTIFACTS = (
    "inventory.yml",
    "network-profile.yml",
    "deployment-fingerprint.json",
    "execution-manifest.json",
    "deployment-vars.yml",
)


def _write_json(path: Path, value: Any) -> None:
    write_json_atomic(path, value)


def _write_yaml(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(value, sort_keys=False), encoding="utf-8")


def _redact_controller_text(value: str) -> str:
    """Remove controller-local credential values from shareable text artifacts."""
    return redact(
        value,
        environment_values(
            (
                "R2LAB_IDENTITY_FILE",
                "R2LAB_USERNAME",
                "POS_PASSWORD",
                "POS_TOKEN",
                "GITHUB_TOKEN",
            )
        ),
    )


def _safe_message(error: BaseException | str) -> str:
    return redact(
        str(error),
        environment_values(
            (
                "GITHUB_TOKEN",
                "R2LAB_IDENTITY_FILE",
                "R2LAB_USERNAME",
                "POS_PASSWORD",
                "POS_TOKEN",
            )
        ),
    )


def validate_target_sha(value: str, label: str = "target SHA") -> str:
    candidate = str(value).strip()
    if SHA_RE.fullmatch(candidate) is None:
        raise ValueError(f"{label} must be an exact lowercase 40-character Git SHA")
    return candidate


def load_policy(path: str | Path = POLICY_PATH) -> dict[str, Any]:
    policy = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(policy, dict) or policy.get("schema_version") != 1:
        raise ValueError("controller qualification policy schema_version must be 1")

    forbidden_matrix_keys = {"rows", "cores", "rans", "radios", "radio_units"}
    duplicated = sorted(forbidden_matrix_keys & set(policy))
    if duplicated:
        raise ValueError(
            "controller qualification policy must not duplicate matrix dimensions: "
            + ", ".join(duplicated)
        )

    placement = policy.get("placement")
    if not isinstance(placement, dict):
        raise ValueError("controller qualification policy requires placement")
    for role in ("core", "ran", "broker"):
        if not isinstance(placement.get(role), str) or not placement[role]:
            raise ValueError(f"controller qualification placement.{role} is required")
    if placement["core"] == placement["ran"]:
        raise ValueError(
            "controller qualification must exercise split core/RAN placement"
        )

    selection = policy.get("ue_selection")
    if not isinstance(selection, dict):
        raise ValueError("controller qualification policy requires ue_selection")
    for platform_name in ("rfsim", "r2lab"):
        values = selection.get(platform_name)
        if (
            not isinstance(values, list)
            or not values
            or not all(isinstance(value, str) and value for value in values)
            or len(values) != len(set(values))
        ):
            raise ValueError(
                f"controller qualification ue_selection.{platform_name} "
                "must be a unique non-empty name list"
            )
    slice_cycle = selection.get("slice_cycle")
    if (
        not isinstance(slice_cycle, list)
        or not slice_cycle
        or not all(isinstance(value, str) and value for value in slice_cycle)
    ):
        raise ValueError("controller qualification slice_cycle must be non-empty")

    catalog_path = ROOT / "deployment/group_vars/all/ue_catalog.yaml"
    profile_path = (
        ROOT
        / "deployment/group_vars/all"
        / f"network_profile_{policy.get('network_profile', '')}.yaml"
    )
    catalog = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    profile = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
    catalog_ues = catalog["ues"]
    slice_names = {entry["name"] for entry in profile["slices"]}

    for platform_name in ("rfsim", "r2lab"):
        for name in selection[platform_name]:
            try:
                selected = catalog_ues[name]
            except KeyError as error:
                raise ValueError(
                    f"controller UE {name!r} is absent from the canonical UE catalog"
                ) from error
            if selected.get("platform") != platform_name:
                raise ValueError(
                    f"controller UE {name!r} belongs to {selected.get('platform')!r}, "
                    f"not {platform_name!r}"
                )
    unknown_slices = sorted(set(slice_cycle) - slice_names)
    if unknown_slices:
        raise ValueError(
            "controller qualification references unknown slices: "
            + ", ".join(unknown_slices)
        )

    matrix = load_matrix()
    contracts = matrix["ue_contracts"]
    for row in matrix["rows"]:
        eligible = set(contracts[row["ue_contract"]]["catalog_profiles"])
        selected = set(selection[row["platform"]])
        if not selected <= eligible:
            raise ValueError(
                f"controller UE policy is outside row contract {row['id']}: "
                + ", ".join(sorted(selected - eligible))
            )

    reservation = policy.get("reservation_intent", {})
    if reservation.get("sop", {}).get("mode") != "require-existing":
        raise ValueError(
            "Controller qualification SOP reservation intent must be require-existing"
        )
    if reservation.get("sop", {}).get("host_preparation") != "preserve":
        raise ValueError(
            "Controller qualification host preparation intent must be preserve"
        )
    if reservation.get("r2lab", {}).get("mode") != "require-existing":
        raise ValueError(
            "Controller qualification R2Lab intent must be require-existing"
        )
    if reservation.get("provider", {}).get("mode") != "disabled":
        raise ValueError(
            "Controller qualification external provider creation must be disabled"
        )

    preflight = policy.get("preflight")
    if not isinstance(preflight, dict):
        raise ValueError("controller qualification policy requires preflight")
    required_tools = preflight.get("required_tools")
    if not isinstance(required_tools, dict) or not required_tools:
        raise ValueError("controller qualification requires a native tool policy")
    for name, settings in required_tools.items():
        if not isinstance(settings, dict):
            raise ValueError(f"preflight tool {name!r} must be a mapping")
        probe = settings.get("probe", [])
        if not isinstance(probe, list) or not all(
            isinstance(item, str) for item in probe
        ):
            raise ValueError(f"preflight tool {name!r} probe must be a string list")
        if probe:
            assert_read_only_command([name, *probe])
    return policy


def _slice_assignments(ues: list[str], cycle: list[str]) -> dict[str, str]:
    return {name: cycle[index % len(cycle)] for index, name in enumerate(ues)}


def fixture_for_row(
    row: dict[str, Any], policy: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Materialize deterministic non-matrix inputs for one canonical row."""
    policy = policy or load_policy()
    placement = policy["placement"]
    selection = policy["ue_selection"]
    ues = list(selection[row["platform"]])
    deployment: dict[str, Any] = {
        "core": row["core"],
        "ran": row["ran"],
        "platform": row["platform"],
        "network_profile": policy["network_profile"],
        "ues": ues,
        "ue_slices": _slice_assignments(ues, selection["slice_cycle"]),
        "nodes": {
            "core": placement["core"],
            "ran": placement["ran"],
            "broker": placement["broker"],
        },
        "reservation": dict(policy["reservation_intent"]["sop"]),
        "provider": dict(policy["reservation_intent"]["provider"]),
        "r2lab_reservation": {"mode": "disabled"},
    }
    if row["platform"] == "r2lab":
        deployment["ru"] = row["radio_unit"]
        deployment["r2lab_reservation"] = dict(policy["reservation_intent"]["r2lab"])
        deployment["r2lab_ssh"] = {"host": policy["r2lab"]["gateway"]}
    return {"deployment": deployment}


def assert_read_only_command(argv: list[str] | tuple[str, ...]) -> None:
    if not argv:
        raise ValueError("empty controller probe command")
    executable = Path(str(argv[0])).name
    arguments = tuple(str(value) for value in argv[1:])
    allowed = READ_ONLY_COMMANDS.get(executable, set())
    if arguments not in allowed:
        rendered = " ".join([executable, *arguments])
        raise ValueError(
            f"controller probe command is not read-only allowlisted: {rendered}"
        )


def _run_read_only_command(argv: list[str], *, timeout: int = 15) -> dict[str, Any]:
    assert_read_only_command(argv)
    completed = run_text(argv, cwd=ROOT, timeout=timeout)
    output = _redact_controller_text((completed.stdout + completed.stderr).strip())
    return {
        "returncode": completed.returncode,
        "output": output[:4000],
    }


def current_source_sha() -> str:
    result = _run_read_only_command(["git", "rev-parse", "HEAD"])
    if result["returncode"] != 0:
        raise RuntimeError("cannot resolve current Git source revision")
    return validate_target_sha(result["output"].splitlines()[0], "current source SHA")


def _os_release() -> dict[str, str]:
    path = Path("/etc/os-release")
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key in {"ID", "VERSION_ID", "PRETTY_NAME"}:
            values[key.lower()] = value.strip().strip('"')
    return values


def run_preflight(
    *,
    output: str | Path,
    target_sha: str,
    workflow_control_sha: str,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect Duckburg's native controller capability without remote mutation."""
    target_sha = validate_target_sha(target_sha)
    workflow_control_sha = validate_target_sha(
        workflow_control_sha, "workflow control SHA"
    )
    if current_source_sha() != target_sha:
        raise ValueError("checked-out source does not match target_source_sha")

    policy = policy or load_policy()
    failures: list[str] = []
    tools: dict[str, Any] = {}
    for name, settings in policy["preflight"]["required_tools"].items():
        executable = shutil.which(name)
        record: dict[str, Any] = {
            "available": executable is not None,
            "path": executable,
        }
        if executable is None:
            failures.append(f"required tool is unavailable: {name}")
        else:
            probe = list(settings.get("probe", []))
            if probe:
                try:
                    result = _run_read_only_command([executable, *probe])
                except (OSError, subprocess.SubprocessError, ValueError) as error:
                    result = {"returncode": 1, "output": _safe_message(error)}
                record["probe"] = result
                if result["returncode"] != 0:
                    failures.append(f"native tool probe failed: {name}")
        tools[name] = record

    local_paths: list[dict[str, Any]] = []
    for value in policy["preflight"].get("required_local_paths", []):
        candidate = ROOT / value
        present = candidate.exists()
        local_paths.append({"path": value, "present": present})
        if not present:
            failures.append(f"required local controller path is missing: {value}")

    dns_results: list[dict[str, Any]] = []
    for probe in policy["preflight"].get("dns_probes", []):
        host = probe["host"]
        record = {"host": host, "required": bool(probe.get("required", False))}
        try:
            addresses = sorted(
                {
                    item[4][0]
                    for item in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
                }
            )
            record.update({"ok": True, "addresses": addresses})
        except OSError as error:
            record.update({"ok": False, "error": _safe_message(error)})
            if record["required"]:
                failures.append(f"required DNS probe failed: {host}")
        dns_results.append(record)

    tcp_results: list[dict[str, Any]] = []
    for probe in policy["preflight"].get("tcp_probes", []):
        host = probe["host"]
        port = int(probe["port"])
        timeout = int(probe.get("timeout_seconds", 5))
        record = {
            "host": host,
            "port": port,
            "required": bool(probe.get("required", False)),
        }
        try:
            with socket.create_connection((host, port), timeout=timeout):
                pass
            record["ok"] = True
        except OSError as error:
            record.update({"ok": False, "error": _safe_message(error)})
            if record["required"]:
                failures.append(f"required TCP probe failed: {host}:{port}")
        tcp_results.append(record)

    identity_file = os.environ.get("R2LAB_IDENTITY_FILE", "")
    r2lab_access = {
        "username_configured": bool(os.environ.get("R2LAB_USERNAME")),
        "identity_file_configured": bool(identity_file),
        "identity_file_name": Path(identity_file).name if identity_file else None,
        "identity_file_readable": (
            bool(identity_file)
            and Path(identity_file).expanduser().is_file()
            and os.access(Path(identity_file).expanduser(), os.R_OK)
        ),
    }
    credential_policy = policy["preflight"].get("r2lab_credentials", {})
    if (
        credential_policy.get("require_username", False)
        and not r2lab_access["username_configured"]
    ):
        failures.append("R2Lab username is not configured")
    if (
        credential_policy.get("require_identity_file", False)
        and not r2lab_access["identity_file_configured"]
    ):
        failures.append("R2Lab identity file is not configured")
    elif identity_file and not r2lab_access["identity_file_readable"]:
        failures.append("configured R2Lab identity file is not readable")

    uname = platform.uname()
    result: dict[str, Any] = {
        "schema": "synthran/controller-preflight/v1",
        "status": "passed" if not failures else "failed",
        "workflow_control_sha": workflow_control_sha,
        "target_source_sha": target_sha,
        "remote_mutation_performed": False,
        "host": {
            "hostname": socket.gethostname(),
            "system": uname.system,
            "release": uname.release,
            "machine": uname.machine,
            "os_release": _os_release(),
        },
        "tools": tools,
        "local_paths": local_paths,
        "dns_probes": dns_results,
        "tcp_probes": tcp_results,
        "r2lab_access": r2lab_access,
        "failures": failures,
    }
    _write_json(Path(output), redacted(result))
    if failures:
        raise RuntimeError("controller preflight failed: " + "; ".join(failures))
    return result


def _execution_plan(deployment: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    physical = row["platform"] == "r2lab"
    return {
        "schema": "synthran/controller-execution-plan/v1",
        "matrix_id": row["id"],
        "remote_mutation_performed": False,
        "placement": deployment["nodes"],
        "reservation_intent": {
            "sop": deployment["reservation"],
            "provider": deployment["provider"],
            "r2lab": deployment["r2lab_reservation"],
        },
        "stages": [
            {
                "name": "scenario-resolution",
                "owner": "synthran.testbed.state.resolve_scenario",
                "executed": True,
                "mutation": "local-only",
            },
            {
                "name": "inventory-and-vars",
                "owner": "synthran.testbed.inventory",
                "executed": True,
                "mutation": "local-only",
            },
            {
                "name": "sop-reservation",
                "owner": "deployment/scripts/reserve_sop.py",
                "executed": False,
                "mutation": "forbidden-in-controller-qualification",
            },
            {
                "name": "r2lab-reservation",
                "owner": "deployment/scripts/reserve_r2lab.py",
                "applicable": physical,
                "executed": False,
                "mutation": "forbidden-in-controller-qualification",
            },
            {
                "name": "provisioning",
                "owner": "deployment/playbooks/site.yml",
                "executed": False,
                "mutation": "forbidden-in-controller-qualification",
            },
            {
                "name": "accepted-testbed-verification",
                "owner": "synthran.testbed.acceptance",
                "executed": False,
                "mutation": "forbidden-in-controller-qualification",
            },
        ],
        "cleanup": {
            "owner": "synthran.testbed.teardown.controller",
            "entrypoint": "teardown.sh",
            "executed": False,
        },
    }


def _render_supported_row(
    row: dict[str, Any],
    *,
    row_dir: Path,
    target_sha: str,
    workflow_control_sha: str,
    policy: dict[str, Any],
) -> dict[str, Any]:
    row_dir.mkdir(parents=True, exist_ok=True)
    fixture = fixture_for_row(row, policy)

    with tempfile.TemporaryDirectory(
        prefix="synthran-controller-qualification-row-"
    ) as temporary:
        temporary_root = Path(temporary)
        raw_scenario = temporary_root / "input-scenario.yml"
        resolved_private = temporary_root / "resolved-scenario.yml"
        staging = temporary_root / f"controller-qualification-{row['id']}"
        _write_yaml(raw_scenario, fixture)

        with chdir(ROOT):
            resolved = resolve_scenario(raw_scenario, resolved_private)
        _write_yaml(row_dir / "resolved-scenario.yml", redacted(resolved))

        private_execution = ROOT / ".synthran/execution" / staging.name
        faraday_known_hosts = temporary_root / "faraday-known-hosts"
        previous_known_hosts = os.environ.get("R2LAB_FARADAY_KNOWN_HOSTS")
        os.environ["R2LAB_FARADAY_KNOWN_HOSTS"] = str(faraday_known_hosts)
        try:
            with chdir(ROOT):
                render_production_inventory([str(resolved_private), str(staging)])
        finally:
            if previous_known_hosts is None:
                os.environ.pop("R2LAB_FARADAY_KNOWN_HOSTS", None)
            else:
                os.environ["R2LAB_FARADAY_KNOWN_HOSTS"] = previous_known_hosts
            shutil.rmtree(private_execution, ignore_errors=True)

        for name in PUBLIC_INVENTORY_ARTIFACTS:
            source = staging / name
            if not source.is_file():
                raise RuntimeError(f"production inventory did not emit {name}")
            target = row_dir / name
            target.write_text(
                _redact_controller_text(source.read_text(encoding="utf-8")),
                encoding="utf-8",
            )

    fingerprint = json.loads(
        (row_dir / "deployment-fingerprint.json").read_text(encoding="utf-8")
    )
    _write_json(row_dir / "resolved-deployment.json", fingerprint)
    _write_json(
        row_dir / "execution-plan.json",
        _execution_plan(resolved["deployment"], row),
    )

    result = {
        "schema": "synthran/controller-row-result/v1",
        "matrix_id": row["id"],
        "status": "controller-qualified",
        "workflow_control_sha": workflow_control_sha,
        "target_source_sha": target_sha,
        "remote_mutation_performed": False,
        "deployment_hash": fingerprint["deployment_hash"],
        "scenario_hash": fingerprint["scenario_hash"],
        "platform": row["platform"],
        "radio_unit": row["radio_unit"],
        "ue_contract": row["ue_contract"],
    }
    _write_json(row_dir / "result.json", result)
    return result


def _reject_unsupported_row(
    row: dict[str, Any],
    *,
    row_dir: Path,
    target_sha: str,
    workflow_control_sha: str,
    policy: dict[str, Any],
) -> dict[str, Any]:
    row_dir.mkdir(parents=True, exist_ok=True)
    fixture = fixture_for_row(row, policy)
    with tempfile.TemporaryDirectory(
        prefix="synthran-controller-qualification-reject-"
    ) as temporary:
        source = Path(temporary) / "input-scenario.yml"
        _write_yaml(source, fixture)
        try:
            with chdir(ROOT):
                scenario.load_scenario(source, deployment_only=True)
        except ValueError as error:
            reason = str(error)
        else:
            raise RuntimeError(f"unsupported row was accepted: {row['id']}")
    if reason != UNSUPPORTED_PHYSICAL_REASON:
        raise RuntimeError(
            f"unsupported row {row['id']} rejected for unexpected reason: {reason}"
        )

    result = {
        "schema": "synthran/controller-row-rejection/v1",
        "matrix_id": row["id"],
        "status": "expected-reject",
        "reason": reason,
        "workflow_control_sha": workflow_control_sha,
        "target_source_sha": target_sha,
        "remote_mutation_performed": False,
    }
    _write_json(row_dir / "rejection.json", result)
    return result


def qualify_matrix(
    *,
    output_root: str | Path,
    target_sha: str,
    workflow_control_sha: str,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Controller-qualify every canonical row without acquiring or mutating resources."""
    target_sha = validate_target_sha(target_sha)
    workflow_control_sha = validate_target_sha(
        workflow_control_sha, "workflow control SHA"
    )
    if current_source_sha() != target_sha:
        raise ValueError("checked-out source does not match target_source_sha")

    policy = policy or load_policy()
    matrix = load_matrix()
    output_root = Path(output_root)
    rows_root = output_root / "rows"
    rows_root.mkdir(parents=True, exist_ok=True)

    results: list[dict[str, Any]] = []
    for row in matrix["rows"]:
        row_dir = rows_root / row["id"]
        try:
            if row["state"] == "unsupported":
                result = _reject_unsupported_row(
                    row,
                    row_dir=row_dir,
                    target_sha=target_sha,
                    workflow_control_sha=workflow_control_sha,
                    policy=policy,
                )
            else:
                result = _render_supported_row(
                    row,
                    row_dir=row_dir,
                    target_sha=target_sha,
                    workflow_control_sha=workflow_control_sha,
                    policy=policy,
                )
        except Exception as error:  # retain per-row diagnostics, then fail aggregate
            result = {
                "schema": "synthran/controller-row-result/v1",
                "matrix_id": row["id"],
                "status": "failed",
                "workflow_control_sha": workflow_control_sha,
                "target_source_sha": target_sha,
                "remote_mutation_performed": False,
                "error": _safe_message(error),
            }
            _write_json(row_dir / "result.json", result)
        results.append(result)

    qualified = sum(item["status"] == "controller-qualified" for item in results)
    rejected = sum(item["status"] == "expected-reject" for item in results)
    failed = sum(item["status"] == "failed" for item in results)
    aggregate = {
        "schema": "synthran/controller-matrix-results/v1",
        "workflow_control_sha": workflow_control_sha,
        "target_source_sha": target_sha,
        "remote_mutation_performed": False,
        "summary": {
            "total": len(results),
            "controller_qualified": qualified,
            "expected_rejects": rejected,
            "failed": failed,
        },
        "rows": results,
    }
    _write_json(output_root / "matrix-results.json", aggregate)

    if len(results) != 27 or qualified != 21 or rejected != 6 or failed != 0:
        raise RuntimeError(
            "controller matrix did not reach 21 qualified + 6 expected rejects"
        )
    return aggregate


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    preflight = subparsers.add_parser("preflight")
    preflight.add_argument("--output", required=True, type=Path)
    preflight.add_argument("--target-sha", required=True)
    preflight.add_argument("--workflow-control-sha", required=True)

    qualify = subparsers.add_parser("qualify")
    qualify.add_argument("--output-root", required=True, type=Path)
    qualify.add_argument("--target-sha", required=True)
    qualify.add_argument("--workflow-control-sha", required=True)
    return parser


def _main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    if args.command == "preflight":
        run_preflight(
            output=args.output,
            target_sha=args.target_sha,
            workflow_control_sha=args.workflow_control_sha,
        )
        return
    qualify_matrix(
        output_root=args.output_root,
        target_sha=args.target_sha,
        workflow_control_sha=args.workflow_control_sha,
    )


def main(argv: list[str] | None = None) -> None:
    """Run the command; an expected failure is reported in one line."""
    return run_command(lambda: _main(argv), program="synthran qualify controller")


if __name__ == "__main__":
    main()
