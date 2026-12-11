//! 大厅控制器：`GraphwarLobbyControl`（一对互斥按钮 + LAN 列表的"清空"）。
//!
//! 本模块回答两件事：**这 1 个函数到底是"控制器"还是别的东西**（→ 3 个函数：
//! 一对互斥按钮 + 装配它们的 `new`，§1）、**它和 `lan_vbox` 怎么分工**（§3）。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律 **vaddr**（Ghidra = vaddr + `0x100000`）。
//!
//! ## 1. 函数清单（3 个；`docs/02` §18.1 的"1 个"只数了 `new`）
//!
//! | 函数 | x86 vaddr / 字节 | arm64 vaddr / 字节 | 源码行 | 职责 | 等级 |
//! |---|---|---|---|---|---|
//! | `new` | `0x3ef990` / 1760 | `0x423de4` / 1624 | 28/29/30/42/47/52 | 取 3 个节点 + 注册 2 个回调 + 立刻调一次 `show_local_button` | 逐位 |
//! | `show_local_button` | **已内联进 `new`（另有独立体）** | `0x4237e0` / 768 | — | 本地按钮按下：`set_pressed(true/false)` + `lan_vbox.set_room_source(false)` | 逐位 |
//! | `show_global_button` | **已内联进 `new`（另有独立体）** | `0x423ae0` / 772 | — | 全球按钮按下：`set_pressed(false/true)` + `lan_vbox.set_room_source(true)` | 逐位 |
//!
//! x86 侧 6 条 `panic::Location`（`:28:122/:29:124/:30:110/:42:37/:47:37/:52:23`）
//! **全部落在 `0x3ef990` 一个函数体内** ⇒ 两个 `show_*` 在 x86 上是内联的，
//! 这正是 `docs/02` §18.1 只数出 1 个方法的原因。arm64 未 strip，两个 `show_*`
//! 是独立符号（768 / 772 B，几乎同长 —— 因为两者只差"哪个按钮 `set_pressed(true)`"）。
//!
//! ## 2. `new` 做了什么（逐位）
//!
//! ```text
//! get_node_by_name("ShowLocalButton")            -> self + 0x18   ; 第三个参数 = 15
//! get_node_by_name("ShowGlobalButton")           -> self + 0x30   ; 第三个参数 = 16
//! get_node_by_name::<GraphwarLanVBox>("GraphwarLanVBox") -> self + 0x48
//! 按钮 A 的回调表 push(闭包 → show_local_button)   ; 闭包 0x42443c
//! 按钮 B 的回调表 push(闭包 → show_global_button)  ; 闭包 0x424468
//! show_local_button()                            ; 0x42413c，构造完立刻跑一次
//! ```
//!
//! 两个闭包都用 `adr x1, <方法>` + `b WeakCaller::call_`（`0x3d6cdc`）——
//! 与各 manager 的 `subscribe_to_event` 是**同一套弱引用派发**，但这里是
//! **按钮的回调表**而不是事件表：
//!
//! ```text
//! mov w0<len+1> ; str x10, [<button binding>+0x48]
//! add x8, x8, x24, lsl #4        ; 元素 16 字节
//! ```
//!
//! ⇒ 按钮对象里有一个 `Vec<Box<dyn FnMut(&str)>>`（`Box<dyn FnMut>` = 16 字节），
//! 偏移 `+0x48` —— 这就是 `graphwar_button` 的 `GraphwarButton` 自己的回调表，
//! **不是** Godot 的 `connect`（`new` 里没有任何 `connect`/信号名字符串）。
//!
//! ## 3. 两个 `show_*` 与 `lan_vbox` 的分工（逐位）
//!
//! `show_local_button`（`show_global_button` 完全镜像）：
//!
//! ```text
//! self+0x18 -> set_pressed(true)      ; BaseButton::set_pressed (ShowLocalButton)
//! self+0x30 -> set_pressed(false)     ; BaseButton::set_pressed (ShowGlobalButton)
//! self+0x48 -> bind_mut().set_room_source(false)
//!   if self.show_global != show_global {          ; +0x68 比较，同源时直接跳过不清空！
//!       self.show_global = show_global;
//!       self.rows.retain(|_, row| { row.queue_free(); false });  ; 步长 0x30
//!   }
//! ```
//!
//! ⇒ 分工：
//!
//! * `lobby_control` = **"我方"大厅的开关**：两个按钮互斥 + 调用 `GraphwarLanVBox::set_room_source(bool)`；
//! * `lan_vbox` = **列表本体**：它持有 `show_global: bool`（`+0x68`）与 `HashMap<SocketAddr, Gd<Node>>`（桶步长 `0x30`），
//!   `set_room_source` 在**源确实变化时**写 `+0x68` 并对每一行执行 `queue_free` 后清空，**重复点击同一源时保持现有行不动**（**逐位**：Windows 2.0.60 独立符号 `GraphwarLanVBox::set_room_source` 与 Linux/arm64 内联体逐指令一致）。
//! * `setup_control` 不属于本模块：本模块只处理"本地/全球"这一个开关，不管开局流程。
//!
//! ## 4. 未确定
//!
//! * 两个按钮回调收到的 `&str` 是什么（`FnMut(&str)` 的形状是逐位的，实参由
//!   `GraphwarButton` 的派发方决定，不在本模块）。
//! * 两个按钮的**图标/文本**：`docs/112` §8 记过"设文本/图标（推断）"；
//!   在 Linux / Windows / arm64 上**只看到** `set_pressed`，没有任何 `set_text`/`set_texture` 调用
//!   ⇒ 该推断**降级为未观测**。

