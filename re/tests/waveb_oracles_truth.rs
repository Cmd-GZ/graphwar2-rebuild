//! Integration tests verifying Wave B Unicorn truth fixtures against the recovered
//! implementations in `src/`:
//! - `re/fixtures/entity_drawer_init_truth.jsonl` (`EntityDrawer::init`, `0x4b3ff0`)
//! - `re/fixtures/setup_visibility_truth.jsonl` (`GraphwarSetupControl::on_visibility_change`, `0x4c4ba0`)
//! - `re/fixtures/player_screen_new_truth.jsonl` (`GraphwarPlayerScreenControl::new`, `0x4f8770`)
//! - `re/fixtures/time_probe_drop_truth.jsonl` (`drop_in_place<TimeProbe>`, `0x501d50`)
//! - `re/fixtures/broker_address_truth.jsonl` (`0x4581d0` / `0x437ce0`; private parser and
//!   `BrokerEndpoint::Direct` are also tested across all 15 rows in
//!   `gw2_rebuild::graphwar_server_broker_handler::tests::broker_address_selection_matches_linux_thread`).

use std::cell::RefCell;
use std::collections::{BTreeMap, HashMap};
use std::io::Read;
use std::net::{IpAddr, Ipv4Addr, SocketAddr, TcpListener};
use std::rc::{Rc, Weak};
use std::time::{Duration, Instant};

use gw2_rebuild::_scaffold::player_config_file::PlayerConfigFile;
use gw2_rebuild::_scaffold::re_meta::entity_drawer::EntityChildNode;
use gw2_rebuild::_scaffold::entity_drawer_model::{
    EntityDrawContext, EntityDrawerCore, EntityDrawerHost, EntityProcessContext, NameLabelContent,
    SPRITE_TEXTURE_FILTER,
};
use gw2_rebuild::entity_drawer::{
    Color as EntColor, NameLabelLayout, SpriteTransform, Vec2 as EntVec2, SPRITE_FLIP_V,
};
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_color_manager::{GraphwarColor, GraphwarColorManager};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
use gw2_rebuild::graphwar_life_manager::LifeState;
use gw2_rebuild::graphwar_name_manager::GraphwarNameManager;
use gw2_rebuild::graphwar_nodes::{get_node_by_name_rec, SceneTree};
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig;
use gw2_rebuild::graphwar_player_screen_control::{
    insert_and_observe_row, BlockState, ButtonIconSink, ConfigField, GraphwarPlayerScreenControl,
    PlayerScreenHost, SkinSelection, BUTTON_CHILD, FACE_ITEMS, HAT_ITEMS, SHOP_BUTTON_ENTRY_SCENE,
    SKIN_BACKGROUND_BUTTON, SKIN_ITEMS, VBOXES,
};
use gw2_rebuild::graphwar_server_broker_handler::{
    BROKER_CONNECT_TIMEOUT_SECS, DEFAULT_BROKER_URL,
};
include!("support/setup_screen.rs");
use setup_model::{
    ChatButtonSlot, EntryButtonKind, PlayerGraphicsNames, SetupBoundNodes, SetupButtonCallback,
    SetupButtonTarget, SetupControlCore, SetupControlHost, SetupModeButton, SetupOptions,
    SetupSignalSource, Team, DEFERRED_FORCE_TITLE_UPDATE, READY_SIGNAL_WIRINGS,
};
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_texture_loader::TextureCatalog;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};
use gw2_rebuild::time_probe::{TimeProbe, PRINT_THRESHOLD_SECS};
use serde::Deserialize;
use serde_json::Value;

fn parse_hex_u64(s: &str) -> u64 {
    let hex = s.strip_prefix("0x").expect("hex prefix");
    u64::from_str_radix(hex, 16).expect("valid hex")
}

