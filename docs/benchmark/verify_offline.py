"""Run all no-key SpecAgent verification with a fresh evidence directory."""

import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--recording", type=Path, help="Optional private archive, reported by sha256 only")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    historical_args = ["--recording", str(args.recording)] if args.recording else []
    for script, dest, extra in (
        ("check_history.py", "history.json", historical_args),
        ("verify_scoring.py", "scoring.json", []),
        ("verify_catalogue_manifest.py", "catalogue.json", []),
    ):
        subprocess.run([sys.executable, str(ROOT / script), "--out", str(args.out / dest), *extra], check=True)
    with (args.out / "cost-self-check.json").open("w", encoding="utf-8") as output:
        subprocess.run([sys.executable, str(ROOT / "consultation_cost.py"), "--self-check"], stdout=output, check=True)
