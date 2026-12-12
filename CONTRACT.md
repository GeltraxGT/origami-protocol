# Origami Protocol — binding contract

Fold/unfold data: structures fold flat for storage/transit along crease
patterns (schemas), unfold into shape on arrival. Python stdlib only.

## Core API (origami/__init__.py exports; origami/core.py implements)
- `fold(obj, pattern=None) -> bytes` — fold a JSON-like structure
  (dict/list/str/int/float/bool/None) flat. `pattern` optional crease
  pattern (schema): dict describing expected shape, e.g.
  {"type":"object","fields":{"id":"int","name":"str"}} or
  {"type":"array","items":{...}}; when given, field names/types from the
  pattern are not stored per-record (that is the fold). Raises FoldError
  on pattern mismatch / unsupported type.
- `unfold(data: bytes, pattern=None, path=None)` — unfold fully, or
  partially: `path` (list of keys/indices) unfolds only that sub-shape
  without materialising the rest where the format allows. Raises
  UnfoldError on corrupt/truncated/wrong-pattern data (fold errors are
  explicit, never silent wrong data).
- `FoldError`, `UnfoldError` exceptions. `__version__`.
- Round-trip must be exact for all JSON-like values incl. unicode,
  big ints, nested empties. Deterministic bytes for same input+pattern.
- Format: self-describing header (magic, version, pattern fingerprint
  if pattern used), integrity check (crc32 or sha256 truncated) so
  corruption is detected.

## Slice B: SPEC.md (RFC-style, explicitly not IETF), bench/benchmark.py
(writes bench/results.json; folded vs JSON vs gzip(JSON) vs
gzip(folded) on nested datasets: size + fold/unfold time; honest —
likely loses to gzip, publish it), bin/origami CLI
(fold|unfold|bench|demo, exit 0/2/1). Bench must refuse/fabricate
nothing if core absent.
## Slice C: web/ demo (index.html + origami.js + style.css), zero
external resources, folding-shapes visualisation, partial unfold demo,
honest simulation label, loading state, keyboard + reduced-motion.
Root index.html redirects to web/.
## Rules
Tests: unittest, tests/test_*.py, must pass on 3.10+3.12, no network.
No credentials, no backdating, GeltraxGT only. Honest limits in README.
