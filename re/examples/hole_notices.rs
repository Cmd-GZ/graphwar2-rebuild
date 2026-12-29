//! Receive relative hole schedules or frame room and confirmation events.
//! Neither mode receives recorded outcomes or reconstructs transport times.
use gw2_rebuild::_scaffold::remote::ModuleContainerRemoteHost;
use gw2_rebuild::_scaffold::replaydiff::Msg;
use gw2_rebuild::graphwar_event::{
    DestroyObstacleEvent, GraphwarEvent, LifeInfoEvent, LifeQueuedDeathEvent,
    QueueDestroyObstacleEvent,
};
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder;
use gw2_rebuild::graphwar_stream_buffer::GraphwarStreamBuffer;
use std::io::{self, BufRead, Write};
use std::rc::Rc;

/// The model writes f64s with Display. Recover the sender's bits, then let
/// the actual serializer and event decoder perform one network round trip.
fn queue(wire: &str) -> Result<QueueDestroyObstacleEvent, String> {
    let m = Msg::parse_wire(wire).map_err(|e| e.to_string())?;
    if m.kind != "QueueDestroyObstacle" || !m.body_raw.starts_with('{') || m.body.len() != 4 {
        return Err("expected one queue object".into());
    }
    let coordinate = |k| {
        m.get_f64(k)
            .filter(|v| v.is_finite())
            .ok_or("invalid coordinate")
    };
    // Bound this probe's work, not the game clock.
    let tick = m
        .get("tick")
        .and_then(|v| v.raw.parse::<u32>().ok())
        .filter(|t| (1..=4096).contains(t))
        .ok_or("expected a positive relative tick within the probe budget")?;
    if m.get_f64("radius") != Some(0.5) {
        return Err("unexpected obstacle radius".into());
    }
    Ok(QueueDestroyObstacleEvent {
        pos_x: coordinate("pos_x")?,
        pos_y: coordinate("pos_y")?,
        radius: 0.5,
        tick,
    })
}

fn receive(wires: &[String]) -> Result<Vec<String>, String> {
    if wires.is_empty() {
        return Ok(vec![]);
    }
    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let mut host =
        ModuleContainerRemoteHost::new(client.event_queue.clone(), Rc::downgrade(&client.modules));
    client.event_handler.process_events();
    client.start_game_recorder();
    let recorder = client.get_module::<GraphwarGameRecorder>();
    let mut expected = Vec::with_capacity(wires.len());
    for wire in wires {
        let hole = queue(wire)?;
        let bytes = GraphwarEvent::QueueDestroyObstacle(hole)
            .serialize()
            .ok_or("queue serialization failed")?;
        let event = GraphwarEvent::deserialize(&bytes).ok_or("queue decode failed")?;
        let GraphwarEvent::QueueDestroyObstacle(decoded) = &event else {
            return Err("queue variant changed".into());
        };
        expected.push((
            decoded.tick,
            decoded.pos_x.to_bits(),
            decoded.pos_y.to_bits(),
            decoded.radius.to_bits(),
        ));
        host.dispatch_graphwar_event(event);
        client.event_handler.process_events();
    }
    if !recorder.borrow().events().is_empty() {
        return Err("unexpected recording before tick".into());
    }
    // Equal-tick entries keep their insertion order.
    expected.sort_by_key(|item| item.0);
    for _ in 0..expected.last().unwrap().0 {
        client.tick();
        client.event_handler.process_events();
    }
    let replay = recorder.borrow();
    if replay.len() != wires.len() {
        return Err("unexpected notification count".into());
    }
    for (entry, notice) in replay.events().iter().zip(expected) {
        let GraphwarEvent::DestroyObstacle(v) = &entry.event else {
            return Err("unexpected recorder event".into());
        };
        if notice
            != (
                entry.tick,
                v.pos_x.to_bits(),
                v.pos_y.to_bits(),
                v.radius.to_bits(),
            )
        {
            return Err("queue-to-recorder mapping changed".into());
        }
    }
    Ok(replay.events().iter().map(|e| e.to_json_line()).collect())
}

/// Use integers on stdin to keep both coordinates unchanged until serialization.
#[derive(serde::Deserialize)]
enum Slot {
    L(u32, u32),
    O(u64, u64, u32),
}

fn framed(event: GraphwarEvent) -> Result<(Vec<u8>, GraphwarEvent), String> {
    let mut bytes = vec![];
    GraphwarStreamBuffer::write_event(&mut bytes, &event).map_err(|e| e.to_string())?;
    let mut input = bytes.as_slice();
    let decoded = GraphwarStreamBuffer::read_event(&mut input)
        .map_err(|e| e.to_string())?
        .ok_or("incomplete or invalid frame")?;
    if !input.is_empty() {
        return Err("trailing bytes".into());
    }
    Ok((bytes, decoded))
}

