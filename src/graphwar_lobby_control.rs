//! Multiplayer lobby controller toggling between local LAN and global room lists.

/// Scene node name for the local LAN lobby tab button.
pub const NODE_SHOW_LOCAL: &str = "ShowLocalButton";
/// Scene node name for the global lobby tab button.
pub const NODE_SHOW_GLOBAL: &str = "ShowGlobalButton";
/// Scene node name for the room list container.
pub const NODE_LAN_VBOX: &str = "GraphwarLanVBox";

/// Byte offset of the `ShowLocalButton` handle within the controller struct.
pub const SHOW_LOCAL_OFFSET: usize = 0x18;
/// Byte offset of the `ShowGlobalButton` handle within the controller struct.
pub const SHOW_GLOBAL_OFFSET: usize = 0x30;
/// Byte offset of the `GraphwarLanVBox` handle within the controller struct.
pub const LAN_VBOX_OFFSET: usize = 0x48;

/// Byte offset of the pressed-callback vector within `GraphwarButton`.
pub const BUTTON_CALLBACKS_OFFSET: usize = 0x48;
/// Byte stride of each room row entry in the room list map.
pub const LAN_ROW_STRIDE: usize = 0x30;

#[cfg(feature = "gdext-bindings")]
use {
    crate::graphwar_button::GraphwarButton,
    crate::graphwar_lan_vbox::GraphwarLanVBox,
    crate::graphwar_nodes::GraphwarNodes,
    crate::weak_caller::WeakCaller,
    godot::{classes::Node, prelude::*},
    std::{
        cell::RefCell,
        rc::{Rc, Weak},
    },
};

#[cfg(feature = "gdext-bindings")]
/// Binds the lobby tabs to the room list.
#[repr(C)]
pub struct GraphwarLobbyControl {
    self_weak: Weak<RefCell<Self>>,
    scope: Gd<Node>,
    show_local_btn: Gd<GraphwarButton>,
    show_global_btn: Gd<GraphwarButton>,
    lan_vbox: Gd<GraphwarLanVBox>,
}

#[cfg(feature = "gdext-bindings")]
impl GraphwarLobbyControl {
    pub fn new(scope: Gd<Node>) -> Rc<RefCell<Self>> {
        let mut local =
            GraphwarNodes::get_node_by_name::<GraphwarButton>(scope.clone(), NODE_SHOW_LOCAL)
                .unwrap();
        let mut global =
            GraphwarNodes::get_node_by_name::<GraphwarButton>(scope.clone(), NODE_SHOW_GLOBAL)
                .unwrap();
        let lan_vbox =
            GraphwarNodes::get_node_by_name::<GraphwarLanVBox>(scope.clone(), NODE_LAN_VBOX)
                .unwrap();
        let control = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                scope: scope.clone(),
                show_local_btn: local.clone(),
                show_global_btn: global.clone(),
                lan_vbox,
            })
        });

        let caller = control.borrow().self_weak.clone();
        local.bind_mut().add_pressed_callback(Box::new(move |_| {
            WeakCaller::call_0(caller.clone(), Self::show_local_button);
        }));
        let caller = control.borrow().self_weak.clone();
        global.bind_mut().add_pressed_callback(Box::new(move |_| {
            WeakCaller::call_0(caller.clone(), Self::show_global_button);
        }));
        control.borrow_mut().show_local_button();
        control
    }

    pub fn show_local_button(&mut self) {
        self.show_local_btn.set_pressed(true);
        self.show_global_btn.set_pressed(false);
        self.lan_vbox.bind_mut().set_room_source(false);
    }

    pub fn show_global_button(&mut self) {
        self.show_local_btn.set_pressed(false);
        self.show_global_btn.set_pressed(true);
        self.lan_vbox.bind_mut().set_room_source(true);
    }

    #[cfg(not(feature = "player-build"))]
    pub fn show_global(&self) -> bool {
        self.lan_vbox.bind().show_global()
    }

    #[cfg(not(feature = "player-build"))]
    pub fn lan_vbox(&self) -> Gd<GraphwarLanVBox> {
        self.lan_vbox.clone()
    }

    /// Returns `(field_name, byte_offset, byte_size)` for all 5 fields of this controller.
    pub const fn field_layout() -> [(&'static str, usize, usize); 5] {
        use std::mem::{offset_of, size_of};
        [
            (
                "self_weak",
                offset_of!(Self, self_weak),
                size_of::<Weak<RefCell<Self>>>(),
            ),
            ("scope", offset_of!(Self, scope), size_of::<Gd<Node>>()),
            (
                "show_local_btn",
                offset_of!(Self, show_local_btn),
                size_of::<Gd<GraphwarButton>>(),
            ),
            (
                "show_global_btn",
                offset_of!(Self, show_global_btn),
                size_of::<Gd<GraphwarButton>>(),
            ),
            (
                "lan_vbox",
                offset_of!(Self, lan_vbox),
                size_of::<Gd<GraphwarLanVBox>>(),
            ),
        ]
    }
}

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
const _: () = {
    use std::mem::{offset_of, size_of};
    let scope = size_of::<Gd<Node>>();
    let button = size_of::<Gd<GraphwarButton>>();
    assert!(offset_of!(GraphwarLobbyControl, self_weak) == 0);
    assert!(offset_of!(GraphwarLobbyControl, scope) == 8);
    assert!(offset_of!(GraphwarLobbyControl, show_local_btn) == 8 + scope);
    assert!(offset_of!(GraphwarLobbyControl, show_global_btn) == 8 + scope + button);
    assert!(offset_of!(GraphwarLobbyControl, lan_vbox) == 8 + scope + 2 * button);
    if !cfg!(debug_assertions) {
        assert!(scope == 16 && button == 24);
        assert!(size_of::<GraphwarLobbyControl>() == 96);
    }
};
