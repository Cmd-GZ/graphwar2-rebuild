//! 函数输入按钮管理器。Linux ELF 上 0x3a2e10 GraphwarRootNode::ready 在
//! 0x3a399a 查找 PlayScreen，0x3a3a7d 调用 0x3f0270。普通 ButtonManager
//! 已在场景全树订阅，函数管理器追加第二个回调。两个 Rc 分开保存。
//!
//! 观测：0x3f00b0 只对后代做 GraphwarButton 的 owned_cast，命中后仍递归。
//! 0x3f0390 每颗按钮捕获一份强引用，按钮 +56 订阅表中的 vtable 为 0x954f98。
//! 其 +32 是 0x3f06b0，向输入框派发八种操作，或同步转给后端，或忽略。
//! bind_mut 附近的 assert_eq! 比较借用守卫中的值（例如 0x3f071a）。
//! 参见 tools/function_button_oracle.py 与 tools/function_button_live.py。

use crate::button_manager::{ButtonHandle, ButtonTree, Subscriber};
use std::cell::RefCell;
use std::rc::Rc;

/// 一个源级函数在两侧的落点。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Func {
    /// arm64 2.0.60 的源级真名。
    pub name: &'static str,
    /// arm64 2.0.60 地址。
    pub arm64: u32,
    /// arm64 字节数。
    pub arm64_len: u32,
    /// x86-64 目标的 ELF 虚地址。
    pub x86: Option<u32>,
    /// x86 字节数。
    pub x86_len: u32,
    /// 判据。
    pub how: &'static str,
}

/// 本模块 **3 个**源级函数（2.0.60 arm64 权威名单）。
pub const FUNCTIONS: [Func; 3] = [
    Func {
        name: "find_buttons",
        arm64: 0x0042_4494,
        arm64_len: 440,
        x86: Some(0x003f_00b0),
        x86_len: 448,
        how: "0x3f0270 中调用，类型注册及递归路径经原版 ELF 复核",
    },
    Func {
        name: "new",
        arm64: 0x0042_464c,
        arm64_len: 924,
        x86: Some(0x003f_0270),
        x86_len: 1088,
        how: "2 个 panic::Location 键 + 被调者 find_buttons / RawVec::grow_one / Box<dyn FnMut> drop glue；比值 1.18",
    },
    Func {
        name: "new::{{closure}}",
        arm64: 0x0042_49e8,
        arm64_len: 2040,
        x86: Some(0x003f_06b0),
        x86_len: 1936,
        how: "1 个 panic::Location 键 + 8 个 GraphwarFunctionInput 方法逐个相同；比值 0.95",
    },
];

/// `src/function_button_manager.rs` 的全部 `panic::Location`：**3 个**。
///
/// 字段：`(line, col, Location 结构体地址, 引用它的函数)`。
pub const LOCATIONS: [(u32, u32, u32, u32); 3] = [
    (28, 12, 0x0095_4fd8, 0x003f_0270),
    (30, 26, 0x0095_4fc0, 0x003f_0270),
    (33, 26, 0x0095_4ff0, 0x003f_06b0),
];

/// 闭包能分发到的 `GraphwarFunctionInput` 方法：`(方法名, arm64 地址, arm64 字节)`。
///
/// 这 8 条就是 `new::{{closure}}` 的**全部**游戏内被调者（穷举）。
pub const DISPATCH: [(&str, u32, u32); 8] = [
    ("clear", 0x0044_daec, 140),
    ("insert_text_at_caret", 0x0044_c9d8, 236),
    ("delete_token_at_caret", 0x0044_ccc0, 1368),
    ("delete_token_after_caret", 0x0044_d218, 2260),
    ("move_caret_left", 0x0044_b9c0, 1684),
    ("move_caret_right", 0x0044_c054, 2192),
    ("move_caret_home", 0x0044_b950, 112),
    ("move_caret_end", 0x0044_aa6c, 464),
];

/// 闭包里的 `assert_failed::<usize, usize>` 次数：**3**。
///
/// 真值（arm64）：`0x424fa4` / `0x425044` / `0x4250b4`。`new` 里另有 **1** 处（`0x42487c`），
/// 那个不属于闭包。
pub const CLOSURE_ASSERTS: usize = 3;

/// 唯一直接调用者为 GraphwarRootNode::ready（ELF vaddr）。
pub const ONLY_CALLER: u32 = 0x003a_2e10;

/// 两个管理器的子树遍历均调用这些 API。
pub const FIND_BUTTONS_API: [&str; 4] = [
    "Node::get_children_full",
    "AnyArray::len",
    "FromGodot::from_variant",
    "Gd::owned_cast",
];

/// 同一套编辑分发用于实际 Gd 与离线记录器，命令文本只在回调期间借用。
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

/// 观测：Rc<RefCell<_>> 分配 88 B。数据区 +0 Vec，+24 回调，+40 输入框 Gd。
#[repr(C)]
pub struct FunctionButtonManager<B, I> {
    buttons: Vec<B>,
    backend: Subscriber,
    input: I,
}

impl<B: ButtonHandle, I: FunctionButtonInput> FunctionButtonManager<B, I> {
    /// 0x3f00b0。0x3f0353 在管理器已分配并独占借用时传入载荷首址。
    /// 只检查后代，即使命中按钮也会继续遍历它的子节点。
    fn find_buttons(&mut self, root: impl ButtonTree<Button = B>) {
        root.for_each_child(|child| {
            if let Some(button) = child.as_button() {
                self.buttons.push(button);
            }
            self.find_buttons(child);
        });
    }

    /// 0x3f0270。先按先序遍历收集，再向每颗按钮追加一个捕获管理器的闭包。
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

    /// 0x3f06b0 new::{{closure}}。按原始 UTF-8 字节匹配，上一段按钮带 U+FE0E。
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

/// 按名字查一条 [`FUNCTIONS`]。
pub fn func(name: &str) -> Option<&'static Func> {
    FUNCTIONS.iter().find(|f| f.name == name)
}

/// 按方法名查 [`DISPATCH`]。
pub fn dispatch_target(method: &str) -> Option<(&'static str, u32, u32)> {
    DISPATCH.iter().copied().find(|(n, _, _)| *n == method)
}

/// x86 与 arm64 的字节数比值。
pub fn size_ratio(f: &Func) -> Option<f64> {
    f.x86.map(|_| f.x86_len as f64 / f.arm64_len as f64)
}
