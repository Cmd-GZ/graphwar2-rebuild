"""Distinguish a valid Node spill from an unrelated value in the same slot."""

import unittest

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


if __name__ == "__main__":
    unittest.main()
