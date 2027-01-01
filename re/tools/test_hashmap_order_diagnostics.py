"""Synthetic callbacks only, using the existing offline fake Frida device."""
from contextlib import nullcontext
from io import StringIO
from pathlib import Path
import unittest
from unittest.mock import patch

import hashmap_order_runner as runner
import hashmap_order_scene as scene
import test_hashmap_order_scene as suite


class Diagnostics(unittest.TestCase):
    def test_unknown_output_resolved_without_echo(self):
        # .text starts at image+0x3000 but at file offset 0x2000.
        rows = """700000000000-700000002000 r--p 00000000 08:00 7 /PRIVATE/libgw2_rebuild.so
700000003000-700000005000 r-xp 00002000 08:00 7 /PRIVATE/libgw2_rebuild.so
710000000000-710000004000 r-xp 00000000 00:01 8 /memfd:frida-agent-64.so (deleted)
720000000000-720000001000 r-xp 00000000 00:00 0
730000000000-730000001000 r-xp 00000000 08:00 9 /PRIVATE/unrecognized.so
"""
        for name, marker in (("p1_mid", "m1_before_exit"), ("p5_client_screens", "p5_replay_playing")):
            ctx = runner._FailureContext(name)
            with patch("builtins.open", side_effect=[StringIO(rows), FileNotFoundError()]):
                ctx.feed(11, 1, b"PHASE_MARK boot_ready\nPHASE_M")
                ctx.feed(11, 2, b"PHASE_MARK scenario_done\nCrashHandlerException: Program crashed w")
                ctx.feed(11, 1, ("ARK " + marker + "\r\nPHASE_MARK PRIVATE\n").encode())
                ctx.feed(11, 2, b"ith signal 11\n" + b"X" * 2049 + b"\n")
                ctx.feed(11, 2, b"[1] 7000000036bb (<unknown module>+7000000036bb) - [0x70000")
                ctx.feed(11, 2, b"00036bb]\n[2] PRIVATE - [0x710000000123]\n"
                                b"[3] PRIVATE - [0x72000000032a]\n[4] PRIVATE - [0x730000000010]\n"
                                b"[5] PRIVATE - [0x740000000000]\n[0] run_scenario (/PRIVATE/driver.gd:123)\n")
            self.assertEqual(ctx.mark, marker)
            self.assertEqual(ctx.summary(),
                "with signal 11 (SIGSEGV) maps=boot_ready frames=[#1=libgw2_rebuild.so+0x36bb, "
                "#2=frida-agent+0x123, #3=anonymous-map+0x32a, #4=other-file+0x10, "
                "#5=unknown, run_scenario:driver.gd:123]")

    def test_signal_refreshes_maps_and_survives_denial(self):
        for spans, expected in (([(0x1000, 0x2000, "libc.so.6", 0x1000)], "maps=signal frames=[#1=libc.so.6+0x56]"),
                                ([], "maps=unavailable frames=[#1=unknown]")):
            ctx = runner._FailureContext("p1_mid")
            with patch.object(runner, "_exec_maps", side_effect=[[], spans]):
                ctx.feed(21, 1, b"PHASE_MARK boot_ready\n")
                ctx.feed(21, 2, b"Program crashed with signal 6\n[1] PRIVATE - [0x1056]\n")
            self.assertIn(expected, ctx.summary())

    def test_first_error_only_retains_role_and_phase(self):
        ctx = runner._FailureContext("p5_client_screens")
        ctx.feed(1, 1, b"PHASE_MARK p5_player_screen\nPHASE_MARK PRIVATE\n")
        ctx.feed(1, 2, b"ERROR: MISSING button input_text=PRIVATE\n")
        ctx.feed(1, 1, b"PHASE_MARK scenario_done\nSCRIPT ERROR: PRIVATE\n")
        self.assertEqual(ctx.first_error, ("p5_player_screen", 2, "missing-button"))
        self.assertNotIn("PRIVATE", ctx.summary())

    def test_player_screen_needs_three_distinct_visited_tabs(self):
        def complete(sequence):
            ctx = runner._FailureContext("p5_client_screens")
            for panel in sequence:
                ctx.feed(1, 1, b"PLAYER_")
                ctx.feed(1, 1, b"TAB " + panel + b"\n")
            return not ctx.pending_tabs and not ctx.diagnostic_failed

        correct = [b"FacesContainer", b"HatsScroll", b"SkinsContainer"]
        self.assertTrue(complete(correct))
        for wrong in ([], correct[:-1], correct * 2, correct[::-1], [b"faces", *correct]):
            self.assertFalse(complete(wrong))

    def test_partial_crash_banner_does_not_discard_stack(self):
        ctx = runner._FailureContext("p1_mid")
        ctx.feed(11, 2, b"ith signal 11\n[1] PRIVATE - [0x777777770123]\n")
        self.assertEqual(ctx.summary(), "signal=unseen maps=unavailable frames=[#1=unknown]")

    def test_final_trace_cannot_hide_a_crash(self):
        for has_report in (False, True):
            def emit(cb):
                payload = dict(kind="final_trace", done=True, trace={})
                cb["message"]({"type": "send", "payload": payload}, None)
                cb["detached"]("process-terminated", "PRIVATE" if has_report else None)
                if not has_report:
                    cb["output"](27, 2, b"Program crashed with signal 11")
                cb["output"](27, 1, b"")
                cb["output"](27, 2, b"")
            with patch.object(runner, "_exec_maps", return_value=[]), self.assertRaises(runner.TraceFailure) as err:
                suite.HashMapOrderTests()._fake_skip(emit)
            self.assertIn("done=True", str(err.exception))
            self.assertNotIn("PRIVATE", str(err.exception))

    def test_final_trace_does_not_clear_reported_fault(self):
        def run(*events):
            def emit(cb):
                for kind in events:
                    payload = dict(kind="exception", type=kind, role="main", phase="boot_ready",
                                   pc="PRIVATE.so+0xa", frames=["PRIVATE+0x10", "other-file+0x12"])
                    cb["message"]({"type": "send", "payload": payload}, None)
                payload = dict(kind="final_trace", done=True, trace=suite.skip_trace(cb))
                cb["message"]({"type": "send", "payload": payload}, None)
                cb["detached"]("process-terminated", None)
                cb["output"](27, 1, b"")
                cb["output"](27, 2, b"")
            return suite.HashMapOrderTests()._fake_skip(emit)

        self.assertEqual(run(), "verified")
        self.assertEqual(run("breakpoint"), "verified")
        for kind in ("abort", "access-violation", "illegal-instruction", "stack-overflow", "arithmetic"):
            for events in ([kind], ["breakpoint", kind, "single-step"]):
                with self.subTest(events=events):
                    with self.assertRaises(runner.TraceFailure) as err:
                        run(*events)
                    self.assertIn(f"exception={kind}@unknown", str(err.exception))
                    self.assertIn("other-file+0x12", str(err.exception))
                    self.assertNotIn("PRIVATE", str(err.exception))

    def test_final_trace_does_not_excuse_an_engine_error(self):
        def report(fd, line):
            def emit(cb):
                payload = dict(kind="final_trace", done=True, trace=suite.skip_trace(cb))
                cb["message"]({"type": "send", "payload": payload}, None)
                cb["detached"]("process-terminated", None)
                cb["output"](27, fd, line[:3])
                cb["output"](27, fd, line[3:])
                cb["output"](27, 1, b"")
                cb["output"](27, 2, b"")
            return suite.HashMapOrderTests()._fake_skip(emit)

        for fd in (1, 2):
            self.assertEqual(report(fd, b"WARNING: change in a future release"), "verified")
            for line in (
                b"SCRIPT ERROR: PRIVATE", b"\033[91mERROR:\033[0m PRIVATE",
                b"thread 'main' panicked at PRIVATE",
            ):
                with self.subTest(fd=fd, line=line), self.assertRaises(runner.TraceFailure) as err:
                    report(fd, line)
                self.assertIn("diagnostic_failed=True", str(err.exception))
                self.assertNotIn("PRIVATE", str(err.exception))

    def test_final_trace_cannot_hide_forced_exit_or_detachment(self):
        def finish(reason, *, done=True, repeat=False):
            def emit(cb):
                payload = dict(kind="final_trace", done=done, trace=suite.skip_trace(cb))
                for _ in range(2 if repeat else 1):
                    cb["message"]({"type": "send", "payload": payload}, None)
                if reason:
                    cb["detached"](reason, None)
                cb["output"](27, 1, b"")
                cb["output"](27, 2, b"")
            return emit

        # Emulate the existing three-second deadline without sleeping.
        with patch.object(runner.threading.Event, "wait", lambda event, timeout=None: event.is_set()):
            run = suite.HashMapOrderTests()._fake_skip
            self.assertEqual(run(finish("process-terminated")), "verified")
            for emit, expected in (
                (finish(None), "timed_out=True kill_requested=True"),
                (finish("process-replaced"), "detached=process-replaced"),
                (finish("device-lost"), "detached=device-lost"),
                (finish("connection-terminated"), "detached=connection-terminated"),
                (finish("application-requested"), "detached=application-requested"),
                (finish("process-terminated", done="false"), "done=False"),
                (finish("process-terminated", repeat=True), "duplicate final trace"),
            ):
                with self.subTest(expected=expected), self.assertRaisesRegex(runner.TraceFailure, expected):
                    run(emit)

    def test_scene_propagates_exact_scenario(self):
        specs = scene.resolve_selected_scenarios("p1_mid,p5_client_screens")
        stage = Path("unused")
        rows = [suite.sample_truth_row(s.name) for s in specs]
        with (patch.object(scene, "pair", return_value=nullcontext((stage, None, [stage]))),
              patch.object(scene, "worker_entry", return_value=1), patch.object(scene, "run_traced") as run,
              patch.object(scene, "summarize_pair", side_effect=rows), patch("builtins.print")):
            scene.execute_scenarios(specs, stage, strict_main=False)
        self.assertEqual([c.kwargs["scenario_name"] for c in run.call_args_list], [s.name for s in specs for _ in range(2)])

    def test_symbolized_godot_backtrace_and_frida_exception_are_redacted(self):
        rows = """700000000000-700000002000 r--p 00000000 08:00 7 /PRIVATE/libgw2_rebuild.so
700000003000-700000005000 r-xp 00002000 08:00 7 /PRIVATE/libgw2_rebuild.so
"""
        ctx = runner._FailureContext("p4_same_room_skip")
        with patch("builtins.open", side_effect=[StringIO(rows), FileNotFoundError()]):
            ctx.feed(11, 1, b"PHASE_MARK boot_ready\n")
            ctx.feed(11, 2, b"handle_crash: Program crashed with signal 11\n")
            ctx.feed(11, 2, b"[1] 700000003456 (libgw2_rebuild.so+3456) - gw2_rebuild::foo at /PRIVATE/src/foo.rs:9\n")
        self.assertEqual(ctx.summary(), "with signal 11 (SIGSEGV) maps=boot_ready frames=[#1=libgw2_rebuild.so+0x3456]")
        self.assertNotIn("PRIVATE", ctx.summary())

        ctx.record_exception(dict(
            type="access-violation", role="server#1", phase="m1_play_active",
            pc="libgw2_rebuild.so+0x3456",
            mem=dict(op="read", addr_class="null"),
            frames=["libgw2_rebuild.so+0x3456", "frida-agent+0x90", "/PRIVATE/leak+0x1"],
        ))
        self.assertIn(
            "exception=access-violation@libgw2_rebuild.so+0x3456"
            "(role=server#1,phase=m1_play_active,mem=read:null,bt=[libgw2_rebuild.so+0x3456, frida-agent+0x90])",
            ctx.summary(),
        )
        self.assertNotIn("PRIVATE", ctx.summary())

        bad = runner._FailureContext("p1_mid")
        bad.record_exception(dict(type="PRIVATE", role="PRIVATE", phase="PRIVATE", pc="/PRIVATE+0x1",
                                  mem=dict(op="PRIVATE", addr_class="PRIVATE"), frames=["/PRIVATE"]))
        self.assertIn("exception=unknown@unknown(role=unknown,phase=unknown,mem=unknown:unknown,bt=[])", bad.summary())
        self.assertNotIn("PRIVATE", bad.summary())


if __name__ == "__main__":
    unittest.main()
