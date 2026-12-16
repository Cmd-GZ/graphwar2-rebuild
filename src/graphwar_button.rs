//! `GraphwarButton` 按钮。地址未特别标出的均为 Linux 2.0.60 ELF vaddr。
//!
//! 〔观测〕普通按钮和函数键盘共用此类。`pressed` 传递 `input_text`。按下后
//! 第一次处理非空的 `long_press_input_text` 时复位并派发。两个管理器分别从
//! 根场景和 PlayScreen 收集按钮，再追加回调。原版执行见 tools/function_button_oracle.py。
//! 引擎字段和五份平台映像的对照见 tools/button_platforms.py、docs/06 §104。
//!
//! ## 1. Linux 与 Android 入口定名
//!
//! `fixtures/name_to_addr.tsv` 里本模块的方法名全是 `歧义` 或 `未知`；
//! 它的候选地址经反汇编核对**全是错的**（见 [`NAME_BRIDGE_CONFLICTS`]——
//! 那些函数体内引用的 panic 锚是 `src/graphwar_root_node.rs` 的行号）。
//!
//! 真名来自**同一版本（2.0.60）的 arm64 `.so` 的 `.symtab`**：
//!
//! ```text
//! .reference/steam/android-2.0.60/libgraphwarrust.so
//! readelf -sW libgraphwarrust.so | c++filt      # 见 ARM64_SYMS
//! ```
//!
//! 两份 2.0.60 构建同源，所以**函数个数、名字、调用结构**可比；
//! arm64 地址只用来**定名**，绝不当作 x86 地址使用。
//!
//! ## 2. x86 侧怎么定位（**观测**；每条都给判据）
//!
//! 六个方法的 x86 位置。大小沿用相邻入口跨度，含对齐字节。判据列里的「大小比」= x86 字节数 / arm64 字节数，
//! 六个都在 **1.03–1.07**（实测 1.029/1.032/1.048/1.064/1.067/1.047），没有例外：
//!
//! ```text
//! 方法          x86 vaddr   大小   arm64  判据
//! init          0x4e3e00    288    280   逐字段写初值，含 [self+0x68]=0x3b9aca00、
//!                                       [self+0x58]=0x1dcd6500；紧挨 ready/process
//! ready         0x4e3f20    896    868   唯一同时 lea "pressed"/"button_up"/
//!                                       "button_down"/"AnimationRect" 的函数，
//!                                       并含 "Upcast failed. This is a bug; please report it."
//! process       0x4e42a0    352    336   cmp/mov [r+0x68],0x3b9aca00 + GString::is_empty(+0x90)
//! button_down   0x4ef390    464    436   它与 button_up 的借用冲突路径引用
//!                                       type_name::<GraphwarLongPressAnimation>()（arm64 同样只有这两个）
//! pressed       0x4ef560    320    300   [self+0x48] 当长度、[self+0x40] 当指针、步长 0x10
//!                                       的循环 + GString::fmt(self+0x88)
//! button_up     0x4ef6a0    448    428   开头 mov dword [r+0x68],0x3b9aca00，其余与 button_down 同形
//! ```
//!
//! ## 3. 方法名 ↔ 分派表（**观测**）
//!
//! 〔观测〕0x4e8020 的 Struct 项经 0x40e610 调 0x4e4ac0 登记属性。
//! 0x4e8230 的 InherentImpl 项指向 0x40e6a0。0x4e83d0 在 0x9c0f98
//! 填表，0x4e0e60 / 0x4e0fe0 分别派发方法和常量，0x4e8580 写 ITraitImpl。
//! 见 `fixtures/gdext_registration.tsv`。注册实现由下面的 Godot 宏生成。
//!
//! Linux 注册器暴露方法名、属性名及两种调用约定。表中是本类的两条虚方法
//! 入口和七对 ptrcall / varcall 入口，见 fixtures/classdb_bindings.tsv。
//!
//! ```text
//! x86 vaddr              大小  类名              方法名
//! 0x4e4400 / 0x4e47f0    192/240  GraphwarButton  get_input_text
//! 0x4e44c0 / 0x4e4700    192/240  GraphwarButton  set_long_press_input_text
//! 0x4e4580 / 0x4e49d0    192/240  GraphwarButton  set_input_text
//! 0x4e4640 / 0x4e48e0    192/240  GraphwarButton  get_long_press_input_text
//! 0x4e4d40               192      GraphwarButton  process
//! 0x4e4e00               192      GraphwarButton  ready
//! 0x4ef860 / 0x4efaa0    192/240  GraphwarButton  button_down
//! 0x4ef920 / 0x4efc80    192/240  GraphwarButton  button_up
//! 0x4ef9e0 / 0x4efb90    192/240  GraphwarButton  pressed
//! ```
//!
//! 〔观测〕Windows RVA 0x30ad0/0x30b20、0x30b70/0x30bc0 为生成的两对读写函数。
//! Getter 从 +0x88、+0x90 复制对应字段，setter 先释放旧值再写新值。
//!
//! `0x4e4ac0`（640 B）是**属性表**（[`FN_REGISTER_EXPORTS`]）；
//! `0x5009f0`（368 B）按名字分派 `pressed`/`button_up`/`button_down`
//! （长度关 + 前 8 字节立即数比较，[`FN_NAME_DISPATCH`]）。
//!
//! ## 4. 状态机（**观测**：偏移 + 立即数；字段名是推断）
//!
//! `init`（`0x4e3e00`，写初值的那一段在 `0x4e3e5c`–`0x4e3eb3`）逐字段写出：
//!
//! ```text
//! [self+0x38] = {0, 8}          Vec<Box<dyn FnMut(&str)>>（cap=0，悬垂指针 8）
//! [self+0x48] = 0                 长度 0
//! [self+0x50] = 0              ┐ Duration
//! [self+0x58] = 0x1dcd6500     ┘ = 500_000_000 ns = 0.5 s      ← 构造初值
//! [self+0x68] = 0x3b9aca00       Instant.nanos = 1e9           ← "没按下"哨兵
//! [self+0x88] = GString("")      input_text
//! [self+0x90] = GString("")      long_press_input_text
//! [self+0x00] = 0                Option<Gd<ColorRect>> = None
//! [self+0x18] = 0                Option<Gd<GraphwarLongPressAnimation>> = None
//! ```
//!
//! 四个动作（逐句对拍 arm64 同名函数）：
//!
//! ```text
//! button_down  0x4ef39d  call Instant::now → [self+0x60]=secs,[self+0x68]=nanos
//!              0x4ef3aa  cmp dword [self+0x18],1 ; jne 返回       ; 没接动画节点就到此为止
//!              0x4ef3e2  call Instant::now → [lpa+0x18]=secs,[lpa+0x20]=nanos
//!              0x4ef417  base_mut() → queue_redraw()
//! button_up    0x4ef6aa  mov dword [self+0x68],0x3b9aca00          ; 哨兵（在判别**之前**）
//!              0x4ef6e9  mov dword [lpa +0x20],0x3b9aca00
//!              同上 base_mut() → queue_redraw()
//! process      0x4e42bb  GString::is_empty(self+0x90) → 空则返回
//!              0x4e42c9  cmp dword [self+0x68],0x3b9aca00 → 已释放则返回
//!              0x4e42d7  mov dword [self+0x68],0x3b9aca00         ; 一次性（在派发**之前**）
//!              0x4e42df  循环 self+0x40/+0x48，用 GString(self+0x90) 逐个回调
//! pressed      0x4ef560  同形循环，但格式化的字段是 self+0x88（不改状态）
//! ```
//!
//! ⇒ **`pressed` 发 `input_text`；`process` 发 `long_press_input_text`，且只发一次。**
//! 按钮存有 0.5 s，但 process 没有读它。动画 draw 自身以角速度 4π/s、角度大于
//! 2π 为结束条件。两者数值相符，尚无证据显示按钮把时长传给了动画。
//!
//! ## 5. `ready`：3 条信号 + 1 次按名找节点（**观测**）
//!
//! ```text
//! 0x4e3f4e  lea "pressed"       + 0x4e3f5d  len 7   → Callable::from_object_method → connect
//! 0x4e3fc7  lea "button_up"     + 0x4e3fd6  len 9   → 同上
//! 0x4e4040  lea "button_down"   + 0x4e404f  len 11  → 同上
//! 0x4e410d  lea "AnimationRect" (13 B)              → GraphwarNodes::get_node_by_name_rec
//! ```
//!
//! 信号名与「被连的方法名」在原版里是**同一个 **`&str`（同一地址，见 [`SIGNAL_LINKS`]）
//! ⇒ `connect("pressed", Callable::from_object_method(self, "pressed"))`。
//! `0x4e40da` 经槽 `0x9bc158` 调用 `Node::get_parent`（`0x8ae7d7` 指向
//! `0x29f036` 的 `get_parent`）。`0x4e411d` 从父节点递归查找 `AnimationRect`，
//! `0x3aed10` → `0x448780` 的注册名为 `ColorRect`。返回值写入 `+0..+0x18`。
//! 按下和释放读取的 `+0x18` 是另一个 Option，两者在 `init` 里分别清零。
//! `tools/graphwar_button_oracle.py` 执行原版六个入口，验证信号次序与两个字段互不覆盖。
//!
//! ## 6. 仍待核实
//!
//! * `+0x18` 动画句柄的实际赋值点仍未知。注入句柄可检验分支行为。
//! * 订阅者在类外注册。已观测大厅 `0x3ef990` 注册 `0x3f0090` / `0x3f0070`，其余注册点未穷举。

