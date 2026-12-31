"""Regression cases for file_structure_plan §3.2, §4 and §9."""
from collections import defaultdict
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import file_structure as fs


class MathControlTest(unittest.TestCase):
    def setUp(self):
        self.names = [(1, "new", "MathFunction::new"),
                      (2, "evaluate_recursive", "MathFunction::evaluate_recursive")]
        self.refs = {
            0x95FEC0: {0x4ED670: [(0x4EDF1F,)]},
            0x95FE90: {0x4EB920: [(0x4EB9B9,)], 0x4EB9D0: [(0x4EBBCE,)], 0x4EBBE0: [(0x4EC0BD,)]},
        }
        self.ix = SimpleNamespace(locs={0x95FEC0: ("src/math_function.rs", 75, 10),
                                       0x95FE90: ("src/math_function.rs", 184, 24)},
                                  func_hits_of_loc=self.refs.get)

    def test_uses_named_math_methods(self):
        a, b = self.names
        helpers = [(3, "parse", "parse"), (4, "eval", "eval")]
        with redirect_stdout(StringIO()):
            self.assertEqual(fs.check_math_order(self.ix, self.names, 75, 184), [])
            for bad in (helpers, [a], [b], [a, a, b], [a, (1, *b[1:])], [(7, *a[1:]), b] + helpers,
                        [(1, "new", "Other::new"), b]):
                self.assertTrue(fs.check_math_order(self.ix, bad, 75, 184), bad)

    def test_shared_site_requires_all_callers(self):
        with redirect_stdout(StringIO()):
            self.assertTrue(fs.check_math_order(self.ix, self.names, 75, None))
            del self.refs[0x95FE90][0x4EBBE0]
            self.assertTrue(fs.check_math_order(self.ix, self.names, 75, 184))


def control(adj=19, tot=20):
    meta = fs.describe_elf(__file__, SimpleNamespace(data=b"sample", by={}))
    return dict(meta, adj=adj, tot=tot, tau_eff=200, med=1, p99=2, max=3)


def skeleton(definitions, annotations=None):
    """Each entry gives one original function's Location lines and its rebuilt start."""
    path = "src/math_function.rs"
    anchors, names, qualified = {}, {}, {}
    refs = defaultdict(set)
    for index, (lines, start) in enumerate(definitions, 1):
        fn = f"f{index}"
        addr = 0x1000 * index
        anchors[addr] = {(path, line) for line in lines}
        for loc in anchors[addr]:
            refs[loc].add(addr)
        if start is not None:
            names[addr] = ("M", "T", fn, "")
            qualified[f"T::{fn}"] = [(path, start, f"T::{fn}")]
    rows, _, stats, *_ = fs.build_skeleton(
        anchors, refs, {path: len(refs)}, names, {}, {"math_function.rs": [path]},
        qualified, {}, {path}, 200, annot=annotations, ctl_b=control(),
    )
    return rows, stats[0]


