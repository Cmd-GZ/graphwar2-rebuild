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

/// `res://sounds/explosion.mp3`（`.rodata` 里无 NUL，长度 26）。
use crate::graphwar_event as ge;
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
    /// 常量和调用地址见 `docs/17-resources.md` §3.1。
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
    Subscription {
        name: "effect_info_event",
        tag: EVENT_EFFECT_INFO,
        handler: "effect_info_event",
    },
    Subscription {
        name: "soldier_info_event",
        tag: EVENT_SOLDIER_INFO,
        handler: "soldier_info_event",
    },
    Subscription {
        name: "entity_removed_event",
        tag: EVENT_ENTITY_REMOVED,
        handler: "entity_removed_event",
    },
    Subscription {
        name: "game_state_info_event",
        tag: EVENT_GAME_STATE_INFO,
        handler: "game_state_event",
    },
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
/// `GraphwarTickHandler+0x28` 为 None 时的纳秒标记。Linux 0x4c041e 等于此值才推帧。
pub const HUMM_RUNNING_NANOS: u32 = crate::graphwar_tick_handler::NANOS_PER_SECOND;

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
#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EffectAudioData<P = SoundSlot> {
    /// 实机为 Gd<AudioStreamPlayer>。
    pub slot: P,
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

    /// 纯逻辑记录。实机的 `new` 还要建立播放器并写入资源与初始增益。
    pub const fn from_slot(slot: SoundSlot, value: u32) -> Self {
        Self {
            slot,
            value,
            started: false,
        }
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

/// Linux `0x5238c0` 构造 Rc<RefCell<GraphwarAudioControl>>。分配 0xf0 字节，
/// 实体从分配地址 +0x18 开始。引擎资源块占 +0x18..+0xd0，逻辑测试时可为空。
#[repr(C)]
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GraphwarAudioControl<P = SoundSlot, R = ()> {
    /// `0x4c0c3a` 取长度，`0x4c0c4f` 取数据指针。
    pub queue: Vec<EffectAudioData<P>>,
    resources: R,
    /// 用户静音（`self + 0xd0`）。
    pub muted: bool,
    /// 隐式静音（`self + 0xd1`）。
    pub hidden_muted: bool,
}

/// Resources used by the event callbacks. The queue owns each returned player.
/// A host without a scene stores the sound identifier in its place.
pub trait AudioOutput<P> {
    fn create_effect(&mut self, slot: SoundSlot, value: u32) -> EffectAudioData<P>;
    fn mute_icon(&mut self, _: bool) {}
    fn master_mute(&mut self, _: bool) {}
}

impl AudioOutput<SoundSlot> for () {
    fn create_effect(&mut self, slot: SoundSlot, value: u32) -> EffectAudioData {
        EffectAudioData::from_slot(slot, value)
    }
}

impl Default for GraphwarAudioControl {
    fn default() -> Self {
        Self::with_resources(())
    }
}

impl<P, R> GraphwarAudioControl<P, R> {
    pub fn with_resources(resources: R) -> Self {
        Self {
            queue: Vec::new(),
            resources,
            muted: false,
            hidden_muted: false,
        }
    }

    pub fn pending(&self) -> usize {
        self.queue.len()
    }

    /// 有效静音 = 两个标志相或（`orr w8, w19, w22; and w2, w8, #1`）。
    pub fn effective_mute(&self) -> bool {
        self.muted | self.hidden_muted
    }
}

impl<P, R: AudioOutput<P>> GraphwarAudioControl<P, R> {
    /// `set_muted(mute)`：写 `+0xd0`，再用 `mute | hidden` 设总线。
    pub fn set_muted(&mut self, mute: bool) -> bool {
        self.muted = mute;
        self.resources.mute_icon(mute);
        self.update_muted()
    }

    /// `set_hidden_muted(hidden)`（Linux 0x4bf000，arm64 0x4c439c）：写 `+0xd1`，再用 `hidden | muted` 设总线。
    pub fn set_hidden_muted(&mut self, hidden: bool) -> bool {
        self.hidden_muted = hidden;
        self.update_muted()
    }

    /// Windows 0xce7d0 取两个标志，查找 Master，总线更新不涉及图标。
    /// 返回值仅供诊断。Linux 0x4bf012 和 0x4c135e 可见同样的逻辑。
    fn update_muted(&mut self) -> bool {
        let effective = self.effective_mute();
        self.resources.master_mute(effective);
        effective
    }
}

impl GraphwarAudioControl {
    /// 0x5238da 分配的是整个 Rc，0x523a95..0x523b13 写入头和控制器。
    pub const RC_SIZE: usize = 0xf0;
    pub const SIZE: usize = Self::RC_SIZE - 0x18;
}

impl<P, R: AudioOutput<P>> GraphwarAudioControl<P, R> {
    fn enqueue(&mut self, slot: SoundSlot, value: u32) -> EffectAudioData {
        self.queue.push(self.resources.create_effect(slot, value));
        EffectAudioData::from_slot(slot, value)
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
    /// 然后 `EffectAudioData::new(父节点, 资源句柄, -15.0, payload+0x1c)`
    /// （x86 `0x4bf1a7 call 0x4bed70` + `0x4bf199 movss xmm0,[0x1bb818]`=-15.0f），
    /// 最后 push 进 `Vec<EffectAudioData>`（元素 0x18，`0x4bf2a5 lea rcx,[r14+r14*2]` = len*3、
    /// `0x4bf2ae mov [rax+rcx*8+0x10],rdx` + `0x4bf2b7 movups [rax+rcx*8],xmm0` = 写 24 字节）。
    ///
    /// 档位：**观测**（四臂映射与全部立即数逐条有地址；`Option<Gd>` 的具体类型只到 `Node` ——
    /// arm64 的 `RawGd<T>::check_rtti` 里 `T` 被实例化成 `godot_core::…::Node`）。
    pub fn effect_info_event(&mut self, kind: u8, value: u32) -> EffectAudioData {
        let slot = slot_for_effect_kind(kind);
        // 0x4bf192 mov r9d,[r14+0x1c]：值字段原样带入。
        self.enqueue(slot, value)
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
        self.enqueue(SoundSlot::Pop, 0)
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
        self.enqueue(SoundSlot::Unpop, 0)
    }

    /// 旧名 → 真名 [`Self::entity_removed_event`] 的零成本别名。
    pub fn on_entity_removed(&mut self) -> EffectAudioData {
        self.entity_removed_event()
    }
}

impl<P, R> GraphwarAudioControl<P, R> {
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
}

impl<P: 'static, R: AudioOutput<P> + 'static> GraphwarAudioControl<P, R> {
    /// 0x4bfa63..0x4bfb65。后端持有四个弱调用者，换局只重建转发器。
    pub fn subscribe_to_events(
        weak: std::rc::Weak<std::cell::RefCell<Self>>,
        backend: &mut crate::graphwar_backend::GraphwarBackend,
    ) {
        use crate::weak_caller::WeakCaller;
        let caller = weak.clone();
        backend.subscribe_to_event(SUBSCRIPTIONS[0].name, move |ev| {
            WeakCaller::call(caller.clone(), Self::dispatch_effect_info, ev);
        });
        let caller = weak.clone();
        backend.subscribe_to_event(SUBSCRIPTIONS[1].name, move |ev| {
            WeakCaller::call(
                caller.clone(),
                |audio, _| {
                    audio.soldier_info_event();
                },
                ev,
            );
        });
        let caller = weak.clone();
        backend.subscribe_to_event(SUBSCRIPTIONS[2].name, move |ev| {
            WeakCaller::call(
                caller.clone(),
                |audio, _| {
                    audio.entity_removed_event();
                },
                ev,
            );
        });
        let caller = weak;
        backend.subscribe_to_event(SUBSCRIPTIONS[3].name, move |ev| {
            WeakCaller::call(caller.clone(), Self::on_game_state, ev);
        });
    }

    fn dispatch_effect_info(&mut self, event: &crate::graphwar_event::GraphwarEvent) {
        let crate::graphwar_event::GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
            effect_type,
            start_tick,
            ..
        }) = event
        else {
            panic!()
        };
        self.effect_info_event(effect_type.code(), *start_tick);
    }

    fn on_game_state(&mut self, event: &crate::graphwar_event::GraphwarEvent) {
        let crate::graphwar_event::GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
            game_state,
        }) = event
        else {
            panic!()
        };
        self.game_state_event(game_state.index());
    }
}

