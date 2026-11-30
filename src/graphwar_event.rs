//! 原版 `src/graphwar_event.rs` —— **72 变体/74 事件的载荷结构体 + 主枚举 + 3 个手写方法**。
//!
//! ## 原版这个文件是什么（T98 §147.3 + T107 §153 + 本轮 §173）
//!
//! 一个**≥1154 行的纯类型/枚举定义文件**：74 个 `*Event` 载荷结构体 + 主枚举 `GraphwarEvent`
//! （74 个 newtype 变体，每个包一个 `*Event`）。编译后机器码里只有 **3 个手写方法**，
//! 其余全是 `#[derive(Serialize, Deserialize, Clone)]` 的展开产物与 drop glue：
//!
//! | android vaddr | st_size | 符号（`.symtab` 真名） | 是什么 | 本轮 |
//! |---|---|---|---|---|
//! | `0x4691a4` | 540 | `…::GraphwarEvent::deserialize` | **固有**方法（手写） | ✅ 体已落码 |
//! | `0x4693c0` | 188 | `…::GraphwarEvent::make_new_connection_request_event` | **固有**方法（手写） | ✅ 体已落码（T107） |
//! | `0x46947c` | 304 | `…::GraphwarEvent::serialize` | **固有**方法（手写） | ✅ 体已落码 |
//! | `0x4695ac` | 1704 | `…::_::_<impl serde::ser::Serialize for …GraphwarEvent>::serialize` | **derive 展开** | ✅ 用 `#[derive]` 表达 |
//! | `0x469c54` | 5564 | `…::_::_<impl serde::de::Deserialize for …GraphwarEvent>::deserialize` | **derive 展开** | ✅ 用 `#[derive]` 表达 |
//!
//! 判别依据（`fixtures/denom_serde_plan.txt` §1，P1 是决定性的那条，语言事实）：
//! **`#[derive(X)]` 只生成 `impl X for T`，永远不生成固有方法** ⇒ 名字是
//! `module::Type::method`（固有）的那 3 条一定是人手写的；名字是
//! `module::_::_<impl serde::… for Type>::method` 的那些必须另找证据（`__Visitor`/
//! `__FieldVisitor` 家族 + 体内 own=0 的模板体）才判 derive。
//! 逐条证据表：`fixtures/denom_serde_evidence.tsv`（16 行，含 5 组对照）。
//!
//! ## 本文件落到哪一步（诚实清单，2026-11-29 / T126 更新）
//!
//! * ✅ **G2 `make_new_connection_request_event`**：`0x4693c0` 全 47 条指令读完（T107）。
//! * ✅ **G1 `deserialize` / G3 `serialize`：函数体已落码**（本轮）。这不再是"缺依赖"的
//!   登记项 —— 依赖已由 lead 的 `2d35bc6` 引入（`serde`/`serde_json`/`chrono`），
//!   两条体的语义见下：
//!   * `serialize(&self) -> Result<Vec<u8>, serde_json::Error>` = **`serde_json::to_vec(self)`**
//!     一句话。判据不是"看起来像"，是 `0x469498 mov w0,#0x80` 那个 **128** 正好是
//!     `serde_json-1.0.154/src/ser.rs:2213` `to_vec` 体里 `Vec::with_capacity(128)` 的字面量，
//!     加上失败臂 drop 的 40 字节堆对象 = `serde_json::error::ErrorImpl`
//!     （`code`+`line`+`column`；`ErrorCode::Message(Box<str>)`=0 释放 `(ptr,len)`、
//!     `ErrorCode::Io(io::Error)`=1 drop io::Error、再 `dealloc(_,40,8)`）。
//!   * `deserialize(bytes: &[u8]) -> Result<GraphwarEvent, ()>` =
//!     `from_utf8` → `serde_json::from_str` → 两条失败臂 `print!`（**stdout**）+ 返回 `Err(())`。
//!     ⚠️ 错误类型的**具体写法不可确证**：两条失败臂只写判别值、不写 payload ⇒ 错误载荷是 ZST，
//!     `Result<GraphwarEvent, ()>` 与 `Option<GraphwarEvent>` 在机器码上**完全不可区分**
//!     （都是 72 字节 + niche `0x8000_0000_0000_004a`）。本文件取前者，**这条是推断**。
//! * ✅ **74 个 `*Event` 载荷结构体全部落码**（字段名/顺序 `逐位`，类型 `观测`）；
//!   其中 **10 个字段的类型是降级表达**（9 个枚举 + 1 个 socket 地址 → `String`），
//!   逐条列在 §「类型降级清单」。**没有用一个猜的字段名凑数**。
//!
//! ⚠️ **本文件当前不在 crate 里**：`src/lib.rs` 是 `AGENTS.md`「合并纪律」列出的**禁区**，
//! 本轮不动它。文件通过 `tests/graphwar_event.rs` 的 `#[path = "../src/graphwar_event.rs"]`
//! 编进测试二进制（先例：`tests/graphwar_computer_player_manager.rs`）⇒ 代码**有编译、有单测**，
//! 但还没被生产路径调用。要真正进 crate 需要**二选一**（都在本轮写范围之外，交 lead 决定）：
//! ① `src/lib.rs` 加一行 `pub mod graphwar_event;`；
//! ② `src/events.rs` 加两行 `#[path = "graphwar_event.rs"] pub mod graphwar_event;`。
//!
//! 地址口径：本文件所有 `0x…` 都是 **Android 2.0.60 arm64 的 ELF vaddr**（未 strip，
//! `.symtab` 真名可用）。**不要**与 Linux x86-64 那份换算 —— 两份布局无关。

use serde::{Deserialize, Serialize};

// ---------------------------------------------------------------------------
// 1. `GraphwarEvent` 的判别值 / 机器布局（全部来自指令立即数与 `.rodata` 常量）
// ---------------------------------------------------------------------------

/// `GraphwarEvent` 内部判别值的高位基（全库一致）。
///
/// 真值：`0x469244`（`mov x8,#0x4a` + `movk x8,#0x8000,lsl#48`）、
/// `0x469268`/`0x469318`（同一个 `0x8000_0000_0000_004a`）、
/// `0x196c60` 的 16 字节常量首字 = `04 00 00 00 00 00 00 80`。**观测**。
///
/// 为什么判别值长这样（**这条是本轮实测的对照，不是猜**）：一个**没有显式判别值**的
/// 74 变体 derive 枚举编译出来是 `0..=73` 的 1 字节判别值（§6 的单测
/// `plain_enum_discriminant_is_small_not_tag_base` 用本机编译器现场验证）；
/// 而原版 `make_new_connection_request_event` 是从 `.rodata 0x196c60` 整 16 字节
/// 拷 `{0x8000_0000_0000_0004, 3}` 进返回值的 ⇒ **这个基来自源码**（显式判别值）。
/// 本文件因此用 `#[repr(u64)] + 变体 = 0x8000_…|i` 表达。**观测**。
pub const TAG_BASE: u64 = 0x8000_0000_0000_0000;

/// `NewConnectionRequest`（= `events::Event::NewConnectionRequest` = 4）的判别值。
///
/// 真值：`0x46941c` `adrp x8,0x196000` + `0x46942c` `ldr q0,[x8,#0xc60]` 取 16 字节
/// `04 00 00 00 00 00 00 80 | 03 00 00 00 00 00 00 00`，`0x469434` `str q0,[x19]`
/// ⇒ 写进返回值的 `+0x00`。第二字 `3` = `major_version` 的长度。**观测**。
pub const TAG_NEW_CONNECTION_REQUEST: u64 = 0x8000_0000_0000_0004;

/// **INVALID 哨兵**：`deserialize` 两条失败路径写进返回值的判别值。
///
/// 真值：`0x469244`（UTF-8 失败臂）与 `0x469268`+`0x469318`（serde_json 失败臂）
/// 把 `0x8000_0000_0000_004a` 写进 `[x19]`（返回值首字）；成功路径
/// `0x469288 ldr x8,[sp,#0x38]; cmp x8,x20; b.ne 0x469334` 用它做"是不是错误"的判据。
/// `0x4a` = 74 = **变体数**，落在 `0..=73` 之外 ⇒ 不可能是合法变体。**观测**。
///
/// **本轮定案（T126 §173）**：它就是 `Result<GraphwarEvent, _>` 的 **niche 取值**
/// （"合法判别值集合的下一个"），不是源码里写的常量 —— 依据是 derive
/// `Deserialize`（`0x469c54`）里构造返回值时用 `sub x8, x21, #N` 从 `x21 = 0x…004a`
/// 反推各变体判别值（如 `0x46ab14 sub x8,x21,#0x40` = `0x4a-0x40` = **10** = `BotAdded`），
/// 也就是 rustc 把 `0x…004a` 当成"紧邻合法区间的那个 niche 值"复用了。**观测**。
///
/// ⚠️ 同一个常量 `0x8000_0000_0000_004a` 在
/// [`crate::graphwar_client_connection_handler::STREAM_READ_NONE`] 里出现过（语义未知，见那里）；
/// 两处**是不是同一个哨兵**未证 —— 地址不同构件、无跨构建键，**未知**。
pub const TAG_INVALID: u64 = 0x8000_0000_0000_004a;

/// `GraphwarEvent` 的**机器宽度**：72 字节。
///
/// 真值：`deserialize` 成功路径 `0x469334..0x469350` 逐字拷
/// `stp q0,q1,[x19,#0x20]` + `str x8,[x19,#0x40]` + `stp q1,q0,[x19]`
/// = `16+16+8` 落在 `+0x20..+0x48`、`32` 落在 `+0x00..+0x20` ⇒ 共 **0x48** 字节。**观测**。
pub const EVENT_BYTES: usize = 0x48;

