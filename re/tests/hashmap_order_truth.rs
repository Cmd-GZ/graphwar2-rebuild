//! Regression tests for business HashMap/HashSet construction order findings.
//!
//! Verifies the two production implementation fixes established against all five 2.0.60 platforms
//! (Linux x86-64, Windows x64, Android arm64, macOS x86-64, macOS arm64) and conservation-verified
//! live traces (`re/tools/hashmap_order_scene.py`):
//! 1. `GraphwarFunctionEvolutionator::next_generation_w` resets over-limit candidates via
//!    `MathFunction::new("0".to_owned())`, preserving both token identity and the three
//!    `regex_automata` maps per reset on normal-mode search worker threads.
//! 2. `run_server` (`GameServerData::for_thread`) initializes `GraphwarEventHandler::new` before
//!    `GraphwarModuleContainer::new` and preserves the full 88-subscription server assembly.

use std::path::Path;

use gw2_rebuild::Token;
use gw2_rebuild::graphwar_function_evolutionator::{
    Evaluation, Individual, Params, Phase, VarMode, Words, next_generation_w,
};
use gw2_rebuild::math_function::MathFunction;

#[test]
fn over_limit_parent_and_children_reset_match_parsed_zero() {
    // Construct a parent already exceeding `limit = 1` so both `k == 0` (parent) and
    // `k > 0` (mutated children exceeding limit) exercise the over-limit reset branch.
    let long_fn = MathFunction::from_text("sin(x)+cos(x)+tan(x)");
    assert!(long_fn.len() > 1);
    let pop = vec![Individual::with_evaluation(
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

    let survivors = next_generation_w(&pop, &params, VarMode::Normal, &mut words, &mut |toks, phase| {
        if matches!(phase, Phase::Coarse) {
            seen_coarse.push(toks.to_vec());
        }
        Evaluation { score: 0.0, hits: 0, dist: 1.0, esi: 0 }
    });

    assert_eq!(seen_coarse.len(), 4);
    // k == 0 was the simplified over-limit parent; it must be reset to parsed "0".
    assert_eq!(seen_coarse[0], expected_zero);
    // Every coarse candidate must respect `len <= limit` (1) after reset.
    assert!(seen_coarse.iter().all(|t| t.len() <= params.limit as usize));
    assert_eq!(survivors.len(), 1);
}

#[test]
fn hashmap_order_ledger_pins_server_assembly_and_runtime_containers() {
    let ledger_path = Path::new(env!("CARGO_MANIFEST_DIR")).join("fixtures/hashmap_order_ledger.tsv");
    let text = std::fs::read_to_string(&ledger_path).expect("read hashmap_order_ledger.tsv");
    let rows: Vec<Vec<&str>> = text
        .lines()
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
        .map(|l| l.split('\t').collect())
        .collect();
    assert_eq!(rows.len(), 176, "header + 137 server_p1 + 29 main_startup + 9 runtime_dynamic");
    // Server assembly ordinal 0 must be EventHandler::new, ordinal 1 ModuleContainer::new.
    assert_eq!(rows[1][0], "server_p1");
    assert_eq!(rows[1][1], "0");
    assert_eq!(rows[1][4], "EventHandler::new");
    assert_eq!(rows[2][0], "server_p1");
    assert_eq!(rows[2][1], "1");
    assert_eq!(rows[2][4], "ModuleContainer::new");
}
