"""Security and dependency controls: policy, CodeQL gate, permissions, Dependabot."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"


def _gate():
    spec = importlib.util.spec_from_file_location(
        "sarif_gate", ROOT / "tools/sarif_gate.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sarif(path: Path, severity: str, rule: str = "py/sql-injection") -> Path:
    path.write_text(
        json.dumps(
            {
                "runs": [
                    {
                        "tool": {
                            "driver": {
                                "rules": [
                                    {
                                        "id": rule,
                                        "properties": {"security-severity": severity},
                                    }
                                ]
                            }
                        },
                        "results": [
                            {
                                "ruleId": rule,
                                "locations": [
                                    {
                                        "physicalLocation": {
                                            "artifactLocation": {
                                                "uri": "synthran/cli.py"
                                            }
                                        }
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    return path


def _policy(**changes):
    policy = {
        "schema_version": 1,
        "codeql_blocking_security_severity": 7.0,
        "python_vulnerabilities": [],
        "codeql_findings": [],
    }
    policy.update(changes)
    return policy


def test_versioned_policy_is_valid():
    policy = _gate().load_policy()
    assert policy["codeql_blocking_security_severity"] == 7.0


def test_high_severity_finding_blocks(tmp_path):
    gate = _gate()
    findings = gate.blocking_findings([_sarif(tmp_path / "a.sarif", "8.8")], _policy())
    assert findings == [
        {"rule": "py/sql-injection", "severity": 8.8, "path": "synthran/cli.py"}
    ]


def test_lower_severity_finding_is_reported_but_not_blocking(tmp_path):
    gate = _gate()
    assert (
        gate.blocking_findings([_sarif(tmp_path / "a.sarif", "5.0")], _policy()) == []
    )


def test_reviewed_exception_passes_until_its_review_date(tmp_path):
    gate = _gate()
    sarif = [_sarif(tmp_path / "a.sarif", "9.1")]
    entry = {
        "id": "py/sql-injection",
        "path": "synthran/cli.py",
        "reason": "fixture",
        "review_by": "2026-12-31",
    }
    policy = _policy(codeql_findings=[entry])
    assert gate.blocking_findings(sarif, policy, dt.date(2026, 12, 31)) == []
    assert gate.blocking_findings(sarif, policy, dt.date(2027, 1, 1))


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": 2},
        {"codeql_blocking_security_severity": 0},
        {"python_vulnerabilities": [{"id": "PYSEC-1", "reason": "x"}]},
        {"codeql_findings": [{"id": "r", "reason": "x", "review_by": "2026-01-01"}]},
    ],
)
def test_malformed_policy_is_rejected(tmp_path, change):
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(_policy(**change)), encoding="utf-8")
    with pytest.raises((ValueError, KeyError)):
        _gate().load_policy(path)


def test_gate_refuses_an_empty_report(tmp_path):
    with pytest.raises(SystemExit):
        _gate().main([str(tmp_path)])


def test_workflows_request_only_read_permissions():
    # Publishing a release is the one operation that writes to the repository.
    writers = {("release.yml", "release"): {"contents"}}
    for path in sorted(WORKFLOWS.glob("*.yml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert "permissions" in workflow, path.name
        blocks = [(None, workflow["permissions"])] + [
            (name, job.get("permissions", {})) for name, job in workflow["jobs"].items()
        ]
        for job, block in blocks:
            if not isinstance(block, dict):
                assert block in ("read-all", {}), path.name
                continue
            allowed = writers.get((path.name, job), set())
            for scope, value in block.items():
                expected = {"read", "none"} | ({"write"} if scope in allowed else set())
                assert value in expected, (path.name, job, scope)


def test_dependabot_watches_python_and_action_pins():
    config = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text())
    ecosystems = {
        update["package-ecosystem"]: update["schedule"]["interval"]
        for update in config["updates"]
    }
    assert ecosystems == {"pip": "weekly", "github-actions": "weekly"}


def test_security_workflow_covers_pull_requests_main_and_a_schedule():
    workflow = yaml.safe_load((WORKFLOWS / "security.yml").read_text())
    triggers = workflow["on"]
    assert set(triggers) == {"pull_request", "push", "schedule"}
    assert triggers["push"]["branches"] == ["main"]
    assert workflow["jobs"]["audit"]["uses"] == "./.github/workflows/_security.yml"
    scorecard = workflow["jobs"]["scorecard"]
    assert scorecard["runs-on"] == "ubuntu-24.04"
    run = next(
        step for step in scorecard["steps"] if step.get("name") == "Run Scorecard"
    )
    assert run["with"]["publish_results"] is False
    codeql = yaml.safe_load((WORKFLOWS / "codeql.yml").read_text())
    gate = codeql["jobs"]["analyze"]["steps"][-1]
    assert gate["run"] == "python3 tools/sarif_gate.py artifacts/codeql"


def test_secret_baseline_lists_only_reviewed_non_secrets():
    baseline = json.loads((ROOT / ".secrets.baseline").read_text(encoding="utf-8"))
    plugins = {plugin["name"] for plugin in baseline["plugins_used"]}
    assert "HexHighEntropyString" not in plugins
    assert "KeywordDetector" in plugins
    for findings in baseline["results"].values():
        assert all(finding["is_secret"] is False for finding in findings)
