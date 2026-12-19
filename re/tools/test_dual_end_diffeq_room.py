#!/usr/bin/env python3
"""Unit and fail-closed negative tests for `dual_end_diffeq_room.py`."""
from __future__ import annotations

import copy
import hashlib
import math
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import dual_end_diffeq_room as diffeq  # noqa: E402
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


def make_valid_diffeq_entry() -> dict:
    sha_a = hashlib.sha256(b'diffeq-turn1-rk4-points').hexdigest()
    sha_b = hashlib.sha256(b'diffeq-turn2-rk4-points').hexdigest()
    return {
        'scenario': diffeq.SCENARIO_REBUILT_HOST,
        'host_side': 'rebuilt',
        'peer_side': 'original',
        'computation_source': diffeq.COMPUTATION_SOURCE_REAL_WIRE,
        'comparison_mode': 'real_server_diffeq_rk4_cross_interop_room',
        'wire_function_mode': diffeq.DIFFEQ_WIRE_MODE,
        'wire_function_mode_discriminant': 1,
        'wire_function_mode_events': [
            {'seq': 4, 'direction': 's2c', 'function_mode': 'NormalFunction', 'discriminant': 0},
            {'seq': 11, 'direction': 's2c', 'function_mode': 'DiffEqFunction', 'discriminant': 1},
        ],
        'input_parity': pilot.INPUT_PARITY_IDENTICAL,
        'identical_fixed_input': True,
        'input_reasons': [],
        'wire_tap': {
            'proxy_addr': '127.0.0.1:45678',
            'upstream_port': 45677,
            'accepted_connections': 1,
            'injected_bytes': 0,
            'modified_bytes': 0,
            'injected_frames': 0,
            'modified_frames': 0,
            'forwarded_c2s_bytes': 720,
            'forwarded_s2c_bytes': 4608,
            'c2s_frame_count': 14,
            's2c_frame_count': 54,
            'parse_errors': [],
        },
        'initial_entities': [
            {'entity_id': 11, 'pos_x': -12.0, 'pos_y': 2.0, 'radius': 0.4},
            {'entity_id': 22, 'pos_x': 12.0, 'pos_y': -1.0, 'radius': 0.4},
        ],
        'initial_obstacle_count': 6,
        'submitted_expressions': ['0.2*y', '0.06000*y+0.123456'],
        'wire_trajectory_summaries': [
            {
                'turn': 1,
                'shooter_id': 11,
                'fire_seq': 22,
                'raw_function': '0.2*y',
                'corrected_function': '0.2*y',
                'wire_start_point': [-12.0, 2.0],
                'wire_end_x': -1.925,
                'wire_active_tick': 300,
                'wire_explosion_point': [-1.925, 14.99],
                'wire_explosion_tick': 358,
                'first_point': [-12.0, 2.0],
                'last_point': [-1.925, 14.99],
                'point_count': 1719,
                'points_sha256': sha_a,
                'max_chord_deviation': 1.92,
            },
            {
                'turn': 2,
                'shooter_id': 22,
                'fire_seq': 39,
                'raw_function': '0.06000*y+0.123456',
                'corrected_function': '0.06000*y+0.123456',
                'wire_start_point': [12.0, -1.0],
                'wire_end_x': -25.0,
                'wire_active_tick': 600,
                'wire_explosion_point': [-25.0, 6.2],
                'wire_explosion_tick': 740,
                'first_point': [12.0, -1.0],
                'last_point': [-24.99, 6.2],
                'point_count': 3980,
                'points_sha256': sha_b,
                'max_chord_deviation': 1.35,
            },
        ],
        'wire_deaths': [
            {
                'entity_id': 11,
                'alive': False,
                'queued_tick': 685,
                'life_info_seq': 47,
                'death_effect': {'effect_type': 'Death', 'start_tick': 685, 'pos': [-12.0, 2.0]},
            },
        ],
        'wire_turn_transitions': [
            {'seq': 16, 'player_id': 10, 'soldier_id': 11, 'team': 'Team1'},
            {'seq': 31, 'player_id': 20, 'soldier_id': 22, 'team': 'Team2'},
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
            'diffeq_ui': {
                'setup_function_mode_icon_host': 'dx_dy_option',
                'setup_function_mode_icon_peer': 'dx_dy_option',
                'y_button_visible_host': True,
                'y_button_visible_peer': True,
                'y_button_disabled_host': False,
                'y_button_disabled_peer': False,
                'fx_button_icon_host': 'dx_dy_option',
                'fx_button_icon_peer': 'dx_dy_option',
                'offset_label_host': ' ',
                'offset_label_peer': ' ',
                'has_derivative_prefix': True,
            },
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
        'orig_rk4_oracle': {
            'oracle_so_sha256': pilot.ORIG_SO_SHA256,
            'checked_shots': 2,
            'all_ok': True,
            'shots': [
                {
                    'turn': 1,
                    'shooter_id': 11,
                    'oracle_so_sha256': pilot.ORIG_SO_SHA256,
                    'oracle_point_count': 1719,
                    'live_point_count': 1719,
                    'point_count_match': True,
                    'oracle_points_sha256': sha_a,
                    'live_points_sha256': sha_a,
                    'sha256_match': True,
                    'oracle_max_chord_deviation': 1.92,
                    'nonlinear_ok': True,
                    'explosion_match': True,
                    'ok': True,
                },
                {
                    'turn': 2,
                    'shooter_id': 22,
                    'oracle_so_sha256': pilot.ORIG_SO_SHA256,
                    'oracle_point_count': 3980,
                    'live_point_count': 3980,
                    'point_count_match': True,
                    'oracle_points_sha256': sha_b,
                    'live_points_sha256': sha_b,
                    'sha256_match': True,
                    'oracle_max_chord_deviation': 1.35,
                    'nonlinear_ok': True,
                    'explosion_match': True,
                    'ok': True,
                },
            ],
        },
    }


class WireDiffEqExtractionTest(unittest.TestCase):
    def test_extracts_function_mode_transition_and_discriminants(self):
        events = [
            {'seq': 1, 'direction': 's2c', 'kind': 'NewConnection', 'body': {'connection_id': 2}},
            {'seq': 2, 'direction': 's2c', 'kind': 'FunctionModeInfo', 'body': {'function_mode': 'NormalFunction'}},
            {'seq': 3, 'direction': 'c2s', 'kind': 'FunctionModeChangeRequest', 'body': {}},
            {'seq': 4, 'direction': 's2c', 'kind': 'FunctionModeInfo', 'body': {'function_mode': 'DiffEqFunction'}},
            {'seq': 5, 'direction': 's2c', 'kind': 'GameStateInfo', 'body': {'game_state': 'WaitingForFunctions'}},
            {'seq': 6, 'direction': 's2c', 'kind': 'FunctionFire', 'body': {'soldier_id': 11}},
            {'seq': 7, 'direction': 's2c', 'kind': 'FunctionInfo', 'body': {'owner_id': 11, 'function': '0.2*y', 'corrected_function': '0.2*y'}},
            {'seq': 8, 'direction': 's2c', 'kind': 'FunctionPoints', 'body': {'owner_id': 11, 'start_x': -10.0, 'start_y': 2.0, 'end_x': 0.07}},
        ]
        st = diffeq.extract_diffeq_wire_state(events)
        self.assertEqual(st['latest_function_mode'], 'DiffEqFunction')
        self.assertEqual(st['latest_function_mode_discriminant'], 1)
        self.assertEqual(len(st['function_mode_events']), 2)
        self.assertEqual(st['function_mode_events'][0]['discriminant'], 0)
        self.assertEqual(st['function_mode_events'][1]['discriminant'], 1)
        self.assertEqual(len(st['function_mode_change_requests']), 1)
        self.assertEqual(st['event_counts']['FunctionModeInfo'], 2)
        self.assertEqual(st['event_counts']['FunctionFire'], 1)

    def test_augment_wire_tap_integrity_tracks_zero_and_nonzero(self):
        clean = diffeq.augment_wire_tap_integrity({'injected_bytes': 0, 'modified_bytes': 0, 's2c_frame_count': 12})
        self.assertEqual(clean['injected_frames'], 0)
        self.assertEqual(clean['modified_frames'], 0)

        tampered = diffeq.augment_wire_tap_integrity({'injected_bytes': 8, 'modified_bytes': 1, 's2c_frame_count': 12})
        self.assertGreater(tampered['injected_frames'], 0)
        self.assertGreater(tampered['modified_frames'], 0)

    def test_passive_wire_tap_forwards_diffeq_frames_verbatim(self):
        upstream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        upstream.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        upstream.bind(('127.0.0.1', 0))
        upstream.listen(1)
        up_port = upstream.getsockname()[1]

        s2c_msgs = [
            {'FunctionModeInfo': {'function_mode': 'DiffEqFunction'}},
            {'FunctionInfo': {'owner_id': 11, 'function': '0.2*y', 'corrected_function': '0.2*y'}},
        ]

        def _server():
            conn, _ = upstream.accept()
            with conn:
                conn.recv(4096)
                conn.sendall(b''.join(diffeq.encode_wire_frame(m) for m in s2c_msgs))
                conn.recv(16)

        srv_t = threading.Thread(target=_server, daemon=True)
        srv_t.start()
        try:
            with diffeq.LoopbackWireTap(up_port) as tap:
                cli = socket.create_connection(('127.0.0.1', tap.listen_port), timeout=5.0)
                with cli:
                    cli.sendall(diffeq.encode_wire_frame({'FunctionModeChangeRequest': {}}))
                    evs = tap.wait_for(
                        lambda e: diffeq.extract_diffeq_wire_state(e)['latest_function_mode'] == 'DiffEqFunction',
                        timeout=5.0,
                        desc='DiffEq FunctionModeInfo',
                    )
                    self.assertEqual(diffeq.extract_diffeq_wire_state(evs)['latest_function_mode_discriminant'], 1)
                integrity = diffeq.augment_wire_tap_integrity(tap.integrity_summary())
                self.assertEqual(integrity['injected_bytes'], 0)
                self.assertEqual(integrity['modified_bytes'], 0)
                self.assertEqual(integrity['injected_frames'], 0)
                self.assertEqual(integrity['modified_frames'], 0)
                self.assertEqual(integrity['parse_errors'], [])
        finally:
            upstream.close()
            srv_t.join(timeout=2.0)


class DiffEqGeometryAndSolverTest(unittest.TestCase):
    def test_expr_uses_y_and_chord_deviation(self):
        for yes in ('0.2*y', '0.1*x-0.1*y', 'sin(x)-0.2*y', 'Y+1', '0.06000*y+0.500000'):
            self.assertTrue(diffeq.expr_uses_y(yes), yes)
        for no in ('20*x', '-0.5*x*x', 'sin(x)+1', '0', '', 'myvar+x'):
            self.assertFalse(diffeq.expr_uses_y(no), no)

        straight = [(float(i), 2.0 * i + 1.0) for i in range(20)]
        self.assertAlmostEqual(diffeq.curve_max_chord_deviation(straight), 0.0, places=9)
        self.assertEqual(diffeq.curve_max_chord_deviation([(0.0, 0.0), (1.0, 1.0)]), 0.0)
        curved = [(float(i), 0.1 * i * i) for i in range(20)]
        self.assertGreater(diffeq.curve_max_chord_deviation(curved), 2.0)

    def test_format_diffeq_rhs_expr_never_uses_scientific_notation(self):
        expr, params = diffeq.format_diffeq_rhs_expr(
            a=-0.06, b=0.000012, c=-0.000045, amp=0.6, freq=0.125, u0=-10.0,
        )
        self.assertNotIn('e', expr.lower())
        self.assertTrue(diffeq.expr_uses_y(expr))
        self.assertAlmostEqual(params[0], -0.06, places=5)

    def test_hash_points_f32_sensitive_to_changes(self):
        pts1 = [(-10.0, 2.0), (-9.99, 2.004), (-9.98, 2.0081)]
        pts2 = list(pts1)
        pts2[1] = (-9.99, 2.005)
        h1 = diffeq.hash_points_f32(pts1)
        h2 = diffeq.hash_points_f32(pts2)
        self.assertRegex(h1, diffeq.SHA256_HEX_RE)
        self.assertNotEqual(h1, h2)

    def test_solve_diffeq_miss_handles_zero_y_and_both_directions(self):
        obstacles = [{'pos_x': 0.0, 'pos_y': 0.0, 'radius': 2.0}]
        for flip, sx, sy, tx, ty in (
            (False, -12.0, 0.0, 12.0, 0.0),
            (False, -14.0, 3.0, 14.0, -2.0),
            (True, 12.0, 0.0, -12.0, 1.5),
            (True, 15.0, -4.0, -10.0, 4.0),
        ):
            plan = diffeq.solve_diffeq_miss_expression(
                {'pos_x': sx, 'pos_y': sy, 'radius': 0.4},
                {'pos_x': tx, 'pos_y': ty, 'radius': 0.4},
                flip=flip,
                obstacles=obstacles,
            )
            self.assertFalse(plan['expected_hit'], plan)
            self.assertTrue(diffeq.expr_uses_y(plan['expr']), plan)
            self.assertGreaterEqual(plan['estimated_points'], diffeq.MIN_DIFFEQ_LINE_POINTS)
            self.assertGreaterEqual(plan['estimated_max_chord_deviation'], diffeq.MIN_NONLINEAR_DEVIATION)

    def test_solve_diffeq_hitting_expression_clears_obstacles_both_teams(self):
        # Central obstacle forces curved arching ODE rather than straight line.
        obstacles = [
            {'pos_x': 0.0, 'pos_y': 0.0, 'radius': 3.2},
            {'pos_x': -4.0, 'pos_y': -3.0, 'radius': 2.0},
        ]
        for flip, sx, sy, tx, ty in (
            (False, -12.0, 0.5, 12.0, -0.5),
            (True, 12.0, -0.5, -12.0, 0.5),
        ):
            plan = diffeq.solve_diffeq_hitting_expression(
                {'pos_x': sx, 'pos_y': sy, 'radius': 0.4},
                {'pos_x': tx, 'pos_y': ty, 'radius': 0.4},
                flip=flip,
                obstacles=obstacles,
            )
            self.assertTrue(plan['expected_hit'], f'flip={flip} plan={plan}')
            self.assertTrue(diffeq.expr_uses_y(plan['expr']), plan)
            self.assertNotIn('e', plan['expr'].lower())
            self.assertGreaterEqual(plan['estimated_points'], 20)
            self.assertGreaterEqual(plan['estimated_max_chord_deviation'], 0.04)


class DiffEqParityComparatorTest(unittest.TestCase):
    def _sample_parity_inputs(self):
        sha1 = hashlib.sha256(b'diffeq-line1').hexdigest()
        sha2 = hashlib.sha256(b'diffeq-line2').hexdigest()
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
                {'entity_id': 11, 'pos_x': -10.0, 'pos_y': 2.0, 'radius': 0.4},
                {'entity_id': 21, 'pos_x': 10.0, 'pos_y': -1.0, 'radius': 0.4},
            ],
        }
        trajs = [
            {
                'turn': 1, 'shooter_id': 11, 'raw_function': '0.2*y', 'corrected_function': '0.2*y',
                'wire_start_point': [-10.0, 2.0], 'wire_end_x': 0.07,
            },
            {
                'turn': 2, 'shooter_id': 21, 'raw_function': '0.06000*y+0.120000',
                'corrected_function': '0.06000*y+0.120000',
                'wire_start_point': [10.0, -1.0], 'wire_end_x': -25.0,
            },
        ]
        deaths = [{'entity_id': 11, 'alive': False}]
        setup_ok = {'function_mode_icon': 'dx_dy_option', 'function_mode_button_visible': True}
        prep_host = {
            'rendered_entities': [
                {'board_x': -10.0, 'board_y': 2.0, 'mirrored': False},
                {'board_x': 10.0, 'board_y': -1.0, 'mirrored': False},
            ],
            'y_button_visible': True,
            'y_button_disabled': False,
            'fx_button_icon': 'dx_dy_option',
            'offset_label': ' ',
        }
        prep_peer = copy.deepcopy(prep_host)
        prep_peer['rendered_entities'][0]['mirrored'] = True
        prep_peer['rendered_entities'][1]['mirrored'] = True

        t1_host = {
            'y_button_visible': True,
            'y_button_disabled': False,
            'fx_button_icon': 'dx_dy_option',
            'offset_label_during_shot': ' ',
            'input_text_during_shot': '0.2*y',
            'view_functions_visible': True,
            'view_functions_text': 'Player: dy/dx = 0.2*y',
            'line_present': True,
            'point_count': 1719,
            'first_point': [-10.0, 2.0],
            'last_point': [0.07, 14.99],
            'points_sha256': sha1,
            'max_chord_deviation': 1.92,
            'timer_label': '00:59',
            'input_editable': False,
        }
        t1_peer = copy.deepcopy(t1_host)
        t1_peer['input_editable'] = True

        t2_host = {
            'y_button_visible': True,
            'y_button_disabled': False,
            'fx_button_icon': 'dx_dy_option',
            'offset_label_during_shot': ' ',
            'input_text_during_shot': '0.06000*y+0.120000',
            'view_functions_visible': True,
            'view_functions_text': 'Player: dy/dx = 0.06000*y+0.120000\nPlayer: dy/dx = 0.2*y',
            'line_present': True,
            'point_count': 3610,
            'first_point': [10.0, -1.0],
            'last_point': [-25.0, 5.2],
            'points_sha256': sha2,
            'max_chord_deviation': 1.44,
            'timer_label': '     ',
            'input_editable': False,
        }
        t2_peer = copy.deepcopy(t2_host)

        turn_obs = [
            {'turn': 1, 'active_role': 'host', 'expr': '0.2*y', 'is_final_turn': False, 'next_active_role': 'peer', 'host': t1_host, 'peer': t1_peer},
            {'turn': 2, 'active_role': 'peer', 'expr': '0.06000*y+0.120000', 'is_final_turn': True, 'next_active_role': None, 'host': t2_host, 'peer': t2_peer},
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
            host_setup_mode=dict(setup_ok),
            peer_setup_mode=dict(setup_ok),
            host_play_prep=prep_host,
            peer_play_prep=prep_peer,
            turn_observations=turn_obs,
            host_endgame=host_endgame,
            peer_endgame=peer_endgame,
        )

    def test_exact_diffeq_match_passes(self):
        res = diffeq.compare_host_peer_diffeq_parity(**self._sample_parity_inputs())
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['divergence_count'], 0)
        self.assertTrue(res['diffeq_ui']['y_button_visible_host'])
        self.assertTrue(res['diffeq_ui']['y_button_visible_peer'])
        self.assertFalse(res['diffeq_ui']['y_button_disabled_host'])
        self.assertTrue(res['diffeq_ui']['has_derivative_prefix'])

    def test_detects_y_button_hidden_or_disabled(self):
        inp = self._sample_parity_inputs()
        inp['peer_play_prep']['y_button_visible'] = False
        res = diffeq.compare_host_peer_diffeq_parity(**inp)
        self.assertFalse(res['ok'])
        self.assertTrue(any('y_button_visible' in d['field'] for d in res['divergences']))

        inp2 = self._sample_parity_inputs()
        inp2['host_play_prep']['y_button_disabled'] = True
        res2 = diffeq.compare_host_peer_diffeq_parity(**inp2)
        self.assertFalse(res2['ok'])
        self.assertTrue(any('y_button' in d['field'] for d in res2['divergences']))

    def test_detects_wrong_mode_icon_offset_or_missing_dydx_prefix(self):
        inp = self._sample_parity_inputs()
        inp['peer_setup_mode']['function_mode_icon'] = 'fx_option'
        res = diffeq.compare_host_peer_diffeq_parity(**inp)
        self.assertFalse(res['ok'])
        self.assertTrue(any(d['field'] == 'setup.function_mode_icon' for d in res['divergences']))

        inp2 = self._sample_parity_inputs()
        inp2['turn_observations'][0]['host']['offset_label_during_shot'] = ' + 2.000 '
        inp2['turn_observations'][0]['peer']['offset_label_during_shot'] = ' + 2.000 '
        res2 = diffeq.compare_host_peer_diffeq_parity(**inp2)
        self.assertFalse(res2['ok'])
        self.assertTrue(any('offset_label_blank' in d['field'] for d in res2['divergences']))

        inp3 = self._sample_parity_inputs()
        inp3['turn_observations'][0]['host']['view_functions_text'] = 'Player: f(x) = 0.2*y'
        inp3['turn_observations'][0]['peer']['view_functions_text'] = 'Player: f(x) = 0.2*y'
        res3 = diffeq.compare_host_peer_diffeq_parity(**inp3)
        self.assertFalse(res3['ok'])
        self.assertTrue(any('dydx_prefix' in d['field'] for d in res3['divergences']))
        self.assertTrue(any('forbids_fx_prefix' in d['field'] for d in res3['divergences']))

    def test_detects_line2d_sha256_mismatch_short_or_linear_curve(self):
        inp = self._sample_parity_inputs()
        inp['turn_observations'][1]['peer']['points_sha256'] = '0' * 64
        res = diffeq.compare_host_peer_diffeq_parity(**inp)
        self.assertFalse(res['ok'])
        self.assertTrue(any(d['field'] == 'turn2.line_points_sha256' for d in res['divergences']))

        inp2 = self._sample_parity_inputs()
        inp2['turn_observations'][0]['host']['point_count'] = 4
        inp2['turn_observations'][0]['peer']['point_count'] = 4
        res2 = diffeq.compare_host_peer_diffeq_parity(**inp2)
        self.assertFalse(res2['ok'])
        self.assertTrue(any(d['field'] == 'turn1.line_point_count_min' for d in res2['divergences']))

        inp3 = self._sample_parity_inputs()
        inp3['turn_observations'][0]['host']['max_chord_deviation'] = 0.001
        inp3['turn_observations'][0]['peer']['max_chord_deviation'] = 0.001
        res3 = diffeq.compare_host_peer_diffeq_parity(**inp3)
        self.assertFalse(res3['ok'])
        self.assertTrue(any(d['field'] == 'turn1.line_nonlinear_curve' for d in res3['divergences']))


