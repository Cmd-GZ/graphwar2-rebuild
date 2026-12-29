//! Only the monotonic clock is substituted. Run the actual live client,
//! including the backend-owned player, queue, and managers.
use crate::_scaffold::replay_reader_model::load_game;
use crate::graphwar_backend::GraphwarBackend;
use crate::graphwar_effect_manager::GraphwarEffectManager;
use crate::_scaffold::live_runtime::LiveGameClient;
use crate::graphwar_game_recorder::EventInfo;
use crate::graphwar_game_state_manager::GraphwarGameStateManager;
use crate::graphwar_name_manager::GraphwarNameManager;
use crate::graphwar_replay_player::GraphwarReplayPlayer;
use crate::graphwar_tick_handler::GraphwarTickHandler;
use std::cell::{Cell, RefCell};
use std::collections::{HashMap, VecDeque};
use std::rc::Rc;
use std::time::{Duration, Instant};

pub(crate) type Delivery = (usize, u16, u32, u32);

thread_local! {
    static NOW: Cell<Option<Instant>> = const { Cell::new(None) };
    static SAMPLES: RefCell<Option<VecDeque<Instant>>> = const { RefCell::new(None) };
}

/// Supply exactly the reads expected inside one clock operation.
pub(crate) fn with_samples<const N: usize>(times: [Instant; N], run: impl FnOnce()) {
    assert!(NOW.get().is_none() && SAMPLES.with_borrow(Option::is_none));
    let _guard = ClockGuard;
    SAMPLES.set(Some(times.into()));
    run();
    assert!(SAMPLES.take().unwrap().is_empty(), "unused clock sample");
}

pub(crate) fn read_clock() -> Instant {
    SAMPLES.with_borrow_mut(|samples| match samples {
        Some(times) => times.pop_front().expect("unexpected clock read"),
        None => NOW.get().unwrap_or_else(Instant::now),
    })
}

pub(crate) fn sample(
    player: &GraphwarReplayPlayer,
    target: &crate::graphwar_game_client::GraphwarGameClient,
) -> Option<Delivery> {
    NOW.get()?;
    let index = player.cursor.unwrap();
    let tag = player.events[index].event.wire_tag();
    let tick = target.get_module::<GraphwarTickHandler>().borrow().current_tick();
    Some((index, tag, tick, player.tick))
}

fn take_deliveries(client: &LiveGameClient) -> Vec<Delivery> {
    crate::_scaffold::live_client_diagnostics::with_mut(client.diag_key_id(), |diag| {
        std::mem::take(&mut diag.replay_deliveries)
    })
}

struct ClockGuard;
impl Drop for ClockGuard {
    fn drop(&mut self) {
        NOW.set(None);
        SAMPLES.set(None);
    }
}

#[derive(serde::Deserialize)]
struct Session {
    case: String,
    rows: Option<Vec<EventInfo>>,
    steps: Vec<Step>,
}

#[derive(serde::Deserialize)]
struct Step {
    op: String,
    dt: u64,
    calls: String,
    events: Vec<Delivery>,
    cursor: Option<usize>,
    tick: u32,
    clock: u32,
    state: u8,
    pending_fire: Vec<u32>,
    queued: usize,
    staged: usize,
    names: usize,
    effects: usize,
    base: i64,
    elapsed: u64,
    frozen: Option<i64>,
    checkpoints: Option<Vec<u32>>,
    clips: Option<Vec<u32>>,
}

