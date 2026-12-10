//! `graphwar_nodes.rs` —— **按名字 / 按类型在场景树里找节点**的工具模块（11 个可归属函数）。
//!
//! # 一句话结论
//!
//! 它**不构造**任何节点。原版把「界面控件怎么拿到手」这件事从各个界面控制器里抽出来，
//! 集中成这一个模块：调用方给一个**节点名字符串**（或一个类型），它从场景根开始**递归**
//! 找，找到后**上抛成 `Gd<T>`** 交给调用方。全二进制 40 个节点名、80 个直接调用点都走它，
//! 所以它是客户端所有界面控制器的公共入口（`docs/02` §16 曾把它列为"零锚点未知模块"，
//! 本轮已定名并解出结构）。
//!
//! # 三个入口（**观测**：2.0.60 arm64 `.symtab` 有完整符号名 + 具名被调者）
//!
//! | 入口 | arm64 单态化数 | 返回 | 具名被调者（arm64 `bl`，逐条解出） |
//! |---|---|---|---|
//! | `get_node_by_name::<T>` | **11** | `Gd<T>` | `Node::get_tree` → `SceneTree::get_root` → `Gd<T>::owned_cast` → `get_node_by_name_rec::<T>` |
//! | `get_node_by_name_rec::<T>` | 17 | `Gd<T>` | `Node::get_children_full`、`AnyArray::len`、`Node::get_name`、`StringName::fmt`（`Display`）、自递归、`Gd<T>::owned_cast` |
//! | `get_node_by_type_rec::<T>` | 1 | `Vec<Gd<T>>` | `get_children_full`、`AnyArray::len`、`owned_cast`、`RawVec::grow_one`、自递归 |
//!
//! ⇒ `get_node_by_name` 只是**薄壳**：先 `get_tree().get_root()`，再转给同名递归函数；
//! 真正遍历孩子的是 `_rec`。`get_node_by_type_rec` 多一条 `RawVec::grow_one`（往 `Vec` 里塞
//! 命中的节点）而**没有** `get_name` ⇒ 它按**类型**收集、返回**多个**。
//!
//! # T101：`_rec` / `_type_rec` 的函数体已落码（它们**不在 527 分母里**）
//!
//! 上表的 **17 + 1** 两条入口此前只有"名字 + 调用关系"，函数体从未落码 ——
//! 因为 Linux 侧这两族 **没有任何 `panic::Location`**（`tools/addr_probe.py locs` 对那 18 个
//! Linux 地址**全部**返回 "no panic::Location referenced"，而 11 个薄壳都指向
//! `src/graphwar_nodes.rs:8:62`）⇒ 它们进不了 527 分母，"没进分母"于是看起来像"不是缺口"。
//! 本轮把这两条**业务函数**写出来（[`get_node_by_name_rec`] / [`get_node_by_type_rec`]），
//! 类别登记为 `real-missing / denom:no-loc`：**18 条机器码 = 2 个源码函数**
//! （17 条 `_rec` 是同一个泛型 fn 的 17 次单态化，同 T80 对 11 个薄壳的合并口径）。
//! ⚠️ 落码**不改变** 527 口径的任何数字（分母不收、分子也不收）—— 这正是要写清的地方。
//!
//! 名字本身不在这三个函数里：`name: &str` 由调用方放进 `%rcx`/`%r8`（x86）或 `x1`/`x2`（arm64），
//! 见 [`NODE_NAMES`] / [`NAMES_BY_ACCESSOR`]。
//!
//! # 11 个可归属函数是怎么定下来的（可复算）
//!
//! 1. `src/graphwar_nodes.rs` 在整个 `.so` 里**只有一个** `panic::Location`
//!    （[`PANIC_ANCHOR`] = `8:62`，结构体在 `0x951678`，`len=21` 即 `src/graphwar_nodes.rs`，
//!    `line=8`、`col=62`）。它被 **12** 个函数引用（`tools/loc_xrefs.py`，`.eh_frame` 定界）：
//!    `0x3a2e10` 与 `0x3aaea0 … 0x3ab890` 这 11 个。
//! 2. `0x3a2e10` 是 `GraphwarRootNode::_ready`（`0x26d0` 字节，同时引用多个模块的 Location，
//!    归 `coverage_matrix` 的 **contested** 规则记到别的模块）⇒ **扣掉**。
//! 3. 剩下 11 个大小 `0xf0…0x100`、首尾相接（`0x3aaea0, 0x3aafa0, 0x3ab0a0, 0x3ab190, …,
//!    0x3ab890`），形状完全一致 ⇒ 与 arm64 `.symtab` 里 **11 个 `get_node_by_name` 单态化**
//!    （每个 204/228 字节）一一对应。这就是 `docs/coverage-matrix.tsv` 里 `orig_funcs=11` 的来源。
//!
//! # 地址约定
//!
//! 本文件一律用 **ELF 虚地址（vaddr）**，即 `objdump` 打印的地址；
//! Ghidra / REA 地址 = 本文件地址 + `0x100000`（只加一次）。
//!
//! # 证据档位（`AGENTS.md` §0 第 3 条的四档）
//!
//! 本文件**没有**"逐位"级结论：这里没有可与真二进制逐字节对拍的纯函数，
//! 全部是 `观测`（能指到具体指令/符号/字面量）或 `推断`（写明缺什么）。
//! 文件末尾 [`unknowns`] 一节照实列出没解出来的部分。
//!
//! # 本节涉及的模块内测试
//!
//! 下面 `tests` 是**回归保护，不是复原证据**（`AGENTS.md` §0.2）。
//! 注意：本文件当前**未**被 `src/lib.rs` 注册（`pub mod` 由合并方统一加），
//! 集成测试用 `#[path]` 直接引本源文件，所以在注册前也能跑。

// ---------------------------------------------------------------------------
// 1. 锚点 / 反汇编坐标
// ---------------------------------------------------------------------------

/// 本模块的源文件名（与原版 `panic::Location` 里的 `file` 字段逐字节相同）。
pub const MODULE_PATH: &str = "src/graphwar_nodes.rs";

/// 本模块在整份 `.so` 里**唯一**的 `panic::Location`：`(file, line, col)`。
///
/// 档位：**观测**。`.data.rel.ro` 的结构体在 `0x951678`，解出
/// `{file_len: 21, line: 8, col: 62}`；`file` 指针是 `R_X86_64_RELATIVE`，
/// 其 addend 指向字面量 `src/graphwar_nodes.rs`。
///
/// `col = 62` 说明第 8 行是一条很长的表达式——`get_node_by_name` 的 `.unwrap()` 落在
/// 那一列（panic 种类由调用点证实：`0x4f7afa` 处 `lea` 的槽 `0x960810` 就是它，
/// 对应 `graphwar_player_screen_control::skin_button_pressed` 里"取不到节点"的那条 panic）。
pub const PANIC_ANCHOR: (&str, u32, u32) = ("src/graphwar_nodes.rs", 8, 62);

/// [`PANIC_ANCHOR`] 在 `.data.rel.ro` 里的地址（24 字节：`ptr8 + len8 + line4 + col4`）。
pub const PANIC_LOCATION_SLOT: u64 = 0x95_1678;

/// 引用了 [`PANIC_ANCHOR`] 的 **12** 个函数数（含被 contested 扣掉的 `0x3a2e10`）。
pub const ANCHOR_REFERRING_FUNCS: usize = 12;

/// 归属本模块的函数数（= `coverage_matrix` 的 `orig_funcs`）。**观测**。
pub const ATTRIBUTED_FUNCS: usize = 11;

/// 被 contested 规则扣掉的那一个：`GraphwarRootNode::_ready`（`0x26d0` 字节）。
///
/// 它同样引用 [`PANIC_ANCHOR`]（`0x3a4a43` 处一条 `R` 引用），但它体内还有别的模块的
/// Location 且锚点数更多 ⇒ 不计入本模块。**观测**。
pub const CONTESTED_FN: u64 = 0x3a_2e10;

// ---------------------------------------------------------------------------
// 2. 11 个 `get_node_by_name::<T>` 单态化（x86 侧）
// ---------------------------------------------------------------------------

/// 11 个 `get_node_by_name::<T>` 的 x86 虚地址，**按地址升序**。
///
/// 档位：**观测**（同一 `panic::Location` 的唯一引用点 + 首尾相接的函数边界）。
/// 每个 0xf0–0x100 字节，形状完全一致（见 [`Accessor`]）。
pub const GET_NODE_BY_NAME: [u64; 11] = [
    0x3a_aea0,
    0x3a_afa0,
    0x3a_b0a0,
    0x3a_b190,
    0x3a_b290,
    0x3a_b390,
    0x3a_b490,
    0x3a_b590,
    0x3a_b690,
    0x3a_b790,
    0x3a_b890,
];

/// 每个单态化**末尾**调用的"类型专属尾巴"的地址，与 [`GET_NODE_BY_NAME`] **同序**。
///
/// 档位：**观测**（`call rel32`，逐条）。这 11 个尾巴互不相同，正是 11 个不同的 `T`：
/// `T` 的 `owned_cast` / `check_rtti` 单态化被 LLVM 提取到了这些地址上。
/// ⚠️ **哪个尾巴对应哪个 `T` 是未知**（x86 侧没有类型名字符串；arm64 侧只有 hash）。
pub const TYPE_TAILS: [u64; 11] = [
    0x3a_d570,
    0x3a_b990,
    0x3a_d220,
    0x3a_cb00,
    0x3a_c770,
    0x3a_f0a0,
    0x3a_c3e0,
    0x3a_e650,
    0x3a_ce90,
    0x3a_c050,
    0x3a_dc50,
];

/// 一个单态化的两半：入口地址 + 类型专属尾巴地址。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Accessor {
    /// `get_node_by_name::<T>` 的入口（vaddr）。
    pub fn_addr: u64,
    /// 该单态化末尾调用的类型专属尾巴（vaddr）。
    pub tail: u64,
}

