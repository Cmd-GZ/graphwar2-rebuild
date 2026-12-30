"""Synthetic mutation and specimen checks. No DLL is loaded."""

import contextlib
import ctypes as C
import io
import math
import struct
import unittest
from hashlib import sha256
from itertools import permutations
from unittest.mock import Mock

import windows_mutation_exp as probe
import windows_mutation_sample as sample


class Identity(unittest.TestCase):
    def test_mutation_roles(self):
        from windows_mutation_threshold import mutation_entry

        fn = "18FunctionRandomizer15mutate_function"
        original = f"_ZN12graphwarrust13math_function{fn}17h0123456789abcdefE"
        legacy = original.replace("12graphwarrust", "11gw2_rebuild")
        modern = f"_RNvMs_NtCsab12_11gw2_rebuild13math_functionNtB4_{fn}"
        for name in (original, legacy, modern):
            text = {10: {"unused"}, 13: {name}}
            self.assertEqual(mutation_entry(text, name == original), 13)
            with self.assertRaisesRegex(ValueError, "owner"):
                mutation_entry(text, name != original)
        for invalid in (legacy + ".cold", modern + "1x", "prefix" + legacy):
            with self.assertRaises(ValueError):
                mutation_entry({13: {invalid}}, False)
        for text in ({}, {13: {legacy}, 17: {modern}}, {13: {modern, legacy}}):
            with self.assertRaises(ValueError):
                mutation_entry(text, False)

    def test_compact_sample_identity(self):
        code = bytearray(sample.COMPACT[0])
        image = Mock(image_base=0x400000)
        image.sec.return_value = {"vaddr": 0, "idx": 1}
        image.u64.side_effect = lambda va: va + 4096
        image.read.side_effect = lambda va, size: bytes(size)
        # Zero displacements point to the byte immediately after each operand.
        labels = [(str(pc), pc, 1) for pc in range(len(code))]
        image.symbols.return_value = labels

        def digest():
            return sample.compact_digest(image, 0, code)

        clean = digest()
        self.assertEqual(sum(c.args[1] == 257 * 8 for c in image.read.call_args_list), 2)
        image.image_base += 0x10000
        self.assertEqual(digest(), clean)
        code[0x4D] = 1
        self.assertNotEqual(digest(), clean)
        code[0x4D] = 0
        code[0x1FF] = 1
        self.assertNotEqual(digest(), clean)
        code[0x1FF] = 0
        image.read.side_effect = lambda va, n: bytes(n - 1) + bytes([int(n > 16)])
        self.assertNotEqual(digest(), clean)
        image.read.side_effect = lambda va, n: bytes(n - 1)
        with self.assertRaisesRegex(ValueError, "constant"):
            digest()
        image.read.side_effect = lambda va, size: bytes(size)
        for names in ([], labels + [("alias", 0x203, 1)]):
            image.symbols.return_value = names
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                digest()

    def test_header_only_change(self):
        from windows_mutation_threshold import register_code

        pe = Mock()
        pe.sections = [{"name": ".text", "vaddr": 5, "vsize": 4, "rawsize": 8}]
        seen = set()
        for i, raw in enumerate((b"head1same", b"head2same", b"head3diff")):
            pe.read.side_effect = lambda offset, n, data=raw: data[offset : offset + n]
            if i == 1:
                with self.assertRaisesRegex(ValueError, "duplicate"):
                    register_code(pe, seen)
            else:
                register_code(pe, seen)
            pe.read.assert_called_with(5, 4)
        self.assertEqual(len(seen), 2)


