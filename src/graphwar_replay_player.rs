//! 回放播放器。读取器交出 Vec<EventInfo>，播放器持有该向量和两张检查点表。
//! 回放事件与网络入站共用远端派发。正常帧先派发到期事件，然后客户端检查时钟。
//! 跳转使用严格上界，每条派发后立即处理队列。复跑见 tools/replay_player_oracle.py。
//!
//! 〔推断〕第一个字段为 `Option<usize>`。Linux `0x3d7086` 写 0、保留 +8 的既有字节，
//! `0x3d62c5` 与 `0x3d62d4` 写 1 和下标。外层 Option 在 `0x515de3` 用 2 表示空槽。

// 旧分析入口的导出路径保持稳定。实现、C ABI 和测试接线见 _scaffold/replay.rs。
pub use crate::_scaffold::replay::*;

// ## 函数清单（x86 vaddr = ELF 口径；arm64 = 同一份源码的另一份构建，有 `.symtab` 真名）
//
// | 函数 | x86 vaddr / FDE | arm64 vaddr / size | 证据档 |
// |---|---|---|---|
// | `new` | `0x3d6d70` | `0x3d9878` | 观测 |
// | `process` | `0x3d7380` | — | 观测 |
// | `pause` / `is_paused` / `toggle_pause` | `0x3d7270` / `0x3d7630` / `0x3d6080` | — | 观测 |
// | `inject_events` | `0x3d61a0` / `0x70b` | `0x3d8d9c` / `0x500` | 观测 |
// | `go_to_first_checkpoint` | **`0x3d6a40`** / `0x162` | `0x3d94a0` / `0x1b8` | 观测 |
// | `go_to_next_checkpoint` | **`0x3d68b0`** / `0x186` | `0x3d929c` / `0x204` | 观测 |
// | `go_to_previous_checkpoint` | **`0x3d6bb0`** / `0x1bc` | `0x3d9658` / `0x220` | 观测 |
//
// 检查点与注入的名字来源为 `fixtures/name_to_addr_v2.tsv` 的平台锚。
// 本表未列 arm64 地址的入口见 Windows 符号、Linux 调用点和 ELF 运行记录。
//
// ## `GraphwarReplayPlayer` 的字段偏移（观测，从四个函数的读写下夹逼）
//
// ```text
// +0x00  0 / 1       游标的判别字。0x3d7086 初始化为 0，0x3d62c5 写 1。
//                    `go_to_next_checkpoint` 读它（`0x3d6922 cmp byte [rdi],0`）决定起点下标
// +0x08  usize       若游标非空则为最近注入的下标（0x3d62d4）。构造时保留原字节。
// +0x10  usize       `events: Vec<EventInfo>` 的 cap（`0x3d6243` 起按 cap/ptr/len 读）
// +0x18  ptr         同上：数据指针（`0x3d6256 mov rax,[rax+0x18]`）
// +0x20  usize       同上：条数（`0x3d6237 mov rax,[rax+0x20]`）
// +0x28  usize       `checkpoints: Vec<u32>` 的 cap
// +0x30  ptr         同上：数据指针（`0x3d68bc mov rax,[rdi+0x30]`）
// +0x38  usize       同上：条数（`0x3d68c0 mov rcx,[rdi+0x38]`；`0x3d6a93` 用它判空）
// +0x40/+0x48/+0x50  clip_checkpoints: Vec<u32>（0x3d7067/0x3d7070，arm64 0x3d9b24/0x3d9b28）
// +0x58  u32         当前 tick（`0x3d6284 mov [rax+0x58],ecx` 写；`0x3d68cf` 读作二分查找的 key）
// ```
//
// 事件元素 **`0x50` = 80 字节**、tick 在元素 **`+0x48`**（x86 `0x3d629d lea rsi,[r13*4]` +
// `0x3d62a5 add rsi,r13` + `0x3d62a8 shl rsi,4` = `i*0x50`，`0x3d62ac mov ecx,[rax+rsi+0x48]`；
// arm64 `0x3d8e78 mov w9,#0x50` + `0x3d8e80 madd x1,x23,x9,x8` + `0x3d8e84 ldr w28,[x1,#0x48]`
// 逐条对上）。
//
// ## `inject_events` 的一圈到底做了什么（逐指令）
//
// ```text
// 0x3d61c6 / arm64 0x3d8dbc  client+0x40 = Rc<RefCell<GraphwarModuleContainer>>
// 0x3d61e9 call 0x46aa50     ; get_module::<GraphwarTickHandler>()   ← docs/02 §22.3 表
// 0x3d621b call 0x46be70     ; get_module::<GraphwarGameStateManager>()（同一张表）
// 0x3d6243 cmp  r13,[self+0x20]            ; from >= events.len() ⇒ 整个循环跳过
// 0x3d62ac mov  ecx,[events_base + i*0x50 + 0x48]   ; 事件 tick
// 0x3d62b4 cmp  ecx,[rsp]                  ; tick >= until_tick ⇒ 退出（**严格小于**才注入）
// 0x3d62c5 mov  qword [self],1             ; 游标存在
// 0x3d62d4 mov  [self+8],r13               ; 记录下标
// 0x3d62e0 call 0x3e8a60                   ; GraphwarEvent::clone（arm64 名：<GraphwarEvent as Clone>::clone）
// 0x3d634d call 0x3e2830                   ; GraphwarRemoteEventHandler::handle_server_remote_event
// 0x3d6376 call 0x3d3630                   ; GraphwarEventHandler::process_events
// 0x3d6395 cmp  byte [gamestate+0x138],2   ; 状态字节 < 2 才同步 tick
// 0x3d63ad mov  [tick_handler+0x58],tick   ; = TickHandler 的 u32 tick（+0x58 = payload+0x40）
// 0x3d6284 mov  [self+0x58],tick           ; 播放器自己的当前 tick
// ```
//
// Windows `gw2/graphwarrust.dll` 的补全证据（观测，nm 真名 + objdump 指令）：
// `inject_events` = `0x18018de90`；`0x18018df9d/dfa1` 的 `cmp/jae` 保持严格上界。
// `0x18018e063` 先泵事件，`0x18018e077` 再读状态；状态 >=2 时按
// `0x18018e0b9/e151/e0a3` 强制 TickHandler 单步并泵事件，直到计数 >= 事件 tick。
// 事件循环结束仍走 `0x18018e31d/e329/e331`：GameClient 单步 + 事件泵直到 until；
// `0x18018e33d` 写 self.tick=until，`0x18018e351..e37f` 同步时钟（已暂停时刷新冻结时刻）。
// 空文件、from 越界、遇到上界及 EOF 都经过这条尾段，不钳制到最后事件。
//
// 参数和时钟补充（观测）：
//   1. `handle_server_remote_event` 的三个实参的**类型**：x86 传 `rdi=&事件副本`、
//      `rsi=client`、`rdx=&Weak<RefCell<…>>`（arm64 `0x3d8eb8 ldr x9,[x26,8]; adds x8,x9,1;
//      str x8,[x26,8]` = 弱引用 +1，调用后 `0x3d8ef4` 起再 -1 并在 0 上 `__rust_dealloc(0x48,8)`）
//      ⇒ 原版是**静态方法**（没有 `&self`），本文件用 [`ReplayInjectTarget`] 把这一步抽出来。
//   2. 时钟分支按 GameStateManager 的状态字节（RcInner +0x138）判断。
//      Connecting、Setup 直接设 tick，其余状态逐步补 tick，具体调用见下文。
//
// ## 检查点按钮的三条路径（`GraphwarRootNode::process_button_pressed` = `0x3b0830` 调它们）
//
// 三条的共同尾巴：**注入完就冻结 `GraphwarTickHandler` 的时间基**（时间基哨兵
// `nanos == 1e9` ⇔ 未冻结，见 `src/graphwar_tick_handler.rs` 的 `NANOS_PER_SECOND`；
// 冻结 = 写 `Instant::now()` 到 `+0x38/+0x40`）。等价源码：`if !paused { pause() }`。

