//! Exercise the worker, real snapshot locks and provider with fake clocks and streams.
//! Only the order of the two relevant removal callbacks is chosen by the test.
use crate::_scaffold::id_probe::IdProbe;
use crate::_scaffold::room_server_room_provider::RoomServerRoomProvider;
use crate::_scaffold::server_clock::{game_server_thread_on, ServerClock, ServerThreadConfig};
use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_game_server::{GameServerData, RxTxData, ServerThreadChannels};
use crate::graphwar_player_manager::GraphwarPlayerManager as Players;
use crate::graphwar_server_connection_handler::GraphwarServerConnectionHandler as Connections;
use crate::graphwar_stream_buffer::GraphwarStreamBuffer;
use crate::graphwar_tick_handler::GraphwarTickHandler as Timer;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeSet, VecDeque};
use std::sync::mpsc;
use std::time::{Duration, Instant};

mod server_io {
    use crate as gw2_rebuild;
    include!("../../tests/support/server_io.rs");
}
use server_io::{Listener, Stream};

const STEP: u64 = 16_666_666;

#[derive(Deserialize)]
struct Sample {
    players: u32,
    remaining: u32,
    after: String,
    target: u32,
    callbacks: Vec<(String, u32, u32, u32)>,
    replies: Vec<u32>,
    frames: VecDeque<Frame>,
}

#[derive(Deserialize)]
struct Frame {
    tick: u32,
    actual: u32,
    advertised: u32,
    updated: bool,
    periodic: u32,
    connections: usize,
    wire: Vec<String>,
    labels: std::collections::BTreeMap<String, String>,
}

struct Live {
    sample: Sample,
    timer: u32,
    end: u32,
    previous_checks: u32,
    commands: mpsc::Sender<RxTxData>,
    io: Listener,
    provider: RoomServerRoomProvider<Stream>,
    epoch: Instant,
}

fn packet(body: &str) -> impl Iterator<Item = u8> + '_ {
    u16::try_from(body.len())
        .unwrap()
        .to_be_bytes()
        .into_iter()
        .chain(body.bytes())
}

impl Live {
    fn enqueue(&self, fd: u32, request: Value) {
        let frame = packet(&request.to_string()).collect();
        let prior = self.io.0.borrow_mut().input.insert(fd, Some(frame));
        assert!(prior.flatten().is_none_or(|p| p.is_empty()));
    }

    fn match_provider(&mut self, frame: &Frame) {
        // The second, empty room publishes its initial snapshot one pass after creation.
        if frame.tick == 3 {
            let mut spare = self.provider.rooms[0].get_game_info(true);
            spare.address.set_port(9877);
            spare.room_name = "Local 2".into();
            spare.current_player_count = 0;
            let second = &self.provider.rooms[1];
            *second.room_info.lock().unwrap() = spare;
            *second.room_info_updated.lock().unwrap() = true;
        }
        let instant = self.epoch + Duration::from_nanos(u64::from(frame.tick) * STEP);
        self.provider.process_with(|| instant, |_| {}).unwrap();
        let bytes = self
            .io
            .0
            .borrow_mut()
            .output
            .remove(&75)
            .unwrap_or_default();
        let expected: Vec<_> = frame.wire.iter().flat_map(|s| packet(s)).collect();
        assert_eq!(bytes, expected, "provider bytes at tick {}", frame.tick);
        assert!(self
            .provider
            .rooms
            .iter()
            .all(|r| !r.is_game_info_updated()));
        let listed = frame.labels.len() + usize::from(frame.tick == 2);
        assert_eq!(self.provider.rooms.len(), listed);
        for room in &self.provider.rooms {
            if frame.tick == 2 && room.name == "Local 2" {
                continue;
            }
            let n = room.get_game_info(true).current_player_count;
            assert_eq!(frame.labels[&room.name], format!("  {n}  "));
        }
    }
}

