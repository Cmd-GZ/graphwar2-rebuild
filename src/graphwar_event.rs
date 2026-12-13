//! 原版 `src/graphwar_event.rs` 的 74 个事件载荷、主枚举与 3 个固有方法。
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
//! ## 类型与方法的证据
//!
//! * `make_new_connection_request_event` 对应 `0x4693c0`，共 47 条指令。
//! * `deserialize` / `serialize` 复用 serde 的外部标签枚举。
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
//! * 〔观测〕`tools/event_layout_oracle.py` 在 Linux 原版上探测每个事件的
//!   整数边界、可选字段、枚举值、地址格式及载荷内偏移。类型复用原版所属模块。
//!
//! 实时客户端、服务端与回放注入共用此类型。下文地址默认是 Android 2.0.60 arm64
//! ELF vaddr。Linux 端另以 `0x5041b0` 解码、`0x504500` 编码，同一输入逐字节比较。
//! 真实抓包是发送端字节。接收端浮点读取使用 serde_json 默认路径。
//! 1,717 帧里 24 帧由 Linux 读写后变化，见 `tools/event_codec_oracle.py`。
//! `float_roundtrip` 会改变 `FunctionPoints.end_x` 与裁剪后的最后一个点。

use serde::{Deserialize, Serialize};

// ---------------------------------------------------------------------------
// 1. `GraphwarEvent` 的判别值 / 机器布局（全部来自指令立即数与 `.rodata` 常量）
// ---------------------------------------------------------------------------

/// 原版把 73 个较小的变体放入 `GameInfo.room_name` 的容量空值区间。
/// 首字高位为 1 时，低位是对应事件的逻辑编号。高位为 0 时整个事件是
/// `GameInfo`，首字是真实字符串容量。Linux `0x5041b0` 的逐变体输出见
/// `fixtures/event_layout_truth.jsonl`。源码是否显式标注布局仍属推断。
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
/// 〔观测〕Linux `0x3d890e` 调用反序列化后原样复制结果，解码失败的
/// `0x…004a` 直接交给客户端作为 STREAM_READ_NONE。原版调用链见
/// `tools/client_connection_oracle.py` 的 invalid 用例。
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
//   0x180e61 前缀长度 22，后随占位符和句点。Linux 0x5041b0 与 Android
//   0x4691a4 的 stdout 都以点号和换行结尾，见 tools/event_layout_oracle.py。

/// 两条失败臂共用的内层格式串（`0x4691f0` / `0x4692ac` 都取 `0x180e61`，长度前缀 `0x16` = 22）。**观测**。
pub const MSG_DESERIALIZE_INNER: &str = "Failed to deserialize {}.";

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

// 嵌套结构复用原类型，保留先前的导入名。GameInfo 的 serde 符号在
// graphwar_game_info 模块，GraphwarColor 的三个字节与颜色管理器共用。
pub use crate::graphwar_color_manager::GraphwarColor;
use crate::graphwar_effect_manager::EffectType;
use crate::graphwar_game_info::GameInfo;
pub use crate::graphwar_game_info::{GameInfo as GameInfoPayload, GAME_INFO_FIELD_COUNT};
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_team_manager::GraphwarTeam;
use crate::graphwar_turn_manager::TurnMode;
use crate::turnstate::GameState;
use std::net::SocketAddr;
// ---------------------------------------------------------------------------
// 4. 74 个 `*Event` 载荷结构体（名字 = derive 里 `serialize_struct` 的字面量）
// ---------------------------------------------------------------------------
//
// 全量来自 **`serialize_field` / `serialize_struct` 的 `.rodata` 字面量**
// （`tools/wire_fields.py --json`，x86-64 侧 74/74 出全；arm64 侧 `0x4695ac` 逐臂复核），
// 键序由单态调用顺序给出。`0x3cc060` 与 `0x3cc4b0` 的数值部分在所有
// 相关事件中均接受 0..=u32::MAX，拒绝负整数、越界整数与浮点字面量。
// 下列编号是逻辑事件号。`GameInfo` 的编号 62 不占用单独的标记字节。

/// `Tick` —— 线上键名 `"Tick"`，逻辑编号 `0`。
///
/// serde 名字 = `TickEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `current_tick` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TickEvent {
    /// 单态 `0x3cc060`。
    pub current_tick: u32,
}