/// 节点名：本地大厅按钮。
pub const NODE_SHOW_LOCAL: &str = "ShowLocalButton";
/// 节点名：全球大厅按钮。
pub const NODE_SHOW_GLOBAL: &str = "ShowGlobalButton";
/// 节点名：LAN 列表容器。
pub const NODE_LAN_VBOX: &str = "GraphwarLanVBox";

/// `ShowLocalButton` 在 `self` 里的偏移。
pub const SHOW_LOCAL_OFFSET: usize = 0x18;
/// `ShowGlobalButton` 在 `self` 里的偏移。
pub const SHOW_GLOBAL_OFFSET: usize = 0x30;
/// `GraphwarLanVBox` 在 `self` 里的偏移。
pub const LAN_VBOX_OFFSET: usize = 0x48;

/// 按钮回调表在按钮对象里的偏移（`Vec<Box<dyn FnMut(&str)>>`，元素 16 字节）。
pub const BUTTON_CALLBACKS_OFFSET: usize = 0x48;
/// LAN 列表行的步长（`mov w9, #0x30`）。
pub const LAN_ROW_STRIDE: usize = 0x30;

/// 一对互斥按钮的 `pressed` 状态（原版是 `BaseButton::set_pressed` 的两个布尔）。
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct LobbyButtons {
    /// `ShowLocalButton.pressed`（`self + 0x18`）。
    pub show_local_pressed: bool,
    /// `ShowGlobalButton.pressed`（`self + 0x30`）。
    pub show_global_pressed: bool,
}

/// Godot 宿主桥接 trait：供 Wave 2B/3 将 [`GraphwarLobbyControl`] 挂载到真实
/// `lan_lobby.tscn` 节点树上（不依赖本 crate 其它模块，保持 `#[path]` 独立可编译）。
pub trait LobbyControlHost {
    /// 往 `ShowLocalButton` 的回调表注册 `show_local_button` 闭包。
    fn register_show_local_callback(&mut self);
    /// 往 `ShowGlobalButton` 的回调表注册 `show_global_button` 闭包。
    fn register_show_global_callback(&mut self);
    /// 调用 `ShowLocalButton` 的 `BaseButton::set_pressed(pressed)`。
    fn set_show_local_pressed(&mut self, pressed: bool);
    /// 调用 `ShowGlobalButton` 的 `BaseButton::set_pressed(pressed)`。
    fn set_show_global_pressed(&mut self, pressed: bool);
    /// 调用 `GraphwarLanVBox::set_room_source(show_global)`：
    /// 仅当 `show_global` 发生变化时更新标志并对现有行 `queue_free` 后清空。
    fn set_lan_vbox_room_source(&mut self, show_global: bool);
}

