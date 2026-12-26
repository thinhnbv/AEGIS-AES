"""Portable Icarus smoke test. The generic netlist and fake reports stay in a scratch checkout."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import compare_asic as pair
import multicorner

import gls_golden as flow


class GoldenGLS(unittest.TestCase):
    def test_mapped_library_and_conditions_are_distinct(self):
        report = (" Technology libraries: gpdk045bc\n                       physical_cells\n"
                  "                       gpdk045bc\n Operating conditions: slow\n")
        self.assertTrue(multicorner.check_mapping(report, "gpdk045bc", "slow"))
        self.assertFalse(multicorner.check_mapping(report, "gpdk045wc", "slow"))
        self.assertFalse(multicorner.check_mapping(report, "gpdk045bc", "fast"))
        self.assertFalse(multicorner.check_mapping("", "typical", "typical"))

    def test_pass_requires_exactly_one_marker_and_no_errors(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "simulation.log"
            for text in ("", flow.PASS + " extra", flow.PASS + "\n" + flow.PASS,
                         "ERROR: unexpected result\n" + flow.PASS):
                log.write_text(text)
                with self.assertRaises(ValueError):
                    flow.check_pass(log)

    def test_clean_latency_rejects_wrong_top_missing_and_duplicate_rows(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "simulation.log"
            rows = [f"[LATENCY] block={i} cycles=54" for i in range(1, 51)]
            log.write_text("\n".join(rows + [flow.CLEAN_PASS]))
            self.assertEqual(flow.check_pass(log, flow.CLEAN_TOP), [54] * 50)
            for broken in [rows + [flow.PASS], rows[1:] + [flow.CLEAN_PASS],
                           rows[:49] + [rows[0], flow.CLEAN_PASS], rows + [flow.CLEAN_PASS, "FATAL: x"]]:
                log.write_text("\n".join(broken))
                with self.assertRaises(ValueError):
                    flow.check_pass(log, flow.CLEAN_TOP)

    def test_compare_validates_inputs_and_measures_deltas(self):
        with tempfile.TemporaryDirectory() as d, patch.object(pair, "ARCHIVE", Path(d) / "pair"):
            gold, clean = Path(d) / "gold", Path(d) / "clean"
            for directory in (gold, clean):
                directory.mkdir()
                (directory / "SHA256SUMS").write_text("fixture")
            g = dict(cells=4, combinational=3, sequential=1, cell_area_um2=10, setup_slack_ps=5,
                     tns_ps=0, violating_paths=0, latency_min_cycles=54, latency_max_cycles=54,
                     latency_mean_cycles=54)
            c = dict(g, cells=5, combinational=4, cell_area_um2=15, setup_slack_ps=-1)
            first = (g, {"sdc_sha256": "same"}, [54] * 50)
            with patch.object(pair, "read_bundle", side_effect=[first, (c, {"sdc_sha256": "other"}, [54] * 50)]):
                with self.assertRaisesRegex(ValueError, "sdc_sha256"):
                    pair.compare(gold, clean)
            self.assertFalse(pair.ARCHIVE.exists())
            with patch.object(pair, "read_bundle", side_effect=[first, (c, first[1], [54] * 50)]):
                pair.compare(gold, clean)
            out = Path((pair.ARCHIVE / "last_run.txt").read_text().strip())
            delta = json.loads((out / "comparison.json").read_text())["clean_minus_golden"]
            self.assertEqual(delta["cell_area_um2_pct"], 50)
            self.assertEqual(delta["setup_slack_ps"], -6)
            self.assertEqual(len((out / "latency.csv").read_text().splitlines()), 51)
            (out / "latency.csv").write_text("changed")
            with self.assertRaisesRegex(ValueError, "Checksum"):
                flow.check_sums(out, ["comparison.json", "comparison.csv", "latency.csv"])

    def test_lab_targets_and_archive_integrity(self):
        generic = flow.ROOT / "build/baseline/generic.v"
        self.assertTrue(generic.exists(), "Run make test-baseline first")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "lab checkout"
            root.mkdir()
            shutil.copy(flow.ROOT / "Makefile", root)
            shutil.copytree(flow.ROOT / "scripts", root / "scripts")
            shutil.copytree(flow.ROOT / "rtl", root / "rtl")
            for name in ("verif", "backend"):
                (root / name).symlink_to(flow.ROOT / name)
            kit = Path(temp) / "mock kit"
            (kit / "timing").mkdir(parents=True)
            (kit / "timing/typical.lib").write_text(
                "nom_voltage : 1.2;\nnom_temperature : 25;\ncell(X) {\n area : 2.0;\n}\n")
            (kit / "gsclib045.lef").write_text("MACRO X\n SIZE 1 BY 2 ;\nEND X\n")
            model = kit / "typical.v"
            model.write_text("module MOCK_CELL; endmodule\n")
            (kit / "netlist.v").write_text(generic.read_text().replace(
                "endmodule", "  MOCK_CELL marker();\nendmodule", 1))
            stub = kit / "genus"
            stub.write_text("""#!/bin/sh
