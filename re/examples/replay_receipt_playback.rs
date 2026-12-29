//! Replay the controlled recorder windows in a stepped session and a fresh seek session.
//! Input is a stream of u32le-length-prefixed gzip blobs. Output is one JSON line per blob.
use gw2_rebuild::{
    _scaffold::replay_reader_model::load_game,
    graphwar_backend::GraphwarBackend as Backend,
    graphwar_event::GraphwarEvent as Event,
    graphwar_game_recorder::EventInfo as Row,
    graphwar_game_state_manager::{
        GraphwarGameResult as ResultKind, GraphwarGameState as State,
        GraphwarGameStateManager as Game,
    },
    graphwar_life_manager::GraphwarLifeManager as Life,
    graphwar_obstacle_manager::GraphwarObstacleManager as Obstacles,
    graphwar_team_manager::GraphwarTeamManager as Teams,
    graphwar_tick_handler::GraphwarTickHandler as Clock,
};
use serde_json::{json, Value};
use std::{
    cell::{Cell, OnceCell, RefCell},
    collections::HashMap,
    io::{self, BufRead, Read, Write},
    rc::Rc,
};

fn fields(event: &Event) -> Value {
    match event {
        Event::GameStateInfo(e) => json!(["state", e.game_state]),
        Event::LifeInfo(e) => json!(["life", e.entity_id, e.alive]),
        Event::EntityRemoved(e) => json!(["remove", e.entity_id]),
        Event::DestroyObstacle(e) => json!([
            "hole",
            e.pos_x.to_bits(),
            e.pos_y.to_bits(),
            e.radius.to_bits()
        ]),
        _ => panic!("unexpected event {event:?}"),
    }
}

fn frame(b: &mut Backend) {
    b.process(|p, c| p.process(c), |c, _| c.process());
}

