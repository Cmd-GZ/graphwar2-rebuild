//! `graphwar_root_node.rs` —— 主场景节点（原版 **23 个可归属函数**，`fixtures/module_funcs.tsv`）。
//!
//! # 这个模块是什么
//!
//! 原版的 `GraphwarRootNode` 是主场景节点：它持有**屏表**
//! （`HashMap<&'static str, Gd<Node>>`）、两个控制器句柄、若干闸门位，并把
//! 「按钮命令 → 切屏 / 显隐 / 广告」串起来。界面控制器写在 Rust 里
//! （`AGENTS.md` §0 第 4 条），所以这些行为都是源码，不是 `.gd` 脚本。
//!
//! # 地址约定
//!
//! 本文件一律用 **ELF vaddr**（`objdump` 打印的地址）。Ghidra / REA 地址 = 本文件地址
//! `+ 0x100000`（**只加一次**）。
//!
//! # 证据档位（`AGENTS.md` §0 第 3 条的四个档）
//!
//! * **逐位** —— 与真二进制**逐字节**相同。本文件够这一档的是 `.rodata` 字面量本身
//!   （每个屏名 / 命令键的字节都读回来比对过，地址由 [`Screen::addr`] /
//!   [`Command::evidence`] 给出）。
//! * **观测** —— 能指到具体指令地址（长度立即数、`mov $imm`、`call`/`jmp` 落点）。
//! * **推断** —— 有依据但没证，**每条都写明缺什么证据**。
//! * **未知** —— 没解出来；文件末尾「未知清单」逐条登记。
//!
//! ⚠️ `cargo test` 全绿只是**回归保护**，不构成复原证据（§0 第 2 条）。
//!
//! # 函数清单与已解出的角色
//!
//! | vaddr | 本文件记号 | 已解出的角色 | 档位 |
//! |---|---|---|---|
//! | `0x3a22f0` | [`FN_CONSTRUCT`] | 装配/初始化：`[+0x1702]` 等字段的初值在这里写 | 观测（写入点） |
//! | `0x3a2e10` | [`FN_READY`] | `_ready()`：取 3 个 holder 节点 | 内容=观测／命名=推断 |
//! | `0x3a5760` | [`FN_STATE_MACHINE`] | 逐帧/事件状态机（Ghidra 把大量内联合成一个函数） | 部分观测 |
//! | `0x3af700` | [`FN_SCREEN_GET`] | 按名字在屏表里查节点（hashbrown 查找内联体） | 观测 |
//! | `0x3af850` | [`FN_SHOW_SCREEN`] | **按名字切屏**：屏表逐项 `set_visible(name == 目标)` + 广告 create/destroy | 观测 |
//! | `0x3afcf0` | [`FN_BUSY_CHECK`] | 进屏前的「当前是否对局中」判定 | 推断 |
//! | `0x3b0830` | [`FN_COMMAND_BUS`] | 命令总线：小写命令键 → 动作；写 `[+0x1704]` | 观测 |
//!
//! 逐函数规格在 `docs/16-client.md` §15（屏表 §15.2、字段表 §15.3、`_ready` §15.4、
//! 广告闸门 §15.5、命令总线 §15.6、状态机 §15.7、地址更正 §15.8、
//! **实现侧补充与四条更正 §15.10**）。
//!
//! # 本文件**不**做的事
//!
//! 不调用 Godot。`get_node` / `call_deferred` / `set_visible` / 信号连接只以
//! **意图结构**（[`ScreenHost`] trait + 常量表）出现 —— 本 crate 的内核与客户端是解耦的，
//! 在 Rust 里直接调 Godot 会把两层焊死。真正落到 `Gd<Node>` 的那一步在 GDExtension 外壳里。

// ---------------------------------------------------------------------------
// 1. 地址锚点
// ---------------------------------------------------------------------------

/// 原版 `graphwar_root_node.rs` 的 23 个可归属函数（`fixtures/module_funcs.tsv`，
/// 判据 = `panic::Location` 里带本模块路径的函数）。
///
/// 档位：**观测**（`docs/16-client.md` §15.1 的清单；本轮逐条核对了入口字节）。
///
/// ⚠️ 构造器 [`FN_CONSTRUCT`] **不在**这 23 条里（它没有 panic 锚），单列。
pub const MODULE_FUNCS: [u64; 23] = [
    0x3a_2e10,
    0x3a_54e0,
    0x3a_55e0,
    0x3a_5620,
    0x3a_5660,
    0x3a_5760,
    0x3a_a6a0,
    0x3a_a820,
    0x3a_fb00,
    0x3a_fcf0,
    0x3a_fe90,
    0x3b_00d0,
    0x3b_0830,
    0x3b_4ec0,
    0x3b_56c0,
    0x3b_5910,
    0x3b_5ac0,
    0x3b_5ce0,
    0x3b_6e00,
    0x3b_6ed0,
    0x3b_7020,
    0x42_6430,
    0x43_3c00,
];

/// 构造/装配函数入口（`docs/16-client.md` §15.1：`0xb20` 字节，含 EH 冷路径）。
///
/// 档位：**观测**（入口字节 + `ret` @`0x3a2bab` + 冷路径 `ud2` @`0x3a2c08`，
/// 冷路径一直铺到下一个函数入口 `0x3a2e10`）。
///
/// ⚠️ **推断**：它是「构造」还是 `Clone::clone` 一类，**未证**。热路径形如
/// `fn(self, src)`：`mov %rsi,0x78(%rsp)` @`0x3a2301`，随后把 `src` 的 0x18 字节
/// 拷进 `self+0x1620`（`0x3a2a45`–`0x3a2a54`），最后 `mov %r15,%rax` @`0x3a2b97`
/// 返回 `self`。缺的证据：该函数的归属锚（它没有 `panic::Location`）与调用点
/// （是 gdext 的 `new()` 还是 `clone`）。
pub const FN_CONSTRUCT: u64 = 0x3a_22f0;

/// `_ready()`。档位：**观测**（函数体）；函数名是**推断**（本轮没有逐槽对 GDExtension
/// 虚表；`_ready` 与 `_process` 都在本模块，靠「取 3 个 holder + 连信号」判为 `_ready`）。
pub const FN_READY: u64 = 0x3a_2e10;

/// 逐帧 / 事件状态机总入口。档位：**部分观测**（`20288` 字节、`339` 条比较、
/// `64` 个直接调用目标；Ghidra 当成**一个**函数，很可能就是 `_process` 级入口 + 大量内联，
/// 不是「一个业务函数」）。
pub const FN_STATE_MACHINE: u64 = 0x3a_5760;

/// 按名字在屏表里查节点并置可见（`GraphwarRootNode::show_pop_up`，**不隐藏其它屏**，叠层弹窗模型）。
/// 保留旧常量名 `FN_SCREEN_GET` 兼容既有测试，同时提供真名别名 [`FN_SHOW_POP_UP`]。档位：**观测**。
///
/// 判据：`cmpq $0x0,0x18(%rdi)`（表空闸门）@`0x3af70e` → `call 0x47daa0`（求哈希）
/// @`0x3af729` → `and` 掩码 @`0x3af75b` → `pcmpeqb` 探测 @`0x3af768`。
/// 屏表指针出现在 `0x3b2d61`（`add $0x1638,%rbx`）+ 调用 `0x3b2d77`
/// `("AddBotPopUp", 11)`，以及尾调用 `0x3b377c`/`0x3b37a3`。
pub const FN_SCREEN_GET: u64 = 0x3a_f700;

/// [`FN_SCREEN_GET`] 的真名别名：`GraphwarRootNode::show_pop_up`（叠层显示弹窗，不隐藏底层基础屏）。
pub const FN_SHOW_POP_UP: u64 = FN_SCREEN_GET;

/// **切屏**：按名字决定屏表里每个节点的可见性，并对 `PlayScreen` 额外
/// `call_deferred("create_ad_view" | "destroy_ad_view")`。
///
/// 档位：**观测**（控制流、字面量、长度立即数逐条见 [`ScreenSwap`]）。
///
/// ⚠️ 这里**不**沿用 `docs/16` §15.5 的旧名「广告闸门」：旧名只覆盖了它一半功能。
/// 逐字节读下来，主体是「屏表逐项 `set_visible(name == 目标)`」，广告只是 `PlayScreen`
/// 那一项的特例 —— 也就是说，它才是 `docs/19` §③ 记成 `show_screen` 的那个动作
/// （旧记的两个地址 `0x3a5ea8` / `0x3a6038` **都不是函数入口**，见 §15.8）。
pub const FN_SHOW_SCREEN: u64 = 0x3a_f850;

/// 进屏前的「当前是否对局中」判定。档位：**推断**（`docs/16` §15.6 记它的调用者是
/// `0x3b385f`、§15.5 又把它列为 [`FN_SHOW_SCREEN`] 的调用者之一；本轮没有逐字节解它的函数体）。
pub const FN_BUSY_CHECK: u64 = 0x3a_fcf0;

/// 命令总线：`fn(self, name: &str)`，`rdx` 是**长度**。档位：**观测**（键表见 [`Command`]；
/// 唯一入口 `0x3a6d7d`，在状态机 [`FN_STATE_MACHINE`] 的一个循环里）。
pub const FN_COMMAND_BUS: u64 = 0x3b_0830;

// ---------------------------------------------------------------------------
// 2. 屏名表：15 个值（`docs/16-client.md` §15.2）
// ---------------------------------------------------------------------------

/// 15 个界面屏名，与原版 `recovered-src/main.tscn` 中 `ScreensControl` 的 15 个子节点逐一对应
/// （7 个基础屏 + 8 个弹窗；`GraphwarRootNode::ready` 运行时遍历 `ScreensControl.get_children()`
/// 动态填入屏表）。
///
/// 更正旧误读：原版 `.rodata` 里 `ConfirmPlayExitPopUp` 是一个 20 字节连续字面量（曾被误拆为
/// `ConfirmPlay` + `ExitPopUp` 两槽）；第 15 槽是 `ChatPopUp`（`recovered-src/main.tscn` 中
/// `ScreensControl` 的子节点，由 `GraphwarSetupControl` 按名查找并切换显隐，同时也被
/// `GraphwarRootNode::show_screen` 统一隐藏）。
/// 档位：**逐位**（名字与 [`Screen::addr`] 处的 `.rodata` 字节逐字节相同；长度 = 字节数）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Screen {
    /// `.rodata` `0x19fc70`，8 字节。
    MainMenu,
    /// `0x19fcc0`，8 字节。
    Campaign,
    /// `0x19f380`，8 字节。
    LanLobby,
    /// `0x1bda32`，9 字节。
    GameSetup,
    /// `0x1bd92b`，10 字节。**被单列处理**（见 [`ScreenSwap`]）：进入时（原不可见）拆广告，
    /// 离开时（原可见）建广告。
    PlayScreen,
    /// `0x1bdaec`，11 字节。
    ReplayLobby,
    /// `0x1bdb2f`，12 字节。
    PlayerScreen,
    /// `0x1c39ee`，9 字节（`ScreensControl` 子节点；按钮切换由 `GraphwarSetupControl` 接管）。
    ChatPopUp,
    /// `0x1bdaf7`，11 字节。
    JoinIpPopUp,
    /// `0x1bdb02`，11 字节。
    AddBotPopUp,
    /// `0x1bdb0d`，20 字节（长度立即数 `0x14` = 20；原为单节点，非拆开的 `ConfirmPlay` + `ExitPopUp`）。
    ConfirmPlayExitPopUp,
    /// `0x1bdb21`，14 字节。
    JoinLevelPopUp,
    /// `0x1bda23`，15 字节。
    ConnectingPopUp,
    /// `0x1bda3b`，12 字节。
    EndGamePopUp,
    /// `0x1bda73`，17 字节。
    DisconnectedPopUp,
}

/// 全部 15 个屏（7 个基础屏 + 8 个弹窗，与 `recovered-src/main.tscn` 的 `ScreensControl` 子节点全集一致）。
pub const ALL_SCREENS: [Screen; 15] = [
    Screen::MainMenu,
    Screen::Campaign,
    Screen::LanLobby,
    Screen::GameSetup,
    Screen::PlayScreen,
    Screen::ReplayLobby,
    Screen::PlayerScreen,
    Screen::ChatPopUp,
    Screen::JoinIpPopUp,
    Screen::AddBotPopUp,
    Screen::ConfirmPlayExitPopUp,
    Screen::JoinLevelPopUp,
    Screen::ConnectingPopUp,
    Screen::EndGamePopUp,
    Screen::DisconnectedPopUp,
];

/// 屏名的对照表：`(名字, .rodata 地址, 字节长度, 本模块内长度立即数所在指令)`。
///
/// 第 4 项 `None`（仅 `ChatPopUp`）表示该屏由 `GraphwarSetupControl` 直接按名切换，
/// `GraphwarRootNode` 通过遍历 `ScreensControl.get_children()` 动态收进屏表。
const SCREEN_TABLE: [(&str, u64, u32, Option<u64>); 15] = [
    ("MainMenu", 0x19_fc70, 8, Some(0x3b_3f23)),
    ("Campaign", 0x19_fcc0, 8, Some(0x3a_8993)),
    ("LanLobby", 0x19_f380, 8, Some(0x3b_3e7b)),
    ("GameSetup", 0x1b_da32, 9, Some(0x3a_7cc6)),
    ("PlayScreen", 0x1b_d92b, 10, Some(0x3a_57d6)),
    ("ReplayLobby", 0x1b_daec, 11, Some(0x3b_3ef0)),
    ("PlayerScreen", 0x1b_db2f, 12, Some(0x3b_11fd)),
    ("ChatPopUp", 0x1c_39ee, 9, None),
    ("JoinIpPopUp", 0x1b_daf7, 11, Some(0x3b_0a94)),
    ("AddBotPopUp", 0x1b_db02, 11, Some(0x3b_2d6f)),
    ("ConfirmPlayExitPopUp", 0x1b_db0d, 20, Some(0x3b_3783)),
    ("JoinLevelPopUp", 0x1b_db21, 14, Some(0x3b_0df8)),
    ("ConnectingPopUp", 0x1b_da23, 15, Some(0x3a_6c58)),
    ("EndGamePopUp", 0x1b_da3b, 12, Some(0x3a_8122)),
    ("DisconnectedPopUp", 0x1b_da73, 17, Some(0x3a_7555)),
];

impl Screen {
    /// 屏名（`.rodata` 里的 `&'static str` 原文）。档位：**逐位**。
    pub const fn name(self) -> &'static str {
        match self {
            Screen::MainMenu => "MainMenu",
            Screen::Campaign => "Campaign",
            Screen::LanLobby => "LanLobby",
            Screen::GameSetup => "GameSetup",
            Screen::PlayScreen => "PlayScreen",
            Screen::ReplayLobby => "ReplayLobby",
            Screen::PlayerScreen => "PlayerScreen",
            Screen::ChatPopUp => "ChatPopUp",
            Screen::JoinIpPopUp => "JoinIpPopUp",
            Screen::AddBotPopUp => "AddBotPopUp",
            Screen::ConfirmPlayExitPopUp => "ConfirmPlayExitPopUp",
            Screen::JoinLevelPopUp => "JoinLevelPopUp",
            Screen::ConnectingPopUp => "ConnectingPopUp",
            Screen::EndGamePopUp => "EndGamePopUp",
            Screen::DisconnectedPopUp => "DisconnectedPopUp",
        }
    }

    /// 名字在 `.rodata` 里的地址（`.rodata` 的 vaddr == 文件偏移，可直接读字节对拍）。
    /// 档位：**逐位**。
    pub const fn addr(self) -> u64 {
        match self {
            Screen::MainMenu => 0x19_fc70,
            Screen::Campaign => 0x19_fcc0,
            Screen::LanLobby => 0x19_f380,
            Screen::GameSetup => 0x1b_da32,
            Screen::PlayScreen => 0x1b_d92b,
            Screen::ReplayLobby => 0x1b_daec,
            Screen::PlayerScreen => 0x1b_db2f,
            Screen::ChatPopUp => 0x1c_39ee,
            Screen::JoinIpPopUp => 0x1b_daf7,
            Screen::AddBotPopUp => 0x1b_db02,
            Screen::ConfirmPlayExitPopUp => 0x1b_db0d,
            Screen::JoinLevelPopUp => 0x1b_db21,
            Screen::ConnectingPopUp => 0x1b_da23,
            Screen::EndGamePopUp => 0x1b_da3b,
            Screen::DisconnectedPopUp => 0x1b_da73,
        }
    }

    /// 字节长度（**不是** C 字符串长度：`.rodata` 里没有 NUL 结尾）。档位：**逐位**。
    pub const fn len(self) -> u32 {
        match self {
            Screen::MainMenu => 8,
            Screen::Campaign => 8,
            Screen::LanLobby => 8,
            Screen::GameSetup => 9,
            Screen::PlayScreen => 10,
            Screen::ReplayLobby => 11,
            Screen::PlayerScreen => 12,
            Screen::ChatPopUp => 9,
            Screen::JoinIpPopUp => 11,
            Screen::AddBotPopUp => 11,
            Screen::ConfirmPlayExitPopUp => 20,
            Screen::JoinLevelPopUp => 14,
            Screen::ConnectingPopUp => 15,
            Screen::EndGamePopUp => 12,
            Screen::DisconnectedPopUp => 17,
        }
    }

    /// 本模块代码里**用到的**长度立即数所在指令（`mov $len,%edx` 或 `%r8d`）。档位：**观测**。
    ///
    /// 仅 `ChatPopUp` 为 `None`：它在 `GraphwarSetupControl` 内按名查找，在 `GraphwarRootNode` 中
    /// 由 `ScreensControl.get_children()` 动态注册进屏表。
    pub const fn len_immediate_site(self) -> Option<u64> {
        match self {
            Screen::MainMenu => Some(0x3b_3f23),
            Screen::Campaign => Some(0x3a_8993),
            Screen::LanLobby => Some(0x3b_3e7b),
            Screen::GameSetup => Some(0x3a_7cc6),
            Screen::PlayScreen => Some(0x3a_57d6),
            Screen::ReplayLobby => Some(0x3b_3ef0),
            Screen::PlayerScreen => Some(0x3b_11fd),
            Screen::ChatPopUp => None,
            Screen::JoinIpPopUp => Some(0x3b_0a94),
            Screen::AddBotPopUp => Some(0x3b_2d6f),
            Screen::ConfirmPlayExitPopUp => Some(0x3b_3783),
            Screen::JoinLevelPopUp => Some(0x3b_0df8),
            Screen::ConnectingPopUp => Some(0x3a_6c58),
            Screen::EndGamePopUp => Some(0x3a_8122),
            Screen::DisconnectedPopUp => Some(0x3a_7555),
        }
    }

    /// 名字 → 枚举。非法名字返回 [`UnknownScreenName`]，**不 panic**。
    ///
    /// 理由：界面输入来自按钮的 `input_text`（`docs/16` §1 第 2 条），
    /// 不在枚举里是**正常路径**，不是 bug。
    pub fn from_name(name: &str) -> Result<Screen, UnknownScreenName> {
        ALL_SCREENS
            .iter()
            .copied()
            .find(|s| s.name() == name)
            .ok_or(UnknownScreenName)
    }

    /// 是否属于「弹窗」那一组（8 个叠层弹窗，均通过 `show_pop_up` / `set_visible(true)` 叠在基础屏上，
    /// 并在调用 `show_screen` 时被统一隐藏）。档位：**观测**。
    pub const fn is_popup_by_name(self) -> bool {
        matches!(
            self,
            Screen::ChatPopUp
                | Screen::JoinIpPopUp
                | Screen::AddBotPopUp
                | Screen::ConfirmPlayExitPopUp
                | Screen::JoinLevelPopUp
                | Screen::ConnectingPopUp
                | Screen::EndGamePopUp
                | Screen::DisconnectedPopUp
        )
    }
}

impl core::str::FromStr for Screen {
    type Err = UnknownScreenName;
    fn from_str(s: &str) -> Result<Self, Self::Err> {
        Screen::from_name(s)
    }
}

impl TryFrom<&str> for Screen {
    type Error = UnknownScreenName;
    fn try_from(s: &str) -> Result<Self, Self::Error> {
        Screen::from_name(s)
    }
}

impl core::fmt::Display for Screen {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.write_str(self.name())
    }
}

/// 屏名不在 [`Screen`] 里的错误。零大小、`Copy`、不分配（名字由调用方持有）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct UnknownScreenName;

impl core::fmt::Display for UnknownScreenName {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.write_str("not one of the 15 graphwar_root_node screen names")
    }
}

impl std::error::Error for UnknownScreenName {}

// ---------------------------------------------------------------------------
// 3. `_ready()` 里取的节点（`0x3a2e10`）
// ---------------------------------------------------------------------------

/// `_ready()` 里的一个 `get_node`。
///
/// 档位：**观测**（三个 `lea` + 三个长度立即数 + 三个 `call 0x3acb00` 都能逐条对上）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ReadyNode {
    /// `get_node` 的实参（节点路径的第一段）。
    pub name: &'static str,
    /// 名字字面量在 `.rodata` 的地址。
    pub addr: u64,
    /// 名字的字节长度。
    pub len: u32,
    /// `lea` 该字面量的指令地址。
    pub lea_site: u64,
    /// `mov $len,%r8d` 的指令地址。
    pub len_site: u64,
    /// 取节点调用的地址（三个都调 `0x3acb00`）。
    pub call_site: u64,
}

/// `_ready()` 取的三个 holder 节点 —— **不是屏**，别混进 [`Screen`]。
///
/// 档位：**观测**。三个各被取**一次**：
/// * `ScreensControl`（14）= 屏控件的父节点；
/// * `IAP_holder`（10）= 内购持有者（`_ready` 里连 `purchase_confirmed` /
///   `purchase_denied` / `request_permissions_result` 一类信号）；
/// * `Ad_holder`（9）= 广告持有者，只经 [`FN_SHOW_SCREEN`] 使用。
///
/// ⚠️ **推断**：三者取出来之后 `upcast_ref` 到哪个类。同池的类型名有
/// `graphwarrust::graphwar_button::GraphwarButton`（`0x1c1c5a`，45 字节）、
/// `graphwarrust::graphwar_function_input::GraphwarFunctionInput`（`0x1c1c87`，60 字节）、
/// `graphwarrust::graphwar_ad_switch::GraphwarAdSwitch`（`0x1c1cc3`，50 字节）。
/// 缺的证据：`0x406250` 的第 2 实参没逐条解（§15.9 已登记为缺口）。
pub const READY_NODES: [ReadyNode; 3] = [
    ReadyNode {
        name: "ScreensControl",
        addr: 0x1b_d935,
        len: 14,
        lea_site: 0x3a_3b07,
        len_site: 0x3a_3b16,
        call_site: 0x3a_3b1c,
    },
    ReadyNode {
        name: "IAP_holder",
        addr: 0x1b_d943,
        len: 10,
        lea_site: 0x3a_4129,
        len_site: 0x3a_4138,
        call_site: 0x3a_413e,
    },
    ReadyNode {
        name: "Ad_holder",
        addr: 0x1b_d94d,
        len: 9,
        lea_site: 0x3a_41bc,
        len_site: 0x3a_41cb,
        call_site: 0x3a_41d1,
    },
];

/// 屏表在 `self` 里的起始偏移。档位：**观测**（三个独立点互证）。
///
/// 形状 = `HashMap<&'static str, Gd<Node>>`：`hashbrown` 桶步长 **0x28 = 40 字节**，
/// 控制字节按 **16 个一组**遍历。相对 `+0x1638` 的字段：
///
/// | 相对 | 绝对 | 语义 | 判据（vaddr） |
/// |---|---|---|---|
/// | `+0x00` | `0x1638` | 控制字节指针 | `0x3af883`（`movdqa (%r15)`）；`0x3a57c8` 起的查找内联体 |
/// | `+0x08` | `0x1640` | bucket mask | `0x3af738`（`and %rsi,%rax`） |
/// | `+0x18` | `0x1650` | **条目数** | `0x3af8d7`（`dec %rbx; je`，当循环计数用）；`0x3a57ba`（`cmp qword,0`） |
/// | `+0x20` | `0x1658` | hasher | `0x3af71f`（`lea 0x20(%rdi),%rdi` → `call 0x47daa0`） |
///
/// ⚠️ 这正是 `docs/16` §15.5 旧读法要更正的地方：那里把 `[rdi+0x18]` 读成
/// 「`Option<Gd<AdHolder>>`，没有就返回」。但同一条 `dec %rbx` 把它当**循环计数**，
/// 而且 `0x3a57ba` 用**同一个偏移**判「屏表空」—— 两处一起看，它是**屏表长度**，
/// 不是广告持有者（广告持有者在第 4 实参那个 16 字节捕获态的 `+8`）。见 §15.10 更正 ③。
pub const SCREENS_MAP_OFFSET: u64 = 0x1638;

/// `_ready()` 用到的池字面量（`.rodata` `0x1bd956` 起**首尾相接**的一段）。档位：**观测**。
///
/// ⚠️ **推断**：各自角色。前四条是信号名（`connect` 口径的间接调用，但 `connect`
/// 用的 GOT 槽 `0x9bb030` 至今未定名，见 `docs/14` §9.2）；`VersionLabel` 更像节点名；
/// `process` 更像方法/属性名。缺的证据：该 GOT 槽的符号。
///
/// 最后两条**不是** `_ready` 用的，是切屏时的 `call_deferred` 方法名
/// （[`AD_VIEW_METHODS`]）—— 放在这里只因为它们与前面几条在同池相邻，方便一起对地址。
pub const READY_POOL_LITERALS: [(&str, u64, u32); 8] = [
    ("request_permissions_result", 0x1b_d956, 26),
    ("on_request_permissions_result", 0x1b_d970, 29),
    ("purchase_confirmed", 0x1b_d98d, 18),
    ("purchase_denied", 0x1b_d99f, 15),
    ("VersionLabel", 0x1b_d9ae, 12),
    ("process", 0x1b_d9ba, 7),
    ("create_ad_view", 0x1b_d9c1, 14),
    ("destroy_ad_view", 0x1b_d9cf, 15),
];

// ---------------------------------------------------------------------------
// 4. 命令总线：12 条键（`0x3b0830`，`docs/16` §15.6）
// ---------------------------------------------------------------------------

/// 命令总线认识的一条键。档位：**观测**（逐条见 [`Command::evidence`]）。
///
/// 键是**小写**命令名，来自按钮的 `input_text`；屏名（[`Screen`]）是另一套
/// **大小写混合**的名字，两者在 `0x3b0830` 里混着用 —— 所以切屏只能靠
/// 「命令 → 写 `[+0x1704]` / 调 [`FN_SHOW_SCREEN`]」这条路，
/// 不存在 `show_screen(name)` 那种以屏名为入参的单一入口（§15.8 第 3 条）。
///
/// ⚠️ **推断**：12 条**不是**全集。函数体里还有 8 / 0x14 / 0xf / 6 / 3… 等长度分支。
/// 缺的证据：把那份 131 KB 反编译逐分支过一遍（本轮只做长度分支 + 立即数还原）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Command {
    /// `"player_settings"`，15 字节。
    PlayerSettings,
    /// `"start_level"`，11 字节。
    StartLevel,
    /// `"multiplayer"`，11 字节。
    Multiplayer,
    /// `"create_game"`，11 字节。
    CreateGame,
    /// `"toggle_mute"`，11 字节。
    ToggleMute,
    /// `"exit_campaign"`，13 字节。
    ExitCampaign,
    /// `"ask_exit_play"`，13 字节。
    ///
    /// ⚠️ `docs/16` §15.6 的旧表写的是 `exit_ask_play` —— **词序反了**，
    /// 立即数是 `"ask_exit"` + `"xit_play"`，见 §15.10 更正 ④。
    AskExitPlay,
    /// `"cancel_add_bot"`，14 字节。
    CancelAddBot,
    /// `"exit_lan_lobby"`，14 字节。
    ExitLanLobby,
    /// `"cancel_join_ip"`，14 字节。
    CancelJoinIp,
    /// `"add_bot"`，7 字节。
    AddBot,
    /// `"join_ip"`，7 字节。
    JoinIp,
}

/// 一条命令键的证据：两次「窗口比对」的指令地址。
///
/// 原版的比较写法很固定（**观测**）：
///
/// ```text
/// movabs $<前 8 字节>,%rax ; xor (%r12),%rax
/// movabs $<后 8 字节>,%rcx ; xor 0x<len-8>(%r12),%rcx
/// or %rax,%rcx ; je <命中>
/// ```
///
/// 第二个窗口的**偏移** `len-8` 把键长钉死了（两个窗口的并集正好覆盖整条键）。
/// 7 字节的键用 4 字节窗口，偏移 `len-4 = 3`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CommandEvidence {
    /// 第一个窗口（`xor (%r12)` 之前的 `movabs`/`mov`）地址。
    pub first_window: u64,
    /// 第二个窗口（`xor 0x<offset>(%r12)` 之前的 `movabs`/`mov`）地址。
    pub second_window: u64,
    /// 第二个窗口在键字符串里的字节偏移：`>= 8` 字节的键取 `len-8`，更短的取 `len-4`。
    pub second_offset: u8,
}

impl Command {
    /// 命令键原文。档位：**逐位**（由两条窗口立即数按小端还原，见 [`Command::evidence`]）。
    pub const fn as_str(self) -> &'static str {
        match self {
            Command::PlayerSettings => "player_settings",
            Command::StartLevel => "start_level",
            Command::Multiplayer => "multiplayer",
            Command::CreateGame => "create_game",
            Command::ToggleMute => "toggle_mute",
            Command::ExitCampaign => "exit_campaign",
            Command::AskExitPlay => "ask_exit_play",
            Command::CancelAddBot => "cancel_add_bot",
            Command::ExitLanLobby => "exit_lan_lobby",
            Command::CancelJoinIp => "cancel_join_ip",
            Command::AddBot => "add_bot",
            Command::JoinIp => "join_ip",
        }
    }

    /// 键的字节长度。档位：**观测**（= 第二窗口偏移 + 窗口宽度）。
    pub const fn len(self) -> u8 {
        match self {
            Command::PlayerSettings => 15,
            Command::StartLevel => 11,
            Command::Multiplayer => 11,
            Command::CreateGame => 11,
            Command::ToggleMute => 11,
            Command::ExitCampaign => 13,
            Command::AskExitPlay => 13,
            Command::CancelAddBot => 14,
            Command::ExitLanLobby => 14,
            Command::CancelJoinIp => 14,
            Command::AddBot => 7,
            Command::JoinIp => 7,
        }
    }

    /// 两次窗口比对的指令地址。档位：**观测**（全部落在 `0x3b0830` 内）。
    pub const fn evidence(self) -> CommandEvidence {
        let (first_window, second_window, second_offset) = match self {
            Command::PlayerSettings => (0x3b_0886, 0x3b_0894, 7),
            Command::StartLevel => (0x3b_16b7, 0x3b_16c5, 3),
            Command::Multiplayer => (0x3b_16dd, 0x3b_16eb, 3),
            Command::CreateGame => (0x3b_1703, 0x3b_1711, 3),
            Command::ToggleMute => (0x3b_1729, 0x3b_1737, 3),
            Command::ExitCampaign => (0x3b_1ed4, 0x3b_1ee2, 5),
            Command::AskExitPlay => (0x3b_1efa, 0x3b_1f08, 5),
            Command::CancelAddBot => (0x3b_21d0, 0x3b_21de, 6),
            Command::ExitLanLobby => (0x3b_21f6, 0x3b_2204, 6),
            Command::CancelJoinIp => (0x3b_221c, 0x3b_222a, 6),
            Command::AddBot => (0x3b_0a50, 0x3b_0a59, 3),
            Command::JoinIp => (0x3b_0a6b, 0x3b_0a74, 3),
        };
        CommandEvidence {
            first_window,
            second_window,
            second_offset,
        }
    }

    /// 命令键 → 枚举；不认识返回 `None`（**不 panic**）。
    pub fn from_name(name: &str) -> Option<Command> {
        ALL_COMMANDS.iter().copied().find(|c| c.as_str() == name)
    }
}

/// 12 条命令键，顺序 = [`Command`] 的声明序（= `docs/16` §15.6 表序）。
pub const ALL_COMMANDS: [Command; 12] = [
    Command::PlayerSettings,
    Command::StartLevel,
    Command::Multiplayer,
    Command::CreateGame,
    Command::ToggleMute,
    Command::ExitCampaign,
    Command::AskExitPlay,
    Command::CancelAddBot,
    Command::ExitLanLobby,
    Command::CancelJoinIp,
    Command::AddBot,
    Command::JoinIp,
];

impl core::fmt::Display for Command {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.write_str(self.as_str())
    }
}

// ---------------------------------------------------------------------------
// 5. 字段表与构造期初值（`docs/16` §15.3）
// ---------------------------------------------------------------------------

/// `[self+0xNN]` 字段偏移。只收**有写入点/比较点地址**的那几个；语义没解的标 `未知`。
pub mod field {
    /// 主开关（低字节 bool）：为 0 时状态机 [`super::FN_STATE_MACHINE`] 直接跳 `0x3a60f0`。
    ///
    /// 判据：读 `0x3a5789`；写 `0x3a60e6`(0)、`0x3a8ae9`(0)、`0x3b1ff2`、`0x3b398f`。
    /// 构造期置 0：`0x3a2b25`（`movl $0x0,0x15c8(%r15)`）。
    /// 档位：**观测**（读写点）；语义**推断**（缺：运行时观测它挡住的是哪条路径）。
    pub const MAIN_SWITCH: usize = 0x15c8;

    /// 倒计数（dword）：读一次、`dec` 一次，就跳到 `0x3a60f0` 收工。
    ///
    /// 判据：`0x3a5796`–`0x3a57a2`、`0x3a61d5`–`0x3a61e1`。
    /// 档位：**观测**（行为）；语义**未知**（谁给它设值、单位是什么都没解）。
    pub const COUNTDOWN: usize = 0x15cc;

    /// 构造期写入 `0x3b9aca00` = `1_000_000_000`（指令 @`0x3a2b4d`）。
    ///
    /// ⚠️ `docs/16` §15.3 把 `+0x15d8` 记作「一个 `String` + 长度的返回值落点」，
    /// 而构造期在这里写了一个 32 位立即数 `1e9`（恰好是「1 秒」的纳秒数）。两说未合，
    /// 见 §15.10 未知 ⑤。档位：**观测**（写入点）；语义**未知**。
    pub const NANOS_OR_LEN: usize = 0x15d8;

    /// 屏表起点，见 [`super::SCREENS_MAP_OFFSET`]。
    pub const SCREENS: usize = super::SCREENS_MAP_OFFSET as usize;

    /// play 侧控制器（指针→单元；`[单元+0x10]` 借用标记、`[单元+0x18]` 载荷），约 50 处引用。
    ///
    /// 判据：`0x3a6a7f`、`0x3b0b75` 等；`_ready` 里从 `0x3a3249` 起写 8 处。
    pub const PLAY_CONTROL: usize = 0x1668;

    /// 另一个控制器 / 数据对象，同形状。判据：`0x3a5f27`、`0x3a6a60`、`0x3b0b49`。
    pub const OTHER_CONTROL: usize = 0x16c8;

    /// 闸门 A：为 1 时状态机直接跳 `0x3a60f0`。
    ///
    /// 判据：读 `0x3a5774`、`0x3a65f1`；写 `0x3b3996`(1)、`0x3a8af3`(0)、`0x3b4094`(0)。
    pub const GATE_A: usize = 0x1702;

    /// 闸门 B：判据：读 `0x3a57ad`、`0x3a61ec`；写 `0x3b2130`(1)、`0x3b3ad4`(1)、
    /// `0x3b50d4`(0)。语义**推断**（与 A 同一个「状态机要不要早退」的判据族）。
    pub const GATE_B: usize = 0x1703;

    /// **当前屏**（u8）：观测到 0/1/2/3/4 五个值，**只在** [`super::FN_COMMAND_BUS`] 里被写。
    ///
    /// 全部写入点（本轮全量扫 `movb $imm,0x1704(%reg)`，8 处，**全在** `[0x3b0830, 0x3b4ec0)` 内）：
    /// `0x3b08ac`(3)、`0x3b0931`(0)、`0x3b0996`(1)、`0x3b237f`(4)、`0x3b2caa`(0)、
    /// `0x3b2e24`(0)、`0x3b3168`(2)、`0x3b3416`(0)。档位：**观测**（地址与值）。
    ///
    /// 值 → 哪个屏：**推断**（1 = `MainMenu`，见 [`super::Screen::MainMenu`] 的注）。
    pub const CURRENT_SCREEN: usize = 0x1704;

    /// **对局状态**（u8）：全库**只有一个**写入点 `0x3a8a09`（`mov %r15b,0x1705(%rbx)`）。
    ///
    /// 比较点：`0x3a6e7e`(=8)、`0x3a7cd8`(=6)、`0x3afd1a`(=6)；读点 `0x3a6c0d`。
    ///
    /// ⚠️ **未知**：枚举定义没解出来。已知能落到写入点的候选值至少 {1, 6, 7, 8}
    /// （`mov $N,%r15b` 的指令：`0x3a6e7b`=8、`0x3a6f59`=6、`0x3a7467`=1、
    /// `0x3a7f53`=7、`0x3a89a0`=1）。`docs/14` §2 的服务端状态机只有 6 态
    /// （最大下标 5），所以值 6/8 **不可能**是那 6 个状态之一 ⇒ 另有一个枚举。
    pub const GAME_STATE: usize = 0x1705;
}

/// 构造期一次写 4 个字节的初值字（`0x3a2b30`：`movl $0x8010000,0x1702(%r15)`）。
///
/// 档位：**观测**（指令字节 `41 c7 87 02 17 00 00 00 00 01 08`）。
pub const INIT_WORD_1702: u32 = 0x0801_0000;

/// [`INIT_WORD_1702`] 拆出来的四个字段 = 构造期 `[+0x1702..+0x1705]` 的初值。
///
/// 小端：最低字节落在最低地址 ⇒ `+0x1702` 得 `0x00`、`+0x1703` 得 `0x00`、
/// `+0x1704` 得 `0x01`、`+0x1705` 得 `0x08`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct InitFields {
    /// `[+0x1702]`，[`field::GATE_A`]。
    pub gate_a: bool,
    /// `[+0x1703]`，[`field::GATE_B`]。
    pub gate_b: bool,
    /// `[+0x1704]`，[`field::CURRENT_SCREEN`] 的原始值。
    pub current_screen: u8,
    /// `[+0x1705]`，[`field::GAME_STATE`] 的原始值。
    pub game_state: u8,
}

/// 把 32 位初值字按小端拆成 4 个字段（见 [`INIT_WORD_1702`]）。
pub const fn decode_init_word(word: u32) -> InitFields {
    let b = word.to_le_bytes();
    InitFields {
        gate_a: b[0] != 0,
        gate_b: b[1] != 0,
        current_screen: b[2],
        game_state: b[3],
    }
}

impl InitFields {
    /// 将 `+0x1704` 字节解码为 [`AppMode`]。
    pub const fn app_mode(self) -> Option<AppMode> {
        AppMode::from_u8(self.current_screen)
    }

    /// 将 `+0x1705` 字节按 Rust `Option<GraphwarGameState>` 1 字节 niche 规则解码（`8 => Ok(None)`）。
    pub const fn previous_game_state(self) -> Result<Option<GraphwarGameState>, u8> {
        decode_optional_game_state(self.game_state)
    }
}

/// 构造期真正写下去的那组初值。档位：**观测**（`0x3a2b30`）。
pub const fn constructor_init_fields() -> InitFields {
    decode_init_word(INIT_WORD_1702)
}

/// 构造体热路径里**另外**能读到的立即数写入：`(写入指令, 偏移, 值)`。档位：**观测**。
///
/// 只收带立即数的写；从栈上搬进来的那些（`movups 0x8e(%rsp),%xmm0` 一类）
/// **不在**此表 —— 那是形参/成员拷贝，不是初值。
///
/// ⚠️ **未知**：`+0x90` / `+0xa0` 各写 `3`，语义没解（既可能是枚举值，
/// 也可能是 gdext 内部字段）。
pub const CONSTRUCTOR_IMM_STORES: [(u64, usize, u64); 8] = [
    (0x3a_2a5b, 0x00, 0),
    (0x3a_2a62, 0x20, 0),
    (0x3a_2a75, 0x90, 3),
    (0x3a_2a80, 0xa0, 3),
    (0x3a_2ab9, 0x40, 0),
    (0x3a_2ac1, 0x58, 0),
    (0x3a_2ac9, 0x70, 0),
    (0x3a_2b30, 0x1702, INIT_WORD_1702 as u64),
];

// ---------------------------------------------------------------------------
// 6. 切屏 / 广告：`0x3af850` 的决策（纯逻辑，可测）
// ---------------------------------------------------------------------------

/// 对屏表里**一个**条目，`0x3af850` 决定的动作。档位：**观测**（控制流逐条对上）。
///
/// 这条函数做的事一句话：**让「被点名的那个屏」可见，其余全不可见**；两个名字被单列：
/// * `PlayScreen` —— 进出对局要动广告；
/// * `background` —— **完全不动**（连 `set_visible` 都不调）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ScreenSwap {
    /// 什么都不做。只出现在「条目是 `background` 且不是被点名的那个」时
    /// （`0x3af980` 命中后直接 `jmp 0x3af8cd` 跳过 `set_visible`）。
    Leave,
    /// `set_visible(entry, false)` —— `ebp = 0` 后走 `0x3af8a7`。
    Hide,
    /// `set_visible(entry, true)` —— `ebp = 1` 后走 `0x3af8a7`。
    Show,
    /// 先 `call_deferred("create_ad_view")`（`0x3afa1e`），再 `set_visible(entry, false)`。
    /// 触发条件：条目是 `PlayScreen`、**没**被点名、`ads_slot` 且 `play_screen_visible`
    /// 都为真（`0x3af9c7` → `0x3af9d1` → `0x3af9d7`）。
    HideAndCreateAdView,
    /// 先 `call_deferred("destroy_ad_view")`（`0x3afad5`），再 `set_visible(entry, true)`。
    /// 触发条件：条目是 `PlayScreen`、**被**点名、`ads_slot` 为真且 `play_screen_visible` 为 **false**
    /// （隐藏 → 可见边沿触发；原版 `test al, al; jne skip` 在已可见时跳过拆广告）。
    ShowAndDestroyAdView,
}

impl ScreenSwap {
    /// 这个决策要不要写可见性、写成什么值。`None` = 不碰。
    pub const fn visible(self) -> Option<bool> {
        match self {
            ScreenSwap::Leave => None,
            ScreenSwap::Hide | ScreenSwap::HideAndCreateAdView => Some(false),
            ScreenSwap::Show | ScreenSwap::ShowAndDestroyAdView => Some(true),
        }
    }

    /// 这个决策要不要 `call_deferred`、调哪个方法。`None` = 不调。
    pub const fn deferred_method(self) -> Option<&'static str> {
        match self {
            ScreenSwap::HideAndCreateAdView => Some(AD_VIEW_METHODS[0]),
            ScreenSwap::ShowAndDestroyAdView => Some(AD_VIEW_METHODS[1]),
            _ => None,
        }
    }
}

/// `call_deferred` 的两个方法名。档位：**逐位**（`.rodata`）+ **观测**（长度立即数 + 调用点）。
///
/// | 方法 | `.rodata` | 长度 | 长度立即数 | 触发 |
/// |---|---|---|---|---|
/// | `create_ad_view` | `0x1bd9c1` | 14 | `mov $0xe,%ecx` @`0x3af9fe` | 离开 `PlayScreen` |
/// | `destroy_ad_view` | `0x1bd9cf` | 15 | `mov $0xf,%ecx` @`0x3afab5` | 进入 `PlayScreen` |
///
/// 两条都走同一个构造调用 `0x39fe10`（实参 `(out, gd, name, len, 8, 0)`），
/// 之后 `call *0x9ba720` 回收临时值 —— **推断**：那是 `Variant` 的析构，
/// 真正把它交给引擎的是 `0x39fe10` 内部（`call_deferred` 口径）。
/// 缺的证据：`0x39fe10` 的符号、`0x9ba720` 的 GOT 槽名。
pub const AD_VIEW_METHODS: [&str; 2] = ["create_ad_view", "destroy_ad_view"];

/// `0x3af850` 里被**单列**的两个条目名。档位：**逐位**（立即数还原）。
///
/// * `background` —— `0x3af965`（`movabs $0x756f72676b636162` = `"backgrou"`）+ `0x3af976`（`xor $0x646e` = `"nd"`）；
/// * `PlayScreen` —— `0x3af98a`（`movabs $0x6572635379616c50` = `"PlayScre"`）+ `0x3af99b`（`xor $0x6e65` = `"en"`）。
///
/// ⚠️ **未知**：`background` **不在** [`Screen`] 里，而且全库**没有任何指令或重定位**
/// 引用 `.rodata` 里独立的 `background` 字面量（三处出现都是更长串的一部分，
/// 例如 `"background connect error"`）。那个分支的键从哪来，**没解出来** ——
/// 见 §15.10 未知 ③。
pub const SPECIAL_MAP_KEYS: [&str; 2] = ["background", "PlayScreen"];

/// 给定的条目名 vs 被点名的屏名，`0x3af850` 对它做什么。
///
/// # 参数
///
/// * `entry` —— 屏表里**这一个**条目的键；
/// * `queried` —— 调用方想显示的屏名（第 2/3 实参 `&str`）。调用点实测：
///   `0x3a7bed`(`"PlayScreen"`,10)、`0x3a899b`(`"Campaign"`,8)、
///   `0x3b3f2b`(`"MainMenu"`/`"Campaign"`/`"LanLobby"`/`"ReplayLobby"`, 8/8/8/11)、
///   `0x3b410f`(`"ReplayLobby"`,11)、`0x3b4257` —— 全是 [`Screen`] 里的名字（**观测**）。
/// * `ads_slot` —— 第 4 实参指向的 16 字节捕获态里的 bool（`rcx+0`，
///   `cmpb $0x0,(%rax)` @`0x3af9dc` / `0x3afa93`）。
///   **推断**：它是「这次切屏允许动广告」。依据：`0x3b0830` 内 4 个调用点把它写死成
///   `false`（`0x3b3ec4`/`0x3b3ed7`/`0x3b3ef7`/`0x3b3f0a` 都是 `xor eax,eax` 后存 0），
///   而 `0x3a7bed`（切到 `PlayScreen`）写死成 `true`（`0x3a7bd2`）。
///   缺的证据：语义命名 —— 得靠运行时读那个捕获态。
/// * `play_screen_visible` —— `call *0x9baa20` 对 `PlayScreen` 节点取回的 bool
///   （只在该条目是 `PlayScreen` 时才取：`0x3af9c7`、`0x3afa7d`）。
///   **推断**：`is_visible()`；缺的证据：`0x9baa20` 的 GOT 槽符号（§15.9 已登记）。
///
/// # 决策表（观测）
///
/// | 条目 | 命中？ | `ads_slot` | `play_screen_visible` | 结果 |
/// |---|---|---|---|---|
/// | 任意（非 `PlayScreen`） | 命中 | — | — | [`ScreenSwap::Show`]（`0x3afa54`） |
/// | `PlayScreen` | 命中 | 0 | — | [`ScreenSwap::Show`]（`0x3afa8e`） |
/// | `PlayScreen` | 命中 | 1 | true（已可见） | [`ScreenSwap::Show`]（`0x3afa8e`） |
/// | `PlayScreen` | 命中 | 1 | false（隐藏→可见） | [`ScreenSwap::ShowAndDestroyAdView`]（`0x3afab5`） |
/// | `PlayScreen` | 未命中 | 0 | — | [`ScreenSwap::Hide`]（`0x3af9d1`） |
/// | `PlayScreen` | 未命中 | 1 | false（已隐藏） | [`ScreenSwap::Hide`]（`0x3af9d1`） |
/// | `PlayScreen` | 未命中 | 1 | true（可见→隐藏） | [`ScreenSwap::HideAndCreateAdView`]（`0x3af9fe`） |
/// | `background` | 未命中 | — | — | [`ScreenSwap::Leave`]（`0x3af980`） |
/// | 其它 | 未命中 | — | — | [`ScreenSwap::Hide`]（`0x3af8a0`） |
pub fn screen_swap(
    entry: &str,
    queried: &str,
    ads_slot: bool,
    play_screen_visible: bool,
) -> ScreenSwap {
    let hit = entry == queried;
    let is_play = entry == SPECIAL_MAP_KEYS[1];
    let is_background = entry == SPECIAL_MAP_KEYS[0];

    if hit {
        if is_play && ads_slot && !play_screen_visible {
            ScreenSwap::ShowAndDestroyAdView
        } else {
            ScreenSwap::Show
        }
    } else if is_background {
        ScreenSwap::Leave
    } else if is_play && ads_slot && play_screen_visible {
        ScreenSwap::HideAndCreateAdView
    } else {
        ScreenSwap::Hide
    }
}

/// 整张屏表过一遍，按**条目顺序**产出 `(条目, 决策)`。
///
/// ⚠️ 顺序：原版是 `HashMap` 迭代（16 个控制字节一组、桶步长 40 字节），
/// **迭代序未知**；本函数只保调用方给的顺序，不声称与原版一致。
/// 要逐事件对拍必须运行时观测一遍（缺的证据：迭代序）。
pub fn screen_swap_plan<'a>(
    entries: &'a [&'a str],
    queried: &str,
    ads_slot: bool,
    play_screen_visible: bool,
) -> Vec<(&'a str, ScreenSwap)> {
    entries
        .iter()
        .map(|e| (*e, screen_swap(e, queried, ads_slot, play_screen_visible)))
        .collect()
}

/// 「按名字切屏」这一整套动作要在宿主上做的事。**意图结构，不调 Godot。**
///
/// 原版对应三条 gdext 调用：
/// * `upcast_ref` + `call *0x9ba978`（第 2 实参 = bool）→ [`ScreenHost::set_visible`]；
/// * `0x39fe10` + `call *0x9ba720`（`(out, gd, name, len, 8, 0)`）→ [`ScreenHost::call_deferred`]；
/// * `call *0x9baa20`（无参、返回 bool）→ [`ScreenHost::play_screen_visible`]。
///
/// ⚠️ **推断**：三条 GOT 槽的成员名（`0x9ba978` / `0x9baa20` / `0x9ba720`）都还没定名，
/// 见 `docs/16` §15.9。
pub trait ScreenHost {
    /// 把 `screen` 的可见性置成 `visible`。
    fn set_visible(&mut self, screen: &str, visible: bool);
    /// 在 `Ad_holder` 上延后调用 `method`（`create_ad_view` / `destroy_ad_view`）。
    fn call_deferred(&mut self, method: &str);
    /// `PlayScreen` 节点现在的可见性（原版只对它取这一个 bool）。
    fn play_screen_visible(&self) -> bool;
}

/// 把 [`screen_swap`] 的决策落到宿主上，**顺序同原版**：
/// `call_deferred` 先于 `set_visible`（`0x3afa1e`、`0x3afad5` 都在跳回
/// `0x3af8a7` 写可见性之前）。
pub fn apply_screen_swap<H: ScreenHost + ?Sized>(host: &mut H, entry: &str, swap: ScreenSwap) {
    if let Some(method) = swap.deferred_method() {
        host.call_deferred(method);
    }
    if let Some(visible) = swap.visible() {
        host.set_visible(entry, visible);
    }
}

/// 一次性把整张表过完（原版 `0x3af850` 的循环体）。
///
/// `play_screen_visible` 只在遇到 `PlayScreen` 条目时才问宿主 —— 与原版一致
/// （`call *0x9baa20` 在 `PlayScreen` 的两个分支里各取一次）。
pub fn apply_show_screen<H: ScreenHost + ?Sized>(
    host: &mut H,
    entries: &[&str],
    queried: &str,
    ads_slot: bool,
) {
    for entry in entries {
        let needs_play_visible = *entry == SPECIAL_MAP_KEYS[1];
        let play_visible = needs_play_visible && host.play_screen_visible();
        let swap = screen_swap(entry, queried, ads_slot, play_visible);
        apply_screen_swap(host, entry, swap);
    }
}

// ---------------------------------------------------------------------------
// 6b. `AppMode`（+0x1704）、`GraphwarGameState`（+0x1705, C-09 结案）与完整 39+2 命令总线
// ---------------------------------------------------------------------------

/// 原版主模式枚举（`GraphwarRootNode` 字段 `+0x1704`）。
///
/// 档位：**观测**（Linux 与 Windows 命令总线全分支写入点交叉核对；构造期初值字节为 `1`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[repr(u8)]
pub enum AppMode {
    MainMenu = 0,
    Campaign = 1,
    Multiplayer = 2,
    PlayerSettings = 3,
    Replay = 4,
}

impl AppMode {
    /// 构造期写入 `[+0x1704]` 的初值（`1`；启动后由菜单命令覆写）。
    pub const DEFAULT_INIT: Self = Self::Campaign;

    /// 原始字节值（`0..=4`）。
    pub const fn as_u8(self) -> u8 {
        self as u8
    }

    /// 原始字节 → 枚举。
    pub const fn from_u8(raw: u8) -> Option<Self> {
        match raw {
            0 => Some(Self::MainMenu),
            1 => Some(Self::Campaign),
            2 => Some(Self::Multiplayer),
            3 => Some(Self::PlayerSettings),
            4 => Some(Self::Replay),
            _ => None,
        }
    }

    /// 退出对局 / 退出设置 / 断线确认时的返回目标屏（`exit_play`/`exit_game_setup`/`ok_disconnected` 共用）。
    pub const fn exit_screen(self) -> Screen {
        match self {
            Self::Campaign => Screen::Campaign,
            Self::Multiplayer => Screen::LanLobby,
            Self::Replay => Screen::ReplayLobby,
            Self::MainMenu | Self::PlayerSettings => Screen::MainMenu,
        }
    }
}

/// 原版 8 态客户端/对局状态（`0..=7`）。
///
/// 在 `GraphwarRootNode` 中，`[+0x1705]` 存的是 `Option<GraphwarGameState>`：
/// Rust 对 8 变体 `u8` 枚举采用 1 字节 niche 编码，**`8` 即 `Option::None`**（当
/// `backend.game_client` 为 `None` 时）。这一结论完整关闭了 `CONFLICTS.md` C-09。
/// 档位：**逐位/观测**。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[repr(u8)]
pub enum GraphwarGameState {
    Connecting = 0,
    Setup = 1,
    WaitingForFunctions = 2,
    CalculatingResults = 3,
    SynchronizingResults = 4,
    ExecutingResults = 5,
    EndingGame = 6,
    Disconnected = 7,
}

/// `Option<GraphwarGameState>::None` 的 1 字节 niche 编码值（构造期写入 `+0x1705` 的 `0x08`）。
pub const GAME_STATE_NONE_NICHE: u8 = 8;

/// 全部 8 个有效对局状态（按判别值升序）。
pub const ALL_GAME_STATES: [GraphwarGameState; 8] = [
    GraphwarGameState::Connecting,
    GraphwarGameState::Setup,
    GraphwarGameState::WaitingForFunctions,
    GraphwarGameState::CalculatingResults,
    GraphwarGameState::SynchronizingResults,
    GraphwarGameState::ExecutingResults,
    GraphwarGameState::EndingGame,
    GraphwarGameState::Disconnected,
];

impl GraphwarGameState {
    /// 原始判别值（`0..=7`）。
    pub const fn as_u8(self) -> u8 {
        self as u8
    }

    /// 原始判别值 → 枚举（`0..=7`）。
    pub const fn from_u8(raw: u8) -> Option<Self> {
        match raw {
            0 => Some(Self::Connecting),
            1 => Some(Self::Setup),
            2 => Some(Self::WaitingForFunctions),
            3 => Some(Self::CalculatingResults),
            4 => Some(Self::SynchronizingResults),
            5 => Some(Self::ExecutingResults),
            6 => Some(Self::EndingGame),
            7 => Some(Self::Disconnected),
            _ => None,
        }
    }

    /// 是否处于对局进行态（`WaitingForFunctions..=ExecutingResults`，即 `2..=5`）。
    pub const fn is_in_match(self) -> bool {
        matches!(
            self,
            Self::WaitingForFunctions
                | Self::CalculatingResults
                | Self::SynchronizingResults
                | Self::ExecutingResults
        )
    }
}

/// 按 Rust 1 字节 niche 编码解码 `[+0x1705]`：`0..=7 => Ok(Some(_))`、`8 => Ok(None)`。
pub const fn decode_optional_game_state(raw: u8) -> Result<Option<GraphwarGameState>, u8> {
    match GraphwarGameState::from_u8(raw) {
        Some(st) => Ok(Some(st)),
        None if raw == GAME_STATE_NONE_NICHE => Ok(None),
        None => Err(raw),
    }
}

/// 将 `Option<GraphwarGameState>` 编码为原始字节（`None => 8`）。
pub const fn encode_optional_game_state(state: Option<GraphwarGameState>) -> u8 {
    match state {
        Some(st) => st.as_u8(),
        None => GAME_STATE_NONE_NICHE,
    }
}

/// 默认断线提示文案（`GameStateManager` 未提供具体原因时的兜底）。档位：**观测**。
pub const DEFAULT_DISCONNECT_REASON: &str = "You have been disconnected.";

/// `GraphwarRootNode` 控制面核心状态（对应 `+0xb0`、`+0x15c8`、`+0x15cc`、`+0x1702..+0x1705`）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RootControlState {
    /// `[+0x1704]`：当前主模式（初值 `AppMode::Campaign = 1`）。
    pub app_mode: AppMode,
    /// `[+0x1705]`：上一帧观察到的客户端对局状态（初值 `None`，niche 编码 `8`）。
    pub previous_game_state: Option<GraphwarGameState>,
    /// `[+0xb0]`：当前选中的战役关卡键（例如 `"level_0"`；`None` 对应哨兵）。
    pub selected_level: Option<String>,
    /// `[+0x1702]`：是否正在导出摘要视频（`save_summary` 置位）。
    pub is_saving_summary: bool,
    /// `[+0x1703]`：是否正在等待权限回调（`request_permissions` 返回 `false` 时置位）。
    pub waiting_for_permissions: bool,
    /// `[+0x15c8]`：截图/录制捕获闸门。
    pub capture_active: bool,
    /// `[+0x15cc]`：捕获前等待帧数倒计数。
    pub capture_countdown: u32,
}

impl RootControlState {
    /// 构造期初值（与 `constructor_init_fields()` 逐字节对应：`00 / 00 / 01 / 08`）。
    pub fn new() -> Self {
        Self {
            app_mode: AppMode::DEFAULT_INIT,
            previous_game_state: None,
            selected_level: None,
            is_saving_summary: false,
            waiting_for_permissions: false,
            capture_active: false,
            capture_countdown: 0,
        }
    }
}

impl Default for RootControlState {
    fn default() -> Self {
        Self::new()
    }
}

/// `GraphwarRootNode::process` 状态迁移（`current != previous_game_state`）的宿主回调接口。
pub trait GameStateTransitionHost {
    fn on_show_screen(&mut self, screen: Screen);
    fn on_show_pop_up(&mut self, popup: Screen);
    fn on_check_save_level(&mut self) {}
    fn on_stop_client(&mut self) {}
    fn on_stop_server(&mut self) {}
    fn on_stop_lan_broadcaster(&mut self) {}
    fn on_stop_server_broker_handler(&mut self) {}
    fn on_drop_replay_player(&mut self) {}
    fn on_plane_clear_state(&mut self) {}
    fn on_update_end_game_pop_up(&mut self) {}
    fn on_save_game(&mut self) {}
    fn on_disconnect_reason(&self) -> Option<String> {
        None
    }
    fn on_set_disconnected_label(&mut self, _text: &str) {}
}

/// 执行一次 `GraphwarRootNode::process` 的对局状态迁移（8 态 + `None` 跳表语义）。
/// 返回是否触发了状态变化并写回 `state.previous_game_state`。档位：**观测**。
pub fn process_game_state_transition<H: GameStateTransitionHost + ?Sized>(
    state: &mut RootControlState,
    host: &mut H,
    current: Option<GraphwarGameState>,
) -> bool {
    let prev = state.previous_game_state;
    if current == prev {
        return false;
    }
    match current {
        Some(GraphwarGameState::Connecting) => {
            host.on_show_pop_up(Screen::ConnectingPopUp);
        }
        Some(GraphwarGameState::Setup) => {
            match state.app_mode {
                AppMode::Campaign => {
                    host.on_check_save_level();
                    if prev == Some(GraphwarGameState::EndingGame) {
                        host.on_stop_client();
                        host.on_stop_server();
                        host.on_show_screen(Screen::Campaign);
                    }
                }
                AppMode::Multiplayer => {
                    host.on_show_screen(Screen::GameSetup);
                }
                AppMode::Replay => {
                    host.on_show_screen(Screen::PlayScreen);
                }
                AppMode::MainMenu | AppMode::PlayerSettings => {}
            }
            host.on_plane_clear_state();
        }
        Some(st) if st.is_in_match() => {
            if prev.is_some() || state.app_mode == AppMode::Replay {
                host.on_show_screen(Screen::PlayScreen);
            }
        }
        Some(GraphwarGameState::EndingGame) => {
            host.on_update_end_game_pop_up();
            host.on_show_pop_up(Screen::EndGamePopUp);
        }
        Some(GraphwarGameState::Disconnected) => {
            let in_playable_mode = matches!(state.app_mode, AppMode::Campaign | AppMode::Multiplayer);
            if in_playable_mode {
                host.on_save_game();
            }
            let reason = host
                .on_disconnect_reason()
                .unwrap_or_else(|| DEFAULT_DISCONNECT_REASON.to_owned());
            host.on_stop_client();
            host.on_drop_replay_player();
            host.on_stop_server();
            host.on_stop_lan_broadcaster();
            host.on_stop_server_broker_handler();
            host.on_set_disconnected_label(&reason);
            if in_playable_mode {
                host.on_show_pop_up(Screen::DisconnectedPopUp);
            }
        }
        None => {}
        Some(_) => {}
    }
    state.previous_game_state = current;
    true
}

/// `add_bot_0..=add_bot_5` 对应的 6 档 AI 强度（档位：**逐位**）。
pub const ADD_BOT_STRENGTHS: [u32; 6] = [3, 10, 25, 100, 250, 1000];

/// 回放下一检查点命令键（UTF-8 3 字节 `\xe2\x8f\xad`）。档位：**逐位**。
pub const CMD_NEXT_CHECKPOINT: &str = "\u{23ed}";

/// 回放上一检查点命令键（UTF-8 6 字节 `\xe2\x8f\xae\xef\xb8\x8e`，含 U+FE0E 文本变体选择器）。档位：**逐位**。
pub const CMD_PREV_CHECKPOINT: &str = "\u{23ee}\u{fe0e}";

/// 除 `contains("level_")` 外的全部 38 条固定 `process_button_pressed` 命令键 + 2 条
/// `GraphwarBackend::button_pressed` 兜底键（合计 40 条固定键 + 1 条 `"level_"` 子串匹配 = 39 + 2 臂）。
pub const STATIC_BUTTON_COMMAND_KEYS: [&str; 40] = [
    "player_settings",
    "exit_player_settings",
    "campaign",
    CMD_NEXT_CHECKPOINT,
    "replay",
    CMD_PREV_CHECKPOINT,
    "add_bot",
    "join_ip",
    "exit_play",
    "add_bot_0",
    "add_bot_1",
    "add_bot_2",
    "add_bot_3",
    "add_bot_4",
    "add_bot_5",
    "save_clip",
    "play_pause",
    "start_level",
    "multiplayer",
    "create_game",
    "toggle_mute",
    "cancel_level",
    "join_join_ip",
    "toggle_names",
    "save_summary",
    "unlock_skins",
    "exit_campaign",
    "ask_exit_play",
    "cancel_add_bot",
    "exit_lan_lobby",
    "cancel_join_ip",
    "exit_game_setup",
    "ok_disconnected",
    "save_screenshot",
    "cancel_exit_play",
    "exit_replay_lobby",
    "cancel_connecting",
    "toggle_view_functions",
    "start_game",
    "fire",
];

/// `GraphwarRootNode::process_button_pressed` + `GraphwarBackend::button_pressed` 的完整穷举分派枚举
/// （39 + 2 条已验证分支 + 1 条未命中兜底）。档位：**逐位/观测**。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ButtonCommand<'a> {
    PlayerSettings,
    ExitPlayerSettings,
    Campaign,
    Level(&'a str),
    NextCheckpoint,
    Replay,
    PrevCheckpoint,
    AddBot,
    JoinIp,
    ExitPlay,
    AddBotTier(u8),
    SaveClip,
    PlayPause,
    StartLevel,
    Multiplayer,
    CreateGame,
    ToggleMute,
    CancelLevel,
    JoinJoinIp,
    ToggleNames,
    SaveSummary,
    UnlockSkins,
    ExitCampaign,
    AskExitPlay,
    CancelAddBot,
    ExitLanLobby,
    CancelJoinIp,
    ExitGameSetup,
    OkDisconnected,
    SaveScreenshot,
    CancelExitPlay,
    ExitReplayLobby,
    CancelConnecting,
    ToggleViewFunctions,
    BackendStartGame,
    BackendFire,
    Unhandled(&'a str),
}

/// 按原版 `process_button_pressed`（含前置检查、`contains("level_")`、长度跳表与后端兜底）
/// 的确切优先级分类一条命令键。档位：**逐位/观测**。
pub fn classify_button_command(cmd: &str) -> ButtonCommand<'_> {
    // 前置三分支：player_settings (15) / exit_player_settings (20) / campaign (8)
    match cmd {
        "player_settings" => return ButtonCommand::PlayerSettings,
        "exit_player_settings" => return ButtonCommand::ExitPlayerSettings,
        "campaign" => return ButtonCommand::Campaign,
        _ => {}
    }
    // Two-Way 子串匹配：contains("level_")（start_level / cancel_level 不含尾下划线，不冲突）
    if cmd.contains("level_") {
        return ButtonCommand::Level(cmd);
    }
    // 长度跳表 3..=21（35 条固定命令）
    match cmd {
        CMD_NEXT_CHECKPOINT => ButtonCommand::NextCheckpoint,
        "replay" => ButtonCommand::Replay,
        CMD_PREV_CHECKPOINT => ButtonCommand::PrevCheckpoint,
        "add_bot" => ButtonCommand::AddBot,
        "join_ip" => ButtonCommand::JoinIp,
        "exit_play" => ButtonCommand::ExitPlay,
        "add_bot_0" => ButtonCommand::AddBotTier(0),
        "add_bot_1" => ButtonCommand::AddBotTier(1),
        "add_bot_2" => ButtonCommand::AddBotTier(2),
        "add_bot_3" => ButtonCommand::AddBotTier(3),
        "add_bot_4" => ButtonCommand::AddBotTier(4),
        "add_bot_5" => ButtonCommand::AddBotTier(5),
        "save_clip" => ButtonCommand::SaveClip,
        "play_pause" => ButtonCommand::PlayPause,
        "start_level" => ButtonCommand::StartLevel,
        "multiplayer" => ButtonCommand::Multiplayer,
        "create_game" => ButtonCommand::CreateGame,
        "toggle_mute" => ButtonCommand::ToggleMute,
        "cancel_level" => ButtonCommand::CancelLevel,
        "join_join_ip" => ButtonCommand::JoinJoinIp,
        "toggle_names" => ButtonCommand::ToggleNames,
        "save_summary" => ButtonCommand::SaveSummary,
        "unlock_skins" => ButtonCommand::UnlockSkins,
        "exit_campaign" => ButtonCommand::ExitCampaign,
        "ask_exit_play" => ButtonCommand::AskExitPlay,
        "cancel_add_bot" => ButtonCommand::CancelAddBot,
        "exit_lan_lobby" => ButtonCommand::ExitLanLobby,
        "cancel_join_ip" => ButtonCommand::CancelJoinIp,
        "exit_game_setup" => ButtonCommand::ExitGameSetup,
        "ok_disconnected" => ButtonCommand::OkDisconnected,
        "save_screenshot" => ButtonCommand::SaveScreenshot,
        "cancel_exit_play" => ButtonCommand::CancelExitPlay,
        "exit_replay_lobby" => ButtonCommand::ExitReplayLobby,
        "cancel_connecting" => ButtonCommand::CancelConnecting,
        "toggle_view_functions" => ButtonCommand::ToggleViewFunctions,
        // 兜底：GraphwarBackend::button_pressed 仅处理 start_game 与 fire
        "start_game" => ButtonCommand::BackendStartGame,
        "fire" => ButtonCommand::BackendFire,
        other => ButtonCommand::Unhandled(other),
    }
}

/// 命令总线宿主回调：下游尚未全量接活的控制器通过 trait 挂钩表达，不猜实现。
pub trait CommandBusHost {
    fn on_show_screen(&mut self, screen: Screen);
    fn on_show_pop_up(&mut self, popup: Screen);
    fn on_populate_join_level_popup(&mut self, _level_key: &str) {}
    fn on_is_leader_local(&self) -> bool {
        false
    }
    fn on_start_server(&mut self) {}
    fn on_stop_server(&mut self) {}
    fn on_start_client_to_local_server(&mut self) {}
    fn on_start_client_to_remote_server(&mut self, _addr: std::net::SocketAddr) {}
    fn on_stop_client(&mut self) {}
    fn on_setup_level(&mut self, _level_key: &str) {}
    fn on_check_save_level(&mut self) {}
    fn on_save_game(&mut self) {}
    fn on_start_lan_broadcaster(&mut self) {}
    fn on_stop_lan_broadcaster(&mut self) {}
    fn on_start_server_broker_handler(&mut self) {}
    fn on_stop_server_broker_handler(&mut self) {}
    fn on_request_add_bot(&mut self, _strength: u32) {}
    fn on_read_join_ip_text(&self) -> String {
        String::new()
    }
    fn on_toggle_mute(&mut self) {}
    fn on_set_hidden_muted(&mut self, _muted: bool) {}
    fn on_toggle_names(&mut self) {}
    fn on_toggle_view_functions(&mut self) {}
    fn on_replay_update(&mut self) {}
    fn on_replay_toggle_pause(&mut self) {}
    fn on_replay_is_paused(&self) -> bool {
        false
    }
    fn on_replay_next_checkpoint(&mut self) {}
    fn on_replay_prev_checkpoint(&mut self) {}
    fn on_replay_first_checkpoint(&mut self) {}
    fn on_enable_replay_buttons(&mut self) {}
    fn on_disable_replay_buttons(&mut self) {}
    fn on_enable_play_chat_button(&mut self, _enabled: bool) {}
    fn on_setup_clear_state(&mut self) {}
    fn on_plane_clear_state(&mut self) {}
    fn on_plane_update_entities(&mut self) {}
    fn on_plane_queue_redraw(&mut self) {}
    fn on_play_screen_clear_state(&mut self) {}
    fn on_play_screen_queue_redraw(&mut self) {}
    fn on_request_permissions(&mut self) -> bool {
        true
    }
    fn on_start_video_clip(&mut self) {}
    fn on_start_video_summary(&mut self) {}
    fn on_drop_video_writer(&mut self) {}
    fn on_iap_unlock_skins(&mut self) {}
    fn on_backend_button_pressed(&mut self, _cmd: &str) {}
}

fn show_exit_screen_for_mode<H: CommandBusHost + ?Sized>(app_mode: AppMode, host: &mut H) {
    match app_mode {
        AppMode::Campaign => host.on_show_screen(Screen::Campaign),
        AppMode::Multiplayer => {
            host.on_start_lan_broadcaster();
            host.on_start_server_broker_handler();
            host.on_show_screen(Screen::LanLobby);
        }
        AppMode::Replay => host.on_show_screen(Screen::ReplayLobby),
        AppMode::MainMenu | AppMode::PlayerSettings => host.on_show_screen(Screen::MainMenu),
    }
}

/// 执行完整 `GraphwarRootNode::process_button_pressed`（39 臂 + 2 后端兜底臂）。
/// 返回实际命中的 [`ButtonCommand`]。档位：**逐位/观测**。
pub fn process_button_pressed<'a, H: CommandBusHost + ?Sized>(
    state: &mut RootControlState,
    host: &mut H,
    cmd: &'a str,
) -> ButtonCommand<'a> {
    let parsed = classify_button_command(cmd);
    match parsed {
        ButtonCommand::PlayerSettings => {
            state.app_mode = AppMode::PlayerSettings;
            host.on_show_screen(Screen::PlayerScreen);
        }
        ButtonCommand::ExitPlayerSettings => {
            state.app_mode = AppMode::MainMenu;
            host.on_show_screen(Screen::MainMenu);
        }
        ButtonCommand::Campaign => {
            state.app_mode = AppMode::Campaign;
            host.on_show_screen(Screen::Campaign);
        }
        ButtonCommand::Level(level_key) => {
            state.selected_level = Some(level_key.to_owned());
            host.on_populate_join_level_popup(level_key);
            host.on_show_pop_up(Screen::JoinLevelPopUp);
        }
        ButtonCommand::NextCheckpoint => {
            if state.app_mode == AppMode::Replay {
                host.on_replay_next_checkpoint();
            }
        }
        ButtonCommand::Replay => {
            host.on_replay_update();
            host.on_enable_replay_buttons();
            host.on_enable_play_chat_button(false);
            state.app_mode = AppMode::Replay;
            host.on_show_screen(Screen::ReplayLobby);
        }
        ButtonCommand::PrevCheckpoint => {
            if state.app_mode == AppMode::Replay {
                host.on_plane_clear_state();
                host.on_play_screen_clear_state();
                host.on_replay_prev_checkpoint();
                host.on_plane_queue_redraw();
            }
        }
        ButtonCommand::AddBot => {
            if host.on_is_leader_local() {
                host.on_show_pop_up(Screen::AddBotPopUp);
            }
        }
        ButtonCommand::JoinIp => {
            host.on_show_pop_up(Screen::JoinIpPopUp);
        }
        ButtonCommand::ExitPlay => {
            match state.app_mode {
                AppMode::Campaign => {
                    host.on_check_save_level();
                    host.on_show_screen(Screen::Campaign);
                }
                AppMode::Multiplayer => {
                    host.on_start_lan_broadcaster();
                    host.on_start_server_broker_handler();
                    host.on_show_screen(Screen::LanLobby);
                }
                AppMode::Replay => {
                    host.on_show_screen(Screen::ReplayLobby);
                }
                AppMode::MainMenu | AppMode::PlayerSettings => {
                    host.on_show_screen(Screen::MainMenu);
                }
            }
            if matches!(state.app_mode, AppMode::Campaign | AppMode::Multiplayer) {
                host.on_save_game();
            }
            host.on_set_hidden_muted(false);
            state.selected_level = None;
            host.on_stop_client();
            host.on_stop_server();
            host.on_drop_video_writer();
        }
        ButtonCommand::AddBotTier(tier) => {
            let strength = ADD_BOT_STRENGTHS[tier as usize];
            host.on_request_add_bot(strength);
            host.on_show_screen(Screen::GameSetup);
        }
        ButtonCommand::SaveClip => {
            host.on_start_video_clip();
            host.on_disable_replay_buttons();
            host.on_play_screen_queue_redraw();
            host.on_plane_queue_redraw();
        }
        ButtonCommand::PlayPause => {
            if state.app_mode == AppMode::Replay {
                host.on_replay_toggle_pause();
                let paused = host.on_replay_is_paused();
                host.on_set_hidden_muted(paused);
            }
        }
        ButtonCommand::StartLevel => {
            if let Some(level_key) = state.selected_level.clone() {
                host.on_start_server();
                host.on_start_client_to_local_server();
                host.on_setup_level(&level_key);
            }
        }
        ButtonCommand::Multiplayer => {
            host.on_start_lan_broadcaster();
            host.on_start_server_broker_handler();
            state.app_mode = AppMode::Multiplayer;
            host.on_show_screen(Screen::LanLobby);
        }
        ButtonCommand::CreateGame => {
            host.on_start_server();
            host.on_start_client_to_local_server();
        }
        ButtonCommand::ToggleMute => {
            host.on_toggle_mute();
        }
        ButtonCommand::CancelLevel => {
            state.selected_level = None;
            host.on_show_screen(Screen::Campaign);
        }
        ButtonCommand::JoinJoinIp => {
            let text = host.on_read_join_ip_text();
            if let Ok(addr) = text.parse::<std::net::SocketAddr>() {
                host.on_start_client_to_remote_server(addr);
            }
        }
        ButtonCommand::ToggleNames => {
            host.on_toggle_names();
            host.on_plane_update_entities();
        }
        ButtonCommand::SaveSummary => {
            state.capture_active = true;
            state.capture_countdown = 1;
            state.is_saving_summary = true;
            if !host.on_request_permissions() {
                state.waiting_for_permissions = true;
            }
            host.on_start_video_summary();
            host.on_replay_first_checkpoint();
            host.on_plane_clear_state();
            host.on_disable_replay_buttons();
        }
        ButtonCommand::UnlockSkins => {
            host.on_iap_unlock_skins();
        }
        ButtonCommand::ExitCampaign => {
            state.selected_level = None;
            state.app_mode = AppMode::MainMenu;
            host.on_show_screen(Screen::MainMenu);
        }
        ButtonCommand::AskExitPlay => match state.app_mode {
            AppMode::Campaign | AppMode::Multiplayer => {
                host.on_show_pop_up(Screen::ConfirmPlayExitPopUp);
            }
            AppMode::Replay => {
                host.on_show_screen(Screen::ReplayLobby);
                host.on_set_hidden_muted(false);
                state.selected_level = None;
                host.on_stop_client();
                host.on_stop_server();
                host.on_drop_video_writer();
            }
            AppMode::MainMenu | AppMode::PlayerSettings => {}
        },
        ButtonCommand::CancelAddBot => {
            host.on_show_screen(Screen::GameSetup);
        }
        ButtonCommand::ExitLanLobby => {
            host.on_stop_lan_broadcaster();
            host.on_stop_server_broker_handler();
            state.app_mode = AppMode::MainMenu;
            host.on_show_screen(Screen::MainMenu);
        }
        ButtonCommand::CancelJoinIp => {
            host.on_start_lan_broadcaster();
            host.on_start_server_broker_handler();
            host.on_show_screen(Screen::LanLobby);
        }
        ButtonCommand::ExitGameSetup => {
            host.on_stop_client();
            host.on_stop_server();
            host.on_setup_clear_state();
            show_exit_screen_for_mode(state.app_mode, host);
        }
        ButtonCommand::OkDisconnected => {
            host.on_stop_client();
            host.on_stop_server();
            show_exit_screen_for_mode(state.app_mode, host);
        }
        ButtonCommand::SaveScreenshot => {
            state.capture_active = true;
            state.capture_countdown = 1;
            if !host.on_request_permissions() {
                state.waiting_for_permissions = true;
            }
            host.on_disable_replay_buttons();
            host.on_play_screen_queue_redraw();
            host.on_plane_queue_redraw();
        }
        ButtonCommand::CancelExitPlay => {
            host.on_show_screen(Screen::PlayScreen);
        }
        ButtonCommand::ExitReplayLobby => {
            host.on_disable_replay_buttons();
            host.on_enable_play_chat_button(true);
            state.app_mode = AppMode::MainMenu;
            host.on_show_screen(Screen::MainMenu);
        }
        ButtonCommand::CancelConnecting => {
            host.on_stop_client();
            host.on_stop_server();
            host.on_start_lan_broadcaster();
            host.on_start_server_broker_handler();
            host.on_show_screen(Screen::LanLobby);
        }
        ButtonCommand::ToggleViewFunctions => {
            host.on_toggle_view_functions();
            host.on_plane_update_entities();
        }
        ButtonCommand::BackendStartGame
        | ButtonCommand::BackendFire
        | ButtonCommand::Unhandled(_) => {
            host.on_backend_button_pressed(cmd);
        }
    }
    parsed
}

// ---------------------------------------------------------------------------
// 7. 未知清单（照实写；`AGENTS.md` §0 第 3 条）
// ---------------------------------------------------------------------------
//
// 1. `[+0x1705]`（GAME_STATE）的枚举定义：候选值至少 {1,6,7,8}、比较点 {6,8}，
//    但没有一个值能对上 `docs/14` §2 的 6 态服务端状态机。缺：`0x3a8a09` 处 `r15b`
//    的完整定值分析（本轮只取了紧邻的 `mov $N,%r15b`）。
// 2. `0x3b0830` 的**全部**命令键：已解 12 条（[`Command`]）；函数体还有
//    8 / 0x14 / 0xf / 6 / 3… 等长度分支没过完。缺：131 KB 反编译的逐分支审计。
// 3. `background` 这个键从哪来：全库无独立字面量、无重定位引用（见 [`SPECIAL_MAP_KEYS`]）。
//    ⇒ 该分支可能是死分支/防御性代码，也可能屏表的键不是取自 `.rodata` 的 `&'static str`。
// 4a. 【T97 结案】**`+0xb0` 的写入点**（T71 §123.8 第 4 条要的 `mov …,0xb0(%reg)` 全 `.text` 扫描）：
//    在 `graphwar_root_node.rs` 归属的函数内**共 6 条**（脚本：`python3` 逐条 capstone 解 `.text`
//    152 万条指令，按 `.eh_frame` FDE 归属；正对照命中已知的 `0x3b50d4`）：
//    * `0x3a2ae9 mov qword [r15+0xb0], rbp` —— 在构造器 [`FN_CONSTRUCT`]（`0x3a22f0`）里 ⇒ **初值**；
//    * `0x3b2e1d mov qword [rbx+0xb0], r14` —— `r14` 由 `0x3b2df0 movabs r14,0x8000000000000000`
//      给出 ⇒ **就是哨兵**（= [`save_level::LEVEL_KEY_SENTINEL`]）；且 `0x3b2dfa..0x3b2e17` 是
//      「旧值是哨兵就不 dealloc」的闸（`0x3b2e01 mov rax,rsi; neg rax; jo 0x3b2e1d`）
//      ⇒ 哨兵语义 = **"还没有关卡标识"**，不再需要额外证据；
//    * `0x3b0dc7` / `0x3b2db2` / `0x3b401a` / `0x3b418d` —— 写新值的 ptr，紧跟一条
//      `mov qword [rbx+0xb8], …` ⇒ `+0xb0` 是一个 **16 字节 `String`**（`+0xb0` ptr、`+0xb8` cap/len），
//      不是裸 8 字节字。
//    前五条全部落在 [`FN_COMMAND_BUS`]（`0x3b0830` = `process_button_pressed`）里 ⇒
//    **关卡标识只由「命令总线」写**（`check_save_level` 只读不写：全 `.text` 只有 `0x3afd0a cmp`）。
//    ⚠️ 仍未证：那 5 处写的是**哪个**键（要靠运行时观测 `[+0xb0]` 的字节内容）。
// 4b. 【T97】**`+0x1f8` 的写入点在**本模块归属内是 **0 条**：全 `.text` 写 `[reg+0x1f8]` 共 19 条
//    （排除栈槽），其中唯一落在 527 归属里的是 `graphwar_setup_control.rs` 的 `0x4d4b99`
//    （另一个类）⇒ `check_save_level` 读的那个 qword 是**别人写进去的**（Rc 载荷里的对象指针）。
//    ⇒ 该闸门**语义仍未解**（缺：`[+0x1f8]` 的 Rc 是谁的、谁在构造它）。
// 4c. 【T97】**`GATE_B`（`+0x1703`）写点已闭合**：全 `.text` 写 3 条 ——
//    `0x3b2130` / `0x3b3ad4`（都 `=1`，都在 [`FN_COMMAND_BUS`] 里）；
//    `0x3b50d4`（`=0`，在 `request_permissions_result`，T71 已落码）。
//    读 2 条：`0x3a57ad` / `0x3a61ec`（都在 `process`）。⇒ 置位 = 命令总线，清零 = 权限回调。
// 4. `0x9ba978` / `0x9baa20` / `0x9baa10` / `0x9ba720` / `0x39fe10` 的引擎侧符号：
//    只能确认「收 bool」「返回 bool」「收 (out, gd, name, len, 8, 0)」「收一个临时值」。
// 5. `[+0x15d8]` 构造期写 `1e9` 与 §15.3 的「String + 长度落点」两说未合。
// 6. 屏表 V 的确切类型、`upcast_ref` 的目标类名、`HashMap` 的**迭代序**。
// 7. `0x3a22f0` 到底是构造器还是 `Clone::clone`（见 [`FN_CONSTRUCT`] 的注）。
// 8. `0x3a5760` 的 Rust 形状：20288 字节 / 64 个直接调用目标，极可能是 `_process` 级入口
//    + 大量内联；本文件只给它的一小段（进 `PlayScreen` 那条路）落了码。
// 9. `ConfirmPlay`(11) / `ExitPopUp`(9) 这两个键在代码里**没有**以 11/9 长度出现的证据：
//    唯一一处 `lea 0x1bdb0d` 配的是长度 20，而那 20 字节正好是
//    `"ConfirmPlayExitPopUp"`（`0x3b3783` → 尾调用 `0x3af700`）。它到底是
//    「原版写错了键名（于是查不到、无动作）」还是「屏表里真有一个 20 字节的键」，**未解**。

// ---------------------------------------------------------------------------
// 8. `check_save_level`（`0x3afcf0`）与 `request_permissions_result`（`0x3b4ec0`）
//    —— 2026-11-27（T71）按指令落码；本节的**纯逻辑**放在这里（不带 gdext 也能编），
//    两个方法体挂在该文件末尾的 `impl GraphwarRootNode` 上（那个 impl 在
//    `#[cfg(feature = "gdext-bindings")] mod node_class` 里，见该模块头注）。
// ---------------------------------------------------------------------------
//
// 两条都是 `GraphwarRootNode` 的 **v2 真名**方法（`fixtures/boundary_audit.tsv` 的
// `v2唯一锚`；`docs/02-module-map.md` §18.3 给了 `x86 地址 → 原版源行`：
// `check_save_level` = `0x3afcf0` ↔ `graphwar_root_node.rs:656`、
// `request_permissions_result` = `0x3b4ec0` ↔ `:861`）。本轮之前**只有地址、没有函数体**
// （`fixtures/function_coverage.tsv` 判 F3 `register-only` / `named-miss`）。
// 逐条反汇编、判决与门槛读数见 `docs/06-verification.md` (6-120)；台账见 `fixtures/f3_heavy_anchors.tsv`。
//
// 落码口径：本文件**不调 Godot**（见文件头「本文件不做什么」），所以这里落的是
// **纯逻辑 + 显式输入**：原版从 `self` 的固定偏移读字段、从 `Rc<RefCell<_>>` 里取对象，
// 这里把这些都变成入参，由调用方（节点层或测试）负责喂。字段偏移一律保留，
// 因为**偏移本身就是证据**（每一条都能指到一条 `mov/cmp [reg+off]`）。

/// `check_save_level` 用到的 `GraphwarRootNode` 字段偏移与判据常数。
/// 档位：**观测**（每条都给了指令地址；地址口径 ELF vaddr）。
pub mod save_level {
    /// `self+0x1668` = 对局控制器（`Rc<RefCell<_>>`：`+0` 强引用计数、
    /// `+0x10` 借用标记、`+0x18` 载荷）。同 [`super::field::PLAY_CONTROL`]。
    pub const PLAY_CONTROL: usize = 0x1668;
    /// 载荷 `+0x1e0`（= 单元 `+0x1f8`）那个 qword：**为 0 就直接返回**。
    /// 判据：`0x3afd43` `cmp qword [r14+0x1f8], 0` / `0x3afd4b je`。
    /// 语义**未知**（候选：控制器是否已挂上某个子对象）——缺的证据：该字段的写入点。
    pub const PLAY_CONTROL_GATE: usize = 0x1f8;
    /// 载荷 `+0x220`（= 单元 `+0x238`）= 模块容器 `Rc<RefCell<>>`（`docs/16` §41）。
    /// 判据：`0x3afd51` `mov r12,[r14+0x238]`。
    pub const MODULE_CONTAINER: usize = 0x238;
    /// `get_module::<T>()` 返回对象 `+0x137` 的 bool：**非 0 就不写存档**。
    /// 判据：`0x3afd95` `movzx ebp, byte [rax+0x137]` + `0x3afdb0 test bpl,bpl`。
    /// 哪个 manager、哪一位**未知**（缺：`0x46be70` 的 `TypeId`）。
    pub const MODULE_FLAG: usize = 0x137;
    /// `self+0x16d0` = 战役控制器（`None` ⇒ 不写）。判据：`0x3afdb5` `mov r14,[rbx+0x16d0]`。
    /// ⚠️ 与 [`super::field::OTHER_CONTROL`]（`0x16c8`）**不是**同一个字段（旧注释未区分）。
    pub const CAMPAIGN_CONTROL: usize = 0x16d0;
    /// `self+0xb0`：它同时是「关卡标识」那个 `&String` 实参（`0x3afddb mov rsi,rbx`，
    /// `rbx = self+0xb0`，随后 `call 0x4183b0` 的第 2 实参），又是一个 8 字节字。
    /// 那 8 字节位**未知**（候选：`Option`/`GString` 的 niche 哨兵、或"未初始化"标记）。
    pub const LEVEL_KEY: usize = 0xb0;
    /// `[+0x1705]`（[`super::field::GAME_STATE`]）必须等于这个值才继续。
    /// 判据：`0x3afd1a` `cmp byte [rdi+0x1705], 6` / `0x3afd21 jne`。
    /// ⚠️ 该枚举的**定义没解出来**（见未知清单第 1 条）⇒ 这里只给原始判别值，**不命名**。
    pub const REQUIRED_GAME_STATE: u8 = 6;
    /// `[self+0xb0]` 与之相等就直接返回。判据：`0x3afcfc` `movabs r15,0x7fff…ff`、
    /// `0x3afd06` `lea rax,[r15+1]`、`0x3afd0a` `cmp [rdi+0xb0],rax` ⇒ `i64::MAX as u64 + 1`。
    pub const LEVEL_KEY_SENTINEL: u64 = (i64::MAX as u64) + 1;
    /// 写存档那一步的**唯一**被调者：`0x3afdde` `call 0x4183b0`
    /// （= `campaign.save` 的写者；`addr_probe.py callers 0x4183b0` = 全 `.text` 仅此 1 处）。
    pub const SAVE_WRITER: u64 = 0x41_83b0;
}

/// `check_save_level` 的判定结果。档位：**观测**（每个变体 = 一条返回指令）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SaveLevelDecision {
    /// `0x3afd11` / `0x3afd21` / `0x3afd4b` / `0x3afdb3` / `0x3afdbf`：直接返回。
    NotNow(SaveLevelSkip),
    /// `0x3afdde`：调 `0x4183b0`（`campaign.save` 的写者），实参 = (战役控制器载荷, `&self+0xb0`)。
    SaveCurrentLevel,
}

/// `SaveLevelDecision::NotNow` 的五个早退点（顺序 = 指令顺序）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SaveLevelSkip {
    /// `0x3afd11`：`[self+0xb0] == 0x8000_0000_0000_0000`。
    LevelKeySentinel,
    /// `0x3afd21`：`[self+0x1705] != 6`。
    GameStateNotRequired,
    /// `0x3afd4b`：对局控制器载荷 `+0x1e0`（单元 `+0x1f8`）为 0。
    PlayControlGate,
    /// `0x3afdb3`：`get_module::<T>()` 对象的 `+0x137` 非 0。
    ModuleFlagSet,
    /// `0x3afdbf`：`self+0x16d0`（战役控制器）为 `None`。
    NoCampaignControl,
}

/// `check_save_level` 的输入（= 原版从 `self` 与两个 `Rc<RefCell<_>>` 里读到的全部东西）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SaveLevelInputs {
    /// `[self+0xb0]` 那 8 字节（原样，不解释；见 [`save_level::LEVEL_KEY`]）。
    pub level_key_word: u64,
    /// `[self+0x1705]`。
    pub game_state: u8,
    /// 对局控制器 `[载荷+0x1e0]` 是否非 0（原版 `[单元+0x1f8] != 0`）。
    pub play_control_gate: bool,
    /// `get_module::<T>()` 对象的 `[+0x137] != 0`。
    ///
    /// 原版这一跳是 `ModuleContainer::get_module::<T>().unwrap()`：`0x3afd73` 取 `Option`、
    /// `0x3afd78` 为 `None` 时走 `0x3afe16` 的 panic（panic 的 `Location` 指向
    /// **`src/graphwar_game_client.rs:152:22`**，说明那个 `.unwrap()` 写在该文件、被内联进本函数）。
    /// 本模型把"模块在不在"也当输入：`None` ⇒ 原版**会 panic**，这里也用 panic（不静默返回）。
    pub module_flag: Option<bool>,
    /// 战役控制器在不在（`self+0x16d0` 是否 `Some`）。
    pub campaign_control: bool,
}

/// `request_permissions_result`（`0x3b4ec0`）用的偏移与字面量。档位：**观测**。
pub mod permissions_result {
    /// `self+0x16b0` = 日志缓冲：`Rc<RefCell<Vec<String>>>`。
    ///
    /// 判据：`0x3b4ff2` `mov r12,[r15+0x16b0]`；`0x3b4ff9`/`0x3b5014`/`0x3b50ad` 是
    /// `RefCell` 的 borrow/释放（`[单元+0x10]` = 借用标记，`[单元+0x18]` = `Vec` 头：
    /// `+0x18` ptr、`+0x20` cap、`+0x28` len）；`0x3b5093` `lea rcx,[r15+r15*2]` +
    /// `0x3b5097` 三个 qword 写入 ⇒ **元素 24 字节 = `String`**。
    pub const LOG_BUFFER: usize = 0x16b0;
    /// `self+0x1703` = [`super::field::GATE_B`]：本函数把它**写 0**。
    /// 判据：`0x3b50d4` `mov byte [rax+0x1703], 0`（`field::GATE_B` 的注里早就登记了这条
    /// 写入点，本轮才知道它属于哪个函数）。另外两个写 1 的点是 `0x3b2130` / `0x3b3ad4`。
    pub const GATE_B: usize = 0x1703;
    /// 消息前缀，`.rodata` `0x1a95d0`（首字节 `0x1e` = **长度 30**，串从 `0x1a95d1` 起）。
    /// 档位：**逐位**（字节读回 = `"Request permissions returned. "`，30 字节）。
    pub const MESSAGE_PREFIX: &str = "Request permissions returned. ";
    /// 那个「取虚表第 0x11e0 项调用」的全局单例槽：`0x3b50db` `mov rax,[0x9c18f0]`、
    /// `0x3b50e2` `movzx ecx, byte [rax+0x14f0]`、`0x3b50f6` `call [rax+0x11e0]`。
    /// **未定名**（缺：`0x9c18f0` 这个类的符号）⇒ 本文件不模拟它。
    pub const GLOBAL_HOOK: u64 = 0x9c_18f0;
}

/// 一次权限询问的结果（`request_permissions_result` 的三个入参去掉 `self`）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PermissionsResult {
    /// 第 2 实参（`0x3b4ed4` `mov [rsp+0x50], rsi`）：权限名（字符串类）。
    pub permission: String,
    /// 第 3 实参的低字节（`0x3b4ed9` `mov [rsp+6], dl`）：是否授予。
    pub granted: bool,
}

// ---------------------------------------------------------------------------
// 9. `get_media_storage_path`（Linux `0x3b00d0`，FDE `0x754` / **Android `0x3a670c`，
//    1596 字节**）—— 2026-11-28（T97）按指令落码
// ---------------------------------------------------------------------------
//
// 这是 `docs/06-verification.md` (6-123.8) 第 2 条挂了两轮的那条「引擎耦合最重」的真缺口：527 台账的
// F3 `named-miss`（**全模块唯一 `real-missing`**，`fixtures/gap_rootnode.tsv` 的第 21 行）。
//
// ## 身份（观测）
// * 真名 = `graphwar_root_node::GraphwarRootNode::get_media_storage_path`
//   —— Android 2.0.60 `.symtab`（未剥离）的 demangle 名逐字如此，`st_size = 1596`；
//   Linux 侧对应 **`0x3b00d0`**：`panic::Location` 只有一条 `src/graphwar_root_node.rs:904:9`
//   （`tools/addr_probe.py locs 0x3b00d0`），与 Android 侧同名函数体的唯一 `.rs` 键相同 ⇒ 配对。
// * 调用者 **3 处、全在 `process`（`0x3a5760`）**：`0x3a59d8` / `0x3a6ec3` / `0x3a7c2a`
//   （`tools/addr_probe.py callers 0x3b00d0`）。三处的实参准备**逐条相同**：
//   `mov rax,[rbx+0x16b0]; inc qword ptr [rax]`（`Rc` 克隆+溢出闸）→ `mov rsi,[rbx+0x16b0]`
//   → `lea rdi,[rsp+0xb0]`（sret）⇒ **第 1 实参 = `self+0x16b0` 那个 `Rc<RefCell<Vec<String>>>`**。
// * 返回值**立刻被 `DirAccess::make_dir_recursive_absolute` 用掉**：`0x3a6ed8 call 0x3ea170`
//   （该函数 `.rodata` 串 `'make_dir_'`，`fixtures/callgraph_roles.tsv:411` 标 `io-file`）
//   ⇒ 本函数返回的是**目录路径**，不是文件名。
//
// ## 已钉死的指令（每条都是一个常数或一次引擎调用；地址 = ELF vaddr）
//
// | # | 指令 | 读数 |
// |---|---|---|
// | 1 | `0x3b00ee call *0x9ba748` → `0x8ba080` | `Os::singleton()`（`0x8ba080` = `lea rdi,[0x9c1750]; jmp 0x8a2a80`，16 字节纯壳） |
// | 2 | `0x3b00fe lea rsi,[0x1bd8f2]` + `edx=0xa` + `call 0x4072a0` | `RawGd::check_rtti("upcast_ref")`（**长度 10** = `edx`；串 `'upcast_ref'`） |
// | 3 | `0x3b0119 mov esi,6` / `0x3b011e xor edx,edx` / `0x3b0120 call *0x9baa38` → `0x8b5bc0` | `Os::get_system_dir_full(dir=**6**, shared_storage=**false**)`（`0x8b5bc0` 800 B，串 `'get_system_dir'`） |
// | 4 | `0x3b0133 call *0x9ba768` → `0x74b510` | `chrono::Utc::now()`（Android 侧同名 `bl` 目标逐个对上） |
// | 5 | `0x3b0197 call *0x9ba718` → `0x91ded0` | `core::fmt::format`（`Arguments{pieces,args}` → String） |
// | 6 | `0x3b02a3 call *0x9ba8e0` → `0x8b6140` | `Os::get_name()` → String（688 B，串 `'get_name'`） |
// | 7 | `0x3b0305..0x3b031f` | `len==3` ∧ `word[0]^0x4f69==0` ∧ `byte[2]^0x53==0` ⇒ 与 **`"iOS"`** 比较（`0x4f69`=LE`"iO"`、`0x53`=`'S'`） |
// | 8 | `0x3b0463 call *0x9baa40` → `0x8901d0` | `ProjectSettings::singleton()`（= `lea rdi,[0x9c1590]; jmp 0x8a2d80`） |
// | 9 | `0x3b0489 lea rsi,[0x1bda84]` + `0x3b0495 mov edx,0x16` + `0x3b049a call 0x39f290` | `ProjectSettings::globalize_path("user://graphwar_media/")`（**长度 0x16 = 22**，`.rodata` 那一串是 `"user://graphwar_media/level_replay"`，切在 `/` 上 ⇒ **带尾斜杠**；后接的 `"level_replay"` 不在本函数里用） |
// | 10 | `0x3b03cc movabs rax,0x617768706172472f` + `0x3b03da mov byte [r15+rsi+8],0x72` + `0x3b03e0 add rsi,9` | 追加字面量 **`"/Graphwar"`**（9 字节：`/`,`G`,`r`,`a`,`p`,`h`,`w`,`a` + `'r'`），且**先写进备用容量**、`rsi += 9` ⇒ 内联的 `String::push_str`。⚠️ 这一处只在**非 iOS** 分支（`0x3b03cc` 在 `0x3b0335`→`0x3b04c3` 那条路上）|
// | 11 | `0x3b0644 mov edx,9` + `0x3b0654 call 0x461100` | 容量不够时的 `RawVecInner::reserve(additional=**9**)`（与 #10 的 9 字节一致） |
// | 12 | `0x3b0203..0x3b0255` | 往那个 `Rc<RefCell<Vec<String>>>` 里 **push 一个 `String`**：`0x3b0235 lea rcx,[rbp*2]; add rcx,rbp` = `len*3` ⇒ 元素**步长 24 字节**；`[单元+0x10]` 借用标记（`0x3b01b5` 读、`0x3b01c8` 写 `-1`、`0x3b0255 inc` 复原） |
// | 13 | `0x3b02f5` / `0x3b0398` / `0x3b0503` `test al,al` + `jne <panic>` | 三处 `write!` 类调用失败即 panic；panic 串 = `.rodata 0x1bdbd2` 前 **0x37=55** 字节 `"a Display implementation returned an error unexpectedly"` |
// | 14 | `0x3b0543..0x3b0552` | 结尾 `dec qword [rsi]; jne; call 0x525200` = 放掉第 1 实参那个 `Rc` |
//
// ## 结论（观测）与**推断**（逐条写明缺什么）
// * **观测**：目录来源是「iOS ⇒ `ProjectSettings::globalize_path("user://graphwar_media/")`（尾斜杠自带，**不**再追加前缀）；
//   其它平台 ⇒ `Os::get_system_dir_full(6, _)` + `"/Graphwar"`」这条二分支；
//   时间戳来自 `Utc::now()`；结果被 push 进 `[+0x16b0]` 的 `Vec<String>` 并返回给
//   `make_dir_recursive_absolute`。
// * **推断 1**：`"/Graphwar"` 与**时间戳串**的先后顺序。两处追加点（`0x3b03cc` 写字面量、
//   `0x3b03e7` 的 `push_str`）只能证明「字面量在某个已有内容的 String 尾部」；
//   时间戳串是通过 `core::fmt::format`（#5）产生、并被 push 进 Vec 的那个 24 字节元素
//   （`0x3b00830` 一带的 `stp/st` 三字写入）—— **本模型取 `base + "/Graphwar" + stamp`**。
//   缺的证据：Android 侧 `0x3a67bc..0x3a6834` 那段寄存器别名（`x20/x21/x24/x26/x27` 谁是谁）
//   要逐条做活跃性分析，或者运行时 hook `make_dir_recursive_absolute` 读实参（一次真机即可定案）。
// * **推断 2**：`Vec<String>` 是「已建过的目录缓存」还是「日志行缓冲」。
//   支持缓存说：调用者拿返回值去建目录（#把 0x3ea170）；`permissions_result` 明确把
//   `[+0x16b0]` 当**日志缓冲**（`docs/06-verification.md` (6-120)）。两者都在用同一字段 ⇒ 本文件按「缓存」建模，
//   **不**声称它同时是日志。缺的证据：`[+0x16b0]` 的其它使用者（`callers` 全扫）。
// * **推断 3**：#13 的三处 `write!` 中至少一处是把上面拼好的字符串**格式化进**结果，
//   但具体 `pieces` 内容读不出（`.rodata 0x1a602c` 是**日志记录表**而不是纯 `&str`：它写着
//   `src/graphwar_root_node.rs:904`，正是本函数的 Location ⇒ 那两条 `format` 是**日志**）。
//
// 档位：**观测**（身份/分支/常数/调用链）＋ 三条明写的**推断**（顺序/字段用途/格式化细节）。

/// `get_media_storage_path` 用到的字段偏移与字面量。档位：**观测**（每条都指到一条指令）。
pub mod media_path {
    /// `self+0x16b0` = 那个 `Rc<RefCell<Vec<String>>>`（调用点 `0x3a59b6`/`0x3a59c6`、
    /// `0x3a6ea4`/`0x3a6eb4` 各克隆一次）。与 [`super::permissions_result::LOG_BUFFER`] **同一偏移**。
    pub const PATH_CACHE: usize = 0x16b0;
    /// `0x3b0119 mov esi,6`：`Os::get_system_dir_full` 的 `SystemDir` 实参。
    /// **6 = `PICTURES`**（Godot `SystemDir` 枚举序：DESKTOP 0 / DCIM 1 / DOCUMENTS 2 /
    /// DOWNLOADS 3 / MOVIES 4 / MUSIC 5 / **PICTURES 6**）。⚠️ 枚举映射是**推断**，
    /// 两份构建里都只有立即数 6，没有枚举名串。
    pub const SYSTEM_DIR: i32 = 6;
    /// `0x3b011e xor edx,edx`：`shared_storage = false`。
    pub const SHARED_STORAGE: bool = false;
    /// `0x3b030d..0x3b031f` 内联比较的目标串：`len==3`、`0x4f69`(LE `"iO"`)、`0x53`(`'S'`)。
    /// 档位：**逐位**（三个立即数直接拼出 `"iOS"`）。
    pub const IOS: &str = "iOS";
    /// `0x3b0489` + `0x3b0495 mov edx,0x16`：传给 `ProjectSettings::globalize_path` 的字面量，
    /// 长度 **22**（`.rodata 0x1bda84` 起 22 字节）。⚠️ 末尾**带斜杠**：
    /// `.rodata` 该处是 `"user://graphwar_media/level_replay"`，前 22 字节正好切到 `/` 上
    /// （21 字节的 `"user://graphwar_media"` 会少一个字节 ⇒ 与 `edx=0x16` 矛盾）。
    /// 这一条同时解释了为什么 `"/Graphwar"` 只在**非 iOS** 分支追加（iOS 的基址已带尾斜杠）。
    /// 档位：**逐位**。
    pub const MEDIA_DIR: &str = "user://graphwar_media/";
    /// `0x3b03cc`+`0x3b03da`+`0x3b03e0` 追加的 9 字节字面量。
    /// ⚠️ 该追加点只在**非 iOS** 分支（`0x3b03cc` 落在 `0x3b0335`→`0x3b04c3` 那条路上；
    /// iOS 分支 `0x3b0430`→`0x3b04c3` **没有**第二处追加）。档位：**逐位**。
    pub const DIR_PREFIX: &str = "/Graphwar";
    /// `0x3b0644 mov edx,9`：追加 [`DIR_PREFIX`] 前 `reserve` 的附加容量（= 9，与字面量长度一致）。
    pub const DIR_PREFIX_RESERVE: usize = 9;
    /// `0x3b05c5` / `0x3b05fa` / `0x3b062f` 的 `mov esi,0x37` = 55，
    /// 与 `.rodata 0x1bdbd2` 起的 55 字节 panic 串一致。档位：**逐位**。
    pub const DISPLAY_ERROR: &str =
        "a Display implementation returned an error unexpectedly";
    /// `.rodata 0x1a602c` 的记录里写着 `src/graphwar_root_node.rs:904`（= 本函数的 Location 行号）
    /// ⇒ 本函数体内有一条**用自己行号**做前缀的日志记录。
    pub const LOG_SELF_LINE: u32 = 904;
    /// `.rodata 0x1a559e` 的记录里写着 `save_path = `（12 字节）与
    /// `src/graphwar_remote_event_handler.rs:417` ⇒ 另一条日志记录走的是那个模块的日志器。
    pub const LOG_SAVE_PATH_KEY: &str = "save_path = ";
    /// 第二条日志记录的 `file:line` 归属模块（`.rodata 0x1a559e` 内逐字节读回）。
    pub const LOG_SAVE_PATH_FILE: &str = "src/graphwar_remote_event_handler.rs";
    /// 同上，行号。
    pub const LOG_SAVE_PATH_LINE: u32 = 417;
    /// `0x3b0235 lea rcx,[rbp*2]; add rcx,rbp` ⇒ `Vec<String>` 元素步长 = 3 个 qword。
    pub const CACHE_ELEM_STRIDE: usize = 24;
}

/// 算一次「媒体存储目录」需要宿主做的那四件引擎侧的事。**意图结构，不调 Godot。**
///
/// 四个方法逐一对应 `get_media_storage_path` 里的一次引擎调用（地址见模块注的表）：
/// [`MediaPathHost::system_dir`] = #3（`Os::get_system_dir_full(6,false)`）、
/// [`MediaPathHost::utc_now_text`] = #4+#5（`Utc::now()` + `format!`）、
/// [`MediaPathHost::os_name`] = #6（`Os::get_name()`）、
/// [`MediaPathHost::globalize_media_dir`] = #8+#9（`ProjectSettings::globalize_path`）。
pub trait MediaPathHost {
    /// `Os::get_system_dir_full(dir, shared_storage)`（`0x3b0119`/`0x3b0120`）。
    fn system_dir(&mut self, dir: i32, shared_storage: bool) -> String;
    /// `Utc::now()` 之后立刻被 `format!` 过的那段文本（`0x3b0133` + `0x3b0197`）。
    fn utc_now_text(&mut self) -> String;
    /// `Os::get_name()`（`0x3b02a3`）。
    fn os_name(&mut self) -> String;
    /// `ProjectSettings::globalize_path(path)`（`0x3b049a`）。
    fn globalize_media_dir(&mut self, path: &str) -> String;
}

/// `get_media_storage_path` 的**纯逻辑体**（函数本体见 `node_class` 里
/// [`GraphwarRootNode::get_media_storage_path`] 的关联函数 —— 原版是
/// `GraphwarRootNode::get_media_storage_path`，判档工具按「同名函数在同一个 impl 类型下」认 F1）。
///
/// 返回**目录路径**（调用方 `process` 立刻把它交给
/// `DirAccess::make_dir_recursive_absolute`，`0x3ea170`）。同时把结果 push 进
/// `cache`（原版是 `Rc<RefCell<Vec<String>>>` = `self+0x16b0`）。
///
/// 落码口径同本文件 §8：**不调 Godot**，四件引擎侧的事由 [`MediaPathHost`] 喂进来；
/// 字段偏移与常数保留在 [`media_path`]（偏移本身就是证据）。
///
/// ⚠️ 模块注里列的**推断 1/2/3** 在这里照样成立：拼接顺序（`base + "/Graphwar" + stamp`）
/// 是推断，`cache` 的用途是推断，`write!` 的 pieces 内容没有证据。
pub fn compose_media_storage_path<H: MediaPathHost + ?Sized>(
    host: &mut H,
    cache: &mut Vec<String>,
) -> String {
    // #4/#5：时间戳先算（`0x3b0133` 在 `0x3b0119` 之后、但它的结果只在后面用）。
    let stamp = host.utc_now_text();
    // #3：系统媒体目录（`dir=6` = PICTURES，`shared_storage=false`）。
    let system_dir = host.system_dir(media_path::SYSTEM_DIR, media_path::SHARED_STORAGE);
    // #6/#7：平台名；只有与 "iOS" 逐字节相等才走 globalize_path 那条。
    let os_name = host.os_name();
    let mut path = if os_name == media_path::IOS {
        // #8/#9：`user://graphwar_media/`（22 字节，**自带尾斜杠**）→ 绝对路径。
        // 这一支**不**追加 `"/Graphwar"`：`0x3b0430`→`0x3b04c3` 之间没有第二处追加点。
        host.globalize_media_dir(media_path::MEDIA_DIR)
    } else {
        // #10/#11：`reserve(9)` 后追加 `"/Graphwar"`（只在非 iOS 分支）。
        let mut p = system_dir;
        p.reserve(media_path::DIR_PREFIX_RESERVE);
        p.push_str(media_path::DIR_PREFIX);
        p
    };
    // 推断 1：时间戳接在目录名之后（两条分支都在 `0x3b04c3` 之后才拼它）。
    path.push_str(&stamp);
    // #12：push 进 `self+0x16b0` 的 `Vec<String>`（元素步长 24 字节 = `String`）。
    cache.push(path.clone());
    path
}

// ---------------------------------------------------------------------------
// `get_media_storage_path` 的单测
// 期望值**全部来自反汇编读出的立即数/`.rodata` 字节**，不是本实现的输出（`AGENTS.md` §0 第 5 条）。
// 复算：`.reference/venv/bin/python tools/addr_probe.py dis 0x3b00d0`。
// ---------------------------------------------------------------------------
#[cfg(test)]
mod media_path_tests {
    use super::*;

    /// 一个只会照抄给定输入、并记录调用序的宿主。
    struct FakeHost {
        dirs: Vec<(i32, bool)>,
        stamp: String,
        os: String,
        globalized: Vec<String>,
        dir_text: String,
    }

    impl MediaPathHost for FakeHost {
        fn system_dir(&mut self, dir: i32, shared_storage: bool) -> String {
            self.dirs.push((dir, shared_storage));
            self.dir_text.clone()
        }
        fn utc_now_text(&mut self) -> String {
            self.stamp.clone()
        }
        fn os_name(&mut self) -> String {
            self.os.clone()
        }
        fn globalize_media_dir(&mut self, path: &str) -> String {
            self.globalized.push(path.to_string());
            format!("/abs/{path}")
        }
    }

    fn host(os: &str) -> FakeHost {
        FakeHost {
            dirs: Vec::new(),
            stamp: "S".to_string(),
            os: os.to_string(),
            globalized: Vec::new(),
            dir_text: "DIR".to_string(),
        }
    }

    /// `0x3b0119 mov esi,6` / `0x3b011e xor edx,edx`。
    #[test]
    fn system_dir_is_six_and_not_shared() {
        assert_eq!(media_path::SYSTEM_DIR, 6);
        assert!(!media_path::SHARED_STORAGE);
        let mut h = host("Android");
        let mut cache = Vec::new();
        let _ = compose_media_storage_path(&mut h, &mut cache);
        assert_eq!(h.dirs, vec![(6, false)], "0x3b0119/0x3b011e 的实参");
    }

    /// `0x3b030d` `movzx eax,word[rdi]` / `0x3b0310 xor eax,0x4f69` /
    /// `0x3b0315 movzx ecx,byte[rdi+2]` / `0x3b0319 xor ecx,0x53`：
    /// 三个立即数**反解**出 `"iOS"`（`0x4f69` 小端 = `i`,`O`；`0x53` = `S`），长度 3。
    #[test]
    fn ios_constant_is_the_three_immediates() {
        let b = media_path::IOS.as_bytes();
        assert_eq!(b.len(), 3, "0x3b0305 cmp qword [rsp+0x38],3");
        assert_eq!(u16::from_le_bytes([b[0], b[1]]), 0x4f69, "0x3b0310 的立即数");
        assert_eq!(b[2], 0x53, "0x3b0319 的立即数");
        assert_eq!(media_path::IOS, "iOS");
    }

    /// `0x3b03cc movabs rax,0x617768706172472f` + `0x3b03da mov byte [..+8],0x72`
    /// + `0x3b03e0 add rsi,9`：字面量 **9 字节**，逐字节 = 立即数的小端展开 + `0x72`。
    #[test]
    fn dir_prefix_is_the_movabs_nine_bytes() {
        let want: [u8; 9] = [0x2f, 0x47, 0x72, 0x61, 0x70, 0x68, 0x77, 0x61, 0x72];
        assert_eq!(u64::from_le_bytes(want[..8].try_into().unwrap()), 0x6177_6870_6172_472f);
        assert_eq!(media_path::DIR_PREFIX.as_bytes(), &want);
        assert_eq!(media_path::DIR_PREFIX.len(), 9, "0x3b03e0 add rsi,9");
        assert_eq!(media_path::DIR_PREFIX_RESERVE, 9, "0x3b0644 mov edx,9");
    }

    /// `0x3b0495 mov edx,0x16` = 22 = 传给 `globalize_path` 的字面量长度。
    #[test]
    fn media_dir_is_twenty_two_bytes() {
        assert_eq!(media_path::MEDIA_DIR.len(), 0x16);
        assert_eq!(media_path::MEDIA_DIR, "user://graphwar_media/");
        // `.rodata 0x1bda84` 起 22 字节必须与字面量逐字节相同（含尾斜杠）。
        let rodata = b"user://graphwar_media/level_replay";
        assert_eq!(&rodata[..0x16], media_path::MEDIA_DIR.as_bytes());
        assert_eq!(rodata[0x15], b'/');
        assert_eq!(b"user://graphwar_media".len(), 0x15, "21 字节会与 edx=0x16 矛盾");
    }

    /// 三处 `mov esi,0x37`（55）对应 `.rodata 0x1bdbd2` 起的 55 字节。
    #[test]
    fn display_error_is_fifty_five_bytes() {
        assert_eq!(media_path::DISPLAY_ERROR.len(), 0x37);
        assert_eq!(media_path::DISPLAY_ERROR,
                   "a Display implementation returned an error unexpectedly");
    }

    /// 日志记录表里的两个 `file:line`（`.rodata 0x1a602c` / `0x1a559e` 逐字节读回）。
    #[test]
    fn log_records_are_the_two_rodata_sites() {
        assert_eq!(media_path::LOG_SELF_LINE, 904);
        assert_eq!(media_path::LOG_SAVE_PATH_FILE, "src/graphwar_remote_event_handler.rs");
        assert_eq!(media_path::LOG_SAVE_PATH_LINE, 417);
        assert_eq!(media_path::LOG_SAVE_PATH_KEY, "save_path = ");
        assert_eq!(media_path::LOG_SAVE_PATH_KEY.len(), 12);
    }

    /// `0x3b0235 lea rcx,[rbp*2]; add rcx,rbp` ⇒ 元素 3 个 qword = 24 字节 = `String`。
    #[test]
    fn cache_element_stride_is_three_qwords() {
        assert_eq!(media_path::CACHE_ELEM_STRIDE, 24);
        assert_eq!(media_path::CACHE_ELEM_STRIDE, core::mem::size_of::<String>());
    }

    /// 非 iOS：目录 = `Os::get_system_dir_full(6,false)` 的结果（`0x3b0325` 那条 fallthrough）。
    #[test]
    fn non_ios_uses_the_system_dir_and_never_globalizes() {
        let mut h = host("Android");
        let mut cache = Vec::new();
        let p = compose_media_storage_path(&mut h, &mut cache);
        assert_eq!(p, "DIR/GraphwarS");
        assert!(h.globalized.is_empty(), "非 iOS 不该走 0x3b0463/0x3b049a");
        assert_eq!(cache, vec!["DIR/GraphwarS".to_string()]);
    }

    /// iOS：目录 = `ProjectSettings::globalize_path("user://graphwar_media")`（`0x3b049a`）。
    #[test]
    fn ios_uses_globalize_path_of_the_media_dir() {
        let mut h = host("iOS");
        let mut cache = Vec::new();
        let p = compose_media_storage_path(&mut h, &mut cache);
        assert_eq!(h.globalized, vec!["user://graphwar_media/".to_string()],
            "0x3b0495 edx=0x16 ⇒ 只传前缀 22 字节");
        assert_eq!(p, "/abs/user://graphwar_media/S", "iOS 分支不追加 /Graphwar");
        assert_eq!(cache, vec![p.clone()]);
    }

    /// 平台名不是逐字节 `"iOS"`（大小写/长度不同）都走非 iOS 分支。
    #[test]
    fn ios_branch_needs_the_exact_three_bytes() {
        for os in ["ios", "IOS", "iOs", "iOSX", "iO"] {
            let mut h = host(os);
            let mut cache = Vec::new();
            let _ = compose_media_storage_path(&mut h, &mut cache);
            assert!(h.globalized.is_empty(), "{os} 不该命中 0x3b0305..0x3b031f 的比较");
        }
    }

    /// 返回值和 push 进缓存的必须是**同一个串**（`0x3b02xx` 的 push 与 sret 写出共用同一段）。
    #[test]
    fn returned_path_is_the_cached_one() {
        let mut h = host("Android");
        let mut cache = Vec::new();
        cache.push("stale".to_string());
        let p = compose_media_storage_path(&mut h, &mut cache);
        assert_eq!(cache.len(), 2, "0x3b0255 inc qword [r13+0x10] 只是 push 一条");
        assert_eq!(cache[1], p);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 记录宿主动作的顺序，用来验证 `call_deferred` 先于 `set_visible`。
    #[derive(Default)]
    struct Recorder {
        log: Vec<String>,
        play_visible: bool,
        asks: usize,
    }

    impl ScreenHost for Recorder {
        fn set_visible(&mut self, screen: &str, visible: bool) {
            self.log.push(format!("visible {screen} {}", visible as u8));
        }
        fn call_deferred(&mut self, method: &str) {
            self.log.push(format!("deferred {method}"));
        }
        fn play_screen_visible(&self) -> bool {
            self.play_visible
        }
    }

    /// 包一层，统计 `play_screen_visible` 被问了几次（原版只在 `PlayScreen` 分支问）。
    struct CountingHost {
        inner: Recorder,
        asked: std::cell::Cell<usize>,
    }

    impl ScreenHost for CountingHost {
        fn set_visible(&mut self, screen: &str, visible: bool) {
            self.inner.set_visible(screen, visible);
        }
        fn call_deferred(&mut self, method: &str) {
            self.inner.call_deferred(method);
        }
        fn play_screen_visible(&self) -> bool {
            self.asked.set(self.asked.get() + 1);
            self.inner.play_visible
        }
    }

    #[test]
    fn screen_len_matches_name_bytes() {
        for s in ALL_SCREENS {
            assert_eq!(
                s.len() as usize,
                s.name().len(),
                "{} 的长度必须等于字节数",
                s.name()
            );
            assert!(!s.name().is_empty());
        }
    }

    #[test]
    fn screen_table_matches_enum() {
        assert_eq!(SCREEN_TABLE.len(), ALL_SCREENS.len());
        for (i, s) in ALL_SCREENS.iter().enumerate() {
            let (name, addr, len, site) = SCREEN_TABLE[i];
            assert_eq!(name, s.name(), "第 {i} 项名字");
            assert_eq!(addr, s.addr(), "{} 的 .rodata 地址", s.name());
            assert_eq!(len, s.len(), "{} 的字节长度", s.name());
            assert_eq!(site, s.len_immediate_site(), "{} 的长度立即数", s.name());
        }
    }

    #[test]
    fn screen_addr_and_len_are_the_verified_ones() {
        // 逐条对上 `.rodata`：`readv.py <addr>` 读回的字节 == 名字；长度 == 字节数。
        // 与 docs/16 §15.10 的表一致；EndGamePopUp 是 12（旧表写 11，是错的）。
        let want: [(&str, u64, u32); 15] = [
            ("MainMenu", 0x19fc70, 8),
            ("Campaign", 0x19fcc0, 8),
            ("LanLobby", 0x19f380, 8),
            ("GameSetup", 0x1bda32, 9),
            ("PlayScreen", 0x1bd92b, 10),
            ("ReplayLobby", 0x1bdaec, 11),
            ("PlayerScreen", 0x1bdb2f, 12),
            ("ChatPopUp", 0x1c39ee, 9),
            ("JoinIpPopUp", 0x1bdaf7, 11),
            ("AddBotPopUp", 0x1bdb02, 11),
            ("ConfirmPlayExitPopUp", 0x1bdb0d, 20),
            ("JoinLevelPopUp", 0x1bdb21, 14),
            ("ConnectingPopUp", 0x1bda23, 15),
            ("EndGamePopUp", 0x1bda3b, 12),
            ("DisconnectedPopUp", 0x1bda73, 17),
        ];
        for ((n, a, l), s) in want.iter().zip(ALL_SCREENS.iter()) {
            assert_eq!(*n, s.name());
            assert_eq!(*a, s.addr());
            assert_eq!(*l, s.len());
        }
    }

    /// `.rodata` 里的紧邻关系是长度的**第二个独立来源**：`addr + len` 必须
    /// 正好等于下一个字面量的起点。
    #[test]
    fn screen_addr_plus_len_hits_next_literal() {
        let pairs = [
            (Screen::PlayScreen, "ScreensControl", 0x1bd935u64),
            (Screen::ConnectingPopUp, "GameSetup", 0x1bda32u64),
            (Screen::GameSetup, "EndGamePopUp", 0x1bda3bu64),
            (Screen::ReplayLobby, "JoinIpPopUp", 0x1bdaf7u64),
            (Screen::JoinIpPopUp, "AddBotPopUp", 0x1bdb02u64),
            (Screen::AddBotPopUp, "ConfirmPlayExitPopUp", 0x1bdb0du64),
            (Screen::ConfirmPlayExitPopUp, "JoinLevelPopUp", 0x1bdb21u64),
            (Screen::JoinLevelPopUp, "PlayerScreen", 0x1bdb2fu64),
            (Screen::PlayerScreen, "LevelTitleLabel", 0x1bdb3bu64),
        ];
        for (s, next_name, next_addr) in pairs {
            assert_eq!(
                s.addr() + s.len() as u64,
                next_addr,
                "{} 之后应当紧接着 {next_name}",
                s.name()
            );
        }
    }

    #[test]
    fn screen_name_round_trip_both_ways() {
        assert_eq!(ALL_SCREENS.len(), 15);
        for s in ALL_SCREENS {
            assert_eq!(Screen::from_name(s.name()), Ok(s), "{} 往返", s.name());
            assert_eq!(s.name().parse::<Screen>(), Ok(s));
            assert_eq!(Screen::try_from(s.name()), Ok(s));
            assert_eq!(s.to_string(), s.name());
        }
        // 15 个名字互不相同（双向唯一）
        let mut names: Vec<&str> = ALL_SCREENS.iter().map(|s| s.name()).collect();
        names.sort_unstable();
        names.dedup();
        assert_eq!(names.len(), 15);
    }

    #[test]
    fn unknown_screen_name_is_an_error_not_a_panic() {
        for bad in [
            "",
            "playScreen",
            "PlayScren",
            "MainMenu ",
            " MainMenu",
            "background",
            "ScreensControl",
            "IAP_holder",
            "Ad_holder",
            "player_settings",
        ] {
            assert_eq!(Screen::from_name(bad), Err(UnknownScreenName), "{bad:?}");
            assert!(bad.parse::<Screen>().is_err(), "{bad:?}");
        }
        // 非屏的节点名不能被当成屏
        for n in READY_NODES {
            assert!(Screen::from_name(n.name).is_err(), "{} 不是屏", n.name);
        }
        assert!(Screen::from_name(SPECIAL_MAP_KEYS[0]).is_err());
        assert!(Screen::from_name(SPECIAL_MAP_KEYS[1]).is_ok());
        assert!(!UnknownScreenName.to_string().is_empty());
    }

    #[test]
    fn len_immediate_sites_are_inside_referencing_functions() {
        // 长度立即数必须落在引用了该屏名的函数里：0x3a5760 或 0x3b0830 两段之内。
        for s in ALL_SCREENS {
            if let Some(site) = s.len_immediate_site() {
                assert!(
                    (0x3a_5760..0x3a_a6a0).contains(&site) || (0x3b_0830..0x3b_4ec0).contains(&site),
                    "{} 的长度立即数 {site:#x} 不在已知引用函数里",
                    s.name()
                );
            } else {
                assert!(
                    matches!(s, Screen::ChatPopUp),
                    "{} 不该缺长度证据",
                    s.name()
                );
            }
        }
    }

    #[test]
    fn popup_grouping_is_7_plus_8() {
        let popups = ALL_SCREENS.iter().filter(|s| s.is_popup_by_name()).count();
        assert_eq!(popups, 8, "8 个叠层弹窗");
        assert_eq!(ALL_SCREENS.len() - popups, 7, "=> 7 个基础屏");
        assert!(Screen::ConfirmPlayExitPopUp.is_popup_by_name());
        assert!(Screen::ChatPopUp.is_popup_by_name());
        assert!(!Screen::PlayScreen.is_popup_by_name());
        assert!(!Screen::MainMenu.is_popup_by_name());
    }

    #[test]
    fn ready_nodes_are_three_and_not_screens() {
        assert_eq!(READY_NODES.len(), 3);
        let want = [
            ("ScreensControl", 0x1bd935u64, 14u32),
            ("IAP_holder", 0x1bd943, 10),
            ("Ad_holder", 0x1bd94d, 9),
        ];
        for (n, (name, addr, len)) in READY_NODES.iter().zip(want.iter()) {
            assert_eq!(n.name, *name);
            assert_eq!(n.addr, *addr);
            assert_eq!(n.len, *len);
            assert_eq!(n.name.len(), *len as usize);
            assert!(Screen::from_name(n.name).is_err(), "{} 不是屏", n.name);
            // 三条指令的先后：lea < 长度 < 取节点
            assert!(n.lea_site < n.len_site, "{} 的 lea 在长度之前", n.name);
            assert!(n.len_site < n.call_site, "{} 的长度在调用之前", n.name);
        }
        // 三个 holder 在 .rodata 里首尾相接
        assert_eq!(READY_NODES[0].addr + READY_NODES[0].len as u64, READY_NODES[1].addr);
        assert_eq!(READY_NODES[1].addr + READY_NODES[1].len as u64, READY_NODES[2].addr);
    }

    #[test]
    fn ready_pool_literals_are_contiguous_in_rodata() {
        for w in READY_POOL_LITERALS.windows(2) {
            let (n0, a0, l0) = w[0];
            let (n1, a1, l1) = w[1];
            assert_eq!(a0 + l0 as u64, a1, "{n0} 之后应当紧接着 {n1}");
            assert_eq!(n0.len(), l0 as usize, "{n0} 的长度");
            assert_eq!(n1.len(), l1 as usize, "{n1} 的长度");
        }
    }

    #[test]
    fn commands_round_trip_and_lengths() {
        assert_eq!(ALL_COMMANDS.len(), 12);
        for c in ALL_COMMANDS {
            assert_eq!(Command::from_name(c.as_str()), Some(c));
            assert_eq!(
                c.as_str().len(),
                c.len() as usize,
                "{} 长度必须等于字节数",
                c.as_str()
            );
            assert_eq!(c.to_string(), c.as_str());
        }
        assert_eq!(Command::from_name("PlayScreen"), None);
        assert_eq!(Command::from_name("ADD_BOT"), None);
        assert_eq!(Command::from_name(""), None);
        // 12 条互不相同
        let mut v: Vec<&str> = ALL_COMMANDS.iter().map(|c| c.as_str()).collect();
        v.sort_unstable();
        v.dedup();
        assert_eq!(v.len(), 12);
    }

    #[test]
    fn command_windows_pin_the_key_length() {
        for c in ALL_COMMANDS {
            let ev = c.evidence();
            let width = if c.len() >= 8 { 8 } else { 4 };
            assert_eq!(
                c.len() as usize - width,
                ev.second_offset as usize,
                "{} 的第二窗口偏移",
                c.as_str()
            );
            // 两次 mov 的先后
            assert!(ev.second_window > ev.first_window, "{}", c.as_str());
            // 两条窗口立即数的间距：8 字节窗口 0xe（movabs+movabs），4 字节窗口 9
            let gap = if width == 8 { 0xe } else { 0x9 };
            assert_eq!(
                ev.second_window - ev.first_window,
                gap,
                "{} 的两窗口间距",
                c.as_str()
            );
            // 全都在命令总线里
            assert!((FN_COMMAND_BUS..FN_COMMAND_BUS + 0x4690).contains(&ev.first_window));
            assert!((FN_COMMAND_BUS..FN_COMMAND_BUS + 0x4690).contains(&ev.second_window));
        }
    }

    #[test]
    fn command_keys_are_the_verified_ones() {
        let want: [(&str, u8); 12] = [
            ("player_settings", 15),
            ("start_level", 11),
            ("multiplayer", 11),
            ("create_game", 11),
            ("toggle_mute", 11),
            ("exit_campaign", 13),
            ("ask_exit_play", 13),
            ("cancel_add_bot", 14),
            ("exit_lan_lobby", 14),
            ("cancel_join_ip", 14),
            ("add_bot", 7),
            ("join_ip", 7),
        ];
        for (c, (k, l)) in ALL_COMMANDS.iter().zip(want.iter()) {
            assert_eq!(c.as_str(), *k);
            assert_eq!(c.len(), *l);
        }
        // 旧表把第 7 条写成 exit_ask_play —— 词序反了，这里钉住正确写法
        assert_ne!(Command::AskExitPlay.as_str(), "exit_ask_play");
    }

    #[test]
    fn layout_offsets_match_docs() {
        assert_eq!(field::GATE_A, 0x1702);
        assert_eq!(field::GATE_B, 0x1703);
        assert_eq!(field::CURRENT_SCREEN, 0x1704);
        assert_eq!(field::GAME_STATE, 0x1705);
        assert_eq!(SCREENS_MAP_OFFSET, 0x1638);
        assert_eq!(field::SCREENS as u64, SCREENS_MAP_OFFSET);
        // 4 个连写字段必须连续
        assert_eq!(field::GATE_B, field::GATE_A + 1);
        assert_eq!(field::CURRENT_SCREEN, field::GATE_A + 2);
        assert_eq!(field::GAME_STATE, field::GATE_A + 3);
        // 屏表的四个字段（控制字节 / mask / 条目数 / hasher）
        assert_eq!(SCREENS_MAP_OFFSET + 0x18, 0x1650);
        assert_eq!(SCREENS_MAP_OFFSET + 0x20, 0x1658);
    }

    #[test]
    fn constructor_init_word_decodes_to_00_00_01_08() {
        let f = constructor_init_fields();
        assert!(!f.gate_a);
        assert!(!f.gate_b);
        assert_eq!(f.current_screen, 1);
        assert_eq!(f.game_state, 8);
        assert_eq!(INIT_WORD_1702, 0x0801_0000);
        // 小端拆字节：最低字节 -> 最低地址
        assert_eq!(INIT_WORD_1702.to_le_bytes(), [0x00, 0x00, 0x01, 0x08]);
        // 拆解方向必须对（否则 4 个字段会整体错位）
        assert!(decode_init_word(0x0000_0001).gate_a);
        assert!(decode_init_word(0x0000_0100).gate_b);
        assert_eq!(decode_init_word(0x0001_0000).current_screen, 1);
        assert_eq!(decode_init_word(0x0100_0000).game_state, 1);
        assert_eq!(decode_init_word(0).game_state, 0);
    }

    #[test]
    fn constructor_immediate_stores_are_consistent() {
        let mut offs: Vec<usize> = CONSTRUCTOR_IMM_STORES.iter().map(|(_, o, _)| *o).collect();
        let n = offs.len();
        offs.sort_unstable();
        offs.dedup();
        assert_eq!(offs.len(), n, "偏移不得重复");
        let w = CONSTRUCTOR_IMM_STORES
            .iter()
            .find(|(_, o, _)| *o == field::GATE_A)
            .expect("0x1702 必须在这张表里");
        assert_eq!(w.2 as u32, INIT_WORD_1702);
        for (site, _, _) in CONSTRUCTOR_IMM_STORES {
            assert!(
                (FN_CONSTRUCT..FN_READY).contains(&site),
                "{site:#x} 不在构造体热路径里"
            );
        }
        // 主开关的 0 值不在「立即数写入」表里也无妨（它在 0x3a2b25，值是 0）：
        // 这里只断言表里 0x58 那条确实是 0。
        let m = CONSTRUCTOR_IMM_STORES
            .iter()
            .find(|(_, o, _)| *o == 0x58)
            .expect("0x58 在表里");
        assert_eq!(m.2, 0);
    }

    #[test]
    fn screen_swap_truth_table() {
        use ScreenSwap::*;
        // 命中且不是 PlayScreen -> Show
        assert_eq!(screen_swap("Campaign", "Campaign", false, false), Show);
        assert_eq!(screen_swap("MainMenu", "MainMenu", true, true), Show);
        // PlayScreen 命中：仅当隐藏 → 可见（play_screen_visible == false）且 ads_slot 为真才拆广告
        assert_eq!(screen_swap("PlayScreen", "PlayScreen", false, false), Show);
        assert_eq!(screen_swap("PlayScreen", "PlayScreen", false, true), Show);
        assert_eq!(screen_swap("PlayScreen", "PlayScreen", true, true), Show);
        assert_eq!(
            screen_swap("PlayScreen", "PlayScreen", true, false),
            ShowAndDestroyAdView
        );
        // PlayScreen 未命中
        assert_eq!(screen_swap("PlayScreen", "Campaign", false, true), Hide);
        assert_eq!(screen_swap("PlayScreen", "Campaign", true, false), Hide);
        assert_eq!(
            screen_swap("PlayScreen", "Campaign", true, true),
            HideAndCreateAdView
        );
        // background：未命中什么都不做，命中则显示
        assert_eq!(screen_swap("background", "Campaign", true, true), Leave);
        assert_eq!(screen_swap("background", "background", true, true), Show);
        // 其它未命中 -> Hide
        assert_eq!(screen_swap("Campaign", "MainMenu", true, true), Hide);
    }

    #[test]
    fn screen_swap_accessors() {
        assert_eq!(ScreenSwap::Leave.visible(), None);
        assert_eq!(ScreenSwap::Leave.deferred_method(), None);
        assert_eq!(ScreenSwap::Hide.visible(), Some(false));
        assert_eq!(ScreenSwap::Show.visible(), Some(true));
        assert_eq!(
            ScreenSwap::HideAndCreateAdView.deferred_method(),
            Some("create_ad_view")
        );
        assert_eq!(
            ScreenSwap::ShowAndDestroyAdView.deferred_method(),
            Some("destroy_ad_view")
        );
        assert_eq!(ScreenSwap::HideAndCreateAdView.visible(), Some(false));
        assert_eq!(ScreenSwap::ShowAndDestroyAdView.visible(), Some(true));
        assert_eq!(ScreenSwap::Hide.deferred_method(), None);
        assert_eq!(ScreenSwap::Show.deferred_method(), None);
    }

    #[test]
    fn ad_view_method_offsets_match_rodata() {
        assert_eq!(AD_VIEW_METHODS[0], "create_ad_view");
        assert_eq!(AD_VIEW_METHODS[1], "destroy_ad_view");
        let a = READY_POOL_LITERALS[6];
        let b = READY_POOL_LITERALS[7];
        assert_eq!(a.0, AD_VIEW_METHODS[0]);
        assert_eq!(b.0, AD_VIEW_METHODS[1]);
        assert_eq!(a.2 as usize, a.0.len());
        assert_eq!(b.2 as usize, b.0.len());
        assert_eq!(a.1, 0x1bd9c1);
        assert_eq!(b.1, 0x1bd9cf);
    }

    #[test]
    fn special_keys_are_exactly_background_and_play_screen() {
        assert_eq!(SPECIAL_MAP_KEYS[0], "background");
        assert_eq!(SPECIAL_MAP_KEYS[1], "PlayScreen");
        // PlayScreen 就是 Screen 里那个；background 不是屏
        assert_eq!(Screen::from_name(SPECIAL_MAP_KEYS[1]), Ok(Screen::PlayScreen));
        assert!(Screen::from_name(SPECIAL_MAP_KEYS[0]).is_err());
    }

    #[test]
    fn plan_keeps_entry_order_and_covers_all_entries() {
        let entries = ["MainMenu", "PlayScreen", "background", "Campaign"];
        let plan = screen_swap_plan(&entries, "Campaign", false, true);
        assert_eq!(plan.len(), 4);
        assert_eq!(plan[0], ("MainMenu", ScreenSwap::Hide));
        assert_eq!(plan[1], ("PlayScreen", ScreenSwap::Hide));
        assert_eq!(plan[2], ("background", ScreenSwap::Leave));
        assert_eq!(plan[3], ("Campaign", ScreenSwap::Show));
    }

    #[test]
    fn apply_writes_deferred_before_visible() {
        let mut h = Recorder {
            log: vec![],
            play_visible: true,
            asks: 0,
        };
        apply_screen_swap(&mut h, "PlayScreen", ScreenSwap::ShowAndDestroyAdView);
        assert_eq!(
            h.log,
            vec!["deferred destroy_ad_view", "visible PlayScreen 1"]
        );
        // Leave 一条都不写
        let mut h2 = Recorder::default();
        apply_screen_swap(&mut h2, "background", ScreenSwap::Leave);
        assert!(h2.log.is_empty());
    }

    #[test]
    fn apply_show_screen_matches_the_loop() {
        let entries = ["MainMenu", "PlayScreen", "Campaign", "background"];
        let mut h = Recorder {
            log: vec![],
            play_visible: true,
            asks: 0,
        };
        apply_show_screen(&mut h, &entries, "MainMenu", true);
        // PlayScreen 未命中 + ads_slot + play 可见 -> 先建广告再隐藏；background 不动。
        assert_eq!(
            h.log,
            vec![
                "visible MainMenu 1",
                "deferred create_ad_view",
                "visible PlayScreen 0",
                "visible Campaign 0",
            ]
        );
    }

    #[test]
    fn apply_show_screen_asks_play_visibility_only_for_play_screen() {
        let entries = ["MainMenu", "Campaign"];
        let mut h = CountingHost {
            inner: Recorder::default(),
            asked: std::cell::Cell::new(0),
        };
        apply_show_screen(&mut h, &entries, "MainMenu", true);
        assert_eq!(h.asked.get(), 0, "没有 PlayScreen 条目就不该问");
        let entries = ["MainMenu", "PlayScreen"];
        let mut h = CountingHost {
            inner: Recorder::default(),
            asked: std::cell::Cell::new(0),
        };
        apply_show_screen(&mut h, &entries, "MainMenu", true);
        assert_eq!(h.asked.get(), 1, "有 PlayScreen 条目就问一次");
    }

    #[test]
    fn module_funcs_are_twenty_three_unique() {
        assert_eq!(MODULE_FUNCS.len(), 23);
        let mut v = MODULE_FUNCS.to_vec();
        v.sort_unstable();
        v.dedup();
        assert_eq!(v.len(), 23, "23 条必须互不相同");
        assert!(!MODULE_FUNCS.contains(&FN_CONSTRUCT), "构造器不在那 23 条里");
        for f in [FN_READY, FN_STATE_MACHINE, FN_COMMAND_BUS, FN_BUSY_CHECK] {
            assert!(MODULE_FUNCS.contains(&f), "{f:#x} 应当是可归属函数");
        }
        // 全部落在 .text（0x37b940 .. 0x94eb84）
        for f in MODULE_FUNCS {
            assert!((0x37_b940..0x94_eb84).contains(&f), "{f:#x}");
        }
        // 0x3af850 / 0x3af700 没有 panic 锚，因此不在清单里 —— 但它们确实在模块区间内
        assert!(!MODULE_FUNCS.contains(&FN_SHOW_SCREEN));
        assert!(!MODULE_FUNCS.contains(&FN_SCREEN_GET));
        for f in [FN_SHOW_SCREEN, FN_SCREEN_GET] {
            assert!((0x3a_2e10..0x3b_4ec0).contains(&f), "{f:#x}");
        }
    }
}
// ---------------------------------------------------------------------------
// T71：`check_save_level`（0x3afcf0）/ `request_permissions_result`（0x3b4ec0）
// 期望值**全部来自反汇编立即数**，不是本实现的输出（`AGENTS.md` §0 第 2 条）。
// ⚠️ 必须 `feature = "gdext-bindings"`：被调的 `GraphwarRootNode` 在本仓挂在
// `#[cfg(feature = "gdext-bindings")] mod node_class`（原版不需要 cfg，见该模块头注）。
// ---------------------------------------------------------------------------
#[cfg(all(test, feature = "gdext-bindings"))]
mod t71_tests {
    use crate::graphwar_root_node::*;

    fn ok_inputs() -> SaveLevelInputs {
        SaveLevelInputs {
            level_key_word: 0x1234, // 任意非哨兵值
            game_state: save_level::REQUIRED_GAME_STATE,
            play_control_gate: true,
            module_flag: Some(false),
            campaign_control: true,
        }
    }

    /// 哨兵 = `0x3afd06 lea rax,[r15+1]`（r15 = `0x3afcfc movabs 0x7fffffffffffffff`）。
    #[test]
    fn sentinel_is_i64_max_plus_one() {
        assert_eq!(save_level::LEVEL_KEY_SENTINEL, 0x8000_0000_0000_0000);
        assert_eq!(save_level::LEVEL_KEY_SENTINEL, i64::MAX as u64 + 1);
        assert_eq!(save_level::LEVEL_KEY_SENTINEL.to_le_bytes(), [0, 0, 0, 0, 0, 0, 0, 0x80]);
    }

    /// 常数 = 指令里的立即数本体（不是从本实现反推的）。
    #[test]
    fn constants_are_the_instruction_immediates() {
        assert_eq!(save_level::REQUIRED_GAME_STATE, 6);       // 0x3afd1a cmp byte [rdi+0x1705], 6
        assert_eq!(save_level::PLAY_CONTROL, 0x1668);         // 0x3afd27 mov r14,[rbx+0x1668]
        assert_eq!(save_level::MODULE_CONTAINER, 0x238);      // 0x3afd51 mov r12,[r14+0x238]
        assert_eq!(save_level::PLAY_CONTROL_GATE, 0x1f8);     // 0x3afd43 cmp qword [r14+0x1f8],0
        assert_eq!(save_level::MODULE_FLAG, 0x137);           // 0x3afd95 movzx ebp,byte [rax+0x137]
        assert_eq!(save_level::CAMPAIGN_CONTROL, 0x16d0);     // 0x3afdb5 mov r14,[rbx+0x16d0]
        assert_eq!(save_level::LEVEL_KEY, 0xb0);              // 0x3afddb mov rsi,rbx (rbx = self+0xb0)
        assert_eq!(save_level::SAVE_WRITER, 0x41_83b0);       // 0x3afdde call 0x4183b0
        assert_eq!(permissions_result::GATE_B, 0x1703);       // 0x3b50d4 mov byte [rax+0x1703],0
        assert_eq!(permissions_result::GATE_B, field::GATE_B);
        assert_eq!(permissions_result::LOG_BUFFER, 0x16b0);   // 0x3b4ff2 mov r12,[r15+0x16b0]
        assert_eq!(permissions_result::MESSAGE_PREFIX.len(), 0x1e); // 0x1a95d0 首字节 0x1e
    }

    /// 每个提前返回点都**单独**可触发（顺序 = 指令顺序，前者优先）。
    #[test]
    fn each_skip_point_is_reachable() {
        let i = ok_inputs();
        assert_eq!(GraphwarRootNode::check_save_level(&i), SaveLevelDecision::SaveCurrentLevel);

        let mut i = ok_inputs();
        i.level_key_word = save_level::LEVEL_KEY_SENTINEL;
        assert_eq!(GraphwarRootNode::check_save_level(&i),
                   SaveLevelDecision::NotNow(SaveLevelSkip::LevelKeySentinel));

        let mut i = ok_inputs();
        i.game_state = 8; // 0x3afd1a 只认 6；8 是 GAME_STATE 的另一已知值（field::GAME_STATE 的注）
        assert_eq!(GraphwarRootNode::check_save_level(&i),
                   SaveLevelDecision::NotNow(SaveLevelSkip::GameStateNotRequired));

        let mut i = ok_inputs();
        i.play_control_gate = false;
        assert_eq!(GraphwarRootNode::check_save_level(&i),
                   SaveLevelDecision::NotNow(SaveLevelSkip::PlayControlGate));

        let mut i = ok_inputs();
        i.module_flag = Some(true);
        assert_eq!(GraphwarRootNode::check_save_level(&i),
                   SaveLevelDecision::NotNow(SaveLevelSkip::ModuleFlagSet));

        let mut i = ok_inputs();
        i.campaign_control = false;
        assert_eq!(GraphwarRootNode::check_save_level(&i),
                   SaveLevelDecision::NotNow(SaveLevelSkip::NoCampaignControl));
    }

    /// 优先级：哨兵先于 game_state（`0x3afd11` 在 `0x3afd1a` 之前）。
    #[test]
    fn skip_points_are_ordered_like_the_instructions() {
        let i = SaveLevelInputs {
            level_key_word: save_level::LEVEL_KEY_SENTINEL,
            game_state: 0,
            play_control_gate: false,
            module_flag: Some(true),
            campaign_control: false,
        };
        assert_eq!(GraphwarRootNode::check_save_level(&i),
                   SaveLevelDecision::NotNow(SaveLevelSkip::LevelKeySentinel));
    }

    /// `get_module::<T>()` 为 `None` 时原版**panic**（`0x3afd78 je 0x3afe16`）⇒ 本模型也 panic。
    #[test]
    #[should_panic(expected = "0x3afd78")]
    fn missing_module_panics_like_the_original() {
        let mut i = ok_inputs();
        i.module_flag = None;
        let _ = GraphwarRootNode::check_save_level(&i);
    }

    /// 三步效果：push 一条进日志缓冲、GATE_B 清零、返回被 push 的那条。
    #[test]
    fn permissions_result_logs_and_clears_gate_b() {
        let mut log: Vec<String> = Vec::new();
        let mut gate_b = true; // 别的写入点（0x3b2130 / 0x3b3ad4）会把它置 1
        let msg = GraphwarRootNode::request_permissions_result(
            &mut log,
            &mut gate_b,
            &PermissionsResult {
                permission: "android.permission.WRITE_EXTERNAL_STORAGE".to_string(),
                granted: true,
            },
        );
        assert_eq!(log.len(), 1);
        assert_eq!(log[0], msg);
        assert!(!gate_b, "0x3b50d4 把 GATE_B 写 0");
        assert!(msg.starts_with("Request permissions returned. "));
        assert!(msg.contains("WRITE_EXTERNAL_STORAGE"));
    }
}


// ===========================================================================
// 原版方法体：原版 `GraphwarRootNode` 的 gdext 节点类（`Node` 子类）（T57 从 `src/graphwar_root_node.rs` 搬回）
// ===========================================================================
#[cfg(feature = "gdext-bindings")]
mod node_class {
//! [T57 已搬回原版模块] 这里是**原版 原版 `GraphwarRootNode` 的 gdext 节点类（`Node` 子类）** 的方法体。
//!
//! 2026-11-27 从 `src/graphwar_root_node.rs` 搬进 `src/graphwar_root_node.rs`：原版把 `#[derive(GodotClass)]`
//! 的 struct 与方法体**写在同一个 `graphwar_root_node.rs` 里**，证据：
//! `panic::Location` 证据：`process 0x3a5760` → `src/graphwar_root_node.rs:635:22`（56 个锚）、`ready 0x3a2e10` → `:1302:9`、`purchase_confirmed 0x3afe90` → `:868:35`、`purchase_denied 0x3afb00` → `:892:35`。
//!
//! **本仓唯一的结构差异**：原版整个 crate 都是 gdext 扩展（不需要 `cfg`）；本仓 `cargo test`
//! （不带 `gdext-bindings`）必须能编，所以这一层挂在
//! `#[cfg(feature = "gdext-bindings")] mod node_class` 下，由 `pub use node_class::*;` 把对外路径
//! 抬平 ⇒ `crate::graphwar_root_node::<类名>` 这类路径与原版一致。
//!
//! ---
//! 以下是搬运前的原始说明（保留：里面逐条写着与原版的差别与证据档）。
//!
//!
//! # 这一份：**骨架 + 3 个 manager 的真装配**（`docs/16-client.md` §38）
//!
//! 原版 `GraphwarRootNode` 是主场景节点（`docs/16-client.md` §15），它干三件事：
//!
//! 1. **装配**：把屏表（15 个 `Control`）、两个控制器句柄（`+0x1668` / `+0x16c8` 的
//!    `Rc<RefCell<T>>`）、贴图加载器（`+0x16a0`）、以及模块容器里的一批 manager 接起来；
//! 2. **切屏**：`0x3af850` —— 按名字让一个屏可见、其余不可见，进出口时
//!    `call_deferred("create_ad_view"|"destroy_ad_view")`；
//! 3. **状态机**：`0x3a5760`（20288 字节、339 条比较、64 个直接调用目标）+ 命令总线 `0x3b0830`。
//!
//! **本文件做三件事**（第 1 条只做了"22 个 manager 的装配"那一小块，见下）：
//!
//! * 建出 `_ready` 里真的 `get_node` 过的那 3 个 holder（[`READY_NODES`]，**观测**）：
//!   `ScreensControl` / `IAP_holder` / `Ad_holder`，其中 `ScreensControl` 下挂 15 个屏节点、
//!   `Ad_holder` 是**另一个扩展类** [`super::graphwar_ad_switch::GraphwarAdSwitch`]；
//! * [`GraphwarRootNode::show_screen`] 真正跑一遍 `graphwar_root_node::apply_show_screen`
//!   （`0x3af850` 决策表的纯逻辑版），把 `set_visible` **转发到真子节点**上；
//! * [`GraphwarRootNode::purchase_confirmed`] / [`GraphwarRootNode::purchase_denied`]
//!   把一次调用**转发给子对象** `Ad_holder`（arm64 `0x3a658c` / `0x3a61b0` 就是写那个
//!   `+0x18` 字节的两条指令）。
//!
//! # 真装配：**22 个 manager 按原版注册序进容器**（`docs/16-client.md` §41）
//!
//! 原版容器里 **22 条 `add_module`**（`GraphwarGameClient::new`，`docs/02` §22.4）；
//! 本类现在把这 **22 个全装上**，装配器在 [`super::root_wiring`]：
//!
//! ```text
//! GraphwarRootNode（本类）
//! ├── ScreensControl
//! │   ├── GameSetup        ← **真节点类** GraphwarSetupControl（Setup 屏）
//! │   ├── PlayScreen       ← **Game 屏**（Control 容器）
//! │   │   └── GraphwarPlane            ← 已有节点类（画棋盘框）
//! │   │       └── @EntityDrawer@N      ← 已有节点类（3 假实体 × 4 子节点）
//! │   └── …其余 13 个屏（Control 占位）
//! ├── IAP_holder / Ad_holder
//! └── GraphwarModuleContainer（25 个 **占位** Node；真装配在 Rust 侧的 TypeId 表里）
//! ```
//!
//! * 容器 = `Rc<RefCell<GraphwarModuleContainer>>`，键是 **`TypeId`**（`docs/02` §22.1），
//!   取回走 `get_module::<M>()`；**没有任何 `+0xNN` 偏移**；
//! * 按类型逐个可查：`container_has_module("GraphwarTurnManager")` 之类，
//!   还能再走一档 `container_module_live(...)`（真 downcast 回来）；
//!   22 型按**四档**记账（2026-11-08 任务 28 起，判据见
//!   [`super::root_wiring`] 的模块文档与 `docs/16` §47）：`wired` 4 / `layout` 2 /
//!   `assembled` 15 / `stub` **1**（只剩 `GraphwarPlanePosManager`：24 B 布局未知）。
//!   ⚠️ 旧文写的"17 个复原类型 + 5 个零行为空占位"是**三档时代**的口径，已作废；
//!   客户端**不**注册的那 3 型
//!   （`GraphwarBanList` / `GraphwarServerConnectionHandler` / `GraphwarGameRecorder`）
//!   如实回 `placeholder`（[`GraphwarRootNode::module_slot_status`]）；
//! * 屏里的 3 个假实体与容器里 `GameStateManager` 的 3 个 `Target` **是同一份数据**
//!   （[`super::root_wiring::DEMO_SOLDIERS`]）。
//!
//! **仍然刻意不做**（`AGENTS.md` §0 第 3 条：没证据就不猜）：
//!
//! | 没做的东西 | 为什么 |
//! |---|---|
//! | `0x3a5760`（20288 B 状态机）的主体 | 原版形状本身没解出来（可能是 `_process` + 大量内联），不猜 |
//! | `0x3b0830`（命令总线）的**全部**键 | 只解到 12 条（[`crate::graphwar_root_node::Command`]），131 KB 反编译没过完 |
//! | **17 个 manager 的行为** | 本轮只做"构造 + 注册"（任务书 §4 明令不实现行为）；容器里是**空表**，没人驱动它们 |
//! | **只剩 1 个槽结构未知** | `GraphwarPlanePosManager`（24 B 布局未知、无事件流）⇒ 档位 `stub`。另外四型已升级：`ClientConnectionHandler`(112 B) / `FunctionManager`(32 B) 布局全解但行为未做完 ⇒ `layout`；`TickHandler` / `ObstacleManager` ⇒ `wired`（`docs/16` §47.2） |
//! | 两个 `Rc<RefCell<T>>`（`+0x1668` / `+0x16c8`） | 那两个控制器的类型与生命周期未解（`docs/16` §15.3 只给了偏移） |
//! | `GraphwarTextureLoader`（`+0x16a0`） | 模块存在（`docs/16` §28），但节点层还没有 |
//!
//! ⚠️ `GraphwarModuleContainer` 节点下的 25 个空 `Node` 名字**就是**原版类名
//! （`GraphwarTurnManager` 之类），但它们仍然只是空节点——**真装配在 Rust 的容器里**，
//! 不在节点树里。两处别混：`module_slot_status()` 说的是**容器**里装没装。
//!
//! # 基类：`Node`（**观测**）
//!
//! arm64 2.0.60 的 `.symtab` 直接把基类写进了符号：
//!
//! ```text
//! <GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::ready
//! <GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::process
//! ```
//!
//! ⇒ 基类 = `Node`、且**覆写了 `ready` 与 `process`**（这两条都不是猜的）。
//! 12 个类的同一份对照表见 `docs/16-client.md` 本轮新增的那一节。
//!
//! # 换基类要改什么（本批三个类的实测结论）
//!
//! `Node` 用 `impl INode`、`VBoxContainer` 用 `impl IVBoxContainer`、`Control` 用 `impl IControl`
//! —— **只有那个块要改**（trait 名 + `Base<T>` 类型 + `init` 的参数类型，共 3 处）。
//! `#[godot_api] impl 类名 { #[func] … #[export] … }` 与基类**无关**，一个字都不用改。
//!
//! # 怎么打开
//!
//! ```text
//! cargo build --release --features gdext-bindings
//! cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
//! godot --headless --path client --import
//! godot --headless --path client --script res://tools/base_classes_check.gd
//! ```
//!
//! # 暴露给 GDScript 的契约
//!
//! ```text
//! GraphwarRootNode : Node
//!   @export ads_slot : bool        # 0x3af850 的第 4 实参（推断：这次切屏允许动广告）
//!
//!   build_scene_graph() -> int     # 幂等；建 3 个 holder + 15 个屏 + N 个 module 占位
//!   holder_names() -> PackedStringArray
//!   screen_count() -> int
//!   screen_names() -> PackedStringArray
//!   show_screen(name) -> int       # 跑一遍 0x3af850 的决策表，返回写了多少次 set_visible
//!   visible_screens() -> PackedStringArray
//!   set_screen_visible(name, visible) -> bool
//!   deferred_log() -> PackedStringArray    # create_ad_view / destroy_ad_view 的调用顺序
//!   ad_holder_present() -> bool
//!   ads_enabled() -> bool                  # 转发给 Ad_holder
//!   purchase_confirmed() / purchase_denied() -> bool   # 原版写 +0x18 的两条
//!   manager_slot_count() -> int
//!   ready_call_count() / process_call_count() -> int
//!
//!   # ---- §42 真装配（容器侧）----
//!   wiring_done() -> bool                         # 容器已经装好（build_scene_graph 会做）
//!   container_module_count() -> int               # 容器里几个模块（= HashMap.len()）
//!   container_module_names() -> PackedStringArray # **按类型查成立**的那几个，注册序
//!   container_has_module(type_name) -> bool       # 按 TypeId 查（不是按数量）
//!   container_game_state_soldiers() -> int        # 取回 GameStateManager 再读（士兵数）
//!   container_turn_manager_soldiers(player_id) -> int
//!   container_player_manager_players() -> int
//!   module_slot_status(type_name) -> String       # "assembled" / "placeholder" / "unknown"
//!   wired_manager_count() -> int                  # 按类型查成立的个数（= 3）
//! ```



use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::rc::Rc;
use std::sync::mpsc::{self, Receiver, Sender};

use godot::classes::{
    AudioServer, Button, CanvasItem, Control, INode, InputEventKey, Label, LineEdit, Node,
    ProjectSettings, TextEdit, VBoxContainer,
};
use godot::prelude::*;

use crate::_scaffold::player_config_file::{GodotPlayerConfigEnv, GodotPlayerConfigFile};
use crate::_scaffold::protocol::Broadcast;
use crate::button_manager::ButtonManager;
use crate::function_history_recorder::FunctionData;
use crate::graphwar_audio_control::{
    godot_host::{ActiveFunctionSnapshot, GodotAudioControl},
    GraphwarAudioControl, SoundSlot, HUMM_PAUSED_SENTINEL, HUM_BUFFER_LENGTH, HUM_MIX_RATE,
    MASTER_BUS, MUTE_BUTTON_NODE, PCM_FULL_SCALE, SFX_HUMM,
};
use crate::graphwar_backend::{BackendProcessHost, GraphwarBackend};
use crate::graphwar_campaign_control::{
    level_info_by_key, CampaignLevelNodes, GodotCampaignFileAccess, GraphwarCampaignControl,
    JoinLevelTimeDisplay, LiveCampaignControl, CAMPAIGN_LEVEL_COUNT,
};
use crate::graphwar_function_input::GraphwarFunctionInput;
use crate::graphwar_game_client::live_runtime::{
    LiveAudioEvent, LiveClientMode, LiveEffectSpawn, LiveGameClient, ObstacleDirtyOp,
};
use crate::graphwar_game_server::{EmbeddedServerHandle, GraphwarGameServer, ServerThreadConfig};
use crate::graphwar_lan_broadcaster_v6::{local_broadcast_address, DEFAULT_BROADCAST_PORT};
use crate::graphwar_lan_vbox::{LiveLanVBoxBinding, RoomSnapshot};
use crate::graphwar_lobby_control::godot_host::LiveLobbyControl;
use crate::graphwar_local_player_manager::LocalPlayerProfile;
use crate::graphwar_logger::GraphwarLogger;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_module_container::{self, MODULES};
use crate::graphwar_nodes::GraphwarNodes;
use crate::graphwar_play_screen_control::{
    godot_host::{
        GodotPlayScreenHost, PendingFunctionEntry, PlayScreenButtonTextures,
        PlayScreenFrameSnapshot,
    },
    PlayPauseIcon, TeamOverview, VictoryTextureKind,
};
use crate::graphwar_player_config::GraphwarPlayerConfig;
use crate::graphwar_player_screen_control::{LivePlayerScreenControl, SKINS_VBOX};
use crate::graphwar_replay_control::{godot_host::LiveReplayScreenControl, LoadedGame};
use crate::graphwar_replay_player::{GraphwarReplayPlayer, ReplayEvent};
use crate::graphwar_replay_reader::{load_game_at, parse_event_lines};
use crate::graphwar_root_node::{
    apply_show_screen, encode_optional_game_state, process_button_pressed as dispatch_button_pressed,
    process_game_state_transition, show_pop_up as apply_show_pop_up, AppMode, ButtonCommand,
    CommandBusHost, GameStateTransitionHost, GraphwarGameState, PopUpHost, RootControlState,
    Screen, ScreenHost, ALL_SCREENS, READY_NODES,
};
use crate::graphwar_setup_control::{
    godot_host::{LiveSetupControl, SetupOutboundC2S, DEFAULT_LOCAL_SERVER_PORT},
    ChatButtonSlot, EntryButtonKind, GraphwarSetupControl, SetupModeButton,
};
use crate::graphwar_texture_loader::GodotTextureLoader;
use crate::graphwar_turn_manager::TurnMode;
use crate::player_showcase::NODE_NAME_EDIT;
use crate::turnstate::GameState;

use crate::entity_drawer::EntityDrawer;
use crate::graphwar_ad_switch::GraphwarAdSwitch;
use crate::graphwar_plane::GraphwarPlane;
use crate::_scaffold::root_wiring::{self, RootWiring, DEMO_SOLDIERS, Wired};
// T71：`check_save_level` / `request_permissions_result` 的纯逻辑写在本文件的第 8 节
// （`mod node_class` 之外，这样不带 `gdext-bindings` 也能编），这里把它们抬进来。
use crate::graphwar_root_node::{
    compose_media_storage_path, permissions_result, save_level, MediaPathHost,
    PermissionsResult, SaveLevelDecision, SaveLevelInputs, SaveLevelSkip,
};

/// `_ready` 里三个 holder 的节点名（[`READY_NODES`]，**观测**）。
///
/// 顺序同原版：`ScreensControl` → `IAP_holder` → `Ad_holder`。
pub const HOLDER_NAMES: [&str; 3] = [READY_NODES[0].name, READY_NODES[1].name, READY_NODES[2].name];

/// `Ad_holder` 挂的扩展类名（**推断**：`docs/16` §15.4 记的 `upcast_ref` 目标池里
/// 有 `graphwar_ad_switch::GraphwarAdSwitch`，但没有逐条对上哪个 holder 上抛到哪个类）。
pub const AD_HOLDER_CLASS: &str = crate::graphwar_ad_switch::CLASS;

/// `GraphwarGameClient::new` 注册了多少个 manager（`graphwar_module_container::REGISTRATION_SITES[0]`）。
///
/// 档位：**观测**（arm64 `0x409c70` 的注册点数；`graphwar_module_container` 的
/// `ADD_MODULE_COUNT` = 25 是**表里**的模块类型数，两者不同）。
pub const MANAGER_REGISTRATION_COUNT: usize = graphwar_module_container::REGISTRATION_SITES[0].count;

/// **Setup 屏**的屏名（`docs/16` §15.2 的 `.rodata` 原文 `0x1bda32`，9 字节）。
///
/// 与 `Screen::GameSetup.name()` 相等（单测断言，不另写第二份名字）。
pub const SETUP_SCREEN_NAME: &str = "GameSetup";

/// **Game 屏**的屏名（`docs/16` §15.2 的 `.rodata` 原文 `0x1bd92b`，10 字节）。
///
/// ⚠️ 它是 `0x3af850` 里**被单列处理**的那一屏（进出口要动广告），但这一条不影响
/// 本文件把它当成"Game 屏"用：Game 屏的内容（棋盘 / 士兵）挂在这一屏下面。
pub const GAME_SCREEN_NAME: &str = "PlayScreen";

/// Game 屏里棋盘节点的**节点名**。
///
/// 档位：**观测** —— `docs/16` §2.1.10 的运行时 dump 里那条链是
/// `PlayScreen/.../GamePlane/PlaneContainer/GraphwarPlane`，节点自己的名字就是它。
pub const PLANE_NODE_NAME: &str = "GraphwarPlane";

/// Game 屏（以及棋盘 / 绘制器）的尺寸 = `client/project.godot` 的
/// `display/window/size/viewport_width/height`（1600×900）。
///
/// 档位：**我方选择** —— 原版这一屏的尺寸由 `.tscn` 的容器布局给
/// （`PlayScreen/.../PlaneContainer`），我们没有那套场景；写死一个视口尺寸
/// 只是为了让 `entity_drawer::sprite_transform` 的 `k = size.x / 50` 不至于乘 0。
pub const VIEWPORT_SIZE: (f32, f32) = (1600.0, 900.0);

/// 把 `[`crate::graphwar_root_node::ScreenHost`] 落到真子节点上的适配器。
///
/// 原版这三条对应三个 gdext 调用（`docs/16` §15.5）：
/// * `upcast_ref` + `call *0x9ba978`（收一个 bool）→ [`ScreenHost::set_visible`]；
/// * `0x39fe10` + `call *0x9ba720`（`(out, gd, name, len, 8, 0)`）→ [`ScreenHost::call_deferred`]；
/// * `call *0x9baa20`（无参、返回 bool）→ [`ScreenHost::play_screen_visible`]。
///
/// 三条 GOT 槽的**引擎成员名至今未定名**（`docs/16` §15.9），所以这里只写意图结构。
struct NodeScreenHost<'a> {
    /// 屏名 → 真 `Control` 节点（屏表 `+0x1638`，动态收录 `ScreensControl` 子节点）。
    screens: &'a mut BTreeMap<String, Gd<Control>>,
    /// `call_deferred` 的方法名流水（`Ad_holder` 上根本没有这两个方法，只记名字）。
    deferred: &'a mut Vec<GString>,
    /// 真的写出了多少次 `set_visible`（观测点）。
    writes: &'a mut i64,
}

impl ScreenHost for NodeScreenHost<'_> {
    fn set_visible(&mut self, screen: &str, visible: bool) {
        if let Some(node) = self.screens.get_mut(screen) {
            node.set_visible(visible);
            *self.writes += 1;
        }
    }

    fn call_deferred(&mut self, method: &str) {
        self.deferred.push(GString::from(method));
    }

    fn play_screen_visible(&self) -> bool {
        self.screens
            .get(GAME_SCREEN_NAME)
            .map(|node| node.is_visible())
            .unwrap_or(false)
    }
}

/// 将纯逻辑 [`crate::graphwar_root_node::show_pop_up`] 落到真实屏表上的适配器：
/// 仅把目标节点 `set_visible(true)`，不隐藏任何其他屏（叠层弹窗语义）。
struct NodePopUpHost<'a> {
    screens: &'a mut BTreeMap<String, Gd<Control>>,
    writes: &'a mut i64,
}

impl PopUpHost for NodePopUpHost<'_> {
    type Node = usize;

    fn popup_by_name(&mut self, name: &str) -> Option<Self::Node> {
        self.screens.keys().position(|k| k == name)
    }

    fn upcast_canvas_item(&mut self, node: Self::Node) -> Self::Node {
        node
    }

    fn set_visible(&mut self, node: Self::Node, visible: bool) {
        if let Some((_, ctrl)) = self.screens.iter_mut().nth(node) {
            ctrl.set_visible(visible);
            *self.writes += 1;
        }
    }
}

/// 无真战役按钮树时的空节点接收器（仅用于未挂载场景树的隔离写盘路径）。
struct NoopCampaignNodes;

impl CampaignLevelNodes for NoopCampaignNodes {
    fn set_level_visible(&mut self, _node_name: &str, _visible: bool) -> Option<()> {
        Some(())
    }
}

/// 供命令总线执行完毕后在 `GraphwarRootNode` 主体上直接落地的实时运行期操作。
#[derive(Debug, Clone, PartialEq, Eq)]
enum RootRuntimeOp {
    StartServer,
    ConnectLocalServer,
    SetupLevel(String),
    ConnectRemote(std::net::SocketAddr),
    StopSession,
    AddBot(u32),
    ReplayNextCheckpoint,
    ReplayPrevCheckpoint,
    ReplayTogglePause,
    EnableReplayButtons(bool),
    PlaneClearState,
    PlayScreenClearState,
    PlaneQueueRedraw,
    PlaneUpdateEntities,
    SetHiddenMuted(bool),
    CheckSaveLevel,
    StartGame,
    FireFunction,
    KeypadKey(String),
}

fn is_play_keypad_command(cmd: &str) -> bool {
    matches!(
        cmd,
        "C" | "π"
            | "e"
            | "0"
            | "1"
            | "2"
            | "3"
            | "4"
            | "5"
            | "6"
            | "7"
            | "8"
            | "9"
            | "."
            | "("
            | ")"
            | "+"
            | "-"
            | "*"
            | "/"
            | "^"
            | "x"
            | "y"
            | "y'"
            | "abs("
            | "ln("
            | "sqrt("
            | "sin("
            | "cos("
            | "tan("
            | "exp("
            | "⌫"
            | "⌦"
            | "←"
            | "→"
            | "⇤"
            | "⇥"
    )
}

/// 打包实体准备圈颜色并确保 `team_mirror` 位与当前棋盘水平翻转方向一致。
fn pack_entity_ring_color(r: u8, g: u8, b: u8, mirror_x: bool) -> i64 {
    let mut packed = u32::from(r) | (u32::from(g) << 8) | (u32::from(b) << 16);
    let current_mirror = crate::entity_drawer::team_mirror(packed);
    if current_mirror != mirror_x {
        if mirror_x {
            packed = (packed & !1u32) | (1u32 << 8);
        } else {
            packed &= !(1u32 << 8);
        }
    }
    i64::from(packed)
}

/// 将 `GraphwarBackend::process` 接到 `GraphwarRootNode` 的实时客户端与本地房源广播上。
struct LiveRootBackendHost<'a> {
    live_client: &'a mut Option<LiveGameClient>,
    embedded_server_port: Option<u16>,
    room_info: Option<Broadcast>,
    ticks_stepped: u32,
    replay_steps: u32,
    lan_pumps: u32,
    broker_pumps: u32,
    last_lan_port: Option<u16>,
}

impl BackendProcessHost for LiveRootBackendHost<'_> {
    fn gsm_game_state(&self) -> GameState {
        self.live_client
            .as_ref()
            .map(|c| c.game_state())
            .unwrap_or(GameState::Setup)
    }

    fn server_port(&self) -> Option<u16> {
        self.embedded_server_port
    }

    fn process_replay_player(&mut self) {
        if let Some(client) = self.live_client.as_mut() {
            client.pump_replay_events_only();
            self.replay_steps = self.replay_steps.saturating_add(1);
        }
    }

    fn process_game_client(&mut self) {
        if let Some(client) = self.live_client.as_mut() {
            self.ticks_stepped = client.process();
        }
    }

    fn set_lan_room_info(&mut self, port: u16) {
        self.last_lan_port = Some(port);
    }

    fn process_lan_broadcaster(&mut self) {
        self.lan_pumps = self.lan_pumps.saturating_add(1);
    }

    fn process_broker(&mut self) {
        self.broker_pumps = self.broker_pumps.saturating_add(1);
    }

    fn lan_room_info(&self, _port: u16) -> Option<Broadcast> {
        self.room_info.clone()
    }
}

/// 在 `process_game_state_transition` 期间收集延迟落地动作，避免同时可变借用多个子系统。
#[derive(Default)]
struct TransitionCollector {
    disconnect_reason: Option<String>,
    show_screens: Vec<Screen>,
    show_popups: Vec<Screen>,
    check_save_level: bool,
    stop_session: bool,
    stop_lan_and_broker: bool,
    plane_clear_state: bool,
    update_endgame_popup: bool,
    disconnected_label: Option<String>,
}

impl GameStateTransitionHost for TransitionCollector {
    fn on_show_screen(&mut self, screen: Screen) {
        self.show_screens.push(screen);
    }

    fn on_show_pop_up(&mut self, popup: Screen) {
        self.show_popups.push(popup);
    }

    fn on_check_save_level(&mut self) {
        self.check_save_level = true;
    }

    fn on_stop_client(&mut self) {
        self.stop_session = true;
    }

    fn on_stop_server(&mut self) {
        self.stop_session = true;
    }

    fn on_stop_lan_broadcaster(&mut self) {
        self.stop_lan_and_broker = true;
    }

    fn on_stop_server_broker_handler(&mut self) {
        self.stop_lan_and_broker = true;
    }

    fn on_drop_replay_player(&mut self) {
        self.stop_session = true;
    }

    fn on_plane_clear_state(&mut self) {
        self.plane_clear_state = true;
    }

    fn on_update_end_game_pop_up(&mut self) {
        self.update_endgame_popup = true;
    }

    fn on_save_game(&mut self) {
        self.check_save_level = true;
    }

    fn on_disconnect_reason(&self) -> Option<String> {
        self.disconnect_reason.clone()
    }

    fn on_set_disconnected_label(&mut self, text: &str) {
        self.disconnected_label = Some(text.to_owned());
    }
}

/// 供尚未迁回 Rust 的过渡屏（Batch 3B/3C 与 Wave 4）消费的桥接动作。
///
/// 由 `GraphwarRootNode` 在完成全部原生 Rust 节点/状态更新后统一产出，
/// 再在释放借用后交给 `/root/App._apply_root_actions`，彻底杜绝 gdext 重入借用 panic。
#[derive(Debug, Clone, PartialEq, Eq)]
enum AppBridgeAction {
    ShowScreen(&'static str),
    ShowPopUp(&'static str),
    SelectLevel(String),
    StartLevel(String),
    CreateGame,
    ConnectRemote(String),
    StopMatch,
    StartLanAndBroker,
    StopLanAndBroker,
    AddBot(u32),
    ToggleMute(bool),
    ToggleNames(bool),
    ToggleViewFunctions(bool),
    ReplayUpdate,
    PlayReplay(String),
    SyncSetupState,
    BackendButton(String),
}

impl AppBridgeAction {
    fn to_variant_dict(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        match self {
            Self::ShowScreen(screen) => {
                d.set("op", &GString::from("show_screen"));
                d.set("screen", &GString::from(*screen));
            }
            Self::ShowPopUp(popup) => {
                d.set("op", &GString::from("show_pop_up"));
                d.set("popup", &GString::from(*popup));
            }
            Self::SelectLevel(key) => {
                d.set("op", &GString::from("select_level"));
                d.set("key", &GString::from(key.as_str()));
            }
            Self::StartLevel(key) => {
                d.set("op", &GString::from("start_level"));
                d.set("key", &GString::from(key.as_str()));
            }
            Self::CreateGame => {
                d.set("op", &GString::from("create_game"));
            }
            Self::ConnectRemote(addr) => {
                d.set("op", &GString::from("connect_remote"));
                d.set("addr", &GString::from(addr.as_str()));
            }
            Self::StopMatch => {
                d.set("op", &GString::from("stop_match"));
            }
            Self::StartLanAndBroker => {
                d.set("op", &GString::from("start_lan_and_broker"));
            }
            Self::StopLanAndBroker => {
                d.set("op", &GString::from("stop_lan_and_broker"));
            }
            Self::AddBot(strength) => {
                d.set("op", &GString::from("add_bot"));
                d.set("strength", *strength as i64);
            }
            Self::ToggleMute(muted) => {
                d.set("op", &GString::from("toggle_mute"));
                d.set("muted", *muted);
            }
            Self::ToggleNames(show_names) => {
                d.set("op", &GString::from("toggle_names"));
                d.set("show_names", *show_names);
            }
            Self::ToggleViewFunctions(view_functions) => {
                d.set("op", &GString::from("toggle_view_functions"));
                d.set("view_functions", *view_functions);
            }
            Self::ReplayUpdate => {
                d.set("op", &GString::from("replay_update"));
            }
            Self::PlayReplay(path) => {
                d.set("op", &GString::from("play_replay"));
                d.set("path", &GString::from(path.as_str()));
            }
            Self::SyncSetupState => {
                d.set("op", &GString::from("sync_setup_state"));
            }
            Self::BackendButton(cmd) => {
                d.set("op", &GString::from("backend_button"));
                d.set("cmd", &GString::from(cmd.as_str()));
            }
        }
        d
    }
}

/// 将静音状态同步到 Master 音频总线与场景中存在的 `MuteButton` 图标。
fn apply_mute_to_tree(
    self_node: &Gd<Node>,
    texture_loader: &Rc<RefCell<GodotTextureLoader>>,
    muted: bool,
) {
    let mut audio = AudioServer::singleton();
    let bus = audio.get_bus_index("Master");
    if bus >= 0 {
        audio.set_bus_mute(bus, muted);
    }
    if let Some(mut mute_btn) =
        GraphwarNodes::get_node_by_name_rec::<Button>(self_node.clone(), "MuteButton")
    {
        if let Some(tex) = texture_loader.borrow().get_mute_button_texture(muted) {
            mute_btn.set_button_icon(&tex);
        }
    }
}

/// 按原版 `GraphwarRootNode::process_button_pressed` 填充 `JoinLevelPopUp` 内的标题、说明、
/// 四格模式图标与 `TimeModeButton` 回合上限显示（含 `level_10` 弹窗 `Some(4)` 特异点）。
fn populate_join_level_popup_nodes(
    screens: &BTreeMap<String, Gd<Control>>,
    texture_loader: &Rc<RefCell<GodotTextureLoader>>,
    level_key: &str,
) -> bool {
    let Some(level) = level_info_by_key(level_key) else {
        return false;
    };
    let Some(popup_ctrl) = screens.get(Screen::JoinLevelPopUp.name()) else {
        return false;
    };
    let popup_node = popup_ctrl.clone().upcast::<Node>();

    if let Some(mut title) =
        GraphwarNodes::get_node_by_name_rec::<Label>(popup_node.clone(), "LevelTitleLabel")
    {
        title.set_text(&GString::from(level.title));
    }
    if let Some(mut desc) =
        GraphwarNodes::get_node_by_name_rec::<TextEdit>(popup_node.clone(), "LevelDescriptionEdit")
    {
        desc.set_text(&GString::from(level.description));
    }

    let loader = texture_loader.borrow();
    if let Some(mut axis_btn) =
        GraphwarNodes::get_node_by_name_rec::<Button>(popup_node.clone(), "AxisModeButton")
    {
        if let Some(tex) = loader.get_axis_mode_texture(level.modes.axis()) {
            axis_btn.set_button_icon(&tex);
        }
    }
    if let Some(mut func_btn) =
        GraphwarNodes::get_node_by_name_rec::<Button>(popup_node.clone(), "FunctionModeButton")
    {
        if let Some(tex) = loader.get_function_mode_texture(level.modes.function()) {
            func_btn.set_button_icon(&tex);
        }
    }
    if let Some(mut turn_btn) =
        GraphwarNodes::get_node_by_name_rec::<Button>(popup_node.clone(), "TurnModeButton")
    {
        if let Some(tex) = loader.get_turn_mode_texture(level.modes.turn()) {
            turn_btn.set_button_icon(&tex);
        }
    }
    if let Some(mut time_btn) =
        GraphwarNodes::get_node_by_name_rec::<Button>(popup_node, "TimeModeButton")
    {
        match level.join_level_time_display() {
            JoinLevelTimeDisplay::TurnLimit(n) => {
                time_btn.call("set_button_icon", &[Variant::nil()]);
                let text = n.to_string();
                time_btn.set_text(&GString::from(text.as_str()));
            }
            JoinLevelTimeDisplay::TimeIcon(mode) => {
                if let Some(tex) = loader.get_time_mode_texture(mode) {
                    time_btn.set_button_icon(&tex);
                }
                time_btn.set_text(&GString::new());
            }
        }
    }
    true
}

/// 将 39 + 2 命令总线 [`CommandBusHost`] 接到真实 `GraphwarRootNode` 场景与控制器上的活体宿主。
struct LiveCommandBusHost<'a> {
    self_node: Gd<Node>,
    screens: &'a mut BTreeMap<String, Gd<Control>>,
    screen_order: &'a [String],
    ads_slot: bool,
    deferred_log: &'a mut Vec<GString>,
    visibility_writes: &'a mut i64,
    last_queried: &'a mut GString,
    texture_loader: &'a Rc<RefCell<GodotTextureLoader>>,
    player_config: &'a Rc<RefCell<GraphwarPlayerConfig>>,
    backend: &'a Rc<RefCell<GraphwarBackend>>,
    lobby_control: Option<&'a Rc<RefCell<LiveLobbyControl>>>,
    replay_screen_control: Option<&'a Rc<RefCell<LiveReplayScreenControl>>>,
    setup_control: Option<&'a Rc<RefCell<LiveSetupControl>>>,
    play_screen_control: Option<&'a Rc<RefCell<GodotPlayScreenHost>>>,
    audio_control: Option<&'a Rc<RefCell<GodotAudioControl>>>,
    lan_listen_port: u16,
    broker_addr: Option<std::net::SocketAddr>,
    from_button_channel: bool,
    has_live_client: bool,
    live_replay_paused: bool,
    logger: &'a mut GraphwarLogger,
    is_leader_local: bool,
    actions: Vec<AppBridgeAction>,
    runtime_ops: Vec<RootRuntimeOp>,
}

impl LiveCommandBusHost<'_> {
    fn push_stop_match_once(&mut self) {
        if !matches!(self.actions.last(), Some(AppBridgeAction::StopMatch)) {
            self.actions.push(AppBridgeAction::StopMatch);
        }
    }

    fn sync_local_room_broadcast(&self) {
        let Some(setup) = self.setup_control else {
            return;
        };
        let mut backend = self.backend.borrow_mut();
        if !backend.is_live_lan_running() {
            return;
        }
        if let Some(info) = setup.borrow().to_broadcast(DEFAULT_LOCAL_SERVER_PORT) {
            let _ = backend.set_live_lan_room_info(info, DEFAULT_LOCAL_SERVER_PORT);
        } else {
            let _ = backend.clear_live_lan_room_info();
        }
    }
}

impl CommandBusHost for LiveCommandBusHost<'_> {
    fn on_show_screen(&mut self, screen: Screen) {
        let entries: Vec<&str> = self.screen_order.iter().map(String::as_str).collect();
        let mut writes = 0i64;
        {
            let mut host = NodeScreenHost {
                screens: self.screens,
                deferred: self.deferred_log,
                writes: &mut writes,
            };
            apply_show_screen(&mut host, &entries, screen.name(), self.ads_slot);
        }
        *self.visibility_writes += writes;
        *self.last_queried = GString::from(screen.name());
        self.actions.push(AppBridgeAction::ShowScreen(screen.name()));
    }

    fn on_show_pop_up(&mut self, popup: Screen) {
        let mut writes = 0i64;
        {
            let mut host = NodePopUpHost {
                screens: self.screens,
                writes: &mut writes,
            };
            apply_show_pop_up(&mut host, popup.name());
        }
        *self.visibility_writes += writes;
        self.actions.push(AppBridgeAction::ShowPopUp(popup.name()));
    }

    fn on_populate_join_level_popup(&mut self, level_key: &str) {
        populate_join_level_popup_nodes(self.screens, self.texture_loader, level_key);
        self.actions
            .push(AppBridgeAction::SelectLevel(level_key.to_owned()));
    }

    fn on_is_leader_local(&self) -> bool {
        if let Some(setup) = self.setup_control {
            return setup.borrow().is_leader_local();
        }
        self.is_leader_local
    }

    fn on_start_server(&mut self) {
        let _ = self.backend.borrow_mut().start_server(0, 0);
        self.runtime_ops.push(RootRuntimeOp::StartServer);
    }

    fn on_start_client_to_local_server(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::ConnectLocalServer);
    }

    fn on_setup_level(&mut self, level_key: &str) {
        self.runtime_ops
            .push(RootRuntimeOp::SetupLevel(level_key.to_owned()));
        self.actions
            .push(AppBridgeAction::StartLevel(level_key.to_owned()));
    }

    fn on_read_join_ip_text(&self) -> String {
        let found = if self.self_node.is_inside_tree() {
            GraphwarNodes::get_node_by_name::<LineEdit>(self.self_node.clone(), "JoinIpIpLineEdit")
        } else {
            GraphwarNodes::get_node_by_name_rec::<LineEdit>(
                self.self_node.clone(),
                "JoinIpIpLineEdit",
            )
        };
        found
            .map(|edit| edit.get_text().to_string())
            .unwrap_or_default()
    }

    fn on_start_client_to_remote_server(&mut self, addr: std::net::SocketAddr) {
        self.runtime_ops.push(RootRuntimeOp::ConnectRemote(addr));
        self.actions
            .push(AppBridgeAction::ConnectRemote(addr.to_string()));
    }

    fn on_stop_client(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::StopSession);
        self.push_stop_match_once();
    }

    fn on_stop_server(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::StopSession);
        self.push_stop_match_once();
    }

    fn on_start_lan_broadcaster(&mut self) {
        if !self.backend.borrow().is_live_lan_running() {
            let _ = self
                .backend
                .borrow_mut()
                .start_lan_broadcaster_live(self.lan_listen_port);
        }
        self.sync_local_room_broadcast();
        self.actions.push(AppBridgeAction::StartLanAndBroker);
    }

    fn on_stop_lan_broadcaster(&mut self) {
        let _ = self.backend.borrow_mut().stop_lan_broadcaster();
        if let Some(lobby) = self.lobby_control {
            if !lobby.borrow().show_global() {
                lobby.borrow().lan_vbox().bind_mut().clear_live_rows();
            }
        }
        self.actions.push(AppBridgeAction::StopLanAndBroker);
    }

    fn on_start_server_broker_handler(&mut self) {
        if let Some(addr) = self.broker_addr {
            if !self.backend.borrow().live_broker_running() {
                let _ = self
                    .backend
                    .borrow_mut()
                    .start_server_broker_handler_live(Some(addr));
            }
        }
    }

    fn on_stop_server_broker_handler(&mut self) {
        let _ = self.backend.borrow_mut().stop_server_broker_handler();
        if let Some(lobby) = self.lobby_control {
            if lobby.borrow().show_global() {
                lobby.borrow().lan_vbox().bind_mut().clear_live_rows();
            }
        }
    }

    fn on_request_add_bot(&mut self, strength: u32) {
        if self.has_live_client {
            self.runtime_ops.push(RootRuntimeOp::AddBot(strength));
        } else if let Some(setup) = self.setup_control {
            let _ = setup.borrow_mut().add_bot_with_strength(strength);
            self.sync_local_room_broadcast();
        }
        self.actions.push(AppBridgeAction::AddBot(strength));
        self.actions.push(AppBridgeAction::SyncSetupState);
    }

    fn on_toggle_mute(&mut self) {
        let next = !self.player_config.borrow().muted;
        let mut file = GodotPlayerConfigFile::default();
        self.player_config.borrow_mut().set_muted(next, &mut file);
        if let Some(audio) = self.audio_control {
            audio.borrow_mut().set_muted(next);
        } else {
            apply_mute_to_tree(&self.self_node, self.texture_loader, next);
        }
        self.actions.push(AppBridgeAction::ToggleMute(next));
    }

    fn on_toggle_names(&mut self) {
        let show_names = if let Some(psc) = self.play_screen_control {
            psc.borrow_mut().toggle_names()
        } else {
            true
        };
        self.actions.push(AppBridgeAction::ToggleNames(show_names));
    }

    fn on_toggle_view_functions(&mut self) {
        let view_functions = if let Some(psc) = self.play_screen_control {
            psc.borrow_mut().toggle_view_functions()
        } else {
            false
        };
        self.actions
            .push(AppBridgeAction::ToggleViewFunctions(view_functions));
    }

    fn on_replay_update(&mut self) {
        if let Some(replay_ctrl) = self.replay_screen_control {
            let _ = replay_ctrl.borrow_mut().update();
        }
        self.actions.push(AppBridgeAction::ReplayUpdate);
    }

    fn on_enable_replay_buttons(&mut self) {
        self.runtime_ops
            .push(RootRuntimeOp::EnableReplayButtons(true));
    }

    fn on_disable_replay_buttons(&mut self) {
        self.runtime_ops
            .push(RootRuntimeOp::EnableReplayButtons(false));
    }

    fn on_replay_next_checkpoint(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::ReplayNextCheckpoint);
    }

    fn on_replay_prev_checkpoint(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::ReplayPrevCheckpoint);
    }

    fn on_replay_toggle_pause(&mut self) {
        self.live_replay_paused = !self.live_replay_paused;
        self.runtime_ops.push(RootRuntimeOp::ReplayTogglePause);
    }

    fn on_replay_is_paused(&self) -> bool {
        self.live_replay_paused
    }

    fn on_plane_clear_state(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::PlaneClearState);
    }

    fn on_play_screen_clear_state(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::PlayScreenClearState);
    }

    fn on_plane_queue_redraw(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::PlaneQueueRedraw);
    }

    fn on_plane_update_entities(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::PlaneUpdateEntities);
    }

    fn on_set_hidden_muted(&mut self, hidden: bool) {
        self.runtime_ops.push(RootRuntimeOp::SetHiddenMuted(hidden));
    }

    fn on_check_save_level(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::CheckSaveLevel);
    }

    fn on_enable_play_chat_button(&mut self, enabled: bool) {
        if let Some(setup) = self.setup_control {
            setup.borrow_mut().enable_play_chat_button(enabled);
        }
    }

    fn on_setup_clear_state(&mut self) {
        if let Some(setup) = self.setup_control {
            setup.borrow_mut().clear_state();
        }
    }

    fn on_iap_unlock_skins(&mut self) {
        self.logger.log("unlock_skins".to_owned());
        if let Some(mut iap) =
            GraphwarNodes::get_node_by_name_rec::<Node>(self.self_node.clone(), HOLDER_NAMES[1])
        {
            if iap.has_method("purchase_graphwar_support") {
                iap.call_deferred("purchase_graphwar_support", &[]);
            }
        }
    }

    fn on_backend_button_pressed(&mut self, cmd: &str) {
        if self.from_button_channel
            && matches!(
                cmd,
                "show_local" | "show_global" | "lock_game" | "toggle_chat" | "play_replay"
            )
        {
            return;
        }
        match cmd {
            "start_game" => {
                self.runtime_ops.push(RootRuntimeOp::StartGame);
            }
            "fire" => {
                self.runtime_ops.push(RootRuntimeOp::FireFunction);
            }
            other if is_play_keypad_command(other) => {
                self.runtime_ops
                    .push(RootRuntimeOp::KeypadKey(other.to_owned()));
            }
            _ => {
                self.actions
                    .push(AppBridgeAction::BackendButton(cmd.to_owned()));
            }
        }
    }
}

/// 命令枚举的诊断短名（供 `last_button_command()` 观测）。
fn button_command_tag(cmd: ButtonCommand<'_>) -> &'static str {
    match cmd {
        ButtonCommand::PlayerSettings => "player_settings",
        ButtonCommand::ExitPlayerSettings => "exit_player_settings",
        ButtonCommand::Campaign => "campaign",
        ButtonCommand::Level(_) => "level",
        ButtonCommand::NextCheckpoint => "next_checkpoint",
        ButtonCommand::Replay => "replay",
        ButtonCommand::PrevCheckpoint => "prev_checkpoint",
        ButtonCommand::AddBot => "add_bot",
        ButtonCommand::JoinIp => "join_ip",
        ButtonCommand::ExitPlay => "exit_play",
        ButtonCommand::AddBotTier(_) => "add_bot_tier",
        ButtonCommand::SaveClip => "save_clip",
        ButtonCommand::PlayPause => "play_pause",
        ButtonCommand::StartLevel => "start_level",
        ButtonCommand::Multiplayer => "multiplayer",
        ButtonCommand::CreateGame => "create_game",
        ButtonCommand::ToggleMute => "toggle_mute",
        ButtonCommand::CancelLevel => "cancel_level",
        ButtonCommand::JoinJoinIp => "join_join_ip",
        ButtonCommand::ToggleNames => "toggle_names",
        ButtonCommand::SaveSummary => "save_summary",
        ButtonCommand::UnlockSkins => "unlock_skins",
        ButtonCommand::ExitCampaign => "exit_campaign",
        ButtonCommand::AskExitPlay => "ask_exit_play",
        ButtonCommand::CancelAddBot => "cancel_add_bot",
        ButtonCommand::ExitLanLobby => "exit_lan_lobby",
        ButtonCommand::CancelJoinIp => "cancel_join_ip",
        ButtonCommand::ExitGameSetup => "exit_game_setup",
        ButtonCommand::OkDisconnected => "ok_disconnected",
        ButtonCommand::SaveScreenshot => "save_screenshot",
        ButtonCommand::CancelExitPlay => "cancel_exit_play",
        ButtonCommand::ExitReplayLobby => "exit_replay_lobby",
        ButtonCommand::CancelConnecting => "cancel_connecting",
        ButtonCommand::ToggleViewFunctions => "toggle_view_functions",
        ButtonCommand::BackendStartGame => "start_game",
        ButtonCommand::BackendFire => "fire",
        ButtonCommand::Unhandled(_) => "unhandled",
    }
}

/// `GraphwarRootNode` 的节点骨架。
///
/// 子节点树（建好之后）：
///
/// ```text
/// GraphwarRootNode            ← 本类（Node）
/// ├── ScreensControl         ← 空 Node 容器（原版 ready 里 get_node 过）
/// │   ├── MainMenu … DisconnectedPopUp   （15 个 Control，名字 = Screen::name()）
/// │   ├── GameSetup          ← **Setup 屏**：GraphwarSetupControl（真节点类）
/// │   └── PlayScreen         ← **Game 屏**：Control 容器
/// │       └── GraphwarPlane            ← 棋盘本体（真节点类）
/// │           └── @EntityDrawer@N      ← 实体绘制器（真节点类，自动名）
/// ├── IAP_holder             ← 空 Node 占位（原版 ready 里 get_node 过）
/// ├── Ad_holder              ← GraphwarAdSwitch（另一个扩展类）
/// └── GraphwarModuleContainer
///     └── GraphwarBanList … （25 个空 Node，名字 = 模块类名；**真装配在 Rust 容器里**）
/// ```
#[derive(GodotClass)]
#[class(base = Node)]
pub struct GraphwarRootNode {
    base: Base<Node>,

    /// `0x3af850` 的第 4 实参（那个 16 字节捕获态里的 bool）。
    ///
    /// 档位：**推断**（`0x3b0830` 的 4 个调用点把它写死 0、`0x3a7bed`（切到 `PlayScreen`）
    /// 写死 1 ⇒ 最自然的语义是"这次切屏允许动广告"；缺的证据：运行时读那个捕获态）。
    #[export]
    ads_slot: bool,

    /// 屏表（原版 `self+0x1638` 的 `HashMap<String, Gd<Control>>`，动态从 `ScreensControl` 子节点填充）。
    screens: BTreeMap<String, Gd<Control>>,

    /// 屏表的插入顺序（独立骨架下保持 `ALL_SCREENS` 顺序；真场景下保持 `ScreensControl` 子节点顺序）。
    screen_order: Vec<String>,

    /// 贴图加载器共享句柄（原版 `+0x16a0`：`Rc<RefCell<GraphwarTextureLoader>>`，在 `init` 中构造）。
    texture_loader: Rc<RefCell<GodotTextureLoader>>,

    /// 玩家配置共享句柄（原版 `+0x16a8`：`Rc<RefCell<GraphwarPlayerConfig>>`，在 `init` 中读取 `user://player.config`）。
    player_config: Rc<RefCell<GraphwarPlayerConfig>>,

    /// 玩家选项屏控制器（原版 `GraphwarPlayerScreenControl`，在 `ready` 中挂载）。
    player_screen_control: Option<Rc<RefCell<LivePlayerScreenControl>>>,

    /// 战役控制器（原版 `GraphwarCampaignControl`，在 `ready` 中挂载并执行 `load_current_level`）。
    campaign_control: Option<Rc<RefCell<LiveCampaignControl>>>,

    /// 对局界面控件控制器（原版 `GraphwarPlayScreenControl`，在 `ready` 中挂载）。
    play_screen_control: Option<Rc<RefCell<GodotPlayScreenHost>>>,

    /// 音频控制器（原版 `GraphwarAudioControl`，在 `ready` 中挂载）。
    audio_control: Option<Rc<RefCell<GodotAudioControl>>>,

    /// 后端实时网络与会话容器（LAN UDP 广播器 + Global Broker TCP 处理器）。
    backend: Rc<RefCell<GraphwarBackend>>,

    /// 大厅源切换控制器（原版 `GraphwarLobbyControl`，绑定 `ShowLocalButton` / `ShowGlobalButton` / `GraphwarLanVBox`）。
    lobby_control: Option<Rc<RefCell<LiveLobbyControl>>>,

    /// 回放屏主线程分帧加载控制器（原版 `GraphwarReplayScreenControl`）。
    replay_screen_control: Option<Rc<RefCell<LiveReplayScreenControl>>>,

    /// 房间设置与聊天控制器（原版 `GraphwarSetupControl` + `ChatPopUp` + `RankIcon`）。
    setup_control: Option<Rc<RefCell<LiveSetupControl>>>,

    /// `GraphwarLanVBox` 点击 Join 后投递到根节点的远端连接通道。
    lan_connect_tx: Sender<std::net::SocketAddr>,
    lan_connect_rx: Receiver<std::net::SocketAddr>,

    /// `GraphwarReplayScreenControl` 点击 `PlayReplayButton` 后送回的事件流与路径通道。
    replay_events_rx: Option<Receiver<LoadedGame>>,
    replay_path_rx: Option<Receiver<String>>,
    last_selected_replay_path: String,

    /// 当前局域网 UDP 监听端口（默认 42968；支持运行时改绑临时端口用于隔离测试）。
    lan_listen_port: u16,

    /// 显式配置的 Global Broker 地址（可选来自环境变量 `GW2_BROKER_ADDR` 或 `set_broker_address`）。
    broker_addr: Option<std::net::SocketAddr>,

    /// 供实时音频宿主推进 `process` 的帧时钟与活跃弹道快照。
    audio_tick: u32,
    audio_tick_override_nanos: u32,
    audio_active_functions: Vec<ActiveFunctionSnapshot>,
    manual_audio_functions: Vec<ActiveFunctionSnapshot>,

    /// 实时嵌入式对局服务端线程句柄（战役与房主局共用）。
    embedded_server: Option<EmbeddedServerHandle>,

    /// 实时 60 Hz 游戏客户端内核（覆盖战役、房主、客机联机与回放四种模式）。
    live_client: Option<LiveGameClient>,

    /// 当前嵌入式服务端的实际 TCP 监听端口（未启动时为 0）。
    live_server_port: u16,

    /// 真场景 `PlayScreen` 内的活体棋盘与函数输入框句柄。
    play_plane: Option<Gd<GraphwarPlane>>,
    play_func_input: Option<Gd<GraphwarFunctionInput>>,

    /// `GraphwarFunctionInput` 原生提交回调投递通道（避免跨 FFI 重入借用）。
    func_fire_tx: Sender<String>,
    func_fire_rx: Receiver<String>,

    /// 活体对局渲染同步状态（避免重复建节点/覆盖未完成的编辑文本/重放旧特效）。
    synced_entities: BTreeSet<u32>,
    synced_looks: HashMap<u32, (String, String, String)>,
    synced_functions: HashMap<u32, (u32, usize)>,
    live_ring_bases: HashMap<u32, f64>,
    deferred_effects: Vec<LiveEffectSpawn>,
    last_effect_tick: u32,
    last_synced_function_events: u64,
    last_sent_func_text: String,
    last_local_turn_key: Option<(u32, u32, u32)>,
    last_func_input_turn: Option<u32>,
    last_disconnect_reason: String,
    campaign_seed_counter: u64,
    backend_process_calls: i64,
    live_ticks_total: i64,

    /// 按钮管理器（原版 `ButtonManager`，在 `ready` 中先于 `PlayerScreenControl::load_items` 挂载）。
    button_manager: Option<ButtonManager>,

    /// 按钮命令发送端（交给 `ButtonManager` 闭包推入命令）。
    button_tx: Sender<String>,

    /// 按钮命令接收端（`process` 每帧排空并派发给 `process_button_pressed`）。
    button_rx: Receiver<String>,

    /// 控制面状态（`AppMode`、`previous_game_state`、`selected_level` 与捕获闸门）。
    control_state: RootControlState,

    /// `Ad_holder` 子对象（`GraphwarAdSwitch`，基类为 `Control`，C-18 已定案）。
    ad_holder: Option<Gd<GraphwarAdSwitch>>,

    /// **已装配的模块容器**（22 个 manager，顺序 = 原版注册序，见 [`crate::_scaffold::root_wiring`]）。
    ///
    /// 原版这条链是 `root+0x1668`（某个 manager 的 `Rc<RefCell<_>>`）→ 该 manager `+0x238`
    /// （`Rc<RefCell<GraphwarModuleContainer>>`）→ `.borrow().get_module::<X>()`
    /// （`docs/02` §22.1）。我们没有那两跳，直接把容器挂在根节点上——**形状不同**，
    /// 但容器的语义（`TypeId` 键 + `Rc<RefCell<M>>` 值）是同一个。
    wiring: Option<RootWiring>,

    /// **Setup 屏**的真节点类（`GameSetup` 那一屏）。
    setup_screen: Option<Gd<GraphwarSetupControl>>,

    /// **Game 屏**里的棋盘本体（`GraphwarPlane`，`PlayScreen/GraphwarPlane`）。
    plane: Option<Gd<GraphwarPlane>>,

    /// 棋盘下的实体绘制器（`GraphwarPlane/@EntityDrawer@N`，**观测**的父子关系）。
    entity_drawer: Option<Gd<EntityDrawer>>,

    /// 三个 holder 是否已经建好（幂等标志）。
    built: bool,

    /// `call_deferred` 的方法名流水。
    deferred_log: Vec<GString>,

    /// `_ready` / `_process` 被调到几次（观测点）。
    ready_calls: i64,
    process_calls: i64,
    /// 累计 `set_visible` 写成功多少次（观测点）。
    visibility_writes: i64,
    /// 【2026-11-26 新增，task-30】`log(String)` 的落点：`graphwar_logger::GraphwarLogger`。
    ///
    /// 原版 `/root/GraphwarRootNode` 上有一个 **1 个参数**的注册方法 `log`，它是 5 份
    /// 原版平台桥 `.gd`（`android_iap` / `IAP_IOS` / `IAP_holder` 的子节点 /
    /// `IOS_album_holder` / `Android_mediastore_holder`）在**桌面上唯一会执行**的那一行。
    ///
    /// * **观测（二进制）**：注册点 `0x3b7328` 附近 `lea 0x1bdb95("log"), len=3` 与
    ///   `lea 0x19e490("GraphwarRootNode"), len=0x10` 同块，随后
    ///   `classdb_register_extension_class_method` 收到 `prtcalls`/`call_func`
    ///   两个回调 `0x3b6010`（ptrcall，`mov $1,%r8d` + `push $1` ⇒ **1 个参数**）与
    ///   `0x3b6340`（call_func）、flags 槽 `0x9524f0`。另两处同形注册块在
    ///   `0x3b604a` / `0x3b6387`；
    /// * **观测（原版字节）**：5 份 `.gd` 共 20 处 `root.log("…")`；
    /// * **推断**：落点是 `GraphwarLogger::log`（`log` 与 `GraphwarLogger` 的
    ///   `Rc<RefCell<_>>` 都在 `<GraphwarRootNode as INode>::init` 里建起来，
    ///   `docs/16` §30.5 记了 `log` ← `RootNode::process_button_pressed` 一条）。缺的
    ///   证据：x86 侧没有把 `GraphwarRootNode::log` 的 body 与 `0x45bc5c` 对上（我只拿到
    ///   注册回调，没拿到 body 归属）⇒ **落点这一跳是推断，不是逐位**。
    /// * **未知**：日志的出口（原版是 `tiny_http` 端点；HTTP 报文格式未读出）。
    ///   这里**不猜**：只做数据面（一行进缓冲），不打印、不开端口。
    logger: GraphwarLogger,
    /// 最近一次 [`GraphwarRootNode::show_screen`] 的屏名。
    last_queried: GString,

    /// 最近一次经 39 + 2 命令总线派发的命令分类短名。
    last_command: GString,
}

impl GraphwarRootNode {
    /// 建出或挂载节点骨架（幂等）。
    ///
    /// * 真场景模式（如 `client/scenes/main.tscn` 中已存在 `ScreensControl`）：直接扫描真实
    ///   `ScreensControl` 的全部 `Control` 子节点填入动态屏表，并绑定已有 `Ad_holder`，**绝不**
    ///   重复构造占位节点；
    /// * 独立测试模式（`base_classes_check.gd` / `assemble_check.gd` 等单独实例化根节点、树内尚无
    ///   `ScreensControl`）：保留原有的 4 子节点骨架 + 22-manager `RootWiring::assemble_demo()`。
    fn ensure_scene_graph(&mut self) -> i64 {
        if self.built {
            return self.child_slot_count();
        }

        let self_node = self.to_gd().upcast::<Node>();
        if let Some(existing_screens) =
            GraphwarNodes::get_node_by_name_rec::<Node>(self_node.clone(), HOLDER_NAMES[0])
        {
            self.screens.clear();
            self.screen_order.clear();
            for child in existing_screens.get_children().iter_shared() {
                if let Ok(ctrl) = child.try_cast::<Control>() {
                    let name = ctrl.get_name().to_string();
                    if !self.screens.contains_key(&name) {
                        self.screen_order.push(name.clone());
                    }
                    self.screens.insert(name, ctrl);
                }
            }
            if self.ad_holder.is_none() {
                self.ad_holder = GraphwarNodes::get_node_by_name_rec::<GraphwarAdSwitch>(
                    self_node,
                    HOLDER_NAMES[2],
                );
            }
            self.built = true;
            return self.child_slot_count();
        }

        // ⓪ **模块容器装配**（`docs/16` §41）：22 个 manager 按原版注册序、按 `TypeId` 进容器。
        //    先于建屏做，因为 Game 屏里的 3 个假实体与容器里 `GameStateManager` 的
        //    3 个 `Target` 是同一份数据（[`DEMO_SOLDIERS`]）。
        if self.wiring.is_none() {
            self.wiring = Some(RootWiring::assemble_demo());
        }

        // ① ScreensControl + 15 个屏（原版：`get_node("ScreensControl")` 之后写屏表 `+0x1638`）
        let mut screens_control = Node::new_alloc();
        screens_control.set_name(&StringName::from(HOLDER_NAMES[0]));
        for screen in ALL_SCREENS {
            let screen_name = screen.name().to_owned();
            if screen == Screen::GameSetup {
                // Setup 屏：**真节点类** `GraphwarSetupControl`（`docs/16` §35 那个类）。
                // 原版这一屏在 `.tscn` 里，我们这里由这个类自己建替身子节点。
                let mut node = GraphwarSetupControl::new_alloc();
                node.set_name(&StringName::from(SETUP_SCREEN_NAME));
                node.set_visible(false);
                node.set_size(Vector2::new(VIEWPORT_SIZE.0, VIEWPORT_SIZE.1));
                screens_control.add_child(&node.clone().upcast::<Node>());
                self.setup_screen = Some(node.clone());
                // 屏表装的是 `Control`（屏的基类），`GraphwarSetupControl` 是它的子类。
                self.screen_order.push(screen_name.clone());
                self.screens.insert(screen_name, node.upcast::<Control>());
                continue;
            }
            if screen == Screen::PlayScreen {
                // Game 屏：`Control` 容器 + 棋盘 + 实体绘制器（见 `build_game_screen`）。
                // 原版这一屏有 `play_screen_control`（Rust）；我们还没有那个模块的节点层，
                // 所以这里只是一个容器 —— **不是**"已经复原了 PlayScreenControl"。
                let mut node = Control::new_alloc();
                node.set_name(&StringName::from(GAME_SCREEN_NAME));
                node.set_visible(false);
                self.build_game_screen(&mut node);
                screens_control.add_child(&node.clone().upcast::<Node>());
                self.screen_order.push(screen_name.clone());
                self.screens.insert(screen_name, node);
                continue;
            }
            // 其余 13 个屏仍是 `Control` 占位。
            let mut node = Control::new_alloc();
            node.set_name(&StringName::from(screen.name()));
            node.set_visible(false);
            screens_control.add_child(&node.clone().upcast::<Node>());
            self.screen_order.push(screen_name.clone());
            self.screens.insert(screen_name, node);
        }
        self.base_mut()
            .add_child(&screens_control.upcast::<Node>());

        // ② IAP_holder：原版只 `get_node` 一次（内购信号挂在它上面），本骨架留空占位
        let mut iap = Node::new_alloc();
        iap.set_name(&StringName::from(HOLDER_NAMES[1]));
        self.base_mut().add_child(&iap.upcast::<Node>());

        // ③ Ad_holder：`GraphwarAdSwitch`（`Control` 子类，C-18 已定案）
        let mut ad = GraphwarAdSwitch::new_alloc();
        ad.set_name(&StringName::from(HOLDER_NAMES[2]));
        self.base_mut().add_child(&ad.clone().upcast::<Node>());
        self.ad_holder = Some(ad);

        // ④ 管理器**节点槽**：一个空 Node 容器 + 按 `MODULES` 建的空 Node。
        //    ⚠️ 名字是原版类名，但节点是空的 —— **真装配在 Rust 容器里**（第 ⓪ 步），
        //    节点树这一层只是把 25 个槽画出来（`module_slot_status()` 才回答装没装）。
        let mut container = Node::new_alloc();
        container.set_name(&StringName::from("GraphwarModuleContainer"));
        for entry in MODULES {
            let mut slot = Node::new_alloc();
            slot.set_name(&StringName::from(entry.name));
            container.add_child(&slot.upcast::<Node>());
        }
        self.base_mut().add_child(&container.upcast::<Node>());

        self.built = true;
        self.child_slot_count()
    }

    /// 供下游 Rust 节点/控制器借用的贴图加载器共享句柄（原版 `+0x16a0`）。
    pub fn texture_loader(&self) -> Rc<RefCell<GodotTextureLoader>> {
        self.texture_loader.clone()
    }

    /// 供下游 Rust 节点/控制器借用的玩家档案共享句柄（原版 `+0x16a8`）。
    pub fn player_config(&self) -> Rc<RefCell<GraphwarPlayerConfig>> {
        self.player_config.clone()
    }

    /// 同步 Master 总线静音状态与（若存在）`MuteButton` 图标。
    fn apply_mute_state(&self, muted: bool) {
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_muted(muted);
        } else {
            let self_node = self.to_gd().upcast::<Node>();
            apply_mute_to_tree(&self_node, &self.texture_loader, muted);
        }
    }

    /// 供下游 Rust 节点/控制器借用的对局界面控制器共享句柄。
    pub fn play_screen_control(&self) -> Option<Rc<RefCell<GodotPlayScreenHost>>> {
        self.play_screen_control.clone()
    }

    /// 供下游 Rust 节点/控制器借用的音频控制器共享句柄。
    pub fn audio_control(&self) -> Option<Rc<RefCell<GodotAudioControl>>> {
        self.audio_control.clone()
    }

    /// 真场景模式下挂载 `GodotPlayScreenHost`、活体 `GraphwarPlane`（及其 5 个绘制器）与 `GraphwarFunctionInput`。
    fn mount_play_screen_control_if_present(&mut self) {
        if self.play_screen_control.is_some() || self.wiring.is_some() {
            return;
        }
        let Some(play_screen) = self.screens.get(Screen::PlayScreen.name()).cloned() else {
            return;
        };
        if let Some(mut plane) = GraphwarNodes::get_node_by_name_rec::<crate::graphwar_plane::GraphwarPlane>(
            play_screen.clone().upcast::<Node>(),
            "GraphwarPlane",
        ) {
            plane.bind_mut().mount_live_drawers();
            self.play_plane = Some(plane);
        }
        if let Some(mut func_input) =
            GraphwarNodes::get_node_by_name_rec::<crate::graphwar_function_input::GraphwarFunctionInput>(
                play_screen.clone().upcast::<Node>(),
                "GraphwarFunctionInput",
            )
        {
            let loader = self.texture_loader.borrow();
            let normal_tex = loader.get_function_mode_texture(0);
            let diffeq_tex = loader.get_function_mode_texture(1);
            drop(loader);
            let fire_tx = self.func_fire_tx.clone();
            {
                let mut input_bind = func_input.bind_mut();
                input_bind.set_fx_textures(normal_tex, diffeq_tex);
                input_bind.set_fire_callback(Box::new(move |text: &str| {
                    let _ = fire_tx.send(text.to_owned());
                }));
                input_bind.on_size_changed();
            }
            self.play_func_input = Some(func_input);
        }
        let end_game_pop_up = self.screens.get(Screen::EndGamePopUp.name()).cloned();
        let textures = PlayScreenButtonTextures::from_texture_loader(&self.texture_loader.borrow());
        if let Some(host) =
            GodotPlayScreenHost::bind_from_play_screen(play_screen, end_game_pop_up, textures)
        {
            self.play_screen_control = Some(Rc::new(RefCell::new(host)));
        }
    }

    /// 真场景模式下挂载 `GodotAudioControl`（加载 5 静态音量槽 + `humm.wav`，绑定 `MuteButton`
    /// 并应用 `user://player.config` 中的初始静音状态）。
    fn mount_audio_control_if_present(&mut self) {
        if self.audio_control.is_some() || self.wiring.is_some() {
            return;
        }
        if !self.screens.contains_key(Screen::PlayScreen.name()) {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        let mut audio = GodotAudioControl::new(self_node.clone(), None);
        if let Some(mute_btn) =
            GraphwarNodes::get_node_by_name_rec::<Button>(self_node, MUTE_BUTTON_NODE)
        {
            let loader = self.texture_loader.borrow();
            audio.attach_mute_button(
                mute_btn,
                loader.get_mute_button_texture(false),
                loader.get_mute_button_texture(true),
            );
        }
        let initial_muted = self.player_config.borrow().muted;
        audio.set_muted(initial_muted);
        self.audio_control = Some(Rc::new(RefCell::new(audio)));
    }

    /// 推动一次 `GodotAudioControl::process`（播放到期音效、维护活跃 `humm` 通道并释放已完成节点）。
    fn pump_audio_frame(&mut self) {
        let Some(audio) = &self.audio_control else {
            return;
        };
        let mut combined = self.audio_active_functions.clone();
        combined.extend(self.manual_audio_functions.iter().cloned());
        audio.borrow_mut().process(
            true,
            self.audio_tick,
            self.audio_tick as f32,
            self.audio_tick_override_nanos,
            &combined,
        );
    }

    /// 查找全局 `/root/App` 过渡桥节点（仅客户端运行期存在，独立单测场景下为 `None`）。
    fn app_node(&self) -> Option<Gd<Node>> {
        let self_node = self.to_gd().upcast::<Node>();
        if !self_node.is_inside_tree() {
            return None;
        }
        let root = self_node.get_tree().get_root()?;
        root.get_node_or_null("App")
    }

    /// 真场景模式下挂载 `ButtonManager`：递归收集所有子孙 `GraphwarButton` 并压入原生回调闭包。
    /// 按原版启动顺序在 `PlayerScreenControl::load_items` 之前执行。
    fn mount_button_manager_if_present(&mut self) {
        if self.button_manager.is_some() || self.wiring.is_some() {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        let tx = self.button_tx.clone();
        let manager = ButtonManager::new::<crate::graphwar_button::GraphwarButton, _>(
            self_node,
            |button| {
                let tx_clone = tx.clone();
                button.bind_mut().push_subscriber(Box::new(move |cmd: &str| {
                    if !cmd.is_empty() {
                        let _ = tx_clone.send(cmd.to_owned());
                    }
                }));
            },
        );
        if manager.wired_button_count() > 0 {
            self.button_manager = Some(manager);
        }
    }

    /// 真场景模式下挂载 `LiveCampaignControl` 并立即执行 `load_current_level`（刷新 `level_0..=20` 可见性）。
    fn mount_campaign_control_if_present(&mut self) {
        if self.campaign_control.is_some() {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        if GraphwarNodes::get_node_by_name_rec::<CanvasItem>(self_node.clone(), "level_0").is_none()
        {
            return;
        }
        let ctrl = Rc::new(RefCell::new(LiveCampaignControl::new_live(self_node)));
        ctrl.borrow_mut().load_current_level_from_disk();
        self.campaign_control = Some(ctrl);
    }

    /// 真场景模式下将主菜单 `VersionLabel` 设置为工程版本号（缺省回退 `"2.0.60"`）。
    fn apply_version_label_if_present(&self) {
        let self_node = self.to_gd().upcast::<Node>();
        let Some(mut label) =
            GraphwarNodes::get_node_by_name_rec::<Label>(self_node, "VersionLabel")
        else {
            return;
        };
        let setting = ProjectSettings::singleton()
            .get_setting_ex("application/config/version")
            .default_value(&"2.0.60".to_variant())
            .done();
        let text = setting.to_string();
        let version = if text.is_empty() { "2.0.60" } else { &text };
        label.set_text(&GString::from(version));
    }

    /// 真场景模式下挂载 `LiveLobbyControl` 并向 `GraphwarLanVBox` 注入实时 `GraphwarBackend` 绑定。
    fn mount_lobby_control_if_present(&mut self) {
        if self.lobby_control.is_some() || self.wiring.is_some() {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        let Some(ctrl) = LiveLobbyControl::mount(&self_node) else {
            return;
        };
        let binding = LiveLanVBoxBinding {
            backend: Rc::clone(&self.backend),
            texture_loader: Rc::clone(&self.texture_loader),
            connect_tx: self.lan_connect_tx.clone(),
        };
        ctrl.borrow().lan_vbox().bind_mut().bind_live_backend(binding);
        self.lobby_control = Some(ctrl);
        if !self.backend.borrow().is_live_lan_running() {
            let _ = self
                .backend
                .borrow_mut()
                .start_lan_broadcaster_live(self.lan_listen_port);
        }
    }

    /// 真场景模式下挂载 `LiveReplayScreenControl`（主线程每帧加载 1 份回放条目）。
    fn mount_replay_screen_if_present(&mut self) {
        if self.replay_screen_control.is_some() || self.wiring.is_some() {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        let Some((ctrl, events_rx, path_rx)) =
            LiveReplayScreenControl::mount(&self_node, Rc::clone(&self.texture_loader))
        else {
            return;
        };
        self.replay_screen_control = Some(ctrl);
        self.replay_events_rx = Some(events_rx);
        self.replay_path_rx = Some(path_rx);
    }

    /// 真场景模式下挂载 `LiveSetupControl`（`game_setup.tscn` + `chat_pop_up.tscn` + `ChatButtonPlay`）。
    fn mount_setup_control_if_present(&mut self) {
        if self.setup_control.is_some() || self.wiring.is_some() {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        if let Some(ctrl) = LiveSetupControl::mount(
            &self_node,
            Rc::clone(&self.texture_loader),
            Rc::clone(&self.player_config),
        ) {
            self.setup_control = Some(ctrl);
        }
    }

    /// 将单个房间快照转换为 GDScript 侧可读字典（供 `GwNet` 适配层与自检查询）。
    fn room_snapshot_to_dict(
        sender_addr: std::net::SocketAddr,
        snap: &RoomSnapshot,
    ) -> VarDictionary {
        let mut d = VarDictionary::new();
        d.set("room_name", &GString::from(snap.room_name.as_str()));
        d.set("game_state", &GString::from("Setup"));
        d.set("current_player_count", i64::from(snap.current_player_count));
        d.set("players", i64::from(snap.current_player_count));
        let addr_str = snap
            .address
            .map(|a| a.to_string())
            .unwrap_or_else(|| sender_addr.to_string());
        d.set("address", &GString::from(addr_str.as_str()));
        d.set(
            "sender_address",
            &GString::from(sender_addr.to_string().as_str()),
        );
        d.set("axis_mode", &GString::from(snap.axis_mode.as_str()));
        d.set("function_mode", &GString::from(snap.function_mode.as_str()));
        d.set("turn_mode", &GString::from(snap.turn_mode.as_str()));
        d.set("time_mode", &GString::from(snap.time_mode.as_str()));
        d.set("locked", snap.locked);
        d
    }

    /// 经由原版 39 + 2 命令总线派发一条命令，立即落地全部原生 Rust 节点与状态更新，
    /// 并收集待交由 `/root/App._apply_root_actions` 的过渡桥动作数组。
    fn dispatch_command_collecting_actions(
        &mut self,
        cmd: &str,
        from_button_channel: bool,
    ) -> VarArray {
        self.ensure_scene_graph();
        if cmd.is_empty() {
            return VarArray::new();
        }
        let is_leader_local = self
            .live_client
            .as_ref()
            .map(|c| c.is_leader_local())
            .or_else(|| self.setup_control.as_ref().map(|s| s.borrow().is_leader_local()))
            .unwrap_or(true);

        let self_node = self.to_gd().upcast::<Node>();
        let ads_slot = self.ads_slot;
        let lan_listen_port = self.lan_listen_port;
        let broker_addr = self.broker_addr;
        let has_live_client = self.live_client.is_some();
        let live_replay_paused = self
            .live_client
            .as_ref()
            .is_some_and(|c| c.is_paused());
        let (matched_tag, actions, runtime_ops) = {
            let mut host = LiveCommandBusHost {
                self_node,
                screens: &mut self.screens,
                screen_order: &self.screen_order,
                ads_slot,
                deferred_log: &mut self.deferred_log,
                visibility_writes: &mut self.visibility_writes,
                last_queried: &mut self.last_queried,
                texture_loader: &self.texture_loader,
                player_config: &self.player_config,
                backend: &self.backend,
                lobby_control: self.lobby_control.as_ref(),
                replay_screen_control: self.replay_screen_control.as_ref(),
                setup_control: self.setup_control.as_ref(),
                play_screen_control: self.play_screen_control.as_ref(),
                audio_control: self.audio_control.as_ref(),
                lan_listen_port,
                broker_addr,
                from_button_channel,
                has_live_client,
                live_replay_paused,
                logger: &mut self.logger,
                is_leader_local,
                actions: Vec::new(),
                runtime_ops: Vec::new(),
            };
            let matched = dispatch_button_pressed(&mut self.control_state, &mut host, cmd);
            (button_command_tag(matched), host.actions, host.runtime_ops)
        };
        self.last_command = GString::from(matched_tag);
        self.apply_runtime_ops(runtime_ops);

        let mut out = VarArray::new();
        for action in actions {
            out.push(&action.to_variant_dict());
        }
        out
    }

    fn current_local_profile(&self) -> LocalPlayerProfile {
        let cfg = self.player_config.borrow();
        LocalPlayerProfile {
            name: cfg.name.clone(),
            skin: cfg.skin.clone(),
            face: cfg.face.clone(),
            hat: cfg.hat.clone(),
        }
    }

    fn show_screen_internal(&mut self, screen: Screen) {
        let entry_names: Vec<String> = self.screen_order.clone();
        let entries: Vec<&str> = entry_names.iter().map(String::as_str).collect();
        let ads_slot = self.ads_slot;
        let mut writes = 0i64;
        let mut deferred = std::mem::take(&mut self.deferred_log);
        {
            let mut host = NodeScreenHost {
                screens: &mut self.screens,
                deferred: &mut deferred,
                writes: &mut writes,
            };
            apply_show_screen(&mut host, &entries, screen.name(), ads_slot);
        }
        self.deferred_log = deferred;
        self.visibility_writes += writes;
        self.last_queried = GString::from(screen.name());
        if let Some(mut app) = self.app_node() {
            if app.has_method("_on_root_screen_changed") {
                app.call_deferred(
                    "_on_root_screen_changed",
                    &[GString::from(screen.name()).to_variant(), false.to_variant()],
                );
            }
        }
    }

    fn show_pop_up_internal(&mut self, popup: Screen) {
        let mut writes = 0i64;
        {
            let mut host = NodePopUpHost {
                screens: &mut self.screens,
                writes: &mut writes,
            };
            let _ = apply_show_pop_up(&mut host, popup.name());
        }
        self.visibility_writes += writes;
        if let Some(mut app) = self.app_node() {
            if app.has_method("_on_root_screen_changed") {
                app.call_deferred(
                    "_on_root_screen_changed",
                    &[GString::from(popup.name()).to_variant(), true.to_variant()],
                );
            }
        }
    }

    fn set_disconnected_label_text(&mut self, reason: &str) {
        self.last_disconnect_reason = reason.to_owned();
        if let Some(popup) = self.screens.get(Screen::DisconnectedPopUp.name()).cloned() {
            if let Some(mut label) =
                GraphwarNodes::get_node_by_name_rec::<Label>(popup.upcast::<Node>(), "DisconnectedLabel")
            {
                label.set_text(&GString::from(reason));
            }
        }
    }

    fn clear_live_play_visuals(&mut self) {
        if let Some(plane) = &mut self.play_plane {
            let entity_drawer = plane.bind().entity_drawer();
            let obstacle_drawer = plane.bind().obstacle_drawer();
            plane.bind_mut().clear_live_state();
            if let Some(mut ed) = entity_drawer {
                for &eid in &self.synced_entities {
                    ed.call("clear_ring", &[i64::from(eid).to_variant()]);
                    ed.call("remove_entity", &[i64::from(eid).to_variant()]);
                }
            }
            if let Some(mut obs) = obstacle_drawer {
                obs.call("clear_obstacles", &[]);
            }
        }
        self.synced_entities.clear();
        self.synced_looks.clear();
        self.synced_functions.clear();
        self.live_ring_bases.clear();
        self.deferred_effects.clear();
        self.last_effect_tick = 0;
        self.last_synced_function_events = 0;
        self.last_sent_func_text.clear();
        self.last_local_turn_key = None;
        self.last_func_input_turn = None;
        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().reset_for_match();
        }
        if let Some(input) = &mut self.play_func_input {
            input.bind_mut().set_text_and_sync(GString::new(), false);
            input
                .bind_mut()
                .sync_offset_label_for_expr(GString::new(), 0.0, 0.0, 0, 0, false);
        }
    }

    fn stop_live_session(&mut self) {
        if let Some(mut client) = self.live_client.take() {
            client.disconnect();
        }
        if let Some(mut srv) = self.embedded_server.take() {
            let _ = srv.stop();
        }
        self.live_server_port = 0;
        {
            let mut backend = self.backend.borrow_mut();
            let _ = backend.stop_client();
            let _ = backend.stop_server();
            let _ = backend.clear_live_lan_room_info();
        }
        if let Some(setup) = &self.setup_control {
            setup.borrow_mut().stop_session();
        }
        self.audio_active_functions.clear();
        self.manual_audio_functions.clear();
        self.audio_tick_override_nanos = 0;
        if let Some(audio) = &self.audio_control {
            let mut a = audio.borrow_mut();
            a.stop_all();
            a.set_hidden_muted(false);
        }
        if let Some(plane) = &mut self.play_plane {
            plane.set("game_client_present", &false.to_variant());
        }
        if let Some(mut app) = self.app_node() {
            app.set("online", &false.to_variant());
        }
        self.clear_live_play_visuals();
        self.control_state.previous_game_state = None;
    }

    fn build_campaign_seed(&mut self, level_idx: usize) -> [u8; 32] {
        let clamped = (level_idx as u64).min((CAMPAIGN_LEVEL_COUNT as u64).saturating_sub(1));
        let base = 0x9e37_79b9u64.wrapping_mul(clamped + 1) & 0xffff_ffff;
        let deterministic = godot::classes::Os::singleton()
            .get_cmdline_user_args()
            .as_slice()
            .iter()
            .any(|a| {
                let s = a.to_string();
                s == "--selftest" || s == "--dump-tree" || s.starts_with("--shots=")
            });
        let mixed = if deterministic {
            base
        } else {
            self.campaign_seed_counter = self.campaign_seed_counter.wrapping_add(1);
            let now_ns = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_nanos() as u64)
                .unwrap_or(0);
            base ^ now_ns.rotate_left(13) ^ self.campaign_seed_counter.wrapping_mul(0x9e37_79b9_7f4a_7c15)
        };
        let mut seed = [0u8; 32];
        for chunk in seed.chunks_exact_mut(8) {
            chunk.copy_from_slice(&mixed.to_le_bytes());
        }
        seed
    }

    fn start_live_campaign_level(&mut self, level_key: &str) -> bool {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        self.mount_audio_control_if_present();
        self.mount_setup_control_if_present();
        self.mount_campaign_control_if_present();

        let Some(level_idx) = GraphwarCampaignControl::get_level_as_int(level_key) else {
            return false;
        };
        self.stop_live_session();
        self.control_state.app_mode = AppMode::Campaign;
        self.control_state.selected_level = Some(level_key.to_owned());

        let cfg = ServerThreadConfig {
            bind_addr: "127.0.0.1:0".to_owned(),
            fallback_ipv4: true,
            room_name: format!("Level {level_idx}"),
            seed: self.build_campaign_seed(level_idx as usize),
            virtual_clock: false,
            max_sleep_ms: 1,
            ..ServerThreadConfig::default()
        };
        let mut srv = GraphwarGameServer::spawn_embedded(None, cfg);
        let Ok(port) = srv.get_server_port() else {
            let _ = srv.stop();
            return false;
        };
        let _ = srv.setup_level(level_key);
        let addr = std::net::SocketAddr::new(
            std::net::IpAddr::V4(std::net::Ipv4Addr::LOCALHOST),
            port,
        );
        let profile = self.current_local_profile();
        let rank = LiveCampaignControl::get_current_level_from_disk();
        let client = LiveGameClient::connect_network(
            LiveClientMode::Campaign {
                level_key: level_key.to_owned(),
            },
            addr,
            profile,
            false,
            rank,
        );

        {
            let mut backend = self.backend.borrow_mut();
            let _ = backend.start_server(0, 0);
            let _ = backend.connect_local_server(Some(port));
            let _ = backend.clear_live_lan_room_info();
        }
        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().set_replay_buttons(false);
        }
        if let Some(setup) = &self.setup_control {
            setup.borrow_mut().enable_play_chat_button(false);
        }

        self.embedded_server = Some(srv);
        self.live_server_port = port;
        self.live_client = Some(client);
        self.control_state.previous_game_state = Some(GraphwarGameState::WaitingForFunctions);
        if let Some(plane) = &mut self.play_plane {
            plane.set("game_client_present", &true.to_variant());
        }
        self.settle_local_loopback(|c| {
            c.game_state() == GameState::WaitingForFunctions && !c.entities_snapshot().is_empty()
        });
        self.show_screen_internal(Screen::PlayScreen);
        self.sync_live_client_to_scene();
        true
    }

    fn settle_local_loopback<F>(&mut self, ready: F)
    where
        F: Fn(&LiveGameClient) -> bool,
    {
        if self.embedded_server.is_none() {
            return;
        }
        let deadline = std::time::Instant::now() + std::time::Duration::from_millis(250);
        while std::time::Instant::now() < deadline {
            let done = match self.live_client.as_mut() {
                Some(c) => {
                    let _ = c.process();
                    ready(c)
                }
                None => true,
            };
            if done {
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(1));
        }
    }

    fn sync_setup_control_now(&mut self) {
        let Some(setup_ctrl) = &self.setup_control else {
            return;
        };
        if let Some(client) = self.live_client.as_mut() {
            client.setup_state_dirty = false;
            setup_ctrl.borrow_mut().sync_from_live_client(
                client,
                self.embedded_server.is_some(),
                self.live_server_port,
            );
        }
        let _ = setup_ctrl.borrow_mut().process();
        let port = if self.live_server_port > 0 {
            self.live_server_port
        } else {
            DEFAULT_LOCAL_SERVER_PORT
        };
        {
            let mut backend = self.backend.borrow_mut();
            if backend.is_live_lan_running() {
                if let Some(info) = setup_ctrl.borrow().to_broadcast(port) {
                    let _ = backend.set_live_lan_room_info(info, port);
                }
            }
        }
        let snapshot = setup_ctrl.borrow().snapshot_dict();
        if let Some(mut app) = self.app_node() {
            if app.has_method("_sync_setup_state_from_root") {
                app.call("_sync_setup_state_from_root", &[snapshot.to_variant()]);
            }
        }
    }

    fn start_live_host_session(&mut self) -> bool {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        self.mount_audio_control_if_present();
        self.mount_setup_control_if_present();

        self.stop_live_session();
        self.control_state.app_mode = AppMode::Multiplayer;
        self.control_state.selected_level = None;

        let cfg = ServerThreadConfig {
            bind_addr: crate::graphwar_game_server::SERVER_DEFAULT_BIND_ADDR.to_owned(),
            fallback_ipv4: true,
            room_name: "Graphwar Game".to_owned(),
            virtual_clock: false,
            max_sleep_ms: 1,
            ..ServerThreadConfig::default()
        };
        let mut srv = GraphwarGameServer::spawn_embedded(None, cfg);
        let Ok(addr) = srv.local_connect_addr() else {
            let _ = srv.stop();
            return false;
        };
        let port = addr.port();
        let profile = self.current_local_profile();
        let rank = LiveCampaignControl::get_current_level_from_disk();
        let client = LiveGameClient::connect_network(
            LiveClientMode::MultiplayerHost,
            addr,
            profile,
            true,
            rank,
        );

        {
            let mut backend = self.backend.borrow_mut();
            let _ = backend.start_server(0, 0);
            let _ = backend.connect_local_server(Some(port));
        }
        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().set_replay_buttons(false);
        }
        if let Some(setup) = &self.setup_control {
            let mut s = setup.borrow_mut();
            s.set_live_network_bound(true);
            s.enable_play_chat_button(true);
        }

        self.embedded_server = Some(srv);
        self.live_server_port = port;
        self.live_client = Some(client);
        self.control_state.previous_game_state = Some(GraphwarGameState::Setup);
        self.settle_local_loopback(|c| {
            c.game_state() == GameState::Setup
                && !c.local_player_ids().is_empty()
                && !c.rank_map().is_empty()
        });
        self.sync_setup_control_now();
        self.show_screen_internal(Screen::GameSetup);
        true
    }

    fn start_live_remote_session(
        &mut self,
        addr: std::net::SocketAddr,
        request_player: bool,
    ) -> bool {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        self.mount_audio_control_if_present();
        self.mount_setup_control_if_present();

        self.stop_live_session();
        self.control_state.app_mode = AppMode::Multiplayer;
        self.control_state.selected_level = None;

        let profile = self.current_local_profile();
        let rank = LiveCampaignControl::get_current_level_from_disk();
        let client = LiveGameClient::connect_network(
            LiveClientMode::MultiplayerJoin,
            addr,
            profile,
            request_player,
            rank,
        );

        {
            let mut backend = self.backend.borrow_mut();
            let _ = backend.connect_remote_server(&addr);
            let _ = backend.clear_live_lan_room_info();
        }
        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().set_replay_buttons(false);
        }
        if let Some(setup) = &self.setup_control {
            let mut s = setup.borrow_mut();
            s.set_live_network_bound(true);
            s.enable_play_chat_button(true);
        }

        self.live_client = Some(client);
        self.control_state.previous_game_state = Some(GraphwarGameState::Connecting);
        if let Some(join_popup) = self.screens.get_mut(Screen::JoinIpPopUp.name()) {
            join_popup.set_visible(false);
        }
        if let Some(disc_popup) = self.screens.get_mut(Screen::DisconnectedPopUp.name()) {
            disc_popup.set_visible(false);
        }
        self.show_pop_up_internal(Screen::ConnectingPopUp);
        true
    }

    fn start_live_replay_events(&mut self, events: LoadedGame, path: Option<String>) -> bool {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        self.mount_audio_control_if_present();
        self.mount_setup_control_if_present();

        if events.is_empty() {
            return false;
        }
        self.stop_live_session();
        self.control_state.app_mode = AppMode::Replay;
        self.control_state.selected_level = None;
        if let Some(p) = &path {
            self.last_selected_replay_path = p.clone();
        }

        let replay_events: Vec<ReplayEvent> = events
            .into_iter()
            .map(|ev| {
                let trimmed = ev.event.body.trim();
                let inner = trimmed
                    .strip_prefix('{')
                    .and_then(|s| s.strip_suffix('}'))
                    .unwrap_or(trimmed);
                ReplayEvent {
                    tick: i64::from(ev.tick),
                    kind: ev.event.name,
                    body: inner.to_owned(),
                }
            })
            .collect();
        let profile = self.current_local_profile();
        let client = LiveGameClient::from_replay(replay_events, path, profile);
        {
            let mut backend = self.backend.borrow_mut();
            let _ = backend.start_client_to_replay(GraphwarReplayPlayer::from_events(Vec::new()));
            let _ = backend.clear_live_lan_room_info();
        }
        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().set_replay_buttons(true);
        }
        if let Some(setup) = &self.setup_control {
            setup.borrow_mut().enable_play_chat_button(false);
        }
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_hidden_muted(client.is_paused());
        }

        let cur_state = GraphwarGameState::from_u8(client.game_state_byte());
        self.live_client = Some(client);
        self.control_state.previous_game_state = cur_state;
        if let Some(plane) = &mut self.play_plane {
            plane.set("game_client_present", &true.to_variant());
        }
        self.show_screen_internal(Screen::PlayScreen);
        self.sync_live_client_to_scene();
        true
    }

    fn start_live_replay_path(&mut self, path: &str) -> bool {
        let global = ProjectSettings::singleton()
            .globalize_path(&GString::from(path))
            .to_string();
        let Ok(bytes) = std::fs::read(&global).or_else(|_| std::fs::read(path)) else {
            return false;
        };
        let Ok(events) = load_game_at(&global, &bytes) else {
            return false;
        };
        self.start_live_replay_events(events, Some(path.to_owned()))
    }

    fn apply_runtime_ops(&mut self, ops: Vec<RootRuntimeOp>) {
        let mut wants_start_server = false;
        let mut wants_connect_local = false;
        let mut setup_level_key: Option<String> = None;

        for op in ops {
            match op {
                RootRuntimeOp::StartServer => {
                    wants_start_server = true;
                }
                RootRuntimeOp::ConnectLocalServer => {
                    wants_connect_local = true;
                }
                RootRuntimeOp::SetupLevel(key) => {
                    setup_level_key = Some(key);
                }
                RootRuntimeOp::ConnectRemote(addr) => {
                    let _ = self.start_live_remote_session(addr, true);
                }
                RootRuntimeOp::StopSession => {
                    self.stop_live_session();
                }
                RootRuntimeOp::AddBot(strength) => {
                    let prev_players = self
                        .live_client
                        .as_ref()
                        .map(|c| c.players_snapshot().len())
                        .unwrap_or(0);
                    let sent = self
                        .live_client
                        .as_mut()
                        .is_some_and(|c| c.send_add_bot(strength));
                    if sent && self.embedded_server.is_some() {
                        self.settle_local_loopback(|c| c.players_snapshot().len() > prev_players);
                        self.sync_setup_control_now();
                    }
                }
                RootRuntimeOp::ReplayNextCheckpoint => {
                    if let Some(client) = self.live_client.as_mut() {
                        client.replay_next_checkpoint();
                    }
                    self.sync_live_client_to_scene();
                }
                RootRuntimeOp::ReplayPrevCheckpoint => {
                    self.clear_live_play_visuals();
                    if let Some(client) = self.live_client.as_mut() {
                        client.replay_prev_checkpoint();
                    }
                    self.sync_live_client_to_scene();
                }
                RootRuntimeOp::ReplayTogglePause => {
                    let paused = self
                        .live_client
                        .as_mut()
                        .map(|c| c.replay_toggle_pause())
                        .unwrap_or(false);
                    if let Some(audio) = &self.audio_control {
                        audio.borrow_mut().set_hidden_muted(paused);
                    }
                    self.sync_live_client_to_scene();
                }
                RootRuntimeOp::EnableReplayButtons(enabled) => {
                    if let Some(psc) = &self.play_screen_control {
                        psc.borrow_mut().set_replay_buttons(enabled);
                    }
                }
                RootRuntimeOp::PlaneClearState => {
                    self.clear_live_play_visuals();
                }
                RootRuntimeOp::PlayScreenClearState => {
                    if let Some(psc) = &self.play_screen_control {
                        psc.borrow_mut().reset_for_match();
                    }
                }
                RootRuntimeOp::PlaneQueueRedraw => {
                    if let Some(plane) = &mut self.play_plane {
                        plane.queue_redraw();
                    }
                }
                RootRuntimeOp::PlaneUpdateEntities => {
                    self.sync_live_client_to_scene();
                }
                RootRuntimeOp::SetHiddenMuted(hidden) => {
                    if let Some(audio) = &self.audio_control {
                        audio.borrow_mut().set_hidden_muted(hidden);
                    }
                }
                RootRuntimeOp::CheckSaveLevel => {
                    self.check_and_save_live_campaign_level();
                }
                RootRuntimeOp::StartGame => {
                    let can_start_local = self.embedded_server.is_some()
                        && self.live_client.as_ref().is_some_and(|c| {
                            let players = c.players_snapshot();
                            let has_t1 = players.iter().any(|p| p.team == 0);
                            let has_t2 = players.iter().any(|p| p.team == 1);
                            has_t1 && has_t2
                        });
                    let sent = self
                        .live_client
                        .as_mut()
                        .is_some_and(|c| c.send_start_game());
                    if sent && can_start_local {
                        self.settle_local_loopback(|c| {
                            c.game_state() == GameState::WaitingForFunctions
                                && !c.entities_snapshot().is_empty()
                        });
                    }
                }
                RootRuntimeOp::FireFunction => {
                    let expr = self
                        .play_func_input
                        .as_ref()
                        .map(|i| i.get_text().to_string())
                        .unwrap_or_default();
                    if let Some(client) = self.live_client.as_mut() {
                        let _ = client.send_function_fire(&expr);
                    }
                }
                RootRuntimeOp::KeypadKey(key) => {
                    if let Some(input) = &mut self.play_func_input {
                        let _ = input.bind_mut().apply_button_command(GString::from(key.as_str()));
                    }
                }
            }
        }

        if let Some(level_key) = setup_level_key {
            let _ = self.start_live_campaign_level(&level_key);
        } else if wants_start_server && wants_connect_local {
            let _ = self.start_live_host_session();
        }
    }

    fn build_live_broadcast(&self, port: u16) -> Option<Broadcast> {
        if let Some(client) = &self.live_client {
            if self.embedded_server.is_some() && client.game_state() == GameState::Setup {
                let name = client.room_name();
                return Some(Broadcast {
                    room_name: if name.is_empty() {
                        "Graphwar Game".to_owned()
                    } else {
                        name
                    },
                    game_state: GameState::Setup,
                    current_player_count: client.players_snapshot().len() as u32,
                    address: local_broadcast_address(port),
                    axis_mode: client.axis_mode(),
                    function_mode: client.function_mode(),
                    turn_mode: client.turn_mode(),
                    time_mode: client.time_mode(),
                    locked: client.is_locked(),
                });
            }
        }
        self.setup_control
            .as_ref()
            .and_then(|s| s.borrow().to_broadcast(port))
    }

    fn check_and_save_live_campaign_level(&mut self) {
        if self.control_state.app_mode != AppMode::Campaign {
            return;
        }
        let Some(level_key) = self.control_state.selected_level.clone() else {
            return;
        };
        let Some(client) = &self.live_client else {
            return;
        };
        let winner = client.winner_byte();
        let state_byte = client.game_state_byte();
        let inputs = SaveLevelInputs {
            level_key_word: 0,
            game_state: state_byte,
            play_control_gate: true,
            module_flag: Some(winner != 0),
            campaign_control: self.campaign_control.is_some(),
        };
        if Self::check_save_level(&inputs) == SaveLevelDecision::SaveCurrentLevel {
            if let Some(ctrl) = &self.campaign_control {
                ctrl.borrow_mut().save_current_level_to_disk(&level_key);
            }
        }
    }

    fn populate_live_endgame_popup(&mut self) {
        let Some(client) = &self.live_client else {
            return;
        };
        let Some(psc) = &self.play_screen_control else {
            return;
        };
        if psc.borrow().end_game_pop_up.is_none() {
            if let Some(popup) = self.screens.get(Screen::EndGamePopUp.name()).cloned() {
                psc.borrow_mut().set_end_game_pop_up(popup);
            }
        }

        let winner_byte = client.winner_byte();
        let overview = client.team_overview();
        let player_snaps = client.players_snapshot();
        let entity_snaps = client.entities_snapshot();

        let mut players = Vec::with_capacity(player_snaps.len());
        let mut positions = Vec::with_capacity(entity_snaps.len());
        let mut teams: HashMap<u32, u8> = HashMap::new();
        let mut looks: HashMap<u32, (String, String, String)> = HashMap::new();

        for p in &player_snaps {
            players.push(p.player_id);
            teams.insert(p.player_id, p.team);
            looks.insert(
                p.player_id,
                (p.skin.clone(), p.face.clone(), p.hat.clone()),
            );
        }
        for e in &entity_snaps {
            positions.push(e.entity_id);
            teams.insert(e.entity_id, e.team);
            looks
                .entry(e.entity_id)
                .or_insert_with(|| (e.skin.clone(), e.face.clone(), e.hat.clone()));
            if let Some(owner) = e.owner_player_id {
                looks
                    .entry(owner)
                    .or_insert_with(|| (e.skin.clone(), e.face.clone(), e.hat.clone()));
            }
        }

        let loader = self.texture_loader.borrow();
        let _ = psc.borrow().update_end_game_pop_up(
            overview,
            winner_byte,
            players,
            positions,
            teams,
            |kind, entity_id| {
                let (skin, face, hat) = looks.get(&entity_id)?;
                match kind {
                    VictoryTextureKind::Skin => {
                        let short = Self::strip_asset_prefix(skin, "skins/")?;
                        loader.get_skin_texture(short)
                    }
                    VictoryTextureKind::Face => {
                        let short = Self::strip_asset_prefix(face, "faces/")?;
                        loader.get_face_texture(short)
                    }
                    VictoryTextureKind::Hat => {
                        let short = Self::strip_asset_prefix(hat, "hats/")?;
                        loader.get_hat_texture(short)
                    }
                }
            },
        );
        let human_won = match winner_byte {
            0 => overview.has_local_team1 && !overview.has_local_team2,
            1 => overview.has_local_team2 && !overview.has_local_team1,
            _ => false,
        };
        let winner_team = if winner_byte <= 1 {
            i64::from(winner_byte)
        } else {
            -1
        };
        if let Some(mut app) = self.app_node() {
            if app.has_method("_on_root_match_ended") {
                app.call_deferred(
                    "_on_root_match_ended",
                    &[
                        human_won.to_variant(),
                        winner_team.to_variant(),
                        i64::from(winner_byte).to_variant(),
                    ],
                );
            }
        }
    }

    fn dispatch_setup_outbound_c2s(&mut self) {
        let Some(setup_ctrl) = &self.setup_control else {
            return;
        };
        let outbound = setup_ctrl.borrow_mut().drain_outbound_c2s();
        if outbound.is_empty() {
            return;
        }
        let prev_rx = self
            .live_client
            .as_ref()
            .map(|c| c.frames_received)
            .unwrap_or(0);
        let Some(client) = self.live_client.as_mut() else {
            return;
        };
        let mut sent_any = false;
        for req in outbound {
            let ok = match req {
                SetupOutboundC2S::CycleMode(SetupModeButton::Axis) => client.send_axis_mode_change(),
                SetupOutboundC2S::CycleMode(SetupModeButton::Function) => {
                    client.send_function_mode_change()
                }
                SetupOutboundC2S::CycleMode(SetupModeButton::Turn) => client.send_turn_mode_change(),
                SetupOutboundC2S::CycleMode(SetupModeButton::Time) => client.send_time_mode_change(),
                SetupOutboundC2S::ToggleLock(lock) => client.send_lock(lock),
                SetupOutboundC2S::EntryButton { player_id, kind } => match kind {
                    EntryButtonKind::ChangeTeam => client.send_change_team(player_id),
                    EntryButtonKind::RemovePlayer => client.send_remove_player(player_id),
                    EntryButtonKind::AddSoldier => client.send_add_soldier(player_id),
                    EntryButtonKind::RemoveSoldier => client.send_remove_soldier(player_id),
                },
                SetupOutboundC2S::SetRoomName(name) => client.send_game_name(&name),
                SetupOutboundC2S::SendChat(msg) => client.send_chat(&msg),
            };
            sent_any |= ok;
        }
        if sent_any && self.embedded_server.is_some() {
            self.settle_local_loopback(|c| c.frames_received > prev_rx);
            self.sync_setup_control_now();
        }
    }

    fn sync_live_client_to_scene(&mut self) {
        if self.live_client.is_none() {
            return;
        }
        let show_names = self
            .play_screen_control
            .as_ref()
            .map(|p| p.borrow().show_names())
            .unwrap_or(true);

        let (
            now_tick,
            ftick,
            tick_override,
            is_replay,
            game_state,
            game_state_byte,
            axis_mode,
            func_mode,
            mirror_x,
            end_of_turn_tick,
            turn_limit,
            turn_count,
            fn_events,
            last_fired_expr,
            local_turn,
            display_soldier,
            func_input_turn,
            entities,
            turn_soldiers,
            scheduled_fns,
            active_audio_fns,
            pending_fns,
            player_names,
            player_colors,
            history,
            obstacle_ops,
            new_effects,
            audio_events,
        ) = {
            let client = self.live_client.as_mut().expect("checked above");
            let obs_ops: Vec<ObstacleDirtyOp> = client.pending_obstacle_dirty.drain(..).collect();
            let fx_spawns: Vec<LiveEffectSpawn> = client.pending_effect_spawns.drain(..).collect();
            let aud_evs: Vec<LiveAudioEvent> = client.pending_audio_events.drain(..).collect();
            let active_audio: Vec<ActiveFunctionSnapshot> = client
                .active_functions_snapshot()
                .into_iter()
                .map(|(id, active_tick, _color, points)| ActiveFunctionSnapshot {
                    id,
                    active_tick,
                    points,
                })
                .collect();
            let pending_entries: Vec<PendingFunctionEntry> = client
                .pending_function_entries()
                .into_iter()
                .map(|(soldier_id, player_id, text)| PendingFunctionEntry {
                    soldier_id,
                    player_id,
                    text,
                })
                .collect();
            (
                client.current_tick(),
                client.fractional_tick(),
                client.ui_pause_override_nanos(),
                client.is_replay(),
                client.game_state(),
                client.game_state_byte(),
                client.axis_mode(),
                client.function_mode(),
                client.mirror_x(),
                client.end_of_turn_tick(),
                client.turn_limit(),
                client.turn_count(),
                client.function_event_counter,
                client.last_fired_expression.clone(),
                client.active_local_human_turn(),
                client.active_display_soldier(),
                client.function_input_turn_info(),
                client.entities_snapshot(),
                client.current_turn_soldiers(),
                client.all_scheduled_functions(),
                active_audio,
                pending_entries,
                client.player_names_map(),
                client.player_colors_map(),
                client.function_history.clone(),
                obs_ops,
                fx_spawns,
                aud_evs,
            )
        };

        // 1. 棋盘与五大绘制层（Axis / Obstacle / Entity / Function / Effect）
        if let Some(plane) = &mut self.play_plane {
            let client_present = game_state != GameState::Disconnected;
            plane.set("game_client_present", &client_present.to_variant());
            plane.set("mirror_x", &mirror_x.to_variant());
            {
                let mut pb = plane.bind_mut();
                pb.set_axis_mode(i64::from(axis_mode.as_u8()));
            }
            plane.call("set_fractional_tick", &[ftick.to_variant()]);

            let obs_drawer = plane.bind().obstacle_drawer();
            let ent_drawer = plane.bind().entity_drawer();
            let fx_drawer = plane.bind().effect_drawer();

            if let Some(mut obs) = obs_drawer {
                for op in obstacle_ops {
                    match op {
                        ObstacleDirtyOp::Clear => {
                            obs.call("clear_obstacles", &[]);
                            plane.bind_mut().clear_live_state();
                            self.synced_functions.clear();
                        }
                        ObstacleDirtyOp::Add { x, y, radius } => {
                            obs.call(
                                "add_obstacle",
                                &[x.to_variant(), y.to_variant(), radius.to_variant()],
                            );
                            plane
                                .bind_mut()
                                .on_obstacle_partial_update_ceil(29, x, y, radius);
                        }
                        ObstacleDirtyOp::Destroy { x, y, radius } => {
                            obs.call(
                                "carve_hole",
                                &[x.to_variant(), y.to_variant(), radius.to_variant()],
                            );
                            plane
                                .bind_mut()
                                .on_obstacle_partial_update_ceil(30, x, y, radius);
                        }
                    }
                }
            }

            if let Some(mut ed) = ent_drawer {
                ed.set("show_ring_arrows", &(!is_replay).to_variant());
                let present_ids: BTreeSet<u32> = entities.iter().map(|e| e.entity_id).collect();
                let removed: Vec<u32> = self
                    .synced_entities
                    .iter()
                    .copied()
                    .filter(|id| !present_ids.contains(id))
                    .collect();
                for id in removed {
                    ed.call("clear_ring", &[i64::from(id).to_variant()]);
                    ed.call("remove_entity", &[i64::from(id).to_variant()]);
                    self.synced_entities.remove(&id);
                    self.synced_looks.remove(&id);
                    self.live_ring_bases.remove(&id);
                }

                for e in &entities {
                    let id_i64 = i64::from(e.entity_id);
                    ed.call(
                        "spawn_entity",
                        &[id_i64.to_variant(), e.pos_x.to_variant(), e.pos_y.to_variant()],
                    );
                    self.synced_entities.insert(e.entity_id);

                    let look_key = (e.skin.clone(), e.face.clone(), e.hat.clone());
                    if self.synced_looks.get(&e.entity_id) != Some(&look_key) {
                        ed.call(
                            "set_entity_look",
                            &[
                                id_i64.to_variant(),
                                GString::from(e.skin.as_str()).to_variant(),
                                GString::from(e.face.as_str()).to_variant(),
                                GString::from(e.hat.as_str()).to_variant(),
                            ],
                        );
                        self.synced_looks.insert(e.entity_id, look_key);
                    }

                    let shown_name = if !e.is_target && show_names {
                        e.name.as_str()
                    } else {
                        ""
                    };
                    ed.call(
                        "set_entity_name",
                        &[id_i64.to_variant(), GString::from(shown_name).to_variant()],
                    );
                    let name_col = Color::from_rgba(
                        f32::from(e.color.r) / 255.0,
                        f32::from(e.color.g) / 255.0,
                        f32::from(e.color.b) / 255.0,
                        1.0,
                    );
                    ed.call(
                        "set_entity_name_color",
                        &[id_i64.to_variant(), name_col.to_variant()],
                    );

                    let dead_ticks: i64 = if e.alive {
                        -1
                    } else {
                        let since = e.dead_since_tick.unwrap_or(now_tick);
                        i64::from(now_tick.saturating_sub(since).max(1))
                    };
                    ed.call(
                        "set_entity_dead_ticks",
                        &[id_i64.to_variant(), dead_ticks.to_variant()],
                    );

                    let on_turn_ring =
                        e.alive && !e.is_target && turn_soldiers.contains(&e.entity_id);
                    if on_turn_ring {
                        let packed =
                            pack_entity_ring_color(e.color.r, e.color.g, e.color.b, mirror_x);
                        ed.set("team_color", &packed.to_variant());
                        ed.call(
                            "set_ring",
                            &[
                                id_i64.to_variant(),
                                e.pos_x.to_variant(),
                                e.pos_y.to_variant(),
                                e.radius.to_variant(),
                                ftick.to_variant(),
                            ],
                        );
                        let base_v = if is_replay {
                            ftick
                        } else {
                            *self.live_ring_bases.entry(e.entity_id).or_insert(ftick)
                        };
                        ed.call(
                            "set_ring_base",
                            &[id_i64.to_variant(), base_v.to_variant()],
                        );
                    } else {
                        ed.call("clear_ring", &[id_i64.to_variant()]);
                        self.live_ring_bases.remove(&e.entity_id);
                    }
                }
            }

            // 活跃与待飞曲线同步至 GraphwarPlane -> FunctionDrawer
            for (fid, atick, packed_color, pts) in &scheduled_fns {
                let sig = (*atick, pts.len());
                if self.synced_functions.get(fid) != Some(&sig) {
                    let mut flat = PackedFloat64Array::new();
                    for &(px, py) in pts {
                        flat.push(px);
                        flat.push(py);
                    }
                    plane.call(
                        "set_function_points",
                        &[
                            i64::from(*fid).to_variant(),
                            flat.to_variant(),
                            i64::from(*atick).to_variant(),
                            i64::from(*packed_color).to_variant(),
                        ],
                    );
                    self.synced_functions.insert(*fid, sig);
                }
            }
            plane.bind_mut().feed_and_sync_transform();

            // 特效定时落点与逐 tick 推进
            if let Some(mut fx) = fx_drawer {
                for sp in new_effects {
                    self.deferred_effects.push(sp);
                }
                fx.call("set_now_tick", &[i64::from(now_tick).to_variant()]);
                let mut remaining = Vec::new();
                for sp in self.deferred_effects.drain(..) {
                    if sp.start_tick <= now_tick {
                        fx.call(
                            "spawn_group",
                            &[
                                sp.pos_x.to_variant(),
                                sp.pos_y.to_variant(),
                                i64::from(sp.effect_type.code()).to_variant(),
                            ],
                        );
                    } else {
                        remaining.push(sp);
                    }
                }
                self.deferred_effects = remaining;
                if now_tick > self.last_effect_tick {
                    let dt = f64::from(now_tick - self.last_effect_tick) / 60.0;
                    fx.call("step", &[dt.to_variant()]);
                    self.last_effect_tick = now_tick;
                }
            }
        }

        // 2. 函数输入框、偏移标签与 FxTextureButton（对齐 GraphwarFunctionInput::process 规则）
        let (func_active_soldier, func_is_local_human, func_target_text) = func_input_turn;
        let _ = last_fired_expr;
        let shooter_ent = func_active_soldier
            .or_else(|| display_soldier.map(|(_pid, sid)| sid))
            .and_then(|sid| entities.iter().find(|e| e.entity_id == sid));
        let (sx, sy, steam, has_shooter) = match shooter_ent {
            Some(e) => (e.pos_x, e.pos_y, i64::from(e.team), true),
            None => (0.0, 0.0, 0, false),
        };
        let fmode_i64 = i64::from(func_mode.as_u8());

        let mut edited_update_to_send: Option<String> = None;
        if let Some(input) = &mut self.play_func_input {
            input.bind_mut().sync_fx_button(fmode_i64);
            if !func_is_local_human {
                if func_active_soldier.is_some() {
                    let gexpr = GString::from(func_target_text.as_str());
                    if input.get_text() != gexpr {
                        input.bind_mut().set_text_and_sync(gexpr.clone(), true);
                    }
                    input.set_editable(false);
                    if input.has_focus() {
                        input.release_focus();
                    }
                    let text_len = input.get_text().len() as i32;
                    input.set_caret_column(text_len);
                    input.bind_mut().sync_offset_label_for_expr(
                        gexpr,
                        sx,
                        sy,
                        steam,
                        fmode_i64,
                        has_shooter,
                    );
                } else {
                    input.set_editable(false);
                    if input.has_focus() {
                        input.release_focus();
                    }
                    input
                        .bind_mut()
                        .sync_offset_label(sx, sy, steam, fmode_i64, has_shooter);
                }
            } else {
                let should_enable_for_new_turn = game_state == GameState::WaitingForFunctions
                    && self.last_func_input_turn != Some(turn_count);
                if should_enable_for_new_turn {
                    self.last_func_input_turn = Some(turn_count);
                    let gexpr = GString::from(func_target_text.as_str());
                    if input.get_text() != gexpr {
                        input.bind_mut().set_text_and_sync(gexpr, false);
                    }
                    self.last_sent_func_text = input.get_text().to_string();
                    input.set_editable(false);
                    input.set_editable(true);
                    input.grab_focus();
                }
                if let Some((pid, sid)) = local_turn {
                    let turn_key = (pid, sid, turn_count);
                    if self.last_local_turn_key != Some(turn_key) {
                        self.last_local_turn_key = Some(turn_key);
                        self.last_sent_func_text = input.get_text().to_string();
                    }
                    let cur_text = input.get_text().to_string();
                    if cur_text != self.last_sent_func_text {
                        self.last_sent_func_text = cur_text.clone();
                        edited_update_to_send = Some(cur_text);
                    }
                }
                input
                    .bind_mut()
                    .sync_offset_label(sx, sy, steam, fmode_i64, has_shooter);
            }
        }
        if let (Some(expr), Some(client)) = (edited_update_to_send, self.live_client.as_mut()) {
            let _ = client.send_function_update(&expr);
        }

        if let Some(play_node) = self.screens.get(GAME_SCREEN_NAME).cloned() {
            if let Some(mut fire_btn) = GraphwarNodes::get_node_by_name_rec::<
                godot::classes::BaseButton,
            >(play_node.upcast::<Node>(), "FireButton")
            {
                fire_btn.set_disabled(is_replay);
            }
        }

        // 3. PlayScreen 顶栏与复盘控件（Timer / ViewFunctions / PlayPause / YButton）
        if let Some(psc) = &self.play_screen_control {
            if fn_events != self.last_synced_function_events {
                self.last_synced_function_events = fn_events;
                psc.borrow_mut().on_function_event();
            }
            let snap = PlayScreenFrameSnapshot {
                has_game_client: game_state != GameState::Disconnected,
                now_tick,
                end_of_turn_tick,
                turn_limit,
                turn_count,
                game_state: game_state_byte,
                function_mode: func_mode.as_u8(),
                tick_override_nanos: tick_override,
                pending: pending_fns,
                player_names,
                player_colors,
                history,
            };
            let _ = psc.borrow_mut().process_snapshot(&snap);
        }

        // 4. 实时音频控制器（事件音效 + 飞行 humm 流式音高调制）
        self.audio_tick = now_tick;
        self.audio_tick_override_nanos = tick_override;
        self.audio_active_functions = active_audio_fns;
        if let Some(audio) = &self.audio_control {
            let mut a = audio.borrow_mut();
            for ev in audio_events {
                match ev {
                    LiveAudioEvent::EffectInfo {
                        kind_code,
                        start_tick,
                    } => {
                        let _ = a.effect_info_event(kind_code, start_tick);
                    }
                    LiveAudioEvent::SoldierInfo => {
                        let _ = a.soldier_info_event();
                    }
                    LiveAudioEvent::EntityRemoved => {
                        let _ = a.entity_removed_event();
                    }
                    LiveAudioEvent::GameStateReset(st) => {
                        let _ = a.game_state_event(st);
                    }
                }
            }
            let mut combined = self.audio_active_functions.clone();
            combined.extend(self.manual_audio_functions.iter().cloned());
            let (aud_tick, aud_ftick, aud_override) = if !self.manual_audio_functions.is_empty() {
                (self.audio_tick, self.audio_tick as f32, 0)
            } else {
                (now_tick, ftick as f32, tick_override)
            };
            a.process(true, aud_tick, aud_ftick, aud_override, &combined);
        }
    }

    fn pump_live_backend_frame(&mut self) -> u32 {
        let embedded_port = if self.embedded_server.is_some() && self.live_server_port > 0 {
            Some(self.live_server_port)
        } else {
            None
        };
        let room_info = embedded_port.and_then(|p| self.build_live_broadcast(p));
        let mut host = LiveRootBackendHost {
            live_client: &mut self.live_client,
            embedded_server_port: embedded_port,
            room_info,
            ticks_stepped: 0,
            replay_steps: 0,
            lan_pumps: 0,
            broker_pumps: 0,
            last_lan_port: None,
        };
        let _steps = self.backend.borrow_mut().process(&mut host);
        let ticks_stepped = host.ticks_stepped;
        self.backend_process_calls += 1;
        self.live_ticks_total += i64::from(ticks_stepped);

        // 1. 驱动原版对局状态迁移表（Connecting / Setup / Match / EndingGame / Disconnected）
        let current_state = self
            .live_client
            .as_ref()
            .and_then(|c| GraphwarGameState::from_u8(c.game_state_byte()));
        let mut collector = TransitionCollector {
            disconnect_reason: self
                .live_client
                .as_ref()
                .and_then(|c| c.disconnect_reason()),
            ..TransitionCollector::default()
        };
        let transitioned = process_game_state_transition(
            &mut self.control_state,
            &mut collector,
            current_state,
        );
        if transitioned {
            if collector.plane_clear_state {
                self.clear_live_play_visuals();
            }
            if collector.update_endgame_popup {
                self.populate_live_endgame_popup();
                self.check_and_save_live_campaign_level();
            }
            if collector.check_save_level {
                self.check_and_save_live_campaign_level();
            }
            if let Some(reason) = collector.disconnected_label {
                self.set_disconnected_label_text(&reason);
            }
            if collector.stop_session {
                self.stop_live_session();
            }
            if collector.stop_lan_and_broker {
                let mut backend = self.backend.borrow_mut();
                let _ = backend.stop_lan_broadcaster();
                let _ = backend.stop_server_broker_handler();
            }
            for scr in collector.show_screens {
                self.show_screen_internal(scr);
            }
            for pop in collector.show_popups {
                if pop == Screen::DisconnectedPopUp {
                    if let Some(cp) = self.screens.get_mut(Screen::ConnectingPopUp.name()) {
                        cp.set_visible(false);
                    }
                }
                self.show_pop_up_internal(pop);
            }
        }

        // 2. 同步 LiveSetupControl 与聊天流，并排空待发 C2S 请求
        let mut chat_incoming: Vec<(u32, String)> = Vec::new();
        let mut sync_setup = false;
        if let Some(client) = self.live_client.as_mut() {
            chat_incoming.extend(client.pending_chat_messages.drain(..));
            if client.setup_state_dirty {
                client.setup_state_dirty = false;
                sync_setup = true;
            }
        }
        if let Some(setup_ctrl) = &self.setup_control {
            if sync_setup {
                if let Some(client) = &self.live_client {
                    setup_ctrl.borrow_mut().sync_from_live_client(
                        client,
                        self.embedded_server.is_some(),
                        self.live_server_port,
                    );
                }
            }
            for (cid, msg) in chat_incoming {
                setup_ctrl.borrow_mut().push_chat_message(cid, msg);
            }
            let dirty = setup_ctrl.borrow_mut().process();
            if dirty {
                let port = if self.live_server_port > 0 {
                    self.live_server_port
                } else {
                    DEFAULT_LOCAL_SERVER_PORT
                };
                {
                    let mut backend = self.backend.borrow_mut();
                    if backend.is_live_lan_running() {
                        if let Some(info) = setup_ctrl.borrow().to_broadcast(port) {
                            let _ = backend.set_live_lan_room_info(info, port);
                        }
                    }
                }
                let snapshot = setup_ctrl.borrow().snapshot_dict();
                if let Some(mut app) = self.app_node() {
                    if app.has_method("_sync_setup_state_from_root") {
                        app.call("_sync_setup_state_from_root", &[snapshot.to_variant()]);
                    }
                }
            }
        }
        self.dispatch_setup_outbound_c2s();

        // 3. 同步对局界面、五大绘制层与音频
        if self.live_client.is_some() {
            self.sync_live_client_to_scene();
        } else if let Some(audio) = &self.audio_control {
            let has_funcs =
                !self.audio_active_functions.is_empty() || !self.manual_audio_functions.is_empty();
            let needs_pump = {
                let a = audio.borrow();
                a.core.pending() > 0 || has_funcs || a.has_active_humm_players()
            };
            if needs_pump {
                if has_funcs && self.audio_tick_override_nanos != HUMM_PAUSED_SENTINEL {
                    self.audio_tick = self.audio_tick.wrapping_add(1);
                }
                let mut combined = self.audio_active_functions.clone();
                combined.extend(self.manual_audio_functions.iter().cloned());
                audio.borrow_mut().process(
                    true,
                    self.audio_tick,
                    self.audio_tick as f32,
                    self.audio_tick_override_nanos,
                    &combined,
                );
            }
        }

        ticks_stepped
    }

    /// 真场景模式下挂载 `LivePlayerScreenControl`、填充商品网格、同步静音并连接 `IAP_holder` 信号。
    fn mount_player_screen_if_present(&mut self) {
        if self.player_screen_control.is_some() {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        if GraphwarNodes::get_node_by_name_rec::<VBoxContainer>(self_node.clone(), SKINS_VBOX)
            .is_none()
        {
            return;
        }
        let psc = LivePlayerScreenControl::new(self_node.clone(), self.player_config.clone());
        {
            let loader = self.texture_loader.borrow();
            psc.borrow().load_items(&loader);
        }
        self.player_screen_control = Some(psc);

        let initial_muted = self.player_config.borrow().muted;
        self.apply_mute_state(initial_muted);

        if let Some(mut iap) =
            GraphwarNodes::get_node_by_name_rec::<Node>(self_node, HOLDER_NAMES[1])
        {
            let myself = self.to_gd();
            for sig in ["purchase_confirmed", "purchase_denied", "purchase_pending"] {
                if iap.has_signal(sig) {
                    let cb = myself.callable(sig);
                    if !iap.is_connected(sig, &cb) {
                        let _ = iap.connect(sig, &cb);
                    }
                }
            }
        }
    }

    /// 只读访问控制面核心状态（`AppMode` / `previous_game_state` / `selected_level`）。
    pub fn control_state(&self) -> &RootControlState {
        &self.control_state
    }

    /// 可变访问控制面核心状态。
    pub fn control_state_mut(&mut self) -> &mut RootControlState {
        &mut self.control_state
    }

    /// `GraphwarRootNode::process_button_pressed`（完整 39 + 2 臂命令分发入口，关联函数形态）。
    pub fn process_button_pressed<'a, H: CommandBusHost + ?Sized>(
        state: &mut RootControlState,
        host: &mut H,
        cmd: &'a str,
    ) -> ButtonCommand<'a> {
        dispatch_button_pressed(state, host, cmd)
    }

    /// Game 屏（`PlayScreen`）的内容：棋盘 + 实体绘制器 + 3 个假实体。
    ///
    /// 节点的**名字与父子关系**都是观测到的（`docs/16` §2.1.10 的运行时 dump）：
    ///
    /// ```text
    /// PlayScreen/.../GraphwarPlane            ← 有自己的名字
    /// GraphwarPlane/@EntityDrawer@N           ← **没有** set_name（引擎自动名）
    /// ```
    ///
    /// 3 个假实体走 [`EntityDrawer`] 的 `spawn_entity`（每个建 3 个 `Sprite2D` + 1 个
    /// `RichTextLabel`，`docs/16` §34）；它们的 id / 坐标 / 名字来自
    /// [`crate::_scaffold::root_wiring::DEMO_SOLDIERS`]（**我方选择**的假数据）。
    fn build_game_screen(&mut self, screen: &mut Gd<Control>) {
        let size = Vector2::new(VIEWPORT_SIZE.0, VIEWPORT_SIZE.1);
        screen.set_size(size);

        // 棋盘本体：`GraphwarPlane`（画一个棋盘框 + 3 个 `FunctionDrawer` 占位子节点）。
        let mut plane = GraphwarPlane::new_alloc();
        plane.set_name(&StringName::from(PLANE_NODE_NAME));
        plane.set_size(size);

        // 实体绘制器：原版是 `GraphwarPlane` 的**子节点**、**没** `set_name`
        // ⇒ 这里也不命名（引擎会给 `@EntityDrawer@N`，与 dump 里一致）。
        let mut drawer = EntityDrawer::new_alloc();
        drawer.set_size(size);
        // 3 个假士兵：`spawn_entity` / `set_entity_name` 是本类的 `#[func]`
        // （`entity_drawer.rs` 里是私有方法）⇒ 走动态调用，等价于 GDScript 那一侧。
        for soldier in DEMO_SOLDIERS {
            drawer.call(
                "spawn_entity",
                &[soldier.id.to_variant(), soldier.x.to_variant(), soldier.y.to_variant()],
            );
            drawer.call(
                "set_entity_name",
                &[soldier.id.to_variant(), GString::from(soldier.name).to_variant()],
            );
        }

        plane.add_child(&drawer.clone().upcast::<Node>());
        screen.add_child(&plane.clone().upcast::<Node>());

        self.plane = Some(plane);
        self.entity_drawer = Some(drawer);
    }

    /// 根节点当前有几个直接子节点（观测点）。
    fn child_slot_count(&self) -> i64 {
        self.base().get_child_count() as i64
    }

    // =======================================================================
    // T71 落码的两个原版方法（**关联函数**形态：本仓节点不持有 `+0xb0`/`+0x1705`
    // 这批原始字节，状态由 [`SaveLevelInputs`] / [`PermissionsResult`] 显式喂进来；
    // 偏移证据保留在 `save_level` / `permissions_result` 两个常量模块里）
    // =======================================================================

    /// `GraphwarRootNode::check_save_level` —— **x86 `0x3afcf0`**
    /// （FDE `0x3afcf0..0x3afe8d`，`0x19d` = 413 字节）。
    ///
    /// 逐步指令（3 个 panic 出口 + 1 个真调用）：
    /// ```text
    /// 3afcfc movabs r15,0x7fffffffffffffff
    /// 3afd06 lea    rax,[r15+1]              ; = 0x8000000000000000
    /// 3afd0a cmp    qword [rdi+0xb0], rax    ; 关卡标识哨兵？
    /// 3afd11 je     0x3afded                 ; ⇒ 直接返回
    /// 3afd1a cmp    byte [rdi+0x1705], 6     ; GAME_STATE == 6 ?
    /// 3afd21 jne    0x3afded                 ; ⇒ 直接返回
    /// 3afd27 mov    r14,[rbx+0x1668]         ; 对局控制器（Rc<RefCell<_>> 的 RcBox 指针）
    /// 3afd2e…3afd3f                          ; RefCell::borrow()（计数 +1，溢出 panic @0x3afdfa）
    /// 3afd43 cmp    qword [r14+0x1f8], 0     ; 载荷 +0x1e0
    /// 3afd4b je     0x3afde9                 ; ⇒ 撤销 borrow 后返回
    /// 3afd51 mov    r12,[r14+0x238]          ; 模块容器
    /// 3afd58…3afd69                          ; RefCell::borrow()（溢出 panic @0x3afe07）
    /// 3afd73 call   0x46be70                 ; get_module::<T>(&容器) → Option
    /// 3afd78 je     0x3afe16                 ; None ⇒ panic（Location = game_client.rs:152:22）
    /// 3afd95 movzx  ebp, byte [rax+0x137]    ; 该 manager 的 bool
    /// 3afdac dec    [r14+0x10]               ; 释放第一次 borrow
    /// 3afdb0 test   bpl,bpl / jne 0x3afded   ; 非 0 ⇒ 直接返回
    /// 3afdb5 mov    r14,[rbx+0x16d0]         ; 战役控制器
    /// 3afdc1 cmp    qword [r14+0x10],0 / jne ; 已借用 ⇒ panic @0x3afe34
    /// 3afdcf mov    qword [r14+0x10],-1      ; RefCell::borrow_mut
    /// 3afddb mov    rsi,rbx                  ; 第 2 实参 = &self+0xb0
    /// 3afdde call   0x4183b0                 ; **写存档**（campaign.save 的写者，全 .text 唯一调用点）
    /// 3afde3 inc    qword [r14+0x10]         ; 释放 borrow_mut
    /// 3afded … ret
    /// ```
    ///
    /// 档位：**观测**（控制流、每个字段偏移、唯一被调者都对到指令）。
    /// ⚠️ **推断**（缺什么写在 [`SaveLevelInputs`] 各字段上）：三个未知位的**语义**
    /// （`+0xb0` 的哨兵、`+0x1f8` 的闸门、`+0x137` 的 manager flag）。旧文档
    /// （`docs/16` §15.1）按调用点把它记成「进屏前的当前是否对局中判定」；本轮读下来
    /// 它的**效果**明确是「满足 5 个条件时把当前关卡进度写进 `campaign.save`」。
    pub fn check_save_level(inputs: &SaveLevelInputs) -> SaveLevelDecision {
        // 0x3afd0a / 0x3afd11
        if inputs.level_key_word == save_level::LEVEL_KEY_SENTINEL {
            return SaveLevelDecision::NotNow(SaveLevelSkip::LevelKeySentinel);
        }
        // 0x3afd1a / 0x3afd21
        if inputs.game_state != save_level::REQUIRED_GAME_STATE {
            return SaveLevelDecision::NotNow(SaveLevelSkip::GameStateNotRequired);
        }
        // 0x3afd43 / 0x3afd4b
        if !inputs.play_control_gate {
            return SaveLevelDecision::NotNow(SaveLevelSkip::PlayControlGate);
        }
        // 0x3afd73 → 0x3afd78：原版是 `.unwrap()`（None ⇒ panic）⇒ 本模型也不静默返回。
        let module_flag = inputs
            .module_flag
            .expect("原版 0x3afd78 在 get_module::<T>() 为 None 时 panic（Location: game_client.rs:152:22）");
        // 0x3afd95 / 0x3afdb0
        if module_flag {
            return SaveLevelDecision::NotNow(SaveLevelSkip::ModuleFlagSet);
        }
        // 0x3afdb5 / 0x3afdbf
        if !inputs.campaign_control {
            return SaveLevelDecision::NotNow(SaveLevelSkip::NoCampaignControl);
        }
        // 0x3afdde：call 0x4183b0(&mut 战役控制器载荷, &self+0xb0)
        SaveLevelDecision::SaveCurrentLevel
    }

    /// `GraphwarRootNode::request_permissions_result` —— **x86 `0x3b4ec0`**
    /// （FDE `0x3b4ec0..0x3b5288`，`0x3c8` = 968 字节）。
    ///
    /// 可观测的**三步效果**（顺序即指令顺序）：
    /// ```text
    /// 3b4ed4 mov [rsp+0x50], rsi             ; 第 2 实参（权限名）
    /// 3b4ed9 mov [rsp+6], dl                 ; 第 3 实参（bool）
    /// 3b4ee5 call *0x9ba768 → 0x74b510       ; String::new
    /// 3b4f10 call *0x9ba718 → 0x91ded0       ; ① format（字面量 0x1a0d63 那片）
    /// 3b4fad lea rsi,[0x1a95d0]              ; "Request permissions returned. "（len 0x1e）
    /// 3b4fc3 call *0x9ba718 → 0x91ded0       ; ② format
    /// 3b4ff2 mov r12,[r15+0x16b0]            ; 日志缓冲 Rc<RefCell<Vec<String>>>
    /// 3b5014 mov qword [r12+0x10],-1         ; borrow_mut（已借用 ⇒ panic @0x3b5138）
    /// 3b5079 cmp r15,[r12+0x18] / 0x3b5085   ; Vec 满了 ⇒ grow（0x8f9480 / 0x461100）
    /// 3b5093 lea rcx,[r15+r15*2]             ; 元素 24 字节
    /// 3b5097 mov [rax+rcx*8], rbx            ; 把 String 三个字段写进 Vec 尾
    /// 3b50a5 inc r15 / 3b50a8 mov [r12+0x28],r15   ; len += 1
    /// 3b50d4 mov byte [rax+0x1703], 0        ; ③ GATE_B = 0
    /// 3b50db mov rax,[0x9c18f0]              ; ④ 全局单例
    /// 3b50e2 movzx ecx,byte [rax+0x14f0]     ; 该单例的开关
    /// 3b50f1 call [rax+0x11e0]               ; 开则虚调一次（**未定名**，本模型不模拟）
    /// ```
    /// 档位：**观测**（②③④ 的效果 + 前缀字面量都指到指令）；
    /// ⚠️ **推断**：消息里前缀之后的**两个占位符**是什么（缺证据：`0x3b4f10` / `0x3b4fc3`
    /// 两次 `Arguments` 的占位符数组没展开 —— 那 2 个 `&str` 表在 `.data.rel.ro`）。
    /// 本实现按「权限名 + 是否授予」拼，**这一句是推断**，不写成结论。
    pub fn request_permissions_result(
        log: &mut Vec<String>,
        gate_b: &mut bool,
        result: &PermissionsResult,
    ) -> String {
        // ①②：0x3b4fc3 的格式串（前缀逐位）+ 推断的占位符
        let message = format!(
            "{}{} {}",
            permissions_result::MESSAGE_PREFIX, result.permission, result.granted
        );
        // ③：0x3b5097..0x3b50a8 —— push 进日志缓冲
        log.push(message.clone());
        // ④：0x3b50d4 —— GATE_B 清零
        *gate_b = false;
        // （原版 0x3b50db..0x3b50f6 的全局单例虚调不模拟：未定名 + 属引擎层）
        message
    }

    // =======================================================================
    // T97 落码的原版方法：`get_media_storage_path`（关联函数形态，理由同 T71）
    // =======================================================================

    /// `GraphwarRootNode::get_media_storage_path` —— **x86 `0x3b00d0`**
    /// （FDE `0x3b00d0..0x3b0824`，`0x754` = 1876 字节；Android 同名函数 `0x3a670c`，1596 字节）。
    ///
    /// 这是 527 台账里 `graphwar_root_node.rs` **唯一一条 `real-missing`**
    /// （`fixtures/gap_rootnode.tsv` 第 21 行；`docs/06-verification.md` (6-123.8) 第 2 条挂了两轮）。
    ///
    /// # 实参（观测）
    /// 调用者 3 处、全在 `process`（`0x3a5760`）：`0x3a59d8` / `0x3a6ec3` / `0x3a7c2a`。
    /// 三处的准备逐条相同：`mov rax,[rbx+0x16b0]; inc qword ptr [rax]`（`Rc` 克隆 + 溢出闸）
    /// → `mov rsi,[rbx+0x16b0]` → `lea rdi,[rsp+0xb0]`（sret）。
    /// ⇒ 第 1 实参 = `self+0x16b0` 的 `Rc<RefCell<Vec<String>>>`（见 [`media_path::PATH_CACHE`]）。
    ///
    /// # 返回值用途（观测）
    /// 三处调用之后都紧跟 `call 0x3ea170` = **`DirAccess::make_dir_recursive_absolute`**
    /// （该函数 `.rodata` 串 `'make_dir_'`；`fixtures/callgraph_roles.tsv` 第 411 行标 `io-file`）
    /// ⇒ 返回的是**目录路径**，调用方负责把它建出来。
    ///
    /// # 指令表
    /// 见本文件 §9 的模块注（14 条：`Os::singleton` / `get_system_dir_full(dir=6,false)` /
    /// `Utc::now` + `format` / `Os::get_name` 与 `"iOS"` 的三个立即数比较 /
    /// `ProjectSettings::globalize_path("user://graphwar_media/")`（`edx=0x16`）/
    /// `/Graphwar` 的 9 字节 `movabs` + `reserve(9)` / `Vec<String>` push（步长 24）/
    /// 三处 `write!` 失败即 panic（`esi=0x37`）/ 结尾放掉 `Rc`）。
    ///
    /// 档位：**观测**（身份、二分支、常数、调用链）；三条**推断**写在 §9（拼接顺序 /
    /// 那个 `Vec<String>` 的用途 / `write!` 的 pieces 内容）。
    pub fn get_media_storage_path<H: MediaPathHost + ?Sized>(
        host: &mut H,
        cache: &mut Vec<String>,
    ) -> String {
        compose_media_storage_path(host, cache)
    }
}

#[godot_api]
impl INode for GraphwarRootNode {
    fn init(base: Base<Node>) -> Self {
        let mut cfg_file = GodotPlayerConfigFile::default();
        let mut cfg_env = GodotPlayerConfigEnv;
        let player_config = GraphwarPlayerConfig::new(&mut cfg_file, &mut cfg_env);
        let (button_tx, button_rx) = mpsc::channel();
        let (lan_connect_tx, lan_connect_rx) = mpsc::channel();
        let (func_fire_tx, func_fire_rx) = mpsc::channel();
        let broker_addr = std::env::var("GW2_BROKER_ADDR")
            .ok()
            .and_then(|s| s.trim().parse::<std::net::SocketAddr>().ok());
        Self {
            base,
            ads_slot: false,
            screens: BTreeMap::new(),
            screen_order: Vec::new(),
            texture_loader: Rc::new(RefCell::new(GodotTextureLoader::new())),
            player_config: Rc::new(RefCell::new(player_config)),
            player_screen_control: None,
            campaign_control: None,
            play_screen_control: None,
            audio_control: None,
            backend: Rc::new(RefCell::new(GraphwarBackend::new())),
            lobby_control: None,
            replay_screen_control: None,
            setup_control: None,
            lan_connect_tx,
            lan_connect_rx,
            replay_events_rx: None,
            replay_path_rx: None,
            last_selected_replay_path: String::new(),
            lan_listen_port: DEFAULT_BROADCAST_PORT,
            broker_addr,
            audio_tick: 0,
            audio_tick_override_nanos: 0,
            audio_active_functions: Vec::new(),
            manual_audio_functions: Vec::new(),
            embedded_server: None,
            live_client: None,
            live_server_port: 0,
            play_plane: None,
            play_func_input: None,
            func_fire_tx,
            func_fire_rx,
            synced_entities: BTreeSet::new(),
            synced_looks: HashMap::new(),
            synced_functions: HashMap::new(),
            live_ring_bases: HashMap::new(),
            deferred_effects: Vec::new(),
            last_effect_tick: 0,
            last_synced_function_events: 0,
            last_sent_func_text: String::new(),
            last_local_turn_key: None,
            last_func_input_turn: None,
            last_disconnect_reason: String::new(),
            campaign_seed_counter: 0,
            backend_process_calls: 0,
            live_ticks_total: 0,
            button_manager: None,
            button_tx,
            button_rx,
            control_state: RootControlState::new(),
            ad_holder: None,
            wiring: None,
            setup_screen: None,
            plane: None,
            entity_drawer: None,
            built: false,
            deferred_log: Vec::new(),
            ready_calls: 0,
            process_calls: 0,
            visibility_writes: 0,
            logger: GraphwarLogger::new(0),
            last_queried: GString::new(),
            last_command: GString::new(),
        }
    }

    /// `_ready`：扫描 `ScreensControl`、先挂载 `ButtonManager`、再挂载 `GraphwarCampaignControl`、
    /// `GodotPlayScreenHost`、`GodotAudioControl`、`LivePlayerScreenControl`、`LiveLobbyControl`、
    /// `LiveReplayScreenControl` 与 `LiveSetupControl`，最后设置 `VersionLabel`。
    fn ready(&mut self) {
        self.ready_calls += 1;
        self.ensure_scene_graph();
        self.mount_button_manager_if_present();
        self.mount_campaign_control_if_present();
        self.mount_play_screen_control_if_present();
        self.mount_audio_control_if_present();
        self.mount_player_screen_if_present();
        self.mount_lobby_control_if_present();
        self.mount_replay_screen_if_present();
        self.mount_setup_control_if_present();
        self.apply_version_label_if_present();
    }

    /// `_process`：排空 `ButtonManager` 命令与 `GraphwarFunctionInput` 提交通道、
    /// 消费 `GraphwarLanVBox` Join 与 `LiveReplayScreenControl` 回放通道、
    /// 驱动原版 60 Hz `GraphwarBackend::process`（含回放/对局客户端/LAN/Broker）、
    /// 执行对局状态迁移与 `LiveSetupControl` / `PlayScreen` 五大绘制层 / `GodotAudioControl` 同步。
    fn process(&mut self, _delta: f64) {
        self.process_calls += 1;

        let mut pending = Vec::new();
        while let Ok(cmd) = self.button_rx.try_recv() {
            pending.push(cmd);
        }
        if !pending.is_empty() {
            let mut all_actions = VarArray::new();
            for cmd in pending {
                let actions = self.dispatch_command_collecting_actions(&cmd, true);
                for action in actions.iter_shared() {
                    all_actions.push(&action);
                }
            }
            if !all_actions.is_empty() {
                if let Some(mut app) = self.app_node() {
                    if app.has_method("_apply_root_actions") {
                        app.call_deferred("_apply_root_actions", &[all_actions.to_variant()]);
                    }
                }
            }
        }

        let mut pending_fires = Vec::new();
        while let Ok(expr) = self.func_fire_rx.try_recv() {
            pending_fires.push(expr);
        }
        for expr in pending_fires {
            if let Some(client) = self.live_client.as_mut() {
                let _ = client.send_function_fire(&expr);
            }
        }

        // 排空 GraphwarLanVBox 投递的远端 Join 请求，直接启动实时 Rust TCP 客户端。
        let mut pending_joins = Vec::new();
        while let Ok(addr) = self.lan_connect_rx.try_recv() {
            pending_joins.push(addr);
        }
        for addr in pending_joins {
            let _ = self.start_live_remote_session(addr, true);
        }

        // 驱动主线程每帧 1 条回放扫描，并直接启动实时 Rust GraphwarReplayPlayer。
        if let Some(replay_ctrl) = &self.replay_screen_control {
            let _ = replay_ctrl.borrow_mut().process();
        }
        let mut pending_replay_events: Option<LoadedGame> = None;
        if let Some(events_rx) = &self.replay_events_rx {
            while let Ok(evs) = events_rx.try_recv() {
                pending_replay_events = Some(evs);
            }
        }
        let mut pending_replay_path: Option<String> = None;
        if let Some(path_rx) = &self.replay_path_rx {
            while let Ok(path) = path_rx.try_recv() {
                self.last_selected_replay_path = path.clone();
                pending_replay_path = Some(path);
            }
        }
        if let Some(events) = pending_replay_events {
            let _ = self.start_live_replay_events(events, pending_replay_path);
        } else if let Some(path) = pending_replay_path {
            let _ = self.start_live_replay_path(&path);
        }

        // 驱动原版 60 Hz GraphwarBackend::process（回放/游戏客户端/LAN/Broker）及全套实时控制器同步。
        if self.wiring.is_none() {
            let _ = self.pump_live_backend_frame();
        }
    }
}

#[godot_api]
impl GraphwarRootNode {
    /// 建出节点骨架（幂等），返回**直接子节点数**。
    #[func]
    fn build_scene_graph(&mut self) -> i64 {
        self.ensure_scene_graph()
    }

    /// 三个 holder 的名字（顺序同原版 `_ready`）。
    #[func]
    fn holder_names(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for name in HOLDER_NAMES {
            out.push(&GString::from(name));
        }
        out
    }

    /// 屏表里有多少个屏。
    #[func]
    fn screen_count(&self) -> i64 {
        self.screens.len() as i64
    }

    /// 屏名（保持插入序：独立骨架下为 `ALL_SCREENS` 顺序，真场景下为 `ScreensControl` 子节点顺序）。
    #[func]
    fn screen_names(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for name in &self.screen_order {
            out.push(&GString::from(name.as_str()));
        }
        out
    }

    /// **切屏**：跑一遍 `0x3af850` 的决策表（纯逻辑在
    /// [`crate::graphwar_root_node::apply_show_screen`]），把 `set_visible` 转发到真子节点。
    ///
    /// 返回真的写出了多少次 `set_visible`（`background` / 不在屏表里的键不算，也不写）。
    #[func]
    fn show_screen(&mut self, name: GString) -> i64 {
        self.ensure_scene_graph();

        let queried = name.to_string();
        let entry_names: Vec<String> = self.screen_order.clone();
        let entries: Vec<&str> = entry_names.iter().map(String::as_str).collect();
        let ads_slot = self.ads_slot;
        let mut writes = 0i64;

        let mut deferred = std::mem::take(&mut self.deferred_log);
        {
            let mut host = NodeScreenHost {
                screens: &mut self.screens,
                deferred: &mut deferred,
                writes: &mut writes,
            };
            apply_show_screen(&mut host, &entries, &queried, ads_slot);
        }
        self.deferred_log = deferred;

        self.visibility_writes += writes;
        self.last_queried = name;
        writes
    }

    /// **叠层弹窗**：按名字置 `set_visible(true)`，**不隐藏**任何其它屏（对应原版 `show_pop_up`）。
    /// 关闭弹窗时原版通过 `show_screen(<底层基础屏>)` 统一隐藏其余屏。
    #[func]
    fn show_pop_up(&mut self, name: GString) -> bool {
        self.ensure_scene_graph();

        let queried = name.to_string();
        let mut writes = 0i64;
        let shown = {
            let mut host = NodePopUpHost {
                screens: &mut self.screens,
                writes: &mut writes,
            };
            apply_show_pop_up(&mut host, &queried)
        };
        self.visibility_writes += writes;
        shown
    }

    /// 当前可见的屏名（按插入序）。
    #[func]
    fn visible_screens(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for name in &self.screen_order {
            if let Some(node) = self.screens.get(name) {
                if node.is_visible() {
                    out.push(&GString::from(name.as_str()));
                }
            }
        }
        out
    }

    /// 单独设某个屏的可见性（`screen_swap` 之外的旁路，方便验收脚本摆前置状态）。
    #[func]
    fn set_screen_visible(&mut self, name: GString, visible: bool) -> bool {
        self.ensure_scene_graph();
        let key = name.to_string();
        let Some(node) = self.screens.get_mut(&key) else {
            return false;
        };
        node.set_visible(visible);
        true
    }

    /// 贴图加载器当前成功载入的 `Texture2D` 总数（无 `client/assets/` 时为 0）。
    #[func]
    fn texture_loader_loaded_count(&self) -> i64 {
        self.texture_loader.borrow().loaded_count() as i64
    }

    /// 当前主模式编码（`AppMode`：`0=MainMenu, 1=Campaign, 2=Multiplayer, 3=PlayerSettings, 4=Replay`）。
    #[func]
    fn app_mode(&self) -> i64 {
        self.control_state.app_mode.as_u8() as i64
    }

    /// 同步执行一条 39 + 2 命令总线指令，返回待过渡桥 `/root/App` 消费的动作数组。
    #[func]
    fn dispatch_button_command(&mut self, cmd: GString) -> VarArray {
        self.ensure_scene_graph();
        let text = cmd.to_string();
        match text.as_str() {
            "show_local" => {
                self.mount_lobby_control_if_present();
                if let Some(lobby) = &self.lobby_control {
                    lobby.borrow_mut().show_local_button();
                }
                self.last_command = GString::from("show_local");
                return VarArray::new();
            }
            "show_global" => {
                self.mount_lobby_control_if_present();
                if let Some(lobby) = &self.lobby_control {
                    lobby.borrow_mut().show_global_button();
                }
                if let Some(addr) = self.broker_addr {
                    if !self.backend.borrow().live_broker_running() {
                        let _ = self
                            .backend
                            .borrow_mut()
                            .start_server_broker_handler_live(Some(addr));
                    }
                }
                self.last_command = GString::from("show_global");
                return VarArray::new();
            }
            "lock_game" => {
                self.mount_setup_control_if_present();
                if let Some(setup) = &self.setup_control {
                    setup.borrow_mut().toggle_lock();
                }
                self.last_command = GString::from("lock_game");
                let mut out = VarArray::new();
                out.push(&AppBridgeAction::SyncSetupState.to_variant_dict());
                return out;
            }
            "toggle_chat" => {
                self.mount_setup_control_if_present();
                let play_visible = self
                    .screens
                    .get(GAME_SCREEN_NAME)
                    .map(|n| n.is_visible())
                    .unwrap_or(false);
                let slot = if play_visible {
                    ChatButtonSlot::Play
                } else {
                    ChatButtonSlot::Setup
                };
                if let Some(setup) = &self.setup_control {
                    setup.borrow_mut().toggle_chat(slot);
                }
                self.last_command = GString::from("toggle_chat");
                return VarArray::new();
            }
            _ => {}
        }
        self.dispatch_command_collecting_actions(&text, false)
    }

    // -----------------------------------------------------------------------
    // Wave 3 Batch 3C：实时 Lobby / LAN / Broker / Replay / Setup 控制器入口
    // -----------------------------------------------------------------------

    #[func]
    fn lobby_control_mounted(&self) -> bool {
        self.lobby_control.is_some()
    }

    #[func]
    fn lobby_show_global(&self) -> bool {
        self.lobby_control
            .as_ref()
            .map(|c| c.borrow().show_global())
            .unwrap_or(false)
    }

    #[func]
    fn lobby_set_room_source(&mut self, show_global: bool) -> bool {
        self.ensure_scene_graph();
        self.mount_lobby_control_if_present();
        let Some(lobby) = &self.lobby_control else {
            return false;
        };
        if show_global {
            lobby.borrow_mut().show_global_button();
        } else {
            lobby.borrow_mut().show_local_button();
        }
        true
    }

    /// 绑定并启动实时 Rust LAN UDP 广播监听器（`port == 0` 分配临时端口）。返回实际绑定端口，失败返回 `-1`。
    #[func]
    fn lan_listen(&mut self, port: i64) -> i64 {
        let req_port = port.clamp(0, i64::from(u16::MAX)) as u16;
        let _ = self.backend.borrow_mut().stop_lan_broadcaster();
        if let Some(lobby) = &self.lobby_control {
            if !lobby.borrow().show_global() {
                lobby.borrow().lan_vbox().bind_mut().clear_live_rows();
            }
        }
        match self.backend.borrow_mut().start_lan_broadcaster_live(req_port) {
            Ok(actual) => {
                self.lan_listen_port = actual.port();
                i64::from(actual.port())
            }
            Err(_) => -1,
        }
    }

    #[func]
    fn lan_stop(&mut self) {
        let _ = self.backend.borrow_mut().stop_lan_broadcaster();
        if let Some(lobby) = &self.lobby_control {
            if !lobby.borrow().show_global() {
                lobby.borrow().lan_vbox().bind_mut().clear_live_rows();
            }
        }
    }

    #[func]
    fn lan_listening(&self) -> bool {
        self.backend.borrow().is_live_lan_running()
    }

    #[func]
    fn lan_port(&self) -> i64 {
        self.backend
            .borrow()
            .live_lan_local_addr()
            .map(|a| i64::from(a.port()))
            .unwrap_or(0)
    }

    #[func]
    fn lan_room_count(&self) -> i64 {
        self.backend
            .borrow()
            .lan_rooms()
            .map(|r| r.len() as i64)
            .unwrap_or(0)
    }

    #[func]
    fn lan_packets_received(&self) -> i64 {
        self.backend.borrow().live_lan_packets_received() as i64
    }

    #[func]
    fn lan_has_local_room(&self) -> bool {
        self.backend.borrow().live_lan_has_room_info()
    }

    #[func]
    fn lan_rooms(&self) -> VarArray {
        let mut arr = VarArray::new();
        if let Some(rooms) = self.backend.borrow().lan_rooms() {
            for (sender, snap) in rooms {
                arr.push(&Self::room_snapshot_to_dict(sender, &snap));
            }
        }
        arr
    }

    #[func]
    fn lan_set_local_room(
        &mut self,
        room_name: GString,
        player_count: i64,
        server_port: i64,
        locked: bool,
    ) -> bool {
        let port = server_port.clamp(1, i64::from(u16::MAX)) as u16;
        let info = Broadcast {
            room_name: room_name.to_string(),
            game_state: GameState::Setup,
            current_player_count: player_count.max(0) as u32,
            address: local_broadcast_address(port),
            axis_mode: AxisMode::EveryUnit,
            function_mode: FunctionMode::NormalFunction,
            turn_mode: TurnMode::SequentialTurns,
            time_mode: TimeMode::Timer1m,
            locked,
        };
        self.backend.borrow_mut().set_live_lan_room_info(info, port)
    }

    #[func]
    fn lan_clear_local_room(&mut self) {
        let _ = self.backend.borrow_mut().clear_live_lan_room_info();
    }

    /// 设置或清空显式 Global Broker 地址（空串停止并清空 Global 列表；有效 `ip:port` 立即建连）。
    #[func]
    fn set_broker_address(&mut self, addr: GString) -> bool {
        let trimmed = addr.to_string();
        let trimmed = trimmed.trim();
        let _ = self.backend.borrow_mut().stop_server_broker_handler();
        if let Some(lobby) = &self.lobby_control {
            if lobby.borrow().show_global() {
                lobby.borrow().lan_vbox().bind_mut().clear_live_rows();
            }
        }
        if trimmed.is_empty() {
            self.broker_addr = None;
            return true;
        }
        let Ok(parsed) = trimmed.parse::<std::net::SocketAddr>() else {
            self.broker_addr = None;
            return false;
        };
        self.broker_addr = Some(parsed);
        self.backend
            .borrow_mut()
            .start_server_broker_handler_live(Some(parsed))
    }

    #[func]
    fn browse_global(&mut self) -> bool {
        let Some(addr) = self.broker_addr else {
            return false;
        };
        if self.backend.borrow().live_broker_running() {
            return true;
        }
        self.backend
            .borrow_mut()
            .start_server_broker_handler_live(Some(addr))
    }

    #[func]
    fn stop_broker(&mut self) {
        let _ = self.backend.borrow_mut().stop_server_broker_handler();
        if let Some(lobby) = &self.lobby_control {
            if lobby.borrow().show_global() {
                lobby.borrow().lan_vbox().bind_mut().clear_live_rows();
            }
        }
    }

    #[func]
    fn broker_browsing(&self) -> bool {
        self.backend.borrow().live_broker_running()
    }

    #[func]
    fn broker_connected(&self) -> bool {
        self.backend.borrow().is_live_broker_connected()
    }

    #[func]
    fn global_rooms(&self) -> VarArray {
        let mut arr = VarArray::new();
        if let Some(rooms) = self.backend.borrow().broker_rooms() {
            for (addr, snap) in rooms {
                arr.push(&Self::room_snapshot_to_dict(addr, &snap));
            }
        }
        arr
    }

    #[func]
    fn replay_control_mounted(&self) -> bool {
        self.replay_screen_control.is_some()
    }

    #[func]
    fn replay_set_scan_dir(&mut self, dir: GString) {
        self.ensure_scene_graph();
        self.mount_replay_screen_if_present();
        if let Some(ctrl) = &self.replay_screen_control {
            ctrl.borrow_mut().set_scan_dir(&dir.to_string());
        }
    }

    #[func]
    fn replay_update(&mut self) {
        self.ensure_scene_graph();
        self.mount_replay_screen_if_present();
        if let Some(ctrl) = &self.replay_screen_control {
            let _ = ctrl.borrow_mut().update();
        }
    }

    #[func]
    fn replay_entry_count(&self) -> i64 {
        self.replay_screen_control
            .as_ref()
            .map(|c| c.borrow().entry_count() as i64)
            .unwrap_or(0)
    }

    #[func]
    fn replay_pending_count(&self) -> i64 {
        self.replay_screen_control
            .as_ref()
            .map(|c| c.borrow().pending_count() as i64)
            .unwrap_or(0)
    }

    #[func]
    fn replay_selected_path(&self) -> GString {
        GString::from(self.last_selected_replay_path.as_str())
    }

    #[func]
    fn setup_control_mounted(&self) -> bool {
        self.setup_control.is_some()
    }

    #[func]
    fn setup_state_snapshot(&self) -> VarDictionary {
        if let Some(setup) = &self.setup_control {
            setup.borrow().snapshot_dict()
        } else {
            VarDictionary::new()
        }
    }

    #[func]
    fn setup_create_local_room(&mut self, server_port: i64) -> VarDictionary {
        self.ensure_scene_graph();
        self.mount_setup_control_if_present();
        let port = if server_port > 0 && server_port <= i64::from(u16::MAX) {
            server_port as u16
        } else {
            DEFAULT_LOCAL_SERVER_PORT
        };
        if let Some(setup) = &self.setup_control {
            setup.borrow_mut().create_local_room(port);
            return setup.borrow().snapshot_dict();
        }
        VarDictionary::new()
    }

    #[func]
    fn setup_push_chat_message(&mut self, connection_id: i64, text: GString) {
        self.ensure_scene_graph();
        self.mount_setup_control_if_present();
        if let Some(setup) = &self.setup_control {
            setup
                .borrow_mut()
                .push_chat_message(connection_id.max(0) as u32, text.to_string());
        }
    }

    #[func]
    fn setup_toggle_chat(&mut self, play_slot: bool) {
        self.ensure_scene_graph();
        self.mount_setup_control_if_present();
        let slot = if play_slot {
            ChatButtonSlot::Play
        } else {
            ChatButtonSlot::Setup
        };
        if let Some(setup) = &self.setup_control {
            setup.borrow_mut().toggle_chat(slot);
        }
    }

    #[func]
    fn setup_clear_state(&mut self) {
        self.ensure_scene_graph();
        self.mount_setup_control_if_present();
        if let Some(setup) = &self.setup_control {
            setup.borrow_mut().clear_state();
        }
    }

    #[func]
    fn setup_enable_play_chat_button(&mut self, enabled: bool) {
        self.ensure_scene_graph();
        self.mount_setup_control_if_present();
        if let Some(setup) = &self.setup_control {
            setup.borrow_mut().enable_play_chat_button(enabled);
        }
    }

    /// `ButtonManager` 已绑定原生闭包的 `GraphwarButton` 总数。
    #[func]
    fn button_manager_count(&self) -> i64 {
        self.button_manager
            .as_ref()
            .map(|m| m.wired_button_count() as i64)
            .unwrap_or(0)
    }

    /// 最近一次命令总线分类短名。
    #[func]
    fn last_button_command(&self) -> GString {
        self.last_command.clone()
    }

    /// 从 `user://campaign.save` 读取已通关最高关下标（不存在或解析失败返回 `-1`）。
    #[func]
    fn campaign_current_level(&self) -> i64 {
        LiveCampaignControl::get_current_level_from_disk()
            .map(|n| n as i64)
            .unwrap_or(-1)
    }

    /// 当前最高可玩关卡下标（无存档返回 `0`，否则 `min(current + 1, 20)`）。
    #[func]
    fn campaign_highest_unlocked_level(&self) -> i64 {
        match LiveCampaignControl::get_current_level_from_disk() {
            Some(n) => n.saturating_add(1).min(CAMPAIGN_LEVEL_COUNT - 1) as i64,
            None => 0,
        }
    }

    /// 重新从 `user://campaign.save` 载入并刷新 21 个关卡按钮的 `CanvasItem::set_visible`。
    #[func]
    fn campaign_load_current_level(&mut self) -> i64 {
        self.ensure_scene_graph();
        self.mount_campaign_control_if_present();
        if let Some(ctrl) = &self.campaign_control {
            ctrl.borrow_mut().load_current_level_from_disk();
        }
        self.campaign_current_level()
    }

    /// 单调保存通关记录至 `user://campaign.save`（无尾换行）并刷新 21 个关卡按钮可见性。
    #[func]
    fn campaign_save_current_level(&mut self, level_name: GString) {
        self.ensure_scene_graph();
        self.mount_campaign_control_if_present();
        let name = level_name.to_string();
        if let Some(ctrl) = &self.campaign_control {
            ctrl.borrow_mut().save_current_level_to_disk(&name);
        } else {
            let mut fs = GodotCampaignFileAccess::new();
            let mut noop = GraphwarCampaignControl::new(NoopCampaignNodes);
            noop.save_current_level(&name, &mut fs);
        }
    }

    /// 隔离路径读取测试口：使用与 `user://campaign.save` 完全相同的原版读路径读取 `path`。
    #[func]
    fn campaign_read_level_at(&self, path: GString) -> i64 {
        let mut fs = GodotCampaignFileAccess::with_path(path.to_string());
        GraphwarCampaignControl::get_current_level(&mut fs)
            .map(|n| n as i64)
            .unwrap_or(-1)
    }

    /// 隔离路径写入测试口：使用与 `user://campaign.save` 完全相同的原版单调写路径写入 `path`。
    #[func]
    fn campaign_save_level_at(&mut self, path: GString, level_name: GString) {
        self.ensure_scene_graph();
        self.mount_campaign_control_if_present();
        let mut fs = GodotCampaignFileAccess::with_path(path.to_string());
        let name = level_name.to_string();
        if let Some(ctrl) = &self.campaign_control {
            ctrl.borrow_mut().save_current_level(&name, &mut fs);
        } else {
            let mut noop = GraphwarCampaignControl::new(NoopCampaignNodes);
            noop.save_current_level(&name, &mut fs);
        }
    }

    /// 当前选中的战役关卡键（如 `"level_0"`；未选中返回空串）。
    #[func]
    fn campaign_selected_level(&self) -> GString {
        GString::from(self.control_state.selected_level.as_deref().unwrap_or(""))
    }

    /// 当前选中的战役关卡下标（未选中或非法键返回 `-1`）。
    #[func]
    fn campaign_selected_level_index(&self) -> i64 {
        self.control_state
            .selected_level
            .as_deref()
            .and_then(GraphwarCampaignControl::get_level_as_int)
            .map(|n| n as i64)
            .unwrap_or(-1)
    }

    /// 按原版规则直接填充 `JoinLevelPopUp`（供诊断或外部测试调用）。
    #[func]
    fn populate_join_level_popup(&mut self, level_key: GString) -> bool {
        self.ensure_scene_graph();
        populate_join_level_popup_nodes(
            &self.screens,
            &self.texture_loader,
            &level_key.to_string(),
        )
    }

    /// 上一帧客户端对局状态的 1 字节编码（`0..=7` 对应 8 态，`8` 表示 `Option::None`）。
    #[func]
    fn previous_game_state_raw(&self) -> i64 {
        encode_optional_game_state(self.control_state.previous_game_state) as i64
    }

    /// `call_deferred` 的方法名流水（顺序 = 原版的先后：`call_deferred` 先于 `set_visible`）。
    #[func]
    fn deferred_log(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for method in self.deferred_log.iter() {
            out.push(method);
        }
        out
    }

    /// `GraphwarRootNode.log(String)` —— 原版 5 份平台桥 `.gd` 在**桌面分支**上调用的唯一一行。
    ///
    /// 档位：**观测**（方法存在 + 1 个参数）：注册块在 `0x3b7328`
    /// （`lea 0x1bdb95("log"), len=3` 与 `lea 0x19e490("GraphwarRootNode"), len=0x10` 同块，
    /// `mov $1,%r8d` + `push $1` ⇒ 1 个参数），ptrcall `0x3b6010` / call_func `0x3b6340`；
    /// 原版 `.gd` 侧共 **20 处** `root.log("…")`（5 份文件）。
    ///
    /// 方法体 = **推断**：落点是 [`GraphwarLogger::log`]（`GraphwarLogger` 的
    /// `Rc<RefCell<_>>` 在 `<GraphwarRootNode as INode>::init` 里建，`docs/16` §30.5）。
    /// 缺的证据：x86 侧没把 body 与 arm64 `0x45bc5c` 对上（只拿到注册回调）。
    /// 出口（原版 `tiny_http` 端点 + 报文格式）= **未知** ⇒ 这里**不猜**：不打印、不开端口。
    #[func]
    fn log(&mut self, message: GString) {
        // 原版 `GraphwarLogger::log` 收 `OsString`（arm64 `0x45bc5c` 的
        // `RawVec<OsString>::grow_one`）；Godot 侧一律 String，按"一行一条"落缓冲。
        self.logger.log(message.to_string());
    }

    /// `log()` 收到几行（观测点。出口未知 ⇒ 只能从缓冲读）。
    #[func]
    fn log_count(&self) -> i64 {
        self.logger.pending() as i64
    }

    /// 取走日志缓冲（`GraphwarLogger::process` 的"取走并清空"那一半语义）。
    #[func]
    fn log_take(&mut self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for line in self.logger.process() {
            out.push(&GString::from(line.as_str()));
        }
        out
    }

    /// `Ad_holder` 在不在（**推断**它是个 `GraphwarAdSwitch`）。
    #[func]
    fn ad_holder_present(&self) -> bool {
        self.ad_holder.is_some()
    }

    /// 转发给 `Ad_holder`：`are_ads_enabled()` = `!owned`。
    #[func]
    fn ads_enabled(&mut self) -> bool {
        self.ensure_scene_graph();
        match self.ad_holder.clone() {
            Some(holder) => holder.bind().are_ads_enabled(),
            // 没有 Ad_holder ⇒ 广告不可用（原版 `0x3af850` 一开头 `test rbx,rbx; je` 就返回）
            None => false,
        }
    }

    /// `GraphwarRootNode::purchase_confirmed()`：解锁玩家外观提交与遮罩块，并将 `Ad_holder` 置 `owned = true`。
    ///
    /// 返回写完之后 `are_ads_enabled()` 的值（买断 ⇒ 关广告 ⇒ `false`）。
    #[func]
    fn purchase_confirmed(&mut self) -> bool {
        self.ensure_scene_graph();
        if let Some(psc) = &self.player_screen_control {
            psc.borrow().unlock();
        }
        self.player_config.borrow_mut().unlock();
        let Some(mut holder) = self.ad_holder.clone() else {
            return self.ads_enabled();
        };
        holder.bind_mut().write_owned(true);
        self.ads_enabled()
    }

    /// `GraphwarRootNode::purchase_denied()`：锁定玩家外观提交与遮罩块，并将 `Ad_holder` 置 `owned = false`。
    #[func]
    fn purchase_denied(&mut self) -> bool {
        self.ensure_scene_graph();
        if let Some(psc) = &self.player_screen_control {
            psc.borrow().lock();
        }
        self.player_config.borrow_mut().lock();
        let Some(mut holder) = self.ad_holder.clone() else {
            return self.ads_enabled();
        };
        holder.bind_mut().write_owned(false);
        self.ads_enabled()
    }

    /// `GraphwarRootNode::purchase_pending()`：显示 `PendingBlock` 并锁定外观提交。
    #[func]
    fn purchase_pending(&mut self) {
        self.ensure_scene_graph();
        if let Some(psc) = &self.player_screen_control {
            psc.borrow().pending();
        }
        self.player_config.borrow_mut().lock();
    }

    /// 当前共享玩家档案的名字（供未迁回 Rust 的 GDScript 屏读取）。
    #[func]
    fn player_config_name(&self) -> GString {
        GString::from(self.player_config.borrow().name.as_str())
    }

    /// 当前共享玩家档案的皮肤名。
    #[func]
    fn player_config_skin(&self) -> GString {
        GString::from(self.player_config.borrow().skin.as_str())
    }

    /// 当前共享玩家档案的脸名。
    #[func]
    fn player_config_face(&self) -> GString {
        GString::from(self.player_config.borrow().face.as_str())
    }

    /// 当前共享玩家档案的帽子名。
    #[func]
    fn player_config_hat(&self) -> GString {
        GString::from(self.player_config.borrow().hat.as_str())
    }

    /// 当前共享玩家档案的静音状态。
    #[func]
    fn player_config_muted(&self) -> bool {
        self.player_config.borrow().muted
    }

    /// 当前共享玩家档案的变更计数器。
    #[func]
    fn player_config_change_counter(&self) -> i64 {
        self.player_config.borrow().change_counter as i64
    }

    /// 当前共享玩家档案是否允许提交外观选择。
    #[func]
    fn player_config_selection_unlocked(&self) -> bool {
        self.player_config.borrow().selection_unlocked
    }

    /// 更新共享玩家档案的静音状态，写盘 `user://player.config`，并同步总线与 `MuteButton`。
    #[func]
    fn set_player_config_muted(&mut self, muted: bool) -> bool {
        let mut file = GodotPlayerConfigFile::default();
        self.player_config.borrow_mut().set_muted(muted, &mut file);
        self.apply_mute_state(muted);
        muted
    }

    /// 重新从 `user://player.config` 加载共享玩家档案，并同步 `PlayerNameLineEdit`、网格底图与静音态。
    #[func]
    fn reload_player_config(&mut self) {
        let mut cfg_file = GodotPlayerConfigFile::default();
        let mut cfg_env = GodotPlayerConfigEnv;
        let fresh = GraphwarPlayerConfig::new(&mut cfg_file, &mut cfg_env);
        let (name, saved_skin, muted) = {
            let mut cfg = self.player_config.borrow_mut();
            let next_counter = cfg.change_counter.wrapping_add(1);
            *cfg = fresh;
            cfg.change_counter = next_counter;
            (cfg.name.clone(), cfg.saved_skin.clone(), cfg.muted)
        };
        let self_node = self.to_gd().upcast::<Node>();
        if let Some(mut edit) =
            GraphwarNodes::get_node_by_name_rec::<LineEdit>(self_node, NODE_NAME_EDIT)
        {
            edit.set_text(&GString::from(name.as_str()));
        }
        if let Some(psc) = &self.player_screen_control {
            let loader = self.texture_loader.borrow();
            psc.borrow().update_buttons_background(&saved_skin, &loader);
        }
        self.apply_mute_state(muted);
    }

    /// 剥离可选资产目录前缀并返回短名（空串返回 `None`）。
    fn strip_asset_prefix<'a>(raw: &'a str, prefix: &str) -> Option<&'a str> {
        let trimmed = raw.trim();
        if trimmed.is_empty() {
            return None;
        }
        let short = trimmed.strip_prefix(prefix).unwrap_or(trimmed);
        if short.is_empty() {
            None
        } else {
            Some(short)
        }
    }

    fn sound_slot_hex_label(slot: SoundSlot) -> String {
        format!("0x{:02x}", slot.offset())
    }

    fn dict_i64(dict: &VarDictionary, key: &str, default: i64) -> i64 {
        dict.get(key)
            .and_then(|v| v.try_to::<i64>().ok())
            .unwrap_or(default)
    }

    fn dict_bool(dict: &VarDictionary, key: &str, default: bool) -> bool {
        dict.get(key)
            .and_then(|v| v.try_to::<bool>().ok())
            .unwrap_or(default)
    }

    fn dict_string(dict: &VarDictionary, key: &str) -> String {
        dict.get(key)
            .and_then(|v| v.try_to::<GString>().ok())
            .map(|s| s.to_string())
            .unwrap_or_default()
    }

    fn dict_color_rgb(dict: &VarDictionary, key: &str) -> Option<[u8; 3]> {
        let c = dict.get(key)?.try_to::<Color>().ok()?;
        Some([
            (c.r * 255.0).round().clamp(0.0, 255.0) as u8,
            (c.g * 255.0).round().clamp(0.0, 255.0) as u8,
            (c.b * 255.0).round().clamp(0.0, 255.0) as u8,
        ])
    }

    // -----------------------------------------------------------------------
    // Wave 3 Batch 3B：实时 `GodotPlayScreenHost` + `GodotEndGamePopUpHost` 入口
    // -----------------------------------------------------------------------

    /// `GodotPlayScreenHost` 是否已在真场景树中挂载。
    #[func]
    fn play_screen_control_mounted(&self) -> bool {
        self.play_screen_control.is_some()
    }

    /// 切换 5 个对局/回放布局节点的可见性（直接走 `CanvasItem::set_visible`）。
    #[func]
    fn play_screen_set_replay_buttons(&mut self, replay: bool) -> i64 {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        let Some(psc) = &self.play_screen_control else {
            return 0;
        };
        psc.borrow_mut().set_replay_buttons(replay) as i64
    }

    /// 对局屏当前名字显示开关态（原版初值 `true`）。
    #[func]
    fn play_screen_show_names(&self) -> bool {
        self.play_screen_control
            .as_ref()
            .map(|p| p.borrow().show_names())
            .unwrap_or(true)
    }

    /// 对局屏当前二态函数历史开关态（原版初值 `false`）。
    #[func]
    fn play_screen_view_functions(&self) -> bool {
        self.play_screen_control
            .as_ref()
            .map(|p| p.borrow().view_functions())
            .unwrap_or(false)
    }

    /// 清空 `ViewFunctionsLabel` 并复位状态脏位（新开局/退出对局时调用）。
    #[func]
    fn play_screen_clear_state(&mut self) {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().reset_for_match();
        }
    }

    /// 标记函数信息/开火事件脏位，触发 `ViewFunctionsLabel` 刷新。
    #[func]
    fn play_screen_on_function_event(&mut self) {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().on_function_event();
        }
    }

    /// 驱动实时 `GraphwarPlayScreenControl::process` 四段同步：
    /// A `TimerLabel`（含 5 空格空白）、B `ViewFunctionsLabel`（二态 + 逆序历史）、
    /// C `PlayPauseButton`（暂停哨兵图标）、D `YButton`（微分方程模式启用）。
    #[func]
    fn play_screen_sync_widgets(&mut self, state: VarDictionary) -> VarDictionary {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        let mut out = VarDictionary::new();
        let Some(psc) = &self.play_screen_control else {
            out.set("ran", false);
            return out;
        };

        let end_raw = Self::dict_i64(&state, "end_of_turn_tick", -1);
        let limit_raw = Self::dict_i64(&state, "turn_limit", -1);
        let mut snap = PlayScreenFrameSnapshot {
            has_game_client: Self::dict_bool(&state, "has_game_client", true),
            now_tick: Self::dict_i64(&state, "now_tick", 0).max(0) as u32,
            end_of_turn_tick: (end_raw >= 0).then_some(end_raw as u32),
            turn_limit: (limit_raw >= 0).then_some(limit_raw as u32),
            turn_count: Self::dict_i64(&state, "turn_count", 0).max(0) as u32,
            game_state: Self::dict_i64(&state, "game_state", 2).clamp(0, 255) as u8,
            function_mode: Self::dict_i64(&state, "function_mode", 0).clamp(0, 255) as u8,
            tick_override_nanos: Self::dict_i64(&state, "tick_override_nanos", 0).max(0) as u32,
            pending: Vec::new(),
            player_names: HashMap::new(),
            player_colors: HashMap::new(),
            history: Vec::new(),
        };

        if let Some(arr) = state
            .get("pending_entries")
            .and_then(|v| v.try_to::<VarArray>().ok())
        {
            for item in arr.iter_shared() {
                if let Ok(d) = item.try_to::<VarDictionary>() {
                    let soldier_id = Self::dict_i64(&d, "soldier_id", 0).max(0) as u32;
                    let player_id = Self::dict_i64(&d, "player_id", soldier_id as i64).max(0) as u32;
                    let name = Self::dict_string(&d, "name");
                    let text = Self::dict_string(&d, "text");
                    if !name.is_empty() {
                        snap.player_names.insert(player_id, name);
                    }
                    if let Some(rgb) = Self::dict_color_rgb(&d, "color") {
                        snap.player_colors.insert(player_id, rgb);
                    }
                    snap.pending.push(PendingFunctionEntry {
                        soldier_id,
                        player_id,
                        text,
                    });
                }
            }
        }

        if let Some(arr) = state
            .get("history_entries")
            .and_then(|v| v.try_to::<VarArray>().ok())
        {
            for item in arr.iter_shared() {
                if let Ok(d) = item.try_to::<VarDictionary>() {
                    let soldier_id = Self::dict_i64(&d, "soldier_id", 0).max(0) as u32;
                    let player_id = Self::dict_i64(&d, "player_id", 0).max(0) as u32;
                    let name = Self::dict_string(&d, "name");
                    let text = Self::dict_string(&d, "text");
                    if !name.is_empty() {
                        snap.player_names.insert(player_id, name);
                    }
                    if let Some(rgb) = Self::dict_color_rgb(&d, "color") {
                        snap.player_colors.insert(player_id, rgb);
                    }
                    snap.history.push(FunctionData {
                        soldier_id,
                        player_id,
                        text,
                    });
                }
            }
        }

        let report = psc.borrow_mut().process_snapshot(&snap);
        out.set("ran", report.ran);
        out.set(
            "timer_text",
            &GString::from(report.timer_text.as_deref().unwrap_or("")),
        );
        out.set("view_functions_refreshed", report.view_functions_refreshed);
        out.set(
            "pending_entries_appended",
            report.pending_entries_appended as i64,
        );
        out.set(
            "history_entries_appended",
            report.history_entries_appended as i64,
        );
        out.set(
            "play_pause_paused",
            matches!(report.play_pause_icon_updated, Some(PlayPauseIcon::Play)),
        );
        out.set(
            "y_button_disabled",
            psc.borrow().y_button.is_disabled(),
        );
        out
    }

    /// 胜方字节真值表（直接转发至 `crate::turnstate::winner_byte`：`0`=Team1、`1`=Team2、`2`=Tie）。
    #[func]
    fn end_game_winner_byte(
        &self,
        team1_alive: bool,
        team2_alive: bool,
        turn_limit_set: bool,
    ) -> i64 {
        i64::from(crate::turnstate::winner_byte(
            team1_alive,
            team2_alive,
            turn_limit_set,
        ))
    }

    /// 驱动实时 `GodotEndGamePopUpHost` 填充 `EndGamePopUp` 节点树：
    /// 重置 1..=10 槽、写入胜负横幅（含旁观/回放空串）、填充胜方玩家或靶子兜底或平局 `empty_set.svg`。
    #[func]
    fn update_end_game_pop_up(&mut self, payload: VarDictionary) -> VarDictionary {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        let mut out = VarDictionary::new();
        let Some(psc) = &self.play_screen_control else {
            out.set("ok", false);
            return out;
        };
        if psc.borrow().end_game_pop_up.is_none() {
            if let Some(popup) = self.screens.get(Screen::EndGamePopUp.name()).cloned() {
                psc.borrow_mut().set_end_game_pop_up(popup);
            }
        }

        let winner_byte = Self::dict_i64(&payload, "winner_byte", 2).clamp(0, 2) as u8;
        let overview = TeamOverview {
            has_local_team1: Self::dict_bool(&payload, "has_local_team1", false),
            has_local_team2: Self::dict_bool(&payload, "has_local_team2", false),
            team1_on_turn: Self::dict_bool(&payload, "team1_on_turn", false),
            team2_on_turn: Self::dict_bool(&payload, "team2_on_turn", false),
        };

        let mut players: Vec<u32> = Vec::new();
        let mut positions: Vec<u32> = Vec::new();
        let mut teams: HashMap<u32, u8> = HashMap::new();
        let mut looks: HashMap<u32, (String, String, String)> = HashMap::new();

        if let Some(arr) = payload
            .get("players")
            .and_then(|v| v.try_to::<VarArray>().ok())
        {
            for (idx, item) in arr.iter_shared().enumerate() {
                if let Ok(d) = item.try_to::<VarDictionary>() {
                    let id = Self::dict_i64(&d, "id", (idx as i64) + 1).max(0) as u32;
                    let team = Self::dict_i64(&d, "team", -1);
                    players.push(id);
                    if team == 0 || team == 1 {
                        teams.insert(id, team as u8);
                    }
                    looks.insert(
                        id,
                        (
                            Self::dict_string(&d, "skin"),
                            Self::dict_string(&d, "face"),
                            Self::dict_string(&d, "hat"),
                        ),
                    );
                }
            }
        }

        if let Some(arr) = payload
            .get("positions")
            .and_then(|v| v.try_to::<VarArray>().ok())
        {
            for (idx, item) in arr.iter_shared().enumerate() {
                if let Ok(d) = item.try_to::<VarDictionary>() {
                    let id = Self::dict_i64(&d, "id", 1000 + idx as i64).max(0) as u32;
                    let team = Self::dict_i64(&d, "team", -1);
                    positions.push(id);
                    if team == 0 || team == 1 {
                        teams.insert(id, team as u8);
                    }
                    looks.entry(id).or_insert_with(|| {
                        (
                            Self::dict_string(&d, "skin"),
                            Self::dict_string(&d, "face"),
                            Self::dict_string(&d, "hat"),
                        )
                    });
                }
            }
        }

        let loader = self.texture_loader.borrow();
        let result = psc.borrow().update_end_game_pop_up(
            overview,
            winner_byte,
            players,
            positions,
            teams,
            |kind, entity_id| {
                let (skin, face, hat) = looks.get(&entity_id)?;
                match kind {
                    VictoryTextureKind::Skin => {
                        let short = Self::strip_asset_prefix(skin, "skins/")?;
                        loader.get_skin_texture(short)
                    }
                    VictoryTextureKind::Face => {
                        let short = Self::strip_asset_prefix(face, "faces/")?;
                        loader.get_face_texture(short)
                    }
                    VictoryTextureKind::Hat => {
                        let short = Self::strip_asset_prefix(hat, "hats/")?;
                        loader.get_hat_texture(short)
                    }
                }
            },
        );
        drop(loader);

        if let Some(res) = result {
            out.set("ok", true);
            out.set("team_text", &GString::from(res.team_text));
            out.set("self_text", &GString::from(res.self_text));
            out.set("slots_reset", res.slots_reset as i64);
            out.set("victory_icons_count", res.victory_icons_added.len() as i64);
            out.set("used_position_fallback", res.used_position_fallback);
            out.set("tie_icon_added", res.tie_icon_added);
        } else {
            out.set("ok", false);
        }
        out
    }

    // -----------------------------------------------------------------------
    // Wave 3 Batch 3B：实时 `GodotAudioControl` 入口
    // -----------------------------------------------------------------------

    /// `GodotAudioControl` 是否已在真场景树中挂载。
    #[func]
    fn audio_control_mounted(&self) -> bool {
        self.audio_control.is_some()
    }

    /// 缺失的原版音频资源列表（全齐时为空数组）。
    #[func]
    fn audio_missing_assets(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        if let Some(audio) = &self.audio_control {
            for p in audio.borrow().missing_assets() {
                out.push(&GString::from(p.as_str()));
            }
        }
        out
    }

    /// 成功载入的原版音频资产总数（5 槽 MP3 + `humm.wav` = 6）。
    #[func]
    fn audio_loaded_count(&self) -> i64 {
        self.audio_control
            .as_ref()
            .map(|a| a.borrow().loaded_asset_count() as i64)
            .unwrap_or(0)
    }

    /// 5 个静态音量资源槽的元数据与加载状态。
    #[func]
    fn audio_slot_info(&self) -> VarArray {
        let mut arr = VarArray::new();
        let audio_ref = self.audio_control.as_ref().map(|a| a.borrow());
        for slot in SoundSlot::ALL {
            let mut d = VarDictionary::new();
            let label = Self::sound_slot_hex_label(slot);
            d.set("slot", &GString::from(label.as_str()));
            d.set("offset", slot.offset() as i64);
            d.set("path", &GString::from(slot.path()));
            d.set("volume_db", slot.volume_db() as f64);
            d.set(
                "loaded",
                audio_ref.as_ref().is_some_and(|a| a.slot_loaded(slot)),
            );
            arr.push(&d);
        }
        arr
    }

    /// `humm.wav` 流式生成器常数与加载状态。
    #[func]
    fn audio_humm_config(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        d.set("path", &GString::from(SFX_HUMM));
        d.set("master_bus", &GString::from(MASTER_BUS));
        d.set("mix_rate", HUM_MIX_RATE as f64);
        d.set("buffer_length", HUM_BUFFER_LENGTH as f64);
        d.set("pcm_full_scale", PCM_FULL_SCALE as f64);
        d.set(
            "frames_per_buffer",
            GraphwarAudioControl::hum_frames_per_buffer() as i64,
        );
        if let Some(audio) = &self.audio_control {
            let a = audio.borrow();
            d.set("loaded", a.humm_loaded());
            d.set("samples", a.humm_sample_count() as i64);
        } else {
            d.set("loaded", false);
            d.set("samples", 0i64);
        }
        d
    }

    /// 触发 `effect_info_event`（4 臂落 3 槽，音量 `-15.0 dB`），若已到期立即驱动播放。
    #[func]
    fn audio_effect_info_event(&mut self, kind: i64, start_tick: i64) -> VarDictionary {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        let mut d = VarDictionary::new();
        let Some(audio) = &self.audio_control else {
            d.set("ok", false);
            return d;
        };
        let tick_u32 = start_tick.max(0) as u32;
        let data = audio
            .borrow_mut()
            .effect_info_event(kind.clamp(0, 255) as u8, tick_u32);
        let loaded = audio.borrow().slot_loaded(data.slot);
        if tick_u32 <= self.audio_tick {
            self.pump_audio_frame();
        }
        let label = Self::sound_slot_hex_label(data.slot);
        d.set("ok", loaded);
        d.set("slot", &GString::from(label.as_str()));
        d.set("path", &GString::from(data.path()));
        d.set("volume_db", data.volume_db() as f64);
        d.set("start_tick", data.value as i64);
        d
    }

    /// 触发 `soldier_info_event`（`pop.mp3`，`0.0 dB`）。
    #[func]
    fn audio_soldier_info_event(&mut self) -> VarDictionary {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        let mut d = VarDictionary::new();
        let Some(audio) = &self.audio_control else {
            d.set("ok", false);
            return d;
        };
        let data = audio.borrow_mut().soldier_info_event();
        let loaded = audio.borrow().slot_loaded(data.slot);
        self.pump_audio_frame();
        let label = Self::sound_slot_hex_label(data.slot);
        d.set("ok", loaded);
        d.set("slot", &GString::from(label.as_str()));
        d.set("path", &GString::from(data.path()));
        d.set("volume_db", data.volume_db() as f64);
        d
    }

    /// 触发 `entity_removed_event`（`unpop.mp3`，`-5.0 dB`）。
    #[func]
    fn audio_entity_removed_event(&mut self) -> VarDictionary {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        let mut d = VarDictionary::new();
        let Some(audio) = &self.audio_control else {
            d.set("ok", false);
            return d;
        };
        let data = audio.borrow_mut().entity_removed_event();
        let loaded = audio.borrow().slot_loaded(data.slot);
        self.pump_audio_frame();
        let label = Self::sound_slot_hex_label(data.slot);
        d.set("ok", loaded);
        d.set("slot", &GString::from(label.as_str()));
        d.set("path", &GString::from(data.path()));
        d.set("volume_db", data.volume_db() as f64);
        d
    }

    /// 触发 `game_state_event`（`state == 1` 时清空待播队列并释放播放器）。
    #[func]
    fn audio_game_state_event(&mut self, state: i64) -> i64 {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        let Some(audio) = &self.audio_control else {
            return 0;
        };
        audio.borrow_mut().game_state_event(state.clamp(0, 255) as u8) as i64
    }

    /// 设置用户静音（更新 `MuteButton` 图标并同步 Master 总线为 `muted | hidden_muted`）。
    #[func]
    fn audio_set_muted(&mut self, muted: bool) -> bool {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_muted(muted)
        } else {
            self.apply_mute_state(muted);
            muted
        }
    }

    /// 设置隐式静音（仅同步 Master 总线为 `muted | hidden_muted`，绝不改动 `MuteButton` 图标）。
    #[func]
    fn audio_set_hidden_muted(&mut self, hidden: bool) -> bool {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_hidden_muted(hidden)
        } else {
            hidden
        }
    }

    /// 读取用户静音标志。
    #[func]
    fn audio_is_muted(&self) -> bool {
        self.audio_control
            .as_ref()
            .map(|a| a.borrow().core.muted)
            .unwrap_or_else(|| self.player_config.borrow().muted)
    }

    /// 读取隐式静音标志。
    #[func]
    fn audio_is_hidden_muted(&self) -> bool {
        self.audio_control
            .as_ref()
            .map(|a| a.borrow().core.hidden_muted)
            .unwrap_or(false)
    }

    /// 读取有效静音（`muted | hidden_muted`）。
    #[func]
    fn audio_effective_muted(&self) -> bool {
        self.audio_control
            .as_ref()
            .map(|a| a.borrow().core.effective_mute())
            .unwrap_or_else(|| self.player_config.borrow().muted)
    }

    /// 注册一条活跃飞行弹道以驱动 `humm.wav` 音高调制流式合成器。
    #[func]
    fn audio_start_humm_trajectory(
        &mut self,
        id: i64,
        active_tick: i64,
        points: PackedVector2Array,
    ) {
        self.ensure_scene_graph();
        self.mount_audio_control_if_present();
        let fid = id.max(0) as u32;
        let atick = active_tick.max(0) as u32;
        let pts: Vec<(f64, f64)> = points
            .as_slice()
            .iter()
            .map(|p| (f64::from(p.x), f64::from(p.y)))
            .collect();
        self.manual_audio_functions.retain(|f| f.id != fid);
        self.manual_audio_functions.push(ActiveFunctionSnapshot {
            id: fid,
            active_tick: atick,
            points: pts,
        });
        if self.audio_tick <= atick {
            self.audio_tick = atick.saturating_add(1);
        }
        self.pump_audio_frame();
    }

    /// 清除所有活跃 `humm` 弹道并释放对应生成器节点。
    #[func]
    fn audio_clear_humm_trajectories(&mut self) {
        self.audio_active_functions.clear();
        self.manual_audio_functions.clear();
        self.audio_tick_override_nanos = 0;
        self.pump_audio_frame();
    }

    /// 停止并释放所有活跃的一次性音效与 `humm` 播放器。
    #[func]
    fn audio_stop_all(&mut self) {
        self.audio_active_functions.clear();
        self.manual_audio_functions.clear();
        self.audio_tick_override_nanos = 0;
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().stop_all();
        }
    }

    /// 诊断：读取已触发事件音效日志。
    #[func]
    fn audio_played_log(&self) -> VarArray {
        let mut arr = VarArray::new();
        if let Some(audio) = &self.audio_control {
            for rec in audio.borrow().played_log() {
                let mut d = VarDictionary::new();
                let label = Self::sound_slot_hex_label(rec.slot);
                d.set("slot", &GString::from(label.as_str()));
                d.set("path", &GString::from(rec.slot.path()));
                d.set("event", &GString::from(rec.event));
                d.set("start_tick", rec.start_tick as i64);
                d.set("volume_db", rec.volume_db as f64);
                d.set("loaded", rec.loaded);
                arr.push(&d);
            }
        }
        arr
    }

    /// 清空事件音效诊断日志。
    #[func]
    fn audio_clear_played_log(&mut self) {
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().clear_played_log();
        }
    }

    /// 诊断：读取当前挂载在场景树上的活跃 `AudioStreamPlayer` 的真实 `(slot, volume_db)`。
    #[func]
    fn audio_active_player_volumes(&self) -> VarArray {
        let mut arr = VarArray::new();
        if let Some(audio) = &self.audio_control {
            for (slot, db) in audio.borrow().active_effect_player_volumes() {
                let mut d = VarDictionary::new();
                let label = Self::sound_slot_hex_label(slot);
                d.set("slot", &GString::from(label.as_str()));
                d.set("volume_db", db as f64);
                arr.push(&d);
            }
        }
        arr
    }

    /// 诊断：在隔离空父节点上探测指定资产目录缺失的音频列表（验证缺资产静默降级不崩）。
    #[func]
    fn audio_probe_missing_assets(&self, bogus_assets_root: GString) -> PackedStringArray {
        let dummy = Node::new_alloc();
        let probe = GodotAudioControl::new(dummy.clone(), Some(&bogus_assets_root.to_string()));
        let mut out = PackedStringArray::new();
        for p in probe.missing_assets() {
            out.push(&GString::from(p.as_str()));
        }
        drop(probe);
        dummy.free();
        out
    }

    /// 模块容器里有多少个**槽**（`graphwar_module_container::MODULES`，25 个模块类型）。
    #[func]
    fn manager_slot_count(&self) -> i64 {
        MODULES.len() as i64
    }

    /// 最大的一处注册点注册了多少个 manager（`GraphwarGameClient::new` = 22）。
    #[func]
    fn manager_registration_count(&self) -> i64 {
        MANAGER_REGISTRATION_COUNT as i64
    }

    // -----------------------------------------------------------------------
    // §42：容器真装配的观测口（全部走 `TypeId`，没有一处读 `+0xNN`）
    // -----------------------------------------------------------------------

    /// 容器装好了吗（`build_scene_graph` / `_ready` 会做）。
    #[func]
    fn wiring_done(&mut self) -> bool {
        self.ensure_scene_graph();
        self.wiring.is_some()
    }

    /// 容器里现在有几个模块（= `HashMap::len`，原版 `get_module` 的空表快路径就是它）。
    ///
    /// ⚠️ 这只是**一个数**：验收要按类型逐条断言，见
    /// [`GraphwarRootNode::container_has_module`]。
    #[func]
    fn container_module_count(&mut self) -> i64 {
        self.ensure_scene_graph();
        match self.wiring.as_ref() {
            Some(w) => w.len() as i64,
            None => -1,
        }
    }

    /// **按类型**查在不在容器里（名字 → `TypeId` → `contains::<M>()`）。
    ///
    /// 名字是原版类型名（`graphwar_module_container::MODULES` 的原文）；未知名字一律 `false`。
    /// 这一条**不是**按数量判的：`container_has_module("GraphwarBanList")` 在装了 3 个之后
    /// 仍然是 `false`（那 22 型只有占位槽，容器里没有键）。
    #[func]
    fn container_has_module(&mut self, type_name: GString) -> bool {
        self.ensure_scene_graph();
        match self.wiring.as_ref() {
            Some(w) => w.has_name(&type_name.to_string()),
            None => false,
        }
    }

    /// 按类型查**成立**的那几个名字，顺序 = **原版注册序**（`docs/16-client.md` §41.2 的
    /// 22 条：`GraphwarTickHandler` → … → `GraphwarRankManager`）。
    #[func]
    fn container_module_names(&mut self) -> PackedStringArray {
        self.ensure_scene_graph();
        let mut out = PackedStringArray::new();
        if let Some(w) = self.wiring.as_ref() {
            for name in w.registered_names() {
                out.push(&GString::from(name));
            }
        }
        out
    }

    /// 按类型查成立的个数（[`GraphwarRootNode::container_module_count`] 的**类型版**）。
    #[func]
    fn wired_manager_count(&mut self) -> i64 {
        self.ensure_scene_graph();
        match self.wiring.as_ref() {
            Some(w) => w.registered().len() as i64,
            None => -1,
        }
    }

    /// **取回 `GameStateManager` 再读一次**（证明 `get_module` 拿到的是活对象，不是"表里有个键"）。
    ///
    /// 返回 `Match::soldiers.len()`；容器里没有这一型 ⇒ `-1`。
    #[func]
    fn container_game_state_soldiers(&mut self) -> i64 {
        self.ensure_scene_graph();
        let Some(w) = self.wiring.as_ref() else {
            return -1;
        };
        match w.game_state() {
            Some(game) => game.borrow().soldiers.len() as i64,
            None => -1,
        }
    }

    /// 取回 `TurnManager`，读某个玩家的士兵数（`player_id` 不存在 ⇒ `-1`）。
    ///
    /// 原版的 `TurnManager` 是 `player_id → {Vec<soldier_id>, 游标}`（`0x463f27`–`0x463fa6`
    /// 那张表，`docs/98` §1.1）；这个口子读的就是那张表的长度。
    #[func]
    fn container_turn_manager_soldiers(&mut self, player_id: i64) -> i64 {
        self.ensure_scene_graph();
        let Some(w) = self.wiring.as_ref() else {
            return -1;
        };
        let Some(turns) = w.turn_manager() else {
            return -1;
        };
        let turns = turns.borrow();
        match turns.player(player_id) {
            Some(entry) => entry.turns.len() as i64,
            None => -1,
        }
    }

    /// 取回 `PlayerManager`，读 `player_id → connection_id` 那张表的行数。
    #[func]
    fn container_player_manager_players(&mut self) -> i64 {
        self.ensure_scene_graph();
        let Some(w) = self.wiring.as_ref() else {
            return -1;
        };
        match w.player_manager() {
            Some(players) => players.borrow().len() as i64,
            None => -1,
        }
    }

    /// 某个槽位的**复原档位**（四档，按序判断、第一个命中者为准；`docs/16` §47.1）：
    /// `"wired"`（容器 + 事件流 + 最小交互断言）/ `"layout"`（原版字段布局逐字段解出）/
    /// `"assembled"`（容器里是我方复原类型）/ `"stub"`（我方形状，布局未知）。
    /// 另有 `"placeholder"`（原版有这一型，本层没装）/ `"unknown"`（原版 25 型里也没有这名字）。
    ///
    /// 判据是**运行时的**（[`crate::_scaffold::root_wiring::RootWiring::has`]），不是静态表：
    /// 装失败就掉回 `placeholder`。
    #[func]
    fn module_slot_status(&mut self, type_name: GString) -> GString {
        self.ensure_scene_graph();
        let name = type_name.to_string();
        if let Some(which) = Wired::from_type_name(&name) {
            let assembled = self.wiring.as_ref().map(|w| w.has(which)).unwrap_or(false);
            return GString::from(if assembled {
                which.status()
            } else {
                root_wiring::SLOT_PLACEHOLDER
            });
        }
        if root_wiring::is_module_type_name(&name) {
            GString::from(root_wiring::SLOT_PLACEHOLDER)
        } else {
            GString::from(root_wiring::SLOT_UNKNOWN)
        }
    }

    /// **按类型取回**（`get_module::<M>()` 真的 downcast 成功吗）。
    ///
    /// 比 [`GraphwarRootNode::container_has_module`] 强一档：那一支只查
    /// `HashMap::contains_key(&TypeId::of::<M>())`，这一支走完整的取回路径
    /// （`hash_one` → 探测 → `Any::type_id` 比对 → `Rc::downcast`，`docs/02` §22.5）。
    #[func]
    fn container_module_live(&mut self, type_name: GString) -> bool {
        self.ensure_scene_graph();
        match self.wiring.as_ref() {
            Some(w) => w.retrievable_name(&type_name.to_string()),
            None => false,
        }
    }

    /// 22 个槽里"能取回活对象"的个数（[`GraphwarRootNode::container_module_live`] 的计数版）。
    #[func]
    fn container_live_count(&mut self) -> i64 {
        self.ensure_scene_graph();
        match self.wiring.as_ref() {
            Some(w) => Wired::ALL.into_iter().filter(|x| w.retrievable(*x)).count() as i64,
            None => -1,
        }
    }

    /// 22 个槽里"我方有真复原类型"的个数（`docs/16` §41.2 的 17）。
    #[func]
    fn container_real_manager_count(&mut self) -> i64 {
        self.ensure_scene_graph();
        match self.wiring.as_ref() {
            Some(w) => w.real_managers().len() as i64,
            None => -1,
        }
    }

    /// 22 个槽里**容器类型来源为 `SlotKind::Stub`** 的个数（= **5**，`docs/16` §41.2 那批）。
    ///
    /// ⚠️ 这**不是**档位 `stub` 的个数（那个现在是 **1**，只剩 `GraphwarPlanePosManager`）：
    /// 本函数数的是"装配表里标为占位"的槽，档位则是"按证据判到第几档"。两者口径不同，
    /// 2026-11-08 任务 28 起在 `assemble_check.gd` 里已分别断言（四档计数 + `SlotKind` 计数）。
    /// 函数名保留是为了不破坏既有断言；改名留给下一轮与 gd 断言同批做。
    #[func]
    fn container_stub_manager_count(&mut self) -> i64 {
        self.ensure_scene_graph();
        match self.wiring.as_ref() {
            Some(w) => w.stub_managers().len() as i64,
            None => -1,
        }
    }

    /// 这一槽的原版 `size_of::<M>()`（`docs/02` §22.3；**两架构相同**，vtable size 字 − 8）。
    ///
    /// 22 个数按注册序连起来就是 §41.2 那串
    /// `80,120,72,80,80,32,304,40,80,40,80,88,40,80,40,176,80,80,56,80,128,80`（+8 之后）。
    /// 未知名字 ⇒ `-1`。
    #[func]
    fn manager_slot_size(&mut self, type_name: GString) -> i64 {
        match Wired::from_type_name(&type_name.to_string()) {
            Some(w) => w.slot().size as i64,
            None => -1,
        }
    }

    /// 这一槽装的是**我方的哪个类型**（`graphwar_turn_manager::TurnManager` 之类）；
    /// 空占位回 `"—"`；未知名字回空串。
    #[func]
    fn manager_impl_type(&mut self, type_name: GString) -> GString {
        match Wired::from_type_name(&type_name.to_string()) {
            Some(w) => GString::from(w.slot().our_type),
            None => GString::new(),
        }
    }

    /// 本层装了几个 manager（= `Wired::COUNT`，**22** = 原版 `GraphwarGameClient::new`
    /// 的 `add_module` 条数；其中 17 个真类型 + 5 个空占位）。
    #[func]
    fn assembled_manager_total(&self) -> i64 {
        Wired::COUNT as i64
    }

    /// `_ready` 被引擎调到几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.ready_calls
    }

    /// `_process` 被引擎调到几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        self.process_calls
    }

    /// 累计 `set_visible` 写成功多少次。
    #[func]
    fn visibility_write_count(&self) -> i64 {
        self.visibility_writes
    }

    /// 最近一次 `show_screen` 的屏名。
    #[func]
    fn last_queried_screen(&self) -> GString {
        self.last_queried.clone()
    }

    // ------------------------------------------------------------------
    // ⚠️ 下面两个是**我方自造的观测口**（2026-11 任务 19），原版**没有**这两个方法。
    //
    // 为什么必须加：`RootWiring` 是 Rust 结构体，GDScript 只能调 `#[func]`；
    // 在它之前，headless 侧**没有任何办法**触发一次 manager 交互（只能"数个数"）。
    // 它们只做一件事：把 `RootWiring::interaction_selftest`（5 个 manager 各一次
    // 最小交互，写 → 读回）**原样**交给验收脚本，**自己不返回任何常量**。
    //
    // 口径（`docs/16-client.md` §43）：
    // * **只读**：不改变 22 个槽的注册、不碰 `Match` / `TurnManager` / `PlayerManager`
    //   （那三个是别的断言在读的）；动的只有这 5 个 manager 自己表里的固定 id
    //   （`9001..=9003`）与固定坐标，且每次调用末尾把发件箱取走；
    // * **幂等**：连调两次返回**同一串** `名字=值`（验收脚本就是这么比的）；
    // * **不是复原成果**：它证明的是"装配好的对象能交互"，不证明原版行为。
    // ------------------------------------------------------------------

    /// 5 个 manager 的"一次最小交互"结果，每条一个 `"名字=值"`（27 条）。
    ///
    /// 名字与期望值见 `docs/16-client.md` §43 的表；
    /// Rust 侧的同一条断言是 `root_wiring.rs::tests::
    /// one_minimal_interaction_per_manager_reads_back_the_written_value`。
    #[func]
    fn manager_probe_selftest(&mut self) -> PackedStringArray {
        self.ensure_scene_graph();
        match self.wiring.as_ref() {
            Some(w) => {
                let mut out = PackedStringArray::new();
                for line in w.interaction_selftest_strings() {
                    out.push(&GString::from(line.as_str()));
                }
                out
            }
            None => PackedStringArray::new(),
        }
    }

    /// 单条查询：[`GraphwarRootNode::manager_probe_selftest`] 里那个 `"名字=值"` 的**值**。
    ///
    /// 未知名字 ⇒ 空串（不是 `"0"`，也不是 panic）。
    #[func]
    fn manager_probe(&mut self, name: GString) -> GString {
        self.ensure_scene_graph();
        let wanted = name.to_string();
        match self.wiring.as_ref() {
            Some(w) => match w
                .interaction_selftest()
                .into_iter()
                .find(|(k, _)| *k == wanted.as_str())
            {
                Some((_, v)) => GString::from(v.as_str()),
                None => GString::new(),
            },
            None => GString::new(),
        }
    }

    // -----------------------------------------------------------------------
    // Wave 4 Slice 3A：实时 60 Hz Rust 对局/联机/回放运行时控制与观测接口
    // -----------------------------------------------------------------------

    #[func]
    fn live_client_active(&self) -> bool {
        self.live_client.is_some()
    }

    #[func]
    fn live_server_active(&self) -> bool {
        self.embedded_server.is_some()
    }

    #[func]
    fn live_server_port(&self) -> i64 {
        i64::from(self.live_server_port)
    }

    #[func]
    fn live_game_state(&self) -> GString {
        let name = self
            .live_client
            .as_ref()
            .map(|c| c.game_state().as_str())
            .unwrap_or("None");
        GString::from(name)
    }

    #[func]
    fn live_game_state_byte(&self) -> i64 {
        self.live_client
            .as_ref()
            .map(|c| i64::from(c.game_state_byte()))
            .unwrap_or(-1)
    }

    #[func]
    fn live_process_ticks_total(&self) -> i64 {
        self.live_ticks_total
    }

    #[func]
    fn live_backend_process_calls(&self) -> i64 {
        self.backend_process_calls
    }

    #[func]
    fn live_last_disconnect_reason(&self) -> GString {
        GString::from(self.last_disconnect_reason.as_str())
    }

    #[func]
    fn live_state_snapshot(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        let Some(client) = &self.live_client else {
            d.set("active", false);
            return d;
        };
        d.set("active", true);
        d.set("game_state", &GString::from(client.game_state().as_str()));
        d.set("game_state_byte", i64::from(client.game_state_byte()));
        d.set("is_replay", client.is_replay());
        d.set("paused", client.is_paused());
        d.set("tick", i64::from(client.current_tick()));
        d.set("fractional_tick", client.fractional_tick());
        d.set("replay_end_tick", i64::from(client.replay_end_tick()));
        d.set("replay_event_count", client.replay_event_count() as i64);
        d.set("turn_count", i64::from(client.turn_count()));
        d.set(
            "turn_limit",
            client.turn_limit().map(i64::from).unwrap_or(-1),
        );
        d.set(
            "end_of_turn_tick",
            client.end_of_turn_tick().map(i64::from).unwrap_or(-1),
        );
        d.set("room_name", &GString::from(client.room_name().as_str()));
        d.set("locked", client.is_locked());
        d.set("axis_mode", i64::from(client.axis_mode().as_u8()));
        d.set("function_mode", i64::from(client.function_mode().as_u8()));
        d.set("turn_mode", i64::from(client.turn_mode().as_u8()));
        d.set("time_mode", i64::from(client.time_mode().as_u8()));
        d.set(
            "connection_id",
            client.local_connection_id.map(i64::from).unwrap_or(-1),
        );
        d.set("winner_byte", i64::from(client.winner_byte()));
        d.set("mirror_x", client.mirror_x());
        d.set("frames_sent", client.frames_sent as i64);
        d.set("frames_received", client.frames_received as i64);
        d.set("server_port", i64::from(self.live_server_port));
        d.set("can_fire", client.active_local_human_turn().is_some());
        d.set("state_sync_count", client.state_sync_progress() as i64);
        d.set(
            "show_names",
            self.play_screen_control
                .as_ref()
                .map(|p| p.borrow().show_names())
                .unwrap_or(true),
        );
        d.set(
            "last_fired_expression",
            &GString::from(client.last_fired_expression.as_str()),
        );
        d.set(
            "last_corrected_function",
            &GString::from(client.last_corrected_function.as_str()),
        );
        d.set("obstacle_count", client.current_obstacles.len() as i64);
        let mut obs_arr = VarArray::new();
        for &(ox, oy, orad) in &client.current_obstacles {
            let mut od = VarDictionary::new();
            od.set("x", ox);
            od.set("y", oy);
            od.set("r", orad);
            obs_arr.push(&od);
        }
        d.set("obstacles", &obs_arr);

        let mut ev_counts = VarDictionary::new();
        for (k, &v) in &client.event_counts {
            ev_counts.set(k.as_str(), i64::from(v));
        }
        d.set("event_counts", &ev_counts);

        let mut eff_counts = VarDictionary::new();
        for (k, &v) in &client.effect_spawn_counts {
            eff_counts.set(k.as_str(), i64::from(v));
        }
        d.set("effect_counts", &eff_counts);
        if let Some((ex, ey)) = client.last_effect_pos {
            d.set("last_effect_x", ex);
            d.set("last_effect_y", ey);
        }
        if let Some((owner_id, sx, sy, ex)) = client.last_function_points {
            let mut fp_d = VarDictionary::new();
            fp_d.set("owner_id", i64::from(owner_id));
            fp_d.set("start_x", sx);
            fp_d.set("start_y", sy);
            fp_d.set("end_x", ex);
            d.set("last_function_points", &fp_d);
        }
        d.set("history_count", client.function_history.len() as i64);
        d.set(
            "active_function_count",
            client.active_functions_snapshot().len() as i64,
        );

        let mut local_ids = PackedInt64Array::new();
        for &pid in client.local_player_ids() {
            local_ids.push(i64::from(pid));
        }
        d.set("local_player_ids", &local_ids);

        let mut turn_ids = PackedInt64Array::new();
        for sid in client.current_turn_soldiers() {
            turn_ids.push(i64::from(sid));
        }
        d.set("turn_soldiers", &turn_ids);

        let mut checkpoints = PackedInt64Array::new();
        for cp in client.replay_checkpoints() {
            checkpoints.push(i64::from(cp));
        }
        d.set("replay_checkpoints", &checkpoints);

        let mut ents = VarArray::new();
        for e in client.entities_snapshot() {
            let mut ed = VarDictionary::new();
            ed.set("id", i64::from(e.entity_id));
            ed.set(
                "owner_id",
                e.owner_player_id.map(i64::from).unwrap_or(-1),
            );
            ed.set("is_target", e.is_target);
            ed.set("team", i64::from(e.team));
            ed.set("x", e.pos_x);
            ed.set("y", e.pos_y);
            ed.set("radius", e.radius);
            ed.set("alive", e.alive);
            ed.set("name", &GString::from(e.name.as_str()));
            ed.set("skin", &GString::from(e.skin.as_str()));
            ed.set("face", &GString::from(e.face.as_str()));
            ed.set("hat", &GString::from(e.hat.as_str()));
            ents.push(&ed);
        }
        d.set("entities", &ents);

        let mut players = VarArray::new();
        for p in client.players_snapshot() {
            let mut pd = VarDictionary::new();
            pd.set("player_id", i64::from(p.player_id));
            pd.set("connection_id", i64::from(p.connection_id));
            pd.set("is_bot", p.is_bot);
            pd.set("bot_tier", i64::from(p.bot_tier));
            pd.set("team", i64::from(p.team));
            pd.set("soldiers", i64::from(p.soldiers));
            pd.set("name", &GString::from(p.name.as_str()));
            pd.set("skin", &GString::from(p.skin.as_str()));
            pd.set("face", &GString::from(p.face.as_str()));
            pd.set("hat", &GString::from(p.hat.as_str()));
            pd.set("rank", p.rank.map(i64::from).unwrap_or(-1));
            players.push(&pd);
        }
        d.set("players", &players);
        d
    }

    #[func]
    fn live_start_campaign(&mut self, level_index: i64) -> bool {
        let clamped = level_index.clamp(0, (CAMPAIGN_LEVEL_COUNT as i64) - 1);
        let key = format!("level_{clamped}");
        self.start_live_campaign_level(&key)
    }

    #[func]
    fn live_create_host(&mut self) -> i64 {
        if self.start_live_host_session() {
            i64::from(self.live_server_port)
        } else {
            -1
        }
    }

    #[func]
    fn live_connect_remote(&mut self, addr: GString, request_player: bool) -> bool {
        let raw = addr.to_string();
        let Ok(parsed) = raw.trim().parse::<std::net::SocketAddr>() else {
            return false;
        };
        self.start_live_remote_session(parsed, request_player)
    }

    #[func]
    fn live_start_replay_path(&mut self, path: GString) -> bool {
        self.start_live_replay_path(&path.to_string())
    }

    #[func]
    fn live_start_replay_text(&mut self, text: GString) -> bool {
        let events = parse_event_lines(&text.to_string());
        self.start_live_replay_events(events, None)
    }

    #[func]
    fn live_replay_toggle_pause(&mut self) -> bool {
        let paused = self
            .live_client
            .as_mut()
            .map(|c| c.replay_toggle_pause())
            .unwrap_or(false);
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_hidden_muted(paused);
        }
        self.sync_live_client_to_scene();
        paused
    }

    #[func]
    fn live_replay_set_paused(&mut self, paused: bool) -> bool {
        let now_paused = self
            .live_client
            .as_mut()
            .map(|c| c.replay_set_paused(paused))
            .unwrap_or(false);
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_hidden_muted(now_paused);
        }
        self.sync_live_client_to_scene();
        now_paused
    }

    #[func]
    fn live_replay_next_checkpoint(&mut self) -> i64 {
        if let Some(client) = self.live_client.as_mut() {
            client.replay_next_checkpoint();
        }
        self.sync_live_client_to_scene();
        self.live_client
            .as_ref()
            .map(|c| i64::from(c.current_tick()))
            .unwrap_or(-1)
    }

    #[func]
    fn live_replay_prev_checkpoint(&mut self) -> i64 {
        self.clear_live_play_visuals();
        if let Some(client) = self.live_client.as_mut() {
            client.replay_prev_checkpoint();
        }
        self.sync_live_client_to_scene();
        self.live_client
            .as_ref()
            .map(|c| i64::from(c.current_tick()))
            .unwrap_or(-1)
    }

    #[func]
    fn live_replay_seek(&mut self, target_tick: i64) -> i64 {
        let target = target_tick.max(0) as u32;
        let rewind = self
            .live_client
            .as_ref()
            .is_some_and(|c| target < c.current_tick());
        if rewind {
            self.clear_live_play_visuals();
        }
        if let Some(client) = self.live_client.as_mut() {
            client.replay_seek_tick(target);
        }
        self.sync_live_client_to_scene();
        self.live_client
            .as_ref()
            .map(|c| i64::from(c.current_tick()))
            .unwrap_or(-1)
    }

    #[func]
    fn live_replay_step_ticks(&mut self, ticks: i64) -> i64 {
        let count = ticks.clamp(0, 10_000) as u32;
        let ran = self
            .live_client
            .as_mut()
            .map(|c| c.replay_advance_ticks(count))
            .unwrap_or(0);
        self.sync_live_client_to_scene();
        i64::from(ran)
    }

    #[func]
    fn live_key_input(&mut self, cmd: GString) -> bool {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        let Some(input) = &mut self.play_func_input else {
            return false;
        };
        let ok = input.bind_mut().apply_button_command(cmd);
        if ok {
            self.sync_live_client_to_scene();
        }
        ok
    }

    #[func]
    fn live_handle_unhandled_key(&mut self, event: Option<Gd<InputEventKey>>) -> bool {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        let play_visible = self
            .screens
            .get(GAME_SCREEN_NAME)
            .is_some_and(|n| n.is_visible());
        if !play_visible {
            return false;
        }
        let Some(input) = &mut self.play_func_input else {
            return false;
        };
        input.bind_mut().handle_unhandled_key(event)
    }

    #[func]
    fn live_fire_expression(&mut self, expr: GString) -> bool {
        let s = expr.to_string();
        if let Some(input) = &mut self.play_func_input {
            input.bind_mut().set_text_and_sync(expr, true);
        }
        let sent = self
            .live_client
            .as_mut()
            .is_some_and(|c| c.send_function_fire(&s));
        self.sync_live_client_to_scene();
        sent
    }

    #[func]
    fn live_fire_current(&mut self) -> bool {
        let expr = self
            .play_func_input
            .as_ref()
            .map(|i| i.get_text().to_string())
            .unwrap_or_default();
        self.live_client
            .as_mut()
            .is_some_and(|c| c.send_function_fire(&expr))
    }

    #[func]
    fn live_send_start_game(&mut self) -> bool {
        self.live_client
            .as_mut()
            .is_some_and(|c| c.send_start_game())
    }

    #[func]
    fn live_send_add_bot(&mut self, strength: i64) -> bool {
        self.live_client
            .as_mut()
            .is_some_and(|c| c.send_add_bot(strength.max(0) as u32))
    }

    #[func]
    fn live_send_chat(&mut self, message: GString) -> bool {
        self.live_client
            .as_mut()
            .is_some_and(|c| c.send_chat(&message.to_string()))
    }

    #[func]
    fn live_disconnect(&mut self) {
        self.stop_live_session();
    }

    #[func]
    fn live_pump_once(&mut self) -> i64 {
        i64::from(self.pump_live_backend_frame())
    }

    #[func]
    fn live_plane_points(&self) -> PackedVector2Array {
        let Some(plane) = &self.play_plane else {
            return PackedVector2Array::new();
        };
        let mut out = PackedVector2Array::new();
        for child in plane.get_children().iter_shared() {
            if child.get_class().to_string() != "FunctionDrawer" {
                continue;
            }
            for sub in child.get_children().iter_shared() {
                if let Ok(line) = sub.try_cast::<godot::classes::Line2D>() {
                    let pts = line.get_points();
                    if !pts.is_empty() {
                        out = pts;
                        return out;
                    }
                }
            }
        }
        out
    }

    #[func]
    fn live_set_axis_mode(&mut self, mode: i64) {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        if let Some(plane) = &mut self.play_plane {
            plane.bind_mut().set_axis_mode(mode);
        }
    }
}

// ---------------------------------------------------------------------------
// 单测（**不碰引擎**）
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;
    use crate::graphwar_root_node::{screen_swap, ScreenSwap, SPECIAL_MAP_KEYS};

    /// 三个 holder 名字就是 `READY_NODES`（不是重新编的）。
    #[test]
    fn holder_names_are_the_ready_nodes() {
        assert_eq!(HOLDER_NAMES.len(), 3);
        assert_eq!(HOLDER_NAMES, ["ScreensControl", "IAP_holder", "Ad_holder"]);
        for (name, node) in HOLDER_NAMES.iter().zip(READY_NODES.iter()) {
            assert_eq!(*name, node.name);
            assert_eq!(name.len(), node.len as usize);
            // holder 不是屏
            assert!(Screen::from_name(name).is_err());
        }
    }

    /// 屏表条目数 = 15，且每个名字都能往返。
    #[test]
    fn screen_table_is_fifteen_round_trip_names() {
        assert_eq!(ALL_SCREENS.len(), 15);
        for s in ALL_SCREENS {
            assert_eq!(Screen::from_name(s.name()), Ok(s));
        }
    }

    /// 切屏决策表：本类转发过去的就是这条式子（用模块的纯函数对一遍）。
    #[test]
    fn forwarding_agrees_with_the_module_decision_table() {
        // 命中非 PlayScreen ⇒ Show（可见性 true）
        assert_eq!(screen_swap("Campaign", "Campaign", false, false), ScreenSwap::Show);
        assert_eq!(
            screen_swap("Campaign", "Campaign", false, false).visible(),
            Some(true)
        );
        // PlayScreen 命中 + ads_slot + 原先不可见（隐藏 → 可见）⇒ 先 destroy_ad_view 再显示
        let hit = screen_swap("PlayScreen", "PlayScreen", true, false);
        assert_eq!(hit, ScreenSwap::ShowAndDestroyAdView);
        assert_eq!(hit.deferred_method(), Some("destroy_ad_view"));
        // PlayScreen 已可见再次命中 ⇒ 不重复拆广告
        assert_eq!(screen_swap("PlayScreen", "PlayScreen", true, true), ScreenSwap::Show);
        // PlayScreen 未命中 + ads_slot + 可见 ⇒ 先 create_ad_view 再隐藏
        let miss = screen_swap("PlayScreen", "Campaign", true, true);
        assert_eq!(miss, ScreenSwap::HideAndCreateAdView);
        assert_eq!(miss.deferred_method(), Some("create_ad_view"));
        // background 未命中 ⇒ 不碰
        assert_eq!(screen_swap(SPECIAL_MAP_KEYS[0], "Campaign", true, true), ScreenSwap::Leave);
        assert_eq!(ScreenSwap::Leave.visible(), None);
    }

    /// 管理器计数：25 个槽、22 个注册点（两个数不是一回事）。
    #[test]
    fn manager_counts_are_two_different_numbers() {
        assert_eq!(MODULES.len(), 25);
        assert_eq!(MANAGER_REGISTRATION_COUNT, 22);
        assert!(MANAGER_REGISTRATION_COUNT <= MODULES.len());
        // 表里的名字都是原版类名（首字母大写、带 Graphwar 前缀的占多数）
        let mut names: Vec<&str> = MODULES.iter().map(|m| m.name).collect();
        names.sort_unstable();
        names.dedup();
        assert_eq!(names.len(), MODULES.len(), "模块名不许重复（节点名要唯一）");
        assert!(names.iter().all(|n| !n.is_empty()));
    }

    /// `Ad_holder` 的目标类名与模块常量一致。
    #[test]
    fn ad_holder_class_is_the_module_class() {
        assert_eq!(AD_HOLDER_CLASS, crate::graphwar_ad_switch::CLASS);
        assert_eq!(AD_HOLDER_CLASS, "GraphwarAdSwitch");
    }
}
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;

// ---------------------------------------------------------------------------
// 10. `show_pop_up` 与 `print_help_and_exit_if_requested`（2026-11-28 T109 落码）
//
// 这两条与 `user_args` 一起是 T97/T105 挂在「分母外真缺」里的 3 条（`fixtures/gap_rootnode.tsv`、
// `fixtures/denom_outside.tsv`）。三条体内都**没有** `panic::Location` ⇒ 527 分母看不见。
// 本轮落 2 条；`user_args` 见本节末尾的「未落」说明（依赖 5752 B 的 clap derive 展开）。
// ---------------------------------------------------------------------------

/// 弹窗节点表在根节点里的字段偏移：`+0x18` 的 `items`、`+0x20` 的 hasher（hashbrown 形状）。
///
/// 档位：**观测**（`0x3a5d80 ldr x8,[x0,#0x18]` + `cbz` 空表短路；`0x3a5d98 bl hash_one`
/// 的 hasher 来自 `x0..`（对应 `+0x20`））。
pub const POPUP_TABLE_ITEMS_OFFSET: usize = 0x18;

/// 弹窗节点表的**槽位步长**：`0x28`（40 字节）。
///
/// 档位：**观测**（`0x3a5dac mov w24,#0x28` + `mneg` 算偏移）。
pub const POPUP_TABLE_STRIDE: usize = 0x28;

/// `show_pop_up` 里那次置可见的实参：**`true`**。
///
/// 档位：**观测**（`0x3a5e80 mov x0, x19` + `0x3a5e84 mov w1,#0x1` + `0x3a5ea4 b 0x7e68e0`
/// = **尾调用** `CanvasItem::set_visible`，见符号名）。
pub const SHOW_POP_UP_VISIBLE: bool = true;

/// `show_pop_up` 需要的宿主能力：按名字在**根节点的弹窗表**里取节点，并置可见。
pub trait PopUpHost {
    /// 节点句柄（原版是 `Gd<CanvasItem>`）。
    type Node: Copy;

    /// `+0x18` 那张表按**字节串键**查（`0x3a5dfc bl memcmp` 比内容、`0x3a5de8` 比长度）。
    fn popup_by_name(&mut self, name: &str) -> Option<Self::Node>;

    /// `0x3a5e7c` 的 `check_rtti`（诊断名 `"upcast_ref"`，10 字节）。
    fn upcast_canvas_item(&mut self, node: Self::Node) -> Self::Node;

    /// `CanvasItem::set_visible`（`0x7e68e0`，**尾调用**）。
    fn set_visible(&mut self, node: Self::Node, visible: bool);
}

/// `GraphwarRootNode::show_pop_up`（arm64 **`0x3a5d60`** / **328** B）：
    /// `show_pop_up(name)` —— 按名字找到弹窗节点并 `set_visible(true)`。
    ///
    /// 逐条指令：
    ///
    /// ```text
    /// 0x3a5d80  ldr x8,[x0,#0x18] ; cbz → 0x3a5e48(ret)   ; 表空 ⇒ 什么都不做
    /// 0x3a5d98  bl BuildHasher::hash_one(&name)           ; 键 = 字节串（x1=ptr, x2=len）
    /// 0x3a5dac  mov w24,#0x28                             ; 槽位步长 40
    /// 0x3a5de8  cmp x19, x8                               ; 先比长度
    /// 0x3a5dfc  bl memcmp                                 ; 再比内容
    /// 0x3a5e68  sub x19, x27, #0x10                       ; 命中 ⇒ 值指针（节点）
    /// 0x3a5e7c  bl RawGd::check_rtti("upcast_ref")        ; 0x3a5e70/0x3a5e78
    /// 0x3a5e84  mov w1,#0x1                               ; 参数 = true
    /// 0x3a5ea4  b CanvasItem::set_visible (0x7e68e0)      ; **尾调用**
    /// ```
    ///
    /// ⇒ 语义 = **"按名字显示一个弹窗"**（表里没有该名字 ⇒ 静默返回，不 panic —— 未命中臂
    /// `0x3a5e48` 只有恢复寄存器 + `ret`）。
    ///
/// 档位：**观测**。返回值：原版无返回值，本层返回"是否命中并置了可见"。
///
/// ⚠️ 承载说明：原版这是 `GraphwarRootNode` 的方法，而本仓库的 `GraphwarRootNode` 类型定义在
/// `#[cfg(feature = "gdext-bindings")] mod node_class` 里（不带 gdext 特性就没有这个类型）
/// ⇒ 本层把它落成**同模块的自由函数**，第 1 个参数 `host` 就是原版的 `self`。
pub fn show_pop_up<H: PopUpHost + ?Sized>(host: &mut H, name: &str) -> bool {
    // 0x3a5d80 的空表/未命中短路
    let Some(node) = host.popup_by_name(name) else {
        return false;
    };
    // 0x3a5e7c
    let node = host.upcast_canvas_item(node);
    // 0x3a5e84 + 0x3a5ea4
    host.set_visible(node, SHOW_POP_UP_VISIBLE);
    true
}

/// clap 的 `ErrorKind` 字节在 `clap_builder::error::ErrorInner` 里的偏移：`+0xdd`。
///
/// 档位：**观测**（`0x3ab1d4 ldrb w8,[x19,#0xdd]`）。
pub const CLAP_ERROR_KIND_OFFSET: usize = 0xdd;

/// 判定"这是 help/version 请求"的位掩码：`0x2`。
///
/// 档位：**观测**（`0x3ab1dc orr w8, w8, #0x2`）。
pub const CLAP_PRINT_KINDS_MASK: u8 = 0x2;

/// 掩码后的比较值：`0xe`（= 14）。
///
/// 档位：**观测**（`0x3ab1e0 cmp w8, #0xe`）。
///
/// ⇒ 判据是 **`(kind | 0x2) == 0xe`**，即 `kind ∈ {0xc, 0xe}` 两个取值走"打印并退出"臂
/// （clap 4 的 `DisplayHelp` / `DisplayVersion` 两个 kind 恰好落在这两个值上 ——
/// "哪两个枚举变体"这一步是**推断**，二进制只给出这两个数）。
pub const CLAP_PRINT_KINDS_EQ: u8 = 0x0e;

/// `clap_builder::error::ErrorInner` 的大小：**224 字节**（`0xe0`）、对齐 8。
///
/// 档位：**观测**（`0x3ab1f4 mov w1,#0xe0` + `0x3ab1f8 mov w2,#0x8` 传给 `__rust_dealloc`）。
pub const CLAP_ERROR_INNER_SIZE: usize = 0xe0;

/// [`GraphwarRootNode::print_help_and_exit_if_requested`] 的两种结局。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HelpOutcome {
    /// 不是 help/version 请求 ⇒ **继续**（原版接着走别的分支）。
    Proceed,
    /// 是 ⇒ `Error::print(..)` + `stdout().flush()` + `fflush(0)` + `_exit(0)`。
    PrintedAndExited,
}

/// `GraphwarRootNode::print_help_and_exit_if_requested`（arm64 **`0x3ab19c`** / **288** B）：
    /// 命令行解析的"**`--help` / `--version` 就打印并退出**"那一支。
    ///
    /// 逐条指令：
    ///
    /// ```text
    /// 0x3ab1b0  bl GraphwarRootNode::user_args            ; 取 argv（见「未落」）
    /// 0x3ab1bc  bl clap_builder::derive::Parser::try_parse_from
    /// 0x3ab1c8  cmp x1, -0x7fff…ffff                      ; Result 判别字 ⇒ 只看 Err 臂
    /// 0x3ab1d4  ldrb w8, [error + 0xdd]                    ; ErrorKind
    /// 0x3ab1dc  orr  w8, w8, #0x2
    /// 0x3ab1e0  cmp  w8, #0xe  ; b.eq 0x3ab258             ; (kind|2)==14 ⇒ 是 help/version
    /// 0x3ab258  bl clap_builder::error::Error::print       ; 打印用法/版本
    /// 0x3ab264  bl std::io::stdio::stdout
    /// 0x3ab270  bl std::io::Stdout::flush
    /// 0x3ab27c  bl fflush@plt ; 0x3ab284 bl _exit@plt      ; **进程退出码 0**
    /// ```
    ///
    /// 不是那一支时：`0x3ab1e8` 起依次 `drop_in_place<ErrorInner>` + `dealloc(0xe0, 8)` 并返回。
    ///
    /// 档位：**观测**（判定式、打印、flush、`_exit(0)` 全部指到指令）。
    /// 参数：本层收 `Err` 臂的 `ErrorKind` 字节（`None` = 解析成功、没有 error）。
pub fn print_help_and_exit_if_requested(error_kind: Option<u8>) -> HelpOutcome {
    let Some(kind) = error_kind else {
        return HelpOutcome::Proceed; // 0x3ab1c8 的非 Err 臂
    };
    // 0x3ab1dc + 0x3ab1e0 的判据：**或上 0x2 再比 0xe**
    if (kind | CLAP_PRINT_KINDS_MASK) == CLAP_PRINT_KINDS_EQ {
        // 0x3ab258 → 0x3ab284：打印后 _exit(0)；本层只描述"打印并退出"这件事，
        // 真正的 `_exit` 由进程入口做（测试里不能真的退出）。
        HelpOutcome::PrintedAndExited
    } else {
        HelpOutcome::Proceed
    }
}


// ---------------------------------------------------------------------------
// 11. `user_args` 与命令行参数表（2026-11-28 T113 落码）
// ---------------------------------------------------------------------------
//
// §10 末尾那条「**未落**：`user_args`」是 T109 的登记（缺 clap 依赖 + 5752 B derive 展开
// 读不通）。本轮把这条前提**证伪**并落掉：
//
// * `_<graphwar_root_node::Args as clap_builder::derive::Args>::augment_args` 在 arm64
//   `.symtab` 里是**独立符号**（`0x3b0bd8` / **5752** B，正好是 T109 记的那个字节数）；
// * `user_args`（`0x3ab2bc` / **672** B）里**一条 clap builder 调用都没有** —— 它只做
//   「取命令行」这一件事，用的全是 `std`（`std::env::args` / `Vec<String>` / `String::clone`）；
// * 那 5752 B 的 builder 链属 `clap_builder`，**不是**游戏业务逻辑 ⇒ 按 §0.3 只登记
//   （不引 clap 依赖硬翻译），登记结果见 [`CLI_ARG_TABLE`] 与
//   `fixtures/user_args_table.tsv`（每条的 `.rodata` 槽地址 + 长度）。
//
// # `user_args` 逐条指令（arm64 `0x3ab2bc`）
//
// ```text
// 0x3ab2e4  bl std::env::args()                  ; 进程 argv
// 0x3ab2f0  bl Vec<String>::from_iter            ; 收集成 Vec<String>
// 0x3ab334  ldr x12,[elem,#0x10] ; 0x3ab338 cmp x12,#2     ; 只认长度 == 2 的元素
// 0x3ab344  ldrh w11,[ptr] ; 0x3ab348 cmp w11,w10          ; w10 = 0x2d2d = "--"
// 0x3ab350  ...                                  ; 命中 ⇒ 算「后面还有几个」（x25 = len-1-index）
// 0x3ab3a0  mov x8,#0x7267 / movk #0x7061,lsl16 / movk #0x7768,lsl32 / movk #0x7261,lsl48
// 0x3ab3c0  str x8,[x0]                          ; 首元素 = "graphwar"（8 字节）
// 0x3ab490  add x23, x8, #0x18                   ; 从命中项**下一个**开始
// 0x3ab4ac  bl String::clone                     ; 逐条克隆
// 0x3ab328  cmp x8,x26 ; b.eq 0x3ab380           ; 扫完没命中 ⇒ 只造 ["graphwar"]
// ```
//
// ⇒ **`user_args()` = `["graphwar"] ++ argv[pos("--")+1..]`**，`pos` 取**第一个** `"--"`
// （命中即跳进构造臂，不再扫）。
//
// ⚠️ 这条解释了一个挂着的观测：`docs/09-network.md` §9.3 记「`--broker_address` 在这个
// 构建里完全不生效（6 组受控实验全无效）」。原因是**参数只在 `--` 之后才被读**：
// 直接传 `--broker-address …`（没有 `--` 分隔符）时 `user_args()` 只返回 `["graphwar"]`，
// clap 拿到的是空参数表 ⇒ 既不报错也不生效。**这一条是推断**（6 组实验的 argv 原文没留档，
// 无法确认它们是否试过 `-- --broker-address …`）；确定性来自上面那段指令。

/// 合成 argv[0]：**`"graphwar"`**（8 字节，`0x3ab3a0`–`0x3ab3b8` 的四条 `movk` 拼出
/// `0x7261_7768_7061_7267`，`0x3ab3c0 str x8,[x0]` 写进新分配的首元素）。
///
/// 档位：**观测**。
pub const USER_ARGS_PROGRAM_NAME: &str = "graphwar";

/// 分隔符：**`"--"`**（长度 2 + 前两字节 `0x2d2d`）。
///
/// 档位：**观测**（`0x3ab310 mov w10,#0x2d2d` + `0x3ab338 cmp x12,#2` + `0x3ab348 cmp w11,w10`）。
pub const USER_ARGS_SEPARATOR: &str = "--";

/// `user_args` 的**纯函数内核**：给定完整 argv（含 argv[0]），返回 clap 实际看到的参数表。
///
/// 规则（与 `0x3ab2bc` 逐条对应）：
/// 1. 首元素固定是 [`USER_ARGS_PROGRAM_NAME`]（**原版合成的**，不是进程真实 argv[0]）；
/// 2. 从 argv 里找**第一个** [`USER_ARGS_SEPARATOR`]，把它**之后**的元素按原样接上；
/// 3. 没有分隔符 ⇒ **只剩** `["graphwar"]`（分隔符之前的参数**全部丢弃**）。
pub fn user_args_from<I>(argv: I) -> Vec<String>
where
    I: IntoIterator<Item = String>,
{
    // 0x3ab2f0：收集成 Vec<String>（原版是 std::env::args().collect()）
    let all: Vec<String> = argv.into_iter().collect();
    // 0x3ab380 / 0x3ab3a0：先造出只有 "graphwar" 的那个 Vec
    let mut out: Vec<String> = Vec::with_capacity(1 + all.len());
    out.push(USER_ARGS_PROGRAM_NAME.to_string());
    // 0x3ab330–0x3ab34c：找第一个 len==2 且字节为 "--" 的元素
    if let Some(pos) = all.iter().position(|a| a == USER_ARGS_SEPARATOR) {
        // 0x3ab490：从 pos+1 开始逐条 clone（等价于 all[pos+1..].iter().cloned()）
        out.extend(all[pos + 1..].iter().cloned());
    }
    out
}

/// `GraphwarRootNode::user_args`（arm64 **`0x3ab2bc`** / **672** B）：取进程命令行。
///
/// 逐条指令见本节开头。档位：**观测**（取值来源 `std::env::args`、分隔符与合成 argv[0] 都指到指令）。
///
/// ⚠️ 原版是 `GraphwarRootNode` 的方法但**不碰 `self`**（`0x3ab2e0 mov x20,x0` 存了 self 之后
/// 再没读过）⇒ 本层落成**无参自由函数**，语义不变。
pub fn user_args() -> Vec<String> {
    // 0x3ab2e4 bl std::env::args
    user_args_from(std::env::args())
}

/// 一条 CLI 参数的实测规格。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CliArgSpec {
    /// `Arg::new(<id>)` 的 id（= 原版 `Args` 的字段名）。
    pub id: &'static str,
    /// `.long(...)` 的长名（kebab-case）。
    pub long: &'static str,
    /// `.value_names([...])` 的显示名（= id 的大写形式）。
    pub value_name: &'static str,
    /// `help` 原文。
    pub help: &'static str,
    /// 值类型：`true` = `u16`（端口），`false` = `String`（地址）。
    pub is_port: bool,
    /// 是否**必填**（`from_arg_matches_mut` 里 `try_remove_one` + `Error::raw`）。
    pub required: bool,
    /// id / value_name / help / long 四个串在 `.rodata` 的槽地址（arm64）。
    pub slots: [u64; 4],
}

/// `#[derive(Args)]` 生成的 5 条命令行参数（= `Args` 结构体的 5 个字段）。
///
/// 档位：**观测**（id / long / value_name / help 四条串各有 `.rodata` 槽地址与长度，
/// `from_arg_matches_mut` 的 `try_remove_one` 长度、`Error::raw` 次数、`Arg::value_parser`
/// 的 `ValueParserFactory` 单态类型都互相对上）；只有 `required` 与 `value_name` 的**逐条配对**
/// 是**推断**（见下）。
///
/// 取证链（arm64）：
/// * `augment_args` **`0x3b0bd8`** / 5752 B：5 次 `Arg::value_names`、3 次
///   `_<u16 as ValueParserFactory>::value_parser`（`0x3b1178`/`0x3b1518`/`0x3b1890`）、
///   2 次 String 的 `Arg::value_parser`，5 次 `StyledStr::from`（help 串，长度 149/43/30/95/152）；
/// * `FromArgMatches::from_arg_matches_mut` **`0x3b2250`** / 860 B：5 次 `try_remove_one`，
///   长度依次 **14 / 14 / 11 / 11 / 20**（= 5 个 id 的字节数），其中 u16 那份单态被
///   **14/11/11** 三处用（⇒ 3 个端口），String 那份被 **14/20** 两处用（⇒ 2 个地址）；
///   随后 2 次 `clap_builder::error::Error::raw`（长度 **64** = `"The following required
///   argument was not provided: broadcast_port"`、**61** = 同句 + `logger_port`）
///   ⇒ **只有这两个是必填**；
/// * 命令名/版本：`Command::new("Graphwar II")` + 版本 `"0.1.0"`（`.rodata 0x19afd2` / `0x19afdd`）。
pub const CLI_ARG_TABLE: [CliArgSpec; 5] = [
    CliArgSpec {
        id: "broker_address",
        long: "broker-address",
        value_name: "BROKER_ADDRESS",
        help: "Address of the broker server to connect (e.g. 127.0.0.1:42970). If not specified, the address is fetched from https://graphwar.com/graphwar_II_ip.txt",
        is_port: false,
        required: false,
        slots: [0x19_ad2b, 0x19_ad71, 0x19_ad7f, 0x19_ae14],
    },
    CliArgSpec {
        id: "broadcast_port",
        long: "broadcast-port",
        value_name: "BROADCAST_PORT",
        help: "Port used for LAN game discovery broadcasts",
        is_port: true,
        required: true,
        slots: [0x19_ad39, 0x19_ae22, 0x19_ae30, 0x19_ae5b],
    },
    CliArgSpec {
        id: "logger_port",
        long: "logger-port",
        value_name: "LOGGER_PORT",
        help: "Port used for the debug logger",
        is_port: true,
        required: true,
        slots: [0x19_ad47, 0x19_ae69, 0x19_ae74, 0x19_ae92],
    },
    CliArgSpec {
        id: "server_port",
        long: "server-port",
        value_name: "SERVER_PORT",
        help: "Port the game server listens on when hosting a game. If not specified, the OS picks a free port",
        is_port: true,
        required: false,
        slots: [0x19_ad52, 0x19_ae9d, 0x19_aea8, 0x19_af07],
    },
    CliArgSpec {
        id: "crash_report_address",
        long: "crash-report-address",
        value_name: "CRASH_REPORT_ADDRESS",
        help: "Address of the crash report collector server (e.g. 127.0.0.1:42972). If not specified, the game's global server address is reused with CRASH_REPORT_PORT",
        is_port: false,
        required: false,
        slots: [0x19_ad5d, 0x19_af12, 0x19_af26, 0x19_afbe],
    },
];

/// `Command::new(...)` 的命令名：**`"Graphwar II"`**（`.rodata 0x19afd2`，11 字节）。
///
/// 档位：**观测**（`augment_args` 里唯一一次 `StyledStr::from` 长度 11 的调用）。
pub const CLI_COMMAND_NAME: &str = "Graphwar II";

/// clap 报的版本号：**`"0.1.0"`**（`.rodata 0x19afdd`，5 字节）。
///
/// 档位：**观测**（紧跟命令名之后的 5 字节，与 `Command::version` 的取用点相邻）。
///
/// ⚠️ 与游戏版本 `2.0.60`（`graphwar_version_get_full_version`）**不是同一个东西**。
pub const CLI_VERSION: &str = "0.1.0";

#[cfg(test)]
mod user_args_tests {
    use super::*;

    fn argv(items: &[&str]) -> Vec<String> {
        items.iter().map(|s| s.to_string()).collect()
    }

    /// 合成 argv[0] 是 `"graphwar"`（8 字节），且**真实 argv[0] 被丢弃**。
    #[test]
    fn first_element_is_the_synthesized_program_name() {
        assert_eq!(USER_ARGS_PROGRAM_NAME, "graphwar");
        assert_eq!(USER_ARGS_PROGRAM_NAME.len(), 8); // str x8,[x0] 写 8 字节
        let got = user_args_from(argv(&["/opt/Graphwar.x86_64", "--", "a"]));
        assert_eq!(got, argv(&["graphwar", "a"]));
    }

    /// 只取 `--` **之后**的参数；`--` 本身不进结果。
    #[test]
    fn only_arguments_after_the_separator_survive() {
        let got = user_args_from(argv(&["exe", "--broadcast_port", "1", "--", "--logger_port", "2"]));
        assert_eq!(got, argv(&["graphwar", "--logger_port", "2"]));
    }

    /// 没有 `--` ⇒ 只剩 `["graphwar"]`（这是 `--broker_address` 不生效的机制）。
    #[test]
    fn without_separator_everything_is_dropped() {
        assert_eq!(
            user_args_from(argv(&["exe", "--broker-address", "127.0.0.1:42970"])),
            argv(&["graphwar"])
        );
        assert_eq!(user_args_from(Vec::new()), argv(&["graphwar"]));
    }

    /// 取**第一个** `--`（命中即跳进构造臂，不再扫）。
    #[test]
    fn the_first_separator_wins() {
        let got = user_args_from(argv(&["exe", "--", "a", "--", "b"]));
        assert_eq!(got, argv(&["graphwar", "a", "--", "b"]));
    }

    /// 判据是「长度 == 2 且两字节 == `--`」：不是 `--` 的 2 字节串不命中，
    /// 更长的 `--xxx` 也不命中（`0x3ab338 cmp x12,#2` + `0x3ab348 cmp w11,w10`）。
    #[test]
    fn only_the_exact_two_byte_separator_matches() {
        for other in ["--", "-x", "-", "---", "--x", ""] {
            let got = user_args_from(argv(&["exe", other, "tail"]));
            let expected: Vec<String> = if other == "--" {
                argv(&["graphwar", "tail"])
            } else {
                argv(&["graphwar"])
            };
            assert_eq!(got, expected, "case {:?}", other);
        }
    }

    /// 真进程 argv 也必须走同一条规则（本测试跑在 `cargo test` 里，argv 里没有 `--`）。
    #[test]
    fn real_argv_starts_with_the_synthesized_name() {
        let got = user_args();
        assert_eq!(got.first().map(String::as_str), Some("graphwar"));
        assert!(!got.is_empty());
    }

    /// 参数表：5 条、3 个端口、2 个必填，且每条串的字节数必须等于反汇编里读出的长度。
    #[test]
    fn cli_arg_table_matches_the_binary_lengths() {
        assert_eq!(CLI_ARG_TABLE.len(), 5);
        assert_eq!(CLI_ARG_TABLE.iter().filter(|a| a.is_port).count(), 3);
        assert_eq!(CLI_ARG_TABLE.iter().filter(|a| a.required).count(), 2);
        // 必填的正好是两个端口（Error::raw 的两条消息只点名这两个）
        let required: Vec<&str> = CLI_ARG_TABLE.iter().filter(|a| a.required).map(|a| a.id).collect();
        assert_eq!(required, vec!["broadcast_port", "logger_port"]);
        // 长度（= .rodata 里紧邻槽之间的差，全部由反汇编的 (ptr,len) 实参读出）
        let lens: Vec<(usize, usize, usize, usize)> = CLI_ARG_TABLE
            .iter()
            .map(|a| (a.id.len(), a.value_name.len(), a.help.len(), a.long.len()))
            .collect();
        assert_eq!(
            lens,
            vec![
                (14, 14, 149, 14),
                (14, 14, 43, 14),
                (11, 11, 30, 11),
                (11, 11, 95, 11),
                (20, 20, 152, 20),
            ]
        );
        // value_name 必须就是 id 的大写
        for a in CLI_ARG_TABLE {
            assert_eq!(a.value_name, a.id.to_uppercase());
        }
        assert_eq!(CLI_COMMAND_NAME, "Graphwar II");
        assert_eq!(CLI_COMMAND_NAME.len(), 11);
        assert_eq!(CLI_VERSION, "0.1.0");
        assert_eq!(CLI_VERSION.len(), 5);
    }
}
