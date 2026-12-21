"""Offline sensitivity and negative-control tests for hashmap_order_scene.py (no Godot startup)."""
from __future__ import annotations

import copy
import json
import unittest

from hashmap_order_scene import (
    LEDGER,
    ORIG_FN_NAMES,
    ORIG_SO,
    OUT,
    annotate_and_verify,
    canonical_reb,
    canonical_reb_release,
    compare_main_ledger,
    compare_thread_ledgers,
    extract_orig_k0_sites,
)


def orig_ev(
    ordinal: int,
    site: str,
    label: str,
    *,
    delta: int = 1,
    ev: str | None = None,
    resub: bool = False,
    phase: str = "m1",
) -> dict:
    return dict(
        ordinal=ordinal, delta=delta, seq=ordinal, phase=phase, site=site,
        label=label, ev=ev, ctor=None, resub=resub, release=False, site_rank=0,
    )


def reb_ev(
    ordinal: int,
    label: str,
    *,
    ev: str | None = None,
    ctor: str | None = None,
    resub: bool = False,
    phase: str = "m1",
) -> dict:
    return dict(
        ordinal=ordinal, delta=1, seq=ordinal, phase=phase, site="0x1000",
        label=label, ev=ev, ctor=ctor, resub=resub, release=False, site_rank=0,
    )


