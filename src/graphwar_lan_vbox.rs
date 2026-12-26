//! Lobby room list container (`GraphwarLanVBox`) that synchronizes cached `game_room_entry.tscn`
//! rows against the active LAN multicast or global broker room table and queues join requests.

use std::collections::HashMap;
use std::net::SocketAddr;
use std::sync::mpsc::{self, Receiver, Sender};

use crate::graphwar_game_info::GameInfo;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_turn_manager::TurnMode;

/// Registered Godot class name.
pub const CLASS: &str = "GraphwarLanVBox";

/// Godot base class name.
pub const BASE_CLASS: &str = "VBoxContainer";

/// Scene resource path instantiated for each discovered room entry.
pub const ROW_SCENE: &str = "res://game_room_entry.tscn";

/// Scene-tree name of the root application node searched from this container.
pub const ROOT_NODE_NAME: &str = "GraphwarRootNode";

/// Child node names and byte lengths looked up inside each instantiated `game_room_entry.tscn` row.
pub const ROW_NODE_NAMES: [(&str, u32); 7] = [
    ("JoinButton", 10),
    ("RoomName", 8),
    ("PlayerCount", 11),
    ("AxisModeButton", 14),
    ("FunctionModeButton", 18),
    ("TurnModeButton", 14),
    ("TimeModeButton", 14),
];

/// Number of ASCII spaces padded on each side of the formatted player count label.
pub const PLAYER_COUNT_PAD: usize = 2;

/// Byte offset of `Sender<SocketAddr>` inside `GraphwarLanVBox`.
pub const SENDER_OFFSET: usize = 0x00;

/// Byte offset of `Receiver<SocketAddr>` inside `GraphwarLanVBox`.
pub const RECEIVER_OFFSET: usize = 0x10;

/// Byte offset of `Base<VBoxContainer>` inside `GraphwarLanVBox`.
pub const BASE_OFFSET: usize = 0x20;

/// Byte offset of the cached row `HashMap<SocketAddr, Gd<Control>>` inside `GraphwarLanVBox`.
pub const ROWS_OFFSET: usize = 0x38;

/// Byte offset of `show_global` inside `GraphwarLanVBox`.
pub const SHOW_GLOBAL_OFFSET: usize = 0x68;

/// Total size in bytes of `GraphwarLanVBox` on 64-bit release builds.
pub const INSTANCE_SIZE: usize = 0x70;

/// Initial value of `show_global` (`false` selects the local LAN tab).
pub const DEFAULT_SHOW_GLOBAL: bool = false;

/// Byte stride of each `(SocketAddr, Gd<Control>)` bucket in the row cache.
pub const ROW_BUCKET_BYTES: usize = 48;

/// Byte stride of each bucket in the LAN broadcaster room table.
pub const LAN_BUCKET_BYTES: usize = 0x78;

/// Byte offset of the module/backend container field on `GraphwarRootNode`.
pub const ROOT_MODULE_CONTAINER_OFFSET: usize = 0x1668;

/// Byte offset of `GraphwarTextureLoader` on `GraphwarRootNode`.
pub const ROOT_TEXTURE_LOADER_OFFSET: usize = 0x16a0;

/// Byte offset of the LAN broadcaster slot inside the backend container.
pub const CONTAINER_LAN_SLOT: usize = 0x128;

/// Byte offset of the LAN room table relative to the backend container.
pub const LAN_TABLE_OFFSET: usize = 0x1a0;

/// Byte offset of the broker handler slot inside the backend container.
pub const CONTAINER_BROKER_SLOT: usize = 0x240;

/// Byte offset of the broker room table relative to the backend container.
pub const BROKER_TABLE_OFFSET: usize = 0x248;

/// Number of `GameInfo` fields rendered into a room row (name, player count, locked, and 4 modes).
pub const CONSUMED_FIELDS: usize = 7;

/// Formats a room player count as `"  {count}  "` with two spaces on each side.
pub fn format_player_count(count: u32) -> String {
    let pad = " ".repeat(PLAYER_COUNT_PAD);
    format!("{pad}{count}{pad}")
}

/// Owned room data returned by the backend snapshot APIs.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RoomSnapshot {
    pub room_name: String,
    pub current_player_count: u32,
    pub address: Option<SocketAddr>,
    pub axis_mode: AxisMode,
    pub function_mode: FunctionMode,
    pub turn_mode: TurnMode,
    pub time_mode: TimeMode,
    pub locked: bool,
}

