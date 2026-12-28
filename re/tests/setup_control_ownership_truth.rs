//! Direct-ownership layout and runtime edge-case truth tests for `GraphwarSetupControl`.
//!
//! Verifies:
//! 1. Direct ownership structure on `GraphwarSetupControl` (all 26 original fields matching
//!    Linux `0x4cf440` / `0x4cf670` / `0x4d3180` and arm64 `0x395bc4` `drop_in_place`, zero
//!    `player-build`-gated fields, zero artificial padding, `default == player-build` size).
//! 2. All four Setup screen runtime edge cases driven frame-by-frame through a real
//!    `GraphwarBackend` + `GraphwarGameClient` event pipeline:
//!    a) Human player arriving before `NameInfo` (missing name -> later `NameInfo`),
//!    b) Bot player entry creation, icons, rank fallback, and row button controls,
//!    c) Late-arriving `TeamInfo` and Team 1 <-> Team 2 re-parenting without orphans/duplicates,
//!    d) Row pruning after removal and reuse across a hidden session boundary.

use std::cell::RefCell;
use std::collections::HashMap;
use std::mem::{align_of, size_of};
use std::net::{IpAddr, Ipv4Addr, SocketAddr};
use std::rc::Rc;

use gw2_rebuild::graphwar_event::Event;
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_color_manager::{GraphwarColor, GraphwarColorManager};
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_state_manager::{GraphwarGameState, GraphwarGameStateManager};
use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
use gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use gw2_rebuild::graphwar_mode_manager::GraphwarModeManager;
use gw2_rebuild::graphwar_name_manager::GraphwarNameManager;
use gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_rank_manager::GraphwarRankManager;
include!("support/setup_screen.rs");
use setup_model::{
    ChatButtonSlot, ChatIconState, ChatMessageEntry, EntryButtonKind, PlayerGraphicsNames,
    SetupBoundNodes, SetupButtonCallback, SetupButtonTarget, SetupControlCore, SetupControlHost,
    SetupModeButton, SetupOptions, SetupSignalSource, Team, EMPTY_RANK_FALLBACK_ICON_PATH,
    GAME_STATE_SETUP_BYTE, TEAM1_ENTRY_SCENE_PATH, TEAM2_ENTRY_SCENE_PATH,
};
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager;

/// Original release `GraphwarSetupControl` size from Linux `0x411bd4` and arm64 `0x38c9bc`
/// (`GdCell` allocation `0x230` minus `0x30` header = `0x200` = 512 B).
#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
const ORIG_SETUP_CONTROL_SIZE: usize = 0x200;

/// Exact original 26 fields in verified declaration order (arm64 `0x395bc4` `drop_in_place` +
/// Linux `0x4cf440` `init` + `0x4cf670` `ready` + `0x4d3180` `process`).
const EXPECTED_SETUP_FIELDS: [(&str, &str); 26] = [
    ("base", "Base<Control>"),
    ("team1_entry_scene", "Gd<PackedScene>"),
    ("team2_entry_scene", "Gd<PackedScene>"),
    ("team1_entries", "HashMap<u32, Gd<Control>>"),
    ("team2_entries", "HashMap<u32, Gd<Control>>"),
    ("room_name_line_edit", "Option<Gd<LineEdit>>"),
    ("axis_mode_button", "Option<Gd<GraphwarButton>>"),
    ("function_mode_button", "Option<Gd<GraphwarButton>>"),
    ("turn_mode_button", "Option<Gd<GraphwarButton>>"),
    ("turn_time_button", "Option<Gd<GraphwarButton>>"),
    ("lock_button", "Option<Gd<GraphwarButton>>"),
    ("chat_button_setup", "Option<Gd<GraphwarButton>>"),
    ("chat_button_play", "Option<Gd<GraphwarButton>>"),
    ("chat_pop_up", "Option<Gd<Control>>"),
    ("chat_box", "Option<Gd<RichTextLabel>>"),
    ("chat_line_edit", "Option<Gd<LineEdit>>"),
    ("chat_messages", "Vec<ChatMessageEntry>"),
    ("prev_axis_mode", "AxisMode"),
    ("prev_function_mode", "FunctionMode"),
    ("prev_turn_mode", "TurnMode"),
    ("prev_time_mode", "TimeMode"),
    ("prev_locked", "bool"),
    ("chat_dirty", "bool"),
    ("ip_dirty", "bool"),
    ("prev_is_leader_local", "Option<bool>"),
    ("chat_icon_state", "ChatIconState"),
];

fn extract_struct_body<'a>(src: &'a str, struct_name: &str) -> &'a str {
    let needle = format!("pub struct {struct_name} {{");
    let start = src
        .find(&needle)
        .unwrap_or_else(|| panic!("missing `{needle}` in source"));
    let after_open = start + needle.len();
    let mut depth = 1usize;
    for (rel, ch) in src[after_open..].char_indices() {
        match ch {
            '{' => depth += 1,
            '}' => {
                depth -= 1;
                if depth == 0 {
                    return &src[after_open..after_open + rel];
                }
            }
            _ => {}
        }
    }
    panic!("unclosed struct body for `{struct_name}`");
}

fn parse_struct_fields(body: &str) -> Vec<(String, String, Option<String>)> {
    let mut fields = Vec::new();
    let mut pending_cfg: Option<String> = None;
    for raw in body.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with("//") {
            continue;
        }
        if line.starts_with("#[cfg(") {
            pending_cfg = Some(line.to_owned());
            continue;
        }
        if line.starts_with('#') {
            continue;
        }
        if let Some((lhs, rhs)) = line.split_once(':') {
            let name = lhs
                .trim()
                .rsplit_once(' ')
                .map(|(_, ident)| ident)
                .unwrap_or(lhs.trim())
                .to_owned();
            let ty = rhs.trim().trim_end_matches(',').trim().to_owned();
            fields.push((name, ty, pending_cfg.take()));
        }
    }
    fields
}

