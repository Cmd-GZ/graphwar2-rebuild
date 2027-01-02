# 16 · 客户端（Godot 4.7 重建）

> **说明**：本篇是客户端技术台账，记录 `client/` 的当前结构、原版暴露的 GDExtension 接口面/节点树/布局数值，以及每条结论的证据指针与档位。变更过程请查 `git log`。
>
> **边界与现状**：`recovered-src/` 中的 105 个原版 `.gd` 全是小控件与 AdMob 插件，全部界面控制器位于 Rust（`graphwar_root_node`、`play_screen_control`、`entity_drawer` 等）。经过 Wave 2–4（含最终 Slice 3B），**`client/scenes/main.tscn` 已替换为与 `recovered-src/main.tscn` 逐字节一致的原版入口场景，`client/src/` 中所有仿制 GDScript 控制器与外壳脚本已全部清零（仅保留 44 份原版视图 `views/*.gd`，C-15 已关闭）**；下文早期章节保留历史对比与逆向取证记录。`cargo test` / `selftest` 的条数仅作回归保护，不构成复原证据（`AGENTS.md` §0.2）。
>
> **口径**：地址一律为 ELF vaddr（= 模块内偏移 = RVA），Ghidra/REA 地址 = 本值 + `0x100000`。证据四档：`逐位` / `观测` / `推断` / `未知`。全篇 `§N` 指本篇节号；跨文档引用写文件名。

## 1. 客户端总台账

### 1.1 一页结论

- **工程与场景**：`client/` 是 Godot 4.7.2 工程（原版 Linux 导出模板为 4.7.0），15/15 界面均可启动并按原版路由跳转；`client/scenes/screens/` 下 16 份原版 `.tscn` 逐字节一致、无存根（§84）。
- **信号统计范围**　〔观测〕[启动快照](../tools/dump_ui.gd#L348-L361) 过滤后记录 2,724 条连接。去掉 1,851 条引擎回调和 846 条按钮同名回调，余下 27 条含 12 条 `ad_loaded`、9 条内购、6 条游戏 UI。脚本跳过了 `visibility_changed` 等信号，另有 [12 条广告容器可见性连接](19-android.md#32-广告尺寸的读取和刷新) 没计入。不能据此推算全部信号数或划分 Rust 与 GDScript 的职责。
- **界面信号**　〔观测〕这 6 条来自 `ShowExtraButtons.pressed`、`GraphwarFunctionInput.text_changed` 和 `text_submitted`、`RoomNameLineEdit.text_changed`、`ChatLineEdit.text_submitted`、`PlayerNameLineEdit.text_changed`。输入框直接插入和退格的信号差异见[验证 §19](06-verification.md#19-函数键盘输入框与后端回调)。
- **命令键**：每个按钮的 `input_text` 即 Rust 侧命令键（`campaign` / `add_bot_3` / `fire` / `toggle_names` 等）。
- **脚本与场景**　〔观测〕启动节点、脚本路径与信号见 §2.2。105 份回收脚本均通过[词法单元核对](20-source-recovery.md)。31 份 `.scn` 中有 6 份 AdMob 示例，另 25 份属于游戏。历史快照（`65937e01`）记录了其中 22 份的实例化节点，未覆盖其余 3 份。

## 2. 15/15 界面的运行时台账（摘要）

### 2.1 逐界面台账

15 个界面均通过 `boot_all_screens` 与逐屏交互快照验证（观测；未按下验证的按钮已标推断）：

| 屏 | 入口 | 关键结论（观测，除注明） |
|---|---|---|
| MainMenu | 启动 | `PlayButton`→Campaign、`CharacterButton`→PlayerScreen、`LocalButton`→LanLobby、`ReplayButton`→ReplayLobby |
| Campaign | MainMenu | `level_0…level_20` 21 个按钮由脚本运行时 `GraphwarButton.new()` 创建；按下→`JoinLevelPopUp` |
| LanLobby | MainMenu | `ShowLocal/ShowGlobal` 为本地/公网房间列表开关；Global 显示 5 条（`US Room 1/3/4`、`EU Room 1/2`）；`CreateGame`→GameSetup、`Join IP`→JoinIpPopUp |
| AddBotPopUp | GameSetup | 6 档难度按钮；名字池与难度非 1:1（见 `docs/13-ai.md`） |
| JoinIpPopUp | LanLobby | `127.0.0.1:1` → 2 s 内 `DisconnectedPopUp`；`10.255.255.1:12345` → `ConnectingPopUp` |
| Connecting / Disconnected / ConfirmPlayExit / Chat / EndGame | 多处 | 版式数值见 §7；EndGame 结算框见 §76 |
| PlayerScreen | MainMenu | 白卡为 `shop_theme.tres` 的 `Button/styles/normal`（非 `Panel`）；三页签：Skins 15 格 / Faces / Hats（§7.5） |
| ReplayLobby | MainMenu | 从 `user://replays/` 逐帧读取，最后一次局名非空的文件各建一行 `res://replay_entry.tscn`（§63） |
| GameSetup / PlayScreen | LanLobby / GameSetup | 见 §2.1.5 与 §2.1.10 |

#### 2.1.3 JoinLevelPopUp（关卡预览 / 开局确认）

8 个控件：`LevelTitleLabel`（`Level N`）、`LevelDescriptionEdit`（只读）、4 个模式图标按钮（Axis·Function·Turn·`TimeModeButton`，注意 GameSetup 同控件名为 `TurnTimeButton`）、`Cancel` + `Start`（未按下验证，推断）。快照 `campaign_after_level0`（观测）。

〔观测〕选关时先保存整个命令。弹窗存在但关卡键无效时，保留控件内容并照常显示。有回合上限时先清图再写数字，无上限且能找到时间图标时才清文字。缺少预期控件会进入 `unwrap_failed`。合成缺图和错键样本见[选关分发](06-verification.md#2492-先填充再显示)。

#### 2.1.4 LanLobby（联机大厅：Local / Global）

`ShowGlobalButton` 按下后 `GraphwarLanVBox` 出现 5 条公网房间（`US Room 1/3/4`、`EU Room 1/2`），确认其为本地/公网列表开关；房间条目为 `res://game_room_entry.tscn`（`RoomName`/`PlayerCount`/4 模式图标/`Join`）。公网房间列表来自 broker 通道（见 `docs/09-network.md`）；表头比例为 `1:0.1:1`（§7）。（观测）

#### 2.1.5 GameSetup（对局设置）

玩家行含 `PlayerNameLabel`、`RankIcon`、4 个按钮（RemovePlayer / AddSoldier / RemoveSoldier / ChangeTeam）与 5 个士兵槽（每槽含 `SkinIcon`/`FaceIcon`/`HatIcon`/`EmptyIcon`）。`OptionsContainer` 四个按钮点击循环（推断）；`GameIpLabel` 显示本机 `IP:端口`；单人单队样本点击 `Start` 后 550 ms 内仍在准备页，按钮已发出 `GameStartRequest`。普通开局要求两队各有士兵或靶子且待移除表为空。见[按键与房间状态](06-verification.md#112-本地开房与按帧收包)。机器人名字从十项中随机选择。（观测/推断）

#### 2.1.10 PlayScreen（对局）

开火链经 `FireButton` 发出 `FunctionFireRequest`；`GraphwarFunctionInput` 是 Rust `LineEdit` 子类。弹道为运行时新建的 `GraphwarPlane/@Line2D@N`（§69）；`OffsetLabel` 在 Normal 显示修正常数，DiffEq 为空。Rust 创建的子节点均不显式 `set_name`（引擎自动名 `@Sprite2D@N` 等），唯名字标签用场景根名 `RichTextLabel`；默认皮肤 `res://skins/yellow.svg`；3 分钟档开局显示 `02:59`。（观测）

### 2.2 台账规模与复跑方法

| 量 | 值 | 判据/来源 |
|---|---|---|
| 界面数（`ScreensControl` 直接子节点） | 15 个（全部进入过） | 33 个不同快照的 `@@SCR` 行 |
| 启动态节点 / `GraphwarButton` / `Label` / `LineEdit` | 858 / 283 / 25 / 4（快照区间 858–2118） | `boot_all_screens` 快照 |
| 启动时挂脚本的节点 / 去重脚本路径 | 117 / 43 | 原版 `@@N` 行排除脚本列为 `-` 的节点，再按该列去重 |
| 过滤后的信号连接 | 2,724 条 | 原版 `@@C` 行，分类见 §1.1 |

〔观测〕[验证 §19](06-verification.md#19-函数键盘输入框与后端回调) 给出启动复跑命令。[检查脚本](../tools/scene_signals.py) 对原版主场景调用 `dump_ui.gd` 的 `_dump`，用 `dump_ui_report.py` 解析。历史台账（2026-11-05，`65937e01`）记录过 46 份活动脚本，未在本次启动快照复现。整包按路径统计有 52 份根目录脚本和 53 份 `addons/` 脚本，见[回收说明](20-source-recovery.md)。多屏历史快照与单次启动的范围不同。

## 3. 内核接缝：GDExtension 手写 FFI

- **结论**：客户端↔内核只有一层手写 FFI：`GW2Rebuild`（RefCounted）上的方法 + `GwCore` 门面；方法集合见 `re/scaffold/gdext.rs` 的注册表，`dump` 里 `@@KERNEL methods=…` 是运行时真值。
- **结论**：`path_calculate(expr, x0, y0, direction)` 返回的 `points` 用**棋盘（平面）坐标**，不是画布像素 —— 与 `GwCore._preview()` 同口径。
- **结论**：错误码 5 个 + 一个兜底：`start_out_of_bounds`（`|x0|>25` 或 `|y0|>15`，**推断**）/ `undefined_at_start`（修正常数非有限数，逐位）/ `no_points`（首点后再无接受点：越界、NaN、100 次二分不收敛，逐位）/ `bad_arguments`（参数个数类型不对，实测**到不了**）/ `internal_panic`（`catch_unwind` 兜底，**推断**，从未触发）。
- **证据**：坐标系三步链 —— `client/src/screens/play_screen.gd:454` 传入 `active_soldier.pos`；`board_to_screen(p)` 才做像素换算（`client/src/play/plane_view.gd:46-49`）；点数 2471 / 弦长 0.0090–0.0105 与 现行 `src/graphwar_shot_calculator.rs` 的采样结果一致。
- **证据**：错误码表见 `### 3.1.2` 的历史表与 `re/scaffold/api.rs`；契约原文在 `client/src/core/core_bridge.gd` 文件头。
- **档位**：观测（坐标系、契约）/ 推断（两个错误码的触发条件）。
- **注意**：新增 `.gdextension` 或改了 `.gd` 之后**必须**跑一次 `godot --headless --path client --import`，否则引擎静默不加载（`AGENTS.md` 反复踩坑条）。

### 3.1 FFI 三个能把人卡死的实测事实（原归档 `116-kernel-api`，逐轮记录已删）

| 事实 | 值 | 档位 |
|---|---|---|
| `path_calculate` 的端到端点数（`x0/y0` 取 PlayScreen 实参） | **2471 点**，弦长 0.0090–0.0105 ⇒ 与本仓库 现行 `src/graphwar_shot_calculator.rs` 的采样结果一致 | 观测（`run.sh dump` 的 `@@ PASS point count == 2471`） |
| `PlayScreen` 真正画出来的点数（含 `flip` 与修正常数） | **5295 点**，弦长 0.0090 / 0.0105（我们早期用 `dx=0.02` 只到 2151 点 / 弦长 0.0200–0.0277 ⇒ 弹道"短一截"的真因） | 观测 |
| debug / release 两份 `.so` | 端到端结果**逐位相同**（2471 / 5295），不是"debug 差点" | 逐位 |

- **结论**：`GDExtensionPropertyInfo.class_name` / `hint_string` **不能传 NULL** —— Godot 4.7.2 在
  `classdb_register_extension_class_method` 里直接解引用，实测 **SIGSEGV**（做原型时真撞上）。
- **结论**：`variant_set_keyed` 在 4.7.2 上**不能用**（实测崩）；造 `Dictionary` 只能走 `variant_call("set")`。
- **证据**：`get_method_list` 打印 `path_calculate(expr:String, x0:float, y0:float, direction:float)`
  与 `return_value_info.type = 27`（`DICTIONARY`）；上面两条崩溃是实测退出码 + 栈。
- **档位**：观测（崩溃/点数是运行输出）；契约本身逐位（`core_bridge.gd` 文件头逐字）。

## 4. 命中判定接进客户端：`GW2Rebuild.hit_test`

### 4.1 一页结论

〔观测〕`GW2Rebuild.hit_test` 是研究配置提供的 GDScript 接口。`re/scaffold/gdext_mod.rs` 转换入参后调用 `api::hit_test(points, obstacles, soldiers)`。返回字段依序是 `ok, hits, hit_points, first_hit, stop, blocked, error`。障碍写入掩膜并截断轨迹。士兵不进掩膜，接口按轨迹首次接触的先后返回士兵在入参中的下标及接触点，同一点按士兵入参顺序处理。

`api::hit_test` 和 `shot_settle::resolve` 共用 `re/scaffold/shot_settle.rs` 中的 `resolve_points`。`agrees_with_settle_resolve_on_captured_shots` 检查两条研究路径的内部一致性，`result_shape_is_exactly_the_contract` 检查返回格式。两项均不独立证明原版行为。

〔观测〕正式对局由 `GraphwarGameStateManager::fire_functions` 调用 `GraphwarShotCalculator::calculate_shot_results`，结果交给 `execute_results` 结算。原版依据见[目标扫描](05-shot-pipeline.md#7-结算结果与目标扫描)与[回合时序](06-verification.md#241-从求解到回合结束的轨迹与引用)。

## 5. 视觉保真：启动画面 / 背景 / 图标

- **结论**：启动闪现 = 引擎的 `boot_splash/bg_color`（`show_image=false` **只关 logo 图**，仍铺一块默认 `#242424`）；修法是显式写该键。
- **结论**：原版底色是 **`#0E251C`** = `default_clear_color (0.054902, 0.145098, 0.109804)`，且那层深绿**就是 clear_color**（主菜单场景里没有任何 `ColorRect`/`Panel` 画底）。
- **结论**：仓库**不含任何媒体文件**（`.svg/.ttf/.png/.tres/.tscn/.pck`）；资产由 `re/tools/extract_assets.py` 从**使用者自己的 `Graphwar.pck`** 解到 `client/assets/`（gitignore）；无资产时**明确报错并给提取命令**，selftest 显式跳过并报告，不假装通过。
- **证据**：逐帧比对（改前/改后）、`git check-ignore` 命中、`re/tools/extract_assets.py`。
- **档位**：观测（底色真帧取样）/ 逐位（`.tres` 里的颜色常量）。
- **否证**：旧文"背景是自选灰蓝 `(0.086,0.094,0.11)`"与"图标缺失"两条都作废：前者是自选值，后者是把"运行时用 SVG 字符串现画的几何图"认成了缺图标。

## 6. 像素级保真：给没有真值的屏造真值

- **结论**：真值来源三类：① 正版二进制直采（`re/tools/frame_capture.py`）② 宿主工程复现 ③ 真机真帧。主菜单做到 **0.000%** 像素差；Campaign **0.179%**；七个弹窗面板区逐像素相同（§72）。
- **结论**：残差从来不是"抗锯齿玄学"，而是**具体缺陷**：改前的 0.49% 是工程少写了两个渲染键（`default_texture_filter` 相关），其余残差是元素缺失/尺寸错（不是"差一点"）。
- **证据**：`re/tools/frame_capture.py` 输出表（百分比口径 `tol>32`）；`fixtures/` 下的像素快照表；命令 `python3 re/tools/frame_capture.py --flow replay --seed-replays …`（回放流必须带 `--seed-replays`，否则两侧都停在空画面、给出漂亮的假 0 px）。
- **档位**：观测（真帧差）。
- **注意**：`frame_capture.py` 已对"缺 seed"加硬闸。

### 6.1 Wave 3 Batch 3C 的历史帧对比

〔观测〕下表保留 `0e9fdf37` 记录的历史结果。当时在 Xvfb 1920×1160 下对照 Linux 2.0.60 原版，使用 `--rendering-driver opengl3`。当前房间目录连接行为见 §91。

| 流（flow） | 画面 | 原始像素差（占比） | 掩膜 / 备注 | L2 Over |
|---|---|---:|---|---:|
| `lobby` | `lan_lobby_local` | **0 (0.000%)** | `max\|Δ\|=0`，PASS（活体 UDP 房间行） | 0 |
| `lobby` | `lan_lobby_global` | 144,015 (6.466%) | `285,171,1919,474`：原版连外部实网 `graphwar.com:21121`（4 房），该历史版本默认不连外部 broker，现状见 §91 | 12 |
| `setup` | `game_setup` | **718 (0.032%)** | `160,1130,217,1150`（5 位随机端口数字）；剔除 `160,1130,218,1151` 后 **`0 px (0.000%)`** | 0 |
| `setup` | `add_bot` | **718 (0.032%)** | 剔除 `160,1130,218,1151` 后 **`0 px (0.000%)`** | 0 |
| `matchpop` | `chat_popup` | **1,675 (0.075%)** | `265,782,1738,1156`（仅背景 PlayScreen 动画相位；ChatPopUp 浮层与顶栏图标 `0 px`） | 0 |
| `matchpop` | `confirm_exit` | 2,391 (0.107%) | 仅背景 PlayScreen 动画相位 | 0 |
| `replay --seed-replays` | `menu` / `replay_lobby` | **0 (0.000%)** | `max\|Δ\|=0`，PASS（2 份回放经 Rust 每帧 1 条加载器渲染） | 0 |
| `replay --seed-replays` | `replay_play` / `replay_end` | 856 (0.038%) / 1,126 (0.051%) | Wave 4 回放播放基线零退步 | 0 |

## 7. 几何、主题与文案

- **结论**：视口 = **1600×900**，且**删掉 `stretch/mode` 与 `stretch/aspect` 两键**（原版 `project.binary` 里没有任何 stretch 键）；1280×720 + `canvas_items`+`expand` 会让 1920 宽窗口把整 UI 放大 1.5×。
- **结论**：右下角版本 = `ProjectSettings.application/config/version` = **`2.0.60`**（不是我们塞的调试串）；内核状态只在 `-- --debug-overlay` 显示。
- **结论**：`AdContainer` 只留节点，**0 高 0 文字**（原版由 `AdContainer.gd` 把高度设成 `ad_size`，初值 `(0,0)`）；我们自造的 `advertisement slot — disabled` 60 px 条已删。
- **结论**：白卡不是 `Panel` —— 是 `shop_theme.tres` 的 `Button/styles/normal`（`#FFFFFF` + 3 px 黑边 + 圆角 10）；`tab_unselected` = `#1A3B2D` + 上/左/右 3 px 黑边 + 半径 10，且**不覆盖** `font_unselected_color`（Godot 默认白@0.7 = 实测 `(178,178,178)`）。
- **结论**：表头比例 = **1:0.1:1**（我们曾写 3:1:2，表头左移 260 px）；` Join IP ` 宽 378（我们 280）；底部按钮 = 屏宽×0.2 = 384。
- **证据**：截图/真帧逐像素比；`recovered-src/` 里的 `.tres`/`.tscn` 是权威来源；`fixtures/` 里的几何表。
- **档位**：观测（真帧 + `.tres` 常量）。
- **否证**：旧读数 `JoinIpPopUp 77.373%` → `0.033%`、`EndGamePopUp 62.586%` → `9.604%` 属于当时的量测记录；现行值是后一列。

### 7.5 Faces / Hats 的底色 = **当前皮肤**（动态合成）

- **结论**：Faces/Hats 页签每格的底色由**当前皮肤色**动态合成，不是固定色；规则可从 pck 里的 `.tscn` **观测**读出（`recovered-src/`），修法在 `client/src/screens/player_screen.gd`。
- **证据**：真帧（正版二进制）+ `.tscn` 里的合成参数 + `fixtures/` 底色表；JoinLevelPopUp 的格比例同源（原 145）。
- **档位**：观测。
- **否证**：我们原先"三页签看起来一样/底色恒定"是错的（§22.9 另有独立路径确认它**与** `graphwar_color_manager` **无关**）。

## 8. 关卡障碍：`GW2Rebuild.level_obstacles` + 绘制 + 参与命中

- **结论**：内核方法 `level_obstacles(level_index, seed) -> {ok, obstacles, error}`；生成本体复用 `src/graphwar_level_generator.rs`（`generate` 13/13 逐位、`generate_center`），无第二份公式；21 关参数表 `LEVEL_OBSTACLE_PARAMS` 对应 `docs/10-campaign.md`。
- **结论**：障碍是**黑色实心圆**，半径 = 生成器给的 `r`（棋盘单位），逐像素与真帧对齐；子弹**真的被墙挡住**：`x/10` 端到端手测 `first_hit=4480`、`stop=(24.00, −0.90)`、画出 `4480+1` 个点。
- **证据**：单测 `agrees_with_levelgen_entry_point_bit_for_bit` / `generated_obstacles_actually_block_a_shot`；`run.sh dump` 里 `hit_test=1 methods=…,level_obstacles`。
- **档位**：逐位验证（生成 + 阻挡）/ 观测（绘制）。

### 8.1 活体障碍事件与时钟

〔观测〕`GraphwarTickHandler::tick`（Linux `0x519840`）递增当前 tick，经 `0x5198a1..0x5198af` 发布带数值的 `TickEvent`。客户端和服务端将其送入已订阅的 `GraphwarObstacleManager`。`0x3f1d80` 只移出精确匹配的桶，`0x3f1dc4` 读取桶内半径。绘制端按实际 `DestroyObstacle` 更新。常规结算提交 0.5，管理器保留输入值。回放快进期间播放器句柄可被临时取出，因此按运行模式判断回放状态。

〔逐位〕到期、跳过、同 tick 多条的载荷和掩膜见 [06-verification.md](06-verification.md) §11。`tests/wave4_slice3a_truth.rs` 的 `replay_tick_consumes_the_queued_radius_once` 用 0.875 检查接线、半径和单次消费，仅作回归。

## 9. 音频播放层

- 〔观测〕`GraphwarRootNode` 挂载 Rust 的 `GraphwarAudioControl`。玩家库从 `res://sounds/` 加载五个一次性音效与一条 `humm` 波形。开发工程的备用目录为 `res://assets/sounds/`，见[构造器验证](06-verification.md#368-音频路径与采样闭包)。资源不入库。订阅和播放条件见 §88。
- 〔逐位〕`0x80/0x90/0xa0` 三个特效槽设为 −15.0 dB，`0xc0` 移除声为 −5.0 dB，`0xb0` 出现声为 +0.0 dB。五个槽均会显式调用 `set_volume_db`，参见本篇 §27 和 [资源与事件映射](17-resources.md) §3.1。
- 〔观测〕启动时根节点从 `player.config` 初始化用户静音位。点按钮时翻转控制器中的用户位，再保存到配置。隐式静音参与总线计算，不影响按钮图标与存档。原版和复原端的两种图标、总线读数和写盘对照见[静音按钮、图标与总线](06-verification.md#125-静音按钮图标与总线)。

## 10. 回放：文件格式与播放器

- 〔观测〕文件采用 gzip 压缩的 UTF-8 JSONL，每行 `{"event":{"<事件名>":{…}},"tick":N}`。录制与读取经 `GraphwarGameRecorder` 和 `GraphwarReplayPlayer`，事件类型与网络层共用。
- 〔逐位〕回放目录为 `user://replays/`。旧版把相邻字符串读成了关卡录像路径。Linux `0x3b0489/0x3b0495` 从 `0x1bda84` 只取 22 字节 `user://graphwar_media/`，见 §96 的 iOS 媒体目录实参。其后 6 字节 `level_` 和 6 字节 `replay` 属按钮匹配，见 `0x3b0a03..0x3b0a20` 和 `0x3b0aa8..0x3b0ae4`。撤回关于固定文件的推论。
- 〔观测〕播放按 tick 推进，60 tick/秒。`FunctionPoints` 只传起点和末点横坐标。接收端按队伍和函数模式重算，裁剪后再次发布端点。见[验证 §65](06-verification.md#65-房间终点与录像终点)。
- 〔观测〕列表行、控件、实际播放和导出分别见 §63、§65、§89、§97。早期自建播放控件的记述仅适用于当时的客户端。
- **证据**：冻结语料 `.reference/replays/gw2-replays-snapshot/replays` = **401 份回放**（目录 403 条目 = 401 + `MANIFEST.tsv` + `SHA256SUMS`）；复算 **103 183** 条事件（单局 2…1471 条，空回放 2 份）；`DiffEqFunction` 末态 **172/401** 份（173 份出现过）；`fixtures/guardrails.json` 的 `corpus` 是逐份 sha256 指纹。
- **档位**：观测（格式、事件数、tick 推进）。
- **否证**：旧读数 400 份 / 103 104 条 / "320 份 DiffEq 局"作废 —— `320` 是 `FunctionModeInfo` 事件数，不是局数。

## 11. 联机层：真的能连服务器

- **结论**：客户端**真的能连**：TCP 真连、`u16` 大端帧真收发、7 条状态同步真解析；`ConnectingPopUp` 的 `await create_timer(1.2)` 假链路已删除，成败由 socket 事件决定。
- **结论**：开火**不再本地结算**：走 `session.submit_function(pid,text)` + `session.fire(pid)`，命中/换手/胜负全在服务端；弹道由客户端用内核复算（方向由 `end_x` 落在起点哪一侧定，画到 `end_x` 为止）。
- 〔观测〕LAN 可收发裸 `GameInfo`。一包一条，默认 UDP 42968。发侧不追加换行，详见 §93。
- **证据**：验证对象是**我们自己的服务端** `examples/serve_match`（不是原版服务器）；协议见 `docs/09-network.md` + `re/scaffold/protocol.rs`。
- **档位**：观测（收发帧）/ 推断（原版服务器是否同样行为）。

### 11.1 联机模式下"数据从服务端来"的四条判据（原归档 `139-play-online`，逐轮记录已删）

〔观测〕下表记录已退役的 `play_screen.gd` 联机实验。现行 `GraphwarLocalPlayerManager` 按连接号识别 `PlayerInfo` 所属的玩家，回合中还需排除电脑玩家。旧脚本按 `TurnInfo` 猜测身份的办法不适用于当前客户端，见[本机玩家](06-verification.md#541-本机玩家登记与队伍朝向)。

| 事实 | 值 | 档位 |
|---|---|---|
| 联机战场的实体来源 | 士兵 = `room.entities` 里 `kind=="soldier"`（坐标/队伍/生出来自 `PosInfo`/`TeamInfo`/`LifeInfo`）；障碍 = `room.obstacles`（`AddObstacle` 顺序）；**`_spawn_position()` 与内核关卡生成器在联机分支里不再被调用** | 观测 |
| "我是谁" | 服务端补了 `PlayerInfo{player_id, connection_id}`（抓包原文形状 `{"PlayerInfo":{"player_id":229,"connection_id":228}}`，逐字节测试）；拿不到时**降级**成"按 `TurnInfo` 的玩家假定"并写进状态行 | 逐位（报文）+ 观测（字段含义） |
| 士兵死亡 | `LifeInfo{alive:false}` 与 `LifeQueuedDeath` **都收**；联机下阵亡者从绘制列表去掉（服务端也在 `Match::fire` 里 `retain` 掉） | 观测 |
| 开火链 | `session.submit_function(pid, expr)` → `FunctionUpdateRequest`；`session.fire(pid)` → `FunctionFireRequest`；命中/换手/胜负全在服务端 | 观测 |

**顺带修掉的一个真 bug（结论要保留）**：`FunctionUpdateRequest` 原来只写玩家的**第一条** `PlayerState`，
于是"谁开火读谁的函数"永远读到默认值 `"0.00"` —— **客户端提交的函数从没真正生效过**
（早期端到端只提交 `"0.00"`，所以看不出来）。判据：`re/scaffold/offline_match.rs::player_info_message` 与
逐字节测试 `player_info_message_matches_the_captured_bytes`（详见 `docs/06-verification.md`）。

**档位**：观测（报文/字段），bug 是**逐位**（报文原文对拍）。

## 12. 开火表现与绘制

### 12.2 一页结论

- 〔观测〕物理键盘交给聚焦的 `GraphwarFunctionInput`。原版主场景中根节点的输入、未处理输入和未处理键盘三个处理开关均关闭，失焦时不代输入框收键。回车提交会通过 `0x4f4250` 重新聚焦。见 §32.2。
- **结论**：环 = `EntityDrawer::draw`（vaddr **`0x4b2890`**，5984 B，体 `0x4b2890..=0x4b3fea`，`0x4b3feb` 起 `int3` 填充）里 `draw_arc` ×3（调用点 `0x4b366c`/`0x4b36fd`/`0x4b378a`，GOT 槽 `0x9bc020` → 包装 `0x8abca0`），**线宽立即数 `0x1bb2b4` = f32 0.3**；实心箭头 = 多边形 ×3（`0x4b30b7`/`0x4b30e8`/`0x4b3119` → `0x4b9a70` → `draw_polygon`）。
- **结论**：箭头是**向心三角**：`P0 = C + r·(cosθ, sinθ)`、`P1 = C + (r+0.5)·(cos(θ−12°), sin(θ−12°))`、`P2 = C + (r+0.5)·(cos(θ+12°), sin(θ+12°))`；颜色**不是常量**：从哈希表取打包 `u32`（低字节 = R），三通道各 `/255`（`divps` 槽 `0x19c7c0 = {255,255,255,1}`），每个箭头 push 同一颜色 3 份。
- **证据**：`re/tools/ptr_slots.py 0x9bc020`（GOT 槽 → 包装）；立即数 `0x1bb2b4`、`0x19c7c0`；调用点逐条见上。
- 〔观测〕令 `A = tick / 120`、`d = 2π/3`。第三段弧在 `0x4b372f` 读取 `[rsp+0x198] = (A+d)+d`，第三个箭头在 `0x4b3108` 读取 `[rsp+0x180] = A+2d`。两种加法的舍入会影响绘制。三角形依次压入尖端、负偏角和正偏角三个顶点。顶点、颜色各建一个数组，各压入三次，转为两个 `Variant` 后动态调用 `draw_polygon`。
- 〔逐位〕固定时钟比较见 [待机环绘制验证](06-verification.md#252-待机环第三段弧与第三个箭头)。在同时回合的一个待发时刻，共用角度的旧库有一个像素发生变化。修正后两种模式的 18 对棋盘截图逐像素相同。此处只比较实体绘制区域，§117 的自然播放样本仍有未解释的差异。
- **否证**：`docs/06-verification.md` 早期结论"弹道是 `draw_line` 画的"作废（见本篇 §23.4 的有界穷举）。

### 12.3 实体绘制：`EntityDrawer::draw` 的图元清单（已进 Rust）

- **结论**：`draw` 对存活且轮到行动的士兵画三段弧，对其中的本地非机器人士兵再叠加三个箭头；准备圈三段弧的角度、箭头顶点、颜色取值全部按 vaddr 落进 `src/entity_drawer.rs`。
- **证据**：§12.2 的地址清单 + `fixtures/` 里的角度表；真帧像素互证。
- **档位**：观测。

## 13. 旧客户端的六处对局时序差异

- **结论**：我们手写的客户端流程（`PlayScreen.fire()` 一路）实测出 **6 处与原版不符**：① 没有效果层（碰壁/死亡都不出特效）② 曲线飞到下一次发射才清 ③ 无音效触发点 ④ 飞行中再发射会打断 ⑤ **开火当刻就判胜负并弹结算框** ⑥ 轮到 AI 后无人开火。
〔观测〕以上是早期脚本的玩家反馈，旧修法缺少当时的二进制对照。后续已切换到 Rust 控制器。复查应从相应控制器、事件顺序和渲染帧入手，不能把这些现象直接归于现行版本。

## 14. 旧客户端的临时规则

### 14.1 入房、机器人与公网目录

〔观测〕`d0608670e` 的 `client/src/app/game_state.gd` 用人数奇偶分队，从六个名字里按档位取值。队号 0 是第一队，第一名对手用的 1 是第二队。该文件在 `ed523f97` 删除。`b1990062` 删除的 `client/src/screens/lan_lobby.gd` 最后保留四条占位房间。原版画面曾出现的五条房间是另一份观测。

- 〔观测〕普通房按选队时的队伍表计数。每名玩家、每个士兵各占一项，平手进第一队。见[增减士兵时的选队](06-verification.md#667-自动分队使用哪一刻的名单)。
- 〔观测〕名字从十项中随机选择，皮肤按难度区间确定。见[取名的实际调用](06-verification.md#668-机器人取名和同号登记)。
- 〔观测〕`GraphwarLobbyControl`、`GraphwarLanVBox` 与 `GraphwarBackend` 处理动态房间目录，见 §74 和[房间行读取](06-verification.md#475-房间行何时读取人数)。目录无返回时不能假设有固定数量的房间。

〔未知〕旧登记还涉及移动端广告与内购、回放控件版式和滚动容器的取舍。旧版临时实现不能给出跨平台结论。移动端可用性需按[平台记录](19-android.md)分别核查。

## 15. `graphwar_root_node.rs` 规格（屏表 / 命令总线 / 状态分派）

〔观测〕以下列出根节点的七条主要路径，包含有项目行号与无项目行号两类入口。构造 `0x3a22f0`（`0xb20`，无 panic 锚）/ `_ready` `0x3a2e10`（`0x26d0`）/ 状态机 `0x3a5760`（`0x4f40`，20 288 B / 339 比较 / 64 直接调用，`INode::process`，含内联分支）/ 独占切屏与广告闸门 `show_screen 0x3af850`（`0x2b0`）/ 战役进度保存条件 `check_save_level 0x3afcf0`（`0x1a0`）/ 命令总线 `process_button_pressed 0x3b0830`（`0x4690`，38 个固定键和一处子串匹配，F1）/ 叠加弹窗 **`show_pop_up 0x3af700`**（仅将目标弹窗设可见，不隐藏底层屏）。Linux 中 `0x3a5ea8`/`0x3a6038`/`0x3a60dc` 均非函数入口。Android 中 `0x3a5ea8` 是 `show_screen`，后两处是其中的延后调用点。Linux 广告控制链为命令总线/状态机 → `0x3af850` → `call_deferred("create_ad_view"|"destroy_ad_view")`。（观测；`0x3a5760` 完整源码形状仍为部分观测）

### 15.1 引用根节点源码的 24 个起点

`0x3a2e10 0x3a54e0 0x3a55e0 0x3a5620 0x3a5660 0x3a5760 0x3aa6a0 0x3aa820 0x3afb00 0x3afcf0 0x3afe90 0x3b00d0 0x3b0830 0x3b4ec0 0x3b56c0 0x3b5910 0x3b5ac0 0x3b5ce0 0x3b6e00 0x3b6ed0 0x3b7020 0x426430 0x433c00 0x4f90b0`

〔观测〕[模块清单](../fixtures/module_funcs.tsv)按引用保留重叠，运行 `.reference/venv/bin/python re/tools/module_map.py --check` 可复算。`0x4f90b0` 引用了 `graphwar_root_node.rs` 第 630 行和 `graphwar_lan_vbox.rs` 的 15 个不同行。按不同源码行投票后，此起点归入后者，根节点的单归属记录为 23 条。

### 15.2 屏名字面量与屏表中的键

按 `lea rsi,[rip±X]` + `mov edx,len` 读取（观测，已纠正早期将 `ConfirmPlayExitPopUp` 误拆成 `ConfirmPlay` + `ExitPopUp` 且漏计 `ChatPopUp` 的记录）：`MainMenu 0x19fc70/8` · `Campaign 0x19fcc0/8` · `LanLobby 0x19f380/8` · `GameSetup 0x1bda32/9` · `PlayScreen 0x1bd92b/10` · `ReplayLobby 0x1bdaec/11` · `PlayerScreen 0x1bdb2f/12` · `ChatPopUp 0x1c39ee/9` · `JoinIpPopUp 0x1bdaf7/11` · `AddBotPopUp 0x1bdb02/11` · `ConfirmPlayExitPopUp 0x1bdb0d/20`（紧邻 `JoinLevelPopUp 0x1bdb21/14`） · `JoinLevelPopUp 0x1bdb21/14` · `ConnectingPopUp 0x1bda23/15` · `EndGamePopUp 0x1bda3b/12` · `DisconnectedPopUp 0x1bda73/17`。

### 15.3 `[self+0xNN]` 字段表（写入点全列）

- `+0x1704` u8 = `AppMode`（观测值 `0..=4`，构造初值 `1 = Campaign`），在 `0x3b0830` 写入（`0x3b0931`(0)/`0x3b0996`(1)/`0x3b3168`(2)/`0x3b08ac`(3)/`0x3b237f`(4)），`0x3a5760` 在 `0x3a6fdc` 按 `{1,2,4}` 分支。构造初值 `0x3a2b30 mov dword [r15+0x1702], 0x8010000`（`+0x1702=0, +0x1703=0, +0x1704=1, +0x1705=8`）。
- **Linux `+0x1705`（`逐位`/`观测`，C-09 已关闭）** 为 `Option<GraphwarGameState>`（`0..=7` 对应 8 态，空值 `8`），状态机对 `6` 与 `8` 的比较分别对应状态 `6`（`EndingGame`）与 `None`。战役在回到 `Setup` 时仍用上一帧的 `6` 检查进度，主动退出也会检查，见[docs/06 §103](06-verification.md#103-战役胜利后的存档时机)。`+0x15c8` 是捕获开关，`+0x15cc` 保存倒计数。`+0x15d0` 和 `+0x15d8` 保存提示的到期秒与纳秒，后者为 10⁹ 时表示尚未设置。`+0x1638` 是屏表起点，`+0x1650` 是长度，`+0x1668` 持有后端。其余构造期字段见[初始化记录](06-verification.md#102-根节点与玩家档案初始化)。
- 〔观测〕对局进行态之间切换时，普通对局保持已打开的确认框，回放模式重新显示对局屏。Linux `0x3a71bc` 的上一状态掩码为 `0x83`。〔逐位〕macOS 写入的空状态是 `0xff`。跨平台分支和回环对照见[回合状态与退出确认框](06-verification.md#117-回合状态与退出确认框)。

### 15.4 `0x3a2e10` `_ready()`（观测）

`get_node` 取 `"ScreensControl"`（`0x1bd935`）、`"IAP_holder"`（`0x1bd943`）、`"Ad_holder"`（`0x1bd94d`），并 `upcast_ref` 至 `GraphwarButton`/`GraphwarFunctionInput`/`GraphwarAdSwitch`；连接权限、内购及事件信号并写入 `+0x1638`/`+0x1668`/`+0x16c8`（`0x9bb030` 槽名未定，信号连接为强推断）。

### 15.5 `0x3af850` 广告可见性闸门与 `0x3af700` `show_pop_up`（观测）

〔观测〕屏幕表保存 `Gd<CanvasItem>`。从 `Control` 父节点收集时跳过普通 `Node`，同名的后一个可绘制节点替换先前的值。再次收集保留未覆盖的项。15 个原场景根均为 `Control`，混合类型和重复收集的反例见[屏幕表复核](06-verification.md#2491-收集和切换)。

〔观测〕`[rdi+0x18]` 是屏表长度，空表时返回。先检查名字长度，再通过 `0x9baa10` 调 `bcmp`。`background` 与 `PlayScreen` 有专门分支。进入原先不可见的 `PlayScreen` 时延后调用 `destroy_ad_view`，离开可见的 `PlayScreen` 时延后调用 `create_ad_view`。两个分支都检查第 4 个参数是否带有 `Ad_holder`，随后通过 `0x9ba978` 更新可见性。确认购买时另有 `0x3aff82` 延后调用 `destroy_ad_view`。`0x3af700` 只显示指定弹窗，保留底层屏。两条路径共用屏名哈希表，切屏按实占桶遍历，弹窗直接查键。原版三端机器码试验见[玩家构建与屏表](06-verification.md#101-玩家构建与屏表)。另见[公开方法与平台回调](06-verification.md#96-公开方法与平台回调)。

### 15.6 `0x3b0830` 命令分派

〔观测〕Linux `0x3a5760` 循环中的 `0x3a6d7d` 调用 `GraphwarRootNode::process_button_pressed`。根节点匹配 38 个固定键和一处 `level_` 子串。未命中时 `0x3b2266` 把完整字符串交给 `GraphwarBackend::button_pressed`，后者另认 `start_game` 和 `fire`。`add_bot_0` 到 `add_bot_5` 是六个固定键。`add_bot_6` 进入后端后返回，未触发加人或切屏。详见[验证 §112](06-verification.md#112-本地开房与按帧收包)。

〔观测〕`src/graphwar_root_node.rs` 中的 `ButtonCommand` 与 `classify_button_command` 表达分派，`CommandBusHost` 表达对其他模块的调用。`Command` 的旧 12 项表仍供 `re/scaffold/root_node_class.rs` 使用。`tests/root_foundation_truth.rs` 回归覆盖命令名与控制器操作，未逐项比较全部分支在 Godot 的副作用。

### 15.7 `0x3a5760`：状态机骨架 + 三条外部接线（部分观测）

入口依次检查 `+0x1702`、`+0x15c8`、`+0x15cc`、`+0x1703`、`+0x1650`，查 `screens["PlayScreen"]`。截图和两种视频的 OS 比较、相册调用见[验证 §94](06-verification.md#94-相册调用和根节点析构)（观测）。调用 `play_screen_control`：`0x3dcbb0`、`0x3b0830`、`0x3da130`（胜负横幅）、`0x3d9b50`（回放视图）。该入口不直接调用 `lan_vbox`。

### 15.9 本节没解出来的

〔观测〕Linux `readelf -Wr` 在 `0x9baa10` 给出 `bcmp@GLIBC_2.2.5`。主场景 `VBoxContainer/ScreensControl` 下有 15 个直接子屏。回收场景中 12 份引用 `AdContainer.gd`。〔未知〕`0x3a5760` 内联前的完整源码边界。

### 15.10 实现侧（落码清单）

〔观测〕`GraphwarRootNode` 直接定义于 `src/graphwar_root_node.rs`。主场景启动时设置窗口方向、查找函数框和棋盘、收集按钮与屏幕、创建各控制器，最后连接权限与购买信号并填写版本标签。空根节点合成场景的辅助方法在 `re/scaffold/`。顺序、输入去向和鼠标命中见[启动场景对照](06-verification.md#198-根节点启动时的窗口方向与控件绑定)。纹理路径和构造见[纹理构造对照](06-verification.md#191-纹理构造函数与按钮查表参数)。

- **〔Wave 3 Batch 3A 已完成：MainMenu / Campaign / JoinLevelPopUp / 小弹窗整屏切换〕**：`GraphwarRootNode::ready` 按原版序挂载活体 `GraphwarCampaignControl`（直接以 `FileAccess` 读写 `user://campaign.save`，无尾换行且开机不自动建文件，逐个设置按钮可见性，见[战役存档与退出实测](06-verification.md#251-战役控制器与退出时的关卡键)）与 `ButtonManager`（DFS 前序 `find_buttons` + `+0x40` 原生闭包推入 `mpsc` 通道，由 `GraphwarRootNode::process` 排空并分派 39+2 命令总线；`0x3aae60`/`0x3b70b0` 升至 F1），直接填充 `VersionLabel`（`"2.0.60"`）与 `JoinLevelPopUp`（含 `level_10` 弹窗 `Some(4)` 清图标特异点），经可重入安全的 `AppBridgeAction` 桥接尚未迁移的屏。已删除 10 个仿制 GDScript 文件共 **599 行**（`campaign.gd`、`join_level_pop_up.gd`、`app/campaign.gd`、`main_menu.gd`、`add_bot_pop_up.gd`、`confirm_exit_pop_up.gd`、`connect_popups.gd`、`connecting_pop_up.gd`、`disconnected_pop_up.gd`、`join_ip_pop_up.gd`），并从 `store.gd` 退役 `[campaign]`/`campaign.save` 与从 `app.gd` 退役命令分发。Xvfb 1920×1160 实测 `MainMenu` / `Campaign`（空档与 `level_9` 预置）/ `JoinLevelPopUp`（`level_0` 与 `level_10`）全屏 `tol>32: 0 px`，`JoinIpPopUp`/`ConnectingPopUp`/`DisconnectedPopUp`/`AddBotPopUp` 弹窗面板内 `tol>32: 0 px`，`user://campaign.save` 与原版 2.0.60 逐字节一致（验收见 `tests/campaign_cutover_truth.rs`）。
- **〔Wave 3 Batch 3C 已完成：LanLobby / ReplayLobby / GameSetup / ChatPopUp + LAN UDP / Broker TCP 整屏切换〕**：已迁入纯文本 `recovered-src/{game_room_entry,team1_entry,team2_entry}.tscn` 与 `SoldierIconMarginContainer.gd`（及 `.remap`/`.svg.import`），删除 **13 个文件共 1,852 行**（`lan_lobby.gd 358`、`replay_lobby.gd 205`、`game_setup.gd 392`、`chat_pop_up.gd 75`、`net/discovery.gd 165`、`net/broker.gd 165`、`app/replay_index.gd 50`、`src/_scaffold/lan_v6_class.rs 437` 及 5 份 `.uid`；`src/_scaffold/replay_meta_class.rs` 因 Wave 4 `replay_file.gd:194` 暂留）；在 `GraphwarRootNode` 上挂载活体 `LiveLobbyControl` + `GraphwarLanVBox`（`res://game_room_entry.tscn`、`"  {n}  "` 计数、原生 `JoinButton` `+0x40` 闭包、`GraphwarBackend` 活体 UDP `42968` + Broker TCP `Setup` 过滤）、`LiveReplayScreenControl`（主线程每帧 1 条 `res://replay_entry.tscn` 加载器）与 `LiveSetupControl`（`team1_entry`/`team2_entry`、4 条目按钮闭包、3 信号、7 设置按钮、3 态聊天图标 + 逆序 `ChatBox`、`user://local_ip.config` 金丝雀、`RankRequest(66)->RankInfo(67)->res://ranks/rank_<n>.svg` / `res://hats//no_hat.svg`），并将 `GwThemeFactory.build()` 从 `Main` 移回 toast/debug 标签对齐 `recovered-src/main.tscn`（验收见 `tests/wave3c_cutover_truth.rs`）。当时的画面对比见 §6.1。
- **〔Wave 4 Slice 2 / 3A / 3B 全面收官（C-15 关闭）〕**：活体 `GraphwarPlane` 5 绘制器与 `GraphwarFunctionInput`（§23.7）、60 Hz `GraphwarBackend::process` 全四模式运行时以及纯原版 `recovered-src/main.tscn` 入口切换均已落地，`client/src/` 零仿制 GDScript（最终 Xvfb 全量对拍表见 §58）。

#### 15.10.1 落码清单（与原版分母对照）

〔观测〕`fixtures/function_coverage.tsv` 第四列为 `graphwar_root_node.rs` 的 23 条 Linux 行号记录中，第七列 15 条 F1、8 条 F3。F3 的 `sub` 列含 6 条 `na:gdext-glue` 和 2 条 `noname`。按 `na` 列核对，8 条均为扩展胶水。§15 开头的七条主路径中，构造、切屏和弹窗没有上述行号记录。分母与判据见[现行统计口径](00-status.md#21-函数级进度)。

```bash
awk -F '\t' '$4=="graphwar_root_node.rs" {count[$7]++} END {for (k in count) print k,count[k]}' re/fixtures/function_coverage.tsv
```

## 16. `graphwar_setup_control.rs` 规格（37 个锚函数 / 四格模式 / 时间档 / 玩家条目）

- **结论**：本模块 4 个滚动字段是四格模式：坐标轴 `+0x3a`（4 档）/ 函数 `+0x38`（2 档）/ 回合 `+0x39`（2 档）/ 时间 `+0x3b`（6 档）；图标由 `0x4c9190` 构造，其中非字符串键 45 条（四格模式占 14 条），玩家条目 = **5 个士兵槽 + 4 个按钮**。
- **结论**：时间档 = 30s/1m/2m/3m/5m/∞（判别值 0–5，线上名 `Timer30s…TimerInf`），**显示规则 = 时长 − 1 秒**（`02:59`/`01:59` 真帧观测），房间初值 `Timer1m`（两条独立证据：按键实验 + 首个 `GameInfo`）。
- **证据**：`fixtures/setup_control_anchors.tsv`；`src/graphwar_setup_control.rs` 上的 Location 字面量 `0x1a4a55`（`.data.rel.ro` 里 70 个 `R_X86_64_RELATIVE` 槽全部指向它）。
- **档位**：观测（函数归属、图标表、时长）/ 推断（30 s 与 5 m 的显示标签、无限档标签**未知**）/ 逐位（图标 id 表、名字表）。

### 16.1 分母：37 / 70 / 21 —— 三个数各有各的口径

- `37` = 本模块可归属函数（`fixtures/module_funcs.tsv`）；`70` = 指向 `src/graphwar_setup_control.rs` 的 Location 槽数；`21` = **跨模块去重后**的锚数。两个口径都钉成常量并在测试里钉住。
- 〔观测〕旧版 `re/tools/class_probe.py` 的 `Index.funcs_ref_slot()` 把 `xrefs.pkl` 中已经是虚址的 `t[0]` 再过一次 `off2va()`，令 `.text` 中的引用点偏高 `0x1000`。旧输出 23 个函数，与 37 个归属只重合 6 个。现由 `funcs_of_loc` 在虚址空间处理。

#### 16.1.1 `class_probe.py` 偏移 `0x1000` 的具体症状

- 复算三步：① 取 `addend == 0x1a4a55` 的 `R_X86_64_RELATIVE` 槽（70 个，全库只有这一份字面量）② 每槽 `+8` = 长度（必须 29）、`+16` = `(line,col)` ③ 按 `(line,col)` 归函数 → 与 fixture 逐条相同。

### 16.2 37 个函数的分工与场景证据

- 〔观测〕有 6 个 gdext 虚方法或属性入口（槽 `0x9bb670`、`0x9bb678`、`0x9ba278`、`0x9ba280`、`0x9ba288`、`0x9ba290`）。准备页由 `src/graphwar_setup_control.rs` 的 `GraphwarSetupControl` 驱动。`SetupControlCore` 与 `SetupControlHost` 用于离线检查。下列地址均为 Linux，其他平台的证据限于各对照所列范围。
  - `0x4c1e40`（`update_name`：`PlayerNameLabel`）、`0x4c2140`（`update_rank`：`RankIcon` 三互斥分支，缺省 `"res://hats//no_hat.svg"`）、`0x4c2b90`（**`is_leader_local`**，非早期误记的“模式面板同步”——对 `GraphwarPlayerManager` 取最小 `connection_id` 首个玩家并核对 `local_player_ids`）、`0x4c2ef0`（`update_soldiers`：Team1 右到左 `n-4, +1`、Team2 左到右 `n, -1`）、`0x4c1ae0`（`clear_state`：清 `ChatBox`/重置聊天图标/隐藏 `ChatPopUp`，保留 `chat_messages`）。
  - **4 条玩家条目按钮原生 `+0x40` 闭包（`connect_entry_buttons 0x4c4c20`）**：直接压入 `GraphwarButton.callbacks`（`+0x40`，不走 Godot 信号）——`ChangeTeamButton`（tag 11，`0x4c5b50`，18 场景对拍 `re/tools/entry_change_team_oracle.py --check`）、`RemovePlayerButton`（tag 12，`0x4c5d60`）、`AddSoldierButton`（tag 16，`0x4c5c00`）、`RemoveSoldierButton`（tag 17，`0x4c5cb0`），结束时重置 `prev_is_leader_local = None`。
  - **3 个 Godot 信号回调 + 7 个设置按钮原生 `+0x40` 闭包 + 2 个事件订阅（`ready 0x4cf670`）**：`RoomNameLineEdit.text_changed -> on_text_change 0x4c27f0`、`self.visibility_changed -> on_visibility_change -> call_deferred("force_title_update") 0x4c4850`、`ChatLineEdit.text_submitted -> on_chat_submitted 0x4c44b0`；4 模式按钮（tag 18..21）+ `LockButton` + `ChatButtonSetup`/`ChatButtonPlay`（3 态 `ChatIconState`：`0=no_chat.svg`, `1=view_chat.svg`, `2=no_chat_new_chat.svg`）；订阅 `game_state_info_event`（`Setup=1` 置 `ip_dirty`）与 `chat_message_event`（状态 0 时双按钮切未读 `2`）。
  - **主循环 `process`**（`0x4d3180`）更新两队玩家行、房主按钮权限、模式和锁按钮、房名与聊天。可见性分支后才处理 `ip_dirty`。加入房间直接显示连接地址，建房时只有本机 IP 探测成功才换地址，保留连接端口。配置标志和失败分支见[地址对照](06-verification.md#196-准备页的连接地址与本机探测)。
  - 〔观测〕原场景 `res://GameSetup.tscn` 经 `.remap` 指向 `client/scenes/screens/game_setup.tscn`，子节点直接使用 `GraphwarSetupControl`。Wave 3 Batch 3C 删除旧 GDScript 控制器时，在 Xvfb 1920×1160 上测得 `game_setup` 和 `add_bot` 排除随机端口后差异为 0 像素，`chat_popup` 浮层差异为 0 像素（当时的截图范围见 §15.10）。

#### 16.2.1 `0x4cf670` 的 11 个 `get_node` 实参（观测）

- 按 `0x4cf670` 的实际查找顺序，11 个目标依次是 `RoomNameLineEdit`、`AxisModeButton`、`FunctionModeButton`、`TurnModeButton`、`TurnTimeButton`、`LockButton`、`ChatButtonSetup`、`ChatButtonPlay`、`ChatPopUp`、`ChatBox`、`ChatLineEdit`。玩家名、段位和士兵图标由玩家行更新函数查找。
- `0x4cf96f` 把 `visibility_changed` 接在准备页自身。两个输入框各接一条信号，按钮另写原生回调表。`0x4d0a7b` 和 `0x4d0cde` 分别向后端订阅 `game_state_info_event` 与 `chat_message_event`。事件与每帧更新共用节点里的 `SetupControlCore`。[准备页自身的 `ready`](#100-准备页的请求时机)完成按钮和订阅装配。接收者、图标写入顺序及缺节点分支见[验证 §36](06-verification.md)。

### 16.3 四格模式：两张逐位表

#### 16.3.1 图标 id 表（`0x4c9190`，FDE 长 `0x6122`）

〔观测〕此处为整个 `GraphwarTextureLoader::new`。到下一个起点的距离 `0x6130` 含尾部填充。完整加载次序和 12 张表见 [验证 §97](06-verification.md#97-房间模板和贴图加载器)。准备页自身在 Linux `0x4cf471` 和 `0x4cf494` 取得两个 `PackedScene`，在 +0x1d0 和 +0x1e0 持有到节点释放。玩家进入时从对应模板实例化。

- Axis `+0x3a`：id 0–3 = `axis_option_0..3.svg`（len 23，`call 0x4b1c80` @`0x4c9205/0x4c928b/0x4c9314/0x4c939d`）；Function `+0x38`：0=`fx_option.svg`(19) / 1=`dx_dy_option.svg`(22) @`0x4c9493/0x4c9519`；Turn `+0x39`：0=`turns_sequential.svg`(26) / 1=`turns_simultaneous.svg`(28) @`0x4c960f/0x4c9695`；Time `+0x3b`：0–5 = `turn_30s/1m/2m/3m/5m/inf.svg`（len 18/17/17/17/17/18）@`0x4c978b…0x4c9a35`。
- ⚠️ `turn_30s.svg` 与 `turn_inf.svg` 在 `.rodata` 里与邻居首尾相接（`0x1c3236`/`0x1c328c`），`strings` 会粘成一条 —— 只有按长度立即数切才对。

#### 16.3.2 名字表（`.data.rel.ro` `0x9626f0`…`0x9627a0`，12 项）

- 12 个 `(ptr,len)` 连续排列 = "判别值 → 线上名"（`OnlyMain` @`0x962720`、`Timer30s` @`0x962750` 都夹在别的结构中间，判据是槽 `+8` 的长度字段）。

### 16.4 时间档：时长 / 显示 / 循环

- 判别值 0–5 → `Timer30s`(1800 tick) / `Timer1m`(3600) / `Timer2m`(7200) / `Timer3m`(10800) / `Timer5m`(18000) / `TimerInf`（无截止，`end_of_turn_tick` 发 0）；时长来源见真实抓包（`docs/14-turn.md`，已落 `src/graphwar_tick_handler.rs`）。
- 〔观测〕对局界面按计时开关决定是否读取截止时刻。有限时先算 `rem = end.saturating_sub(now_tick)`，再向下取整到整秒，按 `MM:SS` 显示。还剩 59 tick 就显示 `00:00`。3 分钟、2 分钟档的实帧中见过 `02:59`、`01:59`，也见过 `00:04`、`00:00`。30 秒和 5 分钟档共用同一计算路径，未另采首帧。
- 〔逐位〕无截止时刻且有回合上限时（含 11 个战役关），显示 `limit.saturating_sub(turn_count)`，宽度至少 5，居中。两者皆无时写五个 ASCII 空格（Linux `0x1bf8bb`）。正式客户端在 `GraphwarPlayScreenControl::process` 内分别生成文字。`format_timer_label` 只用于离线模型，详见[三条路径](06-verification.md#467-计时标签的三条路径)。
- `TimeMode` 切换循环顺序已由跨平台对拍验证为 `+1 mod 6` 正序（`0x4765f0`，见[准备页请求的状态检查与模式切换](06-verification.md#124-准备页请求的状态检查与模式切换)〔逐位〕）。

### 16.5 初值：新建房间（观测）vs 战役关（逐位）

- 新建房间 = `ROOM_DEFAULT_OPTIONS`（`time = Timer1m`，由 §2.1.10 按键实验与首个 `GameInfo.time_mode` 两条独立证据钉住）；战役关的模式/时间来自关卡数据（`docs/10-campaign.md`，逐位）。

## 17. `graphwar_game_client.rs` 规格（36 个可归属函数的分类 + 两条命令链）

- **结论**：36 个可归属函数 → 8 类；两条硬链是**命令入口** `0x514a10`（只认 `start_game` → 投 `Event` #31、`fire` → 转 `0x516510`，其余立即返回）与**事件装配** `0x517690`（22 个管理器与 69 条原版订阅，其中本机玩家的 3 条直接内联）。
- **结论**。`add_bot_0..add_bot_5` 六个分支把 **3/10/25/100/250/1000** 传给 `request_add_bot`（`0x516970`）。
- **证据**：判别值立即数 16 处（如 `0x4d8a4b`）+ `call *0x9bac80`（`0x3d3530`）；`docs/16` §15.3 里记成"play 侧控制器"的 `[+0x1668]`，被调方法其实落在**本模块**（`0x514a10`/`0x515590`/`0x5159a0`/`0x516970`…）。
- **档位**：观测（分类、立即数、`lea`+长度）；`0x516fd0` 已归到 `GraphwarGameClient::wait_for_players`。

### 17.1 一页结论

- 8 类分布：请求事件构造 **16** / 连接与后端 5 / 状态查询 4 / 对局内动作 3 / setup 回调 3 / 回放·远端 3 / 命令入口 1 / 事件装配 1；"16" = 8 种请求事件 × 2 份实例化。

### 17.2 客户端的构造与本机身份

〔观测〕`0x514f6f` 回放、`0x51560b` 本地联机与 `0x5159c2` 远端联机都通过 `0x9bc458` 进入 `0x517690`，第三实参都是后端 +0x1d0 的玩家配置。回放传入 `[::1]:0`，不启动连接。槽 2 和槽 3 分别持有连接处理器与本机玩家管理器。实际回放按钮回退时保留客户端，分析用绝对回退重建客户端并复用同一玩家配置。

〔逐位〕在 [验证方法 §20](06-verification.md#20-客户端构造事件队列与连接路由) 的输入中，重复收到 7 会替换本机连接号、清空 id 并请求玩家。13 只接收本连接名下的玩家，重复 id 仍追加，14 删除全部相等项。仅空表的首次追加有机会发出 59、50、52、54、66。前四个字段来自 `name`、`saved_skin`、`saved_face`、`saved_hat`，最后读取关卡并在缺失时发送 `Some(0)`。〔观测〕首次为电脑玩家或无配置则保留已追加的 id，跳过资料发送。

### 17.3 分类：8 类（每类一句话 + 证据）

- ① 构造 `{tag=0x8000…|判别值, +0x8=i32}` 的 0x48 字节 `Event` 并 push 进 `[[self]+0x1f8]` 的 `Vec`（`+0x18`）；② `0x515590`/`0x5175b0` 构造 `Event` **#22 `game_name_request_event`**，`0x515590`/`0x5159a0` 直调 `graphwar_backend.rs`；③ 状态查询一律「取 `+0x40` 句柄 → `incq 0x10` → 调内层一次 → `decq`」，内层 `0x46aa50`/`0x46aea0`/`0x46b180`；④ [输入请求](#101-编辑与提交的生效时机)的 `0x516510`（提交时先更新、再选玩家）、`0x516ad0`（更新文本）、`0x516fd0`（等待本连接的玩家入表）；⑤ `0x516970` 从[连接处理器](06-verification.md#68-按类型读取模块和请求添加电脑玩家)取连接号，与 `add_bot_N` 的等级一起发 9，`0x5172d0`/`0x517490` 的槽只被 `graphwar_setup_control` 读；⑥ `0x3d6080`/`0x3d7380`/`0x3d7630` 体内同时引用本模块与 `graphwar_replay_player.rs` 的 Location（`0x3d7380` 还直调 `graphwar_remote_event_handler.rs` 两次）。

### 17.4 `0x514a10`：命令入口（观测，逐条立即数）

- `514a33 movabs $0x61675f7472617473,%rax`（`"start_ga"`）+ `514a44 xor $0x656d,%rcx`（`"me"`）⇒ `start_game`；`514a23 cmpl $0x65726966,(%rsi)` ⇒ `fire`。`start_game`：`514a50` 取 `[self+0x1e0]`（空则返回）→ `514a73` 组 `0x800000000000001f` → `514a84 call *0x9bac80`。
- 谁调它（槽 `0x9ba890` 的 5 个引用点，全是 `call *0x9ba890`）：`0x3b2266`（命令总线 `0x3b0830` 的兜底分支，前面 `3b2242 mov 0x1668(%rbx),%rbx`）、`0x3a55f7`、`0x3a5637`、`0x3b6e1e`、`0x3b703e`。

### 17.6 `add_bot_0..add_bot_5`：命令总线转给本模块的 6 条键（观测）

- 六条键分别传 **3 / 10 / 25 / 100 / 250 / 1000**。`0x516970` 取得连接号后发送 `NewBotRequest`（tag 9），见[按类型读取模块和请求添加电脑玩家](06-verification.md#68-按类型读取模块和请求添加电脑玩家)。下行 `BotAdded`（tag 10）才按等级分档并登记玩家，见[机器人登记的取值与借用](06-verification.md#664-机器人登记的取值与借用)。

### 17.7 房间按钮的请求链

〔观测〕Windows COFF 在后端与客户端各保留八个玩家行或模式请求方法。换队时后端方法为 `request_team_change`，客户端为 `request_change_team`。锁按钮走 `request_lock_change`，房间名由 `set_game_name` 接管。函数输入由 `function_text_update` 复制缓存。回车和发射按钮读取触发时的副本。无客户端、缓冲开关与原版入队对照见[验证 §107](06-verification.md#107-准备页请求与事件缓冲)。

### 17.9 回放播放器与客户端的分工

- 〔观测〕`0x3d6080`、`0x3d7380`、`0x3d7630` 分别是 `GraphwarReplayPlayer` 的切换暂停、逐帧播放和查询暂停。共享的客户端模块查找产生了跨模块 Location。复跑见[验证 §31](06-verification.md#31-回放播放与检查点)。
- 〔观测〕后端在客户端和播放器同时存在时转发暂停、单步和检查点导航，读取下一剪辑点只查播放器。客户端在 `inject_event` 时直接交付事件，`process_events` 另行处理队列。Windows 方法边界、Linux 重复安装录制器实验和两个场景版本的按键对照见[验证 §106](06-verification.md#106-回放控制和录制器替换)。

## 18. `axis_drawer.rs` / `effect_drawer.rs` 规格（坐标轴网格 + 特效状态机）

- 〔观测〕`AxisDrawer::draw` 在 `0x4e05b0`。`EffectDrawer` 的入口为 `draw 0x4e1520`、`ready 0x4e25b0`、两个闭包 `tick_event 0x4e2a30` 和 `effect_info_event 0x4e2d50`、`process 0x4e2f80`，组的步进在 `0x4eb450`。`EffectData::new` 在 Linux 为 `0x4ea690`，由 `0x3cb184` 调用，对应 Android `0x44486c`。
- 〔观测〕`AxisDrawer::draw` 先 `draw_set_transform(pos = size×0.5, rot 0, scale (W/50, −W/50))`（`0x4e0630..0x4e0667`，槽 `0x9bc018`），再 `draw_rect((-25,-15,50,30), 白, filled, width −1, aa false)`（`0x4e069f..0x4e06ca`，槽 `0x9bc028`）。细网格与粗网格均画到左右、上下四条边，主轴先竖后横（`0x4e0b02 → 0x4e0b62`）。网格、主轴在同一坐标上可重复画线，见[坐标轴原版回调](06-verification.md#320-坐标轴从构造到首次绘制)。
- 〔逐位〕Linux、Android 和 macOS 双架构的回调在 8 组输入上给出相同的画布指令和浮点位串，含宽度为零时的负零纵向缩放。原始入口和运行时检查见[验证 §57](06-verification.md#57-四份坐标轴实现)。
- 〔观测〕原版 `0x4eb450` 到共同出口 `0x4eb81c` 之间含两条积分路径。跳表分支属于同一个函数。组和粒子的已知字段对照见 [06-verification.md](06-verification.md) §34。

### 18.1 粒子组在场景中的时序

〔观测〕登记表、待启动编号和活跃组各有自己的寿命。受控时钟回绕时，登记过期的编号能留在待处理表中。同号再登记后，两次构组只留下一个结果，却都会消耗随机数。见[登记过期与延迟启动](06-verification.md#649-特效登记过期后绘制器还在等谁)。

〔观测〕`EffectDrawer` 每次通过场景树寻找 `GraphwarRootNode`，从根节点取得后端。绘制器在 `ready` 注册两个捕获自身的回调。第一个只把事件 44 的 ID 放入待处理表。第二个在事件 0 到达时用缓存的时钟和障碍管理器推进活跃组，无需重借后端。`process` 每帧查当前客户端，按最新记录建组，已过起点的组执行一次快进。没有客户端则只清空活跃组。`GraphwarPlane::clear_state` 替换活跃组表，待处理 ID 和缓存的管理器都保留。动态棋盘查找、清场、借用与随机源的对照见[验证记录](06-verification.md#177-动态棋盘的根节点与粒子步进)。

〔逐位〕已知粒子字段的受控数据见 [06-verification.md](06-verification.md) §34。〔观测〕实机 `re/tools/replay_roundtrip.gd` 验证停在第 1 刻时无组，单步至第 3 刻后下一帧才创建 7301，连画两帧仍保持同一粒子状态。第 11 刻转相，第 12 刻创建 7302。切换回放和断开连接均经过原场景。〔未知〕原版现场随机流、组间遍历顺序和最终像素不在这项检查内。

### 18.2 每帧重新读取视角和时钟

〔观测〕Linux `0x4e1520` 在没有客户端时直接返回。有客户端时先读尺寸和队伍视角，再发一次变换，然后查该客户端的时钟。即便组表为空也会发变换。绘制各粒子期间仍共享借用后端和时钟。根节点不再单独给特效层设置镜像。缓存时钟的用途限于步进和诊断。实机借用计数和两组近共线三角形的引擎诊断见[粒子绘制实测](06-verification.md#176-粒子绘制的调用顺序与三角剖分)。

〔逐位〕四种圆、两种线和三角形的参数见 [七个分支的原版记录](06-verification.md#35-七种粒子相位的绘制参数)。诊断单粒子缺少组中心时取原点。`client/tools/draw_classes_check.gd` 用真实爆炸组检查每次绘制调用 64 个三角形和 16 个圆，另逐一检查七相位。

## 19. `graphwar_button.rs` / `graphwar_long_press_animation.rs` 规格

- 〔观测〕Linux `GraphwarButton` 的六个入口为 `init 0x4e3e00`、`ready 0x4e3f20`、`process 0x4e42a0`、`button_down 0x4ef390`、`pressed 0x4ef560`、`button_up 0x4ef6a0`。`ready` 依次连接 `pressed`、`button_up`、`button_down`。`0x4e40da` 经 `0x9bc158 → 0x8ae770` 取父节点。`0x4e411d` 在父节点的子树中递归查找名为 `AnimationRect` 的 `ColorRect`（`0x3aed10 → 0x448780`）。同名但类型不符时继续搜索，结果写入 `+0`。
- 〔观测〕`+0x18` 是另一个可选句柄。仅该句柄存在时，按下会第二次读钟、写动画对象的 `+0x18/+0x20` 并请求重画，释放写纳秒哨兵 `10⁹` 并请求重画。该句柄在场景中的赋值来源〔未知〕，对拍通过注入对象覆盖分支。详情见 `re/tools/graphwar_button_oracle.py`。
- 〔观测〕`+0x60/+0x68` 保存按压时刻。长按文本非空时，`process` 在第一次处理按压时先复位再派发，按压期间只发一次。`init` 写入 500 ms（`+0x50/+0x58`），上述六个方法没有用它筛掉短按。这一点在五份平台映像与 Linux 实际按钮上均可复验。Windows 的 `add_pressed_callback`、两种空值编码与信号观测见[docs/06 §104](06-verification.md#104-按钮的字段和回调顺序)。
- **证据**：arm64 `2.0.60` `.symtab` 定名（`GraphwarButton::button_down @0x448470`(436 B) / `pressed @0x448624`(300 B) / `IButton::init @0x43eb08`(280) / `ready @0x43ec20`(868) / `process @0x43ef84`(336)）；属性表 = `0x4e4ac0`（640 B，`__register_exports` 成对给出）；`init` 另有 gdext 通用样板 `0x920850`。
- **档位**：观测（偏移 + 立即数）/ 推断（**字段名**）。
- 〔观测〕历史 `name_to_addr.tsv` 为候选。[注册表](../fixtures/gdext_registration.tsv)实测按钮、动画的 `__register_methods` 分别为 `0x4e0e60/0x4d7bc0`，`__register_constants` 为 `0x4e0fe0/0x4d7d40`。`0x4e8230/0x4bd650` 登记 `InherentImpl`，`0x4e83d0/0x4bda50` 写入回调表。按钮的三个临时回调留到父树查找结束才逆序释放，见[长按按钮的调用顺序](06-verification.md#197-长按按钮与圆弧绘制的源码边界)。

### 19.7 `GraphwarLongPressAnimation::draw`（`0x4d8100`）

〔观测〕层级和重绘由另外两个虚回调负责。`ready` 把本控件的 Z 设为 10。`process` 仅在启动时刻存在时调用一次 `queue_redraw`，不累计帧间隔，也不清除启动时刻。Linux 的虚派发入口 `0x42da30`、`0x430bf0` 与 Windows 的独立方法相符，详见[docs/06 §104.4](06-verification.md#1044-长按动画的层级和重绘)。这些观测来自单独创建的长按控件，不能据此给 `FireButton` 增挂控件。

〔观测〕纳秒槽等于 `10⁹` 时直接返回，连父节点也不读取。活动时两次取父节点并转为 `Control`，位置和尺寸分别取自父控件。四个错误出口为 `:52:55`、`:52:86`、`:53:56`、`:53:87`。主窗口宽度经 `0x9bc1b0 → 0x89da80` 读取，先做有符号整数除二，再同本节点的全局横坐标（`0x9bc1b8 → 0x8920e0`）比较。严格在中线左边时向右绘制，否则向左绘制。

〔逐位〕`0x4d8485`、`0x4d84ed` 经 `0x9bc020 → 0x8abca0` 调用 `draw_arc`。黑白两弧均用 30 个点、关闭抗锯齿。白弧宽度为 `h/3`，半径为 `h/2 - (h/3)/2`，黑弧角度两端各加宽 `(0.2 × 白弧宽度) / 半径`。保留运算顺序和单精度舍入。角度由经过秒数乘 `4π` 得出，用双精度与 `2π` 比较。恰好 500 ms 仍绘制，严格超过时先画后停。`re/tools/long_press_oracle.py` 捕获每个实参，零高度的 NaN 仅比较类别。引擎光栅化结果不在此对拍范围。另以[同一引擎捕获实参](06-verification.md#1972-按压与动画各有时钟)核对两个方向、500 ms 及其前后 1 ns。

## 20. `graphwar_ad_switch.rs` 的方法、字段与注册

〔观测〕[Linux 类表](../fixtures/classdb_bindings.tsv)记录两种调用方式。每格按包装入口 → 类型派发体列出，地址属于 Linux 2.0.60。两行分别返回 `bool` 和 `GString`。

| 方法 | ptrcall | varcall |
| --- | --- | --- |
| `are_ads_enabled` | `0x4f02b0 → 0x422ab0` | `0x4f0520 → 0x42b7e0` |
| `get_ad_unit_id` | `0x4f0370 → 0x42e920` | `0x4f0430 → 0x42e500` |

- 〔观测〕基类之后有一个初值为 1 的字节，64 位发行库内偏移 `+0x18`。复原端称其为 `owned`。字符串派发体引用 `0x1c43ff` 的 38 字节常量。
- 〔观测〕`GraphwarRootNode::purchase_confirmed` 和 `purchase_denied` 写入开关字段。Android 分别在 `0x3a658c` 写 1、`0x3a61b0` 写 0，Linux 在 `0x3aff26`、`0x3afb8e`。原版 Linux 类表没有 `owned` 或 `ads_slot` 属性。
- 〔逐位〕Android 从字段取反。Linux、Windows、Mac 双架构的成功返回值均为 false。五份原版指令执行见[§96](06-verification.md#96-公开方法与平台回调)。〔未知〕iOS 取值。

### 20.5 六个有源码行号的注册入口

〔观测〕[注册表](../fixtures/gdext_registration.tsv)将 `0x4e98e0`、`0x4e9af0`、`0x4e9c90`、`0x4e9730` 分别指认为类、固有实现、接口实现和写入器的初始化入口。另两条 `0x4e5100`、`0x4e5280` 是 `__register_methods` 和 `__register_constants`，方法与常量回调分别落在 `0x500b60` 和 `0x500570`。六条的计数只适用于[有行号起点](../fixtures/function_coverage.tsv)。§35.4 另列 Android 符号，其中包括两个数据符号。

〔观测〕Linux 和 Android 上的两种调用都独占借用，详见[开关调用对照](06-verification.md#386-广告开关的两种方法调用与可变借用)。复原端的挂树类保留 `Base<Control>` 和这一个字节。64 位 release 的实例为 32 字节。调试构建按实际基类大小检查字段偏移。[纯状态模型](../scaffold/graphwar_ad_switch_model.rs)只在研究构建提供。[无头检查](../../client/tools/base_classes_check.gd)在默认状态和拒绝回调后分别比较两个 getter 的返回值。该比较只作回归保护。

## 21. `entity_drawer.rs` 全量规格（10 个函数；士兵到底在哪画）

- 〔观测〕士兵和靶子使用 `EntityDrawer` 的贴图子节点。三个 `Sprite2D` 依次为皮肤、脸、帽，均设 `texture_filter = 4`、`flip_v = true`。有主人且能查到名字的士兵还会从 `res://name_label.tscn` 实例化 `RichTextLabel`。详见 §87。
- **结论**：三个 `get_entity_*_sprite` 在 arm64 上**字节数完全相同（1236）**、归一化指令序列相同 ⇒ 是同一段"懒建 + 缓存"代码的 3 份副本（差别只有取哪张贴图、落哪个 `HashMap` 字段）；`update_sprite` **不建节点**，只做每帧变换。
- **证据**：`fixtures/name_to_addr.tsv`（x86↔arm64 大小比 1.02–1.28 作指纹）+ 8 条字符串对照（x86 `0x1c2a7a`… ↔ arm64 `0x1a1380`…）。
- **档位**：观测（节点树、地址、常量）/ 未知（见 §21.10）。

### 21.3 最重要的一条：士兵/靶子在哪画

- 〔观测〕三个贴图层各有独立缓存。名字另查士兵归属和名字表，靶子无需标签。
- **结论**：`update_sprite` **不建节点**，只算 `set_scale` / `set_position` / `set_visible(true)` / `set_flip_h` —— 纯变换函数。
- **档位**：观测（`add_child` 顺序 + 三个 `get_entity_*_sprite` 的懒建分支）。

### 21.10 诚实清单（未知）

- 三层贴图的自动命名是否承担逻辑作用仍未知。`draw_offset_triangle` 的调用条件和顶点见 §87。弹道见 §69。


### 21.5 `process`（`0x4b4b60`）：每帧的子节点驱动

- 〔观测〕脏帧才刷新三个精灵。存活实体在干净帧跳过，死亡实体仍检查名字的淡出进度。丢失位置才清理节点，详见 §87。

### 21.6 `update_sprite`（`0x4b9530`）：棋盘单位 → 控件像素

- 设 `k = w/50`、`s = ±1`：`position = (w/2 + s·k·x, h/2 − k·y)`；`scale = ((s·k/60)·(128/tex_w), (k/−60)·(128/tex_w))`；`flip_h = x > 0.0`。
- 常量（逐位）：`k` 的除数 `0x1b9fc8 divss @0x4b9679` = `50.0f32`；贴图基准边 `128.0f32`（**不是独立常量**：在 `0x19c634`，前 `0x19c630`=0.0、后 `0x19c638`=0.0，`shufps …,0x55 @0x4b9741` 把 lane1 广播出来 —— 只读"槽里第一个 float"会读到 0.0）；x 除数 `0x19d1b0 divps @0x4b972e` = `60.0`；y 除数 `0x1baacc divss @0x4b9736` = `−60.0`；`0.5` = `0x1ba128`。`scale.y` 天然为负 ⇒ 与 `position.y` 的减号是同一个 y 翻转。
- **否证**：旧式 `scale.x` 漏了 `k` 的因子（`(s*k/60)*unit` → 写成 `s/60`）曾导致精灵恒 2.13 px 宽（详见 `docs/06-verification.md`）；此处已修正。

### 21.7 名字标签：`update_name_label`（`0x4b9810`）与死亡淡出

- 〔观测〕`0x4b988d` 返回的位字段参与水平镜像。`divss [0x1b9fc8]` 按 `50.0f32` 缩放。透明度在调用者 `process` 中由死亡时刻算出，随后传给本方法，详见 §87。
## 22. `player_showcase.rs` 规格（4 个方法体 / 10 个函数 / 三层贴图 + 档案字段）

- **结论**：`player_showcase` 画的是**三层贴图**（皮肤 / 脸 / 帽子）+ 一个档案：`draw` = `0x4e5400`（真实边界 `0x4e60bf`，其后 `0x4e60bf..0x4e6476` 是**外置冷路径** `lea "Upcast failed…"(47)` + `core::result::unwrap_failed`）/ `ready` `0x4e6480`（1136 B）/ `process` `0x4e68f0`（656 B）/ `on_text_change` `0x4efd70`（672 B）。
- **结论**：`draw` 用 `draw_texture_rect(Rect2(0,0,Control::get_size()))` —— **铺满整个控件矩形，不居中、不裁成正方形**（`0x4e5cc3`/`0x4e5ccf`/`0x4e5cd8`）；`modulate` 恒 `.rodata 0x19ed00` = `Color{1,1,1,1}`、`tile=false`、`transpose=false`。
- **结论**：它读**根节点的两个持有单元**：`+0x16a8` 的 `GraphwarPlayerConfig`（名字 `+0x00` / 皮肤 `+0x60` / 脸 `+0x78` / 帽 `+0x90` / 变更计数 `+0xa8`）与 `+0x16a0` 的 `GraphwarTextureLoader`（三张外观表相对加载器本体为 `+0x150`/`+0x180`/`+0x1b0`，相对 `Rc` 分配起点为 `+0x168`/`+0x198`/`+0x1c8`，见 [验证 §97](06-verification.md#97-房间模板和贴图加载器)）；**它自己的状态只有一个 `u32`**（`+0x18` = 上次看到的变更计数）。
- **证据**：18 个 Location → panic 种类（本节最强的一条）；`x86` 侧 `0x4e5717..0x4e5c69` 三段内联 SwissTable 查表，arm64 保留成 `bl`。
- **档位**：观测（地址、矩形、颜色、字段偏移）/ 推断（**字段名**）。
- 〔观测〕[注册链台账](../fixtures/gdext_registration.tsv) 已区分四个入口。Linux 的 `__register_methods` 为 `0x4e1160`，`__register_constants` 为 `0x4e12e0`，`0x4e87d0` 和 `0x4e8970` 分别为 InherentImpl 注册与写入入口。名字初始化、连接与绘制顺序见[名字编辑与外观预览](06-verification.md#160-名字编辑与外观预览)。

### 22.6 `on_text_change`（`0x4efd70`，672 B）

- 〔观测〕文本变更后先写档案 `+0x00`（名字），再调用 `save 0x417560`（内联 `set_name`，Win `0x180175550`），随后 `+0xa8` 以环绕方式加一，不受 `+0xac` 开关影响。这里接收编辑后的名字。其他路径保存整份档案也会写出已有名字（见 §26.4）。`process` 在可见时比较计数，发现变化才调用 `queue_redraw()`。

### 22.9 它读谁：根节点两个"持有单元"，与颜色表**无关**

- `+0x16a8` = `GraphwarPlayerConfig`（档案）、`+0x16a0` = `GraphwarTextureLoader`（贴图源）；`22.9.1` 的有界否定：它与 `graphwar_color_manager` **没有任何调用关系**（两侧指令都核过）⇒ Faces/Hats 底色不是它画的（底色合成见 §7.5）。

### 22.10 活体双模式节点（Wave 2 PlayerScreen 切换后）

- **活体树模式**：`src/player_showcase.rs` 的 `node_class::PlayerShowcase` 挂在真实场景树时，从 `GraphwarRootNode` 借用共享 `Rc<RefCell<GraphwarPlayerConfig>>`（`+0x16a8`）与 `Rc<RefCell<GraphwarTextureLoader>>`（`+0x16a0`），经 `GraphwarNodes::get_node_by_name` 取真实 `PlayerNameLineEdit` 写入初始名并连接 `text_changed -> on_text_change`；`on_text_change` 经 `GraphwarPlayerConfig::set_name` 写盘 `user://player.config`（`src/graphwar_player_config.rs` 的 `GodotPlayerConfigFile` 走 `FileAccess`），`draw` 绘制三张真实 `Texture2D` 图层。
- **独立回退模式**：找不到 `GraphwarRootNode` 时保留旧行为（自建本地 `PlayerNameLineEdit`、纯色贴图、不写盘），供 `client/tools/draw_classes_check.gd` 单独实例化验收。
- **档位**：观测（宿主借用链、写盘路径）；回退模式为我方自建，不属于原版行为。

## 23. `graphwar_plane.rs` 规格（最后一个 GDExtension 类）+ 弹道的画法

- **结论**：7 个函数全定位（x86 vaddr / arm64 / 判据）：`draw` **`0x4b5df0`**（`0x1590`，键集 9/9）/ `init` **`0x4b7380`**（`0x6f0`，`obstacle_drawer.rs:37:97` 双向唯一，挂载 3 个 `Control` 子节点 `["AxisDrawer", "EntityDrawer", "EffectDrawer"]`，设 `clip_contents = true`，相对 `z_index` 为 `Axis = z-1`、`Obstacle = z`、`Function (Line2D) = z+1`、`Entity = z+2`、`Effect = z+3`，并初始化 `partial_updates = [(0, 0, 1000, 600)]`）/ `ready` **`0x4b7a70`**（`0x5a0`，键集 4/4 + 3× subscribe）/ `ready::{{closure}}` **`0x4b8210`**（`0x1e0`）/ `process` **`0x4b83f0`**（`0x3f0`，无条件 `queue_redraw()` 并全量刷完 `partial_updates`，旧“2/帧”读法为 LLVM 循环拆分）/ `on_resized` **`0x4bddb0`**（`0x120`，重设为 `FULL_CANVAS_RECT = (0, 0, 1000, 600)`，Linux `.rodata 0x19c0e0` / Win `0x14d4590`）/ `clear_state` **`0x4bded0`**（`0x3a0`，重置为 `FULL_CANVAS_RECT`，各绘制器分别处理，见 §87）。
- **结论**：**弹道不是 `draw_line` 画的** —— 有界穷举全 `.text`，`draw_line` 的 GOT 槽在本类没有任何调用点；实际是 `Line2D` 子节点 + 逐帧 `add_point` + `FunctionDrawer::draw`（`0x4993c0`）彗星头圆（见 §69）。⇒ 否证 §12 早期与 `docs/06` 的旧说。
- 〔观测〕`on_resized` 后是 `clear_state`（`0x4bded0..0x4be270`），接着是 `update_entities`（`0x4be270..0x4be3d1`）。末尾有 15 字节对齐填充，下一入口 `obstacle_partial_update_event` 在 `0x4be3e0`，只收 tag `0x28`/`0x29`。脏区半径取 `(size.ceil() * 1000.0 / 50.0) as i32`（Linux `0x4be41f → GOT 0x9bb288 → 0x930650 libm::ceil`，Windows `0xcc602`）。arm64 的清场和更新分别从 `0x4c3408` 和 `0x4c378c` 开始。
- **档位**：逐位（`init` 子节点序与 `z_index` `z-1..z+3`、`FULL_CANVAS_RECT (0,0,1000,600)`、`obstacle_partial_update_event` `0x28`/`0x29` + `libm::ceil`、`process` 全量刷脏与 `draw` 逻辑）/ 观测（地址/大小/键集）。
- **注意**：`2026-08-28` 那份 `.so` **不是同一次构建**（同一行号 `:274:129` 它归 `0x4b7a70`）⇒ 跨版本对地址必须先定构建。

### 23.1 名字从哪来，地址怎么钉的（三类指纹）

- 三类指纹包括 arm64 `.symtab` 名字、`panic::Location` 和相邻入口。相邻入口的距离可能含对齐填充，范围以 FDE 为准。历史地址偏移已由 §24.1 更正。


### 23.2 地址表（观测；x86 虚地址，Ghidra = `+0x100000`）

- 见上条 7 个 vaddr + arm64 对照（`draw` `0x4bc54c`/4592、`init` `0x4bd73c`/1336、`ready` `0x4bdc74`/1400、closure `0x4be1ec`/404、`process` `0x4be534`/956、`on_resized` `0x4c3308`/256、`clear_state` `0x4c3408`/900）。

### 23.3 四个方法体（观测）

- `init`：三平台（Linux `0x4b7380` / arm64 `0x4bd73c` / Win `0xc5b40`）证实挂载 **3 个** `Control` 子节点（顺序 `["AxisDrawer", "EntityDrawer", "EffectDrawer"]`；`ObstacleDrawer` 与 `FunctionDrawer` 为普通 Rust 字段而非 `GodotClass`），设 `set_clip_contents(true)` 与相对 `z_index`（`Axis = z-1`、`Obstacle = z`、`Function = z+1`、`Entity = z+2`、`Effect = z+3`），初始化 `partial_updates = [(0, 0, 1000, 600)]`；`ready`：3 条 `subscribe`；`process`：无条件 `queue_redraw()` 并遍历全部 `partial_updates` 调 `ObstacleDrawer::update` 后清空；`draw`：无条件 `draw_set_transform` + `function_drawer.update_transform`，未连接时 `clear_functions()` 返回，已连接时画黑框 `(-25,-15,50,30)` 宽 `0.2`、同步 `FunctionManager`、调 `FunctionDrawer::draw`（`0x4993c0`）并推送 `ModeManager::axis_mode` 至 `AxisDrawer`；`on_resized`/`clear_state` 将 `partial_updates` 复位为 `FULL_CANVAS_RECT = (0, 0, 1000, 600)`；`obstacle_partial_update_event`（`0x4be3e0`）仅收 tag `0x28`/`0x29` 并用 `libm::ceil` 计算脏区半径。

〔观测〕`ready 0x4b7a70` 连接 `resized → on_resized` 并立即执行一次尺寸同步。`0x4bddb0` 对 `+0xc8/+0xe0/+0xf8` 调 `Control::set_size`。`0x514b40` 保存后端回调，`0x515320` 在当前客户端处理器上注册转发器，`0x5153f0` 再取原来的回调。40、41 的回调入口均为 `0x4b8210`，39 为 `0x4b8010`。`0x4b842b` 无条件请求重画，`0x4b843e` 在队列为空时跳过总览读取，`0x4b8592` 在客户端缺席时直接清队列。逐帧事件与矩形见 [08-plane.md](08-plane.md) §6。

〔观测〕复原端挂载平面时向后端登记这三条订阅，网络客户端、回放客户端和分析用绝对回退都走同一张表。Godot 节点在相应后端回调内直接借用并更新队列。`PlaneEvents` 只用于无场景探针。新局初始化用的 `ClearObstacles` 属于宿主清场，不能把它计入实收事件。编号与重订阅见[验证 §33](06-verification.md#33-后端订阅与客户端替换)。

〔逐位〕`graphwar_draw_util::get_team_overview 0x4be6e0` 从客户端容器取本地玩家、电脑玩家、队伍、回合四个模块。`0x4be7f1` 获取当前行动者，`0x4be997` 查本地玩家的队伍，电脑玩家和无队伍的记录都不计入。`0x4beb95..0x4bebb6` 返回四个布尔字节，按低到高依次表示一队有本地真人、二队有本地真人、一队有本地真人在行动、二队有本地真人在行动。空客户端返回 0。

〔观测〕只有二队有本地真人，或只有二队有正在行动的本地真人时，横向镜像生效。平面、精灵、名字、准备圈和特效共享这个判据。准备圈由实体查所属玩家，再取玩家颜色，缺值时为不透明黑色。

〔观测〕`draw` 先设置画布变换，再读取尺寸和队伍概览更新已有曲线。新曲线保留引擎默认变换，下一帧再居中。绘制彗星头后写 `AxisDrawer` 的模式。复原端已撤掉根节点每帧强制变换和要求坐标轴重绘的两次调用。回放的两帧对照、可见窗口及借用时点见[棋盘绘制与新曲线的第一帧](06-verification.md#161-棋盘绘制与新曲线的第一帧)。

### 23.4 悬案结案：弹道不是 `draw_line` 画的（有界穷举）

- 穷举法：`draw_line` 字面量 `0x…` → 包装 → GOT 槽，全 `.text` 无一条落在本类；而 `Line2D` 子节点 + `add_point` 的路（§69）能解释真帧上的所有点。**档位**：观测（有界否定，正对照用已知槽 `0x9bc020` 验扫描器）。

### 23.6 复现（不依赖本节结论，任何人可重跑）

- `python3 re/tools/addr_probe.py dis 0x4bddb0`（看首尾相接）；`.reference/venv/bin/python re/tools/loc_xrefs.py slot 0x95e4f8`（Location → 函数）。

### 23.7 落码清单

- 〔观测〕实际场景执行 `src/graphwar_plane.rs` 的 `GraphwarPlane`。[棋盘模型](../scaffold/graphwar_plane_model.rs) 中的 `GraphwarPlaneCore`、`PlaneHost` 和[曲线模型](../scaffold/function_drawer_model.rs) 用于离线核对，[测试](../tests/plane_drawers_slice2_truth.rs)不经过 Godot 节点。开发版手动刷新入口位于[诊断脚本](../scaffold/graphwar_plane_diagnostics.rs)。注册及回调地址见[注册表](../fixtures/gdext_registration.tsv)和[绘制回调](../fixtures/drawer_callbacks.tsv)。
- **〔Wave 4 Slice 2 活体切换〕**：`GraphwarPlane`（5 绘制器 + `GwTargetSet`）与 `GraphwarFunctionInput`（43 项折字表、死键 `^`、`OffsetLabel`/`FxTextureButton` 同步、C-07 零上下键）已全量活体挂载至 `play_screen.tscn` 与 `GraphwarRootNode`，删除 **5 个文件共 644 行**（`play/{function_input.gd 264 + .uid, keyboard_input.gd 80}`、`game/{effect_layer.gd 151, target_set.gd 149}`），`play_screen.gd` 由 3,772 行精简至 **3,407 行（−365 行，总计 −1,009 行 GDScript，零命令式画布绘制残留）**；13 项 Godot 无头检查 **1,926/0** 与三轴回放 `647/647/647` 全过。Xvfb 1920×1160 对原版 Linux 2.0.60（`--rendering-driver opengl3`）实测：

| 画面 | L1 / L2 | 掩膜像素差（占比） | 原始像素差（占比） | 备注 |
|---|---|---:|---:|---|
| `menu` / `replay_lobby` | PASS / 0 块 | **0 (0.0000%)** | **0 (0.0000%)** | `max\|Δ\|=0`，完全逐位 |
| `replay_play` / `replay_end` | PASS / 0 块 | **856 (0.0384%)** | **1,126 (0.0506%)** | 掩膜剔除真 `LineEdit` 3×90 光标区 `1179,1062,1188,1160` |
| `match_ready` | PASS / 0 块 | **1,822 (0.0818%)** | **2,092 (0.0939%)** | 底栏 / 虚拟键盘 / `OffsetLabel` / 网格 `0 px` 差 |
| `match_play` | PASS / 0 块 | **2,050 (0.0921%)** | **2,050 (0.0920%)** | 显著优于历史 `0.370–0.442%` 区间（Slice 3A 迁入彗星头 `z+1` 后进一步收敛至 `1,643 px / 0.0738%`，见 §58） |

## 24. 工具修订：`class_probe.py` 归属列已修复（新扫描器 `tools/loc_xrefs.py`）

- **结论**：函数归属列整体右漂**一个函数**的真因**不是 pkl 过期**，是 `off2va()` 套错了一次（`xrefs.pkl` 里 `insn_addr` 已是 vaddr，再套一次 `off2va` = `+0x1000`）；影响面 **5301 个 Location 里 5019 个（94.7%）归属错**，只有 282 个"碰巧对"（函数体 > `0x1000` 字节，右漂仍落在同一函数内）。
- **结论**：新扫描器 `re/tools/loc_xrefs.py`（直接 `bisect` 虚地址，不再过 `off2va`）为权威口径；旧版 `fixtures/name_to_addr.tsv` 曾把排除候选也列为唯一锚。现行 310 行的展示位置全部通过 `loc_xrefs.py check-tsv`。⇒ **否证 §23.1 的归属列**（0x4b5df0 曾被记成 0x4b7a70 一族）。
- **证据**：三例逐位复算 —— `:274:129`(槽 `0x95e4f8`) 引用指令 `0x4b6dc5` → 正确函数 `0x4b5df0`（v1 算成 `0x4b7dc5`/归属 `0x4b7a70`）；`:218:129`(`0x95e540`) `0x4b7ee0` → `0x4b7a70`（v1 `0x4b8bd0`）；`:68:1`(`0x95e280`) 四点 → `0x4b2260`/`0x4b23e0`/`0x4bc6b0`/`0x4bcab0`。
- **档位**：逐位。

### 24.1 真因：不是 pkl 过期，是 `off2va()` 套错了一次（更正 §23.1）

- `off2va()` 里 `.text` 的「虚地址 − 文件偏移」= `0x1000`；`va = self.off2va(t[0])` 而 `t[0]` 已是 vaddr，导致每条多加 `0x1000`。复跑：`.reference/venv/bin/python re/tools/loc_xrefs.py slot 0x95e4f8`。

### 24.4 旧切段里的两个内部位置

〔观测〕`0x4eb86a` 是 `0x4eb868 add eax,-3` 的最后一个字节，`MathFunction::remove_offset` 入口在 `0x4eb830`。`0x4eccb3` 是 `log` 子串的汇合点，所属的 `0x4ec160` 是 `to_string_recursive` 本体，含 19 处直接自调。旧版“内联到 `to_string`”的判断已撤回。指令、实际递归轨迹和复跑见[函数文本对照](06-verification.md#259-函数字符串和候选地址的复核)。

## 25. `graphwar_nodes.rs` 的场景树查找

〔观测〕Linux 的 11 个按名入口都从 `get_tree().get_root()` 取得根节点。缺失根窗口会走 `src/graphwar_nodes.rs:8:62`。入口、按名递归和按类型递归分别有 11、17、1 个实例。由 `re/tools/graphwar_nodes_oracle.py` 读出真实类注册名，见 `fixtures/graphwar_nodes_truth.jsonl`。三类方法均在 `GraphwarNodes` 的真实泛型实现中调用。

### 25.2 11 个入口与递归

入口到递归、类型转换及其调用点逐条见[场景树查找夹具](../fixtures/graphwar_nodes_truth.jsonl)。按名查找从子节点开始深度优先遍历。名字相等且类型转换成功即返回，转换失败则继续进入该节点的子树。按类型递归收集全部符合条件的后代，本次确认目标为 `Button`。调试库可用 `--library` 检查实例集合，见 [06-verification.md](06-verification.md) §10。

〔观测〕Windows 还保留了 [`get_child_node_by_name` 的按钮实例](06-verification.md#135-从指定节点查找后代)。房间行里查找同名按钮时从该行开始遍历，避免选到其他行的按钮。`--windows --library client/libgw2_rebuild.so` 可额外核对这个实例。

〔观测〕根节点启动时的 `GraphwarFunctionInput`、`GraphwarPlane` 和 `GraphwarAdSwitch` 从窗口查找。三次缺窗口均落在同一处 `graphwar_nodes.rs:8:62`。〔推断〕另保留三个 `get_node_by_name` 泛型实例，调试库的符号检查将它们单列，不增加前述独立入口及 80 个调用点的计数。见[启动场景对照](06-verification.md#198-根节点启动时的窗口方向与控件绑定)。

### 25.3 固定名字与动态名字

〔观测〕80 个直接调用点中 76 处可读出字面量，另 3 处经 `0x3ab0a0 → 0x3ad220` 在递归体内比较固定的 `GraphwarSetupControl`（16 + 4 字节）。合计 42 个不同的固定名字，包括 `Team1Container`、`Team2Container`。余下 `0x4189df` 使用动态关卡名。

11 种类型的调用次数已按 Linux、Android 和 Mac 双架构核对。历史计数、动态关卡名的采样范围与合成树的逐位比较见[七个历史排除项的复核](06-verification.md#364-节点查询的七个历史排除项)。

### 25.4 调用方

〔观测〕`0x3ab590` 的目标为 `GraphwarRootNode`，有 24 个直接调用点。`0x3aafa0` 与 `0x3ab190` 分别取 `VBoxContainer` 和 `Control`。大厅 `new 0x3ef990` 取两个按钮和 LAN 列表，注册 `0x3f0090` 与 `0x3f0070`，随后在 `0x3efd4b` 调本地按钮方法。两闭包经 `WeakCaller::call_0 0x3d2b50` 进入独立的 `0x3ef5f0` 与 `0x3ef7c0`，切换互斥状态并清除旧列表。见 `re/tools/weak_caller_oracle.py`。

## 26. `graphwar_player_screen_control.rs` 的构造与玩家配置

〔观测〕下列八个带位置的函数之外，Linux 还有独立构造函数 `0x4f8770`。桌面版 `GraphwarPlayerScreenControl::new(node, config)` 在可变借用中调用 `unlock`，根节点保存实例后再加载物品。无场景的离线用例改用 `without_node(config)`。构造时的引用计数与可见性见[构造夹具](../fixtures/player_screen_new_truth.jsonl)。

- **结论**：**它才是写 `GraphwarPlayerConfig` 的地方**：`skin_button_pressed` → `set_skin`（写 `+0x60`）、`face_button_pressed` → `set_face`（写 `+0x78`）、`hat_button_pressed` → `set_hat`（写 `+0x90`）；三条改档案的路径**两条独立证据**（Location 锚 + `set_*` 体内的写入偏移）。
- **结论**：`lock` / `pending` / `unlock` 只改**可见性**（`call *0x9ba978(node,bool)`），不动档案；结构体 `+0x00` = 档案、`+0x10`/`+0x18` = 查找起点；`load_items` 里三个 loader 已被内联。
- **证据**：`fixtures/name_to_addr.tsv` 的 8 条唯一锚：`load_items 0x4f57d0`(`0x1fa0`，`113:39`+8 条内联锚)、`hat_button_pressed 0x4f77a0`(`131:28`)、`face_button_pressed 0x4f7870`(`127:28`)、`skin_button_pressed 0x4f7940`(`0x270`，`118:28`/`120:118`/`123:68`)、`update_buttons_background 0x4f8050`(`0x2e0`)、`lock 0x4f8850`、`unlock 0x4f8990`、`pending 0x4f8ad0`（后三个各 `0x140`）。
- **档位**：观测。
- **否证 / 结案**：**`0x9ba978` = `CanvasItem::set_visible`**（本例结清的旧"未知"，见 §15.5 / §20）；`set_skin 0x417e20` / `set_face 0x417d50` / 帽子同形的写入偏移实测都对，`+0x48`/`+0x90`/`+0xa8`/`+0xac` 四个偏移亦对。复跑 `python3 re/tools/addr_probe.py dis 0x417c70`。

### 26.1 分母：8 个函数 + 22 个锚

- `fixtures/name_to_addr.tsv` 的 8 条 `唯一锚`；22 = 指向 `src/graphwar_player_screen_control.rs` 的 Location 槽数。

### 26.2 三个按钮改档案（本节最强的一条证据）

- 两条独立路径：① Location 锚把 `*_button_pressed` 钉到具体 vaddr；② `set_skin`/`set_face`/`set_hat` 体内的写偏移分别是 `+0x60`/`+0x78`/`+0x90`，与 §22.9 读的那三个字段**一致**。顺带结清 `0x9ba978` 的语义。

### 26.3 每个函数的具名被调者（arm64 `.symtab`，逐条解出）

- `load_items` 调三个 loader（已内联），依次填充 `SkinsVbox`（15）、`FacesVbox`（15）、`HatsVbox`（27），末尾按 `saved_skin`（`+0x18`，非当前显示皮肤）刷一次底图；三张静态条目表为三平台 2.0.60 `逐位`（`SKIN_ITEMS` 15 / `FACE_ITEMS` 15 / `HAT_ITEMS` 27，由 `tests/graphwar_player_screen_control.rs` 钉住）。
- `update_buttons_background` **不调用 `set_self_modulate`**（旧记录更正）：它把所选皮肤贴图写入 `FacesVbox` 与 `HatsVbox` 下 `vbox -> row -> entry` 三层中所有名为 `SkinBackgroundButton`（`.rodata 0x1c45d2`，20 字节）的按钮图标（arm64 `0x4501e0` 经 `GraphwarNodes::get_node_by_name_rec` 递归查找）。`lock`/`unlock`/`pending` 只调 `call *0x9ba978`（`CanvasItem::set_visible`）。档位：观测。

### 26.4 玩家档案状态与读写协议

〔观测〕[档案生存期](06-verification.md#362-档案字符串和文件的生存期)与[外观回调](06-verification.md#363-外观按钮的借用和点击顺序)另核了释放、保存与刷新先后。皮肤按钮先处理档案，再取根节点。缺少纹理或列表为空时图标写入次数都为零，只有后者会进入两次列表查询。
- 〔观测〕见[五个构建的初值和 Android 读盘](06-verification.md#102-根节点与玩家档案初始化)。Android 成功读入的三项当前外观可以和保存用三项不同。
- **〔观测〕布局与构造**：Linux 构造器 `new 0x416350`（Win `0x180173a90`、arm64 `0x3914f4`；唯一调用方 `<GraphwarRootNode as INode>::init` `0x3a2311` 经 GOT `0x9ba760`）形成 `0xb0` 字节对象：七个 String 为名字 `+0x00`、保存用皮肤/脸/帽 `+0x18/+0x30/+0x48`、当前显示皮肤/脸/帽 `+0x60/+0x78/+0x90`；计数 `u32 +0xa8`，开关 `bool +0xac`，静音 `bool +0xad`。两组外观初值均为 `yellow / regular_eyes / soldier_helmet`，计数 0，开关桌面端（Linux、Windows 和 macOS 两个架构）为 `true`（Android arm64 `0x391678` 为 `false`），静音 `false`；随后调用 `load`（GOT `0x9bb6c8 -> 0x4166b0`）。字段名 `saved_*` / `selection_unlocked` 是按行为起的〔推断〕名称，不是恢复出的原名；`+0x18..+0x5f` 不是旧 Rust 模型的解锁集合。
- **〔逐位：读盘 `load 0x4166b0` 与 OS 名字回退〕**：`load`（Win `0x180173de0`、arm64 `0x3917d4`）以 `READ=1` 打开 `user://player.config`。打开成功时读取 `get_as_text()`，按 `str::lines()` 逐行遍历，对每行执行无界 `line.split(':').collect::<Vec<&str>>()`（多冒号行丢弃 `parts[2..]`）；当 `parts.len() >= 2` 时对 `parts[0]`/`parts[1]` 做 Unicode `str::trim()`，精确匹配小写键 `name` / `skin` / `face` / `hat` / `muted`（`muted` 按 `value.parse::<bool>().unwrap_or(false)` 覆写，任意非 `"true"` 均置 `false`）。循环结束后（仍在 `if Some(file)` 内）：若 `selection_unlocked`（`+0xac`）为真则将当前 `skin/face/hat` 克隆回 `saved_*`（即使文件为空也执行），随后调用 `file.close()`；打开失败则同时跳过克隆与 `close()`。文件处理后若 `name.is_empty()`，按序查询 `Os::singleton()`：`has_environment("USERNAME") -> get_environment("USERNAME")`，否则 `has_environment("USER") -> get_environment("USER")`，否则 `"player"`（不对环境变量值做 `trim` 或二次判空，`USERNAME=""` 即止步）。`load` 从不调用 `save()`，不修改 `change_counter` 或 `selection_unlocked`。
- **〔逐位：写盘 `save 0x417560`、5 处调用方与状态变更〕**：穷举直接调用与 GOT 槽（阳性对照 `0x9bac98` = 2 命中）确认 `save`（`0x417560`）全库恰有 5 处调用方：`set_hat 0x417c70` / `set_face 0x417d50` / `set_skin 0x417e20`、`PlayerShowcase::on_text_change 0x4efd70`（内联 `set_name`，Win `0x180175550`）与 `GraphwarRootNode::process_button_pressed` 的 `"toggle_mute"` 分支 `0x3b17c9`（内联 `set_muted`，Win `0x180175670`）。`set_hat/face/skin` 在 `+0xac` 为真时先更新对应 `saved_*` 并调用 `save`，再更新当前字段与计数 wrapping 加一（打开失败仍更新当前值与计数；`+0xac` 为假只改当前值与计数）。`set_name`（`on_text_change`）与 `set_muted`（`toggle_mute`）均不受 `+0xac` 影响，先写字段并调用 `save()` 再将 `+0xa8` wrapping 加一，且 `on_text_change` 不调用 `queue_redraw()`（`src/player_showcase.rs` 已删除多余的 `queue_redraw()`）。档案 `lock 0x4173f0` 置 `+0xac=false` 并把 `saved_*` 重置默认、当前三项不变；`unlock 0x417ba0` 置 `+0xac=true` 并将当前三项复制到 `saved_*`；两者均递增计数且不写文件，与 §26.3 的控制器可见性方法不同。`save` 以 `WRITE=2` 打开 `user://player.config`，失败即返回；成功写出 `name: {名字}\nskin: {保存用皮肤}\nface: {保存用脸}\nhat: {保存用帽}\nmuted: {true或false}\n` 后 `close`。
- **证据及复跑**：固定 Linux `.so` SHA256 `9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187`；运行 `.reference/venv/bin/python re/tools/player_config_oracle.py --check` 重新执行全部 10 个入口（`new`/`load`/`on_text_change`/`toggle_mute`/`set_hat`/`set_face`/`set_skin`/`lock`/`unlock`/`save`）的 **110 条**原版机器码场景并校验 `fixtures/player_config_truth.jsonl`（含状态、写出字节、`read_opens`/`write_opens`/`closes`/`env_calls` 调用序列、Rc/RefCell 平衡与零 GString 泄漏），再用 `cargo test --offline --test player_config_truth` 验收 Rust 实现。分配器及 FileAccess/Os/RTTI/refcount 接缝在机器码对拍中被替换，不包含异常展开或真实 Godot 文件系统等价性。
- **〔Wave 2 已完成：PlayerScreen 整屏切换〕**：`GraphwarRootNode` 在 `init` 中读取 `user://player.config` 建立共享 `player_config: Rc<RefCell<GraphwarPlayerConfig>>`（`+0x16a8`），并在存在真实 `SkinsVbox` 时于 `ready` 挂载当时的 `LivePlayerScreenControl`（现行入口见 [§99](#99-玩家页商品加载与刷新)）（`+0x16e0`：`Rc::new_cyclic`、桌面端 `new() -> unlock()`、皮肤为裸 `GraphwarButton`、脸/帽实例化原版 `res://shop_button_entry.tscn` 的 `"Button"`、每行 3 个 `insert_button_in_vbox`、原生 `+0x40` `WeakCaller` 闭包、`lock`/`unlock`/`pending` 与 `IAP_holder` 信号）。仿制 GDScript 已删除：`client/src/screens/player_screen.gd`（354 行）+ `client/src/play/player_showcase.gd`（46 行）= **400 行**，`client/src/app/store.gd` 退役 `[profile]` 段，`client/scenes/screens/shop_button_entry.tscn` 与 `recovered-src/` 逐字节相同。现行 `src/graphwar_player_config.rs` 封装 Godot 文件与环境变量调用。`PlayerConfigFile`、`PlayerConfigReadFile`、`PlayerConfigEnv` 及两个 Godot 实现都是复原端接口，开发构建保留 `re/scaffold/player_config_file.rs` 的兼容重导出。
- **整屏验收（观测）**：本机 Xvfb 1920×1160 对原版 2.0.60 Linux 二进制（`re/tools/frame_capture.py --flow player` + `re/tools/frame_diff.py`，在 player-cutover 工作树、提交 `5861b8d3` 上运行）三种状态均为 `tol>32: 0 px`：① 空 `HOME`（无 `player.config`，且不产生多余写盘）`player_skins`/`player_faces`/`player_hats`；② 预置 `player.config`（`cutover-test`/`red`/`anime_eyes`/`crown`/`muted: true`，两侧文件均未被改写）；③ 真实 X11 点击 `blue`→`anime_eyes`→`mohawk` 并改名 `liveclick` 后，两侧落盘 `user://player.config` **69/69 字节一致**（`name: liveclick\nskin: blue\nface: anime_eyes\nhat: mohawk\nmuted: false\n`）。`global_triage.py --denom-outside` 的 `real-missing` 保持 **`0/132`**（`graphwar_player_config` 8/8，`re/tools/test_player_config_accounting.py` 防回归）。C-19 已关闭（见 [CONFLICTS.md](CONFLICTS.md)）。

## 27. `graphwar_audio_control.rs` 规格（音效 ↔ 游戏事件已解）

- 〔观测〕`GraphwarAudioControl::subscribe_to_events` 把四个弱回调注册到后端。四个方法都接收完整的 `&GraphwarEvent`。订阅名 `game_state_info_event` 对应方法 `game_state_event`，仅在状态为 `Setup`（1）时清空一次性音效队列。实际方法指针和借用见[四个音频入口](06-verification.md#207-音频订阅的四个实际方法)。
- 〔观测〕`+0xd0` 为用户静音，`+0xd1` 为隐式静音。`0x4bf000` 写入后者，两者相或控制 Master 总线。控制器值占 `0xd8` 字节，连同 `Rc<RefCell<_>>` 头共 `0xf0` 字节。队列元素占 `0x18` 字节。
- **证据**：`soldier_info_event 0x4bf340`（`lea rdi,[rbx+0xb0]` = `pop` 槽）；`entity_removed_event 0x4bf480`（`lea rdi,[rbx+0xc0]` = `unpop` 槽 + `movss 0x1b9ba0` = `-5.0f`）；`EffectAudioData::new 0x4bed70`；Android `process 0x4c5040`（`humm` 的 PCM 泵，每帧）；`new 0x4c4964`（载 6 个资源 + 订阅 4 条）。
- **档位**：逐位（槽位、分臂、静音、结构体尺寸）/ 观测（`new`/`process`）。

### 27.4 事件 → 音效

- 〔观测〕`effect_info_event` 按事件 `+0x20` 的类型选择三个槽，`+0x1c` 给出起始 tick。`soldier_info_event` 选 `+0xb0`（`pop`），`entity_removed_event` 选 `+0xc0`（`unpop`）。[资源对应表](17-resources.md)给出各槽的音量。
- 〔观测〕`GraphwarRootNode` 持有 `GraphwarAudioControl`。三类一次性音效共享队列，每次 `process` 至多启动一个，未播放且已到期的条目随即清除。移动函数的 `humm` 有独立的生成器，见[音频帧](06-verification.md#203-音频帧的时钟和锁)。
- 开发版用 `on_effect_info(kind, tick)`、`on_soldier_info()`、`on_entity_removed()`、`on_game_state_info(state)` 构造合成事件。它们位于 [audio_control_host.rs](../scaffold/audio_control_host.rs)，玩家构建不含这些入口。

## 28. `graphwar_graphics_manager.rs` 规格 + `GraphwarTextureLoader` 到底在哪

- 〔观测〕Linux 的六个方法为构造 `0x469390`、设置皮肤 `0x468c70`、脸 `0x468b60`、帽子 `0x468a50`、重播 `0x468d80`、移除 `0x469220`。Android 构造 `0x49e394` 写入两个订阅闭包 `0x49e338` 和 `0x49e368`。
- 〔逐位〕皮肤、脸、帽子三张表分别在 `+0x18/+0x48/+0x78`。重播的事件判别值为 `0x8000…0033` 加 `0/2/4`。〔观测〕Windows 的三个 `get_*_graphics` 用实体 ID 查表，命中时返回表内字符串地址，详见[玩家资料与外观查询](06-verification.md#122-玩家资料与外观查询)。
- 〔观测〕`GraphwarRootNode + 0x16a0` 持有 `GraphwarTextureLoader`。Linux 根节点构造时由 `0x3a2984` 调用 `0x4c9190`。Android 的 `INode::init` 在 `0x39a328` 调用 `0x40c2f4`，`0x39a44c` 保存共享分配指针。完整加载结果含 12 张表和 6 个直接字段。三张外观表的 `String` 键与句柄合计 40 字节，其他表各项占 24 字节。
- 〔逐位〕[验证 §97](06-verification.md#97-房间模板和贴图加载器) 核对了 119 次加载的路径、键和返回位置。Windows 保留 18 个具名方法，Android 的 4 个对应符号只覆盖其中一部分。移动端未运行真实引擎。

## 29. 靶子 / 特效 / 录像 / 回放 七模块

- **结论**（a）**靶子复原的判定点**在 `GameStateManager::queue_end_turn_trigger::{{closure}}`（arm64 **`0x4abc00`**，`0x58c`）：回合末、两队都还有人活着、`self[+0x11d]==1` ⇒ 遍历 `target_manager` 的集合并 `life.set_alive(id, 1, 0)`（`0x4abea8`–`0x4abef8`）；同一段还 `turn_count += 1` 并 `add_event(TurnCountInfo{58, turn_count})`（`0x4abc20`–`0x4abc5c`）。
- 〔观测〕`EntityEffectInfo`（56）登记实体死亡时选用的种类。`EffectInfo`（44）另带特效 ID、坐标和起始 tick，经第 14 槽交给绘制器。〔逐位〕枚举 0 到 3 依次为 `ExplosionEffect/DeathEffect/SparkEffect/AshEffect`，字符串在 `0x19caf8`。
- **结论**（c）**录像 = H.264 + MP4**，不是"猜错的名字"：`openh264::encoder::Encoder::new`（`0x4499b0`）/`encode_at`（`0x449cb0`）/`EncodedBitStream::write_vec`（`0x449cd8`）+ `minimp4::Mp4Muxer::init_video`（`0x449550`）/`writer::write_mp4`（`0x449564`）/`MP4E_close`；帧率 `mov w1,#0x3c` = **60**。
- **证据**：`re/tools/callers.py --module …` 逐模块；arm64 符号名（不是猜的）；全文 `bl` 扫描（`0x466f14` 那条计数表只有 6 条 `bl`）。
- **档位**：逐位（特效判别值、编码器调用）/ 观测（录像写入时机）。

### 29.3 死亡时发哪个特效

- 两处写入：`0x4a89ec` 用**自增计数器**（`ldxr/stxr`，恒 0）⇒ 落 `ExplosionEffect`（弹道停止/命中）；`0x4a8cb0` 用**同一个自增计数器**（`0x4a8c68` 的 `ldxr w23,[x28]`）⇒ 落 `entity_effect_map[entity_id]`，死亡时的取值来自出生登记（§33）。**档位**：逐位。
- **否证**：旧稿把 `0x4a8cb0` 的那个值记成"实体 id"，实为计数器（§33.6 更正）。

### 29.5 `video_writer` 到底是什么

〔观测〕原版通过 openh264 和 minimp4 封装 MP4。两处视频保存和截图调用同一目录方法，只有 iOS 分支使用 `user://graphwar_media/`，桌面分支用系统图片目录下的 `Graphwar`。见 §96。

## 30. 最后一批杂项小模块：11 个"至今没定性的东西"逐条结案

- **结论**：`polish_notation_converter` 是**活代码**，而且是**解析器的后半段**：算法是"递归找这一层的根"，**不是** shunting-yard；原版正则 **77 字节**在 arm64 `0x19dcb4` 与 x86 `0x1c4347` **逐字节相同**。
- **结论**：token 表（判别值）：`x`=0 / `y`=1 / `y'`=2 / `sqrt`=9 / `ln`=11 / `n`=`CONST(π)`（`0x3c10cc`，`ldr d0` = `0x400921fb54442d18`）/ `e`=`CONST(e)`（`0x3c1058`，`0x4005bf0a8b145769`）/ `(`=18 / `)`=19 / **`ˆ`(U+02C6)=8**（仅单独的片段构造函数，完整公式的正则跳过它）。
- **结论**：`function_token` = 那个 16 字节 token + 一张字符串表；`graphwar_crash_reporter` = 崩溃日志的**上报端**；`backtracer` = panic 钩子 → 崩溃日志落盘；`graphwar_event_queue` = **全游戏的发件箱**（不是 manager）；`graphwar_mode_manager` = **3 套模式，不是 4 套**。
- **证据**：x86 入口 `0x4f5450`（`src/polish_notation_converter.rs:36:52` / `116:55` 两个锚，逐位）；调用点 `0x4edd1f`（在 `MathFunction::new 0x4ed670` 内）与两个自递归点 `0x4f56b3`/`0x4f5721`；arm64 同构 `PolishNotationConverter::reorder_recursive 0x44db78` ← `MathFunction::new 0x446c4c`+`0x568`；`str::replace("pi","n")`（`0x19dcaf` len=2 → `0x19dcb1` len=1）。
- **档位**：逐位（正则、token 表、结构体布局；两架构一致但 `repr(Rust)` 被重排过）/ 观测（模块职责）。

### 30.1 `polish_notation_converter` —— 活代码，是解析器的后半段

- **[逐位]** 正则 77 字节 `0x1c4347`（x86）与 `0x19dcb4`（arm64）逐字节一致。`MathFunction::new` 改写负号和隐式乘法，传入两个 Vec 组成的转换器。双平台调用点为 `0x4edd1f` 和 `0x4471b4`，见 [03-function-language.md](03-function-language.md) §3。

### 30.2 `function_token` —— 16 字节 token + 一张字符串表

- **[逐位]** `FunctionToken::new` 见 `0x4eda69 → [0x9bac20] → 0x47fd60` 和 `0x446ed8 → 0x3c0da0`。片段构造结果为 16 字节，只有常量含有效负载。`re/tools/math_function_oracle.py` 对照 42 个独立片段与完整公式中匹配到的片段。

### 30.3 `graphwar_crash_reporter` —— 崩溃日志的上报端

〔观测〕Linux 原版在 `ready` 安装 panic 钩子后检查上次留下的日志。读到非空白正文，才交给工作线程。线程优先用 `--crash-report-address`，缺失或无效时从目录查询 IP，改用 42972 端口。报告正文走明文 TCP，写完就尝试清空整份文件，不等应用层回执。日志可能含本地路径，发送期间新增的记录也可能一起被清空。

复原端默认只记在本地。设置 `GW2_CRASH_REPORTS=direct` 时必须同时给出有效的显式地址。`global` 允许上面的目录回退，因此 `--crash-report-address=off` 在该模式下也可能导致外发。取消环境变量即可关闭。见[启动与发送的对照](06-verification.md#236-崩溃报告的启动与发送)。

### 30.4 `backtracer` —— panic 钩子 → 崩溃日志落盘

〔观测〕每次主场景 `ready` 都取出旧钩子，再安装一个持有它的新钩子。复原端在主线程解析 `user://crash_log.txt` 和系统名，首次结果保存在两个 `OnceLock` 里。线程 panic 时，钩子只读写该本地文件。文件为空或读取失败才写版本和系统名。正文记录 UTC 时间、线程名和 `PanicHookInfo`。上限按 10,240 字节计算，截断保留完整 UTF-8 字符。写失败也调用旧钩子。

主菜单的 `VersionLabel` 显示编译期版本，不受运行时项目设置覆盖。原版执行、旧断言更正及复跑见[日志核验](06-verification.md#83-崩溃日志与编译期版本)。

### 30.5 `graphwar_event_queue` 的主队列与暂存区

〔观测〕Linux `add_event 0x3d3530` 依据 `+0x38` 将事件写入主队列或暂存区。`send_buffer 0x3d3410` 按先后顺序克隆到主队尾，再清空暂存区并保留容量，开关保持原值。`generate_level_custom 0x466d20` 的调用点 `0x4671e1` 经 `0x9baee0` 执行上述操作，在 `0x4671f1` 关闭暂存。重新生成地形时丢弃未提交的事件，重试布点保留本轮地形。`process_events 0x3d3630` 只消费主队列，取出一条即解除写借用，然后调用订阅者。

### 30.6 准备页四种模式的归属

- 〔观测〕`GraphwarModeManager` 持有计时、坐标轴、函数模式。`GraphwarTurnManager` 持有回合模式。Linux `0x476744` 取回合管理器，其余三项通过 `0x46e140` 取模式管理器。
- 〔逐位〕准备阶段一次只更新对应档位。事件 45、46、47、48 分别携带坐标轴、函数、回合、时间的新值。见[准备页请求对拍](06-verification.md#124-准备页请求的状态检查与模式切换)。

### 30.7 剩下 5 个：logger / draw_util / player_config / campaign_control / game_info

- 五个模块的体量与已落源码边界不同；`draw_util` 是 `GraphwarButton` 一族的绘制助手、`player_config` 是档案结构、`campaign_control` 是关卡选择、`game_info` 是房间信息、`logger` 是日志门面。

### 30.8 这 6 个 0 锚模块在 x86 目标上的落点（证据等级不同，别一锅端）

- 6 个模块（`backtracer`/`draw_util`/`logger`/`player_config`/`campaign_control`/`game_info`）在 x86 上没有 panic 锚，落点靠"字符串池 + 调用形状"推：**观测**（字符串唯一）与**推断**（仅形状）必须分开标，不许写成同一档。

### 30.9 仍然未知

- 本节早期的 6 个无锚模块有 2 个 x86 落点当时只有推断依据。媒体目录及相邻字符串的更正见 §10，视频写入见 §97。
- **档位**：未知（缺什么见上）。

## 31. 技术验证（spike）：`AxisDrawer` 真的注册成了 Godot 节点类

- 〔观测〕早期手写绑定实验仅使用 `gdextension_interface.h` 中 9 个函数，检查了类注册、属性、方法和三条实例化路径。当时的零依赖条件只适用于那次实验，现行引擎构建已使用 gdext。
- 〔观测〕发行库的源码位置含 `gdext-067f4b88e7bd088f/477501f/godot-core/src/registry/class.rs`，初始化报告编译 API 4.6。已核对该前缀的完整 Git 提交、类方法与内置方法的按需装载，以及五份映像的接口失败位置。见[绑定证据与构建对照](06-verification.md#376-原版绑定的方法表与选项)。原版的完整依赖锁文件仍未知。
- 〔观测〕早期实验给初始属性填了 0。后续实跑原版注册回调确认 `self+0x18` 的初值为 3，手写实验与正式构建均已修正。场景检查专门写 1，防止加载器漏读属性仍通过。父节点另有赋值时机，见[首次赋值与显示](06-verification.md#321-父节点的首次赋值和可见帧)。

## 32. 最后 8 个可归属函数：5 个非 `graphwar_` 前缀的小模块

〔观测〕五个模块的 Location 归属与实际函数边界需分开统计。`FunctionDrawer` 的 `remove_function`、`update_function`、`update_transform` 和 `update_function_fade` 分别在 `0x498b70`、`0x498c70`、`0x499050` 和 `0x4992b0`。历史回调在 `0x3f0e40`。按钮管理器另有无独立 Location 的递归函数，见下文。

〔观测〕Windows x86-64 保留 `FunctionDrawer::set_z_index`（RVA `0x15b4e0`），会更新已有线。棋盘 `init` 在 `0xc5b40`，原先误列的 `0xc43d0` 是 `draw`。Android `0x390d04` 属于 `CanvasItem::set_z_index`，在创建曲线节点时调用。不能用这处调用判断绘制器方法是否独立。初始化和曲线复用见[曲线层级的五份原件对照](06-verification.md#681-曲线层级何时传给节点)。

### 32.1 两个管理器如何装配

〔观测〕Linux `GraphwarRootNode::ready`（`0x3a2e10`）先内联构造 `ButtonManager`，再从本根节点按名和 `Node` 类型查找 `PlayScreen`，以该子树构造 `FunctionButtonManager`。此时尚未建立屏幕表。函数框查找的起点为窗口。分配后，两个管理器分别从根场景和 `PlayScreen` 出发，各自独占借用一次，收集全部后代按钮再逐个订阅。位于两棵子树内的按钮[先后得到两个回调](06-verification.md#1042-谁向按钮表订阅)。两次遍历均按子节点顺序先检查 `GraphwarButton` 类型，再递归访问该子树。遍历根本身跳过，类型检查失败也继续向下。

| 位置 | 普通管理器 | 函数管理器 |
|---|---|---|
| 根节点中的 Rc | `+0x16b8` | `+0x16c0` |
| 构造 | `0x3a36b5..0x3a3936` | `0x3a3a7d` 调 `0x3f0270` |
| 递归收集 | `0x3aaca0` | `0x3f00b0` |
| 按钮订阅表中的 vtable 与 FnMut | `0x951608` → `0x3aae60` | `0x954f98` → `0x3f06b0` |
| Rc 分配，含计数和借用标记 | 64 B | 88 B |

〔观测〕两个管理器的数据区从分配起点 `+24` 开始，依次存按钮向量和动态回调。函数管理器还在分配起点 `+64` 存 24 B 的输入框句柄。每个订阅闭包持有一份强引用。普通按钮的 `0x3b70b0` 是同一张 vtable 的 `+24` 入口，派发后释放捕获的 Rc，`+32` 的 `0x3aae60` 则保留 Rc。两个入口共用 `button_manager.rs:29:26`。本仓库发布版的两项分配与原版相同，默认调试版 gdext 在 `ObjectRtti` 多存一个 ClassId，函数管理器为 96 B。句柄类型和默认泛型的符号对照见[按钮管理器的具体类型](06-verification.md#262-按钮管理器的具体类型)。

### 32.2 屏幕键盘、光标与提交

〔观测〕`0x3f06b0` 按 UTF-8 字节匹配。向左移动、向右移动、退格和向右删除共用 [`GraphwarFunctionInput::substr`](06-verification.md#136-macos-的事件记录掩膜快照和字符截取)。起点和数量按 Unicode 标量计，向右试档前的长度判断按 UTF-8 字节计。`C` 延迟清空。`⇤`、`⇥` 立即移到首尾。`←`、`→` 跳过匹配片段。`⌫` 排入 N 次 `delete_char_at_caret`。`⌦` 先向右移动 N 列再排入 N 次退格。普通字符串通过 `0x4f4320` 立即插入，再延迟调用 `force_update_cb`。例如 `πsqrt(sin(x)` 的第 6 列位于两个函数之间，按 `⌦` 立即到第 10 列，下一帧变为 `πsqrt(x)` 的第 6 列。

| 长度 | 向左或退格 `0x4f3210` / `0x4f44c0` | 向右或向右删除 `0x4f3910` / `0x4f4a60` |
|---|---|---|
| 5 | `sqrt(` | `sqrt(` |
| 4 | `abs( cos( exp( sin( sqrt tan(` | `abs( cos( exp( qrt( sin( sqrt tan(` |
| 3 | `abs cos exp ln( sin sqr tan` | `abs an( bs( cos exp in( ln( os( qrt rt( sin tan xp(` |
| 2 | `ab co ex ln si sq ta` | `an bs in ln n( os p( rt s( t( xp` |

〔观测〕按最长匹配优先。列号和候选范围按字符计，`0x4f4f97` 的末尾检查却比较 UTF-8 字节数。光标停在 `π` 末尾时按 `⌦`，原版请求移到第 2 列，LineEdit 把列号夹到 1，延迟退格最终删掉 `π`。换成 `1`，该键不会删除。`→` 在末尾仍请求向右一列。`π` 位于文本开头时也能影响末尾的 `⌦`。例如 `π+x` 逐次删到空，`1+π` 逐次删到 `1+`。等引擎执行退格后再按，与在同一帧发出四次命令的结果可能不同，见[末尾删除对照](06-verification.md#8381-屏幕按钮和键盘事件)。

〔观测〕以下 11 个命令只跳过函数管理器的编辑逻辑。普通管理器仍收到它们。`ask_exit_play`、`exit_play`、`play_pause`、`save_clip`、`save_screenshot`、`toggle_view_functions`、`toggle_names`、`toggle_chat`、`toggle_mute`、`⏮︎`（含 U+FE0E）、`⏭`（无选择符）。普通的 `⏮` 和场景自带的 `save_summary` 都按原文插入。

〔观测〕同一按钮收到两份订阅时，普通管理器先经 `0x3a5660` 把命令写入通道。若命令是 `fire`，函数管理器再经 `0x3a5620` 直接调用后端。根节点 `0x3a6d7d` 取出普通命令后经 `0x3b2266` 再次调后端。两次各从 `+0xe0` 复制当时的文本。回车走 `0x4f4250` → `0x3a55e0`，只转发 `fire` 并调用 `Control.grab_focus(false)`。复原端的输入更新和提交回调也直接借用后端。〔观测〕Linux 双人同时回合中，按下后立即移出、隔一帧松开时，固定房间收到两条发射请求。另在真实房间里，对手只收到一次该士兵的发射通知。见[鼠标与双人房间](06-verification.md#8401-从鼠标事件到两条发射请求)。〔未知〕其他联机状态下的写入次数仍需分别验证。复跑见[函数键盘](06-verification.md#19-函数键盘输入框与后端回调)和[临时量](06-verification.md#260-键盘派发与光标编辑的临时量)。

〔观测〕物理按键从 `GraphwarFunctionInput.gui_input` 进入。注册闭包 `0x4f8dc0` 引用类名和方法名，`0x425c04` 经重定位槽 `0x9bb7c8` 调 `0x4fedc0`。ELF FDE 终点为 `0x4ff3d1`（不含），按下一条线性起点 `0x4fefd5` 截断会漏掉另一张跳转表和两字符插入。

| 调用位置 | 槽和目标 | 作用 |
|---|---|---|
| `0x4fee86` | `0x9bc350 → 0x88d210` | `InputEvent.is_pressed`，松开即返回 |
| `0x4feeaf` | `0x9bc358 → 0x88d4b0` | `InputEvent.is_echo`，自动重复即返回 |
| `0x4feed8` | `0x9bc360 → 0x8a2170` | `InputEventKey.get_key_label` |
| `0x4feefe`、`0x4fef23` | `0x9bc368 → 0x8a1ea0` | `get_unicode`，键帽 94 且值非零时会读两次 |
| `0x4fefb7`、`0x4ff255` | `0x9bc370 → 0x890bb0` | `Control.accept_event`，在 `0x4f4320` 排入延迟刷新后调用 |

〔观测〕聚焦的只读框仍接收 [死键和 43 种映射](03-function-language.md) §6.1。普通字符和物理退格由基类 `LineEdit` 处理。真实引擎里，`sin(x)` 第 4 列按物理退格后是 `sinx)`。自动重复只说明 Rust 回调放行，基类仍有机会处理。〔未知〕系统、输入法和键盘布局实际会产生哪些事件，无法由注入的 `InputEventKey` 推出。

### 32.3 `function_drawer` 是怎么把曲线画上屏幕的

〔观测〕`GraphwarPlane::init`（Linux `0x4b7380`）挂载的三个控件依次是 `AxisDrawer`、`EntityDrawer` 和 `EffectDrawer`。原版 `FunctionDrawer` 是棋盘内的字段。它在 `0x498c70` 按士兵 ID 维护 `Line2D`，由 `GraphwarPlane::draw` 逐帧更新，见 §23.3 和 §90。

### 32.4 function_history_recorder 如何生成对局历史

〔观测〕Linux `new 0x3f10a0` 创建 48 B 对象，空 Vec 后依次是自身弱引用、事件队列与容器弱引用。`0x3f115a` 订阅 `function_info_event`（35），闭包 `0x3f1080` 经 `WeakCaller::call 0x3d2520` 调用 `handle_function_fire_event 0x3f0e40`。方法名由 arm64 `0x49d71c` 确认。判别值 33 是单独的 `FunctionFire` 事件。释放时，三个引用先于向量销毁。原版在查士兵表以前已复制士兵编号。接收时的借用、释放顺序和面板行的四次追加见[历史写入和释放](06-verification.md#443-函数历史从事件取出士兵编号的时点)。

〔观测〕`0x3f0e6e` 遇到 `corrected_function = None` 直接返回。否则用 `owner_id` 查士兵表，未命中跳过。`0x3f0f69` 克隆事件 `+0x20` 的修正字符串，`0x3f0f83..0x3f0fc2` 追加 32 B 记录。`+0x18` 为玩家 ID，`+0x1c` 为士兵 ID，重复项和空字符串均保留。未见手动容量上限或预留容量。

〔观测〕`GraphwarPlayScreenControl::process 0x3dcbb0` 在等待发射阶段先列当轮士兵的原始输入，再逆序读取历史，其他阶段只读历史。每条按玩家 ID 取名字和颜色，详见[面板刷新](06-verification.md#184-对局面板四段刷新与回放按钮)。Windows 消费点 RVA `0x1954e0`、格式化 RVA `0x191ee0` 见 `fixtures/windows_function_history_evidence.json`。回放后退时重建记录器，前进时按顺序重放。可复算实例见 [回放手册](guide/08-回放格式.md) §2 和 [验证方法](06-verification.md) §10。

## 33. 实体特效登记表与迟到的皮肤

〔观测〕命中时读当时的登记值。原版 Linux 同一刻先广播 `bot_0`、再处理最后的计算确认时，两名士兵的登记要到结算后才变。这一发仍是 `DeathEffect`。把换肤提前一刻，结果变为 `AshEffect`。时点与对照见[皮肤到达和命中特效](06-verification.md#647-皮肤到达和命中特效)。

- **结论**：**特效在出生时登记，之后再改只有一条路（迟到的皮肤）**：士兵出生（`add_soldier_to_player` arm64 `0x4aaab4`）登记 `DeathEffect`(1)，**但**皮肤的 `graphics_str` 以 **`bot_`** 开头时登记 `AshEffect`(3)；靶子出生（`add_target 0x4a5704`）恒登记 `SparkEffect`(2) 并把皮肤写成 `"target"`；与**队伍无关**（判定里没有 `get_team` 的结果参与，`0x4aac40` 那次只用来写 `flip`/颜色）。
- **结论**：6 个写入点（`0x4ab0d0`=1 `DeathEffect`（皮肤名空/取不到）、`0x4ab154`=1（不以 `bot_` 开头或长度 ≤3）、`0x4ab2a4`=3 `AshEffect`、`0x4a58d4`=2 `SparkEffect`，另两处是"迟到的皮肤"改写路径）。
- **证据**：全 `.text` 扫 `bl 0x466f14` 只有 6 条（`target_manager` 那张值类型 `()` 的表走的是另一个 `he15425207191a51e`，**不是**同一份代码）。
- **档位**：逐位（分支立即数）/ 观测（写入点集合）。

### 33.4 靶子与"迟到的皮肤"

- 靶子恒 `SparkEffect`；`handle_graphics_info`（`0x4aa304`）收到 `SkinGraphicsInfo{bot_*}` 时把受影响实体**改写**成 `AshEffect`，非 `bot_` 前缀**什么都不做**。

### 33.5 落码与对拍口径（数字一位没动，原因是硬约束）

- 落码只做"按判别值写表"，不改动任何既有对拍数字：特效表本身是被对拍对象，不能为了过测试去调。

### 33.6 改正 §29.3：死亡那条的 `effect_id` 是**计数器**，不是实体 id

- `0x4a8cb0` 的 key 来自 `0x4a8c68` 的 `ldxr w23,[x28]`（自增计数器），旧稿记成"实体 id"是错的；`0x4a89ec` 那条恒 0 ⇒ `ExplosionEffect`。
## 34. `EntityDrawer` 成了真 Godot 节点（第一个垂直切片）

- **结论**：`EntityDrawer` 的真身 = **1 个 `Control` + 4 个子节点**（3×`Sprite2D` + 1×`RichTextLabel`，§21.3），我方按这个形状建出来就能被原版 `.tscn`/`.gd` 当原生类用；这条是后来所有"类→真节点"的模板。
- **结论**：从「纯逻辑」到「真节点」每类要补四样：`I*` trait impl（`init`/`ready`/`process`/`draw`）、`class_id`/注册表两件套、属性表（`__register_exports`）、以及"谁来 `add_child`"的装配点。
- **证据**：原版节点树两条独立证据 —— ① `EntityDrawer::ready`（`0x4b4130`）里的 8 条字符串 ② §21.3 的 `add_child` 顺序；我方用 `client/tools/*_check.gd` 的 headless 断言验契约（**契约断言不含语义**，§85）。
- **档位**：观测（节点形状）/ 推断（哪些行为该在 `_process` 里）。
- **踩坑（实测）**：子节点**不显式 `set_name`**（引擎自动名 `@Sprite2D@N`）；`texture_filter = 4`、`flip_v = true` 必须显式设；`.gd`/`.gdextension` 新增后不跑 `--import` 会静默不加载。

### 34.4 踩到的坑（每条都是实测）

- ① 子节点**不显式命名**（引擎自动名 `@Sprite2D@N`；我方一 `set_name` 就与原版 dump 不一致）② `texture_filter = 4` / `flip_v = true` 必须显式设 ③ 新增 `.gd`/`.gdextension` 后不跑 `godot --headless --path client --import` ⇒ Godot **静默不加载** ④ `cargo build` 后没覆盖 `client/libgw2_rebuild.so` ⇒ 客户端跑**旧内核**（`dump` 里少方法）。
- **档位**：观测（四条都踩过）。

### 34.6 剩下 10 个类能不能照模板批量做 —— 能，但要认清三类差异

- 本节与后两节分别检查基类（§35）、信号连接（§36）和绘制入口（§37）。


## 35. 三个「基类不是 `Control`」的类成了真节点（`Node` / `VBoxContainer` / `GraphwarAdSwitch`）

- **结论**：12 个类的基类（arm64 2.0.60 `.symtab` 定名）：`GraphwarLanVBox` = **`VBoxContainer`**（`init 0x450a90`、`process 0x450c20`）；`GraphwarRootNode` = **`Node`**（`init 0x399dd0`、`ready 0x39a6f0`、`process 0x39c8a0`）；**其余 10 个（含 `GraphwarAdSwitch`）= `Control` 一族**。
- **结论**：`GraphwarAdSwitch` 是 Godot 类，原版基类已由 arm64 `.symtab` 证实为 **`Control`**（`0x38c07c <Control as GodotClass>::class_id`，见 `docs/19-android.md`）；`src/graphwar_ad_switch.rs` 与 `client/tools/base_classes_check.gd` 均已同步改为 `Control`/`IControl` 并通过无头验证（`docs/CONFLICTS.md` C-18 已关闭）。
- **证据**：`client/tools/base_classes_check.gd`；arm64 `.symtab` 中 `GraphwarAdSwitch` 的 6 条注册符号与 `<Control as GodotClass>::class_id` 证据。
- **档位**：观测（12 类基类）。

### 35.3 12 个类的基类对照表（arm64 2.0.60 `.symtab`）

- 12 个类名（三份 12 元字面量 `0x1bfe9c`/`0x1c1854`/`0x1c1ef8` 内容一致，权威表见 `docs/02-module-map.md`）：`PlayerShowcase`/`EntityDrawer`/`GraphwarRootNode`/`GraphwarPlane`/`AxisDrawer`/`GraphwarSetupControl`/`GraphwarLongPressAnimation`/`GraphwarButton`/`GraphwarFunctionInput`/`GraphwarAdSwitch`/`EffectDrawer`/`GraphwarLanVBox`（全二进制仅此 12 个是 Godot 类）。
- 基类：`GraphwarLanVBox` = `VBoxContainer`（`init 0x450a90` / `process 0x450c20`）；`GraphwarRootNode` = `Node`（`init 0x399dd0` / `ready 0x39a6f0` / `process 0x39c8a0`）；其余 10 个（含 `GraphwarAdSwitch`，见 §35.4）= `Control` 一族。

### 35.4 `GraphwarAdSwitch` 到底是不是 Godot 类

- **结论一（观测）**：是 —— arm64 `.symtab` 含 6 条注册符号：`class_id::CLASS_ID`（`.data 0x8b40c0`）、`__register_methods`（`0x43fb5c`）、`__register_constants`（`0x43fcec`）、`__virtual_call`（`0x4410f4`）、`__default_virtual_call`（`0x438194`）、`__registration_storage::STORAGE`（`.data 0x8b41e8`）。
- **结论二（观测）**：原版基类已确认为 **`Control`**（arm64 `0x38c07c`，见 `docs/19-android.md`）。`src/graphwar_ad_switch.rs` 与 `client/tools/base_classes_check.gd` 均已统一改为 `Control`（`docs/CONFLICTS.md` C-18 已关闭）。

### 35.5 `GraphwarRootNode` 只做骨架也能转发

- **结论**：只做骨架（`init 0x399dd0` 里建各 manager 的 `Rc<RefCell<_>>`、日志器、贴图加载器）也能把调用转发到真 manager —— 这是 §38 装配的基础。**档位**：观测（构造点）/ 推断（转发语义）。

### 35.6 三个类各自的行为清单（原版 vs 本文件 vs 档位）

- 逐类逐行为对照（`ready` 里的信号、`process` 驱动的子节点、`_draw` 画的图元），每行标"原版观测 / 我方 / 档位"；未解项另列在本节末尾。


## 36. 三个"要信号接线"的类成了真节点（三种接线机制）

- **结论**：三种机制实测结论 —— ① **自造 `#[signal]` 能**（观测）② **连引擎原生信号能**（三种形态都验过：`size_changed` 字面量 `0x1c46d2`/12 字节、`visibility_changed` `0x1c444f`/15 字节）③ **外部注册闭包表只有一半能**（这是必须如实说的一条），且 `GraphwarSetupControl` 里**不存在**机制 3。
- **结论**：原版 `ready` 里的接线是"3 个 `lea` + 3 个长度立即数 + 3 个 `call 0x3acb00`"的固定形状，照它的**形状**写接线才不容易漏。
- **证据**：`.rodata` 字面量地址+长度；每类"真实接线代码"行数只占该类总量的一小部分。
- **档位**：观测（机制 1/2、形状）/ 部分观测（机制 3：只有一半能）。

- **结论（2026-11-29 更正，撤回一条旧说）**：`GraphwarFunctionInput::ready` 的三条连接里，**`size_changed` 的发射者是根 Window、不是输入框自身** —— Windows 原版 `ILineEdit::ready`（VA `0x180041bc0`，RVA `0x41bc0`）中 `0x180041c3f → 0x180041c6f → 0x180041cc0` 是 `Node::get_tree` → `SceneTree::get_root` 取**返回的根对象**再 `Object::connect`；另两条（`0x180041d40` = self 的 `text_changed`、`0x180041dc2` = self 的 `text_submitted`）才走 `WithBaseField::base_mut` 取自身。信号名字节 VA `0x1814ca370`（12 B）、处理函数名 VA `0x1814c96e0`（15 B）。⇒ 旧记录里「原版这条 `connect` 在 4.x 上必然失败」与「这是 Godot 3→4 迁移的残留」**两句都撤回**：`LineEdit` 上没有 `size_changed` 是真的，但原版根本没从 `LineEdit` 上连它。**档位**：观测（Windows 原版指令 + COFF 符号；标本 sha256 `ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8`）。
- **实现已同步（`src/graphwar_function_input.rs`）**：`GraphwarFunctionInput::ready` 已按 Windows 原版指令将 `size_changed` 连接至 `get_tree().get_root()`（根 Window）并在连接后调用 `update_sizes()`，仅将 `text_changed` / `text_submitted` 连接在自身 `base_mut()` 上，已通过 `client/tools/signal_classes_check.gd`（`SIGNAL_CLASSES 156 passed, 0 failed`）验证。

## 37. 四个 Godot 节点的绘制入口

〔观测〕绘制入口之外还要核实虚回调。Linux `AxisDrawer` 虽然每帧借用后就归还，仍会启用 `process`。长按控件在有启动时刻时才请求重绘。12 类的实机场景检查见[docs/06 §96.1](06-verification.md#961-godot-类表与原版注册函数)。

- **结论**：四个类都**真的画出了东西**（截图/像素观测）；`draw` 的被调 API 已按 GOT 槽表落定：`draw_arc` → 槽 **`0x9bc020`**（字面量 `0x19f9d0` → 包装 `0x8abca0`），全 `.text` 只有 **5** 条 `call *…(%rip)`：`EntityDrawer::draw 0x4b2890` ×3 + `GraphwarLongPressAnimation::draw 0x4d8100` ×2（`0x4d8485` …）；`draw_polygon` → 槽 **`0x9bc238`**（`EffectDrawer::draw` ×1，`0x4e1d8f`）。
- **结论**：形参对齐（`draw_arc` 9 个）：6 个 f32（`xmm0..xmm5`）+ int（`esi=0x1e`=30）+ 颜色指针（`rdx`）+ bool（`ecx=0`）—— 与 `draw_arc(center, radius, start_angle, end_angle, point_count, color, width, aa)` 对上。
- **证据**：`re/tools/ptr_slots.py 0x9bc020`（槽 → 包装 → 调用点）。
- **档位**：观测。
- **否证**：**就地更正** —— 某两个类的绘制曾被记成"两层矩形"，实际是 **`draw_arc`**（`0x1e`=30 个点）；`docs/16` §18 里"被调 API 未知"这一条至此落定。

## 38. `GraphwarRootNode` 真装配：3 个 manager 进容器、Setup 屏 → Game 屏、3 个假士兵

- 〔观测〕原版 `root+0x1668` 持有后端，`RcInner+0x238` 即后端载荷 `+0x220`，为客户端的模块表。早期演示曾把容器直接挂在根节点。当前正式客户端由后端持有，见[验证 §68](06-verification.md#68-按类型读取模块和请求添加电脑玩家)及[§102](06-verification.md#102-根节点与玩家档案初始化)。
- **结论**：屏切换仍走 `0x3af850` 的纯逻辑决策表（§15.5），Setup→Game 只是把两屏内容换成真节点；Game 屏里棋盘 + 3 个假实体（`sprite/texture` 走 §21.3 的三层贴图），`GraphwarPlane::_draw` 每帧真的被调到。
- **证据**：`client/tools/assemble_check.gd`；`root+0x1668`/`+0x16c8`/`+0x16a0` 三个字段的写入点。
- **档位**：观测（容器语义、屏切换）/ 自定（我方链接方式）。

### 38.2 「按类型查到 3 个」到底查的是什么

- **结论**：查的是**容器**：`root+0x1668`（manager 的 `Rc<RefCell<_>>`）→ 该 manager `+0x238`（容器）→ `.borrow().get_module::<X>()`；我方容器直接挂在根节点字段上 ⇒ **容器语义相同、链接方式不同**。**档位**：原版观测 / 我方实现。

### 38.3 两张屏：Setup 屏 → Game 屏

- **结论**：切换仍走 `0x3af850` 的纯逻辑决策表（§15.5）；两屏内容换成真节点后 `GraphwarPlane::_draw` 每帧真的被调到（`GraphwarRootNode` 的两跳链 `+0x1668`/`+0x16c8` 控制器 + `+0x16a0` 贴图加载器）。

### 38.6 与原版的差别（逐条，别当成"已复原"）

- manager 数 **22 vs 3**（22 = 观测，`docs/02` §22.4）；注册顺序没逐型对齐；容器挂法不同；`Weak` 环没接（原版各 manager 持 `Weak<RefCell<GraphwarModuleContainer>>`）；`GraphwarGameStateManager` 的 **296 B** 结构没按字节复原；`PlayScreen` 控制器**未**节点化；屏尺寸写死 `1600×900`（= `client/project.godot` 视口）；3 个士兵的坐标/名字/队伍写死（`DEMO_SOLDIERS`/`DEMO_PLAYERS`）；房间 6 字段照抓包夹具。
- **档位**：每行都是"我方选择 / 观测 / 未验证"之一，**不许**整段当"已复原"。


## 39. 用 `recovered-src/` 的 105 个原版 `.gd` 换视图层：清点 + 最小试验

- **结论**：105 个原版 `.gd` 的分母：**A 类"现在就能直接换" 40 个 / 820 行**；**B1 等 `PlayScreen` 装配 5 个 / 149 行**；**B2 平台桥 6 个 / 491 行**（桌面/headless 永远用不上）；**B3 空文件 1 个 / 1 行**；**B4 插件 53 个 / 2749 行**（永远不能换，AdMob 等）。
- **结论**：最小试验证明"原版 `.gd` 挂在我们注册的节点上"可行 —— 旗舰例：原版 `CampaingLevelsButtons.gd` 能驱动**我们注册的** `GraphwarButton`（`new()` + `set_name` + `add_child` 的 21 个关卡按钮）；`AdContainer.gd` 分三步（原样跑 → 有节点缺成员 → 补 2 个成员）暴露"我方节点必须补齐原版脚本用到的成员"。
- **证据**：57 条 headless 断言；`recovered-src/MANIFEST.tsv` 与 `re/tools/pck_extract.py`。
- **档位**：观测（可换性、行数）/ 推断（工作量与先后顺序，缺的是逐文件接线验证）。
- **注意**：这 105 个**全是小控件 + 插件**，没有 `play_screen`/`lan_lobby` 控制器 —— 这是 `AGENTS.md` §0.4 那条边界的直接判据。

### 39.6 「能直接用」的 40 个到底换来了什么

- 换来的是**布局/字号/自适应的原版实现**（那批脚本的绝大多数语义就是 `_ready` → `size_changed.connect` → 遍历子节点重算字号/边距）；**不是**控制器行为 —— 按钮按下去干什么仍在 Rust。

## 40. `FunctionDrawer` 如何管理棋盘上的 `Line2D`

〔观测〕棋盘的 `FunctionDrawer` 字段为每条曲线创建一个 `Line2D`，按帧追加点。〔逐位〕`0x498f13`–`0x498f36`，bucket 步长 **48 B = 4 B key + 4 B pad + 40 B value**，`+0x08` = `Gd<Line2D>` 指针、`+0x10` = instance id、`+0x18` = `Color`（16 B，alpha 在 `+0x24`），`movdqa xmm0,[rsp+0x30]` 是建节点时拼出的颜色。
- **结论**：多玩家颜色按"低字节 = R"解：id 2 的颜色 `0xff0000` ⇒ `(0,0,1,1)`（蓝）。
- **证据**：`append_window` 就是 §32.3 那条 `0x498d5a` 的 `ja`；`client/tools/*_check.gd`。
- **档位**：逐位（bucket 布局、颜色解码）。
- **否证**：两处按证据改了任务书的做法（见 `docs/06` 的同轮记录），此处只记"以指令为准"。

### 40.3 读出来的证据（指令级 / 逐位）

- bucket 步长 **48 B = 4 B key + 4 B pad + 40 B value**（`0x498f13`–`0x498f36`）：`+0x08` = `Gd<Line2D>` 指针、`+0x10` = instance id、`+0x18` = `Color`（16 B，alpha 在 `+0x24`）；多玩家颜色按"低字节 = R"解（id 2 的 `0xff0000` ⇒ `(0,0,1,1)` 蓝）。


## 41. 容器里从 3 个到 22 个：`GraphwarGameClient::new` 的注册序逐条定死

- 〔观测〕`GraphwarGameClient::new` 安装 22 个模块。实际客户端注册与演示槽读写分别核对，参见[管理器台账](161-manager-gaps.md)。
- **结论**：注册序（前 8 条，`模块 / 大小 / new / vtable / arm64 符号`）：`GraphwarTickHandler` 72 / `0x40b528` / `0x858b28` / `0x49e870`；`GraphwarClientConnectionHandler` 112 / `0x48b048`；`GraphwarLocalPlayerManager` 64 / 内联（`0x409eac alloc(0x58,8)`）；`GraphwarPlayerManager` 72 / `0x49d170`；`GraphwarSoldierManager` 72 / `0x49d590`；`GraphwarPlanePosManager` **24** / `0x3b89a0`；`GraphwarGameStateManager` **296** / `0x4ade6c`；`GraphwarFunctionManager` 32 / 内联（`Rc::new_cyclic_in 0x40a158`）。
- **证据**：调用点 = `0x4694f0 + k*160`（k = 0…24）里的 22 个，每条里的 `lea rip+disp` 给 vtable；按地址聚簇：`0x45035d..0x45143f`（20 条，服务端线程，含 `BanList`/`ServerConnectionHandler`）、`0x515658..0x517ee6`（24 条，其中 2 条是 `GraphwarBackend::start_*` 各注册一次）。
- **复算**（不依赖本仓库脚本）：`llvm-objdump -d --no-show-raw-insn --start-address=0x409c70 --stop-address=0x40a9bc …` 与 `--start-address=0x49e520 --stop-address=0x49f9d4 …`。
- **档位**：观测（型、大小、注册序）；尚未完全接通的事件路径以 `docs/161-manager-gaps.md` 为准。

### 41.2 22 条注册序（逐条证据）

- 每条包含「模块名 / 结构体字节数 / `new` 地址（或内联点）/ vtable 槽 / arm64 Location 符号 / 我方落码」；前 8 条见上文，其余 14 条见 `docs/161-manager-gaps.md` 与 `fixtures/` 中的注册序表。

### 41.4 演示装配的交互与类型

`RootWiring` 的 22 槽均可交互，20 槽直接使用复原类型。演示回合与历史使用单独的探针。时钟、连接、房间状态、函数和障碍管理器共用内部队列。位置表也在内部登记回调，位置通知写入外层 `KernelBus`。离线演示的网络状态由检查代码提供，实际联机通过[连接管理器](06-verification.md#27-客户端建连与同步收包)收包。

复跑 `cargo test --offline --features gdext-bindings --lib -- root_wiring play_flow_class` 和 `godot --headless --path client --script res://tools/assemble_check.gd`。这两项检查演示槽的交互和换局隔离。

## 42. 历史接线记录索引

- 早期逐轮接线过程记录已清理（变更历史见 `git log`），有效结论已合流至 §15 / §17 / §21 / §48 / §52 / §53，保留本节编号以兼容既有引用。
## 43. 把原版视图脚本换进 `client/`：换 24 个 / 跳 15 个

- **结论**：§39 那份"40 个可直接换"的清单**口径对不上**（就地更正）：按"能被现有装配跑起来"重算 = **换 24 个文件 / 79 个运行实例、跳 15 个**（跳的理由逐条在 §43.3）。
- **历史记录**。首批替换了 24 份视图脚本。后续批次的文件数和归属见 §66、§82，现行别名与构建时的处理见 §80。
- **证据**：`fixtures/view_layer_ledger.tsv`（逐份：文件名 / 原版字节数 / sha256 / 换或跳 / 理由）；`bash client/run.sh selftest`。
- **档位**：观测（换了哪些、字节数）/ 推断（跳掉的那些何时能换）。

### 43.3 跳了哪些：15 个（逐个理由）

- 三类理由：① 依赖还没装好的装配（`PlayScreen` 子树）② 平台桥（桌面/headless 用不上）③ 依赖我方还没实现的成员/信号。逐份见 `fixtures/view_layer_ledger.tsv` 的 `reason` 列。

### 43.5 验收（命令可原地复跑）

- `bash client/run.sh selftest`（回归保护，条数不写死）；`bash client/run.sh dump` 对比节点树；逐份 `cmp` 原版字节（`git hash-object` 对得上 `recovered-src/`）。

### 43.6 换来了什么、还没换来什么（与 §39.6 一致）

- 换来**布局/字号/自适应**的原版实现；**没**换来控制器行为（那在 Rust）。

## 44. 士兵/靶子不再是纯色方块：`GraphwarTextureLoader` 三张表接上真贴图

- **结论**：原版按 **`skin` / `face` / `hat` 三个名字**取图，名字链：`ready` 订的三个 graphics 事件（判别值 **51/53/55**）→ 写 `HashMap<i32, String>`（`+0x30`）→ `get_entity_*_sprite` 按**实体 id** 查表取贴图（`get_entity_skin_sprite` x86 **`0x4bb6b0`** / arm64 `0x4c1068`，表项步长 `0x20`、键在 `-0x20`）。
- 〔观测〕实机场景 `EntityDrawer::process` 与房间共用根节点加载器的三张外观表，详见 [验证 §97](06-verification.md#97-房间模板和贴图加载器)。本节早期 `set_entity_look()` 探针仍有自己的离线路径表。
- **证据**：默认外观名 = `GraphwarPlayerConfig::new` 的字面量 `yellow` / `regular_eyes` / `soldier_helmet`（arm64 `0x39152c..0x3915a4`）；写入者 `GraphwarGraphicsManager::set_skin_graphics` x86 `0x468c70` / `set_face_graphics 0x468b60` / `set_hat_graphics 0x468a50`；`EntityDrawer::ready 0x4b4130` 订 6 个事件（第 4/5/6 个是三个 graphics 事件，`.rodata 0x1c2a95..0x1c2af6`）。
- **档位**：观测（名字链、地址）。每实例独立表限于早期探针。

### 44.0 先说没做到的

- 本类**没有事件通道**（不改 `ready` 的订阅），名字由调用方注入；`client/assets/` 里缺的贴图**不修只列**。

### 44.2 三类贴图各自怎么来 / `client/assets/` 里缺什么

- 皮肤/脸/帽三张表分别由 `set_*_graphics` 写；缺的资源按 §5 的规矩从使用者 pck 解（不入库），缺什么见 §44.7 的诚实清单。

### 44.3 接上了什么（`src/_scaffold/entity_drawer_class.rs`）

- 三个 `get_entity_*_sprite` 的"懒建 + 缓存"副本 + `add_child` 顺序（§21.3），消费者 = `update_sprite`。

### 44.4 `update_sprite` 那条 `unit = 128/tex_w` 现在真的起作用了

- 原版对**每一层**读**它自己**贴图的宽度（`0x4b9530`），所以三层可以不同尺寸；我方接上真贴图后 `tex_w` 不再是常量 ⇒ `128/tex_w` 生效（§21.6 的公式）。

### 44.7 仍然没解决的（诚实清单）

- `client/assets/` 里仍缺的图标名；我方"每实例一份 loader"与"共享一份"在**多实例**下的行为差异（无原版证据）；hat/face 的 `texture_filter`/`flip_v` 之外的重叠顺序（按 `add_child` 序，观测）。

## 45. 位置管理器和共享表

〔观测〕`GraphwarPlanePosManager` 的 24 B 依次是自身弱引用、事件队列和 `Arc<Mutex<GraphwarPlanePosData>>`。Android `0x4199a0` 写首字段，`0x3b8180` 取第三个字段。内层 48 B 是 `HashMap<u32, PosDef>`，Mac 的插入实例保留 `RandomState`。位置三项按 `PosInfo` 命名为 `pos_x`、`pos_y`、`radius`。〔推断〕原始字段名及可见性仍未知。

〔观测〕`new_connection_event`（5）先列出键，再逐个查表发送 `PosInfo`（26）。两步之间删除的项目会跳过。`entity_removed_event`（14）只删指定键。设位置时先释放锁再入队。参见[位置与队伍的锁](06-verification.md#87-队伍数据与四类管理器的重发和移除)及[值类型与遍历](06-verification.md#92-位置生命与效果表的类型和遍历)。

## 46. 实体绘制使用的位置顺序

〔观测〕Linux `EntityDrawer::draw` 在 `0x4b2e32` 取 ID 列表，`0x4b314b` 逐个取位置。Windows 的数据方法 `0x1800d9bb0` 返回迭代器。Mac 的管理器收集器接收键值对迭代器并取 ID。原版在当前散列表的枚举顺序下绘制，未见按 ID 排序。〔未知〕跨进程的散列顺序。

复原端的实体和准备圈从同一容器取位置。在[离线会话](../scaffold/live_runtime.rs)中，`get_all_positions_sorted` 与 `positions_sorted` 只生成按 ID 比较的快照。两种插入顺序产生相同的排序结果只验证探针。运行时检查见[实体贴图和位置的生命周期](#109-实体贴图和位置的生命周期)。

### 46.3 按实体号查皮肤、脸和帽子

〔观测〕Linux `get_entity_skin_sprite`（`0x4bb6b0`）、`get_entity_face_sprite`（`0x4bb0a0`）和 `get_entity_hat_sprite`（`0x4b9e70`）在缓存未命中时经 `0x46a8e0` 取 `GraphwarGraphicsManager`，以实体 ID 查名字，再按名字向加载器取纹理。三张 `HashMap<u32, String>` 的起点相对管理器数据为 +24、+72、+120。三处访问的字段有相同的 48 B 间距。独立的标签缓存和精灵缓存属于绘制层。它们与名字表的清理时机见[实体绘制验证](06-verification.md#76-从位置记录到实体节点)。

## 47. 位置与外观的输入路径

〔观测〕位置报文从 Linux `0x3e2830` 的 `0x3e32d4..0x3e32ee` 取三个坐标字和实体号，经 `0x3e3347` 设置位置。图形事件 51、53、55 的键也是实体号。`EntityDrawer` 在 `ready` 时订阅六种事件，回调置脏，实际内容由管理器提供。参见 §109。

### 47.1 两条链路各自通到哪一环

- 位置链：远端事件处理器 → 位置表 → `draw`；外观链：graphics 事件 51/53/55 → `GraphwarGraphicsManager` 的三张 `HashMap<u32,String>` → loader 的三张表 → `get_entity_*_sprite`（§44）。两链在 `EntityDrawer` 汇合。

### 47.2 `pos_info_event`(26) 的载荷

〔逐位〕事件标签为 26，+8、+16、+24 分别对应横坐标、纵坐标和半径，+32 是实体号。写入和重发的对拍见 §45。

### 47.6 乱序与移除

〔观测〕原版实机收到移除事件后，位置表删键与绘制层回收节点是两个步骤。多次写同一外观键会覆盖名字表，已经创建的精灵能否换图取决于缓存是否重建。〔未知〕不同进程之间的订阅枚举次序。见 §109 和[外观重发](06-verification.md#86-外观段位和队伍配色)。

## 48. 谁每帧驱动事件泵：`GraphwarGameClient::process` = **x86 `0x518400`**，泵挂在 60 Hz 定步循环里

- **结论**：`GraphwarGameClient::process` 的 x86 地址 = **`0x518400`**，四条互不依赖的证据：① Location 锚（arm64 名经 `(file,line,col)` join，`fixtures/name_to_addr.tsv` 的 `GraphwarGameClient::process` 行）② Windows 2.0.60 同名同形（PE `_ZN12graphwarrust20graphwar_game_client18GraphwarGameClient7processE` @ RVA `0x133390`）③ arm64 未 strip 符号同形（`0x40ac00`，344 B，体内四个 `bl` 目标全有名）④ x86 体内唯一性（`call 0x519450` 全 `.text` 只 3 处：`0x4500c0` 两处 + **`0x518484`**）。
- **结论**：泵挂在 **60 Hz 定步循环**里：墙钟时基（不读 `delta`）、欠几个 tick 转几圈、每圈"先 tick 后泵"；frida 两次独立运行都是 `process` **每帧 1 次**、泵 **60 Hz**。
- **证据**：`.reference/venv/bin/python re/tools/addr_probe.py callers 0x519450` ⇒ 3 处；frida 运行时观测。
- **档位**：观测（身份、频率、顺序）/ 未知（原版门 `[backend+0x1e0]` 在我方没有对应物）。
- **否证**：旧记"`0x515dc0` 里的两个 `call` 是内联后的 ReplayPlayer/GameClient `process`、x86 未定位"**不成立**（`0x515dc0` = `GraphwarBackend::process`，它每帧调一次 `0x518400`）。

### 48.1 身份（四条独立证据）

- 见上条四点；每条都能单独定位，互不依赖。

### 48.2 逐环节地址：引擎 `_process` → … → 事件泵

- `GraphwarRootNode` 的 gdext `__virtual_call(name, hash)` x86 `0x40cdc0` → `GraphwarBackend::process 0x515dc0` → `GraphwarGameClient::process 0x518400` → `get_time_to_tick 0x519450` / `tick 0x518240` / `process_events 0x3d3630`。

### 48.3 `0x518400` 的逐指令读法（x86 全文 + arm64 命名对照）

- 〔观测〕循环头 `0x518484` 每次调用 `0x519450`，退出前再探一次。`0x51848e` 比较的 `0x3b9aca00` 是 `Option<Duration>::None` 的纳秒哨兵，表示到期。随后 `0x518240` 取槽 1，结束容器借用，`0x518297` 调 `0x519840` 将事件写入队列。外层再调 `0x3d3630`。单独调用 tick 不泵事件。

### 48.4 运行时（frida，两次独立运行）：`process` 每帧 1 次，泵 60 Hz

- 两个 metric 分开记：`ticks` 与 `pumps` 各 +1，可自查（`stats().pumps == stats().ticks`）。

### 48.5 `KernelBus::pump` 应该挂在哪（结论）

- 挂 `GraphwarBackend::process` 每一次的影子位置（每帧一次），**不**挂播放屏 `_process`（理由与触发条件见 §58）。

## 49. `EntityDrawer` 的门控换成真查询：`get_alive`(0x454950) + `is_on_turn`(0x462b50)

- **结论**：原版画谁 = `LifeManager::get_alive`（**`0x454950`**，`0x454950..0x454b32`，482 B）+ `TurnManager::is_on_turn`（**`0x462b50`**，`0x462b50..0x462c07`，183 B）；`get_alive` 按 `u32` id 查第一张表（`+0x18`）里的 8 字节值、返回**值里的第 1 个字节**，查不到**返回 `2`**；`is_on_turn` = `id ∈ get_current_turn_soldiers() ∪ get_current_turn_players()`。
- **结论**：门在 `draw` 里的用法（观测）：`0x4b3199 call get_alive` → `0x4b32e2 test r14b,r14b`；`0x4b31ac call is_on_turn` → `0x4b34c3 test bl,bl`；两处 `je 0x4b37f0`（循环尾）⇒ 两门**都真**才画。
- **证据**：`python3 re/tools/addr_probe.py dis 0x454950`；`0x46c2c0`/`0x46b740`（两 manager 的取用）。
- **档位**：逐位（两个门函数体）/ 观测（`draw` 里的使用点）。

### 49.5 仍是推断 / 未知

- 我方 `prep` 成员集合与"两门同时为真"的**等价性**（要改 `GraphwarLifeManager`/`TurnManager` 才证）；门在"拿不到 manager/开关关掉"时的回退（原版走 `je` 到循环尾 = 不画）。

## 50. `TurnData[+0x58]` 解开了：那是 `TurnMode` 字节

- **结论**：`0x58` = **`TurnMode`** 字节：`0`=`SequentialTurns`（单玩家 + 单士兵）、`1`=`SimultaneousTurns`（全玩家 + 各自当前士兵）—— 判据 `0x4627e3`/`0x4628fc` 的 `cmp byte ptr [rsi+0x58],0` + `je`，serde 侧 `0x3cbf70` 的 `!=1` 分支取 `'SequentialTurns'`、`0x3cbfcd cmp byte[r14],1` + `je` 取 `'SimultaneousTurns'`（17 B，`0x1c18e4`）。
- **结论**：顺序支的两个 getter：`get_current_turn_players 0x4627c0` = **单元素** `出场序表[current]`（`[+0x8]` 指针、`[+0x10]` 长度、`[+0x18]` = 当前玩家游标 `usize`；表空 ⇒ 空 `Vec`）；`get_current_turn_soldiers 0x4628d0` = `players[current]` 那条记录的 `soldiers[cursor]`，记录不存在 ⇒ 空 `Vec`（**不换人**）。
- **证据**：`0x462c10 get_turn_mode`（`0x462c4e movzx eax, byte ptr [r14+0x70]`，`ArcInner` ⇒ `data+0x58`，`Mutex` 在 `+0x10`、`data` 在 `+0x18`）；`0x462d20 set_turn_mode`；入站广播由 `GraphwarTurnManager::set_turn`（`0x4638f0`）更新两个游标。
- **档位**：逐位（枚举值、分支、游标语义）。

### 50.6 仍是推断 / 未知

- 〔观测〕`0x470139` 在开局重建 `TurnHolder` 时清零士兵游标。玩家游标由 `0x46faf0` 保留，见 [14-turn.md](14-turn.md) §2.1–2.2。旧探针里的无管理器回退仍没有原版依据〔未知〕。

## 51. 60 Hz 定步 `process` 循环落进内核

- 〔观测〕`GraphwarGameClient::process` 驱动同名 `tick` 与处理器。玩家版由后端直接持有 `GraphwarGameClient`。研究驱动 `LiveGameClient` 在相同到期条件下交付载荷，见[玩家与研究会话的构建边界](06-verification.md#308-真实客户端和研究用会话)。未到期时不读流，不限制单帧追赶步数。`GraphwarTickHandler` 的基准与覆盖值为单调时钟 `Instant`，累计量使用 `Duration`。每步 16,666,666 ns，计数自增后若为 60 的倍数则额外发起 `TickRequest`，回绕到 0 也成立。
- 〔逐位〕时钟边界及事件序列见 [验证方法 §20](06-verification.md#20-客户端构造事件队列与连接路由)。演示总线 `KernelBus` 和 [`ProcessLoop`](../scaffold/tick_probe.rs) 供固定时间的接线测试使用。实机由 `GraphwarGameClient::process` 查询时钟。等待结果为 `None` 时才推进，`Some(Duration::ZERO)` 也会退出。各平台原版空值的寄存器表示见[时钟查询](06-verification.md#115-时钟查询和空值表示)。

### 51.5 剩余差异

- 〔观测〕联网和战役客户端先装 22 个模块，再在连接前注册第 23 个模块 `GraphwarGameRecorder`。其 32 条订阅加上原有 69 条共 101 条。播放回放时不装录制器。自动保存、退出保存和列表回读见[验证 §30](06-verification.md#30-回放录制与读取)。

- 〔观测〕`0x515dc0` 每帧先调一次播放器，再由客户端逐步追赶时钟。控制墙钟前进 300 ms 时同帧补 18 步，新增到期的回放事件留到下一帧。复原端已移除原先的 12 步限制和重锚。

## 52. 播放屏的流程搬进 Rust：胜负判定 + 射手轮转

- 〔观测〕胜负投影由 `src/graphwar_play_screen_control.rs` 的 `LevelRules::evaluate` 读取，存活队伍的原版依据为 `0x473520`。实际首回合与后续换人分别由 `0x470266` 与 `0x475db5` 调用 `GraphwarTurnManager::next_turn`（`0x463da0`）。早期 `GwTurnDriver` 只保留为独立探针。
- 〔观测〕`0x463f40..0x463f58` 与 `0x464169` 均先自增再取。`0x464016` 的 0 号哨兵只出现在同时分支。顺序模式一圈找不到可用单位时不发 43，见 [14-turn.md](14-turn.md) §2.2。
- 〔观测〕`GraphwarModeManager::new`（`0x5186c0`）初始化 `Timer1m / EveryUnit / NormalFunction`。`0x49be4d` 通过槽 `0x9bbfc8` 调用 `set_time_mode`（`0x518530`），写 `+0x18` 后发布 48。客户端的 49 号入站事件走回合管理器，不能把其中的计时标志当成该模式字节。
- 自检的对战用例等到本地可提交后才输入函数，按起始回合数和新增的 `FunctionPoints` 检查提交及电脑接手。原版开局旋转允许电脑先手。

### 52.5 `KernelBus::drive_frame` 与 60 Hz 运行时接线（已于 Wave 4 Slice 3A 接通）

- 历史暂缓门禁已于 **Wave 4 Slice 3A** 解除（见 §58）：`GraphwarRootNode` 现直接驱动 60 Hz `GraphwarBackend::process`（全四模式含 `GraphwarReplayPlayer` 共用同一时基），旧仿制 `play_screen.gd` / `replay_file.gd` / `net/*` 已整段删除。

### 52.6 诚实清单（还留在 GDScript 的流程 + 缺什么证据）

- 倒计时标签文本（`_update_timer_label`）仍在 GDScript（纯显示）；回放局的流程仍由 §56 的 `GwReplayDriver` 推；`TurnData` 的写入时机只到"观测"级。

## 53. 播放屏的弹道生命周期搬进 Rust：从每帧判断到事件驱动

- **结论**：宿主 = `graphwar_play_screen_control.rs` §6 `ShotLifecycle`（`begin`/`advance`/`flush`/`land_all`/`settle`/`abort`/`snapshot`）+ §7 `TurnClock`（`turn_duration_ticks`/`end_of_turn_tick`/`advance`/`seconds_left`/`decide`），对应原版 `handle_tick 0x470840` + `execute_results 0x472470`（现均在 `graphwar_game_state_manager.rs`）。
- **结论**：三条逐位细节：① 命中**按弹道点序号**排队落地（`0x472814 mov 0x10(%rax),%r13` = 记录 `+0x10` 点序号 → `shl $0x4` → `movdqu -0x10(%rdx,%rcx,1)`，16 字节/点）② 死亡块的 tick = `[模块+0x58] + X/**30** + 60`（`0x472ce6` 的 `0x88888889` 魔数除法 + `add edx,0x3c`；**除以 30 不是 60**）③ 到点自动开火 = `0x470989` 的三个合取项。
- **证据**：上述指令地址逐条；`docs/14-turn.md` 的真报文。
- **档位**：逐位（点序号、30 除）、观测（合取项语义）。

### 53.2 落地位置（文件 / 函数）

- `src/graphwar_play_screen_control.rs` §6/§7；GDScript 侧只剩"秒数怎么画成 `MM:SS`"。

### 53.4 GDScript 里还剩哪些"根据游戏状态决定做什么"的分支

- 只剩显示层的格式化（`MM:SS`、标签文本）；判断类分支已全搬。

### 53.5 证据（逐条能指到地址或真报文）

- ① `0x472814`（点序号）② `0x472ce6`（÷30 + 60）③ `0x470989`–`0x4709ec`（自动开火）④ `0x473520`（胜负）⑤ `0x463da0`（轮转）。

### 53.6 诚实清单（仍然留在 GDScript 的流程）

- 回放局的弹道仍走 `GwReplayDriver`（§56）而非本层的 `ShotLifecycle`；`MM:SS` 的取整规则是我方自定（原版标签无逐帧观测）。

## 54. 三个 `assembled` manager 升 `wired`：`Rank` / `Name` / `LocalPlayer`

- **结论**：升 `wired` 要三件（构造点、订阅、发布）；三格全部补齐：`RankManager`(72 B, 槽 22) `new 0x454f30`（call 点 `0x517edb`）/ `NameManager`(72 B, 槽 20) `new 0x519100`（`0x517e63`，`alloc 0x60`）/ `LocalPlayerManager`(64 B, 槽 3) **内联**在 `0x517690`（`0x51792a alloc 0x58`，无独立符号）。
- **结论**：三个的 `handle_entity_removed_event`（Rank `0x454e80` / Name `0x519030` / LocalPlayer `0x51a610`）**体内零 `add_event`** ⇒ 它们只消费不发布。
- **证据**：订阅链 `调用点 → 闭包 vtable +0x20 → 跳板 → 处理器` 逐条给出；`LocalPlayerManager` 的 64 B 8 条写入点排全（`+0x18` connected 构造只清 4 字节、`+0x1c` connection_id 构造**无**写点、首次在 `0x51a593`）。
- **档位**：观测（三件齐备）/ 推断（字段真名）。

### 54.3 补上的三个字段级结论（上一轮登记的缺口）

- `+0x38` 不是 8 字节而是 16 字节（写点 `0x517965 mov [rax+0x38], rax`，`rax` = 盒基）；`+0x18`/`+0x1c` 的初值不来自构造器；三格的 `new_connection_event` 长度都是 `0x14`。

### 54.5 观测口（我方自造，原版没有）

- 我方给每格加了 `/…/status()` 一类只读观测口（原版没有）⇒ 这些是**契约/回归**用，不是复原证据。

## 55. 再升 4 格：`Color` / `Soldier` / `Graphics` / `FunctionHistoryRecorder`

- **结论**：四格升 `wired`：`ColorManager`(120 B, 槽 21) `new 0x465620`（`0x517e9f`，`alloc 0x90`）/ `SoldierManager`(72 B, 槽 5) `new 0x455760`（`0x517af8`，`alloc 0x60`）/ `GraphicsManager`(168 B, 槽 16) `new 0x469390`（`0x517d73`，`alloc 0xc0`）/ `FunctionHistoryRecorder`(48 B, 槽 19) `new 0x3f10a0`（`0x517e27`，`alloc 0x48`）。
- **结论**：`SoldierInfo`(15) 的发布在 `GraphwarGameStateManager::add_soldier_to_player`（`0x474a10`，Location 命中 `src/graphwar_soldier_manager.rs:65:26`，块 `0x474b38–0x474bab`）：`0x474b50` 用原子计数器（`0x9c10c0`）发新兵 id 当 **key**、`ebp`（owner）当 **value** 插入。
- **证据**：订阅链逐条 + 弱/强计数（`0x517e8c` 按弱计数 `[r15+8]`+1，`0x517e83` 按强计数）；建盒 `0x524140`/`0x522890`/`0x522710`/`0x524237`。
- **档位**：观测。

### 55.2 四个字段级结论（上一轮登记的缺口）

- `SoldierInfo` 的 key = 新兵实体 id（原子计数器）、value = owner；`ColorManager` 的 `+0x58` 一族是颜色表本体；`FunctionHistoryRecorder` 的容量/去重见 §32.4。

## 56. 回放的驱动搬进 Rust：`GwReplayDriver` —— 按 tick 推进，不按帧

- **结论**：回放驱动按 **tick** 推进（不按帧、不按墙钟），60 tick/秒（`docs/14-turn.md` 观测）；落在 `re/scaffold/replay_driver.rs`（`GwReplayDriver`），GDScript 侧只剩"把 tick 画出来"。
- **结论**：`stats().pumps == stats().ticks` 是**两条独立计数**（tick `0x518499` → 泵 `0x51849f`，一个循环体里先 `ticks += 1` 再 `pumps += 1`）⇒ 可自查，不是同一个变量除以二。
- **证据**：`0x518499`/`0x51849f`；`re/tools/frida_replay_clock.py`（运行时时钟）；`docs/14-turn.md`。
- 〔观测〕本节记录旧驱动的验证。`0x4c6f40` 负责列表，实际播放从后端 `0x515dc0` 进入，详见 §65。
- **否证**：旧记"回放按帧推进"作废。

### 56.2 落地位置（文件 / 类型 / 接口）

- `re/scaffold/replay_driver.rs`：`GwReplayDriver`（`begin`/`advance`/`snapshot`）；几何与颜色照内核重算。

### 56.3 按 tick 怎么走：五条真值 → 代码落点 → 断言

- 五条真值（tick 频率、顺序、时钟源、门、统计可自查）逐条对到一行代码；断言在 `tests/` 与 `client/tools/play_flow_check.gd`。

### 56.4 GDScript 侧 before → after

- `replay_player.gd` 的局面机 → 删除（§59）；`play_screen.gd` 只调 `GwReplayDriver` 的 4 个入口。

### 56.5 三处接口上的说明（GDScript 侧要改的）

- ① 入口从"每帧 `_process`"改成"喂 tick"② 时钟从 `_process(delta)` 改成内核 tick ③ 状态查询改成读 `snapshot()`。

### 56.6 诚实清单（仍然留在 GDScript / 没搬的）

- 〔观测〕本节的 `playing` 属于旧驱动。原版 `0x515dd1` 检查后端 `+0x1e0` 的客户端，再检查 `+0` 的可选播放器。`0x4c6f40` 的列表处理与这两步分开，见 §65。

## 57. 退役旧回放局面机：`GwReplayDriver` 承接 `replay_player.gd`

- **结论**：`client/` 的旧回放局面机已**整份删除**（§59 收尾）；行为由 `GwReplayDriver` 承接，**逐位相同不是近似**（`fixtures/replay_player84.txt` 21 个键 / 48 行做固化对拍）。
- **结论**：新增"旧局面机不许长回来"的断言（`play_flow_check.gd` 第 17 组）⇒ 删掉的东西有机器看门。
- **证据**：`fixtures/replay_player84.txt`；`grep` 全仓残留引用为 0（2026-11-10 复核）。
- 〔观测〕旧对拍表覆盖局面快照。原版逐帧派发和按钮顺序另见[验证 §31](06-verification.md#31-回放播放与检查点)。
- **否证**：任务书"只砍到 65 行、文件保留"被证伪 —— 最后是**整份删除**（§59）。

### 57.3 删了什么 / 为什么文件没有整份消失（任务前提被证伪）

- 先砍到 65 行、后发现剩下 65 行也只是转发 ⇒ §59 整份删除；`replay_player.gd` 现在**不存在**。

### 57.5 行为一致性：逐位相同，不是近似

- 21 个键的对拍表逐行相同（`fixtures/replay_player84.txt`）。

## 58. 60 Hz 活体运行时与纯原版 `main.tscn` 最终切换（Wave 4 Slice 3A / 3B，C-15 关闭）

- **Slice 3A（当时的 60 Hz 运行时，现行客户端见[会话分层](06-verification.md#308-真实客户端和研究用会话)）**：解除历史“不接 `KernelBus::drive_frame`”门禁，由 `GraphwarRootNode` 直接驱动 60 Hz **`GraphwarBackend::process`**（`LiveGameClient` + 内嵌双栈 `[::]:0` `GraphwarGameServer` + 活体 TCP `GraphwarClientConnectionHandler` + `GraphwarReplayPlayer`），全四模式共用同一时基；删除 8 份仿制 GDScript（−5,359 行）与 4 份无用 `_scaffold/*_class.rs`（−1,421 行），`FunctionDrawer` 彗星头迁至 `z+1`、Bot 未钳位 `difficulty_params(level)` 与 25.0 s 墙钟、`GraphwarFunctionInput` 对齐原版 `process()`；`GraphwarGameClient::process` 与 `GraphwarTurnManager::get_end_of_turn_tick` 升至 F1（`F1 = 366/527`）。
- **Slice 3B（纯原版 `main.tscn` 切换，关闭 C-15）**：`client/scenes/main.tscn` 替换为与 `recovered-src/main.tscn` **逐字节一致**的原版入口场景（配套 15 份 `*.tscn.remap` 含 `GameSetup.tscn.remap` 与 6 份平台 holder 链接），从 `client/project.godot` 移除 `[autoload] App`，删除最后 **14 份仿制 GDScript（2,698 行）+ 12 `.uid`**（`main.gd`、`app/*`、`core/*`、`ui/*`），**`client/src/` 现仅含 44 份原版视图 `views/*.gd`（非视图 `.gd` = 0）**；`client/tools/selftest_runner.gd` 直接加载纯原版 `main.tscn` 跑通全部 34 组自检（`742/0, 0 ObjectDB leaks`），15/15 无头检查 `1,933/0` + `join_handshake_probe` PASS，三轴回放 `647/647/647` 全过。
- **最终 Xvfb 1920×1160 对拍（纯原版 `main.tscn` vs 原版 Linux 2.0.60 `opengl3`）**：

| 流（flow） | 画面 | L1 / L2 Over | 跨侧像素差（占比） | max\|Δ\| | 结论 / 备注 |
|---|---|---:|---:|---:|---|
| `static` / `player` / `lobby` / `replay` / `endgame` | **9 屏**：`menu` / `campaign` / `level_popup` / `player_skins` / `player_faces` / `player_hats` / `lan_lobby_local` / `replay_lobby` / `endgame_popup` | PASS / 0 | **0 (0.0000%)** | **0** | **9/9 像素完全逐位一致** |
| `replay --seed-replays` | `replay_play` / `replay_end` | PASS / 0 | **856 (0.0384%)** / **1,126 (0.0506%)** | 255 | 匹配 856 px 基线 / +270 px 墙钟光标闪烁 |
| `endgame` | `match_ready` / `match_play` | PASS / 0 | **1,343 (0.0603%)** / **1,611 (0.0723%)** | 255 | 活体 60 Hz 飞行弹道；低于原版自身噪声 `0.698%`（10×） |
| `setup` | `game_setup` / `add_bot` | PASS / 0 | **986 (0.0443%)** | 241 | 仅左下角随机 TCP 端口数字 `[144,1130,217,1150]` |

### 58.3 历史触发条件结案

- 原三条触发条件已全部满足。下行分派直接写位置表（`ModuleContainerRemoteHost` 现只供测试），`GraphwarBackend::process` 统一 60 Hz 驱动且 `GraphwarReplayPlayer` 共享同一 `GraphwarTickHandler` 时基（单时钟源，无冲突）；`process_loop_check.gd`（67/0）与 `tests/wave4_slice3b_truth.rs` 验收通过。

## 59. 退役收尾：`replay_player.gd` 整份删除

- **结论**：`client/` 里 `replay_player.gd` **已不存在**；播放屏那 4 行改成问 Rust（`GwReplayDriver` 的入口）。
- **结论**：这张表本身**没有新增证据**，只是换了落点（证据仍来自 §56.3 的五条真值）。
- **证据**：`grep -rn replay_player client/` 为空；`play_flow_check.gd` 第 17 组的五条断言。
- **档位**：观测（文件不存在、断言绿）。

### 59.6 残留引用（`grep` 全仓，复核过）

- 残留 0 处；文档里提到它的地方都改成"已删除"。

## 60. `GraphwarGameStateManager` 的事件层搬出 `src/game.rs`：3 个处理器 + 7 条订阅

- **结论**：三个处理器搬回原版模块文件（函数体一字未改）：`handle_tick`（`0x470840` / 816 B）→ `impl Match` in `src/graphwar_game_state_manager.rs`、`handle_graphics_info`（`0x4741a0`，arm64 `0x4aa304`）、`entity_removed` 处理器（`0x476a20`）；事件层 = `SUBSCRIBED_EVENTS[7]`（名字 / 判别值 / 原版处理器名 / 订阅点 `0x477c92…` / 处理器入口 / 体内 `add_event` 数 / 我方是否实现）。
- **结论**：另外 4 个处理器（`new_connection 0x477140` / `connection_removed 0x477540` / `function_points 0x4758b0` / `chat_message 0x473d00`）在 `src/` 里**一行都没有** ⇒ 仍缺。
- **证据**：`.reference/venv/bin/python re/tools/addr_probe.py --so .reference/game/libgraphwarrust.so dis 0x477bc0 | grep -c "slot 0x9bac88"` ⇒ **7**。
- **档位**：观测（搬迁前后函数体相同）。

### 60.5 为什么仍不升档

- 事件层的**形状**对上了，但 7 条订阅里只实现了 3 条处理器、且 4 个处理器缺 ⇒ 按 `wired` 三件判据不满足，保持 `assembled`。
## 61. 客户端拿到像素级真值：主菜单 0 像素差；回放三屏的差距是缺元素不是差一点

- **结论**：主菜单做到 **0 像素差**（正版二进制 vs 我方帧）；回放列表 / 回放屏 / 播完三屏当时**不过**，而且差距的性质是**元素缺失**（士兵、靶子、名字标签、播完态画面）而不是"版式差几像素"。
- **结论**：回放屏的版式对照用同一份回放 `1793897298`（可复跑的前提：两侧喂同一份 replay + 同一 tick）。
- **证据**：`re/tools/frame_capture.py` 的差值表（口径 `tol>32`）；真帧。
- **档位**：观测（像素差）/ 未知（回放屏播放时钟，当时见 `0x4c6f40` 未解，§65 结案为"没有时钟"）。

### 61.4 时钟：`load()` 之后该不该自己走

- **结论**：按真帧与 `0x4c6f40` 的读法，回放屏控制器**不做时钟**（纯 UI，§65）⇒ `load()` 之后的时间推进由驱动层负责，界面只画。**档位**：观测。

## 62. 回放的第一次暂停

〔观测〕点击回放后，`GraphwarBackend::start_client_to_replay` 把播放器推进到下一个检查点并暂停。根节点切换按钮版式，再走一次常规帧，按该帧的游戏状态决定页面。干净配置下此时 Master 仍开着。手动播放和暂停才根据切换后的状态写隐藏静音位。复跑见[启动过程](06-verification.md#168-点击回放后由谁决定切屏)和[全库对照](06-verification.md#169-初次暂停静音与整库回放入口)。

### 62.2 回放版式

〔观测〕`GraphwarPlayScreenControl` 写五个节点的可见性（§86）。其中 `FireContainer` 被隐藏，子按钮仍是本地可见且未禁用。两者同样能让使用者看不到发射键，但对应不同的控件属性。

### 62.3 只读函数框

〔观测〕回放旁观时 `GraphwarFunctionInput` 设 `editable=false`。同时行动时，输入框显示的函数可随本回合士兵的遍历次序变化。找不到士兵归属时保留旧文本。已选中士兵但缺函数时清空。顺序与归属的逐帧对照见[输入框选择和写入时机](06-verification.md#170-输入框选择士兵和写入回合号的时机)。

## 63. 回放列表（S2）行结构按原版重做：五段

- **结论**：一行 = **[录制时间(带秒·UTC)] [关卡名] [4 个模式图标] [▶]**；整屏做到 **0 像素差**。
- 〔观测〕列表左侧的 UTC 时间来自**文件名**，对局名来自最后一条 `GameNameInfo`。后者缺席或为空就不建行。现由 `GraphwarReplayScreenControl` 从读取器的 `EventInfo` 中提取，见[回放列表与点击回读](06-verification.md#32-回放列表与点击回读)。队首文件名如何分别交给读取器和条目，见[历史版本与复制路径](06-verification.md#894-回放列表何时取队首和读文件)。
- 〔观测〕首次打开时若目录尚未建立，`get_files_at` 会输出一次无法打开目录的错误，仍可进入空列表。目录存在且为空时没有这条错误。两个文件即使局名相同也能分别显示，见[回放目录刷新验证](06-verification.md#217-回放目录刷新与文件名生命周期)。
- **证据**：真帧（正版二进制）；`re/tools/frame_capture.py --flow replay --seed-replays`。
- **档位**：观测（行结构、像素差）。
- 〔观测〕`client/scenes/screens/replay_lobby.tscn` 的 `ClipButton` 已设置 `clip_children = 2`。

### 63.5 对局名容器的视图脚本

- 〔观测〕`client/scenes/screens/replay_entry.tscn` 通过 `res://GameNameContainer.gd` 使用原版视图，脚本位于 `client/src/views/GameNameContainer.gd`，见 §78.4。

## 64. 战役选择屏 / 关卡弹窗：两处源码级修正让两屏逐像素相同

- **结论**：两处**源码级**修正就把两屏做到**逐像素相同**：① `clip_children = 2` —— 返回键圆角外侧那 **152 px** ② 21 个关卡数字的**字色是引擎默认主题的三档**，不是 app 主题的白。
- **结论**：这两条的判据都在 `recovered-src/` 的原版 `.tscn`/`.tres` 与真帧里，不是"看着像"。
- **证据**：真帧逐像素；`recovered-src/` 的 `.tscn`；`re/tools/frame_capture.py`。
- **档位**：观测 / 逐位（`.tres` 常量）。

## 65. 回放列表与播放时钟

- 〔观测〕主线程 `0x4c6b40` 建通道并返回控制器和接收端。`0x4c6cc0` 释放旧行并清空待处理队列，按目录逆序排入文件名。`0x4c6f40` 每帧取一份，扫描六类元数据，按对局名与重复文件名过滤。时间按钮的文字为空时才设图标。如有回合上限，再清图标写数字。完整字段、受控目录和 401 份回放见[回放列表与点击回读](06-verification.md#32-回放列表与点击回读)。
- 〔观测〕按钮 `0x4c69a0` 点击时新建读取器重读文件，发送空表也会启动。根节点 `0x3a6dd8` 逐项接收，每次调用 `0x514f20` 再切换按钮。队列取尽后按后端、对局面板、回放列表和音频的顺序处理，见 §62。复原端保留调试目录和路径报告。
- **结论**：原版播放时基 = `GraphwarTickHandler` 墙钟（`Instant::now()`）驱动的定步，`delta` **从不被读**；一 tick = **`16_666_666 ns`**（与我方 `TICK_PERIOD_NS` 一致）。
- **证据**：Linux `0x4c6b40`/`0x4c6cc0`/`0x4c6f40`/`0x4c69a0`、Win `0x180175db0`/`0x180175f30`/`0x180176190`、arm64 `0x4cadfc`/`0x4caeec`/`0x4cb138` 三平台核对；`0x4b5df0` 侧 `get_fractional_tick 0x519530` 喂点。
- **档位**：逐位 / 观测（主线程每帧 1 条列表加载器、无时钟、定步形状）。
- 〔观测〕后端同时持有播放器和内联客户端。时钟、队列与管理器来自该客户端。`0x3d7380` 在客户端 `0x518400` 前运行，正常帧读到当前 tick，跳转 `0x3d61a0` 停在目标 tick 之前。原先接受浮点 `dt` 的分析入口保留在 `re/scaffold/replay.rs`。复跑见[验证 §31](06-verification.md#31-回放播放与检查点)。播放器直接使用客户端。跳转时两个模块句柄保持到时基同步结束，见[跳转路径](06-verification.md#272-回放跳转时的时钟和状态)及[暂停和恢复](06-verification.md#273-回放时钟的暂停与恢复)。

## 66. 视图层迁移快照（T10，2026-11-26）

- **历史快照**。`git show 6660066:fixtures/view_layer_ledger.tsv` 记录 T10 的 52 份视图，24 份原先相同、3 份当批替换、25 份受阻。该表后续更新到 T33（`f77bd78`），不能据此推算现行脚本数量。控制器切换见 §58，当前路径见 §80。
- **结论**：还没换的 25 份按缺口分成 7 类（A–G），其中 **G 类是"Rust 侧未接"** —— 例如 `endgame_pop_up.gd` 只有 9 行空壳、那份 `.scn` 的根节点**根本没有脚本**，内容由 `src/graphwar_play_screen_control.rs` 的 `0x3d9000`/`0x3da130` 画。
- **证据**：`git hash-object` 对 `recovered-src/` 逐份相同；台账 tsv。
- **档位**：观测。

### 66.1 一句话现状

- 27 原版 + 25 自写；换与不换都有逐份理由，**没有"看着差不多就留着"** 的。

## 67. `tools/frame_capture.py --flow match`：对局屏怎么采

- **结论**：对局屏没有"直接打开就能比"的入口 ⇒ 采集脚本**自己起一个脚本化协议服务器**（`re/tools/match_serve.py`），两侧喂**同一份剧本**，否则两侧都会停在同一个错误画面而假装通过。
- **结论**：服务器说话的方式 = 一串按 tick 排好的线上事件（`match_serve.py` 里的剧本），采集侧要保证"同样的 tick 边界截同样的帧"。
- **证据**：`python3 re/tools/frame_capture.py --flow match …`；详见 `docs/06-verification.md`。
- **档位**：观测。
- **陷阱**：`--flow replay` **必须**带 `--seed-replays`（缺则假 0 px，脚本已加硬闸）。

## 68. 客户端侧接线：回放屏的右列宽 / 底栏高 / 函数框只读态 / 士兵外观与名字标签

- **结论**：四处都在 `client/src/screens/play_screen.gd` / `client/src/play/function_input.gd`：右列宽与底部行的两个实参、`LineEdit` 样式盒、回放屏的士兵（id → 颜色 → 摆位）与名字标签。
- **结论**：回放屏的士兵走与对局屏**同一套** id 空间与颜色规则（否则同一实体两种颜色）。
- **证据**：真帧；`play_screen.tscn` 的静态结构。
- **档位**：观测（版式）/ 未接（真贴图由 `GraphwarTextureLoader` 提供，本节的士兵仍是纯色方块，§84.1 亦然）。

## 69. 弹道不是绘图原语画的：`Line2D` 子节点 + 逐点 `add_point`

- **结论**：弹道 = **`Line2D` 子节点 + 逐点 `add_point`**：`Line2D::add_point` 全 `.text` **只有 1 处引用**（`0x498f6e`），在 `FunctionDrawer::update_function`（**`0x498c70`**，Location 唯一锚）里。
- **结论**：`GraphwarPlane::draw`（`0x4b5df0`）先调 `0x499050`（`update_transform`）。有客户端时再按可见轨迹调用 `0x498c70`（`update_function`）与 `0x4992b0`（`update_function_fade`），最后调 `0x4993c0`（`FunctionDrawer::draw`，Win `0x15c030` / arm64 `0x3911b4`）。`FunctionDrawer::draw` 为每条弹道在索引 `count - 1 - 5*i`（`i = 0..5`，`< 0` 停止）处绘制最多 **5 枚彗星头实心圆**，半径依次 `[0.13, 0.12, 0.11, 0.10, 0.09]`、`filled = true`、`width = -1.0`、`antialiased = false`，继承曲线淡出 RGBA〔逐位〕。
- **结论**：**揭示量 = `(fractional_tick − active_tick) × 30`**（`0x4b5df0` 内 `0x4b67a0`–`0x4b6815`，即每 tick 揭示 30 个点）；线宽 `Line2D::set_width(**0.125**)`（f32 槽 `0x1baff8`）、`set_joint_mode(**2** = ROUND)`、颜色 = 打包 u32 三通道 `/255`。
- **结论**：`EntityDrawer::draw`（`0x4b2890`）**不画弹道**：只画 `draw_arc` ×3 + 实心多边形 ×3（走 `0x4b9a70`），**零** `draw_line`/`add_point`。
- **证据**：`# 绘图原语字面量`：`draw_line 0x29ef7a` / `draw_rect 0x29ef83` / `draw_circle 0x29ef8c` / `draw_polygon 0x29ef97` / `draw_texture_rect 0x29efd8` / `draw_set_transform 0x29efe9` / `draw_arc 0x19f9d0`（单独一片）/ `Line2D: add_point 0x29f39f, set_width 0x29f346, set_default_color 0x29f3c5, set_joint_mode 0x29f3a8, get_point_count 0x29f3b6`。
- **档位**：逐位（`0x4993c0` 的彗星头参数及 §69.5 样本的普通和微分方程轨迹）/ 观测（各调用地址）。
- **否证**：本篇 §12 与 `docs/06-verification.md` 早期"弹道由 `draw_line` 画"作废（有界穷举，正对照用已知槽 `0x9bc020`）。

### 69.5 普通与微分方程轨迹的首末点和淡出

〔逐位〕[双端绘制探针](../tools/function_draw_reveal.py) 执行 Linux 2.0.60 与未剥离符号的 Linux 玩家库。两端分别解码事件并采样，保留实际时钟插值、`GraphwarPlane::draw`、函数表与线条表，替换外部时钟源和 Godot 调用。每种时钟各对照 497 帧，运行和冻结时的结果一致。两端每组的本帧目标长度、完整 f64 点列、追加的 4,207 个 f32 坐标对、颜色、2,088 次绘制彗星头圆的参数和 7 次 `queue_free` 的时刻均相同。未测 GPU 像素或引擎实际销毁时刻。

〔观测〕整数刻必须超过激活刻。激活刻末尾仍不建线，下一刻起点直接补至 `min(30, 总点数)`。普通和微分方程模式都以每刻 30 点揭示。下表的纳秒是进入该整数刻后的余量，末点前 1 ns 均少一个点。后两行取自冻结回放 `1782764906`，只送入第 141、147、175、178、265–266、269、301–302、304 行的原始事件载荷。两次发射都来自 Team2 的 5377。

| 输入 | 激活刻 | 点数 | 补入末点的刻与余量 | 最后非零 alpha | 零 alpha 仍有线 | 请求删除 |
|---|---:|---:|---|---:|---:|---:|
| 普通 `0` | 200 | 210 | 207 + 0 ns | 266 | 无 | 267 |
| 微分方程 `x` | 100 | 299 | 109 + 16,111,111 ns | 168 | 169 | 170 |
| 微分方程 `4x` | 30330 | 1918 | 30393 + 15,555,555 ns | 30452 | 30453 | 30454 |
| 微分方程 `4x*9` | 32068 | 1689 | 32124 + 5,000,000 ns | 32183 | 32184 | 32185 |

〔观测〕令 `n = 30q + r`，`d` 为激活后经过的整数刻数。淡出在 `d = q+1` 开始，`d = q+59` 时 alpha 为 `1/60`。在 `d = q+60`，`r = 0` 的线已退出活动集合，`r > 0` 的线仍以零 alpha 提交彗星头，下一刻删除。单点合成样本首次绘制就以 `59/60` 提交一个圆。活动筛选和淡出入口见[函数表验证](06-verification.md)及 §90。

〔观测〕请求删除与移出缓存的先后可以独立判别。原版 `0x498c37` 调用 `queue_free` 时，参数仍指向桶内的句柄。返回 `0x498c3d` 后，`0x498c5c → 0x486740` 才在 `0x48685e` 递减表长。旧玩家库（`e599bee9`，SHA-256 前缀 `a9032406c47df298`）两种时钟各 7 次均先出表。首例在 tick 170，`0x47e6ee` 递减表长，随后进入 `queue_free`（返回地址 `0x4721fb`）。相同的引擎调用和帧末空表无法区分两种顺序。探针以 `--previous` 验证旧序，`--player` 要求与原版同序。

〔观测〕合成的同编号换线中，若两次绘制间把已画 60 点的轨迹替换为已激活的 27 点轨迹，两个版本均继续读取旧线的下标 59、54、49、44、39。若单发 `FunctionInfo` 后先绘制一帧，此时还没有新点列和激活刻，旧线立即出表。再补齐事件后，首个活动刻新建线并从头写入 30 点。〔未知〕普通游戏是否会产生前一种无间隔换线。这里没有模拟任意碰撞中断。

〔观测〕[五个原版映像](../tools/function_remove_platforms.py)的 `remove_function` 分别在 Linux `0x498b70`、Android `0x390a2c`、Windows RVA `0x15b6f0`、Mac x86-64 `0x169030`、arm64 `0x15eb38`。非空错键和空表重删都执行最后的 `remove_entry`。命中时先用原位句柄请求删除，再计算第二次哈希。测试只替换引擎类型检查和 `queue_free`，保留原版查表和删除。〔推断〕五处都把删除结果留在局部栈上，调用者也不取返回值，复原方法采用 `()`。优化前的返回类型仍未知。

`PLAYER` 指保留符号的 Linux 玩家库。第一个命令改用 `--previous "$OLD_PLAYER"` 代替 `--player "$PLAYER"` 可复核修正前的顺序。

```bash
.reference/venv/bin/python -B re/tools/function_draw_reveal.py --check --player "$PLAYER"
.reference/venv/bin/python -B re/tools/function_remove_platforms.py --check
```

## 70. `EndingGame` 之后没有结算弹窗：联机模式下这条链当时不存在

- **结论**：**原版在 `EndingGame` 之后不再弹结算框**（真机那一侧是判据，不是"应该"）；我方联机局当时有 4 处阻断点 ⇒ "什么也不弹"。
- **结论**：判据 = `0x478136 call get_alive_teams` → 写 `[self+0x11f]`（见 `docs/14-turn.md`），胜负结论走内存字段与屏内标签，不是新弹窗。
- **证据**：真机真帧；`0x478136` 起逐行；`master 5b9795b` 的四处阻断点（历史行号已变，用符号查）。
- **档位**：观测（原版行为）/ 自定（我方补的路）。
- **后续**：§76 把 `EndGamePopUp` **接通**并做到面板区 0 px 差 —— 与本节不矛盾：接的是**联机收场**那条链，不是 `EndingGame` 之后的新弹窗。

### 70.1 四处阻断点

- 都在 `play_screen.gd` 的收场路径上（`_check_match_over` / `report_match_result` / 屏切换 / 弹窗实例化），逐行见 `docs/06` 的同轮记录。

### 70.4 这一屏的判据（照抄即可复现）

- 真机一侧：`get_alive_teams` → `[+0x11f]`；我方一侧：同名字段 + 屏内标签；两者对齐即可判"是否该弹窗"。

## 71. 客户端收到线上事件之后干什么：`GraphwarRemoteEventHandler` 是原版那一层

〔观测〕Linux 下行处理器 `GraphwarRemoteEventHandler::handle_server_remote_event` 的六个调用点分别来自回放注入、播放、客户端连接转发和连接循环。它按 `tag - 2` 分派，41 种专用处理和 33 种默认诊断覆盖全部 74 个入口。5 号 `NewConnection` 产生 7 号 `ConnectedToServer`，14 号 `EntityRemoved` 与 71 号 `ChatMessage` 直接进入共享队列。原版全槽客户端的收包、访问顺序和借用检查见[客户端下行取用顺序](06-verification.md#167-客户端下行取用顺序与入队前后)。分派边界参见[联机架构的双向分派表](09-network.md#33-两个远端处理器的方向与分派边界)。

〔观测〕Linux 的 FDE 范围按左闭右开计。下行为 `0x3e2830..0x3e5909`，上行为 `0x3dee00..0x3e2824`，`is_leader` 为 `0x3e5910..0x3e5a78`。旧记录在 `0x3e5a35` 的正常返回处截断了两个 panic 分支。Android 下行为 `0x3e6df0..0x3e995c`，Windows DLL 下行为 RVA `0x19b180..0x19def0`。四端入口与复跑命令见[验证 §110](06-verification.md#110-远端事件与房主判定)。

〔逐位〕完整 JSON 解码后，上行 49 个与下行 33 个默认分支在固定时刻输出的整行字节一致。专用处理的 Linux 场景见 [133 条下行记录](../fixtures/remote_dispatch_truth.jsonl)和[含房主判定的 177 条上行记录](../fixtures/client_remote_dispatch_truth.jsonl)。指定管理器返回值的探针与真实房主的区别见[上行复核](06-verification.md#171-房主处理上行请求的顺序与借用)。`net_events_class.rs` 和 `session.gd` 只属于旧客户端阶段。联机和回放均通过 Rust 事件入口。

## 72. 剩余 13 屏第一次有像素真值：四个小弹窗几乎逐像素相同

- **结论**：剩下 13 屏有了像素真值：**四个小弹窗本身几乎逐像素相同**，残差全在 **LAN 大厅 / GameSetup / 对局屏**三块底图。
- **结论**：采集过程中另外看到 **6 条客户端行为差异**（不是版式：进出屏顺序、按钮可点性、默认选中态一类），逐条记在 `docs/06`。
- **证据**：`re/tools/frame_capture.py` 逐屏差值表（口径 `tol>32`）；三件必须先就位（资产 / `--import` / `serve_match`）。
- **档位**：观测。

### 72.1 逐屏 → 落到哪个文件/函数

- 13 屏拆成三簇：弹窗簇（`client/src/screens/*_pop_up.gd`）、大厅簇（`lan_lobby.gd`）、对局屏簇（`play_screen.gd` + `entity_drawer` 一族）。

### 72.2 采集过程中发现的 6 条客户端行为差异

- 都是**真帧上看出来的**（例如"该淡入的没淡入"、"该禁用的可点"），不是推断；逐条在 `docs/06` 的同轮记录里带帧号。

## 73. 回放屏的准备圈（三段弧）怎么接；光标 3 px 的落点；`EntityDrawer::draw` 的坐标系

- **结论**：`EntityDrawer::draw` 的第一条图元是 `draw_set_transform`（槽 `0x9bc018`，调用点 **`0x4b2af8`**），其中 `divss [0x1b9fc8]`（= `0x42480000` = **50.0f32**）⇒ 之后所有 `draw_arc`/`draw_polygon` 的坐标都是**棋盘单位**；`GraphwarPlane::draw`（`0x4b5df0`，调用点 `0x4b607d`）与 `AxisDrawer::draw`（`0x4e05b0`）同一条。
- 〔观测〕采集的回放帧有三段 `draw_arc`，半径 `pos_radius × 1.5`、宽 `0.3`、半张角 `π/6`、起始角 `V/120`。该帧没有外凸箭头（径向直方图 r > 23.3 px 为 0）。半张角与箭头随状态而变，详见 §87。
- **结论**：光标 3 px 的落点由"当前揭示点数 × 点间距"决定，**它永远对不准是预期**（点序列是采样点，光标在采样点之间）。
- **证据**：上列 vaddr；真帧径向直方图。
- **档位**：观测（坐标系、弧/箭头有无）/ 推断（光标对不准的语义）。

### 73.4 回放屏后续核验

播放栏与 `TimerLabel` 见 §86，实体贴图、准备圈、死亡和回退见 §87。

## 74. 按真值修三屏：三个时序/取值错误、一处结构性列宽、GameSetup 玩家行重做

- **结论**：修的三处里有**三处是时序/取值错**（不是版式）：例如"该在哪一刻取实体表"、"队色从哪取"、"名字标签在什么时机建"；**一处结构性列宽**（表头比例 1:0.1:1，§7）；GameSetup 的玩家行按 `.tscn` 结构 + 真帧尺寸重做（5 槽 + 4 按钮）。
- **证据**：真帧 + `recovered-src/` 的 `.tscn`；`frame_capture.py` 差值。
- **档位**：观测。
- **后续进展**：`lan_lobby.gd::GLOBAL_ROOMS` 删除前的四条静态占位已随 **Wave 3 Batch 3C** 整份删除，现由 Rust `GraphwarLobbyControl`、`GraphwarLanVBox` 和 `GraphwarBackend`（UDP `42968` LAN 发现 + TCP Broker `Setup` 门控）接管（Xvfb `lan_lobby_local` `0 px`，见 §15.10）；`_entry_card()` 的 faces/hats 1176 px 历史记录留存备查。

## 75. 对局屏 S7/S8 的消费端接线 + 回放光标的节奏

- **结论**：六个消费端都在 `client/src/screens/play_screen.gd` 一个文件：id 空间、靶子、名字、队色、`Fire!` 字号、右下偏移量；回放光标节奏在 `client/src/play/function_input.gd`。
- **结论**：两个真 bug —— ① id 空间用错（把阵营/实体 id 混用）② 队色取错源（应从颜色管理器取，不是常量表）。
- **证据**：真帧；§44 的名字链；`docs/06-verification.md`。
- **档位**：观测。

## 76. `EndGamePopUp` 接通：联机收场从"什么都不弹"到面板区 0 px 差

- **现行结算入口**。〔观测〕`GraphwarPlayScreenControl::update_end_game_pop_up` 直接按当前客户端的玩家、队伍和位置顺序填槽。子节点的查找范围、装扮原名与双端房间对照见[结算页实测](06-verification.md#188-结算时的客户端与头像槽)。
- **当时的截图结果**。联机收场显示 `EndGamePopUp`，当时样本的**面板区 0 px 差**（Wave 3 Batch 3B 已切至活体 Rust `GodotEndGamePopUpHost` + `GraphwarRootNode`，删除旧 `client/src/screens/endgame_pop_up.gd` 237 行与 `src/_scaffold/endgame_class.rs` 260 行，`EndGameTieAdapter` 按 `0x3d90aa`/`0x3d9130` 限定在 `VictoryPlayerContainer1` 下查找 `SkinIcon`；Xvfb 1920×1160 实测 `EndGamePopUp` 950×690 面板区 **`0 px (max|Δ|=0)`** 逐位一致）；根因更正：线上事件的**名字不是 `EndingGame`**（是这个弹窗自己的事件名）。
- **当时的实现**从队伍存活态推导胜方字节并更新文字。现行管理器和显示端共享 `Option<GraphwarGameResult>`，见 §84.3。
- **结论**：唯一的"版式以外"的坑是 **`z_index = 5`**（不加就被底图盖住）。
- **证据**：`app/app.gd::online_result()`（新增路径）+ `screens/endgame_pop_up.gd` 的展示位；`SelfVictoryLabel`/`TeamVictoryLabel` 的字面量在 `src/graphwar_play_screen_control.rs::VICTORY_TEXTS`。
- **档位**：观测（0 px、字面量）/ 自定（关连接的两道闸是我方补的）。

### 76.0 一页结论

- 见上三条；面板区 0 px、文案来自内核、`z_index=5`。

### 76.1 根因更正：线上事件的名字不是 `EndingGame`

- 旧记把它挂在 `EndingGame` 上 ⇒ 我方一直"什么都不弹"；正确的事件名来自那 6 条文案的触发链。

### 76.2 数据从哪来（三条，逐条标档）

- 是否分胜负 = **观测**（实体表 + 内核 `winner_byte`）；文案 = **逐位**（`0x1bf91e` 的 6 条）；头像/皮肤下标 = **观测**（`skin_<下标>`，脸/帽子按 `-1` 隐藏）。

### 76.3 `z_index = 5`：唯一的"版式以外"的坑

- 弹窗根节点 `z_index = 5`；不加则被 `GraphwarPlane` 盖住（真帧现象）。

### 76.5 客户端侧的遗留

- 播完态收尾动作、`GwEndGame` 的队名来源、连开两局时弹窗复用（`endgame_pop_up.gd` 的 `_ready` 重建策略）。

## 77. 对局屏底图收口：一条"底栏高度"根因修掉键盘/棋盘/四个角

- **结论**：对局屏底图的残差 **`match_ready` 6.19 % → 0.122 %**，归零的像素全部由**一条**"底栏高度"根因驱动（键盘/棋盘/四个角都是它的下游）；另外两条独立规则见下。
- **结论**：③ 的规则是**原版脚本写着的**（不是我方挑的）；⑥ 的"前导空格"也有出处 —— 内核自己的格式函数。
- **证据**：`frame_capture.py` 逐像素；`recovered-src/` 的脚本原文；内核格式函数。
- **档位**：观测（差值、出处）。
- **否证（客户端侧两条）**：① 把底栏高度当"版式参数"手调（应从原版脚本的算式取）② 把前导空格当排版噪声。

## 78. 主场景根换成原版 `GraphwarRootNode` 类 + 平台桥 5 份原版 `.gd`

- **结论**：`/root/GraphwarRootNode` 这条路成立（主场景根 = 原版类）；5 份平台桥 `.gd` 的 `_ready` 第一行就是**绝对路径** `/root/GraphwarRootNode/...`，所以必须先动根节点。
- 〔观测〕`GraphwarRootNode.log(message: String)` 的类注册块在 `0x3b7328`。2.0.60 两个入口都从线程本地槽取日志器，写入时间戳和原文。根节点自己的权限与媒体日志仍通过实例字段写入。
- **结论**：`GwViews.attach()` 在"已经进树的父节点"下要四步化（否则 Godot 静默不挂）；`replay_lobby` 改由原版 `GameNameContainer.gd` 接管关卡名（删掉我方 29 行）。
- **证据**：`0x3b7328` / `0x1bdb95` / `0x19e490`；`client/tools/*_check.gd`。
- 〔观测〕原版默认提供无鉴权的 `/log`。服务、调用链和未知的源码细节见[调试日志](06-verification.md#95-调试日志和线程本地槽)。

### 78.1 为什么先动根节点：5 份 `.gd` 的 `_ready` 第一行就是绝对路径

- 路径写死 `/root/GraphwarRootNode/...` ⇒ 根节点类型不对，这 5 份一行都跑不起来。

### 78.2 `GraphwarRootNode.log(String)`：方法名有指令级证据，方法体只有推断

- 见上；`0x3b7328` 是类注册块，`log` 与类名同块 ⇒ 方法名+参数个数**观测**。

### 78.4 `replay_lobby`：原版 `GameNameContainer.gd` 接管关卡名

- **结论**：原版 `GameNameContainer.gd` 接管关卡名显示，删掉我方 29 行 ⇒ **否证 §63.5** 的"本客户端没有 `GameNameContainer.gd`"（当时确实没有，后来从 `recovered-src/` 拿到了）。


## 79. 对局屏的流程状态机搬进 Rust：8 个 `GameState` 第一次有了宿主

- **历史实现**（当前阶段类型见 §84.3）。当时 `turnstate.rs` 的 8 个 `GameState` 有了宿主（`src/graphwar_play_screen_control.rs`）：状态字节 `[+0x120]`，变体名表 `.data.rel.ro 0x9586d0`–`0x958740`；`GwShotFlow::judge()`（新增方法）走 `graphwar_shot_calculator::settle::resolve_points_owned`，射手按 id 排除 = `0x3c4452` / `0x3c3e81`（**逐位**）。
- **结论**：**胜负入参** = 从实体表数"两队各有没有活实体"（`get_alive_teams` 形状，`0x473520`）；留在 GDScript 的只有"胜负文案、结算框怎么弹"。
- **结论**：播放屏怎么接 = 8 处事件 + 3 处询问（都是"问状态"而不是"自己判"）。
- **证据**：`0x120` 状态字节 + 名表；`0x3c4452`/`0x3c3e81`（排除逻辑）。
- **档位**：逐位（判据）/ 观测（状态表）。

## 80. 原版 `.tscn` 回来了：节点树从"代码手抄"改成"原版场景"

- **结论**：装上原版 `.tscn` 要两步：① 铺 `res://` **扁平别名层**（原版 `.tscn` 里的 `res://<Name>.gd`/`.tres` 路径必须能解析）② 原版 `.tscn` 的**根节点没有 `script`** ⇒ 脚本必须在**进树之前**挂。
- **当前检出与构建**。〔观测〕Git 中 `client/` 根目录的 45 份 `.gd` 为符号链接，44 份指向 `src/views/`，`Ad_holder.gd` 指向 `tools/recovered_ad_holder_stub.gd`。Windows 可能将链接检出为路径文本。[一键构建](18-build.md)在临时工程内按这两种来源复制脚本，原工作树保持不变。
- **结论**：剩下 13 屏当时一份都装不上，原因**不是资产缺失**，是**我们自己的断言把方向挡住了**（§82 解掉）。
- **复核**。`git ls-files -s -- client` 中模式 `120000` 表示符号链接。用 `git show HEAD:client/AdContainer.gd` 可读到目标 `src/views/AdContainer.gd`。临时工程的复制规则见 `re/tools/build_client.py`。
- **历史方案**。PR #1 的 37 份继承脚本用一行 `extends` 转向视图文件。这个数量和写法只描述当时的方案。
- **内容核对**。〔逐位〕`b7c001a` 的 `client/src/views/` 下 44 份脚本和 `client/scenes/screens/` 下 20 份场景均与 `recovered-src/` 对应文件逐字节一致。比较时将 `game_setup.tscn` 对应到 `GameSetup.tscn`，其余按同名文件比较。该结论只涉及文本内容。

### 80.1 为什么装原版 `.tscn` 需要先补一层 `res://` 扁平别名

- 原版 `.tscn` 里的 `script = ExtResource(...)` / `res://<Name>.gd` 是**扁平**路径（原工程把这些 `.gd` 放在工程根），而我们的视图脚本按 `src/views/` 分目录 ⇒ 必须有一层 `res://<Name>.gd` → `src/views/<Name>.gd` 的映射（检出和构建分别按上文处理）。

## 81. 两个新脚手架类：`GwNetConsts` 与 `GwFunctionEdit`

- **结论**：两个类不是加功能，是**去掉两个真相源**：`GwNetConsts`（`re/scaffold/net_constants_class.rs`，父类 `RefCounted`）= 网络真值取值口；`GwFunctionEdit`（`re/scaffold/function_input_rules_class.rs`，父类 `RefCounted`）= 函数输入/键盘规则出口。
- **结论**：常量与真值一一对应（逐位）：`connect_timeout_secs() = 30.0`（`graphwar_client_connection_handler::CONNECT_TIMEOUT_SECS`，arm64 `0x48dccc mov …`）、`entry_ttl_ms() = 10000`（`graphwar_lan_broadcaster_v6::ENTRY_TTL_SECS` × 1000，arm64 `0x3de6e4 cmp x0,#0xa` + `b.lo`）、`broadcast_period_secs() = 1.0`（arm64 `0x3de7c8`–`0x3de7d4`）。
- **证据**：`src/…:261` / `:154` / `:158` 三处原版常量；arm64 立即数。
- **档位**：逐位（三常量）/ 观测（类的接线形状）。

### 81.1 为什么要加（不是加功能，是去掉两个真相源）

- 之前同一组真值在 `.gd` 与 `src/` 各有一份，改一处另一处漂 ⇒ 现在 `.gd` 只问类。

### 81.3 `GwFunctionEdit`（`src/_scaffold/function_input_rules_class.rs`，父类 `RefCounted`）

- 函数输入的键盘规则（允许字符、光标行为、只读态）从 `.gd` 挪进内核侧，`.gd` 只调方法。

### 81.6 别再造第三份

- 任何"网络常量 / 函数输入规则"必须走这两个类；`.gd` 里出现第二份即视为回归（§82 的断言会红）。

## 82. 13 屏的总闸是我们自己的断言

- **结论**：13 屏装不上的总闸 = **我方断言**认死了"按钮必须是我们自己的 `GwButton`"；改成认**原生 `GraphwarButton`** 之后，原版 `.tscn` 一次装上 **6 份**。
- **迁移记录**。旧版 `GwViews.owns()` 按别名路径识别已经挂载原版脚本的子树。该 GDScript 控制层已移除，当前路径映射见 §80。
- **结论**：原生 `GraphwarButton` 自带 `#[func] fn pressed()`（原版 `0x4ef560`），它在 GDScript 里**遮蔽**同名成员 —— 这是最容易静默出错的一条。
- **证据**：`client/tools/*_check.gd`；`0x4ef560`；`client/src/ui/gw_views.gd` 的 `owns()`。
- **档位**：观测（断言改了之后就装上）/ 自定（断言本身是我方标准，不是原版证据）。

### 82.3 装上原版 `.tscn` 之后，原版脚本自己接管子树 —— `GwViews.owns()` 必须认别名

- 旧版 `owns()` 通过 `res://` 路径辨认已由原版视图脚本接管的子树，避免再次添加节点。

### 82.5 迁移期间的 54 个别名文件

- 这一批次的 54 个别名包含多种资源。`fixtures/view_layer_ledger.tsv` 另按视图脚本分类。两者的单位都与当前 Git 的脚本链接数不同。

## 83. 播放屏的节点树回到原版

- **结论**：播放屏装上原版 `.tscn` 之后，"界面"里**只剩消费者逻辑**是我方代码（把内核数据/节点表接到已装好的节点上）；代码手搭的部分全部消失。
- **结论**：三个"改了但没生效 / 会静默出错"的坑（全部踩过）：① 挂脚本必须在**进树之前** ② 新增 `.gd` 后不 `--import` 会静默不加载 ③ `cargo build` 后没覆盖 `client/libgw2_rebuild.so` ⇒ 客户端跑**旧内核**（`dump` 里会少方法）。
- **证据**：`bash client/run.sh dump`（节点树）+ `--import` 后的加载日志。
- **档位**：观测。

## 84. 最后 7 屏的节点树回到原版

- **结论**：`client/scenes/screens/` 在这一批次为 **16 份逐字节全等、0 份存根**（16 屏全部换成原版 `.tscn`）。
- **迁移记录**。本批次新增 9 个 `.gd` 和 1 个 `.tres` 路径。当前 45 个脚本链接与 Windows 构建处理见 §80。
- **结论**：三个新坑：① `ShopButtonsSize` 的 **deferred 负数**（延迟设置里的负值被引擎当合法尺寸，静默错位）② **GDScript 类型推断**（`:=` 推出的类型与赋值对象不符，运行期才炸）③ `PlayerShowcase` 替身（真类没接时不要用假节点冒充）。
- **证据**。当时使用 `cmp` 比较 `client/scenes/screens/` 与 `recovered-src/` 中对应的场景。继承脚本来自 PR #1。
- **档位**：观测。
- **还缺的（不是"屏"是消费者）**：`FN_SHOW_VICTORY 0x3da130` 的节点层接法、`player_screen_control::load_items 0x4f57d0` 才能装 `shop_button_entry.tscn`、`endgame_pop_up.gd::build()` 按 `0x3da130` 的节点表取句柄。

### 84.1 现在 `client/scenes/screens/` 是什么

- **结论**：**16 份原版 `.tscn` 逐字节全等、0 份存根**；`client/src/screens/*.gd` 只剩**消费者逻辑**（把内核数据/节点表接到已装好的节点上）。**档位**：观测（`cmp` 逐字节）。


### 84.2 三个新坑（与前两批的四个坑不重叠，但都会静默）

- 见上条三条；三条都会**静默**或只在运行期炸。

### 84.3 `FN_SHOW_VICTORY 0x3da130` 怎么接的（下次接别的控制器照这个形状）

〔观测〕控制器按节点名表取句柄。Linux `0x3da2e9` 根据结果跳转，未决时归还借用并直接返回。已有结果时先写胜方、再写个人提示。当前 `GraphwarGameState`（八阶段）、`GraphwarGameResult`（三种已决结果）归 `graphwar_game_state_manager.rs`。`selftest.gd` 检查未决时保留已有横幅和图标。执行范围、夹具与复跑见[对局状态与胜负类型](06-verification.md#118-对局状态与胜负类型)。

## 85. `client/tools/*_check.gd` 的取证纪律：什么是契约断言、什么是真值

- **结论**：三种断言必须分清：**契约断言**（`ClassDB.class_exists`、方法表、信号连上、`@export` 往返）只证明接线、**不证明语义**；**回归断言**（计数、冻结字面量）有回归价值但**不是复原证据**；**真值断言**（期望值有外部出处：vaddr / 冻结语料 / 真帧 / `fixtures/` 实测表）才有证据档。
- **结论**：断言中的期望值不能由被测实现的同一套算术算出 —— 反面案例：`expect_sprite()` 曾把 `src/entity_drawer.rs::sprite_transform` 的算式逐字重写，导致 `scale.x` 漏 `k` 的缺陷长期通过检查（见 `docs/06-verification.md`）。最低门槛：把实现改错时，断言必须失败。
- **证据**：`fixtures/headless_assertion_audit.tsv`（每行 = 一条断言的 `script/line/tier/sub/kept/reason/condition/message`）；`python3 re/tools/headless_audit.py`（出表）/ `--list M`（只看镜像档）/ `--self-test`（含类注册与画面翻转对照）/ `--check`（只读逐行核对，检查未分类项和未经审定的镜像断言）。
- **范围**。静态工具仅分析 `SCRIPTS` 列出的 14 份脚本，按 `ok(...)` 调用点计数。画面翻转的固定缩放属于回归断言。三个保留项分别检查标签布局写入和两次批边界差分。全套运行另含其他 `*_check.gd`、`*_probe.gd` 和 `selftest.gd`，不从静态表推算运行时通过数。
- **复核〔观测〕** 本次重算 1,491 处，其中 M 3、C 1,385、G 103。G 只提示外部出处，需另查对应原版行为。G1 只在断言消息或相邻注释中找 Linux 2.0.60 的 `.rodata`、`.text`、`.data.rel.ro`、`.got` 地址候选，见 `readelf -WS .reference/game/libgraphwarrust.so`。玩家编号 `0x80000000`、`0xffffffff` 和颜色 `0x00687d` 均不作地址。桌面模拟树先核对广告脚本的信号、尺寸与切屏方法，再显式卸载脚本重现缺成员的反例，见 `recovered_view_check.gd`。
- **档位**：观测（审计表）/ 自定（三档判据是我方标准）。

## 屏幕上精灵四边形的边长（px）—— 只看两个可观测的量

- **结论**：屏幕上精灵四边形 = `texture.get_width() × |scale.x|` 与 `texture.get_height() × |scale.y|`（`sprite_quad_px`），**只依赖两个可观测的量**。
- **三条真值（都不是从实现抄的）**：① 闭式 `128·k/60`（`k = size.x/50`）+ 真帧承载矩形 `R_w = 1279.0`（`fixtures/board_geometry_equiv.tsv` 行 `measured_live_1920x1160`）⇒ **54.57 px**，与真机读数 **54.6 px** 差 0.03 px（两条独立来源互证）② **各向同性**：宽 == 高（与算式无关）③ **贴图宽度无关**：512×512 与 128×128 两层在屏幕上一样大（`tex×|scale|` 里 `tex_w` 约掉）。
- **证据**：`fixtures/board_geometry_equiv.tsv`；`docs/06-verification.md` 中的真机读数。
- **档位**：观测（两条独立来源互证）。
- **反面对照**：把 `scale.x` 改回历史 bug（`(s*k/60)*unit` → `s/60`），这三条里 **3 条变红**；而改造前的那条镜像断言仍然绿。

## 86. 播放屏的回放版式只有 5 个 `visible`

- **结论**：原版切回放版式 = **5 个节点、5 条 `CanvasItem::set_visible`**：`LeftButtonGrid` **false**（`0x3d9be2 xor esi,esi`）/ `RightButtonGrid` **false**（`0x3d9c64`）/ **`FireContainer`（`Fire!` 那颗键的容器）** **false**（`0x3d9ce6`）/ `LeftReplaysButtonsGrid` **true**（`0x3d9d65 mov esi,1`）/ `RightReplaysButtonsGrid` **true**（`0x3d9de3`）；`0x3d9b50`（进回放视图）/ `0x3d9e40`（回对局视图）是一对孪生函数。
- **结论**：名字表在 `.rodata 0x1bf8c7`，每次取名的**长度立即数** `0xe/0xf/0xd/0x16/0x17` = 14/15/13/22/23（`LeftButtonGrid`/`RightButtonGrid`/`FireContainer`/`LeftReplaysButtonsGrid`/`RightReplaysButtonsGrid`）；调用点 `call *[0x9ba978]` → 槽 → `0x8ab200`，里面捆 class 串 `0x29ef2d` **`CanvasItem`**（长 `0xa`）+ method 串 `0x29ef4c` **`set_visible`**（长 `0xb`）+ 方法 hash `0x9a2976c2` ⇒ **`0x9ba978` 的语义至此闭环**（§15.5 / §20 / §26.2 的同一结论）。
- **结论**：**不要在 `RightControls` 那根 VBox 上加"留行高"补丁** —— 它会**整列三键压下 48 px**；只动那 5 个 `visible` 就够。
- **证据**：上列 vaddr + `0x1bf8c7` 的名字表；量版式必须用 **`GW2_REPLAY_LAYOUT_DUMP=1` + 真窗口**（headless 量不到）。
- **档位**：逐位（5 条 `set_visible` 与名字表）/ 观测（48 px 的真帧量测）。
- **教训**：`_scaffold` 式补丁在装上真 `.tscn` 之后都要重审一遍（补丁往往是在替一个本该由原版脚本做的决定）。

### 86.3 当前宿主与历史截图

〔观测〕[对局控制器](../../src/graphwar_play_screen_control.rs)的 [`GraphwarPlayScreenControl`](06-verification.md#186-对局控制器归属与暂停图标引用) 直接处理回放版式、计时、函数列表与暂停图标。旧 `play_screen.gd` 已移除。[回放检查](../tools/replay_scene.py)核对按钮本身和祖先的显隐，运行时属性可在无窗口环境读取。五个控件分别从根窗口按名字和 `Control` 类型查找，若切换途中场景树重新排序，后续写入会跟着变化。见[回放版式实测](06-verification.md#187-回放版式逐次查找控件)。

〔观测〕Wave 3 Batch 3B 当时以 Xvfb 1920×1160 和 `--flow replay --seed-replays` 测得 `replay_play` 与 `replay_end` 各差 856 px，顶、底、回放栏差 0 px。该数字只描述当时的截图。重新量像素需用窗口和相同回放。

## 87. 准备圈、阵亡显示和场景清理

### 87.1 准备圈何时开始合拢

〔观测〕Linux `EntityDrawer::draw`（`0x4b2890..0x4b3feb`）在 `0x4b2d1a` 访问游戏状态管理器。它逐个读取位置表里的 ID，先查生命和行动权，再更新计时表。更新后才排除已死的 ID，查询所属玩家和颜色后才排除未轮到的 ID。调用顺序见[准备圈的逐项对照](06-verification.md#182-准备圈的判断顺序与绘制期间的借用)。等待发射名单 `pending_fire` 中的 ID 会被移出计时表（`0x4b321d → 0x486150`）。其余 ID 只在缺项时记下当前绘制刻 `V`（`0x4b32dd → 0x441c90`）。所以每个士兵独立计时。主场景由绘制器从当前客户端取数据，不再由根节点在轮到行动时写起点。

〔逐位〕无起点时半张角 `H = π/6`。有起点 `V₀` 时按 `min(π/6 + (V − V₀)/60, 1.0733774899765125)` 计算。每个中心角隔 120°，三段弧在 `V − V₀ = 10π` 时相接。`0x4b366c/0x4b36fd/0x4b378a` 的弧半径先将位置半径转成 `f32` 再乘 1.5。本地真人额外调用 `0x4b30b7/0x4b30e8/0x4b3119 → 0x4b9a70`，这里半径用 `f64` 乘 1.5。记录的三角形每个顶点使用同一颜色。

〔观测〕两种回合模式的合成事件均经客户端解帧与派发进入原版管理器。在等待阶段，`FunctionFire` 令相应 ID 退出等待名单，再发同一事件不会重置计时。进入 `SynchronizingResults` 后名单刷新，样本中单独的 `FunctionPoints` 没让该 ID 出列。回放快进跳过中间帧时，计时起点仍取第一次观察到出列的绘制刻。不能从圈的宽度精确倒推出提交报文的时间。两名士兵都已交过函数，进入同步时仍可能有零、一或两名回到等待名单。见[八条消息的 128 种分批](06-verification.md#617-分批接收轨迹时的待机环)及[同一录制的暂停和追帧](06-verification.md#618-同一组提交在暂停和追帧时的显示)。

### 87.2 为什么命中当帧贴图消失，名字却还在

〔观测〕客户端与对局面板均存在才进入[布局与重绘](06-verification.md#183-实体刷新入口与名字尺寸读取)。`process` 在 `0x4b5036` 查询生命，`0x4b503b` 检查脏标志。存活实体在脏帧由 `0x4b9530` 依次写缩放、位置、显示和水平翻转。死亡时 `0x4b5215/0x4b526c/0x4b52c3` 对实际存在的各层写 `visible=false`。已有节点仍在缓存里，之后恢复生命可再次显示。位置消失时才由 `0x4b548c..0x4b54b6` 对四张表做保留检查，释放失去位置的节点。

〔观测〕`0x4b4e1f` 每帧读取一次面板的名字开关，存活时在 `0x4b5188` 检查该值。〔逐位〕死亡时 `0x4b5306` 单独查询死亡刻，用当前整数刻饱和减去死亡刻。差值 `d < 60` 时，即使名字开关关闭，也以 `1 + d/(−60)` 调 `update_name_label`。`0x4b99fe/0x4b9a23/0x4b9a41` 顺序写调色、位置和显示。满 60 刻或缺失死亡刻时隐藏已有的可见标签。靶子没有这段名字动画。

〔观测〕标签查找入口 `0x4ba4a0` 在脏帧释放旧标签，查不到士兵归属或名字就不再创建，空字符串仍算查到。`0x4baa29` 使用 `res://name_label.tscn`。压入所属玩家颜色后才读取控件宽度，按截断为整数的 `width / 50` 字号、2 像素黑描边和两侧各一个空格的名字写入，三次 `pop` 后挂载。`client/name_label.tscn` 与回收文本逐字节一致。

### 87.3 清场会留下哪些状态

〔观测〕`GraphwarPlane::update_entities` 将实体绘制器 `+0x108` 置 1，`process` 在 `0x4b5409` 清零。`clear_state` 同样置脏，保留实体节点缓存。效果绘制器更换活动粒子组的哈希表并保留待处理项。函数绘制器按桶顺序对各条线调用 `queue_free` 再清表，保留表容量。局部更新向量重置为一个 `(0, 0, 1000, 600)`。对照命令见 [验证 §43](06-verification.md)。

〔观测〕实体绘制器已直接订阅后端六个事件，使用根节点的共享贴图加载器。详见 [§109](#109-实体贴图和位置的生命周期)。〔未知〕没有逐帧核对全屏像素和引擎分配的节点自动名。

## 88. 士兵音效和曲线嗡鸣何时播放

〔观测〕原版后端分别订阅 `effect_info_event`、`soldier_info_event`、`entity_removed_event` 和 `game_state_info_event`。复原端通过这四条弱引用接收事件。换客户端时转发器重装，控制器保留。进入 `Setup` 清一次性队列。退出回放返回列表时，尚存的播放器可能继续挂在根节点，见[再次打开回放](06-verification.md#2033-退出后保留到何时)。静音按钮与暂停状态分别写两个标志。

〔观测〕一次调用 `GraphwarAudioControl::process` 最多启动一个一次性音效。队头尚未到期时，会继续找后面的可播条目。播放以后立即保留尚未到期或正在播放的条目。同轮到期又没有播放的条目直接移除。例子见 [资源 §3.1](17-resources.md)。诊断接口 `audio_played_log` 记录实际 `play` 调用的槽位、原到期刻、实播刻和增益。已挂接的节点数不代表播放次数。

〔观测〕嗡鸣走独立的函数表。令 `d = 当前整数刻 − active_tick`、`n = 轨迹点数`，两条路径都要求 `d > 0`。音频要 `30d < n`，绘制要 `30d < n + 1800`。例如 214 点、`active_tick = 100` 的样本，第 101 到 107 刻播放，第 108 刻释放音源，第 167 刻仍有线条，第 168 刻连线条也退出。暂停时仍同步活跃集合，跳过 PCM 推送。两个函数都在飞时各有自己的通道。

〔逐位〕原版调用和 PCM 浮点位串见 [验证 §44](06-verification.md)。主场景检查 `audio_replay_check.gd` 通过合成回放装入真实客户端，检查函数数目、播放器启动和移除、回退、重复订阅。〔未知〕没有同一设备的输出录音，无法断言玩家听见的响声已发生削波，设备缓冲的尾音也未测量。

## 89. 桌面渲染器与函数曲线的边缘覆盖

〔观测〕原版 `project.binary` 的 `rendering/anti_aliasing/quality/msaa_2d` 为 2。`renderer/rendering_method.mobile` 为 `gl_compatibility`，没有为桌面设置该覆盖项。原版与复原端的两份 Linux 日志都记录了 Vulkan 1.4.357、Forward+ 和 RTX 4060 Laptop GPU。复原端先前对桌面也强制使用兼容渲染器，4.7.2 的 GLES3 运行日志明确告警不支持 2D MSAA。移除桌面覆盖后，保留了原有的线宽、函数采样间距、纹理过滤和 MSAA 值。另按 `recovered-src/project.godot` 恢复 `Mobile` 特性与 ETC2/ASTC 导入标记。

〔逐位〕冻结回放 `1793897298` 的第一条曲线为 `x+2sin(20x)`，第二条为 `x+2sin(10x)`。在同一块显卡和 1920×1160 窗口上对齐实际的小数 tick 后，两次独立采集各四帧的指定区域 RGB 逐像素一致。第一次的四行原版记录见 [curve_raster_truth.tsv](../fixtures/curve_raster_truth.tsv)。点数来自原版 `FunctionDrawer::update_function`，与各次暂停时刻对应。区域按左闭右开解释。

| tick | 画到的点数 | 横向范围 | 纵向范围 | 原版与修复后的过渡像素 | 旧 OpenGL |
|---:|---:|---|---|---:|---:|
| 798 | 5,507 | [811,869) | [675,775) | 639 | 0 |
| 1117 | 15,088 | [871,1160) | [410,846) | 2,008 | 0 |
| 1879 | 9,890 | [871,1160) | [410,846) | 2,306 | 0 |
| 2080 | 15,929 | [871,1160) | [410,846) | 4,412 | 0 |

〔观测〕选区内只有灰度网格和同色曲线。该玩家曲线的满覆盖色为 `(125,104,0)`。令 `C = max(R,G,B) − min(R,G,B)`，则背景为 0，曲线过渡处可见 31/32、62/63、93/94 和完全覆盖的 125。表中只计 `0 < C < 125`。验收还比较整个区域的 RGB 字节，包含背景。复跑见[实帧验证](06-verification.md#45-函数曲线的实际渲染结果)。

〔观测〕同一轮全屏仍有不同像素，分布在播放键、士兵和名称附近、输入光标。原版截图经鼠标操作，复原端按刻定位。〔未知〕这些差异的归因及其他显卡的逐像素一致性。Linux 屏蔽 Vulkan 驱动时实测会自动回退 OpenGL，此时仍没有 2D MSAA。无窗口测试与显式 `gl_compatibility` 截图均不能验证桌面抗锯齿。

## 90. 同一士兵连续发射时的曲线生命周期

〔观测〕Linux `GraphwarPlane::draw` 在 `0x4b61e5..0x4b62e2` 依次向当前客户端查询函数、士兵、颜色和时钟模块。四个单态化入口为 `0x46bb90`、`0x46a770`、`0x46b5d0`、`0x46aa50`。`0x4b6317` 读整数刻，`0x4b631a` 调 `0x519530` 读小数刻。整数刻决定是否还在场，小数刻决定本帧应显示几个点。淡出期仍然在场，详见 §88。

〔观测〕`0x4b6339` 取得活跃 ID。`0x4b6354..0x4b63a2` 从棋盘 `+0x80` 的绘制器收集已有线条的键。`0x3bf010` 从 48 字节桶按遍历顺序取出 `u32` 键。Mac 双架构均保留 `Keys<u32, FunctionData>` 类型，见[编号和删除顺序的验证](06-verification.md#213-已有曲线的编号和删除顺序)。逐个比对后，`0x4b6418` 调 `0x498b70` 释放退出集合的线。这样即使管理器刚刚删掉某条记录，棋盘仍能找到对应的旧线。断开时 `0x4b6b26` 调 `0x4971e0` 清表并保留容量。Windows 2.0.60 COFF 符号与 macOS 闭包路径确认这两个方法名分别为 `FunctionDrawer::get_all_functions` 与 `FunctionDrawer::clear_functions`〔观测〕。

〔观测〕更新每条曲线时，`0x4b6590` 取锁，`0x4b66e9..0x4b66f9` 读取原始点列的指针和长度。`0x4b6842..0x4b69d1` 经士兵查所属玩家，再查玩家颜色。缺少任一记录时取红色（`0x0000ff`，低字节是红）。`0x4b69ec` 传入完整的 f64 切片与独立的显示长度，`0x498fab` 只追加新增点。随后 `0x4b69fe` 经槽 `0x9bbd08` 调 `0x455a40` 算透明度，`0x4b6a0e` 调 `0x4992b0` 写回。

〔逐位〕[原版引擎调用记录](../fixtures/function_drawer_truth.jsonl) 包含零点建线、相等和缩短的显示长度、镜像、淡出、删除后重建。已有 32 点时传入长度 0，已写入数保持 32。`0x4b6bd8` 调 `0x4993c0`，按序读下标 31、26、21、16、11，五个圆使用当前线色和透明度。第一次删除后再次删除没有新的 `queue_free`。这也是前后两发必须分开维护游标的原因。Linux 此处展开了五次取点和画圆，按相邻入口计 896 字节，Android 保留循环，560 字节。函数长度之比 1.60 本身不能排除这组配对。

〔观测〕复原端的两个分析接口 `live_replay_seek` 和 `live_replay_step_ticks` 可在一次场景同步内跨过整段空窗。向前跨多刻时，用更新后的函数表查询跳转前的活跃集合，先清掉跨不过这段间隔的旧线，再执行目的帧的正常更新。同一发内跳转沿用原节点。§89 的两组取样均可直接从第一发跳到第二发，复查见[曲线验证](06-verification.md#46-曲线的五个入口和跨发跳转)。这种跳转是分析工具的便利功能，原版回放按钮和联机帧没有此步骤。

〔观测〕复原端实机和测试都用棋盘内部的同一张表。节点关系与断线分支见 §92。〔未知〕原版字段的精确拼写与集合操作的源码边界。

## 91. Battle 与 Global 的目录发现

〔观测〕原版和复原端在主菜单都不连目录。按 Battle 后，大厅同时启动 LAN 广播处理器和 Global 的连接线程。Show Global 切换显示的表。等待目录响应时多次切换也共用一个处理器。`Setup` 的房间按地址更新，开局或收到 `GameRemoved` 时从列表消失。离开大厅后端释放目录，界面隐藏并保留现有行。协议证据见[网络章节](09-network.md#42-global-broker-graphwar_server_broker_handler--server_broker_request_connection)。

〔观测〕Global 的处理器持有房间表和一个共享连接。切换页签不重新连接。离开大厅释放整张表，仍在进行的查询可以完成一次握手，随后释放旧连接。重新进入时创建新的处理器。点击 Join 时会重查实时记录，先查 LAN，未命中再查 Global，房间消失后不会使用缓存地址。原版查表、迟到请求和本机回环按钮检查见[验证记录](06-verification.md#49-房间目录的连接与查表)。

〔观测〕重进时，当前页若还没有目录处理器，列表保留原行。收到同一来源的公告会更新原行的名字、人数和锁定状态。处理器已存在但给出空表时，首次可见刷新就移除旧行。切到另一页也会移除旧行。详见[四组场景与两种目录的重入记录](06-verification.md#310-离开大厅后房间行何时释放)。

桌面端通常无需配置。以下是复原端选择地址的优先级，后三项包含为本地调试与持续集成增加的选项。

1. 传给 Godot 的首个 `--` 后出现 `--broker-address IP:端口` 或 `--broker-address=IP:端口` 时直连。地址使用 IPv4 或 `[IPv6]:端口`。
2. `GW2_BROKER_ADDR` 指定直连地址。空值、`off` 或格式错误均禁止自动查询。进程内 `set_broker_address` 也能替换或清空地址。
3. `GW2_BROKER_URL` 可将取址步骤指向本地测试 HTTP 端点。响应必须是带端口的单个地址。
4. 未覆盖时，普通桌面端取原版 HTTPS 文本。headless、`--selftest`、`--dump-tree` 与 `--shots=…` 保持离线。构建脚本的 `--offline` 不改变运行时联网行为。

连接线程按次持有独立的结果槽。退出时设置取消标记，已有连接立即关流。仍在阻塞中的 HTTP 或建连调用会等到它自己返回或超时，旧结果不能进入下次打开的大厅。失败后退出大厅再进入即可重试。这个隔离策略是复原端的保护措施。

〔观测〕本次在 Linux 和 Wine 中的 Windows 便携构建上，正常桌面的官方目录各返回 4 间房，切换到 Global 后实际可见行数也各为 4。此前截图里的数量仅代表各自采集时刻。这里只浏览列表，没有进房或发布房间。检查入口及限制见[验证记录](06-verification.md#47-global-房间列表与启动参数)。

## 92. 棋盘的三个控件与两组绘制状态

〔观测〕macOS 的 [`GraphwarObstacleManager::get_image`](06-verification.md#136-macos-的事件记录掩膜快照和字符截取) 将首次构图和后续脏矩形的取数方式区分开来。首次先复制独立掩膜并释放网格锁，后续在锁内读取局部像素，上传纹理前释放锁。

〔观测〕Linux `GraphwarPlane::init`（`0x4b7380`）和 Android（`0x4bd73c`）均在构造期间挂载三个控件。Linux 在 `0x4b739c / 0x4b73a6 / 0x4b73b0` 分别调用 `0x449fa0 / 0x44a2d0 / 0x44a930`。Android 对应的三个构造入口 `0x47ed1c / 0x47e9f4 / 0x47f35c` 各自通过 `adrp + add` 指向带类名的 `CLASS_ID`。三个 `add_child` 在 Linux `0x4b74bf / 0x4b7518 / 0x4b7571`，`0x4b7593` 开启裁剪。

| 棋盘内的偏移 | 观测到的用途 | 在场景树里的位置 |
|---|---|---|
| `+0x00..+0x50` | 障碍纹理、精灵、字节缓冲、图像 | 第一次上传才创建 `Sprite2D`，直接挂在棋盘 |
| `+0x50..+0x68` | `Vec<obstacle_drawer::ObstacleUpdateData>`，起始一项 `(0,0,1000,600)` | 无节点 |
| `+0x68..+0x80` | 棋盘自身的 `Base<Control>` | 棋盘 |
| `+0x80..+0xc8` | 曲线表、父控件和线条的 z 值 | 每条 `Line2D` 直接挂在棋盘，z 值为构造时棋盘 z 加 1 |
| `+0xc8 / +0xe0 / +0xf8` | 坐标轴、实体、特效各占 24 字节 | 依次为 `AxisDrawer`、`EntityDrawer`、`EffectDrawer`，z 值偏移为 −1、+2、+3 |

〔观测〕障碍更新按队列顺序逐项上传。部分更新时先连读两次尺寸再设置位置和缩放，上传期间仍持有掩码锁。首次建图时只在复制掩码时持锁。两种路径和空交集的对照见[障碍更新的连续对照](06-verification.md#245-节点所在模块与障碍局部更新)。

〔逐位〕[两端初始化与第一次建线](../fixtures/plane_init_truth.jsonl) 的四种初始 z 值均给出相同的调用参数和字段关系。棋盘 z 为 −1 时，线条会显式收到 z 值 0。首次传入 0 个可见点就会创建第 4 个直接子节点，随后传入 1 个可见点只追加点。这里的 4 是单线、无障碍贴图条件下的观测值。

〔观测〕后端放在根节点 `+0x1668` 的 `Rc<RefCell<GraphwarBackend>>` 中。绘制时 `0x4b5f2c` 读该分配块 `+0x1f8` 的客户端槽，先在 `0x4b607d` 设画布变换，再在 `0x4b6147` 设各条线的变换。客户端为空时 `0x4b614f` 跳到 `0x4b6a6a`，跳过黑框和函数更新。此后仍有两步。

1. `0x4b6b0b` 经槽 `0x9bad70 → 0x8aea80` 对每个 `Line2D` 发起 `Node::queue_free`。空线也会释放。
2. `0x4b6b26 → 0x4971e0` 清空哈希表。下一帧即使仍无客户端，也不会再次释放这批线。

〔观测〕复原端把两个绘制器放回棋盘的 Rust 字段，测试入口在 `re/scaffold/plane_probes.rs`，控件使用引擎分配的名字。实机通过弱引用取得当前后端，导出的 `game_client_present` 只供脱离后端的场景控制。〔未知〕原版声明顺序、泛型参数完整写法和内联的构造辅助函数。上表描述原版运行时布局，复原端还有诊断字段，尺寸未对齐。复核见[验证记录](06-verification.md#48-棋盘构造与节点释放)。

## 93. Local 房间发现与重入

〔观测〕挂载大厅控件时只连接视图。按 Battle 才启动局域网广播器。`GraphwarBackend` 内联这一份广播器，主线程、列表和 Join 共用房间表。复原用的累计收发量留在 `re/scaffold/lan_runtime.rs`。默认端口和参数见[局域网广播](09-network.md#41-lan-局域网广播graphwar_lan_broadcaster_v6)。

〔观测〕`client/tools/lan_broadcast_check.gd` 使用 IPv6 回环和真实按钮，先占用 UDP 端口使启动失败，解除占用后验证须先离开大厅再进入。随后同一个发送端连续发送两条记录，列表按帧更新，只有一行。脚本改写按钮元数据，点击 Join 后仍由更新后的游戏端口收到 `NewConnectionRequest`。`selftest.gd` 另在双栈 Linux 上验证 IPv4 映射地址。

〔未知〕不同物理网卡间的组播可达性和 Windows 原生环境的防火墙提示未在回环测试中覆盖。无效或重复命令行选项的处理见[启动参数](#98-启动参数)。

## 94. 开房和战役端口

〔观测〕Linux 根节点 `0x3b2b4f..0x3b2b5c` 和 `0x3b3605..0x3b3612` 均取 `+0x16f8/+0x16fa` 的端口选项，经槽 `0x9baa88` 启动服务端。战役首关和 Battle → Create 都支持 `-- --server-port 35245` 或 `-- --server-port=35245`。省略时由系统分配。`--broadcast-port` 控制 UDP 房间发现，独立于游戏 TCP 端口。

〔观测〕复原端通过同一个 `GraphwarBackend` 完成开房、等待端口、连接本机、启动关卡和退出，不再另存监听句柄与端口副本。`server_lifetime_check.gd` 先占用请求端口，确认服务端槽保留、端口未缓存、客户端为空。释放后原地重试，核对握手、房间广播登记、退回大厅释放 TCP 端口及同端口启动战役。返回大厅仍保留最后一次 LAN 广播的内容，离开大厅才释放广播器。实机顺序与发送边界见[房主回到大厅后的广播记录](06-verification.md#163-房主回到大厅后的广播记录)。原版按钮和线程证据见[验证 §51](06-verification.md#51-本机服务端与房间广播)。

〔观测〕历史的开发版、Linux 发布版和 Wine 下的 Windows x64 发布版各 28 项使用旧断言。更正后在 Linux 开发版上指定非零端口，31 项通过。两条菜单路径的原版和复原端对照见[开房失败后重试](06-verification.md#178-开房失败后重试)。

〔观测〕未能绑定端口时没有客户端，不进入玩家等待。端口已就绪而握手中断时，等待条件见[战役的连接等待](#106-战役的连接等待)。

## 95. 玩家入房时的名字与士兵图标

玩家在 EU Room 2 看到新行先显示 `Player` 加编号，等真人或机器人名字到达才改成真名。对照截图还显示两端的士兵图标不同。截图是定位线索，两侧的身份和取帧时刻未对齐，不能用它度量延迟。`fixtures/protocol_match.jsonl` 第 36–37、49–51 行分别记录了玩家、名字和外观的独立消息。

〔观测〕Linux 原版准备页对各张表分别查找。下表中的先后顺序是可复跑的测试输入，实际网络可以采用其他顺序。

| 已到的消息 | 准备页变化 |
|---|---|
| `PlayerInfo` | 计入玩家表。未分队不显示。已有队伍记录时，不必等下一条分队消息 |
| `TeamInfo` | 准备页刷新时按队伍建行，已在同队则复用。换队时先安排释放旧行 |
| `SoldierInfo` | 依人数显示槽位。Team 1 靠右，Team 2 靠左。外观还未到时可见槽位的三张贴图仍可为空 |
| `NameInfo` | 查不到名字时不写标签。新行初始为空，不显示编号。明确的空字符串会清空已有文字 |
| 三种 `*GraphicsInfo` | 按玩家 ID 各自查询。每层的可见性和贴图写入独立，隐藏槽也会写入查到的贴图。未命中保留该层旧值 |
| `EntityRemoved` | 可见页扫描发现玩家离开时安排释放行。两次扫描之间若同号回到原队，旧行可能沿用 |

〔观测〕早期快照版开发构建、Linux 发布版和 Wine 下的 Windows x64 发布版通过了[逐帧测试](06-verification.md#52-准备页消息分帧)。现由 `GraphwarSetupControl` 直接查询模块。玩家行的删除要经过可见页扫描。同号同队在隐藏期间重新进入可能沿用旧行，见[聊天与重连](06-verification.md#192-准备页聊天和跨房间玩家行)及[玩家行扫描](06-verification.md#195-准备页玩家行的两次扫描与按钮注册)。

〔观测〕[两次接收的切点](06-verification.md#8671-名字的接收者)中，同号重新加入时是否保留旧名还取决于中间是否刷新过列表。两队各有新建和保留两条路径，依次更新士兵、名字和军衔。军衔缺项与缺少对应贴图各有[独立写入](06-verification.md#8672-缺段位与缺贴图)，结果都是空贴图。

## 96. 回放截图与函数显示

〔观测〕`save_screenshot` 让回放控件退出画面并请求重绘，经过一帧等待后读取 `PlayScreen` 的整个视口。等待权限时延后取图。`SceneTree.on_request_permissions_result` 连接到 `GraphwarRootNode::request_permissions_result`，使用延迟连接。Linux 实测在信号发出返回之后执行回调，允许和拒绝都会结束等待。三条购买信号也使用相同的连接标志，实测范围见[根节点四个信号的延迟派发](06-verification.md#387-根节点四个信号的延迟派发)。成功与错误信息都使用 `ViewFunctionsLabel`。截图目录、到期比较和原版调用见[验证 §58](06-verification.md#58-函数面板和回放截图)。移动系统名命中时还会尝试发布图片。写文件的返回值和相册是否接收是两件独立的事。

〔观测〕[显示名与取图](06-verification.md#422-截图和录像是否查询显示名)核对截图、摘要和片段。正式玩家路径直接查屏幕，研究配置保留无头保护。合成的 `headless` 名称只用于识别查询，真实无头运行能否取图未知。

〔逐位〕当前回合与历史列表均通过 `GraphwarPlayScreenControl::append_function_entry` 写入。`+ - * / ^ ( )` 各自前后都有 U+200B。这个差异会改变可换行的位置。未改函数解析、发送内容或回放存档。

## 97. 回放视频导出

〔观测〕`RightReplaysButtonsGrid` 的 `GraphwarButton4` 发 `save_clip`，`GraphwarButton3` 发 `save_summary`。根节点按[原版按钮和逐帧记录](06-verification.md#59-回放视频和剪辑检查点) 控制按钮、取图和时间推进，复用现有播放器。`GraphwarVideoWriter` 接收视口 RGB8 或 RGBA8 像素，生成 H.264，封成单视频轨 MP4，最后用 Godot `FileAccess` 写入。未增加音轨或编码尺寸缩放。

〔观测〕[取帧与保存顺序](06-verification.md#601-录像每帧的像素移交与补边)沿用开始录制时的宽高。每帧先复制像素再取格式。奇数宽高靠右侧或底部补零凑偶数。之前复原端额外检查实时尺寸，现按原件直接处理。模拟短帧可到达索引或 RGB 长度断言，尚未证实在实际窗口调整时触发。

〔观测〕片段和摘要写完后都按 iOS、Android 的顺序判断是否调用[相册脚本](19-android.md#9-移动平台相册桥与版本线索)，再释放写入器和显示结果。即使写入报错仍会查找节点并向存在的节点传路径。查找仅覆盖当前游戏根节点的后代，入队前已释放对根节点的借用。`python3 re/tools/album_scene.py` 在 Linux 临时构建中替换媒体宿主所见的系统名，使用原脚本、测试单例和同名兄弟验证[发布目标](06-verification.md#367-相册节点的查找范围)。〔未知〕真实系统的相册权限和发布结果。

〔观测〕[开发库窗口测试](../../client/tools/media_capture_check.gd)加载一份合成回放，普通检查点是 23、27、30，剪辑点是 8、26、30。从 tick 22 开始录制，640×480 下片段 22–26 解码出 5 帧，摘要三幅画面共 90 帧，均为 H.264、60 fps。此前一键构建发布库在 Xvfb 下得到 640×480，Windows x64 发布 DLL 经 Wine 得到 640×454。现行脚本固定 Linux 的窗口和显示器尺寸，依赖开发库的 `live_start_replay_text` 等诊断方法。

〔观测〕[双端对照](../tools/replay_export_scene.py)从回放列表进入另一份合成样本。片段 11–14 共调用编码器 4 次，摘要三幅画面共调用 90 次。原版 Linux 2.0.60 与开发库每次记录编码前后的时间戳与 H.264 缓冲区长度，并读取返回的帧类型。下表为 `ffprobe -count_frames` 的解码结果，原版、开发库和含视频功能的玩家版三者一致。

| 视口 | 片段 | 摘要 | 原版与开发库的 `videoFrameTypeSkip` |
|---|---:|---:|---|
| 640×480 | 4 | 90 | 无 |
| 768×464 | 4 | 89 | 摘要第 2 次编码 |
| 960×640 | 3 | 89 | 片段和摘要各自的第 2 次编码 |

〔观测〕原版 `0x4f0e20` 调 `0x485e80`。后者在 `0x485f8b` 取编码器内的 `SFrameBSInfo`，`+0x1408` 的帧类型为 4 时没有追加字节，时间戳仍按片段 16 ms、摘要 500 ms 递增。开发库从 DWARF 读字段偏移。玩家版只核对解码输出与控件、静音时序。[同尺寸不同素材](06-verification.md#613-样本数与画面内容)也能改变第 2 次编码有无输出。[Waydroid 片段](06-verification.md#612-waydroid-从回放列表到片段文件)单独记录轨道样本数。〔未知〕其他输入和尺寸的跳帧位置。不能用这里的帧数推算其他视频的时长或认定整帧像素一致。

〔观测〕[实际导出对照](06-verification.md#181-实际回放按钮与导出次序)覆盖前进、后退、片段、摘要、终点片段与截图。片段和摘要共用按秒生成的文件名，同秒写入可能只留下后一份。断线会释放客户端，仍可从播放页点击保存。此时写入器会沿用先前的目标刻，左上角退出可停录，见[断线后的片段保存与退出](06-verification.md#289-断线后的片段保存与退出)。复原端在无显示驱动或未编入 `video-codecs` 时提示原因并恢复控件。有显示驱动和编码器时，播放页缺失会直接返回。播放页存在但视口、纹理或图像为空会触发解包失败，见[录制入口对照](06-verification.md#351-录制开始前的三处失败边界)。写入阶段沿用启动时的尺寸，见[逐帧取图](06-verification.md#601-录像每帧的像素移交与补边)。〔未知〕原版遇到上述异常环境时的完整处理、其他系统及原生 Windows 上的导出表现。

```bash
# 在仅有回环的网络环境运行。第一、二条用带视频功能的开发库。
bash client/tools/media_capture_check.sh
.reference/venv/bin/python re/tools/replay_export_scene.py --check --check-sizes --trace-debug
# 下面两条按实际玩家版选择一条。
.reference/venv/bin/python re/tools/replay_export_scene.py --check --check-sizes --client .gw2-build/client
.reference/venv/bin/python re/tools/replay_export_scene.py --check --check-sizes --client .gw2-build/client --no-video
```

[一键构建](../../client/README.md#replay-video-export-mp4)未启用视频时用 `--no-video`。开发库未编入视频时，给窗口测试设 `GW2_TEST_NO_CODECS=1`。两个测试均隔离图片目录。双端对照要求安装 `ffprobe`，窗口测试在检测到它时解码计帧。

## 98. 启动参数

〔观测〕Godot 和游戏都接受帮助参数。查游戏帮助时在中间写一个单独的 `--`，如 `play.cmd -- --help` 或 `./build.sh --play -- --help`。原版只保留进程参数中第一个 `--` 之后的项目，补入程序名 `graphwar`。`-h` 和 `--help` 输出帮助，`-V` 和 `--version` 输出 `Graphwar II 0.1.0`，随后以 0 退出。主菜单和网络握手另用发行版本 `2.0.60`。

〔观测〕五个选项支持空格、等号和下划线别名。比如 `--server-port=0` 和 `--server_port 0` 都显式请求 0，两者同时使用算重复。参数未知、缺值、端口越界或重复会打印错误，保留游戏启动并重置整组参数。地址在下一步分别解析。地址无效只丢弃该地址，仍使用其他选项。IPv6 地址需加方括号，命令行地址不去首尾空白。目录文本的处理见[网络章节](09-network.md#42-global-broker-graphwar_server_broker_handler--server_broker_request_connection)。

〔观测〕根节点在初始化时保存命令行的 Broker 地址，直连优先。复原端的辅助环境变量改为在每次新建处理器时读取。未指定直连时，先看 `GW2_BROKER_ADDR`（给出但无效或为空即停用），再看 `GW2_BROKER_URL`（空值停用）。均未设置时，普通桌面使用默认目录，无窗口及诊断模式默认离线。已有处理器不会因环境变化自动重连。`--logger-port` 设置 [HTTP 调试日志](06-verification.md#95-调试日志和线程本地槽)的首选端口。`--crash-report-address` 可解析，未启用自动读取并上传崩溃记录。[验证记录](06-verification.md#60-启动参数与崩溃报告)给出实测路径与限制。

## 99. 玩家页商品加载与刷新

〔观测〕`GraphwarRootNode` 持有 `Rc<RefCell<GraphwarPlayerScreenControl>>`。按钮回调持有控制器的弱引用，配置与根节点共享。实机和离线测试共用 [控制器](../../src/graphwar_player_screen_control.rs)，Godot 访问由同一模块中的 `live::GodotPlayerScreenHost` 实现。桌面挂载时隐藏锁定和挂起遮罩。首次刷新读取 `saved_skin`，点击皮肤读取按钮文字，即便购买选项锁定也能预览。

〔观测〕原版从 `SkinsVbox`、`FacesVbox`、`HatsVbox` 依次加载商品。皮肤先分配按钮再查图标，脸和帽子先查图标，再逐个加载 `res://shop_button_entry.tscn`、实例化并寻找 `Button`。同一路径的 42 次加载可能命中资源缓存。每个容器按子节点顺序找第一行未满三格的位置，新建行时先接收控件，再挂到容器。

〔观测〕插入时只取一次目标行。已有空位时，先释放行内的子节点数组，挂入控件后才释放行列表。需要新行时先释放行列表。脸和帽子刷新时逐项查找背景按钮，见[控件类型和遍历顺序](06-verification.md#374-外观控件的类型和子节点数组)及[跨平台记录](06-verification.md#375-移动端和其他桌面平台的外观建表)。

| 改动的样本 | Linux 原版行为 |
|---|---|
| 依次少一个商品容器 | 在原版源文件第 135、156、183 行停止，前面容器已完成 |
| 缺 `pink`、`blue_eyes`、`mohawk` 的商品图标 | 分别停止在第 139、159、186 行，此时场景加载次数为 0、1、17 |
| 第一张脸或第一顶帽子只有同名但类型不符的 `Button` | 第 165、192 行停止，当前条目未插入 |
| 底图表为空或保存的皮肤名未知 | 本次刷新直接返回，已插入的商品保留 |
| 底图命中后缺 `FacesVbox` 或 `HatsVbox` | 第 230 或 233 行停止。只有第二个容器缺失时，前一个已刷完 |
| 条目里有多个 `SkinBackgroundButton` | 每个条目只写第一个可转为 `GraphwarButton` 的后代，找不到就继续下一条目 |

〔观测〕[原版执行与 Mac 表核对](06-verification.md#61-玩家页商品网格)之外，本次在 Linux Xvfb、1920×1160、Vulkan Forward+、RTX 4060 Laptop GPU 下用独立空数据目录采集皮肤、脸和帽子三页。三页内容互异，每页 3 对 RGB 帧逐字节相同，无排除区。限这次桌面采样。复跑前将开发库部署到 `client/`，用一个新目录保存截图。

```bash
D="$(mktemp -d)"
python3 re/tools/frame_capture.py --side original --flow player --display-num 85 --out "$D/original" --game-arg=-- --game-arg=--broker-address=127.0.0.1:1
python3 re/tools/frame_capture.py --side ours --flow player --display-num 86 --out "$D/ours" --game-arg=-- --game-arg=--broker-address=127.0.0.1:1
python3 re/tools/frame_diff.py --orig "$D/original" --mine "$D/ours" --screens player_skins,player_faces,player_hats --out "$D/compare.tsv"
```

## 100. 准备页的请求时机

〔观测〕原版 `GraphwarSetupControl::ready`（Linux `0x4cf670`）从场景树取根节点，在同一次初始化中连接三个 Godot 信号、七个原生按钮和两个后端事件。行按钮在 `0x4c4c20` 单独绑定。详细入口和请求字节见[验证 §66](06-verification.md#66-准备页请求与按钮闭包入口)。

〔观测〕三个聊天控件都先取父节点，再经场景树在整个窗口内匹配名称和类型。注册后收到消息或点击按钮时使用闭包保存的按钮。清屏时则读取控制器当前字段。离线与在线输入、改名和换父节点见[注册顺序与按钮生命周期](06-verification.md#194-准备页注册顺序与聊天按钮的生命周期)。

〔观测〕换队时先将旧行加入删除队列，再独立扫描一次缓存表。每次建行都从根节点取后端，立即逐个绑定四个行按钮。玩家仍在但队伍被撤销时移除这一行，分队后重新建行。具体调用、节点身份和实际提交的请求见[玩家行的两次扫描与按钮注册](06-verification.md#195-准备页玩家行的两次扫描与按钮注册)。

复原端在准备页子节点 `ready` 时取得根节点已有的后端句柄。行按钮另外获取后端并捕获玩家号，四个模式按钮和锁按钮只捕获后端。点击时查找当前客户端，当场向其队列追加请求。控件禁用状态由界面更新，回调里不再另做一次房主检查。房名变更只发一条，聊天提交保留原文，等服务器回送再显示。触发可见性变更时仍延迟调用 `force_title_update`。

〔观测〕部署当前扩展后运行 `bash client/run.sh selftest`，`game_setup` 在回环服务器上检查信号数量、同帧队列增量、房名和锁、行按钮增减、连续两次时间按钮请求及带空格的聊天回送。这里只验证复原端的场景接线。原版的引擎外部时序、弱引用布局和公网延迟未在该检查中比较。

## 101. 编辑与提交的生效时机

〔观测〕Linux `GraphwarRootNode::ready`（`0x3a2e10`）给函数框装上两个回调。编辑（`0x3a54e0`）把原文存入后端，有客户端时立即更新。回车（`0x3a55e0`）和函数键盘（`0x3a5620`）都向同一个后端传 `fire`，各在调用时取缓存。普通按钮管理器另持一个字符串发送端。长按 `FireButton` 会先在键盘回调中提交，随后根节点 `0x3a6d7d` 取出普通命令、`0x3b2266` 再交给后端。两条路径之间发生的编辑能改变后一次提交的文本。

〔观测〕每次更新或提交只向回合列表中首位归本机、未被标成电脑的玩家发请求。提交内的更新和开火分别[借用回合管理器](06-verification.md#261-编辑和开火时的回合借用)，各取一次列表，按原表顺序选择。顺序回合里 `TurnInfo(7, 0)` 清掉士兵后，玩家 7 仍可能在出场序表上。界面能否输入、请求是否入队和服务器是否接受是三个不同问题。见[验证 §67](06-verification.md#67-从输入闭包到客户端请求)。

〔观测〕长按计时清除后，后续帧既不重复派发也不再次清空。键盘提交会先复制后端缓存，再查有无客户端，调用者不带走副本。移动或删除整词时，匹配子串保留到控件操作结束。原版调用点和 15 步真实按钮对照见[键盘派发与光标编辑](06-verification.md#260-键盘派发与光标编辑的临时量)。

`client/tools/selftest.gd` 在回环对局里检查编辑和回车返回时的队列增量，并暂停根节点一帧，单独验证长按的直接回调。复原端还会等到实际绘制曲线和结算。这里的帧数只用于隔离路径。

## 102. 输入目标与修正常数

〔观测〕选到士兵后，尚无函数时直接清空输入框。已存空串则按有函数处理，和当前文字相同就不写回。同回合的本地草稿不会被这一步覆盖。与图标和信号的取用顺序一并见[输入同步](06-verification.md#246-输入框清空信号连接与玩家改名)。

〔观测〕Linux `GraphwarFunctionInput::process`（`0x4fd4a0`）在 `0x4fd67f..0x4fd79b` 依次取得回合、士兵、本机玩家、电脑玩家、对局状态模块。`0x4fd7f3` 清空本帧候选，`0x4fd7ff → 0x463460` 取当前士兵。`0x4fd960` 查到归属才写入活动编号，遇到本地非电脑玩家即停止，否则保留最后一个有归属的士兵供旁观。`0x4fe21d` 在文字和焦点操作后取得模式。回合列表里的未登记士兵不会触发每帧复制文字和延迟更新。

〔观测〕`force_update_cb` 在 `0x4f231c` 先交付原文。`0x4f2615` 无活动士兵时跳过修正常数标签。有活动士兵时，`0x4f2744 → 0x3c62b0` 查位置，`0x4f27a5 → 0x3c2120` 用同一士兵编号查队。实测位置 (−4, 0)、输入 `x`、玩家在一队。士兵队伍未到时标签只有一个空格，士兵分到二队后是 ` - 4.000 `，再换到一队为 ` + 4.000 `。移动到 (−2, 3) 刷新得 ` + 5.000 `，清空回合后保留这一值。另一个房间先收 `PlayerInfo` 再收 `NewConnection`，直到重发 `PlayerInfo` 才能编辑。回放与请求的证据范围见[验证 §69](06-verification.md#69-准备后的编辑与计算边界)。

〔观测〕输入框在 `0x4fd5a3`、`0x4f250a` 由根窗口查找 `GraphwarRootNode`。首次刷新从窗口开始查找标签和图标按钮，标签尚未找到才会重试。复原端沿用这条访问路径。两条回调各自捕获一份后端句柄，节点不另外保存后端弱引用。只在开发版保留诊断状态和测试专用的根节点输入框句柄。

〔观测〕Linux 第一关在第一回合退出、命中后点退出或等待自动返回，再进同一关都会保留上局文本，且没有自动进入编辑。屏幕键盘可以补字，发射后到下一回合会重新聚焦。跨局的判据与同名控件对照见[验证 §105](06-verification.md#105-输入框跨局状态和回调)。

## 103. 对局页的函数事件订阅

〔观测〕Linux `0x3dc7f0 → 0x522070` 创建含 144 字节对象的 168 字节分配，`0x52236a` 在对象 `+8` 放置弱自引用。`0x3dc9a1` 和 `0x3dca3c` 经 `0x514b40` 依次注册 `function_info_event` 和 `function_fire_event`。两张虚表 `0x953a68`、`0x953aa8` 的 `FnMut` 入口均为 `0x3dcb90`，复制弱引用后调用 `0x3d22a0`。

〔观测〕[原版执行器](../tools/play_subscription_oracle.py)替换 Godot 节点查找、类型检查与按钮绘制，在同一后端先后建立两个回放客户端。两轮都经原版反序列化、队列和事件泵派发。`TurnInfo` 未触发回调，`FunctionInfo`、`FunctionFire` 各自只将对象 `+0x8b` 置 1。构造后强、弱和借用计数为 `1/4/0`，弱计数含隐式项、自引用和两条订阅。模拟对象释放后，两条闭包仍在，后续事件未写入已失效对象。此步未调用 Godot 析构。见[十条记录](../fixtures/play_subscriptions.jsonl)和[泛型方法核对](06-verification.md#70-弱引用回调的类型与生命周期)。

复原端挂载时由 `GraphwarPlayScreenControl::new` 建立订阅，根节点不再轮询函数事件次数。分析接口向前回跳到更早的 tick 时单独清理上一画面的标签，此项属于回放工具的状态处理。

## 104. 房间列表与加入时序

〔观测〕`GraphwarLanVBox` 持有发送端、接收端、Godot 基类、以 `SocketAddr` 索引 `Gd<Control>` 的行表和 `show_global`。实机 `process` 直接迭代广播器或 Broker 的 `get_all_games`。新键实例化 `game_room_entry.tscn` 并添加一次订阅，每次投影都刷新七个控件。行键和房间实际公布的地址可以不同，按钮只捕获发送端、行键和后端句柄。控制器下一次执行 `process` 时先交付请求，再检查可见性。根节点无需再轮询第二条地址队列。跨版本差异及控制流见[验证 §71](06-verification.md#71-房间列表的构造与点击入口)。

〔观测〕切页清理逐行调用 `queue_free` 后再移除行。构造、同键复用、控件缺失和换页时点见[大厅按钮订阅与房间行更新](06-verification.md#256-大厅按钮订阅与房间行更新)。

复原端自检分三层。`base_classes_check.gd` 向未入树的控件注入有序样本，复用实机的行投影方法。`lan_broadcast_check.gd` 和 `global_broker_check.gd` 用本地回环建立房间，暂停根节点的逐帧处理，按下 Join 时没有立即建客户端，经过列表帧后建立。`LanVBoxCore` 仅供无引擎宿主核对原版记录。Godot 检查使用本地房间，不能据此推断公网目录的可用性。

## 105. 棋盘与特效的场景订阅

〔观测〕真实入口、捕获和派发见[绘制事件](06-verification.md#72-绘制事件与共享源码落点)。实机场景由 `GraphwarPlane::ready` 在更新尺寸后订阅三类障碍事件，`EffectDrawer::ready` 订阅编号与时钟。两者都经 `GraphwarNodes` 找到根节点。换客户端时由后端统一重订阅。根节点已移除障碍事件的第二次排队和逐帧转送。`_scaffold/plane_events.rs` 只为没有场景的独立探针记录事件。

〔观测〕三次转换节点句柄时后端均未借用，每一次登记回调只在该次订阅期间持有可变借用。`process` 先请求重绘，队列非空时才找根节点，在共享借用下读取概览并交付各矩形。对 Linux 2.0.60 的节点查找注入空结果，`ready / process / draw` 分别在 `graphwar_plane.rs` 第 218、254、274 行解包失败。开发版另用所有者及祖先检查隔离独立探针，玩家版按原版要求取得根节点。

[场景检查](../../client/tools/drawer_subscriptions_check.gd)在同一场景依次打开两份合成回放，分别在首帧处理特效之前和之后回退。原版 `clear_state` 对粒子组和待处理编号的区别见 [状态样本](../fixtures/plane_state_truth.jsonl)。两轮都检查完整刷新、增删障碍、清空后再添加、每次交付只增加一个编号、三刻推进和更换客户端时旧粒子组的清除。该测试用于防止接线回退。

```bash
GW2_BROKER_ADDR=off .reference/godot/Godot_v4.7.2-stable_linux.x86_64 \
  --headless --path client --script res://tools/drawer_subscriptions_check.gd
```

## 106. 战役的连接等待

〔观测〕战役等待从客户端模块容器读当前连接与全局玩家表。握手确认会清空本地玩家 ID 列表，但此前已登记在全局表的玩家仍可满足等待条件。`GraphwarGameClient::wait_for_players` 给每次等待调用与正常帧共用的时钟和事件处理路径。分段输入及追赶时序见[开局试验](06-verification.md#73-等待玩家与归属表查询)。

〔观测〕Linux 原版在同一帧或后续帧收到本连接的玩家时，即使已处理移除消息，仍会调用服务端设置关卡。根节点与独立客户端已去掉处理前后按断开原因或传输状态提前退出的检查。九组样本和停止观测的位置见[断开事件与战役关卡提交](06-verification.md#179-断开事件与战役关卡提交)。

〔未知〕握手后始终没有本连接的玩家时，完整应用能否通过其他路径结束等待。该循环没有超时，界面可能持续等待。

## 107. 房间控件读取当前客户端

〔观测〕Linux 的 `GraphwarSetupControl` 从自己的虚回调 `0x4cf2c0` 进入 `0x4d3180`。复原端根节点收到脏标记时更新房间快照，房间节点逐帧执行 §16 的九段同步。停掉根节点后，房间控件仍能用已有数据刷新访客标题。暂停控件与隐藏控件也有区别，隐藏时仍能处理聊天。

〔观测〕准备页与根节点 `add_bot` 命令直接向当前客户端查玩家管理器和本地玩家列表。显示用的 `players_snapshot` 按编号排序，不能拿它决定同一连接下的第一名玩家。一次聊天重画持续借用颜色表。每条消息单独查当前连接的玩家，只有找到最小玩家号且缺少缓存名时才借名字表。旧消息可以保留旧名，按当前玩家取色。详见[聊天重画](06-verification.md#872-聊天重画时什么时候读名字和颜色)。离线场景保留自己的列表。

〔观测〕房名框存在时，列表更新后还会再做一次房主判定。士兵槽按查容器之前读到的人数刷新。两个聊天按钮只有在弹窗隐藏且状态为打开时才换回关闭图标。见[列表与房名](06-verification.md#873-列表房名与图标各自何时决定)。

房名框是否可编辑由房主判定决定。房主收到短房名后仍保留本地草稿，回车和移焦都不会立即替换。隐藏后延迟读取时已恢复服务端名字，再显示时也有一次延迟刷新。访客每帧跟随服务器。键盘输入和房主交接见[房名草稿何时刷新](06-verification.md#620-房名草稿何时刷新)。见[两端控件对照](06-verification.md#74-准备页的房主聊天与房名)。独立运行 `client/tools/setup_messages_check.gd` 时直接接本机房间，另检查后端订阅次数和命令权限。

## 108. 准备页行和回放按钮的生命周期

〔观测〕普通按钮的按下计时和长按动画分别取时。松开会清两项，绘制超时可以单独清掉动画。注册时会复制无效时刻的载荷，空闲回调只凭判别值决定是否计时。见[按钮初始化与长按交错](06-verification.md#874-按钮的字段次序与空计时器)。

〔观测〕准备页的显隐信号通过对象延迟更新标题。`ready` 的三个 Callable 保留到后端订阅结束，缺文本框也构造相应的 Callable。行按钮在查根后、绑定根前归还基类借用。见[两个按钮管理器与准备页的执行检查](06-verification.md#248-按钮订阅和准备页借用顺序)。

〔观测〕准备页直接在两张 `HashMap<u32, Gd<Control>>` 上清理离队和换队的行。原队伍未变时沿用节点，迟到的名字在原行更新。新建和保留的行均依次刷新士兵槽、名字和段位。段位缺失或贴图未命中时也会写一次空贴图。见[四条调用路径与 60 步双端检查](06-verification.md#158-准备页玩家行的四条刷新路径)。

〔观测〕回放页每帧最多取一个文件名。控制器持有根节点和列表容器，行表保存 `Gd<Control>`。找到播放按钮后才复制文件名和发送端。点击时重新枚举并按捕获的文件名打开，文件内容随点击刷新。场景层仅在调试版另存诊断路径。详见[列表与按钮](06-verification.md#253-回放容器建行与重读)和[历史版本差异](06-verification.md#75-清理旧玩家行与回放列表点击)。

〔观测〕战役第一关结算后立即按退出，可能在同一秒把自动保存的文件覆盖成 20 字节的空 gzip。列表没有这一行，过关进度仍在。隔离房间同秒收到移除连接的通知时，文件只剩断线事件。见 [同秒保存对照](06-verification.md#656-同一秒保存两次回放)。

〔观测〕函数先到也可能在处理队列前收到校时回复。两条输入可同刻或出现局部回退。见[收包切分与录制时刻](06-verification.md#659-收包切分怎样改变录制时刻)。

〔观测〕在同一帧多次按下同一按钮，每次都重新读取文件。下一帧会依次启动收到的各份回放。这批样本只刷新一次面板，界面反映最后一份内容，详见 [同一行连续点击](06-verification.md#651-同一回放行在一帧内被多次点击)。首个 GZIP 成员的末字节恰好在第 10,000,000 字节时仍能播放，超出一字节时收到空向量。见 [压缩成员的读取上限](06-verification.md#654-回放首个压缩成员的读取上限)。

## 109. 实体贴图和位置的生命周期

〔观测〕实机 `EntityDrawer::ready` 在连接 `resized` 后置位并向后端登记六个处理器，分别接收位置、生命、实体移除、皮肤、脸、帽子事件。每次只置一个刷新标志，多个事件可以合成一次布局。尺寸变化和 `GraphwarPlane::update_entities` 也能置位。

〔观测〕同一实体按皮肤、脸、帽子依次查询。每次命中都先摆好或隐藏这一层，再查下一层。场景树收到下一层的 `node_added` 时能观察到前一层的状态。只在一帧结束后检查会漏掉这个差别。见[实体贴图创建与布局的顺序](06-verification.md#159-实体贴图创建与布局的顺序)。

`process` 从当前位置表取键，逐个查询位置和生命。位置存在就能查外观。每一层都先看该实体的节点缓存，首次创建才向外观管理器查实体自己的名字，再查根节点的共享贴图加载器。两次都命中才有这一层。已有节点不因改名或重新收到外观消息而换图。标签使用另一条路径，刷新帧重新按所属玩家查名字和颜色。独立控件的手动换图、纯色缺图显示和排序接口仍供诊断。

第 0 关既有士兵也有靶子。开局检查四个精灵和一个名字标签。士兵使用三层，靶子只有皮肤。命中时隐藏已有精灵，死亡标签有 60 tick 的淡出期。位置从表中消失后，即使当帧没有刷新标志，也会按皮肤、脸、帽子、标签的次序清理各表。详见[机器码与局部像素对照](06-verification.md#76-从位置记录到实体节点)。

## 110. 回放中的待发名单

〔观测〕跳到执行阶段和连续播放到同一拍，原版的待发名单可能不同。跳转逐条处理事件队列，普通播放在帧开始读入一批事件，等客户端到期推进时处理队列。若这一批同时包含轨迹点、同步和执行，处理轨迹点时已经进入执行阶段。详见[同一段事件的三种播放路径](06-verification.md#77-轨迹裁剪与计算确认)。

复核待机环请记录检查点、按钮、帧间隔和截帧位置。单张跳转截图无法确定真人对局里的提交先后。

## 111. 音频控制器和播放器的所有权

〔观测〕`GraphwarAudioControl` 直接持有轨迹表、一次性队列、引擎句柄和共享样本。队列项和轨迹记录分别由 `EffectAudioData` 和 `FunctionAudioData` 负责，见[创建与释放顺序](06-verification.md#257-播放器构造与音频资源释放)。`new(parent, backend, loader)` 在读完音效与嗡鸣样本后查找窗口内第一个同名 `Button`，随后把四个弱订阅交给后端，换客户端时由后端重装。原版与两份带符号库的构造次序、主音量和存档对照见[音频构造器](06-verification.md#199-音频构造器与静音按钮查找范围)。无引擎测试用 `RecordingAudioControl` 记录模拟调用，无法证明运行库中的播放和释放顺序。Linux 入口 `0x4bf550`、`0x4bfe10` 的落点分别指向现场构造和处理方法。

曲线音源由按士兵号索引的表拥有。一次性音效由队列元素拥有。删除记录时释放对应播放器，音效排队和实际启动分开统计。`audio_replay_check.gd` 从场景装入合成回放，核对原始增益、首个到期项、暂停、跳转、重复订阅和曲线尚可见时的音源移除。正常帧只向控制器传入后端。手动轨迹和离线报告在开发工具中处理。原版证据见[时钟与回调](06-verification.md#79-音频订阅和三次时钟查询)与[双端采样](06-verification.md#2032-从回放按钮到双声道样本)，听感的验证范围见[本章的士兵音效与曲线嗡鸣](#88-士兵音效和曲线嗡鸣何时播放)。

## 112. 玩家页点选和重新进页

[玩家页编辑与写档](06-verification.md#326-玩家页商品查找和档案写入)另核对了输入、退格、预览和缺失商品的失败位置。

〔观测〕[档案构造和读写](06-verification.md#551-玩家档案从哪里取得文件)使用临时文件。[改名与外观写档](06-verification.md#552-改名移交缓冲区点选外观区分预览与保存)分别核对了名字的缓冲区移交、按钮的弱引用和保存时刻。锁定时的预览不会随改名或切换静音写入文件。

〔观测〕预览控件先为填写和连接分别查找一次名字输入框。改名时在保存前消费输入字符串，之后增加变更计数。见[改名回调](06-verification.md#246-输入框清空信号连接与玩家改名)。

〔观测〕三处 `load_skins`、`load_faces`、`load_hats` 在各自循环内创建按钮回调，闭包只持有控制器的 `Weak`。Godot 宿主安装已经构造好的闭包。回归在同一位置接收回调，点击时直接执行，同时核对每次借用结束后的档案与场景操作。见[回调表](06-verification.md#85-服务端和界面的弱引用回调)。

〔观测〕[原版 Linux 样本](../fixtures/player_grid_truth.jsonl)保留原先混合切换的 7 次点击。另建控制器，从同一批注册的 57 个按钮各执行三轮，共 171 次。锁定时更新预览但不写档，解锁后 57 次都写档，控制器释放后 57 次均无档案或场景变化。前两轮选皮肤时每次重画 42 个底图，共 1,260 次。该实验直接设置解锁位，只用于核对点击回调。

〔逐位〕用临时空数据目录，在 Xvfb、1920×1160、Vulkan Forward+、RTX 4060 Laptop GPU 下采集进页、粉色皮肤、蓝眼睛、莫霍克发型、退出再进入共五个状态。每个状态 3 对整屏 RGB 帧逐字节一致，五个状态画面各不相同。两侧保存的 `player.config` 逐字节一致，所选值依次为 `pink`、`blue_eyes`、`mohawk`。本次文件长 61 字节，名字长度会影响文件大小。

```bash
D="$(mktemp -d)"
python3 re/tools/frame_capture.py --side original --flow player-edit --display-num 85 --out "$D/original" --game-arg=-- --game-arg=--broker-address=127.0.0.1:1
python3 re/tools/frame_capture.py --side ours --flow player-edit --display-num 86 --out "$D/ours" --game-arg=-- --game-arg=--broker-address=127.0.0.1:1
python3 re/tools/frame_diff.py --orig "$D/original" --mine "$D/ours" --screens before_edit,skin_pink,face_blue_eyes,hat_mohawk,after_edit --out "$D/compare.tsv"
cmp "$(find "$D/original/home" -name player.config)" "$(find "$D/ours/home" -name player.config)"
```

## 113. 本地房间的按钮与截图

〔观测〕创建本地房间后，根节点在正常帧中处理 `Connecting` 和 `Setup`。`add_bot_0` 到 `add_bot_5` 交给后端的 `request_add_bot`。客户端不存在或连接号尚未确定时，准备页不会自行编造机器人。单人点开始仍提交请求。离开房间时释放客户端与服务端，隐藏的玩家行留到下次准备页可见时，由 `remove_old_players` 对照新房间处理。原版指令、按钮输入和三次开房的屏幕顺序见[验证 §112](06-verification.md#112-本地开房与按帧收包)。

〔观测〕[开发检查](../../client/tools/host_room.gd)等到本地段位、队伍、姓名、士兵和行数就绪才继续操作，超时向调用者报告失败。等待仅用于测试。`server_lifetime_check.gd` 对系统分配端口以及先占用 35245 再放开重试的情形分别检查握手、房间广播、退出释放和战役重用。

〔观测〕原版 `MarginContainer.gd` 按 `DisplayServer.get_display_safe_area()` 设置四边留白。早先的 `xvfb-run` 默认屏幕只有 640×480。本次本机 Xvfb 即便传入 `-screen 0 1920x1160x24`，`xrandr` 仍显示输出为 1280×1024。原版和复原端的 1920×1160 主菜单 PNG 逐字节相同，但 Battle 左侧测试点 (1005, 613) 在按钮外。故单查截图文件的尺寸或两张图是否相同会漏掉裁切。

〔观测〕[场景探针](../tools/xvfb_screen.py)和[客户端截图工具](../../client/tools/xvfb.sh)检查 Xvfb 是否支持 `-crtcs n[@WxH]`。支持时把输出与屏幕设为同一尺寸，旧版仍只指定 `-screen`。本机 1920×1160 下 Godot 报告的安全区域与屏幕吻合，原有坐标的 8 组 Battle 实测通过。[截图脚本](../../client/tools/shots.sh)在 1280×720 下输出 17 张同尺寸 PNG。未改玩家项目的窗口与渲染器配置。

## 114. 入房时的弹窗

〔观测〕手动加入时，`join_join_ip` 在地址解析成功后提交连接，保留 `JoinIpPopUp` 和输入内容。列表行点击则先投递地址，`GraphwarLanVBox::process` 收到后经 `GraphwarRootNode::process_join_button_pressed` 提交。两条路径由游戏状态变化显示 `ConnectingPopUp`。手动连接失败时，`DisconnectedPopUp` 出现在大厅、输入框和连接提示上方。`ok_disconnected` 确认后切回大厅，`cancel_connecting` 也回到大厅。收到准备状态时则只显示 `GameSetup`。详见[原版调用点与实际按钮对照](06-verification.md#114-手动与列表入房)。

〔观测〕开发版 `live_connect_remote` 辅助入口能从空场景开始，先安装节点、清理旧会话并设置多人模式。它跳过手动输入框，不能用来核对手动入房的弹窗层数。真实按钮路径不执行这段开发准备逻辑。

## 115. 回放结束态弹窗门控与 Wave L–N 客户端运行期收敛

〔观测〕在 `AppMode::Replay` 回放模式下到达 `GraphwarGameState::EndingGame` 时，原版 Linux 2.0.60 在 `0x3a6f50..0x3a6f5e -> 0x3a8a09` 显式限定仅 `AppMode::Campaign(1)` 与 `AppMode::Multiplayer(2)` 才调用 `update_end_game_pop_up`（`0x3da130`）并弹出 `EndGamePopUp`；回放模式保持 `EndGamePopUp` 隐藏（`popup_visible=False`）。Wave N 在 `src/graphwar_root_node.rs` 补齐该 `matches!(state.app_mode, AppMode::Campaign | AppMode::Multiplayer)` 门控，经实机双端回放套件 [dual_end_replay_truth.py](../tools/dual_end_replay_truth.py) 在冻结语料 `1783012445`（`US Room 1`）上 5 阶段全过（`divergences=0`，CP 4 两侧 `popup_visible=False`）。

〔观测〕Wave N 将 `player_screen_host.rs` 和 `replay_screen.rs` 中的宿主并入 `src/graphwar_player_screen_control.rs` 与 `src/graphwar_replay_control.rs`。当时 Linux `player-build` 的 `re/scaffold` 依赖数从 63 经 24 降至 19，动态导出仍为 2 项。Linux x86-64 release 根节点在开启视频时为原版的 5,896 B，关闭视频时为 520 B。根节点两个地址及后端九个字段的偏移复核见 [验证记录第 156 节](06-verification.md#156-根节点地址字段与房间目录)。

## 116. 从对局回到准备页或选关页

〔观测〕根节点在状态变化时直接按分支顺序执行操作，最后写回新状态。回到准备状态会清理曲线和特效，并标记实体需要更新。战役自然结束时，选关页的显示回调发生在棋盘清场之前。停客户端或停服务器本身不要求删除隐藏棋盘上的精灵。回到选关页后，原有精灵仍在树上，重新开始第一关后才观察到新实例。

〔观测〕回放进入 `Setup` 显示对局页。主菜单、多人、玩家设置三种模式在该分支共用 `GameSetup`。〔未知〕主菜单或玩家设置下能否实际收到这一状态，仍需实机路径确认。分支矩阵、战役存档和五组场景复跑见[进入准备状态时的调用顺序](06-verification.md#162-进入准备状态时的调用顺序)。

## 117. 实播障碍破坏

两种渲染器下的暂停输入和播放后整帧复查见[§123](#123-旁观者暂停时的原文)、[§124](#124-暂停实播与整帧判定)。

〔观测〕[采集器](../tools/frame_capture.py)的默认回放流程停在载入态。`replay_play` 点击列表首行，`replay_end` 只等 45 秒。保留这套历史判据。加 `--obstacle-replay` 时单独拷贝冻结样本 `1783413739`，仍取同样四屏，最后一步在 (149,629) 点播放并等 9 秒。样本含 18 次添加和 3 次破坏，后两次中心相同。每次使用空回放目录，脚本会核对文件摘要，并拒绝只拍到同一棋盘、采样区仍在变化和混用停帧模式。

〔逐位〕Linux 原版 2.0.60 和复原端优化玩家库在独立 Xvfb 上运行，窗口均为 1920×1160，日志均为 Vulkan 1.4.357 Forward+、RTX 4060 Laptop。前两对先独立试点，后四对用上述开关。每屏取 3 帧。左上角为原点，右下界不含。每处 48×48 区域在两端各 6 次、同状态的全部截图中 RGB 相同。三次破坏中重复上传的核对另见[机器码对照](06-verification.md#245-节点所在模块与障碍局部更新)。

| 区域 | 载入至播放后变化的像素 | 载入 RGB 摘要前 12 位 | 播放后 RGB 摘要前 12 位 |
| --- | ---: | --- | --- |
| [339,387) × [503,551) | 362 | `21e7efa45539` | `7830257cc94e` |
| [1405,1453) × [811,859) | 377 | `25ff0d26d027` | `67953c83070b` |

〔观测〕[整屏比较](../tools/frame_diff.py)用每屏首帧，未加掩膜。六对载入画面有一对逐像素相同，其余五对差异在底部输入框。两端均出现过两种不同的函数显示，和[同时回合的旁观选人](06-verification.md#170-输入框选择士兵和写入回合号的时机)相符。结算屏依次差 20,673、1,934、20,776、20,717、20,761、20,693 像素。输入相同的一对仍在三团粒子和一处待机环有差异。原版两次启动在这些区域也有差异。〔未知〕当时没有控制粒子的随机输入或逐帧对齐环的相位。后续[离线对照](06-verification.md#271-特效首次处理的时刻与随机输入)在同一结束刻单独改变首次处理的时刻，三组中有一组的 64 个圆心都能改变。旧图没有对应的逐帧时序，无法据此解释具体像素。

复跑时准备已导入的玩家工程、Pillow 和 NumPy，原版在隔离网络内运行。用独立输出目录和空闲显示号。两端的 `manifest.json` 均需 `ok=true`，核对 `renderer`、`obstacle_replay_sha256` 和 `obstacle_samples`。后者含两块区域的完整 SHA-256。整屏判定另看 TSV。

```bash
out=$(mktemp -d)
run=(python3 re/tools/frame_capture.py --flow replay --seed-replays --obstacle-replay)
"${run[@]}" --side original --out "$out/orig" --display-num 187
"${run[@]}" --side ours --client .gw2-build/client --out "$out/ours" --display-num 188
python3 re/tools/frame_diff.py --screens menu,replay_lobby,replay_play,replay_end \
  --orig "$out/orig" --mine "$out/ours" --out "$out/frames.tsv" --thresholds re/fixtures/frame_diff_thresholds.txt
```

## 118. 刷新行、名称和画布时的临时句柄

〔观测〕同时回合开局的环还受玩家名单重建顺序影响。相同的冻结回放在预置模式和从零载入两种条件下，首次提交前的环可以不同。见[待发名单和绘制时刻](06-verification.md#328-回放事件的分派时刻和待机环)。这个观察未复现现场网络收包过程。

〔观测〕玩家页的三个列表、点选查根、背景更新与遮罩切换分别要求相应节点存在。准备页的 `ChatPopUp` 可空，检测到新行而重新判断房主权限时，`PlayerListContainer` 必须存在。缺节点和错类型的注入方法见[四种节点查询](06-verification.md#294-四种节点查询与玩家页缺失分支)。同号重加要区分收包、本地出队和可见页刷新。若先收到整批再出队，移除回调能清走同批重加的玩家。若移除已出队再收重加消息，一次刷新可能沿用原行。缺名时不写标签，见[分包与出队](06-verification.md#327-准备页在收包和出队之间读到什么)。实体标签则先在缓存里请求释放，再移除后重建，见[行和标签](06-verification.md#295-准备页行与实体标签的持有顺序)。

〔观测〕特效抽屉对查根、绑定、重画和实际绘制分别借用基类。回放时比较粒子步进要对齐播放后的时钟读数，见[按帧核对](06-verification.md#296-特效的节点句柄和分帧)。棋盘在绘制和提交矩形时也分次持有画布。〔逐位〕Linux 同一合成回放的 11 份引擎纹理与原版相同，覆盖挖洞、镜像、清空和重进。运行环境与显存传输的证据边界见[纹理回读](06-verification.md#297-棋盘绘制与障碍纹理回读)。

〔观测〕Linux 实体名的首尾空格和名字先拼成一个字符串。标签挂树并插入缓存后，先释放文字，再解除场景引用。回放行也在解除场景引用前释放文件名、回放名和房名。函数输入、偏移标签与这两处写入的参数类型分别见[输入、实体名与回放行的调用对照](06-verification.md#470-函数输入和偏移标签的文字实参)。引擎偶发的三角形诊断另见[爆炸三角形的复现](06-verification.md#474-实录报错与爆炸三角形的独立重现)。

## 119. 断开后仍有时钟引用

〔观测〕在 Linux 原件及三份玩家库中，停止客户端不会立即移除特效绘制器持有的时钟引用。下一帧会清空活动组并重绘，所测断开帧没有读取旧时钟。开发工具原先在没有预约特效时也会先取当前刻，已按有无待办分开处理。详见[断开后的四种特效测量](06-verification.md#557-特效断开后的时钟与计时标签)。

〔观测〕对局页的倒计时和历史刷新各读一次当前刻。模拟在写标签时跨过刷新刻的对照已补进研究模型。现有玩家库在这一项已与原件一致。独占借用和写标签回调改刻都是受控输入，实际游玩中是否发生仍未知。

## 120. 采集清单与整屏判定

**如何读判定**

〔观测〕[比较器](../tools/frame_diff.py)按[预注册数值](../fixtures/frame_diff_thresholds.txt)判每屏第 1 帧。另两帧量同端波动。JSON 的 `paired_diff_px` 另列三对未遮罩 RGB 差异，不用后两帧替换首帧。退出 0 表示所选首帧都过，1 表示比较完成且至少一屏不过，2 表示缺证或不可比。省略 `--screens` 时按流程全选。选部分时保留到目标页为止的操作，检查所选屏的全部三帧。`not_compared` 不计为过。屏名来自脚本，不能证明实际页面或游戏时刻。

- 〔观测〕旧版先舍入后判定，且失败也可能返回 0。1920×1160 下，合成 2,227 和 2,228 个通道差 1 的像素，以前都报 0.001 并过。现在按原始计数前过后不过。掩膜只改变 L3 的计数与分母，全图最大通道差仍不得超过 8。回归另查缺帧、错序、错尺寸、发错剧本、未发完、过短等待、掩膜覆盖全图和坏摘要。
- 〔观测〕[采集器](../tools/frame_capture.py)旧版相对时间可全为零，记 `legacy_unmeasured`，不能据此判断帧距。新采集以单调时钟记完成时刻，按启动等待、点击后等待、长按、显式等待和同屏 1.2 秒间隔查下界。两侧渲染器、参数与停帧方案须可比。停帧标志不能证明实际 tick 相同。
- 〔观测〕回放用空目录，源与落盘都核对[冻结摘要](../fixtures/guardrails.json)。只记文件名的旧清单需重采。六条剧本流程从 `re/` 取本地工具和夹具。[流程检查](../tools/frame_flow.py)从各自采集目录读 `serve.jsonl`。入房剧本核对截至所选屏的开始、事件序号、字节长度、触发和结束，逐阶段比较已发内容摘要。动态时钟应答单列在原日志，不能据此断言客户端同帧处理。

**本次复跑**

Linux 原件 2.0.60 内置 Godot 4.7，对照 `61549191` 的 `player-build` 优化库与 Godot 4.7.2。每侧独立 Xvfb、1920×1160、临时用户目录，隔离外网，无挂钩、无遮罩。`campaign` 两轮按旧 OpenGL3 条件实测 Mesa 26.3.3 llvmpipe。其余流程实际为 Vulkan 1.4.357 Forward+、RTX 4060 Laptop，仅沿用同一组像素门槛。引擎补丁版本仍不同。

| 流程 | 首帧差异像素数，按采集顺序 | 证据范围 |
|---|---|---|
| `campaign` | 0、6467、6750 和 0、6889、6624 | 〔观测〕两轮准备和发射页超限。重启同一端，士兵和靶子位置也改变。 |
| `static`、`level` | 0、0 和 0 | 〔逐位〕每屏三对 RGB 一致。 |
| `player`、`player-edit`、重启后 `player` | 3、5、3 屏各 0 | 〔逐位〕33 对 RGB 和编辑后的 61 字节配置均一致。双方各 9 帧重启预览 `[975,1919)×[205,1159)` 等于编辑后首次返回，区别于新档。 |
| `replay` | 0、0、0、0 | 〔逐位〕核摘要后 12 对 RGB 一致。第四屏仅等 45 秒，未按播放，另见[实播](#117-实播障碍破坏)。 |
| `lobby`、`connect` | 0、0 和 0、0、0 | 〔逐位〕五屏各三对均一致。未测互联网房间发现。 |
| `setup` | 711、711 | 〔观测〕均不过。每对差异只在左下角地址栏 `[79,138)×[1130,1151)`。 |
| `matchpop` | 265、107 | 〔观测〕两屏均不过。 |
| `match` | 142、101 | 〔观测〕两屏均不过。固定事件 42、8 条。 |
| `endgame` | 167、882、11468 和 152、188、11568 和 89、584、11714 | 〔观测〕三轮三屏均不过。固定事件 42、8、20 条。首轮结算弹窗框内一致，差异全在底部输入行。 |

〔观测〕加回放摘要前的一轮，后两屏三对差异分别为 `270/0/0`、`270/270/270`，首帧局限 `[1182,1185)×[1066,1156)`。按[光标区](../fixtures/frame_capture_freeze_plan.txt)排除计数后均为 0，全图最大通道差仍为 238，两屏当时均不过。〔推断〕与光标相位相容。保留原判，现行工具因该轮缺摘要将四屏列入未执行。

**复跑**

先准备相应玩家项目 `PLAYER`、引擎 `GODOT`，在无外网、可用本地回环的环境中每次用一个新目录。给 `flow` 赋上表流程名。复验重启时先把 `player-edit` 两侧各自的 `home` 复制到 `player` 新目录对应位置。依赖 Xvfb、xdotool、ImageMagick、Pillow 和 NumPy。

```bash
d=$(mktemp -d)
extra=()
case "$flow" in
  replay) extra=(--seed-replays --snapshot "$PWD/.reference/replays/gw2-replays-snapshot/replays") ;;
  campaign) extra=(--game-arg=--rendering-driver --game-arg=opengl3) ;;
esac
run=(python3 -B re/tools/frame_capture.py --flow "$flow" "${extra[@]}")
"${run[@]}" --side original --out "$d/orig" --display-num 251
"${run[@]}" --side ours --out "$d/ours" --display-num 252 --client "$PLAYER" --engine "$GODOT"
python3 -B re/tools/frame_diff.py --orig "$d/orig" --mine "$d/ours" --out "$d/summary.tsv" --json "$d/report.json"
```

## 121. 结算弹窗后面的函数

脚本表头勘误、事件与原记录的对应和输入框内部读点见[§122](#122-结算脚本如何取用回放)。

**同一组事件能留下几种输入**

〔观测〕按[§120](#120-采集清单与整屏判定)的两端、用户目录隔离和 Vulkan 条件，复核三轮自然间隔的 `endgame`。首轮原件显示 `x+2sin(20x)`，玩家版显示 `x+2sin(0x)`，后两轮两端互换。每轮各端三帧的文字不变。只看首轮会误以为两端总选不同的函数。

〔观测〕另采八对。[剧本](../fixtures/frame_endgame_events.txt)三段仍为 42、8、20 条，逐段核对实际记录的顺序、长度和内容。前两段发送不变。第三段把第 1 至 N 条连同各自长度一次写出，记完这批后等 850 毫秒再逐条续发。其余间隔设为 20 毫秒。N 从 1 起计，不是回放序号。

| N | 第 N 条 | 两端结算时的输入框 | 右侧偏移 | 结算三帧逐对全图差异像素 |
|---|---|---|---|---|
| 4 | `WaitingForFunctions` | `x+2sin(20x)` | −3.694 | 0 / 264 / 0 |
| 5 | 同上次发射的原文 | `x+2sin(20x)` | −3.694 | 0 / 0 / 0 |
| 6 | 改成 `0x` | `x+2sin(0x)` | −4.734 | 264 / 264 / 0 |
| 7 | 改成 `10x` | `x+2sin(10x)` | −2.808 | 0 / 0 / 0 |
| 8 | 重复原文 | `x+2sin(10x)` | −2.808 | 0 / 0 / 0 |
| 9 | `FunctionFire` | `x+2sin(10x)` | −2.808 | 264 / 264 / 264 |
| 10 | `CalculatingResults` | 空 | −9.890 | 270 / 270 / 270 |
| 11 | 带校正值的 `FunctionInfo` | 空 | −9.890 | 270 / 270 / 270 |

〔逐位，限区域〕[输入行检查](../tools/turn_prefix_frames.py)将 N 为 4、6、7、10 时的原件结算首帧分别与本次固定的 RGB 摘要核对。取 `[290,1920)×[1066,1156)`，只将各自从 x 为 821、841、821、1002 开始的三列置零。八对的 48 张结算帧都匹配表中对应行，上一屏 48 张都是空框那行。三轮自然间隔另列。〔观测〕受控八对的结算差异全在上述三列。〔推断〕与光标相位相容。原整屏标准照用。N 为 4、5、7、8 的结算首帧过，其余四组结算首帧不过。八组准备和发射首帧都不过。

〔观测〕另读同批 22 份本地房间日志。玩家 229 的 `FunctionUpdateRequest` 首次均为空串。受控 N 为 4 至 9 时两端各另收到一次，正文与表中输入一致。10 和 11 未收到第二次更新。自然三轮的第二次正文也与各自画面吻合。末段都见校时请求和连接关闭，N 为 4 的原件与第三次自然对照的玩家版在收尾时另见连接重置。这里只比较解析出的函数更新。服务过程中整段发完才继续读，接收时刻不能代替客户端的取文时刻。

〔观测〕[输入框取文](06-verification.md#170-输入框选择士兵和写入回合号的时机)在 Linux `0x4fd7cb` 判断等待状态和回合号，本地真人开始编辑时先记回合再读原文。第 9 条只报告发射，仍在等待。第 10 条离开等待。[偏移](06-verification.md#480-校正与偏移文字收到的完整位置)在 `0x4f28a6` 另算。用士兵 230 的位置代入 `y − f(x)`，三种非空原文取三位小数分别得到表中三个值，空框一行显示的是该位置的 y 取三位小数。

〔推断〕如果输入框首次观察到新回合等待时只处理到第 6 条，后续原文不会使它在同一回合再次开始编辑。如果整段等待都落在两次观察之间，空框就能保留到结算。〔未知〕一次写出不能确定读取次数、游戏处理帧或首次取文点。未证明三个自然样本的具体调度，未改玩家逻辑。

**复跑**

沿用 §120 环境，每次用新目录。每对都保留 `frame_diff` 原判，退出码 1 表示有屏未过，2 表示材料或比较无效。可另加 `--natural 目录` 核对未合发的对照。

```bash
base=$(mktemp -d)
pairs=()
for n in {4..11}; do
  d="$base/$n"
  run=(python3 -B re/tools/frame_capture.py --flow endgame --turn-prefix "$n")
  "${run[@]}" --side original --out "$d/original" --display-num 251 || exit 2
  "${run[@]}" --side ours --out "$d/ours" --display-num 252 --client "$PLAYER" --engine "$GODOT" || exit 2
  python3 -B re/tools/frame_diff.py --orig "$d/original" --mine "$d/ours" --out "$d/result.tsv" --json "$d/report.json" || test "$?" = 1 || exit 2
  pairs+=(--pair "$d")
done
python3 -B re/tools/turn_prefix_frames.py "${pairs[@]}"
```

## 122. 结算脚本如何取用回放

〔逐位，限事件对象〕[回放与脚本核对](../tools/endgame_event_prefix.py)按文件顺序给冻结回放 `1793897298` 的 104 条记录编号，从 1 开始。以解压后的 `event` 原始字节为准，下面给出一种不复用同一次出现的对应。相同内容可能出现多次。

| [脚本](../fixtures/frame_endgame_events.txt)分段 | 条数 | 来源 |
| --- | ---: | --- |
| 准备 | 42 | 新加 `NewConnection(228)`，再取 7、5、6、2、3、4、8–26、29–34、36–38、57–63 |
| 发射 | 8 | 77–84 |
| 结算 | 20 | 85–104 |

〔观测〕勘误。脚本旧表头把三段说成只略去中间 12 条。实际保留 69 次、未取 35 次，另补 1 条。第 63 条为 `HatGraphicsInfo`，64–76 才是连续的 13 条 `FunctionInfo`。保留原夹具与摘要。离线驱动重编码第一段 42 条，差别仅为分隔符空白，后两段沿用对象原文。

〔观测〕第三段首条在原记录为 tick 1341，脚本用 1485 作该段时钟基准。第 7、8 条在 tick 1432、1485，两次正文相同。记录时标在对象外。前 N 条摘要逐条加两字节大端长度，供比对发送标记。不能从摘要还原客户端读点。

```bash
python3 -B re/tools/endgame_event_prefix.py
python3 -B re/tools/endgame_event_prefix.py --prefix 7 --sha256 2a6ae56d7ae94c485c027f0fd6eeded1d1549ab7d5fb391f016de408f3ad7c58
```

**本机玩家只在第一次编辑时取文**

〔观测〕[离线读点](../tools/endgame_read.py)用 Linux 原件与两份优化玩家库分别执行游戏客户和输入处理，控件由替身记录。两份玩家库分别取自 `0379ea69`、`a035a017`，以 `--release --no-default-features --features player-build` 构建。两轮各对照 119 次输入处理、140 条第三段事件分派。逐条组在第 3 条后看一次输入，随后从指定 N 开始，每条后都看。

| N | 本机输入框保留到结算的原文 | 偏移 | 第二次更新 |
| ---: | --- | ---: | --- |
| 4 | `x+2sin(20x)` | −3.694 | 同原文 |
| 6 | `x+2sin(0x)` | −4.734 | 同原文 |
| 7、9 | `x+2sin(10x)` | −2.808 | 同原文 |
| 10 | 空 | −9.890 | 无 |

〔观测〕第 7 条分派后，N 为 6 和 7 的两组管理器都已保存 `x+2sin(10x)`，状态和回合相同。前组的上次编辑回合已是 1，不再读文。后组从 0 改为 1 再取文。合并前六条再出队且首次在第 6 条后处理，所得与逐条 N 为 6 的组一致。去掉连接通知作旁观对照，同样取 N 为 6，后续仍会重读，最终保留 `x+2sin(10x)`，未发更新。

〔逐位，限文本〕两端编辑框、偏移标签和手动执行已请求的延迟刷新后在内存排队的更新正文相同。〔未知〕这里没有收发真实数据，也未取得 §121 自然间隔三轮的进程内读点。

```bash
.reference/venv/bin/python -B re/tools/endgame_read.py --check --player "$so" --trace
```

## 123. 旁观者暂停时的原文

〔观测〕[暂停读点](../tools/obstacle_replay_input.py)把冻结回放 `1783413739` 的 130 条事件交给 Linux 原件和 §122 两份玩家库，保留原始时标和顺序。样本无 `NewConnection`，为同时行动的微分方程局。士兵 180469、180454 依次发射。两人的最后一份校正文本分别等于原文，这部分不能辨别字段选择。

〔观测〕只在空回合表中指定两组散列表测试键。在 510842、510992、511070、511121 四个检查点分别检查暂停前沿和同刻处理后的输入，首点再重复一帧。首点累计消费 114、122、122 条。每份玩家库各作 18 次成对检查，另设两次先把另一合法文本放入控件的对照，下一次处理都恢复为下表末名士兵的原文。

| 测试键 | 回合向量及选中写入次序 | 最后读取 |
| --- | --- | --- |
| 1、78901 | 180469 → 180454 | `222(-y-10)` |
| 2、78901 | 180454 → 180469 | `cos(((-8.53+x)/-7.88))` |

〔观测〕Linux 原件依次写入两名士兵后，从 `0x4fdb9c` 调 `0x4565f0` 查后一名，控件只读，未走 `0x4fdc25` 本机开始编辑。另按两种次序各在 14 处事件边界处理输入，共 28 次成对检查。以上表顺序，分别在第 106、102 条后首次观察到最终文本。这些额外读点用来辨别中间草稿，不代表播放时实际显示过每种草稿。

〔推断〕同一回放和检查点可以与两种截图文本相容。〔未知〕实验未读出 §124 各进程的表键或向量，不能从截图推断表键的值、出现概率或其他像素差异的来源。控件使用替身，未执行引擎延迟回调。

```bash
.reference/venv/bin/python -B re/tools/obstacle_replay_input.py --check --player "$so" --trace
```

## 124. 暂停、实播与整帧判定

〔观测〕Linux 原件和 `0379ea69` 优化玩家库使用独立用户目录、Xvfb 1920×1160。每屏取三帧。Vulkan 为 RTX 4060 Laptop 上的 1.4.357 Forward+，OpenGL 为 llvmpipe、Mesa 26.3.3-arch3.1 Compatibility。两组分别使用本轮原件帧的[摘要](../fixtures/replay_frame_reference.json)。OpenGL 组另取一份原件实播补足余弦原文，不计入成对比较。

〔逐位，限画面〕默认流程两组各一对，载入后只等 45 秒。四屏首帧各自相同。Vulkan 最后一屏三帧差异像素依次为 0、270、270，OpenGL 载入屏为 0、0、270。其余各帧相同。差异均在 `[1182,1185)×[1066,1156)` 内。两对均过 §120 的整屏判据。

〔观测〕只放 §123 样本，按 §117 点播放并等 9 秒。下表每列依同一顺序列出四次独立启动的首帧差异像素数。甲为 `222(-y-10)`，乙为余弦原文。每对先列原件再列玩家库。**八对实播均未过整屏判据**，包括同文的两对。

| 渲染器 | 两端原文 | 载入 | 播放后 |
| --- | --- | --- | --- |
| Vulkan | 甲乙、乙甲、甲乙、甲甲 | 18572、18572、18491、0 | 20715、20778、20380、1874 |
| OpenGL | 甲乙、甲乙、甲甲、甲乙 | 18382、18382、0、18382 | 19798、19704、1318、19726 |

〔逐位，限区域〕§117 两块 48×48 区域按各自渲染器和阶段逐帧核对，两端 RGB 相同。载入至播放后，Vulkan 两区分别变 362、377 个像素，OpenGL 变 362、378 个。输入区 `[310,1734)×[1066,1156)` 识别时，只接受从 x 为 1202 或 1382 起的三列全白或全为 RGB(17,33,27)，再按底色比较相应原件摘要。载入时同时核对处理相同三列后的整帧。此处理只用于识别，整屏比较始终读未经修改的 PNG。

〔观测〕[复查器](../tools/replay_frame_evidence.py)先跑 [frame_diff](../tools/frame_diff.py)，另核回放目录、渲染条件、文字和重新取样的破坏区域。任一整屏超差或局部不符返回 1，前提不满足返回 2。沿用 §120 环境，在隔离的本地回环网络运行。`PLAYER` 是独立玩家项目目录，每对用新目录。默认暂停去掉 `--obstacle-replay` 并改 `--flow paused`。OpenGL 在 `args` 另加 `--game-arg=--rendering-driver --game-arg=opengl3`，选择 `--profile opengl`。

```bash
d=$(mktemp -d)
R=.reference/replays/gw2-replays-snapshot/replays
args=(--flow replay --seed-replays --snapshot "$R" --obstacle-replay)
run=(python3 -B re/tools/frame_capture.py "${args[@]}")
"${run[@]}" --side original --out "$d/original" --display-num 261 || exit 2
"${run[@]}" --side ours --out "$d/ours" --display-num 262 --client "$PLAYER" --ours-mode project --engine "$GODOT" || exit 2
python3 -B re/tools/replay_frame_evidence.py --pair "$d" --profile vulkan --flow obstacle
```

## 125. 障碍实播像素分项归因与十五屏无挂钩重入对照

〔观测〕在 `50fc355e` 上沿用 §124 条件对冻结回放 `1783413739` 实播 9 秒复采。
[分项核对器](../tools/g05_obstacle_replay_rootcause.py)按事件坐标与棋盘变换将 1920×1160（`2,227,200 px`）整帧分为三处粒子框（`180491` 灰烬 `[1294,1344)×[804,854)`、`180492` 死亡 `[857,907)×[850,900)`、`180493` 死亡 `[470,520)×[514,564)`）、存活士兵 `180469` 旋转环 `[1336,1386)×[692,742)`、左下计时框、光标列、公式区及**其余全屏**（扣除粒子与旋转环 `10,000 px` 后占 `99.551%`，扣除全部动态、计时与公式框 `157,960 px` 后占 `92.908%`）。
已留存的 `live_9s` 同文对照中，Vulkan `orig1 vs ours2`（`甲甲` `1,980 px` = `1,953` 粒子 + `27` 环）与 `orig2 vs ours1`（`乙乙` `1,961 px` = `1,924` + `37`）以及 OpenGL `orig2 vs ours1`（`甲甲` `1,416 px` = `1,410` + `6`）的其余全屏差异均为 **`0 px`**，两处弹坑摘要逐位一致；差异像素的 98.0%–99.8% 来自三团未定种线程随机粒子，其余 6–37 px 为 `180469` 旋转环。
原版自对拍给出同量级基线（公式框外 Vulkan `1,930 px`、OpenGL `1,301 px`），Vulkan 因开启 2D MSAA 较 OpenGL llvmpipe（`msaa_2d_unsupported=true`）每团多约 190 px 抗锯齿边缘。

〔观测〕两组互补无挂钩对照将随机粒子与墙钟相位完全分离：
- `checkpoint_paused`（连点三次 `⏭` 停在精确刻 `511121`）：Vulkan `甲甲`（`2,028 px`）与 OpenGL `甲甲`（`1,363 px`）均满足 `ring=0, timer=0, unaccounted=0`，差异仅余三团随机粒子。
- `live_post_expiry`（实播 `16.5 s` 跨过末组粒子失效刻 `511711`）：已留存的跨端对中，Vulkan `orig1 vs ours3_1`（`甲甲`）为 `345 px`（`particles=0, ring=75, caret=270, unaccounted=0`），OpenGL（`乙甲`）为 `19,592 px`（`particles=0, ring=31, timer=720, caret=540, formula=18,301, unaccounted=0`）；已留存的自对拍帧均满足 `particles=0, unaccounted=0`。
- 负对照：`--break-ours-wiring` 破坏我方播放点击返回 `rc=1`，检出 `craters_ok=false` 与 `unaccounted_px=6,265`（`ring=188, timer=1,927`）；误点返回键退出播放页亦返回失败（`unrecognized formula B`）。`test_g05_obstacle_replay_rootcause.py`（7/7）在 `-O -B` 下通过。

〔观测〕[十五屏重入与释放核对器](../tools/g05_reentry_lifecycle.py)在仅含本地回环的无挂钩 Godot 4.7.2 无头环境中同步驱动原版 Linux 2.0.60（`9a538115…`）与优化玩家库（`15a4ed8c…`），依次覆盖全部 15 屏与五组重入回路（回放列表×2、战役关卡×2 含静音切换、大厅建房/加机器人/聊天×2、连入/断线/70 帧真剧本结算弹窗、外观页编辑×2），46/46 检查点逐项一致，无 `RefCell` 借用报错或 Godot `ERROR:`。
`scene.queue_free()` 后两端均满足 `pre_free_total_ge_200=true`、`alive_after_free=0`、`valid_ids_after_free=0`、`leaked_sounds=0`、`leaked_generators=0`、`perm_delta_after_free=0`。
实机负对照 `--break-ours leak_node`（`rc=1`）、`stale_mute`（`rc=1`）、`break_button`（`rc=2`）与 `test_g05_reentry_lifecycle.py`（8/8，`-O -B`）全部通过。〔未知〕未覆盖非 Linux 桌面端、移动真机及重入期间的真实 PCM 音频波形比对。

```bash
python3 -O -B re/tools/test_g05_obstacle_replay_rootcause.py -v
python3 -O -B re/tools/g05_obstacle_replay_rootcause.py capture-pair \
  --client "$PLAYER" --out "$OUT" --profile vulkan --mode live_post_expiry
python3 -O -B re/tools/test_g05_reentry_lifecycle.py -v
python3 -O -B re/tools/g05_reentry_lifecycle.py --client "$PLAYER" --reference "$REF"
```
