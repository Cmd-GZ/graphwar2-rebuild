#!/usr/bin/env python3
"""Migrate and verify all reverse-engineering source comments from the pinned
pre-split `master` baseline commit into `re/annotations/`.

Preserves 100% of original addresses, instruction traces, constant bit patterns,
behavioral derivations, and evidence grades from commit
`670cee9fdfe4eacc649052221342cfc9e31d899f` (`src/*.rs`, excluding
`src/_scaffold/`), organized per module under `re/annotations/`.

The baseline commit SHA is pinned explicitly so `--check` remains reproducible
after `gemini` merges into `master` (never queries the movable `master` ref).

Usage:
  python3 re/tools/extract_annotations.py --write
  python3 re/tools/extract_annotations.py --check
"""

import argparse
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
OUT_DIR = ROOT / "annotations"

# Pinned immutable pre-split `master` baseline commit so `--check` does not
# depend on the movable `master` branch ref after `gemini` merges into `master`.
BASELINE_COMMIT = "670cee9fdfe4eacc649052221342cfc9e31d899f"
BASELINE_SHORT = BASELINE_COMMIT[:8]

EV_RE = re.compile(
    r"0x[0-9a-fA-F]{4,}|逐位|观测|推断|实测|反汇编|指令|位移|位型|偏移|\+0x[0-9a-fA-F]+"
    r"|rodata|symtab|Location|docs/\d|§\d|ARM64|x86|PE |ELF|Unicorn|Frida|godot"
    r"|f64::from_bits|f32::from_bits|bit|const|slot|槽|锚|证据|原版",
    re.I,
)

ITEM_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?"
    r"(?:unsafe\s+)?(?:async\s+)?(?:const\s+)?"
    r"(fn|struct|enum|trait|type|const|static|mod|impl)\b(.*)$"
)

LEGACY_MAP = {
    "src/events.rs": "re/scaffold/events.rs (legacy scaffold moved out of src/)",
    "src/game.rs": "re/scaffold/game.rs (legacy scaffold moved out of src/)",
    "src/plane.rs": "re/scaffold/plane.rs (legacy scaffold moved out of src/)",
    "src/server.rs": "re/scaffold/server.rs (legacy scaffold moved out of src/)",
    "src/settle.rs": "re/scaffold/settle.rs (legacy scaffold moved out of src/)",
    "src/math_function/to_text.rs": "src/math_function.rs (merged back into flat module)",
}


def baseline_short_sha() -> str:
    try:
        resolved = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--verify", f"{BASELINE_COMMIT}^{{commit}}"],
            text=True,
            stderr=subprocess.PIPE,
        ).strip()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(
            f"FAIL: pinned baseline commit {BASELINE_COMMIT} is not present in git history "
            f"(fetch full history, not a shallow clone): {exc.stderr.strip()}"
        ) from exc
    if resolved != BASELINE_COMMIT:
        raise SystemExit(
            f"FAIL: pinned baseline commit resolved to {resolved!r}, expected {BASELINE_COMMIT!r}"
        )
    return BASELINE_SHORT


def baseline_src_files() -> list[str]:
    out = subprocess.check_output(
        ["git", "-C", str(REPO_ROOT), "ls-tree", "-r", "--name-only", BASELINE_COMMIT, "--", "src/"],
        text=True,
    ).splitlines()
    return sorted(f for f in out if f.endswith(".rs") and not f.startswith("src/_scaffold/"))


def read_baseline_file(rel: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(REPO_ROOT), "show", f"{BASELINE_COMMIT}:{rel}"],
        text=True,
        errors="replace",
    )


def annotation_filename(rel: str) -> str:
    # src/foo.rs -> foo.md ; src/math_function/to_text.rs -> math_function_to_text.md
    inner = rel[len("src/"):]
    return inner[:-3].replace("/", "_") + ".md"


