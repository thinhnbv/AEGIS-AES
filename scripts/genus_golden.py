#!/usr/bin/env python3
"""Genus synthesis for golden AES-128 and AEGIS-AES clean using GPDK045."""
import argparse
import hashlib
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

from golden import ROOT, check_sources

CONFIG = ROOT / "backend/cadence"
RUNS = ROOT / "build/cadence/genus/golden"
DEFAULT_KIT = (Path.home() / "cadence/installs/DDI251/INNOVUS251/share"
               / "FoundationFlows/EXAMPLES/INNOVUS/DESIGN/GPDK/LIBS/GPDK045")
TOP = "aes128_golden_top"
CLEAN_TOP = "aegis_aes_top"
INCLUDE = ROOT / "rtl/aegis"
STATUS = {"sec_alarm": "sec_alarm.rpt", "sec_warning": "sec_warning.rpt",
          **{f"sec_status[{i}]": f"sec_status_{i}.rpt" for i in range(5)}}


def reports(top):
    return ["area.rpt", "gates.rpt", "timing.rpt", "qor.rpt", top + ".v", top + ".sdc"]


def outputs(top):
    files = reports(top) + ["input.sdc", "sources.list", "synthesis.log"]
    if top == CLEAN_TOP:
        files.append("elaborated.rpt")
        files.extend(STATUS.values())
    return files


