# 开发者交接与工作备忘

本文档面向新接手或恢复上下文的协作者，集中记录四件事：**当前优先级、关键复算命令、已验证关闭的无效方向、以及开发与合并中的常见陷阱**。具体状态数据见 [00-status.md](00-status.md)，未决冲突见 [CONFLICTS.md](CONFLICTS.md)。

## 1. 目标与工作优先级

本项目的终点是**源码级复原**（文件、模块、函数边界与数据结构与原版 `libgraphwarrust.so` 对齐）。行为一致和画面像素一致是强有力的验证手段，而非最终目标。

当前任务优先级（Wave 2 收尾后重写；行数均为本轮 `wc -l` 实测，指标均为本轮本机复算）：

1. **P1 — 客户端控制器源码全端切换（Wave 1–4 全部收官，C-15 已关闭）**
   - **总原则**：以原版同名 Rust 模块承载全部界面控制器，视图层使用回收的原版 `.tscn` / `views/*.gd`；自建 Godot 适配留在 `_scaffold/`。客户端全端切换不等于全库 13,503 个函数复原完成，函数级进度仍以 `fixtures/function_coverage.tsv` 为准。
   - **1.1 已落地里程碑（Wave 1–4 全量收官 + P2/P3 核心，当前 `master`）**：
     - **首个整屏切换：PlayerScreen**。仿制 `client/src/screens/player_screen.gd`（354 行）与 `client/src/play/player_showcase.gd`（46 行）共 **400 行已删除**，`client/src/app/store.gd` 退役 `[profile]`；由 `GraphwarRootNode` 持有的共享 `Rc<RefCell<GraphwarPlayerConfig>>`（`+0x16a8`）、`LivePlayerScreenControl`（`+0x16e0`）与活体 `PlayerShowcase` 接管。Xvfb 1920×1160 对原版 2.0.60 在空 `HOME` / 预置 `player.config` / 真实 X11 点击三种状态下 `tol>32: 0 px`，点击后两侧 `user://player.config` 69/69 字节一致（[16-client.md](16-client.md) §22.10 / §26.4）。
     - **Wave 3 Batch 3A 整屏切换（MainMenu / Campaign / JoinLevelPopUp / 6 个小弹窗）**：删除 10 个仿制 GDScript 文件共 **599 行**（`client/src/screens/{campaign.gd 85, join_level_pop_up.gd 188, main_menu.gd 79, add_bot_pop_up.gd 40, confirm_exit_pop_up.gd 32, connect_popups.gd 68, connecting_pop_up.gd 4, disconnected_pop_up.gd 4, join_ip_pop_up.gd 4}` 与 `client/src/app/campaign.gd` 95），从 `store.gd` 退役 `[campaign]`/`campaign.save` 且从 `app.gd` 退役命令开关；由活体 `GraphwarCampaignControl`（`CanvasItem::set_visible`）、`ButtonManager`（DFS 前序 + 原生 `+0x40` 闭包推入 `mpsc`，`0x3aae60`/`0x3b70b0` 升至 F1）与 `GraphwarRootNode` 39+2 命令总线接管（含 `JoinLevelPopUp` `level_10` 弹窗 `Some(4)` 特异点与可重入安全 `AppBridgeAction`）。Xvfb 1920×1160 实测 `MainMenu` / `Campaign`（空档与 `level_9`）/ `JoinLevelPopUp`（`level_0` 与 `level_10`）全屏 `tol>32: 0 px`，小弹窗面板内 `tol>32: 0 px`，`user://campaign.save` 逐字节一致（[16-client.md](16-client.md) §15.10）。
     - **Wave 3 Batch 3B 整屏切换（EndGamePopUp / PlayScreen 控件段 / AudioControl）**：删除仿制 `client/src/screens/endgame_pop_up.gd`（237 行）与 `client/src/audio/gw_audio.gd`（385 行）共 **622 行**（连同 `app.gd`/`play_screen.gd` 胶水净减 **784 行** GDScript）以及 `src/_scaffold/{endgame_class.rs 260, audio_control_class.rs 219}` 共 **479 行** `_scaffold` Rust；在 `GraphwarRootNode` 上挂载活体 `GodotPlayScreenHost`（`TimerLabel` 5 空格、2 态 `ViewFunctionsLabel`、`PlayPauseButton`、`YButton`、§86 5 节点回放版式）、`GodotEndGamePopUpHost`（含 #34 修复：`EndGameTieAdapter` 限定在 `VictoryPlayerContainer1` 下查找 `SkinIcon`）与 `GodotAudioControl`（5 静态音量槽 + `humm` 合成器 + `user_muted | hidden_muted` 总线静音）。Xvfb 1920×1160 实测 `EndGamePopUp` 950×690 面板 **`0 px (max|Δ|=0)`** 逐位一致，`replay_play` / `replay_end` 保持精确 `856 px (0.0384%)` 基线（顶/底/回放栏 `0 px` 差，[16-client.md](16-client.md) §9 / §27 / §76 / §86）。
     - **Wave 3 Batch 3C 整屏切换（LanLobby / ReplayLobby / GameSetup / ChatPopUp + LAN UDP / Broker TCP）**：删除 **13 个文件共 1,852 行**——6 个仿制 GDScript 共 **1,360 行**（`lan_lobby.gd 358`、`replay_lobby.gd 205`、`game_setup.gd 392`、`chat_pop_up.gd 75`、`net/discovery.gd 165`、`net/broker.gd 165` 及 4 份 `.uid`）、死胶水 `client/src/app/replay_index.gd`（50 行 + `.uid`）及 `src/_scaffold/lan_v6_class.rs`（437 行；`src/_scaffold/replay_meta_class.rs` 因 Wave 4 `replay_file.gd:194` 仍调 `timestamp_from_name` 暂留）；迁入纯文本 `recovered-src/{game_room_entry,team1_entry,team2_entry}.tscn` 与 `SoldierIconMarginContainer.gd`；挂载活体 `LiveLobbyControl` + `GraphwarLanVBox`（`"  {n}  "`、`JoinButton` `+0x40` 闭包、`GraphwarBackend` 活体 UDP `42968` + Broker TCP `Setup` 门控）、`LiveReplayScreenControl`（主线程每帧 1 条加载器）、`LiveSetupControl`（`team1_entry`/`team2_entry`、4 条目按钮 `+0x40` 闭包、3 信号、7 设置按钮、3 态聊天图标 + 逆序 `ChatBox`、`user://local_ip.config` 金丝雀、`RankRequest(66)->RankInfo(67)->res://ranks/rank_<n>.svg` / `res://hats//no_hat.svg`），并将 `GwThemeFactory.build()` 从 `Main` 移回 toast/debug 标签对齐 `recovered-src/main.tscn`。Xvfb 1920×1160 对原版 2.0.60 实测：`lan_lobby_local` **`0 px (0.000%)`**、`menu`/`replay_lobby` **`0 px (0.000%)`**、`game_setup`/`add_bot` **`718 px (0.032%)`**（剔除 5 位随机端口数字区 `160,1130,218,1151` 后 **`0 px (0.000%)`**）、`chat_popup` **`1,675 px (0.075%)`**（`L2=0`，ChatPopUp 浮层与顶栏图标 `0 px`，仅背景 PlayScreen 动画相位差）、`replay_play`/`replay_end` `856 px (0.038%)` / `1,126 px (0.051%)`（`L2=0`；[16-client.md](16-client.md) §15.10 / §16.2 / §65）。至此 **全部 14 个非对局界面/弹窗与 LAN/Broker 发现均已切至原版活体 Rust 控制器**，`client/src/screens/` 仅剩 Wave 4 `play_screen.gd` + 基类 `screen.gd`。
     - **Wave 4 Slice 2 活体绘制器与输入框切换（`GraphwarPlane` + 5 绘制器 + `GraphwarFunctionInput`）**：挂载活体原版 Rust `GraphwarPlane`（精确子节点序 `["AxisDrawer", "EntityDrawer", "EffectDrawer"]`、`clip_contents=true`、相对 `z_index` `z-1/z/z+1/z+2/z+3`、`FULL_CANVAS_RECT`、`libm::ceil` 局部脏区更新、5 枚彗星头圆 `0.13..0.09`、统一 56 B `EffectGroup`/48 B `Particle` `EffectDrawer`、`GwTargetSet` 接管 `GraphwarTargetManager`）与活体 `GraphwarFunctionInput`（43 项折字表、死键 `^`、`OffsetLabel`/`FxTextureButton` 同步、C-07 零上下键历史）；退役删除 **5 个文件共 644 行**（`client/src/play/function_input.gd 264` + `.uid`、`client/src/play/keyboard_input.gd 80`、`client/src/game/effect_layer.gd 151`、`client/src/game/target_set.gd 149`），`client/src/screens/play_screen.gd` 从 3,772 行降至 **3,407 行（−365 行，总计 −1,009 行 GDScript，零命令式画布绘制残留）**。
     - **Wave 4 Slice 3A 60 Hz 活体 Rust 运行时与对局/联机/回放整段切换（`8001b5e` + `98a9982`）**：解除 [16-client.md](16-client.md) §58 门禁，在 `GraphwarRootNode` 上正式启用 60 Hz `GraphwarBackend::process`（`LiveGameClient` + 内嵌双栈 `[::]:0` `GraphwarGameServer` 含 `0.0.0.0:0` 回退与 `local_connect_addr()` + 活体 TCP `GraphwarClientConnectionHandler` + `GraphwarReplayPlayer`），端到端跑通全部四模式（战役 / 双栈 LAN 主机 / 联机加入 / 回放）；`FunctionDrawer` 彗星头迁至 `z+1`、Bot 未钳位 `difficulty_params(level)` 与 25.0 s 墙钟、`GraphwarFunctionInput` 对齐原版 `process()`；删除 **8 份仿制 GDScript + 2 `.uid`（−5,359 行）** 与 **4 份无用 `_scaffold/*_class.rs`（−1,421 行）**，`client/src/{screens,play,game,net}/` 全部清零；`GraphwarGameClient::process` 与 `GraphwarTurnManager::get_end_of_turn_tick` 升至 F1（`F1 = 366/527`）。
     - **Wave 4 Slice 3B 最终主场景与外壳切换（`ed523f9`，关闭 C-15）**：`client/scenes/main.tscn` 替换为与 `recovered-src/main.tscn` **逐字节一致**的原版入口场景（配套 15 份 `*.tscn.remap` 含 `GameSetup.tscn.remap` 与 6 份平台 holder 链接），从 `client/project.godot` 移除 `[autoload] App`，删除最后 **14 份仿制 GDScript（2,698 行）+ 12 `.uid`**（`main.gd`、`app/*`、`core/*`、`ui/*`），`client/src/` 现仅含回收的原版视图脚本 `views/*.gd`（44/44 逐字节一致，**非视图 `.gd` = 0**）；`client/tools/selftest_runner.gd` 直接加载纯原版 `main.tscn` 跑通全 34 组自检（`tests/wave4_slice3b_truth.rs` 验收）。Xvfb 1920×1160 对原版 Linux 2.0.60（`opengl3`）实测：**9/9 静态与核心屏 `0 px (0.0000%, max|Δ|=0, PASS)`**（`menu`/`campaign`/`level_popup`/`player_skins`/`player_faces`/`player_hats`/`lan_lobby_local`/`replay_lobby`/`endgame_popup`），`replay_play` `856 px (0.0384%)`，`replay_end` `1,126 px (0.0506%)`，`match_ready` `1,343 px (0.0603%)`，`match_play` `1,611 px (0.0723%, 低于原版噪声 10×)`，`game_setup`/`add_bot` `986 px (0.0443%, 仅左下角随机端口)`，全部 `L2=0`（[16-client.md](16-client.md) §58）。
     - **冲突关闭**：C-01（三平台 `SampleInterleaved` + 原样 `out.stop` + `A/D/H/E/F` 精确延迟提交，`647 / 647 / 647`）、C-02（全平台 `H = wrapping_u32(T + 60 + ⌊Istop/30⌋)` + 342/342 冻结回放）、C-03（四构建 8/8 `score_function` Normal `V = source_len + 2` / DiffEq `source_len`）、C-04（三平台 21/21 `RcInner + 0x135 == gsm + 0x11d` 5 关写点）、C-05（三平台 56 B `EffectGroup` + 48 B `Particle`，603/603 步进逐位）、C-07（四构建 tag 33/35 发射/订阅与消费链闭环）、C-09（`+0x1705 = Option<GraphwarGameState>`）、C-11（三平台 `calculate_shot_results` 稳定排序仅按 `u32` `step_index` 无次键）、**C-15（纯原版 `main.tscn` + `client/src/` 0 份仿制 GDScript 全端收官）**、C-16（`0x9ba978 -> 0x8ab200` = `CanvasItem::set_visible`）、C-17（`0x418820` 仅 `set_visible`；`0x4183b0` 唯一调用方 `0x3afdde`）、C-18（`GraphwarAdSwitch` 基类 `Control`）、C-19（PlayerScreen 整屏切换）；另 `0x4c5b50` 换队闭包父绑定已解决。
     - **原版机器码对拍**：`player_config_oracle.py` 110 + `campaign_control_oracle.py` 91 + `remote_dispatch_oracle.py` 133 + `client_remote_dispatch_oracle.py` 177 = **511** 条场景，另 `entry_change_team_oracle.py` 18 条；`remote_dispatch_audit.py` 154 条前缀探针 + 2 条负对照。
     - **Rust 控制器核（全端收官）**：纯原版 `client/scenes/main.tscn` 直接以 `GraphwarRootNode` 为根节点启动，挂载全 15 屏/弹窗、`ButtonManager`、5 绘制器、`GraphwarFunctionInput` 与 60 Hz `GraphwarBackend::process` 四模式运行时，`client/src/` 零仿制 GDScript（0 行）。
     - **活体远端分发**：`ModuleContainerRemoteHost` 把 `handle_server_remote_event`（`0x3e2830`，74/74）接入 19 个真实管理器与载荷化 `GraphwarEventQueue`，`tests/remote_manager_wiring.rs` 端到端覆盖 41 个显式下行 tag 与 33 个默认 tag；`0x4780c0` `GraphwarGameStateManager::set_state` 升至 F1，`report_fired_function` 对齐 `Vec::retain`。服务端上行 `handle_client_remote_event`（`0x3dee00`，74/74 + 177 条 Unicorn 对拍）亦已通过 `ModuleContainerClientRemoteHost` + 全载荷 `QueuedEvent`（tag 5/6/10/71）与实装 GSM 生命周期（`request_new_player` `0x4739c0`、`add_soldier_to_player` `0x474a10`、`request_update_function` `0x475f50`、`start_game` `0x46f690`、`fire_functions_on_container`、`execute_results_on_container`）完成 C2S→GSM→S2C 25 请求全链路端到端打通（`tests/gsm_c2s_e2e_truth.rs`，GSM 32/33 F1）。
     - **函数历史与场景查找**。真实订阅者按 `FunctionInfo` 的 `corrected_function` 记录并逆序显示。原版函数管理器、暂存队列、历史回调、39 个弱调用实例、29 个节点查找实例、按钮与动画的证据和复算命令见 [06-verification.md](06-verification.md) §10。`cargo test --offline` 和 `cargo test --offline --features gdext-bindings` 通过。重复编译源文件的集成测试改为引用实际库，测试数量变化不能代表复原进度。
     - **开局与回合**。第 13、15 槽在实机路径中恢复共享队列与弱订阅。两种回合的无可用士兵分支不同，开局依赖两种随机来源。原版真值和仍由外层分派的第 5 槽见 [06-verification.md](06-verification.md) §13 和 [161-manager-gaps.md](161-manager-gaps.md)。
     - **公式解析与求值**。`MathFunction::new` 已接回原版词元和转换器边界，`evaluate_recursive` 的游标、补零与错误分支见 [03-function-language.md](03-function-language.md) §3、§7。

     - **电脑玩家**。客户端按玩家派发任务和接收结果，按士兵取出种群。两种搜索的源码、受控时钟与熵、多轮评分和返回值见 [06-verification.md](06-verification.md) §16、§17。首次返回只保存胜者。最低档按钮发送的是 3 代，传入 0 代会触发空种群边界。

     - **台账**。`F1 = 422/527 (80.1%)`，B `422/426 (99.1%)`，`M1_strict = 417/527 (79.1%)`，R6 `312/527 (59.2%)`。`F2 = 5, F3 = 100, F4 = 0`。分母外 `real-missing = 0/132`。分母与审计范围见 [00-status.md](00-status.md)。
   - **1.2 Wave 1–4 全部批次均已完成落地**：`client/scenes/main.tscn`（及共 20 份 `.tscn` / 44 份 `views/*.gd`）均为原版字节，全部 15 个界面/弹窗、5 绘制器、输入框与四模式 60 Hz 运行时由活体 Rust 控制器驱动，`client/src/` **0 份仿制 GDScript**（C-15 已关闭）。
     - **实体编号**。在线取号统一走 `GraphwarIdMaker`。校验指定的原版计数起点可设置 `ManagerBytes::id_cursor`。靶子创建、原版十处内联取号与预加载边界见 [06-verification.md](06-verification.md) §22。

     - **实际客户端**。`GraphwarGameClient::new` 和 `tick` 已从 F2 移入 F1，`process` 已回到同名类型。原版 22 槽和 69 条订阅的机器码结果在 `fixtures/game_client_truth.jsonl`。按 [管理器台账](161-manager-gaps.md) 补余下 11 条，避免同一事件被旧的外层分派和模块回调重复处理。

   - **1.3 后续工作焦点**：P1 客户端切换与活体服务端 `EntityRemoved` GSM 接线均已收官；下一步聚焦下述 **P2（剩余 F2 的源码边界、管理器的真实调用链）**、**P3（需 Windows 宿主机/真机的少量开放冲突）** 与 **P4（179 条无真名函数与攻略手册剩余 `[推断]`/`[未知]` 证据补全）**。
   - **1.4 质量准入纪律**：F1 地址审计已清账（`fake=0`、`move=0`、类型不一致 0）；不据此消除真实源码缺口。函数边界与片段模型以 `fixtures/function_coverage.tsv` 的逐行判词为准。
