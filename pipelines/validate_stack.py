#!/usr/bin/env python3
"""Validate all DAGs and handoff contracts in a target directory via conduit.py."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Validate DAG and handoff JSON files in target_dir")
    p.add_argument("target_dir", help="Directory to scan")
    args = p.parse_args(argv)

    target = Path(args.target_dir)
    if not target.is_dir():
        print(f"Directory not found: {target}", file=sys.stderr)
        return 1

    conduit_py = Path(__file__).resolve().parents[1] / "conduit.py"
    rc = 0
    for jf in sorted(target.rglob("*.json")):
        name = jf.name.lower()
        if "pipeline" in name or "dag" in name:
            rc |= subprocess.run([sys.executable, str(conduit_py), "lint-dag", str(jf)]).returncode
        elif "handoff" in name:
            rc |= subprocess.run([sys.executable, str(conduit_py), "handoff-lint", str(jf)]).returncode
    return rc


if __name__ == "__main__":
    sys.exit(main())
