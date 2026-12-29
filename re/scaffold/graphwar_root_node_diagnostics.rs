// 开发版 Godot 自测接口。通过 include! 与节点共用模块，诊断状态存于侧挂表不占节点布局。
use crate::_scaffold::live_client_diagnostics::LiveClientDiagnostics;
use crate::_scaffold::protocol::Broadcast;
use crate::_scaffold::re_meta::graphwar_module_container::{MODULES, REGISTRATION_SITES};
use crate::_scaffold::receive_probe::ReceiveProbe;
use crate::_scaffold::replay_reader_model::{load_game_at, parse_event_lines};
use crate::_scaffold::root_wiring::{self, RootWiring, Wired, DEMO_SOLDIERS};
use crate::entity_drawer::EntityDrawer;
use crate::function_history_recorder::{FunctionData, FunctionHistoryRecorder};
use crate::graphwar_campaign_control::CAMPAIGN_LEVEL_COUNT;
use crate::_scaffold::server_clock::ServerThreadConfig;
use crate::graphwar_audio_control::{
    hum_frames_per_buffer, ActiveFunctionSnapshot, AudioPlayedRecord, SoundSlot, HUM_BUFFER_LENGTH,
    HUM_MIX_RATE, MASTER_BUS, MUTE_BUTTON_NODE, PCM_FULL_SCALE, SFX_HUMM,
};
use crate::graphwar_client_connection_handler::GraphwarClientConnectionHandler;
use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_function_manager::GraphwarFunctionManager;
use crate::graphwar_game_client::GraphwarGameClient;
use crate::graphwar_game_client::live_runtime::{
    active_local_human_turn_from, entities_snapshot_from, flush_receive_summary, team_overview_from,
    fractional_tick_from, observe_dispatched_event, players_snapshot_from,
    state_sync_progress_from_diag, ReceiveSummary,
};
use crate::graphwar_lan_broadcaster_v6::local_broadcast_address;
use crate::graphwar_lan_vbox::RoomSnapshot;
use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use crate::graphwar_play_screen_control::{
    PendingFunctionEntry, PlayPauseIcon, PlayScreenFrameSnapshot,
};
use crate::graphwar_setup_control::ChatButtonSlot;
use crate::graphwar_setup_control::godot_host::DEFAULT_LOCAL_SERVER_PORT;
use crate::graphwar_turn_manager::{TurnManager, TurnMode};
use crate::player_showcase::NODE_NAME_EDIT;

/// Number of modules registered by `GraphwarGameClient::new`.
pub const MANAGER_REGISTRATION_COUNT: usize = REGISTRATION_SITES[0].count;

impl GraphwarRootNode {
    /// Converts a discovered room snapshot into a Godot `VarDictionary` for inspection.
    fn room_snapshot_to_dict(
        sender_addr: std::net::SocketAddr,
        snap: &RoomSnapshot,
    ) -> VarDictionary {
        let mut d = VarDictionary::new();
        d.set("room_name", &GString::from(snap.room_name.as_str()));
        d.set("game_state", &GString::from("Setup"));
        d.set("current_player_count", i64::from(snap.current_player_count));
        d.set("players", i64::from(snap.current_player_count));
        let addr_str = snap
            .address
            .map(|a| a.to_string())
            .unwrap_or_else(|| sender_addr.to_string());
        d.set("address", &GString::from(addr_str.as_str()));
        d.set(
            "sender_address",
            &GString::from(sender_addr.to_string().as_str()),
        );
        d.set("axis_mode", &GString::from(snap.axis_mode.as_str()));
        d.set("function_mode", &GString::from(snap.function_mode.as_str()));
        d.set("turn_mode", &GString::from(snap.turn_mode.as_str()));
        d.set("time_mode", &GString::from(snap.time_mode.as_str()));
        d.set("locked", snap.locked);
        d
    }

    fn live_backend_current_tick(&self) -> Option<u32> {
        let backend = self.backend.borrow();
        let client = backend.client.as_ref()?;
        Some(client.get_module::<GraphwarTickHandler>().borrow().current_tick())
    }

    fn clear_live_play_visuals(&mut self) {
        self.clear_plane_state();
        if let Some(plane) = &mut self.play_plane {
            let mut drawer = plane.bind().entity_drawer();
            drawer.bind_mut().clear_live_nodes();
        }
        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().reset_for_match();
        }
    }

    fn discard_video(&mut self) {
        #[cfg(feature = "video-codecs")]
        {
            self.video_writer = None;
        }
        self.video_end_tick = 0;
        if self.is_saving_summary {
            self.capture_countdown = None;
            self.is_saving_summary = false;
        }
    }

    fn diag_action(&self, make: impl FnOnce() -> AppBridgeAction) {
        self.with_diag_mut(|d| {
            if let Some(actions) = &mut d.command_actions {
                actions.push(make());
            }
        });
    }

    fn dispatch_command_collecting_actions(&mut self, cmd: &str) -> VarArray {
        self.ensure_scene_graph();
        let mut out = VarArray::new();
        if cmd.is_empty() {
            return out;
        }
        self.with_diag_mut(|d| d.command_actions = Some(Vec::new()));
        self.process_button_pressed(cmd);
        let actions = self.with_diag_mut(|d| d.command_actions.take().unwrap());
        for action in actions {
            out.push(&action.to_variant_dict());
        }
        out
    }

    fn stop_live_session(&mut self) {
        self.discard_video();
        GameStateTransitionHost::on_stop_client(self);
        GameStateTransitionHost::on_stop_server(self);
        let _ = self.backend.borrow_mut().clear_live_lan_room_info();
        if let Some(mut setup) = self.find_setup_control() {
            setup.bind_mut().free_all_entry_rows();
        }
        if let Some(audio) = &self.audio_control {
            let mut a = audio.borrow_mut();
            a.stop_all();
            a.set_hidden_muted(false);
        }
        self.clear_live_play_visuals();
        self.previous_game_state = None;
    }

    fn start_campaign_server(backend: &mut GraphwarBackend, port: Option<u16>, level_idx: usize) {
        if let Some(seed) = Self::diagnostic_campaign_seed(level_idx) {
            let config = ServerThreadConfig { seed: Some(seed), ..Default::default() };
            backend.start_server_with_config(port, config);
        } else {
            backend.start_server(port);
        }
    }

    fn diagnostic_campaign_seed(level_idx: usize) -> Option<[u8; 32]> {
        let clamped = (level_idx as u64).min((CAMPAIGN_LEVEL_COUNT as u64).saturating_sub(1));
        let base = 0x9e37_79b9u64.wrapping_mul(clamped + 1) & 0xffff_ffff;
        let deterministic = godot::classes::Os::singleton()
            .get_cmdline_user_args()
            .as_slice()
            .iter()
            .any(|a| {
                let s = a.to_string();
                s == "--selftest" || s == "--dump-tree" || s.starts_with("--shots=")
            });
        deterministic.then(|| {
            let mut seed = [0u8; 32];
            for chunk in seed.chunks_exact_mut(8) {
                chunk.copy_from_slice(&base.to_le_bytes());
            }
            seed
        })
    }
}

struct RootNodeDiagnostics {
    command_actions: Option<Vec<AppBridgeAction>>,
    broker_disabled: bool,
    screen_order: Vec<String>,
    last_selected_replay_path: String,
    replay_path_rx: Option<Receiver<String>>,
    audio_tick: u32,
    manual_audio: bool,
    audio_plays: Vec<AudioPlayedRecord>,
    manual_audio_functions: Vec<ActiveFunctionSnapshot>,
    last_disconnect_reason: String,
    backend_process_calls: i64,
    live_ticks_total: i64,
    request_player_on_connect: bool,
    session_received: Rc<RefCell<ReceiveSummary>>,
    session_receive_probe: Option<ReceiveProbe>,
    session_diag: LiveClientDiagnostics,
    wiring: Option<RootWiring>,
    setup_screen: Option<Gd<GraphwarSetupControl>>,
    plane: Option<Gd<GraphwarPlane>>,
    entity_drawer: Option<Gd<EntityDrawer>>,
    deferred_log: Vec<GString>,
    ready_calls: i64,
    process_calls: i64,
    visibility_writes: i64,
    inspected_logs: usize,
    last_queried: GString,
    last_command: GString,
}

impl Default for RootNodeDiagnostics {
    fn default() -> Self {
        Self {
            command_actions: None,
            broker_disabled: false,
            screen_order: Vec::new(),
            last_selected_replay_path: String::new(),
            replay_path_rx: None,
            audio_tick: 0,
            manual_audio: false,
            audio_plays: Vec::new(),
            manual_audio_functions: Vec::new(),
            last_disconnect_reason: String::new(),
            backend_process_calls: 0,
            live_ticks_total: 0,
            request_player_on_connect: true,
            session_received: Rc::new(RefCell::new(ReceiveSummary::default())),
            session_receive_probe: None,
            session_diag: LiveClientDiagnostics::default(),
            wiring: None,
            setup_screen: None,
            plane: None,
            entity_drawer: None,
            deferred_log: Vec::new(),
            ready_calls: 0,
            process_calls: 0,
            visibility_writes: 0,
            inspected_logs: 0,
            last_queried: GString::new(),
            last_command: GString::new(),
        }
    }
}

thread_local! {
    static ROOT_DIAGNOSTICS: RefCell<HashMap<usize, RootNodeDiagnostics>> =
        RefCell::new(HashMap::new());
}

pub(crate) fn record_audio_play(key: usize, play: AudioPlayedRecord) {
    ROOT_DIAGNOSTICS.with(|map| {
        map.borrow_mut().entry(key).or_default().audio_plays.push(play);
    });
}

fn broker_disabled(key: usize) -> bool {
    ROOT_DIAGNOSTICS.with(|map| map.borrow().get(&key).is_some_and(|diag| diag.broker_disabled))
}

fn reset_root_diagnostics(key: usize) {
    let _ = ROOT_DIAGNOSTICS.try_with(|map| {
        if let Ok(mut guard) = map.try_borrow_mut() {
            guard.remove(&key);
        }
    });
}

fn record_root_deferred(key: usize, method: &str) {
    ROOT_DIAGNOSTICS.with(|map| {
        let mut guard = map.borrow_mut();
        guard
            .entry(key)
            .or_default()
            .deferred_log
            .push(GString::from(method));
    });
}

fn record_root_visibility_writes(key: usize, delta: i64) {
    ROOT_DIAGNOSTICS.with(|map| {
        let mut guard = map.borrow_mut();
        guard.entry(key).or_default().visibility_writes += delta;
    });
}

fn record_root_show_screen(key: usize, writes: i64, name: &str) {
    ROOT_DIAGNOSTICS.with(|map| {
        let mut guard = map.borrow_mut();
        let entry = guard.entry(key).or_default();
        entry.visibility_writes += writes;
        entry.last_queried = GString::from(name);
    });
}

fn diag_session_receive_probe(key: usize) -> Option<ReceiveProbe> {
    ROOT_DIAGNOSTICS.with(|map| {
        map.borrow()
            .get(&key)
            .and_then(|d| d.session_receive_probe.clone())
    })
}

fn diag_session_request_player(key: usize) -> bool {
    ROOT_DIAGNOSTICS.with(|map| {
        map.borrow()
            .get(&key)
            .map_or(true, |d| d.request_player_on_connect)
    })
}

struct RootReplayStats(usize);

impl crate::_scaffold::replay::probe::Observer for RootReplayStats {
    fn delivery(&self, entry: &crate::graphwar_game_recorder::EventInfo) {
        diag_observe_replay_event(self.0, &entry.event);
    }

    fn step(&self) {
        diag_record_client_tick(self.0);
    }

    fn dispatched(
        &self,
        modules: &RefCell<crate::graphwar_module_container::GraphwarModuleContainer>,
        event: &GraphwarEvent,
    ) {
        ROOT_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let diag = &mut guard.entry(self.0).or_default().session_diag;
            observe_dispatched_event(modules, event, true, diag);
        });
    }
}

fn diag_record_client_tick(key: usize) {
    ROOT_DIAGNOSTICS.with(|map| {
        let mut guard = map.borrow_mut();
        let entry = guard.entry(key).or_default();
        entry.session_diag.ticks_processed = entry.session_diag.ticks_processed.wrapping_add(1);
    });
}

fn diag_observe_replay_event(key: usize, event: &GraphwarEvent) {
    let received = ROOT_DIAGNOSTICS.with(|map| {
        let mut guard = map.borrow_mut();
        let entry = guard.entry(key).or_default();
        entry.session_received.clone()
    });
    received.borrow_mut().observe(event);
    let mut rec = received.borrow_mut();
    ROOT_DIAGNOSTICS.with(|map| {
        let mut guard = map.borrow_mut();
        let entry = guard.entry(key).or_default();
        flush_receive_summary(&mut rec, &mut entry.session_diag, false);
    });
}

fn drain_root_client_events_diag(
    key: usize,
    is_replay: bool,
    core: &mut GraphwarGameClient,
) {
    let request = diag_session_request_player(key);
    while let Some((entry, _)) = core.event_handler.process_next_event_if(|event| {
        request || !matches!(event, GraphwarEvent::NewPlayerRequest(_))
    }) {
        ROOT_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let diag = &mut guard.entry(key).or_default().session_diag;
            observe_dispatched_event(&core.modules, &entry, is_replay, diag);
        });
    }
    if !is_replay {
        let received = ROOT_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            guard.entry(key).or_default().session_received.clone()
        });
        let mut rec = received.borrow_mut();
        ROOT_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let diag = &mut guard.entry(key).or_default().session_diag;
            flush_receive_summary(&mut rec, diag, true);
        });
    }
}

