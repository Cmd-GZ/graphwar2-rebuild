// 开发版 Godot 自测接口。通过 include! 与节点共用模块，诊断状态存于侧挂表不占节点布局。
use crate::_scaffold::api::join_text;
use std::cell::RefCell;
use std::net::{IpAddr, Ipv6Addr};
use std::rc::Rc;

use godot::builtin::{VarArray, VarDictionary};

use crate::graphwar_backend::GraphwarBackend;
use crate::graphwar_campaign_control::GraphwarCampaignControl;
use crate::graphwar_color_manager::GraphwarColor;
use crate::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
use crate::graphwar_player_config::GraphwarPlayerConfig;
use crate::graphwar_remote_event_handler::INITIAL_PLAYER_SOLDIERS;
use crate::graphwar_setup_control as setup;

/// The 11 optional controls looked up after the root node.
pub const ALL_GET_NODE_NAMES: [&str; 11] = [
    "RoomNameLineEdit",
    "AxisModeButton",
    "FunctionModeButton",
    "TurnModeButton",
    "TurnTimeButton",
    "LockButton",
    "ChatButtonSetup",
    "ChatButtonPlay",
    "ChatPopUp",
    "ChatBox",
    "ChatLineEdit",
];

/// Subset of child nodes synthesized by `build_stub_children` for standalone signal checks.
pub const STUB_NODE_NAMES: [&str; 3] = ["RoomNameLineEdit", "ChatPopUp", "ChatLineEdit"];

/// Marker type for standalone setup controller state helpers.
pub struct GraphwarSetupControlStateMarker;

/// Wrapper for a single chat message payload emitted to GDScript.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ChatMessage(pub String);

/// Helpers for the standalone room inspector.
pub mod godot_host {
    use crate::graphwar_texture_loader::{FACES, HATS, SKINS};

    /// Fallback port for rooms created by the inspector.
    pub const DEFAULT_LOCAL_SERVER_PORT: u16 = 35245;

    pub use crate::graphwar_game_client::live_runtime::LivePlayerRecord as LiveSetupPlayer;

    pub(super) fn skin_index_by_name(name: &str) -> i64 {
        SKINS
            .iter()
            .position(|&s| s == name)
            .map(|i| i as i64)
            .unwrap_or(0)
    }

    pub(super) fn face_index_by_name(name: &str) -> i64 {
        if name == "no_face" || name.is_empty() {
            return -1;
        }
        FACES
            .iter()
            .position(|&s| s == name)
            .map(|i| i as i64)
            .unwrap_or(-1)
    }

    pub(super) fn hat_index_by_name(name: &str) -> i64 {
        if name == "no_hat" || name.is_empty() {
            return -1;
        }
        HATS.iter()
            .position(|&s| s == name)
            .map(|i| i as i64)
            .unwrap_or(-1)
    }
}

