//! 桥接层、工具层、装配层以及与 Android 分母隔离的目录服务端。
//!
//! Android 符号表归属 82 个模块（66 个 scope=graphwar，16 个 scope=other）。
//! 本目录的自建层包括以下几类。
//!
//! * 与 Godot / C / 客户端和原版依赖连接的接口（`gdext.rs`、`capi.rs`、`elf_math.rs` 等）。
//! * 我们为了**验证**而写的工具（`replaydiff.rs` / `diffconv.rs` / `ai_explain.rs`）；
//! * 第三方依赖与对拍适配（`rng.rs` = `rand_chacha`，
//!   `replay_inflate.rs` = `flate2`）；
//! * 自建的目录模拟器 `broker.rs`。
//!
//! 依据 `AGENTS.md` §1.4，Broker 服务端也放在这里。`server_broker_*` 和 `room_server_room_provider`
//! 对应 Windows 具名方法，单独记录原版证据，不计入 Android 模块数。
//!
//! * 原版模块与暂时混装的文件见 `docs/02-module-map.md` 和 `docs/coverage-matrix.tsv`。
//! * `lib.rs`：crate 根。
//!
//! 每个文件"做什么、凭什么"的完整清单见 `README.md`（同目录）。

#[cfg(not(feature = "player-build"))]
pub mod re_meta;
#[cfg(not(feature = "player-build"))]
pub mod ai_explain;
#[cfg(not(feature = "player-build"))]
pub mod api;
pub mod events;
#[cfg(not(feature = "player-build"))]
pub mod history_probe;
#[cfg(not(feature = "player-build"))]
pub mod level_catalog;
#[cfg(not(feature = "player-build"))]
pub(crate) mod live_client_diagnostics;
#[cfg(not(feature = "player-build"))]
pub mod offline_evolution;
#[cfg(not(feature = "player-build"))]
pub mod offline_game_rules;
#[cfg(not(feature = "player-build"))]
pub mod offline_match;
pub mod plane;
#[cfg(not(feature = "player-build"))]
pub mod receive_probe;
#[cfg(not(feature = "player-build"))]
pub mod server;
#[cfg(not(feature = "player-build"))]
pub mod serve_match;
#[cfg(not(feature = "player-build"))]
pub mod server_scope;
#[cfg(not(feature = "player-build"))]
pub mod shot_settle;
#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
pub(crate) mod elf_math;
#[cfg(not(feature = "player-build"))]
pub mod function_probe;
#[cfg(not(feature = "player-build"))]
pub mod obstacle_probe;
pub mod player_config_file;
#[cfg(not(feature = "player-build"))]
pub mod graphwar_button_model;
#[cfg(not(feature = "player-build"))]
pub mod button_scene;
#[cfg(not(feature = "player-build"))]
pub mod graphwar_long_press_animation_model;
#[cfg(not(feature = "player-build"))]
pub mod player_showcase_model;
// ⚠️ **这不是原版的东西**：原版 Windows 构建把 x87 的 `exp`/`log`/`pow` 静态链进 DLL
// （UCRT 与 MinGW 在取整、整数幂、NaN 载荷上不同），这里是 mingw-w64 v12.0.0
// `math/x86/*.def.h` 的 Rust/x87 内联汇编移植，用来让数值本机逐位对上原版。
// 文件头保留完整的 ZPL-2.1 正文 + 修改声明（那是正当的第三方声明，与仓库 `UNLICENSED`
// 不冲突：它只覆盖这个**移植文件**本身，不覆盖任何复原出来的原版模块）。
// 逐位真值见 PR #1 的 `fixtures/windows_math_truth.tsv`。
#[cfg(any(
    not(feature = "player-build"),
    all(target_os = "windows", target_arch = "x86_64")
))]
pub(crate) mod windows_math;

// The numerical ABI is part of the build. Windows x64 uses the DLL's x87
// kernels and MSVCRT thunks. Elsewhere sin/cos/tan/log10 delegate to f64,
// while the three versioned glibc imports are handled separately.
pub(crate) mod function_math {
    #[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
    pub(crate) use super::elf_math::{exp, ln, pow};
    #[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
    #[inline]
    pub(crate) fn sin(value: f64) -> f64 {
        value.sin()
    }
    #[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
    #[inline]
    pub(crate) fn cos(value: f64) -> f64 {
        value.cos()
    }
    #[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
    #[inline]
    pub(crate) fn tan(value: f64) -> f64 {
        value.tan()
    }
    #[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
    #[inline]
    pub(crate) fn log10(value: f64) -> f64 {
        value.log10()
    }
    #[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
    #[inline]
    pub(crate) fn sin_cos_turn(value: f64) -> (f64, f64) {
        value.sin_cos()
    }
    #[cfg(all(target_os = "windows", target_arch = "x86_64"))]
    pub(crate) use super::windows_math::{cos, exp, ln, log10, pow, sin, sin_cos_turn, tan};
}