impl Drop for GraphwarRootNode {
    fn drop(&mut self) {
        reset_root_diagnostics(self.base.obj_sys() as usize);
    }
}

impl GraphwarRootNode {
    fn diag_process_client(&self, core: &mut GraphwarGameClient, replay: bool) -> u32 {
        let key = self.diag_key();
        core.process_counted(|client| {
            if !replay {
                diag_record_client_tick(key);
            }
            if let Some(probe) = diag_session_receive_probe(key) {
                probe.during(|| drain_root_client_events_diag(key, replay, client));
            } else {
                drain_root_client_events_diag(key, replay, client);
            }
        }).ticks
    }

    fn diag_key(&self) -> usize {
        self.base.obj_sys() as usize
    }

    fn with_diag<R>(&self, f: impl FnOnce(&RootNodeDiagnostics) -> R) -> R {
        let key = self.diag_key();
        ROOT_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let entry = guard.entry(key).or_default();
            f(entry)
        })
    }

    fn with_diag_mut<R>(&self, f: impl FnOnce(&mut RootNodeDiagnostics) -> R) -> R {
        let key = self.diag_key();
        ROOT_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let entry = guard.entry(key).or_default();
            f(entry)
        })
    }

    fn has_demo_wiring(&self) -> bool {
        self.with_diag(|d| d.wiring.is_some())
    }

    fn diag_push_screen_order(&self, name: String) {
        self.with_diag_mut(|d| d.screen_order.push(name));
    }

    fn diag_pump_manual_audio(&self, audio: &RefCell<GraphwarAudioControl>) -> bool {
        let Some((now, functions)) = self.with_diag(|d| {
            d.manual_audio.then(|| (d.audio_tick, d.manual_audio_functions.clone()))
        }) else {
            return false;
        };
        if functions.is_empty() && self.backend.borrow().has_client() {
            self.with_diag_mut(|d| d.manual_audio = false);
            return false;
        }
        let mut audio = audio.borrow_mut();
        audio.process_manual(now, &functions);
        if functions.is_empty() && audio.pending() == 0 {
            self.with_diag_mut(|d| d.manual_audio = false);
        }
        true
    }

    fn diag_set_audio_tick(&self, tick: u32) {
        self.with_diag_mut(|d| d.audio_tick = tick);
    }

    fn diag_inc_audio_tick(&self) {
        self.with_diag_mut(|d| d.audio_tick = d.audio_tick.wrapping_add(1));
    }

    fn diag_has_manual_audio_functions(&self) -> bool {
        self.with_diag(|d| !d.manual_audio_functions.is_empty())
    }

    fn diag_clear_manual_audio_functions(&self) {
        self.with_diag_mut(|d| d.manual_audio_functions.clear());
    }

    fn diag_set_last_command(&self, tag: &str) {
        self.with_diag_mut(|d| d.last_command = GString::from(tag));
    }

    fn diag_set_last_disconnect_reason(&self, reason: &str) {
        self.with_diag_mut(|d| d.last_disconnect_reason = reason.to_owned());
    }

    fn diag_set_last_selected_replay_path(&self, path: &str) {
        self.with_diag_mut(|d| d.last_selected_replay_path = path.to_owned());
    }

    fn diag_record_backend_pump(&self, ticks_stepped: u32) {
        self.with_diag_mut(|d| {
            d.backend_process_calls += 1;
            d.live_ticks_total += i64::from(ticks_stepped);
        });
    }

    fn diag_inc_process(&self) {
        self.with_diag_mut(|d| d.process_calls += 1);
    }

    fn diag_inc_ready(&self) {
        self.with_diag_mut(|d| d.ready_calls += 1);
    }

    fn diag_set_replay_path_rx(&self, rx: Receiver<String>) {
        self.with_diag_mut(|d| d.replay_path_rx = Some(rx));
    }

    fn diag_record_replay_path(&self) {
        self.with_diag_mut(|d| {
            if let Some(path) = d.replay_path_rx.as_ref().and_then(|rx| rx.try_recv().ok()) {
                d.last_selected_replay_path = path;
            }
        });
    }

    fn diag_attach_live_session(key: usize, backend: &RefCell<GraphwarBackend>, request_player: bool) {
        let received = Rc::new(RefCell::new(ReceiveSummary::default()));
        let probe = {
            let backend = backend.borrow();
            backend.client.as_ref().map(|core| {
                let summary = received.clone();
                ReceiveProbe::new(&core.event_queue, move |event| {
                    summary.borrow_mut().observe(event);
                })
            })
        };
        ROOT_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let d = guard.entry(key).or_default();
            d.request_player_on_connect = request_player;
            d.session_received = received;
            d.session_receive_probe = probe;
            d.session_diag = LiveClientDiagnostics::default();
        });
    }

    fn start_live_replay_events(&mut self, events: LoadedGame, path: Option<String>) -> bool {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        self.mount_audio_control_if_present();

        if self.backend.borrow().is_replay_active() {
            self.clear_live_play_visuals();
        } else {
            self.stop_live_session();
        }
        self.app_mode = AppMode::Replay;
        self.selected_level = None;
        if let Some(path) = path {
            self.diag_set_last_selected_replay_path(&path);
        }
        self.process_replay_button_pressed(events);
        self.pump_live_backend_frame();
        true
    }

    fn start_live_replay_path(&mut self, path: &str) -> bool {
        let global = ProjectSettings::singleton()
            .globalize_path(&GString::from(path))
            .to_string();
        let Ok(bytes) = std::fs::read(&global).or_else(|_| std::fs::read(path)) else {
            return false;
        };
        let Ok(events) = load_game_at(&global, &bytes) else {
            return false;
        };
        self.start_live_replay_events(events, Some(path.to_owned()))
    }

    fn diag_prepare_frame(&self) {
        if let Some(client) = self.backend.borrow().client.as_ref() {
            if let Some(plane) = &self.play_plane {
                let overview = team_overview_from(client).packed();
                plane.bind().diag_begin_live_frame(crate::entity_drawer::team_mirror(overview));
            }
            if let Some(now_tick) = self.live_backend_current_tick() {
                self.diag_set_audio_tick(now_tick);
            }
        } else if self.diag_has_manual_audio_functions() {
            self.diag_inc_audio_tick();
        }
    }

    fn diag_observe_replay(&self, client: &GraphwarGameClient) {
        use crate::_scaffold::replay::probe::Subscription;
        let key = self.diag_key();
        self.with_diag_mut(|d| {
            d.session_diag.replay_probe = Some(Subscription::new(client, RootReplayStats(key)));
        });
    }

    fn diag_init_replay_session(&self) {
        self.with_diag_mut(|d| {
            d.request_player_on_connect = true;
            d.session_received = Rc::new(RefCell::new(ReceiveSummary::default()));
            d.session_receive_probe = None;
            d.session_diag = LiveClientDiagnostics::default();
        });
    }

    fn diag_clear_session(&self) {
        self.with_diag_mut(|d| {
            d.request_player_on_connect = true;
            d.session_received = Rc::new(RefCell::new(ReceiveSummary::default()));
            d.session_receive_probe = None;
            d.session_diag = LiveClientDiagnostics::default();
        });
    }

    fn diag_reset_for_replay_rewind(&self) {
        self.with_diag_mut(|d| {
            d.session_received = Rc::new(RefCell::new(ReceiveSummary::default()));
            d.session_diag.reset_for_replay_rewind();
        });
    }

    fn build_synthetic_scene_graph(&mut self) -> i64 {
        if !self.has_demo_wiring() {
            let demo = RootWiring::assemble_demo();
            self.with_diag_mut(|d| d.wiring = Some(demo));
        }

        let mut screens_control = Node::new_alloc();
        screens_control.set_name(&StringName::from(HOLDER_NAMES[0]));
        for screen in ALL_SCREENS {
            let screen_name = screen.name().to_owned();
            if screen == Screen::GameSetup {
                let mut node = GraphwarSetupControl::new_alloc();
                node.set_name(&StringName::from(SETUP_SCREEN_NAME));
                node.set_visible(false);
                node.set_size(Vector2::new(VIEWPORT_SIZE.0, VIEWPORT_SIZE.1));
                screens_control.add_child(&node.clone().upcast::<Node>());
                self.with_diag_mut(|d| {
                    d.setup_screen = Some(node.clone());
                    d.screen_order.push(screen_name.clone());
                });
                self.screens.insert(screen_name, node.upcast::<CanvasItem>());
                continue;
            }
            if screen == Screen::PlayScreen {
                let mut node = Control::new_alloc();
                node.set_name(&StringName::from(GAME_SCREEN_NAME));
                node.set_visible(false);
                self.build_game_screen(&mut node);
                screens_control.add_child(&node.clone().upcast::<Node>());
                self.diag_push_screen_order(screen_name.clone());
                self.screens.insert(screen_name, node.upcast::<CanvasItem>());
                continue;
            }
            let mut node = if screen == Screen::JoinLevelPopUp {
                load::<godot::classes::PackedScene>("res://join_level_pop_up.tscn")
                    .instantiate_as::<Control>()
            } else {
                Control::new_alloc()
            };
            node.set_name(&StringName::from(screen.name()));
            node.set_visible(false);
            screens_control.add_child(&node.clone().upcast::<Node>());
            self.diag_push_screen_order(screen_name.clone());
            self.screens.insert(screen_name, node.upcast::<CanvasItem>());
        }
        self.base_mut()
            .add_child(&screens_control.upcast::<Node>());

        let mut iap = Control::new_alloc();
        iap.set_name(&StringName::from(HOLDER_NAMES[1]));
        self.base_mut().add_child(&iap.clone().upcast::<Node>());
        self.iap_holder = Some(iap);

        let mut holder = Control::new_alloc();
        holder.set_name(&StringName::from(HOLDER_NAMES[2]));
        holder.set_script(&load::<godot::classes::Script>("res://Ad_holder.gd"));
        let mut switch = GraphwarAdSwitch::new_alloc();
        switch.set_name(&StringName::from(AD_HOLDER_CLASS));
        holder.add_child(&switch.clone().upcast::<Node>());
        self.base_mut().add_child(&holder.clone().upcast::<Node>());
        self.ad_holder = Some(holder);
        self.ad_switch = Some(switch);

        let mut container = Node::new_alloc();
        container.set_name(&StringName::from("GraphwarModuleContainer"));
        for entry in MODULES {
            let mut slot = Node::new_alloc();
            slot.set_name(&StringName::from(entry.name));
            container.add_child(&slot.upcast::<Node>());
        }
        self.base_mut().add_child(&container.upcast::<Node>());

        self.child_slot_count()
    }

    fn build_game_screen(&mut self, screen: &mut Gd<Control>) {
        let size = Vector2::new(VIEWPORT_SIZE.0, VIEWPORT_SIZE.1);
        screen.set_size(size);

        let mut plane = GraphwarPlane::new_alloc();
        plane.set_name(&StringName::from(PLANE_NODE_NAME));
        plane.set_size(size);

        let mut drawer = plane.bind().entity_drawer();
        drawer.set_size(size);
        for soldier in DEMO_SOLDIERS {
            drawer.call(
                "spawn_entity",
                &[soldier.id.to_variant(), soldier.x.to_variant(), soldier.y.to_variant()],
            );
            drawer.call(
                "set_entity_name",
                &[soldier.id.to_variant(), GString::from(soldier.name).to_variant()],
            );
        }

        screen.add_child(&plane.clone().upcast::<Node>());

        self.with_diag_mut(|d| {
            d.plane = Some(plane);
            d.entity_drawer = Some(drawer);
        });
    }

    // 仅供开发版注入配置。没有 PlayScreen 的测试树没有音频控制器。
    fn apply_mute_state(&self, muted: bool) {
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_muted(muted);
            return;
        }
        let mut server = godot::classes::AudioServer::singleton();
        let bus = server.get_bus_index(MASTER_BUS);
        if bus >= 0 {
            server.set_bus_mute(bus, muted);
        }
        let node = self.to_gd().upcast::<Node>();
        if let Some(mut button) = GraphwarNodes::get_node_by_name_rec::<Button>(node, MUTE_BUTTON_NODE) {
            if let Some(tex) = self.texture_loader.borrow().get_mute_button_texture(&muted) {
                button.set_button_icon(&tex);
            }
        }
    }
}

#[godot_api(secondary)]
impl GraphwarRootNode {
    /// 构建隔离自测使用的节点骨架，返回直接子节点数。
    #[func]
    fn build_scene_graph(&mut self) -> i64 {
        self.ensure_scene_graph()
    }

    /// 三个 holder 的名字（顺序同原版 `_ready`）。
    #[func]
    fn holder_names(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for name in HOLDER_NAMES {
            out.push(&GString::from(name));
        }
        out
    }

    /// 屏表里有多少个屏。
    #[func]
    fn screen_count(&self) -> i64 {
        self.screens.len() as i64
    }

    /// 屏名（保持插入序：独立骨架下为 `ALL_SCREENS` 顺序，真场景下为 `ScreensControl` 子节点顺序）。
    #[func]
    fn screen_names(&self) -> PackedStringArray {
        self.with_diag(|d| {
            let mut out = PackedStringArray::new();
            for name in &d.screen_order {
                out.push(&GString::from(name.as_str()));
            }
            out
        })
    }

