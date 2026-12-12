# Origami Protocol Specification

```
Origami Protocol                                    Experimental
Document: origami-protocol/SPEC.md                  Version 1 (wire)
Status: Informal specification                      2026-12-12
```

## Status of This Memo

This document is an informal, RFC-*style* specification written for the
`GeltraxGT/origami-protocol` project. **It is not an IETF RFC, is not
published by the IETF or any standards body, has not been through IETF
review or consensus, and must not be cited as an RFC.** The formatting
borrows RFC conventions (numbered sections, requirement keywords) purely
for readability. There is no IANA registry, no assigned port, and no
media type for this format.

The key words "MUST", "MUST NOT", "REQUIRED", "SHALL", "SHALL NOT",
"SHOULD", "SHOULD NOT", "RECOMMENDED", "MAY", and "OPTIONAL" in this
document are to be interpreted as described in RFC 2119 / RFC 8174 when,
and only when, they appear in all capitals. They bind implementations
that claim conformance to this document, nothing else.

## Abstract

The Origami Protocol folds a JSON-like structure (objects, arrays,
strings, numbers, booleans, null) flat into a compact byte string for
storage or transit, and unfolds it back into shape on arrival. An
optional *crease pattern* (schema) describes the expected shape in
advance; whatever the pattern already determines — field names, entry
counts, type tags — is not stored per record. That omission is the
fold. A receiver may also unfold *partially*, materialising only the
sub-shape addressed by a path. All failures are explicit errors, never
silently wrong data.

## 1. Introduction

Serialising the same record shape repeatedly (telemetry rows, catalogue
entries, game state) repeats field names and punctuation in every
record. Origami removes that repetition when both sides agree on a
crease pattern beforehand, while remaining self-describing when no
pattern is available. It is a data format, not a compression algorithm:
see Section 11 for an honest account of where it loses (notably, to
gzip, which it composes with rather than replaces).

### 1.1. Terminology

- **Structure**: a JSON-like value: object (string-keyed map), array,
  string, integer, float, boolean, or null.
- **Fold**: encode a structure to bytes. **Unfold**: decode bytes back
  to a structure.
- **Crease pattern** (or *pattern*): a schema value describing the
  expected shape of a structure (Section 3).
- **Patterned data**: bytes folded with a pattern. **Unpatterned
  data**: bytes folded without one; self-describing.
- **Partial unfolding**: unfolding only the sub-shape at a *path*
  (Section 6).
- **Fold error**: a structure/pattern pair that cannot be folded.
  **Unfold error**: bytes that cannot be unfolded as claimed.

## 2. Data Model

A structure MUST be composed only of:

| Type    | Notes |
|---------|-------|
| object  | Keys MUST be strings. Duplicate keys cannot be represented. |
| array   | Ordered sequence of structures. |
| string  | Unicode. Encoded as UTF-8 (Section 4.3). |
| integer | Arbitrary precision (bounded, Section 9.1). |
| float   | IEEE-754 binary64, bit-exact (including `-0.0`). |
| boolean | `true` / `false`. Distinct from integer: `true` is not `1`. |
| null    | Distinct from every other value. |

Types are strict: a boolean is not an integer and an integer is not a
float. Round-tripping MUST preserve types exactly, including empty
objects/arrays/strings, nested empties, big integers, and non-ASCII
text. Nesting depth MUST NOT exceed 256 levels.

Folding MUST be deterministic: the same structure and pattern always
produce the same bytes (object keys are emitted in sorted order).

## 3. Crease Patterns

A pattern is itself a JSON-like value:

```json
{"type": "object", "fields": {"id": "int", "name": "str"}}
{"type": "array",  "items": {"type": "object", "fields": {"id": "int"}}}
```

### 3.1. Grammar

```
pattern   = object-pattern / array-pattern / scalar-pattern / shorthand
object-pattern = {"type": "object", "fields": { *field-name: pattern }}
array-pattern  = {"type": "array",  "items": pattern }
scalar-pattern = {"type": scalar-type}
scalar-type    = "str" / "int" / "float" / "bool" / "null" / "any"
shorthand      = scalar-type        ; a bare string, e.g. "int"
```

Aliases `string`, `integer`, `number`, `boolean`, and `none` are
accepted for `str`, `int`, `float`, `bool`, and `null` respectively
and are normalised to the canonical name before use (so aliases do not
change the fingerprint, Section 4.1). Unknown keys, unknown types, an
object pattern without `fields`, an array pattern without `items`, or
`fields`/`items` on a scalar pattern are errors (fold error when
folding, unfold error when unfolding).

### 3.2. Matching rules