2. **P2 — 补齐剩余函数边界与接线**：最大两条缺边界函数 `handle_client_remote_event`（Linux `0x3dee00`，80 锚，74/74 C2S + `tools/client_remote_dispatch_oracle.py` 177 条 Unicorn 机器码对拍，含 `is_leader` `0x3e5910`）与 `game_server_thread`（`0x4500c0`，54 锚），以及 GSM 全套容器生命周期（GSM 达 32/33 F1，且活体服务端 `fanout_server_entity_removed`/`drain_events` 已接入 `handle_entity_removed_event` 并在 `tests/wave4_slice3a_truth.rs` 完成顺序/同时双模式断线死亡特效与自动开火实局验证）、`QueuedEvent` tag 5/6/10 载荷、`GraphwarBackend::process`（`0x515dc0`）、`GraphwarGameClient::process`（`0x518400`）、`GraphwarTurnManager::get_end_of_turn_tick`（`0x462ec0`）、`GraphwarClientConnectionHandler::new`（`0x4599f0`）与 `ButtonManager::new`（`0x3aae60`/`0x3b70b0`）**均已落码升至 F1**。`0x3f11e0` 的 42 张全图、关卡两重重试与容器弱查找已复核，见 [06-verification.md](06-verification.md) §11。`0x4be3e0` 局部刷新与 `0x4be6e0` 视角已按 §12 核对。依据 `fixtures/function_coverage.tsv` 的全量 `na` 列，换回合 `0x463da0` 及生命与队伍的弱订阅已核对，见 [06-verification.md](06-verification.md) §13、§18。函数键管理器 `0x3f0270` 与回调 `0x3f06b0` 已接入真实场景，见 §19。F2 中仍有 `GraphwarGameClient` 的 `0x517690` 和 `0x518240`，以及待核定具体归属的设置页与特效入口。旧台账的七个节点排除见 C-20。tag 35/37/36 载荷发布、GSM tag 44/56、tick 收尾及连接/聊天生命周期后续动作均已接入活体服务端，勿按旧清单重复实现（见 [161-manager-gaps.md](161-manager-gaps.md) §3–4）。管理器槽位接线状态以 [161-manager-gaps.md](161-manager-gaps.md) 为准。两侧远端入口矩阵见 `fixtures/remote_dispatch_entries.tsv`（复跑 `.reference/venv/bin/python tools/remote_dispatch_audit.py --check`）。
3. **P3 — 解决跨平台与机制冲突**：按 [CONFLICTS.md](CONFLICTS.md) 收口剩余开放冲突（当前主缺口为 **C-12 Windows 宿主机超越函数复跑**，以及需真机/长期取证的 C-06/C-08/C-10/C-13；**C-01/C-02/C-03/C-04/C-05/C-07/C-09/C-11/C-15/C-16/C-17/C-18/C-19 均已关闭**）。
4. **P4 — 符号命名与手册证据补全**：179 个无真名可归属函数与 `docs/guide/` 剩余的推断/未知条目（需补真机样本或运行时观测，单纯重读反汇编收益极低）。

