//! The 74 typed inputs of tools/event_layout_oracle.py, including heap-backed
//! fields and the room name capacity at the head of GameInfo.
use gw2_rebuild::graphwar_event::GraphwarEvent;

pub fn event_sample(tag: u16) -> GraphwarEvent {
    let row = include_str!("../../fixtures/event_layout_truth.jsonl")
        .lines()
        .nth(usize::from(tag))
        .expect("unknown event discriminant");
    let input: serde_json::Value = serde_json::from_str(row).unwrap();
    let event = GraphwarEvent::deserialize(input["event"].as_str().unwrap().as_bytes()).unwrap();
    assert_eq!(input["tag"], tag);
    assert_eq!(event.event().wire_tag(), tag);
    #[cfg(not(feature = "player-build"))]
    assert_eq!(event.wire_tag(), tag);
    event
}