use crate::graphwar_game_recorder::EventInfo;

/// 原版 `GraphwarReplayPlayer`（回放注入器）。字段偏移见模块开头表。
#[derive(Debug, Clone, Default)]
#[repr(C)]
pub struct GraphwarReplayPlayer {
    /// 最近注入的事件下标。None 表示从第 0 条开始。
    pub cursor: Option<usize>,
    /// `+0x10/+0x18/+0x20` 的向量直接接管读取器产出的 80 字节元素。
    pub events: Vec<EventInfo>,
    /// `+0x28/+0x30/+0x38`：`Vec<u32>`，普通检查点 tick 表（升序、去重）。
    pub checkpoints: Vec<u32>,
    /// `+0x40/+0x48/+0x50`：剪辑检查点（WaitingForFunctions + 文件末条 tick；升序、去重）。
    pub clip_checkpoints: Vec<u32>,
    /// `+0x58`：当前 tick（正常 process 写采样 tick；注入尾段写 until；导航查找 key）。
    pub tick: u32,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    use core::mem::{offset_of, size_of};
    assert!(size_of::<GraphwarReplayPlayer>() == 96);
    assert!(size_of::<Option<GraphwarReplayPlayer>>() == 96);
    assert!(offset_of!(GraphwarReplayPlayer, cursor) == 0);
    assert!(offset_of!(GraphwarReplayPlayer, events) == 16);
    assert!(offset_of!(GraphwarReplayPlayer, checkpoints) == 40);
    assert!(offset_of!(GraphwarReplayPlayer, clip_checkpoints) == 64);
    assert!(offset_of!(GraphwarReplayPlayer, tick) == 88);
};

/// 事件元素大小（逐位：`i*0x50`，x86 `0x3d62a8 shl rsi,4` / arm64 `0x3d8e78 mov w9,#0x50`）。
pub const REPLAY_EVENT_STRIDE: usize = 0x50;
/// tick 在事件元素内的偏移（x86 `0x3d62ac` / arm64 `0x3d8e84`：`+0x48`）。
pub const REPLAY_EVENT_TICK_OFFSET: usize = 0x48;
/// `GameStateManager` 里那个"状态字节"的偏移（`0x3d6395 cmp byte [rax+0x138],2`）。
pub const GAME_STATE_GATE_OFFSET: usize = 0x138;
/// 同一处比较的阈值：`< 2` 才把 tick 同步进 `GraphwarTickHandler`（`0x3d639c jae`）。
pub const GAME_STATE_GATE_LIMIT: u8 = 2;
/// `GraphwarTickHandler` 的 `u32 tick` 字段偏移（= payload `+0x40`，见 `src/graphwar_tick_handler.rs`）。
pub const TICK_HANDLER_TICK_OFFSET: usize = 0x58;

impl GraphwarReplayPlayer {
    pub(crate) fn next_index(&self) -> usize {
        self.cursor.map_or(0, |i| i + 1)
    }

    /// 观测。Linux `0x3d6d70`、Windows `0x18018eae0`。
    ///
    /// 普通表包含 ExecutingResults 的事件 tick、ExplosionEffect 的 start_tick + 9；
    /// 剪辑表包含 WaitingForFunctions 的事件 tick。两表都追加文件末条 tick，再排序去重。
    /// 只排序检查点，事件保留文件顺序。
    pub fn new(events: Vec<EventInfo>) -> Self {
        let mut checkpoints = Vec::new();
        let mut clip_checkpoints = Vec::new();
        use crate::graphwar_effect_manager::EffectType;
        use crate::graphwar_event::GraphwarEvent;
        use crate::turnstate::GameState;
        for ev in &events {
            match &ev.event {
                GraphwarEvent::GameStateInfo(e) => match e.game_state {
                    GameState::ExecutingResults => checkpoints.push(ev.tick),
                    GameState::WaitingForFunctions => clip_checkpoints.push(ev.tick),
                    _ => {}
                },
                GraphwarEvent::EffectInfo(e) if e.effect_type == EffectType::Explosion => {
                    checkpoints.push(e.start_tick.wrapping_add(9));
                }
                _ => {}
            }
        }
        // Windows 0x18018ec3a/ec5a/ec80：末条文件事件，不是 tick 最大值。
        if let Some(last) = events.last() {
            checkpoints.push(last.tick);
            clip_checkpoints.push(last.tick);
        }
        checkpoints.sort_unstable();
        checkpoints.dedup();
        clip_checkpoints.sort_unstable();
        clip_checkpoints.dedup();
        Self {
            events,
            checkpoints,
            clip_checkpoints,
            ..Self::default()
        }
    }

