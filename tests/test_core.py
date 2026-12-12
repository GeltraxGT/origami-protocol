import math
import struct
import unittest
import zlib

import origami
from origami import FoldError, UnfoldError, fold, unfold

RECORD_PATTERN = {
    "type": "object",
    "fields": {"id": "int", "name": "str", "score": "float",
               "active": "bool", "note": "null"},
}
RECORD = {"id": 7, "name": "crane", "score": 9.5, "active": True,
          "note": None}

NESTED_PATTERN = {
    "type": "object",
    "fields": {
        "user": {"type": "object",
                 "fields": {"id": "int", "tags": {"type": "array",
                                                   "items": "str"}}},
        "items": {"type": "array",
                  "items": {"type": "object",
                            "fields": {"sku": "str", "qty": "int"}}},
        "meta": "any",
    },
}
NESTED = {
    "user": {"id": 42, "tags": ["origami", "紙"]},
    "items": [{"sku": "A-1", "qty": 3}, {"sku": "B-2", "qty": 0}],
    "meta": {"anything": [1, None, {"deep": True}]},
}


def assert_exact(testcase, expected, actual):
    """Equality plus type-exactness (bool is not int, 1 is not 1.0)."""
    testcase.assertEqual(type(expected), type(actual))
    if isinstance(expected, dict):
        testcase.assertEqual(set(expected), set(actual))
        for key in expected:
            assert_exact(testcase, expected[key], actual[key])
    elif isinstance(expected, list):
        testcase.assertEqual(len(expected), len(actual))
        for exp, act in zip(expected, actual):
            assert_exact(testcase, exp, act)
    elif isinstance(expected, float):
        testcase.assertEqual(struct.pack(">d", expected),
                             struct.pack(">d", actual))
    else:
        testcase.assertEqual(expected, actual)


class TestExports(unittest.TestCase):
    def test_version_and_exports(self):
        self.assertTrue(origami.__version__)
        for name in ("fold", "unfold", "FoldError", "UnfoldError"):
            self.assertIn(name, origami.__all__)
            self.assertTrue(hasattr(origami, name))

    def test_errors_are_value_errors(self):
        self.assertTrue(issubclass(FoldError, ValueError))
        self.assertTrue(issubclass(UnfoldError, ValueError))


class TestRoundTripUnpatterned(unittest.TestCase):
    def round_trip(self, value):
        data = fold(value)
        self.assertIsInstance(data, bytes)
        assert_exact(self, value, unfold(data))
        return data

    def test_scalars(self):
        for value in (None, True, False, 0, 1, -1, 63, 64, -64, -65,
                      2**63, -(2**63), 10**100, -(10**100), 10**1000):
            self.round_trip(value)

    def test_floats_bit_exact(self):
        for value in (0.0, -0.0, 1.5, -2.75, 1e308, 5e-324,
                      float("inf"), float("-inf")):
            self.round_trip(value)
        result = unfold(fold(float("nan")))
        self.assertTrue(math.isnan(result))

    def test_strings_unicode(self):
        for value in ("", "hello", "héllo wörld", "紙の鶴 🦢",
                      "combining e\u0301", "\x00\x01\x1f", "a" * 5000):
            self.round_trip(value)

    def test_containers_and_nested_empties(self):
        for value in ([], {}, [[]], {"a": {}}, {"a": [], "b": [{}]},
                      [[[[["deep"]]]]], {"x": {"y": {"z": []}}}):
            self.round_trip(value)

    def test_mixed_nested(self):
        self.round_trip({
            "users": [{"id": 1, "name": "Åsa", "admin": False},
                      {"id": 2, "name": "健", "admin": True}],
            "count": 2, "ratio": 0.5, "extra": None,
        })

    def test_bool_int_float_stay_distinct(self):
        result = unfold(fold([True, 1, 1.0, False, 0, 0.0]))
        self.assertEqual([type(v) for v in result],
                         [bool, int, float, bool, int, float])

    def test_deterministic_regardless_of_dict_order(self):
        a = {"b": 1, "a": [3, {"y": 2, "x": 1}], "c": "s"}
        b = {"c": "s", "a": [3, {"x": 1, "y": 2}], "b": 1}
        self.assertEqual(fold(a), fold(b))
        self.assertEqual(fold(a), fold(a))

    def test_header_magic_and_version(self):
        data = fold({"a": 1})
        self.assertEqual(data[:4], b"ORGM")
        self.assertEqual(data[4], 1)

    def test_unfold_accepts_bytearray_and_memoryview(self):
        data = fold([1, 2, 3])
        self.assertEqual(unfold(bytearray(data)), [1, 2, 3])
        self.assertEqual(unfold(memoryview(data)), [1, 2, 3])

    def test_deeply_nested_within_limit(self):
        value = current = []
        for _ in range(100):
            nxt = []
            current.append(nxt)
            current = nxt
        assert_exact(self, value, unfold(fold(value)))


