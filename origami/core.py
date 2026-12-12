"""Origami Protocol core: fold/unfold JSON-like structures.

A structure *folds* flat into bytes for storage/transit and *unfolds*
back into shape on arrival.  An optional crease *pattern* (schema)
describes the expected shape; when a pattern is given, field names and
type tags that the pattern already determines are not stored per record
-- that omission is the fold.

Wire format (version 1, all integers big-endian unless noted)::

    header   magic      4 bytes   b"ORGM"
             version    1 byte    0x01
             flags      1 byte    bit 0: a pattern was used
             fingerprint 8 bytes  only if flags bit 0: first 8 bytes of
                                  SHA-256 of the canonical pattern JSON
             length     uvarint   payload length in bytes
    payload  encoded value (see below)
    trailer  crc32      4 bytes   CRC-32 of header + payload

Payload encoding
----------------
Without a pattern (or under an ``any`` pattern node) values are
self-describing: a 1-byte tag, then the value.

    0x00 None        0x01 False       0x02 True
    0x03 int         zig-zag varint (arbitrary precision)
    0x04 float       8-byte IEEE-754 double (bit-exact, incl. -0.0)
    0x05 str         uvarint byte length + UTF-8 bytes
    0x06 list        uvarint count + tagged items
    0x07 dict        uvarint count + (uvarint key length + key bytes
                     + tagged value) per entry, keys sorted

With a pattern, whatever the pattern determines is omitted: object
field names and the entry count (values appear in sorted field-name
order), and type tags for known types.  ``null`` encodes to zero
bytes, ``bool`` to one byte (0/1), ``int``/``float``/``str``/``array``
as above minus the tag.

Patterns
--------
A pattern is a dict such as::

    {"type": "object", "fields": {"id": "int", "name": "str"}}
    {"type": "array", "items": {"type": "object", "fields": {...}}}

Field/item specs may be a shorthand type-name string (``"int"``) or a
nested pattern dict.  Type names: ``object``, ``array``, ``str``,
``int``, ``float``, ``bool``, ``null``, ``any`` (aliases ``string``,
``integer``, ``number``, ``boolean``, ``none`` are accepted and
normalised).  An object pattern requires exactly its fields -- no
missing, no extra.  Types are strict: ``bool`` is not an ``int`` and
an ``int`` is not a ``float``, so round-trips preserve types exactly.

Partial unfolding
-----------------
``unfold(data, pattern, path=[...])`` walks to the sub-shape named by
``path`` (dict keys / list indices, negative indices allowed),
skipping -- validating bounds but not materialising -- the siblings
along the way, and returns only that sub-shape.  The CRC is still
verified over the whole payload, so corruption anywhere is reported
even when unfolding a part.

Errors are explicit: :class:`FoldError` for values/patterns that
cannot be folded, :class:`UnfoldError` for corrupt, truncated,
trailing-garbage, wrong-version, or wrong-pattern data.  Neither
function ever returns silently wrong data.

Limits: nesting depth <= 256, patterned array length <= 1,000,000
(a zero-byte item type would otherwise let a tiny payload claim an
unbounded list).  Stdlib only.
"""

from __future__ import annotations

import hashlib
import json
import struct
import zlib

__all__ = ["fold", "unfold", "FoldError", "UnfoldError"]

_MAGIC = b"ORGM"
_VERSION = 1
_FLAG_PATTERN = 0x01
_KNOWN_FLAGS = _FLAG_PATTERN
_FINGERPRINT_LEN = 8
_CRC_LEN = 4
_MAX_DEPTH = 256
_MAX_PATTERNED_ARRAY = 1_000_000

_TAG_NONE = 0x00
_TAG_FALSE = 0x01
_TAG_TRUE = 0x02
_TAG_INT = 0x03
_TAG_FLOAT = 0x04
_TAG_STR = 0x05
_TAG_LIST = 0x06
_TAG_DICT = 0x07

_TYPE_ALIASES = {
    "object": "object",
    "array": "array",
    "str": "str",
    "string": "str",
    "int": "int",
    "integer": "int",
    "float": "float",
    "number": "float",
    "bool": "bool",
    "boolean": "bool",
    "null": "null",
    "none": "null",
    "any": "any",
}


class FoldError(ValueError):
    """A value or pattern cannot be folded (mismatch/unsupported)."""