/// 原版函数表的一行。
///
/// 地址一律 **ELF 虚地址**（`objdump` 口径）；Ghidra/REA 地址 = 本值 + `0x100000`。
#[derive(Debug, Clone, Copy)]
pub struct OrigFn {
    /// 源码级名字（`GraphwarButton::x` 或 `<GraphwarButton as IButton>::x`）。
    pub name: &'static str,
    /// x86-64 2.0.60 的 ELF 虚地址。
    pub vaddr: u32,
    /// 函数体字节数（相邻 `funcstart` 之差）。
    pub size: u32,
    /// 该函数引用的 `src/graphwar_button.rs` panic 锚（`line:col`）。
    ///
    /// 这 6 个方法**一个都没有** —— 它们没有 panic 点，这正是
    /// `name_to_addr.tsv` 无法把它们钉住的原因。
    pub anchors: &'static [(u32, u32)],
    /// 定名依据（一条一句，可复核）。
    pub evidence: &'static str,
}

/// **本模块 6 个游戏方法**：名字 = arm64 2.0.60 `.symtab`；地址 = x86 `objdump`。
pub const ORIG_FUNCS: &[OrigFn] = &[
    OrigFn {
        name: "GraphwarButton::init",
        vaddr: 0x4e3e00,
        size: 288,
        anchors: &[],
        evidence: "写 [self+0x68]=0x3b9aca00 / [self+0x58]=0x1dcd6500；288 B vs arm64 280 B",
    },
    OrigFn {
        name: "GraphwarButton::ready",
        vaddr: 0x4e3f20,
        size: 896,
        anchors: &[],
        evidence: "lea \"pressed\"/\"button_up\"/\"button_down\"/\"AnimationRect\"；896 B vs arm64 868 B",
    },
    OrigFn {
        name: "GraphwarButton::process",
        vaddr: 0x4e42a0,
        size: 352,
        anchors: &[],
        evidence: "cmp/mov [self+0x68],0x3b9aca00 + GString::is_empty(self+0x90)；352 B vs arm64 336 B",
    },
    OrigFn {
        name: "GraphwarButton::button_down",
        vaddr: 0x4ef390,
        size: 464,
        anchors: &[],
        evidence: "引 type_name::<GraphwarLongPressAnimation>()（本类按压与释放各 1 处）；Instant::now 写 self+0x60",
    },
    OrigFn {
        name: "GraphwarButton::pressed",
        vaddr: 0x4ef560,
        size: 320,
        anchors: &[],
        evidence: "[self+0x48] 当长度 / [self+0x40] 当指针、步长 0x10 的循环 + GString::fmt(self+0x88)",
    },
    OrigFn {
        name: "GraphwarButton::button_up",
        vaddr: 0x4ef6a0,
        size: 448,
        anchors: &[],
        evidence: "开头 mov dword [r+0x68],0x3b9aca00；其余与 button_down 同形；448 B vs arm64 428 B",
    },
];