#[test]
fn setup_control_direct_ownership_fields_match_original_layout_and_have_no_live_host_split() {
    let src = include_str!("../../src/graphwar_setup_control.rs");
    let body = extract_struct_body(src, "GraphwarSetupControl");

    assert!(
        !body.contains("player-build"),
        "GraphwarSetupControl must have zero player-build-gated struct fields"
    );
    assert!(
        !src.contains("LiveSetupControl"),
        "legacy LiveSetupControl shim must be removed from src/graphwar_setup_control.rs after Root cutover"
    );
    assert!(
        !body.contains("live_host") && !body.contains("LiveSetupControl"),
        "GraphwarSetupControl must own scene handles directly instead of delegating via live_host"
    );
    assert!(
        !body.contains("SetupControlCore"),
        "GraphwarSetupControl must flatten state fields directly instead of wrapping SetupControlCore"
    );

    let parsed = parse_struct_fields(body);
    let expected: Vec<(String, String, Option<String>)> = EXPECTED_SETUP_FIELDS
        .iter()
        .map(|&(name, ty)| (name.to_owned(), ty.to_owned(), None))
        .collect();
    assert_eq!(
        parsed, expected,
        "GraphwarSetupControl declared fields must match exact original 26-field layout"
    );

    // Original chat entry stride verified from arm64 drop_in_place (`0x395d74 add x21, x21, #0x38`).
    assert_eq!(size_of::<ChatMessageEntry>(), 56);
    assert_eq!(align_of::<ChatMessageEntry>(), 8);
}

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
#[test]
fn setup_control_size_is_build_invariant_and_matches_original_512_bytes_in_release() {
    use godot::classes::{Control, LineEdit, Node, PackedScene, RichTextLabel};
    use godot::obj::{Base, Gd};
    use gw2_rebuild::graphwar_button::GraphwarButton;
    use gw2_rebuild::graphwar_setup_control::GraphwarSetupControl;

    let extra = size_of::<Gd<Node>>() - 16;
    if !cfg!(debug_assertions) {
        assert_eq!(extra, 0);
    }

    // Account for every single byte across the 26 original fields (zero artificial padding):
    // - 1 Base<Control> (24 + extra)
    // - 2 Gd<PackedScene> (2 * (16 + extra))
    // - 2 HashMap<u32, Gd<Control>> (2 * 48 = 96)
    // - 4 Option<Gd<EngineClass>> (room_name, chat_pop_up, chat_box, chat_line_edit: 4 * (24 + extra))
    // - 7 Option<Gd<GraphwarButton>> (UserClass: 7 * (32 + extra))
    // - 1 Vec<ChatMessageEntry> (24)
    // - 9 single-byte mode/flag/icon fields (9 B + 7 B trailing struct alignment = 16)
    assert_eq!(size_of::<Base<Control>>(), 24 + extra);
    assert_eq!(size_of::<Gd<PackedScene>>(), 16 + extra);
    assert_eq!(size_of::<HashMap<u32, Gd<Control>>>(), 48);
    assert_eq!(size_of::<Option<Gd<LineEdit>>>(), 24 + extra);
    assert_eq!(size_of::<Option<Gd<Control>>>(), 24 + extra);
    assert_eq!(size_of::<Option<Gd<RichTextLabel>>>(), 24 + extra);
    assert_eq!(size_of::<Option<Gd<GraphwarButton>>>(), 32 + extra);
    assert_eq!(size_of::<Vec<ChatMessageEntry>>(), 24);

    let actual = size_of::<GraphwarSetupControl>();
    let expected = ORIG_SETUP_CONTROL_SIZE + 14 * extra;
    let delta_vs_orig = actual as isize - ORIG_SETUP_CONTROL_SIZE as isize;
    assert_eq!(
        actual,
        expected,
        "GraphwarSetupControl size mismatch (extra={extra}, player_build={}, actual={actual}, delta={delta_vs_orig})",
        cfg!(feature = "player-build"),
    );
    assert_eq!(align_of::<GraphwarSetupControl>(), 8);
    if extra == 0 {
        assert_eq!(actual, 512, "release size must match original 512 B (0x200) exactly");
        assert_eq!(delta_vs_orig, 0);
    } else {
        assert_eq!(actual, 624, "debug size must be 512 + 14 * 8 = 624 B");
        assert_eq!(delta_vs_orig, 112);
    }
}

// ---------------------------------------------------------------------------
// Real GraphwarBackend + GraphwarGameClient frame-by-frame scene-tree harness
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Default, PartialEq, Eq)]
struct SlotView {
    icon_visible: bool,
    empty_visible: bool,
    skin_tex: Option<String>,
    face_tex: Option<String>,
    hat_tex: Option<String>,
}

struct RowNode {
    instance_id: u64,
    scene_path: String,
    parent_team: Team,
    label_text: String,
    label_set_calls: usize,
    rank_texture: Option<String>,
    slots: [SlotView; 5],
    buttons: HashMap<EntryButtonKind, SetupButtonCallback>,
}

impl RowNode {
    fn new(instance_id: u64, team: Team, scene_path: &str) -> Self {
        Self {
            instance_id,
            scene_path: scene_path.to_owned(),
            parent_team: team,
            label_text: String::new(),
            label_set_calls: 0,
            rank_texture: None,
            slots: std::array::from_fn(|_| SlotView {
                icon_visible: false,
                empty_visible: true,
                skin_tex: None,
                face_tex: None,
                hat_tex: None,
            }),
            buttons: HashMap::new(),
        }
    }

    fn slot_visibilities(&self) -> [bool; 5] {
        std::array::from_fn(|i| self.slots[i].icon_visible)
    }

    fn empty_visibilities(&self) -> [bool; 5] {
        std::array::from_fn(|i| self.slots[i].empty_visible)
    }
}

/// Scene-tree mock backed directly by a real `GraphwarBackend` + `GraphwarGameClient`.
///
/// Mirrors the folded `GraphwarSetupControl` ownership model: every query reads directly
/// from `backend.borrow().client` managers without any mirrored `LiveSetupState`.
struct RealClientSceneHost {
    backend: Rc<RefCell<GraphwarBackend>>,
    visible_in_tree: bool,
    control_size_x: f32,
    next_instance_id: u64,
    team1_entries: HashMap<u32, RowNode>,
    team2_entries: HashMap<u32, RowNode>,
    team1_children: Vec<u64>,
    team2_children: Vec<u64>,
    freed_instances: Vec<u64>,
    player_list_buttons_disabled: bool,
    room_name_editable: bool,
    room_name_text: String,
    mode_icons: HashMap<SetupModeButton, String>,
    lock_icon: Option<String>,
    chat_icons: HashMap<ChatButtonSlot, String>,
    play_chat_disabled: bool,
    chat_pop_up_visible: bool,
    chat_box_text: String,
    chat_line_edit_clears: usize,
    game_ip_text: String,
    local_ip_canary: Option<String>,
}