class UnfoldError(ValueError):
    """Folded data is corrupt, truncated, or for another pattern."""


# --------------------------------------------------------------------------
# Pattern handling
# --------------------------------------------------------------------------

def _normalise_pattern(pattern, error, depth=0):
    """Return the canonical form of *pattern* or raise *error*."""
    if depth > _MAX_DEPTH:
        raise error("pattern nested too deeply")
    if isinstance(pattern, str):
        pattern = {"type": pattern}
    if not isinstance(pattern, dict):
        raise error(
            "pattern must be a dict or type-name string, got %s"
            % type(pattern).__name__
        )
    extra = set(pattern) - {"type", "fields", "items"}
    if extra:
        raise error("pattern has unknown keys: %s" % sorted(extra))
    raw_type = pattern.get("type")
    if not isinstance(raw_type, str) or raw_type not in _TYPE_ALIASES:
        raise error("pattern has unknown or missing type: %r" % (raw_type,))
    ptype = _TYPE_ALIASES[raw_type]
    if ptype == "object":
        if "items" in pattern:
            raise error("object pattern must not have 'items'")
        fields = pattern.get("fields")
        if not isinstance(fields, dict):
            raise error("object pattern requires a 'fields' dict")
        normalised = {}
        for name, spec in fields.items():
            if not isinstance(name, str):
                raise error("pattern field names must be strings: %r" % (name,))
            normalised[name] = _normalise_pattern(spec, error, depth + 1)
        return {"type": "object", "fields": normalised}
    if ptype == "array":
        if "fields" in pattern:
            raise error("array pattern must not have 'fields'")
        if "items" not in pattern:
            raise error("array pattern requires 'items'")
        return {
            "type": "array",
            "items": _normalise_pattern(pattern["items"], error, depth + 1),
        }
    if "fields" in pattern or "items" in pattern:
        raise error("%s pattern must not have 'fields'/'items'" % ptype)
    return {"type": ptype}