class DiffEqContractValidationTest(unittest.TestCase):
    def test_valid_entry_passes_contract(self):
        errs = diffeq.validate_diffeq_scenario_evidence(make_valid_diffeq_entry())
        self.assertEqual(errs, [])

    def test_rejects_injected_or_modified_frames_and_bytes(self):
        for field in ('injected_frames', 'modified_frames', 'injected_bytes', 'modified_bytes'):
            entry = make_valid_diffeq_entry()
            entry['wire_tap'][field] = 1
            errs = diffeq.validate_diffeq_scenario_evidence(entry)
            self.assertTrue(any(field in e for e in errs), (field, errs))

    def test_rejects_wrong_function_mode(self):
        entry = make_valid_diffeq_entry()
        entry['wire_function_mode'] = 'NormalFunction'
        entry['wire_function_mode_discriminant'] = 0
        entry['wire_function_mode_events'] = [
            {'seq': 4, 'direction': 's2c', 'function_mode': 'NormalFunction', 'discriminant': 0},
        ]
        errs = diffeq.validate_diffeq_scenario_evidence(entry)
        self.assertTrue(any('wire_function_mode' in e for e in errs), errs)
        self.assertTrue(any('discriminant' in e for e in errs), errs)
        self.assertTrue(any('FunctionModeInfo(DiffEqFunction)' in e for e in errs), errs)

    def test_rejects_non_y_expression_or_normal_offset_in_diffeq(self):
        entry = make_valid_diffeq_entry()
        entry['submitted_expressions'][0] = '20*x'
        errs = diffeq.validate_diffeq_scenario_evidence(entry)
        self.assertTrue(any('variable y' in e for e in errs), errs)

        entry2 = make_valid_diffeq_entry()
        entry2['wire_trajectory_summaries'][0]['corrected_function'] = '0.2*y + 1.000'
        errs2 = diffeq.validate_diffeq_scenario_evidence(entry2)
        self.assertTrue(any('no additive offset' in e for e in errs2), errs2)

    def test_rejects_y_button_hidden_disabled_or_missing_dydx(self):
        entry = make_valid_diffeq_entry()
        entry['client_parity']['diffeq_ui']['y_button_visible_peer'] = False
        errs = diffeq.validate_diffeq_scenario_evidence(entry)
        self.assertTrue(any('YButton must be visible' in e for e in errs), errs)

        entry2 = make_valid_diffeq_entry()
        entry2['client_parity']['diffeq_ui']['y_button_disabled_host'] = True
        errs2 = diffeq.validate_diffeq_scenario_evidence(entry2)
        self.assertTrue(any('YButton must be enabled' in e for e in errs2), errs2)

        entry3 = make_valid_diffeq_entry()
        entry3['client_parity']['diffeq_ui']['has_derivative_prefix'] = False
        errs3 = diffeq.validate_diffeq_scenario_evidence(entry3)
        self.assertTrue(any('dy/dx = ' in e for e in errs3), errs3)

    def test_rejects_degenerate_line_linear_curve_or_oracle_mismatch(self):
        entry = make_valid_diffeq_entry()
        entry['wire_trajectory_summaries'][0]['point_count'] = 1
        errs = diffeq.validate_diffeq_scenario_evidence(entry)
        self.assertTrue(any('point_count' in e for e in errs), errs)

        entry2 = make_valid_diffeq_entry()
        entry2['wire_trajectory_summaries'][0]['max_chord_deviation'] = 0.0
        errs2 = diffeq.validate_diffeq_scenario_evidence(entry2)
        self.assertTrue(any('max_chord_deviation' in e for e in errs2), errs2)

        entry3 = make_valid_diffeq_entry()
        entry3['orig_rk4_oracle']['shots'][1]['sha256_match'] = False
        entry3['orig_rk4_oracle']['all_ok'] = False
        errs3 = diffeq.validate_diffeq_scenario_evidence(entry3)
        self.assertTrue(any('orig_rk4_oracle' in e for e in errs3), errs3)

        entry4 = make_valid_diffeq_entry()
        entry4['orig_rk4_oracle']['oracle_so_sha256'] = 'a' * 64
        errs4 = diffeq.validate_diffeq_scenario_evidence(entry4)
        self.assertTrue(any('sha256 mismatch' in e for e in errs4), errs4)

    def test_rejects_scripted_mock_source(self):
        entry = make_valid_diffeq_entry()
        entry['computation_source'] = diffeq.COMPUTATION_SOURCE_SCRIPTED_MOCK
        errs = diffeq.validate_diffeq_scenario_evidence(entry)
        self.assertTrue(any('computation_source' in e for e in errs), errs)