impl RealClientSceneHost {
    fn room_client(
        addr: Option<SocketAddr>,
        config: Rc<RefCell<GraphwarPlayerConfig>>,
    ) -> GraphwarGameClient {
        let addr = addr.unwrap_or_else(|| (std::net::Ipv6Addr::LOCALHOST, 0).into());
        #[cfg(not(feature = "player-build"))]
        {
            GraphwarGameClient::with_transport::<std::net::TcpStream>(
                addr,
                Some(config),
                Some(Box::new(|| None)),
            )
        }
        #[cfg(feature = "player-build")]
        {
            // There is no Godot FileAccess in this layout harness. The player
            // still records local IDs without a saved profile. The profile
            // and rank requests are checked separately by local_profile_queue.
            drop(config);
            GraphwarGameClient::new(addr, None)
        }
    }

    fn new_with_client(addr: Option<SocketAddr>) -> Self {
        let config = Rc::new(RefCell::new(GraphwarPlayerConfig::default()));
        let mut backend = GraphwarBackend::new(config.clone());
        let client = Self::room_client(addr, config);
        backend.client = Some(client);
        Self {
            backend: Rc::new(RefCell::new(backend)),
            visible_in_tree: true,
            control_size_x: 1920.0,
            next_instance_id: 1,
            team1_entries: HashMap::new(),
            team2_entries: HashMap::new(),
            team1_children: Vec::new(),
            team2_children: Vec::new(),
            freed_instances: Vec::new(),
            player_list_buttons_disabled: false,
            room_name_editable: false,
            room_name_text: String::new(),
            mode_icons: HashMap::new(),
            lock_icon: None,
            chat_icons: HashMap::new(),
            play_chat_disabled: false,
            chat_pop_up_visible: false,
            chat_box_text: String::new(),
            chat_line_edit_clears: 0,
            game_ip_text: String::new(),
            local_ip_canary: None,
        }
    }

    fn deliver(&self, events: &[GraphwarEvent]) {
        let mut backend = self.backend.borrow_mut();
        let client = backend.client.as_mut().expect("active client");
        for ev in events {
            client.inject_event(ev.clone());
            client.process_events();
        }
    }

    fn drain_outbound_events(&self) -> Vec<GraphwarEvent> {
        let backend = self.backend.borrow();
        let client = backend.client.as_ref().expect("active client");
        let mut queue = client.event_queue.borrow_mut();
        std::iter::from_fn(|| queue.get_event()).collect()
    }

    fn start_fresh_client(&mut self, addr: Option<SocketAddr>) {
        let config = Rc::new(RefCell::new(GraphwarPlayerConfig::default()));
        let client = Self::room_client(addr, config);
        let mut backend = self.backend.borrow_mut();
        backend.client = Some(client);
        backend.resubscribe_to_events();
    }

    fn row(&self, team: Team, player_id: u32) -> Option<&RowNode> {
        match team {
            Team::One => self.team1_entries.get(&player_id),
            Team::Two => self.team2_entries.get(&player_id),
        }
    }

    fn row_mut(&mut self, team: Team, player_id: u32) -> Option<&mut RowNode> {
        match team {
            Team::One => self.team1_entries.get_mut(&player_id),
            Team::Two => self.team2_entries.get_mut(&player_id),
        }
    }

    fn click_entry_button(&mut self, team: Team, player_id: u32, kind: EntryButtonKind) {
        let cb = self
            .row_mut(team, player_id)
            .and_then(|r| r.buttons.get_mut(&kind))
            .unwrap_or_else(|| panic!("missing button {kind:?} on player {player_id}"));
        cb("");
    }
}

impl SetupControlHost for RealClientSceneHost {
    fn bind_setup_nodes(&mut self) -> SetupBoundNodes {
        SetupBoundNodes::all()
    }

    fn connect_signal(&mut self, _: SetupSignalSource, _: &str, _: &str) -> bool {
        true
    }

    fn setup_backend(&self) -> &Rc<RefCell<GraphwarBackend>> {
        &self.backend
    }

