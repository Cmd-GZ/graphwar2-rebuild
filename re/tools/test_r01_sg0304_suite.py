#!/usr/bin/env python3
"""Unit and negative/tamper test suite for R01, SG-03, and SG-04 verifiers.

Safe under `python -O -B`: zero bare `assert` statements; uses explicit unittest
assertions and VerifyError checks throughout. Strictly offline & loopback-only.
"""
from __future__ import annotations

import ast
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest

import r01_sg0304_broker_live as broker_live
import r01_sg0304_crash_live as crash_live
import r01_sg0304_harness as harness
import r01_sg0304_signal_live as signal_live

TOOLS_DIR = Path(__file__).resolve().parent
SUITE_FILES = (
    "r01_sg0304_harness.py",
    "r01_sg0304_broker_live.py",
    "r01_sg0304_signal_live.py",
    "r01_sg0304_crash_live.py",
    "test_r01_sg0304_suite.py",
)


class HygieneAndSafetyTests(unittest.TestCase):
    def test_zero_asserts_and_zero_scratch_paths(self) -> None:
        forbidden = ".agent-" + "work"
        for name in SUITE_FILES:
            path = TOOLS_DIR / name
            src = path.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(path))
            for node in ast.walk(tree):
                self.assertNotIsInstance(
                    node,
                    ast.Assert,
                    f"forbidden ast.Assert in {name}:{getattr(node, 'lineno', '?')} (unsafe under -O)",
                )
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn(
                        forbidden,
                        node.value,
                        f"forbidden scratch path in {name}:{getattr(node, 'lineno', '?')}",
                    )

    def test_loopback_interface_guard_rejects_non_loopback(self) -> None:
        harness.check_loopback_interfaces([(1, "lo")])
        for bad in (
            [],
            [(1, "lo"), (2, "eth0")],
            [(1, "wlan0")],
            [(1, "lo"), (2, "docker0")],
        ):
            with self.assertRaises(harness.VerifyError):
                harness.check_loopback_interfaces(bad)

    def test_inspect_rebuilt_so_rejects_invalid_binaries(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gw2-so-neg-") as tmp:
            root = Path(tmp)
            with self.assertRaises(harness.VerifyError):
                harness.inspect_rebuilt_so(root / "missing.so")
            non_elf = root / "not_elf.so"
            non_elf.write_bytes(b"NOT_AN_ELF_FILE" * 8)
            with self.assertRaises(harness.VerifyError):
                harness.inspect_rebuilt_so(non_elf)
            # Valid ELF64 LE header but wrong e_machine (AArch64=183 instead of x86_64=62)
            arm_elf = root / "arm64.so"
            hdr = bytearray(64)
            hdr[0:4] = b"\x7fELF"
            hdr[4] = 2
            hdr[5] = 1
            hdr[16:18] = (3).to_bytes(2, "little")
            hdr[18:20] = (183).to_bytes(2, "little")
            arm_elf.write_bytes(bytes(hdr))
            with self.assertRaises(harness.VerifyError):
                harness.inspect_rebuilt_so(arm_elf)


class R01StaticAndContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ref = harness.find_reference_dir()

    def test_static_reachability_positive(self) -> None:
        summary = broker_live.check_static_reachability(self.ref)
        self.assertEqual(summary["windows_provider_accepted_tags"], {"GameInfo": 0x3E, "GameRemoved": 0x40})
        self.assertEqual(summary["windows_provider_consumed_tags"], {"GameHeartbeat": 0x3F})
        self.assertEqual(summary["windows_provider_dropped_other_variants"], 71)
        self.assertFalse(summary["windows_request_send_filters_tag"])
        self.assertEqual(summary["remote_production_broker_reachability"], "未知")

    def test_static_reachability_rejects_in_memory_tampers(self) -> None:
        # 6 Windows PE tampers + 1 Linux ELF tamper (in-memory overlays only)
        win_tampers = [
            ("heartbeat_tag", {0x19EC8D: b"\x48\x83\xf9\x3e"}),  # cmp rcx, 0x3e instead of 0x3f
            ("default_branch", {0x19EC9B: b"\x0f\x84"}),  # je instead of jne
            ("heartbeat_fallthrough", {0x19ED6C: b"\x90\x90\x90\x90\x90"}),
            ("dead_provider_tag", {0xF8C7E: b"\x48\x83\xc0\x3f"}),  # add rax, 0x3f instead of 0x40
            ("send_event_nop", {0xF9146: b"\x90\x90\x90\x90\x90"}),
            ("send_unicast_nop", {0x1ABD56: b"\x90\x90\x90\x90\x90"}),
        ]
        for label, patch in win_tampers:
            with self.subTest(tamper=label):
                with self.assertRaises(harness.VerifyError):
                    broker_live.check_static_reachability(self.ref, win_override=patch)

        with self.assertRaises(harness.VerifyError):
            broker_live.check_static_reachability(self.ref, lin_override={0x458FD8: b"\x90" * 6})

    def test_unexpected_runtime_contract_positive_and_negative(self) -> None:
        good_orig = {
            "side": "original",
            "variant": "heartbeat",
            "exit_code": 0,
            "done_marker": True,
            "survived_batch": True,
            "rooms_after_batch": ["PrePanic"],
            "survived_recovery": True,
            "rooms_after_recovery": ["NextTickRecovery", "PrePanic"],
            "eof_connection_lost_logged": True,
            "stderr_has_gdext_panic_hook": True,
            "crash_log_written": True,
            "crash_log_has_explicit_panic": True,
            "crash_log_panic_loc": "src/graphwar_server_broker_handler.rs:129:22",
            "crash_log_preview": "ok",
            "stderr_preview": "ERROR: [panic src/graphwar_server_broker_handler.rs:129]  explicit panic",
        }
        good_player = dict(good_orig, side="player", crash_log_panic_loc="src/graphwar_server_broker_handler.rs:175:18")
        good_dev = {
            "side": "dev",
            "variant": "heartbeat",
            "exit_code": 0,
            "done_marker": True,
            "survived_batch": True,
            "rooms_after_batch": ["PrePanic", "SameBatchAfter"],
            "survived_recovery": True,
            "rooms_after_recovery": ["NextTickRecovery", "PrePanic", "SameBatchAfter"],
            "eof_connection_lost_logged": True,
            "stderr_has_gdext_panic_hook": False,
            "crash_log_written": False,
            "crash_log_has_explicit_panic": False,
            "crash_log_panic_loc": None,
            "crash_log_preview": None,
            "stderr_preview": "",
        }
        broker_live.validate_unexpected_contract(good_orig)
        broker_live.validate_unexpected_contract(good_player)
        broker_live.validate_unexpected_contract(good_dev)

        bad_cases = [
            ("orig_applied_after", dict(good_orig, rooms_after_batch=["PrePanic", "SameBatchAfter"])),
            ("orig_wrong_loc", dict(good_orig, crash_log_panic_loc="src/graphwar_server_broker_handler.rs:130:22")),
            ("player_no_crash_log", dict(good_player, crash_log_written=False, crash_log_has_explicit_panic=False)),
            ("player_no_gdext_stderr", dict(good_player, stderr_has_gdext_panic_hook=False)),
            ("player_no_recovery", dict(good_player, rooms_after_recovery=["PrePanic"])),
            ("player_nonzero_exit", dict(good_player, exit_code=1)),
            ("dev_wrote_crash_log", dict(good_dev, crash_log_written=True)),
            ("dev_dropped_same_batch", dict(good_dev, rooms_after_batch=["PrePanic"])),
            ("unknown_side", dict(good_player, side="bogus")),
        ]
        for label, bad in bad_cases:
            with self.subTest(bad=label):
                with self.assertRaises(harness.VerifyError):
                    broker_live.validate_unexpected_contract(bad)


class SG03SignalUnitAndNegativeTests(unittest.TestCase):
    def test_glibc_signal_flags(self) -> None:
        flags = signal_live.probe_glibc_signal_flags()
        self.assertEqual(set(flags.keys()), {"10", "12"})
        for sig in ("10", "12"):
            self.assertTrue(flags[sig]["sa_restart"])
            self.assertTrue(flags[sig]["self_blocked_in_sa_mask"])
            self.assertFalse(flags[sig]["other_sigusr_blocked_in_sa_mask"])

    def test_stack_frame_contrast_positive_and_negative(self) -> None:
        orig_block = {
            "signal": 10,
            "frame_count": 12,
            "has_restore_rt": False,
            "has_process_frame": False,
            "has_sleep_or_delay": True,
            "top_frames": ["0: <unknown>", "1: <unknown>", "2: <unknown>", "3: clock_nanosleep"],
        }
        player_block = {
            "signal": 10,
            "frame_count": 12,
            "has_restore_rt": False,
            "has_process_frame": True,
            "has_sleep_or_delay": False,
            "top_frames": [
                "0: gw2_rebuild::backtracer::handle_interrupt",
                "1: <gw2_rebuild::graphwar_root_node::GraphwarRootNode as INode>::process",
            ],
        }
        oa = {"blocks": [orig_block]}
        op = {"blocks": [orig_block]}
        pa = {"blocks": [player_block]}
        pp = {"blocks": [player_block]}
        signal_live.validate_stack_frame_contrast(oa, pa, op, pp)

        # Negative 1: swap original and player parked blocks
        with self.assertRaises(harness.VerifyError):
            signal_live.validate_stack_frame_contrast(oa, pa, pp, op)
        # Negative 2: original parked lacks sleep/delay
        with self.assertRaises(harness.VerifyError):
            signal_live.validate_stack_frame_contrast(oa, pa, {"blocks": [dict(orig_block, has_sleep_or_delay=False)]}, pp)
        # Negative 3: player has sleep/delay
        with self.assertRaises(harness.VerifyError):
            signal_live.validate_stack_frame_contrast(oa, pa, op, {"blocks": [dict(player_block, has_sleep_or_delay=True)]})
        # Negative 4: player has __restore_rt
        with self.assertRaises(harness.VerifyError):
            signal_live.validate_stack_frame_contrast(oa, pa, op, {"blocks": [dict(player_block, has_restore_rt=True)]})
        # Negative 5: unstripped player lacks process frame
        with self.assertRaises(harness.VerifyError):
            signal_live.validate_stack_frame_contrast(oa, pa, op, {"blocks": [dict(player_block, has_process_frame=False)]})


class SG04LoopbackComponentTests(unittest.TestCase):
    def test_loopback_proxy_detects_early_vs_held_close(self) -> None:
        harness.require_loopback_only()
        with crash_live.LoopbackProxyRecorder(hold_seconds=0.25) as proxy:
            # Connection 1: client closes immediately (simulating detached original exit)
            with socket.create_connection(("127.0.0.1", proxy.port), timeout=2.0) as s1:
                s1.sendall(b"CONNECT graphwar.com:443 HTTP/1.1\r\nHost: graphwar.com:443\r\n\r\n")
            time.sleep(0.08)
            # Connection 2: client waits until proxy closes after hold (simulating joined rebuild)
            with socket.create_connection(("127.0.0.1", proxy.port), timeout=2.0) as s2:
                s2.sendall(b"CONNECT graphwar.com:443 HTTP/1.1\r\nHost: graphwar.com:443\r\n\r\n")
                s2.settimeout(2.0)
                self.assertEqual(s2.recv(64), b"")
        self.assertEqual(
            proxy.requests,
            ["CONNECT graphwar.com:443 HTTP/1.1", "CONNECT graphwar.com:443 HTTP/1.1"],
        )
        self.assertEqual(proxy.peer_closed_early, [True, False])

    def test_loopback_tcp_receiver_v4_and_v6(self) -> None:
        harness.require_loopback_only()
        for ipv6, host in ((False, "127.0.0.1"), (True, "::1")):
            with crash_live.LoopbackTcpReceiver(ipv6=ipv6, hold_before_drain=0.05) as rx:
                fam = socket.AF_INET6 if ipv6 else socket.AF_INET
                with socket.socket(fam, socket.SOCK_STREAM) as cli:
                    cli.connect((host, rx.port))
                    cli.sendall(b"synthetic-crash-report")
                deadline = time.monotonic() + 2.0
                while not rx.received and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(rx.received, [b"synthetic-crash-report"])


if __name__ == "__main__":
    unittest.main()
