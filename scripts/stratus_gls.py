#!/usr/bin/env python3
"""Step 12.3: replay the immutable step-11 mappings with STRATUS SVT models."""
import argparse
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import gls_golden as gls
import multicorner as mc
from genus_golden import ROOT, git, sha256

BASE = mc.BASE.with_name("stratus-gls")
KIT = Path.home() / "cadence/installs/STRATUS2502/share/stratus/techlibs/GPDK045"
LABELS = [f"{corner}/{design}" for corner in mc.PVT for design in mc.TOPS]


def inventory(folder):
    files = []
    for path in folder.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink: {path}")
        if path.is_file() and path != folder / "SHA256SUMS":
            files.append(path.relative_to(folder))
    return sorted(files)


def references(source):
    gls.check_sums(source, inventory(source))
    study = json.loads((source / "study.json").read_text())
    if study["status"] != "COMPLETE" or study["completed"] != LABELS:
        raise ValueError("Need the complete six-mapping step-11 study")
    pinned = study["inputs"]
    if pinned["verification_sha256"] != gls.hashes(ROOT, [gls.TB, *gls.VECTORS]):
        raise ValueError("Bench or vectors differ from step 11")
    common, refs = {}, {}
    for label in LABELS:
        corner, design = label.split("/")
        bundle = source / label
        if sha256(bundle / "SHA256SUMS") != study["manifests"][label]:
            raise ValueError("Changed step-11 bundle: " + label)
        mc.check_row(bundle, corner, design, study["git_commit"], pinned, common)
        refs[label] = json.loads((bundle / "gls/gls.json").read_text())
    return refs


def models():
    root = Path(os.environ.get("STRATUS_GPDK") or KIT).expanduser().resolve(strict=True)
    result = {}
    for speed in ("fast", "slow"):
        path = root / "gsclib045_svt/verilog" / (speed + "_vdd1v2_basicCells.v")
        if not path.is_file() or not path.stat().st_size:
            raise ValueError("Missing or empty model: " + str(path))
        result[speed] = dict(path=str(path.resolve()), sha256=sha256(path))
    return result


def compare(record, ref, model, commit):
    if (record["model_sha256"] != model["sha256"] or record["model"] != Path(model["path"]).name
            or record["git_commit"] != commit or record["dirty"] is not False):
        raise ValueError("Wrong model or checkout changed")
    for key in ("genus_sha256", "verification_sha256", "top", "mode"):
        if record[key] != ref[key]:
            raise ValueError("Mismatch with step 11: " + key)
    cycles = record["latency_cycles"]
    if len(cycles) != 50 or cycles != ref["latency_cycles"]:
        raise ValueError("Block latency differs from step 11")
    return cycles


def trial(source, target, model, top):
    # Save logs even on failure. The temporary Icarus binary stays out of the archive.
    target.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=target) as temp:
        work = Path(temp)
        try:
            gls.simulate(source / "genus", top, base=work, model=model["path"])
        finally:
            for name in [*gls.LOGS, "gls.json"]:
                for log in work.glob("*/" + name):
                    shutil.copyfile(log, target / name)
    _, _, record = gls.validate_gls(target, source / "genus", top)
    return record


def checkout():
    commit = git("rev-parse", "HEAD")
    if not commit or git("status", "--porcelain") != "":
        raise ValueError("Need a clean Git checkout")
    return commit


def study(dest, source, refs, inputs):
    rows = []
    state = dict(status="RUNNING", started_utc=datetime.now(timezone.utc).isoformat(),
                 scope="Functional GLS, no SDF. Same 50 results per trial. No timing or PPA.",
                 completed=[], **inputs)
    gls.save_json(dest / "study.json", state)
    try:
        for label in LABELS:
            corner, design = label.split("/")
            top = mc.TOPS[design]
            for speed, model in inputs["models"].items():
                name = label + "/" + speed
                print(f"[{len(rows)+1}/12] {name}", flush=True)
                state["current"] = name
                gls.save_json(dest / "study.json", state)
                record = trial(source / label, dest / name, model, top)
                cycles = compare(record, refs[label], model, inputs["git_commit"])
                rows.append(dict(mapping_corner=corner, design=design, model=speed,
                                 netlist_sha256=record["genus_sha256"][top + ".v"],
                                 model_sha256=record["model_sha256"], status="PASS",
                                 results=len(cycles), latency_matches=len(cycles),
                                 min_cycles=min(cycles), max_cycles=max(cycles),
                                 seconds=record["seconds"]))
                state["completed"].append(name)
                gls.save_json(dest / "study.json", state)
        if (len(rows) != 12 or checkout() != inputs["git_commit"] or models() != inputs["models"]
                or sha256(source / "SHA256SUMS") != inputs["source_sha256"]
                or references(source) != refs):
            raise ValueError("Incomplete run or inputs changed")
        with (dest / "results.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        del state["current"]
        state.update(status="COMPLETE", finished_utc=datetime.now(timezone.utc).isoformat(),
                     unique_netlist_model_pairs=len({(r["netlist_sha256"], r["model_sha256"])
                                                     for r in rows}))
        gls.save_json(dest / "study.json", state)
        files = inventory(dest)
        (dest / "SHA256SUMS").write_text("".join(f"{sha256(dest / f)}  {f}\n" for f in files))
        gls.check_sums(dest, files)
    except (Exception, KeyboardInterrupt) as exc:
        state.update(status="INCOMPLETE", error=str(exc))
        gls.save_json(dest / "study.json", state)
        raise
    gls.point_to(dest, BASE / "last_run.txt")
    print(f"COMPLETE: 12/12 PASS, 600/600 results and block latencies, {len(files)} hashes OK")
    print("Unique netlist/model hash pairs:", state["unique_netlist_model_pairs"])
    print("EVIDENCE_DIR=" + str(dest))


def main():
    import fcntl
    os.chdir(ROOT)
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if os.environ.get("CASE", "clean").lower() != "clean":
        raise ValueError("Expected CASE=clean")
    if not all(shutil.which(tool) for tool in ("iverilog", "vvp")):
        raise ValueError("Need iverilog and vvp on PATH")
    source = gls.selected("MULTICORNER_DIR", mc.BASE / "last_run.txt")
    inputs = dict(git_commit=checkout(), source=str(source), source_sha256=sha256(source / "SHA256SUMS"),
                  models=models())
    refs = references(source)
    # Both names can ship with byte-identical functional models. Keep both
    # paths auditable without counting repeats as independent coverage.
    inputs["unique_model_count"] = len({m["sha256"] for m in inputs["models"].values()})
    print("PREFLIGHT OK:", inputs["git_commit"], source)
    print("Distinct Verilog contents:", inputs["unique_model_count"], "for 2 model files")
    if args.check:
        return
    if BASE.resolve() != BASE or shutil.disk_usage(ROOT.parent).free < 1024**3:
        raise ValueError("Redirected evidence directory or less than 1 GiB free")
    BASE.mkdir(parents=True, exist_ok=True)
    with (BASE / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        dest = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d_%H%M%S_"), dir=BASE))
        os.environ["TMPDIR"] = str(dest)
        gls.point_to(dest, BASE / "last_attempt.txt")
        print("EVIDENCE_DIR=" + str(dest), flush=True)
        study(dest, source, refs, inputs)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        sys.exit(f"[FAIL] {exc}")
