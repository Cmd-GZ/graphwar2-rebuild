//! Compare accepted inputs, serialized bytes and field locations. The five
//! 2.0.60 images agree on these checks. Native None encodings stay in the
//! original-image probes. See re/tools/event_platforms.py and §111.
//! Regenerate with `re/tools/event_layout_oracle.py --write`.

use gw2_rebuild::_scaffold::re_meta::graphwar_event::{EVENT_BYTES, TAG_BASE};
use gw2_rebuild::graphwar_event::GraphwarEvent;
use serde::Deserialize;
use std::collections::BTreeMap;

#[derive(Deserialize)]
struct Probe {
    tag: u16,
    event: String,
    head: u64,
    offsets: BTreeMap<String, usize>,
    checks: Vec<(String, Option<Expected>)>,
}

#[derive(Deserialize)]
#[serde(untagged)]
enum Expected {
    Unchanged(bool),
    Reencoded(String),
}

fn probes() -> impl Iterator<Item = Probe> {
    include_str!("../fixtures/event_layout_truth.jsonl")
        .lines()
        .map(|row| serde_json::from_str(row).unwrap())
}

fn offsets(event: &GraphwarEvent) -> BTreeMap<String, usize> {
    let base = std::ptr::from_ref(event).addr();
    let mut fields = BTreeMap::new();
    macro_rules! measure {
        ($($variant:ident ($($key:ident $(.$nested:ident)?),*)),* $(,)?) => {
            match event {
                $(GraphwarEvent::$variant(_data) => {
                    $(
                        let field = std::ptr::from_ref(&_data.$key $(.$nested)?);
                        let path = concat!(stringify!($key) $(, ".", stringify!($nested))?);
                        fields.insert(path.to_string(), field.addr() - base);
                    )*
                }),*
            }
        };
    }
    measure! {
        Tick(current_tick),
        TickRequest(),
        TickReply(current_tick),
        Subscribe(subscriber_id, subscribed_event_type),
        NewConnectionRequest(major_version, minor_version),
        NewConnection(connection_id),
        ConnectionRemoved(connection_id, reason),
        ConnectedToServer(connection_id),
        NewPlayerRequest(connection_id),
        NewBotRequest(connection_id, level),
        BotAdded(connection_id, player_id, level),
        ChangeTeamRequest(player_id),
        RemovePlayerRequest(player_id),
        PlayerInfo(player_id, connection_id),
        EntityRemoved(entity_id),
        SoldierInfo(soldier_id, player_id),
        AddSoldierRequest(player_id),
        RemoveSoldierRequest(player_id),
        AxisModeChangeRequest(),
        FunctionModeChangeRequest(),
        TurnModeChangeRequest(),
        TimeModeChangeRequest(),
        GameNameRequest(game_name),
        TargetInfo(target_id),
        TeamInfo(entity_id, team),
        RemoveTeam(entity_id),
        PosInfo(entity_id, pos_x, pos_y, radius),
        LifeInfo(entity_id, alive),
        LifeQueuedDeath(entity_id, tick),
        GameNameInfo(game_name),
        GameStateInfo(game_state),
        GameStartRequest(),
        FunctionFireRequest(player_id),
        FunctionFire(soldier_id),
        FunctionUpdateRequest(player_id, function),
        FunctionInfo(owner_id, function, corrected_function),
        FunctionActive(owner_id, active_tick),
        FunctionPoints(owner_id, start_x, start_y, end_x),
        FunctionsCalculated(),
        ClearObstacles(),
        AddObstacle(pos_x, pos_y, radius),
        DestroyObstacle(pos_x, pos_y, radius),
        QueueDestroyObstacle(pos_x, pos_y, radius, tick),
        TurnInfo(player_id, soldier_id),
        EffectInfo(effect_id, pos_x, pos_y, effect_type, start_tick),
        AxisModeInfo(axis_mode),
        FunctionModeInfo(function_mode),
        TurnModeInfo(turn_mode),
        TimeModeInfo(time_mode),
        EndOfTurnInfo(end_of_turn_tick, time_mode),
        SkinGraphicsRequest(entity_id, graphics_str),
        SkinGraphicsInfo(entity_id, graphics_str),
        FaceGraphicsRequest(entity_id, graphics_str),
        FaceGraphicsInfo(entity_id, graphics_str),
        HatGraphicsRequest(entity_id, graphics_str),
        HatGraphicsInfo(entity_id, graphics_str),
        EntityEffectInfo(entity_id, effect_type),
        TurnLimitInfo(turn_limit),
        TurnCountInfo(turn_count),
        NameRequest(entity_id, name),
        NameInfo(entity_id, name),
        ColorInfo(entity_id, color.r, color.g, color.b),
        GameInfo(game_info.room_name, game_info.game_state, game_info.current_player_count, game_info.address, game_info.axis_mode, game_info.function_mode, game_info.turn_mode, game_info.time_mode, game_info.locked),
        GameHeartbeat(),
        GameRemoved(game_address),
        VersionInfo(version, system),
        RankRequest(entity_id, rank),
        RankInfo(entity_id, rank),
        LockRequest(lock),
        LockInfo(lock),
        ChatMessageRequest(entity_id, message),
        ChatMessage(entity_id, message),
        BanConnectionRequest(player_connection_id, leader_connection_id),
        ClearBansRequest(),
    }
    fields
}

