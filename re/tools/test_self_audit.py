#!/usr/bin/env python3
"""Unit and fault-injection tests for `re/tools/self_audit.py`."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import self_audit as sa  # noqa: E402
import self_audit_live as sal  # noqa: E402


def _make_ctx(
    tmp_dir: Path,
    *,
    dry_run: bool = False,
    auto_unshare: bool = False,
    net_ifaces: list[str] | None = None,
) -> sa.AuditContext:
    return sa.AuditContext(
        repo_root=REPO_ROOT,
        ref_dir=sa.resolve_reference_dir(REPO_ROOT),
        venv_python=sys.executable,
        sys_python=sys.executable,
        target_dir=tmp_dir / "target",
        base_ref="HEAD~1",
        auto_unshare=auto_unshare,
        dry_run=dry_run,
        net_ifaces_fn=(lambda: list(net_ifaces)) if net_ifaces is not None else None,
    )


class TestDryRunRegistries(unittest.TestCase):
    def test_integration_tip_finds_fork_and_forwards_only_explicit_reviews(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def git(*args: str) -> str:
                return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

            git("init", "-q", "-b", "master")
            git("config", "--local", "core.hooksPath", str(root / ".git/no-hooks"))
            git("config", "--local", "commit.gpgsign", "false")
            git("config", "--local", "user.name", "Audit Test")
            git("config", "--local", "user.email", "audit@example.invalid")
            git("commit", "--allow-empty", "-qm", "base")
            base = git("rev-parse", "HEAD")
            git("switch", "-q", "-c", "gemini")
            git("commit", "--allow-empty", "-qm", "source")
            git("commit", "--allow-empty", "-qm", "ledgers")
            self.assertEqual(sa.resolve_default_base(root), base)
            self.assertEqual(sa.resolve_default_base(root, "HEAD^"), "HEAD^")
            ctx = _make_ctx(root)
            self.assertFalse(any("--allow" in s for s in sa.build_step_plan(ctx, ["merge"])[0].cmd))
            ctx.merge_allow = ("src/game.rs", "client/src/面板.gd")
            cmd = sa.build_step_plan(ctx, ["merge"])[0].cmd
            self.assertEqual(cmd[-2:], ("--allow=src/game.rs", "--allow=client/src/面板.gd"))

    def test_dry_run_quick_full_and_only_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            quick_json = tmp_path / "quick.json"
            quick_md = tmp_path / "quick.md"
            proc_q = subprocess.run(
                [
                    sys.executable,
                    str(TOOLS_DIR / "self_audit.py"),
                    "--mode",
                    "quick",
                    "--dry-run",
                    "--json-out",
                    str(quick_json),
                    "--md-out",
                    str(quick_md),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_q.returncode, 0, proc_q.stderr)
            q_data = json.loads(quick_json.read_text(encoding="utf-8"))
            self.assertTrue(q_data["dry_run"])
            self.assertTrue(q_data["overall_ok"])
            self.assertEqual(q_data["selected_groups"], list(sa.QUICK_GROUPS))
            q_groups = {s["group"] for s in q_data["steps"]}
            self.assertEqual(q_groups, set(sa.QUICK_GROUPS))
            self.assertTrue(all(s["status"] == "skip" for s in q_data["steps"]))
            self.assertIn("# Self-Audit Report (DRY-RUN)", quick_md.read_text(encoding="utf-8"))

            full_json = tmp_path / "full.json"
            proc_f = subprocess.run(
                [
                    sys.executable,
                    str(TOOLS_DIR / "self_audit.py"),
                    "--mode",
                    "full",
                    "--dry-run",
                    "--json-out",
                    str(full_json),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_f.returncode, 0, proc_f.stderr)
            f_data = json.loads(full_json.read_text(encoding="utf-8"))
            self.assertEqual(f_data["selected_groups"], list(sa.FULL_GROUPS))
            f_groups = {s["group"] for s in f_data["steps"]}
            self.assertEqual(f_groups, set(sa.ALL_GROUPS))
            # Verify Wave N dual_end_unit, dual_end_live, rust, and negative controls in full registry
            step_names = {s["name"] for s in f_data["steps"]}
            for expected_unit in (
                "test_dual_end_pilot",
                "test_dual_end_physics_room",
                "test_dual_end_diffeq_room",
                "test_dual_end_replay_truth",
                "test_dual_end_bot_profile_truth",
            ):
                self.assertIn(expected_unit, step_names)
            for expected_live in (
                "broker_cli_probe",
                "neg_broker_cli_reject_dev_so",
                "neg_broker_cli_reject_orig_so",
                "dual_end_room_truth",
                "dual_end_physics_room",
                "dual_end_diffeq_room",
                "dual_end_replay_truth",
                "dual_end_bot_profile_truth",
                "multi_candidate_victory_check",
                "dual_end_pilot_strict_check",
            ):
                self.assertIn(expected_live, step_names)
            rust_by_name = {s["name"]: s for s in f_data["steps"] if s["group"] == "rust"}
            self.assertIn("non_gdext_controller_layout_truth", rust_by_name["cargo_test_release_player_suites"]["cmd"])
            self.assertIn("non_gdext_controller_layout_truth", rust_by_name["cargo_test_release_gdext_suites"]["cmd"])

            neg_steps = [
                s for s in f_data["steps"]
                if s["group"] == "negatives" and s["name"].startswith("neg_")
            ]
            self.assertGreaterEqual(len(neg_steps), 19)
            self.assertTrue(all(s["expected_rc"] == "nonzero" for s in neg_steps))

            only_json = tmp_path / "only.json"
            proc_o = subprocess.run(
                [
                    sys.executable,
                    str(TOOLS_DIR / "self_audit.py"),
                    "--only",
                    "docs,layout_archive",
                    "--dry-run",
                    "--json-out",
                    str(only_json),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_o.returncode, 0, proc_o.stderr)
            o_data = json.loads(only_json.read_text(encoding="utf-8"))
            self.assertEqual(o_data["selected_groups"], ["docs", "layout_archive"])
            self.assertEqual({s["group"] for s in o_data["steps"]}, {"docs", "layout_archive"})

    def test_cross_target_keeps_windows_probes_and_player_layouts_separate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            steps = sa.build_step_plan(_make_ctx(Path(tmp)), ["cross_target"])
        self.assertEqual(len({s.name for s in steps}), len(steps))
        self.assertTrue(all(s.group == "cross_target" and s.expected_rc == "zero" for s in steps))
        self.assertTrue(all(s.handler is None for s in steps))

        windows = "x86_64-pc-windows-gnu"
        check = ("cargo", "check", "--frozen", "--release", "--target")
        features = ("--no-default-features", "--features")
        expected = [
            (*check, target, *features, "player-build", "-p", "gw2-rebuild", "--lib", "--tests")
            for target in ("x86_64-unknown-linux-gnu", windows, "aarch64-linux-android")
        ]
        manager_tests = [arg for suite, _ in sa.PLAYER_MANAGER_CASES for arg in ("--test", suite)]
        expected.extend(
            (*check, target, *features, "player-build", "-p", "gw2-re", *manager_tests)
            for target in ("x86_64-unknown-linux-gnu", windows, "aarch64-linux-android")
        )
        suites = {
            "gdext-bindings": ("function_token_truth", "replay_function_truth", "windows_broker_truth"),
            "player-build": ("gdext_ui_layout_truth", "manager_layout_truth", "gdext_drawers_layout_truth"),
        }
        for feature, tests in suites.items():
            args = [arg for test in tests for arg in ("--test", test)]
            expected.append((*check, windows, *features, feature, "-p", "gw2-re", *args))
        self.assertCountEqual([s.cmd for s in steps], expected)

    def test_invalid_cli_flags_rejected(self) -> None:
        for bad_args in (
            ["--only", "nonexistent_group", "--dry-run"],
            ["--mode", "quick", "--only", "docs", "--dry-run"],
        ):
            with self.subTest(args=bad_args):
                proc = subprocess.run(
                    [sys.executable, str(TOOLS_DIR / "self_audit.py"), *bad_args],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 2)


class TestErrorPropagationAndNegativeInversion(unittest.TestCase):
    def test_single_failing_step_fails_entire_audit_and_cli_exit_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ctx = _make_ctx(tmp_path)
            steps = [
                sa.StepSpec(
                    name="pass_one",
                    group="merge",
                    cmd=(sys.executable, "-c", "print('ok-1')"),
                ),
                sa.StepSpec(
                    name="injected_failure",
                    group="merge",
                    cmd=(sys.executable, "-c", "import sys; print('boom-err', file=sys.stderr); sys.exit(1)"),
                ),
                sa.StepSpec(
                    name="pass_two",
                    group="merge",
                    cmd=(sys.executable, "-c", "print('ok-2')"),
                ),
            ]
            report = sa.run_audit_steps(
                ctx, steps, mode_label="fault-test", selected_groups=["merge"], quiet=True
            )
            self.assertFalse(report["overall_ok"])
            self.assertEqual(report["counts"], {"total": 3, "pass": 2, "fail": 1, "skip": 0})
            by_name = {s["name"]: s for s in report["steps"]}
            self.assertEqual(by_name["pass_one"]["status"], "pass")
            self.assertEqual(by_name["pass_one"]["rc"], 0)
            self.assertEqual(by_name["injected_failure"]["status"], "fail")
            self.assertEqual(by_name["injected_failure"]["rc"], 1)
            self.assertIn("boom-err", by_name["injected_failure"]["summary_tail"])
            self.assertEqual(by_name["pass_two"]["status"], "pass")

            # Verify CLI main() returns exit code 1 when a step fails
            out_json = tmp_path / "fail.json"
            out_md = tmp_path / "fail.md"
            with mock.patch.object(sa, "build_step_plan", return_value=steps):
                rc = sa.main(["--only", "merge", "--json-out", str(out_json), "--md-out", str(out_md)])
            self.assertEqual(rc, 1)
            written = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertFalse(written["overall_ok"])
            md = out_md.read_text(encoding="utf-8")
            self.assertIn("# Self-Audit Report (FAIL)", md)
            self.assertIn("## Failures", md)
            self.assertIn("injected_failure", md)

    def test_handler_exception_and_dishonest_pass_cannot_swallow_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = _make_ctx(Path(tmp))

            def exploding_handler(_ctx: sa.AuditContext, _spec: sa.StepSpec) -> sa.StepResult:
                raise RuntimeError("kaboom inside handler")

            def dishonest_handler(_ctx: sa.AuditContext, spec: sa.StepSpec) -> sa.StepResult:
                # Deliberately returns status="pass" with rc=1 to test anti-swallow guard
                return sa.StepResult(
                    name=spec.name,
                    group=spec.group,
                    cmd="fake",
                    rc=1,
                    duration_s=0.01,
                    status="pass",
                    summary_tail="tried to hide failure",
                )

            steps = [
                sa.StepSpec(name="exploding", group="merge", handler=exploding_handler),
                sa.StepSpec(name="dishonest", group="merge", handler=dishonest_handler),
            ]
            report = sa.run_audit_steps(
                ctx, steps, mode_label="anti-swallow", selected_groups=["merge"], quiet=True
            )
            self.assertFalse(report["overall_ok"])
            self.assertEqual(report["counts"]["fail"], 2)
            self.assertIn("kaboom inside handler", report["steps"][0]["summary_tail"])
            self.assertEqual(report["steps"][1]["status"], "fail")
            self.assertIn("INVARIANT VIOLATION", report["steps"][1]["summary_tail"])

    def test_negative_control_inversion_passes_on_rc1_and_fails_on_rc0(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = _make_ctx(Path(tmp))

            # Negative control returning rc=1 -> PASS and overall_ok=True
            neg_pass_steps = [
                sa.StepSpec(
                    name="neg_reject_ok",
                    group="negatives",
                    cmd=(sys.executable, "-c", "import sys; print('rejected'); sys.exit(1)"),
                    expected_rc="nonzero",
                ),
            ]
            rep_ok = sa.run_audit_steps(
                ctx, neg_pass_steps, mode_label="neg-ok", selected_groups=["negatives"], quiet=True
            )
            self.assertTrue(rep_ok["overall_ok"])
            self.assertEqual(rep_ok["steps"][0]["status"], "pass")
            self.assertEqual(rep_ok["steps"][0]["rc"], 1)
            self.assertIn("EXPECTED NONZERO PASS", rep_ok["steps"][0]["summary_tail"])

            # Negative control returning rc=0 -> FAIL and overall_ok=False (CLI exit 1)
            neg_fail_steps = [
                sa.StepSpec(
                    name="neg_false_accept",
                    group="negatives",
                    cmd=(sys.executable, "-c", "import sys; print('oops accepted'); sys.exit(0)"),
                    expected_rc="nonzero",
                ),
            ]
            rep_bad = sa.run_audit_steps(
                ctx, neg_fail_steps, mode_label="neg-bad", selected_groups=["negatives"], quiet=True
            )
            self.assertFalse(rep_bad["overall_ok"])
            self.assertEqual(rep_bad["steps"][0]["status"], "fail")
            self.assertEqual(rep_bad["steps"][0]["rc"], 0)
            self.assertIn("NEGATIVE CONTROL FAILED", rep_bad["steps"][0]["summary_tail"])

            with mock.patch.object(sa, "build_step_plan", return_value=neg_fail_steps):
                cli_rc = sa.main(["--only", "negatives"])
            self.assertEqual(cli_rc, 1)

            # Negative control returning rc=1 for the WRONG reason (missing required token) -> MUST FAIL
            wrong_reason_steps = [
                sa.StepSpec(
                    name="neg_wrong_reason",
                    group="negatives",
                    cmd=(sys.executable, "-c", "import sys; print('FileNotFoundError: typo'); sys.exit(1)"),
                    expected_rc="nonzero",
                    expected_output_substrings=("REJECTED", "ORIG_SO_SHA256"),
                ),
            ]
            rep_wrong = sa.run_audit_steps(
                ctx, wrong_reason_steps, mode_label="neg-wrong", selected_groups=["negatives"], quiet=True
            )
            self.assertFalse(rep_wrong["overall_ok"])
            self.assertEqual(rep_wrong["steps"][0]["status"], "fail")
            self.assertIn("NEGATIVE CONTROL WRONG REASON", rep_wrong["steps"][0]["summary_tail"])


class TestLoopbackNamespaceEnforcement(unittest.TestCase):
    def test_non_loopback_fails_strictly_without_auto_unshare(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = _make_ctx(Path(tmp), auto_unshare=False, net_ifaces=["eth0", "lo"])
            step = sa.StepSpec(
                name="live_step",
                group="dual_end_live",
                cmd=(sys.executable, "-c", "print('should never run')"),
                needs_loopback=True,
            )
            res = sa.execute_step(ctx, step)
            self.assertEqual(res.status, "fail")
            self.assertEqual(res.rc, 1)
            self.assertIn("loopback-only network namespace required", res.summary_tail)
            self.assertIn("--auto-unshare", res.summary_tail)

    def test_loopback_only_runs_directly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = _make_ctx(Path(tmp), auto_unshare=False, net_ifaces=["lo"])
            step = sa.StepSpec(
                name="live_step",
                group="dual_end_live",
                cmd=(sys.executable, "-c", "print('ran-in-lo')"),
                needs_loopback=True,
            )
            res = sa.execute_step(ctx, step)
            self.assertEqual(res.status, "pass")
            self.assertEqual(res.rc, 0)
            self.assertIn("ran-in-lo", res.summary_tail)

    def test_auto_unshare_wraps_command_in_dry_run_and_exec(self) -> None:
        wrapped = sa.wrap_with_unshare(["python3", "foo.py", "--flag"])
        self.assertEqual(wrapped[:5], ["unshare", "--user", "--map-root-user", "--net", "bash"])
        self.assertEqual(wrapped[-3:], ["python3", "foo.py", "--flag"])

        with tempfile.TemporaryDirectory() as tmp:
            ctx_dry = _make_ctx(Path(tmp), dry_run=True, auto_unshare=True)
            step = sa.StepSpec(
                name="live_step",
                group="dual_end_live",
                cmd=("python3", "foo.py"),
                needs_loopback=True,
            )
            res = sa.execute_step(ctx_dry, step)
            self.assertEqual(res.status, "skip")
            self.assertEqual(res.cmd[:4], ["unshare", "--user", "--map-root-user", "--net"])


class TestDynamicRustStructParser(unittest.TestCase):
    def _synth_live_game_client(self, count: int) -> str:
        lines = [
            "// Fake comment: pub struct LiveGameClient { bogus: u8 }",
            'const DOC: &str = "pub struct LiveGameClient { fake: u32 }";',
            "/* nested /* pub struct LiveGameClient { nested: bool } */ comment */",
            "pub mod live_runtime {",
            "    pub struct LiveGameClient {",
        ]
        for idx in range(count):
            if idx == 0:
                lines.append("        /// Doc comment about mode")
                lines.append("        pub mode: LiveClientMode,")
            elif idx == 1:
                lines.append("        #[allow(dead_code)]")
                lines.append("        pub(crate) map_field: HashMap<\n            u32,\n            Vec<String>,\n        >,")
            elif idx == 2:
                lines.append('        #[cfg_attr(not(feature = "player-build"), allow(dead_code))]')
                lines.append("        pub(super) arr_field: [Option<Rc<RefCell<u32>>>; 3],")
            elif idx == 3:
                lines.append("        // inline comment with : colon and , comma")
                lines.append('        #[cfg(feature = "video-codecs")]')
                lines.append("        gated_opt: Option<u64>, /* trailing comment */")
            else:
                lines.append(f"        field_{idx}: u64,")
        lines.extend([
            "    }",
            "}",
        ])
        return "\n".join(lines)

    def test_parses_31_18_and_8_fields_dynamically(self) -> None:
        for expected_count in (31, 18, 8):
            with self.subTest(field_count=expected_count):
                src = self._synth_live_game_client(expected_count)
                fields = sa.parse_rust_struct_fields(src, "LiveGameClient")
                self.assertEqual(len(fields), expected_count)
                self.assertEqual(fields[0], sa.ParsedField("mode", "LiveClientMode", ()))
                self.assertEqual(fields[1].name, "map_field")
                self.assertEqual(fields[1].ty, "HashMap< u32, Vec<String>, >")
                self.assertEqual(fields[1].cfgs, ())
                # `#[cfg_attr(...)]` must NOT be misclassified as `#[cfg(...)]`
                self.assertEqual(fields[2].name, "arr_field")
                self.assertEqual(fields[2].cfgs, ())
                # Real `#[cfg(...)]` must be preserved verbatim
                self.assertEqual(fields[3].name, "gated_opt")
                self.assertEqual(fields[3].cfgs, ('#[cfg(feature = "video-codecs")]',))

    def test_unit_struct_before_braced_struct_is_skipped(self) -> None:
        src = """
        #[cfg(not(feature = "gdext-bindings"))]
        pub struct GraphwarRootNode;

        #[cfg(feature = "gdext-bindings")]
        pub struct GraphwarRootNode {
            pub(super) base: Base<Node>,
            #[cfg(feature = "video-codecs")]
            pub(super) video_writer: Option<GraphwarVideoWriter>,
        }
        """
        fields = sa.parse_rust_struct_fields(src, "GraphwarRootNode")
        self.assertEqual([f.name for f in fields], ["base", "video_writer"])
        self.assertEqual(fields[0].cfgs, ())
        self.assertEqual(fields[1].cfgs, ('#[cfg(feature = "video-codecs")]',))

    def test_parasitic_player_build_field_detection(self) -> None:
        clean = [
            sa.ParsedField("base", "Base<Control>", ()),
            sa.ParsedField("flip_y", "PhantomVar<bool>", ('#[cfg(not(feature = "player-build"))]',)),
            sa.ParsedField("video_writer", "Option<GraphwarVideoWriter>", ('#[cfg(feature = "video-codecs")]',)),
        ]
        self.assertEqual(sa.find_parasitic_player_build_fields("EffectDrawer", clean), [])

        parasitic = [
            sa.ParsedField("base", "Base<Control>", ()),
            sa.ParsedField("diag_buf", "Vec<String>", ('#[cfg(not(feature = "player-build"))]',)),
        ]
        errs = sa.find_parasitic_player_build_fields("LiveGameClient", parasitic)
        self.assertEqual(len(errs), 1)
        self.assertIn("LiveGameClient.diag_buf", errs[0])

    def test_player_managers_require_a_passing_test_from_each_suite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            steps = {step.name: step for step in sa.build_step_plan(_make_ctx(Path(tmp)), ["rust"])}
        step = steps["cargo_test_release_player_managers"]
        self.assertIn("--release", step.cmd)
        self.assertIn("--no-default-features", step.cmd)
        self.assertIn("player-build", step.cmd)
        suites = [step.cmd[i+1] for i, arg in enumerate(step.cmd) if arg == "--test"]
        self.assertCountEqual(suites, [
            *(f"graphwar_{m}_manager" for m in (
                "color", "effect", "entity_effect", "name", "player", "rank", "soldier", "target", "team",
            )),
            "appearance_sync_truth", "function_manager_truth", "misc_modules", "obstacle_manager_truth",
            "owner_sync_truth", "turn_clock_truth", "value_tables_truth",
        ])
        required = step.expected_output_substrings
        self.assertEqual(len(set(required)), len(suites))
        for suite, case in sa.PLAYER_MANAGER_CASES:
            self.assertIn(suite, suites)
            self.assertIn(f"test {case} ... ok", required)

    def test_missing_manager_case_is_not_a_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = _make_ctx(Path(tmp))
            steps = {s.name: s for s in sa.build_step_plan(ctx, ["rust"])}
            step = steps["cargo_test_release_player_managers"]
            lines = step.expected_output_substrings
            def check(output, status):
                result = subprocess.CompletedProcess(step.cmd, 0, stdout="\n".join(output), stderr="")
                with mock.patch.object(sa.subprocess, "run", return_value=result):
                    self.assertEqual(sa.execute_step(ctx, step).status, status)

            check(lines, "pass")
            for index, line in enumerate(lines):
                others = lines[:index] + lines[index + 1:]
                with self.subTest(case=line):
                    check(others, "fail")
                    check((*others, line.removesuffix("ok") + "ignored"), "fail")

    def test_player_replay_rows_require_all_five_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx = _make_ctx(Path(tmp))
            steps = {s.name: s for s in sa.build_step_plan(ctx, ["rust"])}
            step = steps["cargo_test_release_player_suites"]
            self.assertIn("graphwar_replay_control", step.cmd)
            lines = step.expected_output_substrings
            for case in (
                "four_mode_buttons",
                "entry_scene_and_label",
                "update_clears_rows_and_queues_reversed_order",
                "play_replay_callback_reloads_and_sends_events",
                "process_pops_one_replay_per_frame_on_main_thread",
            ):
                line = f"test {case} ... ok"
                self.assertIn(line, lines)
                for replacement in ("", f"test {case} ... ignored"):
                    stdout = "\n".join(lines).replace(line, replacement)
                    proc = subprocess.CompletedProcess(step.cmd, 0, stdout=stdout, stderr="")
                    with self.subTest(case=case, output=replacement), mock.patch.object(
                        sa.subprocess, "run", return_value=proc
                    ):
                        self.assertEqual(sa.execute_step(ctx, step).status, "fail")

    def test_player_lifecycle_includes_both_request_receipt_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            steps = {step.name: step for step in sa.build_step_plan(_make_ctx(Path(tmp)), ["rust"])}
        shared = steps["cargo_test_release_player_suites"]
        self.assertNotIn("live_client_lifecycle_truth", shared.cmd)
        self.assertIn("remote_output_truth", shared.cmd)
        self.assertIn("test remote_prints_preserve_tag_niches_and_optional_reason ... ok",
                      shared.expected_output_substrings)
        self.assertIn("test tick_reply_writes_keep_the_clock_and_release_its_borrow ... ok",
                      shared.expected_output_substrings)
        step = steps["cargo_test_release_player_lifecycle"]
        self.assertIn("--lib", step.cmd)
        self.assertIn("gw2-rebuild", step.cmd)
        self.assertIn("player-build", step.cmd)
        self.assertIn("live_client_lifecycle_truth", step.cmd)
        self.assertIn("request_probe::tests", step.cmd)
        self.assertIn("test result: ok. 9 passed; 0 failed; 0 ignored", step.expected_output_substrings)
        for name in (
            "position_callbacks_follow_the_registered_manager",
            "request_receipts_only_count_new_events_on_the_attached_client",
            "update_only_does_not_confirm_fire_even_with_a_pending_fire",
        ):
            self.assertIn(f"::{name} ... ok", step.expected_output_substrings)

        # Negative control: stale 8-passed output or a missing required case must fail.
        with tempfile.TemporaryDirectory() as tmp:
            ctx = _make_ctx(Path(tmp))
            good_out = "\n".join(step.expected_output_substrings)
            proc_ok = subprocess.CompletedProcess(step.cmd, 0, stdout=good_out, stderr="")
            with mock.patch.object(sa.subprocess, "run", return_value=proc_ok):
                self.assertEqual(sa.execute_step(ctx, step).status, "pass")
            stale_out = good_out.replace("9 passed", "8 passed")
            proc_stale = subprocess.CompletedProcess(step.cmd, 0, stdout=stale_out, stderr="")
            with mock.patch.object(sa.subprocess, "run", return_value=proc_stale):
                self.assertEqual(sa.execute_step(ctx, step).status, "fail")

    def test_archive_measures_the_core_client_in_both_builds(self) -> None:
        targets = {name: (path, optional) for path, name, optional, _, _ in sa.LAYOUT_TARGETS}
        self.assertEqual(targets["GraphwarGameClient"], ("src/graphwar_game_client.rs", False))
        self.assertIn("GraphwarGameClient", sa.BUILD_INVARIANT_STRUCTS)
        self.assertEqual(sa.EXACT_PARITY_STRUCTS["GraphwarGameClient"], 72)
        self.assertNotIn("LiveGameClient", targets)

    def test_parses_all_12_real_repo_target_structs_cleanly(self) -> None:
        for rel_path, struct_name, _, _, _ in sa.LAYOUT_TARGETS:
            with self.subTest(struct=struct_name):
                src = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
                fields = sa.parse_rust_struct_fields(src, struct_name)
                self.assertGreater(len(fields), 0, f"no fields parsed for {struct_name}")
                self.assertEqual(sa.find_parasitic_player_build_fields(struct_name, fields), [])

    def test_injected_layout_test_uses_valid_rust_format_braces(self) -> None:
        snippet = sa._build_injected_layout_test(
            "LiveGameClient",
            [
                sa.ParsedField("backend", "Rc<RefCell<GraphwarBackend>>", ()),
                sa.ParsedField("video_writer", "Option<GraphwarVideoWriter>", ('#[cfg(feature = "video-codecs")]',)),
            ],
        )
        self.assertIn('@@GW2_LAYOUT {{\\"struct\\":\\"LiveGameClient\\"', snippet)
        self.assertIn('\\"fields\\":[{}]}}', snippet)
        self.assertIn('#[cfg(feature = "video-codecs")]', snippet)
        self.assertIn("::core::mem::offset_of!(LiveGameClient, backend)", snippet)


class TestLayoutFailure(unittest.TestCase):
    def test_compiler_diagnostic_survives_cargo_footer(self) -> None:
        message = "error[E0599]: no method named field_layout"
        report = sa.layout_failure("", f"Compiling\n{message}\n    --> test.rs:357\n" + "rebuild\n" * 50)
        self.assertIn(message, report)
        self.assertIn("test.rs:357", report)

    def test_panic_in_stdout_precedes_test_failed_in_stderr(self) -> None:
        out = "thread 'offsets' panicked at test.rs:7\nassertion failed\nleft: 32\nright: 24\n"
        report = sa.layout_failure(out + "summary\n" * 50, "error: test failed")
        self.assertIn("test.rs:7", report)
        self.assertIn("right: 24", report)

    def test_other_failures_still_print_the_tail(self) -> None:
        self.assertEqual(sa.layout_failure("", "missing cargo"), "missing cargo")


class TestRootOffsets(unittest.TestCase):
    def test_swapped_or_missing_equal_size_addresses_fail(self) -> None:
        offsets = dict(sa.ROOT_OFFSETS)
        self.assertFalse(sa.root_layout_errors("release", list(offsets.items()), video=True))
        offsets.update(broker_address=0x1600, crash_report_address=0x15E0)
        errors = sa.root_layout_errors("release", list(offsets.items()), video=True)
        self.assertEqual(len(errors), 2)
        self.assertIn("broker_address", errors[0])
        self.assertIn("crash_report_address", errors[1])
        del offsets["broker_address"]
        self.assertIn("missing", sa.root_layout_errors("release", list(offsets.items()), video=True)[0])

    def test_player_without_video_projects_only_the_later_fields(self) -> None:
        fields = [(key, value - 0x1500) for key, value in sa.ROOT_OFFSETS.items() if key != "video_writer"]
        self.assertEqual(dict(fields)["broker_address"], 0xE0)
        self.assertEqual(dict(fields)["crash_report_address"], 0x100)
        self.assertFalse(sa.root_layout_errors("player", fields, video=False))
        self.assertTrue(sa.root_layout_errors("player", fields + [("video_writer", 0xC8)], video=False))
        self.assertTrue(sa.root_layout_errors("player", fields + fields[:1], video=False))


class TestReportsAndFileSizeBudget(unittest.TestCase):
    def test_json_and_markdown_reports_with_layout_table(self) -> None:
        sample_layout = {
            "player_build": {
                "GraphwarRootNode": {"struct": "GraphwarRootNode", "size": 520, "align": 8, "option_size": 520, "field_count": 34, "fields": [["base", 288], ["backend", 360]]},
                "GraphwarGameClient": {"struct": "GraphwarGameClient", "size": 72, "align": 8, "option_size": 72, "field_count": 3, "fields": [["event_queue", 0], ["event_handler", 8], ["modules", 64]]},
            },
            "gdext_bindings": {
                "GraphwarRootNode": {"struct": "GraphwarRootNode", "size": 5896, "align": 8, "option_size": 5896, "field_count": 35, "fields": [["base", 5664], ["backend", 5736], ["video_writer", 200]]},
                "GraphwarGameClient": {"struct": "GraphwarGameClient", "size": 72, "align": 8, "option_size": 72, "field_count": 3, "fields": [["event_queue", 0], ["event_handler", 8], ["modules", 64]]},
                "GraphwarVideoWriter": {"struct": "GraphwarVideoWriter", "size": 5376, "align": 8, "option_size": 5376, "field_count": 10, "fields": [["stream", 0], ["yuv", 24], ["encoder", 64], ["summary", 5368]]},
            },
        }
        report = {
            "schema_version": 1,
            "mode": "only:layout_archive",
            "dry_run": False,
            "selected_groups": ["layout_archive"],
            "head_sha": "1618ad3ff3392727667b0eb5f7391e2a20abf151",
            "base_ref": "HEAD~1",
            "overall_ok": True,
            "duration_s": 1.23,
            "counts": {"total": 1, "pass": 1, "fail": 0, "skip": 0},
            "steps": [
                {
                    "name": "layout_archive_probe",
                    "group": "layout_archive",
                    "cmd": "git archive HEAD",
                    "expected_rc": "zero",
                    "rc": 0,
                    "duration_s": 1.23,
                    "status": "pass",
                    "summary_tail": "12 structs verified",
                }
            ],
            "layout_measurements": sample_layout,
        }
        # Round-trip JSON validity
        encoded = json.dumps(report, indent=2, sort_keys=True)
        self.assertEqual(json.loads(encoded)["overall_ok"], True)

        md = sa.render_markdown_report(report)
        self.assertIn("# Self-Audit Report (PASS)", md)
        self.assertIn("`GraphwarRootNode`", md)
        self.assertIn("`video_writer=+0xc8`", md)
        self.assertIn("`GraphwarGameClient` Measured Field Offsets", md)
        self.assertIn("| `modules` | 64 | `+0x0040` |", md)
        self.assertNotIn("`LiveGameClient`", md)

    def test_owned_files_strictly_under_100kb_tier1_limit(self) -> None:
        for rel in ("re/tools/self_audit.py", "re/tools/self_audit_live.py", "re/tools/test_self_audit.py"):
            path = REPO_ROOT / rel
            size = path.stat().st_size
            self.assertLess(
                size,
                sa.TIER1_CODE_LIMIT_BYTES,
                f"{rel} is {size} B >= 100 KB merge_check Tier 1 cap",
            )

    def test_live_json_validators_accept_valid_and_reject_regressions(self) -> None:
        good_diffeq = {
            "ok": True,
            "function_mode": "DiffEqFunction",
            "passed_scenarios": 2,
            "cross_run_comparison": {
                "orig_rk4_oracle_all_ok": True,
                "intra_room_client_parity_all_ok": True,
            },
            "artifact_identity": {"actual_loaded_so_sha256": "a" * 64},
            "results": [
                {"scenario": "orig_server_rebuilt_peer", "match": True, "wire_tap": {"injected_frames": 0, "modified_frames": 0}, "contract_errors": []},
                {"scenario": "rebuilt_server_orig_peer", "match": True, "wire_tap": {"injected_frames": 0, "modified_frames": 0}, "contract_errors": []},
            ],
        }
        errs, det, _ = sal.validate_diffeq_report(good_diffeq)
        self.assertEqual(errs, [])
        self.assertEqual(det["passed_scenarios"], 2)

        bad_diffeq = json.loads(json.dumps(good_diffeq))
        bad_diffeq["results"][0]["wire_tap"]["injected_frames"] = 1
        errs_bad, _, _ = sal.validate_diffeq_report(bad_diffeq)
        self.assertTrue(errs_bad)

        good_replay = {
            "ok": True,
            "replay": {"filename": "1783012445"},
            "parity": {"ok": True, "divergence_count": 0},
            "original": {
                "checkpoint_1_after_vf": {"line_summary": {"lines": [{"point_count": 16372}]}},
                "checkpoint_3_turn2": {"line_summary": {"lines": [{"point_count": 6808}]}},
                "checkpoint_4_endgame": {"popup_visible": False},
            },
            "rebuilt": {"checkpoint_4_endgame": {"popup_visible": False}},
            "artifact_identity": {"actual_loaded_so_sha256": "b" * 64},
        }
        r_errs, r_det, _ = sal.validate_replay_report(good_replay)
        self.assertEqual(r_errs, [])
        self.assertFalse(r_det["cp4_rebuilt_popup_visible"])

        bad_replay = json.loads(json.dumps(good_replay))
        bad_replay["rebuilt"]["checkpoint_4_endgame"]["popup_visible"] = True
        r_errs_bad, _, _ = sal.validate_replay_report(bad_replay)
        self.assertTrue(any("popup_visible" in e for e in r_errs_bad))

        good_bot = {
            "ok": True,
            "artifact_identity": {"actual_loaded_so_sha256": "c" * 64},
            "suite_a_bot_interop": [
                {"scenario": "bot_orig_server_rebuilt_peer", "match": True, "wire_tap": {"injected_bytes": 0, "modified_bytes": 0}, "bot_shot": {"line_sha256_bit_exact": True}},
                {"scenario": "bot_rebuilt_server_orig_peer", "match": True, "wire_tap": {"injected_bytes": 0, "modified_bytes": 0}, "bot_shot": {"line_sha256_bit_exact": True}},
            ],
            "suite_b_profile_audio": {
                "match": True,
                "parity": {"divergence_count": 0, "disk_player_config": {"byte_identical": True}},
            },
        }
        b_errs, b_det, _ = sal.validate_bot_profile_report(good_bot)
        self.assertEqual(b_errs, [])
        self.assertEqual(b_det["bot_passed"], 2)
        self.assertTrue(b_det["player_config_byte_identical"])

        bad_bot = json.loads(json.dumps(good_bot))
        bad_bot["suite_b_profile_audio"]["parity"]["disk_player_config"]["byte_identical"] = False
        b_errs_bad, _, _ = sal.validate_bot_profile_report(bad_bot)
        self.assertTrue(any("player.config" in e for e in b_errs_bad))

    def test_find_free_display_num_returns_int_in_range(self) -> None:
        disp = sal.find_free_display_num(start=120, end=180)
        self.assertGreaterEqual(disp, 120)
        self.assertLess(disp, 180)

    def test_stage_godot_repo_links_exposes_re_src_and_reference(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stage_root = Path(tmp) / "stage"
            stage_root.mkdir()
            ref_dir = Path(tmp) / "reference"
            sa._stage_godot_repo_links(REPO_ROOT, ref_dir, stage_root)
            self.assertFalse((stage_root / ".reference").is_symlink())
            ref_dir.mkdir()
            sa._stage_godot_repo_links(REPO_ROOT, ref_dir, stage_root)
            self.assertTrue((stage_root / "re" / "fixtures" / "replay_player84.txt").is_file())
            self.assertTrue((stage_root / "re" / "recovered-src").is_dir())
            self.assertTrue((stage_root / "src" / "lib.rs").is_file())
            self.assertTrue((stage_root / ".reference").is_symlink())
            self.assertEqual((stage_root / ".reference").resolve(), ref_dir.resolve())

    def test_selftest_failure_counts_are_distinct_from_coverage(self) -> None:
        coverage = {"checks": 783, "expected": 783, "groups": 34, "missing": 0}
        terminal = "SELFTEST 782 passed, 1 failed\n"
        failure = sal._selftest_summary(terminal, coverage, False)
        self.assertIn("FAIL checks=783/783", failure)
        self.assertIn("reported 782 passed, 1 failed", failure)
        for log in ("", terminal * 2, terminal.replace("782", "783"), "SELFTEST bad"):
            self.assertNotIn("reported", sal._selftest_summary(log, coverage, False))
        skipped = "SELFTEST 718 passed, 0 failed, 2 skipped\n"
        partial = dict(coverage, checks=718, missing=65)
        self.assertIn("718 passed, 0 failed, 2 skipped", sal._selftest_summary(skipped, partial, False))
        self.assertEqual(sal._selftest_summary(terminal, None, False), "FAIL missing @@SELFTEST_COVERAGE")

    def test_godot_failure_keeps_assertion_above_unrelated_stack_tail(self) -> None:
        proc = subprocess.CompletedProcess(
            ["godot"], 1,
            "SELFTEST 782 passed, 1 failed\n  FAIL missing event\n@@SELFTEST_DONE code=1\n",
            "SCRIPT ERROR: missing node\n" + "    [2] _frames\n" * 60,
        )
        report = sal._godot_failure(proc)
        self.assertIn("782 passed, 1 failed", report)
        self.assertIn("FAIL missing event", report)
        self.assertIn("SCRIPT ERROR: missing node", report)
        self.assertNotIn("_frames", report)
        proc.returncode = 124
        proc.stderr += "Godot did not exit within 300s"
        self.assertIn("did not exit", sal._godot_failure(proc))
        proc.stdout, proc.stderr = "", "unclassified problem"
        self.assertEqual(sal._godot_failure(proc), "unclassified problem")

    import_ok = "Initialize godot-rust (test)\n[ DONE ] first_scan_filesystem\n"

    def test_shared_selftest_pipe_keeps_group_ends_and_errors_in_order(self) -> None:
        marker = "@@SELFTEST_GROUP one checks=1 fails=0 skips=0 total=1"
        error = sal.POLYGON_ERROR
        records = [
            (2, error), (1, marker), (2, "\x1b[31m" + error + "\x1b[0m"),
            (1, marker.replace("one", "two")), (1, "@@SELFTEST_DONE code=0"), (2, error),
        ]
        code = "import os\n" + "".join(f"os.write({fd}, {(line + chr(10)).encode()!r})\n"
                                         for fd, line in records)
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "selftest.gd"
            script.write_text('const GROUP_EXPECT := {\n    "one": 1,\n    "two": 1,\n}\n')
            proc = sal._run_headless([sys.executable, "-c", code], Path(tmp), {}, 10, merge=True)
            self.assertEqual((proc.returncode, proc.stderr), (0, ""))
            report = sal._polygon_errors(proc.stdout, script)
            self.assertEqual(report["count"], 3)
            self.assertEqual(
                [(r["line"], r["previous_group_end"], r["next_group_end"], r["after_done"])
                 for r in report["first"]],
                [(1, None, "one", False), (3, "one", "two", False), (6, "two", None, True)],
            )
            spam = marker.replace("one", "private") + "\n" + (error + "\n") * 80
            limited = sal._polygon_errors(spam, script)
            self.assertNotIn("private", json.dumps(limited))
            self.assertEqual((limited["count"], len(limited["first"])), (80, 16))
            self.assertEqual(limited["intervals"], [
                dict(previous_group_end=None, next_group_end=None, after_done=False, count=80)
            ])
            # The 16-row preview ends in the first interval. Counts must include
            # a second marker, messages on one line and errors after completion.
            tail = "\n".join([marker, error * 2, marker.replace("one", "two"), error,
                              "@@SELFTEST_DONE code=0", error, error])
            extra = sal._polygon_errors(spam + tail, script)
            self.assertEqual((extra["count"], len(extra["first"])), (85, 16))
            self.assertTrue(all(r["next_group_end"] == "one" for r in extra["first"]))
            self.assertEqual(extra["intervals"], [
                dict(previous_group_end=None, next_group_end="one", after_done=False, count=80),
                dict(previous_group_end="one", next_group_end="two", after_done=False, count=2),
                dict(previous_group_end="two", next_group_end=None, after_done=False, count=1),
                dict(previous_group_end="two", next_group_end=None, after_done=True, count=2),
            ])
            self.assertNotIn("private", json.dumps(extra))
            self.assertEqual(sal._polygon_errors(marker, script), {})

    def test_godot_timeout_after_success_marker_is_a_failed_run(self) -> None:
        output = (
            b"@@SELFTEST_COVERAGE groups=34 checks=783 expected=783 missing=0(claimed 0)\n"
            b"@@SELFTEST_DONE code=0\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = mock.Mock(repo_root=root, ref_dir=root / "ref", target_dir=root / "target")
            ctx.cargo_env.return_value = {}
            ctx.godot_bin_path.return_value = Path(sys.executable)
            ctx.dev_so_path.return_value = root / "dev.so"
            ctx.replays_dir_path.return_value = root / "replays"
            ctx.dev_so_path.return_value.touch()
            server = ctx.target_dir / "debug" / "examples" / "serve_match"
            server.parent.mkdir(parents=True)
            server.touch()
            (root / "client" / "assets").mkdir(parents=True)
            scripts = root / "client" / "tools"
            scripts.mkdir()
            (scripts / "gdext_check.gd").touch()
            spec = mock.Mock(group="godot")
            spec.name = "headless"

            def engine(cmd, **kw):
                self.assertGreater(kw["timeout"], 0)
                if "--import" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, self.import_ok, "")
                if "--selftest" in cmd:
                    raise subprocess.TimeoutExpired(cmd, kw["timeout"], output=output, stderr=b"late\xff")
                return subprocess.CompletedProcess(cmd, 0, "ok   case\n" * 24 + "GDEXT 24 passed, 0 failed\n", "")

            with mock.patch.object(sal, "HEADLESS_CHECKS", {"gdext_check.gd"}), \
                    mock.patch.object(sal.subprocess, "run", side_effect=engine):
                result = sal.run_godot_suite(ctx, spec)
            self.assertEqual(result.status, "fail")
            self.assertNotEqual(result.rc, 0)
            self.assertEqual(result.details["check_scripts_passed"], 1)
            self.assertEqual(result.details["selftest_coverage"]["checks"], 783)
            self.assertFalse(result.details["selftest_ok"])
            self.assertIn("did not exit", result.summary_tail)

    def test_independent_checks_need_their_own_success_summary(self) -> None:
        names = {p.name for p in (REPO_ROOT / "client/tools").glob("*_check.gd")}
        self.assertEqual(names, sal.HEADLESS_CHECKS)
        self.assertEqual(len(names), 24)
        for name, line, count in (
            ("spike_class", "ok   case\n" * 27 + "SPIKE 27 passed, 0 failed", 27),
            ("media_capture", "MEDIA_CAPTURE checks=14 failures=0", 14),
            ("server_lifetime", "SERVER_LIFETIME 25 passed, 0 failed, port 35245", 25),
            ("setup_messages", "SETUP_MESSAGES 227 passed, 0 failed, 21 steps", 227),
            ("setup_rows", "SETUP_ROWS 1213 passed, 0 failed, 60 steps", 1213),
        ):
            self.assertEqual(sal._check_summary(name + "_check.gd", line), count)
        for name, log in (
            ("recovered_view", "SCRIPT ERROR: Expected host absent\nRECOVERED_VIEW 4 passed, 0 failed"),
            ("signal_classes", "SIGNAL_CLASSES 174 passed, 0 failed"),
            ("server_lifetime", "SERVER_LIFETIME 25 passed, 0 failed, port 0"),
            ("server_lifetime", "SERVER_LIFETIME 25 passed, 0 failed, port 35246"),
            ("setup_rows", "SETUP_ROWS 1213 passed, 0 failed, 24 steps"),
            ("setup_messages", "SETUP_MESSAGES 227 passed, 0 failed, 20 steps"),
            ("setup_messages", "TITLES []\nSETUP_MESSAGES 227 passed, 0 failed, 21 steps"),
        ):
            with self.subTest(log=log), self.assertRaises(ValueError):
                sal._check_summary(name + "_check.gd", log)
        ok = "ok   flow\n" * 230 + "PLAY_FLOW 230 passed, 0 failed\n"
        self.assertEqual(sal._check_summary("play_flow_check.gd", ok), 230)
        for bad in (
            "", "OTHER 230 passed, 0 failed", ok * 2, ok.replace("230", "0"),
            ok.replace("0 failed", "1 failed"), "      SKIP unavailable replay\n" + ok,
            "FAIL test\n" + ok, "SCRIPT ERROR: bad handler\n" + ok,
        ):
            with self.subTest(log=bad), self.assertRaises(ValueError):
                sal._check_summary("play_flow_check.gd", bad)

    def test_godot_assertion_lines_match_terminal_count(self) -> None:
        from test_godot_expected import SIGNAL_LOG, view_records

        printed = {p.name for p in (REPO_ROOT / "client/tools").glob("*_check.gd")
                   if 'print("ok   %s"' in p.read_text(encoding="utf-8")}
        self.assertEqual(printed, sal.PRINTED_CHECKS)
        ok = "ok   one\nok   two\n"
        for name in sorted(printed):
            label = "SPIKE" if name == "spike_class_check.gd" else name.removesuffix("_check.gd").upper()
            diagnostics = {
                "recovered_view_check.gd": "".join(view_records()),
                "signal_classes_check.gd": SIGNAL_LOG,
            }.get(name, "")
            summary = f"{label} 2 passed, 0 failed\n"
            self.assertEqual(sal._check_summary(name, ok + summary + diagnostics), 2)
            for bad in (summary, "ok   one\n" + summary, ok * 2 + summary, summary + ok,
                        "ok   \n" * 2 + summary):
                with self.subTest(name=name, report=bad), self.assertRaises(ValueError):
                    sal._check_summary(name, bad + diagnostics)

    def test_godot_suite_rejects_missing_script_and_unfinished_selftest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = mock.Mock(repo_root=root, ref_dir=root / "ref", target_dir=root / "target")
            ctx.cargo_env.return_value = {}
            ctx.godot_bin_path.return_value = Path(sys.executable)
            ctx.dev_so_path.return_value = root / "dev.so"
            ctx.replays_dir_path.return_value = root / "replays"
            ctx.dev_so_path.return_value.touch()
            server = ctx.target_dir / "debug" / "examples" / "serve_match"
            server.parent.mkdir(parents=True)
            server.touch()
            (root / "client" / "assets").mkdir(parents=True)
            scripts = root / "client" / "tools"
            scripts.mkdir()
            (scripts / "selftest.gd").write_text('const GROUP_EXPECT := {\n    "one": 2,\n}\n')
            spec = mock.Mock(group="godot")
            spec.name = "headless"
            success = (
                "@@SELFTEST_GROUP one checks=2 fails=0 skips=0 total=2\n"
                "@@SELFTEST_COVERAGE groups=1 checks=2 expected=2 missing=0(claimed 0 / degraded 0 / silent 0)\n"
                "SELFTEST 2 passed, 0 failed\n@@SELFTEST_DONE code=0\n"
            )
            summary = "ok   flow\n" * 230 + "PLAY_FLOW 230 passed, 0 failed\n"

            overrides = {
                "GW2_SETUP_TRACE": "paired", "GW2_SETUP_ROWS": "other",
                "GW2_SELFTEST_GROUP_DUMP": "1",
            }
            ctx.cargo_env.return_value = overrides.copy()

            def audit(st=success, report=summary, editor=self.import_ok, selftest_rc=0):
                def engine(cmd, **kw):
                    self.assertTrue(overrides.keys().isdisjoint(kw["env"]))
                    self.assertEqual(kw["stderr"], subprocess.STDOUT if "--selftest" in cmd else subprocess.PIPE)
                    text = st if "--selftest" in cmd else report if "--script" in cmd else editor
                    rc = selftest_rc if "--selftest" in cmd else 0
                    return subprocess.CompletedProcess(cmd, rc, text, "")

                with mock.patch.object(sal, "HEADLESS_CHECKS", {"play_flow_check.gd"}), \
                        mock.patch.object(sal.subprocess, "run", side_effect=engine):
                    return sal.run_godot_suite(ctx, spec)

            self.assertEqual(audit().status, "fail")
            (scripts / "play_flow_check.gd").touch()
            passed = audit()
            self.assertEqual(passed.status, "pass")
            self.assertIn("selftest=PASS 2/2", passed.summary_tail)
            marker = ("@@SELFTEST_CAMPAIGN_FAILURE level=10 reason=timeout request_ms=141 "
                      "wait_ms=3001 polls=78 state=Setup entities=1 tick=23")
            failed = audit(st=marker + "\n" + success)
            self.assertEqual(failed.status, "fail")
            self.assertFalse(failed.details["selftest_ok"])
            self.assertEqual(failed.details["campaign_failures"], [marker])
            self.assertIn(marker, failed.summary_tail)
            self.assertIn("selftest=FAIL checks=2/2", failed.summary_tail)
            report = success.replace("fails=0", "fails=1").replace("2 passed, 0 failed", "1 passed, 1 failed")
            failed = audit(st=marker + "\n" + report.replace("code=0", "code=1"), selftest_rc=1)
            self.assertEqual(failed.status, "fail")
            self.assertIn("reported 1 passed, 1 failed", failed.summary_tail)
            self.assertIn(marker, failed.summary_tail)
            self.assertEqual(audit(st=success + "partialERROR: hidden").status, "fail")
            for prefix in ("", "partial"):
                injected = audit(st=success + prefix + sal.POLYGON_ERROR)
                self.assertEqual(injected.status, "fail")
                self.assertFalse(injected.details["selftest_ok"])
                self.assertIn("selftest polygon errors=1", injected.summary_tail)
                record = injected.details["selftest_polygon_errors"]["first"][0]
                self.assertEqual(record["previous_group_end"], "one")
                self.assertTrue(record["after_done"])
            for evidence in ("", "ERROR: broken\n" + self.import_ok, "Initialize godot-rust (x)\n",
                             "[ DONE ] first_scan_filesystem\n"):
                with self.subTest(evidence=evidence):
                    self.assertEqual(audit(editor=evidence).status, "fail")
            for bad in ("ERROR: broken", "CrashHandlerException: oh", "Program crashed with signal 11"):
                self.assertEqual(audit(st=success + bad).status, "fail")
                self.assertEqual(audit(report=summary + bad).status, "fail")
            self.assertEqual(ctx.cargo_env.return_value, overrides)
            group, coverage, summary_line, done = success.splitlines()
            for lines in (
                [coverage, group, summary_line, done],
                [group, summary_line, coverage, done],
                [group, coverage, done, summary_line],
            ):
                with self.subTest(order=lines):
                    self.assertEqual(audit("\n".join(lines)).status, "fail")
            skipped = audit(report="      SKIP unavailable replay\n" + summary)
            self.assertEqual(skipped.status, "fail")
            self.assertEqual(skipped.details["check_scripts_passed"], 0)
            self.assertEqual(skipped.details["check_scripts_skipped"], ["play_flow_check.gd"])
            for log in (
                success.split("\n", 1)[1], success.replace("one", "two"), success * 2,
                success.replace("degraded 0", "degraded 1"),
                success.rsplit("@@", 1)[0], success.replace("total=2", "total=3"),
                success.replace("skips=0", "skips=1"), success + "@@SELFTEST_SKIP failed\n",
                success.replace("2 passed", "1 passed"), success + "@@SELFTEST_TIMEOUT\n",
            ):
                with self.subTest(log=log):
                    self.assertEqual(audit(log).status, "fail")


    def test_selftest_coverage_parser_detects_full_and_degraded_runs(self) -> None:
        full_out = (
            "SELFTEST ok\n"
            "@@SELFTEST_COVERAGE groups=34 checks=780 expected=780 missing=0(claimed 0 / degraded 0 / silent 0)\n"
        )
        cov = sa.parse_selftest_coverage(full_out)
        self.assertEqual(cov, {"groups": 34, "checks": 780, "expected": 780, "missing": 0})

        degraded_out = (
            "@@SELFTEST_COVERAGE groups=34 checks=719 expected=780 missing=61(claimed 61 / degraded 0 / silent 0)\n"
        )
        dcov = sa.parse_selftest_coverage(degraded_out)
        self.assertIsNotNone(dcov)
        assert dcov is not None
        self.assertEqual(dcov["missing"], 61)
        self.assertNotEqual(dcov["checks"], dcov["expected"])
        self.assertIsNone(sa.parse_selftest_coverage("no coverage line here"))


class TestWorktreeReferenceResolution(unittest.TestCase):
    def test_worktree_falls_back_to_common_dir_and_missing_reference_fails_loudly(self) -> None:
        import dual_end_pilot as pilot
        import ref_paths

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            main_repo = base / "main-repo"
            worktree = base / "wt-share"
            main_repo.mkdir()

            def git(cwd: Path, *args: str) -> str:
                return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()

            git(main_repo, "init", "-q", "-b", "main")
            git(main_repo, "config", "--local", "core.hooksPath", str(main_repo / ".git/no-hooks"))
            git(main_repo, "config", "--local", "commit.gpgsign", "false")
            git(main_repo, "config", "--local", "user.name", "Audit Test")
            git(main_repo, "config", "--local", "user.email", "audit@example.invalid")
            git(main_repo, "commit", "--allow-empty", "-qm", "init")
            git(main_repo, "worktree", "add", "-q", "-b", "wt", str(worktree))

            # Negative 1: when `.reference` does not exist in worktree OR common parent,
            # resolver returns the non-existent worktree `.reference` (never falls back to real repo).
            missing = ref_paths.resolve_reference_dir(worktree)
            self.assertEqual(missing, worktree / ".reference")
            self.assertFalse(missing.exists())

            # Negative 2: build_step_plan does not inject fake upstream env when `.reference` is absent.
            ctx_missing = sa.AuditContext(
                repo_root=worktree,
                ref_dir=missing,
                venv_python=sys.executable,
                sys_python=sys.executable,
                target_dir=base / "target",
                base_ref="HEAD",
            )
            with mock.patch.dict("os.environ", {}, clear=True):
                ledger_steps = {s.name: s for s in sa.build_step_plan(ctx_missing, ["ledgers"])}
            self.assertEqual(ledger_steps["coverage_matrix_check"].env_overrides, ())
            self.assertEqual(ledger_steps["boundary_audit_check"].env_overrides, ())

            # Negative 3: dual_end_pilot.verify_original_assets fails loudly against missing `.reference/game`.
            with mock.patch.object(pilot, "GAME_DIR", missing / "game"):
                with self.assertRaises(FileNotFoundError):
                    pilot.verify_original_assets()

            # Negative 4: non-git directory without `.reference` fails loudly too.
            non_git = base / "not-a-repo"
            non_git.mkdir()
            non_git_ref = ref_paths.resolve_reference_dir(non_git)
            self.assertEqual(non_git_ref, non_git / ".reference")
            self.assertFalse(non_git_ref.exists())

            # Positive 1: once main_repo/.reference exists, worktree resolves it via git-common-dir.
            main_ref = main_repo / ".reference"
            (main_ref / "upstream").mkdir(parents=True)
            resolved = ref_paths.resolve_reference_dir(worktree)
            self.assertEqual(resolved, main_ref.resolve())

            ctx_wt = sa.AuditContext(
                repo_root=worktree,
                ref_dir=resolved,
                venv_python=sys.executable,
                sys_python=sys.executable,
                target_dir=base / "target",
                base_ref="HEAD",
            )
            with mock.patch.dict("os.environ", {}, clear=True):
                ledger_steps_wt = {s.name: s for s in sa.build_step_plan(ctx_wt, ["ledgers"])}
            self.assertEqual(
                dict(ledger_steps_wt["coverage_matrix_check"].env_overrides).get("COVERAGE_MATRIX_UPSTREAM"),
                str((main_ref / "upstream").resolve()),
            )

            # Positive 2: worktree-local `.reference` takes precedence over common-dir `.reference`.
            local_ref = worktree / ".reference"
            local_ref.mkdir()
            self.assertEqual(ref_paths.resolve_reference_dir(worktree), local_ref.resolve())


if __name__ == "__main__":
    unittest.main()