impl GraphwarSetupControl {
    /// Exports a Godot `VarDictionary` snapshot directly from `self` and `backend.client`.
    pub(crate) fn snapshot_dict_with_backend(&self, backend: &GraphwarBackend) -> VarDictionary {
        let mut d = VarDictionary::new();
        let game_ip_text =
            GraphwarNodes::get_node_by_name::<Label>(self.to_gd().upcast::<Node>(), "GameIpLabel")
                .map(|l| l.get_text())
                .unwrap_or_default();

        if let Some(client) = backend.client.as_ref() {
            let state_mod = client.get_module::<GraphwarGameStateManager>();
            let mode_mod = client.get_module::<GraphwarModeManager>();
            let turn_mod = client.get_module::<GraphwarTurnManager>();
            let local_mod = client.get_module::<GraphwarLocalPlayerManager>();
            let player_mod = client.get_module::<GraphwarPlayerManager>();
            let soldier_mod = client.get_module::<SoldierTable>();
            let team_mod = client.get_module::<GraphwarTeamManager>();
            let name_mod = client.get_module::<GraphwarNameManager>();
            let gfx_mod = client.get_module::<GraphwarGraphicsManager>();
            let rank_mod = client.get_module::<GraphwarRankManager>();
            let bot_mod = client.get_module::<GraphwarComputerPlayerManager>();

            let state = state_mod.borrow();
            let modes = mode_mod.borrow();
            let turns = turn_mod.borrow();
            let local = local_mod.borrow();
            let players_mgr = player_mod.borrow();
            let soldiers = soldier_mod.borrow();
            let teams = team_mod.borrow();
            let names = name_mod.borrow();
            let graphics = gfx_mod.borrow();
            let ranks = rank_mod.borrow();
            let bots = bot_mod.borrow();

            let local_first_rank = local
                .player_ids
                .first()
                .and_then(|&pid| ranks.get_rank(pid));
            let rank_reqs: i64 = if local.player_ids.is_empty() { 0 } else { 1 };

            d.set("active_client", true);
            d.set("has_local_server", backend.local_server_port().is_some());
            d.set(
                "is_leader_local",
                GraphwarSetupControl::is_leader_local(client),
            );
            d.set("room_name", &GString::from(state.game_name.as_str()));
            d.set("locked", state.lock);
            d.set("axis_mode", i64::from(modes.axis_mode.as_u8()));
            d.set("function_mode", i64::from(modes.function_mode.as_u8()));
            d.set("turn_mode", i64::from(turns.get_turn_mode().as_u8()));
            d.set("time_mode", i64::from(modes.time_mode.as_u8()));
            d.set("chat_icon_state", i64::from(self.chat_icon_state as u8));
            d.set(
                "chat_open",
                self.chat_icon_state == setup::ChatIconState::Open,
            );
            d.set("chat_message_count", self.chat_messages.len() as i64);
            d.set("team1_row_count", self.team1_entries.len() as i64);
            d.set("team2_row_count", self.team2_entries.len() as i64);
            d.set("game_ip_text", &game_ip_text);
            d.set("rank_requests_sent", rank_reqs);
            d.set("local_rank", local_first_rank.map(i64::from).unwrap_or(-1));

            let mut pids: Vec<u32> = players_mgr.players.keys().copied().collect();
            pids.sort_unstable();
            let mut players = VarArray::new();
            for pid in pids {
                let is_bot = bots.is_computer_player(pid)
                    || graphics
                        .skins
                        .get(&pid)
                        .is_some_and(|s| s.starts_with("bot_"));
                let bot_tier = bots
                    .get(pid)
                    .map(|b| i32::from(b.params.tier()))
                    .unwrap_or_else(|| if is_bot { 0 } else { -1 });
                let name = names.get_name(pid);
                let team = teams.get_team(pid);
                let soldier_count = soldiers.get_soldiers_from_owner(pid).len() as i64;
                let skin = graphics.get_skin_graphics(pid).cloned();
                let face = graphics.get_face_graphics(pid).cloned();
                let hat = graphics.get_hat_graphics(pid).cloned();

                let mut pd = VarDictionary::new();
                pd.set("player_id", i64::from(pid));
                pd.set("has_name", name.is_some());
                pd.set("name", &GString::from(name.as_deref().unwrap_or_default()));
                pd.set("team", team.map_or(-1, |t| i64::from(t.as_byte())));
                pd.set("is_bot", is_bot);
                pd.set("bot_tier", i64::from(bot_tier));
                pd.set("soldiers", soldier_count);
                pd.set(
                    "skin",
                    if is_bot {
                        -1i64
                    } else {
                        skin.as_deref().map_or(-1, godot_host::skin_index_by_name)
                    },
                );
                pd.set(
                    "face",
                    face.as_deref().map_or(-1, godot_host::face_index_by_name),
                );
                pd.set(
                    "hat",
                    hat.as_deref().map_or(-1, godot_host::hat_index_by_name),
                );
                pd.set(
                    "skin_name",
                    &GString::from(skin.as_deref().unwrap_or_default()),
                );
                pd.set(
                    "face_name",
                    &GString::from(face.as_deref().unwrap_or_default()),
                );
                pd.set(
                    "hat_name",
                    &GString::from(hat.as_deref().unwrap_or_default()),
                );
                pd.set("rank", ranks.get_rank(pid).map(i64::from).unwrap_or(-1));
                players.push(&pd);
            }
            d.set("players", &players);
        } else {
            let defaults = setup::ROOM_DEFAULT_OPTIONS;
            d.set("active_client", false);
            d.set("has_local_server", false);
            d.set("is_leader_local", false);
            d.set("room_name", &GString::from("Graphwar Game"));
            d.set("locked", false);
            d.set("axis_mode", i64::from(defaults.axis.as_u8()));
            d.set("function_mode", i64::from(defaults.function.as_u8()));
            d.set("turn_mode", i64::from(defaults.turns.as_u8()));
            d.set("time_mode", i64::from(defaults.time.as_u8()));
            d.set("chat_icon_state", i64::from(self.chat_icon_state as u8));
            d.set(
                "chat_open",
                self.chat_icon_state == setup::ChatIconState::Open,
            );
            d.set("chat_message_count", self.chat_messages.len() as i64);
            d.set("team1_row_count", self.team1_entries.len() as i64);
            d.set("team2_row_count", self.team2_entries.len() as i64);
            d.set("game_ip_text", &game_ip_text);
            d.set("rank_requests_sent", 0i64);
            d.set("local_rank", -1i64);
            d.set("players", &VarArray::new());
        }
        d
    }

