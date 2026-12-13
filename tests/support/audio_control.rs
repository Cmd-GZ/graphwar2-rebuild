//! Exercise the real receiver, backend event forwards and function table with
//! the same inputs as tools/audio_control_oracle.py. Only engine calls are logged.
use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};
use std::rc::Rc;

use gw2_rebuild::graphwar_audio_control::*;
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_event::GraphwarEvent;
use gw2_rebuild::graphwar_event_queue::QueuedEvent;
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_remote_event_handler::ModuleContainerRemoteHost;
use serde_json::{json, Value};

struct Host {
    functions: Rc<RefCell<GraphwarFunctionManager>>,
    pcm: Vec<i16>,
    generators: BTreeMap<u32, (u32, HummStreamState)>,
    players: Vec<u32>,
    next: u32,
    playing: BTreeSet<u32>,
    calls: RefCell<Vec<Value>>,
    tick: u32,
    nanos: u32,
    available: usize,
    failed: bool,
    connected: bool,
}

impl Host {
    fn new_player(&mut self) -> u32 {
        let id = self.next;
        self.next += 1;
        self.calls.get_mut().push(json!(["new", id]));
        id
    }

    fn event(&mut self, audio: &mut GraphwarAudioControl, event: &QueuedEvent) {
        let data = match event {
            QueuedEvent::EffectInfo {
                effect_type,
                start_tick,
                ..
            } => audio.effect_info_event(effect_type.code(), *start_tick),
            QueuedEvent::SoldierInfo { .. } => audio.soldier_info_event(),
            QueuedEvent::EntityRemoved { .. } => audio.entity_removed_event(),
            QueuedEvent::GameStateInfo { game_state } => {
                for _ in 0..audio.game_state_event(game_state.index()) {
                    let id = self.players.remove(0);
                    self.calls.get_mut().push(json!(["free", id]));
                }
                return;
            }
            _ => unreachable!(),
        };
        let id = self.new_player();
        self.players.push(id);
        self.calls
            .get_mut()
            .push(json!(["stream", id, data.slot.offset()]));
        self.calls
            .get_mut()
            .push(json!(["volume", id, data.volume_db().to_bits()]));
    }

    fn snapshot(&self, audio: &GraphwarAudioControl, step: &Value, label: &str) {
        assert_eq!(self.players.len(), audio.queue.len());
        let queue: Vec<_> = audio
            .queue
            .iter()
            .zip(&self.players)
            .map(|(item, id)| [*id, item.value, u32::from(item.started)])
            .collect();
        assert_eq!(json!(queue), step["queue"], "{label} queue");
        assert_eq!(
            json!(audio.queue.capacity()),
            step["capacity"],
            "{label} capacity"
        );
        let humm: Vec<_> = self
            .generators
            .iter()
            .map(|(&id, (player, s))| {
                [
                    id,
                    *player,
                    s.phase.to_bits(),
                    s.base_tick.to_bits(),
                    s.sample_tick_offset.to_bits(),
                ]
            })
            .collect();
        assert_eq!(
            json!(humm),
            step["humm"],
            "{label} phase / integer base / elapsed"
        );
        assert_eq!(
            json!([audio.muted as u8, audio.hidden_muted as u8]),
            step["mute"],
            "{label}"
        );
        let calls = self.calls.take();
        let expected = step["calls"].as_array().unwrap();
        assert_eq!(calls.len(), expected.len(), "{label} call count");
        for (i, (a, b)) in calls.iter().zip(expected).enumerate() {
            assert_eq!(a, b, "{label} engine call {i}");
        }
    }

    fn process(&mut self, audio: &mut GraphwarAudioControl, step: &Value, label: &str) {
        self.tick = step["tick"].as_u64().unwrap() as u32;
        self.nanos = step["frozen"].as_u64().unwrap() as u32;
        self.available = step["avail"].as_u64().unwrap() as usize;
        self.connected = step["connected"].as_bool().unwrap();
        self.failed = step["failed"].as_bool().unwrap();
        for id in step["stop"].as_array().unwrap() {
            self.playing.remove(&(id.as_u64().unwrap() as u32));
        }
        let mut visible = self
            .functions
            .borrow()
            .get_active_functions_on_tick(self.tick);
        visible.sort_unstable();
        assert_eq!(json!(visible), step["visible"], "{label} visual");
        let mut revealing = self.active_functions_no_fade(self.tick);
        revealing.sort_unstable();
        assert_eq!(json!(revealing), step["revealing"], "{label} audio");
        let report = audio.process(self);
        assert_eq!(report.ran, self.connected);
        let calls = self.calls.borrow();
        let plays = calls.iter().filter(|c| c[0] == "play").count();
        assert_eq!(plays, report.effects_started + report.humm_spawned.len());
        assert!(report.effects_started <= 1);
    }
}

impl AudioControlHost for Host {
    fn has_game_client(&self) -> bool {
        self.connected
    }
    fn now_tick(&self) -> u32 {
        self.tick
    }
    fn tick_override_nanos(&self) -> u32 {
        self.nanos
    }
    fn active_functions_no_fade(&self, t: u32) -> Vec<u32> {
        self.functions
            .borrow()
            .get_active_functions_on_tick_no_fade(t)
    }
    fn has_humm_player(&self, id: u32) -> bool {
        self.generators.contains_key(&id)
    }
    fn humm_player_ids(&self) -> Vec<u32> {
        self.generators.keys().copied().collect()
    }