    /// **切屏**：跑一遍 `0x3af850` 的决策表（纯逻辑在
    /// [`crate::graphwar_root_node::apply_show_screen`]），把 `set_visible` 转发到真子节点。
    ///
    /// 返回真的写出了多少次 `set_visible`（`background` / 不在屏表里的键不算，也不写）。
    #[func(rename = show_screen)]
    fn inspect_show_screen(&mut self, name: GString) -> i64 {
        self.ensure_scene_graph();
        self.switch_to(&name.to_string())
    }

    #[func(rename = show_pop_up)]
    fn inspect_show_pop_up(&mut self, name: GString) -> bool {
        self.ensure_scene_graph();
        self.open_popup(&name.to_string())
    }

    #[func]
    fn visible_screens(&self) -> PackedStringArray {
        let order = self.with_diag(|d| d.screen_order.clone());
        let mut out = PackedStringArray::new();
        for name in &order {
            if let Some(node) = self.screens.get(name) {
                if node.is_visible() {
                    out.push(&GString::from(name.as_str()));
                }
            }
        }
        out
    }

    /// 单独设某个屏的可见性（`screen_swap` 之外的旁路，方便验收脚本摆前置状态）。
    #[func]
    fn set_screen_visible(&mut self, name: GString, visible: bool) -> bool {
        self.ensure_scene_graph();
        let key = name.to_string();
        let Some(node) = self.screens.get_mut(&key) else {
            return false;
        };
        node.set_visible(visible);
        true
    }

    /// 贴图加载器当前成功载入的 `Texture2D` 总数（无 `client/assets/` 时为 0）。
    #[func]
    fn texture_loader_loaded_count(&self) -> i64 {
        self.texture_loader.borrow().loaded_count() as i64
    }

    /// 当前主模式编码（`AppMode`：`0=MainMenu, 1=Campaign, 2=Multiplayer, 3=PlayerSettings, 4=Replay`）。
    #[func]
    fn app_mode(&self) -> i64 {
        self.app_mode.as_u8() as i64
    }

    /// 同步执行一条 39 + 2 命令总线指令，返回待过渡桥 `/root/App` 消费的动作数组。
    #[func]
    fn dispatch_button_command(&mut self, cmd: GString) -> VarArray {
        self.ensure_scene_graph();
        let text = cmd.to_string();
        match text.as_str() {
            "show_local" => {
                self.mount_lobby_control_if_present();
                if let Some(lobby) = &self.lobby_control {
                    lobby.borrow_mut().show_local_button();
                }
                self.diag_set_last_command("show_local");
                return VarArray::new();
            }
            "show_global" => {
                self.mount_lobby_control_if_present();
                if let Some(lobby) = &self.lobby_control {
                    lobby.borrow_mut().show_global_button();
                }
                self.browse_global();
                self.diag_set_last_command("show_global");
                return VarArray::new();
            }
            "lock_game" => {
                let is_leader = self
                    .backend
                    .borrow()
                    .client
                    .as_ref()
                    .is_some_and(GraphwarSetupControl::is_leader_local);
                if is_leader {
                    self.backend.borrow_mut().request_lock_change();
                }
                self.diag_set_last_command("lock_game");
                let mut out = VarArray::new();
                out.push(&AppBridgeAction::SyncSetupState.to_variant_dict());
                return out;
            }
            "toggle_chat" => {
                let play_visible = self
                    .screens
                    .get(GAME_SCREEN_NAME)
                    .map(|n| n.is_visible())
                    .unwrap_or(false);
                let slot = if play_visible {
                    ChatButtonSlot::Play
                } else {
                    ChatButtonSlot::Setup
                };
                if let Some(mut setup) = self.find_setup_control() {
                    setup
                        .bind_mut()
                        .on_chat_button_pressed_live(slot, &self.texture_loader);
                }
                self.diag_set_last_command("toggle_chat");
                return VarArray::new();
            }
            _ => {}
        }
        self.dispatch_command_collecting_actions(&text)
    }

    #[func]
    fn lobby_control_mounted(&self) -> bool {
        self.lobby_control.is_some()
    }

    #[func]
    fn lobby_show_global(&self) -> bool {
        self.lobby_control
            .as_ref()
            .map(|c| c.borrow().show_global())
            .unwrap_or(false)
    }

    #[func]
    fn lobby_set_room_source(&mut self, show_global: bool) -> bool {
        self.ensure_scene_graph();
        self.mount_lobby_control_if_present();
        let Some(lobby) = &self.lobby_control else {
            return false;
        };
        if show_global {
            lobby.borrow_mut().show_global_button();
        } else {
            lobby.borrow_mut().show_local_button();
        }
        true
    }

    /// 绑定并启动实时 Rust LAN UDP 广播监听器（`port == 0` 分配临时端口）。返回实际绑定端口，失败返回 `-1`。
    #[func]
    fn lan_listen(&mut self, port: i64) -> i64 {
        let req_port = port.clamp(0, i64::from(u16::MAX)) as u16;
        self.backend.borrow_mut().stop_lan_broadcaster();
        if let Some(lobby) = &self.lobby_control {
            if !lobby.borrow().show_global() {
                lobby.borrow().lan_vbox().bind_mut().clear_live_rows();
            }
        }
        match self.backend.borrow_mut().start_lan_broadcaster(req_port) {
            Ok(actual) => {
                self.lan_listen_port = actual.port();
                i64::from(actual.port())
            }
            Err(_) => -1,
        }
    }

    #[func]
    fn lan_stop(&mut self) {
        self.backend.borrow_mut().stop_lan_broadcaster();
        if let Some(lobby) = &self.lobby_control {
            if !lobby.borrow().show_global() {
                lobby.borrow().lan_vbox().bind_mut().clear_live_rows();
            }
        }
    }

    #[func]
    fn lan_listening(&self) -> bool {
        self.backend.borrow().is_live_lan_running()
    }

    #[func]
    fn lan_port(&self) -> i64 {
        self.backend
            .borrow()
            .live_lan_local_addr()
            .map(|a| i64::from(a.port()))
            .unwrap_or(0)
    }

    #[func]
    fn lan_room_count(&self) -> i64 {
        self.backend
            .borrow()
            .lan_rooms()
            .map(|r| r.len() as i64)
            .unwrap_or(0)
    }

    #[func]
    fn lan_packets_received(&self) -> i64 {
        self.backend.borrow().live_lan_packets_received() as i64
    }

    #[func]
    fn lan_has_local_room(&self) -> bool {
        self.backend.borrow().live_lan_has_room_info()
    }

    #[func]
    fn lan_rooms(&self) -> VarArray {
        let mut arr = VarArray::new();
        if let Some(rooms) = self.backend.borrow().lan_rooms() {
            for (sender, snap) in rooms {
                arr.push(&Self::room_snapshot_to_dict(sender, &snap));
            }
        }
        arr
    }

    #[func]
    fn lan_set_local_room(
        &mut self,
        room_name: GString,
        player_count: i64,
        server_port: i64,
        locked: bool,
    ) -> bool {
        let port = server_port.clamp(1, i64::from(u16::MAX)) as u16;
        let info = Broadcast {
            room_name: room_name.to_string(),
            game_state: GraphwarGameState::Setup,
            current_player_count: player_count.max(0) as u32,
            address: local_broadcast_address(port),
            axis_mode: AxisMode::EveryUnit,
            function_mode: FunctionMode::NormalFunction,
            turn_mode: TurnMode::SequentialTurns,
            time_mode: TimeMode::Timer1m,
            locked,
        };
        self.backend.borrow_mut().set_live_lan_room_info(info, port)
    }

    #[func]
    fn lan_clear_local_room(&mut self) {
        let _ = self.backend.borrow_mut().clear_live_lan_room_info();
    }

    /// 设置或清空显式 Global Broker 地址（空串停止并清空 Global 列表；有效 `ip:port` 立即建连）。
    #[func]
    fn set_broker_address(&mut self, addr: GString) -> bool {
        self.stop_broker();
        let text = addr.to_string();
        self.broker_address = text.trim().parse().ok();
        self.with_diag_mut(|diag| diag.broker_disabled = self.broker_address.is_none());
        text.trim().is_empty() || self.browse_global()
    }

    #[func]
    fn browse_global(&mut self) -> bool {
        start_broker(&self.backend, self.broker_address, self.diag_key())
    }

    #[func]
    fn broker_last_error(&self) -> GString {
        GString::from(self.backend.borrow().live_broker_error().unwrap_or_default().as_str())
    }

    #[func]
    fn stop_broker(&mut self) {
        self.backend.borrow_mut().stop_server_broker_handler();
        if let Some(lobby) = &self.lobby_control {
            if lobby.borrow().show_global() {
                lobby.borrow().lan_vbox().bind_mut().clear_live_rows();
            }
        }
    }

    #[func]
    fn broker_browsing(&self) -> bool {
        self.backend.borrow().live_broker_running()
    }

    #[func]
    fn broker_connected(&self) -> bool {
        self.backend.borrow().is_live_broker_connected()
    }

    #[func]
    fn global_rooms(&self) -> VarArray {
        let mut arr = VarArray::new();
        if let Some(rooms) = self.backend.borrow().broker_rooms() {
            for (addr, snap) in rooms {
                arr.push(&Self::room_snapshot_to_dict(addr, &snap));
            }
        }
        arr
    }

    #[func]
    fn replay_control_mounted(&self) -> bool {
        self.replay_screen_control.is_some()
    }

    #[func]
    fn replay_set_scan_dir(&mut self, dir: GString) {
        self.ensure_scene_graph();
        self.mount_replay_screen_if_present();
        if let Some(ctrl) = self.replay_screen_control.clone() {
            ctrl.borrow_mut().set_scan_dir(&dir.to_string());
        }
    }

    #[func]
    fn replay_update(&mut self) {
        self.ensure_scene_graph();
        self.mount_replay_screen_if_present();
        if let Some(ctrl) = self.replay_screen_control.clone() {
            ctrl.borrow_mut().update();
        }
    }

    #[func]
    fn replay_entry_count(&self) -> i64 {
        self.replay_screen_control
            .as_ref()
            .map(|c| c.borrow().entry_count() as i64)
            .unwrap_or(0)
    }

    #[func]
    fn replay_pending_count(&self) -> i64 {
        self.replay_screen_control
            .as_ref()
            .map(|c| c.borrow().pending_count() as i64)
            .unwrap_or(0)
    }

    #[func]
    fn replay_selected_path(&self) -> GString {
        self.with_diag(|d| GString::from(d.last_selected_replay_path.as_str()))
    }

    #[func]
    fn setup_control_mounted(&self) -> bool {
        self.find_setup_control()
            .is_some_and(|setup| setup.bind().has_bound_live_nodes())
    }

    #[func]
    fn setup_state_snapshot(&self) -> VarDictionary {
        let Some(setup) = self.find_setup_control() else {
            return VarDictionary::new();
        };
        let backend = self.backend.borrow();
        let mut snapshot = setup.bind().snapshot_dict_with_backend(&backend);
        // 在测试读快照时计数，不取走事件，也不启动下一帧的网络泵。
        if let Some(client) = backend.client.as_ref() {
            snapshot.set("pending_events", client.event_queue.borrow().len() as i64);
        }
        snapshot
    }

    #[func]
    fn setup_create_local_room(&mut self, server_port: i64) -> VarDictionary {
        self.ensure_scene_graph();
        let port = if server_port > 0 && server_port <= i64::from(u16::MAX) {
            server_port as u16
        } else {
            DEFAULT_LOCAL_SERVER_PORT
        };
        if let Some(mut setup) = self.find_setup_control() {
            setup.bind_mut().create_local_room_with_handles(
                port,
                &self.backend,
                &self.player_config,
            );
            let backend = self.backend.borrow();
            return setup.bind().snapshot_dict_with_backend(&backend);
        }
        VarDictionary::new()
    }

    #[func]
    fn setup_push_chat_message(&mut self, connection_id: i64, text: GString) {
        self.ensure_scene_graph();
        if let Some(mut setup) = self.find_setup_control() {
            setup.bind_mut().push_chat_message_live(
                connection_id.max(0) as u32,
                text.to_string(),
                &self.texture_loader,
            );
        }
    }

    #[func]
    fn setup_toggle_chat(&mut self, play_slot: bool) {
        self.ensure_scene_graph();
        let slot = if play_slot {
            ChatButtonSlot::Play
        } else {
            ChatButtonSlot::Setup
        };
        if let Some(mut setup) = self.find_setup_control() {
            setup
                .bind_mut()
                .on_chat_button_pressed_live(slot, &self.texture_loader);
        }
    }

    #[func]
    fn setup_clear_state(&mut self) {
        self.ensure_scene_graph();
        if let Some(mut setup) = self.find_setup_control() {
            setup.bind_mut().clear_state(&self.texture_loader.borrow());
        }
    }

    #[func]
    fn setup_enable_play_chat_button(&mut self, enabled: bool) {
        self.ensure_scene_graph();
        if let Some(mut setup) = self.find_setup_control() {
            setup.bind_mut().enable_play_chat_button(enabled);
        }
    }

    /// `ButtonManager` 已绑定原生闭包的 `GraphwarButton` 总数。
    #[func]
    fn button_manager_count(&self) -> i64 {
        self.button_manager
            .as_ref()
            .map(|m| m.borrow().wired_button_count() as i64)
            .unwrap_or(0)
    }

    /// 最近一次命令总线分类短名。
    #[func]
    fn last_button_command(&self) -> GString {
        self.with_diag(|d| d.last_command.clone())
    }

