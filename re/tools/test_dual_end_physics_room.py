#!/usr/bin/env python3
"""Unit and negative tests for `dual_end_physics_room.py`."""
from __future__ import annotations

import copy
import hashlib
import math
from pathlib import Path
import random
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import dual_end_physics_room as phys  # noqa: E402
import dual_end_pilot as pilot  # noqa: E402

DEV_GW2_EXPORTS = (
    'gw2_parse_len',
    'gw2_shot_points',
    'gw2_correction',
    'gw2_rasterize',
    'gw2_is_occupied',
    'gw2_simulate',
    'gw2_replay_event_count',
    'gw2_replay_state_at',
)


def make_fake_elf(
    path: Path,
    *,
    ei_class: int = 2,
    ei_data: int = 1,
    e_type: int = 3,
    e_machine: int = 62,
    magic: bytes = b'\x7fELF',
) -> Path:
    hdr = bytearray(64)
    hdr[0:4] = magic[:4]
    hdr[4] = ei_class
    hdr[5] = ei_data
    hdr[6] = 1
    struct.pack_into('<HH', hdr, 16, e_type, e_machine)
    path.write_bytes(bytes(hdr))
    return path


def make_valid_scenario_entry() -> dict:
    sha_a = hashlib.sha256(b'turn1-points').hexdigest()
    sha_b = hashlib.sha256(b'turn2-points').hexdigest()
    return {
        'scenario': phys.SCENARIO_ORIG_HOST,
        'host_side': 'original',
        'peer_side': 'rebuilt',
        'computation_source': phys.COMPUTATION_SOURCE_REAL_WIRE,
        'comparison_mode': 'real_server_cross_interop_room',
        'input_parity': pilot.INPUT_PARITY_IDENTICAL,
        'identical_fixed_input': True,
        'input_reasons': [],
        'wire_tap': {
            'proxy_addr': '127.0.0.1:45678',
            'upstream_port': 45677,
            'accepted_connections': 1,
            'injected_bytes': 0,
            'modified_bytes': 0,
            'forwarded_c2s_bytes': 640,
            'forwarded_s2c_bytes': 4096,
            'c2s_frame_count': 12,
            's2c_frame_count': 48,
            'parse_errors': [],
        },
        'initial_entities': [
            {'entity_id': 11, 'pos_x': -12.0, 'pos_y': 1.5, 'radius': 0.4},
            {'entity_id': 22, 'pos_x': 12.0, 'pos_y': -1.0, 'radius': 0.4},
        ],
        'initial_obstacle_count': 6,
        'submitted_expressions': ['20*x', '-0.010000*x*x-0.104167*x'],
        'wire_trajectory_summaries': [
            {
                'turn': 1,
                'shooter_id': 11,
                'fire_seq': 20,
                'raw_function': '20*x',
                'corrected_function': '20*x + 241.500',
                'wire_start_point': [-12.0, 1.5],
                'wire_end_x': -11.325,
                'wire_active_tick': 300,
                'wire_explosion_point': [-11.325, 15.0],
                'wire_explosion_tick': 345,
                'first_point': [-12.0, 1.5],
                'last_point': [-11.325, 14.99],
                'point_count': 1351,
                'points_sha256': sha_a,
            },
            {
                'turn': 2,
                'shooter_id': 22,
                'fire_seq': 35,
                'raw_function': '-0.010000*x*x-0.104167*x',
                'corrected_function': '-0.010000*x*x-0.104167*x - 0.810',
                'wire_start_point': [12.0, -1.0],
                'wire_end_x': -25.0,
                'wire_active_tick': 600,
                'wire_explosion_point': [-25.0, -3.5],
                'wire_explosion_tick': 740,
                'first_point': [12.0, -1.0],
                'last_point': [-24.99, -3.5],
                'point_count': 3920,
                'points_sha256': sha_b,
            },
        ],
        'wire_deaths': [
            {
                'entity_id': 11,
                'alive': False,
                'queued_tick': 680,
                'life_info_seq': 42,
                'death_effect': {'effect_type': 'Death', 'start_tick': 680, 'pos': [-12.0, 1.5]},
            },
        ],
        'wire_turn_transitions': [
            {'seq': 15, 'player_id': 10, 'soldier_id': 11, 'team': 'Team1'},
            {'seq': 29, 'player_id': 20, 'soldier_id': 22, 'team': 'Team2'},
        ],
        'wire_game_states': [
            'Setup',
            'WaitingForFunctions',
            'CalculatingResults',
            'SynchronizingResults',
            'ExecutingResults',
            'WaitingForFunctions',
            'CalculatingResults',
            'SynchronizingResults',
            'ExecutingResults',
            'EndingGame',
        ],
        'client_parity': {
            'ok': True,
            'divergence_count': 0,
            'divergences': [],
            'turns': [],
            'endgame': {
                'popup_visible_host': True,
                'popup_visible_peer': True,
                'team_label': 'Team 2 Victory!',
                'self_label_host': 'YOU lOST',
                'self_label_peer': 'YOU WON',
                'visible_victory_slots': [{'slot': 1, 'cosmetics': ['green', 'regular_eyes', 'soldier_helmet']}],
            },
        },
    }