    /// Initializes an offline local room directly on `backend.client` for diagnostic probes.
    pub(crate) fn create_local_room_with_handles(
        &mut self,
        server_port: u16,
        backend: &Rc<RefCell<GraphwarBackend>>,
        player_config: &Rc<RefCell<GraphwarPlayerConfig>>,
    ) {
        self.free_all_entry_rows();
        let (name, skin, face, hat) = {
            let cfg = player_config.borrow();
            (
                cfg.name.clone(),
                cfg.skin.clone(),
                cfg.face.clone(),
                cfg.hat.clone(),
            )
        };
        let addr = SocketAddr::new(IpAddr::V6(Ipv6Addr::LOCALHOST), server_port);
        let mut client = GraphwarGameClient::with_transport::<TcpStream>(
            Some(addr),
            Some(player_config.clone()),
            Some(Box::new(GraphwarCampaignControl::get_current_level)),
        );
        let pid = 1u32;
        client.inject_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent {
            connection_id: 1,
        }));
        client.process_events();
        client.inject_event(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: pid,
            connection_id: 1,
        }));
        client.inject_event(GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
            entity_id: pid,
            team: GraphwarTeam::Team1,
        }));
        client.inject_event(GraphwarEvent::NameInfo(ge::NameInfoEvent {
            entity_id: pid,
            name,
        }));
        client.inject_event(GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
            entity_id: pid,
            graphics_str: skin,
        }));
        client.inject_event(GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
            entity_id: pid,
            graphics_str: face,
        }));
        client.inject_event(GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
            entity_id: pid,
            graphics_str: hat,
        }));
        client.inject_event(GraphwarEvent::ColorInfo(ge::ColorInfoEvent {
            entity_id: pid,
            color: GraphwarColor::new(186, 42, 32),
        }));
        for idx in 0..INITIAL_PLAYER_SOLDIERS {
            client.inject_event(GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
                soldier_id: 100 + idx as u32,
                player_id: pid,
            }));
        }
        client.inject_event(GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent {
            game_name: "Graphwar Game".to_owned(),
        }));
        client.inject_event(GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
            game_state: crate::graphwar_game_state_manager::GraphwarGameState::Setup,
        }));
        client.process_events();
        let rank_events: Vec<GraphwarEvent> = client
            .event_queue
            .borrow_mut()
            .drain_entries()
            .into_iter()
            .filter_map(|e| match e {
                GraphwarEvent::RankRequest(ge::RankRequestEvent { entity_id, rank }) => {
                    Some(GraphwarEvent::RankInfo(ge::RankInfoEvent {
                        entity_id,
                        rank,
                    }))
                }
                _ => None,
            })
            .collect();
        for ev in rank_events {
            client.inject_event(ev);
        }
        client.process_events();
        {
            let mut b = backend.borrow_mut();
            b.client = Some(client);
            b.resubscribe_to_events();
        }
        self.prev_is_leader_local = None;
        self.ip_dirty = true;
        if let Some(edit) = self.room_name_line_edit.as_mut() {
            edit.set_text(&GString::from("Graphwar Game"));
        }
    }

    /// Updates `title` and emits `options_changed` in diagnostic builds, returning the current axis discriminant.
    fn after_options_changed(&mut self) -> i64 {
        self.force_title_update();
        let (axis, function, turns, time) = self.diag_bump_options_changed();
        self.signals()
            .options_changed()
            .emit(axis, function, turns, time);
        axis
    }

    fn emit_start_requested(&mut self) {
        self.signals().start_requested().emit();
    }

    fn emit_exit_requested(&mut self) {
        self.signals().exit_requested().emit();
    }

    fn emit_chat_message(&mut self, text: &GString) {
        let payload = text.clone();
        self.signals().chat_message().emit(&payload);
    }
}

/// Maps raw team ID `2` to `Team::Two` and all other values to `Team::One`.
fn team_of(raw: i64) -> Team {
    if raw == 2 {
        Team::Two
    } else {
        Team::One
    }
}