/// 按地址查 [`ORIG_FUNCS`]。
pub fn orig_fn(vaddr: u32) -> Option<&'static OrigFn> {
    ORIG_FUNCS.iter().find(|f| f.vaddr == vaddr)
}

/// 同版本 arm64 2.0.60 `.symtab` 里属于本模块的条目（**只用于定名**）。
#[derive(Debug, Clone, Copy)]
pub struct ArmSym {
    /// demangle 后的完整符号名。
    pub name: &'static str,
    /// arm64 虚地址（**不是** x86 地址）。
    pub addr: u32,
    /// arm64 函数体字节数。
    pub size: u32,
}

/// 本模块在 arm64 2.0.60 里的符号：3 个游戏方法 + 3 个虚函数 + 注册数据。
pub const ARM64_SYMS: &[ArmSym] = &[
    ArmSym {
        name: "graphwarrust::graphwar_button::GraphwarButton::button_down",
        addr: 0x448470,
        size: 436,
    },
    ArmSym {
        name: "graphwarrust::graphwar_button::GraphwarButton::pressed",
        addr: 0x448624,
        size: 300,
    },
    ArmSym {
        name: "graphwarrust::graphwar_button::GraphwarButton::button_up",
        addr: 0x448750,
        size: 428,
    },
    ArmSym {
        name: "<GraphwarButton as IButton>::init",
        addr: 0x43eb08,
        size: 280,
    },
    ArmSym {
        name: "<GraphwarButton as IButton>::ready",
        addr: 0x43ec20,
        size: 868,
    },
    ArmSym {
        name: "<GraphwarButton as IButton>::process",
        addr: 0x43ef84,
        size: 336,
    },
    ArmSym {
        name: "<GraphwarButton as GodotClass>::class_id",
        addr: 0x438050,
        size: 56,
    },
    ArmSym {
        name: "GraphwarButton::__registration_storage::STORAGE",
        addr: 0x8b4140,
        size: 56,
    },
];

/// 按名字查 [`ARM64_SYMS`]（后缀匹配，便于写短名）。
pub fn arm_sym(name: &str) -> Option<&'static ArmSym> {
    ARM64_SYMS.iter().find(|s| s.name.ends_with(name))
}

/// `GraphwarButton` 实现的 gdext trait。
///
/// 依据：`docs/02-module-map.md` §18.3 A 表的最后一列 + arm64 符号路径逐条相符。
pub const TRAIT_IMPLS: &[&str] = &[
    "IButton",
    "GodotClass",
    "ImplementsGodotApi",
    "ImplementsGodotExports",
    "ImplementsGodotVirtual",
];

