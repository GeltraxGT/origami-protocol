# Origami Protocol

Fold/unfold data: structures fold flat for storage or transit along
*crease patterns* (schemas), then unfold into shape on arrival —
fully, or one branch at a time. Fold errors are explicit, never
silent wrong data.

**Live demo:** https://geltraxgt.github.io/origami-protocol/ ·
**Spec:** [SPEC.md](SPEC.md) (RFC-style, explicitly not an IETF RFC)

![Demo](docs/screenshots/demo.png)
![Folding and unfolding](docs/screenshots/fold.gif)

## Idea

JSON repeats every field name and type in every record. A crease
pattern is the shared schema both sides already know: fold with it and
field names, entry counts and pattern-determined type tags are not
stored at all — only the values, in sorted field order. Without a
pattern, values fold self-describing. Either way the bytes carry a
header (magic `ORGM`, version, pattern fingerprint) and a CRC-32
trailer, so corruption, truncation, trailing garbage and
wrong-pattern unfolds are refused with `UnfoldError`, and pattern
mismatches at fold time raise `FoldError`.

Partial unfolding: `unfold(data, pattern, path=[1, "name"])`
materialises only that branch; siblings are skipped (the CRC is still
verified over the whole payload).

```python
from origami import fold, unfold

pattern = {"type": "array", "items": {"type": "object", "fields": {
    "id": "int", "name": "str", "tags": {"type": "array", "items": "str"}}}}
records = [{"id": 1, "name": "crane", "tags": ["bird", "classic"]},
           {"id": 2, "name": "frog", "tags": ["jumping"]}]
flat = fold(records, pattern)          # 76 bytes vs 142 as JSON
assert unfold(flat, pattern) == records
assert unfold(flat, pattern, path=[1, "name"]) == "frog"
```

Exact round-trips for JSON-like values: unicode, arbitrary-precision
ints (zig-zag varints), bit-exact floats including `-0.0`, nested
empties, distinct bool/int/float. Deterministic bytes for the same
input and pattern. Python standard library only.

## Benchmark (real run, `bench/results.json`)

| dataset | JSON | folded | gzip(JSON) | gzip(folded) | folded/JSON |
|---|---:|---:|---:|---:|---:|
| records_500 (patterned) | 48,381 | **19,453** | 5,924 | **5,399** | 0.40× |
| tree_depth7 (patterned) | 11,993 | 9,947 | **842** | 886 | 0.83× |
| telemetry_1000 (patterned) | 95,712 | 44,023 | **19,237** | 19,277 | 0.46× |
| mixed_document (no pattern) | 13,288 | 12,901 | **575** | 575 | 0.97× |
| small_record (patterned) | 23 | 26 | **43** | 46 | 1.13× |

**Honest reading: folding is not compression.** gzip(JSON) beats
folded bytes on size for every dataset here. Folded beats raw JSON
where a pattern applies (0.40× on repeated records), and
gzip(folded) is sometimes smaller than gzip(JSON) (records: 5,399 vs
5,924) and sometimes slightly worse (tree, telemetry). Small values
pay header overhead and lose outright. What folding buys over gzip
is structure: partial unfolding without decompressing everything,
explicit fold errors, and a schema both sides can fingerprint —
not raw size. Fold/unfold times are in `bench/results.json`
(median ms; pure Python, machine-dependent, generally slower than
the C JSON codec).

## CLI

```
bin/origami demo     # fold/unfold/partial/error walkthrough
bin/origami bench    # rerun the benchmark above
bin/origami fold [--pattern p.json] [in.json] [out.bin]
bin/origami unfold [--pattern p.json] [--path 1.name] [in.bin] [out.json]
```
Exit codes 0 / 2 (usage) / 1 (fold or unfold error).

## Honest limits

- Loses to gzip on size, as measured above; use it for structure,
  not compression — or fold, then gzip, and measure your data.
- Patterns must match exactly: no optional fields, no schema
  evolution story yet; a changed pattern is a different fingerprint
  and old folds refuse to unfold under it.
- The fingerprint is consistency, not authentication; CRC-32 detects
  corruption, not tampering. No confidentiality.
- No streaming; whole payload in memory. Depth and array-size caps
  guard against fold bombs (see SPEC.md security section).
- The web demo is a labelled in-browser simulation mirroring the
  concept, not the Python code; `bench/` numbers are authoritative.
- Single Python-stdlib implementation; no second implementation
  against the SPEC yet.

## Development

```
python3 -m unittest discover -s tests   # 70 tests
python3 bench/benchmark.py              # writes bench/results.json
```

MIT licence. Part of the GeltraxGT crazy-concepts series: spec,
working implementation, honest benchmark, losses included.
