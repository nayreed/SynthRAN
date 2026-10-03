"""Exact UE/session destination routing with a durable acquisition journal.

Run on the selected physical host or the Kubernetes control host. Kubernetes
commands execute in the selected UE container, which owns the network namespace.
No route is replaced and no routing table is flushed.
"""

from __future__ import annotations

import argparse
import errno
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
from datetime import datetime, timezone


def write_json(path, value):
    """Durably replace the journal; an interrupted write keeps the previous one."""
    temporary = path.with_name(f"{path.name}.{secrets.token_hex(8)}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(value, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    except OSError as exc:
        if exc.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EBADF):
            raise
    finally:
        os.close(directory)


def validate_path(path):
    for section in ("source", "destination"):
        address = ipaddress.ip_address(path[section]["address"])
        if address.version != 4 or address.is_unspecified or address.is_multicast:
            raise ValueError("reader routing requires concrete IPv4 endpoints")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", path["source"]["interface"]):
        raise ValueError("invalid cellular interface")
    location = path["source"]["execution"]
    if location["kind"] not in {"physical_host", "software_namespace"}:
        raise ValueError("unsupported reader execution kind")
    keys = (
        ("host",)
        if location["kind"] == "physical_host"
        else ("namespace", "pod", "container")
    )
    for key in keys:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", location[key]):
            raise ValueError("invalid reader placement")


def require_fresh_binding(timestamp):
    try:
        observed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - observed).total_seconds()
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("fresh UE binding timestamp is required") from exc
    if not 0 <= age <= 120:
        raise ValueError("UE binding is stale or remote clock is inconsistent")


