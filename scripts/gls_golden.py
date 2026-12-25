#!/usr/bin/env python3
"""Run functional Icarus GLS on the mapped top and preserve a lab-only evidence bundle."""
import csv
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

import genus_golden as genus
from genus_golden import ROOT, TOP, git, sha256

GLS = ROOT / "build/gls"
ARCHIVE = ROOT.parent / "AEGIS-AES-evidence/golden"
DEFAULT_MODEL = (Path.home() / "cadence/installs/DDI251/JSTUDIO251/share/studio/RAK"
                 / "Joules_RTL_Power/RAK/Basic_Features/DATA/libraries/verilog/typical.v")
TB = Path("verif/tb/tb_aes128_golden_top.sv")
VECTORS = [Path("verif/vectors") / (name + ".txt") for name in
           ("fips197_appb", "fips197_appc", "nist_kat", "nist_mct")]
LOGS = ["compile.log", "simulation.log"]
PASS = "[PASS] AES-128 baseline: 50 external results"


def save_json(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def hashes(folder, names):
    return {str(name): sha256(folder / name) for name in names}


def selected(variable, pointer):
    path = os.environ.get(variable) or pointer.read_text().strip()
    return Path(path).expanduser().resolve(strict=True)


def point_to(folder, pointer):
    temp = folder / "run_path.txt"
    temp.write_text(str(folder) + "\n")
    temp.replace(pointer)


def check_genus(run):
    meta = json.loads((run / "summary.json").read_text())
    if meta["top"] != TOP or meta["status"] != "RUN_COMPLETE" or meta["returncode"] != 0:
        raise ValueError("Expected a successful Genus run for " + TOP)
    actual = hashes(run, genus.OUTPUTS)
    if actual["input.sdc"] != meta["sdc_sha256"]:
        raise ValueError("Input SDC changed")
    if "outputs_sha256" in meta and meta["outputs_sha256"] != actual:
        raise ValueError("Genus outputs changed since synthesis")
    gates = genus.validate(run, {})
    for key in ("cell_count", "genus_area_library_units", "area_status"):
        if gates[key] != meta[key]:
            raise ValueError("Inconsistent gates.rpt and summary.json for " + key)
    actual["summary.json"] = sha256(run / "summary.json")
    return meta, actual


def check_pass(log):
    text = log.read_text(errors="replace")
    if text.splitlines().count(PASS) != 1 or re.search(r"^\s*(?:FATAL|ERROR):", text, re.M | re.I):
        raise ValueError(f"Expected exactly one clean 50-result PASS in {log}")


def simulate(run):
    _, inputs = check_genus(run)
    model = Path(os.environ.get("CELL_MODEL") or DEFAULT_MODEL).expanduser().resolve(strict=True)
    compiler, runtime = shutil.which("iverilog"), shutil.which("vvp")
    if not compiler or not runtime:
        raise ValueError("Both iverilog and vvp must be on PATH")
    GLS.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="golden.", dir=GLS))
    point_to(out, GLS / "last_run.txt")
    print(f"GLS_DIR={out}", flush=True)
    binary = str(out / "golden.vvp")
    commands = [[compiler, "-g2012", "-gno-specify", "-Ttyp", "-s", "tb_" + TOP,
                 "-I", str(model.parent), "-o", binary, str(model), str(run / (TOP + ".v")), str(TB)],
                [runtime, binary]]
    dirty = git("status", "--porcelain")
    record = {
        "status": "FAILED", "mode": "functional_no_sdf", "genus_dir": str(run),
        "genus_sha256": inputs, "model": model.name, "model_sha256": sha256(model),
        "verification_sha256": hashes(ROOT, [TB, *VECTORS]),
        "git_commit": git("rev-parse", "HEAD"), "dirty": bool(dirty) if dirty is not None else None,
        "started_utc": datetime.now(timezone.utc).isoformat(), "argv": commands,
        "returncodes": [], "versions": {},
    }
    start = time.monotonic()
    try:
        for cmd, name in zip(commands, LOGS):
            version = subprocess.check_output([cmd[0], "-V"], text=True, stderr=subprocess.STDOUT)
            record["versions"][Path(cmd[0]).name] = version.splitlines()[0]
            with (out / name).open("w") as log:
                proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=300)
            record["returncodes"].append(proc.returncode)
            if proc.returncode:
                raise ValueError(f"{cmd[0]} exited {proc.returncode}. See {out / name}")
        check_pass(out / "simulation.log")
        if (sha256(model) != record["model_sha256"] or hashes(run, inputs) != inputs
                or hashes(ROOT, [TB, *VECTORS]) != record["verification_sha256"]):
            raise ValueError("GLS inputs changed during simulation")
        record["logs_sha256"] = hashes(out, LOGS)
        record["status"] = "PASS"
    finally:
        record["seconds"] = round(time.monotonic() - start, 3)
        save_json(out / "gls.json", record)
    print(PASS)
    return out


