//! The original callback records the same four payload bytes as
//! the outgoing unsigned player_id. See setup_control_truth for borrow guards.
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_remote_event_handler::queued_event_to_graphwar_event;

#[test]
fn change_team_preserves_all_player_id_bits_through_wire_encoding() {
    let mut client = GraphwarGameClient::new(None, None, || None);
    assert_eq!(client.event_queue.borrow_mut().pop_entry().unwrap().wire_tag(), 30);
    let mut checked = 0;
    for line in include_str!("../fixtures/entry_change_team_truth.tsv").lines() {
        if !line.starts_with("1\t0\t0\t") {
            continue;
        }
        let fields: Vec<_> = line.split('\t').collect();
        let id = fields[3].parse::<i32>().unwrap() as u32;
        let payload = fields[6].parse::<i32>().unwrap() as u32;
        client.request_change_team(id);
        let event = client.event_queue.borrow_mut().pop_entry().unwrap();
        assert_eq!(format!("{:016x}", (1_u64 << 63) | u64::from(event.wire_tag())), fields[5]);
        let wire = queued_event_to_graphwar_event(&event).unwrap().serialize().unwrap();
        assert_eq!(wire, format!(r#"{{"ChangeTeamRequest":{{"player_id":{payload}}}}}"#).as_bytes());
        assert!(client.event_queue.borrow().is_empty());
        checked += 1;
    }
    assert_eq!(checked, 5);
}
