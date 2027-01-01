"""Small negative controls for the C-41 observer, independent of LLVM and the ABI."""

import unittest

from pending_schedule import (
    check_read_block,
    check_roles,
    inline_result,
    inspect_stores,
    split_sender_offset,
)


class PendingSchedule(unittest.TestCase):
    def test_channel_arguments_come_from_the_call_site(self):
        self.assertIsNone(
            split_sender_offset([(4, 4, "mov", "x0, x19")], 0x1000, False)
        )
        block = [
            (i * 4, 4, op, args)
            for i, (op, args) in enumerate(
                [
                    ("mov", "x8, #-1"),
                    ("ldp", "x1, x2, [x19]"),
                    ("stur", "x8, [x29, #-0xc0]"),
                    ("sub", "x0, x29, #0x30"),
                    ("sub", "x3, x29, #0xc0"),
                    ("bl", "#0x1000"),
                    ("ldur", "x1, [x29, #-0x30]"),
                ]
            )
        ]
        self.assertEqual(split_sender_offset(block, 0x1000, False), 0xC0)
        for i in range(len(block)):
            wrong = block.copy()
            wrong[i] = (4 * i, 4, "nop", "")
            with (
                self.subTest(i=i),
                self.assertRaisesRegex(AssertionError, "split sender"),
            ):
                split_sender_offset(wrong, 0x1000, False)
        for dest, high in [(0x2000, False), (0x1000, True)]:
            with self.subTest(dest=dest), self.assertRaises(AssertionError):
                split_sender_offset(block, dest, high)

    def test_paired_store_and_release_sites_are_not_interchangeable(self):
        effects = [("len", 0), ("cap", 12), ("ptr", 12), ("release", 16), ("drop", 20)]
        ops = "str sub subs str str str".split()
        block = [(4 * n, 4, op, "") for n, op in enumerate(ops)]
        inspect_stores("B", effects, block)
        swapped = [(name, {12: 16, 16: 12}.get(site, site)) for name, site in effects]
        with self.assertRaisesRegex(AssertionError, "unexpected writes"):
            inspect_stores("B", swapped, block)

    def test_clean_rooms_need_both_the_store_order_and_the_read_positions(self):
        samples = (
            ("C-1.96", "C-1.99", 16, "str str ldr sub str ldr subs str"),
            ("C-1.99", "C-1.96", 24, "str str ldr ldr sub subs str str"),
        )
        for order, other, release, ops in samples:
            stores = [("cap", 0), ("ptr", 0), ("len", 4), ("release", release), ("drop", 28)]
            block = [(i * 4, 4, op, "") for i, op in enumerate(ops.split())]
            inspect_stores(order, stores, block)
            with self.assertRaisesRegex(AssertionError, "unexpected publication span"):
                inspect_stores(other, stores, block)
            with self.assertRaisesRegex(AssertionError, "store order"):
                inspect_stores("A", stores, block)

    def test_full_operand_and_opcode(self):
        rows = [
            ("ldr", "x9, [x21, #0x68]"),
            ("mov", "x8, xzr"),
            ("sub", "x10, x12, #1"),
            ("add", "x11, x9, #4"),
        ]
        check_read_block("plain", rows)
        check_read_block("late", [rows[1], rows[0], *rows[2:]])
        for replacement in (("str", "x8, [x21, #0x10]"), ("sub", "x10, x13, #1")):
            with self.assertRaisesRegex(AssertionError, "first block"):
                check_read_block("plain", [*rows[:2], replacement, rows[3]])

    def test_exact_inline_reason(self):
        reason = "with (cost=165, threshold=250)"
        self.assertEqual(inline_result("success", None, reason), 165)
        for why in (reason.replace("250", "2500"), reason + " extra"):
            with self.assertRaisesRegex(AssertionError, "inline reason"):
                inline_result("success", None, why)
        missing = "because its definition is unavailable"
        self.assertIsNone(inline_result("missed", "will not be ", missing))
        with self.assertRaises(AssertionError):
            inline_result("success", None, missing)
        costly = "because too costly to inline (cost=430, threshold=250)"
        self.assertEqual(inline_result("missed", "not ", costly), 430)
        with self.assertRaisesRegex(AssertionError, "inline decision"):
            inline_result("missed", "not ", costly.replace("430", "165"))

    def test_owner_even_with_unchanged_edges(self):
        expected = ("HR", "R", "R")
        check_roles(("HR", "R", "", "", "R:100", ""), *expected)
        for owner, queued in (("H", "R:100"), ("R", "Q:100"), ("R", "R")):
            with self.assertRaises(AssertionError):
                check_roles(("HR", owner, "", "", queued, ""), *expected)


if __name__ == "__main__":
    unittest.main()
