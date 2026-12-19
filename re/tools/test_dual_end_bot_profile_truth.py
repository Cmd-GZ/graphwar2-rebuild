#!/usr/bin/env python3
"""Unit and negative-control tests for `dual_end_bot_profile_truth.py`."""
from __future__ import annotations

import base64
import copy
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import dual_end_bot_profile_truth as bp  # noqa: E402
from dual_end_physics_wire import COMPUTATION_SOURCE_REAL_WIRE, COMPUTATION_SOURCE_SCRIPTED_MOCK  # noqa: E402
import dual_end_pilot as pilot  # noqa: E402
import dual_end_replay_truth as replay_truth  # noqa: E402


def make_fake_elf(path: Path) -> Path:
    hdr = bytearray(64)
    hdr[0:4] = b'\x7fELF'
    hdr[4] = 2  # ELF64
    hdr[5] = 1  # LE
    hdr[6] = 1
    struct.pack_into('<HH', hdr, 16, 3, 62)  # ET_DYN, EM_X86_64
    path.write_bytes(bytes(hdr))
    return path


def make_valid_bot_entry() -> dict:
    line_sha = hashlib.sha256(b'bot-curve-points').hexdigest()
    return {
        'scenario': bp.SCENARIO_BOT_ORIG_HOST,
        'host_side': 'original',
        'peer_side': 'rebuilt',
        'computation_source': COMPUTATION_SOURCE_REAL_WIRE,
        'wire_tap': {
            'proxy_addr': '127.0.0.1:41234',
            'upstream_port': 41233,
            'accepted_connections': 1,
            'injected_bytes': 0,
            'modified_bytes': 0,
            'forwarded_c2s_bytes': 512,
            'forwarded_s2c_bytes': 3840,
            'c2s_frame_count': 10,
            's2c_frame_count': 42,
            'parse_errors': [],
        },
        'bot': {
            'player_id': 30,
            'connection_id': 1,
            'name': 'Wolfram',
            'team': 'Team2',
            'skin': 'bot_0',
            'face': 'no_face',
            'hat': 'no_hat',
            'soldier_ids': [31, 32],
        },
        'setup_parity': {
            'ok': True,
            'bot_in_host_ui': True,
            'bot_in_peer_ui': True,
            'host_players_by_team': {
                'Team1': [{'name': 'host_orig', 'soldier_count': 2, 'soldier_skins': ['yellow', 'yellow']}],
                'Team2': [
                    {'name': 'Wolfram', 'soldier_count': 2, 'soldier_skins': ['bot_0', 'bot_0']},
                    {'name': 'peer_rebu', 'soldier_count': 2, 'soldier_skins': ['yellow', 'yellow']},
                ],
            },
            'peer_players_by_team': {
                'Team1': [{'name': 'host_orig', 'soldier_count': 2, 'soldier_skins': ['yellow', 'yellow']}],
                'Team2': [
                    {'name': 'Wolfram', 'soldier_count': 2, 'soldier_skins': ['bot_0', 'bot_0']},
                    {'name': 'peer_rebu', 'soldier_count': 2, 'soldier_skins': ['yellow', 'yellow']},
                ],
            },
        },
        'human_turns_before_bot': [],
        'bot_shot': {
            'bot_fire_index': 0,
            'shooter_id': 31,
            'raw_function': '(0.71-x)',
            'corrected_function': '(0.71-x) + 3.210',
            'wire_start_point': [12.0, -2.5],
            'wire_end_x': -14.0,
            'wire_active_tick': 240,
            'host_line_present': True,
            'peer_line_present': True,
            'host_point_count': 973,
            'peer_point_count': 973,
            'host_first_point': [12.0, -2.5],
            'peer_first_point': [12.0, -2.5],
            'host_last_point': [-14.0, 11.2],
            'peer_last_point': [-14.0, 11.2],
            'host_points_sha256': line_sha,
            'peer_points_sha256': line_sha,
            'line_sha256_bit_exact': True,
            'host_view_functions_text': 'Wolfram: f(x) = (0.71-x) + 3.210',
            'peer_view_functions_text': 'Wolfram: f(x) = (0.71-x) + 3.210',
        },
    }