#[allow(dead_code)]
fn cycle_probe() -> (AxisMode, FunctionMode, TurnMode, TimeMode) {
    (
        AxisMode::EveryUnit.next(),
        FunctionMode::NormalFunction.next(),
        TurnMode::SequentialTurns.next(),
        TimeMode::Timer1m.next(),
    )
}

#[cfg(all(test, not(feature = "player-build")))]
mod tests {
    include!("unit_tests/graphwar_setup_control__d1_tests.rs");
}

struct SetupControlDiagnostics {
    options: SetupOptions,
    entries: Vec<PlayerEntry>,
    room_name: GString,
    title: GString,
    chat_log: Vec<GString>,
    live: bool,
    wired: i64,
    missing: Rc<RefCell<Vec<String>>>,
    ready_calls: i64,
    text_change_calls: i64,
    visibility_change_calls: i64,
    chat_submitted_calls: i64,
    title_update_calls: i64,
    options_changed_calls: i64,
}

impl Default for SetupControlDiagnostics {
    fn default() -> Self {
        Self {
            options: ROOM_DEFAULT_OPTIONS,
            entries: Vec::new(),
            room_name: GString::new(),
            title: GString::new(),
            chat_log: Vec::new(),
            live: false,
            wired: 0,
            missing: Rc::new(RefCell::new(Vec::new())),
            ready_calls: 0,
            text_change_calls: 0,
            visibility_change_calls: 0,
            chat_submitted_calls: 0,
            title_update_calls: 0,
            options_changed_calls: 0,
        }
    }
}

thread_local! {
    static SETUP_DIAGNOSTICS: RefCell<HashMap<usize, SetupControlDiagnostics>> =
        RefCell::new(HashMap::new());
}

fn reset_setup_diagnostics(key: usize) {
    let _ = SETUP_DIAGNOSTICS.try_with(|map| {
        if let Ok(mut guard) = map.try_borrow_mut() {
            guard.remove(&key);
        }
    });
}

impl Drop for GraphwarSetupControl {
    fn drop(&mut self) {
        reset_setup_diagnostics(self.base.obj_sys() as usize);
    }
}

impl GraphwarSetupControl {
    /// Returns `true` when at least one of the 11 scene control handles has been bound.
    pub(crate) fn has_bound_live_nodes(&self) -> bool {
        self.room_name_line_edit.is_some()
            || self.axis_mode_button.is_some()
            || self.function_mode_button.is_some()
            || self.turn_mode_button.is_some()
            || self.turn_time_button.is_some()
            || self.lock_button.is_some()
            || self.chat_button_setup.is_some()
            || self.chat_button_play.is_some()
            || self.chat_pop_up.is_some()
            || self.chat_box.is_some()
            || self.chat_line_edit.is_some()
    }

    fn live_root(&self) -> Option<Gd<GraphwarRootNode>> {
        GraphwarNodes::get_node_by_name(self.to_gd().upcast(), "GraphwarRootNode")
    }

    fn live_root_handles(
        &self,
    ) -> Option<(Rc<RefCell<GraphwarBackend>>, Rc<RefCell<GraphwarTextureLoader>>)> {
        let root = self.live_root()?;
        let root = root.bind();
        Some((root.get_graphwar_backend(), root.get_texture_loader()))
    }

    fn live_root_player_config(&self) -> Option<Rc<RefCell<GraphwarPlayerConfig>>> {
        let root = self.live_root()?;
        let root = root.bind();
        Some(root.get_player_config())
    }

    fn diag_standalone(&self) -> bool {
        self.with_diag(|d| !d.live)
    }

    fn diag_wire_standalone(&mut self, myself: &Gd<GraphwarSetupControl>) {
        use setup::SetupSignalSource::{Child, ParentDescendant, SelfNode};
        self.with_diag_mut(|d| d.live = false);
        for (source, signal, handler) in setup::READY_SIGNAL_WIRINGS {
            let (name, target) = match source {
                SelfNode => ("self", Some(myself.clone().upcast::<Node>())),
                Child(name) | ParentDescendant(name) => {
                    let entry = crate::graphwar_nodes::GraphwarNodes::get_node_by_name::<LineEdit>(
                        myself.clone().upcast::<Node>(),
                        name,
                    );
                    (name, entry.map(|edit| edit.upcast::<Node>()))
                }
            };
            let Some(mut node) = target else {
                self.diag_push_missing(name.to_owned());
                continue;
            };
            let callable = myself.callable(handler);
            let err = node.connect(signal, &callable);
            if err == godot::global::Error::OK {
                self.diag_inc_wired();
            } else {
                self.diag_push_missing(format!("{name}.{signal}: {err:?}"));
            }
        }
    }