impl GraphwarAudioControl {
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
}

impl<P, R> GraphwarAudioControl<P, R> {
    /// `GraphwarAudioControl::process`（Linux `0x4bfe10` / arm64 `0x4c5040`）。
    ///
    /// 活跃集合先同步，即使暂停也会清理已经结束的轨迹。
    pub fn process_with_host<H: AudioControlHost<P> + ?Sized>(
        &mut self,
        host: &mut H,
    ) -> AudioProcessReport {
        let mut report = AudioProcessReport::default();
        if !host.has_game_client() {
            return report;
        }
        report.ran = true;
        Self::create_new_function_audios(host, &mut report);
        Self::pump_functions(host, &mut report);
        Self::process_effect_audio(&mut self.queue, host, &mut report);
        report
    }

    /// 0x4bff08 → 0x456f80。整数刻建立相位基点。即使暂停也执行 0x4c030e 的 retain。
    fn create_new_function_audios<H: AudioControlHost<P> + ?Sized>(
        host: &mut H,
        report: &mut AudioProcessReport,
    ) {
        let now = host.now_tick();
        let active = host.active_functions_no_fade(now);
        for &id in &active {
            if !host.has_humm_player(id) {
                host.spawn_humm_player(id, now as f32);
                report.humm_spawned.push(id);
            }
        }
        host.retain_humm_players(&mut |id| {
            if active.contains(&id) {
                true
            } else {
                report.humm_freed.push(id);
                false
            }
        });
    }