/// `serialize` 里 `Vec::with_capacity(128)` 的那个 128。
///
/// 真值：`0x469498` `mov w0,#0x80` + `0x46949c` `mov w1,#0x1` + `bl __rust_alloc`
/// （`__rust_alloc(0x80, 1)`），`0x4694a8 mov w8,#0x80` 再把 cap 存进栈上的 Vec。
/// **128 = `serde_json::to_vec` 内部 `Vec::with_capacity(128)` 的字面量** —— 这是
/// "`serialize` 就是 `serde_json::to_vec(self)`" 的关键判据之一。**观测**。
pub const SERIALIZE_VEC_CAPACITY: usize = 128;

// ---------------------------------------------------------------------------
// 2. `deserialize` 的两条失败路径（`print!` 格式串，含原版 source 行号）
// ---------------------------------------------------------------------------
//
// 原版 `GraphwarEvent::deserialize`（`0x4691a4`，540 B）的控制流（全读，**观测**）：
//
//   0x4691bc  x8 = sp+0x10; stp x0,x1,[sp]      ; 入参 (&bytes, len) 落栈
//   0x4691c4  bl core::str::converts::from_utf8 ; ← 先做 UTF-8 校验
//   0x4691c8  ldr x8,[sp,#0x10]; cmp x8,#1; b.ne 0x469264
//             └─ x8 == 1（Err）⇒ 继续往下 = **UTF-8 失败臂**（0x4691d4..0x469260）
//   0x469264  （UTF-8 成功）ldp x8,x9,[sp,#0x18] …
//   0x469284  bl serde_json::de::from_trait    ; = serde_json::from_str::<GraphwarEvent>
//   0x469288  ldr x8,[sp,#0x38]; cmp x8,x20(=TAG_INVALID); b.ne 0x469334
//             └─ 相等 = 错误 ⇒ 继续 = **JSON 失败臂**（0x469294..0x469330）
//   0x469334  （成功）逐字拷 0x48 字节到返回值 = GraphwarEvent
//
// 两个失败臂的公共形状：`bl chrono::offset::utc::Utc::now` → `bl alloc::fmt::format`
//   （内层串 = `MSG_DESERIALIZE_INNER`）→ `bl std::io::stdio::_print`（外层串 = 带行号那条）
//   → 返回值首字写 `TAG_INVALID`，**payload 区一个字节都不写**（⇒ 错误载荷是 ZST）。
//   ⚠️ 是 **stdout**（`std::io::stdio::_print`），不是 `eprintln!`。
//
// 行号归属（T107 新增，T98 只知道两条串存在、没说哪条对应哪个分支）：
//   0x469220 `adrp x0,0x17c000` + `add x0,x0,#0x634` ⇒ vaddr `0x17c634` ⇒ **:1154** ⇒ **UTF-8 臂**
//   0x4692f0 `adrp x0,0x18c000` + `add x0,x0,#0xc2c` ⇒ vaddr `0x18cc2c` ⇒ **:1149** ⇒ **JSON 臂**
//
// **本轮（T126 §173）新增的关键一条：内层 `{}` 打的是「输入」不是「错误原因」。**
//   * UTF-8 臂 `0x4691e0 mov x8,sp` ⇒ 格式化的实参是**入参 byte slice**（`sp` 上就是
//     `(&[u8].ptr, len)`），fmt 函数 `0x46d6d4` = `<&T as core::fmt::Debug>::fmt`
//     ⇒ 源码是 `{:?}` 打在 `&[u8]` 上（打出来是 `[123, 34, …]`）。
//   * JSON 臂 `0x46929c add x8,sp,#0x28` ⇒ 实参是**入参 `&str`**（`sp+0x28` 就是
//     `from_utf8` 的 Ok payload），fmt 函数 `0x46d858` = `<&T as core::fmt::Display>::fmt`
//     ⇒ 源码是 `{}` 打在 `&str` 上（打出来是原始 JSON 文本）。
//   ⚠️ 两条臂共用的内层串 `.rodata 0x180e61` 长度前缀是 `0x16` = 22 = `"Failed to deserialize "`；
//   尾随字节 `\xc0\x01.` 到底是"占位符编码 + 一个句点"还是"占位符编码 + 填充"**未确证**
//   （见 `docs/06-verification.md` (6-173.5)），所以本文件的内层串按 T107 的读法取 `"Failed to deserialize {}"`
//   **不带句点**，并且单测只钉前缀、不钉结尾。

/// 两条失败臂共用的内层格式串（`0x4691f0` / `0x4692ac` 都取 `0x180e61`，长度前缀 `0x16` = 22）。**观测**。
pub const MSG_DESERIALIZE_INNER: &str = "Failed to deserialize {}";

/// **JSON 解析失败**（`serde_json::from_str` 返回 Err）时的外层格式串。
///
/// 真值：`0x4692f0` → `.rodata 0x18cc2c`（字节 `01 5b c0 1f 5d 20 73 72 63 …`）。**观测**。
pub const MSG_DESERIALIZE_JSON_FAIL: &str = "[{}] src/graphwar_event.rs:1149 - {}\n";

/// **UTF-8 校验失败**（`core::str::from_utf8` 返回 Err）时的外层格式串。
///
/// 真值：`0x469220` → `.rodata 0x17c634`。**观测**。
pub const MSG_DESERIALIZE_UTF8_FAIL: &str = "[{}] src/graphwar_event.rs:1154 - {}\n";

/// `deserialize` 的失败阶段 —— 两条臂各自带一条**不同的 source 行号**，这就是"手写"的铁证：
/// derive 展开的代码不会有 `[{}] …:1149 - …` 这种手搓 `print!`（它连 `panic!` 都不走，
/// 所以 `panic::Location` 一条都没有 ⇒ 这 3 条永远进不了 527 分母，见 T98 §147.3.3）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DeserializeFailure {
    /// `core::str::from_utf8` 失败（`0x4691c8` 的 `cmp x8,#1` 走 Err）。
    InvalidUtf8,
    /// `serde_json::from_str` 失败（`0x469288` 的 `cmp x8,x20`）。
    InvalidJson,
}

impl DeserializeFailure {
    /// 该失败阶段对应的 `print!` 外层格式串（含原版 source 行号）。**观测**。
    pub const fn message(self) -> &'static str {
        match self {
            DeserializeFailure::InvalidUtf8 => MSG_DESERIALIZE_UTF8_FAIL,
            DeserializeFailure::InvalidJson => MSG_DESERIALIZE_JSON_FAIL,
        }
    }

    /// 该失败阶段对应的原版 source 行号（从上面两条格式串里取出来，便于断言）。**观测**。
    pub const fn source_line(self) -> u32 {
        match self {
            DeserializeFailure::InvalidUtf8 => 1154,
            DeserializeFailure::InvalidJson => 1149,
        }
    }
}

// ---------------------------------------------------------------------------
// 3. 两个**嵌套**负载结构体（线上它们嵌在某个 `*Event` 的字段里）
// ---------------------------------------------------------------------------
//
// ⚠️ 归属声明：原版这两个类型的 serde impl 完整路径**不在** `graphwar_event.rs`：
//   `GraphwarColor` → 与 `graphwar_color_manager` 同族（T56/T66 已登记，**归属未定案**）；
//   `GameInfo` → `graphwarrust::graphwar_game_info::…`（`docs/16` §30.9，**确证**）。
// 本文件为"自包含闭环"（`#[path]` 编译时需要）暂放本地副本，等 `src/lib.rs` 解禁后
// 应改成 `use crate::graphwar_game_info::GameInfo;` —— 登记在 `docs/06-verification.md` (6-173.7)。

/// `{"r":149,"g":5,"b":62}` —— 颜色。`ColorInfoEvent.color` 的值就是这个结构体。
///
/// **观测**：`tools/wire_fields.py --struct 0x464c00` 读出三个键依次是 `r`、`g`、`b`；
/// 三者的 `serialize_field` 单态都是 `0x3cc330`（`u8`），与真实报文里的
/// `{"r":149,"g":5,"b":62}` 一致（`fixtures/protocol_live_frames.jsonl` 1717 帧逐位复核）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct GraphwarColor {
    /// 单态 `0x3cc330`（`u8`）。
    pub r: u8,
    /// 单态 `0x3cc330`（`u8`）。
    pub g: u8,
    /// 单态 `0x3cc330`（`u8`）。
    pub b: u8,
}

/// `{"room_name":…,"game_state":…,…}` —— 房间信息（**9 个字段**）。
///
/// **字段名与顺序：`逐位`**（`tools/wire_fields.py --struct 0x5060d0` 的
/// `lea rsi / mov edx,LEN / call <serialize_field 单态>` 序列；1717 真帧键序复核）。
///
/// ⚠️ **类型有 6 处降级**（与 `src/events.rs::GameInfo` 的登记一致，不是本轮新引入）：
/// 5 个枚举字段（`game_state`/`axis_mode`/`function_mode`/`turn_mode`/`time_mode`）
/// 与 1 个 socket 地址字段在这里用 `String` 表达。线上字节**完全相同**（枚举的 serde
/// 表示就是变体名串），所以不影响 §173.4 的逐位对拍；**但源码类型不同**，
/// 要复原真类型需要给 `graphwar_mode_manager` / `graphwar_turn_manager` / `turnstate`
/// 里的枚举加 `Serialize`/`Deserialize` —— 超出本任务写范围（登记 `docs/06-verification.md` (6-173.7)）。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct GameInfoPayload {
    /// 单态 `0x3cb250`（`String`）。
    pub room_name: String,
    /// 单态 `0x3cc260` — 原版真类型 `enum GameState`（8 变体）。**降级为 `String`**。
    pub game_state: String,
    /// 单态 `0x3cc060`。其中 `u32` 一份（`docs/06-verification.md` (6-109) 取证）；本文件用 `i64`。
    pub current_player_count: i64,
    /// 单态 `0x3cbab0` — 原版是 32 字节 2 变体枚举（形状 `std::net::SocketAddr`，
    /// 身份=推断）。**降级为 `String`**。
    pub address: String,
    /// 单态 `0x3cb560` — 原版真类型 `enum AxisMode`（4 变体）。**降级为 `String`**。
    pub axis_mode: String,
    /// 单态 `0x3cb670` — 原版真类型 `enum FunctionMode`（2 变体）。**降级为 `String`**。
    pub function_mode: String,
    /// 单态 `0x3cbf70` — 原版真类型 `enum TurnMode`（2 变体）。**降级为 `String`**。
    pub turn_mode: String,
    /// 单态 `0x3cbce0` — 原版真类型 `enum TimeMode`（6 变体）。**降级为 `String`**。
    pub time_mode: String,
    /// 单态 `0x3cbb80`（`bool`）。
    pub locked: bool,
}

