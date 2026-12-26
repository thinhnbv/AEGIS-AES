"""Step 12.3 guardrails. Runs without Cadence, Icarus or the private lab inputs."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import stratus_gls as s


class StratusTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        self.source = self.base / "step11"
        self.source.mkdir()
        (self.source / "SHA256SUMS").write_text("fixture\n")
        self.models = {k: dict(path=f"{k}.v", sha256=k) for k in ("fast", "slow")}
        self.inputs = dict(git_commit="new", source_sha256=s.sha256(self.source / "SHA256SUMS"),
                           models=self.models)
        self.refs = {label: dict(top=s.mc.TOPS[label.split("/")[1]], mode="functional_no_sdf",
                                 genus_sha256={s.mc.TOPS[label.split("/")[1]] + ".v": label},
                                 verification_sha256={"tb": "same"}, latency_cycles=[54] * 50)
                     for label in s.LABELS}

    def fake(self, source, target, model, top):
        ref = self.refs[source.relative_to(self.source).as_posix()]
        self.assertEqual(ref["top"], top)
        return dict(ref, model=model["path"], model_sha256=model["sha256"], git_commit="new",
                    dirty=False, seconds=1.0)

    def test_two_names_can_ship_identical_functional_models(self):
        folder = self.base / "gsclib045_svt/verilog"
        folder.mkdir(parents=True)
        with patch.dict("os.environ", STRATUS_GPDK=str(self.base)):
            for speed in ("fast", "slow"):
                (folder / f"{speed}_vdd1v2_basicCells.v").write_text("same model")
            models = s.models()
            self.assertEqual(models["fast"]["sha256"], models["slow"]["sha256"])
            self.assertNotEqual(models["fast"]["path"], models["slow"]["path"])
            (folder / "slow_vdd1v2_basicCells.v").write_text("")
            with self.assertRaises(ValueError):
                s.models()

    def test_mismatch_is_fatal_even_after_a_pass(self):
        ref = self.refs["slow/clean"]
        model = self.models["fast"]
        good = self.fake(self.source / "slow/clean", None, model, ref["top"])
        for field, value in (("genus_sha256", {}), ("verification_sha256", {}),
                             ("latency_cycles", [54] * 49 + [53]), ("dirty", True),
                             ("model_sha256", "other"), ("git_commit", "moved")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                s.compare({**good, field: value}, ref, model, "new")

    def test_complete_matrix_and_failed_retry_keep_last_success(self):
        self.models["slow"]["sha256"] = self.models["fast"]["sha256"]
        success, retry = self.base / "ok", self.base / "retry"
        success.mkdir()
        retry.mkdir()
        with patch.object(s, "BASE", self.base), patch.object(s, "checkout", return_value="new"), \
                patch.object(s, "models", return_value=self.models), \
                patch.object(s, "references", return_value=self.refs), \
                patch.object(s, "trial", side_effect=self.fake) as trial:
            s.study(success, self.source, self.refs, self.inputs)
            self.assertEqual(trial.call_count, 12)
            state = json.loads((success / "study.json").read_text())
            self.assertEqual(state["unique_netlist_model_pairs"], 6)
            self.assertEqual(set(state["completed"]),
                             {k + "/" + speed for k in self.refs for speed in self.models})
            s.gls.check_sums(success, ["results.csv", "study.json"])
            trial.side_effect = ValueError("compile failed")
            with self.assertRaisesRegex(ValueError, "compile failed"):
                s.study(retry, self.source, self.refs, self.inputs)
            self.assertEqual(json.loads((retry / "study.json").read_text())["status"], "INCOMPLETE")
            self.assertEqual((self.base / "last_run.txt").read_text().strip(), str(success))

    def test_failed_compilation_preserves_log_and_discards_binary(self):
        def error(source, top, *, base, model):
            out = base / "clean.tmp"
            out.mkdir()
            (out / "compile.log").write_text("failed")
            (out / "clean.vvp").write_text("binary")
            raise ValueError("compile failed")

        target = self.base / "failed"
        with patch.object(s.gls, "simulate", side_effect=error), self.assertRaises(ValueError):
            s.trial(self.source, target, self.models["fast"], s.mc.TOPS["clean"])
        self.assertEqual(list(target.iterdir()), [target / "compile.log"])


if __name__ == "__main__":
    unittest.main()
