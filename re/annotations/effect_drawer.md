# Reverse-Engineering Annotations: `src/effect_drawer.rs`

- **Baseline source**: `master @ 670cee9f` (`src/effect_drawer.rs`)
- **Current location**: `src/effect_drawer.rs`
- **Migrated comment lines**: 380 full-line comments (189 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L6`

```rust
//! 原版 `EffectDrawer`。Linux 的 `ready`、两个闭包、`process`、构造器、积分与
//! 障碍采样由 `tools/effect_drawer_oracle.py` 串联执行。明确字段见
//! `fixtures/effect_drawer_truth.jsonl` 及 `docs/06-verification.md` §34。
//! `EffectData` 是一组粒子，`Particle` 是组内元素的暂名。
//! 独立单粒子预览和旧几何探针保留在诊断入口，实机走组构造与绘制。
//!
```

### `L8–L102`

```rust
//! # 1. 函数清单（2.0.60 两侧都有物证）
//!
//! x86 是 strip 的，名字来自 **arm64 2.0.60 的 `.symtab`**（`readelf -sW` 全量）：
//!
//! | 原版符号（arm64） | arm64 vaddr / size | x86 vaddr（本模块引用） | 档位 |
//! |---|---|---|---|
//! | `EffectData::new` | `0x44486c` / 1216 | `0x4ea690` | 观测入口，受控随机输入下逐位对照 |
//! | `EffectDrawer::step_effect` | `0x444d2c` / 992 | **`0x4eb450`** | 观测（4 条常量对拍，见 §3） |
//! | `EffectDrawer::draw` | `0x43c578` / 3356 | **`0x4e1520`**（`0x4e1520..=0x4e25af`） | 观测 |
//! | `EffectDrawer::ready` | `0x43d294` / 1204 | **`0x4e25b0`**（`0x4e25b0..=0x4e2a2f`） | 观测 |
//! | `ready::{{closure}}`（`tick_event`） | `0x43d930` / 708 | **`0x4e2a30`**（`0x4e2a30..=0x4e2d4f`） | 观测 |
//! | `ready::{{closure}}`（`effect_info_event`） | `0x43d748` / 488 | **`0x4e2d50`**（`0x4e2d50..=0x4e2f7f`） | 观测 |
//! | `EffectDrawer::process` | `0x43dbf4` / 3004 | **`0x4e2f80`**（`0x4e2f80..=0x4e3acf`） | 观测 |
//!
//! `fixtures/name_to_addr.tsv` 里 `effect_drawer` 有 3 行同名的 `ready`——那不是
//! 三个 `ready` 方法，而是 `ready` **本体 + 它注册的两个闭包**（桥表把
//! `{{closure}}` 后缀剥掉了）：arm64 `.symtab` 明确给出
//! `ready`(1204) + `ready::{{closure}}`(488) + `ready::{{closure}}`(708)。
//!
//! # 2. 它画什么（`draw`，x86 `0x4e1520`）
//!
//! 原版无客户端时不发图元。有客户端时先读取实时队伍总览并设置变换，再读本帧时钟。
//! 七分支的逐位实参见 `tools/effect_draw_oracle.py` 和 `fixtures/effect_draw_truth.jsonl`。
//!
//! | 原语 | 调用点 | 档位 |
//! |---|---|---|
//! | `draw_set_transform(pos = size/2, rot = 0, scale = (±W/50, −W/50))` | `0x4e17c0` | 观测 |
//! | `draw_circle` ×4 | `0x4e1a23` `0x4e1ef2` `0x4e1fd2` `0x4e2313` | 观测 |
//! | `draw_polygon` ×1 | `0x4e1d8f` | 观测 |
//! | `draw_line` ×2 | `0x4e2104` `0x4e2234` | 观测 |
//!
//! **不含** `draw_texture_rect`（士兵贴图 / 脸 / 帽子）与 `draw_arc`（准备圈）——
//! 全 `.text` 扫描里本函数对这两者的调用点数 = 0，它们分别是
//! `entity_drawer`（`0x4b2890` / `0x4e5400`）与 `0x4b2890` 的事。
//!
//! 相位字节 `[elem+0x28]` 经 `.rodata` 跳表 `0x1c3b8c`（`movsxd rax,[r13+rax*4];
//! add rax,r13; jmp rax` @ `0x4e1932`）分发到 **7 个 case**（表项 0..=6 都落在
//! 本函数体内；7 项以后落到别的函数，说明枚举只有 7 个值）：
//!
//! | 相位 | case 入口 | 图元 | 半径 | 颜色 | 证据 |
//! |---|---|---|---|---|---|
//! | 0 | `0x4e1950` | `draw_circle` | 0.05 | (0.6, 0.2, 0.1)，α 从 0.9 淡出 | `0x4e19e1..0x4e1a23` |
//! | 1 | `0x4e1a30` | `draw_polygon` | — | 顶点 (1,0.8,0)，底角 (1,0.3,0)，α 从 0.9 淡出 | `0x4e1ab8..0x4e1d8f` |
//! | 2 | `0x4e1e20` | `draw_circle` | 0.06 | (0.7, 0, 0)，α 从 0.7 淡出 | `0x4e1eb1..0x4e1ef2` |
//! | 3 | `0x4e1f00` | `draw_circle` | 0.06 | 同 2 | `0x4e1f91..0x4e1fd2` |
//! | 4 | `0x4e1fe0` | `draw_line` | — | (0.9, 0.6, 0.1)，α 取决于到组中心的距离 | `0x4e20c9..0x4e2104` |
//! | 5 | `0x4e2110` | `draw_line` | — | 同 4 | `0x4e21f9..0x4e2234` |
//! | 6 | `0x4e2240` | `draw_circle` | 0.06 | (0.1, 0.1, 0.1)，α 从 0.7 淡出 | `0x4e22d1..0x4e2313` |
//!
//! 圆 / 线的 `filled = true`、`width = -1.0`、`antialiased = false`；
//! 线的宽度参数 `xmm4 = -1.0`（槽 `0x1b9d08`）。
//!
//! # 3. 时长与时间单位（**本轮最硬的新结论**）
//!
//! 特效**不用毫秒、不用秒，用 u32 tick**，而且 tick 与秒的换算是 **60 tick = 1 秒**：
//!
//! | 量 | 值 | 证据 |
//! |---|---|---|
//! | tick/秒 | `60.0f64`（槽 `0x19f918`） | `mulsd` @ `0x4eb481`（`step_effect`）、`0x4eb5b4` |
//! | 固定子步长 | `1/600 s`（`0x3f5b4e81b4e81b4f`，槽 `0x19ed20`/`0x19ed28`/`0x19f9f0`） | `mulpd` @ `0x4eb56f`、`mulsd` @ `0x4eb69e`；**全二进制只有 `step_effect` 用这个常量** |
//! | 相位推进量 | `0x258` = **600 tick** | `add wN,wN,#0x258` @ arm64 `0x444da4`/`0x444e44`/`0x444f84`/`0x444fc4`/`0x4450d4`；x86 `add eax,0x258` @ `0x4eb42a`/`0x4eb530` 等 |
//! | tick 事件里的 delta | `1/60 s`（`f64 0.016666666666666666`，槽 `0x19f2a8`） | `0x4e2a30`（`tick_event` 闭包）引用它，然后调 `step_effect` |
//! | 元素字段 | `+0x20` = `start_tick: u32`、`+0x24` = `duration_ticks: u32` | `0x4e1950`：`ecx=[elem+0x20]; eax=[elem+0x24]; edx=eax+ecx; cmp edx,r15d`（`r15d` = 当前 tick，`[rax+0x58]`） |
//!
//! 绘制按粒子 `T+D >= now` 判活，组级回收另有期限。相位 2 和 5 转换时
//! 将 T 加 600。原版 Death/Ash 的组期限为起点加 670，粒子上限为起点加 668。
//!
//! # 4. `ready` / `process`（生命周期接线）
//!
//! `ready` 先尝试缓存障碍和时钟 Rc，再注册两个捕获 Gd 的 24 B 闭包。
//!
//! ```text
//! 0x4e2802  lea rsi,[0x1c4225]  mov edx,0x11  ; "effect_info_event"（17 字节）
//! 0x4e2809  lea r8,[0x95fb50]                 ; 该闭包的 vtable
//! 0x4e281b  call *0x9bb030                    ; GraphwarBackend::subscribe_to_event
//! 0x4e2893  lea rsi,[0x1c4236]  mov edx,0xa   ; "tick_event"（10 字节）
//! 0x4e289a  lea r8,[0x95fb78]                 ; 另一个 vtable
//! 0x4e28ac  call *0x9bb030
//! ```
//!
//! 两张 vtable 的实参函数指针（`.rela.dyn` 的 `R_X86_64_RELATIVE` addend）：
//! `0x95fb70 → 0x4e2d50`（`effect_info_event` 处理）、`0x95fb98 → 0x4e2a30`
//! （`tick_event` 处理 → 调 `step_effect`）。**观测**。
//!
//! `process`（`0x4e2f80`）刷新两个 Rc，取第 14 个模块的记录。
//! `0x3cb080` 在到达起始 tick 时创建组并快进，删除待处理 ID。
//! `0x4e346f` 比较时钟 Rc+0x40 与 1e9（Option<Instant> 的空标记），
//! 只在未暂停时经 `0x444200` 回收组。`0x4e35ec` 总是请求重新绘制。
//! `0x4e3667` 才是耗时阈值比较，`0x19fdc0` 为 `0.005 f64`。
//!
//! # 5. 证据边界
//!
//! 随机数只对齐给定输入，现场种子、跨组遍历顺序、元素尾部 7 字节含义未知。
//! 组字段和单粒子字段分开验证。组内图元几何的证据见 particles 实现。
//! 原版单文件，不另设 particles/runtime 源文件。
```

### `L687–L693`

```rust
//! 原版 Control。场景内的绘制器在子节点 ready 时查找根节点，缓存模块，
//! 向后端注册两个各自只捕获绘制器的闭包。process 再查当前客户端。
//! `spawn_effect`、`receive_at`、`step` 和自定义信号只服务独立诊断。
//!
//! 对照覆盖七相位、整帧变换与客户端缺席，详见 `docs/06-verification.md` §35。
//! 通过 `client/tools/draw_classes_check.gd` 在独立节点检查引擎调用。
//! 只有独立诊断入口接受手动时钟和 Y 轴朝向。
```

### `L1243–L1250`

```rust
//! T108：`EffectDrawer::step_effect`（linux `0x4eb450` / arm64 `0x444d2c`）的边界与分支。
//!
//! 期望值来源 = **反汇编读出的立即数/分支**（不是"我方输出"）：
//!  * `0x4eb4c2 add edx,0x258` ⇒ 相位推进 **600** tick
//!  * `0x4eb4bb mov ecx,0x5b` + `bt ecx,edx` ⇒ 终态相位 = 位图 `0x5b` = `{0,1,3,4,6}`
//!  * `0x4eb4e7 cmp edx,2` + `0x4eb4f6 mov byte [..],3` ⇒ 相位 **2 → 3**
//!  * `0x4eb507 mov byte [..],6` ⇒ 其余可推进相位 **→ 6**
//!  * `0x19f918` = `60.0`（`mulsd` @ `0x4eb481`）、`0x19ed20`/`0x19f9f0` = `1/600`（`mulpd` @ `0x4eb56f`）
```

### `L1348–L1349`

```rust
//! Linux `0x4ea690` / Windows `0xc7400` 的 56 字节组和 48 字节粒子。
//! 对照保留平台的三角函数入口。种子、组的遍历顺序和未读尾字节未知。
```

### `L1725–L1726`

```rust
//! Linux EffectDrawer 的 HashMap 与两个模块缓存。Vec<u32> 位于 Base 之前，
//! 修饰节点的 Godot 句柄不参与客户端持有的模块借用。
```

## Item & Inline Reverse-Engineering Comments

### `L104–L106`

```rust
// ---------------------------------------------------------------------------
// 地址表
// ---------------------------------------------------------------------------
```

### `L108` — const DRAW_VADDR: u64 = 0x4e1520

```rust
/// `EffectDrawer::draw` 的 x86 虚地址（Ghidra = `0x5e1520`）。体长 `0x1090`。
```

### `L110` — const READY_VADDR: u64 = 0x4e25b0

```rust
/// `EffectDrawer::ready` 的 x86 虚地址（Ghidra = `0x5e25b0`）。体长 `0x480`。
```

### `L112` — const TICK_CLOSURE_VADDR: u64 = 0x4e2a30

```rust
/// `tick_event` 闭包（`ready::{{closure}}`，arm64 `0x43d930`）。体长 `0x320`。
```

### `L114` — const INFO_CLOSURE_VADDR: u64 = 0x4e2d50

```rust
/// `effect_info_event` 闭包（`ready::{{closure}}`，arm64 `0x43d748`）。体长 `0x230`。
```

### `L116` — const PROCESS_VADDR: u64 = 0x4e2f80

```rust
/// `EffectDrawer::process` 的 x86 虚地址（Ghidra = `0x5e2f80`）。体长 `0xb50`。
```

### `L118–L119` — const STEP_EFFECT_VADDR: u64 = 0x4eb450

```rust
/// `EffectDrawer::step_effect` 的 x86 虚地址（Ghidra = `0x5eb450`）。
/// Ghidra 把它的跳表分支切成了 0x4eb52e/0x4eb559/… 等"函数"，**那些都是本函数体内**。
```

### `L121` — const STEP_EFFECT_LEN: u64 = 0x3cc

```rust
/// `step_effect` 的真实体长（到 `0x4eb81c` 的共同出口为止）。
```

### `L124` — const DRAW_ARM64_VADDR: u64 = 0x43c578

```rust
/// arm64 侧同名函数地址（`.symtab` 有名字，可用来复核）。
```

### `L126` — const STEP_EFFECT_ARM64_VADDR: u64 = 0x444d2c

```rust
/// arm64 `step_effect`。
```

### `L128` — const EFFECT_DATA_NEW_VADDR: u64 = 0x4ea690

```rust
/// Linux `0x3cb184` 调用的组构造器。
```

### `L130` — const EFFECT_DATA_NEW_ARM64_VADDR: u64 = 0x44486c

```rust
/// 对应的 Android arm64 入口。
```

### `L133` — const CLASS_NAME: &str = "graphwarrust::effect_drawer::EffectDrawer"

```rust
/// 类名字面量（`downcast` 用）：槽 `0x1c1cf5`，长 **41**（`0x4e2e56` 的 `movq $0x29`）。
```

### `L136` — const SUBSCRIBED_EVENTS: [&str; 2] = ["effect_info_event", "tick_event"]

```rust
/// `ready` 里订阅的两个事件名（**观测**：`0x1c4225` 长 17、`0x1c4236` 长 10）。
```

### `L139` — const TIME_PROBE_THRESHOLD_NS: u32 = 5_000_000

```rust
/// `0x4e3667` 比较的 0.005 秒，折为纳秒。
```

### `L141` — const TIME_PROBE_LOCATION: &str = "src/effect_drawer.rs:507"

```rust
/// `process` 打印的探针位置串：`.rodata` `0x1c4240`，长 **24**（`0x4e2fdf` 的 `movq $0x18`）。**观测**
```

### `L144–L146`

```rust
// ---------------------------------------------------------------------------
// 时间常数（§3）
// ---------------------------------------------------------------------------
```

### `L148` — const TICKS_PER_SECOND: f64 = 60.0

```rust
/// tick / 秒。槽 `0x19f918`（`00 00 00 00 00 80 4e 40`），`mulsd` @ `0x4eb481` / `0x4eb5b4`。**逐位**
```

### `L151–L155` — const FIXED_STEP_SECONDS: f64 = 0.001_666_666_666_666_666_8

```rust
/// 物理子步长（秒）。`0x3f5b4e81b4e81b4f` = **1/600**；三个副本 `0x19ed20`、`0x19ed28`、
/// `0x19f9f0`。`mulpd`（两条 f64 一起乘）@ `0x4eb56f`，`mulsd` @ `0x4eb69e`。
///
/// 三步同时在用：`mulsd 60.0`（把 delta 换成 tick）、`mulsd 1/600`（积分子步）、
/// 两者之比 = 每 tick 10 个子步 ⇒ **600 Hz 的固定步长积分**。**逐位**
```

### `L158` — const PHASE_TICKS: u32 = 660_u32 - 60

```rust
/// 相位推进的 tick 数 `0x258` = 600。**逐位**
```

### `L159` — inline: `pub const PHASE_TICKS: u32 = 660_u32 - 60;`

```rust
// 写成算式以强调它不是十进制圆整值
```

### `L161–L164` — const STATE_TERMINAL_MASK: u32 = 0x5b

```rust
/// 状态字节的"终态位掩码"：`mov ecx,0x5b`（`0x4eb4bb`）/ `mov w11,#0x5b`（arm64 `0x444d94`）。
///
/// `bt ecx, edx` 后 `jb` 跳过的相位 = `{0, 1, 3, 4, 6}`；能推进的是 `{2, 5, 7…}`。
/// **观测（指令）/ 语义为推断**：为什么这 5 个是终态，缺的是原始 `match` 的分支名。
```

### `L167` — const TICK_DELTA_SECONDS: f64 = 0.016_666_666_666_666_666

```rust
/// `tick_event` 闭包交给 `step_effect` 的 delta（秒）= `1/60`。槽 `0x19f2a8`。**逐位**
```

### `L170–L171` — const ALPHA_GAIN: f32 = 0.9

```rust
/// 透明度上限来自 `0x1b9534`（`66 66 66 3f`）。
/// 小圆和三角形的初始透明度。`0x4e19a6` 和 `0x4e1bdd` 都乘 0.9。
```

### `L174–L176`

```rust
// ---------------------------------------------------------------------------
// 图元常数
// ---------------------------------------------------------------------------
```

### `L178` — const RADIUS_SMALL: f32 = 0.05

```rust
/// 相位 0 的圆半径 `0.05f32`：槽 `0x1ba860`，`movss` @ `0x4e1a07`。
```

### `L180` — const RADIUS_LARGE: f32 = 0.06

```rust
/// 相位 2/3/6 的圆半径 `0.06f32`：槽 `0x1b9e98`，`movss` @ `0x4e1ed6` / `0x4e1fb6` / `0x4e22f7`。
```

### `L182` — const WIDTH_UNUSED: f32 = -1.0

```rust
/// `draw_*` 的 `width` 参数 `-1.0f32`（槽 `0x1b9d08`），每条圆/线都传。
```

### `L184` — const ANTIALIASED: bool = false

```rust
/// 所有 `draw_*` 的 `antialiased` 恒为 `false`（`xor %ecx,%ecx`）。
```

### `L186` — const SCALE_DIVISOR: f32 = 50.0

```rust
/// 绘制变换的缩放分母 `50.0f32`（槽 `0x1b9fc8`，`divss` @ `0x4e1743`）——与 `axis_drawer` 同一个常量。
```

### `L188` — const HALF: f32 = 0.5

```rust
/// 居中系数 `0.5f32`（槽 `0x1ba128`，`mulss` @ `0x4e1788` / `0x4e1795`）。
```

### `L190` — const Y_FLIP: f32 = -0.0

```rust
/// y 取反用的 `-0.0`（槽 `0x19e880`，`xorps` @ `0x4e175a`）。
```

### `L193–L195`

```rust
// ---------------------------------------------------------------------------
// `Particle` 的元素步长为 48，组 `EffectData` 为 56 B。
// ---------------------------------------------------------------------------
```

### `L197` — const EFFECT_STRIDE: u32 = 0x30

```rust
/// 元素步长：`lea r15,[rax+rax*2]` 其中 `rax = len << 4`（`0x4eb471`、`0x4eb475`）⇒ `len × 48`。
```

### `L200–L209` — mod effect_data_offset

```rust
/// 单粒子 `Particle` 的字段偏移（观测，旧模块名沿用 effect_data_offset）。
///
/// | 偏移 | 类型 | 依据 |
/// |---|---|---|
/// | `+0x00` | `f64 × 2`（位置） | `movupd xmm0,[rbx]` @ `0x4eb566`；`movsd [r14+rbp]`/`[r14+rbp+8]` @ `0x4e19cc` |
/// | `+0x10` | `f64 × 2`（速度） | `movupd xmm1,[rbx+0x10]` @ `0x4eb56a`；撞障碍后整体清零 `movupd [r13],xmm0`（`r13 = rbx+0x10`）@ `0x4eb592` |
/// | `+0x20` | `u32`（起始 tick） | `mov ecx,[r14+rbp+0x20]` @ `0x4e1950`；`add eax,0x258; mov [rbx],eax` @ `0x4eb530` |
/// | `+0x24` | `u32`（持续 tick） | `mov eax,[r14+rbp+0x24]` @ `0x4e1955` |
/// | `+0x28` | `u8`（相位） | `movzx eax, byte [r14+rax+0x28]` @ `0x4e1932`（跳表 7 个 case） |
/// | `+0x29..0x2f` | 未知 | 对照排除这 7 字节 |
```

### `L211` — const POS: u32 = 0x00
- Scope: `mod effect_data_offset`

```rust
/// 位置 `(x, y)`，两个 `f64`。
```

### `L213` — const VEL: u32 = 0x10
- Scope: `mod effect_data_offset`

```rust
/// 速度 `(vx, vy)`，两个 `f64`。
```

### `L215` — const START_TICK: u32 = 0x20
- Scope: `mod effect_data_offset`

```rust
/// 起始 tick（`u32`）。
```

### `L217` — const DURATION_TICKS: u32 = 0x24
- Scope: `mod effect_data_offset`

```rust
/// 持续 tick（`u32`）：`draw` 用它判"这一帧还画不画"。
```

### `L219` — const PHASE: u32 = 0x28
- Scope: `mod effect_data_offset`

```rust
/// 相位（`u8`，0..=6）。
```

### `L223` — struct Vec2D

```rust
/// 二维点（`f64`，与原版 `+0x00`/`+0x10` 两对 `f64` 同域）。
```

### `L236` — fn scale(self, k: f64) -> Self
- Scope: `impl Vec2D`

```rust
/// 逐分量乘（原版用 `mulpd` 一次乘两个分量）。
```

### `L243` — fn add(self, o: Vec2D) -> Self
- Scope: `impl Vec2D`

```rust
/// 逐分量加（原版用 `addpd`）。
```

### `L252` — struct Color

```rust
/// RGBA（`f32`，与 Godot `Color` 同域）。
```

### `L265` — fn with_alpha(self, a: f32) -> Color
- Scope: `impl Color`

```rust
/// 只换 alpha。
```

### `L271` — const COLOR_PHASE0: Color = Color::new(0.6, 0.2, 0.1, 1.0)

```rust
/// `movsd` 从 0x19c930 装入两个 f32 分量。
```

### `L275` — const COLOR_PHASE23: Color = Color::new(0.7, 0.0, 0.0, 1.0)

```rust
/// `movss` 读取 0x1bb820 后绿色通道为 0。
```

### `L277` — const COLOR_PHASE45: Color = Color::new(0.9, 0.6, 0.1, 1.0)

```rust
/// `movsd` 从 0x19c450 装入两个 f32 分量。
```

### `L280` — const ALPHA_PHASE6: f32 = 0.7

```rust
/// 相位 2、3、6 的初始透明度，之后按粒子时长淡出。
```

### `L283` — enum Phase

```rust
/// 相位（`+0x28` 那个字节）。7 个值来自跳表 `0x1c3b8c` 的有效项数（0..=6）。**观测**
```

### `L297` — const COUNT: usize = 7
- Scope: `impl Phase`

```rust
/// 跳表里有效的 case 数。
```

### `L300` — fn from_byte(v: u8) -> Option<Phase>
- Scope: `impl Phase`

```rust
/// 相位字节 → 变体；`>= 7` 时返回 `None`（原版跳表越界会跳到别的函数，属未定义）。
```

### `L314` — fn is_terminal(self) -> bool
- Scope: `impl Phase`

```rust
/// `bt 0x5b, phase`：命中的相位在 `step_effect` 里**不推进**。
```

### `L319` — fn circle_radius(self) -> Option<f32>
- Scope: `impl Phase`

```rust
/// 该相位画的圆半径（只有圆相位有值）。
```

### `L328` — fn base_color(self) -> Color
- Scope: `impl Phase`

```rust
/// 相位基色。三角形返回尖端的颜色，底角另取 COLOR_POLYGON_BASE。
```

### `L340–L342`

```rust
// ---------------------------------------------------------------------------
// 粒子与 56 字节特效组统一模型（C-05 收口：EffectData = EffectGroup，元素 = Particle）
// ---------------------------------------------------------------------------
```

### `L344`

```rust
/// 原版 56 字节组为 `EffectData`，`EffectGroup` 是诊断接口沿用的别名。
```

### `L347` — fn alpha_at(now_tick: u32, start_tick: u32, duration_ticks: u32) -> f32

```rust
/// 相位 0 和 1 的透明度（`0x4e1970` / `0x4e1ba9`）。
```

### `L355` — fn polygon_alpha(t: f32) -> f32

```rust
/// `0x4e1bcd` 除以粒子时长 D，`0x4e1bdd` 才乘 0.9。
```

### `L360–L362`

```rust
// ---------------------------------------------------------------------------
// `step_effect`
// ---------------------------------------------------------------------------
```

### `L364–L368` — fn ticks_for_delta(delta_seconds: f64) -> u32

```rust
/// `delta`（秒）→ tick 数：`clamp(60 * delta, 0, u32::MAX)`，`cvttsd2si` 截断取整。
///
/// 指令 @ `0x4eb479..0x4eb4a3`：
/// `movsd xmm2,[0x19f918 = 60.0]; mulsd xmm2,xmm0; maxsd xmm1(0),xmm2;
/// movsd xmm10,[0x19f1a0 = 4294967295.0]; minsd; cvttsd2si rax,xmm2`。**逐位**
```

### `L376` — fn step_effects(

```rust
/// 诊断接口没有组的起始 tick，显式选用含障碍采样的路径。
```

### `L386–L388`

```rust
// ---------------------------------------------------------------------------
// 纯 Rust 的绘制宿主和可独立调用的状态入口。
// ---------------------------------------------------------------------------
```

### `L390` — trait EffectDrawerHost

```rust
/// `EffectDrawerCore` 面向引擎（或测试记录器）的宿主接缝。
```

### `L414–L415` — fn board_draw_transform(size_w: f32, size_h: f32, team_overview: u32) -> Transform

```rust
/// 按队伍总览位掩码构造原版 `EffectDrawer::draw` 的画布变换：
/// `position = size * 0.5`，`rotation = 0`，`scale = (flip_x ? -unit : unit, -unit)`。
```

### `L430` — struct EffectDrawerCore

```rust
/// 独立诊断入口。与活体节点共用待处理 ID 谓词、组步进、过期判定与图元。
```

### `L434` — `struct EffectDrawerCore`

```rust
/// 待创建特效 ID 队列（由 `effect_info_event` 推入，在 `process` 中按 `now >= start_tick` 消费）。
```

### `L439` — fn new() -> Self
- Scope: `impl EffectDrawerCore`

```rust
/// 构造空状态。
```

### `L444` — fn on_effect_info_event(&mut self, tag: u16, effect_id: u32)
- Scope: `impl EffectDrawerCore`

```rust
/// `effect_info_event` 回调：仅接受 `EffectInfo` 标签（44），其余触发 panic，并将 ID 入队。
```

### `L454` — fn on_tick_event<F>(&mut self, now_tick: u32, mut is_obstacle: F)
- Scope: `impl EffectDrawerCore`

```rust
/// `tick_event` 回调：按单 tick 步长 `1/60 s` 推进全部活跃粒子组。
```

### `L464` — fn step_groups<F>(&mut self, now_tick: u32, delta_seconds: f64, mut is_obstacle: F)
- Scope: `impl EffectDrawerCore`

```rust
/// 诊断入口，给整个表指定步长。
```

### `L474` — fn clear(&mut self)
- Scope: `impl EffectDrawerCore`

```rust
/// 平面清场重建活跃表，保留待取 ID（Linux 0x4eb2c0）。
```

### `L479–L483` — fn process<R>(
- Scope: `impl EffectDrawerCore`

```rust
/// 执行一次原版 `EffectDrawer::process`：
/// 1. 断线（`!client_connected`）时清空 `effects` 并 `queue_redraw`；
/// 2. 在线时消费就绪的 `pending_effects`（创建 `EffectGroup` 并快进 `(now - start) / 60.0`）；
/// 3. 未暂停时仅保留截止时刻严格大于当前 tick 的组；
/// 4. 无条件调用 `queue_redraw`。
```

### `L519–L521` — fn draw(
- Scope: `impl EffectDrawerCore`

```rust
/// 执行一次原版 `EffectDrawer::draw`：发一次棋盘变换，再输出全部活跃组的存活粒子图元。
///
/// 返回本次发出的粒子图元总数（不含首条变换）。
```

### `L570–L572`

```rust
// ---------------------------------------------------------------------------
// 绘制计划
// ---------------------------------------------------------------------------
```

### `L574` — fn draw_transform(size_w: f32, size_h: f32, flip_y: bool) -> Transform

```rust
/// 单独实例化的诊断绘制器可选 Y 轴朝向。实机使用 `board_draw_transform`。
```

### `L584` — struct Transform

```rust
/// `draw_set_transform` 的三个参数。
```

### `L592` — enum Primitive

```rust
/// 本模块会发出的原语。只有四种，一一对应二进制里的四种引擎调用。
```

### `L595` — `enum Primitive`

```rust
/// `CanvasItem::draw_set_transform(position, rotation, scale)`。
```

### `L597` — `enum Primitive`

```rust
/// `CanvasItem::draw_circle(position, radius, color, filled, width, antialiased)`。
```

### `L606` — `enum Primitive`

```rust
/// `CanvasItem::draw_line(from, to, color, width, antialiased)`。
```

### `L614–L616` — `enum Primitive`

```rust
/// `CanvasItem::draw_polygon(points, colors)`。
///
/// `0x4e1b22..0x4e1c9a` 按顺序追加三点和三种对应的颜色。
```

### `L623` — fn effect_primitive(e: &Particle, now_tick: u32, _flip_y: bool, _size: (f32, f32)) -> Opti...

```rust
/// 无组的诊断调用以原点为中心。实机使用每个 EffectData 自己的中心。
```

### `L628–L630` — fn frame_primitives(

```rust
/// 整帧的图元清单：1 条变换 + 每个存活元素 1 条图元（顺序同二进制：HashMap 迭代顺序，
/// 原版是 `std::collections::HashMap` 的 RawTable 遍历，`0x4e1830..0x4e1900` 的
/// `pmovmskb`/`tzcnt`/`shl 6` 就是 hashbrown 的控制字节扫描——**迭代顺序不可依赖**）。
```

### `L646–L648`

```rust
// ---------------------------------------------------------------------------
// `process` / `ready` 的可验证事实
// ---------------------------------------------------------------------------
```

### `L650` — enum ProcessStep

```rust
/// `EffectDrawer::process` 做的四件事（`0x4e2f80`）。**观测**（顺序见调用点）。
```

### `L653` — `enum ProcessStep`

```rust
/// `std::time::Instant::now` — 起一个 `TimeProbe`（`0x4e2f94` 起）。
```

### `L655` — `enum ProcessStep`

```rust
/// `GraphwarModuleContainer::get_module` ×3 + `[module+0x58]` 取当前 tick（`0x4e30f1` 起）。
```

### `L657` — `enum ProcessStep`

```rust
/// `0x3cb080` 消费待处理 ID，`0x444200` 在非暂停帧按组回收。
```

### `L659` — `enum ProcessStep`

```rust
/// `CanvasItem::queue_redraw`（`0x4e35ec`，槽 `0x9baa60`）。
```

### `L661` — `enum ProcessStep`

```rust
/// `0x4e3667` 的 `elapsed > 0.005` 慢路径，输出 `src/effect_drawer.rs:507`。
```

### `L665` — const PROCESS_STEPS: [ProcessStep; 5] = [

```rust
/// `process` 的步骤表（**观测**：每个步骤都能指到上面的调用点）。
```

### `L674` — const READY_SUBSCRIPTIONS: [(&str, u64, u64); 2] = [

```rust
/// `ready` 注册的两个事件（顺序 = 订阅顺序，`effect_info_event` 先）。
```

### `L676`

```rust
// (事件名, 名字字面量槽, 闭包 vtable 槽)
```

### `L682–L684` — mod node_class

```rust
// ===========================================================================
// 原版方法体：原版 `EffectDrawer` 的 gdext 节点类（`Control` 子类）（T57 从 `src/effect_drawer.rs` 搬回）
// ===========================================================================
```

### `L707` — fn color_of(c: FxColor) -> Color
- Scope: `mod node_class`

```rust
/// 把 `effect_drawer::Color`（RGBA 四个 f32）搬成 Godot 的 `Color`。
```

### `L712` — fn v2(p: (f32, f32)) -> Vector2
- Scope: `mod node_class`

```rust
/// 把 `(f32, f32)` 搬成 Godot 的 `Vector2`（Godot 4 默认单精度构建，不会掉精度）。
```

### `L717–L718` — const MAX_PHASE_BYTE: i64 = (Phase::COUNT - 1) as i64
- Scope: `mod node_class`

```rust
/// 象限 1 的相位字节上限：`Phase::COUNT - 1`。越界的相位在原版里是跳表越界（未定义），
/// 本类**拒绝**而不是猜一个分支。
```

### `L721` — struct ScheduledEffect
- Scope: `mod node_class`

```rust
/// 诊断信号的定时单粒子。活体组使用原版的待处理 ID 表。
```

### `L741` — struct EffectDrawer
- Scope: `mod node_class`

```rust
/// 前三个字段覆盖原版待处理表、Base、组表和两个 Rc。后端引用及其后各项为宿主接线和诊断。
```

### `L752` — `mod node_class > struct EffectDrawer`

```rust
/// 绘制时是否翻转纵轴。
```

### `L756` — `mod node_class > struct EffectDrawer`

```rust
/// 按特效种类累计的本局生成次数（爆炸、死亡、火花、灰烬）。
```

### `L759` — `mod node_class > struct EffectDrawer`

```rust
/// 特效组（统一存储为 56 字节 [`EffectGroup`]；`spawn_effect` 构造单粒子组以兼容既有探针契约）。
```

### `L761` — `mod node_class > struct EffectDrawer`

```rust
/// Authoritative EffectInfo records, including future births. Not wall time.
```

### `L766` — `mod node_class > struct EffectDrawer`

```rust
/// 独立运行时的诊断时钟。挂接后端后按缓存的整数时钟读取。
```

### `L769` — `mod node_class > struct EffectDrawer`

```rust
/// `_draw` 被引擎调用过几次（观测点）。
```

### `L771` — `mod node_class > struct EffectDrawer`

```rust
/// `_process` 被引擎调用过几次（观测点）。
```

### `L773` — `mod node_class > struct EffectDrawer`

```rust
/// `_ready` 被引擎调用过几次（观测点）。
```

### `L776` — `mod node_class > struct EffectDrawer`

```rust
/// 累计发出的 `draw_set_transform` 条数。
```

### `L778` — `mod node_class > struct EffectDrawer`

```rust
/// 累计发出的 `draw_circle` 个数。
```

### `L780` — `mod node_class > struct EffectDrawer`

```rust
/// 累计发出的 `draw_polygon` 个数。
```

### `L782` — `mod node_class > struct EffectDrawer`

```rust
/// 累计发出的 `draw_line` 条数。
```

### `L790` — `mod node_class > fn linux_drawer_layout()`

```rust
// 本仓 Godot 绑定可能带额外的初始化追踪。原版 Base<Control> 占 24 B。
```

### `L830` — fn ready(&mut self)
- Scope: `mod node_class > impl IControl for EffectDrawer`

```rust
/// Linux `0x4e25b0`。先订阅 effect_info_event，再订阅 tick_event。
```

### `L837` — `mod node_class > impl IControl for EffectDrawer > fn ready(&mut self)`

```rust
// 独立诊断与动态演示棋盘没有场景所有者，继续使用手动时钟。
```

### `L853` — `mod node_class > impl IControl for EffectDrawer > fn ready(&mut self)`

```rust
// 0x4e2d50。事件 44 的 +24 字段。此处不借用后端或客户端。
```

### `L858` — `mod node_class > impl IControl for EffectDrawer > fn ready(&mut self)`

```rust
// 0x4e2a30。只用已缓存的障碍管理器和时钟，忽略事件载荷。
```

### `L867` — fn process(&mut self, delta: f64)
- Scope: `mod node_class > impl IControl for EffectDrawer`

```rust
/// Linux `0x4e2f80`。活体粒子只在 tick 回调和初次构造时积分。
```

### `L894` — `mod node_class > impl IControl for EffectDrawer > fn process(&mut self, delta: f64)`

```rust
// Original process queues redraw even when the last group is culled.
```

### `L898` — fn draw(&mut self)
- Scope: `mod node_class > impl IControl for EffectDrawer`

```rust
/// `0x4e1520`。与 tick 回调的缓存读法不同，绘制从当前客户端取得视角和时间。
```

### `L934–L935` — `mod node_class > impl IControl for EffectDrawer > fn draw(&mut self)`

```rust
// 计数先在局部变量里累计：`base_mut()` 握着 `&mut self`，那段里碰不到 `self.xxx`
// （`E0499`，见文件头第 1 条）。
```

### `L947` — `mod node_class > impl IControl for EffectDrawer > fn draw(&mut self)`

```rust
// Godot 4 的后两个参数有默认值 ⇒ gdext 生成 `*_ex(...)` builder。
```

### `L1039` — fn effect_started(effect_id: i64)
- Scope: `mod node_class > impl EffectDrawer`

```rust
/// Adapter-only start notification, consumed without a GDScript timer queue.
```

### `L1044` — fn now_tick(&self) -> i64
- Scope: `mod node_class > impl EffectDrawer`

```rust
/// 当前 tick（原版从模块 `+0x58` 读，本类自己数）。
```

### `L1056` — fn step(&mut self, delta_seconds: f64) -> i64
- Scope: `mod node_class > impl EffectDrawer`

```rust
/// 单独实例化的绘制器允许手动步进。活体实例禁用按渲染帧补算。
```

### `L1087–L1092` — mod tests
- Scope: `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 单测（**不碰引擎**：只钉住「本类用的是哪份常量/算式」，不发明第二份）
// ---------------------------------------------------------------------------
//
// 真正的验收在 `client/tools/draw_classes_check.gd`（headless，真引擎）。
// 这里钉的是三件容易悄悄跑偏的事：相位表、alpha 的分档、几何常量的来源。
```

### `L1110–L1111` — `mod node_class > mod tests > fn authoritative_effect_gate_preserves_future_birth_and_inclusive_expiry()`

```rust
// The bridge preserves wire age; it does not feed this record through
// the legacy phase stepper that changes start_tick by 600.
```

### `L1117` — fn phase_range_matches_the_pure_module()
- Scope: `mod node_class > mod tests`

```rust
/// 相位表就是 `effect_drawer::Phase` 的 7 个值，`MAX_PHASE_BYTE` 与它同步。
```

### `L1129` — fn circle_radii_come_from_the_two_constants()
- Scope: `mod node_class > mod tests`

```rust
/// 半径只有 0.05 / 0.06 两个值，且**圆相位**才有半径（多边形 / 线段没有）。
```

### `L1146–L1148` — fn frame_primitives_is_one_transform_plus_one_per_effect()
- Scope: `mod node_class > mod tests`

```rust
/// `_draw` 真的是「1 条变换 + 每个存活元素 1 条图元」，而且相位 0 给的是圆。
///
/// 这是验收脚本里「circle_total == 1」那条断言在 Rust 侧的对应物。
```

### `L1160` — `mod node_class > mod tests > fn frame_primitives_is_one_transform_plus_one_per_effect()`

```rust
// `alpha_at(0, 0, 60)` = 0.9（`now <= start` 那条快路）
```

### `L1164` — fn expired_effects_do_not_emit_primitives()
- Scope: `mod node_class > mod tests`

```rust
/// 过期元素不再进图元清单（`is_alive_at` = `now <= start + duration`）。
```

### `L1198–L1199` — fn step_advances_ticks_by_the_pure_rule()
- Scope: `mod node_class > mod tests`

```rust
/// `ticks_for_delta`：60 tick = 1 秒，1/60 s 一帧 = 1 tick（`60 × 0.016666…` 截断后是 0 还是 1，
/// 由纯逻辑决定，别在这里"修"它）。
```

### `L1205–L1206` — `mod node_class > mod tests > fn step_advances_ticks_by_the_pure_rule()`

```rust
// ⚠️ `60.0 × (1.0/60.0)` 在 f64 里**不是**精确的 1（实测截断后得 **1**），所以
// "一帧 = 几 tick"由浮点舍入决定，靠整除猜会错。这里只钉住它落在 `0..=1` 里。
```

### `L1209` — `mod node_class > mod tests > fn step_advances_ticks_by_the_pure_rule()`

```rust
// 1/600 s（物理子步）比一帧还小一个数量级 ⇒ 60·(1/600) = 0.1 ⇒ 截断成 0。
```

### `L1222–L1223` — fn step_effect(
- Scope: `impl EffectDrawer`

```rust
/// Linux 0x4eb450 / Android 0x444d2c。rdi 为一组，rsi 为障碍管理器，
/// edx 为当前 tick，xmm0 为秒数。组起点严格小于当前 tick 才走碰撞路径。
```

### `L1261` — `mod denom_step_effect_tests > fn phase_advance_is_600_ticks_and_only_for_non_terminal_phases()`

```rust
// 常量本身就是证据：0x258 / 0x5b / 60.0 / 1/600
```

### `L1265` — `mod denom_step_effect_tests > fn phase_advance_is_600_ticks_and_only_for_non_terminal_phases()`

```rust
// 位图 0x5b = 0b1011011 ⇒ 终态 {0,1,3,4,6}、可推进 {2,5}
```

### `L1273` — `mod denom_step_effect_tests > fn phase_advance_is_600_ticks_and_only_for_non_terminal_phases()`

```rust
// 相位 2 → 3（`cmp edx,2` / `mov byte ..,3`），start_tick += 600
```

### `L1276` — inline: `fx.step_groups(600, 0.0, |_| false);`

```rust
// delta=0 ⇒ 快路径：只推进相位
```

### `L1280` — `mod denom_step_effect_tests > fn phase_advance_is_600_ticks_and_only_for_non_terminal_phases()`

```rust
// 相位 5 → 6（`_ => 6` 那一臂）
```

### `L1287` — `mod denom_step_effect_tests > fn phase_advance_is_600_ticks_and_only_for_non_terminal_phases()`

```rust
// 终态相位一律不动（`bt` + `jb` 跳过）
```

### `L1294` — `mod denom_step_effect_tests > fn phase_advance_is_600_ticks_and_only_for_non_terminal_phases()`

```rust
// `start_tick > elapsed` 不推进（`0x4eb4f0 cmp edx,[rsp+4]` + `ja`）
```

### `L1303–L1304` — `mod denom_step_effect_tests > fn integration_is_ten_fixed_substeps_per_sixtieth()`

```rust
// `delta = 1/60 s`、子步 `1/600 s` ⇒ **10 步**；每步 `pos += vel × (1/600)`
// ⇒ `vel.x = 60` 时一步 0.1、十步 1.0（浮点累加，允许 1 ulp 量级误差）
```

### `L1308` — `mod denom_step_effect_tests > fn integration_is_ten_fixed_substeps_per_sixtieth()`

```rust
// 初值 pos.x = 1.0 ⇒ 十步之后应是 2.0（位移 1.0）
```

### `L1316` — `mod denom_step_effect_tests > fn integration_is_ten_fixed_substeps_per_sixtieth()`

```rust
// `delta = 0` ⇒ 快路径，**不积分**（`0x4eb4b3 ucomisd/ja`：只有 >0 才进慢路径）
```

### `L1322` — `mod denom_step_effect_tests > fn integration_is_ten_fixed_substeps_per_sixtieth()`

```rust
// 撞障碍 ⇒ 速度清零（仅在 source_start_tick < now_tick 时启用碰撞分支）
```

### `L1330` — fn empty_effect_table_returns_early()
- Scope: `mod denom_step_effect_tests`

```rust
/// 空元素表：`0x4eb462 test rax,rax; je 0x4eb81c`（len==0 直接返回）。
```

### `L1341–L1344`

```rust
// ---------------------------------------------------------------------------
// 以下两段并自 `src/effect_drawer/particles.rs` 与 `src/effect_drawer/runtime.rs`（PR #1）。
// 内联模块而不是独立文件：原版该模块是单文件，见文件顶部说明。
// ---------------------------------------------------------------------------
```

### `L1346` — mod particles

```rust
/// Windows `effect_drawer` 的粒子组语义（并自 `src/effect_drawer/particles.rs`）。
```

### `L1355` — const TICK_DELTA_SECONDS: f64 = 0.016_666_666_666_666_666
- Scope: `mod particles`

```rust
/// Windows tick caller RVA 0xbfe0b; substep constant RVA 0x14d4620.
```

### `L1359` — struct Particle
- Scope: `mod particles`

```rust
/// Defined fields of a stride-48 particle; trailing bytes have no established name.
```

### `L1365` — `mod particles > struct Particle`

```rust
/// T: motion cutoff/transition tick and draw reference, not a birth gate.
```

### `L1367` — `mod particles > struct Particle`

```rust
/// D: draw duration only; step never reads this field.
```

### `L1373` — fn new(pos: Vec2D, start_tick: u32, duration_ticks: u32, phase: Phase) -> Self
- Scope: `mod particles > impl Particle`

```rust
/// 构造单个粒子（初速度为零）。
```

### `L1384` — fn is_alive_at(&self, now_tick: u32) -> bool
- Scope: `mod particles > impl Particle`

```rust
/// All seven draw branches use an unsigned, wrapped absolute deadline.
```

### `L1389` — fn progress(&self, now_tick: u32) -> f32
- Scope: `mod particles > impl Particle`

```rust
/// 归一化绘制进度 `(now - start) / duration`，截到 `[0, 1]`；`duration == 0` 返回 `1.0`。
```

### `L1412` — struct EffectData
- Scope: `mod particles`

```rust
/// Original group fields, retaining raw names where independent meanings are unknown.
```

### `L1426` — const GROUP_SIZE_BYTES: usize = 56
- Scope: `mod particles > impl EffectData`

```rust
/// 原版粒子组（`EffectData`）结构体字节数（Linux / Android arm64 / Windows 一致）。
```

### `L1428` — const PARTICLE_STRIDE_BYTES: usize = 48
- Scope: `mod particles > impl EffectData`

```rust
/// 原版粒子元素步长（字节）。
```

### `L1431` — fn single_particle(
- Scope: `mod particles > impl EffectData`

```rust
/// 构造仅包含单个粒子的粒子组（供单粒子诊断入口与单元测试使用）。
```

### `L1448` — fn fade_start_delay(&self) -> u32
- Scope: `mod particles > impl EffectData`

```rust
/// 组级延迟 tick（原版结构体第 4 个字段，参与 `process` 过期回收）。
```

### `L1453` — fn fade_duration(&self) -> u32
- Scope: `mod particles > impl EffectData`

```rust
/// 组级淡出持续 tick（原版结构体第 5 个字段，参与 `process` 过期回收）。
```

### `L1458–L1459` — fn new(
- Scope: `mod particles > impl EffectData`

```rust
/// Linux 0x4ea690 / Windows 0xc7400，每个粒子取 2、3 或 4 次 Standard<f64>。
/// 两端都对一个角度只调一次 sincos，Windows 入口 0x13753d0。
```

### `L1523–L1524` — fn is_retained_at(&self, now_tick: u32) -> bool
- Scope: `mod particles > impl EffectData`

```rust
/// Linux 0x444200 / Windows 0xf81ac. Equality removes a nonempty group.
/// The caller applies the original provider+0x40 process gate separately.
```

### `L1532–L1533` — fn step_effect(
- Scope: `mod particles > impl EffectData`

```rust
/// Linux 0x4eb450 / Windows 0xc7f80. Obstacle queries occur AFTER each full h move
/// only when source S<now; a hit clears V to +0 and keeps the advanced P.
```

### `L1550–L1551` — fn primitives(&self, now_tick: u32) -> Vec<Primitive>
- Scope: `mod particles > impl EffectData`

```rust
/// Particle append order only; the caller supplies the HashMap group order
/// and the single draw transform. No separate center-flash exists in this draw.
```

### `L1574–L1575` — `mod particles > fn integrate(`

```rust
// Rust's saturating float cast matches the recorded clamp/truncate values,
// including NaN -> 0 (the x86 invalid sentinel's low 32 bits).
```

### `L1616` — fn primitive(center: Vec2D, p: &Particle, now_tick: u32) -> Option<Primitive>
- Scope: `mod particles`

```rust
/// Linux `0x4e1950..0x4e2313`。原版先做 f64 几何运算，再逐点窄化。
```

### `L1643` — `mod particles > fn primitive(center: Vec2D, p: &Particle, now_tick: u32) -> Option<Primitive>`

```rust
// 0x4e2017 一带按距离平方淡出。比较用 f64，减法用 f32。
```

### `L1707–L1708` — fn normalise(v: Vec2D) -> Vec2D
- Scope: `mod particles`

```rust
/// Original Vector2D<f64>::normalise RVA 0x624d00. Keep zero/subnormal
/// input bits when squared length underflows, and narrow only AFTER geometry.
```

### `L1748` — fn refresh(&mut self, client: &GraphwarGameClient)
- Scope: `mod runtime > impl EffectRuntime`

```rust
// 0x4e25b0 / 0x4e2f80 取同一对 Rc。无客户端时不改缓存。
```

### `L1754` — fn subscribe(
- Scope: `mod runtime > impl EffectRuntime`

```rust
/// 0x4e26f8 / 0x4e274f 先取模块，0x4e281b / 0x4e28ac 注册两条原生事件。
```

### `L1779–L1780` — fn on_tick(&mut self) -> Option<usize>
- Scope: `mod runtime > impl EffectRuntime`

```rust
/// 0x4e2a30。时间取缓存时钟，忽略事件载荷与暂停位。
/// 返回执行的组步数供对拍，None 表示尚未缓存两个模块。
```

### `L1790–L1791` — fn draw_frame(
- Scope: `mod runtime > impl EffectRuntime`

```rust
/// `0x4e1721` 查询队伍，`0x4e17c0` 发变换，`0x4e17f7` 再取当前时钟。
/// 空表也发变换。无客户端则在视角查询前返回。
```

### `L1818` — fn process(
- Scope: `mod runtime > impl EffectRuntime`

```rust
/// 0x4e2f80。消费就绪 ID，返回实际构造次数（包含同 ID 覆盖）。
```

### `L1830–L1831` — `mod runtime > impl EffectRuntime > fn process(`

```rust
// 创建时重新从客户端取三项（0x4e320c、0x4e326e、0x4e32ca）。
// tick 回调仍用 refresh 写入的缓存。回收前已释放三项共享借用。
```

### `L1855–L1856` — fn add_new_effects(
- Scope: `mod runtime > impl EffectDrawer`

```rust
/// 〔观测〕四版 Mac 的 Vec<u32>::retain 谓词内含本方法的闭包。
/// Linux 0x4e3397 / 0x4e371b 分别遍历首个移除项之前和之后的 ID。
```

### `L1866–L1867` — `mod runtime > impl EffectDrawer > fn add_new_effects(`

```rust
// 0x3cb080 保留找不到记录或尚未到期的 ID。同 ID 再次查询最新记录，
// 包括同一帧内的重复 ID，构造与快进均发生在插入和覆盖旧组之前。
```

### `L1889–L1890` — fn remove_expired_effects(
- Scope: `mod runtime > impl EffectDrawer`

```rust
/// 〔观测〕Mac x86_64 的 HashMap<u32, EffectData>::retain 闭包。
/// Linux 0x4e343e 重新取钟，0x4e346f 检查暂停，0x4e3494 调 0x444200。
```
