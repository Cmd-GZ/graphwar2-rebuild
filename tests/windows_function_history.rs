//! Windows PE writer regressions: owner mapping, corrected Option and full append order.
//! Static instruction anchors are recorded in fixtures/windows_function_history_evidence.json.
//! These tests protect the reconstruction; they are not a binary execution parity claim.

#[path = "../src/function_history_recorder.rs"]
mod function_history_recorder;
#[path = "../src/graphwar_soldier_manager.rs"]
mod graphwar_soldier_manager;

use function_history_recorder::{FunctionData, History, EVENT_FUNCTION_INFO_TAG};
use graphwar_soldier_manager::SoldierTable;

#[test]
fn windows_record_offsets_store_player_then_soldier() {
    // 0x1801023af stride32; 0x1801023c1 player+18; 0x1801023c6 soldier+1c.
    assert_eq!(std::mem::size_of::<FunctionData>(), 32);
    assert_eq!(std::mem::offset_of!(FunctionData, text), 0);
    assert_eq!(std::mem::offset_of!(FunctionData, player_id), 24);
    assert_eq!(std::mem::offset_of!(FunctionData, soldier_id), 28);
}

#[test]
fn corrected_none_skips_lookup_but_some_empty_is_a_record() {
    let mut history = History::new();
    let mut soldiers = SoldierTable::new();
    soldiers.set_silent(230, 229);

    // 0x18010225e/262: None exits before SoldierManager lookup.
    assert!(!history.handle_function_info_event(
        230, None, |_| panic!("None must not look up the owner"), EVENT_FUNCTION_INFO_TAG,
    ));
    assert!(!history.handle_function_info_event(
        230, Some("ignored".into()), |_| panic!("wrong tag must not look up the owner"),
        0x8000_0000_0000_0021,
    ));
    assert!(history.handle_function_info_event(
        230, Some(String::new()), |id| soldiers.owner_of(id), EVENT_FUNCTION_INFO_TAG,
    ));
    assert_eq!(history.entries(), &[FunctionData::new("", 229, 230)]);
    assert!(history.take_outbox().is_empty());
}

#[test]
fn recorded_player_is_the_resolved_owner_and_unknown_soldiers_are_skipped() {
    let mut history = History::new();
    let mut soldiers = SoldierTable::new();
    soldiers.set_silent(70_001, 90_007);

    // A missing soldier does not fall back to owner_id as a player (0x18010234b).
    assert!(!history.handle_function_info_event(
        90_007, Some("not a soldier".into()), |id| soldiers.owner_of(id), EVENT_FUNCTION_INFO_TAG,
    ));
    assert!(history.handle_function_info_event(
        70_001, Some("x + 1.250".into()), |id| soldiers.owner_of(id), EVENT_FUNCTION_INFO_TAG,
    ));
    soldiers.set_silent(70_001, 90_009);
    assert!(history.handle_function_info_event(
        70_001, Some("x + 1.250".into()), |id| soldiers.owner_of(id), EVENT_FUNCTION_INFO_TAG,
    ));
    assert_eq!(history.entries(), &[
        FunctionData::new("x + 1.250", 90_007, 70_001),
        FunctionData::new("x + 1.250", 90_009, 70_001),
    ]);
}

#[test]
fn full_append_history_retains_duplicates_and_has_no_4096_limit() {
    let mut history = History::new();
    let mut soldiers = SoldierTable::new();
    soldiers.set_silent(70_001, 90_007);
    soldiers.set_silent(70_002, 90_007);

    // Both soldiers share a player; duplicates must retain their own soldier identities.
    for index in 0..5_001 {
        let soldier = 70_001 + index % 2;
        assert!(history.handle_function_info_event(
            soldier, Some("x".into()), |id| soldiers.owner_of(id), EVENT_FUNCTION_INFO_TAG,
        ));
    }
    assert_eq!(history.len(), 5_001);
    assert_eq!(history.count_of("x"), 5_001);
    assert_eq!(history.entries()[0], FunctionData::new("x", 90_007, 70_001));
    assert_eq!(history.entries()[1], FunctionData::new("x", 90_007, 70_002));
    assert_eq!(history.entries()[5_000], FunctionData::new("x", 90_007, 70_001));
}
