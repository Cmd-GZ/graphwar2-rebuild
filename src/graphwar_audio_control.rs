//! 音频：`GraphwarAudioControl`（原版节点类名 **`SoundHandler`**）。
//!
//! 本模块回答四件事：**订阅了哪些事件**、**每个事件播哪个音效**、**音量/静音怎么走**、
//! **`humm.wav` 那条流式链路是什么形状**。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测**（能指到地址或字节）/ **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）。arm64 侧地址来自未 strip 的
//! 2.0.60 `libgraphwarrust.so` 的 `.symtab`（源码级函数名**就是符号名**），
//! x86 侧地址来自 `.eh_frame` FDE 函数边界 + `panic::Location` 锚（同 `docs/111`）。
//!
//! ## 1. 函数清单（全部已定位）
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
//! x86 的 5 个锚（`:170` `:245` `:328` `:351` `:362`）来自 `fixtures/name_to_addr.tsv`；
//! 剩下 4 个（`set_hidden_muted` / `soldier_info_event` / `entity_removed_event` /
//! `EffectAudioData::new`）**在 x86 侧无锚**，靠 arm64 符号名 + 尺寸比闸
//! （x86 ÷ arm64 = 1.07 / 1.15 / 1.12 / 1.09，全部落在 0.61–1.19 内）定名，
//! 且每个都有一处**独立字节证据**（见 §3、§4 各表）。
//!
//! > `docs/111` §4.2 把 x86 `0x4bed70` 记成"包住 `set_stream` 的辅助函数、签名含
//! > `player_ref/stream_ref/volume_db`"，**它就是 `EffectAudioData::new`** ——
//! > arm64 侧 6 个调用点（`effect_info_event` ×4、`soldier_info_event` ×1、
//! > `entity_removed_event` ×1）与文档里"6 次 `set_stream`"逐一对上。
//!
//! ## 2. 订阅：4 条（逐位）
//!
//! `new` 里 4 次 `Box::new(8)` + 4 次 `'static` 名串 + 4 个 `dyn FnMut` vtable，
//! 每个 vtable 的第 4 项（`call_mut`）再跳到真正的处理方法，两条独立链都解开了：
//!
//! | # | 事件名 | 长度立即数 | 判别值 | vtable | `call_mut` | 处理方法 |
//! |---|---|---|---|---|---|---|
//! | 1 | `effect_info_event` | `0x11` = 17 | 44 | `0x85b0f8` | `0x4d5434` | `effect_info_event` |
//! | 2 | `soldier_info_event` | `0x12` = 18 | 15 | `0x85b120` | `0x4d632c` | `soldier_info_event` |
//! | 3 | `entity_removed_event` | `0x14` = 20 | 14 | `0x85b148` | `0x4d560c` | `entity_removed_event` |
//! | 4 | `game_state_info_event` | `0x15` = 21 | 30 | `0x85b170` | `0x4d5f58` | `game_state_event` |
//!
//! 名字长度与串本身互相印证（17/18/20/21 字节），判别值与 [`crate`] 之外那份
//! `events.rs` 的 `Event` 表一致（`tests/graphwar_audio_control.rs` 会交叉断言）。
//!
//! ⚠️ **方法名叫 `game_state_event`，订阅的却是 `game_state_info_event`**（30）——
//! 别把方法名当成事件名。
//!
//! ## 3. 事件 → 音效（问题的正面答案）
//!
//! 三个处理方法都走同一个形状：`EffectAudioData::new(self, 玩家槽, 资源槽, 音量, 值)`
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
//! 在 x86 上是 `movss 0x1bb818`(-15.0f) / `movss 0x1b9ba0`(-5.0f)（`docs/111` §4.5
//! 记的 `0x1b9ba0` 就在 `entity_removed_event`=x86 `0x4bf480` 里）。
//! **`docs/111` §4.5 把 `-5.0f` 归给 `humm` 那一路是不成立的**：`0xc0` 槽装的是
//! `unpop.mp3`，`humm` 走的是 generator（资源槽之外）。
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
//!   （`mov w8,#0x18; madd x8, len, x8, ptr`）：`{ +0x00 Option<Gd> (16), +0x10 u32 值, +0x14 bool 已启动 }`。
//! * **清空**：`game_state_event` 读到 payload `+0x8` 的 u8 **等于 1** 时把 `len` 置 0 并逐个
//!   清理（`str xzr,[self+0x10]` 后按保存的旧 len 遍历）。
//! * **静音**：`+0xd0` = 用户静音（`set_muted` 写），`+0xd1` = 隐式静音
//!   （`set_hidden_muted` 写，`docs/111` §5.3 悬着的那个字节就是它）。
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
//!   2. **`humm` PCM 音高调制泵**：非暂停态（`tick_override_nanos != 1_000_000_000`）下按
//!      `ticks_per_sample = 60.0 / 16000.0 = 0.00375`、`points_per_tick = 30.0` 取相邻两采样点斜率
//!      `slope = (y1 - y0) / (x1 - x0)`，经 `sigmoid = 2 / (exp(-0.5 * slope) + 1) - 1` 与
//!      `phase_step = (y1 / 15.0 + sigmoid) * 0.2 + 1.0` 推进 `humm.wav` 线性插值相位并 `push_buffer`；
//!   3. **`EffectAudioData` 队列泵**：对 `now_tick >= entry.value && !is_playing && !started` 条目
//!      调 `play(0.0)` 并置 `started = true`；随后 `Vec::retain` 仅保留 `now_tick < entry.value || is_playing`，
//!      被移出者在 `Drop` 时若句柄仍有效则调用 `queue_free()`。
//! * `tear.mp3` / `humm_2` / `humm_b` / `shepard_2` 依旧没有任何引用（`docs/111` §5.2 的负结果仍成立）。

/// `res://sounds/explosion.mp3`（`.rodata` 里无 NUL，长度 26）。
pub const SFX_EXPLOSION: &str = "res://sounds/explosion.mp3";
/// `res://sounds/squash.mp3`（长度 23）。
pub const SFX_SQUASH: &str = "res://sounds/squash.mp3";
/// `res://sounds/spark.mp3`（长度 22）。
pub const SFX_SPARK: &str = "res://sounds/spark.mp3";
/// `res://sounds/pop.mp3`（长度 20）。
pub const SFX_POP: &str = "res://sounds/pop.mp3";
/// `res://sounds/unpop.mp3`（长度 22）。
pub const SFX_UNPOP: &str = "res://sounds/unpop.mp3";
/// `res://sounds/humm.wav`（长度 21，Rust 侧自己读 + hound 解析）。
pub const SFX_HUMM: &str = "res://sounds/humm.wav";

/// 五个一次性音效的播放槽（`self` 内的字节偏移）与属性。
///
/// 判别值就是偏移：构造函数把资源按 `explosion, squash, spark, pop, unpop` 的顺序
/// 写进 `+0x80/+0x90/+0xa0/+0xb0/+0xc0`。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[repr(usize)]
pub enum SoundSlot {
    /// `effect_info_event` 的 `kind == 0`。
    Explosion = 0x80,
    /// `effect_info_event` 的 `kind == 1`。
    Squash = 0x90,
    /// `effect_info_event` 的 `kind >= 2`（含未知值）。
    Spark = 0xa0,
    /// `soldier_info_event`(15)。
    Pop = 0xb0,
    /// `entity_removed_event`(14)。
    Unpop = 0xc0,
}

impl SoundSlot {
    /// 该槽在 `self` 里的字节偏移（= 判别值）。
    pub const fn offset(self) -> usize {
        self as usize
    }

