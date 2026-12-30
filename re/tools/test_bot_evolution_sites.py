"""Negative controls for evolution panic locations, without running a target image."""

from pathlib import Path
import unittest

from bot_evolution_sites import (
    CHECKS,
    DIFF,
    NORMAL,
    ORIGINAL,
    SCORE,
    SORT,
    compare,
    player_sites,
)


class EvolutionSites(unittest.TestCase):
    def setUp(self):
        self.locations = list(ORIGINAL.values())
        self.methods = {n: [ORIGINAL[k] for k in keys] for n, keys in CHECKS.items()}

    def check(self, *, elided=False):
        compare(
            "case", ORIGINAL, self.locations, self.methods, elided=elided, player=True
        )

    def test_same_count_different_site(self):
        self.check()
        self.locations[self.locations.index(ORIGINAL["replace"])] = (187, 50)
        with self.assertRaises(AssertionError):
            self.check()

    def test_same_set_of_sites_attached_to_different_methods(self):
        self.methods[NORMAL][0], self.methods[DIFF][2] = (
            self.methods[DIFF][2],
            self.methods[NORMAL][0],
        )
        with self.assertRaises(AssertionError):
            self.check()

    def test_last_two_team_queries_cannot_share_one_location(self):
        self.methods[SCORE][-1] = self.methods[SCORE][-2]
        with self.assertRaises(AssertionError):
            self.check()

    def test_only_own_sort_can_inline(self):
        self.methods[DIFF].extend([ORIGINAL[SORT[1]]] * 2)
        self.check()
        self.methods[DIFF].append(ORIGINAL[SORT[0]])
        with self.assertRaises(AssertionError):
            self.check()

    def test_elision_is_explicit_and_limited(self):
        with self.assertRaises(AssertionError):
            self.check(elided=True)
        replacement = ORIGINAL["replace"]
        self.locations.remove(replacement)
        self.methods[NORMAL].remove(replacement)
        with self.assertRaises(AssertionError):
            self.check()
        self.check(elided=True)
        self.locations.remove(ORIGINAL["initial"])
        self.methods[DIFF].remove(ORIGINAL["initial"])
        with self.assertRaises(AssertionError):
            self.check(elided=True)

    def test_source_anchors(self):
        source = (
            Path(__file__).resolve().parents[2]
            / "src/graphwar_function_evolutionator.rs"
        ).read_text()
        sites = player_sites(source)
        self.assertEqual(len(set(sites.values())), 19)
        self.assertNotEqual(sites["normal-pos"], sites["diff-pos"])
        self.assertNotEqual(sites["normal-sort"], sites["diff-sort"])
        with self.assertRaises(AssertionError):
            player_sites(source.replace("out.get_mut(rank).unwrap()", "out[rank]"))