class TestFoldErrors(unittest.TestCase):
    def test_unsupported_types(self):
        for value in (object(), {1, 2}, (1, 2), b"bytes", 1 + 2j):
            with self.assertRaises(FoldError):
                fold(value)

    def test_unsupported_nested(self):
        with self.assertRaises(FoldError):
            fold({"ok": [1, {"bad": object()}]})

    def test_non_string_dict_keys(self):
        for value in ({1: "a"}, {None: "a"}, {(1, 2): "a"}):
            with self.assertRaises(FoldError):
                fold(value)

    def test_too_deeply_nested(self):
        value = current = []
        for _ in range(300):
            nxt = []
            current.append(nxt)
            current = nxt
        with self.assertRaises(FoldError):
            fold(value)


class TestPatterned(unittest.TestCase):
    def test_record_round_trip(self):
        data = fold(RECORD, RECORD_PATTERN)
        assert_exact(self, RECORD, unfold(data, RECORD_PATTERN))

    def test_nested_pattern_round_trip(self):
        data = fold(NESTED, NESTED_PATTERN)
        assert_exact(self, NESTED, unfold(data, NESTED_PATTERN))

    def test_field_names_not_stored(self):
        records = [{"identifier": i, "display_name": "name-%d" % i}
                   for i in range(50)]
        pattern = {"type": "array",
                   "items": {"type": "object",
                             "fields": {"identifier": "int",
                                        "display_name": "str"}}}
        data = fold(records, pattern)
        self.assertNotIn(b"identifier", data)
        self.assertNotIn(b"display_name", data)
        self.assertLess(len(data), len(fold(records)))
        assert_exact(self, records, unfold(data, pattern))

    def test_pattern_deterministic_and_order_insensitive(self):
        shuffled = {"type": "object",
                    "fields": dict(reversed(list(
                        RECORD_PATTERN["fields"].items())))}
        self.assertEqual(fold(RECORD, RECORD_PATTERN),
                         fold(RECORD, shuffled))

    def test_shorthand_and_alias_patterns(self):
        self.assertEqual(unfold(fold(5, "int"), "integer"), 5)
        self.assertEqual(unfold(fold("x", "string"), "str"), "x")
        self.assertEqual(unfold(fold(1.5, "number"), "float"), 1.5)
        self.assertIs(unfold(fold(True, "boolean"), "bool"), True)
        self.assertIsNone(unfold(fold(None, "none"), "null"))

    def test_any_pattern(self):
        value = {"free": [1, "two", None, {"three": 3.0}]}
        assert_exact(self, value, unfold(fold(value, "any"), "any"))

    def test_empty_object_and_array_patterns(self):
        pattern = {"type": "object",
                   "fields": {"empty_obj": {"type": "object", "fields": {}},
                              "empty_arr": {"type": "array", "items": "int"},
                              "nulls": {"type": "array", "items": "null"}}}
        value = {"empty_obj": {}, "empty_arr": [],
                 "nulls": [None, None, None]}
        assert_exact(self, value, unfold(fold(value, pattern), pattern))

    def test_patterned_big_int_and_unicode(self):
        pattern = {"type": "object",
                   "fields": {"big": "int", "text": "str"}}
        value = {"big": -(10**500), "text": "🦢" * 100}
        assert_exact(self, value, unfold(fold(value, pattern), pattern))

    def test_mismatches_raise_fold_error(self):
        bad = [
            ({"id": "7", "name": "x", "score": 1.0, "active": True,
              "note": None}, RECORD_PATTERN),          # str for int
            (dict(RECORD, id=True), RECORD_PATTERN),    # bool for int
            (dict(RECORD, active=1), RECORD_PATTERN),   # int for bool
            (dict(RECORD, score=1), RECORD_PATTERN),    # int for float
            (dict(RECORD, note="hi"), RECORD_PATTERN),  # str for null
            ({k: v for k, v in RECORD.items() if k != "name"},
             RECORD_PATTERN),                           # missing field
            (dict(RECORD, extra=1), RECORD_PATTERN),    # extra field
            ([1, 2], RECORD_PATTERN),                   # list for object
            ({"a": 1}, {"type": "array", "items": "int"}),
            ([1, "two"], {"type": "array", "items": "int"}),
            ("x", "int"),
        ]
        for value, pattern in bad:
            with self.assertRaises(FoldError, msg=repr(value)):
                fold(value, pattern)

    def test_malformed_patterns_raise_fold_error(self):
        for pattern in ({"type": "nope"}, {"fields": {}},
                        {"type": "object"},
                        {"type": "object", "fields": []},
                        {"type": "array"},
                        {"type": "int", "fields": {}},
                        {"type": "object", "fields": {"a": "wat"}},
                        {"type": "int", "surprise": True},
                        42, ["int"]):
            with self.assertRaises(FoldError, msg=repr(pattern)):
                fold(1, pattern)


