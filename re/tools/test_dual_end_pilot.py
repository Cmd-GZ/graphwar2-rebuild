#!/usr/bin/env python3
"""Unit and negative tests for `dual_end_pilot.py` and `dual_end_room_truth.py`."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import dual_end_pilot as pilot  # noqa: E402
import dual_end_room_truth as room_truth  # noqa: E402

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
    hdr[6] = 1  # EV_CURRENT
    struct.pack_into('<HH', hdr, 16, e_type, e_machine)
    path.write_bytes(bytes(hdr))
    return path


def make_sample_row(
    *,
    scenario: str = 'level7_exit_restart',
    rebuilt_sha: str = 'a' * 64,
    rebuilt_so_path: str = '.agent-work/target/release/libgw2_rebuild.so',
    rebuilt_so_source: str = 'cargo_player_build',
    strict_rebuilt_sha: bool = False,
    orig_raw: dict | None = None,
    rebuilt_raw: dict | None = None,
) -> dict:
    if orig_raw is None:
        orig_raw = {
            'initial_entities': [[220.0, 410.0], [1500.0, 200.0]],
            'submitted_expressions': ['20*x'],
            'raw_offset_label': ' + 350.393 ',
            'raw_timing': {
                'frames_to_popup': 65,
                'frames_to_campaign': 4,
                'ms_from_submit': 2942,
                'ms_to_campaign': 120,
            },
        }
    if rebuilt_raw is None:
        rebuilt_raw = {
            'initial_entities': [[310.0, 500.0], [1400.0, 650.0]],
            'submitted_expressions': ['-20*x'],
            'raw_offset_label': ' - 217.063 ',
            'raw_timing': {
                'frames_to_popup': 63,
                'frames_to_campaign': 3,
                'ms_from_submit': 2582,
                'ms_to_campaign': 95,
            },
        }
    stages = {
        'boot': {'play_visible': False},
        'campaign_open': {'campaign_visible': True},
        'level_start': {'entity_count': 2},
        'play_turns': {'turns_completed': 1},
        'endgame_popup': {'offset_label': '<finite_offset_format>', 'popup_visible': True},
        'render_popup': {'inner_crop_rgba_sha256': 'ed79' * 16},
        'return_timing': {'exit_mode': 'manual_exit', 'returned_to_campaign': True, 'timing_window_ok': True},
        'after_return': {'campaign_visible': True},
        'restart': {'play_visible': True},
    }
    return {
        'scenario': scenario,
        'comparison_mode': pilot.COMPARISON_MODE_SAME_POLICY,
        'input_parity': pilot.classify_input_parity(orig_raw, rebuilt_raw),
        'artifact_identity': {
            'rebuilt_so_path': rebuilt_so_path,
            'rebuilt_so_sha256': rebuilt_sha,
            'rebuilt_so_source': rebuilt_so_source,
            'platform': pilot.PLAYER_BUILD_PLATFORM,
            'defined_exports': sorted(pilot.EXPECTED_PLAYER_BUILD_EXPORTS),
            'exports_verified': True,
            'strict_rebuilt_sha': strict_rebuilt_sha,
        },
        'viewport': [1920, 1160],
        'renderer': 'opengl3',
        'orig_so_sha256': pilot.ORIG_SO_SHA256,
        'pck_sha256': pilot.PCK_SHA256,
        'rebuilt_so_sha256': rebuilt_sha,
        'config': {
            'save_init': 'level_6',
            'level': 'level_7',
            'next_level': 'level_8',
            'turns': 1,
            'mode': 'steep_miss',
            'exit_mode': 'manual_exit',
            'do_restart': True,
        },
        'original': copy.deepcopy(stages),
        'rebuilt': copy.deepcopy(stages),
        'raw_observations': {'orig': orig_raw, 'rebuilt': rebuilt_raw},
        'matched_count': 10,
        'divergence_count': 0,
        'matched_fields': ['boot.play_visible'],
        'divergences': [],
        'first_divergence': None,
    }


class PlayerBuildIdentityGateTest(unittest.TestCase):
    def test_accepts_valid_elf64_x86_64_player_build_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            so_path = make_fake_elf(Path(tmp) / 'libgw2_rebuild.so')
            nm_out = (
                '00000000004dc6d0 T __cxa_thread_atexit_impl@@GLIBC_2.18\n'
                '00000000004dc6e0 T gdext_rust_init\n'
            )
            fake_proc = subprocess.CompletedProcess(
                ['nm'], 0, stdout=nm_out, stderr=''
            )
            with mock.patch.object(pilot.subprocess, 'run', return_value=fake_proc):
                ident = pilot.verify_player_build_so(so_path)
            self.assertTrue(ident['exports_verified'])
            self.assertEqual(ident['platform'], pilot.PLAYER_BUILD_PLATFORM)
            self.assertEqual(
                ident['defined_exports'],
                ['__cxa_thread_atexit_impl', 'gdext_rust_init'],
            )
            self.assertEqual(ident['sha256'], hashlib.sha256(so_path.read_bytes()).hexdigest())

    def test_rejects_dev_build_with_all_eight_gw2_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            so_path = make_fake_elf(Path(tmp) / 'libgw2_dev_release.so')
            nm_lines = [
                '0000000000100000 T __cxa_thread_atexit_impl',
                '0000000000100010 T gdext_rust_init',
            ] + [f'00000000001000{i:02x} T {sym}' for i, sym in enumerate(DEV_GW2_EXPORTS)]
            fake_proc = subprocess.CompletedProcess(
                ['nm'], 0, stdout='\n'.join(nm_lines) + '\n', stderr=''
            )
            expected_sha = hashlib.sha256(so_path.read_bytes()).hexdigest()
            with mock.patch.object(pilot.subprocess, 'run', return_value=fake_proc):
                with self.assertRaises(pilot.PlayerBuildIdentityError) as ctx:
                    pilot.verify_player_build_so(so_path)
            msg = str(ctx.exception)
            self.assertIn(str(so_path.resolve()), msg)
            self.assertIn(expected_sha, msg)
            for sym in DEV_GW2_EXPORTS:
                self.assertIn(sym, msg)

    def test_rejects_each_single_leaked_gw2_export_and_unexpected_or_missing_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            so_path = make_fake_elf(Path(tmp) / 'libgw2_rebuild.so')
            for sym in DEV_GW2_EXPORTS:
                with self.subTest(leaked=sym):
                    nm_out = (
                        '00000000001 T __cxa_thread_atexit_impl\n'
                        '00000000002 T gdext_rust_init\n'
                        f'00000000003 T {sym}\n'
                    )
                    fake_proc = subprocess.CompletedProcess(['nm'], 0, stdout=nm_out, stderr='')
                    with mock.patch.object(pilot.subprocess, 'run', return_value=fake_proc):
                        with self.assertRaises(pilot.PlayerBuildIdentityError) as ctx:
                            pilot.verify_player_build_so(so_path)
                    self.assertIn(sym, str(ctx.exception))

            # Missing gdext_rust_init
            fake_missing = subprocess.CompletedProcess(
                ['nm'], 0, stdout='00000000001 T __cxa_thread_atexit_impl\n', stderr=''
            )
            with mock.patch.object(pilot.subprocess, 'run', return_value=fake_missing):
                with self.assertRaises(pilot.PlayerBuildIdentityError) as ctx:
                    pilot.verify_player_build_so(so_path)
            self.assertIn('gdext_rust_init', str(ctx.exception))

            # Unexpected extra symbol
            fake_extra = subprocess.CompletedProcess(
                ['nm'],
                0,
                stdout=(
                    '00000000001 T __cxa_thread_atexit_impl\n'
                    '00000000002 T gdext_rust_init\n'
                    '00000000003 T rogue_symbol\n'
                ),
                stderr='',
            )
            with mock.patch.object(pilot.subprocess, 'run', return_value=fake_extra):
                with self.assertRaises(pilot.PlayerBuildIdentityError) as ctx:
                    pilot.verify_player_build_so(so_path)
            self.assertIn('rogue_symbol', str(ctx.exception))

    def test_rejects_invalid_elf_headers(self):
        cases = [
            ('non_elf', dict(magic=b'MZ\x90\x00')),
            ('elf32', dict(ei_class=1)),
            ('big_endian', dict(ei_data=2)),
            ('et_exec', dict(e_type=2)),
            ('arm64', dict(e_machine=183)),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for name, kwargs in cases:
                with self.subTest(case=name):
                    bad = make_fake_elf(Path(tmp) / f'{name}.so', **kwargs)
                    with self.assertRaises(pilot.PlayerBuildIdentityError):
                        pilot.verify_player_build_so(bad)

    def test_real_original_linux_so_passes_identity_gate_when_present(self):
        orig_so = pilot.GAME_DIR / 'libgraphwarrust.so'
        if not orig_so.is_file():
            self.skipTest('reference original libgraphwarrust.so not present')
        ident = pilot.verify_player_build_so(orig_so)
        self.assertTrue(ident['exports_verified'])
        self.assertEqual(ident['sha256'], pilot.ORIG_SO_SHA256)
        self.assertEqual(ident['defined_exports'], ['__cxa_thread_atexit_impl', 'gdext_rust_init'])

    def test_cli_hard_fails_before_staging_on_dev_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev_so = make_fake_elf(Path(tmp) / 'libgw2_rebuild.so')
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
                rc_pilot = pilot.main(['--check', '--rebuilt-so', str(dev_so)])
                rc_room = room_truth.main(['--rebuilt-so', str(dev_so)])
                rc_room_client = room_truth.main(['--client', tmp])
            self.assertNotEqual(rc_pilot, 0)
            self.assertNotEqual(rc_room, 0)
            self.assertNotEqual(rc_room_client, 0)


class LoopbackIsolationGateTest(unittest.TestCase):
    def test_accepts_loopback_only(self):
        ifaces = pilot.verify_loopback_only_net(if_nameindex_fn=lambda: [(1, 'lo')])
        self.assertEqual(ifaces, ['lo'])

    def test_rejects_host_network_interfaces_with_unshare_hint(self):
        for fake_ifaces in (
            [(1, 'lo'), (2, 'eth0')],
            [(1, 'lo'), (2, 'wlan0'), (3, 'docker0')],
            [(2, 'eth0')],
            [],
        ):
            with self.subTest(ifaces=fake_ifaces):
                with self.assertRaises(pilot.NetworkIsolationError) as ctx:
                    pilot.verify_loopback_only_net(if_nameindex_fn=lambda f=fake_ifaces: f)
                msg = str(ctx.exception)
                self.assertIn('unshare --user --map-root-user --net', msg)
                self.assertIn('ip link set lo up', msg)


class FixedInputComparatorTest(unittest.TestCase):
    def test_rejects_gpt_counterexample_level7_exit_restart(self):
        # Exact GPT counterexample: 20*x vs -20*x, raw offsets +350.393 vs -217.063
        orig_raw = {
            'initial_entities': [[220.0, 410.0], [1500.0, 200.0]],
            'submitted_expressions': ['20*x'],
            'raw_offset_label': ' + 350.393 ',
            'raw_timing': {'frames_to_popup': 65, 'frames_to_campaign': 4, 'ms_from_submit': 2942, 'ms_to_campaign': 120},
        }
        rebuilt_raw = {
            'initial_entities': [[310.0, 500.0], [1400.0, 650.0]],
            'submitted_expressions': ['-20*x'],
            'raw_offset_label': ' - 217.063 ',
            'raw_timing': {'frames_to_popup': 63, 'frames_to_campaign': 3, 'ms_from_submit': 2582, 'ms_to_campaign': 95},
        }
        # Even when normalized flow stages match identically, fixed-input comparator MUST reject!
        res = pilot.verify_fixed_input_pair(orig_raw, rebuilt_raw)
        self.assertFalse(res['ok'])
        self.assertEqual(res['input_parity'], pilot.INPUT_PARITY_DIVERGENT)
        self.assertEqual(pilot.classify_input_parity(orig_raw, rebuilt_raw), pilot.INPUT_PARITY_DIVERGENT)
        joined = ' '.join(res['reasons'])
        self.assertIn('initial_entities differ', joined)
        self.assertIn('submitted_expressions differ', joined)
        self.assertIn('20*x', joined)
        self.assertIn('-20*x', joined)

        # Even if initial entities happened to match, differing expressions MUST still reject!
        rebuilt_same_pos = dict(rebuilt_raw, initial_entities=copy.deepcopy(orig_raw['initial_entities']))
        res_expr_only = pilot.verify_fixed_input_pair(orig_raw, rebuilt_same_pos)
        self.assertFalse(res_expr_only['ok'])
        self.assertEqual(len(res_expr_only['reasons']), 1)
        self.assertIn('submitted_expressions differ', res_expr_only['reasons'][0])

        with self.assertRaises(pilot.FixedInputMismatchError):
            pilot.verify_fixed_input_pair(orig_raw, rebuilt_raw, raise_on_mismatch=True)

    def test_rejects_gpt_counterexample_level0_hit_win_auto_restart(self):
        # Exact GPT counterexample: 0.5789273*x vs 0.5932412*x, raw offsets -1.136 vs -4.431
        orig_raw = {
            'initial_entities': [[245.5, 580.2], [1410.0, 210.4]],
            'submitted_expressions': ['0.5789273*x'],
            'raw_offset_label': ' - 1.136 ',
            'raw_timing': {'frames_to_popup': 142, 'frames_to_campaign': 299, 'ms_from_submit': 9133, 'ms_to_campaign': 5011},
        }
        rebuilt_raw = {
            'initial_entities': [[280.1, 612.8], [1395.3, 198.0]],
            'submitted_expressions': ['0.5932412*x'],
            'raw_offset_label': ' - 4.431 ',
            'raw_timing': {'frames_to_popup': 121, 'frames_to_campaign': 300, 'ms_from_submit': 7947, 'ms_to_campaign': 5008},
        }
        res = pilot.verify_fixed_input_pair(orig_raw, rebuilt_raw)
        self.assertFalse(res['ok'])
        self.assertEqual(res['input_parity'], pilot.INPUT_PARITY_DIVERGENT)
        joined = ' '.join(res['reasons'])
        self.assertIn('0.5789273*x', joined)
        self.assertIn('0.5932412*x', joined)

    def test_rejects_same_expression_when_initial_entities_differ(self):
        orig_raw = {
            'initial_entities': [[200.0, 300.0], [1500.0, 400.0]],
            'submitted_expressions': ['sqrt(x)'],
            'raw_offset_label': ' + NaN ',
        }
        rebuilt_raw = {
            'initial_entities': [[200.0, 305.0], [1500.0, 400.0]],
            'submitted_expressions': ['sqrt(x)'],
            'raw_offset_label': ' + NaN ',
        }
        res = pilot.verify_fixed_input_pair(orig_raw, rebuilt_raw)
        self.assertFalse(res['ok'])
        self.assertEqual(res['input_parity'], pilot.INPUT_PARITY_DIVERGENT)
        self.assertTrue(any('initial_entities differ' in r for r in res['reasons']))

    def test_accepts_identical_fixed_entities_and_expressions(self):
        raw = {
            'initial_entities': [
                {'entity_id': 71, 'pos_x': -4.0, 'pos_y': 2.0, 'radius': 0.4},
                {'entity_id': 74, 'pos_x': 4.0, 'pos_y': -1.0, 'radius': 0.4},
            ],
            'submitted_expressions': ['0.5*x'],
            'scripted_frames': [{'GameStateInfo': {'game_state': 'WaitingForFunctions'}}],
        }
        res = pilot.verify_fixed_input_pair(raw, copy.deepcopy(raw), raise_on_mismatch=True)
        self.assertTrue(res['ok'])
        self.assertEqual(res['input_parity'], pilot.INPUT_PARITY_IDENTICAL)
        self.assertEqual(res['reasons'], [])

    def test_rejects_missing_empty_or_nan_inputs_and_scripted_frame_diffs(self):
        self.assertFalse(
            pilot.verify_fixed_input_pair(
                {'initial_entities': [], 'submitted_expressions': ['0.5*x']},
                {'initial_entities': [], 'submitted_expressions': ['0.5*x']},
            )['ok']
        )
        self.assertFalse(
            pilot.verify_fixed_input_pair(
                {'initial_entities': [[float('nan'), 1.0]], 'submitted_expressions': ['0.5*x']},
                {'initial_entities': [[float('nan'), 1.0]], 'submitted_expressions': ['0.5*x']},
            )['ok']
        )
        self.assertFalse(
            pilot.verify_fixed_input_pair(
                {'initial_entities': [[1.0, 2.0]], 'submitted_expressions': []},
                {'initial_entities': [[1.0, 2.0]], 'submitted_expressions': []},
                require_expressions=True,
            )['ok']
        )
        # Victory cosmetics suite allows empty expressions when require_expressions=False,
        # but still rejects differing scripted_frames.
        self.assertTrue(
            pilot.verify_fixed_input_pair(
                {'initial_entities': [[1.0, 2.0]], 'submitted_expressions': [], 'scripted_frames': [{'a': 1}]},
                {'initial_entities': [[1.0, 2.0]], 'submitted_expressions': [], 'scripted_frames': [{'a': 1}]},
                require_expressions=False,
            )['ok']
        )
        self.assertFalse(
            pilot.verify_fixed_input_pair(
                {'initial_entities': [[1.0, 2.0]], 'submitted_expressions': [], 'scripted_frames': [{'a': 1}]},
                {'initial_entities': [[1.0, 2.0]], 'submitted_expressions': [], 'scripted_frames': [{'a': 2}]},
                require_expressions=False,
            )['ok']
        )


class RawVsNormalizedAndFixtureCheckTest(unittest.TestCase):
    def test_cross_directory_check_ignores_path_and_raw_obs_but_enforces_strict_sha(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / 'pilot_truth.jsonl'
            row_a = make_sample_row(
                rebuilt_sha='1' * 64,
                rebuilt_so_path='.agent-work/target/release/libgw2_rebuild.so',
                rebuilt_so_source='cargo_player_build',
            )
            fixture.write_text(pilot.dump_jsonl([row_a]), encoding='utf-8')

            # Different build directory, different sha256, different random raw_observations:
            # must PASS non-strict check while preserving verified artifact identity contract.
            row_b = make_sample_row(
                rebuilt_sha='2' * 64,
                rebuilt_so_path='libgw2_rebuild.so',
                rebuilt_so_source='explicit_rebuilt_so',
                orig_raw={
                    'initial_entities': [[101.0, 202.0], [1600.0, 150.0]],
                    'submitted_expressions': ['-20*x'],
                    'raw_offset_label': ' - 412.500 ',
                    'raw_timing': {'frames_to_popup': 70, 'frames_to_campaign': 5, 'ms_from_submit': 3001, 'ms_to_campaign': 130},
                },
                rebuilt_raw={
                    'initial_entities': [[199.0, 299.0], [1550.0, 180.0]],
                    'submitted_expressions': ['20*x'],
                    'raw_offset_label': ' + 188.250 ',
                    'raw_timing': {'frames_to_popup': 68, 'frames_to_campaign': 4, 'ms_from_submit': 2710, 'ms_to_campaign': 105},
                },
            )
            pilot.check_fixture([row_b], strict_rebuilt_sha=False, fixture_path=fixture)

            # With --strict-rebuilt-sha, sha256 mismatch MUST fail!
            with self.assertRaises(AssertionError) as ctx:
                pilot.check_fixture([row_b], strict_rebuilt_sha=True, fixture_path=fixture)
            self.assertIn('rebuilt_so_sha256 mismatch', str(ctx.exception))
            self.assertIn('1' * 64, str(ctx.exception))
            self.assertIn('2' * 64, str(ctx.exception))

            # With matching sha256 and different raw observations / build path, strict check PASSES.
            row_c = make_sample_row(
                rebuilt_sha='1' * 64,
                rebuilt_so_path='other_dir_lib.so',
                rebuilt_so_source='explicit_rebuilt_so',
                strict_rebuilt_sha=True,
                orig_raw=row_b['raw_observations']['orig'],
                rebuilt_raw=row_b['raw_observations']['rebuilt'],
            )
            pilot.check_fixture([row_c], strict_rebuilt_sha=True, fixture_path=fixture)

    def test_check_fixture_rejects_unverified_artifact_identity_or_empty_raw_observations(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / 'pilot_truth.jsonl'
            good = make_sample_row()
            fixture.write_text(pilot.dump_jsonl([good]), encoding='utf-8')

            bad_ai = copy.deepcopy(good)
            bad_ai['artifact_identity']['defined_exports'].append('gw2_parse_len')
            with self.assertRaises(AssertionError):
                pilot.check_fixture([bad_ai], strict_rebuilt_sha=False, fixture_path=fixture)

            bad_raw = copy.deepcopy(good)
            bad_raw['raw_observations']['orig']['submitted_expressions'] = []
            with self.assertRaises(AssertionError):
                pilot.check_fixture([bad_raw], strict_rebuilt_sha=False, fixture_path=fixture)

    def test_default_resolve_invokes_incremental_player_build_with_portable_toolchain(self):
        with tempfile.TemporaryDirectory() as tmp:
            target_dir = Path(tmp) / 'target'
            built_so = target_dir / 'release' / 'libgw2_rebuild.so'

            def fake_cargo(cmd, cwd, env, check):
                self.assertEqual(
                    cmd,
                    [
                        'cargo', 'build', '--frozen', '--release',
                        '-p', 'gw2-rebuild', '--lib',
                        '--no-default-features', '--features', 'player-build',
                    ],
                )
                self.assertEqual(env['CARGO_TARGET_DIR'], str(target_dir))
                built_so.parent.mkdir(parents=True, exist_ok=True)
                make_fake_elf(built_so)
                return subprocess.CompletedProcess(cmd, 0)

            with (
                mock.patch.dict('os.environ', {'CARGO_TARGET_DIR': str(target_dir)}, clear=False),
                mock.patch.object(pilot.subprocess, 'run', side_effect=fake_cargo) as run_mock,
            ):
                so_path, source = pilot.resolve_rebuilt_so(None, no_build=False)
            self.assertEqual(run_mock.call_count, 1)
            self.assertEqual(so_path, built_so.resolve())
            self.assertEqual(source, 'cargo_player_build')

            # With no_build=True, cargo is NOT invoked.
            with (
                mock.patch.dict('os.environ', {'CARGO_TARGET_DIR': str(target_dir)}, clear=False),
                mock.patch.object(pilot.subprocess, 'run', side_effect=AssertionError('must not build')) ,
            ):
                so_path2, source2 = pilot.resolve_rebuilt_so(None, no_build=True)
            self.assertEqual(so_path2, built_so.resolve())
            self.assertEqual(source2, 'reused_no_build')

    def test_cli_help_and_flag_validation(self):
        for tool in ('dual_end_pilot.py', 'dual_end_room_truth.py'):
            res = subprocess.run(
                [sys.executable, str(TOOLS_DIR / tool), '--help'],
                cwd=REPO_ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, f'{tool} --help failed: {res.stderr}')

        # Backwards-compatible flag names present in dual_end_pilot.py --help
        help_res = subprocess.run(
            [sys.executable, str(TOOLS_DIR / 'dual_end_pilot.py'), '--help'],
            cwd=REPO_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        for flag in (
            '--check',
            '--write',
            '--strict-rebuilt-sha',
            '--rebuilt-so',
            '--build',
            '--no-build',
            '--scenarios',
            '--keep-pngs',
            '--out',
        ):
            self.assertIn(flag, help_res.stdout)


if __name__ == '__main__':
    unittest.main()
