# 02 · 模块地图与符号归属

本文档汇总原版 `libgraphwarrust.so` 的模块划分、GDExtension 类清单、`GraphwarModuleContainer` 容器结构、与本仓库 `src/` 的文件级对照、跨构建符号匹配结论，以及当前尚未定位的地址悬案。

> - **机器可读权威矩阵**：全部 82 个模块的逐行归属、锚点数与状态由 `tools/coverage_matrix.py` 自动维护，见 [coverage-matrix.tsv](coverage-matrix.tsv) 与 [149-coverage-matrix.md](149-coverage-matrix.md)。
> - **逐项指认与命名**。`fixtures/name_to_addr.tsv`、`fixtures/name_to_addr_v2.tsv` 记录符号映射，同一地址可有多条记录。按 Linux 起点查当前采用的名字来源与实现分档，请看 `fixtures/function_coverage.tsv`。T87 补名输入与结果见 `fixtures/naming_android.tsv`。
> - **地址约定**：本文一律使用 **ELF 虚拟地址（vaddr / RVA）**；Ghidra/REA 反编译地址等于 `vaddr + 0x100000`。

## 1. 模块分母与函数边界基准

- **模块总数：82 个**（以未 strip 的 Android 2.0.60 `.symtab` 中出现的 `graphwarrust::<module>::` 路径为基准）：
  - **66 个 `scope=graphwar` 模块**均有同名 `src/*.rs` 文件，包含仅凭静态对象定位的 `graphwar_id_maker`。另有 `time_probe` 计入 `other`。
  - **16 个 `scope=other` 模块**（不含 `graphwar_` 前缀的 crate 内模块，如 `math_function`、`entity_drawer`、`effect_drawer`、`axis_drawer`、`player_showcase`、`polish_notation_converter`、`function_history_recorder`、`function_randomizer`、`button_manager`、`weak_caller`、`time_probe` 等）。
  - 注意：`src/parser.rs`、`src/uts46.rs`、`src/zio.rs`、`src/time.rs`、`src/socket.rs` 等属于第三方依赖 crate，不计入原版游戏模块。