    fn bind_setup_button_target(&mut self, _: SetupButtonTarget, _: SetupButtonCallback) {}
    fn bind_chat_button(&mut self, _: ChatButtonSlot) {}
    fn subscribe_backend_event(&mut self, _: &'static str) {}
    fn call_deferred(&mut self, _: &str) {}

    fn clear_chat_line_edit(&mut self) {
        self.chat_line_edit_clears += 1;
    }

    fn has_game_client(&self) -> bool {
        self.backend.borrow().client.is_some()
    }

    fn has_local_server(&self) -> bool {
        self.backend.borrow().local_server_port().is_some()
    }

    fn is_visible_in_tree(&self) -> bool {
        self.visible_in_tree
    }

    fn control_size_x(&self) -> f32 {
        self.control_size_x
    }

    fn all_players(&self) -> Vec<(u32, u32)> {
        let backend = self.backend.borrow();
        let Some(client) = backend.client.as_ref() else {
            return Vec::new();
        };
        let players = client.get_module::<GraphwarPlayerManager>();
        let mut out: Vec<(u32, u32)> = players
            .borrow()
            .players
            .iter()
            .map(|(&pid, &cid)| (pid, cid))
            .collect();
        out.sort_by_key(|&(pid, _)| pid);
        out
    }

    fn local_player_ids(&self) -> Vec<u32> {
        let backend = self.backend.borrow();
        let Some(client) = backend.client.as_ref() else {
            return Vec::new();
        };
        client
            .get_module::<GraphwarLocalPlayerManager>()
            .borrow()
            .player_ids
            .clone()
    }

    fn player_team(&self, player_id: u32) -> Option<Team> {
        let backend = self.backend.borrow();
        let client = backend.client.as_ref()?;
        client
            .get_module::<GraphwarTeamManager>()
            .borrow()
            .get_team(player_id)
            .map(|t| match t {
                GraphwarTeam::Team1 => Team::One,
                GraphwarTeam::Team2 => Team::Two,
            })
    }

    fn player_soldier_count(&self, player_id: u32) -> usize {
        let backend = self.backend.borrow();
        let Some(client) = backend.client.as_ref() else {
            return 0;
        };
        client
            .get_module::<SoldierTable>()
            .borrow()
            .get_soldiers_from_owner(player_id)
            .len()
    }

    fn player_name(&self, player_id: u32) -> Option<String> {
        let backend = self.backend.borrow();
        let client = backend.client.as_ref()?;
        client
            .get_module::<GraphwarNameManager>()
            .borrow()
            .get_name(player_id)
    }

    fn player_rank(&self, player_id: u32) -> Option<u32> {
        let backend = self.backend.borrow();
        let client = backend.client.as_ref()?;
        client
            .get_module::<GraphwarRankManager>()
            .borrow()
            .get_rank(player_id)
    }

    fn rank_texture_path(&self, rank: u32) -> Option<String> {
        gw2_rebuild::graphwar_texture_loader::RANKS
            .get(rank as usize)
            .map(|name| format!("res://ranks/{name}.svg"))
    }

    fn player_graphics(&self, player_id: u32) -> PlayerGraphicsNames {
        let backend = self.backend.borrow();
        let Some(client) = backend.client.as_ref() else {
            return PlayerGraphicsNames::default();
        };
        let gfx = client.get_module::<GraphwarGraphicsManager>();
        let g = gfx.borrow();
        PlayerGraphicsNames {
            skin: g.get_skin_graphics(player_id).cloned(),
            face: g.get_face_graphics(player_id).cloned(),
            hat: g.get_hat_graphics(player_id).cloned(),
        }
    }

    fn skin_texture_path(&self, name: &str) -> Option<String> {
        (name != "unknown").then(|| name.to_owned())
    }

    fn face_texture_path(&self, name: &str) -> Option<String> {
        (name != "unknown").then(|| name.to_owned())
    }

    fn hat_texture_path(&self, name: &str) -> Option<String> {
        (name != "unknown").then(|| name.to_owned())
    }

    fn player_color_rgb(&self, player_id: u32) -> Option<[u8; 3]> {
        let backend = self.backend.borrow();
        let client = backend.client.as_ref()?;
        client
            .get_module::<GraphwarColorManager>()
            .borrow()
            .get_color(player_id)
            .map(|c| [c.r, c.g, c.b])
    }

    fn current_modes(&self) -> SetupOptions {
        let backend = self.backend.borrow();
        let Some(client) = backend.client.as_ref() else {
            return SetupOptions::room_default();
        };
        let modes = client.get_module::<GraphwarModeManager>();
        let m = modes.borrow();
        let turns = client
            .get_module::<GraphwarTurnManager>()
            .borrow()
            .get_turn_mode();
        SetupOptions {
            axis: m.axis_mode,
            function: m.function_mode,
            turns,
            time: m.time_mode,
        }
    }

    fn game_name(&self) -> String {
        let backend = self.backend.borrow();
        let Some(client) = backend.client.as_ref() else {
            return String::new();
        };
        client
            .get_module::<GraphwarGameStateManager>()
            .borrow()
            .game_name
            .clone()
    }

    fn is_game_locked(&self) -> bool {
        let backend = self.backend.borrow();
        let Some(client) = backend.client.as_ref() else {
            return false;
        };
        client.get_module::<GraphwarGameStateManager>().borrow().lock
    }

    fn connection_socket_addr(&self) -> Option<SocketAddr> {
        Some(SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), 35245))
    }

    fn instantiate_entry(&mut self, team: Team, scene_path: &str, player_id: u32) {
        let id = self.next_instance_id;
        self.next_instance_id += 1;
        let row = RowNode::new(id, team, scene_path);
        match team {
            Team::One => {
                assert!(
                    !self.team1_entries.contains_key(&player_id),
                    "duplicate Team1 entry instantiated for player {player_id}"
                );
                self.team1_children.push(id);
                self.team1_entries.insert(player_id, row);
            }
            Team::Two => {
                assert!(
                    !self.team2_entries.contains_key(&player_id),
                    "duplicate Team2 entry instantiated for player {player_id}"
                );
                self.team2_children.push(id);
                self.team2_entries.insert(player_id, row);
            }
        }
    }

    fn retain_entries(&mut self, team: Team, mut keep: impl FnMut(u32) -> bool) {
        let (map, children) = match team {
            Team::One => (&mut self.team1_entries, &mut self.team1_children),
            Team::Two => (&mut self.team2_entries, &mut self.team2_children),
        };
        let freed = &mut self.freed_instances;
        map.retain(|&pid, row| {
            let kept = keep(pid);
            if !kept {
                freed.push(row.instance_id);
                children.retain(|&cid| cid != row.instance_id);
            }
            kept
        });
    }

    fn has_entry(&self, team: Team, player_id: u32) -> bool {
        self.row(team, player_id).is_some()
    }

    fn entry_soldier_slot_count(&self, team: Team, player_id: u32) -> usize {
        self.row(team, player_id).map(|r| r.slots.len()).unwrap_or(0)
    }

    fn bind_entry_button(
        &mut self,
        team: Team,
        player_id: u32,
        kind: EntryButtonKind,
        callback: SetupButtonCallback,
    ) {
        let row = self
            .row_mut(team, player_id)
            .expect("row must exist when binding entry button");
        row.buttons.insert(kind, callback);
    }

    fn set_entry_soldier_slot(
        &mut self,
        team: Team,
        player_id: u32,
        slot_index: usize,
        visible: bool,
        skin_tex: Option<&str>,
        face_tex: Option<&str>,
        hat_tex: Option<&str>,
    ) {
        if let Some(row) = self.row_mut(team, player_id) {
            let slot = &mut row.slots[slot_index];
            slot.icon_visible = visible;
            slot.empty_visible = !visible;
            if let Some(s) = skin_tex {
                slot.skin_tex = Some(s.to_owned());
            }
            if let Some(f) = face_tex {
                slot.face_tex = Some(f.to_owned());
            }
            if let Some(h) = hat_tex {
                slot.hat_tex = Some(h.to_owned());
            }
        }
    }

    fn set_entry_player_name(&mut self, team: Team, player_id: u32, name: &str) {
        if let Some(row) = self.row_mut(team, player_id) {
            row.label_text = name.to_owned();
            row.label_set_calls += 1;
        }
    }

    fn set_entry_rank_texture(&mut self, team: Team, player_id: u32, texture_path: &str) {
        if let Some(row) = self.row_mut(team, player_id) {
            row.rank_texture = Some(texture_path.to_owned());
        }
    }

    fn set_player_list_buttons_disabled(&mut self, disabled: bool) {
        self.player_list_buttons_disabled = disabled;
    }

    fn set_mode_button_icon(&mut self, button: SetupModeButton, icon_path: &str) {
        self.mode_icons.insert(button, icon_path.to_owned());
    }

    fn set_room_name_editable(&mut self, editable: bool) {
        self.room_name_editable = editable;
    }

    fn set_room_name_text(&mut self, text: &str) {
        self.room_name_text = text.to_owned();
    }

    fn set_lock_button_icon(&mut self, icon_path: &str) {
        self.lock_icon = Some(icon_path.to_owned());
    }

    fn set_chat_button_icon(&mut self, slot: ChatButtonSlot, icon_path: &str) {
        self.chat_icons.insert(slot, icon_path.to_owned());
    }

    fn set_play_chat_button_disabled(&mut self, disabled: bool) {
        self.play_chat_disabled = disabled;
    }

    fn is_chat_pop_up_visible(&self) -> bool {
        self.chat_pop_up_visible
    }

    fn set_chat_pop_up_visible(&mut self, visible: bool) {
        self.chat_pop_up_visible = visible;
    }

    fn chat_box_clear(&mut self) {
        self.chat_box_text.clear();
    }

    fn chat_box_push_font_size(&mut self, _: i32) {}
    fn chat_box_push_outline_size(&mut self, _: i32) {}
    fn chat_box_push_outline_color(&mut self, _: [f32; 4]) {}
    fn chat_box_push_color(&mut self, _: [f32; 4]) {}

    fn chat_box_append_text(&mut self, text: &str) {
        self.chat_box_text.push_str(text);
    }

    fn chat_box_pop(&mut self) {}

    fn has_game_ip_label(&self) -> bool {
        true
    }

    fn set_game_ip_label_text(&mut self, text: &str) {
        self.game_ip_text = text.to_owned();
    }

    fn read_local_ip_config(&self, _: &str) -> Option<String> {
        self.local_ip_canary.clone()
    }

    fn write_local_ip_config(&mut self, _: &str, contents: &str) {
        self.local_ip_canary = Some(contents.to_owned());
    }

    fn probe_local_ip(&self) -> Result<IpAddr, String> {
        Ok(IpAddr::V4(Ipv4Addr::new(192, 168, 1, 42)))
    }
}