    /// 该槽装哪个资源文件。
    pub const fn path(self) -> &'static str {
        match self {
            SoundSlot::Explosion => SFX_EXPLOSION,
            SoundSlot::Squash => SFX_SQUASH,
            SoundSlot::Spark => SFX_SPARK,
            SoundSlot::Pop => SFX_POP,
            SoundSlot::Unpop => SFX_UNPOP,
        }
    }

    /// 入队时对该槽设的音量（dB）。
    ///
    /// 三个特效槽 `-15.0`、`pop` 是 `0.0`、`unpop` 是 `-5.0`。
    /// 注意：**不是**玩家可调项，是写死的立即数（`docs/111` §4.5）。
    pub const fn volume_db(self) -> f32 {
        match self {
            SoundSlot::Explosion | SoundSlot::Squash | SoundSlot::Spark => EFFECT_VOLUME_DB,
            SoundSlot::Pop => SOLDIER_VOLUME_DB,
            SoundSlot::Unpop => UNPOP_VOLUME_DB,
        }
    }

    /// 五个槽，按构造顺序（= 载入顺序）。
    pub const ALL: [SoundSlot; 5] = [
        SoundSlot::Explosion,
        SoundSlot::Squash,
        SoundSlot::Spark,
        SoundSlot::Pop,
        SoundSlot::Unpop,
    ];

    /// 相邻两个槽的间距（字节）。
    pub const STRIDE: usize = 0x10;
}

/// 三个特效槽共用的音量：`fmov s0, #-15.0` / x86 `movss 0x1bb818`。
pub const EFFECT_VOLUME_DB: f32 = -15.0;
/// `soldier_info_event` 那一路：arm64 `movi d0, #0`（0 dB）。
pub const SOLDIER_VOLUME_DB: f32 = 0.0;
/// `entity_removed_event` 那一路：`fmov s0, #-5.0` / x86 `movss 0x1b9ba0`。
pub const UNPOP_VOLUME_DB: f32 = -5.0;

/// `AudioStreamGenerator::set_mix_rate` 的实参：`0x467a0000` = `16000.0f`。
pub const HUM_MIX_RATE: f32 = 16000.0;
/// `set_buffer_length` 的实参：`0x3dcccccd` = `0.1f`。
pub const HUM_BUFFER_LENGTH: f32 = 0.1;
/// i16 满量程归一化常量 `0x46fffe00` = `32767.0f`。
pub const PCM_FULL_SCALE: f32 = 32767.0;
/// 一个生成器缓冲里的样本预算：`mix_rate * buffer_length`。
pub const HUM_FRAMES_PER_BUFFER: usize = 1600;

/// 事件判别值：`effect_info_event`（订阅 1）。
pub const EVENT_EFFECT_INFO: u16 = 44;
/// 事件判别值：`soldier_info_event`（订阅 2）。
pub const EVENT_SOLDIER_INFO: u16 = 15;
/// 事件判别值：`entity_removed_event`（订阅 3）。
pub const EVENT_ENTITY_REMOVED: u16 = 14;
/// 事件判别值：`game_state_info_event`（订阅 4）。
pub const EVENT_GAME_STATE_INFO: u16 = 30;

/// 一条订阅（事件名 + 长度 + 判别值 + 处理方法）。
#[derive(Debug, Clone, Copy)]
pub struct Subscription {
    /// `.rodata` 里被比较的事件名（snake_case）。
    pub name: &'static str,
    /// 事件判别值（`0x8000_0000_0000_0000 | tag`）。
    pub tag: u16,
    /// 处理方法的名字（原版 `impl GraphwarAudioControl` 的方法名）。
    pub handler: &'static str,
}

/// `GraphwarAudioControl::new` 里的四条订阅，按**代码顺序**（逐位）。
pub const SUBSCRIPTIONS: [Subscription; 4] = [
    Subscription { name: "effect_info_event", tag: EVENT_EFFECT_INFO, handler: "effect_info_event" },
    Subscription { name: "soldier_info_event", tag: EVENT_SOLDIER_INFO, handler: "soldier_info_event" },
    Subscription { name: "entity_removed_event", tag: EVENT_ENTITY_REMOVED, handler: "entity_removed_event" },
    Subscription { name: "game_state_info_event", tag: EVENT_GAME_STATE_INFO, handler: "game_state_event" },
];

/// `effect_info_event` 的载荷字段偏移：u8 特效种类。
pub const EFFECT_INFO_KIND_OFFSET: usize = 0x20;
/// `effect_info_event` 的载荷字段偏移：u32 值（原样进 [`EffectAudioData::value`]）。
pub const EFFECT_INFO_VALUE_OFFSET: usize = 0x1c;
/// `game_state_info_event` 的载荷字段偏移：u8 状态。
pub const GAME_STATE_OFFSET: usize = 0x08;
/// `game_state_event` 里"清空队列"的那个状态值。
pub const GAME_STATE_CLEAR: u8 = 1;

/// `Vec<EffectAudioData>` 在 `self` 里的字段偏移（cap 在前，`docs/112` §3.1）。
pub const QUEUE_CAP_OFFSET: usize = 0x00;
/// 同上：数据指针。
pub const QUEUE_PTR_OFFSET: usize = 0x08;
/// 同上：长度。
pub const QUEUE_LEN_OFFSET: usize = 0x10;

/// 用户静音标志 `self + 0xd0`（`set_muted` 写）。
pub const MUTED_OFFSET: usize = 0xd0;
/// 隐式静音标志 `self + 0xd1`（`set_hidden_muted` 写）。
pub const HIDDEN_MUTED_OFFSET: usize = 0xd1;

/// 主总线名（`set_bus_mute(get_bus_index("Master"), …)`，长度 6）。
pub const MASTER_BUS: &str = "Master";

/// `GraphwarTextureLoader` 句柄在 `self` 里的字段偏移（`+0x20`）。档位：**观测**。
pub const TEXTURE_LOADER_OFFSET: usize = 0x20;
/// 动态 `AudioStreamPlayer` 父节点在 `self` 里的字段偏移（`+0x60`）。档位：**观测**。
pub const SOUND_PARENT_OFFSET: usize = 0x60;
/// `MuteButton` 句柄在 `self` 里的字段偏移（`+0x70`）。档位：**观测**。
pub const MUTE_BUTTON_OFFSET: usize = 0x70;
/// `new` 中查找静音按钮的节点名。档位：**观测**。
pub const MUTE_BUTTON_NODE: &str = "MuteButton";
/// 静音图标资源路径（`TextureLoader+0x120`，`muted == true`）。档位：**观测**。
pub const MUTE_ICON_PATH: &str = "res://mute.svg";
/// 非静音图标资源路径（`TextureLoader+0x120`，`muted == false`）。档位：**观测**。
pub const UNMUTE_ICON_PATH: &str = "res://unmute.svg";

/// `process` 中 `humm` 每音频样本对应的游戏 tick 步长：`60.0 / 16000.0 = 0.00375`
///（位模式 `0x3b75_c28f`）。档位：**观测**。
pub const HUM_TICKS_PER_SAMPLE: f32 = 0.00375;
/// `process` 中 `humm` 斜率进 `expf` 前的乘数：`-0.5`。档位：**观测**。
pub const HUM_SLOPE_SCALE: f32 = -0.5;
/// `process` 中 `humm` 纵坐标归一化除数：`15.0`（棋盘半高）。档位：**观测**。
pub const HUM_HEIGHT_DIVISOR: f32 = 15.0;
/// `process` 中 `humm` 音高调制深度：`0.2`（位模式 `0x3e4c_cccd`）。档位：**观测**。
pub const HUM_MOD_DEPTH: f32 = 0.2;
/// `process` 中将 `(tick - active_tick)` 映射为采样点下标的每 tick 点数：`30.0`。档位：**观测**。
pub const HUM_POINTS_PER_TICK: f32 = 30.0;
/// `GraphwarTickHandler+0x28` 的暂停哨兵值（`1_000_000_000` ns）：暂停时跳过 `humm` 推帧。档位：**观测**。
pub const HUMM_PAUSED_SENTINEL: u32 = 1_000_000_000;