    fn pump_functions<H: AudioControlHost<P> + ?Sized>(
        host: &mut H,
        report: &mut AudioProcessReport,
    ) {
        if host.tick_override_nanos() == HUMM_RUNNING_NANOS {
            for id in host.humm_player_ids() {
                report.humm_frames_pushed += host.pump_humm_frames(id);
            }
        }
    }

    /// 0x4c0bfd 重新查询时钟。所有一次性音效共用一个队列。
    fn process_effect_audio<H: AudioControlHost<P> + ?Sized>(
        queue: &mut Vec<EffectAudioData<P>>,
        host: &mut H,
        report: &mut AudioProcessReport,
    ) {
        let now = host.now_tick();
        // 0x4c0c7a..0x4c0cc5。play 后写 started，直接落入 retain，连失败的 play
        // 也用完本轮机会。未来项、正在播放或已启动的项才跳回循环。
        for (index, item) in queue.iter_mut().enumerate() {
            if now < item.value || host.is_effect_playing(index, &item.slot) || item.started {
                continue;
            }
            host.play_effect(index, item);
            item.started = true;
            report.effects_started += 1;
            break;
        }

        // 0x3caef0。先检查到期，再查询实时播放状态。按原序就地压紧并释放，
        // 同轮未轮到的到期项不会推迟到下一帧。
        let mut kept = 0;
        queue.retain_mut(|item| {
            if now < item.value || host.is_effect_playing(kept, &item.slot) {
                kept += 1;
                true
            } else {
                host.free_effect(kept, &mut item.slot);
                report.effects_freed += 1;
                false
            }
        });
    }
}

/// 单个活跃弹道 `humm` 生成器的相位状态（供 `process` 第 2 段连续推进）。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct HummStreamState {
    /// `humm.wav` PCM 缓冲中的当前浮点读指针（循环取模）。
    pub phase: f32,
    /// 创建播放器时将整数游戏刻转成 f32。
    pub base_tick: f32,
    /// 本通道已累计推进的样本 tick 偏移（每样本 `+0.00375`）。
    pub sample_tick_offset: f32,
}

impl HummStreamState {
    /// 以创建时刻的整数刻初始化状态。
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
        let pt_idx =
            (((t - active_tick as f32).max(0.0) * HUM_POINTS_PER_TICK) as usize).min(points.len());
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
        let pt_idx =
            (((t - active_tick as f32).max(0.0) * HUM_POINTS_PER_TICK) as usize).min(points.len());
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
pub trait AudioControlHost<P = SoundSlot> {
    /// 当前是否存在活跃 `GraphwarGameClient`。
    fn has_game_client(&self) -> bool;
    /// `GraphwarTickHandler` 当前整数 tick。
    fn now_tick(&self) -> u32;
    /// `GraphwarTickHandler+0x28`，1_000_000_000 表示没有冻结时刻。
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
    /// 实机直接在播放器表上 retain。无引擎的记录器可使用独立键表。
    fn retain_humm_players(&mut self, keep: &mut dyn FnMut(u32) -> bool) {
        for id in self.humm_player_ids() {
            if !keep(id) {
                self.free_humm_player(id);
            }
        }
    }
    /// 取一次播放句柄，按可用帧数写回一批立体声采样。
    fn pump_humm_frames(&mut self, id: u32) -> usize;

