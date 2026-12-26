#!/usr/bin/env python3
"""Six independent 10 ns Genus mappings, each checked with functional GLS."""
import contextlib
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

import compare_asic as pair
import genus_golden as g
import gls_golden as gls

BASE = pair.ARCHIVE.with_name("multicorner")
PVT = {"slow": (1.08, 125), "typical": (1.2, 25), "fast": (1.32, 0)}
TOPS = {"golden": g.TOP, "clean": g.CLEAN_TOP}


def inputs():
    kit = Path(os.environ.get("GPDK") or g.DEFAULT_KIT).expanduser().resolve()
    model = Path(os.environ.get("CELL_MODEL") or gls.DEFAULT_MODEL).expanduser().resolve()
    for tool in ("iverilog", "vvp", "genus"):
        if not shutil.which(tool):
            raise ValueError("Missing " + tool)
    for flags in ([], ["--clean"]):
        g.synthesize(["--check", *flags])
    libs = {}
    for corner, pvt in PVT.items():
        path = kit / "timing" / (corner + ".lib")
        info = g.kit_info(path)
        if (info["time_unit"] != "1ns" or float(info["nom_process"]) != 1
                or (float(info["nom_voltage"]), float(info["nom_temperature"])) != pvt):
            raise ValueError("Unexpected GPDK045 corner metadata: " + str(path))
        text = path.read_text(errors="replace")
        lib = re.search(r'(?m)^\s*library\s*\(\s*"?([\w.-]+)"?\s*\)', text)
        default = re.search(r'(?m)^\s*default_operating_conditions\s*:\s*"?([\w.-]+)"?\s*;', text)
        if not lib or not default or default[1] != corner:
            raise ValueError("Unexpected library or default operating conditions: " + str(path))
        libs[corner] = dict(sha256=g.sha256(path), name=lib[1])
    return dict(libraries=libs, lef_sha256=g.sha256(kit / "gsclib045.lef"),
                model_sha256=g.sha256(model), verification_sha256=gls.hashes(g.ROOT, [gls.TB, *gls.VECTORS]))


def check_mapping(area, name, corner):
    mapped = re.search(r"(?im)^\s*Technology librar(?:y|ies):\s*(\S+)", area)
    active = re.search(r"(?im)^\s*Operating conditions:\s*(\S+)", area)
    return bool(mapped and mapped[1] == name and active and active[1] == corner)


def check_row(bundle, corner, design, commit, pinned, common):
    metrics, cond, cycles = pair.read_bundle(bundle, TOPS[design])
    meta = json.loads((bundle / "genus/summary.json").read_text())
    if (metrics["genus_commit"] != commit or metrics["gls_commit"] != commit
            or metrics["genus_dirty"] is not False or metrics["gls_dirty"] is not False
            or metrics["netlist_hashed_at"] != "synthesis"):
        raise ValueError("Checkout or netlist provenance mismatch")
    if (cond["corner"] != corner or cond["lib_sha256"] != pinned["libraries"][corner]["sha256"]
            or (float(cond["voltage_v"]), float(cond["temperature_c"])) != PVT[corner]
            or cond["period_ns"] != 10):
        raise ValueError("Corner or clock mismatch")
    area = (bundle / "genus/area.rpt").read_text()
    # With LEF, Genus lists the logical library alongside physical_cells.
    name = pinned["libraries"][corner]["name"]
    if not check_mapping(area, name, corner):
        raise ValueError("Wrong mapped library in " + str(bundle / "genus/area.rpt"))
    for k in ("lef_sha256", "model_sha256", "verification_sha256"):
        if cond[k] != pinned[k]:
            raise ValueError("Input changed: " + k)
    for key in ("sdc_sha256", "genus", "versions"):
        if common.setdefault(key, cond[key]) != cond[key]:
            raise ValueError("Inconsistent " + key)
    identity = (meta["inputs_sha256"], cycles)
    if common.setdefault(design, identity) != identity:
        raise ValueError("RTL or per-block latency changed for " + design)
    if design == "clean" and any(v != "PATH" for v in meta["security_outputs"].values()):
        raise ValueError("Review the Clean security endpoint reports")
    row = dict(corner=corner, design=design)
    for k in ("voltage_v", "temperature_c", "period_ns", "cells", "sequential", "combinational",
              "cell_area_um2", "setup_slack_ps", "tns_ps", "violating_paths", "gls_status",
              "checked_results", "latency_min_cycles", "latency_max_cycles"):
        row[k] = metrics[k]
    row["setup"] = "VIOLATED" if (row["setup_slack_ps"] < 0 or row["tns_ps"] < 0
                                  or row["violating_paths"]) else "MET"
    return row


