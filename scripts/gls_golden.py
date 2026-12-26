#!/usr/bin/env python3
"""Run functional Icarus GLS on the mapped top and preserve a lab-only evidence bundle."""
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

import genus_golden as genus
from genus_golden import ROOT, TOP, CLEAN_TOP, git, sha256

GLS = ROOT / "build/gls"
ARCHIVE = ROOT.parent / "AEGIS-AES-evidence/golden"
DEFAULT_MODEL = (Path.home() / "cadence/installs/DDI251/JSTUDIO251/share/studio/RAK"
                 / "Joules_RTL_Power/RAK/Basic_Features/DATA/libraries/verilog/typical.v")
TB = Path("verif/tb/tb_aes128_golden_top.sv")
VECTORS = [Path("verif/vectors") / (name + ".txt") for name in
           ("fips197_appb", "fips197_appc", "nist_kat", "nist_mct")]
LOGS = ["compile.log", "simulation.log"]
PASS = "[PASS] AES-128 baseline: 50 external results"
CLEAN_PASS = "[PASS] AEGIS clean: 50 external results, RED reset OK, security pins quiet"
CLEAN_GLS = GLS / "clean"
CLEAN_ARCHIVE = ARCHIVE.with_name("clean")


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


def check_sums(folder, names):
    # Only read files we expect. Never follow arbitrary paths from a checksum list.
    lines = (folder / "SHA256SUMS").read_text().splitlines()
    expected = [f"{sha256(folder / name)}  {name}" for name in names]
    if sorted(lines) != sorted(expected):
        raise ValueError(f"Checksum mismatch or incomplete inventory in {folder}")


def check_genus(run, top=TOP):
    meta = json.loads((run / "summary.json").read_text())
    if meta["top"] != top or meta["status"] != "RUN_COMPLETE" or meta["returncode"] != 0:
        raise ValueError("Expected a successful Genus run for " + top)
    actual = hashes(run, genus.outputs(top))
    if actual["input.sdc"] != meta["sdc_sha256"]:
        raise ValueError("Input SDC changed")
    if "outputs_sha256" in meta and meta["outputs_sha256"] != actual:
        raise ValueError("Genus outputs changed since synthesis")
    gates = genus.validate(run, {}, top)
    for key in ("cell_count", "genus_area_library_units", "area_status"):
        if gates[key] != meta[key]:
            raise ValueError("Inconsistent gates.rpt and summary.json for " + key)
    actual["summary.json"] = sha256(run / "summary.json")
    if top == CLEAN_TOP:
        if not meta.get("outputs_sha256") or gates["security_outputs"] != meta["security_outputs"]:
            raise ValueError("Missing clean hashes or inconsistent security reports")
        check_sums(run, actual)
        actual["SHA256SUMS"] = sha256(run / "SHA256SUMS")
    return meta, actual


def check_pass(log, top=TOP, legacy=False, *, marker=None):
    text = log.read_text(errors="replace")
    if marker is None:
        marker = CLEAN_PASS if top == CLEAN_TOP else PASS
    if ([s for s in text.splitlines() if s.startswith("[PASS]")] != [marker]
            or re.search(r"^\s*(?:FATAL|ERROR):", text, re.M | re.I)):
        raise ValueError(f"Expected exactly one clean 50-result PASS in {log}")
    rows = [re.fullmatch(r"\[LATENCY\] block=(\d+) cycles=([1-9]\d*)", line)
            for line in text.splitlines() if line.startswith("[LATENCY]")]
    if legacy and not rows and top == TOP:
        return None  # Golden evidence before latency instrumentation, never used for deltas.
    if len(rows) != 50 or any(not m or int(m[1]) != i for i, m in enumerate(rows, 1)):
        raise ValueError(f"Expected latency for blocks 1..50 in order in {log}")
    return [int(m[2]) for m in rows]


