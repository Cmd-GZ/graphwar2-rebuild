//! Scene-tree command button subscription manager.
//! Collects descendant `GraphwarButton` nodes in pre-order and wires their press callbacks.

use std::cell::RefCell;
use std::rc::Rc;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::button_manager::*;

/// Abstraction over a scene-tree node hierarchy for pre-order button discovery.
pub trait ButtonTree: Sized {
    type Button: ButtonHandle;
    fn for_each_child(&self, visit: impl FnMut(Self));
    fn as_button(&self) -> Option<Self::Button>;
}

pub type Subscriber = Box<dyn FnMut(&str)>;

pub trait ButtonHandle: 'static {
    fn subscribe(&mut self, callback: impl FnMut(&str) + 'static);
}

#[repr(C)]
pub struct ButtonManager<B> {
    buttons: Vec<B>,
    send: Subscriber,
}

impl<B: ButtonHandle> ButtonManager<B> {
    /// Recursively collects descendant buttons in pre-order, descending through button subtrees as well.
    fn find_buttons(&mut self, root: impl ButtonTree<Button = B>) {
        root.for_each_child(|child| {
            if let Some(button) = child.as_button() {
                self.buttons.push(button);
            }
            self.find_buttons(child);
        });
    }

    /// Discovers all descendant buttons under `root` and subscribes each one to forward its command string.
    pub fn new(root: impl ButtonTree<Button = B>, send: Subscriber) -> Rc<RefCell<Self>> {
        let manager = Rc::new(RefCell::new(Self {
            buttons: Vec::new(),
            send,
        }));
        manager.borrow_mut().find_buttons(root);
        for button in &mut manager.borrow_mut().buttons {
            let owner = Rc::clone(&manager);
            button.subscribe(move |command| {
                (owner.borrow_mut().send)(command);
            });
        }
        manager
    }

    pub fn wired_button_count(&self) -> usize {
        self.buttons.len()
    }
}

impl<B> ButtonManager<B> {
    /// Returns `(field_name, byte_offset, byte_size)` for layout truth verification.
    pub const fn field_layout() -> [(&'static str, usize, usize); 2] {
        use std::mem::{offset_of, size_of};
        [
            ("buttons", offset_of!(Self, buttons), size_of::<Vec<B>>()),
            ("send", offset_of!(Self, send), size_of::<Subscriber>()),
        ]
    }
}

#[cfg(feature = "gdext-bindings")]
mod godot_host {
    use super::{ButtonHandle, ButtonTree};
    use crate::graphwar_button::GraphwarButton;
    use godot::classes::Node;
    use godot::prelude::*;

    impl ButtonTree for Gd<Node> {
        type Button = Gd<GraphwarButton>;

        fn for_each_child(&self, visit: impl FnMut(Self)) {
            self.get_children().iter_shared().for_each(visit);
        }

        fn as_button(&self) -> Option<Self::Button> {
            self.clone().try_cast().ok()
        }
    }

    impl ButtonHandle for Gd<GraphwarButton> {
        fn subscribe(&mut self, callback: impl FnMut(&str) + 'static) {
            self.bind_mut().add_pressed_callback(Box::new(callback));
        }
    }
}
