#!/usr/bin/env python3
"""G02 (P0) Reverse Wrapper, #[cfg], Assembly-Closure & C-44 Macro-Offset Audit.

Audits all 82 flat original Rust modules in `src/` against original 2.0.60
symbols (Linux x86_64, Android arm64, Windows x86_64, macOS x86_64 & arm64)
and optionally against compiled `player-build` and `research` v0 ELF images.

Design invariants:
- Strictly `python -O -B`-safe (zero bare `assert` statements).
- Zero scratch-directory paths; resolves `.reference` cleanly in main repo and
  git worktrees alike.
- Includes `--negative` tamper self-tests that must reject every injected defect.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

TOOLS_DIR = Path(__file__).resolve().parent
RE_DIR = TOOLS_DIR.parent
REPO_ROOT = RE_DIR.parent

BASE62 = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


class AuditError(ValueError):
    """Raised when any G02 invariant fails (never disabled by python -O)."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AuditError(message)


def resolve_reference_dir(repo_root: Path = REPO_ROOT, override: Path | None = None) -> Path:
    if override is not None:
        return override.resolve()
    for env_key in ("GW2_REFERENCE_DIR", "GW2_REFERENCE"):
        val = os.environ.get(env_key)
        if val and Path(val).is_dir():
            return Path(val).resolve()
    local = repo_root / ".reference"
    if local.is_dir():
        return local.resolve()
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        common = Path(proc.stdout.strip())
        if not common.is_absolute():
            common = (repo_root / common).resolve()
        cand = common.parent / ".reference"
        if cand.is_dir():
            return cand.resolve()
    return local


# ---------------------------------------------------------------------------
# Rust source lexical & item parser (comment/string/cfg/brace-aware)
# ---------------------------------------------------------------------------

def _skip_rust_string(src: str, i: int) -> int:
    start = i
    n = len(src)
    if src[i] == "b" and i + 1 < n and src[i + 1] == "r":
        i += 1
    if src[i] == "r":
        j = i + 1
        hashes = 0
        while j < n and src[j] == "#":
            hashes += 1
            j += 1
        if j < n and src[j] == '"':
            j += 1
            closing = '"' + ("#" * hashes)
            pos = src.find(closing, j)
            return n if pos < 0 else pos + len(closing)
        return start
    if src[i] == "b" and i + 1 < n and src[i + 1] == '"':
        i += 1
    if src[i] == '"':
        j = i + 1
        while j < n:
            if src[j] == "\\":
                j += 2
                continue
            if src[j] == '"':
                return j + 1
            j += 1
        return n
    return start


def _skip_block_comment(src: str, i: int) -> int:
    n = len(src)
    depth = 1
    i += 2
    while i < n and depth > 0:
        if src[i] == "/" and i + 1 < n and src[i + 1] == "*":
            depth += 1
            i += 2
        elif src[i] == "*" and i + 1 < n and src[i + 1] == "/":
            depth -= 1
            i += 2
        else:
            i += 1
    return i


def mask_comments_and_strings(src: str) -> str:
    """Replace comments and string/char literals with spaces, preserving newlines and offsets."""
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            nl = src.find("\n", i + 2)
            end = n if nl < 0 else nl
            out.append(" " * (end - i))
            i = end
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            end = _skip_block_comment(src, i)
            out.append("".join("\n" if c == "\n" else " " for c in src[i:end]))
            i = end
            continue
        if ch == '"' or (
            ch in ("b", "r")
            and (i == 0 or not (src[i - 1].isalnum() or src[i - 1] == "_"))
            and i + 1 < n
            and src[i + 1] in ('"', "#", "r")
        ):
            end = _skip_rust_string(src, i)
            if end > i:
                out.append("".join("\n" if c == "\n" else " " for c in src[i:end]))
                i = end
                continue
        if ch == "'":
            # Character literal vs lifetime
            if i + 2 < n and src[i + 1] == "\\":
                j = i + 2
                while j < n and src[j] != "'":
                    j += 2 if src[j] == "\\" else 1
                if j < n:
                    out.append(" " * (j + 1 - i))
                    i = j + 1
                    continue
            elif i + 2 < n and src[i + 2] == "'" and src[i + 1] != "\n":
                out.append("   ")
                i += 3
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split_top_args(expr: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in expr:
        if ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "," and depth == 0:
            item = "".join(buf).strip()
            if item:
                parts.append(item)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def eval_cfg_predicate(pred: str, env: dict[str, Any]) -> bool:
    """Evaluate a Rust cfg(...) predicate under an explicit feature/target environment."""
    s = " ".join(pred.strip().split())
    if not s:
        return True
    if s.startswith("not(") and s.endswith(")"):
        return not eval_cfg_predicate(s[4:-1], env)
    if s.startswith("all(") and s.endswith(")"):
        return all(eval_cfg_predicate(p, env) for p in _split_top_args(s[4:-1]))
    if s.startswith("any(") and s.endswith(")"):
        return any(eval_cfg_predicate(p, env) for p in _split_top_args(s[4:-1]))
    if s == "test":
        return bool(env.get("test", False))
    if s == "debug_assertions":
        return bool(env.get("debug_assertions", False))
    if s == "unix":
        return env.get("target_os", "linux") in ("linux", "macos", "android", "ios")
    if s == "windows":
        return env.get("target_os") == "windows"
    if s == "gw2_portable_mingw":
        return bool(env.get("gw2_portable_mingw", False))
    m_feat = re.fullmatch(r'feature\s*=\s*"([^"]+)"', s)
    if m_feat:
        return m_feat.group(1) in env.get("features", frozenset())
    m_kv = re.fullmatch(r'([a-z_]+)\s*=\s*"([^"]+)"', s)
    if m_kv:
        k, v = m_kv.group(1), m_kv.group(2)
        return str(env.get(k, "")) == v
    # Unknown cfg key defaults conservative True only if not explicitly negated
    return True


def eval_cfg_list(cfgs: Sequence[str], env: dict[str, Any]) -> bool:
    for raw in cfgs:
        m = re.match(r"^#\[\s*cfg\s*\((.*)\)\s*\]$", " ".join(raw.split()))
        if m and not eval_cfg_predicate(m.group(1), env):
            return False
    return True


PLAYER_ENV: dict[str, Any] = {
    "features": frozenset({"gdext-bindings", "player-build"}),
    "test": False,
    "debug_assertions": False,
    "target_os": "linux",
    "target_arch": "x86_64",
    "target_env": "gnu",
    "target_pointer_width": "64",
}

RESEARCH_GDEXT_ENV: dict[str, Any] = {
    "features": frozenset({"gdext-bindings", "video-codecs"}),
    "test": False,
    "debug_assertions": False,
    "target_os": "linux",
    "target_arch": "x86_64",
    "target_env": "gnu",
    "target_pointer_width": "64",
}

OFFLINE_DEFAULT_ENV: dict[str, Any] = {
    "features": frozenset({"video-codecs"}),
    "test": False,
    "debug_assertions": False,
    "target_os": "linux",
    "target_arch": "x86_64",
    "target_env": "gnu",
    "target_pointer_width": "64",
}


@dataclass(frozen=True)
class SourceItem:
    module: str
    kind: str  # struct, enum, trait, type, fn, impl, mod, const, static, include
    name: str
    visibility: str  # pub, pub(crate), pub(super), private
    line: int
    cfgs: tuple[str, ...]
    derives: tuple[str, ...]
    attrs: tuple[str, ...]
    active_player: bool
    active_research: bool
    active_offline: bool
    owner: str = ""  # for methods inside impl blocks
    is_trait_impl: bool = False
    is_godot_api: bool = False


def _line_of_offset(src: str, pos: int) -> int:
    return src.count("\n", 0, pos) + 1


def _parse_attrs_text(raw_attrs: list[str]) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], bool]:
    cfgs: list[str] = []
    derives: list[str] = []
    cleaned: list[str] = []
    is_godot_api = False
    for raw in raw_attrs:
        norm = " ".join(raw.split())
        cleaned.append(norm)
        if re.match(r"^#\[\s*cfg\s*\(", norm):
            cfgs.append(norm)
        elif re.match(r"^#\[\s*derive\s*\(", norm):
            m = re.match(r"^#\[\s*derive\s*\((.*)\)\s*\]$", norm)
            if m:
                for d in _split_top_args(m.group(1)):
                    derives.append(d.strip())
        elif re.match(r"^#\[\s*godot_api\b", norm):
            is_godot_api = True
        elif re.match(r"^#\[\s*cfg_attr\s*\(", norm):
            m = re.match(r"^#\[\s*cfg_attr\s*\((.*)\)\s*\]$", norm)
            if m:
                parts = _split_top_args(m.group(1))
                if len(parts) >= 2:
                    cond = parts[0]
                    for attr_rhs in parts[1:]:
                        rhs = attr_rhs.strip()
                        if rhs.startswith("godot_api") and eval_cfg_predicate(cond, PLAYER_ENV):
                            is_godot_api = True
                        elif rhs.startswith("derive(") and rhs.endswith(")") and eval_cfg_predicate(cond, PLAYER_ENV):
                            for d in _split_top_args(rhs[7:-1]):
                                derives.append(d.strip())
    return tuple(cfgs), tuple(derives), tuple(cleaned), is_godot_api