    /// A click changes the selected button only.
    pub(crate) fn on_chat_button_pressed_live(
        &mut self,
        slot: setup::ChatButtonSlot,
        texture_loader: &RefCell<GraphwarTextureLoader>,
    ) {
        let new_open = self.chat_icon_state.toggled_open();
        let next_state = self.chat_icon_state.toggled_state();
        let target = match slot {
            setup::ChatButtonSlot::Setup => self.chat_button_setup.as_mut(),
            setup::ChatButtonSlot::Play => self.chat_button_play.as_mut(),
        };
        if let Some(btn) = target {
            btn.set_button_icon(&texture_loader.borrow().get_chat_texture(next_state));
        }
        self.chat_icon_state = next_state;
        if let Some(popup) = self.chat_pop_up.as_mut() {
            popup.set_visible(new_open);
        }
    }

    /// The first unread message updates both buttons.
    pub(crate) fn push_chat_message_live(
        &mut self,
        sender_connection_id: u32,
        message: String,
        texture_loader: &RefCell<GraphwarTextureLoader>,
    ) {
        self.chat_messages.push(setup::ChatMessageEntry {
            sender_connection_id,
            cached_sender_name: None,
            text: message,
        });
        self.chat_dirty = true;
        if self.chat_icon_state == setup::ChatIconState::ClosedNoUnread {
            let unread = setup::ChatIconState::ClosedUnread;
            if let Some(btn) = self.chat_button_setup.as_mut() {
                btn.set_button_icon(&texture_loader.borrow().get_chat_texture(unread));
            }
            if let Some(btn) = self.chat_button_play.as_mut() {
                btn.set_button_icon(&texture_loader.borrow().get_chat_texture(unread));
            }
            self.chat_icon_state = unread;
        }
    }

    fn diag_key(&self) -> usize {
        self.base.obj_sys() as usize
    }