fn f64_le_hex(v: f64) -> String {
    v.to_le_bytes()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

// ===========================================================================
// 1. EntityDrawer::init (0x4b3ff0) — entity_drawer_init_truth.jsonl
// ===========================================================================

#[derive(Deserialize)]
struct EntityDrawerMapRow {
    offset: String,
    ctrl: String,
    k0: u64,
    k1: u64,
}

#[derive(Deserialize)]
struct EntityDrawerInitRow {
    case: String,
    entry: String,
    visits: usize,
    cold_init_visits: usize,
    cold_seed_calls: usize,
    base: [u64; 3],
    maps: Vec<EntityDrawerMapRow>,
    kernel_dirty: bool,
    tls_after: [u64; 3],
}

#[derive(Default)]
struct RecordingEntityHost {
    next_handle: u64,
    redraws: usize,
    sprites_created: Vec<(u32, EntityChildNode, String, i32, bool)>,
    sprite_updates: Vec<(u64, SpriteTransform, bool)>,
    labels_created: Vec<(u32, NameLabelContent)>,
    label_updates: Vec<(u64, NameLabelLayout, bool)>,
    arcs_drawn: usize,
    polys_drawn: usize,
}

impl EntityDrawerHost for RecordingEntityHost {
    fn queue_redraw(&mut self) {
        self.redraws += 1;
    }

    fn create_sprite(
        &mut self,
        entity_id: u32,
        layer: EntityChildNode,
        texture_path: &str,
        texture_filter: i32,
        flip_v: bool,
    ) -> (u64, u32) {
        self.next_handle += 1;
        self.sprites_created.push((
            entity_id,
            layer,
            texture_path.to_owned(),
            texture_filter,
            flip_v,
        ));
        (self.next_handle, 128)
    }

    fn update_sprite(&mut self, handle: u64, transform: SpriteTransform, visible: bool) {
        self.sprite_updates.push((handle, transform, visible));
    }

    fn set_sprite_visible(&mut self, _handle: u64, _visible: bool) {}

    fn create_name_label(&mut self, entity_id: u32, content: &NameLabelContent) -> (u64, EntVec2) {
        self.next_handle += 1;
        self.labels_created.push((entity_id, content.clone()));
        (self.next_handle, EntVec2::new(64.0, 20.0))
    }

    fn get_name_label_min_size(&self, _handle: u64) -> EntVec2 {
        EntVec2::new(64.0, 20.0)
    }

    fn update_name_label(&mut self, handle: u64, layout: NameLabelLayout, visible: bool) {
        self.label_updates.push((handle, layout, visible));
    }

    fn name_label_visible(&self, _handle: u64) -> bool {
        true
    }

    fn set_name_label_visible(&mut self, _handle: u64, _visible: bool) {}

    fn queue_free_node(&mut self, _handle: u64) {}

    fn draw_set_transform(&mut self, _position: EntVec2, _rotation: f32, _scale: EntVec2) {}

    fn draw_arc(
        &mut self,
        _center: EntVec2,
        _radius: f64,
        _start_angle: f64,
        _end_angle: f64,
        _point_count: u32,
        _color: EntColor,
        _width: f64,
        _antialiased: bool,
    ) {
        self.arcs_drawn += 1;
    }

    fn draw_polygon(&mut self, _points: &[EntVec2], _colors: &[EntColor]) {
        self.polys_drawn += 1;
    }
}

#[test]
fn entity_drawer_init_matches_linux_unicorn_truth() {
    let rows: Vec<EntityDrawerInitRow> =
        include_str!("../fixtures/entity_drawer_init_truth.jsonl")
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
    assert_eq!(rows.len(), 2, "expected warm_tls and cold_tls rows");

    let map_stride = std::mem::size_of::<HashMap<u32, f64>>() as u64;
    assert_eq!(map_stride, 0x30, "HashMap header stride must be 0x30");
    #[cfg(feature = "gdext-bindings")]
    {
        use godot::classes::{RichTextLabel, Sprite2D};
        use godot::prelude::Gd;
        assert_eq!(
            std::mem::size_of::<HashMap<u32, Gd<Sprite2D>>>() as u64,
            0x30
        );
        assert_eq!(
            std::mem::size_of::<HashMap<u32, Gd<RichTextLabel>>>() as u64,
            0x30
        );
        assert!(std::mem::size_of::<gw2_rebuild::entity_drawer::EntityDrawer>() > 0x108);
    }

    for row in &rows {
        assert_eq!(row.entry, "0x4b3ff0", "{}", row.case);
        assert_eq!(row.visits, 1, "{}", row.case);
        assert_eq!(row.cold_init_visits, row.cold_seed_calls, "{}", row.case);
        assert_eq!(row.base.len(), 3);
        assert_eq!(row.maps.len(), 5, "5 HashMaps in EntityDrawer ({})", row.case);
        assert!(row.kernel_dirty, "dirty_flag must be 1 ({})", row.case);

        let offsets: Vec<u64> = row.maps.iter().map(|m| parse_hex_u64(&m.offset)).collect();
        for (i, &off) in offsets.iter().enumerate() {
            assert_eq!(
                off,
                offsets[0] + (i as u64) * map_stride,
                "{} map[{i}] offset",
                row.case
            );
            assert_eq!(row.maps[i].ctrl, "0x19c030", "{} empty ctrl", row.case);
            assert_eq!(row.maps[i].k0, row.maps[0].k0 + i as u64, "{}", row.case);
            assert_eq!(row.maps[i].k1, row.maps[0].k1, "{}", row.case);
        }
        assert_eq!(row.tls_after[0], row.maps[0].k0 + 5, "{}", row.case);
        assert_eq!(row.tls_after[1], row.maps[0].k1, "{}", row.case);
        assert_eq!(row.tls_after[2], 1, "{}", row.case);

        #[cfg(not(feature = "player-build"))]
        {
            use gw2_rebuild::_scaffold::re_meta::entity_drawer::{
                ENTITY_DRAWER_INIT_ADDR, ENTITY_GETTER_NAME_LABEL_MAP_BASE,
                ENTITY_GETTER_NAME_MAP_OFFSETS, READY_FLAG_OFFSET,
            };
            assert_eq!(parse_hex_u64(&row.entry), u64::from(ENTITY_DRAWER_INIT_ADDR));
            assert_eq!(
                offsets[1..4],
                ENTITY_GETTER_NAME_MAP_OFFSETS.map(|r| u64::from(r.1))
            );
            assert_eq!(offsets[4], u64::from(ENTITY_GETTER_NAME_LABEL_MAP_BASE));
            assert_eq!(offsets[4] + map_stride, READY_FLAG_OFFSET as u64);
        }

        // Verify real recovered EntityDrawerCore::new() / Default::default() initial state.
        for mut core in [EntityDrawerCore::new(), EntityDrawerCore::default()] {
            assert_eq!(core.dirty, row.kernel_dirty, "{}", row.case);
            assert_eq!(core.sprite_node_count(), 0, "3 sprite maps start empty");
            assert_eq!(core.name_label_count(), 0, "name_labels map starts empty");
            assert_eq!(core.turn_start_tick(101), None, "closing_ticks starts empty");

            // Confirm initial dirty == true causes first process_live() to create all 3 sprite
            // layers + name label and then clear dirty to false.
            let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
            let pos_mgr = GraphwarPlanePosManager::with_queue(Rc::clone(&queue));
            let mut life = LifeState::default();
            let mut graphics = GraphwarGraphicsManager::default();
            let mut names = GraphwarNameManager::default();
            let mut colors = GraphwarColorManager::default();
            let mut soldiers = SoldierTable::default();
            let mut turns = GraphwarTurnManager::default();
            let mut tick_handler = GraphwarTickHandler::default();
            tick_handler.set_elapsed_time(Duration::ZERO);
            tick_handler.sync_to_now();
            tick_handler.set_tick(42);
            let textures = TextureCatalog::paths();

            soldiers.add_soldier(101, 1);
            names.set_name(1, "InitCheck".into());
            colors.set_color(1, GraphwarColor::new(10, 20, 30));
            graphics.set_skin_graphics(101, "yellow".into());
            graphics.set_face_graphics(101, "regular_eyes".into());
            graphics.set_hat_graphics(101, "soldier_helmet".into());
            pos_mgr.borrow().set_position(101, [-5.0, 2.0, 0.8].into());
            life.set_alive(101, true, None);
            turns.set_turn_mode(TurnMode::SimultaneousTurns);
            turns.set_turn(1, 101);

            let positions = pos_mgr.borrow();
            let pctx = EntityProcessContext {
                size: EntVec2::new(1000.0, 600.0),
                team_overview: 0,
                show_names: true,
                pos_mgr: &positions,
                life: &life,
                graphics: &graphics,
                names: &names,
                colors: &colors,
                soldiers: &soldiers,
                tick_handler: &tick_handler,
                textures: &textures,
            };
            let mut host = RecordingEntityHost::default();
            core.process_live(&pctx, &mut host);
            assert!(!core.dirty, "dirty must clear after first process_live");
            assert_eq!(core.sprite_node_count(), 3);
            assert_eq!(core.name_label_count(), 1);
            assert_eq!(host.sprites_created.len(), 3);
            assert!(host
                .sprites_created
                .iter()
                .all(|s| s.3 == SPRITE_TEXTURE_FILTER && s.4 == SPRITE_FLIP_V));
            assert_eq!(host.labels_created.len(), 1);
            assert_eq!(host.redraws, 1);

            // Second frame with dirty == false must not re-update alive sprites/label.
            let sprite_updates_after_first = host.sprite_updates.len();
            let label_updates_after_first = host.label_updates.len();
            core.process_live(&pctx, &mut host);
            assert_eq!(host.sprite_updates.len(), sprite_updates_after_first);
            assert_eq!(host.label_updates.len(), label_updates_after_first);

            // First draw_live populates closing_ticks from previously empty map.
            let dctx = EntityDrawContext {
                size: EntVec2::new(1000.0, 600.0),
                team_overview: 0,
                pos_mgr: &positions,
                life: &life,
                turns: &turns,
                soldiers: &soldiers,
                colors: &colors,
                local_players: &[1],
                ai_players: &[],
                pending_fire: &[],
                tick_handler: &tick_handler,
            };
            let emitted = core.draw_live(&dctx, &mut host);
            assert_eq!(emitted, 6, "3 arcs + 3 arrows for local human on turn");
            assert!(core.turn_start_tick(101).is_some());
        }
    }
}

// ===========================================================================
// 2. GraphwarSetupControl::on_visibility_change (0x4c4ba0) — setup_visibility_truth.jsonl
// ===========================================================================

#[derive(Deserialize)]
struct SetupVisibilityRow {
    case: String,
    entry: String,
    visits: usize,
    events: Vec<Value>,
}

struct RecordingSetupHost {
    backend: Rc<RefCell<GraphwarBackend>>,
    signals: Vec<(SetupSignalSource, String, String)>,
    deferred_calls: Vec<String>,
    room_name_writes: Vec<String>,
    game_name: String,
}

impl Default for RecordingSetupHost {
    fn default() -> Self {
        Self {
            backend: Rc::default(),
            signals: Vec::new(),
            deferred_calls: Vec::new(),
            room_name_writes: Vec::new(),
            game_name: "Visibility Parity Room".to_owned(),
        }
    }
}

impl SetupControlHost for RecordingSetupHost {
    fn bind_setup_nodes(&mut self) -> SetupBoundNodes {
        SetupBoundNodes::all()
    }
    fn connect_signal(
        &mut self,
        source: SetupSignalSource,
        signal_name: &str,
        handler_name: &str,
    ) -> bool {
        self.signals
            .push((source, signal_name.to_owned(), handler_name.to_owned()));
        true
    }
    fn setup_backend(&self) -> &Rc<RefCell<GraphwarBackend>> {
        &self.backend
    }
    fn bind_setup_button_target(
        &mut self,
        _target: SetupButtonTarget,
        _callback: SetupButtonCallback,
    ) {
    }
    fn bind_chat_button(&mut self, _slot: ChatButtonSlot) {}
    fn subscribe_backend_event(&mut self, _event_name: &'static str) {}
    fn call_deferred(&mut self, method_name: &str) {
        self.deferred_calls.push(method_name.to_owned());
    }
    fn clear_chat_line_edit(&mut self) {}
    fn has_game_client(&self) -> bool {
        true
    }
    fn has_local_server(&self) -> bool {
        true
    }
    fn is_visible_in_tree(&self) -> bool {
        true
    }
    fn control_size_x(&self) -> f32 {
        1280.0
    }
    fn all_players(&self) -> Vec<(u32, u32)> {
        Vec::new()
    }
    fn local_player_ids(&self) -> Vec<u32> {
        Vec::new()
    }
    fn player_team(&self, _player_id: u32) -> Option<Team> {
        None
    }
    fn player_soldier_count(&self, _player_id: u32) -> usize {
        0
    }
    fn player_name(&self, _player_id: u32) -> Option<String> {
        None
    }
    fn player_rank(&self, _player_id: u32) -> Option<u32> {
        None
    }
    fn rank_texture_path(&self, _rank: u32) -> Option<String> {
        None
    }
    fn player_graphics(&self, _player_id: u32) -> PlayerGraphicsNames {
        PlayerGraphicsNames::default()
    }
    fn skin_texture_path(&self, _name: &str) -> Option<String> {
        None
    }
    fn face_texture_path(&self, _name: &str) -> Option<String> {
        None
    }
    fn hat_texture_path(&self, _name: &str) -> Option<String> {
        None
    }
    fn player_color_rgb(&self, _player_id: u32) -> Option<[u8; 3]> {
        None
    }
    fn current_modes(&self) -> SetupOptions {
        SetupOptions::room_default()
    }
    fn game_name(&self) -> String {
        self.game_name.clone()
    }
    fn is_game_locked(&self) -> bool {
        false
    }
    fn connection_socket_addr(&self) -> Option<SocketAddr> {
        None
    }
    fn instantiate_entry(&mut self, _team: Team, _scene_path: &str, _player_id: u32) {}
    fn retain_entries(&mut self, _team: Team, _keep: impl FnMut(u32) -> bool) {}
    fn has_entry(&self, _team: Team, _player_id: u32) -> bool {
        false
    }
    fn entry_soldier_slot_count(&self, _team: Team, _player_id: u32) -> usize {
        0
    }
    fn bind_entry_button(
        &mut self,
        _team: Team,
        _player_id: u32,
        _kind: EntryButtonKind,
        _callback: SetupButtonCallback,
    ) {
    }
    fn set_entry_soldier_slot(
        &mut self,
        _team: Team,
        _player_id: u32,
        _slot_index: usize,
        _visible: bool,
        _skin_tex: Option<&str>,
        _face_tex: Option<&str>,
        _hat_tex: Option<&str>,
    ) {
    }
    fn set_entry_player_name(&mut self, _team: Team, _player_id: u32, _name: &str) {}
    fn set_entry_rank_texture(&mut self, _team: Team, _player_id: u32, _texture_path: &str) {}
    fn set_player_list_buttons_disabled(&mut self, _disabled: bool) {}
    fn set_mode_button_icon(&mut self, _button: SetupModeButton, _icon_path: &str) {}
    fn set_room_name_editable(&mut self, _editable: bool) {}
    fn set_room_name_text(&mut self, text: &str) {
        self.room_name_writes.push(text.to_owned());
    }
    fn set_lock_button_icon(&mut self, _icon_path: &str) {}
    fn set_chat_button_icon(&mut self, _slot: ChatButtonSlot, _icon_path: &str) {}
    fn set_play_chat_button_disabled(&mut self, _disabled: bool) {}
    fn is_chat_pop_up_visible(&self) -> bool {
        false
    }
    fn set_chat_pop_up_visible(&mut self, _visible: bool) {}
    fn chat_box_clear(&mut self) {}
    fn chat_box_push_font_size(&mut self, _size: i32) {}
    fn chat_box_push_outline_size(&mut self, _size: i32) {}
    fn chat_box_push_outline_color(&mut self, _rgba: [f32; 4]) {}
    fn chat_box_push_color(&mut self, _rgba: [f32; 4]) {}
    fn chat_box_append_text(&mut self, _text: &str) {}
    fn chat_box_pop(&mut self) {}
    fn has_game_ip_label(&self) -> bool {
        false
    }
    fn set_game_ip_label_text(&mut self, _text: &str) {}
    fn read_local_ip_config(&self, _path: &str) -> Option<String> {
        None
    }
    fn write_local_ip_config(&mut self, _path: &str, _contents: &str) {}
    fn probe_local_ip(&self) -> Result<IpAddr, String> {
        Ok(IpAddr::V4(Ipv4Addr::LOCALHOST))
    }
}

#[test]
fn setup_visibility_change_matches_linux_unicorn_truth() {
    let rows: Vec<SetupVisibilityRow> =
        include_str!("../fixtures/setup_visibility_truth.jsonl")
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
    assert_eq!(rows.len(), 2, "expected primary and alternate rows");

    assert!(READY_SIGNAL_WIRINGS.contains(&(
        SetupSignalSource::SelfNode,
        "visibility_changed",
        "on_visibility_change",
    )));

    #[cfg(feature = "gdext-bindings")]
    {
        assert!(
            std::mem::size_of::<gw2_rebuild::graphwar_setup_control::GraphwarSetupControl>() > 0
        );
    }

    for row in &rows {
        assert_eq!(row.entry, "0x4c4ba0", "{}", row.case);
        assert_eq!(row.visits, 1, "{}", row.case);
        let tags: Vec<&str> = row
            .events
            .iter()
            .map(|ev| ev[0].as_str().unwrap())
            .collect();
        assert_eq!(
            tags,
            ["base_mut", "upcast_ref", "call_deferred", "variant_drop", "guard_drop"],
            "{}",
            row.case
        );
        assert_eq!(row.events[0][1], Value::Bool(true), "{}", row.case);
        assert_eq!(row.events[1][1], Value::String("upcast_ref".into()), "{}", row.case);
        let obj_pair = &row.events[0][2];
        assert_eq!(&row.events[1][2], obj_pair, "{}", row.case);
        assert_eq!(&row.events[2][3], obj_pair, "{}", row.case);
        assert_eq!(row.events[3][1], Value::Bool(true), "{}", row.case);
        assert_eq!(row.events[4][1], Value::Bool(true), "{}", row.case);

        let deferred_method = row.events[2][1].as_str().unwrap();
        let deferred_argc = row.events[2][2].as_u64().unwrap();
        assert_eq!(deferred_method, DEFERRED_FORCE_TITLE_UPDATE, "{}", row.case);
        assert_eq!(deferred_argc, 0, "{}", row.case);

        let mut host = RecordingSetupHost::default();
        let mut ctrl = SetupControlCore::new();

        let connected = ctrl.ready(&mut host);
        assert_eq!(connected, [true, true, true], "{}", row.case);
        assert!(host.signals.contains(&(
            SetupSignalSource::SelfNode,
            "visibility_changed".to_owned(),
            "on_visibility_change".to_owned(),
        )));

        let state_before = ctrl.clone();
        ctrl.on_visibility_change(&mut host);
        assert_eq!(host.deferred_calls, vec![deferred_method.to_owned()], "{}", row.case);
        assert!(
            host.room_name_writes.is_empty(),
            "on_visibility_change must defer rather than synchronously set room name ({})",
            row.case
        );
        assert_eq!(ctrl, state_before, "on_visibility_change must not mutate core state");

        // Dispatching the deferred method name performs the title update.
        assert_eq!(host.deferred_calls[0], "force_title_update");
        ctrl.force_title_update(&mut host);
        assert_eq!(host.room_name_writes, vec![host.game_name.clone()], "{}", row.case);

        #[cfg(not(feature = "gdext-bindings"))]
        {
            let mut alias_host = RecordingSetupHost::default();
            let mut alias_ctrl = gw2_rebuild::graphwar_setup_control::GraphwarSetupControl::new();
            alias_ctrl.on_visibility_change(&mut alias_host);
            assert_eq!(
                alias_host.deferred_calls,
                vec![deferred_method.to_owned()],
                "non-gdext GraphwarSetupControl alias ({})",
                row.case
            );
        }
    }
}

// ===========================================================================
// 3. GraphwarPlayerScreenControl::new (0x4f8770) — player_screen_new_truth.jsonl
// ===========================================================================

#[derive(Deserialize)]
struct PlayerScreenNewRow {
    case: String,
    entry: String,
    visits: usize,
    unlock_visits: usize,
    alloc_size: usize,
    alloc_align: usize,
    borrow_during_unlock: [i64; 3],
    rc_after: [i64; 3],
    config_matches: bool,
    weak_self_matches: bool,
    node: [u64; 2],
    clones: usize,
    lookups: Vec<String>,
    visible_calls: Vec<(String, bool)>,
}

type PlayerHandler = Box<dyn for<'a> FnMut((&'a mut RecordingPlayerHost, &'a str))>;

#[derive(Default)]
struct RecordingPlayerHost {
    ctrl_observer: Option<Weak<RefCell<GraphwarPlayerScreenControl>>>,
    writes: Vec<String>,
    lookups: Vec<String>,
    visible_calls: Vec<(String, bool)>,
    borrow_snapshots_during_unlock: Vec<[i64; 3]>,
    children: BTreeMap<usize, Vec<usize>>,
    names: BTreeMap<usize, (&'static str, bool)>,
    rows: [Vec<Vec<usize>>; 3],
    raw: usize,
    scenes: usize,
    handlers: BTreeMap<String, PlayerHandler>,
}

impl RecordingPlayerHost {
    fn observing(ctrl: &Rc<RefCell<GraphwarPlayerScreenControl>>) -> Self {
        Self {
            ctrl_observer: Some(Rc::downgrade(ctrl)),
            ..Self::default()
        }
    }
}

struct PlayerBranch<'a>(&'a RecordingPlayerHost, usize);

impl SceneTree for PlayerBranch<'_> {
    fn child_count(&self) -> usize {
        self.0.children.get(&self.1).map_or(0, Vec::len)
    }
    fn child(&self, i: usize) -> Self {
        Self(self.0, self.0.children[&self.1][i])
    }
    fn node_name(&self) -> String {
        self.0.names[&self.1].0.to_owned()
    }
}

impl PlayerConfigFile for RecordingPlayerHost {
    fn open_write(&mut self, path: &str) -> bool {
        assert_eq!(path, "user://player.config");
        true
    }
    fn store_string(&mut self, text: &str) {
        self.writes.push(text.to_owned());
    }
    fn close(&mut self) {}
}

impl ButtonIconSink for RecordingPlayerHost {
    type VBox = usize;
    type Node = usize;
    type Children = Vec<usize>;
    type Button = usize;
    type Texture = String;

    fn rows(&self, parent: &usize) -> Vec<usize> {
        self.children(parent)
    }
    fn children(&self, node: &usize) -> Vec<usize> {
        self.children.get(node).cloned().unwrap_or_default()
    }
    fn node_by_name_rec(&self, node: usize, name: &str) -> Option<usize> {
        get_node_by_name_rec(&PlayerBranch(self, node), name, |n| {
            self.names[&n.1].1.then_some(n.1)
        })
    }
    fn set_button_icon(&mut self, _button: usize, _tex: &String) {}
}

impl SkinSelection for RecordingPlayerHost {
    fn refresh(&mut self, target: &mut GraphwarPlayerScreenControl, value: &str) {
        target.update_buttons_background(self, value);
    }
}

impl PlayerScreenHost for RecordingPlayerHost {
    type Input<'a> = (&'a mut RecordingPlayerHost, &'a str);
    type Scene = ();
    type Entry = usize;

    const SKIN_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
        |target, (host, name)| target.select_skin(host, name);
    const FACE_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
        |target, (host, name)| target.select_face(host, name);
    const HAT_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
        |target, (host, name)| target.select_hat(host, name);

    fn set_block_visible(&mut self, _: &GraphwarPlayerScreenControl, block: &str, visible: bool) -> Option<()> {
        if let Some(observer) = &self.ctrl_observer {
            let strong = observer.strong_count() as i64;
            // Subtract this host's own observer Weak, then add the implicit +1 held while strong > 0.
            let weak_without_observer = observer.weak_count() - 1;
            let raw_weak = (weak_without_observer + usize::from(strong > 0)) as i64;
            let upgraded = observer.upgrade().expect("controller live during unlock");
            let borrow = if upgraded.try_borrow().is_err() { -1 } else { 0 };
            drop(upgraded);
            self.borrow_snapshots_during_unlock
                .push([strong, raw_weak, borrow]);
        }
        self.lookups.push(block.to_owned());
        self.visible_calls.push((block.to_owned(), visible));
        Some(())
    }

    fn vbox(&self, _: &GraphwarPlayerScreenControl, name: &str) -> Option<usize> {
        VBOXES.iter().position(|v| v.node == name).map(|j| 21 + j)
    }

    fn texture(&self, kind: ConfigField, name: &str) -> Option<String> {
        let items = match kind {
            ConfigField::Skin => SKIN_ITEMS,
            ConfigField::Face => FACE_ITEMS,
            ConfigField::Hat => HAT_ITEMS,
        };
        items.contains(&name).then(|| name.to_owned())
    }

    fn new_button(&mut self) -> usize {
        self.raw += 1;
        100 + self.raw
    }
    fn button_entry(button: usize) -> usize {
        button
    }
    fn entry_node(entry: &usize) -> usize {
        *entry
    }

    fn instantiate(&mut self, scene: &str) -> (usize, Self::Scene) {
        assert_eq!(scene, SHOP_BUTTON_ENTRY_SCENE);
        self.scenes += 1;
        let id = 1000 + self.scenes * 3;
        self.children.insert(id, vec![id + 1, id + 2]);
        self.names.insert(id + 1, (SKIN_BACKGROUND_BUTTON, true));
        self.names.insert(id + 2, (BUTTON_CHILD, true));
        (id, ())
    }

    fn configure(&mut self, _: &mut usize, _: &String, _: &str) {}

    fn connect(
        &mut self,
        _: &mut usize,
        item: &str,
        handler: impl for<'a> FnMut(Self::Input<'a>) + 'static,
    ) {
        self.handlers.insert(item.to_owned(), Box::new(handler));
    }

    fn insert(&mut self, vbox: usize, entry: usize) {
        let rows = &mut self.rows[vbox - 21];
        let i = insert_and_observe_row(rows, entry);
        let row = 2000 + vbox * 32 + i;
        if rows[i].len() == 1 {
            self.children.entry(vbox).or_default().push(row);
        }
        self.children.entry(row).or_default().push(entry);
    }
}