/// `TickRequest` —— 线上键名 `"TickRequest"`，逻辑编号 `1`。
///
/// serde 名字 = `TickRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TickRequestEvent {}

/// `TickReply` —— 线上键名 `"TickReply"`，逻辑编号 `2`。
///
/// serde 名字 = `TickReplyEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `current_tick` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TickReplyEvent {
    /// 单态 `0x3cc060`。
    pub current_tick: u32,
}

/// `Subscribe` —— 线上键名 `"Subscribe"`，逻辑编号 `3`。
///
/// serde 名字 = `SubscribeEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `subscriber_id` | `u32` | `0x3cc060`（u32） |
/// | `subscribed_event_type` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SubscribeEvent {
    /// 单态 `0x3cc060`。
    pub subscriber_id: u32,
    /// 单态 `0x3cb250`。
    pub subscribed_event_type: String,
}

/// `NewConnectionRequest` —— 线上键名 `"NewConnectionRequest"`，逻辑编号 `4`。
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

/// `NewConnection` —— 线上键名 `"NewConnection"`，逻辑编号 `5`。
///
/// serde 名字 = `NewConnectionEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NewConnectionEvent {
    /// 单态 `0x3cc060`。
    pub connection_id: u32,
}

/// `ConnectionRemoved` —— 线上键名 `"ConnectionRemoved"`，逻辑编号 `6`。
///
/// serde 名字 = `ConnectionRemovedEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `u32` | `0x3cc060`（u32） |
/// | `reason` | `Option<String>` | `0x3cb440`（Option<String>） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ConnectionRemovedEvent {
    /// 单态 `0x3cc060`。
    pub connection_id: u32,
    /// 单态 `0x3cb440`。
    pub reason: Option<String>,
}

/// `ConnectedToServer` —— 线上键名 `"ConnectedToServer"`，逻辑编号 `7`。
///
/// serde 名字 = `ConnectedToServerEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ConnectedToServerEvent {
    /// 单态 `0x3cc060`。
    pub connection_id: u32,
}

/// `NewPlayerRequest` —— 线上键名 `"NewPlayerRequest"`，逻辑编号 `8`。
///
/// serde 名字 = `NewPlayerRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NewPlayerRequestEvent {
    /// 单态 `0x3cc060`。
    pub connection_id: u32,
}

/// `NewBotRequest` —— 线上键名 `"NewBotRequest"`，逻辑编号 `9`。
///
/// serde 名字 = `NewBotRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `u32` | `0x3cc060`（u32） |
/// | `level` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NewBotRequestEvent {
    /// 单态 `0x3cc060`。
    pub connection_id: u32,
    /// 单态 `0x3cc060`。
    pub level: u32,
}

/// `BotAdded` —— 线上键名 `"BotAdded"`，逻辑编号 `10`。
///
/// serde 名字 = `BotAddedEvent`（derive 里 `serialize_struct` 的字面量），**3 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `u32` | `0x3cc060`（u32） |
/// | `player_id` | `u32` | `0x3cc060`（u32） |
/// | `level` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BotAddedEvent {
    /// 单态 `0x3cc060`。
    pub connection_id: u32,
    /// 单态 `0x3cc060`。
    pub player_id: u32,
    /// 单态 `0x3cc060`。
    pub level: u32,
}

/// `ChangeTeamRequest` —— 线上键名 `"ChangeTeamRequest"`，逻辑编号 `11`。
///
/// serde 名字 = `ChangeTeamRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ChangeTeamRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_id: u32,
}

/// `RemovePlayerRequest` —— 线上键名 `"RemovePlayerRequest"`，逻辑编号 `12`。
///
/// serde 名字 = `RemovePlayerRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RemovePlayerRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_id: u32,
}

/// `PlayerInfo` —— 线上键名 `"PlayerInfo"`，逻辑编号 `13`。
///
/// serde 名字 = `PlayerInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
/// | `connection_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PlayerInfoEvent {
    /// 单态 `0x3cc060`。
    pub player_id: u32,
    /// 单态 `0x3cc060`。
    pub connection_id: u32,
}

/// `EntityRemoved` —— 线上键名 `"EntityRemoved"`，逻辑编号 `14`。
///
/// serde 名字 = `EntityRemovedEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EntityRemovedEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
}