fn play(rows: &[Row], prefix: usize, seek: bool) -> Vec<u32> {
    let (start, end) = (rows[prefix].tick, rows.last().unwrap().tick);
    let ticks = Rc::new(Cell::new(0_u32));
    let seen = Rc::new(RefCell::new(Vec::new()));
    let life = Rc::new(OnceCell::<Rc<RefCell<Life>>>::new());
    let mut b = Backend::new(Default::default());
    for name in [
        "game_state_info_event",
        "life_info_event",
        "entity_removed_event",
        "destroy_obstacle_event",
    ] {
        let events = Rc::clone(&seen);
        let state = Rc::clone(&life);
        b.subscribe_to_event(
            name,
            Box::new(move |event| {
                let death = match event {
                    Event::LifeInfo(e) if !e.alive => {
                        state.get().unwrap().borrow().get_death_tick(e.entity_id)
                    }
                    _ => None,
                };
                events.borrow_mut().push((fields(event), death));
            }),
        );
    }
    let count = Rc::clone(&ticks);
    b.subscribe_to_event("tick_event", Box::new(move |_| count.set(count.get() + 1)));
    b.start_client_to_replay(rows.to_vec(), |c| {
        life.set(c.get_module::<Life>()).unwrap();
    });
    let p = b.replay.as_ref().unwrap();
    assert_eq!(p.checkpoints, [start, end]);
    assert_eq!(p.clip_checkpoints, [end]);
    assert_eq!(p.cursor, prefix.checked_sub(1));
    assert_eq!(p.tick, start);
    let offset = if prefix == 0 { 0 } else { rows[0].tick };
    assert_eq!(ticks.get(), start - offset);
    // The offline client emits its own Connecting row before the stored events.
    assert_eq!(
        seen.borrow_mut().remove(0),
        (json!(["state", "Connecting"]), None)
    );
    assert_eq!(seen.borrow().len(), prefix);
    let client = b.client.as_ref().unwrap();
    let clock = client.get_module::<Clock>();
    let game = client.get_module::<Game>();
    let map = client.get_module::<Obstacles>();
    let initial = map.borrow().get_image();
    assert_eq!(initial.len(), 1000 * 600);
    assert!(initial.iter().all(|&b| b == 255));
    assert_eq!(clock.borrow().current_tick(), start);
    assert!(b.is_paused());
    frame(&mut b);
    assert_eq!(game.borrow().game_state(), State::ExecutingResults);
    assert_eq!(seen.borrow().len(), prefix);
    assert_eq!(
        b.replay.as_ref().unwrap().cursor,
        rows.partition_point(|r| r.tick <= start).checked_sub(1)
    );
    if seek {
        // The seek dispatches only rows strictly before the target.
        b.go_to_next_replay_checkpoint();
        assert_eq!(b.replay.as_ref().unwrap().cursor, Some(rows.len() - 2));
        assert_eq!(seen.borrow().len(), rows.len() - 1);
        assert_eq!(game.borrow().game_state(), State::ExecutingResults);
        frame(&mut b);
    } else {
        for tick in start..end {
            assert_eq!(clock.borrow().current_tick(), tick);
            assert_eq!(
                b.replay.as_ref().unwrap().cursor,
                rows.partition_point(|r| r.tick <= tick).checked_sub(1)
            );
            b.advance_replay_tick();
            frame(&mut b);
        }
    }
    let p = b.replay.as_ref().unwrap();
    assert_eq!(p.cursor, Some(rows.len() - 1));
    assert_eq!(p.tick, end);
    assert_eq!(clock.borrow().current_tick(), end);
    assert_eq!(ticks.get(), end - offset);
    assert!(b.is_paused());
    assert_eq!(seen.borrow().len(), rows.len() - 1);
    // EndingGame has changed the manager, but its callback still needs a pump.
    let c = b.client.as_mut().unwrap();
    c.process_events();
    assert!(c
        .get_module::<Teams>()
        .borrow()
        .data
        .lock()
        .unwrap()
        .teams
        .is_empty());
    let g = game.borrow();
    assert_eq!(g.game_state(), State::EndingGame);
    assert_eq!(g.turn_count_u32(), 0);
    assert_eq!(g.get_alive_teams(), (false, false));
    assert_eq!(g.winner, Some(ResultKind::Draw));
    assert!(map.borrow().pending_destroy.is_empty());
    assert!(map.borrow().get_image() == initial);

    let received = seen.borrow();
    assert_eq!(received.len(), rows.len());
    let mut alive = HashMap::new();
    let mut final_deaths = HashMap::new();
    let mut stamps = Vec::new();
    for (i, (row, (fields_seen, stamp))) in rows.iter().zip(received.iter()).enumerate() {
        assert_eq!(fields_seen, &fields(&row.event), "callback {i}");
        match &row.event {
            Event::LifeInfo(e) => {
                alive.insert(e.entity_id, e.alive);
                if !e.alive {
                    // A seek delivers each row before catching the clock up to it.
                    let expected = if seek { rows[i - 1].tick } else { row.tick };
                    assert_eq!(*stamp, Some(expected), "death {i}");
                    stamps.push(stamp.unwrap());
                    final_deaths.insert(e.entity_id, expected);
                }
            }
            Event::EntityRemoved(e) => {
                alive.remove(&e.entity_id);
                final_deaths.remove(&e.entity_id);
            }
            _ => {}
        }
    }
    let state = life.get().unwrap().borrow();
    assert!(state.pending_deaths.is_empty());
    let data = state.data.lock().unwrap();
    assert_eq!(data.alive, alive);
    assert_eq!(data.actual_death_tick, final_deaths);
    stamps
}