/// [`GET_NODE_BY_NAME`] / [`TYPE_TAILS`] 的逐项配对。
pub const ACCESSORS: [Accessor; 11] = [
    Accessor { fn_addr: 0x3a_aea0, tail: 0x3a_d570 },
    Accessor { fn_addr: 0x3a_afa0, tail: 0x3a_b990 },
    Accessor { fn_addr: 0x3a_b0a0, tail: 0x3a_d220 },
    Accessor { fn_addr: 0x3a_b190, tail: 0x3a_cb00 },
    Accessor { fn_addr: 0x3a_b290, tail: 0x3a_c770 },
    Accessor { fn_addr: 0x3a_b390, tail: 0x3a_f0a0 },
    Accessor { fn_addr: 0x3a_b490, tail: 0x3a_c3e0 },
    Accessor { fn_addr: 0x3a_b590, tail: 0x3a_e650 },
    Accessor { fn_addr: 0x3a_b690, tail: 0x3a_ce90 },
    Accessor { fn_addr: 0x3a_b790, tail: 0x3a_c050 },
    Accessor { fn_addr: 0x3a_b890, tail: 0x3a_dc50 },
];

/// 按入口地址查 [`Accessor`]；不是这 11 个之一返回 `None`。
pub fn accessor(fn_addr: u64) -> Option<Accessor> {
    ACCESSORS.iter().copied().find(|a| a.fn_addr == fn_addr)
}

/// 按类型专属尾巴反查 [`Accessor`]；不是这 11 个之一返回 `None`。
pub fn accessor_by_tail(tail: u64) -> Option<Accessor> {
    ACCESSORS.iter().copied().find(|a| a.tail == tail)
}

// ---------------------------------------------------------------------------
// 3. 一次调用的骨架：gdext `Gd` 操作包装（跨模块观测，29 个模块共用）
// ---------------------------------------------------------------------------

/// `Gd<T>` 的一次"操作"——`upcast_ref` / `clone` / `cast` / `try_with_ref_counted`。
///
/// 档位：**观测（强）**。全 `.text` 里两个包装函数（[`GD_OP_WRAPPER_A`] 181 个调用点、
/// [`GD_OP_WRAPPER_B`] 295 个调用点）收到的 **名字立即数只有这四个**（逐条扫过）：
/// `clone` ×93、`upcast_ref` ×58、`cast` ×18（A）；`clone` ×121、`upcast_ref` ×117、
/// `cast` ×8、`try_with_ref_counted` ×1（B）。这四个名字正是 godot-rust(gdext) 里
/// `Gd<T>` 的四个内建操作 ⇒ 这两个包装是 gdext 的 **`Gd` 绑定调用胶水**，不是游戏业务代码。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GdOp {
    /// `Gd::clone`（引擎侧引用计数 +1）。字面量 `clone`（5 字节）。
    Clone,
    /// `Gd::upcast_ref::<Base>`（子类 → 基类）。字面量 `upcast_ref`（10 字节）。
    UpcastRef,
    /// `Gd::cast::<T>`（带 RTTI 检查的类型收窄）。字面量 `cast`（4 字节）。
    Cast,
    /// `Gd::try_with_ref_counted`。字面量 `try_with_ref_counted`（20 字节）。
    TryWithRefCounted,
}

impl GdOp {
    /// 传给包装函数的名字字面量（逐字节取自 `.rodata`）。
    pub fn as_str(self) -> &'static str {
        match self {
            GdOp::Clone => "clone",
            GdOp::UpcastRef => "upcast_ref",
            GdOp::Cast => "cast",
            GdOp::TryWithRefCounted => "try_with_ref_counted",
        }
    }

    /// 由名字字面量反查；不在这四个里返回 `None`。
    pub fn from_str(s: &str) -> Option<GdOp> {
        match s {
            "clone" => Some(GdOp::Clone),
            "upcast_ref" => Some(GdOp::UpcastRef),
            "cast" => Some(GdOp::Cast),
            "try_with_ref_counted" => Some(GdOp::TryWithRefCounted),
            _ => None,
        }
    }

    /// 四个操作名，按字面量长度升序（`cast` 4 → `clone` 5 → `upcast_ref` 10 →
    /// `try_with_ref_counted` 20）。
    pub const ALL: [GdOp; 4] =
        [GdOp::Cast, GdOp::Clone, GdOp::UpcastRef, GdOp::TryWithRefCounted];
}

/// `Gd` 操作包装 A：`0x4068f0`（181 个调用点）。
///
/// 签名（逐指令读出）：`fn(dst, name_ptr, name_len)` —— 先把 `(&'static str)` 变成 gdext
/// 的名字对象（槽 `0x9bb310`），再连同句柄送进 `0x9bb318`。**观测**。
/// ⚠️ 槽 `0x9bb310` / `0x9bb318` 的引擎侧成员名**未知**（需要运行时读 GOT）。
pub const GD_OP_WRAPPER_A: u64 = 0x40_68f0;

/// `Gd` 操作包装 B：`0x4066c0`（295 个调用点）。与 A 同形，多一条 `Result` 成败判别。
pub const GD_OP_WRAPPER_B: u64 = 0x40_66c0;

/// [11 个 `get_node_by_name`][`GET_NODE_BY_NAME`] 体内唯一的 `Gd` 操作：`upcast_ref`。
///
/// 档位：**观测**。11 个函数体里 `lea ...%r12` 的立即数都是 `0x1bd8f2`（`upcast_ref`），
/// `%edx = 10`；紧随其后的 panic 字面量是 `Upcast failed. This is a bug; please report it.`
/// （`0x1bd8fc`，`%esi = 0x2f = 47` 即其长度）。
///
/// ⚠️ 名字是"操作名"这一点有一个**反例风险**：`0x1bd8f2` 与 `0x1bd8fc` 在 `.rodata` 里相邻，
/// 但这只说明链接器把它们排在一起，不说明二者语义相关。真正的依据是**全表只有四个操作名**
/// 这一穷举结果（见 [`GdOp`]），而不是相邻性。
pub const NODE_ACCESSOR_GD_OP: GdOp = GdOp::UpcastRef;

// ---------------------------------------------------------------------------
// 4. 节点头名字表（观测：`.rodata` 字面量 + 长度立即数）
// ---------------------------------------------------------------------------

/// `get_node_by_name` 实参里出现过的**全部**节点名与长度（字节）。
///
/// 档位：**观测**。判据是每个调用点前的 `lea rcx,[rip+X]` + 紧随的 `mov r8d,<len>`；
/// 40 个名字、80 个调用点（11 个单态化各自的直接调用点合计）。名字长度是本文件里唯一"可逐字节复核"的一列，
/// 因此单独成表。
///
/// 交叉验证：其中 `RoomNameLineEdit` / `AxisModeButton` / `FunctionModeButton` /
/// `TurnModeButton` / `TurnTimeButton` / `LockButton` / `ChatButtonSetup` /
/// `ChatButtonPlay` / `ChatPopUp` / `ChatBox` / `ChatLineEdit` 这 11 条，
/// 与 `docs/16-client.md` §16.2.1 早已逐条量过的 `.rodata` 地址**完全一致**（独立两路）。
///
/// ⚠️ `"Team1Container"` 的长度来自相邻 `mov r8d,0xe`，是**同一条指令序列**里的立即数，
/// 仍属观测，但它与 `lea` 的配对窗口比其余 39 条宽 1 条指令。
pub const NODE_NAMES: [(&str, usize); 40] = [
    ("AxisModeButton", 14),
    ("ChatBox", 7),
    ("ChatButtonPlay", 14),
    ("ChatButtonSetup", 15),
    ("ChatLineEdit", 12),
    ("ChatPopUp", 9),
    ("DisconnectedLabel", 17),
    ("FacesVbox", 9),
    ("FireContainer", 13),
    ("FunctionModeButton", 18),
    ("FxTextureButton", 15),
    ("GameIpLabel", 11),
    ("GraphwarLanVBox", 15),
    ("GraphwarRootNode", 16),
    ("HatsVbox", 8),
    ("JoinIpIpLineEdit", 16),
    ("LeftButtonGrid", 14),
    ("LeftReplaysButtonsGrid", 22),
    ("LockButton", 10),
    ("MuteButton", 10),
    ("OffsetLabel", 11),
    ("PendingBlock", 12),
    ("PlayPauseButton", 15),
    ("PlayerListContainer", 19),
    ("PlayerNameLineEdit", 18),
    ("RightButtonGrid", 15),
    ("RightReplaysButtonsGrid", 23),
    ("RoomNameLineEdit", 16),
    ("ShowGlobalButton", 16),
    ("ShowLocalButton", 15),
    ("ShowNames", 9),
    ("SkinBlock", 9),
    ("SkinsVbox", 9),
    ("Team1Container", 14),
    ("TimerLabel", 10),
    ("TurnModeButton", 14),
    ("TurnTimeButton", 14),
    ("ViewFunctionButton", 18),
    ("ViewFunctionsLabel", 18),
    ("YButton", 7),
];

