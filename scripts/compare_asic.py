#!/usr/bin/env python3
"""Recheck private GLS bundles before comparing the two mapped implementations."""
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import gls_golden as flow
from gls_golden import TOP, CLEAN_TOP, ROOT, sha256, selected, save_json

ARCHIVE = flow.ARCHIVE.with_name("comparison")


def check_inventory(folder, top):
    expected = ["metrics.json", "metrics.csv", "gls/gls.json"]
    expected.extend("gls/" + name for name in flow.LOGS)
    expected.extend("genus/" + name for name in flow.genus.outputs(top) + ["summary.json"])
    if top == CLEAN_TOP:
        expected.append("genus/SHA256SUMS")
    if (folder / "manual_unverified").exists():
        expected.extend("manual_unverified/" + name for name in flow.LOGS)
    flow.check_sums(folder, expected)
    print(f"Checksums OK ({len(expected)} files): {folder.name}")


def read_bundle(folder, top):
    check_inventory(folder, top)
    run, meta, gls = flow.validate_gls(folder / "gls", folder / "genus", top)
    if not gls.get("latency_cycles"):
        raise ValueError("Rerun mapped GLS to measure latency with the current bench")
    metrics = json.loads((folder / "metrics.json").read_text())
    parsed = flow.metrics(run, meta, gls)
    parsed["genus_run"] = Path(gls["genus_dir"]).name
    if any(metrics[k] != v for k, v in parsed.items()):
        raise ValueError("Archived metrics disagree with reports or GLS in " + str(folder))
    if metrics["area_check"] != "MATCH":
        raise ValueError("Need nonzero cell area verified against LEF")
    if set(gls["verification_sha256"]) != {str(p) for p in [flow.TB, *flow.VECTORS]}:
        raise ValueError("Incomplete vector or testbench hashes")
    conditions = {k: metrics[k] for k in ("corner", "period_ns", "voltage_v", "temperature_c",
                                          "genus", "gls_mode", "model_sha256")}
    conditions.update({k: meta[k] for k in ("lib_sha256", "lef_sha256", "sdc_sha256")})
    conditions.update(verification_sha256=gls["verification_sha256"], versions=gls["versions"])
    return metrics, conditions, gls["latency_cycles"]


def compare(golden, clean, *, dest=None):
    g, common, gc = read_bundle(golden, TOP)
    c, other, cc = read_bundle(clean, CLEAN_TOP)
    mismatches = [k for k in common if common[k] is None or common[k] != other[k]]
    if mismatches:
        raise ValueError("Incompatible evidence: " + ", ".join(mismatches))
    delta = {k: round(c[k] - g[k], 6) for k in (
        "cells", "combinational", "sequential", "cell_area_um2", "setup_slack_ps",
        "tns_ps", "violating_paths", "latency_min_cycles", "latency_max_cycles", "latency_mean_cycles")}
    for key in ("cell_area_um2", "cells", "latency_mean_cycles"):
        delta[key + "_pct"] = round(100 * delta[key] / g[key], 6)
    delta["blocks_with_latency_change"] = sum(a != b for a, b in zip(gc, cc))
    data = {
        "scope": "Pre-layout cell area and setup estimates. Functional GLS without SDF.",
        "conditions": common, "golden": g, "clean": c, "clean_minus_golden": delta,
        "sources": {str(d): sha256(d / "SHA256SUMS") for d in (golden, clean)},
    }
    publish = dest is None
    if publish:
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        dest = Path(tempfile.mkdtemp(prefix="pair.", dir=ARCHIVE))
    else:
        dest.mkdir()
    save_json(dest / "comparison.json", data)
    with (dest / "comparison.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["metric", "golden", "clean", "clean_minus_golden", "change_pct"])
        for k in delta:
            if k in g:
                writer.writerow([k, g[k], c[k], delta[k], delta.get(k + "_pct")])
    with (dest / "latency.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["block", "golden_cycles", "clean_cycles", "delta_cycles"])
        for i, (a, b) in enumerate(zip(gc, cc), 1):
            writer.writerow([i, a, b, b - a])
    names = ["comparison.json", "comparison.csv", "latency.csv"]
    (dest / "SHA256SUMS").write_text("".join(f"{sha256(dest / f)}  {f}\n" for f in names))
    flow.check_sums(dest, names)
    if publish:
        flow.point_to(dest, ARCHIVE / "last_run.txt")
    print(f"GOLDEN_EVIDENCE={golden}\nCLEAN_EVIDENCE={clean}\nCOMPARISON_DIR={dest}")
    print((dest / "comparison.csv").read_text().strip())
    print("Changed latency blocks:", delta["blocks_with_latency_change"])
    print("[PASS] Verified both GLS bundles and comparison checksums")
    return data


def main():
    os.chdir(ROOT)
    if os.environ.get("CASE", "clean").lower() != "clean":
        raise ValueError("Comparison requires CASE=clean")
    if sys.argv[1:] == ["--simulate"]:
        # Pin both directories before starting. Never resolve a moving pointer mid-run.
        gr = selected("GOLDEN_RUN", flow.genus.RUNS / "last_run.txt")
        cr = selected("CLEAN_RUN", flow.genus.RUNS.with_name("clean") / "last_run.txt")
        # The first lab synthesis predated netlist hashes. Require its archived GLS link.
        meta, files = flow.check_genus(gr)
        if "outputs_sha256" not in meta:
            previous = selected("GOLDEN_EVIDENCE", flow.ARCHIVE / "last_run.txt")
            check_inventory(previous, TOP)
            _, _, ref = flow.validate_gls(previous / "gls", previous / "genus", TOP)
            if files != ref["genus_sha256"]:
                raise ValueError("Original Golden Genus run does not match prior GLS evidence")
            print("Original Golden inputs match", previous)
        clean = flow.archive(flow.simulate(cr, CLEAN_TOP), top=CLEAN_TOP)
        golden = flow.archive(flow.simulate(gr))
    elif not sys.argv[1:]:
        golden = selected("GOLDEN_EVIDENCE", flow.ARCHIVE / "last_run.txt")
        clean = selected("CLEAN_EVIDENCE", flow.CLEAN_ARCHIVE / "last_run.txt")
    else:
        raise ValueError("Use make compare-asic or make asic-compare")
    compare(golden, clean)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        sys.exit(f"[FAIL] {error}")
