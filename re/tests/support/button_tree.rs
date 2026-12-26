//! Replace only the node tree and button handles. Both managers must do
//! their own discovery and leave an observable registration order.
#[cfg(not(feature = "player-build"))]
use gw2_rebuild::_scaffold::button_scene;
#[cfg(feature = "player-build")]
#[allow(dead_code)]
#[path = "../../scaffold/button_scene.rs"]
mod button_scene;
use button_scene::{
    button_manager::ButtonManager, function_button_manager::FunctionButtonManager,
    Gd, GraphwarFunctionInput, Node as Host,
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
        let root = self.build(&order);
        let all = ButtonManager::new(root.clone(), Box::new(|_| unreachable!()));
        assert_eq!(all.borrow().wired_button_count(), expected.len());
        assert_eq!(order.take(), expected);
        let keypad = FunctionButtonManager::new(
            root,
            GraphwarFunctionInput::record(|_| unreachable!()),
            Box::new(|_| unreachable!()),
        );
        assert_eq!(keypad.borrow().wired_button_count(), expected.len());
        assert_eq!(order.take(), expected);
    }

    fn build(&self, order: &Rc<RefCell<Vec<&'static str>>>) -> Gd<Host> {
        let children = self.children.iter().map(|c| c.build(order)).collect();
        let log = order.clone();
        let name = self.name;
        let attach = self.is_button.then_some(move |_| log.borrow_mut().push(name));
        Host::tree(children, || {}, attach)
    }
}