    /// index 是当前压紧后的索引。实机直接读写记录内的播放器。
    fn is_effect_playing(&self, index: usize, slot: &P) -> bool;
    fn play_effect(&mut self, index: usize, data: &mut EffectAudioData<P>);
    fn free_effect(&mut self, index: usize, slot: &mut P);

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
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::rc::Rc;

    use godot::classes::{
        AudioServer, AudioStream, AudioStreamGenerator, AudioStreamGeneratorPlayback,
        AudioStreamPlayer, Button, FileAccess, Node, ResourceLoader,
    };
    use godot::meta::GodotType;
    use godot::obj::Singleton;
    use godot::prelude::*;

    use super::{
        audio_asset_candidates, synthesize_humm_frames_i16, AudioControlHost, AudioOutput,
        AudioProcessReport, EffectAudioData, GraphwarAudioControl, HummStreamState, SoundSlot,
        HUMM_RUNNING_NANOS, HUM_BUFFER_LENGTH, HUM_MIX_RATE, MASTER_BUS, SFX_HUMM,
    };
    use crate::graphwar_backend::GraphwarBackend;
    use crate::graphwar_function_manager::GraphwarFunctionManager;
    use crate::graphwar_texture_loader::GodotTextureLoader;
    use crate::graphwar_tick_handler::GraphwarTickHandler;

    const DEFAULT_ASSETS_ROOT: &str = "res://assets";
    // 资源与按钮可以缺失。存储 Godot 的可空句柄格式，避免 Option<Gd<T>>
    // 在新绑定中额外引入一个字的 Rust 判别值。
    type Stream = <Option<Gd<AudioStream>> as GodotType>::Ffi;
    type MuteButton = <Option<Gd<Button>> as GodotType>::Ffi;
    /// 0x3c9de0。仅队列元素拥有释放责任，移除、clear 与控制器析构走同一路径。
    #[repr(transparent)]
    pub struct Player(Gd<AudioStreamPlayer>);

    impl Drop for Player {
        fn drop(&mut self) {
            if self.0.is_instance_valid() {
                self.0.queue_free();
            }
        }
    }

    pub type GodotAudioControl = GraphwarAudioControl<Player, AudioResources>;

    /// Linux 0x4c01de..0x4c0204。连同表键和对齐，每个桶占 48 字节。
    #[repr(C)]
    struct FunctionAudioData {
        pcm: Rc<Vec<i16>>,
        phase: f32,
        player: Gd<AudioStreamPlayer>,
        base_tick: f32,
        sample_tick_offset: f32,
    }

    impl FunctionAudioData {
        fn push(&mut self, active_tick: u32, points: &[(f64, f64)]) -> usize {
            let Some(pb) = self.player.get_stream_playback() else {
                return 0;
            };
            let Ok(mut pb) = pb.try_cast::<AudioStreamGeneratorPlayback>() else {
                return 0;
            };
            let mut state = HummStreamState {
                phase: self.phase,
                base_tick: self.base_tick,
                sample_tick_offset: self.sample_tick_offset,
            };
            let available = pb.get_frames_available().max(0) as usize;
            let frames =
                synthesize_humm_frames_i16(&self.pcm, points, active_tick, &mut state, available);
            self.phase = state.phase;
            self.sample_tick_offset = state.sample_tick_offset;
            let mut packed = PackedVector2Array::new();
            packed.resize(frames.len());
            for (i, (l, r)) in frames.iter().enumerate() {
                packed[i] = Vector2::new(*l, *r);
            }
            // 0x4c05e4 跳到 0x4c0a31。可用帧数为 0 时也调用 push_buffer。
            pb.push_buffer(&packed);
            frames.len()
        }
    }

    impl Drop for FunctionAudioData {
        fn drop(&mut self) {
            if self.player.is_instance_valid() {
                self.player.queue_free();
            }
        }
    }

