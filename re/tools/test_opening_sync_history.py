"""Discriminators for opening source order, queue access and the joint build."""

from unittest import TestCase

from opening_player import Result
from opening_sync_history import expected, project, variants, U32
from opening_sync_player import changed_id, shared, source_refs, GAME
from opening_history import TURN_LOCATIONS


class TestSynchronization(TestCase):
    def test_first_loan_does_not_guard_allocation(self):
        self.assertEqual(expected(0, "candidate", 1), ("id fail", []))
        self.assertEqual(expected(0, "before", 1), ("fail", []))
        self.assertEqual(expected(0, "candidate", 2), ("id + 5 busy - fail", [0]))
        with self.assertRaises(ValueError):
            expected(0, "joined", 2)

    def test_counter_wrap_does_not_split_the_pair(self):
        pattern = "id + 5 - + 6 - skip winner revive"
        self.assertEqual(expected(U32, "candidate", 0), (pattern, [U32, U32]))
        self.assertEqual(expected(U32, "twice", 0)[1], [U32, 0])
        self.assertNotEqual(expected(1, "joined", 0)[0], pattern)

    def test_only_change_the_id_in_the_second_packet(self):
        a = b'{"NewConnection":{"connection_id":70}}'
        b = b'{"ConnectionRemoved":{"connection_id":70,"reason":null}}'
        r = Result((), (a, b, b), (), ())
        other = changed_id({"empty": r})["empty"]
        self.assertEqual(
            other.packets,
            (a, b'{"ConnectionRemoved":{"connection_id":71,"reason":null}}', b),
        )
        self.assertEqual(r.packets, (a, b, b))
        with self.assertRaises(ValueError):
            changed_id({"empty": other})

    def test_inline_sites_alone_do_not_locate_the_request(self):
        self.assertEqual(project("candidate"), project("apart"))
        self.assertNotEqual(project("candidate"), project("flat"))
        self.assertEqual(len(set(variants("arm96"))), 14)
        with self.assertRaises(ValueError):
            project("typo")

    def test_inlined_locations(self):
        def refs(mode, delta):
            values = [(GAME, *v) for v in project(mode)] + [
                ("src/graphwar_turn_manager.rs", line + delta, col)
                for line, col in TURN_LOCATIONS
            ]
            return dict(enumerate(values))

        orig = refs("original", 0)
        now = refs("candidate", 225)
        source_refs(orig, now)
        for broken in (
            refs("candidate", 222),
            refs("baseline", 225),
            refs("flat", 225),
        ):
            with self.assertRaises(ValueError):
                source_refs(orig, broken)
        now[2], now[3] = now[3], now[2]
        with self.assertRaises(ValueError):
            source_refs(orig, now)

    def test_individually_matched_calls_can_disagree(self):
        edges = [(i, i + 100) for i in range(47)]
        shared(edges, edges[::-1])
        for rogue in ([(17, 190)], [(80, 110)], [(17, 118)]):
            with self.assertRaises(ValueError):
                shared(edges, rogue)