/// `GameInfoPayload` 的字段个数（`struct GameInfo with 9 elements`）。**观测**。
pub const GAME_INFO_FIELD_COUNT: usize = 9;


// ---------------------------------------------------------------------------
// 4. 74 个 `*Event` 载荷结构体（名字 = derive 里 `serialize_struct` 的字面量）
// ---------------------------------------------------------------------------
//
// 全量来自 **`serialize_field` / `serialize_struct` 的 `.rodata` 字面量**
// （`tools/wire_fields.py --json`，x86-64 侧 74/74 出全；arm64 侧 `0x4695ac` 逐臂复核），
// 字段名与顺序 = 线上键序，**类型**来自 `serialize_field` 的**单态地址**（同单态 = 同 Rust 类型）。
// 核验：`fixtures/protocol_live_frames.jsonl` 的 **1717 条官服真帧**逐条
// `deserialize` → `serialize` **逐字节相同**（`docs/06-verification.md` (6-173.4)）。
//
// ⚠️ **10 个字段的类型是降级表达**（下面每条的字段表里带 ⚠️ 标记）：9 个枚举字段
// （`GraphwarTeam`/`GameState`/`EffectType`/`AxisMode`/`FunctionMode`/`TurnMode`/`TimeMode`）
// + 1 个 socket 地址字段，全部写成 `String`。线上字节完全相同（枚举的 serde 表示就是
// 变体名串），但**源码类型未复原**——真类型住在别的原版模块里，给它们加 derive
// 超出本任务写范围（登记 `docs/06-verification.md` (6-173.7)）。

/// `Tick` —— 线上键名 `"Tick"`，判别值 `0x8000_0000_0000_0000 | 0`（= `0`）。
///
/// serde 名字 = `TickEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `current_tick` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TickEvent {
    /// 单态 `0x3cc060`。
    pub current_tick: i64,
}

/// `TickRequest` —— 线上键名 `"TickRequest"`，判别值 `0x8000_0000_0000_0000 | 1`（= `1`）。
///
/// serde 名字 = `TickRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TickRequestEvent {}

/// `TickReply` —— 线上键名 `"TickReply"`，判别值 `0x8000_0000_0000_0000 | 2`（= `2`）。
///
/// serde 名字 = `TickReplyEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `current_tick` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TickReplyEvent {
    /// 单态 `0x3cc060`。
    pub current_tick: i64,
}

/// `Subscribe` —— 线上键名 `"Subscribe"`，判别值 `0x8000_0000_0000_0000 | 3`（= `3`）。
///
/// serde 名字 = `SubscribeEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `subscriber_id` | `i64` | `0x3cc060`（i64） |
/// | `subscribed_event_type` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SubscribeEvent {
    /// 单态 `0x3cc060`。
    pub subscriber_id: i64,
    /// 单态 `0x3cb250`。
    pub subscribed_event_type: String,
}

/// `NewConnectionRequest` —— 线上键名 `"NewConnectionRequest"`，判别值 `0x8000_0000_0000_0000 | 4`（= `4`）。
///
/// serde 名字 = `NewConnectionRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `major_version` | `String` | `0x3cb250`（String） |
/// | `minor_version` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NewConnectionRequestEvent {
    /// 单态 `0x3cb250`。
    pub major_version: String,
    /// 单态 `0x3cb250`。
    pub minor_version: String,
}

/// `NewConnection` —— 线上键名 `"NewConnection"`，判别值 `0x8000_0000_0000_0000 | 5`（= `5`）。
///
/// serde 名字 = `NewConnectionEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NewConnectionEvent {
    /// 单态 `0x3cc060`。
    pub connection_id: i64,
}

/// `ConnectionRemoved` —— 线上键名 `"ConnectionRemoved"`，判别值 `0x8000_0000_0000_0000 | 6`（= `6`）。
///
/// serde 名字 = `ConnectionRemovedEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `i64` | `0x3cc060`（i64） |
/// | `reason` | `Option<String>` | `0x3cb440`（Option<String>） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ConnectionRemovedEvent {
    /// 单态 `0x3cc060`。
    pub connection_id: i64,
    /// 单态 `0x3cb440`。
    pub reason: Option<String>,
}

/// `ConnectedToServer` —— 线上键名 `"ConnectedToServer"`，判别值 `0x8000_0000_0000_0000 | 7`（= `7`）。
///
/// serde 名字 = `ConnectedToServerEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ConnectedToServerEvent {
    /// 单态 `0x3cc060`。
    pub connection_id: i64,
}

/// `NewPlayerRequest` —— 线上键名 `"NewPlayerRequest"`，判别值 `0x8000_0000_0000_0000 | 8`（= `8`）。
///
/// serde 名字 = `NewPlayerRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NewPlayerRequestEvent {
    /// 单态 `0x3cc060`。
    pub connection_id: i64,
}

/// `NewBotRequest` —— 线上键名 `"NewBotRequest"`，判别值 `0x8000_0000_0000_0000 | 9`（= `9`）。
///
/// serde 名字 = `NewBotRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `i64` | `0x3cc060`（i64） |
/// | `level` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NewBotRequestEvent {
    /// 单态 `0x3cc060`。
    pub connection_id: i64,
    /// 单态 `0x3cc060`。
    pub level: i64,
}

/// `BotAdded` —— 线上键名 `"BotAdded"`，判别值 `0x8000_0000_0000_0000 | 10`（= `10`）。
///
/// serde 名字 = `BotAddedEvent`（derive 里 `serialize_struct` 的字面量），**3 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `i64` | `0x3cc060`（i64） |
/// | `player_id` | `i64` | `0x3cc060`（i64） |
/// | `level` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BotAddedEvent {
    /// 单态 `0x3cc060`。
    pub connection_id: i64,
    /// 单态 `0x3cc060`。
    pub player_id: i64,
    /// 单态 `0x3cc060`。
    pub level: i64,
}

/// `ChangeTeamRequest` —— 线上键名 `"ChangeTeamRequest"`，判别值 `0x8000_0000_0000_0000 | 11`（= `11`）。
///
/// serde 名字 = `ChangeTeamRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ChangeTeamRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_id: i64,
}

/// `RemovePlayerRequest` —— 线上键名 `"RemovePlayerRequest"`，判别值 `0x8000_0000_0000_0000 | 12`（= `12`）。
///
/// serde 名字 = `RemovePlayerRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RemovePlayerRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_id: i64,
}

/// `PlayerInfo` —— 线上键名 `"PlayerInfo"`，判别值 `0x8000_0000_0000_0000 | 13`（= `13`）。
///
/// serde 名字 = `PlayerInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `i64` | `0x3cc060`（i64） |
/// | `connection_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PlayerInfoEvent {
    /// 单态 `0x3cc060`。
    pub player_id: i64,
    /// 单态 `0x3cc060`。
    pub connection_id: i64,
}

/// `EntityRemoved` —— 线上键名 `"EntityRemoved"`，判别值 `0x8000_0000_0000_0000 | 14`（= `14`）。
///
/// serde 名字 = `EntityRemovedEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EntityRemovedEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
}

/// `SoldierInfo` —— 线上键名 `"SoldierInfo"`，判别值 `0x8000_0000_0000_0000 | 15`（= `15`）。
///
/// serde 名字 = `SoldierInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `soldier_id` | `i64` | `0x3cc060`（i64） |
/// | `player_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SoldierInfoEvent {
    /// 单态 `0x3cc060`。
    pub soldier_id: i64,
    /// 单态 `0x3cc060`。
    pub player_id: i64,
}

/// `AddSoldierRequest` —— 线上键名 `"AddSoldierRequest"`，判别值 `0x8000_0000_0000_0000 | 16`（= `16`）。
///
/// serde 名字 = `AddSoldierRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AddSoldierRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_id: i64,
}

/// `RemoveSoldierRequest` —— 线上键名 `"RemoveSoldierRequest"`，判别值 `0x8000_0000_0000_0000 | 17`（= `17`）。
///
/// serde 名字 = `RemoveSoldierRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RemoveSoldierRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_id: i64,
}

/// `AxisModeChangeRequest` —— 线上键名 `"AxisModeChangeRequest"`，判别值 `0x8000_0000_0000_0000 | 18`（= `18`）。
///
/// serde 名字 = `AxisModeChangeRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AxisModeChangeRequestEvent {}

/// `FunctionModeChangeRequest` —— 线上键名 `"FunctionModeChangeRequest"`，判别值 `0x8000_0000_0000_0000 | 19`（= `19`）。
///
/// serde 名字 = `FunctionModeChangeRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionModeChangeRequestEvent {}

/// `TurnModeChangeRequest` —— 线上键名 `"TurnModeChangeRequest"`，判别值 `0x8000_0000_0000_0000 | 20`（= `20`）。
///
/// serde 名字 = `TurnModeChangeRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnModeChangeRequestEvent {}

/// `TimeModeChangeRequest` —— 线上键名 `"TimeModeChangeRequest"`，判别值 `0x8000_0000_0000_0000 | 21`（= `21`）。
///
/// serde 名字 = `TimeModeChangeRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TimeModeChangeRequestEvent {}

/// `GameNameRequest` —— 线上键名 `"GameNameRequest"`，判别值 `0x8000_0000_0000_0000 | 22`（= `22`）。
///
/// serde 名字 = `GameNameRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `game_name` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameNameRequestEvent {
    /// 单态 `0x3cb250`。
    pub game_name: String,
}

/// `TargetInfo` —— 线上键名 `"TargetInfo"`，判别值 `0x8000_0000_0000_0000 | 23`（= `23`）。
///
/// serde 名字 = `TargetInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `target_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TargetInfoEvent {
    /// 单态 `0x3cc060`。
    pub target_id: i64,
}

/// `TeamInfo` —— 线上键名 `"TeamInfo"`，判别值 `0x8000_0000_0000_0000 | 24`（= `24`）。
///
/// serde 名字 = `TeamInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `team` | `String` | `0x3cbe80`（enum GraphwarTeam → **降级** `String`） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TeamInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// enum GraphwarTeam → **降级** `String` —— 线上逐位相同，源码类型未复原。
    pub team: String,
}

/// `RemoveTeam` —— 线上键名 `"RemoveTeam"`，判别值 `0x8000_0000_0000_0000 | 25`（= `25`）。
///
/// serde 名字 = `RemoveTeamEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RemoveTeamEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
}

/// `PosInfo` —— 线上键名 `"PosInfo"`，判别值 `0x8000_0000_0000_0000 | 26`（= `26`）。
///
/// serde 名字 = `PosInfoEvent`（derive 里 `serialize_struct` 的字面量），**4 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `pos_x` | `f64` | `0x3cb760`（f64） |
/// | `pos_y` | `f64` | `0x3cb760`（f64） |
/// | `radius` | `f64` | `0x3cb760`（f64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PosInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cb760`。
    pub pos_x: f64,
    /// 单态 `0x3cb760`。
    pub pos_y: f64,
    /// 单态 `0x3cb760`。
    pub radius: f64,
}

/// `LifeInfo` —— 线上键名 `"LifeInfo"`，判别值 `0x8000_0000_0000_0000 | 27`（= `27`）。
///
/// serde 名字 = `LifeInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `alive` | `bool` | `0x3cbb80`（bool） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LifeInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cbb80`。
    pub alive: bool,
}

/// `LifeQueuedDeath` —— 线上键名 `"LifeQueuedDeath"`，判别值 `0x8000_0000_0000_0000 | 28`（= `28`）。
///
/// serde 名字 = `LifeQueuedDeathEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `tick` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LifeQueuedDeathEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cc060`。
    pub tick: i64,
}

/// `GameNameInfo` —— 线上键名 `"GameNameInfo"`，判别值 `0x8000_0000_0000_0000 | 29`（= `29`）。
///
/// serde 名字 = `GameNameInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `game_name` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameNameInfoEvent {
    /// 单态 `0x3cb250`。
    pub game_name: String,
}

/// `GameStateInfo` —— 线上键名 `"GameStateInfo"`，判别值 `0x8000_0000_0000_0000 | 30`（= `30`）。
///
/// serde 名字 = `GameStateInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `game_state` | `String` | `0x3cc260`（enum GameState → **降级** `String`） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameStateInfoEvent {
    /// enum GameState → **降级** `String` —— 线上逐位相同，源码类型未复原。
    pub game_state: String,
}

/// `GameStartRequest` —— 线上键名 `"GameStartRequest"`，判别值 `0x8000_0000_0000_0000 | 31`（= `31`）。
///
/// serde 名字 = `GameStartRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameStartRequestEvent {}

/// `FunctionFireRequest` —— 线上键名 `"FunctionFireRequest"`，判别值 `0x8000_0000_0000_0000 | 32`（= `32`）。
///
/// serde 名字 = `FunctionFireRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionFireRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_id: i64,
}

/// `FunctionFire` —— 线上键名 `"FunctionFire"`，判别值 `0x8000_0000_0000_0000 | 33`（= `33`）。
///
/// serde 名字 = `FunctionFireEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `soldier_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionFireEvent {
    /// 单态 `0x3cc060`。
    pub soldier_id: i64,
}

/// `FunctionUpdateRequest` —— 线上键名 `"FunctionUpdateRequest"`，判别值 `0x8000_0000_0000_0000 | 34`（= `34`）。
///
/// serde 名字 = `FunctionUpdateRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `i64` | `0x3cc060`（i64） |
/// | `function` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionUpdateRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_id: i64,
    /// 单态 `0x3cb250`。
    pub function: String,
}

/// `FunctionInfo` —— 线上键名 `"FunctionInfo"`，判别值 `0x8000_0000_0000_0000 | 35`（= `35`）。
///
/// serde 名字 = `FunctionInfoEvent`（derive 里 `serialize_struct` 的字面量），**3 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `owner_id` | `i64` | `0x3cc060`（i64） |
/// | `function` | `String` | `0x3cb250`（String） |
/// | `corrected_function` | `Option<String>` | `0x3cb440`（Option<String>） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionInfoEvent {
    /// 单态 `0x3cc060`。
    pub owner_id: i64,
    /// 单态 `0x3cb250`。
    pub function: String,
    /// 单态 `0x3cb440`。
    pub corrected_function: Option<String>,
}

/// `FunctionActive` —— 线上键名 `"FunctionActive"`，判别值 `0x8000_0000_0000_0000 | 36`（= `36`）。
///
/// serde 名字 = `FunctionActiveEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `owner_id` | `i64` | `0x3cc060`（i64） |
/// | `active_tick` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionActiveEvent {
    /// 单态 `0x3cc060`。
    pub owner_id: i64,
    /// 单态 `0x3cc060`。
    pub active_tick: i64,
}

/// `FunctionPoints` —— 线上键名 `"FunctionPoints"`，判别值 `0x8000_0000_0000_0000 | 37`（= `37`）。
///
/// serde 名字 = `FunctionPointsEvent`（derive 里 `serialize_struct` 的字面量），**4 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `owner_id` | `i64` | `0x3cc060`（i64） |
/// | `start_x` | `f64` | `0x3cb760`（f64） |
/// | `start_y` | `f64` | `0x3cb760`（f64） |
/// | `end_x` | `f64` | `0x3cb760`（f64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionPointsEvent {
    /// 单态 `0x3cc060`。
    pub owner_id: i64,
    /// 单态 `0x3cb760`。
    pub start_x: f64,
    /// 单态 `0x3cb760`。
    pub start_y: f64,
    /// 单态 `0x3cb760`。
    pub end_x: f64,
}

/// `FunctionsCalculated` —— 线上键名 `"FunctionsCalculated"`，判别值 `0x8000_0000_0000_0000 | 38`（= `38`）。
///
/// serde 名字 = `FunctionsCalculatedEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionsCalculatedEvent {}

/// `ClearObstacles` —— 线上键名 `"ClearObstacles"`，判别值 `0x8000_0000_0000_0000 | 39`（= `39`）。
///
/// serde 名字 = `ClearObstaclesEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ClearObstaclesEvent {}

/// `AddObstacle` —— 线上键名 `"AddObstacle"`，判别值 `0x8000_0000_0000_0000 | 40`（= `40`）。
///
/// serde 名字 = `AddObstacleEvent`（derive 里 `serialize_struct` 的字面量），**3 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `pos_x` | `f64` | `0x3cb760`（f64） |
/// | `pos_y` | `f64` | `0x3cb760`（f64） |
/// | `radius` | `f64` | `0x3cb760`（f64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AddObstacleEvent {
    /// 单态 `0x3cb760`。
    pub pos_x: f64,
    /// 单态 `0x3cb760`。
    pub pos_y: f64,
    /// 单态 `0x3cb760`。
    pub radius: f64,
}

/// `DestroyObstacle` —— 线上键名 `"DestroyObstacle"`，判别值 `0x8000_0000_0000_0000 | 41`（= `41`）。
///
/// serde 名字 = `DestroyObstacleEvent`（derive 里 `serialize_struct` 的字面量），**3 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `pos_x` | `f64` | `0x3cb760`（f64） |
/// | `pos_y` | `f64` | `0x3cb760`（f64） |
/// | `radius` | `f64` | `0x3cb760`（f64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DestroyObstacleEvent {
    /// 单态 `0x3cb760`。
    pub pos_x: f64,
    /// 单态 `0x3cb760`。
    pub pos_y: f64,
    /// 单态 `0x3cb760`。
    pub radius: f64,
}

/// `QueueDestroyObstacle` —— 线上键名 `"QueueDestroyObstacle"`，判别值 `0x8000_0000_0000_0000 | 42`（= `42`）。
///
/// serde 名字 = `QueueDestroyObstacleEvent`（derive 里 `serialize_struct` 的字面量），**4 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `pos_x` | `f64` | `0x3cb760`（f64） |
/// | `pos_y` | `f64` | `0x3cb760`（f64） |
/// | `radius` | `f64` | `0x3cb760`（f64） |
/// | `tick` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct QueueDestroyObstacleEvent {
    /// 单态 `0x3cb760`。
    pub pos_x: f64,
    /// 单态 `0x3cb760`。
    pub pos_y: f64,
    /// 单态 `0x3cb760`。
    pub radius: f64,
    /// 单态 `0x3cc060`。
    pub tick: i64,
}