    /// Linux 0x4bed70，Android 0x4c4144。新建、挂接、选资源和设增益都在入队之前。
    impl EffectAudioData<Player> {
        fn new(
            parent: &mut Gd<Node>,
            stream: Option<&Gd<AudioStream>>,
            gain: f32,
            value: u32,
        ) -> Self {
            let mut slot = AudioStreamPlayer::new_alloc();
            parent.add_child(&slot);
            if let Some(stream) = stream {
                slot.set_stream(stream);
            }
            slot.set_volume_db(gain);
            Self {
                slot: Player(slot),
                value,
                started: false,
            }
        }
    }

    /// 只供独立音频检查注入轨迹。实机从当前客户端的 GraphwarFunctionManager 取数据。
    #[derive(Debug, Clone)]
    pub struct ActiveFunctionSnapshot {
        pub id: u32,
        pub active_tick: u32,
        pub points: Vec<(f64, f64)>,
    }

    /// 只在真正调用 AudioStreamPlayer::play 后写入。原始到期刻和实播刻分列。
    #[derive(Debug, Clone, Copy, PartialEq)]
    pub struct AudioPlayedRecord {
        pub slot: SoundSlot,
        pub event: &'static str,
        pub start_tick: u32,
        pub played_tick: u32,
        pub volume_db: f32,
    }

    /// Linux 0x523aa9..0x523b13，偏移相对控制器本体。
    #[repr(C)]
    pub struct AudioResources {
        weak_self: std::rc::Weak<RefCell<GodotAudioControl>>, // +0x18
        loader: Rc<RefCell<GodotTextureLoader>>,              // +0x20
        humm_players: HashMap<u32, FunctionAudioData>,        // +0x28
        humm_pcm: Rc<Vec<i16>>,                               // +0x58
        parent: Gd<Node>,                                     // +0x60
        mute_button: MuteButton,                              // +0x70
        slot_streams: [Stream; 5],                            // +0x80
    }

    impl AudioResources {
        fn slot_of(&self, player: &Gd<AudioStreamPlayer>) -> Option<SoundSlot> {
            let stream = player.get_stream()?;
            let i = self
                .slot_streams
                .iter()
                .position(|s| GodotAudioControl::stream_handle(s).as_ref() == Some(&stream))?;
            Some(SoundSlot::ALL[i])
        }
    }

    impl AudioOutput<Player> for AudioResources {
        fn create_effect(&mut self, slot: SoundSlot, value: u32) -> EffectAudioData<Player> {
            let index = GodotAudioControl::slot_index(slot);
            let stream = GodotAudioControl::stream_handle(&self.slot_streams[index]);
            EffectAudioData::<Player>::new(
                &mut self.parent,
                stream.as_ref(),
                slot.volume_db(),
                value,
            )
        }

        fn master_mute(&mut self, muted: bool) {
            GodotAudioControl::apply_master_bus_mute(muted);
        }

        fn mute_icon(&mut self, muted: bool) {
            // 0x4c1359 在图标赋值后才结束对 TextureLoader 的借用。
            let loader = self.loader.borrow();
            let icon = loader.get_mute_button_texture(muted);
            if let (Some(mut button), Some(icon)) = (
                Option::<Gd<Button>>::from_ffi(self.mute_button.clone()),
                icon,
            ) {
                if button.is_instance_valid() {
                    button.set_button_icon(&icon);
                }
            }
        }
    }

    // Godot 调试绑定可能给句柄追加检查字段。发布布局以 16 字节句柄为准。
    #[cfg(target_pointer_width = "64")]
    const _: () = {
        use std::mem::{offset_of, size_of};
        let handle = size_of::<Gd<AudioStreamPlayer>>();
        let start = offset_of!(GodotAudioControl, resources);
        assert!(start == 0x18);
        assert!(start + offset_of!(AudioResources, loader) == 0x20);
        assert!(start + offset_of!(AudioResources, humm_players) == 0x28);
        assert!(start + offset_of!(AudioResources, humm_pcm) == 0x58);
        assert!(start + offset_of!(AudioResources, parent) == 0x60);
        assert!(offset_of!(EffectAudioData<Player>, value) == handle);
        assert!(offset_of!(EffectAudioData<Player>, started) == handle + 4);
        assert!(size_of::<EffectAudioData<Player>>() == handle + 8);
        assert!(offset_of!(FunctionAudioData, phase) == 8);
        assert!(offset_of!(FunctionAudioData, player) == 16);
        assert!(offset_of!(FunctionAudioData, base_tick) == 16 + handle);
        assert!(size_of::<FunctionAudioData>() == 24 + handle);
        assert!(start + offset_of!(AudioResources, mute_button) == 0x60 + handle);
        assert!(start + offset_of!(AudioResources, slot_streams) == 0x60 + 2 * handle);
        assert!(offset_of!(GodotAudioControl, muted) == 0x60 + 7 * handle);
        assert!(offset_of!(GodotAudioControl, hidden_muted) == 0x61 + 7 * handle);
        if !cfg!(debug_assertions) || handle == 16 {
            assert!(handle == 16);
            assert!(size_of::<GodotAudioControl>() == GraphwarAudioControl::SIZE);
        }
    };