def simulate(run, top=TOP, *, base=None, model=None):
    _, inputs = check_genus(run, top)
    clean = top == CLEAN_TOP
    if base is None:
        base = CLEAN_GLS if clean else GLS
    kind = "clean" if clean else "golden"
    model = Path(model or os.environ.get("CELL_MODEL") or DEFAULT_MODEL).expanduser().resolve(strict=True)
    compiler, runtime = shutil.which("iverilog"), shutil.which("vvp")
    if not compiler or not runtime:
        raise ValueError("Both iverilog and vvp must be on PATH")
    base.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=kind + ".", dir=base))
    point_to(out, base / "last_run.txt")
    print(f"GLS_DIR={out}", flush=True)
    binary = str(out / (kind + ".vvp"))
    commands = [[compiler, "-g2012", "-gno-specify", "-Ttyp", "-s", "tb_" + TOP,
                 *(["-DAEGIS_CLEAN"] if clean else []),
                 "-I", str(model.parent), "-o", binary, str(model), str(run / (top + ".v")), str(TB)],
                [runtime, binary]]
    dirty = git("status", "--porcelain")
    record = {
        "status": "FAILED", "top": top, "mode": "functional_no_sdf", "genus_dir": str(run),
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
        record["latency_cycles"] = check_pass(out / "simulation.log", top)
        if (sha256(model) != record["model_sha256"] or hashes(run, inputs) != inputs
                or hashes(ROOT, [TB, *VECTORS]) != record["verification_sha256"]):
            raise ValueError("GLS inputs changed during simulation")
        record["logs_sha256"] = hashes(out, LOGS)
        record["status"] = "PASS"
    finally:
        record["seconds"] = round(time.monotonic() - start, 3)
        save_json(out / "gls.json", record)
    print(CLEAN_PASS if clean else PASS, flush=True)
    return out


def metrics(run, meta, gls):
    cycles = gls.get("latency_cycles")
    return {
        **genus.qor_metrics(run, meta),
        **({"latency_min_cycles": min(cycles), "latency_max_cycles": max(cycles),
            "latency_mean_cycles": sum(cycles) / len(cycles)} if cycles else {}),
        **({"security_check": "RED_RESET_AND_50_QUIET"} if meta["top"] == CLEAN_TOP else {}),
        "genus_seconds": meta["seconds"],
        "genus_commit": meta["git_commit"], "genus_dirty": meta["dirty"],
        "netlist_hashed_at": "synthesis" if "outputs_sha256" in meta else "gls",
        "netlist_sha256": gls["genus_sha256"][meta["top"] + ".v"],
        "gls_commit": gls["git_commit"], "gls_dirty": gls["dirty"],
        "gls_started_utc": gls["started_utc"], "gls_mode": gls["mode"], "gls_status": gls["status"],
        "checked_results": 50, "iverilog": gls["versions"]["iverilog"], "gls_seconds": gls["seconds"],
        "model": gls["model"], "model_sha256": gls["model_sha256"],
    }


def validate_gls(out, run, top):
    gls = json.loads((out / "gls.json").read_text())
    legacy = "top" not in gls and "latency_cycles" not in gls and top == TOP
    if (gls["status"] != "PASS" or gls["returncodes"] != [0, 0]
            or gls.get("top", TOP) != top or gls["mode"] != "functional_no_sdf"):
        raise ValueError("GLS was not successful. See " + str(out))
    run = run or Path(gls["genus_dir"])
    meta, inputs = check_genus(run, top)
    if gls["genus_sha256"] != inputs or gls["logs_sha256"] != hashes(out, LOGS):
        raise ValueError("Genus files or GLS logs changed after simulation")
    if check_pass(out / "simulation.log", top, legacy) != gls.get("latency_cycles"):
        raise ValueError("Latency mismatch with simulation log")
    return run, meta, gls


def archive(out, original=None, top=TOP, *, dest=None):
    publish = dest is None
    archive_dir = (CLEAN_ARCHIVE if top == CLEAN_TOP else ARCHIVE) if publish else dest.parent
    manifest_hash = sha256(out / "gls.json")
    run, meta, gls = validate_gls(out, None, top)
    inputs = gls["genus_sha256"]
    data = metrics(run, meta, gls)
    files = {"genus": (run, inputs), "gls": (out, {**gls["logs_sha256"], "gls.json": manifest_hash})}
    if original:
        # Earlier hand-run logs have no netlist hash. Preserve them separately from the measured run.
        old = Path(original).resolve(strict=True)
        if old == out:
            raise ValueError("Expected separate original logs")
        files["manual_unverified"] = (old, hashes(old, LOGS))
        data["original_log_dir"] = old.name

    archive_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archive_dir) as tmp:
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
        check_sums(stage, [line.split("  ", 1)[1] for line in sums])
        if publish:
            dest = archive_dir / (time.strftime("%Y%m%d_%H%M%S_") + out.name + "_" + Path(tmp).name)
        stage.rename(dest)
    if publish:
        point_to(dest, archive_dir / "last_run.txt")
    print(f"EVIDENCE_DIR={dest}")
    print(json.dumps(data, indent=2), flush=True)
    return dest


def main():
    os.chdir(ROOT)
    action = sys.argv[1]
    if action.endswith("-clean") and os.environ.get("CASE", "clean").lower() != "clean":
        raise ValueError("Clean GLS requires CASE=clean")
    if action == "gls-golden":
        simulate(selected("RUN_DIR", genus.RUNS / "last_run.txt"))
    elif action == "report-golden":
        out = selected("GLS_DIR", GLS / "last_run.txt")
        print(f"GLS_DIR={out}")
        archive(out, os.environ.get("ORIGINAL_GLS"))
    elif action == "gls-clean":
        simulate(selected("RUN_DIR", genus.RUNS.with_name("clean") / "last_run.txt"), CLEAN_TOP)
    elif action == "report-clean":
        archive(selected("GLS_DIR", CLEAN_GLS / "last_run.txt"), top=CLEAN_TOP)
    elif action == "asic-golden":
        archive(simulate(genus.synthesize(sys.argv[2:])))
    else:
        raise ValueError("Unknown GLS action: " + action)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        sys.exit(f"[FAIL] {error}")