def parse_module_items(module: str, src: str) -> list[SourceItem]:
    """Parse top-level items and inherent/trait impl methods in a Rust module."""
    masked = mask_comments_and_strings(src)
    n = len(masked)
    i = 0
    items: list[SourceItem] = []

    def skip_ws(idx: int) -> int:
        while idx < n and masked[idx].isspace():
            idx += 1
        return idx

    def read_balanced(idx: int, open_ch: str, close_ch: str) -> int:
        depth = 0
        while idx < n:
            if masked[idx] == open_ch:
                depth += 1
            elif masked[idx] == close_ch:
                depth -= 1
                if depth == 0:
                    return idx + 1
            idx += 1
        return n

    def read_stmt_or_block_end(idx: int) -> tuple[int, int | None, int | None]:
        """Return (end_idx, brace_open_or_None, brace_close_or_None) at top level."""
        depth_p = depth_b = depth_a = 0
        while idx < n:
            ch = masked[idx]
            if ch == "(":
                depth_p += 1
            elif ch == ")":
                depth_p = max(0, depth_p - 1)
            elif ch == "[":
                depth_b += 1
            elif ch == "]":
                depth_b = max(0, depth_b - 1)
            elif ch == "<":
                depth_a += 1
            elif ch == ">" and (idx == 0 or masked[idx - 1] != "-"):
                depth_a = max(0, depth_a - 1)
            elif depth_p == 0 and depth_b == 0 and depth_a == 0:
                if ch == ";":
                    return idx + 1, None, None
                if ch == "{":
                    end = read_balanced(idx, "{", "}")
                    return end, idx, end
            idx += 1
        return n, None, None

    while i < n:
        i = skip_ws(i)
        if i >= n:
            break

        # Collect consecutive outer attributes #[...] (ignore inner #![...])
        raw_attrs: list[str] = []
        while i < n and masked[i] == "#":
            if i + 1 < n and masked[i + 1] == "!":
                end = read_balanced(i + 2, "[", "]")
                i = skip_ws(end)
                continue
            if i + 1 < n and masked[i + 1] == "[":
                end = read_balanced(i + 1, "[", "]")
                raw_attrs.append(src[i:end])
                i = skip_ws(end)
                continue
            break

        if i >= n:
            break

        item_start = i
        line = _line_of_offset(src, item_start)
        cfgs, derives, attrs, is_godot_api = _parse_attrs_text(raw_attrs)
        act_p = eval_cfg_list(cfgs, PLAYER_ENV)
        act_r = eval_cfg_list(cfgs, RESEARCH_GDEXT_ENV)
        act_o = eval_cfg_list(cfgs, OFFLINE_DEFAULT_ENV)

        end_idx, brace_open, brace_close = read_stmt_or_block_end(item_start)
        head_end = brace_open if brace_open is not None else end_idx
        header = " ".join(masked[item_start:head_end].split())

        if not header:
            i = max(end_idx, item_start + 1)
            continue

        # Macro invocation like include!(...) or thread_local! { ... }
        m_inc = re.match(r"^include!\s*\(", header)
        if m_inc:
            raw_hdr = " ".join(src[item_start:end_idx].split())
            items.append(
                SourceItem(
                    module=module,
                    kind="include",
                    name=raw_hdr,
                    visibility="private",
                    line=line,
                    cfgs=cfgs,
                    derives=derives,
                    attrs=attrs,
                    active_player=act_p,
                    active_research=act_r,
                    active_offline=act_o,
                )
            )
            i = end_idx
            continue

        # Visibility prefix
        vis = "private"
        rest = header
        m_vis = re.match(r"^(pub(?:\s*\([^)]*\))?)\s+(.*)$", rest)
        if m_vis:
            vis = " ".join(m_vis.group(1).split())
            rest = m_vis.group(2)

        # Strip optional modifiers
        rest_nomod = re.sub(r"^(?:unsafe\s+|async\s+|const\s+|extern\s+)+", "", rest)

        m_decl = re.match(r"^(struct|enum|trait|type|fn|mod|const|static)\s+([A-Za-z_][A-Za-z0-9_]*)\b", rest_nomod)
        if m_decl:
            kind, name = m_decl.group(1), m_decl.group(2)
            if name != "_":
                items.append(
                    SourceItem(
                        module=module,
                        kind=kind,
                        name=name,
                        visibility=vis,
                        line=line,
                        cfgs=cfgs,
                        derives=derives,
                        attrs=attrs,
                        active_player=act_p,
                        active_research=act_r,
                        active_offline=act_o,
                        is_godot_api=is_godot_api,
                    )
                )
            i = end_idx
            continue

        if re.match(r"^(?:unsafe\s+)?impl\b", rest):
            # Determine trait impl vs inherent impl and owner type name
            impl_body = re.sub(r"^(?:unsafe\s+)?impl\b", "", rest).strip()
            # Strip leading generic params <...>
            if impl_body.startswith("<"):
                d = 0
                pos = 0
                while pos < len(impl_body):
                    if impl_body[pos] == "<":
                        d += 1
                    elif impl_body[pos] == ">":
                        d -= 1
                        if d == 0:
                            pos += 1
                            break
                    pos += 1
                impl_body = impl_body[pos:].strip()
            impl_body = impl_body.split(" where ")[0].strip()
            is_trait = " for " in impl_body
            target_part = impl_body.split(" for ")[-1].strip() if is_trait else impl_body
            # Extract clean owner identifier
            owner_clean = re.sub(r"<.*>$", "", target_part).strip()
            owner_short = owner_clean.split("::")[-1].strip()
            label = impl_body if is_trait else owner_short
            items.append(
                SourceItem(
                    module=module,
                    kind="impl",
                    name=label,
                    visibility="private",
                    line=line,
                    cfgs=cfgs,
                    derives=derives,
                    attrs=attrs,
                    active_player=act_p,
                    active_research=act_r,
                    active_offline=act_o,
                    owner=owner_short,
                    is_trait_impl=is_trait,
                    is_godot_api=is_godot_api,
                )
            )
            # Parse methods inside this impl block
            if brace_open is not None and brace_close is not None:
                inner_src = src[brace_open + 1 : brace_close - 1]
                base_line_delta = _line_of_offset(src, brace_open + 1) - 1
                for sub in _parse_impl_methods(
                    module, owner_short, inner_src, base_line_delta, cfgs, is_trait, is_godot_api
                ):
                    items.append(sub)
            i = end_idx
            continue

        i = max(end_idx, item_start + 1)

    return items


def _parse_impl_methods(
    module: str,
    owner: str,
    body_src: str,
    line_offset: int,
    parent_cfgs: tuple[str, ...],
    is_trait: bool,
    parent_godot_api: bool,
) -> list[SourceItem]:
    masked = mask_comments_and_strings(body_src)
    n = len(masked)
    i = 0
    out: list[SourceItem] = []

    def skip_ws(idx: int) -> int:
        while idx < n and masked[idx].isspace():
            idx += 1
        return idx

    def read_balanced(idx: int, open_ch: str, close_ch: str) -> int:
        depth = 0
        while idx < n:
            if masked[idx] == open_ch:
                depth += 1
            elif masked[idx] == close_ch:
                depth -= 1
                if depth == 0:
                    return idx + 1
            idx += 1
        return n

    def read_item_end(idx: int) -> tuple[int, int | None]:
        depth_p = depth_b = depth_a = 0
        while idx < n:
            ch = masked[idx]
            if ch == "(":
                depth_p += 1
            elif ch == ")":
                depth_p = max(0, depth_p - 1)
            elif ch == "[":
                depth_b += 1
            elif ch == "]":
                depth_b = max(0, depth_b - 1)
            elif ch == "<":
                depth_a += 1
            elif ch == ">" and (idx == 0 or masked[idx - 1] != "-"):
                depth_a = max(0, depth_a - 1)
            elif depth_p == 0 and depth_b == 0 and depth_a == 0:
                if ch == ";":
                    return idx + 1, None
                if ch == "{":
                    return read_balanced(idx, "{", "}"), idx
            idx += 1
        return n, None

    while i < n:
        i = skip_ws(i)
        if i >= n:
            break
        raw_attrs: list[str] = []
        while i < n and masked[i] == "#" and i + 1 < n and masked[i + 1] == "[":
            end = read_balanced(i + 1, "[", "]")
            raw_attrs.append(body_src[i:end])
            i = skip_ws(end)
        if i >= n:
            break
        start = i
        line = line_offset + _line_of_offset(body_src, start)
        cfgs, derives, attrs, _ = _parse_attrs_text(raw_attrs)
        eff_cfgs = parent_cfgs + cfgs
        end_idx, brace_open = read_item_end(start)
        head_end = brace_open if brace_open is not None else end_idx
        header = " ".join(masked[start:head_end].split())
        m_fn = re.match(
            r"^(?:(pub(?:\s*\([^)]*\))?)\s+)?(?:(?:unsafe|async|const|extern)\s+)*fn\s+([A-Za-z_][A-Za-z0-9_]*)\b",
            header,
        )
        if m_fn:
            vis = " ".join(m_fn.group(1).split()) if m_fn.group(1) else "private"
            name = m_fn.group(2)
            out.append(
                SourceItem(
                    module=module,
                    kind="method",
                    name=name,
                    visibility=vis,
                    line=line,
                    cfgs=eff_cfgs,
                    derives=derives,
                    attrs=attrs,
                    active_player=eval_cfg_list(eff_cfgs, PLAYER_ENV),
                    active_research=eval_cfg_list(eff_cfgs, RESEARCH_GDEXT_ENV),
                    active_offline=eval_cfg_list(eff_cfgs, OFFLINE_DEFAULT_ENV),
                    owner=owner,
                    is_trait_impl=is_trait,
                    is_godot_api=parent_godot_api,
                )
            )
        i = max(end_idx, start + 1)
    return out


# ---------------------------------------------------------------------------
# Original 4-platform symbol extraction & v0 ordinal helpers
# ---------------------------------------------------------------------------

def v0_ordinal(mark: str) -> int:
    if len(mark) == 1:
        return 0
    if mark[2:-1] == "":
        return 1
    val = 0
    for digit in mark[2:-1]:
        val = 62 * val + BASE62.index(digit)
    return val + 2


def extract_demangled_symbols(path: Path, crate: str, *, is_v0: bool, macho: bool) -> list[str]:
    listing = subprocess.check_output(
        ["llvm-nm", "--no-demangle", "--defined-only", "-j", str(path)], text=True
    )
    raws: list[str] = []
    for ln in listing.splitlines():
        s = ln.strip()
        if crate not in s or s.startswith("__imp_"):
            continue
        if is_v0:
            if macho and s.startswith("__R"):
                s = s[1:]
            s = s.removesuffix("$tlv$init")
            if not s.startswith("_R"):
                continue
            s = re.sub(r"\.llvm\.\d+$", "", s)
        raws.append(s)
    if not raws:
        return []
    cmd = ["llvm-cxxfilt"] if is_v0 else ["c++filt", "--format=rust"]
    dem = subprocess.check_output(cmd, input="\n".join(raws) + "\n", text=True).splitlines()
    if not is_v0:
        dem = [re.sub(r"::h[0-9a-f]{16}$", "", d) for d in dem]
    return dem


