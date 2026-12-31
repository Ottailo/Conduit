#!/usr/bin/env python3
"""Run Conduit OSS license compatibility gate against a project directory."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Run conduit.py license-check on a project directory")
    p.add_argument("path", help="Project directory or manifest path")
    p.add_argument("--target", choices=["personal", "commercial", "mit", "apache-2.0"], default="personal")
    args = p.parse_args(argv)

    conduit_py = Path(__file__).resolve().parents[1] / "conduit.py"
    return subprocess.run([sys.executable, str(conduit_py), "license-check", "--path", args.path, "--target", args.target]).returncode


if __name__ == "__main__":
    sys.exit(main())