/// 类名（Godot 侧注册名）。
pub const CLASS: &str = "GraphwarButton";

/// `.rodata` 中 `"GraphwarButton"` 的地址（14 字节，`lea` 立即数逐条量到）。
pub const CLASS_NAME_VADDR: u32 = 0x1c40dc;

/// 返回类名 `&str` 的两个小函数（55 / 64 字节，体内 `lea 0x1c40dc` + `len 14`）。
pub const CLASS_NAME_FNS: &[u32] = &[0x4ff890, 0x500430];

/// 本模块的 3 个 panic 锚：`(源码位置, line, col, 引用它的 x86 函数)`。
///
/// **x86 与 arm64 取值完全相同** —— `core::panic::Location` 是编译期常量，
/// 与指令集无关。只有 gdext 样板引用它们，游戏侧 6 个方法一个都不引用。
pub const SRC_ANCHORS: &[(&str, u32, u32, &[u32])] = &[
    ("src/graphwar_button.rs:14:10", 14, 10, &[0x4e8020]),
    (
        "src/graphwar_button.rs:83:1",
        83,
        1,
        &[0x4e0e60, 0x4e0fe0, 0x4e8230, 0x4e83d0],
    ),
    ("src/graphwar_button.rs:111:1", 111, 1, &[0x4e8580]),
];

/// `fixtures/name_to_addr.tsv` 里本模块 `歧义` 候选，**逐条被反汇编否掉**。
///
/// 三元组 = `(方法名, 候选地址, 否掉的理由)`。判据都是「该候选函数体引用的
/// panic 锚属于**别的源文件**」⇒ 它不可能是 `src/graphwar_button.rs` 里的方法。
pub const NAME_BRIDGE_CONFLICTS: &[(&str, u32, &str)] = &[
    (
        "GraphwarButton::button_down",
        0x3afb00,
        "引 src/graphwar_root_node.rs:892:35 与 894:28",
    ),
    (
        "GraphwarButton::button_down",
        0x3afe90,
        "引 src/graphwar_root_node.rs:868:35 与 870:28",
    ),
    (
        "GraphwarButton::button_up",
        0x3afb00,
        "同上（root_node 的两个帧回调）",
    ),
    (
        "GraphwarButton::ready",
        0x3a2e10,
        "graphwar_root_node 的 _ready（docs/16-client.md §15.4）",
    ),
    (
        "GraphwarButton::process",
        0x3a5760,
        "graphwar_root_node 的状态机（docs/16-client.md §15.7）",
    ),
    (
        "GraphwarButton::init",
        0x920850,
        "gdext 的通用初始化样板，非本类",
    ),
];

/// 1 秒 = `1_000_000_000` ns。二进制里的立即数是 `0x3b9aca00`
/// （`0x4e3e8e` / `0x4e42c9` / `0x4e42d7` / `0x4ef6aa` / `0x4ef6e9` 五处）。
pub const NANOS_PER_SEC: u32 = 1_000_000_000;

/// `0x4e3e95`/`0x4e3e9d` 的初始时长。六个方法中不以此值决定是否触发。
pub const LONG_PRESS_HOLD_NANOS: u32 = 0x1dcd_6500;

/// 纯数据对拍用的时刻。1e9 与本机 Option<Instant>::None 的纳秒编码相符。
/// 对拍时只复现观察到的字节，不读取 None 中无效的秒字段。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Stamp {
    /// 秒（`[+0x60]`，x86 上是 `mov qword`）。
    pub secs: u64,
    /// 纳秒（`[+0x68]`，x86 上是 `mov dword`）。
    pub nanos: u32,
}

impl Stamp {
    /// 哨兵值：`nanos = 1e9`（`0x3b9aca00`）。
    pub const RELEASED_NANOS: u32 = NANOS_PER_SEC;

    /// 初始值（`init` 写进 `[self+0x68]` 的那个）。
    pub const NONE: Stamp = Stamp {
        secs: 0,
        nanos: Self::RELEASED_NANOS,
    };

    /// 记录一次 `Instant::now()`（`button_down` 的 `0x4ef3a3`/`0x4ef3a7`）。
    pub const fn now(secs: u64, nanos: u32) -> Stamp {
        Stamp { secs, nanos }
    }

    /// 是否处于「按着」状态（`cmp dword [r+0x68],0x3b9aca00` 的否定）。
    pub const fn is_pressed(self) -> bool {
        self.nanos != Self::RELEASED_NANOS
    }

    /// 释放：**只改 nanos**（`0x4ef6aa` / `0x4e42d7` 都是 `mov dword`，secs 不动）。
    pub const fn released(self) -> Stamp {
        Stamp {
            secs: self.secs,
            nanos: Self::RELEASED_NANOS,
        }
    }
}