def collect_original_inventory(ref_dir: Path, modules: set[str]) -> tuple[dict[str, set[str]], dict[str, int]]:
    """Collect all original (module -> {ident}) across Mac x64, Mac arm64, Android arm64, Windows x64."""
    images = [
        ("mac_x86_64", ref_dir / "macos/libgraphwarrust-x86_64.dylib", True, True),
        ("mac_arm64", ref_dir / "macos/libgraphwarrust-arm64.dylib", True, True),
        ("android_arm64", ref_dir / "steam/android-2.0.60/libgraphwarrust.so", False, False),
        ("windows_x64", ref_dir / "windows/graphwarrust-2.0.60.dll", False, False),
    ]
    by_mod: dict[str, set[str]] = defaultdict(set)
    counts: dict[str, int] = {}
    pat = re.compile(r"(?<!\w)graphwarrust::([a-z][a-z0-9_]*)::([A-Za-z_][A-Za-z0-9_]*)")
    for label, path, is_v0, macho in images:
        require(path.is_file(), f"missing original 2.0.60 image: {path}")
        syms = extract_demangled_symbols(path, "graphwarrust", is_v0=is_v0, macho=macho)
        counts[label] = len(syms)
        for d in syms:
            for m in pat.finditer(d):
                mod, ident = m.group(1), m.group(2)
                if mod in modules and ident != "_":
                    by_mod[mod].add(ident)
    return dict(by_mod), counts


# ---------------------------------------------------------------------------
# Necessity taxonomy for non-original items active in player-build
# ---------------------------------------------------------------------------

