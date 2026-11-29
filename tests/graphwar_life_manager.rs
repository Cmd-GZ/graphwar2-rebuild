//! Regression protection for the recovered three-store LifeManager contract.
//! Semantics: fixtures/windows_execution_timing_truth.json life_manager_appendix,
//! Windows RVAs 0x11b447 (queue append), 0x11b575 (exact bucket remove),
//! 0x11b5ad (dead/mode1 commit), 0x11c0de (mode0 erases death metadata).
//! Constructed manager tests are not a whole-manager original-binary oracle.

use gw2_rebuild::events::Event;
use gw2_rebuild::graphwar_life_manager::{LifeState, Status, TICK_EVENT_TAG};

#[test]
fn pending_queue_does_not_write_either_shared_data_table() {
    let mut life = LifeState::new();
    life.set(231, Status::Alive, None);
    life.set_queued_death(231, 238);
    life.set_queued_death(230, 953);
    assert_eq!(life.status(231), Some(Status::Alive));
    assert_eq!(life.status(230), None, "queue notification does not invent a live/dead entity");
    assert_eq!(life.lens(), (1, 0), "lens protects the original shared Data two tables");
    assert_eq!(life.pending_count(), 2);
    assert_eq!(life.get_death_tick(231), None);
    assert_eq!(life.get_death_tick(230), None);
    assert_eq!(life.take_outbox(), vec![Event::LifeQueuedDeath, Event::LifeQueuedDeath]);
}

#[test]
fn missed_tick_does_not_consume_an_earlier_bucket() {
    let mut life = LifeState::new();
    life.set(231, Status::Alive, None);
    life.set_queued_death(231, 238);
    let _ = life.take_outbox();
    assert!(life.handle_tick(237).is_empty());
    assert!(life.handle_tick(239).is_empty(), "original exact remove_entry does not scan <= current tick");
    assert_eq!(life.get_alive(231), 1);
    assert_eq!(life.get_death_tick(231), None);
    assert_eq!(life.pending_count(), 1);
    assert!(life.take_outbox().is_empty());
    // A driver must deliver the missing integer TickEvent, not ask the manager
    // to reinterpret a later TickEvent as a range.
    assert_eq!(life.handle_tick(238), vec![231]);
    assert_eq!(life.get_alive(231), 0);
    assert_eq!(life.get_death_tick(231), Some(238));
    assert_eq!(life.take_outbox(), vec![Event::LifeInfo]);
    assert!(life.handle_tick(238).is_empty());
    assert!(life.handle_tick(240).is_empty());
    assert!(life.take_outbox().is_empty());
}

#[test]
fn same_tick_append_order_and_duplicates_survive_commit() {
    let mut life = LifeState::new();
    for id in [231, 230] {
        life.set(id, Status::Alive, None);
    }
    for id in [231, 230, 231] {
        life.set_queued_death(id, 238);
    }
    assert_eq!(life.pending_deaths[&238], vec![231, 230, 231]);
    assert_eq!(life.pending_count(), 3);
    assert_eq!(life.take_outbox(), vec![Event::LifeQueuedDeath; 3]);
    assert_eq!(life.handle_tick(238), vec![231, 230, 231]);
    assert_eq!(life.pending_count(), 0);
    assert_eq!(life.lens(), (2, 2));
    assert_eq!(life.get_death_tick(231), Some(238));
    assert_eq!(life.get_death_tick(230), Some(238));
    assert_eq!(life.take_outbox(), vec![Event::LifeInfo; 3], "one mode1 broadcast for every queued Vec entry");
    assert!(life.handle_tick(238).is_empty());
    assert!(life.take_outbox().is_empty());
}

#[test]
fn mode0_restore_clears_history_without_canceling_future_pending() {
    let mut life = LifeState::new();
    life.set(231, Status::Alive, None);
    life.set_queued_death(231, 238);
    life.set_queued_death(231, 953);
    let _ = life.take_outbox();
    assert_eq!(life.handle_tick(238), vec![231]);
    assert_eq!(life.get_death_tick(231), Some(238));
    assert_eq!(life.take_outbox(), vec![Event::LifeInfo]);
    life.set_alive(231, true);
    assert_eq!(life.get_alive(231), 1);
    assert_eq!(life.get_death_tick(231), None);
    assert_eq!(life.lens(), (1, 0));
    assert_eq!(life.pending_count(), 1, "mode0 touches shared Data, not the manager's future bucket");
    assert_eq!(life.take_outbox(), vec![Event::LifeInfo]);
    assert!(life.handle_tick(952).is_empty());
    assert_eq!(life.handle_tick(953), vec![231]);
    assert_eq!(life.get_alive(231), 0);
    assert_eq!(life.get_death_tick(231), Some(953));
    assert_eq!(life.take_outbox(), vec![Event::LifeInfo]);
}