## 2. 环境与常用复算命令

本机外部依赖统一位于 `$PWD/.reference/`（已 gitignore），包含 `cargo-home`、`venv`、`godot`、`game`、`replays/gw2-replays-snapshot`、`steam`（含未 strip 的 Android 2.0.60 `.so`）、`windows`（Windows 2.0.60 `.dll`）与 `upstream`。

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
export HOME=$PWD/.agent-work/fakehome

# 1. 单元测试与扩展测试（回归保护，非复原进度）
cargo test --offline
cargo test --offline --features gdext-bindings

# 2. 函数级与模块级覆盖率台账
python3 tools/function_coverage.py --stats
python3 tools/function_coverage.py --check
python3 tools/impl_audit.py --check
COVERAGE_MATRIX_UPSTREAM=$PWD/.reference/upstream \
COVERAGE_MATRIX_PYTHON=$PWD/.reference/venv/bin/python \
python3 tools/coverage_matrix.py --check
.reference/venv/bin/python tools/global_triage.py --denom-outside --check-ledger

# 3. 文档结构与引用检查
python3 tools/check_doc_refs.py
python3 tools/docsec.py check docs/06-verification.md
python3 tools/docsec.py check docs/16-client.md
python3 fixtures/guide_debt_recount.py --check

# 4. 三轴回放行为护栏（必须在冻结语料上运行，三条轴分开汇报）
R=.reference/replays/gw2-replays-snapshot/replays
cargo run --release --offline -q --example replay_attrib -- --dir $R --drive fire  --policy default --json .agent-work/f.jsonl
cargo run --release --offline -q --example replay_attrib -- --dir $R --drive batch --policy default --json .agent-work/b.jsonl
cargo run --release --offline -q --example batch_conv    -- --dir $R --policy strict --drive batch --json .agent-work/c.jsonl
python3 tools/bit_exact_attrib.py --json .agent-work/f.jsonl --axis fire --check-baseline

