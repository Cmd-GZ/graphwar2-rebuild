"""Unit and negative-tamper tests for G01 (604 L4-prop + 671 off-denom) and G09 delivery audit (-O safe)."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import g01_prop_offdenom_audit as g01
import g09_delivery_audit as g09


class G01PropOffDenomAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ref_dir = g01.resolve_originals(None)
        cls.res = g01.scan_prop_and_offdenom(cls.ref_dir)

    def test_positive_l4_prop_and_off671_invariants(self) -> None:
        g01.verify_audit(self.res)
        l4 = self.res["l4"]
        off = self.res["off671"]
        self.assertEqual(l4["count"], 604)
        self.assertEqual(l4["low_band_count"], 108)
        self.assertEqual(l4["non_fde"], [])
        self.assertEqual(l4["out_impl"], [])
        self.assertEqual(l4["out_low_unverified"], [])
        self.assertEqual(l4["shared_writes"], [])
        self.assertEqual(l4["game_strings"], [])
        self.assertEqual(l4["game_locs"], [])
        self.assertEqual(l4["unlinked"], [])
        self.assertEqual(len(l4["in_impl"]), 23)
        self.assertEqual(off["outside_fdes_total"], 1545)
        self.assertEqual(off["f2_pre_count"], 874)
        self.assertEqual(off["count"], 671)
        self.assertTrue(off["partition_exact"])
        self.assertEqual(off["dup_keys"], [])
        self.assertEqual(off["overlaps"], [])
        self.assertEqual(off["non_fde"], [])
        self.assertEqual(off["bad_extents"], [])
        self.assertEqual(off["all_writes"], [])
        self.assertEqual(off["game_locs"], [])
        self.assertEqual(off["nongame_loc_count"], 29)
        self.assertEqual(off["out_impl_weak_shims"], 58)
        self.assertEqual(off["out_impl_call_once"], 3)
        self.assertEqual(set(off["out_impl_special"]), {0x3B7DD0, 0x3DCB90})
        self.assertEqual(off["unexpected_strings"], [])
        self.assertEqual(off["asset_strings"], [])
        self.assertEqual(off["new_helpers"], [])
        self.assertEqual(off["open_src_gaps"], [])
        self.assertTrue(off["sg01_closed"])

    def test_all_twelve_g01_negative_controls_rejected(self) -> None:
        self.assertEqual(g01.run_negative_controls(self.res), 12)

    def test_extra_g01_tamper_mutations(self) -> None:
        bad_xplat = dict(self.res, xplat={**self.res["xplat"], "gdext": {"android_2060": 0, "linux_2050": 5}})
        with self.assertRaisesRegex(ValueError, "cross-platform"):
            g01.verify_audit(bad_xplat)

        bad_l4 = dict(self.res["l4"], out_low_unverified=[(0x37B940, 0x3C2530, "implemented")])
        with self.assertRaisesRegex(ValueError, "unverified <0x528000"):
            g01.verify_audit(dict(self.res, l4=bad_l4))

        bad_off = dict(self.res["off671"], unexpected_strings=[(0x3B80B0, "f1", "dealloc_drop_glue_gt64", b"res://scenes/main.tscn")])
        with self.assertRaisesRegex(ValueError, "unexpected game/protocol string"):
            g01.verify_audit(dict(self.res, off671=bad_off))

        bad_gap = dict(self.res["off671"], open_src_gaps=[(0x3B80B0, "f1", "src_gap=missing")])
        with self.assertRaisesRegex(ValueError, "open src gap"):
            g01.verify_audit(dict(self.res, off671=bad_gap))


class G09DeliveryAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.repo_entries, cls.repo_symlinks = g09.load_git_archive_entries(g09.REPO_ROOT, "HEAD")
        cls.commit, cls.player_entries, cls.player_symlinks = g09.load_clean_player_entries(commit=None)

    def test_positive_repo_and_clean_player_scans(self) -> None:
        repo_rep = g09.scan_entries("repo", self.repo_entries, self.repo_symlinks)
        player_rep = g09.scan_entries("player", self.player_entries, self.player_symlinks)
        r_stats = g09.verify_scan(repo_rep, is_clean_player=False)
        p_stats = g09.verify_scan(player_rep, is_clean_player=True)
        self.assertGreater(r_stats["files"], 3000)
        self.assertEqual(p_stats["files"], 479)
        self.assertEqual(player_rep.symlink_count, 45)
        self.assertEqual(repo_rep.bad_symlinks, [])
        self.assertEqual(player_rep.bad_symlinks, [])
        self.assertEqual(repo_rep.binary_hits, [])
        self.assertEqual(repo_rep.asset_hits, [])
        self.assertEqual(repo_rep.player_data_hits, [])
        self.assertEqual(repo_rep.secret_hits, [])
        self.assertEqual(repo_rep.home_path_hits, [])
        self.assertEqual(r_stats["legacy_home_files"], 0)
        self.assertEqual(g09.LEGACY_RE_HOME_FILES, frozenset())
        self.assertEqual(player_rep.re_dir_hits, [])
        self.assertEqual(player_rep.home_path_hits, [])
        self.assertEqual(player_rep.binary_hits, [])
        self.assertEqual(player_rep.asset_hits, [])
        self.assertEqual(player_rep.player_data_hits, [])
        self.assertEqual(player_rep.secret_hits, [])

    def test_strict_legacy_flags_known_legacy_debt(self) -> None:
        repo_rep = g09.scan_entries("repo", self.repo_entries, self.repo_symlinks)
        with self.assertRaisesRegex(ValueError, "legacy temp-work paths remain"):
            g09.verify_scan(repo_rep, is_clean_player=False, strict_legacy=True)
        player_rep = g09.scan_entries("player", self.player_entries, self.player_symlinks)
        with self.assertRaisesRegex(ValueError, "forbidden temp-work path"):
            g09.verify_scan(player_rep, is_clean_player=True, strict_legacy=True)

    def test_all_eighteen_g09_negative_controls_rejected(self) -> None:
        self.assertEqual(
            g09.run_negative_controls(
                self.repo_entries, self.player_entries, self.repo_symlinks, self.player_symlinks
            ),
            18,
        )

    def test_home_regex_precision_and_zero_allowlist(self) -> None:
        # Relative subpaths like `<data>/home/data/...` and redacted `C:/Users/<user>/...` must not false-positive.
        clean = [
            *self.repo_entries,
            ("re/docs/ok_note.txt", b"copy to <data>/home/data/replays and C:/Users/<user>/bin\n"),
        ]
        rep_ok = g09.scan_entries("rel_ok", clean, self.repo_symlinks)
        self.assertEqual(rep_ok.home_path_hits, [])

        # Real absolute Unix/macOS/Windows paths anywhere in re/ (including former legacy files and `>`-prefixed
        # markdown/HTML contexts) must be rejected.
        for tag, path, payload in (
            ("unix_abs", "re/fixtures/tag_counts91.tsv", b"# so=" + b"/home" + b"/alice/repo/lib.so\n"),
            ("unix_gt", "re/docs/note.md", b">" + b"/home" + b"/bob/secret/\n"),
            ("unix_arrow", "re/docs/note.md", b"-->" + b"/home" + b"/bob/secret/\n"),
            ("unix_data_non_data", "re/docs/note.md", b"<data>" + b"/home" + b"/bob/secret/\n"),
            ("mac_abs", "re/tools/frida_cadence.py", b"# " + b"/Users" + b"/alice/repo\n"),
            ("mac_gt", "re/docs/note.md", b">" + b"/Users" + b"/bob/secret/\n"),
            ("mac_html", "re/docs/note.md", b"<b>" + b"/Users" + b"/bob/secret/</b>\n"),
            ("win_abs", "re/fixtures/pr1_evidence_absorb_plan.txt", b"C:" + b"/Users" + b"/Alice/python.exe\n"),
        ):
            bad = [*self.repo_entries, (path, payload)]
            with self.assertRaisesRegex(ValueError, "unexpected absolute home path"):
                g09.verify_scan(g09.scan_entries(tag, bad, self.repo_symlinks), is_clean_player=False)

    def test_extra_g09_tamper_cli_and_magic(self) -> None:
        # ZIP/APK magic disguised as plain text must be rejected.
        bad_zip = [*self.player_entries, ("src/disguised.txt", b"PK\x03\x04dummy")]
        with self.assertRaisesRegex(ValueError, "binary leak"):
            g09.verify_scan(g09.scan_entries("zip", bad_zip, self.player_symlinks), is_clean_player=True)

        # GitHub token in a doc file must be rejected.
        bad_tok = [*self.repo_entries, ("re/docs/leak.md", b"token=ghp_" + b"a" * 24 + b"\n")]
        with self.assertRaisesRegex(ValueError, "credential/secret leak"):
            g09.verify_scan(g09.scan_entries("tok", bad_tok, self.repo_symlinks), is_clean_player=False)

        # Symlink into re/ in clean player export must be rejected.
        bad_sym = [*self.player_symlinks, ("client/leak_re.gd", "../re/README.md")]
        with self.assertRaisesRegex(ValueError, "unsafe symlink"):
            g09.verify_scan(g09.scan_entries("sym", self.player_entries, bad_sym), is_clean_player=True)

        # CLI --strict-legacy must exit non-zero while default --check --negative exits 0.
        proc_ok = subprocess.run(
            [sys.executable, "-O", "-B", str(HERE / "g09_delivery_audit.py"), "--check", "--negative"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
        self.assertIn("PASS 18 negative tamper controls rejected", proc_ok.stdout)

        proc_strict = subprocess.run(
            [sys.executable, "-O", "-B", str(HERE / "g09_delivery_audit.py"), "--check", "--strict-legacy"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc_strict.returncode, 0)


if __name__ == "__main__":
    unittest.main()
