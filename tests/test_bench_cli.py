"""Slice B tests: bench/benchmark.py and bin/origami CLI.

If the origami core is absent (slice A not merged), core-dependent
tests skip gracefully; usage-error and bench-refusal behaviour are
still checked.
"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI = REPO_ROOT / "bin" / "origami"
BENCH = REPO_ROOT / "bench" / "benchmark.py"

sys.path.insert(0, str(REPO_ROOT))
try:
    from origami import fold, unfold

    CORE_AVAILABLE = callable(fold) and callable(unfold)
except Exception:
    fold = unfold = None
    CORE_AVAILABLE = False


def load_benchmark():
    spec = importlib.util.spec_from_file_location("origami_benchmark", BENCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_cli(*args, stdin=None):
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        input=stdin,
        capture_output=True,
        cwd=str(REPO_ROOT),
    )


class TestCliUsage(unittest.TestCase):
    def test_no_command_is_usage_error(self):
        self.assertEqual(run_cli().returncode, 2)

    def test_unknown_command_is_usage_error(self):
        self.assertEqual(run_cli("crumple").returncode, 2)

    def test_help_succeeds(self):
        result = run_cli("--help")
        self.assertEqual(result.returncode, 0)
        for word in (b"fold", b"unfold", b"bench", b"demo"):
            self.assertIn(word, result.stdout)

    def test_cli_has_shebang(self):
        self.assertTrue(CLI.read_bytes().startswith(b"#!/usr/bin/env python3"))


class TestBenchRefusal(unittest.TestCase):
    def test_bench_refuses_without_core_and_writes_nothing(self):
        bench = load_benchmark()
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "results.json"
            original = bench.CORE_AVAILABLE
            bench.CORE_AVAILABLE = False
            try:
                code = bench.main(["--output", str(output)])
            finally:
                bench.CORE_AVAILABLE = original
            self.assertEqual(code, 1)
            self.assertFalse(output.exists())


@unittest.skipUnless(CORE_AVAILABLE, "origami core not available")
class TestBench(unittest.TestCase):
    def test_benchmark_results_structure(self):
        bench = load_benchmark()
        results = bench.run_benchmark(repeats=2)
        self.assertTrue(results["datasets"])
        names = {d["name"] for d in results["datasets"]}
        self.assertIn("records_500", names)
        for dataset in results["datasets"]:
            sizes = dataset["sizes_bytes"]
            self.assertEqual(
                set(sizes), {"json", "folded", "gzip_json", "gzip_folded"}
            )
            self.assertTrue(all(isinstance(v, int) and v > 0
                                for v in sizes.values()))
            # gzip has framing overhead; on tiny inputs it can be
            # larger than the raw form, so no size ordering is assumed.
            times = dataset["times_ms_median"]
            self.assertEqual(
                set(times),
                {"fold_ms", "unfold_ms", "json_encode_ms", "json_decode_ms"},
            )
            self.assertTrue(all(v >= 0 for v in times.values()))

    def test_benchmark_main_writes_results_file(self):
        bench = load_benchmark()
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "results.json"
            code = bench.main(["--repeats", "1", "--output", str(output)])
            self.assertEqual(code, 0)
            written = json.loads(output.read_text(encoding="utf-8"))
            self.assertIn("datasets", written)


@unittest.skipUnless(CORE_AVAILABLE, "origami core not available")
class TestCliRoundTrip(unittest.TestCase):
    def test_fold_unfold_via_files_and_pattern(self):
        pattern = {"type": "object",
                   "fields": {"id": "int", "name": "str"}}
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "in.json").write_text('{"id": 7, "name": "crane"}')
            (tmp / "pattern.json").write_text(json.dumps(pattern))
            result = run_cli("fold", str(tmp / "in.json"),
                             "--pattern", str(tmp / "pattern.json"),
                             "--out", str(tmp / "out.orgm"))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                (tmp / "out.orgm").read_bytes(),
                fold({"id": 7, "name": "crane"}, pattern),
            )
            result = run_cli("unfold", str(tmp / "out.orgm"),
                             "--pattern", str(tmp / "pattern.json"))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout),
                             {"id": 7, "name": "crane"})

    def test_fold_unfold_via_stdin_stdout(self):
        folded = run_cli("fold", stdin=b'{"a": [1, 2, 3]}')
        self.assertEqual(folded.returncode, 0, folded.stderr)
        unfolded = run_cli("unfold", stdin=folded.stdout)
        self.assertEqual(unfolded.returncode, 0, unfolded.stderr)
        self.assertEqual(json.loads(unfolded.stdout), {"a": [1, 2, 3]})

    def test_partial_unfold_path(self):
        folded = run_cli("fold", stdin=b'{"a": [1, 2, 3]}')
        result = run_cli("unfold", "--path", '["a", -1]',
                         stdin=folded.stdout)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), 3)

    def test_bad_path_json_is_usage_error(self):
        folded = run_cli("fold", stdin=b'{"a": 1}')
        result = run_cli("unfold", "--path", "not json", stdin=folded.stdout)
        self.assertEqual(result.returncode, 2)

    def test_corrupt_data_is_runtime_error(self):
        result = run_cli("unfold", stdin=b"not origami data at all")
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"unfold error", result.stderr)

    def test_pattern_mismatch_fold_is_runtime_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            pattern = Path(tmp) / "pattern.json"
            pattern.write_text(json.dumps(
                {"type": "object", "fields": {"id": "int"}}))
            result = run_cli("fold", "--pattern", str(pattern),
                             stdin=b'{"id": "seven"}')
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"fold error", result.stderr)

    def test_demo(self):
        result = run_cli("demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"partial unfold", result.stdout)
        self.assertIn(b"fold error (expected)", result.stdout)

    def test_cli_bench(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "results.json"
            result = run_cli("bench", "--repeats", "1",
                             "--output", str(output))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(output.is_file())


if __name__ == "__main__":
    unittest.main()