/// `TurnInfo` —— 线上键名 `"TurnInfo"`，判别值 `0x8000_0000_0000_0000 | 43`（= `43`）。
///
/// serde 名字 = `TurnInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `i64` | `0x3cc060`（i64） |
/// | `soldier_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnInfoEvent {
    /// 单态 `0x3cc060`。
    pub player_id: i64,
    /// 单态 `0x3cc060`。
    pub soldier_id: i64,
}

/// `EffectInfo` —— 线上键名 `"EffectInfo"`，判别值 `0x8000_0000_0000_0000 | 44`（= `44`）。
///
/// serde 名字 = `EffectInfoEvent`（derive 里 `serialize_struct` 的字面量），**5 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `effect_id` | `i64` | `0x3cc060`（i64） |
/// | `pos_x` | `f64` | `0x3cb760`（f64） |
/// | `pos_y` | `f64` | `0x3cb760`（f64） |
/// | `effect_type` | `String` | `0x3cb330`（enum EffectType → **降级** `String`） |
/// | `start_tick` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EffectInfoEvent {
    /// 单态 `0x3cc060`。
    pub effect_id: i64,
    /// 单态 `0x3cb760`。
    pub pos_x: f64,
    /// 单态 `0x3cb760`。
    pub pos_y: f64,
    /// enum EffectType → **降级** `String` —— 线上逐位相同，源码类型未复原。
    pub effect_type: String,
    /// 单态 `0x3cc060`。
    pub start_tick: i64,
}

/// `AxisModeInfo` —— 线上键名 `"AxisModeInfo"`，判别值 `0x8000_0000_0000_0000 | 45`（= `45`）。
///
/// serde 名字 = `AxisModeInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `axis_mode` | `String` | `0x3cb560`（enum AxisMode → **降级** `String`） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AxisModeInfoEvent {
    /// enum AxisMode → **降级** `String` —— 线上逐位相同，源码类型未复原。
    pub axis_mode: String,
}

/// `FunctionModeInfo` —— 线上键名 `"FunctionModeInfo"`，判别值 `0x8000_0000_0000_0000 | 46`（= `46`）。
///
/// serde 名字 = `FunctionModeInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `function_mode` | `String` | `0x3cb670`（enum FunctionMode → **降级** `String`） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionModeInfoEvent {
    /// enum FunctionMode → **降级** `String` —— 线上逐位相同，源码类型未复原。
    pub function_mode: String,
}

/// `TurnModeInfo` —— 线上键名 `"TurnModeInfo"`，判别值 `0x8000_0000_0000_0000 | 47`（= `47`）。
///
/// serde 名字 = `TurnModeInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `turn_mode` | `String` | `0x3cbf70`（enum TurnMode → **降级** `String`） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnModeInfoEvent {
    /// enum TurnMode → **降级** `String` —— 线上逐位相同，源码类型未复原。
    pub turn_mode: String,
}

/// `TimeModeInfo` —— 线上键名 `"TimeModeInfo"`，判别值 `0x8000_0000_0000_0000 | 48`（= `48`）。
///
/// serde 名字 = `TimeModeInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `time_mode` | `String` | `0x3cbce0`（enum TimeMode → **降级** `String`） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TimeModeInfoEvent {
    /// enum TimeMode → **降级** `String` —— 线上逐位相同，源码类型未复原。
    pub time_mode: String,
}

/// `EndOfTurnInfo` —— 线上键名 `"EndOfTurnInfo"`，判别值 `0x8000_0000_0000_0000 | 49`（= `49`）。
///
/// serde 名字 = `EndOfTurnInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `end_of_turn_tick` | `i64` | `0x3cc060`（i64） |
/// | `time_mode` | `String` | `0x3cbce0`（enum TimeMode → **降级** `String`） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EndOfTurnInfoEvent {
    /// 单态 `0x3cc060`。
    pub end_of_turn_tick: i64,
    /// enum TimeMode → **降级** `String` —— 线上逐位相同，源码类型未复原。
    pub time_mode: String,
}

/// `SkinGraphicsRequest` —— 线上键名 `"SkinGraphicsRequest"`，判别值 `0x8000_0000_0000_0000 | 50`（= `50`）。
///
/// serde 名字 = `SkinGraphicsRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SkinGraphicsRequestEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cb250`。
    pub graphics_str: String,
}

/// `SkinGraphicsInfo` —— 线上键名 `"SkinGraphicsInfo"`，判别值 `0x8000_0000_0000_0000 | 51`（= `51`）。
///
/// serde 名字 = `SkinGraphicsInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SkinGraphicsInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cb250`。
    pub graphics_str: String,
}

/// `FaceGraphicsRequest` —— 线上键名 `"FaceGraphicsRequest"`，判别值 `0x8000_0000_0000_0000 | 52`（= `52`）。
///
/// serde 名字 = `FaceGraphicsRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FaceGraphicsRequestEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cb250`。
    pub graphics_str: String,
}

/// `FaceGraphicsInfo` —— 线上键名 `"FaceGraphicsInfo"`，判别值 `0x8000_0000_0000_0000 | 53`（= `53`）。
///
/// serde 名字 = `FaceGraphicsInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FaceGraphicsInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cb250`。
    pub graphics_str: String,
}

/// `HatGraphicsRequest` —— 线上键名 `"HatGraphicsRequest"`，判别值 `0x8000_0000_0000_0000 | 54`（= `54`）。
///
/// serde 名字 = `HatGraphicsRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HatGraphicsRequestEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cb250`。
    pub graphics_str: String,
}

/// `HatGraphicsInfo` —— 线上键名 `"HatGraphicsInfo"`，判别值 `0x8000_0000_0000_0000 | 55`（= `55`）。
///
/// serde 名字 = `HatGraphicsInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HatGraphicsInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cb250`。
    pub graphics_str: String,
}

/// `EntityEffectInfo` —— 线上键名 `"EntityEffectInfo"`，判别值 `0x8000_0000_0000_0000 | 56`（= `56`）。
///
/// serde 名字 = `EntityEffectInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `effect_type` | `String` | `0x3cb330`（enum EffectType → **降级** `String`） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EntityEffectInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// enum EffectType → **降级** `String` —— 线上逐位相同，源码类型未复原。
    pub effect_type: String,
}

/// `TurnLimitInfo` —— 线上键名 `"TurnLimitInfo"`，判别值 `0x8000_0000_0000_0000 | 57`（= `57`）。
///
/// serde 名字 = `TurnLimitInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `turn_limit` | `Option<i64>` | `0x3cc4b0`（Option<i64>） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnLimitInfoEvent {
    /// 单态 `0x3cc4b0`。
    pub turn_limit: Option<i64>,
}

/// `TurnCountInfo` —— 线上键名 `"TurnCountInfo"`，判别值 `0x8000_0000_0000_0000 | 58`（= `58`）。
///
/// serde 名字 = `TurnCountInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `turn_count` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnCountInfoEvent {
    /// 单态 `0x3cc060`。
    pub turn_count: i64,
}

/// `NameRequest` —— 线上键名 `"NameRequest"`，判别值 `0x8000_0000_0000_0000 | 59`（= `59`）。
///
/// serde 名字 = `NameRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `name` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NameRequestEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cb250`。
    pub name: String,
}

/// `NameInfo` —— 线上键名 `"NameInfo"`，判别值 `0x8000_0000_0000_0000 | 60`（= `60`）。
///
/// serde 名字 = `NameInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `name` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NameInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cb250`。
    pub name: String,
}

/// `ColorInfo` —— 线上键名 `"ColorInfo"`，判别值 `0x8000_0000_0000_0000 | 61`（= `61`）。
///
/// serde 名字 = `ColorInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `color` | `GraphwarColor` | `0x3cb9e0`（GraphwarColor） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ColorInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cb9e0`。
    pub color: GraphwarColor,
}

/// `GameInfo` —— 线上键名 `"GameInfo"`，判别值 `0x8000_0000_0000_0000 | 62`（= `62`）。
///
/// serde 名字 = `GameInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `game_info` | `GameInfoPayload` | `0x3cbdb0`（GameInfoPayload） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameInfoEvent {
    /// 单态 `0x3cbdb0`。
    pub game_info: GameInfoPayload,
}

/// `GameHeartbeat` —— 线上键名 `"GameHeartbeat"`，判别值 `0x8000_0000_0000_0000 | 63`（= `63`）。
///
/// serde 名字 = `GameHeartbeatEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameHeartbeatEvent {}

/// `GameRemoved` —— 线上键名 `"GameRemoved"`，判别值 `0x8000_0000_0000_0000 | 64`（= `64`）。
///
/// serde 名字 = `GameRemovedEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `game_address` | `String` | `0x3cbab0`（socket 地址 → **降级** `String`） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameRemovedEvent {
    /// socket 地址 → **降级** `String` —— 线上逐位相同，源码类型未复原。
    pub game_address: String,
}

/// `VersionInfo` —— 线上键名 `"VersionInfo"`，判别值 `0x8000_0000_0000_0000 | 65`（= `65`）。
///
/// serde 名字 = `VersionInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `version` | `String` | `0x3cb250`（String） |
/// | `system` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct VersionInfoEvent {
    /// 单态 `0x3cb250`。
    pub version: String,
    /// 单态 `0x3cb250`。
    pub system: String,
}

/// `RankRequest` —— 线上键名 `"RankRequest"`，判别值 `0x8000_0000_0000_0000 | 66`（= `66`）。
///
/// serde 名字 = `RankRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `rank` | `Option<i64>` | `0x3cc4b0`（Option<i64>） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RankRequestEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cc4b0`。
    pub rank: Option<i64>,
}