class FrameStreamParserTest(unittest.TestCase):
    def test_parses_single_coalesced_and_fragmented_frames(self):
        parser = phys.FrameStreamParser()
        m1 = {'NewConnection': {'connection_id': 7}}
        m2 = {'TurnInfo': {'player_id': 10, 'soldier_id': 11}}
        m3 = {'GameStateInfo': {'game_state': 'WaitingForFunctions'}}
        raw = phys.encode_wire_frame(m1) + phys.encode_wire_frame(m2) + phys.encode_wire_frame(m3)

        # Feed byte-by-byte to exercise 1-byte header splits and partial payloads.
        got = []
        for idx in range(len(raw)):
            got.extend(parser.feed(raw[idx : idx + 1]))
        self.assertEqual(parser.buffered_bytes, 0)
        self.assertEqual([k for k, _, _ in got], ['NewConnection', 'TurnInfo', 'GameStateInfo'])
        self.assertEqual([m for _, _, m in got], [m1, m2, m3])

        # Also test coalesced single chunk.
        got2 = parser.feed(raw)
        self.assertEqual([m for _, _, m in got2], [m1, m2, m3])
        self.assertEqual(parser.feed(b''), [])

    def test_rejects_malformed_json_and_multi_variant_frames(self):
        parser = phys.FrameStreamParser()
        bad_json = b'{not json'
        with self.assertRaises(phys.WireTapProtocolError):
            parser.feed(struct.pack('>H', len(bad_json)) + bad_json)

        parser2 = phys.FrameStreamParser()
        two_keys = b'{"A":{},"B":{}}'
        with self.assertRaises(phys.WireTapProtocolError):
            parser2.feed(struct.pack('>H', len(two_keys)) + two_keys)


