"""Synthetic registration traces. No Capstone, reference images or ledger required."""

import unittest
from unittest.mock import patch

import gdext_method_order as mo


class RegistrationOrder(unittest.TestCase):
    def setUp(self):
        prefix = "graphwarrust::graphwar_button::_::__init::__inner_init::{closure#0}::"
        symbols = {
            mo.FN + "::call_once": {100},
            mo.INTERN: {1},
            mo.INFO + "::from_signature": {2},
            mo.INFO + "::register_extension_class_method": {3},
            f"core::ptr::drop_in_place<{mo.INFO}>": {4},
            prefix + "varcall_fn": {10, 11, 12},
            prefix + "ptrcall_fn": {20, 21, 22},
        }
        self.strings = {9: b"GraphwarButton", 6: b"pressed", 7: b"button_up", 8: b"button_down"}
        self.image = mo.Image("windows", lambda p, n: self.strings[p][:n], {100: 112}, symbols)
        self.slots, self.seq = {}, []
        for j in range(3):
            size = len(self.strings[6 + j])
            for addr in (10 + j, 20 + j):
                self.slots[addr] = {"rsp": {0: 9, 8: 14, 16: 6 + j, 24: size}}
            args = ({"rcx": 6 + j, "edx": size}, {"r8": 10 + j, "r9": 20 + j}, {}, {})
            for k, a in enumerate(args):
                self.seq.append((100 + len(self.seq), k + 1, a, {}))

    def verify(self):
        def decoded(im, pc, wrapper=False):
            return self.slots[pc] if wrapper else (self.seq, 0)

        with patch.object(mo, "calls", decoded):
            return mo.verify(self.image, "graphwar_button", 100)

    def test_valid_and_truncated(self):
        self.assertEqual([r[4] for r in self.verify()], ["pressed", "button_up", "button_down"])
        self.seq.pop()
        with self.assertRaisesRegex(ValueError, "registration calls"):
            self.verify()

    def test_range(self):
        self.image.ends[100] = 111
        with self.assertRaisesRegex(ValueError, "call range"):
            self.verify()

    def test_wrong_order(self):
        self.seq[0][2].update(rcx=7, edx=9)
        with self.assertRaisesRegex(ValueError, "method name"):
            self.verify()

    def test_swapped_roles(self):
        self.seq[1][2].update(r8=20, r9=10)
        with self.assertRaisesRegex(ValueError, "wrapper role"):
            self.verify()

    def test_wrong_method_in_right_role(self):
        self.seq[1][2]["r9"] = 21
        with self.assertRaisesRegex(ValueError, "wrapper literals"):
            self.verify()

    def test_wrapper_slices(self):
        for field in (0, 8, 16, 24):
            with (
                self.subTest(field=field),
                patch.dict(self.slots[10]["rsp"], {field: 8}),
                self.assertRaisesRegex(ValueError, "wrapper literals"),
            ):
                self.verify()

    def test_incomplete_input(self):
        with self.assertRaisesRegex(ValueError, "ledger"):
            mo.inspect([], [])
        ledger = [
            "\t".join([tag, mod, cls] + ["0"] * 17)
            for tag in mo.ABI
            for mod, (cls, _) in mo.SPECS.items()
        ]
        with self.assertRaisesRegex(ValueError, "missing image"):
            mo.inspect(ledger, [])


if __name__ == "__main__":
    unittest.main()
