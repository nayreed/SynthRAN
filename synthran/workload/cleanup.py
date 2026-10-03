"""Stop only SynthRAN publisher processes owned by one reader service operation."""

from __future__ import annotations

import argparse
import os
import signal
import select
from pathlib import Path


def stop_publishers(marker: str) -> int:
    if not marker.startswith("/") or not marker.endswith("/publisher.jsonl"):
        raise ValueError("publisher cleanup requires an exact absolute output path")
    token = marker.encode()
    stopped = 0
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmdline = (entry / "cmdline").read_bytes()
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
        arguments = cmdline.rstrip(b"\0").split(b"\0")
        if (
            b"synthran.cli" not in arguments
            or b"workload" not in arguments
            or b"replay" not in arguments
            or b"--output" not in arguments
        ):
            continue
        position = arguments.index(b"--output") + 1
        if position >= len(arguments) or arguments[position] != token:
            continue
        if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
            raise RuntimeError("safe publisher cleanup requires Linux pidfd support")
        try:
            descriptor = os.pidfd_open(int(entry.name))
        except ProcessLookupError:
            continue
        try:
            # Recheck command identity after pinning the process to defeat PID reuse.
            if (entry / "cmdline").read_bytes() != cmdline:
                raise RuntimeError("publisher identity changed during cleanup")
            signal.pidfd_send_signal(descriptor, signal.SIGTERM)
            if not select.select([descriptor], [], [], 5)[0]:
                raise RuntimeError("publisher did not stop; retaining route ownership")
        except (FileNotFoundError, ProcessLookupError):
            pass
        finally:
            os.close(descriptor)
        stopped += 1
    return stopped


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--marker", required=True)
    args = parser.parse_args(argv)
    print(stop_publishers(args.marker))


if __name__ == "__main__":
    main()