impl From<&GameInfo> for RoomSnapshot {
    fn from(info: &GameInfo) -> Self {
        Self {
            room_name: info.room_name.clone(),
            current_player_count: info.current_player_count,
            address: Some(info.address),
            axis_mode: info.axis_mode,
            function_mode: info.function_mode,
            turn_mode: info.turn_mode,
            time_mode: info.time_mode,
            locked: info.locked,
        }
    }
}

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/graphwar_lan_vbox_model.rs");

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_lan_vbox::*;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_lan_vbox.rs"]
mod tests;

#[cfg(feature = "gdext-bindings")]
use {
    crate::graphwar_backend::GraphwarBackend,
    crate::graphwar_button::GraphwarButton,
    crate::graphwar_nodes::GraphwarNodes,
    crate::graphwar_root_node::GraphwarRootNode,
    godot::classes::{Button, Control, IVBoxContainer, Label, Node, PackedScene, VBoxContainer},
    godot::prelude::*,
    std::{cell::RefCell, rc::Rc},
};

/// Godot `VBoxContainer` node driving the LAN and Global room browser list.
#[cfg(feature = "gdext-bindings")]
#[derive(GodotClass)]
#[class(base = VBoxContainer)]
#[repr(C)]
pub struct GraphwarLanVBox {
    sender: Sender<SocketAddr>,
    receiver: Receiver<SocketAddr>,
    base: Base<VBoxContainer>,
    rows: HashMap<SocketAddr, Gd<Control>>,
    #[cfg_attr(not(feature = "player-build"), var(get = get_show_global, set = set_show_global))]
    show_global: bool,
}

#[cfg(feature = "gdext-bindings")]
#[godot_api]
impl IVBoxContainer for GraphwarLanVBox {
    fn init(base: Base<VBoxContainer>) -> Self {
        let (sender, receiver) = mpsc::channel();
        Self {
            sender,
            receiver,
            base,
            rows: HashMap::new(),
            show_global: false,
        }
    }

    fn process(&mut self, _delta: f64) {
        // Deliver every queued join address even if the room list has already been hidden.
        while let Ok(addr) = self.receiver.try_recv() {
            let mut root = self.root_node().unwrap();
            root.bind_mut().process_join_button_pressed(addr);
        }
        if !self.base().is_visible_in_tree() {
            return;
        }
        let root = self.root_node().unwrap();
        let backend = root.bind().get_graphwar_backend();
        let directory = backend.borrow();
        if self.show_global {
            // Skip row retention if the broker handler is not currently active.
            if let Some(broker) = &directory.broker {
                self.update_game_list(broker.get_all_games(), root.clone());
                self.retain_rooms(|addr| broker.get_game_info(addr).is_some());
            }
        } else if let Some(lan) = &directory.lan_broadcaster {
            // LAN iteration strips receive timestamps while keeping the sender address as the row key.
            self.update_game_list(lan.get_all_games(), root.clone());
            self.retain_rooms(|addr| lan.get_game_info(addr).is_some());
        }
    }
}

#[cfg(feature = "gdext-bindings")]
impl GraphwarLanVBox {
    fn root_node(&self) -> Option<Gd<GraphwarRootNode>> {
        GraphwarNodes::get_node_by_name(self.base().clone().upcast(), ROOT_NODE_NAME)
    }

    pub fn get_join_address(
        backend: &Rc<RefCell<GraphwarBackend>>,
        addr: &SocketAddr,
    ) -> Option<SocketAddr> {
        let b = backend.borrow();
        b.lan_broadcaster
            .as_ref()
            .and_then(|lan| lan.get_game_info(addr))
            .or_else(|| {
                b.broker
                    .as_ref()
                    .and_then(|broker| broker.get_game_info(addr))
            })
            .map(|entry| entry.address)
    }

    pub fn clear_live_rows(&mut self) {
        self.retain_rooms(|_| false);
    }

    pub(crate) fn retain_rooms(&mut self, present: impl Fn(&SocketAddr) -> bool) {
        self.rows.retain(|addr, row| {
            if present(addr) {
                true
            } else {
                row.clone().queue_free();
                false
            }
        });
    }