fn run(session: Session, through_backend: bool, snapshot: &std::path::Path) {
    let row_data = session.rows.unwrap_or_else(|| {
        let raw = std::fs::read(snapshot.join(&session.case)).expect("missing replay clock input");
        load_game(&session.case, &raw)
    });
    let epoch = Instant::now() + Duration::from_secs(1_000_000);
    let mut now = epoch;
    let relative = |t: Instant| {
        if t < epoch {
            -((epoch - t).as_nanos() as i64)
        } else {
            (t - epoch).as_nanos() as i64
        }
    };
    let _guard = ClockGuard;
    NOW.set(Some(now));
    let backend = Rc::new(RefCell::new(GraphwarBackend::default()));
    let events = crate::_scaffold::plane_events::PlaneEvents::subscribe(&mut backend.borrow_mut());
    let mut client = LiveGameClient::from_replay_on(backend.clone(), Some(events), row_data);
    let modules = client.remote_host.modules().upgrade().unwrap();
    let mut ticks = 0;
    let mut dispatched = HashMap::<String, u32>::new();
    for (index, s) in session.steps.into_iter().enumerate() {
        now += Duration::from_nanos(s.dt);
        NOW.set(Some(now));
        let context = format!(
            "{}[{index}] {} backend={through_backend}",
            session.case, s.op
        );
        match s.op.as_str() {
            "open" => assert_eq!(index, 0),
            "frame" => {
                if through_backend {
                    let target = RefCell::new(&mut client);
                    let replayed = Cell::new(false);
                    let mut stepped = false;
                    backend.borrow_mut().process(
                        |player, core| {
                            assert!(!replayed.replace(true), "{context}");
                            target.borrow_mut().process_replay_player(player, core);
                        },
                        |core, is_replay| {
                            assert!(is_replay && replayed.get(), "{context}");
                            target.borrow_mut().process_game_client(core);
                            stepped = true;
                        },
                    );
                    assert!(stepped, "{context}");
                } else {
                    client.process();
                }
                assert_eq!(
                    client.last_frame_ticks as usize,
                    s.calls.matches('T').count(),
                    "{context}"
                );
            }
            "next" => client.replay_next_checkpoint(),
            "previous" => client.replay_prev_checkpoint(),
            "first" => client.replay_first_checkpoint(),
            "toggle" => {
                client.replay_toggle_pause();
            }
            "pause" => {
                client.replay_set_paused(true);
            }
            "step" => client.replay_next_tick(),
            _ => unreachable!(),
        }
        assert!(
            Rc::ptr_eq(&modules, &backend.borrow().client.as_ref().unwrap().modules),
            "{context}"
        );
        let player = client.replay_player().unwrap();
        assert!(std::ptr::eq(
            backend.borrow().replay.as_ref().unwrap(),
            &*player
        ));
        if let Some(checkpoints) = s.checkpoints {
            assert_eq!(player.checkpoints, checkpoints, "{context}");
            assert_eq!(player.clip_checkpoints, s.clips.unwrap(), "{context}");
        }
        assert_eq!(
            (player.cursor, player.tick),
            (s.cursor, s.tick),
            "{context}"
        );
        assert_eq!(
            take_deliveries(&client),
            s.events,
            "{context} dispatch order and clocks"
        );
        for (i, tag, _, _) in s.events {
            let event = player.events[i].event.event();
            assert_eq!(event.wire_tag(), tag, "{context}");
            *dispatched.entry(format!("{event:?}")).or_default() += 1;
        }
        assert_eq!(client.event_counts(), dispatched, "{context}");
        assert_eq!(
            client.module::<GraphwarGameStateManager>().borrow().pending_fire,
            s.pending_fire,
            "{context} pending soldiers"
        );
        ticks += (s.calls.matches('I').count() + s.calls.matches('T').count()) as u64;
        assert_eq!(client.ticks_processed(), ticks, "{context}");
        let clock = client.module::<GraphwarTickHandler>();
        let clock = clock.borrow();
        assert_eq!(clock.current_tick, s.clock, "{context}");
        assert_eq!(relative(clock.base), s.base, "{context}");
        assert_eq!(clock.elapsed.as_nanos() as u64, s.elapsed, "{context}");
        assert_eq!(clock.frozen_now.map(relative), s.frozen, "{context}");
        assert_eq!(client.game_state_byte(), s.state, "{context}");
        let queue = client.remote_host.event_queue().borrow();
        assert_eq!(
            (queue.len(), queue.staged_len()),
            (s.queued, s.staged),
            "{context}"
        );
        assert_eq!(
            client.module::<GraphwarNameManager>().borrow().names.len(),
            s.names,
            "{context}"
        );
        assert_eq!(
            client.module::<GraphwarEffectManager>().borrow().len(),
            s.effects,
            "{context}"
        );
    }
}

#[test]
fn deliveries_stay_with_their_live_client_across_rewind() {
    use crate::graphwar_event::{GraphwarEvent, NameInfoEvent};

    let _guard = ClockGuard;
    NOW.set(Some(Instant::now()));
    let open = |n| {
        let events = (0..=n)
            .map(|i| EventInfo {
                tick: if i == n { 2 } else { 0 },
                event: GraphwarEvent::NameInfo(NameInfoEvent { entity_id: i, name: i.to_string() }),
            })
            .collect();
        LiveGameClient::from_replay_with_config(events, None, Rc::default())
    };
    let mut a = open(1u32);
    let b = open(2);
    assert_eq!(a.current_tick(), 2);
    let first = (0, 60, 0, 0);
    assert_eq!(take_deliveries(&a), [first]);
    a.replay_seek_tick(0);
    assert_eq!(take_deliveries(&b), [first, (1, 60, 0, 0)]);
    assert_eq!(take_deliveries(&a), [first]);
    assert!(take_deliveries(&b).is_empty());
}

