//! Linux / Android 的 WeakCaller 入口台账。跨平台具名对照见 fixtures/weak_specializations.tsv。
//! 释放时给出的值是整个分配大小。减去 24 得到值区域的跨度，可能包含末尾填充。

// ---------------------------------------------------------------------------
// RcBox / RefCell 布局常量：39 个单态化里一处不差
// ---------------------------------------------------------------------------

/// `RcBox<RefCell<T>>` 里 `strong` 的偏移。
pub const RCB_STRONG_OFFSET: usize = 0x00;
/// `RcBox<RefCell<T>>` 里 `weak` 的偏移。
pub const RCB_WEAK_OFFSET: usize = 0x08;
/// `RcBox<RefCell<T>>` 里 `RefCell.borrow` 标志的偏移。
pub const RCB_BORROW_OFFSET: usize = 0x10;
/// `RcBox<RefCell<T>>` 里 `T` 的偏移 —— 也就是 `&mut T` 的来源（`add x0,x19,#0x18`）。
pub const RCB_VALUE_OFFSET: usize = 0x18;

/// `RefCell` 的 `WRITING` 标志值：单态化里 `mov x9, #-1; str x9, [x0,#0x10]`
/// （x86 `movq $0xffffffffffffffff, 0x10(%rbx)`），释放时 `+1` 回到 `0`。
pub const BORROW_WRITING: isize = -1;

/// `Weak::new()` 的哨兵：`cmn x0, #1` / `cmp $0xffffffffffffffff, %rdi`。
pub const DANGLING_WEAK: usize = usize::MAX;

/// 39 处内联 `__rust_dealloc` 的**对齐**常量 —— 无一例外是 8。
pub const DEALLOC_ALIGN: usize = 8;

/// `RcBox<RefCell<T>>` 的分配尺寸 = `24 + size_of::<T>()`
/// （`24 = strong 8 + weak 8 + 借用标志 8`；`RefCell<T>` 自己不再补齐，
/// 因为 26 个类型的对齐都 ≤ 8）。
pub const RCB_PREFIX: usize = RCB_VALUE_OFFSET;

// ---------------------------------------------------------------------------
// 恢复台账：两个泛型方法的单态化矩阵
// ---------------------------------------------------------------------------

/// 两个泛型方法。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Method {
    /// `WeakCaller::call::<T, A>(weak, f, a)` —— 带一个载荷 `A`。
    Call,
    /// `WeakCaller::call_0::<T>(weak, f)` —— 无载荷。
    Call0,
}

/// 一个**外联**单态化（x86 目标 2026-08-28）。
#[derive(Debug, Clone, Copy)]
pub struct Mono {
    /// ELF 虚地址（Ghidra / REA 地址 = 本值 + `0x100000`）。
    pub addr: usize,
    /// `.eh_frame` FDE 长度，排除相邻入口间的 `int3` 对齐字节。
    pub len: usize,
    /// 属于哪个方法。
    pub method: Method,
    /// `T` 的类型名（来自调用点交出的 `f`）。
    pub ty: &'static str,
    /// `size_of::<T>()`，由内联 `dealloc` 布局常量 − 24 得到。
    pub size_of_t: usize,
    /// 载荷 `A` 的整数寄存器数。`None` 表示 `call_0` 或闭包体内联、无可观测传参。
    pub payload_words: Option<u8>,
    /// 调用点实际交出去的 `f`（`T::method`）——「谁在用它」的签名级证据。
    pub f: &'static [&'static str],
}

/// arm64 2.0.60（未 strip）的落点，用符号哈希对齐同一个 `T`。
#[derive(Debug, Clone, Copy)]
pub struct Arm64Mono {
    /// ELF 虚地址。
    pub addr: usize,
    /// 函数长度（`st_size`）。
    pub len: usize,
    /// 属于哪个方法。
    pub method: Method,
    /// `T` 的类型名。
    pub ty: &'static str,
    /// `RcBox<RefCell<T>>` 的分配尺寸（= `24 + size_of::<T>()` = 内联 `dealloc` 的 size 常量）。
    pub rcb_size: usize,
    /// legacy mangling 的 `h<16 hex>` 后缀（同一泛型实参 = 同一哈希；链接器 ICF 会让**多个**
    /// 哈希落在同一地址，见 `docs/02-module-map.md` §34）。
    pub sym_hash: &'static str,
    /// 内联进来的 `Rc::<RefCell<T>>::drop_slow` 实例哈希。
    pub drop_slow: &'static str,
}