class Capture(unittest.TestCase):
    def setUp(self):
        self.rows = [
            f"{p}\t{cw}\t{i}\t{w}\t{src:016x}\t{probe.bits(math.exp(probe.value(src))):016x}"
            for p in ("original", "ucrtbase", "msvcrt")
            for cw in ("027f", "037f")
            for i, w, src in probe.DRAWS
        ]

    def read(self, rows, digest=None):
        payload = ("\n".join([probe.HEADER, *rows]) + "\n").encode("ascii")
        path = Mock()
        path.read_bytes.return_value = payload
        with contextlib.redirect_stdout(io.StringIO()):
            table = probe.measurements(path, digest)
        path.read_bytes.assert_called_once_with()
        return table, sha256(payload).hexdigest()

    def test_keys(self):
        table, _ = self.read(reversed(self.rows))
        self.assertEqual(len(table), 42)
        with self.assertRaisesRegex(ValueError, "missing"):
            self.read(self.rows[1:])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.read(self.rows + self.rows[:1])
        for i, change in enumerate(("other", "077f", "34", "218", "bfd8c886bb20d35a")):
            fields = self.rows[0].split("\t")
            fields[i] = change
            with self.subTest(i=i), self.assertRaisesRegex(ValueError, "unknown"):
                self.read(["\t".join(fields)] + self.rows[1:])

    def test_outputs(self):
        for invalid in (
            '"3fe4a0dc877742b2',
            "z" * 16,
            "0000000000000000",
            "0000000000000001",
            "3ff0000000000000",
            "7ff8000000000000",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.read(self.rows[:-1] + [self.rows[-1][:-16] + invalid])
        # Every ordered pair, including a provider not projected onto the DLL.
        for i, j in permutations(range(-7, 0), 2):
            rows = self.rows.copy()
            rows[i] = rows[i][:-16] + rows[j][-16:]
            with (
                self.subTest(i=i, j=j),
                self.assertRaisesRegex(ValueError, "exp bounds"),
            ):
                self.read(rows)

    def test_capture_checksum_distinguishes_adjacent_returns(self):
        rows = self.rows.copy()
        i = next(i for i, r in enumerate(rows) if r.startswith("original\t037f\t108\t"))
        rows[i] = rows[i][:-16] + "3fe4a0dc877742b2"
        table, digest = self.read(rows)
        self.assertEqual(self.read(rows, digest)[0], table)
        rows[i] = rows[i][:-1] + "1"
        self.assertEqual(
            self.read(rows)[0]["original", 0x037F, 108], 0x3FE4A0DC877742B1
        )
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.read(rows, digest)


class SampleFrame(unittest.TestCase):
    def call(self, index, fault=None, *, retry=False):
        draw = probe.TRIALS[-1 if retry else 0][0]
        words, result = (6, 0x40233C2FCF61371E) if retry else (4, 0xC0231DDBDA9C660B)

        def observed(distribution, slot):
            ptr = C.cast(slot, C.POINTER(C.c_void_p))
            addr = ptr[0]
            self.assertEqual(addr % 16, 0)
            self.assertEqual(
                C.string_at(distribution, 16), struct.pack("<dd", 0.0, 10.2)
            )
            self.assertEqual(
                C.string_at(addr + 16 + index * 4, 24),
                struct.pack("<QQQ", sample.HEAD, draw, sample.TAIL),
            )
            cursor = C.c_uint64.from_address(addr + sample.CURSOR)
            self.assertEqual(cursor.value, index)
            cursor.value += words if fault != "cursor" else 2
            if fault == "handle":
                ptr[0] = None
            if fault == "scale":
                C.cast(distribution, C.POINTER(C.c_double))[1] = 1.0
            if fault in ("before", "after", "buffer"):
                offset = {"before": -1, "after": 0x168, "buffer": 16}[fault]
                C.c_ubyte.from_address(addr + offset).value ^= 1
            return probe.value(result ^ int(fault == "result"))

        return sample.sample(observed, draw, index)

    def test_offsets_and_retry(self):
        for index in (0, 13, 58):
            self.assertEqual(self.call(index), (4, 0xC0231DDBDA9C660B))
            self.assertEqual(self.call(index, retry=True), (6, 0x40233C2FCF61371E))

    def test_bad_frame_or_bits(self):
        for fault in (
            "cursor",
            "handle",
            "scale",
            "before",
            "after",
            "buffer",
            "result",
        ):
            with (
                self.subTest(fault=fault),
                self.assertRaisesRegex(ValueError, "unexpected sample"),
            ):
                self.call(58, fault, retry=True)

    def test_reject_unchecked_offset_before_call(self):
        callback = Mock()
        for index in (-1, 1, 59, 64):
            with self.assertRaisesRegex(ValueError, "single-buffer"):
                sample.sample(callback, 0, index)
        callback.assert_not_called()


if __name__ == "__main__":
    unittest.main()