/// `GraphwarLobbyControl` 的可判定状态。
///
/// 原版三个字段都是 `Gd<...>`（`+0x18` `ShowLocalButton`、`+0x30` `ShowGlobalButton`、
/// `+0x48` `GraphwarLanVBox`）；这里同步追踪 `buttons`、`show_global` 与模拟行列表 `lan_rows`，
/// 并通过 [`LobbyControlHost`] 驱动真实 Godot 控件或测试桩。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct GraphwarLobbyControl {
    /// 两个按钮的 `pressed` 状态。
    pub buttons: LobbyButtons,
    /// `GraphwarLanVBox` 当前的 `show_global` 标志（`+0x68`；初值 `false` = Local）。
    pub show_global: bool,
    /// `GraphwarLanVBox` 里的行（`set_room_source` 切源变化时按 id 释放）。
    pub lan_rows: Vec<u32>,
}

impl GraphwarLobbyControl {
    /// `new`：装配（取节点 + 注册回调）之后**立刻**执行一次 `show_local_button`。
    ///
    /// 原版构造末尾直接调用 `show_local_button`，即"默认停在 Local 源"。
    pub fn new() -> Self {
        let mut me = Self::default();
        me.show_local_button();
        me
    }

    /// 宿主驱动版 `new`（**逐位**）：
    /// 1. 向 `ShowLocalButton` 注册 `show_local_button` 回调；
    /// 2. 向 `ShowGlobalButton` 注册 `show_global_button` 回调；
    /// 3. 立即调用一次 [`Self::show_local_button_with_host`]。
    pub fn new_with_host<H: LobbyControlHost>(host: &mut H) -> Self {
        let mut me = Self::default();
        host.register_show_local_callback();
        host.register_show_global_callback();
        me.show_local_button_with_host(host);
        me
    }

    /// `show_local_button`（**逐位**）：
    /// `ShowLocalButton.set_pressed(true)` → `ShowGlobalButton.set_pressed(false)` →
    /// `lan_vbox.set_room_source(false)`（仅当先前为 Global 源时才 `queue_free` 清空行）。
    pub fn show_local_button(&mut self) -> Vec<u32> {
        self.buttons.show_local_pressed = true;
        self.buttons.show_global_pressed = false;
        self.set_lan_room_source(false)
    }

    /// 宿主驱动版 `show_local_button`（**逐位**）：严格按原版顺序调用宿主接口。
    pub fn show_local_button_with_host<H: LobbyControlHost>(&mut self, host: &mut H) -> Vec<u32> {
        self.buttons.show_local_pressed = true;
        host.set_show_local_pressed(true);
        self.buttons.show_global_pressed = false;
        host.set_show_global_pressed(false);
        host.set_lan_vbox_room_source(false);
        self.set_lan_room_source(false)
    }

    /// `show_global_button`（**逐位**）：
    /// `ShowLocalButton.set_pressed(false)` → `ShowGlobalButton.set_pressed(true)` →
    /// `lan_vbox.set_room_source(true)`（仅当先前为 Local 源时才 `queue_free` 清空行）。
    pub fn show_global_button(&mut self) -> Vec<u32> {
        self.buttons.show_local_pressed = false;
        self.buttons.show_global_pressed = true;
        self.set_lan_room_source(true)
    }

    /// 宿主驱动版 `show_global_button`（**逐位**）：严格按原版顺序调用宿主接口。
    pub fn show_global_button_with_host<H: LobbyControlHost>(&mut self, host: &mut H) -> Vec<u32> {
        self.buttons.show_local_pressed = false;
        host.set_show_local_pressed(false);
        self.buttons.show_global_pressed = true;
        host.set_show_global_pressed(true);
        host.set_lan_vbox_room_source(true);
        self.set_lan_room_source(true)
    }