class HashMapOrderTests(unittest.TestCase):
    def test_conservation_gap_and_missing_seed_detected(self):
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

        # Missing getrandom(16) seed (e.g. pre-dlopen .init_array gap) MUST be flagged.
        no_seed = copy.deepcopy(base_trace)
        no_seed["entropy"] = []
        bad_seed = annotate_and_verify("original", no_seed, [(0x4500C0, 0x453000)], [])
        self.assertEqual(len(bad_seed["conservation_gaps"]), 1)
        self.assertEqual(bad_seed["conservation_gaps"][0].get("reason"), "missing_seed_getrandom16")

        # Gap between seed_k0 and first observed k0 MUST be flagged.
        pre_gap = copy.deepcopy(base_trace)
        pre_gap["entropy"][0]["k0"] = "98"
        bad_pre = annotate_and_verify("original", pre_gap, [(0x4500C0, 0x453000)], [])
        self.assertEqual(len(bad_pre["conservation_gaps"]), 1)
        self.assertEqual(bad_pre["conservation_gaps"][0]["diff"], 2)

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

        re_const_only = [re_with_parse[0], re_with_parse[4]]
        diffs = compare_thread_ledgers(oe, re_const_only)["diffs"]
        self.assertEqual(len(diffs), 4)
        self.assertEqual(diffs[0]["orig"], "regex::GroupInfo")
        self.assertEqual(diffs[0]["reb"], "ShotCalculator::seen")

    def test_multi_map_field_order_swaps_detected(self):
        # BanList: HashSet<IpAddr> (banned) before HashMap<u32, IpAddr> (by_connection).
        oe_ban = [orig_ev(0, "0x4503aa", "game_server_thread", delta=2)]
        re_ban_ok = [
            reb_ev(0, "HashSet<net::ip_addr::IpAddr> @ <GraphwarBanList>::new"),
            reb_ev(1, "HashMap<u32, net::ip_addr::IpAddr> @ <GraphwarBanList>::new"),
        ]
        self.assertEqual(compare_thread_ledgers(oe_ban, re_ban_ok)["diffs"], [])
        self.assertEqual(len(compare_thread_ledgers(oe_ban, [re_ban_ok[1], re_ban_ok[0]])["diffs"]), 2)

        # ServerConnHandler: connections before last_received.
        oe_conn = [orig_ev(0, "0x522a3a", "Rc::new_cyclic(GraphwarServerConnectionHandler)", delta=2)]
        re_conn_ok = [
            reb_ev(0, "HashMap<u32, ConnectionInfo<TcpStream>> @ <GraphwarServerConnectionHandler>::new"),
            reb_ev(1, "HashMap<u32, u32> @ <GraphwarServerConnectionHandler>::new"),
        ]
        self.assertEqual(compare_thread_ledgers(oe_conn, re_conn_ok)["diffs"], [])
        self.assertEqual(len(compare_thread_ledgers(oe_conn, [re_conn_ok[1], re_conn_ok[0]])["diffs"]), 2)

        # LifeData: alive (bool) before death_tick (u32).
        oe_life = [
            orig_ev(0, "0x523e3e", "Rc::new_cyclic(GraphwarLifeManager)"),
            orig_ev(1, "0x523e98", "Rc::new_cyclic(GraphwarLifeManager)"),
        ]
        re_life_ok = [
            reb_ev(0, "HashMap<u32, bool> @ <GraphwarLifeData>::new"),
            reb_ev(1, "HashMap<u32, u32> @ <GraphwarLifeData>::new"),
        ]
        self.assertEqual(compare_thread_ledgers(oe_life, re_life_ok)["diffs"], [])
        self.assertEqual(len(compare_thread_ledgers(oe_life, [re_life_ok[1], re_life_ok[0]])["diffs"]), 2)

        # EntityDrawer: closing_ticks (f64), sprites[0..3] (Sprite2D), name_labels (RichTextLabel).
        oe_ent = [orig_ev(0, "0x4b4047", "EntityDrawer::init", delta=5)]
        re_ent_ok = [
            reb_ev(0, "HashMap<u32, f64> @ <EntityDrawer as IControl>::init"),
            reb_ev(1, "HashMap<u32, gd::Gd<gd::Sprite2D>> @ <EntityDrawer as IControl>::init"),
            reb_ev(2, "HashMap<u32, gd::Gd<gd::Sprite2D>> @ <EntityDrawer as IControl>::init"),
            reb_ev(3, "HashMap<u32, gd::Gd<gd::Sprite2D>> @ <EntityDrawer as IControl>::init"),
            reb_ev(4, "HashMap<u32, gd::Gd<gd::RichTextLabel>> @ <EntityDrawer as IControl>::init"),
        ]
        self.assertEqual(compare_thread_ledgers(oe_ent, re_ent_ok)["diffs"], [])
        self.assertNotEqual(compare_thread_ledgers(oe_ent, list(reversed(re_ent_ok)))["diffs"], [])

        # TextureLoader: swapping axis and chat MUST fail.
        oe_tex = [
            orig_ev(0, "0x4c91cd", "GraphwarTextureLoader::new"),
            orig_ev(1, "0x4ce6db", "GraphwarTextureLoader::new"),
        ]
        re_tex_ok = [
            reb_ev(0, "HashMap<AxisMode, gd::Gd<gd::Texture2D>> @ <GraphwarTextureLoader>::load_with_slot"),
            reb_ev(1, "HashMap<ChatTextures, gd::Gd<gd::Texture2D>> @ <GraphwarTextureLoader>::load_with_slot"),
        ]
        self.assertEqual(compare_thread_ledgers(oe_tex, re_tex_ok)["diffs"], [])
        self.assertEqual(len(compare_thread_ledgers(oe_tex, [re_tex_ok[1], re_tex_ok[0]])["diffs"]), 2)

    def test_regex_map_type_prefix_precedence(self):
        ev = reb_ev(
            0,
            "HashMap<regex_automata::util::determinize::state::State, regex_automata::hybrid::id::LazyStateID> @ "
            "regex_automata::util::captures::GroupInfoInner::new",
        )
        self.assertEqual(canonical_reb(ev, []), "regex::DfaCache")

    def test_main_resubscribe_vs_deterministic_sub_and_dev_diag(self):
        oe = [
            orig_ev(0, "0x8bbfc2", "fn_0x8bbf90"),
            orig_ev(1, "0x3a28b1", "GraphwarRootNode::init"),
            orig_ev(2, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [tick_event]", ev="tick_event", resub=False),
            orig_ev(3, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [pos_info_event]", ev="pos_info_event", resub=False),
            orig_ev(4, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [tick_event]", ev="tick_event", resub=True),
            orig_ev(5, "0x3d4d3a", "GraphwarEventHandler::subscribe_to_event [pos_info_event]", ev="pos_info_event", resub=True),
            orig_ev(6, "0x4ad3b9", "GraphwarLevelManager::new"),
        ]
        # Permuting inside resubscribe_to_events (resub=True) is allowed; deterministic sub (resub=False) stays ordered.
        re_ok = [
            reb_ev(0, "HashMap<String, u16> @ <godot_core::meta::class_id::ClassIdCache>::new"),
            reb_ev(1, "HashMap<String, gd::Gd<gd::Control>> @ set_global_logger <- <GraphwarRootNode>"),
            reb_ev(2, "<GraphwarEventHandler>::subscribe_to_event", ev="tick_event", resub=False),
            reb_ev(3, "<GraphwarEventHandler>::subscribe_to_event", ev="pos_info_event", resub=False),
            reb_ev(4, "<GraphwarEventHandler>::subscribe_to_event", ev="pos_info_event", resub=True),
            reb_ev(5, "<GraphwarEventHandler>::subscribe_to_event", ev="tick_event", resub=True),
            reb_ev(6, "HashMap<String, LevelData> @ <GraphwarLevelManager>::new"),
        ]
        res = compare_main_ledger(oe, re_ok, strict_main=True)
        self.assertEqual(res["diffs"], [])
        self.assertEqual(res["resub_perm_blocks"], 1)

        # Swapping deterministic (non-resubscribe) sub:* events MUST fail!
        re_bad_det = copy.deepcopy(re_ok)
        re_bad_det[2]["ev"], re_bad_det[3]["ev"] = re_bad_det[3]["ev"], re_bad_det[2]["ev"]
        self.assertEqual(len(compare_main_ledger(oe, re_bad_det, strict_main=True)["diffs"]), 2)

        # Substituting an event inside resub:* MUST fail.
        re_bad_sub = copy.deepcopy(re_ok)
        re_bad_sub[4]["ev"] = "life_info_event"
        self.assertNotEqual(compare_main_ledger(oe, re_bad_sub, strict_main=True)["diffs"], [])

        # Adding a dev-only diagnostic map is accounted for in dev mode and rejected in strict_main mode.
        re_dev = copy.deepcopy(re_ok)
        re_dev.insert(2, reb_ev(2, "HashMap<usize, RootNodeDiagnostics> @ ROOT_DIAGNOSTICS::__rust_std_internal_init_fn"))
        dev_res = compare_main_ledger(oe, re_dev, strict_main=False)
        self.assertEqual(dev_res["diffs"], [])
        self.assertEqual(dev_res["dev_diag_count"], 1)
        strict_res = compare_main_ledger(oe, re_dev, strict_main=True)
        self.assertEqual(len(strict_res["diffs"]), 1)

    def test_tier3_polling_regex_validation(self):
        oe = [
            orig_ev(0, "0x3a28b1", "GraphwarRootNode::init"),
            orig_ev(1, "0x783dc6", "fn_0x783d10"),
            orig_ev(2, "0x778605", "fn_0x7785b0"),
            orig_ev(3, "0x778605", "fn_0x7785b0"),
            orig_ev(4, "0x479014", "BotData::new"),
        ]
        # Extra complete polling regex triple on rebuilt is accepted under allow_polling_regex=True.
        re_extra_rx = [
            reb_ev(0, "HashMap<String, gd::Gd<gd::Control>> @ <GraphwarRootNode>"),
            reb_ev(1, "HashMap<Arc<str>, regex_automata::util::primitives::SmallIndex> @ GroupInfoInner"),
            reb_ev(2, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid"),
            reb_ev(3, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid"),
            reb_ev(4, "HashMap<Arc<str>, regex_automata::util::primitives::SmallIndex> @ GroupInfoInner"),
            reb_ev(5, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid"),
            reb_ev(6, "HashMap<regex_automata::util::determinize::state::State, ...> @ regex_automata::hybrid"),
            reb_ev(7, "HashMap<u32, SoldierBotData> @ <BotData>::new"),
        ]
        ok = compare_main_ledger(oe, re_extra_rx, strict_main=True, allow_polling_regex=True)
        self.assertEqual(ok["diffs"], [])
        self.assertEqual((ok["orig_non_regex_biz"], ok["reb_non_regex_biz"]), (2, 2))
        self.assertEqual((ok["orig_regex_triples"], ok["reb_regex_triples"]), (1, 2))

        # Truncated/malformed regex triple MUST fail.
        re_bad_rx = re_extra_rx[:-2] + [re_extra_rx[-1]]
        self.assertNotEqual(compare_main_ledger(oe, re_bad_rx, strict_main=True, allow_polling_regex=True)["diffs"], [])

        # Missing non-regex business container (BotData::new) MUST fail even with allow_polling_regex=True!
        re_missing_biz = re_extra_rx[:-1]
        self.assertNotEqual(compare_main_ledger(oe, re_missing_biz, strict_main=True, allow_polling_regex=True)["diffs"], [])

        # When allow_polling_regex=False, orig_non_regex_biz/reb_non_regex_biz still exclude regex triples,
        # exact regex positioning is enforced, and malformed regex triples are rejected.
        re_exact = re_extra_rx[:4] + [re_extra_rx[-1]]
        strict_ok = compare_main_ledger(oe, re_exact, strict_main=True, allow_polling_regex=False)
        self.assertEqual(strict_ok["diffs"], [])
        self.assertEqual((strict_ok["orig_biz"], strict_ok["reb_biz"]), (5, 5))
        self.assertEqual((strict_ok["orig_non_regex_biz"], strict_ok["reb_non_regex_biz"]), (2, 2))
        self.assertEqual((strict_ok["orig_regex_triples"], strict_ok["reb_regex_triples"]), (1, 1))
        self.assertNotEqual(compare_main_ledger(oe, re_extra_rx, strict_main=True, allow_polling_regex=False)["diffs"], [])
        self.assertNotEqual(compare_main_ledger(oe, re_bad_rx, strict_main=True, allow_polling_regex=False)["diffs"], [])

    def test_canonical_reb_release_mapping_and_bounds(self):
        def rel_ev(label: str, *, delta: int = 1, rank: int = 0, ev: str | None = None, resub: bool = False) -> dict:
            return dict(
                ordinal=0, delta=delta, seq=0, phase="m1", site="0x4000",
                label=label, ev=ev, ctor=None, resub=resub, release=True, site_rank=rank,
            )

        self.assertEqual(
            canonical_reb_release(rel_ev("<gw2_rebuild::graphwar_game_server::GameServerData>::new", rank=0), 0, []),
            "EventHandler::new",
        )
        self.assertEqual(
            canonical_reb_release(rel_ev("<gw2_rebuild::graphwar_game_server::GameServerData>::new", rank=1), 0, []),
            "ModuleContainer::new",
        )
        # ICF-merged Rc::new_cyclic resolves concrete manager via caller symbol.
        icf_lbl = (
            "<gw2_rebuild::graphwar_soldier_manager::GraphwarSoldierManager>::new <- "
            "<alloc::rc::Rc<core::cell::RefCell<gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager>>>::new_cyclic_in"
        )
        self.assertEqual(canonical_reb_release(rel_ev(icf_lbl), 0, []), "GraphwarSoldierManager::new")
        # Merged delta=2 multi-map constructors split cleanly by sub-index.
        ban_ev = rel_ev("<gw2_rebuild::graphwar_ban_list::GraphwarBanList>::new", delta=2)
        self.assertEqual(canonical_reb_release(ban_ev, 0, []), "BanList::new#0(banned)")
        self.assertEqual(canonical_reb_release(ban_ev, 1, []), "BanList::new#1(by_connection)")
        # Out-of-bounds site rank degrades to an explicit mismatch tag instead of IndexError.
        self.assertTrue(
            canonical_reb_release(rel_ev("<GraphwarTextureLoader>::load_with_slot", rank=99), 0, []).startswith("REL_OOB:")
        )
        self.assertTrue(
            canonical_reb_release(rel_ev("<GraphwarLifeManager>::new", rank=5), 0, []).startswith("REL_OOB:")
        )
        self.assertTrue(
            canonical_reb_release(rel_ev("<EntityDrawer>::init", rank=3), 0, []).startswith("REL_OOB:")
        )

    def test_orig_fn_names_match_real_fdes(self):
        self.assertIn(0x3C2BC0, ORIG_FN_NAMES)
        self.assertNotIn(0x3C4790, ORIG_FN_NAMES)
        if ORIG_SO.exists():
            sites, all_fdes = extract_orig_k0_sites(ORIG_SO)
            fde_starts = {a for a, _ in all_fdes}
            for addr in ORIG_FN_NAMES:
                self.assertIn(addr, fde_starts)
            for s in sites:
                if s["fn"] <= 0x524518:
                    self.assertIn(s["fn"], ORIG_FN_NAMES)

    def test_fixtures_schema_and_invariants(self):
        ledger_rows = [l.split("\t") for l in LEDGER.read_text().splitlines() if l and not l.startswith("#")]
        self.assertEqual(len(ledger_rows) - 1, 177)
        self.assertEqual(ledger_rows[1][4], "EventHandler::new")
        self.assertEqual(ledger_rows[2][4], "ModuleContainer::new")

        if OUT.exists():
            rows = [json.loads(l) for l in OUT.read_text().splitlines() if l.strip()]
            names = [r["scenario"] for r in rows]
            self.assertIn("p1_mid", names)
            self.assertIn("p3_paired_turn", names)
            self.assertIn("p5_client_screens", names)
            for r in rows:
                self.assertEqual(r["gdext_orig"], 32)
                self.assertEqual(r["gdext_reb"], 27)
                self.assertEqual(r["dev_diag_count"], 0)
                self.assertEqual(r["main_diffs"], 0)
                self.assertEqual(r["main_non_regex_biz"], r["main_orig_biz"] - 3 * r["main_orig_regex_triples"])
                self.assertEqual(r["main_non_regex_biz"], r["main_reb_biz"] - 3 * r["main_reb_regex_triples"])
                if not r.get("polling_regex_allowed"):
                    self.assertEqual(r["main_orig_biz"], r["main_reb_biz"])
                    self.assertEqual(r["main_orig_regex_triples"], r["main_reb_regex_triples"])


if __name__ == "__main__":
    unittest.main()