class FileGapTest(unittest.TestCase):
    path = "src/math_function.rs"

    def build(self, *groups, cross=()):
        anchors = {i * 0x1000: {(self.path, n) for n in lines}
                   for i, lines in enumerate(groups, 1)}
        if cross:
            anchors[0xA000] = {(self.path, n) for n in cross}
            anchors[0xA000].update(("src/other.rs", n) for n in range(1, len(cross) + 2))
        refs = defaultdict(set)
        for fn, keys in anchors.items():
            for key in keys:
                refs[key].add(fn)
        return fs.build_skeleton(anchors, refs, {}, {}, {}, {}, {}, {}, set(), 200, ctl_b=control())

    def test_earlier_group_splits_later_span_at_the_actual_edges(self):
        rows, gaps, stats, modules, hyb, sens = self.build([1, 150], [2], [303])
        self.assertEqual(sens, {100: 1, 200: 1, 400: 0})
        self.assertEqual((stats[0]["g1"], stats[0]["g2"]), (1, 1))
        self.assertEqual((rows[2]["blank"], rows[2]["inner"], rows[2]["longest"]), (300, 1, 152))
        self.assertEqual(rows[2]["runs"], "3..149,151..302")
        notes = list(fs.gap_notes(stats, sens, 200))
        self.assertIn("100 | 1 | 1 | 2 | 2", notes)
        self.assertIn("200 (τ_eff) | 1 | 0 | 0 | 0", notes)
        gtsv = fs.render_gaps(gaps, modules, hyb, 200, control(), stats, sens)
        self.assertIn("2 行 0x2000 ↔ 150 行 0x1000", gtsv)
        self.assertIn("150 行 0x1000 ↔ 303 行 0x3000", gtsv)
        meta = dict(artifact="x", arch="x", size=0, symtab="", debuginfo="", sha256="")
        tsv = fs.render_tsv(rows, stats, SimpleNamespace(locs={}), 200, control(), 0, sens, meta)
        for text, columns in ((tsv, fs.TSV_COLS), (gtsv, fs.GAP_COLS)):
            self.assertIn(notes[-1], text)
            self.assertTrue(all(len(row.split("\t")) == len(columns)
                                for row in text.splitlines() if not row.startswith("#")))
        self.assertTrue(tsv.splitlines()[-1].endswith("\t1\t152\t3..149,151..302"))

    def test_cross_file_refs_split_and_extend_without_moving_the_owner(self):
        rows, gaps, stats, modules, _, _ = self.build([200], [401], cross=(1, 301))
        self.assertNotIn(0xA000, modules[self.path])
        self.assertEqual((stats[0]["anchors"], stats[0]["ref_lines"]), (2, 4))
        self.assertEqual(rows[1]["runs"], "201..300,302..400")
        found = [(g["bounds"], g["parent"], g["edges"]) for g in gaps if "edges" in g]
        self.assertEqual(found, [
            ((2, 199), None, [(1, [0xA000]), (200, [0x1000])]),
            ((201, 300), (201, 400), [(200, [0x1000]), (301, [0xA000])]),
        ])

    def test_single_group_occupancy_and_adjacent_lines(self):
        _, gaps, *_ = self.build([1, 102])
        self.assertEqual([(g["bounds"], g["parent"]) for g in gaps], [((2, 101), None)])
        rows, gaps, *_ = self.build([1, 3], [2], [4], [5], [7])
        self.assertEqual([g["kind"] for g in gaps], ["G2"])
        self.assertEqual([(r["blank"], r["longest"], r["runs"]) for r in rows], [
            ("—", "—", "—"), (0, "—", "—"), (1, 0, "无"), (0, "—", "—"), (1, 1, "6..6"),
        ])

    def test_only_referenced_slots_count_including_unattributed_xrefs(self):
        ix = SimpleNamespace(
            locs={0: (self.path, 1, 1), 32: (self.path, 1, 2), 64: (self.path, 2, 1),
                  96: (self.path, 3, 1), 128: ("src/sub/file.rs", 4, 1)},
            funcs_of_loc=lambda addr: [1, 2] if addr in (0, 32) else [],
            refs_to=lambda addr: [123] if addr == 96 + 16 else [],
        )
        fns, lines, dropped, slots = fs.collect_anchors(ix, verbose=False)
        self.assertEqual((dropped, slots), (1, {self.path: 3}))
        self.assertEqual(lines, {(self.path, 1): {1, 2}, (self.path, 3): set()})
        self.assertEqual(fns, {1: {(self.path, 1)}, 2: {(self.path, 1)}})


