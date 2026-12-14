import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
CLI = ROOT / "compare.py"


def invoke(baseline, candidate, *args):
    return subprocess.run([sys.executable, str(CLI), "--baseline", str(baseline),
                           "--candidate", str(candidate), "--json", *args],
                          capture_output=True, text=True, timeout=5)


class CompareTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, name, records):
        path = self.root / name
        path.write_text("route,status,latency_ms\n" + "".join(
            f"{route},{status},{latency}\n" for route, status, latency in records), encoding="utf-8")
        return path

    def test_examples_regressions_and_pass(self):
        result = invoke(ROOT / "baseline.csv", ROOT / "candidate.csv")
        self.assertEqual(result.returncode, 1, result.stderr)
        cart, health = json.loads(result.stdout)["routes"]
        self.assertEqual(cart["regressions"], ["error_rate_increase", "p95_latency_increase"])
        self.assertEqual(cart["baseline"]["p95_success_ms"], 60)
        self.assertEqual(cart["candidate"]["p95_success_ms"], 85)
        self.assertEqual(health["verdict"], "pass")

    def test_equal_to_latency_threshold_passes(self):
        a = self.write("a.csv", [("test", 200, 100)] * 5)
        b = self.write("b.csv", [("test", 200, 115)] * 5)
        result = invoke(a, b)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["routes"][0]["p95_change_percent"], 15)

    def test_missing_route_is_inconclusive(self):
        a = self.write("a.csv", [("test", 200, 100)] * 5)
        b = self.write("b.csv", [("other", 200, 100)] * 5)
        result = invoke(a, b)
        self.assertEqual(result.returncode, 3, result.stderr)
        reasons = [r["comparison_gaps"] for r in json.loads(result.stdout)["routes"]]
        self.assertEqual(reasons, [["candidate_only_route"], ["baseline_only_route"]])

    def test_errors_can_regress_when_success_latency_is_inconclusive(self):
        a = self.write("a.csv", [("test", 200, 100)] * 5)
        b = self.write("b.csv", [("test", 503, 0)] * 5)
        result = invoke(a, b)
        self.assertEqual(result.returncode, 1)
        row = json.loads(result.stdout)["routes"][0]
        self.assertEqual(row["regressions"], ["error_rate_increase"])
        self.assertEqual(row["comparison_gaps"], ["insufficient_successful_requests"])
        self.assertIsNone(row["candidate"]["p95_success_ms"])

    def test_nan_rejected(self):
        a = self.write("a.csv", [("test", 200, 100)] * 5)
        b = self.write("b.csv", [("test", 200, "NaN")])
        result = invoke(a, b)
        self.assertEqual(result.returncode, 2)
        self.assertIn("finite", result.stderr)

    def test_zero_latency_baseline(self):
        a = self.write("a.csv", [("test", 200, 0)] * 5)
        b = self.write("b.csv", [("test", 200, 1)] * 5)
        result = invoke(a, b)
        self.assertEqual(result.returncode, 3)
        self.assertIsNone(json.loads(result.stdout)["routes"][0]["p95_change_percent"])