def make_valid_profile_side() -> tuple[dict, bytes]:
    cfg_after_rename = b'name: DualTest42\nskin: yellow\nface: regular_eyes\nhat: soldier_helmet\nmuted: false\n'
    cfg_after_cos = b'name: DualTest42\nskin: blue\nface: anime_eyes\nhat: crown\nmuted: false\n'
    cfg_mute_on = b'name: DualTest42\nskin: blue\nface: anime_eyes\nhat: crown\nmuted: true\n'
    cfg_mute_off = cfg_after_cos

    def _cfg_snap(raw: bytes) -> dict:
        return {
            'exists': True,
            'size_bytes': len(raw),
            'bytes_b64': base64.b64encode(raw).decode('ascii'),
            'sha256': hashlib.sha256(raw).hexdigest(),
            'text': raw.decode('utf-8'),
        }

    unmute_sha = hashlib.sha256(b'unmute-icon').hexdigest()
    mute_sha = hashlib.sha256(b'mute-icon').hexdigest()
    crop_sha = hashlib.sha256(b'showcase-rgba').hexdigest()

    rep = {
        'initial': {
            'display_server': 'X11',
            'name_text': 'pilot',
            'config': {'exists': False, 'bytes_b64': None, 'sha256': None, 'text': None},
            'mute': {
                'master_bus_index': 0,
                'is_bus_mute': False,
                'icon_basename': 'unmute',
                'icon_size': [128, 128],
                'icon_format': 5,
                'icon_pixels_sha256': unmute_sha,
            },
        },
        'player_screen_opened': {
            'player_screen_visible': True,
            'showcase_visible': True,
            'skin_block_visible': False,
            'pending_block_visible': False,
            'skin_button_count': bp.EXPECTED_SKIN_COUNT,
            'face_button_count': bp.EXPECTED_FACE_COUNT,
            'hat_button_count': bp.EXPECTED_HAT_COUNT,
            'faces_bg_before': ['yellow'] * bp.EXPECTED_FACE_COUNT,
            'hats_bg_before': ['yellow'] * bp.EXPECTED_HAT_COUNT,
        },
        'after_rename': {
            'name_text': bp.PROFILE_TEST_NAME,
            'config': _cfg_snap(cfg_after_rename),
        },
        'after_cosmetics': {
            'name_text': bp.PROFILE_TEST_NAME,
            'showcase_visible': True,
            'showcase_size': [400, 400],
            'faces_bg_after': [bp.PROFILE_TEST_SKIN] * bp.EXPECTED_FACE_COUNT,
            'hats_bg_after': [bp.PROFILE_TEST_SKIN] * bp.EXPECTED_HAT_COUNT,
            'showcase_render': {
                'rect': [1000, 300, 400, 400],
                'crop_rgba_sha256': crop_sha,
            },
            'config': _cfg_snap(cfg_after_cos),
        },
        'after_mute_on': {
            'mute': {
                'master_bus_index': 0,
                'is_bus_mute': True,
                'icon_basename': 'mute',
                'icon_size': [128, 128],
                'icon_format': 5,
                'icon_pixels_sha256': mute_sha,
            },
            'config': _cfg_snap(cfg_mute_on),
        },
        'after_mute_off': {
            'mute': {
                'master_bus_index': 0,
                'is_bus_mute': False,
                'icon_basename': 'unmute',
                'icon_size': [128, 128],
                'icon_format': 5,
                'icon_pixels_sha256': unmute_sha,
            },
            'config': _cfg_snap(cfg_mute_off),
        },
    }
    return rep, cfg_mute_off