    impl GraphwarAudioControl<Player, AudioResources> {
        /// Linux 0x4bf550. Only the missing-assets probe omits the backend.
        pub fn new(
            backend: Option<&mut GraphwarBackend>,
            parent: Gd<Node>,
            loader: Rc<RefCell<GodotTextureLoader>>,
            mute_button: Option<Gd<Button>>,
            assets_root: Option<&str>,
        ) -> Rc<RefCell<Self>> {
            let root = assets_root.unwrap_or(DEFAULT_ASSETS_ROOT);
            let mut resources = ResourceLoader::singleton();
            let slot_streams = SoundSlot::ALL.map(|slot| {
                audio_asset_candidates(root, slot.path())
                    .into_iter()
                    .find_map(|path| {
                        if !FileAccess::file_exists(&path) || !resources.exists(&path) {
                            return None;
                        }
                        resources.load(&path)?.try_cast::<AudioStream>().ok()
                    })
            });
            let mut samples = Vec::new();
            for path in audio_asset_candidates(root, SFX_HUMM) {
                if FileAccess::file_exists(&path) {
                    let bytes = FileAccess::get_file_as_bytes(&path);
                    if let Ok(pcm) = crate::_scaffold::audio_wav::decode_wav_i16(bytes.as_slice()) {
                        samples = pcm.samples;
                        break;
                    }
                }
            }
            let control = Rc::new_cyclic(|this| {
                let resources = AudioResources {
                    weak_self: this.clone(),
                    loader,
                    humm_players: HashMap::new(),
                    humm_pcm: Rc::new(samples),
                    parent,
                    mute_button: mute_button.into_ffi(),
                    slot_streams: slot_streams.map(GodotType::into_ffi),
                };
                RefCell::new(Self::with_resources(resources))
            });
            if let Some(backend) = backend {
                Self::subscribe_to_events(control.borrow().resources.weak_self.clone(), backend);
            }
            control
        }

        pub fn missing_assets(&self) -> Vec<String> {
            let mut paths: Vec<_> = SoundSlot::ALL
                .into_iter()
                .filter(|s| !self.slot_loaded(*s))
                .map(|s| s.path().to_owned())
                .collect();
            if !self.humm_loaded() {
                paths.push(SFX_HUMM.to_owned());
            }
            paths
        }

        fn stream(&self, slot: SoundSlot) -> Option<Gd<AudioStream>> {
            Self::stream_handle(&self.resources.slot_streams[Self::slot_index(slot)])
        }

        fn stream_handle(stream: &Stream) -> Option<Gd<AudioStream>> {
            Option::<Gd<AudioStream>>::from_ffi(stream.clone())
        }

        pub fn slot_loaded(&self, slot: SoundSlot) -> bool {
            self.stream(slot).is_some()
        }

        pub fn humm_loaded(&self) -> bool {
            !self.resources.humm_pcm.is_empty()
        }

        pub fn humm_sample_count(&self) -> usize {
            self.resources.humm_pcm.len()
        }

        pub fn loaded_asset_count(&self) -> usize {
            SoundSlot::ALL
                .iter()
                .filter(|s| self.slot_loaded(**s))
                .count()
                + usize::from(self.humm_loaded())
        }

        pub fn has_active_humm_players(&self) -> bool {
            !self.resources.humm_players.is_empty()
        }

        pub fn active_effect_player_volumes(&self) -> Vec<(SoundSlot, f32)> {
            self.queue
                .iter()
                .filter_map(|data| {
                    let p = &data.slot.0;
                    if !p.is_instance_valid() {
                        return None;
                    }
                    Some((self.resources.slot_of(p)?, p.get_volume_db()))
                })
                .collect()
        }

