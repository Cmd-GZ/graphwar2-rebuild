//! Replace only the node tree and button handles. Both managers must do
//! their own discovery and leave an observable registration order.
use gw2_rebuild::button_manager::{ButtonHandle, ButtonManager, ButtonTree};
use gw2_rebuild::function_button_manager::{
    ButtonEdit, FunctionButtonInput, FunctionButtonManager,
};
use std::cell::RefCell;
use std::rc::Rc;

pub struct Node {
    name: &'static str,
    is_button: bool,
    children: Vec<Node>,
}

impl Node {
    pub fn leaf(name: &'static str, is_button: bool) -> Self {
        Self {
            name,
            is_button,
            children: Vec::new(),
        }
    }

    pub fn branch(name: &'static str, children: Vec<Node>) -> Self {
        Self {
            name,
            is_button: false,
            children,
        }
    }

    pub fn check_both(&self, expected: &[&str]) {
        let order = Rc::new(RefCell::new(Vec::new()));
        let root = Tree(self, order.clone());
        let all = ButtonManager::new(root.clone(), Box::new(|_| unreachable!()));
        assert_eq!(all.borrow().wired_button_count(), expected.len());
        assert_eq!(order.take(), expected);
        let keypad = FunctionButtonManager::new(root, NoInput, Box::new(|_| unreachable!()));
        assert_eq!(keypad.borrow().wired_button_count(), expected.len());
        assert_eq!(order.take(), expected);
    }
}

type Order = Rc<RefCell<Vec<&'static str>>>;

#[derive(Clone)]
struct Tree<'a>(&'a Node, Order);

struct Button(&'static str, Order);

impl ButtonTree for Tree<'_> {
    type Button = Button;
    fn for_each_child(&self, mut visit: impl FnMut(Self)) {
        for child in &self.0.children {
            visit(Tree(child, self.1.clone()));
        }
    }

    fn as_button(&self) -> Option<Self::Button> {
        self.0
            .is_button
            .then(|| Button(self.0.name, self.1.clone()))
    }
}

impl ButtonHandle for Button {
    fn subscribe(&mut self, _: impl FnMut(&str) + 'static) {
        self.1.borrow_mut().push(self.0);
    }
}

struct NoInput;
impl FunctionButtonInput for NoInput {
    fn edit(&mut self, _: ButtonEdit<'_>) {
        unreachable!()
    }
}