- An object pattern requires **exactly** its fields: no missing field,
  no extra field. There are no optional fields and no defaults.
- An array pattern applies its `items` pattern to every element.
- `any` matches any structure and encodes it self-describing
  (Section 4.3), so a pattern can pin the outer shape and leave an
  inner subtree free-form.
- Scalar patterns match only values of that exact type (Section 2).

### 3.3. Pattern identity

Both sides MUST hold the same pattern out of band; the pattern itself
is never transmitted in the folded bytes. Instead the header carries
an 8-byte *fingerprint* (Section 4.1) so a mismatched pattern is
detected and reported rather than producing garbage. The fingerprint
identifies the pattern; it does not authenticate it (Section 9.2).

## 4. Wire Format

All multi-byte fixed-width integers are big-endian. Variable-length
integers are unsigned LEB128-style *uvarints*: 7 bits per byte,
least-significant group first, high bit set on all but the last byte.
Uvarints MUST be canonical (minimal length); a multi-byte uvarint
ending in a zero group MUST be rejected. Signed integers are zig-zag
encoded (`0,-1,1,-2,2 -> 0,1,2,3,4`) and then written as uvarints,
which supports arbitrary precision.

### 4.1. Framing

```
 0                   1                   2                   3
 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|                        Magic "ORGM"                           |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|    Version    |     Flags     |  Fingerprint (if patterned)   |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|  ... Fingerprint (8 bytes total, only if Flags bit 0 set) ... |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|          Payload length (uvarint)                             |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|          Payload (exactly Payload length bytes)             |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|          CRC-32 (4 bytes, big-endian)                         |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
```

| Field | Size | Value |
|-------|------|-------|
| Magic | 4 bytes | ASCII `ORGM` (`4f 52 47 4d`) |
| Version | 1 byte | `0x01` for this specification |
| Flags | 1 byte | Bit 0 (`0x01`): a pattern was used. All other bits MUST be zero; a receiver MUST reject unknown flag bits. |
| Fingerprint | 8 bytes, only if Flags bit 0 | First 8 bytes of SHA-256 of the canonical pattern JSON: the normalised pattern serialised with sorted keys, `(",", ":")` separators, ASCII-escaped. |
| Payload length | uvarint | Length of the payload in bytes. The receiver MUST verify that exactly this many bytes remain before the CRC: fewer is truncation, more is trailing garbage; both are unfold errors. |
| Payload | variable | The encoded structure (Sections 4.2–4.3). |
| CRC-32 | 4 bytes | CRC-32 (IEEE, as in `zlib.crc32`) of every preceding byte (magic through payload), big-endian. |

### 4.2. Patterned payload encoding

Whatever the pattern determines is omitted:

| Pattern type | Encoding |
|--------------|----------|
| `null` | Zero bytes. The pattern already says it. |
| `bool` | 1 byte: `0x00` or `0x01`. Any other byte is an unfold error. |
| `int` | Zig-zag uvarint, no tag. |
| `float` | 8-byte IEEE-754 binary64, big-endian, no tag. |
| `str` | Uvarint byte length, then UTF-8 bytes. No tag. |
| `array` | Uvarint element count, then each element encoded under `items`. Count MUST NOT exceed 1,000,000 (Section 9.1). |
| `object` | Each field value encoded under its field pattern, in **sorted field-name order**. Field names and the field count are not stored. |
| `any` | Self-describing encoding (Section 4.3). |

### 4.3. Unpatterned (self-describing) payload encoding

Each value is a 1-byte tag followed by its content:

| Tag | Type | Content |
|-----|------|---------|
| `0x00` | null | — |
| `0x01` | false | — |
| `0x02` | true | — |
| `0x03` | int | Zig-zag uvarint |
| `0x04` | float | 8-byte IEEE-754 binary64, big-endian |
| `0x05` | str | Uvarint byte length + UTF-8 bytes |
| `0x06` | list | Uvarint count + tagged items |
| `0x07` | dict | Uvarint count + per entry: uvarint key byte length + key UTF-8 bytes + tagged value. Keys MUST be in strictly increasing sorted order; a receiver MUST reject out-of-order or duplicate keys. |

For unpatterned lists/dicts the declared count MUST NOT exceed the
number of payload bytes remaining (every item/entry occupies at least
one byte); a larger count is corrupt data, not an allocation request.

Strings are UTF-8. The reference implementation uses Python's
`surrogatepass` error handler so lone surrogates round-trip within
Python; strictly conforming JSON text cannot contain those, and other
implementations MAY reject invalid UTF-8 outright. Invalid UTF-8 in a
string or key MUST be an unfold error, never lossy replacement.

### 4.4. Examples