/// 一条待播记录：`EffectAudioData`，**24 = 0x18 字节**。
///
/// 内存形状（逐位，`madd x8, len, 0x18, ptr` + `stp q0, [entry]` + `str wX, [entry+0x10]`）：
///
/// ```text
/// +0x00  16 字节  Option<Gd<…>>   播放器/流句柄（play 侧用）
/// +0x10  u32      值               effect_info 的 payload+0x1c；其余两个事件恒 0
/// +0x14  bool     已启动          构造时 false
/// ```
///
/// 句柄本身不进本文件（这里只复原**可判定的数据结构**）；[`EffectAudioData::handle_slot`]
/// 记录它来源自哪个资源槽，足以钉住"这条记录该放哪个音"。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EffectAudioData {
    /// 句柄来源的资源槽（= 该条记录对应的音效）。
    pub slot: SoundSlot,
    /// payload 里的 u32 值（`effect_info` 的 `+0x1c`）。
    pub value: u32,
    /// 是否已启动（`+0x14`，构造时为 `false`）。
    pub started: bool,
}

impl EffectAudioData {
    /// 元素大小（字节），逐位：`mov w8, #0x18; madd x8, len, x8, ptr`。
    pub const SIZE: usize = 0x18;
    /// 值字段偏移。
    pub const VALUE_OFFSET: usize = 0x10;
    /// 已启动标志偏移。
    pub const STARTED_OFFSET: usize = 0x14;

    /// 构造（`EffectAudioData::new`，x86 `0x4bed70` / arm64 `0x4c4144`）。
    ///
    /// 原版这里还会 `set_stream(资源槽)` + `set_volume_db(槽的音量)`；本实现只留
    /// 可判定的部分：槽、值、未启动。
    pub const fn new(slot: SoundSlot, value: u32) -> Self {
        Self { slot, value, started: false }
    }

    /// 该记录对应的资源路径。
    pub const fn path(&self) -> &'static str {
        self.slot.path()
    }

    /// 该记录应设的音量（dB）。
    pub const fn volume_db(&self) -> f32 {
        self.slot.volume_db()
    }
}

/// `effect_info_event` 的 `kind → 槽` 映射（四臂落三槽，逐位）。
///
/// `0 → Explosion`、`1 → Squash`、`2` 与**其余所有值** → `Spark`。
pub const fn slot_for_effect_kind(kind: u8) -> SoundSlot {
    match kind {
        0 => SoundSlot::Explosion,
        1 => SoundSlot::Squash,
        _ => SoundSlot::Spark,
    }
}

/// `GraphwarAudioControl` 的可判定状态。
///
/// 原版整个结构体 **0xf0 = 240 字节**（构造助手 `0x5238c0` 的 `alloc(0xf0, 8)`），
/// 头部是 `Vec<EffectAudioData>`，5 个资源槽在 `+0x80…+0xc0`，两个静音字节在
/// `+0xd0/+0xd1`。这里只保留"能观测到行为"的那几项。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct GraphwarAudioControl {
    /// 待播队列（`Vec<EffectAudioData>`，`self + 0x00`）。
    pub queue: Vec<EffectAudioData>,
    /// 用户静音（`self + 0xd0`）。
    pub muted: bool,
    /// 隐式静音（`self + 0xd1`）。
    pub hidden_muted: bool,
}

impl GraphwarAudioControl {
    /// 结构体大小（逐位：`alloc(0xf0, 8)`）。
    pub const SIZE: usize = 0xf0;

    /// 空状态；`new` 还会载 6 个资源并订阅 4 条事件（见 [`SUBSCRIPTIONS`]）。
    pub fn new() -> Self {
        Self::default()
    }

    /// 队列里待播的条数。
    pub fn pending(&self) -> usize {
        self.queue.len()
    }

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
    /// 然后 `EffectAudioData::new(self, 玩家句柄, 资源句柄, -15.0, payload+0x1c)`
    /// （x86 `0x4bf1a7 call 0x4bed70` + `0x4bf199 movss xmm0,[0x1bb818]`=-15.0f），
    /// 最后 push 进 `Vec<EffectAudioData>`（元素 0x18，`0x4bf2a5 lea rcx,[r14+r14*2]` = len*3、
    /// `0x4bf2ae mov [rax+rcx*8+0x10],rdx` + `0x4bf2b7 movups [rax+rcx*8],xmm0` = 写 24 字节）。
    ///
    /// 档位：**观测**（四臂映射与全部立即数逐条有地址；`Option<Gd>` 的具体类型只到 `Node` ——
    /// arm64 的 `RawGd<T>::check_rtti` 里 `T` 被实例化成 `godot_core::…::Node`）。
    pub fn effect_info_event(&mut self, kind: u8, value: u32) -> EffectAudioData {
        // 0x4bf0b4 起的四臂：0/1/2/3 → Explosion/Squash/Spark/Spark。
        let slot = match kind {
            0 => SoundSlot::Explosion,
            1 => SoundSlot::Squash,
            // idx2 与 idx3 是**两条独立臂**，只是都落 `+0xa0`（`0x4bf0fb` / `0x4bf11f`）。
            2 | 3 => SoundSlot::Spark,
            // 跳表里没有这一格（idx>=4 的槽位是别的数据）⇒ 我方防御性归 Spark。
            _ => SoundSlot::Spark,
        };
        // 0x4bf192 mov r9d,[r14+0x1c]：值字段原样带入。
        let data = EffectAudioData::new(slot, value);
        self.queue.push(data);
        data
    }

    /// `on_effect_info` 是我方旧名，语义完全等于 [`Self::effect_info_event`]（保留以稳住既有测试）。
    pub fn on_effect_info(&mut self, kind: u8, value: u32) -> EffectAudioData {
        self.effect_info_event(kind, value)
    }

    /// `GraphwarAudioControl::soldier_info_event`（arm64 **`0x4c46f4`** / **216** B；
    /// x86 `0x4bf340` / 188 B）：入队 `pop`，值恒 0，音量 `0.0 dB`。
    ///
    /// 档位：**逐位**（音频槽表由 T58 定标：`pop` = 槽 `+0xb0` / 0 dB；见模块头 §1 与本文件
    /// `SoundSlot` 表）。**原版真名**就是 `soldier_info_event` —— 2026-11-28 T109 把它补成
    /// 真名入口：此前只有别名 [`Self::on_soldier_info`]，于是
    /// `fixtures/denom_outside.tsv` 按"我方模块里有 `fn soldier_info_event`"的名字判据
    /// 把这条判成 `real-missing`（**命名缺口**，不是行为缺口）。
    pub fn soldier_info_event(&mut self) -> EffectAudioData {
        let data = EffectAudioData::new(SoundSlot::Pop, 0);
        self.queue.push(data);
        data
    }

    /// 旧名（本仓库早期命名）→ 真名 [`Self::soldier_info_event`] 的零成本别名。
    pub fn on_soldier_info(&mut self) -> EffectAudioData {
        self.soldier_info_event()
    }