#[test]
fn player_screen_new_and_unlock_match_linux_unicorn_truth() {
    let rows: Vec<PlayerScreenNewRow> =
        include_str!("../fixtures/player_screen_new_truth.jsonl")
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
    assert_eq!(rows.len(), 2, "expected bound_node and null_node rows");

    for row in &rows {
        assert_eq!(row.entry, "0x4f8770", "{}", row.case);
        assert_eq!(row.visits, 1, "{}", row.case);
        assert_eq!(row.unlock_visits, 1, "{}", row.case);
        assert_eq!(row.alloc_size, 56, "{}", row.case);
        assert_eq!(
            std::mem::align_of::<GraphwarPlayerScreenControl>(),
            row.alloc_align,
            "{}",
            row.case
        );
        assert_eq!(
            std::mem::align_of::<RefCell<GraphwarPlayerScreenControl>>(),
            row.alloc_align,
            "{}",
            row.case
        );
        assert_eq!(
            row.clones,
            if row.node == [0, 0] { 0 } else { 2 },
            "{}",
            row.case
        );

        let config = Rc::new(RefCell::new(GraphwarPlayerConfig::default()));
        // The offline host replays the desktop unlock step explicitly below.
        let ctrl = GraphwarPlayerScreenControl::without_node(Rc::clone(&config));

        // Initial Rc/RefCell counts and config pointer identity match rc_after / config_matches.
        assert_eq!(
            Rc::ptr_eq(&ctrl.borrow().config, &config),
            row.config_matches,
            "{}",
            row.case
        );
        assert_eq!(Rc::strong_count(&ctrl) as i64, row.rc_after[0], "{}", row.case);
        assert_eq!(
            (Rc::weak_count(&ctrl) + 1) as i64,
            row.rc_after[1],
            "raw RcBox.weak = 1 implicit + 1 weak_self ({})",
            row.case
        );
        assert!(ctrl.try_borrow_mut().is_ok(), "rc_after borrow == 0 ({})", row.case);
        assert_eq!(row.rc_after[2], 0, "{}", row.case);

        // Execute unlock(&mut host) under mutable RefCell borrow (matching Linux 0x4f8770 -> 0x4f8990).
        let mut host = RecordingPlayerHost::observing(&ctrl);
        ctrl.borrow_mut().unlock(&mut host);
        host.ctrl_observer = None;

        assert_eq!(host.lookups, row.lookups, "{}", row.case);
        assert_eq!(host.visible_calls, row.visible_calls, "{}", row.case);
        assert_eq!(
            BlockState::Unlocked.blocks().map(|(n, v)| (n.to_owned(), v)).to_vec(),
            row.visible_calls,
            "{}",
            row.case
        );
        assert_eq!(host.borrow_snapshots_during_unlock.len(), row.visible_calls.len());
        for snap in &host.borrow_snapshots_during_unlock {
            assert_eq!(*snap, row.borrow_during_unlock, "{}", row.case);
        }

        // Borrow released after unlock; Rc counts remain [1, 2, 0].
        assert_eq!(Rc::strong_count(&ctrl) as i64, row.rc_after[0], "{}", row.case);
        assert_eq!((Rc::weak_count(&ctrl) + 1) as i64, row.rc_after[1], "{}", row.case);
        assert!(ctrl.try_borrow_mut().is_ok(), "{}", row.case);

        // Confirm weak_self upgrades to the exact same controller instance via load_items callback.
        assert!(row.weak_self_matches);
        ctrl.borrow_mut().load_items(&mut host);
        let mut blue_cb = host.handlers.remove("blue").expect("blue skin callback");
        blue_cb((&mut host, "blue"));
        assert_eq!(config.borrow().saved_skin, "blue", "{}", row.case);
    }
}

