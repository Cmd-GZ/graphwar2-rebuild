"""Distinguish a valid Node spill from an unrelated value in the same slot."""

import unittest

from android_grid import inline_release_end
from android_ready import Image


class NodeSpillTest(unittest.TestCase):
    sites = (40, 80, 120, 160, 200)

    def sample(self, handle="x21", instance="x26"):
        image = Image.__new__(Image)
        image.code = dict.fromkeys(range(0, 200, 4), ("nop", ""))
        image.code[8] = "stp", f"{handle}, {instance}, [sp, #0x60]"
        for site in self.sites[:4]:
            image.code[site - 12] = "mov", f"x1, {instance}"
            image.code[site - 8] = "mov", f"x0, {handle}"
        image.code[52] = "str", f"{handle}, [sp, #0x30]"
        image.code[180] = "ldr", "x20, [sp, #0x30]"
        image.code[192] = "mov", "x0, x20"
        return image

    def test_same_or_different_register(self):
        for pair in (("x20", "x28"), ("x20", "x26"), ("x21", "x26")):
            with self.subTest(pair=pair):
                self.sample(*pair).node_spill(self.sites)

    def test_unrelated_value_cannot_supply_the_first_word(self):
        for pc, ins in (
            (8, ("stp", "x20, x26, [sp, #0x60]")),
            (28, ("mov", "x1, x21")),
            (72, ("mov", "x0, x26")),
            (52, ("str", "x20, [sp, #0x30]")),
            (52, ("str", "x21, [sp, #0x28]")),
            (56, ("str", "x26, [sp, #0x30]")),
            (180, ("ldr", "x20, [sp, #0x28]")),
            (192, ("mov", "x0, x21")),
        ):
            image = self.sample()
            image.code[pc] = ins
            with self.subTest(pc=pc, ins=ins), self.assertRaises(AssertionError):
                image.node_spill(self.sites)

    def test_reload_must_precede_move(self):
        image = self.sample()
        image.code[180], image.code[192] = image.code[192], image.code[180]
        with self.assertRaises(AssertionError):
            image.node_spill(self.sites)