    /// `GraphwarAudioControl::entity_removed_event`（arm64 **`0x4c488c`** / **216** B；
    /// x86 `0x4bf480` / 193 B）：入队 `unpop`，值恒 0，音量 `-5.0 dB`。
    ///
    /// 档位：**逐位**（`unpop` = 槽 `+0xc0` / −5 dB，T58 定标）。真名入口，理由同上。
    pub fn entity_removed_event(&mut self) -> EffectAudioData {
        let data = EffectAudioData::new(SoundSlot::Unpop, 0);
        self.queue.push(data);
        data
    }

    /// 旧名 → 真名 [`Self::entity_removed_event`] 的零成本别名。
    pub fn on_entity_removed(&mut self) -> EffectAudioData {
        self.entity_removed_event()
    }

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
    /// 0x4bef53  slot 0x9bad68 -> 0x89b090        ; Option<Gd> 的释放（`release`）
    /// 0x4bef91  lea    rsi,"upcast_ref"(0xa)     ; 元素里的 `Option<Gd<Node>>` 析构路径
    /// 0x4bef70  add    rbx,0x18 / dec r15        ; 每次移动一个 **0x18** 字节元素
    /// ```
    ///
    /// ⇒ 语义 = **`state == 1` 时把队列清空**（元素 0x18 字节），其它状态一次比较就返回。
    /// 返回值（丢弃条数）是**我方**为了可测加出来的，原版 `game_state_event` 返回 `()`。
    ///
    /// 档位：**观测**（判别值、载荷偏移、清空顺序、元素步长全部有地址）。
    pub fn game_state_event(&mut self, state: u8) -> usize {
        // 0x4bef38：只看 `payload +0x8` 的一个字节，且只与 1 比较一次。
        if state != GAME_STATE_CLEAR {
            // 0x4bef3c jne 0x4befa1 ⇒ 直接 ret
            return 0;
        }
        let dropped = self.queue.len();
        // 0x4bef46：先写 len = 0，再按旧长度逐个 drop_in_place（顺序在反汇编里是"先清零后遍历"）。
        self.queue.clear();
        dropped
    }

    /// `on_game_state_info` 是我方旧名，语义完全等于 [`Self::game_state_event`]（保留以稳住既有测试）。
    pub fn on_game_state_info(&mut self, state: u8) -> usize {
        self.game_state_event(state)
    }

    /// 有效静音 = 两个标志相或（`orr w8, w19, w22; and w2, w8, #1`）。
    pub fn effective_mute(&self) -> bool {
        self.muted | self.hidden_muted
    }

    /// `set_muted(mute)`：写 `+0xd0`，再用 `mute | hidden` 设总线。
    pub fn set_muted(&mut self, mute: bool) -> bool {
        self.muted = mute;
        self.effective_mute()
    }

    /// `set_hidden_muted(hidden)`：写 `+0xd1`，再用 `hidden | muted` 设总线。
    pub fn set_hidden_muted(&mut self, hidden: bool) -> bool {
        self.hidden_muted = hidden;
        self.effective_mute()
    }

    /// `humm` 生成器一帧要推的样本数（`mix_rate * buffer_length`）。
    pub const fn hum_frames_per_buffer() -> usize {
        HUM_FRAMES_PER_BUFFER
    }

    /// i16 PCM 样本按满量程归一化到 `[-1, 1]`（原版 `push_buffer` 前的 `32767.0f` 除法）。
    pub fn normalize_pcm(sample: i16) -> f32 {
        f32::from(sample) / PCM_FULL_SCALE
    }

    /// `set_muted`（含宿主同步）：写 `+0xd0`，同步 `MuteButton` 图标并更新 `Master` 总线静音。
    /// 档位：**观测**。
    pub fn set_muted_with_host<H>(&mut self, mute: bool, host: &mut H) -> bool
    where
        H: AudioControlHost + ?Sized,
    {
        let effective = self.set_muted(mute);
        host.set_mute_button_icon(mute);
        host.set_master_bus_mute(effective);
        effective
    }

    /// `set_hidden_muted`（含宿主同步）：写 `+0xd1`，仅更新 `Master` 总线静音、**不改**
    /// `MuteButton` 图标。档位：**观测**。
    pub fn set_hidden_muted_with_host<H>(&mut self, hidden: bool, host: &mut H) -> bool
    where
        H: AudioControlHost + ?Sized,
    {
        let effective = self.set_hidden_muted(hidden);
        host.set_master_bus_mute(effective);
        effective
    }

    /// `GraphwarAudioControl::process`（Linux `0x4bfe10` / arm64 `0x4c5040`）。
    ///
    /// 按原版顺序执行三段：
    /// 1. 按 `host.active_functions_no_fade(now_tick)` 同步活跃 `humm` 生成器集合（新增 spawn，
    ///    结束 `queue_free`）；
    /// 2. 非暂停态（`tick_override_nanos != 1_000_000_000`）时，为每个活跃 `humm` 通道按当前
    ///    弹道点列与斜率/高度调制公式合成 PCM 帧并 `push_buffer`；
    /// 3. 泵送 `self.queue`：对 `now_tick >= entry.value && !is_playing && !started` 的条目触发
    ///    `play(0.0)` 并置 `started = true`，随后 `retain` 仅保留 `now_tick < entry.value || is_playing`，
    ///    被移出的条目交由宿主 `free_effect`（`queue_free()`）。
    ///
    /// 档位：**观测**。
    pub fn process<H>(&mut self, host: &mut H) -> AudioProcessReport
    where
        H: AudioControlHost + ?Sized,
    {
        let mut report = AudioProcessReport::default();
        if !host.has_game_client() {
            return report;
        }
        report.ran = true;

        let now_tick = host.now_tick();

        // --- Section 1: 同步活跃弹道对应的 humm 生成器 ---
        let active_ids = host.active_functions_no_fade(now_tick);
        for &id in &active_ids {
            if !host.has_humm_player(id) {
                host.spawn_humm_player(id, host.fractional_tick());
                report.humm_spawned.push(id);
            }
        }
        let existing_ids = host.humm_player_ids();
        for id in existing_ids {
            if !active_ids.contains(&id) {
                host.free_humm_player(id);
                report.humm_freed.push(id);
            }
        }

        // --- Section 2: 非暂停态下为每个活跃 humm 生成器推送调制 PCM 帧 ---
        if host.tick_override_nanos() != HUMM_PAUSED_SENTINEL {
            let humm_ids = host.humm_player_ids();
            for id in humm_ids {
                let avail = host.humm_frames_available(id);
                if avail == 0 {
                    continue;
                }
                if let Some((active_tick, points)) = host.function_trajectory(id) {
                    let pushed = host.pump_humm_frames(id, active_tick, &points, avail);
                    report.humm_frames_pushed += pushed;
                }
            }
        }

        // --- Section 3: EffectAudioData 队列触发播放与 retain 清理 ---
        for (idx, item) in self.queue.iter_mut().enumerate() {
            if now_tick < item.value {
                continue;
            }
            if host.is_effect_playing(idx) || item.started {
                continue;
            }
            host.play_effect(idx);
            item.started = true;
            report.effects_started += 1;
        }

        // 与原版 Vec::retain 同谓词：保留 `now_tick < value || is_playing`，
        // 被移除者在 Drop 中释放节点（queue_free）。
        let mut keep = Vec::with_capacity(self.queue.len());
        let mut removed_indices = Vec::new();
        for (idx, item) in self.queue.iter().enumerate() {
            if now_tick < item.value || host.is_effect_playing(idx) {
                keep.push(*item);
            } else {
                removed_indices.push(idx);
            }
        }
        // 从后往前移除宿主播放器，保证索引稳定。
        for &idx in removed_indices.iter().rev() {
            host.free_effect(idx);
            report.effects_freed += 1;
        }
        self.queue = keep;

        report
    }
}

