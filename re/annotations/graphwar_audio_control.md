# Reverse-Engineering Annotations: `src/graphwar_audio_control.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_audio_control.rs`)
- **Current location**: `src/graphwar_audio_control.rs`
- **Migrated comment lines**: 389 full-line comments (228 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L127`

```rust
//! `GraphwarAudioControl` 由根节点持有。`SoundHandler` 是 MP4 音轨描述，见 `docs/17-resources.md` §3。
//!
//! 本模块回答四件事：**订阅了哪些事件**、**每个事件播哪个音效**、**音量/静音怎么走**、
//! **`humm.wav` 那条流式链路是什么形状**。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测**（能指到地址或字节）/ **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）。arm64 侧地址来自未 strip 的
//! 2.0.60 `libgraphwarrust.so` 的 `.symtab`（源码级函数名**就是符号名**），
//! x86 侧地址来自 `.eh_frame` FDE 函数边界 + `panic::Location` 锚。
//!
//! ## 1. 函数与调用证据
//!
//! | 函数 | x86 vaddr / 字节 | arm64 vaddr / 字节 | 源码行 | 职责 | 等级 |
//! |---|---|---|---|---|---|
//! | `process` | `0x4bfe10` / 5052 | `0x4c5040` / 4268 | 170 | 每帧驱动：`humm` 的 PCM 泵 | 观测 |
//! | `new` | `0x4bf550` / 2230 | `0x4c4964` / 1756 | 245 | 载 6 个资源 + 订阅 4 个事件 | 逐位 |
//! | `effect_info_event` | `0x4bf090` / 681 | `0x4c442c` / 712 | 328 | 按 `kind` 选槽入队 | 逐位 |
//! | `game_state_event` | `0x4bef20` / 212 | `0x4c42c8` / 212 | 351 | `state == 1` 清空队列 | 逐位 |
//! | `set_muted` | `0x4c11d0` / 578 | `0x4c60ec` / 548 | 362 | 写 `+0xd0`，Master 总线静音 | 观测 |
//! | `set_hidden_muted` | `0x4bf000` / 134 | `0x4c439c` / 144 | — | 写 `+0xd1`，Master 总线静音 | 逐位 |
//! | `soldier_info_event` | `0x4bf340` / 188 | `0x4c46f4` / 216 | — | 入队 `pop.mp3`（0 dB） | 逐位 |
//! | `entity_removed_event` | `0x4bf480` / 193 | `0x4c488c` / 216 | — | 入队 `unpop.mp3`（-5 dB） | 逐位 |
//! | `EffectAudioData::new` | `0x4bed70` / 423 | `0x4c4144` / 388 | — | 建一条待播记录（设 stream + 音量） | 逐位 |
//! | `subscribe_to_events` | 内联进 `new` | 4 个闭包 `0x4c47cc`… | — | 四条订阅的胶合层 | 逐位 |
//!
//! Windows COFF 还有 `GraphwarAudioControl::update_muted`（RVA `0xce7d0`）。
//! 〔观测〕该入口和两条 setter 都向 `Master` 写两标志的或值。Linux 两条 setter
//! 也直接写总线。〔推断〕它们内联了同一方法，源码接收者签名未知。
//!
//! x86 的 5 个锚（`:170` `:245` `:328` `:351` `:362`）来自 `fixtures/name_to_addr.tsv`；
//! 剩下 4 个（`set_hidden_muted` / `soldier_info_event` / `entity_removed_event` /
//! `EffectAudioData::new`）**在 x86 侧无锚**，靠 arm64 符号名 + 尺寸比闸
//! （x86 ÷ arm64 = 1.07 / 1.15 / 1.12 / 1.09，全部落在 0.61–1.19 内）定名，
//! 且每个都有一处**独立字节证据**（见 §3、§4 各表）。
//!
//! `EffectAudioData::new` 在 arm64 有 6 个调用点，`effect_info_event` 占 4 个，
//! `soldier_info_event` 和 `entity_removed_event` 各占 1 个。
//!
//! ## 2. 订阅：4 条（逐位）
//!
//! `new` 里 4 次 `Box::new(8)` + 4 次 `'static` 名串 + 4 个 `dyn FnMut` vtable，
//! arm64 每个 vtable 的 `+0x20` 是借用闭包的 `call_mut`。`+0x18` 是消耗闭包的 `call_once`。
//!
//! | # | 事件名 | 长度立即数 | 判别值 | vtable | `call_mut` | 处理方法 |
//! |---|---|---|---|---|---|---|
//! | 1 | `effect_info_event` | `0x11` = 17 | 44 | `0x85b0f8` | `0x4c47cc` | `effect_info_event` |
//! | 2 | `soldier_info_event` | `0x12` = 18 | 15 | `0x85b120` | `0x4c482c` | `soldier_info_event` |
//! | 3 | `entity_removed_event` | `0x14` = 20 | 14 | `0x85b148` | `0x4c47fc` | `entity_removed_event` |
//! | 4 | `game_state_info_event` | `0x15` = 21 | 30 | `0x85b170` | `0x4c485c` | `game_state_event` |
//!
//! Linux `0x4bfa63..0x4bfb65` 同序注册。表 `0x95ea20/48/70/98` 的 `+0x20` 分别进
//! `0x4bf400/420/460/440`，再经 `0x3d1df0` 升级弱引用。`tools/audio_control_oracle.py`
//! 用原版后端订阅表和客户端分发这四条事件。
//!
//! 名字长度与串本身互相印证（17/18/20/21 字节），判别值与 [`crate`] 之外那份
//! `events.rs` 的 `Event` 表一致（`tests/graphwar_audio_control.rs` 会交叉断言）。
//!
//! ⚠️ **方法名叫 `game_state_event`，订阅的却是 `game_state_info_event`**（30）——
//! 别把方法名当成事件名。
//!
//! ## 3. 事件 → 音效（问题的正面答案）
//!
//! 三个处理方法都走同一个形状：`EffectAudioData::new(父节点, 资源槽, 音量, 值)`
//! 再 push 进 `Vec<EffectAudioData>`。**资源槽是 `self` 的 5 个 16 字节字段**，
//! 它们在构造函数里按下表顺序写入（构造函数尾部 `0x5238c0` 的载荷初始化，
//! 源结构体字段 `+0x18/+0x28/+0x38/+0x48/+0x58` 依次搬到 `+0x80/+0x90/+0xa0/+0xb0/+0xc0`）：
//!
//! | 资源槽 | 资源 | 载入顺序 | 触发事件 | 音量立即数 |
//! |---|---|---|---|---|
//! | `+0x80` | `res://sounds/explosion.mp3` | 1 | `effect_info_event`，`kind == 0` | `-15.0f` |
//! | `+0x90` | `res://sounds/squash.mp3` | 2 | `effect_info_event`，`kind == 1` | `-15.0f` |
//! | `+0xa0` | `res://sounds/spark.mp3` | 3 | `effect_info_event`，`kind == 2` 或其余 | `-15.0f` |
//! | `+0xb0` | `res://sounds/pop.mp3` | 4 | `soldier_info_event`（15） | `0.0f` |
//! | `+0xc0` | `res://sounds/unpop.mp3` | 5 | `entity_removed_event`（14） | `-5.0f` |
//!
//! 语义自洽：士兵**出现**响 `pop`、**移除**响 `unpop`，三种命中特效响
//! `explosion`/`squash`/`spark`。`humm.wav`（第 6 个资源）不走这 5 个槽，
//! 它由 `AudioStreamGenerator` 流式播放（§5）。
//!
//! 音量立即数在 arm64 上是 `fmov s0, #-15.0` / `#-5.0` / `movi d0, #0`，
//! Linux x86 用 `movss 0x1bb818` 传 -15.0f，`entity_removed_event` 用 `0x1b9ba0`
//! 传 -5.0f，`soldier_info_event` 在 `0x4bf38f` 清零 xmm0。三者均经过
//! `0x4bee79` 显式设置播放音量。`humm` 走独立生成器。
//!
//! ## 4. `effect_info_event` 的分支（逐位）
//!
//! 先断言事件判别值 `0x800000000000002c` = 44，再按 **payload `+0x20` 的 u8** 分四臂：
//! `0 → +0x80`、`1 → +0x90`、`2 → +0xa0`、其余 → `+0xa0`（四臂落三槽），
//! 载荷的 **`+0x1c` u32** 原样带进 `EffectAudioData` 的值字段。
//!
//! `soldier_info_event` / `entity_removed_event` **不校验判别值**（arm64 与 x86 都是），
//! 值字段固定 `0`，音量分别 `0.0f` / `-5.0f`。
//!
//! ## 5. 队列、静音、`humm` 流
//!
//! * **队列**：`Vec<EffectAudioData>` 在 `self + 0x00`，字段顺序 **cap / ptr / len**
//!   = `+0x00 / +0x08 / +0x10`（`docs/112` §3.1 已定过同一布局）；元素 **0x18 = 24 字节**
//!   （`mov w8,#0x18; madd x8, len, x8, ptr`）：`{ +0x00 播放器句柄 (16), +0x10 u32 值, +0x14 bool 已启动 }`。
//! * **清空**：`game_state_event` 读到 payload `+0x8` 的 u8 **等于 1** 时把 `len` 置 0 并逐个
//!   清理（`str xzr,[self+0x10]` 后按保存的旧 len 遍历）。
//! * **静音**：`+0xd0` = 用户静音（`set_muted` 写），`+0xd1` = 隐式静音
//!   （`set_hidden_muted` 写）。
//!   两者都**只做整条 `Master` 总线静音**：`set_bus_mute(get_bus_index("Master"), arg | 另一个标志)`。
//! * **`humm`**：`hound` 解析 → `AudioStreamGenerator`（`set_mix_rate(16000.0f)`、
//!   `set_buffer_length(0.1f)`）→ `push_buffer`；归一化 `32767.0f`（i16 满量程）。
//!   一帧的样本预算 = `16000 * 0.1 = 1600`。
//!
//! ## 6. 实时宿主与 `process` 闭环（Wave 2A 补齐）
//!
//! * `self + 0x60`（`SOUND_PARENT_OFFSET`）：`EffectAudioData::new` 对其做
//!   `RawGd<Node>::check_rtti` 后调用 `Node::add_child`，是所有动态 `AudioStreamPlayer`
//!   （一次性音效与 `humm` 生成器）的挂靠父节点（**观测**）。
//! * `self + 0x70`（`MUTE_BUTTON_OFFSET`）：`new` 内部通过 `GraphwarNodes::get_node_by_name`
//!   取得的 `MuteButton` 句柄；`set_muted` 按 `muted` 查 `TextureLoader+0x120` 刷新其图标并设置
//!   `Master` 总线静音，`set_hidden_muted` 仅设置 `Master` 总线静音、不改 `MuteButton`（**观测**）。
//! * `process`（Linux `0x4bfe10` / arm64 `0x4c5040`）包含三段（**观测**）：
//!   1. **活跃弹道 `humm` 播放器同步**：调 `GraphwarFunctionManager::get_active_functions_on_tick_no_fade`，
//!      为新增活跃函数创建 `AudioStreamPlayer` + `AudioStreamGenerator`（`mix_rate = 16000.0`、
//!      `buffer_length = 0.1`，不调 `set_volume_db`，保持默认 `0 dB`）并 `play()`；不再活跃者 `queue_free()`；
//!   2. **`humm` PCM 音高调制泵**：非暂停态（`tick_override_nanos == 1_000_000_000`）下按
//!      `ticks_per_sample = 60.0 / 16000.0 = 0.00375`、`points_per_tick = 30.0` 取相邻两采样点斜率
//!      `slope = (y1 - y0) / (x1 - x0)`，经 `sigmoid = 2 / (exp(-0.5 * slope) + 1) - 1` 与
//!      `phase_step = (y1 / 15.0 + sigmoid) * 0.2 + 1.0` 推进 `humm.wav` 线性插值相位并 `push_buffer`；
//!   3. **`EffectAudioData` 队列泵**：只对首个 `now_tick >= entry.value && !is_playing && !started` 条目
//!      调 `play(0.0)` 并置 `started = true`；随后 `Vec::retain` 仅保留 `now_tick < entry.value || is_playing`，
//!      被移出者在 `Drop` 时若句柄仍有效则调用 `queue_free()`。
//! * `tear.mp3` / `humm_2` / `humm_b` / `shepard_2` 的引用排查范围见 `docs/17-resources.md` §4。
```

## Item & Inline Reverse-Engineering Comments

### `L129`

```rust
/// `res://sounds/explosion.mp3`（`.rodata` 里无 NUL，长度 26）。
```

### `L132` — const SFX_SQUASH: &str = "res://sounds/squash.mp3"

```rust
/// `res://sounds/squash.mp3`（长度 23）。
```

### `L134` — const SFX_SPARK: &str = "res://sounds/spark.mp3"

```rust
/// `res://sounds/spark.mp3`（长度 22）。
```

### `L136` — const SFX_POP: &str = "res://sounds/pop.mp3"

```rust
/// `res://sounds/pop.mp3`（长度 20）。
```

### `L138` — const SFX_UNPOP: &str = "res://sounds/unpop.mp3"

```rust
/// `res://sounds/unpop.mp3`（长度 22）。
```

### `L140` — const SFX_HUMM: &str = "res://sounds/humm.wav"

```rust
/// `res://sounds/humm.wav`（长度 21，Rust 侧自己读 + hound 解析）。
```

### `L143–L146` — enum SoundSlot

```rust
/// 五个一次性音效的播放槽（`self` 内的字节偏移）与属性。
///
/// 判别值就是偏移：构造函数把资源按 `explosion, squash, spark, pop, unpop` 的顺序
/// 写进 `+0x80/+0x90/+0xa0/+0xb0/+0xc0`。
```

### `L150` — `enum SoundSlot`

```rust
/// `effect_info_event` 的 `kind == 0`。
```

### `L152` — `enum SoundSlot`

```rust
/// `effect_info_event` 的 `kind == 1`。
```

### `L154` — `enum SoundSlot`

```rust
/// `effect_info_event` 的 `kind >= 2`（含未知值）。
```

### `L156` — `enum SoundSlot`

```rust
/// `soldier_info_event`(15)。
```

### `L158` — `enum SoundSlot`

```rust
/// `entity_removed_event`(14)。
```

### `L163` — fn offset(self) -> usize
- Scope: `impl SoundSlot`

```rust
/// 该槽在 `self` 里的字节偏移（= 判别值）。
```

### `L168` — fn path(self) -> &'static str
- Scope: `impl SoundSlot`

```rust
/// 该槽装哪个资源文件。
```

### `L179–L182` — fn volume_db(self) -> f32
- Scope: `impl SoundSlot`

```rust
/// 入队时对该槽设的音量（dB）。
///
/// 三个特效槽 `-15.0`、`pop` 是 `0.0`、`unpop` 是 `-5.0`。
/// 常量和调用地址见 `docs/17-resources.md` §3.1。
```

### `L191` — const ALL: [SoundSlot; 5] = [
- Scope: `impl SoundSlot`

```rust
/// 五个槽，按构造顺序（= 载入顺序）。
```

### `L200` — const STRIDE: usize = 0x10
- Scope: `impl SoundSlot`

```rust
/// 相邻两个槽的间距（字节）。
```

### `L204` — const EFFECT_VOLUME_DB: f32 = -15.0

```rust
/// 三个特效槽共用的音量：`fmov s0, #-15.0` / x86 `movss 0x1bb818`。
```

### `L206` — const SOLDIER_VOLUME_DB: f32 = 0.0

```rust
/// `soldier_info_event` 那一路：arm64 `movi d0, #0`（0 dB）。
```

### `L208` — const UNPOP_VOLUME_DB: f32 = -5.0

```rust
/// `entity_removed_event` 那一路：`fmov s0, #-5.0` / x86 `movss 0x1b9ba0`。
```

### `L211` — const HUM_MIX_RATE: f32 = 16000.0

```rust
/// `AudioStreamGenerator::set_mix_rate` 的实参：`0x467a0000` = `16000.0f`。
```

### `L213` — const HUM_BUFFER_LENGTH: f32 = 0.1

```rust
/// `set_buffer_length` 的实参：`0x3dcccccd` = `0.1f`。
```

### `L215` — const PCM_FULL_SCALE: f32 = 32767.0

```rust
/// i16 满量程归一化常量 `0x46fffe00` = `32767.0f`。
```

### `L217` — const HUM_FRAMES_PER_BUFFER: usize = 1600

```rust
/// 一个生成器缓冲里的样本预算：`mix_rate * buffer_length`。
```

### `L220` — const EVENT_EFFECT_INFO: u16 = 44

```rust
/// 事件判别值：`effect_info_event`（订阅 1）。
```

### `L222` — const EVENT_SOLDIER_INFO: u16 = 15

```rust
/// 事件判别值：`soldier_info_event`（订阅 2）。
```

### `L224` — const EVENT_ENTITY_REMOVED: u16 = 14

```rust
/// 事件判别值：`entity_removed_event`（订阅 3）。
```

### `L226` — const EVENT_GAME_STATE_INFO: u16 = 30

```rust
/// 事件判别值：`game_state_info_event`（订阅 4）。
```

### `L229` — struct Subscription

```rust
/// 一条订阅（事件名 + 长度 + 判别值 + 处理方法）。
```

### `L232` — `struct Subscription`

```rust
/// `.rodata` 里被比较的事件名（snake_case）。
```

### `L234` — `struct Subscription`

```rust
/// 事件判别值（`0x8000_0000_0000_0000 | tag`）。
```

### `L236` — `struct Subscription`

```rust
/// 处理方法的名字（原版 `impl GraphwarAudioControl` 的方法名）。
```

### `L240` — const SUBSCRIPTIONS: [Subscription; 4] = [

```rust
/// `GraphwarAudioControl::new` 里的四条订阅，按**代码顺序**（逐位）。
```

### `L264` — const EFFECT_INFO_KIND_OFFSET: usize = 0x20

```rust
/// `effect_info_event` 的载荷字段偏移：u8 特效种类。
```

### `L266` — const EFFECT_INFO_VALUE_OFFSET: usize = 0x1c

```rust
/// `effect_info_event` 的载荷字段偏移：u32 值（原样进 [`EffectAudioData::value`]）。
```

### `L268` — const GAME_STATE_OFFSET: usize = 0x08

```rust
/// `game_state_info_event` 的载荷字段偏移：u8 状态。
```

### `L270` — const GAME_STATE_CLEAR: u8 = 1

```rust
/// `game_state_event` 里"清空队列"的那个状态值。
```

### `L273` — const QUEUE_CAP_OFFSET: usize = 0x00

```rust
/// `Vec<EffectAudioData>` 在 `self` 里的字段偏移（cap 在前，`docs/112` §3.1）。
```

### `L275` — const QUEUE_PTR_OFFSET: usize = 0x08

```rust
/// 同上：数据指针。
```

### `L277` — const QUEUE_LEN_OFFSET: usize = 0x10

```rust
/// 同上：长度。
```

### `L280` — const MUTED_OFFSET: usize = 0xd0

```rust
/// 用户静音标志 `self + 0xd0`（`set_muted` 写）。
```

### `L282` — const HIDDEN_MUTED_OFFSET: usize = 0xd1

```rust
/// 隐式静音标志 `self + 0xd1`（`set_hidden_muted` 写）。
```

### `L285` — const MASTER_BUS: &str = "Master"

```rust
/// 主总线名（`set_bus_mute(get_bus_index("Master"), …)`，长度 6）。
```

### `L288` — const TEXTURE_LOADER_OFFSET: usize = 0x20

```rust
/// `GraphwarTextureLoader` 句柄在 `self` 里的字段偏移（`+0x20`）。档位：**观测**。
```

### `L290` — const SOUND_PARENT_OFFSET: usize = 0x60

```rust
/// 动态 `AudioStreamPlayer` 父节点在 `self` 里的字段偏移（`+0x60`）。档位：**观测**。
```

### `L292` — const MUTE_BUTTON_OFFSET: usize = 0x70

```rust
/// `MuteButton` 句柄在 `self` 里的字段偏移（`+0x70`）。档位：**观测**。
```

### `L294` — const MUTE_BUTTON_NODE: &str = "MuteButton"

```rust
/// `new` 中查找静音按钮的节点名。档位：**观测**。
```

### `L296` — const MUTE_ICON_PATH: &str = "res://mute.svg"

```rust
/// 静音图标资源路径（`TextureLoader+0x120`，`muted == true`）。档位：**观测**。
```

### `L298` — const UNMUTE_ICON_PATH: &str = "res://unmute.svg"

```rust
/// 非静音图标资源路径（`TextureLoader+0x120`，`muted == false`）。档位：**观测**。
```

### `L301–L302` — const HUM_TICKS_PER_SAMPLE: f32 = 0.00375

```rust
/// `process` 中 `humm` 每音频样本对应的游戏 tick 步长：`60.0 / 16000.0 = 0.00375`
///（位模式 `0x3b75_c28f`）。档位：**观测**。
```

### `L304` — const HUM_SLOPE_SCALE: f32 = -0.5

```rust
/// `process` 中 `humm` 斜率进 `expf` 前的乘数：`-0.5`。档位：**观测**。
```

### `L306` — const HUM_HEIGHT_DIVISOR: f32 = 15.0

```rust
/// `process` 中 `humm` 纵坐标归一化除数：`15.0`（棋盘半高）。档位：**观测**。
```

### `L308` — const HUM_MOD_DEPTH: f32 = 0.2

```rust
/// `process` 中 `humm` 音高调制深度：`0.2`（位模式 `0x3e4c_cccd`）。档位：**观测**。
```

### `L310` — const HUM_POINTS_PER_TICK: f32 = 30.0

```rust
/// `process` 中将 `(tick - active_tick)` 映射为采样点下标的每 tick 点数：`30.0`。档位：**观测**。
```

### `L312` — const HUMM_RUNNING_NANOS: u32 = crate::graphwar_tick_handler::NANOS_PER_SECOND

```rust
/// `GraphwarTickHandler+0x28` 为 None 时的纳秒标记。Linux 0x4c041e 等于此值才推帧。
```

### `L315–L325` — struct EffectAudioData<P = SoundSlot>

```rust
/// 一条待播记录：`EffectAudioData`，**24 = 0x18 字节**。
///
/// 内存形状（逐位，`madd x8, len, 0x18, ptr` + `stp q0, [entry]` + `str wX, [entry+0x10]`）：
///
/// ```text
/// +0x00  16 字节  播放器句柄       有效时由 Drop 释放
/// +0x10  u32      值               effect_info 的 payload+0x1c；其余两个事件恒 0
/// +0x14  bool     已启动          构造时 false
/// ```
///
/// 实机槽内直接持有播放器。纯逻辑宿主用 SoundSlot 代替引擎句柄。
```

### `L329` — `struct EffectAudioData<P = SoundSlot>`

```rust
/// 实机为 Gd<AudioStreamPlayer>。
```

### `L331` — `struct EffectAudioData<P = SoundSlot>`

```rust
/// payload 里的 u32 值（`effect_info` 的 `+0x1c`）。
```

### `L333` — `struct EffectAudioData<P = SoundSlot>`

```rust
/// 是否已启动（`+0x14`，构造时为 `false`）。
```

### `L338` — const SIZE: usize = 0x18
- Scope: `impl EffectAudioData`

```rust
/// 元素大小（字节），逐位：`mov w8, #0x18; madd x8, len, x8, ptr`。
```

### `L340` — const VALUE_OFFSET: usize = 0x10
- Scope: `impl EffectAudioData`

```rust
/// 值字段偏移。
```

### `L342` — const STARTED_OFFSET: usize = 0x14
- Scope: `impl EffectAudioData`

```rust
/// 已启动标志偏移。
```

### `L345` — fn from_slot(slot: SoundSlot, value: u32) -> Self
- Scope: `impl EffectAudioData`

```rust
/// 纯逻辑记录。实机的 `new` 还要建立播放器并写入资源与初始增益。
```

### `L354` — fn path(&self) -> &'static str
- Scope: `impl EffectAudioData`

```rust
/// 该记录对应的资源路径。
```

### `L359` — fn volume_db(&self) -> f32
- Scope: `impl EffectAudioData`

```rust
/// 该记录应设的音量（dB）。
```

### `L365–L367` — fn slot_for_effect_kind(kind: u8) -> SoundSlot

```rust
/// `effect_info_event` 的 `kind → 槽` 映射（四臂落三槽，逐位）。
///
/// `0 → Explosion`、`1 → Squash`、`2` 与**其余所有值** → `Spark`。
```

### `L376–L377` — struct GraphwarAudioControl<P = SoundSlot, R = ()>

```rust
/// Linux `0x5238c0` 构造 Rc<RefCell<GraphwarAudioControl>>。分配 0xf0 字节，
/// 实体从分配地址 +0x18 开始。引擎资源块占 +0x18..+0xd0，逻辑测试时可为空。
```

### `L381` — `struct GraphwarAudioControl<P = SoundSlot, R = ()>`

```rust
/// `0x4c0c3a` 取长度，`0x4c0c4f` 取数据指针。
```

### `L384` — `struct GraphwarAudioControl<P = SoundSlot, R = ()>`

```rust
/// 用户静音（`self + 0xd0`）。
```

### `L386` — `struct GraphwarAudioControl<P = SoundSlot, R = ()>`

```rust
/// 隐式静音（`self + 0xd1`）。
```

### `L390–L391` — trait AudioOutput<P>

```rust
/// Resources used by the event callbacks. The queue owns each returned player.
/// A host without a scene stores the sound identifier in its place.
```

### `L424` — fn effective_mute(&self) -> bool
- Scope: `impl <P, R> GraphwarAudioControl<P, R>`

```rust
/// 有效静音 = 两个标志相或（`orr w8, w19, w22; and w2, w8, #1`）。
```

### `L431` — fn set_muted(&mut self, mute: bool) -> bool
- Scope: `impl <P, R: AudioOutput<P>> GraphwarAudioControl<P, R>`

```rust
/// `set_muted(mute)`：写 `+0xd0`，再用 `mute | hidden` 设总线。
```

### `L438` — fn set_hidden_muted(&mut self, hidden: bool) -> bool
- Scope: `impl <P, R: AudioOutput<P>> GraphwarAudioControl<P, R>`

```rust
/// `set_hidden_muted(hidden)`（Linux 0x4bf000，arm64 0x4c439c）：写 `+0xd1`，再用 `hidden | muted` 设总线。
```

### `L444–L445` — fn update_muted(&mut self) -> bool
- Scope: `impl <P, R: AudioOutput<P>> GraphwarAudioControl<P, R>`

```rust
/// Windows 0xce7d0 取两个标志，查找 Master，总线更新不涉及图标。
/// 返回值仅供诊断。Linux 0x4bf012 和 0x4c135e 可见同样的逻辑。
```

### `L454` — const RC_SIZE: usize = 0xf0
- Scope: `impl GraphwarAudioControl`

```rust
/// 0x5238da 分配的是整个 Rc，0x523a95..0x523b13 写入头和控制器。
```

### `L465–L498` — fn effect_info_event(&mut self, kind: u8, value: u32) -> EffectAudioData
- Scope: `impl <P, R: AudioOutput<P>> GraphwarAudioControl<P, R>`

```rust
/// `effect_info_event`（x86 **`0x4bf090`** / FDE `0x2a9`；arm64 `0x4c442c` / `0x2c8`）。
///
/// 原版是一个**四臂跳表**（不是比较链）：
///
/// ```text
/// 0x4bf09b  movabs rax, 0x800000000000002c   ; 事件判别值 44（tag 30→… 见 SUBSCRIPTIONS[0]）
/// 0x4bf0a5  cmp    qword [rsi], rax           ; payload.tag != 44 ⇒ panic（0x4bf2ce explicit panic）
/// 0x4bf0b4  movzx  eax, byte [rsi+0x20]       ; kind = payload +0x20
/// 0x4bf0bc  lea    rcx, [rip-…]               ; 跳表 0x1c27bc（.rodata，int32 相对）
/// 0x4bf0c3  movsxd rax, dword [rcx+rax*4]
/// 0x4bf0c7  add    rax, rcx
/// 0x4bf0ca  jmp    rax
/// ```
///
/// 跳表 4 项（**逐项实读 `0x1c27bc`**，不是按名字猜的）：
/// `idx0 → 0x4bf0cc`（后面 `lea rdi,[rbx+0x80]` = [`SoundSlot::Explosion`]）、
/// `idx1 → 0x4bf14e`（`+0x90` = [`SoundSlot::Squash`]）、
/// `idx2 → 0x4bf0fb`（`+0xa0` = [`SoundSlot::Spark`]）、
/// `idx3 → 0x4bf11f`（也是 `+0xa0`）。
/// ⚠️ `idx >= 4` 的槽位落在**别的 `.rodata`**（实测 idx4 起指向 `0x4c764b` 这类非指令边界），
/// 说明编译器**假定 `kind ∈ 0..=3`**（源码层大概率是 4 变体 `#[repr(u8)]` 枚举 + 未检查的 transmute）。
/// 我方对 `kind >= 4` 一律并到 `Spark`（**我方防御，不是原版行为**）。
///
/// 每条臂的公共段（逐指令）：先把 `self+0x60` 那个 `Option<Gd<Node>>` 的句柄取出来
/// （arm64 `0x4c446c ldur x22,[x19,#0x60]` + `0x4c4474 ldr x21,[x19,#0x68]` + 两次 `cbz`，
/// 再调 `RawGd<Node>::check_rtti`，x86 侧是 `0x4068f0`），
/// 再克隆资源槽（arm64 `0x4c453c bl <RawGd<T> as Clone>::clone`，x86 是 `0x41d060`），
/// 然后 `EffectAudioData::new(父节点, 资源句柄, -15.0, payload+0x1c)`
/// （x86 `0x4bf1a7 call 0x4bed70` + `0x4bf199 movss xmm0,[0x1bb818]`=-15.0f），
/// 最后 push 进 `Vec<EffectAudioData>`（元素 0x18，`0x4bf2a5 lea rcx,[r14+r14*2]` = len*3、
/// `0x4bf2ae mov [rax+rcx*8+0x10],rdx` + `0x4bf2b7 movups [rax+rcx*8],xmm0` = 写 24 字节）。
///
/// 档位：**观测**（四臂映射与全部立即数逐条有地址；`Option<Gd>` 的具体类型只到 `Node` ——
/// arm64 的 `RawGd<T>::check_rtti` 里 `T` 被实例化成 `godot_core::…::Node`）。
```

### `L501` — `impl <P, R: AudioOutput<P>> GraphwarAudioControl<P, R> > fn effect_info_event(&mut self, kind: u8, value: u32) -> EffectAudioData`

```rust
// 0x4bf192 mov r9d,[r14+0x1c]：值字段原样带入。
```

### `L505` — fn on_effect_info(&mut self, kind: u8, value: u32) -> EffectAudioData
- Scope: `impl <P, R: AudioOutput<P>> GraphwarAudioControl<P, R>`

```rust
/// `on_effect_info` 是我方旧名，语义完全等于 [`Self::effect_info_event`]（保留以稳住既有测试）。
```

### `L510–L517` — fn soldier_info_event(&mut self) -> EffectAudioData
- Scope: `impl <P, R: AudioOutput<P>> GraphwarAudioControl<P, R>`

```rust
/// `GraphwarAudioControl::soldier_info_event`（arm64 **`0x4c46f4`** / **216** B；
/// x86 `0x4bf340` / 188 B）：入队 `pop`，值恒 0，音量 `0.0 dB`。
///
/// 档位：**逐位**（音频槽表由 T58 定标：`pop` = 槽 `+0xb0` / 0 dB；见模块头 §1 与本文件
/// `SoundSlot` 表）。**原版真名**就是 `soldier_info_event` —— 2026-11-28 T109 把它补成
/// 真名入口：此前只有别名 [`Self::on_soldier_info`]，于是
/// `fixtures/denom_outside.tsv` 按"我方模块里有 `fn soldier_info_event`"的名字判据
/// 把这条判成 `real-missing`（**命名缺口**，不是行为缺口）。
```

### `L522` — fn on_soldier_info(&mut self) -> EffectAudioData
- Scope: `impl <P, R: AudioOutput<P>> GraphwarAudioControl<P, R>`

```rust
/// 旧名（本仓库早期命名）→ 真名 [`Self::soldier_info_event`] 的零成本别名。
```

### `L527–L530` — fn entity_removed_event(&mut self) -> EffectAudioData
- Scope: `impl <P, R: AudioOutput<P>> GraphwarAudioControl<P, R>`

```rust
/// `GraphwarAudioControl::entity_removed_event`（arm64 **`0x4c488c`** / **216** B；
/// x86 `0x4bf480` / 193 B）：入队 `unpop`，值恒 0，音量 `-5.0 dB`。
///
/// 档位：**逐位**（`unpop` = 槽 `+0xc0` / −5 dB，T58 定标）。真名入口，理由同上。
```

### `L535` — fn on_entity_removed(&mut self) -> EffectAudioData
- Scope: `impl <P, R: AudioOutput<P>> GraphwarAudioControl<P, R>`

```rust
/// 旧名 → 真名 [`Self::entity_removed_event`] 的零成本别名。
```

### `L542–L562` — fn game_state_event(&mut self, state: u8) -> usize
- Scope: `impl <P, R> GraphwarAudioControl<P, R>`

```rust
/// `game_state_event`（x86 **`0x4bef20`** / FDE `0xd4`；arm64 `0x4c42c8` / `0xd4`）。
///
/// 逐指令（x86，全部地址可复核）：
///
/// ```text
/// 0x4bef29  movabs rax, 0x800000000000001e   ; 事件判别值 30 = game_state_info_event
/// 0x4bef33  cmp    qword [rsi], rax          ; tag 不等 ⇒ 走 0x4befab 的 explicit panic
/// 0x4bef38  cmp    byte [rsi+8], 1           ; payload +0x8 的 u8 == 1 ?
/// 0x4bef3c  jne    0x4befa1                  ; 不是 1 ⇒ 什么都不做，直接 ret
/// 0x4bef3e  mov    rbx, [rdi+8]              ; queue.ptr
/// 0x4bef42  mov    r15, [rdi+0x10]           ; queue.len（旧长度）
/// 0x4bef46  mov    qword [rdi+0x10], 0       ; len = 0（**先清计数再逐个析构**）
/// 0x4bef53  slot 0x9bad68 -> 0x89b090        ; 检查实例有效性
/// 0x4bef91  lea    rsi,"upcast_ref"(0xa)     ; 有效时上转 Node 再 queue_free
/// 0x4bef70  add    rbx,0x18 / dec r15        ; 每次移动一个 **0x18** 字节元素
/// ```
///
/// ⇒ 语义 = **`state == 1` 时把队列清空**（元素 0x18 字节），其它状态一次比较就返回。
/// 返回值（丢弃条数）是**我方**为了可测加出来的，原版 `game_state_event` 返回 `()`。
///
/// 档位：**观测**（判别值、载荷偏移、清空顺序、元素步长全部有地址）。
```

### `L564` — `impl <P, R> GraphwarAudioControl<P, R> > fn game_state_event(&mut self, state: u8) -> usize`

```rust
// 0x4bef38：只看 `payload +0x8` 的一个字节，且只与 1 比较一次。
```

### `L566` — `impl <P, R> GraphwarAudioControl<P, R> > fn game_state_event(&mut self, state: u8) -> usize`

```rust
// 0x4bef3c jne 0x4befa1 ⇒ 直接 ret
```

### `L570` — `impl <P, R> GraphwarAudioControl<P, R> > fn game_state_event(&mut self, state: u8) -> usize`

```rust
// 0x4bef46：先写 len = 0，再按旧长度逐个 drop_in_place（顺序在反汇编里是"先清零后遍历"）。
```

### `L575` — fn on_game_state_info(&mut self, state: u8) -> usize
- Scope: `impl <P, R> GraphwarAudioControl<P, R>`

```rust
/// `on_game_state_info` 是我方旧名，语义完全等于 [`Self::game_state_event`]（保留以稳住既有测试）。
```

### `L582` — fn subscribe_to_events(
- Scope: `impl <P: 'static, R: AudioOutput<P> + 'static> GraphwarAudioControl<P, R>`

```rust
/// 0x4bfa63..0x4bfb65。后端持有四个弱调用者，换局只重建转发器。
```

### `L642` — fn hum_frames_per_buffer() -> usize
- Scope: `impl GraphwarAudioControl`

```rust
/// `humm` 生成器一帧要推的样本数（`mix_rate * buffer_length`）。
```

### `L647` — fn normalize_pcm(sample: i16) -> f32
- Scope: `impl GraphwarAudioControl`

```rust
/// i16 PCM 样本按满量程归一化到 `[-1, 1]`（原版 `push_buffer` 前的 `32767.0f` 除法）。
```

### `L652–L653` — fn set_muted_with_host<H>(&mut self, mute: bool, host: &mut H) -> bool
- Scope: `impl GraphwarAudioControl`

```rust
/// `set_muted`（含宿主同步）：写 `+0xd0`，同步 `MuteButton` 图标并更新 `Master` 总线静音。
/// 档位：**观测**。
```

### `L664–L665` — fn set_hidden_muted_with_host<H>(&mut self, hidden: bool, host: &mut H) -> bool
- Scope: `impl GraphwarAudioControl`

```rust
/// `set_hidden_muted`（含宿主同步）：写 `+0xd1`，仅更新 `Master` 总线静音、**不改**
/// `MuteButton` 图标。档位：**观测**。
```

### `L677–L679` — fn process_with_host<H: AudioControlHost<P> + ?Sized>(
- Scope: `impl <P, R> GraphwarAudioControl<P, R>`

```rust
/// `GraphwarAudioControl::process`（Linux `0x4bfe10` / arm64 `0x4c5040`）。
///
/// 活跃集合先同步，即使暂停也会清理已经结束的轨迹。
```

### `L695` — fn create_new_function_audios<H: AudioControlHost<P> + ?Sized>(
- Scope: `impl <P, R> GraphwarAudioControl<P, R>`

```rust
/// 0x4bff08 → 0x456f80。整数刻建立相位基点。即使暂停也执行 0x4c030e 的 retain。
```

### `L729` — fn process_effect_audio<H: AudioControlHost<P> + ?Sized>(
- Scope: `impl <P, R> GraphwarAudioControl<P, R>`

```rust
/// 0x4c0bfd 重新查询时钟。所有一次性音效共用一个队列。
```

### `L736–L737` — `impl <P, R> GraphwarAudioControl<P, R> > fn process_effect_audio<H: AudioControlHost<P> + ?Sized>(`

```rust
// 0x4c0c7a..0x4c0cc5。play 后写 started，直接落入 retain，连失败的 play
// 也用完本轮机会。未来项、正在播放或已启动的项才跳回循环。
```

### `L748–L749` — `impl <P, R> GraphwarAudioControl<P, R> > fn process_effect_audio<H: AudioControlHost<P> + ?Sized>(`

```rust
// 0x3caef0。先检查到期，再查询实时播放状态。按原序就地压紧并释放，
// 同轮未轮到的到期项不会推迟到下一帧。
```

### `L764` — struct HummStreamState

```rust
/// 单个活跃弹道 `humm` 生成器的相位状态（供 `process` 第 2 段连续推进）。
```

### `L767` — `struct HummStreamState`

```rust
/// `humm.wav` PCM 缓冲中的当前浮点读指针（循环取模）。
```

### `L769` — `struct HummStreamState`

```rust
/// 创建播放器时将整数游戏刻转成 f32。
```

### `L771` — `struct HummStreamState`

```rust
/// 本通道已累计推进的样本 tick 偏移（每样本 `+0.00375`）。
```

### `L776` — fn new(base_tick: f32) -> Self
- Scope: `impl HummStreamState`

```rust
/// 以创建时刻的整数刻初始化状态。
```

### `L786–L792` — fn humm_phase_step(prev: (f64, f64), cur: (f64, f64)) -> f32

```rust
/// 计算单个音频样本的 `humm` 相位步进（**观测**，arm64 `process` PCM 循环逐指令还原）：
///
/// ```text
/// slope      = (cur.1 - prev.1) / (cur.0 - prev.0)
/// sigmoid    = 2.0 / (exp(-0.5 * slope) + 1.0) - 1.0
/// phase_step = (cur.1 / 15.0 + sigmoid) * 0.2 + 1.0
/// ```
```

### `L799` — fn sample_humm_pcm_i16(samples: &[i16], phase: f32) -> f32

```rust
/// 对 `i16` PCM 数组做带首尾回绕的线性插值并按 `32767.0f` 归一化（**观测**）。
```

### `L813` — fn sample_humm_pcm_f32(samples: &[f32], phase: f32) -> f32

```rust
/// 对已归一化 `f32` PCM 数组（`audio_wav::decode_wav` 产物）做同口径线性插值。
```

### `L825` — fn synthesize_humm_frames_i16(

```rust
/// 按原版 `process` 第 2 段为指定活跃弹道合成 `frames_available` 帧立体声 `(v, v)` 采样（`i16` 源）。
```

### `L853` — fn synthesize_humm_frames_f32(

```rust
/// 同 [`synthesize_humm_frames_i16`]，输入为已归一化的 `f32` PCM 数组。
```

### `L881` — fn audio_asset_candidates(assets_root: &str, res_path: &str) -> Vec<String>

```rust
/// 将原版 `res://sounds/<file>` 转为 `[原路径, "<assets_root>/sounds/<file>"]` 候选表。
```

### `L887` — trait AudioControlHost<P = SoundSlot>

```rust
/// `GraphwarAudioControl::process` 与静音操作所需的宿主能力（纯逻辑可测 + Godot 宿主实现）。
```

### `L889` — fn has_game_client(&self) -> bool
- Scope: `trait AudioControlHost<P = SoundSlot>`

```rust
/// 当前是否存在活跃 `GraphwarGameClient`。
```

### `L891` — fn now_tick(&self) -> u32
- Scope: `trait AudioControlHost<P = SoundSlot>`

```rust
/// `GraphwarTickHandler` 当前整数 tick。
```

### `L893` — fn tick_override_nanos(&self) -> u32
- Scope: `trait AudioControlHost<P = SoundSlot>`

```rust
/// `GraphwarTickHandler+0x28`，1_000_000_000 表示没有冻结时刻。
```

### `L896` — fn active_functions_no_fade(&self, now_tick: u32) -> Vec<u32>
- Scope: `trait AudioControlHost<P = SoundSlot>`

```rust
/// `GraphwarFunctionManager::get_active_functions_on_tick_no_fade(now_tick)`。
```

### `L898` — fn has_humm_player(&self, id: u32) -> bool
- Scope: `trait AudioControlHost<P = SoundSlot>`

```rust
/// 是否已为该弹道创建了 `humm` 生成器播放器。
```

### `L900` — fn humm_player_ids(&self) -> Vec<u32>
- Scope: `trait AudioControlHost<P = SoundSlot>`

```rust
/// 当前全部已创建的 `humm` 播放器键。
```

### `L902` — fn spawn_humm_player(&mut self, id: u32, base_tick: f32)
- Scope: `trait AudioControlHost<P = SoundSlot>`

```rust
/// 为弹道创建 `AudioStreamPlayer` + `AudioStreamGenerator`（16000 Hz / 0.1 s）并启动播放。
```

### `L904` — fn free_humm_player(&mut self, id: u32)
- Scope: `trait AudioControlHost<P = SoundSlot>`

```rust
/// 销毁并释放（`queue_free()`）结束的 `humm` 播放器。
```

### `L906` — fn retain_humm_players(&mut self, keep: &mut dyn FnMut(u32) -> bool)
- Scope: `trait AudioControlHost<P = SoundSlot>`

```rust
/// 实机直接在播放器表上 retain。无引擎的记录器可使用独立键表。
```

### `L914` — fn pump_humm_frames(&mut self, id: u32) -> usize
- Scope: `trait AudioControlHost<P = SoundSlot>`

```rust
/// 取一次播放句柄，按可用帧数写回一批立体声采样。
```

### `L917` — fn is_effect_playing(&self, index: usize, slot: &P) -> bool
- Scope: `trait AudioControlHost<P = SoundSlot>`

```rust
/// index 是当前压紧后的索引。实机直接读写记录内的播放器。
```

### `L922` — fn set_master_bus_mute(&mut self, muted: bool)
- Scope: `trait AudioControlHost<P = SoundSlot>`

```rust
/// `AudioServer::set_bus_mute(get_bus_index("Master"), muted)`。
```

### `L924` — fn set_mute_button_icon(&mut self, muted: bool)
- Scope: `trait AudioControlHost<P = SoundSlot>`

```rust
/// 刷新 `MuteButton` 图标（仅 `set_muted` 调用；`set_hidden_muted` 不调用）。
```

### `L928` — struct AudioProcessReport

```rust
/// 单帧 `GraphwarAudioControl::process` 的执行摘要（供诊断与外部真值测试使用）。
```

### `L931` — `struct AudioProcessReport`

```rust
/// 是否越过了 `has_game_client` 闸门。
```

### `L933` — `struct AudioProcessReport`

```rust
/// 本帧新创建的 `humm` 弹道 id。
```

### `L935` — `struct AudioProcessReport`

```rust
/// 本帧销毁释放的 `humm` 弹道 id。
```

### `L937` — `struct AudioProcessReport`

```rust
/// 本帧通过 `push_buffer` 推送的总帧数。
```

### `L939` — `struct AudioProcessReport`

```rust
/// 本帧新触发 `play(0.0)` 的一次性音效条数。
```

### `L941` — `struct AudioProcessReport`

```rust
/// 本帧被 `retain` 移出并释放的一次性音效条数。
```

### `L945–L947`

```rust
// ---------------------------------------------------------------------------
// 7. 实时 Godot 宿主接缝（Wave 2B 替代 `client/src/audio/gw_audio.gd`）
// ---------------------------------------------------------------------------
```

### `L949–L955` — mod godot_host

```rust
/// `GraphwarAudioControl` 的实时 Godot 宿主（仅 `gdext-bindings` 启用）。
///
/// 完整承接原版：
/// * 5 个静态音量资源槽（`+0x80/+0x90/+0xa0 = -15 dB`、`+0xb0 = 0 dB`、`+0xc0 = -5 dB`）；
/// * 动态创建/释放挂在 `parent` 节点下的 `AudioStreamPlayer`；
/// * `AudioStreamGenerator`（16000 Hz / 0.1 s）+ 音高调制 `humm.wav` PCM 泵；
/// * `AudioServer::set_bus_mute("Master", muted | hidden_muted)` 与 `MuteButton` 图标同步。
```

### `L981–L982` — type Stream = <Option<Gd<AudioStream>> as GodotType>::Ffi
- Scope: `mod godot_host`

```rust
// 资源与按钮可以缺失。存储 Godot 的可空句柄格式，避免 Option<Gd<T>>
// 在新绑定中额外引入一个字的 Rust 判别值。
```

### `L985` — struct Player(Gd<AudioStreamPlayer>)
- Scope: `mod godot_host`

```rust
/// 0x3c9de0。仅队列元素拥有释放责任，移除、clear 与控制器析构走同一路径。
```

### `L999` — struct FunctionAudioData
- Scope: `mod godot_host`

```rust
/// Linux 0x4c01de..0x4c0204。连同表键和对齐，每个桶占 48 字节。
```

### `L1032` — `mod godot_host > impl FunctionAudioData > fn push(&mut self, active_tick: u32, points: &[(f64, f64)]) -> usize`

```rust
// 0x4c05e4 跳到 0x4c0a31。可用帧数为 0 时也调用 push_buffer。
```

### `L1046` — impl EffectAudioData<Player>
- Scope: `mod godot_host`

```rust
/// Linux 0x4bed70，Android 0x4c4144。新建、挂接、选资源和设增益都在入队之前。
```

### `L1068` — struct ActiveFunctionSnapshot
- Scope: `mod godot_host`

```rust
/// 只供独立音频检查注入轨迹。实机从当前客户端的 GraphwarFunctionManager 取数据。
```

### `L1076` — struct AudioPlayedRecord
- Scope: `mod godot_host`

```rust
/// 只在真正调用 AudioStreamPlayer::play 后写入。原始到期刻和实播刻分列。
```

### `L1086` — struct AudioResources
- Scope: `mod godot_host`

```rust
/// Linux 0x523aa9..0x523b13，偏移相对控制器本体。
```

### `L1089` — inline: `weak_self: std::rc::Weak<RefCell<GodotAudioControl>>,`

```rust
// +0x18
```

### `L1090` — inline: `loader: Rc<RefCell<GodotTextureLoader>>,`

```rust
// +0x20
```

### `L1091` — inline: `humm_players: HashMap<u32, FunctionAudioData>,`

```rust
// +0x28
```

### `L1092` — inline: `humm_pcm: Rc<Vec<i16>>,`

```rust
// +0x58
```

### `L1093` — inline: `parent: Gd<Node>,`

```rust
// +0x60
```

### `L1094` — inline: `mute_button: MuteButton,`

```rust
// +0x70
```

### `L1095` — inline: `slot_streams: [Stream; 5],`

```rust
// +0x80
```

### `L1126` — `mod godot_host > impl AudioOutput<Player> for AudioResources > fn mute_icon(&mut self, muted: bool)`

```rust
// 0x4c1359 在图标赋值后才结束对 TextureLoader 的借用。
```

### `L1140` — const _: () =
- Scope: `mod godot_host`

```rust
// Godot 调试绑定可能给句柄追加检查字段。发布布局以 16 字节句柄为准。
```

### `L1169` — fn new(
- Scope: `mod godot_host > impl GraphwarAudioControl<Player, AudioResources>`

```rust
/// Linux 0x4bf550. Only the missing-assets probe omits the backend.
```

### `L1300` — fn process(
- Scope: `mod godot_host > impl GraphwarAudioControl<Player, AudioResources>`

```rust
/// Linux 0x4bfe10，调用顺序与分阶段借用见 tools/audio_control_oracle.py。
```

### `L1317` — `mod godot_host > impl GraphwarAudioControl<Player, AudioResources> > fn process(`

```rust
// Linux 0x4bfe61 / 0x4bfeb0。保留两项共享借用直至 retain 结束。
```

### `L1334` — `mod godot_host > impl GraphwarAudioControl<Player, AudioResources> > fn process(`

```rust
// 0x4c03b1 / 0x4c03fc。读完暂停位即释放时钟借用，仍持有时钟 Rc。
```

### `L1351` — `mod godot_host > impl GraphwarAudioControl<Player, AudioResources> > fn process(`

```rust
// 0x4c0bfd。此时没有持有函数管理器。
```

### `L1484` — `mod godot_host > impl AudioControlHost<Player> for LiveAudioHostAdapter<'_> > fn free_effect(&mut self, _: usize, _: &mut Player)`

```rust
// retain_mut 在本次回调返回 false 后立即析构 Player。
```

### `L1498` — fn new() -> Self
- Scope: `impl GraphwarAudioControl`

```rust
/// Headless convenience constructor.
```

### `L1542–L1545` — fn effect_info_event_uses_the_four_arm_jump_table()
- Scope: `mod inline_tests`

```rust
/// `effect_info_event`（x86 `0x4bf090`）的跳表 4 臂：`0→+0x80 / 1→+0x90 / 2→+0xa0 / 3→+0xa0`。
///
/// 期望值来自 `0x1c27bc` 的 int32 表项（`idx0→0x4bf0cc`、`idx1→0x4bf14e`、
/// `idx2→0x4bf0fb`、`idx3→0x4bf11f`）与每条臂的 `lea rdi,[rbx+slot]` 立即数。
```

### `L1554` — `mod inline_tests > fn effect_info_event_uses_the_four_arm_jump_table()`

```rust
// 值字段原样带入（`0x4bf192 mov r9d,[r14+0x1c]`）。
```

### `L1557` — `mod inline_tests > fn effect_info_event_uses_the_four_arm_jump_table()`

```rust
// 三个特效槽的音量都是 -15.0 dB（`0x4bf199 movss xmm0,[0x1bb818]`）。
```

### `L1563` — fn game_state_event_clears_only_on_state_one()
- Scope: `mod inline_tests`

```rust
/// `game_state_event`（x86 `0x4bef20`）：**只有** `state == 1` 才清空队列（`0x4bef38 cmp byte[rsi+8],1`）。
```
