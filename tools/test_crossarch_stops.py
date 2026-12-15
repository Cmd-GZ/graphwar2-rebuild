#!/usr/bin/env python3
"""Regression checks for intentional stops, without any game files."""
import unittest
from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_PC

from crossarch_emu import A64, MAGIC

START = 0x10000


class ArmStops(unittest.TestCase):
    def setUp(self):
        self.vm = A64.__new__(A64)
        self.vm.uc = uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        uc.mem_map(START, 4096)
        uc.mem_map(MAGIC, 4096)
        # nop; mov x0, #42; ret
        uc.mem_write(START, bytes.fromhex('1f2003d5 400580d2 c0035fd6'))

    def test_hit_only_for_one_call(self):
        self.assertEqual(self.vm.call(START, (7,), stop_at=START + 4), 7)
        self.assertEqual(self.vm.uc.reg_read(UC_ARM64_REG_PC), START + 4)
        self.assertEqual(self.vm.call(START), 42)
        self.assertEqual(self.vm.call(START, stop_at=START + 16), 42)

    def test_limit_on_same_pc_is_not_a_hit(self):
        with self.assertRaisesRegex(RuntimeError, 'instruction limit at 0x10004'):
            self.vm.call(START, max_steps=1, stop_at=START + 4)
        self.assertEqual(self.vm.call(START), 42)

    def test_unrequested_stop_is_an_error(self):
        self.vm.uc.hook_add(UC_HOOK_CODE, lambda uc, *_: uc.emu_stop(), begin=START, end=START)
        with self.assertRaisesRegex(RuntimeError, 'unexpected stop'):
            self.vm.call(START, stop_at=START + 4)


if __name__ == '__main__':
    unittest.main()