def _fingerprint(normalised_pattern):
    canonical = json.dumps(
        normalised_pattern, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")
    return hashlib.sha256(canonical).digest()[:_FINGERPRINT_LEN]


# --------------------------------------------------------------------------
# Low-level writers
# --------------------------------------------------------------------------

def _write_uvarint(out, value):
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return


def _write_int(out, value):
    if value.bit_length() > 1_400_000:
        raise FoldError("int too large to fold")
    # Zig-zag: 0,-1,1,-2,2 -> 0,1,2,3,4; works for arbitrary precision.
    _write_uvarint(out, (value << 1) if value >= 0 else ((-value << 1) - 1))


def _write_str(out, value):
    try:
        encoded = value.encode("utf-8", "surrogatepass")
    except (UnicodeEncodeError, ValueError) as exc:  # pragma: no cover
        raise FoldError("string cannot be encoded as UTF-8: %s" % exc)
    _write_uvarint(out, len(encoded))
    out += encoded


# --------------------------------------------------------------------------
# Folding
# --------------------------------------------------------------------------

def _check_depth(depth):
    if depth > _MAX_DEPTH:
        raise FoldError("structure nested deeper than %d levels" % _MAX_DEPTH)


def _fold_tagged(obj, out, depth):
    _check_depth(depth)
    if obj is None:
        out.append(_TAG_NONE)
    elif obj is True:
        out.append(_TAG_TRUE)
    elif obj is False:
        out.append(_TAG_FALSE)
    elif isinstance(obj, int):  # bool already handled above
        out.append(_TAG_INT)
        _write_int(out, obj)
    elif isinstance(obj, float):
        out.append(_TAG_FLOAT)
        out += struct.pack(">d", obj)
    elif isinstance(obj, str):
        out.append(_TAG_STR)
        _write_str(out, obj)
    elif isinstance(obj, list):
        out.append(_TAG_LIST)
        _write_uvarint(out, len(obj))
        for item in obj:
            _fold_tagged(item, out, depth + 1)
    elif isinstance(obj, dict):
        for key in obj:
            if not isinstance(key, str):
                raise FoldError(
                    "dict keys must be strings, got %s" % type(key).__name__
                )
        out.append(_TAG_DICT)
        _write_uvarint(out, len(obj))
        for key in sorted(obj):  # sorted: deterministic bytes
            _write_str(out, key)
            _fold_tagged(obj[key], out, depth + 1)
    else:
        raise FoldError(
            "unsupported type for folding: %s "
            "(expected dict/list/str/int/float/bool/None)"
            % type(obj).__name__
        )


def _mismatch(expected, obj):
    raise FoldError(
        "pattern mismatch: expected %s, got %s"
        % (expected, type(obj).__name__)
    )


def _fold_patterned(obj, pattern, out, depth):
    _check_depth(depth)
    ptype = pattern["type"]
    if ptype == "any":
        _fold_tagged(obj, out, depth)
    elif ptype == "null":
        if obj is not None:
            _mismatch("null", obj)
        # Zero bytes: the pattern already says it.
    elif ptype == "bool":
        if not isinstance(obj, bool):
            _mismatch("bool", obj)
        out.append(1 if obj else 0)
    elif ptype == "int":
        if isinstance(obj, bool) or not isinstance(obj, int):
            _mismatch("int", obj)
        _write_int(out, obj)
    elif ptype == "float":
        if not isinstance(obj, float):
            _mismatch("float", obj)
        out += struct.pack(">d", obj)
    elif ptype == "str":
        if not isinstance(obj, str):
            _mismatch("str", obj)
        _write_str(out, obj)
    elif ptype == "array":
        if not isinstance(obj, list):
            _mismatch("array", obj)
        if len(obj) > _MAX_PATTERNED_ARRAY:
            raise FoldError(
                "patterned array longer than %d items" % _MAX_PATTERNED_ARRAY
            )
        _write_uvarint(out, len(obj))
        for item in obj:
            _fold_patterned(item, pattern["items"], out, depth + 1)
    elif ptype == "object":
        if not isinstance(obj, dict):
            _mismatch("object", obj)
        fields = pattern["fields"]
        missing = sorted(set(fields) - set(obj))
        extra = sorted(set(obj) - set(fields))
        if missing or extra:
            raise FoldError(
                "pattern mismatch: object fields differ "
                "(missing=%s, extra=%s)" % (missing, extra)
            )
        # Field names/count omitted; values in sorted field order.
        for name in sorted(fields):
            _fold_patterned(obj[name], fields[name], out, depth + 1)
    else:  # pragma: no cover - normalisation prevents this
        raise FoldError("unknown pattern type: %r" % (ptype,))


def fold(obj, pattern=None):
    """Fold a JSON-like *obj* flat into ``bytes``.

    *pattern* is an optional crease pattern (schema); see the module
    docstring.  Raises :class:`FoldError` on pattern mismatch or an
    unsupported type.  Deterministic: the same input and pattern
    always produce the same bytes.
    """
    payload = bytearray()
    if pattern is None:
        _fold_tagged(obj, payload, 0)
        header = bytearray(_MAGIC)
        header.append(_VERSION)
        header.append(0)
    else:
        normalised = _normalise_pattern(pattern, FoldError)
        _fold_patterned(obj, normalised, payload, 0)
        header = bytearray(_MAGIC)
        header.append(_VERSION)
        header.append(_FLAG_PATTERN)
        header += _fingerprint(normalised)
    _write_uvarint(header, len(payload))
    body = bytes(header) + bytes(payload)
    crc = zlib.crc32(body) & 0xFFFFFFFF
    return body + struct.pack(">I", crc)


# --------------------------------------------------------------------------
# Reader
# --------------------------------------------------------------------------

class _Reader:
    __slots__ = ("data", "pos", "end")

    def __init__(self, data, pos, end):
        self.data = data
        self.pos = pos
        self.end = end

    def remaining(self):
        return self.end - self.pos

    def read_byte(self):
        if self.pos >= self.end:
            raise UnfoldError("truncated data: unexpected end of payload")
        byte = self.data[self.pos]
        self.pos += 1
        return byte

    def read_bytes(self, count):
        if count < 0 or count > self.remaining():
            raise UnfoldError("truncated data: unexpected end of payload")
        chunk = self.data[self.pos:self.pos + count]
        self.pos += count
        return chunk

    def read_uvarint(self):
        result = 0
        shift = 0
        start = self.pos
        while True:
            if self.pos >= self.end:
                raise UnfoldError("truncated data: unterminated varint")
            byte = self.data[self.pos]
            self.pos += 1
            result |= (byte & 0x7F) << shift
            if not byte & 0x80:
                break
            shift += 7
            if self.pos - start > 200_000:
                raise UnfoldError("corrupt data: varint too long")
        # Canonical form only: a multi-byte varint must not end in a
        # zero group (that would be a non-minimal encoding).
        if self.pos - start > 1 and byte == 0:
            raise UnfoldError("corrupt data: non-canonical varint")
        return result

    def read_int(self):
        raw = self.read_uvarint()
        return (raw >> 1) if raw % 2 == 0 else -((raw + 1) >> 1)

    def read_str(self):
        length = self.read_uvarint()
        raw = self.read_bytes(length)
        try:
            return raw.decode("utf-8", "surrogatepass")
        except UnicodeDecodeError:
            raise UnfoldError("corrupt data: string is not valid UTF-8")

    def skip_str(self):
        length = self.read_uvarint()
        self.read_bytes(length)


# --------------------------------------------------------------------------
# Unfolding (full, partial, and skipping)
# --------------------------------------------------------------------------

def _unfold_tagged(reader, path, depth):
    if depth > _MAX_DEPTH:
        raise UnfoldError("data nested deeper than %d levels" % _MAX_DEPTH)
    tag = reader.read_byte()
    if path:
        return _descend_tagged(reader, tag, path, depth)
    if tag == _TAG_NONE:
        return None
    if tag == _TAG_FALSE:
        return False
    if tag == _TAG_TRUE:
        return True
    if tag == _TAG_INT:
        return reader.read_int()
    if tag == _TAG_FLOAT:
        return struct.unpack(">d", reader.read_bytes(8))[0]
    if tag == _TAG_STR:
        return reader.read_str()
    if tag == _TAG_LIST:
        count = reader.read_uvarint()
        if count > reader.remaining():
            raise UnfoldError("corrupt data: list count exceeds payload")
        return [_unfold_tagged(reader, None, depth + 1) for _ in range(count)]
    if tag == _TAG_DICT:
        count = reader.read_uvarint()
        if count > reader.remaining():
            raise UnfoldError("corrupt data: dict count exceeds payload")
        result = {}
        previous = None
        for _ in range(count):
            key = reader.read_str()
            if previous is not None and key <= previous:
                raise UnfoldError(
                    "corrupt data: dict keys not in canonical order"
                )
            previous = key
            result[key] = _unfold_tagged(reader, None, depth + 1)
        return result
    raise UnfoldError("corrupt data: unknown tag 0x%02x" % tag)


def _descend_tagged(reader, tag, path, depth):
    head, rest = path[0], path[1:]
    if tag == _TAG_DICT:
        if not isinstance(head, str):
            raise UnfoldError(
                "path element %r does not address a dict key" % (head,)
            )
        count = reader.read_uvarint()
        if count > reader.remaining():
            raise UnfoldError("corrupt data: dict count exceeds payload")
        found = _MISSING
        previous = None
        for _ in range(count):
            key = reader.read_str()
            if previous is not None and key <= previous:
                raise UnfoldError(
                    "corrupt data: dict keys not in canonical order"
                )
            previous = key
            if key == head:
                found = _unfold_tagged(reader, rest or None, depth + 1)
            else:
                _skip_tagged(reader, depth + 1)
        if found is _MISSING:
            raise UnfoldError("path not found: no key %r" % (head,))
        return found
    if tag == _TAG_LIST:
        index = _path_index(head, "list")
        count = reader.read_uvarint()
        if count > reader.remaining():
            raise UnfoldError("corrupt data: list count exceeds payload")
        target = index + count if index < 0 else index
        if not 0 <= target < count:
            raise UnfoldError(
                "path not found: index %d out of range (len %d)"
                % (index, count)
            )
        found = _MISSING
        for i in range(count):
            if i == target:
                found = _unfold_tagged(reader, rest or None, depth + 1)
            else:
                _skip_tagged(reader, depth + 1)
        return found
    raise UnfoldError(
        "path does not address into a scalar value at %r" % (head,)
    )


def _skip_tagged(reader, depth):
    """Advance past one tagged value without materialising it."""
    if depth > _MAX_DEPTH:
        raise UnfoldError("data nested deeper than %d levels" % _MAX_DEPTH)
    tag = reader.read_byte()
    if tag in (_TAG_NONE, _TAG_FALSE, _TAG_TRUE):
        return
    if tag == _TAG_INT:
        reader.read_uvarint()
    elif tag == _TAG_FLOAT:
        reader.read_bytes(8)
    elif tag == _TAG_STR:
        reader.skip_str()
    elif tag == _TAG_LIST:
        count = reader.read_uvarint()
        if count > reader.remaining():
            raise UnfoldError("corrupt data: list count exceeds payload")
        for _ in range(count):
            _skip_tagged(reader, depth + 1)
    elif tag == _TAG_DICT:
        count = reader.read_uvarint()
        if count > reader.remaining():
            raise UnfoldError("corrupt data: dict count exceeds payload")
        for _ in range(count):
            reader.skip_str()
            _skip_tagged(reader, depth + 1)
    else:
        raise UnfoldError("corrupt data: unknown tag 0x%02x" % tag)


def _path_index(head, what):
    if isinstance(head, bool) or not isinstance(head, int):
        raise UnfoldError(
            "path element %r does not address a %s index" % (head, what)
        )
    return head


class _Missing:
    pass


_MISSING = _Missing()


def _unfold_patterned(reader, pattern, path, depth):
    if depth > _MAX_DEPTH:
        raise UnfoldError("data nested deeper than %d levels" % _MAX_DEPTH)
    ptype = pattern["type"]
    if ptype == "any":
        return _unfold_tagged(reader, path, depth)
    if path:
        return _descend_patterned(reader, pattern, path, depth)
    if ptype == "null":
        return None
    if ptype == "bool":
        byte = reader.read_byte()
        if byte not in (0, 1):
            raise UnfoldError("corrupt data: invalid bool byte %d" % byte)
        return bool(byte)
    if ptype == "int":
        return reader.read_int()
    if ptype == "float":
        return struct.unpack(">d", reader.read_bytes(8))[0]
    if ptype == "str":
        return reader.read_str()
    if ptype == "array":
        count = reader.read_uvarint()
        if count > _MAX_PATTERNED_ARRAY:
            raise UnfoldError(
                "corrupt data: patterned array longer than %d items"
                % _MAX_PATTERNED_ARRAY
            )
        return [
            _unfold_patterned(reader, pattern["items"], None, depth + 1)
            for _ in range(count)
        ]
    if ptype == "object":
        fields = pattern["fields"]
        return {
            name: _unfold_patterned(reader, fields[name], None, depth + 1)
            for name in sorted(fields)
        }
    raise UnfoldError("unknown pattern type: %r" % (ptype,))  # pragma: no cover


def _descend_patterned(reader, pattern, path, depth):
    ptype = pattern["type"]
    head, rest = path[0], path[1:]
    if ptype == "object":
        if not isinstance(head, str):
            raise UnfoldError(
                "path element %r does not address an object field" % (head,)
            )
        fields = pattern["fields"]
        if head not in fields:
            raise UnfoldError("path not found: no field %r in pattern" % (head,))
        found = _MISSING
        for name in sorted(fields):
            if name == head:
                found = _unfold_patterned(
                    reader, fields[name], rest or None, depth + 1
                )
            else:
                _skip_patterned(reader, fields[name], depth + 1)
        return found
    if ptype == "array":
        index = _path_index(head, "array")
        count = reader.read_uvarint()
        if count > _MAX_PATTERNED_ARRAY:
            raise UnfoldError(
                "corrupt data: patterned array longer than %d items"
                % _MAX_PATTERNED_ARRAY
            )
        target = index + count if index < 0 else index
        if not 0 <= target < count:
            raise UnfoldError(
                "path not found: index %d out of range (len %d)"
                % (index, count)
            )
        found = _MISSING
        for i in range(count):
            if i == target:
                found = _unfold_patterned(
                    reader, pattern["items"], rest or None, depth + 1
                )
            else:
                _skip_patterned(reader, pattern["items"], depth + 1)
        return found
    raise UnfoldError(
        "path does not address into a %s value at %r" % (ptype, head)
    )


def _skip_patterned(reader, pattern, depth):
    """Advance past one patterned value without materialising it."""
    if depth > _MAX_DEPTH:
        raise UnfoldError("data nested deeper than %d levels" % _MAX_DEPTH)
    ptype = pattern["type"]
    if ptype == "any":
        _skip_tagged(reader, depth)
    elif ptype == "null":
        return
    elif ptype == "bool":
        byte = reader.read_byte()
        if byte not in (0, 1):
            raise UnfoldError("corrupt data: invalid bool byte %d" % byte)
    elif ptype == "int":
        reader.read_uvarint()
    elif ptype == "float":
        reader.read_bytes(8)
    elif ptype == "str":
        reader.skip_str()
    elif ptype == "array":
        count = reader.read_uvarint()
        if count > _MAX_PATTERNED_ARRAY:
            raise UnfoldError(
                "corrupt data: patterned array longer than %d items"
                % _MAX_PATTERNED_ARRAY
            )
        for _ in range(count):
            _skip_patterned(reader, pattern["items"], depth + 1)
    elif ptype == "object":
        fields = pattern["fields"]
        for name in sorted(fields):
            _skip_patterned(reader, fields[name], depth + 1)
    else:  # pragma: no cover
        raise UnfoldError("unknown pattern type: %r" % (ptype,))


def unfold(data, pattern=None, path=None):
    """Unfold *data* produced by :func:`fold` back into shape.

    Pass the same *pattern* used to fold (a mismatch -- including
    supplying a pattern for unpatterned data or vice versa -- raises
    :class:`UnfoldError`).  *path*, a list of dict keys / list
    indices, unfolds only that sub-shape.  Corrupt, truncated, or
    trailing-garbage data raises :class:`UnfoldError`.
    """
    if isinstance(data, (bytearray, memoryview)):
        data = bytes(data)
    if not isinstance(data, bytes):
        raise UnfoldError(
            "folded data must be bytes, got %s" % type(data).__name__
        )
    if path is not None:
        if not isinstance(path, (list, tuple)):
            raise UnfoldError("path must be a list of keys/indices")
        path = list(path) or None
        if path is not None:
            for element in path:
                if isinstance(element, bool) or not isinstance(
                    element, (str, int)
                ):
                    raise UnfoldError(
                        "path elements must be strings or ints, got %r"
                        % (element,)
                    )

    minimum = len(_MAGIC) + 2 + 1 + _CRC_LEN  # magic+ver+flags+len+crc
    if len(data) < minimum:
        raise UnfoldError("truncated data: shorter than an origami header")
    if data[:len(_MAGIC)] != _MAGIC:
        raise UnfoldError("not origami data: bad magic")
    version = data[4]
    if version != _VERSION:
        raise UnfoldError("unsupported origami format version: %d" % version)
    flags = data[5]
    if flags & ~_KNOWN_FLAGS:
        raise UnfoldError("corrupt data: unknown header flags 0x%02x" % flags)
    has_pattern = bool(flags & _FLAG_PATTERN)

    normalised = None
    if pattern is not None:
        normalised = _normalise_pattern(pattern, UnfoldError)
    if has_pattern and normalised is None:
        raise UnfoldError(
            "data was folded with a pattern; unfold needs that pattern"
        )
    if normalised is not None and not has_pattern:
        raise UnfoldError(
            "data was folded without a pattern but a pattern was given"
        )

    pos = 6
    if has_pattern:
        if len(data) < pos + _FINGERPRINT_LEN + 1 + _CRC_LEN:
            raise UnfoldError("truncated data: incomplete pattern header")
        fingerprint = data[pos:pos + _FINGERPRINT_LEN]
        pos += _FINGERPRINT_LEN
        if fingerprint != _fingerprint(normalised):
            raise UnfoldError(
                "wrong pattern: fingerprint does not match the pattern "
                "this data was folded with"
            )

    # Payload length, then exactly that many bytes, then the CRC.
    reader = _Reader(data, pos, len(data) - _CRC_LEN)
    payload_len = reader.read_uvarint()
    payload_start = reader.pos
    if payload_len != reader.remaining():
        raise UnfoldError(
            "truncated or trailing data: header declares %d payload "
            "bytes, %d present" % (payload_len, reader.remaining())
        )

    stored_crc = struct.unpack(">I", data[len(data) - _CRC_LEN:])[0]
    actual_crc = zlib.crc32(data[:len(data) - _CRC_LEN]) & 0xFFFFFFFF
    if stored_crc != actual_crc:
        raise UnfoldError("corrupt data: CRC-32 integrity check failed")

    reader = _Reader(data, payload_start, payload_start + payload_len)
    if normalised is None:
        result = _unfold_tagged(reader, path, 0)
    else:
        result = _unfold_patterned(reader, normalised, path, 0)
    if reader.remaining() != 0:
        raise UnfoldError(
            "corrupt data: %d unconsumed payload bytes" % reader.remaining()
        )
    return result
