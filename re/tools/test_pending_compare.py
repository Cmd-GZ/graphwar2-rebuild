"""Exercise the C-41 address exception without ELF inputs or an Android SDK."""

from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pending_compare

from pending_compare import FORMAT, PRINT, SITES, TEMPLATES, handler


START = 0x2000
CALLS = {0x1000: FORMAT, 0x1100: PRINT}
ADRP = 0xD0FFFFE0  # x0, two pages back
ADD = 0x91000000  # x0, x0, #lo12
RET = 0xD65F03C0


def sample(moved=(), corrupt=None):
    code = bytearray()
    ro = bytearray(1024)
    for i, (key, sink) in enumerate(SITES):
        at = i * 256 + (4 if key in moved else 0)
        data = TEMPLATES[key]
        ro[at : at + len(data)] = data
        if key == corrupt:
            ro[at + len(data) - 1] = 1
        code.extend(pack("<II", ADRP, ADD + (at << 10)))
        if sink == FORMAT:
            # add x8, sp, #0x40 ; mov x20, sp
            code.extend(pack("<II", 0x910103E8, 0x910003F4))
        code.extend(pack("<I", 0x910003E1))  # mov x1, sp
        delta = (0x1000 if sink == FORMAT else 0x1100) - (START + len(code))
        code.extend(pack("<I", 0x94000000 | ((delta // 4) & 0x3FFFFFF)))
    code.extend(pack("<I", RET))
    return bytes(code), (0, bytes(ro))


def replace_word(code, index, value):
    return code[:index] + pack("<I", value) + code[index + 4 :]


class BuildPair(unittest.TestCase):
    def test_one_shared_inode_across_different_roles(self):
        with TemporaryDirectory() as temp:
            a, b = Path(temp) / "a", Path(temp) / "b"
            a.mkdir()
            b.mkdir()
            (a / "plain.so").write_bytes(b"sample")
            (a / "early.so").write_bytes(b"control")
            (b / "plain.so").write_bytes(b"third")
            (b / "early.so").hardlink_to(a / "plain.so")

            def inventory(root):
                return {p.name: p.read_bytes() for p in root.iterdir()}, set()

            with (
                patch.object(pending_compare, "products", side_effect=inventory),
                patch.object(pending_compare, "compare") as compare,
                self.assertRaisesRegex(AssertionError, "same physical library"),
            ):
                pending_compare.summarize(a, b)
            compare.assert_not_called()


class LogSites(unittest.TestCase):
    def setUp(self):
        self.a, self.left = sample()
        self.b, self.right = sample(("display", "465", "129"))

    def test_three_address_changes(self):
        words, sites = handler(START, self.a, self.b, (self.left, self.right), CALLS)
        self.assertEqual(words, [4, 28, 68])
        self.assertEqual(list(sites), [0, 24, 64])
        self.assertEqual(
            handler(START, self.a, self.a, (self.left,) * 2, CALLS), ([], {})
        )

    def test_pointers_with_no_consumer(self):
        # These two functions return different pointers to identical bytes.
        a, b = [c[:8] + pack("<I", RET) for c in (self.a, self.b)]
        with self.assertRaises(AssertionError):
            handler(START, a, b, (self.left, self.right), CALLS)

    def test_unchanged_pointer_still_checks_template(self):
        for key in TEMPLATES:
            with self.subTest(key=key), self.assertRaises(AssertionError):
                b, right = sample(corrupt=key)
                handler(START, self.a, b, (self.left, right), CALLS)

    def test_inner_format_relocated(self):
        b, right = sample(("body",))
        words, sites = handler(START, self.a, b, (self.left, right), CALLS)
        self.assertEqual(words, [44])
        self.assertEqual(sites, {40: "body@2028:200>204"})
        for i in (0, 1):
            pair = [self.left, right]
            base, data = pair[i]
            duplicate = data + TEMPLATES["body"]
            pair[i] = base, duplicate
            with (
                self.subTest(side=i),
                self.assertRaisesRegex(AssertionError, "ambiguous event format"),
            ):
                handler(START, self.a, b, pair, CALLS)

    def test_moved_inner_format_must_match_in_full(self):
        b, right = sample(("body",))
        for at in range(len(TEMPLATES["body"])):
            data = bytearray(right[1])
            data[516 + at] ^= 1
            with self.subTest(at=at), self.assertRaises(AssertionError):
                handler(START, self.a, b, (self.left, (0, data)), CALLS)

    def test_only_marked_operands_may_change(self):
        for index, value in (
            (0, ADRP | 1),  # different destination
            (4, ADD | 1),
            (4, ADD | 0x20),  # different base
            (4, ADD | 0x400000),  # shifted immediate
            (4, ADD | 0x2000),  # wrong address
            (4, ADD | 0x40000),  # a different known template
            (80, 0xD503201F),  # unrelated NOP
        ):
            with (
                self.subTest(index=index, value=value),
                self.assertRaises(AssertionError),
            ):
                handler(
                    START,
                    self.a,
                    replace_word(self.b, index, value),
                    (self.left, self.right),
                    CALLS,
                )

    def test_tagged_argument_length(self):
        for pos, word in (
            (16, 0x910007E1),  # add x1, sp, #1
            (32, 0xD101A7A1),  # sub x1, x29, #0x69
        ):
            with self.subTest(pos=pos), self.assertRaises(AssertionError):
                a, b = [replace_word(c, pos, word) for c in (self.a, self.b)]
                handler(START, a, b, (self.left, self.right), CALLS)

    def test_consumer_context(self):
        for index, value in (
            (8, 0x910003E0),  # mov x0, sp clobbers the candidate pointer
            (20, RET),  # no format call
            (20, 0x9400003B),  # wrong BL target
            (80, 0x17FFFFED),  # B enters the ADD without its ADRP
            (80, 0x17FFFFEE),  # B enters after the address pair
            (80, 0x54FFFDE0),  # B.EQ enters the middle of the frame setup
            (80, 0x34FFFE00),  # CBZ enters at the X1 setup
            (80, 0x3607FE20),  # TBZ enters directly at BL
        ):
            with (
                self.subTest(index=index, value=value),
                self.assertRaises(AssertionError),
            ):
                a, b = [replace_word(c, index, value) for c in (self.a, self.b)]
                handler(START, a, b, (self.left, self.right), CALLS)


if __name__ == "__main__":
    unittest.main()