class BotWireExtractorAndSolverTest(unittest.TestCase):
    def test_extracts_bot_identity_and_soldiers(self):
        raw_s2c = [
            ('NewConnection', {'connection_id': 2}),
            ('PlayerInfo', {'player_id': 10, 'connection_id': 1}),
            ('NameInfo', {'entity_id': 10, 'name': 'Host'}),
            ('TeamInfo', {'entity_id': 10, 'team': 'Team1'}),
            ('SkinGraphicsInfo', {'entity_id': 10, 'graphics_str': 'yellow'}),
            ('SoldierInfo', {'soldier_id': 11, 'player_id': 10}),
            ('PlayerInfo', {'player_id': 20, 'connection_id': 2}),
            ('NameInfo', {'entity_id': 20, 'name': 'Peer'}),
            ('TeamInfo', {'entity_id': 20, 'team': 'Team2'}),
            ('SoldierInfo', {'soldier_id': 21, 'player_id': 20}),
            ('PlayerInfo', {'player_id': 30, 'connection_id': 1}),
            ('TeamInfo', {'entity_id': 30, 'team': 'Team2'}),
            ('NameInfo', {'entity_id': 30, 'name': 'Deep Thought'}),
            ('SkinGraphicsInfo', {'entity_id': 30, 'graphics_str': 'bot_0'}),
            ('FaceGraphicsInfo', {'entity_id': 30, 'graphics_str': 'no_face'}),
            ('HatGraphicsInfo', {'entity_id': 30, 'graphics_str': 'no_hat'}),
            ('SoldierInfo', {'soldier_id': 31, 'player_id': 30}),
            ('SoldierInfo', {'soldier_id': 32, 'player_id': 30}),
            ('FunctionFire', {'soldier_id': 31}),
        ]
        events = [
            {'seq': i + 1, 'direction': 's2c', 'kind': k, 'body': b, 'msg': {k: b}}
            for i, (k, b) in enumerate(raw_s2c)
        ]
        det = bp.extract_bot_wire_details(events)
        self.assertEqual(det['bot_player_id'], 30)
        self.assertEqual(det['bot_soldier_ids'], [31, 32])
        self.assertEqual(det['players'][30]['name'], 'Deep Thought')
        self.assertEqual(det['players'][30]['skin'], 'bot_0')
        self.assertEqual(det['players'][30]['face'], 'no_face')
        self.assertEqual(det['players'][30]['hat'], 'no_hat')
        self.assertEqual(len(det['function_fires']), 1)
        self.assertEqual(det['function_fires'][0]['soldier_id'], 31)

    def test_safe_human_miss_avoids_multiple_soldiers(self):
        shooter = {'pos_x': -14.0, 'pos_y': 0.0, 'radius': 0.4}
        others = [
            {'pos_x': -13.5, 'pos_y': 11.0, 'radius': 0.4},
            {'pos_x': 12.0, 'pos_y': 1.0, 'radius': 0.4},
            {'pos_x': 14.0, 'pos_y': -3.0, 'radius': 0.4},
        ]
        expr = bp.choose_safe_human_miss(shooter, others, flip=False, obstacles=[])
        self.assertTrue(expr.startswith('-'), f'expected downward miss avoiding (-13.5, 11.0), got {expr!r}')


class BotScenarioContractValidationTest(unittest.TestCase):
    def test_accepts_valid_bot_scenario(self):
        entry = make_valid_bot_entry()
        self.assertEqual(bp.validate_bot_scenario_evidence(entry), [])

    def test_rejects_injected_or_modified_wire_bytes(self):
        for field in ('injected_bytes', 'modified_bytes'):
            with self.subTest(field=field):
                entry = make_valid_bot_entry()
                entry['wire_tap'][field] = 1
                errs = bp.validate_bot_scenario_evidence(entry)
                self.assertTrue(any(field in e for e in errs), errs)

    def test_rejects_scripted_mock_source(self):
        entry = make_valid_bot_entry()
        entry['computation_source'] = COMPUTATION_SOURCE_SCRIPTED_MOCK
        errs = bp.validate_bot_scenario_evidence(entry)
        self.assertTrue(any('computation_source' in e for e in errs), errs)

    def test_rejects_line2d_sha_or_point_count_mismatch(self):
        entry = make_valid_bot_entry()
        entry['bot_shot']['peer_points_sha256'] = hashlib.sha256(b'different').hexdigest()
        errs = bp.validate_bot_scenario_evidence(entry)
        self.assertTrue(any('SHA-256' in e for e in errs), errs)

        entry2 = make_valid_bot_entry()
        entry2['bot_shot']['peer_point_count'] = 972
        errs2 = bp.validate_bot_scenario_evidence(entry2)
        self.assertTrue(any('point_count' in e for e in errs2), errs2)

    def test_rejects_non_bot_shooter_or_setup_mismatch(self):
        entry = make_valid_bot_entry()
        entry['bot_shot']['shooter_id'] = 11
        errs = bp.validate_bot_scenario_evidence(entry)
        self.assertTrue(any('shooter_id' in e for e in errs), errs)

        entry2 = make_valid_bot_entry()
        entry2['setup_parity']['ok'] = False
        errs2 = bp.validate_bot_scenario_evidence(entry2)
        self.assertTrue(any('GameSetup' in e for e in errs2), errs2)


