"""Test the player guides against their full source and damaged copies."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from player_readmes import check_readmes, export_readmes, player_readme

ROOT = Path(__file__).resolve().parents[2]


class PlayerReadmes(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "client").mkdir()
        for name in ("README.md", "client/README.md"):
            (self.root / name).write_bytes((ROOT / name).read_bytes())

    def test_keep_advice_and_full_notice_from_archive(self):
        root = self.root / "README.md"
        title = "## Notice & Licensing"
        source = root.read_text(encoding="utf-8") + "\nA new contact in this commit.\n"
        root.write_bytes(source.encode())
        export_readmes(self.root)
        check_readmes(self.root)
        result = root.read_text(encoding="utf-8")
        self.assertEqual(result[result.index(title) :], source[source.index(title) :])
        self.assertIn("UNLICENSED", result)
        self.assertIn("cargo build --locked", result)
        client = (self.root / "client/README.md").read_text(encoding="utf-8")
        self.assertIn("GW2_CRASH_REPORTS", client)
        self.assertIn("## Cleanup", client)
        for text in (result, client):
            for needed in (
                "v2.0.60",
                "--fill-missing",
                "build.cmd",
                "./build.sh",
                "/log",
            ):
                self.assertIn(needed, text)
            for gone in ("re/", "client/run.sh", "native.yml"):
                self.assertNotIn(gone, text)

    def test_renamed_research_section_or_stray_command_fails(self):
        name = "client/README.md"
        source = (self.root / name).read_text(encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Developer Workflow"):
            player_readme(name, source.replace("## Developer Workflow", "## Notes"))
        for path in ("python3 re/tools/clean_player.py", "bash client/run.sh"):
            with self.assertRaisesRegex(ValueError, "research-only path"):
                player_readme(name, f"Run `{path}`.\n{source}")

    def test_damaged_links_or_missing_headings_fail(self):
        export_readmes(self.root)
        for name, old, new in (
            ("README.md", "](client/README.md)", "](client/absent.md)"),
            ("client/README.md", "](#custom-", "](#missing-"),
            ("client/README.md", "## Custom Asset Packs", "## Asset Packs"),
            ("README.md", "## Notice & Licensing", "## Credits"),
        ):
            with self.subTest(name=name, old=old):
                path = self.root / name
                source = path.read_bytes()
                path.write_bytes(source.replace(old.encode(), new.encode()))
                with self.assertRaises(ValueError):
                    check_readmes(self.root)
                path.write_bytes(source)


if __name__ == "__main__":
    unittest.main()