#[test]
fn backend_clock_queue_and_manager_state_follow_original() {
    use std::io::Write;

    let snapshot = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join(".reference/replays/gw2-replays-snapshot/replays");
    let local = snapshot.try_exists().expect("cannot check frozen replay snapshot");
    if local {
        assert!(snapshot.is_dir(), "expected a frozen replay directory");
    }
    let (mut embedded, mut frozen, mut skipped) = ((0, 0), (0, 0), 0);
    for line in include_str!("../../fixtures/replay_player_truth.jsonl")
        .lines()
        .filter(|l| l.starts_with("{\"case\""))
    {
        for through_backend in [true, false] {
            let session: Session = serde_json::from_str(line).unwrap();
            let count = if session.rows.is_some() {
                &mut embedded
            } else if local {
                &mut frozen
            } else {
                skipped += 1;
                continue;
            };
            count.0 += 1;
            count.1 += session.steps.len();
            run(session, through_backend, &snapshot);
        }
    }
    assert_eq!(embedded, (22, 216));
    eprintln!("22 embedded replay sessions checked (216 steps)");
    if local {
        assert_eq!(frozen, (6, 90));
        eprintln!("6 frozen replay sessions checked (90 steps)");
    } else {
        assert_eq!(skipped, 6);
        assert_ne!(
            std::env::var("GW2_REQUIRE_REPLAY_SNAPSHOT").as_deref(),
            Ok("1"),
            "required frozen replay snapshot is missing"
        );
        writeln!(
            std::io::stderr(),
            "SKIP {skipped} replay clock sessions: frozen snapshot unavailable"
        ).unwrap();
    }
}

#[test]
fn running_and_frozen_clocks_match_original_durations_and_fractional_bits() {
    use serde_json::{json, Value};
    use std::panic::{catch_unwind, AssertUnwindSafe};

    fn result(f: impl FnOnce() -> Value) -> Value {
        match catch_unwind(AssertUnwindSafe(f)) {
            Ok(value) => value,
            Err(e) => {
                if let Some(s) = e.downcast_ref::<String>() {
                    json!(s)
                } else {
                    json!(e.downcast_ref::<&str>().expect("expected a duration error"))
                }
            }
        }
    }

    let host_sub_panic = result(|| {
        let _ = std::hint::black_box(Duration::ZERO) - Duration::from_nanos(1);
        json!(null)
    });
    let host_add_panic = result(|| {
        let _ = std::hint::black_box(Duration::MAX) + Duration::from_nanos(1);
        json!(null)
    });
    assert!(host_sub_panic.is_string(), "expected Duration::sub to panic");
    assert!(host_add_panic.is_string(), "expected Duration::add to panic");
    let normalize_expected = |expected: &Value| -> Value {
        match expected.as_str() {
            Some("overflow when subtracting durations") => host_sub_panic.clone(),
            Some("overflow when adding durations") => host_add_panic.clone(),
            _ => expected.clone(),
        }
    };

    let _guard = ClockGuard;
    let origin = Instant::now();
    for line in include_str!("../../fixtures/tick_getters.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let mut clock = GraphwarTickHandler::default();
        clock.base = origin + Duration::from_nanos(row["base"].as_u64().unwrap());
        let now = origin + Duration::from_nanos(row["now"].as_u64().unwrap());
        let (s, ns): (u64, u32) = serde_json::from_value(row["elapsed"].clone()).unwrap();
        clock.elapsed = Duration::new(s, ns);
        clock.current_tick = serde_json::from_value(row["tick"].clone()).unwrap();
        for frozen in [false, true] {
            NOW.set(Some(if frozen { origin } else { now }));
            clock.frozen_now = frozen.then_some(now);
            let wait = result(|| json!(clock.get_time_to_tick().map(|d| (d.as_secs(), d.subsec_nanos()))));
            let fractional = result(|| json!(format!("{:016x}", clock.get_fractional_tick().to_bits())));
            assert_eq!(wait, normalize_expected(&row["wait"]), "{line}, frozen={frozen}");
            assert_eq!(
                fractional,
                normalize_expected(&row["fractional"]),
                "{line}, frozen={frozen}"
            );
            if !wait.is_string() {
                assert_eq!(clock.should_tick(), wait.is_null(), "{line}, frozen={frozen}");
            }
        }
    }
}

#[test]
fn a_foreign_watch_can_unsubscribe_without_sampling_its_clock() {
    use super::probe::{ClockOp, Observer, Subscription};
    use crate::graphwar_game_client::GraphwarGameClient;
    use crate::graphwar_event::{GraphwarEvent, NameInfoEvent};
    struct Watch(Rc<Cell<usize>>, Rc<RefCell<Option<Subscription>>>);
    impl Observer for Watch {
        fn delivery(&self, _: &EventInfo) {
            self.1.borrow_mut().take();
        }
        fn step(&self) {}
        fn clock(&self, op: ClockOp) {
            if op == ClockOp::Read {
                self.0.set(self.0.get() + 1);
            }
        }
    }
    let _guard = ClockGuard;
    NOW.set(Some(Instant::now()));
    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let mut player = GraphwarReplayPlayer::new(vec![EventInfo {
        tick: 0,
        event: GraphwarEvent::NameInfo(NameInfoEvent { entity_id: 1, name: "test".into() }),
    }]);
    let reads = Rc::new(Cell::new(0));
    let watch = Rc::new(RefCell::new(None));
    watch.replace(Some(Subscription::new(&client, Watch(reads.clone(), watch.clone()))));
    player.process(&mut client);
    assert!(watch.borrow().is_none());
    assert_eq!(reads.get(), 1);
}
