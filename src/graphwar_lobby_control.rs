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

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::weak_caller::WeakCaller;

/// Host abstraction over scene-tree lookup, button callbacks, and room-list source switching.
pub trait LobbyControlHost: Clone + 'static {
    type Button: Clone;
    type List: Clone;

    fn find_button(&self, name: &str) -> Option<Self::Button>;
    fn find_list(&self, name: &str) -> Option<Self::List>;
    fn register(button: &mut Self::Button, callback: Box<dyn FnMut(&str)>);
    fn set_pressed(button: &mut Self::Button, pressed: bool);
    fn set_room_source(list: &mut Self::List, global: bool);
    fn show_global(list: &Self::List) -> bool;
}

/// Controller binding the local and global tab buttons to [`crate::graphwar_lan_vbox::GraphwarLanVBox`].
#[repr(C)]
pub struct GraphwarLobbyControl<H: LobbyControlHost> {
    self_weak: Weak<RefCell<Self>>,
    scope: H,
    show_local_btn: H::Button,
    show_global_btn: H::Button,
    lan_vbox: H::List,
}

impl<H: LobbyControlHost> GraphwarLobbyControl<H> {
    /// Looks up the lobby buttons and room list, wires button callbacks, and selects the local tab.
    pub fn new(scope: H) -> Option<Rc<RefCell<Self>>> {
        let mut local = scope.find_button(NODE_SHOW_LOCAL)?;
        let mut global = scope.find_button(NODE_SHOW_GLOBAL)?;
        let lan_vbox = scope.find_list(NODE_LAN_VBOX)?;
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
        H::register(
            &mut local,
            Box::new(move |_| {
                WeakCaller::call_0(caller.clone(), Self::show_local_button);
            }),
        );
        let caller = control.borrow().self_weak.clone();
        H::register(
            &mut global,
            Box::new(move |_| {
                WeakCaller::call_0(caller.clone(), Self::show_global_button);
            }),
        );
        control.borrow_mut().show_local_button();
        Some(control)
    }

    /// Activates the local LAN room tab and updates button toggle states.
    pub fn show_local_button(&mut self) {
        H::set_pressed(&mut self.show_local_btn, true);
        H::set_pressed(&mut self.show_global_btn, false);
        H::set_room_source(&mut self.lan_vbox, false);
    }

    /// Activates the global server room tab and updates button toggle states.
    pub fn show_global_button(&mut self) {
        H::set_pressed(&mut self.show_local_btn, false);
        H::set_pressed(&mut self.show_global_btn, true);
        H::set_room_source(&mut self.lan_vbox, true);
    }

    pub fn show_global(&self) -> bool {
        H::show_global(&self.lan_vbox)
    }

    pub fn lan_vbox(&self) -> H::List {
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
            ("scope", offset_of!(Self, scope), size_of::<H>()),
            (
                "show_local_btn",
                offset_of!(Self, show_local_btn),
                size_of::<H::Button>(),
            ),
            (
                "show_global_btn",
                offset_of!(Self, show_global_btn),
                size_of::<H::Button>(),
            ),
            ("lan_vbox", offset_of!(Self, lan_vbox), size_of::<H::List>()),
        ]
    }
}

#[cfg(feature = "gdext-bindings")]
pub mod godot_host {
    use godot::classes::Node;
    use godot::prelude::*;

    use super::{GraphwarLobbyControl, LobbyControlHost};
    use crate::graphwar_button::GraphwarButton;
    use crate::graphwar_lan_vbox::GraphwarLanVBox;
    use crate::graphwar_nodes::GraphwarNodes;

    pub type LiveLobbyControl = GraphwarLobbyControl<Gd<Node>>;

    #[cfg(target_pointer_width = "64")]
    const _: () = {
        use std::mem::{offset_of, size_of};
        let scope = size_of::<Gd<Node>>();
        let button = size_of::<Gd<GraphwarButton>>();
        assert!(offset_of!(LiveLobbyControl, self_weak) == 0);
        assert!(offset_of!(LiveLobbyControl, scope) == 8);
        assert!(offset_of!(LiveLobbyControl, show_local_btn) == 8 + scope);
        assert!(offset_of!(LiveLobbyControl, show_global_btn) == 8 + scope + button);
        assert!(offset_of!(LiveLobbyControl, lan_vbox) == 8 + scope + 2 * button);
        if !cfg!(debug_assertions) {
            assert!(scope == 16 && button == 24);
            assert!(size_of::<LiveLobbyControl>() == 96);
        }
    };

    impl LobbyControlHost for Gd<Node> {
        type Button = Gd<GraphwarButton>;
        type List = Gd<GraphwarLanVBox>;

        fn find_button(&self, name: &str) -> Option<Self::Button> {
            GraphwarNodes::get_node_by_name(self.clone(), name)
        }

        fn find_list(&self, name: &str) -> Option<Self::List> {
            GraphwarNodes::get_node_by_name(self.clone(), name)
        }

        fn register(button: &mut Self::Button, callback: Box<dyn FnMut(&str)>) {
            button.bind_mut().add_pressed_callback(callback);
        }

        fn set_pressed(button: &mut Self::Button, pressed: bool) {
            button.set_pressed(pressed);
        }

        fn set_room_source(list: &mut Self::List, global: bool) {
            list.bind_mut().set_room_source(global);
        }

        fn show_global(list: &Self::List) -> bool {
            list.bind().show_global()
        }
    }
}