def run_study(dest, scratch, commit, pinned):
    record = dict(status="RUNNING", git_commit=commit, started_utc=datetime.now(timezone.utc).isoformat(),
                  inputs=pinned, completed=[], scratch=str(scratch),
                  scope="Independent pre-layout mappings. Functional GLS without SDF.")
    gls.save_json(dest / "study.json", record)
    common, rows, manifests = {}, [], {}
    try:
        for corner in PVT:
            folder = dest / corner
            folder.mkdir()
            for design, top in TOPS.items():
                label = corner + "/" + design
                print(time.strftime("%H:%M:%S"), label, "starting Genus", flush=True)
                if g.git("rev-parse", "HEAD") != commit or g.git("status", "--porcelain") != "":
                    raise ValueError("Checkout changed")
                if shutil.disk_usage(dest).free < 2 * 1024**3:
                    raise ValueError("Less than 2 GiB free")
                work = scratch / label
                flags = ["--corner", corner, "--period-ns", "10"]
                if design == "clean":
                    flags.append("--clean")
                bundle = folder / design
                with (folder / (design + ".log")).open("w") as log, contextlib.redirect_stdout(log):
                    run = g.synthesize(flags, runs=work / "genus", timeout=2700)
                    out = gls.simulate(run, top, base=work / "gls")
                    gls.archive(out, top=top, dest=bundle)
                    row = check_row(bundle, corner, design, commit, pinned, common)
                manifests[label] = g.sha256(bundle / "SHA256SUMS")
                rows.append(row)
                record["completed"].append(label)
                gls.save_json(dest / "study.json", record)
                print(f"{label}: GLS 50/50, area {row['cell_area_um2']:.3f}, "
                      f"slack {row['setup_slack_ps']:.1f} ps {row['setup']}", flush=True)
            comparison = folder / "comparison"
            with (folder / "comparison.log").open("w") as log, contextlib.redirect_stdout(log):
                data = pair.compare(folder / "golden", folder / "clean", dest=comparison)
            manifests[corner + "/comparison"] = g.sha256(comparison / "SHA256SUMS")
            rows[-2]["overhead_pct"] = 0.0
            rows[-1]["overhead_pct"] = data["clean_minus_golden"]["cell_area_um2_pct"]
        if g.git("rev-parse", "HEAD") != commit or g.git("status", "--porcelain") != "":
            raise ValueError("Checkout changed during study")
        for name, digest in manifests.items():
            sub = dest / name
            if g.sha256(sub / "SHA256SUMS") != digest:
                raise ValueError("Manifest changed: " + name)
            if sub.name == "comparison":
                gls.check_sums(sub, ["comparison.json", "comparison.csv", "latency.csv"])
            else:
                pair.check_inventory(sub, TOPS[sub.name])
        with (dest / "multicorner.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        record.update(status="COMPLETE", finished_utc=datetime.now(timezone.utc).isoformat(),
                      manifests=manifests, setup_violations=sum(r["setup"] == "VIOLATED" for r in rows))
        gls.save_json(dest / "study.json", record)
        files = sorted(p.relative_to(dest) for p in dest.rglob("*") if p.is_file())
        (dest / "SHA256SUMS").write_text("".join(f"{g.sha256(dest / f)}  {f}\n" for f in files))
        gls.check_sums(dest, files)
    except (Exception, KeyboardInterrupt) as error:
        record.update(status="INCOMPLETE", error=str(error))
        gls.save_json(dest / "study.json", record)
        raise
    gls.point_to(dest, BASE / "last_run.txt")
    print("corner  design   cells   area_um2  slack_ps   tns_ps paths cycles overhead_%")
    for r in rows:
        latency = r["latency_min_cycles"] if r["latency_min_cycles"] == r["latency_max_cycles"] else "varies"
        print("{corner:7} {design:6} {cells:6} {cell_area_um2:10.3f} {setup_slack_ps:9.1f} "
              "{tns_ps:8.1f} {violating_paths:5} {latency:6} {overhead_pct:9.3f}".format(
                  **r, latency=latency))
    print(f"COMPLETE: 6 GLS x 50 PASS, {len(files)} hashes OK, "
          f"runs with setup violations: {record['setup_violations']}.")
    print("STUDY_DIR=" + str(dest))


def main():
    os.chdir(g.ROOT)
    if sys.argv[1:] not in ([], ["--check"]) or os.environ.get("CASE", "clean").lower() != "clean":
        raise ValueError("Use make multicorner-check or make multicorner with CASE=clean")
    commit = g.git("rev-parse", "HEAD")
    if not commit or g.git("status", "--porcelain") != "":
        raise ValueError("Need a clean Git checkout")
    pinned = inputs()
    print("PREFLIGHT OK: slow, typical, fast at 10 ns", commit[:12])
    if sys.argv[1:]:
        return
    import fcntl
    os.umask(0o077)
    if BASE.resolve() != BASE:
        raise ValueError("Redirected evidence directory")
    BASE.mkdir(parents=True, exist_ok=True)
    with (BASE / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        dest = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d_%H%M%S_"), dir=BASE))
        gls.point_to(dest, BASE / "last_attempt.txt")
        print("STUDY_DIR=" + str(dest))
        scratch = g.ROOT / "build/multicorner" / dest.name
        scratch.mkdir(parents=True)
        os.environ["TMPDIR"] = str(scratch)
        run_study(dest, scratch, commit, pinned)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        sys.exit(f"[FAIL] {error}")
