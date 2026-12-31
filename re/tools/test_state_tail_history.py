"""Cross-check source, call sharing, missing builds and vote order controls."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from state_tail_history import vote_steps, pins, OWNER
from state_tail_player import compare, products, locations, STACK
from state_tail_room import RoomTrace, check_room, expected


class TestTail(TestCase):
    def test_diagnostic_offsets(self):
        late = pins(False)
        early = pins(True)
        self.assertEqual(early[:-1], [(line - 16, c) for line, c in late[:-1]])
        self.assertEqual(early[-1], late[-1])
        self.assertEqual(early[-1], (57, 26))
        candidate = locations("candidate")
        self.assertEqual(
            [col for line, col in candidate], [46, 18, 123, 134, 55, 47, 18, 18, 26]
        )
        self.assertEqual(
            [x - a for (x, _), (a, _) in zip(candidate, late)],
            [147, 147, 144, 144, 144, 144, 144, 137, 16],
        )
        self.assertEqual(locations("direct")[7], (1322, 18))
        self.assertNotEqual(candidate, locations("baseline"))
        with self.assertRaises(ValueError):
            locations("missing")

    def test_both_controls_required(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("baseline", "candidate", "direct"):
                (root / (name + ".so")).touch()
            with self.assertRaises(ValueError):
                products("arm96", root)
            self.assertEqual(set(products("arm99", root)), {"baseline", "candidate"})
            with self.assertRaises(ValueError):
                products("win96", root)

    def test_refuse_slot_change_even_at_known_index(self):
        words = {"points": [1] * 75, "skin": [2] * 196, "chat": [3] * 95}
        calls = [(i, i // 2, {"name"}) for i in range(32)]
        parsed = (words, calls)
        compare(parsed, parsed, "direct")
        altered = words["skin"].copy()
        for i in STACK:
            altered[i] ^= 1
        with self.assertRaisesRegex(ValueError, "changed words"):
            compare(parsed, ({**words, "skin": altered}, calls), "candidate")
        with self.assertRaisesRegex(ValueError, "branch identity"):
            compare(parsed, (words, [(0, 10, {"name"}), *calls[1:]]), "direct")

    def test_queue_writes_and_function_entries_are_separate(self):
        packets, callbacks = expected()
        calls = tuple(row[0] for row in packets)
        no_chat = tuple(i for i in calls if i != 71)
        other = RoomTrace(packets, callbacks, calls)
        ref = replace(other, calls=no_chat)
        check_room(ref, other, False)
        check_room(ref, ref, True)
        with self.assertRaises(ValueError):
            check_room(ref, other, True)
        missing = tuple(r for r in packets if r[0] != 71)
        with self.assertRaises(ValueError):
            check_room(ref, replace(ref, additions=missing), True)
        with self.assertRaises(ValueError):
            check_room(ref, replace(other, callbacks=callbacks[:-1]), False)

    def test_repeat_and_missing_vote_scans(self):
        args = ((OWNER, 5), (OWNER, 7), b"-skip", 2, True, b"room")
        steps, scans, roster = vote_steps(*args)
        self.assertEqual(roster, [OWNER, 5])
        self.assertEqual(
            scans,
            [
                ("vote", 0),
                ("player", 0),
                ("vote", 0),
                ("player", 1),
                ("vote", 0),
                ("vote", 1),
            ],
        )
        self.assertNotIn("phase", steps)
        other, read, final = vote_steps(*args, by_ref=True)
        self.assertEqual(final, roster)
        self.assertEqual(
            read,
            [
                ("vote", 0),
                ("vote", 0),
                ("player", 0),
                ("vote", 0),
                ("player", 1),
                ("vote", 1),
                ("player", 1),
            ],
        )
        self.assertNotIn("phase", other)
        self.assertIn("setup", vote_steps((OWNER, 5), (OWNER, 5), *args[2:])[0])
        self.assertNotIn(
            "setup", vote_steps((OWNER, 5), (OWNER, 5), *args[2:5], b"Level 2")[0]
        )

    def test_different_flag_read_without_recording_a_vote(self):
        args = ((), (), b"-Skip", 2, True, b"room")
        self.assertEqual(vote_steps(*args), (["n", "text"], [], []))
        self.assertEqual(
            vote_steps(*args, early_arm=True), (["n", "text", "server"], [], [])
        )
