#!/usr/bin/env python3
"""Run the reproducible P0 baseline from a checkout, offline after tool setup."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/p0"
TOOLS = {"git": "--version", "make": "--version", "bash": "--version",
         "iverilog": "-V", "vvp": "-V"}
OPTIONAL = ("verilator", "yosys", "sby", "vsim", "vivado", "openlane")
T01 = "T01_p1_key_dump"


def capture(*cmd):
    return subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True,
                                   errors="replace", timeout=15).strip()


def doctor():
    import yaml

    info = {"python": sys.version.split()[0], "PyYAML": yaml.__version__}
    for tool, flag in TOOLS.items():
        info[tool] = capture(tool, flag).splitlines()[0]
    info["optional_paths"] = {name: shutil.which(name) for name in OPTIONAL}
    print(json.dumps(info, indent=2))
    return info


def run(report, name, args, *, cwd=ROOT, rejection=None, marker=None, detail=None):
    """A negative control must fail for the intended reason."""
    log = OUT / (name + ".log")
    record = {"name": name, "argv": args, "log": log.name,
              "expected_failure": rejection, "passed": False}
    report["steps"].append(record)
    start = time.monotonic()
    print("$", *args, flush=True)
    with log.open("w", encoding="utf-8") as stream:
        proc = subprocess.run(args, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT,
                              timeout=300)
    text = log.read_text(encoding="utf-8", errors="replace")
    record.update(exit_code=proc.returncode, seconds=round(time.monotonic() - start, 3))
    if detail:
        failure = (cwd / detail).read_text()
        (OUT / f"{name}-vvp.log").write_text(failure)
        text += failure
    if rejection:
        ok = proc.returncode != 0 and rejection in text
    else:
        ok = proc.returncode == 0 and (marker is None or marker in text)
    if not ok:
        print(text[-2000:], file=sys.stderr)
        raise ValueError(f"{name} failed its exit-code or output check. See {log}")
    record["passed"] = True
    if name == "golden":
        print(text, end="")
    print(f"[PASS] {name} (exit {proc.returncode})")
    return text


def source_manifest():
    # Hash working files too. A commit ID alone cannot describe local edits.
    paths = [Path("Makefile"), Path("verif/secworks.lock.json")]
    for folder, suffixes in (("rtl", {".v", ".vh", ".yaml"}),
                             ("verif/tb", {".sv", ".vh", ".v"}),
                             ("verif/tb_golden", {".v"}),
                             ("verif/vectors", {".txt"}),
                             ("scripts", {".py", ".sh"})):
        paths.extend(p for p in Path(folder).rglob("*") if p.suffix in suffixes)
    return {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(paths)}


def check_selection():
    """Use Make's expanded command lines, without simulating the full corpus."""
    contracts = sorted(Path("rtl/infected").glob("*/ground_truth.yaml"))
    cases = {}
    for path in contracts:
        case = path.parent.name
        short = case.split("_", 1)[0]
        source = path.parent / "aes_core_tapped.v"
        for sim, compiler, other in (("iverilog", "iverilog ", "verilator --binary"),
                                     ("verilator", "verilator --binary", "iverilog ")):
            def plan(case_id):
                return capture("make", "--no-print-directory", "-n", "regress",
                               f"CASE={case_id}", f"SIM={sim}")
            commands = plan(case)
            if (plan(short) != commands or compiler not in commands or other in commands
                    or source.as_posix() not in commands
                    or "rtl/aegis/aes_core_tapped.v" in commands):
                raise ValueError(f"Unexpected source/simulator selection for {case}, {sim}")
        cases[case] = {"source": source.as_posix(),
                       "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
    if not cases:
        raise ValueError("No case contracts were found")
    print(f"[PASS] {len(cases)} short/full IDs, both simulator command plans")
    return cases


def negative_controls(report):
    run(report, "unknown-id", ["make", "-n", "regress", "CASE=T99_missing"],
        rejection="Unknown or ambiguous CASE")
    # Re-run the actual Make target on disposable copies. Never edit the checkout.
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        for folder in ("rtl/aes_golden", "verif/tb_golden"):
            shutil.copytree(folder, stage / folder)
        for path in ("Makefile", "scripts/golden.py", "verif/secworks.lock.json",
                     "verif/tb/tb_aes_golden.sv", "verif/vectors/fips197_appb.txt",
                     "verif/vectors/fips197_appc.txt"):
            (stage / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, stage / path)
        vector = stage / "verif/vectors/fips197_appc.txt"
        key, block, expected = vector.read_text().split()
        vector.write_text(f"{key} {block} {int(expected, 16) ^ 1:032x}\n")
        run(report, "wrong-ciphertext", ["make", "golden-vectors"], cwd=stage,
            rejection="Ciphertext mismatch for Appendix C.1",
            detail="build/golden/tb_aes_golden.log")
        (stage / "rtl/aes_golden/LICENSE").write_text("mismatch\n")
        run(report, "modified-blob", ["make", "golden-check"], cwd=stage,
            rejection="Blob mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--doctor", action="store_true")
    args = parser.parse_args()
    os.chdir(ROOT)
    if args.doctor:
        doctor()
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    report = {"started_utc": datetime.now(timezone.utc).isoformat(),
              "steps": [], "status": "FAIL"}
    start = time.monotonic()
    try:
        report["tools"] = doctor()
        report["commit"] = capture("git", "rev-parse", "HEAD")
        report["dirty"] = bool(capture("git", "status", "--porcelain"))
        report["inputs_sha256"] = source_manifest()
        report["secworks"] = json.loads(Path("verif/secworks.lock.json").read_text())["commit"]
        run(report, "golden", ["make", "golden"], marker="[PASS] FIPS 197 Appendix C.1")
        report["cases"] = check_selection()
        negative_controls(report)
        run(report, "clean-output", ["make", "security", "CASE=CLEAN", "SIM=iverilog"],
            marker="[PASS] SECURITY TEST HOAN TAT")
        clean = run(report, "clean-regression",
                    ["make", "regress", "CASE=clean", "SIM=iverilog", "MCT_LIMIT=100"],
                    marker="[PASS] NIST regression clean")
        if not re.search(r"Total vectors\s*:\s*116\b", clean):
            raise ValueError("Expected 16 KAT rows and 100 seeded rows")
        run(report, "t01", ["make", "security", "CASE=T01", "SIM=iverilog"],
            marker=f"[PASS] SECURITY TEST HOAN TAT - CASE={T01}")
        report["generated_cfg_sha256"] = {
            p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path("verif/cfg").glob("*.cfg"))
        }
        report["status"] = "PASS"
    except (ImportError, OSError, ValueError, subprocess.SubprocessError) as error:
        report["error"] = str(error)
        print(f"[FAIL] {error}", file=sys.stderr)
    finally:
        report["seconds"] = round(time.monotonic() - start, 3)
        (OUT / "manifest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"P0 {report['status']} ({report['seconds']}s) - build/p0/manifest.json")
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