class SplitNodeSpillTest(unittest.TestCase):
    sites = (40, 80, 120, 160, 200, 240, 280)

    def sample(self):
        image = Image.__new__(Image)
        image.code = dict.fromkeys(range(0, 280, 4), ("nop", ""))
        # Register preservation is checked against the instruction bytes.
        image.rd = lambda address, size: bytes.fromhex("1f2003d5") * (size // 4)
        image.code.update({
            28: ("mov", "x1, x20"),
            32: ("mov", "x0, x21"),
            52: ("str", "x20, [sp, #0x98]"),
            56: ("str", "x21, [sp, #0x88]"),
            184: ("ldr", "x19, [sp, #0x88]"),
            188: ("ldr", "x1, [sp, #0x98]"),
            192: ("mov", "x0, x19"),
            228: ("ldr", "x1, [sp, #0x98]"),
            232: ("mov", "x0, x19"),
            264: ("ldr", "x20, [sp, #0x98]"),
            268: ("mov", "x0, x19"),
            272: ("mov", "x1, x20"),
        })
        return image

    def test_saved_words_reach_the_expected_casts(self):
        image = self.sample()
        image.node_spill(self.sites)
        self.assertEqual(image.node_reloads, {200: (19, 0x88, 0), 280: (20, 0x98, 1)})

    def test_swapped_overwritten_or_late_words(self):
        for pc, ins in (
            (52, ("str", "x21, [sp, #0x98]")),
            (56, ("str", "x20, [sp, #0x88]")),
            (76, ("str", "x21, [sp, #0x88]")),
            (184, ("ldr", "x19, [sp, #0x98]")),
            (188, ("ldr", "x1, [sp, #0x88]")),
            (232, ("mov", "x0, x20")),
            (264, ("ldr", "x20, [sp, #0x88]")),
        ):
            image = self.sample()
            image.code[pc] = ins
            with self.subTest(pc=pc), self.assertRaises(AssertionError):
                image.node_spill(self.sites)
        for pc in (52, 56):
            image = self.sample()
            image.code[pc], image.code[216] = image.code[216], image.code[pc]
            with self.subTest(late=pc), self.assertRaises(AssertionError):
                image.node_spill(self.sites)


class GridReleaseTest(unittest.TestCase):
    def test_stack_pointer_setup_before_drop(self):
        code = {
            4: ("add", "x20, sp, #0x1a0"),
            8: ("ldr", "x1, [sp, #0x200]"),
            12: ("cbz", "x1, #0x1c"),
            16: ("mov", "x0, x19"),
            20: ("mov", "w2, #1"),
            24: ("bl", "#0x400"),
            28: ("ldr", "x9, [sp, #0x70]"),
            32: ("ldr", "x8, [x9, #0x10]"),
            36: ("sub", "x8, x8, #1"),
            40: ("str", "x8, [x9, #0x10]"),
            44: ("ldr", "x9, [sp, #0x88]"),
            48: ("ldr", "x8, [x9, #0x10]"),
            52: ("add", "x8, x8, #1"),
            56: ("str", "x8, [x9, #0x10]"),
            60: ("ldr", "w8, [sp, #0xac]"),
            64: ("tbz", "w8, #0, #0x50"),
        }

        def end(fragment):
            return inline_release_end(fragment, 0, 0x400, 0x70, 0x88)

        self.assertEqual(end(code), 60)
        for pc in code:
            with self.subTest(omitted=pc), self.assertRaises((AssertionError, ValueError)):
                end(code | {pc: ("nop", "")})
        for pc, inst in (
            (4, ("add", "x20, sp, #0x198")),
            (8, ("ldr", "x1, [sp, #0x208]")),
            (28, code[44]),
            (44, code[28]),
            (60, ("ldr", "w8, [sp, #0x88]")),
            (64, ("tbz", "w8, #0, #0x4c")),
        ):
            with self.subTest(pc=pc), self.assertRaises((AssertionError, ValueError)):
                end(code | {pc: inst})

    def test_release_uses_the_original_loader_and_owner(self):
        code = {
            4: ("ldr", "x21, [sp, #0x88]"),
            8: ("add", "x20, sp, #0x1a0"),
            12: ("ldr", "x1, [sp, #0x200]"),
            16: ("cbz", "x1, #0x20"),
            20: ("mov", "x0, x19"),
            24: ("mov", "w2, #1"),
            28: ("bl", "#0x400"),
            32: ("ldr", "x8, [x22, #0x10]"),
            36: ("sub", "x8, x8, #1"),
            40: ("str", "x8, [x22, #0x10]"),
            44: ("ldr", "x8, [x23, #0x10]"),
            48: ("add", "x8, x8, #1"),
            52: ("str", "x8, [x23, #0x10]"),
            56: ("ldr", "w8, [sp, #0xa4]"),
        }

        def end(fragment):
            return inline_release_end(fragment, 0, 0x400, 0xC0, 0x80, owner_reg=23)

        self.assertEqual(end(code), 56)
        for pc, inst in (
            (28, ("bl", "#0x404")),
            (36, ("add", "x8, x8, #1")),
            (40, ("str", "x8, [x23, #0x10]")),
            (48, ("sub", "x8, x8, #1")),
            (52, ("str", "x8, [x22, #0x10]")),
            (56, ("ldr", "w8, [sp, #0x80]")),
        ):
            with self.subTest(pc=pc), self.assertRaises(AssertionError):
                end(code | {pc: inst})

    def test_reload_owner_during_x25_loader_release(self):
        code = {
            4: ("adrp", "x24, #0x9000"),
            8: ("ldr", "x23, [sp, #0xa8]"),
            12: ("add", "x20, sp, #0x1a0"),
            16: ("ldr", "x24, [x24, #0xbb0]"),
            20: ("ldr", "x1, [sp, #0x200]"),
            24: ("cbz", "x1, #0x28"),
            28: ("mov", "x0, x19"),
            32: ("mov", "w2, #1"),
            36: ("bl", "#0x400"),
            40: ("ldr", "x8, [x25, #0x10]"),
            44: ("ldr", "x9, [sp, #0x70]"),
            48: ("sub", "x8, x8, #1"),
            52: ("str", "x8, [x25, #0x10]"),
            56: ("ldr", "x8, [x9, #0x10]"),
            60: ("add", "x8, x8, #1"),
            64: ("str", "x8, [x9, #0x10]"),
            68: ("ldr", "w8, [sp, #0x94]"),
            72: ("tbz", "w8, #0, #0x58"),
        }

        def end(fragment):
            return inline_release_end(fragment, 0, 0x400, 0xC0, 0x70, owner_reg=22, root=0xA8)

        self.assertEqual(end(code), 68)
        for pc, inst in (
            (8, ("ldr", "x23, [sp, #0xc0]")),
            (24, ("cbz", "x1, #0x2c")),
            (40, ("ldr", "x8, [x22, #0x10]")),
            (44, ("ldr", "x9, [sp, #0xa8]")),
            (48, ("add", "x8, x8, #1")),
            (52, ("str", "x8, [x9, #0x10]")),
            (56, ("ldr", "x8, [x22, #0x10]")),
            (60, ("sub", "x8, x8, #1")),
            (64, ("str", "x8, [x25, #0x10]")),
            (68, ("ldr", "w8, [sp, #0xc0]")),
            (72, ("tbz", "w8, #0, #0x54")),
        ):
            with self.subTest(pc=pc), self.assertRaises(AssertionError):
                end(code | {pc: inst})

    def test_release_with_root_in_x28_and_early_flag(self):
        code = {
            4: ("ldp", "x24, x20, [sp, #0x68]"),
            8: ("adrp", "x26, #0x9000"),
            12: ("ldr", "x23, [sp, #0x48]"),
            16: ("ldr", "w25, [sp, #0x64]"),
            20: ("ldr", "x26, [x26, #0xf48]"),
            24: ("ldr", "x1, [sp, #0x200]"),
            28: ("cbz", "x1, #0x2c"),
            32: ("mov", "x0, x19"),
            36: ("mov", "w2, #1"),
            40: ("bl", "#0x400"),
            44: ("ldr", "x8, [x22, #0x10]"),
            48: ("sub", "x8, x8, #1"),
            52: ("str", "x8, [x22, #0x10]"),
            56: ("ldr", "x8, [x27, #0x10]"),
            60: ("add", "x8, x8, #1"),
            64: ("str", "x8, [x27, #0x10]"),
            68: ("tbz", "w25, #0, #0x54"),
        }

        def end(fragment):
            return inline_release_end(fragment, 0, 0x400, 0x98, 0x78, owner_reg=27, root=0x48)

        self.assertEqual(end(code), 68)
        for pc, inst in (
            (12, ("ldr", "x23, [sp, #0x78]")),
            (16, ("ldr", "w25, [sp, #0x98]")),
            (28, ("cbz", "x1, #0x38")),
            (52, ("str", "x8, [x27, #0x10]")),
            (56, ("ldr", "x8, [x23, #0x10]")),
            (64, ("str", "x8, [x22, #0x10]")),
            (68, ("tbz", "w8, #0, #0x54")),
            (68, ("tbz", "w25, #0, #0x58")),
        ):
            with self.subTest(pc=pc), self.assertRaises(AssertionError):
                end(code | {pc: inst})


if __name__ == "__main__":
    unittest.main()