/// 一个 `T` 在两个架构上的出现情况。
#[derive(Debug, Clone, Copy)]
pub struct Ty {
    /// 类型名。
    pub name: &'static str,
    /// `size_of::<T>()`。
    pub size_of_t: usize,
    /// `(有 call, 有 call_0)` —— x86 目标。
    pub x86: (bool, bool),
    /// `(有 call, 有 call_0)` —— arm64 2.0.60。
    pub arm64: (bool, bool),
}

/// 冲突时 Linux 机器码传给 panic 的两个 `Location`（**观测**）。
pub const ANCHORS: [(Method, &str, u32, u32); 2] = [
    (Method::Call0, "src/weak_caller.rs", 11, 28),
    (Method::Call, "src/weak_caller.rs", 17, 28),
];

/// 内联站点：`call` 被**整个抄进调用者**、因而没有外联单态化的地方。
///
/// 这正是 `fixtures/module_map.tsv` 把 `weak_caller.rs` 记成 **40** 而进度尺记成
/// **39** 的原因 —— 那个多出来的 `0x3d4fa0` 是 `GraphwarGameRecorder` 自己的方法，
/// 只因内联了 `call` 才引用到 `src/weak_caller.rs:17:28`。
/// （`docs/02-module-map.md` §20 与 §21 里按「锚」数出来的 40 要按本条读。）
pub const INLINED_CALL_SITES: [(usize, usize, &str, &str); 3] = [
    (
        0x3d4fa0,
        704,
        "x86",
        "GraphwarGameRecorder 订阅回调（自身 panic 锚 src/graphwar_game_recorder.rs:107:105 / 108:41）",
    ),
    (
        0x3da9bc,
        740,
        "arm64",
        "GraphwarTargetManager::subscribe_to_events_event_handler::{{closure}}",
    ),
    (
        0x3e9c58,
        744,
        "arm64",
        "GraphwarEntityEffectManager::subscribe_to_events_event_handler::{{closure}}",
    ),
];