#[test]
fn edge_case_a_human_missing_name_then_late_name_info() {
    let mut host = RealClientSceneHost::new_with_client(Some(SocketAddr::new(
        IpAddr::V4(Ipv4Addr::LOCALHOST),
        35245,
    )));
    let mut core = SetupControlCore::new();
    core.ready(&mut host);

    // Frame 1: human player arrives with Team1, 2 soldiers, and rank, but NO NameInfo yet.
    host.deliver(&[
        GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 10 }),
        GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
            game_state: GraphwarGameState::Setup,
        }),
        GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: 101,
            connection_id: 10,
        }),
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
            entity_id: 101,
            team: GraphwarTeam::Team1,
        }),
        GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
            soldier_id: 201,
            player_id: 101,
        }),
        GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
            soldier_id: 202,
            player_id: 101,
        }),
        GraphwarEvent::RankInfo(ge::RankInfoEvent {
            entity_id: 101,
            rank: Some(4),
        }),
    ]);
    core.process(&mut host);

    assert_eq!(host.team1_children.len(), 1);
    assert_eq!(host.team2_children.len(), 0);
    let row_id = {
        let row = host.row(Team::One, 101).expect("human row in Team1");
        assert_eq!(row.scene_path, TEAM1_ENTRY_SCENE_PATH);
        assert_eq!(row.parent_team, Team::One);
        assert_eq!(row.label_text, "");
        assert_eq!(
            row.label_set_calls, 0,
            "missing NameInfo must NOT invoke PlayerNameLabel.set_text"
        );
        assert_eq!(row.slot_visibilities(), [false, false, false, true, true]);
        assert_eq!(row.empty_visibilities(), [true, true, true, false, false]);
        assert_eq!(row.rank_texture.as_deref(), Some("res://ranks/rank_4.svg"));
        row.instance_id
    };
    assert!(
        !host.player_list_buttons_disabled,
        "local leader row buttons must be enabled"
    );

    // Frame 2: place a sentinel on the label (like setup_rows_check.gd) and deliver cosmetics
    // without NameInfo; missing NameInfo must keep the same row and leave the label untouched.
    host.row_mut(Team::One, 101).unwrap().label_text = "PENDING_SENTINEL".to_owned();
    host.deliver(&[
        GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
            entity_id: 101,
            graphics_str: "yellow".to_owned(),
        }),
        GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
            entity_id: 101,
            graphics_str: "regular_eyes".to_owned(),
        }),
        GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
            entity_id: 101,
            graphics_str: "soldier_helmet".to_owned(),
        }),
    ]);
    core.process(&mut host);

    {
        let row = host.row(Team::One, 101).expect("same human row in Team1");
        assert_eq!(row.instance_id, row_id, "row node must be reused in place");
        assert_eq!(row.label_text, "PENDING_SENTINEL");
        assert_eq!(row.label_set_calls, 0);
        for slot in &row.slots {
            assert_eq!(slot.skin_tex.as_deref(), Some("yellow"));
            assert_eq!(slot.face_tex.as_deref(), Some("regular_eyes"));
            assert_eq!(slot.hat_tex.as_deref(), Some("soldier_helmet"));
        }
    }

    // Frame 3: NameInfo finally arrives on a subsequent frame.
    host.deliver(&[GraphwarEvent::NameInfo(ge::NameInfoEvent {
        entity_id: 101,
        name: "Alice".to_owned(),
    })]);
    core.process(&mut host);

    {
        let row = host.row(Team::One, 101).expect("human row after NameInfo");
        assert_eq!(row.instance_id, row_id);
        assert_eq!(row.label_text, "Alice");
        assert_eq!(row.label_set_calls, 1);
    }

    // Frame 4 & 5: explicit empty NameInfo writes "", then a subsequent rename updates cleanly.
    host.deliver(&[GraphwarEvent::NameInfo(ge::NameInfoEvent {
        entity_id: 101,
        name: String::new(),
    })]);
    core.process(&mut host);
    assert_eq!(host.row(Team::One, 101).unwrap().label_text, "");
    assert_eq!(host.row(Team::One, 101).unwrap().label_set_calls, 2);

    host.deliver(&[GraphwarEvent::NameInfo(ge::NameInfoEvent {
        entity_id: 101,
        name: "AliceRenamed".to_owned(),
    })]);
    core.process(&mut host);
    assert_eq!(host.row(Team::One, 101).unwrap().label_text, "AliceRenamed");
    assert_eq!(host.row(Team::One, 101).unwrap().instance_id, row_id);
    assert_eq!(host.team1_children, vec![row_id]);
    assert!(host.team2_children.is_empty());
}

