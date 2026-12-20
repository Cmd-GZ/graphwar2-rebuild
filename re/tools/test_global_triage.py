"""Run with .reference/venv/bin/python tools/test_global_triage.py."""
import argparse
import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import function_coverage as fc
import global_triage as gt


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
        methods = fc.scan_file("src/graphwar_function_input.rs")[0]
        for method in ("insert_text_at_caret", "move_caret_end"):
            def hits(kind):
                return gt.entry_bodies(methods, "GraphwarFunctionInput", method, kind)
            actual, = hits("no-loc:inherent")
            proxy, = hits("no-loc:trait")
            self.assertEqual(actual.impl_trait, "")
            self.assertEqual(proxy.impl_trait, "FunctionInputHost")
            self.assertNotEqual(actual.line, proxy.line)
            self.assertCountEqual(hits("has-game-loc"), [actual, proxy])
            self.assertEqual(gt.entry_bodies([proxy], actual.impl_type, method, "no-loc:inherent"), [])
            self.assertEqual(gt.entry_bodies([actual] * 2, actual.impl_type, method, "no-loc:inherent"),
                             [actual, actual])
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


if __name__ == "__main__":
    unittest.main()