/// 单个活跃弹道 `humm` 生成器的相位状态（供 `process` 第 2 段连续推进）。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct HummStreamState {
    /// `humm.wav` PCM 缓冲中的当前浮点读指针（循环取模）。
    pub phase: f32,
    /// 创建播放器时的基准分数 tick。
    pub base_tick: f32,
    /// 本通道已累计推进的样本 tick 偏移（每样本 `+0.00375`）。
    pub sample_tick_offset: f32,
}

impl HummStreamState {
    /// 以创建时刻的分数 tick 初始化状态。
    pub const fn new(base_tick: f32) -> Self {
        Self {
            phase: 0.0,
            base_tick,
            sample_tick_offset: 0.0,
        }
    }
}

/// 计算单个音频样本的 `humm` 相位步进（**观测**，arm64 `process` PCM 循环逐指令还原）：
///
/// ```text
/// slope      = (cur.1 - prev.1) / (cur.0 - prev.0)
/// sigmoid    = 2.0 / (exp(-0.5 * slope) + 1.0) - 1.0
/// phase_step = (cur.1 / 15.0 + sigmoid) * 0.2 + 1.0
/// ```
pub fn humm_phase_step(prev: (f64, f64), cur: (f64, f64)) -> f32 {
    let slope = ((cur.1 - prev.1) / (cur.0 - prev.0)) as f32;
    let sigmoid = 2.0_f32 / ((HUM_SLOPE_SCALE * slope).exp() + 1.0_f32) - 1.0_f32;
    ((cur.1 as f32 / HUM_HEIGHT_DIVISOR) + sigmoid) * HUM_MOD_DEPTH + 1.0_f32
}

/// 对 `i16` PCM 数组做带首尾回绕的线性插值并按 `32767.0f` 归一化（**观测**）。
pub fn sample_humm_pcm_i16(samples: &[i16], phase: f32) -> f32 {
    let len = samples.len();
    if len == 0 {
        return 0.0;
    }
    let idx = (phase.max(0.0) as usize) % len;
    let frac = (phase - phase.trunc()).abs();
    let next = if idx + 1 == len { 0 } else { idx + 1 };
    let s0 = GraphwarAudioControl::normalize_pcm(samples[idx]);
    let s1 = GraphwarAudioControl::normalize_pcm(samples[next]);
    (1.0_f32 - frac) * s0 + frac * s1
}

/// 对已归一化 `f32` PCM 数组（`audio_wav::decode_wav` 产物）做同口径线性插值。
pub fn sample_humm_pcm_f32(samples: &[f32], phase: f32) -> f32 {
    let len = samples.len();
    if len == 0 {
        return 0.0;
    }
    let idx = (phase.max(0.0) as usize) % len;
    let frac = (phase - phase.trunc()).abs();
    let next = if idx + 1 == len { 0 } else { idx + 1 };
    (1.0_f32 - frac) * samples[idx] + frac * samples[next]
}

/// 按原版 `process` 第 2 段为指定活跃弹道合成 `frames_available` 帧立体声 `(v, v)` 采样（`i16` 源）。
pub fn synthesize_humm_frames_i16(
    samples: &[i16],
    points: &[(f64, f64)],
    active_tick: u32,
    state: &mut HummStreamState,
    frames_available: usize,
) -> Vec<(f32, f32)> {
    let mut out = Vec::with_capacity(frames_available);
    if samples.is_empty() || points.len() < 2 {
        return out;
    }
    for _ in 0..frames_available {
        state.sample_tick_offset += HUM_TICKS_PER_SAMPLE;
        let t = state.base_tick + state.sample_tick_offset;
        let pt_idx = (((t - active_tick as f32).max(0.0) * HUM_POINTS_PER_TICK) as usize)
            .min(points.len());
        if pt_idx < 2 {
            continue;
        }
        let step = humm_phase_step(points[pt_idx - 2], points[pt_idx - 1]);
        state.phase += step;
        let v = sample_humm_pcm_i16(samples, state.phase);
        out.push((v, v));
    }
    out
}

/// 同 [`synthesize_humm_frames_i16`]，输入为已归一化的 `f32` PCM 数组。
pub fn synthesize_humm_frames_f32(
    samples: &[f32],
    points: &[(f64, f64)],
    active_tick: u32,
    state: &mut HummStreamState,
    frames_available: usize,
) -> Vec<(f32, f32)> {
    let mut out = Vec::with_capacity(frames_available);
    if samples.is_empty() || points.len() < 2 {
        return out;
    }
    for _ in 0..frames_available {
        state.sample_tick_offset += HUM_TICKS_PER_SAMPLE;
        let t = state.base_tick + state.sample_tick_offset;
        let pt_idx = (((t - active_tick as f32).max(0.0) * HUM_POINTS_PER_TICK) as usize)
            .min(points.len());
        if pt_idx < 2 {
            continue;
        }
        let step = humm_phase_step(points[pt_idx - 2], points[pt_idx - 1]);
        state.phase += step;
        let v = sample_humm_pcm_f32(samples, state.phase);
        out.push((v, v));
    }
    out
}

/// 将原版 `res://sounds/<file>` 转为 `[原路径, "<assets_root>/sounds/<file>"]` 候选表。
pub fn audio_asset_candidates(assets_root: &str, res_path: &str) -> Vec<String> {
    let rel = res_path.strip_prefix("res://").unwrap_or(res_path);
    vec![res_path.to_string(), format!("{assets_root}/{rel}")]
}

/// `GraphwarAudioControl::process` 与静音操作所需的宿主能力（纯逻辑可测 + Godot 宿主实现）。
pub trait AudioControlHost {
    /// 当前是否存在活跃 `GraphwarGameClient`。
    fn has_game_client(&self) -> bool;
    /// `GraphwarTickHandler` 当前整数 tick。
    fn now_tick(&self) -> u32;
    /// `GraphwarTickHandler` 当前分数 tick。
    fn fractional_tick(&self) -> f32;
    /// `GraphwarTickHandler+0x28` 暂停覆盖纳秒值（`1_000_000_000` 为暂停）。
    fn tick_override_nanos(&self) -> u32;

    /// `GraphwarFunctionManager::get_active_functions_on_tick_no_fade(now_tick)`。
    fn active_functions_no_fade(&self, now_tick: u32) -> Vec<u32>;
    /// 是否已为该弹道创建了 `humm` 生成器播放器。
    fn has_humm_player(&self, id: u32) -> bool;
    /// 当前全部已创建的 `humm` 播放器键。
    fn humm_player_ids(&self) -> Vec<u32>;
    /// 为弹道创建 `AudioStreamPlayer` + `AudioStreamGenerator`（16000 Hz / 0.1 s）并启动播放。
    fn spawn_humm_player(&mut self, id: u32, base_tick: f32);
    /// 销毁并释放（`queue_free()`）结束的 `humm` 播放器。
    fn free_humm_player(&mut self, id: u32);
    /// `AudioStreamGeneratorPlayback::get_frames_available()`。
    fn humm_frames_available(&mut self, id: u32) -> usize;
    /// 取弹道的 `(active_tick, points)` 供 `humm` 音高调制。
    fn function_trajectory(&self, id: u32) -> Option<(u32, Vec<(f64, f64)>)>;
    /// 为该 `humm` 播放器合成并推送最多 `frames_available` 帧，返回实际推送帧数。
    fn pump_humm_frames(
        &mut self,
        id: u32,
        active_tick: u32,
        points: &[(f64, f64)],
        frames_available: usize,
    ) -> usize;

