"""Synthetic C-38/C-45 counterexamples. No images, compiler or emulator needed."""

from struct import pack_into, unpack_from
import unittest

import turn_audit_checks as audit


class TurnBounds(unittest.TestCase):
    def setUp(self):
        self.slots = {24 * i: loc for i, loc in enumerate(audit.EXPECTED_LOCS)}
        self.refs = dict(enumerate(reversed(self.slots)))
        self.refs[45] = 24 * audit.EXPECTED_LOCS.index((233, 49))

    def reject(self, slots, refs, reason):
        with self.assertRaises(AssertionError) as error:
            audit.check_refs("sample", slots, refs)
        self.assertEqual(error.exception.args, (("sample", reason),))

    def test_only_one_coordinate_is_referenced_twice(self):
        self.assertEqual((len(self.slots), len(self.refs)), (45, 46))
        audit.check_refs("sample", self.slots, self.refs)
        # Preserve all 45 slots and 46 references. Change only multiplicities.
        for index in (0, 45):
            with self.subTest(index=index):
                self.reject(self.slots, {**self.refs, index: 0}, "refs")
        self.reject(self.slots, dict(list(self.refs.items())[:-1]), "refs")
        self.reject(self.slots, {**self.refs, 45: -1}, "dangling ref")

    def test_slot_damage_is_distinct_from_reference_damage(self):
        self.reject({**self.slots, 0: (80, 74)}, self.refs, "slots")
        self.reject({**self.slots, 0: self.slots[24]}, self.refs, "slots")
        del self.slots[0]
        self.reject(self.slots, self.refs, "slots")

    def test_constructor_store_width_value_order_and_base(self):
        mode, tag = "movb\t$0, 88(%rsi)", "movl\t$0, 32(%rsi)"
        self.assertTrue(audit.constructor_tail(["movq $4, 8(%rsi)", mode, tag, "retq"]))
        self.assertTrue(audit.constructor_tail(["movb $0, 0x58(%r8)", "movl $0, 0x20(%r8)"]))
        for lines in (
            [], [tag], [tag, mode], [mode, tag, "movq $0, (%rsi)"],
            [mode.replace("movb", "movl"), tag], [mode, tag.replace("movl", "movq")],
            [mode.replace("$0", "$1"), tag], [mode, tag.replace("$0", "$1")],
            [mode.replace("88", "188"), tag], [mode, tag.replace("32", "132")],
            [mode, tag.replace("rsi", "rdi")],
        ):
            with self.subTest(lines=lines):
                self.assertFalse(audit.constructor_tail(lines))


