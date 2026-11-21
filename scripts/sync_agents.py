"""Materialize each agent's City Deploy build context from the shared source."""

from __future__ import annotations

import argparse
import ast
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ("booking_centre", "gp", "hospital", "specialist", "family_counseling")


def sync_agent(name: str) -> None:
    agent = ROOT / name / "agent"
    entry = ast.parse((agent / "agent.py").read_text())
    modules = next(
        ast.literal_eval(node.value)
        for node in entry.body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "_CARE_MODULES"
    )
    build = agent / "runtime"
    build.mkdir(exist_ok=True)
    sources = {"runtime.py", *(f"{module}.py" for module in modules)}
    for filename in sources:
        shutil.copyfile(ROOT / "care" / filename, build / filename)
    for path in build.glob("*.py"):
        if path.name not in sources:
            path.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("agent", choices=AGENTS, nargs="?")
    parser.add_argument("--deploy", action="store_true", help="deploy the selected agent after syncing")
    args = parser.parse_args()
    if args.deploy and not args.agent:
        parser.error("--deploy requires one agent")
    for name in (args.agent,) if args.agent else AGENTS:
        sync_agent(name)
    if args.deploy:
        subprocess.run(["city", "deploy", args.agent], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
