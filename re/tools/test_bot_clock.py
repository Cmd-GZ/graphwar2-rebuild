"""Synthetic x86_64 prefixes for the Linux search timer probe."""
import unittest

from bot_search_inputs import indirect_clock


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
