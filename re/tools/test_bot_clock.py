"""Timer prefix, search case and Linux symbol selection controls."""
import unittest

from bot_search_inputs import REF_CLOCK, compare, indirect_clock, probes
from bot_worker_entropy import Symbols
from legacy_bot_sites import TURN, resolve_bot


class ClockReceiver(unittest.TestCase):
    # Save the argument in rbx or r14, test the start field, then load
    # the worker pointer into the other register for lock cmpxchg.
    DIRECT = "48 89 fb 83 7f 10 ff 74 12 4c 8b 33"
    BORROWED = "4c 8b 37 41 83 7e 10 ff 74 12 49 8b 1e"
    LOCK_R14 = "f0 41 0f b1 0e"
    LOCK_RBX = "f0 0f b1 0b"

    def decode(self, prefix, lock):
        return indirect_clock(bytes.fromhex(prefix + " " + lock), 0x2000)

    def test_register_allocation_and_indirection(self):
        self.assertFalse(self.decode(self.DIRECT, self.LOCK_R14))
        self.assertTrue(self.decode(self.BORROWED, self.LOCK_RBX))

    def test_rejects_lock_on_receiver_instead_of_registry(self):
        for code, lock in ((self.DIRECT, self.LOCK_RBX), (self.BORROWED, self.LOCK_R14)):
            with self.subTest(code=code), self.assertRaisesRegex(AssertionError, "clock lock"):
                self.decode(code, lock)

    def test_start_field_and_lock_are_both_required(self):
        with self.assertRaisesRegex(AssertionError, "clock lock"):
            self.decode(self.BORROWED.replace("10", "14"), self.LOCK_RBX)
        with self.assertRaisesRegex(AssertionError, "missing clock lock"):
            self.decode(self.DIRECT, "")

    def test_rejects_wrong_pointer_or_clobbered_register(self):
        with self.assertRaisesRegex(AssertionError, "clock pointer"):
            self.decode(self.DIRECT.replace("4c 8b 33", "4c 8b 73 08"), self.LOCK_R14)
        with self.assertRaisesRegex(AssertionError, "clock lock"):
            self.decode(self.BORROWED + " 48 31 db", self.LOCK_RBX)


class SearchTrace(unittest.TestCase):
    @staticmethod
    def rows():
        return {
            c.name: dict(times=[0, 1], words=1, lookups=[], scores=[], sent=[], groups=[1])
            for c in probes()
        }

    def test_different_times_with_the_same_results(self):
        rows = self.rows()
        self.assertEqual(compare(rows, self.rows(), False), [])
        rows["witness_delay"]["times"][1] += 1
        with self.assertRaisesRegex(AssertionError, "times"):
            compare(rows, self.rows(), False)

    def test_missing_extra_and_renamed_cases(self):
        for drop, add in ((True, False), (False, True), (True, True)):
            with self.subTest(drop=drop, add=add):
                rows = self.rows()
                if add:
                    rows["extra"] = rows["witness_delay"]
                if drop:
                    del rows["witness_delay"]
                with self.assertRaisesRegex(AssertionError, "case keys"):
                    compare(rows, self.rows(), False)

    def test_legacy_detection_uses_the_exact_turn_method(self):
        image = object.__new__(Symbols)
        image.symbols = [(1, TURN + "::{{closure}}")]
        self.assertIs(resolve_bot(image, REF_CLOCK, False), image)
        image.symbols.append((2, TURN))
        with self.assertRaisesRegex(AssertionError, "unsupported legacy bot ABI"):
            resolve_bot(image, REF_CLOCK, True)