    /// 从 `user://campaign.save` 读取已通关最高关下标（不存在或解析失败返回 `-1`）。
    #[func]
    fn campaign_current_level(&self) -> i64 {
        GraphwarCampaignControl::get_current_level()
            .map(|n| n as i64)
            .unwrap_or(-1)
    }

    /// 当前最高可玩关卡下标（无存档返回 `0`，否则 `min(current + 1, 20)`）。
    #[func]
    fn campaign_highest_unlocked_level(&self) -> i64 {
        match GraphwarCampaignControl::get_current_level() {
            Some(n) => n.saturating_add(1).min(CAMPAIGN_LEVEL_COUNT - 1) as i64,
            None => 0,
        }
    }

    /// 重新从 `user://campaign.save` 载入并刷新 21 个关卡按钮的 `CanvasItem::set_visible`。
    #[func]
    fn campaign_load_current_level(&mut self) -> i64 {
        self.ensure_scene_graph();
        self.mount_campaign_control_if_present();
        if let Some(ctrl) = &self.campaign_control {
            ctrl.borrow_mut().load_current_level();
        }
        self.campaign_current_level()
    }

    /// 单调保存通关记录至 `user://campaign.save`（无尾换行）并刷新 21 个关卡按钮可见性。
    #[func]
    fn campaign_save_current_level(&mut self, level_name: GString) {
        self.ensure_scene_graph();
        self.mount_campaign_control_if_present();
        let name = level_name.to_string();
        if let Some(ctrl) = &self.campaign_control {
            ctrl.borrow_mut().save_current_level(&name);
        } else {
            GraphwarCampaignControl::write_level_at(
                crate::graphwar_campaign_control::CAMPAIGN_SAVE_PATH, &name,
            );
        }
    }

    /// Read through the same FileAccess path with an isolated test file.
    #[func]
    fn campaign_read_level_at(&self, path: GString) -> i64 {
        GraphwarCampaignControl::read_level_at(&path.to_string()).map(i64::from).unwrap_or(-1)
    }

    /// Exercise the monotonic write and visibility update on an isolated test file.
    #[func]
    fn campaign_save_level_at(&mut self, path: GString, level_name: GString) {
        self.ensure_scene_graph();
        self.mount_campaign_control_if_present();
        let limit = GraphwarCampaignControl::write_level_at(&path.to_string(), &level_name.to_string());
        if let (Some(ctrl), Some(limit)) = (&self.campaign_control, limit) {
            ctrl.borrow_mut().show_hide_campaign_levels(limit);
        }
    }

    /// 当前选中的战役关卡键（如 `"level_0"`；未选中返回空串）。
    #[func]
    fn campaign_selected_level(&self) -> GString {
        GString::from(self.selected_level.as_deref().unwrap_or(""))
    }

    /// 当前选中的战役关卡下标（未选中或非法键返回 `-1`）。
    #[func]
    fn campaign_selected_level_index(&self) -> i64 {
        self.selected_level
            .as_deref()
            .and_then(GraphwarCampaignControl::get_level_as_int)
            .map(|n| n as i64)
            .unwrap_or(-1)
    }

    /// 按原版规则直接填充 `JoinLevelPopUp`（供诊断或外部测试调用）。
    #[func]
    fn populate_join_level_popup(&mut self, level_key: GString) -> bool {
        self.ensure_scene_graph();
        populate_join_level_popup_nodes(
            &mut self.screens,
            &self.texture_loader,
            &self.level_manager,
            &level_key.to_string(),
        )
    }

    /// 上一帧客户端对局状态的 1 字节编码（`0..=7` 对应 8 态，`8` 表示 `Option::None`）。
    #[func]
    fn previous_game_state_raw(&self) -> i64 {
        encode_optional_game_state(self.previous_game_state) as i64
    }

    /// `call_deferred` 的方法名流水（顺序 = 原版的先后：`call_deferred` 先于 `set_visible`）。
    #[func]
    fn deferred_log(&self) -> PackedStringArray {
        self.with_diag(|d| {
            let mut out = PackedStringArray::new();
            for method in d.deferred_log.iter() {
                out.push(method);
            }
            out
        })
    }

    /// 以下两个接口供复原端场景检查使用，不改变原版服务的日志内容。
    #[func]
    fn log_count(&self) -> i64 {
        let inspected = self.with_diag(|d| d.inspected_logs);
        (self.logger.borrow().lines().len() - inspected) as i64
    }

    #[func]
    fn log_take(&mut self) -> PackedStringArray {
        let inspected = self.with_diag(|d| d.inspected_logs);
        let mut out = PackedStringArray::new();
        let total = {
            let log = self.logger.borrow();
            for line in &log.lines()[inspected..] {
                out.push(&GString::from(line.as_str()));
            }
            log.lines().len()
        };
        self.with_diag_mut(|d| d.inspected_logs = total);
        out
    }

    /// 复原端场景检查。
    #[func]
    fn ad_holder_present(&self) -> bool {
        self.ad_holder.is_some()
    }

    #[func]
    fn ads_enabled(&mut self) -> bool {
        self.ensure_scene_graph();
        self.ad_switch.clone().is_some_and(|mut ad| ad.bind_mut().are_ads_enabled())
    }

    /// 当前共享玩家档案的名字（供未迁回 Rust 的 GDScript 屏读取）。
    #[func]
    fn player_config_name(&self) -> GString {
        GString::from(self.player_config.borrow().name.as_str())
    }

    /// 当前共享玩家档案的皮肤名。
    #[func]
    fn player_config_skin(&self) -> GString {
        GString::from(self.player_config.borrow().skin.as_str())
    }

    /// 当前共享玩家档案的脸名。
    #[func]
    fn player_config_face(&self) -> GString {
        GString::from(self.player_config.borrow().face.as_str())
    }

    /// 当前共享玩家档案的帽子名。
    #[func]
    fn player_config_hat(&self) -> GString {
        GString::from(self.player_config.borrow().hat.as_str())
    }

    /// 当前共享玩家档案的静音状态。
    #[func]
    fn player_config_muted(&self) -> bool {
        self.player_config.borrow().muted
    }

    /// 当前共享玩家档案的变更计数器。
    #[func]
    fn player_config_change_counter(&self) -> i64 {
        self.player_config.borrow().change_counter as i64
    }

    /// 当前共享玩家档案是否允许提交外观选择。
    #[func]
    fn player_config_selection_unlocked(&self) -> bool {
        self.player_config.borrow().selection_unlocked
    }

    /// 更新共享玩家档案的静音状态，写盘 `user://player.config`，并同步总线与 `MuteButton`。
    #[func]
    fn set_player_config_muted(&mut self, muted: bool) -> bool {
        self.player_config.borrow_mut().set_muted(muted);
        self.apply_mute_state(muted);
        muted
    }

    /// 重新从 `user://player.config` 加载共享玩家档案，并同步 `PlayerNameLineEdit`、网格底图与静音态。
    #[func]
    fn reload_player_config(&mut self) {
        let fresh = GraphwarPlayerConfig::new();
        let (name, saved_skin, muted) = {
            let mut cfg = self.player_config.borrow_mut();
            let next_counter = cfg.change_counter.wrapping_add(1);
            *cfg = fresh;
            cfg.change_counter = next_counter;
            (cfg.name.clone(), cfg.saved_skin.clone(), cfg.muted)
        };
        let self_node = self.to_gd().upcast::<Node>();
        if let Some(mut edit) =
            GraphwarNodes::get_node_by_name_rec::<LineEdit>(self_node, NODE_NAME_EDIT)
        {
            edit.set_text(&GString::from(name.as_str()));
        }
        if let Some(psc) = &self.player_screen_control {
            let mut ctrl = psc.borrow_mut();
            let loader = self.texture_loader.borrow();
            let mut host = GodotPlayerScreenHost::new(Some(&loader));
            ctrl.update_buttons_background(&mut host, &saved_skin);
        }
        self.apply_mute_state(muted);
    }

    /// `GraphwarPlayScreenControl` 是否已在真场景树中挂载。
    #[func]
    fn play_screen_control_mounted(&self) -> bool {
        self.play_screen_control.is_some()
    }

    #[func]
    fn play_screen_set_replay_buttons(&mut self, replay: bool) {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        let Some(psc) = &self.play_screen_control else {
            return;
        };
        if replay {
            psc.borrow_mut().enable_replay_buttons();
        } else {
            psc.borrow_mut().disable_replay_buttons();
        }
    }

    /// 对局屏当前二态函数历史开关态（原版初值 `false`）。
    #[func]
    fn play_screen_view_functions(&self) -> bool {
        self.play_screen_control
            .as_ref()
            .map(|p| p.borrow().view_functions())
            .unwrap_or(false)
    }

