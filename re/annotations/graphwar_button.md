# Reverse-Engineering Annotations: `src/graphwar_button.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_button.rs`)
- **Current location**: `src/graphwar_button.rs`
- **Migrated comment lines**: 261 full-line comments (161 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L131`

```rust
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
```

### `L619–L621`

```rust
//! Linux 0x4e3e00..0x4e43ff、0x4ef390..0x4ef85b。原版的两个属性直接保留为
//! GString。每个 FnMut 单独格式化一次，空订阅表不创建 Rust 字符串。
//! 对照 tools/graphwar_button_oracle.py。时刻的源码类型按 Option<Instant> 推断。
```

## Item & Inline Reverse-Engineering Comments

### `L133–L135` — struct OrigFn

```rust
/// 原版函数表的一行。
///
/// 地址一律 **ELF 虚地址**（`objdump` 口径）；Ghidra/REA 地址 = 本值 + `0x100000`。
```

### `L138` — `struct OrigFn`

```rust
/// 源码级名字（`GraphwarButton::x` 或 `<GraphwarButton as IButton>::x`）。
```

### `L140` — `struct OrigFn`

```rust
/// x86-64 2.0.60 的 ELF 虚地址。
```

### `L142` — `struct OrigFn`

```rust
/// 函数体字节数（相邻 `funcstart` 之差）。
```

### `L144–L147` — `struct OrigFn`

```rust
/// 该函数引用的 `src/graphwar_button.rs` panic 锚（`line:col`）。
///
/// 这 6 个方法**一个都没有** —— 它们没有 panic 点，这正是
/// `name_to_addr.tsv` 无法把它们钉住的原因。
```

### `L149` — `struct OrigFn`

```rust
/// 定名依据（一条一句，可复核）。
```

### `L153` — const ORIG_FUNCS: &[OrigFn] = &[

```rust
/// **本模块 6 个游戏方法**：名字 = arm64 2.0.60 `.symtab`；地址 = x86 `objdump`。
```

### `L199` — fn orig_fn(vaddr: u32) -> Option<&'static OrigFn>

```rust
/// 按地址查 [`ORIG_FUNCS`]。
```

### `L204` — struct ArmSym

```rust
/// 同版本 arm64 2.0.60 `.symtab` 里属于本模块的条目（**只用于定名**）。
```

### `L207` — `struct ArmSym`

```rust
/// demangle 后的完整符号名。
```

### `L209` — `struct ArmSym`

```rust
/// arm64 虚地址（**不是** x86 地址）。
```

### `L211` — `struct ArmSym`

```rust
/// arm64 函数体字节数。
```

### `L215` — const ARM64_SYMS: &[ArmSym] = &[

```rust
/// 本模块在 arm64 2.0.60 里的符号：3 个游戏方法 + 3 个虚函数 + 注册数据。
```

### `L259` — fn arm_sym(name: &str) -> Option<&'static ArmSym>

```rust
/// 按名字查 [`ARM64_SYMS`]（后缀匹配，便于写短名）。
```

### `L264–L266` — const TRAIT_IMPLS: &[&str] = &[

```rust
/// `GraphwarButton` 实现的 gdext trait。
///
/// 依据：`docs/02-module-map.md` §18.3 A 表的最后一列 + arm64 符号路径逐条相符。
```

### `L275` — const CLASS: &str = "GraphwarButton"

```rust
/// 类名（Godot 侧注册名）。
```

### `L278` — const CLASS_NAME_VADDR: u32 = 0x1c40dc

```rust
/// `.rodata` 中 `"GraphwarButton"` 的地址（14 字节，`lea` 立即数逐条量到）。
```

### `L281` — const CLASS_NAME_FNS: &[u32] = &[0x4ff890, 0x500430]

```rust
/// 返回类名 `&str` 的两个小函数（55 / 64 字节，体内 `lea 0x1c40dc` + `len 14`）。
```

### `L284–L287` — const SRC_ANCHORS: &[(&str, u32, u32, &[u32])] = &[

```rust
/// 本模块的 3 个 panic 锚：`(源码位置, line, col, 引用它的 x86 函数)`。
///
/// **x86 与 arm64 取值完全相同** —— `core::panic::Location` 是编译期常量，
/// 与指令集无关。只有 gdext 样板引用它们，游戏侧 6 个方法一个都不引用。
```

### `L299–L302` — const NAME_BRIDGE_CONFLICTS: &[(&str, u32, &str)] = &[

```rust
/// `fixtures/name_to_addr.tsv` 里本模块 `歧义` 候选，**逐条被反汇编否掉**。
///
/// 三元组 = `(方法名, 候选地址, 否掉的理由)`。判据都是「该候选函数体引用的
/// panic 锚属于**别的源文件**」⇒ 它不可能是 `src/graphwar_button.rs` 里的方法。
```

### `L336–L337` — const NANOS_PER_SEC: u32 = 1_000_000_000

```rust
/// 1 秒 = `1_000_000_000` ns。二进制里的立即数是 `0x3b9aca00`
/// （`0x4e3e8e` / `0x4e42c9` / `0x4e42d7` / `0x4ef6aa` / `0x4ef6e9` 五处）。
```

### `L340` — const LONG_PRESS_HOLD_NANOS: u32 = 0x1dcd_6500

```rust
/// `0x4e3e95`/`0x4e3e9d` 的初始时长。六个方法中不以此值决定是否触发。
```

### `L343–L344` — struct Stamp

```rust
/// 纯数据对拍用的时刻。1e9 与本机 Option<Instant>::None 的纳秒编码相符。
/// 对拍时只复现观察到的字节，不读取 None 中无效的秒字段。
```

### `L347` — `struct Stamp`

```rust
/// 秒（`[+0x60]`，x86 上是 `mov qword`）。
```

### `L349` — `struct Stamp`

```rust
/// 纳秒（`[+0x68]`，x86 上是 `mov dword`）。
```

### `L354` — const RELEASED_NANOS: u32 = NANOS_PER_SEC
- Scope: `impl Stamp`

```rust
/// 哨兵值：`nanos = 1e9`（`0x3b9aca00`）。
```

### `L357` — const NONE: Stamp = Stamp
- Scope: `impl Stamp`

```rust
/// 初始值（`init` 写进 `[self+0x68]` 的那个）。
```

### `L363` — fn now(secs: u64, nanos: u32) -> Stamp
- Scope: `impl Stamp`

```rust
/// 记录一次 `Instant::now()`（`button_down` 的 `0x4ef3a3`/`0x4ef3a7`）。
```

### `L368` — fn is_pressed(self) -> bool
- Scope: `impl Stamp`

```rust
/// 是否处于「按着」状态（`cmp dword [r+0x68],0x3b9aca00` 的否定）。
```

### `L373` — fn released(self) -> Stamp
- Scope: `impl Stamp`

```rust
/// 释放：**只改 nanos**（`0x4ef6aa` / `0x4e42d7` 都是 `mov dword`，secs 不动）。
```

### `L382–L384` — struct SignalLink

```rust
/// 一条 `connect(signal, Callable::from_object_method(self, method))`。
///
/// 原版里 `signal` 与 `method` 是**同一个 **`&str`（同一 `.rodata` 地址）。
```

### `L387` — `struct SignalLink`

```rust
/// 名字（既是信号名，也是被连的方法名）。
```

### `L389` — `struct SignalLink`

```rust
/// `.rodata` 地址。
```

### `L391` — `struct SignalLink`

```rust
/// 长度（自校验：`vaddr` 处正好这么多字节）。
```

### `L395–L398` — const SIGNAL_LINKS: &[SignalLink] = &[

```rust
/// `ready` 里连的 3 条信号（**观测**，顺序即指令顺序）。
///
/// 三个 `lea` 在 `0x4e3f4e`/`0x4e3fc7`/`0x4e4040`，长度立即数在
/// `0x4e3f5d`/`0x4e3fd6`/`0x4e404f`。
```

### `L417` — const NODE_ANIMATION_RECT: &str = "AnimationRect"

```rust
/// `ready` 里按名字找的**节点名**（`lea` 在 `0x4e410d`）。
```

### `L420` — const NODE_ANIMATION_RECT_VADDR: u32 = 0x1c4273

```rust
/// 节点名的 `.rodata` 地址（13 字节）。
```

### `L423` — struct Property

```rust
/// 一个导出的属性（gdext `#[var]`），带 getter/setter 名与它们的**分派入口**。
```

### `L426` — `struct Property`

```rust
/// 属性名。
```

### `L428` — `struct Property`

```rust
/// 属性名 `.rodata` 地址。
```

### `L430` — `struct Property`

```rust
/// getter 名。
```

### `L432` — `struct Property`

```rust
/// setter 名。
```

### `L434` — `struct Property`

```rust
/// getter 的两个分派入口（ptrcall / varcall）。
```

### `L436` — `struct Property`

```rust
/// setter 的两个分派入口（ptrcall / varcall）。
```

### `L440` — const PROPERTIES: &[Property] = &[

```rust
/// 两个导出属性（`0x4e4ac0` 的 24 个 `(str,len)` 立即数逐对还原）。
```

### `L460` — fn property(name: &str) -> Option<&'static Property>

```rust
/// 按名字查 [`PROPERTIES`]。
```

### `L465` — const FN_REGISTER_EXPORTS: u32 = 0x4e4ac0

```rust
/// 属性表构造器（`__register_exports` 的位置）：640 B。
```

### `L468` — const FN_NAME_DISPATCH: u32 = 0x5009f0

```rust
/// 3 个信号方法名的分派器：368 B（长度关 + 前 8 字节立即数比较）。
```

### `L471` — const OFF_LONG_PRESS_TEXT: u32 = 0x90

```rust
/// `long_press_input_text` 字段偏移（`process` 的 `lea rbx,[rdi+0x90]`）。
```

### `L474` — const OFF_INPUT_TEXT: u32 = 0x88

```rust
/// `input_text` 字段偏移（`pressed` 里的 `add r?,0x88`）。
```

### `L477` — const OFF_SUBSCRIBERS: (u32, u32) = (0x40, 0x48)

```rust
/// 订阅者 `Vec` 的 `(指针, 长度)` 偏移（`[r+0x40]` / `[r+0x48]`）。
```

### `L480` — const OFF_ANIMATION_RECT_TAG: u32 = 0x00

```rust
/// `ready` 写入的 `Option<Gd<ColorRect>>`（0x4e4122..0x4e412f）。
```

### `L483` — const OFF_ANIMATION_TAG: u32 = 0x18

```rust
/// `Option<Gd<GraphwarLongPressAnimation>>` 的判别位偏移（`cmp dword [r+0x18],1`）。
```

### `L486` — const OFF_PRESS_STAMP: u32 = 0x60

```rust
/// `Instant` 的偏移（`+0x60` secs / `+0x68` nanos）。
```

### `L489` — const OFF_HOLD_DURATION: u32 = 0x50

```rust
/// `Duration`（构造时长）的偏移（`+0x50` secs / `+0x58` nanos）。
```

### `L492–L495` — enum Effect

```rust
/// 一次按下/抬起会产生的可观察效果。
///
/// 刻意写成**纯数据**：原版的动作都是「写自己的字段 + 写动画节点的字段 +
/// 请求重绘」，交给 Godot 的那部分（`bind_mut`/`queue_redraw`）只作为**意图**出现。
```

### `L498` — `enum Effect`

```rust
/// `[self+0x60..0x68] = now`（`0x4ef3a3`）。
```

### `L500` — `enum Effect`

```rust
/// `[lpa+0x18..0x20] = now`（`0x4ef3e8`）。
```

### `L502` — `enum Effect`

```rust
/// `[lpa+0x20] = 1e9`（`0x4ef6e9`）。
```

### `L504–L505` — `enum Effect`

```rust
/// `base_mut()` 之后的一次重绘请求（arm64 侧内联成
/// `CanvasItem::queue_redraw`，`0x4484fc`）。
```

### `L509` — struct ButtonState

```rust
/// 供无引擎测试对拍的状态投影。正式节点直接持有 GString 和 Option<Instant>。
```

### `L512` — `struct ButtonState`

```rust
/// `[self+0x18]`：是否已经拿到动画节点（arm64 上是 `Some(Gd<…>)`）。
```

### `L514` — `struct ButtonState`

```rust
/// `[self+0x60..0x68]`：最近一次按下时刻。
```

### `L516` — `struct ButtonState`

```rust
/// `[self+0x50..0x58]`：初始时长（`Duration`，装着 [`LONG_PRESS_HOLD_NANOS`]）。
```

### `L518` — `struct ButtonState`

```rust
/// `[self+0x88]`。
```

### `L520` — `struct ButtonState`

```rust
/// `[self+0x90]`。
```

### `L522` — `struct ButtonState`

```rust
/// `[self+0x40..0x48]`：订阅者个数（原版是 `Vec<Box<dyn FnMut(&str)>>`）。
```

### `L527` — fn new() -> ButtonState
- Scope: `impl ButtonState`

```rust
/// `init`（`0x4e3e00`）写出的状态，逐字段对应 §4 那张表。
```

### `L542–L546` — fn button_down(&mut self, now: Stamp, again: Stamp) -> Vec<Effect>
- Scope: `impl ButtonState`

```rust
/// `button_down`（`0x4ef390`）：**先**记时间，**再**看有没有动画节点。
///
/// `now` = 写进 `[self+0x60..0x68]` 的那次 `Instant::now()`；
/// `again` = 写进动画节点 `[lpa+0x18..0x20]` 的**第二次** `Instant::now()`
/// （原版真的调了两次，`0x4ef39d` 与 `0x4ef3e2`）。
```

### `L551` — fn button_down_with_clock(&mut self, now: Stamp, again: impl FnOnce() -> Stamp) -> Vec<Eff...
- Scope: `impl ButtonState`

```rust
/// 第一处读时钟无条件发生，第二处读时钟仅发生在动画句柄存在的分支。
```

### `L562–L565` — fn button_up(&mut self) -> Vec<Effect>
- Scope: `impl ButtonState`

```rust
/// `button_up`（`0x4ef6a0`）：把两处 nanos 写成哨兵，再请求重绘。
///
/// 对 `self` 的那次写**在**判别之前（`0x4ef6aa` `jne` 之前），
/// 所以即使没接动画节点，`[self+0x68]` 也会变成 1e9。
```

### `L576–L580` — fn process(&mut self) -> Option<&str>
- Scope: `impl ButtonState`

```rust
/// `process`（`0x4e42a0`）：长按文本的**一次性**派发。
///
/// 返回 `Some(text)` 表示这一帧应把 `text` 交给每个订阅者；
/// 状态在返回前已经改成「已释放」（`0x4e42d7` 在派发之前）。
/// 判定顺序**逐条照抄**原版：文本空 → 已释放 → 置哨兵 → 无订阅者。
```

### `L595` — fn pressed(&self) -> &str
- Scope: `impl ButtonState`

```rust
/// `pressed`（`0x4ef560`）：把 `input_text` 交给每个订阅者，**不改**状态。
```

### `L600–L603` — fn ready_plan() -> (&'static [SignalLink], &'static str)
- Scope: `impl ButtonState`

```rust
/// `ready`（`0x4e3f20`）要做的事，用纯数据表达：
/// 3 条 `connect` + 1 次按名找节点 + 1 次 cast。
///
/// 返回 `(信号表, 节点名)`；真正调 Godot 的地方不在这里（见 §5）。
```

### `L616` — mod node_class

```rust
// ===========================================================================
```

### `L674–L675` — fn add_pressed_callback(&mut self, cb: Box<dyn FnMut(&str)>)
- Scope: `mod node_class > impl GraphwarButton`

```rust
/// Windows 2.0.60 COFF 真名，RVA 0x30a60。0x30a72..0x30a9c 向 +0x38 的
/// Vec 追加两个机器字。Linux 同形内联见 0x3a38ab 与 0x3f0390。
```

### `L716` — fn process(&mut self, _delta: f64)
- Scope: `mod node_class > impl IButton for GraphwarButton`

```rust
// 0x4e42bb..0x4e42df。空文本保留按压状态，否则先释放，再看表长。
```

### `L724` — inline: `callback(&self.long_press_input_text.to_string());`

```rust
// 0x4e434f / 0x4e4370
```

### `L749` — inline: `self.pressed_at = Some(Instant::now());`

```rust
// 0x4ef39d
```

### `L751` — inline: `let mut animation = animation.bind_mut();`

```rust
// 0x4ef3c0
```

### `L752` — inline: `animation.begin_press(Instant::now());`

```rust
// 0x4ef3e2
```

### `L753` — inline: `animation.base_mut().queue_redraw();`

```rust
// 0x4ef417
```

### `L762` — inline: `callback(&self.input_text.to_string());`

```rust
// 0x4ef5ef / 0x4ef610
```

### `L777` — inline: `self.pressed_at = None;`

```rust
// 0x4ef6aa
```

### `L780` — inline: `animation.release();`

```rust
// 0x4ef6e9
```

### `L781` — inline: `animation.base_mut().queue_redraw();`

```rust
// 0x4ef714
```

### `L794` — fn ready_connects_exactly_the_three_original_signals()
- Scope: `mod node_class > mod tests`

```rust
/// `ready` 连的必须是原版那 3 条，且信号名 = 处理函数名（同一个 `&str`）。
```

### `L800` — `mod node_class > mod tests > fn ready_connects_exactly_the_three_original_signals()`

```rust
// 原版是"信号名与处理函数名同一地址"⇒ 名字相同。
```

### `L805–L806` — fn custom_signals_do_not_shadow_base_class_signals()
- Scope: `mod node_class > mod tests`

```rust
/// 自造信号**不能**用基类已有的信号名（`BaseButton` 有 `pressed`/`button_up`/
/// `button_down`/`toggled`）⇒ 本条同时锁住"我们加了哪两个"。
```

### `L818` — fn initial_state_matches_the_original_init()
- Scope: `mod node_class > mod tests`

```rust
/// 初始状态 = `init`（`0x4e3e00`）写出来的那 7 个值。
```

### `L830` — fn button_trace_consumes_long_press_once()
- Scope: `mod node_class > mod tests`

```rust
/// 无引擎时检查对拍模型的单次派发。实际节点另跑 tools/function_button_live.py。
```

### `L835` — `mod node_class > mod tests > fn button_trace_consumes_long_press_once()`

```rust
// 原版 `process` 的第 4 步是"无订阅者就返回"（`+0x48` 当长度）⇒ 先得有 1 个。
```

### `L838` — `mod node_class > mod tests > fn button_trace_consumes_long_press_once()`

```rust
// 还没按下 ⇒ 不发。
```

### `L845` — `mod node_class > mod tests > fn button_trace_consumes_long_press_once()`

```rust
// 一次性：第二次已经是哨兵。
```

### `L850` — fn a_fresh_elapsed_stamp_is_always_pressed()
- Scope: `mod node_class > mod tests`

```rust
/// `Stamp` 的哨兵语义：`elapsed()` 的 nanos 永远 < 1e9，所以「按着」判定永假不了。
```

### `L859` — fn join_text_uses_pipe_and_handles_empty()
- Scope: `mod node_class > mod tests`

```rust
/// `join_text` 的分隔符与空表行为（验收脚本按 `|` 切串）。
```