#[test]
fn edge_case_b_bot_entry_creation_icons_rank_fallback_and_buttons() {
    let mut host = RealClientSceneHost::new_with_client(Some(SocketAddr::new(
        IpAddr::V4(Ipv4Addr::LOCALHOST),
        35245,
    )));
    let mut core = SetupControlCore::new();
    core.ready(&mut host);

    // Frame 1: local human leader on Team 1.
    host.deliver(&[
        GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 10 }),
        GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: 101,
            connection_id: 10,
        }),
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
            entity_id: 101,
            team: GraphwarTeam::Team1,
        }),
        GraphwarEvent::NameInfo(ge::NameInfoEvent {
            entity_id: 101,
            name: "HostPlayer".to_owned(),
        }),
        GraphwarEvent::RankInfo(ge::RankInfoEvent {
            entity_id: 101,
            rank: Some(2),
        }),
    ]);
    core.process(&mut host);
    let _ = host.drain_outbound_events();

    // Frame 2: bot arrives on Team 2 with 3 soldiers, bot_3/no_face/no_hat cosmetics, and NO RankInfo.
    host.deliver(&[
        GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: 102,
            connection_id: 10,
        }),
        GraphwarEvent::BotAdded(ge::BotAddedEvent {
            player_id: 102,
            connection_id: 10,
            level: 3,
        }),
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
            entity_id: 102,
            team: GraphwarTeam::Team2,
        }),
        GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
            soldier_id: 301,
            player_id: 102,
        }),
        GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
            soldier_id: 302,
            player_id: 102,
        }),
        GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
            soldier_id: 303,
            player_id: 102,
        }),
        GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
            entity_id: 102,
            graphics_str: "bot_3".to_owned(),
        }),
        GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
            entity_id: 102,
            graphics_str: "no_face".to_owned(),
        }),
        GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
            entity_id: 102,
            graphics_str: "no_hat".to_owned(),
        }),
        GraphwarEvent::NameInfo(ge::NameInfoEvent {
            entity_id: 102,
            name: "Deep Blue".to_owned(),
        }),
    ]);
    core.process(&mut host);

    assert_eq!(host.team1_children.len(), 1);
    assert_eq!(host.team2_children.len(), 1);
    {
        let bot_row = host.row(Team::Two, 102).expect("bot row in Team2");
        assert_eq!(bot_row.scene_path, TEAM2_ENTRY_SCENE_PATH);
        assert_eq!(bot_row.parent_team, Team::Two);
        assert_eq!(bot_row.label_text, "Deep Blue");
        assert_eq!(
            bot_row.rank_texture.as_deref(),
            Some(EMPTY_RANK_FALLBACK_ICON_PATH),
            "bot row without RankInfo must fall back to EMPTY_RANK_FALLBACK_ICON_PATH"
        );
        // Team 2 fills soldier icons left-to-right.
        assert_eq!(bot_row.slot_visibilities(), [true, true, true, false, false]);
        assert_eq!(bot_row.empty_visibilities(), [false, false, false, true, true]);
        for slot in &bot_row.slots {
            assert_eq!(slot.skin_tex.as_deref(), Some("bot_3"));
            assert_eq!(slot.face_tex.as_deref(), Some("no_face"));
            assert_eq!(slot.hat_tex.as_deref(), Some("no_hat"));
        }
        assert_eq!(
            bot_row.buttons.len(),
            4,
            "all four entry row action buttons must be wired"
        );
    }
    assert!(!host.player_list_buttons_disabled);
    assert!(host.room_name_editable);

    // Click all four wired bot row buttons and verify exact outbound requests in real client queue.
    let _ = host.drain_outbound_events();
    for kind in EntryButtonKind::ALL {
        host.click_entry_button(Team::Two, 102, kind);
    }
    let queued = host.drain_outbound_events();
    assert_eq!(
        queued,
        vec![
            GraphwarEvent::ChangeTeamRequest(ge::ChangeTeamRequestEvent { player_id: 102 }),
            GraphwarEvent::RemovePlayerRequest(ge::RemovePlayerRequestEvent { player_id: 102 }),
            GraphwarEvent::AddSoldierRequest(ge::AddSoldierRequestEvent { player_id: 102 }),
            GraphwarEvent::RemoveSoldierRequest(ge::RemoveSoldierRequestEvent { player_id: 102 }),
        ]
    );

    // Frame 3: remote player arrives on a lower connection_id -> local client loses leader gating.
    host.deliver(&[
        GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: 50,
            connection_id: 2,
        }),
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
            entity_id: 50,
            team: GraphwarTeam::Team1,
        }),
        GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent {
            game_name: "Leader Room".to_owned(),
        }),
    ]);
    core.process(&mut host);

    assert!(host.player_list_buttons_disabled);
    assert!(!host.room_name_editable);
    assert_eq!(host.room_name_text, "Leader Room");
}