    fn with_diag<R>(&self, f: impl FnOnce(&SetupControlDiagnostics) -> R) -> R {
        let key = self.diag_key();
        SETUP_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let entry = guard.entry(key).or_default();
            f(entry)
        })
    }

    fn with_diag_mut<R>(&self, f: impl FnOnce(&mut SetupControlDiagnostics) -> R) -> R {
        let key = self.diag_key();
        SETUP_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let entry = guard.entry(key).or_default();
            f(entry)
        })
    }

    fn diag_begin_ready(&self, root: Option<&Gd<GraphwarRootNode>>) -> bool {
        self.with_diag_mut(|d| d.ready_calls += 1);
        root.is_none_or(|r| r.bind().is_demo_wired())
    }

    fn diag_inc_wired(&self) {
        self.with_diag_mut(|d| d.wired += 1);
    }

    fn diag_push_missing(&self, entry: String) {
        self.with_diag_mut(|d| d.missing.borrow_mut().push(entry));
    }

    fn diag_record_connected(&self, connected: [bool; 3]) {
        use setup::SetupSignalSource::{Child, ParentDescendant, SelfNode};
        self.with_diag_mut(|d| {
            d.live = true;
            for ((source, _, _), ok) in setup::READY_SIGNAL_WIRINGS.into_iter().zip(connected) {
                if ok {
                    d.wired += 1;
                } else {
                    let name = match source {
                        SelfNode => "self",
                        Child(name) | ParentDescendant(name) => name,
                    };
                    d.missing.borrow_mut().push(name.to_owned());
                }
            }
        });
    }

    fn diag_inc_visibility_change(&self) {
        self.with_diag_mut(|d| d.visibility_change_calls += 1);
    }

    fn diag_on_text_change(&self, text: GString) {
        self.with_diag_mut(|d| {
            d.text_change_calls += 1;
            d.room_name = text;
        });
    }

    fn diag_on_force_title_update(&self) {
        self.with_diag_mut(|d| {
            d.title_update_calls += 1;
            let names = d.options.names();
            d.title = GString::from(names.join(" ").as_str());
        });
    }

    /// Discard team widgets when explicitly replacing a diagnostic scene.
    pub(crate) fn free_all_entry_rows(&mut self) {
        for team in [&mut self.team1_entries, &mut self.team2_entries] {
            for (_, mut row) in team.drain() {
                if row.is_instance_valid() {
                    row.queue_free();
                }
            }
        }
        self.prev_is_leader_local = None;
    }

    fn diag_on_chat_submitted(&self, text: &GString) {
        self.with_diag_mut(|d| {
            d.chat_submitted_calls += 1;
            if d.chat_log.len() >= 8 {
                d.chat_log.remove(0);
            }
            d.chat_log.push(text.clone());
        });
    }

    fn diag_bump_options_changed(&self) -> (i64, i64, i64, i64) {
        self.with_diag_mut(|d| {
            d.options_changed_calls += 1;
            (
                d.options.axis.as_u8() as i64,
                d.options.function.as_u8() as i64,
                d.options.turns.as_u8() as i64,
                d.options.time.as_u8() as i64,
            )
        })
    }

    /// Contract 1 dev-only probe: reports whether live setup widgets are bound on this node.
    #[allow(dead_code)]
    pub(crate) fn is_live_mounted(&self) -> bool {
        self.has_bound_live_nodes()
    }

    /// Contract 1 dev-only probe: exports the live setup state dictionary directly from `self`.
    #[allow(dead_code)]
    pub(crate) fn diag_snapshot_dict(&self) -> VarDictionary {
        if let Some((backend, _)) = self.live_root_handles() {
            return self.snapshot_dict_with_backend(&backend.borrow());
        }
        VarDictionary::new()
    }

    /// Contract 1 dev-only probe: creates a standalone local room directly on `backend.client`.
    #[allow(dead_code)]
    pub(crate) fn diag_create_local_room(&mut self, server_port: u16) {
        if let (Some((backend, _)), Some(cfg)) =
            (self.live_root_handles(), self.live_root_player_config())
        {
            self.create_local_room_with_handles(server_port, &backend, &cfg);
        }
    }

    /// Contract 1 dev-only probe: injects a chat message directly onto `GraphwarSetupControl`.
    #[allow(dead_code)]
    pub(crate) fn diag_push_chat_message(&mut self, connection_id: u32, text: String) {
        if let Some((_, loader)) = self.live_root_handles() {
            self.push_chat_message_live(connection_id, text, &loader);
        }
    }

    /// Contract 1 dev-only probe: toggles the chat popup and button icon directly on `GraphwarSetupControl`.
    #[allow(dead_code)]
    pub(crate) fn diag_toggle_chat(&mut self, slot: setup::ChatButtonSlot) {
        if let Some((_, loader)) = self.live_root_handles() {
            self.on_chat_button_pressed_live(slot, &loader);
        }
    }

    /// Contract 1 dev-only probe: requests a room lock toggle when the local client is leader.
    #[allow(dead_code)]
    pub(crate) fn diag_toggle_lock(&mut self) {
        if let Some((backend, _)) = self.live_root_handles() {
            let is_leader = backend
                .borrow()
                .client
                .as_ref()
                .is_some_and(GraphwarSetupControl::is_leader_local);
            if is_leader {
                backend.borrow_mut().request_lock_change();
            }
        }
    }
}

#[godot_api(secondary)]
impl GraphwarSetupControl {
    /// 为独立信号测试建 3 个替身子节点。
    ///
    /// 幂等：已经有了就跳过。返回当前"名字对得上"的替身个数。
    ///
    /// ⚠️ 这是**替代**：原版这些节点在 `.tscn` 里，本类只 `get_node` 不建。
    #[func]
    fn build_stub_children(&mut self) -> i64 {
        // `RoomNameLineEdit`：原版是个 `LineEdit`（`text_changed → on_text_change`）。
        if self.base().find_child_ex("RoomNameLineEdit").owned(false).done().is_none() {
            let mut edit = LineEdit::new_alloc();
            edit.set_name("RoomNameLineEdit");
            let node = edit.clone().upcast::<Node>();
            self.base_mut().add_child(&node);
        }
        // `ChatPopUp`：测试用的聊天容器 `Control`，
        // 底下挂 `ChatLineEdit`（原版树是 `…/ChatContainer2/ChatLineEdit`）。
        if self.base().find_child_ex("ChatPopUp").owned(false).done().is_none() {
            let mut popup = Control::new_alloc();
            popup.set_name("ChatPopUp");
            popup.set_visible(false);
            let node = popup.clone().upcast::<Node>();
            self.base_mut().add_child(&node);
        }
        if self.base().find_child_ex("ChatLineEdit").owned(false).done().is_none() {
            let mut edit = LineEdit::new_alloc();
            edit.set_name("ChatLineEdit");
            let node = edit.clone().upcast::<Node>();
            if let Some(mut popup) = self.base().find_child_ex("ChatPopUp").owned(false).done() {
                popup.add_child(&node);
            } else {
                self.base_mut().add_child(&node);
            }
        }
        let mut found = 0;
        for name in STUB_NODE_NAMES {
            if self.base().find_child_ex(name).owned(false).done().is_some() {
                found += 1;
            }
        }
        found
    }