fn frames(slot: Slot) -> Result<[(Vec<u8>, GraphwarEvent); 2], String> {
    let (queue, confirm) = match slot {
        Slot::L(entity_id, tick) => (
            GraphwarEvent::LifeQueuedDeath(LifeQueuedDeathEvent { entity_id, tick }),
            GraphwarEvent::LifeInfo(LifeInfoEvent {
                entity_id,
                alive: false,
            }),
        ),
        Slot::O(x, y, tick) => {
            let (pos_x, pos_y) = (f64::from_bits(x), f64::from_bits(y));
            if !pos_x.is_finite() || !pos_y.is_finite() {
                return Err("invalid coordinate".into());
            }
            (
                GraphwarEvent::QueueDestroyObstacle(QueueDestroyObstacleEvent {
                    pos_x,
                    pos_y,
                    radius: 0.5,
                    tick,
                }),
                GraphwarEvent::DestroyObstacle(DestroyObstacleEvent {
                    pos_x,
                    pos_y,
                    radius: 0.5,
                }),
            )
        }
    };
    Ok([framed(queue)?, framed(confirm)?])
}

fn main() -> Result<(), String> {
    let encode = match std::env::args().skip(1).collect::<Vec<_>>().as_slice() {
        [mode] if mode == "--receive" => false,
        [mode] if mode == "--frames" => true,
        _ => return Err("usage: hole_notices --receive | --frames (JSONL on stdin)".into()),
    };
    let mut out = io::BufWriter::new(io::stdout().lock());
    for line in io::stdin().lock().lines() {
        let line = line.map_err(|e| e.to_string())?;
        let output = if encode {
            let slot = serde_json::from_str(&line).map_err(|e| e.to_string())?;
            serde_json::to_string(&frames(slot)?)
        } else {
            let wires: Vec<String> = serde_json::from_str(&line).map_err(|e| e.to_string())?;
            serde_json::to_string(&receive(&wires)?)
        };
        writeln!(out, "{}", output.map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
    }
    out.flush().map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use gw2_rebuild::graphwar_stream_buffer::decode_len;

    fn request(x: &str, t: u32) -> String {
        let y = f64::from_bits(0x4027e7997e296b96);
        format!(r#"{{"QueueDestroyObstacle":{{"pos_x":{x},"pos_y":{y},"radius":0.5,"tick":{t}}}}}"#)
    }

    #[test]
    fn actual_notices_preserve_zero_round_once_and_follow_tick_order() {
        assert!(receive(&[]).unwrap().is_empty());
        let rows = receive(&[request("2", 61), request("-0", 60), request("3", 61)]).unwrap();
        assert_eq!(rows.len(), 3);
        for (wire, (x, t)) in rows.iter().zip([(-0.0f64, 60), (2., 61), (3., 61)]) {
            let msg = Msg::parse_line(wire).unwrap();
            assert_eq!(msg.tick, t);
            assert_eq!(msg.kind, "DestroyObstacle");
            assert_eq!(msg.get_f64("pos_x").unwrap().to_bits(), x.to_bits());
            assert_eq!(msg.get_f64("pos_y").unwrap().to_bits(), 0x4027e7997e296b97);
            assert_eq!(msg.get_f64("radius"), Some(0.5));
        }
    }

    #[test]
    fn reject_nonqueue_records_and_invalid_schedules() {
        for invalid in [
            request("0", 0),
            request("0", 4097),
            request("0", 1).replace("QueueDestroy", "Destroy"),
            request("0", 1).replace("0.5", "0.4"),
            request("0", 1).replace("pos_x", "pos_y"),
            request("0", 1).replace("tick", "delay"),
            request("0", 1).replace("tick\":1", "tick\":1.0"),
        ] {
            assert!(queue(&invalid).is_err());
        }
    }

    #[test]
    fn raw_frames_encode_once_for_both_variants() {
        let x = (-0.0_f64).to_bits();
        let y = 0x4027e7997e296b96;
        let [(a, queued), (b, immediate)] = frames(Slot::O(x, y, 99999)).unwrap();
        for data in [a, b] {
            assert_eq!(usize::from(decode_len([data[0], data[1]])), data.len() - 2);
            let raw = Msg::parse_wire(std::str::from_utf8(&data[2..]).unwrap()).unwrap();
            assert_eq!(raw.get_f64("pos_x").unwrap().to_bits(), x);
            assert_eq!(raw.get_f64("pos_y").unwrap().to_bits(), y);
        }
        let GraphwarEvent::QueueDestroyObstacle(q) = queued else {
            panic!()
        };
        let GraphwarEvent::DestroyObstacle(d) = immediate else {
            panic!()
        };
        assert_eq!(q.tick, 99999);
        for (a, b) in [(q.pos_x, q.pos_y), (d.pos_x, d.pos_y)] {
            assert_eq!(a.to_bits(), x);
            assert_eq!(b.to_bits(), y + 1);
        }
        assert!(frames(Slot::O(f64::INFINITY.to_bits(), 0, 0)).is_err());
        let [(_, q), (_, d)] = frames(Slot::L(17, 58)).unwrap();
        assert_eq!(
            q,
            GraphwarEvent::LifeQueuedDeath(LifeQueuedDeathEvent {
                entity_id: 17,
                tick: 58
            })
        );
        assert_eq!(
            d,
            GraphwarEvent::LifeInfo(LifeInfoEvent {
                entity_id: 17,
                alive: false
            })
        );
    }
}