    // Both loops publish the cursor before cloning and delivering the event.
    fn dispatch<T: ReplayInjectTarget>(&mut self, index: usize, target: &mut T) {
        self.cursor = Some(index);
        #[cfg(test)]
        crate::_scaffold::replay::player_truth::observe(self, target);
        target.dispatch_replay_event(&self.events[index]);
    }

    /// 正常播放（Linux `0x3d7380`，Windows `0x18018f0f0`）。一次采样 TickHandler 计数器，
    /// 从未消费事件起按文件顺序分发所有连续的 `event.tick <= captured_tick`。
    /// 此处不泵事件、不推进时钟、不因 EOF 暂停或重启；空表也写 self.tick。
    pub fn process<T: ReplayInjectTarget>(&mut self, target: &mut T) {
        let captured_tick = target.tick_handler_tick(); // 0x18018f158：只读一次。
        let mut i = self.next_index();
        while i < self.events.len() {
            if self.events[i].tick > captured_tick {
                // 0x18018f1b0/1b4：ja。
                break;
            }
            // 0x18018f1ba/1c1：先写标志与下标，再 clone / dispatch。
            self.dispatch(i, target);
            i += 1;
        }
        self.tick = captured_tick; // 0x18018f2f8：包括 EOF 和空表。
    }

    /// `inject_events`（Windows `0x18018de90`；ELF `0x3d61a0`；arm64 `0x3d8d9c`）。
    ///
    /// 从 `from` 起按文件顺序分发严格早于 until 的连续事件，每条先 dispatch 再泵；
    /// 泵后状态 <2 时直接写计数器，否则强制 TickHandler 单步 + 事件泵追到事件 tick。
    /// 每条完成后写 self.tick。最后即使没有事件，也用客户端单步 + 泵追到 until，
    /// 写 self.tick=until 并同步时钟。不钳制 EOF，不重建或清空目标状态。
    pub fn inject_events<T: ReplayInjectTarget>(
        &mut self,
        from: usize,
        until_tick: u32,
        target: &mut T,
    ) {
        let mut i = from;
        while i < self.events.len() {
            let tick = self.events[i].tick;
            // Windows 0x18018df9d/dfa1：cmp / jae，严格小于才注入。
            if tick >= until_tick {
                break;
            }
            self.dispatch(i, target);
            target.process_replay_events(); // 0x18018e063：先泵，再读状态。
            if target.game_state_byte() < GAME_STATE_GATE_LIMIT {
                target.set_tick_handler_tick(tick); // 0x18018e08f：只写计数器。
            } else {
                while target.tick_handler_tick() < tick {
                    target.tick_handler_step(); // 0x18018e151：强制 tick，可越过暂停。
                    target.process_replay_events(); // 0x18018e0a3。
                }
            }
            self.tick = tick; // 0x18018df74：每条完成后写事件 tick。
            i += 1;
        }
        // 0x18018e31d/e329/e331：即使文件为空、from 越界或已 EOF 也走这条尾段。
        while target.tick_handler_tick() < until_tick {
            target.game_client_step();
            target.process_replay_events();
        }
        self.tick = until_tick; // 0x18018e33d。
        target.sync_tick_clock(); // 0x18018e351..e37f，包括已暂停的冻结时刻刷新。
    }

    /// `go_to_first_checkpoint`（x86 **`0x3d6a40`** / `0x162`；arm64 `0x3d94a0`）。
    ///
    /// 目标 tick = `checkpoints.first().unwrap_or(0)`（`0x3d6a93` 判空 ⇒ `0x3d6b20 xor edx,edx`；
    /// 否则 `0x3d6aa2 mov edx,[rax]` 取首项），把 TickHandler 的 tick 设成它
    /// （`0x3d6aab mov [rbx+0x58],edx`），再从 **0 号事件**注入到该 tick（`0x3d6ab1 xor esi,esi`）。
    pub fn go_to_first_checkpoint<T: ReplayInjectTarget>(&mut self, target: &mut T) {
        let tick = self.checkpoints.first().copied().unwrap_or(0);
        target.set_tick_handler_tick(tick);
        self.inject_events(0, tick, target);
        self.freeze_tick_clock_if_running(target);
    }

    /// `go_to_next_checkpoint`（x86 **`0x3d68b0`** / `0x186`；arm64 `0x3d929c`）。
    ///
    /// 1. 在 `checkpoints` 上二分找**第一个严格大于当前 tick** 的检查点
    ///    （`0x3d68cf`..`0x3d6930`：二分 + `0x3d6902 je` 命中"相等就往后挪一格"的修正；
    ///    等价于 `upper_bound(tick)`）；找不到（`0x3d6914 jae`）就**不注入**。
    /// 2. 已有游标时从下一条开始，否则从 0 开始。
    ///    （`0x3d6919 inc rax` + `0x3d6922 cmp byte [rdi],0` + `0x3d6925 cmovne`）。
    /// 3. 注入到该检查点的 tick（`0x3d692c call inject_events`）。
    /// 4. 冻结 TickHandler 的时钟（`0x3d697a`..`0x3d69a8`）。
    pub fn go_to_next_checkpoint<T: ReplayInjectTarget>(&mut self, target: &mut T) {
        // upper_bound：第一个 `> self.tick` 的检查点。
        let idx = self.checkpoints.partition_point(|&c| c <= self.tick);
        if let Some(&until) = self.checkpoints.get(idx) {
            // 0x3d6919/0x3d6922/0x3d6925：起点 = 已注入过则 cursor+1，否则 0。
            let from = self.next_index();
            self.inject_events(from, until, target);
        }
        self.freeze_tick_clock_if_running(target);
    }