- **函数边界基准**：以 Ghidra 识别的 **13,503** 个函数为准，其中 **13,263** 个位于 `.text`。早期基于 `.eh_frame` 导出的 13,430 条记录因 `0x3b` datarel 编码解析错误，与真实指令边界严重错位，已完全废弃。
- **Location 归属覆盖面**：通过对 `.data.rel.ro` 中 `R_X86_64_RELATIVE` 重定位的 `panic::Location` 结构体做 `(ptr, len, line, col)` 自校验，全库共识别 **2,042** 个锚点，可归属 **527 / 13,263（4.0%）** 个 `.text` 函数。采样器 `0x3c2530` 不含项目行号引用。求值器 `0x4eb9d0` 的引用在 `0x4ebbce`，归入 Ghidra 尾段 `0x4ebb68`，完整 FDE 内确有错误分支。见 [149 §1.4](149-coverage-matrix.md#14-自校验与分段边界)。

〔观测〕[文件名引用表](../fixtures/module_map.tsv)按 Ghidra 起点保留跨文件重叠。Linux 2.0.60 中，2,562 次指令引用指向 2,042 个合格的 Location 首址，另有 6 次直接引用带行号的源码字面量。69 个文件名共 643 组文件与起点的对应关系，去重得到 527 个起点。其中 [graphwar_ 清单](../fixtures/module_funcs.tsv)含 56 个文件、544 组关系、441 个不同起点。按 `.reference/venv/bin/python re/tools/module_map.py --check` 复算。`max_line` 只统计字面量的 `:行号` 后缀。

〔观测〕旧脚本没有找到精确引用时，改查从源码字面量首址起的半开区间 `[addr, addr + 24)`。22 处命中涉及 18 个文件名、29 条 `lea`，目标全在文件名末尾的 NUL 之后。例如 `0x8d0a4e` 取 `0x1a77f0` 的 `print_error_with_message`，与 `0x1a77dc` 的 `src/borrow_state.rs` 相差 20 字节。已移除该回退。上面的模块分母和 Location 归属不受影响。

## 2. 按功能域划分的模块总览

| 功能域 | 代表模块 | 核心已知入口（ELF vaddr） |
|---|---|---|
| **数学与弹道核心** | `math_function`、`polish_notation_converter`、`graphwar_path_calculator`、`graphwar_shot_calculator`、`graphwar_function_manager`、`graphwar_function_input` | 解析 `0x4ed670`、求值 `0x4eb9d0`、常量折叠 `0x4ebbe0`、`to_text` `0x4ec160`、采样 `0x3c2530`、开火结算 `0x3c2bc0`、修正常数 `0x3c5c50`/`0x3c5f70` |
| **场景、坐标与绘制** | `graphwar_root_node`、`graphwar_plane`、`graphwar_plane_pos_manager`、`graphwar_draw_util`、`entity_drawer`、`effect_drawer`、`axis_drawer`、`function_drawer`、`player_showcase`、`graphwar_graphics_manager`、`graphwar_texture_loader` | `GraphwarPlane::draw` `0x4b5df0`、坐标换算 `0x4be3e0`、`EntityDrawer::draw` `0x4b2890`、`AxisDrawer::draw` `0x4e05b0`、`EffectDrawer::draw` `0x4e1520` |
| **对战流程与规则** | `graphwar_game_state_manager`、`graphwar_turn_manager`、`graphwar_mode_manager`、`graphwar_team_manager`、`graphwar_player_manager`、`graphwar_local_player_manager`、`graphwar_soldier_manager`、`graphwar_life_manager`、`graphwar_target_manager`、`graphwar_obstacle_manager`、`graphwar_level_manager`、`graphwar_level_generator` | 回合末判定 `0x4759f0`、存活队伍统计 `0x473520`、造靶子 `0x46f310`、障碍光栅化 `0x3f11e0`、点测 `0x3f15b0`、关卡散布 `0x3f1e50` |
| **AI 进化** | `graphwar_computer_player_manager`、`graphwar_function_evolutionator`、`math_function::FunctionRandomizer` | 评分核心 `0x51a750`、Normal 进化 `0x51b440`、ODE 爬山 `0x51d080`、难度分档 `0x3e3d75` |
| **网络与联机** | `graphwar_event`、`graphwar_event_handler`、`graphwar_remote_event_handler`、`graphwar_event_queue`、`graphwar_game_server`、`graphwar_game_client`、`graphwar_server_broker_handler`、`graphwar_server_connection_handler`、`graphwar_client_connection_handler`、`graphwar_lan_broadcaster_v6`、`graphwar_lan_vbox`、`graphwar_backend`、`graphwar_stream_buffer`、`graphwar_ban_list`、`graphwar_version` | 订阅分派 `0x3d38f0`（GOT `0x9bac88`）、事件入队 `0x3d3530`（GOT `0x9bac80`）、客户端事件装配 `0x517690`、客户端 `process` `0x518400`、服务端线程 `0x4500c0` |
| **界面控制与外围** | `graphwar_play_screen_control`、`graphwar_player_screen_control`、`graphwar_setup_control`、`graphwar_lobby_control`、`graphwar_campaign_control`、`graphwar_replay_control`、`graphwar_replay_player`、`graphwar_replay_reader`、`graphwar_button`、`graphwar_long_press_animation`、`button_manager`、`graphwar_audio_control`、`graphwar_name_manager`、`graphwar_color_manager`、`graphwar_rank_manager`、`graphwar_tick_handler`、`graphwar_game_recorder`、`graphwar_video_writer`、`graphwar_ad_switch`、`graphwar_crash_reporter`、`graphwar_logger`、`graphwar_nodes`、`graphwar_module_container`、`function_history_recorder`、`weak_caller` | 根节点命令总线 `0x3b0830`、状态机 `0x3a5760`、广告闸门 `0x3af850`、关卡预览表构造 `0x4ad380` 与查表 `0x4a51c0`、存档读写 `0x418170`/`0x4183b0`、`RankManager::set_rank` `0x455090` |

> 〔观测〕`graphwar_backend.rs` 负责客户端、回放、内嵌服务端、LAN 和 Broker。Android 2.0.60 的 `.symtab` 中有 18 个同名类型方法，另有 1 个订阅闭包。表中的 19 包括该闭包。`button_pressed` 和本地、远端两个启动方法的内联 Location 落在 `graphwar_game_client.rs`，实现按方法属主归回后端。复跑见[验证 §33](06-verification.md#33-后端订阅与客户端替换)。广告开关属于 `graphwar_ad_switch.rs`。

## 3. 原版 12 个 GDExtension 类

`.rodata` 中 `graphwarrust::<module>::<Type>` 形态的类型名清单（位于 `0x1bfe9c`、`0x1c1854`、`0x1c1ef8` 三处，内容完全一致）证实原版动态库仅向 Godot 注册了 **12 个 GDExtension 类**（观测）：

| # | 类名 | 所属模块 | 角色说明 |
|---|---|---|---|
| 1 | `PlayerShowcase` | `player_showcase.rs` | 角色外观预览控件 |
| 2 | `EntityDrawer` | `entity_drawer.rs` | 士兵/靶子贴图子节点、准备圈与箭头绘制 |
| 3 | `GraphwarRootNode` | `graphwar_root_node.rs` | 主场景根节点、屏表、命令总线与全局状态机 |
| 4 | `GraphwarPlane` | `graphwar_plane.rs` | 棋盘平面节点、坐标变换与局部障碍刷新 |
| 5 | `AxisDrawer` | `axis_drawer.rs` | 坐标轴与网格绘制 |
| 6 | `GraphwarSetupControl` | `graphwar_setup_control.rs` | 对局设置屏控制器（四格模式、玩家条目、士兵槽） |
| 7 | `GraphwarLongPressAnimation` | `graphwar_long_press_animation.rs` | 长按进度弧动画控件 |
| 8 | `GraphwarButton` | `graphwar_button.rs` | 带 `input_text` 命令键与长按状态机的按钮控件 |
| 9 | `GraphwarFunctionInput` | `graphwar_function_input.rs` | 函数输入框（`LineEdit` 子类，去空格、字符折叠、字号自适应） |
| 10 | `GraphwarAdSwitch` | `graphwar_ad_switch.rs` | 广告开关门面（`are_ads_enabled`、`get_ad_unit_id`） |
| 11 | `EffectDrawer` | `effect_drawer.rs` | 爆炸/死亡/火花粒子特效绘制节点 |
| 12 | `GraphwarLanVBox` | `graphwar_lan_vbox.rs` | 局域网与公网房间列表容器 |

其余 70 个模块均不作为 Godot 类注册，而是普通的 Rust 模块或由容器管理的内部管理器。

## 4. `GraphwarModuleContainer` 容器结构

反汇编与跨构建符号表证实，`graphwar_module_container.rs` 并非“按固定偏移持有各 manager 的大结构体”，而是一个 48 字节的泛型类型擦除容器（观测）：

```rust
pub struct GraphwarModuleContainer {
    modules: HashMap<TypeId, Rc<dyn Any>>,
}
```

- **三个泛型方法**：`add_module<T>`、`get_module<T>`、`get_module_wk<T>`。

〔观测〕`get_module_wk<T>` 接受容器的弱引用，成功返回模块的强引用。Linux `0x46ecff` 递增模块 strong，`0x46ed72` 归还借用，`0x46ed7b` 归还临时容器引用。Linux 和 Android 的 68 个入口分别实跑，涵盖替换、失效和类型不符。复核命令见 [06-verification.md](06-verification.md) §11。
- **2.0.60 单态化数量**：共 68 个函数（25 个 `add_module` 位于 `0x4694f0..0x46a3f0`，步长 160 B；23 个 `get_module` 位于 `0x46a490..0x46c430`，步长 368 B；20 个 `get_module_wk` 位于 `0x46c5a0` 起，步长 544 B，全部共享同一 `panic::Location` 锚点 `:30:28`）。
- **装配调用点**：容器本身没有 `init`/`process`，由外部装配：`GraphwarGameClient::new`（`0x517690`）注册 22 个管理器、`game_server_thread`（`0x4500c0`）注册 20 个、`GraphwarBackend::start_*` 各注册 1 个。`GraphwarEventQueue` 不在容器内，独立持有。
- 两侧 22 个客户端管理器的 `size_of::<RefCell<M>>()` 尺寸序列在 arm64 与 x86-64 上逐项一致：`80, 120, 72, 80, 80, 32, 304, 40, 80, 40, 80, 88, 40, 80, 40, 176, 80, 80, 56, 80, 128, 80`（逐槽明细见 [161-manager-gaps.md](161-manager-gaps.md)）。

## 5. `src/` 与 `re/` 双区隔离与剩余模块内收敛项

本仓库实行**复原源码区（`src/`、`client/`）与逆向验证工作区（`re/`）物理隔离**：
- `src/` 根目录下**严格只保留 `lib.rs` 与原版 82 个扁平 `.rs` 模块文件**（1:1 对应 `coverage-matrix.tsv` 中的 82 个模块，零子目录、零非原版文件）；
- 先前暂驻于 `src/` 的离线模拟与编号辅助文件（`game.rs`、`events.rs`、`plane.rs`、`server.rs`、`graphwar_shot_calculator/settle.rs`）已全部迁入 `re/scaffold/`，`src/math_function/to_text.rs` 已按原版单文件边界并回 `src/math_function.rs`；
- Windows x64 DLL 额外保留的 5 个目录服务端模块（`room_server_room_provider`、`server_broker_http_handler`、`server_broker_provider_connection`、`server_broker_room_request_handler`、`server_broker_room_provider_handler`）均隔离于 `re/scaffold/`，不增减 Android 82 模块分母；`server_broker_request_connection.rs` 的客户端半部位于 `src/`，服务端半部分布于 `src/server_broker_request_connection.rs` 与 `re/scaffold/server_broker_room_request_handler.rs`。

原版 82 个模块文件内部早期遗留的离线辅助类型收敛状态如下（Phase 4 Wave 1 已完成四模块剥离）：

| 仓库文件 | 已剥离至 `re/scaffold/` 的离线辅助 | 当前状态与说明 |
|---|---|---|
| `src/graphwar_function_evolutionator.rs` | `SoldierEvolver` / `FunctionSlot` → `re/scaffold/offline_evolution.rs` | 仅保留进化器本体；实时 Bot 由 `src/graphwar_computer_player_manager.rs` 驱动。 |
| `src/graphwar_level_manager.rs` | 早期静态关卡视图与目录表 → `re/scaffold/level_catalog.rs` | 仅保留关卡开局分派、预览表构造与查表（`GraphwarLevelManager::new/get_level_data/setup_level`）。 |
| `src/graphwar_game_state_manager.rs` | 早期 `ShotLifecycle` / `LevelRules` 模型 → `re/scaffold/offline_game_rules.rs` | 仅保留 296 B 实时 `GraphwarGameStateManager` 本体。 |
| `src/player_showcase.rs` | 离线展示模型辅助 → `re/scaffold/player_showcase_model.rs` | 仅保留原版玩家展示控制器本体。 |

> 〔观测〕[文件内顺序表](../fixtures/file_structure.tsv) 以 `panic::Location` 的最早锚点排序。按 S/W 主口径，21 个模块中可比较的 136 个相邻对有 130 对一致。其余 6 对的行号跨度均重叠，能否据此确定源码先后仍未知。[验证 §511–512](06-verification.md#511-相邻位置组之间可能还有其他函数的定位行)将相邻组跨度按文件内的全部定位行另行切分。并列处理和旧数字的差别见[验证 §157](06-verification.md#157-文件内顺序检查的并列与交叠)。

> 〔观测〕[具名方法的跨平台检查](06-verification.md#208-同一类型内的独立行号区间)按同一类型取全部方法对。268 个方法提供 847 对互不重叠的本文件区间，另有 212 对起始行相同或区间重叠。样本和上表取法不同，勿相加。

## 6. 归属表外 12,736 个起点的跨构建匹配结论

Linux `.so` 的 13,263 个 `.text` 起点中，12,736 个未进 527 行项目行号归属表。切段会把行号与入口分开，完整函数仍可能引用项目行号。独立入口与候选的区分见[统计口径](00-status.md#21-函数级进度)。项目已系统评估了多种跨构建匹配方法（工具 `tools/callgraph_fingerprint.py`、`tools/hybrid_names.py`，台账 `fixtures/callgraph_fingerprint.tsv`、`fixtures/hybrid_names.tsv`），核心结论如下：

| 方法 / 维度 | 留出半指标（正对照） | 结论与边界 |
|---|---|---|
| **同 ISA 结构指纹 + 常量 xref**（Linux ↔ Windows 2.0.60） | 历史留出 165 条。预注册 `scal=0.25` 的 top-1 `126/165`（76.4%），top-5 `147/165`（89.1%）。top-1 百分位重采样 95% 区间 `[69.70%, 82.42%]` | 纯结构基线为 `120/165`。历史 [CI 表](../fixtures/fingerprint_ci63.tsv) 中的 `[72.12%, 84.24%]` 属于另测的 `REF`（`scal=0.5`，`129/165`）。历史高置信档精度 95.8% 仅限 72 条，覆盖 43.6%。此方法只产生结构同源候选〔推断〕。 |
| **顺序轴**（编译单元函数相对顺序） | 历史 326 行中，近孪生族内 `37/44`（tier A `28/28`），族外 `31/282`，合计 `68/326` | 与结构指纹盲区互补：近孪生族（如 21 个关卡 setup）用顺序轴 tier A，其余用结构指纹；两轴原表在全库有 202 条冲突（`50a7f6ca` 快照，[当前表](../fixtures/hybrid_names_conflicts.tsv)同址有一项改名）。经前期 199/202（[c08_adjudications.tsv](../fixtures/c08_adjudications.tsv)）及 Campaign v2 Task B3 对最后 3 条第三方入口（`0x52da20`/`0x52fb80`/`0x537c80`，[v2_task_b_review.tsv](../fixtures/v2_task_b_review.tsv)）逐条定型，**202/202 已全部关闭**（见 [CONFLICTS.md](CONFLICTS.md) C-08 与[验证 §228](06-verification.md#228-campaign-v2-全库审计调用图修复与-c-08-收口)）。 |
| **跨 ISA 匹配**（Linux x86-64 ↔ Android arm64） | top-1 `6.5%` | 负结论，跨 ISA 结构指纹不可用。 |
| **调用图角色推断** | `40.5%`（低于平凡基线 `44.3%`） | 负结论，仅作辅助检索提示。 |
| **全局序列对齐**（arm64 顺序 + 体量 → x86） | `4/344 = 1.16%` | 负结论。 |
| **间接调用边与网格调参** | [任务 70 旧表](../fixtures/callgraph_indirect_bench70.tsv) 中 `REF` 为 `129/165`，网格 `PICK` 为 `126/165` | 历史网格选中 `scal=0.25`，该组未启用新增的间接调用项。不能从两者的差距推断指针边本身的效果。 |

〔观测〕Windows 现按 `.pdata` 和每个未覆盖的 COFF 起点建立扫描区间。重算后 Linux 527 行覆盖表不变，另 12,736 行中有 1,196 个首选地址变化。当前 167 条留出中 `scal=0.25` 命中 128 条。十份 DLL 的核对、间接边计数及重跑方法见[验证 §900](06-verification.md#900-windows-展开区间之间还有哪些入口)、[§901](06-verification.md#901-如何避免并行切开一条调用)和[§902](06-verification.md#902-补全起点后有多少候选受影响)。

〔观测〕上述顺序轴读数和 `hybrid_names_eval.tsv` 对应旧留出表。按更正的 [326 个地址](../fixtures/name_to_addr.tsv) 重算，顺序轴族外为 `32/282`，合计 `69/326`。固定混合方案的留出表中，指纹候选和混合候选分别为 `274/326` 和 `290/326`。这是同一组已保存预测在新标签下的得分，和上表的预注册指纹实验口径不同。两处标签订正与复跑见[验证 §259](06-verification.md#259-函数字符串和候选地址的复核)。

> 历史口径说明：早期 `84.2%` 读数因特征 `strs` 泄漏了 `panic::Location` 文件名（正对照 100% 携带、目标集 0% 携带），去泄漏重训后已彻底作废。

## 7. 仍待定位的地址与悬案清单

〔观测〕Android `0x3b5374` 的符号为 `GraphwarShotCalculator::calculate_function`。Linux `0x3c2530` 经 `0x9bac98` 调用，和 Android 的六个求值调用点可以逐项配对，见[验证 §39](06-verification.md#39-轨迹采样与函数修正)。`GraphwarPathCalculator::calculate_paths` 则是关卡生成时使用的连通性检查（Linux `0x467530`）。

下表汇集了此前地址排查中尚未闭环的核心技术悬案（已结案的 `0x3e6830` drop glue、`0x3c2530` 可达性、`0x9baa10 = bcmp`、`0x9bb030 = 0x514b40`、`0x3d38f0 = subscribe_to_event`、`0x554730/750/770` 为第三方 X.509/CRL 代码等不再保留为悬案）：

| 主题 / 地址 | 当前状态 | 裁决证据 / 剩余说明 |
|---|---|---|
| `LevelData` 与开局验收闭包的边界 | 〔观测〕已定位 | 预览值 `+0x30` 存放可选回合上限；`0x4ad380` 构造预览表，`0x466d20` 另用闭包验收布局（见[战役 §7](10-campaign.md)）。 |
| `GraphwarSoldierManager::add_soldier`（arm64 `0x49d2fc` / Win 2.0.60 `0x180120ad0`） | 〔观测〕已结案（Linux x86-64 内联） | macOS 2.0.53/54 存在独立符号，2.0.57/60 与 Linux 2.0.60 x86-64 中均内联进 `GraphwarGameStateManager::add_soldier_to_player`（`0x474a10`）。 |
| `computer_function_thread`（Linux `0x47a300`，Android `0x4afef0`） | 〔观测〕已定位 | 无 `Location`；闭包 `0x438780` 的 `0x438810` 调用，两个模式均执行到原版通道发送（`tools/computer_player_oracle.py`、[13-ai.md](13-ai.md) §4–5）。 |
| `EntityDrawer::draw` 第三弧角度 `[rsp+0x198]` 与三弧/三箭头共绘关系 | 〔逐位〕已结案 | `0x4b2e9d..0x4b2ee0` 预计算 `A0 = tick/120`、`A1 = A0 + 2π/3`（`0x19f9e8`），`[rsp+0x198] = A1 + 2π/3` 供第 3 段弧（`0x4b372f`）使用，`[rsp+0x180] = A0 + 4π/3`（`0x19fbf8`）供第 3 枚三角箭头（`0x4b3108`）使用；三弧绘完后 `0x4b3798..0x4b37dc -> 0x4b2f30` 对本机非 Bot 行动士兵同帧叠加绘制三枚箭头。 |
| Android `0x450744`（324 B，与 `0x4504bc lock`/`0x450600 unlock` 同尺寸） | 〔观测〕已结案 | Android 2.0.60 `.symtab` 直接具名为 `GraphwarPlayerScreenControl::pending`（内购挂起遮罩分支）。 |
| 零锚函数簇（`global_triage.tsv`） | 〔逐位/观测〕`implemented = 559`，`real-missing = 0`，`unknown = 0` | 426 条 `L1-location` 加 130 条 `L6-entry`（128 条 `entry:no-loc`，2 条 `entry:split-loc`）、1 条 `L6-v2-d12`（`entry:no-loc`，见[§232](06-verification.md#232-特效清理与回放倒带)）、1 条 `L6-v2-d34`（`entry:no-loc`，见[§235](06-verification.md#235-linux-诊断信号与回溯)）与 1 条 `L6-v2-task-b`（`closure:recovered`：`0x438220`）；全表其余分类为 `na:std-mono = 2,746`、`na:gdext-glue = 1,522`、`na:other = 8,436`、`unknown = 0`（`str-weak-game = 0`）。入口表登记 133 项，另 3 项中 2 项归 `na:other`/`dup:represented`，`0x4ebbe0` 已在 `L1-location`。现行 `real-missing = 0`，含 0 条 `L4-prop`、0 条 `L5-region`。`0x4b9490` 已有可执行入口，抓栈时序差异仍单列在 `SG-03`。[triage_248_audit.tsv](../fixtures/triage_248_audit.tsv) 完整保留 `f18416c7` 登记前 248 条 `real-missing` 基线的逐条反汇编核查归档（`3 confirmed-game-fn`、`228 confirmed-std-or-3p`、`17 confirmed-fde-split` 全部归位：3 条 `L6-entry` + 51 条前期 `L6-*` + 194 条 `L6-audit194-g1..g6`，见[§143](06-verification.md#143-历史台账复核与-248-条候选清底)、[§226](06-verification.md#226-194-条启发式候选的六组逐地址实证清底)）。Campaign 1 审计归入 115 条 `L6-unknown-b-*`（原 121 条中 6 条由 `L6-v2-task-b` 接管）与 264 条 `L6-unknown-c-*`（见[§227](06-verification.md#227-385-条未知起点的跨台账与边界实证审计task-b--task-c)）。Campaign v2 修复调用目标归属（cache v3）并接入 970 条 v2 裁决（现保留 936 条 `L6-v2-*`，34 条经 v3 A3 勘误由 `L6-v3-a3-errata` 修正；分母外 `.text` FDE 原始 1,557 条 / 去重唯一 1,545 个严格隔离不入表），见[§228](06-verification.md#228-campaign-v2-全库审计调用图修复与-c-08-收口)。Campaign v3 接入 1,666 条 `L6-v3-*`（`1,632` 条新实证定型 + `34` 条 `L6-v3-a3-errata`；结案 `0x43c3c0` 并诚实保留 `121` 条 `unknown`），见[§229](06-verification.md#229-campaign-v3-验收加固源码缺口蓝图与剩余未知全量审计)。[后续复核](06-verification.md#234-teamwork-跨类标记与相邻入口复核)接入 104 条 `L6-m6-*`，包含 2 条原未知起点。余下 119 条和 270 条区域推断另见[389 条 `L6-review-*`](06-verification.md#237-未定入口与区域推断的复核)。[§430](06-verification.md#430-全表复核与历史裁决)当时核对 176 条。[现行复核表](../fixtures/fde_review.tsv)收录 219 条 `L6-sites-*`，含 67 个入口、148 个指令内部起点和 4 个内部基本块首。其中 12 条更新 v3 旧名，现行投影保留 1,654 条 `L6-v3-*`。六个通道入口见[验证 §539](06-verification.md#539-六个通道发送端的析构入口)，三个回放解析与清理入口见[验证 §546](06-verification.md#546-回放记录与裸事件的清理入口)，两个错误格式化入口见[验证 §561](06-verification.md#561-回放报错时怎样写出期望类型)。上述审计均不改动冻结 527 分母与历史 `triage_248_audit.tsv`。 |
| 早期笔记所称「`GraphwarGameClient` 只读订阅表 `0x196af0` 第 25 槽」 | 〔观测〕已结案（系误归属与误读） | Linux 2.0.60 ELF 中 `0x196af0` 位于 `.gcc_except_table`（`0x92570..0x19b014`，`.rodata` 始于 `0x19c000`），并非 `GraphwarGameClient` 订阅表。原笔记实际引自 **Android 2.0.60 arm64 `.rodata 0x196af0`**（16 B 常量 `00000000 00000000 18000000 00000000` = `(0u64, 24u64)`），在 `GraphwarClientConnectionHandler::new`（Android `0x48b048` @ `0x48b140/0x48b150` 加载并 `0x48b198 str q0, [sp]`）中作为栈上 `core::array::IntoIter<&str, 24>` 的 `IndexRange { start: 0, end: 24 }` 头部，随后写入 24 组 `&str` 胖指针并按 `1..=24`（`0x48b300`/`0x48b35c` `cmp x25, #0x19; b.ne`）迭代 24 次；Linux 2.0.60（`0x4599f0`：`0x459af3` `movq $0x0, 0x28(%rsp)`、`0x459afc` `movq $0x18, 0x30(%rsp)`、`0x459de7` `cmp $0x19, %rbx`）与 Windows 2.0.60（`0x180180c40`：`0x180180d40` `movq $0x0, 0x38(%rsp)`、`0x180180d49` `movq $0x18, 0x40(%rsp)`、`0x18018102f`/`0x180181094` `cmp $0x19, %r12`）三端一致。不存在「第 25 订阅槽」或尾部填充（加上前面显式订阅的 `connected_to_server_event` 与 `tick_event` 共 26 项订阅）。 |


〔观测〕已从本节移出的 C-10 见[验证 §140](06-verification.md#140-类注册入口与回调表)。`GraphwarPlane` 等 12 个类的 72 个入口可按实际写入和回调配对，计为宏生成代码。

## 8. 附录：跨构建符号表模块清单（供 `coverage_matrix.py --check` PC5 校验）

〔观测〕下表沿用 `e11ed015` 的 `docs/02-module-map.md` §18.3 A 表。原表来自 2024-07-30 的 Linux x86-64 符号表，出处见[模块分母预注册方案](../fixtures/module_denom_plan.txt) A3。PC5 复核归档的 78 个名字，再与 Android 2.0.60 arm64 符号表比对。现已从清单 `4723880696326450501` 取回同一份 Linux 2.0.50 原库。[逐项复算](06-verification.md#729-linux-旧版的模块与方法名)重现表中 78 个名字和 76 个有计数的模块。

[Android 台账](../fixtures/module_denom_audit.tsv)与[覆盖矩阵](coverage-matrix.tsv)中另有 `graphwar_ban_list`、`graphwar_crash_reporter`、`graphwar_id_maker`、`graphwar_version`。〔观测〕其中 `graphwar_id_maker` 在旧库有一个 4 字节的 `CURRENT_ID`，没有独立函数。按目标版同样的 FUNC 与 OBJECT 口径，[旧库](../fixtures/jul24_modules.tsv)可见 79 个模块。仅凭其余三个名字在旧符号表缺席，无法确定它们的引入时间。

#### A. 权威模块清单（78 个模块；其中 76 个有自己的函数）

| 模块 | 函数 | 类型 | 方法 | `src/<模块>.rs` 行范围（锚点） | gdext trait impl |
|---|---|---|---|---|---|
| `axis_drawer` | 3 | `AxisDrawer` | 0 | 13–31（3） | `IControl`, `GodotClass`, `ImplementsGodotVirtual` |
| `backtracer` | 1 | — | 1 | — | — |
| `button_manager` | 2 | `ButtonManager` | 1 | 29–29（1） | — |
| `effect_drawer` | 6 | `EffectData`, `EffectDrawer` | 3 | 28–469（4） | `IControl`, `GodotClass`, `ImplementsGodotVirtual` |
| `entity_drawer` | 10 | `EntityDrawer` | 7 | 38–513（10） | `IControl`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `function_button_manager` | 3 | `FunctionButtonManager` | 2 | 28–33（3） | — |
| `function_drawer` | 7 | `FunctionDrawer` | 7 | 45–45（1） | — |
| `function_history_recorder` | 4 | `FunctionData`, `FunctionHistoryRecorder` | 2 | 66–78（3） | — |
| `function_token` | 1 | `FunctionToken` | 1 | — | — |
| `graphwar_ad_switch` | 3 | `GraphwarAdSwitch` | 0 | 7–45（3） | `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `graphwar_audio_control` | 15 | `EffectAudioData`, `FunctionAudioData`, `GraphwarAudioControl` | 8 | 168–472（15） | — |
| `graphwar_backend` | 20 | `GraphwarBackend` | 19 | 77–352（12） | — |
| `graphwar_button` | 5 | `GraphwarButton` | 2 | 14–109（3） | `IButton`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotExports`, `ImplementsGodotVirtual` |
| `graphwar_campaign_control` | 4 | `GraphwarCampaignControl` | 4 | 94–94（1） | — |
| `graphwar_client_connection_handler` | 11 | `ConnectionState`, `GraphwarClientConnectionHandler` | 7 | 65–255（12） | — |
| `graphwar_color_manager` | 8 | `GraphwarColor`, `GraphwarColorManager` | 5 | 46–134（6） | `Visitor` |
| `graphwar_computer_player_manager` | 11 | `BotData`, `GraphwarComputerPlayerManager`, `SoldierBotData`, `ThreadData` | 6 | 84–369（28） | — |
| `graphwar_draw_util` | 2 | `GraphwarDrawUtil` | 2 | 28–33（4） | — |
| `graphwar_effect_manager` | 3 | `EffectType`, `GraphwarEffectManager` | 2 | 64–104（3） | `Visitor` |
| `graphwar_entity_effect_manager` | 6 | `GraphwarEntityEffectManager` | 3 | 35–77（3） | — |
| `graphwar_event` | 2 | 73 个（见 `docs/07-protocol.md`） | 2 | — | `Clone`, `Visitor` |
| `graphwar_event_handler` | 3 | `GraphwarEventHandler` | 3 | 396–458（4） | — |
| `graphwar_event_queue` | 2 | `GraphwarEventQueue` | 2 | — | — |
| `graphwar_function_evolutionator` | 1 | `FunctionResult`, `GraphwarFunctionEvolutionator` | 1 | 306–331（5） | — |
| `graphwar_function_input` | 15 | `GraphwarFunctionInput` | 12 | 23–413（23） | `ILineEdit`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `graphwar_function_manager` | 10 | `FunctionState`, `GraphwarFunctionData`, `GraphwarFunctionManager` | 8 | 152–213（12） | — |
| `graphwar_game_client` | 13 | `GraphwarGameClient` | 12 | 51–239（72） | — |
| `graphwar_game_info` | 0 | `GameInfo` | 0 | — | `Visitor` |
| `graphwar_game_recorder` | 4 | `EventInfo`, `GraphwarGameRecorder` | 3 | 107–163（6） | `Visitor` |
| `graphwar_game_server` | 6 | `GameServerData`, `GraphwarGameServer`, `RxTxData` | 5 | 149–356（71） | — |
| `graphwar_game_state_manager` | 45 | `GraphwarGameResult`, `GraphwarGameState`, `GraphwarGameStateManager` | 30 | 117–1171（202） | `Visitor` |
| `graphwar_graphics_manager` | 9 | `GraphwarGraphicsManager` | 6 | 38–108（8） | — |
| `graphwar_lan_broadcaster_v6` | 5 | `GraphwarLanBroadcasterV6`, `LanGameInfoInt` | 5 | 36–138（5） | — |
| `graphwar_lan_vbox` | 5 | `GraphwarLanVBox` | 1 | 28–135（4） | `IVBoxContainer`, `ImplementsGodotVirtual` |
| `graphwar_level_generator` | 6 | `GraphwarLevelGenerator` | 4 | 49–261（26） | — |
| `graphwar_level_manager` | 50 | `GraphwarLevelManager`, `LevelData` | 19 | 121–1888（590） | — |
| `graphwar_life_manager` | 14 | `GraphwarLifeData`, `GraphwarLifeManager` | 9 | 76–175（12） | — |
| `graphwar_lobby_control` | 4 | `GraphwarLobbyControl` | 2 | — | — |
| `graphwar_local_player_manager` | 10 | `GraphwarLocalPlayerManager` | 4 | 76–146（15） | — |
| `graphwar_logger` | 1 | `GraphwarLogger` | 1 | — | — |
| `graphwar_long_press_animation` | 5 | `GraphwarLongPressAnimation` | 2 | 10–31（3） | `IControl`, `GodotClass`, `ImplementsGodotVirtual` |
| `graphwar_mode_manager` | 3 | `AxisMode`, `FunctionMode`, `GraphwarModeManager`, `TimeMode` | 2 | 132–134（3） | `Visitor` |
| `graphwar_module_container` | 66 | `GraphwarModuleContainer` | 3 | 30–30（19） | — |
| `graphwar_name_manager` | 7 | `GraphwarNameManager` | 4 | 34–79（4） | — |
| `graphwar_nodes` | 31 | `GraphwarNodes` | 3 | 8–8（26） | — |
| `graphwar_obstacle_manager` | 10 | `GraphwarObstacleData`, `GraphwarObstacleManager` | 8 | 89–295（13） | — |
| `graphwar_path_calculator` | 1 | `GraphwarPathCalculator` | 1 | 45–105（9） | — |
| `graphwar_plane` | 8 | `GraphwarPlane` | 4 | 33–178（4） | `IControl`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `graphwar_plane_pos_manager` | 9 | `GraphwarPlanePosData`, `GraphwarPlanePosManager` | 6 | 81–144（8） | — |
| `graphwar_play_screen_control` | 13 | `GraphwarPlayScreenControl` | 12 | 71–625（59） | — |
| `graphwar_player_config` | 8 | `GraphwarPlayerConfig` | 8 | — | — |
| `graphwar_player_manager` | 6 | `GraphwarPlayerManager` | 3 | 36–124（4） | — |
| `graphwar_player_screen_control` | 10 | `GraphwarPlayerScreenControl` | 7 | 118–271（9） | — |
| `graphwar_rank_manager` | 7 | `GraphwarRankManager` | 4 | 33–83（4） | — |
| `graphwar_remote_event_handler` | 3 | `GraphwarRemoteEventHandler` | 3 | 134–869（167） | — |
| `graphwar_replay_control` | 3 | `GraphwarReplayScreenControl`, `ReplayEntryInfo` | 2 | 95–197（8） | — |
| `graphwar_replay_player` | 9 | `GraphwarReplayPlayer` | 9 | 78–256（18） | — |
| `graphwar_replay_reader` | 2 | `GraphwarReplayReader` | 2 | — | — |
| `graphwar_root_node` | 13 | `GraphwarRootNode` | 10 | 66–1060（102） | `INode`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `graphwar_server_broker_handler` | 5 | `GraphwarServerBrokerHandler` | 5 | 75–114（4） | — |
| `graphwar_server_connection_handler` | 11 | `GraphwarServerConnectionHandler` | 5 | 49–306（14） | — |
| `graphwar_setup_control` | 18 | `GraphwarSetupControl` | 11 | 46–609（33） | `IControl`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `graphwar_shot_calculator` | 4 | `FunctionResult`, `GraphwarShotCalculator`, `GraphwarShotResult` | 4 | 181–419（12） | — |
| `graphwar_soldier_manager` | 7 | `GraphwarSoldierManager` | 4 | 35–105（3） | — |
| `graphwar_stream_buffer` | 2 | `GraphwarStreamBuffer` | 2 | 24–24（1） | — |
| `graphwar_target_manager` | 4 | `GraphwarTargetManager` | 2 | 35–84（3） | — |
| `graphwar_team_manager` | 10 | `GraphwarTeam`, `GraphwarTeamData`, `GraphwarTeamManager` | 7 | 63–139（10） | `Visitor` |
| `graphwar_texture_loader` | 6 | `GraphwarTextureLoader` | 6 | 145–145（1） | — |
| `graphwar_tick_handler` | 6 | `GraphwarTickHandler` | 5 | 42–125（4） | — |
| `graphwar_turn_manager` | 18 | `GraphwarTurnData`, `GraphwarTurnManager`, `TurnHolder`, `TurnMode` | 13 | 80–428（45） | `Visitor` |
| `graphwar_video_writer` | 3 | `GraphwarVideoWriter` | 3 | 60–153（4） | — |
| `math_function` | 10 | `FunctionRandomizer`, `MathFunction` | 10 | 52–454（8） | — |
| `obstacle_drawer` | 1 | `ObstacleDrawer` | 1 | 51–128（7） | — |
| `player_showcase` | 4 | `PlayerShowcase` | 1 | 9–37（5） | `IControl`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `polish_notation_converter` | 1 | `PolishNotationConverter` | 1 | 36–116（2） | — |
| `server_broker_request_connection` | 1 | `ServerBrokerRequestConnectionClient` | 1 | — | — |
| `time_probe` | 0 | `TimeProbe` | 0 | — | — |
| `weak_caller` | 37 | `WeakCaller` | 2 | 11–17（37） | — |

**没有一个自己的函数**（仅在 trait impl 或泛型实参中出现）的模块：`graphwar_game_info`、`time_probe`。
