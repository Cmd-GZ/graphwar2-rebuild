//! Substitute only the node API. Compile the production managers against it
//! so that the offline tree, registrations and input callbacks exercise the
//! same traversal and dispatch as the Godot scene.

use std::cell::{RefCell, RefMut};
use std::rc::Rc;

// A headless build already uses the mock handles in its top-level modules.
#[cfg(not(feature = "gdext-bindings"))]
pub use crate::{button_manager, function_button_manager};

#[cfg(feature = "gdext-bindings")]
#[path = "../../src/button_manager.rs"]
pub mod button_manager;
#[cfg(feature = "gdext-bindings")]
#[path = "../../src/function_button_manager.rs"]
pub mod function_button_manager;

use button_manager::Subscriber;

pub struct Gd<T>(Rc<RefCell<T>>);

impl<T> Clone for Gd<T> {
    fn clone(&self) -> Self {
        Self(self.0.clone())
    }
}

impl<T> Gd<T> {
    fn new(value: T) -> Self {
        Self(Rc::new(RefCell::new(value)))
    }

    pub(crate) fn bind_mut(&mut self) -> RefMut<'_, T> {
        self.0.borrow_mut()
    }
}

pub struct Node {
    children: Vec<Gd<Node>>,
    visit: Box<dyn Fn()>,
    button: Option<Gd<GraphwarButton>>,
}

impl Node {
    pub fn tree(
        children: Vec<Gd<Node>>,
        visit: impl Fn() + 'static,
        attach: Option<impl Fn(Subscriber) + 'static>,
    ) -> Gd<Self> {
        Gd::new(Self {
            children,
            visit: Box::new(visit),
            button: attach.map(|register| Gd::new(GraphwarButton(Box::new(register)))),
        })
    }
}

impl Gd<Node> {
    pub(crate) fn get_children(&self) -> Children {
        let node = self.0.borrow();
        (node.visit)();
        Children(node.children.clone())
    }

    pub(crate) fn try_cast(self) -> Result<Gd<GraphwarButton>, Self> {
        let button = self.0.borrow().button.clone();
        button.ok_or(self)
    }
}

pub(crate) struct Children(Vec<Gd<Node>>);

impl Children {
    pub(crate) fn iter_shared(self) -> impl Iterator<Item = Gd<Node>> {
        self.0.into_iter()
    }
}

pub struct GraphwarButton(Box<dyn Fn(Subscriber)>);

impl GraphwarButton {
    pub(crate) fn add_pressed_callback(&mut self, callback: Subscriber) {
        (self.0)(callback);
    }
}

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

pub struct GraphwarFunctionInput(Box<dyn FnMut(ButtonEdit<'_>)>);

impl GraphwarFunctionInput {
    pub fn record(edit: impl FnMut(ButtonEdit<'_>) + 'static) -> Gd<Self> {
        Gd::new(Self(Box::new(edit)))
    }

    pub(crate) fn clear(&mut self) {
        (self.0)(ButtonEdit::Clear);
    }
    pub(crate) fn insert_text_at_caret(&mut self, value: &str) {
        (self.0)(ButtonEdit::Insert(value));
    }
    pub(crate) fn delete_token_at_caret(&mut self) {
        (self.0)(ButtonEdit::DeleteAt);
    }
    pub(crate) fn delete_token_after_caret(&mut self) {
        (self.0)(ButtonEdit::DeleteAfter);
    }
    pub(crate) fn move_caret_left(&mut self) {
        (self.0)(ButtonEdit::Left);
    }
    pub(crate) fn move_caret_right(&mut self) {
        (self.0)(ButtonEdit::Right);
    }
    pub(crate) fn move_caret_home(&mut self) {
        (self.0)(ButtonEdit::Home);
    }
    pub(crate) fn move_caret_end(&mut self) {
        (self.0)(ButtonEdit::End);
    }
}
