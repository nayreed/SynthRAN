from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .core.errors import failure_stage, run_command

# Commands owned by another module's ``main(argv)``. They are imported only
# when they run, through synthran.commands, so the staged reader runtime never
# loads the deployment code.
DELEGATED = {
    "testbed": {
        "acceptance": (
            "synthran.testbed.acceptance",
            "record provisioning, acceptance or failure and validate live evidence",
        ),
        "image-digest": (
            "synthran.testbed.support.image_digest",
            "resolve a public image tag to its digest",
        ),
        "inventory": (
            "synthran.testbed.inventory",
            "render the deployment inventory of a resolved scenario",
        ),
        "provenance": (
            "synthran.testbed.support.provenance",
            "record the sanitized runtime provenance of a run",
        ),
        "reference": (
            "synthran.testbed.support.reference_checkout",
            "print the verified pinned execution reference checkout",
        ),
        "reserve": (
            "synthran.testbed.reservation.pos",
            "apply the SLICES/POS reservation and host-preparation policy",
        ),
        "result-safety": (
            "synthran.testbed.support.result_safety",
            "sanitize the shareable artifacts of a run",
        ),
        "runtime": (
            "synthran.testbed.support.runtime",
            "create the shared runtime and install optional extras",
        ),
        "stages": (
            "synthran.testbed.support.stages",
            "write the stage ledger of a deployment run",
        ),
        "state": (
            "synthran.testbed.state",
            "resolve a scenario or invalidate the active deployment",
        ),
        "teardown": (
            "synthran.testbed.teardown.controller",
            "tear down the accepted testbed",
        ),
        "timing": (
            "synthran.testbed.support.phase_timing",
            "record deployment phase timing",
        ),
    },
    "qualify": {
        "baseline": (
            "synthran.qualification.baseline",
            "prepare the protected SOP baseline or reconcile a failed run",
        ),
        "controller": (
            "synthran.qualification.controller",
            "qualify the deployment controller without remote mutation",
        ),
        "matrix": (
            "synthran.qualification.matrix",
            "print the canonical deployment matrix or one row",
        ),
        "physical": (
            "synthran.qualification.campaign.physical",
            "run the protected physical R2Lab qualification",
        ),
        "software": (
            "synthran.qualification.campaign.software",
            "run the protected software RFSIM qualification",
        ),
    },
    "reader": {
        "path": (
            "synthran.execution.path",
            "prepare a reader transport path plan",
        ),
    },
    "results": {
        "archive": (
            "synthran.results.archive_cli",
            "archive a completed result directory (opt-in)",
        ),
    },
}


def _mqtt_auth_arguments(command) -> None:
    command.add_argument("--username")
    command.add_argument("--password-file")


def parser():
    root = argparse.ArgumentParser(prog="synthran")
    commands = root.add_subparsers(dest="area", required=True)
    areas = {}
    reader = areas["reader"] = commands.add_parser("reader").add_subparsers(
        dest="command", required=True
    )
    reader_run = reader.add_parser("run")
    reader_run.add_argument("--config", required=True)
    reader_run.add_argument("--output", required=True)
    reader_wrong_route = reader.add_parser("qualify-wrong-route")
    reader_wrong_route.add_argument("--config", required=True)
    reader_wrong_route.add_argument("--output", required=True)
    reader_cleanup = reader.add_parser("cleanup")
    reader_cleanup.add_argument("--output", required=True)
    model = commands.add_parser("model").add_subparsers(dest="command", required=True)
    run = model.add_parser("run")
    run.add_argument("--config", required=True)
    run.add_argument("--output", required=True)
    workload = commands.add_parser("workload").add_subparsers(
        dest="command", required=True
    )
    replay = workload.add_parser("replay")
    replay.add_argument("--trace", required=True)
    replay.add_argument("--broker", required=True)
    replay.add_argument("--port", type=int, default=1883)
    replay.add_argument("--qos", type=int, choices=(0, 1), default=1)
    replay.add_argument("--interface")
    replay.add_argument("--bind-address")
    replay.add_argument("--start-utc")
    _mqtt_auth_arguments(replay)
    filtering = replay.add_mutually_exclusive_group()
    filtering.add_argument("--device")
    filtering.add_argument("--gateway")
    filtering.add_argument("--reader", action="append")
    replay.add_argument("--path-context")
    replay.add_argument("--max-inflight", type=int, default=20)
    replay.add_argument("--max-queued", type=int, default=10000)
    replay.add_argument("--drain-seconds", type=float, default=60)
    replay.add_argument("--horizon-seconds", type=float)
    replay.add_argument("--output", default="publisher.jsonl")
    collect = workload.add_parser("collect")
    collect.add_argument("--broker", default="127.0.0.1")
    collect.add_argument("--port", type=int, default=1883)
    collect.add_argument("--topic", default="synthran/#")
    collect.add_argument("--output", default="broker.jsonl")
    collect.add_argument("--ready-file")
    _mqtt_auth_arguments(collect)
    import_command = workload.add_parser("import")
    import_command.add_argument("--source", required=True)
    import_command.add_argument("--output", required=True)
    import_command.add_argument("--config", required=True)
    validate = workload.add_parser("validate")
    validate.add_argument("--source", required=True)
    results = areas["results"] = commands.add_parser("results").add_subparsers(
        dest="command", required=True
    )
    reconcile = results.add_parser("reconcile")
    reconcile.add_argument("--expected", required=True)
    reconcile.add_argument("--publisher", required=True)
    reconcile.add_argument("--broker", required=True)
    reconcile.add_argument("--scenario")
    reconcile.add_argument("--output", default="summary.json")
    reconcile.add_argument("--require-deployment-identity", action="store_true")
    for area in ("testbed", "qualify"):
        areas[area] = commands.add_parser(area).add_subparsers(
            dest="command", required=True
        )
    for area, owned in DELEGATED.items():
        for name, (_, summary) in sorted(owned.items()):
            # The owner parses its own arguments, including --help.
            areas[area].add_parser(name, help=summary, add_help=False)
    return root