# Audited dual-mode / platform-compat / internal-helper items active in `player-build`.
# Every single entry here is justified by direct callsite necessity in `src/` so live
# player-build controllers share the exact tested logic with offline pure-Rust tests,
# or satisfies a documented G07 platform-compat guard.
AUDITED_PLAYER_NON_ORIGINAL_ITEMS: dict[tuple[str, str], str] = {
    # Dual-mode geometry / rendering / state-machine shared types & traits
    ("axis_drawer", "Vec2"): "dual-mode-shared-seam",
    ("axis_drawer", "Color"): "dual-mode-shared-seam",
    ("axis_drawer", "Rect2"): "dual-mode-shared-seam",
    ("axis_drawer", "Primitive"): "dual-mode-shared-seam",
    ("axis_drawer", "Transform"): "dual-mode-shared-seam",
    ("effect_drawer", "Color"): "dual-mode-shared-seam",
    ("effect_drawer", "Phase"): "dual-mode-shared-seam",
    ("effect_drawer", "Transform"): "dual-mode-shared-seam",
    ("effect_drawer", "Primitive"): "dual-mode-shared-seam",
    ("effect_drawer", "runtime"): "dual-mode-shared-seam",
    ("entity_drawer", "Vec2"): "dual-mode-shared-seam",
    ("entity_drawer", "Color"): "dual-mode-shared-seam",
    ("entity_drawer", "EntityRingInput"): "dual-mode-shared-seam",
    ("entity_drawer", "SpriteTransform"): "dual-mode-shared-seam",
    ("entity_drawer", "NameLabelLayout"): "dual-mode-shared-seam",
    ("entity_drawer", "asset_candidates"): "dual-mode-shared-seam",
    ("function_drawer", "function_color"): "dual-mode-shared-seam",
    ("graphwar_audio_control", "AudioEvent"): "dual-mode-shared-seam",
    ("graphwar_audio_control", "SoundSlot"): "dual-mode-shared-seam",
    ("graphwar_audio_control", "SoundEvent"): "dual-mode-shared-seam",
    ("graphwar_audio_control", "Subscription"): "dual-mode-shared-seam",
    ("graphwar_button", "ButtonAction"): "dual-mode-shared-seam",
    ("graphwar_campaign_control", "SaveAction"): "dual-mode-shared-seam",
    ("graphwar_client_connection_handler", "Transport"): "dual-mode-shared-seam",
    ("graphwar_client_connection_handler", "ConnectionState"): "dual-mode-shared-seam",
    ("graphwar_computer_player_manager", "BotConfig"): "dual-mode-shared-seam",
    ("graphwar_computer_player_manager", "BotTask"): "dual-mode-shared-seam",
    ("graphwar_computer_player_manager", "PendingSearch"): "dual-mode-shared-seam",
    ("graphwar_computer_player_manager", "NewBot"): "dual-mode-shared-seam",
    ("graphwar_computer_player_manager", "BotParams"): "dual-mode-shared-seam",
    ("graphwar_computer_player_manager", "TurnInfo"): "dual-mode-shared-seam",
    ("graphwar_crash_reporter", "DirectoryError"): "platform-compat",
    ("graphwar_crash_reporter", "ReportHost"): "platform-compat",
    ("graphwar_crash_reporter", "ReportOutput"): "platform-compat",
    ("graphwar_crash_reporter", "ReportPolicy"): "platform-compat",
    ("graphwar_crash_reporter", "ReportWorker"): "platform-compat",
    ("graphwar_crash_reporter", "SenderOutcome"): "platform-compat",
    ("graphwar_crash_reporter", "sender_message"): "platform-compat",
    ("graphwar_draw_util", "Vec2"): "dual-mode-shared-seam",
    ("graphwar_draw_util", "Color"): "dual-mode-shared-seam",
    ("graphwar_draw_util", "DrawCall"): "dual-mode-shared-seam",
    ("graphwar_draw_util", "TeamOverview"): "dual-mode-shared-seam",
    ("graphwar_event", "Event"): "dual-mode-shared-seam",
    ("graphwar_function_evolutionator", "Evaluation"): "dual-mode-shared-seam",
    ("graphwar_function_evolutionator", "Phase"): "dual-mode-shared-seam",
    ("graphwar_function_evolutionator", "VarMode"): "dual-mode-shared-seam",
    ("graphwar_function_evolutionator", "normal_generation"): "dual-mode-shared-seam",
    ("graphwar_function_evolutionator", "prepare_score_function"): "dual-mode-shared-seam",
    ("graphwar_function_evolutionator", "select_candidate"): "dual-mode-shared-seam",
    ("graphwar_function_input", "fold_circumflex_or_superscript"): "dual-mode-shared-seam",
    ("graphwar_function_input", "strip_spaces"): "dual-mode-shared-seam",
    ("graphwar_game_server", "ServerThreadChannels"): "dual-mode-shared-seam",
    ("graphwar_game_server", "RxTxData"): "dual-mode-shared-seam",
    ("graphwar_game_state_manager", "ShotHit"): "dual-mode-shared-seam",
    ("graphwar_game_state_manager", "LevelHook"): "dual-mode-shared-seam",
    ("graphwar_level_generator", "LayoutFailure"): "dual-mode-shared-seam",
    ("graphwar_level_generator", "Obstacle"): "dual-mode-shared-seam",
    ("graphwar_level_manager", "LevelData"): "dual-mode-shared-seam",
    ("graphwar_level_manager", "LevelModes"): "dual-mode-shared-seam",
    ("graphwar_level_manager", "LevelSpec"): "dual-mode-shared-seam",
    ("graphwar_life_manager", "LifeState"): "dual-mode-shared-seam",
    ("graphwar_mode_manager", "AxisMode"): "original-matched",
    ("graphwar_mode_manager", "FunctionMode"): "original-matched",
    ("graphwar_mode_manager", "TimeMode"): "original-matched",
    ("graphwar_obstacle_manager", "ObstacleCircle"): "dual-mode-shared-seam",
    ("graphwar_path_calculator", "GridPos"): "dual-mode-shared-seam",
    ("graphwar_plane", "ObstacleUpdateData"): "dual-mode-shared-seam",
    ("graphwar_player_config", "PlayerConfigEnv"): "dual-mode-shared-seam",
    ("graphwar_player_config", "PlayerConfigFile"): "dual-mode-shared-seam",
    ("graphwar_player_config", "PlayerConfigReadFile"): "dual-mode-shared-seam",
    ("graphwar_player_config", "godot_host"): "dual-mode-shared-seam",
    ("graphwar_player_screen_control", "BlockState"): "dual-mode-shared-seam",
    ("graphwar_player_screen_control", "ButtonIconSink"): "dual-mode-shared-seam",
    ("graphwar_player_screen_control", "ButtonRows"): "dual-mode-shared-seam",
    ("graphwar_player_screen_control", "ConfigField"): "dual-mode-shared-seam",
    ("graphwar_player_screen_control", "CosmeticSelection"): "dual-mode-shared-seam",
    ("graphwar_player_screen_control", "GridItems"): "dual-mode-shared-seam",
    ("graphwar_player_screen_control", "PlayerScreenHost"): "dual-mode-shared-seam",
    ("graphwar_player_screen_control", "live"): "dual-mode-shared-seam",
    ("graphwar_replay_control", "LoadedGame"): "dual-mode-shared-seam",
    ("graphwar_replay_control", "ReplayCapture"): "dual-mode-shared-seam",
    ("graphwar_replay_control", "format_replay_timestamp"): "dual-mode-shared-seam",
    ("graphwar_replay_reader", "parse_event_line"): "dual-mode-shared-seam",
    ("graphwar_replay_reader", "replay_file"): "dual-mode-shared-seam",
    ("graphwar_root_node", "Screen"): "dual-mode-shared-seam",
    ("graphwar_root_node", "UnknownScreenName"): "dual-mode-shared-seam",
    ("graphwar_root_node", "ScreenSwap"): "dual-mode-shared-seam",
    ("graphwar_root_node", "AppMode"): "dual-mode-shared-seam",
    ("graphwar_root_node", "GameStateTransitionHost"): "dual-mode-shared-seam",
    ("graphwar_root_node", "ButtonCommand"): "dual-mode-shared-seam",
    ("graphwar_root_node", "CommandBusHost"): "dual-mode-shared-seam",
    ("graphwar_root_node", "PermissionsResult"): "dual-mode-shared-seam",
    ("graphwar_root_node", "MediaPathHost"): "dual-mode-shared-seam",
    ("graphwar_root_node", "MediaCaptureHost"): "dual-mode-shared-seam",
    ("graphwar_root_node", "RecordingFrame"): "dual-mode-shared-seam",
    ("graphwar_root_node", "VideoCaptureHost"): "dual-mode-shared-seam",
    ("graphwar_root_node", "StartupOptions"): "dual-mode-shared-seam",
    ("graphwar_root_node", "classify_button_command"): "dual-mode-shared-seam",
    ("graphwar_root_node", "initial_options"): "dual-mode-shared-seam",
    ("graphwar_root_node", "show_exit_screen_for_mode"): "dual-mode-shared-seam",
    ("graphwar_server_broker_handler", "Applied"): "dual-mode-shared-seam",
    ("graphwar_server_broker_handler", "BrokerDirectoryStage"): "platform-compat",
    ("graphwar_server_broker_handler", "BrokerEndpoint"): "platform-compat",
    ("graphwar_server_broker_handler", "BrokerFailure"): "dual-mode-shared-seam",
    ("graphwar_server_broker_handler", "resolve_global_server_address_from_url"): "dual-mode-shared-seam",
    ("graphwar_server_connection_handler", "ServerListener"): "dual-mode-shared-seam",
    ("graphwar_server_connection_handler", "ServerStream"): "dual-mode-shared-seam",
    ("graphwar_setup_control", "Team"): "dual-mode-shared-seam",
    ("graphwar_soldier_manager", "SoldierTable"): "dual-mode-shared-seam",
    ("graphwar_stream_buffer", "PeekRead"): "dual-mode-shared-seam",
    ("graphwar_stream_buffer", "StreamRead"): "dual-mode-shared-seam",
    ("graphwar_stream_buffer", "StreamWrite"): "dual-mode-shared-seam",
    ("graphwar_texture_loader", "TextureKind"): "dual-mode-shared-seam",
    ("graphwar_texture_loader", "load_texture_resource"): "dual-mode-shared-seam",
    ("graphwar_video_writer", "VideoSummary"): "platform-compat",
    ("obstacle_drawer", "ObstacleUpdateData"): "dual-mode-shared-seam",
    ("polish_notation_converter", "Token"): "dual-mode-shared-seam",
    # Audited player-active non-original `pub fn` free functions (pure shared helpers / compat)
    ("axis_drawer", "unit_px"): "dual-mode-shared-seam",
    ("backtracer", "panic_log_line"): "platform-compat",
    ("backtracer", "version_line"): "platform-compat",
    ("backtracer", "merged_panic_log"): "platform-compat",
    ("effect_drawer", "board_draw_transform"): "dual-mode-shared-seam",
    ("entity_drawer", "segment_angles"): "dual-mode-shared-seam",
    ("entity_drawer", "half_angle"): "dual-mode-shared-seam",
    ("entity_drawer", "drawn_radius"): "dual-mode-shared-seam",
    ("entity_drawer", "arrow_head"): "dual-mode-shared-seam",
    ("entity_drawer", "team_mirror"): "dual-mode-shared-seam",
    ("entity_drawer", "team_mirror_sign"): "dual-mode-shared-seam",
    ("entity_drawer", "sprite_transform"): "dual-mode-shared-seam",
    ("entity_drawer", "name_label_layout"): "dual-mode-shared-seam",
    ("entity_drawer", "death_alpha"): "dual-mode-shared-seam",
    ("entity_drawer", "ring_transform"): "dual-mode-shared-seam",
    ("function_drawer", "append_window"): "dual-mode-shared-seam",
    ("function_drawer", "comet_head_samples"): "dual-mode-shared-seam",
    ("graphwar_ad_switch", "ads_enabled_from_owned"): "dual-mode-shared-seam",
    ("graphwar_audio_control", "slot_for_effect_kind"): "dual-mode-shared-seam",
    ("graphwar_audio_control", "normalize_pcm"): "dual-mode-shared-seam",
    ("graphwar_audio_control", "humm_phase_step"): "dual-mode-shared-seam",
    ("graphwar_audio_control", "sample_humm_pcm_i16"): "dual-mode-shared-seam",
    ("graphwar_campaign_control", "save_action"): "dual-mode-shared-seam",
    ("graphwar_computer_player_manager", "tier_for_level"): "dual-mode-shared-seam",
    ("graphwar_computer_player_manager", "skin_for_level"): "dual-mode-shared-seam",
    ("graphwar_computer_player_manager", "elite_for_level"): "dual-mode-shared-seam",
    ("graphwar_computer_player_manager", "limit_for_level"): "dual-mode-shared-seam",
    ("graphwar_computer_player_manager", "bot_name"): "dual-mode-shared-seam",
    ("graphwar_crash_reporter", "clear_report_error_message"): "platform-compat",
    ("graphwar_crash_reporter", "clear_report_log_line"): "platform-compat",
    ("graphwar_crash_reporter", "sender_log_line"): "platform-compat",
    ("graphwar_function_evolutionator", "is_friendly"): "dual-mode-shared-seam",
    ("graphwar_function_evolutionator", "variant_b_converged"): "dual-mode-shared-seam",
    ("graphwar_function_evolutionator", "score_from_terms"): "dual-mode-shared-seam",
    ("graphwar_function_manager", "is_active_on_tick"): "dual-mode-shared-seam",
    ("graphwar_function_manager", "is_active_on_tick_no_fade"): "dual-mode-shared-seam",
    ("graphwar_function_manager", "function_fade_on_tick"): "dual-mode-shared-seam",
    ("graphwar_lan_broadcaster_v6", "local_broadcast_address"): "dual-mode-shared-seam",
    ("graphwar_plane", "to_pixel"): "dual-mode-shared-seam",
    ("graphwar_plane", "queued_obstacle_rect"): "dual-mode-shared-seam",
    ("graphwar_plane", "reset_partial_updates"): "dual-mode-shared-seam",
    ("graphwar_plane", "obstacle_partial_update_rect"): "dual-mode-shared-seam",
    ("graphwar_plane", "board_transform_args"): "dual-mode-shared-seam",
    ("graphwar_plane", "board_scale_xy"): "dual-mode-shared-seam",
    ("graphwar_plane", "revealed_points"): "dual-mode-shared-seam",
    ("graphwar_play_screen_control", "font_size_for_width"): "dual-mode-shared-seam",
    ("graphwar_play_screen_control", "end_game_banner_texts"): "dual-mode-shared-seam",
    ("graphwar_play_screen_control", "rgb_to_entry_color"): "dual-mode-shared-seam",
    ("graphwar_replay_control", "replay_entry"): "dual-mode-shared-seam",
    ("graphwar_root_node", "screen_swap"): "dual-mode-shared-seam",
    ("graphwar_root_node", "process_game_state_transition"): "dual-mode-shared-seam",
    ("graphwar_root_node", "process_button_pressed"): "dual-mode-shared-seam",
    ("graphwar_root_node", "user_args_from"): "dual-mode-shared-seam",
    ("graphwar_server_broker_handler", "resolve_global_server_address_with_transport"): "dual-mode-shared-seam",
    ("graphwar_setup_control", "play_chat_button_disabled"): "dual-mode-shared-seam",
    ("graphwar_setup_control", "chat_font_size_for_width"): "dual-mode-shared-seam",
    ("graphwar_setup_control", "soldier_slots"): "dual-mode-shared-seam",
    ("graphwar_shot_calculator", "point_budget"): "dual-mode-shared-seam",
    ("graphwar_shot_calculator", "sqrt_sumsq"): "dual-mode-shared-seam",
    ("graphwar_stream_buffer", "encode_len"): "dual-mode-shared-seam",
    ("graphwar_stream_buffer", "decode_len"): "dual-mode-shared-seam",
    ("graphwar_texture_loader", "path_of"): "dual-mode-shared-seam",
    ("graphwar_texture_loader", "mute_button_icon_name"): "dual-mode-shared-seam",
    ("graphwar_texture_loader", "names_button_icon_name"): "dual-mode-shared-seam",
    ("graphwar_texture_loader", "view_functions_button_icon_name"): "dual-mode-shared-seam",
    ("graphwar_texture_loader", "play_pause_icon_name"): "dual-mode-shared-seam",
    ("graphwar_texture_loader", "lock_button_icon_name"): "dual-mode-shared-seam",
    ("graphwar_texture_loader", "ui_icon_path"): "dual-mode-shared-seam",
    ("graphwar_texture_loader", "rank_icon_path"): "dual-mode-shared-seam",
    ("obstacle_drawer", "alpha_of"): "dual-mode-shared-seam",
    ("obstacle_drawer", "update_alpha"): "dual-mode-shared-seam",
    ("obstacle_drawer", "sprite_transform"): "dual-mode-shared-seam",
}

# Expected player-active `include!(...)` targets across `src/*.rs`: strictly empty
# (all 35 `include!` invocations in `src/` are gated out of `player-build`).
AUDITED_PLAYER_INCLUDES: dict[tuple[str, str], str] = {}


# ---------------------------------------------------------------------------
# Sub-audit 1: Strict src/ boundary & 82-module map
# ---------------------------------------------------------------------------