#[test]
fn edge_case_c_late_team_info_and_team_switch_without_orphans_or_duplicates() {
    let mut host = RealClientSceneHost::new_with_client(Some(SocketAddr::new(
        IpAddr::V4(Ipv4Addr::LOCALHOST),
        35245,
    )));
    let mut core = SetupControlCore::new();
    core.ready(&mut host);

    // Frame 1: PlayerInfo + NameInfo + SoldierInfo arrive WITHOUT TeamInfo.
    host.deliver(&[
        GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 10 }),
        GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: 201,
            connection_id: 10,
        }),
        GraphwarEvent::NameInfo(ge::NameInfoEvent {
            entity_id: 201,
            name: "LateTeam".to_owned(),
        }),
        GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
            soldier_id: 401,
            player_id: 201,
        }),
        GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
            soldier_id: 402,
            player_id: 201,
        }),
    ]);
    core.process(&mut host);

    assert!(
        host.team1_children.is_empty() && host.team2_children.is_empty(),
        "player without TeamInfo must NOT instantiate an orphan row in either container"
    );
    assert!(host.team1_entries.is_empty() && host.team2_entries.is_empty());

    // Frame 2: Late TeamInfo(Team2) arrives -> single row instantiated under Team2Container.
    host.deliver(&[GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
        entity_id: 201,
        team: GraphwarTeam::Team2,
    })]);
    core.process(&mut host);

    assert_eq!(host.team1_children.len(), 0);
    assert_eq!(host.team2_children.len(), 1);
    let t2_row_id = {
        let row = host.row(Team::Two, 201).expect("row in Team2Container");
        assert_eq!(row.scene_path, TEAM2_ENTRY_SCENE_PATH);
        assert_eq!(row.label_text, "LateTeam");
        assert_eq!(row.slot_visibilities(), [true, true, false, false, false]);
        assert_eq!(row.buttons.len(), 4);
        row.instance_id
    };
    assert!(host.freed_instances.is_empty());

    // Frame 3: Redundant TeamInfo(Team2) keeps the exact same row without freeing or duplicating.
    host.deliver(&[GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
        entity_id: 201,
        team: GraphwarTeam::Team2,
    })]);
    core.process(&mut host);

    assert_eq!(host.team2_children, vec![t2_row_id]);
    assert_eq!(host.row(Team::Two, 201).unwrap().instance_id, t2_row_id);
    assert!(host.freed_instances.is_empty());

    // Frame 4: TeamInfo(Team1) switches the player cleanly from Team 2 to Team 1.
    host.deliver(&[GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
        entity_id: 201,
        team: GraphwarTeam::Team1,
    })]);
    core.process(&mut host);

    assert_eq!(
        host.freed_instances,
        vec![t2_row_id],
        "old Team2 row must be queue_free'd when switching to Team1"
    );
    assert!(host.team2_children.is_empty() && host.team2_entries.is_empty());
    assert_eq!(host.team1_children.len(), 1);
    let t1_row_id = {
        let row = host.row(Team::One, 201).expect("row re-parented into Team1Container");
        assert_ne!(row.instance_id, t2_row_id);
        assert_eq!(row.scene_path, TEAM1_ENTRY_SCENE_PATH);
        assert_eq!(row.parent_team, Team::One);
        assert_eq!(row.label_text, "LateTeam");
        // Team 1 right-aligns the two soldiers.
        assert_eq!(row.slot_visibilities(), [false, false, false, true, true]);
        assert_eq!(row.empty_visibilities(), [true, true, true, false, false]);
        assert_eq!(row.buttons.len(), 4);
        row.instance_id
    };
    assert_eq!(host.team1_children, vec![t1_row_id]);

    // Frame 5: Switch back to Team 2 -> Team 1 row freed, single fresh Team 2 row, zero duplicates.
    host.deliver(&[GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
        entity_id: 201,
        team: GraphwarTeam::Team2,
    })]);
    core.process(&mut host);

    assert_eq!(host.freed_instances, vec![t2_row_id, t1_row_id]);
    assert!(host.team1_children.is_empty() && host.team1_entries.is_empty());
    assert_eq!(host.team2_children.len(), 1);
    let t2_row_id_2 = host.row(Team::Two, 201).unwrap().instance_id;
    assert_ne!(t2_row_id_2, t1_row_id);
    assert_ne!(t2_row_id_2, t2_row_id);
    assert_eq!(host.team2_children, vec![t2_row_id_2]);
    assert_eq!(host.row(Team::Two, 201).unwrap().label_text, "LateTeam");
}