    /// 清空 `ViewFunctionsLabel` 并复位状态脏位（新开局/退出对局时调用）。
    #[func]
    fn play_screen_clear_state(&mut self) {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().reset_for_match();
        }
    }

    /// 标记函数信息/开火事件脏位，触发 `ViewFunctionsLabel` 刷新。
    #[func]
    fn play_screen_on_function_event(&mut self) {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().on_function_event();
        }
    }

    /// 用合成快照驱动 `PlayScreenState::process` 四段同步：
    /// A `TimerLabel`（含 5 空格空白）、B `ViewFunctionsLabel`（二态 + 逆序历史）、
    /// C `PlayPauseButton`（无冻结时间时显示暂停图标）、D `YButton`（微分方程模式启用）。
    #[func]
    fn play_screen_sync_widgets(&mut self, state: VarDictionary) -> VarDictionary {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        let mut out = VarDictionary::new();
        let Some(psc) = &self.play_screen_control else {
            out.set("ran", false);
            return out;
        };

        let end_raw = Self::dict_i64(&state, "end_of_turn_tick", -1);
        let limit_raw = Self::dict_i64(&state, "turn_limit", -1);
        let mut snap = PlayScreenFrameSnapshot {
            has_game_client: Self::dict_bool(&state, "has_game_client", true),
            now_tick: Self::dict_i64(&state, "now_tick", 0).max(0) as u32,
            end_of_turn_tick: (end_raw >= 0).then_some(end_raw as u32),
            turn_limit: (limit_raw >= 0).then_some(limit_raw as u32),
            turn_count: Self::dict_i64(&state, "turn_count", 0).max(0) as u32,
            game_state: Self::dict_i64(&state, "game_state", 2).clamp(0, 255) as u8,
            function_mode: Self::dict_i64(&state, "function_mode", 0).clamp(0, 255) as u8,
            tick_override_nanos: Self::dict_i64(
                &state,
                "tick_override_nanos",
                crate::graphwar_play_screen_control::RUNNING_TICK_NANOS as i64,
            )
            .max(0) as u32,
            pending: Vec::new(),
            player_names: HashMap::new(),
            player_colors: HashMap::new(),
            history: Vec::new(),
        };

        if let Some(arr) = state
            .get("pending_entries")
            .and_then(|v| v.try_to::<VarArray>().ok())
        {
            for item in arr.iter_shared() {
                if let Ok(d) = item.try_to::<VarDictionary>() {
                    let soldier_id = Self::dict_i64(&d, "soldier_id", 0).max(0) as u32;
                    let player_id = Self::dict_i64(&d, "player_id", soldier_id as i64).max(0) as u32;
                    let name = Self::dict_string(&d, "name");
                    let text = Self::dict_string(&d, "text");
                    if !name.is_empty() {
                        snap.player_names.insert(player_id, name);
                    }
                    if let Some(rgb) = Self::dict_color_rgb(&d, "color") {
                        snap.player_colors.insert(player_id, rgb);
                    }
                    snap.pending.push(PendingFunctionEntry {
                        soldier_id,
                        player_id,
                        text,
                    });
                }
            }
        }

        if let Some(arr) = state
            .get("history_entries")
            .and_then(|v| v.try_to::<VarArray>().ok())
        {
            for item in arr.iter_shared() {
                if let Ok(d) = item.try_to::<VarDictionary>() {
                    let soldier_id = Self::dict_i64(&d, "soldier_id", 0).max(0) as u32;
                    let player_id = Self::dict_i64(&d, "player_id", 0).max(0) as u32;
                    let name = Self::dict_string(&d, "name");
                    let text = Self::dict_string(&d, "text");
                    if !name.is_empty() {
                        snap.player_names.insert(player_id, name);
                    }
                    if let Some(rgb) = Self::dict_color_rgb(&d, "color") {
                        snap.player_colors.insert(player_id, rgb);
                    }
                    snap.history.push(FunctionData {
                        soldier_id,
                        player_id,
                        text,
                    });
                }
            }
        }

        let report = psc.borrow_mut().process_snapshot(&snap);
        out.set("ran", report.ran);
        out.set(
            "timer_text",
            &GString::from(report.timer_text.as_deref().unwrap_or("")),
        );
        out.set("view_functions_refreshed", report.view_functions_refreshed);
        out.set(
            "pending_entries_appended",
            report.pending_entries_appended as i64,
        );
        out.set(
            "history_entries_appended",
            report.history_entries_appended as i64,
        );
        out.set(
            "play_pause_paused",
            matches!(report.play_pause_icon_updated, Some(PlayPauseIcon::Play)),
        );
        out.set(
            "y_button_disabled",
            psc.borrow().y_button_is_disabled(),
        );
        out
    }

    /// 胜方字节真值表（直接转发至 `crate::_scaffold::turnstate::winner_byte`：`0`=Team1、`1`=Team2、`2`=Tie）。
    #[func]
    fn end_game_winner_byte(
        &self,
        team1_alive: bool,
        team2_alive: bool,
        turn_limit_set: bool,
    ) -> i64 {
        i64::from(crate::_scaffold::turnstate::winner_byte(
            team1_alive,
            team2_alive,
            turn_limit_set,
        ))
    }

    /// Populate a temporary client and exercise the real end-game panel.
    #[func]
    fn update_end_game_pop_up(&mut self, payload: VarDictionary) {
        use crate::graphwar_game_state_manager::GraphwarGameResult;
        use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
        use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
        use crate::graphwar_player_manager::GraphwarPlayerManager;
        use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};

        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        let Some(panel) = &self.play_screen_control else {
            return;
        };
        let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let state = client.get_module::<GraphwarGameStateManager>();
        state.borrow_mut().winner = GraphwarGameResult::from_u8(
            Self::dict_i64(&payload, "winner_byte", 2).clamp(0, 3) as u8,
        );
        let players = client.get_module::<GraphwarPlayerManager>();
        let positions = client.get_module::<GraphwarPlanePosManager>();
        let teams = client.get_module::<GraphwarTeamManager>();
        let graphics = client.get_module::<GraphwarGraphicsManager>();
        let local = client.get_module::<GraphwarLocalPlayerManager>();
        for (name, offset) in [("players", 1), ("positions", 1000)] {
            let Some(entries) = payload.get(name).and_then(|v| v.try_to::<VarArray>().ok()) else {
                continue;
            };
            for (idx, item) in entries.iter_shared().enumerate() {
                let Ok(entry) = item.try_to::<VarDictionary>() else {
                    continue;
                };
                let id = Self::dict_i64(&entry, "id", offset + idx as i64).max(0) as u32;
                if name == "players" {
                    players.borrow_mut().add_player(id, id);
                    if Self::dict_bool(&entry, "local", false) {
                        local.borrow_mut().player_ids.push(id);
                    }
                } else {
                    positions.borrow().set_position(id, [0., 0., 1.].into());
                }
                if let Some(team) = u8::try_from(Self::dict_i64(&entry, "team", -1))
                    .ok()
                    .and_then(GraphwarTeam::from_byte)
                {
                    teams.borrow_mut().add_to_team(id, team);
                }
                let mut g = graphics.borrow_mut();
                if entry.contains_key("skin") {
                    g.set_skin_graphics(id, Self::dict_string(&entry, "skin"));
                }
                if entry.contains_key("face") {
                    g.set_face_graphics(id, Self::dict_string(&entry, "face"));
                }
                if entry.contains_key("hat") {
                    g.set_hat_graphics(id, Self::dict_string(&entry, "hat"));
                }
            }
        }
        panel.borrow_mut().update_end_game_pop_up(&client);
    }

    /// `GraphwarAudioControl` 是否已在真场景树中挂载。
    #[func]
    fn audio_control_mounted(&self) -> bool {
        self.audio_control.is_some()
    }

    /// 缺失的原版音频资源列表（全齐时为空数组）。
    #[func]
    fn audio_missing_assets(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        if let Some(audio) = &self.audio_control {
            for p in audio.borrow().missing_assets() {
                out.push(&GString::from(p.as_str()));
            }
        }
        out
    }

    /// 成功载入的原版音频资产总数（5 槽 MP3 + `humm.wav` = 6）。
    #[func]
    fn audio_loaded_count(&self) -> i64 {
        self.audio_control
            .as_ref()
            .map(|a| a.borrow().loaded_asset_count() as i64)
            .unwrap_or(0)
    }

    /// 5 个静态音量资源槽的元数据与加载状态。
    #[func]
    fn audio_slot_info(&self) -> VarArray {
        let mut arr = VarArray::new();
        let audio_ref = self.audio_control.as_ref().map(|a| a.borrow());
        for slot in SoundSlot::ALL {
            let mut d = VarDictionary::new();
            let label = Self::sound_slot_hex_label(slot);
            d.set("slot", &GString::from(label.as_str()));
            d.set("offset", slot.offset() as i64);
            d.set("path", &GString::from(slot.path()));
            d.set("volume_db", slot.volume_db() as f64);
            d.set(
                "loaded",
                audio_ref.as_ref().is_some_and(|a| a.slot_loaded(slot)),
            );
            arr.push(&d);
        }
        arr
    }

    /// `humm.wav` 流式生成器常数与加载状态。
    #[func]
    fn audio_humm_config(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        d.set("path", &GString::from(SFX_HUMM));
        d.set("master_bus", &GString::from(MASTER_BUS));
        d.set("mix_rate", HUM_MIX_RATE as f64);
        d.set("buffer_length", HUM_BUFFER_LENGTH as f64);
        d.set("pcm_full_scale", PCM_FULL_SCALE as f64);
        d.set(
            "frames_per_buffer",
            hum_frames_per_buffer() as i64,
        );
        if let Some(audio) = &self.audio_control {
            let a = audio.borrow();
            d.set("loaded", a.humm_loaded());
            d.set("samples", a.humm_sample_count() as i64);
        } else {
            d.set("loaded", false);
            d.set("samples", 0i64);
        }
        d
    }

    /// 触发 `effect_info_event`（4 臂落 3 槽，音量 `-15.0 dB`），若已到期立即驱动播放。
    #[func]
    fn audio_effect_info_event(&mut self, kind: i64, start_tick: i64) -> VarDictionary {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        let mut d = VarDictionary::new();
        let Some(audio) = &self.audio_control else {
            d.set("ok", false);
            return d;
        };
        let tick_u32 = start_tick.max(0) as u32;
        let data = audio
            .borrow_mut()
            .on_effect_info(kind.clamp(0, 255) as u8, tick_u32);
        let loaded = audio.borrow().slot_loaded(data.slot);
        let audio_tick = self.with_diag_mut(|d| {
            d.manual_audio = true;
            d.audio_tick
        });
        if tick_u32 <= audio_tick {
            self.pump_audio_frame();
        }
        let label = Self::sound_slot_hex_label(data.slot);
        d.set("ok", loaded);
        d.set("slot", &GString::from(label.as_str()));
        d.set("path", &GString::from(data.path()));
        d.set("volume_db", data.volume_db() as f64);
        d.set("start_tick", data.value as i64);
        d
    }

    /// 触发 `soldier_info_event`（`pop.mp3`，`0.0 dB`）。
    #[func]
    fn audio_soldier_info_event(&mut self) -> VarDictionary {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        let mut d = VarDictionary::new();
        let Some(audio) = &self.audio_control else {
            d.set("ok", false);
            return d;
        };
        let data = audio.borrow_mut().on_soldier_info();
        let loaded = audio.borrow().slot_loaded(data.slot);
        self.with_diag_mut(|d| d.manual_audio = true);
        self.pump_audio_frame();
        let label = Self::sound_slot_hex_label(data.slot);
        d.set("ok", loaded);
        d.set("slot", &GString::from(label.as_str()));
        d.set("path", &GString::from(data.path()));
        d.set("volume_db", data.volume_db() as f64);
        d
    }

    /// 触发 `entity_removed_event`（`unpop.mp3`，`-5.0 dB`）。
    #[func]
    fn audio_entity_removed_event(&mut self) -> VarDictionary {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        let mut d = VarDictionary::new();
        let Some(audio) = &self.audio_control else {
            d.set("ok", false);
            return d;
        };
        let data = audio.borrow_mut().on_entity_removed();
        let loaded = audio.borrow().slot_loaded(data.slot);
        self.with_diag_mut(|d| d.manual_audio = true);
        self.pump_audio_frame();
        let label = Self::sound_slot_hex_label(data.slot);
        d.set("ok", loaded);
        d.set("slot", &GString::from(label.as_str()));
        d.set("path", &GString::from(data.path()));
        d.set("volume_db", data.volume_db() as f64);
        d
    }

    /// 触发 `game_state_event`（`state == 1` 时清空待播队列并释放播放器）。
    #[func]
    fn audio_game_state_event(&mut self, state: i64) -> i64 {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        let Some(audio) = &self.audio_control else {
            return 0;
        };
        audio.borrow_mut().on_game_state_info(state.clamp(0, 255) as u8) as i64
    }

    /// 设置用户静音（更新 `MuteButton` 图标并同步 Master 总线为 `muted | hidden_muted`）。
    #[func]
    fn audio_set_muted(&mut self, muted: bool) -> bool {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_muted(muted)
        } else {
            self.apply_mute_state(muted);
            muted
        }
    }

    /// 设置隐式静音（仅同步 Master 总线为 `muted | hidden_muted`，绝不改动 `MuteButton` 图标）。
    #[func]
    fn audio_set_hidden_muted(&mut self, hidden: bool) -> bool {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_hidden_muted(hidden)
        } else {
            hidden
        }
    }

    /// 读取用户静音标志。
    #[func]
    fn audio_is_muted(&self) -> bool {
        self.audio_control
            .as_ref()
            .map(|a| a.borrow().muted)
            .unwrap_or_else(|| self.player_config.borrow().muted)
    }

    /// 读取隐式静音标志。
    #[func]
    fn audio_is_hidden_muted(&self) -> bool {
        self.audio_control
            .as_ref()
            .map(|a| a.borrow().hidden_muted)
            .unwrap_or(false)
    }

    /// 读取有效静音（`muted | hidden_muted`）。
    #[func]
    fn audio_effective_muted(&self) -> bool {
        self.audio_control
            .as_ref()
            .map(|a| a.borrow().effective_mute())
            .unwrap_or_else(|| self.player_config.borrow().muted)
    }

    /// 注册一条活跃飞行弹道以驱动 `humm.wav` 音高调制流式合成器。
    #[func]
    fn audio_start_humm_trajectory(
        &mut self,
        id: i64,
        active_tick: i64,
        points: PackedVector2Array,
    ) {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        let fid = id.max(0) as u32;
        let atick = active_tick.max(0) as u32;
        let pts = points
            .as_slice()
            .iter()
            .map(|p| vector2d::Vector2D::new(f64::from(p.x), f64::from(p.y)))
            .collect();
        self.with_diag_mut(|d| {
            d.manual_audio = true;
            d.manual_audio_functions.retain(|f| f.id != fid);
            d.manual_audio_functions.push(ActiveFunctionSnapshot {
                id: fid,
                active_tick: atick,
                points: pts,
            });
            if d.audio_tick <= atick {
                d.audio_tick = atick.saturating_add(1);
            }
        });
        self.pump_audio_frame();
    }

    /// 清除所有活跃 `humm` 弹道并释放对应生成器节点。
    #[func]
    fn audio_clear_humm_trajectories(&mut self) {
        self.diag_clear_manual_audio_functions();
        self.pump_audio_frame();
    }

    /// 停止并释放所有活跃的一次性音效与 `humm` 播放器。
    #[func]
    fn audio_stop_all(&mut self) {
        self.with_diag_mut(|d| d.manual_audio = false);
        self.diag_clear_manual_audio_functions();
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().stop_all();
        }
    }

    /// 诊断只记录实际调用的 play，不计入仅设置过资源的播放器。
    #[func]
    fn audio_played_log(&self) -> VarArray {
        let plays = self.with_diag(|d| d.audio_plays.clone());
        let mut arr = VarArray::new();
        for rec in &plays {
            let mut d = VarDictionary::new();
            let label = Self::sound_slot_hex_label(rec.slot);
            d.set("slot", &GString::from(label.as_str()));
            d.set("path", &GString::from(rec.slot.path()));
            d.set("event", &GString::from(rec.event));
            d.set("start_tick", rec.start_tick as i64);
            d.set("played_tick", rec.played_tick as i64);
            d.set("volume_db", rec.volume_db as f64);
            d.set("loaded", true);
            arr.push(&d);
        }
        arr
    }

    #[func]
    fn audio_clear_played_log(&mut self) {
        self.with_diag_mut(|d| d.audio_plays.clear());
    }

    /// 诊断：读取当前挂载在场景树上的活跃 `AudioStreamPlayer` 的真实 `(slot, volume_db)`。
    #[func]
    fn audio_active_player_volumes(&self) -> VarArray {
        let mut arr = VarArray::new();
        if let Some(audio) = &self.audio_control {
            for (slot, db) in audio.borrow().active_effect_player_volumes() {
                let mut d = VarDictionary::new();
                let label = Self::sound_slot_hex_label(slot);
                d.set("slot", &GString::from(label.as_str()));
                d.set("volume_db", db as f64);
                arr.push(&d);
            }
        }
        arr
    }

    /// 开发工具单独检查目录，缺资源时不进入正式构造器。
    #[func]
    fn audio_probe_missing_assets(&self, assets_root: GString) -> PackedStringArray {
        GraphwarAudioControl::probe_missing_assets(&assets_root.to_string())
    }

    /// 模块容器里有多少个**槽**（`graphwar_module_container::MODULES`，25 个模块类型）。
    #[func]
    fn manager_slot_count(&self) -> i64 {
        MODULES.len() as i64
    }

    /// 最大的一处注册点注册了多少个 manager（`GraphwarGameClient::new` = 22）。
    #[func]
    fn manager_registration_count(&self) -> i64 {
        MANAGER_REGISTRATION_COUNT as i64
    }

    /// 容器装好了吗（`build_scene_graph` / `_ready` 会做）。
    #[func]
    fn wiring_done(&mut self) -> bool {
        self.ensure_scene_graph();
        self.has_demo_wiring()
    }

    /// 容器里现在有几个模块（= `HashMap::len`，原版 `get_module` 的空表快路径就是它）。
    ///
    /// ⚠️ 这只是**一个数**：验收要按类型逐条断言，见
    /// [`GraphwarRootNode::container_has_module`]。
    #[func]
    fn container_module_count(&mut self) -> i64 {
        self.ensure_scene_graph();
        self.with_diag(|d| match d.wiring.as_ref() {
            Some(w) => w.len() as i64,
            None => -1,
        })
    }

    /// **按类型**查在不在容器里（名字 → `TypeId` → `contains::<M>()`）。
    ///
    /// 名字是原版类型名（`graphwar_module_container::MODULES` 的原文）；未知名字一律 `false`。
    /// `GraphwarBanList` 等三个未注册在这里的类型同样返回 `false`。
    #[func]
    fn container_has_module(&mut self, type_name: GString) -> bool {
        self.ensure_scene_graph();
        let name = type_name.to_string();
        self.with_diag(|d| match d.wiring.as_ref() {
            Some(w) => w.has_name(&name),
            None => false,
        })
    }

    /// 按类型查**成立**的那几个名字，顺序 = **原版注册序**（`docs/16-client.md` §41.2 的
    /// 22 条：`GraphwarTickHandler` → … → `GraphwarRankManager`）。
    #[func]
    fn container_module_names(&mut self) -> PackedStringArray {
        self.ensure_scene_graph();
        let names: Vec<&'static str> = self.with_diag(|d| {
            d.wiring
                .as_ref()
                .map(|w| w.registered_names())
                .unwrap_or_default()
        });
        let mut out = PackedStringArray::new();
        for name in names {
            out.push(&GString::from(name));
        }
        out
    }

    /// 按类型查成立的个数（[`GraphwarRootNode::container_module_count`] 的**类型版**）。
    #[func]
    fn wired_manager_count(&mut self) -> i64 {
        self.ensure_scene_graph();
        self.with_diag(|d| match d.wiring.as_ref() {
            Some(w) => w.registered().len() as i64,
            None => -1,
        })
    }

    /// 保留原有演示接口名。第 7 槽只保存对局状态，名册直接从第 5 槽读取。
    #[func]
    fn container_game_state_soldiers(&mut self) -> i64 {
        self.ensure_scene_graph();
        self.with_diag(|d| {
            let Some(w) = d.wiring.as_ref() else {
                return -1;
            };
            match (w.game_state(), w.soldier_manager()) {
                (Some(_), Some(soldiers)) => soldiers.borrow().len() as i64,
                _ => -1,
            }
        })
    }

    /// 取回 `TurnManager`，读某个玩家的士兵数（`player_id` 不存在 ⇒ `-1`）。
    ///
    /// 原版的 `TurnManager` 是 `player_id → {Vec<soldier_id>, 游标}`（`0x463f27`–`0x463fa6`
    /// 那张表，`docs/98` §1.1）；这个口子读的就是那张表的长度。
    #[func]
    fn container_turn_manager_soldiers(&mut self, player_id: i64) -> i64 {
        self.ensure_scene_graph();
        self.with_diag(|d| {
            let Some(w) = d.wiring.as_ref() else {
                return -1;
            };
            let Some(turns) = w.turn_manager() else {
                return -1;
            };
            let Ok(pid) = u32::try_from(player_id) else {
                return -1;
            };
            let turns = turns.borrow();
            let data = turns.data.lock().unwrap();
            match data.players.get(&pid) {
                Some(entry) => entry.soldiers.len() as i64,
                None => -1,
            }
        })
    }

    /// 取回 `PlayerManager`，读 `player_id → connection_id` 那张表的行数。
    #[func]
    fn container_player_manager_players(&mut self) -> i64 {
        self.ensure_scene_graph();
        self.with_diag(|d| {
            let Some(w) = d.wiring.as_ref() else {
                return -1;
            };
            match w.player_manager() {
                Some(players) => players.borrow().len() as i64,
                None => -1,
            }
        })
    }

    /// 某个槽位的**复原档位**（四档，按序判断、第一个命中者为准；`docs/16` §47.1）：
    /// `"wired"`（容器 + 事件流 + 最小交互断言）/ `"layout"`（原版字段布局逐字段解出）/
    /// `"assembled"`（容器里是我方复原类型）/ `"stub"`（我方形状，布局未知）。
    /// 另有 `"placeholder"`（原版有这一型，本层没装）/ `"unknown"`（原版 25 型里也没有这名字）。
    ///
    /// 判据是**运行时的**（[`crate::_scaffold::root_wiring::RootWiring::has`]），不是静态表：
    /// 装失败就掉回 `placeholder`。
    #[func]
    fn module_slot_status(&mut self, type_name: GString) -> GString {
        self.ensure_scene_graph();
        let name = type_name.to_string();
        if let Some(which) = Wired::from_type_name(&name) {
            let assembled = self.with_diag(|d| d.wiring.as_ref().map(|w| w.has(which)).unwrap_or(false));
            return GString::from(if assembled {
                which.status()
            } else {
                root_wiring::SLOT_PLACEHOLDER
            });
        }
        if root_wiring::is_module_type_name(&name) {
            GString::from(root_wiring::SLOT_PLACEHOLDER)
        } else {
            GString::from(root_wiring::SLOT_UNKNOWN)
        }
    }

    /// **按类型取回**（`get_module::<M>()` 真的 downcast 成功吗）。
    ///
    /// 比 [`GraphwarRootNode::container_has_module`] 强一档：那一支只查
    /// `HashMap::contains_key(&TypeId::of::<M>())`，这一支走完整的取回路径
    /// （`hash_one` → 探测 → `Any::type_id` 比对 → `Rc::downcast`，`docs/02` §22.5）。
    #[func]
    fn container_module_live(&mut self, type_name: GString) -> bool {
        self.ensure_scene_graph();
        let name = type_name.to_string();
        self.with_diag(|d| match d.wiring.as_ref() {
            Some(w) => w.retrievable_name(&name),
            None => false,
        })
    }

    /// 22 个槽里"能取回活对象"的个数（[`GraphwarRootNode::container_module_live`] 的计数版）。
    #[func]
    fn container_live_count(&mut self) -> i64 {
        self.ensure_scene_graph();
        self.with_diag(|d| match d.wiring.as_ref() {
            Some(w) => Wired::ALL.into_iter().filter(|x| w.retrievable(*x)).count() as i64,
            None => -1,
        })
    }

    /// 演示容器直接装入复原类型的槽数。
    #[func]
    fn container_real_manager_count(&mut self) -> i64 {
        self.ensure_scene_graph();
        self.with_diag(|d| match d.wiring.as_ref() {
            Some(w) => w.real_managers().len() as i64,
            None => -1,
        })
    }

    /// 演示容器里使用独立探针的槽数，按 `SlotKind::Stub` 计数。
    /// 对应的交互档位由 `module_slot_status` 单独报告。
    #[func]
    fn container_stub_manager_count(&mut self) -> i64 {
        self.ensure_scene_graph();
        self.with_diag(|d| match d.wiring.as_ref() {
            Some(w) => w.stub_managers().len() as i64,
            None => -1,
        })
    }

    /// 这一槽的原版 `size_of::<M>()`（`docs/02` §22.3；**两架构相同**，vtable size 字 − 8）。
    ///
    /// 22 个数按注册序连起来就是 §41.2 那串
    /// `80,120,72,80,80,32,304,40,80,40,80,88,40,80,40,176,80,80,56,80,128,80`（+8 之后）。
    /// 未知名字 ⇒ `-1`。
    #[func]
    fn manager_slot_size(&mut self, type_name: GString) -> i64 {
        match Wired::from_type_name(&type_name.to_string()) {
            Some(w) => w.slot().size as i64,
            None => -1,
        }
    }

    /// 返回演示槽实际登记的类型路径。未知名字回空串。
    #[func]
    fn manager_impl_type(&mut self, type_name: GString) -> GString {
        match Wired::from_type_name(&type_name.to_string()) {
            Some(w) => GString::from(w.slot().our_type),
            None => GString::new(),
        }
    }

    /// 原版注册点与演示容器均为 22 槽，类型来源另计。
    #[func]
    fn assembled_manager_total(&self) -> i64 {
        Wired::COUNT as i64
    }

    /// `_ready` 被引擎调到几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.with_diag(|d| d.ready_calls)
    }

    /// `_process` 被引擎调到几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        self.with_diag(|d| d.process_calls)
    }

    /// 累计 `set_visible` 写成功多少次。
    #[func]
    fn visibility_write_count(&self) -> i64 {
        self.with_diag(|d| d.visibility_writes)
    }

    /// 最近一次 `show_screen` 的屏名。
    #[func]
    fn last_queried_screen(&self) -> GString {
        self.with_diag(|d| d.last_queried.clone())
    }

    /// 输出按每个演示槽读回的 `名字=值`，见 `client/tools/assemble_check.gd`。
    #[func]
    fn manager_probe_selftest(&mut self) -> PackedStringArray {
        self.ensure_scene_graph();
        let lines = self.with_diag(|d| {
            d.wiring
                .as_ref()
                .map(|w| w.interaction_selftest_strings())
                .unwrap_or_default()
        });
        let mut out = PackedStringArray::new();
        for line in lines {
            out.push(&GString::from(line.as_str()));
        }
        out
    }

    /// 单条查询：[`GraphwarRootNode::manager_probe_selftest`] 里那个 `"名字=值"` 的**值**。
    ///
    /// 未知名字 ⇒ 空串（不是 `"0"`，也不是 panic）。
    #[func]
    fn manager_probe(&mut self, name: GString) -> GString {
        self.ensure_scene_graph();
        let wanted = name.to_string();
        let found = self.with_diag(|d| {
            d.wiring.as_ref().and_then(|w| {
                w.interaction_selftest()
                    .into_iter()
                    .find(|(k, _)| *k == wanted.as_str())
                    .map(|(_, v)| v)
            })
        });
        match found {
            Some(v) => GString::from(v.as_str()),
            None => GString::new(),
        }
    }

    #[func]
    fn live_client_active(&self) -> bool {
        self.backend.borrow().has_client()
    }

    #[func]
    fn live_server_active(&self) -> bool {
        self.backend.borrow().server.is_some()
    }

    #[func]
    fn live_server_port(&self) -> i64 {
        i64::from(self.backend.borrow().local_server_port().unwrap_or_default())
    }

    #[func]
    fn live_game_state(&self) -> GString {
        let name = self
            .live_backend_game_state()
            .map(|s| s.as_str())
            .unwrap_or("None");
        GString::from(name)
    }

    #[func]
    fn live_game_state_byte(&self) -> i64 {
        self.live_backend_game_state()
            .map(|s| i64::from(s.as_u8()))
            .unwrap_or(-1)
    }

    #[func]
    fn live_process_ticks_total(&self) -> i64 {
        self.with_diag(|d| d.live_ticks_total)
    }

    #[func]
    fn live_backend_process_calls(&self) -> i64 {
        self.with_diag(|d| d.backend_process_calls)
    }

    #[func]
    fn live_last_disconnect_reason(&self) -> GString {
        self.with_diag(|d| GString::from(d.last_disconnect_reason.as_str()))
    }

    #[func]
    fn live_state_snapshot(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        let backend = self.backend.borrow();
        let Some(client) = backend.client.as_ref() else {
            d.set("active", false);
            return d;
        };
        let is_replay = backend.replay.is_some();
        let paused = if is_replay {
            backend.is_paused()
        } else {
            client.get_module::<GraphwarTickHandler>().borrow().is_paused()
        };
        let current_tick = client
            .get_module::<GraphwarTickHandler>()
            .borrow()
            .current_tick();
        let gsm_rc = client.get_module::<GraphwarGameStateManager>();
        let gsm = gsm_rc.borrow();
        let game_state = gsm.game_state();
        let mode_rc = client.get_module::<GraphwarModeManager>();
        let modes = mode_rc.borrow();
        let turns_rc = client.get_module::<TurnManager>();
        let turns = turns_rc.borrow();

        d.set("active", true);
        let bots = client
            .get_module::<crate::graphwar_computer_player_manager::GraphwarComputerPlayerManager>();
        let searching = bots
            .borrow()
            .iter()
            .filter_map(|(_, bot)| bot.thread.as_ref())
            .filter(|thread| thread.worker_is_running())
            .count();
        d.set("searching_bots", searching as i64);
        d.set("game_state", &GString::from(game_state.as_str()));
        d.set("game_state_byte", i64::from(game_state.as_u8()));
        d.set("is_replay", is_replay);
        d.set("paused", paused);
        d.set("tick", i64::from(current_tick));
        d.set("fractional_tick", fractional_tick_from(client));
        let replay_end_tick = backend
            .replay
            .as_ref()
            .and_then(|p| p.events.last())
            .map_or(0, |e| e.tick);
        let replay_event_count = backend.replay.as_ref().map_or(0, |p| p.events.len());
        d.set("replay_end_tick", i64::from(replay_end_tick));
        d.set("replay_event_count", replay_event_count as i64);
        d.set("turn_count", i64::from(gsm.turn_count_u32()));
        d.set(
            "turn_limit",
            gsm.turn_limit_opt().map(i64::from).unwrap_or(-1),
        );
        d.set(
            "end_of_turn_tick",
            turns.panel_deadline().map(i64::from).unwrap_or(-1),
        );
        d.set("room_name", &GString::from(gsm.game_name.as_str()));
        d.set("locked", gsm.lock);
        d.set("axis_mode", i64::from(modes.axis_mode.as_u8()));
        d.set("function_mode", i64::from(modes.function_mode.as_u8()));
        d.set("turn_mode", i64::from(turns.get_turn_mode().as_u8()));
        d.set("time_mode", i64::from(modes.time_mode.as_u8()));
        let conn_id = client
            .get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>()
            .borrow()
            .connection_id;
        d.set("connection_id", conn_id.map(i64::from).unwrap_or(-1));
        let winner_byte = gsm.winner.map_or(3u8, |w| w as u8);
        d.set("winner_byte", i64::from(winner_byte));
        let mirror_x = crate::entity_drawer::team_mirror(team_overview_from(client).packed());
        d.set("mirror_x", mirror_x);

        let (
            frames_sent,
            frames_received,
            state_sync_count,
            last_fired_expression,
            last_corrected_function,
            current_obstacles,
            event_counts,
            effect_spawn_counts,
            last_effect_pos,
            last_function_points,
        ) = self.with_diag(|diag| {
            let sd = &diag.session_diag;
            (
                sd.frames_sent,
                sd.frames_received,
                state_sync_progress_from_diag(sd),
                sd.last_fired_expression.clone(),
                sd.last_corrected_function.clone(),
                sd.current_obstacles.clone(),
                sd.event_counts.clone(),
                sd.effect_spawn_counts.clone(),
                sd.last_effect_pos,
                sd.last_function_points,
            )
        });
        d.set("frames_sent", frames_sent as i64);
        d.set("frames_received", frames_received as i64);
        d.set("server_port", i64::from(backend.local_server_port().unwrap_or_default()));
        drop(turns);
        drop(modes);
        drop(gsm);
        d.set(
            "can_fire",
            active_local_human_turn_from(client, is_replay).is_some(),
        );
        d.set("state_sync_count", state_sync_count as i64);
        d.set(
            "show_names",
            self.play_screen_control
                .as_ref()
                .map(|p| p.borrow().show_names())
                .unwrap_or(true),
        );
        d.set(
            "last_fired_expression",
            &GString::from(last_fired_expression.as_str()),
        );
        d.set(
            "last_corrected_function",
            &GString::from(last_corrected_function.as_str()),
        );
        d.set("obstacle_count", current_obstacles.len() as i64);
        let mut obs_arr = VarArray::new();
        for &(ox, oy, orad) in &current_obstacles {
            let mut od = VarDictionary::new();
            od.set("x", ox);
            od.set("y", oy);
            od.set("r", orad);
            obs_arr.push(&od);
        }
        d.set("obstacles", &obs_arr);

        let mut ev_counts = VarDictionary::new();
        for (k, v) in event_counts {
            ev_counts.set(k.as_str(), i64::from(v));
        }
        d.set("event_counts", &ev_counts);

        let mut eff_counts = VarDictionary::new();
        for (k, v) in effect_spawn_counts {
            eff_counts.set(k.as_str(), i64::from(v));
        }
        d.set("effect_counts", &eff_counts);
        if let Some((ex, ey)) = last_effect_pos {
            d.set("last_effect_x", ex);
            d.set("last_effect_y", ey);
        }
        if let Some((owner_id, sx, sy, ex)) = last_function_points {
            let mut fp_d = VarDictionary::new();
            fp_d.set("owner_id", i64::from(owner_id));
            fp_d.set("start_x", sx);
            fp_d.set("start_y", sy);
            fp_d.set("end_x", ex);
            d.set("last_function_points", &fp_d);
        }
        d.set(
            "history_count",
            client
                .get_module::<FunctionHistoryRecorder>()
                .borrow()
                .entries()
                .len() as i64,
        );
        d.set(
            "active_function_count",
            client
                .get_module::<GraphwarFunctionManager>()
                .borrow()
                .get_active_functions_on_tick(current_tick)
                .len() as i64,
        );

        let mut local_ids = PackedInt64Array::new();
        let local_mgr = client.get_module::<GraphwarLocalPlayerManager>();
        for &pid in &local_mgr.borrow().player_ids {
            local_ids.push(i64::from(pid));
        }
        d.set("local_player_ids", &local_ids);

        let mut turn_ids = PackedInt64Array::new();
        for sid in turns_rc
            .borrow()
            .get_current_turn_soldiers()
            .into_iter()
            .filter(|&id| id > 0)
        {
            turn_ids.push(i64::from(sid));
        }
        d.set("turn_soldiers", &turn_ids);

        let mut checkpoints = PackedInt64Array::new();
        if let Some(player) = backend.replay.as_ref() {
            for &cp in &player.checkpoints {
                checkpoints.push(i64::from(cp));
            }
        }
        d.set("replay_checkpoints", &checkpoints);

        let mut ents = VarArray::new();
        for e in entities_snapshot_from(client) {
            let mut ed = VarDictionary::new();
            ed.set("id", i64::from(e.entity_id));
            ed.set(
                "owner_id",
                e.owner_player_id.map(i64::from).unwrap_or(-1),
            );
            ed.set("is_target", e.is_target);
            ed.set("team", i64::from(e.team));
            ed.set("x", e.pos_x);
            ed.set("y", e.pos_y);
            ed.set("radius", e.radius);
            ed.set("alive", e.alive);
            ed.set("name", &GString::from(e.name.as_str()));
            ed.set("skin", &GString::from(e.skin.as_str()));
            ed.set("face", &GString::from(e.face.as_str()));
            ed.set("hat", &GString::from(e.hat.as_str()));
            ents.push(&ed);
        }
        d.set("entities", &ents);

        let mut players = VarArray::new();
        for p in players_snapshot_from(client) {
            let mut pd = VarDictionary::new();
            pd.set("player_id", i64::from(p.player_id));
            pd.set("connection_id", i64::from(p.connection_id));
            pd.set("is_bot", p.is_bot);
            pd.set("bot_tier", i64::from(p.bot_tier));
            pd.set("team", p.team.map_or(-1, |t| i64::from(t.as_byte())));
            pd.set("has_name", p.name.is_some());
            pd.set("soldiers", i64::from(p.soldiers));
            pd.set("name", &GString::from(p.name.as_deref().unwrap_or_default()));
            pd.set("skin", &GString::from(p.skin.as_deref().unwrap_or_default()));
            pd.set("face", &GString::from(p.face.as_deref().unwrap_or_default()));
            pd.set("hat", &GString::from(p.hat.as_deref().unwrap_or_default()));
            pd.set("rank", p.rank.map(i64::from).unwrap_or(-1));
            players.push(&pd);
        }
        d.set("players", &players);
        d
    }

    #[func]
    fn live_start_campaign(&mut self, level_index: i64) -> bool {
        let clamped = level_index.clamp(0, (CAMPAIGN_LEVEL_COUNT as i64) - 1);
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        self.mount_audio_control_if_present();
        self.mount_campaign_control_if_present();
        self.stop_live_session();
        self.app_mode = AppMode::Campaign;
        self.selected_level = Some(format!("level_{clamped}"));
        self.dispatch_command_collecting_actions("start_level");
        self.backend.borrow().has_client()
    }

    #[func]
    fn live_create_host(&mut self) -> i64 {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        self.mount_audio_control_if_present();
        self.stop_live_session();
        self.app_mode = AppMode::Multiplayer;
        self.selected_level = None;
        self.dispatch_command_collecting_actions("create_game");
        self.backend.borrow().local_server_port().map_or(-1, i64::from)
    }

    #[func]
    fn live_connect_remote(&mut self, addr: GString, request_player: bool) -> bool {
        let raw = addr.to_string();
        let Ok(parsed) = raw.trim().parse::<std::net::SocketAddr>() else {
            return false;
        };
        // 调试入口可跳过主菜单和多人大厅，独立测试也可仅构造根节点。
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        self.mount_audio_control_if_present();
        self.stop_live_session();
        self.app_mode = AppMode::Multiplayer;
        self.selected_level = None;
        self.backend.borrow_mut()
            .start_client_to_remote_server(parsed, GraphwarBackend::network_client);
        Self::diag_attach_live_session(self.diag_key(), &self.backend, request_player);
        true
    }

    #[func]
    fn live_start_replay_path(&mut self, path: GString) -> bool {
        self.start_live_replay_path(&path.to_string())
    }

    #[func]
    fn live_start_replay_text(&mut self, text: GString) -> bool {
        let events = parse_event_lines(&text.to_string());
        !events.is_empty() && self.start_live_replay_events(events, None)
    }

    #[func]
    fn live_replay_toggle_pause(&mut self) -> bool {
        let paused = {
            let mut backend = self.backend.borrow_mut();
            backend.toggle_replay_pause();
            backend.is_paused()
        };
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_hidden_muted(paused);
        }
        self.process_frame_controls();
        paused
    }

    #[func]
    fn live_replay_set_paused(&mut self, paused: bool) -> bool {
        let now_paused = {
            let mut backend = self.backend.borrow_mut();
            if paused {
                backend.pause_replay();
            } else if backend.is_paused() {
                backend.toggle_replay_pause();
            }
            backend.is_paused()
        };
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_hidden_muted(now_paused);
        }
        self.process_frame_controls();
        now_paused
    }

    #[func]
    fn live_replay_next_checkpoint(&mut self) -> i64 {
        self.replay_next_checkpoint_live();
        self.process_frame_controls();
        self.live_backend_current_tick()
            .map(i64::from)
            .unwrap_or(-1)
    }

    #[func]
    fn live_replay_prev_checkpoint(&mut self) -> i64 {
        CommandBusHost::on_plane_clear_state(self);
        CommandBusHost::on_play_screen_clear_state(self);
        CommandBusHost::on_replay_prev_checkpoint(self);
        CommandBusHost::on_plane_queue_redraw(self);
        self.live_backend_current_tick()
            .map(i64::from)
            .unwrap_or(-1)
    }

    #[func]
    fn live_replay_seek(&mut self, target_tick: i64) -> i64 {
        let target = target_tick.max(0) as u32;
        let previous = self.live_backend_current_tick();
        if previous.is_some_and(|t| target < t) {
            self.clear_live_play_visuals();
        }
        if self.backend.borrow().is_replay_active() {
            let current = previous.unwrap_or(0);
            if target < current {
                {
                    let mut backend = self.backend.borrow_mut();
                    backend.client = Some(GraphwarGameClient::new(
                        (std::net::Ipv6Addr::LOCALHOST, 0).into(),
                        Some(backend.player_config.clone()),
                    ));
                    backend.resubscribe_to_events();
                }
                self.diag_reset_for_replay_rewind();
                self.diag_observe_replay(self.backend.borrow().client.as_ref().unwrap());
            }
            {
                let mut backend = self.backend.borrow_mut();
                let GraphwarBackend { replay, client, .. } = &mut *backend;
                if let (Some(player), Some(core)) = (replay.as_mut(), client.as_mut()) {
                    if target < current {
                        player.cursor = None;
                        player.tick = 0;
                        let first_tick = player.events.first().map_or(0, |e| e.tick);
                        core.get_module::<GraphwarTickHandler>().borrow_mut().set_tick(first_tick.min(target));
                    }
                    if target != current {
                        player.inject_events(player.next_index(), target, core);
                    }
                    player.process(core);
                    if target != current {
                        player.pause(core);
                    }
                    core.process_events();
                }
            }
        }
        self.sync_replay_jump(previous);
        self.live_backend_current_tick()
            .map(i64::from)
            .unwrap_or(-1)
    }

    #[func]
    fn live_replay_step_ticks(&mut self, ticks: i64) -> i64 {
        let previous = self.live_backend_current_tick();
        let count = ticks.clamp(0, 10_000) as u32;
        let ran = {
            let mut backend = self.backend.borrow_mut();
            let GraphwarBackend { replay, client, .. } = &mut *backend;
            if let (Some(player), Some(core)) = (replay.as_mut(), client.as_mut()) {
                for _ in 0..count {
                    core.tick();
                    player.process(core);
                    core.process_events();
                }
                core.get_module::<GraphwarTickHandler>().borrow_mut().sync_to_now();
                count
            } else {
                0
            }
        };
        self.sync_replay_jump(previous);
        i64::from(ran)
    }

    #[func]
    fn live_fire_expression(&mut self, expr: GString) -> bool {
        let s = expr.to_string();
        if let Some(mut input) = self.function_input.clone() {
            input.bind_mut().set_text_from_root(self, expr);
        }
        let sent = {
            let mut backend = self.backend.borrow_mut();
            !backend.is_replay_active() && backend.probe_function_fire(&s)
        };
        self.process_frame_controls();
        sent
    }

    #[func]
    fn live_fire_current(&mut self) -> bool {
        let expr = self
            .function_input
            .as_ref()
            .map(|i| i.get_text().to_string())
            .unwrap_or_default();
        let mut backend = self.backend.borrow_mut();
        !backend.is_replay_active() && backend.probe_function_fire(&expr)
    }

    #[func]
    fn live_send_start_game(&mut self) -> bool {
        let mut backend = self.backend.borrow_mut();
        if backend.is_replay_active() {
            return false;
        }
        backend.button_pressed("start_game");
        backend.has_client()
    }

    #[func]
    fn live_send_add_bot(&mut self, strength: i64) -> bool {
        self.backend
            .borrow_mut()
            .probe_add_bot(strength.max(0) as u32)
    }

    #[func]
    fn live_send_chat(&mut self, message: GString) -> bool {
        let mut backend = self.backend.borrow_mut();
        !backend.is_replay_active() && backend.probe_chat(message)
    }

    #[func]
    fn live_disconnect(&mut self) {
        self.stop_live_session();
    }

    #[func]
    fn live_pump_once(&mut self) -> i64 {
        let before = self.live_process_ticks_total();
        self.pump_live_backend_frame();
        self.live_process_ticks_total() - before
    }

    #[func]
    fn live_plane_points(&self) -> PackedVector2Array {
        let Some(plane) = &self.play_plane else {
            return PackedVector2Array::new();
        };
        for child in plane.get_children().iter_shared() {
            if let Ok(line) = child.try_cast::<godot::classes::Line2D>() {
                if !line.is_queued_for_deletion() && line.get_point_count() > 0 {
                    return line.get_points();
                }
            }
        }
        PackedVector2Array::new()
    }

    #[func]
    fn live_set_axis_mode(&mut self, mode: i64) {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        if let Some(plane) = &mut self.play_plane {
            plane.bind_mut().set_axis_mode(mode);
        }
    }

    #[func(rename = play_screen_show_names)]
    fn inspect_play_screen_show_names(&self) -> bool {
        self.play_screen_control()
            .is_none_or(|screen| screen.borrow().show_names())
    }
}