/// 一条 `connect(signal, Callable::from_object_method(self, method))`。
///
/// 原版里 `signal` 与 `method` 是**同一个 **`&str`（同一 `.rodata` 地址）。
#[derive(Debug, Clone, Copy)]
pub struct SignalLink {
    /// 名字（既是信号名，也是被连的方法名）。
    pub name: &'static str,
    /// `.rodata` 地址。
    pub vaddr: u32,
    /// 长度（自校验：`vaddr` 处正好这么多字节）。
    pub len: u8,
}

/// `ready` 里连的 3 条信号（**观测**，顺序即指令顺序）。
///
/// 三个 `lea` 在 `0x4e3f4e`/`0x4e3fc7`/`0x4e4040`，长度立即数在
/// `0x4e3f5d`/`0x4e3fd6`/`0x4e404f`。
pub const SIGNAL_LINKS: &[SignalLink] = &[
    SignalLink {
        name: "pressed",
        vaddr: 0x1c4258,
        len: 7,
    },
    SignalLink {
        name: "button_up",
        vaddr: 0x1c425f,
        len: 9,
    },
    SignalLink {
        name: "button_down",
        vaddr: 0x1c4268,
        len: 11,
    },
];

/// `ready` 里按名字找的**节点名**（`lea` 在 `0x4e410d`）。
pub const NODE_ANIMATION_RECT: &str = "AnimationRect";

/// 节点名的 `.rodata` 地址（13 字节）。
pub const NODE_ANIMATION_RECT_VADDR: u32 = 0x1c4273;

/// 一个导出的属性（gdext `#[var]`），带 getter/setter 名与它们的**分派入口**。
#[derive(Debug, Clone, Copy)]
pub struct Property {
    /// 属性名。
    pub name: &'static str,
    /// 属性名 `.rodata` 地址。
    pub name_vaddr: u32,
    /// getter 名。
    pub getter: &'static str,
    /// setter 名。
    pub setter: &'static str,
    /// getter 的两个分派入口（ptrcall / varcall）。
    pub getter_vcall: (u32, u32),
    /// setter 的两个分派入口（ptrcall / varcall）。
    pub setter_vcall: (u32, u32),
}

/// 两个导出属性（`0x4e4ac0` 的 24 个 `(str,len)` 立即数逐对还原）。
pub const PROPERTIES: &[Property] = &[
    Property {
        name: "input_text",
        name_vaddr: 0x1c42ce,
        getter: "get_input_text",
        setter: "set_input_text",
        getter_vcall: (0x4e4400, 0x4e47f0),
        setter_vcall: (0x4e4580, 0x4e49d0),
    },
    Property {
        name: "long_press_input_text",
        name_vaddr: 0x1c42d8,
        getter: "get_long_press_input_text",
        setter: "set_long_press_input_text",
        getter_vcall: (0x4e4640, 0x4e48e0),
        setter_vcall: (0x4e44c0, 0x4e4700),
    },
];

/// 按名字查 [`PROPERTIES`]。
pub fn property(name: &str) -> Option<&'static Property> {
    PROPERTIES.iter().find(|p| p.name == name)
}

/// 属性表构造器（`__register_exports` 的位置）：640 B。
pub const FN_REGISTER_EXPORTS: u32 = 0x4e4ac0;

/// 3 个信号方法名的分派器：368 B（长度关 + 前 8 字节立即数比较）。
pub const FN_NAME_DISPATCH: u32 = 0x5009f0;

/// `long_press_input_text` 字段偏移（`process` 的 `lea rbx,[rdi+0x90]`）。
pub const OFF_LONG_PRESS_TEXT: u32 = 0x90;

/// `input_text` 字段偏移（`pressed` 里的 `add r?,0x88`）。
pub const OFF_INPUT_TEXT: u32 = 0x88;

/// 订阅者 `Vec` 的 `(指针, 长度)` 偏移（`[r+0x40]` / `[r+0x48]`）。
pub const OFF_SUBSCRIBERS: (u32, u32) = (0x40, 0x48);

/// `ready` 写入的 `Option<Gd<ColorRect>>`（0x4e4122..0x4e412f）。
pub const OFF_ANIMATION_RECT_TAG: u32 = 0x00;

/// `Option<Gd<GraphwarLongPressAnimation>>` 的判别位偏移（`cmp dword [r+0x18],1`）。
pub const OFF_ANIMATION_TAG: u32 = 0x18;

/// `Instant` 的偏移（`+0x60` secs / `+0x68` nanos）。
pub const OFF_PRESS_STAMP: u32 = 0x60;

/// `Duration`（构造时长）的偏移（`+0x50` secs / `+0x58` nanos）。
pub const OFF_HOLD_DURATION: u32 = 0x50;