# 5. 客户端视觉帧对拍（回放流必须带 --seed-replays）
cargo build --offline --features gdext-bindings && cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/
Xvfb :99 -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &
for S in original ours; do
  python3 tools/frame_capture.py --side $S --flow replay --seed-replays \
    --stop-plan fixtures/frame_capture_freeze_plan.txt --out .agent-work/cap_$S --display-num 81
done
python3 tools/frame_diff.py --orig .agent-work/cap_original --mine .agent-work/cap_ours --screens replay_play,replay_end
```

## 3. 已验证关闭的方向（避免重复试错）

下列假设均已通过实验证伪或已有定论，后续无需再投入时间：

| 假设 / 方向 | 结论 | 关键证据 |
|---|---|---|
| “回放对不上是因为旧版本录制” | 否 | 当前版本新录的 bot-vs-bot 局出现完全相同的 1 ulp 偏差；unicorn 直调原版 `.so` 的输出与我方一致。 |
| “调整采样步长/精度/起点可突破 647/1080” | 否 | 扫描 29 组假设配置，最高仍为 647，无一修复；真因是 211 批回放文件自身字段互斥 + 210 批机制缺口。 |
| “修正常数打印-回代链路引入 1 ulp” | 否 | `corrected_function == function` 在 184/184 DiffEq 批中一致；常数 token 与真机印字 21/21 零 ulp 差。 |
| “1 ulp 出在 AI 开火路径” | 未复现（停查） | 实测 LAN+AI 对局中传入 `0x3c5f70` 的 `&Point` 等于 `start_x`（3/3，0 ulp）；打印级判据无判别力。 |
| “重叠/串发导致整批命中崩溃” | 否 | 89 发交叉命中 0/178；真因是同批更早爆炸的洞已写入掩膜且 `end_x` 早一个采样点。 |
| “为结构指纹补充间接调用图/调权可破 80%” | 否（边际为 0） | 间接调用边将单特征判别力提至 +0.696，但叠加后留出半未涨（78.2→77.0）；3,000 组网格搜索仅比 24 组多 3 例。瓶颈是缺少锚点而非特征权重。 |
| “用调用图角色推断或全局序列对齐定名” | 否 | 角色推断正对照 40.5% 低于基线 44.3%；全局序列对齐仅 4/344 (1.16%)。顺序轴仅在近孪生族内有效（84%），可与结构指纹互补。 |
| “换证据类型（crash 栈 / 关卡表 / 截图）突破命名瓶颈” | 否 | crash 栈构建无符号；关卡表覆盖率极度偏斜仅能作锚；仓库无通用标注帧。 |
| “视觉三屏差异来自引擎版本或部署形态” | 否 | 2×2 因子对照中仅换引擎或部署形态均为 0 px 差异，差异完全来自我方 UI 实现。 |
| “原版弹道用 `draw_*` 绘图原语绘制” | 否 | 弹道通过 `Line2D::add_point`（GOT `0x9bbf98`，唯一引用 `0x498f6e`）逐点追加，线宽 `f32 = 0.125`。 |
| “回放播放时钟是浮点累加器” | 否 | 时基为 `GraphwarTickHandler`，每 tick 精确加 `16,666,666 ns`，暂停状态以 `nanos == 1e9` 表示。 |
| “掩膜每帧重建 / 持有者未知” | 否 | 由 `GraphwarObstacleManager` 偏移 `+0x18` 的 `Arc<Mutex<...>>` 持有（长度 `600,000`），仅开局建一次，随后按事件增量更新。 |
| “存在独立的远程服务端段位算法” | 否（实际即本地战役进度） | `rank_manager` 仅作存储转发，但 `GraphwarLocalPlayerManager::handle_player_info`（`0x51a408..0x51a451`）直接调 `0x418170`（`GraphwarCampaignControl::get_current_level()` 读 `user://campaign.save`）发出 `RankRequest`(66) = `Some(level.unwrap_or(0))`，服务端 `0x3dee00` 仅校验归属后广播 `RankInfo`(67)，`GraphwarSetupControl::update_rank`（`0x4c2140`）显示 `res://ranks/rank_<n>.svg`。 |