    /// 第 `index` 条 `EffectAudioData` 对应的 `AudioStreamPlayer::is_playing()`。
    fn is_effect_playing(&self, index: usize) -> bool;
    /// 对第 `index` 条 `EffectAudioData` 调用 `AudioStreamPlayer::play(0.0)`。
    fn play_effect(&mut self, index: usize);
    /// 释放并移出第 `index` 条已完成的一次性音效播放器（`queue_free()`）。
    fn free_effect(&mut self, index: usize);

    /// `AudioServer::set_bus_mute(get_bus_index("Master"), muted)`。
    fn set_master_bus_mute(&mut self, muted: bool);
    /// 刷新 `MuteButton` 图标（仅 `set_muted` 调用；`set_hidden_muted` 不调用）。
    fn set_mute_button_icon(&mut self, muted: bool);
}

/// 单帧 `GraphwarAudioControl::process` 的执行摘要（供诊断与外部真值测试使用）。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct AudioProcessReport {
    /// 是否越过了 `has_game_client` 闸门。
    pub ran: bool,
    /// 本帧新创建的 `humm` 弹道 id。
    pub humm_spawned: Vec<u32>,
    /// 本帧销毁释放的 `humm` 弹道 id。
    pub humm_freed: Vec<u32>,
    /// 本帧通过 `push_buffer` 推送的总帧数。
    pub humm_frames_pushed: usize,
    /// 本帧新触发 `play(0.0)` 的一次性音效条数。
    pub effects_started: usize,
    /// 本帧被 `retain` 移出并释放的一次性音效条数。
    pub effects_freed: usize,
}

// ---------------------------------------------------------------------------
// 7. 实时 Godot 宿主接缝（Wave 2B 替代 `client/src/audio/gw_audio.gd`）
// ---------------------------------------------------------------------------

/// `GraphwarAudioControl` 的实时 Godot 宿主（仅 `gdext-bindings` 启用）。
///
/// 完整承接原版：
/// * 5 个静态音量资源槽（`+0x80/+0x90/+0xa0 = -15 dB`、`+0xb0 = 0 dB`、`+0xc0 = -5 dB`）；
/// * 动态创建/释放挂在 `parent` 节点下的 `AudioStreamPlayer`；
/// * `AudioStreamGenerator`（16000 Hz / 0.1 s）+ 音高调制 `humm.wav` PCM 泵；
/// * `AudioServer::set_bus_mute("Master", muted | hidden_muted)` 与 `MuteButton` 图标同步。
#[cfg(feature = "gdext-bindings")]
pub mod godot_host {
    use std::collections::BTreeMap;

    use godot::classes::{
        AudioServer, AudioStream, AudioStreamGenerator, AudioStreamGeneratorPlayback,
        AudioStreamPlayer, Button, FileAccess, Node, ResourceLoader, Texture2D,
    };
    use godot::obj::Singleton;
    use godot::prelude::*;

    use super::{
        audio_asset_candidates, synthesize_humm_frames_f32, AudioControlHost, AudioProcessReport,
        EffectAudioData, GraphwarAudioControl, HummStreamState, SoundSlot, HUM_BUFFER_LENGTH,
        HUM_MIX_RATE, MASTER_BUS, SFX_HUMM,
    };

    const DEFAULT_ASSETS_ROOT: &str = "res://assets";

    struct LiveHummPlayer {
        player: Gd<AudioStreamPlayer>,
        state: HummStreamState,
    }

    /// 供 `GodotAudioControl::process` 传入的当前帧活跃弹道快照。
    #[derive(Debug, Clone)]
    pub struct ActiveFunctionSnapshot {
        pub id: u32,
        pub active_tick: u32,
        pub points: Vec<(f64, f64)>,
    }

    /// 单次音效触发记录（供诊断与自检读取）。
    #[derive(Debug, Clone, Copy, PartialEq)]
    pub struct AudioPlayedRecord {
        pub slot: SoundSlot,
        pub event: &'static str,
        pub start_tick: u32,
        pub volume_db: f32,
        pub loaded: bool,
    }

    /// 实时 Godot 音频控制器宿主。
    pub struct GodotAudioControl {
        /// 核心状态与队列（与纯 Rust 单元测试共用同一状态机）。
        pub core: GraphwarAudioControl,
        /// 动态 `AudioStreamPlayer` 的父节点。
        parent: Gd<Node>,
        /// `MuteButton` 句柄。
        mute_button: Option<Gd<Button>>,
        /// `(unmute_icon, mute_icon)`（来自 `GraphwarTextureLoader`）。
        mute_icons: (Option<Gd<Texture2D>>, Option<Gd<Texture2D>>),
        /// 5 个一次性音效资源槽（按 `SoundSlot::ALL` 顺序）。
        slot_streams: [Option<Gd<AudioStream>>; 5],
        /// 已归一化的 `humm.wav` 单声道 PCM 样本（由 `audio_wav::decode_wav` 解析）。
        humm_pcm: Vec<f32>,
        /// 与 `core.queue` 一一对应的 `AudioStreamPlayer` 句柄。
        effect_players: Vec<Option<Gd<AudioStreamPlayer>>>,
        /// 活跃弹道的 `humm` 生成器播放器表。
        humm_players: BTreeMap<u32, LiveHummPlayer>,
        /// 加载失败的资源路径（用于诊断，缺资产时静默降级不崩）。
        missing_assets: Vec<String>,
        /// 已触发的事件音频日志（仅作诊断观测）。
        played_log: Vec<AudioPlayedRecord>,
    }

    impl GodotAudioControl {
        /// 构造并加载 5 个静态音效资源槽与 `humm.wav` PCM。
        pub fn new(parent: Gd<Node>, assets_root: Option<&str>) -> Self {
            let root = assets_root.unwrap_or(DEFAULT_ASSETS_ROOT);
            let mut missing_assets = Vec::new();
            let mut slot_streams: [Option<Gd<AudioStream>>; 5] = [None, None, None, None, None];

            let mut loader = ResourceLoader::singleton();
            for (idx, slot) in SoundSlot::ALL.iter().enumerate() {
                let mut loaded = None;
                for candidate in audio_asset_candidates(root, slot.path()) {
                    if FileAccess::file_exists(&candidate) && loader.exists(&candidate) {
                        if let Some(res) = loader.load(&candidate) {
                            if let Ok(stream) = res.try_cast::<AudioStream>() {
                                loaded = Some(stream);
                                break;
                            }
                        }
                    }
                }
                if loaded.is_none() {
                    missing_assets.push(slot.path().to_string());
                }
                slot_streams[idx] = loaded;
            }

            let mut humm_pcm = Vec::new();
            for candidate in audio_asset_candidates(root, SFX_HUMM) {
                if FileAccess::file_exists(&candidate) {
                    let bytes = FileAccess::get_file_as_bytes(&candidate);
                    if let Ok(pcm) = crate::_scaffold::audio_wav::decode_wav(bytes.as_slice()) {
                        humm_pcm = pcm.samples;
                        break;
                    }
                }
            }
            if humm_pcm.is_empty() {
                missing_assets.push(SFX_HUMM.to_string());
            }

            Self {
                core: GraphwarAudioControl::new(),
                parent,
                mute_button: None,
                mute_icons: (None, None),
                slot_streams,
                humm_pcm,
                effect_players: Vec::new(),
                humm_players: BTreeMap::new(),
                missing_assets,
                played_log: Vec::new(),
            }
        }