class LoopbackWireTapTest(unittest.TestCase):
    def test_transparent_passthrough_zero_injection_and_wait_for(self):
        # Start a tiny loopback upstream TCP server that sends two frames after receiving one.
        upstream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        upstream.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        upstream.bind(('127.0.0.1', 0))
        upstream.listen(2)
        up_port = upstream.getsockname()[1]

        req_frame = {'NewConnectionRequest': {'major_version': '2.0', 'minor_version': '60'}}
        resp_frames = [
            {'NewConnection': {'connection_id': 42}},
            {'GameStateInfo': {'game_state': 'Setup'}},
        ]
        received_on_upstream = bytearray()

        def _serve_upstream():
            conn, _ = upstream.accept()
            with conn:
                expected_len = len(phys.encode_wire_frame(req_frame))
                while len(received_on_upstream) < expected_len:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    received_on_upstream.extend(chunk)
                for frame in resp_frames:
                    conn.sendall(phys.encode_wire_frame(frame))
                # Hold briefly until client closes.
                try:
                    conn.recv(64)
                except OSError:
                    pass

        srv_thread = threading.Thread(target=_serve_upstream, daemon=True)
        srv_thread.start()

        try:
            with phys.LoopbackWireTap(up_port) as tap:
                with socket.create_connection(('127.0.0.1', tap.listen_port), timeout=5.0) as client:
                    raw_req = phys.encode_wire_frame(req_frame)
                    client.sendall(raw_req)
                    expected_resp = b''.join(phys.encode_wire_frame(f) for f in resp_frames)
                    got_resp = bytearray()
                    while len(got_resp) < len(expected_resp):
                        part = client.recv(4096)
                        self.assertTrue(part)
                        got_resp.extend(part)
                    self.assertEqual(bytes(got_resp), expected_resp)

                evs = tap.wait_for(
                    lambda xs: any(e['kind'] == 'GameStateInfo' for e in xs),
                    timeout=5.0,
                )
                integrity = tap.integrity_summary()

            self.assertEqual(bytes(received_on_upstream), phys.encode_wire_frame(req_frame))
            self.assertEqual(integrity['injected_bytes'], 0)
            self.assertEqual(integrity['modified_bytes'], 0)
            self.assertEqual(integrity['c2s_frame_count'], 1)
            self.assertEqual(integrity['s2c_frame_count'], 2)
            self.assertEqual(integrity['parse_errors'], [])
            self.assertEqual(
                [(e['direction'], e['kind']) for e in evs],
                [
                    ('c2s', 'NewConnectionRequest'),
                    ('s2c', 'NewConnection'),
                    ('s2c', 'GameStateInfo'),
                ],
            )
        finally:
            upstream.close()
            srv_thread.join(timeout=2.0)

    def test_response_forwarded_while_request_send_is_still_returning(self):
        tap = phys.LoopbackWireTap(1)
        request = phys.encode_wire_frame({'Request': 1})
        replies = phys.encode_wire_frame({'First': 2}) + phys.encode_wire_frame({'Second': 3})
        src, dst, peer, client = (mock.Mock() for _ in range(4))
        src.recv.side_effect = [request[:1], request[1:], b'']
        peer.recv.side_effect = [replies, b'']

        def reply_on_last_fragment(chunk):
            if chunk == request[1:]:
                # A peer can already reply while the sender is still inside sendall.
                tap._pump(peer, client, 's2c')
                client.sendall.assert_called_once_with(replies)
                self.assertEqual(tap.snapshot_events(), [])

        dst.sendall.side_effect = reply_on_last_fragment
        tap._pump(src, dst, 'c2s')
        self.assertEqual(dst.sendall.call_args_list, [mock.call(request[:1]), mock.call(request[1:])])
        self.assertEqual([(e['seq'], e['kind']) for e in tap.snapshot_events()],
                         [(1, 'Request'), (2, 'First'), (3, 'Second')])
        self.assertEqual((tap.forwarded_c2s_bytes, tap.forwarded_s2c_bytes), (len(request), len(replies)))
        self.assertEqual((tap.c2s_frame_count, tap.s2c_frame_count), (1, 2))

    def test_incomplete_send_releases_slot_without_claiming_delivery(self):
        tap = phys.LoopbackWireTap(1)
        frame = phys.encode_wire_frame({'Ping': {}})
        src, dst = mock.Mock(), mock.Mock()
        src.recv.side_effect = [frame, b'']
        dst.sendall.side_effect = BrokenPipeError()
        tap._pump(src, dst, 'c2s')
        self.assertEqual((tap.forwarded_c2s_bytes, tap.c2s_frame_count), (0, 0))
        self.assertEqual(tap.snapshot_events(), [])
        src.recv.side_effect = [frame, b'']
        dst.sendall.side_effect = None
        tap._pump(src, dst, 's2c')
        self.assertEqual([e['seq'] for e in tap.snapshot_events()], [1])

    def test_parse_failure_still_forwards_exact_bytes_and_fails_waiter(self):
        tap = phys.LoopbackWireTap(1)
        bad = b'\x00\x01{'
        src, dst = mock.Mock(), mock.Mock()
        src.recv.side_effect = [bad, b'']
        tap._pump(src, dst, 'c2s')
        dst.sendall.assert_called_once_with(bad)
        self.assertEqual(tap.snapshot_events(), [])
        with self.assertRaisesRegex(RuntimeError, 'c2s parse error'):
            tap.wait_for(lambda events: True, timeout=0)

    def test_rejects_non_loopback_listen_host(self):
        with self.assertRaises(ValueError):
            phys.LoopbackWireTap(12345, listen_host='0.0.0.0')