set -eu
cp "$GPDK/netlist.v" aes128_golden_top.v
cp input.sdc aes128_golden_top.sdc
echo area > area.rpt
echo 'Path 1: MET (2296 ps) Setup' > timing.rpt
echo 'Gate Instances Area Library
X 2 4 typical
total 2 4' > gates.rpt
echo '  Generated by:   Genus stub
  Module:         aes128_golden_top
  Area mode:      physical library
clk    10000.0
clk      2295.8    0.0         0
Leaf Instance Count             2
Sequential Instance Count       1
Combinational Instance Count    1
Cell Area                       4.000
Net Area                        1.000
Total Area (Cell+Physical+Net)   5.000' > qor.rpt
echo AEGIS_GENUS_COMPLETE
""")
            stub.chmod(0o700)
            env = dict(os.environ, GPDK=str(kit), PATH=str(kit) + os.pathsep + os.environ["PATH"])
            for name in ("RUN_DIR", "GLS_DIR", "ORIGINAL_GLS", "MAKEFLAGS", "MAKELEVEL"):
                env.pop(name, None)

            def make(target, *args, fail=False):
                result = subprocess.run(["make", target, "CELL_MODEL=" + str(model), *args],
                                        cwd=root, env=env, text=True, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, timeout=120)
                self.assertEqual(result.returncode != 0, fail, result.stdout)
                return result.stdout

            def latest(path):
                return Path((path / "last_run.txt").read_text().strip())

            self.assertIn(flow.PASS, make("asic-golden"))
            archive = Path(temp) / "AEGIS-AES-evidence/golden"
            first = latest(archive)
            data = json.loads((first / "metrics.json").read_text())
            self.assertEqual(data["cell_area_um2"], 4)
            self.assertEqual(data["setup_slack_ps"], 2295.8)
            self.assertEqual(data["target_mhz"], 100)
            self.assertEqual(data["netlist_hashed_at"], "synthesis")
            run = latest(root / "build/cadence/genus/golden")
            old = latest(root / "build/gls")
            qor = run / "qor.rpt"
            original_qor = qor.read_bytes()
            qor.write_bytes(original_qor.replace(b"10000.0", b"1000.0"))
            self.assertIn("outputs changed", make("report-golden", fail=True))
            qor.write_bytes(original_qor)
            meta = run / "summary.json"
            summary = json.loads(meta.read_text())
            del summary["outputs_sha256"]  # Original lab run predates output hashes.
            meta.write_text(json.dumps(summary))
            self.assertIn(flow.PASS, make("gls-golden", "RUN_DIR=" + str(run)))
            gls = latest(root / "build/gls")
            make("report-golden", "GLS_DIR=" + str(gls), "ORIGINAL_GLS=" + str(old))
            saved = latest(archive)
            self.assertNotEqual(saved, first)
            self.assertEqual(json.loads((saved / "metrics.json").read_text())["netlist_hashed_at"], "gls")
            self.assertTrue((saved / "manual_unverified/simulation.log").exists())
            self.assertFalse(list(saved.rglob("typical.v")) + list(saved.rglob("*.vvp")))
            # Exercise both actual compiles with portable RTL in place of the clean netlist.
            clean = root / "build/cadence/genus/clean/mock"
            shutil.copytree(run, clean)
            top = flow.CLEAN_TOP
            paths = (root / "backend/cadence/clean.f").read_text().splitlines()
            (clean / (top + ".v")).write_text("\n".join((root / p).read_text() for p in paths))
            shutil.copy(root / "rtl/aegis/aegis_defs.vh", kit)
            shutil.copy(clean / "input.sdc", clean / (top + ".sdc"))
            (clean / "qor.rpt").write_text(qor.read_text().replace(flow.TOP, top))
            (clean / "elaborated.rpt").write_text("mock hierarchy\n")
            for pin, name in flow.genus.STATUS.items():
                (clean / name).write_text(f"Endpoint: {pin}\nSlack: 123\n")
            summary.update(top=top, outputs_sha256=flow.hashes(clean, flow.genus.outputs(top)),
                           security_outputs=dict.fromkeys(flow.genus.STATUS, "PATH"))
            flow.save_json(clean / "summary.json", summary)
            sums = flow.hashes(clean, [*flow.genus.outputs(top), "summary.json"])
            (clean / "SHA256SUMS").write_text("".join(f"{v}  {k}\n" for k, v in sums.items()))
            self.assertIn(flow.CLEAN_PASS, make("gls-clean", "RUN_DIR=" + str(clean)))
            make("report-clean")
            self.assertIn("Verified both GLS bundles", make("compare-asic"))
            pair_dir = latest(archive.with_name("comparison"))
            verified = latest(archive.with_name("clean"))

            # The corner driver must isolate its pointers and keep negative setup slack.
            fake_git = kit / "git"
            fake_git.write_text("#!/bin/sh\nif [ \"$1\" = rev-parse ]; then echo fixture; fi\n")
            fake_git.chmod(0o700)
            shutil.copy(clean / (top + ".v"), kit / "clean.v")
            for corner, voltage, temp_c in (("slow", 1.08, 125), ("typical", 1.2, 25), ("fast", 1.32, 0)):
                (kit / "timing" / (corner + ".lib")).write_text(
                    f'library(test_{corner}) {{\ndefault_operating_conditions : {corner};\n'
                    f'nom_voltage : {voltage};\nnom_temperature : {temp_c};\n'
                    'nom_process : 1;\ntime_unit : "1ns";\ncell(X) {\n area : 2.0;\n}\n')
            stub.write_text(stub.read_text() + """