/// `RankInfo` —— 线上键名 `"RankInfo"`，判别值 `0x8000_0000_0000_0000 | 67`（= `67`）。
///
/// serde 名字 = `RankInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `rank` | `Option<i64>` | `0x3cc4b0`（Option<i64>） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RankInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cc4b0`。
    pub rank: Option<i64>,
}

/// `LockRequest` —— 线上键名 `"LockRequest"`，判别值 `0x8000_0000_0000_0000 | 68`（= `68`）。
///
/// serde 名字 = `LockRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `lock` | `bool` | `0x3cbb80`（bool） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LockRequestEvent {
    /// 单态 `0x3cbb80`。
    pub lock: bool,
}

/// `LockInfo` —— 线上键名 `"LockInfo"`，判别值 `0x8000_0000_0000_0000 | 69`（= `69`）。
///
/// serde 名字 = `LockInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `lock` | `bool` | `0x3cbb80`（bool） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LockInfoEvent {
    /// 单态 `0x3cbb80`。
    pub lock: bool,
}

/// `ChatMessageRequest` —— 线上键名 `"ChatMessageRequest"`，判别值 `0x8000_0000_0000_0000 | 70`（= `70`）。
///
/// serde 名字 = `ChatMessageRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `message` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ChatMessageRequestEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cb250`。
    pub message: String,
}

/// `ChatMessage` —— 线上键名 `"ChatMessage"`，判别值 `0x8000_0000_0000_0000 | 71`（= `71`）。
///
/// serde 名字 = `ChatMessageEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `i64` | `0x3cc060`（i64） |
/// | `message` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ChatMessageEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: i64,
    /// 单态 `0x3cb250`。
    pub message: String,
}

/// `BanConnectionRequest` —— 线上键名 `"BanConnectionRequest"`，判别值 `0x8000_0000_0000_0000 | 72`（= `72`）。
///
/// serde 名字 = `BanConnectionRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_connection_id` | `i64` | `0x3cc060`（i64） |
/// | `leader_connection_id` | `i64` | `0x3cc060`（i64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BanConnectionRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_connection_id: i64,
    /// 单态 `0x3cc060`。
    pub leader_connection_id: i64,
}

/// `ClearBansRequest` —— 线上键名 `"ClearBansRequest"`，判别值 `0x8000_0000_0000_0000 | 73`（= `73`）。
///
/// serde 名字 = `ClearBansRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ClearBansRequestEvent {}

// ---------------------------------------------------------------------------
// 5. 主枚举 `GraphwarEvent`：74 个 newtype 变体
// ---------------------------------------------------------------------------

/// 主枚举：**74 个 newtype 变体**，每个包一个 `*Event` 载荷结构体。
///
/// ## 判别值为什么写成显式值（`= 0x8000_0000_0000_0000 | i`）
///
/// derive `Serialize`（`0x4695ac`）在 `0x4695b4` 读首 8 字节、`0x4695c0`
/// `eor x11,x10,#0x8000_0000_0000_0000`、`0x4695d0 csel …,mi`（高位置位才取 `tag ^ 基`）
/// ⇒ 内存里的判别值是 **`TAG_BASE | 变体序号`**，不是 `0..=73`。
/// `make_new_connection_request_event`（`0x46941c`）也从 `.rodata 0x196c60` 直接拷
/// `{0x8000_0000_0000_0004, 3}`。一个**没有显式判别值**的 derive 枚举给不出这个值
/// （§7 单测 `plain_enum_discriminant_is_small_not_tag_base` 现场验证）。
///
/// 具体拼法（`#[repr(u64)] + 显式判别值` vs 宏生成）在机器码上**不可区分**，
/// 这里取可读的那一种。**表达方式=推断，取值=观测。**
///
/// ⚠️ **新增变体必须同时改 `TAG_INVALID` 的语义**：哨兵 = `TAG_BASE | 变体数`，
/// 两者是同一个数（`0x469c54` 用 `mov x21,#0x4a` 一次性算出）。
/// 主枚举：**74 个 newtype 变体**，每个包一个 `*Event` 载荷结构体。
#[repr(u64)]
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub enum GraphwarEvent {
    /// `0`
    Tick(TickEvent) = 0x8000_0000_0000_0000,
    /// `1`
    TickRequest(TickRequestEvent) = 0x8000_0000_0000_0001,
    /// `2`
    TickReply(TickReplyEvent) = 0x8000_0000_0000_0002,
    /// `3`
    Subscribe(SubscribeEvent) = 0x8000_0000_0000_0003,
    /// `4`
    NewConnectionRequest(NewConnectionRequestEvent) = 0x8000_0000_0000_0004,
    /// `5`
    NewConnection(NewConnectionEvent) = 0x8000_0000_0000_0005,
    /// `6`
    ConnectionRemoved(ConnectionRemovedEvent) = 0x8000_0000_0000_0006,
    /// `7`
    ConnectedToServer(ConnectedToServerEvent) = 0x8000_0000_0000_0007,
    /// `8`
    NewPlayerRequest(NewPlayerRequestEvent) = 0x8000_0000_0000_0008,
    /// `9`
    NewBotRequest(NewBotRequestEvent) = 0x8000_0000_0000_0009,
    /// `10`
    BotAdded(BotAddedEvent) = 0x8000_0000_0000_000a,
    /// `11`
    ChangeTeamRequest(ChangeTeamRequestEvent) = 0x8000_0000_0000_000b,
    /// `12`
    RemovePlayerRequest(RemovePlayerRequestEvent) = 0x8000_0000_0000_000c,
    /// `13`
    PlayerInfo(PlayerInfoEvent) = 0x8000_0000_0000_000d,
    /// `14`
    EntityRemoved(EntityRemovedEvent) = 0x8000_0000_0000_000e,
    /// `15`
    SoldierInfo(SoldierInfoEvent) = 0x8000_0000_0000_000f,
    /// `16`
    AddSoldierRequest(AddSoldierRequestEvent) = 0x8000_0000_0000_0010,
    /// `17`
    RemoveSoldierRequest(RemoveSoldierRequestEvent) = 0x8000_0000_0000_0011,
    /// `18`
    AxisModeChangeRequest(AxisModeChangeRequestEvent) = 0x8000_0000_0000_0012,
    /// `19`
    FunctionModeChangeRequest(FunctionModeChangeRequestEvent) = 0x8000_0000_0000_0013,
    /// `20`
    TurnModeChangeRequest(TurnModeChangeRequestEvent) = 0x8000_0000_0000_0014,
    /// `21`
    TimeModeChangeRequest(TimeModeChangeRequestEvent) = 0x8000_0000_0000_0015,
    /// `22`
    GameNameRequest(GameNameRequestEvent) = 0x8000_0000_0000_0016,
    /// `23`
    TargetInfo(TargetInfoEvent) = 0x8000_0000_0000_0017,
    /// `24`
    TeamInfo(TeamInfoEvent) = 0x8000_0000_0000_0018,
    /// `25`
    RemoveTeam(RemoveTeamEvent) = 0x8000_0000_0000_0019,
    /// `26`
    PosInfo(PosInfoEvent) = 0x8000_0000_0000_001a,
    /// `27`
    LifeInfo(LifeInfoEvent) = 0x8000_0000_0000_001b,
    /// `28`
    LifeQueuedDeath(LifeQueuedDeathEvent) = 0x8000_0000_0000_001c,
    /// `29`
    GameNameInfo(GameNameInfoEvent) = 0x8000_0000_0000_001d,
    /// `30`
    GameStateInfo(GameStateInfoEvent) = 0x8000_0000_0000_001e,
    /// `31`
    GameStartRequest(GameStartRequestEvent) = 0x8000_0000_0000_001f,
    /// `32`
    FunctionFireRequest(FunctionFireRequestEvent) = 0x8000_0000_0000_0020,
    /// `33`
    FunctionFire(FunctionFireEvent) = 0x8000_0000_0000_0021,
    /// `34`
    FunctionUpdateRequest(FunctionUpdateRequestEvent) = 0x8000_0000_0000_0022,
    /// `35`
    FunctionInfo(FunctionInfoEvent) = 0x8000_0000_0000_0023,
    /// `36`
    FunctionActive(FunctionActiveEvent) = 0x8000_0000_0000_0024,
    /// `37`
    FunctionPoints(FunctionPointsEvent) = 0x8000_0000_0000_0025,
    /// `38`
    FunctionsCalculated(FunctionsCalculatedEvent) = 0x8000_0000_0000_0026,
    /// `39`
    ClearObstacles(ClearObstaclesEvent) = 0x8000_0000_0000_0027,
    /// `40`
    AddObstacle(AddObstacleEvent) = 0x8000_0000_0000_0028,
    /// `41`
    DestroyObstacle(DestroyObstacleEvent) = 0x8000_0000_0000_0029,
    /// `42`
    QueueDestroyObstacle(QueueDestroyObstacleEvent) = 0x8000_0000_0000_002a,
    /// `43`
    TurnInfo(TurnInfoEvent) = 0x8000_0000_0000_002b,
    /// `44`
    EffectInfo(EffectInfoEvent) = 0x8000_0000_0000_002c,
    /// `45`
    AxisModeInfo(AxisModeInfoEvent) = 0x8000_0000_0000_002d,
    /// `46`
    FunctionModeInfo(FunctionModeInfoEvent) = 0x8000_0000_0000_002e,
    /// `47`
    TurnModeInfo(TurnModeInfoEvent) = 0x8000_0000_0000_002f,
    /// `48`
    TimeModeInfo(TimeModeInfoEvent) = 0x8000_0000_0000_0030,
    /// `49`
    EndOfTurnInfo(EndOfTurnInfoEvent) = 0x8000_0000_0000_0031,
    /// `50`
    SkinGraphicsRequest(SkinGraphicsRequestEvent) = 0x8000_0000_0000_0032,
    /// `51`
    SkinGraphicsInfo(SkinGraphicsInfoEvent) = 0x8000_0000_0000_0033,
    /// `52`
    FaceGraphicsRequest(FaceGraphicsRequestEvent) = 0x8000_0000_0000_0034,
    /// `53`
    FaceGraphicsInfo(FaceGraphicsInfoEvent) = 0x8000_0000_0000_0035,
    /// `54`
    HatGraphicsRequest(HatGraphicsRequestEvent) = 0x8000_0000_0000_0036,
    /// `55`
    HatGraphicsInfo(HatGraphicsInfoEvent) = 0x8000_0000_0000_0037,
    /// `56`
    EntityEffectInfo(EntityEffectInfoEvent) = 0x8000_0000_0000_0038,
    /// `57`
    TurnLimitInfo(TurnLimitInfoEvent) = 0x8000_0000_0000_0039,
    /// `58`
    TurnCountInfo(TurnCountInfoEvent) = 0x8000_0000_0000_003a,
    /// `59`
    NameRequest(NameRequestEvent) = 0x8000_0000_0000_003b,
    /// `60`
    NameInfo(NameInfoEvent) = 0x8000_0000_0000_003c,
    /// `61`
    ColorInfo(ColorInfoEvent) = 0x8000_0000_0000_003d,
    /// `62`
    GameInfo(GameInfoEvent) = 0x8000_0000_0000_003e,
    /// `63`
    GameHeartbeat(GameHeartbeatEvent) = 0x8000_0000_0000_003f,
    /// `64`
    GameRemoved(GameRemovedEvent) = 0x8000_0000_0000_0040,
    /// `65`
    VersionInfo(VersionInfoEvent) = 0x8000_0000_0000_0041,
    /// `66`
    RankRequest(RankRequestEvent) = 0x8000_0000_0000_0042,
    /// `67`
    RankInfo(RankInfoEvent) = 0x8000_0000_0000_0043,
    /// `68`
    LockRequest(LockRequestEvent) = 0x8000_0000_0000_0044,
    /// `69`
    LockInfo(LockInfoEvent) = 0x8000_0000_0000_0045,
    /// `70`
    ChatMessageRequest(ChatMessageRequestEvent) = 0x8000_0000_0000_0046,
    /// `71`
    ChatMessage(ChatMessageEvent) = 0x8000_0000_0000_0047,
    /// `72`
    BanConnectionRequest(BanConnectionRequestEvent) = 0x8000_0000_0000_0048,
    /// `73`
    ClearBansRequest(ClearBansRequestEvent) = 0x8000_0000_0000_0049,
}
// ---------------------------------------------------------------------------
// 6. 三个手写方法（原版只有这三个是手写的；derive 的两个 impl 见上面的 `#[derive]`）
// ---------------------------------------------------------------------------