class ProfileAudioParityTest(unittest.TestCase):
    def test_exact_match_passes(self):
        orig, ob = make_valid_profile_side()
        rebuilt, rb = make_valid_profile_side()
        res = bp.compare_profile_audio_reports(orig, rebuilt, orig_disk_bytes=ob, rebuilt_disk_bytes=rb)
        self.assertTrue(res['ok'], res)
        self.assertTrue(res['disk_player_config']['byte_identical'])
        self.assertEqual(res['divergence_count'], 0)

    def test_rejects_single_byte_config_difference(self):
        orig, ob = make_valid_profile_side()
        rebuilt, rb = make_valid_profile_side()
        rb_mut = rb.replace(b'muted: false\n', b'muted: false\r\n')
        res = bp.compare_profile_audio_reports(orig, rebuilt, orig_disk_bytes=ob, rebuilt_disk_bytes=rb_mut)
        self.assertFalse(res['ok'])
        self.assertFalse(res['disk_player_config']['byte_identical'])

    def test_rejects_mute_bus_or_showcase_pixel_divergence(self):
        orig, ob = make_valid_profile_side()
        rebuilt, rb = make_valid_profile_side()
        rebuilt['after_mute_on']['mute']['is_bus_mute'] = False
        res = bp.compare_profile_audio_reports(orig, rebuilt, orig_disk_bytes=ob, rebuilt_disk_bytes=rb)
        self.assertFalse(res['ok'])
        self.assertTrue(any('first MuteButton toggle' in e for e in res['validation_errors']))

        orig2, ob2 = make_valid_profile_side()
        rebuilt2, rb2 = make_valid_profile_side()
        rebuilt2['after_cosmetics']['showcase_render']['crop_rgba_sha256'] = '0' * 64
        res2 = bp.compare_profile_audio_reports(orig2, rebuilt2, orig_disk_bytes=ob2, rebuilt_disk_bytes=rb2)
        self.assertFalse(res2['ok'])
        self.assertTrue(any('showcase_render.crop_rgba_sha256' in d['field'] for d in res2['divergences']))


class CliAndSecurityGateTest(unittest.TestCase):
    def test_parse_suite_selection(self):
        self.assertEqual(bp.parse_suite_selection('all'), ['bot', 'profile'])
        self.assertEqual(bp.parse_suite_selection('bot'), ['bot'])
        self.assertEqual(bp.parse_suite_selection('profile,bot'), ['profile', 'bot'])
        with self.assertRaises(ValueError):
            bp.parse_suite_selection('bogus')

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
                mock.patch.object(
                    replay_truth,
                    'verify_original_assets_at',
                    return_value=(pilot.ORIG_SO_SHA256, pilot.PCK_SHA256, Path('/o.so'), Path('/o.pck'), Path('/g')),
                ),
                mock.patch.object(pilot.subprocess, 'run', return_value=fake_proc),
                mock.patch.object(replay_truth, 'stage_rebuilt_at', side_effect=AssertionError('must not stage dev .so')),
            ):
                rc = bp.main(['--reuse-so', str(dev_so)])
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
                mock.patch.object(
                    replay_truth,
                    'verify_original_assets_at',
                    return_value=(pilot.ORIG_SO_SHA256, pilot.PCK_SHA256, Path('/o.so'), Path('/o.pck'), Path('/g')),
                ),
                mock.patch.object(pilot, 'sha256_file', return_value=pilot.ORIG_SO_SHA256),
                mock.patch.object(pilot.subprocess, 'run', return_value=fake_proc),
                mock.patch.object(replay_truth, 'stage_rebuilt_at', side_effect=AssertionError('must not stage orig .so')),
            ):
                rc = bp.main(['--rebuilt-so', str(fake_orig)])
            self.assertNotEqual(rc, 0)

    def test_cli_rejects_non_loopback_network(self):
        with mock.patch.object(
            pilot, 'verify_loopback_only_net',
            side_effect=pilot.NetworkIsolationError('eth0 exposed'),
        ):
            rc = bp.main(['--no-build'])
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
            make_fake_elf(cdir / 'local_dev.so')

            nm_out = (
                '00000000001 T __cxa_thread_atexit_impl\n'
                '00000000002 T gdext_rust_init\n'
                '00000000003 T gw2_simulate\n'
            )
            fake_proc = subprocess.CompletedProcess(['nm'], 0, stdout=nm_out, stderr='')
            with (
                mock.patch.object(pilot, 'verify_loopback_only_net', return_value=['lo']),
                mock.patch.object(
                    replay_truth,
                    'verify_original_assets_at',
                    return_value=(pilot.ORIG_SO_SHA256, pilot.PCK_SHA256, Path('/o.so'), Path('/o.pck'), Path('/g')),
                ),
                mock.patch.object(pilot.subprocess, 'run', return_value=fake_proc),
                mock.patch.object(replay_truth, 'xvfb_display', side_effect=AssertionError('must not launch Xvfb on tampered --client')),
            ):
                rc = bp.main(['--client', str(cdir)])
            self.assertNotEqual(rc, 0)


if __name__ == '__main__':
    unittest.main()