/// `SoldierInfo` —— 线上键名 `"SoldierInfo"`，逻辑编号 `15`。
///
/// serde 名字 = `SoldierInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `soldier_id` | `u32` | `0x3cc060`（u32） |
/// | `player_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SoldierInfoEvent {
    /// 单态 `0x3cc060`。
    pub soldier_id: u32,
    /// 单态 `0x3cc060`。
    pub player_id: u32,
}

/// `AddSoldierRequest` —— 线上键名 `"AddSoldierRequest"`，逻辑编号 `16`。
///
/// serde 名字 = `AddSoldierRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AddSoldierRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_id: u32,
}

/// `RemoveSoldierRequest` —— 线上键名 `"RemoveSoldierRequest"`，逻辑编号 `17`。
///
/// serde 名字 = `RemoveSoldierRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RemoveSoldierRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_id: u32,
}

/// `AxisModeChangeRequest` —— 线上键名 `"AxisModeChangeRequest"`，逻辑编号 `18`。
///
/// serde 名字 = `AxisModeChangeRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AxisModeChangeRequestEvent {}

/// `FunctionModeChangeRequest` —— 线上键名 `"FunctionModeChangeRequest"`，逻辑编号 `19`。
///
/// serde 名字 = `FunctionModeChangeRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionModeChangeRequestEvent {}

/// `TurnModeChangeRequest` —— 线上键名 `"TurnModeChangeRequest"`，逻辑编号 `20`。
///
/// serde 名字 = `TurnModeChangeRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnModeChangeRequestEvent {}

/// `TimeModeChangeRequest` —— 线上键名 `"TimeModeChangeRequest"`，逻辑编号 `21`。
///
/// serde 名字 = `TimeModeChangeRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TimeModeChangeRequestEvent {}

/// `GameNameRequest` —— 线上键名 `"GameNameRequest"`，逻辑编号 `22`。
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

/// `TargetInfo` —— 线上键名 `"TargetInfo"`，逻辑编号 `23`。
///
/// serde 名字 = `TargetInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `target_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TargetInfoEvent {
    /// 单态 `0x3cc060`。
    pub target_id: u32,
}

/// `TeamInfo` —— 线上键名 `"TeamInfo"`，逻辑编号 `24`。
///
/// serde 名字 = `TeamInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `team` | `GraphwarTeam` | `0x3cbe80` |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TeamInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    pub team: GraphwarTeam,
}

/// `RemoveTeam` —— 线上键名 `"RemoveTeam"`，逻辑编号 `25`。
///
/// serde 名字 = `RemoveTeamEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RemoveTeamEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
}

/// `PosInfo` —— 线上键名 `"PosInfo"`，逻辑编号 `26`。
///
/// serde 名字 = `PosInfoEvent`（derive 里 `serialize_struct` 的字面量），**4 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `pos_x` | `f64` | `0x3cb760`（f64） |
/// | `pos_y` | `f64` | `0x3cb760`（f64） |
/// | `radius` | `f64` | `0x3cb760`（f64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PosInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cb760`。
    pub pos_x: f64,
    /// 单态 `0x3cb760`。
    pub pos_y: f64,
    /// 单态 `0x3cb760`。
    pub radius: f64,
}

/// `LifeInfo` —— 线上键名 `"LifeInfo"`，逻辑编号 `27`。
///
/// serde 名字 = `LifeInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `alive` | `bool` | `0x3cbb80`（bool） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LifeInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cbb80`。
    pub alive: bool,
}

/// `LifeQueuedDeath` —— 线上键名 `"LifeQueuedDeath"`，逻辑编号 `28`。
///
/// serde 名字 = `LifeQueuedDeathEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `tick` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LifeQueuedDeathEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cc060`。
    pub tick: u32,
}

/// `GameNameInfo` —— 线上键名 `"GameNameInfo"`，逻辑编号 `29`。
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

/// `GameStateInfo` —— 线上键名 `"GameStateInfo"`，逻辑编号 `30`。
///
/// serde 名字 = `GameStateInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `game_state` | `GameState` | `0x3cc260` |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameStateInfoEvent {
    pub game_state: GameState,
}

/// `GameStartRequest` —— 线上键名 `"GameStartRequest"`，逻辑编号 `31`。
///
/// serde 名字 = `GameStartRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameStartRequestEvent {}

/// `FunctionFireRequest` —— 线上键名 `"FunctionFireRequest"`，逻辑编号 `32`。
///
/// serde 名字 = `FunctionFireRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionFireRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_id: u32,
}

