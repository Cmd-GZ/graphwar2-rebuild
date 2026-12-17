#!/usr/bin/env python3
"""Fault-injection and call-sequence tests for `re/tools/merge_agent.sh`.

Runs `merge_agent.sh` inside an isolated temporary directory with stub `git`
and `python3` binaries (zero real git writes, zero touches to the repository)
and asserts BOTH exact exit codes and exact recorded command sequences across
all 6 required cases plus hardening guards.
"""

from __future__ import annotations

import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
MERGE_SCRIPT = TOOLS_DIR / "merge_agent.sh"

BASE_BRANCH = "gemini"
BASE_SHA = "4b4333d8c255690f90a5241fd44810dc4a14e08e"
TARGET_BRANCH = "agent/topic"
TARGET_SHA = "1111111111111111111111111111111111111111"

REQUIRED_FILES = (
    "re/tools/merge_check.py",
    "re/tools/doc06_insert.py",
    "re/tools/coverage_matrix.py",
    "re/tools/function_coverage.py",
    "re/tools/docsec.py",
    "re/tools/check_doc_refs.py",
    "re/docs/06-verification.md",
    "re/docs/16-client.md",
)

STUB_DRIVER = r'''
import json
import os
import sys
from pathlib import Path

tool = sys.argv[1]
args = sys.argv[2:]
cfg_path = Path(os.environ["STUB_CFG"])
log_path = Path(os.environ["STUB_LOG"])
state_path = Path(os.environ["STUB_STATE"])

cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
if state_path.exists():
    state = json.loads(state_path.read_text(encoding="utf-8"))
else:
    state = {"merged": False, "added": False}

with log_path.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps([tool] + args, ensure_ascii=False) + "\n")


def save_state():
    state_path.write_text(json.dumps(state), encoding="utf-8")


if tool == "python3":
    script = args[0] if args else ""
    rc = int(cfg.get("python_rcs", {}).get(script, 0))
    if rc != 0:
        sys.stderr.write(f"stub python3 failure for {script} (rc={rc})\n")
    sys.exit(rc)

if tool != "git":
    sys.stderr.write(f"unexpected stub tool: {tool}\n")
    sys.exit(99)

if args == ["rev-parse", "--show-toplevel"]:
    sys.stdout.write(cfg["repo_root"] + "\n")
    sys.exit(0)

if args == ["rev-parse", "--verify", "--quiet", "MERGE_HEAD"]:
    if not state["merged"]:
        sys.exit(0 if cfg.get("pre_merge_head", False) else 1)
    sys.exit(0 if cfg.get("post_merge_head", True) else 1)

if args == ["diff", "--name-only", "--diff-filter=U"]:
    out = cfg.get("post_merge_unmerged", "") if state["merged"] else cfg.get("pre_unmerged", "")
    if out:
        sys.stdout.write(out)
    sys.exit(0)

if args == ["diff", "--cached", "--quiet"]:
    sys.exit(int(cfg.get("pre_cached_quiet_rc", 0)))

if args == ["diff", "--quiet"]:
    sys.exit(int(cfg.get("pre_worktree_quiet_rc", 0)))

if args == ["symbolic-ref", "--quiet", "--short", "HEAD"]:
    if cfg.get("detached_head", False):
        sys.exit(1)
    sys.stdout.write(cfg.get("current_branch", "gemini") + "\n")
    sys.exit(0)

if args == ["rev-parse", "--verify", "--quiet", "HEAD"]:
    sys.stdout.write(cfg["head_sha"] + "\n")
    sys.exit(0)

if len(args) == 4 and args[:3] == ["rev-parse", "--verify", "--quiet"]:
    ref = args[3]
    refs = cfg.get("refs", {})
    if ref in refs:
        sys.stdout.write(refs[ref] + "\n")
        sys.exit(0)
    sys.exit(1)

if len(args) == 4 and args[:2] == ["merge-base", "--is-ancestor"]:
    sys.exit(int(cfg.get("is_ancestor_rc", 1)))

if len(args) >= 4 and args[:3] == ["merge", "--no-commit", "--no-ff"]:
    state["merged"] = True
    save_state()
    rc = int(cfg.get("merge_rc", 0))
    msg = cfg.get("merge_output", "Automatic merge went well; stopped before committing as requested\n")
    if msg:
        sys.stdout.write(msg)
    sys.exit(rc)

if args == ["diff", "--name-only"]:
    out = cfg.get("post_merge_unstaged", "")
    if out:
        sys.stdout.write(out)
    sys.exit(0)

if args == ["diff", "--cached", "--name-only"]:
    out = cfg.get("post_add_staged", cfg.get("post_merge_staged", "")) if state["added"] else cfg.get("post_merge_staged", "")
    if out:
        sys.stdout.write(out)
    sys.exit(0)

if args and args[0] == "add":
    state["added"] = True
    save_state()
    rc = int(cfg.get("add_rc", 0))
    if rc != 0:
        sys.stderr.write("stub git add failed\n")
    sys.exit(rc)

if args and args[0] == "commit":
    rc = int(cfg.get("commit_rc", 0))
    if rc != 0:
        sys.stderr.write("stub git commit failed\n")
    sys.exit(rc)

if args == ["log", "--oneline", "-1"]:
    sys.stdout.write("2222222 merge: agent/topic\n")
    sys.exit(0)

sys.stderr.write(f"unexpected stub git invocation: {args!r}\n")
sys.exit(98)
'''