// ===========================================================================
// 4. drop_in_place<TimeProbe> (0x501d50) — time_probe_drop_truth.jsonl
// ===========================================================================

#[derive(Deserialize)]
struct TimeProbeDropRow {
    case: String,
    entry: String,
    label: String,
    secs: u64,
    nanos: u32,
    always_print: bool,
    printed: bool,
    output: Option<String>,
    dt_bits: Option<String>,
    deallocated: bool,
}

#[test]
fn time_probe_drop_matches_linux_unicorn_truth() {
    let rows: Vec<TimeProbeDropRow> =
        include_str!("../fixtures/time_probe_drop_truth.jsonl")
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
    assert_eq!(rows.len(), 8, "all 8 TimeProbe::drop cases must be checked");

    // Threshold constant in .rodata (0x19fdc0): 0.005_f64 = 7b14ae47e17a743f.
    assert_eq!(f64_le_hex(PRINT_THRESHOLD_SECS), "7b14ae47e17a743f");

    for row in &rows {
        assert_eq!(row.entry, "0x501d50", "{}", row.case);

        let probe = TimeProbe::new(row.label.as_str(), row.always_print);
        assert_eq!(probe.name, row.label, "{}", row.case);
        assert_eq!(probe.always_print, row.always_print, "{}", row.case);
        assert_eq!(
            probe.name.capacity() > 0,
            row.deallocated,
            "String buffer dealloc skip when cap == 0 ({})",
            row.case
        );

        let dt = Duration::new(row.secs, row.nanos).as_secs_f64();
        assert_eq!(
            probe.should_print(dt),
            row.printed,
            "should_print mismatch for {} (dt={dt})",
            row.case
        );

        if row.printed {
            assert_eq!(
                Some(f64_le_hex(dt)),
                row.dt_bits,
                "f64 bit pattern mismatch for {}",
                row.case
            );
            let formatted = format!("{}\n", probe.format_report(dt));
            assert_eq!(
                Some(formatted),
                row.output,
                "formatted output mismatch for {}",
                row.case
            );
        } else {
            assert_eq!(row.dt_bits, None, "{}", row.case);
            assert_eq!(row.output, None, "{}", row.case);
        }
        // Prevent always_print probe drop from emitting noise into test output;
        // real Drop stdout behavior is verified explicitly in the child-process test below.
        std::mem::forget(probe);
    }
}

