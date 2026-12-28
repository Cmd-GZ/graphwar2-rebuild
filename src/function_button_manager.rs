//! Function input keypad button manager (`FunctionButtonManager`).
//! Traverses the play-screen button subtree and dispatches keypad edits or fire commands.

use super::{button_manager::Subscriber, Gd, GraphwarButton, GraphwarFunctionInput, Node};
use std::cell::RefCell;
use std::rc::Rc;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::function_button_manager::*;

#[repr(C)]
pub struct FunctionButtonManager {
    buttons: Vec<Gd<GraphwarButton>>,
    backend: Subscriber,
    input: Gd<GraphwarFunctionInput>,
}

impl FunctionButtonManager {
    /// Include matched nodes and continue into their children.
    fn find_buttons(&mut self, root: Gd<Node>) {
        for child in root.get_children().iter_shared() {
            if let Ok(button) = child.clone().try_cast() {
                self.buttons.push(button);
            }
            self.find_buttons(child);
        }
    }

    /// Discovers all descendant buttons under `root` and attaches the keypad dispatch callback.
    pub fn new(
        root: Gd<Node>,
        input: Gd<GraphwarFunctionInput>,
        backend: Subscriber,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new(RefCell::new(Self {
            buttons: Vec::new(),
            backend,
            input,
        }));
        manager.borrow_mut().find_buttons(root);
        for button in &mut manager.borrow_mut().buttons {
            let owner = Rc::clone(&manager);
            button
                .bind_mut()
                .add_pressed_callback(Box::new(move |command| {
                    owner.borrow_mut().on_button_pressed(command);
                }));
        }
        manager
    }

    fn on_button_pressed(&mut self, command: &str) {
        match command {
            "C" => self.input.bind_mut().clear(),
            "⌫" => self.input.bind_mut().delete_token_at_caret(),
            "⌦" => self.input.bind_mut().delete_token_after_caret(),
            "←" => self.input.bind_mut().move_caret_left(),
            "→" => self.input.bind_mut().move_caret_right(),
            "⇤" => self.input.bind_mut().move_caret_home(),
            "⇥" => self.input.bind_mut().move_caret_end(),
            "fire" => (self.backend)(command),
            "ask_exit_play"
            | "exit_play"
            | "play_pause"
            | "save_clip"
            | "save_screenshot"
            | "toggle_view_functions"
            | "toggle_names"
            | "toggle_chat"
            | "toggle_mute"
            | "⏮\u{fe0e}"
            | "⏭" => {}
            text => self.input.bind_mut().insert_text_at_caret(text),
        }
    }

    #[cfg(any(test, not(feature = "player-build")))]
    pub fn wired_button_count(&self) -> usize {
        self.buttons.len()
    }

    /// Returns `(field_name, byte_offset, byte_size)` for layout truth verification.
    pub const fn field_layout() -> [(&'static str, usize, usize); 3] {
        use std::mem::{offset_of, size_of};
        [
            (
                "buttons",
                offset_of!(Self, buttons),
                size_of::<Vec<Gd<GraphwarButton>>>(),
            ),
            (
                "backend",
                offset_of!(Self, backend),
                size_of::<Subscriber>(),
            ),
            (
                "input",
                offset_of!(Self, input),
                size_of::<Gd<GraphwarFunctionInput>>(),
            ),
        ]
    }
}