/// 39 个外联单态化（x86 目标 2026-08-28，stripped）。
pub const MONOS: [Mono; 39] = [
    Mono { addr: 0x3d10e0, len: 231, method: Method::Call, ty: "GraphwarPlayerScreenControl", size_of_t: 32, payload_words: Some(2), f: &["GraphwarPlayerScreenControl::face_button_pressed", "GraphwarPlayerScreenControl::hat_button_pressed", "GraphwarPlayerScreenControl::skin_button_pressed"] },
    Mono { addr: 0x3d11d0, len: 228, method: Method::Call, ty: "GraphwarTargetManager", size_of_t: 72, payload_words: Some(1), f: &["GraphwarTargetManager::subscribe_to_events_event_handler"] },
    Mono { addr: 0x3d12c0, len: 228, method: Method::Call, ty: "GraphwarColorManager", size_of_t: 120, payload_words: Some(1), f: &["GraphwarColorManager::handle_entity_removed_event"] },
    Mono { addr: 0x3d13b0, len: 217, method: Method::Call, ty: "GraphwarTickHandler", size_of_t: 72, payload_words: Some(1), f: &["GraphwarTickHandler::handle_connected_to_server_event"] },
    Mono { addr: 0x3d1490, len: 228, method: Method::Call, ty: "GraphwarLocalPlayerManager", size_of_t: 64, payload_words: Some(1), f: &["GraphwarLocalPlayerManager::handle_connected_to_server", "GraphwarLocalPlayerManager::handle_entity_removed_event", "GraphwarLocalPlayerManager::handle_player_info"] },
    Mono { addr: 0x3d1580, len: 228, method: Method::Call, ty: "GraphwarNameManager", size_of_t: 72, payload_words: Some(1), f: &["GraphwarNameManager::handle_entity_removed_event"] },
    Mono { addr: 0x3d1670, len: 228, method: Method::Call, ty: "GraphwarClientConnectionHandler", size_of_t: 112, payload_words: Some(1), f: &["GraphwarClientConnectionHandler::forward_event", "GraphwarClientConnectionHandler::handle_connected_to_server"] },
    Mono { addr: 0x3d1760, len: 228, method: Method::Call, ty: "GraphwarPlanePosManager", size_of_t: 24, payload_words: Some(1), f: &["GraphwarPlanePosManager::handle_entity_removed_event"] },
    Mono { addr: 0x3d1850, len: 228, method: Method::Call, ty: "GraphwarComputerPlayerManager", size_of_t: 72, payload_words: Some(1), f: &["GraphwarComputerPlayerManager::handle_entity_removed_event", "GraphwarComputerPlayerManager::handle_tick", "GraphwarComputerPlayerManager::handle_turn_info_event"] },
    Mono { addr: 0x3d1940, len: 228, method: Method::Call, ty: "GraphwarLifeManager", size_of_t: 72, payload_words: Some(1), f: &["GraphwarLifeManager::handle_entity_removed_event", "GraphwarLifeManager::handle_tick_event"] },
    Mono { addr: 0x3d1a30, len: 228, method: Method::Call, ty: "GraphwarGameStateManager", size_of_t: 296, payload_words: Some(1), f: &["GraphwarGameStateManager::handle_chat_message", "GraphwarGameStateManager::handle_connection_removed_event", "GraphwarGameStateManager::handle_entity_removed_event", "GraphwarGameStateManager::handle_function_points", "GraphwarGameStateManager::handle_graphics_info", "GraphwarGameStateManager::handle_new_connection_event"] },
    Mono { addr: 0x3d1b20, len: 228, method: Method::Call, ty: "GraphwarRankManager", size_of_t: 72, payload_words: Some(1), f: &["GraphwarRankManager::handle_entity_removed_event"] },
    Mono { addr: 0x3d1c10, len: 228, method: Method::Call, ty: "GraphwarTurnManager", size_of_t: 32, payload_words: Some(1), f: &["GraphwarTurnManager::handle_entity_removed_event"] },
    Mono { addr: 0x3d1d00, len: 228, method: Method::Call, ty: "GraphwarTeamManager", size_of_t: 32, payload_words: Some(1), f: &["GraphwarTeamManager::handle_entity_removed_event", "GraphwarTeamManager::send_all_info_events"] },
    Mono { addr: 0x3d1df0, len: 228, method: Method::Call, ty: "GraphwarAudioControl", size_of_t: 216, payload_words: Some(1), f: &["GraphwarAudioControl::effect_info_event", "GraphwarAudioControl::game_state_event"] },
    Mono { addr: 0x3d1ee0, len: 228, method: Method::Call, ty: "GraphwarSoldierManager", size_of_t: 72, payload_words: Some(1), f: &["GraphwarSoldierManager::handle_entity_removed_event"] },
    Mono { addr: 0x3d1fd0, len: 228, method: Method::Call, ty: "GraphwarGraphicsManager", size_of_t: 168, payload_words: Some(1), f: &["GraphwarGraphicsManager::handle_entity_removed_event"] },
    Mono { addr: 0x3d20c0, len: 228, method: Method::Call, ty: "GraphwarObstacleManager", size_of_t: 80, payload_words: Some(1), f: &["GraphwarObstacleManager::handle_tick_event"] },
    Mono { addr: 0x3d21b0, len: 228, method: Method::Call, ty: "GraphwarServerConnectionHandler", size_of_t: 128, payload_words: Some(1), f: &["GraphwarServerConnectionHandler::forward_connection_specific_event", "GraphwarServerConnectionHandler::forward_event", "GraphwarServerConnectionHandler::handle_ban_connection_request_event", "GraphwarServerConnectionHandler::handle_clear_bans_request_event", "GraphwarServerConnectionHandler::handle_connection_removed_event"] },
    Mono { addr: 0x3d22a0, len: 149, method: Method::Call, ty: "GraphwarPlayScreenControl", size_of_t: 144, payload_words: None, f: &[] },
    Mono { addr: 0x3d2340, len: 228, method: Method::Call, ty: "GraphwarEntityEffectManager", size_of_t: 72, payload_words: Some(1), f: &["GraphwarEntityEffectManager::subscribe_to_events_event_handler"] },
    Mono { addr: 0x3d2430, len: 228, method: Method::Call, ty: "GraphwarPlayerManager", size_of_t: 72, payload_words: Some(1), f: &["GraphwarPlayerManager::handle_entity_removed_event"] },
    Mono { addr: 0x3d2520, len: 228, method: Method::Call, ty: "FunctionHistoryRecorder", size_of_t: 48, payload_words: Some(1), f: &["FunctionHistoryRecorder::handle_function_fire_event"] },
    Mono { addr: 0x3d2610, len: 222, method: Method::Call0, ty: "GraphwarLifeManager", size_of_t: 72, payload_words: None, f: &["GraphwarLifeManager::send_all_info_events"] },
    Mono { addr: 0x3d26f0, len: 222, method: Method::Call0, ty: "GraphwarPlayerManager", size_of_t: 72, payload_words: None, f: &["GraphwarPlayerManager::send_all_info_events"] },
    Mono { addr: 0x3d27d0, len: 222, method: Method::Call0, ty: "GraphwarRankManager", size_of_t: 72, payload_words: None, f: &["GraphwarRankManager::send_all_info_events"] },
    Mono { addr: 0x3d28b0, len: 222, method: Method::Call0, ty: "GraphwarGraphicsManager", size_of_t: 168, payload_words: None, f: &["GraphwarGraphicsManager::send_all_info_events"] },
    Mono { addr: 0x3d2990, len: 222, method: Method::Call0, ty: "GraphwarModeManager", size_of_t: 32, payload_words: None, f: &["GraphwarModeManager::send_all_info_events"] },
    Mono { addr: 0x3d2a70, len: 222, method: Method::Call0, ty: "GraphwarServerConnectionHandler", size_of_t: 128, payload_words: None, f: &["GraphwarServerConnectionHandler::tick"] },
    Mono { addr: 0x3d2b50, len: 222, method: Method::Call0, ty: "GraphwarLobbyControl", size_of_t: 96, payload_words: None, f: &["GraphwarLobbyControl::show_local_button", "GraphwarLobbyControl::show_global_button"] },
    Mono { addr: 0x3d2c30, len: 222, method: Method::Call0, ty: "GraphwarColorManager", size_of_t: 120, payload_words: None, f: &["GraphwarColorManager::send_all_info_events"] },
    Mono { addr: 0x3d2d10, len: 222, method: Method::Call0, ty: "GraphwarNameManager", size_of_t: 72, payload_words: None, f: &["GraphwarNameManager::send_all_info_events"] },
    Mono { addr: 0x3d2df0, len: 222, method: Method::Call0, ty: "GraphwarEntityEffectManager", size_of_t: 72, payload_words: None, f: &["GraphwarEntityEffectManager::subscribe_to_events_event_handler"] },
    Mono { addr: 0x3d2ed0, len: 222, method: Method::Call0, ty: "GraphwarTurnManager", size_of_t: 32, payload_words: None, f: &["GraphwarTurnManager::send_all_info_events"] },
    Mono { addr: 0x3d2fb0, len: 222, method: Method::Call0, ty: "GraphwarEffectManager", size_of_t: 72, payload_words: None, f: &["GraphwarEffectManager::tick"] },
    Mono { addr: 0x3d3090, len: 222, method: Method::Call0, ty: "GraphwarPlanePosManager", size_of_t: 24, payload_words: None, f: &["GraphwarPlanePosManager::send_all_info_events"] },
    Mono { addr: 0x3d3170, len: 222, method: Method::Call0, ty: "GraphwarSoldierManager", size_of_t: 72, payload_words: None, f: &["GraphwarSoldierManager::send_all_info_events"] },
    Mono { addr: 0x3d3250, len: 222, method: Method::Call0, ty: "GraphwarClientConnectionHandler", size_of_t: 112, payload_words: None, f: &["GraphwarClientConnectionHandler::tick"] },
    Mono { addr: 0x3d3330, len: 222, method: Method::Call0, ty: "GraphwarTargetManager", size_of_t: 72, payload_words: None, f: &["GraphwarTargetManager::subscribe_to_events_event_handler"] },
];