    /// `_ready` 里真连上了几条（期望 3；缺节点时更小）。
    #[func]
    fn wired_count(&self) -> i64 {
        self.with_diag(|d| d.wired)
    }

    /// 没找到 / 没连上的节点名（`|` 分隔）。
    #[func]
    fn missing_nodes(&self) -> GString {
        self.with_diag(|d| GString::from(join_text(&d.missing.borrow()).as_str()))
    }

    /// 标题字符串（`force_title_update` 的产物）。
    #[func]
    fn title_text(&self) -> GString {
        self.with_diag(|d| d.title.clone())
    }

    /// 房间名（`on_text_change` 收到的最新文本）。
    #[func]
    fn room_name(&self) -> GString {
        self.with_diag(|d| d.room_name.clone())
    }

    /// 聊天记录（`|` 分隔）。
    #[func]
    fn chat_log(&self) -> GString {
        self.with_diag(|d| {
            let messages: Vec<_> = d.chat_log.iter().map(ToString::to_string).collect();
            GString::from(join_text(&messages).as_str())
        })
    }

    /// 轴模式循环到下一档（**推断**的点击循环；原版没给这个按钮连 `pressed`）。
    #[func]
    fn cycle_axis_mode(&mut self) -> i64 {
        self.with_diag_mut(|d| d.options.axis = d.options.axis.next());
        self.after_options_changed()
    }

    /// 函数模式切换另一档。
    #[func]
    fn cycle_function_mode(&mut self) -> i64 {
        self.with_diag_mut(|d| d.options.function = d.options.function.next());
        self.after_options_changed()
    }

    /// 回合模式切换另一档。
    #[func]
    fn cycle_turns_mode(&mut self) -> i64 {
        self.with_diag_mut(|d| d.options.turns = d.options.turns.next());
        self.after_options_changed()
    }

    /// 回合时限循环到下一档（六档循环；原版观测到按 1 次 → `01:59`、按 2 次 → `02:59`）。
    #[func]
    fn cycle_time_mode(&mut self) -> i64 {
        self.with_diag_mut(|d| d.options.time = d.options.time.next());
        self.after_options_changed()
    }

    /// 轴模式判别值。
    #[func]
    fn axis_mode(&self) -> i64 {
        self.with_diag(|d| d.options.axis.as_u8() as i64)
    }

    /// 函数模式判别值。
    #[func]
    fn function_mode(&self) -> i64 {
        self.with_diag(|d| d.options.function.as_u8() as i64)
    }

    /// 回合模式判别值。
    #[func]
    fn turns_mode(&self) -> i64 {
        self.with_diag(|d| d.options.turns.as_u8() as i64)
    }

    /// 回合时限判别值。
    #[func]
    fn time_mode(&self) -> i64 {
        self.with_diag(|d| d.options.time.as_u8() as i64)
    }

    /// 四格的线上名字（`|` 分隔，顺序 axis / function / turn / time）。
    #[func]
    fn options_names(&self) -> GString {
        self.with_diag(|d| GString::from(d.options.names().join("|").as_str()))
    }

    /// 四格的图标路径（`|` 分隔，同样四格顺序）。
    #[func]
    fn options_icons(&self) -> GString {
        self.with_diag(|d| GString::from(d.options.icons().join("|").as_str()))
    }

    /// 回合时限的计时器标签（`02:59` 等）；无限档返回 `"inf"`（原版显示什么**未知**）。
    #[func]
    fn timer_label(&self) -> GString {
        self.with_diag(|d| match d.options.timer_label() {
            Some(label) => GString::from(label.as_str()),
            None => GString::from("inf"),
        })
    }

    /// 这一屏显示不显示倒计时。
    #[func]
    fn has_turn_clock(&self) -> bool {
        self.with_diag(|d| d.options.has_turn_clock())
    }

    /// 加一个人类玩家，返回新的条目数。
    #[func]
    fn add_human(&mut self, name: GString, team: i64, soldiers: i64) -> i64 {
        let team = team_of(team);
        let soldiers = soldiers.clamp(0, setup::MAX_SOLDIERS_PER_PLAYER as i64) as u8;
        self.with_diag_mut(|d| {
            d.entries.push(PlayerEntry::human(name.to_string(), team, soldiers));
            d.entries.len() as i64
        })
    }

