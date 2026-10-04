#!/usr/bin/env python3
"""Fail on CodeQL findings at or above the policy's blocking security severity.

A finding passes only when docs/ci/security-policy.json lists its rule and path
as reviewed with a reason and a review-by date that has not passed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "docs/ci/security-policy.json"


def load_policy(path: Path = POLICY) -> dict[str, Any]:
    policy = json.loads(path.read_text(encoding="utf-8"))
    if policy.get("schema_version") != 1:
        raise ValueError("unsupported security policy schema")
    threshold = policy.get("codeql_blocking_security_severity")
    if not isinstance(threshold, (int, float)) or not 0 < threshold <= 10:
        raise ValueError("codeql_blocking_security_severity must be in (0, 10]")
    for section in ("python_vulnerabilities", "codeql_findings"):
        entries = policy.get(section)
        if not isinstance(entries, list):
            raise ValueError(f"{section} must be a list")
        for entry in entries:
            for field in ("id", "reason", "review_by"):
                if not isinstance(entry.get(field), str) or not entry[field].strip():
                    raise ValueError(f"{section} entry needs a non-empty {field}")
            dt.date.fromisoformat(entry["review_by"])
            if section == "codeql_findings" and not entry.get("path"):
                raise ValueError("codeql_findings entry needs a path")
    return policy


def active_exceptions(
    entries: list[dict[str, Any]], today: dt.date | None = None
) -> list[dict[str, Any]]:
    """Return the reviewed exceptions whose review-by date has not passed."""
    today = today or dt.date.today()
    return [e for e in entries if dt.date.fromisoformat(e["review_by"]) >= today]


def _severity(rule: dict[str, Any]) -> float:
    value = rule.get("properties", {}).get("security-severity")
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _location(result: dict[str, Any]) -> str:
    for location in result.get("locations", []):
        uri = (
            location.get("physicalLocation", {}).get("artifactLocation", {}).get("uri")
        )
        if uri:
            return str(uri)
    return ""


def blocking_findings(
    sarif_files: list[Path], policy: dict[str, Any], today: dt.date | None = None
) -> list[dict[str, Any]]:
    threshold = float(policy["codeql_blocking_security_severity"])
    reviewed = {
        (entry["id"], entry["path"])
        for entry in active_exceptions(policy["codeql_findings"], today)
    }
    findings = []
    for path in sarif_files:
        document = json.loads(path.read_text(encoding="utf-8"))
        for run in document.get("runs", []):
            driver = run.get("tool", {}).get("driver", {})
            rules = {rule.get("id"): rule for rule in driver.get("rules", [])}
            for result in run.get("results", []):
                rule_id = result.get("ruleId", "")
                severity = _severity(rules.get(rule_id, {}))
                where = _location(result)
                if severity >= threshold and (rule_id, where) not in reviewed:
                    findings.append(
                        {"rule": rule_id, "severity": severity, "path": where}
                    )
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sarif_dir", type=Path)
    parser.add_argument("--policy", type=Path, default=POLICY)
    args = parser.parse_args(argv)
    policy = load_policy(args.policy)
    sarif_files = sorted(args.sarif_dir.glob("*.sarif"))
    if not sarif_files:
        raise SystemExit(f"no SARIF files found in {args.sarif_dir}")
    findings = blocking_findings(sarif_files, policy)
    for finding in findings:
        print(
            f"{finding['rule']} (security-severity {finding['severity']}) "
            f"in {finding['path']}"
        )
    print(
        f"{len(findings)} CodeQL finding(s) at or above security-severity "
        f"{policy['codeql_blocking_security_severity']} without a current review"
    )
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