    /// 镜像 `GraphwarLanVBox::set_room_source(show_global: bool)`（**逐位**）：
    /// 仅当 `show_global` 发生变化时更新标志并清空 `lan_rows`，同源重复点击不清空现有行。
    pub fn set_lan_room_source(&mut self, show_global: bool) -> Vec<u32> {
        if self.show_global == show_global {
            return Vec::new();
        }
        self.show_global = show_global;
        self.clear_lan_list()
    }

    /// 当前对应的 `GraphwarLanVBox` 源标志（`false` = Local，`true` = Global）。
    pub fn show_global(&self) -> bool {
        self.show_global
    }

    /// 无条件清空并释放 `lan_rows`（供 `set_lan_room_source` 在切源时调用）。
    pub fn clear_lan_list(&mut self) -> Vec<u32> {
        std::mem::take(&mut self.lan_rows)
    }

    /// 往 LAN 列表里加一行（由 `lan_vbox` 负责调用；本模块只保证清空语义可断言）。
    pub fn push_lan_row(&mut self, row_id: u32) {
        self.lan_rows.push(row_id);
    }

    /// `new` 注册的那两个回调的方法名（`FnMut(&str)`，见模块文档 §2）。
    pub const CALLBACKS: [(&'static str, &'static str); 2] = [
        (NODE_SHOW_LOCAL, "show_local_button"),
        (NODE_SHOW_GLOBAL, "show_global_button"),
    ];
}

#[cfg(test)]
mod inline_tests {
    use super::*;

    #[test]
    fn new_starts_on_local_and_clears() {
        let me = GraphwarLobbyControl::new();
        assert_eq!(
            me.buttons,
            LobbyButtons { show_local_pressed: true, show_global_pressed: false }
        );
        assert!(me.lan_rows.is_empty());
    }

    #[test]
    fn toggle_is_exclusive_and_frees_rows() {
        let mut me = GraphwarLobbyControl::new();
        me.push_lan_row(11);
        me.push_lan_row(12);
        let freed = me.show_global_button();
        assert_eq!(freed, vec![11, 12]);
        assert_eq!(
            me.buttons,
            LobbyButtons { show_local_pressed: false, show_global_pressed: true }
        );
        assert!(me.lan_rows.is_empty(), "清空后列表必须为空");
        // 再按本地：没有行可释放。
        assert!(me.show_local_button().is_empty());
    }
}

#[cfg(feature = "gdext-bindings")]
pub mod godot_host {
    use std::cell::RefCell;
    use std::rc::Rc;

    use godot::classes::Node;
    use godot::prelude::*;

    use super::{
        GraphwarLobbyControl, LobbyControlHost, NODE_LAN_VBOX, NODE_SHOW_GLOBAL, NODE_SHOW_LOCAL,
    };
    use crate::graphwar_button::GraphwarButton;
    use crate::graphwar_lan_vbox::GraphwarLanVBox;