        pub fn stop_all(&mut self) {
            for mut item in self.queue.drain(..) {
                if item.slot.0.is_instance_valid() {
                    item.slot.0.stop();
                }
            }
            for entry in self.resources.humm_players.values_mut() {
                if entry.player.is_instance_valid() {
                    entry.player.stop();
                }
            }
            self.resources.humm_players.clear();
        }

        fn slot_index(slot: SoundSlot) -> usize {
            (slot.offset() - 0x80) / 0x10
        }

        fn apply_master_bus_mute(muted: bool) {
            let mut server = AudioServer::singleton();
            let bus = server.get_bus_index(MASTER_BUS);
            if bus >= 0 {
                server.set_bus_mute(bus, muted);
            }
        }

        /// Linux 0x4bfe10，调用顺序与分阶段借用见 tools/audio_control_oracle.py。
        pub fn process(
            &mut self,
            backend: &GraphwarBackend,
            manual_tick: Option<u32>,
            manual: &[ActiveFunctionSnapshot],
            played: &mut Vec<AudioPlayedRecord>,
        ) -> AudioProcessReport {
            let mut report = AudioProcessReport::default();
            let client = backend.client.as_ref();
            if client.is_none() && manual_tick.is_none() {
                return report;
            }
            report.ran = true;
            let functions = || client.map(|c| c.get_module::<GraphwarFunctionManager>());
            let clock = || client.map(|c| c.get_module::<GraphwarTickHandler>());

            // Linux 0x4bfe61 / 0x4bfeb0。保留两项共享借用直至 retain 结束。
            {
                let fm = functions();
                let fm = fm.as_ref().map(|m| m.borrow());
                let th = clock();
                let time = th.as_ref().map(|t| t.borrow());
                let mut host = LiveAudioHostAdapter {
                    resources: &mut self.resources,
                    functions: fm.as_deref(),
                    now: manual_tick.unwrap_or_else(|| time.as_ref().unwrap().current_tick()),
                    nanos: HUMM_RUNNING_NANOS,
                    manual,
                    played,
                };
                Self::create_new_function_audios(&mut host, &mut report);
            }

            // 0x4c03b1 / 0x4c03fc。读完暂停位即释放时钟借用，仍持有时钟 Rc。
            {
                let fm = functions();
                let fm = fm.as_ref().map(|m| m.borrow());
                let th = clock();
                let paused = manual_tick.is_none() && th.as_ref().unwrap().borrow().is_paused();
                let mut host = LiveAudioHostAdapter {
                    resources: &mut self.resources,
                    functions: fm.as_deref(),
                    now: 0,
                    nanos: if paused { 0 } else { HUMM_RUNNING_NANOS },
                    manual,
                    played,
                };
                Self::pump_functions(&mut host, &mut report);
            }

            // 0x4c0bfd。此时没有持有函数管理器。
            let th = clock();
            let time = th.as_ref().map(|t| t.borrow());
            let mut host = LiveAudioHostAdapter {
                resources: &mut self.resources,
                functions: None,
                now: manual_tick.unwrap_or_else(|| time.as_ref().unwrap().current_tick()),
                nanos: HUMM_RUNNING_NANOS,
                manual,
                played,
            };
            Self::process_effect_audio(&mut self.queue, &mut host, &mut report);
            report
        }
    }

    struct LiveAudioHostAdapter<'a> {
        resources: &'a mut AudioResources,
        now: u32,
        nanos: u32,
        functions: Option<&'a GraphwarFunctionManager>,
        manual: &'a [ActiveFunctionSnapshot],
        played: &'a mut Vec<AudioPlayedRecord>,
    }

    impl AudioControlHost<Player> for LiveAudioHostAdapter<'_> {
        fn has_game_client(&self) -> bool {
            true
        }

        fn now_tick(&self) -> u32 {
            self.now
        }

        fn tick_override_nanos(&self) -> u32 {
            self.nanos
        }

        fn active_functions_no_fade(&self, now_tick: u32) -> Vec<u32> {
            let mut ids = self
                .functions
                .as_ref()
                .map(|f| f.get_active_functions_on_tick_no_fade(now_tick))
                .unwrap_or_default();
            for f in self.manual {
                if !ids.contains(&f.id) {
                    ids.push(f.id);
                }
            }
            ids
        }

