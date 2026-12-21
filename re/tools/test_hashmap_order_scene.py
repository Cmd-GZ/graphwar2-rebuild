"""Offline sensitivity and negative-control tests for hashmap_order_scene.py (no Godot startup)."""
from __future__ import annotations

import copy
import json
import unittest

from hashmap_order_scene import (
    LEDGER,
    OUT,
    annotate_and_verify,
    canonical_reb,
    compare_main_ledger,
    compare_thread_ledgers,
)


def orig_ev(ordinal: int, site: str, label: str, *, delta: int = 1, ev: str | None = None, phase: str = "m1") -> dict:
    return dict(ordinal=ordinal, delta=delta, seq=ordinal, phase=phase, site=site, label=label, ev=ev, ctor=None)


def reb_ev(ordinal: int, label: str, *, ev: str | None = None, ctor: str | None = None, phase: str = "m1") -> dict:
    return dict(ordinal=ordinal, delta=1, seq=ordinal, phase=phase, site="0x1000", label=label, ev=ev, ctor=ctor)


class HashMapOrderTests(unittest.TestCase):
    def test_conservation_gap_is_detected(self):
        base_trace = dict(
            map_inits=[
                dict(seq=1, tid=10, role="server#1", phase="m1", k0="100", delta=1, site=0x450233, fn=0x4500C0, caller=0, ev=None),
                dict(seq=2, tid=10, role="server#1", phase="m1", k0="101", delta=1, site=0x450273, fn=0x4500C0, caller=0, ev=None),
                dict(seq=3, tid=10, role="server#1", phase="m1", k0="102", delta=2, site=0x4503AA, fn=0x4500C0, caller=0, ev=None),
            ],
            lifecycle=[],
            wire_frames=[],
            entropy=[dict(seq=0, kind="hash16", tid=10, role="server#1", phase="m1", pinned=True, k0="100", k1="200")],
        )
        ok = annotate_and_verify("original", base_trace, [(0x4500C0, 0x453000)], [])
        self.assertEqual(ok["conservation_gaps"], [])
        self.assertEqual(ok["ledgers"]["server#1"]["total_maps"], 4)

        gapped = copy.deepcopy(base_trace)
        gapped["map_inits"][2]["k0"] = "103"  # 1 unhooked HashMap between index 1 and index 2
        bad = annotate_and_verify("original", gapped, [(0x4500C0, 0x453000)], [])
        self.assertEqual(len(bad["conservation_gaps"]), 1)
        self.assertEqual(bad["conservation_gaps"][0]["diff"], 1)

    def test_control_a_server_startup_swap_detected(self):
        oe = [
            orig_ev(0, "0x450233", "game_server_thread"),
            orig_ev(1, "0x450273", "game_server_thread"),
        ]
        re_ok = [
            reb_ev(0, "HashMap<Discriminant<GraphwarEvent>, ...> @ <GraphwarEventHandler>::new"),
            reb_ev(1, "HashMap<TypeId, Rc<dyn Any>> @ <GraphwarModuleContainer>::new"),
        ]
        self.assertEqual(compare_thread_ledgers(oe, re_ok)["diffs"], [])

        re_swapped = [re_ok[1], re_ok[0]]
        diffs = compare_thread_ledgers(oe, re_swapped)["diffs"]
        self.assertEqual(len(diffs), 2)
        self.assertEqual((diffs[0]["ordinal"], diffs[0]["orig"], diffs[0]["reb"]), (0, "EventHandler::new", "ModuleContainer::new"))
        self.assertEqual((diffs[1]["ordinal"], diffs[1]["orig"], diffs[1]["reb"]), (1, "ModuleContainer::new", "EventHandler::new"))

    def test_pre_e32f26d2_missing_duplicate_subscription_detected(self):
        oe = [
            orig_ev(49, "0x522906", "Rc::new_cyclic(shared_1map) <- GraphwarPlayerManager::new"),
            orig_ev(50, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [new_connection_event]", ev="new_connection_event"),
            orig_ev(51, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [entity_removed_event]", ev="entity_removed_event"),
            orig_ev(52, "0x522906", "Rc::new_cyclic(shared_1map) <- GraphwarSoldierManager::new"),
        ]
        re_post = [
            reb_ev(49, "<GraphwarPlayerManager>::new"),
            reb_ev(50, "<GraphwarEventHandler>::subscribe_to_event", ev="new_connection_event"),
            reb_ev(51, "<GraphwarEventHandler>::subscribe_to_event", ev="entity_removed_event"),
            reb_ev(52, "<GraphwarSoldierManager>::new"),
        ]
        self.assertEqual(compare_thread_ledgers(oe, re_post)["diffs"], [])

        # Pre-e32f26d2 skipped constructing the discarded HashMap on duplicate subscriptions.
        re_pre = [re_post[0], re_post[3]]
        diffs = compare_thread_ledgers(oe, re_pre)["diffs"]
        self.assertGreaterEqual(len(diffs), 2)
        self.assertEqual(diffs[0]["orig"], "sub:new_connection_event")
        self.assertEqual(diffs[0]["reb"], "GraphwarSoldierManager::new")

    def test_control_b_missing_overlimit_regex_triple_detected(self):
        oe = [
            orig_ev(0, "0x3c48e1", "GraphwarShotCalculator::calculate_function"),
            orig_ev(1, "0x783dc6", "fn_0x783d10"),
            orig_ev(2, "0x778605", "fn_0x7785b0"),
            orig_ev(3, "0x778605", "fn_0x7785b0"),
            orig_ev(4, "0x3c48e1", "GraphwarShotCalculator::calculate_function"),
        ]
        re_with_parse = [
            reb_ev(0, "HashSet<u32> @ GraphwarShotCalculator::calculate_function"),
            reb_ev(1, "HashMap<Arc<str>, regex_automata::util::primitives::SmallIndex> @ GroupInfoInner"),
            reb_ev(2, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid"),
            reb_ev(3, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid"),
            reb_ev(4, "HashSet<u32> @ GraphwarShotCalculator::calculate_function"),
        ]
        self.assertEqual(compare_thread_ledgers(oe, re_with_parse)["diffs"], [])

        # Missing MathFunction::new("0") drops the 3 regex maps between shot 0 and shot 1.
        re_const_only = [re_with_parse[0], re_with_parse[4]]
        diffs = compare_thread_ledgers(oe, re_const_only)["diffs"]
        self.assertEqual(len(diffs), 4)
        self.assertEqual(diffs[0]["orig"], "regex::GroupInfo")
        self.assertEqual(diffs[0]["reb"], "ShotCalculator::seen")

    def test_regex_map_type_prefix_precedence(self):
        # Even if fuzzy backtrace tail contains GroupInfoInner, the HashMap<State, ...> prefix wins.
        ev = reb_ev(
            0,
            "HashMap<regex_automata::util::determinize::state::State, regex_automata::hybrid::id::LazyStateID> @ "
            "regex_automata::util::captures::GroupInfoInner::new",
        )
        self.assertEqual(canonical_reb(ev, []), "regex::DfaCache")

    def test_main_resubscribe_permutation_and_strict_dev_diagnostics(self):
        oe = [
            orig_ev(0, "0x8d3d16", "fn_0x8d3d00"),
            orig_ev(1, "0x3a28b1", "GraphwarRootNode::init"),
            orig_ev(2, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [tick_event]", ev="tick_event"),
            orig_ev(3, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [pos_info_event]", ev="pos_info_event"),
            orig_ev(4, "0x4ad3b9", "GraphwarLevelManager::new"),
        ]
        re_perm = [
            reb_ev(0, "HashMap<TypeId, gd::DynTraitImpl> @ godot_core::registry::class::default_registration_info"),
            reb_ev(1, "HashMap<String, gd::Gd<gd::Control>> @ set_global_logger <- <GraphwarRootNode>"),
            reb_ev(2, "<GraphwarEventHandler>::subscribe_to_event", ev="pos_info_event"),
            reb_ev(3, "<GraphwarEventHandler>::subscribe_to_event", ev="tick_event"),
            reb_ev(4, "HashMap<String, LevelData> @ <GraphwarLevelManager>::new"),
        ]
        res = compare_main_ledger(oe, re_perm, strict_main=True)
        self.assertEqual(res["diffs"], [])
        self.assertEqual(res["resub_perm_blocks"], 1)

        # Substituting an event inside the sub:* block MUST fail.
        re_bad_sub = copy.deepcopy(re_perm)
        re_bad_sub[2]["ev"] = "life_info_event"
        self.assertNotEqual(compare_main_ledger(oe, re_bad_sub, strict_main=True)["diffs"], [])

        # Adding a dev-only diagnostic map is accounted for in dev mode and rejected in strict_main mode.
        re_dev = copy.deepcopy(re_perm)
        re_dev.insert(2, reb_ev(2, "HashMap<usize, RootNodeDiagnostics> @ ROOT_DIAGNOSTICS::__rust_std_internal_init_fn"))
        dev_res = compare_main_ledger(oe, re_dev, strict_main=False)
        self.assertEqual(dev_res["diffs"], [])
        self.assertEqual(dev_res["dev_diag_count"], 1)
        strict_res = compare_main_ledger(oe, re_dev, strict_main=True)
        self.assertEqual(len(strict_res["diffs"]), 1)

    def test_fixtures_schema_and_invariants(self):
        ledger_rows = [l.split("\t") for l in LEDGER.read_text().splitlines() if l and not l.startswith("#")]
        self.assertEqual(len(ledger_rows) - 1, 175)
        self.assertEqual(ledger_rows[1][4], "EventHandler::new")
        self.assertEqual(ledger_rows[2][4], "ModuleContainer::new")

        if OUT.exists():
            rows = [json.loads(l) for l in OUT.read_text().splitlines() if l.strip()]
            names = [r["scenario"] for r in rows]
            self.assertIn("p1_mid", names)
            self.assertIn("p3_paired_turn", names)
            self.assertIn("p5_client_screens", names)
            for r in rows:
                self.assertEqual(r["gdext_orig"], 30)
                self.assertEqual(r["gdext_reb"], 26)
                self.assertEqual(r["dev_diag_count"], 0)
                if r["scenario"] not in ("p3_bot_case1", "p3_bot4_rematch"):
                    self.assertEqual(r["main_diffs"], 0)
                    self.assertEqual(r["main_orig_biz"], r["main_reb_biz"])


if __name__ == "__main__":
    unittest.main()