    struct GodotLobbyAdapter<'a> {
        show_local_btn: &'a mut Gd<GraphwarButton>,
        show_global_btn: &'a mut Gd<GraphwarButton>,
        lan_vbox: &'a mut Gd<GraphwarLanVBox>,
        local_registered: bool,
        global_registered: bool,
    }

    impl LobbyControlHost for GodotLobbyAdapter<'_> {
        fn register_show_local_callback(&mut self) {
            self.local_registered = true;
        }

        fn register_show_global_callback(&mut self) {
            self.global_registered = true;
        }

        fn set_show_local_pressed(&mut self, pressed: bool) {
            self.show_local_btn.set_pressed(pressed);
        }

        fn set_show_global_pressed(&mut self, pressed: bool) {
            self.show_global_btn.set_pressed(pressed);
        }

        fn set_lan_vbox_room_source(&mut self, show_global: bool) {
            let _ = self.lan_vbox.bind_mut().set_room_source_live(show_global);
        }
    }

    /// 挂在真实 `lan_lobby.tscn` 节点树上的实时 `GraphwarLobbyControl` 控制器。
    pub struct LiveLobbyControl {
        core: GraphwarLobbyControl,
        show_local_btn: Gd<GraphwarButton>,
        show_global_btn: Gd<GraphwarButton>,
        lan_vbox: Gd<GraphwarLanVBox>,
    }

    impl LiveLobbyControl {
        /// 查找 `ShowLocalButton`、`ShowGlobalButton`、`GraphwarLanVBox`，
        /// 往两枚按钮的原版回调表注册弱引用闭包，并按原版 `new` 约定立即调用一次 `show_local_button`。
        pub fn mount(root_scope: &Gd<Node>) -> Option<Rc<RefCell<Self>>> {
            let show_local_btn = root_scope
                .find_child_ex(NODE_SHOW_LOCAL)
                .recursive(true)
                .owned(false)
                .done()?
                .try_cast::<GraphwarButton>()
                .ok()?;
            let show_global_btn = root_scope
                .find_child_ex(NODE_SHOW_GLOBAL)
                .recursive(true)
                .owned(false)
                .done()?
                .try_cast::<GraphwarButton>()
                .ok()?;
            let lan_vbox = root_scope
                .find_child_ex(NODE_LAN_VBOX)
                .recursive(true)
                .owned(false)
                .done()?
                .try_cast::<GraphwarLanVBox>()
                .ok()?;

            let ctrl = Rc::new(RefCell::new(Self {
                core: GraphwarLobbyControl::default(),
                show_local_btn: show_local_btn.clone(),
                show_global_btn: show_global_btn.clone(),
                lan_vbox,
            }));

            let weak_local = Rc::downgrade(&ctrl);
            let mut local_btn_handle = show_local_btn;
            local_btn_handle.bind_mut().push_subscriber(Box::new(move |_text: &str| {
                if let Some(rc) = weak_local.upgrade() {
                    if let Ok(mut guard) = rc.try_borrow_mut() {
                        guard.show_local_button();
                    }
                }
            }));

            let weak_global = Rc::downgrade(&ctrl);
            let mut global_btn_handle = show_global_btn;
            global_btn_handle.bind_mut().push_subscriber(Box::new(move |_text: &str| {
                if let Some(rc) = weak_global.upgrade() {
                    if let Ok(mut guard) = rc.try_borrow_mut() {
                        guard.show_global_button();
                    }
                }
            }));

            ctrl.borrow_mut().show_local_button();
            Some(ctrl)
        }

        /// 对应原版 `show_local_button`：互斥选中 Local 并切 `GraphwarLanVBox` 至 LAN 源。
        pub fn show_local_button(&mut self) {
            let mut adapter = GodotLobbyAdapter {
                show_local_btn: &mut self.show_local_btn,
                show_global_btn: &mut self.show_global_btn,
                lan_vbox: &mut self.lan_vbox,
                local_registered: true,
                global_registered: true,
            };
            let _ = self.core.show_local_button_with_host(&mut adapter);
        }

        /// 对应原版 `show_global_button`：互斥选中 Global 并切 `GraphwarLanVBox` 至 Broker 源。
        pub fn show_global_button(&mut self) {
            let mut adapter = GodotLobbyAdapter {
                show_local_btn: &mut self.show_local_btn,
                show_global_btn: &mut self.show_global_btn,
                lan_vbox: &mut self.lan_vbox,
                local_registered: true,
                global_registered: true,
            };
            let _ = self.core.show_global_button_with_host(&mut adapter);
        }

        /// 返回当前源标志（`false` = Local，`true` = Global）。
        pub fn show_global(&self) -> bool {
            self.core.show_global()
        }

        /// 取得挂载的 `GraphwarLanVBox` 句柄（供后端绑定与清理使用）。
        pub fn lan_vbox(&self) -> Gd<GraphwarLanVBox> {
            self.lan_vbox.clone()
        }
    }
}