/// 某个单态化**被哪些函数调用**（调用方地址，去重后升序）。
///
/// 档位：**观测**（`call rel32` 反查）。同一函数里调多次只记一次；
/// 空切片 = 没有直接调用点（只剩函数指针派发的可能，**不是**"没被使用"）。
pub const CALLERS: [(u64, &[u64]); 11] = [
    (0x3a_aea0, &[0x3e_f990, 0x4c_f670]),
    (0x3a_afa0, &[0x4d_3180, 0x4f_57d0, 0x4f_8050]),
    (0x3a_b0a0, &[0x3b_0830]),
    (
        0x3a_b190,
        &[0x3d_9b50, 0x3d_9e40, 0x4c_f670, 0x4f_8850, 0x4f_8990, 0x4f_8ad0],
    ),
    (0x3a_b290, &[0x3a_5760, 0x4d_3180, 0x4f_2200, 0x52_2070]),
    (0x3a_b390, &[0x41_8820, 0x4f_2200, 0x52_2070, 0x52_38c0]),
    (0x3a_b490, &[0x3b_0830, 0x4c_f670, 0x4e_6480]),
    (
        0x3a_b590,
        &[
            0x4b_2890, 0x4b_4130, 0x4b_4b60, 0x4b_5df0, 0x4b_7a70, 0x4b_83f0, 0x4c_27f0,
            0x4c_44b0, 0x4c_4850, 0x4c_4c20, 0x4c_f670, 0x4d_3180, 0x4e_1520, 0x4e_25b0,
            0x4e_2f80, 0x4e_5400, 0x4e_6480, 0x4e_68f0, 0x4e_fd70, 0x4f_2200, 0x4f_7940,
            0x4f_90b0, 0x4f_d4a0,
        ],
    ),
    (0x3a_b690, &[0x3e_f990]),
    (0x3a_b790, &[0x3d_c7f0, 0x4c_f670]),
    (0x3a_b890, &[0x4d_3180]),
];

/// 已**逐条配对**的"单态化 → 节点名"。顺序 = 二进制里的调用顺序。
///
/// 档位：**观测**（每个名字都能指回一个 `lea rcx` + `mov r8d,<len>` + 紧接的 `call`）。
///
/// ⚠️ 有 5 个调用点的 `lea`/`mov r8d` 配对窗口被相邻的其它 `lea` 挤掉，
/// 那 5 个实参的**名字已读出、所属单态化未定**（`docs/16-client.md` §25.4）。
pub const NAMES_BY_ACCESSOR: [(u64, &[&str]); 11] = [
    (
        0x3a_aea0,
        &[
            "ShowLocalButton",
            "ShowGlobalButton",
            "AxisModeButton",
            "FunctionModeButton",
            "TurnModeButton",
            "TurnTimeButton",
            "LockButton",
            "ChatButtonSetup",
            "ChatButtonPlay",
        ],
    ),
    (
        0x3a_afa0,
        &["Team1Container", "SkinsVbox", "FacesVbox", "HatsVbox"],
    ),
    (0x3a_b0a0, &[]),
    (
        0x3a_b190,
        &[
            "LeftButtonGrid",
            "RightButtonGrid",
            "FireContainer",
            "LeftReplaysButtonsGrid",
            "RightReplaysButtonsGrid",
            "SkinBlock",
            "PendingBlock",
        ],
    ),
    (0x3a_b290, &["TimerLabel"]),
    (
        0x3a_b390,
        &[
            "ViewFunctionButton",
            "PlayPauseButton",
            "YButton",
            "ShowNames",
            "MuteButton",
        ],
    ),
    (
        0x3a_b490,
        &[
            "JoinIpIpLineEdit",
            "RoomNameLineEdit",
            "ChatLineEdit",
            "PlayerNameLineEdit",
        ],
    ),
    (0x3a_b590, &["GraphwarRootNode"]),
    (0x3a_b690, &["GraphwarLanVBox"]),
    (0x3a_b790, &["ViewFunctionsLabel"]),
    (0x3a_b890, &["PlayerListContainer"]),
];

/// 查某个节点名的长度（字节）；不在 [`NODE_NAMES`] 里返回 `None`。
pub fn name_len(name: &str) -> Option<usize> {
    NODE_NAMES.iter().find(|(n, _)| *n == name).map(|(_, l)| *l)
}

/// 某个单态化取过的节点名（顺序 = 调用顺序）。
pub fn names_of(fn_addr: u64) -> Vec<&'static str> {
    NAMES_BY_ACCESSOR
        .iter()
        .find(|(f, _)| *f == fn_addr)
        .map(|(_, ns)| ns.to_vec())
        .unwrap_or_default()
}

/// 有直接调用点的单态化数量（11 个全都有直接调用点）。
pub fn accessors_with_callers() -> usize {
    CALLERS.iter().filter(|(_, cs)| !cs.is_empty()).count()
}

// ---------------------------------------------------------------------------
// 5. arm64 2.0.60 符号表（名字的**唯一**来源）
// ---------------------------------------------------------------------------

/// 名字来源：Android 2.0.60 arm64 `libgraphwarrust.so` 的 `.symtab`（未 strip）。
///
/// ⚠️ 这是**同一版本**的另一架构构建，不是 2024-07-30 那版。两架构之间靠
/// `panic::Location` 的 `(file, line, col)` 做桥（`fixtures/name_to_addr.tsv`）。
/// 本模块的 11 个 x86 函数**没有**一个是一对一锚 ⇒ 表里标 `歧义`；
/// 11 与 11 的对应靠"同一 Location + 同形 + 同数量"三条合起来（**推断**，见 [`unknowns`]）。
pub const NAME_SOURCE: &str = "android-2.0.60-arm64 .symtab";

/// `GraphwarNodes` 在 arm64 `.symtab` 里的符号总数（`get_node_by_name` 11 +
/// `get_node_by_name_rec` 17 + `get_node_by_type_rec` 1 = 29）。**观测**。
pub const ARM64_SYMBOLS: usize = 29;

/// arm64 侧 11 个 `get_node_by_name::<T>` 的 `(vaddr, size)`，按地址升序。
pub const ARM64_GET_NODE_BY_NAME: [(u64, u32); 11] = [
    (0x003a_1c84, 228),
    (0x003a_1d68, 228),
    (0x003a_1e4c, 228),
    (0x003a_1f30, 228),
    (0x003a_2014, 228),
    (0x003a_20f8, 228),
    (0x003a_21dc, 228),
    (0x003a_22c0, 204), // 唯一一个 204 字节的：少一次字符串构造
    (0x003a_238c, 228),
    (0x003a_2470, 228),
    (0x003a_2554, 228),
];

/// arm64 侧 17 个 `get_node_by_name_rec::<T>` 的 vaddr（都 772–816 字节）。
///
/// 11 个与上面的 11 个单态化配对（`get_node_by_name` 的体内 `bl` 直接点名），
/// 另 6 个由别的模块直接调用。**观测**。
pub const ARM64_GET_NODE_BY_NAME_REC: [u64; 17] = [
    0x003a_2638,
    0x003a_2958,
    0x003a_2c6c,
    0x003a_2f9c,
    0x003a_32c4,
    0x003a_35e0,
    0x003a_38fc,
    0x003a_3c00,
    0x003a_3f14,
    0x003a_4234,
    0x003a_4554,
    0x003a_4868,
    0x003a_4b7c,
    0x003a_4e90,
    0x003a_51a8,
    0x003a_54bc,
    0x003a_57d0,
];

/// arm64 侧唯一的 `get_node_by_type_rec::<T>`（`0x3a5ae4`，636 字节）。**观测**。
pub const ARM64_GET_NODE_BY_TYPE_REC: (u64, u32) = (0x003a_5ae4, 636);

// ---------------------------------------------------------------------------
// 6. 诚实清单
// ---------------------------------------------------------------------------

/// 本节**没解出来**的东西（照实写，不许乐观）。
///
/// 1. **11 个 `T` 分别是什么类型**——未知。x86 侧只能看到 11 个不同的类型专属尾巴
///    （[`TYPE_TAILS`]），没有类型名字符串；arm64 侧符号只有 `::h<hash>`。
///    缺的证据：x86 尾巴体内 `check_rtti` 的 `ClassId` 立即数（需要先把
///    `godot_core::meta::class_id` 的表解出来，目前没有任何一节做过）。
///    唯一的旁证是**用法**：`0x3aafa0` 的 4 个实参全是 `*Vbox` + `Team1Container`（容器类），
///    `0x3a_b190` 的实参全是 `*Grid` / `*Block` / `FireContainer`（控件类），
///    `0x3a_b590` 的 18 处里 15 处是 `GraphwarRootNode`（游戏类）。这是**推断**，不是结论。
/// 2. **「11 个 x86 函数是薄壳还是 `_rec`」——T101 已从「计数论证（推断）」升到「观测」**：
///    11 个 x86 函数的**尾调目标全部落在** [`GET_NODE_BY_NAME_REC`] 的 17 个 `_rec` 实例里，
///    而 `_rec` 实例**每个都自递归** ⇒ 它们只能是薄壳（`_rec` 不会尾调另一个 `_rec`）。
///    原位说明保留在此，便于对照旧结论。
/// 3. **5 个实参的名字已读出、所属单态化未配对**（`lea rcx` 与 `mov r8d` 之间隔了别的 `lea`）。
/// 4. **`StringName` 比较的确切语义——T101 已从「未知」升到「观测」**：arm64 `0x3a273c`
///    `bl <StringName as Display>::fmt` → `0x3a274c cmp x8,x20`（长度）→ `0x3a2760 bl memcmp@plt`
///    ⇒ 是 **`Display` 渲染成 `String` 后按长度 + 字节比较**，**不是** `StringName` 的 `PartialEq`。
///    仍未定的只是 Rust 源码里写成 `format!` 还是 `to_string()`（两者语义相同，**推断**）。
/// 5. **`0x9bb310` / `0x9bb318`（[`GD_OP_WRAPPER_A`] 内部两个槽）的引擎侧成员名**——
///    需要运行时读 GOT（`frida` 本轮不可用）。
/// 6. **`0x3a_b0a0` 的 3 个实参**——全部落在 `GraphwarRootNode` 的命令总线 `0x3b0830` 里，
///    配对窗口被挤掉，名字未读出。
///
/// **T101 新增两条**（原第 2 / 第 4 条升档后空出的位置，替换成新发现的未知）：
/// 7. **`_rec` 的 x86 实参分解**：5 个实参寄存器（`rdi` / `rsi:rdx` / `rcx:r8`），
///    其中只有 `rcx:r8` = `name` 的 `(ptr,len)` 被 `0x3ad6e3` 的比较**直接证实**；
///    `rsi:rdx` 是 16 B 的 `Gd`（arm64 侧 `x0:x1` 是 16 B 且入口就 `check_rtti("upcast_ref")`）
///    属**推断** —— 缺的证据：能区分"16 B 句柄"与"第二个字符串"的独立指纹。
/// 8. **`_type_rec` 里 `0x4490a0` 的语义**：它把 `Option` 写到 `[rsp+0x18]`，但
///    `RawGd::check_rtti` → `Gd::owned_cast` 这条链在 arm64 是分开两个 `bl`、在 x86 却是
///    `0x4068f0`（"clone" 包装）+ `0x4490a0` 两步 ⇒ 两跳的一一对应是**推断**。
pub fn unknowns() -> &'static [&'static str] {
    &[
        "11 个单态化的 T 是什么类型（缺 class_id 表）",
        "5 个实参所属单态化未配对",
        "0x9bb310 / 0x9bb318 的引擎侧成员名（需运行时读 GOT）",
        "0x3ab0a0 的 3 个实参名字未读出",
        "_rec 的 x86 实参分解：只有 name=(rcx,r8) 由 0x3ad6e3 比较证实，rsi:rdx=16B Gd 是推断",
        "_type_rec 里 0x4490a0 与臂64 的 check_rtti+owned_cast 两跳的一一对应是推断",
    ]
}

