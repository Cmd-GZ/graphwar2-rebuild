#!/usr/bin/env python3
"""Fault-injection, call-sequence, and real-Git integration tests for `re/tools/merge_agent.sh`.

Includes:
1. `TestMergeAgent`: 8 isolated fault-injection & call-sequence tests using stub
   `git` and `python3` binaries (zero real git writes to the workspace) asserting
   exact exit codes and exact recorded command sequences.
2. `TestMergeAgentRealGit`: end-to-end temporary Git repository integration tests
   running real `git`, real `re/tools/merge_agent.sh`, and real `re/tools/merge_check.py`
   across normal edit, unlisted change, deletion, non-ASCII with `core.quotePath=true`,
   directory with untracked/tracked children, rename (both ends passed & missing end
   rejected), mutable/short/tag `--base-sha`, pathspec magic & traversal, explicit
   untracked file + unstaged deletion/modification, and empty-diff no-op merge.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
MERGE_SCRIPT = TOOLS_DIR / "merge_agent.sh"
MERGE_CHECK_SCRIPT = TOOLS_DIR / "merge_check.py"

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


def write_nul(val):
    if not val:
        return
    if isinstance(val, list):
        items = [s for s in val if s]
    else:
        items = [s for s in str(val).splitlines() if s]
    if items:
        sys.stdout.buffer.write(("\0".join(items) + "\0").encode("utf-8"))
        sys.stdout.buffer.flush()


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
        if cfg.get("pre_merge_head", False):
            sys.stdout.write(cfg.get("pre_merge_head_sha", "1111111111111111111111111111111111111111") + "\n")
            sys.exit(0)
        sys.exit(1)
    if cfg.get("post_merge_head", True):
        sys.stdout.write(cfg.get("post_merge_head_sha", cfg["refs"].get("agent/topic^{commit}", "1111111111111111111111111111111111111111")) + "\n")
        sys.exit(0)
    sys.exit(1)

if args == ["-c", "core.quotePath=false", "diff", "--name-only", "--diff-filter=U", "-z"]:
    out = cfg.get("post_merge_unmerged", "") if state["merged"] else cfg.get("pre_unmerged", "")
    write_nul(out)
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

if len(args) >= 6 and args[:5] == ["--literal-pathspecs", "-c", "core.quotePath=false", "ls-files", "-z"]:
    out = cfg.get("post_dir_children", "") if state["merged"] else cfg.get("pre_dir_children", "")
    write_nul(out)
    sys.exit(0)

if len(args) >= 8 and args[:6] == ["--literal-pathspecs", "-c", "core.quotePath=false", "ls-tree", "-r", "--name-only"]:
    write_nul(cfg.get("target_dir_children", ""))
    sys.exit(0)

if len(args) >= 4 and args[:3] == ["merge", "--no-commit", "--no-ff"]:
    state["merged"] = True
    save_state()
    rc = int(cfg.get("merge_rc", 0))
    msg = cfg.get("merge_output", "Automatic merge went well; stopped before committing as requested\n")
    if msg:
        sys.stdout.write(msg)
    sys.exit(rc)

if args == ["-c", "core.quotePath=false", "diff", "--name-only", "--no-renames", "-z"]:
    out = cfg.get("post_add_unstaged", "") if state["added"] else cfg.get("post_merge_unstaged", "")
    write_nul(out)
    sys.exit(0)

if len(args) == 8 and args[:7] == ["-c", "core.quotePath=false", "diff", "--cached", "--name-only", "--no-renames", "-z"]:
    out = cfg.get("post_add_staged", cfg.get("post_merge_staged", "")) if state["added"] else cfg.get("post_merge_staged", "")
    write_nul(out)
    sys.exit(0)

if args == ["-c", "core.quotePath=false", "ls-files", "--others", "--exclude-standard", "-z"]:
    write_nul(cfg.get("post_merge_untracked", ""))
    sys.exit(0)

if len(args) >= 3 and args[:2] == ["--literal-pathspecs", "add"]:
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


def _git_subcommand(call: list[str]) -> str | None:
    """Return the git subcommand name, skipping leading global options like `-c k=v`."""
    if not call or call[0] != "git":
        return None
    i = 1
    while i < len(call):
        tok = call[i]
        if tok in ("-c", "-C", "--git-dir", "--work-tree"):
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok
    return None


class TestMergeAgent(unittest.TestCase):
    def _run_case(
        self,
        *,
        cfg_overrides: dict | None = None,
        remove_files: tuple[str, ...] = (),
        create_files: dict[str, str] | None = None,
        create_dirs: tuple[str, ...] = (),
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

        for rel in create_dirs:
            (repo / rel).mkdir(parents=True, exist_ok=True)

        if create_files:
            for rel, content in create_files.items():
                p = repo / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")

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
            "post_merge_head_sha": TARGET_SHA,
            "pre_unmerged": "",
            "post_merge_unmerged": "",
            "pre_cached_quiet_rc": 0,
            "pre_worktree_quiet_rc": 0,
            "pre_dir_children": "",
            "target_dir_children": "",
            "post_dir_children": "",
            "merge_rc": 0,
            "post_merge_unstaged": "",
            "post_add_unstaged": "",
            "post_merge_staged": "src/foo.rs\n",
            "post_add_staged": "src/foo.rs\n",
            "post_merge_untracked": "",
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
        for key in GIT_ENV_STRIP_KEYS:
            env.pop(key, None)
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
    def _preflight_calls(stage_paths: tuple[str, ...] = ("src/foo.rs",)) -> list[list[str]]:
        prefixes = [f"{p}/" for p in stage_paths]
        return [
            ["git", "rev-parse", "--show-toplevel"],
            ["git", "rev-parse", "--verify", "--quiet", "MERGE_HEAD"],
            ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--diff-filter=U", "-z"],
            ["git", "diff", "--cached", "--quiet"],
            ["git", "diff", "--quiet"],
            ["git", "symbolic-ref", "--quiet", "--short", "HEAD"],
            ["git", "rev-parse", "--verify", "--quiet", "HEAD"],
            ["git", "rev-parse", "--verify", "--quiet", f"{BASE_SHA}^{{commit}}"],
            ["git", "rev-parse", "--verify", "--quiet", f"{TARGET_BRANCH}^{{commit}}"],
            ["git", "merge-base", "--is-ancestor", TARGET_SHA, BASE_SHA],
            ["git", "--literal-pathspecs", "-c", "core.quotePath=false", "ls-files", "-z", "--"] + prefixes,
            [
                "git",
                "--literal-pathspecs",
                "-c",
                "core.quotePath=false",
                "ls-tree",
                "-r",
                "--name-only",
                "-z",
                TARGET_SHA,
                "--",
            ]
            + prefixes,
        ]

    @staticmethod
    def _assert_no_mutation_calls(tc: unittest.TestCase, calls: list[list[str]], *, allow_merge: bool) -> None:
        for call in calls:
            sub = _git_subcommand(call)
            if sub in ("add", "commit", "checkout", "log"):
                tc.fail(f"forbidden post-failure git call recorded: {call!r}")
            if not allow_merge and sub == "merge":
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
                + [["python3", "re/tools/merge_check.py", "--branch", TARGET_SHA, "--base", BASE_SHA, "--no-report"]],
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
                    ["python3", "re/tools/merge_check.py", "--branch", TARGET_SHA, "--base", BASE_SHA, "--no-report"],
                    ["git", "merge", "--no-commit", "--no-ff", TARGET_SHA],
                    ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--diff-filter=U", "-z"],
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
                ["python3", "re/tools/merge_check.py", "--branch", TARGET_SHA, "--base", BASE_SHA, "--no-report"],
                ["git", "merge", "--no-commit", "--no-ff", TARGET_SHA],
                ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--diff-filter=U", "-z"],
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
                ["python3", "re/tools/merge_check.py", "--branch", TARGET_SHA, "--base", BASE_SHA, "--no-report"],
                ["git", "merge", "--no-commit", "--no-ff", TARGET_SHA],
                ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--diff-filter=U", "-z"],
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
                ["python3", "re/tools/merge_check.py", "--branch", TARGET_SHA, "--base", BASE_SHA, "--no-report"],
                ["git", "merge", "--no-commit", "--no-ff", TARGET_SHA],
                ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--diff-filter=U", "-z"],
                ["git", "rev-parse", "--verify", "--quiet", "MERGE_HEAD"],
                ["python3", "re/tools/coverage_matrix.py", "--check"],
                ["python3", "re/tools/function_coverage.py", "--check"],
                ["python3", "re/tools/docsec.py", "check", "re/docs/06-verification.md"],
                ["python3", "re/tools/docsec.py", "check", "re/docs/16-client.md"],
                ["python3", "re/tools/check_doc_refs.py"],
                ["git", "--literal-pathspecs", "-c", "core.quotePath=false", "ls-files", "-z", "--", "src/foo.rs/"],
                ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--no-renames", "-z"],
                ["git", "-c", "core.quotePath=false", "diff", "--cached", "--name-only", "--no-renames", "-z", BASE_SHA],
                ["git", "-c", "core.quotePath=false", "ls-files", "--others", "--exclude-standard", "-z"],
                ["git", "-c", "core.quotePath=false", "diff", "--cached", "--name-only", "--no-renames", "-z", BASE_SHA],
                ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--no-renames", "-z"],
                ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--diff-filter=U", "-z"],
                ["git", "rev-parse", "--verify", "--quiet", "HEAD"],
                ["git", "rev-parse", "--verify", "--quiet", "MERGE_HEAD"],
                ["git", "commit", "-q", "-m", f"merge: {TARGET_BRANCH}"],
            ],
        )
        # Ensure git log was NOT called to mask commit failure
        self.assertFalse(any(_git_subcommand(c) == "log" for c in calls))
        self.assertEqual(list(tmp_dir.iterdir()), [])

    # Case 6: clean success (only unstaged reviewed file is passed to `git --literal-pathspecs add`)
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
            self._preflight_calls(("src/foo.rs", "re/docs/06-verification.md"))
            + [
                [
                    "python3",
                    "re/tools/merge_check.py",
                    "--branch",
                    TARGET_SHA,
                    "--base",
                    BASE_SHA,
                    "--no-report",
                    "--allow",
                    "src/lib.rs",
                ],
                ["git", "merge", "--no-commit", "--no-ff", TARGET_SHA],
                ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--diff-filter=U", "-z"],
                ["git", "rev-parse", "--verify", "--quiet", "MERGE_HEAD"],
                ["python3", "re/tools/doc06_insert.py", "--from-ref", TARGET_SHA, "--title-match", "T99"],
                ["python3", "re/tools/coverage_matrix.py", "--check"],
                ["python3", "re/tools/function_coverage.py", "--check"],
                ["python3", "re/tools/docsec.py", "check", "re/docs/06-verification.md"],
                ["python3", "re/tools/docsec.py", "check", "re/docs/16-client.md"],
                ["python3", "re/tools/check_doc_refs.py"],
                [
                    "git",
                    "--literal-pathspecs",
                    "-c",
                    "core.quotePath=false",
                    "ls-files",
                    "-z",
                    "--",
                    "src/foo.rs/",
                    "re/docs/06-verification.md/",
                ],
                ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--no-renames", "-z"],
                ["git", "-c", "core.quotePath=false", "diff", "--cached", "--name-only", "--no-renames", "-z", BASE_SHA],
                ["git", "-c", "core.quotePath=false", "ls-files", "--others", "--exclude-standard", "-z"],
                ["git", "--literal-pathspecs", "add", "--", "re/docs/06-verification.md"],
                ["git", "-c", "core.quotePath=false", "diff", "--cached", "--name-only", "--no-renames", "-z", BASE_SHA],
                ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--no-renames", "-z"],
                ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--diff-filter=U", "-z"],
                ["git", "rev-parse", "--verify", "--quiet", "HEAD"],
                ["git", "rev-parse", "--verify", "--quiet", "MERGE_HEAD"],
                ["git", "commit", "-q", "-F", msg_path],
                ["git", "log", "--oneline", "-1"],
            ],
        )
        self.assertIn("2222222 merge: agent/topic", proc.stdout)
        self.assertEqual(list(tmp_dir.iterdir()), [])

    # Additional hardening guards (dirty index, invalid baseline, no-op, unreviewed paths, pathspec/dir, final gate)
    def test_rejects_dirty_index_invalid_baseline_noop_and_unreviewed_paths(self) -> None:
        with self.subTest("missing --base"):
            proc, calls, _ = self._run_case(
                cli_args=[TARGET_BRANCH, "--base-sha", BASE_SHA, "--stage", "src/foo.rs"]
            )
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(calls, [])

        with self.subTest("mutable or short --base-sha rejected"):
            for bad_sha in ("HEAD", "HEAD~1", BASE_BRANCH, BASE_SHA[:8], BASE_SHA.upper()):
                proc, calls, _ = self._run_case(
                    cli_args=[TARGET_BRANCH, "--base", BASE_BRANCH, "--base-sha", bad_sha, "--stage", "src/foo.rs"]
                )
                self.assertEqual(proc.returncode, 2, f"expected rc=2 for --base-sha {bad_sha!r}")
                self.assertEqual(calls, [])

        with self.subTest("bulk and pathspec magic --stage rejected"):
            for bad in (
                "",
                "-A",
                ".",
                "./",
                "./src/foo.rs",
                "src/./foo.rs",
                "..",
                "../outside.txt",
                "src/../foo.rs",
                "/abs/foo.rs",
                "notes/",
                "src//foo.rs",
                "*",
                "*.txt",
                "foo?.txt",
                "foo[a].txt",
                "foo]bar.txt",
                ":(glob)*.txt",
                ":(literal)src/foo.rs",
                ":!src/foo.rs",
            ):
                proc, calls, _ = self._run_case(
                    cli_args=[TARGET_BRANCH, "--base", BASE_BRANCH, "--base-sha", BASE_SHA, "--stage", bad]
                )
                self.assertEqual(proc.returncode, 2, f"expected rc=2 for --stage {bad!r}")
                self.assertEqual(calls, [])

        with self.subTest("directory on disk rejected before merge"):
            proc, calls, _ = self._run_case(
                create_dirs=("notes",),
                cli_args=[TARGET_BRANCH, "--base", BASE_BRANCH, "--base-sha", BASE_SHA, "--stage", "notes"],
            )
            self.assertEqual(proc.returncode, 2)
            self._assert_no_mutation_calls(self, calls, allow_merge=False)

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
            proc, calls, _ = self._run_case(
                cfg_overrides={"post_merge_unstaged": "src/foo.rs\n", "add_rc": 1}
            )
            self.assertEqual(proc.returncode, 1)
            self.assertTrue(any(c == ["git", "--literal-pathspecs", "add", "--", "src/foo.rs"] for c in calls))
            self.assertFalse(any(_git_subcommand(c) == "commit" for c in calls))
            self.assertFalse(any(_git_subcommand(c) == "log" for c in calls))

        with self.subTest("no-op empty staged diff after add blocks commit"):
            proc, calls, _ = self._run_case(
                cfg_overrides={
                    "post_merge_unstaged": "src/foo.rs\n",
                    "post_merge_staged": "",
                    "post_add_staged": "",
                }
            )
            self.assertEqual(proc.returncode, 12)
            self.assertTrue(any(c == ["git", "--literal-pathspecs", "add", "--", "src/foo.rs"] for c in calls))
            self.assertFalse(any(_git_subcommand(c) == "commit" for c in calls))
            self.assertFalse(any(_git_subcommand(c) == "log" for c in calls))

        with self.subTest("final index gate rejects extra path slipped into index"):
            proc, calls, _ = self._run_case(
                cfg_overrides={
                    "post_merge_unstaged": "src/foo.rs\n",
                    "post_merge_staged": "src/foo.rs\n",
                    "post_add_staged": "src/foo.rs\nsrc/slipped.rs\n",
                }
            )
            self.assertEqual(proc.returncode, 5)
            self.assertFalse(any(_git_subcommand(c) == "commit" for c in calls))

        with self.subTest("final index gate rejects remaining unstaged modification"):
            proc, calls, _ = self._run_case(
                cfg_overrides={
                    "post_merge_unstaged": "src/foo.rs\n",
                    "post_add_unstaged": "src/foo.rs\n",
                }
            )
            self.assertEqual(proc.returncode, 5)
            self.assertFalse(any(_git_subcommand(c) == "commit" for c in calls))

        with self.subTest("final index gate rejects silently dropped untracked reviewed file"):
            proc, calls, _ = self._run_case(
                create_files={"src/new_untracked.rs": "fn f() {}\n"},
                cfg_overrides={
                    "post_merge_staged": "src/foo.rs\n",
                    "post_merge_untracked": "src/new_untracked.rs\n",
                    "post_add_staged": "src/foo.rs\n",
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
                    "src/new_untracked.rs",
                ],
            )
            self.assertEqual(proc.returncode, 5)
            self.assertFalse(any(_git_subcommand(c) == "commit" for c in calls))

    def test_script_static_hardening_invariants(self) -> None:
        src = MERGE_SCRIPT.read_text(encoding="utf-8")
        non_comment = "\n".join(
            ln for ln in src.splitlines() if not ln.lstrip().startswith("#")
        )
        self.assertIn("set -euo pipefail", non_comment)
        self.assertIn("mktemp", non_comment)
        self.assertIn("core.quotePath=false", non_comment)
        self.assertIn("--literal-pathspecs", non_comment)
        self.assertIn("--no-renames", non_comment)
        for forbidden in (
            "|| true",
            "git add -A",
            "/tmp/merge_out.txt",
            "user.name=",
            "git checkout --ours",
            "--base master",
        ):
            self.assertNotIn(forbidden, non_comment, f"forbidden pattern found: {forbidden}")


class TestMergeAgentRealGit(unittest.TestCase):
    """End-to-end integration tests in real temporary Git repositories."""

    def _clean_env(self) -> dict[str, str]:
        env = os.environ.copy()
        for key in GIT_ENV_STRIP_KEYS:
            env.pop(key, None)
        return env

    def _run_cmd(
        self, root: Path, cmd: list[str], *, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            env=self._clean_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if check and proc.returncode != 0:
            self.fail(f"command {cmd!r} failed (rc={proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
        return proc

    def _git(self, root: Path, *args: str, check: bool = True) -> str:
        return self._run_cmd(root, ["git", *args], check=check).stdout.strip()

    def _committed_paths(self, root: Path, base_sha: str) -> list[str]:
        proc = subprocess.run(
            ["git", "-c", "core.quotePath=false", "diff", "--name-only", "--no-renames", "-z", base_sha, "HEAD"],
            cwd=str(root),
            env=self._clean_env(),
            capture_output=True,
            check=True,
        )
        raw = proc.stdout
        if not raw:
            return []
        return [part.decode("utf-8") for part in raw.split(b"\x00") if part]

    def _init_repo(
        self,
        *,
        initial_files: dict[str, str] | None = None,
        quote_path: bool = True,
        doc06_script: str | None = None,
    ) -> tuple[Path, str]:
        tmp = tempfile.TemporaryDirectory(prefix="test-merge-agent-realgit-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)

        self._git(root, "init", "-q", "-b", "codex/integration")
        self._git(root, "config", "--local", "user.name", "Merge Agent Test")
        self._git(root, "config", "--local", "user.email", "merge-agent-test@example.invalid")
        self._git(root, "config", "--local", "commit.gpgsign", "false")
        self._git(root, "config", "--local", "core.hooksPath", str(root / ".git/hooks-disabled"))
        self._git(root, "config", "--local", "core.quotePath", "true" if quote_path else "false")

        (root / "re/tools").mkdir(parents=True)
        (root / "re/docs").mkdir(parents=True)
        shutil.copy2(MERGE_SCRIPT, root / "re/tools/merge_agent.sh")
        shutil.copy2(MERGE_CHECK_SCRIPT, root / "re/tools/merge_check.py")
        for noop in ("coverage_matrix.py", "function_coverage.py", "docsec.py", "check_doc_refs.py"):
            (root / "re/tools" / noop).write_text("pass\n", encoding="utf-8")
        if doc06_script is not None:
            (root / "re/tools/doc06_insert.py").write_text(doc06_script, encoding="utf-8")
        for doc in ("06-verification.md", "16-client.md"):
            (root / "re/docs" / doc).write_text("fixture\n", encoding="utf-8")

        files = initial_files if initial_files is not None else {"reviewed.txt": "tracked\n"}
        for rel, body in files.items():
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body, encoding="utf-8")

        self._git(root, "add", "--", "re", *files.keys())
        self._git(root, "commit", "-qm", "fixture baseline")
        base_sha = self._git(root, "rev-parse", "HEAD")
        return root, base_sha

    def _run_merge(
        self,
        root: Path,
        *,
        topic: str = "codex/topic",
        base: str = "codex/integration",
        base_sha: str,
        stage: list[str],
        extra: list[str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        cmd = ["bash", "re/tools/merge_agent.sh", topic, "--base", base, "--base-sha", base_sha]
        for s in stage:
            cmd += ["--stage", s]
        if extra:
            cmd += extra
        return self._run_cmd(root, cmd, check=False)

    def test_real_normal_modification(self) -> None:
        root, base_sha = self._init_repo()
        self._git(root, "switch", "-qc", "codex/topic")
        (root / "reviewed.txt").write_text("edited\n", encoding="utf-8")
        self._git(root, "add", "--", "reviewed.txt")
        self._git(root, "commit", "-qm", "edit reviewed")
        topic_sha = self._git(root, "rev-parse", "HEAD")
        self._git(root, "switch", "-q", "codex/integration")

        proc = self._run_merge(root, base_sha=base_sha, stage=["reviewed.txt"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self._committed_paths(root, base_sha), ["reviewed.txt"])
        parents = self._git(root, "rev-list", "--parents", "-n", "1", "HEAD").split()[1:]
        self.assertEqual(parents, [base_sha, topic_sha])

    def test_real_unlisted_change_rejected(self) -> None:
        root, base_sha = self._init_repo()
        self._git(root, "switch", "-qc", "codex/topic")
        (root / "reviewed.txt").write_text("edited\n", encoding="utf-8")
        (root / "extra.txt").write_text("unlisted\n", encoding="utf-8")
        self._git(root, "add", "--", "reviewed.txt", "extra.txt")
        self._git(root, "commit", "-qm", "edit + extra")
        self._git(root, "switch", "-q", "codex/integration")

        proc = self._run_merge(root, base_sha=base_sha, stage=["reviewed.txt"])
        self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
        self.assertEqual(self._committed_paths(root, base_sha), [])
        self.assertEqual(self._git(root, "rev-parse", "HEAD"), base_sha)

    def test_real_delete_preserved_and_committed(self) -> None:
        root, base_sha = self._init_repo()
        self._git(root, "switch", "-qc", "codex/topic")
        self._git(root, "rm", "-q", "--", "reviewed.txt")
        self._git(root, "commit", "-qm", "delete reviewed")
        self._git(root, "switch", "-q", "codex/integration")

        proc = self._run_merge(root, base_sha=base_sha, stage=["reviewed.txt"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self._committed_paths(root, base_sha), ["reviewed.txt"])
        self.assertFalse((root / "reviewed.txt").exists())

    def test_real_nonascii_with_quotepath_true(self) -> None:
        for fname in ("审查.txt", "审查 空格.txt"):
            with self.subTest(filename=fname):
                root, base_sha = self._init_repo(initial_files={fname: "tracked\n"}, quote_path=True)
                self._git(root, "switch", "-qc", "codex/topic")
                (root / fname).write_text("edited\n", encoding="utf-8")
                self._git(root, "add", "--", fname)
                self._git(root, "commit", "-qm", "edit nonascii")
                self._git(root, "switch", "-q", "codex/integration")

                proc = self._run_merge(root, base_sha=base_sha, stage=[fname])
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertEqual(self._committed_paths(root, base_sha), [fname])

    def test_real_directory_rejected_for_untracked_and_tracked_children(self) -> None:
        with self.subTest("untracked child under directory"):
            root, base_sha = self._init_repo()
            self._git(root, "switch", "-qc", "codex/topic")
            (root / "reviewed.txt").write_text("edited\n", encoding="utf-8")
            self._git(root, "add", "--", "reviewed.txt")
            self._git(root, "commit", "-qm", "edit reviewed")
            self._git(root, "switch", "-q", "codex/integration")
            (root / "notes").mkdir()
            (root / "notes/private.txt").write_text("synthetic untracked\n", encoding="utf-8")

            proc = self._run_merge(root, base_sha=base_sha, stage=["reviewed.txt", "notes"])
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(self._committed_paths(root, base_sha), [])
            self.assertEqual(self._git(root, "rev-parse", "HEAD"), base_sha)
            self.assertNotEqual(
                self._run_cmd(root, ["git", "rev-parse", "--verify", "--quiet", "MERGE_HEAD"], check=False).returncode,
                0,
            )

        with self.subTest("new directory created by topic branch"):
            root, base_sha = self._init_repo()
            self._git(root, "switch", "-qc", "codex/topic")
            (root / "newdir").mkdir()
            (root / "newdir/child.txt").write_text("from topic\n", encoding="utf-8")
            self._git(root, "add", "--", "newdir/child.txt")
            self._git(root, "commit", "-qm", "add newdir/child.txt")
            self._git(root, "switch", "-q", "codex/integration")

            proc = self._run_merge(root, base_sha=base_sha, stage=["newdir"])
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(self._committed_paths(root, base_sha), [])
            self.assertNotEqual(
                self._run_cmd(root, ["git", "rev-parse", "--verify", "--quiet", "MERGE_HEAD"], check=False).returncode,
                0,
            )

    def test_real_rename_both_ends_passed_and_missing_end_rejected(self) -> None:
        with self.subTest("both old and new passed"):
            root, base_sha = self._init_repo()
            self._git(root, "switch", "-qc", "codex/topic")
            self._git(root, "mv", "reviewed.txt", "moved.txt")
            self._git(root, "commit", "-qm", "rename reviewed -> moved")
            self._git(root, "switch", "-q", "codex/integration")

            proc = self._run_merge(root, base_sha=base_sha, stage=["reviewed.txt", "moved.txt"])
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(self._committed_paths(root, base_sha), ["moved.txt", "reviewed.txt"])
            self.assertFalse((root / "reviewed.txt").exists())
            self.assertTrue((root / "moved.txt").is_file())

        with self.subTest("missing old path rejected"):
            root, base_sha = self._init_repo()
            self._git(root, "switch", "-qc", "codex/topic")
            self._git(root, "mv", "reviewed.txt", "moved.txt")
            self._git(root, "commit", "-qm", "rename reviewed -> moved")
            self._git(root, "switch", "-q", "codex/integration")

            proc = self._run_merge(root, base_sha=base_sha, stage=["moved.txt"])
            self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
            self.assertEqual(self._committed_paths(root, base_sha), [])
            self.assertEqual(self._git(root, "rev-parse", "HEAD"), base_sha)

        with self.subTest("missing new path rejected"):
            root, base_sha = self._init_repo()
            self._git(root, "switch", "-qc", "codex/topic")
            self._git(root, "mv", "reviewed.txt", "moved.txt")
            self._git(root, "commit", "-qm", "rename reviewed -> moved")
            self._git(root, "switch", "-q", "codex/integration")

            proc = self._run_merge(root, base_sha=base_sha, stage=["reviewed.txt"])
            self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
            self.assertEqual(self._committed_paths(root, base_sha), [])
            self.assertEqual(self._git(root, "rev-parse", "HEAD"), base_sha)

    def test_real_mutable_short_and_tag_base_sha_rejected(self) -> None:
        root, base_sha = self._init_repo()
        self._git(root, "tag", "-a", "v-base", "-m", "annotated base tag")
        tag_obj_sha = self._git(root, "rev-parse", "v-base")
        self._git(root, "switch", "-qc", "codex/topic")
        (root / "reviewed.txt").write_text("edited\n", encoding="utf-8")
        self._git(root, "add", "--", "reviewed.txt")
        self._git(root, "commit", "-qm", "edit reviewed")
        self._git(root, "switch", "-q", "codex/integration")

        for label, bad_base in (
            ("HEAD", "HEAD"),
            ("HEAD~0", "HEAD~0"),
            ("short SHA", base_sha[:8]),
            ("branch name", "codex/integration"),
            ("uppercase 40-hex", base_sha.upper()),
            ("annotated tag object SHA", tag_obj_sha),
        ):
            with self.subTest(label=label):
                proc = self._run_merge(root, base_sha=bad_base, stage=["reviewed.txt"])
                self.assertNotEqual(proc.returncode, 0, f"expected failure for {label}={bad_base!r}")
                self.assertEqual(self._committed_paths(root, base_sha), [])
                self.assertEqual(self._git(root, "rev-parse", "HEAD"), base_sha)

    def test_real_pathspec_magic_and_traversal_rejected(self) -> None:
        root, base_sha = self._init_repo()
        self._git(root, "switch", "-qc", "codex/topic")
        (root / "reviewed.txt").write_text("edited\n", encoding="utf-8")
        self._git(root, "add", "--", "reviewed.txt")
        self._git(root, "commit", "-qm", "edit reviewed")
        self._git(root, "switch", "-q", "codex/integration")

        for bad_path in (
            ":(glob)*.txt",
            ":(literal)reviewed.txt",
            ":!reviewed.txt",
            "*.txt",
            "reviewed.???",
            "reviewed.[t]xt",
            "../outside.txt",
            "a/../reviewed.txt",
            "./reviewed.txt",
            "re/",
            "/etc/passwd",
            "re//docs/16-client.md",
            ".",
            "-A",
        ):
            with self.subTest(bad_path=bad_path):
                proc = self._run_merge(root, base_sha=base_sha, stage=[bad_path])
                self.assertEqual(proc.returncode, 2, f"expected rc=2 for {bad_path!r}: {proc.stderr}")
                self.assertEqual(self._committed_paths(root, base_sha), [])
                self.assertEqual(self._git(root, "rev-parse", "HEAD"), base_sha)

    def test_real_explicit_untracked_file_unstaged_deletion_and_empty_diff_noop(self) -> None:
        with self.subTest("explicit untracked file staged without leaking sibling untracked file"):
            root, base_sha = self._init_repo()
            self._git(root, "switch", "-qc", "codex/topic")
            (root / "reviewed.txt").write_text("edited\n", encoding="utf-8")
            self._git(root, "add", "--", "reviewed.txt")
            self._git(root, "commit", "-qm", "edit reviewed")
            self._git(root, "switch", "-q", "codex/integration")
            (root / "notes").mkdir()
            (root / "notes/explicit.txt").write_text("reviewed untracked\n", encoding="utf-8")
            (root / "notes/secret.txt").write_text("do not commit\n", encoding="utf-8")

            proc = self._run_merge(
                root, base_sha=base_sha, stage=["reviewed.txt", "notes/explicit.txt"]
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(self._committed_paths(root, base_sha), ["notes/explicit.txt", "reviewed.txt"])
            self.assertTrue((root / "notes/secret.txt").is_file())

        with self.subTest("unstaged edit and unstaged deletion from step 3 staged cleanly"):
            doc06_stub = (
                "from pathlib import Path\n"
                "Path('re/docs/06-verification.md').write_text('inserted section\\n', encoding='utf-8')\n"
                "Path('to_drop.txt').unlink()\n"
            )
            root, base_sha = self._init_repo(
                initial_files={"reviewed.txt": "tracked\n", "to_drop.txt": "drop me\n"},
                doc06_script=doc06_stub,
            )
            self._git(root, "switch", "-qc", "codex/topic")
            (root / "reviewed.txt").write_text("edited\n", encoding="utf-8")
            self._git(root, "add", "--", "reviewed.txt")
            self._git(root, "commit", "-qm", "edit reviewed")
            self._git(root, "switch", "-q", "codex/integration")

            proc = self._run_merge(
                root,
                base_sha=base_sha,
                stage=["reviewed.txt", "re/docs/06-verification.md", "to_drop.txt"],
                extra=["--title-match", "T1"],
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(
                self._committed_paths(root, base_sha),
                ["re/docs/06-verification.md", "reviewed.txt", "to_drop.txt"],
            )
            self.assertFalse((root / "to_drop.txt").exists())

        with self.subTest("empty diff topic branch rejected as no-op"):
            root, base_sha = self._init_repo()
            self._git(root, "switch", "-qc", "codex/topic")
            (root / "reviewed.txt").write_text("temp\n", encoding="utf-8")
            self._git(root, "add", "--", "reviewed.txt")
            self._git(root, "commit", "-qm", "temp edit")
            (root / "reviewed.txt").write_text("tracked\n", encoding="utf-8")
            self._git(root, "add", "--", "reviewed.txt")
            self._git(root, "commit", "-qm", "revert edit")
            self._git(root, "switch", "-q", "codex/integration")

            proc = self._run_merge(root, base_sha=base_sha, stage=["reviewed.txt"])
            self.assertEqual(proc.returncode, 12, proc.stdout + proc.stderr)
            self.assertEqual(self._committed_paths(root, base_sha), [])
            self.assertEqual(self._git(root, "rev-parse", "HEAD"), base_sha)


if __name__ == "__main__":
    unittest.main()
