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
            'requested_library': rebuilt_so_path,
            'resolved_gdextension_library': '/staging/libgw2_rebuild.so',
            'actual_loaded_so_path': '/staging/libgw2_rebuild.so',
            'actual_loaded_so_sha256': rebuilt_sha,
            'runtime_maps_verified': True,
            'used_controlled_stage_copy': True,
            'runtime_classdb_dev_diagnostics': False,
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

    def test_mocked_original_identity_rejected_for_rebuild_but_accepted_for_abi(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_orig = make_fake_elf(Path(tmp) / 'libgraphwarrust.so')
            nm_out = (
                '00000000004dc6d0 T __cxa_thread_atexit_impl\n'
                '00000000004dc6e0 T gdext_rust_init\n'
            )
            fake_proc = subprocess.CompletedProcess(['nm'], 0, stdout=nm_out, stderr='')
            with (
                mock.patch.object(pilot, 'sha256_file', return_value=pilot.ORIG_SO_SHA256),
                mock.patch.object(pilot.subprocess, 'run', return_value=fake_proc),
            ):
                with self.assertRaises(pilot.PlayerBuildIdentityError) as ctx:
                    pilot.verify_player_build_so(fake_orig)
                self.assertIn(pilot.ORIG_SO_SHA256, str(ctx.exception))
                abi = pilot.verify_player_build_abi(fake_orig)
                self.assertTrue(abi['exports_verified'])
                self.assertEqual(abi['sha256'], pilot.ORIG_SO_SHA256)
                self.assertEqual(
                    abi['defined_exports'],
                    ['__cxa_thread_atexit_impl', 'gdext_rust_init'],
                )

            with (
                mock.patch.object(pilot, 'verify_loopback_only_net', return_value=['lo']),
                mock.patch.object(pilot, 'verify_original_assets', return_value=(pilot.ORIG_SO_SHA256, pilot.PCK_SHA256)),
                mock.patch.object(pilot, 'sha256_file', return_value=pilot.ORIG_SO_SHA256),
                mock.patch.object(pilot.subprocess, 'run', return_value=fake_proc),
                mock.patch.object(pilot, 'stage_rebuilt', side_effect=AssertionError('must not stage original .so')),
            ):
                self.assertNotEqual(pilot.main(['--check', '--rebuilt-so', str(fake_orig)]), 0)
                self.assertNotEqual(room_truth.main(['--rebuilt-so', str(fake_orig)]), 0)

    def test_original_linux_so_rejected_as_rebuilt_but_accepted_by_positive_abi_helper(self):
        orig_so = pilot.GAME_DIR / 'libgraphwarrust.so'
        if not orig_so.exists():
            self.skipTest("requires the original Linux library in .reference/game")
        with self.assertRaises(pilot.PlayerBuildIdentityError) as ctx:
            pilot.verify_player_build_so(orig_so)
        self.assertIn(pilot.ORIG_SO_SHA256, str(ctx.exception))
        ident = pilot.verify_player_build_abi(orig_so)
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


STOCK_PROJECT_GODOT = (
    'config_version=5\n\n'
    '[application]\n'
    'config/name="Graphwar II — Client Rebuild"\n'
    'run/main_scene="res://scenes/main.tscn"\n'
)


def make_stock_gdextension(linux_path: str = 'res://libgw2_rebuild.so', extra_lines: str = '') -> str:
    return (
        '[configuration]\n'
        'entry_symbol = "gdext_rust_init"\n'
        'compatibility_minimum = 4.1\n\n'
        '[libraries]\n'
        f'linux.debug.x86_64 = "{linux_path}"\n'
        f'linux.release.x86_64 = "{linux_path}"\n'
        'windows.debug.x86_64 = "res://gw2_rebuild.dll"\n'
        'windows.release.x86_64 = "res://gw2_rebuild.dll"\n'
        'macos.debug = "res://libgw2_rebuild.dylib"\n'
        'macos.release = "res://libgw2_rebuild.dylib"\n'
        'android.debug.arm64 = "res://android/arm64-v8a/libgw2_rebuild.so"\n'
        'android.release.arm64 = "res://android/arm64-v8a/libgw2_rebuild.so"\n'
        + extra_lines
    )


def make_fake_client_dir(
    root: Path,
    *,
    linux_path: str = 'res://libgw2_rebuild.so',
    extra_gdext_lines: str = '',
    with_extension_list: bool = True,
) -> tuple[Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    (root / 'project.godot').write_text(STOCK_PROJECT_GODOT, encoding='utf-8')
    (root / 'gw2rebuild.gdextension').write_text(
        make_stock_gdextension(linux_path=linux_path, extra_lines=extra_gdext_lines),
        encoding='utf-8',
    )
    so_path = make_fake_elf(root / 'libgw2_rebuild.so')
    if with_extension_list:
        godot_dir = root / '.godot'
        godot_dir.mkdir(exist_ok=True)
        (godot_dir / 'extension_list.cfg').write_text(
            'res://gw2rebuild.gdextension\n', encoding='utf-8'
        )
    return root, so_path


class ClientGdextensionBindingTest(unittest.TestCase):
    def _mock_nm_by_filename(self, dev_names: set[str]):
        def _fake_run(cmd, **kwargs):
            target = Path(cmd[-1]).name
            lines = [
                '00000000001 T __cxa_thread_atexit_impl',
                '00000000002 T gdext_rust_init',
            ]
            if target in dev_names:
                lines.extend(
                    f'0000000000{i + 3:x} T {sym}' for i, sym in enumerate(DEV_GW2_EXPORTS)
                )
            return subprocess.CompletedProcess(cmd, 0, stdout='\n'.join(lines) + '\n', stderr='')

        return _fake_run

    def test_accepts_clean_stock_client_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            client_dir, so_path = make_fake_client_dir(Path(tmp) / 'client')
            with mock.patch.object(
                pilot.subprocess, 'run', side_effect=self._mock_nm_by_filename(set())
            ):
                binding = pilot.verify_client_gdextension_binding(client_dir)
            self.assertEqual(binding['requested_library'], 'res://libgw2_rebuild.so')
            self.assertEqual(binding['resolved_library'], so_path.resolve())
            self.assertTrue(binding['identity']['exports_verified'])
            self.assertEqual(
                binding['linux_library_keys'],
                ['linux.debug.x86_64', 'linux.release.x86_64'],
            )

    def test_rejects_custom_gdextension_mapping_to_dev_so_with_untouched_player_so(self):
        # Exact check_client_binding.py bypass scenario: valid libgw2_rebuild.so remains in
        # place while gw2rebuild.gdextension maps Linux x86-64 to res://local_dev.so!
        with tempfile.TemporaryDirectory() as tmp:
            client_dir, _player_so = make_fake_client_dir(
                Path(tmp) / 'client', linux_path='res://local_dev.so'
            )
            make_fake_elf(client_dir / 'local_dev.so')
            with (
                mock.patch.object(pilot, 'verify_loopback_only_net', return_value=['lo']),
                mock.patch.object(
                    pilot, 'verify_original_assets',
                    return_value=(pilot.ORIG_SO_SHA256, pilot.PCK_SHA256),
                ),
                mock.patch.object(
                    pilot.subprocess, 'run',
                    side_effect=self._mock_nm_by_filename({'local_dev.so'}),
                ),
                mock.patch.object(
                    room_truth, 'pair',
                    side_effect=AssertionError('must reject dev-mapped --client before launching Godot'),
                ),
            ):
                with self.assertRaises(pilot.PlayerBuildIdentityError) as ctx:
                    pilot.verify_client_gdextension_binding(client_dir)
                self.assertIn('local_dev.so', str(ctx.exception))
                self.assertIn('gw2_parse_len', str(ctx.exception))
                rc = room_truth.main(['--client', str(client_dir)])
            self.assertNotEqual(rc, 0)

    def test_rejects_mixed_override_tags_extra_gdext_symlinks_and_bad_configs(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            # 1. Mixed debug vs release mapping
            c1, _ = make_fake_client_dir(base / 'c1')
            make_fake_elf(c1 / 'alt_player.so')
            (c1 / 'gw2rebuild.gdextension').write_text(
                '[configuration]\nentry_symbol = "gdext_rust_init"\n\n'
                '[libraries]\n'
                'linux.debug.x86_64 = "res://alt_player.so"\n'
                'linux.release.x86_64 = "res://libgw2_rebuild.so"\n',
                encoding='utf-8',
            )
            with mock.patch.object(pilot.subprocess, 'run', side_effect=self._mock_nm_by_filename(set())):
                with self.assertRaises(pilot.PlayerBuildIdentityError):
                    pilot.verify_client_gdextension_binding(c1)

            # 2. Extra Linux-matching override keys (editor, linuxbsd, x86_64, debug)
            for tag in ('linux.editor.x86_64', 'linuxbsd.debug.x86_64', 'x86_64', 'debug'):
                with self.subTest(override_tag=tag):
                    c_ov, _ = make_fake_client_dir(
                        base / f'ov_{tag.replace(".", "_")}',
                        extra_gdext_lines=f'{tag} = "res://local_dev.so"\n',
                    )
                    make_fake_elf(c_ov / 'local_dev.so')
                    with mock.patch.object(
                        pilot.subprocess, 'run', side_effect=self._mock_nm_by_filename({'local_dev.so'})
                    ):
                        with self.assertRaises(pilot.PlayerBuildIdentityError):
                            pilot.verify_client_gdextension_binding(c_ov)

            # 3. Extra .gdextension file in root or subdir
            for extra_rel in ('extra.gdextension', 'sub/override.gdextension'):
                with self.subTest(extra_gdext=extra_rel):
                    c_ex, _ = make_fake_client_dir(base / f'ex_{extra_rel.replace("/", "_")}')
                    extra_p = c_ex / extra_rel
                    extra_p.parent.mkdir(parents=True, exist_ok=True)
                    extra_p.write_text(make_stock_gdextension(), encoding='utf-8')
                    with self.assertRaises(pilot.PlayerBuildIdentityError):
                        pilot.verify_client_gdextension_binding(c_ex)

            # 4. Symlinked gw2rebuild.gdextension, project.godot, or extension_list.cfg
            c_sym, _ = make_fake_client_dir(base / 'c_sym')
            real_ext = base / 'external.gdextension'
            real_ext.write_text(make_stock_gdextension(), encoding='utf-8')
            (c_sym / 'gw2rebuild.gdextension').unlink()
            (c_sym / 'gw2rebuild.gdextension').symlink_to(real_ext)
            with self.assertRaises(pilot.PlayerBuildIdentityError):
                pilot.verify_client_gdextension_binding(c_sym)

            c_sym_proj, _ = make_fake_client_dir(base / 'c_sym_proj')
            real_proj = base / 'external_project.godot'
            real_proj.write_text(STOCK_PROJECT_GODOT, encoding='utf-8')
            (c_sym_proj / 'project.godot').unlink()
            (c_sym_proj / 'project.godot').symlink_to(real_proj)
            with self.assertRaises(pilot.PlayerBuildIdentityError):
                pilot.verify_client_gdextension_binding(c_sym_proj)

            c_ext_list, _ = make_fake_client_dir(base / 'c_ext_list')
            (c_ext_list / '.godot' / 'extension_list.cfg').write_text(
                'res://gw2rebuild.gdextension\nres://other.gdextension\n',
                encoding='utf-8',
            )
            with self.assertRaises(pilot.PlayerBuildIdentityError):
                pilot.verify_client_gdextension_binding(c_ext_list)

            # 5. Path traversal, absolute path, Linux [dependencies], duplicate keys
            c_trav, _ = make_fake_client_dir(base / 'c_trav', linux_path='res://../libgw2_rebuild.so')
            with self.assertRaises(pilot.PlayerBuildIdentityError):
                pilot.verify_client_gdextension_binding(c_trav)

            c_deps, _ = make_fake_client_dir(
                base / 'c_deps',
                extra_gdext_lines='\n[dependencies]\nlinux.debug.x86_64 = {"res://extra.so": ""}\n',
            )
            with self.assertRaises(pilot.PlayerBuildIdentityError):
                pilot.verify_client_gdextension_binding(c_deps)

            # 6. Original binary SHA mapped inside --client
            c_orig, _ = make_fake_client_dir(base / 'c_orig')
            with (
                mock.patch.object(pilot, 'sha256_file', return_value=pilot.ORIG_SO_SHA256),
                mock.patch.object(pilot.subprocess, 'run', side_effect=self._mock_nm_by_filename(set())),
            ):
                with self.assertRaises(pilot.PlayerBuildIdentityError):
                    pilot.verify_client_gdextension_binding(c_orig)

    def test_runtime_library_probe_accepts_clean_and_rejects_dev_or_extra_mappings(self):
        with tempfile.TemporaryDirectory() as tmp:
            client_dir = Path(tmp) / 'client'
            client_dir.mkdir()
            player_so = make_fake_elf(client_dir / 'libgw2_rebuild.so')
            player_sha = pilot.sha256_file(player_so)
            extra_dev_so = make_fake_elf(Path(tmp) / 'external_dev.so')

            clean_probe = {
                'has_graphwar_root_node': True,
                'has_dev_diagnostics': False,
                'maps_readable': True,
                'mapped_exec_paths': [str(player_so.resolve())],
            }
            res = pilot.verify_runtime_library_probe(
                clean_probe,
                side='rebuilt',
                expected_so=player_so,
                expected_sha256=player_sha,
                project_dir=client_dir,
            )
            self.assertEqual(res['actual_loaded_so_path'], str(player_so.resolve()))
            self.assertEqual(res['actual_loaded_so_sha256'], player_sha)
            self.assertFalse(res['runtime_classdb_dev_diagnostics'])
            self.assertTrue(res['runtime_maps_verified'])

            # Reject dev diagnostics method in ClassDB
            with self.assertRaises(pilot.PlayerBuildIdentityError):
                pilot.verify_runtime_library_probe(
                    dict(clean_probe, has_dev_diagnostics=True),
                    side='rebuilt',
                    expected_so=player_so,
                    expected_sha256=player_sha,
                    project_dir=client_dir,
                )

            # Reject unreadable /proc/self/maps
            with self.assertRaises(pilot.PlayerBuildIdentityError):
                pilot.verify_runtime_library_probe(
                    dict(clean_probe, maps_readable=False),
                    side='rebuilt',
                    expected_so=player_so,
                    expected_sha256=player_sha,
                    project_dir=client_dir,
                )

            # Reject missing expected library from /proc/self/maps
            with self.assertRaises(pilot.PlayerBuildIdentityError):
                pilot.verify_runtime_library_probe(
                    dict(clean_probe, mapped_exec_paths=[]),
                    side='rebuilt',
                    expected_so=player_so,
                    expected_sha256=player_sha,
                    project_dir=client_dir,
                )

            # Reject extra library mapped inside project dir
            local_dev = make_fake_elf(client_dir / 'local_dev.so')
            with self.assertRaises(pilot.PlayerBuildIdentityError):
                pilot.verify_runtime_library_probe(
                    dict(clean_probe, mapped_exec_paths=[str(player_so.resolve()), str(local_dev.resolve())]),
                    side='rebuilt',
                    expected_so=player_so,
                    expected_sha256=player_sha,
                    project_dir=client_dir,
                )

            # Reject external mapped library exporting gw2_*
            with mock.patch.object(
                pilot.subprocess, 'run', side_effect=self._mock_nm_by_filename({'external_dev.so'})
            ):
                with self.assertRaises(pilot.PlayerBuildIdentityError):
                    pilot.verify_runtime_library_probe(
                        dict(clean_probe, mapped_exec_paths=[str(player_so.resolve()), str(extra_dev_so.resolve())]),
                        side='rebuilt',
                        expected_so=player_so,
                        expected_sha256=player_sha,
                        project_dir=client_dir,
                    )

            # Reject SHA mismatch
            with self.assertRaises(pilot.PlayerBuildIdentityError):
                pilot.verify_runtime_library_probe(
                    clean_probe,
                    side='rebuilt',
                    expected_so=player_so,
                    expected_sha256='0' * 64,
                    project_dir=client_dir,
                )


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

    def test_rejects_partial_entities_non_numeric_bool_coords_blank_formula_empty_frames_and_bad_requests(self):
        base = {
            'initial_entities': [
                {'entity_id': 71, 'pos_x': -4.0, 'pos_y': 2.0, 'radius': 0.4},
            ],
            'submitted_expressions': ['0.5*x'],
            'scripted_frames': [{'GameStateInfo': {'game_state': 'EndingGame'}}],
        }
        self.assertTrue(pilot.verify_fixed_input_pair(base, copy.deepcopy(base))['ok'])

        negative_patches = [
            ('only-id', {'initial_entities': [{'entity_id': 71}]}),
            ('string-x-missing-radius', {'initial_entities': [{'entity_id': 71, 'pos_x': 'missing', 'pos_y': 2.0}]}),
            ('string-x-with-radius', {'initial_entities': [{'entity_id': 71, 'pos_x': 'missing', 'pos_y': 2.0, 'radius': 0.4}]}),
            ('bool-entity-id', {'initial_entities': [{'entity_id': True, 'pos_x': -4.0, 'pos_y': 2.0, 'radius': 0.4}]}),
            ('bool-pos-x', {'initial_entities': [{'entity_id': 71, 'pos_x': False, 'pos_y': 2.0, 'radius': 0.4}]}),
            ('bool-pair-coord', {'initial_entities': [[True, 2.0]]}),
            ('string-pair-coord', {'initial_entities': [['1.0', 2.0]]}),
            ('inf-coord', {'initial_entities': [{'entity_id': 71, 'pos_x': float('inf'), 'pos_y': 2.0, 'radius': 0.4}]}),
            ('zero-radius', {'initial_entities': [{'entity_id': 71, 'pos_x': -4.0, 'pos_y': 2.0, 'radius': 0.0}]}),
            ('negative-radius', {'initial_entities': [{'entity_id': 71, 'pos_x': -4.0, 'pos_y': 2.0, 'radius': -0.4}]}),
            ('blank-formula', {'submitted_expressions': ['']}),
            ('whitespace-formula', {'submitted_expressions': ['   ']}),
            ('empty-frames', {'scripted_frames': []}),
            ('empty-frame-dict', {'scripted_frames': [{}]}),
            ('non-dict-frame', {'scripted_frames': ['GameStateInfo']}),
        ]
        for label, patch in negative_patches:
            with self.subTest(case=label):
                sample = dict(base, **patch)
                res = pilot.verify_fixed_input_pair(sample, copy.deepcopy(sample))
                self.assertFalse(res['ok'], f'{label} must be rejected')
                self.assertEqual(res['input_parity'], pilot.INPUT_PARITY_DIVERGENT)

        # Even with require_expressions=False (cosmetics suite), [""] is rejected while [] is allowed.
        blank_cosmetic = dict(base, submitted_expressions=[''])
        self.assertFalse(
            pilot.verify_fixed_input_pair(
                blank_cosmetic, copy.deepcopy(blank_cosmetic), require_expressions=False
            )['ok']
        )
        empty_cosmetic = dict(base, submitted_expressions=[])
        self.assertTrue(
            pilot.verify_fixed_input_pair(
                empty_cosmetic, copy.deepcopy(empty_cosmetic),
                require_expressions=False, require_scripted_frames=True, require_room_entities=True,
            )['ok']
        )

        # require_scripted_frames=True rejects omitted scripted_frames; default allows omitting for non-room flows.
        no_frames = {
            'initial_entities': [[1.0, 2.0], [3.0, 4.0]],
            'submitted_expressions': ['0.5*x'],
        }
        self.assertTrue(pilot.verify_fixed_input_pair(no_frames, copy.deepcopy(no_frames))['ok'])
        self.assertFalse(
            pilot.verify_fixed_input_pair(
                no_frames, copy.deepcopy(no_frames), require_scripted_frames=True
            )['ok']
        )

        # Outbound update + fire requests validation
        valid_reqs = [
            {'FunctionUpdateRequest': {'player_id': 70, 'function': '0.5*x'}},
            {'FunctionFireRequest': {'player_id': 70}},
        ]
        with_reqs = dict(base, outbound_requests=valid_reqs)
        self.assertTrue(
            pilot.verify_fixed_input_pair(
                with_reqs, copy.deepcopy(with_reqs),
                require_expressions=True, require_scripted_frames=True,
                require_room_entities=True, require_outbound_requests=True,
            )['ok']
        )
        for bad_label, bad_reqs in (
            ('empty-reqs', []),
            ('missing-fire', [{'FunctionUpdateRequest': {'player_id': 70, 'function': '0.5*x'}}]),
            ('missing-update', [{'FunctionFireRequest': {'player_id': 70}}]),
            ('blank-update-fn', [{'FunctionUpdateRequest': {'player_id': 70, 'function': ' '}}, {'FunctionFireRequest': {'player_id': 70}}]),
            ('wrong-formula', [{'FunctionUpdateRequest': {'player_id': 70, 'function': 'x'}}, {'FunctionFireRequest': {'player_id': 70}}]),
        ):
            with self.subTest(outbound_case=bad_label):
                sample = dict(base, outbound_requests=bad_reqs)
                self.assertFalse(
                    pilot.verify_fixed_input_pair(
                        sample, copy.deepcopy(sample),
                        require_expressions=True, require_outbound_requests=True,
                    )['ok']
                )


class RawVsNormalizedAndFixtureCheckTest(unittest.TestCase):
    def test_portable_dump_preserves_raw_inputs_and_checks_paths_before_rewriting(self):
        row = make_sample_row()
        saved = json.loads(pilot.dump_fixture([row]))
        identity = saved['artifact_identity']
        self.assertEqual(identity['requested_library'], 'libgw2_rebuild.so')
        self.assertEqual(identity['actual_loaded_so_path'], 'res://libgw2_rebuild.so')
        self.assertEqual(saved['raw_observations'], row['raw_observations'])
        self.assertEqual(row['artifact_identity']['actual_loaded_so_path'], '/staging/libgw2_rebuild.so')
        self.assertEqual(pilot.dump_fixture([saved]), pilot.dump_fixture([row]))
        row['artifact_identity']['actual_loaded_so_path'] = '/other/libgw2_rebuild.so'
        with self.assertRaises(AssertionError):
            pilot.dump_fixture([row])

    def test_missing_or_contradictory_runtime_evidence_never_passes_either_side(self):
        good = make_sample_row()
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / 'pilot.jsonl'
            for key, invalid in (
                ('runtime_maps_verified', False), ('actual_loaded_so_sha256', None),
                ('actual_loaded_so_path', 'local_dev.so'), ('runtime_classdb_dev_diagnostics', None),
                ('used_controlled_stage_copy', False), ('resolved_gdextension_library', None),
                ('requested_library', 'different.so'),
            ):
                bad = copy.deepcopy(good)
                if invalid is None:
                    del bad['artifact_identity'][key]
                else:
                    bad['artifact_identity'][key] = invalid
                for side, exp, got in [('fixture', bad, good), ('live', good, bad)]:
                    with self.subTest(key=key, side=side):
                        fixture.write_text(pilot.dump_jsonl([exp]), encoding='utf-8')
                        with self.assertRaisesRegex(AssertionError, 'runtime library evidence'):
                            pilot.check_fixture([got], strict_rebuilt_sha=True, fixture_path=fixture)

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

    def test_check_fixture_bidirectional_validation_rejects_expected_and_live_contract_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / 'pilot_truth.jsonl'
            good = make_sample_row(rebuilt_sha='b' * 64)

            # 1. Missing raw_observations in expected fixture MUST be rejected (both strict & non-strict)
            exp_no_raw = copy.deepcopy(good)
            exp_no_raw.pop('raw_observations')
            fixture.write_text(pilot.dump_jsonl([exp_no_raw]), encoding='utf-8')
            for strict in (False, True):
                with self.assertRaises(AssertionError):
                    pilot.check_fixture([copy.deepcopy(good)], strict_rebuilt_sha=strict, fixture_path=fixture)

            # 2. Missing raw_observations in live row MUST be rejected
            fixture.write_text(pilot.dump_jsonl([good]), encoding='utf-8')
            got_no_raw = copy.deepcopy(good)
            got_no_raw.pop('raw_observations')
            with self.assertRaises(AssertionError):
                pilot.check_fixture([got_no_raw], strict_rebuilt_sha=True, fixture_path=fixture)

            # 3. Changing ONLY nested artifact_identity.rebuilt_so_sha256 in expected fixture MUST be rejected
            exp_bad_nested = copy.deepcopy(good)
            exp_bad_nested['artifact_identity']['rebuilt_so_sha256'] = '0' * 64
            fixture.write_text(pilot.dump_jsonl([exp_bad_nested]), encoding='utf-8')
            for strict in (False, True):
                with self.assertRaises(AssertionError):
                    pilot.check_fixture([copy.deepcopy(good)], strict_rebuilt_sha=strict, fixture_path=fixture)

            # 4. Changing top-level rebuilt_so_sha256 in expected fixture (even with nested matching) rejected in strict mode
            exp_bad_top = copy.deepcopy(good)
            exp_bad_top['rebuilt_so_sha256'] = '0' * 64
            exp_bad_top['artifact_identity']['rebuilt_so_sha256'] = '0' * 64
            fixture.write_text(pilot.dump_jsonl([exp_bad_top]), encoding='utf-8')
            with self.assertRaises(AssertionError):
                pilot.check_fixture([copy.deepcopy(good)], strict_rebuilt_sha=True, fixture_path=fixture)

            # 5. ORIG_SO_SHA256 used as rebuilt_so_sha256 in expected or live row MUST be rejected
            exp_orig_sha = copy.deepcopy(good)
            exp_orig_sha['rebuilt_so_sha256'] = pilot.ORIG_SO_SHA256
            exp_orig_sha['artifact_identity']['rebuilt_so_sha256'] = pilot.ORIG_SO_SHA256
            fixture.write_text(pilot.dump_jsonl([exp_orig_sha]), encoding='utf-8')
            with self.assertRaises(AssertionError):
                pilot.check_fixture([copy.deepcopy(good)], strict_rebuilt_sha=False, fixture_path=fixture)
            fixture.write_text(pilot.dump_jsonl([good]), encoding='utf-8')
            with self.assertRaises(AssertionError):
                pilot.check_fixture([exp_orig_sha], strict_rebuilt_sha=False, fixture_path=fixture)

            # 6. Tampered input_parity or comparison_mode on expected fixture MUST be rejected
            exp_bad_parity = copy.deepcopy(good)
            exp_bad_parity['input_parity'] = pilot.INPUT_PARITY_IDENTICAL
            fixture.write_text(pilot.dump_jsonl([exp_bad_parity]), encoding='utf-8')
            with self.assertRaises(AssertionError):
                pilot.check_fixture([copy.deepcopy(good)], strict_rebuilt_sha=False, fixture_path=fixture)

            exp_bad_mode = copy.deepcopy(good)
            exp_bad_mode['comparison_mode'] = 'fixed_input_room'
            fixture.write_text(pilot.dump_jsonl([exp_bad_mode]), encoding='utf-8')
            with self.assertRaises(AssertionError):
                pilot.check_fixture([copy.deepcopy(good)], strict_rebuilt_sha=False, fixture_path=fixture)

            # 7. Legacy fixture (missing comparison_mode/raw_observations) rejected by default,
            # accepted only with explicit allow_legacy_fixture=True
            legacy_exp = copy.deepcopy(good)
            for k in ('comparison_mode', 'input_parity', 'artifact_identity', 'raw_observations'):
                legacy_exp.pop(k, None)
            fixture.write_text(pilot.dump_jsonl([legacy_exp]), encoding='utf-8')
            with self.assertRaises(AssertionError):
                pilot.check_fixture([copy.deepcopy(good)], strict_rebuilt_sha=False, fixture_path=fixture)
            pilot.check_fixture(
                [copy.deepcopy(good)],
                strict_rebuilt_sha=False,
                fixture_path=fixture,
                allow_legacy_fixture=True,
            )

            # 8. Reject a mismatched loaded SHA or positive dev diagnostics flag.
            fixture.write_text(pilot.dump_jsonl([good]), encoding='utf-8')
            bad_loaded = copy.deepcopy(good)
            bad_loaded['artifact_identity']['actual_loaded_so_sha256'] = 'f' * 64
            with self.assertRaises(AssertionError):
                pilot.check_fixture([bad_loaded], strict_rebuilt_sha=False, fixture_path=fixture)

            bad_diag = copy.deepcopy(good)
            bad_diag['artifact_identity']['runtime_classdb_dev_diagnostics'] = True
            with self.assertRaises(AssertionError):
                pilot.check_fixture([bad_diag], strict_rebuilt_sha=False, fixture_path=fixture)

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
            '--allow-legacy-fixture',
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