/// 35 个外联单态化（arm64 2.0.60，未 strip）。
pub const ARM64_MONOS: [Arm64Mono; 35] = [
    Arm64Mono { addr: 0x3d519c, len: 296, method: Method::Call, ty: "GraphwarPlanePosManager", rcb_size: 48, sym_hash: "00e436b2988aa846", drop_slow: "01e7d713d29a0fe1" },
    Arm64Mono { addr: 0x3d52c4, len: 296, method: Method::Call, ty: "GraphwarPlayerManager", rcb_size: 96, sym_hash: "0b1b6597a01f8b72", drop_slow: "224f049bc5e37134" },
    Arm64Mono { addr: 0x3d53ec, len: 296, method: Method::Call, ty: "GraphwarClientConnectionHandler", rcb_size: 136, sym_hash: "120a738c27fd00b8", drop_slow: "32babd08acb4c7c9" },
    Arm64Mono { addr: 0x3d5514, len: 296, method: Method::Call, ty: "GraphwarRankManager", rcb_size: 96, sym_hash: "282f772c6deba39c", drop_slow: "224f049bc5e37134" },
    Arm64Mono { addr: 0x3d563c, len: 296, method: Method::Call, ty: "GraphwarLocalPlayerManager", rcb_size: 88, sym_hash: "2a3210aab08a2aaa", drop_slow: "52fb93de21a12888" },
    Arm64Mono { addr: 0x3d5764, len: 296, method: Method::Call, ty: "GraphwarTurnManager", rcb_size: 56, sym_hash: "3254d08c48305ae6", drop_slow: "2889975f7ec3b8ab" },
    Arm64Mono { addr: 0x3d588c, len: 196, method: Method::Call, ty: "GraphwarPlayScreenControl", rcb_size: 168, sym_hash: "3bfa43109446b39a", drop_slow: "30478d50b63ac2ff" },
    Arm64Mono { addr: 0x3d5950, len: 296, method: Method::Call, ty: "GraphwarGraphicsManager", rcb_size: 192, sym_hash: "5330184ec8123d95", drop_slow: "843f69af095548ba" },
    Arm64Mono { addr: 0x3d5a78, len: 296, method: Method::Call, ty: "GraphwarSoldierManager", rcb_size: 96, sym_hash: "5e77054d42116aed", drop_slow: "224f049bc5e37134" },
    Arm64Mono { addr: 0x3d5ba0, len: 296, method: Method::Call, ty: "GraphwarAudioControl", rcb_size: 240, sym_hash: "61a362a3df84f831", drop_slow: "ddf440e452177e9a" },
    Arm64Mono { addr: 0x3d5cc8, len: 296, method: Method::Call, ty: "GraphwarObstacleManager", rcb_size: 104, sym_hash: "62ce47fb4a7007f4", drop_slow: "842337f993eb9c61" },
    Arm64Mono { addr: 0x3d5df0, len: 296, method: Method::Call, ty: "GraphwarGameStateManager", rcb_size: 320, sym_hash: "76a37f0675e9dac3", drop_slow: "919984934fa7c29c" },
    Arm64Mono { addr: 0x3d5f18, len: 296, method: Method::Call, ty: "GraphwarLifeManager", rcb_size: 96, sym_hash: "85c2bad31525142a", drop_slow: "847280a99c1c2479" },
    Arm64Mono { addr: 0x3d6040, len: 296, method: Method::Call, ty: "GraphwarServerConnectionHandler", rcb_size: 152, sym_hash: "8a7689704334bfe7", drop_slow: "0dafa793e65eeaec" },
    Arm64Mono { addr: 0x3d6168, len: 296, method: Method::Call, ty: "GraphwarTeamManager", rcb_size: 56, sym_hash: "909fcfdcf944cd74", drop_slow: "a0dcc915dbb095ff" },
    Arm64Mono { addr: 0x3d6290, len: 288, method: Method::Call, ty: "GraphwarTickHandler", rcb_size: 96, sym_hash: "998b7fb5eda26fc8", drop_slow: "d1046d7bfe4a3f60" },
    Arm64Mono { addr: 0x3d63b0, len: 296, method: Method::Call, ty: "GraphwarColorManager", rcb_size: 144, sym_hash: "b73415c3b3ac3398", drop_slow: "6e8aa413316f6a57" },
    Arm64Mono { addr: 0x3d64d8, len: 296, method: Method::Call, ty: "GraphwarNameManager", rcb_size: 96, sym_hash: "b83253edf58d89ff", drop_slow: "85479827b2c500ef" },
    Arm64Mono { addr: 0x3d6600, len: 296, method: Method::Call, ty: "GraphwarComputerPlayerManager", rcb_size: 96, sym_hash: "cefa3b7c7bd4d534", drop_slow: "3971363ef8d504a4" },
    Arm64Mono { addr: 0x3d6728, len: 300, method: Method::Call, ty: "GraphwarPlayerScreenControl", rcb_size: 56, sym_hash: "e1a277a20a054ef4", drop_slow: "d3f5d1b294e5ffb4" },
    Arm64Mono { addr: 0x3d6854, len: 296, method: Method::Call, ty: "FunctionHistoryRecorder", rcb_size: 72, sym_hash: "e8cddffb03ebe5dd", drop_slow: "9a24933500f76c29" },
    Arm64Mono { addr: 0x3d697c, len: 288, method: Method::Call0, ty: "GraphwarEffectManager", rcb_size: 96, sym_hash: "14a774dc55097e4a", drop_slow: "54306ce41595f772" },
    Arm64Mono { addr: 0x3d6a9c, len: 288, method: Method::Call0, ty: "GraphwarServerConnectionHandler", rcb_size: 152, sym_hash: "564f4745d2e76c1c", drop_slow: "0dafa793e65eeaec" },
    Arm64Mono { addr: 0x3d6bbc, len: 288, method: Method::Call0, ty: "GraphwarGraphicsManager", rcb_size: 192, sym_hash: "71387b189f98a59b", drop_slow: "843f69af095548ba" },
    Arm64Mono { addr: 0x3d6cdc, len: 288, method: Method::Call0, ty: "GraphwarLobbyControl", rcb_size: 120, sym_hash: "7c9d55e7bedf2e76", drop_slow: "50474f20e6524cf1" },
    Arm64Mono { addr: 0x3d6dfc, len: 288, method: Method::Call0, ty: "GraphwarClientConnectionHandler", rcb_size: 136, sym_hash: "9b79d391f827ae5b", drop_slow: "32babd08acb4c7c9" },
    Arm64Mono { addr: 0x3d6f1c, len: 288, method: Method::Call0, ty: "GraphwarRankManager", rcb_size: 96, sym_hash: "9dc227088edcdcb3", drop_slow: "224f049bc5e37134" },
    Arm64Mono { addr: 0x3d703c, len: 288, method: Method::Call0, ty: "GraphwarPlanePosManager", rcb_size: 48, sym_hash: "a9b1a2aad86129df", drop_slow: "01e7d713d29a0fe1" },
    Arm64Mono { addr: 0x3d715c, len: 288, method: Method::Call0, ty: "GraphwarSoldierManager", rcb_size: 96, sym_hash: "c18637a6cfd79a81", drop_slow: "224f049bc5e37134" },
    Arm64Mono { addr: 0x3d727c, len: 288, method: Method::Call0, ty: "GraphwarPlayerManager", rcb_size: 96, sym_hash: "c2424e0c4ad615e1", drop_slow: "224f049bc5e37134" },
    Arm64Mono { addr: 0x3d739c, len: 288, method: Method::Call0, ty: "GraphwarTurnManager", rcb_size: 56, sym_hash: "d22e599d4eceece3", drop_slow: "2889975f7ec3b8ab" },
    Arm64Mono { addr: 0x3d74bc, len: 288, method: Method::Call0, ty: "GraphwarNameManager", rcb_size: 96, sym_hash: "d85bd4dfcbc46294", drop_slow: "85479827b2c500ef" },
    Arm64Mono { addr: 0x3d75dc, len: 288, method: Method::Call0, ty: "GraphwarLifeManager", rcb_size: 96, sym_hash: "dfb23eb897cbef1c", drop_slow: "847280a99c1c2479" },
    Arm64Mono { addr: 0x3d76fc, len: 288, method: Method::Call0, ty: "GraphwarModeManager", rcb_size: 56, sym_hash: "e323d0311ec314fe", drop_slow: "506992fcac9b06a7" },
    Arm64Mono { addr: 0x3d781c, len: 288, method: Method::Call0, ty: "GraphwarColorManager", rcb_size: 144, sym_hash: "e4ea168028b0113e", drop_slow: "6e8aa413316f6a57" },
];

