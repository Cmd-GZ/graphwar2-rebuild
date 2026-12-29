//! Reverse-engineering audit metadata for `graphwar_game_client`.

use crate::_scaffold::events::Event;

/// Categories of the 36 attributable functions in `graphwar_game_client`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Class {
    RequestConstruction,
    CommandEntry,
    MatchAction,
    Connection,
    EventWiring,
    StateQuery,
    SetupCallback,
    ReplayRemote,
}

/// Specific function role within its [`Class`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Role {
    None,
    ChangeTeam,
    RemovePlayer,
    AddSoldier,
    RemoveSoldier,
    AxisMode,
    FunctionMode,
    TurnMode,
    TimeMode,
    FireRequest,
    UpdateFunction,
    WaitForPlayers,
    GetTickHandler,
    GetGameRecorder,
    ChatRequest,
    LockRequest,
    GameNameRequest,
    ConnHandlerCall,
    BackendCall,
    AddBotRequest,
    Tick,
    ProcessLoop,
    ReplayTogglePause,
    ReplayProcess,
    ReplayIsPaused,
    Undetermined,
}

/// Audit record for an original binary function attributed to `graphwar_game_client`.
#[derive(Debug, Clone, Copy)]
pub struct OrigFn {
    pub vaddr: u32,
    pub size: u32,
    pub class: Class,
    pub role: Role,
    pub anchors: &'static [(u32, u32)],
    pub also_in: &'static [&'static str],
}

