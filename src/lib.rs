//! Graphwar II —— 从 `libgraphwarrust.so` 静态逆向复原的实现。
//!
//! 本 crate 只放**已被二进制证据支持**的东西。凡未验证的模块一律留空并标注 TODO，
//! 不用"猜一个能跑的实现"来充数。
//!
//! 证据与验证方法见 `docs/06-verification.md`；算法细节见 `docs/`。
//!
//! 目标二进制：`libgraphwarrust.so`（GDExtension, Rust, stripped, x86-64）。
//! 地址约定：Ghidra/REA 地址 = 文件地址 + `0x100000`。

#![allow(dead_code)]

/// `enum Function` 的判别值，等价于原程序里 16 字节 token 的 `tag` 字段。
///
/// 编号不是猜的：`.rodata` 里这些变体名以连续字符串形式存在
/// （`VAR_X VAR_Y VAR_DY ADD ... CONST LEFT_BRACKET RIGHT_BRACKET`），
/// 与解析器里产生的编号一一对应。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u64)]
pub enum Function {
    VarX = 0,
    VarY = 1,
    VarDy = 2,
    Add = 3,
    Sub = 4,
    UnaryMinus = 5,
    Mul = 6,
    Divide = 7,
    Pow = 8,
    Sqrt = 9,
    /// 注意：是 log10，不是自然对数。
    Log = 10,
    Ln = 11,
    Exp = 12,
    Abs = 13,
    Sin = 14,
    Cos = 15,
    Tan = 16,
    Const = 17,
    LeftBracket = 18,
    RightBracket = 19,
}

/// 原程序里的 token：`{ tag: u64, value: f64 }`，16 字节。
///
/// `value` 只在 [`Function::Const`] 时有意义。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Token {
    pub tag: Function,
    pub value: f64,
}

impl Token {
    pub const fn op(tag: Function) -> Self {
        Self { tag, value: 0.0 }
    }

    pub const fn constant(value: f64) -> Self {
        Self { tag: Function::Const, value }
    }
}

// ---------------------------------------------------------------------------
// 调参常量：全部直接读自 `.rodata`，地址见图注。改动前先读 docs/04-path-sampling.md。
// ---------------------------------------------------------------------------

/// 棋盘 X 半宽，`0x19fbc8`。点入列前硬检查 `|x| <= 25`。
pub const MAX_ABS_X: f64 = 25.0;

/// 棋盘 Y 半高，`0x19fd40`。
pub const MAX_ABS_Y: f64 = 15.0;

/// 服务器使用的弦长（步长），`0x3f847ae147ae147b` = **0.01**。
///
/// 这是 `AGENTS.md` 的 "Hard facts (do not re-derive)" 表里的一条。
/// **不要用 0.5** —— 那会让停点产生约 ±0.25 的离散化误差，
/// 看起来"大致对"但永远差一截（`docs/89` §3）。
pub const SERVER_STEP: f64 = 0.01;

/// 弦长收敛容差，`0x19fc78`。判据是 `|L - step| < 0.001`。
pub const LENGTH_TOL: f64 = 0.001;

/// 点数预算基数，`0x19f8c0`：`n = (200.0 / step) as i32`（Rust 饱和转换）。
pub const TOTAL_LEN: f64 = 200.0;

/// 每个点最多二分多少次。
pub const MAX_BISECT_STEPS: u32 = 100;

/// 服务端固定使用的步长，`0x3f847ae147ae147b`（= 0.01）。
pub const STEP_DEFAULT: f64 = 0.01;

/// π 的别名 `n` 的值。
pub const PI: f64 = std::f64::consts::PI;

/// 常量记号 `e`。
pub const E: f64 = std::f64::consts::E;

