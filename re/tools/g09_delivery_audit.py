#!/usr/bin/env python3
"""G09 delivery hygiene & public-package leak scanner (-O safe).

Verifies both `git archive HEAD` (full repository) and a clean `player` export
(`clean_player.export_player`, zero `re/`) contain:
- 0 original binaries (ELF, PE, Mach-O, Godot PCK, ZIP/APK/IPA, native libs/objects, NUL binaries),
- 0 paid/copyrighted assets (.ctex, .ogg, .mp3, .wav, .ttf, .otf, .woff*, .png, .jpg, .webp, .svg, etc.),
- 0 player saves, private logs, or credentials/tokens,
- 0 local absolute home paths in the clean player export (and zero new ones in the full repo),
- 0 temporary-work-dir references in clean source/scenes/docs (reporting legacy helper scripts explicitly),
- plus positive and synthetic negative tamper controls.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import io
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
RE_DIR = HERE.parent
REPO_ROOT = RE_DIR.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import clean_player

# Build leak tokens without embedding raw forbidden substrings in source.
AGENT_WORK_RE = re.compile(rb"\.agent-" + rb"work", re.IGNORECASE)
LOCAL_HOME_BARE_RE = re.compile(rb"/home/" + rb"CG\b")
LOCAL_HOME_RE = re.compile(rb"/home/(?!lucas\b|user\b|runner\b|ci\b)[A-Za-z0-9_.-]+/")
MAC_HOME_RE = re.compile(rb"/Users/(?!runner\b)[A-Za-z0-9_.-]+/")
WIN_HOME_RE = re.compile(rb"[A-Za-z]:[/\\]Users[/\\](?!runner\b|runneradmin\b)[A-Za-z0-9_.-]+[/\\]")

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[bytes]], ...] = (
    ("pem_private_key", re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("github_token", re.compile(rb"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("aws_access_key", re.compile(rb"\bAKIA[0-9A-Z]{16}\b")),
)

BINARY_EXTS: frozenset[str] = frozenset({
    ".so", ".dll", ".dylib", ".pck", ".ipa", ".apk", ".apks", ".aab",
    ".exe", ".o", ".a", ".obj", ".lib", ".wasm", ".bin", ".pkl", ".gdc",
})

ASSET_EXTS: frozenset[str] = frozenset({
    ".ctex", ".ogg", ".mp3", ".wav", ".flac", ".m4a",
    ".ttf", ".otf", ".woff", ".woff2",
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".ico", ".svg",
    ".mp4", ".webm", ".ogv",
})

# Exact verified whitelist of allowed asset-extension files in HEAD / player export (currently empty).
ALLOWED_ASSET_WHITELIST: frozenset[str] = frozenset()

PLAYER_DATA_BASENAMES: frozenset[str] = frozenset({
    "campaign.save",
    "player.config",
    "local_ip.config",
    "crash_log.txt",
    ".env",
})
PLAYER_DATA_EXTS: frozenset[str] = frozenset({".save", ".log"})

# Historical baseline of local-home-path mentions confined strictly to legacy re/ research notes/scripts.
# Any new file outside this frozen set fails immediately; --strict-legacy fails on these too.
LEGACY_RE_HOME_FILES: frozenset[str] = frozenset({
    "re/fixtures/client_handler_anchors.tsv",
    "re/fixtures/denom_outside_plan.txt",
    "re/fixtures/event_serde_body_plan.txt",
    "re/fixtures/f3_boundary_plan.txt",
    "re/fixtures/f3_heavy_anchors.tsv",
    "re/fixtures/f3_rest_anchors.tsv",
    "re/fixtures/frame_rest_targets.txt",
    "re/fixtures/game_client_anchors.tsv",
    "re/fixtures/gap_rootnode_button_plan.txt",
    "re/fixtures/global_triage_plan.txt",
    "re/fixtures/gsm_type_plan.txt",
    "re/fixtures/pending_fire_plan.txt",
    "re/fixtures/play_screen_final_targets.txt",
    "re/fixtures/pr1_evidence_absorb_plan.txt",
    "re/fixtures/protocol_recount_plan.txt",
    "re/fixtures/replay_layout_dump.tsv",
    "re/fixtures/setup_control_anchors.tsv",
    "re/fixtures/struct_audit_plan3.txt",
    "re/fixtures/struct_audit_plan4.txt",
    "re/fixtures/tag37_rescan88.tsv",
    "re/fixtures/tag_counts83.tsv",
    "re/fixtures/tag_counts91.tsv",
    "re/fixtures/tag_sites83.tsv",
    "re/fixtures/tag_sites91.tsv",
    "re/fixtures/view_layer_ledger.tsv",
    "re/fixtures/view_unblock_plan.tsv",
    "re/tools/coverage_matrix.py",
    "re/tools/evidence_swap75.py",
    "re/tools/frida_cadence.py",
    "re/tools/frida_replay_clock.py",
})

# Clean-player files that legitimately mention the gitignored temp-work dir (XDG defaults / gitignore).
# Strictly zero allowed in src/, compat/, build_support/, client/scenes/, client/src/, README.md, client/README.md.
PLAYER_SCRATCH_HELPER_FILES: frozenset[str] = frozenset({
    ".gitignore",
    "client/run.sh",
    "client/tools/media_capture_check.sh",
    "client/tools/shots.sh",
    "client/tools/startup_capture.sh",
})

# Formal repo docs and source trees that must NEVER contain temp-work-dir references.
NO_SCRATCH_PATH_PREFIXES: tuple[str, ...] = (
    "src/",
    "compat/",
    "build_support/",
    "client/scenes/",
    "client/src/",
    "re/docs/guide/",
)
NO_SCRATCH_EXACT_FILES: frozenset[str] = frozenset({
    "README.md",
    "client/README.md",
    "re/docs/ACCEPTANCE.md",
    "re/docs/CONFLICTS.md",
})


def req(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def detect_binary_magic(data: bytes) -> str | None:
    if data.startswith(b"\x7fELF"):
        return "ELF"
    if data.startswith(b"GDPC"):
        return "GDPC_PCK"
    if data.startswith((b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe")):
        return "Mach-O"
    if data.startswith(b"\xca\xfe\xba\xbe") and len(data) >= 8:
        return "Mach-O_fat_or_Java"
    if data.startswith(b"PK\x03\x04"):
        return "ZIP_archive"
    if data.startswith(b"MZ") and len(data) >= 64:
        pe_off = int.from_bytes(data[60:64], "little")
        if 64 <= pe_off <= len(data) - 4 and data[pe_off : pe_off + 4] == b"PE\x00\x00":
            return "PE_COFF"
    if b"\x00" in data:
        return "NUL_binary"
    return None


@dataclass
class ScanReport:
    label: str
    file_count: int = 0
    symlink_count: int = 0
    binary_hits: list[tuple[str, str]] = field(default_factory=list)
    asset_hits: list[tuple[str, str]] = field(default_factory=list)
    player_data_hits: list[str] = field(default_factory=list)
    secret_hits: list[tuple[str, str]] = field(default_factory=list)
    re_dir_hits: list[str] = field(default_factory=list)
    home_path_hits: list[tuple[str, str]] = field(default_factory=list)
    scratch_path_hits: list[str] = field(default_factory=list)
    bad_symlinks: list[tuple[str, str, str]] = field(default_factory=list)


def _check_symlink_target(link_path: str, target: str) -> str | None:
    if target.startswith("/") or re.match(r"^[A-Za-z]:[/\\]", target):
        return "absolute_target"
    if ".reference" in target or AGENT_WORK_RE.search(target.encode("utf-8", "replace")):
        return "forbidden_target"
    # Resolve relative to link_path's parent inside virtual root; reject escaping root.
    parts = list(Path(link_path).parent.parts)
    for seg in Path(target).parts:
        if seg in ("", "."):
            continue
        if seg == "..":
            if not parts:
                return "escapes_root"
            parts.pop()
        else:
            parts.append(seg)
    resolved = "/".join(parts)
    if resolved == "re" or resolved.startswith("re/"):
        return "targets_re_dir"
    return None


def scan_entries(
    label: str,
    entries: list[tuple[str, bytes]],
    symlinks: list[tuple[str, str]] | None = None,
) -> ScanReport:
    rep = ScanReport(
        label=label,
        file_count=len(entries),
        symlink_count=len(symlinks) if symlinks else 0,
    )
    for rel, target in symlinks or ():
        norm = rel.removeprefix("./").lstrip("/")
        if norm == "re" or norm.startswith("re/"):
            rep.re_dir_hits.append(norm)
        reason = _check_symlink_target(norm, target)
        if reason is not None:
            rep.bad_symlinks.append((norm, target, reason))

    for rel, data in entries:
        norm = rel.removeprefix("./").lstrip("/")
        low = norm.lower()
        base = low.rsplit("/", 1)[-1]
        ext = Path(low).suffix

        if norm == "re" or norm.startswith("re/"):
            rep.re_dir_hits.append(norm)

        if ext in BINARY_EXTS:
            rep.binary_hits.append((norm, f"ext:{ext}"))
        else:
            magic = detect_binary_magic(data)
            if magic is not None:
                rep.binary_hits.append((norm, f"magic:{magic}"))

        if ext in ASSET_EXTS and norm not in ALLOWED_ASSET_WHITELIST:
            rep.asset_hits.append((norm, ext))

        if base in PLAYER_DATA_BASENAMES or ext in PLAYER_DATA_EXTS:
            rep.player_data_hits.append(norm)

        for secret_kind, rx in SECRET_PATTERNS:
            if rx.search(data):
                rep.secret_hits.append((norm, secret_kind))

        for home_kind, rx in (
            ("local_home_bare", LOCAL_HOME_BARE_RE),
            ("linux_home", LOCAL_HOME_RE),
            ("mac_home", MAC_HOME_RE),
            ("win_home", WIN_HOME_RE),
        ):
            if rx.search(data):
                rep.home_path_hits.append((norm, home_kind))

        if AGENT_WORK_RE.search(data):
            rep.scratch_path_hits.append(norm)

    return rep


def load_git_archive_entries(
    repo_root: Path, commit: str = "HEAD"
) -> tuple[list[tuple[str, bytes]], list[tuple[str, str]]]:
    blob = subprocess.check_output(
        ["git", "-C", str(repo_root), "archive", "--format=tar", commit],
    )
    entries: list[tuple[str, bytes]] = []
    symlinks: list[tuple[str, str]] = []
    with tarfile.open(fileobj=io.BytesIO(blob)) as tf:
        for member in tf.getmembers():
            if member.issym():
                symlinks.append((member.name, member.linkname))
                continue
            if not member.isfile():
                continue
            fh = tf.extractfile(member)
            req(fh is not None, f"failed to extract {member.name}")
            entries.append((member.name, fh.read()))
    return entries, symlinks


def load_clean_player_entries(
    commit: str | None = None,
) -> tuple[str, list[tuple[str, bytes]], list[tuple[str, str]]]:
    with tempfile.TemporaryDirectory(prefix="gw2-g09-player-") as td:
        dest = Path(td) / "player"
        resolved_commit = clean_player.export_player(dest, commit=commit)
        entries: list[tuple[str, bytes]] = []
        symlinks: list[tuple[str, str]] = []
        for path in sorted(dest.rglob("*")):
            rel = path.relative_to(dest).as_posix()
            if path.is_symlink():
                symlinks.append((rel, str(path.readlink())))
            elif path.is_file():
                entries.append((rel, path.read_bytes()))
        return resolved_commit, entries, symlinks


def verify_scan(
    report: ScanReport,
    *,
    is_clean_player: bool,
    strict_legacy: bool = False,
) -> dict[str, int]:
    req(report.file_count > 0, f"{report.label}: empty archive")
    req(not report.binary_hits, f"{report.label}: binary leak(s) detected: {report.binary_hits[:5]}")
    req(not report.asset_hits, f"{report.label}: paid/copyrighted asset leak(s) detected: {report.asset_hits[:5]}")
    req(not report.player_data_hits, f"{report.label}: player data/log leak(s) detected: {report.player_data_hits[:5]}")
    req(not report.secret_hits, f"{report.label}: credential/secret leak(s) detected: {report.secret_hits[:5]}")
    bad_syms = [
        s for s in report.bad_symlinks
        if is_clean_player or s[2] != "targets_re_dir"
    ]
    req(not bad_syms, f"{report.label}: unsafe symlink(s) detected: {bad_syms[:5]}")

    if is_clean_player:
        req(not report.re_dir_hits, f"{report.label}: re/ leaked into clean player export: {report.re_dir_hits[:5]}")
        req(not report.home_path_hits, f"{report.label}: absolute home path leaked into clean player export: {report.home_path_hits[:5]}")
        disallowed_scratch = [
            p for p in report.scratch_path_hits
            if strict_legacy or p not in PLAYER_SCRATCH_HELPER_FILES
        ]
        req(
            not disallowed_scratch,
            f"{report.label}: forbidden temp-work path in clean player export: {disallowed_scratch[:5]}",
        )
        return {
            "files": report.file_count,
            "legacy_home_files": 0,
            "helper_scratch_files": len(report.scratch_path_hits),
        }

    # Full repository checks:
    disallowed_home = [
        (p, kind) for p, kind in report.home_path_hits
        if strict_legacy or p not in LEGACY_RE_HOME_FILES
    ]
    req(
        not disallowed_home,
        f"{report.label}: unexpected absolute home path(s): {disallowed_home[:5]}",
    )

    forbidden_scratch = [
        p for p in report.scratch_path_hits
        if p in NO_SCRATCH_EXACT_FILES or p.startswith(NO_SCRATCH_PATH_PREFIXES)
    ]
    req(
        not forbidden_scratch,
        f"{report.label}: forbidden temp-work path in formal source/docs: {forbidden_scratch[:5]}",
    )
    if strict_legacy:
        non_gitignore = [p for p in report.scratch_path_hits if p not in (".gitignore", "AGENTS.md")]
        req(
            not non_gitignore,
            f"{report.label}: legacy temp-work paths remain under --strict-legacy ({len(non_gitignore)} files)",
        )

    return {
        "files": report.file_count,
        "legacy_home_files": len({p for p, _ in report.home_path_hits}),
        "repo_scratch_files": len(report.scratch_path_hits),
    }


def run_negative_controls(
    repo_entries: list[tuple[str, bytes]],
    player_entries: list[tuple[str, bytes]],
    repo_symlinks: list[tuple[str, str]] | None = None,
    player_symlinks: list[tuple[str, str]] | None = None,
) -> int:
    def expect_fail(label: str, fn) -> None:
        try:
            fn()
        except ValueError:
            return
        raise RuntimeError(f"negative control {label} unexpectedly passed")

    # N1: Fake ELF header disguised as a text file
    n1 = [*player_entries, ("src/fake_text.txt", b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 56)]
    expect_fail("N1_fake_elf", lambda: verify_scan(scan_entries("n1", n1, player_symlinks), is_clean_player=True))

    # N2: Fake PE and Mach-O headers
    pe_blob = b"MZ" + b"\x00" * 58 + (64).to_bytes(4, "little") + b"PE\x00\x00" + b"\x00" * 16
    n2a = [*player_entries, ("compat/fake_pe.dat", pe_blob)]
    expect_fail("N2a_fake_pe", lambda: verify_scan(scan_entries("n2a", n2a, player_symlinks), is_clean_player=True))
    n2b = [*player_entries, ("compat/fake_macho.dat", b"\xcf\xfa\xed\xfe" + b"\x00" * 28)]
    expect_fail("N2b_fake_macho", lambda: verify_scan(scan_entries("n2b", n2b, player_symlinks), is_clean_player=True))

    # N3: Fake Godot .pck archive
    n3 = [*player_entries, ("client/Graphwar.pck", b"GDPC" + b"\x00" * 60)]
    expect_fail("N3_fake_pck", lambda: verify_scan(scan_entries("n3", n3, player_symlinks), is_clean_player=True))

    # N4: Fake paid/copyrighted assets (.ctex, .mp3, .svg)
    for tag, fname, blob in (
        ("N4a_fake_ctex", "client/assets/hero.ctex", b"GST2dummy"),
        ("N4b_fake_mp3", "client/sounds/sfx.mp3", b"ID3dummy"),
        ("N4c_fake_svg", "client/skins/target.svg", b"<svg></svg>"),
    ):
        entries = [*player_entries, (fname, blob)]
        expect_fail(tag, lambda e=entries, t=tag: verify_scan(scan_entries(t, e, player_symlinks), is_clean_player=True))

    # N5: Fake player save and fake private key credential
    n5a = [*player_entries, ("client/campaign.save", b"level_20")]
    expect_fail("N5a_fake_save", lambda: verify_scan(scan_entries("n5a", n5a, player_symlinks), is_clean_player=True))
    fake_pem = b"-----BEGIN " + b"RSA PRIVATE KEY-----\nMIIE\n"
    n5b = [*repo_entries, ("re/tools/leak_key.txt", fake_pem)]
    expect_fail("N5b_fake_privkey", lambda: verify_scan(scan_entries("n5b", n5b, repo_symlinks), is_clean_player=False))

    # N6: Fake local absolute home path (with and without trailing slash)
    home_leak = ("/home/" + "CG/Myprojects/graphwar2-rebuild").encode("ascii")
    home_bare = ("HOME=/home/" + "CG\n").encode("ascii")
    n6a = [*player_entries, ("src/leak_home.rs", b"// " + home_leak + b"\n")]
    expect_fail("N6a_player_home_leak", lambda: verify_scan(scan_entries("n6a", n6a, player_symlinks), is_clean_player=True))
    n6b = [*repo_entries, ("re/tools/new_home_leak.py", b"PATH = '" + home_leak + b"'\n")]
    expect_fail("N6b_repo_new_home_leak", lambda: verify_scan(scan_entries("n6b", n6b, repo_symlinks), is_clean_player=False))
    n6c = [*player_entries, ("src/leak_home_bare.rs", b"// " + home_bare)]
    expect_fail("N6c_player_home_bare", lambda: verify_scan(scan_entries("n6c", n6c, player_symlinks), is_clean_player=True))

    # N7: Fake temp-work-dir leak (including uppercase without trailing slash)
    aw_tok = (".agent-" + "work/").encode("ascii")
    aw_upper = (".AGENT-" + "WORK").encode("ascii")
    n7a = [*player_entries, ("src/leak_scratch.rs", b"// " + aw_tok + b"out.txt\n")]
    expect_fail("N7a_src_scratch_leak", lambda: verify_scan(scan_entries("n7a", n7a, player_symlinks), is_clean_player=True))
    n7b = [*repo_entries, ("re/docs/guide/01-test.md", b"See " + aw_tok + b"log.txt\n")]
    expect_fail("N7b_guide_scratch_leak", lambda: verify_scan(scan_entries("n7b", n7b, repo_symlinks), is_clean_player=False))
    n7c = [*player_entries, ("src/leak_scratch_upper.rs", b"// " + aw_upper + b"\n")]
    expect_fail("N7c_src_scratch_upper", lambda: verify_scan(scan_entries("n7c", n7c, player_symlinks), is_clean_player=True))

    # N8: Fake re/ file injected into clean player export
    n8 = [*player_entries, ("re/README.md", b"# leaked research tree\n")]
    expect_fail("N8_re_in_player", lambda: verify_scan(scan_entries("n8", n8, player_symlinks), is_clean_player=True))

    # N9: >4096-byte ASCII-padded NUL binary bypass attempt
    n9 = [*player_entries, ("src/padded.txt", b"A" * 5000 + b"\x00BINARY")]
    expect_fail("N9_padded_nul_binary", lambda: verify_scan(scan_entries("n9", n9, player_symlinks), is_clean_player=True))

    # N10: Escaped / absolute symlink in clean player export
    n10_syms = [*(player_symlinks or []), ("client/escape.gd", "../../etc/passwd")]
    expect_fail("N10_symlink_escape", lambda: verify_scan(scan_entries("n10", player_entries, n10_syms), is_clean_player=True))

    return 17


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", help="scan git archive HEAD and clean player export")
    parser.add_argument("--negative", action="store_true", help="run 17 synthetic negative tamper controls")
    parser.add_argument("--strict-legacy", action="store_true", help="also fail on legacy re/ home paths and helper scratch defaults")
    parser.add_argument("--commit", default="HEAD", help="git revision to scan (default HEAD)")
    args = parser.parse_args(argv)
    if not args.check and not args.negative:
        args.check = True

    full_commit = subprocess.check_output(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "--verify", f"{args.commit}^{{commit}}"],
        text=True,
    ).strip()
    repo_entries, repo_symlinks = load_git_archive_entries(REPO_ROOT, full_commit)
    exported_commit, player_entries, player_symlinks = load_clean_player_entries(commit=full_commit)
    req(exported_commit == full_commit, f"export commit mismatch: {exported_commit} != {full_commit}")

    repo_rep = scan_entries("git_archive_HEAD", repo_entries, repo_symlinks)
    player_rep = scan_entries("clean_player_export", player_entries, player_symlinks)
    repo_stats = verify_scan(repo_rep, is_clean_player=False, strict_legacy=args.strict_legacy)
    player_stats = verify_scan(player_rep, is_clean_player=True, strict_legacy=args.strict_legacy)

    print(
        f"PASS G09 repo archive ({full_commit[:8]}): {repo_stats['files']} files, {repo_rep.symlink_count} symlinks, "
        f"0 binaries, 0 paid assets, 0 player data/logs, 0 credentials, 0 unsafe symlinks, "
        f"0 new home-path leaks ({repo_stats['legacy_home_files']} legacy re/ files tracked), "
        f"0 formal-src/guide scratch leaks"
    )
    print(
        f"PASS G09 clean player export ({full_commit[:8]}): {player_stats['files']} files, {player_rep.symlink_count} symlinks, "
        f"0 re/, 0 binaries, 0 paid assets, 0 player data/logs, 0 credentials, 0 unsafe symlinks, "
        f"0 home-path leaks ({player_stats['helper_scratch_files']} helper/gitignore scratch defaults tracked)"
    )
    if args.negative:
        neg_n = run_negative_controls(repo_entries, player_entries, repo_symlinks, player_symlinks)
        print(f"PASS {neg_n} negative tamper controls rejected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