    /// `go_to_previous_checkpoint`（x86 **`0x3d6bb0`** / `0x1bc`；arm64 `0x3d9658`）。
    ///
    /// 1. `lower_bound(self.tick).saturating_sub(1)`：通常取严格更早的一项，
    ///    当前 tick 小于或等于首项时仍选首项；只有空表没有目标。
    ///    Windows `0x18018e9ad/e9b7/e9bb/e9bf`：查找下标、饱和减一，再判越界。
    /// 2. 把 TickHandler 的 tick 写成 **`checkpoints[0]`**（`0x3d6c78 mov eax,[rax]` +
    ///    `0x3d6c7a mov [rbx+0x58],eax`）—— 注意**不是**目标检查点；
    ///    为什么是首项：**未知**（只观测到"写首项"这一条指令，不编语义）。
    /// 3. 从 **0 号事件**注入到该检查点的 tick（`0x3d6c88 xor esi,esi`）。
    /// 4. 冻结 TickHandler 时钟。
    pub fn go_to_previous_checkpoint<T: ReplayInjectTarget>(&mut self, target: &mut T) {
        let idx = self
            .checkpoints
            .partition_point(|&c| c < self.tick)
            .saturating_sub(1);
        if let Some(&until) = self.checkpoints.get(idx) {
            // Windows 0x18018e9db/e9dd：写的是首项，不是目标检查点。
            target.set_tick_handler_tick(self.checkpoints[0]);
            self.inject_events(0, until, target);
        }
        self.freeze_tick_clock_if_running(target);
    }

    /// 单 tick 前进（Windows `0x18018e580`）：u32 wrapping +1，严格注入到该 tick。
    /// 沿用未消费事件下标，不附带暂停；即使计数器已超过目标也照常同步时钟。
    pub fn go_to_next_tick<T: ReplayInjectTarget>(&mut self, target: &mut T) {
        let from = self.next_index();
        self.inject_events(from, self.tick.wrapping_add(1), target);
    }

    /// 下一个剪辑检查点（Android 后端 `0x40745c`，Windows `0x18018e8a0`）：严格大于实参 current，不读 self.tick。
    pub fn get_next_clip_checkpoint(&self, current: u32) -> Option<u32> {
        let idx = self.clip_checkpoints.partition_point(|&c| c <= current);
        self.clip_checkpoints.get(idx).copied()
    }

    /// 幂等暂停（Windows `0x18018efe0`）：仅在未冻结时冻结 TickHandler。
    pub fn pause<T: ReplayInjectTarget>(&self, target: &mut T) {
        self.freeze_tick_clock_if_running(target);
    }

    /// 暂停状态（Windows `0x18018f3a0`）：frozen_now.nanos != 1e9。
    pub fn is_paused<T: ReplayInjectTarget>(&self, target: &T) -> bool {
        target.tick_handler_base_nanos() != crate::graphwar_tick_handler::NANOS_PER_SECOND
    }

    /// 切换暂停（Windows `0x18018dd70`），由目标保留 TickHandler 的恢复相位。
    pub fn toggle_pause<T: ReplayInjectTarget>(&self, target: &mut T) {
        target.toggle_tick_clock();
    }

    /// 三条 checkpoint 路径的共同尾巴：时间基**未冻结**（哨兵 `nanos == 1e9`）时才冻结。
    ///
    /// 逐指令：x86 `0x3d697a cmp dword [rbx+0x40],0x3b9aca00` / `0x3d69a8`；
    /// arm64 `0x3d939c ldr w9,[x19,#0x40]` + `0x3d93a0/0x3d93a8 mov w10,#0x3b9aca00`
    /// + `0x3d93b0 cmp` + `0x3d93c8 bl <Instant>::now` + `0x3d93d0/0x3d93d4` 写 `+0x38/+0x40`。
    fn freeze_tick_clock_if_running<T: ReplayInjectTarget>(&self, target: &mut T) {
        if target.tick_handler_base_nanos() == crate::graphwar_tick_handler::NANOS_PER_SECOND {
            target.freeze_tick_handler();
        }
    }
}

#[cfg(test)]
mod replay_player_orig_tests {
    use super::*;

    use std::cell::Cell;

    #[derive(Debug, PartialEq, Eq)]
    enum Call {
        Dispatch(u32),
        Pump(u32),
        SetTick(u32),
        ForcedTick(u32),
        ClientTick(u32),
        Sync(u32),
        Freeze,
        Toggle,
    }

    /// 记录独立的计数器、事件泵、强制 tick、客户端 tick 与最终时钟同步。
    /// 这里只验证调用顺序；时间相位的真值在 TickHandler 的 Windows 证据里。
    struct Recorder {
        dispatched: Vec<u32>,
        tick_handler_tick: Vec<u32>,
        clock_tick: u32,
        tick_reads: Cell<usize>,
        state_byte: u8,
        state_after_pump: Option<u8>,
        counter_after_dispatch: Option<u32>,
        panic_on_dispatch: Option<u32>,
        base_nanos: u32,
        freezes: usize,
        calls: Vec<Call>,
    }

    impl Recorder {
        fn new(state_byte: u8) -> Self {
            Self {
                dispatched: Vec::new(),
                tick_handler_tick: Vec::new(),
                clock_tick: 0,
                tick_reads: Cell::new(0),
                state_byte,
                state_after_pump: None,
                counter_after_dispatch: None,
                panic_on_dispatch: None,
                base_nanos: crate::graphwar_tick_handler::NANOS_PER_SECOND,
                freezes: 0,
                calls: Vec::new(),
            }
        }
    }