impl GraphwarEvent {
    /// 原版 `GraphwarEvent::serialize`（arm64 **`0x46947c`**，**304 B**）—— 函数体已复原。
    ///
    /// ## 证据（56 条指令全读，**观测**；结论 **逐位** 见 `docs/06-verification.md` (6-173.4)）
    ///
    /// ```text
    /// 0x46948c  mov x19,x0 ; mov x20,x8        ; x19 = &self, x20 = sret
    /// 0x469494  bl __rust_no_alloc_shim_is_unstable_v2
    /// 0x469498  mov w0,#0x80 ; mov w1,#0x1 ; bl __rust_alloc   ; ← Vec::with_capacity(128)
    /// 0x4694a4  cbz x0, 0x46956c                                 ; alloc 失败 → handle_error(1,0x80)
    /// 0x4694b0  stp x8(=128), x0(ptr), [sp] ; str xzr,[sp,#0x10] ; 栈上 Vec = (cap,ptr,len=0)
    /// 0x4694bc  sub x1,x29,#0x8 ; mov x0,x19
    /// 0x4694c4  bl 0x4695ac      ; = <GraphwarEvent as Serialize>::serialize（x1 = &mut Serializer）
    /// 0x4694c8  cbz x0, 0x4694e8 ; x0 == 0 = Ok
    ///   ── Err 臂（0x4694f8..0x46953c）：先把 serde_json::Error 的 40 字节 ErrorImpl 拆掉
    ///      （`cmp x8,#1` ⇒ ErrorCode::Io(io::Error) 走 `drop_in_place<std::io::error::Error>`；
    ///       否则 `dealloc(ptr,len,1)` 释放 ErrorCode::Message 的 Box<str>），
    ///      再 `dealloc(vec_ptr, 128, 1)` 释放缓冲，sret 首字写 niche 值，返回
    ///   ── Ok 臂（0x469550..0x469568）：把栈上 Vec 三字拷进 sret
    /// ```
    ///
    /// ⇒ 体就是 **`serde_json::to_vec(self)` 一句话**。判据是**库源码行号**，不是"形态像"：
    /// * `0x80` = `serde_json-1.0.154/src/ser.rs:2213` `to_vec` 体内的
    ///   `let mut writer = Vec::with_capacity(128);`；
    /// * Err 臂 drop 的 40 字节堆对象 = `serde_json-1.0.154/src/error.rs:230-241` 的
    ///   `ErrorImpl { code: ErrorCode, line, column }`，两个变体的析构形态逐项吻合；
    /// * 签名 `Result<Vec<u8>, serde_json::Error>`：sret 只 24 字节（`Vec` 本身就 24），
    ///   错误是 8 字节 `Box<ErrorImpl>` ⇒ 靠 `Vec` 的指针 niche 压成 24 字节。
    ///   调用者 `GraphwarStreamBuffer::write_event`（`0x45c818`）在 `0x45c844` 正是拿
    ///   首字与 niche 值 `cmp` 判 Err（本轮 arm64 全 `.text` 扫 `bl` 得**唯一**调用点）。
    ///
    /// ⚠️ **niche 具体取值不是源码常量**：原版踩在 `0x8000_000000000000`，本机同一份源码
    /// 编出来是 `0xffff_ffff_ffff_ffff`（§6 对照 `niche_sentinel_is_compiler_dependent`）
    /// ⇒ 谁要拿"原版写了哨兵"当结论就错了。
    pub fn serialize(&self) -> Result<Vec<u8>, serde_json::Error> {
        serde_json::to_vec(self)
    }

    /// 原版 `GraphwarEvent::deserialize`（arm64 **`0x4691a4`**，**540 B**）—— 函数体已复原。
    ///
    /// ## 证据（逐指令全读，**观测**；逐位见 `docs/06-verification.md` (6-173.4)）
    ///
    /// `from_utf8(bytes)` →（Ok）→ `serde_json::from_str::<GraphwarEvent>(s)`；
    /// 两条失败臂都是「`Utc::now()` + `format!(…)` + `print!`（**stdout**）」然后返回错误：
    ///
    /// ```text
    /// 0x4691dc / 0x469298   bl chrono::offset::utc::Utc::now
    /// 0x469204 / 0x4692c0   bl alloc::fmt::format::format_inner   ; 内层 format!
    /// 0x46922c / 0x4692fc   bl std::io::stdio::_print            ; 外层 print!（stdout）
    /// 0x469244 / 0x469318   返回值首字写 0x8000_0000_0000_004a（payload 区不写）
    /// ```
    ///
    /// 内层 `{}` 打的是**输入**（不是错误原因）：UTF-8 臂实参是 `&[u8]` + `Debug::fmt`
    /// （`{:?}`），JSON 臂实参是 `&str` + `Display::fmt`（`{}`）。见 §2 的段注。
    ///
    /// ⚠️ **返回类型的写法是推断**：两条臂只写判别值、不写 payload ⇒ 错误载荷是 ZST，
    /// `Result<GraphwarEvent, ()>` 与 `Option<GraphwarEvent>` 在机器码上完全不可区分
    /// （都是 72 B + niche `0x…004a`）。本文件取前者。
    pub fn deserialize(bytes: &[u8]) -> Result<GraphwarEvent, ()> {
        match std::str::from_utf8(bytes) {
            Err(_) => {
                // 0x469220 → .rodata 0x17c634（`:1154`）；内层 `{:?}` 打在入参 byte slice 上
                print!(
                    "[{}] src/graphwar_event.rs:1154 - {}",
                    chrono::Utc::now(),
                    format!("Failed to deserialize {:?}", bytes)
                );
                Err(())
            }
            Ok(s) => match serde_json::from_str::<GraphwarEvent>(s) {
                Err(_) => {
                    // 0x4692f0 → .rodata 0x18cc2c（`:1149`）；内层 `{}` 打在入参 &str 上
                    print!(
                        "[{}] src/graphwar_event.rs:1149 - {}",
                        chrono::Utc::now(),
                        format!("Failed to deserialize {}", s)
                    );
                    Err(())
                }
                Ok(event) => Ok(event),
            },
        }
    }