def metrics(run, meta, gls):
    # Genus 25 single-clock QoR. Reject unknown units/formats rather than assuming zero slack.
    qor = (run / "qor.rpt").read_text(errors="replace")
    timing = (run / "timing.rpt").read_text(errors="replace")

    def row(pattern):
        match = re.search(r"^[ \t]*" + pattern + r"[ \t]*$", qor, re.M)
        if not match:
            raise ValueError("Missing QoR row matching " + pattern)
        return match.groups()

    def number(label):
        value = float(row(label + r"[ \t]+(\S+)")[0].replace(",", ""))
        if not math.isfinite(value):
            raise ValueError("Invalid QoR metric " + label)
        return value

    if row(r"Module:\s+(\S+)")[0] != TOP or not re.search(r"\bps\b", timing):
        raise ValueError("Expected golden QoR and Genus timing in ps")
    period = number("clk")
    if not math.isclose(period, meta["period_ns"] * 1000, abs_tol=0.1):
        raise ValueError("Clock period mismatch between QoR and Genus inputs")
    slack, tns, paths = row(r"clk[ \t]+(\S+)[ \t]+(\S+)[ \t]+([\d,]+)")
    counts = [number(kind + " Instance Count") for kind in ("Leaf", "Sequential", "Combinational")]
    total, seq, comb = counts
    if (total != meta["cell_count"] or total != seq + comb
            or not all(n >= 0 and n.is_integer() for n in counts)):
        raise ValueError("Inconsistent cell counts")
    area = number("Cell Area")
    if not math.isclose(area, meta["genus_area_library_units"], abs_tol=0.001):
        raise ValueError("Inconsistent cell area")
    footprint = meta["lef_footprint_um2"]
    area_ok = (area > 0 and footprint and math.isclose(area, footprint, abs_tol=0.001)
               and row(r"Area mode:\s+(.+?)")[0] == "physical library")
    return {
        "top": TOP, "corner": meta["corner"], "period_ns": meta["period_ns"],
        "target_mhz": 1000 / meta["period_ns"], "genus_run": run.name,
        "voltage_v": meta["liberty"]["nom_voltage"], "temperature_c": meta["liberty"]["nom_temperature"],
        "cells": int(total), "sequential": int(seq), "combinational": int(comb),
        "cell_area_um2": area if area_ok else None, "area_check": "MATCH" if area_ok else "REVIEW",
        "lef_footprint_um2": footprint, "net_area_estimate": number("Net Area"),
        "total_area_estimate": number(r"Total Area \(Cell\+Physical\+Net\)"),
        "setup_slack_ps": float(slack), "tns_ps": float(tns), "violating_paths": int(paths.replace(",", "")),
        "genus": row(r"Generated by:\s+(.+?)")[0], "genus_seconds": meta["seconds"],
        "genus_commit": meta["git_commit"], "genus_dirty": meta["dirty"],
        "netlist_hashed_at": "synthesis" if "outputs_sha256" in meta else "gls",
        "netlist_sha256": gls["genus_sha256"][TOP + ".v"],
        "gls_commit": gls["git_commit"], "gls_dirty": gls["dirty"],
        "gls_started_utc": gls["started_utc"], "gls_mode": gls["mode"], "gls_status": gls["status"],
        "checked_results": 50, "iverilog": gls["versions"]["iverilog"], "gls_seconds": gls["seconds"],
        "model": gls["model"], "model_sha256": gls["model_sha256"],
    }


def archive(out, original=None):
    log = out / "gls.json"
    manifest_hash = sha256(log)
    gls = json.loads(log.read_text())
    if gls["status"] != "PASS" or gls["returncodes"] != [0, 0]:
        raise ValueError("GLS was not successful. See " + str(out))
    run = Path(gls["genus_dir"])
    meta, inputs = check_genus(run)
    if gls["genus_sha256"] != inputs or gls["logs_sha256"] != hashes(out, LOGS):
        raise ValueError("Genus files or GLS logs changed after simulation")
    check_pass(out / "simulation.log")
    data = metrics(run, meta, gls)
    files = {"genus": (run, inputs), "gls": (out, {**gls["logs_sha256"], "gls.json": manifest_hash})}
    if original:
        # Earlier hand-run logs have no netlist hash. Preserve them separately from the measured run.
        old = Path(original).resolve(strict=True)
        if old == out:
            raise ValueError("Expected separate original logs")
        files["manual_unverified"] = (old, hashes(old, LOGS))
        data["original_log_dir"] = old.name

    ARCHIVE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ARCHIVE) as tmp:
        stage = Path(tmp) / "bundle"
        stage.mkdir(mode=0o700)
        sums = []
        for name, (source, expected) in files.items():
            folder = stage / name
            folder.mkdir()
            for filename, digest in expected.items():
                target = folder / filename
                shutil.copyfile(source / filename, target)
                if sha256(target) != digest:
                    raise ValueError(f"Evidence changed during copy: {filename}")
                sums.append(f"{digest}  {name}/{filename}")
        save_json(stage / "metrics.json", data)
        with (stage / "metrics.csv").open("w", newline="") as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=data.keys())
            writer.writeheader()
            writer.writerow(data)
        for name in ("metrics.json", "metrics.csv"):
            sums.append(f"{sha256(stage / name)}  {name}")
        (stage / "SHA256SUMS").write_text("\n".join(sums) + "\n")
        dest = ARCHIVE / (time.strftime("%Y%m%d_%H%M%S_") + out.name + "_" + Path(tmp).name)
        stage.rename(dest)
    point_to(dest, ARCHIVE / "last_run.txt")
    print(f"EVIDENCE_DIR={dest}")
    print(json.dumps(data, indent=2))


def main():
    os.chdir(ROOT)
    action = sys.argv[1]
    if action == "gls-golden":
        simulate(selected("RUN_DIR", genus.RUNS / "last_run.txt"))
    elif action == "report-golden":
        out = selected("GLS_DIR", GLS / "last_run.txt")
        print(f"GLS_DIR={out}")
        archive(out, os.environ.get("ORIGINAL_GLS"))
    elif action == "asic-golden":
        archive(simulate(genus.synthesize(sys.argv[2:])))
    else:
        raise ValueError("Use make gls-golden, report-golden or asic-golden")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        sys.exit(f"[FAIL] {error}")