#[cfg(not(feature = "player-build"))]
pub mod axis_drawer_class;
#[cfg(not(feature = "player-build"))]
pub mod broker;
#[cfg(any(not(feature = "player-build"), target_os = "windows"))]
pub mod room_server_room_provider;
#[cfg(any(not(feature = "player-build"), target_os = "windows"))]
pub mod server_broker_http_handler;
#[cfg(any(not(feature = "player-build"), target_os = "windows"))]
pub mod server_broker_provider_connection;
#[cfg(any(not(feature = "player-build"), target_os = "windows"))]
pub mod server_broker_room_provider_handler;
#[cfg(any(not(feature = "player-build"), target_os = "windows"))]
pub mod server_broker_request_connection;
#[cfg(any(not(feature = "player-build"), target_os = "windows"))]
pub mod server_broker_room_request_handler;
#[cfg(not(feature = "player-build"))]
pub(crate) mod broker_runtime;
#[cfg(not(feature = "player-build"))]
pub mod lan_runtime;
#[cfg(not(feature = "player-build"))]
pub mod capi;
#[cfg(not(feature = "player-build"))]
pub mod diffconv;
// 棋盘持有两个普通 Rust 绘制器。供 GDScript 验收的读写接口集中在这里。
#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
pub mod plane_probes;
// T57：`entity_drawer_class` 的 gdext 节点类已搬回 `src/entity_drawer.rs` —— 原版把 `#[derive(GodotClass)]`
// struct 与方法体写在同一个 `entity_drawer.rs` 里（`panic::Location` 为证）。
// T63：`graphwar_ad_switch_class` 的 gdext 节点类已搬回 `src/graphwar_ad_switch.rs` —— 原版把
// `#[derive(GodotClass)]` struct 与方法体写在同一个 `graphwar_ad_switch.rs` 里
// （`panic::Location`：`_::__init::__inner_init 0x4e9c90` → 本文件 45:1）。
// T57：`graphwar_lan_vbox_class` 的 gdext 节点类已搬回 `src/graphwar_lan_vbox.rs` —— 原版把 `#[derive(GodotClass)]`
// struct 与方法体写在同一个 `graphwar_lan_vbox.rs` 里（`panic::Location` 为证）。
// T57：`graphwar_root_node_class` 的 gdext 节点类已搬回 `src/graphwar_root_node.rs` —— 原版把 `#[derive(GodotClass)]`
// struct 与方法体写在同一个 `graphwar_root_node.rs` 里（`panic::Location` 为证）。

// T57：`graphwar_button_class` 的 gdext 节点类已搬回 `src/graphwar_button.rs` —— 原版把 `#[derive(GodotClass)]`
// struct 与方法体写在同一个 `graphwar_button.rs` 里（`panic::Location` 为证）。
// T57：`graphwar_function_input_class` 的 gdext 节点类已搬回 `src/graphwar_function_input.rs` —— 原版把 `#[derive(GodotClass)]`
// struct 与方法体写在同一个 `graphwar_function_input.rs` 里（`panic::Location` 为证）。
// T63：`graphwar_setup_control_class` 的 gdext 节点类已搬回 `src/graphwar_setup_control.rs` —— 原版把
// `#[derive(GodotClass)]` struct 与方法体写在同一个 `graphwar_setup_control.rs` 里
// （`panic::Location`：`_::__init::__inner_init 0x4bcc60` → 本文件）。

// T57：`effect_drawer_class` 的 gdext 节点类已搬回 `src/effect_drawer.rs` —— 原版把 `#[derive(GodotClass)]`
// struct 与方法体写在同一个 `effect_drawer.rs` 里（`panic::Location` 为证）。
// Batch 3B 已退役：`endgame_class` 已由实时 `GraphwarPlayScreenControl` + `GraphwarRootNode` 接管。
// 手写入口与 gdext 入口都导出 `gdext_rust_init`，一个 .so 里只能有一个：
// 打开 `gdext-bindings` 时用官方 gdext 那份（`gdext_mod.rs`），关掉手写这份。
#[cfg(not(feature = "gdext-bindings"))]
pub mod gdext;
#[cfg(not(feature = "player-build"))]
pub mod gdext_class;
// 官方 gdext 版的绑定层骨架（`docs/18-build.md` §10）。默认不编译，不引入任何依赖。
#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
pub mod gdext_mod;

