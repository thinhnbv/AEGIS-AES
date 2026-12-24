"""Portable runner tests. Stubs cover Tcl plumbing only, never Cadence QoR."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import genus_golden as flow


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
proc read_hdl {files} {
    if {[llength $files] != 7} { error "unexpected source list" }
    foreach path $files { if {![file isfile $path]} {error "missing source"} }
}
proc elaborate {name} { if {$name ne "aes128_golden_top"} {error "top"} }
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
    lassign $args arrow file
    if {$arrow ne ">"} {error "missing report"}
    set fd [open $file w]
    puts $fd [dict get $::reports $name]
    close $fd
}
set reports [dict create report_area "area" report_qor "qor" report_timing "slack" \
    report_gates "Gate Instances Area Library\nX 2 4 typical\ntotal 2 4" \
    write_sdc "create_clock -period 10 clk" write_hdl "module aes128_golden_top(); endmodule"]
foreach name [dict keys $reports] { interp alias {} $name {} write_report $name }
source [lindex $argv 0]
""")
            # Test preflight with the public CLI, then run the Tcl driver.
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"], GPDK=str(kit))
            env.pop("STUB_FAIL", None)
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
