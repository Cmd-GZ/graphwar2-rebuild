//! 对全树的 GraphwarButton 订阅普通命令。两个管理器均由 GraphwarRootNode::ready
//! 装配，0x3a36b5..0x3a3936 是内联的普通管理器，随后在 0x3a3a7d 调用
//! FunctionButtonManager::new。指针分别写到根节点 +0x16b8 和 +0x16c0。
//!
//! 观测：0x3a37be 调用 find_buttons，0x3a38ab 将 vtable 0x951608 放入按钮。
//! +24 的 FnOnce (0x3b70b0) 在派发后释放捕获的 Rc，+32 的 FnMut (0x3aae60)
//! 借用后继续保留。两者都转调管理器的回调，根节点安装的是 0x3a5660。
//! 0x3a56de 把字符串副本写入命令通道。见 tools/function_button_oracle.py。

use std::cell::RefCell;
use std::rc::Rc;

/// 一个源级函数在两侧的落点。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Func {
    /// arm64 2.0.60 的源级真名（`None` = 该臂无独立符号，被内联了）。
    pub name: Option<&'static str>,
    /// arm64 2.0.60 地址（`None` = arm64 侧也没有独立符号）。
    pub arm64: Option<u32>,
    /// arm64 字节数。
    pub arm64_len: u32,
    /// x86-64 目标的 ELF 虚地址。
    pub x86: Option<u32>,
    /// x86 字节数。
    pub x86_len: u32,
    /// 判据。
    pub how: &'static str,
}

/// 本模块的 3 条落点。
pub const FUNCTIONS: [Func; 3] = [
    Func {
        name: Some("find_buttons"),
        arm64: Some(0x003a_1a6c),
        arm64_len: 440,
        x86: Some(0x003a_aca0),
        x86_len: 448,
        how: "0x3a37be 直调，递归访问与 GraphwarButton 类型检查经 ELF 复核",
    },
    Func {
        name: Some("new"),
        arm64: None,
        arm64_len: 0,
        x86: None,
        x86_len: 0,
        how: "panic::Location 24:12/26:26 均在 GraphwarRootNode::ready 内联段",
    },
    Func {
        name: Some("new::{{closure}}"),
        arm64: Some(0x003a_1c24),
        arm64_len: 96,
        x86: Some(0x003a_ae60),
        x86_len: 64,
        how: "0x951608 + 32 = FnMut，+24 = 0x3b70b0 FnOnce",
    },
];

/// `src/button_manager.rs` 的全部 `panic::Location`：**3 个**。
///
/// 字段：`(line, col, Location 结构体地址, 引用它的函数)`。
pub const LOCATIONS: [(u32, u32, u32, u32); 3] = [
    (24, 12, 0x0095_1648, 0x003a_2e10),
    (26, 26, 0x0095_1630, 0x003a_2e10),
    (29, 26, 0x0095_1660, 0x003a_ae60),
];

/// `:29:26` 那个 Location 还出现在第二个函数里（同一个槽）。
pub const LOCATION_29_SECOND_FUNCTION: u32 = 0x003b_70b0;

/// 包含内联构造段的 GraphwarRootNode::ready。
pub const NEW_CALLER: u32 = 0x003a_2e10;

/// 同一 ready 中随后调用的函数按钮管理器构造函数。
pub const FUNCTION_BUTTON_MANAGER_NEW: u32 = 0x003f_0270;

/// `find_buttons` 这一族在两侧的**单态化份数**：2（`ButtonManager` 与 `FunctionButtonManager` 各一份）。
pub const FIND_BUTTONS_MONOMORPHIZATIONS: usize = 2;

/// 两份 `find_buttons` 的对应地址（arm64）。
pub const FIND_BUTTONS_PAIRS: [(u32, &str); 2] = [
    (0x003a_1a6c, "button_manager"),
    (0x0042_4494, "function_button_manager"),
];

/// 按模块名取那份 `find_buttons` 的 arm64 地址（两处单态化）。
pub fn find_buttons_arm64(module: &str) -> Option<u32> {
    FIND_BUTTONS_PAIRS
        .iter()
        .find(|(_, m)| *m == module)
        .map(|(a, _)| *a)
}

