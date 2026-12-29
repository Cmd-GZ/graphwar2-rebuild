#!/usr/bin/env python3
"""Exercise Android owner selection independently of the Linux entry controls."""
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import check_status
import function_coverage as fc
import global_triage as gt


def entry(owner="Widget", method="new", trait=None):
    sym = "graphwarrust::sample"
    if owner != "_":
        sym += "::" + owner
    if trait:
        sym = f"<{sym} as api::{trait}>"
    return dict(ident=("sample", owner, method), d=f"{sym}::{method}::h0123456789abcdef",
                verdict="implemented/denom:no-loc", subclass="denom:no-loc",
                note="", ours_hint="src/sample.rs:1")


class LocationTests(unittest.TestCase):
    def test_only_flat_project_paths(self):
        for path in ["src/lib.rs", "src/graphwar_function_input.rs"]:
            self.assertTrue(gt._denom_game_key(path), path)
        for path in [
            "table_scene_classes.rs",
            "/game/target/aarch64-linux-android/release/build/godot-ffi-x/out/table_scene_classes.rs",
            "target/release/build/godot-ffi-x/out/gdextension_interface.rs",
            "/rustc/commit/library/alloc/src/string.rs",
            "/some/crate/src/lib.rs",
            "src/nested/mod.rs",
            "src/../lib.rs",
            "src/readme",
        ]:
            self.assertFalse(gt._denom_game_key(path), path)


class OwnerTests(unittest.TestCase):
    def resolve(self, source, *rows):
        with tempfile.TemporaryDirectory() as root, patch.object(gt, "REPO_ROOT", root), patch.object(fc, "REPO_ROOT", root):
            path = Path(root, "src/sample.rs")
            path.parent.mkdir()
            path.write_text(source, encoding="utf-8")
            return gt._denom_resolve_owners(rows, {"sample": [(str(path), 1, source)]})

    def test_inherent_trait_and_free_are_distinct(self):
        a, b = entry(), entry()
        self.assertEqual(self.resolve("""impl Point { fn new() {} }
impl<T> api::Factory<T> for Widget<T> { fn new() {} }
fn new() {}
impl<T> Widget<T> { fn new() {} }
""", a, b), {"inherent": 1})
        self.assertEqual(a["ours_hint"], "src/sample.rs:4")
        self.assertEqual(a, b)
        trait, free = entry(trait="Factory"), entry(owner="_")
        self.assertEqual(self.resolve("""impl Widget { fn new() {} }
impl api::Factory for Widget { fn new() {} }
fn new() {}
""", trait, free), {"trait": 1, "free": 1})
        self.assertEqual(trait["ours_hint"], "src/sample.rs:2")
        self.assertEqual(free["ours_hint"], "src/sample.rs:3")

    def test_nested_impl_types_do_not_own_the_outer_method(self):
        source = """impl Widget<Gd<Picture>, api::Slot> { fn new() {} }
impl<T: Fn() -> Option<Vec<u8>>> api::Factory<Vec<T>> for Widget<Gd<T>, Slot>
    where T: Send { fn new() {} }
"""
        outer, trait = entry(), entry(trait="Factory")
        self.assertEqual(self.resolve(source, outer), {"inherent": 1})
        self.assertEqual(self.resolve(source, trait), {"trait": 1})
        self.assertEqual(outer["ours_hint"], "src/sample.rs:1")
        self.assertEqual(trait["ours_hint"], "src/sample.rs:3")
        for inner in ("Gd", "Picture", "Slot", "Vec"):
            with self.subTest(inner=inner):
                self.assertEqual(self.resolve(source, entry(inner)), {"review": 1})

    def test_live_texture_constructor(self):
        row = next(r for r in check_status.rows("denom_outside") if r["android_addr"] == "0x40c2f4")
        self.assertEqual((row["owner"], row["subclass"]), ("GraphwarTextureLoader", "no-loc:inherent"))
        filename, line = row["ours_src"].rsplit(":", 1)
        self.assertEqual(filename, "src/graphwar_texture_loader.rs")
        source = (check_status.ROOT.parent / filename).read_text().splitlines()
        self.assertIn("fn new(", source[int(line) - 1])
        self.assertEqual(source[int(line) - 2], "impl GraphwarTextureLoader {")

    def test_dont_guess(self):
        for source in [
            "impl Vec2 { fn new() {} }",
            "fn new() {}",
            "impl Other for Widget { fn new() {} }",
            "impl Widget { fn other() { fn new() {} } }",
            "/* impl Widget { fn new() {} } */",
            '#[cfg(test)] impl Widget { fn new() {} }',
            '#[cfg(test)] mod tests { impl Widget { fn new() {} } }',
            "impl Widget { fn new() {} } impl Widget { fn new() {} }",
        ]:
            with self.subTest(source=source):
                r = entry()
                self.assertEqual(self.resolve(source, r), {"review": 1})
                self.assertEqual(r["ours_hint"], "")
                self.assertEqual(r["verdict"], "implemented/denom:no-loc")
        self.assertEqual(self.resolve("trait X { fn new() {} }", entry("_")), {"review": 1})

    def test_conflicting_symbols_in_one_group(self):
        a, b = entry(), entry(trait="Factory")
        self.assertEqual(self.resolve("impl Widget { fn new() {} }", a, b), {"review": 1})
        self.assertEqual(a["ours_hint"], b["ours_hint"])
        self.assertFalse(a["ours_hint"])

    def test_manual_boundaries(self):
        r = entry()
        r["subclass"] = "no-loc:layered"
        self.assertEqual(self.resolve("// marker", r), {"layered": 1})
        self.assertEqual(r["ours_hint"], "src/sample.rs:1")
        r["subclass"] = "no-loc:typed-anchor"
        with self.assertRaises(SystemExit):
            self.resolve("impl Other { fn new() {} }", r)

    def test_ledger_examples(self):
        rows = {r["android_addr"]: r for r in check_status.rows("denom_outside")}
        for address, module, method in [
            ("0x44486c", "effect_drawer", "new"),
            ("0x404760", "graphwar_level_manager", "new"),
            ("0x3fc6d4", "graphwar_level_manager", "get_level_data"),
        ]:
            r = rows[address]
            self.assertEqual(r["subclass"], "no-loc:inherent")
            filename, line = r["ours_src"].rsplit(":", 1)
            self.assertEqual(filename, f"src/{module}.rs")
            source = (check_status.ROOT.parent / filename).read_text().splitlines()
            self.assertIn(f"fn {method}(", source[int(line) - 1])
            self.assertIn("impl " + r["owner"] + " {", next(
                s for s in reversed(source[:int(line)]) if s.lstrip().startswith("impl ")))