class RouteBinding:
    def __init__(self, path, journal, *, run=None, kubectl="/usr/bin/kubectl"):
        validate_path(path)
        self.path, self.journal = path, Path(journal)
        self.run = run or self._run
        self.prefix = []
        self.kubectl = kubectl
        location = path["source"]["execution"]
        if location["kind"] == "software_namespace":
            self.prefix = [
                kubectl,
                "exec",
                "-n",
                location["namespace"],
                location["pod"],
                "-c",
                location["container"],
                "--",
            ]
        self.address = path["source"]["address"]
        self.interface = path["source"]["interface"]
        self.destination = path["destination"]["address"]

    @staticmethod
    def _run(argv):
        return subprocess.run(argv, check=True, text=True, capture_output=True).stdout

    def ip(self, *args):
        return self.run([*self.prefix, "ip", *args])

    def rows(self, *args):
        result = json.loads(self.ip("-j", "-4", *args))
        if not isinstance(result, list):
            raise ValueError("invalid ip JSON response")
        return result

    def snapshot(self):
        location = self.path["source"]["execution"]
        if location["kind"] == "software_namespace":
            pod = json.loads(
                self.run(
                    [
                        self.kubectl,
                        "get",
                        "pod",
                        "-n",
                        location["namespace"],
                        location["pod"],
                        "-o",
                        "json",
                    ]
                )
            )
            if (
                not location.get("pod_uid")
                or pod["metadata"]["uid"] != location["pod_uid"]
            ):
                raise ValueError("selected software UE pod incarnation changed")
        addresses = self.rows("addr", "show", "dev", self.interface)
        if not any(
            item.get("local") == self.address
            for row in addresses
            for item in row.get("addr_info", [])
        ):
            raise ValueError("selected PDU address is absent from its interface")
        return {
            "addresses": addresses,
            "route": self.rows("route", "get", self.destination, "from", self.address),
            "rules": self.rows("rule", "show"),
            "routes": self.rows("route", "show", "table", "all"),
            "links": json.loads(
                self.ip("-j", "-s", "link", "show", "dev", self.interface)
            ),
        }

    def correct_route(self, snapshot):
        rows = snapshot["route"]
        return (
            len(rows) == 1
            and rows[0].get("dev") == self.interface
            and rows[0].get("type", "unicast") == "unicast"
            and rows[0].get("prefsrc", rows[0].get("src", self.address)) == self.address
        )

    def activate(self):
        if self.journal.exists():
            raise ValueError(
                "path journal already exists; clean up or recover it first"
            )
        before = self.snapshot()
        state = {
            "schema_version": 1,
            "path": self.path,
            "before": before,
            "created": [],
            "pending": None,
            "status": "activating",
        }
        write_json(self.journal, state)
        if not self.correct_route(before):
            used_tables = {
                str(row.get("table")) for row in before["rules"] + before["routes"]
            }
            used_priorities = {row.get("priority") for row in before["rules"]}
            # Prefer a rule ahead of backend defaults. Occupied slots are never reused.
            priority = next(
                (p for p in range(100, 1000) if p not in used_priorities), None
            )
            table = next(
                (t for t in range(10000, 11000) if str(t) not in used_tables), None
            )
            if priority is None or table is None:
                raise ValueError("no unused reader routing slot")
            route = [
                "route",
                "add",
                self.destination + "/32",
                "dev",
                self.interface,
                "src",
                self.address,
                "table",
                str(table),
                "proto",
                "static",
            ]
            rule = [
                "rule",
                "add",
                "priority",
                str(priority),
                "from",
                self.address + "/32",
                "to",
                self.destination + "/32",
                "table",
                str(table),
            ]
            for command in (route, rule):
                state["pending"] = command
                write_json(self.journal, state)
                self.ip("-4", *command)
                state["created"].append(command)
                state["pending"] = None
                write_json(self.journal, state)
        after = self.snapshot()
        state.update(
            status="active" if self.correct_route(after) else "failed",
            after=after,
            observed_at=datetime.now(timezone.utc).isoformat(),
        )
        write_json(self.journal, state)
        if not self.correct_route(after):
            raise ValueError("route lookup does not select the intended UE interface")
        return state

    def cleanup(self):
        state = json.loads(self.journal.read_text(encoding="utf-8"))
        if state.get("path") != self.path:
            raise ValueError("routing journal belongs to another path")
        if state.get("pending"):
            raise ValueError("interrupted route command requires ownership recovery")
        if state.get("status") == "cleaned":
            return state
        self.snapshot()  # Recheck the same UE/pod before any compensating mutation.
        # Check exact current records against the acquisition snapshot before deletion.
        if state.get("created") and "after" not in state:
            raise ValueError("incomplete route activation requires ownership recovery")
        for command in reversed(state["created"]):
            kind = command[0]
            table = command[command.index("table") + 1]
            if kind == "rule":
                priority = int(command[command.index("priority") + 1])
                current = [
                    r
                    for r in self.rows("rule", "show")
                    if r.get("priority") == priority
                ]
                expected = [
                    r for r in state["after"]["rules"] if r.get("priority") == priority
                ]
            else:
                current = [
                    r
                    for r in self.rows("route", "show", "table", "all")
                    if str(r.get("table")) == table
                ]
                expected = [
                    r for r in state["after"]["routes"] if str(r.get("table")) == table
                ]
            if not expected or current != expected:
                raise ValueError("owned route/rule changed; refusing ambiguous cleanup")
            state["pending"] = [kind, "del", *command[2:]]
            write_json(self.journal, state)
            self.ip("-4", *state["pending"])
            state["created"].remove(command)
            state["pending"] = None
            write_json(self.journal, state)
        state.update(
            status="cleaned", cleanup_observed_at=datetime.now(timezone.utc).isoformat()
        )
        write_json(self.journal, state)
        return state


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("activate", "inspect", "cleanup"))
    parser.add_argument("--path", required=True)
    parser.add_argument("--journal", required=True)
    parser.add_argument("--kubectl", default="/usr/bin/kubectl")
    parser.add_argument("--binding-observed-at")
    args = parser.parse_args()
    path = json.loads(Path(args.path).read_text(encoding="utf-8"))
    journal = Path(args.journal)
    journal.parent.mkdir(parents=True, exist_ok=True)
    # Serialize all SynthRAN routing changes on this host, including pod namespaces.
    with Path("/run/lock/synthran-reader-routing.lock").open(
        "a", encoding="utf-8"
    ) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        identity = {"source": path["source"], "destination": path["destination"]}
        digest = hashlib.sha256(
            json.dumps(identity, sort_keys=True).encode()
        ).hexdigest()
        claim = Path("/run/lock") / ("synthran-reader-" + digest + ".json")
        owner = {"journal": str(journal.resolve()), "path_id": path["path_id"]}
        binding = RouteBinding(path, journal, kubectl=args.kubectl)
        if args.action == "activate":
            require_fresh_binding(args.binding_observed_at)
            with claim.open("x", encoding="utf-8") as stream:
                json.dump(owner, stream)
            try:
                result = binding.activate()
            except BaseException:
                # No journal means acquisition never reached a network mutation.
                if not journal.exists():
                    claim.unlink()
                raise
        else:
            if claim.exists():
                if json.loads(claim.read_text(encoding="utf-8")) != owner:
                    raise ValueError("selected path is claimed by another operation")
            elif (
                args.action != "cleanup"
                or json.loads(journal.read_text(encoding="utf-8")).get("status")
                != "cleaned"
            ):
                raise ValueError("selected path has no retained ownership claim")
            if args.action == "inspect":
                snapshot = binding.snapshot()
                if not binding.correct_route(snapshot):
                    raise ValueError("reader route changed during service execution")
                result = snapshot
            else:
                result = binding.cleanup()
                claim.unlink(missing_ok=True)
        print(json.dumps(result))


if __name__ == "__main__":
    main()
