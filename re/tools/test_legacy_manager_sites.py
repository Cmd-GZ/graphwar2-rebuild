"""Reject ambiguous legacy Rust symbols before comparing manager behavior."""

from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import legacy_manager_sites as sites


class LegacySites(unittest.TestCase):
    def setUp(self):
        self.vm = NS(
            sites=lambda name: {
                "drop_slow": [80, 81],
                "call": [42, 43],
                "get_module_wk": [10, 11],
                "insert": [30, 31],
            }[name.rsplit("::", 1)[1]],
            relative_slots={16: 66},
        )
        # Calls end at the next index. The first arm drops a different Rc.
        self.targets = {49: [10, 20, 30, 81, 11, 20, 31, 80], 50: [80], 42: [80, 80]}

        def calls(vm, owner):
            return [(i, i + 1, pc) for i, pc in enumerate(self.targets[owner])]

        mock = patch.object(sites, "calls", calls)
        mock.start()
        self.addCleanup(mock.stop)

    def test_color_requires_the_right_owner_and_order(self):
        def lookup():
            return sites.color_lookup(self.vm, 49, 50, 20)

        self.assertEqual(lookup(), (11, 5, 6))
        for targets in ([11, 30, 20, 80], [11, 20, 30, 81], [11, 20, 30, 80] * 2):
            self.targets[49] = targets
            with (
                self.subTest(targets=targets),
                self.assertRaisesRegex(AssertionError, "color lookup"),
            ):
                lookup()

    def test_soldier_requires_handler_slot_tail_call_and_same_cleanup(self):
        load = NS(
            mnemonic="mov",
            address=5,
            size=7,
            disp=4,
            operands=[
                NS(type=sites.X86_OP_REG, reg=sites.X86_REG_RSI),
                NS(type=sites.X86_OP_MEM, mem=NS(base=sites.X86_REG_RIP)),
            ],
        )
        jump = NS(mnemonic="jmp", operands=[NS(type=sites.X86_OP_IMM, imm=42)])

        def resolve():
            return sites.soldier_callback(self.vm, 8, 66, 50)

        with patch.object(sites, "function_insns", return_value=[load, jump]) as body:
            self.assertEqual(resolve(), (42, 80))
            for slot, end in ((67, 42), (66, 44)):
                self.vm.relative_slots[16] = slot
                jump.operands[0].imm = end
                with (
                    self.subTest(slot=slot, end=end),
                    self.assertRaisesRegex(AssertionError, "subscription target"),
                ):
                    resolve()
            jump.operands[0].imm = 42
            body.return_value *= 2
            with self.assertRaisesRegex(AssertionError, "subscription target"):
                resolve()
            body.return_value = [load, jump]
            self.targets[42] = [81]
            with self.assertRaisesRegex(AssertionError, "different Rc cleanup"):
                resolve()
            self.targets[42].append(80)
            with self.assertRaisesRegex(AssertionError, "ambiguous Rc cleanup"):
                resolve()

    def test_legacy_requires_known_producer_without_mixed_spelling(self):
        self.vm.symbols = [(123, "gw2_rebuild::M::new")]
        self.vm.binary_file = None
        with patch.object(sites, "rustc_196", return_value=False) as compiler:
            with self.assertRaisesRegex(AssertionError, "compiler"):
                sites.legacy_manager(self.vm, "M")
            compiler.return_value = True
            self.assertTrue(sites.legacy_manager(self.vm, "M"))
            self.vm.symbols.append((144, "<gw2_rebuild::M>::new"))
            with self.assertRaisesRegex(AssertionError, "mixed constructor"):
                sites.legacy_manager(self.vm, "M")


if __name__ == "__main__":
    unittest.main()