corner=$(basename "$AEGIS_LIB" .lib)
echo "Technology library: test_$corner" > area.rpt
echo "Operating conditions: $corner (balanced_tree)" >> area.rpt
if [ "$AEGIS_TOP" = aegis_aes_top ]; then
  cp "$GPDK/clean.v" aegis_aes_top.v
  cp input.sdc aegis_aes_top.sdc
  sed -i s/aes128_golden_top/aegis_aes_top/ qor.rpt
  echo hierarchy > elaborated.rpt
  for pin in sec_alarm sec_warning; do echo "Endpoint: $pin Slack: 20" > "$pin.rpt"; done
  for i in 0 1 2 3 4; do echo "Endpoint: sec_status[$i] Slack: 20" > "sec_status_${i}.rpt"; done
  if [ "$corner" = slow ]; then sed -i 's/2295.8    0.0         0/-20 -20 1/' qor.rpt; fi
fi
""")
            multi = archive.with_name("multicorner")
            self.assertIn("PREFLIGHT OK: slow", make("multicorner-check"))
            self.assertFalse(multi.exists())
            self.assertIn("runs with setup violations: 1", make("multicorner"))
            study = latest(multi)
            self.assertEqual(len((study / "multicorner.csv").read_text().splitlines()), 7)
            self.assertEqual(latest(archive), saved)
            self.assertEqual(latest(archive.with_name("comparison")), pair_dir)
            self.assertEqual(latest(root / "build/cadence/genus/golden"), run)
            subprocess.run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=study, check=True)
            stub.write_text(stub.read_text() + "echo 'Technology library: fast' > area.rpt\n")
            self.assertIn("Wrong mapped library", make("multicorner", fail=True))
            self.assertEqual(latest(multi), study)
            partial = Path((multi / "last_attempt.txt").read_text().strip())
            self.assertEqual(json.loads((partial / "study.json").read_text())["status"], "INCOMPLETE")
            (verified / "genus/sec_alarm.rpt").write_text("tampered")
            self.assertIn("Checksum mismatch", make("compare-asic", fail=True))
            self.assertEqual(pair_dir, latest(archive.with_name("comparison")))
            simulation = gls / "simulation.log"
            original_log = simulation.read_bytes()
            simulation.write_bytes(original_log + b"\n")
            self.assertIn("changed after simulation", make("report-golden", fail=True))
            simulation.write_bytes(original_log)
            (run / "aes128_golden_top.v").write_text("module aes128_golden_top(input clk); initial $finish; endmodule\n")
            self.assertIn("changed after simulation", make("report-golden", fail=True))
            self.assertIn("Expected exactly one", make("gls-golden", fail=True))
            make("report-golden", fail=True)
            self.assertEqual(saved, latest(archive))
            make("clean")
            for path in (first, saved):
                subprocess.run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=path, check=True)