class SecurityIdentityAndCliGateTest(unittest.TestCase):
    def test_parse_scenario_selection(self):
        self.assertEqual(diffeq.parse_scenario_selection('all'), list(diffeq.ALL_SCENARIOS))
        self.assertEqual(
            diffeq.parse_scenario_selection('rebuilt_server_orig_peer,orig_server_rebuilt_peer'),
            ['rebuilt_server_orig_peer', 'orig_server_rebuilt_peer'],
        )
        with self.assertRaises(ValueError):
            diffeq.parse_scenario_selection('bogus_scenario')

    def test_cli_flag_aliases_parse_cleanly(self):
        parser = diffeq.build_parser()
        args = parser.parse_args([
            '--reuse-so', '/tmp/fake.so',
            '--display-num', '84',
            '--scenarios', 'orig_server_rebuilt_peer',
            '--out-json', '/tmp/out.json',
        ])
        self.assertEqual(args.reuse_so, '/tmp/fake.so')
        self.assertEqual(args.display_num, 84)
        self.assertEqual(args.scenarios, 'orig_server_rebuilt_peer')
        self.assertEqual(args.json_out, Path('/tmp/out.json'))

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
                rc = diffeq.main(['--rebuilt-so', str(dev_so)])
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
                mock.patch.object(pilot, 'stage_rebuilt', side_effect=AssertionError('must not stage orig .so')),
            ):
                rc = diffeq.main(['--rebuilt-so', str(fake_orig)])
            self.assertNotEqual(rc, 0)

    def test_cli_rejects_non_loopback_network(self):
        with mock.patch.object(
            pilot, 'verify_loopback_only_net',
            side_effect=pilot.NetworkIsolationError('eth0 exposed'),
        ):
            rc = diffeq.main(['--no-build'])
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
                mock.patch.object(diffeq, 'pair', side_effect=AssertionError('must not launch Godot on tampered --client')),
            ):
                rc = diffeq.main(['--client', str(cdir)])
            self.assertNotEqual(rc, 0)


if __name__ == '__main__':
    unittest.main()
