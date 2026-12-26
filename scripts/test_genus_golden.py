"""Portable runner tests. Stubs cover Tcl plumbing only, never Cadence QoR."""
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import unittest

import genus_golden as flow
import monitor_ablation as study


GATES = """Gate    Instances     Area Library
-----------------------------------
ADDFX4           7     0.000 typical
ADDHX4           1     0.000 typical
DFFHQX1          9     0.000 typical
total           17     0.000

Type Instances Area Area %
sequential 9 0.000 0.0
"""


class LabRunnerTests(unittest.TestCase):
    def test_ablation_templates_and_hierarchy(self):
        for name in study.MONITORS:
            top, tb, tcl = study.trial_sources(name)
            self.assertIn("module aegis_area_trial", top)
            self.assertIn("aegis_area_trial dut", tb)
            self.assertIn("syn_generic\n    syn_map\n    syn_opt", tcl)
            self.assertNotIn("u_" + name + " ", tcl)
            modules = ["u_core", "u_tru"] + ["u_" + m for m in study.MONITORS if m != name]
            study.hierarchy("\n".join(modules).replace("u_orc", "gen_orc.u_orc"), name)
            with self.assertRaises(ValueError):
                study.hierarchy("\n".join(modules[1:]), name)
            with self.assertRaises(ValueError):
                study.hierarchy("\n".join(modules + ["u_" + name]), name)
        with self.assertRaises(ValueError):
            study.trial_sources("other")

    def test_ablation_signed_cost_and_checksum(self):
        metrics = dict(area_check="MATCH", cell_area_um2=110, cells=11, combinational=10,
                       sequential=1, setup_slack_ps=-5, tns_ps=-5, violating_paths=1)
        result = study.row("fic", metrics, 100, 50)
        self.assertEqual(result["saved_um2"], -10)
        self.assertEqual(result["overhead_pct_golden"], 120)
        with self.assertRaises(ValueError):
            study.row("fic", dict(metrics, area_check="REVIEW"), 100, 50)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a").write_text("original")
            study.seal(root, ["a"])
            (root / "a").write_text("tampered")
            with self.assertRaises(ValueError):
                study.gls.check_sums(root, ["a"])

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp") and os.name == "posix",
                         "Linux Icarus")
    def test_all_ablation_benches(self):
        sources = [flow.ROOT / p for p in study.FILELIST.read_text().splitlines()][:-1]
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for name in study.MONITORS:
                with self.subTest(omitted=name):
                    top, tb, _ = study.trial_sources(name)
                    (d / "trial.v").write_text(top)
                    (d / "bench.sv").write_text(tb)
                    subprocess.run(["iverilog", "-g2012", "-DAEGIS_CLEAN", "-I", flow.INCLUDE,
                                    "-s", "tb_aes128_golden_top", "-o", d / "rtl.vvp", *sources,
                                    d / "trial.v", d / "bench.sv"], cwd=flow.ROOT, check=True, timeout=60)
                    with (d / "rtl.log").open("w") as log:
                        subprocess.run(["vvp", d / "rtl.vvp"], cwd=flow.ROOT, stdout=log,
                                       stderr=subprocess.STDOUT, check=True, timeout=60)
                    self.assertEqual(study.gls.check_pass(d / "rtl.log", marker=study.PASS), [54] * 50)

    def test_zero_area_is_not_a_usable_measurement(self):
        sizes = {"ADDFX4": 2.0, "ADDHX4": 1.5, "DFFHQX1": 3.0}
        result = flow.area_summary(GATES, sizes)
        self.assertEqual(result["area_status"], "REVIEW_ZERO")
        self.assertEqual(result["cell_count"], 17)
        self.assertEqual(result["lef_footprint_um2"], 42.5)
        del sizes["ADDHX4"]
        self.assertIsNone(flow.area_summary(GATES, sizes)["lef_footprint_um2"])
        self.assertIsNone(flow.area_summary(GATES.replace("17 ", "18 "), sizes)["lef_footprint_um2"])
        self.assertIsNone(flow.area_summary("unknown format", sizes)["cell_count"])

    def test_clean_filelist(self):
        files = [flow.ROOT / s for s in (flow.CONFIG / "clean.f").read_text().splitlines()]
        flow.check_clean_sources(files)
        for bad in (files + [files[0]], files[:-1], files + [flow.ROOT / "rtl/infected/other.v"]):
            with self.assertRaises(ValueError):
                flow.check_clean_sources(bad)

    def test_launch_constraints_reports_and_failure(self):
        # Use a separate, disposable fixture. Never call the real tool from CI.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            kit = root / "test kit"
            (kit / "timing").mkdir(parents=True)
            (kit / "timing/typical.lib").write_text("cell(X) {\n area : 2.0;\n}\n")
            (kit / "gsclib045.lef").write_text("MACRO X\n  SIZE 1 BY 2 ;\nEND X\n")
            stub = root / "genus"
            stub.write_text("""#!/bin/sh
set -eu
test "$1" = -no_gui && test "$2" = -batch && test "$3" = -files || exit 3
exec tclsh "$GPDK/stub.tcl" "$4"
""")
            stub.chmod(0o700)
            (kit / "stub.tcl").write_text(r"""
proc read_libs {path} { if {![file exists $path]} {error "lib"} }
proc read_physical {flag path} {
    if {$flag ne "-lef" || ![file exists $path]} { error "lef" }
    close [open lef.loaded w]
}
proc set_db {what dirs} {
    if {$what ne "init_hdl_search_path" || ![file exists [file join [lindex $dirs 0] aegis_defs.vh]]} {
        error "include path"
    }
    set ::includes_set 1
}
proc get_db {what attr} {
    if {$what ne "hinsts" || $attr ne ".name"} {error "query"}
    set names {u_core u_klg u_fic u_rcm u_red u_tru}
    if {![info exists ::env(STUB_NO_ORC)]} {lappend names gen_orc.u_orc}
    return $names
}
proc read_hdl {files} {
    if {$::clean} {
        if {![info exists ::includes_set] || [llength $files] != 13} { error "clean sources" }
    } elseif {[llength $files] != 7} { error "golden sources" }
    foreach path $files { if {![file isfile $path]} {error "missing source"} }
}
proc elaborate {name} { if {$name ne $::env(AEGIS_TOP)} {error "top"} }
proc read_sdc {path} { source $path }
proc get_ports {p} {return $p}
proc all_outputs {} {return all_outputs}
proc set_units args {}
proc create_clock args {
    if {[lindex $args 3] != 10} {error "clock"}
}
proc set_input_delay args {}
proc set_output_delay args {}
proc set_false_path args {}
proc syn_generic {} {}
proc syn_map {} { if {[info exists ::env(STUB_FAIL)]} {error "stub failure"} }
proc syn_opt {} {}
proc write_report {name args} {
    if {$name eq "report_timing" && [lindex $args 0] eq "-to"} {
        lassign $args flag pin arrow file
        dict set ::reports $name "Endpoint: (R) $pin\nSlack:= 200"
    } else {
        lassign $args arrow file
    }
    if {$arrow ne ">"} {error "missing report"}
    set fd [open $file w]
    puts $fd [dict get $::reports $name]
    close $fd
}
set reports [dict create report_area "area" report_qor "qor" report_timing "slack" \
    report_gates "Gate Instances Area Library\nX 2 4 typical\ntotal 2 4" \
    write_sdc "create_clock -period 10 clk" write_hdl "module aes128_golden_top(); endmodule"]
if {$::env(AEGIS_TOP) eq "aegis_aes_top"} {
    dict set reports write_hdl {module aegis_aes_top(output sec_alarm, sec_warning, output [7:0] sec_status); endmodule}
    dict set reports report_timing "Path 1: VIOLATED (-20 ps) Setup\nSlack:= -20"
    dict set reports report_qor {Generated by: Genus stub
Module: aegis_aes_top
Area mode: physical library
clk 10000.0
clk -20.0 -20.0 1
Leaf Instance Count 2
Sequential Instance Count 1
Combinational Instance Count 1
Cell Area 4.000
Net Area 1.000
Total Area (Cell+Physical+Net) 5.000}
}
foreach name [dict keys $reports] { interp alias {} $name {} write_report $name }
source [lindex $argv 0]
""")
            # Test preflight with the public CLI, then run the Tcl driver.
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"], GPDK=str(kit))
            for key in ("STUB_FAIL", "STUB_NO_ORC", "CASE"):
                env.pop(key, None)
            def launch(*args, fail=False):
                result = subprocess.run(cmd + list(args), cwd=root, env=env, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, timeout=30)
                self.assertEqual(result.returncode != 0, fail, result.stdout)
                return result.stdout

            # Redirect the output root into this test's temporary directory.
            script = ("import pathlib,sys; sys.path.insert(0, sys.argv.pop(1)); "
                      "import genus_golden as g; g.RUNS=pathlib.Path.cwd()/'runs'; sys.exit(g.main())")
            cmd = [sys.executable, "-c", script, str(Path(flow.__file__).resolve().parent)]
            self.assertIn("PREFLIGHT OK", launch("--check"))
            self.assertFalse((root / "runs").exists())
            launch("--period-ns", "-1", fail=True)
            launch("--corner", "slow", fail=True)
            self.assertIn("lef_footprint_um2=4.0", launch())
            self.assertIn("lef_footprint_um2=None", launch("--no-lef"))
            golden_pointer = root / "runs/last_run.txt"
            golden_run = Path(golden_pointer.read_text().strip())
            self.assertIn("PREFLIGHT OK", launch("--clean", "--check"))
            self.assertFalse((root / "clean").exists())
            env["CASE"] = "other"
            launch("--clean", fail=True)
            env.pop("CASE")
            launch("--clean")
            clean_pointer = root / "clean/last_run.txt"
            clean = Path(clean_pointer.read_text().strip())
            result = json.loads((clean / "summary.json").read_text())
            self.assertEqual(result["top"], "aegis_aes_top")
            self.assertIn("rtl/aegis/aegis_defs.vh", result["inputs_sha256"])
            self.assertEqual(result["sdc_sha256"], flow.sha256(golden_run / "input.sdc"))
            self.assertEqual(result["qor"]["setup_slack_ps"], -20)
            self.assertEqual(result["qor"]["violating_paths"], 1)
            self.assertEqual(result["security_outputs"], dict.fromkeys(flow.STATUS, "PATH"))
            subprocess.run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=clean, check=True)
            (clean / "sec_status_4.rpt").write_text("No paths")
            check = flow.validate(clean, {}, flow.CLEAN_TOP)
            self.assertEqual(check["security_outputs"]["sec_status[4]"], "REVIEW")
            env["STUB_NO_ORC"] = "1"
            launch("--clean", fail=True)
            failed = Path(clean_pointer.read_text().strip())
            self.assertIn("Missing clean instance u_orc", (failed / "synthesis.log").read_text())
            self.assertEqual(golden_run, Path(golden_pointer.read_text().strip()))
            env.pop("STUB_NO_ORC")
            env["STUB_FAIL"] = "1"
            launch(fail=True)
            runs = [p for p in (root / "runs").iterdir() if p.is_dir()]
            last = Path((root / "runs/last_run.txt").read_text().strip())
            self.assertEqual(json.loads((last / "summary.json").read_text())["status"], "FAILED")
            self.assertEqual(len(runs), 3)
            self.assertEqual(sum((run / "lef.loaded").exists() for run in runs), 2)
            summaries = [json.loads((run / "summary.json").read_text()) for run in runs]
            self.assertEqual(sum(s["status"] == "RUN_COMPLETE" for s in summaries), 2)
            run = next(r for r in runs if (r / "gates.rpt").exists())
            (run / "synthesis.log").write_text('puts "AEGIS_GENUS_COMPLETE"\n')
            with self.assertRaisesRegex(ValueError, "marker"):
                flow.validate(run, {})
            (run / "synthesis.log").write_text("AEGIS_GENUS_COMPLETE\n")
            (run / "area.rpt").write_text("")
            with self.assertRaisesRegex(ValueError, "area.rpt"):
                flow.validate(run, {})


if __name__ == "__main__":
    unittest.main()