/// 一次按下/抬起会产生的可观察效果。
///
/// 刻意写成**纯数据**：原版的动作都是「写自己的字段 + 写动画节点的字段 +
/// 请求重绘」，交给 Godot 的那部分（`bind_mut`/`queue_redraw`）只作为**意图**出现。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Effect {
    /// `[self+0x60..0x68] = now`（`0x4ef3a3`）。
    RecordPress(Stamp),
    /// `[lpa+0x18..0x20] = now`（`0x4ef3e8`）。
    StartAnimation(Stamp),
    /// `[lpa+0x20] = 1e9`（`0x4ef6e9`）。
    StopAnimation,
    /// `base_mut()` 之后的一次重绘请求（arm64 侧内联成
    /// `CanvasItem::queue_redraw`，`0x4484fc`）。
    QueueRedraw,
}

/// 供无引擎测试对拍的状态投影。正式节点直接持有 GString 和 Option<Instant>。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ButtonState {
    /// `[self+0x18]`：是否已经拿到动画节点（arm64 上是 `Some(Gd<…>)`）。
    pub animation_linked: bool,
    /// `[self+0x60..0x68]`：最近一次按下时刻。
    pub press: Stamp,
    /// `[self+0x50..0x58]`：初始时长（`Duration`，装着 [`LONG_PRESS_HOLD_NANOS`]）。
    pub hold: Stamp,
    /// `[self+0x88]`。
    pub input_text: String,
    /// `[self+0x90]`。
    pub long_press_input_text: String,
    /// `[self+0x40..0x48]`：订阅者个数（原版是 `Vec<Box<dyn FnMut(&str)>>`）。
    pub subscribers: usize,
}

impl ButtonState {
    /// `init`（`0x4e3e00`）写出的状态，逐字段对应 §4 那张表。
    pub fn new() -> ButtonState {
        ButtonState {
            animation_linked: false,
            press: Stamp::NONE,
            hold: Stamp {
                secs: 0,
                nanos: LONG_PRESS_HOLD_NANOS,
            },
            input_text: String::new(),
            long_press_input_text: String::new(),
            subscribers: 0,
        }
    }

    /// `button_down`（`0x4ef390`）：**先**记时间，**再**看有没有动画节点。
    ///
    /// `now` = 写进 `[self+0x60..0x68]` 的那次 `Instant::now()`；
    /// `again` = 写进动画节点 `[lpa+0x18..0x20]` 的**第二次** `Instant::now()`
    /// （原版真的调了两次，`0x4ef39d` 与 `0x4ef3e2`）。
    pub fn button_down(&mut self, now: Stamp, again: Stamp) -> Vec<Effect> {
        self.button_down_with_clock(now, || again)
    }

    /// 第一处读时钟无条件发生，第二处读时钟仅发生在动画句柄存在的分支。
    pub fn button_down_with_clock(&mut self, now: Stamp, again: impl FnOnce() -> Stamp) -> Vec<Effect> {
        self.press = now;
        let mut out = vec![Effect::RecordPress(now)];
        if self.animation_linked {
            out.push(Effect::StartAnimation(again()));
            out.push(Effect::QueueRedraw);
        }
        out
    }

    /// `button_up`（`0x4ef6a0`）：把两处 nanos 写成哨兵，再请求重绘。
    ///
    /// 对 `self` 的那次写**在**判别之前（`0x4ef6aa` `jne` 之前），
    /// 所以即使没接动画节点，`[self+0x68]` 也会变成 1e9。
    pub fn button_up(&mut self) -> Vec<Effect> {
        self.press = self.press.released();
        let mut out = Vec::new();
        if self.animation_linked {
            out.push(Effect::StopAnimation);
            out.push(Effect::QueueRedraw);
        }
        out
    }

    /// `process`（`0x4e42a0`）：长按文本的**一次性**派发。
    ///
    /// 返回 `Some(text)` 表示这一帧应把 `text` 交给每个订阅者；
    /// 状态在返回前已经改成「已释放」（`0x4e42d7` 在派发之前）。
    /// 判定顺序**逐条照抄**原版：文本空 → 已释放 → 置哨兵 → 无订阅者。
    pub fn process(&mut self) -> Option<&str> {
        if self.long_press_input_text.is_empty() {
            return None;
        }
        if !self.press.is_pressed() {
            return None;
        }
        self.press = self.press.released();
        if self.subscribers == 0 {
            return None;
        }
        Some(&self.long_press_input_text)
    }

    /// `pressed`（`0x4ef560`）：把 `input_text` 交给每个订阅者，**不改**状态。
    pub fn pressed(&self) -> &str {
        &self.input_text
    }

    /// `ready`（`0x4e3f20`）要做的事，用纯数据表达：
    /// 3 条 `connect` + 1 次按名找节点 + 1 次 cast。
    ///
    /// 返回 `(信号表, 节点名)`；真正调 Godot 的地方不在这里（见 §5）。
    pub fn ready_plan() -> (&'static [SignalLink], &'static str) {
        (SIGNAL_LINKS, NODE_ANIMATION_RECT)
    }
}

impl Default for ButtonState {
    fn default() -> ButtonState {
        ButtonState::new()
    }
}