fn run(data: &[u8]) -> Value {
    let rows = load_game("controlled", data);
    let mut raw = String::new();
    flate2::read::GzDecoder::new(data)
        .read_to_string(&mut raw)
        .unwrap();
    assert_eq!(rows.len(), raw.lines().count(), "reader dropped rows");
    let prefix = rows
        .iter()
        .position(|r| match &r.event {
            Event::GameStateInfo(e) => e.game_state == State::ExecutingResults,
            _ => false,
        })
        .expect("missing execution checkpoint");
    let start = rows[prefix].tick;
    let last = rows.last().unwrap();
    assert!(matches!(&last.event, Event::GameStateInfo(e) if e.game_state == State::EndingGame));
    // Constrain this experiment's work without changing any recorded ticks.
    assert!(start > 0 && last.tick > start && last.tick <= 1_000_000);
    assert!(rows.windows(2).all(|p| p[0].tick <= p[1].tick));
    assert!(rows[..prefix]
        .iter()
        .enumerate()
        .all(|(i, r)| r.tick == start - 1
            && match &r.event {
                Event::GameStateInfo(e) => i == 0 && e.game_state == State::Setup,
                Event::LifeInfo(e) => e.alive,
                _ => false,
            }));
    assert!(rows[prefix + 1..rows.len() - 1]
        .iter()
        .all(|r| r.tick < last.tick
            && match &r.event {
                Event::LifeInfo(e) => !e.alive,
                Event::DestroyObstacle(_) | Event::EntityRemoved(_) => true,
                _ => false,
            }));
    let projected: Vec<_> = rows.iter().map(|r| (r.tick, fields(&r.event))).collect();
    let step = play(&rows, prefix, false);
    let seek = play(&rows, prefix, true);
    json!({"decoded": projected, "step": step, "seek": seek})
}

fn replay(mut input: impl BufRead, mut output: impl Write) -> io::Result<()> {
    let mut frames = 0;
    while !input.fill_buf()?.is_empty() {
        let mut header = [0; 4];
        input.read_exact(&mut header)?;
        let len = u32::from_le_bytes(header);
        if !(1..=1_048_576).contains(&len) {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "bad replay size",
            ));
        }
        let mut data = vec![0; len as usize];
        input.read_exact(&mut data)?;
        writeln!(output, "{}", run(&data))?;
        output.flush()?;
        frames += 1;
    }
    if frames == 0 {
        return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "no replay"));
    }
    Ok(())
}

fn main() -> io::Result<()> {
    replay(io::stdin().lock(), io::stdout().lock())
}

#[cfg(test)]
mod tests {
    use super::*;
    use flate2::{write::GzEncoder, Compression};

    fn saved(body: &str) -> Vec<u8> {
        let mut gz = GzEncoder::new(vec![], Compression::default());
        writeln!(
            gz,
            r#"{{"event":{{"GameStateInfo":{{"game_state":"ExecutingResults"}}}},"tick":5}}"#
        )
        .unwrap();
        gz.write_all(body.as_bytes()).unwrap();
        writeln!(
            gz,
            r#"{{"event":{{"GameStateInfo":{{"game_state":"EndingGame"}}}},"tick":10}}"#
        )
        .unwrap();
        gz.finish().unwrap()
    }

    #[test]
    fn same_tick_death_callbacks_preserve_multiplicity() {
        let out = run(&saved(
            r#"{"event":{"LifeInfo":{"entity_id":7,"alive":false}},"tick":8}
{"event":{"LifeInfo":{"entity_id":7,"alive":false}},"tick":8}
{"event":{"EntityRemoved":{"entity_id":7}},"tick":9}
"#,
        ));
        assert_eq!(out["step"], json!([8, 8]));
        assert_eq!(out["seek"], json!([5, 8]));
    }

    #[test]
    fn hole_reports_reader_bits_and_signed_zero() {
        let out = run(&saved(
            r#"{"event":{"DestroyObstacle":{"pos_x":11.952342932277855,"pos_y":-0.0,"radius":0.5}},"tick":6}
"#,
        ));
        let raw = "11.952342932277855".parse::<f64>().unwrap().to_bits();
        assert_eq!(
            out["decoded"][1],
            json!([
                6,
                ["hole", raw + 1, (-0.0_f64).to_bits(), 0.5_f64.to_bits()]
            ])
        );
    }

    #[test]
    #[should_panic(expected = "reader dropped rows")]
    fn dropped_rows_fail_the_projection() {
        run(&saved("bad\n"));
    }

    #[test]
    fn framing_requires_complete_windows() {
        let data = saved("");
        let frame = [&(data.len() as u32).to_le_bytes()[..], &data].concat();
        let mut received = Vec::new();
        replay(frame.repeat(2).as_slice(), &mut received).unwrap();
        assert_eq!(received.lines().count(), 2);
        for bad in [
            &[][..],
            &[1, 0],
            &[0; 4],
            &[255; 4],
            &frame[..frame.len() - 1],
        ] {
            assert!(replay(bad, io::sink()).is_err());
        }
    }
}
