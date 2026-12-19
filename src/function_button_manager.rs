//! Function input keypad button manager (`FunctionButtonManager`).
//! Traverses the play-screen button subtree and dispatches keypad edits or fire commands.

use crate::button_manager::{ButtonHandle, ButtonTree, Subscriber};
use std::cell::RefCell;
use std::rc::Rc;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::function_button_manager::*;

/// Editing operation dispatched from an on-screen keypad button to `GraphwarFunctionInput`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ButtonEdit<'a> {
    Clear,
    Insert(&'a str),
    DeleteAt,
    DeleteAfter,
    Left,
    Right,
    Home,
    End,
}

pub trait FunctionButtonInput: 'static {
    fn edit(&mut self, operation: ButtonEdit<'_>);
}

/// Binds every `GraphwarButton` descendant of the play screen to the function input widget.
#[repr(C)]
pub struct FunctionButtonManager<B, I> {
    buttons: Vec<B>,
    backend: Subscriber,
    input: I,
}

impl<B: ButtonHandle, I: FunctionButtonInput> FunctionButtonManager<B, I> {
    /// Collects descendant buttons in pre-order, recursing even into matched button nodes.
    fn find_buttons(&mut self, root: impl ButtonTree<Button = B>) {
        root.for_each_child(|child| {
            if let Some(button) = child.as_button() {
                self.buttons.push(button);
            }
            self.find_buttons(child);
        });
    }

    /// Discovers all descendant buttons under `root` and attaches the keypad dispatch callback.
    pub fn new(
        root: impl ButtonTree<Button = B>,
        input: I,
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
            button.subscribe(Box::new(move |command| {
                owner.borrow_mut().on_button_pressed(command);
            }));
        }
        manager
    }

    /// Routes keypad editing commands to `input`, forwards `"fire"` to `backend`, and ignores non-keypad actions.
    fn on_button_pressed(&mut self, command: &str) {
        let edit = match command {
            "C" => ButtonEdit::Clear,
            "⌫" => ButtonEdit::DeleteAt,
            "⌦" => ButtonEdit::DeleteAfter,
            "←" => ButtonEdit::Left,
            "→" => ButtonEdit::Right,
            "⇤" => ButtonEdit::Home,
            "⇥" => ButtonEdit::End,
            "fire" => return (self.backend)(command),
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
            | "⏭" => return,
            text => ButtonEdit::Insert(text),
        };
        self.input.edit(edit);
    }

    pub fn wired_button_count(&self) -> usize {
        self.buttons.len()
    }
}

impl<B, I> FunctionButtonManager<B, I> {
    /// Returns `(field_name, byte_offset, byte_size)` for layout truth verification.
    pub const fn field_layout() -> [(&'static str, usize, usize); 3] {
        use std::mem::{offset_of, size_of};
        [
            ("buttons", offset_of!(Self, buttons), size_of::<Vec<B>>()),
            ("backend", offset_of!(Self, backend), size_of::<Subscriber>()),
            ("input", offset_of!(Self, input), size_of::<I>()),
        ]
    }
}
