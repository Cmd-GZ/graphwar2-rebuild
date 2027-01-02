#!/usr/bin/env python3
"""Worktree-safe `.reference` directory resolution for `re/tools/`."""
from __future__ import annotations

from pathlib import Path
import subprocess


def resolve_reference_dir(repo_root: Path) -> Path:
    """Resolve `<repo>/.reference`, falling back to git common-dir parent in worktrees.

    Prefers `<repo_root>/.reference` whenever present. Only when it is absent,
    queries `git rev-parse --git-common-dir` and checks `<common_dir>/../.reference`.
    If `.reference` does not exist in either location, returns the non-existent
    `<repo_root>/.reference` path so callers fail loudly.
    """
    root = Path(repo_root)
    local_ref = root / ".reference"
    if local_ref.exists():
        return local_ref.resolve()
    proc = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        raw = proc.stdout.strip()
        if raw:
            common = Path(raw)
            if not common.is_absolute():
                common = (root / common).resolve()
            else:
                common = common.resolve()
            candidate = common.parent / ".reference"
            if candidate.exists():
                return candidate.resolve()
    return local_ref
