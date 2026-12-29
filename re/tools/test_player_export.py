"""Exercise the independent tree check against a real export and deliberate defects."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_player_export import _check_tree, _expected, _manifest, _public, check_export
from clean_player import REPO_ROOT, export_player


class ExportAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory(prefix="player export ")
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name) / "source"
        cls.commit = export_player(cls.base)
        cls.files = _manifest(REPO_ROOT, cls.commit)

    def setUp(self):
        tmp = TemporaryDirectory(prefix="player copy ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "copy"
        shutil.copytree(self.base, self.root, symlinks=True)

    def audit(self):
        return check_export(REPO_ROOT, self.commit, self.root)

    def test_commit_and_modes(self):
        result = self.audit()
        self.assertEqual(sum(result[k] for k in ("files", "symlinks", "text_links")), len(self.files))
        self.assertEqual(result["posix_modes"], 0 if os.name == "nt" else result["files"])
        for bad in ("HEAD", self.commit[:8], subprocess.check_output(
            ["git", "rev-parse", self.commit + "^{tree}"], cwd=REPO_ROOT, text=True
        ).strip()):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "commit"):
                check_export(REPO_ROOT, bad, self.root)
        if os.name != "nt":
            for name, mode in (("build.sh", 0o644), ("src/lib.rs", 0o755), ("Cargo.lock", 0o664)):
                path = self.root / name
                path.chmod(mode)
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "wrong permissions"):
                    self.audit()
                path.chmod(self.files[name][0])

    def test_matching_non_executable_launcher_is_invalid(self):
        files = self.files.copy()
        files["build.sh"] = 0o100644, files["build.sh"][1]
        if os.name != "nt":
            (self.root / "build.sh").chmod(0o644)
        with self.assertRaisesRegex(ValueError, "executable build.sh"):
            _check_tree(self.root, files, windows=os.name == "nt")

    def test_input_contract_is_not_a_no_op_on_new_workspace_features(self):
        raw = (REPO_ROOT / "Cargo.toml").read_bytes().replace(b"\r\n", b"\n")
        for key in (b"default", b"player-build"):
            entry = b"\n" + key + b" ="
            for bad in (raw.replace(entry, b"\nnew-key ="), raw + entry + b" []\nstandalone = []\n"):
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, "Cargo features"):
                    _expected("Cargo.toml", bad)

    def test_current_ignore_rules_allow_the_export_to_be_indexed(self):
        # Exercise current rules before committing them, using a separate, empty index.
        shutil.copyfile(REPO_ROOT / ".gitignore", self.root / ".gitignore")

        def ignored():
            return subprocess.check_output(
                ["git", "--work-tree", str(self.root), "ls-files", "--others", "--ignored",
                 "--exclude-per-directory=.gitignore", "-z"],
                cwd=REPO_ROOT, env=dict(os.environ, GIT_INDEX_FILE=str(self.root.parent / "index")),
            ).split(b"\0")[:-1]

        self.assertEqual(ignored(), [])
        uid = b"client/gw2rebuild.gdextension.uid"
        with (self.root / ".gitignore").open("ab") as f:
            f.write(b"\n" + uid + b"\n")
        self.assertEqual(ignored(), [uid])

    def test_unreviewed_commit_paths(self):
        for name in ("client/assets/icon.svg.import", "client/.godot/state.gd", "client/gw2_rebuild.dll",
                     "rsc/extra.tsv", "rsc/game.pck", ".github/workflows/other.yml", ".reference/readme.md"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "unreviewed"):
                _public(name)
        files = self.files.copy()
        files["client/Ad_holder.gd"] = 0o120000, b"tools/missing.gd"
        with self.assertRaisesRegex(ValueError, "unresolved player link"):
            _check_tree(self.root, files, windows=os.name == "nt")

    @unittest.skipIf(os.name == "nt", "POSIX symlink layout")
    def test_link_to_an_existing_but_unstaged_script(self):
        self.check_wrong_targets(windows=False)

    def check_wrong_targets(self, *, windows):
        # Simulate a bad source commit as well as a matching exported file.
        # The normal byte check alone cannot catch either of these.
        files = self.files.copy()
        for name, wrong in (
            ("client/Ad_holder.gd", b"tools/recovered/Ad_holder.gd"),
            ("client/AdContainer.gd", b"src/views/ButtonGrid.gd"),
        ):
            path = self.root / name
            self.assertTrue((path.parent / wrong.decode()).is_file())
            files[name] = 0o120000, wrong
            path.unlink()
            if windows:
                path.write_bytes(wrong)
            else:
                path.symlink_to(wrong.decode())
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "desktop script alias"):
                _check_tree(self.root, files, windows=windows)
            files[name] = self.files[name]
            path.unlink()
            if windows:
                path.write_bytes(files[name][1])
            else:
                path.symlink_to(files[name][1].decode())

    def test_reject_matching_link_outside_desktop_aliases(self):
        name = "client/scenes/main.tscn"
        target = "screens/campaign.tscn"
        files = self.files.copy()
        files[name] = (0o120000, target.encode())
        path = self.root / name
        path.unlink()
        if os.name == "nt":
            path.write_bytes(target.encode())
        else:
            path.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "unreviewed player link"):
            _check_tree(self.root, files, windows=os.name == "nt")

    def test_missing_and_changed(self):
        for name in ("src/lib.rs", "compat/math/mod.rs", "client/scenes/main.tscn",
                     "client/gw2rebuild.gdextension.uid",
                     "build_support/build_client.py", "rsc/MANIFEST.tsv", "play.cmd"):
            path = self.root / name
            data = path.read_bytes()
            path.unlink()
            with self.subTest(missing=name), self.assertRaisesRegex(ValueError, "missing exported file"):
                self.audit()
            shutil.copy2(self.base / name, path)
            path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            with self.subTest(modified=name), self.assertRaisesRegex(ValueError, "wrong bytes"):
                self.audit()
            path.write_bytes(data)

    def test_extra_paths_and_line_endings(self):
        for name in ("re", "client/assets", ".reference", "client/sounds", ".gw2-build"):
            extra = self.root / name
            extra.mkdir()
            with self.subTest(extra=name), self.assertRaisesRegex(ValueError, "unexpected path"):
                self.audit()
            extra.rmdir()
        path = self.root / "src" / "bonus.rs"
        path.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "unexpected path"):
            self.audit()
        path.unlink()
        for name in ("build.cmd", "play.cmd", "build.sh", "Cargo.toml"):
            path = self.root / name
            data = path.read_bytes()
            altered = (data.replace(b"\r\n", b"\n") if name.endswith(".cmd")
                       else data.replace(b"\n", b"\r\n"))
            self.assertNotEqual(altered, data)
            path.write_bytes(altered)
            with self.subTest(eol=name), self.assertRaisesRegex(ValueError, "wrong bytes"):
                self.audit()
            path.write_bytes(data)

    def test_projected_files_are_not_exempt(self):
        for name, old, new in (
            ("Cargo.toml", b'["player-build"]', b'["video-codecs"]'),
            ("Cargo.lock", b'"gw2-rebuild"', b'"gw2-re"'),
            ("README.md", b"UNLICENSED", b"changed"),
            ("client/README.md", b"--fill-missing", b"obsolete"),
        ):
            path = self.root / name
            data = path.read_bytes()
            self.assertIn(old, data)
            path.write_bytes(data.replace(old, new))
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "wrong bytes"):
                self.audit()
            path.write_bytes(data)

    def test_explicit_commit_and_nondefault_git_settings(self):
        from unittest.mock import patch
        config = {
            "GIT_CONFIG_COUNT": "3",
            "GIT_CONFIG_KEY_0": "core.autocrlf", "GIT_CONFIG_VALUE_0": "true",
            "GIT_CONFIG_KEY_1": "tar.umask", "GIT_CONFIG_VALUE_1": "0077",
            "GIT_CONFIG_KEY_2": "core.symlinks", "GIT_CONFIG_VALUE_2": "false",
        }
        pinned = self.root.parent / "pinned"
        with patch.dict(os.environ, config):
            self.assertEqual(export_player(pinned, commit=self.commit), self.commit)
        self.assertEqual(check_export(REPO_ROOT, self.commit, pinned), self.audit())
        for ref in ("HEAD", self.commit[:7], "--help"):
            with self.subTest(ref=ref), self.assertRaisesRegex(ValueError, "commit"):
                export_player(self.root.parent / "invalid", commit=ref)

    def test_windows_text_aliases(self):
        # Exercise the Windows representation without claiming native permission checks.
        for path in self.root.rglob("*"):
            if path.is_symlink():
                target = os.fsencode(os.readlink(path))
                path.unlink()
                path.write_bytes(target)
        if os.name != "nt":
            with self.assertRaisesRegex(ValueError, "wrong link"):
                self.audit()
        result = _check_tree(self.root, self.files, windows=True)
        self.assertEqual((result["text_links"], result["posix_modes"]), (45, 0))
        self.check_wrong_targets(windows=True)
        alias = self.root / "client/Ad_holder.gd"
        alias.write_bytes(alias.read_bytes() + b"\r\n")
        with self.assertRaisesRegex(ValueError, "wrong bytes"):
            _check_tree(self.root, self.files, windows=True)

    @unittest.skipIf(os.name == "nt", "POSIX symlink layout")
    def test_same_content_substitutions(self):
        alias = self.root / "client/AdContainer.gd"
        alias.unlink()
        alias.symlink_to("./src/views/AdContainer.gd")
        with self.assertRaisesRegex(ValueError, "wrong link"):
            self.audit()
        alias.unlink()
        alias.symlink_to(os.readlink(self.base / "client/AdContainer.gd"))
        source = self.root / "src/lib.rs"
        source.unlink()
        source.symlink_to(self.base / "src/lib.rs")
        with self.assertRaisesRegex(ValueError, "expected a regular file"):
            self.audit()
        source.unlink()
        os.link(self.base / "src/lib.rs", source)
        with self.assertRaisesRegex(ValueError, "expected a regular file"):
            self.audit()
        source.unlink()
        shutil.copy2(self.base / "src/lib.rs", source)
        src = self.root / "src"
        src.rename(self.root.parent / "moved")
        src.symlink_to(self.root.parent / "moved", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "unexpected path"):
            self.audit()


if __name__ == "__main__":
    unittest.main()