impl GraphwarRootNode {
    fn sound_slot_hex_label(slot: SoundSlot) -> String {
        format!("0x{:02x}", slot.offset())
    }

    fn dict_i64(dict: &VarDictionary, key: &str, default: i64) -> i64 {
        dict.get(key)
            .and_then(|v| v.try_to::<i64>().ok())
            .unwrap_or(default)
    }

    fn dict_bool(dict: &VarDictionary, key: &str, default: bool) -> bool {
        dict.get(key)
            .and_then(|v| v.try_to::<bool>().ok())
            .unwrap_or(default)
    }

    fn dict_string(dict: &VarDictionary, key: &str) -> String {
        dict.get(key)
            .and_then(|v| v.try_to::<GString>().ok())
            .map(|s| s.to_string())
            .unwrap_or_default()
    }

    fn dict_color_rgb(dict: &VarDictionary, key: &str) -> Option<[u8; 3]> {
        let c = dict.get(key)?.try_to::<Color>().ok()?;
        Some([
            (c.r * 255.0).round().clamp(0.0, 255.0) as u8,
            (c.g * 255.0).round().clamp(0.0, 255.0) as u8,
            (c.b * 255.0).round().clamp(0.0, 255.0) as u8,
        ])
    }

    /// 两个分析接口可以在同一次场景同步内跨过多帧。原版回放按钮仍走播放器。
    fn sync_replay_jump(&mut self, previous: Option<u32>) {
        let replay_tick = {
            let backend = self.backend.borrow();
            if backend.is_replay_active() {
                backend.client.as_ref().map(|c| {
                    c.get_module::<GraphwarTickHandler>().borrow().current_tick()
                })
            } else {
                None
            }
        };
        if let (Some(plane), Some(cur), Some(old)) = (&mut self.play_plane, replay_tick, previous) {
            if cur < old {
                // 分析接口回跳可能停在首个函数事件之前，清掉上一个客户端的标签。
                if let Some(screen) = &self.play_screen_control {
                    screen.borrow_mut().reset_for_match();
                }
            }
            if cur.saturating_sub(old) > 1 {
                plane.bind_mut().reconcile_replay_seek(old);
            }
        }
        self.process_frame_controls();
    }
}


