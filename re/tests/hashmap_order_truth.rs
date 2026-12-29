//! Regression tests for business HashMap/HashSet construction order findings.
//!
//! Verifies the two production implementation fixes established against all five 2.0.60 platforms
//! (Linux x86-64, Windows x64, Android arm64, macOS x86-64, macOS arm64) and conservation-verified
//! live traces (`re/tools/hashmap_order_scene.py`):
//! 1. `GraphwarFunctionEvolutionator::next_generation_w` resets over-limit candidates via
//!    `MathFunction::new("0".to_owned())`, consuming the exact three `regex_automata` maps
//!    (`1×GroupInfo` + `2×DfaCache`) per over-limit reset on normal-mode search worker threads.
//! 2. The server's concrete hashers are checked in graphwar_event_handler__tests.rs.

use std::path::Path;

use gw2_rebuild::Token;
use gw2_rebuild::_scaffold::evolution_trials::{next_generation_w, Params, Words};
use gw2_rebuild::graphwar_function_evolutionator::{
    Evaluation, FunctionResult, Phase, VarMode,
};
use gw2_rebuild::math_function::MathFunction;

#[path = "support/random_state.rs"]
mod random_state;
use random_state::ThreadHashProbe;

#[test]
fn over_limit_parent_and_children_reset_consumes_three_regex_maps_each() {
    // Run on an isolated thread so `RandomState::new::KEYS` is dedicated to this test.
    std::thread::spawn(|| {
        let probe = ThreadHashProbe::calibrate();
        // Construct a parent already exceeding `limit = 1` so both `k == 0` (parent) and
        // `k > 0` (mutated children exceeding limit) exercise the over-limit reset branch.
        let long_fn = MathFunction::from_text("sin(x)+cos(x)+tan(x)");
        assert!(long_fn.len() > 1);
        let pop = vec![FunctionResult::with_evaluation(
            long_fn.into_tokens(),
            Evaluation { score: 0.0, hits: 0, dist: 10.0, esi: 0 },
        )];
        let params = Params {
            generations: 1,
            population: 4,
            per_slot: 4,
            limit: 1,
        };
        let mut state = 0x1234_5678_9abc_def0u64;
        let mut next_u64 = || {
            state = state.wrapping_mul(6364136223846793005).wrapping_add(1);
            state
        };
        let mut words = Words::new(&mut next_u64);
        let mut seen_coarse: Vec<Vec<Token>> = Vec::new();
        let expected_zero = MathFunction::new("0".to_owned()).into_tokens();
        assert_eq!(expected_zero, vec![Token::constant(0.0)]);

        let k0_before = probe.next_k0();
        let survivors = next_generation_w(&pop, &params, VarMode::Normal, &mut words, &mut |toks, phase| {
            if matches!(phase, Phase::Coarse) {
                seen_coarse.push(toks.to_vec());
            }
            Evaluation { score: 0.0, hits: 0, dist: 1.0, esi: 0 }
        });
        let k0_after = probe.next_k0();
        let maps_created = k0_after.wrapping_sub(k0_before).wrapping_sub(1);

        assert_eq!(seen_coarse.len(), 4);
        assert_eq!(seen_coarse[0], expected_zero);
        assert!(seen_coarse.iter().all(|t| t.len() <= params.limit as usize));
        assert_eq!(survivors.len(), 1);
        // At least k == 0 (and every over-limit child) must call MathFunction::new("0"), each
        // constructing 3 regex_automata HashMaps (1×GroupInfo + 2×DfaCache).
        assert!(maps_created >= 3, "over-limit reset must construct regex maps, got {maps_created}");
        assert_eq!(maps_created % 3, 0, "each over-limit reset must construct exactly 3 regex maps");
        let reset_count = seen_coarse.iter().filter(|t| **t == expected_zero).count() as u64;
        assert_eq!(
            maps_created,
            reset_count * 3,
            "expected 3 regex maps per reset ({reset_count} resets), got {maps_created}"
        );
    })
    .join()
    .expect("over-limit reset test thread panicked");
}

#[test]
fn hashmap_order_ledger_pins_all_scopes_and_invariants() {
    let ledger_path = Path::new(env!("CARGO_MANIFEST_DIR")).join("fixtures/hashmap_order_ledger.tsv");
    let text = std::fs::read_to_string(&ledger_path).expect("read hashmap_order_ledger.tsv");
    let rows: Vec<Vec<&str>> = text
        .lines()
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
        .map(|l| l.split('\t').collect())
        .collect();
    assert_eq!(
        rows.len(),
        178,
        "header + 137 server_p1 + 29 main_startup + 3 client_room_open + 8 runtime_dynamic"
    );
    assert_eq!(rows[1][0], "server_p1");
    assert_eq!(rows[1][1], "0");
    assert_eq!(rows[1][4], "EventHandler::new");
    assert_eq!(rows[2][0], "server_p1");
    assert_eq!(rows[2][1], "1");
    assert_eq!(rows[2][4], "ModuleContainer::new");

    let client_rows: Vec<&Vec<&str>> = rows.iter().filter(|r| r[0] == "client_room_open").collect();
    assert_eq!(client_rows.len(), 3);
    assert_eq!(client_rows[0][4], "EventHandler::new");
    assert_eq!(client_rows[1][4], "ModuleContainer::new");
    assert_eq!(client_rows[2][4], "GraphwarComputerPlayerManager::new");
}