    /// 加一个 Bot（难度档 `0..=5`），返回新的条目数。
    #[func]
    fn add_bot(&mut self, level: i64, name: GString, team: i64, soldiers: i64) -> i64 {
        let team = team_of(team);
        let soldiers = soldiers.clamp(0, setup::MAX_SOLDIERS_PER_PLAYER as i64) as u8;
        let level = level.clamp(0, 5) as u8;
        self.with_diag_mut(|d| {
            d.entries
                .push(PlayerEntry::bot(level, name.to_string(), team, soldiers));
            d.entries.len() as i64
        })
    }

    /// `AddSoldierButton`：给第 `index` 行加一个士兵（饱和在 5）。
    #[func]
    fn add_soldier(&mut self, index: i64) -> bool {
        self.with_diag_mut(|d| match d.entries.get_mut(index.max(0) as usize) {
            Some(entry) => entry.add_soldier(),
            None => false,
        })
    }

    /// `RemoveSoldierButton`：给第 `index` 行减一个士兵（饱和在 0）。
    #[func]
    fn remove_soldier(&mut self, index: i64) -> bool {
        self.with_diag_mut(|d| match d.entries.get_mut(index.max(0) as usize) {
            Some(entry) => entry.remove_soldier(),
            None => false,
        })
    }

    /// `ChangeTeamButton`：第 `index` 行换队。
    #[func]
    fn change_team(&mut self, index: i64) -> bool {
        self.with_diag_mut(|d| match d.entries.get_mut(index.max(0) as usize) {
            Some(entry) => {
                entry.change_team();
                true
            }
            None => false,
        })
    }

    /// 现在有几行玩家。
    #[func]
    fn entry_count(&self) -> i64 {
        self.with_diag(|d| d.entries.len() as i64)
    }

    /// 每行 `name:team:soldiers[:botN]`，`|` 分隔。
    #[func]
    fn entries_text(&self) -> GString {
        self.with_diag(|d| {
            let rows: Vec<String> = d
                .entries
                .iter()
                .map(|entry| {
                    let team = match entry.team {
                        Team::One => "1",
                        Team::Two => "2",
                    };
                    match entry.bot_level {
                        Some(level) => format!("{}:{}:{}:bot{}", entry.name, team, entry.soldiers, level),
                        None => format!("{}:{}:{}", entry.name, team, entry.soldiers),
                    }
                })
                .collect();
            GString::from(rows.join("|").as_str())
        })
    }

    /// ` Start `：有对手 → 发 `start_requested` 并返回 `true`；没对手 → **纯静默**，返回 `false`。
    ///
    /// 判据是 [`setup::start_action`]（`can_start` = 两队都有人），原版观测：
    /// 不加 Bot 直接 Start 是**静默无操作**（`docs/16` §2.1.5）。
    #[func]
    fn start(&mut self) -> bool {
        let action = self.with_diag(|d| setup::start_action(&d.entries));
        match action {
            SetupAction::StartMatch => {
                self.emit_start_requested();
                true
            }
            SetupAction::SilentNoOp => false,
            // `start_action` 只会返回上面两种；`Back` 分支留着是为了 match 穷尽。
            SetupAction::Back(_) => false,
        }
    }

    /// 返回键：发 `exit_requested`（去向 [`setup::exit_action`] = `LanLobby`，**推断**）。
    #[func]
    fn exit(&mut self) -> bool {
        self.emit_exit_requested();
        true
    }

    /// `_ready` 被调到几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.with_diag(|d| d.ready_calls)
    }

    /// `on_text_change` 被调到几次。
    #[func]
    fn text_change_count(&self) -> i64 {
        self.with_diag(|d| d.text_change_calls)
    }

    /// `on_visibility_change` 被调到几次。
    #[func]
    fn visibility_change_count(&self) -> i64 {
        self.with_diag(|d| d.visibility_change_calls)
    }

    /// `on_chat_submitted` 被调到几次。
    #[func]
    fn chat_submitted_count(&self) -> i64 {
        self.with_diag(|d| d.chat_submitted_calls)
    }

    /// `force_title_update` 被调到几次。
    #[func]
    fn title_update_count(&self) -> i64 {
        self.with_diag(|d| d.title_update_calls)
    }

    /// `options_changed` 发了几次。
    #[func]
    fn options_changed_count(&self) -> i64 {
        self.with_diag(|d| d.options_changed_calls)
    }
}