/// 一棵极小的节点树 —— 只为了把 `find_buttons` 的行为写成可测的纯逻辑。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Node {
    /// 节点名。
    pub name: &'static str,
    /// 是不是按钮。
    pub is_button: bool,
    /// 子节点。
    pub children: Vec<Node>,
}

impl Node {
    /// 叶子。
    pub fn leaf(name: &'static str, is_button: bool) -> Self {
        Self {
            name,
            is_button,
            children: Vec::new(),
        }
    }

    /// 带子节点。
    pub fn branch(name: &'static str, children: Vec<Node>) -> Self {
        Self {
            name,
            is_button: false,
            children,
        }
    }
}

/// `find_buttons` 的纯逻辑等价物：**深度优先、先序**收集按钮名。
///
/// 与本模块的兄弟实现（`function_button_manager::find_buttons`）**必须是同一个算法** ——
/// 两侧的机器码逐被调者相同，只是类型参数不同。
pub fn find_buttons<'a>(node: &'a Node, out: &mut Vec<&'a str>) {
    for c in &node.children {
        if c.is_button {
            out.push(c.name);
        }
        find_buttons(c, out);
    }
}

/// 按名字查一条。
pub fn func(name: &str) -> Option<&'static Func> {
    FUNCTIONS.iter().find(|f| f.name == Some(name))
}

/// 按 x86 虚地址查一条。
pub fn by_x86(addr: u32) -> Option<&'static Func> {
    FUNCTIONS.iter().find(|f| f.x86 == Some(addr))
}

/// x86 与 arm64 的字节数比值（arm64 无符号时 `None` —— 比值闸不适用）。
pub fn size_ratio(f: &Func) -> Option<f64> {
    match (f.x86, f.arm64) {
        (Some(_), Some(_)) => Some(f.x86_len as f64 / f.arm64_len as f64),
        _ => None,
    }
}

/// Godot 的子节点列表与 owned_cast。测试可替换节点句柄，递归仍由管理器执行。
pub trait ButtonTree: Sized {
    type Button: ButtonHandle;
    fn for_each_child(&self, visit: impl FnMut(Self));
    fn as_button(&self) -> Option<Self::Button>;
}

pub type Subscriber = Box<dyn FnMut(&str)>;

pub trait ButtonHandle: 'static {
    fn subscribe(&mut self, callback: Subscriber);
}

/// 0x3aaca0 与 0x3f00b0 均先判断子节点，再无条件访问其子树。根自身不参与 cast。
pub(crate) fn collect_buttons<N: ButtonTree>(node: N, out: &mut Vec<N::Button>) {
    node.for_each_child(|child| {
        if let Some(button) = child.as_button() {
            out.push(button);
        }
        collect_buttons(child, out);
    });
}

#[repr(C)]
pub struct ButtonManager<B> {
    buttons: Vec<B>,
    send: Subscriber,
}

impl<B: ButtonHandle> ButtonManager<B> {
    pub fn find_buttons(root: impl ButtonTree<Button = B>) -> Vec<B> {
        let mut buttons = Vec::new();
        collect_buttons(root, &mut buttons);
        buttons
    }

    /// GraphwarRootNode::ready 内联段 0x3a36b5。先完整收集，再按相同顺序追加订阅。
    pub fn new(root: impl ButtonTree<Button = B>, send: Subscriber) -> Rc<RefCell<Self>> {
        let manager = Rc::new(RefCell::new(Self {
            buttons: Self::find_buttons(root),
            send,
        }));
        for button in &mut manager.borrow_mut().buttons {
            let owner = Rc::clone(&manager);
            button.subscribe(Box::new(move |command| {
                (owner.borrow_mut().send)(command);
            }));
        }
        manager
    }

    pub fn wired_button_count(&self) -> usize {
        self.buttons.len()
    }
}

#[cfg(feature = "gdext-bindings")]
mod godot_host {
    use super::{ButtonHandle, ButtonTree, Subscriber};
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
        fn subscribe(&mut self, callback: Subscriber) {
            self.bind_mut().push_subscriber(callback);
        }
    }
}
