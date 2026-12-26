#!/usr/bin/env python3
"""Area-only leave-one-out experiments against a verified step-9 ASIC pair."""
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
from genus_golden import ROOT, CLEAN_TOP, sha256

BASE = pair.ARCHIVE.with_name("ablation")
MONITORS = ("klg", "orc", "red", "rcm", "fic")
FILELIST = g.CONFIG / "clean.f"
TCL = g.CONFIG / "genus_golden.tcl"
WRAPPER = g.INCLUDE / "aegis_aes_top.v"
TRIAL = "aegis_area_trial"
PASS = "[PASS] Area trial: 50 external results, control probe OK, security pins quiet"


def replace_once(text, before, after):
    if text.count(before) != 1:
        raise ValueError("Unexpected template: " + before)
    return text.replace(before, after)


def trial_sources(omit):
    """Construct temporary measurement inputs only. Never edit production files."""
    if omit not in MONITORS:
        raise ValueError("Expected exactly one named monitor")
    top = replace_once(WRAPPER.read_text(), "module " + CLEAN_TOP, "module " + TRIAL)
    tb = replace_once((ROOT / gls.TB).read_text(), CLEAN_TOP + " dut", TRIAL + " dut")
    tb = replace_once(tb, gls.CLEAN_PASS.replace("50", "%0d"), PASS.replace("50", "%0d"))
    if omit == "orc":
        # Existing no-reference KLG configuration, including its fallback logic.
        top = replace_once(top, "parameter EN_ORC = 1", "parameter EN_ORC = 0")
    else:
        # Charge the trial for the registered, one-cycle transaction signal.
        # Constant valid would distort the output cone and the latency measurement.
        substitute = {
            "klg": """reg trial_result_pulse;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) trial_result_pulse <= 1'b0;
    else trial_result_pulse <= core_result_new;
  assign klg_verdict_valid = trial_result_pulse;
  assign klg_verdict_block = 1'b0;
  assign klg_alarm = 1'b0;""",
            "fic": "assign fic_alarm = 1'b0;",
            "rcm": "assign rcm_alarm = 1'b0;",
            "red": "assign red_warning = 1'b0;",
        }
        # Match one instance only. Reject changes in the wrapper's structure.
        pattern = rf"(?m)^  {omit}_\w+\s+(?:#\([^;]*?\)\s+)?u_{omit}\s*\([^;]*?\);"
        top, count = re.subn(pattern, "  " + substitute[omit], top)
        if count != 1:
            raise ValueError("Unexpected instance count for " + omit)
        if omit == "red":
            tb = replace_once(tb, "red_probe = 1;", "red_probe = 0;")
            tb = replace_once(tb, "!== {1'b1, 8'h08}", "!== 9'd0")
            tb = replace_once(tb, "Missing RED-only warning", "Unexpected warning")
    # Same synthesis commands as Clean. Exclude the intentionally absent instance
    # from the elaboration checklist. Constant status pins have no timing path.
    tcl = replace_once(TCL.read_text(), 'eq "aegis_aes_top"', 'eq "' + TRIAL + '"')
    tcl = replace_once(tcl, " u_" + omit + " ", " ")
    start = tcl.index("    if {$clean}", tcl.index("write_sdc"))
    end = tcl.index("} detail]}", start)
    return top, tb, tcl[:start] + tcl[end:]


def hierarchy(text, omit):
    names = {name.strip().split("/")[-1].split(".")[-1] for name in text.splitlines()}
    tracked = {"u_core", "u_tru"} | {"u_" + m for m in MONITORS}
    if names & tracked != tracked - {"u_" + omit}:
        raise ValueError("Incorrect monitor set in elaborated.rpt for " + omit)


def row(label, q, full, golden):
    area = q["cell_area_um2"]
    if q["area_check"] != "MATCH" or not area or area <= 0:
        raise ValueError("Missing LEF area validation")
    delta = full - area
    return dict(omitted=label, cell_area_um2=area, saved_um2=round(delta, 3),
                saved_pct_clean=round(100 * delta / full, 5),
                overhead_pct_golden=round(100 * (area / golden - 1), 5),
                **{k: q[k] for k in ("cells", "sequential", "combinational", "setup_slack_ps",
                                      "tns_ps", "violating_paths")})


def require(ok, message):
    if not ok:
        raise ValueError(message)


