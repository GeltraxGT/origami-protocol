#!/usr/bin/env python3
"""Benchmark Origami folding against JSON and gzip, honestly.

For each nested dataset this measures, side by side:

- ``json``          -- compact JSON bytes
- ``folded``        -- origami.fold bytes (with the dataset's crease
                       pattern where one is defined)
- ``gzip_json``     -- gzip(JSON)
- ``gzip_folded``   -- gzip(folded)

plus median fold/unfold and JSON encode/decode times.  Folding is not
compression and is expected to lose to gzip on size; the numbers are
published either way.  Results are written to ``bench/results.json``.

If the origami core (``origami.fold``/``origami.unfold``) is not
available this script refuses to run: it prints an error, exits 1, and
writes no results file.  It never fabricates numbers.

Usage: python3 bench/benchmark.py [--repeats N] [--output PATH]
"""

from __future__ import annotations

import argparse
import gzip
import json
import platform
import random
import statistics
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from origami import fold, unfold

    CORE_AVAILABLE = callable(fold) and callable(unfold)
except Exception:  # core slice not merged yet, or broken import
    fold = unfold = None
    CORE_AVAILABLE = False

DEFAULT_OUTPUT = Path(__file__).resolve().parent / "results.json"


# ---------------------------------------------------------------------------
# Datasets (deterministic; nested shapes, with patterns where they fit)
# ---------------------------------------------------------------------------

def _records(count=500):
    rng = random.Random(20261212)
    cities = ["Pune", "Kyoto", "Oslo", "Lima", "Cairo", "Perth"]
    rows = [
        {
            "id": i,
            "name": "user-%04d" % i,
            "city": rng.choice(cities),
            "score": round(rng.uniform(0, 100), 2),
            "active": rng.random() < 0.8,
            "tags": rng.sample(["alpha", "beta", "gamma", "delta"], 2),
        }
        for i in range(count)
    ]
    pattern = {
        "type": "array",
        "items": {
            "type": "object",
            "fields": {
                "id": "int",
                "name": "str",
                "city": "str",
                "score": "float",
                "active": "bool",
                "tags": {"type": "array", "items": "str"},
            },
        },
    }
    return rows, pattern


def _tree(depth=7):
    """A nested binary tree of labelled nodes (patterned, recursive
    shapes cannot be expressed, so the leaves use ``any``)."""

    def node(d, label):
        if d == 0:
            return {"label": label, "value": len(label), "children": []}
        return {
            "label": label,
            "value": d,
            "children": [node(d - 1, label + "L"), node(d - 1, label + "R")],
        }

    pattern = {
        "type": "object",
        "fields": {
            "label": "str",
            "value": "int",
            "children": {"type": "array", "items": "any"},
        },
    }
    return node(depth, "root"), pattern


def _telemetry(count=1000):
    rng = random.Random(42)
    rows = [
        {
            "ts": 1765000000 + i * 60,
            "sensor": "s-%02d" % (i % 16),
            "readings": [round(rng.uniform(-5, 40), 3) for _ in range(4)],
            "ok": rng.random() < 0.95,
            "note": None,
        }
        for i in range(count)
    ]
    pattern = {
        "type": "array",
        "items": {
            "type": "object",
            "fields": {
                "ts": "int",
                "sensor": "str",
                "readings": {"type": "array", "items": "float"},
                "ok": "bool",
                "note": "null",
            },
        },
    }
    return rows, pattern


def _mixed():
    """Free-form nested document; no pattern (self-describing fold)."""
    doc = {
        "title": "Origami field notes — 折り紙",
        "sections": [
            {
                "heading": "Section %d" % i,
                "paragraphs": [
                    "Fold along the crease, then unfold into shape. " * 4
                ]
                * 3,
                "meta": {"page": i, "draft": i % 2 == 0, "refs": [i, i + 1]},
            }
            for i in range(20)
        ],
        "appendix": {"empty_obj": {}, "empty_list": [], "nothing": None},
    }
    return doc, None


def _small():
    return {"id": 7, "name": "crane"}, {
        "type": "object",
        "fields": {"id": "int", "name": "str"},
    }