class FileScopeTest(unittest.TestCase):
    low = "src/math_function.rs"
    high = "src/dense.rs"

    def sample(self, ctl, *, enough=True, overlap=False, annotation=False):
        # Two slots at one line in the denser file give three slots but only two lines.
        locs = {1: (self.low, 1, 1), 2: (self.low, 302, 1)}
        owners = {1: [1], 2: [1, 2] if overlap else [2]}
        if enough:
            locs.update({3: (self.high, 20, 1), 4: (self.high, 40, 1), 5: (self.high, 40, 7)})
            owners.update({3: [3], 4: [4], 5: [4]})
        ix = SimpleNamespace(locs=locs, funcs_of_loc=owners.__getitem__,
                             elf=SimpleNamespace(data=b"synthetic", by={}))
        files = {self.low: [], self.high: []}
        matrix = {Path(f).name: [f] for f in files}
        names = {i: ("M", "T", f"f{i}", "") for i in range(1, 5)}
        anchors = {f"T::f{i}": [(locs[i][0], start, f"T::f{i}")]
                   for i, start in enumerate((30, 10, 10, 40), 1) if i in locs}
        annotations = {}
        if annotation:
            for i in (2, 4):
                del names[i]
                annotations[i] = (*anchors[f"T::f{i}"][0], "A0")
        with patch.object(fs.LX, "LocXrefs", return_value=ix), \
                patch.object(fs, "cmd_control_a", return_value=[]), \
                patch.object(fs, "load_v2", return_value=names), \
                patch.object(fs, "load_hyb", return_value={}), \
                patch.object(fs, "load_matrix", return_value=matrix), \
                patch.object(fs, "load_ours_fns", return_value=(anchors, {}, files)), \
                patch.object(fs, "load_annotations", return_value=annotations):
            return fs.run_build(__file__, ctl, verbose=False)

    def test_medium_uses_file_slots_and_preserves_gaps(self):
        for fraction in ((4, 5), (9, 10), (94999, 100000)):
            with self.subTest(fraction=fraction):
                res = self.sample(control(*fraction))
                low, high = sorted(res["stats"], key=lambda stat: stat["slots"])
                self.assertEqual((low["slots"], high["slots"], high["anchors"]), (2, 3, 2))
                self.assertEqual((low["orderable"], high["orderable"]), (0, 2))
                for stat in ("adj_tot", "inv_tot", "eadj_tot", "einv_tot"):
                    self.assertEqual((low[stat], high[stat]), (0, 1))
                self.assertEqual(low["reversed_pairs"], [])
                self.assertIn("同锚组起点=1", res["gtsv"])
                self.assertEqual((low["g1"], res["sens"][200]), (1, 1))
                for row in res["rows"]:
                    self.assertIn("证据强度中", row["verdict"])
                    excluded = row["file"] == self.low
                    self.assertEqual("未报顺序" in row["verdict"], excluded)
                    self.assertEqual(row["orderable"], "否" if excluded else "是")
                self.assertIn("组间跨度(G1)，不足 3 槽", res["tsv"])
                with redirect_stdout(StringIO()) as output:
                    fs.print_report(res)
                self.assertIn("合池：相邻对一致 1/1", output.getvalue())
                self.assertIn("扩展口径（+A 档）：相邻对一致 1/1", output.getvalue())
                for text in (res["tsv"], output.getvalue()):
                    self.assertNotIn("逆序线索 " + self.low, text)
                    self.assertNotRegex(text, r"(?:一致 |n/a\()0/0")
                    self.assertIn("n/a", text)

    def test_medium_overlap_and_annotations(self):
        res = self.sample(control(4, 5), enough=False, overlap=True)
        self.assertEqual([g["kind"] for g in res["gaps"]], ["G2", "连续段(跨度外)", "G3"])
        self.assertIn("交叠(G2)，不足 3 槽", res["tsv"])
        with redirect_stdout(StringIO()) as output:
            fs.print_report(res)
        for text in (output.getvalue(), res["tsv"]):
            self.assertNotRegex(text, r"(?:一致 |n/a\()0/0")
            self.assertIn("S/W 相邻对一致 n/a", text)
            self.assertIn("S/W 全局一致 n/a", text)
        self.assertIn("扩展口径（+A 档）：相邻对一致 n/a", output.getvalue())
        self.assertIn("合池：相邻对一致 n/a", output.getvalue())
        for ctl, expected in ((control(4, 5), 1), (control(), 2)):
            stats = self.sample(ctl, annotation=True)["stats"]
            self.assertEqual(sum(s["tier_a"] for s in stats), 2)
            self.assertEqual(sum(s["adj_tot"] for s in stats), 0)
            self.assertEqual(sum(s["eadj_tot"] for s in stats), expected)
            self.assertEqual(sum(s["einv_tot"] for s in stats), expected)

    def test_boundary_main_file_uses_project_lines_not_hit_counts(self):
        from method_boundaries import project_lines

        a, b = "src/a.rs", "src/b.rs"
        hits = [(b, 2, 1), (b, 2, 2), (a, 8, 1), ("dep/src/a.rs", 7, 1)]
        self.assertEqual(project_lines(hits, a), ({8}, 2, True))
        with self.assertRaisesRegex(ValueError, "Expected main file"):
            project_lines(hits, b)
        hits.append((b, 4, 1))
        self.assertEqual(project_lines(hits, b), ({2, 4}, 2, False))
        with self.assertRaisesRegex(ValueError, "Expected main file"):
            project_lines(hits, a)
        with self.assertRaisesRegex(ValueError, "No project lines"):
            project_lines([("dep/src/a.rs", 3, 1)], a)

    def test_unresolved_rip_transfers_are_not_direct_call_evidence(self):
        from collections import Counter
        from method_boundaries import (X86_OP_MEM, X86_REG_RIP, check_slots, transfers)

        arg = SimpleNamespace(type=X86_OP_MEM, mem=SimpleNamespace(base=X86_REG_RIP, disp=10))
        for name in ("call", "jmp"):
            ins = SimpleNamespace(mnemonic=name, operands=[arg], address=32, size=6)
            slots = Counter()
            self.assertEqual(list(transfers(False, [ins], {}, slots=slots)), [])
            self.assertEqual(slots, {48: 1})
            self.assertEqual(list(transfers(False, [ins], {48: 64})), [(32, name, 64, 48)])
            for platform in ("windows", "mac_x86_64"):
                with self.assertRaisesRegex(ValueError, platform):
                    check_slots({"windows": Counter(), platform: slots}, {}, {})

    def test_end_turn_pair_binds_only_the_expected_closure(self):
        from method_boundaries import END_TURN, Entry, overlapping_lines, select

        module = "graphwar_game_state_manager"
        owner = "GraphwarGameStateManager"
        method = "queue_end_turn_trigger"
        entry = Entry(module, f"{owner}::{method}", END_TURN, frozenset({191, 256, 906}), 1088, "W")
        ty = f"graphwarrust::{module}::{owner}"
        outer = f"{ty}::{method}"
        rust = outer + "::{{closure}}"
        apple = f"<{ty}>::{method}" + "::{closure#0}"
        other = apple.replace("#0", "#1")
        for hit in (rust, apple):
            self.assertEqual(select([outer, other, hit], entry), hit)
        for bad in ([outer], [other], [apple, rust]):
            with self.assertRaises(AssertionError):
                select(bad, entry)
        for va in (0x4780C0, 0x470EB0, 0x472470, 0x470840):
            self.assertEqual(overlapping_lines(END_TURN, va), {256})
            self.assertFalse(overlapping_lines(va, END_TURN))
        self.assertFalse(overlapping_lines(END_TURN, 0x473520))

    def test_full_projection_and_pinned_reader(self):
        from method_boundaries import full_order_rows
        full = self.sample(control(19, 20))
        self.assertIn("S/W 相邻对一致 1/2", full["tsv"])
        self.assertIn("逆序线索 " + self.low, full["tsv"])
        self.assertNotIn("证据强度中", full["tsv"])
        self.assertEqual(len(full_order_rows(full["tsv"].splitlines())), 4)
        medium = self.sample(control(94999, 100000))
        for text in ("", full["tsv"] * 2, medium["tsv"], full["tsv"].replace("95.00%", "75.00%"),
                     full["tsv"].replace("（19/20）", "（0/0）"),
                     full["tsv"].replace("（19/20）", "（3/4）"),
                     full["tsv"].replace("\t是\t", "\t否\t")):
            with self.assertRaises(ValueError):
                full_order_rows(text.splitlines())
        with self.assertRaises(ValueError):
            fs.print_report(dict(full, ctl_b=control(4, 5)))

    def test_controls_stop_before_report_or_file_access(self):
        for cmd in ("build", "check"):
            for ctl, a, b in ((None, [], []), (control(0, 0), [], []), (control(3, 4), [], []),
                              (control(79999, 100000), [], []), (control(), ["bad A"], []),
                              (control(), [], ["bad B"])):
                with self.subTest(cmd=cmd, control=ctl, a=a, b=b), \
                        patch.object(fs.LX, "LocXrefs"), patch.object(fs, "cmd_control_a", return_value=a), \
                        patch.object(fs, "cmd_control_b", return_value=(ctl, b)), \
                        patch.object(fs, "run_build") as run, patch.object(fs, "print_report") as report, \
                        patch("builtins.open") as io, redirect_stdout(StringIO()) as buf:
                    self.assertEqual(fs.main(["test", cmd, "--so", __file__]), 1)
                    run.assert_not_called()
                    report.assert_not_called()
                    io.assert_not_called()
                    self.assertIn("正对照失败", buf.getvalue())
        for ctl in (None, {}, control(0, 0), control(3, 4), control(2, 1), dict(control(), tau_eff=None)):
            with patch.object(fs.LX, "LocXrefs") as load, self.assertRaises(ValueError):
                fs.run_build("bad", ctl)
            load.assert_not_called()

    def test_build_and_render_require_calibration(self):
        res = self.sample(control())
        for ctl in (None, control(0, 0), control(3, 4), dict(control(), tau_eff=300)):
            with self.subTest(ctl=ctl):
                with self.assertRaises(ValueError):
                    fs.build_skeleton({}, {}, {}, {}, {}, {}, {}, {}, set(), 200, ctl_b=ctl)
                with self.assertRaises(ValueError):
                    fs.render_gaps([], {}, {}, 200, ctl)
                with self.assertRaises(ValueError):
                    fs.render_tsv([], [], None, 200, ctl, 0)
                with self.assertRaises(ValueError):
                    fs.print_report(dict(res, ctl_b=ctl))

    def test_unusable_control_b(self):
        path = self.low
        ix = SimpleNamespace(elf=SimpleNamespace(data=Path(__file__).read_bytes(), by={}),
                             locs={1: (path, 10, 1), 2: (path, 20, 1)},
                             funcs_of_loc=lambda i: [i])
        symbols = {i: f"gw2_rebuild::math_function::T::f{i}" for i in ix.locs}
        by_qual = {f"T::f{i}": [(path, 9)] for i in symbols}
        with patch.object(fs.LX, "LocXrefs", return_value=ix), \
                patch.object(fs, "our_symbols", return_value=symbols), \
                patch.object(fs, "load_ours_fns", return_value=(by_qual, {}, {})), \
                redirect_stdout(StringIO()) as output:
            ctl, errors = fs.cmd_control_b(__file__)
        self.assertEqual((ctl["adj"], ctl["tot"], ctl["rate"]), (0, 0, None))
        self.assertIn("无法标定", errors[0])
        self.assertNotIn("0/0", output.getvalue())
        # One correctly ordered pair, but only overlapping spans. No p99 can be calibrated.
        by_qual["T::f2"] = [(path, 19)]
        ix.funcs_of_loc = lambda i: [1, 2] if i == 2 else [1]
        with patch.object(fs.LX, "LocXrefs", return_value=ix), \
                patch.object(fs, "our_symbols", return_value=symbols), \
                patch.object(fs, "load_ours_fns", return_value=(by_qual, {}, {})), \
                patch("builtins.print"):
            ctl, errors = fs.cmd_control_b(__file__)
        self.assertIsNone(ctl)
        self.assertIn("τ_eff", errors[0])