    impl ReplayInjectTarget for Recorder {
        fn dispatch_replay_event(&mut self, ev: &EventInfo) {
            self.dispatched.push(ev.tick);
            self.calls.push(Call::Dispatch(ev.tick));
            if let Some(tick) = self.counter_after_dispatch {
                self.clock_tick = tick;
            }
            assert_ne!(
                self.panic_on_dispatch,
                Some(ev.tick),
                "dispatch interrupted"
            );
        }
        fn process_replay_events(&mut self) {
            self.calls.push(Call::Pump(self.clock_tick));
            if let Some(state) = self.state_after_pump {
                self.state_byte = state;
            }
        }
        fn game_state_byte(&self) -> u8 {
            self.state_byte
        }
        fn tick_handler_tick(&self) -> u32 {
            self.tick_reads.set(self.tick_reads.get() + 1);
            self.clock_tick
        }
        fn set_tick_handler_tick(&mut self, tick: u32) {
            self.tick_handler_tick.push(tick);
            self.clock_tick = tick;
            self.calls.push(Call::SetTick(tick));
        }
        fn tick_handler_step(&mut self) {
            self.clock_tick = self.clock_tick.wrapping_add(1);
            self.calls.push(Call::ForcedTick(self.clock_tick));
        }
        fn game_client_step(&mut self) {
            self.clock_tick = self.clock_tick.wrapping_add(1);
            self.calls.push(Call::ClientTick(self.clock_tick));
        }
        fn sync_tick_clock(&mut self) {
            self.calls.push(Call::Sync(self.clock_tick));
        }
        fn tick_handler_base_nanos(&self) -> u32 {
            self.base_nanos
        }
        fn freeze_tick_handler(&mut self) {
            self.freezes += 1;
            self.base_nanos = 123_456_789;
            self.calls.push(Call::Freeze);
        }
        fn toggle_tick_clock(&mut self) {
            self.base_nanos = if self.base_nanos == crate::graphwar_tick_handler::NANOS_PER_SECOND {
                123_456_789
            } else {
                crate::graphwar_tick_handler::NANOS_PER_SECOND
            };
            self.calls.push(Call::Toggle);
        }
    }

    fn ev(tick: u32) -> EventInfo {
        use crate::graphwar_event::{GraphwarEvent, TickEvent};
        EventInfo {
            tick,
            event: GraphwarEvent::Tick(TickEvent { current_tick: tick }),
        }
    }

    fn player(ticks: &[u32], checkpoints: &[u32]) -> GraphwarReplayPlayer {
        GraphwarReplayPlayer {
            cursor: None,
            events: ticks.iter().map(|&t| ev(t)).collect(),
            checkpoints: checkpoints.to_vec(),
            clip_checkpoints: Vec::new(),
            tick: 0,
        }
    }

    /// `inject_events` 的上界是**开区间**：`0x3d62b4 cmp ecx,[rsp]` + `jae` ⇒ `tick == until` 不注入。
    #[test]
    fn inject_events_stops_before_until_tick() {
        let mut p = player(&[10, 20, 30, 40], &[]);
        let mut t = Recorder::new(0);
        p.inject_events(0, 30, &mut t);
        assert_eq!(t.dispatched, vec![10, 20], "tick 30 是上界，不含");
        // Windows 0x18018e33d：尾段写 until=30，不停在最后注入事件的 20。
        assert_eq!(p.tick, 30);
        assert_eq!(t.clock_tick, 30);
        assert_eq!(t.calls.last(), Some(&Call::Sync(30)));
        assert_eq!(p.cursor, Some(1), "cursor = 最后注入的下标");
    }

    /// Windows 0x18018e077/e08f：状态 <2 只写计数器，>=2 则强制 tick + 泵追赶。
    #[test]
    fn tick_handler_sync_is_gated_by_state_byte() {
        for state in [0, 1] {
            let mut p = player(&[2, 4], &[]);
            let mut t = Recorder::new(state);
            p.inject_events(0, 6, &mut t);
            assert_eq!(t.tick_handler_tick, vec![2, 4]);
            assert_eq!(
                t.calls,
                vec![
                    Call::Dispatch(2),
                    Call::Pump(0),
                    Call::SetTick(2),
                    Call::Dispatch(4),
                    Call::Pump(2),
                    Call::SetTick(4),
                    Call::ClientTick(5),
                    Call::Pump(5),
                    Call::ClientTick(6),
                    Call::Pump(6),
                    Call::Sync(6),
                ]
            );
            assert_eq!(p.tick, 6);
        }
        for state in [2, u8::MAX] {
            let mut p = player(&[2, 4], &[]);
            let mut t = Recorder::new(state);
            t.base_nanos = 42; // 已暂停也必须强制追赶。
            p.inject_events(0, 6, &mut t);
            assert!(t.tick_handler_tick.is_empty());
            assert_eq!(
                t.calls,
                vec![
                    Call::Dispatch(2),
                    Call::Pump(0),
                    Call::ForcedTick(1),
                    Call::Pump(1),
                    Call::ForcedTick(2),
                    Call::Pump(2),
                    Call::Dispatch(4),
                    Call::Pump(2),
                    Call::ForcedTick(3),
                    Call::Pump(3),
                    Call::ForcedTick(4),
                    Call::Pump(4),
                    Call::ClientTick(5),
                    Call::Pump(5),
                    Call::ClientTick(6),
                    Call::Pump(6),
                    Call::Sync(6),
                ]
            );
            assert_eq!(p.tick, 6);
            assert_eq!(t.freezes, 0);
        }
    }

