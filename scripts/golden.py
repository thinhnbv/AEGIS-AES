#!/usr/bin/env python3
"""Verify the vendored secworks snapshot and run independent golden tests."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "verif/secworks.lock.json"
RTL = Path("rtl/aes_golden")
TB = Path("verif/tb_golden")
OUT = Path("build/golden")


def git_blob(data):
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data, usedforsecurity=False).hexdigest()


def check_sources(restore=None):
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    files = {}
    for src, sha in lock["blobs"].items():
        path = Path(src)
        if src == "LICENSE" or path.parent == Path("src/rtl"):
            dest = RTL / path.name
        elif path.parent == Path("src/tb"):
            dest = TB / path.name
        else:
            raise ValueError(f"Unexpected upstream file {src}")
        files[dest] = (src, sha)
    if len(files) != 13 or RTL / "LICENSE" not in files:
        raise ValueError("Expected 7 RTL files, 5 upstream testbenches and LICENSE")
    extra = (set(RTL.glob("*.v")) | set(TB.glob("*.v"))) - set(files)
    if extra:
        raise ValueError(f"Unexpected sources in golden directories: {sorted(extra)}")

    missing = {}
    for dest, (src, sha) in files.items():
        if dest.is_symlink():
            raise ValueError(f"Refusing symlink {dest}")
        if dest.exists():
            data = dest.read_bytes()
        elif restore is not None:
            data = (restore / src).read_bytes()
            missing[dest] = data
        else:
            raise ValueError(f"Missing {dest}. Run bash scripts/fetch_golden.sh")
        if git_blob(data) != sha:
            raise ValueError(f"Blob mismatch for {dest}. Inspect local edits and LF endings.")
    # Preflight the entire snapshot before creating any file. Never overwrite.
    for dest, data in missing.items():
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as f:
            f.write(data)
    print(f'[PASS] {len(files)} secworks blobs @ {lock["commit"]}', flush=True)


def simulate(tb):
    top = tb.stem
    binary = OUT / (top + ".vvp")
    log = OUT / (top + ".log")
    cmd = ["iverilog", "-g2012", "-s", top, "-o", str(binary),
           *map(str, sorted(RTL.glob("*.v"))), str(tb)]
    with log.open("w", encoding="utf-8") as stream:
        for argv in (cmd, ["vvp", str(binary)]):
            print("$", *argv, file=stream, flush=True)
            subprocess.run(argv, stdout=stream, stderr=subprocess.STDOUT,
                           timeout=90, check=True)
    out = log.read_text(encoding="utf-8", errors="replace")
    if tb.parent == TB:
        # These upstream benches use $finish even for a failed test.
        summaries = re.findall(r"All\s+(\d+)\s+test cases completed successfully", out)
        if (len(summaries) != 1 or int(summaries[0]) == 0
                or "did not complete successfully" in out or "NOT successful" in out):
            raise ValueError(f"{top} did not report success. See {log}")
        print(f"[PASS] {top} ({summaries[0]} checks)")
    else:
        for label in ("Appendix B", "Appendix C.1"):
            marker = f"[PASS] FIPS 197 {label}"
            if out.splitlines().count(marker) != 1:
                raise ValueError(f"Missing or duplicate {marker} in {log}")
            print(marker)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=["check", "upstream", "vectors", "all"])
    parser.add_argument("--restore-missing", type=Path)
    args = parser.parse_args()
    restore = args.restore_missing.resolve() if args.restore_missing else None
    os.chdir(ROOT)
    check_sources(restore)
    if args.suite == "check":
        return
    OUT.mkdir(parents=True, exist_ok=True)
    if args.suite in ("all", "upstream"):
        for tb in sorted(TB.glob("tb_*.v")):
            simulate(tb)
    if args.suite in ("all", "vectors"):
        simulate(Path("verif/tb/tb_aes_golden.sv"))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"[FAIL] {error} (logs under {OUT})")