#[test]
fn time_probe_real_drop_emits_expected_stdout_and_stays_silent_below_threshold() {
    const CHILD_ENV: &str = "GW2_TIME_PROBE_DROP_CHILD";
    if std::env::var_os(CHILD_ENV).is_none() {
        let out = std::process::Command::new(std::env::current_exe().unwrap())
            .args([
                "--exact",
                "time_probe_real_drop_emits_expected_stdout_and_stays_silent_below_threshold",
                "--nocapture",
            ])
            .env(CHILD_ENV, "1")
            .output()
            .unwrap();
        assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
        let stdout = String::from_utf8_lossy(&out.stdout);
        let probe_lines: Vec<&str> = stdout
            .lines()
            .filter(|l| l.contains(": dt:"))
            .collect();
        assert_eq!(
            probe_lines.len(),
            2,
            "expected exactly 2 printed probe lines (always_print + >0.005s), got: {probe_lines:?}"
        );
        assert!(
            probe_lines[0].starts_with("src/graphwar_function_input.rs:519: dt:"),
            "unexpected line 0: {}",
            probe_lines[0]
        );
        let dt0: f64 = probe_lines[0]
            .strip_prefix("src/graphwar_function_input.rs:519: dt:")
            .unwrap()
            .parse()
            .unwrap();
        assert!(dt0 >= 0.0);

        assert!(
            probe_lines[1].starts_with("physics: dt:"),
            "unexpected line 1: {}",
            probe_lines[1]
        );
        let dt1: f64 = probe_lines[1]
            .strip_prefix("physics: dt:")
            .unwrap()
            .parse()
            .unwrap();
        assert!(dt1 >= 0.25, "shifted probe must report >= 0.25s, got {dt1}");
        return;
    }

    // 1. Silent probe: always_print = false, immediate drop (dt << 0.005s).
    {
        let _silent = TimeProbe::new("silent_sub_threshold", false);
    }
    // 2. Unconditional print probe: always_print = true.
    {
        let _always = TimeProbe::new("src/graphwar_function_input.rs:519", true);
    }
    // 3. Above-threshold probe: shift start_time back by 250ms and drop.
    {
        let mut slow = TimeProbe::new("physics", false);
        if let Some(earlier) = slow.start_time.checked_sub(Duration::from_millis(250)) {
            slow.start_time = earlier;
        } else {
            std::thread::sleep(Duration::from_millis(260));
        }
        drop(slow);
    }
}