class WireExtractorTest(unittest.TestCase):
    def test_extracts_room_state_trajectories_deaths_and_turn_transitions(self):
        raw_s2c = [
            ('NewConnection', {'connection_id': 2}),
            ('GameStateInfo', {'game_state': 'Setup'}),
            ('PlayerInfo', {'player_id': 10, 'connection_id': 1}),
            ('TeamInfo', {'entity_id': 10, 'team': 'Team1'}),
            ('NameInfo', {'entity_id': 10, 'name': 'HostPlayer'}),
            ('SoldierInfo', {'soldier_id': 11, 'player_id': 10}),
            ('TeamInfo', {'entity_id': 11, 'team': 'Team1'}),
            ('SoldierInfo', {'soldier_id': 12, 'player_id': 10}),
            ('TeamInfo', {'entity_id': 12, 'team': 'Team1'}),
            ('PlayerInfo', {'player_id': 20, 'connection_id': 2}),
            ('TeamInfo', {'entity_id': 20, 'team': 'Team2'}),
            ('NameInfo', {'entity_id': 20, 'name': 'PeerPlayer'}),
            ('SoldierInfo', {'soldier_id': 21, 'player_id': 20}),
            ('TeamInfo', {'entity_id': 21, 'team': 'Team2'}),
            ('SoldierInfo', {'soldier_id': 22, 'player_id': 20}),
            ('TeamInfo', {'entity_id': 22, 'team': 'Team2'}),
            ('EntityRemoved', {'entity_id': 12}),
            ('EntityRemoved', {'entity_id': 22}),
            ('ClearObstacles', {}),
            ('AddObstacle', {'pos_x': 0.0, 'pos_y': 0.0, 'radius': 3.0}),
            ('PosInfo', {'entity_id': 11, 'pos_x': -10.0, 'pos_y': 1.0, 'radius': 0.4}),
            ('PosInfo', {'entity_id': 21, 'pos_x': 10.0, 'pos_y': -1.0, 'radius': 0.4}),
            ('LifeInfo', {'entity_id': 11, 'alive': True}),
            ('LifeInfo', {'entity_id': 21, 'alive': True}),
            ('TurnInfo', {'player_id': 10, 'soldier_id': 11}),
            ('GameStateInfo', {'game_state': 'WaitingForFunctions'}),
            ('FunctionInfo', {'owner_id': 11, 'function': '20*x', 'corrected_function': None}),
            ('FunctionFire', {'soldier_id': 11}),
            ('GameStateInfo', {'game_state': 'CalculatingResults'}),
            ('FunctionInfo', {'owner_id': 11, 'function': '20*x', 'corrected_function': '20*x + 201.000'}),
            ('FunctionPoints', {'owner_id': 11, 'start_x': -10.0, 'start_y': 1.0, 'end_x': -9.3}),
            ('GameStateInfo', {'game_state': 'SynchronizingResults'}),
            ('FunctionActive', {'owner_id': 11, 'active_tick': 200}),
            ('EffectInfo', {'effect_id': 100, 'pos_x': -9.3, 'pos_y': 15.0, 'effect_type': 'ExplosionEffect', 'start_tick': 246}),
            ('GameStateInfo', {'game_state': 'ExecutingResults'}),
            ('TurnInfo', {'player_id': 20, 'soldier_id': 21}),
            ('GameStateInfo', {'game_state': 'WaitingForFunctions'}),
            ('FunctionFire', {'soldier_id': 21}),
            ('GameStateInfo', {'game_state': 'CalculatingResults'}),
            ('FunctionInfo', {'owner_id': 21, 'function': '0.03*x*x', 'corrected_function': '0.03*x*x - 4.000'}),
            ('FunctionPoints', {'owner_id': 21, 'start_x': 10.0, 'start_y': -1.0, 'end_x': -25.0}),
            ('GameStateInfo', {'game_state': 'SynchronizingResults'}),
            ('FunctionActive', {'owner_id': 21, 'active_tick': 500}),
            ('LifeQueuedDeath', {'entity_id': 11, 'tick': 570}),
            ('EffectInfo', {'effect_id': 101, 'pos_x': -10.0, 'pos_y': 1.0, 'effect_type': 'DeathEffect', 'start_tick': 570}),
            ('EffectInfo', {'effect_id': 102, 'pos_x': -25.0, 'pos_y': 14.75, 'effect_type': 'ExplosionEffect', 'start_tick': 620}),
            ('GameStateInfo', {'game_state': 'ExecutingResults'}),
            ('LifeInfo', {'entity_id': 11, 'alive': False}),
            ('GameStateInfo', {'game_state': 'EndingGame'}),
        ]
        events = [
            {'seq': idx + 1, 'direction': 's2c', 'kind': k, 'body': b, 'msg': {k: b}}
            for idx, (k, b) in enumerate(raw_s2c)
        ]

        st = phys.extract_room_wire_state(events)
        self.assertEqual(st['peer_connection_id'], 2)
        self.assertEqual(sorted(st['soldiers'].keys()), [11, 21])
        self.assertEqual(st['players'][10]['role'], 'host')
        self.assertEqual(st['players'][20]['role'], 'peer')
        self.assertEqual(len(st['initial_entities']), 2)
        self.assertEqual(st['latest_game_state'], 'EndingGame')
        self.assertEqual(
            [(t['player_id'], t['soldier_id']) for t in st['turn_transitions']],
            [(10, 11), (20, 21)],
        )

        sha1 = hashlib.sha256(b'shot1').hexdigest()
        sha2 = hashlib.sha256(b'shot2').hexdigest()
        trajs = phys.extract_wire_trajectory_summaries(
            events,
            [
                {'first_point': [-10.0, 1.0], 'last_point': [-9.3, 15.0], 'point_count': 1401, 'points_sha256': sha1},
                {'first_point': [10.0, -1.0], 'last_point': [-25.0, 14.75], 'point_count': 3600, 'points_sha256': sha2},
            ],
        )
        self.assertEqual(len(trajs), 2)
        self.assertEqual(trajs[0]['shooter_id'], 11)
        self.assertEqual(trajs[0]['corrected_function'], '20*x + 201.000')
        self.assertEqual(trajs[0]['wire_start_point'], [-10.0, 1.0])
        self.assertEqual(trajs[0]['wire_end_x'], -9.3)
        self.assertEqual(trajs[0]['point_count'], 1401)
        self.assertEqual(trajs[0]['points_sha256'], sha1)
        self.assertEqual(trajs[1]['shooter_id'], 21)
        self.assertEqual(trajs[1]['wire_explosion_point'], [-25.0, 14.75])

        deaths = phys.extract_wire_deaths(events)
        self.assertEqual(len(deaths), 1)
        self.assertEqual(deaths[0]['entity_id'], 11)
        self.assertFalse(deaths[0]['alive'])
        self.assertEqual(deaths[0]['queued_tick'], 570)
        self.assertEqual(deaths[0]['death_effect']['effect_type'], 'DeathEffect')