/// `FunctionFire` —— 线上键名 `"FunctionFire"`，逻辑编号 `33`。
///
/// serde 名字 = `FunctionFireEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `soldier_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionFireEvent {
    /// 单态 `0x3cc060`。
    pub soldier_id: u32,
}

/// `FunctionUpdateRequest` —— 线上键名 `"FunctionUpdateRequest"`，逻辑编号 `34`。
///
/// serde 名字 = `FunctionUpdateRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
/// | `function` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionUpdateRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_id: u32,
    /// 单态 `0x3cb250`。
    pub function: String,
}

/// `FunctionInfo` —— 线上键名 `"FunctionInfo"`，逻辑编号 `35`。
///
/// serde 名字 = `FunctionInfoEvent`（derive 里 `serialize_struct` 的字面量），**3 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `owner_id` | `u32` | `0x3cc060`（u32） |
/// | `function` | `String` | `0x3cb250`（String） |
/// | `corrected_function` | `Option<String>` | `0x3cb440`（Option<String>） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionInfoEvent {
    /// 单态 `0x3cc060`。
    pub owner_id: u32,
    /// 单态 `0x3cb250`。
    pub function: String,
    /// 单态 `0x3cb440`。
    pub corrected_function: Option<String>,
}

/// `FunctionActive` —— 线上键名 `"FunctionActive"`，逻辑编号 `36`。
///
/// serde 名字 = `FunctionActiveEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `owner_id` | `u32` | `0x3cc060`（u32） |
/// | `active_tick` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionActiveEvent {
    /// 单态 `0x3cc060`。
    pub owner_id: u32,
    /// 单态 `0x3cc060`。
    pub active_tick: u32,
}

/// `FunctionPoints` —— 线上键名 `"FunctionPoints"`，逻辑编号 `37`。
///
/// serde 名字 = `FunctionPointsEvent`（derive 里 `serialize_struct` 的字面量），**4 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `owner_id` | `u32` | `0x3cc060`（u32） |
/// | `start_x` | `f64` | `0x3cb760`（f64） |
/// | `start_y` | `f64` | `0x3cb760`（f64） |
/// | `end_x` | `f64` | `0x3cb760`（f64） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionPointsEvent {
    /// 单态 `0x3cc060`。
    pub owner_id: u32,
    /// 单态 `0x3cb760`。
    pub start_x: f64,
    /// 单态 `0x3cb760`。
    pub start_y: f64,
    /// 单态 `0x3cb760`。
    pub end_x: f64,
}

/// `FunctionsCalculated` —— 线上键名 `"FunctionsCalculated"`，逻辑编号 `38`。
///
/// serde 名字 = `FunctionsCalculatedEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionsCalculatedEvent {}

/// `ClearObstacles` —— 线上键名 `"ClearObstacles"`，逻辑编号 `39`。
///
/// serde 名字 = `ClearObstaclesEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ClearObstaclesEvent {}

/// `AddObstacle` —— 线上键名 `"AddObstacle"`，逻辑编号 `40`。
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

/// `DestroyObstacle` —— 线上键名 `"DestroyObstacle"`，逻辑编号 `41`。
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

/// `QueueDestroyObstacle` —— 线上键名 `"QueueDestroyObstacle"`，逻辑编号 `42`。
///
/// serde 名字 = `QueueDestroyObstacleEvent`（derive 里 `serialize_struct` 的字面量），**4 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `pos_x` | `f64` | `0x3cb760`（f64） |
/// | `pos_y` | `f64` | `0x3cb760`（f64） |
/// | `radius` | `f64` | `0x3cb760`（f64） |
/// | `tick` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct QueueDestroyObstacleEvent {
    /// 单态 `0x3cb760`。
    pub pos_x: f64,
    /// 单态 `0x3cb760`。
    pub pos_y: f64,
    /// 单态 `0x3cb760`。
    pub radius: f64,
    /// 单态 `0x3cc060`。
    pub tick: u32,
}

/// `TurnInfo` —— 线上键名 `"TurnInfo"`，逻辑编号 `43`。
///
/// serde 名字 = `TurnInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
/// | `soldier_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnInfoEvent {
    /// 单态 `0x3cc060`。
    pub player_id: u32,
    /// 单态 `0x3cc060`。
    pub soldier_id: u32,
}