## 4. 两把验证尺子

区分以下两种验证口径，避免将离线回放天花板误解为源码复原上限：

1. **单元级机器码对拍**（我方提供输入，直接用 unicorn 运行原版机器码比对输出）：没有理论天花板。目前求值器 372/372、采样器 224 条夹具（Normal/ODE 各 112 条）均已实现逐位相等。
2. **离线回放端到端复现**（从历史回放文件反推输入）：受限于回放文件自身的 3 位小数修正常数、`end_x` 与 `pos_x` 双读点互斥以及随机/时钟因素，离线口径硬上界为 `869/1080 (80.5%)`。改用真机运行时抓取全精度输入可大幅抬高该上限，代价是每次仅覆盖单次运行。

> **红线**：运行时抓到的真机数据只能作为双方的**共同输入**来比对输出，严禁把抓到的原版输出直接塞回计算过程充当断言。

## 5. 开发与合并常见陷阱

1. **地址空间**：仓库文档与工具输出一律使用 **ELF vaddr（= RVA）**，frida 下断为 `base + RVA`；只有 Ghidra/REA 反编译文本中的 `FUN_` / `_DAT_` 地址需加 `0x100000`。
2. **函数指针与 GOT 槽**：gdext 引擎调用与大量回调走 GOT 槽间接调用（`call *0x…(%rip)`），仅扫 `call rel32` 会严重漏报。凡给出“零调用/无写入者”的负结论，必须先用已知阳性槽（如 `0x9bac98`）验证扫描器有效。
3. **静默不生效的三处陷阱**：
   - 增删 `.gd` / `.gdextension` 后未执行 `godot --headless --path client --import`；
   - `cargo build` 后未将新的 `libgw2_rebuild.so` 复制覆盖到 `client/`；
   - 仓库根残留旧的 `target/debug/examples/serve_match`。
4. **worktree 隔离**：每棵 worktree 必须使用独立的 `CARGO_TARGET_DIR`，共用会导致增量编译静默跳过或测试计数漂移。
5. **四份派生台账随 `src/` 同步更新**：修改 `src/` 后必须在同分支重跑 `coverage_matrix.py`、`function_coverage.py` 与 `global_triage.py --denom-outside` 与 `impl_audit.py`，勿手动编辑派生文件。
6. **避免注释写裸地址导致假抬**：`function_coverage.py` 会抓取源码注释里的裸地址作为 `pin=addr` 锚点，记录证据时应写清函数名与夹具行号，并在改完后检查生成物 diff。
7. **冻结语料只读**：`.reference/replays/gw2-replays-snapshot/replays`（401 份回放 + `MANIFEST.tsv` + `SHA256SUMS`）严禁混入新样本；新录制样本统一另放临时目录。
8. **临时产物与 `/tmp`**：`.agent-work/` 为可丢弃临时工作区，文档中不得引用其中的路径作为长期证据；跨命令文件不要放在逐命令隔离的 `/tmp`。
9. **提交前校验**：修改 `src/` 后需同步重跑四份派生台账与文档引用校验，确保无悬空引用与未同步台账（详见 `AGENTS.md` §5）。