class ObstacleFreeSolverTest(unittest.TestCase):
    def test_formatted_expressions_never_emit_scientific_notation(self):
        expr, _ = phys.format_polynomial_wave_expr(
            c3=0.0000123, c2=-0.00005, c1=0.000009, amp=0.0012, freq=0.123456, u0=-14.25,
        )
        self.assertNotIn('e', expr.lower())
        self.assertNotIn('+-', expr)

    def test_safe_miss_avoids_target_both_teams(self):
        s1 = {'pos_x': -14.0, 'pos_y': 2.0, 'radius': 0.4}
        s2 = {'pos_x': 14.0, 'pos_y': -1.5, 'radius': 0.4}
        obs = [{'pos_x': 0.0, 'pos_y': 0.0, 'radius': 3.5}]
        for shooter, target, flip in ((s1, s2, False), (s2, s1, True)):
            plan = phys.solve_safe_miss_expression(shooter, target, flip=flip, obstacles=obs)
            self.assertFalse(plan['expected_hit'])
            self.assertGreaterEqual(plan['min_target_dist'], 2.4)
            self.assertGreaterEqual(plan['estimated_points'], 20)

    def test_quadratic_clears_center_obstacle_both_directions(self):
        s1 = {'pos_x': -15.0, 'pos_y': 0.0, 'radius': 0.4}
        s2 = {'pos_x': 15.0, 'pos_y': 0.0, 'radius': 0.4}
        obs = [{'pos_x': 0.0, 'pos_y': 0.0, 'radius': 5.0}]
        for shooter, target, flip in ((s1, s2, False), (s2, s1, True)):
            plan = phys.solve_hitting_expression(shooter, target, flip=flip, obstacles=obs)
            self.assertTrue(plan['expected_hit'], plan)
            self.assertEqual(plan['family'], 'quadratic')
            self.assertLess(plan['min_target_dist'], 0.25)
            self.assertNotIn('e', plan['expr'].lower())

    def test_cubic_or_sine_weaves_around_alternating_obstacles(self):
        s1 = {'pos_x': -18.0, 'pos_y': 0.0, 'radius': 0.4}
        s2 = {'pos_x': 18.0, 'pos_y': 0.0, 'radius': 0.4}
        # Block straight line AND all pure upward/downward quadratics with staggered barriers!
        obs = [
            {'pos_x': -6.0, 'pos_y': 5.5, 'radius': 5.8},
            {'pos_x': -6.0, 'pos_y': -11.5, 'radius': 4.0},
            {'pos_x': 6.0, 'pos_y': -5.5, 'radius': 5.8},
            {'pos_x': 6.0, 'pos_y': 11.5, 'radius': 4.0},
        ]
        plan = phys.solve_hitting_expression(s1, s2, flip=False, obstacles=obs)
        self.assertTrue(plan['expected_hit'], plan)
        self.assertIn(plan['family'], ('cubic', 'sine_k1', 'sine_k2', 'sine_k3'))
        self.assertLess(plan['min_target_dist'], 0.25)

    def test_crater_allows_shot_through_carved_obstacle(self):
        s1 = {'pos_x': -10.0, 'pos_y': 0.0, 'radius': 0.4}
        s2 = {'pos_x': 10.0, 'pos_y': 0.0, 'radius': 0.4}
        # Full vertical wall along x=0, with a carved corridor at y=0.
        obs = [{'pos_x': 0.0, 'pos_y': y, 'radius': 3.5} for y in (-12.0, -6.0, 0.0, 6.0, 12.0)]
        craters = [{'pos_x': x, 'pos_y': 0.0, 'radius': 1.2} for x in (-3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0)]
        plan = phys.solve_hitting_expression(s1, s2, flip=False, obstacles=obs, craters=craters)
        self.assertTrue(plan['expected_hit'], plan)
        self.assertEqual(plan['family'], 'linear')

    def test_seeded_random_layouts_solve_reliably_for_both_teams(self):
        rng = random.Random(20261218)
        solved = 0
        trials = 24
        for idx in range(trials):
            # Place 6 scattered obstacles leaving soldiers unobstructed (as in GraphwarLevelGenerator).
            s1 = {'pos_x': rng.uniform(-22.0, -6.0), 'pos_y': rng.uniform(-11.0, 11.0), 'radius': 0.4}
            s2 = {'pos_x': rng.uniform(6.0, 22.0), 'pos_y': rng.uniform(-11.0, 11.0), 'radius': 0.4}
            obs = []
            for _ in range(7):
                r = max(0.8, rng.gauss(2.2, 0.9))
                ox = rng.uniform(-18.0, 18.0)
                oy = rng.uniform(-12.0, 12.0)
                if (
                    math.hypot(ox - s1['pos_x'], oy - s1['pos_y']) > r + 1.2
                    and math.hypot(ox - s2['pos_x'], oy - s2['pos_y']) > r + 1.2
                ):
                    obs.append({'pos_x': ox, 'pos_y': oy, 'radius': r})
            flip = bool(idx % 2)
            shooter, target = (s2, s1) if flip else (s1, s2)
            plan = phys.solve_hitting_expression(shooter, target, flip=flip, obstacles=obs)
            if plan['expected_hit']:
                solved += 1
        self.assertGreaterEqual(solved, trials - 1, f'solved only {solved}/{trials}')


