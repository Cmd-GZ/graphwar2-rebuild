#!/usr/bin/env python3
"""Unit and reference-backed regression tests for the C-37, C-39, C-40, and C-41 probes."""

from pathlib import Path
import subprocess
import sys
import unittest

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent.parent
REF = ROOT / ".reference"

if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import c39_arm64_isel_diag as c39  # noqa: E402
import c41_cgu_inline_diag as c41  # noqa: E402


class SyntheticLogicTests(unittest.TestCase):
    def test_c39_original_and_player_site_validators(self):
        orig = {
            t: [
                (0x100, "mov", "x26, x19"),
                (0x104, "ldr", "w20, [x19, #0x20]"),
                (0x108, "ldp", "x21, x22, [x26, #8]!"),
                (0x10C, "mov", "x0, x2"),
            ]
            for t in (51, 53, 55, 60)
        }
        player = {
            t: [
                (0x100, "mov", "x26, x19"),
                (0x104, "ldr", "x21, [x26, #8]!"),
                (0x108, "ldr", "w20, [x26, #0x18]"),
                (0x10C, "ldr", "x22, [x26, #8]"),
                (0x110, "mov", "x0, x2"),
            ]
            for t in (51, 53, 55, 60)
        }
        c39.check_original_sites("synth_orig", orig)
        c39.check_player_sites("synth_player", player)
        with self.assertRaises(ValueError):
            c39.check_original_sites("wrong destination", {**orig, 51: [
                (pc, mn, op.replace("w20", "x20")) for pc, mn, op in orig[51]
            ]})
        with self.assertRaises(ValueError):
            c39.check_player_sites("wrong base", {**player, 60: [
                (pc, mn, op.replace("x19", "x18")) for pc, mn, op in player[60]
            ]})
        with self.assertRaises(ValueError):
            c39.check_original_sites("wrong", player)
        with self.assertRaises(ValueError):
            c39.check_player_sites("wrong", orig)

    def test_c39_isel_record_validator(self):
        good = {
            m: (
                [32, 8, 16],
                [
                    "early-clobber %980:gpr64sp, %981:gpr64 = LDRXpre %641:gpr64common(tied-def 0), 8 :: (load)",
                    "%982:gpr32 = LDRWui %980:gpr64sp, 6 :: (load)",
                    "%983:gpr64 = LDRXui %980:gpr64sp, 1 :: (load)",
                ],
                [
                    "early-clobber renamable $x26, renamable $x21 = LDRXpre killed renamable $x26(tied-def 0), 8 :: (load)",
                    "renamable $w20 = LDRWui renamable $x26, 6 :: (load)",
                    "renamable $x22 = LDRXui renamable $x26, 1 :: (load)",
                ],
            )
            for _, _, m in c39.TAGS
        }
        c39.check_isel_records(good)
        ir0, is0, ld0 = good["set_name"]
        with self.assertRaises(ValueError):
            c39.check_isel_records({**good, "set_name": (ir0, is0, [line.replace(", 6 ::", ", 3 ::") for line in ld0])})
        with self.assertRaises(ValueError):
            c39.check_isel_records({**good, "set_name": ([8, 32, 16], is0, ld0)})
        with self.assertRaises(ValueError):
            c39.check_isel_records(
                {**good, "set_name": (ir0, [is0[0], is0[1].replace("%980", "%641"), is0[2]], ld0)}
            )

    def test_drop_attributes_follow_only_referenced_functions(self):
        lines = [
            'define void @"local"(ptr %0) #4 {',
            'declare void @"external"(ptr) #1',
            'declare void @"unrelated"(ptr) #1',
            'attributes #1 = { uwtable }',
            'attributes #4 = { nounwind uwtable }',
        ]
        self.assertEqual(c41.drop_attributes(lines, ['"local"', '"external"']), [("declare", False), ("define", True)])
        with self.assertRaises(ValueError):
            c41.drop_attributes(lines[:-1], ['"local"'])

    def test_c41_pair_validator_rejects_tampering(self):
        ep = [
            ("ldr", "x8, [x21, #0x10]"),
            ("ldr", "x9, [x21]"),
            ("add", "x8, x8, #1"),
            ("subs", "x9, x9, #1"),
            ("str", "x8, [x21, #0x10]"),
            ("str", "x9, [x21]"),
        ]
        before = {
            "sha": "aaaaaaaaaaaa",
            "set_state": "CPLRD",
            "trace": "IgcXRLNbBQAeEudUD",
            "epilogue": ep,
            "cgu": {
                "push_back_mut": "02",
                "add_event": "02",
                "handle_server_remote_event": "02",
                "report_fired_function": "12",
            },
            "thin_pbm_calls": 0,
            "final_lines": 78,
            "final_sig": "define void @add_event(ptr %0, ptr readonly captures(none) %1)",
            "final_drop_syms": ['"_ZN4core3ptr63drop_in_place$LT$gw2_rebuild..graphwar_event..GraphwarEvent$GT$17h1.llvm.1"'],
            "drop_attributes": [("define", True)],
            "final_drop_invokes": 0,
            "final_panic_cleanup": 0,
            "remarks": {
                ("add_event", "report_fired_function"): [(True, 215)],
                ("report_fired_function", "handle_server_remote_event"): [(False, 430)],
                ("add_event", "handle_server_remote_event"): [(True, 215)],
            },
        }
        after = {
            "sha": "bbbbbbbbbbbb",
            "set_state": "CPLRD",
            "trace": "IgcLXNbBQAeEudUD",
            "epilogue": ep,
            "cgu": {
                "push_back_mut": "08",
                "add_event": "12",
                "handle_server_remote_event": "12",
                "report_fired_function": "15",
            },
            "thin_pbm_calls": 1,
            "final_lines": 85,
            "final_sig": "define void @add_event(ptr %0, ptr captures(address) %1)",
            "final_drop_syms": [
                '"_ZN4core3ptr63drop_in_place$LT$gw2_rebuild..graphwar_event..GraphwarEvent$GT$17h1.llvm.1"',
                '"_ZN4core3ptr63drop_in_place$LT$gw2_rebuild..graphwar_event..GraphwarEvent$GT$17h1.llvm.2"',
            ],
            "drop_attributes": [("declare", False), ("define", True)],
            "final_drop_invokes": 1,
            "final_panic_cleanup": 1,
            "remarks": {
                ("push_back_mut", "add_event"): [(True, 155)],
                ("add_event", "report_fired_function"): [(False, 285)],
                ("report_fired_function", "handle_server_remote_event"): [(True, 225)],
                ("set_entity_effect", "handle_server_remote_event"): [(True, 160)],
                ("add_event", "handle_server_remote_event"): [(False, 285)] * 14,
            },
        }
        c41.verify_pair_records(before, after)
        with self.assertRaises(ValueError):
            c41.verify_pair_records(before, {**after, "drop_attributes": [("declare", False), ("define", False)]})
        missing = {**after["remarks"], ("add_event", "handle_server_remote_event"): [(False, 285)]}
        with self.assertRaises(ValueError):
            c41.verify_pair_records(before, {**after, "remarks": missing})
        with self.assertRaises(ValueError):
            c41.verify_pair_records(after, before)
        with self.assertRaises(ValueError):
            c41.verify_pair_records({**before, "final_panic_cleanup": 1}, after)


