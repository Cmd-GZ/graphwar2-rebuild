#!/usr/bin/env python3
"""Unit and negative-control tests for `dual_end_replay_truth.py`."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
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

import dual_end_pilot as pilot  # noqa: E402
import dual_end_replay_truth as rt  # noqa: E402


def make_fake_elf(path: Path) -> Path:
    hdr = bytearray(64)
    hdr[0:4] = b'\x7fELF'
    hdr[4] = 2  # ELF64
    hdr[5] = 1  # LE
    hdr[6] = 1
    struct.pack_into('<HH', hdr, 16, 3, 62)  # ET_DYN, EM_X86_64
    path.write_bytes(bytes(hdr))
    return path


def make_valid_replay_side(*, pause_mmss: str = '01:59', resume_mmss: str = '01:58') -> dict:
    sha1 = hashlib.sha256(b'turn1-curve-points').hexdigest()
    sha2 = hashlib.sha256(b'turn2-curve-points').hexdigest()
    entities_4 = [[-20.82, 11.37], [-2.54, -9.96], [19.91, 13.62], [21.75, 9.97]]
    entities_3 = [[-20.82, 11.37], [-2.54, -9.96], [19.91, 13.62]]
    entities_1 = [[19.91, 13.62]]
    cp0 = {
        'play_visible': True,
        'popup_visible': False,
        'play_pause_visible': True,
        'play_pause_icon': 'play_option',
        'input_text': '',
        'input_editable': False,
        'timer_label': '01:52',
        'offset_label': '     ',
        'view_functions_visible': False,
        'view_functions_text': '',
        'view_btn_icon': 'view_recent_functions',
        'entity_count': 4,
        'entities': entities_4,
        'line_summary': {'line_count': 0, 'total_points': 0, 'lines': []},
    }
    cp1_line = {
        'line_count': 1,
        'total_points': 4120,
        'lines': [{
            'point_count': 4120,
            'first_point': [-2.54, -9.96],
            'last_point': [23.22, 14.99],
            'points_sha256': sha1,
        }],
    }
    cp3_line = {
        'line_count': 1,
        'total_points': 4490,
        'lines': [{
            'point_count': 4490,
            'first_point': [19.91, 13.62],
            'last_point': [-22.44, 14.99],
            'points_sha256': sha2,
        }],
    }
    cp1_before = {
        'play_visible': True,
        'popup_visible': False,
        'play_pause_visible': True,
        'play_pause_icon': 'play_option',
        'input_text': '222(-y+sin(6x))',
        'input_editable': False,
        'timer_label': '00:54',
        'offset_label': ' ',
        'view_functions_visible': True,
        'view_functions_text': '',
        'view_btn_icon': 'view_recent_functions',
        'entity_count': 3,
        'entities': entities_3,
        'line_summary': cp1_line,
    }
    cp1_after = copy.deepcopy(cp1_before)
    cp1_after['view_btn_icon'] = 'view_all_functions'
    cp1_after['view_functions_text'] = 'cmdgz: dy/dx = 222(-y+sin(6x))\n'

    cp3 = {
        'play_visible': True,
        'popup_visible': False,
        'play_pause_visible': True,
        'play_pause_icon': 'play_option',
        'input_text': '(((cos((sin(x)/x))-x)/2.98)/-3.12)',
        'input_editable': False,
        'timer_label': '01:46',
        'offset_label': ' ',
        'view_functions_visible': True,
        'view_functions_text': 'Multivac: dy/dx = (((cos((sin(x)/x))-x)/2.98)/-3.12)\ncmdgz: dy/dx = 222(-y+sin(6x))\n',
        'view_btn_icon': 'view_all_functions',
        'entity_count': 1,
        'entities': entities_1,
        'line_summary': cp3_line,
    }
    cp4 = {
        'play_visible': True,
        'popup_visible': False,
        'team_label': '',
        'self_label': '',
        'visible_victory_slots': [],
        'timer_label': '01:45',
        'entity_count': 1,
        'line_summary': cp3_line,
    }
    return {
        'replay_lobby': {
            'display_server': 'X11',
            'lobby_visible': True,
            'entry_count': 1,
            'entries': [{
                'replay_name': rt.PINNED_REPLAY_UTC,
                'game_name': rt.PINNED_REPLAY_GAME_NAME,
                'mode_icons': {
                    'AxisModeButton': {'icon': 'axis_option_3', 'text': ''},
                    'FunctionModeButton': {'icon': 'dydx_option', 'text': ''},
                    'TurnModeButton': {'icon': 'turns_sequential', 'text': ''},
                    'TimeModeButton': {'icon': 'turn_2m', 'text': ''},
                },
                'play_replay_button_present': True,
                'play_replay_button_visible': True,
                'play_replay_button_icon': 'play_option',
            }],
        },
        'checkpoint_0': cp0,
        'checkpoint_1_before_vf': cp1_before,
        'checkpoint_1_after_vf': cp1_after,
        'pause_resume': {
            'icon_after_initial_resume': 'pause_option',
            'first_mmss': '02:00',
            'ticked_mmss': pause_mmss,
            'icon_when_paused': 'play_option',
            'timer_at_pause': pause_mmss,
            'timer_after_pause_window': pause_mmss,
            'pause_samples': [pause_mmss],
            'pause_frames': 96,
            'pause_window_ms': 1612,
            'timer_frozen_while_paused': True,
            'icon_after_second_resume': 'pause_option',
            'timer_after_resume': resume_mmss,
            'resume_advance_ms': 980,
            'timer_advanced_after_resume': True,
        },
        'checkpoint_3_turn2': cp3,
        'checkpoint_4_endgame': cp4,
        'after_rewind_cp0': copy.deepcopy(cp0),
    }


class ReplaySeedingTest(unittest.TestCase):
    def test_seeds_original_and_rebuilt_isolated_homes_readonly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snap = root / 'snapshot'
            snap.mkdir()
            payload = b'fake-gzip-replay-bytes'
            sha = hashlib.sha256(payload).hexdigest()
            src = snap / '1783012445'
            src.write_bytes(payload)

            for side, expected_app in (
                ('original', rt.ORIGINAL_APP_USERDATA),
                ('rebuilt', rt.REBUILT_APP_USERDATA),
            ):
                home = root / f'home-{side}'
                info = rt.seed_pinned_replay(
                    snapshot_dir=snap,
                    home=home,
                    side=side,
                    replay_name='1783012445',
                    expected_sha256=sha,
                )
                dst = Path(info['seeded_path'])
                self.assertTrue(dst.is_file())
                self.assertIn(expected_app, dst.parts)
                self.assertEqual(dst.read_bytes(), payload)
                self.assertEqual(info['sha256'], sha)
            # Source untouched.
            self.assertEqual(src.read_bytes(), payload)

    def test_rejects_invalid_name_missing_file_and_sha_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snap = root / 'snap'
            snap.mkdir()
            (snap / '1783012445').write_bytes(b'abc')

            with self.assertRaises(ValueError):
                rt.seed_pinned_replay(snapshot_dir=snap, home=root / 'h1', side='original', replay_name='../evil')
            with self.assertRaises(FileNotFoundError):
                rt.seed_pinned_replay(snapshot_dir=snap, home=root / 'h2', side='original', replay_name='9999999999', expected_sha256=None)
            with self.assertRaises(RuntimeError):
                rt.seed_pinned_replay(snapshot_dir=snap, home=root / 'h3', side='original', replay_name='1783012445', expected_sha256='0' * 64)


class ReplayValidationAndParityTest(unittest.TestCase):
    def test_valid_pair_passes_even_with_1s_pause_jitter(self):
        orig = make_valid_replay_side(pause_mmss='01:59', resume_mmss='01:58')
        rebuilt = make_valid_replay_side(pause_mmss='01:58', resume_mmss='01:57')
        res = rt.compare_replay_reports(orig, rebuilt)
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['divergence_count'], 0)
        self.assertEqual(res['orig_validation_errors'], [])
        self.assertEqual(res['rebuilt_validation_errors'], [])

    def test_rejects_empty_replay_lobby(self):
        rep = make_valid_replay_side()
        rep['replay_lobby']['entry_count'] = 0
        rep['replay_lobby']['entries'] = []
        errs = rt.validate_replay_side_report(rep, side='original')
        self.assertTrue(any('seeded replay row' in e for e in errs), errs)

    def test_rejects_pause_not_frozen_or_resume_not_advancing(self):
        rep = make_valid_replay_side()
        rep['pause_resume']['timer_frozen_while_paused'] = False
        errs = rt.validate_replay_side_report(rep, side='rebuilt')
        self.assertTrue(any('freeze while paused' in e for e in errs), errs)

        rep2 = make_valid_replay_side()
        rep2['pause_resume']['timer_advanced_after_resume'] = False
        errs2 = rt.validate_replay_side_report(rep2, side='rebuilt')
        self.assertTrue(any('advance after resume' in e for e in errs2), errs2)

    def test_detects_line2d_sha_view_functions_endgame_and_rewind_divergences(self):
        # Line2D points_sha256 divergence at CP 3
        orig = make_valid_replay_side()
        rebuilt = make_valid_replay_side()
        rebuilt['checkpoint_3_turn2']['line_summary']['lines'][0]['points_sha256'] = 'a' * 64
        res = rt.compare_replay_reports(orig, rebuilt)
        self.assertFalse(res['ok'])
        self.assertTrue(any('checkpoint_3_turn2.line_summary.lines[0].points_sha256' == d['field'] for d in res['divergences']))

        # ViewFunctionsLabel text divergence
        orig2 = make_valid_replay_side()
        rebuilt2 = make_valid_replay_side()
        rebuilt2['checkpoint_1_after_vf']['view_functions_text'] = 'WRONG'
        res2 = rt.compare_replay_reports(orig2, rebuilt2)
        self.assertFalse(res2['ok'])
        self.assertTrue(any('view_functions_text' in d['field'] for d in res2['divergences']))

        # EndGamePopUp wrongly shown in AppMode::Replay (catches un-gated EndingGame regression!)
        orig3 = make_valid_replay_side()
        rebuilt3 = make_valid_replay_side()
        rebuilt3['checkpoint_4_endgame']['popup_visible'] = True
        rebuilt3['checkpoint_4_endgame']['team_label'] = 'Team 2 Victory!'
        res3 = rt.compare_replay_reports(orig3, rebuilt3)
        self.assertFalse(res3['ok'])
        self.assertTrue(any('checkpoint_4_endgame.popup_visible' == d['field'] for d in res3['divergences']))
        self.assertTrue(any('EndGamePopUp must remain hidden' in e for e in res3['rebuilt_validation_errors']))

        # Rewind did not close EndGamePopUp
        rep4 = make_valid_replay_side()
        rep4['after_rewind_cp0']['popup_visible'] = True
        errs4 = rt.validate_replay_side_report(rep4, side='rebuilt')
        self.assertTrue(any('EndGamePopUp still visible after rewind' in e for e in errs4), errs4)


class ReplayCliAndSecurityGateTest(unittest.TestCase):
    def test_cli_rejects_dev_so_before_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev_so = make_fake_elf(Path(tmp) / 'libgw2_dev.so')
            nm_out = (
                '00000000001 T __cxa_thread_atexit_impl\n'
                '00000000002 T gdext_rust_init\n'
                '00000000003 T gw2_replay_event_count\n'
            )
            fake_proc = subprocess.CompletedProcess(['nm'], 0, stdout=nm_out, stderr='')
            with (
                mock.patch.object(pilot, 'verify_loopback_only_net', return_value=['lo']),
                mock.patch.object(
                    rt,
                    'verify_original_assets_at',
                    return_value=(pilot.ORIG_SO_SHA256, pilot.PCK_SHA256, Path('/o.so'), Path('/o.pck'), Path('/g')),
                ),
                mock.patch.object(pilot.subprocess, 'run', return_value=fake_proc),
                mock.patch.object(rt, 'stage_rebuilt_at', side_effect=AssertionError('must not stage dev .so')),
            ):
                rc = rt.main(['--reuse-so', str(dev_so)])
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
                    rt,
                    'verify_original_assets_at',
                    return_value=(pilot.ORIG_SO_SHA256, pilot.PCK_SHA256, Path('/o.so'), Path('/o.pck'), Path('/g')),
                ),
                mock.patch.object(pilot, 'sha256_file', return_value=pilot.ORIG_SO_SHA256),
                mock.patch.object(pilot.subprocess, 'run', return_value=fake_proc),
                mock.patch.object(rt, 'stage_rebuilt_at', side_effect=AssertionError('must not stage orig .so')),
            ):
                rc = rt.main(['--rebuilt-so', str(fake_orig)])
            self.assertNotEqual(rc, 0)

    def test_cli_rejects_non_loopback_network(self):
        with mock.patch.object(
            pilot, 'verify_loopback_only_net',
            side_effect=pilot.NetworkIsolationError('eth0 exposed'),
        ):
            rc = rt.main(['--no-build'])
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
                '00000000003 T gw2_parse_len\n'
            )
            fake_proc = subprocess.CompletedProcess(['nm'], 0, stdout=nm_out, stderr='')
            with (
                mock.patch.object(pilot, 'verify_loopback_only_net', return_value=['lo']),
                mock.patch.object(
                    rt,
                    'verify_original_assets_at',
                    return_value=(pilot.ORIG_SO_SHA256, pilot.PCK_SHA256, Path('/o.so'), Path('/o.pck'), Path('/g')),
                ),
                mock.patch.object(pilot.subprocess, 'run', return_value=fake_proc),
                mock.patch.object(rt, 'xvfb_display', side_effect=AssertionError('must not launch Xvfb on tampered --client')),
            ):
                rc = rt.main(['--client', str(cdir)])
            self.assertNotEqual(rc, 0)

    def test_cli_missing_line2d_writes_out_json_and_logs_validation_error_without_index_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_so = make_fake_elf(root / 'libgw2_player.so')
            out_json = root / 'replay_fail.json'
            orig_rep = make_valid_replay_side()
            rebuilt_rep = make_valid_replay_side()
            rebuilt_rep['checkpoint_1_after_vf']['line_summary'] = {
                'line_count': 0, 'total_points': 0, 'lines': [],
            }
            rebuilt_rep['checkpoint_3_turn2']['line_summary'] = {
                'line_count': 0, 'total_points': 0, 'lines': [],
            }
            orig_rep['replay_lobby']['entries'] = []
            orig_rep['replay_lobby']['entry_count'] = 0

            fake_seed = {
                'sha256': rt.PINNED_REPLAY_SHA256,
                'size_bytes': 1234,
                'seeded_path': str(root / '1783012445'),
            }
            orig_rt = {
                'actual_loaded_so_path': '/orig/libgraphwarrust.so',
                'actual_loaded_so_sha256': pilot.ORIG_SO_SHA256,
                'runtime_classdb_dev_diagnostics': False,
                'runtime_maps_verified': True,
            }
            rebuilt_rt = {
                'actual_loaded_so_path': str(fake_so),
                'actual_loaded_so_sha256': 'b' * 64,
                'runtime_classdb_dev_diagnostics': False,
                'runtime_maps_verified': True,
            }
            fake_identity = {
                'path': str(fake_so),
                'sha256': 'b' * 64,
            }
            fake_artifact_identity = {
                'rebuilt_so_path': str(fake_so),
                'rebuilt_so_source': 'reuse-so',
                'platform': 'linux.x86_64',
                'defined_exports': ['__cxa_thread_atexit_impl', 'gdext_rust_init'],
                'exports_verified': True,
            }

            @contextlib.contextmanager
            def fake_client_ctx():
                yield (root / 'client', fake_so)

            @contextlib.contextmanager
            def fake_display():
                yield ':99'

            buf = io.StringIO()
            with (
                mock.patch.object(pilot, 'verify_loopback_only_net', return_value=['lo']),
                mock.patch.object(
                    rt,
                    'verify_original_assets_at',
                    return_value=(pilot.ORIG_SO_SHA256, pilot.PCK_SHA256, Path('/o.so'), Path('/o.pck'), Path('/g')),
                ),
                mock.patch.object(
                    rt,
                    'resolve_client_and_identity',
                    return_value=(fake_client_ctx(), fake_identity, fake_artifact_identity),
                ),
                mock.patch.object(rt, 'xvfb_display', return_value=fake_display()),
                mock.patch.object(rt, 'stage_original_at', return_value=root / 'orig'),
                mock.patch.object(
                    rt,
                    '_run_side_replay_probe',
                    side_effect=[
                        (orig_rep, orig_rt, fake_seed),
                        (rebuilt_rep, rebuilt_rt, fake_seed),
                    ],
                ),
                contextlib.redirect_stdout(buf),
            ):
                rc = rt.main(['--reuse-so', str(fake_so), '--out-json', str(out_json)])

            self.assertEqual(rc, 1)
            stdout = buf.getvalue()
            self.assertIn('REBUILT_VALIDATION_ERROR', stdout)
            self.assertIn('ORIG_VALIDATION_ERROR', stdout)
            self.assertTrue(out_json.is_file())
            written = json.loads(out_json.read_text(encoding='utf-8'))
            self.assertFalse(written['ok'])
            self.assertTrue(written['parity']['rebuilt_validation_errors'])
            self.assertTrue(written['parity']['orig_validation_errors'])


if __name__ == '__main__':
    unittest.main()