/// `EffectInfo` —— 线上键名 `"EffectInfo"`，逻辑编号 `44`。
///
/// serde 名字 = `EffectInfoEvent`（derive 里 `serialize_struct` 的字面量），**5 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `effect_id` | `u32` | `0x3cc060`（u32） |
/// | `pos_x` | `f64` | `0x3cb760`（f64） |
/// | `pos_y` | `f64` | `0x3cb760`（f64） |
/// | `effect_type` | `EffectType` | `0x3cb330` |
/// | `start_tick` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EffectInfoEvent {
    /// 单态 `0x3cc060`。
    pub effect_id: u32,
    /// 单态 `0x3cb760`。
    pub pos_x: f64,
    /// 单态 `0x3cb760`。
    pub pos_y: f64,
    pub effect_type: EffectType,
    /// 单态 `0x3cc060`。
    pub start_tick: u32,
}

/// `AxisModeInfo` —— 线上键名 `"AxisModeInfo"`，逻辑编号 `45`。
///
/// serde 名字 = `AxisModeInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `axis_mode` | `AxisMode` | `0x3cb560` |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AxisModeInfoEvent {
    pub axis_mode: AxisMode,
}

/// `FunctionModeInfo` —— 线上键名 `"FunctionModeInfo"`，逻辑编号 `46`。
///
/// serde 名字 = `FunctionModeInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `function_mode` | `FunctionMode` | `0x3cb670` |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionModeInfoEvent {
    pub function_mode: FunctionMode,
}

/// `TurnModeInfo` —— 线上键名 `"TurnModeInfo"`，逻辑编号 `47`。
///
/// serde 名字 = `TurnModeInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `turn_mode` | `TurnMode` | `0x3cbf70` |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnModeInfoEvent {
    pub turn_mode: TurnMode,
}

/// `TimeModeInfo` —— 线上键名 `"TimeModeInfo"`，逻辑编号 `48`。
///
/// serde 名字 = `TimeModeInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `time_mode` | `TimeMode` | `0x3cbce0` |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TimeModeInfoEvent {
    pub time_mode: TimeMode,
}

/// `EndOfTurnInfo` —— 线上键名 `"EndOfTurnInfo"`，逻辑编号 `49`。
///
/// serde 名字 = `EndOfTurnInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `end_of_turn_tick` | `u32` | `0x3cc060`（u32） |
/// | `time_mode` | `TimeMode` | `0x3cbce0` |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EndOfTurnInfoEvent {
    /// 单态 `0x3cc060`。
    pub end_of_turn_tick: u32,
    pub time_mode: TimeMode,
}

/// `SkinGraphicsRequest` —— 线上键名 `"SkinGraphicsRequest"`，逻辑编号 `50`。
///
/// serde 名字 = `SkinGraphicsRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SkinGraphicsRequestEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cb250`。
    pub graphics_str: String,
}

/// `SkinGraphicsInfo` —— 线上键名 `"SkinGraphicsInfo"`，逻辑编号 `51`。
///
/// serde 名字 = `SkinGraphicsInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SkinGraphicsInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cb250`。
    pub graphics_str: String,
}

/// `FaceGraphicsRequest` —— 线上键名 `"FaceGraphicsRequest"`，逻辑编号 `52`。
///
/// serde 名字 = `FaceGraphicsRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FaceGraphicsRequestEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cb250`。
    pub graphics_str: String,
}

/// `FaceGraphicsInfo` —— 线上键名 `"FaceGraphicsInfo"`，逻辑编号 `53`。
///
/// serde 名字 = `FaceGraphicsInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FaceGraphicsInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cb250`。
    pub graphics_str: String,
}

/// `HatGraphicsRequest` —— 线上键名 `"HatGraphicsRequest"`，逻辑编号 `54`。
///
/// serde 名字 = `HatGraphicsRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HatGraphicsRequestEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cb250`。
    pub graphics_str: String,
}

/// `HatGraphicsInfo` —— 线上键名 `"HatGraphicsInfo"`，逻辑编号 `55`。
///
/// serde 名字 = `HatGraphicsInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HatGraphicsInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cb250`。
    pub graphics_str: String,
}

/// `EntityEffectInfo` —— 线上键名 `"EntityEffectInfo"`，逻辑编号 `56`。
///
/// serde 名字 = `EntityEffectInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `effect_type` | `EffectType` | `0x3cb330` |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EntityEffectInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    pub effect_type: EffectType,
}