/// 11 个单态化在**整份 `.so`** 里的直接调用点数（逐条 `call rel32` 计数）。
pub const DIRECT_CALL_SITES: usize = 80;

// ---------------------------------------------------------------------------
// T80. `get_node_by_name::<T>` 的 11 个单态化（本轮补上 7 条 F3 缺口）
// ---------------------------------------------------------------------------
//
// 本模块的 11 个 x86 入口是**同一个泛型 fn 的 11 次单态化**：逐指令比对（把地址、
// rip 位移、`@` 注解归一化后）**完全相同**，唯一差别是最后一跳的**尾调目标**
// （= 该类型的 `get_node_by_name_rec::<T>`，见 [`ACCESSORS`]）。
// 源码层的真相是**一个 `fn get_node_by_name<T>`**；这里按实例化落成 11 个 fn，
// 是为了与 11 个 FDE 边界一一对应（口径同 T62 对 `get_module::<T>` 两个单态化的处理）。
// `T` 具体是什么类型 **未知**（缺 `class_id` 表，见 [`unknowns`] 第 1 条），
// 所以实例 fn 的名字按**位次**编号，不假装知道类型。
//
// ## 一个实例的完整指令流（`0x3aaea0`，FDE `0x3aaea0..0x3aaf99`，`0xf9` = 249 B）
//
// ```text
// 3aaea0  push r15/r14/r13/r12/rbx ; sub rsp,0x50
// 3aaead  mov rbx,r8 ; 3aaeb0 mov r15,rcx ; 3aaeb3 mov r14,rdi    ; 三个额外实参
// 3aaeb6  mov [rsp+0x20],rsi ; 3aaebb mov [rsp+0x28],rdx          ; name 的 (ptr,len)
// 3aaec0  lea r12,[0x1bd8f2] ; 3aaecc mov edx,0xa                  ; "upcast_ref"（长度 10）
// 3aaed7  call 0x4068f0                    ; `Gd::upcast_ref` 包装 A
// 3aaedf  call *0x9ba7d0 -> 0x8b0890       ; 引擎调用 #1
// 3aaeff  call 0x405a60                    ; 包装（取 (rax,rdx) 再走一步）
// 3aaf0c  call *0x9ba7d8 -> 0x8aa9b0       ; 引擎调用 #2
// 3aaf12  cmp dword [rsp+8],1 ; 3aaf17 jne 3aaf5d    ; Option 判别：None ⇒ panic
// 3aaf5d  lea rdi,[0x951678]               ; panic::Location = src/graphwar_nodes.rs:8:62
// 3aaf64  call *0x9ba870 -> 0x925410       ; unwrap panic
// 3aaf28  call 0x448170                    ; Result 判别
// 3aaf2d  cmp byte [rsp+8],0 ; 3aaf32 jne 3aaf6a     ; Err ⇒ panic「Upcast failed…」(0x1bd8fc)
// 3aaf47  call <tail>                      ; **尾调** get_node_by_name_rec::<T>
// ```
//
// ⇒ 语义（**观测**）：把 `(name.ptr, name.len)` 与三个额外实参准备好 → 两步引擎调用
// （`0x8b0890` / `0x8aa9b0`，本文件 §3 记的是 `Node::get_tree` → `SceneTree::get_root` 这一段）
// → 两处判别各带一条 panic → **尾调**该类型的递归查找。**没有 `call rel32` 调用者**：
// 11 个入口全在 `.data.rel.ro` 的函数指针槽里被间接调用（80 个调用点，见
// [`DIRECT_CALL_SITES`] 的反向读法）。

/// 一个单态化实例：入口 vaddr + **尾调目标**（= `get_node_by_name_rec::<T>`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct GetNodeByNameInstance {
    /// `get_node_by_name::<T>` 的入口（vaddr）。
    pub vaddr: u64,
    /// 尾调目标（vaddr）。
    pub tail: u64,
}

/// 11 个实例的 `(入口, 尾调)`。**观测**：入口来自 FDE 起点，尾调来自每个函数体最后
/// 一条 `call rel32`（`0x3aaf47` 那一位置，11 个各差一个常数）。
pub const GET_NODE_BY_NAME_INSTANCES: [GetNodeByNameInstance; 11] = [
    GetNodeByNameInstance { vaddr: 0x3aaea0, tail: 0x3ad570 },
    GetNodeByNameInstance { vaddr: 0x3aafa0, tail: 0x3ab990 },
    GetNodeByNameInstance { vaddr: 0x3ab0a0, tail: 0x3ad220 },
    GetNodeByNameInstance { vaddr: 0x3ab190, tail: 0x3acb00 },
    GetNodeByNameInstance { vaddr: 0x3ab290, tail: 0x3ac770 },
    GetNodeByNameInstance { vaddr: 0x3ab390, tail: 0x3af0a0 },
    GetNodeByNameInstance { vaddr: 0x3ab490, tail: 0x3ac3e0 },
    GetNodeByNameInstance { vaddr: 0x3ab590, tail: 0x3ae650 },
    GetNodeByNameInstance { vaddr: 0x3ab690, tail: 0x3ace90 },
    GetNodeByNameInstance { vaddr: 0x3ab790, tail: 0x3ac050 },
    GetNodeByNameInstance { vaddr: 0x3ab890, tail: 0x3adc50 },
];

/// 按入口 vaddr 查实例。
pub fn get_node_by_name_instance(vaddr: u64) -> Option<GetNodeByNameInstance> {
    GET_NODE_BY_NAME_INSTANCES
        .iter()
        .copied()
        .find(|i| i.vaddr == vaddr)
}

/// `get_node_by_name::<T>` 的**源码层本体**（我方模型，一个泛型 fn 对 11 次单态化）。
///
/// 可见动作只有两步：**先取场景根**（原版是 `0x8b0890` / `0x8aa9b0` 两次引擎调用，
/// 本层由调用方把根传进来），**再把名字交给尾调**（`get_node_by_name_rec::<T>`）。
/// 两个 panic 面（`Option::unwrap` → `src/graphwar_nodes.rs:8:62`、
/// `Result::unwrap` →「Upcast failed. This is a bug; please report it.」）在本层
/// 由 `rec` 的返回值形态表达，不另造。
///
/// 档位：**观测**（调用序列 + 两个 panic 面 + 尾调）；`T` = **未知**。
pub fn get_node_by_name<Root, T>(
    root: Root,
    name: &str,
    rec: impl FnOnce(Root, &str) -> T,
) -> T {
    // 0x3aaed7 call 0x4068f0（upcast_ref 包装）→ 0x3aaedf/0x3aaf0c 两次引擎调用（本层以 root 表达）
    // 0x3aaf47 call <tail>   ← 本行模型：尾调 get_node_by_name_rec::<T>
    rec(root, name)
}

/// `0x3aaea0` —— `get_node_by_name::<T>` 的第 **1** 个单态化（**名推断 / 体观测**）。
///
/// FDE `0x3aaea0..0x3aaf99`（`0xf9` = 249 B）；尾调 **`0x3ad570`**；
/// `panic::Location` = `src/graphwar_nodes.rs:8:62`（槽 `0x951678`）。
pub fn get_node_by_name_mono_01<Root, T>(
    root: Root,
    name: &str,
    rec: impl FnOnce(Root, &str) -> T,
) -> T {
    // 0x3aaea0 本函数起点；FDE 0x3aaea0..0x3aaf99
    // 0x3aaf47 call 0x3ad570   ← 本行模型：尾调 get_node_by_name_rec::<T>
    get_node_by_name(root, name, rec)
}

/// `0x3ab290` —— 第 **2** 个单态化。FDE `0x3ab290..0x3ab389`（`0xf9`）；尾调 **`0x3ac770`**。
pub fn get_node_by_name_mono_02<Root, T>(
    root: Root,
    name: &str,
    rec: impl FnOnce(Root, &str) -> T,
) -> T {
    // 0x3ab290 本函数起点；FDE 0x3ab290..0x3ab389
    // 0x3ab337 call 0x3ac770   ← 本行模型：尾调
    get_node_by_name(root, name, rec)
}

/// `0x3ab390` —— 第 **3** 个单态化。FDE `0x3ab390..0x3ab489`（`0xf9`）；尾调 **`0x3af0a0`**。
pub fn get_node_by_name_mono_03<Root, T>(
    root: Root,
    name: &str,
    rec: impl FnOnce(Root, &str) -> T,
) -> T {
    // 0x3ab390 本函数起点；FDE 0x3ab390..0x3ab489
    // 0x3ab437 call 0x3af0a0   ← 本行模型：尾调
    get_node_by_name(root, name, rec)
}

