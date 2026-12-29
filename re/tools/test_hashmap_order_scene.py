"""Offline sensitivity, D1/D2/D3 hardening, and negative-control tests for hashmap_order_scene.py."""
from __future__ import annotations

import copy
from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import hashmap_order_runner as runner
import hashmap_order_scene as scene
import gdext_startup as startup
from hashmap_order_static import _copied_base_store, resolve_rebuilt_rs_sites

from hashmap_order_analysis import checked_thread, expand_canonical, release_site_ordinals
from hashmap_order_scene import (
    LEDGER,
    ORIG_FN_NAMES,
    ORIG_FORCE_UPDATE_CB_FN,
    ORIG_RESUB_FN,
    ORIG_SO,
    OUT,
    ScenarioSpec,
    annotate_and_verify,
    assert_executed_matches_requested,
    atomic_write_truth,
    canonical_reb,
    canonical_reb_release,
    compare_main_ledger,
    compare_thread_ledgers,
    extract_orig_k0_sites,
    load_truth_file,
    main as scene_main,
    resolve_selected_scenarios,
    scenarios_list,
    simplify_rebuilt_stack,
    strip_validated_regex_triples,
    validate_cli_modes,
    verify_against_truth,
)


def orig_ev(
    ordinal: int,
    site: str,
    label: str,
    *,
    delta: int = 1,
    ev: str | None = None,
    resub: bool = False,
    phase: str = "m1",
    polling_rx: bool = False,
) -> dict:
    return dict(
        ordinal=ordinal, delta=delta, seq=ordinal, role="main", phase=phase, site=site,
        label=label, ev=ev, ctor=None, resub=resub, polling_rx=polling_rx,
        release=False, site_rank=0,
    )


def reb_ev(
    ordinal: int,
    label: str,
    *,
    ev: str | None = None,
    ctor: str | None = None,
    resub: bool = False,
    phase: str = "m1",
    polling_rx: bool = False,
) -> dict:
    return dict(
        ordinal=ordinal, delta=1, seq=ordinal, role="main", phase=phase, site="0x1000",
        label=label, ev=ev, ctor=ctor, resub=resub, polling_rx=polling_rx,
        release=False, site_rank=0,
    )


def orig_rx_triple(start_ord: int, *, phase: str, polling_rx: bool) -> list[dict]:
    return [
        orig_ev(start_ord, "0x783dc6", "fn_0x783d10", phase=phase, polling_rx=polling_rx),
        orig_ev(start_ord + 1, "0x778605", "fn_0x7785b0", phase=phase, polling_rx=polling_rx),
        orig_ev(start_ord + 2, "0x778605", "fn_0x7785b0", phase=phase, polling_rx=polling_rx),
    ]


def reb_rx_triple(start_ord: int, *, phase: str, polling_rx: bool) -> list[dict]:
    return [
        reb_ev(
            start_ord,
            "HashMap<Arc<str>, regex_automata::util::primitives::SmallIndex> @ GroupInfoInner",
            phase=phase, polling_rx=polling_rx,
        ),
        reb_ev(
            start_ord + 1,
            "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid",
            phase=phase, polling_rx=polling_rx,
        ),
        reb_ev(
            start_ord + 2,
            "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid",
            phase=phase, polling_rx=polling_rx,
        ),
    ]


def sample_truth_row(name: str, *, polling: bool = False) -> dict:
    return dict(
        scenario=name,
        servers={"server#1": {"count": 137, "sha": "ad0d81f83fcffbf7"}},
        searches={},
        main_orig_biz=402,
        main_reb_biz=402,
        main_non_regex_biz=321,
        main_orig_regex_triples=27,
        main_reb_regex_triples=27,
        polling_regex_allowed=polling,
        gdext_orig=32,
        gdext_reb=27,
        dev_diag_count=0,
        resub_perm_blocks=1,
        main_diffs=0,
    )


def skip_trace(cb, omit=None):
    from struct import unpack
    from id_lifetime_cases import SEED_A

    k0, k1 = unpack("<QQ", bytes.fromhex(SEED_A))
    data = dict(map_inits=[], lifecycle=[], entropy=[], wire_frames=[])

    def add(key, tid, **attrs):
        seq = sum(map(len, data.values()))
        data[key].append(dict(seq=seq, tid=tid, role="main" if tid == 10 else "server#1",
                              phase=phase, **attrs))

    for phase in ("boot_ready lan_lobby create_game_pressed m1_setup_joined m1_bot_added "
                  "m1_start_pressed m1_play_active m2_skip_vote_sent m2_after_skip m3_skip_vote_sent "
                  "m3_after_skip final_exited_to_lobby scenario_done").split():
        if phase == omit:
            continue
        cb["output"](27, 1, f"PHASE_MARK {phase}\n".encode())
        add("lifecycle", 10, kind="phase_mark", tag=phase)
        if phase == "create_game_pressed":
            add("lifecycle", 11, kind="server_enter")
            add("entropy", 11, kind="hash16", pinned=True, k0=str(k0), k1=str(k1))
            add("map_inits", 11, delta=2 if omit == "unit" else 1, frames=[1], k0=str(k0))
        if phase == "m3_after_skip" and omit != "leave":
            add("lifecycle", 11, kind="server_leave")
    return data