/// `TurnLimitInfo` —— 线上键名 `"TurnLimitInfo"`，逻辑编号 `57`。
///
/// serde 名字 = `TurnLimitInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `turn_limit` | `Option<u32>` | `0x3cc4b0`（Option<u32>） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnLimitInfoEvent {
    /// 单态 `0x3cc4b0`。
    pub turn_limit: Option<u32>,
}

/// `TurnCountInfo` —— 线上键名 `"TurnCountInfo"`，逻辑编号 `58`。
///
/// serde 名字 = `TurnCountInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `turn_count` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnCountInfoEvent {
    /// 单态 `0x3cc060`。
    pub turn_count: u32,
}

/// `NameRequest` —— 线上键名 `"NameRequest"`，逻辑编号 `59`。
///
/// serde 名字 = `NameRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `name` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NameRequestEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cb250`。
    pub name: String,
}

/// `NameInfo` —— 线上键名 `"NameInfo"`，逻辑编号 `60`。
///
/// serde 名字 = `NameInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `name` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NameInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cb250`。
    pub name: String,
}

/// `ColorInfo` —— 线上键名 `"ColorInfo"`，逻辑编号 `61`。
///
/// serde 名字 = `ColorInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `color` | `GraphwarColor` | `0x3cb9e0`（GraphwarColor） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ColorInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cb9e0`。
    pub color: GraphwarColor,
}

/// `GameInfo` —— 线上键名 `"GameInfo"`，逻辑编号 `62`。
///
/// serde 名字 = `GameInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `game_info` | `GameInfo` | `0x3cbdb0` |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameInfoEvent {
    /// 单态 `0x3cbdb0`。
    pub game_info: GameInfo,
}

/// `GameHeartbeat` —— 线上键名 `"GameHeartbeat"`，逻辑编号 `63`。
///
/// serde 名字 = `GameHeartbeatEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameHeartbeatEvent {}

/// `GameRemoved` —— 线上键名 `"GameRemoved"`，逻辑编号 `64`。
///
/// serde 名字 = `GameRemovedEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `game_address` | `SocketAddr` | `0x3cbab0` |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameRemovedEvent {
    pub game_address: SocketAddr,
}

/// `VersionInfo` —— 线上键名 `"VersionInfo"`，逻辑编号 `65`。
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

/// `RankRequest` —— 线上键名 `"RankRequest"`，逻辑编号 `66`。
///
/// serde 名字 = `RankRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `rank` | `Option<u32>` | `0x3cc4b0`（Option<u32>） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RankRequestEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cc4b0`。
    pub rank: Option<u32>,
}

/// `RankInfo` —— 线上键名 `"RankInfo"`，逻辑编号 `67`。
///
/// serde 名字 = `RankInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `rank` | `Option<u32>` | `0x3cc4b0`（Option<u32>） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RankInfoEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cc4b0`。
    pub rank: Option<u32>,
}

/// `LockRequest` —— 线上键名 `"LockRequest"`，逻辑编号 `68`。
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

/// `LockInfo` —— 线上键名 `"LockInfo"`，逻辑编号 `69`。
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

/// `ChatMessageRequest` —— 线上键名 `"ChatMessageRequest"`，逻辑编号 `70`。
///
/// serde 名字 = `ChatMessageRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `message` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ChatMessageRequestEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cb250`。
    pub message: String,
}

/// `ChatMessage` —— 线上键名 `"ChatMessage"`，逻辑编号 `71`。
///
/// serde 名字 = `ChatMessageEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `message` | `String` | `0x3cb250`（String） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ChatMessageEvent {
    /// 单态 `0x3cc060`。
    pub entity_id: u32,
    /// 单态 `0x3cb250`。
    pub message: String,
}

/// `BanConnectionRequest` —— 线上键名 `"BanConnectionRequest"`，逻辑编号 `72`。
///
/// serde 名字 = `BanConnectionRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_connection_id` | `u32` | `0x3cc060`（u32） |
/// | `leader_connection_id` | `u32` | `0x3cc060`（u32） |
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BanConnectionRequestEvent {
    /// 单态 `0x3cc060`。
    pub player_connection_id: u32,
    /// 单态 `0x3cc060`。
    pub leader_connection_id: u32,
}

