"""Test release-site discovery separately from guest execution."""

import unittest
from types import SimpleNamespace

from capstone import CS_ARCH_X86, CS_MODE_64, Cs

from event_pump_pair import MASK, Bus, queue_releases

# rcx holds the queue. Its borrow counter is a signed machine word at +16.
ALIAS = "48 8d 41 10"  # lea rax, [rcx+16]
BORROW = "48 c7 41 10 ff ff ff ff"
CLEAR = "48 c7 41 10 00 00 00 00"
INC = "48 ff 00"  # inc qword [rax]


def locate(*parts, limit=0x2000):
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    body = list(md.disasm(bytes.fromhex(" ".join(parts)), 0x1000))
    return queue_releases(body, limit)


class QueueRelease(unittest.TestCase):
    def test_both_encodings(self):
        self.assertEqual(locate(BORROW, CLEAR), {0x1010: 0x1008})
        self.assertEqual(locate(ALIAS, BORROW, INC), {0x100F: 0x100C})
        self.assertEqual(
            locate(ALIAS, BORROW, INC, CLEAR, INC, limit=0x1017),
            {0x100F: 0x100C, 0x1017: 0x100F},
        )

    def test_reject_unrelated_writes(self):
        for case in (
            (ALIAS, INC),  # no borrow
            (BORROW, INC),  # no address
            ("48 8d 41 18", BORROW, INC),  # wrong field
            ("48 8d 42 10", BORROW, INC),  # wrong queue
            ("8d 41 10", BORROW, INC),  # truncated address
            (ALIAS, BORROW, "ff 00"),  # truncated counter
            (ALIAS, BORROW, "48 ff 40 08"),  # wrong displacement
            (BORROW, "48 c7 42 10 00 00 00 00"),  # wrong queue
            (BORROW, "48 c7 41 10 01 00 00 00"),  # nonzero
        ):
            with self.subTest(case=case), self.assertRaises(AssertionError):
                locate(*case)
        with self.assertRaises(AssertionError):
            locate(ALIAS, BORROW, INC, limit=0x100C)

    def test_require_executed_release_for_this_pop(self):
        vm = SimpleNamespace(
            fields={32: "queue"},
            rq=lambda _: MASK,
            current=bytes(72),
            log=[],
            pop_store=None,
            s=SimpleNamespace(pop_store={0x100F: 0x100C}),
        )
        with self.assertRaisesRegex(AssertionError, "release after pop"):
            Bus.store(vm, None, None, 32, 8, 1, None)
        # An unrelated PC cleared this queue. The static candidate alone cannot pass.
        Bus.store(vm, SimpleNamespace(reg_read=lambda _: 0x1234), None, 32, 8, 0, None)
        self.assertEqual(vm.pop_store, 0x1234)
        with self.assertRaisesRegex(AssertionError, "wrong release"):
            Bus.dispatch(vm, SimpleNamespace(reg_read=lambda _: 0x100F))


if __name__ == "__main__":
    unittest.main()
