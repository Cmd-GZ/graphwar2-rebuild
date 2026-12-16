//! Full-client Linux traces up to the first order-dependent player removal.
//! The event handler's unit test also replays the recorded bucket order for all 62 steps.
include!("support/manager_sync.rs");

#[test]
fn sync_updates_preserve_payloads_and_reclaim_at_the_manager_clock() {
    exercise(58, |_, _| {});
}