Folding `{"id": 7, "name": "crane"}` with pattern
`{"type":"object","fields":{"id":"int","name":"str"}}` (26 bytes —
note the absent field names; sorted order puts `id` before `name`):

```
4f 52 47 4d 01 01 ff 8d 73 e9 e2 6b 7f 39 07 0e 05 63 72 61 6e 65 eb 06 db 6b
|_________| |  |  |_____________________| |  |  |_______________| |_________|
   ORGM    ver flg    fingerprint       len id  "crane" (len 5)    CRC-32
```

Folding `{"a": [1, 2, 3]}` with no pattern (23 bytes):

```
4f 52 47 4d 01 00 0c 07 01 01 61 06 03 03 02 03 04 03 06 f1 29 30 fb
```

(`07` dict, count `01`, key length `01` `"a"`, `06` list, count `03`,
then `03 02`, `03 04`, `03 06` for the tagged ints 1, 2, 3.)

## 5. Folding

`fold(obj, pattern=None) -> bytes`

- Without a pattern, any structure from Section 2 folds
  self-describing.
- With a pattern, the structure MUST match it exactly (Section 3.2).
- Folding MUST raise a fold error — and produce no output — on:
  pattern mismatch (wrong type, missing/extra field), unsupported
  value type (anything outside Section 2, e.g. sets, bytes, custom
  objects), non-string object keys, a malformed pattern, nesting
  deeper than 256, a patterned array longer than 1,000,000 items, or
  an integer with a bit length over 1,400,000.

## 6. Unfolding

`unfold(data, pattern=None, path=None) -> structure`

- The pattern supplied MUST match how the data was folded: patterned
  data unfolded without a pattern, unpatterned data unfolded with one,
  or a pattern whose fingerprint differs, are all unfold errors.
- On success the result is exactly the folded structure (Section 2).
- Any unconsumed payload byte after decoding the top-level value is
  an unfold error.

### 6.1. Partial unfolding

`path` is a list of object keys (strings) and array indices (integers;
negative indices count from the end). When given, unfold returns only
the sub-shape at that path:

```python
unfold(fold({"a": [1, 2, 3]}), path=["a", -1])   # -> 3
```

- Siblings along the path are *skipped*: their bounds are validated
  but they are not materialised into Python objects. Skipping is
  still O(size of skipped data) — the format has no index or offset
  table, so partial unfolding saves allocation, not I/O or scanning.
- The CRC-32 is verified over the **whole** payload before decoding,
  so corruption anywhere — including inside a skipped sibling — is an
  unfold error even when unfolding a part.
- A path that does not exist (missing key, index out of range, or
  descending into a scalar) is an unfold error, never a default value.
- An empty path is equivalent to no path (full unfold).

## 7. Errors

Errors are explicit and total: an operation either succeeds exactly or
raises. There is no partial result, no best-effort decode, and no
silent substitution.

| Condition | Error |
|-----------|-------|
| Structure does not match pattern; unsupported type; non-string key; malformed pattern; depth/array/int limits exceeded while folding | Fold error |
| Bad magic; unsupported version; unknown flag bits | Unfold error |
| Pattern supplied vs. pattern flag mismatch; fingerprint mismatch; malformed pattern supplied to unfold | Unfold error |
| Truncated header/payload/varint/string; payload length ≠ bytes present; trailing garbage; unconsumed payload bytes | Unfold error |
| CRC-32 mismatch | Unfold error |
| Unknown tag; non-canonical varint; invalid bool byte; invalid UTF-8; dict keys out of canonical order; count exceeding remaining payload; patterned array over 1,000,000; depth over 256 | Unfold error |
| Path not found / descends into a scalar / wrong element type | Unfold error |
| `data` is not bytes-like | Unfold error |

In the reference implementation these are the `FoldError` and
`UnfoldError` exceptions (both subclasses of `ValueError`).

## 8. Integrity

The CRC-32 trailer detects accidental corruption: any single-bit flip
in the header or payload, truncation, or appended garbage is reported
as an unfold error rather than decoded. CRC-32 is an error-detection
code, **not** a message authentication code: anyone can recompute it.
It provides no protection against deliberate tampering (Section 9.3).

## 9. Security Considerations

### 9.1. Fold bombs (resource exhaustion)

Folded data is compact, so a small payload can *claim* a large
structure. Implementations MUST bound unfolding work:

- **Zero-byte items.** A patterned `null` encodes to zero bytes, so an
  array-of-null pattern could claim an unbounded list from a few
  bytes. Patterned array length is therefore capped at 1,000,000
  items on both fold and unfold.
- **Counts vs. payload.** Unpatterned list/dict counts larger than
  the remaining payload byte count MUST be rejected before allocating.