class RealServerContractValidationTest(unittest.TestCase):
    def test_accepts_valid_real_server_wire_entry(self):
        entry = make_valid_scenario_entry()
        self.assertEqual(phys.validate_real_server_scenario_evidence(entry), [])

    def test_rejects_scripted_mock_computation_source(self):
        entry = make_valid_scenario_entry()
        entry['computation_source'] = phys.COMPUTATION_SOURCE_SCRIPTED_MOCK
        errs = phys.validate_real_server_scenario_evidence(entry)
        self.assertTrue(any('computation_source' in e for e in errs), errs)

    def test_rejects_wire_tap_injected_or_modified_bytes(self):
        for field in ('injected_bytes', 'modified_bytes'):
            with self.subTest(field=field):
                entry = make_valid_scenario_entry()
                entry['wire_tap'][field] = 1
                errs = phys.validate_real_server_scenario_evidence(entry)
                self.assertTrue(any(field in e for e in errs), errs)

    def test_rejects_missing_trajectory_points_or_corrected_function(self):
        cases = [
            ('empty_trajectories', lambda e: e.__setitem__('wire_trajectory_summaries', [])),
            ('only_one_shot', lambda e: e['wire_trajectory_summaries'].pop()),
            ('missing_point_count', lambda e: e['wire_trajectory_summaries'][0].__setitem__('point_count', 0)),
            ('missing_first_point', lambda e: e['wire_trajectory_summaries'][0].__setitem__('first_point', None)),
            ('missing_sha256', lambda e: e['wire_trajectory_summaries'][1].__setitem__('points_sha256', 'short')),
            ('missing_corrected', lambda e: e['wire_trajectory_summaries'][0].__setitem__('corrected_function', '')),
            ('missing_wire_start', lambda e: e['wire_trajectory_summaries'][0].__setitem__('wire_start_point', None)),
        ]
        for label, mut in cases:
            with self.subTest(case=label):
                entry = make_valid_scenario_entry()
                mut(entry)
                errs = phys.validate_real_server_scenario_evidence(entry)
                self.assertTrue(errs, f'expected contract error for {label}')

    def test_rejects_missing_life_info_death(self):
        entry = make_valid_scenario_entry()
        entry['wire_deaths'] = []
        errs = phys.validate_real_server_scenario_evidence(entry)
        self.assertTrue(any('wire_deaths' in e for e in errs), errs)

        entry2 = make_valid_scenario_entry()
        entry2['wire_deaths'][0]['alive'] = True
        errs2 = phys.validate_real_server_scenario_evidence(entry2)
        self.assertTrue(any('wire_deaths' in e for e in errs2), errs2)

    def test_rejects_missing_or_single_player_turn_transition(self):
        entry = make_valid_scenario_entry()
        entry['wire_turn_transitions'] = [entry['wire_turn_transitions'][0]]
        errs = phys.validate_real_server_scenario_evidence(entry)
        self.assertTrue(any('wire_turn_transitions' in e for e in errs), errs)

        entry2 = make_valid_scenario_entry()
        entry2['wire_turn_transitions'][1]['player_id'] = entry2['wire_turn_transitions'][0]['player_id']
        errs2 = phys.validate_real_server_scenario_evidence(entry2)
        self.assertTrue(any('distinct players' in e for e in errs2), errs2)

    def test_rejects_missing_ending_game_or_failed_client_parity(self):
        entry = make_valid_scenario_entry()
        entry['wire_game_states'] = ['Setup', 'WaitingForFunctions', 'ExecutingResults']
        errs = phys.validate_real_server_scenario_evidence(entry)
        self.assertTrue(any('EndingGame' in e for e in errs), errs)

        entry2 = make_valid_scenario_entry()
        entry2['client_parity']['ok'] = False
        errs2 = phys.validate_real_server_scenario_evidence(entry2)
        self.assertTrue(any('client_parity' in e for e in errs2), errs2)