OUTPUTS = outputs(TOP)  # Golden evidence includes the original set of files.


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(*args):
    if not shutil.which("git"):
        return None
    p = subprocess.run(["git", *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       text=True, check=False)
    return p.stdout.strip() if p.returncode == 0 else None


def kit_info(lib):
    text = lib.read_text(errors="replace")
    props = {}
    for key in ("time_unit", "nom_voltage", "nom_temperature", "nom_process"):
        match = re.search(r"^\s*" + key + r"\s*:\s*([^;]+);", text, re.M)
        props[key] = match.group(1).strip().strip('"') if match else None
    props["cell_groups"] = len(re.findall(r"^\s*cell\s*\(", text, re.M))
    props["positive_area_entries"] = sum(
        float(x) > 0 for x in re.findall(r'^\s*area\s*:\s*"?([0-9.eE+-]+)"?\s*;', text, re.M)
    )
    if not props["cell_groups"]:
        raise ValueError("No Liberty cell groups detected in " + str(lib))
    return props


def lef_sizes(lef):
    """Widths and heights of LEF macro boundaries, in microns."""
    sizes = {}
    cell = None
    for line in lef.read_text(errors="replace").splitlines():
        fields = line.split()
        if fields[:1] == ["MACRO"] and len(fields) == 2:
            cell = fields[1]
        elif cell and fields[:1] == ["SIZE"] and len(fields) >= 4 and fields[2] == "BY":
            sizes[cell] = float(fields[1]) * float(fields[3].rstrip(";"))
            cell = None
        elif cell and fields == ["END", cell]:
            cell = None
    return sizes


def area_summary(gates, sizes):
    # Genus 25 report_gates: use only the first table, ending at "total".
    # Skip the estimate unless every instance has a matching LEF size.
    result = {"cell_count": None, "genus_area_library_units": None,
              "area_status": "REVIEW_FORMAT", "lef_footprint_um2": None}
    if not re.search(r"Gate\s+Instances\s+Area\s+Library", gates):
        return result
    table = re.split(r"Gate\s+Instances\s+Area\s+Library", gates, maxsplit=1)[1]
    count, footprint, complete = 0, 0.0, True
    for row in table.splitlines():
        f = row.split()
        if len(f) < 3 or not f[1].replace(",", "").isdigit():
            continue
        n = int(f[1].replace(",", ""))
        if f[0].lower() == "total":
            if n <= 0:
                raise ValueError("Genus reported no mapped cells")
            result["cell_count"] = n
            try:
                area = float(f[2].replace(",", ""))
            except ValueError:
                area = None
            if area is not None and math.isfinite(area):
                result["genus_area_library_units"] = area
                result["area_status"] = "REPORTED" if area > 0 else "REVIEW_ZERO"
            if count == n and complete and footprint > 0:
                result["lef_footprint_um2"] = round(footprint, 6)
            return result
        count += n
        if sizes.get(f[0], 0) <= 0:
            complete = False
        else:
            footprint += n * sizes[f[0]]
    return result


def qor_metrics(run, meta):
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

    if row(r"Module:\s+(\S+)")[0] != meta["top"] or not re.search(r"\bps\b", timing):
        raise ValueError("Expected matching QoR and Genus timing in ps")
    period = number("clk")
    if not math.isclose(period, meta["period_ns"] * 1000, abs_tol=0.1):
        raise ValueError("Clock period mismatch between QoR and Genus inputs")
    slack, tns, paths = row(r"clk[ \t]+(\S+)[ \t]+(\S+)[ \t]+([\d,]+)")
    if not all(math.isfinite(float(v)) for v in (slack, tns)):
        raise ValueError("Invalid QoR timing")
    counts = [number(kind + " Instance Count") for kind in ("Leaf", "Sequential", "Combinational")]
    total, seq, comb = counts
    if (total != meta["cell_count"] or total != seq + comb
            or not all(n >= 0 and n.is_integer() for n in counts)):
        raise ValueError("Inconsistent cell counts")
    area = number("Cell Area")
    if meta["genus_area_library_units"] is None or not math.isclose(
            area, meta["genus_area_library_units"], abs_tol=0.001):
        raise ValueError("Inconsistent cell area")
    footprint = meta["lef_footprint_um2"]
    area_ok = (area > 0 and footprint and math.isclose(area, footprint, abs_tol=0.001)
               and row(r"Area mode:\s+(.+?)")[0] == "physical library")
    return {
        "top": meta["top"], "corner": meta["corner"], "period_ns": meta["period_ns"],
        "target_mhz": 1000 / meta["period_ns"], "genus_run": run.name,
        "voltage_v": meta["liberty"]["nom_voltage"], "temperature_c": meta["liberty"]["nom_temperature"],
        "cells": int(total), "sequential": int(seq), "combinational": int(comb),
        "cell_area_um2": area if area_ok else None, "area_check": "MATCH" if area_ok else "REVIEW",
        "lef_footprint_um2": footprint, "net_area_estimate": number("Net Area"),
        "total_area_estimate": number(r"Total Area \(Cell\+Physical\+Net\)"),
        "setup_slack_ps": float(slack), "tns_ps": float(tns), "violating_paths": int(paths.replace(",", "")),
        "genus": row(r"Generated by:\s+(.+?)")[0],
    }


def validate(run, sizes, top=TOP):
    log = (run / "synthesis.log").read_text(errors="replace")
    if "AEGIS_GENUS_COMPLETE" not in log.splitlines():
        raise ValueError("Missing final Tcl marker")
    if re.search(r"^\s*(?:Error|Fatal)\s*:|^\s*\*\*(?:ERROR|FATAL)\b", log, re.M | re.I):
        raise ValueError("Genus reported an error. Inspect synthesis.log")
    for name in reports(top):
        if not (run / name).is_file() or not (run / name).stat().st_size:
            raise ValueError("Missing or empty " + name)
    netlist = (run / (top + ".v")).read_text(errors="replace")
    if not re.search(r"\bmodule\s+" + top + r"\b", netlist):
        raise ValueError("Mapped netlist is missing " + top)
    if not re.search(r"(?m)^\s*create_clock\b", (run / (top + ".sdc")).read_text()):
        raise ValueError("No create_clock in exported SDC")
    result = area_summary((run / "gates.rpt").read_text(errors="replace"), sizes)
    timing = (run / "timing.rpt").read_text(errors="replace")
    result["timing_status"] = ("REVIEW_SLACK" if re.search(r"\bslack\b", timing, re.I)
                               else "REVIEW_NO_SLACK")
    if top == CLEAN_TOP:
        for name in ("sec_alarm", "sec_warning", "sec_status"):
            if not re.search(r"\b" + name + r"\b", netlist):
                raise ValueError("Missing security port " + name)
        # An output path is structural evidence only. It cannot prove monitor behavior.
        paths = {}
        for pin, name in STATUS.items():
            report = (run / name).read_text(errors="replace")
            endpoint = re.search(r"(?im)^\s*Endpoint:.*" + re.escape(pin), report)
            paths[pin] = "PATH" if endpoint and re.search(r"(?i)\bslack\b", report) else "REVIEW"
        result["security_outputs"] = paths
    return result


def check_clean_sources(sources):
    support = ROOT / "rtl/aes_golden"
    for p in sources:
        if p.resolve() != p or p.suffix != ".v" or p.parent not in (INCLUDE, support):
            raise ValueError("Unexpected clean RTL source: " + str(p))
    if len(set(sources)) != len(sources):
        raise ValueError("Duplicate clean RTL source")
    for name, param, value in (("aegis_aes_top.v", "EN_ORC", 1),
                               ("aes_encipher_block.v", "ENABLE_T03", 0)):
        path = INCLUDE / name
        pattern = rf"(?m)^\s*parameter\s+(?:integer\s+)?{param}\s*=\s*{value}\b"
        if path not in sources or not re.search(pattern, path.read_text()):
            raise ValueError(f"Clean design requires {param}={value} in {name}")


def synthesize(argv=None, *, runs=None, timeout=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", help="Preflight only, no license checkout")
    cli.add_argument("--corner", choices=("typical", "slow", "fast"), default="typical")
    cli.add_argument("--period-ns", type=float, default=10.0)
    cli.add_argument("--no-lef", action="store_true", help="Run Liberty-only for diagnosis")
    cli.add_argument("--clean", action="store_true", help="AEGIS clean with all monitors enabled")
    opts = cli.parse_args(argv)
    if opts.clean and os.environ.get("CASE", "clean").lower() != "clean":
        cli.error("AEGIS synthesis requires CASE=clean")
    top = CLEAN_TOP if opts.clean else TOP
    if runs is None:
        runs = RUNS.with_name("clean") if opts.clean else RUNS
    filelist = CONFIG / ("clean.f" if opts.clean else "golden.f")
    if not math.isfinite(opts.period_ns) or opts.period_ns <= 0:
        cli.error("--period-ns must be a positive finite number")
    if sys.version_info < (3, 9):
        cli.error("Run with Python 3.9 or newer")

    kit = Path(os.environ.get("GPDK") or DEFAULT_KIT).expanduser().resolve()
    genus = shutil.which("genus")
    if not genus:
        raise ValueError("genus missing from PATH. Load the lab environment first")
    genus = os.path.abspath(genus)
    os.chdir(ROOT)
    check_sources()
    lib = kit / "timing" / (opts.corner + ".lib")
    lef = None if opts.no_lef else kit / "gsclib045.lef"
    info = kit_info(lib)
    sizes = lef_sizes(lef) if lef else {}
    if lef and not sizes:
        raise ValueError("No MACRO sizes in " + str(lef))
    sources = [ROOT / s for s in filelist.read_text().splitlines() if s]
    inputs = sources + [filelist, CONFIG / "golden.sdc.in", CONFIG / "genus_golden.tcl"]
    if opts.clean:
        check_clean_sources(sources)
        inputs.append(INCLUDE / "aegis_defs.vh")
        print("Clean configuration: EN_ORC=1, ENABLE_T03=0")
    hashes = {str(p.relative_to(ROOT)): sha256(p) for p in inputs}
    print("Genus:", genus, "\nLiberty:", lib, "\nLEF:", lef, "\nKit:", info)
    print(f"Top: {top}, {len(sources)} sources, {len(sizes)} LEF sizes, period {opts.period_ns} ns")
    if not info["positive_area_entries"]:
        print("WARNING: no positive Liberty area found. Check Genus and LEF results separately.")
    if opts.check:
        print("PREFLIGHT OK (no tool launched)")
        return

    runs.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d_%H%M%S_") + opts.corner + "_",
                                dir=runs))
    # Publish a pointer without rewriting any earlier report, even on a failed run.
    pointer = run / "run_path.txt"
    pointer.write_text(str(run) + "\n")
    pointer.replace(runs / "last_run.txt")
    print("RUN_DIR=" + str(run), flush=True)
    (run / "sources.list").write_text("".join(str(p) + "\n" for p in sources))
    sdc = (CONFIG / "golden.sdc.in").read_text().replace("@PERIOD@", f"{opts.period_ns:.9g}")
    (run / "input.sdc").write_text(sdc.replace("@IO@", f"{opts.period_ns / 5:.9g}"))
    cmd = [genus, "-no_gui", "-batch", "-files", str(CONFIG / "genus_golden.tcl")]
    dirty = git("status", "--porcelain")
    result = {"status": "FAILED", "top": top, "git_commit": git("rev-parse", "HEAD"),
              "dirty": bool(dirty) if dirty is not None else None, "argv": cmd,
              "corner": opts.corner, "period_ns": opts.period_ns, "liberty": info,
              "lib_sha256": sha256(lib), "lef_sha256": sha256(lef) if lef else None,
              "inputs_sha256": hashes, "sdc_sha256": sha256(run / "input.sdc")}
    env = dict(os.environ, AEGIS_LIB=str(lib), AEGIS_LEF=str(lef) if lef else "",
               AEGIS_TOP=top, AEGIS_INCLUDE=str(INCLUDE))
    start = time.monotonic()
    try:
        with (run / "synthesis.log").open("w") as log:
            rc = subprocess.run(cmd, cwd=run, stdout=log, stderr=subprocess.STDOUT,
                                env=env, stdin=subprocess.DEVNULL, check=False, timeout=timeout).returncode
        result["returncode"] = rc
        if rc:
            raise ValueError(f"Genus exit code {rc}")
        result.update(validate(run, sizes, top))
        if opts.clean:
            result["qor"] = qor_metrics(run, result)
        result["outputs_sha256"] = {name: sha256(run / name) for name in outputs(top)}
        result["status"] = "RUN_COMPLETE"
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        result["error"] = str(error)
        raise ValueError(f"{error}. See {run / 'synthesis.log'}") from error
    finally:
        result["seconds"] = round(time.monotonic() - start, 2)
        (run / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    for field in ("status", "cell_count", "genus_area_library_units", "area_status",
                  "lef_footprint_um2", "timing_status"):
        print(f"{field}={result[field]}")
    if opts.clean:
        sums = {**result["outputs_sha256"], "summary.json": sha256(run / "summary.json")}
        (run / "SHA256SUMS").write_text("".join(f"{digest}  {name}\n" for name, digest in sums.items()))
        print("qor=" + json.dumps(result["qor"]))
        print("security_outputs=" + json.dumps(result["security_outputs"]))
    if result["area_status"] != "REPORTED":
        print("WARNING: area needs review. Do not use it for overhead.")
    print("Review timing.rpt and qor.rpt before drawing timing conclusions.")
    return run


def main():
    synthesize()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        sys.exit(f"[FAIL] {error}")