        /// 绑定 `MuteButton` 与 `(unmute, mute)` 图标贴图。
        pub fn attach_mute_button(
            &mut self,
            button: Gd<Button>,
            unmute_icon: Option<Gd<Texture2D>>,
            mute_icon: Option<Gd<Texture2D>>,
        ) {
            self.mute_button = Some(button);
            self.mute_icons = (unmute_icon, mute_icon);
        }

        /// 加载失败的资产路径列表（缺资产静默降级）。
        pub fn missing_assets(&self) -> &[String] {
            &self.missing_assets
        }

        /// 指定资源槽是否成功载入 `AudioStream`。
        pub fn slot_loaded(&self, slot: SoundSlot) -> bool {
            self.slot_streams[Self::slot_index(slot)].is_some()
        }

        /// `humm.wav` PCM 是否已加载。
        pub fn humm_loaded(&self) -> bool {
            !self.humm_pcm.is_empty()
        }

        /// `humm.wav` 解码后的单声道采样点数。
        pub fn humm_sample_count(&self) -> usize {
            self.humm_pcm.len()
        }

        /// 成功加载的原版音频资产总数（最多 6 条：5 槽 MP3 + `humm.wav`）。
        pub fn loaded_asset_count(&self) -> usize {
            let slots = self.slot_streams.iter().filter(|s| s.is_some()).count();
            slots + usize::from(!self.humm_pcm.is_empty())
        }

        /// 当前是否存在活跃的 `humm` 生成器播放器。
        pub fn has_active_humm_players(&self) -> bool {
            !self.humm_players.is_empty()
        }

        /// 诊断：读取当前队列中各有效 `AudioStreamPlayer` 的真实 `(slot, volume_db)`。
        pub fn active_effect_player_volumes(&self) -> Vec<(SoundSlot, f32)> {
            self.core
                .queue
                .iter()
                .zip(self.effect_players.iter())
                .filter_map(|(data, opt)| {
                    let p = opt.as_ref()?;
                    if p.is_instance_valid() {
                        Some((data.slot, p.get_volume_db()))
                    } else {
                        None
                    }
                })
                .collect()
        }

        /// 已触发的事件音频记录列表。
        pub fn played_log(&self) -> &[AudioPlayedRecord] {
            &self.played_log
        }

        /// 清空已触发的事件音频记录。
        pub fn clear_played_log(&mut self) {
            self.played_log.clear();
        }

        /// 立即停止并 `queue_free()` 全部一次性音效与 `humm` 生成器播放器。
        pub fn stop_all(&mut self) {
            self.core.queue.clear();
            for mut p in self.effect_players.drain(..).flatten() {
                if p.is_instance_valid() {
                    p.stop();
                    p.queue_free();
                }
            }
            let humm_entries: Vec<LiveHummPlayer> =
                std::mem::take(&mut self.humm_players).into_values().collect();
            for mut entry in humm_entries {
                if entry.player.is_instance_valid() {
                    entry.player.stop();
                    entry.player.queue_free();
                }
            }
        }

        fn slot_index(slot: SoundSlot) -> usize {
            match slot {
                SoundSlot::Explosion => 0,
                SoundSlot::Squash => 1,
                SoundSlot::Spark => 2,
                SoundSlot::Pop => 3,
                SoundSlot::Unpop => 4,
            }
        }

        fn spawn_effect_player(&mut self, data: EffectAudioData, event: &'static str) -> bool {
            let stream = self.slot_streams[Self::slot_index(data.slot)].clone();
            let loaded = stream.is_some();
            self.played_log.push(AudioPlayedRecord {
                slot: data.slot,
                event,
                start_tick: data.value,
                volume_db: data.volume_db(),
                loaded,
            });
            let Some(stream) = stream else {
                self.effect_players.push(None);
                return false;
            };
            let mut player = AudioStreamPlayer::new_alloc();
            self.parent.add_child(&player);
            player.set_stream(&stream);
            player.set_volume_db(data.volume_db());
            self.effect_players.push(Some(player));
            true
        }

        /// `effect_info_event`（44）：入队并创建对应槽位与 `-15 dB` 音量的 `AudioStreamPlayer`。
        pub fn effect_info_event(&mut self, kind: u8, start_tick: u32) -> EffectAudioData {
            let data = self.core.effect_info_event(kind, start_tick);
            self.spawn_effect_player(data, "effect_info_event");
            data
        }

        /// `soldier_info_event`（15）：入队 `pop.mp3`（`0 dB`）。
        pub fn soldier_info_event(&mut self) -> EffectAudioData {
            let data = self.core.soldier_info_event();
            self.spawn_effect_player(data, "soldier_info_event");
            data
        }

        /// `entity_removed_event`（14）：入队 `unpop.mp3`（`-5 dB`）。
        pub fn entity_removed_event(&mut self) -> EffectAudioData {
            let data = self.core.entity_removed_event();
            self.spawn_effect_player(data, "entity_removed_event");
            data
        }

        /// `game_state_event`（30）：`state == 1` 时清空队列并 `queue_free()` 所有待播播放器。
        pub fn game_state_event(&mut self, state: u8) -> usize {
            let dropped = self.core.game_state_event(state);
            if dropped > 0 {
                for player in self.effect_players.drain(..).flatten() {
                    let mut p = player;
                    if p.is_instance_valid() {
                        p.queue_free();
                    }
                }
            }
            dropped
        }

        fn apply_master_bus_mute(muted: bool) {
            let mut server = AudioServer::singleton();
            let bus = server.get_bus_index(MASTER_BUS);
            if bus >= 0 {
                server.set_bus_mute(bus, muted);
            }
        }

        fn apply_mute_button_icon(&mut self, muted: bool) {
            let icon = if muted {
                self.mute_icons.1.as_ref()
            } else {
                self.mute_icons.0.as_ref()
            };
            if let (Some(btn), Some(tex)) = (self.mute_button.as_mut(), icon) {
                if btn.is_instance_valid() {
                    btn.set_button_icon(tex);
                }
            }
        }

        /// `set_muted`：写 `+0xd0`，刷新 `MuteButton` 图标并更新 `Master` 总线静音。
        pub fn set_muted(&mut self, mute: bool) -> bool {
            let effective = self.core.set_muted(mute);
            self.apply_mute_button_icon(mute);
            Self::apply_master_bus_mute(effective);
            effective
        }

        /// `set_hidden_muted`：写 `+0xd1`，仅更新 `Master` 总线静音、不改 `MuteButton`。
        pub fn set_hidden_muted(&mut self, hidden: bool) -> bool {
            let effective = self.core.set_hidden_muted(hidden);
            Self::apply_master_bus_mute(effective);
            effective
        }

        /// 每帧驱动：调用核心 [`GraphwarAudioControl::process`] 完成 `humm` 合成与队列清理。
        pub fn process(
            &mut self,
            has_game_client: bool,
            now_tick: u32,
            fractional_tick: f32,
            tick_override_nanos: u32,
            active_functions: &[ActiveFunctionSnapshot],
        ) -> AudioProcessReport {
            let mut core = std::mem::take(&mut self.core);
            let mut adapter = LiveAudioHostAdapter {
                host: self,
                has_game_client,
                now_tick,
                fractional_tick,
                tick_override_nanos,
                active_functions,
            };
            let report = core.process(&mut adapter);
            self.core = core;
            report
        }
    }