/// `ClearBansRequest` —— 线上键名 `"ClearBansRequest"`，逻辑编号 `73`。
///
/// serde 名字 = `ClearBansRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ClearBansRequestEvent {}

// ---------------------------------------------------------------------------
// 5. 主枚举 `GraphwarEvent`：74 个 newtype 变体
// ---------------------------------------------------------------------------

/// 主枚举由 74 个 newtype 变体组成。保留普通 Rust 枚举布局，使最大载荷
/// `GameInfo` 的字符串容量与其他变体的标签共用首字。ARM64 `0x4695b4`
/// 读取这个字，`0x4695c0` 翻转高位，`0x4695d0` 按符号选择编号或 62。
/// Linux 的 124 个字段位置见 `tests/event_layout_truth.rs`。
/// 不依赖 Rust 布局作为外部 ABI，传输和存盘均经 serde。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub enum GraphwarEvent {
    /// `0`
    Tick(TickEvent),
    /// `1`
    TickRequest(TickRequestEvent),
    /// `2`
    TickReply(TickReplyEvent),
    /// `3`
    Subscribe(SubscribeEvent),
    /// `4`
    NewConnectionRequest(NewConnectionRequestEvent),
    /// `5`
    NewConnection(NewConnectionEvent),
    /// `6`
    ConnectionRemoved(ConnectionRemovedEvent),
    /// `7`
    ConnectedToServer(ConnectedToServerEvent),
    /// `8`
    NewPlayerRequest(NewPlayerRequestEvent),
    /// `9`
    NewBotRequest(NewBotRequestEvent),
    /// `10`
    BotAdded(BotAddedEvent),
    /// `11`
    ChangeTeamRequest(ChangeTeamRequestEvent),
    /// `12`
    RemovePlayerRequest(RemovePlayerRequestEvent),
    /// `13`
    PlayerInfo(PlayerInfoEvent),
    /// `14`
    EntityRemoved(EntityRemovedEvent),
    /// `15`
    SoldierInfo(SoldierInfoEvent),
    /// `16`
    AddSoldierRequest(AddSoldierRequestEvent),
    /// `17`
    RemoveSoldierRequest(RemoveSoldierRequestEvent),
    /// `18`
    AxisModeChangeRequest(AxisModeChangeRequestEvent),
    /// `19`
    FunctionModeChangeRequest(FunctionModeChangeRequestEvent),
    /// `20`
    TurnModeChangeRequest(TurnModeChangeRequestEvent),
    /// `21`
    TimeModeChangeRequest(TimeModeChangeRequestEvent),
    /// `22`
    GameNameRequest(GameNameRequestEvent),
    /// `23`
    TargetInfo(TargetInfoEvent),
    /// `24`
    TeamInfo(TeamInfoEvent),
    /// `25`
    RemoveTeam(RemoveTeamEvent),
    /// `26`
    PosInfo(PosInfoEvent),
    /// `27`
    LifeInfo(LifeInfoEvent),
    /// `28`
    LifeQueuedDeath(LifeQueuedDeathEvent),
    /// `29`
    GameNameInfo(GameNameInfoEvent),
    /// `30`
    GameStateInfo(GameStateInfoEvent),
    /// `31`
    GameStartRequest(GameStartRequestEvent),
    /// `32`
    FunctionFireRequest(FunctionFireRequestEvent),
    /// `33`
    FunctionFire(FunctionFireEvent),
    /// `34`
    FunctionUpdateRequest(FunctionUpdateRequestEvent),
    /// `35`
    FunctionInfo(FunctionInfoEvent),
    /// `36`
    FunctionActive(FunctionActiveEvent),
    /// `37`
    FunctionPoints(FunctionPointsEvent),
    /// `38`
    FunctionsCalculated(FunctionsCalculatedEvent),
    /// `39`
    ClearObstacles(ClearObstaclesEvent),
    /// `40`
    AddObstacle(AddObstacleEvent),
    /// `41`
    DestroyObstacle(DestroyObstacleEvent),
    /// `42`
    QueueDestroyObstacle(QueueDestroyObstacleEvent),
    /// `43`
    TurnInfo(TurnInfoEvent),
    /// `44`
    EffectInfo(EffectInfoEvent),
    /// `45`
    AxisModeInfo(AxisModeInfoEvent),
    /// `46`
    FunctionModeInfo(FunctionModeInfoEvent),
    /// `47`
    TurnModeInfo(TurnModeInfoEvent),
    /// `48`
    TimeModeInfo(TimeModeInfoEvent),
    /// `49`
    EndOfTurnInfo(EndOfTurnInfoEvent),
    /// `50`
    SkinGraphicsRequest(SkinGraphicsRequestEvent),
    /// `51`
    SkinGraphicsInfo(SkinGraphicsInfoEvent),
    /// `52`
    FaceGraphicsRequest(FaceGraphicsRequestEvent),
    /// `53`
    FaceGraphicsInfo(FaceGraphicsInfoEvent),
    /// `54`
    HatGraphicsRequest(HatGraphicsRequestEvent),
    /// `55`
    HatGraphicsInfo(HatGraphicsInfoEvent),
    /// `56`
    EntityEffectInfo(EntityEffectInfoEvent),
    /// `57`
    TurnLimitInfo(TurnLimitInfoEvent),
    /// `58`
    TurnCountInfo(TurnCountInfoEvent),
    /// `59`
    NameRequest(NameRequestEvent),
    /// `60`
    NameInfo(NameInfoEvent),
    /// `61`
    ColorInfo(ColorInfoEvent),
    /// `62`
    GameInfo(GameInfoEvent),
    /// `63`
    GameHeartbeat(GameHeartbeatEvent),
    /// `64`
    GameRemoved(GameRemovedEvent),
    /// `65`
    VersionInfo(VersionInfoEvent),
    /// `66`
    RankRequest(RankRequestEvent),
    /// `67`
    RankInfo(RankInfoEvent),
    /// `68`
    LockRequest(LockRequestEvent),
    /// `69`
    LockInfo(LockInfoEvent),
    /// `70`
    ChatMessageRequest(ChatMessageRequestEvent),
    /// `71`
    ChatMessage(ChatMessageEvent),
    /// `72`
    BanConnectionRequest(BanConnectionRequestEvent),
    /// `73`
    ClearBansRequest(ClearBansRequestEvent),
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
                println!(
                    "[{}] src/graphwar_event.rs:1154 - {}",
                    chrono::Utc::now(),
                    format!("Failed to deserialize {:?}.", bytes)
                );
                Err(())
            }
            Ok(s) => match serde_json::from_str::<GraphwarEvent>(s) {
                Err(_) => {
                    // 0x4692f0 → .rodata 0x18cc2c（`:1149`）；内层 `{}` 打在入参 &str 上
                    println!(
                        "[{}] src/graphwar_event.rs:1149 - {}",
                        chrono::Utc::now(),
                        format!("Failed to deserialize {}.", s)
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
        assert_eq!(core::mem::size_of::<GraphwarEvent>(), EVENT_BYTES);
        assert_eq!(core::mem::size_of::<GameInfoPayload>(), EVENT_BYTES);
        assert_eq!(
            core::mem::size_of::<Result<GraphwarEvent, ()>>(),
            EVENT_BYTES
        );
        assert_eq!(core::mem::size_of::<SocketAddr>(), 32);
        // 0x469498 mov w0,#0x80
        assert_eq!(SERIALIZE_VEC_CAPACITY, 128);
    }

    #[test]
    fn game_info_uses_the_entire_event() {
        let info = GameInfoPayload::default();
        let event = GraphwarEvent::GameInfo(GameInfoEvent { game_info: info });
        let GraphwarEvent::GameInfo(ref payload) = event else {
            unreachable!()
        };
        assert!(std::ptr::eq(
            std::ptr::from_ref(&event).cast::<u8>(),
            std::ptr::from_ref(&payload.game_info).cast::<u8>(),
        ));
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
        assert!(DeserializeFailure::InvalidJson
            .message()
            .contains("graphwar_event.rs:1149"));
        assert!(DeserializeFailure::InvalidUtf8
            .message()
            .contains("graphwar_event.rs:1154"));
        // 两条臂共用的内层串：`.rodata 0x180e61` 的长度前缀 `0x16` = 22，
        // 正好是 `{}` **之前**那截 "Failed to deserialize "（22 字符），`{}.` 另占 3 字节
        assert_eq!(MSG_DESERIALIZE_INNER, "Failed to deserialize {}.");
        assert_eq!(MSG_DESERIALIZE_INNER.len(), 25);
        assert_eq!(MSG_DESERIALIZE_INNER.strip_suffix("{}.").unwrap().len(), 22);
    }
}