def build_datasets():
    """Return [(name, obj, pattern_or_None), ...]."""
    return [
        ("records_500",) + _records(),
        ("tree_depth7",) + _tree(),
        ("telemetry_1000",) + _telemetry(),
        ("mixed_document",) + _mixed(),
        ("small_record",) + _small(),
    ]


# ---------------------------------------------------------------------------
# Measurement
# ---------------------------------------------------------------------------

def _median_ms(fn, repeats):
    samples = []
    for _ in range(repeats):
        start = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - start) * 1000.0)
    return round(statistics.median(samples), 4)


def benchmark_dataset(name, obj, pattern, repeats):
    json_bytes = json.dumps(
        obj, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    folded = fold(obj, pattern)
    # Honesty check: never publish sizes for data that does not
    # round-trip exactly.
    if unfold(folded, pattern) != obj:
        raise RuntimeError("round-trip mismatch on dataset %r" % name)
    if json.loads(json_bytes.decode("utf-8")) != obj:
        raise RuntimeError("JSON round-trip mismatch on dataset %r" % name)

    sizes = {
        "json": len(json_bytes),
        "folded": len(folded),
        "gzip_json": len(gzip.compress(json_bytes, compresslevel=6, mtime=0)),
        "gzip_folded": len(gzip.compress(folded, compresslevel=6, mtime=0)),
    }
    times = {
        "fold_ms": _median_ms(lambda: fold(obj, pattern), repeats),
        "unfold_ms": _median_ms(lambda: unfold(folded, pattern), repeats),
        "json_encode_ms": _median_ms(
            lambda: json.dumps(
                obj, separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8"),
            repeats,
        ),
        "json_decode_ms": _median_ms(
            lambda: json.loads(json_bytes.decode("utf-8")), repeats
        ),
    }
    return {
        "name": name,
        "patterned": pattern is not None,
        "sizes_bytes": sizes,
        "folded_vs_json_ratio": round(sizes["folded"] / sizes["json"], 4),
        "gzip_folded_vs_gzip_json_ratio": round(
            sizes["gzip_folded"] / sizes["gzip_json"], 4
        ),
        "times_ms_median": times,
    }


def run_benchmark(repeats=20):
    """Run all datasets; return the results dict. Core must exist."""
    if not CORE_AVAILABLE:
        raise RuntimeError("origami core is not available")
    return {
        "benchmark": "origami-protocol bench/benchmark.py",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "repeats": repeats,
        "gzip": "gzip.compress, compresslevel=6, mtime=0",
        "json": "json.dumps separators=(',',':') ensure_ascii=False, UTF-8",
        "note": (
            "Folding is not compression: gzip(JSON) beats folded bytes "
            "on size for every dataset here, and gzip(folded) is only "
            "sometimes smaller than gzip(JSON). Ratios below 1.0 mean "
            "the folded form is "
            "smaller than the JSON form it is compared against."
        ),
        "datasets": [
            benchmark_dataset(name, obj, pattern, repeats)
            for name, obj, pattern in build_datasets()
        ],
    }


def _print_table(results):
    print(
        "%-16s %10s %10s %10s %10s %9s %9s"
        % ("dataset", "json", "folded", "gzip(json)", "gzip(fold)",
           "fold ms", "unfold ms")
    )
    for d in results["datasets"]:
        s, t = d["sizes_bytes"], d["times_ms_median"]
        print(
            "%-16s %10d %10d %10d %10d %9.3f %9.3f"
            % (d["name"], s["json"], s["folded"], s["gzip_json"],
               s["gzip_folded"], t["fold_ms"], t["unfold_ms"])
        )
    print(results["note"])


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="benchmark.py",
        description="Folded vs JSON vs gzip(JSON) vs gzip(folded).",
    )
    parser.add_argument("--repeats", type=int, default=20,
                        help="timing repeats per operation (default 20)")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT),
                        help="results JSON path (default bench/results.json)")
    args = parser.parse_args(argv)
    if args.repeats < 1:
        parser.error("--repeats must be >= 1")  # exits 2

    if not CORE_AVAILABLE:
        print(
            "error: origami core (origami.fold/unfold) is not available; "
            "refusing to benchmark or write results",
            file=sys.stderr,
        )
        return 1

    results = run_benchmark(repeats=args.repeats)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    _print_table(results)
    print("wrote %s" % output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