def audit_src_boundaries(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    src_dir = repo_root / "src"
    require(src_dir.is_dir(), f"missing src directory: {src_dir}")
    entries = sorted(src_dir.iterdir(), key=lambda p: p.name)
    subdirs = [p.name for p in entries if p.is_dir()]
    require(not subdirs, f"unexpected subdirectories in src/: {subdirs}")
    files = [p.name for p in entries if p.is_file()]
    non_rs = [f for f in files if not f.endswith(".rs")]
    require(not non_rs, f"non-Rust files in src/: {non_rs}")
    require("lib.rs" in files, "missing src/lib.rs")
    src_modules = sorted(f[:-3] for f in files if f != "lib.rs")

    cov_path = repo_root / "re/docs/coverage-matrix.tsv"
    require(cov_path.is_file(), f"missing coverage-matrix.tsv: {cov_path}")
    with cov_path.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader((ln for ln in fh if not ln.startswith("#")), delimiter="\t"))
    matrix_modules = sorted(r["module"].removesuffix(".rs") for r in rows)
    scope_counts = Counter(r["scope"] for r in rows)
    require(len(matrix_modules) == 82, f"expected 82 modules in coverage-matrix.tsv, got {len(matrix_modules)}")
    require(
        scope_counts == Counter({"graphwar": 66, "other": 16}),
        f"unexpected scope breakdown: {dict(scope_counts)}",
    )
    extra_src = sorted(set(src_modules) - set(matrix_modules))
    missing_src = sorted(set(matrix_modules) - set(src_modules))
    require(not extra_src and not missing_src, f"src/ module drift: extra={extra_src}, missing={missing_src}")

    # Verify zero re_meta references across all 83 src/*.rs files
    re_meta_hits = []
    for p in entries:
        if "re_meta" in p.read_text(encoding="utf-8"):
            re_meta_hits.append(p.name)
    require(not re_meta_hits, f"re_meta reference leaked into src/: {re_meta_hits}")

    # Verify src/lib.rs module declarations and _scaffold gate
    lib_text = (src_dir / "lib.rs").read_text(encoding="utf-8")
    declared = set(re.findall(r"^\s*pub\s+mod\s+([a-z][a-z0-9_]*)\s*;", lib_text, re.M))
    require(declared == set(matrix_modules), f"lib.rs pub mod mismatch: {declared ^ set(matrix_modules)}")
    require(
        '#[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]' in lib_text
        and "pub mod _scaffold;" in lib_text,
        "lib.rs _scaffold player-build gate missing or altered",
    )

    return {
        "src_file_count": len(files),
        "module_count": len(src_modules),
        "scope_counts": dict(scope_counts),
        "subdirs": subdirs,
        "re_meta_hits": re_meta_hits,
        "modules": src_modules,
    }


# ---------------------------------------------------------------------------
# Sub-audit 2: 82-module source reverse inventory + compiled ELF cross-check
# ---------------------------------------------------------------------------

def audit_reverse_inventory(
    repo_root: Path,
    ref_dir: Path,
    modules: list[str],
    *,
    player_so: Path | None = None,
    research_so: Path | None = None,
) -> dict[str, Any]:
    mod_set = set(modules)
    orig_by_mod, orig_sym_counts = collect_original_inventory(ref_dir, mod_set)

    # Also include serde struct names from struct_audit.tsv as original-matched
    sa_path = repo_root / "re/fixtures/struct_audit.tsv"
    if sa_path.is_file():
        for ln in sa_path.read_text(encoding="utf-8").splitlines():
            if ln.startswith("#") or not ln.strip():
                continue
            cols = ln.split("\t")
            if len(cols) >= 6 and cols[5] == "match":
                m_file = re.search(r"src/([a-z0-9_]+)\.rs", cols[1])
                name = cols[0].split("::")[-1].strip()
                if m_file and m_file.group(1) in mod_set and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                    orig_by_mod.setdefault(m_file.group(1), set()).add(name)

    all_items: list[SourceItem] = []
    cfg_counter: Counter[str] = Counter()
    for mod in modules:
        src_text = (repo_root / "src" / f"{mod}.rs").read_text(encoding="utf-8")
        for m in re.finditer(r"#\[cfg(?:_attr)?\([^\]]+\)\]", src_text):
            cfg_counter[" ".join(m.group(0).split())] += 1
        all_items.extend(parse_module_items(mod, src_text))

    # Classify every top-level type/trait/free-fn/mod/impl/include item
    categories: Counter[str] = Counter()
    player_non_orig_types_and_traits: list[dict[str, Any]] = []
    player_non_orig_free_fns: list[dict[str, Any]] = []
    research_gated_items: list[dict[str, Any]] = []
    unexplained_player_types: list[dict[str, Any]] = []
    pub_methods_summary: Counter[str] = Counter()

    for item in all_items:
        if item.kind == "method":
            if item.visibility.startswith("pub"):
                if item.active_player:
                    pub_methods_summary["pub_method_active_player"] += 1
                else:
                    pub_methods_summary["pub_method_gated_out_of_player"] += 1
            continue

        if item.kind in ("const", "static", "type"):
            if item.active_player:
                if item.name in orig_by_mod.get(item.module, ()):
                    categories["original-matched"] += 1
                else:
                    categories["public-const-or-alias"] += 1
            else:
                categories["research-test-hook"] += 1
            continue

        if item.kind == "include":
            if item.active_player:
                cls = AUDITED_PLAYER_INCLUDES.get((item.module, item.name))
                if cls is not None:
                    categories[cls] += 1
                else:
                    categories["unexplained-player-wrapper"] += 1
                    unexplained_player_types.append(
                        {
                            "module": item.module,
                            "kind": "include",
                            "name": item.name,
                            "line": item.line,
                            "visibility": item.visibility,
                        }
                    )
            else:
                categories["research-test-hook"] += 1
                research_gated_items.append(
                    {"module": item.module, "kind": item.kind, "name": item.name, "line": item.line, "cfgs": list(item.cfgs)}
                )
            continue

        if item.kind == "impl":
            if not item.active_player:
                if any('not(feature = "gdext-bindings")' in c for c in item.cfgs):
                    categories["non-gdext-offline-model"] += 1
                else:
                    categories["research-test-hook"] += 1
            elif item.is_godot_api or (item.is_trait_impl and any(
                t in item.name for t in ("IControl", "INode", "IButton", "ILineEdit", "IVBoxContainer")
            )):
                categories["gdext-registration-glue"] += 1
            elif item.owner in orig_by_mod.get(item.module, ()):
                categories["original-matched"] += 1
            else:
                categories["dual-mode-shared-seam"] += 1
            continue

        # struct, enum, trait, fn, mod
        if not item.active_player:
            if any('not(feature = "gdext-bindings")' in c for c in item.cfgs):
                categories["non-gdext-offline-model"] += 1
            elif any("video-codecs" in c or "target_os" in c or "target_arch" in c for c in item.cfgs):
                categories["platform-compat"] += 1
            else:
                categories["research-test-hook"] += 1
                research_gated_items.append(
                    {"module": item.module, "kind": item.kind, "name": item.name, "line": item.line, "cfgs": list(item.cfgs)}
                )
            continue

        # Active in player-build
        if item.name in orig_by_mod.get(item.module, ()):
            categories["original-matched"] += 1
            continue

        key = (item.module, item.name)
        if item.kind in ("struct", "enum", "trait", "mod"):
            cls = AUDITED_PLAYER_NON_ORIGINAL_ITEMS.get(key)
            if cls is not None:
                categories[cls] += 1
                player_non_orig_types_and_traits.append(
                    {"module": item.module, "kind": item.kind, "name": item.name, "line": item.line, "class": cls}
                )
            elif item.visibility == "private":
                categories["dual-mode-shared-seam"] += 1
                player_non_orig_types_and_traits.append(
                    {"module": item.module, "kind": item.kind, "name": item.name, "line": item.line, "class": "private-internal-helper"}
                )
            else:
                categories["unexplained-player-wrapper"] += 1
                unexplained_player_types.append(
                    {"module": item.module, "kind": item.kind, "name": item.name, "line": item.line, "visibility": item.visibility}
                )
        elif item.kind == "fn":
            cls = AUDITED_PLAYER_NON_ORIGINAL_ITEMS.get(key)
            if cls is not None:
                categories[cls] += 1
                if item.visibility == "pub":
                    player_non_orig_free_fns.append(
                        {"module": item.module, "name": item.name, "line": item.line, "visibility": item.visibility, "class": cls}
                    )
            elif item.visibility == "private" or item.visibility.startswith("pub("):
                categories["dual-mode-shared-seam"] += 1
            else:
                categories["unexplained-player-wrapper"] += 1
                unexplained_player_types.append(
                    {"module": item.module, "kind": "fn", "name": item.name, "line": item.line, "visibility": item.visibility}
                )

    require(
        len(unexplained_player_types) == 0,
        f"unexplained non-original player-build wrappers found: {unexplained_player_types}",
    )

    compiled_report: dict[str, Any] = {"checked": False}
    if player_so is not None:
        compiled_report = audit_compiled_symbols(player_so, research_so, mod_set, orig_by_mod)

    return {
        "original_symbol_counts": orig_sym_counts,
        "original_unique_mod_ident_pairs": sum(len(v) for v in orig_by_mod.values()),
        "total_parsed_items": len(all_items),
        "cfg_distinct_forms": len(cfg_counter),
        "cfg_total_occurrences": sum(cfg_counter.values()),
        "cfg_top_forms": cfg_counter.most_common(12),
        "category_counts": dict(sorted(categories.items())),
        "pub_methods_summary": dict(pub_methods_summary),
        "player_non_original_types_and_traits": player_non_orig_types_and_traits,
        "player_non_original_pub_free_fns": player_non_orig_free_fns,
        "research_gated_item_count": len(research_gated_items),
        "unexplained_player_wrappers": unexplained_player_types,
        "compiled_symbols": compiled_report,
    }


