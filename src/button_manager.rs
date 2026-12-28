//! Scene-tree command button subscription manager.
//! Collects descendant `GraphwarButton` nodes in pre-order and wires their press callbacks.

use super::{Gd, GraphwarButton, Node};
use std::cell::RefCell;
use std::rc::Rc;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::button_manager::*;

pub type Subscriber = Box<dyn FnMut(&str)>;

#[repr(C)]
pub struct ButtonManager {
    buttons: Vec<Gd<GraphwarButton>>,
    send: Subscriber,
}

impl ButtonManager {
    /// Include matched nodes and continue into their children.
    fn find_buttons(&mut self, root: Gd<Node>) {
        for child in root.get_children().iter_shared() {
            if let Ok(button) = child.clone().try_cast() {
                self.buttons.push(button);
            }
            self.find_buttons(child);
        }
    }

    /// Discovers all descendant buttons under `root` and subscribes each one to forward its command string.
    pub fn new(root: Gd<Node>, send: Subscriber) -> Rc<RefCell<Self>> {
        let manager = Rc::new(RefCell::new(Self {
            buttons: Vec::new(),
            send,
        }));
        manager.borrow_mut().find_buttons(root);
        for button in &mut manager.borrow_mut().buttons {
            let owner = Rc::clone(&manager);
            button
                .bind_mut()
                .add_pressed_callback(Box::new(move |command| {
                    (owner.borrow_mut().send)(command);
                }));
        }
        manager
    }

    #[cfg(any(test, not(feature = "player-build")))]
    pub fn wired_button_count(&self) -> usize {
        self.buttons.len()
    }

    /// Returns `(field_name, byte_offset, byte_size)` for layout truth verification.
    pub const fn field_layout() -> [(&'static str, usize, usize); 2] {
        use std::mem::{offset_of, size_of};
        [
            (
                "buttons",
                offset_of!(Self, buttons),
                size_of::<Vec<Gd<GraphwarButton>>>(),
            ),
            ("send", offset_of!(Self, send), size_of::<Subscriber>()),
        ]
    }
}