/// The 36 functions attributed to `src/graphwar_game_client.rs` by `panic::Location` analysis.
pub const ORIG_FUNCS: &[OrigFn] = &[
    OrigFn { vaddr: 0x3d6080, size: 0x120, class: Class::ReplayRemote, role: Role::ReplayTogglePause, anchors: &[(152, 22), (152, 49)], also_in: &["graphwar_replay_player.rs"] },
    OrigFn { vaddr: 0x3d7380, size: 0x2b0, class: Class::ReplayRemote, role: Role::ReplayProcess, anchors: &[(152, 22), (152, 49)], also_in: &["graphwar_replay_player.rs"] },
    OrigFn { vaddr: 0x3d7630, size: 0xc0, class: Class::ReplayRemote, role: Role::ReplayIsPaused, anchors: &[(152, 22), (152, 49)], also_in: &["graphwar_replay_player.rs"] },
    OrigFn { vaddr: 0x4c5b50, size: 0xb0, class: Class::RequestConstruction, role: Role::ChangeTeam, anchors: &[(190, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4c5c00, size: 0xb0, class: Class::RequestConstruction, role: Role::AddSoldier, anchors: &[(198, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4c5cb0, size: 0xb0, class: Class::RequestConstruction, role: Role::RemoveSoldier, anchors: &[(202, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4c5d60, size: 0xb0, class: Class::RequestConstruction, role: Role::RemovePlayer, anchors: &[(194, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4d1ca0, size: 0xb0, class: Class::RequestConstruction, role: Role::TimeMode, anchors: &[(218, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4d1d50, size: 0xb0, class: Class::RequestConstruction, role: Role::TurnMode, anchors: &[(214, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4d1e60, size: 0xb0, class: Class::RequestConstruction, role: Role::AxisMode, anchors: &[(206, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4d2550, size: 0xb0, class: Class::RequestConstruction, role: Role::FunctionMode, anchors: &[(210, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4d8a00, size: 0x100, class: Class::RequestConstruction, role: Role::RemoveSoldier, anchors: &[(202, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4d8d30, size: 0x100, class: Class::RequestConstruction, role: Role::ChangeTeam, anchors: &[(190, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4d8ff0, size: 0xef, class: Class::RequestConstruction, role: Role::TurnMode, anchors: &[(214, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4d9270, size: 0x100, class: Class::RequestConstruction, role: Role::AddSoldier, anchors: &[(198, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4d9370, size: 0x100, class: Class::RequestConstruction, role: Role::RemovePlayer, anchors: &[(194, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4d9500, size: 0xf0, class: Class::RequestConstruction, role: Role::TimeMode, anchors: &[(218, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4d95f0, size: 0xf0, class: Class::RequestConstruction, role: Role::AxisMode, anchors: &[(206, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x4d96e0, size: 0x140, class: Class::RequestConstruction, role: Role::FunctionMode, anchors: &[(210, 26)], also_in: &["graphwar_setup_control.rs"] },
    OrigFn { vaddr: 0x514a10, size: 0x130, class: Class::CommandEntry, role: Role::None, anchors: &[(186, 26)], also_in: &[] },
    OrigFn { vaddr: 0x515590, size: 0x410, class: Class::Connection, role: Role::GameNameRequest, anchors: &[(84, 22), (222, 26)], also_in: &[] },
    OrigFn { vaddr: 0x5159a0, size: 0x190, class: Class::Connection, role: Role::BackendCall, anchors: &[(84, 22)], also_in: &[] },
    OrigFn { vaddr: 0x516370, size: 0xe0, class: Class::Connection, role: Role::ConnHandlerCall, anchors: &[(118, 57), (152, 22), (152, 49)], also_in: &[] },
    OrigFn { vaddr: 0x5175b0, size: 0xe0, class: Class::Connection, role: Role::GameNameRequest, anchors: &[(222, 26)], also_in: &[] },
    OrigFn { vaddr: 0x518320, size: 0xe0, class: Class::Connection, role: Role::ConnHandlerCall, anchors: &[(93, 57), (152, 22), (152, 49)], also_in: &[] },
    OrigFn { vaddr: 0x516510, size: 0x460, class: Class::MatchAction, role: Role::FireRequest, anchors: &[(152, 22), (152, 49), (159, 41), (164, 37), (164, 97), (165, 34)], also_in: &[] },
    OrigFn { vaddr: 0x516ad0, size: 0x500, class: Class::MatchAction, role: Role::UpdateFunction, anchors: &[(152, 22), (152, 49), (173, 41), (178, 37), (178, 97), (179, 34)], also_in: &[] },
    OrigFn { vaddr: 0x516fd0, size: 0x300, class: Class::MatchAction, role: Role::WaitForPlayers, anchors: &[(101, 61), (103, 48), (152, 22), (152, 49)], also_in: &[] },
    OrigFn { vaddr: 0x517690, size: 0xbb0, class: Class::EventWiring, role: Role::None, anchors: &[(53, 17), (54, 17), (55, 17), (56, 17), (57, 17), (58, 17), (59, 17), (60, 17)], also_in: &[] },
    OrigFn { vaddr: 0x516450, size: 0x60, class: Class::StateQuery, role: Role::GetTickHandler, anchors: &[(152, 22), (152, 49)], also_in: &[] },
    OrigFn { vaddr: 0x5164b0, size: 0x60, class: Class::StateQuery, role: Role::GetGameRecorder, anchors: &[(152, 22), (152, 49)], also_in: &[] },
    OrigFn { vaddr: 0x518240, size: 0xe0, class: Class::StateQuery, role: Role::Tick, anchors: &[(139, 41), (139, 86), (140, 22)], also_in: &[] },
    OrigFn { vaddr: 0x518400, size: 0x130, class: Class::StateQuery, role: Role::ProcessLoop, anchors: &[(130, 41), (130, 86), (132, 28)], also_in: &[] },
    OrigFn { vaddr: 0x516970, size: 0x160, class: Class::SetupCallback, role: Role::AddBotRequest, anchors: &[(152, 22), (152, 49), (234, 57), (235, 30)], also_in: &[] },
    OrigFn { vaddr: 0x5172d0, size: 0x1c0, class: Class::SetupCallback, role: Role::ChatRequest, anchors: &[(152, 22), (152, 49), (241, 57), (242, 30)], also_in: &[] },
    OrigFn { vaddr: 0x517490, size: 0x120, class: Class::SetupCallback, role: Role::LockRequest, anchors: &[(152, 22), (152, 49), (227, 40), (228, 26)], also_in: &[] },
];

/// Look up an attributed function by ELF virtual address.
pub fn orig_fn(vaddr: u32) -> Option<&'static OrigFn> {
    ORIG_FUNCS.iter().find(|f| f.vaddr == vaddr)
}

/// Count how many functions belong to a given [`Class`].
pub fn class_count(class: Class) -> usize {
    ORIG_FUNCS.iter().filter(|f| f.class == class).count()
}

/// Little-endian u64 immediate for `"start_ga"` in `button_pressed`.
pub const START_GAME_WINDOW0: u64 = 0x6167_5f74_7261_7473;
/// Little-endian u16 immediate for `"me"` in `button_pressed`.
pub const START_GAME_WINDOW1: u16 = 0x656d;
/// Little-endian u32 immediate for `"fire"` in `button_pressed`.
pub const FIRE_IMM32: u32 = 0x6572_6966;

/// The eight setup/lobby request event kinds wired to setup buttons.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RequestKind {
    ChangeTeam,
    RemovePlayer,
    AddSoldier,
    RemoveSoldier,
    AxisMode,
    FunctionMode,
    TurnMode,
    TimeMode,
}

impl RequestKind {
    pub const fn event(self) -> Event {
        match self {
            RequestKind::ChangeTeam => Event::ChangeTeamRequest,
            RequestKind::RemovePlayer => Event::RemovePlayerRequest,
            RequestKind::AddSoldier => Event::AddSoldierRequest,
            RequestKind::RemoveSoldier => Event::RemoveSoldierRequest,
            RequestKind::AxisMode => Event::AxisModeChangeRequest,
            RequestKind::FunctionMode => Event::FunctionModeChangeRequest,
            RequestKind::TurnMode => Event::TurnModeChangeRequest,
            RequestKind::TimeMode => Event::TimeModeChangeRequest,
        }
    }

    pub fn constructors(self) -> (u32, u32) {
        let row = REQUEST_CONSTRUCTORS
            .iter()
            .find(|r| r.kind == self)
            .expect("REQUEST_CONSTRUCTORS covers all 8 kinds");
        (row.body, row.once)
    }
}

/// Audit record for one setup request closure (`FnMut` + `FnOnce` entry pair).
#[derive(Debug, Clone, Copy)]
pub struct RequestConstructor {
    pub kind: RequestKind,
    pub body: u32,
    pub once: u32,
    pub vtable_slots: [u32; 2],
    pub source_line: u32,
}

impl RequestConstructor {
    pub const fn kind_role(self) -> Role {
        match self.kind {
            RequestKind::ChangeTeam => Role::ChangeTeam,
            RequestKind::RemovePlayer => Role::RemovePlayer,
            RequestKind::AddSoldier => Role::AddSoldier,
            RequestKind::RemoveSoldier => Role::RemoveSoldier,
            RequestKind::AxisMode => Role::AxisMode,
            RequestKind::FunctionMode => Role::FunctionMode,
            RequestKind::TurnMode => Role::TurnMode,
            RequestKind::TimeMode => Role::TimeMode,
        }
    }
}

/// Closure entry points and vtable slots for the eight setup request buttons.
pub const REQUEST_CONSTRUCTORS: &[RequestConstructor] = &[
    RequestConstructor { kind: RequestKind::ChangeTeam, body: 0x4c5b50, once: 0x4d8d30, vtable_slots: [0x95eff0, 0x95eff8], source_line: 190 },
    RequestConstructor { kind: RequestKind::RemovePlayer, body: 0x4c5d60, once: 0x4d9370, vtable_slots: [0x95f030, 0x95f038], source_line: 194 },
    RequestConstructor { kind: RequestKind::AddSoldier, body: 0x4c5c00, once: 0x4d9270, vtable_slots: [0x95f070, 0x95f078], source_line: 198 },
    RequestConstructor { kind: RequestKind::RemoveSoldier, body: 0x4c5cb0, once: 0x4d8a00, vtable_slots: [0x95f0b0, 0x95f0b8], source_line: 202 },
    RequestConstructor { kind: RequestKind::AxisMode, body: 0x4d1e60, once: 0x4d95f0, vtable_slots: [0x95f2b0, 0x95f2b8], source_line: 206 },
    RequestConstructor { kind: RequestKind::FunctionMode, body: 0x4d2550, once: 0x4d96e0, vtable_slots: [0x95f2d8, 0x95f2e0], source_line: 210 },
    RequestConstructor { kind: RequestKind::TurnMode, body: 0x4d1d50, once: 0x4d8ff0, vtable_slots: [0x95f300, 0x95f308], source_line: 214 },
    RequestConstructor { kind: RequestKind::TimeMode, body: 0x4d1ca0, once: 0x4d9500, vtable_slots: [0x95f328, 0x95f330], source_line: 218 },
];

/// Binary size in bytes of a `GraphwarEvent` record in `GraphwarEventQueue`.
pub const EVENT_RECORD_SIZE: usize = 0x48;
/// High-bit tag prefix of a `GraphwarEvent` discriminant word in x86-64 memory.
pub const EVENT_TAG_BASE: u64 = 0x8000_0000_0000_0000;

/// Little-endian u64 immediate for `"add_bot_"`.
pub const ADD_BOT_PREFIX: u64 = 0x5f74_6f62_5f64_6461;

/// UI command keys `add_bot_0`..`add_bot_5` and their corresponding bot difficulty level values.
pub const ADD_BOT_KEYS: &[(&str, u32)] = &[
    ("add_bot_0", 3),
    ("add_bot_1", 10),
    ("add_bot_2", 25),
    ("add_bot_3", 100),
    ("add_bot_4", 250),
    ("add_bot_5", 1000),
];

/// Map an `add_bot_N` command key to its bot difficulty level, or `None` if unrecognized.
pub fn add_bot_value(key: &str) -> Option<u32> {
    ADD_BOT_KEYS.iter().find(|(k, _)| *k == key).map(|(_, v)| *v)
}

/// Three events subscribed inline during `GraphwarLocalPlayerManager` construction inside `GraphwarGameClient::new`.
pub const SUBSCRIBED_EVENTS: &[(&str, Event, u32, u32)] = &[
    ("connected_to_server_event", Event::ConnectedToServer, 0x1c64c2, 0x5179bb),
    ("player_info_event", Event::PlayerInfo, 0x1c6558, 0x517a0e),
    ("entity_removed_event", Event::EntityRemoved, 0x1c646d, 0x517a5e),
];

/// The 22 managers registered into `GraphwarModuleContainer` by `GraphwarGameClient::new`.
pub const WIRED_MANAGERS: &[(&str, u32)] = &[
    ("graphwar_tick_handler.rs", 0x519690),
    ("graphwar_client_connection_handler.rs", 0x4599f0),
    ("graphwar_local_player_manager.rs", 0x5178e4),
    ("graphwar_player_manager.rs", 0x455410),
    ("graphwar_soldier_manager.rs", 0x455760),
    ("graphwar_plane_pos_manager.rs", 0x3c6d30),
    ("graphwar_game_state_manager.rs", 0x477bc0),
    ("graphwar_function_manager.rs", 0x5236e0),
    ("graphwar_target_manager.rs", 0x465910),
    ("graphwar_team_manager.rs", 0x3c1fc0),
    ("graphwar_life_manager.rs", 0x454790),
    ("graphwar_obstacle_manager.rs", 0x3f2360),
    ("graphwar_turn_manager.rs", 0x463790),
    ("graphwar_effect_manager.rs", 0x519ba0),
    ("graphwar_mode_manager.rs", 0x5186c0),
    ("graphwar_graphics_manager.rs", 0x469390),
    ("graphwar_entity_effect_manager.rs", 0x478490),
    ("graphwar_computer_player_manager.rs", 0x47a720),
    ("function_history_recorder.rs", 0x3f10a0),
    ("graphwar_name_manager.rs", 0x519100),
    ("graphwar_color_manager.rs", 0x465620),
    ("graphwar_rank_manager.rs", 0x454f30),
];

/// ELF vaddr of `GraphwarEventHandler::subscribe_to_event`.
pub const FN_EVENT_SUBSCRIBE: u32 = 0x3d38f0;

/// External caller entry record for a function in `graphwar_game_client`.
#[derive(Debug, Clone, Copy)]
pub struct EntryPoint {
    pub target: u32,
    pub callers: &'static [u32],
    pub by: &'static str,
}

/// Recorded external entry points into `graphwar_game_client`.
pub const ENTRY_POINTS: &[EntryPoint] = &[
    EntryPoint { target: 0x514a10, callers: &[0x3b2266, 0x3a55f7, 0x3a5637, 0x3b6e1e, 0x3b703e], by: "root_node command bus fallback + 4 (self, name) trampolines" },
    EntryPoint { target: 0x515590, callers: &[0x3b2b84, 0x3b363a], by: "root_node command bus (local server startup)" },
    EntryPoint { target: 0x5159a0, callers: &[0x3b3333, 0x4f923c], by: "root_node command bus + graphwar_lan_vbox" },
    EntryPoint { target: 0x516970, callers: &[0x3b31bb, 0x3b3679, 0x3b397a, 0x3b3eb9, 0x3b40d9, 0x3b41f1], by: "root_node command bus add_bot_0..5 (3/10/25/100/250/1000)" },
    EntryPoint { target: 0x516ad0, callers: &[0x3a559c, 0x3b6f9b], by: "root_node function update paths" },
    EntryPoint { target: 0x516370, callers: &[], by: "GOT slot 0x9ba958 referenced by 0x3a5760 / 0x3b7ac0 / 0x5147f0 / 0x525f60" },
    EntryPoint { target: 0x516450, callers: &[0x3b1c93], by: "root_node command bus (save_clip branch)" },
    EntryPoint { target: 0x5164b0, callers: &[0x3a707a, 0x3b3f6c], by: "root_node 0x3a5760 + 0x3b3f6c" },
    EntryPoint { target: 0x516fd0, callers: &[], by: "GOT slot 0x9bc448 referenced by 0x5147b0" },
    EntryPoint { target: 0x5172d0, callers: &[], by: "GOT slot 0x9bc128 referenced by graphwar_setup_control 0x4c44b0" },
    EntryPoint { target: 0x517490, callers: &[], by: "GOT slot 0x9bc160 referenced by graphwar_setup_control 0x4d1e00 / 0x4d88b0" },
    EntryPoint { target: 0x5175b0, callers: &[], by: "GOT slot 0x9bc120 referenced by graphwar_setup_control 0x4c27f0" },
    EntryPoint { target: 0x517690, callers: &[], by: "GOT slot 0x9bc458 referenced by graphwar_backend 0x514f20 + 0x515590 / 0x5159a0" },
    EntryPoint { target: 0x518240, callers: &[], by: "GOT slot 0x9baf38 referenced by graphwar_replay_player 0x3d61a0 + 0x518400" },
    EntryPoint { target: 0x518320, callers: &[], by: "GOT slot 0x9bc460 referenced by 0x515590 / 0x5159a0" },
    EntryPoint { target: 0x518400, callers: &[], by: "GOT slot 0x9bc468 referenced by graphwar_backend 0x515dc0 + 0x516fd0" },
    EntryPoint { target: 0x3d6080, callers: &[0x3b157c], by: "root_node command bus (0x3b157c)" },
    EntryPoint { target: 0x3d7630, callers: &[0x3b15f7], by: "root_node command bus (0x3b15f7)" },
    EntryPoint { target: 0x3d7380, callers: &[0x515df0], by: "graphwar_backend 0x515dc0" },
];

/// Look up an external entry record by target function vaddr.
pub fn entry_point(target: u32) -> Option<&'static EntryPoint> {
    ENTRY_POINTS.iter().find(|e| e.target == target)
}

/// Direct `call rel32` sites targeting other game modules: `(callsite, target, module)`.
pub const DIRECT_CALLS_TO_OTHER_MODULES: &[(u32, u32, &str)] = &[
    (0x5156eb, 0x514d80, "graphwar_backend.rs"),
    (0x515aa5, 0x514d80, "graphwar_backend.rs"),
    (0x5163c7, 0x4592d0, "graphwar_client_connection_handler.rs"),
    (0x518377, 0x45a340, "graphwar_client_connection_handler.rs"),
];

/// Indirect GOT call sites targeting other game modules: `(callsite, slot, target, module)`.
pub const INDIRECT_CALLS_TO_OTHER_MODULES: &[(u32, u32, u32, &str)] = &[
    (0x5179d4, 0x9bac88, FN_EVENT_SUBSCRIBE, "graphwar_event_handler.rs"),
    (0x517a27, 0x9bac88, FN_EVENT_SUBSCRIBE, "graphwar_event_handler.rs"),
    (0x517a77, 0x9bac88, FN_EVENT_SUBSCRIBE, "graphwar_event_handler.rs"),
    (0x517b65, 0x9bbce8, 0x477bc0, "graphwar_game_state_manager.rs"),
];

/// ELF vaddr of `GraphwarGameClient::connect`.
pub const FN_GAMECLIENT_CONNECT: u64 = 0x51_8320;
/// ELF vaddr of `GraphwarGameClient::disconnect`.
pub const FN_GAMECLIENT_DISCONNECT: u64 = 0x51_6370;
/// ELF vaddr of `GraphwarModuleContainer::get_module::<GraphwarClientConnectionHandler>()`.
pub const FN_GET_CONNECTION_HANDLER: u64 = 0x46_b180;

/// FDE bounds for the two connection facade methods: `(vaddr, fde_lo, fde_hi, size, name)`.
pub const CONN_FACADE_ANCHORS: &[(u64, u64, u64, u32, &str)] = &[
    (0x51_8320, 0x51_8320, 0x51_83fb, 0xdb, "GraphwarGameClient::connect"),
    (0x51_6370, 0x51_6370, 0x51_644b, 0xdb, "GraphwarGameClient::disconnect"),
];

/// Inner connection handler targets called by the two facade methods.
pub const CONN_FACADE_TARGETS: &[(u64, u64, &str)] = &[
    (0x51_8320, 0x45_a340, "GraphwarClientConnectionHandler::connect"),
    (0x51_6370, 0x45_92d0, "GraphwarClientConnectionHandler::disconnect"),
];

/// Indirect GOT slots and reference sites for the two connection facade methods.
pub const CONN_FACADE_VIRTUAL_SLOTS: &[(u64, u64, &[u64])] = &[
    (0x51_83fb_u64 - 0xdb, 0x9b_c460, &[0x51_5666, 0x51_5a1d]),
    (0x51_6370, 0x9b_a958, &[0x3a_719e, 0x3b_7df6, 0x51_480b, 0x52_5f86]),
];

/// ELF vaddr of `GraphwarModuleContainer::get_module::<GraphwarTickHandler>()`.
pub const FN_GET_TICK_HANDLER: u32 = 0x46_aa50;
/// ELF vaddr of `GraphwarModuleContainer::get_module::<GraphwarGameRecorder>()`.
pub const FN_GET_GAME_RECORDER: u32 = 0x46_ae_a0;