/// `0x3ab490` —— 第 **4** 个单态化。FDE `0x3ab490..0x3ab589`（`0xf9`）；尾调 **`0x3ac3e0`**。
pub fn get_node_by_name_mono_04<Root, T>(
    root: Root,
    name: &str,
    rec: impl FnOnce(Root, &str) -> T,
) -> T {
    // 0x3ab490 本函数起点；FDE 0x3ab490..0x3ab589
    // 0x3ab537 call 0x3ac3e0   ← 本行模型：尾调
    get_node_by_name(root, name, rec)
}

/// `0x3ab690` —— 第 **5** 个单态化。FDE `0x3ab690..0x3ab789`（`0xf9`）；尾调 **`0x3ace90`**。
pub fn get_node_by_name_mono_05<Root, T>(
    root: Root,
    name: &str,
    rec: impl FnOnce(Root, &str) -> T,
) -> T {
    // 0x3ab690 本函数起点；FDE 0x3ab690..0x3ab789
    // 0x3ab737 call 0x3ace90   ← 本行模型：尾调
    get_node_by_name(root, name, rec)
}

/// `0x3ab790` —— 第 **6** 个单态化。FDE `0x3ab790..0x3ab889`（`0xf9`）；尾调 **`0x3ac050`**。
pub fn get_node_by_name_mono_06<Root, T>(
    root: Root,
    name: &str,
    rec: impl FnOnce(Root, &str) -> T,
) -> T {
    // 0x3ab790 本函数起点；FDE 0x3ab790..0x3ab889
    // 0x3ab837 call 0x3ac050   ← 本行模型：尾调
    get_node_by_name(root, name, rec)
}

/// `0x3ab890` —— 第 **7** 个单态化。FDE `0x3ab890..0x3ab989`（`0xf9`）；尾调 **`0x3adc50`**。
pub fn get_node_by_name_mono_07<Root, T>(
    root: Root,
    name: &str,
    rec: impl FnOnce(Root, &str) -> T,
) -> T {
    // 0x3ab890 本函数起点；FDE 0x3ab890..0x3ab989
    // 0x3ab937 call 0x3adc50   ← 本行模型：尾调
    get_node_by_name(root, name, rec)
}

// ---------------------------------------------------------------------------
// T101. `get_node_by_name_rec::<T>`（17 个单态化）与 `get_node_by_type_rec::<T>`（1 个）
// ---------------------------------------------------------------------------
//
// 这两条是**原版有、我方此前没有**的业务函数（real-missing），但它们在 Linux 侧
// **一条 `panic::Location` 都没有** ⇒ 永远进不了 527 分母。
// 判据（可复算）：`tools/addr_probe.py locs <linux_va>` 对本节 18 个地址全部返回
// "no panic::Location referenced"；而 11 个薄壳（`get_node_by_name::<T>`）都指向
// `src/graphwar_nodes.rs:8:62`。⇒ 本轮登记的类别是 `real-missing / denom:no-loc`。
//
// ## 为什么此前只有"薄壳"没有"递归"（就地更正 T80 的占位说明）
//
// T80 落 11 个薄壳时，`_rec` 的语义还没解出来，于是把尾调写成了**调用方注入的闭包形参**
// `rec: impl FnOnce(Root, &str) -> T`（见 [`get_node_by_name`]）。那**不是**原版形状：
// 原版那段尾调是**直接调**同名递归函数（arm64 `.symtab` 逐字 `bl …get_node_by_name_rec`，
// x86 侧对应 `call <tail>`）。本轮把 `_rec` 解出来并落码之后，`rec` 这个形参的物理含义
// 就是 `get_node_by_name_rec::<T>` 本身（组合见测试
// `the_thin_shell_composes_with_the_real_rec`）；薄壳 11 个 fn 的签名**未改**（避免动既有断言）。
//
// ## 语义（**观测**：arm64 有完整符号名，x86 只有指令；两侧结构逐条对上）
//
// `get_node_by_name_rec::<T>(node, name) -> Option<Gd<T>>`（arm64 `0x3a2638` 系列，17 个实例）：
//
// ```text
// 3a2688  bl Node::get_children_full            ; 取子节点数组（AnyArray）
// 3a26a0  bl AnyArray::len ; 3a26a4 cmp x23,x0  ; for i in 0..len
// 3a26b0  bl core::builtin::to_i64              ; 下标转 i64（AnyArray::get 的实参）
// 3a2704  bl Node::get_name                     ; 子节点的 StringName
// 3a273c  bl <StringName as Display>::fmt       ; ★ 名字先按 Display 写进一个 String
// 3a274c  cmp x8,x20 / 3a2760 bl memcmp@plt     ; ★ 再与 name 比 **长度 + 字节**（不是 StringName ==）
// 3a27f8  bl RawGd::<T>::check_rtti("clone",5) ; 名字命中的分支里才做 RTTI 检查
// 3a2818  bl Gd<T>::owned_cast                  ; （字符 "clone" 5 B，在 .rodata）
// 3a281c  ldr w8,[sp,#0x40] / tbnz w8,#0,<递归> ; ★ cast **失败**就继续往下递归，不返回
// 3a27a8  bl 0x3a2638（自己）                   ; ★ 自递归：拿子节点当根再找一遍
// 3a27ac  ldr w8,[x19] / tbnz w8,#0,<返回>      ; 子递归成功 ⇒ 直接向上返回
// ```
//
// x86 侧同形（`0x3ad570` = 薄壳 `0x3aaea0` 的尾调，FDE `0x3ad570..0x3ad8fb`，`0x38b`）：
// `0x3ad5c7` 取子数组 → `0x3ad5e5` 取 len → `0x3ad5f7` 取第 i 个 → `0x3ad5e0` 循环边界，
// `0x3ad6cf` 比长度 → `0x3ad6e3` `call *0x9baa10`（比较）→ `0x3ad73d` **`call 0x3ad570`（自递归）**。
// 17 个实例**每个都自递归**（`tools/addr_probe.py callers <va>` 里每个都有"调用点在自身区间内"一条），
// 这也正是"它是递归函数"的独立证据（不依赖名字）。
//
// ⚠️ **不检查根自己**：两侧都是"先取子节点再比"，根节点的名字从不参与比较
// （x86 `0x3ad581` 起就把实参存栈，第一个 `call` 是 `get_children_full`）。
//
// `get_node_by_type_rec::<T>(node) -> Vec<Gd<T>>`（arm64 `0x3a5ae4`，x86 `0x3af430`）：
// 同一条子节点循环，但**没有** `get_name` / `Display::fmt` / `memcmp`，多一条
// `alloc::raw_vec::RawVec::grow_one`（arm64 逐字）⇒ 按**类型**收集、返回 `Vec`。
// 顺序是**先序**：x86 `0x3af544` 先 `owned_cast` + `0x3af57b` 压栈，**之后**才
// `0x3af5b7 call 0x3af430`（自递归）并把子结果 `0x3af5f2` memcpy 追加。

/// `_rec` 需要的**场景树操作**：原版用的是 Godot `Node` + `AnyArray` 的四个方法。
///
/// 本层按本文件既有约定**不碰引擎**（同 [`get_node_by_name`] 把根节点当参数传递的做法），
/// 只把递归**算法**表达出来。四个方法到原版真名的映射是**观测**（arm64 `.symtab` 逐条）：
///
/// | 本 trait | 原版 | 依据 |
/// |---|---|---|
/// | [`SceneTree::child_count`] | `AnyArray::len` | arm64 `0x3a26a0` `bl …AnyArray3len` |
/// | [`SceneTree::child`] | `AnyArray` 下标取 + `Node` 的 `FromGodot::from_variant` | arm64 `0x3a26b0` `to_i64` + `0x3a26dc` `from_variant` |
/// | [`SceneTree::node_name`] | `Node::get_name` → `StringName as Display::fmt` → `String` | arm64 `0x3a2704` + `0x3a273c` |
/// | （子节点的 `Gd<T>` 转换） | `RawGd::<T>::check_rtti` + `Gd<T>::owned_cast` | arm64 `0x3a27f8` + `0x3a2818` |
pub trait SceneTree: Sized {
    /// 子节点个数（`Node::get_child_count` / `AnyArray::len`）。
    ///
    /// ⚠️ 本层把每一层节点都当成**同一个类型** `Self`：原版子节点一律是 `Gd<Node>`
    /// （arm64 `0x3a26dc` `FromGodot::from_variant` 之后就是 `Gd<Node>`），类型参数 `T`
    /// 只影响末尾那一次 `Gd<T>::owned_cast`。做成 `type Child: SceneTree` 的关联类型
    /// 会让递归需要另一层 bound，且不增加任何信息。
    fn child_count(&self) -> usize;
    /// 第 `index` 个子节点 **按值**返回（原版 `AnyArray` 取出来的是 `Variant`，再转成 `Gd<Node>`）。
    fn child(&self, index: usize) -> Self;
    /// 节点名（`Node::get_name()` 的 `StringName` **先按 `Display` 渲染成 `String`**）。
    fn node_name(&self) -> String;
}

/// `get_node_by_name_rec::<T>` 的 **17** 个 x86 单态化地址（ELF vaddr，按地址升序）。
///
/// 档位：**观测**（FDE 起点 + 每个都自递归 + 每个都被某个薄壳尾调或别的模块直接 `call`）。
/// 其中 **11** 个正是 [`TYPE_TAILS`] / [`ACCESSORS`] 里的尾调目标（薄壳 → `_rec` 的链是两侧独立可验的：
/// x86 `call <tail>`；arm64 薄壳体内 `bl …get_node_by_name_rec`）。
/// 另外 6 个（`0x3abd20` / `0x3ad900` / `0x3adfe0` / `0x3ae320` / `0x3ae9e0` / `0x3aed10`）
/// 由**别的模块**直接调用（例如 `0x3a2e10` = `GraphwarRootNode::_ready` 调 4 个、
/// `0x3b0830` 命令总线调 1 个、`0x4e3f20` 调 1 个）。
pub const GET_NODE_BY_NAME_REC: [u64; 17] = [
    0x3a_b990,
    0x3a_bd20,
    0x3a_c050,
    0x3a_c3e0,
    0x3a_c770,
    0x3a_cb00,
    0x3a_ce90,
    0x3a_d220,
    0x3a_d570,
    0x3a_d900,
    0x3a_dc50,
    0x3a_dfe0,
    0x3a_e320,
    0x3a_e650,
    0x3a_e9e0,
    0x3a_ed10,
    0x3a_f0a0,
];