/// 26 个类型。
/// `Method` × `T` 的实例化矩阵（26 个类型）。
pub const TYPES: [Ty; 26] = [
    Ty { name: "FunctionHistoryRecorder", size_of_t: 48, x86: (true, false), arm64: (true, false) },
    Ty { name: "GraphwarAudioControl", size_of_t: 216, x86: (true, false), arm64: (true, false) },
    Ty { name: "GraphwarClientConnectionHandler", size_of_t: 112, x86: (true, true), arm64: (true, true) },
    Ty { name: "GraphwarColorManager", size_of_t: 120, x86: (true, true), arm64: (true, true) },
    Ty { name: "GraphwarComputerPlayerManager", size_of_t: 72, x86: (true, false), arm64: (true, false) },
    Ty { name: "GraphwarEffectManager", size_of_t: 72, x86: (false, true), arm64: (false, true) },
    Ty { name: "GraphwarEntityEffectManager", size_of_t: 72, x86: (true, true), arm64: (false, false) },
    Ty { name: "GraphwarGameStateManager", size_of_t: 296, x86: (true, false), arm64: (true, false) },
    Ty { name: "GraphwarGraphicsManager", size_of_t: 168, x86: (true, true), arm64: (true, true) },
    Ty { name: "GraphwarLifeManager", size_of_t: 72, x86: (true, true), arm64: (true, true) },
    Ty { name: "GraphwarLobbyControl", size_of_t: 96, x86: (false, true), arm64: (false, true) },
    Ty { name: "GraphwarLocalPlayerManager", size_of_t: 64, x86: (true, false), arm64: (true, false) },
    Ty { name: "GraphwarModeManager", size_of_t: 32, x86: (false, true), arm64: (false, true) },
    Ty { name: "GraphwarNameManager", size_of_t: 72, x86: (true, true), arm64: (true, true) },
    Ty { name: "GraphwarObstacleManager", size_of_t: 80, x86: (true, false), arm64: (true, false) },
    Ty { name: "GraphwarPlanePosManager", size_of_t: 24, x86: (true, true), arm64: (true, true) },
    Ty { name: "GraphwarPlayScreenControl", size_of_t: 144, x86: (true, false), arm64: (true, false) },
    Ty { name: "GraphwarPlayerManager", size_of_t: 72, x86: (true, true), arm64: (true, true) },
    Ty { name: "GraphwarPlayerScreenControl", size_of_t: 32, x86: (true, false), arm64: (true, false) },
    Ty { name: "GraphwarRankManager", size_of_t: 72, x86: (true, true), arm64: (true, true) },
    Ty { name: "GraphwarServerConnectionHandler", size_of_t: 128, x86: (true, true), arm64: (true, true) },
    Ty { name: "GraphwarSoldierManager", size_of_t: 72, x86: (true, true), arm64: (true, true) },
    Ty { name: "GraphwarTargetManager", size_of_t: 72, x86: (true, true), arm64: (false, false) },
    Ty { name: "GraphwarTeamManager", size_of_t: 32, x86: (true, false), arm64: (true, false) },
    Ty { name: "GraphwarTickHandler", size_of_t: 72, x86: (true, false), arm64: (true, false) },
    Ty { name: "GraphwarTurnManager", size_of_t: 32, x86: (true, true), arm64: (true, true) },
];
