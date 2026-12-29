"""Run with .reference/venv/bin/python tools/test_global_triage.py."""
import argparse
import contextlib
import copy
import hashlib
import io
import os
import pickle
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import function_coverage as fc
import global_triage as gt


class BrokerWorker(unittest.TestCase):
    def test_shim_and_body_are_distinct(self):
        [worker] = [r for r in fc.load_boundary() if r["addr"] == "0x437ce0"]
        before = worker.copy()
        fc.overlay_broker_worker([worker])
        self.assertEqual(worker["name"], "graphwar_server_broker_handler::GraphwarServerBrokerHandler::start::{{closure}}")
        self.assertEqual((worker["name_src"], worker["verdict"]), (fc.BROKER_SRC, "multi"))
        idx, rows = fc.indexed_rows("fixtures/unknown_b_core.tsv", "addr")
        [shim] = [r for r in rows if r[idx["addr"]] == "0x43b210"]
        for key, old, new in (
            ("verdict", "resolved", "unresolved"),
            ("inner_type_status", "unique", "ambiguous"),
            ("owner_or_caller", "0x439260", "0x439850"),
            ("evidence_detail", "0x9bb908", "0x9bb920"),
            ("concrete_symbol", "closure#1", "closure#2"),
            ("concrete_symbol", " as core::ops", "::{closure#0} as core::ops"),
        ):
            bad = shim.copy()
            bad[idx[key]] = bad[idx[key]].replace(old, new)
            self.assertNotEqual(shim, bad)
            with self.subTest(key=key), mock.patch.object(fc, "indexed_rows", return_value=(idx, [bad])):
                with self.assertRaises(ValueError):
                    fc.overlay_broker_worker([before.copy()])


class RegionPriority(unittest.TestCase):
    def test_region_only_fills_unassigned_families(self):
        for seed, opposing in ((gt.CLS_IMPL, gt.CLS_GDX), (gt.CLS_STD, gt.CLS_REAL)):
            rows = [dict(addr=hex(i * 16), cls=seed, sub="seed", layer="L1-location")
                    for i in range(max(32, gt.REGION_MIN))]
            rows.extend(dict(addr=hex(0x4000 + 16 * i), cls=opposing, sub="confirmed", layer=layer)
                        for i, layer in enumerate(("L2-struct", "L3-str")))
            assigned = copy.deepcopy(rows)
            rows.append(dict(addr="0x5000", cls=gt.CLS_UNK, sub="str-weak-game", layer="L3-str"))
            gt.apply_region_prior(rows, verbose=False)
            self.assertEqual(rows[:-1], assigned)
            self.assertEqual(rows[-1]["layer"], "L5-region")
            self.assertEqual(gt.family_of(rows[-1]), gt.family_of(rows[0]))


class GlobalEntryChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx, cls.starts, _ = gt.build_index(verbose=False)
        cls.rows = gt.checked_rows(gt.OUT, cls.starts)
        cls.cov = {int(r["addr"], 16): r for r in gt.read_cov()}
        cls.bnd = gt.read_boundary()

    def test_snapshot(self):
        args = argparse.Namespace(out=None, baseline=None, entries_baseline=None)
        self.assertEqual(gt.cmd_self_check(args), 0)

    def test_stream_and_event_methods_are_distinct_entries(self):
        for pc, owner, method in (
            (0x3d86a0, "GraphwarStreamBuffer", "read_event"),
            (0x3d89e0, "GraphwarStreamBuffer", "write_event"),
            (0x5041b0, "GraphwarEvent", "deserialize"),
            (0x504430, "GraphwarEvent", "make_new_connection_request_event"),
            (0x504500, "GraphwarEvent", "serialize"),
        ):
            r = self.rows[pc]
            self.assertEqual((r["cls"], r["sub"], r["layer"]), (gt.CLS_IMPL, "entry:no-loc", "L6-entry"))
            self.assertTrue(r["name"].endswith(f"::{owner}::{method}"))
            self.assertNotIn(pc, self.cov)

    def test_set_and_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "part.tsv"
            r = self.rows[self.starts[0]]
            for values in ([r], [r, r], [r, {**r, "addr": "0xabcdef"}]):
                gt.write_tsv(values, path)
                with self.assertRaises(ValueError):
                    gt.checked_rows(path, self.starts[:2])
            gt.write_tsv([r], path)
            path.write_text(path.read_text().rstrip("\n") + "\tbogus\n")
            with self.assertRaisesRegex(ValueError, "列数"):
                gt.checked_rows(path, self.starts[:1])

    def test_ledger(self):
        for address, invalid in (
                (0x4eb86a, {"name": "math_function::MathFunction::add_offset"}),
                (0x4ebbe0, {"sub": "F2"}),
                (0x4ebb68, {"cls": gt.CLS_UNK}),
                (0x4eb94b, {"layer": "L4-prop"}),
                (0x4eb920, {"attributed": "hard"})):
            rows = {**self.rows, address: {**self.rows[address], **invalid}}
            with self.subTest(address=hex(address)), self.assertRaises(ValueError):
                gt.check_hard(rows, self.cov, self.bnd)

    def test_campaign_callbacks(self):
        rows = fc.load_boundary()
        by_pc = {r["addr"]: r for r in rows}
        self.assertTrue(by_pc["0x4a91b0"]["name"].endswith("::setup_level_0"))
        fc.overlay_campaign(rows)
        name = by_pc["0x4a91b0"]["name"]
        self.assertTrue(name.endswith("::setup_level_16::{{closure}}"))
        self.assertEqual(self.rows[0x4a91b0]["name"], name)
        self.assertEqual(sum(r["name_src"] == fc.CAMPAIGN_SRC for r in rows), 8)
        self.assertEqual({a for a, r in self.rows.items() if r["layer"] == "L6-callback"},
                         {0x466c20, 0x49f360, 0x49fe80, 0x4a12f0, 0x4a2410, 0x4a2da0})
        for pc, row in self.rows.items():
            if row["layer"] == "L6-callback":
                self.assertNotIn(pc, self.cov)
                self.assertEqual((row["cls"], row["sub"]), (gt.CLS_OTHER, "closure-in-fn"))

    def test_level_adapters_use_the_callers_two_boxes(self):
        shims = gt.level_shims
        entries = shims.entries(self.ctx)
        self.assertEqual(set(entries), {pc for pc, r in self.rows.items() if r["layer"] == "L6-level-once"})
        self.assertIn("::setup_level_15::{closure#1}::", entries[0x4af550]["name"])
        self.assertIn("terrain 6,8,10,13,15,17,18,19，", entries[0x4af5b0]["evid"])
        self.assertIn("::generate_level::{closure#0}::", entries[0x47ae60]["name"])
        for offset, wrong in ((24, 0x4af560), (32, 0x4a5e80)):
            with mock.patch.dict(self.ctx.rel, {0x95d0c0 + offset: wrong}), self.assertRaises(ValueError):
                shims.entries(self.ctx)
        with mock.patch.dict(self.ctx.rel, {0xdeadbeef: 0x4af550}), self.assertRaises(ValueError):
            shims.entries(self.ctx)
        rows = shims.read(shims.ROOT / "campaign_callbacks.tsv")
        rows[30]["linux_call"] = rows[32]["linux_call"]
        with self.assertRaises(ValueError):
            shims.linux(self.ctx, rows)

    def test_button_tables(self):
        self.assertEqual({pc for pc, r in self.rows.items() if r["layer"] == "L6-once"},
                         {0x3b6e90, 0x4008a0, 0x4d9470})
        for pc in (0x4d97d0, 0x4d90e0):
            self.assertNotIn(pc, self.rows)
        for pc in (0x4d1f10, 0x4d2f70, 0x4d2600):
            self.assertTrue(self.cov[pc]["name"].endswith("::ready::{{closure}}"))
        groups = fc.button_callbacks()
        android = {r["android_addr"]: [r] for r in gt.read_tsv(gt.DENOM_TSV)}
        # Two callbacks in the same parent, with the same capture size.
        axis, function = groups[6:8]
        for field in ("linux_once", "linux_body", "linux_vt", "android_body", "capture_bytes"):
            with self.subTest(field=field):
                other = "16" if field == "capture_bytes" else function[field]
                altered = [{**axis, field: other}, *groups[:6], *groups[7:]]
                with self.assertRaises(ValueError):
                    gt.button_entries(self.ctx, self.starts, self.cov, android, altered)

    def test_input_host_is_not_the_native_insertion_method(self):
        source = "src/graphwar_function_input.rs"
        model = "re/scaffold/graphwar_function_input_model.rs"
        # Recreate the same-name collision only in this test. observed_entries scans src/ alone.
        methods = fc.scan_file(source)[0] + fc.scan_file(model)[0]
        for method in ("insert_text_at_caret", "move_caret_end"):
            def hits(kind):
                return gt.entry_bodies(methods, "GraphwarFunctionInput", method, kind)
            actual, = hits("no-loc:inherent")
            proxy, = hits("no-loc:trait")
            self.assertEqual(actual.impl_trait, "")
            self.assertEqual(proxy.impl_trait, "FunctionInputHost")
            self.assertEqual((actual.file, proxy.file), (source, model))
            self.assertCountEqual(hits("has-game-loc"), [actual, proxy])
            self.assertEqual(gt.entry_bodies([proxy], actual.impl_type, method, "no-loc:inherent"), [])
            self.assertEqual(gt.entry_bodies([actual] * 2, actual.impl_type, method, "no-loc:inherent"),
                             [actual, actual])
        gui, = gt.entry_bodies(methods, "GraphwarFunctionInput", "gui_input", "no-loc:trait")
        self.assertEqual((gui.file, gui.impl_trait), (source, "ILineEdit"))
        self.assertEqual(self.rows[0x4FEDC0]["sub"], "entry:no-loc")
        for pc in (0x4FEFD5, 0x4FF11C):
            self.assertEqual(self.rows[pc]["sub"], "dup:ghidra-split")

    def test_shared_collector(self):
        self.assertEqual(self.rows[0x3bf230]["cls"], gt.CLS_STD)
        self.assertEqual(self.rows[0x455660]["sub"], "entry:no-loc")
        queries = gt.read_tsv(gt.QUERIES)
        for altered in (queries[1:], [queries[1], *queries[1:]],
                        [{**queries[0], "visits": "0"}, *queries[1:]],
                        [{**queries[0], "owner": queries[1]["owner"]}, *queries[1:]],
                        [{**queries[0], "caller": queries[1]["caller"]}, *queries[1:]]):
            with self.assertRaises(ValueError):
                gt.ownership_collector(self.ctx, altered)

    def test_trajectory_collectors(self):
        sites = gt.function_collectors.linux_sites(self.ctx)
        self.assertEqual(set(sites), {0x3be540, 0x3bf620})
        for start, name in sites.items():
            row = self.rows[start]
            self.assertEqual((row["cls"], row["layer"]), (gt.CLS_STD, "L6-collect"))
            self.assertIn(f"GraphwarFunctionManager::{name} 的", row["evid"])
            with mock.patch.dict(gt.function_collectors.DIGESTS, {start: "0" * 64}), self.assertRaises(ValueError):
                gt.function_collectors.linux_sites(self.ctx)
        calls, rips = self.ctx.index()[:2]
        for table, pc in [(calls, 0x456df0), (calls, 0x3bf620), (rips, 0x9bac98)]:
            with mock.patch.dict(table, {pc: []}), self.assertRaises(ValueError):
                gt.function_collectors.linux_sites(self.ctx)

    def test_campaign_collector_requires_all_five_callers(self):
        pc = gt.target_collectors.validate(self.ctx)
        row = self.rows[pc]
        self.assertEqual((row["cls"], row["layer"]), (gt.CLS_STD, "L6-collect"))
        self.assertIn("GraphwarLevelManager", row["evid"])
        calls = self.ctx.index()[0]
        for site in gt.target_collectors.SITES.values():
            with mock.patch.dict(calls, {pc: set(calls[pc]) - {site}}), self.assertRaises(ValueError):
                gt.target_collectors.validate(self.ctx)

    def test_turn_list_collector_needs_the_player_query_and_both_wrappers(self):
        pc = gt.turn_lists.validate(self.ctx)
        row = self.rows[pc]
        self.assertEqual((row["cls"], row["layer"]), (gt.CLS_STD, "L6-collect"))
        self.assertIn("GraphwarTurnData::get_current_turn_players", row["evid"])
        calls, refs, _ = self.ctx.index()
        for table, key in ((calls, pc), (refs, 0x9bbec8), (refs, 0x9bacb8)):
            with mock.patch.dict(table, {key: []}), self.assertRaises(ValueError):
                gt.turn_lists.validate(self.ctx)

    def test_mutation_collector_and_drop(self):
        expected = gt.mutation_sites.validate(self.ctx)
        actual = {pc: row["name"] for pc, row in self.rows.items() if row["layer"] == "L6-mutation"}
        self.assertEqual(actual, expected)
        calls = self.ctx.index()[0]
        for pc in expected:
            with mock.patch.dict(calls, {pc: list(calls[pc])[1:]}), self.assertRaises(ValueError):
                gt.mutation_sites.validate(self.ctx)
            with mock.patch.dict(gt.mutation_sites.DIGESTS, {pc: "0" * 64}), self.assertRaises(ValueError):
                gt.mutation_sites.validate(self.ctx)

    def test_clap_setters_and_drop_glue(self):
        helpers = gt.startup_sites.argument_helpers
        calls = self.ctx.index()[0]
        self.assertEqual(set(helpers.ARCHIVED), set(helpers.NAMES) - {0x3c9280})
        for pc, name in helpers.NAMES.items():
            row = self.rows[pc]
            self.assertEqual((row["cls"], row["layer"], row["name"]), (gt.CLS_OTHER, "L6-startup", name))
            with mock.patch.dict(calls, {pc: calls[pc][1:]}), self.assertRaises(ValueError):
                gt.startup_sites.entries(self.ctx)
            end, _, sites = helpers.BOUNDS[pc]
            with mock.patch.dict(helpers.BOUNDS, {pc: (end, "0" * 64, sites)}), self.assertRaises(ValueError):
                gt.startup_sites.entries(self.ctx)

    def test_user_args_collectors(self):
        gt.startup_sites.entries(self.ctx)
        for pc, adapter in ((0x3c0030, "std::env::Args"), (0x3bfb50, "Chain<Once<String>, IntoIter<String>>")):
            row = self.rows[pc]
            self.assertEqual((row["cls"], row["layer"], row["sub"]), (gt.CLS_STD, "L6-startup", "spec-from-iter"))
            self.assertIn(adapter, row["name"])
            with mock.patch.dict(gt.startup_sites.ARGUMENT_DIGESTS, {pc: "f" * 64}), self.assertRaises(ValueError):
                gt.startup_sites.entries(self.ctx)
        for slot in (0x9baae8, 0x9ba8f0):
            with mock.patch.dict(self.ctx.rel, {slot: 0}), self.assertRaises(ValueError):
                gt.startup_sites.entries(self.ctx)

    def test_line_collector(self):
        row = self.rows[0x3bf010]
        self.assertEqual((row["cls"], row["layer"]), (gt.CLS_STD, "L6-collect"))
        self.assertIn("FunctionDrawer::get_all_functions 的", row["evid"])
        gt.line_collector.verify_site(self.ctx)
        with mock.patch.object(gt.line_collector, "DIGEST", "0" * 64), self.assertRaises(ValueError):
            gt.line_collector.verify_site(self.ctx)
        calls = self.ctx.index()[0]
        for pc in [0x3bf010, 0x498b70]:
            with mock.patch.dict(calls, {pc: []}), self.assertRaises(ValueError):
                gt.line_collector.verify_site(self.ctx)

    def test_retain_specializations(self):
        entries = gt.read_tsv(gt.retain_sites.OUT, False)
        actual = gt.retain_entries(self.ctx, self.starts, self.cov, entries)
        self.assertEqual({a for a, r in self.rows.items() if r["layer"] == "L6-retain"}, set(actual))
        for address, r in actual.items():
            self.assertEqual(r["cls"], gt.CLS_STD)
            self.assertEqual(r["sub"] == "spec-retain-predicate", address == 0x3cb080)
        changed = [entries[1:], entries + entries[:1]]
        for key, value in (("linux_visits", "0"), ("wrapper", "predicate"),
                           ("container", "Vec<u32>"), ("parent", entries[-1]["parent"]),
                           ("end", entries[-1]["end"]), ("mac_slices", "4")):
            changed.append([{**entries[0], key: value}, *entries[1:]])
        for rows in changed:
            with self.assertRaises(ValueError):
                gt.retain_entries(self.ctx, self.starts, self.cov, rows)

    def test_cyclic_sites_and_shared_bodies(self):
        entries = gt.read_tsv(gt.cyclic_sites.OUT, False)
        actual = gt.cyclic_entries(self.ctx, self.starts, self.cov, entries)
        self.assertEqual({a for a, r in self.rows.items() if r["layer"] == "L6-cyclic"}, set(actual))
        self.assertEqual(len(actual), 13)
        self.assertEqual({row["sub"] for row in actual.values()}, {"spec-rc"})
        self.assertEqual(len([r for r in entries if r["linux"] == "0x522890"]), 6)
        self.assertIn("GraphwarSoldierManager", actual[0x522890]["evid"])
        self.assertIn("0x517b9f", actual[0x5236e0]["evid"])
        self.assertIn("0x4510af", actual[0x5236e0]["evid"])
        bad = [entries[1:], entries + entries[:1]]
        for key, value in (("caller", "0x1"), ("owner", "GraphwarRankManager"),
                           ("module", "graphwar_rank_manager"), ("closure", "1"),
                           ("android_aliases", "6"), ("allocation", "68"),
                           ("2.0.60_arm64", "0x1>0x2:68")):
            bad.append([{**entries[0], key: value}, *entries[1:]])
        for rows in bad:
            with self.assertRaises(ValueError):
                gt.cyclic_entries(self.ctx, self.starts, self.cov, rows)

    def test_turn_key_aliases_and_table(self):
        entries = gt.read_tsv(gt.turn_sites.OUT, False)
        actual = gt.turn_entries(self.ctx, self.starts, self.cov, entries)
        self.assertEqual({a for a, r in self.rows.items() if r["layer"] == "L6-turn"}, set(actual))
        self.assertEqual(set(actual), {0x3bea40, 0x4433a0, 0x490970})
        for field, value in (("caller", "0x4737a0"), ("role", entries[1]["role"]),
                             ("android_bl", entries[1]["android_bl"]), ("linux_visits", "0"),
                             ("mac_direct", "4")):
            wrong = [{**entries[0], field: value}, *entries[1:]]
            with self.assertRaises(ValueError):
                gt.turn_entries(self.ctx, self.starts, self.cov, wrong)
        with mock.patch.dict(self.ctx.rel, {0x9bba60: 0x3bea40}):
            with self.assertRaises(ValueError):
                gt.turn_entries(self.ctx, self.starts, self.cov, entries)

    def test_panic_hook(self):
        android = {r["android_addr"]: [r] for r in gt.read_tsv(gt.DENOM_TSV)}
        actual = gt.panic_entries(self.ctx, self.starts, self.cov, android)
        self.assertEqual({pc for pc, r in self.rows.items() if r["layer"] == "L6-panic"}, set(actual))
        self.assertEqual({pc: r["sub"] for pc, r in actual.items()}, {
            0x4b8fe0: "closure-in-fn", 0x4d8960: "vtable-shim", 0x4d899c: "dup:ghidra-split"})
        for pc in (0x44e6f0, 0x4b8bd0):
            self.assertEqual(self.rows[pc]["sub"], "entry:no-loc")
        for slot in (0x95e678, 0x95e680, 0x95e688, 0x9bb910):
            with mock.patch.dict(self.ctx.rel, {slot: 0x4b8bd0}), self.assertRaises(ValueError):
                gt.panic_entries(self.ctx, self.starts, self.cov, android)
        android["0x4bf058"][0]["src_fn_group"] = "backtracer::wrong"
        with self.assertRaises(ValueError):
            gt.panic_entries(self.ctx, self.starts, self.cov, android)

    def test_parser(self):
        actual = gt.parser_entries(self.ctx, self.starts, self.cov)
        self.assertEqual({a for a, r in self.rows.items() if r["layer"] == "L6-parser"}, set(actual))
        self.assertEqual({a for a, r in actual.items() if r["cls"] == gt.CLS_STD}, {0x3bf430, 0x3bdc10})
        self.assertEqual({a for a, r in actual.items() if r["sub"] == "drop-glue"}, {0x3c7cb0, 0x501560})
        for change in (mock.patch.dict(gt.parser_sites.SITES, {0x501560: (0x4edcad,)}),
                       mock.patch.dict(self.ctx.rel, {0x9bba60: 0x3bdc10}),
                       mock.patch.dict(self.cov, {0x3bf430: self.cov[0x4ed670]})):
            with change, self.assertRaises(ValueError):
                gt.parser_entries(self.ctx, self.starts, self.cov)

    def test_grid_insertions(self):
        grid = gt.grid_sites
        names = grid.validate(self.ctx)
        for a, layer, calls in ((0x43fd40, "L6-audit194-g5", 1), (0x440280, "L6-grid", 1),
                                (0x4421a0, "L6-grid", 4)):
            r = self.rows[a]
            self.assertEqual((r["name"], r["layer"], r["cls"], r["sub"]),
                             (names[a], layer, gt.CLS_STD, "spec-hash"))
            self.assertEqual(int(r["callers"]), calls)
        with mock.patch.dict(grid.CALLS, {grid.SEEN: grid.CALLS[grid.SEEN][1:]}):
            with self.assertRaisesRegex(ValueError, "call sites"):
                grid.validate(self.ctx)
        with mock.patch.dict(grid.EXTENTS, {grid.RESULT: 0x210}):
            with self.assertRaisesRegex(ValueError, "extent"):
                grid.validate(self.ctx)

    def test_contact_sort_and_hash(self):
        entries = gt.read_tsv(gt.contact_sites.OUT, False)
        actual = gt.contact_entries(self.ctx, self.starts, self.cov, entries)
        self.assertEqual({a for a, r in self.rows.items() if r["layer"] == "L6-contact"}, set(actual))
        self.assertEqual(len(actual), 10)
        self.assertEqual(actual[0x43e390]["sub"], "spec-hash")
        self.assertEqual(actual[0x460720]["sub"], "spec-sort")
        changed = [entries[1:], entries + entries[:1]]
        for key, value in (("sites", "0x41c3ae"), ("slot", "0x9bac98"), ("contact_visits", "0"),
                           ("symbol", entries[-1]["symbol"]), ("all_sites", "3"), ("mac_slices", "7")):
            changed.append([{**entries[0], key: value}, *entries[1:]])
        for rows in changed:
            with self.assertRaises(ValueError):
                gt.contact_entries(self.ctx, self.starts, self.cov, rows)
        with mock.patch.dict(self.ctx.rel, {0x9bace0: 0x41acb0}):
            with self.assertRaises(ValueError):
                gt.contact_entries(self.ctx, self.starts, self.cov, entries)

    def test_additional_subscriber_slots(self):
        entries = gt.read_tsv(gt.SUBSCRIBERS, False)
        android = {r["android_addr"]: [r] for r in gt.read_tsv(gt.DENOM_TSV)}
        actual = gt.subscriber_entries(self.ctx, self.starts, self.cov, android, entries)
        self.assertEqual({pc for pc, r in self.rows.items() if r["layer"] == "L6-subscriber"}, set(actual))
        self.assertEqual(len(actual), 11)
        self.assertIn("0x956fc8/0x956ff0", actual[0x45ac70]["evid"])
        self.assertNotIn(0x3dcb90, actual)
        for index, key in ((0, "linux_vt"), (0, "linux_weak"), (1, "linux_target"),
                           (4, "consumer"), (5, "ordinal"), (7, "android_target"),
                           (10, "argument"), (12, "target")):
            mutated = copy.deepcopy(entries)
            mutated[index][key] = entries[2][key]
            self.assertNotEqual(entries[index][key], mutated[index][key])
            with self.subTest(key=key), self.assertRaises(ValueError):
                gt.subscriber_entries(self.ctx, self.starts, self.cov, android, mutated)

    def test_manager_callbacks(self):
        entries = fc.manager_callbacks()
        android = {r["android_addr"]: [r] for r in gt.read_tsv(gt.DENOM_TSV)}
        actual = gt.manager_entries(self.ctx, self.starts, self.cov, android, entries)
        self.assertEqual({pc for pc, r in self.rows.items() if r["layer"] == "L6-manager"}, set(actual))
        self.assertEqual({pc for pc, r in actual.items() if r["sub"] == "vtable-shim"}, {0x520020})
        self.assertEqual(len(actual), 47)
        for p, method in ((0x465870, "handle_entity_removed_event"), (0x4782f0, "send_all_info_events"),
                          (0x4783f0, "handle_entity_removed_event")):
            self.assertEqual(self.cov[p]["name_src"], fc.MANAGER_SRC)
            self.assertEqual(self.cov[p]["name"].split("::")[-1], method)
        for key in ("linux_vt", "linux_body", "linux_once", "linux_weak", "linux_target", "target",
                    "consumer", "ordinal", "takes_event", "android_body"):
            changed = {**entries[0], key: entries[1 if key == "ordinal" else 2][key]}
            self.assertNotEqual(changed, entries[0], key)
            with self.subTest(key=key), self.assertRaises(ValueError):
                gt.manager_entries(self.ctx, self.starts, self.cov, android, [changed, *entries[1:]])
        # A table swap leaves the number of unique vtables unchanged.
        swapped = copy.deepcopy(entries)
        a, b = swapped[:2]
        a["linux_vt"], b["linux_vt"] = b["linux_vt"], a["linux_vt"]
        with self.assertRaises(ValueError):
            gt.manager_entries(self.ctx, self.starts, self.cov, android, swapped)

    def test_weak_callbacks(self):
        entries = gt.read_tsv(gt.WEAK_CALLBACKS, False)
        android = {r["android_addr"]: [r] for r in gt.read_tsv(gt.DENOM_TSV)}
        actual = gt.weak_entries(self.ctx, self.starts, self.cov, android, entries)
        self.assertEqual({a for a, r in self.rows.items() if r["layer"] == "L6-weak"}, set(actual))
        self.assertEqual({a for a, r in actual.items() if r["sub"] == "dup:ghidra-split"},
                         {0x4d91b2, 0x4d9206, 0x4d8cdf})
        self.assertNotIn(0x4d9480, actual)
        self.assertEqual(len(actual), 10)
        for key in ("linux_vt", "linux_body", "linux_once", "consumer", "ordinal"):
            mutated = [{**entries[0], key: entries[1][key]}, *entries[1:]]
            with self.subTest(key=key), self.assertRaises(ValueError):
                gt.weak_entries(self.ctx, self.starts, self.cov, android, mutated)

    def test_replay_click(self):
        rows = {pc: r for pc, r in self.rows.items() if r["layer"] == "L6-replay"}
        self.assertEqual({pc: row["sub"] for pc, row in rows.items()},
                         {0x4c69a0: "closure-in-fn", 0x4d9140: "vtable-shim"})
        entry, = gt.read_tsv(gt.REPLAY_CALLBACK, False)
        android = {r["android_addr"]: [r] for r in gt.read_tsv(gt.DENOM_TSV)}
        for key, value in (("method", "process"), ("android_caller", "0x4cadfc"),
                           ("linux_vt", "0x95f148"), ("linux_body", "0x4d9140"),
                           ("capture_bytes", "48"), ("ordinal", "1")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                gt.replay_entries(self.ctx, self.starts, self.cov, android, [{**entry, key: value}])

    def test_drawer_tables(self):
        rows = {pc: r for pc, r in self.rows.items() if r["layer"] == "L6-drawer"}
        self.assertEqual(set(rows), {0x4b8210, 0x4b8010, 0x4d8e30, 0x4d94f0, 0x500470,
                                     0x4fffb0, 0x4b4990, 0x4d8b00})
        for pc, item in rows.items():
            self.assertNotIn(pc, self.cov)
            role = "closure-in-fn" if pc in (0x4b8210, 0x4b8010, 0x4b4990) else "vtable-shim"
            self.assertEqual((item["cls"], item["sub"]), (gt.CLS_OTHER, role))
            if pc in (0x4b4990, 0x4d8b00):
                self.assertEqual(item["evid"].count("0x4b4130 "), 6)
                self.assertIn("pos_info_event", item["evid"])
                self.assertIn("hat_graphics_info_event", item["evid"])
            if pc in (0x4b8210, 0x4d8e30):
                for name in ("add", "destroy"):
                    self.assertIn(name + "_obstacle_event", item["evid"])
        self.assertEqual(self.cov[0x4e2d50]["name_src"], fc.DRAWER_SRC)
        entries = fc.drawer_callbacks()
        android = {r["android_addr"]: [r] for r in gt.read_tsv(gt.DENOM_TSV)}
        for col, replacement in (("linux_vt", entries[1]["linux_vt"]),
                                 ("linux_body", "0x4b8010"), ("android_body", "0x407688"),
                                 ("android_caller", "0x43d294"), ("capture_bytes", "16")):
            with self.subTest(col=col), self.assertRaises(ValueError):
                gt.drawer_entries(self.ctx, self.starts, self.cov, android,
                                  [{**entries[0], col: replacement}, *entries[1:]])

    def test_proxy_group(self):
        self.assertEqual(self.rows[0x515320]["sub"], "entry:no-loc")
        for pc in (0x5153f0, 0x520100):
            self.assertEqual(self.rows[pc]["sub"], "F1")
        original = gt.read_tsv

        def broken(path, *args, **kwargs):
            values = original(path, *args, **kwargs)
            if path == gt.DENOM_TSV:
                child, = [r for r in values if r["android_addr"] == "0x407688"]
                child["src_fn_group"] = "different::method"
            return values

        with mock.patch.object(gt, "read_tsv", broken), self.assertRaisesRegex(ValueError, "0x515320"):
            gt.observed_entries(self.ctx, self.starts, self.cov)

    def test_callback_wrong_slot_or_owner(self):
        original = fc.read_rows
        for field, value in (("linux", "0x49e650"), ("role", "terrain"),
                             ("symbol_level", "0"), ("linux_call", "0x499db5")):
            def changed(path):
                rows = original(path)
                if path == "fixtures/campaign_callbacks.tsv":
                    for row in rows[1:]:
                        if row[:2] == ["16", "layout"]:
                            row[rows[0].index(field)] = value
                return rows

            with self.subTest(field=field), mock.patch.object(fc, "read_rows", changed):
                with self.assertRaises(ValueError):
                    fc.campaign_callbacks()

    def test_trait_method_owner(self):
        def draw(header):
            lines = [header + " {", "    fn draw(&mut self) {}", "}"]
            path = Path(gt.REPO_ROOT) / "src/function_drawer.rs"
            index = {"function_drawer": [(str(path), 2, lines[1])]}
            with mock.patch.object(gt, "_denom_read_src", return_value=lines):
                return gt._denom_typed_lookup("function_drawer", "FunctionDrawer", "draw", index, index)

        self.assertEqual(draw("impl FunctionDrawer"), ("own-module", "src/function_drawer.rs:2"))
        for header in ("impl FunctionDrawerCore", "impl godot::classes::IControl for FunctionDrawer",
                       "impl IControl for Other", "impl Other for FunctionDrawer"):
            self.assertEqual(draw(header), ("missing", ""))

    def test_fde_and_symbol(self):
        source = gt.read_tsv(gt.ENTRIES)
        read = gt.read_tsv
        for field, value, reason in (
                ("linux", "0x3c2531", "FDE"), ("end", "0x3c2bb8", "FDE"),
                ("hard", "0x3c2530", "交集"), ("owner", "X", "Android"),
                ("android", source[1]["android"], "重复"),
                ("probe", "tools/missing_probe.py", "执行证据")):
            entries = copy.deepcopy(source)
            entries[0][field] = value

            def changed(path, *args):
                return entries if path == gt.ENTRIES else read(path, *args)

            with self.subTest(field=field), mock.patch.object(gt, "read_tsv", changed):
                with self.assertRaisesRegex(ValueError, reason):
                    gt.observed_entries(self.ctx, self.starts, self.cov)

    def test_waveb_verified_entries(self):
        actual = gt.observed_entries(self.ctx, self.starts, self.cov)
        for pc, suffix in (
            (0x4581d0, "::_::get_global_server_address"),
            (0x4b3ff0, "::EntityDrawer::init"),
            (0x4c4ba0, "::GraphwarSetupControl::on_visibility_change"),
            (0x4f8770, "::GraphwarPlayerScreenControl::new"),
            (0x501d50, "::TimeProbe::drop"),
        ):
            r = actual[pc]
            self.assertEqual((r["cls"], r["sub"], r["layer"]), (gt.CLS_IMPL, "entry:no-loc", "L6-entry"))
            self.assertTrue(r["name"].endswith(suffix))
        source = gt.read_tsv(gt.ENTRIES, False)
        read = gt.read_tsv
        rogue = copy.deepcopy(source)
        rogue[0]["android"] = "—"
        with mock.patch.object(gt, "read_tsv", lambda p, *a: rogue if p == gt.ENTRIES else read(p, *a)):
            with self.assertRaisesRegex(ValueError, "允许清单"):
                gt.observed_entries(self.ctx, self.starts, self.cov)
        calls, _, _ = self.ctx.index()
        with mock.patch.dict(calls, {0x4f8770: []}):
            with self.assertRaisesRegex(ValueError, "调用点"):
                gt.observed_entries(self.ctx, self.starts, self.cov)

    def test_timers_share_one_counted_drop(self):
        copies = {pc for pc, r in self.rows.items() if r["layer"] == "L6-time"}
        self.assertEqual(copies, {0x3e6750, 0x45f530, 0x4da730})
        for pc in copies:
            row = self.rows[pc]
            self.assertEqual((row["cls"], row["sub"]), (gt.CLS_OTHER, "drop-glue"))
            self.assertEqual(row["name"], "core::ptr::drop_in_place<graphwarrust::time_probe::TimeProbe>")
        owners = {pc for pc, r in self.rows.items() if "TimeProbe" in r["name"] and r["cls"] == gt.CLS_IMPL}
        self.assertEqual(owners, {0x501d50})

    def test_timer_normalization_retains_targets_and_flag_offset(self):
        read = self.ctx.read
        # Change the elapsed GOT target, flag field, or unwind call target.
        for index in (0x10, 0x50, 0xd8):
            def changed(addr, size):
                data = read(addr, size)
                if addr != 0x45f530 or size != 0xdc:
                    return data
                return data[:index] + bytes([data[index] ^ 1]) + data[index + 1:]

            with self.subTest(index=index), mock.patch.object(self.ctx, "read", changed):
                with self.assertRaisesRegex(ValueError, "TimeProbe drop copy at 0x45f530"):
                    gt.time_probe_sites.validate(self.ctx)

    def test_button_ready_and_nan_comparisons(self):
        # ASCII NAN as an integer coincides with the last byte of a lea.
        target = int.from_bytes(b"NAN", "little")
        _, _, immediates = self.ctx.index()
        sites = immediates[target]
        self.assertEqual(set(sites), {0x92bc91, 0x92c8cf})
        for pc in sites:
            self.assertTrue(gt.comparison_immediate(self.ctx, pc, target))
            self.assertFalse(gt.comparison_immediate(self.ctx, pc, target + 1))
        # Leave both comparisons in place and introduce an additional branch
        # to the very same byte. The comparisons cannot mask the branch.
        pc = 0x92bcc0
        branch = b"\xe9" + (target - pc - 5).to_bytes(4, 'little', signed=True)
        read = self.ctx.read
        with mock.patch.dict(immediates, {target: [*sites, pc]}), mock.patch.object(
                self.ctx, 'read', side_effect=lambda p, n: branch if p == pc else read(p, n)):
            self.assertFalse(gt.comparison_immediate(self.ctx, pc, target))
            with self.assertRaisesRegex(ValueError, "0x4e3f20.*外部跳转"):
                gt.observed_entries(self.ctx, self.starts, self.cov)

    def test_independent_entry_and_positive_control(self):
        with mock.patch.dict(self.ctx.rel, {0x9bac98: 0}):
            with self.assertRaisesRegex(ValueError, "正对照"):
                gt.observed_entries(self.ctx, self.starts, self.cov)
        with mock.patch.dict(self.ctx.rel, {0xdead: 0x4eb94b}):
            with self.assertRaisesRegex(ValueError, "重定位"):
                gt.observed_entries(self.ctx, self.starts, self.cov)

    def test_count_once(self):
        for a, cls in ((0x4ec160, gt.CLS_IMPL), (0x4eb9d0, gt.CLS_OTHER)):
            altered = {**self.rows, a: {**self.rows[a], "cls": cls}}
            with self.assertRaisesRegex(ValueError, "代表"):
                gt.check_representatives(altered)

    def test_no_control_spill(self):
        a = self.starts[0]
        old = {**self.rows, a: {**self.rows[a], "evid": "unrelated"}}
        with self.assertRaisesRegex(ValueError, "差集"):
            gt.check_control(self.rows, old, set())
        with self.assertRaisesRegex(ValueError, "差集"):
            gt.check_control(self.rows, self.rows, {a})


class CallAttributionAndCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx, cls.starts, cls.data = gt.build_index(verbose=False)
        cls.starts_set = set(cls.starts)
        cls.rows = gt.checked_rows(gt.OUT, cls.starts)
        # Build exact instruction boundaries for the few FDEs exercised in boundary/interior tests.
        md = gt.Cs(gt.CS_ARCH_X86, gt.CS_MODE_64)
        cls.valid_sample_insns = set()
        for addr in (0x37b940, 0x37cb00, 0x37cd20, 0x4eb9d0, 0x5085c0, 0x513ec0,
                     0x64d4a0, 0x64d580, 0x64e900, 0x7a0a80):
            lo, hi = cls.ctx.fde_extent(addr)
            for ins in md.disasm(cls.ctx.read(lo, hi - lo), lo):
                cls.valid_sample_insns.add(ins.address)
        for no_fde in (0x64e360, 0x64e367, 0x64e3e0, 0x64e3e7, 0x64e400,
                       0x94ea98, 0x94eaf8, 0x94eb50, 0x94eb70):
            cls.valid_sample_insns.add(no_fde)

    def test_0x94eb70_fstat64_wrapper_direct_indirect_and_legacy_traceability(self):
        row = self.rows[0x94eb70]
        self.assertEqual(row["callers"], "0")
        self.assertEqual(row["caller_fns"], "0")
        self.assertEqual(row["indirect_callers"], "3")
        self.assertEqual(row["indirect_caller_fns"], "3")
        self.assertEqual(row["callers_legacy"], "1571")
        self.assertEqual(row["slots"], "1")
        self.assertEqual(row["size"], "0x14")

        self.assertEqual(self.data["callers"].get(0x94eb70, []), [])
        self.assertEqual(self.data["direct_call_sites"].get(0x94eb70, []), [])
        self.assertEqual(self.data["direct_caller_fns"].get(0x94eb70, []), [])
        self.assertEqual(
            self.data["indirect_call_sites"][0x94eb70],
            [
                (0x905120, 0x905196, 0x9bf6e8, "call"),
                (0x907370, 0x9074f9, 0x9bf6e8, "call"),
                (0x90b0f0, 0x90b24d, 0x9bf6e8, "call"),
            ],
        )
        self.assertEqual(self.data["indirect_caller_fns"][0x94eb70], [0x905120, 0x907370, 0x90b0f0])
        self.assertEqual(len(self.data["legacy_callers"][0x94eb70]), 1571)
        self.assertEqual(
            self.data["legacy_clamped_breakdown"][0x94eb70],
            {
                "cross_section:__lcxx_override": 39,
                "plt": 1526,
                "unmapped_mid_insn": 6,
            },
        )

        # Sibling libc_nonshared stat64 wrapper 0x94eb50 via GOT 0x9bf810
        row_stat = self.rows[0x94eb50]
        self.assertEqual((row_stat["callers"], row_stat["caller_fns"], row_stat["callers_legacy"]), ("0", "0", "0"))
        self.assertEqual((row_stat["indirect_callers"], row_stat["indirect_caller_fns"]), ("3", "3"))
        self.assertEqual(
            self.data["indirect_call_sites"][0x94eb50],
            [
                (0x9068a0, 0x906972, 0x9bf810, "call"),
                (0x908920, 0x908a0b, 0x9bf810, "call"),
                (0x9127a0, 0x91280d, 0x9bf810, "call"),
            ],
        )

        # Positive GOT control 0x9bac98 -> 0x3c2530
        self.assertEqual(self.data["callers"].get(0x3c2530, []), [])
        self.assertEqual(
            self.data["indirect_call_sites"][0x3c2530],
            [
                (0x3c2bc0, 0x3c30c1, 0x9bac98, "call"),
                (0x3e2830, 0x3e2d35, 0x9bac98, "call"),
            ],
        )

    def test_out_of_range_and_cross_section_targets_not_clamped(self):
        # .plt targets must never be attributed to 0x94eb70 or any .text funcstart
        for plt_va in (0x94ecb0, 0x94ecd0, 0x94f010, 0x94f020):
            owner, kind, sec = gt.resolve_call_target(self.ctx, self.starts_set, plt_va, self.valid_sample_insns)
            self.assertIsNone(owner, hex(plt_va))
            self.assertEqual((kind, sec), ("plt", ".plt"))

        # __lcxx_override targets must never be attributed to 0x94eb70
        for ov_va in (0x94eb90, 0x94ec10, 0x94eca0):
            owner, kind, sec = gt.resolve_call_target(self.ctx, self.starts_set, ov_va, self.valid_sample_insns)
            self.assertIsNone(owner, hex(ov_va))
            self.assertEqual((kind, sec), ("cross_section", "__lcxx_override"))

        # Non-executable section addresses must not be attributed
        rodata = self.ctx.elf.sec(".rodata")["addr"]
        owner, kind, sec = gt.resolve_call_target(self.ctx, self.starts_set, rodata, self.valid_sample_insns)
        self.assertIsNone(owner)
        self.assertEqual((kind, sec), ("cross_section", ".rodata"))

        # Section gap between .text end (0x94eb84) and __lcxx_override (0x94eb90), non-ALLOC low VAs,
        # plus bogus unmapped mid-instruction targets
        for bogus in (0x0, 0x10, 0x80, 0x94eb84, 0x94eb88, 0x248cdc64, 0x3f4710b1,
                      0xffffffffc0d5a600, 0xfffffffff0ca1b06, 0xfffffffff0cb46c6, 0xfffffffff0cce096):
            owner, kind, sec = gt.resolve_call_target(self.ctx, self.starts_set, bogus, self.valid_sample_insns)
            self.assertIsNone(owner, hex(bogus))
            self.assertEqual((kind, sec), ("unmapped", None))

        # Every key in callers / indirect_call_sites must be a genuine .text start in starts_set
        for table_name in ("callers", "direct_call_sites", "indirect_call_sites"):
            for target in self.data[table_name]:
                self.assertIn(target, self.starts_set, f"{table_name} has non-start {target:#x}")
                self.assertEqual(gt._sec_of(self.ctx, target), ".text")

    def test_function_gaps_missing_fdes_internal_splits_and_fde_boundaries(self):
        # 1. Missing FDE starts inside a Ghidra partition must NOT clamp to the preceding start
        for missing_fde in (0x37cbf0, 0x37ccb0, 0x37cd20, 0x37ce40, 0x45e8d0, 0x45eab0):
            owner, kind, sec = gt.resolve_call_target(self.ctx, self.starts_set, missing_fde, self.valid_sample_insns)
            self.assertIsNone(owner, hex(missing_fde))
            self.assertEqual((kind, sec), ("missing_fde_start", ".text"))
        self.assertEqual(self.rows[0x37cb00]["callers"], "77")
        self.assertEqual(self.rows[0x37cb00]["callers_legacy"], "221")
        self.assertEqual(self.data["legacy_clamped_breakdown"][0x37cb00], {"missing_fde_start": 144})

        # Interior valid instruction of a missing FDE (0x37cd20..0x37cd74) must NOT clamp to 0x37cb00
        inner_missing = sorted(a for a in self.valid_sample_insns if 0x37cd20 < a < 0x37cd74)[0]
        self.assertEqual(
            gt.resolve_call_target(self.ctx, self.starts_set, inner_missing, self.valid_sample_insns),
            (None, "missing_fde_interior", ".text"),
        )

        # 2. Function gaps, trimmed trailing int3 padding, no-FDE interior instructions, and
        #    exclusive FDE end boundary offsets
        no_fde_ranges = gt._build_no_fde_ranges(self.ctx, self.starts)
        self.assertIn((0x94eb50, 0x94eb65), no_fde_ranges)  # trailing 11x int3 at 0x94eb65..0x94eb6f trimmed
        self.assertIn((0x94eb70, 0x94eb84), no_fde_ranges)
        for gap_va in (
            0x37cbe5,  # exact exclusive FDE end of 0x37cb00..0x37cbe5
            0x94eb65,  # int3 padding between trimmed 0x94eb50..0x94eb65 and 0x94eb70
            0x64fae0,  # embedded .text ASCII banner 0x64fada..0x64fb40
        ):
            owner, kind, sec = gt.resolve_call_target(self.ctx, self.starts_set, gap_va, self.valid_sample_insns)
            self.assertIsNone(owner, hex(gap_va))
            self.assertEqual((kind, sec), ("text_gap", ".text"))
            # Also verify without precomputed valid_insns
            self.assertEqual(gt.resolve_call_target(self.ctx, self.starts_set, gap_va), (None, "text_gap", ".text"))

        # Valid interior instructions of no-FDE functions map to their no-FDE parent; mid-insn bytes rejected
        for insn_va, want_parent in ((0x94eb54, 0x94eb50), (0x94eb71, 0x94eb70), (0x94eb74, 0x94eb70)):
            self.assertEqual(
                gt.resolve_call_target(self.ctx, self.starts_set, insn_va),
                (want_parent, "no_fde_interior_parent", ".text"),
            )
        for mid_no_fde in (0x94eb55, 0x94eb72):
            self.assertEqual(
                gt.resolve_call_target(self.ctx, self.starts_set, mid_no_fde),
                (None, "mid_insn_target", ".text"),
            )

        # 3. Genuine multi-entry asm entries inside FDEs resolve to themselves (with or without valid_insns)
        for entry_va in (0x64d4f0, 0x64d5fa, 0x64e921):
            owner, kind, sec = gt.resolve_call_target(self.ctx, self.starts_set, entry_va, self.valid_sample_insns)
            self.assertEqual((owner, kind, sec), (entry_va, "fde_interior_entry", ".text"))
            self.assertEqual(gt.resolve_call_target(self.ctx, self.starts_set, entry_va),
                             (entry_va, "fde_interior_entry", ".text"))
            self.assertEqual((self.rows[entry_va]["callers"], self.rows[entry_va]["caller_fns"]), ("1", "1"))
        # 0x65ea14 is a genuine multi-entry ring asm routine reached via direct tail-call jmp (callers=0)
        self.assertEqual(
            gt.resolve_call_target(self.ctx, self.starts_set, 0x65ea14),
            (0x65ea14, "fde_interior_entry", ".text"),
        )
        self.assertEqual((self.rows[0x65ea14]["callers"], self.rows[0x65ea14]["caller_fns"]), ("0", "0"))

        # 4. Mid-instruction Ghidra split (0x508685 = +2 inside 0x508683) and mid-insn FDE byte (0x508684)
        #    are rejected BOTH with and without valid_insns, and 0x508685's bogus call to 0x513fd2 is eliminated
        for mid_va in (0x508684, 0x508685):
            self.assertEqual(
                gt.resolve_call_target(self.ctx, self.starts_set, mid_va, self.valid_sample_insns),
                (None, "mid_insn_target", ".text"),
            )
            self.assertEqual(
                gt.resolve_call_target(self.ctx, self.starts_set, mid_va),
                (None, "mid_insn_target", ".text"),
            )
        self.assertEqual(self.rows[0x513fd2]["callers"], "0")
        self.assertEqual(self.rows[0x513fd2]["callers_legacy"], "1")
        self.assertEqual(self.data["legacy_clamped_breakdown"][0x513fd2], {"mid_insn_bogus_call": 1})

        # 5. Valid instruction boundary strictly inside an indexed FDE (not in starts) maps to FDE parent,
        #    even past an intermediate Ghidra split (0x7a0bcd inside 0x7a0a80..0x7a0e92); mid-insn byte rejected
        parent_insns = sorted(a for a in self.valid_sample_insns if 0x7a0bcd < a < 0x7a0e92)
        self.assertTrue(parent_insns)
        self.assertEqual(
            gt.resolve_call_target(self.ctx, self.starts_set, parent_insns[0], self.valid_sample_insns),
            (0x7a0a80, "fde_interior_parent", ".text"),
        )
        self.assertEqual(
            gt.resolve_call_target(self.ctx, self.starts_set, 0x7a0bcd, self.valid_sample_insns),
            (None, "mid_insn_target", ".text"),
        )

        # 6. False self-calls from swallowed missing FDEs eliminated (both host->swallowed and
        #    swallowed->host); real self-calls past split recovered
        self.assertEqual(self.data["funcs"][0x45e5d0]["self_calls"], 0)
        self.assertEqual(self.data["funcs"][0x5909c0]["self_calls"], 0)
        self.assertEqual(self.data["funcs"][0x7a0a80]["self_calls"], 2)
        self.assertEqual(self.rows[0x45e5d0]["layer"], "L6-v3-c134")
        self.assertEqual(self.rows[0x45e5d0]["cls"], "na:other")
        self.assertEqual(self.rows[0x45e5d0]["sub"], "drop-glue")
        self.assertEqual(self.rows[0x7a0a80]["layer"], "L2-struct")
        self_anomalies = set(self.data["legacy_self_call_anomalies"])
        for want_anom in (
            (0x5909c0, 0x590ba8, 0x5909c0, "swallowed_fde_calling_host"),
            (0x7ef1c0, 0x7ef621, 0x7ef1c0, "swallowed_fde_calling_host"),
            (0x838730, 0x83909f, 0x838730, "swallowed_fde_calling_host"),
        ):
            self.assertIn(want_anom, self_anomalies)
        # Internal-split self-calls on 0x4ec160 (18 inside splits + 1 sliced = 19 self-calls, 3 real external)
        self.assertEqual(self.data["funcs"][0x4ec160]["self_calls"], 19)
        self.assertEqual((self.rows[0x4ec160]["callers"], self.rows[0x4ec160]["caller_fns"]), ("3", "1"))
        self.assertEqual(self.rows[0x4ec160]["callers_legacy"], "21")
        self.assertEqual(self.data["legacy_clamped_breakdown"][0x4ec160], {"internal_split_self_call": 18})

        # 7. Real direct call 0x505cf9 -> 0x3863b0 sliced by mid-insn split 0x505cf5 is recovered
        self.assertEqual(self.rows[0x3863b0]["callers"], "1")
        self.assertEqual(self.rows[0x3863b0]["callers_legacy"], "0")
        self.assertIn((0x504a80, 0x505cf9), self.data["direct_call_sites"][0x3863b0])

    def test_direct_vs_indirect_call_statistics_and_site_vs_fn_semantics(self):
        # Invariant across all 13,263 rows: distinct caller functions <= call sites
        for pc, row in self.rows.items():
            d_sites = int(row["callers"])
            d_fns = int(row["caller_fns"])
            i_sites = int(row["indirect_callers"])
            i_fns = int(row["indirect_caller_fns"])
            self.assertLessEqual(d_fns, d_sites, f"{pc:#x}: direct caller_fns > callers")
            self.assertLessEqual(i_fns, i_sites, f"{pc:#x}: indirect caller_fns > indirect_callers")
            self.assertEqual(d_sites, len(self.data["direct_call_sites"].get(pc, ())))
            self.assertEqual(d_fns, len(self.data["direct_caller_fns"].get(pc, ())))
            self.assertEqual(i_sites, len(self.data["indirect_call_sites"].get(pc, ())))
            self.assertEqual(i_fns, len(self.data["indirect_caller_fns"].get(pc, ())))

        # Explicit positive proof that callers counts sites while caller_fns counts distinct functions:
        # 0x3c2530 calls 0x4eb9d0 6 times directly, so 0x4eb9d0 must have callers > caller_fns.
        self.assertGreater(int(self.rows[0x4eb9d0]["callers"]), int(self.rows[0x4eb9d0]["caller_fns"]))
        self.assertGreater(int(self.rows[0x4eb9d0]["caller_fns"]), 0)

        # Indirect call-sites vs distinct caller functions (__rust_dealloc 0x528070 via GOT)
        self.assertGreater(int(self.rows[0x528070]["indirect_callers"]),
                           int(self.rows[0x528070]["indirect_caller_fns"]))
        self.assertGreater(int(self.rows[0x528070]["indirect_caller_fns"]), 100)

        # Global whole-address-space target summary invariants
        summary = self.data["call_target_summary"]
        self.assertEqual(
            summary["direct"],
            {
                "cross_section": 39,
                "exact_fde_start": 32630,
                "exact_no_fde_start": 27,
                "fde_interior_entry": 3,
                "missing_fde_start": 1722,
                "plt": 1528,
            },
        )
        self.assertEqual(
            summary["indirect"],
            {
                "exact_fde_start": 57512,
                "exact_no_fde_start": 6,
                "missing_fde_start": 160,
            },
        )
        self.assertEqual(summary["direct_self_calls"], 276)
        self.assertEqual(summary["indirect_self_calls"], 33)
        self.assertEqual(summary["legacy_bogus_mid_insn_calls"], 8)
        # 40 real .text calls sliced by mid-insn Ghidra splits + 10 real calls inside __lcxx_override FDEs
        self.assertEqual(summary["legacy_missed_real_calls"], 50)
        # 23 host/swallowed -> missing_fde + 2 swallowed FDE self-calls + 8 swallowed FDE -> host = 33
        self.assertEqual(summary["legacy_self_call_anomalies"], 33)
        self.assertEqual(
            summary["legacy_self_call_anomaly_kinds"],
            {
                "missing_fde_start": 23,
                "swallowed_fde_calling_host": 8,
                "swallowed_fde_self_call": 2,
            },
        )
        # 1 (0x94eb70 tail clamp) + 458 (missing_fde_start) + 2 (mid_insn_bogus_call) + 3 (internal_split_self_call) = 464
        self.assertEqual(summary["legacy_misattributed_owners"], 464)
        # 1571 (0x94eb70) + 1695 (missing_fde_start) + 2 (mid_insn_bogus_call) + 21 (internal_split_self_call) = 3289
        self.assertEqual(summary["legacy_misattributed_total"], 3289)
        self.assertEqual(
            summary["legacy_wrong_caller_sites"],
            {
                "internal_split_caller": 1238,
                "swallowed_fde_caller": 1301,
            },
        )
        self.assertEqual(
            summary["legacy_recovered_external_sites"],
            {
                "cross_section_caller:__lcxx_override": 8,
                "sliced_by_mid_insn_split": 37,
                "swallowed_fde_calling_host": 8,
            },
        )

        # Exact whole-binary call-site conservation laws
        direct_ext_total = sum(len(v) for v in self.data["direct_call_sites"].values())
        legacy_ext_total = sum(len(v) for v in self.data["legacy_callers"].values())
        indirect_ext_total = sum(len(v) for v in self.data["indirect_call_sites"].values())
        self.assertEqual(
            direct_ext_total - legacy_ext_total,
            sum(summary["legacy_recovered_external_sites"].values()) - summary["legacy_misattributed_total"],
        )
        self.assertEqual(
            sum(summary["direct"].values()),
            direct_ext_total
            + summary["direct_self_calls"]
            + summary["direct"]["missing_fde_start"]
            + summary["direct"]["plt"]
            + summary["direct"]["cross_section"],
        )
        self.assertEqual(
            sum(summary["indirect"].values()),
            indirect_ext_total
            + summary["indirect_self_calls"]
            + summary["indirect"]["missing_fde_start"],
        )

    def test_cmd_dump_and_legacy_12col_write_diff_compatibility(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            gt.cmd_dump(["0x94eb70", "0x94eb74", "0x94eb72", "0x94eb65", "0x508684", "0x94ecb0"])
        out = buf.getvalue()
        self.assertIn("direct_callers=0(fns=0) indirect_callers=3(fns=3) legacy=1571", out)
        self.assertIn("0x94eb74 不是 funcstart，归属 0x94eb70（no_fde_interior_parent）", out)
        self.assertIn("0x94eb72 不属于任何 Ghidra 起点（kind=mid_insn_target, sec=.text）", out)
        self.assertIn("0x94eb65 不属于任何 Ghidra 起点（kind=text_gap, sec=.text）", out)
        self.assertIn("0x508684 不属于任何 Ghidra 起点（kind=mid_insn_target, sec=.text）", out)
        self.assertIn("0x94ecb0 不属于任何 Ghidra 起点（kind=plt, sec=.plt）", out)

        # Synthetic pre-A3 12-column snapshot differing only on 0x94eb70 (callers=1571, size=0x10)
        with tempfile.TemporaryDirectory() as tmp:
            legacy_tsv = Path(tmp) / "old_12col.tsv"
            diff_tsv = Path(tmp) / "refresh_diff.tsv"
            with open(legacy_tsv, "w", encoding="utf-8") as fh:
                fh.write("# synthetic pre-A3 12-col snapshot\n")
                fh.write("\t".join(gt.LEGACY_GLOBAL_COLS) + "\n")
                for a in self.starts:
                    r = dict(self.rows[a])
                    if a == 0x94eb70:
                        r["callers"] = "1571"
                        r["size"] = "0x10"
                    fh.write("\t".join(r[c] for c in gt.LEGACY_GLOBAL_COLS) + "\n")
            # Default checked_rows must stay strict on 16-col GLOBAL_COLS
            with self.assertRaisesRegex(ValueError, "表头不符"):
                gt.checked_rows(str(legacy_tsv), self.starts)
            loaded = gt.checked_rows(str(legacy_tsv), self.starts, allow_legacy=True)
            self.assertEqual(loaded[0x94eb70]["callers"], "1571")
            with contextlib.redirect_stdout(io.StringIO()):
                rc = gt.cmd_write_diff(str(legacy_tsv), str(diff_tsv))
            self.assertEqual(rc, 0)
            diff_lines = [line for line in diff_tsv.read_text(encoding="utf-8").splitlines()
                          if line.strip() and not line.startswith("#")]
            self.assertEqual(len(diff_lines), 2)  # header + exactly 1 changed row (0x94eb70)
            self.assertIn("\t0x94eb70\t", diff_lines[1])

    def test_cold_vs_hot_cache_parity_and_version_invalidation(self):
        self.assertEqual(self.data.get("cache_version"), gt.INDEX_CACHE_VERSION)
        self.assertGreaterEqual(gt.INDEX_CACHE_VERSION, 3)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cache_file = tmp_dir / "text_index.pkl"

            # 1. Poison cache with legacy unversioned v1 key format (must be ignored, never reused!)
            legacy_key = "%s:%d:%d:%s" % (
                os.path.abspath(self.ctx.so),
                os.path.getsize(self.ctx.so),
                os.stat(self.ctx.so).st_mtime_ns,
                hashlib.sha256(b",".join(b"%x" % s for s in self.starts)).hexdigest()[:16],
            )
            poisoned = dict(funcs={}, callers={0x94eb70: [0] * 1571}, targets={})
            with open(cache_file, "wb") as fh:
                pickle.dump((legacy_key, poisoned), fh)

            # Cold run against stale v1 cache must invalidate, rebuild current version, and produce exact TSV
            cold_tsv = tmp_dir / "cold.tsv"
            _, _, cold_data, cold_rows = gt.build_all(verbose=False, cache_path=str(cache_file))
            gt.write_tsv(cold_rows, str(cold_tsv))
            self.assertEqual(cold_data["cache_version"], gt.INDEX_CACHE_VERSION)
            self.assertEqual(cold_data["callers"].get(0x94eb70, []), [])
            with open(cache_file, "rb") as fh:
                saved_key, saved_data = pickle.load(fh)
            self.assertTrue(saved_key.startswith(f"v{gt.INDEX_CACHE_VERSION}:"))
            self.assertEqual(saved_data["cache_version"], gt.INDEX_CACHE_VERSION)

            # 2. Hot run reusing current cache must NOT rebuild code units and must match cold byte-for-byte
            hot_tsv = tmp_dir / "hot.tsv"
            with mock.patch.object(gt, "_build_code_units", side_effect=AssertionError("expected hot cache hit")):
                _, _, hot_data, hot_rows = gt.build_all(verbose=False, cache_path=str(cache_file))
            gt.write_tsv(hot_rows, str(hot_tsv))
            self.assertEqual(hot_data["cache_version"], gt.INDEX_CACHE_VERSION)
            self.assertEqual(cold_tsv.read_bytes(), hot_tsv.read_bytes())
            self.assertEqual(cold_tsv.read_bytes(), Path(gt.OUT).read_bytes())

            # 3. Cache with prior version key (v2) OR current key string with wrong inner cache_version
            #    must both be rejected and trigger a full rebuild
            prev_ver = gt.INDEX_CACHE_VERSION - 1
            for stale_key, stale_val in (
                (f"v{prev_ver}:{legacy_key}", dict(saved_data, cache_version=prev_ver)),
                (saved_key, dict(saved_data, cache_version=prev_ver)),
            ):
                with open(cache_file, "wb") as fh:
                    pickle.dump((stale_key, stale_val), fh)
                with mock.patch.object(gt, "_build_code_units", side_effect=RuntimeError("rebuild_triggered")):
                    with self.assertRaisesRegex(RuntimeError, "rebuild_triggered"):
                        gt.build_index(verbose=False, cache_path=str(cache_file))


if __name__ == "__main__":
    unittest.main()