// ---------------------------------------------------------------------------
// 模块状态
// ---------------------------------------------------------------------------
//
// 文件 ↔ 原版模块的完整对照表在 docs/02-module-map.md §17（**别在这里另抄一份**，
// 抄两份必然过期）。这里只留一句口径：
//
//     文件名 = 原版模块名；指不到原版模块的，全部在 src/_scaffold/（我方自造）。
//
// 核心算法入口（均与真二进制逐位对拍）：
//
//     math_function::parse                  文本 -> 前缀 token   @0x4ed670  docs/03-function-language.md
//     math_function::eval                   前缀 token -> f64    @0x4eb9d0  docs/03-function-language.md
//     graphwar_path_calculator::calculate   点序列采样           @0x3c2530  docs/04-path-sampling.md
//     graphwar_shot_calculator::correction  修正常数             @0x3c5f70  docs/05-shot-pipeline.md
//
// 说明：原程序还有一趟常量折叠（@0x4eb830），但它不改变数值结果，
// 现有对拍中解析产物已与该行为相容，故本 crate 暂未单列该步骤。

// ---- 复原层：每个文件都必须能指到原版模块（docs/02-module-map.md §17）----
pub mod math_function;
pub mod graphwar_path_calculator;
pub mod plane;
/// 原版 `entity_drawer.rs` 的图元级复原（`EntityDrawer::draw` = vaddr `0x4b2890`）。
pub mod entity_drawer;
pub mod events;
/// 原版 `graphwar_event_handler.rs`：事件名 → **判别值**的分派层
/// （`0x3d3630` `process_events` / `0x3d38f0` `subscribe_to_event` 的 `panic::Location`
/// 就落在这个文件上 —— `fixtures/boundary_audit.tsv`；2026-11-26 T30 从 `events.rs` 切出）。
/// 事件类型与线格式（`graphwar_event.rs`，原版模块）。T107 落 `make_new_connection_request_event`
/// 与 `serialize`/`deserialize` 的固有方法；13 条 `<impl Serialize/Deserialize>` 是 `#[derive]` 展开体
/// ⇒ 按 `na:other/serde-derive` 记账（`docs/06-verification.md` (6-155)）。
pub mod graphwar_event;
pub mod graphwar_event_handler;
/// 原版 `graphwar_remote_event_handler.rs`：远端事件处理器
/// （`0x3dee00` `handle_client_remote_event` / `0x3e5910` `is_leader` 的 `panic::Location`
/// 落在这个文件上 —— `fixtures/boundary_audit.tsv`）。
/// ⚠️ **两个函数体尚未落码**，本文件目前装的是证据行（见文件头 §2「我方现状」）。
pub mod graphwar_remote_event_handler;
pub mod graphwar_life_manager;
pub mod graphwar_turn_manager;
pub mod server;
/// 原版 `graphwar_server_connection_handler.rs`：服务端每连接处理器
/// （台账 6 条 mismatch 的 `panic::Location` 主文件全是它；2026-11-26 T30 从 `server.rs` 切出）。
pub mod graphwar_server_connection_handler;
pub mod graphwar_tick_handler;
pub mod game;
pub mod graphwar_level_generator;
pub mod graphwar_game_server;
pub mod graphwar_game_state_manager;
pub mod graphwar_function_evolutionator;
pub mod graphwar_setup_control;
pub mod graphwar_client_connection_handler;
pub mod graphwar_audio_control;
pub mod graphwar_graphics_manager;
pub mod graphwar_local_player_manager;
pub mod graphwar_player_manager;
pub mod graphwar_name_manager;
pub mod graphwar_target_manager;
pub mod graphwar_entity_effect_manager;
pub mod graphwar_effect_manager;
pub mod graphwar_game_recorder;
pub mod graphwar_video_writer;
// 这两个模块的**字段布局**是 2026-11-08 任务 22 解出来的（32 B / 4 字段、80 B / 5 字段，
// 三向交叉验证：arm64 2.0.60 / x86 Linux 2.0.60 / Windows 2.0.60 DLL）。
// 任务书当时把 `src/lib.rs` 列为禁区，所以先用 `#[path]` 临时挂在 `_scaffold::root_wiring` 下；
// 现在挂回 crate 根（`docs/16` §46；原第 46.8 节那次迁移的逐轮记录已删，历史见 git log，两个文件一行没改）。
pub mod graphwar_function_manager;
pub mod graphwar_obstacle_manager;
pub mod graphwar_replay_control;
pub mod function_drawer;
pub mod function_history_recorder;
pub mod function_button_manager;
pub mod button_manager;
pub mod obstacle_drawer;
pub mod function_token;
pub mod polish_notation_converter;
pub mod graphwar_mode_manager;
pub mod graphwar_event_queue;
pub mod graphwar_crash_reporter;
pub mod backtracer;
pub mod graphwar_logger;
pub mod graphwar_draw_util;
pub mod graphwar_player_config;
pub mod graphwar_campaign_control;
pub mod graphwar_stream_buffer;
pub mod graphwar_replay_reader;
pub mod graphwar_lan_broadcaster_v6;
pub mod graphwar_server_broker_handler;
pub mod server_broker_request_connection;
pub mod graphwar_game_info;
pub mod graphwar_texture_loader;
pub mod graphwar_color_manager;
pub mod graphwar_lobby_control;
pub mod graphwar_rank_manager;
pub mod graphwar_backend;
pub mod graphwar_nodes;
pub mod graphwar_player_screen_control;
pub mod graphwar_team_manager;
pub mod graphwar_soldier_manager;
pub mod graphwar_computer_player_manager;
pub mod graphwar_module_container;
pub mod weak_caller;
pub mod graphwar_plane;
/// 位置表管理器 `graphwar_plane_pos_manager.rs`（24 B 布局 + `PosInfo` 事件的两个方向）。
/// 第八轮解出（`docs/16-client.md` §44）；逐字段证据见文件头。
pub mod graphwar_plane_pos_manager;
pub mod player_showcase;
pub mod graphwar_lan_vbox;
pub mod graphwar_button;
pub mod graphwar_long_press_animation;
pub mod graphwar_function_input;
pub mod graphwar_ad_switch;
pub mod effect_drawer;
pub mod axis_drawer;
pub mod graphwar_root_node;
pub mod graphwar_level_manager;
pub mod graphwar_game_client;
pub mod turnstate;
pub mod graphwar_shot_calculator;
// 回放播放器（docs/133）：gzip + JSONL 读取、按 tick 还原局面、播放时钟。
pub mod graphwar_replay_player;
/// 对局界面控制器 `graphwar_play_screen_control.rs`（10 个可归属函数）。
/// 逐函数规格见 `docs/14-turn.md` §9；本模块只放**已被反汇编证据支持**的部分。
pub mod graphwar_play_screen_control;
/// 封禁表 `graphwar_ban_list.rs`（96 B = 两个 48 B 的 `HashMap`；原版模块，**此前不在
/// `docs/coverage-matrix.tsv` / 78 模块表里** —— 它体内一条 `panic::Location` 都没有）。
/// T109 落码：`new`(arm64 `0x4086a0`) / `is_connection_banned`(`0x408460`)，见 `docs/06-verification.md` (6-153)。
pub mod graphwar_ban_list;
/// 版本串 `graphwar_version.rs`（原版模块，同样**此前不在任何模块清单里**）。
/// T109 落码：`graphwar_version_get_full_version`(arm64 `0x3913e4`) = `"2.0.60"`。
pub mod graphwar_version;
/// 全局唯一 ID 发生器 `graphwar_id_maker.rs`：函数内静态 `CURRENT_ID`（初值 1，`lock xadd`）。
pub mod graphwar_id_maker;
/// 作用域计时探针 `time_probe.rs`：`Drop` 时 `always_print || dt > 0.005` 才打印。
pub mod time_probe;

// ---- 我方自造：桥接层 / 工具层 / 装配层（原版没有对应物）----
/// ⚠ **不是原版的东西**：GDExtension / C ABI 外壳、报文装配、对拍工具、ChaCha12 重写。
/// 目录里有 `README.md` 逐条说明来源；索引见 `docs/02-module-map.md` §17.3。
pub mod _scaffold;