def baseline():
    folder = gls.selected("COMPARISON_DIR", pair.ARCHIVE / "last_run.txt")
    gls.check_sums(folder, ["comparison.json", "comparison.csv", "latency.csv"])
    data = json.loads((folder / "comparison.json").read_text())
    require(len(data["sources"]) == 2, "Expected two step-9 inputs")
    clean = None
    for path, digest in data["sources"].items():
        source = Path(path).resolve(strict=True)
        label = source.parent.name
        require(label in ("golden", "clean") and source.parent.parent == BASE.parent,
                "Unexpected bundle path")
        require(sha256(source / "SHA256SUMS") == digest, "Baseline manifest changed")
        top = CLEAN_TOP if label == "clean" else g.TOP
        metrics, cond, cycles = pair.read_bundle(source, top)
        require(data[label] == metrics and cond == data["conditions"], "Evidence mismatch")
        if label == "clean":
            clean = source
            expected = cycles
    require(clean is not None and {Path(p).parent.name for p in data["sources"]} == {"golden", "clean"},
            "Need distinct Golden and Clean evidence")
    require(data["conditions"]["period_ns"] == 10 and data["conditions"]["corner"] == "typical",
            "Step 10 uses the typical 10 ns pair")
    summary = json.loads((clean / "genus/summary.json").read_text())
    src = [ROOT / p for p in FILELIST.read_text().splitlines() if p]
    g.check_clean_sources(src)
    require(src[-1] == WRAPPER, "Expected Clean wrapper last")
    inputs = src + [FILELIST, TCL, g.CONFIG / "golden.sdc.in", g.INCLUDE / "aegis_defs.vh"]
    require(gls.hashes(ROOT, [p.relative_to(ROOT) for p in inputs]) == summary["inputs_sha256"],
            "Clean RTL, filelist or constraints changed")
    require(gls.hashes(ROOT, [gls.TB, *gls.VECTORS]) == cond["verification_sha256"],
            "Testbench or vectors changed")
    hierarchy((clean / "genus/elaborated.rpt").read_text(), "none")
    return folder, data, expected, clean / "genus/input.sdc", src[:-1]


def tools(cond):
    kit = Path(os.environ.get("GPDK") or g.DEFAULT_KIT).expanduser().resolve()
    lib = kit / "timing/typical.lib"
    lef = kit / "gsclib045.lef"
    model = Path(os.environ.get("CELL_MODEL") or gls.DEFAULT_MODEL).expanduser().resolve()
    for name, path in (("lib", lib), ("lef", lef), ("model", model)):
        require(sha256(path) == cond[name + "_sha256"], name + " hash differs from step 9")
    for name in ("genus", "iverilog", "vvp"):
        require(shutil.which(name), "Missing " + name)
    for name in ("iverilog", "vvp"):
        version = subprocess.check_output([name, "-V"], stderr=subprocess.STDOUT, text=True)
        require(version.splitlines()[0] == cond["versions"][name], "Changed " + name)
    return lib, lef, model


def seal(directory, names):
    content = "".join(f"{sha256(directory / f)}  {f}\n" for f in names)
    (directory / "SHA256SUMS").write_text(content)
    gls.check_sums(directory, names)


def measure(run, name, sources, sdc, kit, sizes, cond, expected):
    lib, lef, model = kit
    run.mkdir(mode=0o700)
    top, tb, tcl = trial_sources(name)
    (run / "trial.v").write_text(top)
    (run / "bench.sv").write_text(tb)
    (run / "flow.tcl").write_text(tcl)
    (run / "sources.list").write_text("".join(f"{p}\n" for p in [*sources, run / "trial.v"]))
    shutil.copyfile(sdc, run / "input.sdc")
    require(sha256(run / "input.sdc") == cond["sdc_sha256"], "SDC mismatch")
    inputs = ["trial.v", "bench.sv", "flow.tcl", "input.sdc", "sources.list"]
    before = gls.hashes(run, inputs)
    commands = []
    logs = []

    def launch(cmd, log, cwd, timeout):
        commands.append([str(x) for x in cmd])
        logs.append(log)
        with (run / log).open("w") as out:
            res = subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, env=env,
                                 stdout=out, stderr=subprocess.STDOUT, timeout=timeout)
        require(res.returncode == 0, f"{cmd[0]} exited {res.returncode}, inspect {run / log}")

    with tempfile.TemporaryDirectory(dir=run) as scratch:
        env = dict(os.environ, AEGIS_LIB=str(lib), AEGIS_LEF=str(lef),
                   AEGIS_TOP=TRIAL, AEGIS_INCLUDE=str(g.INCLUDE), TMPDIR=scratch)
        binary = str(Path(scratch) / "test.vvp")

        def simulate(stage, files):
            launch(["iverilog", "-g2012", "-gno-specify", "-Ttyp", "-DAEGIS_CLEAN",
                    "-s", "tb_aes128_golden_top", "-I", g.INCLUDE if stage == "rtl" else model.parent,
                    "-o", binary, *files, run / "bench.sv"], stage + "_compile.log", ROOT, 300)
            launch(["vvp", binary], stage + ".log", ROOT, 300)
            cycles = gls.check_pass(run / (stage + ".log"), marker=PASS)
            require(cycles == expected, "Latency differs from Clean at " + stage)
            return cycles

        rtl = simulate("rtl", [*sources, run / "trial.v"])
        print(f"{name}: RTL PASS, starting Genus", flush=True)
        start = time.monotonic()
        launch(["genus", "-no_gui", "-batch", "-files", run / "flow.tcl"],
               "synthesis.log", run, 2700)
        seconds = round(time.monotonic() - start, 2)
        hierarchy((run / "elaborated.rpt").read_text(), name)
        parsed = g.validate(run, sizes, TRIAL)
        qos = g.qor_metrics(run, dict(parsed, top=TRIAL, corner="typical", period_ns=10,
                                    liberty=g.kit_info(lib)))
        require(qos["area_check"] == "MATCH" and qos["genus"] == cond["genus"],
                "LEF mismatch or different Genus version")
        netlist = run / (TRIAL + ".v")
        digest = sha256(netlist)
        mapped = simulate("gls", [model, netlist])
        require(digest == sha256(netlist) and before == gls.hashes(run, inputs), "Inputs changed")
    rec = dict(omitted=name, inputs=before, commands=commands, netlist_sha256=digest,
               genus_seconds=seconds, rtl_latency_cycles=rtl, gls_latency_cycles=mapped,
               checked_results=50, gls_mode="functional_no_sdf", qor=qos)
    gls.save_json(run / "result.json", rec)
    files = inputs + logs + g.reports(TRIAL) + ["elaborated.rpt", "result.json"]
    seal(run, files)
    return qos, files