impl ServerClock for Live {
    fn before_poll(&mut self, data: &mut GameServerData) {
        let t = self.timer;
        assert!(t <= self.end + 1);
        let timer = data.modules.borrow().get_module::<Timer>().unwrap();
        let elapsed = u64::from(t.min(self.end)) * STEP + u64::from(t > 0);
        timer
            .borrow_mut()
            .set_elapsed_time(Duration::from_nanos(elapsed));
        let s = &self.sample;
        if t == 0 {
            super::set_publication_order(data, s.callbacks[0].0 == "publish");
            for cmd in ["name_Local 1", "reset_modes"] {
                self.commands.send(cmd.into()).unwrap();
            }
        } else if t == self.end + 1 {
            self.commands.send("stop".into()).unwrap();
        } else if t == 1 || (t == 301 && s.after == "join") {
            let (fd, ip) = if t == 1 {
                (8, "192.0.2.1")
            } else {
                (9, "2001:db8::1")
            };
            self.io
                .0
                .borrow_mut()
                .accept
                .push_back((fd, ip.parse().unwrap()));
            self.enqueue(
                fd,
                json!({"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}),
            );
        } else if t == 2 {
            self.enqueue(8, json!({"NewPlayerRequest":{"connection_id":89}}));
        } else if t == 3 && s.players == 2 {
            self.enqueue(8, json!({"NewBotRequest":{"connection_id":89,"level":25}}));
        } else if (297 + s.remaining..299).contains(&t) {
            self.enqueue(8, json!({"RemoveSoldierRequest":{"player_id":s.target}}));
        } else if t == 299 {
            self.enqueue(8, json!({"RemovePlayerRequest":{"player_id":s.target}}));
        } else if t == 301 && s.after == "axis" {
            self.enqueue(8, json!({"AxisModeChangeRequest":{}}));
        } else if t % 60 == 0 && (t < 299 || s.players == 2 && s.after != "silent") {
            self.enqueue(8, json!({"TickRequest":{}}));
        }
    }

    fn before_wait(&mut self, timer: &mut Timer) {
        assert!(self.timer == 0 || self.timer == self.end + 1);
        let elapsed = if self.timer == 0 {
            0
        } else {
            u64::from(self.end) * STEP + 3
        };
        timer.set_elapsed_time(Duration::from_nanos(elapsed));
    }

    fn sleep(&mut self, _: Duration) {}

    fn after_poll(&mut self, data: &GameServerData, _: &[String], ticks: u32, checks: u32) {
        let t = self.timer;
        self.timer += 1;
        assert_eq!(ticks, t.min(self.end));
        let checked = checks > self.previous_checks;
        self.previous_checks = checks;
        let actual = data
            .modules
            .borrow()
            .get_module::<Players>()
            .unwrap()
            .borrow()
            .get_num_players();
        let advertised = data.room_info.lock().unwrap().current_player_count;
        let updated = *data.state.lock().unwrap();
        if self.sample.frames.front().is_some_and(|f| f.tick == t) {
            let frame = self.sample.frames.pop_front().unwrap();
            let server = data
                .modules
                .borrow()
                .get_module::<Connections<Listener>>()
                .unwrap();
            let periodic = if checked {
                1 + u32::from(actual > 0)
            } else {
                0
            };
            assert_eq!(
                (actual, advertised, updated, periodic),
                (
                    frame.actual,
                    frame.advertised,
                    frame.updated,
                    frame.periodic
                ),
                "tick {t}"
            );
            assert_eq!(server.borrow().connections.len(), frame.connections);
            self.match_provider(&frame);
        } else if t > 0 && t <= self.end {
            assert!(!updated, "unexpected publication at {t}");
        }
    }
}

#[test]
fn removal_in_a_running_room_matches_the_original_provider() {
    let mut cases = BTreeSet::new();
    for line in include_str!("../../fixtures/server_live_publication.jsonl").lines() {
        let sample: Sample = serde_json::from_str(line).unwrap();
        assert!(cases.insert((
            sample.callbacks[0].0.clone(),
            sample.after.clone(),
            sample.remaining
        )));
        let io = Listener::default();
        let mut provider = RoomServerRoomProvider::connect_with(
            2,
            1,
            "[::1]:42971".parse().unwrap(),
            |_| Ok(io.stream(75)),
            None,
            "Local".into(),
            Some(9876),
        )
        .unwrap();
        let epoch = provider.last_heartbeat;
        provider.process_with(|| epoch, |_| {}).unwrap();
        assert_eq!(provider.rooms.len(), 1);
        let first = &provider.rooms[0];
        assert!(first.check_single_connection);
        let (commands, inbound) = mpsc::channel();
        let (port_tx, port_rx) = mpsc::channel();
        let (outbound, _rx) = mpsc::channel();
        let channels = ServerThreadChannels {
            inbound,
            outbound,
            port_tx,
            room_info: first.room_info.clone(),
            room_state: first.room_info_updated.clone(),
            requested_port: first.requested_port,
            check_single_connection: first.check_single_connection,
        };
        let mut clock = Live {
            end: sample.frames.back().unwrap().tick,
            sample,
            timer: 0,
            previous_checks: 0,
            commands,
            io: io.clone(),
            provider,
            epoch,
        };
        let config = ServerThreadConfig {
            seed: Some([0; 32]),
            ..Default::default()
        };
        let _ids = IdProbe::install(1);
        game_server_thread_on(config, channels, io.clone(), &mut clock);
        assert_eq!(port_rx.try_recv().unwrap(), Ok(9876));
        assert_eq!(clock.timer, clock.end + 2);
        assert!(clock.sample.frames.is_empty());
        let bytes = io.0.borrow_mut().output.remove(&8).unwrap();
        let mut raw = bytes.as_slice();
        let mut replies = Vec::new();
        while !raw.is_empty() {
            if let GraphwarEvent::TickReply(reply) =
                GraphwarStreamBuffer::read_event(&mut raw).unwrap().unwrap()
            {
                replies.push(reply.current_tick);
            }
        }
        assert_eq!(replies, clock.sample.replies);
    }
    assert_eq!(cases.len(), 16);
}