class StatusTests(unittest.TestCase):
    def test_boundary_and_matrix_rows_cannot_disappear_or_override(self):
        for path, loader in [(fc.BOUNDARY, fc.load_boundary), (fc.MATRIX, fc.load_matrix)]:
            rows = fc.read_rows(path)
            for row in (rows[1], rows[1][:-1], [*rows[1], "extra"]):
                with self.subTest(path=path), patch.object(fc, "read_rows", return_value=[*rows, row]):
                    with self.assertRaisesRegex(SystemExit, "duplicate|fields"):
                        loader()
            with patch.object(fc, "read_rows", return_value=[[rows[0][0]] * len(rows[0]), *rows[1:]]):
                with self.assertRaisesRegex(SystemExit, "column names"):
                    loader()

    def test_boundary_paths_must_track_the_flat_source_tree(self):
        validate = check_status.check_boundary_files
        coverage = check_status.rows("function_coverage", header=False)
        boundary = check_status.rows("boundary_audit")
        matrix = fc.load_matrix()
        validate(coverage, list(reversed(boundary)), matrix)
        row = next(r for r in coverage if r[3] == "graphwar_plane.rs")
        ref = next(r for r in boundary if r["addr"] == row[0])
        stale = row[4] + "+src/plane.rs"
        for bad in ("coverage", "boundary", "both", "all"):
            with self.subTest(bad=bad), self.assertRaisesRegex(SystemExit, "路径|扁平"):
                row[4] = stale if bad != "boundary" else ref["loc_main_file"]
                ref["ours_file"] = stale if bad != "coverage" else ref["loc_main_file"]
                matrix[row[3]]["ours_file"] = stale if bad == "all" else ref["loc_main_file"]
                validate(coverage, boundary, matrix)

    def test_boundary_address_and_module_counts(self):
        coverage = check_status.rows("function_coverage", header=False)
        boundary = check_status.rows("boundary_audit")
        matrix = fc.load_matrix()
        with self.assertRaisesRegex(SystemExit, "地址重复"):
            check_status.check_boundary_files(coverage, boundary[:-1] + boundary[:1], matrix)
        matrix[coverage[0][3]]["contested"] += 1
        with self.assertRaisesRegex(SystemExit, "跨模块数"):
            check_status.check_boundary_files(coverage, boundary, matrix)

    def test_archived_labels_are_checked_even_when_candidate_totals_match(self):
        original = check_status.rows

        def changed(name, **opts):
            data = original(name, **opts)
            if name == "triage_248_audit":
                # Swap one mapped library with a pending split. Both totals survive.
                lib = next(r for r in data if r["addr"] == "0x3c03b0")
                split = next(r for r in data if r["bucket"] == "confirmed-fde-split")
                lib["addr"], split["addr"] = split["addr"], lib["addr"]
            return data

        with patch.object(check_status, "rows", changed), self.assertRaisesRegex(SystemExit, "confirmed-std-or-3p"):
            check_status.main()

    def test_all_resolved_bucket_swaps_with_matching_totals_fail(self):
        """In the current real-missing=0 state, swapping buckets (with or without FDE/global_triage
        lockstep edits) must still fail per-address reconciliation."""
        original = check_status.rows

        # 1. Swap only bucket between confirmed-std-or-3p (0x3c03b0) and confirmed-fde-split (0x47b940)
        def swap_lib_and_split_bucket(name, **opts):
            data = original(name, **opts)
            if name == "triage_248_audit":
                lib = next(r for r in data if r["addr"] == "0x3c03b0")
                split = next(r for r in data if r["addr"] == "0x47b940")
                lib["bucket"], split["bucket"] = split["bucket"], lib["bucket"]
            return data

        with patch.object(check_status, "rows", swap_lib_and_split_bucket), self.assertRaisesRegex(
            SystemExit, "confirmed-fde-split|confirmed-std-or-3p"
        ):
            check_status.main()

        # 2. Swap bucket between confirmed-std-or-3p (0x3c03b0) and confirmed-game-fn (0x4581d0):
        #    both are real FDE starts (addr == fde_start), so only per-address ledger binding catches it.
        def swap_lib_and_game_bucket(name, **opts):
            data = original(name, **opts)
            if name == "triage_248_audit":
                lib = next(r for r in data if r["addr"] == "0x3c03b0")
                game = next(r for r in data if r["addr"] == "0x4581d0")
                lib["bucket"], game["bucket"] = game["bucket"], lib["bucket"]
            return data

        with patch.object(check_status, "rows", swap_lib_and_game_bucket), self.assertRaisesRegex(
            SystemExit, "confirmed-game-fn|confirmed-std-or-3p"
        ):
            check_status.main()

        # 3. Synchronized swap in BOTH triage_248_audit AND global_triage (0x3c03b0 <-> 0x4581d0):
        #    still caught by binding against independent global_triage_entries.tsv.
        def sync_swap_lib_and_game(name, **opts):
            data = original(name, **opts)
            if name == "triage_248_audit":
                lib = next(r for r in data if r["addr"] == "0x3c03b0")
                game = next(r for r in data if r["addr"] == "0x4581d0")
                lib["bucket"], game["bucket"] = game["bucket"], lib["bucket"]
            elif name == "global_triage":
                lib = next(r for r in data if r["addr"] == "0x3c03b0")
                game = next(r for r in data if r["addr"] == "0x4581d0")
                for col in ("cls", "sub", "layer", "attributed"):
                    lib[col], game[col] = game[col], lib[col]
            return data

        with patch.object(check_status, "rows", sync_swap_lib_and_game), self.assertRaisesRegex(
            SystemExit, "global_triage_entries"
        ):
            check_status.main()

        # 4. Synchronized swap in BOTH triage_248_audit AND global_triage (0x3c03b0 <-> 0x47b940):
        #    still caught by FDE interior/start check and independent audit194_g3_fdesplit.tsv.
        def sync_swap_lib_and_split(name, **opts):
            data = original(name, **opts)
            if name == "triage_248_audit":
                lib = next(r for r in data if r["addr"] == "0x3c03b0")
                split = next(r for r in data if r["addr"] == "0x47b940")
                lib["bucket"], split["bucket"] = split["bucket"], lib["bucket"]
                # Even if fde_start/fde_end were tampered to appear consistent, g3 ledger still catches it.
                lib["fde_start"], split["fde_start"] = "0x3c03a0", "0x47b940"
            elif name == "global_triage":
                lib = next(r for r in data if r["addr"] == "0x3c03b0")
                split = next(r for r in data if r["addr"] == "0x47b940")
                for col in ("cls", "sub", "layer", "attributed"):
                    lib[col], split[col] = split[col], lib[col]
            return data

        with patch.object(check_status, "rows", sync_swap_lib_and_split), self.assertRaisesRegex(
            SystemExit, "audit194_g3_fdesplit"
        ):
            check_status.main()

        # 5. Replacing an archived confirmed-std-or-3p row (0x3c03b0) with a non-archive
        #    L6-unknown-b-std row (0x3b76c0) must fail layer allowlist reconciliation.
        def replace_with_non_archive_unknown_b(name, **opts):
            data = original(name, **opts)
            if name == "triage_248_audit":
                r = next(x for x in data if x["addr"] == "0x3c03b0")
                r["addr"] = "0x3b76c0"
                r["fde_start"] = "0x3b76c0"
                r["fde_end"] = "0x3b784e"
            return data

        with patch.object(check_status, "rows", replace_with_non_archive_unknown_b), self.assertRaisesRegex(
            SystemExit, "未预期终态.*L6-unknown-b-std"
        ):
            check_status.main()

    def test_f3_subclass_drift_with_same_total_and_exclusions(self):
        original = check_status.rows

        def changed(name, **kwargs):
            rows = original(name, **kwargs)
            if name == "function_coverage":
                entry = next(row for row in rows if row[6] == "F3")
                entry[7] = "register-only" if entry[7].startswith("na:") else "na:other"
            return rows

        with patch.object(check_status, "rows", changed), self.assertRaisesRegex(SystemExit, "缺边界"):
            check_status.main()

    def test_module_shift_with_unchanged_total(self):
        original = check_status.rows

        def changed(name, **kwargs):
            rows = original(name, **kwargs)
            if name == "global_triage_modules":
                for row in rows:
                    delta = {"graphwar_function_input.rs": -1, "graphwar_root_node.rs": 1}.get(row["module"], 0)
                    row["lin_fns_noloc"] = str(int(row["lin_fns_noloc"]) + delta)
            return rows

        with patch.object(check_status, "rows", changed), self.assertRaisesRegex(SystemExit, "模块表不符"):
            check_status.main()

    def test_whole_numbers(self):
        for prefix in ("1", "1,", "0.", "-", "+"):
            self.assertFalse(check_status.contains_field(prefix + "131 组本模块同名", "131 组本模块同名"))
        self.assertFalse(check_status.contains_field("区域推断 1910", "区域推断 191"))
        self.assertTrue(check_status.contains_field("共 13,263 个起点", "13,263 个"))

    def test_insert_digit_in_real_status(self):
        original = Path.read_text

        def corrupted(path, *args, **kwargs):
            text = original(path, *args, **kwargs)
            if path.name == "00-status.md":
                text, count = re.subn(r"(\d+ 组本模块同名)", r"1\g<1>", text)
                self.assertEqual(count, 1)
            return text

        with patch.object(Path, "read_text", corrupted), self.assertRaisesRegex(SystemExit, "组本模块同名"):
            check_status.main()


if __name__ == "__main__":
    unittest.main()
