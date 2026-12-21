//! Regression tests for business HashMap/HashSet construction order findings.
//!
//! Verifies the two production implementation fixes established against all five 2.0.60 platforms
//! (Linux x86-64, Windows x64, Android arm64, macOS x86-64, macOS arm64) and conservation-verified
//! live traces (`re/tools/hashmap_order_scene.py`):
//! 1. `GraphwarFunctionEvolutionator::next_generation_w` resets over-limit candidates via
//!    `MathFunction::new("0".to_owned())`, consuming the exact three `regex_automata` maps
//!    (`1×GroupInfo` + `2×DfaCache`) per over-limit reset on normal-mode search worker threads.
//! 2. `GameServerData::new` initializes `GraphwarEventHandler::new` (ordinal 0) before
//!    `GraphwarModuleContainer::new` (ordinal 1), and `assemble` constructs the full 115 startup
//!    maps (including all 88 event subscriptions with duplicate-subscription map construction).

use std::collections::hash_map::RandomState;
use std::path::Path;
use std::sync::{Arc, Mutex};

use gw2_rebuild::Token;
use gw2_rebuild::graphwar_function_evolutionator::{
    Evaluation, Individual, Params, Phase, VarMode, Words, next_generation_w,
};
use gw2_rebuild::graphwar_game_info::GameInfo;
use gw2_rebuild::graphwar_game_server::GameServerData;
use gw2_rebuild::math_function::MathFunction;

/// Self-calibrating reader for the current thread's `RandomState::new::KEYS` `(k0, k1)` state.
///
/// Creates two consecutive `RandomState` values to discover which 8-byte lane increments by `+1`
/// (`k0`) and which remains invariant (`k1`), avoiding any assumption about struct field layout.
struct ThreadHashProbe {
    k0_lane: usize,
    k1: u64,
}

impl ThreadHashProbe {
    fn words(rs: RandomState) -> [u64; 2] {
        assert_eq!(std::mem::size_of::<RandomState>(), 16);
        // SAFETY: `RandomState` is two `u64` SipHash keys `(k0, k1)` with no padding or drop glue.
        unsafe { std::mem::transmute::<RandomState, [u64; 2]>(rs) }
    }

    fn calibrate() -> Self {
        let a = Self::words(RandomState::new());
        let b = Self::words(RandomState::new());
        if b[0] == a[0].wrapping_add(1) && b[1] == a[1] {
            Self { k0_lane: 0, k1: a[1] }
        } else if b[1] == a[1].wrapping_add(1) && b[0] == a[0] {
            Self { k0_lane: 1, k1: a[0] }
        } else {
            panic!("failed to calibrate RandomState k0 lane: a={a:?} b={b:?}");
        }
    }

    /// Consumes one `RandomState::new()` and returns the `k0` value it received.
    fn next_k0(&self) -> u64 {
        let w = Self::words(RandomState::new());
        assert_eq!(w[1 - self.k0_lane], self.k1, "thread-local k1 changed");
        w[self.k0_lane]
    }

    /// Scans the raw `u64`-aligned words of `value` for this thread's `k1` and returns the
    /// adjacent `k0` word stored inside its embedded `RandomState`.
    fn find_embedded_k0<T>(&self, value: &T) -> u64 {
        let size = std::mem::size_of::<T>();
        assert!(size >= 16 && size % 8 == 0);
        // SAFETY: reading initialized bytes of a single struct as aligned `u64` words to locate
        // the `k1` sentinel written by `RandomState::new()`.
        let words = unsafe { std::slice::from_raw_parts((value as *const T).cast::<u64>(), size / 8) };
        let mut found = Vec::new();
        for idx in 0..words.len() {
            if words[idx] == self.k1 {
                if self.k0_lane == 0 && idx > 0 {
                    found.push(words[idx - 1]);
                } else if self.k0_lane == 1 && idx + 1 < words.len() {
                    found.push(words[idx + 1]);
                }
            }
        }
        assert_eq!(found.len(), 1, "expected exactly one embedded RandomState with thread k1");
        found[0]
    }
}

#[test]
fn over_limit_parent_and_children_reset_consumes_three_regex_maps_each() {
    // Run on an isolated thread so `RandomState::new::KEYS` is dedicated to this test.
    std::thread::spawn(|| {
        let probe = ThreadHashProbe::calibrate();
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
fn game_server_data_new_constructs_event_handler_before_module_container() {
    std::thread::spawn(|| {
        let probe = ThreadHashProbe::calibrate();
        let k0_before = probe.next_k0();

        let mut data = GameServerData::new(
            Arc::new(Mutex::new(false)),
            Arc::new(Mutex::new(GameInfo::default())),
        );
        let k0_after_new = probe.next_k0();
        assert_eq!(
            k0_after_new.wrapping_sub(k0_before).wrapping_sub(1),
            2,
            "GameServerData::new must construct exactly 2 HashMaps"
        );

        let eh_k0 = probe.find_embedded_k0(&data.event_handler);
        let mc_k0 = probe.find_embedded_k0(&*data.modules.borrow());
        assert_eq!(
            eh_k0,
            k0_before.wrapping_add(1),
            "ordinal 0 must be GraphwarEventHandler::new"
        );
        assert_eq!(
            mc_k0,
            k0_before.wrapping_add(2),
            "ordinal 1 must be GraphwarModuleContainer::new"
        );

        let listener = std::net::TcpListener::bind("127.0.0.1:0").expect("bind loopback");
        data.assemble(listener, false);
        let k0_after_assemble = probe.next_k0();
        // `server_p1` ordinals 2..=114 = 113 HashMaps/HashSets constructed inside `assemble`
        // (25 manager containers + 88 event subscription maps, including duplicate subscriptions).
        let assemble_maps = k0_after_assemble.wrapping_sub(k0_after_new).wrapping_sub(1);
        assert_eq!(
            assemble_maps, 113,
            "GameServerData::assemble must construct 113 maps (25 manager maps + 88 subscriptions)"
        );
    })
    .join()
    .expect("server startup order test thread panicked");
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