class QueueReads(unittest.TestCase):
    def test_candidate_counts_are_specific_to_each_group(self):
        for key, cached, outside, inside in (
            ("l60", True, 4, 0), ("a60/arm64", True, 5, 0),
            ("m50/arm64", True, 8, 0), ("m60/x86_64", False, 3, 2),
            ("m60/arm64", False, 7, 2),
        ):
            with self.subTest(key=key):
                outer = [hex(4 * i) for i in range(outside)]
                inner = [hex(40 + 4 * i) for i in range(inside)]
                audit.check_load_sites(key, 64, outer, inner, cached)
                with self.assertRaisesRegex(AssertionError, "counts"):
                    audit.check_load_sites(key, 64, outer[:-1], inner, cached)
                with self.assertRaisesRegex(AssertionError, "counts"):
                    audit.check_load_sites(key, 64, outer, inner + ["0x30"], cached)

    def test_equal_counts_cannot_hide_duplicate_or_invalid_sites(self):
        for inner, reason in (
            (["0x8", "0x08"], "duplicate site"), (["0x8", "0x4"], "duplicate site"),
            (["0x8", "0x10"], "site range"), (["0x8", "-0x1"], "site range"),
        ):
            with self.subTest(inner=inner), self.assertRaisesRegex(AssertionError, reason):
                audit.check_load_sites("m60/x86_64", 16, ["0x0", "0x2", "0x4"], inner, False)

    def test_execution_preserves_repeated_reads_and_half_open_pc_range(self):
        reads = []
        for pc in (99, 100, 105, 105, 109, 110):
            audit.record_queue_access(reads, 100, 10, pc, 32, True, 32, 8)
        self.assertEqual(reads, [0, 5, 5, 9])
        for pc, read, addr, width, reason in (
            (101, True, 33, 8, "queue read"), (101, True, 32, 4, "queue read"),
            (101, False, 32, 8, "queue write"), (110, False, 32, 8, "queue write"),
        ):
            with self.subTest(pc=pc, addr=addr), self.assertRaisesRegex(AssertionError, reason):
                audit.record_queue_access(reads, 100, 10, pc, 32, read, addr, width)
        self.assertEqual(reads, [0, 5, 5, 9])

    def test_negative_control_requires_the_intended_rejection(self):
        rels = {0x9BAC98: 0x3C2530}
        reason = "positive GOT control failed"
        audit.expect_rejection(reason, audit.check_got_control, {})
        with self.assertRaisesRegex(AssertionError, "negative control accepted"):
            audit.expect_rejection(reason, audit.check_got_control, rels)
        with self.assertRaisesRegex(AssertionError, "unexpected GOT slot"):
            audit.expect_rejection(reason, audit.check_got_control, {**rels, 0x1234: 0x463DA0})

    def test_missing_positive_control_and_extra_target_fail_separately(self):
        rels = {0x9BAC98: 0x3C2530}
        audit.check_got_control(rels)
        for bad in ({}, {0x9BAC98: 0x463DA0}):
            with self.assertRaisesRegex(AssertionError, "positive GOT control failed"):
                audit.check_got_control(bad)
        with self.assertRaisesRegex(AssertionError, "unexpected GOT slot"):
            audit.check_got_control({**rels, 0x1234: 0x463DA0})


class Ring:
    def __init__(self, count):
        self.data = bytearray([0xA5]) * (128 + 72 * 16)
        pack_into("<5Q", self.data, 16, 0, 16, 128, 14, count)

    def rq(self, addr):
        return unpack_from("<Q", self.data, addr)[0]

    def rd(self, addr, size):
        return self.data[addr:addr + size]


class QueueEvents(unittest.TestCase):
    def setUp(self):
        self.roster = [(101, 1010, True), (102, 1020, False)]
        self.ring = Ring(3)
        # Physical order is deadline at 0, two announcements at 14 and 15.
        pack_into("<QIB", self.ring.data, 128, 2**63 + 49, 3627, 1)
        pack_into("<QII", self.ring.data, 1136, 2**63 + 43, 101, 1010)
        pack_into("<QII", self.ring.data, 1208, 2**63 + 43, 102, 0)

    def test_wrapped_events_and_inactive_queue(self):
        audit.check_events(self.ring, 0, 128, 16, self.roster)
        audit.check_events(Ring(0), 0, 128, 16, None)
        empty = Ring(1)
        pack_into("<QIB", empty.data, 1136, 2**63 + 49, 3627, 1)
        audit.check_events(empty, 0, 128, 16, [])
        with self.assertRaisesRegex(AssertionError, "'queue'"):
            audit.check_events(empty, 0, 128, 16, None)
        with self.assertRaisesRegex(AssertionError, "'events'"):
            audit.check_events(self.ring, 0, 128, 16, self.roster[::-1])

    def test_single_field_damage_identifies_the_failed_check(self):
        for addr, value, reason in (
            (16, 1, "queue"), (24, 8, "queue"), (32, 0, "queue"),
            (40, 13, "queue"), (48, 2, "queue"),
            (128, 42, "event tag"), (135, 0, "event tag"),
            (128, 43, "events"), (136, 0, "events"), (140, 0, "events"),
            (1144, 102, "events"), (1148, 0, "events"), (1220, 1, "events"),
        ):
            with self.subTest(addr=addr, value=value):
                original = self.ring.data[addr]
                self.ring.data[addr] = value
                with self.assertRaises(AssertionError) as error:
                    audit.check_events(self.ring, 0, 128, 16, self.roster)
                self.assertEqual(error.exception.args[0][0], reason)
                self.ring.data[addr] = original


if __name__ == "__main__":
    unittest.main()