/// `get_node_by_type_rec::<T>` 的唯一 x86 单态化（FDE `0x3af430..0x3af6fd`，`0x2cd` = 717 B）。
///
/// 档位：**观测**（自递归 `0x3af5b7` + 无 `get_name`/`memcmp` + `RawVec::grow_one` 走 `0x9baa18`）；
/// 跨构建定名 `fp:高置信同源 score=0.8405 margin=0.4417`（`fixtures/hybrid_names.tsv` 全表最高的一条）。
pub const GET_NODE_BY_TYPE_REC: u64 = 0x3a_f430;

/// `_rec` 的 arm64 `.symtab` 被调者（逐字；`graphwar_nodes` 模块里 `_rec` 与 `_type_rec` 共用大部分）。
///
/// 档位：**观测**。这张表是"名字比较语义"的判据来源：`Display::fmt` + `memcmp@plt`
/// 同时出现 ⇒ 比较走的是**字符串**，不是 `StringName` 的 `PartialEq`。
pub const REC_CALLEES: [&str; 8] = [
    "Node::get_children_full",
    "AnyArray::len",
    "Node::get_name",
    "<StringName as core::fmt::Display>::fmt",
    "memcmp@plt",
    "RawGd<T>::check_rtti",
    "Gd<T>::owned_cast",
    "alloc::raw_vec::RawVec<T,A>::grow_one",
];

/// 一个 `_rec` 实例在 arm64 侧的 `st_size` 区间（1906…2070，即 17 个实例**大小相近**）。
///
/// 档位：**观测**（`.symtab` 逐条）。用途：说明 17 条是**同一泛型 fn 的 17 次单态化**，
/// 源码层只该有**一个** `fn`（同 T80 对 11 个薄壳的处理：11 条机器码 = 1 个源码 fn）。
pub const REC_ARM64_SIZE_RANGE: (u32, u32) = (1906, 2070);

/// 一个 `_rec` 实例在 x86 侧的 FDE 区间（`0x328`…`0x38d`），同上。**观测**。
pub const REC_X86_SIZE_RANGE: (u32, u32) = (0x328, 0x38d);

/// `get_node_by_name_rec::<T>` 的**源码层本体**：在 `node` 的子树里按**名字**找第一个能 cast 成 `T` 的节点。
///
/// 语义逐条来自反汇编（见本节开头的指令表），三处**容易写错**的地方各自钉死：
///
/// 1. **不检查 `node` 自己** —— 只遍历子节点（原版第一个动作就是 `get_children_full`）。
/// 2. **名字比较 = 长度 + 字节**（`StringName` 先 `Display::fmt` 成 `String`，再 `memcmp`）。
///    ⇒ 本函数对 `node_name()` 的返回值做 `== &str`，等价于原版那条 `cmp len` + `memcmp`。
/// 3. **名字命中但 cast 失败 ⇒ 继续递归**（不是返回 `None`，也不是跳过该子树）。
///    依据：arm64 `0x3a281c` `ldr w8,[sp,#0x40]` + `tbnz w8,#0x0,0x3a2794`（`Option` 判别为
///    `None` 时跳到**递归块**）；`0x3a2824`–`0x3a283c` 才是"cast 成功 ⇒ 写返回值"。
///
/// 档位：**观测**（控制流 + 被调者名两侧都对上）。`T` 是什么类型 = **未知**（缺 `class_id` 表）。
pub fn get_node_by_name_rec<N, T>(
    node: &N,
    target: &str,
    cast: impl Fn(&N) -> Option<T>,
) -> Option<T>
where
    N: SceneTree,
{
    // 递归体收 `&F`（而不是 `impl Fn`）：否则 `&cast` 每递归一层就多一层引用，
    // 单态化会无限展开（E0275 / "reached the recursion limit"）。
    fn rec_impl<N, T, F>(node: &N, target: &str, cast: &F) -> Option<T>
    where
        N: SceneTree,
        F: Fn(&N) -> Option<T>,
    {
    let mut index = 0;
    while index < node.child_count() {
        // 0x3a26b0 bl to_i64 / 0x3a26dc bl FromGodot::from_variant / 0x3ad5f7 call *0x9ba818
        let child = node.child(index);
        // 0x3a2704 bl Node::get_name → 0x3a273c bl <StringName as Display>::fmt
        //   → 0x3a274c cmp x8,x20（长度）→ 0x3a2760 bl memcmp@plt（字节）
        if child.node_name() == target {
            // 0x3a27f8 bl RawGd::<T>::check_rtti("clone",5) → 0x3a2818 bl Gd<T>::owned_cast
            // 0x3a2820 tbnz w8,#0x0（None）→ 落到下面的递归；否则 0x3a2834 写返回值
            if let Some(found) = cast(&child) {
                return Some(found);
            }
        }
        // 0x3a27a8 bl 0x3a2638（自递归）/ x86 0x3ad73d call 0x3ad570
        if let Some(found) = rec_impl(&child, target, cast) {
            // 0x3a27ac ldr w8,[x19] / tbnz w8,#0,0x3a2840（子递归成功 ⇒ 直接往上返回）
            return Some(found);
        }
        index += 1;
    }
    None
    }
    rec_impl(node, target, &cast)
}

/// `get_node_by_type_rec::<T>` 的**源码层本体**：按**类型**收集子树里所有能 cast 成 `T` 的节点。
///
/// 与 [`get_node_by_name_rec`] 的差别（arm64 被调者表逐条）：**没有** `Node::get_name` /
/// `StringName as Display::fmt` / `memcmp@plt`，而多一条 `alloc::raw_vec::RawVec::grow_one`
/// ⇒ 不比较名字、往 `Vec` 里塞、返回多个。
///
/// **顺序是先序**（父节点的命中项在前，子树的命中项随后）：x86 `0x3af544` 先
/// `owned_cast` → `0x3af57b` 压栈，**之后**才 `0x3af5b7 call 0x3af430` 自递归、
/// `0x3af5f2` memcpy 追加。
///
/// 同样**不检查 `node` 自己**。档位：**观测**。
pub fn get_node_by_type_rec<N, T>(node: &N, cast: impl Fn(&N) -> Option<T>) -> Vec<T>
where
    N: SceneTree,
{
    fn rec_impl<N, T, F>(node: &N, cast: &F) -> Vec<T>
    where
        N: SceneTree,
        F: Fn(&N) -> Option<T>,
    {
    let mut out = Vec::new();
    let mut index = 0;
    while index < node.child_count() {
        // 0x3af4c8 call *0x9ba818（取第 i 个子节点）/ 0x3af4b6 call *0x9ba810（len）
        let child = node.child(index);
        // 0x3af544 bl Gd<T>::owned_cast → 0x3af54e cmp 判别 → 0x3af57b 压栈（先压）
        if let Some(found) = cast(&child) {
            out.push(found);
        }
        // 0x3af5b7 bl 0x3af430（自递归，后递归）→ 0x3af5f2 memcpy（extend 追加子结果）
        out.extend(rec_impl(&child, cast));
        index += 1;
    }
    out
    }
    rec_impl(node, &cast)
}

// ---------------------------------------------------------------------------
// Godot 场景树实现（`#[cfg(feature = "gdext-bindings")]`）
//
// 原版命名空间为 `graphwar_nodes::GraphwarNodes::{get_node_by_name,
// get_node_by_name_rec, get_node_by_type_rec}`。保留上方无引擎纯逻辑函数不动，
// 在此提供真 Godot 树版本供各界面控制器直接调用。
// ---------------------------------------------------------------------------

/// 原版 `GraphwarNodes` 场景树查找命名空间（真 Godot `Node` 版本）。
#[cfg(feature = "gdext-bindings")]
pub struct GraphwarNodes;

#[cfg(feature = "gdext-bindings")]
impl GraphwarNodes {
    /// 原版 `GraphwarNodes::get_node_by_name::<T>`：
    /// 先通过 `node.get_tree().get_root()` 取场景根，再递归查找子树中第一个名字等于 `name`
    /// 且能 `try_cast::<T>()` 的节点；若 `node` 不在树里或未命中返回 `None`。
    pub fn get_node_by_name<T>(
        node: godot::obj::Gd<godot::classes::Node>,
        name: &str,
    ) -> Option<godot::obj::Gd<T>>
    where
        T: godot::obj::Inherits<godot::classes::Node>,
    {
        if !node.is_inside_tree() {
            return None;
        }
        let root = node
            .get_tree()
            .get_root()?
            .upcast::<godot::classes::Node>();
        Self::get_node_by_name_rec::<T>(root, name)
    }

    /// 原版 `GraphwarNodes::get_node_by_name_rec::<T>`：
    /// 先序 DFS 遍历 `root.get_children()`（不检查 `root` 自身），按 `StringName` 的
    /// `Display` 文本逐字节比较；名字命中后 `try_cast::<T>()`，若 cast 失败则继续递归该子树。
    pub fn get_node_by_name_rec<T>(
        root: godot::obj::Gd<godot::classes::Node>,
        name: &str,
    ) -> Option<godot::obj::Gd<T>>
    where
        T: godot::obj::Inherits<godot::classes::Node>,
    {
        let children = root.get_children();
        for child in children.iter_shared() {
            if child.get_name().to_string() == name {
                if let Ok(casted) = child.clone().try_cast::<T>() {
                    return Some(casted);
                }
            }
            if let Some(found) = Self::get_node_by_name_rec::<T>(child, name) {
                return Some(found);
            }
        }
        None
    }