/// Bridge action record returned from diagnostic command dispatch calls.
#[derive(Debug, Clone, PartialEq, Eq)]
enum AppBridgeAction {
    ShowScreen(&'static str),
    ShowPopUp(&'static str),
    SelectLevel(String),
    StartLevel(String),
    ConnectRemote(String),
    StopMatch,
    StartLanAndBroker,
    StopLanAndBroker,
    AddBot(u32),
    ToggleMute(bool),
    ToggleNames(bool),
    ToggleViewFunctions(bool),
    ReplayUpdate,
    SyncSetupState,
    BackendButton(String),
}

impl AppBridgeAction {
    fn to_variant_dict(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        match self {
            Self::ShowScreen(screen) => {
                d.set("op", &GString::from("show_screen"));
                d.set("screen", &GString::from(*screen));
            }
            Self::ShowPopUp(popup) => {
                d.set("op", &GString::from("show_pop_up"));
                d.set("popup", &GString::from(*popup));
            }
            Self::SelectLevel(key) => {
                d.set("op", &GString::from("select_level"));
                d.set("key", &GString::from(key.as_str()));
            }
            Self::StartLevel(key) => {
                d.set("op", &GString::from("start_level"));
                d.set("key", &GString::from(key.as_str()));
            }
            Self::ConnectRemote(addr) => {
                d.set("op", &GString::from("connect_remote"));
                d.set("addr", &GString::from(addr.as_str()));
            }
            Self::StopMatch => {
                d.set("op", &GString::from("stop_match"));
            }
            Self::StartLanAndBroker => {
                d.set("op", &GString::from("start_lan_and_broker"));
            }
            Self::StopLanAndBroker => {
                d.set("op", &GString::from("stop_lan_and_broker"));
            }
            Self::AddBot(strength) => {
                d.set("op", &GString::from("add_bot"));
                d.set("strength", *strength as i64);
            }
            Self::ToggleMute(muted) => {
                d.set("op", &GString::from("toggle_mute"));
                d.set("muted", *muted);
            }
            Self::ToggleNames(show_names) => {
                d.set("op", &GString::from("toggle_names"));
                d.set("show_names", *show_names);
            }
            Self::ToggleViewFunctions(view_functions) => {
                d.set("op", &GString::from("toggle_view_functions"));
                d.set("view_functions", *view_functions);
            }
            Self::ReplayUpdate => {
                d.set("op", &GString::from("replay_update"));
            }
            Self::SyncSetupState => {
                d.set("op", &GString::from("sync_setup_state"));
            }
            Self::BackendButton(cmd) => {
                d.set("op", &GString::from("backend_button"));
                d.set("cmd", &GString::from(cmd.as_str()));
            }
        }
        d
    }
}

/// Short diagnostic tag name for [`ButtonCommand`].
fn button_command_tag(cmd: ButtonCommand<'_>) -> &'static str {
    match cmd {
        ButtonCommand::PlayerSettings => "player_settings",
        ButtonCommand::ExitPlayerSettings => "exit_player_settings",
        ButtonCommand::Campaign => "campaign",
        ButtonCommand::Level(_) => "level",
        ButtonCommand::NextCheckpoint => "next_checkpoint",
        ButtonCommand::Replay => "replay",
        ButtonCommand::PrevCheckpoint => "prev_checkpoint",
        ButtonCommand::AddBot => "add_bot",
        ButtonCommand::JoinIp => "join_ip",
        ButtonCommand::ExitPlay => "exit_play",
        ButtonCommand::AddBotTier(_) => "add_bot_tier",
        ButtonCommand::SaveClip => "save_clip",
        ButtonCommand::PlayPause => "play_pause",
        ButtonCommand::StartLevel => "start_level",
        ButtonCommand::Multiplayer => "multiplayer",
        ButtonCommand::CreateGame => "create_game",
        ButtonCommand::ToggleMute => "toggle_mute",
        ButtonCommand::CancelLevel => "cancel_level",
        ButtonCommand::JoinJoinIp => "join_join_ip",
        ButtonCommand::ToggleNames => "toggle_names",
        ButtonCommand::SaveSummary => "save_summary",
        ButtonCommand::UnlockSkins => "unlock_skins",
        ButtonCommand::ExitCampaign => "exit_campaign",
        ButtonCommand::AskExitPlay => "ask_exit_play",
        ButtonCommand::CancelAddBot => "cancel_add_bot",
        ButtonCommand::ExitLanLobby => "exit_lan_lobby",
        ButtonCommand::CancelJoinIp => "cancel_join_ip",
        ButtonCommand::ExitGameSetup => "exit_game_setup",
        ButtonCommand::OkDisconnected => "ok_disconnected",
        ButtonCommand::SaveScreenshot => "save_screenshot",
        ButtonCommand::CancelExitPlay => "cancel_exit_play",
        ButtonCommand::ExitReplayLobby => "exit_replay_lobby",
        ButtonCommand::CancelConnecting => "cancel_connecting",
        ButtonCommand::ToggleViewFunctions => "toggle_view_functions",
        ButtonCommand::BackendStartGame => "start_game",
        ButtonCommand::BackendFire => "fire",
        ButtonCommand::Unhandled(_) => "unhandled",
    }
}

impl GraphwarRootNode {
    fn ensure_scene_graph(&mut self) -> i64 {
        if !self.screens.is_empty() {
            return self.child_slot_count();
        }
        let root = self.to_gd().upcast::<Node>();
        let Some(screens) = GraphwarNodes::get_node_by_name_rec::<Control>(
            root.clone(), HOLDER_NAMES[0],
        ) else {
            return self.build_synthetic_scene_graph();
        };
        self.collect_screens(screens);
        self.iap_holder = GraphwarNodes::get_node_by_name_rec(root.clone(), HOLDER_NAMES[1]);
        self.ad_holder = GraphwarNodes::get_node_by_name_rec(root.clone(), HOLDER_NAMES[2]);
        self.ad_switch = GraphwarNodes::get_node_by_name_rec(root, AD_HOLDER_CLASS);
        self.child_slot_count()
    }

    /// Mounts `GraphwarPlayScreenControl` and the live `GraphwarPlane` drawers when `PlayScreen` is present.
    fn mount_play_screen_control_if_present(&mut self) {
        if self.play_screen_control.is_some() || self.has_demo_wiring() {
            return;
        }
        let Some(play_screen) = self.screens.get(Screen::PlayScreen.name()).cloned() else {
            return;
        };
        if let Some(mut plane) = GraphwarNodes::get_node_by_name_rec::<crate::graphwar_plane::GraphwarPlane>(
            play_screen.clone().upcast::<Node>(),
            "GraphwarPlane",
        ) {
            plane.bind_mut().mount_live_drawers();
            self.play_plane = Some(plane);
        }
        self.play_screen_control = Some(GraphwarPlayScreenControl::new(
            self.to_gd().upcast::<Node>(),
            self.backend.clone(),
            self.texture_loader.clone(),
        ));
    }

    /// Mounts `GraphwarAudioControl`, binds `MuteButton`, and applies the persisted mute setting.
    fn mount_audio_control_if_present(&mut self) {
        if self.audio_control.is_some() || self.has_demo_wiring() {
            return;
        }
        if !self.screens.contains_key(Screen::PlayScreen.name()) {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        self.mount_audio_control(&self_node);
    }

    /// Mounts `GraphwarCampaignControl` and loads unlocked campaign level visibility from disk.
    fn mount_campaign_control_if_present(&mut self) {
        if self.campaign_control.is_some() {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        if GraphwarNodes::get_node_by_name_rec::<Button>(self_node.clone(), "level_0").is_none()
        {
            return;
        }
        let ctrl = Rc::new(RefCell::new(GraphwarCampaignControl::new(self_node)));
        ctrl.borrow_mut().load_current_level();
        self.campaign_control = Some(ctrl);
    }

    /// Mounts `GraphwarLobbyControl` binding the LAN/global lobby source buttons.
    fn mount_lobby_control_if_present(&mut self) {
        if self.lobby_control.is_some() || self.has_demo_wiring() {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        use crate::graphwar_button::GraphwarButton;
        use crate::graphwar_lobby_control::{NODE_LAN_VBOX, NODE_SHOW_GLOBAL, NODE_SHOW_LOCAL};
        use crate::graphwar_lan_vbox::GraphwarLanVBox;
        // Diagnostic scenes may only mount a subset of the lobby.
        if self_node.is_inside_tree()
            && GraphwarNodes::get_node_by_name::<GraphwarButton>(self_node.clone(), NODE_SHOW_LOCAL).is_some()
            && GraphwarNodes::get_node_by_name::<GraphwarButton>(self_node.clone(), NODE_SHOW_GLOBAL).is_some()
            && GraphwarNodes::get_node_by_name::<GraphwarLanVBox>(self_node.clone(), NODE_LAN_VBOX).is_some()
        {
            self.lobby_control = Some(GraphwarLobbyControl::new(self_node));
        }
    }

    /// Resolves the live `GraphwarSetupControl` node directly from the scene tree.
    fn find_setup_control(&self) -> Option<Gd<GraphwarSetupControl>> {
        if self.has_demo_wiring() {
            return None;
        }
        let self_node = self.to_gd().upcast::<Node>();
        if self_node.is_inside_tree() {
            GraphwarNodes::get_node_by_name::<GraphwarSetupControl>(
                self_node,
                "GraphwarSetupControl",
            )
        } else {
            GraphwarNodes::get_node_by_name_rec::<GraphwarSetupControl>(
                self_node,
                "GraphwarSetupControl",
            )
        }
    }

    /// Skip incomplete scene fragments used by diagnostics.
    fn mount_replay_screen_if_present(&mut self) {
        if self.replay_screen_control.is_some() || self.has_demo_wiring() {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        if GraphwarNodes::get_node_by_name_rec::<godot::classes::VBoxContainer>(
            self_node.clone(),
            crate::graphwar_replay_control::REPLAYS_CONTAINER,
        ).is_some() {
            self.mount_replay_screen(&self_node);
        }
    }

    /// Returns the number of direct child nodes under `GraphwarRootNode`.
    fn child_slot_count(&self) -> i64 {
        self.base().get_child_count() as i64
    }

}