def audit_compiled_symbols(
    player_so: Path,
    research_so: Path | None,
    mod_set: set[str],
    orig_by_mod: dict[str, set[str]],
) -> dict[str, Any]:
    require(player_so.is_file(), f"missing player .so: {player_so}")
    pl_syms = extract_demangled_symbols(player_so, "gw2_rebuild", is_v0=True, macho=False)
    require(len(pl_syms) > 2000, f"suspiciously few player v0 symbols: {len(pl_syms)}")

    # Dynamic exports must have gdext_rust_init and zero gw2_* research C-ABI hooks
    dyns = subprocess.check_output(["nm", "-D", "--defined-only", str(player_so)], text=True)
    dyn_names = [ln.split()[-1] for ln in dyns.splitlines() if ln.strip()]
    gw2_exports = [n for n in dyn_names if n.startswith("gw2_")]
    require("gdext_rust_init" in dyn_names, "player-build missing gdext_rust_init export")
    require(not gw2_exports, f"research C-ABI exports leaked into player-build: {gw2_exports}")

    # Zero _scaffold symbols in player-build
    pl_scaffold = [d for d in pl_syms if "_scaffold" in d]
    require(not pl_scaffold, f"_scaffold symbols leaked into player-build: {pl_scaffold[:5]}")

    # Check non-82-module paths in player-build
    pl_nonmod = sorted(
        {
            m.group(1)
            for d in pl_syms
            for m in re.finditer(r"(?<!\w)gw2_rebuild::([a-z_][a-z0-9_]*)", d)
            if m.group(1) not in mod_set
        }
    )
    allowed_compat = {"bot_workers", "linux_signals", "function_math"}
    unexpected_nonmod = sorted(set(pl_nonmod) - allowed_compat)
    require(not unexpected_nonmod, f"unexpected non-82-module paths in player-build: {unexpected_nonmod}")

    # Collect compiled entities per module and verify every non-original entity is audited
    pat = re.compile(r"(?<!\w)gw2_rebuild::([a-z][a-z0-9_]*)::([A-Za-z_][A-Za-z0-9_]*)")
    pl_by_mod: dict[str, set[str]] = defaultdict(set)
    for d in pl_syms:
        for m in pat.finditer(d):
            if m.group(1) in mod_set and m.group(2) != "_":
                pl_by_mod[m.group(1)].add(m.group(2))

    compiled_extra: list[dict[str, str]] = []
    unexplained_compiled: list[tuple[str, str]] = []
    for mod in sorted(mod_set):
        for ident in sorted(pl_by_mod[mod] - orig_by_mod.get(mod, set())):
            cls = AUDITED_PLAYER_NON_ORIGINAL_ITEMS.get((mod, ident))
            if cls is None:
                unexplained_compiled.append((mod, ident))
            else:
                compiled_extra.append({"module": mod, "ident": ident, "class": cls})
    require(
        not unexplained_compiled,
        f"unexplained compiled entities in player-build .so: {unexplained_compiled}",
    )

    research_info: dict[str, Any] = {"checked": False}
    if research_so is not None:
        require(research_so.is_file(), f"missing research .so: {research_so}")
        rs_syms = extract_demangled_symbols(research_so, "gw2_rebuild", is_v0=True, macho=False)
        rs_scaffold = [d for d in rs_syms if "_scaffold" in d]
        require(len(rs_scaffold) > 0, "research build unexpectedly contains zero _scaffold symbols")
        research_info = {
            "checked": True,
            "symbol_count": len(rs_syms),
            "scaffold_symbol_count": len(rs_scaffold),
            "delta_vs_player": len(rs_syms) - len(pl_syms),
        }

    return {
        "checked": True,
        "player_symbol_count": len(pl_syms),
        "dynamic_exports": dyn_names,
        "player_scaffold_symbols": len(pl_scaffold),
        "player_non_82_module_paths": pl_nonmod,
        "compiled_non_original_entities": compiled_extra,
        "unexplained_compiled_entities": unexplained_compiled,
        "research": research_info,
    }


# ---------------------------------------------------------------------------
# Sub-audit 3: Client (22 managers / 69 subs) & Server (20 managers / 79+9 subs)
# ---------------------------------------------------------------------------

def _normalize_manager_ctor(expr: str) -> str:
    aliases = {
        "SoldierTable": "GraphwarSoldierManager",
        "LifeState": "GraphwarLifeManager",
    }
    return aliases.get(expr, expr)


