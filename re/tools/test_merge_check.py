#!/usr/bin/env python3
"""Unit and real-Git tests for `re/tools/merge_check.py` and `re/tools/doc06_insert.py`.

Covers:
1. NUL-delimited binary parsing (`parse_name_status_z`, `parse_ls_tree_l_z`,
   `parse_numstat_binary_z`) across Chinese UTF-8, spaces, tabs, and newlines under
   both `core.quotePath=true` and `core.quotePath=false`.
2. Copy (`C*`) vs rename (`R*`) distinction on real Git diff bytes:
   - `C*` inspects ONLY destination (`dst_path`), never treating untouched `src_path` as deleted.
   - `R*` inspects BOTH `old_path` and `new_path` independently (single-end `--allow` rejected).
3. Size-tier (`blob_sizes`) and binary (`git_binary_paths`) detection on Chinese,
   tab-containing, and renamed binary paths under `core.quotePath=true`.
4. `doc06_insert.py` base-relative idempotency, renumbering + self-reference preservation,
   cross-reference difference detection, conflict-marker rejection, and `--index` handling.
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS_DIR))

import doc06_insert  # noqa: E402
import merge_check  # noqa: E402

MERGE_CHECK_SCRIPT = TOOLS_DIR / "merge_check.py"
DOC06_INSERT_SCRIPT = TOOLS_DIR / "doc06_insert.py"

GIT_ENV_STRIP_KEYS = (
    "GIT_DIR",
    "GIT_INDEX_FILE",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
)


class TestReplayArguments(unittest.TestCase):
    def test_replay_axes_and_snapshot(self):
        self.assertEqual(merge_check.parse_args([]).axes, ["fire", "batch", "batch_conv"])
        run = ["--run-tests", "--snapshot", "sample"]
        self.assertEqual(merge_check.parse_args(run + ["--axes", "batch"]).axes, ["batch"])
        cases = [["--run-tests"]]
        cases.extend(run + ["--axes", x] for x in ("", "fire,typo", "batch,batch", "batch_conv,"))
        for flags in cases:
            with self.subTest(flags=flags), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as err:
                    merge_check.parse_args(flags)
                self.assertEqual(err.exception.code, 2)


class _RealGitMixin(unittest.TestCase):
    def _clean_env(self) -> dict[str, str]:
        env = os.environ.copy()
        for key in GIT_ENV_STRIP_KEYS:
            env.pop(key, None)
        return env

    def _run(
        self, root: Path, cmd: list[str], *, check: bool = True, text: bool = True
    ) -> subprocess.CompletedProcess:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            env=self._clean_env(),
            capture_output=True,
            text=text,
            encoding="utf-8" if text else None,
            errors="replace" if text else None,
        )
        if check and proc.returncode != 0:
            self.fail(f"command {cmd!r} failed (rc={proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
        return proc

    def _git(self, root: Path, *args: str, check: bool = True) -> str:
        return self._run(root, ["git", *args], check=check).stdout.strip()

    def _init_repo(self, *, quote_path: bool = True) -> Path:
        tmp = tempfile.TemporaryDirectory(prefix="test-merge-check-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self._git(root, "init", "-q", "-b", "integration")
        self._git(root, "config", "--local", "user.name", "Merge Check Test")
        self._git(root, "config", "--local", "user.email", "merge-check-test@example.invalid")
        self._git(root, "config", "--local", "commit.gpgsign", "false")
        self._git(root, "config", "--local", "core.hooksPath", str(root / ".git/hooks-disabled"))
        self._git(root, "config", "--local", "core.quotePath", "true" if quote_path else "false")
        return root


class TestMergeCheckout(_RealGitMixin):
    """Real refs and files, simulated test/driver subprocesses only."""

    def setUp(self):
        self.root = self._init_repo()
        (self.root / ".gitignore").write_text(".reference/\n.agent-work/\n", encoding="utf-8")
        self.tracked = self.root / "re/fixtures/guardrails.json"
        self.tracked.parent.mkdir(parents=True)
        self.tracked.write_bytes(b"{}")
        self._git(self.root, "add", "-A")
        self._git(self.root, "commit", "-qm", "base")
        self.tracked.write_bytes(b'{"corpus":"candidate"}')
        self._git(self.root, "commit", "-qam", "candidate")
        self.snapshot = self.root / ".reference/custom"
        self.snapshot.mkdir(parents=True)
        (self.snapshot / "sample").write_bytes(b"private")
        self.flags = ["--repo", str(self.root), "--base", "HEAD^", "--no-report"]
        self.run_flags = ["--run-tests", "--snapshot", str(self.snapshot), "--axes", "batch",
                          "--workdir", ".agent-work/out"]
        self.output = io.StringIO()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(contextlib.redirect_stdout(self.output))
        stack.enter_context(mock.patch.dict(os.environ, self._clean_env(), clear=True))
        self.proc = subprocess.CompletedProcess([], 0, "test result: ok. 1 passed; 0 failed; 2 ignored;", "")
        self.runner = stack.enter_context(mock.patch.object(merge_check, "run", return_value=(self.proc, 0, "")))

    def test_history_is_static_only(self):
        flags = self.flags + ["--cg", "HEAD^"]
        self.assertEqual(merge_check.main(flags), 0)
        self.assertIn("D 未运行", self.output.getvalue())
        with self.assertRaisesRegex(merge_check.EnvError, "HEAD .*与目标"):
            merge_check.main(flags + self.run_flags)
        self.runner.assert_not_called()

    def test_dirty_checkout(self):
        flags = self.flags + ["--branch", "HEAD"] + self.run_flags
        (self.root / "new.rs").write_bytes(b"local")
        with self.assertRaisesRegex(merge_check.EnvError, "未跟踪"):
            merge_check.main(flags)
        self.tracked.write_bytes(b"modified")
        for staged in (False, True):
            if staged:
                self._git(self.root, "add", "--", "re/fixtures/guardrails.json")
            with self.assertRaisesRegex(merge_check.EnvError, "暂存区或工作树"):
                merge_check.main(flags)
        self.runner.assert_not_called()

    def test_hidden_changes_are_not_clean(self):
        path = "re/fixtures/guardrails.json"
        self._git(self.root, "update-index", "--assume-unchanged", path)
        self.tracked.write_bytes(b"local")
        self.assertFalse(self._git(self.root, "status", "--porcelain"))
        with self.assertRaisesRegex(merge_check.EnvError, "assume-unchanged"):
            merge_check.main(self.flags + ["--cg", "HEAD"] + self.run_flags)
        self.runner.assert_not_called()

    def test_clean_checkout_with_ignored_inputs(self):
        flags = self.flags + ["--branch", "HEAD"] + self.run_flags
        self.assertEqual(merge_check.main(flags), 0)
        self.assertTrue((self.root / ".agent-work/out").is_dir())
        self.assertIn("2 ignored", self.output.getvalue())
        self.assertIn("未运行全部三轴", self.output.getvalue())
        self.assertIn(self._git(self.root, "rev-parse", "HEAD"), self.output.getvalue())
        replay, check = [call.args[0] for call in self.runner.call_args_list[-2:]]
        self.assertEqual(replay[replay.index("--dir") + 1], str(self.snapshot))
        self.assertEqual(check[check.index("--snapshot") + 1], str(self.snapshot))
        self.proc.stdout = "test result: ok. 0 passed; 0 failed; 2 ignored;"
        self.assertEqual(merge_check.main(flags), 1)
        self.assertIn("未见执行结果", self.output.getvalue())

    def test_reject_preexisting_outputs_even_if_outside_snapshot(self):
        work = self.root / ".agent-work/out"
        work.mkdir(parents=True)
        for suffix in ("jsonl", "queues"):
            path = work / ("batch." + suffix)
            path.write_bytes(b"stale")
            with self.assertRaisesRegex(merge_check.EnvError, "输出已存在"):
                merge_check.main(self.flags + ["--cg", "HEAD"] + self.run_flags)
            self.assertEqual(path.read_bytes(), b"stale")
            path.unlink()
        self.runner.assert_not_called()

    def test_order_axes_for_closure_checks(self):
        flags = self.flags + ["--branch", "HEAD"] + self.run_flags + ["--axes", "batch,fire,batch_conv"]
        self.assertEqual(merge_check.main(flags), 0)
        calls = [c.args[0] for c in self.runner.call_args_list]
        self.assertTrue(all("--queues" in c for c in calls if "--example" in c))
        removals, queue = calls[-2:]
        self.assertEqual(removals[1], "re/tools/removal_replays.py")
        self.assertEqual(queue[1], "re/tools/replay_queue_trace.py")
        self.assertEqual([Path(p).name for p in queue[-3:]], ["fire.queues", "batch.queues", "batch_conv.queues"])

    def test_queue_failure_blocks_complete_checks(self):
        flags = self.flags + ["--branch", "HEAD"] + self.run_flags + ["--axes", "fire,batch,batch_conv"]

        def fail_queue(cmd, repo, label):
            if label == "replay_queue_trace":
                return subprocess.CompletedProcess(cmd, 1, "", "mismatch"), 0.0, label
            return self.runner.return_value

        self.runner.side_effect = fail_queue
        self.assertEqual(merge_check.main(flags), 1)
        self.assertIn("replay_queue_trace 失败", self.output.getvalue())

    def test_skipped_sessions_cannot_report_complete(self):
        self.proc.stderr = "SKIP 6 replay clock sessions: frozen snapshot unavailable"
        self.assertEqual(merge_check.main(self.flags + ["--cg", "HEAD"] + self.run_flags), 1)
        self.assertIn("未执行 6 replay clock sessions", self.output.getvalue())
        self.assertNotIn("✅ ① cargo test", self.output.getvalue())

    def test_head_moves_during_run(self):
        def change_head(*_args):
            self._git(self.root, "commit", "--allow-empty", "-qm", "different")
            self.runner.side_effect = None
            return self.runner.return_value

        self.runner.side_effect = change_head
        with self.assertRaisesRegex(merge_check.EnvError, "D 结果作废"):
            merge_check.main(self.flags + ["--cg", "HEAD"] + self.run_flags)

    def test_wrong_repository_or_missing_snapshot(self):
        flags = self.flags + ["--cg", "HEAD"] + self.run_flags
        with self.assertRaisesRegex(merge_check.EnvError, "工作树根目录"):
            merge_check.main(flags + ["--repo", str(self.snapshot)])
        with self.assertRaisesRegex(merge_check.EnvError, "目录不存在"):
            merge_check.main(flags + ["--snapshot", "absent"])
        with self.assertRaisesRegex(merge_check.EnvError, "不得写入"):
            merge_check.main(flags + ["--workdir", str(self.snapshot / "out")])
        self.assertFalse((self.snapshot / "out").exists())
        self.runner.assert_not_called()


class TestMergeCheckNulAndPolicy(_RealGitMixin):
    def test_all_oversized_paths_count_even_when_preview_is_shortened(self) -> None:
        root = self._init_repo()
        self._git(root, "commit", "--allow-empty", "-qm", "baseline")
        for n in range(6):
            (root / f"page-{n}.md").write_bytes(b"x" * (100 * 1024 + 1))
        self._git(root, "add", "--", *(f"page-{n}.md" for n in range(6)))
        self._git(root, "commit", "-qm", "six large pages")
        proc = self._run(root, [
            sys.executable, str(MERGE_CHECK_SCRIPT), "--repo", str(root),
            "--base", "HEAD^", "--branch", "HEAD", "--no-report", "--color", "never",
        ], check=False)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("6 个阻断项", proc.stdout)
        self.assertIn("page-5.md", proc.stdout)

    def test_parse_name_status_z_copy_vs_rename_with_real_git_bytes(self) -> None:
        root = self._init_repo(quote_path=True)
        shared_a = "# protected panel script A\n" * 40
        shared_b = "# outside script B\n" * 40
        shared_c = "# protected panel script C\n" * 40
        shared_d = "# protected rename source D\n" * 40

        (root / "client/src").mkdir(parents=True)
        (root / "client/src/a.gd").write_text(shared_a, encoding="utf-8")
        (root / "outside.gd").write_text(shared_b, encoding="utf-8")
        (root / "client/src/c.gd").write_text(shared_c, encoding="utf-8")
        (root / "client/src/d.gd").write_text(shared_d, encoding="utf-8")
        self._git(root, "add", "-A")
        self._git(root, "commit", "-qm", "base")
        base_sha = self._git(root, "rev-parse", "HEAD")

        self._git(root, "switch", "-qc", "topic")
        # 1) Copy OUT of protected zone (client/src/a.gd untouched -> copied_out.gd)
        (root / "copied_out.gd").write_text(shared_a, encoding="utf-8")
        # 2) Copy INTO protected zone (outside.gd untouched -> client/src/copied_in.gd)
        (root / "client/src/copied_in.gd").write_text(shared_b, encoding="utf-8")
        # 3) Copy WITHIN protected zone (client/src/c.gd untouched -> client/src/c_copy.gd)
        (root / "client/src/c_copy.gd").write_text(shared_c, encoding="utf-8")
        # 4) Rename OUT of protected zone (client/src/d.gd -> moved_out.gd)
        self._git(root, "mv", "client/src/d.gd", "moved_out.gd")
        self._git(root, "add", "-A")
        self._git(root, "commit", "-qm", "copies and rename")
        topic_sha = self._git(root, "rev-parse", "HEAD")

        raw = self._run(
            root,
            [
                "git",
                "-c",
                "core.quotePath=false",
                "diff",
                "--name-status",
                "-C",
                "--find-copies-harder",
                "-z",
                base_sha,
                topic_sha,
                "--",
            ],
            text=False,
        ).stdout
        rows = merge_check.parse_name_status_z(raw)
        by_dest = {p: (st, old) for st, p, old in rows}

        self.assertTrue(by_dest["copied_out.gd"][0].startswith("C"), rows)
        self.assertEqual(by_dest["copied_out.gd"][1], "client/src/a.gd")
        self.assertTrue(by_dest["client/src/copied_in.gd"][0].startswith("C"), rows)
        self.assertEqual(by_dest["client/src/copied_in.gd"][1], "outside.gd")
        self.assertTrue(by_dest["client/src/c_copy.gd"][0].startswith("C"), rows)
        self.assertEqual(by_dest["client/src/c_copy.gd"][1], "client/src/c.gd")
        self.assertTrue(by_dest["moved_out.gd"][0].startswith("R"), rows)
        self.assertEqual(by_dest["moved_out.gd"][1], "client/src/d.gd")

        hits = merge_check.collect_forbidden_hits(rows, allow=[], report_lines=[])
        hit_paths = sorted(p for p, _why, _how, _st in hits)
        # Untouched copy sources (client/src/a.gd, client/src/c.gd) MUST NOT be flagged.
        # Protected copy destinations (copied_in.gd, c_copy.gd) and rename old path (d.gd) MUST be flagged.
        self.assertEqual(
            hit_paths,
            ["client/src/c_copy.gd", "client/src/copied_in.gd", "client/src/d.gd"],
        )

    def test_nul_parser_handles_newline_tab_and_utf8_paths(self) -> None:
        raw_ns = (
            b"R100\x00client/src/\xe6\x97\xa7\t\xe5\x90\x8d.gd\x00"
            b"client/src/\xe6\x96\xb0\n\xe5\x90\x8d.gd\x00"
            b"C100\x00src/lib.rs\x00notes/copy\tlib.txt\x00"
        )
        rows = merge_check.parse_name_status_z(raw_ns)
        self.assertEqual(
            rows,
            [
                ("R100", "client/src/新\n名.gd", "client/src/旧\t名.gd"),
                ("C100", "notes/copy\tlib.txt", "src/lib.rs"),
            ],
        )
        hits = merge_check.collect_forbidden_hits(
            rows, allow=["client/src/旧\t名.gd"], report_lines=[]
        )
        self.assertEqual(len(hits), 2)
        allowed_map = {p: how for p, _why, how, _st in hits}
        self.assertIsNotNone(allowed_map["client/src/旧\t名.gd"])
        self.assertIsNone(allowed_map["client/src/新\n名.gd"])

        raw_numstat = (
            b"-\t-\t\x00old\tbin.dat\x00data/\xe4\xb8\xad\xe6\x96\x87\tbin.dat\x00"
            b"-\t-\tdata/plain\nbin.dat\x00"
            b"12\t3\tdocs/text\tfile.md\x00"
        )
        bins = merge_check.parse_numstat_binary_z(raw_numstat)
        self.assertEqual(bins, {"data/中文\tbin.dat", "data/plain\nbin.dat"})

    def test_size_and_binary_gates_on_chinese_and_tab_filenames_quotepath_true(self) -> None:
        for quote_path in (True, False):
            # 1) Tier 1 >100 KB Chinese & tab docs blocked even with core.quotePath=true.
            for rel in ("docs/中文超大文档.md", "docs/big\ttab.md"):
                with self.subTest(case="large-tier1", rel=rel, quote_path=quote_path):
                    root = self._init_repo(quote_path=quote_path)
                    (root / "base.txt").write_text("base\n", encoding="utf-8")
                    self._git(root, "add", "-A")
                    self._git(root, "commit", "-qm", "base")
                    base_sha = self._git(root, "rev-parse", "HEAD")

                    self._git(root, "switch", "-qc", "topic")
                    (root / rel).parent.mkdir(parents=True, exist_ok=True)
                    (root / rel).write_bytes(b"a" * (150 * 1024))
                    self._git(root, "add", "--", rel)
                    self._git(root, "commit", "-qm", "add oversized doc")
                    topic_sha = self._git(root, "rev-parse", "HEAD")

                    proc = self._run(
                        root,
                        [
                            sys.executable,
                            str(MERGE_CHECK_SCRIPT),
                            "--repo",
                            str(root),
                            "--base",
                            base_sha,
                            "--branch",
                            topic_sha,
                            "--no-report",
                            "--color",
                            "never",
                        ],
                        check=False,
                    )
                    self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                    self.assertIn(rel, proc.stdout)

            # 2) Tier 2 Chinese fixture within 8 MB passes.
            with self.subTest(case="ok-tier2-chinese", quote_path=quote_path):
                root = self._init_repo(quote_path=quote_path)
                (root / "base.txt").write_text("base\n", encoding="utf-8")
                self._git(root, "add", "-A")
                self._git(root, "commit", "-qm", "base")
                base_sha = self._git(root, "rev-parse", "HEAD")

                self._git(root, "switch", "-qc", "topic")
                rel = "re/fixtures/中文真值表.tsv"
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_bytes(b"col\n" * (60 * 1024))  # 240 KB (< 8 MB, > 100 KB)
                self._git(root, "add", "--", rel)
                self._git(root, "commit", "-qm", "add chinese tier2 fixture")
                topic_sha = self._git(root, "rev-parse", "HEAD")

                proc = self._run(
                    root,
                    [
                        sys.executable,
                        str(MERGE_CHECK_SCRIPT),
                        "--repo",
                        str(root),
                        "--base",
                        base_sha,
                        "--branch",
                        topic_sha,
                        "--no-report",
                        "--color",
                        "never",
                    ],
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

            # 3) Tier 3 binary (no binary extension, NUL bytes) with Chinese, tab, and rename.
            for mode in ("add-chinese-tab", "rename-binary"):
                with self.subTest(case=mode, quote_path=quote_path):
                    root = self._init_repo(quote_path=quote_path)
                    (root / "base.txt").write_text("base\n", encoding="utf-8")
                    if mode == "rename-binary":
                        (root / "seed.dat").write_bytes(b"\x00\x01\x02\x03" * 32)
                    self._git(root, "add", "-A")
                    self._git(root, "commit", "-qm", "base")
                    base_sha = self._git(root, "rev-parse", "HEAD")

                    self._git(root, "switch", "-qc", "topic")
                    target_rel = "data/中文\t二进.dat"
                    (root / target_rel).parent.mkdir(parents=True, exist_ok=True)
                    if mode == "rename-binary":
                        self._git(root, "mv", "seed.dat", target_rel)
                    else:
                        (root / target_rel).write_bytes(b"\x00\x01\x02\x03" * 32)
                        self._git(root, "add", "--", target_rel)
                    self._git(root, "commit", "-qm", "binary change")
                    topic_sha = self._git(root, "rev-parse", "HEAD")

                    proc = self._run(
                        root,
                        [
                            sys.executable,
                            str(MERGE_CHECK_SCRIPT),
                            "--repo",
                            str(root),
                            "--base",
                            base_sha,
                            "--branch",
                            topic_sha,
                            "--no-report",
                            "--color",
                            "never",
                        ],
                        check=False,
                    )
                    self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                    self.assertIn(target_rel, proc.stdout)

    def test_latest_report_handles_chinese_filename_under_quotepath_true(self) -> None:
        root = self._init_repo(quote_path=True)
        rep = root / "dispatch/reports/2026-12-18-中文报告.md"
        rep.parent.mkdir(parents=True, exist_ok=True)
        rep.write_text("# 报告\n\n## 遗留\n- 无\n\n## 建议\n- 无\n", encoding="utf-8")
        self._git(root, "add", "-A")
        self._git(root, "commit", "-qm", "add chinese report")

        latest, rows = merge_check.latest_report(root, "HEAD", "dispatch/reports")
        self.assertEqual(latest, "dispatch/reports/2026-12-18-中文报告.md")
        self.assertEqual(len(rows), 1)


class TestDoc06InsertIdempotency(_RealGitMixin):
    def test_body_hash_and_sections_added_relative_to(self) -> None:
        base_doc = "# Demo\n\n## 1. Base\n\nFirst.\n"
        src_doc = base_doc + "\n## 2. Added\n\n### 2.1 Sub\n\nSee §2.1 and §1.1.\n"
        renumbered = "# Demo\n\n## 1. Base\n\nFirst.\n\n## 9. Added\n\n### 9.1 Sub\n\nSee §9.1 and §1.1.\n"
        mutated_xref = renumbered.replace("§1.1", "§1.2")

        _, base_secs = doc06_insert.split_sections(base_doc)
        _, src_secs = doc06_insert.split_sections(src_doc)
        _, renum_secs = doc06_insert.split_sections(renumbered)
        _, mut_secs = doc06_insert.split_sections(mutated_xref)

        added = doc06_insert.sections_added_relative_to(src_secs, base_secs)
        self.assertEqual([n for n, _ in added], [2])
        self.assertEqual(doc06_insert.body_hash(src_secs[1][1]), doc06_insert.body_hash(renum_secs[1][1]))
        self.assertNotEqual(doc06_insert.body_hash(src_secs[1][1]), doc06_insert.body_hash(mut_secs[1][1]))

    def test_standalone_insert_renumber_and_second_run_idempotency(self) -> None:
        root = self._init_repo()
        doc = root / "re/docs/06-verification.md"
        doc.parent.mkdir(parents=True)
        base_doc = "# Verification\n\n## 1. Base\n\nBase text.\n"
        doc.write_text(base_doc, encoding="utf-8")
        self._git(root, "add", "-A")
        self._git(root, "commit", "-qm", "base")

        # Topic adds §2 with subsection ### 2.1 and self-ref §2.1 plus cross-ref §1.1.
        self._git(root, "switch", "-qc", "topic")
        topic_sec = (
            "\n## 2. Feature X\n\n"
            "### 2.1 Details\n\n"
            "Self ref §2.1 and cross ref §1.1.\n"
        )
        doc.write_text(base_doc + topic_sec, encoding="utf-8")
        self._git(root, "add", "-A")
        self._git(root, "commit", "-qm", "topic feature X")
        topic_sha = self._git(root, "rev-parse", "HEAD")

        # Integration independently adds §2 Other.
        self._git(root, "switch", "-q", "integration")
        doc.write_text(base_doc + "\n## 2. Other\n\nOther body.\n", encoding="utf-8")
        self._git(root, "add", "-A")
        self._git(root, "commit", "-qm", "integration other")
        base_sha = self._git(root, "rev-parse", "HEAD")

        # First run inserts Feature X renumbered to §3 (including ### 3.1 and §3.1, keeping §1.1).
        p1 = self._run(
            root,
            [
                sys.executable,
                str(DOC06_INSERT_SCRIPT),
                "--from-ref",
                topic_sha,
                "--base-ref",
                base_sha,
                "--title-match",
                "Feature X",
            ],
            check=False,
        )
        self.assertEqual(p1.returncode, 0, p1.stdout + p1.stderr)
        after1 = doc.read_text(encoding="utf-8")
        self.assertIn("## 3. Feature X", after1)
        self.assertIn("### 3.1 Details", after1)
        self.assertIn("Self ref §3.1 and cross ref §1.1.", after1)
        self.assertEqual(after1.count("Feature X"), 1)

        # Second run MUST be idempotent (rc=0, exact same text, still 1 section).
        p2 = self._run(
            root,
            [
                sys.executable,
                str(DOC06_INSERT_SCRIPT),
                "--from-ref",
                topic_sha,
                "--base-ref",
                base_sha,
                "--title-match",
                "Feature X",
            ],
            check=False,
        )
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
        self.assertEqual(doc.read_text(encoding="utf-8"), after1)

        # Mutating cross-ref §1.1 -> §1.9 MUST be detected as differing body (rc=2).
        doc.write_text(after1.replace("§1.1", "§1.9"), encoding="utf-8")
        p3 = self._run(
            root,
            [
                sys.executable,
                str(DOC06_INSERT_SCRIPT),
                "--from-ref",
                topic_sha,
                "--base-ref",
                base_sha,
                "--title-match",
                "Feature X",
            ],
            check=False,
        )
        self.assertEqual(p3.returncode, 2, p3.stdout + p3.stderr)

    def test_conflict_markers_and_ambiguous_index(self) -> None:
        root = self._init_repo()
        doc = root / "re/docs/06-verification.md"
        doc.parent.mkdir(parents=True)
        base_doc = "# Verification\n\n## 1. Base\n\nBase.\n"
        doc.write_text(base_doc, encoding="utf-8")
        self._git(root, "add", "-A")
        self._git(root, "commit", "-qm", "base")
        base_sha = self._git(root, "rev-parse", "HEAD")

        self._git(root, "switch", "-qc", "topic")
        doc.write_text(
            base_doc
            + "\n## 2. Batch A\n\nBody A.\n"
            + "\n## 3. Batch B\n\nBody B.\n",
            encoding="utf-8",
        )
        self._git(root, "add", "-A")
        self._git(root, "commit", "-qm", "add two batches")
        topic_sha = self._git(root, "rev-parse", "HEAD")
        self._git(root, "switch", "-q", "integration")

        # Ambiguous without --index -> rc=2.
        amb = self._run(
            root,
            [
                sys.executable,
                str(DOC06_INSERT_SCRIPT),
                "--from-ref",
                topic_sha,
                "--base-ref",
                base_sha,
                "--title-match",
                "Batch",
            ],
            check=False,
        )
        self.assertEqual(amb.returncode, 2, amb.stdout + amb.stderr)

        # Explicit --index 1 picks Batch B cleanly.
        idx = self._run(
            root,
            [
                sys.executable,
                str(DOC06_INSERT_SCRIPT),
                "--from-ref",
                topic_sha,
                "--base-ref",
                base_sha,
                "--title-match",
                "Batch",
                "--index",
                "1",
            ],
            check=False,
        )
        self.assertEqual(idx.returncode, 0, idx.stdout + idx.stderr)
        self.assertIn("Body B.", doc.read_text(encoding="utf-8"))
        self.assertNotIn("Body A.", doc.read_text(encoding="utf-8"))

        # Conflict markers in working doc -> rejected (rc=2).
        doc.write_text(
            base_doc + "<<<<<<< HEAD\nfoo\n=======\nbar\n>>>>>>> topic\n",
            encoding="utf-8",
        )
        conf = self._run(
            root,
            [
                sys.executable,
                str(DOC06_INSERT_SCRIPT),
                "--from-ref",
                topic_sha,
                "--base-ref",
                base_sha,
                "--title-match",
                "Batch A",
            ],
            check=False,
        )
        self.assertEqual(conf.returncode, 2, conf.stdout + conf.stderr)


if __name__ == "__main__":
    unittest.main()
