"""Controlled negative qualification for the production reader route guard.

The helper never edits SynthRAN's normal route journal. It creates a separately
journaled higher-priority policy route through exactly one alternate IPv4
interface, then removes only that qualification-owned mutation.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import errno
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import subprocess


_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def write_json(path: Path, value) -> None:
    """Durably replace the journal; an interrupted write keeps the previous one."""
    temporary = path.with_name(f"{path.name}.{secrets.token_hex(8)}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(value, indent=2, sort_keys=True) + "\n")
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


def _integer(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class WrongRouteOverride:
    """Own a temporary route override without touching the production journal."""

    def __init__(self, path, journal, *, run=None, kubectl="/usr/bin/kubectl"):
        self.path = path
        self.journal = Path(journal)
        self.run = run or self._run
        self.kubectl = kubectl

        source = path.get("source", {})
        destination = path.get("destination", {})
        execution = source.get("execution", {})
        if execution.get("kind") != "software_namespace":
            raise ValueError(
                "wrong-route qualification is restricted to a software UE namespace"
            )
        for key in ("namespace", "pod", "container"):
            value = execution.get(key)
            if not isinstance(value, str) or not _SAFE_NAME.fullmatch(value):
                raise ValueError(
                    "wrong-route qualification has invalid software UE placement"
                )
        try:
            ipaddress.ip_address(source["address"])
            ipaddress.ip_address(destination["address"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                "wrong-route qualification requires concrete IP endpoints"
            ) from exc
        interface = source.get("interface")
        if (
            not isinstance(interface, str)
            or len(interface) > 15
            or not _SAFE_NAME.fullmatch(interface)
        ):
            raise ValueError("wrong-route qualification has invalid selected interface")

        self.prefix = [
            kubectl,
            "exec",
            "-n",
            execution["namespace"],
            execution["pod"],
            "-c",
            execution["container"],
            "--",
        ]
        self.source = source["address"]
        self.selected_interface = interface
        self.destination = destination["address"]

    @staticmethod
    def _run(argv):
        return subprocess.run(argv, check=True, text=True, capture_output=True).stdout

    def ip(self, *args):
        return self.run([*self.prefix, "ip", *args])

    def rows(self, *args):
        value = json.loads(self.ip("-j", "-4", *args))
        if not isinstance(value, list):
            raise ValueError("invalid ip JSON response")
        return value

    def snapshot(self):
        return {
            "addresses": self.rows("addr", "show"),
            "route": self.rows("route", "get", self.destination, "from", self.source),
            # The unbound lookup is the namespace-native path to the same
            # destination. For a software UE this is the management/CNI path,
            # not an arbitrary other IPv4 interface such as the RFSIM Multus
            # transport.
            "native_route": self.rows("route", "get", self.destination),
            "rules": self.rows("rule", "show"),
            "routes": self.rows("route", "show", "table", "all"),
        }

    def selected_route_is_correct(self, snapshot):
        rows = snapshot["route"]
        return (
            len(rows) == 1
            and rows[0].get("dev") == self.selected_interface
            and rows[0].get("type", "unicast") == "unicast"
        )

    def alternate_interface(self, snapshot):
        native = snapshot["native_route"]
        if len(native) != 1:
            raise ValueError(
                "wrong-route qualification requires exactly one namespace-native "
                "destination route"
            )
        interface = native[0].get("dev")
        if not isinstance(interface, str) or not _SAFE_NAME.fullmatch(interface):
            raise ValueError(
                "wrong-route qualification native route has no safe interface"
            )
        if interface == self.selected_interface:
            raise ValueError(
                "wrong-route qualification has no distinct namespace-native bypass path"
            )

        ipv4_interfaces = {
            row.get("ifname")
            for row in snapshot["addresses"]
            if any(
                item.get("family") == "inet" and item.get("local")
                for item in row.get("addr_info", [])
            )
        }
        if interface not in ipv4_interfaces:
            raise ValueError(
                "wrong-route qualification native route does not use an IPv4 interface"
            )
        return interface

    def apply(self):
        if self.journal.exists():
            raise ValueError("wrong-route qualification journal already exists")
        before = self.snapshot()
        if not self.selected_route_is_correct(before):
            raise ValueError(
                "selected UE route is not correct before wrong-route qualification"
            )

        wrong_interface = self.alternate_interface(before)
        used_priorities = {_integer(row.get("priority")) for row in before["rules"]}
        priority = next(
            (value for value in range(1, 100) if value not in used_priorities), None
        )
        used_tables = {
            str(row.get("table")) for row in before["rules"] + before["routes"]
        }
        table = next(
            (value for value in range(12000, 13000) if str(value) not in used_tables),
            None,
        )
        if priority is None or table is None:
            raise ValueError("no unused wrong-route qualification policy slot")

        route = [
            "route",
            "add",
            self.destination + "/32",
            "dev",
            wrong_interface,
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
            self.source + "/32",
            "to",
            self.destination + "/32",
            "table",
            str(table),
        ]
        state = {
            "schema_version": 1,
            "status": "applying",
            "path": self.path,
            "before": before,
            "selected_interface": self.selected_interface,
            "wrong_interface": wrong_interface,
            "selection_basis": "namespace_native_destination_route",
            "priority": priority,
            "table": table,
            "route_command": route,
            "rule_command": rule,
            "created": [],
            "pending": None,
        }
        write_json(self.journal, state)
        for command in (route, rule):
            state["pending"] = command
            write_json(self.journal, state)
            self.ip("-4", *command)
            state["created"].append(command)
            state["pending"] = None
            write_json(self.journal, state)

        after = self.snapshot()
        rows = after["route"]
        if len(rows) != 1 or rows[0].get("dev") != wrong_interface:
            raise ValueError(
                "qualification override did not select the alternate interface"
            )
        state.update(
            status="active",
            after=after,
            observed_at=datetime.now(timezone.utc).isoformat(),
        )
        write_json(self.journal, state)
        return state

    def _owned_rows(self, state):
        priority = state["priority"]
        table = state["table"]
        rules = [
            row
            for row in self.rows("rule", "show")
            if _integer(row.get("priority")) == priority
        ]
        routes = self.rows("route", "show", "table", str(table))
        if len(rules) > 1 or len(routes) > 1:
            raise ValueError("wrong-route qualification ownership became ambiguous")
        if rules:
            row = rules[0]
            if str(row.get("table")) != str(table):
                raise ValueError("wrong-route qualification rule slot was replaced")
            source = row.get("src")
            destination = row.get("dst")
            if source not in (None, self.source, self.source + "/32"):
                raise ValueError("wrong-route qualification rule source changed")
            if destination not in (None, self.destination, self.destination + "/32"):
                raise ValueError("wrong-route qualification rule destination changed")
        if routes:
            row = routes[0]
            if row.get("dev") != state["wrong_interface"]:
                raise ValueError("wrong-route qualification route slot was replaced")
            destination = row.get("dst")
            if destination not in (self.destination, self.destination + "/32"):
                raise ValueError("wrong-route qualification route destination changed")
        return rules, routes

    def cleanup(self):
        if not self.journal.exists():
            return {"schema_version": 1, "status": "not-created", "path": self.path}
        state = json.loads(self.journal.read_text(encoding="utf-8"))
        if state.get("path") != self.path:
            raise ValueError(
                "wrong-route qualification journal belongs to another path"
            )
        if state.get("status") == "cleaned":
            restored = self.snapshot()
            if not self.selected_route_is_correct(restored):
                raise ValueError(
                    "selected route is not restored after wrong-route qualification"
                )
            return state

        rules, routes = self._owned_rows(state)
        if rules:
            self.ip("-4", "rule", "del", *state["rule_command"][2:])
        if routes:
            self.ip("-4", "route", "del", *state["route_command"][2:])
        restored = self.snapshot()
        if not self.selected_route_is_correct(restored):
            raise ValueError(
                "selected route is not restored after wrong-route qualification"
            )
        state.update(
            status="cleaned",
            pending=None,
            restored=restored,
            cleanup_observed_at=datetime.now(timezone.utc).isoformat(),
        )
        write_json(self.journal, state)
        return state


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("apply", "cleanup"))
    parser.add_argument("--path", required=True)
    parser.add_argument("--journal", required=True)
    parser.add_argument("--kubectl", default="/usr/bin/kubectl")
    args = parser.parse_args(argv)
    path = json.loads(Path(args.path).read_text(encoding="utf-8"))
    journal = Path(args.journal)
    journal.parent.mkdir(parents=True, exist_ok=True)
    with Path("/run/lock/synthran-reader-wrong-route.lock").open(
        "a", encoding="utf-8"
    ) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        override = WrongRouteOverride(path, journal, kubectl=args.kubectl)
        result = override.apply() if args.action == "apply" else override.cleanup()
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
