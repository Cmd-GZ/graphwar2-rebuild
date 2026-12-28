#!/usr/bin/env python3
"""Regression guard: documentary citations must not re-enter F1 as implementations."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch
import tempfile
from pathlib import Path

import impl_audit
import warnings

import function_coverage as fc


class Accounting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()):
            warnings.simplefilter("ignore", ResourceWarning)
            cls.rows = {o['row']['addr']: o for o in fc.build(fc.load_na_ledger_full(), fc.load_android_names())}

            cls.idx = fc.SrcIndex()
            cls.matrix = fc.load_matrix()

    def test_registration_effects_are_identified_but_never_credited_as_game_functions(self):
        mapped = [r for r in self.rows.values() if 'registration' in r['row']]
        self.assertEqual(len(mapped), 72)
        self.assertEqual(len({r['row']['registration'] for r in mapped}), 72)
        for r in mapped:
            self.assertEqual((r['bucket'], r['sub'], r['pin']), ('F3', 'na:gdext-glue', 'none'))
        self.assertEqual(self.rows['0x4b2260']['row']['name'], 'graphwar_plane::GraphwarPlane::__register_methods')
        self.assertEqual(self.rows['0x4b23e0']['row']['name'], 'graphwar_plane::GraphwarPlane::__register_constants')
        self.assertEqual(self.rows['0x4bc6b0']['row']['registration'], 'GraphwarPlane InherentImpl')
        self.assertEqual(self.rows['0x4bcab0']['row']['registration'], 'GraphwarPlane 写入两张回调表')

    def assert_body(self, row, method):
        self.assertEqual(row['bucket'], 'F1')
        self.assertIn(row['type_check'], ('ok', 'ok-free'))
        file, line = row['pin_where'].split('(')[0].split(':')
        source = Path(fc.src_path(file)).read_text().splitlines()[int(line) - 1]
        self.assertRegex(source, rf'\bfn {method}\b')

    def test_fixed_arrays_in_signatures(self):
        for signature, expected in (
            ('([x, y]: [f64; 2]) -> [i32; 2] { [x as i32, y as i32] }', True),
            ('(&self, bytes: &[[u8; 32]; 2]) -> bool;', False),
            ('<T: Fn([u32; 3])>(f: T) {}', True),
            ('(&self); fn g() {}', False),
        ):
            with self.subTest(signature=signature):
                end, body = fc.signature_end(signature, 0)
                self.assertEqual(body, expected)
                self.assertEqual(signature[end], '{' if expected else ';')
                self.assertGreater(end, signature.index(')'))
                if not expected:
                    self.assertNotIn('fn g', signature[:end])
        for addr in ('0x3f11e0', '0x3f15b0', '0x3f17a0', '0x3f1b30', '0x3f20f0'):
            row = self.rows[addr]
            self.assertEqual(row['pin'], 'name')
            self.assert_body(row, row['row']['name'].split('::')[-1])
        self.assert_body(self.rows['0x4c1ae0'], 'clear_state')

    def test_room_slice_end_is_not_a_second_closure(self):
        conflicts = {pc: r for pc, r in self.rows.items() if r["judge_method"].startswith("C-23")}
        self.assertEqual(set(conflicts), {"0x4dec00", "0x5005b0"})
        for pc in ("0x500070", "0x4f01c0"):
            self.assert_body(self.rows[pc], "update_game_list")
        with patch.dict(fc.ADDR_TARGETS, {"0x4c1ae0": (
                "src/graphwar_setup_control.rs", "clear_state", "LiveSetupControl")}):
            with self.assertRaisesRegex(ValueError, "审计落点失效"):
                fc.judge(self.rows["0x4c1ae0"]["row"], self.matrix, self.idx, fc.load_na_ledger_full())

    def test_impl_trait_signatures_do_not_capture_methods(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "impl_trait.rs"
            source.write_text("""
                impl Generator {
                    fn next(rng: &mut impl Rng) -> Vec<u8> { vec![] }
                    fn values(&self) -> impl Iterator<Item = u8> { 0..1 }
                } fn other(arg: impl Into<String>) {}
                impl Trait for Adapter { fn tick(&self) {} }
            """)
            fns, _, _ = fc.scan_file(str(source))
            self.assertEqual([(f.name, f.impl_type) for f in fns], [
                ("next", "Generator"), ("values", "Generator"),
                ("other", ""), ("tick", "Adapter"),
            ])
        self.assert_body(self.rows['0x4ee720'], 'mutate_fine_tune')
        self.assert_body(self.rows['0x51b440'], 'calculate_functions')

    def test_documentary_citations_are_rejected(self):
        # Since Batch 4 these addresses acquired same-name bodies. Exercise both
        # the live P1 path and a metadata-only fallback with P1 suppressed.
        for addr in ('0x3b0830', '0x3dee00', '0x3e2830', '0x4500c0',
                     '0x46f690', '0x4739c0', '0x474a10', '0x4759f0',
                     '0x475f50', '0x476a20', '0x4780c0'):
            with self.subTest(addr=addr):
                row = self.rows[addr]
                self.assertIn(row['pin'], ('name', 'name-other'))
                method = row['row']['name'].split('::{{closure}}')[0].split('::')[-1]
                self.assert_body(row, method)
                meta = fc.FnDef('unknowns', 'src/graphwar_nodes.rs', 1, 1, True, '', False)
                with patch.object(self.idx, 'attach_addr', return_value=(meta, meta.file, meta.line)):
                    fallback = fc.judge(dict(row['row'], name_src='hyb:test'), self.matrix, self.idx)
                self.assertEqual(fallback['bucket'], 'F3' if addr in (
                    '0x3b0830', '0x3dee00', '0x3e2830', '0x4500c0') else 'F2')
                self.assertIn('人工复核否决', fallback['judge_method'])

    def test_original_callback_points_to_its_body(self):
        row = self.rows['0x4c5b50']
        self.assert_body(row, 'connect_entry_buttons')
        self.assertTrue(row['pin_where'].startswith('src/graphwar_setup_control.rs:'), row)

    def test_checked_monomorphizations_share_real_bodies(self):
        fixtures = Path(fc.ROOT) / 'fixtures'
        weak = [json.loads(line) for line in (fixtures / 'weak_caller_truth.jsonl').read_text().splitlines()]
        self.assertEqual(len({f['rva'] for f in weak}), 39)
        for fn in weak:
            with self.subTest(addr=fn['rva']):
                row = self.rows[fn['rva']]
                self.assert_body(row, 'call_0' if fn['location'] == [11, 28] else 'call')
                self.assertEqual(impl_audit.MANUAL[fn['rva']][:2], ('keep', 'ok'))

        nodes = [json.loads(line) for line in (fixtures / 'graphwar_nodes_truth.jsonl').read_text().splitlines()]
        entries = {fn['entry'] for fn in nodes if fn.get('entry')}
        self.assertEqual(len(entries), 11)
        for addr in entries:
            with self.subTest(addr=addr):
                row = self.rows[addr]
                if addr in ('0x3aafa0', '0x3ab0a0', '0x3ab190', '0x3ab590'):
                    self.assert_body(row, 'get_node_by_name')
                    self.assertEqual(impl_audit.MANUAL[addr][:2], ('keep', 'ok'))
                else:
                    # Existing na:other decisions retain priority under N1.
                    self.assertTrue(row['na_blocked'])
                    self.assertEqual((row['bucket'], row['sub']), ('F3', 'na:other'))
                    self.assert_body(fc.judge(row['row'], self.matrix, self.idx), 'get_node_by_name')

    def test_reviewed_target_cannot_silently_fall_back_to_metadata(self):
        with patch.dict(fc.ADDR_TARGETS, {"0x3ab0a0": ("src/graphwar_nodes.rs", "unknowns")}):
            with self.assertRaisesRegex(ValueError, "审计落点失效"):
                fc.judge(self.rows['0x3ab0a0']['row'], self.matrix, self.idx)

    def test_audit_check_rejects_stale_output_without_overwriting(self):
        with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()):
            warnings.simplefilter("ignore", ResourceWarning)
            out, rows, idx, _, _ = impl_audit.build_audit()
            impl_audit.adjudicate(rows)
            with tempfile.TemporaryDirectory() as directory:
                stale = Path(directory) / "stale.tsv"
                stale.write_text("deliberately stale\n")
                with patch.object(impl_audit, "OUT_TSV", str(stale)):
                    with self.assertRaisesRegex(SystemExit, "过时"):
                        impl_audit.write_outputs(rows, out, idx, check=True)
                self.assertEqual(stale.read_text(), "deliberately stale\n")

    def test_impl_address_uses_name_and_location_separately(self):
        _, owners, families = impl_audit.load_symtab_types()
        match = impl_audit.symbol_match
        args = "GraphwarBackend", "start_client_to_local_server"
        self.assertEqual(match(families, owners, "graphwar_backend", *args), ("ok", ("0x407848",)))
        self.assertEqual(match(families, owners, "graphwar_game_client", *args), ("type-other-module", ()))
        self.assertEqual(match(families, owners, "graphwar_backend", args[0], "wrong"), ("mismatch", ()))
        self.assertEqual(match(families, owners, "", *args), ("—", ()))
        self.assertEqual(len(match(families, owners, "graphwar_nodes", "GraphwarNodes", "get_node_by_name")[1]), 11)

    def test_impl_input_cannot_silently_disappear(self):
        raw = (Path(fc.ROOT) / fc.DENOM_TSV).read_text(encoding="utf-8")
        original = next(row for row in raw.splitlines() if row.startswith("0x407848\t"))
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "symbols.tsv"
            for broken in (
                "", raw.replace("android_addr\t", "bad_addr\t"),
                raw.replace("android_addr\t", "android_addr\tandroid_addr\t"),
                raw.split("0x390a2c\t")[0], raw.replace(original, ""),
                raw.replace(original, original.replace("0x407848", "0x0407848")),
                raw.replace(original, original + "\tunexpected"),
                raw + original + "\n", raw.replace(original, original.replace("\tbusiness\t", "\tclosure\t")),
                raw.replace(original, original.replace("\tGraphwarBackend\t", "\t\t")),
            ):
                path.write_text(broken, encoding="utf-8")
                with self.assertRaises(ValueError):
                    impl_audit.load_symtab_types(path)

    def test_impl_negative_control_uses_actual_verdict(self):
        sample = dict(addr="test", link="same-name", our_fn="main", orig_method="main", comm_texts=[])
        self.assertNotEqual(impl_audit.check_link_control([sample])[1], "same-name")
        with self.assertRaises(ValueError):
            impl_audit.check_link_control([])
        for verdict in ("same-name", "mention-only"):
            with patch.object(impl_audit, "classify_link", return_value=(verdict, "")), self.assertRaises(ValueError):
                impl_audit.check_link_control([sample])

    def test_canonical_types_are_recognized(self):
        for addr in ('0x3c1b40', '0x462c10'):
            with self.subTest(addr=addr):
                self.assertEqual(self.rows[addr]['pin'], 'name')
                self.assertEqual(self.rows[addr]['type_check'], 'ok')


if __name__ == '__main__':
    unittest.main()