class HostPeerParityComparatorTest(unittest.TestCase):
    def _sample_parity_inputs(self):
        sha1 = hashlib.sha256(b'line1').hexdigest()
        sha2 = hashlib.sha256(b'line2').hexdigest()
        wire_state = {
            'players': {
                10: {'player_id': 10, 'connection_id': 1, 'team': 'Team1', 'role': 'host'},
                20: {'player_id': 20, 'connection_id': 2, 'team': 'Team2', 'role': 'peer'},
            },
            'soldiers': {
                11: {'soldier_id': 11, 'player_id': 10, 'team': 'Team1', 'alive': False},
                21: {'soldier_id': 21, 'player_id': 20, 'team': 'Team2', 'alive': True},
            },
            'initial_entities': [
                {'entity_id': 11, 'pos_x': -10.0, 'pos_y': 1.0, 'radius': 0.4},
                {'entity_id': 21, 'pos_x': 10.0, 'pos_y': -1.0, 'radius': 0.4},
            ],
        }
        trajs = [
            {
                'turn': 1, 'shooter_id': 11, 'corrected_function': '20*x + 201.000',
                'wire_start_point': [-10.0, 1.0], 'wire_end_x': -9.3,
            },
            {
                'turn': 2, 'shooter_id': 21, 'corrected_function': '-0.1*x - 2.000',
                'wire_start_point': [10.0, -1.0], 'wire_end_x': -25.0,
            },
        ]
        deaths = [{'entity_id': 11, 'alive': False}]
        prep_host = {
            'rendered_entities': [
                {'board_x': -10.0, 'board_y': 1.0, 'mirrored': False},
                {'board_x': 10.0, 'board_y': -1.0, 'mirrored': False},
            ],
        }
        prep_peer = {
            'rendered_entities': [
                {'board_x': -10.0, 'board_y': 1.0, 'mirrored': True},
                {'board_x': 10.0, 'board_y': -1.0, 'mirrored': True},
            ],
        }
        turn1_host = {
            'offset_label_during_shot': ' + 201.000 ',
            'input_text_during_shot': '20*x',
            'view_functions_visible': True,
            'view_functions_text': 'Player: f(x) = 20*x + 201.000',
            'line_present': True,
            'point_count': 1401,
            'first_point': [-10.0, 1.0],
            'last_point': [-9.3, 15.0],
            'points_sha256': sha1,
            'timer_label': '00:59',
            'input_editable': False,
        }
        turn1_peer = copy.deepcopy(turn1_host)
        turn1_peer['input_editable'] = True
        turn2_host = {
            'offset_label_during_shot': ' - 2.000 ',
            'input_text_during_shot': '-0.1*x',
            'view_functions_visible': True,
            'view_functions_text': 'Player: f(x) = -0.1*x - 2.000\nPlayer: f(x) = 20*x + 201.000',
            'line_present': True,
            'point_count': 3520,
            'first_point': [10.0, -1.0],
            'last_point': [-25.0, 0.5],
            'points_sha256': sha2,
            'timer_label': '     ',
            'input_editable': False,
        }
        turn2_peer = copy.deepcopy(turn2_host)
        turn_obs = [
            {'turn': 1, 'active_role': 'host', 'expr': '20*x', 'is_final_turn': False, 'next_active_role': 'peer', 'host': turn1_host, 'peer': turn1_peer},
            {'turn': 2, 'active_role': 'peer', 'expr': '-0.1*x', 'is_final_turn': True, 'next_active_role': None, 'host': turn2_host, 'peer': turn2_peer},
        ]
        host_endgame = {
            'popup_visible': True,
            'team_label': 'Team 2 Victory!',
            'self_label': 'YOU lOST',
            'visible_victory_slots': [{'slot': 1, 'cosmetics': ['green', 'regular_eyes', 'soldier_helmet']}],
        }
        peer_endgame = {
            'popup_visible': True,
            'team_label': 'Team 2 Victory!',
            'self_label': 'YOU WON',
            'visible_victory_slots': [{'slot': 1, 'cosmetics': ['green', 'regular_eyes', 'soldier_helmet']}],
        }
        return dict(
            wire_state=wire_state,
            wire_trajectories=trajs,
            wire_deaths=deaths,
            host_play_prep=prep_host,
            peer_play_prep=prep_peer,
            turn_observations=turn_obs,
            host_endgame=host_endgame,
            peer_endgame=peer_endgame,
        )

    def test_exact_match_passes(self):
        res = phys.compare_host_peer_room_parity(**self._sample_parity_inputs())
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['divergence_count'], 0)

    def test_detects_line2d_offset_and_endgame_divergences(self):
        # Line2D point count mismatch
        inp = self._sample_parity_inputs()
        inp['turn_observations'][1]['peer']['point_count'] = 999
        res = phys.compare_host_peer_room_parity(**inp)
        self.assertFalse(res['ok'])
        self.assertTrue(any(d['field'] == 'turn2.line_point_count' for d in res['divergences']))

        # OffsetLabel mismatch
        inp2 = self._sample_parity_inputs()
        inp2['turn_observations'][0]['peer']['offset_label_during_shot'] = ' + 999.000 '
        res2 = phys.compare_host_peer_room_parity(**inp2)
        self.assertFalse(res2['ok'])
        self.assertTrue(any(d['field'] == 'turn1.offset_label_on_shot' for d in res2['divergences']))

        # Perspective SelfVictoryLabel mismatch
        inp3 = self._sample_parity_inputs()
        inp3['peer_endgame']['self_label'] = 'YOU lOST'
        res3 = phys.compare_host_peer_room_parity(**inp3)
        self.assertFalse(res3['ok'])
        self.assertTrue(any(d['field'] == 'endgame.self_label.peer' for d in res3['divergences']))