class FileOrderTest(unittest.TestCase):
    def test_control_b_rejects_a_changed_library_during_symbol_loading(self):
        ix = SimpleNamespace(locs={}, elf=SimpleNamespace(data=b"old image", by={}))
        with patch.object(fs.LX, "LocXrefs", return_value=ix), \
                patch.object(fs, "our_symbols", return_value={}), patch("builtins.print"):
            control, errors = fs.cmd_control_b(__file__)
        self.assertIsNone(control)
        self.assertIn("开发库已更换", errors[0])

    def test_control_b_rejects_a_falsified_order_assumption(self):
        path = "src/math_function.rs"
        ix = SimpleNamespace(elf=SimpleNamespace(data=Path(__file__).read_bytes(), by={}),
                             locs={i: (path, i, 1) for i in range(1, 7)},
                             funcs_of_loc=lambda i: [i])
        symbols = {i: f"gw2_rebuild::math_function::T::f{i}" for i in ix.locs}
        for starts, expected in (([2, 1, 3, 4, 5, 6], 80), ([2, 1, 4, 3, 5, 6], 60)):
            by_qual = {f"T::f{i}": [(path, line)] for i, line in enumerate(starts, 1)}
            with patch.object(fs.LX, "LocXrefs", return_value=ix), \
                    patch.object(fs, "our_symbols", return_value=symbols), \
                    patch.object(fs, "load_ours_fns", return_value=(by_qual, {}, {})), \
                    patch("builtins.print"):
                control, errors = fs.cmd_control_b(__file__)
            self.assertEqual(control["rate"], expected)
            self.assertEqual(bool(errors), expected < 80)

    def test_play_screen_methods_resolve_to_the_same_owner_in_both_scanners(self):
        # A same-named offline method used to shadow the live controller.
        import function_coverage as fc

        module = "src/graphwar_play_screen_control.rs"
        owner = "GraphwarPlayScreenControl"
        methods = [name for _, ty, name, _ in fs.load_v2().values() if ty == owner]
        self.assertEqual(len(set(methods)), 9)
        methods += ["clear_state", "append_debug_text", "append_function_entry"]
        structure = fs.parse_rust_fns(Path(fs.REPO_ROOT) / module)
        coverage, _, _ = fc.scan_file(module)
        for method in methods:
            with self.subTest(method=method):
                qualified = f"{owner}::{method}"
                starts = [line for line, _, name in structure if name == qualified]
                self.assertEqual(len(starts), 1)
                self.assertEqual(starts, [
                    f.line for f in coverage if f.impl_type == owner and f.name == method
                    and f.has_body and not f.is_test
                ])

    def test_same_first_anchor_does_not_reward_the_address_tiebreak(self):
        for x, y in ((10, 20), (20, 10), (10, 10)):
            with self.subTest(x=x, y=y):
                _, s = skeleton([([1, 3], x), ([1, 2], y), ([6], 30)])
                self.assertEqual((s["lo_ties"], s["line_ties"]), (1, 0))
                self.assertEqual((s["adj"], s["adj_tot"]), (1, 1))
                self.assertEqual((s["eadj"], s["eadj_tot"]), (1, 1))
                self.assertEqual((s["inv"], s["inv_tot"]), (int(x > y), 3))

    def test_shared_parent_is_a_tie_and_does_not_bridge_neighbors(self):
        rows, s = skeleton([([1], 10), ([2], 10), ([3], 20)])
        self.assertEqual([r["verdict"] for r in rows], ["首个匹配", "复原同行", "顺序一致"])
        self.assertEqual((s["line_ties"], s["adj"], s["adj_tot"]), (1, 1, 1))

    def test_overlap_does_not_hide_reversed_adjacent_pair(self):
        rows, s = skeleton([([1, 12], 30), ([5], 20), ([7], 10)])
        self.assertEqual(rows[1]["verdict"], "交叠(G2)")
        self.assertEqual(s["hi"], 12)
        self.assertEqual((s["adj"], s["adj_tot"]), (0, 2))
        self.assertEqual((s["inv"], s["inv_tot"], s["inv_overlap"]), (3, 3, 2))
        notes = list(fs.order_notes([s]))
        self.assertIn("0x1000 → 0x2000", notes[2])
        self.assertIn("跨度重叠", notes[2])
        self.assertIn("跨度分离", notes[3])

    def test_unmatched_and_shared_anchors_do_not_split_the_comparison(self):
        rows, s = skeleton([([18, 52], 183), ([27], None), ([27], 55), ([29], None),
                            ([31, 33], 157)])
        self.assertEqual(rows[1]["insts"], 2)
        self.assertEqual(rows[1]["orderable"], "否")
        self.assertEqual(rows[-1]["verdict"], "逆序线索")
        self.assertEqual((s["adj"], s["adj_tot"]), (0, 1))
        self.assertIn("0x1000 → 0x5000", list(fs.order_notes([s]))[2])

    def test_no_pairs_for_empty_or_singleton_sequences(self):
        for group in ([], [dict(lo=1, our_line=2)]):
            s = fs.order_stats(group)
            self.assertEqual((s["adj_tot"], s["inv_tot"], s["reversed_pairs"]), (0, 0, []))

    def test_annotation_can_only_add_pairs_to_same_module_extension(self):
        rows, s = skeleton([([1], 10), ([2], None), ([3], None), ([4], 30)], {
            0x2000: ("src/other.rs", 99, "Other::new", "A0"),
            0x3000: ("src/math_function.rs", 20, "T::new", "A0"),
        })
        self.assertEqual(rows[1]["tier"], "A")
        self.assertEqual(rows[1]["verdict"], "他在别文件")
        self.assertEqual((s["adj"], s["adj_tot"]), (1, 1))
        self.assertEqual((s["eadj"], s["eadj_tot"]), (2, 2))


if __name__ == "__main__":
    unittest.main()
