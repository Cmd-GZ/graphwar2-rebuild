#!/usr/bin/env python3
"""Migrate and verify all reverse-engineering source comments from the pinned
pre-split `master` baseline commit into `re/annotations/`.

Preserves 100% of original addresses, instruction traces, constant bit patterns,
behavioral derivations, and evidence grades from commit
`670cee9fdfe4eacc649052221342cfc9e31d899f` (all non-scaffold `src/*.rs` plus
promoted/archived `src/_scaffold/` files whose comments were later stripped),
organized per module under `re/annotations/`.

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
PAGE_LIMIT = 100 * 1024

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

# Baseline src/_scaffold/ files whose reverse-engineering comments were later
# stripped (e.g. promoted into src/ or trimmed in re/scaffold/) and must also
# be preserved verbatim in re/annotations/.
PRESERVED_SCAFFOLD_FILES = (
    "src/_scaffold/server_broker_request_connection.rs",
    "src/_scaffold/gdext_mod.rs",
)

LEGACY_MAP = {
    "src/events.rs": "re/scaffold/events.rs (legacy scaffold moved out of src/)",
    "src/game.rs": "re/scaffold/offline_match.rs (legacy scaffold moved out of src/)",
    "src/plane.rs": "re/scaffold/plane.rs (legacy scaffold moved out of src/)",
    "src/server.rs": "re/scaffold/server.rs (legacy scaffold moved out of src/)",
    "src/graphwar_shot_calculator/settle.rs": "re/scaffold/shot_settle.rs (legacy scaffold moved out of src/)",
    "src/math_function/to_text.rs": "src/math_function.rs (merged back into flat module)",
    "src/_scaffold/server_broker_request_connection.rs": (
        "src/server_broker_request_connection.rs "
        "(promoted from src/_scaffold/; re-exported by re/scaffold/server_broker_request_connection.rs)"
    ),
    "src/_scaffold/gdext_mod.rs": "re/scaffold/gdext_mod.rs (baseline scaffold archive)",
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
    preserved_scaffold = set(PRESERVED_SCAFFOLD_FILES)
    found = [
        f for f in out
        if f.endswith(".rs") and (not f.startswith("src/_scaffold/") or f in preserved_scaffold)
    ]
    missing_scaffold = sorted(preserved_scaffold - set(found))
    if missing_scaffold:
        raise SystemExit(
            f"FAIL: preserved scaffold file(s) missing at {BASELINE_COMMIT}: {missing_scaffold}"
        )
    return sorted(found)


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


def lex_rust_comments(text: str):
    """Lex Rust source accurately for line/block comments, strings (including
    multi-line and raw strings), char literals vs lifetimes, and nested block
    comments.

    Returns (code_lines, display_lines, full_line_comments, block_comments, inline_comments):
      - code_lines: list[str], 0-based per-line code with comments & string/char
        bodies stripped so brace depth counting stays accurate.
      - display_lines: list[str], 0-based per-line code with only comments
        stripped (keeping string/char literals intact for item headings).
      - full_line_comments: dict[int, tuple[bool, str]] mapping 0-based line ->
        (is_mod_doc, stripped_comment_text).
      - block_comments: dict[int, tuple[int, list[str]]] mapping 0-based start
        line -> (end_line_incl, lines) for full-line block comments.
      - inline_comments: dict[int, tuple[str, list[str]]] mapping 0-based line ->
        (code_part, comment_lines) for inline trailing // or inline /* ... */.
    """
    raw_lines = text.splitlines()
    n_lines = len(raw_lines)
    code_bufs = [[] for _ in range(max(n_lines, 1))]
    display_bufs = [[] for _ in range(max(n_lines, 1))]
    full_line_comments: dict[int, tuple[bool, str]] = {}
    block_comments: dict[int, tuple[int, list[str]]] = {}
    inline_comments: dict[int, tuple[str, list[str]]] = {}

    n = len(text)
    i = 0
    line = 0
    line_start = 0

    def ensure_line(idx: int):
        while len(code_bufs) <= idx:
            code_bufs.append([])
            display_bufs.append([])

    def is_only_ws_before(pos: int) -> bool:
        return text[line_start:pos].strip() == ""

    def record_inline(ln_idx: int, code_part: str, c_lines: list[str]):
        if ln_idx in inline_comments:
            prev_code, prev_lines = inline_comments[ln_idx]
            inline_comments[ln_idx] = (prev_code, prev_lines + c_lines)
        else:
            inline_comments[ln_idx] = (code_part, list(c_lines))

    while i < n:
        ch = text[i]

        if ch == "\n":
            line += 1
            i += 1
            line_start = i
            ensure_line(line)
            continue

        # Line comment //
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            start_pos = i
            end = text.find("\n", i)
            if end == -1:
                end = n
            comment_text = text[start_pos:end].rstrip("\r").rstrip()
            if is_only_ws_before(start_pos):
                full_line_comments[line] = (comment_text.startswith("//!"), comment_text)
            else:
                code_part = text[line_start:start_pos].strip()
                if code_part:
                    record_inline(line, code_part, [comment_text])
            i = end
            continue

        # Block comment /* ... */ (supports Rust nesting)
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            start_pos = i
            start_line = line
            full_line = is_only_ws_before(start_pos)
            depth = 1
            i += 2
            while i < n and depth > 0:
                if text[i] == "\n":
                    line += 1
                    i += 1
                    line_start = i
                    ensure_line(line)
                elif text[i] == "/" and i + 1 < n and text[i + 1] == "*":
                    depth += 1
                    i += 2
                elif text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    depth -= 1
                    i += 2
                else:
                    i += 1
            comment_lines = [ln.rstrip() for ln in text[start_pos:i].splitlines()]
            if comment_lines:
                comment_lines[0] = comment_lines[0].lstrip()
            if full_line:
                block_comments[start_line] = (line, comment_lines)
            else:
                code_part = text[line_start:start_pos].strip() if start_line == line else raw_lines[start_line].strip()
                if code_part and comment_lines:
                    record_inline(start_line, code_part, comment_lines)
            continue

        # Raw strings: r"...", r#"..."#, br#"..."#, cr#"..."#
        raw_match = False
        if ch in ("r", "b", "c"):
            j = i
            if ch in ("b", "c") and j + 1 < n and text[j + 1] == "r":
                j += 1
            if text[j] == "r":
                prev_ok = (i == 0) or not (text[i - 1].isalnum() or text[i - 1] == "_")
                if prev_ok:
                    k = j + 1
                    hashes = 0
                    while k < n and text[k] == "#":
                        hashes += 1
                        k += 1
                    if k < n and text[k] == '"':
                        raw_match = True
                        code_bufs[line].append('""')
                        display_bufs[line].append(text[i:k + 1])
                        i = k + 1
                        closer = '"' + ("#" * hashes)
                        while i < n:
                            if text.startswith(closer, i):
                                display_bufs[line].append(closer)
                                i += len(closer)
                                break
                            if text[i] == "\n":
                                line += 1
                                i += 1
                                line_start = i
                                ensure_line(line)
                            else:
                                if text[i] != "\r":
                                    display_bufs[line].append(text[i])
                                i += 1
        if raw_match:
            continue

        # Normal string literal "..." (also covers b"..." / c"...")
        if ch == '"':
            code_bufs[line].append('""')
            display_bufs[line].append('"')
            i += 1
            while i < n:
                c = text[i]
                if c == "\\":
                    display_bufs[line].append("\\")
                    if i + 1 < n and text[i + 1] == "\n":
                        line += 1
                        line_start = i + 2
                        ensure_line(line)
                    elif i + 1 < n and text[i + 1] != "\r":
                        display_bufs[line].append(text[i + 1])
                    i += 2
                    continue
                if c == '"':
                    display_bufs[line].append('"')
                    i += 1
                    break
                if c == "\n":
                    line += 1
                    i += 1
                    line_start = i
                    ensure_line(line)
                else:
                    if c != "\r":
                        display_bufs[line].append(c)
                    i += 1
            continue

        # Char / byte-char literal vs lifetime
        if ch == "'":
            if i + 1 < n and text[i + 1] == "\\":
                j = i + 2
                while j < n and text[j] != "'" and text[j] != "\n":
                    j += 1
                if j < n and text[j] == "'":
                    code_bufs[line].append("''")
                    display_bufs[line].append(text[i:j + 1])
                    i = j + 1
                    continue
            elif i + 2 < n and text[i + 2] == "'" and text[i + 1] != "\n":
                code_bufs[line].append("''")
                display_bufs[line].append(text[i:i + 3])
                i += 3
                continue
            code_bufs[line].append(ch)
            display_bufs[line].append(ch)
            i += 1
            continue

        if ch != "\r":
            code_bufs[line].append(ch)
            display_bufs[line].append(ch)
        i += 1

    code_lines = ["".join(code_bufs[idx]) for idx in range(n_lines)]
    display_lines = ["".join(display_bufs[idx]) for idx in range(n_lines)]
    return code_lines, display_lines, full_line_comments, block_comments, inline_comments


def extract_comment_blocks(text: str):
    """Extract all comment blocks (module docs, item docs, standalone & inline comments)
    preserving exact line numbers and enclosing/following Rust item context.
    """
    lines = text.splitlines()
    n = len(lines)
    code_lines, display_lines, full_line_comments, block_comments, inline_comments = lex_rust_comments(text)

    # First pass: track enclosing impl/mod/fn header by brace depth for inline comments
    scope_stack = []  # list of (brace_depth, label)
    line_scope = [""] * n
    depth = 0
    pending_item = None

    for i in range(n):
        line_scope[i] = " > ".join(lbl for _, lbl in scope_stack) if scope_stack else "<file>"
        code = code_lines[i]
        if not code.strip():
            continue
        m = ITEM_RE.match(display_lines[i])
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
        # Full-line // comment
        if i in full_line_comments:
            is_mod, _ = full_line_comments[i]
            start = i
            buf = []
            while i in full_line_comments and full_line_comments[i][0] == is_mod:
                buf.append(full_line_comments[i][1])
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
                    m = ITEM_RE.match(display_lines[j])
                    if m:
                        sig = f"{m.group(1)} {m.group(2).strip()}".split("{", 1)[0].strip().rstrip(";").strip()
                        target = sig[:90] + ("..." if len(sig) > 90 else "")
                blocks.append((start + 1, i, line_scope[start], target, buf))
            continue

        # Block /* ... */ comment
        if i in block_comments:
            end_line, buf = block_comments[i]
            blocks.append((i + 1, end_line + 1, line_scope[i], "", buf))
            i = end_line + 1
            continue

        # Inline trailing // or /* ... */ comment on a code line
        if i in inline_comments:
            code_part, comment_buf = inline_comments[i]
            blocks.append((i + 1, i + 1, line_scope[i], f"inline: `{code_part[:72]}`", comment_buf))
        i += 1

    return module_docs, blocks, full_line_comments, block_comments, inline_comments


def render_module_md(rel: str, sha: str, text: str):
    module_docs, blocks, full_line_comments, block_comments, _inline = extract_comment_blocks(text)
    full_comment_lines = [txt for _, txt in full_line_comments.values()]
    for _end, buf in block_comments.values():
        full_comment_lines.extend(buf)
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


def module_pages(fname: str, markdown: str, limit: int = PAGE_LIMIT) -> dict[str, str]:
    """Keep the original entry URL and split only between complete comment blocks."""
    if len(markdown.encode()) <= limit:
        return {fname: markdown}

    chunks = re.split(r"(?<=\n```\n\n)(?=## |### `L)", markdown)
    stem = pathlib.Path(fname).stem
    pages = {}
    name = fname
    body = ""
    for index, chunk in enumerate(chunks):
        next_name = f"{stem}.part{len(pages) + 2}.md"
        footer = f"[Continue]({next_name})\n"
        suffix = footer if index + 1 < len(chunks) else ""
        if len((body + chunk + suffix).encode()) > limit:
            if not body:
                raise ValueError(f"{fname}: comment block exceeds {limit} bytes")
            pages[name] = body + footer
            name = next_name
            body = f"# [{stem}]({fname}) · Part {len(pages) + 1}\n\n"
        body += chunk
    pages[name] = body
    if any(len(page.encode()) > limit for page in pages.values()):
        raise ValueError(f"{fname}: comment block exceeds {limit} bytes")
    return pages


def render_index(sha: str, rows: list) -> str:
    total_c = sum(r[3] for r in rows)
    total_e = sum(r[4] for r in rows)
    scaffold_n = sum(1 for r in rows if r[0].startswith("src/_scaffold/"))
    non_scaffold_n = len(rows) - scaffold_n
    out = [
        "# Reverse-Engineering Source Annotations (Migrated from `master`)",
        "",
        (
            f"This directory preserves 100% of the reverse-engineering comments (addresses, instructions, "
            f"constant bit patterns, behavioral derivations, and evidence grades) from `master @ {sha}` "
            f"across all **{len(rows)}** preserved baseline `src/*.rs` files ({non_scaffold_n} non-scaffold "
            f"+ {scaffold_n} promoted/archived scaffold; **{total_c}** full-line comments, including "
            f"**{total_e}** evidence-bearing lines)."
        ),
        "",
        "Generated and verified by `re/tools/extract_annotations.py` (`--write` / `--check`).",
        "",
        "| Module (`master`) | Current Location | Full Comments | Evidence Lines | Annotation File |",
        "|---|---|---:|---:|---|",
    ]
    for rel, current, names, cl, el in rows:
        links = " · ".join(f"[`{name}`]({name})" for name in names)
        out.append(f"| `{rel}` | `{current}` | {cl} | {el} | {links} |")
    out.append("")
    return "\n".join(out)


def verify_preservation(rel: str, master_text: str, md_text: str) -> list[tuple[int, str]]:
    """Verify every lexed comment line (full-line, block, and inline) from baseline appears verbatim in md_text."""
    md_lines = set(ln.strip() for ln in md_text.splitlines())
    _code, _disp, full_line_comments, block_comments, inline_comments = lex_rust_comments(master_text)
    missing = []
    for idx, (_is_mod, txt) in sorted(full_line_comments.items()):
        s = txt.strip()
        if len(s) > 2 and s not in md_lines:
            missing.append((idx + 1, s))
    for idx, (_end, buf) in sorted(block_comments.items()):
        for off, ln in enumerate(buf):
            s = ln.strip()
            if len(s) > 2 and s not in md_lines:
                missing.append((idx + 1 + off, s))
    for idx, (_code_part, buf) in sorted(inline_comments.items()):
        for off, ln in enumerate(buf):
            s = ln.strip()
            if len(s) > 2 and s not in md_lines:
                missing.append((idx + 1 + off, s))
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
        pages = module_pages(fname, md)
        miss = verify_preservation(rel, text, "".join(pages.values()))
        if miss:
            total_missing += len(miss)
            print(f"ERROR: {rel} missing {len(miss)} comment lines (e.g. L{miss[0][0]}: {miss[0][1][:80]})", file=sys.stderr)
        if expected_files.keys() & pages.keys():
            raise ValueError(f"duplicate annotation path for {rel}")
        expected_files.update(pages)
        rows.append((rel, LEGACY_MAP.get(rel, rel), list(pages), cl, el))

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