def delegated_owner(argv):
    """The module that owns ``argv``'s command, or None for this module."""
    if len(argv) < 2:
        return None
    owner = DELEGATED.get(argv[0], {}).get(argv[1])
    return owner[0] if owner else None


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    owner = delegated_owner(argv)
    if owner is not None:
        from .commands import owner_main

        return owner_main(owner)(argv[2:])
    args = parser().parse_args(argv)
    return run_command(
        lambda: _dispatch(args), program=f"synthran {args.area} {args.command}"
    )


def _dispatch(args):
    if (args.area, args.command) == ("reader", "run"):
        from .execution.runner import execute

        print(execute(args.config, args.output))
    elif (args.area, args.command) == ("reader", "qualify-wrong-route"):
        from .execution.runner import qualify_wrong_route

        print(qualify_wrong_route(args.config, args.output))
    elif (args.area, args.command) == ("reader", "cleanup"):
        from .execution.runner import recover

        print(recover(args.output))
    elif (args.area, args.command) == ("model", "run"):
        from .workload.trace import generate

        # The frozen model runs behind this call; its exceptions keep their types.
        with failure_stage("model-run"):
            print(generate(args.config, args.output))
    elif (args.area, args.command) == ("workload", "replay"):
        from .workload.replay import replay

        replay(
            args.trace,
            args.broker,
            args.port,
            args.qos,
            args.interface,
            args.start_utc,
            args.output,
            args.device,
            args.bind_address,
            gateway=args.gateway,
            reader_ids=args.reader,
            path_context=json.loads(Path(args.path_context).read_text(encoding="utf-8"))
            if args.path_context
            else None,
            max_inflight=args.max_inflight,
            max_queued=args.max_queued,
            drain_seconds=args.drain_seconds,
            horizon_seconds=args.horizon_seconds,
            username=args.username,
            password_file=args.password_file,
        )
    elif (args.area, args.command) == ("workload", "collect"):
        from .workload.replay import collect

        collect(
            args.broker,
            args.topic,
            args.port,
            args.output,
            args.ready_file,
            username=args.username,
            password_file=args.password_file,
        )
    elif (args.area, args.command) == ("workload", "import"):
        from .workload.bundle import import_bundle

        print(import_bundle(args.source, args.output, args.config))
    elif (args.area, args.command) == ("workload", "validate"):
        from .workload.bundle import validate_bundle

        print(json.dumps(validate_bundle(args.source), indent=2))
    else:
        from .results import reconcile

        print(
            json.dumps(
                reconcile(
                    args.expected,
                    args.publisher,
                    args.broker,
                    args.output,
                    args.scenario,
                    args.require_deployment_identity,
                ),
                indent=2,
            )
        )


if __name__ == "__main__":
    raise SystemExit(main())
