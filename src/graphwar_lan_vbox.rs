//! Lobby room list container (`GraphwarLanVBox`) that synchronizes cached `game_room_entry.tscn`
//! rows against the active LAN multicast or global broker room table and queues join requests.

use std::collections::HashMap;
use std::net::SocketAddr;
use std::sync::mpsc::{self, Receiver, Sender};

use crate::graphwar_game_info::GameInfo;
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

/// Formats a room player count as `"  {count}  "` with two spaces on each side.
pub fn format_player_count(count: u32) -> String {
    "  ".to_owned() + &count.to_string() + "  "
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
    godot::classes::{Button, Control, IVBoxContainer, Label, PackedScene, VBoxContainer},
    godot::prelude::*,
    std::{cell::RefCell, rc::Rc},
};

/// Godot `VBoxContainer` node driving the LAN and Global room browser list.
#[cfg(feature = "gdext-bindings")]
#[derive(GodotClass)]
#[class(base = VBoxContainer)]
pub struct GraphwarLanVBox {
    base: Base<VBoxContainer>,
    rows: HashMap<SocketAddr, Gd<Control>>,
    sender: Sender<SocketAddr>,
    receiver: Receiver<SocketAddr>,
    #[cfg_attr(not(feature = "player-build"), var(get = get_show_global, set = set_show_global))]
    show_global: bool,
}

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
const _: () = {
    use std::mem::{offset_of, size_of};

    let base_size = size_of::<Base<VBoxContainer>>();
    assert!(offset_of!(GraphwarLanVBox, sender) == 0);
    assert!(offset_of!(GraphwarLanVBox, receiver) == 16);
    assert!(offset_of!(GraphwarLanVBox, base) == 32);
    assert!(offset_of!(GraphwarLanVBox, rows) == 32 + base_size);
    assert!(offset_of!(GraphwarLanVBox, show_global) == 80 + base_size);
    assert!(size_of::<GraphwarLanVBox>() == 88 + base_size);
};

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
                owner.add_child(&row);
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
                .set_text(&info.room_name);
            let mut player_count =
                Nodes::get_node_by_name_rec::<Label>(row.clone().upcast(), ROW_NODE_NAMES[2].0)
                    .unwrap();
            let count = format_player_count(info.current_player_count);
            player_count.set_text(&count);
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