// ===========================================================================
#[cfg(feature = "gdext-bindings")]
mod node_class {
//! Linux 0x4e3e00..0x4e43ff、0x4ef390..0x4ef85b。原版的两个属性直接保留为
//! GString。每个 FnMut 单独格式化一次，空订阅表不创建 Rust 字符串。
//! 对照 tools/graphwar_button_oracle.py。时刻的源码类型按 Option<Instant> 推断。

use std::time::{Duration, Instant};

use godot::classes::{Button, ColorRect, IButton};
use godot::prelude::*;

use crate::graphwar_button::{LONG_PRESS_HOLD_NANOS, NODE_ANIMATION_RECT, SIGNAL_LINKS};
use crate::graphwar_long_press_animation::GraphwarLongPressAnimation;
use crate::graphwar_nodes::GraphwarNodes;

#[repr(C)]
#[derive(GodotClass)]
#[class(base = Button)]
pub struct GraphwarButton {
    animation_rect: Option<Gd<ColorRect>>,
    long_press_animation: Option<Gd<GraphwarLongPressAnimation>>,
    subscribers: Vec<Box<dyn FnMut(&str)>>,
    long_press_duration: Duration,
    pressed_at: Option<Instant>,
    base: Base<Button>,
    #[export]
    input_text: GString,
    #[export]
    long_press_input_text: GString,
    #[cfg(not(feature = "player-build"))]
    diagnostics: ButtonDiagnostics,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    use std::mem::{offset_of, size_of};
    type B = GraphwarButton;
    let extra = size_of::<Gd<ColorRect>>() - 16;
    assert!(offset_of!(B, animation_rect) == 0);
    assert!(offset_of!(B, long_press_animation) == 0x18 + extra);
    assert!(offset_of!(B, subscribers) == 0x38 + 2 * extra);
    assert!(offset_of!(B, long_press_duration) == 0x50 + 2 * extra);
    assert!(offset_of!(B, pressed_at) == 0x60 + 2 * extra);
    assert!(offset_of!(B, base) == 0x70 + 2 * extra);
    assert!(offset_of!(B, input_text) == 0x88 + 3 * extra);
    assert!(offset_of!(B, long_press_input_text) == 0x90 + 3 * extra);
    if !cfg!(debug_assertions) { assert!(extra == 0); }
    if cfg!(feature = "player-build") {
        assert!(size_of::<B>() == 0x98 + 3 * extra);
    }
};

impl GraphwarButton {
    pub fn set_input_text_native(&mut self, text: &str) {
        self.input_text = GString::from(text);
    }

    /// Windows 2.0.60 COFF 真名，RVA 0x30a60。0x30a72..0x30a9c 向 +0x38 的
    /// Vec 追加两个机器字。Linux 同形内联见 0x3a38ab 与 0x3f0390。
    pub fn add_pressed_callback(&mut self, cb: Box<dyn FnMut(&str)>) {
        self.subscribers.push(cb);
    }

    pub fn input_text_native(&self) -> String {
        self.input_text.to_string()
    }
}

#[godot_api]
impl IButton for GraphwarButton {
    fn init(base: Base<Button>) -> Self {
        Self {
            animation_rect: None,
            long_press_animation: None,
            subscribers: Vec::new(),
            long_press_duration: Duration::new(0, LONG_PRESS_HOLD_NANOS),
            pressed_at: None,
            base,
            input_text: GString::new(),
            long_press_input_text: GString::new(),
            #[cfg(not(feature = "player-build"))]
            diagnostics: ButtonDiagnostics::default(),
        }
    }

    fn ready(&mut self) {
        #[cfg(not(feature = "player-build"))]
        { self.diagnostics.ready_calls += 1; }
        let myself = self.to_gd();
        for link in SIGNAL_LINKS {
            let callable = myself.callable(link.name);
            self.base_mut().connect(link.name, &callable);
        }
        if let Some(parent) = self.base().get_parent() {
            self.animation_rect =
                GraphwarNodes::get_node_by_name_rec::<ColorRect>(parent, NODE_ANIMATION_RECT);
        }
    }

    // 0x4e42bb..0x4e42df。空文本保留按压状态，否则先释放，再看表长。
    fn process(&mut self, _delta: f64) {
        #[cfg(not(feature = "player-build"))]
        { self.diagnostics.process_calls += 1; }
        if self.long_press_input_text.is_empty() || self.pressed_at.take().is_none() {
            return;
        }
        for callback in &mut self.subscribers {
            callback(&self.long_press_input_text.to_string()); // 0x4e434f / 0x4e4370
        }
        #[cfg(not(feature = "player-build"))]
        if !self.subscribers.is_empty() || !self.diagnostics.callables.is_empty() {
            self.diagnostics.dispatch(&self.long_press_input_text);
            self.diagnostics.long_press_emits += 1;
            self.signals().long_press_finished().emit();
        }
    }
}

#[godot_api]
impl GraphwarButton {
    #[cfg(not(feature = "player-build"))]
    #[signal]
    fn long_press_finished();

    #[cfg(not(feature = "player-build"))]
    #[signal]
    fn input_selected(text: GString);