        fn has_humm_player(&self, id: u32) -> bool {
            self.resources.humm_players.contains_key(&id)
        }

        fn humm_player_ids(&self) -> Vec<u32> {
            self.resources.humm_players.keys().copied().collect()
        }

        fn spawn_humm_player(&mut self, id: u32, base_tick: f32) {
            let mut player = AudioStreamPlayer::new_alloc();
            self.resources.parent.add_child(&player);
            let mut gen = AudioStreamGenerator::new_gd();
            gen.set_mix_rate(HUM_MIX_RATE);
            gen.set_buffer_length(HUM_BUFFER_LENGTH);
            player.set_stream(&gen);
            player.play();
            self.resources.humm_players.insert(
                id,
                FunctionAudioData {
                    pcm: self.resources.humm_pcm.clone(),
                    phase: 0.0,
                    player,
                    base_tick,
                    sample_tick_offset: 0.0,
                },
            );
        }

        fn free_humm_player(&mut self, id: u32) {
            self.resources.humm_players.remove(&id);
        }

        fn retain_humm_players(&mut self, keep: &mut dyn FnMut(u32) -> bool) {
            self.resources.humm_players.retain(|&id, _| keep(id));
        }

        fn pump_humm_frames(&mut self, id: u32) -> usize {
            let Some(entry) = self.resources.humm_players.get_mut(&id) else {
                return 0;
            };
            if let Some(f) = self.manual.iter().find(|f| f.id == id) {
                return entry.push(f.active_tick, &f.points);
            }
            let Some(fm) = &self.functions else { return 0 };
            let data = fm.data.lock().unwrap();
            let Some(tick) = data.get_function_active_tick(id) else {
                return 0;
            };
            let Some(points) = data.get_function_points(id) else {
                return 0;
            };
            entry.push(tick, points)
        }

        fn is_effect_playing(&self, _: usize, slot: &Player) -> bool {
            slot.0.is_instance_valid() && slot.0.is_playing()
        }

        fn play_effect(&mut self, _: usize, data: &mut EffectAudioData<Player>) {
            let p = &mut data.slot.0;
            if !p.is_instance_valid() || p.get_stream().is_none() {
                return;
            }
            p.play();
            if let Some(slot) = self.resources.slot_of(p) {
                let event = match slot {
                    SoundSlot::Pop => "soldier_info_event",
                    SoundSlot::Unpop => "entity_removed_event",
                    _ => "effect_info_event",
                };
                self.played.push(AudioPlayedRecord {
                    slot,
                    event,
                    start_tick: data.value,
                    played_tick: self.now,
                    volume_db: p.get_volume_db(),
                });
            }
        }

        fn free_effect(&mut self, _: usize, _: &mut Player) {
            // retain_mut 在本次回调返回 false 后立即析构 Player。
        }

        fn set_master_bus_mute(&mut self, muted: bool) {
            GodotAudioControl::apply_master_bus_mute(muted);
        }

        fn set_mute_button_icon(&mut self, muted: bool) {
            self.resources.mute_icon(muted);
        }
    }
}

impl GraphwarAudioControl {
    /// Headless convenience constructor.
    #[cfg(not(feature = "gdext-bindings"))]
    pub fn new() -> Self {
        Self::default()
    }

    pub fn process<H: AudioControlHost + ?Sized>(&mut self, host: &mut H) -> AudioProcessReport {
        self.process_with_host(host)
    }
}

#[cfg(test)]
mod inline_tests {
    use super::*;

    #[test]
    fn slot_offsets_are_the_five_fields() {
        assert_eq!(
            SoundSlot::ALL.map(|s| s.offset()),
            [0x80, 0x90, 0xa0, 0xb0, 0xc0]
        );
        for w in SoundSlot::ALL.windows(2) {
            assert_eq!(w[1].offset() - w[0].offset(), SoundSlot::STRIDE);
        }
    }

    #[test]
    fn queue_element_is_24_bytes() {
        assert_eq!(EffectAudioData::SIZE, 0x18);
        assert_eq!(
            core::mem::size_of::<u32>() + core::mem::size_of::<bool>(),
            5
        );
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
        assert_eq!(
            a.game_state_event(GAME_STATE_CLEAR),
            2,
            "state 1 清空并返回条数"
        );
        assert_eq!(a.pending(), 0);
    }
}