def extract_comment_blocks(text: str):
    """Extract all comment blocks (module docs, item docs, standalone & inline comments)
    preserving exact line numbers and enclosing/following Rust item context.
    """
    lines = text.splitlines()
    n = len(lines)

    # First pass: track enclosing impl/mod/fn header by brace depth for inline comments
    scope_stack = []  # list of (brace_depth, label)
    line_scope = [""] * n
    depth = 0
    pending_item = None
    in_block_comment = False

    for i, raw in enumerate(lines):
        line_scope[i] = " > ".join(lbl for _, lbl in scope_stack) if scope_stack else "<file>"
        s = raw.strip()
        if in_block_comment:
            if "*/" in s:
                in_block_comment = False
            continue
        if s.startswith("/*"):
            if "*/" not in s[2:]:
                in_block_comment = True
            continue
        if s.startswith("//"):
            continue
        # Strip inline // comment outside strings (simple heuristic)
        code = raw.split("//", 1)[0]
        m = ITEM_RE.match(code)
        if m:
            kw, rest = m.group(1), m.group(2).strip()
            sig = f"{kw} {rest}".split("{", 1)[0].strip().rstrip(";").strip()
            if len(sig) > 90:
                sig = sig[:87] + "..."
            pending_item = sig
        opens = code.count("{")
        closes = code.count("}")
        if opens > 0 and pending_item:
            scope_stack.append((depth, pending_item))
            pending_item = None
        depth += opens - closes
        while scope_stack and depth <= scope_stack[-1][0]:
            scope_stack.pop()
        if ";" in code and opens == 0:
            pending_item = None

    # Second pass: collect all comment blocks (contiguous //! or /// or // or /* ... */)
    # plus inline trailing comments on code lines!
    module_docs = []  # (start_ln, end_ln, [raw_lines])
    blocks = []       # (start_ln, end_ln, scope, target_item, [raw_lines])

    i = 0
    while i < n:
        raw = lines[i]
        s = raw.lstrip()
        # Full-line // comment
        if s.startswith("//"):
            is_mod = s.startswith("//!")
            start = i
            buf = []
            while i < n and lines[i].lstrip().startswith("//!") == is_mod and lines[i].lstrip().startswith("//"):
                buf.append(lines[i].lstrip())
                i += 1
            if is_mod:
                module_docs.append((start + 1, i, buf))
            else:
                # Peek ahead past #[...] attributes to see what item this comment attaches to
                j = i
                while j < n and (lines[j].strip().startswith("#[") or lines[j].strip() == ""):
                    j += 1
                target = ""
                if j < n:
                    m = ITEM_RE.match(lines[j].split("//", 1)[0])
                    if m:
                        sig = f"{m.group(1)} {m.group(2).strip()}".split("{", 1)[0].strip().rstrip(";").strip()
                        target = sig[:90] + ("..." if len(sig) > 90 else "")
                blocks.append((start + 1, i, line_scope[start], target, buf))
            continue

        # Block /* ... */ comment
        if s.startswith("/*"):
            start = i
            buf = [s]
            if "*/" not in s[2:]:
                i += 1
                while i < n:
                    buf.append(lines[i].rstrip())
                    if "*/" in lines[i]:
                        i += 1
                        break
                    i += 1
            else:
                i += 1
            blocks.append((start + 1, i, line_scope[start], "", buf))
            continue

        # Inline trailing // comment on a code line (avoid matching "http://" or "user://")
        # Find // not preceded by ':'
        idx = -1
        pos = 0
        in_str = False
        esc = False
        while pos < len(raw) - 1:
            ch = raw[pos]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "/" and raw[pos + 1] == "/":
                    idx = pos
                    break
            pos += 1
        if idx > 0:
            code_part = raw[:idx].strip()
            comment_part = raw[idx:].rstrip()
            if code_part:
                # Attach code context + comment verbatim
                blocks.append((i + 1, i + 1, line_scope[i], f"inline: `{code_part[:72]}`", [comment_part]))
        i += 1

    return module_docs, blocks


def render_module_md(rel: str, sha: str, text: str):
    module_docs, blocks = extract_comment_blocks(text)
    all_lines = text.splitlines()
    full_comment_lines = [ln for ln in all_lines if ln.lstrip().startswith(("//", "/*"))]
    ev_lines = [ln for ln in full_comment_lines if EV_RE.search(ln)]

    current_loc = LEGACY_MAP.get(rel, rel)
    out = []
    out.append(f"# Reverse-Engineering Annotations: `{rel}`")
    out.append("")
    out.append(f"- **Baseline source**: `master @ {sha}` (`{rel}`)")
    out.append(f"- **Current location**: `{current_loc}`")
    out.append(f"- **Migrated comment lines**: {len(full_comment_lines)} full-line comments ({len(ev_lines)} evidence-bearing lines)")
    out.append("")
    out.append("> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,")
    out.append("> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`")
    out.append("> can remain concise English source code without losing any analytical evidence.")
    out.append("")

    if module_docs:
        out.append("## Module Header Documentation")
        out.append("")
        for s_ln, e_ln, buf in module_docs:
            out.append(f"### `L{s_ln}–L{e_ln}`")
            out.append("")
            out.append("```rust")
            out.extend(buf)
            out.append("```")
            out.append("")

    if blocks:
        out.append("## Item & Inline Reverse-Engineering Comments")
        out.append("")
        for s_ln, e_ln, scope, target, buf in blocks:
            loc = f"L{s_ln}" if s_ln == e_ln else f"L{s_ln}–L{e_ln}"
            hdr = f"### `{loc}`"
            if target:
                hdr += f" — {target}"
            elif scope and scope != "<file>":
                hdr += f" — `{scope}`"
            out.append(hdr)
            if target and scope and scope != "<file>" and not target.startswith("inline:"):
                out.append(f"- Scope: `{scope}`")
            out.append("")
            out.append("```rust")
            out.extend(buf)
            out.append("```")
            out.append("")

    return "\n".join(out).rstrip() + "\n", len(full_comment_lines), len(ev_lines)


