#!/usr/bin/env python3
"""Repair the pinned OAI chart's malformed conditional radio env entries."""

from __future__ import annotations

from pathlib import Path
import re
import sys

RADIO_ENV_NAMES = ("USE_B2XX", "USE_X3XX", "USE_N3XX")


def adapt(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    changed = False
    for name in RADIO_ENV_NAMES:
        bad = re.compile(
            rf"(?m)^ {{12}}- name: {re.escape(name)}\n {{14}}value: true$"
        )
        good = re.compile(
            rf"(?m)^ {{10}}- name: {re.escape(name)}\n {{12}}value: true$"
        )
        bad_count = len(bad.findall(text))
        good_count = len(good.findall(text))
        if bad_count == 1 and good_count == 0:
            text, substitutions = bad.subn(
                f"          - name: {name}\n            value: true",
                text,
                count=1,
            )
            if substitutions != 1:
                raise SystemExit(f"{path}: failed to adapt {name}")
            changed = True
        elif bad_count == 0 and good_count == 1:
            continue
        else:
            raise SystemExit(
                f"{path}: unexpected {name} source shape "
                f"(bad={bad_count}, good={good_count})"
            )

    path.write_text(text, encoding="utf-8")
    return changed


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        raise SystemExit("usage: patch_oai_radio_env.py DEPLOYMENT_TEMPLATE [...]")
    changed = False
    for argument in argv[1:]:
        path = Path(argument)
        if not path.is_file():
            raise SystemExit(f"missing OAI deployment template: {path}")
        changed = adapt(path) or changed
    print("changed" if changed else "unchanged")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