    /// Windows 0x18018e31d/e329/e331/e33d/e351：from 越界只跳事件循环，仍走尾段。
    #[test]
    fn inject_events_from_past_end_runs_final_tail() {
        let mut p = player(&[10], &[]);
        let mut t = Recorder::new(0);
        p.inject_events(1, 3, &mut t);
        assert!(t.dispatched.is_empty());
        assert_eq!(p.cursor, None);
        assert_eq!(p.tick, 3);
        assert_eq!(
            t.calls,
            vec![
                Call::ClientTick(1),
                Call::Pump(1),
                Call::ClientTick(2),
                Call::Pump(2),
                Call::ClientTick(3),
                Call::Pump(3),
                Call::Sync(3),
            ]
        );
    }

    /// 首检查点：空表 ⇒ tick 0（`0x3d6b20 xor edx,edx`）；非空 ⇒ `checkpoints[0]`（`0x3d6aa2`）。
    #[test]
    fn first_checkpoint_uses_head_or_zero() {
        let mut p = player(&[5, 50, 500], &[100, 300]);
        let mut t = Recorder::new(0);
        p.go_to_first_checkpoint(&mut t);
        assert_eq!(t.tick_handler_tick.first(), Some(&100));
        assert_eq!(t.dispatched, vec![5, 50], "注入到 100 之前");
        assert_eq!(t.freezes, 1, "尾部冻结一次");

        let mut p = player(&[5, 50], &[]);
        let mut t = Recorder::new(0);
        p.go_to_first_checkpoint(&mut t);
        assert_eq!(t.tick_handler_tick.first(), Some(&0));
        assert!(t.dispatched.is_empty(), "until=0 ⇒ 一条都不注入");
        assert_eq!(t.freezes, 1);
    }

    /// 「下一个检查点」= 第一个**严格大于**当前 tick 的检查点；起点 = 已注入过则 cursor+1。
    #[test]
    fn next_checkpoint_is_upper_bound_and_resumes_after_cursor() {
        let mut p = player(&[5, 50, 150, 250, 350], &[100, 200, 300]);
        p.tick = 200; // 正好在一个检查点上 ⇒ 目标应是 300（严格大于）

        p.cursor = Some(1); // 已注入到下标 1（tick 50）
        let mut t = Recorder::new(0);
        p.go_to_next_checkpoint(&mut t);
        assert_eq!(
            t.dispatched,
            vec![150, 250],
            "从 cursor+1=2 起，注入到 300 之前"
        );
        assert_eq!(t.freezes, 1);
    }

    /// 没有更大的检查点：不注入、不写 tick（`0x3d6914 jae`），但仍然冻结时钟。
    #[test]
    fn next_checkpoint_absent_still_freezes_clock() {
        let mut p = player(&[5, 50, 150], &[100, 200]);
        p.tick = 900;
        let mut t = Recorder::new(0);
        p.go_to_next_checkpoint(&mut t);
        assert!(t.dispatched.is_empty());
        assert!(t.tick_handler_tick.is_empty());
        assert_eq!(t.freezes, 1);
    }

    /// 「上一个检查点」= 最后一个**严格小于**当前 tick 的检查点；TickHandler 的 tick 写成**首项**。
    #[test]
    fn previous_checkpoint_writes_head_tick_not_target() {
        let mut p = player(&[50, 150, 250, 350], &[100, 200, 300]);
        p.tick = 250;
        let mut t = Recorder::new(0);
        p.go_to_previous_checkpoint(&mut t);
        // 目标 = 200（严格小于 250 的最后一个）；TickHandler tick 写首项 100（0x3d6c78）
        assert_eq!(
            t.tick_handler_tick.first(),
            Some(&100),
            "写的是 checkpoints[0]"
        );
        assert_eq!(t.dispatched, vec![50, 150], "从 0 号事件注入到 200 之前");
        assert_eq!(t.freezes, 1);
    }

    /// Windows 0x18018e9b7/e9bb：查找下标饱和减一，早于或等于首项仍回到首项。
    #[test]
    fn previous_checkpoint_clamps_to_first_before_or_at_head() {
        for current in [0, 10, 100] {
            let mut p = player(&[5, 50], &[100, 200]);
            p.tick = current;

            p.cursor = Some(1);
            let mut t = Recorder::new(0);
            p.go_to_previous_checkpoint(&mut t);
            assert_eq!(t.dispatched, vec![5, 50], "始终从文件第 0 项重新注入");
            assert_eq!(t.tick_handler_tick.first(), Some(&100));
            assert_eq!(p.tick, 100);
            assert_eq!(t.clock_tick, 100);
            assert_eq!(t.calls.last(), Some(&Call::Freeze));
            assert_eq!(t.freezes, 1);
        }
    }

    /// Windows 0x18018e9bf/e9c2：只有空表才没有 previous 目标，仍执行冻结尾巴。
    #[test]
    fn previous_checkpoint_empty_still_freezes_clock() {
        let mut p = player(&[5, 50], &[]);
        p.tick = 10;
        let mut t = Recorder::new(0);
        p.go_to_previous_checkpoint(&mut t);
        assert!(t.dispatched.is_empty());
        assert!(t.tick_handler_tick.is_empty());
        assert_eq!(p.tick, 10);
        assert_eq!(p.cursor, None);
        assert_eq!(t.calls, vec![Call::Freeze]);
    }

    /// 已冻结（`nanos != 1e9`）时**不再**冻结（`0x3d6981 jne` 跳过整段）。
    #[test]
    fn already_frozen_clock_is_not_frozen_again() {
        let mut p = player(&[5], &[100]);
        let mut t = Recorder::new(0);
        t.base_nanos = 42; // 非哨兵 = 已冻结
        p.go_to_first_checkpoint(&mut t);
        assert_eq!(t.freezes, 0);
    }