class TestUnfoldErrors(unittest.TestCase):
    def test_wrong_pattern(self):
        data = fold(RECORD, RECORD_PATTERN)
        other = {"type": "object",
                 "fields": dict(RECORD_PATTERN["fields"], id="str")}
        with self.assertRaises(UnfoldError):
            unfold(data, other)

    def test_pattern_presence_mismatch(self):
        with self.assertRaises(UnfoldError):
            unfold(fold(RECORD, RECORD_PATTERN))            # pattern omitted
        with self.assertRaises(UnfoldError):
            unfold(fold(RECORD), RECORD_PATTERN)            # pattern added

    def test_malformed_pattern_on_unfold(self):
        with self.assertRaises(UnfoldError):
            unfold(fold(RECORD, RECORD_PATTERN), {"type": "nope"})

    def test_not_bytes_and_garbage(self):
        for data in ("string", 123, None, b"", b"hello world, not origami"):
            with self.assertRaises(UnfoldError, msg=repr(data)):
                unfold(data)

    def test_truncated(self):
        data = fold({"users": [{"id": 1, "name": "Åsa"}] * 5})
        for cut in (1, 5, len(data) // 2, len(data) - 1):
            with self.assertRaises(UnfoldError, msg="cut=%d" % cut):
                unfold(data[:cut])

    def test_trailing_garbage(self):
        with self.assertRaises(UnfoldError):
            unfold(fold([1, 2]) + b"\x00")

    def test_corruption_detected_anywhere(self):
        data = bytearray(fold({"a": "some text here", "b": [1, 2, 3]}))
        for pos in (6, 8, len(data) // 2, len(data) - 5):
            broken = bytearray(data)
            broken[pos] ^= 0xFF
            with self.assertRaises(UnfoldError, msg="pos=%d" % pos):
                unfold(bytes(broken))

    def test_bad_magic_and_version(self):
        data = fold(1)
        with self.assertRaises(UnfoldError):
            unfold(b"XXXX" + data[4:])
        broken = bytearray(data)
        broken[4] = 99
        # Fix the CRC so only the version is wrong.
        broken[-4:] = struct.pack(
            ">I", zlib.crc32(bytes(broken[:-4])) & 0xFFFFFFFF)
        with self.assertRaises(UnfoldError):
            unfold(bytes(broken))

    def test_forged_payload_with_valid_crc_still_rejected(self):
        # Hand-build a payload with an unknown tag but a correct CRC:
        # structural validation must reject it, not just the checksum.
        payload = b"\x7f"
        header = b"ORGM" + bytes([1, 0, len(payload)])
        body = header + payload
        forged = body + struct.pack(
            ">I", zlib.crc32(body) & 0xFFFFFFFF)
        with self.assertRaises(UnfoldError):
            unfold(forged)


class TestPartialUnfold(unittest.TestCase):
    VALUE = {"user": {"id": 42, "name": "Åsa", "tags": ["a", "b", "c"]},
             "items": [{"sku": "A-1", "qty": 3},
                       {"sku": "B-2", "qty": 5}],
             "count": 2}

    def test_partial_unpatterned(self):
        data = fold(self.VALUE)
        self.assertEqual(unfold(data, path=["user", "name"]), "Åsa")
        self.assertEqual(unfold(data, path=["items", 1, "qty"]), 5)
        self.assertEqual(unfold(data, path=["user", "tags", -1]), "c")
        assert_exact(self, self.VALUE["user"],
                     unfold(data, path=["user"]))
        assert_exact(self, self.VALUE, unfold(data, path=[]))

    def test_partial_patterned(self):
        data = fold(NESTED, NESTED_PATTERN)
        self.assertEqual(
            unfold(data, NESTED_PATTERN, path=["user", "tags", 1]), "紙")
        self.assertEqual(
            unfold(data, NESTED_PATTERN, path=["items", -1, "sku"]), "B-2")
        self.assertEqual(
            unfold(data, NESTED_PATTERN, path=["meta", "anything", 2]),
            {"deep": True})

    def test_partial_top_level_list(self):
        data = fold([10, 20, 30])
        self.assertEqual(unfold(data, path=[0]), 10)
        self.assertEqual(unfold(data, path=[-3]), 10)

    def test_bad_paths_raise_unfold_error(self):
        data = fold(self.VALUE)
        for path in (["nope"], ["items", 5], ["items", -5],
                     ["count", "x"], ["user", 0], [0], ["items", "sku"],
                     "user", [None], [True], [1.5]):
            with self.assertRaises(UnfoldError, msg=repr(path)):
                unfold(data, path=path)

    def test_bad_patterned_paths(self):
        data = fold(NESTED, NESTED_PATTERN)
        for path in (["nope"], ["items", 9], ["user", "id", "x"]):
            with self.assertRaises(UnfoldError, msg=repr(path)):
                unfold(data, NESTED_PATTERN, path=path)

    def test_partial_still_detects_corruption_elsewhere(self):
        data = bytearray(fold(self.VALUE))
        data[-6] ^= 0xFF  # inside payload, away from the target
        with self.assertRaises(UnfoldError):
            unfold(bytes(data), path=["count"])


if __name__ == "__main__":
    unittest.main()