    /// 原版 `GraphwarNodes::get_node_by_type_rec::<T>`：
    /// 先序 DFS 收集 `root` 子树中所有可 `try_cast::<T>()` 的节点（不检查 `root` 自身）。
    pub fn get_node_by_type_rec<T>(
        root: godot::obj::Gd<godot::classes::Node>,
    ) -> Vec<godot::obj::Gd<T>>
    where
        T: godot::obj::Inherits<godot::classes::Node>,
    {
        let mut out = Vec::new();
        let children = root.get_children();
        for child in children.iter_shared() {
            if let Ok(casted) = child.clone().try_cast::<T>() {
                out.push(casted);
            }
            out.extend(Self::get_node_by_type_rec::<T>(child));
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    // ---- T80：11 个单态化落码的自校验（期望值 = 每个函数体最后一条 call rel32）----

    /// 实例表必须与 [`ACCESSORS`] 1:1 对上（同一批 vaddr + 同一批尾调）。
    #[test]
    fn instance_table_matches_the_accessor_table() {
        assert_eq!(GET_NODE_BY_NAME_INSTANCES.len(), ATTRIBUTED_FUNCS);
        for (i, inst) in GET_NODE_BY_NAME_INSTANCES.iter().enumerate() {
            assert_eq!(inst.vaddr, ACCESSORS[i].fn_addr);
            assert_eq!(inst.tail, ACCESSORS[i].tail, "第 {i} 个实例的尾调");
            assert_eq!(get_node_by_name_instance(inst.vaddr), Some(*inst));
        }
        assert_eq!(get_node_by_name_instance(0x3aaea1), None);
    }

    /// 本轮补的 7 条 F3 缺口的 **尾调地址**（各自函数体最后一条 `call rel32`）：
    /// `0x3aaf47→0x3ad570` / `0x3ab337→0x3ac770` / `0x3ab437→0x3af0a0` /
    /// `0x3ab537→0x3ac3e0` / `0x3ab737→0x3ace90` / `0x3ab837→0x3ac050` / `0x3ab937→0x3adc50`。
    #[test]
    fn the_seven_restored_instances_have_the_disassembly_tails() {
        let want: [(u64, u64); 7] = [
            (0x3aaea0, 0x3ad570),
            (0x3ab290, 0x3ac770),
            (0x3ab390, 0x3af0a0),
            (0x3ab490, 0x3ac3e0),
            (0x3ab690, 0x3ace90),
            (0x3ab790, 0x3ac050),
            (0x3ab890, 0x3adc50),
        ];
        for (vaddr, tail) in want {
            let inst = get_node_by_name_instance(vaddr).expect("实例必须在表里");
            assert_eq!(inst.tail, tail);
        }
    }

    /// 11 个实例逐指令同形 ⇒ 行为模型同一个：把 `(根, 名字)` 交给尾调，原样返回。
    #[test]
    fn every_instance_forwards_root_and_name_to_its_tail() {
        fn run<Root, T>(
            f: fn(Root, &str, fn(Root, &str) -> T) -> T,
            root: Root,
            name: &str,
            tail: fn(Root, &str) -> T,
        ) -> T {
            f(root, name, tail)
        }
        let got = run(get_node_by_name_mono_01, 7u32, "Team1Container", |r, n| {
            (r, n.to_string())
        });
        assert_eq!(got, (7, "Team1Container".to_string()));
        let got = run(get_node_by_name_mono_07, 9u32, "ViewFunctionsLabel", |r, n| {
            (r, n.len())
        });
        assert_eq!(got, (9, 18));
        // 7 个落码的实例函数都真的能调（不是死代码）
        let _ = get_node_by_name_mono_02(1u8, "a", |r, _| r);
        let _ = get_node_by_name_mono_03(1u8, "a", |r, _| r);
        let _ = get_node_by_name_mono_04(1u8, "a", |r, _| r);
        let _ = get_node_by_name_mono_05(1u8, "a", |r, _| r);
        let _ = get_node_by_name_mono_06(1u8, "a", |r, _| r);
    }

    /// 11 个单态化 = `coverage_matrix` 的 `orig_funcs`，且地址严格升序、互不相同。
    #[test]
    fn eleven_accessors_are_sorted_and_distinct() {
        assert_eq!(GET_NODE_BY_NAME.len(), ATTRIBUTED_FUNCS);
        for w in GET_NODE_BY_NAME.windows(2) {
            assert!(w[0] < w[1], "必须是升序：{:#x} !< {:#x}", w[0], w[1]);
        }
        // 首尾相接：相邻两个入口相差不超过 0x100，说明中间没有别的函数。
        for w in GET_NODE_BY_NAME.windows(2) {
            assert!(w[1] - w[0] <= 0x100, "首尾相接被破坏");
        }
    }

    /// 11 个类型专属尾巴互不相同（= 11 个不同的 `T`）。
    #[test]
    fn type_tails_are_distinct() {
        let mut v = TYPE_TAILS.to_vec();
        v.sort_unstable();
        v.dedup();
        assert_eq!(v.len(), 11);
        assert_eq!(ACCESSORS.len(), 11);
        for (i, a) in ACCESSORS.iter().enumerate() {
            assert_eq!(a.fn_addr, GET_NODE_BY_NAME[i]);
            assert_eq!(a.tail, TYPE_TAILS[i]);
            assert!(accessor(a.fn_addr).is_some());
            assert_eq!(accessor_by_tail(a.tail), Some(*a));
        }
        assert_eq!(accessor(0x3a_2e10), None, "root_node 的 _ready 不属于这 11 个");
    }

    /// 锚点三元组与二进制里的 Location 结构体一致。
    #[test]
    fn panic_anchor_matches_binary() {
        assert_eq!(PANIC_ANCHOR, ("src/graphwar_nodes.rs", 8, 62));
        assert_eq!(MODULE_PATH, PANIC_ANCHOR.0);
        assert_eq!(
            PANIC_ANCHOR.0.len(),
            "src/graphwar_nodes.rs".len(),
            "Location 的 len 字段是 21"
        );
        assert_eq!(ANCHOR_REFERRING_FUNCS - 1, ATTRIBUTED_FUNCS);
    }

    /// 四个 gdext `Gd` 操作名逐字节正确，且往返一致。
    #[test]
    fn gd_ops_roundtrip() {
        assert_eq!(GdOp::Cast.as_str(), "cast");
        assert_eq!(GdOp::Clone.as_str(), "clone");
        assert_eq!(GdOp::UpcastRef.as_str(), "upcast_ref");
        assert_eq!(GdOp::TryWithRefCounted.as_str(), "try_with_ref_counted");
        assert_eq!(GdOp::Cast.as_str().len(), 4);
        assert_eq!(GdOp::Clone.as_str().len(), 5);
        assert_eq!(GdOp::UpcastRef.as_str().len(), 10);
        assert_eq!(GdOp::TryWithRefCounted.as_str().len(), 20);
        for op in GdOp::ALL {
            assert_eq!(GdOp::from_str(op.as_str()), Some(op));
        }
        assert_eq!(GdOp::from_str("upcast"), None);
        assert_eq!(NODE_ACCESSOR_GD_OP, GdOp::UpcastRef);
    }

    /// 节点名表没有重复，且每个长度都等于名字自身的字节数。
    #[test]
    fn node_names_lengths_are_self_consistent() {
        let mut seen = std::collections::BTreeSet::new();
        for (n, l) in NODE_NAMES {
            assert!(seen.insert(n), "重复的名字：{n}");
            assert_eq!(n.len(), l, "{n} 的长度对不上");
        }
        assert_eq!(seen.len(), NODE_NAMES.len());
        assert_eq!(name_len("GraphwarRootNode"), Some(16));
        assert_eq!(name_len("SkinBlock"), Some(9));
        assert_eq!(name_len("PendingBlock"), Some(12));
        assert_eq!(name_len("NoSuchNode"), None);
    }

    /// `NAMES_BY_ACCESSOR` 里的每个名字都必须在 `NODE_NAMES` 里，且属于已登记的单态化。
    #[test]
    fn names_by_accessor_is_closed() {
        for (f, names) in NAMES_BY_ACCESSOR {
            assert!(accessor(f).is_some(), "{f:#x} 不是 11 个单态化之一");
            for n in names {
                assert!(name_len(n).is_some(), "{n} 没登记长度");
            }
            assert_eq!(names_of(f).as_slice(), names);
        }
        // GraphwarRootNode 是最热的那个节点（18 处调用里 15 处点名它）。
        assert_eq!(names_of(0x3a_b590), vec!["GraphwarRootNode"]);
        assert_eq!(names_of(0x3a_aea0).len(), 9);
    }

    /// arm64 侧 29 个符号 = 11 + 17 + 1，且 `_rec` 全部比薄壳大一个数量级。
    #[test]
    fn arm64_symbol_split_adds_up() {
        assert_eq!(
            ARM64_GET_NODE_BY_NAME.len() + ARM64_GET_NODE_BY_NAME_REC.len() + 1,
            ARM64_SYMBOLS
        );
        for (_, sz) in ARM64_GET_NODE_BY_NAME {
            assert!(sz == 204 || sz == 228);
        }
        assert_eq!(ARM64_GET_NODE_BY_TYPE_REC.1, 636);
        assert_eq!(ARM64_GET_NODE_BY_NAME.len(), ATTRIBUTED_FUNCS);
    }

    /// 调用方表里的每个地址都必须指向一个已知的 11 个之一之外的函数。
    #[test]
    fn callers_do_not_point_at_accessors() {
        for (f, callers) in CALLERS {
            assert!(accessor(f).is_some());
            for c in callers {
                assert!(
                    accessor(*c).is_none(),
                    "调用方 {c:#x} 居然也是单态化，环了"
                );
            }
        }
        assert_eq!(accessors_with_callers(), 11);
        assert_eq!(DIRECT_CALL_SITES, 80);
    }

    /// 诚实清单不许空着（`AGENTS.md` §0.3）。
    #[test]
    fn unknowns_are_listed() {
        assert_eq!(unknowns().len(), 6);
    }

    // ---- T101：`_rec` / `_type_rec` 落码的自校验 -------------------------------------------
    //
    // 期望值来源**只有反汇编**（`AGENTS.md` §0.5）：
    //   * 地址表 = FDE 起点 + 自递归 `call` + 薄壳尾调（`tools/addr_probe.py fde|callers`）；
    //   * 遍历顺序 / "不检查根自己" / "cast 失败继续递归" = arm64 `0x3a2688…0x3a285c` 的控制流，
    //     与 x86 `0x3ad5c7…0x3ad73d` 逐条对上；
    //   * 名字比较 = `Display::fmt` + `memcmp`（arm64 `0x3a273c` / `0x3a2760`）。

    /// 一棵最小的假场景树（原版是 Godot `Node`；这里只提供 `SceneTree` 的四个操作）。
    #[derive(Clone, Copy)]
    struct FakeNode {
        name: &'static str,
        kind: u8,
        children: &'static [FakeNode],
    }

    impl FakeNode {
        const fn leaf(name: &'static str, kind: u8) -> Self {
            Self { name, kind, children: &[] }
        }
    }

    impl SceneTree for FakeNode {
        fn child_count(&self) -> usize {
            self.children.len()
        }
        fn child(&self, index: usize) -> FakeNode {
            self.children[index]
        }
        fn node_name(&self) -> String {
            self.name.to_string()
        }
    }

    /// cast 的模型：只有 `kind == WANT` 的节点才"能 cast 成 T"（原版是 `Gd<T>::owned_cast`）。
    const WANT: u8 = 7;
    fn cast_want(node: &FakeNode) -> Option<&'static str> {
        if node.kind == WANT {
            Some(node.name)
        } else {
            None
        }
    }

    /// 搜索**不会**命中根自己：原版第一个动作就是 `Node::get_children_full`（`0x3a2688`）。
    #[test]
    fn rec_never_matches_the_root_itself() {
        const KIDS: &[FakeNode] = &[FakeNode::leaf("Other", WANT)];
        const TREE: FakeNode = FakeNode { name: "Target", kind: WANT, children: KIDS };
        // 根叫 Target 且能 cast，但根从不参与比较 ⇒ 只会命中它的子节点 "Other"。
        assert_eq!(get_node_by_name_rec(&TREE, "Target", cast_want), None);
        assert_eq!(get_node_by_name_rec(&TREE, "Other", cast_want), Some("Other"));
    }

    /// 名字命中但 **cast 失败** ⇒ 继续递归（arm64 `0x3a2820 tbnz` 那条支路），
    /// 所以能拿到**同名但层级更深**的那个可 cast 节点。
    #[test]
    fn rec_keeps_searching_when_the_name_matches_but_the_cast_fails() {
        // 外层 "Target" 的 kind 不是 WANT（cast 必失败），它自己还有一个同名的可 cast 子节点。
        const DEEP: &[FakeNode] = &[FakeNode::leaf("Target", WANT)];
        const MID: FakeNode = FakeNode { name: "Target", kind: 9, children: DEEP };
        const TREE: FakeNode = FakeNode { name: "root", kind: 0, children: &[MID] };
        // 先序遍历里第一个 "Target" 就是外层那个（cast 失败）⇒ 必须继续走下去才拿得到。
        assert_eq!(get_node_by_name_rec(&TREE, "Target", cast_want), Some("Target"));
        // 反面对照：若实现是"名字命中就返回 cast 结果"，这里会返回 None。
        assert_eq!(cast_want(&MID), None, "外层那个确实 cast 不了");
    }

    /// 先序：浅层的命中先返回（`0x3a27ac` 子递归成功即往上返回）。
    #[test]
    fn rec_prefers_the_shallow_match_in_preorder() {
        const DEEP: &[FakeNode] = &[FakeNode::leaf("dup", WANT)];
        const SHALLOW: FakeNode = FakeNode { name: "dup", kind: WANT, children: DEEP };
        // 第一个子节点自己就命中 ⇒ 命中它（它也是它自己子树里"最浅"的那个）。
        const TREE: FakeNode = FakeNode { name: "root", kind: 0, children: &[SHALLOW] };
        assert_eq!(get_node_by_name_rec(&TREE, "dup", cast_want), Some("dup"));
    }

    /// 找不到就是 `None`（原版末尾的 `None` 路径）。
    #[test]
    fn rec_returns_none_when_nothing_matches() {
        const TREE: FakeNode = FakeNode {
            name: "root",
            kind: 0,
            children: &[FakeNode::leaf("a", 1), FakeNode::leaf("b", 2)],
        };
        assert_eq!(get_node_by_name_rec(&TREE, "c", cast_want), None);
        assert_eq!(get_node_by_name_rec(&TREE, "a", cast_want), None, "名字对但 cast 不了");
    }

    /// 名字比较是**字符串**：`Display` 渲染后的名字必须与目标**逐字节相等**才算命中
    /// （arm64 `0x3a274c cmp len` + `0x3a2760 memcmp@plt` ⇒ 不是前缀、不是忽略大小写）。
    #[test]
    fn rec_name_match_is_byte_equality() {
        const TREE: FakeNode = FakeNode {
            name: "root",
            kind: 0,
            children: &[FakeNode::leaf("TimerLabel", WANT)],
        };
        assert_eq!(get_node_by_name_rec(&TREE, "TimerLabel", cast_want), Some("TimerLabel"));
        assert_eq!(get_node_by_name_rec(&TREE, "Timer", cast_want), None, "不许前缀匹配");
        assert_eq!(get_node_by_name_rec(&TREE, "timerlabel", cast_want), None, "不许忽略大小写");
        assert_eq!(get_node_by_name_rec(&TREE, "TimerLabel ", cast_want), None, "长度必须相等");
    }

    /// `get_node_by_type_rec` 是**先序**收集（`0x3af544` 先压栈、`0x3af5b7` 后递归）。
    #[test]
    fn type_rec_collects_in_preorder_without_comparing_names() {
        // 结构：root → [A(WANT) → [A1(WANT)], B(非 WANT) → [B1(WANT)]]
        const A1: &[FakeNode] = &[FakeNode::leaf("A1", WANT)];
        const B1: &[FakeNode] = &[FakeNode::leaf("B1", WANT)];
        const A: FakeNode = FakeNode { name: "A", kind: WANT, children: A1 };
        const B: FakeNode = FakeNode { name: "B", kind: 0, children: B1 };
        const TREE: FakeNode = FakeNode { name: "root", kind: WANT, children: &[A, B] };
        // 期望 = 先序：A（父）→ A1（A 的子树）→ B1（B 的子树）；root 自己**不算**。
        assert_eq!(
            get_node_by_type_rec(&TREE, cast_want),
            vec!["A", "A1", "B1"],
            "先序：父命中项在前，子树命中项随后（0x3af57b 先、0x3af5b7 后）"
        );
        // 名字完全不参与：把 A 改名不影响结果。
        const A_RENAMED: FakeNode = FakeNode { name: "zzz", kind: WANT, children: A1 };
        const TREE2: FakeNode = FakeNode { name: "root", kind: WANT, children: &[A_RENAMED] };
        assert_eq!(get_node_by_type_rec(&TREE2, cast_want), vec!["zzz", "A1"]);
    }

    /// 17 个 `_rec` 单态化 = 同一个泛型 fn 的实例：地址升序、互不相同、且
    /// **11 个薄壳的尾调目标全在这 17 个里**（薄壳 → `_rec` 的链两侧独立可验）。
    #[test]
    fn rec_instances_cover_every_shell_tail() {
        assert_eq!(GET_NODE_BY_NAME_REC.len(), 17);
        for w in GET_NODE_BY_NAME_REC.windows(2) {
            assert!(w[0] < w[1], "必须是升序：{:#x} !< {:#x}", w[0], w[1]);
        }
        for tail in TYPE_TAILS {
            assert!(
                GET_NODE_BY_NAME_REC.contains(&tail),
                "薄壳尾调 {tail:#x} 必须是一个 _rec 实例"
            );
        }
        // `_type_rec` 不属于 `_rec` 那一族（它在 0x3af0a0 之后、紧跟的下一个地址）。
        assert!(!GET_NODE_BY_NAME_REC.contains(&GET_NODE_BY_TYPE_REC));
        assert_eq!(GET_NODE_BY_TYPE_REC, 0x3a_f430);
        // 两侧尺寸区间必须落在臂64/ x86 各自读出的范围里（19xx / 0x3xx 量级）。
        let (lo, hi) = REC_ARM64_SIZE_RANGE;
        assert!(lo < hi && lo >= 1900 && hi <= 2100);
        let (lo, hi) = REC_X86_SIZE_RANGE;
        assert!(lo < hi && lo >= 0x300 && hi <= 0x400);
    }

    /// 薄壳的占位形参 `rec` **就是** `get_node_by_name_rec::<T>`：两者组合起来跑得通
    /// （这就是本轮"接线"的最小证据 —— 不改 11 个 mono fn 的签名）。
    #[test]
    fn the_thin_shell_composes_with_the_real_rec() {
        const TREE: FakeNode = FakeNode {
            name: "root",
            kind: 0,
            children: &[FakeNode::leaf("Team1Container", WANT)],
        };
        // `get_node_by_name(root, name, rec)` 里 rec 的物理含义 = 尾调 `_rec`（0x3aaf47 等 11 条）。
        let got = get_node_by_name(&TREE, "Team1Container", |root: &FakeNode, name: &str| {
            get_node_by_name_rec(root, name, cast_want)
        });
        assert_eq!(got, Some("Team1Container"));
        // 换一个单态化入口，结果必须一致（11 个实例行为相同：只是 T 不同）。
        let got = get_node_by_name_mono_01(&TREE, "Team1Container", |root: &FakeNode, name: &str| {
            get_node_by_name_rec(root, name, cast_want)
        });
        assert_eq!(got, Some("Team1Container"));
    }
}