    /// Windows new 0x18018eb60/ebd6/ebdb/ec3a/ec5a/ec80：两表分流、末条、wrapping +9。
    #[test]
    fn new_builds_distinct_sorted_checkpoint_tables_in_file_order() {
        use crate::graphwar_effect_manager::EffectType;
        use crate::graphwar_event::{GraphwarEvent, GameStateInfoEvent, EffectInfoEvent};
        use crate::turnstate::GameState;
        let state = |tick, game_state| EventInfo {
            tick,
            event: GraphwarEvent::GameStateInfo(GameStateInfoEvent { game_state }),
        };
        let effect = |tick, effect_type, start_tick| EventInfo {
            tick,
            event: GraphwarEvent::EffectInfo(EffectInfoEvent {
                effect_id: 1,
                pos_x: 0.,
                pos_y: 0.,
                effect_type,
                start_tick,
            }),
        };
        let events = vec![
            ev(900),
            state(30, GameState::ExecutingResults),
            state(12, GameState::WaitingForFunctions),
            effect(90, EffectType::Explosion, 21),
            effect(91, EffectType::Explosion, 4294967292),
            effect(92, EffectType::Death, 90),
            state(93, GameState::Setup),
            state(12, GameState::WaitingForFunctions),
            ev(20),
        ];
        let p = GraphwarReplayPlayer::new(events.clone());
        assert_eq!(p.events, events, "事件不排序，保留文件回退和同 tick 内顺序");
        assert_eq!(p.checkpoints, vec![5, 20, 30]);
        assert_eq!(p.clip_checkpoints, vec![12, 20]);
        assert_eq!((p.cursor, p.tick), (None, 0));
    }

    #[test]
    fn constructors_keep_empty_tables_and_zero_progress_for_empty_events() {
        for p in [
            GraphwarReplayPlayer::default(),
            GraphwarReplayPlayer::new(Vec::new()),
        ] {
            assert!(p.events.is_empty());
            assert!(p.checkpoints.is_empty());
            assert!(p.clip_checkpoints.is_empty());
            assert_eq!((p.cursor, p.tick), (None, 0));
        }
        let p = GraphwarReplayPlayer::new(vec![ev(7)]);
        assert_eq!(p.checkpoints, vec![7]);
        assert_eq!(p.clip_checkpoints, vec![7]);
    }

    /// Windows process 0x18018f158/1b0/1b4/2f8：采样一次、含上界、文件顺序、只分发。
    #[test]
    fn process_is_inclusive_in_file_order_and_captures_counter_once() {
        let mut p = player(&[2, 2, 1, 6, 3], &[]);
        let mut t = Recorder::new(0);
        t.clock_tick = 2;
        t.counter_after_dispatch = Some(100);
        p.process(&mut t);
        assert_eq!(t.dispatched, vec![2, 2, 1]);
        assert_eq!(
            t.calls,
            vec![Call::Dispatch(2), Call::Dispatch(2), Call::Dispatch(1)]
        );
        assert_eq!(t.tick_reads.get(), 1);
        assert_eq!((p.cursor, p.tick), (Some(2), 2));
        assert_eq!(
            t.clock_tick, 100,
            "dispatch 后计数器改变不改变本轮的截止 tick"
        );

        t.counter_after_dispatch = None;
        t.clock_tick = 6;
        t.calls.clear();
        p.process(&mut t);
        assert_eq!(t.dispatched, vec![2, 2, 1, 6, 3]);
        assert_eq!(t.calls, vec![Call::Dispatch(6), Call::Dispatch(3)]);
        assert_eq!(t.tick_reads.get(), 2);
        assert_eq!((p.cursor, p.tick), (Some(4), 6));
    }

