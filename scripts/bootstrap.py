"""One-command local build: python scripts/bootstrap.py [--backends]."""

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--backends", action="store_true")
    a = p.parse_args()
    commands = [
        ["-m", "src.pipeline"],
        ["-m", "src.analyze"],
        ["-m", "src.forecast"],
        ["scripts/convert_zones.py"],
        ["-m", "src.rag", "--index"],
    ]
    if a.backends:
        commands.append(["-m", "src.init_backends"])
    for cmd in commands:
        subprocess.run([sys.executable, *cmd], cwd=ROOT, check=True)
