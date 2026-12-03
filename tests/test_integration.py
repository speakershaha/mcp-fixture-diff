import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from mcp_fixture_diff import TraceError, load_trace, record_trace
from mcp_fixture_diff.benchmark import evaluate

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
BENCH = ROOT / "fixtures" / "benchmark"
CALLS = EXAMPLES / "calls" / "demo_calls.json"
RULES = EXAMPLES / "rules" / "demo_rules.json"


def cli(*args):
    return subprocess.run([sys.executable, "-m", "mcp_fixture_diff", *map(str, args)],
                          cwd=ROOT, capture_output=True, timeout=45)


class IntegrationTests(unittest.TestCase):
    def test_live_record_and_markdown_diff(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            traces = []
            for version in ("v1", "v2"):
                path = output / f"{version}_live.jsonl"
                result = cli("record", "--calls", CALLS, "--output", path,
                             "--source", f"demo-{version}", "--", sys.executable,
                             EXAMPLES / "demo_servers" / f"server_{version}.py")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(set(load_trace(path).tools), {"query_metrics", "search_inventory"})
                self.assertEqual(len(load_trace(path).calls), 3)
                self.assertEqual(path.read_bytes(), (EXAMPLES / "recorded_traces" / path.name).read_bytes())
                traces.append(path)
            report = output / "report.md"
            result = cli("diff", *traces, "--rules", RULES, "--format", "markdown", "--output", report)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(report.read_bytes(), (EXAMPLES / "sample_report.md").read_bytes())
            self.assertIn(b"250 to 0.25", report.read_bytes())

    def test_demo_output(self):
        with tempfile.TemporaryDirectory() as directory:
            result = cli("demo", "--output-dir", directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"Exit 1", result.stdout)
            self.assertEqual({path.name for path in Path(directory).iterdir()},
                             {"v1_live.jsonl", "v2_live.jsonl", "sample_report.md"})

    def test_cli_exit_codes(self):
        pairs = [
            ("dev", "optional-fields", [], 0),
            ("dev", "required-added", [], 1),
            ("holdout", "regex-drift", [], 0),
            ("holdout", "regex-drift", ["--fail-on-indeterminate"], 2),
            ("dev", "missing-page", [], 3),
        ]
        for split, name, flags, expected in pairs:
            with self.subTest(name=name, flags=flags):
                result = cli("diff", BENCH / "baseline.jsonl", BENCH / split / f"{name}.jsonl",
                             "--format", "json", *flags)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual(json.loads(result.stdout)["exit_code"], expected)

    def test_replay_and_eval_are_byte_identical(self):
        trace_dir = EXAMPLES / "recorded_traces"
        commands = [
            (1, ("diff", trace_dir / "v1_live.jsonl", trace_dir / "v2_live.jsonl",
                 "--rules", RULES, "--format", "markdown")),
            (0, ("eval", "--strict", "--format", "json")),
        ]
        for expected, args in commands:
            with self.subTest(command=args[0]):
                first, second = cli(*args), cli(*args)
                self.assertEqual(first.returncode, expected, first.stderr)
                self.assertEqual(second.returncode, expected, second.stderr)
                self.assertEqual(first.stdout, second.stdout)
                self.assertTrue(first.stdout)

    def test_benchmark_matches_all_labels_and_baseline_metrics(self):
        result = evaluate(BENCH)
        self.assertEqual(len(result["cases"]), 18)
        for case in result["cases"]:
            with self.subTest(case=case["id"]):
                self.assertEqual(case["mcp-fixture-diff"], case["expected"])
        for split, size, baseline, missed, unknown in (("dev", 12, 8, 4, 1),
                                                       ("holdout", 6, 5, 1, 2)):
            scores = result["scores"][split]
            self.assertEqual(scores["schema-only"], {
                "total": size, "correct": baseline, "accuracy": baseline / size,
                "false_positives": 0, "false_negatives": missed, "indeterminate": unknown,
            })
            self.assertEqual(scores["mcp-fixture-diff"]["indeterminate"], unknown)

    def test_recorder_timeout_preserves_existing_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "trace.jsonl"
            output.write_bytes(b"previous")
            with self.assertRaisesRegex(TraceError, "timeout"):
                record_trace([sys.executable, "-c", "import time; time.sleep(10)"],
                             CALLS, output, timeout=0.2)
            self.assertEqual(output.read_bytes(), b"previous")
            self.assertEqual(list(Path(directory).iterdir()), [output])