#[test]
fn edge_case_d_remove_then_rejoin_differs_from_matching_a_row_on_the_first_visible_frame() {
    let addr = Some(SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), 35245));
    let mut host = RealClientSceneHost::new_with_client(addr);
    let mut core = SetupControlCore::new();
    core.ready(&mut host);

    // Cycle 1: Populate Room 1 with human 101 ("Alice", Team1) + bot 102 ("Skynet", Team2) + chat.
    host.deliver(&[
        GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 10 }),
        GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
            game_state: GraphwarGameState::Setup,
        }),
        GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: 101,
            connection_id: 10,
        }),
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
            entity_id: 101,
            team: GraphwarTeam::Team1,
        }),
        GraphwarEvent::NameInfo(ge::NameInfoEvent {
            entity_id: 101,
            name: "Alice".to_owned(),
        }),
        GraphwarEvent::ColorInfo(ge::ColorInfoEvent {
            entity_id: 101,
            color: GraphwarColor::new(186, 42, 32),
        }),
        GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
            soldier_id: 501,
            player_id: 101,
        }),
        GraphwarEvent::RankInfo(ge::RankInfoEvent {
            entity_id: 101,
            rank: Some(3),
        }),
        GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: 102,
            connection_id: 10,
        }),
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
            entity_id: 102,
            team: GraphwarTeam::Team2,
        }),
        GraphwarEvent::NameInfo(ge::NameInfoEvent {
            entity_id: 102,
            name: "Skynet".to_owned(),
        }),
        GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
            soldier_id: 502,
            player_id: 102,
        }),
    ]);
    core.on_chat_message_event(&mut host, Event::ChatMessage, 10, "first".to_owned());
    core.on_chat_button_pressed(&mut host, ChatButtonSlot::Setup);
    core.on_chat_message_event(&mut host, Event::ChatMessage, 10, "second".to_owned());
    core.process(&mut host);

    let alice_row_1 = host.row(Team::One, 101).unwrap().instance_id;
    let skynet_row_1 = host.row(Team::Two, 102).unwrap().instance_id;
    assert_eq!(host.chat_icon_state_or_pop(&core), (ChatIconState::Open, true));
    assert_eq!(host.chat_box_text, "Alice: second\nAlice: first\n");

    // 1. Clean `clear_state`: clears ChatBox, resets both icons, hides ChatPopUp, preserves chat_messages.
    core.clear_state(&mut host);
    assert_eq!(host.chat_box_text, "");
    assert_eq!(core.chat_icon_state, ChatIconState::ClosedNoUnread);
    assert!(!host.chat_pop_up_visible);
    assert_eq!(
        host.chat_icons.get(&ChatButtonSlot::Setup).map(String::as_str),
        Some(ChatIconState::ClosedNoUnread.icon_path())
    );
    assert_eq!(
        host.chat_icons.get(&ChatButtonSlot::Play).map(String::as_str),
        Some(ChatIconState::ClosedNoUnread.icon_path())
    );
    assert_eq!(
        core.chat_messages.len(),
        2,
        "clear_state matches original 0x4c1ae0 by retaining chat_messages history"
    );

    // 2. In-room remove + rejoin reusing player_id 102 WITHOUT NameInfo yet:
    //    must NOT leak old Team2 row or display stale "Skynet" label.
    host.deliver(&[
        GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 502 }),
        GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 102 }),
    ]);
    core.process(&mut host);

    assert!(host.freed_instances.contains(&skynet_row_1));
    assert!(host.team2_children.is_empty() && host.team2_entries.is_empty());

    host.deliver(&[
        GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: 102,
            connection_id: 20,
        }),
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
            entity_id: 102,
            team: GraphwarTeam::Team1,
        }),
    ]);
    core.process(&mut host);

    let rejoined_row_id = {
        let row = host.row(Team::One, 102).expect("rejoined 102 row in Team1");
        assert_ne!(row.instance_id, skynet_row_1);
        assert_eq!(
            row.label_text, "",
            "fresh row for reused player_id must NOT carry stale label 'Skynet'"
        );
        assert_eq!(row.label_set_calls, 0);
        assert_eq!(row.slot_visibilities(), [false; 5]);
        assert_eq!(row.rank_texture.as_deref(), Some(EMPTY_RANK_FALLBACK_ICON_PATH));
        row.instance_id
    };
    assert_eq!(host.team1_children.len(), 2);
    assert!(host.team2_children.is_empty());

    host.deliver(&[GraphwarEvent::NameInfo(ge::NameInfoEvent {
        entity_id: 102,
        name: "RejoinedPlayer".to_owned(),
    })]);
    core.process(&mut host);
    assert_eq!(host.row(Team::One, 102).unwrap().label_text, "RejoinedPlayer");
    assert_eq!(host.row(Team::One, 102).unwrap().instance_id, rejoined_row_id);

    // Exit leaves the hidden rows in place. The next visible setup prunes them.
    let writes = host.row(Team::One, 101).unwrap().label_set_calls;
    let previous_leader = core.prev_is_leader_local;
    host.backend.borrow_mut().stop_client();
    core.clear_state(&mut host);
    host.visible_in_tree = false;
    core.process(&mut host);
    assert!(!host.freed_instances.contains(&alice_row_1));
    assert!(!host.freed_instances.contains(&rejoined_row_id));
    assert_eq!(core.prev_is_leader_local, previous_leader);
    assert!(host.chat_box_text.is_empty());

    // Start Room 2 on a brand-new client reusing player_id = 101.
    host.start_fresh_client(addr);
    core.process(&mut host);
    assert_eq!(host.team1_children, vec![alice_row_1, rejoined_row_id]);
    host.visible_in_tree = true;
    core.on_game_state_info_event(Event::GameStateInfo, GAME_STATE_SETUP_BYTE);
    host.deliver(&[
        GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 1 }),
        GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: 101,
            connection_id: 1,
        }),
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
            entity_id: 101,
            team: GraphwarTeam::Team1,
        }),
        GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent {
            game_name: "Restarted Room".to_owned(),
        }),
    ]);
    core.process(&mut host);

    let room2_row_id = {
        let row = host.row(Team::One, 101).expect("Room 2 player 101 row");
        assert_eq!(row.instance_id, alice_row_1);
        assert_eq!(row.label_text, "Alice");
        assert_eq!(row.label_set_calls, writes);
        assert_eq!(row.rank_texture.as_deref(), Some(EMPTY_RANK_FALLBACK_ICON_PATH));
        row.instance_id
    };
    assert_eq!(host.team1_children, vec![room2_row_id]);
    assert!(host.team2_children.is_empty());
    assert!(!host.player_list_buttons_disabled);
    assert!(host.room_name_editable);
    assert_eq!(host.game_ip_text, "127.0.0.1:35245");
    assert!(host.freed_instances.contains(&rejoined_row_id));
    assert!(!host.freed_instances.contains(&alice_row_1));

    // Late NameInfo in Room 2 populates "Bob" cleanly on the same row.
    host.deliver(&[GraphwarEvent::NameInfo(ge::NameInfoEvent {
        entity_id: 101,
        name: "Bob".to_owned(),
    })]);
    core.process(&mut host);
    assert_eq!(host.row(Team::One, 101).unwrap().label_text, "Bob");
    assert_eq!(host.row(Team::One, 101).unwrap().instance_id, room2_row_id);
    assert_eq!(host.team1_children, vec![room2_row_id]);
    assert!(host.team2_children.is_empty());

    // A visible frame with no matching player retires the old row.
    host.backend.borrow_mut().stop_client();
    core.clear_state(&mut host);
    host.start_fresh_client(addr);
    core.process(&mut host);
    assert!(host.freed_instances.contains(&room2_row_id));
    assert!(host.team1_entries.is_empty() && host.team1_children.is_empty());
}

impl RealClientSceneHost {
    fn chat_icon_state_or_pop(&self, core: &SetupControlCore) -> (ChatIconState, bool) {
        (core.chat_icon_state, self.chat_pop_up_visible)
    }
}