    fn spawn_humm_player(&mut self, id: u32, base_tick: f32) {
        let p = self.new_player();
        self.calls
            .get_mut()
            .push(json!(["rate", HUM_MIX_RATE.to_bits()]));
        self.calls
            .get_mut()
            .push(json!(["seconds", HUM_BUFFER_LENGTH.to_bits()]));
        self.calls.get_mut().push(json!(["play", p]));
        self.generators
            .insert(id, (p, HummStreamState::new(base_tick)));
    }

    fn free_humm_player(&mut self, id: u32) {
        let (p, _) = self.generators.remove(&id).unwrap();
        self.calls.get_mut().push(json!(["free", p]));
    }

    fn pump_humm_frames(&mut self, id: u32) -> usize {
        let (p, state) = self.generators.get_mut(&id).unwrap();
        self.calls.get_mut().push(json!(["pump", *p]));
        let table = self.functions.borrow();
        let tick = table.get_function_active_tick(id).unwrap();
        let points = table.get_function_points(id).unwrap();
        let samples = synthesize_humm_frames_i16(&self.pcm, &points, tick, state, self.available);
        let frames: Vec<_> = samples
            .into_iter()
            .map(|(a, b)| [a.to_bits(), b.to_bits()])
            .collect();
        self.calls.get_mut().push(json!(["buffer", frames]));
        frames.len()
    }

    fn is_effect_playing(&self, index: usize, _: &SoundSlot) -> bool {
        let p = self.players[index];
        self.calls.borrow_mut().push(json!(["playing", p]));
        self.playing.contains(&p)
    }

    fn play_effect(&mut self, index: usize, _: &mut EffectAudioData) {
        let p = self.players[index];
        self.calls.get_mut().push(json!(["play", p]));
        if !self.failed {
            self.playing.insert(p);
        }
    }

    fn free_effect(&mut self, index: usize, _: &mut SoundSlot) {
        let p = self.players.remove(index);
        self.calls.get_mut().push(json!(["free", p]));
    }

    fn set_master_bus_mute(&mut self, muted: bool) {
        self.calls.get_mut().push(json!(["mute", muted as u8]));
    }
    fn set_mute_button_icon(&mut self, _: bool) {}
}

#[test]
fn linux_callbacks_start_only_one_effect_and_stop_humm_before_visual_fade() {
    let mut cases = include_str!("../../fixtures/audio_control_truth.jsonl")
        .lines()
        .map(|l| serde_json::from_str::<Value>(l).unwrap());
    let init = cases.next().unwrap();
    assert_eq!(init["case"], "new");
    assert_eq!(init["layout"], json!([GraphwarAudioControl::RC_SIZE, 8]));
    assert_eq!(
        GraphwarAudioControl::SIZE + 24,
        GraphwarAudioControl::RC_SIZE
    );
    let files = SoundSlot::ALL
        .into_iter()
        .map(SoundSlot::path)
        .chain([SFX_HUMM])
        .collect::<Vec<_>>();
    assert_eq!(init["files"], json!(files));
    for (i, sub) in SUBSCRIPTIONS.iter().enumerate() {
        assert_eq!(init["callbacks"][i][0], sub.name);
    }
    for case in cases {
        let mut backend = GraphwarBackend::new();
        backend.client = Some(GraphwarGameClient::new(None, None, || None));
        let audio = Rc::new(RefCell::new(GraphwarAudioControl::new()));
        let client = backend.client.as_ref().unwrap();
        let mut remote = ModuleContainerRemoteHost::new(
            client.event_queue.clone(),
            Rc::downgrade(&client.modules),
        );
        let host = Rc::new(RefCell::new(Host {
            functions: client.modules.borrow().get_module().unwrap(),
            pcm: serde_json::from_value(init["pcm"].clone()).unwrap(),
            next: 1000,
            players: vec![],
            generators: BTreeMap::new(),
            playing: BTreeSet::new(),
            calls: RefCell::default(),
            tick: 0,
            nanos: 0,
            available: 0,
            failed: false,
            connected: true,
        }));
        for sub in SUBSCRIPTIONS {
            let (host, audio) = (host.clone(), audio.clone());
            assert!(backend.subscribe_to_event(sub.name, move |ev| {
                host.borrow_mut().event(&mut audio.borrow_mut(), ev);
            }));
        }
        for (n, step) in case["steps"].as_array().unwrap().iter().enumerate() {
            let label = format!("{} step {n}", case["case"]);
            if let Some(frames) = step["frames"].as_array() {
                for frame in frames {
                    let wire = serde_json::to_vec(frame).unwrap();
                    remote.dispatch_graphwar_event(GraphwarEvent::deserialize(&wire).unwrap());
                }
                backend
                    .client
                    .as_mut()
                    .unwrap()
                    .event_handler
                    .process_events();
            } else if let Some(value) = step["value"].as_bool() {
                if step["hidden"].as_bool().unwrap() {
                    audio
                        .borrow_mut()
                        .set_hidden_muted_with_host(value, &mut *host.borrow_mut());
                } else {
                    audio
                        .borrow_mut()
                        .set_muted_with_host(value, &mut *host.borrow_mut());
                }
            } else {
                host.borrow_mut()
                    .process(&mut audio.borrow_mut(), step, &label);
            }
            host.borrow().snapshot(&audio.borrow(), step, &label);
        }
    }
}