def _write_wrapper(path: Path, real_py: str, driver: Path, tool: str) -> None:
    content = (
        "#!/bin/sh\n"
        f"exec {shlex.quote(real_py)} {shlex.quote(str(driver))} {shlex.quote(tool)} \"$@\"\n"
    )
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class TestMergeAgent(unittest.TestCase):
    def _run_case(
        self,
        *,
        cfg_overrides: dict | None = None,
        remove_files: tuple[str, ...] = (),
        cli_args: list[str] | None = None,
        with_msg_file: bool = False,
    ) -> tuple[subprocess.CompletedProcess[str], list[list[str]], Path]:
        self._tmp = tempfile.TemporaryDirectory(prefix="test-merge-agent-")
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        repo = root / "repo"
        bin_dir = root / "bin"
        tmp_dir = root / "tmp"
        repo.mkdir()
        bin_dir.mkdir()
        tmp_dir.mkdir()

        for rel in REQUIRED_FILES:
            if rel in remove_files:
                continue
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# stub\n", encoding="utf-8")

        driver = root / "stub_driver.py"
        driver.write_text(STUB_DRIVER, encoding="utf-8")
        real_py = os.path.realpath(sys.executable)
        _write_wrapper(bin_dir / "git", real_py, driver, "git")
        _write_wrapper(bin_dir / "python3", real_py, driver, "python3")

        cfg = {
            "repo_root": str(repo),
            "current_branch": BASE_BRANCH,
            "head_sha": BASE_SHA,
            "refs": {
                f"{BASE_SHA}^{{commit}}": BASE_SHA,
                f"{TARGET_BRANCH}^{{commit}}": TARGET_SHA,
            },
            "is_ancestor_rc": 1,
            "pre_merge_head": False,
            "post_merge_head": True,
            "pre_unmerged": "",
            "post_merge_unmerged": "",
            "pre_cached_quiet_rc": 0,
            "pre_worktree_quiet_rc": 0,
            "merge_rc": 0,
            "post_merge_unstaged": "",
            "post_merge_staged": "src/foo.rs\n",
            "post_add_staged": "src/foo.rs\n",
            "python_rcs": {},
            "add_rc": 0,
            "commit_rc": 0,
        }
        if cfg_overrides:
            cfg.update(cfg_overrides)

        cfg_path = root / "cfg.json"
        log_path = root / "calls.jsonl"
        state_path = root / "state.json"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        if cli_args is None:
            cli_args = [
                TARGET_BRANCH,
                "--base",
                BASE_BRANCH,
                "--base-sha",
                BASE_SHA,
                "--stage",
                "src/foo.rs",
            ]
        if with_msg_file:
            msg_file = root / "commit_msg.txt"
            msg_file.write_text("merge: agent/topic reviewed\n", encoding="utf-8")
            cli_args = list(cli_args) + ["--message-file", str(msg_file)]

        env = os.environ.copy()
        env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
        env["TMPDIR"] = str(tmp_dir)
        env["STUB_CFG"] = str(cfg_path)
        env["STUB_LOG"] = str(log_path)
        env["STUB_STATE"] = str(state_path)

        proc = subprocess.run(
            ["bash", str(MERGE_SCRIPT)] + cli_args,
            cwd=str(repo),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        calls: list[list[str]] = []
        if log_path.exists():
            calls = [
                json.loads(line)
                for line in log_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        return proc, calls, tmp_dir

    @staticmethod
    def _preflight_calls() -> list[list[str]]:
        return [
            ["git", "rev-parse", "--show-toplevel"],
            ["git", "rev-parse", "--verify", "--quiet", "MERGE_HEAD"],
            ["git", "diff", "--name-only", "--diff-filter=U"],
            ["git", "diff", "--cached", "--quiet"],
            ["git", "diff", "--quiet"],
            ["git", "symbolic-ref", "--quiet", "--short", "HEAD"],
            ["git", "rev-parse", "--verify", "--quiet", "HEAD"],
            ["git", "rev-parse", "--verify", "--quiet", f"{BASE_SHA}^{{commit}}"],
            ["git", "rev-parse", "--verify", "--quiet", f"{TARGET_BRANCH}^{{commit}}"],
            ["git", "merge-base", "--is-ancestor", TARGET_SHA, BASE_SHA],
        ]

    @staticmethod
    def _assert_no_mutation_calls(tc: unittest.TestCase, calls: list[list[str]], *, allow_merge: bool) -> None:
        for call in calls:
            if call[:2] in (["git", "add"], ["git", "commit"], ["git", "checkout"], ["git", "log"]):
                tc.fail(f"forbidden post-failure git call recorded: {call!r}")
            if not allow_merge and call[:2] == ["git", "merge"]:
                tc.fail(f"forbidden git merge call recorded before check passed: {call!r}")

    # Case 1: missing checker script
    def test_1_missing_checker_script(self) -> None:
        for missing in ("re/tools/merge_check.py", "re/tools/docsec.py"):
            with self.subTest(missing=missing):
                proc, calls, tmp_dir = self._run_case(remove_files=(missing,))
                self.assertEqual(proc.returncode, 20, proc.stderr)
                self.assertIn(missing, proc.stderr)
                self.assertEqual(calls, self._preflight_calls())
                self._assert_no_mutation_calls(self, calls, allow_merge=False)
                self.assertEqual(list(tmp_dir.iterdir()), [])

    # Case 2: checker exits non-zero (both pre-merge and post-merge)
    def test_2_checker_exits_nonzero(self) -> None:
        with self.subTest(stage="pre-merge"):
            proc, calls, tmp_dir = self._run_case(
                cfg_overrides={"python_rcs": {"re/tools/merge_check.py": 1}}
            )
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertEqual(
                calls,
                self._preflight_calls()
                + [["python3", "re/tools/merge_check.py", "--branch", TARGET_BRANCH, "--base", BASE_BRANCH, "--no-report"]],
            )
            self._assert_no_mutation_calls(self, calls, allow_merge=False)
            self.assertEqual(list(tmp_dir.iterdir()), [])

        with self.subTest(stage="post-merge"):
            proc, calls, tmp_dir = self._run_case(
                cfg_overrides={"python_rcs": {"re/tools/docsec.py": 7}}
            )
            self.assertEqual(proc.returncode, 7, proc.stderr)
            self.assertEqual(
                calls,
                self._preflight_calls()
                + [
                    ["python3", "re/tools/merge_check.py", "--branch", TARGET_BRANCH, "--base", BASE_BRANCH, "--no-report"],
                    ["git", "merge", "--no-commit", "--no-ff", TARGET_BRANCH],
                    ["git", "diff", "--name-only", "--diff-filter=U"],
                    ["git", "rev-parse", "--verify", "--quiet", "MERGE_HEAD"],
                    ["python3", "re/tools/coverage_matrix.py", "--check"],
                    ["python3", "re/tools/function_coverage.py", "--check"],
                    ["python3", "re/tools/docsec.py", "check", "re/docs/06-verification.md"],
                ],
            )
            self._assert_no_mutation_calls(self, calls, allow_merge=True)
            self.assertEqual(list(tmp_dir.iterdir()), [])

    # Case 3: merge fails with zero U (unmerged) files
    def test_3_merge_fails_with_zero_u_files(self) -> None:
        proc, calls, tmp_dir = self._run_case(
            cfg_overrides={
                "merge_rc": 128,
                "merge_output": "fatal: refusing to merge unrelated histories\n",
                "post_merge_unmerged": "",
            }
        )
        self.assertEqual(proc.returncode, 4, proc.stderr)
        self.assertEqual(
            calls,
            self._preflight_calls()
            + [
                ["python3", "re/tools/merge_check.py", "--branch", TARGET_BRANCH, "--base", BASE_BRANCH, "--no-report"],
                ["git", "merge", "--no-commit", "--no-ff", TARGET_BRANCH],
                ["git", "diff", "--name-only", "--diff-filter=U"],
            ],
        )
        self._assert_no_mutation_calls(self, calls, allow_merge=True)
        self.assertEqual(list(tmp_dir.iterdir()), [])

    # Case 4: merge conflict (U files)
    def test_4_merge_conflict_u_files(self) -> None:
        proc, calls, tmp_dir = self._run_case(
            cfg_overrides={
                "merge_rc": 1,
                "merge_output": "CONFLICT (content): Merge conflict in re/docs/06-verification.md\n",
                "post_merge_unmerged": "re/docs/06-verification.md\nsrc/foo.rs\n",
            }
        )
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertIn("re/docs/06-verification.md", proc.stderr)
        self.assertEqual(
            calls,
            self._preflight_calls()
            + [
                ["python3", "re/tools/merge_check.py", "--branch", TARGET_BRANCH, "--base", BASE_BRANCH, "--no-report"],
                ["git", "merge", "--no-commit", "--no-ff", TARGET_BRANCH],
                ["git", "diff", "--name-only", "--diff-filter=U"],
            ],
        )
        self._assert_no_mutation_calls(self, calls, allow_merge=True)
        self.assertEqual(list(tmp_dir.iterdir()), [])

    # Case 5: commit failure
    def test_5_commit_failure(self) -> None:
        proc, calls, tmp_dir = self._run_case(cfg_overrides={"commit_rc": 1})
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(
            calls,
            self._preflight_calls()
            + [
                ["python3", "re/tools/merge_check.py", "--branch", TARGET_BRANCH, "--base", BASE_BRANCH, "--no-report"],
                ["git", "merge", "--no-commit", "--no-ff", TARGET_BRANCH],
                ["git", "diff", "--name-only", "--diff-filter=U"],
                ["git", "rev-parse", "--verify", "--quiet", "MERGE_HEAD"],
                ["python3", "re/tools/coverage_matrix.py", "--check"],
                ["python3", "re/tools/function_coverage.py", "--check"],
                ["python3", "re/tools/docsec.py", "check", "re/docs/06-verification.md"],
                ["python3", "re/tools/docsec.py", "check", "re/docs/16-client.md"],
                ["python3", "re/tools/check_doc_refs.py"],
                ["git", "diff", "--name-only"],
                ["git", "diff", "--cached", "--name-only"],
                ["git", "add", "--", "src/foo.rs"],
                ["git", "diff", "--cached", "--name-only"],
                ["git", "diff", "--name-only", "--diff-filter=U"],
                ["git", "commit", "-q", "-m", f"merge: {TARGET_BRANCH}"],
            ],
        )
        # Ensure git log was NOT called to mask commit failure
        self.assertFalse(any(c[:2] == ["git", "log"] for c in calls))
        self.assertEqual(list(tmp_dir.iterdir()), [])

    # Case 6: clean success
    def test_6_clean_success(self) -> None:
        proc, calls, tmp_dir = self._run_case(
            cfg_overrides={
                "post_merge_unstaged": "re/docs/06-verification.md\n",
                "post_merge_staged": "src/foo.rs\n",
                "post_add_staged": "src/foo.rs\nre/docs/06-verification.md\n",
            },
            cli_args=[
                TARGET_BRANCH,
                "--base",
                BASE_BRANCH,
                "--base-sha",
                BASE_SHA,
                "--stage",
                "src/foo.rs",
                "--stage",
                "re/docs/06-verification.md",
                "--title-match",
                "T99",
                "--allow",
                "src/lib.rs",
            ],
            with_msg_file=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        msg_path = str(Path(self._tmp.name) / "commit_msg.txt")
        self.assertEqual(
            calls,
            self._preflight_calls()
            + [
                [
                    "python3",
                    "re/tools/merge_check.py",
                    "--branch",
                    TARGET_BRANCH,
                    "--base",
                    BASE_BRANCH,
                    "--no-report",
                    "--allow",
                    "src/lib.rs",
                ],
                ["git", "merge", "--no-commit", "--no-ff", TARGET_BRANCH],
                ["git", "diff", "--name-only", "--diff-filter=U"],
                ["git", "rev-parse", "--verify", "--quiet", "MERGE_HEAD"],
                ["python3", "re/tools/doc06_insert.py", "--from-ref", TARGET_BRANCH, "--title-match", "T99"],
                ["python3", "re/tools/coverage_matrix.py", "--check"],
                ["python3", "re/tools/function_coverage.py", "--check"],
                ["python3", "re/tools/docsec.py", "check", "re/docs/06-verification.md"],
                ["python3", "re/tools/docsec.py", "check", "re/docs/16-client.md"],
                ["python3", "re/tools/check_doc_refs.py"],
                ["git", "diff", "--name-only"],
                ["git", "diff", "--cached", "--name-only"],
                ["git", "add", "--", "src/foo.rs", "re/docs/06-verification.md"],
                ["git", "diff", "--cached", "--name-only"],
                ["git", "diff", "--name-only", "--diff-filter=U"],
                ["git", "commit", "-q", "-F", msg_path],
                ["git", "log", "--oneline", "-1"],
            ],
        )
        self.assertIn("2222222 merge: agent/topic", proc.stdout)
        self.assertEqual(list(tmp_dir.iterdir()), [])

    # Additional hardening guards (dirty index, invalid baseline, no-op, unreviewed paths, static hygiene)
    def test_rejects_dirty_index_invalid_baseline_noop_and_unreviewed_paths(self) -> None:
        with self.subTest("missing --base"):
            proc, calls, _ = self._run_case(
                cli_args=[TARGET_BRANCH, "--base-sha", BASE_SHA, "--stage", "src/foo.rs"]
            )
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(calls, [])

        with self.subTest("bulk --stage rejected"):
            for bad in ("-A", ".", "*"):
                proc, calls, _ = self._run_case(
                    cli_args=[TARGET_BRANCH, "--base", BASE_BRANCH, "--base-sha", BASE_SHA, "--stage", bad]
                )
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(calls, [])

        with self.subTest("dirty index"):
            proc, calls, _ = self._run_case(cfg_overrides={"pre_cached_quiet_rc": 1})
            self.assertEqual(proc.returncode, 10)
            self._assert_no_mutation_calls(self, calls, allow_merge=False)

        with self.subTest("wrong integration branch"):
            proc, calls, _ = self._run_case(cfg_overrides={"current_branch": "master"})
            self.assertEqual(proc.returncode, 11)
            self._assert_no_mutation_calls(self, calls, allow_merge=False)

        with self.subTest("mismatched base sha"):
            proc, calls, _ = self._run_case(
                cfg_overrides={"head_sha": "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"}
            )
            self.assertEqual(proc.returncode, 11)
            self._assert_no_mutation_calls(self, calls, allow_merge=False)

        with self.subTest("no-op already ancestor"):
            proc, calls, _ = self._run_case(cfg_overrides={"is_ancestor_rc": 0})
            self.assertEqual(proc.returncode, 12)
            self._assert_no_mutation_calls(self, calls, allow_merge=False)

        with self.subTest("no-op missing MERGE_HEAD"):
            proc, calls, _ = self._run_case(cfg_overrides={"post_merge_head": False})
            self.assertEqual(proc.returncode, 12)
            self._assert_no_mutation_calls(self, calls, allow_merge=True)

        with self.subTest("unreviewed staged path rejected"):
            proc, calls, _ = self._run_case(
                cfg_overrides={"post_merge_staged": "src/foo.rs\nsrc/unreviewed.rs\n"}
            )
            self.assertEqual(proc.returncode, 5)
            self._assert_no_mutation_calls(self, calls, allow_merge=True)

        with self.subTest("unreviewed unstaged path rejected"):
            proc, calls, _ = self._run_case(
                cfg_overrides={"post_merge_unstaged": "src/unreviewed.rs\n"}
            )
            self.assertEqual(proc.returncode, 5)
            self._assert_no_mutation_calls(self, calls, allow_merge=True)

        with self.subTest("git add failure blocks commit"):
            proc, calls, _ = self._run_case(cfg_overrides={"add_rc": 1})
            self.assertEqual(proc.returncode, 1)
            self.assertTrue(any(c == ["git", "add", "--", "src/foo.rs"] for c in calls))
            self.assertFalse(any(c[:2] == ["git", "commit"] for c in calls))
            self.assertFalse(any(c[:2] == ["git", "log"] for c in calls))

        with self.subTest("no-op empty staged diff after add blocks commit"):
            proc, calls, _ = self._run_case(
                cfg_overrides={"post_merge_staged": "", "post_add_staged": ""}
            )
            self.assertEqual(proc.returncode, 12)
            self.assertTrue(any(c == ["git", "add", "--", "src/foo.rs"] for c in calls))
            self.assertFalse(any(c[:2] == ["git", "commit"] for c in calls))
            self.assertFalse(any(c[:2] == ["git", "log"] for c in calls))

    def test_script_static_hardening_invariants(self) -> None:
        src = MERGE_SCRIPT.read_text(encoding="utf-8")
        non_comment = "\n".join(
            ln for ln in src.splitlines() if not ln.lstrip().startswith("#")
        )
        self.assertIn("set -euo pipefail", non_comment)
        self.assertIn("mktemp", non_comment)
        for forbidden in (
            "|| true",
            "git add -A",
            "/tmp/merge_out.txt",
            "user.name=",
            "git checkout --ours",
            "--base master",
        ):
            self.assertNotIn(forbidden, non_comment, f"forbidden pattern found: {forbidden}")


if __name__ == "__main__":
    unittest.main()