    struct LiveAudioHostAdapter<'a> {
        host: &'a mut GodotAudioControl,
        has_game_client: bool,
        now_tick: u32,
        fractional_tick: f32,
        tick_override_nanos: u32,
        active_functions: &'a [ActiveFunctionSnapshot],
    }

    impl AudioControlHost for LiveAudioHostAdapter<'_> {
        fn has_game_client(&self) -> bool {
            self.has_game_client
        }

        fn now_tick(&self) -> u32 {
            self.now_tick
        }

        fn fractional_tick(&self) -> f32 {
            self.fractional_tick
        }

        fn tick_override_nanos(&self) -> u32 {
            self.tick_override_nanos
        }

        fn active_functions_no_fade(&self, _now_tick: u32) -> Vec<u32> {
            self.active_functions.iter().map(|f| f.id).collect()
        }

        fn has_humm_player(&self, id: u32) -> bool {
            self.host.humm_players.contains_key(&id)
        }

        fn humm_player_ids(&self) -> Vec<u32> {
            self.host.humm_players.keys().copied().collect()
        }

        fn spawn_humm_player(&mut self, id: u32, base_tick: f32) {
            let mut player = AudioStreamPlayer::new_alloc();
            self.host.parent.add_child(&player);
            let mut gen = AudioStreamGenerator::new_gd();
            gen.set_mix_rate(HUM_MIX_RATE);
            gen.set_buffer_length(HUM_BUFFER_LENGTH);
            player.set_stream(&gen);
            player.play();
            self.host.humm_players.insert(
                id,
                LiveHummPlayer {
                    player,
                    state: HummStreamState::new(base_tick),
                },
            );
        }

        fn free_humm_player(&mut self, id: u32) {
            if let Some(mut entry) = self.host.humm_players.remove(&id) {
                if entry.player.is_instance_valid() {
                    entry.player.queue_free();
                }
            }
        }

        fn humm_frames_available(&mut self, id: u32) -> usize {
            let Some(entry) = self.host.humm_players.get_mut(&id) else {
                return 0;
            };
            let Some(pb) = entry.player.get_stream_playback() else {
                return 0;
            };
            let Ok(gen_pb) = pb.try_cast::<AudioStreamGeneratorPlayback>() else {
                return 0;
            };
            gen_pb.get_frames_available().max(0) as usize
        }

        fn function_trajectory(&self, id: u32) -> Option<(u32, Vec<(f64, f64)>)> {
            self.active_functions
                .iter()
                .find(|f| f.id == id)
                .map(|f| (f.active_tick, f.points.clone()))
        }

        fn pump_humm_frames(
            &mut self,
            id: u32,
            active_tick: u32,
            points: &[(f64, f64)],
            frames_available: usize,
        ) -> usize {
            let humm_pcm = &self.host.humm_pcm;
            let Some(entry) = self.host.humm_players.get_mut(&id) else {
                return 0;
            };
            let frames = synthesize_humm_frames_f32(
                humm_pcm,
                points,
                active_tick,
                &mut entry.state,
                frames_available,
            );
            if frames.is_empty() {
                return 0;
            }
            let Some(pb) = entry.player.get_stream_playback() else {
                return 0;
            };
            let Ok(mut gen_pb) = pb.try_cast::<AudioStreamGeneratorPlayback>() else {
                return 0;
            };
            let mut packed = PackedVector2Array::new();
            packed.resize(frames.len());
            for (i, (l, r)) in frames.iter().enumerate() {
                packed[i] = Vector2::new(*l, *r);
            }
            gen_pb.push_buffer(&packed);
            frames.len()
        }

        fn is_effect_playing(&self, index: usize) -> bool {
            self.host
                .effect_players
                .get(index)
                .and_then(|opt| opt.as_ref())
                .is_some_and(|p| p.is_instance_valid() && p.is_playing())
        }

        fn play_effect(&mut self, index: usize) {
            if let Some(Some(player)) = self.host.effect_players.get_mut(index) {
                if player.is_instance_valid() {
                    player.play();
                }
            }
        }

        fn free_effect(&mut self, index: usize) {
            if index < self.host.effect_players.len() {
                if let Some(mut player) = self.host.effect_players.remove(index) {
                    if player.is_instance_valid() {
                        player.queue_free();
                    }
                }
            }
        }

        fn set_master_bus_mute(&mut self, muted: bool) {
            GodotAudioControl::apply_master_bus_mute(muted);
        }

        fn set_mute_button_icon(&mut self, muted: bool) {
            self.host.apply_mute_button_icon(muted);
        }
    }
}

#[cfg(test)]
mod inline_tests {
    use super::*;

    #[test]
    fn slot_offsets_are_the_five_fields() {
        assert_eq!(SoundSlot::ALL.map(|s| s.offset()), [0x80, 0x90, 0xa0, 0xb0, 0xc0]);
        for w in SoundSlot::ALL.windows(2) {
            assert_eq!(w[1].offset() - w[0].offset(), SoundSlot::STRIDE);
        }
    }

    #[test]
    fn queue_element_is_24_bytes() {
        assert_eq!(EffectAudioData::SIZE, 0x18);
        assert_eq!(core::mem::size_of::<u32>() + core::mem::size_of::<bool>(), 5);
    }

    #[test]
    fn kind_to_slot_matches_the_four_arms() {
        assert_eq!(slot_for_effect_kind(0), SoundSlot::Explosion);
        assert_eq!(slot_for_effect_kind(1), SoundSlot::Squash);
        assert_eq!(slot_for_effect_kind(2), SoundSlot::Spark);
        assert_eq!(slot_for_effect_kind(3), SoundSlot::Spark);
        assert_eq!(slot_for_effect_kind(255), SoundSlot::Spark);
    }

    /// `effect_info_event`（x86 `0x4bf090`）的跳表 4 臂：`0→+0x80 / 1→+0x90 / 2→+0xa0 / 3→+0xa0`。
    ///
    /// 期望值来自 `0x1c27bc` 的 int32 表项（`idx0→0x4bf0cc`、`idx1→0x4bf14e`、
    /// `idx2→0x4bf0fb`、`idx3→0x4bf11f`）与每条臂的 `lea rdi,[rbx+slot]` 立即数。
    #[test]
    fn effect_info_event_uses_the_four_arm_jump_table() {
        let mut a = GraphwarAudioControl::default();
        assert_eq!(a.effect_info_event(0, 7).slot.offset(), 0x80);
        assert_eq!(a.effect_info_event(1, 8).slot.offset(), 0x90);
        assert_eq!(a.effect_info_event(2, 9).slot.offset(), 0xa0);
        assert_eq!(a.effect_info_event(3, 10).slot.offset(), 0xa0);
        assert_eq!(a.pending(), 4);
        // 值字段原样带入（`0x4bf192 mov r9d,[r14+0x1c]`）。
        assert_eq!(a.queue[0].value, 7);
        assert_eq!(a.queue[3].value, 10);
        // 三个特效槽的音量都是 -15.0 dB（`0x4bf199 movss xmm0,[0x1bb818]`）。
        assert_eq!(a.queue[0].volume_db(), -15.0);
        assert_eq!(a.queue[1].volume_db(), -15.0);
        assert_eq!(a.queue[2].volume_db(), -15.0);
    }

    /// `game_state_event`（x86 `0x4bef20`）：**只有** `state == 1` 才清空队列（`0x4bef38 cmp byte[rsi+8],1`）。
    #[test]
    fn game_state_event_clears_only_on_state_one() {
        let mut a = GraphwarAudioControl::default();
        a.effect_info_event(0, 1);
        a.effect_info_event(2, 2);
        assert_eq!(a.game_state_event(0), 0, "state 0 不动队列");
        assert_eq!(a.pending(), 2);
        assert_eq!(a.game_state_event(2), 0, "state 2 也不动");
        assert_eq!(a.pending(), 2);
        assert_eq!(a.game_state_event(GAME_STATE_CLEAR), 2, "state 1 清空并返回条数");
        assert_eq!(a.pending(), 0);
    }
}