    /// Windows 0x18018f1ba/1c1 在 clone/dispatch 前写游标。
    #[test]
    fn process_commits_cursor_before_dispatch() {
        let mut p = player(&[10, 20], &[]);
        p.tick = 77;
        let mut t = Recorder::new(0);
        t.clock_tick = 100;
        t.panic_on_dispatch = Some(20);
        let interrupted =
            std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| p.process(&mut t)));
        assert!(interrupted.is_err());
        assert_eq!(p.cursor, Some(1));
        assert_eq!(p.tick, 77, "播放器 tick 只在 process 尾部写采样值");
    }

    /// Windows 0x18018f174/2f8：EOF / 空表都更新 self.tick，没有自动暂停或重播分支。
    #[test]
    fn process_does_not_pause_or_restart_at_eof_and_updates_empty_player() {
        let mut p = player(&[1], &[]);
        let mut t = Recorder::new(0);
        for tick in [10, 20, 0] {
            t.clock_tick = tick;
            p.process(&mut t);
            assert_eq!(p.tick, tick);
            assert_eq!(p.cursor, Some(0));
            assert!(!p.is_paused(&t));
        }
        assert_eq!(
            t.calls,
            vec![Call::Dispatch(1)],
            "EOF 后不重启、不泵、不冻结或同步"
        );
        assert_eq!(t.tick_reads.get(), 3);

        let mut p = GraphwarReplayPlayer::default();
        t.clock_tick = 55;
        t.calls.clear();
        p.process(&mut t);
        assert_eq!((p.cursor, p.tick), (None, 55));
        assert!(t.calls.is_empty());
    }

    /// Windows 0x18018e063 在 e077 前：读到的是 pump 后的状态。
    #[test]
    fn inject_events_uses_state_after_event_pump() {
        let mut p = player(&[2], &[]);
        let mut t = Recorder::new(0);
        t.state_after_pump = Some(2);
        p.inject_events(0, 3, &mut t);
        assert_eq!(
            t.calls,
            vec![
                Call::Dispatch(2),
                Call::Pump(0),
                Call::ForcedTick(1),
                Call::Pump(1),
                Call::ForcedTick(2),
                Call::Pump(2),
                Call::ClientTick(3),
                Call::Pump(3),
                Call::Sync(3),
            ]
        );

        let mut p = player(&[2], &[]);
        let mut t = Recorder::new(2);
        t.state_after_pump = Some(0);
        p.inject_events(0, 3, &mut t);
        assert_eq!(
            t.calls,
            vec![
                Call::Dispatch(2),
                Call::Pump(0),
                Call::SetTick(2),
                Call::ClientTick(3),
                Call::Pump(3),
                Call::Sync(3),
            ]
        );
    }

    /// Windows 0x18018e31d..e37f：空文件也推进到 until，计数器已在目标之后则只同步。
    #[test]
    fn empty_injection_keeps_unconditional_tail_without_rewinding_clock() {
        let mut p = GraphwarReplayPlayer::default();
        let mut t = Recorder::new(2);
        p.inject_events(0, 2, &mut t);
        assert_eq!(
            t.calls,
            vec![
                Call::ClientTick(1),
                Call::Pump(1),
                Call::ClientTick(2),
                Call::Pump(2),
                Call::Sync(2),
            ]
        );
        assert_eq!((p.cursor, p.tick), (None, 2));

        t.calls.clear();
        t.clock_tick = 7;

        p.cursor = Some(9);
        p.inject_events(usize::MAX, 0, &mut t);
        assert_eq!(t.calls, vec![Call::Sync(7)]);
        assert_eq!((p.cursor, p.tick), (Some(9), 0));
        assert_eq!(t.clock_tick, 7);
    }

    /// Windows 0x18018e0b9：高状态事件 tick 回退时不倒退计数器；尾段仍按 until 推进。
    #[test]
    fn injection_keeps_file_order_for_regressing_ticks_and_does_not_clamp_eof() {
        let mut p = player(&[3, 1], &[]);
        let mut t = Recorder::new(2);
        p.inject_events(0, 5, &mut t);
        assert_eq!(t.dispatched, vec![3, 1]);
        assert_eq!((p.cursor, p.tick), (Some(1), 5));
        assert!(t.tick_handler_tick.is_empty());
        assert_eq!(
            t.calls,
            vec![
                Call::Dispatch(3),
                Call::Pump(0),
                Call::ForcedTick(1),
                Call::Pump(1),
                Call::ForcedTick(2),
                Call::Pump(2),
                Call::ForcedTick(3),
                Call::Pump(3),
                Call::Dispatch(1),
                Call::Pump(3),
                Call::ClientTick(4),
                Call::Pump(4),
                Call::ClientTick(5),
                Call::Pump(5),
                Call::Sync(5),
            ]
        );
    }

    /// Windows previous 0x18018e9ad：相等检查点的目标是前一项。
    #[test]
    fn previous_checkpoint_at_interior_checkpoint_selects_preceding_entry() {
        let mut p = player(&[50, 150, 250], &[100, 200, 300]);
        p.tick = 200;
        let mut t = Recorder::new(0);
        p.go_to_previous_checkpoint(&mut t);
        assert_eq!(t.dispatched, vec![50]);
        assert_eq!(p.tick, 100);
        assert_eq!(t.tick_handler_tick.first(), Some(&100));
    }

    /// Windows 0x18018e580：+1 包裹，cursor 续播，只有 inject 尾段，没有 pause。
    #[test]
    fn next_tick_resumes_without_pausing_and_wraps_u32() {
        let mut p = player(&[5, 6], &[]);
        p.tick = 5;
        let mut t = Recorder::new(0);
        t.clock_tick = 5;
        p.go_to_next_tick(&mut t);
        assert_eq!(t.dispatched, vec![5], "严格到 6，tick 6 留给下轮");
        assert_eq!((p.cursor, p.tick), (Some(0), 6));
        p.go_to_next_tick(&mut t);
        assert_eq!(t.dispatched, vec![5, 6]);
        assert_eq!((p.cursor, p.tick), (Some(1), 7));
        assert!(!p.is_paused(&t));
        assert_eq!(t.freezes, 0);

        let mut p = GraphwarReplayPlayer::default();
        p.tick = u32::MAX;
        let mut t = Recorder::new(2);
        t.clock_tick = u32::MAX;
        p.go_to_next_tick(&mut t);
        assert_eq!(p.tick, 0);
        assert_eq!(t.calls, vec![Call::Sync(u32::MAX)]);
    }

    /// Windows 0x18018e8a0：剪辑表 upper_bound 使用实参，与播放器 tick/普通表无关。
    #[test]
    fn next_clip_checkpoint_is_strictly_after_argument() {
        let mut p = player(&[], &[100, 200]);
        p.clip_checkpoints = vec![10, 40, 90];
        p.tick = 999;
        assert_eq!(p.get_next_clip_checkpoint(0), Some(10));
        assert_eq!(p.get_next_clip_checkpoint(10), Some(40));
        assert_eq!(p.get_next_clip_checkpoint(39), Some(40));
        assert_eq!(p.get_next_clip_checkpoint(90), None);
        assert_eq!(p.get_next_clip_checkpoint(u32::MAX), None);
        assert_eq!(
            GraphwarReplayPlayer::default().get_next_clip_checkpoint(0),
            None
        );
    }

    /// Windows pause/is_paused/toggle_pause：共享 TickHandler 的暂停状态，不造第二份状态机。
    #[test]
    fn pause_wrappers_delegate_and_pause_is_idempotent() {
        let p = GraphwarReplayPlayer::default();
        let mut t = Recorder::new(0);
        assert!(!p.is_paused(&t));
        p.pause(&mut t);
        p.pause(&mut t);
        assert!(p.is_paused(&t));
        assert_eq!(t.freezes, 1);
        p.toggle_pause(&mut t);
        assert!(!p.is_paused(&t));
        p.toggle_pause(&mut t);
        assert!(p.is_paused(&t));
        assert_eq!(t.calls, vec![Call::Freeze, Call::Toggle, Call::Toggle]);
        assert_eq!((p.cursor, p.tick), (None, 0));
    }

    /// 元素步长与 tick 偏移是反汇编里的立即数（`0x50` / `0x48`）。
    #[test]
    fn event_stride_and_tick_offset_match_the_binary() {
        assert_eq!(REPLAY_EVENT_STRIDE, 0x50);
        assert_eq!(REPLAY_EVENT_TICK_OFFSET, 0x48);
        assert_eq!(GAME_STATE_GATE_LIMIT, 2);
        assert_eq!(TICK_HANDLER_TICK_OFFSET, 0x58);
    }
}
