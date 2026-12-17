# Reverse-Engineering Annotations: `src/graphwar_event.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_event.rs`)
- **Current location**: `src/graphwar_event.rs`
- **Migrated comment lines**: 996 full-line comments (495 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L41`

```rust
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
//!   * 〔观测〕`serialize` 成功时交出字节数组。失败时在返回前释放写入缓冲和
//!     40 字节的 serde 错误对象。调用者只见空判别值。
//!   * 〔观测〕`deserialize` 先检查 UTF-8 再调用 `serde_json::from_str`。
//!     两条失败臂均向 stdout 写日志，空判别值直接进入 `read_event` 的空事件分支。
//!   * 〔推断〕两个入口用 `Option` 表示缺值。`Result<T, ()>` 也能生成相同的
//!     失败表示。机器码能区分是否送出具体错误，不能唯一还原类型拼写。
//! * 〔观测〕`tools/event_layout_oracle.py` 在 Linux 原版上探测每个事件的
//!   整数边界、可选字段、枚举值、地址格式及载荷内偏移。类型复用原版所属模块。
//!
//! 实时客户端、服务端与回放注入共用此类型。下文地址默认是 Android 2.0.60 arm64
//! ELF vaddr。Linux 端另以 `0x5041b0` 解码、`0x504500` 编码，同一输入逐字节比较。
//! 真实抓包是发送端字节。接收端浮点读取使用 serde_json 默认路径。
//! 1,717 帧里 24 帧由 Linux 读写后变化，见 `tools/event_codec_oracle.py`。
//! `float_roundtrip` 会改变 `FunctionPoints.end_x` 与裁剪后的最后一个点。
```

## Item & Inline Reverse-Engineering Comments

### `L45–L47`

```rust
// ---------------------------------------------------------------------------
// 1. `GraphwarEvent` 的判别值 / 机器布局（全部来自指令立即数与 `.rodata` 常量）
// ---------------------------------------------------------------------------
```

### `L49–L52` — const TAG_BASE: u64 = 0x8000_0000_0000_0000

```rust
/// 原版把 73 个较小的变体放入 `GameInfo.room_name` 的容量空值区间。
/// 首字高位为 1 时，低位是对应事件的逻辑编号。高位为 0 时整个事件是
/// `GameInfo`，首字是真实字符串容量。Linux `0x5041b0` 的逐变体输出见
/// `fixtures/event_layout_truth.jsonl`。源码是否显式标注布局仍属推断。
```

### `L55–L59` — const TAG_NEW_CONNECTION_REQUEST: u64 = 0x8000_0000_0000_0004

```rust
/// `NewConnectionRequest`（= `events::Event::NewConnectionRequest` = 4）的判别值。
///
/// 真值：`0x46941c` `adrp x8,0x196000` + `0x46942c` `ldr q0,[x8,#0xc60]` 取 16 字节
/// `04 00 00 00 00 00 00 80 | 03 00 00 00 00 00 00 00`，`0x469434` `str q0,[x19]`
/// ⇒ 写进返回值的 `+0x00`。第二字 `3` = `major_version` 的长度。**观测**。
```

### `L62–L76` — const TAG_INVALID: u64 = 0x8000_0000_0000_004a

```rust
/// **INVALID 哨兵**：`deserialize` 两条失败路径写进返回值的判别值。
///
/// 真值：`0x469244`（UTF-8 失败臂）与 `0x469268`+`0x469318`（serde_json 失败臂）
/// 把 `0x8000_0000_0000_004a` 写进 `[x19]`（返回值首字）；成功路径
/// `0x469288 ldr x8,[sp,#0x38]; cmp x8,x20; b.ne 0x469334` 用它做"是不是错误"的判据。
/// `0x4a` = 74 = **变体数**，落在 `0..=73` 之外 ⇒ 不可能是合法变体。**观测**。
///
/// 〔观测〕此值被编译器用作空判别值。内部 derive
/// `Deserialize`（`0x469c54`）里构造返回值时用 `sub x8, x21, #N` 从 `x21 = 0x…004a`
/// 反推各变体判别值（如 `0x46ab14 sub x8,x21,#0x40` = `0x4a-0x40` = **10** = `BotAdded`），
/// 也就是 rustc 把 `0x…004a` 当成"紧邻合法区间的那个 niche 值"复用了。**观测**。
///
/// 〔观测〕Linux `0x3d890e` 调用反序列化后原样复制结果，解码失败的
/// `0x…004a` 与半帧一样交给客户端。macOS 取全 1。原版调用链见
/// `tools/client_connection_oracle.py` 的 invalid 用例。
```

### `L79–L83` — const EVENT_BYTES: usize = 0x48

```rust
/// `GraphwarEvent` 的**机器宽度**：72 字节。
///
/// 真值：`deserialize` 成功路径 `0x469334..0x469350` 逐字拷
/// `stp q0,q1,[x19,#0x20]` + `str x8,[x19,#0x40]` + `stp q1,q0,[x19]`
/// = `16+16+8` 落在 `+0x20..+0x48`、`32` 落在 `+0x00..+0x20` ⇒ 共 **0x48** 字节。**观测**。
```

### `L86–L91` — const SERIALIZE_VEC_CAPACITY: usize = 128

```rust
/// `serialize` 里 `Vec::with_capacity(128)` 的那个 128。
///
/// 真值：`0x469498` `mov w0,#0x80` + `0x46949c` `mov w1,#0x1` + `bl __rust_alloc`
/// （`__rust_alloc(0x80, 1)`），`0x4694a8 mov w8,#0x80` 再把 cap 存进栈上的 Vec。
/// **128 = `serde_json::to_vec` 内部 `Vec::with_capacity(128)` 的字面量** —— 这是
/// 识别 `serde_json::to_vec` 写入路径的判据之一。**观测**。
```

### `L94–L127`

```rust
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
```

### `L129` — const MSG_DESERIALIZE_INNER: &str = "Failed to deserialize

```rust
/// 两条失败臂共用的内层格式串（`0x4691f0` / `0x4692ac` 都取 `0x180e61`，长度前缀 `0x16` = 22）。**观测**。
```

### `L132–L134` — const MSG_DESERIALIZE_JSON_FAIL: &str = "[

```rust
/// **JSON 解析失败**（`serde_json::from_str` 返回 Err）时的外层格式串。
///
/// 真值：`0x4692f0` → `.rodata 0x18cc2c`（字节 `01 5b c0 1f 5d 20 73 72 63 …`）。**观测**。
```

### `L137–L139` — const MSG_DESERIALIZE_UTF8_FAIL: &str = "[

```rust
/// **UTF-8 校验失败**（`core::str::from_utf8` 返回 Err）时的外层格式串。
///
/// 真值：`0x469220` → `.rodata 0x17c634`。**观测**。
```

### `L142–L144` — enum DeserializeFailure

```rust
/// `deserialize` 的失败阶段 —— 两条臂各自带一条**不同的 source 行号**，这就是"手写"的铁证：
/// derive 展开的代码不会有 `[{}] …:1149 - …` 这种手搓 `print!`（它连 `panic!` 都不走，
/// 所以 `panic::Location` 一条都没有 ⇒ 这 3 条永远进不了 527 分母，见 T98 §147.3.3）。
```

### `L147` — `enum DeserializeFailure`

```rust
/// `core::str::from_utf8` 失败（`0x4691c8` 的 `cmp x8,#1` 走 Err）。
```

### `L149` — `enum DeserializeFailure`

```rust
/// `serde_json::from_str` 失败（`0x469288` 的 `cmp x8,x20`）。
```

### `L154` — fn message(self) -> &'static str
- Scope: `impl DeserializeFailure`

```rust
/// 该失败阶段对应的 `print!` 外层格式串（含原版 source 行号）。**观测**。
```

### `L162` — fn source_line(self) -> u32
- Scope: `impl DeserializeFailure`

```rust
/// 该失败阶段对应的原版 source 行号（从上面两条格式串里取出来，便于断言）。**观测**。
```

### `L171–L172`

```rust
// 嵌套结构复用原类型，保留先前的导入名。GameInfo 的 serde 符号在
// graphwar_game_info 模块，GraphwarColor 的三个字节与颜色管理器共用。
```

### `L182–L190`

```rust
// ---------------------------------------------------------------------------
// 4. 74 个 `*Event` 载荷结构体（名字 = derive 里 `serialize_struct` 的字面量）
// ---------------------------------------------------------------------------
//
// 全量来自 **`serialize_field` / `serialize_struct` 的 `.rodata` 字面量**
// （`tools/wire_fields.py --json`，x86-64 侧 74/74 出全；arm64 侧 `0x4695ac` 逐臂复核），
// 键序由单态调用顺序给出。`0x3cc060` 与 `0x3cc4b0` 的数值部分在所有
// 相关事件中均接受 0..=u32::MAX，拒绝负整数、越界整数与浮点字面量。
// 下列编号是逻辑事件号。`GameInfo` 的编号 62 不占用单独的标记字节。
```

### `L192–L199` — struct TickEvent

```rust
/// `Tick` —— 线上键名 `"Tick"`，逻辑编号 `0`。
///
/// serde 名字 = `TickEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `current_tick` | `u32` | `0x3cc060`（u32） |
```

### `L202` — `struct TickEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L206–L209` — struct TickRequestEvent

```rust
/// `TickRequest` —— 线上键名 `"TickRequest"`，逻辑编号 `1`。
///
/// serde 名字 = `TickRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
```

### `L213–L220` — struct TickReplyEvent

```rust
/// `TickReply` —— 线上键名 `"TickReply"`，逻辑编号 `2`。
///
/// serde 名字 = `TickReplyEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `current_tick` | `u32` | `0x3cc060`（u32） |
```

### `L223` — `struct TickReplyEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L227–L235` — struct SubscribeEvent

```rust
/// `Subscribe` —— 线上键名 `"Subscribe"`，逻辑编号 `3`。
///
/// serde 名字 = `SubscribeEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `subscriber_id` | `u32` | `0x3cc060`（u32） |
/// | `subscribed_event_type` | `String` | `0x3cb250`（String） |
```

### `L238` — `struct SubscribeEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L240` — `struct SubscribeEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L244–L252` — struct NewConnectionRequestEvent

```rust
/// `NewConnectionRequest` —— 线上键名 `"NewConnectionRequest"`，逻辑编号 `4`。
///
/// serde 名字 = `NewConnectionRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `major_version` | `String` | `0x3cb250`（String） |
/// | `minor_version` | `String` | `0x3cb250`（String） |
```

### `L255` — `struct NewConnectionRequestEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L257` — `struct NewConnectionRequestEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L261–L268` — struct NewConnectionEvent

```rust
/// `NewConnection` —— 线上键名 `"NewConnection"`，逻辑编号 `5`。
///
/// serde 名字 = `NewConnectionEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `u32` | `0x3cc060`（u32） |
```

### `L271` — `struct NewConnectionEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L275–L283` — struct ConnectionRemovedEvent

```rust
/// `ConnectionRemoved` —— 线上键名 `"ConnectionRemoved"`，逻辑编号 `6`。
///
/// serde 名字 = `ConnectionRemovedEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `u32` | `0x3cc060`（u32） |
/// | `reason` | `Option<String>` | `0x3cb440`（Option<String>） |
```

### `L286` — `struct ConnectionRemovedEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L288` — `struct ConnectionRemovedEvent`

```rust
/// 单态 `0x3cb440`。
```

### `L292–L299` — struct ConnectedToServerEvent

```rust
/// `ConnectedToServer` —— 线上键名 `"ConnectedToServer"`，逻辑编号 `7`。
///
/// serde 名字 = `ConnectedToServerEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `u32` | `0x3cc060`（u32） |
```

### `L302` — `struct ConnectedToServerEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L306–L313` — struct NewPlayerRequestEvent

```rust
/// `NewPlayerRequest` —— 线上键名 `"NewPlayerRequest"`，逻辑编号 `8`。
///
/// serde 名字 = `NewPlayerRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `u32` | `0x3cc060`（u32） |
```

### `L316` — `struct NewPlayerRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L320–L328` — struct NewBotRequestEvent

```rust
/// `NewBotRequest` —— 线上键名 `"NewBotRequest"`，逻辑编号 `9`。
///
/// serde 名字 = `NewBotRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `connection_id` | `u32` | `0x3cc060`（u32） |
/// | `level` | `u32` | `0x3cc060`（u32） |
```

### `L331` — `struct NewBotRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L333` — `struct NewBotRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L337–L346` — struct BotAddedEvent

```rust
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
```

### `L349` — `struct BotAddedEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L351` — `struct BotAddedEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L353` — `struct BotAddedEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L357–L364` — struct ChangeTeamRequestEvent

```rust
/// `ChangeTeamRequest` —— 线上键名 `"ChangeTeamRequest"`，逻辑编号 `11`。
///
/// serde 名字 = `ChangeTeamRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
```

### `L367` — `struct ChangeTeamRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L371–L378` — struct RemovePlayerRequestEvent

```rust
/// `RemovePlayerRequest` —— 线上键名 `"RemovePlayerRequest"`，逻辑编号 `12`。
///
/// serde 名字 = `RemovePlayerRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
```

### `L381` — `struct RemovePlayerRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L385–L393` — struct PlayerInfoEvent

```rust
/// `PlayerInfo` —— 线上键名 `"PlayerInfo"`，逻辑编号 `13`。
///
/// serde 名字 = `PlayerInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
/// | `connection_id` | `u32` | `0x3cc060`（u32） |
```

### `L396` — `struct PlayerInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L398` — `struct PlayerInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L402–L409` — struct EntityRemovedEvent

```rust
/// `EntityRemoved` —— 线上键名 `"EntityRemoved"`，逻辑编号 `14`。
///
/// serde 名字 = `EntityRemovedEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
```

### `L412` — `struct EntityRemovedEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L416–L424` — struct SoldierInfoEvent

```rust
/// `SoldierInfo` —— 线上键名 `"SoldierInfo"`，逻辑编号 `15`。
///
/// serde 名字 = `SoldierInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `soldier_id` | `u32` | `0x3cc060`（u32） |
/// | `player_id` | `u32` | `0x3cc060`（u32） |
```

### `L427` — `struct SoldierInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L429` — `struct SoldierInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L433–L440` — struct AddSoldierRequestEvent

```rust
/// `AddSoldierRequest` —— 线上键名 `"AddSoldierRequest"`，逻辑编号 `16`。
///
/// serde 名字 = `AddSoldierRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
```

### `L443` — `struct AddSoldierRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L447–L454` — struct RemoveSoldierRequestEvent

```rust
/// `RemoveSoldierRequest` —— 线上键名 `"RemoveSoldierRequest"`，逻辑编号 `17`。
///
/// serde 名字 = `RemoveSoldierRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
```

### `L457` — `struct RemoveSoldierRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L461–L464` — struct AxisModeChangeRequestEvent

```rust
/// `AxisModeChangeRequest` —— 线上键名 `"AxisModeChangeRequest"`，逻辑编号 `18`。
///
/// serde 名字 = `AxisModeChangeRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
```

### `L468–L471` — struct FunctionModeChangeRequestEvent

```rust
/// `FunctionModeChangeRequest` —— 线上键名 `"FunctionModeChangeRequest"`，逻辑编号 `19`。
///
/// serde 名字 = `FunctionModeChangeRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
```

### `L475–L478` — struct TurnModeChangeRequestEvent

```rust
/// `TurnModeChangeRequest` —— 线上键名 `"TurnModeChangeRequest"`，逻辑编号 `20`。
///
/// serde 名字 = `TurnModeChangeRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
```

### `L482–L485` — struct TimeModeChangeRequestEvent

```rust
/// `TimeModeChangeRequest` —— 线上键名 `"TimeModeChangeRequest"`，逻辑编号 `21`。
///
/// serde 名字 = `TimeModeChangeRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
```

### `L489–L496` — struct GameNameRequestEvent

```rust
/// `GameNameRequest` —— 线上键名 `"GameNameRequest"`，逻辑编号 `22`。
///
/// serde 名字 = `GameNameRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `game_name` | `String` | `0x3cb250`（String） |
```

### `L499` — `struct GameNameRequestEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L503–L510` — struct TargetInfoEvent

```rust
/// `TargetInfo` —— 线上键名 `"TargetInfo"`，逻辑编号 `23`。
///
/// serde 名字 = `TargetInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `target_id` | `u32` | `0x3cc060`（u32） |
```

### `L513` — `struct TargetInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L517–L525` — struct TeamInfoEvent

```rust
/// `TeamInfo` —— 线上键名 `"TeamInfo"`，逻辑编号 `24`。
///
/// serde 名字 = `TeamInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `team` | `GraphwarTeam` | `0x3cbe80` |
```

### `L528` — `struct TeamInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L533–L540` — struct RemoveTeamEvent

```rust
/// `RemoveTeam` —— 线上键名 `"RemoveTeam"`，逻辑编号 `25`。
///
/// serde 名字 = `RemoveTeamEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
```

### `L543` — `struct RemoveTeamEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L547–L557` — struct PosInfoEvent

```rust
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
```

### `L560` — `struct PosInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L562` — `struct PosInfoEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L564` — `struct PosInfoEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L566` — `struct PosInfoEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L570–L578` — struct LifeInfoEvent

```rust
/// `LifeInfo` —— 线上键名 `"LifeInfo"`，逻辑编号 `27`。
///
/// serde 名字 = `LifeInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `alive` | `bool` | `0x3cbb80`（bool） |
```

### `L581` — `struct LifeInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L583` — `struct LifeInfoEvent`

```rust
/// 单态 `0x3cbb80`。
```

### `L587–L595` — struct LifeQueuedDeathEvent

```rust
/// `LifeQueuedDeath` —— 线上键名 `"LifeQueuedDeath"`，逻辑编号 `28`。
///
/// serde 名字 = `LifeQueuedDeathEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `tick` | `u32` | `0x3cc060`（u32） |
```

### `L598` — `struct LifeQueuedDeathEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L600` — `struct LifeQueuedDeathEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L604–L611` — struct GameNameInfoEvent

```rust
/// `GameNameInfo` —— 线上键名 `"GameNameInfo"`，逻辑编号 `29`。
///
/// serde 名字 = `GameNameInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `game_name` | `String` | `0x3cb250`（String） |
```

### `L614` — `struct GameNameInfoEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L618–L625` — struct GameStateInfoEvent

```rust
/// `GameStateInfo` —— 线上键名 `"GameStateInfo"`，逻辑编号 `30`。
///
/// serde 名字 = `GameStateInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `game_state` | `GraphwarGameState` | `0x3cc260` |
```

### `L631–L634` — struct GameStartRequestEvent

```rust
/// `GameStartRequest` —— 线上键名 `"GameStartRequest"`，逻辑编号 `31`。
///
/// serde 名字 = `GameStartRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
```

### `L638–L645` — struct FunctionFireRequestEvent

```rust
/// `FunctionFireRequest` —— 线上键名 `"FunctionFireRequest"`，逻辑编号 `32`。
///
/// serde 名字 = `FunctionFireRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
```

### `L648` — `struct FunctionFireRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L652–L659` — struct FunctionFireEvent

```rust
/// `FunctionFire` —— 线上键名 `"FunctionFire"`，逻辑编号 `33`。
///
/// serde 名字 = `FunctionFireEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `soldier_id` | `u32` | `0x3cc060`（u32） |
```

### `L662` — `struct FunctionFireEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L666–L674` — struct FunctionUpdateRequestEvent

```rust
/// `FunctionUpdateRequest` —— 线上键名 `"FunctionUpdateRequest"`，逻辑编号 `34`。
///
/// serde 名字 = `FunctionUpdateRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
/// | `function` | `String` | `0x3cb250`（String） |
```

### `L677` — `struct FunctionUpdateRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L679` — `struct FunctionUpdateRequestEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L683–L692` — struct FunctionInfoEvent

```rust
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
```

### `L695` — `struct FunctionInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L697` — `struct FunctionInfoEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L699` — `struct FunctionInfoEvent`

```rust
/// 单态 `0x3cb440`。
```

### `L703–L711` — struct FunctionActiveEvent

```rust
/// `FunctionActive` —— 线上键名 `"FunctionActive"`，逻辑编号 `36`。
///
/// serde 名字 = `FunctionActiveEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `owner_id` | `u32` | `0x3cc060`（u32） |
/// | `active_tick` | `u32` | `0x3cc060`（u32） |
```

### `L714` — `struct FunctionActiveEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L716` — `struct FunctionActiveEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L720–L730` — struct FunctionPointsEvent

```rust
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
```

### `L733` — `struct FunctionPointsEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L735` — `struct FunctionPointsEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L737` — `struct FunctionPointsEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L739` — `struct FunctionPointsEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L743–L746` — struct FunctionsCalculatedEvent

```rust
/// `FunctionsCalculated` —— 线上键名 `"FunctionsCalculated"`，逻辑编号 `38`。
///
/// serde 名字 = `FunctionsCalculatedEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
```

### `L750–L753` — struct ClearObstaclesEvent

```rust
/// `ClearObstacles` —— 线上键名 `"ClearObstacles"`，逻辑编号 `39`。
///
/// serde 名字 = `ClearObstaclesEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
```

### `L757–L766` — struct AddObstacleEvent

```rust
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
```

### `L769` — `struct AddObstacleEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L771` — `struct AddObstacleEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L773` — `struct AddObstacleEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L777–L786` — struct DestroyObstacleEvent

```rust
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
```

### `L789` — `struct DestroyObstacleEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L791` — `struct DestroyObstacleEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L793` — `struct DestroyObstacleEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L797–L807` — struct QueueDestroyObstacleEvent

```rust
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
```

### `L810` — `struct QueueDestroyObstacleEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L812` — `struct QueueDestroyObstacleEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L814` — `struct QueueDestroyObstacleEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L816` — `struct QueueDestroyObstacleEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L820–L828` — struct TurnInfoEvent

```rust
/// `TurnInfo` —— 线上键名 `"TurnInfo"`，逻辑编号 `43`。
///
/// serde 名字 = `TurnInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_id` | `u32` | `0x3cc060`（u32） |
/// | `soldier_id` | `u32` | `0x3cc060`（u32） |
```

### `L831` — `struct TurnInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L833` — `struct TurnInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L837–L848` — struct EffectInfoEvent

```rust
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
```

### `L851` — `struct EffectInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L853` — `struct EffectInfoEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L855` — `struct EffectInfoEvent`

```rust
/// 单态 `0x3cb760`。
```

### `L858` — `struct EffectInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L862–L869` — struct AxisModeInfoEvent

```rust
/// `AxisModeInfo` —— 线上键名 `"AxisModeInfo"`，逻辑编号 `45`。
///
/// serde 名字 = `AxisModeInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `axis_mode` | `AxisMode` | `0x3cb560` |
```

### `L875–L882` — struct FunctionModeInfoEvent

```rust
/// `FunctionModeInfo` —— 线上键名 `"FunctionModeInfo"`，逻辑编号 `46`。
///
/// serde 名字 = `FunctionModeInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `function_mode` | `FunctionMode` | `0x3cb670` |
```

### `L888–L895` — struct TurnModeInfoEvent

```rust
/// `TurnModeInfo` —— 线上键名 `"TurnModeInfo"`，逻辑编号 `47`。
///
/// serde 名字 = `TurnModeInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `turn_mode` | `TurnMode` | `0x3cbf70` |
```

### `L901–L908` — struct TimeModeInfoEvent

```rust
/// `TimeModeInfo` —— 线上键名 `"TimeModeInfo"`，逻辑编号 `48`。
///
/// serde 名字 = `TimeModeInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `time_mode` | `TimeMode` | `0x3cbce0` |
```

### `L914–L922` — struct EndOfTurnInfoEvent

```rust
/// `EndOfTurnInfo` —— 线上键名 `"EndOfTurnInfo"`，逻辑编号 `49`。
///
/// serde 名字 = `EndOfTurnInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `end_of_turn_tick` | `u32` | `0x3cc060`（u32） |
/// | `time_mode` | `TimeMode` | `0x3cbce0` |
```

### `L925` — `struct EndOfTurnInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L930–L938` — struct SkinGraphicsRequestEvent

```rust
/// `SkinGraphicsRequest` —— 线上键名 `"SkinGraphicsRequest"`，逻辑编号 `50`。
///
/// serde 名字 = `SkinGraphicsRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
```

### `L941` — `struct SkinGraphicsRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L943` — `struct SkinGraphicsRequestEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L947–L955` — struct SkinGraphicsInfoEvent

```rust
/// `SkinGraphicsInfo` —— 线上键名 `"SkinGraphicsInfo"`，逻辑编号 `51`。
///
/// serde 名字 = `SkinGraphicsInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
```

### `L958` — `struct SkinGraphicsInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L960` — `struct SkinGraphicsInfoEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L964–L972` — struct FaceGraphicsRequestEvent

```rust
/// `FaceGraphicsRequest` —— 线上键名 `"FaceGraphicsRequest"`，逻辑编号 `52`。
///
/// serde 名字 = `FaceGraphicsRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
```

### `L975` — `struct FaceGraphicsRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L977` — `struct FaceGraphicsRequestEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L981–L989` — struct FaceGraphicsInfoEvent

```rust
/// `FaceGraphicsInfo` —— 线上键名 `"FaceGraphicsInfo"`，逻辑编号 `53`。
///
/// serde 名字 = `FaceGraphicsInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
```

### `L992` — `struct FaceGraphicsInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L994` — `struct FaceGraphicsInfoEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L998–L1006` — struct HatGraphicsRequestEvent

```rust
/// `HatGraphicsRequest` —— 线上键名 `"HatGraphicsRequest"`，逻辑编号 `54`。
///
/// serde 名字 = `HatGraphicsRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
```

### `L1009` — `struct HatGraphicsRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L1011` — `struct HatGraphicsRequestEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L1015–L1023` — struct HatGraphicsInfoEvent

```rust
/// `HatGraphicsInfo` —— 线上键名 `"HatGraphicsInfo"`，逻辑编号 `55`。
///
/// serde 名字 = `HatGraphicsInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `graphics_str` | `String` | `0x3cb250`（String） |
```

### `L1026` — `struct HatGraphicsInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L1028` — `struct HatGraphicsInfoEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L1032–L1040` — struct EntityEffectInfoEvent

```rust
/// `EntityEffectInfo` —— 线上键名 `"EntityEffectInfo"`，逻辑编号 `56`。
///
/// serde 名字 = `EntityEffectInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `effect_type` | `EffectType` | `0x3cb330` |
```

### `L1043` — `struct EntityEffectInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L1048–L1055` — struct TurnLimitInfoEvent

```rust
/// `TurnLimitInfo` —— 线上键名 `"TurnLimitInfo"`，逻辑编号 `57`。
///
/// serde 名字 = `TurnLimitInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `turn_limit` | `Option<u32>` | `0x3cc4b0`（Option<u32>） |
```

### `L1058` — `struct TurnLimitInfoEvent`

```rust
/// 单态 `0x3cc4b0`。
```

### `L1062–L1069` — struct TurnCountInfoEvent

```rust
/// `TurnCountInfo` —— 线上键名 `"TurnCountInfo"`，逻辑编号 `58`。
///
/// serde 名字 = `TurnCountInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `turn_count` | `u32` | `0x3cc060`（u32） |
```

### `L1072` — `struct TurnCountInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L1076–L1084` — struct NameRequestEvent

```rust
/// `NameRequest` —— 线上键名 `"NameRequest"`，逻辑编号 `59`。
///
/// serde 名字 = `NameRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `name` | `String` | `0x3cb250`（String） |
```

### `L1087` — `struct NameRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L1089` — `struct NameRequestEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L1093–L1101` — struct NameInfoEvent

```rust
/// `NameInfo` —— 线上键名 `"NameInfo"`，逻辑编号 `60`。
///
/// serde 名字 = `NameInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `name` | `String` | `0x3cb250`（String） |
```

### `L1104` — `struct NameInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L1106` — `struct NameInfoEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L1110–L1118` — struct ColorInfoEvent

```rust
/// `ColorInfo` —— 线上键名 `"ColorInfo"`，逻辑编号 `61`。
///
/// serde 名字 = `ColorInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `color` | `GraphwarColor` | `0x3cb9e0`（GraphwarColor） |
```

### `L1121` — `struct ColorInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L1123` — `struct ColorInfoEvent`

```rust
/// 单态 `0x3cb9e0`。
```

### `L1127–L1134` — struct GameInfoEvent

```rust
/// `GameInfo` —— 线上键名 `"GameInfo"`，逻辑编号 `62`。
///
/// serde 名字 = `GameInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `game_info` | `GameInfo` | `0x3cbdb0` |
```

### `L1137` — `struct GameInfoEvent`

```rust
/// 单态 `0x3cbdb0`。
```

### `L1141–L1144` — struct GameHeartbeatEvent

```rust
/// `GameHeartbeat` —— 线上键名 `"GameHeartbeat"`，逻辑编号 `63`。
///
/// serde 名字 = `GameHeartbeatEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
```

### `L1148–L1155` — struct GameRemovedEvent

```rust
/// `GameRemoved` —— 线上键名 `"GameRemoved"`，逻辑编号 `64`。
///
/// serde 名字 = `GameRemovedEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `game_address` | `SocketAddr` | `0x3cbab0` |
```

### `L1161–L1169` — struct VersionInfoEvent

```rust
/// `VersionInfo` —— 线上键名 `"VersionInfo"`，逻辑编号 `65`。
///
/// serde 名字 = `VersionInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `version` | `String` | `0x3cb250`（String） |
/// | `system` | `String` | `0x3cb250`（String） |
```

### `L1172` — `struct VersionInfoEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L1174` — `struct VersionInfoEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L1178–L1186` — struct RankRequestEvent

```rust
/// `RankRequest` —— 线上键名 `"RankRequest"`，逻辑编号 `66`。
///
/// serde 名字 = `RankRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `rank` | `Option<u32>` | `0x3cc4b0`（Option<u32>） |
```

### `L1189` — `struct RankRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L1191` — `struct RankRequestEvent`

```rust
/// 单态 `0x3cc4b0`。
```

### `L1195–L1203` — struct RankInfoEvent

```rust
/// `RankInfo` —— 线上键名 `"RankInfo"`，逻辑编号 `67`。
///
/// serde 名字 = `RankInfoEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `rank` | `Option<u32>` | `0x3cc4b0`（Option<u32>） |
```

### `L1206` — `struct RankInfoEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L1208` — `struct RankInfoEvent`

```rust
/// 单态 `0x3cc4b0`。
```

### `L1212–L1219` — struct LockRequestEvent

```rust
/// `LockRequest` —— 线上键名 `"LockRequest"`，逻辑编号 `68`。
///
/// serde 名字 = `LockRequestEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `lock` | `bool` | `0x3cbb80`（bool） |
```

### `L1222` — `struct LockRequestEvent`

```rust
/// 单态 `0x3cbb80`。
```

### `L1226–L1233` — struct LockInfoEvent

```rust
/// `LockInfo` —— 线上键名 `"LockInfo"`，逻辑编号 `69`。
///
/// serde 名字 = `LockInfoEvent`（derive 里 `serialize_struct` 的字面量），**1 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `lock` | `bool` | `0x3cbb80`（bool） |
```

### `L1236` — `struct LockInfoEvent`

```rust
/// 单态 `0x3cbb80`。
```

### `L1240–L1248` — struct ChatMessageRequestEvent

```rust
/// `ChatMessageRequest` —— 线上键名 `"ChatMessageRequest"`，逻辑编号 `70`。
///
/// serde 名字 = `ChatMessageRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `message` | `String` | `0x3cb250`（String） |
```

### `L1251` — `struct ChatMessageRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L1253` — `struct ChatMessageRequestEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L1257–L1265` — struct ChatMessageEvent

```rust
/// `ChatMessage` —— 线上键名 `"ChatMessage"`，逻辑编号 `71`。
///
/// serde 名字 = `ChatMessageEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `entity_id` | `u32` | `0x3cc060`（u32） |
/// | `message` | `String` | `0x3cb250`（String） |
```

### `L1268` — `struct ChatMessageEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L1270` — `struct ChatMessageEvent`

```rust
/// 单态 `0x3cb250`。
```

### `L1274–L1282` — struct BanConnectionRequestEvent

```rust
/// `BanConnectionRequest` —— 线上键名 `"BanConnectionRequest"`，逻辑编号 `72`。
///
/// serde 名字 = `BanConnectionRequestEvent`（derive 里 `serialize_struct` 的字面量），**2 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
///
/// | 字段 | 本文件类型 | `serialize_field` 单态 |
/// |---|---|---|
/// | `player_connection_id` | `u32` | `0x3cc060`（u32） |
/// | `leader_connection_id` | `u32` | `0x3cc060`（u32） |
```

### `L1285` — `struct BanConnectionRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L1287` — `struct BanConnectionRequestEvent`

```rust
/// 单态 `0x3cc060`。
```

### `L1291–L1294` — struct ClearBansRequestEvent

```rust
/// `ClearBansRequest` —— 线上键名 `"ClearBansRequest"`，逻辑编号 `73`。
///
/// serde 名字 = `ClearBansRequestEvent`（derive 里 `serialize_struct` 的字面量），**0 个字段**，顺序 = 线上键序。**观测**
/// （`tools/wire_fields.py --json` 的 `serialize_field` 序列；1717 真帧键序交叉核对，`docs/06-verification.md` (6-173.3)）。
```

### `L1298–L1300`

```rust
// ---------------------------------------------------------------------------
// 5. 主枚举 `GraphwarEvent`：74 个 newtype 变体
// ---------------------------------------------------------------------------
```

### `L1302–L1306` — enum GraphwarEvent

```rust
/// 主枚举由 74 个 newtype 变体组成。保留普通 Rust 枚举布局，使最大载荷
/// `GameInfo` 的字符串容量与其他变体的标签共用首字。ARM64 `0x4695b4`
/// 读取这个字，`0x4695c0` 翻转高位，`0x4695d0` 按符号选择编号或 62。
/// Linux 的 124 个字段位置见 `tests/event_layout_truth.rs`。
/// 不依赖 Rust 布局作为外部 ABI，传输和存盘均经 serde。
```

### `L1309` — `enum GraphwarEvent`

```rust
/// `0`
```

### `L1311` — `enum GraphwarEvent`

```rust
/// `1`
```

### `L1313` — `enum GraphwarEvent`

```rust
/// `2`
```

### `L1315` — `enum GraphwarEvent`

```rust
/// `3`
```

### `L1317` — `enum GraphwarEvent`

```rust
/// `4`
```

### `L1319` — `enum GraphwarEvent`

```rust
/// `5`
```

### `L1321` — `enum GraphwarEvent`

```rust
/// `6`
```

### `L1323` — `enum GraphwarEvent`

```rust
/// `7`
```

### `L1325` — `enum GraphwarEvent`

```rust
/// `8`
```

### `L1327` — `enum GraphwarEvent`

```rust
/// `9`
```

### `L1329` — `enum GraphwarEvent`

```rust
/// `10`
```

### `L1331` — `enum GraphwarEvent`

```rust
/// `11`
```

### `L1333` — `enum GraphwarEvent`

```rust
/// `12`
```

### `L1335` — `enum GraphwarEvent`

```rust
/// `13`
```

### `L1337` — `enum GraphwarEvent`

```rust
/// `14`
```

### `L1339` — `enum GraphwarEvent`

```rust
/// `15`
```

### `L1341` — `enum GraphwarEvent`

```rust
/// `16`
```

### `L1343` — `enum GraphwarEvent`

```rust
/// `17`
```

### `L1345` — `enum GraphwarEvent`

```rust
/// `18`
```

### `L1347` — `enum GraphwarEvent`

```rust
/// `19`
```

### `L1349` — `enum GraphwarEvent`

```rust
/// `20`
```

### `L1351` — `enum GraphwarEvent`

```rust
/// `21`
```

### `L1353` — `enum GraphwarEvent`

```rust
/// `22`
```

### `L1355` — `enum GraphwarEvent`

```rust
/// `23`
```

### `L1357` — `enum GraphwarEvent`

```rust
/// `24`
```

### `L1359` — `enum GraphwarEvent`

```rust
/// `25`
```

### `L1361` — `enum GraphwarEvent`

```rust
/// `26`
```

### `L1363` — `enum GraphwarEvent`

```rust
/// `27`
```

### `L1365` — `enum GraphwarEvent`

```rust
/// `28`
```

### `L1367` — `enum GraphwarEvent`

```rust
/// `29`
```

### `L1369` — `enum GraphwarEvent`

```rust
/// `30`
```

### `L1371` — `enum GraphwarEvent`

```rust
/// `31`
```

### `L1373` — `enum GraphwarEvent`

```rust
/// `32`
```

### `L1375` — `enum GraphwarEvent`

```rust
/// `33`
```

### `L1377` — `enum GraphwarEvent`

```rust
/// `34`
```

### `L1379` — `enum GraphwarEvent`

```rust
/// `35`
```

### `L1381` — `enum GraphwarEvent`

```rust
/// `36`
```

### `L1383` — `enum GraphwarEvent`

```rust
/// `37`
```

### `L1385` — `enum GraphwarEvent`

```rust
/// `38`
```

### `L1387` — `enum GraphwarEvent`

```rust
/// `39`
```

### `L1389` — `enum GraphwarEvent`

```rust
/// `40`
```

### `L1391` — `enum GraphwarEvent`

```rust
/// `41`
```

### `L1393` — `enum GraphwarEvent`

```rust
/// `42`
```

### `L1395` — `enum GraphwarEvent`

```rust
/// `43`
```

### `L1397` — `enum GraphwarEvent`

```rust
/// `44`
```

### `L1399` — `enum GraphwarEvent`

```rust
/// `45`
```

### `L1401` — `enum GraphwarEvent`

```rust
/// `46`
```

### `L1403` — `enum GraphwarEvent`

```rust
/// `47`
```

### `L1405` — `enum GraphwarEvent`

```rust
/// `48`
```

### `L1407` — `enum GraphwarEvent`

```rust
/// `49`
```

### `L1409` — `enum GraphwarEvent`

```rust
/// `50`
```

### `L1411` — `enum GraphwarEvent`

```rust
/// `51`
```

### `L1413` — `enum GraphwarEvent`

```rust
/// `52`
```

### `L1415` — `enum GraphwarEvent`

```rust
/// `53`
```

### `L1417` — `enum GraphwarEvent`

```rust
/// `54`
```

### `L1419` — `enum GraphwarEvent`

```rust
/// `55`
```

### `L1421` — `enum GraphwarEvent`

```rust
/// `56`
```

### `L1423` — `enum GraphwarEvent`

```rust
/// `57`
```

### `L1425` — `enum GraphwarEvent`

```rust
/// `58`
```

### `L1427` — `enum GraphwarEvent`

```rust
/// `59`
```

### `L1429` — `enum GraphwarEvent`

```rust
/// `60`
```

### `L1431` — `enum GraphwarEvent`

```rust
/// `61`
```

### `L1433` — `enum GraphwarEvent`

```rust
/// `62`
```

### `L1435` — `enum GraphwarEvent`

```rust
/// `63`
```

### `L1437` — `enum GraphwarEvent`

```rust
/// `64`
```

### `L1439` — `enum GraphwarEvent`

```rust
/// `65`
```

### `L1441` — `enum GraphwarEvent`

```rust
/// `66`
```

### `L1443` — `enum GraphwarEvent`

```rust
/// `67`
```

### `L1445` — `enum GraphwarEvent`

```rust
/// `68`
```

### `L1447` — `enum GraphwarEvent`

```rust
/// `69`
```

### `L1449` — `enum GraphwarEvent`

```rust
/// `70`
```

### `L1451` — `enum GraphwarEvent`

```rust
/// `71`
```

### `L1453` — `enum GraphwarEvent`

```rust
/// `72`
```

### `L1455` — `enum GraphwarEvent`

```rust
/// `73`
```

### `L1458–L1460` — impl GraphwarEvent

```rust
// ---------------------------------------------------------------------------
// 6. 三个手写方法（原版只有这三个是手写的；derive 的两个 impl 见上面的 `#[derive]`）
// ---------------------------------------------------------------------------
```

### `L1463–L1481` — fn serialize(&self) -> Option<Vec<u8>>
- Scope: `impl GraphwarEvent`

```rust
/// 〔观测〕Android ARM64 `0x46947c`，Linux `0x504500`。见验证 §113。
///
/// ```text
/// 0x46948c  mov x19,x0 ; mov x20,x8        ; x19 = &self, x20 = sret
/// 0x469494  bl __rust_no_alloc_shim_is_unstable_v2
/// 0x469498  mov w0,#0x80 ; mov w1,#0x1 ; bl __rust_alloc   ; ← Vec::with_capacity(128)
/// 0x4694a4  cbz x0, 0x46956c                                 ; alloc 失败 → handle_error(1,0x80)
/// 0x4694b0  stp x8(=128), x0(ptr), [sp] ; str xzr,[sp,#0x10] ; 栈上 Vec = (cap,ptr,len=0)
/// 0x4694bc  sub x1,x29,#0x8 ; mov x0,x19
/// 0x4694c4  bl 0x4695ac      ; = <GraphwarEvent as Serialize>::serialize（x1 = &mut Serializer）
/// 0x4694c8..0x4694e0  失败时先释放写入缓冲
/// 0x4694f8..0x469500  读 ErrorCode，仅向 sret 首字写空判别值
/// 0x469504..0x46953c  析构消息或 io::Error，释放 ErrorImpl (40, 8)
/// 0x469550..0x469568  成功时把栈上 Vec 三字拷进 sret
/// ```
///
/// Linux `0x504554` 处的 derive 调用返回错误时，`0x50457e` 释放缓冲，
/// `0x504594` 写首字，`0x5045d5` 释放错误对象。见 `tools/stream_buffer_oracle.py`
/// 的受控失败。〔推断〕用 `ok()` 表达这一丢弃行为。
```

### `L1486–L1489` — fn deserialize(bytes: &[u8]) -> Option<GraphwarEvent>
- Scope: `impl GraphwarEvent`

```rust
/// 〔观测〕Android `0x4691a4`、Linux `0x5041b0`。原版向 stdout 打印输入。
/// UTF-8 失败在 `0x46922c` 打印字节列表，JSON 失败在 `0x4692fc` 打印文本。
/// `0x469244` 和 `0x469318` 只写首字，Linux `0x3d8914..0x3d893f`
/// 直接传递整个 72 字节结果。〔推断〕取与帧层相同的 `Option`。
```

### `L1493` — `impl GraphwarEvent > fn deserialize(bytes: &[u8]) -> Option<GraphwarEvent>`

```rust
// 0x469220 → .rodata 0x17c634（`:1154`）；内层 `{:?}` 打在入参 byte slice 上
```

### `L1503` — `impl GraphwarEvent > fn deserialize(bytes: &[u8]) -> Option<GraphwarEvent>`

```rust
// 0x4692f0 → .rodata 0x18cc2c（`:1149`）；内层 `{}` 打在入参 &str 上
```

### `L1516–L1543` — fn make_new_connection_request_event() -> GraphwarEvent
- Scope: `impl GraphwarEvent`

```rust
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
```

### `L1552` — const NEW_CONNECTION_REQUEST_MAJOR: &str = "2.0"

```rust
/// `0x4693e4`/`0x4693e8`/`0x4693f4` 的三条立即数拼出来的第一个版本串（3 字节）。**观测**。
```

### `L1555` — const NEW_CONNECTION_REQUEST_MINOR: &str = "60"

```rust
/// `0x469410` `mov w9,#0x3036` 拼出来的第二个版本串（2 字节）。**观测**。
```

### `L1558–L1560` — mod tests

```rust
// ---------------------------------------------------------------------------
// 7. 单测（回归保护，不是复原证据 —— `AGENTS.md` §0.2）
// ---------------------------------------------------------------------------
```

### `L1568` — `mod tests > fn tag_words_and_layout_are_the_immediates_from_0x4693c0_and_0x4691a4()`

```rust
// 0x46941c/0x46942c 的常量首字
```

### `L1570` — inline: `assert_eq!(TAG_NEW_CONNECTION_REQUEST & 0xffff_ffff, 4);`

```rust
// = Event::NewConnectionRequest
```

### `L1571` — `mod tests > fn tag_words_and_layout_are_the_immediates_from_0x4693c0_and_0x4691a4()`

```rust
// 0x469244 / 0x469318 的哨兵
```

### `L1573` — inline: `assert_eq!(TAG_INVALID & 0xffff_ffff, 74);`

```rust
// = 变体数 ⇒ 落在 0..=73 之外
```

### `L1575` — `mod tests > fn tag_words_and_layout_are_the_immediates_from_0x4693c0_and_0x4691a4()`

```rust
// 0x469334..0x469350 逐字拷 0x48 字节
```

### `L1584` — `mod tests > fn tag_words_and_layout_are_the_immediates_from_0x4693c0_and_0x4691a4()`

```rust
// 0x469498 mov w0,#0x80
```

### `L1607` — `mod tests > fn make_new_connection_request_event_fills_the_two_heap_strings_from_immediates()`

```rust
// 0x4693e8 mov w9,#0x2e32 = '2','.'  + 0x4693e4 mov w8,#0x30 = '0'
```

### `L1610` — `mod tests > fn make_new_connection_request_event_fills_the_two_heap_strings_from_immediates()`

```rust
// cap/len 是两个串各自分配时的字节数（0x4693d4 alloc(3) / 0x4693fc alloc(2)）
```

### `L1613` — inline: `assert_eq!(p.major_version.capacity(), 3);`

```rust
// 精确分配，无余量
```

### `L1619` — `mod tests > fn deserialize_failure_lines_are_1149_for_json_and_1154_for_utf8()`

```rust
// 0x4692f0 → .rodata 0x18cc2c（:1149）；0x469220 → .rodata 0x17c634（:1154）
```

### `L1628–L1629` — `mod tests > fn deserialize_failure_lines_are_1149_for_json_and_1154_for_utf8()`

```rust
// 两条臂共用的内层串：`.rodata 0x180e61` 的长度前缀 `0x16` = 22，
// 正好是 `{}` **之前**那截 "Failed to deserialize "（22 字符），`{}.` 另占 3 字节
```