def render_index(sha: str, rows: list) -> str:
    total_c = sum(r[3] for r in rows)
    total_e = sum(r[4] for r in rows)
    out = [
        "# Reverse-Engineering Source Annotations (Migrated from `master`)",
        "",
        f"This directory preserves 100% of the reverse-engineering comments (addresses, instructions, constant bit patterns, behavioral derivations, and evidence grades) from `master @ {sha}` across all **{len(rows)}** non-scaffold `src/*.rs` files (**{total_c}** full-line comments, including **{total_e}** evidence-bearing lines).",
        "",
        "Generated and verified by `re/tools/extract_annotations.py` (`--write` / `--check`).",
        "",
        "| Module (`master`) | Current Location | Full Comments | Evidence Lines | Annotation File |",
        "|---|---|---:|---:|---|",
    ]
    for rel, current, fname, cl, el in rows:
        out.append(f"| `{rel}` | `{current}` | {cl} | {el} | [`{fname}`]({fname}) |")
    out.append("")
    return "\n".join(out)


def verify_preservation(rel: str, master_text: str, md_text: str) -> list[tuple[int, str]]:
    """Verify every non-empty full-line comment from master appears verbatim in md_text."""
    md_lines = set(ln.strip() for ln in md_text.splitlines())
    missing = []
    in_blk = False
    for i, raw in enumerate(master_text.splitlines(), 1):
        s = raw.strip()
        if in_blk:
            if len(s) > 2 and s not in md_lines:
                missing.append((i, s))
            if "*/" in s:
                in_blk = False
            continue
        if s.startswith("/*"):
            if len(s) > 2 and s not in md_lines:
                missing.append((i, s))
            if "*/" not in s[2:]:
                in_blk = True
            continue
        if s.startswith("//") and len(s) > 2:
            if s not in md_lines:
                missing.append((i, s))
    return missing


def main() -> int:
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = ap.parse_args()

    sha = baseline_short_sha()
    files = baseline_src_files()
    rows = []
    expected_files = {}
    total_missing = 0

    for rel in files:
        text = read_baseline_file(rel)
        fname = annotation_filename(rel)
        md, cl, el = render_module_md(rel, sha, text)
        miss = verify_preservation(rel, text, md)
        if miss:
            total_missing += len(miss)
            print(f"ERROR: {rel} missing {len(miss)} comment lines (e.g. L{miss[0][0]}: {miss[0][1][:80]})", file=sys.stderr)
        expected_files[fname] = md
        rows.append((rel, LEGACY_MAP.get(rel, rel), fname, cl, el))

    expected_files["README.md"] = render_index(sha, rows)

    if total_missing:
        return 1

    if args.write:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        for fname, content in expected_files.items():
            (OUT_DIR / fname).write_text(content, encoding="utf-8")
        # Remove stale files if any
        for existing in OUT_DIR.glob("*.md"):
            if existing.name not in expected_files:
                existing.unlink()
        print(f"Wrote {len(expected_files)} files to {OUT_DIR} ({len(rows)} modules, 0 missing comment lines)")
        return 0

    # --check mode
    if not OUT_DIR.is_dir():
        print(f"FAIL: {OUT_DIR} does not exist", file=sys.stderr)
        return 1
    diffs = []
    for fname, content in expected_files.items():
        p = OUT_DIR / fname
        if not p.exists() or p.read_text(encoding="utf-8") != content:
            diffs.append(fname)
    extras = [p.name for p in OUT_DIR.glob("*.md") if p.name not in expected_files]
    if diffs or extras:
        print(f"FAIL: drifted={diffs[:10]} extras={extras[:10]}", file=sys.stderr)
        return 1
    print(
        f"OK: re/annotations/ matches pinned baseline {BASELINE_COMMIT} "
        f"({len(rows)} modules, 0 missing comment lines)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