- **Depth.** Nesting (structure and pattern) is capped at 256, which
  also bounds decoder recursion.
- **Varints and big ints.** A varint that runs past 200,000 bytes, or
  an integer over 1,400,000 bits, MUST be rejected. (These bounds are
  generous; they exist to stop pathological inputs, not to constrain
  legitimate data.)
- **String lengths** are checked against the remaining payload before
  reading.

These caps bound expansion *within* the format, but the unfolded
structure can still be much larger than the folded bytes (that is the
point of folding). Applications unfolding untrusted input SHOULD
additionally cap the input size before calling unfold, and MUST NOT
treat the caps above as a memory guarantee for adversarial patterns
(e.g. a trusted pattern with many wide fields is the application's
own choice). If folded data is additionally gzip-compressed
(Section 11), the usual decompression-bomb limits apply to that layer
first.

### 9.2. Pattern trust

The pattern is code-like input: it dictates how bytes are interpreted.
Patterns MUST come from the application, never from the same untrusted
source as the data. The 8-byte fingerprint only checks that both
sides agree; at 64 bits it is a consistency check, not a security
boundary — an attacker who can choose patterns can search for
collisions, and an attacker who knows the pattern can craft valid
data for it. Fingerprint equality MUST NOT be treated as proof of
origin or authorisation.

### 9.3. No confidentiality or authenticity

Folding is encoding, not encryption: field values are plainly visible
in the bytes, and the CRC can be recomputed by a tamperer. Data that
needs confidentiality or authenticity MUST be protected by an outer
layer (e.g. TLS in transit, or an AEAD construction at rest) with
keys managed outside this protocol.

### 9.4. Canonicalisation

Deterministic bytes (sorted keys, canonical varints, normalised
patterns) make folded output safe to hash, sign, or deduplicate at an
outer layer. Receivers enforce canonical form (Sections 4, 4.3) so
that two different byte strings cannot unfold to the same structure
through the reference decoder.

## 10. Versioning and Interoperability

The version byte is `0x01`. A receiver MUST reject any other version
with an unfold error rather than guessing. Future versions that
change the payload encoding MUST bump the version; unknown flag bits
are rejected today so flags can be allocated later without ambiguity.
There is no in-band pattern negotiation and no schema evolution: if a
pattern changes, old data will (correctly) fail the fingerprint check.
Applications that evolve schemas SHOULD version their patterns
externally and keep old patterns available for old data.

## 11. Honest Limits

- **Not compression.** Folding removes schema redundancy; it does not
  entropy-code values. On most payloads gzip(JSON) will be smaller
  than folded bytes, and gzip(folded) is only sometimes
  smaller than gzip(JSON) (the pattern already removed much of
  what gzip would have exploited). The benchmark in
  `bench/benchmark.py` publishes the comparison, losses included.
  Origami's value is cheap, exact, schema-checked encode/decode and
  partial unfolding — not beating gzip at its own game.
- **No optional fields, defaults, unions, or schema evolution**
  (Section 3.2). Real-world schemas with optional fields need the
  `any` escape hatch or an outer convention.
- **No streaming.** Folding and unfolding operate on whole values in
  memory; the payload-length framing and whole-payload CRC require
  the complete byte string.
- **Partial unfolding still scans** skipped siblings and verifies the
  whole-payload CRC (Section 6.1). It saves materialisation, not
  reads.
- **Overhead on small values.** Framing costs at least 11 bytes
  (12 for `null` unpatterned; patterned adds the 8-byte fingerprint),
  so folding a single small scalar is larger than its JSON form.
- **Floats are binary64.** Values needing decimal exactness (money)
  should be folded as integers (minor units) or strings.
- **Reference implementation is Python, stdlib only.** Performance
  figures are Python figures; the format itself is
  language-independent.

## 12. References

- RFC 2119 / RFC 8174 — requirement keywords (cited for the keyword
  convention only; this document is not an IETF publication).
- RFC 8259 — The JavaScript Object Notation (JSON) Data Interchange
  Format (the data model Origami structures mirror).
- IEEE 754 — binary64 floating point.
- FIPS 180-4 — SHA-256 (pattern fingerprint).
- ISO 3309 / ITU-T V.42 — CRC-32.

## Appendix A. Reference API

```python
from origami import fold, unfold, FoldError, UnfoldError

pattern = {"type": "object", "fields": {"id": "int", "name": "str"}}
data = fold({"id": 7, "name": "crane"}, pattern)
unfold(data, pattern)                    # {'id': 7, 'name': 'crane'}
unfold(data, pattern, path=["name"])     # 'crane'
```