class ReferenceIntegrationTests(unittest.TestCase):
    def require_inputs(self, *tags, files=()):
        from desktop_history import RUST, release_path, releases

        inventory = releases()
        paths = {tag: ROOT / release_path(inventory[tag], RUST) for tag in tags}
        missing = [tag for tag, path in paths.items() if not path.is_file()]
        missing.extend(str(f) for f in files if not f.is_file())
        if missing:
            self.skipTest("missing original input(s): " + ", ".join(missing))
        return paths

    def require_arm64(self):
        from itch_reference import MAC, DYLIB

        self.require_inputs(files=(MAC / DYLIB, REF / "steam/android-2.0.60/libgraphwarrust.so"))

    def _run(self, script: str, *args: str) -> str:
        res = subprocess.run(
            [sys.executable, "-B", str(TOOLS / script), *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        return res.stdout

    def test_c37_mac56_57_diff(self):
        self.require_inputs(
            "m53a", "m53b", "m54", "m56", "m57", "m60",
            files=(REF / "game/libgraphwarrust.so", REF / "windows/graphwarrust-2.0.60.dll",
                   REF / "steam/android-2.0.60/libgraphwarrust.so"),
        )
        out = self._run("backend_mac56_57_diff.py", "--check", "--negative")
        self.assertIn("7 negative controls rejected", out)

    def test_c39_windows_unwind(self):
        self.require_inputs("w50", "w60")
        out = self._run("windows_string_unwind.py", "--check", "--negative")
        self.assertIn("8 negative controls rejected", out)
        self.assertIn("w50=(204, 223), w60=(219, 223)", out)
        self.assertIn("40 synthetic landing-pad entries", out)

    def test_c39_rejects_original_as_player(self):
        dll = self.require_inputs("w50", "w60")["w60"]
        result = subprocess.run(
            [sys.executable, "-B", str(TOOLS / "windows_string_unwind.py"), "--check", "--player", str(dll)],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("duplicate or original player DLL", result.stderr)

    def test_c39_arm64_isel_originals(self):
        self.require_arm64()
        out = self._run("c39_arm64_isel_diag.py", "--check", "--negative")
        self.assertIn("ORIGINALS OK", out)

    def test_c41_cgu_originals(self):
        self.require_arm64()
        out = self._run("c41_cgu_inline_diag.py", "--check", "--negative")
        self.assertIn("7 negative controls rejected", out)


if __name__ == "__main__":
    unittest.main()