class HashMapOrderTests(unittest.TestCase):
    def test_paired_load_through_copied_base(self):
        from types import SimpleNamespace

        def scan(rows, base="rax", off=0):
            items = [SimpleNamespace(address=i, mnemonic=m, op_str=ops)
                     for i, (m, ops) in enumerate(rows)]
            return _copied_base_store(items, 1, base, off)

        sample = [
            ("mov", "rdi, rax"), ("mov", "rax, qword ptr [rax]"),
            ("mov", "rdx, qword ptr [rdi + 8]"), ("mov", "rsi, rbx"),
            ("movabs", "r8, 0x1234567890123456"), ("lea", "rcx, [rax + 1]"),
            ("mov", "qword ptr [rdi], rcx"),
        ]
        self.assertEqual(scan(sample), (6, "rdi"))
        self.assertEqual(scan([
            ("mov", "r9, r11"), ("mov", "r11, qword ptr [r11 + 8]"),
            ("mov", "rax, qword ptr [r9 + 0x10]"), ("lea", "r12, [r11 + 1]"),
            ("mov", "qword ptr [r9 + 8], r12"),
        ], "r11", 8), (4, "r9"))
        for i, op, args in [
            (0, "mov", "rdi, rbx"), (1, "mov", "rax, qword ptr [rdi]"),
            (2, "mov", "rdx, qword ptr [rsi + 8]"), (2, "mov", "rdx, qword ptr [rdi + 0x10]"),
            (2, "mov", "rdi, qword ptr [rdi + 8]"), (3, "mov", "rdi, rbx"),
            (3, "mov", "eax, ebx"), (3, "call", "rsi"), (5, "lea", "rcx, [rax + 2]"),
            (6, "mov", "qword ptr [rdi], rsi"), (6, "mov", "qword ptr [rax], rcx"),
        ]:
            with self.subTest(i=i, op=op, args=args):
                self.assertIsNone(scan(sample[:i] + [(op, args)] + sample[i + 1:]))
        for i in range(len(sample)):
            self.assertIsNone(scan(sample[:i]))

    def test_live_profiles_are_independent_of_the_archived_count(self):
        specs = resolve_selected_scenarios("p5_client_screens")
        _, truth = load_truth_file(OUT)
        eager = truth[specs[0].name]
        lazy = dict(eager, gdext_reb=32)
        for profile, row, wrong in (("eager", eager, lazy), ("old-lazy", lazy, eager)):
            with self.subTest(profile=profile):
                verify_against_truth([row], OUT, requested_specs=specs, strict_main=True, profile=profile)
                for bad in (wrong, dict(row, gdext_reb=28), dict(row, gdext_orig=0), dict(row, dev_diag_count=1)):
                    with self.assertRaisesRegex(ValueError, "strict_main mismatch"):
                        verify_against_truth([bad], OUT, requested_specs=specs, strict_main=True, profile=profile)
        with self.assertRaisesRegex(ValueError, "Unsupported live"):
            scene.check_player_counts(lazy, "lazy")
        # Reading a historical eager summary does not relax a live run.
        verify_against_truth([dict(eager, gdext_reb=28)], OUT, requested_specs=specs, strict_main=True)

    def test_player_profile_requires_both_the_layout_and_cast_site(self):
        path = Mock()
        for marker, layout, expected in (
            (b"/godot-core-0.5.5", "eager", "eager"),
            (b"/477501f/godot-core", "lazy", "old-lazy"),
            (b"/gdext/godot-core", "lazy", "old-lazy"),
        ):
            path.read_bytes.return_value = marker + b"/src/obj/gd.rs"
            with patch("gdext_layout.player_layout", return_value=Mock(mode=layout)) as detect:
                self.assertEqual(startup.player_profile(path), expected)
                detect.assert_called_once_with(path.read_bytes.return_value, arch="x86_64")
                detect.return_value.mode = "lazy" if layout == "eager" else "eager"
                with self.assertRaisesRegex(ValueError, "unsupported strict player"):
                    startup.player_profile(path)
        for data in (b"", b"/477501f/godot-core/src/obj/gd.rs /godot-core-0.5.5/src/obj/gd.rs"):
            path.read_bytes.return_value = data
            with patch("gdext_layout.player_layout"), self.assertRaisesRegex(ValueError, "gd.rs path"):
                startup.player_profile(path)

    def test_remote_ack_is_between_the_received_setup_and_start(self):
        def state(seq, name, direction="rx"):
            return dict(seq=seq, dir=direction, raw=json.dumps({"GameStateInfo": {"game_state": name}}))

        ack = dict(seq=2, kind="phase_mark", tag="remote_in_setup")
        setup, start = state(1, "Setup"), state(3, "WaitingForFunctions")
        runner.check_remote_setup(dict(lifecycle=[ack], wire_frames=[setup, dict(start, dir="tx"), start]))
        for marks, frames in (
            ([], [setup, start]), ([ack, ack], [setup, start]),
            ([ack], [start]), ([ack], [setup]), ([ack], [setup, dict(start, dir="tx")]),
            ([ack], [dict(setup, seq=2), start]), ([ack], [setup, dict(start, seq=2)]),
            ([dict(ack, seq=4)], [setup, start]), ([ack], [setup, start, start]),
        ):
            with self.subTest(marks=marks, frames=frames), self.assertRaisesRegex(ValueError, "remote needs"):
                runner.check_remote_setup(dict(lifecycle=marks, wire_frames=frames))

    def test_two_process_truth_cannot_lose_a_peer_or_mix_profiles(self):
        specs = resolve_selected_scenarios("p2_two_process_remote", include_extended=True)
        _, rows = load_truth_file(OUT)
        row = rows[specs[0].name]
        for side in ("host", "remote"):
            row[side]["gdext_reb"] = 32
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "lazy.jsonl"
            atomic_write_truth(dest, [row], requested_specs=specs, profile="old-lazy")
            saved = dest.read_bytes()
            verify_against_truth([row], dest, requested_specs=specs, strict_main=True, profile="old-lazy")
            with self.assertRaisesRegex(ValueError, "distinct --out"):
                atomic_write_truth(dest, [row], requested_specs=specs, default_out=dest, profile="old-lazy")
            for bad in (
                dict(row["host"], scenario=row["scenario"]),
                dict(row, host=row["remote"]),
                dict(row, remote=dict(row["remote"], gdext_orig=0)),
                dict(row, remote=dict(row["remote"], gdext_reb=27)),
                dict(row, host=dict(row["host"], dev_diag_count=1)),
            ):
                with self.assertRaises(ValueError):
                    atomic_write_truth(dest, [bad], requested_specs=specs, profile="old-lazy")
                self.assertEqual(saved, dest.read_bytes())
            row["remote"]["gdext_reb"] = 999
            dest.write_text(json.dumps(row) + "\n")
            with self.assertRaisesRegex(ValueError, "strict_main mismatch"):
                verify_against_truth([json.loads(saved)], dest, requested_specs=specs, profile="old-lazy")

    def test_strict_prefix_checked_on_the_snapshot_and_both_peers(self):
        specs = resolve_selected_scenarios("p2_two_process_remote", include_extended=True)
        stage = Path("staged")
        orig, reb = ({"host": {}, "remote": {}} for _ in range(2))
        for side in ("host", "remote"):
            for run, release in ((orig, False), (reb, True)):
                sites = {tag: site for site, tag in (startup.RELEASE if release else startup.ORIGINAL).items()}
                events = []
                for i, tag in enumerate(startup.binding_order("old-lazy")):
                    entry = dict(ordinal=i, phase="pre_dlopen", polling_rx=False, release=release, ev=None, resub=False, delta=1)
                    if release:
                        entry["label"], entry["site_rank"] = sites[tag]
                    else:
                        entry["site"] = sites[tag]
                    events.append(entry)
                run[side] = {"ledgers": {"main": {"events": events}}}
        # The optimized pair advances TLS by two, preserving both ordinals.
        remote = reb["remote"]["ledgers"]["main"]["events"]
        remote[3]["delta"] = 2
        del remote[4]
        with (
            patch.object(scene, "pair", side_effect=lambda *a, **kw: nullcontext((stage, None, [stage]))),
            patch.object(scene, "worker_entry", return_value=1),
            patch.object(scene, "player_profile", return_value="old-lazy") as identify,
            patch.object(scene, "run_two_process_traced", side_effect=[orig, reb] * 3),
            patch.object(scene, "summarize_pair", side_effect=lambda name, *a, **kw: dict(sample_truth_row(name), gdext_reb=32)),
            patch("builtins.print"),
        ):
            scene.execute_scenarios(specs, Path("live"), strict_main=True)
            identify.assert_called_once_with(stage / "libgw2_rebuild.so")
            remote[3]["delta"] = 1
            with self.assertRaisesRegex(ValueError, "binding context"):
                scene.execute_scenarios(specs, Path("live"), strict_main=True)
            remote[3]["delta"] = 2
            orig["host"]["ledgers"]["main"]["events"][0]["site"] = "unknown"
            with self.assertRaisesRegex(ValueError, "binding site"):
                scene.execute_scenarios(specs, Path("live"), strict_main=True)

    def test_mixed_selection_limits_p1_hooks_and_propagates_skip_failure(self):
        specs = resolve_selected_scenarios("p1_mid,p4_same_room_skip")
        stage = Path("unused")
        with (
            patch.object(scene, "pair", return_value=nullcontext((stage, None, [stage]))),
            patch.object(scene, "worker_entry", return_value=1),
            patch.object(scene, "run_traced", side_effect=[{}, {}, {}, ValueError("skip failed")]) as run,
            patch.object(scene, "summarize_pair", return_value=sample_truth_row("p1_mid")),
            patch("builtins.print"),
            self.assertRaisesRegex(ValueError, "skip failed"),
        ):
            scene.execute_scenarios(specs, stage, strict_main=False, p1_tail=True)
        self.assertEqual([(c.args[0], c.kwargs["p1_tail"]) for c in run.call_args_list],
                         [("original", True), ("rebuilt", True), ("original", False), ("rebuilt", False)])

    def _fake_skip(self, emit, *, flush_error=None, **options):
        # Feed only synthetic callbacks. No Frida device, process or game files.
        dev = Mock()
        dev.spawn.return_value = 27
        session = dev.attach.return_value
        script = session.create_script.return_value
        callbacks = {}
        for obj in (dev, session, script):
            obj.on.side_effect = callbacks.__setitem__
        script.exports_sync.flush.return_value = {"partial": True}
        script.exports_sync.flush.side_effect = flush_error
        dev.resume.side_effect = lambda pid: emit(callbacks)
        dev.kill.side_effect = lambda pid: callbacks["detached"]("process-terminated", None)
        hooks = dict(server_thread=1, event_sub_enter=2)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(runner.frida, "get_local_device", return_value=dev),
            patch.multiple(
                runner, ensure_loopback_only=Mock(), make_isolated_env=Mock(return_value={}),
                _exec_maps=Mock(return_value=[]),
                extract_orig_k0_sites=Mock(return_value=([], [])),
                resolve_rebuilt_rs_sites=Mock(return_value=([1], [], [], 2)),
                resolve_rebuilt_force_update_cb=Mock(return_value=3),
                resolve_rebuilt_backend_subs=Mock(return_value=[]),
                stage_target=Mock(return_value=([], {}, dict(hooks=hooks, lib_name="test"))),
                annotate_and_verify=Mock(return_value="verified"),
            ),
        ):
            return runner.run_traced("rebuilt", {"scenario": "same_room_skip"}, Path(tmp), Path(tmp),
                                     timeout_s=0, **options)

    def test_rematch_drawing_option_is_read_only_and_scoped(self):
        for args in (
            ["--write"], ["--write", "--check", "--only", "p3_bot4_rematch"],
            ["--static-check"], ["--check"], ["--check", "--only", "p1_mid"],
            ["--check", "--only", "p3_bot4_rematch,p1_mid"], ["--only", "p3_bot4_rematch"],
        ):
            with (self.subTest(args=args), patch("sys.stderr"),
                  patch.object(scene, "static_check") as check, self.assertRaises(SystemExit) as error):
                scene.main(["--rematch-polygons", *args])
            self.assertEqual(error.exception.code, 2)
            check.assert_not_called()

    def test_live_drawing_needs_both_drawers_and_a_submission(self):
        import rematch_polygons as shapes

        observed = [dict(kind="drawer", source=key) for key in ("entity", "effect", "submission")]
        rejection = dict(kind="rejection", source="effect", draw=3, submission=1,
                         words=shapes.PLAYER[2], candidates=[])
        def verify(events):
            def emit(cb):
                for event in events + [dict(kind="final_trace", done=True, trace={})]:
                    cb["message"]({"type": "send", "payload": event}, None)
                cb["detached"]("process-terminated", None)
                cb["output"](27, 1, b"")
                cb["output"](27, 2, b"")
            with patch.object(shapes, "probe_entries", return_value=dict(drawers={})), patch("builtins.print"):
                return self._fake_skip(emit, scenario_name="p3_bot4_rematch", rematch_polygons=True)
        self.assertEqual(verify(observed), "verified")
        for events in [observed[:i] + observed[i+1:] for i in range(3)] + [observed + [rejection]]:
            with self.assertRaisesRegex(runner.TraceFailure, "missing drawing evidence or rejected geometry"):
                verify(events)
        self.assertNotIn(shapes.DRAW_TRACE, runner.build_agent_js({}))
        self.assertIn(shapes.DRAW_TRACE, runner.build_agent_js(dict(drawers={})))

    def test_matching_the_original_particle_cannot_pass_live_geometry(self):
        import rematch_polygons as shapes

        hits = [dict(kind="drawer", source=key) for key in ("entity", "effect", "submission")]
        item = dict(tip=["c038fe339361d4ac", "4027b619e6917208"],
                    center=["c038fe2bd0a0cf4c", "4027b625bf8a3eb8"])
        wrong = dict(item, center=["0", "0"])
        bad = dict(kind="rejection", source="effect", draw=326, submission=7,
                   words=shapes.ORIGINAL, candidates=[wrong, item])
        with patch("builtins.print") as log:
            self.assertFalse(shapes.report("original", hits + [bad]))
        log.assert_any_call("tip candidates", 2, "exact", [item], flush=True)
        for event in (dict(bad, words=[1] * 5), dict(bad, source="entity"), hits[0]):
            with self.assertRaises(AssertionError):
                shapes.report("original", hits + [event])

    def test_skip_failure_retains_last_complete_local_marker_only(self):
        def emit(cb):
            out = cb["output"]
            out(27, 1, b"PHASE_MARK m2_after_skip\nPHASE_M")
            out(27, 2, b"stderr\n")
            out(27, 1, b"ARK m3_skip_vote_sent\r\n")
            out(27, 1, b"PHASE_MARK m4_after_skip\nPHASE_MARK /home/PRIVATE\n")
            out(27, 1, b"X" * 600 + b"\nPHASE_MARK m3_after_skip")
            out(27, 2, b"\nPHASE_MARK scenario_done\nPHASE_MARK PRIVATE\nwith signal 11\n/home/PRIVATE\n")
            out(28, 1, b"PRIVATE\nPHASE_MARK final_exited_to_lobby\n")
            out(27, 3, b"PRIVATE")
            cb["detached"]("process-terminated", "PRIVATE crash report")

        with self.assertRaises(ValueError) as ctx:
            self._fake_skip(emit)
        message = str(ctx.exception)
        for expected in ("rebuilt run failed: done=False", "scenario=p4_same_room_skip",
                         "last_stdout_mark=m3_skip_vote_sent", "final_trace=False trace_present=False",
                         "timed_out=False kill_requested=False", "detached=process-terminated",
                         "crash_reported=True returncode=unknown", "with signal 11"):
            self.assertIn(expected, message)
        self.assertNotIn("PRIVATE", message)
        self.assertLessEqual(len(message.partition(" stdout=")[2]), 400)

    def test_final_trace_cannot_substitute_for_both_output_streams_closing(self):
        for closed in ((), (1,), (2,), (1, 1)):
            def emit(cb):
                payload = dict(kind="final_trace", done=True, trace={})
                cb["message"]({"type": "send", "payload": payload}, None)
                cb["detached"]("process-terminated", None)
                # An unterminated crash banner can be left in an open pipe's tail.
                if closed == (1,):
                    cb["output"](27, 2, b"Program crashed with signal 11")
                for fd in closed:
                    cb["output"](27, fd, b"")

            with self.subTest(closed=closed), \
                    patch.object(runner.threading.Event, "wait", lambda event, timeout=None: event.is_set()), \
                    self.assertRaisesRegex(runner.TraceFailure, "drained=False"):
                self._fake_skip(emit)

    def test_skip_final_trace_and_timeout_still_fail_closed(self):
        def finish(done, trace, error=False):
            def emit(cb):
                if error:
                    cb["message"]({"type": "error", "description": "bad hook /home/PRIVATE"}, None)
                payload = dict(kind="final_trace", done=done, trace=trace)
                cb["message"]({"type": "send", "payload": payload}, None)
                cb["detached"]("process-terminated", None)
                cb["output"](27, 1, b"")
                cb["output"](27, 2, b"")
            return emit

        with self.assertRaisesRegex(runner.TraceFailure, "stdout markers"):
            self._fake_skip(finish(True, {}))

        def skip(omit):
            def emit(cb):
                finish(True, skip_trace(cb, omit))(cb)
            return self._fake_skip(emit)

        with patch.object(runner, "_exec_maps", return_value=[]):
            self.assertEqual(skip(None), "verified")
            for omit, expected in (("m2_after_skip", "stdout markers"), ("m3_skip_vote_sent", "stdout markers"),
                                   ("unit", "increment"), ("leave", "server entry or exit")):
                with self.assertRaisesRegex(runner.TraceFailure, expected):
                    skip(omit)
        for emit, expected in (
            (finish(False, {}), "final_trace=True trace_present=True"),
            (finish(True, None), "final_trace=True trace_present=False"),
            (finish(True, {}, error=True), "bad hook <path>"),
            (lambda cb: None, "final_trace=False trace_present=True timed_out=True kill_requested=True"),
        ):
            with self.subTest(expected=expected), self.assertRaises(ValueError) as ctx:
                self._fake_skip(emit)
            self.assertIn(expected, str(ctx.exception))
            self.assertNotIn("PRIVATE", str(ctx.exception))
        with self.assertRaisesRegex(RuntimeError, "flush failed"):
            self._fake_skip(lambda cb: None, flush_error=RuntimeError("flush failed"))

    def test_case1_server_failure_keeps_a_redacted_cut(self):
        from hashmap_echo_stack import ECHO, RESET

        role = "server#1"
        events = orig_rx_triple(0, phase="m1_play_active", polling_rx=False)
        for i, e in enumerate(events):
            e.update(seq=i + 4, role=role)
        def frame(seq, raw, phase="m1_play_active"):
            return dict(seq=seq, role=role, dir="rx", phase=phase, raw=raw)

        left = dict(ledgers={role: dict(events=events)},
                    lifecycle=[dict(kind="phase_mark", tag="m1_before_exit", seq=9),
                               dict(kind="server_leave", role=role, seq=12)],
                    wire_frames=[frame(1, RESET.replace("229", "888")),
                                 frame(2, "PRIVATE"), frame(3, RESET),
                                 dict(frame(7, ECHO), dir="tx"),
                                 dict(frame(8, ECHO), role="other"),
                                 frame(10, '{"ConnectionRemoved":"PRIVATE"}', "m1_before_exit"),
                                 frame(22, RESET, "m2_play_active")])
        right = dict(ledgers={role: dict(events=[])})
        with self.assertRaises(ValueError) as exc:
            checked_thread("p3_bot_case1", role, left, right)
        lines = str(exc.exception).splitlines()
        self.assertIn("server#1 diffs", lines[0])
        self.assertIn("case1 observations: 3:server#1.rx.reset 4:map#0 5:map#1 6:map#2 "
                      "7:server#1.tx.echo 9:exit 10:server#1.rx.remove 12:leave", lines)
        self.assertIn("case1 observations: none", lines)
        self.assertNotIn("PRIVATE", str(exc.exception))

    def test_p1_tail_is_complete_redacted_and_still_strict(self):
        role = "server#1@913245"
        def ledger(events):
            return {"ledgers": {role: {"events": events}}, "wire_frames": [{"raw": "PRIVATE"}]}

        left = orig_rx_triple(0, phase="m1_start_pressed", polling_rx=False)
        right = reb_rx_triple(0, phase="m1_start_pressed", polling_rx=False)
        left.append(orig_ev(3, "0x3c48e1", "shot", phase="m1_before_exit"))
        right.append(reb_ev(3, "HashSet<u32> @ GraphwarShotCalculator::calculate_function"))
        expected = checked_thread("p1_mid", role, ledger(left), ledger(right))
        right[-1]["scope"] = None
        self.assertEqual(expected, checked_thread("p1_mid", role, ledger(left), ledger(right)))

        # Five extra triples put the final shot outside the default window.
        shot = left.pop()
        for start in range(3, 18, 3):
            triple = orig_rx_triple(start, phase="m1_play_active", polling_rx=True)
            for event in triple:
                event["scope"] = dict(kind="parse", call=start // 3, entry=0x4ed670, rva=0x401234)
            left.extend(triple)
        left.append(dict(shot, ordinal=18, scope=dict(kind="shot", call=6, entry=0x3c2bc0, rva=0)))
        with self.assertRaisesRegex(ValueError, "first diff=3"):
            checked_thread("p1_mid", role, ledger(left), ledger(right))
        right.append(reb_ev(4, "PRIVATE unknown", phase="PRIVATE", ev="PRIVATE"))
        right.append(dict(reb_ev(5, "PRIVATE unknown"), site="0x7fffffff1234"))
        with self.assertRaises(ValueError) as exc:
            checked_thread("p1_mid", role, ledger(left), ledger(right))
        msg = str(exc.exception)
        self.assertIn("server#1 first diff=3", msg)
        self.assertIn("strict_prefix=neither", msg)
        self.assertIn("0 regex::GroupInfo phase=m1_start_pressed site=0x783dc6 scope=unrecorded", msg)
        self.assertIn("  1 regex::DfaCache", msg)
        self.assertIn("17 regex::DfaCache phase=m1_play_active site=0x778605 scope=parse#5 entry=0x4ed670 ret=0x401234", msg)
        self.assertIn("18 ShotCalculator::seen phase=m1_before_exit site=0x3c48e1 scope=shot#6 entry=0x3c2bc0 ret=-", msg)
        self.assertIn("rebuilt count=6", msg)
        self.assertIn("site=0x1000 scope=no_match", msg)
        self.assertEqual(msg.count(" scope=parse#"), 15)
        for value in ("PRIVATE", "913245", "0x7fffffff1234"):
            self.assertNotIn(value, msg)

    def test_p1_tail_prefixes_and_split_phases(self):
        role = "server#1"

        def ledger(events):
            return {"ledgers": {role: {"events": events}}}

        left = orig_rx_triple(0, phase="m1_start_pressed", polling_rx=True)
        right = reb_rx_triple(0, phase="m1_start_pressed", polling_rx=True)
        # Phase cuts are evidence, never an excuse to drop a partial triple.
        left[1]["phase"] = "m1_play_active"
        right[2]["phase"] = "m1_before_exit"
        self.assertEqual(checked_thread("p1_mid", role, ledger(left), ledger(right))["count"], 3)
        for short in ("original", "rebuilt"):
            for n in (0, 1, 2):
                with self.subTest(short=short, n=n), self.assertRaises(ValueError) as ctx:
                    checked_thread("p1_mid", role, ledger(left[:n] if short == "original" else left),
                                   ledger(right[:n] if short == "rebuilt" else right))
                msg = str(ctx.exception)
                self.assertIn(f"first diff={n} strict_prefix={short}", msg)
                self.assertIn(f"{short} count={n}", msg)
                self.assertIn(f"  end={n}", msg)
                self.assertIn("  end=3", msg)
                if short == "rebuilt":
                    self.assertIn("[0,1) phase=m1_start_pressed", msg)
                    self.assertIn("[1,2) phase=m1_play_active", msg)
                    self.assertIn("[2,3) phase=m1_start_pressed", msg)
                else:
                    self.assertIn("[2,3) phase=m1_before_exit", msg)

        # A saved suffix has a non-zero source ordinal but a zero-based diff index.
        with self.assertRaises(ValueError) as ctx:
            checked_thread("p1_mid", role, ledger(left[1:]), ledger(right[1:2]))
        self.assertIn("first diff=1 strict_prefix=rebuilt", str(ctx.exception))
        self.assertIn("2 regex::DfaCache phase=m1_start_pressed site=0x778605", str(ctx.exception))

    def test_p1_scope_annotation_distinguishes_unrecorded_from_no_match(self):
        role = "server#1"
        sample = dict(kind="parse", entry=0x4ed670, call=1, rva=0x401234)
        events = [dict(seq=n, tid=2, role=role, phase="m1_start_pressed", k0=str(n),
                       delta=1, site=0x783dc6, fn=0x783d10) for n in range(3)]
        events[1]["scope"] = None
        events[2]["scope"] = sample
        trace = dict(map_inits=events, wire_frames=[], lifecycle=[],
                     entropy=[dict(tid=2, kind="hash16", k0="0", pinned=True)])
        data = annotate_and_verify("original", trace, [], [])
        self.assertFalse(data["conservation_gaps"])
        rows = data["ledgers"][role]["events"]
        self.assertNotIn("scope", rows[0])
        self.assertIsNone(rows[1]["scope"])
        self.assertEqual(rows[2]["scope"], sample)

    def test_p1_tail_probe_is_opt_in_and_read_only(self):
        with patch("hashmap_order_scene.execute_scenarios", return_value=([], None)) as run, patch("hashmap_order_scene.static_check"):
            for args in (["--write"], ["--static-check"], ["--only", "p2_team_swap"]):
                with self.assertRaises(SystemExit), patch("sys.stderr"):
                    scene_main(["--p1-tail", *args])
            run.assert_not_called()
            for flag in ([], ["--p1-tail"]):
                scene_main(["--only", "p1_mid", *flag])
                self.assertEqual(run.call_args.kwargs["p1_tail"], bool(flag))

    def test_replay_cleanup_uses_first_owner_past_allocator_noise(self):
        frames = [
            "<std::collections::hash::set::HashSet<u16>>::new",
            "<alloc::raw_vec::RawVecInner>::current_memory",
            "<GraphwarRootNode>::diag_clear_session::{closure#0}",
        ]
        def compare(stack, **opts):
            event = reb_ev(0, simplify_rebuilt_stack(stack), phase="p5_replay_playing")
            return compare_main_ledger([], [event], **opts)

        self.assertEqual(compare(frames)["dev_diag_count"], 1)
        self.assertFalse(compare(frames)["diffs"])
        self.assertTrue(compare(frames, strict_main=True)["diffs"])
        # A real constructor before the diagnostic frame still counts.
        frames.insert(2, "<GraphwarModuleContainer>::new")
        self.assertTrue(compare(frames)["diffs"])
        self.assertEqual(compare(frames)["dev_diag_count"], 0)

    def test_curve_map_behind_stale_control_handle_checks(self):
        control = "<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::control::re_export::Control>"
        stale = [control + ">::" + suffix for suffix in (
            "instance_id_unchecked::{closure#0}", "is_ref_counted", "refc_init",
        )]
        table = "<std::collections::hash::map::HashMap<u32, gw2_rebuild::function_drawer::FunctionData>>::new"
        owner = "<gw2_rebuild::function_drawer::FunctionDrawer>::new"
        frames = stale + [table, control + " as core::clone::Clone>::clone", owner]
        self.assertEqual(simplify_rebuilt_stack(frames), "HashMap<u32, FunctionData> @ <FunctionDrawer>::new")
        self.assertNotIn("FunctionDrawer", simplify_rebuilt_stack(frames[:-1]))
        self.assertNotIn("FunctionDrawer", simplify_rebuilt_stack(stale + [table.replace(
            "function_drawer::", "function_history_recorder::"), owner]))
        other = "<gw2_rebuild::graphwar_module_container::GraphwarModuleContainer>::new"
        self.assertIn(" @ <GraphwarModuleContainer>::new", simplify_rebuilt_stack([other, *frames]))

    def test_conservation_gap_and_missing_seed_detected(self):
        base_trace = dict(
            map_inits=[
                dict(seq=1, tid=10, role="server#1", phase="m1", k0="100", delta=1, site=0x450233, fn=0x4500C0, caller=0, ev=None),
                dict(seq=2, tid=10, role="server#1", phase="m1", k0="101", delta=1, site=0x450273, fn=0x4500C0, caller=0, ev=None),
                dict(seq=3, tid=10, role="server#1", phase="m1", k0="102", delta=2, site=0x4503AA, fn=0x4500C0, caller=0, ev=None),
            ],
            lifecycle=[],
            wire_frames=[],
            entropy=[dict(seq=0, kind="hash16", tid=10, role="server#1", phase="m1", pinned=True, k0="100", k1="200")],
        )
        ok = annotate_and_verify("original", base_trace, [(0x4500C0, 0x453000)], [])
        self.assertEqual(ok["conservation_gaps"], [])
        self.assertEqual(ok["ledgers"]["server#1"]["total_maps"], 4)

        gapped = copy.deepcopy(base_trace)
        gapped["map_inits"][2]["k0"] = "103"  # 1 unhooked HashMap between index 1 and index 2
        bad = annotate_and_verify("original", gapped, [(0x4500C0, 0x453000)], [])
        self.assertEqual(len(bad["conservation_gaps"]), 1)
        self.assertEqual(bad["conservation_gaps"][0]["diff"], 1)

        # Missing getrandom(16) seed (e.g. pre-dlopen .init_array gap) MUST be flagged.
        no_seed = copy.deepcopy(base_trace)
        no_seed["entropy"] = []
        bad_seed = annotate_and_verify("original", no_seed, [(0x4500C0, 0x453000)], [])
        self.assertEqual(len(bad_seed["conservation_gaps"]), 1)
        self.assertEqual(bad_seed["conservation_gaps"][0].get("reason"), "missing_seed_getrandom16")

        # Gap between seed_k0 and first observed k0 MUST be flagged.
        pre_gap = copy.deepcopy(base_trace)
        pre_gap["entropy"][0]["k0"] = "98"
        bad_pre = annotate_and_verify("original", pre_gap, [(0x4500C0, 0x453000)], [])
        self.assertEqual(len(bad_pre["conservation_gaps"]), 1)
        self.assertEqual(bad_pre["conservation_gaps"][0]["diff"], 2)

    def test_control_a_server_startup_swap_detected(self):
        oe = [
            orig_ev(0, "0x450233", "game_server_thread"),
            orig_ev(1, "0x450273", "game_server_thread"),
        ]
        re_ok = [
            reb_ev(0, "HashMap<Discriminant<GraphwarEvent>, ...> @ <GraphwarEventHandler>::new"),
            reb_ev(1, "HashMap<TypeId, Rc<dyn Any>> @ <GraphwarModuleContainer>::new"),
        ]
        self.assertEqual(compare_thread_ledgers(oe, re_ok)["diffs"], [])

        re_swapped = [re_ok[1], re_ok[0]]
        diffs = compare_thread_ledgers(oe, re_swapped)["diffs"]
        self.assertEqual(len(diffs), 2)
        self.assertEqual((diffs[0]["ordinal"], diffs[0]["orig"], diffs[0]["reb"]), (0, "EventHandler::new", "ModuleContainer::new"))
        self.assertEqual((diffs[1]["ordinal"], diffs[1]["orig"], diffs[1]["reb"]), (1, "ModuleContainer::new", "EventHandler::new"))

    def test_pre_e32f26d2_missing_duplicate_subscription_detected(self):
        oe = [
            orig_ev(49, "0x522906", "Rc::new_cyclic(shared_1map) <- GraphwarPlayerManager::new"),
            orig_ev(50, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [new_connection_event]", ev="new_connection_event"),
            orig_ev(51, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [entity_removed_event]", ev="entity_removed_event"),
            orig_ev(52, "0x522906", "Rc::new_cyclic(shared_1map) <- GraphwarSoldierManager::new"),
        ]
        re_post = [
            reb_ev(49, "<GraphwarPlayerManager>::new"),
            reb_ev(50, "<GraphwarEventHandler>::subscribe_to_event", ev="new_connection_event"),
            reb_ev(51, "<GraphwarEventHandler>::subscribe_to_event", ev="entity_removed_event"),
            reb_ev(52, "<GraphwarSoldierManager>::new"),
        ]
        self.assertEqual(compare_thread_ledgers(oe, re_post)["diffs"], [])

        re_pre = [re_post[0], re_post[3]]
        diffs = compare_thread_ledgers(oe, re_pre)["diffs"]
        self.assertGreaterEqual(len(diffs), 2)
        self.assertEqual(diffs[0]["orig"], "sub:new_connection_event")
        self.assertEqual(diffs[0]["reb"], "GraphwarSoldierManager::new")

    def test_thread_difference_includes_context_and_both_lengths(self):
        orig = orig_rx_triple(0, phase="start", polling_rx=False)
        orig += orig_rx_triple(3, phase="start", polling_rx=False)
        orig.append(orig_ev(6, "0x3c48e1", "GraphwarShotCalculator::calculate_function"))
        reb = [reb_ev(0, "HashSet<u32> @ GraphwarShotCalculator::calculate_function", phase="exit")]
        reb[0]["payload"] = "unrelated session text"
        for role in ("server#1", "search#1"):
            with self.assertRaises(ValueError) as ctx:
                checked_thread("test", role, {"ledgers": {role: {"events": orig}}},
                               {"ledgers": {role: {"events": reb}}})
            msg = str(ctx.exception)
            self.assertIn("original count=7 sha=", msg)
            self.assertIn("rebuilt count=1 sha=", msg)
            self.assertIn("5 regex::DfaCache phase=start site=0x778605", msg)
            self.assertIn("6 ShotCalculator::seen", msg)
            self.assertIn("0 ShotCalculator::seen phase=exit site=0x1000", msg)
            self.assertNotIn(reb[0]["payload"], msg)

    def test_control_b_missing_overlimit_regex_triple_detected(self):
        oe = [
            orig_ev(0, "0x3c48e1", "GraphwarShotCalculator::calculate_function"),
            orig_ev(1, "0x783dc6", "fn_0x783d10"),
            orig_ev(2, "0x778605", "fn_0x7785b0"),
            orig_ev(3, "0x778605", "fn_0x7785b0"),
            orig_ev(4, "0x3c48e1", "GraphwarShotCalculator::calculate_function"),
        ]
        re_with_parse = [
            reb_ev(0, "HashSet<u32> @ GraphwarShotCalculator::calculate_function"),
            reb_ev(1, "HashMap<Arc<str>, regex_automata::util::primitives::SmallIndex> @ GroupInfoInner"),
            reb_ev(2, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid"),
            reb_ev(3, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid"),
            reb_ev(4, "HashSet<u32> @ GraphwarShotCalculator::calculate_function"),
        ]
        self.assertEqual(compare_thread_ledgers(oe, re_with_parse)["diffs"], [])

        re_const_only = [re_with_parse[0], re_with_parse[4]]
        diffs = compare_thread_ledgers(oe, re_const_only)["diffs"]
        self.assertEqual(len(diffs), 4)
        self.assertEqual(diffs[0]["orig"], "regex::GroupInfo")
        self.assertEqual(diffs[0]["reb"], "ShotCalculator::seen")

    def test_debug_server_constructors_require_exact_symbols(self):
        # Reverse the constructor addresses and include non-owning lookalikes.
        names = [
            "<gw2_rebuild::graphwar_module_container::GraphwarModuleContainer>::new",
            "<gw2_rebuild::graphwar_event_handler::GraphwarEventHandler>::new",
            "<gw2_rebuild::graphwar_backend::GraphwarBackend>::resubscribe_to_events",
        ]
        names.extend([names[0] + "::{closure#0}", names[1].replace("gw2_rebuild", "other")])
        symbols = "".join(
            f"{i:016x} 0000000000000020 t {name}\n" for i, name in enumerate(names, 1)
        )
        with patch("hashmap_order_static.subprocess.check_output", return_value=symbols):
            _, _, hooks, _ = resolve_rebuilt_rs_sites(Path("dummy.so"))
        self.assertEqual(hooks, [
            {"addr": 1, "tag": "ModuleContainer::new"},
            {"addr": 2, "tag": "EventHandler::new"},
        ])
        self.assertTrue(canonical_reb(reb_ev(0, "LocalKey::try_with"), []).startswith("REB:"))
        self.assertEqual(canonical_reb(
            dict(reb_ev(0, "LocalKey::try_with"), ctor=hooks[0]["tag"]), []
        ), "ModuleContainer::new")

    def test_debug_lazy_tables_need_the_complete_type_and_direct_loader(self):
        table = ("<std::collections::hash::map::HashMap<godot_ffi::extras::lazy_keys::ClassMethodKey, "
                 "godot_ffi::toolbox::ClassMethodBind>>::new")
        game = "<gw2_rebuild::graphwar_game_client::GraphwarGameClient>::new"

        def tag(*frames, phase="pre_dlopen"):
            return canonical_reb(reb_ev(0, simplify_rebuilt_stack(list(frames)), phase=phase), [])

        for name in ("Core", "Servers", "Scene", "Editor"):
            load = f"<godot_ffi::gen::table_{name.lower()}_classes::Class{name}MethodTable>::load"
            self.assertEqual(tag(table, load), "gdext_internal")
            self.assertNotEqual(tag(table, load, phase="m1"), "gdext_internal")
            for frames in (
                [table], [load], [table, game, load], [table, load + "::other"],
                [table.replace("ClassMethodBind", "ClassMethodBody"), load],
                [table.replace("ClassMethodKey", "ClassMethodVal"), load],
                ["<std::collections::hash::map::HashMap<u32, u32>>::new", table, load],
            ):
                self.assertNotEqual(tag(*frames), "gdext_internal")

    def test_debug_live_fields_need_their_own_default_frame(self):
        owner = ("<gw2_rebuild::_scaffold::live_client_diagnostics::LiveClientDiagnostics "
                 "as core::default::Default>::default")
        noise = "<godot_ffi::toolbox::manual_init_cell::ManualInitCell<T>>::get_unchecked"
        game = "<gw2_rebuild::graphwar_game_client::GraphwarGameClient>::new"

        def tag(frames):
            return canonical_reb(reb_ev(0, simplify_rebuilt_stack(frames)), [])

        for ty in ("set::HashSet<u16>", "map::HashMap<alloc::string::String, u32>", "map::HashMap<u32, u32>"):
            kind = f"<std::collections::hash::{ty} as core::default::Default>::default"
            self.assertEqual(tag([noise, kind, owner]), "dev_diagnostic")
            self.assertNotEqual(tag([noise, kind]), "dev_diagnostic")
            self.assertNotEqual(tag([kind, game, owner]), "dev_diagnostic")
            self.assertNotEqual(tag([owner, kind]), "dev_diagnostic")
            self.assertNotEqual(tag([kind.replace(">::default", ">::other"), owner]), "dev_diagnostic")
            wrong = ty.replace("u32", "u64").replace("u16", "u32")
            self.assertNotEqual(tag([kind.replace(ty, wrong), noise, owner]), "dev_diagnostic")

    def test_path_grid_uses_collection_types_in_the_same_caller(self):
        module = "gw2_rebuild::graphwar_path_calculator::"
        caller = f"<{module}GraphwarPathCalculator>::calculate_paths"
        orig = [orig_ev(i, site, caller) for i, site in enumerate(("0x46759f", "0x4676c4", "0x467858"))]

        def row(i, kind):
            fn = f"<std::collections::hash::{kind}>::new"
            return reb_ev(i, simplify_rebuilt_stack([fn, caller]))

        for key in (module + "V32", "(i32, i32)"):
            actual = [row(0, "map::HashMap<u32, alloc::vec::Vec<u32>>"),
                      row(1, f"map::HashMap<{key}, u32>"), row(2, f"set::HashSet<{key}>")]
            self.assertEqual(compare_thread_ledgers(orig, actual)["diffs"], [])
            inner = caller.removesuffix("s")
            for i in (1, 2):
                item = actual[i]
                item["label"] = item["label"].replace(
                    ">::calculate_paths", ">::calculate_path <- <GraphwarPlanePosManager>::get_all_positions"
                )
            self.assertEqual(compare_thread_ledgers(orig, actual)["diffs"], [])
            for invalid in (inner, inner + "_other"):
                bad = reb_ev(0, simplify_rebuilt_stack([
                    "<std::collections::hash::map::HashMap<u32, alloc::vec::Vec<u32>>>::new", invalid,
                ]))
                self.assertFalse(canonical_reb(bad, []).startswith("PathCalculator::"))
            impostor = dict(actual[1], label=actual[1]["label"].replace("calculate_path ", "calculate_path_extra "))
            self.assertNotEqual(canonical_reb(impostor, []), "PathCalculator::occupants")
            swapped = [actual[0], actual[2], actual[1]]
            self.assertEqual(len(compare_thread_ledgers(orig, swapped)["diffs"]), 2)
            actual[0] = row(0, "map::HashMap<u32, bool>")
            self.assertEqual(len(compare_thread_ledgers(orig, actual)["diffs"]), 1)

    def test_multi_map_field_order_swaps_detected(self):
        oe_ban = [orig_ev(0, "0x4503aa", "game_server_thread", delta=2)]
        re_ban_ok = [
            reb_ev(0, "HashSet<net::ip_addr::IpAddr> @ <GraphwarBanList>::new"),
            reb_ev(1, "HashMap<u32, net::ip_addr::IpAddr> @ <GraphwarBanList>::new"),
        ]
        self.assertEqual(compare_thread_ledgers(oe_ban, re_ban_ok)["diffs"], [])
        self.assertEqual(len(compare_thread_ledgers(oe_ban, [re_ban_ok[1], re_ban_ok[0]])["diffs"]), 2)

        oe_conn = [orig_ev(0, "0x522a3a", "Rc::new_cyclic(GraphwarServerConnectionHandler)", delta=2)]
        re_conn_ok = [
            reb_ev(0, "HashMap<u32, ConnectionInfo<TcpStream>> @ <GraphwarServerConnectionHandler>::new"),
            reb_ev(1, "HashMap<u32, u32> @ <GraphwarServerConnectionHandler>::new"),
        ]
        self.assertEqual(compare_thread_ledgers(oe_conn, re_conn_ok)["diffs"], [])
        self.assertEqual(len(compare_thread_ledgers(oe_conn, [re_conn_ok[1], re_conn_ok[0]])["diffs"]), 2)

        oe_life = [
            orig_ev(0, "0x523e3e", "Rc::new_cyclic(GraphwarLifeManager)"),
            orig_ev(1, "0x523e98", "Rc::new_cyclic(GraphwarLifeManager)"),
        ]
        re_life_ok = [
            reb_ev(0, "HashMap<u32, bool> @ <GraphwarLifeData>::new"),
            reb_ev(1, "HashMap<u32, u32> @ <GraphwarLifeData>::new"),
        ]
        self.assertEqual(compare_thread_ledgers(oe_life, re_life_ok)["diffs"], [])
        self.assertEqual(len(compare_thread_ledgers(oe_life, [re_life_ok[1], re_life_ok[0]])["diffs"]), 2)

        oe_ent = [orig_ev(0, "0x4b4047", "EntityDrawer::init", delta=5)]
        re_ent_ok = [
            reb_ev(0, "HashMap<u32, f64> @ <EntityDrawer as IControl>::init"),
            reb_ev(1, "HashMap<u32, gd::Gd<gd::Sprite2D>> @ <EntityDrawer as IControl>::init"),
            reb_ev(2, "HashMap<u32, gd::Gd<gd::Sprite2D>> @ <EntityDrawer as IControl>::init"),
            reb_ev(3, "HashMap<u32, gd::Gd<gd::Sprite2D>> @ <EntityDrawer as IControl>::init"),
            reb_ev(4, "HashMap<u32, gd::Gd<gd::RichTextLabel>> @ <EntityDrawer as IControl>::init"),
        ]
        self.assertEqual(compare_thread_ledgers(oe_ent, re_ent_ok)["diffs"], [])
        self.assertNotEqual(compare_thread_ledgers(oe_ent, list(reversed(re_ent_ok)))["diffs"], [])

        oe_tex = [
            orig_ev(0, "0x4c91cd", "GraphwarTextureLoader::new"),
            orig_ev(1, "0x4ce6db", "GraphwarTextureLoader::new"),
        ]
        re_tex_ok = [
            reb_ev(0, "HashMap<AxisMode, gd::Gd<gd::Texture2D>> @ <GraphwarTextureLoader>::load_with_slot"),
            reb_ev(1, "HashMap<ChatTextures, gd::Gd<gd::Texture2D>> @ <GraphwarTextureLoader>::load_with_slot"),
        ]
        self.assertEqual(compare_thread_ledgers(oe_tex, re_tex_ok)["diffs"], [])
        self.assertEqual(len(compare_thread_ledgers(oe_tex, [re_tex_ok[1], re_tex_ok[0]])["diffs"]), 2)

    def test_string_catalog_is_offline_and_texture_handles_are_live(self):
        catalog = reb_ev(0, "HashMap<AxisMode, String> @ <TextureCatalog<_>>::load_with::<<TextureCatalog>::paths>")
        expected = orig_ev(0, "0x4c91cd", "GraphwarTextureLoader::new")
        live = reb_ev(1, "HashMap<AxisMode, gd::Gd<gd::Texture2D>> @ <GraphwarTextureLoader>::new")
        result = compare_main_ledger([expected], [catalog, live])
        self.assertEqual(result["dev_diag_count"], 1)
        self.assertEqual(result["diffs"], [])
        self.assertTrue(compare_main_ledger([expected], [catalog])["diffs"])
        self.assertTrue(compare_main_ledger([expected], [live, live])["diffs"])

    def test_regex_map_type_prefix_precedence(self):
        ev = reb_ev(
            0,
            "HashMap<regex_automata::util::determinize::state::State, regex_automata::hybrid::id::LazyStateID> @ "
            "regex_automata::util::captures::GroupInfoInner::new",
        )
        self.assertEqual(canonical_reb(ev, []), "regex::DfaCache")

    def test_main_resubscribe_vs_deterministic_sub_and_dev_diag(self):
        oe = [
            orig_ev(0, "0x8bbfc2", "fn_0x8bbf90"),
            orig_ev(1, "0x3a28b1", "GraphwarRootNode::init"),
            orig_ev(2, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [tick_event]", ev="tick_event", resub=False),
            orig_ev(3, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [pos_info_event]", ev="pos_info_event", resub=False),
            orig_ev(4, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [tick_event]", ev="tick_event", resub=True),
            orig_ev(5, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [pos_info_event]", ev="pos_info_event", resub=True),
            orig_ev(6, "0x4ad3b9", "GraphwarLevelManager::new"),
        ]
        re_ok = [
            reb_ev(0, "HashMap<String, u16> @ <godot_core::meta::class_id::ClassIdCache>::new"),
            reb_ev(1, "HashMap<String, gd::Gd<gd::Control>> @ set_global_logger <- <GraphwarRootNode>"),
            reb_ev(2, "<GraphwarEventHandler>::subscribe_to_event", ev="tick_event", resub=False),
            reb_ev(3, "<GraphwarEventHandler>::subscribe_to_event", ev="pos_info_event", resub=False),
            reb_ev(4, "<GraphwarEventHandler>::subscribe_to_event", ev="pos_info_event", resub=True),
            reb_ev(5, "<GraphwarEventHandler>::subscribe_to_event", ev="tick_event", resub=True),
            reb_ev(6, "HashMap<String, LevelData> @ <GraphwarLevelManager>::new"),
        ]
        res = compare_main_ledger(oe, re_ok, strict_main=True)
        self.assertEqual(res["diffs"], [])
        self.assertEqual(res["resub_perm_blocks"], 1)

        re_bad_det = copy.deepcopy(re_ok)
        re_bad_det[2]["ev"], re_bad_det[3]["ev"] = re_bad_det[3]["ev"], re_bad_det[2]["ev"]
        self.assertEqual(len(compare_main_ledger(oe, re_bad_det, strict_main=True)["diffs"]), 2)

        re_bad_sub = copy.deepcopy(re_ok)
        re_bad_sub[4]["ev"] = "life_info_event"
        self.assertNotEqual(compare_main_ledger(oe, re_bad_sub, strict_main=True)["diffs"], [])

        re_dev = copy.deepcopy(re_ok)
        re_dev.insert(2, reb_ev(2, "HashMap<usize, RootNodeDiagnostics> @ ROOT_DIAGNOSTICS::__rust_std_internal_init_fn"))
        dev_res = compare_main_ledger(oe, re_dev, strict_main=False)
        self.assertEqual(dev_res["diffs"], [])
        self.assertEqual(dev_res["dev_diag_count"], 1)
        strict_res = compare_main_ledger(oe, re_dev, strict_main=True)
        self.assertEqual(len(strict_res["diffs"]), 1)

    def test_tier3_polling_regex_validation(self):
        oe = [
            orig_ev(0, "0x3a28b1", "GraphwarRootNode::init", phase="pre_dlopen"),
            *orig_rx_triple(1, phase="m1_play_active", polling_rx=True),
            orig_ev(4, "0x479014", "BotData::new", phase="m2_setup_joined"),
        ]
        re_extra_rx = [
            reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase="pre_dlopen"),
            *reb_rx_triple(1, phase="m1_play_active", polling_rx=True),
            *reb_rx_triple(4, phase="m1_play_active", polling_rx=True),
            reb_ev(7, "HashMap<u32, SoldierBotData> @ <BotData>::new", phase="m2_setup_joined"),
        ]
        polling = frozenset({"m1_play_active"})
        ok = compare_main_ledger(oe, re_extra_rx, strict_main=True, allowed_polling_phases=polling)
        self.assertEqual(ok["diffs"], [])
        self.assertEqual((ok["orig_non_regex_biz"], ok["reb_non_regex_biz"]), (2, 2))
        self.assertEqual((ok["orig_regex_triples"], ok["reb_regex_triples"]), (1, 2))
        self.assertEqual((ok["orig_polling_regex_triples"], ok["reb_polling_regex_triples"]), (1, 2))

        # Missing non-regex business container (BotData::new) MUST fail even with polling allowed.
        re_missing_biz = re_extra_rx[:-1]
        self.assertNotEqual(
            compare_main_ledger(oe, re_missing_biz, strict_main=True, allowed_polling_phases=polling)["diffs"],
            [],
        )

        # Without allowed_polling_phases, exact regex positioning and counts are enforced.
        re_exact = re_extra_rx[:4] + [reb_ev(4, "HashMap<u32, SoldierBotData> @ <BotData>::new", phase="m2_setup_joined")]
        strict_ok = compare_main_ledger(oe, re_exact, strict_main=True)
        self.assertEqual(strict_ok["diffs"], [])
        self.assertEqual((strict_ok["orig_biz"], strict_ok["reb_biz"]), (5, 5))
        self.assertEqual((strict_ok["orig_non_regex_biz"], strict_ok["reb_non_regex_biz"]), (2, 2))
        self.assertEqual((strict_ok["orig_regex_triples"], strict_ok["reb_regex_triples"]), (1, 1))
        self.assertNotEqual(compare_main_ledger(oe, re_extra_rx, strict_main=True)["diffs"], [])

    # ------------------------------------------------------------------ D3 mandatory 5 controls
    def test_d3_control_1_startup_phase_triple_must_fail(self):
        for startup_phase in ("pre_dlopen", "boot_ready"):
            for polling_rx_flag in (False, True):
                oe = [
                    orig_ev(0, "0x3a28b1", "GraphwarRootNode::init", phase=startup_phase),
                    orig_ev(1, "0x4ad3b9", "GraphwarLevelManager::new", phase=startup_phase),
                ]
                re_injected = [
                    reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase=startup_phase),
                    *reb_rx_triple(1, phase=startup_phase, polling_rx=polling_rx_flag),
                    reb_ev(4, "HashMap<String, LevelData> @ <GraphwarLevelManager>::new", phase=startup_phase),
                ]
                res = compare_main_ledger(
                    oe, re_injected, strict_main=True, allowed_polling_phases={"m1_play_active"},
                )
                self.assertEqual(res["reb_polling_regex_triples"], 0)
                self.assertNotEqual(res["diffs"], [], f"startup triple in {startup_phase} (rx={polling_rx_flag}) was stripped!")

        # Explicitly passing a startup phase in allowed_polling_phases is forbidden.
        for bad_phase in ("pre_dlopen", "boot_ready"):
            with self.assertRaises(ValueError):
                strip_validated_regex_triples([], role="main", allowed_polling_phases={bad_phase})

    def test_d3_control_2_non_polling_business_phase_and_caller_must_fail(self):
        # 2a: Complete triple inserted in non-polling business phases (even if polling_rx=True).
        for biz_phase in ("m1_setup_joined", "m1_start_pressed", "m1_endgame_popup", "m2_start_pressed"):
            oe = [
                orig_ev(0, "0x3a28b1", "GraphwarRootNode::init", phase=biz_phase),
                orig_ev(1, "0x479014", "BotData::new", phase=biz_phase),
            ]
            re_injected = [
                reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase=biz_phase),
                *reb_rx_triple(1, phase=biz_phase, polling_rx=True),
                reb_ev(4, "HashMap<u32, SoldierBotData> @ <BotData>::new", phase=biz_phase),
            ]
            res = compare_main_ledger(
                oe, re_injected, strict_main=True, allowed_polling_phases={"m1_play_active"},
            )
            self.assertEqual(res["reb_polling_regex_triples"], 0)
            self.assertNotEqual(res["diffs"], [], f"non-polling phase {biz_phase} triple was stripped!")

        # 2b: Complete triple inserted INSIDE m1_play_active from non-polling business caller (polling_rx=False).
        oe_biz = [
            orig_ev(0, "0x3a28b1", "GraphwarRootNode::init", phase="m1_play_active"),
            orig_ev(1, "0x479014", "BotData::new", phase="m1_play_active"),
        ]
        re_biz_rx = [
            reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase="m1_play_active"),
            *reb_rx_triple(1, phase="m1_play_active", polling_rx=False),
            reb_ev(4, "HashMap<u32, SoldierBotData> @ <BotData>::new", phase="m1_play_active"),
        ]
        res_biz = compare_main_ledger(
            oe_biz, re_biz_rx, strict_main=True, allowed_polling_phases={"m1_play_active"},
        )
        self.assertEqual(res_biz["reb_polling_regex_triples"], 0)
        self.assertNotEqual(res_biz["diffs"], [], "business caller (polling_rx=False) triple inside m1_play_active was stripped!")

        # 2c: Non-main thread role MUST NEVER strip.
        seq_thread = [
            (0, "regex::GroupInfo", "m1_play_active", True),
            (1, "regex::DfaCache", "m1_play_active", True),
            (2, "regex::DfaCache", "m1_play_active", True),
        ]
        for non_main_role in ("server#1", "search#1"):
            kept, total_t, stripped_t, errs = strip_validated_regex_triples(
                seq_thread, role=non_main_role, allowed_polling_phases={"m1_play_active"},
            )
            self.assertEqual(errs, [])
            self.assertEqual((total_t, stripped_t, len(kept)), (1, 0, 3))

        # 2d: Legacy 3-tuples without polling_rx proof fail-closed (never stripped).
        legacy_seq = [
            (0, "regex::GroupInfo", "m1_play_active"),
            (1, "regex::DfaCache", "m1_play_active"),
            (2, "regex::DfaCache", "m1_play_active"),
        ]
        kept, total_t, stripped_t, errs = strip_validated_regex_triples(
            legacy_seq, role="main", allowed_polling_phases={"m1_play_active"},
        )
        self.assertEqual(errs, [])
        self.assertEqual((total_t, stripped_t, len(kept)), (1, 0, 3))

    def test_d3_control_3_incomplete_and_extra_element_triple_must_fail(self):
        polling = frozenset({"m1_play_active"})
        oe = [
            orig_ev(0, "0x3a28b1", "GraphwarRootNode::init", phase="m1_play_active"),
            *orig_rx_triple(1, phase="m1_play_active", polling_rx=True),
            orig_ev(4, "0x479014", "BotData::new", phase="m1_play_active"),
        ]

        # 3a: Missing 3rd element ([GroupInfo, DfaCache]).
        re_missing_3rd = [
            reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase="m1_play_active"),
            *reb_rx_triple(1, phase="m1_play_active", polling_rx=True)[:2],
            reb_ev(3, "HashMap<u32, SoldierBotData> @ <BotData>::new", phase="m1_play_active"),
        ]
        res_a = compare_main_ledger(oe, re_missing_3rd, strict_main=True, allowed_polling_phases=polling)
        self.assertEqual(res_a["reb_polling_regex_triples"], 0)
        self.assertTrue(any("malformed:" in d["reb"] for d in res_a["diffs"]))

        # 3b: Extra trailing 4th DfaCache element.
        re_extra_dfa = [
            reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase="m1_play_active"),
            *reb_rx_triple(1, phase="m1_play_active", polling_rx=True),
            reb_ev(4, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid",
                   phase="m1_play_active", polling_rx=True),
            reb_ev(5, "HashMap<u32, SoldierBotData> @ <BotData>::new", phase="m1_play_active"),
        ]
        res_b = compare_main_ledger(oe, re_extra_dfa, strict_main=True, allowed_polling_phases=polling)
        self.assertEqual(res_b["reb_polling_regex_triples"], 0)
        self.assertTrue(any("malformed:regex::DfaCache" in d["reb"] for d in res_b["diffs"]))
        kept_b, valid_b, stripped_b, errs_b = strip_validated_regex_triples(
            [
                (1, "regex::GroupInfo", "m1_play_active", True),
                (2, "regex::DfaCache", "m1_play_active", True),
                (3, "regex::DfaCache", "m1_play_active", True),
                (4, "regex::DfaCache", "m1_play_active", True),
            ],
            role="main", allowed_polling_phases=polling,
        )
        self.assertEqual((len(kept_b), valid_b, stripped_b), (4, 0, 0))
        self.assertTrue(any("malformed:regex::DfaCache" in e["reb"] for e in errs_b))

        # 3c: Extra leading GroupInfo element MUST NOT strip ANY element of the malformed burst.
        re_extra_grp = [
            reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase="m1_play_active"),
            reb_ev(1, "HashMap<Arc<str>, regex_automata::util::primitives::SmallIndex> @ GroupInfoInner",
                   phase="m1_play_active", polling_rx=True),
            *reb_rx_triple(2, phase="m1_play_active", polling_rx=True),
            reb_ev(5, "HashMap<u32, SoldierBotData> @ <BotData>::new", phase="m1_play_active"),
        ]
        res_c = compare_main_ledger(oe, re_extra_grp, strict_main=True, allowed_polling_phases=polling)
        self.assertEqual(res_c["reb_polling_regex_triples"], 0)
        self.assertTrue(any("malformed:regex::GroupInfo" in d["reb"] for d in res_c["diffs"]))
        kept_c, valid_c, stripped_c, errs_c = strip_validated_regex_triples(
            [
                (1, "regex::GroupInfo", "m1_play_active", True),
                (2, "regex::GroupInfo", "m1_play_active", True),
                (3, "regex::DfaCache", "m1_play_active", True),
                (4, "regex::DfaCache", "m1_play_active", True),
            ],
            role="main", allowed_polling_phases=polling,
        )
        self.assertEqual((len(kept_c), valid_c, stripped_c), (4, 0, 0))
        self.assertTrue(any("malformed:regex::GroupInfo" in e["reb"] for e in errs_c))

        # 3f: Blank/whitespace phase in allowed_polling_phases is forbidden.
        for bad_allowed in ({""}, {"   "}):
            with self.assertRaises(ValueError):
                strip_validated_regex_triples([], role="main", allowed_polling_phases=bad_allowed)

        # 3g: Regex triple flagged resub=True inside a resubscribe block MUST NOT be stripped.
        oe_resub = [
            orig_ev(0, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [tick_event]",
                    ev="tick_event", resub=True, phase="m1_play_active"),
            orig_ev(1, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [pos_info_event]",
                    ev="pos_info_event", resub=True, phase="m1_play_active"),
        ]
        re_resub_rx = [
            reb_ev(0, "<GraphwarEventHandler>::subscribe_to_event",
                   ev="tick_event", resub=True, phase="m1_play_active"),
            *[dict(ev, resub=True) for ev in reb_rx_triple(1, phase="m1_play_active", polling_rx=True)],
            reb_ev(4, "<GraphwarEventHandler>::subscribe_to_event",
                   ev="pos_info_event", resub=True, phase="m1_play_active"),
        ]
        res_resub = compare_main_ledger(oe_resub, re_resub_rx, strict_main=True, allowed_polling_phases=polling)
        self.assertEqual(res_resub["reb_polling_regex_triples"], 0)
        self.assertNotEqual(res_resub["diffs"], [])

        # 3d: Mixed polling_rx caller context inside one triple.
        re_mixed = [
            reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase="m1_play_active"),
            reb_ev(1, "HashMap<Arc<str>, regex_automata::util::primitives::SmallIndex> @ GroupInfoInner",
                   phase="m1_play_active", polling_rx=True),
            reb_ev(2, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid",
                   phase="m1_play_active", polling_rx=True),
            reb_ev(3, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid",
                   phase="m1_play_active", polling_rx=False),
            reb_ev(4, "HashMap<u32, SoldierBotData> @ <BotData>::new", phase="m1_play_active"),
        ]
        res_d = compare_main_ledger(oe, re_mixed, strict_main=True, allowed_polling_phases=polling)
        self.assertEqual(res_d["reb_polling_regex_triples"], 0)
        self.assertTrue(any("mixed_polling_ctx:" in d["reb"] for d in res_d["diffs"]))

        # 3e: Non-consecutive ordinals (e.g. hidden gdext/diag map interleaved inside triple).
        re_gap_ord = [
            reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase="m1_play_active"),
            reb_ev(1, "HashMap<Arc<str>, regex_automata::util::primitives::SmallIndex> @ GroupInfoInner",
                   phase="m1_play_active", polling_rx=True),
            reb_ev(2, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid",
                   phase="m1_play_active", polling_rx=True),
            reb_ev(3, "HashMap<String, u16> @ <godot_core::meta::class_id::ClassIdCache>::new",
                   phase="m1_play_active", polling_rx=True),
            reb_ev(4, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid",
                   phase="m1_play_active", polling_rx=True),
            reb_ev(5, "HashMap<u32, SoldierBotData> @ <BotData>::new", phase="m1_play_active"),
        ]
        res_e = compare_main_ledger(oe, re_gap_ord, strict_main=True, allowed_polling_phases=polling)
        self.assertEqual(res_e["reb_polling_regex_triples"], 0)
        self.assertTrue(any("non_consecutive:" in d["reb"] for d in res_e["diffs"]))

    def test_d3_control_4_cross_phase_triple_must_fail(self):
        polling = frozenset({"m1_play_active"})
        oe = [
            orig_ev(0, "0x3a28b1", "GraphwarRootNode::init", phase="m1_start_pressed"),
            orig_ev(1, "0x479014", "BotData::new", phase="m1_endgame_popup"),
        ]
        # 4a: Straddling entry into polling phase (m1_start_pressed -> m1_play_active).
        re_enter = [
            reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase="m1_start_pressed"),
            reb_ev(1, "HashMap<Arc<str>, regex_automata::util::primitives::SmallIndex> @ GroupInfoInner",
                   phase="m1_start_pressed", polling_rx=True),
            reb_ev(2, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid",
                   phase="m1_play_active", polling_rx=True),
            reb_ev(3, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid",
                   phase="m1_play_active", polling_rx=True),
            reb_ev(4, "HashMap<u32, SoldierBotData> @ <BotData>::new", phase="m1_endgame_popup"),
        ]
        res_enter = compare_main_ledger(oe, re_enter, strict_main=True, allowed_polling_phases=polling)
        self.assertEqual(res_enter["reb_polling_regex_triples"], 0)
        self.assertTrue(any("cross_phase:" in d["reb"] for d in res_enter["diffs"]))

        # 4b: Straddling exit out of polling phase (m1_play_active -> m1_endgame_popup).
        re_exit = [
            reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase="m1_start_pressed"),
            reb_ev(1, "HashMap<Arc<str>, regex_automata::util::primitives::SmallIndex> @ GroupInfoInner",
                   phase="m1_play_active", polling_rx=True),
            reb_ev(2, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid",
                   phase="m1_play_active", polling_rx=True),
            reb_ev(3, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid",
                   phase="m1_endgame_popup", polling_rx=True),
            reb_ev(4, "HashMap<u32, SoldierBotData> @ <BotData>::new", phase="m1_endgame_popup"),
        ]
        res_exit = compare_main_ledger(oe, re_exit, strict_main=True, allowed_polling_phases=polling)
        self.assertEqual(res_exit["reb_polling_regex_triples"], 0)
        self.assertTrue(any("cross_phase:" in d["reb"] for d in res_exit["diffs"]))

    def test_d3_control_5_legal_polling_frame_difference_must_pass(self):
        # Mirrors real p3_bot_case1: deterministic m1_start_pressed triples, variable polling
        # triples interleaved around 2 business FunctionInfo triples inside m1_play_active,
        # and deterministic m2_start_pressed triples.
        polling = frozenset({"m1_play_active"})
        oe = [
            orig_ev(0, "0x3a28b1", "GraphwarRootNode::init", phase="pre_dlopen"),
            *orig_rx_triple(1, phase="m1_start_pressed", polling_rx=False),
            *orig_rx_triple(4, phase="m1_start_pressed", polling_rx=True),
            *orig_rx_triple(7, phase="m1_play_active", polling_rx=True),
            *orig_rx_triple(10, phase="m1_play_active", polling_rx=False),
            *orig_rx_triple(13, phase="m1_play_active", polling_rx=False),
            *orig_rx_triple(16, phase="m1_play_active", polling_rx=True),
            orig_ev(19, "0x517794", "GraphwarGameClient::new", phase="m2_create_game_pressed"),
            *orig_rx_triple(20, phase="m2_start_pressed", polling_rx=False),
        ]
        re_legal = [
            reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase="pre_dlopen"),
            *reb_rx_triple(1, phase="m1_start_pressed", polling_rx=False),
            *reb_rx_triple(4, phase="m1_start_pressed", polling_rx=True),
            *reb_rx_triple(7, phase="m1_play_active", polling_rx=True),
            *reb_rx_triple(10, phase="m1_play_active", polling_rx=True),
            *reb_rx_triple(13, phase="m1_play_active", polling_rx=False),
            *reb_rx_triple(16, phase="m1_play_active", polling_rx=True),
            *reb_rx_triple(19, phase="m1_play_active", polling_rx=False),
            *reb_rx_triple(22, phase="m1_play_active", polling_rx=True),
            *reb_rx_triple(25, phase="m1_play_active", polling_rx=True),
            reb_ev(28, "HashMap<Discriminant<GraphwarEvent>, ...> @ <GraphwarEventHandler>::new",
                   phase="m2_create_game_pressed"),
            *reb_rx_triple(29, phase="m2_start_pressed", polling_rx=False),
        ]
        ok = compare_main_ledger(oe, re_legal, strict_main=True, allowed_polling_phases=polling)
        self.assertEqual(ok["diffs"], [])
        self.assertEqual((ok["orig_non_regex_biz"], ok["reb_non_regex_biz"]), (2, 2))
        self.assertEqual((ok["orig_regex_triples"], ok["reb_regex_triples"]), (7, 10))
        self.assertEqual((ok["orig_polling_regex_triples"], ok["reb_polling_regex_triples"]), (2, 5))

        # Dropping one business FunctionInfo triple inside m1_play_active MUST still fail.
        re_drop_biz_rx = re_legal[:19] + re_legal[22:]
        self.assertNotEqual(
            compare_main_ledger(oe, re_drop_biz_rx, strict_main=True, allowed_polling_phases=polling)["diffs"],
            [],
        )

        # Flipping caller context on a retained m1_start_pressed triple MUST fail.
        re_flip_ctx = copy.deepcopy(re_legal)
        for k in range(4, 7):
            re_flip_ctx[k]["polling_rx"] = False
        self.assertNotEqual(
            compare_main_ledger(oe, re_flip_ctx, strict_main=True, allowed_polling_phases=polling)["diffs"],
            [],
        )

    def test_d3_phase_teleportation_must_fail(self):
        polling = frozenset({"m1_play_active"})
        # 1. Teleporting a retained polling_rx=True triple across a stripped polling window
        #    (m1_start_pressed -> m1_endgame_popup) MUST fail loudly.
        oe = [
            orig_ev(0, "0x3a28b1", "GraphwarRootNode::init", phase="pre_dlopen"),
            *orig_rx_triple(1, phase="m1_start_pressed", polling_rx=True),
            *orig_rx_triple(4, phase="m1_play_active", polling_rx=True),
            orig_ev(7, "0x517794", "GraphwarGameClient::new", phase="m2_create_game_pressed"),
        ]
        re_teleported = [
            reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase="pre_dlopen"),
            *reb_rx_triple(1, phase="m1_play_active", polling_rx=True),
            *reb_rx_triple(4, phase="m1_endgame_popup", polling_rx=True),
            reb_ev(7, "HashMap<Discriminant<GraphwarEvent>, ...> @ <GraphwarEventHandler>::new",
                   phase="m2_create_game_pressed"),
        ]
        res_tp = compare_main_ledger(oe, re_teleported, strict_main=True, allowed_polling_phases=polling)
        self.assertNotEqual(res_tp["diffs"], [], "Teleported polling_rx=True triple into m1_endgame_popup silently passed!")

        # 2. Teleporting a retained polling_rx=True triple into pre_dlopen startup phase MUST fail.
        re_tp_startup = copy.deepcopy(re_teleported)
        for k in range(4, 7):
            re_tp_startup[k]["phase"] = "pre_dlopen"
        self.assertNotEqual(
            compare_main_ledger(oe, re_tp_startup, strict_main=True, allowed_polling_phases=polling)["diffs"],
            [],
        )

        # 3. Teleporting a retained business (polling_rx=False) triple into startup phase MUST fail.
        oe_biz = [
            orig_ev(0, "0x3a28b1", "GraphwarRootNode::init", phase="pre_dlopen"),
            *orig_rx_triple(1, phase="m1_start_pressed", polling_rx=False),
            orig_ev(4, "0x517794", "GraphwarGameClient::new", phase="m2_create_game_pressed"),
        ]
        for bad_startup in ("pre_dlopen", "boot_ready"):
            re_biz_startup = [
                reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase="pre_dlopen"),
                *reb_rx_triple(1, phase=bad_startup, polling_rx=False),
                reb_ev(4, "HashMap<Discriminant<GraphwarEvent>, ...> @ <GraphwarEventHandler>::new",
                       phase="m2_create_game_pressed"),
            ]
            self.assertNotEqual(
                compare_main_ledger(oe_biz, re_biz_startup, strict_main=True)["diffs"],
                [],
                f"Teleported business triple into {bad_startup} silently passed!",
            )

        # 4. Legitimate -O0/-O2 1-frame shift of a non-startup business (polling_rx=False) triple
        #    between adjacent gameplay phases (m1_start_pressed <-> m1_play_active) MUST pass.
        re_adjacent_biz = [
            reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>", phase="pre_dlopen"),
            *reb_rx_triple(1, phase="m1_play_active", polling_rx=False),
            reb_ev(4, "HashMap<Discriminant<GraphwarEvent>, ...> @ <GraphwarEventHandler>::new",
                   phase="m2_create_game_pressed"),
        ]
        self.assertEqual(compare_main_ledger(oe_biz, re_adjacent_biz, strict_main=True)["diffs"], [])

    # ------------------------------------------------------------------ D1 selector & completeness tests
    def test_d1_selector_rejects_unknown_empty_malformed_duplicate_and_partial_miss(self):
        for bad in ("", "   ", ",", "p1_mid,", ",p1_mid", "p1_mid,,p2_team_swap", "p1_mid,p1_mid",
                    "nonexistent", "p1_mid,nonexistent"):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for --only={bad!r}"):
                resolve_selected_scenarios(bad, include_tier3=False)

    def test_d1_selector_rejects_tier3_without_flag_and_preserves_7_and_9_runs(self):
        for bad in ("p3_bot_case1", "p3_bot4_rematch", "p1_mid,p3_bot_case1"):
            with self.assertRaises(ValueError) as ctx:
                resolve_selected_scenarios(bad, include_tier3=False)
            self.assertIn("--include-tier3", str(ctx.exception))

        s_one = resolve_selected_scenarios("p3_bot_case1", include_tier3=True)
        self.assertEqual([s.name for s in s_one], ["p3_bot_case1"])

        default_7 = resolve_selected_scenarios(None, include_tier3=False)
        self.assertEqual(len(default_7), 7)
        full_9 = resolve_selected_scenarios(None, include_tier3=True)
        self.assertEqual(len(full_9), 9)

    def test_d1_assert_executed_matches_requested_strict_equality(self):
        specs = resolve_selected_scenarios("p1_mid,p2_team_swap", include_tier3=False)
        rows = [sample_truth_row("p1_mid"), sample_truth_row("p2_team_swap")]
        assert_executed_matches_requested(specs, rows)

        with self.assertRaises(ValueError):
            assert_executed_matches_requested(specs, [])
        with self.assertRaises(ValueError):
            assert_executed_matches_requested(specs, rows[:1])
        with self.assertRaises(ValueError):
            assert_executed_matches_requested(specs, rows + [sample_truth_row("p3_paired_turn")])
        with self.assertRaises(ValueError):
            assert_executed_matches_requested(specs, [rows[1], rows[0]])
        with self.assertRaises(ValueError):
            assert_executed_matches_requested(specs, [rows[0], rows[0]])

    def test_d1_cli_empty_and_unknown_only_exits_nonzero(self):
        for argv in (
            ["--only", "nonexistent", "--check"],
            ["--only", "p1_mid,nonexistent", "--check"],
            ["--only", "p3_bot_case1", "--check"],
            ["--only", "", "--check"],
        ):
            with self.assertRaises(SystemExit) as ctx:
                scene_main(argv)
            self.assertNotEqual(ctx.exception.code, 0)

    # ------------------------------------------------------------------ D2 write/check isolation & atomic I/O
    def test_d2_forbids_write_and_check_together_and_misplaced_paths(self):
        full_9 = scenarios_list(include_tier3=True)
        full_names = [s.name for s in full_9]
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp) / "truth.jsonl"
            tpath.write_text(
                "\n".join(json.dumps(sample_truth_row(s.name, polling=bool(s.allowed_polling_phases))) for s in full_9) + "\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                validate_cli_modes(
                    write=True, check=True, out_path=None, truth_path=None,
                    only_arg=None, requested_specs=full_9, full_suite_names=full_names, default_out=tpath,
                )
            # Even with distinct --out and --truth, --write --check is forbidden.
            with self.assertRaises(ValueError):
                validate_cli_modes(
                    write=True, check=True, out_path=Path(tmp) / "new.jsonl", truth_path=tpath,
                    only_arg=None, requested_specs=full_9, full_suite_names=full_names, default_out=tpath,
                )
            with self.assertRaises(ValueError):
                validate_cli_modes(
                    write=False, check=True, out_path=Path(tmp) / "x.jsonl", truth_path=None,
                    only_arg=None, requested_specs=full_9, full_suite_names=full_names, default_out=tpath,
                )
            with self.assertRaises(ValueError):
                validate_cli_modes(
                    write=True, check=False, out_path=None, truth_path=tpath,
                    only_arg=None, requested_specs=full_9, full_suite_names=full_names, default_out=tpath,
                )
        with self.assertRaises(SystemExit) as ctx:
            scene_main(["--write", "--check", "--include-tier3"])
        self.assertNotEqual(ctx.exception.code, 0)

    def test_d2_refuses_partial_overwrite_and_silent_shrink(self):
        default_7 = scenarios_list(include_tier3=False)
        full_9 = scenarios_list(include_tier3=True)
        full_names = [s.name for s in full_9]
        p1_only = resolve_selected_scenarios("p1_mid", include_tier3=False)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            default_truth = tmp_dir / "truth.jsonl"
            orig_content = (
                "\n".join(json.dumps(sample_truth_row(s.name, polling=bool(s.allowed_polling_phases)), sort_keys=True)
                          for s in full_9) + "\n"
            )
            default_truth.write_text(orig_content, encoding="utf-8")

            # Omitting --include-tier3 MUST NOT shrink 9-scenario truth down to 7.
            with self.assertRaises(ValueError) as ctx:
                validate_cli_modes(
                    write=True, check=False, out_path=None, truth_path=None,
                    only_arg=None, requested_specs=default_7, full_suite_names=full_names, default_out=default_truth,
                )
            self.assertIn("p3_bot_case1", str(ctx.exception))
            self.assertEqual(default_truth.read_text(encoding="utf-8"), orig_content)

            # --only targeting default truth MUST fail.
            with self.assertRaises(ValueError):
                validate_cli_modes(
                    write=True, check=False, out_path=None, truth_path=None,
                    only_arg="p1_mid", requested_specs=p1_only, full_suite_names=full_names, default_out=default_truth,
                )

            # Symlink to default truth passed as --out with --only MUST fail.
            link_path = tmp_dir / "truth_link.jsonl"
            link_path.symlink_to(default_truth)
            with self.assertRaises(ValueError):
                validate_cli_modes(
                    write=True, check=False, out_path=link_path, truth_path=None,
                    only_arg="p1_mid", requested_specs=p1_only, full_suite_names=full_names, default_out=default_truth,
                )

            # Distinct --out that ALREADY EXISTS with 9 scenarios MUST NOT be shrunk to 7.
            other_9 = tmp_dir / "other_9.jsonl"
            other_9.write_text(orig_content, encoding="utf-8")
            with self.assertRaises(ValueError):
                validate_cli_modes(
                    write=True, check=False, out_path=other_9, truth_path=None,
                    only_arg=None, requested_specs=default_7, full_suite_names=full_names, default_out=default_truth,
                )
            self.assertEqual(other_9.read_text(encoding="utf-8"), orig_content)

            # Brand-new distinct --out with --only IS allowed and leaves default_truth untouched.
            fresh_out = tmp_dir / "fresh_subset.jsonl"
            tw, tc = validate_cli_modes(
                write=True, check=False, out_path=fresh_out, truth_path=None,
                only_arg="p1_mid", requested_specs=p1_only, full_suite_names=full_names, default_out=default_truth,
            )
            self.assertEqual((tw, tc), (fresh_out, None))
            atomic_write_truth(fresh_out, [sample_truth_row("p1_mid")], requested_specs=p1_only, default_out=default_truth)
            rows_fresh, _ = load_truth_file(fresh_out)
            self.assertEqual([r["scenario"] for r in rows_fresh], ["p1_mid"])
            self.assertEqual(default_truth.read_text(encoding="utf-8"), orig_content)

            # Full 9-scenario update onto default_truth IS allowed.
            tw, tc = validate_cli_modes(
                write=True, check=False, out_path=None, truth_path=None,
                only_arg=None, requested_specs=full_9, full_suite_names=full_names, default_out=default_truth,
            )
            self.assertEqual((tw, tc), (default_truth, None))

    def test_d2_atomic_write_preserves_original_on_every_failure(self):
        full_9 = scenarios_list(include_tier3=True)
        default_7 = scenarios_list(include_tier3=False)
        rows_9 = [sample_truth_row(s.name, polling=bool(s.allowed_polling_phases)) for s in full_9]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            truth = tmp_dir / "truth.jsonl"
            sentinel_rows = [dict(r, main_orig_biz=r["main_orig_biz"] + 3, main_reb_biz=r["main_reb_biz"] + 3,
                                  main_orig_regex_triples=r["main_orig_regex_triples"] + 1,
                                  main_reb_regex_triples=r["main_reb_regex_triples"] + 1)
                             for r in rows_9]
            sentinel_bytes = (
                "\n".join(json.dumps(r, sort_keys=True) for r in sentinel_rows) + "\n"
            ).encode("utf-8")
            truth.write_bytes(sentinel_bytes)

            # 1. Crash during os.replace leaves original intact and cleans up temp file.
            def failing_replace(_src, _dst):
                raise OSError("simulated atomic rename failure")

            with self.assertRaises(OSError):
                atomic_write_truth(truth, rows_9, requested_specs=full_9, default_out=truth, replace_fn=failing_replace)
            self.assertEqual(truth.read_bytes(), sentinel_bytes)
            self.assertEqual([p.name for p in tmp_dir.iterdir()], ["truth.jsonl"])

            # 2. NaN serialization failure leaves original intact and cleans up temp file.
            nan_rows = copy.deepcopy(rows_9)
            nan_rows[0]["main_orig_biz"] = float("nan")
            with self.assertRaises(ValueError):
                atomic_write_truth(truth, nan_rows, requested_specs=full_9, default_out=truth)
            self.assertEqual(truth.read_bytes(), sentinel_bytes)
            self.assertEqual([p.name for p in tmp_dir.iterdir()], ["truth.jsonl"])

            # 3. Missing executed scenario leaves original intact.
            with self.assertRaises(ValueError):
                atomic_write_truth(truth, rows_9[:-1], requested_specs=full_9, default_out=truth)
            self.assertEqual(truth.read_bytes(), sentinel_bytes)

            # 4. Direct shrunken write (7 vs existing 9) fails and preserves original.
            with self.assertRaises(ValueError):
                atomic_write_truth(truth, rows_9[:7], requested_specs=default_7, default_out=truth)
            self.assertEqual(truth.read_bytes(), sentinel_bytes)

            # 4b. Debug/dev-diag rows targeting default_out MUST fail and preserve original.
            debug_rows = copy.deepcopy(rows_9)
            debug_rows[0]["dev_diag_count"] = 37
            debug_rows[0]["gdext_reb"] = 45
            with self.assertRaises(ValueError):
                atomic_write_truth(truth, debug_rows, requested_specs=full_9, default_out=truth)
            self.assertEqual(truth.read_bytes(), sentinel_bytes)

            # 4c. Writing debug rows to a DISTINCT --out path IS allowed.
            debug_out = tmp_dir / "debug_export.jsonl"
            atomic_write_truth(debug_out, debug_rows, requested_specs=full_9, default_out=truth)
            self.assertEqual(truth.read_bytes(), sentinel_bytes)
            debug_out.unlink()

            # 4d. Non-zero main_diffs or broken invariant rows MUST fail schema validation.
            bad_diff_rows = copy.deepcopy(rows_9)
            bad_diff_rows[0]["main_diffs"] = 1
            with self.assertRaises(ValueError):
                atomic_write_truth(truth, bad_diff_rows, requested_specs=full_9, default_out=truth)
            self.assertEqual(truth.read_bytes(), sentinel_bytes)

            bad_inv_rows = copy.deepcopy(rows_9)
            bad_inv_rows[0]["main_non_regex_biz"] += 1
            with self.assertRaises(ValueError):
                atomic_write_truth(truth, bad_inv_rows, requested_specs=full_9, default_out=truth)
            self.assertEqual(truth.read_bytes(), sentinel_bytes)

            # 4e. Directory target is rejected cleanly.
            with self.assertRaises(ValueError):
                atomic_write_truth(tmp_dir, rows_9, requested_specs=full_9, default_out=truth)
            with self.assertRaises(ValueError):
                load_truth_file(tmp_dir)

            # 5. Valid atomic write replaces cleanly with zero leftover temp files and preserves mode.
            truth.chmod(0o644)
            atomic_write_truth(truth, rows_9, requested_specs=full_9, default_out=truth)
            loaded_rows, _ = load_truth_file(truth)
            self.assertEqual(loaded_rows, rows_9)
            self.assertEqual(truth.stat().st_mode & 0o777, 0o644)
            self.assertEqual([p.name for p in tmp_dir.iterdir()], ["truth.jsonl"])

    def test_d2_independent_verify_against_truth_detects_mismatches_and_is_readonly(self):
        full_9 = scenarios_list(include_tier3=True)
        rows_9 = [sample_truth_row(s.name, polling=bool(s.allowed_polling_phases)) for s in full_9]

        with tempfile.TemporaryDirectory() as tmp:
            truth = Path(tmp) / "truth.jsonl"
            atomic_write_truth(truth, rows_9, requested_specs=full_9, default_out=truth)
            before_bytes = truth.read_bytes()

            # Exact match succeeds and does not modify truth file.
            verify_against_truth(rows_9, truth, requested_specs=full_9, strict_main=True)
            self.assertEqual(truth.read_bytes(), before_bytes)

            # Flipping polling_regex_allowed on a non-polling scenario MUST fail.
            flipped = copy.deepcopy(rows_9)
            flipped[0]["polling_regex_allowed"] = True
            with self.assertRaises(ValueError):
                verify_against_truth(flipped, truth, requested_specs=full_9, strict_main=True)

            # Changing server count MUST fail.
            bad_srv = copy.deepcopy(rows_9)
            bad_srv[0]["servers"]["server#1"]["count"] = 136
            with self.assertRaises(ValueError):
                verify_against_truth(bad_srv, truth, requested_specs=full_9, strict_main=True)

            # Dev diagnostic map in strict_main MUST fail.
            bad_diag = copy.deepcopy(rows_9)
            bad_diag[0]["dev_diag_count"] = 1
            with self.assertRaises(ValueError):
                verify_against_truth(bad_diag, truth, requested_specs=full_9, strict_main=True)

            # Empty results MUST fail (no silent 0-scenario pass).
            with self.assertRaises(ValueError):
                verify_against_truth([], truth, requested_specs=full_9, strict_main=True)

            # Corrupted truth fixture (main_diffs != 0) MUST fail at load_truth_file().
            corrupt_truth = Path(tmp) / "corrupt_truth.jsonl"
            corrupt_rows = copy.deepcopy(rows_9)
            corrupt_rows[0]["main_diffs"] = 2
            corrupt_truth.write_text(
                "\n".join(json.dumps(r, sort_keys=True) for r in corrupt_rows) + "\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_truth_file(corrupt_truth)

            # CLI --write onto default_out without --strict-main MUST fail fast.
            with self.assertRaises(ValueError):
                validate_cli_modes(
                    write=True, check=False, out_path=None, truth_path=None,
                    only_arg=None, requested_specs=full_9, full_suite_names=[s.name for s in full_9],
                    default_out=truth, strict_main=False,
                )
            with self.assertRaises(SystemExit) as ctx:
                scene_main(["--all", "--write"])
            self.assertNotEqual(ctx.exception.code, 0)

            self.assertEqual(truth.read_bytes(), before_bytes)

    # ------------------------------------------------------------------ D4 extended scenarios & two-process truth
    def test_d4_extended_selector_gates_and_all_11_scenarios(self):
        for name in ("p3_diffeq_tier3", "p2_two_process_remote"):
            with self.assertRaises(ValueError) as ctx:
                resolve_selected_scenarios(name, include_tier3=True, include_extended=False)
            self.assertIn("--include-extended", str(ctx.exception))

        ext = resolve_selected_scenarios(
            "p3_diffeq_tier3,p2_two_process_remote", include_tier3=False, include_extended=True,
        )
        self.assertEqual([s.name for s in ext], ["p3_diffeq_tier3", "p2_two_process_remote"])
        for spec in ext:
            self.assertEqual(spec.allowed_polling_phases, frozenset())

        self.assertEqual(len(scenarios_list(include_tier3=False, include_extended=False)), 7)
        self.assertEqual(len(scenarios_list(include_tier3=True, include_extended=False)), 9)
        self.assertEqual(len(scenarios_list(include_tier3=True, include_extended=True)), 11)

    def test_d4_two_process_truth_schema_atomic_write_and_verify(self):
        all_11 = scenarios_list(include_tier3=True, include_extended=True)
        full_9 = scenarios_list(include_tier3=True, include_extended=False)
        all_names = [s.name for s in all_11]

        def row_for(spec: ScenarioSpec) -> dict:
            if spec.kind == "two_process":
                host = dict(
                    sample_truth_row(f"{spec.name}[host]", polling=False),
                    servers={"server#1": {"count": 140, "sha": "610f6c812f486c0b"}},
                    main_orig_biz=192, main_reb_biz=192, main_non_regex_biz=174,
                    main_orig_regex_triples=6, main_reb_regex_triples=6,
                )
                remote = dict(
                    sample_truth_row(f"{spec.name}[remote]", polling=False),
                    servers={},
                    main_orig_biz=270, main_reb_biz=270, main_non_regex_biz=174,
                    main_orig_regex_triples=32, main_reb_regex_triples=32,
                )
                return dict(scenario=spec.name, kind="two_process", host=host, remote=remote)
            return sample_truth_row(spec.name, polling=bool(spec.allowed_polling_phases))

        rows_11 = [row_for(s) for s in all_11]
        with tempfile.TemporaryDirectory() as tmp:
            truth = Path(tmp) / "truth_11.jsonl"
            atomic_write_truth(truth, rows_11, requested_specs=all_11, default_out=truth)
            orig_bytes = truth.read_bytes()

            # Independent verification of all 11 succeeds.
            verify_against_truth(rows_11, truth, requested_specs=all_11, strict_main=True)

            # Mutating remote main_orig_biz fails loudly.
            bad_remote = copy.deepcopy(rows_11)
            bad_remote[-1]["remote"]["main_orig_biz"] = 273
            bad_remote[-1]["remote"]["main_orig_regex_triples"] = 33
            with self.assertRaises(ValueError):
                verify_against_truth(bad_remote, truth, requested_specs=all_11, strict_main=True)

            # Mutating host server count fails loudly.
            bad_host = copy.deepcopy(rows_11)
            bad_host[-1]["host"]["servers"]["server#1"]["count"] = 139
            with self.assertRaises(ValueError):
                verify_against_truth(bad_host, truth, requested_specs=all_11, strict_main=True)

            # Shrinking 11-scenario truth down to 9 (--include-tier3 without --include-extended) fails loudly!
            with self.assertRaises(ValueError) as ctx:
                validate_cli_modes(
                    write=True, check=False, out_path=None, truth_path=None,
                    only_arg=None, requested_specs=full_9, full_suite_names=all_names, default_out=truth,
                )
            self.assertIn("p3_diffeq_tier3", str(ctx.exception))
            self.assertIn("p2_two_process_remote", str(ctx.exception))
            self.assertEqual(truth.read_bytes(), orig_bytes)

    # ------------------------------------------------------------------ Existing static & fixture tests
    def test_release_partial_coalescing_preserves_field_ordinals(self):
        expected = [
            "GraphwarLifeManager::new#0(alive)",
            "GraphwarLifeManager::new#1(death_tick)",
            "GraphwarLifeManager::new#2(pending_deaths)",
        ]

        def tags(writes, order):
            # Interleave a second constructor and give the scanner unsorted sites.
            sites = [dict(fn=1, addr=10 + i, delta=d) for i, d in enumerate(writes)]
            sites.append(dict(fn=2, addr=3, delta=2))
            ranks = release_site_ordinals(sites[::-1])
            self.assertEqual(ranks[3], 0)
            events = []
            ordinal = 74
            for i in order:
                events.append(dict(
                    ordinal=ordinal, delta=writes[i], site_rank=ranks[10 + i], release=True,
                    label="<GraphwarLifeManager>::new", phase="m1",
                ))
                ordinal += writes[i]
            expanded = expand_canonical("rebuild", events)
            self.assertEqual([e[0] for e in expanded], [74, 75, 76])
            return [e[1] for e in expanded]

        for writes in ((1, 1, 1), (2, 1), (1, 2), (3,)):
            with self.subTest(writes=writes):
                self.assertEqual(tags(writes, range(len(writes))), expected)
        self.assertEqual(tags((2, 1), [1, 0]), [expected[2], expected[0], expected[1]])
        bad = dict(fn=1, addr=10, delta=1)
        with self.assertRaisesRegex(ValueError, "duplicate k0"):
            release_site_ordinals([bad, bad])
        for delta in (0, -1, 1.5, True):
            with self.assertRaisesRegex(ValueError, "invalid k0"):
                release_site_ordinals([{**bad, "delta": delta}])

    def test_unmapped_release_write_is_not_the_first_map(self):
        trace = dict(
            map_inits=[dict(seq=1, tid=10, role="server#1", phase="m1", k0="100", delta=2,
                            site=0x123, fn=0x100, release=True)],
            lifecycle=[],
            entropy=[dict(kind="hash16", tid=10, k0="100", k1="200")],
        )
        with self.assertRaisesRegex(ValueError, "unknown k0 write"):
            annotate_and_verify("rebuild", trace, [], [])

    def test_canonical_reb_release_mapping_and_bounds(self):
        def rel_ev(label: str, *, delta: int = 1, rank: int = 0, ev: str | None = None, resub: bool = False) -> dict:
            return dict(
                ordinal=0, delta=delta, seq=0, role="main", phase="m1", site="0x4000",
                label=label, ev=ev, ctor=None, resub=resub, polling_rx=False, release=True, site_rank=rank,
            )

        self.assertEqual(
            canonical_reb_release(rel_ev("<gw2_rebuild::graphwar_game_server::GameServerData>::new", rank=0), 0, []),
            "EventHandler::new",
        )
        self.assertEqual(
            canonical_reb_release(rel_ev("<gw2_rebuild::graphwar_game_server::GameServerData>::new", rank=1), 0, []),
            "ModuleContainer::new",
        )
        entity = "<gw2_rebuild::entity_drawer::EntityDrawer as godot_core::IControl>::init"
        sprite = "<[HashMap<u32, Gd<Sprite2D>>; 3] as Default>::default"
        expected = ["EntityDrawer::init#0(closing_ticks)", *["EntityDrawer::init#sprite"] * 3,
                    "EntityDrawer::init#4(name_labels)"]
        def tags_for(events):
            return [canonical_reb_release(e, sub, []) for e in events for sub in range(e["delta"])]

        split = [rel_ev(entity), rel_ev(sprite, delta=3), rel_ev(entity, rank=1)]
        self.assertEqual(tags_for(split), expected)
        self.assertNotEqual(tags_for(split[::-1]), expected)
        fused = rel_ev(entity, delta=5)
        self.assertEqual(tags_for([fused]), expected)
        self.assertTrue(canonical_reb_release(fused, 5, []).startswith("REL_OOB:"))
        for bad in (rel_ev(entity, delta=4), rel_ev(entity, delta=5, rank=1),
                    rel_ev("<EntityDrawer>::clear", delta=5)):
            self.assertTrue(all(tag.startswith("REL_OOB:") for tag in tags_for([bad])))

        ctor = "<gw2_rebuild::graphwar_game_client::GraphwarGameClient>::new"
        self.assertEqual(canonical_reb_release(rel_ev(ctor), 0, []), "EventHandler::new")
        self.assertEqual(canonical_reb_release(rel_ev(ctor, rank=1), 0, []), "ModuleContainer::new")
        self.assertTrue(canonical_reb_release(rel_ev(ctor, rank=2), 0, []).startswith("REL_OOB:"))
        for label in (ctor + "::{closure#0}", "inner::<" + ctor + ">"):
            self.assertTrue(canonical_reb_release(rel_ev(label), 0, []).startswith("REL:"))
        icf_lbl = (
            "<gw2_rebuild::graphwar_soldier_manager::GraphwarSoldierManager>::new <- "
            "<alloc::rc::Rc<core::cell::RefCell<gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager>>>::new_cyclic_in"
        )
        self.assertEqual(canonical_reb_release(rel_ev(icf_lbl), 0, []), "GraphwarSoldierManager::new")
        drawer = "<gw2_rebuild::effect_drawer::EffectDrawer>"
        plane = "<gw2_rebuild::graphwar_plane::GraphwarPlane>"
        for owner in (drawer, plane):
            with self.subTest(owner=owner):
                self.assertEqual(
                    canonical_reb_release(rel_ev(f"{owner}::clear_state"), 0, []),
                    "EffectDrawer::clear(groups)",
                )
        self.assertEqual(canonical_reb_release(rel_ev(f"{drawer}::init"), 0, []), "EffectDrawer::init")
        self.assertEqual(canonical_reb_release(rel_ev(f"{plane}::init"), 0, []), "FunctionDrawer::new")
        ban_ev = rel_ev("<gw2_rebuild::graphwar_ban_list::GraphwarBanList>::new", delta=2)
        self.assertEqual(canonical_reb_release(ban_ev, 0, []), "BanList::new#0(banned)")
        self.assertEqual(canonical_reb_release(ban_ev, 1, []), "BanList::new#1(by_connection)")
        worker = "gw2_rebuild::graphwar_game_server::game_server_thread"
        listener = (
            f"{worker} <- <alloc::rc::Rc<GraphwarServerConnectionHandler>>::new_cyclic_in::"
            f"<<GraphwarServerConnectionHandler>::new<run_server<TcpListener, {worker}::{{closure#0}}>>>"
        )
        for symbol, expected in (
            (worker, ["EventHandler::new", "ModuleContainer::new"]),
            (listener, ["ServerConnHandler::new#0(connections)", "ServerConnHandler::new#1(last_received)"]),
        ):
            self.assertEqual([canonical_reb_release(rel_ev(symbol, delta=2), i, []) for i in (0, 1)], expected)
        self.assertTrue(
            canonical_reb_release(rel_ev("<GraphwarTextureLoader>::load_with_slot", rank=99), 0, []).startswith("REL_OOB:")
        )
        self.assertTrue(
            canonical_reb_release(rel_ev("<GraphwarLifeManager>::new", rank=5), 0, []).startswith("REL_OOB:")
        )
        self.assertTrue(
            canonical_reb_release(rel_ev("<EntityDrawer>::init", rank=3), 0, []).startswith("REL_OOB:")
        )

    def test_orig_fn_name_constants(self):
        self.assertIn(0x3C2BC0, ORIG_FN_NAMES)
        self.assertNotIn(0x3C4790, ORIG_FN_NAMES)

    def test_orig_fn_names_match_real_fdes(self):
        if not ORIG_SO.exists():
            self.skipTest("requires the original Linux library in .reference/upstream")
        sites, all_fdes = extract_orig_k0_sites(ORIG_SO)
        fde_starts = {a for a, _ in all_fdes}
        self.assertIn(ORIG_RESUB_FN, fde_starts)
        self.assertIn(ORIG_FORCE_UPDATE_CB_FN, fde_starts)
        for addr in ORIG_FN_NAMES:
            self.assertIn(addr, fde_starts)
        for s in sites:
            if s["fn"] <= 0x524518:
                self.assertIn(s["fn"], ORIG_FN_NAMES)

    def test_fixtures_schema_and_invariants(self):
        ledger_rows = [line.split("\t") for line in LEDGER.read_text().splitlines() if line and not line.startswith("#")]
        self.assertEqual(len(ledger_rows) - 1, 177)
        self.assertEqual(ledger_rows[1][4], "EventHandler::new")
        self.assertEqual(ledger_rows[2][4], "ModuleContainer::new")

        rows, _ = load_truth_file(OUT)
        names = [r["scenario"] for r in rows]
        specs = scenarios_list(include_tier3=True, include_extended=True)
        self.assertCountEqual(names, [spec.name for spec in specs])
        for r in rows:
            sub_rows = [r["host"], r["remote"]] if r.get("kind") == "two_process" else [r]
            for sr in sub_rows:
                self.assertEqual(sr["gdext_orig"], 32)
                self.assertEqual(sr["gdext_reb"], 27)
                self.assertEqual(sr["dev_diag_count"], 0)
                self.assertEqual(sr["main_diffs"], 0)
                self.assertEqual(sr["main_non_regex_biz"], sr["main_orig_biz"] - 3 * sr["main_orig_regex_triples"])
                self.assertEqual(sr["main_non_regex_biz"], sr["main_reb_biz"] - 3 * sr["main_reb_regex_triples"])
                if not sr.get("polling_regex_allowed"):
                    self.assertEqual(sr["main_orig_biz"], sr["main_reb_biz"])
                    self.assertEqual(sr["main_orig_regex_triples"], sr["main_reb_regex_triples"])


if __name__ == "__main__":
    unittest.main()