    /// 原版 `GraphwarEvent::make_new_connection_request_event`（arm64 **`0x4693c0`**，**188 B**）。
    ///
    /// ## 证据（47 条指令全读，**观测**）
    ///
    /// ```text
    /// 0x4693cc  mov x19,x8                     ; x8 = 返回值的 sret 指针（**无入参**：x0–x7 一个都没读）
    /// 0x4693d0  bl __rust_no_alloc_shim_is_unstable_v2
    /// 0x4693d4  mov w0,#0x3 / mov w1,#0x1 / bl __rust_alloc       ; String::from("2.0") 的 3 字节堆
    /// 0x4693e4  mov w8,#0x30                   ; '0'
    /// 0x4693e8  mov w9,#0x2e32                 ; 小端 = '2','.'
    /// 0x4693f0  strb w8,[x0,#0x2]
    /// 0x4693f4  strh w9,[x0]                   ; → 堆串 "2.0"
    /// 0x4693fc  mov w0,#0x2 / mov w1,#0x1 / bl __rust_alloc       ; String::from("60") 的 2 字节堆
    /// 0x469410  mov w9,#0x3036                 ; '6','0'
    /// 0x46941c  adrp x8,0x196000 ; 0x46942c ldr q0,[x8,#0xc60]     ; 常量 { TAG_NEW_CONNECTION_REQUEST, 3 }
    /// 0x469434  str q0,[x19]                   ; +0x00 tag word, +0x08 = 3
    /// 0x469414  str x20,[x19,#0x10]            ; +0x10 = "2.0" 堆指针
    /// 0x469428  stur q0,[x19,#0x18]            ; 常量 { 3, 2 }  ← adrp 0x199000 +0x90
    /// 0x469430  stp x0,x9,[x19,#0x28]          ; +0x28 = "60" 堆指针, +0x30 = 2
    /// 0x469440  ret
    /// ```
    ///
    /// ⇒ **无入参**，返回 `GraphwarEvent::NewConnectionRequest(NewConnectionRequestEvent{major:"2.0",
    /// minor:"60"})`（整枚举、72 字节 sret、判别值 `TAG_NEW_CONNECTION_REQUEST`）。
    /// 两个 `String` 各自按**精确长度**分配（`alloc(3,1)` / `alloc(2,1)`，无余量）
    /// ⇒ 源码是 `"2.0".to_string()` / `String::from("2.0")`，不是 `String::with_capacity(16)`。
    ///
    /// 唯一调用者：`GraphwarClientConnectionHandler::tick`（`0x48b4f4`，arm64 全 `.text` 扫 `bl`）。
    pub fn make_new_connection_request_event() -> GraphwarEvent {
        GraphwarEvent::NewConnectionRequest(NewConnectionRequestEvent {
            major_version: NEW_CONNECTION_REQUEST_MAJOR.to_string(),
            minor_version: NEW_CONNECTION_REQUEST_MINOR.to_string(),
        })
    }
}

/// `0x4693e4`/`0x4693e8`/`0x4693f4` 的三条立即数拼出来的第一个版本串（3 字节）。**观测**。
pub const NEW_CONNECTION_REQUEST_MAJOR: &str = "2.0";

/// `0x469410` `mov w9,#0x3036` 拼出来的第二个版本串（2 字节）。**观测**。
pub const NEW_CONNECTION_REQUEST_MINOR: &str = "60";

// ---------------------------------------------------------------------------
// 7. 单测（回归保护，不是复原证据 —— `AGENTS.md` §0.2）
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tag_words_and_layout_are_the_immediates_from_0x4693c0_and_0x4691a4() {
        // 0x46941c/0x46942c 的常量首字
        assert_eq!(TAG_NEW_CONNECTION_REQUEST, 0x8000_0000_0000_0004);
        assert_eq!(TAG_NEW_CONNECTION_REQUEST & 0xffff_ffff, 4); // = Event::NewConnectionRequest
        // 0x469244 / 0x469318 的哨兵
        assert_eq!(TAG_INVALID, 0x8000_0000_0000_004a);
        assert_eq!(TAG_INVALID & 0xffff_ffff, 74); // = 变体数 ⇒ 落在 0..=73 之外
        assert_eq!(TAG_BASE, 0x8000_0000_0000_0000);
        // 0x469334..0x469350 逐字拷 0x48 字节
        assert_eq!(EVENT_BYTES, 72);
        // ⚠️ **本文件重建出来的 `GraphwarEvent` 比原版宽**（`size_of` 远大于 72），
        // 原因是 10 个字段降级成 `String`（`GameInfoPayload` 里 6 个 24 字节的串
        // 在原版是 1 字节枚举/32 字节 socket 地址）。**这条差异是数据模型缺口，
        // 不是行为差异**：线上 JSON 逐字节相同（§173.4 的 1717 帧对拍全过）。
        assert!(
            core::mem::size_of::<GraphwarEvent>() > EVENT_BYTES,
            "降级字段会让枚举变宽；如果哪天 ≤ 72，说明真类型已经复原，这条断言该改成 = 72"
        );
        assert_eq!(core::mem::size_of::<GraphwarEvent>() % 8, 0);
        // 0x469498 mov w0,#0x80
        assert_eq!(SERIALIZE_VEC_CAPACITY, 128);
    }

    #[test]
    fn enum_has_74_variants_and_discriminants_are_tag_base_or_index() {
        // 变体数 = 74：`0x469c54` 里 `mov x21,#0x4a` + `movk #0x8000,lsl#48` ⇒ 哨兵 = TAG_BASE|74
        assert_eq!(TAG_INVALID, TAG_BASE | 74);
        // 每个变体的判别值必须 = TAG_BASE | 该变体在 `WIRE_SPEC` 里的 tag。
        // 真值来源：`0x4695ac` 的 74 格跳表 + `0x3d38f0` 的 `mov $N,%ebx`（`docs/114` §3）。
        let want = [
            (GraphwarEvent::make_new_connection_request_event(), 4u64),
            (GraphwarEvent::Tick(TickEvent { current_tick: 1 }), 0u64),
            (GraphwarEvent::TickReply(TickReplyEvent { current_tick: 1 }), 2u64),
            (GraphwarEvent::GameInfo(GameInfoEvent { game_info: sample_game_info() }), 62u64),
            (GraphwarEvent::ClearBansRequest(ClearBansRequestEvent {}), 73u64),
        ];
        for (ev, tag) in want {
            assert_eq!(event_tag(&ev), TAG_BASE | tag, "变体 {tag} 的判别值不对");
        }
    }

    #[test]
    fn make_new_connection_request_event_fills_the_two_heap_strings_from_immediates() {
        let e = GraphwarEvent::make_new_connection_request_event();
        let GraphwarEvent::NewConnectionRequest(p) = e else {
            panic!("变体必须 NEWConnectionRequest");
        };
        // 0x4693e8 mov w9,#0x2e32 = '2','.'  + 0x4693e4 mov w8,#0x30 = '0'
        assert_eq!(p.major_version, "2.0");
        assert_eq!(p.minor_version, "60");
        // cap/len 是两个串各自分配时的字节数（0x4693d4 alloc(3) / 0x4693fc alloc(2)）
        assert_eq!(p.major_version.len(), 3);
        assert_eq!(p.minor_version.len(), 2);
        assert_eq!(p.major_version.capacity(), 3); // 精确分配，无余量
        assert_eq!(p.minor_version.capacity(), 2);
    }

    #[test]
    fn deserialize_failure_lines_are_1149_for_json_and_1154_for_utf8() {
        // 0x4692f0 → .rodata 0x18cc2c（:1149）；0x469220 → .rodata 0x17c634（:1154）
        assert_eq!(DeserializeFailure::InvalidJson.source_line(), 1149);
        assert_eq!(DeserializeFailure::InvalidUtf8.source_line(), 1154);
        assert!(DeserializeFailure::InvalidJson.message().contains("graphwar_event.rs:1149"));
        assert!(DeserializeFailure::InvalidUtf8.message().contains("graphwar_event.rs:1154"));
        // 两条臂共用的内层串：`.rodata 0x180e61` 的长度前缀 `0x16` = 22，
        // 正好是 `{}` **之前**那截 "Failed to deserialize "（22 字符），`{}` 另占 2 字节
        assert_eq!(MSG_DESERIALIZE_INNER, "Failed to deserialize {}");
        assert_eq!(MSG_DESERIALIZE_INNER.len(), 24);
        assert_eq!(MSG_DESERIALIZE_INNER.strip_suffix("{}").unwrap().len(), 22);
    }

    /// 造一份"只为主枚举能被构造"的 `GameInfo` 载荷。
    fn sample_game_info() -> GameInfoPayload {
        GameInfoPayload {
            room_name: "Graphwar Game".into(),
            game_state: "Setup".into(),
            current_player_count: 0,
            address: "69.164.213.144:35981".into(),
            axis_mode: "EveryUnit".into(),
            function_mode: "NormalFunction".into(),
            turn_mode: "SequentialTurns".into(),
            time_mode: "Timer1m".into(),
            locked: false,
        }
    }

    /// 读一个 `GraphwarEvent` 的判别值首字（`#[repr(u64)]` 下的第一个 8 字节）。
    fn event_tag(ev: &GraphwarEvent) -> u64 {
        // SAFETY：`GraphwarEvent` 是 `#[repr(u64)]` 枚举，首字段就是判别值（`EVENT_BYTES` = 72
        // 与 `deserialize` 成功路径逐字拷 0x48 字节一致）；这里只读首 8 字节。
        unsafe { core::ptr::read(ev as *const GraphwarEvent as *const u64) }
    }

    /// **对照（判据 A4）**：一个**没有显式判别值**的 derive 枚举编译出来是 `0..=73`，
    /// 不是 `TAG_BASE | i` ⇒ 原版那个高位基**只能来自源码**。
    #[test]
    fn plain_enum_discriminant_is_small_not_tag_base() {
        #[derive(Debug, Clone, Copy, PartialEq, Eq)]
        enum Plain {
            A,
            B,
            C,
        }
        // 普通枚举的判别值就是 0/1/2（本机编译器现场验证），且宽度是 1 字节
        assert_eq!(core::mem::size_of::<Plain>(), 1);
        assert_eq!(Plain::A as u64, 0);
        assert_eq!(Plain::C as u64, 2);
        // 而原版变体的判别值高位是 `TAG_BASE`
        assert_eq!(TAG_BASE & 0x8000_0000_0000_0000, 0x8000_0000_0000_0000);
        assert!(TAG_BASE > (Plain::C as u64));
    }
}