    #[func]
    fn button_down(&mut self) {
        #[cfg(not(feature = "player-build"))]
        { self.diagnostics.button_down_calls += 1; }
        self.pressed_at = Some(Instant::now()); // 0x4ef39d
        if let Some(animation) = &mut self.long_press_animation {
            let mut animation = animation.bind_mut(); // 0x4ef3c0
            animation.begin_press(Instant::now()); // 0x4ef3e2
            animation.base_mut().queue_redraw(); // 0x4ef417
        }
    }

    #[func]
    fn pressed(&mut self) {
        #[cfg(not(feature = "player-build"))]
        { self.diagnostics.pressed_calls += 1; }
        for callback in &mut self.subscribers {
            callback(&self.input_text.to_string()); // 0x4ef5ef / 0x4ef610
        }
        #[cfg(not(feature = "player-build"))]
        {
            self.diagnostics.dispatch(&self.input_text);
            self.diagnostics.input_selected_emits += 1;
            let text = self.input_text.clone();
            self.signals().input_selected().emit(&text);
        }
    }

    #[func]
    fn button_up(&mut self) {
        #[cfg(not(feature = "player-build"))]
        { self.diagnostics.button_up_calls += 1; }
        self.pressed_at = None; // 0x4ef6aa
        if let Some(animation) = &mut self.long_press_animation {
            let mut animation = animation.bind_mut();
            animation.release(); // 0x4ef6e9
            animation.base_mut().queue_redraw(); // 0x4ef714
        }
    }
}

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/graphwar_button_diagnostics.rs");
#[cfg(test)]
mod tests {
    use super::*;
    use crate::graphwar_button::{self, ButtonState, Stamp};
    use crate::_scaffold::api::join_text;

    /// `ready` 连的必须是原版那 3 条，且信号名 = 处理函数名（同一个 `&str`）。
    #[test]
    fn ready_connects_exactly_the_three_original_signals() {
        let names: Vec<&str> = graphwar_button::SIGNAL_LINKS.iter().map(|l| l.name).collect();
        assert_eq!(names, vec!["pressed", "button_up", "button_down"]);
        for link in graphwar_button::SIGNAL_LINKS {
            // 原版是"信号名与处理函数名同一地址"⇒ 名字相同。
            assert_eq!(link.name.len() as u8, link.len, "{}", link.name);
        }
    }

    /// 自造信号**不能**用基类已有的信号名（`BaseButton` 有 `pressed`/`button_up`/
    /// `button_down`/`toggled`）⇒ 本条同时锁住"我们加了哪两个"。
    #[test]
    fn custom_signals_do_not_shadow_base_class_signals() {
        let base_signals = ["pressed", "button_up", "button_down", "toggled"];
        for name in ["long_press_finished", "input_selected"] {
            assert!(
                !base_signals.contains(&name),
                "{name} 与 BaseButton 的信号同名，Godot 侧会打架"
            );
        }
    }

    /// 初始状态 = `init`（`0x4e3e00`）写出来的那 7 个值。
    #[test]
    fn initial_state_matches_the_original_init() {
        let state = ButtonState::new();
        assert_eq!(state.press, Stamp::NONE);
        assert_eq!(state.press.nanos, graphwar_button::NANOS_PER_SEC);
        assert_eq!(state.hold.nanos, graphwar_button::LONG_PRESS_HOLD_NANOS);
        assert!(!state.animation_linked);
        assert_eq!(state.subscribers, 0);
        assert!(!state.press.is_pressed());
    }

    /// 无引擎时检查对拍模型的单次派发。实际节点另跑 tools/function_button_live.py。
    #[test]
    fn button_trace_consumes_long_press_once() {
        let mut state = ButtonState::new();
        state.long_press_input_text = "S".to_owned();
        // 原版 `process` 的第 4 步是"无订阅者就返回"（`+0x48` 当长度）⇒ 先得有 1 个。
        state.subscribers = 1;

        // 还没按下 ⇒ 不发。
        assert_eq!(state.process(), None);

        let now = Stamp::now(7, 123);
        state.button_down(now, now);
        assert!(state.press.is_pressed());
        assert_eq!(state.process(), Some("S"));
        // 一次性：第二次已经是哨兵。
        assert_eq!(state.process(), None);
        assert!(!state.press.is_pressed());
    }

    /// `Stamp` 的哨兵语义：`elapsed()` 的 nanos 永远 < 1e9，所以「按着」判定永假不了。
    #[test]
    fn a_fresh_elapsed_stamp_is_always_pressed() {
        for nanos in [0u32, 1, 999_999_999] {
            assert!(Stamp::now(0, nanos).is_pressed());
        }
        assert!(!Stamp::NONE.released().is_pressed());
    }

    /// `join_text` 的分隔符与空表行为（验收脚本按 `|` 切串）。
    #[test]
    fn join_text_uses_pipe_and_handles_empty() {
        assert_eq!(join_text::<&str>(&[]), "");
        assert_eq!(join_text(&["a"]), "a");
        assert_eq!(join_text(&["a", "b"]), "a|b");
    }
}
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;