def audit_assembly_closures(
    repo_root: Path,
    *,
    player_so: Path | None = None,
    research_so: Path | None = None,
) -> dict[str, Any]:
    # 1. Ground truth from original Linux & Android fixtures
    mgr_truth_path = repo_root / "re/fixtures/manager_constructor_truth.jsonl"
    srv_truth_path = repo_root / "re/fixtures/server_connection_truth.jsonl"
    require(mgr_truth_path.is_file(), f"missing {mgr_truth_path}")
    require(srv_truth_path.is_file(), f"missing {srv_truth_path}")

    client_truth = [json.loads(ln) for ln in mgr_truth_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    require(len(client_truth) == 22, f"expected 22 client manager truth rows, got {len(client_truth)}")
    client_truth_order = [r["name"] for r in client_truth]
    client_truth_subs = sum(len(r["subscriptions"]) for r in client_truth)
    require(client_truth_subs == 69, f"expected 69 client subscriptions in truth, got {client_truth_subs}")
    reg_by = Counter(r["registered_by"] for r in client_truth)
    require(
        reg_by == Counter({"subscribe_to_events_event_handler": 19, "new": 2, None: 1}),
        f"unexpected registered_by split: {dict(reg_by)}",
    )

    srv_rows = [json.loads(ln) for ln in srv_truth_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    srv_adds = [r for r in srv_rows if r.get("op") == "add"]
    srv_rooms = [r for r in srv_rows if r.get("op") == "room"]
    require(len(srv_adds) == 20, f"expected 20 server manager rows, got {len(srv_adds)}")
    require(len(srv_rooms) == 1, f"expected 1 server room row, got {len(srv_rooms)}")
    srv_truth_order = [r["name"] for r in srv_adds]
    srv_mgr_subs = sum(len(r["subs"]) for r in srv_adds)
    srv_room_subs = len(srv_rooms[0]["subs"])
    srv_room_events = [pair[1] for pair in srv_rooms[0]["subs"]]
    require(srv_mgr_subs == 79, f"expected 79 server manager subs, got {srv_mgr_subs}")
    require(srv_room_subs == 9, f"expected 9 server room subs, got {srv_room_subs}")

    # 2. Parse src/graphwar_game_client.rs registration order
    client_src = (repo_root / "src/graphwar_game_client.rs").read_text(encoding="utf-8")
    m_with = re.search(r"pub\s+fn\s+with_transport\b(.*?)\n\s*Self\s*\{", client_src, re.S)
    require(m_with is not None, "missing GraphwarGameClient::with_transport")
    client_calls = re.findall(r"modules\.borrow_mut\(\)\.add_module\(\s*([A-Za-z0-9_]+)(?:::<[^>]+>)?::new\(", m_with.group(1))
    client_src_order = [_normalize_manager_ctor(c) for c in client_calls]
    require(
        client_src_order == client_truth_order,
        f"client manager registration order mismatch:\n  src={client_src_order}\n  truth={client_truth_order}",
    )

    # 3. Parse src/graphwar_game_server.rs registration order & ROOM_INFO_UPDATE_EVENTS
    server_src = (repo_root / "src/graphwar_game_server.rs").read_text(encoding="utf-8")
    m_asm = re.search(r"pub\s+fn\s+assemble\b(.*?)Ok\(local_addr\)", server_src, re.S)
    require(m_asm is not None, "missing GameServerData::assemble")
    asm_body = m_asm.group(1)
    srv_src_order: list[str] = []
    for ln in asm_body.splitlines():
        if "modules.borrow_mut().add_module(" not in ln:
            continue
        if "listen(handler)" in ln:
            srv_src_order.append("GraphwarServerConnectionHandler")
        else:
            m_c = re.search(r"add_module\(\s*([A-Za-z0-9_]+)(?:::<[^>]+>)?::new\(", ln)
            require(m_c is not None, f"unrecognized server add_module line: {ln.strip()}")
            srv_src_order.append(_normalize_manager_ctor(m_c.group(1)))
    require(
        srv_src_order == srv_truth_order,
        f"server manager registration order mismatch:\n  src={srv_src_order}\n  truth={srv_truth_order}",
    )
    m_room_const = re.search(r"ROOM_INFO_UPDATE_EVENTS\s*:\s*\[&str;\s*9\]\s*=\s*\[(.*?)\];", server_src, re.S)
    require(m_room_const is not None, "missing ROOM_INFO_UPDATE_EVENTS constant")
    src_room_events = re.findall(r'"([a-z0-9_]+)"', m_room_const.group(1))
    require(
        src_room_events == srv_room_events,
        f"server room subscription list mismatch:\n  src={src_room_events}\n  truth={srv_room_events}",
    )

    # 4. Cross-check compiled symbols in player-build and research-build when supplied
    bin_checks: dict[str, Any] = {}
    for label, so_path in (("player", player_so), ("research", research_so)):
        if so_path is None:
            continue
        syms = extract_demangled_symbols(so_path, "gw2_rebuild", is_v0=True, macho=False)
        joined = "\n".join(syms)
        has_client_new = "<gw2_rebuild::graphwar_game_client::GraphwarGameClient>::new" in joined
        has_client_with_transport = (
            "<gw2_rebuild::graphwar_game_client::GraphwarGameClient>::with_transport" in joined
        )
        has_server_thread = "gw2_rebuild::graphwar_game_server::game_server_thread" in joined
        has_room_sub = "subscribe_to_room_info_updates" in joined
        if label == "player":
            require(has_client_new, "player build missing GraphwarGameClient::new (with_transport must inline)")
            require(
                not has_client_with_transport,
                "player build leaked standalone GraphwarGameClient::with_transport symbol",
            )
        else:
            require(
                has_client_new or has_client_with_transport,
                f"{label} build missing GraphwarGameClient constructor symbol",
            )
        require(has_server_thread, f"{label} build missing game_server_thread")
        require(has_room_sub, f"{label} build missing subscribe_to_room_info_updates closure")
        all_expected_mgrs = sorted(set(client_truth_order) | set(srv_truth_order))
        missing_mgr_syms = [m for m in all_expected_mgrs if m not in joined]
        require(not missing_mgr_syms, f"{label} build missing manager symbols: {missing_mgr_syms}")
        bin_checks[label] = {
            "client_new": has_client_new,
            "client_with_transport": has_client_with_transport,
            "server_thread": has_server_thread,
            "room_info_closure": has_room_sub,
            "unique_managers_present": len(all_expected_mgrs),
        }

    return {
        "client_managers": len(client_src_order),
        "client_subscriptions": client_truth_subs,
        "client_registered_by": {str(k): v for k, v in reg_by.items()},
        "server_managers": len(srv_src_order),
        "server_manager_subscriptions": srv_mgr_subs,
        "server_room_subscriptions": srv_room_subs,
        "server_total_subscriptions": srv_mgr_subs + srv_room_subs,
        "binary_checks": bin_checks,
    }


# ---------------------------------------------------------------------------
# Sub-audit 4: Exact accounting of all 24 C-44 macro-offset keys
# ---------------------------------------------------------------------------

def derive_impl_count_rust196(derives: Sequence[str]) -> int:
    """Exact number of impl blocks emitted by built-in #[derive(...)] in rustc 1.96."""
    dset = {d.split("::")[-1].strip() for d in derives}
    total = 0
    for d in dset:
        if d in ("GodotClass", "Parser", "Serialize", "Deserialize"):
            continue
        if d == "PartialEq":
            # PartialEq emits both StructuralPartialEq and PartialEq
            total += 2
        elif d in ("Clone", "Copy", "Debug", "Eq", "Hash", "PartialOrd", "Ord", "Default"):
            total += 1
        else:
            total += 1
    if "Clone" in dset and "Copy" in dset:
        # Rust 1.96 emits `unsafe impl TrivialClone for T {}` alongside Copy+Clone
        total += 1
    return total


C44_MODULES: dict[str, dict[str, Any]] = {
    "entity_drawer": {
        "owner": "EntityDrawer",
        "residual_keys": 7,
        "expected_rel_offset": 11,
        "mac_class_id_ord": 1,
        "mac_class_id_mark": "Xs_",
    },
    "effect_drawer": {
        "owner": "EffectDrawer",
        "residual_keys": 1,
        "expected_rel_offset": 11,
        "mac_class_id_ord": 3,
        "mac_class_id_mark": "Xs1_",
    },
    "graphwar_setup_control": {
        "owner": "GraphwarSetupControl",
        "residual_keys": 10,
        "expected_rel_offset": 11,
        "mac_class_id_ord": 1,
        "mac_class_id_mark": "Xs_",
    },
    "graphwar_root_node": {
        "owner": "GraphwarRootNode",
        "residual_keys": 6,
        "expected_rel_offset": 9,
        "mac_class_id_ord": 7,
        "mac_class_id_mark": "Xs5_",
    },
}


def _extract_class_id_mark(path: Path, crate: str, mod: str, owner: str, *, macho: bool) -> tuple[int, str]:
    listing = subprocess.check_output(["llvm-nm", "--defined-only", str(path)], text=True)
    prefix = "_" if macho else ""
    pat = re.compile(
        rf"^[0-9a-fA-F]+ [dD] {prefix}_RNvNv(X(?:s[0-9a-zA-Z]*_)?)NtCs[0-9a-zA-Z]+_"
        rf"{len(crate)}{re.escape(crate)}{len(mod)}{re.escape(mod)}NtB[0-9a-zA-Z]*_"
        rf"{len(owner)}{re.escape(owner)}"
        r"NtNtNtCs[0-9a-zA-Z]+_10godot_core3obj6traits10GodotClass8class_id8CLASS_ID"
        r"(?:\.llvm\.[0-9]+)?$",
        re.M,
    )
    hits = pat.findall(listing)
    require(len(hits) == 1, f"expected 1 CLASS_ID for {crate}::{mod}::{owner}, found {hits}")
    return v0_ordinal(hits[0]), hits[0]


def audit_c44_macro_offsets(
    repo_root: Path,
    ref_dir: Path,
    *,
    player_so: Path | None = None,
) -> dict[str, Any]:
    mac_x64 = ref_dir / "macos/libgraphwarrust-x86_64.dylib"
    mac_arm = ref_dir / "macos/libgraphwarrust-arm64.dylib"
    require(mac_x64.is_file() and mac_arm.is_file(), "missing Mac 2.0.60 dylibs for C-44 check")

    results: dict[str, Any] = {}
    total_residual_keys = 0

    for mod, spec in C44_MODULES.items():
        owner = spec["owner"]
        total_residual_keys += spec["residual_keys"]
        mac_x_ord, mac_x_mk = _extract_class_id_mark(mac_x64, "graphwarrust", mod, owner, macho=True)
        mac_a_ord, mac_a_mk = _extract_class_id_mark(mac_arm, "graphwarrust", mod, owner, macho=True)
        require(
            (mac_x_ord, mac_x_mk) == (mac_a_ord, mac_a_mk) == (spec["mac_class_id_ord"], spec["mac_class_id_mark"]),
            f"Mac CLASS_ID mismatch for {mod}: x64={(mac_x_ord, mac_x_mk)} arm={(mac_a_ord, mac_a_mk)}",
        )

        src = (repo_root / "src" / f"{mod}.rs").read_text(encoding="utf-8")
        items = parse_module_items(mod, src)

        # Find the #[derive(GodotClass)] struct line for `owner` active in player-build
        godot_structs = [
            it for it in items
            if it.kind == "struct" and it.name == owner and it.active_player and "GodotClass" in it.derives
        ]
        require(len(godot_structs) == 1, f"expected 1 GodotClass {owner} in {mod}.rs, found {len(godot_structs)}")
        class_line = godot_structs[0].line

        # 1. All plain (non-#[godot_api]) impl blocks active in player-build run BEFORE proc macros
        plain_impls = [
            it for it in items
            if it.kind == "impl" and it.active_player and not it.is_godot_api
        ]
        # 2. All built-in #[derive(...)] items declared BEFORE class_line active in player-build
        pre_class_derives = [
            it for it in items
            if it.kind in ("struct", "enum") and it.active_player and it.line < class_line and it.derives
        ]

        derive_breakdown = []
        derive_impl_total = 0
        test_only_derive_impls = 0
        for it in pre_class_derives:
            cnt = derive_impl_count_rust196(it.derives)
            derive_impl_total += cnt
            # Traits strictly unnecessary for player runtime (Debug/PartialEq/Eq/Hash/PartialOrd/Ord on helper types)
            convenience = [d for d in it.derives if d in ("Debug", "PartialEq", "Eq", "Hash", "PartialOrd", "Ord")]
            conv_cnt = sum(2 if d == "PartialEq" else 1 for d in convenience)
            test_only_derive_impls += conv_cnt
            derive_breakdown.append(
                {
                    "type": it.name,
                    "line": it.line,
                    "derives": list(it.derives),
                    "emitted_impls": cnt,
                    "convenience_derives": convenience,
                    "convenience_impls": conv_cnt,
                }
            )

        predicted_class_ord = len(plain_impls) + derive_impl_total
        shift_vs_mac = predicted_class_ord - mac_x_ord

        compiled_check: dict[str, Any] = {"checked": False}
        if player_so is not None:
            pl_ord, pl_mk = _extract_class_id_mark(player_so, "gw2_rebuild", mod, owner, macho=False)
            require(
                pl_ord == predicted_class_ord,
                f"C-44 ordinal accounting mismatch for {mod}: predicted={predicted_class_ord} != compiled={pl_ord} ({pl_mk})",
            )
            compiled_check = {
                "checked": True,
                "player_class_id_ord": pl_ord,
                "player_class_id_mark": pl_mk,
                "residual_error": pl_ord - predicted_class_ord,
            }

        results[mod] = {
            "owner": owner,
            "residual_keys": spec["residual_keys"],
            "class_relative_offset": spec["expected_rel_offset"],
            "mac_class_id_ord": mac_x_ord,
            "mac_class_id_mark": mac_x_mk,
            "plain_impl_count": len(plain_impls),
            "plain_impls": [{"line": it.line, "label": it.name, "is_trait": it.is_trait_impl} for it in plain_impls],
            "pre_class_derive_impl_count": derive_impl_total,
            "pre_class_derives": derive_breakdown,
            "test_convenience_derive_impls": test_only_derive_impls,
            "predicted_player_class_id_ord": predicted_class_ord,
            "shift_vs_mac": shift_vs_mac,
            "compiled": compiled_check,
        }

    require(total_residual_keys == 24, f"expected 24 total C-44 residual keys, got {total_residual_keys}")
    return {"total_residual_keys": total_residual_keys, "modules": results}


# ---------------------------------------------------------------------------
# Negative tamper self-tests (must reject every injected defect)
# ---------------------------------------------------------------------------

def _make_shadow_repo(repo_root: Path, dst: Path) -> Path:
    """Create a lightweight symlinked repo copy so negative controls call real audit functions."""
    (dst / "src").mkdir(parents=True, exist_ok=True)
    for p in (repo_root / "src").iterdir():
        (dst / "src" / p.name).symlink_to(p)
    (dst / "re" / "docs").mkdir(parents=True, exist_ok=True)
    (dst / "re" / "docs" / "coverage-matrix.tsv").symlink_to(repo_root / "re" / "docs" / "coverage-matrix.tsv")
    (dst / "re" / "fixtures").mkdir(parents=True, exist_ok=True)
    for fname in (
        "manager_constructor_truth.jsonl",
        "game_client_truth.jsonl",
        "server_connection_truth.jsonl",
    ):
        (dst / "re" / "fixtures" / fname).symlink_to(repo_root / "re" / "fixtures" / fname)
    return dst


def _replace_shadow_file(shadow_root: Path, rel_path: str, content: str) -> None:
    target = shadow_root / rel_path
    if target.is_symlink() or target.exists():
        target.unlink()
    target.write_text(content, encoding="utf-8")


def run_negative_controls(repo_root: Path, ref_dir: Path, report: dict[str, Any]) -> list[str]:
    import tempfile

    rejected: list[str] = []
    mods = list(report["src_boundaries"]["modules"])

    def expect_fail(label: str, fn) -> None:
        try:
            fn()
        except AuditError:
            rejected.append(label)
            return
        raise AuditError(f"negative control FAILED to reject: {label}")

    # 1. Tamper: inject unexplained pub struct containing "br" (regression for lexer bug)
    def _neg_unexplained_pub_struct() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            base = (repo_root / "src/graphwar_logger.rs").read_text(encoding="utf-8")
            _replace_shadow_file(
                sh,
                "src/graphwar_logger.rs",
                base + "\npub struct FabricBrokerWrapper { pub x: u32 }\n",
            )
            audit_reverse_inventory(sh, ref_dir, mods)

    expect_fail("unexplained_pub_struct_with_br_in_player_build", _neg_unexplained_pub_struct)

    # 2. Tamper: inject unexplained pub fn free function active in player-build
    def _neg_unexplained_pub_fn() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            base = (repo_root / "src/graphwar_logger.rs").read_text(encoding="utf-8")
            _replace_shadow_file(
                sh,
                "src/graphwar_logger.rs",
                base + "\npub fn totally_unexplained_player_wrapper() -> u32 { 42 }\n",
            )
            audit_reverse_inventory(sh, ref_dir, mods)

    expect_fail("unexplained_pub_fn_in_player_build", _neg_unexplained_pub_fn)

    # 3. Tamper: inject unexplained include!(...) active in player-build
    def _neg_unexplained_include() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            base = (repo_root / "src/graphwar_logger.rs").read_text(encoding="utf-8")
            _replace_shadow_file(
                sh,
                "src/graphwar_logger.rs",
                base + '\ninclude!("sneaky_wrapper.rs");\n',
            )
            audit_reverse_inventory(sh, ref_dir, mods)

    expect_fail("unexplained_include_in_player_build", _neg_unexplained_include)

    # 4. Tamper: cfg(not(feature = "player-build")) evaluated in PLAYER_ENV must be False
    def _neg_cfg_leak() -> None:
        active = eval_cfg_list(['#[cfg(not(feature = "player-build"))]'], PLAYER_ENV)
        require(active, "expected false in PLAYER_ENV")

    expect_fail("research_hook_excluded_from_player_build", _neg_cfg_leak)

    # 5. Tamper: swapped client manager order via real audit_assembly_closures
    def _neg_swapped_client_slot() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            lines = (repo_root / "src/graphwar_game_client.rs").read_text(encoding="utf-8").splitlines(keepends=True)
            i1 = next(i for i, ln in enumerate(lines) if "add_module(GraphwarPlayerManager::new(" in ln)
            i2 = next(i for i, ln in enumerate(lines) if "add_module(GraphwarPlanePosManager::new(" in ln)
            lines[i1], lines[i2] = lines[i2], lines[i1]
            _replace_shadow_file(sh, "src/graphwar_game_client.rs", "".join(lines))
            audit_assembly_closures(sh)

    expect_fail("swapped_client_manager_slot", _neg_swapped_client_slot)

    # 6. Tamper: dropped server room subscription via real audit_assembly_closures
    def _neg_missing_room_sub() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            txt = (repo_root / "src/graphwar_game_server.rs").read_text(encoding="utf-8")
            _replace_shadow_file(sh, "src/graphwar_game_server.rs", txt.replace('"lock_info_event",', "", 1))
            audit_assembly_closures(sh)

    expect_fail("missing_server_room_subscription", _neg_missing_room_sub)

    # 7. Tamper: C-44 derive impl shift detected by real audit_c44_macro_offsets
    def _neg_c44_derive_shift() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            txt = (repo_root / "src/entity_drawer.rs").read_text(encoding="utf-8")
            tampered = txt.replace(
                "#[derive(GodotClass)]",
                "#[derive(Debug)]\nstruct TamperPreClass;\n\n#[derive(GodotClass)]",
                1,
            )
            _replace_shadow_file(sh, "src/entity_drawer.rs", tampered)
            orig_ord = report["c44_macro_offsets"]["modules"]["entity_drawer"]["predicted_player_class_id_ord"]
            new_ord = audit_c44_macro_offsets(sh, ref_dir)["modules"]["entity_drawer"]["predicted_player_class_id_ord"]
            require(new_ord == orig_ord, f"C-44 ordinal shifted: {orig_ord} -> {new_ord}")

    expect_fail("c44_pre_class_derive_ordinal_shift", _neg_c44_derive_shift)

    # 8. Tamper: extra 83rd module in src/ rejected by real audit_src_boundaries
    def _neg_extra_src_module() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            _replace_shadow_file(sh, "src/extra_fake_module.rs", "pub fn leak() {}\n")
            audit_src_boundaries(sh)

    expect_fail("extra_83rd_module_in_src", _neg_extra_src_module)

    # 9. Tamper: re_meta leak in src/ rejected by real audit_src_boundaries
    def _neg_re_meta_leak() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            base = (repo_root / "src/graphwar_logger.rs").read_text(encoding="utf-8")
            _replace_shadow_file(sh, "src/graphwar_logger.rs", base + "\n// re_meta: leaked\n")
            audit_src_boundaries(sh)

    expect_fail("re_meta_leak_in_src", _neg_re_meta_leak)

    require(len(rejected) == 9, f"expected 9 rejected negative controls, got {len(rejected)}")
    return rejected


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run_audit(
    *,
    repo_root: Path = REPO_ROOT,
    ref_dir: Path | None = None,
    player_so: Path | None = None,
    research_so: Path | None = None,
    negative: bool = False,
) -> dict[str, Any]:
    ref = resolve_reference_dir(repo_root, ref_dir)
    src_b = audit_src_boundaries(repo_root)
    rev = audit_reverse_inventory(
        repo_root, ref, src_b["modules"], player_so=player_so, research_so=research_so
    )
    asm = audit_assembly_closures(repo_root, player_so=player_so, research_so=research_so)
    c44 = audit_c44_macro_offsets(repo_root, ref, player_so=player_so)
    report: dict[str, Any] = {
        "src_boundaries": src_b,
        "reverse_inventory": rev,
        "assembly_closures": asm,
        "c44_macro_offsets": c44,
    }
    if negative:
        report["negative_controls_rejected"] = run_negative_controls(repo_root, ref, report)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true", help="run negative tamper controls")
    parser.add_argument("--details", action="store_true", help="print per-item breakdown")
    parser.add_argument("--reference", type=Path, help="path to read-only .reference directory")
    parser.add_argument("--player-so", type=Path, help="Linux 1.96 v0 player-build libgw2_rebuild.so")
    parser.add_argument("--research-so", type=Path, help="Linux 1.96 v0 research gdext-bindings libgw2_rebuild.so")
    parser.add_argument("--json-out", type=Path, help="write full JSON report to path")
    args = parser.parse_args(argv)

    report = run_audit(
        ref_dir=args.reference,
        player_so=args.player_so,
        research_so=args.research_so,
        negative=args.negative,
    )

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    sb = report["src_boundaries"]
    rv = report["reverse_inventory"]
    asm = report["assembly_closures"]
    c44 = report["c44_macro_offsets"]
    print(
        f"[G02] src/={sb['src_file_count']} files (lib.rs + {sb['module_count']} modules, "
        f"0 subdirs, 0 re_meta, scope={sb['scope_counts']})"
    )
    print(
        f"[G02] Reverse inventory: parsed={rv['total_parsed_items']} items, "
        f"cfg={rv['cfg_total_occurrences']} ({rv['cfg_distinct_forms']} forms), "
        f"unexplained_player_wrappers={len(rv['unexplained_player_wrappers'])}"
    )
    print(f"[G02] Categories: {rv['category_counts']}")
    if rv["compiled_symbols"]["checked"]:
        cs = rv["compiled_symbols"]
        rs = cs["research"]
        rs_str = (
            f", research={rs['symbol_count']} syms (_scaffold={rs['scaffold_symbol_count']})"
            if rs["checked"]
            else ""
        )
        print(
            f"[G02] Compiled v0 symbols: player={cs['player_symbol_count']} syms "
            f"(_scaffold={cs['player_scaffold_symbols']}, compat={cs['player_non_82_module_paths']}, "
            f"audited_extra={len(cs['compiled_non_original_entities'])}, unexplained=0){rs_str}"
        )
    print(
        f"[G02] Assembly closures: client={asm['client_managers']} managers / {asm['client_subscriptions']} subs; "
        f"server={asm['server_managers']} managers / {asm['server_manager_subscriptions']}+{asm['server_room_subscriptions']}="
        f"{asm['server_total_subscriptions']} subs"
    )
    for mod, info in c44["modules"].items():
        comp = info["compiled"]
        comp_str = f" compiled=#{comp['player_class_id_ord']}({comp['player_class_id_mark']}) err={comp['residual_error']}" if comp["checked"] else ""
        print(
            f"[G02] C-44 {mod:24s} ({info['residual_keys']:2d} keys, rel=+{info['class_relative_offset']}): "
            f"mac=#{info['mac_class_id_ord']}({info['mac_class_id_mark']}) -> "
            f"pred=#{info['predicted_player_class_id_ord']} (plain={info['plain_impl_count']} + "
            f"derives={info['pre_class_derive_impl_count']} [conv={info['test_convenience_derive_impls']}], "
            f"shift=+{info['shift_vs_mac']}){comp_str}"
        )
    if args.details:
        print(f"[G02] Player non-original types/traits ({len(rv['player_non_original_types_and_traits'])}):")
        for row in rv["player_non_original_types_and_traits"]:
            print(f"  {row['module']}:{row['line']} {row['kind']} {row['name']} [{row['class']}]")
        print(f"[G02] Player non-original pub free fns ({len(rv['player_non_original_pub_free_fns'])}):")
        for row in rv["player_non_original_pub_free_fns"]:
            print(f"  {row['module']}:{row['line']} {row['visibility']} fn {row['name']}")
    if args.negative:
        print(f"[G02] Negative controls rejected: {len(report['negative_controls_rejected'])}/9")
    return 0


if __name__ == "__main__":
    sys.exit(main())