class SecurityAndIdentityGateTest(unittest.TestCase):
    def test_cli_rejects_dev_so_before_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev_so = make_fake_elf(Path(tmp) / 'libgw2_dev.so')
            nm_out = (
                '00000000001 T __cxa_thread_atexit_impl\n'
                '00000000002 T gdext_rust_init\n'
                '00000000003 T gw2_parse_len\n'
            )
            fake_proc = subprocess.CompletedProcess(['nm'], 0, stdout=nm_out, stderr='')
            with (
                mock.patch.object(pilot, 'verify_loopback_only_net', return_value=['lo']),
                mock.patch.object(pilot, 'verify_original_assets', return_value=(pilot.ORIG_SO_SHA256, pilot.PCK_SHA256)),
                mock.patch.object(pilot.subprocess, 'run', return_value=fake_proc),
                mock.patch.object(pilot, 'stage_rebuilt', side_effect=AssertionError('must not stage dev .so')),
            ):
                rc = phys.main(['--rebuilt-so', str(dev_so)])
            self.assertNotEqual(rc, 0)

    def test_cli_rejects_original_so_sha256_before_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_orig = make_fake_elf(Path(tmp) / 'libgraphwarrust.so')
            nm_out = (
                '00000000001 T __cxa_thread_atexit_impl\n'
                '00000000002 T gdext_rust_init\n'
            )
            fake_proc = subprocess.CompletedProcess(['nm'], 0, stdout=nm_out, stderr='')
            with (
                mock.patch.object(pilot, 'verify_loopback_only_net', return_value=['lo']),
                mock.patch.object(pilot, 'verify_original_assets', return_value=(pilot.ORIG_SO_SHA256, pilot.PCK_SHA256)),
                mock.patch.object(pilot, 'sha256_file', return_value=pilot.ORIG_SO_SHA256),
                mock.patch.object(pilot.subprocess, 'run', return_value=fake_proc),
                mock.patch.object(pilot, 'stage_rebuilt', side_effect=AssertionError('must not stage original .so')),
            ):
                rc = phys.main(['--rebuilt-so', str(fake_orig)])
            self.assertNotEqual(rc, 0)

    def test_cli_rejects_non_loopback_network(self):
        with mock.patch.object(
            pilot, 'verify_loopback_only_net',
            side_effect=pilot.NetworkIsolationError('eth0 exposed'),
        ):
            rc = phys.main(['--no-build'])
        self.assertNotEqual(rc, 0)

    def test_cli_rejects_tampered_client_gdextension_dev_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            cdir = Path(tmp) / 'client'
            cdir.mkdir()
            (cdir / 'project.godot').write_text(
                'config_version=5\n\n[application]\nrun/main_scene="res://scenes/main.tscn"\n',
                encoding='utf-8',
            )
            (cdir / 'gw2rebuild.gdextension').write_text(
                '[configuration]\nentry_symbol = "gdext_rust_init"\n\n'
                '[libraries]\n'
                'linux.debug.x86_64 = "res://local_dev.so"\n'
                'linux.release.x86_64 = "res://local_dev.so"\n',
                encoding='utf-8',
            )
            make_fake_elf(cdir / 'libgw2_rebuild.so')
            make_fake_elf(cdir / 'local_dev.so')

            def _fake_nm(cmd, **kwargs):
                lines = [
                    '00000000001 T __cxa_thread_atexit_impl',
                    '00000000002 T gdext_rust_init',
                ]
                if Path(cmd[-1]).name == 'local_dev.so':
                    lines.extend(f'0000000000{i + 3:x} T {s}' for i, s in enumerate(DEV_GW2_EXPORTS))
                return subprocess.CompletedProcess(cmd, 0, stdout='\n'.join(lines) + '\n', stderr='')

            with (
                mock.patch.object(pilot, 'verify_loopback_only_net', return_value=['lo']),
                mock.patch.object(pilot, 'verify_original_assets', return_value=(pilot.ORIG_SO_SHA256, pilot.PCK_SHA256)),
                mock.patch.object(pilot.subprocess, 'run', side_effect=_fake_nm),
                mock.patch.object(phys, 'pair', side_effect=AssertionError('must not launch Godot on tampered --client')),
            ):
                rc = phys.main(['--client', str(cdir)])
            self.assertNotEqual(rc, 0)


if __name__ == '__main__':
    unittest.main()