#[test]
fn raw_mode0_death_also_erases_previous_actual_tick() {
    let mut life = LifeState::new();
    life.set(7, Status::Dead, Some(120));
    assert_eq!(life.lens(), (1, 1));
    assert_eq!(life.get_death_tick(7), Some(120));
    assert_eq!(life.pending_count(), 0);
    life.set(7, Status::Dead, None);
    assert_eq!(life.status(7), Some(Status::Dead));
    assert_eq!(life.get_death_tick(7), None, "mode!=1 removes metadata even when alive remains false");
    assert_eq!(life.lens(), (1, 0));
    assert!(life.take_outbox().is_empty(), "raw set remains a storage primitive, not a broadcaster");
    life.set(7, Status::Dead, Some(120));
    life.set_alive(7, false);
    assert_eq!(life.get_death_tick(7), None);
    assert_eq!(life.take_outbox(), vec![Event::LifeInfo]);
}

#[test]
fn record_introspection_never_reads_or_removes_pending() {
    let mut life = LifeState::new();
    life.set(7, Status::Alive, None);
    life.set_queued_death(7, 120);
    assert_eq!(life.take_death_record(7), None);
    assert_eq!(life.take_queued_death(7), None, "legacy alias means actual record, not the future queue");
    assert_eq!(life.pending_count(), 1);
    assert_eq!(life.get_alive(7), 1);
    life.set(7, Status::Dead, Some(119));
    assert_eq!(life.take_death_record(7), Some(119));
    assert_eq!(life.pending_count(), 1);
    assert_eq!(life.handle_tick(120), vec![7]);
    assert_eq!(life.get_death_tick(7), Some(120));
    assert_eq!(life.take_queued_death(7), Some(120));
    assert_eq!(life.pending_count(), 0);
}

#[test]
fn queue_notice_preserves_existing_actual_record_until_commit_or_mode0() {
    let mut life = LifeState::new();
    life.set(231, Status::Dead, Some(238));
    life.set_queued_death(231, 953);
    assert_eq!(life.get_alive(231), 0);
    assert_eq!(life.get_death_tick(231), Some(238));
    assert_eq!(life.lens(), (1, 1));
    assert_eq!(life.pending_count(), 1);
    assert_eq!(life.handle_tick(953), vec![231]);
    assert_eq!(life.get_death_tick(231), Some(953));
}

#[test]
fn exact_buckets_do_not_order_wrapped_u32_ticks() {
    let mut life = LifeState::new();
    life.set(231, Status::Alive, None);
    life.set(230, Status::Alive, None);
    life.set_queued_death(231, u32::MAX);
    life.set_queued_death(230, 0);
    let _ = life.take_outbox();
    assert_eq!(life.handle_tick(0), vec![230]);
    assert_eq!(life.get_alive(231), 1);
    assert_eq!(life.get_death_tick(231), None);
    assert_eq!(life.get_death_tick(230), Some(0));
    assert_eq!(life.pending_count(), 1);
    assert_eq!(life.handle_tick(u32::MAX), vec![231]);
    assert_eq!(life.get_death_tick(231), Some(u32::MAX));
    assert_eq!(life.take_outbox(), vec![Event::LifeInfo, Event::LifeInfo]);
}

#[test]
fn wrong_tick_tag_leaves_queue_and_data_untouched() {
    let mut life = LifeState::new();
    life.set(231, Status::Alive, None);
    life.set_queued_death(231, 238);
    let _ = life.take_outbox();
    assert_eq!(life.handle_tick_event(14, 238), Err(()));
    assert_eq!(life.get_alive(231), 1);
    assert_eq!(life.get_death_tick(231), None);
    assert_eq!(life.pending_count(), 1);
    assert!(life.take_outbox().is_empty());
    assert_eq!(life.handle_tick_event(TICK_EVENT_TAG, 238), Ok(vec![(231, 238)]));
    assert_eq!(life.take_outbox(), vec![Event::LifeInfo]);
}

#[test]
fn official_capture_ids_and_death_ticks_commit_only_at_the_scheduled_tick() {
    let truth: serde_json::Value = serde_json::from_str(include_str!(
        "../fixtures/windows_execution_timing_truth.json"
    )).unwrap();
    let mut checked = 0;
    for case in truth["cases"].as_array().unwrap() {
        let (Some(id), Some(tick)) = (case["target_id"].as_u64(), case["observed_wire"]["death_tick"].as_u64()) else {
            continue;
        };
        let id = u32::try_from(id).unwrap();
        let tick = u32::try_from(tick).unwrap();
        let mut life = LifeState::new();
        life.set(id, Status::Alive, None);
        life.set_queued_death(id, tick);
        assert_eq!(life.take_outbox(), vec![Event::LifeQueuedDeath]);
        assert!(life.handle_tick(tick - 1).is_empty());
        assert_eq!(life.get_alive(id), 1);
        assert_eq!(life.get_death_tick(id), None);
        assert_eq!(life.handle_tick(tick), vec![id]);
        assert_eq!(life.get_alive(id), 0);
        assert_eq!(life.get_death_tick(id), Some(tick));
        assert_eq!(life.take_outbox(), vec![Event::LifeInfo]);
        assert!(life.handle_tick(tick + 1).is_empty());
        assert_eq!(life.get_death_tick(id), Some(tick));
        checked += 1;
    }
    assert_eq!(checked, 2, "both frozen official death cases must exercise this test");
}

#[test]
fn life_model_and_authoritative_match_remain_send() {
    fn assert_send<T: Send>() {}
    assert_send::<LifeState>();
    assert_send::<gw2_rebuild::game::Match>();
}
