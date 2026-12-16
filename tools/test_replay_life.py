"""Check the two CLI state exports against the original room controls."""
import gzip
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from entity_replays import life_gaps
import sim_turns_analyze as sim


ROOT = Path(__file__).resolve().parents[1]
SHOT = {'FunctionPoints': {'owner_id': 71, 'start_x': -4., 'start_y': 0., 'end_x': 4.}}


class StateTest(unittest.TestCase):
    def check_targets(self, events, expected, flips=None):
        with tempfile.TemporaryDirectory() as temp:
            clip = Path(temp) / 'clip'
            with gzip.open(clip, 'wt') as stream:
                for tick, ev in enumerate(events):
                    print(json.dumps({'event': ev, 'tick': tick}), file=stream)
            turns = sim.build(clip)['rounds']
            self.assertEqual(len(turns), len(expected))
            for i, (turn, ids) in enumerate(zip(turns, expected)):
                data = subprocess.check_output(
                    [sys.executable, ROOT / 'tools/replay_state.py', clip, '--index', str(i)], text=True)
                targets = [int(row.split()[1]) for row in data.splitlines() if row.startswith('S ')]
                self.assertCountEqual(targets, ids)
                path = Path(temp) / 'round'
                sim.write_state(path, turn['shots'])
                if flips is not None:
                    self.assertIn(f"FLIP {flips[i]}", data.splitlines())
                    self.assertEqual(turn['shots'][0]['flip'], flips[i])
                all_ids = [int(row.split()[1]) for row in path.read_text().splitlines() if row.startswith('T ')]
                # sim_turns passes the owner too. Its kernel excludes the owner by ID.
                self.assertCountEqual(all_ids, [71, *ids])

    def test_original_controls(self):
        rows = [json.loads(x) for x in (ROOT / 'fixtures/removal_truth.jsonl').read_text().splitlines()]
        for i, ids in [(0, [74, 75]), (12, [74]), (13, [74])]:
            with self.subTest(control=i):
                self.check_targets([*rows[i]['positions'], *rows[i]['life'], SHOT], [ids])

    def test_reused_id(self):
        wait = {'GameStateInfo': {'game_state': 'WaitingForFunctions'}}
        pos = {'PosInfo': {'entity_id': 75, 'pos_x': 2., 'pos_y': 0.}}
        live = {'LifeInfo': {'entity_id': 75, 'alive': True}}
        self.check_targets([
            {'PosInfo': {'entity_id': 71, 'pos_x': -4., 'pos_y': 0.}},
            {'LifeInfo': {'entity_id': 71, 'alive': True}},
            pos, live, wait, SHOT, {'EntityRemoved': {'entity_id': 75}}, wait, SHOT,
            pos, wait, SHOT, live, wait, SHOT,
        ], [[75], [], [], [75]])

    def test_remove_team_keeps_life_but_drops_the_side(self):
        wait = {'GameStateInfo': {'game_state': 'WaitingForFunctions'}}
        self.check_targets([
            {'PosInfo': {'entity_id': 71, 'pos_x': -4., 'pos_y': 0.}},
            {'LifeInfo': {'entity_id': 71, 'alive': True}},
            {'TeamInfo': {'entity_id': 71, 'team': 'Team2'}},
            wait, SHOT, {'RemoveTeam': {'entity_id': 71}}, wait, SHOT,
        ], [[], []], flips=[1, 0])

    def test_gap_boundaries(self):
        setup = [(1, 'GameStateInfo', {'game_state': 'Setup'}), (1, 'SoldierInfo', {'soldier_id': 4})]
        pos = (1, 'PosInfo', {'entity_id': 4})
        dead = (1, 'LifeInfo', {'entity_id': 4, 'alive': False})
        self.assertEqual(life_gaps([*setup, pos, dead]), (1, []))
        self.assertEqual(life_gaps([*setup, pos, (3, *dead[1:])]), (1, [(2, False)]))
        with self.assertRaisesRegex(ValueError, 'at end'):
            life_gaps([*setup, dead, (2, 'EntityRemoved', {'entity_id': 4}), *setup, pos])


if __name__ == '__main__':
    unittest.main()
