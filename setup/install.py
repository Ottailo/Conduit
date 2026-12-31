#!/usr/bin/env python3
"""Conduit Studio — Cross-platform environment checker & profile installer."""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import subprocess
import sys

PROFILES = {
    "core": {"hardware": "CPU", "description": "Python/Node/uv checks for stdio MCP & Conduit gates"},
    "agents": {"hardware": "CPU", "description": "LangGraph, CrewAI & MCP Python SDK notes"},
    "workflows": {"hardware": "CPU", "description": "Inngest / n8n fair-code license notes"},
    "eval": {"hardware": "CPU", "description": "Promptfoo / contract evaluation CLI notes"},
}


def _check_bin(name: str, hint: str) -> dict:
    p = shutil.which(name)
    return {"name": name, "present": bool(p), "path": p or "", "hint": hint}


def _check_py_pkg(mod: str) -> dict:
    return {"name": mod, "installed": importlib.util.find_spec(mod) is not None}


def run_check(as_json: bool = False) -> int:
    binaries = [
        _check_bin("python", "Python 3.10+ required"),
        _check_bin("node", "Node.js 20+ for JS MCP servers"),
        _check_bin("npx", "Bundled with Node.js"),
        _check_bin("uv", "Install uv/uvx for Python MCP servers"),
    ]
    packages = [_check_py_pkg(m) for m in ("pydantic", "mcp", "langgraph")]
    report = {"studio": "Conduit", "platform": sys.platform, "binaries": binaries, "python_packages": packages, "profiles": list(PROFILES)}
    if as_json:
        print(json.dumps(report, indent=2))
        return 0
    print("Conduit Studio Environment Check:")
    for b in binaries:
        print(f"  [{'OK  ' if b['present'] else 'MISS'}] {b['name']:<10} {b['path'] or b['hint']}")
    return 0


def install_profile(profile: str, dry_run: bool = False) -> int:
    if profile == "all":
        return 0 if all(install_profile(p, dry_run) == 0 for p in PROFILES) else 1
    if profile not in PROFILES:
        print(f"Unknown profile: {profile}", file=sys.stderr)
        return 1
    print(f"\n[Conduit] Profile: {profile}")
    if profile == "core":
        print("  i Conduit gates and stdio_server.py run natively on stdlib Python.")
        return 0
    if profile == "agents":
        cmd = ["uv", "pip", "install", "mcp", "pydantic"] if shutil.which("uv") else [sys.executable, "-m", "pip", "install", "mcp", "pydantic"]
        print("  $", " ".join(cmd))
        return 0 if dry_run else subprocess.run(cmd).returncode
    if profile == "workflows":
        print("  i n8n uses Sustainable-Use-1.0; review license before commercial hosting.")
        return 0
    if profile == "eval":
        print("  i Run prompt evaluations with: npx promptfoo@latest eval")
        return 0
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Conduit Studio environment checker & installer")
    p.add_argument("profile", nargs="?", help=f"Profile ({', '.join(PROFILES)}, all)")
    p.add_argument("--check", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    if args.check:
        return run_check(as_json=args.json)
    if args.profile:
        return install_profile(args.profile, dry_run=args.dry_run)
    p.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
