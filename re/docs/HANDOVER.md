# 开发者交接与工作备忘

本文档面向新接手或恢复上下文的协作者，集中记录四件事：**当前优先级、关键复算命令、已验证关闭的无效方向、以及开发与合并中的常见陷阱**。具体状态数据见 [00-status.md](00-status.md)，未决冲突见 [CONFLICTS.md](CONFLICTS.md)。

## 1. 目标与工作优先级

先按[竣工判据](ACCEPTANCE.md)确定这次改动要排除的解释、原版正例和能让检查失败的反例。接手时用 `python3 re/tools/acceptance.py --inventory` 重新盘点。

- **模拟交付**。从[固定候选的实跑记录](ACCEPTANCE.md#5-模拟交付记录)进入 G01–G09、R01–R04。C-46 已核[§1000](06-verification.md#1000-外观页网格的生产方法和研究宿主) 的网格宿主。[§1001](06-verification.md#1001-特效构造器和粒子方法的分组) 另核特效构造和实现块。[§1004](06-verification.md#1004-外观页根节点的持有和释放) 和 [§1005](06-verification.md#1005-外观页纹理加载器的两个实参位置) 核对外观页根节点持有和纹理传参，[§1006](06-verification.md#1006-外观页对照的复跑范围) 给出复跑方法。[实体绘制器](06-verification.md#1007-实体绘制器的七个方法和布局读取) 的相对分组已核，保留布局读取歧义与[自检失败](06-verification.md#1008-实体绘制的正常帧和偶发三角化错误)。[§1009](06-verification.md#1009-玩家连接类型和十七个普通方法) 至 [§1012](06-verification.md#1012-玩家连接类型的复跑范围) 关闭 C-46 的显式实参差异。不要从中推断源码只存在一种写法。下一批核对设置页、根节点和普通按钮的导出方法次序，按[§120](16-client.md#120-采集清单与整屏判定)区分整屏失败和缺资料，结合[§121](16-client.md#121-结算弹窗后面的函数)核对结算时实际取文帧和回放未计分项。原候选的检查不转记给新提交。基线 `50fc355e` 上针对 R01–R04、G01、G03、G05–G09 的六轨复核记录见[§1025–§1030](06-verification.md#1025-平台数学链接聊天长度读点与卸载保护的成对实证)与[障碍实播归因及十五屏重入](16-client.md#125-障碍实播像素分项归因与十五屏无挂钩重入对照)。基线 `824197a4` 上针对 G01–G04、G07、G09 的第二轮四轨实证与 `GraphwarLogger` 五端析构序修复见[§1031–§1034](06-verification.md#1031-g02-逆向包装器审计与-g03-五十三结构体布局析构实证)。基线 `ea792d56` 上针对 `GraphwarPlane` 五端析构序收口（`G03 52/52`）、`G09` 遗留本机路径清零（`30→0`）及 `self_audit.py` 全量 84 项与 worktree `.reference` 自动解析的第三轮三轨收口见[§1035–§1037](06-verification.md#1035-graphwarplane-五平台析构次序修复与-g03-收口)。基线 `6e2246f6` 上针对 `C-44` 两个绘制器收口与三控制器五端导出序、`C-26`/`C-43` 与客户端整屏结算核验、`C-37..C-45` 实现编译判别、`C-28..C-42` 四十六次压力取证及 `G08`/`G09` 交付复演的第四轮五轨实证见[§1038–§1042](06-verification.md#1038-c-44-两个绘制器实现块收口余十六项结构边界与三控制器五端导出序复核)。
- **临近竣工再做**。按主题拆分 [06-verification.md](06-verification.md)。迁移前保存原节号、标题和引用对应表，迁移后逐条核对索引、内外链接、复跑命令与夹具出处，更新并验证章节和引用检查工具。当前继续沿用原文件和节号。

- **实现块与轮转**。按 [§998](06-verification.md#998-六个模块的分组与数学方法次序) 固定两侧方法键。余下 24 个不同标记集中在两种绘制器、房间设置和根节点。先查宏展开前后的次序，分开记录绝对与相对序号。按 [§992](06-verification.md#992-公告队列的读取与编译条件) 跑完四种构建及 `--ablate`，不要用 184 条指令代替两处同换的 185 条。[§993](06-verification.md#993-轮转容器和可选时限的判别范围) 只限定了部分声明，保留同形枚举歧义。
- **跨端和现场证据**。[§994](06-verification.md#994-目录移交与下行事件的编译对照) 把代码生成与原件读写分开。[§995](06-verification.md#995-第十关等待超时后的三帧) 及 [§996](06-verification.md#996-多边形和房间开局的诊断对照) 保留首次超时与粒子拒绝的现场缺口。[§997](06-verification.md#997-数学环境与跨轮录像的证据边界) 将本机 NaN 符号与 Windows 浮点问题分开。新录像回归不改三轴基线。

本项目的终点是**源码级复原**（文件、模块、函数边界与数据结构与原版 `libgraphwarrust.so` 对齐）。行为一致和画面像素一致是强有力的验证手段，而非最终目标。

**独立玩家构建是最终验收项之一。** 见 [00-status.md §1](00-status.md#1-范围与诚实边界) 和 [构建步骤](18-build.md#试玩构建与验收)。`clean_player.py --check` 从提交导出完全不含 `re/` 的源码，在新目录走正式脚本。导出的根工作区也需单独通过默认特性的 `cargo build --offline --locked --release --lib`。构建前用 `check_player_export.py` 对照指定提交的 Git 对象独立核对目录和内容，保留负例。记录源码文本引用和实际编译依赖时分开统计。完整仓库须继续独立跑玩家特性下的研究探针。原有 `layout_archive` 继续验证含研究区的完整仓库。请保留两项及原有的行为、布局和源码边界核对。`02149296` 已在 Linux 两种视频配置和 Windows 11 虚拟机无视频配置实跑，三次均从本次生成的依赖记录确认 `re/` 为 0。

〔观测〕[开发工具与玩家库的分界](06-verification.md#555-后端诊断是否改变玩家执行)增加了 Linux 装载节、源码行号和目录调用形式的独立核验。双进程建表场景必须核对远端的准备、确认、开局顺序。C-30、C-31 仍开放，复跑入口见[§556](06-verification.md#556-双进程开局的先后与开发版建表)。旧选关替换见[§558](06-verification.md#558-选关三次借用的接收者)，C-33 受测差异的裁决见[§812](06-verification.md#812-选关与建房在按钮分派内取得后端)。

〔观测〕冻结语料的历史筛选仍为 1054/1080。其余 26 批中，24 批可在评分后找到相符开局，2 批需要在当前候选之外考虑房间与接收端的数学环境。见[剩余多解](06-verification.md#313-筛选后仍有多个射手起点的批次)及[原版对照](06-verification.md#314-房间与接收端分别使用哪套数学库)。不要把事后选择计作新增预测。[逐窗复核](06-verification.md#1002-逐窗锁定开局和排期)保留未计分的 9 窗。[圆心对照](06-verification.md#1003-首次挖洞的圆心与开局选择)中筛选后仍有 7 窗至少一孔不符，优先用原件复验 941、80 的起点和 1042 的跨窗分叉。

〔观测〕[客户端一帧和研究驱动](06-verification.md#307-客户端一帧的调用者读取了什么)已分开。Wave K、M 中 `LiveGameClient` 的尺寸和历史组织方式不再描述正式玩家入口。跨构建比较入队时也要观察内联写入，见验证 §309。

〔观测〕协议与回放共用 `src/graphwar_event.rs` 的 72 字节事件，房间载荷类型位于 `src/graphwar_game_info.rs`。改动字段时先复跑[验证 §29](06-verification.md#29-事件类型与内存布局)，保留解码端浮点舍入、可选键和 IPv6 作用域。macOS 的空值编码有差异，跨端复核见[验证 §111](06-verification.md#111-各端事件解码与空值)。帧层和错误传递见[验证 §113](06-verification.md#113-事件帧收发与错误传递)。内部队列、事件回调和网络发送也使用同一个 `GraphwarEvent` 类型。改动队列时一并复跑[验证 §108](06-verification.md#108-共享事件队列与原样转发)，新建连接的版本字符串要在入队时就确定。订阅与回调顺序见[验证 §109](06-verification.md#109-订阅键与回调投递)。74 种事件中只有 72 种可按名订阅，多次订阅同一事件会各自取号。上下行收包与房主判定复跑[验证 §110](06-verification.md#110-远端事件与房主判定)，尤其要区分连接号和玩家号。录制器、读取器与播放器共用 80 字节 `EventInfo`，原版压缩、损坏输入与保存时机见[验证 §30](06-verification.md#30-回放录制与读取)。

P1 为已完成的迁移记录，行数与截图数据仅对应各批次。接手时先看 P2–P4 和[现行统计口径](00-status.md#21-函数级进度)。

1. **P1 — 客户端控制器源码全端切换（Wave 1–4 全部收官，C-15 已关闭）**
   - **总原则**：以原版同名 Rust 模块承载全部界面控制器，视图层使用回收的原版 `.tscn` / `views/*.gd`；自建 Godot 适配留在 `re/scaffold/`。客户端全端切换不等于全库 13,503 个函数复原完成，函数级进度仍以 `re/fixtures/function_coverage.tsv` 为准。
   - **1.1 已落地里程碑（Wave 1–4 全量收官 + P2/P3 核心，当前 `master`）**：
     - **首个整屏切换：PlayerScreen**。仿制 `client/src/screens/player_screen.gd`（354 行）与 `client/src/play/player_showcase.gd`（46 行）共 **400 行已删除**，`client/src/app/store.gd` 退役 `[profile]`；由 `GraphwarRootNode` 持有的共享 `Rc<RefCell<GraphwarPlayerConfig>>`（`+0x16a8`）、当时的 `LivePlayerScreenControl`（`+0x16e0`，现已合入 [GraphwarPlayerScreenControl](16-client.md#99-玩家页商品加载与刷新)）与活体 `PlayerShowcase` 接管。Xvfb 1920×1160 对原版 2.0.60 在空 `HOME` / 预置 `player.config` / 真实 X11 点击三种状态下 `tol>32: 0 px`，点击后两侧 `user://player.config` 69/69 字节一致（[16-client.md](16-client.md) §22.10 / §26.4）。
     - **Wave 3 Batch 3A 整屏切换（MainMenu / Campaign / JoinLevelPopUp / 6 个小弹窗）**：删除 10 个仿制 GDScript 文件共 **599 行**（`client/src/screens/{campaign.gd 85, join_level_pop_up.gd 188, main_menu.gd 79, add_bot_pop_up.gd 40, confirm_exit_pop_up.gd 32, connect_popups.gd 68, connecting_pop_up.gd 4, disconnected_pop_up.gd 4, join_ip_pop_up.gd 4}` 与 `client/src/app/campaign.gd` 95），从 `store.gd` 退役 `[campaign]`/`campaign.save` 且从 `app.gd` 退役命令开关；由活体 `GraphwarCampaignControl`（`CanvasItem::set_visible`）、`ButtonManager`（DFS 前序 + 原生 `+0x40` 闭包推入 `mpsc`，`0x3aae60`/`0x3b70b0` 升至 F1）与 `GraphwarRootNode` 39+2 命令总线接管（含 `JoinLevelPopUp` `level_10` 弹窗 `Some(4)` 特异点与可重入安全 `AppBridgeAction`）。Xvfb 1920×1160 实测 `MainMenu` / `Campaign`（空档与 `level_9`）/ `JoinLevelPopUp`（`level_0` 与 `level_10`）全屏 `tol>32: 0 px`，小弹窗面板内 `tol>32: 0 px`，`user://campaign.save` 逐字节一致（[16-client.md](16-client.md) §15.10）。
     - **Wave 3 Batch 3B 整屏切换（EndGamePopUp / PlayScreen 控件段 / AudioControl）**：删除仿制 `client/src/screens/endgame_pop_up.gd`（237 行）与 `client/src/audio/gw_audio.gd`（385 行）共 **622 行**（连同 `app.gd`/`play_screen.gd` 胶水净减 **784 行** GDScript）以及 `re/scaffold/{endgame_class.rs 260, audio_control_class.rs 219}` 共 **479 行** `_scaffold` Rust；在 `GraphwarRootNode` 上挂载活体 `GodotPlayScreenHost`（`TimerLabel` 5 空格、2 态 `ViewFunctionsLabel`、`PlayPauseButton`、`YButton`、§86 5 节点回放版式）、`GodotEndGamePopUpHost`（含 #34 修复：`EndGameTieAdapter` 限定在 `VictoryPlayerContainer1` 下查找 `SkinIcon`）与 `GodotAudioControl`（5 静态音量槽 + `humm` 合成器 + `user_muted | hidden_muted` 总线静音）。Xvfb 1920×1160 实测 `EndGamePopUp` 950×690 面板 **`0 px (max|Δ|=0)`** 逐位一致，`replay_play` / `replay_end` 保持精确 `856 px (0.0384%)` 基线（顶/底/回放栏 `0 px` 差，[16-client.md](16-client.md) §9 / §27 / §76 / §86）。
     - **Wave 3 Batch 3C 整屏切换（LanLobby / ReplayLobby / GameSetup / ChatPopUp + LAN UDP / Broker TCP）**：删除 **13 个文件共 1,852 行**——6 个仿制 GDScript 共 **1,360 行**（`lan_lobby.gd 358`、`replay_lobby.gd 205`、`game_setup.gd 392`、`chat_pop_up.gd 75`、`net/discovery.gd 165`、`net/broker.gd 165` 及 4 份 `.uid`）、死胶水 `client/src/app/replay_index.gd`（50 行 + `.uid`）及 `src/_scaffold/lan_v6_class.rs`（437 行；`src/_scaffold/replay_meta_class.rs` 因 Wave 4 `replay_file.gd:194` 仍调 `timestamp_from_name` 暂留）；迁入纯文本 `recovered-src/{game_room_entry,team1_entry,team2_entry}.tscn` 与 `SoldierIconMarginContainer.gd`；挂载活体 `LiveLobbyControl` + `GraphwarLanVBox`（`"  {n}  "`、`JoinButton` `+0x40` 闭包、`GraphwarBackend` 活体 UDP `42968` + Broker TCP `Setup` 门控）、`LiveReplayScreenControl`（主线程每帧 1 条加载器）、`LiveSetupControl`（`team1_entry`/`team2_entry`、4 条目按钮 `+0x40` 闭包、3 信号、7 设置按钮、3 态聊天图标 + 逆序 `ChatBox`、`user://local_ip.config` 金丝雀、`RankRequest(66)->RankInfo(67)->res://ranks/rank_<n>.svg` / `res://hats//no_hat.svg`），并将 `GwThemeFactory.build()` 从 `Main` 移回 toast/debug 标签对齐 `recovered-src/main.tscn`。Xvfb 1920×1160 对原版 2.0.60 实测：`lan_lobby_local` **`0 px (0.000%)`**、`menu`/`replay_lobby` **`0 px (0.000%)`**、`game_setup`/`add_bot` **`718 px (0.032%)`**（剔除 5 位随机端口数字区 `160,1130,218,1151` 后 **`0 px (0.000%)`**）、`chat_popup` **`1,675 px (0.075%)`**（`L2=0`，ChatPopUp 浮层与顶栏图标 `0 px`，仅背景 PlayScreen 动画相位差）、`replay_play`/`replay_end` `856 px (0.038%)` / `1,126 px (0.051%)`（`L2=0`；[16-client.md](16-client.md) §15.10 / §16.2 / §65）。至此 **全部 14 个非对局界面/弹窗与 LAN/Broker 发现均已切至原版活体 Rust 控制器**，`client/src/screens/` 仅剩 Wave 4 `play_screen.gd` + 基类 `screen.gd`。
     - **Wave 4 Slice 2 活体绘制器与输入框切换（`GraphwarPlane` + 5 绘制器 + `GraphwarFunctionInput`）**：挂载活体原版 Rust `GraphwarPlane`（精确子节点序 `["AxisDrawer", "EntityDrawer", "EffectDrawer"]`、`clip_contents=true`、相对 `z_index` `z-1/z/z+1/z+2/z+3`、`FULL_CANVAS_RECT`、`libm::ceil` 局部脏区更新、5 枚彗星头圆 `0.13..0.09`、统一 56 B `EffectGroup`/48 B `Particle` `EffectDrawer`、`GwTargetSet` 接管 `GraphwarTargetManager`）与活体 `GraphwarFunctionInput`（43 项折字表、死键 `^`、`OffsetLabel`/`FxTextureButton` 同步、C-07 零上下键历史）；退役删除 **5 个文件共 644 行**（`client/src/play/function_input.gd 264` + `.uid`、`client/src/play/keyboard_input.gd 80`、`client/src/game/effect_layer.gd 151`、`client/src/game/target_set.gd 149`），`client/src/screens/play_screen.gd` 从 3,772 行降至 **3,407 行（−365 行，总计 −1,009 行 GDScript，零命令式画布绘制残留）**。
     - **Wave 4 Slice 3A 60 Hz 活体 Rust 运行时与对局/联机/回放整段切换（`8001b5e` + `98a9982`）**：解除 [16-client.md](16-client.md) §58 门禁，在 `GraphwarRootNode` 上正式启用 60 Hz `GraphwarBackend::process`（`LiveGameClient` + 内嵌双栈 `[::]:0` `GraphwarGameServer` 含 `0.0.0.0:0` 回退与 `local_connect_addr()` + 活体 TCP `GraphwarClientConnectionHandler` + `GraphwarReplayPlayer`），端到端跑通全部四模式（战役 / 双栈 LAN 主机 / 联机加入 / 回放）；`FunctionDrawer` 彗星头迁至 `z+1`、Bot 未钳位 `difficulty_params(level)` 与 25.0 s 墙钟、`GraphwarFunctionInput` 对齐原版 `process()`；删除 **8 份仿制 GDScript + 2 `.uid`（−5,359 行）** 与 **4 份无用 `_scaffold/*_class.rs`（−1,421 行）**，`client/src/{screens,play,game,net}/` 全部清零；`GraphwarGameClient::process` 与 `GraphwarTurnManager::get_end_of_turn_tick` 升至 F1（`F1 = 366/527`）。
     - **Wave 4 Slice 3B 最终主场景与外壳切换（`ed523f9`，关闭 C-15）**：`client/scenes/main.tscn` 替换为与 `recovered-src/main.tscn` **逐字节一致**的原版入口场景（配套 15 份 `*.tscn.remap` 含 `GameSetup.tscn.remap` 与 6 份平台 holder 链接），从 `client/project.godot` 移除 `[autoload] App`，删除最后 **14 份仿制 GDScript（2,698 行）+ 12 `.uid`**（`main.gd`、`app/*`、`core/*`、`ui/*`），`client/src/` 现仅含回收的原版视图脚本 `views/*.gd`（44/44 逐字节一致，**非视图 `.gd` = 0**）；`client/tools/selftest_runner.gd` 直接加载纯原版 `main.tscn` 跑通全 34 组自检（`tests/wave4_slice3b_truth.rs` 验收）。Xvfb 1920×1160 对原版 Linux 2.0.60（`opengl3`）实测：**9/9 静态与核心屏 `0 px (0.0000%, max|Δ|=0, PASS)`**（`menu`/`campaign`/`level_popup`/`player_skins`/`player_faces`/`player_hats`/`lan_lobby_local`/`replay_lobby`/`endgame_popup`），`replay_play` `856 px (0.0384%)`，`replay_end` `1,126 px (0.0506%)`，`match_ready` `1,343 px (0.0603%)`，`match_play` `1,611 px (0.0723%, 低于原版噪声 10×)`，`game_setup`/`add_bot` `986 px (0.0443%, 仅左下角随机端口)`，全部 `L2=0`（[16-client.md](16-client.md) §58）。
     - **冲突关闭**：C-01（三平台 `SampleInterleaved` + 原样 `out.stop` + `A/D/H/E/F` 精确延迟提交，当时为 `647 / 647 / 647`）、C-02（全平台 `H = wrapping_u32(T + 60 + ⌊Istop/30⌋)` + 342/342 冻结回放）、C-03（四构建 8/8 `score_function` Normal `V = source_len + 2` / DiffEq `source_len`）、C-04（三平台 21/21 `RcInner + 0x135 == gsm + 0x11d` 5 关写点）、C-05（三平台 56 B `EffectGroup` + 48 B `Particle`，603/603 步进逐位）、C-07（四构建 tag 33/35 发射/订阅与消费链闭环）、C-09（`+0x1705 = Option<GraphwarGameState>`）、C-11（三平台 `calculate_shot_results` 稳定排序仅按 `u32` `step_index` 无次键）、**C-15（纯原版 `main.tscn` + `client/src/` 0 份仿制 GDScript 全端收官）**、C-16（`0x9ba978 -> 0x8ab200` = `CanvasItem::set_visible`）、C-17（`0x418820` 仅 `set_visible`；`0x4183b0` 唯一调用方 `0x3afdde`）、C-18（`GraphwarAdSwitch` 基类 `Control`）、C-19（PlayerScreen 整屏切换）；另 `0x4c5b50` 换队闭包父绑定已解决。
     - **原版机器码对拍**：`player_config_oracle.py` 110 + `campaign_control_oracle.py` 91 + `remote_dispatch_oracle.py` 133 + `client_remote_dispatch_oracle.py` 177 = **511** 条场景，另 `entry_change_team_oracle.py` 18 条；`remote_dispatch_audit.py` 154 条前缀探针 + 2 条负对照。
     - **Rust 控制器核（全端收官）**：纯原版 `client/scenes/main.tscn` 直接以 `GraphwarRootNode` 为根节点启动，挂载全 15 屏/弹窗、`ButtonManager`、5 绘制器、`GraphwarFunctionInput` 与 60 Hz `GraphwarBackend::process` 四模式运行时，`client/src/` 零仿制 GDScript（0 行）。
     - **输入框**。本地真人优先，旁观选择看当次返回顺序。有客户端的处理帧都取函数管理器，但同一回合不覆盖真人编辑。先写回合号再取文本，旧值跨局行为见[输入框核查](06-verification.md#170-输入框选择士兵和写入回合号的时机)。
     - **回放启动**。每份已读回放都要重新订阅、定位检查点、切换按钮，取尽队列再执行一次常规帧。初次暂停和手动暂停的总线状态不同。11 组状态、401 个独立入口和复跑命令见[启动](06-verification.md#168-点击回放后由谁决定切屏)与[整库对照](06-verification.md#169-初次暂停静音与整库回放入口)。
     - **下行事件**。网络和回放直接进入 `handle_server_remote_event`（Linux `0x3e2830`，41 个显式 tag 和 33 个默认 tag）。`ModuleContainerRemoteHost` 仅用于测试。原版 22 槽客户端的队列和字段、19 种直接查表类型、轨迹裁剪前后以及接收 `TimerInf` 保留截止值的区别见[验证 §167](06-verification.md#167-客户端下行取用顺序与入队前后)。
     - **对局面板**。〔观测〕计时器、函数列表、暂停图标和 Y 键分段读管理器，见[验证 §184](06-verification.md#184-对局面板四段刷新与回放按钮)。六个必需控件从场景树根窗口查找，构造时保留已有文字，见[验证 §185](06-verification.md#185-对局面板初始化与控件查找范围)。运行时类型已归回 `GraphwarPlayScreenControl`，时钟纳秒字段及图标引用见[验证 §186](06-verification.md#186-对局控制器归属与暂停图标引用)。回放版式每次写入前重新查找控件，见[验证 §187](06-verification.md#187-回放版式逐次查找控件)。结算页直接读取当前客户端，按装扮原名查图，见[验证 §188](06-verification.md#188-结算时的客户端与头像槽)。函数列表和媒体提示使用的标签及借用顺序见[验证 §189](06-verification.md#189-函数列表和保存提示使用的标签)。
     - **音频帧**。〔观测〕无客户端直接返回，退出回放后旧生成器可保留到下次播放。实播次数、9 帧暂停与两条曲线的采样见[验证 §203](06-verification.md#203-音频帧的时钟和锁)。玩家库三个控件的释放回调可能共址，核实符号与调用见[验证 §204](06-verification.md#204-三个控件共用的释放逻辑)。
     - **音频构造**。〔观测〕按原版顺序读取五个 MP3 和 `humm.wav`，再从窗口查找按钮并订阅。复原端引入 `hound 3.5.1`，旧离线缓存需补齐。输入分界、PCM 全量摘要及点击存档见[验证 §199](06-verification.md#199-音频构造器与静音按钮查找范围)。
     - **根节点启动**。〔观测〕根窗口先切为从左向右布局。输入框、棋盘和广告开关从整个窗口查找，对局页和屏幕容器从本根节点查找。桌面版玩家页在构造时更新遮挡层。跨平台窗口分支、十一种场景及棋盘点击见[验证 §198](06-verification.md#198-根节点启动时的窗口方向与控件绑定)。
     - **按钮回调与长按绘制**。〔观测〕三个回调在查找父树之后逆序释放，圆弧在超过 500 ms 的那次绘制后才停。首次派发长按文本不等待动画结束。独立动画句柄的赋值来源〔未知〕。场景、注册和位置复核见[验证 §197](06-verification.md#197-长按按钮与圆弧绘制的源码边界)。
     - **准备页地址显示**。〔观测〕加入远端显示连接地址，建房才探测本机 IP，失败保留原地址。`local_ip.config` 中的 `1` 也可能对应探测失败。五份原版调用点、隔离路由对照和准备页方法顺序见[验证 §196](06-verification.md#196-准备页的连接地址与本机探测)。
     - **准备页玩家行**。〔观测〕每队分别排队删除、再次检查并保留有效行。新行重新取后端，每个按钮单独绑定玩家号。调用与借用、行身份、原始请求及 Windows 节点实例见[验证 §195](06-verification.md#195-准备页玩家行的两次扫描与按钮注册)。
     - **准备页事件注册**。〔观测〕窗口内按名称和类型找控件。接收新消息和点击按钮使用注册时捕获的按钮，清屏使用控制器当时保存的按钮。八对闭包入口、两次后端订阅与改名对照见[验证 §194](06-verification.md#194-准备页注册顺序与聊天按钮的生命周期)。
     - **准备页按钮与房名**。〔观测〕保留模式管理器借用到四个按钮更新后。每帧仅非房主覆盖房名，强制刷新对房主也生效。设置组合、缺键和实机写入见[验证 §193](06-verification.md#193-准备页模式按钮和房名刷新)。
     - **跨房间玩家行**。〔观测〕退房清空聊天框，消息向量与两队玩家行继续存在。下一次准备页可见时才按玩家号和队伍清理，不能在调用清理方法的同时批量释放节点。六组重连及双按钮查表顺序见[验证 §192](06-verification.md#192-准备页聊天和跨房间玩家行)。
     - **贴图加载**。〔观测〕战役与房间按原路径查图，编辑器首次和重复导入分别复核。见[验证 §190](06-verification.md#190-贴图路径与缓存对象)。同名构造函数创建实际纹理表，离线枚举用 `paths()`，查表键地址见[验证 §191](06-verification.md#191-纹理构造函数与按钮查表参数)。
     - **实体刷新**。〔观测〕客户端和对局面板都在才消费脏标志，名字、颜色、宽度与重绘先后见[验证 §183](06-verification.md#183-实体刷新入口与名字尺寸读取)。
     - **准备圈**。〔观测〕维护合拢时刻后才排除阵亡者。每个行动者画完三段弧后会重查所属玩家。两种回合模式的调用顺序和借用计数见[验证 §182](06-verification.md#182-准备圈的判断顺序与绘制期间的借用)。
     - **实际回放按钮**。〔观测〕主循环直接进入 `GraphwarRootNode::process_button_pressed`。目标 tick 在导出完成后仍保留，判断录制需检查写入器。六次按键与实际导出见[验证 §181](06-verification.md#181-实际回放按钮与导出次序)。修改保存逻辑还须区分客户端已释放与正常播完的两条路径，见[断线后的片段保存与退出](06-verification.md#289-断线后的片段保存与退出)。
     - **后端帧**。〔观测〕端口查询前已释放模块表和管理器。未刷新房间信息时仍会轮询已有的 LAN 与 Broker，见[验证 §180](06-verification.md#180-后端单帧与房间字段的借用范围)。
     - **战役等待**。〔观测〕即使同刻已处理移除消息，只要取得本连接的玩家仍会提交关卡。仅等待 100 轮的五个样本由测试主动中止，见[验证 §179](06-verification.md#179-断开事件与战役关卡提交)。
     - **开房重试**。〔观测〕本地端口被占用时保留服务端槽，客户端和缓存端口为空。第一次点击和重试都直接依次启动、连接，战役另进关卡设置。见[验证 §178](06-verification.md#178-开房失败后重试)。
     - **上行请求**。〔观测〕房主从 `handle_client_remote_event`（`0x3dee00`）直接查管理器、写流和入队。见[验证 §171](06-verification.md#171-房主处理上行请求的顺序与借用)的 113 组完整房主、447 次冲突试验及 272 次调用。旧 177 条分派记录包括指定管理器返回值的探针，非准备阶段的两组创建成功只适用于隔离条件。结算顺序见[验证 §166](06-verification.md#166-发射求解与结算时使用的管理器)。
     - **函数历史与场景查找**。真实订阅者按 `FunctionInfo` 的 `corrected_function` 记录并逆序显示。原版函数管理器、暂存队列、历史回调、39 个弱调用实例、29 个节点查找实例、按钮与动画的证据和复算命令见 [06-verification.md](06-verification.md) §10。`cargo test --offline` 和 `cargo test --offline --features gdext-bindings` 通过。重复编译源文件的集成测试改为引用实际库，测试数量变化不能代表复原进度。
     - **开局与回合**。第 13、15 槽在实机路径中恢复共享队列与弱订阅。两种回合的无可用士兵分支不同，开局依赖两种随机来源。第 5 槽自身订阅新连接与移除事件，移除玩家时会为其士兵排入后续移除事件。复核见 [06-verification.md](06-verification.md) §13 和 [161-manager-gaps.md](161-manager-gaps.md)。
     - **公式解析与求值**。`MathFunction::new` 先调 `create_regular_notation_tokens`，分词与相邻改写的归属证据见 [06-verification.md](06-verification.md#82-分词入口与迭代器寿命)。`evaluate_recursive` 的游标、补零与错误分支见 [03-function-language.md](03-function-language.md) §3、§7。 [验证 §513–517](06-verification.md#513-分词替换和前缀选根)给出写回与选根次序、向量和游标实参、打印常量引用、同机重放。[验证 §529](06-verification.md#529-求值的分支与尾跳)区分正常表和错误分支，用 `eval_shape.py` 比较两处入口。Windows GNU 的独立算子调用次数见 C-36。

     - **射击结算**。房间和 AI 共用 `GraphwarShotCalculator`。同名的 `FunctionResult` 在射击和进化模块分别为 32 和 48 字节。并列命中按输入的射手和目标顺序比较，见[六个共享句柄、方向字节与锁](06-verification.md#240-射击计算器和路径结果)。房间等待双方确认期间保存原点列，函数表持有副本。对照[§241](06-verification.md#241-从求解到回合结束的轨迹与引用)时同时检查事件字节、管理器引用及复制时机。[进入下一轮的借用](06-verification.md#242-轮转时的生命查询和回合借用)要经开局或结束回调复查，直接调用轮转函数时看不到调用者持有的回合管理器引用。

     - **电脑玩家**。客户端按玩家派发任务和接收结果，按士兵取出种群。两种搜索的源码、受控时钟与熵、多轮评分和返回值见 [06-verification.md](06-verification.md) §16、§17。首次返回只保存胜者。最低档按钮发送的是 3 代，传入 0 代会触发空种群边界。 返回 Setup 不主动清空任务。客户端退出时先断线，接收端随管理器的最后一个强引用释放。见[补帧和退出](06-verification.md#274-客户端补帧和待处理的机器人任务)及随后两节。

     - **连接退出**。对局客户端直接保存共享 TCP 流，帧层只借用。Windows 房间提供端析构时按数组顺序停止各房间。两个退出样本、原版无工作线程的限制和帧探针的优化模式回归见[验证 §244](06-verification.md#244-共享连接的存储与房间提供端退出)。

     - **收包舍入与回放点列**见 [06-verification.md §28](06-verification.md#28-收包舍入与客户端点列)。真实收包使用默认浮点读取。夹具直接传入的浮点值和原始报文单独保真。启用 `float_roundtrip` 会让 17 条回放点列多出末点。

     - **输入与改名**。缺函数时直接清空，已存空串按文本比较。玩家版的窗口和根节点查找失败可在模拟器里截到解包错误。复跑时核对真实玩家库和旧库对照，见[验证 §246](06-verification.md#246-输入框清空信号连接与玩家改名)。
     - **绘制与注册**。十二类的四个初始化入口都应直接位于各自源码模块。`ObstacleDrawer` 由棋盘持有，局部刷新借用 `ObstacleUpdateData`。改后同时查模块名、写入下标和上传内容，见[验证 §245](06-verification.md#245-节点所在模块与障碍局部更新)。

     - **特效调度**。`EffectDrawer` 以两个后端闭包接收 ID 和单步。回放暂停时仍可单步，切勿在场景同步里追加按帧步进。`0x4e2d50` 的归属、已知字段流与真实场景检查见 [06-verification.md](06-verification.md) §34。字段偏移与释放次序须分别检查，见[特效、按钮、贴图和 AI 任务](06-verification.md#239-对象的字段位置和释放次序)。

     - **独立审计**。先查 [源码差异表](../fixtures/v3_source_gaps.tsv)及[合入复核](06-verification.md#230-teamwork-独立审计与合入复核)。Teamwork 的 `gap_001` 与 `SG-01` 重叠，已补回[后端释放时的断开与停服](06-verification.md#231-后端释放时的断开与停服)。`gap_002` 已补回普通按钮回调的错误分支。`gap_003` 已随 `SG-05` 修正，见[本机服务端重启与关房](06-verification.md#233-本机服务端重启与关房)。`SG-02` 已修正[特效清理的方法边界](06-verification.md#232-特效清理与回放倒带)和跨平台记录。`SG-03` 已接入[信号回溯](06-verification.md#235-linux-诊断信号与回溯)，回溯在主循环延后执行，行为仍标部分一致。`SG-04` 启动时已读取[发送开关](06-verification.md#236-崩溃报告的启动与发送)，只用独立用户目录中的合成数据与回环接收端对照，默认保留本地日志。[独立复核](06-verification.md#234-teamwork-跨类标记与相邻入口复核)已覆盖 B 组全部 92 个标记与 C 组 9 个区域样本，复跑 `teamwork_followup.py --check --check-global`。重选 A 组可用 `teamwork_review.py --check --list-new`，新增候选不能计为已审。

     - **台账**。F1 指认、类型核对、按行号去重和三类 `real-missing` 分开读，见[现行统计](00-status.md#21-函数级进度)。B 和 D_A 已到固定排除表及 X 下的上限，不宜据此排列后续工作。历史 `triage_248_audit.tsv`（248 条）已全部归位（3 `L6-entry` + 51 前期 `L6-*` + 194 `L6-audit194-g1..g6`，见[§226](06-verification.md#226-194-条启发式候选的六组逐地址实证清底)）；Campaign 1 收敛 115 条 `L6-unknown-b-*`（原 121 条中 6 条由 `L6-v2-task-b` 升级接管）与 264 条 `L6-unknown-c-*`（见[§227](06-verification.md#227-385-条未知起点的跨台账与边界实证审计task-b--task-c)）；Campaign v2 修复 `global_triage.py` 调用目标归属（cache v3），接入 970 条 v2 裁决（现保留 936 条 `L6-v2-*`，34 条经 v3 A3 勘误由 `L6-v3-a3-errata` 修正；分母外 `.text` FDE 原始 1,557 行 / 去重唯一 1,545 个，含 `F ∩ H` 重叠 12 个，严格隔离），关闭 C-08（202/202），当时记录 5 处 `src/*.rs` 缺口（`0x4eb2c0` `EffectDrawer::clear_state`、`0x4b9490` `backtracer::signal_handler`、`0x438220` `GraphwarCrashReporter` 生产接线、`0x438830` `GraphwarGameServer` 线程行为与 C4–C8 分母外 `0x3b7dd0` `GraphwarBackend::drop` 在 `player-build` 下遗漏 `client.disconnect()+server.stop()`），见[§228](06-verification.md#228-campaign-v2-全库审计调用图修复与-c-08-收口)。Campaign v3 接入 1,666 条 `L6-v3-*`（`1,632` 新实证 + `34` `L6-v3-a3-errata`），经 `L6-v3-b1` 将 `0x43c3c0` 结案为 `na:other/drop-glue`，交付时保留 `121` 条 `unknown`，输出 5 处源码缺口修复蓝图与统一五轴注册表 `v3_source_gaps.tsv`，见[§229](06-verification.md#229-campaign-v3-验收加固源码缺口蓝图与剩余未知全量审计)。现行 `global_triage.tsv` 为 `implemented = 559`、`real-missing = 0`、`na:std-mono = 2,746`、`na:gdext-glue = 1,522`、`na:other = 8,436`、`unknown = 0`，历史 `triage_248_audit.tsv` 与冻结 527 分母不变。
     - 〔观测〕[§237](06-verification.md#237-未定入口与区域推断的复核)已复核 v3 剩余的 119 个未定起点、C 组 267 个 `region:gdext` 和 3 个同体的 `region:third`。[网格核对](06-verification.md#243-半格遍历的键借用与释放)补正两处表插入和一处扩容特化。[§430](06-verification.md#430-全表复核与历史裁决)当时核对 176 条。[现行复核表](../fixtures/fde_review.tsv)收录 219 条 `L6-sites-*`，含 67 个入口、148 个指令内部起点和 4 个内部基本块首。其中 12 条更新 v3 旧名，现行投影保留 1,654 条 `L6-v3-*`。六个通道入口见[验证 §539](06-verification.md#539-六个通道发送端的析构入口)，三个回放解析与清理入口见[验证 §546](06-verification.md#546-回放记录与裸事件的清理入口)，两个错误格式化入口见[验证 §561](06-verification.md#561-回放报错时怎样写出期望类型)。现行表中 4,505 条 `L5-region`、604 条 `L4-prop` 仍靠推断。现行表的两套复核命令为 `entry_review.py --check --check-global` 和 `fde_review.py --check --check-global`。新增记录的边界见[验证 §535](06-verification.md#535-用异常展开范围区分入口与内部片段)。不要按未定条数衡量剩余工作量。另须保留 v2 和 v3 交付时的数字。
   - **1.2 Wave 1–4 全部批次均已完成落地**：入口 `client/scenes/main.tscn` 与回收文本逐字节一致，另有名字标签、20 份屏幕与条目场景、44 份 `views/*.gd`，全部 15 个界面/弹窗、5 绘制器、输入框与四模式 60 Hz 运行时由活体 Rust 控制器驱动，`client/src/` **0 份仿制 GDScript**（C-15 已关闭）。
     - **实体编号**。在线取号统一走 `GraphwarIdMaker`。测试线程可用 `IdProbe::install` 指定原版计数起点。靶子创建、原版十处内联取号与预加载边界见 [06-verification.md](06-verification.md) §22。

     - **实际服务端**。20 槽、79 项管理器订阅及 9 项房间更新由 `GameServerData::assemble` 安装，原版证据和复跑见 [06-verification.md](06-verification.md) §24。新连接会让老连接再收到公开玩家资料。原版客户端的本地编号向量允许重复，保留此行为。固定握手样例限离线使用。原版线程补拍、房间命令与停机见 [验证 §38](06-verification.md#38-服务端线程与时钟)。
     - **跨房取号**。见[连局实验](id-lifetime.md)。原房续局复用对象，退回大厅再建会新装 208 个订阅。四兵房的退房特效可能给下房首兵增加 4 个号。同一事件再次订阅也会构造再丢弃一张表，改成惰性构造会改变后续站位与先手。见[重复订阅与开局顺序](06-verification.md#200-重复订阅与开局顺序)和 C-25。
     - **战役开局**。内嵌客户端先等待本连接的玩家，再提交 `level_n`。21 个 `setup_level_N` 分别设置房间和布阵。修改选色、回合洗牌或路径时复查同一条随机流，入口见 [06-verification.md](06-verification.md) §25。`level_4` 有第 61 次才通过的原版样本。
     - **实际客户端**。原版 22 槽和 69 条订阅已接回，机器码依据见 `re/fixtures/game_client_truth.jsonl`。原版第 4、5、7 槽和 18 条房间轨迹见 [06-verification.md](06-verification.md) §21、§23。不要恢复已删除的手工移除或 Tick 分发，否则会重复执行。

   - **1.3 后续工作焦点**。P1 的控制器切换与 `EntityRemoved` 接线已经完成。Wave L–N 的对象总长、根节点地址修复与实机检查见 [验证记录](06-verification.md) §152–156。后续优先核对共享落点的源码边界和管理器调用链，再按可用设备复核跨平台冲突与攻略中标记为推断或未知的机制。
   - **1.4 地址审计**。[方法族与位置主文件](06-verification.md#559-名字模块与定位文件分别查证)有三处冲突。Android 同名命中保留 Linux 名字等级。`re/tools/impl_audit.py` 对 `pin=addr` 的 `keep` 仅表示保留落点。`0x438880` 和 `0x444fd0` 在 `re/fixtures/impl_mismatch.tsv` 中为 `keep`，在 `re/fixtures/function_coverage.tsv` 的严格类型检查中仍为 `tight-mismatch`，不能视作已证同类型。两项均无原名，已用 macOS 双架构核查 [`connect` 与 `retain` 的闭包归属](19-android.md#72-两条-linux-严格类型记录)。
2. **P2 — 源码边界与调用关系**。[输入框字号入口](06-verification.md#247-项目行号与输入框字号入口)在双端都有独立代码，不能因其仅有生成文件或标准库的行号就排除。32 个共享落点中，关卡部分的 17 个落点（35 条 F1）已按[生成器实参](06-verification.md#63-关卡开场和普通对局的生成回调)核对并恢复父方法内的闭包。[按钮与事件](06-verification.md#66-准备页请求与按钮闭包入口)的 5 个落点（35 条 F1）已按两类入口和父方法核对，准备页和[函数输入](06-verification.md#67-从输入闭包到客户端请求)已接入真实事件队列。[模块容器和客户端](06-verification.md#68-按类型读取模块和请求添加电脑玩家)的 2 个泛型落点（22 条 F1）已按类型参数和句柄身份核对。[弱引用回调](06-verification.md#70-弱引用回调的类型与生命周期)的 2 个落点（39 条 F1）已按实际闭包和 Mac 类型核对。[房间列表](06-verification.md#71-房间列表的构造与点击入口)的 1 个落点（4 条 F1）有 2 条 Join 入口和 2 条已证伪的注册器误配，见 C-23。其余 5 个落点（13 条 F1）为节点查询的 4 个泛型实例、后端代理 2 条入口、特效 3 条入口、士兵移除 2 条入口以及[连接方法与工作线程](06-verification.md#267-连接入口的借用范围与线程捕获) 2 条入口。见[逐项台账](06-verification.md#72-绘制事件与共享源码落点)。每轮改动后执行 `python3 re/tools/shared_entries.py --check`，若源码行号变化需在核对后用 `--write` 同步。战役入口已核实[等待时序和归属表](06-verification.md#73-等待玩家与归属表查询)。[准备页的消息归属与房主判定](06-verification.md#74-准备页的房主聊天与房名)已用两端实际场景复查。从 [Mac 闭包父方法表](19-android.md#8-从闭包实参找父方法)继续定位被内联的方法。已核对[准备页清行和回放按钮](06-verification.md#75-清理旧玩家行与回放列表点击)及[实体节点的四张表](06-verification.md#76-从位置记录到实体节点)。节点的七项历史排除已按[调用点和类型](06-verification.md#364-节点查询的七个历史排除项)复核，C-20 关闭，保留历史计数。Android 无项目行号的 133 组已逐项区分归属，仍需核对行为。见[最初的八个待查组](06-verification.md#56-安卓源码组归属与关卡预览表)和[机器人线程](06-verification.md#62-机器人计算线程与结果交付)。C-22 的关卡构造与查表已关闭。查服务端、准备页、构造订阅、双端评分与大厅来源前，先读[验证 §51–55](06-verification.md#51-本机服务端与房间广播)和[管理器台账](161-manager-gaps.md)，按已观测路径划定缺口。
   - **低风险展开区间**。〔观测〕[§883–885](06-verification.md#883-低风险展开区间里还有多少独立入口)按 682 个不同首址复核 20 组。清点分组不运行原件对照。用 `low_fde_matrix.py --check --player96 "$LIB96" --verbose` 重跑，先看缺少主调者证据及多个候选相互矛盾的项。旧表 `0x842140` 的复制助手及 `0x8c1530` 的第二个表引用以 §885 的勘误为准。
   - **握手与上行日志**。〔观测〕[验证 §596](06-verification.md#596-上行握手与日志的实参)分开检查版本拒绝、名单命中和通过的队列独占位置。改动分派时同步跑改名字符串替换样本及 [ARM64 布局检查](06-verification.md#597-分派改动后复核-android-玩家库的布局)。
   - **断开与日志**。〔观测〕[验证 §593–594](06-verification.md#593-断开时先发布状态再写原因)在打印时核对旧原因、新状态和队列，另核合法未匹配事件的判别值。整行字节相同仍可能经过不同的取值和释放顺序。
   - **回放入口**。〔观测〕[验证 §651–652](06-verification.md#651-同一回放行在一帧内被多次点击)核对同一帧多次点击、各次重读和最后一份内容对应的界面。列表离线宿主与读取模型已经分离。[验证 §654–655](06-verification.md#654-回放首个压缩成员的读取上限)覆盖首个压缩成员的末字节、超长明文、行解析和冻结语料的重新编码。[验证 §656–657](06-verification.md#656-同一秒保存两次回放)在战役第一关和回环房间核对同秒保存覆盖、重新打开列表及正式录制器订阅。保留原版同名覆盖。[验证 §658–661](06-verification.md#658-校时回复读取与结算状态)记录了校时、回放倒退与准备通知的不同时间。8 对均可复现，原始收包时序未知。[验证 §662–665](06-verification.md#662-连接回调和时钟回绕)复查连接订阅、入房后的收发顺序、电脑登记和完整回放里的派发时间。分析回退时要先确定首检查点，分开观察播放器与客户端的时钟。
   - **申请玩家和机器人**。〔观测〕[验证 §666–669](06-verification.md#666-两次加兵和机器人通知)把选队时刻、初始加兵、取名和重复登记分开检查。普通房分队要读当时的队伍表。回放按名字和皮肤筛选只能统计外观，不能推算控制者身份。
   - **回合末与准备房**。〔观测〕[验证 §671](06-verification.md#671-回合末何时重读靶子表)区分上限分支、重新借用靶子表和等待状态查询。申请替补或继续减兵时，先区分[同一轮和相邻两轮](06-verification.md#672-满员时替换机器人和连续减兵)。
   - **回合等待和回放时标**。〔观测〕[验证 §675](06-verification.md#675-状态切换和回调何时归还借用)检查重复设状态、各项持有范围及回调内再登记。用[§676](06-verification.md#676-回放中从同步到执行的间隔)统计回放间隔时，区分有限时、无限时和截尾。缺端点、仅起点及强制空轨迹的差别见[§677](06-verification.md#677-缺端点和空轨迹能否区分)。
   - **具名方法与调用方**。〔观测〕[验证 §678–681](06-verification.md#678-方法名能定位到哪个类型)核对四份符号来源，按类型补出回合数据构造、两个函数数据读取和曲线层级设置。后续从实际调用方查参数和时序，不能凭同名覆盖无符号边界。
   - **同源构建差异**。〔观测〕[Android 名单写入](06-verification.md#682-android-待发名单的写入顺序)中 1.96.0 和 1.99.1 的顺序可能不同，复查要分开指定期望。录像库、时钟及选关探针见[验证 §683–685](06-verification.md#683-录像版的录制器和回放入口)。入口融合时分别报告可测写入和不能再直接观察的参数。
   - **研究接口与玩家库**。〔观测〕[验证 §670](06-verification.md#670-玩家库是否引用研究接口)记录了从各模块移除研究导出的方法。比较同一编译器下的 MIR 时仅按相同源码块换算位置，单独验证去掉 `re/` 后的玩家构建。[验证 §673](06-verification.md#673-管理器的研究接口与玩家库)另列靶子模块撤下的四个定义、编译期接口检查和限定在指定源码对的比较，不适用于任意版本。[验证 §674](06-verification.md#674-布局元数据的使用方)检查全部模块的元数据转引及研究端登记。
   - **结算与特效时序**。〔观测〕[验证 §647–650](06-verification.md#647-皮肤到达和命中特效)在房间中分开换肤、预告和到期，另查绘制器旧编号与面板的客户端字段。计时探针旧版重复传 `--player` 只测最后一份，两批八份 Linux 库已逐一复验。
   - **特效形参**。〔观测〕[验证 §642–646](06-verification.md#642-下行特效的坐标与事件所有权)分开检查字段顺序、调用者和插入入口。普通库与单代码生成单元库可用不同寄存器，取号探针须先确认种类参数。在 [Android 特效分派](06-verification.md#690-android-两种特效怎样入队)中按实际调用区分两个管理器方法是否独立，C-40 仍开放。
   - **管理器事件**。〔观测〕[验证 §609–610](06-verification.md#609-玩家队列与管理器测试)区分研究投影和真实订阅。跨目标编译通过后，单独运行[发布版 16 套管理器测试](06-verification.md#641-玩家计时队列与回合切换)，核对实际输出。旧符号格式要从已安装的闭包和清理对象确认同名泛型。
   - **房名和聊天**。〔观测〕[房名请求与输入框](06-verification.md#619-房主提交房名时的复制)分别检查房主草稿、管理器存储和通知。修改 70 或 71 时复查[两端读字段的时点](06-verification.md#621-聊天文本在借用队列前后怎么读)，Windows 仍有受控差异。同步检查[玩家分派输出](06-verification.md#622-玩家分派的输出与断开状态)。
   - **同局重播**。〔观测〕[验证 §623–628](06-verification.md#623-同一线程的建表次序)从客户端建表追到首次读档。修改订阅或绘制时要查实际调用顺序。改轨迹时分别查服务器、实况和读档，三者末点可各差一点，挖洞结果仍相同。
   - **函数事件**。〔观测〕修改 35 至 38 的分派或管理器时，分别核对[来件文本释放](06-verification.md#614-函数文本入站后的释放顺序)、[重发端点](06-verification.md#616-轨迹端点与旧记录的替换)、[同批与跨刻的确认次数](06-verification.md#617-分批接收轨迹时的待机环)和[暂停与追帧](06-verification.md#618-同一组提交在暂停和追帧时的显示)。
   - **玩家与队伍**。〔观测〕[验证 §605–608](06-verification.md#605-玩家和队伍的订阅与研究接口)区分实际订阅和测试投影。非空环形队列刷新保留原事件，暂存副本在消费后释放。Android 新优化布局另查节点分开保存和网格加载器的重载。
   - **事件入队**。〔观测〕[验证 §591–592](06-verification.md#591-收到玩家移除和聊天通知时读哪些字段)核对 5、13、14、71 的读取时点、借用冲突位置和 11 换队后的级联。14 与 71 在五份原件上对应不同源码行。不要把收到 14 等同于已删除映射。
   - **客户端构造**。〔观测〕[验证 §590](06-verification.md#590-客户端构造期间谁持有玩家配置)在非空配置下检查订阅期间的计数、借用字与持有者。调整装配顺序时一起复跑，旧版的返回计数也相同。
   - **姓名和段位**。〔观测〕[验证 §587–588](06-verification.md#587-姓名和段位从远端事件到本地队列)区分分派归属、表和通知的分配及借用次序。五份原件在姓名下行时会重读长度。[分派拆分后](06-verification.md#950-分派后的字符串聊天和历史写入)五份玩家库也分两次读，Android 两份仍先读容量。旧构建提前读完，单改优化级别也会出现其他顺序。跟进 [C-39](CONFLICTS.md) 时须并查[成功移交和冲突清理](06-verification.md#595-姓名与外观的正常移交和借用失败清理)。[Android 上行 59](06-verification.md#689-android-姓名与外观的借用失败清理) 需分辨编号和长度谁先读。人工改写未证明实战截名。
   - **房间和按钮**。〔观测〕[验证 §580–586](06-verification.md#580-房间模式请求和下行通知)覆盖模式请求、下行重复通知、两代 ARM64 调度、旧式符号的模块归属与房间按钮。`setup_button_slots.py` 检查的是 8 张虚表的 16 个入口，旧库需传对应的 `--source-dir`。检查普通按钮回调时，要区分通道发送、后端开火和客户端入队。
   - **电脑玩家派发和收件**。〔观测〕[验证 §553–554](06-verification.md#553-电脑玩家在同一回合两次查找士兵)分开核对开始时的两次士兵查询、启动清理与收件时的玩家号。前后两个读取探针用 `c21d8e58` 做旧库对照。启动清理另用 1.96.0 v0，`--split` 只供独立的实验变体。
   - **时钟与回合判定**。〔观测〕[验证 §547–549](06-verification.md#547-从取整估计到实际派发的时点)区分抓包估算、服务端读数和回放投递。`turn_membership.py` 的 `--previous` 对应 `8c11ce76`，`turn_shape.py` 另取 1.96.0 v0 整库。两处判定短路不代表各编译器分配相同的栈槽。
   - **回放、队伍和坐标轴**。〔观测〕[验证 §540–542](06-verification.md#540-回放相邻时间戳与发射历史)核对 8 对相邻 tick 回退和 7 份历史投影。登记、行动者查询和网格提交已按取值次序修订。Android 连接标签的判零、Rust 1.99.1 的粗线展开仍与原件有别。复跑命令见 §542.1。
   - **回放读取与比较**。[验证 §561–562](06-verification.md#561-回放报错时怎样写出期望类型)分开检查错误分支、期望值、数组字段和嵌套枚举。原件能忽略的额外外层键仍会触发研究工具的严格检查。
   - **回放检查点**。〔观测〕[验证 §537](06-verification.md#537-回放检查点的末项与精确命中)核对文件末项一次读取和命中分流。`checkpoint_build.py` 的 `--reload` 用于 `7c25a29d` 的普通、录像及 Android 库，旧 1.96 v0 已单读。`replay_seek_pair.py` 的 `--previous` 对应四份旧库。
   - **玩家外观**。〔观测〕[验证 §536](06-verification.md#536-外观按钮在进入设置方法前复制字符串) 区分按钮复制与设置方法内复制。`profile_selection_pair.py` 和 `android_selection_pair.py` 的 `--previous` 接受 `a06087f5` 的切片传参，`--player` 要求进入设置方法时已有自有串。档案读写、改名和弱回调见[验证 §551–552](06-verification.md#551-玩家档案从哪里取得文件)。读写检查用 `8c11ce76` 作外部文件反例，该版已经传自有串。
   - **对局面板与曲线**。〔观测〕[验证 §503–505](06-verification.md#503-曲线揭示时的起始刻和颜色)覆盖时刻与 RGB 的实参宽度、历史行的释放顺序、播放和暂停图标的独立借用。`panel_icon_loans.py` 的 `--previous` 对应 `82206c94`。第 366 到 526 行仍无直接定位。
   - **音频退出**。〔观测〕[验证 §500–502](06-verification.md#500-轨迹嗡鸣交给引擎时的资源引用)区分游戏侧 PCM、生成器与混音中的播放对象。标识改变、返回速率为零、换算步长为零要分别计数。C-34 首次高位步长仍缺当时的输入。
   - **服务器与关卡**。〔观测〕[验证 §493–499](06-verification.md#493-服务端连接处理器的两次独占借用)记录监听器、电脑玩家五次提交、生成位置和回合重置时的借用。标作旧库的标签因批次而异，跳过投票的 16 票以上输入只用于区分读取范围。
   - **实体与曲线绘制**。见[验证 §486–492](06-verification.md#486-实体的三层贴图与关闭名字时的标签)。`entity_hidden_label.py` 与 `panel_borrow_sites.py` 的 `--previous` 对应 `6818bffa`。`entity_id_width.py` 的 `--previous` 和 `ring_triangle_boundary.py` 的 `--inline` 对应 `349cc4e8`。在内联曲线更新时须一起核对路径、长度、颜色和淡出实参。
   - **开火队列与路径截断**。见[验证 §477–485](06-verification.md#477-发射时先借队列还是先读编号)。区分障碍点标记、按射手编号应用截断和复制末点的时机。同号路径是合成区分例，常规房间的可达性仍未知。
   - **大厅目录与人数**。〔观测〕[验证 §475–476](06-verification.md#475-房间行何时读取人数)区分文字相同与读取时点。`vbox_text.py` 的 `--previous` 要求旧库在分配前读取人数，`--player` 要求写好两个前导空格后再读。改写只发生在模拟数据中。
   - **输入与回放行**。〔观测〕[验证 §470–474](06-verification.md#470-函数输入和偏移标签的文字实参)覆盖函数输入和偏移、实体名与回放行的实参和释放。1.96 的两项绘制要先核时钟空值。第八关爆炸三角形已有双端样例，实录首次报错仍缺现场，见 C-35。
   - **标签与聊天**。〔观测〕[验证 §467–469](06-verification.md#467-计时标签的三条路径)覆盖三种计时标签、名字输入、商店按钮和房间聊天。仅凭显示文字相同无法确定 setter 的实参类型和字符串何时释放。用旧库作反例时，计时传 `--previous`，聊天和展示页生命周期用 `--previous-gstrings`。
   - **建关与安装**。〔观测〕[验证 §460–466](06-verification.md#460-开始关卡时取出关卡名和后端)核对关卡键、房主和客户端换槽、等待、控制消息与回放启动。§459 提前取长度的反例在新六份库中均未再出现。当前 Linux 玩家库按[§812](06-verification.md#812-选关与建房在按钮分派内取得后端)用 `level_player_loans.py --check --negative --dispatch --paired` 和 `level_key_sites.py --check --negative --dispatch`，等待另按[§813](06-verification.md#813-建关等待的调用约定和注册表)要求独立入口。旧库没有该入口时保留跳过说明。无窗口进程退出仍见 C-34。
   - **队列和字段寿命**。〔观测〕[验证 §454–459](06-verification.md#454-本机玩家收到资料请求前后的队列和引用)分别跟踪本机资料、房间行、轮转、回放页面和录制器。优化库中即使所有字段偏移与文件内容均相同，声明顺序也可能改变最后一个引用的释放时机。选关名长度提前读取的普通库反例单列在 §459，须与原件和后续构建分开验。
   - **补发与移除**。〔观测〕[验证 §449–452](06-verification.md#449-新连接补发时何时读取表项)覆盖新连接补发读取时机，以及编号按值传递后栈键的使用。保留普通与录像两份库。录像的三次外观比较可直接用寄存器，普通库的靶子处理器可能内联。只核对消息和剩余表项会遗漏借用与清理差异。
   - **回放里的机器人**。〔观测〕[验证 §427–429](06-verification.md#427-电脑玩家管理器的三个订阅和线程闭包)区分有订阅、进入回合方法和实际准备启动搜索。不要靠皮肤判定本地电脑玩家。复查跳转要分普通与录像版布局，双房记录另比重复死亡确认与灰烬顺序。
   - **机器人工作线程**。〔观测〕[验证 §283–285](06-verification.md#283-机器人启动通道与收件顺序)覆盖查询与任务回收、正态采样的句柄复用、计时顺序及房间快照写入。[验证 §433–436](06-verification.md#433-机器人线程的实参与移除时机)补核线程分参、移除时序、两种搜索读锁、扩容和收件。微分位置读取发生在时间检查之后。[验证 §509–510](06-verification.md#509-linux-原版从机器人求解返回到关闭扩展)观察到 Linux 原版在已完成求解时的线程退出与扩展关闭。仍有线程在运行的卸载时序未知，复原端保护须单列。调查 C-28 时分开核对两房的连接取号、原版取号摘要和通知，配对通过后仍要比历史记录。C-29 另比下一回合清空输入和开火的先后。见[两次本地房间顺序差异](06-verification.md#290-两次本地房间顺序差异)。
   - **随机词元与回放记录**。〔观测〕[验证 §438–442](06-verification.md#438-随机词元和切点由谁取样)区分取句柄与实际耗字、选分支与片段析构、下行分批与 Tick 订阅次序。比较录制时应另记死亡确认到达的刻和士兵表遍历顺序，勿给历史样本指定未经记录的调度。Android 的构造分支和借用别名、Linux 的计时器和压缩内联也在此处。
   - **函数历史**。〔观测〕[验证 §443–448](06-verification.md#443-函数历史从事件取出士兵编号的时点)从士兵编号读取查到面板写入与析构。检查标签前后要记录文本的实际类型、类型检查点和释放位置。另含输入框清空和延迟刷新、生命表收集实例和线程结果清理。
   - **模块注册和查询**。〔观测〕四端注册与替换的引用顺序、Linux 194 处弱查询的失败位置、房间快照跨锁句柄和状态机的 78 处查询见[验证 §280–282](06-verification.md#280-模块查询的失败位置)。比较引用时应观察构造、替换和回调期间，仅查返回值会遗漏差异。
   - **界面订阅**。〔观测〕[验证 §305–306](06-verification.md#305-界面回调先装箱再向后端取号)区分持久登记键与队列内的代理编号。先在调用方装箱，重建客户端时逐项重装代理。核对是否安装成功直接查表和投递结果。
   - **事件借用**。〔观测〕[验证 §299–302](06-verification.md#299-状态管理器的事件发布位置)区分状态机 17 组借用、玩家移除时编译器合并的相邻读借用、队伍与配色各自的写表顺序、回调追加事件与队列扩容。先比较计数写入和调用点，再解释逻辑持有范围。
   - **根节点命令与导出**。〔观测〕[验证 §420–422](06-verification.md#420-轮询后端与写回断线状态)记录状态轮询、目录连接清空、选关键、日志与取图。断线片段探针把普通库传给 `--player`，录像库传给 `--video`，两种后端偏移不同。[验证 §506–508](06-verification.md#506-截图和录像在谁持有路径时生成反馈)另查保存时的路径复制、面板借用和到期时间。验证加时位置须加 `--split-deadlines`，并保持普通库和录像库分组。
   - **回放视频**。〔观测〕[验证 §601–604](06-verification.md#601-录像每帧的像素移交与补边)覆盖启动宽高、逐帧像素移交、补边、封装后的复制与写入顺序。`--player` 指定新录像库，`--previous` 指定旧借用接口。Android 写入器另按 ARM64 机器码离线执行。[Waydroid 保存片段](06-verification.md#612-waydroid-从回放列表到片段文件)检查应用内文件与清理，Linux [同尺寸对照](06-verification.md#613-样本数与画面内容)检查编码调用和解码计数。
   - **录像读写**。〔观测〕[验证 §298](06-verification.md#298-录制器的状态和保存顺序)核对清空时的旧状态、存储与关闭次序及整库读写。[§409–412](06-verification.md#409-事件中的正指数与带符号零)补齐报文正指数、回放文件释放后才交出事件向量的顺序，以及跨工具链的全库重写。旧库提前交接须显式传 `--previous`。换工具链先复查末状态空值和释放尺寸。[§414–418](06-verification.md#414-录像器在追加后读取哪个事件)补查事件回读、存盘路径、乱序末条和各架构的 `crc32fast`。事件与路径两项的 `--previous` 取 `9d8211e3`，压缩指令检查用 rustc 1.96.0。文件接口故障为注入实验，实际设备的出错及异常路径仍待验证。
   - **集合元素与调用顺序**。〔观测〕[验证 §423–426](06-verification.md#423-函数轨迹的元素类型与所有权)核对函数点、障碍中心与半径、聊天嵌套元组。Linux 的字段偏移相同仍可有不同类型和读取时机。复查时对比具名实例、实际指令及替换坐标后的结果。1.96 的旧式符号、v0 构建与 1.99.1 分开记录。Android 的存档写入可内联到 `finish_write`，须追到引擎方法边界。
   - **节点与绘制**。〔观测〕[验证 §294–297](06-verification.md#294-四种节点查询与玩家页缺失分支)核对四个泛型查询、行与标签替换、特效分帧、棋盘句柄和纹理回读。查新增路径时区分静态展开和实际调用。自然计时的总步数会变，按帧复核使用受控时钟。
   - **文件内顺序**。五份 2.0.60 映像各查 84 对跨度相交和 2 对不相交的逆序入口。新增两对[客户端请求](06-verification.md#957-windows-状态读取与三个共用查询的请求)共用两个查询位置，按各自入队位置排。最早核对的 [31 对入口](06-verification.md#164-用调用点核对行号跨度重叠的入口)可按调用者、符号和回调槽复查。[验证 §511–512](06-verification.md#511-相邻位置组之间可能还有其他函数的定位行)区分组间跨度与连续无锚段。正对照缺失时终止顺序报告。重算 `file_structure.tsv` 后用 `.reference/venv/bin/python re/tools/method_boundaries.py --check` 核对。[退房回调](06-verification.md#9253-为什么退房回调多出八对逆序)新增 8 对，[入房回调](06-verification.md#9263-入房回调与状态通知的共同行)新增 21 对，各有 1 对相邻。排除首行或复原位置并列后，相邻逆序共 10 对，9 对跨度重叠，其中包括[移除回调](06-verification.md#952-移除通知和清理操作的行号跨度)与封禁处理。另 1 对见[远端分派和房主判断](06-verification.md#949-两张分派表和房主判断的源码顺序)。入房有 4 对还共用状态通知的 `256:26` 行列，不能单凭最早一行调整方法排列。原有 6 对对应的[房间行](06-verification.md#158-准备页玩家行的四条刷新路径)、[实体](06-verification.md#159-实体贴图创建与布局的顺序)、[外观](06-verification.md#160-名字编辑与外观预览)、[棋盘](06-verification.md#161-棋盘绘制与新曲线的第一帧)、[战役](06-verification.md#162-进入准备状态时的调用顺序)和[大厅返回](06-verification.md#163-房主回到大厅后的广播记录)均有对应的实机检查。
   - 档案与外观按钮改动须同时复核[验证 §362](06-verification.md#362-档案字符串和文件的生存期)、[§363](06-verification.md#363-外观按钮的借用和点击顺序)和[§374–375](06-verification.md#374-外观控件的类型和子节点数组)。最终存档和画面相同也可能掩盖释放、借用与回调注册次序差异。
   - **绑定环境**。〔观测〕[验证 §376–379](06-verification.md#376-原版绑定的方法表与选项)能离线生成两版接口并对照五份映像。主线程的 −5 已在固定源码上分解。玩家和开发库都固定 `477501f` 并启用延迟加载，首次切换需备齐 Git 缓存。0.5.5 预载的 27 次是历史对照。预载与延迟模式的就绪位不能共用。用 `gdext_layout.py` 先核对布局，再查[内联调用和 ARM64 参数](06-verification.md#400-分开识别绑定来源与优化后的调用边界)。[11 场对照](06-verification.md#403-主线程建表按实际加载的库核对)分别检查预载与延迟组，保留两端启动入口的实测顺序。切换正式依赖还要复核无 `re/` 构建、其他平台与引擎加载。

3. **P3 — 证据冲突**。Windows 11 与 Wine 的同机复跑见[验证 §137](06-verification.md#137-windows-11-与-wine-的同机数值对照)。C-12 已在 Intel 和 AMD 上复现两种 `ln` 舍入和 `037f` 下三条 `pow` 差异，见[验证 §359](06-verification.md#359-两台处理器的-x87-舍入)。继续核对历史机环境和发行版工具链，保留严格归档。C-36 的[取参与错误码](06-verification.md#543-windows-数学函数的取参和错误码)要在同一 DLL 分别验。§544 的直接 `f64` 只验证了私有便携工具链的无录像构建。跨构建定名和回放字段差异见 C-08、C-13。C-10 的 12 类注册入口已按实际写入和派发配对，修改 Godot 宏后按[验证 §140](06-verification.md#140-类注册入口与回调表)复查玩家版。C-06 的显示、选人和碰撞已分开核对，见[验证 §138](06-verification.md#138-缺少生命记录时的显示与命中)。开放状态以[冲突表](CONFLICTS.md)为准。
4. **P4 — 定名与攻略手册**。按 `re/fixtures/function_coverage.tsv` 的现用名称来源和 `re/fixtures/naming_android.tsv` 的逐行裁决复核。179 条是 T87 输入样本，其中已有位置键补名和非游戏符号。攻略手册按[证据索引](guide/README.md)补齐缺失的真机观测。

## 2. 环境与常用复算命令

〔观测〕复查 Linux 数学适配时要分开核对[链接目标](06-verification.md#518-linux-数学调用的链接目标)、[实际调用点](06-verification.md#519-求值与采样分别绑定的数学符号)和[运行时库](06-verification.md#520-更换数学库怎样改变正态采样的耗字数)。2.17 目标在控制实验中可直接用普通数学调用。宿主默认构建仍有差异。`--expect-ln-sign` 验证的是预期失败，不能当作原版等值。

本机外部依赖统一位于 `$PWD/.reference/`（已 gitignore），包含 `cargo-home`、`venv`、`godot`、`game`、`replays/gw2-replays-snapshot`、`steam`（含未 strip 的 Android 2.0.60 `.so`）、`windows`（Windows 2.0.60 `.dll`）、`macos`（[itch.io 双架构库](19-android.md#6-itchio-发行包与-macos-符号)）与 `upstream`。

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
mkdir -p .agent-work

# 1. 单元测试与扩展测试（回归保护，非复原进度）
cargo test --offline
cargo test --offline --features gdext-bindings

# 2. 函数级与模块级覆盖率台账
python3 re/tools/function_coverage.py --stats
python3 re/tools/function_coverage.py --check
python3 re/tools/impl_audit.py --check
python3 re/tools/shared_entries.py --check
COVERAGE_MATRIX_UPSTREAM=$PWD/.reference/upstream \
COVERAGE_MATRIX_PYTHON=$PWD/.reference/venv/bin/python \
python3 re/tools/coverage_matrix.py --check
.reference/venv/bin/python re/tools/boundary_audit.py --check
.reference/venv/bin/python re/tools/global_triage.py --denom-outside --check-ledger
# 修改方法位置后，先按当前 GDExtension 开发库重算 file_structure.tsv
.reference/venv/bin/python re/tools/file_structure.py check --ours-so "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so"
.reference/venv/bin/python re/tools/method_boundaries.py --check

# 3. 文档结构与引用检查
python3 re/tools/check_doc_refs.py
python3 re/tools/check_status.py
python3 re/tools/docsec.py check re/docs/06-verification.md
python3 re/tools/docsec.py check re/docs/16-client.md
python3 re/fixtures/guide_debt_recount.py --check

# 4. 三轴回放行为护栏（必须在冻结语料上运行，三条轴分开汇报）
R=.reference/replays/gw2-replays-snapshot/replays
mkdir -p .agent-work
D=$(mktemp -d .agent-work/axes.XXXXXXXX) || exit 1
cargo run --release --offline -q --example replay_attrib -- --dir "$R" --drive fire  --policy default --json "$D/f.jsonl" --queues "$D/f.queues"
cargo run --release --offline -q --example replay_attrib -- --dir "$R" --drive batch --policy default --json "$D/b.jsonl" --queues "$D/b.queues"
cargo run --release --offline -q --example batch_conv    -- --dir "$R" --policy strict --drive batch --json "$D/c.jsonl" --queues "$D/c.queues"
python3 re/tools/bit_exact_attrib.py --json "$D/f.jsonl" --axis fire --check-baseline --snapshot "$R"
python3 re/tools/bit_exact_attrib.py --json "$D/b.jsonl" --axis batch --check-baseline --snapshot "$R"
python3 re/tools/bit_exact_attrib.py --json "$D/c.jsonl" --axis batch_conv --check-baseline --snapshot "$R"
python3 re/tools/removal_replays.py --check --snapshot "$R" --json "$D"/{f,b,c}.jsonl
python3 re/tools/replay_queue_trace.py --check --snapshot "$R" --json "$D"/{f,b,c}.jsonl --queues "$D"/{f,b,c}.queues

# 已提交的候选也可在干净工作树按以下方式复跑合并检查。
# 这里仅检查最近一笔，验收报告另阅。换分支时指定实际基线、目标和报告。
# 显式 --axes 子集、没有 --run-tests 的静态检查均不能代替完整三轴。
.reference/venv/bin/python re/tools/merge_check.py --base HEAD^ --cg HEAD --no-report \
  --run-tests --snapshot "$R" --workdir "$D/merge"

# 5. 客户端视觉帧对拍（回放流必须带 --seed-replays）
cargo build --offline --features gdext-bindings && cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/
# frame_capture.py 自行启动 Xvfb。这里使用空闲的 :81，桌面抗锯齿验证另见 re/docs/06-verification.md §45。
for S in original ours; do
  .reference/venv/bin/python re/tools/frame_capture.py --side "$S" --flow replay --seed-replays \
    --stop-plan re/fixtures/frame_capture_freeze_plan.txt --out .agent-work/cap_$S --display-num 81
done
# 停帧需要 Frida。下方的像素对比使用已安装 NumPy 与 Pillow 的系统 Python。
python3 re/tools/frame_diff.py --orig .agent-work/cap_original --mine .agent-work/cap_ours \
  --screens replay_play,replay_end --out .agent-work/frame_diff.tsv

# 6. 本地全量检查（归档布局、回环目录与双端对照、负对照、三轴回放）
.reference/venv/bin/python re/tools/self_audit.py --mode full --auto-unshare --json-out .agent-work/self_audit_full.json --md-out .agent-work/self_audit_full.md
```

## 3. 已验证关闭的方向（避免重复试错）

下列假设均已通过实验证伪或已有定论，后续无需再投入时间：

| 假设 / 方向 | 结论 | 关键证据 |
|---|---|---|
| “回放对不上是因为旧版本录制” | 否 | 当前版本新录的 bot-vs-bot 局出现完全相同的 1 ulp 偏差；unicorn 直调原版 `.so` 的输出与我方一致。 |
| “旧扫描证明离线复算至多命中 647 批” | 否 | `fixtures/hypothesis_sweep.tsv` 的 647 只适用于当时的候选和驱动。补入实体移除后各轴为 652/1080。见[验证 §64](06-verification.md#64-实体移除与死亡排期)。 |
| “修正常数打印-回代链路引入 1 ulp” | 否 | `corrected_function == function` 在 184/184 DiffEq 批中一致；常数 token 与真机印字 21/21 零 ulp 差。 |
| “1 ulp 出在 AI 开火路径” | 未复现（停查） | 实测 LAN+AI 对局中传入 `0x3c5f70` 的 `&Point` 等于 `start_x`（3/3，0 ulp）；打印级判据无判别力。 |
| “重叠/串发导致整批命中崩溃” | 否 | 89 发交叉命中 0/178；真因是同批更早爆炸的洞已写入掩膜且 `end_x` 早一个采样点。 |
| “为结构指纹补充间接调用图/调权可破 80%” | 否（边际为 0） | 间接调用边将单特征判别力提至 +0.696，但叠加后留出半未涨（78.2→77.0）；3,000 组网格搜索仅比 24 组多 3 例。瓶颈是缺少锚点而非特征权重。 |
| “用调用图角色推断或全局序列对齐定名” | 否 | 角色推断正对照 40.5% 低于基线 44.3%；全局序列对齐仅 4/344 (1.16%)。顺序轴仅在近孪生族内有效（84%），可与结构指纹互补。 |
| “换证据类型（crash 栈 / 关卡表 / 截图）突破命名瓶颈” | 否 | crash 栈构建无符号；关卡表覆盖率极度偏斜仅能作锚；仓库无通用标注帧。 |
| “视觉三屏差异来自引擎版本或部署形态” | 否 | 2×2 因子对照中仅换引擎或部署形态均为 0 px 差异，差异完全来自我方 UI 实现。 |
| “原版弹道用 `draw_*` 绘图原语绘制” | 否 | 弹道通过 `Line2D::add_point`（GOT `0x9bbf98`，唯一引用 `0x498f6e`）逐点追加，线宽 `f32 = 0.125`。 |
| “回放播放时钟是浮点累加器” | 否 | `GraphwarTickHandler` 每 tick 加 16,666,666 ns。冻结时刻的 `nanos == 1e9` 表示**未暂停**，其余合法纳秒值表示已暂停，见[验证 §31](06-verification.md#31-回放播放与检查点)。 |
| “掩膜每帧重建 / 持有者未知” | 否 | 由 `GraphwarObstacleManager` 偏移 `+0x18` 的 `Arc<Mutex<...>>` 持有（长度 `600,000`），仅开局建一次，随后按事件增量更新。 |
| “存在独立的远程服务端段位算法” | 否（实际即本地战役进度） | `rank_manager` 仅作存储转发，但 `GraphwarLocalPlayerManager::handle_player_info`（`0x51a408..0x51a451`）直接调 `0x418170`（`GraphwarCampaignControl::get_current_level()` 读 `user://campaign.save`）发出 `RankRequest`(66) = `Some(level.unwrap_or(0))`，服务端 `0x3dee00` 仅校验归属后广播 `RankInfo`(67)，`GraphwarSetupControl::update_rank`（`0x4c2140`）显示 `res://ranks/rank_<n>.svg`。 |

## 4. 两把验证尺子

两种验证口径需要分别报告。回放分母与缺输入反例见[验证 §538](06-verification.md#538-回放验收实际读到了哪些输入)。`replay_parity_inputs.py --check` 先核冻结摘要。内部两路径相符只作回归，忽略或没有读到的样本不计为通过。

1. **单元级机器码对拍**（我方提供输入，直接用 unicorn 运行原版机器码比对输出）：没有理论天花板。目前求值器 372/372、采样器 224 条夹具（Normal/ODE 各 112 条）均已实现逐位相等。
2. **离线回放端到端复现**。先看[验证 §65](06-verification.md#65-房间终点与录像终点)和 [C-13](CONFLICTS.md)。房间广播的端点、解码后的爆炸坐标和录制端重算出的末点可各不相同。用[结算前输入](06-verification.md#165-在结算之前预测录像字段)单独预测，唯一候选 1010/1080，按坐标支持数加权 1032/1080。加权新增 25 批、丢失 3 批，同一局贡献 13 批新增命中。另按文件顺序引入已结束的历史爆炸坐标，[前窗筛选](06-verification.md#286-用前一窗口的爆炸坐标筛选开局分支)增加 22 批、丢失 0 批，达到 1054/1080，全中仍为 257/282 局。[固定整局对照](06-verification.md#726-整局固定房主和接收端的数学库)在 282 局逐局取得非空交集。续跑[三轴排期](06-verification.md#739-三轴排期与首次通知)时给每轴新的输出路径，再对照[延迟记录](06-verification.md#740-结算前预测与完整延迟记录)。继续逐局查 275 个有重复的完整计分窗口，跨窗固定订阅顺序，保留截尾和夹有其他事件的窗口。不要按已知效果挑选坐标、平台或逐批切换数学库来报告预测分数。

> **红线**：运行时抓到的真机数据只能作为双方的**共同输入**来比对输出，严禁把抓到的原版输出直接塞回计算过程充当断言。

## 5. 开发与合并常见陷阱

1. **地址空间**：仓库文档与工具输出一律使用 **ELF vaddr（= RVA）**，frida 下断为 `base + RVA`。Ghidra/REA 反编译文本中的 `FUN_` / `_DAT_` 地址等于 `vaddr + 0x100000`，换回本仓库地址时减去 `0x100000`。
2. **函数指针与 GOT 槽**：gdext 引擎调用与大量回调走 GOT 槽间接调用（`call *0x…(%rip)`），仅扫 `call rel32` 会严重漏报。凡给出“零调用/无写入者”的负结论，必须先用已知阳性槽（如 `0x9bac98`）验证扫描器有效。
3. **静默不生效的三处陷阱**：
   - 增删 `.gd` / `.gdextension` 后未执行 `godot --headless --path client --import`；
   - `cargo build` 后未将新的 `libgw2_rebuild.so` 复制覆盖到 `client/`；
   - 仓库根残留旧的 `target/debug/examples/serve_match`。
4. **worktree 隔离**：每棵 worktree 必须使用独立的 `CARGO_TARGET_DIR`，共用会导致增量编译静默跳过或测试计数漂移。
5. **五份派生台账随 `src/` 同步更新**：修改 `src/` 后必须在同分支重跑 `re/tools/coverage_matrix.py`、`re/tools/function_coverage.py`、`re/tools/global_triage.py --denom-outside`、`re/tools/impl_audit.py` 与 `re/tools/shared_entries.py --write`，勿手动编辑派生文件。 若文件映射有变，在矩阵与函数覆盖之间运行 `.reference/venv/bin/python re/tools/boundary_audit.py`。核对方法见[§722](06-verification.md#722-文件映射和函数边界校验)。
6. **严禁在 `src/` 注释中写裸地址**：`re/tools/function_coverage.py` 现统一读取外部台账 `re/fixtures/addr_pins.tsv` 作为 `pin=addr` 锚点（不再从 `src/` 注释抓取裸地址）；按 `AGENTS.md` §1.5，`src/*.rs` 仅保留简洁英文注释，地址归属统一登记至 `re/fixtures/addr_pins.tsv`，并在改完后检查生成物 diff。
7. **冻结语料只读**：`.reference/replays/gw2-replays-snapshot/replays`（401 份回放 + `MANIFEST.tsv` + `SHA256SUMS`）严禁混入新样本；新录制样本统一另放临时目录。
8. **临时产物与 `/tmp`**：`.agent-work/` 为可丢弃临时工作区，文档中不得引用其中的路径作为长期证据；跨命令文件不要放在逐命令隔离的 `/tmp`。
9. **提交前校验**：修改 `src/` 后需同步重跑五份派生台账与文档引用校验，确保无悬空引用与未同步台账（详见 `AGENTS.md` §5）。
10. **合并审查范围**。合入前固定 `git merge-base master gemini` 的结果并传给 `self_audit.py --base`。合入后两分支可能同指一个提交，重放应使用保存的起点。只有逐项审阅过的受保护路径才传 `--allow`，每个路径单列一次。首次迁移的范围见 [整分支复核](06-verification.md) §155。