// ===========================================================================
// 5. Broker address truth (0x4581d0 / 0x437ce0) — broker_address_truth.jsonl
//    (Full 15-row private parser + BrokerEndpoint::Direct parity also runs in
//    `gw2_rebuild::graphwar_server_broker_handler::tests::broker_address_selection_matches_linux_thread`.)
// ===========================================================================

#[test]
fn broker_address_truth_matches_public_contract_and_direct_override() {
    let rows: Vec<Value> = include_str!("../fixtures/broker_address_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    assert_eq!(rows.len(), 15, "all 15 broker_address_truth rows");

    let mut override_rows = 0usize;
    let mut connected_rows = 0usize;
    let mut url_rows = 0usize;
    for row in &rows {
        let calls: Vec<&str> = row["calls"]
            .as_array()
            .unwrap()
            .iter()
            .map(|c| c.as_str().unwrap())
            .collect();
        if let Some(direct) = row.get("override").and_then(Value::as_str) {
            override_rows += 1;
            assert_eq!(calls, ["connect"]);
            assert_eq!(row["target"].as_str(), Some(direct));
            assert_eq!(row["seconds"].as_u64(), Some(BROKER_CONNECT_TIMEOUT_SECS));
            assert_eq!(row["nanos"].as_u64(), Some(0));
            connected_rows += 1;
        } else {
            url_rows += 1;
            assert_eq!(row["url"].as_str(), Some(DEFAULT_BROKER_URL));
            if row.get("target").and_then(Value::as_str).is_some() {
                connected_rows += 1;
                assert_eq!(calls.last(), Some(&"connect"));
                assert_eq!(row["seconds"].as_u64(), Some(BROKER_CONNECT_TIMEOUT_SECS));
                assert_eq!(row["nanos"].as_u64(), Some(0));
            } else {
                assert!(!calls.contains(&"connect"));
            }
        }
    }
    assert_eq!(override_rows, 1);
    assert_eq!(url_rows, 14);
    assert_eq!(connected_rows, 6);

    // Exercise real GraphwarBackend::start_server_broker_handler_live direct override path.
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    listener.set_nonblocking(true).unwrap();
    let addr = listener.local_addr().unwrap();
    let mut backend = GraphwarBackend::default();
    assert!(backend.start_server_broker_handler_live(Some(addr)));
    let deadline = Instant::now() + Duration::from_secs(3);
    while !backend.is_live_broker_connected() {
        assert!(Instant::now() < deadline, "{:?}", backend.live_broker_error());
        std::thread::sleep(Duration::from_millis(5));
    }
    let (mut stream, _) = listener.accept().unwrap();
    stream.set_nonblocking(false).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    let mut hdr = [0u8; 2];
    stream.read_exact(&mut hdr).unwrap();
    let mut payload = vec![0u8; usize::from(u16::from_be_bytes(hdr))];
    stream.read_exact(&mut payload).unwrap();
    let expected = format!(
        r#"{{"VersionInfo":{{"version":"2.0.60","system":"{}"}}}}"#,
        std::env::consts::OS
    );
    assert_eq!(payload, expected.as_bytes());
    assert!(backend.live_broker_running());
    backend.stop_server_broker_handler();
    assert!(!backend.live_broker_running());
}