    /// Instantiates missing room rows, wires `JoinButton` callbacks, and refreshes row labels and icons.
    pub(crate) fn update_game_list<'a, I>(&mut self, games: I, root: Gd<GraphwarRootNode>)
    where
        I: Iterator<Item = (&'a SocketAddr, &'a GameInfo)>,
    {
        use GraphwarNodes as Nodes;

        let textures = root.bind().get_texture_loader();
        for (&addr, info) in games {
            let mut owner = self.base().clone();
            let sender = self.sender.clone();
            let row = self.rows.entry(addr).or_insert_with(|| {
                let scene = load::<PackedScene>(ROW_SCENE);
                let row = scene.instantiate_as::<Control>();
                owner.add_child(&row.clone().upcast::<Node>());
                let mut join = Nodes::get_child_node_by_name::<GraphwarButton>(
                    row.clone().upcast(),
                    ROW_NODE_NAMES[0].0,
                )
                .unwrap();
                let backend = root.bind().get_graphwar_backend().clone();
                join.bind_mut().add_pressed_callback(Box::new(move |_| {
                    // Resolve the live room address at click time and release the borrow before sending.
                    let target = Self::get_join_address(&backend, &addr);
                    if let Some(target) = target {
                        let _ = sender.send(target);
                    }
                }));
                row
            });
            let mut join = Nodes::get_child_node_by_name::<GraphwarButton>(
                row.clone().upcast(),
                ROW_NODE_NAMES[0].0,
            )
            .unwrap();
            join.set_disabled(info.locked);
            // Exposed for headless inspection scripts; join callbacks always re-query the directory.
            #[cfg(not(feature = "player-build"))]
            join.set_meta(
                "room_address",
                &GString::from(info.address.to_string().as_str()).to_variant(),
            );
            Nodes::get_node_by_name_rec::<Label>(row.clone().upcast(), ROW_NODE_NAMES[1].0)
                .unwrap()
                .set_text(&GString::from(info.room_name.as_str()));
            Nodes::get_node_by_name_rec::<Label>(row.clone().upcast(), ROW_NODE_NAMES[2].0)
                .unwrap()
                .set_text(&GString::from(
                    format_player_count(info.current_player_count).as_str(),
                ));
            let mut axis =
                Nodes::get_node_by_name_rec::<Button>(row.clone().upcast(), ROW_NODE_NAMES[3].0)
                    .unwrap();
            if let Some(icon) = textures.borrow().get_axis_mode_texture(&info.axis_mode) {
                axis.set_button_icon(&icon);
            }
            let mut function =
                Nodes::get_node_by_name_rec::<Button>(row.clone().upcast(), ROW_NODE_NAMES[4].0)
                    .unwrap();
            if let Some(icon) = textures
                .borrow()
                .get_function_mode_texture(&info.function_mode)
            {
                function.set_button_icon(&icon);
            }
            let mut turn =
                Nodes::get_node_by_name_rec::<Button>(row.clone().upcast(), ROW_NODE_NAMES[5].0)
                    .unwrap();
            if let Some(icon) = textures.borrow().get_turn_mode_texture(&info.turn_mode) {
                turn.set_button_icon(&icon);
            }
            let mut time =
                Nodes::get_node_by_name_rec::<Button>(row.clone().upcast(), ROW_NODE_NAMES[6].0)
                    .unwrap();
            if let Some(icon) = textures.borrow().get_time_mode_texture(&info.time_mode) {
                time.set_button_icon(&icon);
            }
        }
    }
}

#[cfg(feature = "gdext-bindings")]
#[godot_api]
impl GraphwarLanVBox {
    pub fn set_room_source(&mut self, global: bool) -> bool {
        if self.show_global == global {
            return false;
        }
        self.show_global = global;
        self.clear_live_rows();
        true
    }

    pub fn show_global(&self) -> bool {
        self.show_global
    }

    #[cfg(not(feature = "player-build"))]
    #[func]
    fn get_show_global(&self) -> bool {
        self.show_global()
    }

    #[cfg(not(feature = "player-build"))]
    #[func]
    fn set_show_global(&mut self, global: bool) {
        self.set_room_source(global);
    }
}

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
include!("../re/scaffold/graphwar_lan_vbox_diagnostics.rs");

#[cfg(all(
    test,
    not(feature = "player-build"),
    feature = "gdext-bindings",
    target_pointer_width = "64"
))]
#[path = "../re/scaffold/unit_tests/graphwar_lan_vbox__layout.rs"]
mod layout;
