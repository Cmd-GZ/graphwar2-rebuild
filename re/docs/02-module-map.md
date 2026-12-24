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

> 〔观测〕[文件内顺序表](../fixtures/file_structure.tsv) 以 `panic::Location` 的最早锚点排序。按 S/W 主口径，21 个模块中可比较的 136 个相邻对有 130 对一致。其余 6 对的行号跨度均重叠，能否据此确定源码先后仍未知。并列处理和旧数字的差别见[验证 §157](06-verification.md#157-文件内顺序检查的并列与交叠)。

> 〔观测〕[具名方法的跨平台检查](06-verification.md#208-同一类型内的独立行号区间)按同一类型取全部方法对。268 个方法提供 847 对互不重叠的本文件区间，另有 212 对起始行相同或区间重叠。样本和上表取法不同，勿相加。

## 6. 归属表外 12,736 个起点的跨构建匹配结论

Linux `.so` 的 13,263 个 `.text` 起点中，12,736 个未进 527 行项目行号归属表。切段会把行号与入口分开，完整函数仍可能引用项目行号。独立入口与候选的区分见[统计口径](00-status.md#21-函数级进度)。项目已系统评估了多种跨构建匹配方法（工具 `tools/callgraph_fingerprint.py`、`tools/hybrid_names.py`，台账 `fixtures/callgraph_fingerprint.tsv`、`fixtures/hybrid_names.tsv`），核心结论如下：

| 方法 / 维度 | 留出半指标（正对照） | 结论与边界 |
|---|---|---|
| **同 ISA 结构指纹 + 常量 xref**（Linux ↔ Windows 2.0.60） | **预注册配置 `scal=0.25`：top-1 `76.4%` / top-5 `89.1%`**（95% CI `[72.1%, 84.2%]`） | **权威引用值**。纯结构特征基线为 `72.7%`；高置信档（`score ≥ 0.65 & margin ≥ 0.05`）精度 `95.8%`（覆盖 43.6% 样本）。仅提供**结构同源候选（推断）**，不能直接当真名使用。 |
| **顺序轴**（编译单元函数相对顺序） | 近孪生族内 `84%`（tier A `28/28`）；族外 `11%`；全库 `20.9%` | 与结构指纹盲区互补：近孪生族（如 21 个关卡 setup）用顺序轴 tier A，其余用结构指纹；两轴原表在全库存在 202 条冲突（`fixtures/hybrid_names_conflicts.tsv`，保留只报不裁原貌）。后续逐条机器核查已确定性裁决 **199/202**（连同 `64/64` 条 `hyb:*` 去重后共 261 条均标 `观测`，归档至 [c08_adjudications.tsv](../fixtures/c08_adjudications.tsv)），**剩余 3/202 条第三方函数诚实保留未定型**（`0x52da20`/`0x52fb80`/`0x537c80`，见 [CONFLICTS.md](CONFLICTS.md) C-08 与[验证 §143](06-verification.md#143-历史台账复核与-248-条候选清底)）。 |
| **跨 ISA 匹配**（Linux x86-64 ↔ Android arm64） | top-1 `6.5%` | 负结论，跨 ISA 结构指纹不可用。 |
| **调用图角色推断** | `40.5%`（低于平凡基线 `44.3%`） | 负结论，仅作辅助检索提示。 |
| **全局序列对齐**（arm64 顺序 + 体量 → x86） | `4/344 = 1.16%` | 负结论。 |
| **间接调用边与网格调参** | 叠至结构指纹后 `78.2% → 77.0%` | 边际收益为 0；瓶颈在于缺少锚点而非权重。 |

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
| 零锚函数簇（`global_triage.tsv`） | 〔逐位/观测〕`implemented = 558`，`real-missing = 0`，`unknown = 2,508` | 426 条 `L1-location` 加 129 条 `L6-entry`（127 条 `entry:no-loc`，2 条 `entry:split-loc`）与 3 条 `L6-unknown-b-core`（`closure:recovered`：`0x438220`/`0x438780`/`0x438830`）；全表其余分类为 `na:std-mono = 1,879`、`na:gdext-glue = 1,480`、`na:other = 6,838`、`unknown = 2,508`（全为 `no-evidence`，`str-weak-game = 0`）。入口表登记 132 项，另 3 项中 2 项归 `na:other`/`dup:represented`，`0x4ebbe0` 已在 `L1-location`。现行启发式候选为 0 条 `L4-prop` 和 0 条 `L5-region`。相比 `f18416c7` 登记前基线（`549 / 248`），[§143](06-verification.md#143-历史台账复核与-248-条候选清底) 合流 **5 项 Unicorn 实跑验证的 `L6-entry`（`entry:no-loc`）**：`0x4581d0`（`graphwar_server_broker_handler` Broker 地址获取助手〔真名 `get_global_server_address` 仍属推断〕，原 `L3-str`，`tools/broker_address_oracle.py`）、`0x4b3ff0`（`EntityDrawer::init`，原 `L-none`，`tools/entity_drawer_init_oracle.py`）、`0x4c4ba0`（`GraphwarSetupControl::on_visibility_change`，原 `na:gdext-glue`，`tools/setup_visibility_oracle.py`）、`0x4f8770`（`GraphwarPlayerScreenControl::new`，原 `L4-prop`，`tools/player_screen_new_oracle.py`）与 `0x501d50`（`TimeProbe::drop`，原 `L4-prop`，`tools/time_probe_drop_oracle.py`）。[§172](06-verification.md#172-握手时查询封禁地址) 另增 `0x44e820`（`GraphwarBanList::is_connection_banned`，原 `na:gdext-glue`）和 2 个库特化。[triage_248_audit.tsv](../fixtures/triage_248_audit.tsv) 完整保留 `f18416c7` 登记前 248 条 `real-missing` 基线的逐条反汇编核查归档（`248/248` 均标 `观测`，`0 unknown`，详见[验证 §143](06-verification.md#143-历史台账复核与-248-条候选清底)）：其中 `3 confirmed-game-fn`（`0x4581d0`、`0x4f8770`、`0x501d50`）转入 `L6-entry`，`51` 条库与编译器入口分批转入 `L6-ban`（[§172](06-verification.md#172-握手时查询封禁地址)）、`L6-collect`（[§212](06-verification.md#212-轨迹编号的筛选与顺序)、[§213](06-verification.md#213-已有曲线的编号和删除顺序)、[§216](06-verification.md#216-战役靶子编号与管理器借用)、[§218](06-verification.md#218-当前玩家与空士兵名单)）、`L6-startup`（[§214](06-verification.md#214-进程参数与用户参数的两次收集)、[§221](06-verification.md#221-命令行参数的设置和清理)）、`L6-mutation`（[§215](06-verification.md#215-词元替换与变量微调)）与 `L6-level-once`（[§223](06-verification.md#223-关卡回调的两个入口)）；其余 194 条现已通过六组逐地址反向审计与独立对抗复核全部转入 194 条 `L6-audit194-g1..g6`（194 `观测`，G1 25 条在明细中限定 `逐位[Linux stub+Unicorn TypeId+vtable]`；`na:std-mono = 98`、`na:other = 80`、`na:gdext-glue = 16`；7 桶精确核对 `194 = 159 唯一具体类型 + 18 完整闭合 ICF 集合 + 17 G3 分段`，原 G4 8 条 ICF/订阅者入口已全部闭合清零，并订正 `#209`/`#216`/`#061`/`#034`，见[§226](06-verification.md#226-194-条启发式候选的六组逐地址实证清底)），使历史归档中的 **`228 confirmed-std-or-3p`** 与 **`17 confirmed-fde-split`** 全部完成表内实证归位。另有 385 条原 `unknown` 起点已通过逐地址审计归入 121 条 `L6-unknown-b-*`（`39 core + 66 std + 16 weak`，含 3 条 `closure:recovered`，0 条新增未实现独立业务方法，原 27 条 `str-weak-game` 清零）与 264 条 `L6-unknown-c-*`（`167 mid + 97 edge`，含 251 条 `dup:ghidra-split` 与 13 条独立汇编/运行时入口，另附 C5 `1,545 / 183` 只读预审表，见[§227](06-verification.md#227-385-条未知起点的跨台账与边界实证审计task-b--task-c)）。本轮登记与归档均不改动冻结 527 分母与历史 `triage_248_audit.tsv`。 |
| 早期笔记所称「`GraphwarGameClient` 只读订阅表 `0x196af0` 第 25 槽」 | 〔观测〕已结案（系误归属与误读） | Linux 2.0.60 ELF 中 `0x196af0` 位于 `.gcc_except_table`（`0x92570..0x19b014`，`.rodata` 始于 `0x19c000`），并非 `GraphwarGameClient` 订阅表。原笔记实际引自 **Android 2.0.60 arm64 `.rodata 0x196af0`**（16 B 常量 `00000000 00000000 18000000 00000000` = `(0u64, 24u64)`），在 `GraphwarClientConnectionHandler::new`（Android `0x48b048` @ `0x48b140/0x48b150` 加载并 `0x48b198 str q0, [sp]`）中作为栈上 `core::array::IntoIter<&str, 24>` 的 `IndexRange { start: 0, end: 24 }` 头部，随后写入 24 组 `&str` 胖指针并按 `1..=24`（`0x48b300`/`0x48b35c` `cmp x25, #0x19; b.ne`）迭代 24 次；Linux 2.0.60（`0x4599f0`：`0x459af3` `movq $0x0, 0x28(%rsp)`、`0x459afc` `movq $0x18, 0x30(%rsp)`、`0x459de7` `cmp $0x19, %rbx`）与 Windows 2.0.60（`0x180180c40`：`0x180180d40` `movq $0x0, 0x38(%rsp)`、`0x180180d49` `movq $0x18, 0x40(%rsp)`、`0x18018102f`/`0x180181094` `cmp $0x19, %r12`）三端一致。不存在「第 25 订阅槽」或尾部填充（加上前面显式订阅的 `connected_to_server_event` 与 `tick_event` 共 26 项订阅）。 |


〔观测〕已从本节移出的 C-10 见[验证 §140](06-verification.md#140-类注册入口与回调表)。`GraphwarPlane` 等 12 个类的 72 个入口可按实际写入和回调配对，计为宏生成代码。

## 8. 附录：跨构建符号表模块清单（供 `coverage_matrix.py --check` PC5 校验）

以下列出早期跨构建（arm64）符号表提取的 78 个模块及其类型、行范围与 gdext trait impl（另 4 个在 Android 2.0.60 `.symtab` 中新增/补齐的模块见 [coverage-matrix.tsv](coverage-matrix.tsv) 与 `fixtures/module_denom_audit.tsv`）：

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