def run(check_only):
    os.chdir(ROOT)
    require(os.environ.get("CASE", "clean").lower() == "clean", "Expected CASE=clean")
    require(g.git("status", "--porcelain") == "", "Need a clean checkout")
    commit = g.git("rev-parse", "HEAD")
    folder, data, latency, sdc, sources = baseline()
    cond = data["conditions"]
    kit = tools(cond)
    sizes = g.lef_sizes(kit[1])
    require(sizes and commit, "Missing LEF sizes or Git metadata")
    for name in MONITORS:
        trial_sources(name)
    print("PREFLIGHT OK", folder, commit[:12], flush=True)
    if check_only:
        return
    import fcntl
    os.umask(0o077)
    BASE.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(BASE.resolve() == BASE, "Refusing redirected output path")
    with (BASE / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        dest = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d_%H%M%S_"), dir=BASE))
        gls.point_to(dest, BASE / "last_attempt.txt")
        print("STUDY_DIR=" + str(dest), flush=True)
        record = dict(status="RUNNING", git_commit=commit, started_utc=datetime.now(timezone.utc).isoformat(),
                      reference=str(folder), reference_sha256=sha256(folder / "SHA256SUMS"),
                      conditions=cond, variants=list(MONITORS),
                      scope="Full minus leave-one-out cell area, pre-layout. Effects are not additive.",
                      completed=[])
        gls.save_json(dest / "study.json", record)
        shutil.copyfile(folder / "comparison.json", dest / "reference.json")
        full = data["clean"]["cell_area_um2"]
        golden = data["golden"]["cell_area_um2"]
        rows = [row("none", data["clean"], full, golden)]
        inventory = ["reference.json", "study.json", "ablation.csv"]
        runs = {}
        try:
            for name in MONITORS:
                require(shutil.disk_usage(dest).free > 2 * 1024**3, "Less than 2 GiB free")
                require(g.git("rev-parse", "HEAD") == commit and g.git("status", "--porcelain") == "",
                        "Checkout changed")
                start = time.strftime("%H:%M:%S")
                print(start, "OMIT", name, flush=True)
                q, files = measure(dest / name, name, sources, sdc, kit, sizes, cond, latency)
                require(baseline()[0] == folder and tools(cond) == kit and
                        sha256(folder / "SHA256SUMS") == record["reference_sha256"] and
                        g.git("rev-parse", "HEAD") == commit and g.git("status", "--porcelain") == "",
                        "Reference or checkout changed during study")
                saved = row(name, q, full, golden)
                rows.append(saved)
                record["completed"].append(name)
                gls.save_json(dest / "study.json", record)
                runs[name] = files
                inventory.extend(name + "/" + f for f in files + ["SHA256SUMS"])
                print(f"{name}: GLS 50/50, saved {saved['saved_um2']} um2", flush=True)
            with (dest / "ablation.csv").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            for name, names in runs.items():
                gls.check_sums(dest / name, names)
            record.update(status="COMPLETE", finished_utc=datetime.now(timezone.utc).isoformat())
            gls.save_json(dest / "study.json", record)
            seal(dest, inventory)
        except (Exception, KeyboardInterrupt) as exc:
            record.update(status="INCOMPLETE", error=str(exc), failed_at=name)
            gls.save_json(dest / "study.json", record)
            raise
        gls.point_to(dest, BASE / "last_run.txt")
        print("omit   area_um2  saved_um2  saved_%  cells   seq    comb   slack_ps  paths")
        for r in rows:
            print("{omitted:5} {cell_area_um2:9.3f} {saved_um2:10.3f} {saved_pct_clean:8.4f} "
                  "{cells:6} {sequential:5} {combinational:7} {setup_slack_ps:9.1f} "
                  "{violating_paths:5}".format(**r))
        print("[PASS] 5 RTL + 5 GLS runs, 50 results each, matching latency. SHA256 OK.")
        print("STUDY_DIR=" + str(dest))


if __name__ == "__main__":
    try:
        require(sys.argv[1:] in ([], ["--check"]), "Use make ablation-check or make ablation")
        run("--check" in sys.argv)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        sys.exit(f"[FAIL] {error}")
