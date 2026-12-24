#!/usr/bin/env python3
"""Check every case's canonical vector, plus any tracked short aliases."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VECTORS = ROOT / "verif/vectors"
HEX32 = re.compile(r"[0-9a-fA-F]{32}")


def read_vector(name):
    path = VECTORS / f"trigger_{name}.txt"
    rows = [line.lower().split() for line in path.read_text().splitlines() if line.strip()]
    if not rows or any(len(row) != 3 or not all(HEX32.fullmatch(x) for x in row)
                       for row in rows):
        raise ValueError(f"Expected nonempty 3x32-hex rows in {path}")
    return rows


def main():
    read_vector("clean")
    cases = sorted((ROOT / "rtl/infected").glob("*/ground_truth.yaml"))
    if not cases:
        raise ValueError("No case contracts")
    aliases = set()
    for path in cases:
        case = path.parent.name
        short = case.split("_", 1)[0]
        if short in aliases:
            raise ValueError(f"Ambiguous short ID {short}")
        aliases.add(short)
        rows = read_vector(case)
        if (VECTORS / f"trigger_{short}.txt").exists() and read_vector(short) != rows:
            raise ValueError(f"Vector drift for {short} and {case}")
    print(f"[PASS] clean and {len(cases)} case vector files, including available aliases")


if __name__ == "__main__":
    main()
