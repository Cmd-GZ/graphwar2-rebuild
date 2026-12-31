"""Negative controls for player removal traces and build comparisons."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from departure_history import Departure, OWNER_IDS, errors, locations, trial_inputs
from departure_player import expected, products, compare
from state_emit_locations import SOURCE, ROOT, source_sites


class TestDeparture(TestCase):
    def test_missing_controls(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for k in (
                "baseline",
                "candidate",
                "units7",
                "message",
                "scope",
                "lifetime",
            ):
                (root / (k + ".so")).touch()
            with self.assertRaises(ValueError):
                products("arm96", root)
            self.assertEqual(len(products("arm99", root)), 2)
            with self.assertRaises(ValueError):
                products("win96", root)

    def test_offsets(self):
        late = locations(False)
        early = locations(True)
        self.assertEqual(len(early), 10)
        self.assertEqual(early[3], (1098, 18))
        self.assertEqual(late[4], late[9])
        self.assertEqual(late[12], (559, 26))
        self.assertNotEqual(late[12], late[4])
        pins = expected("candidate")
        self.assertEqual([a[1] for a in pins], [a[1] for a in late])
        self.assertEqual(
            [a[0] - b[0] for a, b in zip(pins, late, strict=True)],
            [142, 142, 506, 506, 519, 142, 142, 506, 506, 519, 519, 519, 519],
        )
        self.assertNotEqual(pins, expected("scope"))
        self.assertNotEqual(pins, expected("baseline"))

    def test_target_sets(self):
        for early in (False, True):
            cases = list(trial_inputs(early))
            self.assertEqual(len(cases), 144 if early else 148)
            self.assertEqual(len(cases), len(set(cases)))
            self.assertEqual(len(errors(early)), len(locations(early)))
            self.assertEqual(len([x for x in cases if len(x) == 9]), 0 if early else 4)

    def test_repeated_minimum_reads(self):
        p = Departure.__new__(Departure)
        p.leader = True
        p.mode = "candidate"
        self.assertEqual(p.owner_slots(OWNER_IDS), [0, 2, 5, 9, 11])
        self.assertEqual(p.prefix("leave", OWNER_IDS)[0], "id")
        p.mode = "message"
        self.assertEqual(p.prefix("leave", OWNER_IDS)[-2], "id")
        p.mode = "minref"
        self.assertEqual(p.owner_slots(OWNER_IDS), [0, 2, 2, 5, 2, 9, 2, 11, 2])
        self.assertEqual(p.owner_slots(()), [])

    def test_early_release_and_calls(self):
        p = Departure.__new__(Departure)
        p.img = SimpleNamespace(tag="l60", arm=False)
        p.kind, p.stop = "leave", ""
        want = ["dropOwner", "room", "execute", "+Q", "main", "-Q", "dropLead"]
        p.trace = [
            "dropOwner",
            "room",
            "execute",
            "+Q",
            "enqueue",
            "main",
            "-Q",
            "dropLead",
        ]
        p.validate(want)
        p.trace[0], p.trace[1] = p.trace[1], p.trace[0]
        with self.assertRaises(ValueError):
            p.validate(want)
        p.trace = want.copy()
        with self.assertRaises(ValueError):
            p.validate(want)

    def test_no_merged_emits(self):
        sites = source_sites(ROOT / SOURCE, False)
        self.assertIn(554, sites.values())
        self.assertIn(559, sites.values())
        with TemporaryDirectory() as directory:
            p = Path(directory) / SOURCE.name
            s = (ROOT / SOURCE).read_text()
            # The baseline exception must not accept a third layout.
            p.write_text(
                s.replace("fn remove_soldier(", "fn remove_soldier_from_player(")
            )
            with self.assertRaises(AssertionError):
                source_sites(p, False)

    def test_unexpected_word(self):
        left = {"all": ([7, 8], [])}
        with self.assertRaises(ValueError):
            compare(left, {"all": ([7, 9], [])}, "units7")