#[cfg(feature = "gdext-bindings")]
pub(crate) mod bot_workers;
#[cfg(all(target_os = "linux", any(feature = "gdext-bindings", test)))]
pub(crate) mod linux_signals;
// T57：`graphwar_plane_class` 的 gdext 节点类已搬回 `src/graphwar_plane.rs` —— 原版把 `#[derive(GodotClass)]`
// struct 与方法体写在同一个 `graphwar_plane.rs` 里（`panic::Location` 为证）。
// T57：`long_press_animation_class` 的 gdext 节点类已搬回 `src/graphwar_long_press_animation.rs` —— 原版把 `#[derive(GodotClass)]`
// struct 与方法体写在同一个 `graphwar_long_press_animation.rs` 里（`panic::Location` 为证）。
// Wave 4 Slice 3A 已退役：`net_events_class` 已由实时 `LiveGameClient` + `ModuleContainerRemoteHost` 接管。
// 两个**原版 Rust 模块里本来就有**的时间常量的取值口（T42）：连接超时
// `graphwar_client_connection_handler::CONNECT_TIMEOUT_SECS = 30`（arm64 `0x48dccc mov w1,#0x1e`）
// 与 LAN 房间 TTL `graphwar_lan_broadcaster_v6::ENTRY_TTL_SECS = 10`（arm64 `0x3de6e4 cmp x0,#0xa`）。
// `client/src/net/*.gd` 以前自己编了 3 s / 12 s，现在一律经这里问 Rust 要。
// 只在 `gdext-bindings` 下编译。
#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
pub mod net_constants_class;
// 表达式求值器的出口（T58 / `docs/06-verification.md` (6-90) C 档第 4 段）：`client/src/core/expr.gd`（229 行）
// 原本是**完整的第二实现**（词法 + 隐式乘法 + 优先级 + shunting-yard + 栈式求值 + 8 个数学
// 函数）。真值在 `math_function`（解析 `0x4ed670` / 求值 `0x4eb9d0`，逐位）⇒ `.gd` 改薄壳。
// 只在 `gdext-bindings` 下编译。
#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
pub mod math_expr_class;
// 帧层规则的出口（T58 / §90 C 档第 8 段）：`client/src/net/frame.gd` 的 `u16` 大端前缀、
// 写侧 `0xffff`、**读侧 `0x1000`**（`.gd` 改前缺这条）、`Ok(None)` vs `Err` 三档语义。
// 真值在 `graphwar_stream_buffer`（`read_event 0x45c51c` / `write_event 0x45c818`，逐位）。
// 只在 `gdext-bindings` 下编译。
#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
pub mod stream_buffer_class;
// 函数输入 / 键盘的**规则出口**（T42 ③）：把 `client/src/play/function_input.gd` 的编辑规则
// （8 个 `match` 分支）与 `keyboard_input.gd` 的"按键 → 字符"规则收进 Rust ——
// 落点是 `graphwar_function_input::Buffer`（`0x4f3210`/`0x4f3910`/`0x4f44c0`）与
// `classify_key`（`gui_input` 折叠跳转表 `0x1c3d5c`，198 项里 28 项）。`.gd` 只留视图。
// 只在 `gdext-bindings` 下编译。
#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
pub mod function_input_rules_class;
// Batch 3B 已退役：`audio_control_class` 已由实时 `GraphwarAudioControl` + `GraphwarRootNode` 接管。
// Wave 4 Slice 3A 已退役：`color_manager_class` 已由实时 `GraphwarGameServer` + `LiveGameClient` 接管。
// T67 留下的战役数据诊断出口。预览表由 GraphwarLevelManager::new
// （Linux 0x4ad380）构造，开局分派另见 0x499740。
#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
pub mod campaign_control_class;
// Batch 3C 已退役：`lan_v6_class` 已由实时 `GraphwarBackend` + `GraphwarLanVBox` + `GraphwarLobbyControl` 接管。
// 连接状态机的出口（T67 / `docs/06-verification.md` (6-90) C 档第 5 段）：`client/src/net/link.gd` 改前自己
// 维护 `idle/connecting/connected/closed/failed` 五态字符串，而真值在
// `graphwar_client_connection_handler`（`ConnectionState` 4 个写入点、`tick` 闩锁
// `0x48b488`、超时 `0x48dccc mov w1,#0x1e`）。`.gd` 只留 `StreamPeerTCP` 与信号。
// 只在 `gdext-bindings` 下编译。
#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
pub mod client_link_class;
// 屏表 / 切屏决策 / 命令键的出口（T67 / `docs/06-verification.md` (6-90) C 档第 3 段）：`client/src/app/app.gd`
// 改前的 `BASE_SCREENS`、`show_screen()` 可见性循环、命令键识别都是第二份实现；真值在
// `graphwar_root_node`（`SCREEN_TABLE` 15 项带 `.rodata` 地址、`apply_show_screen`=`0x3af850`、
// `enum Command` 12 条=`0x3b0830`）。`.gd` 只留"把 plan 落到节点上"与动作分派。
// 只在 `gdext-bindings` 下编译。
#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
pub mod root_node_class;
#[cfg(feature = "gdext-bindings")]
// 播放屏的**流程权威**（`dispatch/54`，`docs/16-client.md` §52）：把原来写在
// `client/src/game/level_rules.gd`（219 行）与 `turn_driver.gd`（121 行）里的流程搬进 Rust。
// `GwLevelRules` = 胜负判定（`0x473520`/`0x4759f0`/`0x478133`–`0x478236`）；
// `GwTurnDriver` = 射手轮转（`0x463da0`）+ 同时回合收集（`RoundCollection`）。只在
// `gdext-bindings` 下编译。
#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
pub mod play_flow_class;
// Wave 4 Slice 3A 已退役：`flow_clock_class` 已由实时 `GraphwarGameClient` + `GraphwarTickHandler` 接管。
#[cfg(not(feature = "player-build"))]
pub(crate) mod plane_events;
pub mod protocol;
/// 远端事件的离线管理器探针。
#[cfg(not(feature = "player-build"))]
pub mod remote;
// 模块容器装载器 + 3 个 manager 的真装配（`docs/16-client.md` §38）：按 `TypeId` 把
// `GameStateManager` / `TurnManager` / `PlayerManager` 装进 `GraphwarModuleContainer`。
#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
pub mod root_wiring;
#[cfg(not(feature = "player-build"))]
pub(crate) mod tick_probe;
// Offline delta-driven playback used by analysis and regression tests.
// The live root uses GraphwarBackend, GraphwarReplayPlayer and the client clock.
#[cfg(not(feature = "player-build"))]
pub mod replay_driver;
// 旧 `GwReplayDriver` 的 GDExtension 测试入口。只在
// `gdext-bindings` 下编译。
#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
pub mod replay_driver_class;
#[cfg(not(feature = "player-build"))]
pub mod recording;
pub mod replay;
pub mod replay_inflate;
pub mod replay_store;
// 回放**列表行**的元数据（关卡名 / 四个模式 / 文件名时间戳），纯逻辑，
// `cargo test` 直接测。Wave 4 Slice 3A 已退役 `replay_meta_class`（实时 `GraphwarReplayScreenControl` 已接管）。
#[cfg(not(feature = "player-build"))]
pub mod replay_meta;
#[cfg(not(feature = "player-build"))]
pub mod replaydiff;
#[cfg(feature = "player-build")]
pub mod replaydiff {
    /// Minimal IEEE CRC-32 helper retained for `gw2-re --features player-build` replay truth checks
    /// while isolating the full offline replaydiff engine from `player-build`.
    pub mod gz {
        fn crc32_table() -> &'static [u32; 256] {
            static TABLE: std::sync::OnceLock<[u32; 256]> = std::sync::OnceLock::new();
            TABLE.get_or_init(|| {
                let mut t = [0u32; 256];
                for (i, slot) in t.iter_mut().enumerate() {
                    let mut c = i as u32;
                    for _ in 0..8 {
                        c = if c & 1 != 0 {
                            0xEDB8_8320 ^ (c >> 1)
                        } else {
                            c >> 1
                        };
                    }
                    *slot = c;
                }
                t
            })
        }

        pub fn crc32(data: &[u8]) -> u32 {
            let t = crc32_table();
            let mut c = 0xFFFF_FFFFu32;
            for &b in data {
                c = t[((c ^ b as u32) & 0xFF) as usize] ^ (c >> 8);
            }
            c ^ 0xFFFF_FFFF
        }
    }
}
#[cfg(any(not(feature = "player-build"), target_os = "windows"))]
pub mod id_probe;
#[cfg(not(feature = "player-build"))]
pub mod offline_events;
#[cfg(not(feature = "player-build"))]
pub mod offline_handshake;

pub mod rng;
#[cfg(not(feature = "player-build"))]
pub mod server_clock;
#[cfg(not(feature = "player-build"))]
pub mod sampler;
pub mod token;

#[cfg(not(feature = "player-build"))]
pub mod turn_probe;
pub mod turnstate;

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
pub(crate) mod lan_vbox_probe;
