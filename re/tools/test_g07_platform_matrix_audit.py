#!/usr/bin/env python3
"""Positive and negative tamper tests for G07 platform/feature/compat audit.

Python -O safe: uses unittest assertions only (zero bare assert statements).
"""

from __future__ import annotations

from pathlib import Path
import shutil
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import g07_platform_matrix_audit as g07  # noqa: E402


def _make_temp_repo(tmp: Path) -> tuple[Path, Path]:
    """Copy minimal src/, compat/, Cargo.toml, and TSV into a temporary workspace."""
    root = tmp / "repo"
    shutil.copytree(REPO_ROOT / "src", root / "src")
    shutil.copytree(REPO_ROOT / "compat", root / "compat")
    shutil.copy2(REPO_ROOT / "Cargo.toml", root / "Cargo.toml")
    tsv = root / "g07_platform_branches.tsv"
    shutil.copy2(g07.DEFAULT_TSV, tsv)
    return root, tsv


def _base_linux_pair() -> tuple[dict, dict, dict, dict]:
    plain = {
        "sha256": "a" * 64,
        "dt_needed": ["libm.so.6", "libgcc_s.so.1", "libc.so.6", "ld-linux-x86-64.so.2"],
        "defined_dyn_exports": ["__cxa_thread_atexit_impl", "gdext_rust_init"],
        "und_dyn_count": 90,
        "und_dyn_imports": ["log@GLIBC_2.2.5", "exp@GLIBC_2.2.5", "pow@GLIBC_2.2.5"],
        "has_wels_create": False,
        "has_mp4_write_nal": False,
        "has_desktop_ad_id": True,
        "has_android_ad_id": False,
    }
    video = {
        **plain,
        "sha256": "b" * 64,
        "dt_needed": ["libstdc++.so.6", "libm.so.6", "libgcc_s.so.1", "libc.so.6", "ld-linux-x86-64.so.2"],
        "und_dyn_count": 120,
        "has_wels_create": True,
        "has_mp4_write_nal": True,
    }
    plain_d = {"src_count": 82, "compat_count": 4, "compat_files": ["a", "b", "c", "d"], "re_count": 0, "has_video_writer": False}
    video_d = {"src_count": 83, "compat_count": 4, "compat_files": ["a", "b", "c", "d"], "re_count": 0, "has_video_writer": True}
    return plain, video, plain_d, video_d


def _base_android_trio() -> tuple[dict, dict, dict, dict, dict]:
    plain = {
        "sha256": "1" * 64,
        "dt_needed": ["libdl.so", "libm.so", "libc.so"],
        "und_dyn_count": 96,
        "und_dyn_imports": ["sin@LIBC", "log@LIBC"],
        "has_wels_create": False,
        "has_mp4_write_nal": False,
        "has_android_ad_id": True,
        "has_desktop_ad_id": False,
    }
    video29 = {
        **plain,
        "sha256": "2" * 64,
        "dt_needed": ["libc++_shared.so", "libdl.so", "libm.so", "libc.so"],
        "und_dyn_count": 127,
        "und_dyn_imports": ["sin@LIBC", "log@LIBC", "stderr@LIBC", "__sF@LIBC"],
        "has_wels_create": True,
        "has_mp4_write_nal": True,
    }
    video21 = {
        **video29,
        "sha256": "3" * 64,
        "und_dyn_count": 126,
        "und_dyn_imports": ["sin@LIBC", "log@LIBC", "__sF@LIBC"],
    }
    plain_d = {"src_count": 82, "compat_count": 1, "compat_files": ["compat/runtime/bot_workers.rs"], "re_count": 0, "has_video_writer": False}
    video_d = {"src_count": 83, "compat_count": 1, "compat_files": ["compat/runtime/bot_workers.rs"], "re_count": 0, "has_video_writer": True}
    return plain, video29, video21, plain_d, video_d


def _base_windows_pair() -> tuple[dict, dict, dict, dict]:
    plain_iat = {
        "kernel32.dll": ["CloseHandle", "LoadLibraryExA"],
        "crypt32.dll": ["CertOpenStore"],
        "secur32.dll": ["AcquireCredentialsHandleW"],
        "api-ms-win-crt-math-l1-1-0.dll": ["exp", "log", "tan"],
    }
    video_iat = {
        **plain_iat,
        "api-ms-win-crt-math-l1-1-0.dll": ["exp", "log", "log10", "tan"],
        "libc++.dll": ["_Znwy"],
    }
    plain = {
        "sha256": "c" * 64,
        "iat": plain_iat,
        "iat_dlls": {k: len(v) for k, v in plain_iat.items()},
        "has_wels_create": False,
        "has_mp4_write_nal": False,
        "has_desktop_ad_id": True,
        "has_android_ad_id": False,
    }
    video = {
        "sha256": "d" * 64,
        "iat": video_iat,
        "iat_dlls": {k: len(v) for k, v in video_iat.items()},
        "has_wels_create": True,
        "has_mp4_write_nal": True,
        "has_desktop_ad_id": True,
        "has_android_ad_id": False,
    }
    win_compat = ["compat/math/mod.rs", "compat/math/windows_math.rs", "compat/runtime/bot_workers.rs"]
    plain_d = {"src_count": 82, "compat_count": 3, "compat_files": win_compat, "re_count": 0, "has_video_writer": False}
    video_d = {"src_count": 83, "compat_count": 3, "compat_files": win_compat, "re_count": 0, "has_video_writer": True}
    return plain, video, plain_d, video_d