#[test]
fn typed_payload_locations_and_serialized_order() {
    assert_eq!(size_of::<GraphwarEvent>(), EVENT_BYTES);
    assert_eq!(size_of::<Option<GraphwarEvent>>(), EVENT_BYTES);
    let mut count = 0;
    for (i, p) in probes().enumerate() {
        assert_eq!(usize::from(p.tag), i);
        let event = GraphwarEvent::deserialize(p.event.as_bytes()).expect("valid native event");
        assert_eq!(event.wire_tag(), p.tag);
        assert_eq!(
            event.serialize().unwrap(),
            p.event.as_bytes(),
            "{}",
            p.event
        );
        assert_eq!(offsets(&event), p.offsets, "{}", p.event);
        // Compare the original word to the *logical* tag or capacity. The
        // Rust representation has no stable raw discriminant API.
        match event {
            GraphwarEvent::GameInfo(e) => {
                assert_eq!(e.game_info.room_name.capacity() as u64, p.head)
            }
            _ => assert_eq!(TAG_BASE | u64::from(p.tag), p.head),
        }
        count += p.offsets.len();
    }
    assert_eq!(probes().count(), 74);
    assert_eq!(count, 124);
}

#[test]
fn original_bounds_options_enums_addresses_and_container_forms() {
    let (mut rejected, mut unchanged, mut reencoded) = (0, 0, 0);
    for p in probes() {
        assert!(!p.checks.is_empty(), "missing checks for tag {}", p.tag);
        for (input, expected) in p.checks {
            let decoded = GraphwarEvent::deserialize(input.as_bytes());
            let Some(output) = expected else {
                assert!(decoded.is_none(), "native decoder rejected {input}");
                rejected += 1;
                continue;
            };
            let (want, count) = match output {
                Expected::Unchanged(true) => (input.as_bytes(), &mut unchanged),
                Expected::Unchanged(false) => panic!("bad fixture marker"),
                Expected::Reencoded(ref json) => (json.as_bytes(), &mut reencoded),
            };
            let event = decoded.unwrap_or_else(|| panic!("native decoder accepted {input}"));
            assert_eq!(event.wire_tag(), p.tag);
            assert_eq!(event.serialize().unwrap(), want, "{input}");
            *count += 1;
        }
    }
    assert_eq!((rejected, unchanged, reencoded), (838, 333, 209));
}


// Linux 0x3d3530 / 0x3d3410. tools/event_queue_oracle.py runs the same
// corpus through the original queue, including two existing entries.
#[test]
fn direct_and_staged_queues_preserve_all_74_wire_bodies() {
    use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;

    let rows: Vec<_> = probes().collect();
    let decode = |row: &Probe| GraphwarEvent::deserialize(row.event.as_bytes()).unwrap();
    for buffered in [false, true] {
        let mut queue = GraphwarEventQueue::new();
        let prefix = if buffered { &rows[72..] } else { &rows[74..] };
        for row in prefix {
            queue.add_event(decode(row));
        }
        queue.set_buffering(buffered);
        for row in &rows {
            queue.add_event(decode(row));
        }
        if buffered {
            assert_eq!(queue.len(), 2);
            assert_eq!(queue.staged_len(), 74);
            for _ in 0..2 {
                queue.send_buffer();
                assert_eq!(queue.len(), 76);
                assert_eq!(queue.staged_len(), 0);
                assert!(queue.is_buffering());
            }
        }
        assert_eq!(queue.len(), prefix.len() + rows.len());
        for row in prefix.iter().chain(&rows) {
            let entry = queue.get_event().unwrap();
            assert_eq!(entry.wire_tag(), row.tag);
            assert_eq!(entry.serialize().unwrap(), row.event.as_bytes());
        }
        assert!(queue.get_event().is_none());
    }
}
