"""Negative controls for Windows method names, dispatch and instruction comparison."""

from struct import pack
from types import SimpleNamespace
import unittest

from capstone import Cs, CS_ARCH_X86, CS_MODE_64

import windows_keypad as keys
import windows_long_press as press


class ControlHistory(unittest.TestCase):
    def test_method_ownership_and_duplicate_names(self):
        raw = press.symbol("graphwarrust", *press.ANIM, "start") + "17h0123456789abcdefE"
        other = raw.replace("LongPress", "Different")
        self.assertEqual(press.stems({1: [other], 2: [raw + ".llvm.321"]}), {"start": 2})
        self.assertEqual(press.stems({1: [raw + ".closure"]}), {})
        with self.assertRaisesRegex(ValueError, "duplicate start"):
            press.stems({1: [raw], 2: [raw]})

    def test_backend_is_not_the_keyboard_callback(self):
        names = [keys.symbol(*keys.INPUT, name) for name in (*keys.NAMES.values(), keys.INSERT)]
        names += [keys.symbol(*keys.MODULE, "new", keys.CLOSURE),
                  keys.symbol(*keys.BACKEND, "button_pressed")]
        table = {i: [name + "17h0123456789abcdefE"] for i, name in enumerate(names)}
        points = keys.identify(table)
        self.assertNotEqual(points["backend"], points["callback"])
        with self.assertRaisesRegex(ValueError, "direct keypad method"):
            keys.identify({**table, 15: [keys.symbol(*keys.MODULE, "button_pressed")]})
        del table[points["callback"]]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            keys.identify(table)

    def shape(self, offset, *, callee="f", constant=1, tail=b"\xc3"):
        # A rel32 call, a load from a separate RIP-relative literal, and a return.
        code = b"\xe8" + pack("<i", offset) + b"\xf3\x0f\x10\x05" + pack("<i", offset) + tail
        md = Cs(CS_ARCH_X86, CS_MODE_64)
        md.detail = True
        constants = {(13 + offset, 4): pack("<I", constant)}
        vm = SimpleNamespace(ops={"f": list(md.disasm(code, 0))}, text={5 + offset: [callee]},
                             rd=lambda ptr, n: constants[ptr, n])
        return press.Animation.shape(vm, "f")

    def test_mask_addresses_but_keep_targets_literals_and_opcodes(self):
        expected = self.shape(512)
        self.assertEqual(expected, self.shape(256))
        self.assertNotEqual(expected, self.shape(512, callee="g"))
        self.assertNotEqual(expected, self.shape(512, constant=0))
        self.assertNotEqual(expected, self.shape(512, tail=b"\x90"))

    def test_branch_must_stay_in_method(self):
        self.shape(64, tail=b"\xeb\x00\xc3")
        with self.assertRaises(ValueError):
            self.shape(64, tail=b"\xeb\x01\xc3")


if __name__ == "__main__":
    unittest.main()