class TestG07SourceAndTamper(unittest.TestCase):
    def test_real_repo_passes(self) -> None:
        res = g07.check_source_registry(REPO_ROOT, g07.DEFAULT_TSV)
        self.assertEqual(res["src_rs_files"], 83)
        self.assertEqual(res["compat_files"], 5)
        self.assertEqual(res["registry_cfg_hits"], 67)
        self.assertEqual(res["tsv_total_rows"], 82)
        self.assertGreater(res["total_cfg_hits_scanned"], 1000)

    def test_comments_and_strings_are_not_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            target = root / "src/graphwar_version.rs"
            target.write_text(
                target.read_text(encoding="utf-8")
                + '\n// #[cfg(target_os = "freebsd")]\n'
                + '/* nested /* #[cfg(target_arch = "riscv64")] */ cfg!(windows) */\n'
                + 'const _DECOY: &str = "#[cfg(target_os = \\"solaris\\")] cfg!(target_os = \\"ios\\")";\n'
                + 'const _RAW: &str = r##"#[cfg(feature = "rogue")]"##;\n',
                encoding="utf-8",
            )
            res = g07.check_source_registry(root, tsv)
            self.assertEqual(res["registry_cfg_hits"], 67)

    def test_reject_undocumented_target_os_cfg(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            target = root / "src/graphwar_version.rs"
            target.write_text(
                target.read_text(encoding="utf-8")
                + '\n#[cfg(target_os = "freebsd")]\nfn rogue_os() {}\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "platform/compat cfg registry mismatch"):
                g07.check_source_registry(root, tsv)

    def test_reject_undocumented_cfg_macro(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            target = root / "src/graphwar_version.rs"
            target.write_text(
                target.read_text(encoding="utf-8")
                + '\nfn rogue_arch() -> bool { cfg!(target_arch = "aarch64") }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "platform/compat cfg registry mismatch"):
                g07.check_source_registry(root, tsv)

    def test_reject_undocumented_video_codecs_cfg(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            target = root / "src/graphwar_version.rs"
            target.write_text(
                target.read_text(encoding="utf-8")
                + '\n#[cfg(feature = "video-codecs")]\nfn rogue_video() {}\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "platform/compat cfg registry mismatch"):
                g07.check_source_registry(root, tsv)

    def test_reject_unrecognized_build_mode_cfg(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            target = root / "src/graphwar_version.rs"
            target.write_text(
                target.read_text(encoding="utf-8")
                + '\n#[cfg(feature = "undocumented-flag")]\nfn rogue_flag() {}\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "undocumented cfg predicate"):
                g07.check_source_registry(root, tsv)

    def test_reject_undocumented_compat_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            (root / "compat/runtime/sneaky_shim.rs").write_text("pub fn noop() {}\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "compat/ file mismatch"):
                g07.check_source_registry(root, tsv)

    def test_reject_missing_compat_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            (root / "compat/math/elf_math.rs").unlink()
            with self.assertRaisesRegex(ValueError, "compat/ file mismatch"):
                g07.check_source_registry(root, tsv)

    def test_reject_undocumented_cargo_target_dep(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            cargo = root / "Cargo.toml"
            cargo.write_text(
                cargo.read_text(encoding="utf-8")
                + "\n[target.'cfg(target_os = \"macos\")'.dependencies]\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Cargo.toml target deps mismatch"):
                g07.check_source_registry(root, tsv)

    def test_reject_missing_runtime_exception_anchor(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            crash = root / "src/graphwar_crash_reporter.rs"
            crash.write_text(
                crash.read_text(encoding="utf-8").replace("GW2_CRASH_REPORTS", "REMOVED_GUARD"),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "RT-01: missing runtime anchor"):
                g07.check_source_registry(root, tsv)

    def test_reject_tsv_bad_classification_and_grade(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            bad = tsv.read_text(encoding="utf-8").replace("\ttoolchain-compat-adapter\t", "\tbogus-class\t", 1)
            tsv.write_text(bad, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid classification"):
                g07.check_source_registry(root, tsv)

            bad_grade = g07.DEFAULT_TSV.read_text(encoding="utf-8").replace("\t逐位\n", "\t猜测\n", 1)
            tsv.write_text(bad_grade, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid evidence_grade"):
                g07.check_source_registry(root, tsv)

    def test_reject_tsv_dropped_row(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            lines = [ln for ln in tsv.read_text(encoding="utf-8").splitlines() if not ln.startswith("SRC-01\t")]
            tsv.write_text("\n".join(lines) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "platform/compat cfg registry mismatch"):
                g07.check_source_registry(root, tsv)

    def test_reject_duplicate_tsv_cfg_row(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            lines = tsv.read_text(encoding="utf-8").splitlines()
            src01 = next(ln for ln in lines if ln.startswith("SRC-01\t"))
            dup = "SRC-DUP\t" + src01.split("\t", 1)[1]
            tsv.write_text("\n".join(lines + [dup]) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate TSV cfg registry keys"):
                g07.check_source_registry(root, tsv)

    def test_reject_cargo_target_subtable_and_extra_crate_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            cargo = root / "Cargo.toml"
            orig = cargo.read_text(encoding="utf-8")
            cargo.write_text(
                orig + '\n[target.\'cfg(target_os = "macos")\'.dependencies.foo]\nversion = "1"\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Cargo.toml target deps mismatch"):
                g07.check_source_registry(root, tsv)

            cargo.write_text(
                orig + '\n[target.\'cfg(windows)\'.dependencies.sneaky]\nversion = "1"\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Cargo.toml target deps mismatch"):
                g07.check_source_registry(root, tsv)

    def test_reject_tsv_comment_scratch_dir_leak(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tsv = _make_temp_repo(Path(td))
            tsv.write_text(
                "# note: " + "." + "agent-work/leaked.log\n" + tsv.read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "forbidden scratch-dir reference"):
                g07.check_source_registry(root, tsv)


class TestG07SwapValidators(unittest.TestCase):
    def test_linux_swap_positive_and_negatives(self) -> None:
        plain, video, plain_d, video_d = _base_linux_pair()
        res = g07.verify_linux_swap(plain, video, plain_d, video_d)
        self.assertEqual(res["added_dt_needed"], ["libstdc++.so.6"])

        bad_plain = {**plain, "dt_needed": ["libstdc++.so.6", "libc.so.6"]}
        with self.assertRaisesRegex(ValueError, "libstdc"):
            g07.verify_linux_swap(bad_plain, video, plain_d, video_d)

        bad_video = {**video, "has_wels_create": False}
        with self.assertRaisesRegex(ValueError, "openh264/minimp4"):
            g07.verify_linux_swap(plain, bad_video, plain_d, video_d)

        bad_math = {**plain, "und_dyn_imports": ["log@GLIBC_2.29", "exp@GLIBC_2.2.5", "pow@GLIBC_2.2.5"]}
        with self.assertRaisesRegex(ValueError, "log@GLIBC_2.2.5"):
            g07.verify_linux_swap(bad_math, video, plain_d, video_d)

    def test_android_swap_positive_and_negatives(self) -> None:
        plain, video29, video21, plain_d, video_d = _base_android_trio()
        res = g07.verify_android_swap(plain, video29, video21, plain_d, video_d)
        self.assertEqual(res["video29_vs_video21_added_imports"], ["stderr@LIBC"])

        bad_plain = {**plain, "dt_needed": ["libc++_shared.so", "libdl.so", "libm.so", "libc.so"]}
        with self.assertRaisesRegex(ValueError, "Android plain DT_NEEDED"):
            g07.verify_android_swap(bad_plain, video29, video21, plain_d, video_d)

        bad_v21 = {**video21, "und_dyn_imports": ["sin@LIBC", "stderr@LIBC", "__sF@LIBC"], "und_dyn_count": 126}
        with self.assertRaisesRegex(ValueError, "video21 stdio"):
            g07.verify_android_swap(plain, video29, bad_v21, plain_d, video_d)

        bad_dep = {**plain_d, "compat_files": ["compat/math/mod.rs", "compat/runtime/bot_workers.rs"], "compat_count": 2}
        with self.assertRaisesRegex(ValueError, "Android plain dep-info"):
            g07.verify_android_swap(plain, video29, video21, bad_dep, video_d)

    def test_windows_swap_positive_and_negatives(self) -> None:
        plain, video, plain_d, video_d = _base_windows_pair()
        res = g07.verify_windows_swap(plain, video, plain_d, video_d)
        self.assertIn("libc++.dll!_Znwy", res["added_imports"])

        bad_plain = {**plain, "iat": {**plain["iat"], "libc++.dll": ["_Znwy"]}}
        with self.assertRaisesRegex(ValueError, "libc\\+\\+\\.dll"):
            g07.verify_windows_swap(bad_plain, video, plain_d, video_d)

        bad_video_iat = {k: list(v) for k, v in video["iat"].items()}
        bad_video_iat["api-ms-win-crt-math-l1-1-0.dll"].remove("log10")
        bad_video = {**video, "iat": bad_video_iat}
        with self.assertRaisesRegex(ValueError, "UCRT log10"):
            g07.verify_windows_swap(plain, bad_video, plain_d, video_d)


if __name__ == "__main__":
    unittest.main()
